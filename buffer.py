"""stdin -> stdout puffer (kb. 12 mp hang), az mbuffer helyett Windowson."""
import os, queue, sys, threading

q = queue.Queue(maxsize=32)

def reader():
    while True:
        d = sys.stdin.buffer.read(65536)
        q.put(d)
        if not d:
            break

threading.Thread(target=reader, daemon=True).start()
try:
    while d := q.get():
        v = memoryview(d)
        while v:
            v = v[os.write(1, v):]
except (OSError, KeyboardInterrupt):
    pass
os._exit(0)
