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

## One shared folder, 4 services, quota
All four services (`bot.py` = hq, `veporn_bot.py`, `xhaccess_bot.py`, `trendyporn_bot.py`) run in separate
terminals and write **flat** into `downloads/` (no sub folders). File names carry the site prefix:
`hq-`, `vp-`, `xh-`, `tp-` + `<id>-<title>.mp4` (+ `.json`).

- each service keeps at most `--limit` (default **5**) of its own videos in the folder
- all services together keep at most `--total-limit` (default **20**)
- when the uploader removes a video, the next download starts automatically (a `.part` already counts)
- history (`done_*` lists per site) is in `downloads/state.json`; nothing is downloaded twice

```bash
.venv/bin/python bot.py
.venv/bin/python veporn_bot.py
.venv/bin/python xhaccess_bot.py tuktuk-patrol
.venv/bin/python trendyporn_bot.py        # watches the newest 20 on /most-recent/, downloads only new ones, 720p
```
