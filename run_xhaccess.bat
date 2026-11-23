@echo off
REM xhaccess channel downloader. Usage: run_xhaccess.bat https://xhaccess.com/channels/tuktuk-patrol [options]
cd /d "%~dp0"
set PYTHONUNBUFFERED=1
set PYTHONUTF8=1
.venv\Scripts\python xhaccess_bot.py %*
