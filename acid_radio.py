#!/usr/bin/env python3
"""Dephaze acid radio: phi3-vortex dob + TB-303 + hullam-szinti.

Kimenet: nyers s16le, 44100 Hz, sztereo a stdoutra (ffmpeg-nek),
vagy --wav fajl.wav --seconds 60 (meghallgatashoz).
"""
import argparse, queue, sys, time, wave
import numpy as np
from numba import njit

SR = 44100
PHI = 1.6180339887498949
PHI2 = PHI * PHI
TAU = 2.0 * np.pi

# ----------------------------------------------------------------- jitter
M64 = (1 << 64) - 1
GOLDEN = TAU * (2.0 - PHI)                      # ~137,5 fok

def mix64(z):                                   # splitmix64, mint a DephazeCore-ban
    z = (z + 0x9E3779B97F4A7C15) & M64
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & M64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & M64
    return z ^ (z >> 31)

class Jitter:
    """Dephaze jitter (Jitter::angle): friss idozitesi zaj, nincs seed."""
    def __init__(self):
        self.x = time.perf_counter_ns() & 0xFFFFFFFF

    def bits(self):
        h, x = 0x9E3779B97F4A7C15, self.x
        for _ in range(4):
            t0 = time.perf_counter_ns()
            for _ in range(7):
                x = (x * 2654435761 + 1) & 0xFFFFFFFF
            t1 = time.perf_counter_ns()
            h = mix64(h ^ (((t1 - t0) ^ x) & 0xFFFFFFFF))
        self.x = x
        return h

    def u(self):                                # [0, 1)
        return (self.bits() >> 11) / 9007199254740992.0

    def span(self, lo, hi):
        return lo + self.u() * (hi - lo)

    def chance(self, p):
        return self.u() < p

    def pick(self, seq):
        return seq[int(self.u() * len(seq))]

    def noise(self, n):
        """Zajminta: minden puffer uj jitter-ertekbol indul."""
        return np.random.default_rng(self.bits()).uniform(-1.0, 1.0, n)

    def spiral(self, k, taken=()):
        """k lepes a 16-bol, golden angle szerint, jitteres kezdoszoggel."""
        a, out = self.u() * TAU, []
        for _ in range(64):
            if len(out) >= k:
                break
            i = int((a % TAU) / TAU * 16)
            if i not in out and i not in taken:
                out.append(i)
            a += GOLDEN
        return out

# ----------------------------------------------------------------- vortex
def vortex(freq, n, x=1.0, y=0.3, z=0.3, phase=(0.0, 0.0, 0.0)):
    """phi3VortexArc + Vortex3Osc. freq: szam vagy n hosszu tomb."""
    cyc = np.cumsum(np.broadcast_to(np.asarray(freq, float), (n,))) * TAU / SR
    tx, ty, tz = phase[0] + cyc, phase[1] + cyc * PHI, phase[2] + cyc * PHI2
    return (x * PHI ** np.sin(tx) * np.cos(tx)
            + y * PHI ** np.sin(ty) * np.sin(ty)
            + z * PHI ** np.sin(tz) * np.cos(tz))

@njit(cache=True)
def svf(sig, cutoff, q, mode):
    """Chamberlin SVF (mode 0 = band, 1 = high), stabilitasi korlattal."""
    d = min(max(1.0 / max(0.05, q), 0.05), 2.0)
    f = 2.0 * np.sin(np.pi * cutoff / SR)
    f = min(f, 0.9 * (np.sqrt(d * d + 4.0) - d))
    low = band = 0.0
    out = np.empty_like(sig)
    for i in range(sig.size):
        low += f * band
        high = sig[i] - low - d * band
        band += f * high
        out[i] = band if mode == 0 else high
    return out

def fadeout(a, n=64):
    a[-n:] *= np.linspace(1.0, 0.0, n)
    return a

def times(sec):
    n = int(sec * SR)
    return n, np.arange(n) / SR

# ------------------------------------------------------------------- dobok
def kick(j):
    """knock: 0 = mely, hosszu (808), 1 = rovid, kopogo (909)."""
    n, t = times(0.9)
    knock = j.span(0.0, 1.0)
    f0 = 140 + 240 * knock + j.span(-20, 20)
    f1 = 45 + 12 * knock + j.span(-3, 3)
    body = vortex(f1 + (f0 - f1) * np.exp(-t / (0.055 - 0.030 * knock)), n,
                  y=j.span(0.1, 0.4), z=j.span(0.1, 0.4)) * np.exp(-t / (0.42 - 0.27 * knock))
    # kopogas: 200 Hz koruli rovid utes + magas klikk
    body += np.sin(TAU * j.span(170, 240) * t) * np.exp(-t / 0.018) * 0.9 * knock
    click = svf(j.noise(n), j.span(1800, 4500), 0.7, 1) * np.exp(-t / j.span(0.002, 0.006))
    out = body + click * (0.08 + 0.55 * knock)
    d = 1.0 + 4.0 * (0.15 + 0.6 * knock)
    return fadeout(np.tanh(out * d) / np.tanh(d))

def snare(j):
    n, t = times(0.9)
    f = j.span(160, 230)
    y, z = j.span(0.2, 0.6), j.span(0.2, 0.6)
    tone = (vortex(f, n, y=y, z=z) + 0.6 * vortex(f * 1.47, n, y=y, z=z)) * np.exp(-t / j.span(0.08, 0.15)) * 0.6
    snap = svf(j.noise(n), j.span(2000, 4200), 0.5, 0) * np.exp(-t / j.span(0.12, 0.24)) * 0.9
    return fadeout(tone * 0.45 + snap)

def metal(j, tone, ratios, dec, noise_mix, cut, q):
    n, t = times(dec * 6)
    y, z = j.span(0.15, 0.7), j.span(0.15, 0.7)
    m = sum(vortex(tone * r, n, y=y, z=z, phase=(j.u() * TAU, j.u() * TAU, j.u() * TAU))
            for r in ratios) / 6
    src = m * (1 - noise_mix) + j.noise(n) * noise_mix
    return fadeout(svf(src, cut, q, 1) * np.exp(-t / dec) * 0.8)

def hihat(j, tone, dec):
    return metal(j, tone * j.span(0.96, 1.04), (1.0, 1.342, 1.2312, 1.6532, 1.9542, 2.6941),
                 dec * j.span(0.7, 1.3), j.span(0.5, 0.75), j.span(2000, 5000), 0.4)

def crash(j):
    return metal(j, j.span(380, 560), (1.0, 1.532, 1.879, 2.314, 2.765, 3.212),
                 j.span(1.4, 2.2), 0.4, 1500.0, 0.35)

def clap(j):
    n, t = times(1.2)
    gap, tail = j.span(0.008, 0.013), j.span(0.14, 0.26)
    env = np.zeros(n)
    for k in range(4):
        bt = k * gap
        env = np.maximum(env, np.where(t >= bt, np.exp(-np.maximum(t - bt, 0) / 0.008), 0))
    env = np.maximum(env, np.where(t >= 3 * gap, np.exp(-np.maximum(t - 3 * gap, 0) / tail) * 0.6, 0))
    tone = j.span(1100, 2000)
    noise = svf(j.noise(n), tone, 0.6, 0) * env
    return fadeout(noise + vortex(tone * 0.5, n) * env * 0.35 * 0.25)

# ------------------------------------------------------------------ TB-303
@njit(cache=True)
def tb303(out, st, freq, glide, gate_len, accent, saw_osc, cutoff, reso, envmod, decay,
          drive, vy, vz):
    """Egy 16-od lepes. 4 polusu letra-szuro, 2x tulmintavetelezes.
    st: [fazisX, frekvencia, env, amp, s1, s2, s3, s4, visszacsatolas, fazisY, fazisZ]"""
    phase, f, env, amp, s1, s2, s3, s4, fb = st[:9]
    if not glide:
        f = freq if freq > 0 else f
        if freq > 0:
            env = 1.0
    py, pz = st[9], st[10]
    env_k = np.exp(-1.0 / (SR * (0.12 if accent else decay)))
    glide_k = 1.0 - np.exp(-1.0 / (SR * 0.025))
    gate = int(out.size * gate_len)
    for i in range(out.size):
        if freq > 0:
            f += (freq - f) * glide_k
        target = 1.0 if (freq > 0 and i < gate) else 0.0
        amp += (target - amp) * (0.02 if target else 0.008)
        env *= env_k
        fc = (cutoff + 1.6 * f) * 2.0 ** (envmod * env * (1.35 if accent else 1.0))
        fc = min(fc, 12000.0)
        g = 1.0 - np.exp(-2.0 * np.pi * fc / (2 * SR))
        inc = f / (2 * SR)
        acc = 0.0
        for _ in range(2):
            phase = (phase + inc) % 1.0
            if saw_osc:
                osc = 2.0 * phase - 1.0
                if phase < inc:                  # polyBLEP
                    u = phase / inc; osc -= u + u - u * u - 1.0
                elif phase > 1.0 - inc:
                    u = (phase - 1.0) / inc; osc -= u * u + u + u + 1.0
            else:                                # phi3 vortex, 3 fuggetlen fazis
                py = (py + inc * 1.6180339887498949) % 1.0
                pz = (pz + inc * 2.6180339887498949) % 1.0
                a, b, c = 2 * np.pi * phase, 2 * np.pi * py, 2 * np.pi * pz
                v = (1.6180339887498949 ** np.sin(a) * np.cos(a)
                     + vy * 1.6180339887498949 ** np.sin(b) * np.sin(b)
                     + vz * 1.6180339887498949 ** np.sin(c) * np.cos(c))
                osc = np.tanh(drive * v)         # felharmonikusok a szuronek
            x = np.tanh(osc * 0.9 - reso * (fb - 0.5 * osc * 0.9))
            s1 += g * (x - s1); s2 += g * (s1 - s2)
            s3 += g * (s2 - s3); s4 += g * (s3 - s4)
            fb = s4
            acc += s4
        out[i] = np.tanh(acc * (1.6 if accent else 1.1)) * amp
    st[0], st[1], st[2], st[3] = phase, f, env, amp
    st[4], st[5], st[6], st[7], st[8] = s1, s2, s3, s4, fb
    st[9], st[10] = py, pz

# ------------------------------------------------------------ hullam-szinti
def pad(freqs, n, phases, detune, morph):
    """Harom hang, szinusz -> haromszog -> furesz atmenet, sztereo lebeges."""
    out = np.zeros((n, 2))
    for k, f in enumerate(freqs):
        for ch, det in enumerate((1.0 - detune, 1.0 + detune)):
            p = (phases[k, ch] + f * det * np.arange(1, n + 1) / SR) % 1.0
            phases[k, ch] = p[-1]
            sine = np.sin(TAU * p)
            tri = 1.0 - 4.0 * np.abs(p - 0.5)
            saw = (2.0 * p - 1.0) * 0.5
            a = min(morph * 2, 1.0); b = max(morph * 2 - 1, 0.0)
            out[:, ch] += (sine * (1 - a) + tri * a) * (1 - b) + saw * b
    return out / len(freqs)

class Drift:
    """Minden parameter lassan siklik egy jitteres cel fele, majd uj celt kap.
    A dobfuggvenyek a Jitter helyett ezt kapjak: span() = vandorlo ertek."""
    def __init__(self, j):
        self.j, self.state, self.name, self.k = j, {}, "", 0

    def begin(self, name):
        self.name, self.k = name, 0
        return self

    def value(self, key, lo, hi, rate=0.2):
        st = self.state.get(key)
        if st is None:
            st = self.state[key] = [self.j.u(), self.edge()]
        st[0] += (st[1] - st[0]) * rate
        if abs(st[1] - st[0]) < 0.08:
            st[1] = self.edge()
        return lo + st[0] * (hi - lo)

    def edge(self):
        """Jitteres cel, a szelek fele sulyozva (kulonben mindig kozepen jar)."""
        v = 0.5 - 0.5 * np.cos(np.pi * self.j.u())
        return 0.5 - 0.5 * np.cos(np.pi * v)

    def span(self, lo, hi):
        self.k += 1
        return self.value((self.name, self.k), lo, hi)

    def u(self):
        return self.j.u()

    def noise(self, n):
        return self.j.noise(n)

@njit(cache=True)
def echo_fx(sig, buf, pos, d0, d1, feedback):
    """Visszhang valtozo (tempot koveto) kesleltetessel."""
    out = np.empty_like(sig)
    size = buf.size
    for i in range(sig.size):
        d = d0 + (d1 - d0) * i / sig.size
        r = (pos - d) % size
        a = int(r)
        v = buf[a] + (buf[(a + 1) % size] - buf[a]) * (r - a)
        buf[pos] = sig[i] + v * feedback
        out[i] = v
        pos = (pos + 1) % size
    return out, pos

@njit(cache=True)
def lowpass(x, g0, g1, state):
    """Sztereo egypolusu aluljaro a szintire, atmeno allapottal."""
    out = np.empty_like(x)
    n = x.shape[0]
    for i in range(n):
        g = g0 + (g1 - g0) * i / n
        for c in range(2):
            state[c] += g * (x[i, c] - state[c])
            out[i, c] = state[c]
    return out

# ------------------------------------------------------------------- radio
SCALES = ((0, 3, 5, 7, 10), (0, 1, 3, 5, 7, 8, 10), (0, 2, 3, 5, 7, 8, 10))
hz = lambda midi: 440.0 * 2.0 ** ((midi - 69) / 12.0)
# 303 hangszin-tartomanyok: a jitter 4 utemenkent uj celt ad, odaig siklik
KNOBS = {"cutoff": (120, 2600), "reso": (2.4, 3.9), "envmod": (1.6, 3.4),
         "decay": (0.09, 0.42), "drive": (1.5, 6.0), "vy": (0.1, 0.8),
         "vz": (0.1, 0.8), "echo": (0.04, 0.24), "fb": (0.2, 0.6),
         "slide_p": (0.1, 0.45), "acc_p": (0.15, 0.5)}
# hangerok es szinti-hangszin: (also, felso)
MIX = {"kick": (0.8, 1.05), "snare": (0.5, 1.3), "hat": (0.4, 1.4), "ohat": (0.45, 1.25),
       "clap": (0.6, 1.2), "crash": (0.6, 1.2), "drums": (0.48, 0.62),
       "acid": (0.22, 0.38), "pad": (0.05, 0.17), "morph": (0.0, 1.0),
       "detune": (0.001, 0.009), "bright": (0.06, 0.8), "duck": (0.15, 0.55),
       "swing": (0.0, 0.16), "register": (0.0, 1.0)}

class Radio:
    def __init__(self, bpm, saw=False):
        self.j = Jitter()
        self.center = bpm
        self.bpm = bpm
        self.saw = saw
        self.drift = Drift(self.j)
        self.mix = {k: self.drift.value(k, *v) for k, v in MIX.items()}
        self.lp = np.zeros(2)
        self.tail = np.zeros(SR * 12)          # kilogo dobhangok
        self.st = np.zeros(11); self.st[1] = 55.0
        self.pad_ph = np.array([[self.j.u(), self.j.u()] for _ in range(3)])
        self.echo = np.zeros(SR * 2); self.echo_pos = 0
        self.delay = SR * 60 / bpm * 0.75        # pontozott nyolcad
        self.bar = 0
        self.clock = 0.0
        self.knob = {k: self.j.span(*v) for k, v in KNOBS.items()}
        self.goal = dict(self.knob)
        self.new_song()

    def new_song(self):
        j = self.j
        self.root = 33 + int(j.u() * 8)
        self.scale = j.pick(SCALES)
        self.make_kit()
        self.lift = [j.span(-0.7, 0.7) for _ in range(16)]
        self.pattern = [[0, False, False] for _ in range(16)]
        for i in [0] + j.spiral(int(j.span(9, 13)), taken=(0,)):
            self.pattern[i] = self.new_step()
        self.new_groove()

    def make_kit(self):
        """Uj dobhangok: a hangszin utemrol utemre csuszik tovabb."""
        d = self.drift
        tone = d.value("metal", 380, 750)
        self.kit = {
            "kick": kick(d.begin("kick")),
            "snare": snare(d.begin("snare")),
            "hat": hihat(d.begin("hat"), tone, d.value("hdec", 0.035, 0.11)),
            "ohat": hihat(d.begin("ohat"), tone, d.value("odec", 0.15, 0.38)),
            "clap": clap(d.begin("clap")),
            "crash": crash(d.begin("crash")),
        }

    def new_step(self):
        j = self.j
        note = self.root + j.pick(self.scale) + 12 * j.pick((0, 0, 0, 1))
        k = self.knob
        return [note, j.chance(k["acc_p"]), j.chance(k["slide_p"])]  # hang, accent, slide

    def mutate(self):
        """Nehany lepes atirasa; egy hang vandorolhat is (ritmusvaltas)."""
        for i in self.j.spiral(2 + int(self.j.u() * 3)):
            self.pattern[i] = self.new_step() if self.j.chance(0.75) else [0, False, False]
        if not self.pattern[0][0]:
            self.pattern[0] = self.new_step()

    def new_groove(self):
        """A dobritmus 4 utemre. A kick negyede fix, a tobbi spiralbol jon."""
        j = self.j
        g = {}
        g["kick"] = {i: 0.9 for i in (0, 4, 8, 12)}
        for i in j.spiral(int(j.u() * 3), taken=(0, 4, 8, 12, 3, 7, 11, 15)):
            g["kick"][i] = j.span(0.3, 0.55)              # halk plusz utes
        g["ohat"] = {i: j.span(0.25, 0.4) for i in (2, 6, 10, 14) if j.chance(0.9)}
        g["hat"] = {i: j.span(0.08, 0.3) for i in j.spiral(int(j.span(5, 13)), taken=tuple(g["ohat"]))}
        g["clap"] = {4: 0.5, 12: 0.5}
        if j.chance(0.3):
            g["clap"][j.pick((11, 14, 15))] = 0.25
        g["snare"] = {i: j.span(0.1, 0.3) for i in j.spiral(int(j.u() * 4), taken=(0, 4, 8, 12))}
        self.groove = g
        self.swing = j.span(0.0, 0.14)

    def evolve_groove(self):
        """Utemenkent par apro ritmusvaltozas."""
        j, g = self.j, self.groove
        for _ in range(int(j.u() * 3)):
            name = j.pick(("hat", "hat", "snare", "kick", "ohat"))
            lane = g[name]
            i = int(j.u() * 16)
            if name == "kick" and i % 4 == 0:      # a negyed marad
                continue
            if i in lane and j.chance(0.55):
                del lane[i]
            elif len(lane) < {"hat": 13, "snare": 4, "kick": 7, "ohat": 5}[name]:
                lane[i] = j.span(0.3, 0.55) if name == "kick" else j.span(0.08, 0.35)

    def hit(self, name, pos, gain):
        s = self.kit[name]
        gain *= self.mix[name]
        self.tail[pos:pos + s.size] += s[:self.tail.size - pos] * gain

    def render_bar(self):
        b, j = self.bar, self.j
        old = dict(self.mix)
        self.mix = {k: self.drift.value(k, *v) for k, v in MIX.items()}
        for name, (lo, hi) in KNOBS.items():
            if j.chance(0.18):
                self.goal[name] = j.span(lo, hi)
        if b and b % 64 == 0:
            self.new_song()
        else:
            if b:
                self.make_kit()
                if b % 8 == 0:
                    self.new_groove()
                else:
                    self.evolve_groove()
                if j.chance(0.6):                  # 1-2 lepes a 303-ban
                    for i in j.spiral(1 + int(j.u() * 2)):
                        self.pattern[i] = (self.new_step() if j.chance(0.75)
                                           else [0, False, False])
                    if not self.pattern[0][0]:
                        self.pattern[0] = self.new_step()
        self.lift[int(j.u() * 16)] = j.span(-0.7, 0.7)
        old_bpm = self.bpm
        self.bpm = self.drift.value("bpm", self.center - 8, self.center + 8, rate=0.08)
        part = (b % 64) // 8          # 0 intro ... 6 leallas, 7 csucs
        drums_on = part != 6
        fill = b % 8 == 7 and drums_on
        # a tempo az utemen belul is folyamatosan csuszik
        steps = SR * 60.0 / np.linspace(old_bpm, self.bpm, 16) / 4.0
        pos = self.clock + np.concatenate(([0.0], np.cumsum(steps)))
        swing = self.mix["swing"]
        start = int(self.clock)
        edges = [int(pos[i] + (swing * steps[i] if i % 2 and i < 16 else 0)) - start
                 for i in range(17)]
        n = edges[-1]
        self.clock = pos[-1]

        acid = np.zeros(n)
        duck = np.ones(n)
        for i in range(16):
            a, z = edges[i], edges[i + 1]
            for name in self.knob:             # lassu atsiklas a cel fele
                self.knob[name] += (self.goal[name] - self.knob[name]) * 0.03
            k = self.knob
            note, accent, slide = self.pattern[i]
            prev = self.pattern[i - 1]
            if note:
                # lepesenkent sajat kuszob: emelkedo regiszternel tobb hang ugrik fel
                lift = self.mix["register"] * 3.0 - self.lift[i]
                note += 12 * int(min(max(lift + 0.5, 0.0), 3.0))
            tb303(acid[a:z], self.st, hz(note) if note else 0.0,
                  bool(prev[2] and prev[0] and note), 1.0 if slide else j.span(0.4, 0.75),
                  bool(accent), self.saw, k["cutoff"] * (1.25 if part >= 4 else 1.0),
                  k["reso"], k["envmod"], k["decay"], k["drive"], k["vy"], k["vz"])
            if not drums_on:
                continue
            g = self.groove
            if i in g["kick"] and not (fill and i > 11):
                self.hit("kick", a, g["kick"][i] * j.span(0.95, 1.05))
                if i % 4 == 0:
                    m = min(n - a, int(SR * 0.22))
                    duck[a:a + m] = np.linspace(self.mix["duck"], 1.0, m)
            if part >= 1 and i in g["ohat"]:
                self.hit("ohat", a, g["ohat"][i])
            if part >= 2 and i in g["hat"]:
                self.hit("hat", a, g["hat"][i] * j.span(0.7, 1.2))
            if part >= 2 and i in g["clap"]:
                self.hit("clap", a, g["clap"][i])
            if part >= 4 and i in g["snare"]:
                self.hit("snare", a, g["snare"][i])
            if fill and i >= 12 and j.chance(0.65):       # atvezetes
                self.hit("snare", a, 0.15 + 0.08 * (i - 12))
                if j.chance(0.4):                          # duplazas
                    self.hit("snare", a + (z - a) // 2, 0.15)
        if b % 16 == 0:
            self.hit("crash", 0, 0.3)

        drums = self.tail[:n].copy()
        self.tail[:-n] = self.tail[n:]; self.tail[-n:] = 0.0

        ramp = lambda key: np.linspace(old[key], self.mix[key], n)
        d1 = SR * 60.0 / self.bpm * 0.75
        wet, self.echo_pos = echo_fx(acid, self.echo, self.echo_pos, self.delay, d1,
                                     self.knob["fb"])
        self.delay = d1

        if b % 4 == 0 or j.chance(0.1):
            self.degree = int(j.u() * len(self.scale))
        degs = [self.scale[(self.degree + k) % len(self.scale)] for k in (0, 2, 4)]
        pd = pad([hz(self.root + 24 + x) for x in degs], n, self.pad_ph,
                 self.mix["detune"], self.mix["morph"])
        t = np.linspace(0, 1, n)
        pd *= (np.minimum(t * 20, 1) * np.minimum((1 - t) * 20, 1))[:, None]
        pd = lowpass(pd, old["bright"], self.mix["bright"], self.lp)
        pad_gain = ramp("pad") * (1.8 if part in (0, 6) else 1.0)

        mix = pd * (duck * pad_gain)[:, None] + (drums * ramp("drums"))[:, None]
        ag = ramp("acid") * (0.6 if part == 0 else 1.0)
        echo = self.knob["echo"]
        mix[:, 0] += acid * duck ** 0.5 * ag + wet * echo
        mix[:, 1] += acid * duck ** 0.5 * ag + wet * echo * 1.35
        self.bar += 1
        mix -= mix.mean(axis=0)                 # a vortex y-tengelye DC-t ad
        return (np.tanh(mix * 0.9) * 0.95 * 32767).astype("<i2")

# ------------------------------------------------------------ elo lejatszas
def keep_awake(on):
    """Windows: a gep ne aludjon el, amig szol a zene."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)

def play(radio, device=None):
    """A fo szal ütemeket gyart egy pufferbe, a hangkartya callback abbol eszik."""
    import sounddevice as sd
    buf = queue.Queue(maxsize=4)            # kb. 7 mp tartalek
    stats = {"underrun": 0}
    rest = np.zeros((0, 2), dtype="<i2")

    def callback(outdata, frames, t, status):
        nonlocal rest
        if status.output_underflow:
            stats["underrun"] += 1
        filled = 0
        while filled < frames:
            if not len(rest):
                try:
                    rest = buf.get_nowait()
                except queue.Empty:
                    outdata[filled:] = 0
                    stats["underrun"] += 1
                    return
            m = min(frames - filled, len(rest))
            outdata[filled:filled + m] = rest[:m]
            rest = rest[m:]
            filled += m

    print("Puffer feltoltese...", file=sys.stderr)
    while not buf.full():
        buf.put(radio.render_bar())

    keep_awake(True)
    start = last = time.monotonic()
    block = None
    try:
        while True:
            try:
                with sd.OutputStream(samplerate=SR, channels=2, dtype="int16", device=device,
                                     latency="high", callback=callback) as stream:
                    print("Szol. Leallitas: Ctrl+C", file=sys.stderr)
                    while stream.active:
                        if block is None:
                            block = radio.render_bar()
                        try:
                            buf.put(block, timeout=0.5)
                            block = None
                        except queue.Full:
                            pass
                        if time.monotonic() - last >= 600:
                            last = time.monotonic()
                            print(f"{(last - start) / 3600:.1f} ora, {radio.bar} utem, "
                                  f"{radio.bpm:.0f} BPM, kimaradas: {stats['underrun']}", file=sys.stderr)
                print("A hangfolyam leallt, ujranyitas...", file=sys.stderr)
            except sd.PortAudioError as e:
                print(f"Hangeszkoz hiba: {e} - ujraproba 3 mp mulva", file=sys.stderr)
            time.sleep(3)
            sd._terminate(); sd._initialize()   # az eszkozlista frissitese
    finally:
        keep_awake(False)
        print(f"Kimaradas osszesen: {stats['underrun']}", file=sys.stderr)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bpm", type=float, default=132)
    ap.add_argument("--saw", action="store_true", help="303: regi furesz a vortex helyett")
    ap.add_argument("--wav")
    ap.add_argument("--seconds", type=float, default=0, help="0 = vegtelen")
    ap.add_argument("--play", action="store_true", help="lejatszas a hangkartyan")
    ap.add_argument("--device", type=int, help="hangeszkoz sorszama (--list)")
    ap.add_argument("--list", action="store_true", help="hangeszkozok listaja")
    args = ap.parse_args()
    if args.list:
        import sounddevice as sd
        print(sd.query_devices())
        return
    radio = Radio(args.bpm, args.saw)

    if args.play:
        try:
            play(radio, args.device)
        except KeyboardInterrupt:
            pass
        return

    out = None
    if args.wav:
        out = wave.open(args.wav, "wb")
        out.setnchannels(2); out.setsampwidth(2); out.setframerate(SR)
    elif sys.stdout.isatty():
        sys.exit("A kimenet nyers hang: iranyitsd ffmpeg-be, vagy hasznald a --wav kapcsolot.")

    left = int(args.seconds * SR) if args.seconds else None
    try:
        while left is None or left > 0:
            block = radio.render_bar()
            if left is not None:
                block = block[:left]; left -= len(block)
            if out:
                out.writeframes(block.tobytes())
            else:
                sys.stdout.buffer.write(block.tobytes())
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    finally:
        if out:
            out.close()

if __name__ == "__main__":
    main()
