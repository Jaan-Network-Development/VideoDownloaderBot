# VideoDownloaderBot

Playwright-based scraper that downloads videos for chosen actresses from hqporner.com.

## Setup
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium
```

## Usage
```bash
.venv/bin/python bot.py                              # all actresses, 720p
.venv/bin/python bot.py --actress little-caprice     # one actress
.venv/bin/python bot.py --max-pages 2 --max-videos 5 # limits per actress
.venv/bin/python bot.py --headed                     # show the browser
```

Files go to `downloads/<Actress>/<id>-<title>.mp4` with a `.json` metadata file beside each.
Progress is kept in `downloads/state.json`, so re-running resumes where it stopped.

## Windows
Needs Python 3.9+ on PATH. From `cmd` or PowerShell in this folder:
```bat
setup.bat                                   :: one-time: venv, deps, Chromium
run.bat                                     :: all actresses, 720p, buffer of 10
run.bat --actress little-caprice --headed   :: any bot.py option
```
Optional autostart at logon with auto-restart:
`powershell -ExecutionPolicy Bypass -File deploy\windows\install-task.ps1`
(remove with `Unregister-ScheduledTask VideoDownloaderBot`).

Windows notes: output defaults to `downloads\` next to the script; use `--out D:\videos` to change it.
If the uploader runs on the same machine, point both at the same folder.
