@echo off
REM Veporn bot: Videos tab -> Newest filter -> up to 1000 latest videos, 10 at a time (batch of 10 on disk; new uploads jump the queue).
REM Usage: run_veporn.bat [veporn_bot.py options]   e.g.  run_veporn.bat --max-videos 5 --headed
cd /d "%~dp0"
set PYTHONUNBUFFERED=1
set PYTHONUTF8=1
.venv\Scripts\python veporn_bot.py --max-videos 1000 --buffer 10 %*
