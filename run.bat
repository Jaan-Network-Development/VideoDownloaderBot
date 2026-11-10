@echo off
REM Usage: run.bat [bot.py options]   e.g.  run.bat --actress little-caprice --headed
cd /d "%~dp0"
set PYTHONUNBUFFERED=1
set PYTHONUTF8=1
.venv\Scripts\python bot.py --quality 720 --buffer 10 %*
