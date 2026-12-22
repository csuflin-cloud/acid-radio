#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
OUT="${OUT:-rtmp://a.rtmp.youtube.com/live2/$STREAM_KEY}"
.venv/bin/python acid_radio.py --bpm 132 | mbuffer -q -m 2M | ffmpeg -hide_banner -loglevel warning \
  -thread_queue_size 64 -re -f s16le -ar 44100 -ac 2 -i pipe:0 \
  -re -loop 1 -framerate 30 -i bg.png \
  -map 1:v -map 0:a \
  -c:v libx264 -preset veryfast -tune stillimage -pix_fmt yuv420p -g 60 \
  -b:v 2500k -maxrate 2500k -bufsize 5000k \
  -c:a aac -b:a 192k \
  -shortest -max_interleave_delta 100M \
  -f flv "$OUT"
