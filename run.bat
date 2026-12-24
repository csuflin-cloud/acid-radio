@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  py -3.12 -m venv .venv || goto err
  .venv\Scripts\python.exe -m pip install numpy numba || goto err
)
set "KEY="
set /p KEY=Stream kulcs (ures = 30 mp teszt fajlba): 
set "PY=.venv\Scripts\python.exe"
set "IN=-thread_queue_size 64 -re -f s16le -ar 44100 -ac 2 -i pipe:0 -re -loop 1 -framerate 30 -i bg.png -map 1:v -map 0:a"
set "ENC=-c:v libx264 -preset veryfast -tune stillimage -pix_fmt yuv420p -g 60 -b:v 2500k -maxrate 2500k -bufsize 5000k -c:a aac -b:a 192k -shortest -max_interleave_delta 100M"
if not defined KEY (
  %PY% acid_radio.py --bpm 132 | %PY% buffer.py | ffmpeg -hide_banner -loglevel warning -y %IN% %ENC% -t 30 teszt.mp4
  echo Kesz: teszt.mp4
  pause
  exit /b
)
:loop
%PY% acid_radio.py --bpm 132 | %PY% buffer.py | ffmpeg -hide_banner -loglevel warning %IN% %ENC% -f flv "rtmp://a.rtmp.youtube.com/live2/%KEY%"
echo Megallt, ujraindul 10 mp mulva. Kilepes: Ctrl+C
timeout /t 10 >nul
goto loop
:err
echo Hiba a telepitesnel. & pause
