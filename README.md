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
