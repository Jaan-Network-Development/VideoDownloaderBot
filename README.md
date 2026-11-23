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

## Veporn (separate bot)
`veporn_bot.py` / `run_veporn.bat` scrape https://veporn.com: Videos tab → "Newest" filter → scroll
(infinite list) → download each video's MP4, newest first, with the same rules as `bot.py` (one `<Actress>/` folder per model, buffer of 10, resume). Output goes to
`downloads_veporn\` with its own `state.json`.
```bat
run_veporn.bat                         :: all latest videos, buffer of 10
run_veporn.bat --max-videos 5 --headed :: limit / show browser
```

## xhaccess.com (channel-wise, separate bot)
`xhaccess_bot.py` scrapes whole channels over plain HTTP (no browser): channel pages → video pages →
signed HLS playlist → best quality up to `--quality` (default 1080p) → one full-length `.mp4`
(H.264/AAC, plays everywhere; ffmpeg via the bundled `imageio-ffmpeg`). Output: `downloads_xhaccess/<channel>/<id>-<title>.mp4` + `.json`;
resumable via `downloads_xhaccess/state.json`.
```bash
.venv/bin/python xhaccess_bot.py https://xhaccess.com/channels/tuktuk-patrol
.venv/bin/python xhaccess_bot.py tuktuk-patrol other-channel --quality 720 --max-videos 5
```
Needs `requests` and `imageio-ffmpeg` (`pip install -r requirements.txt`). Shorts are skipped; use `--min-minutes N` to also drop short clips.
