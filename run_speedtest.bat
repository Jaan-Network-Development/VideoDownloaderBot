@echo off
REM Compare average download speed: hqporner vs veporn. Usage: run_speedtest.bat [--samples 3 --mb 30]
cd /d "%~dp0"
set PYTHONUTF8=1
.venv\Scripts\python speedtest.py %*
