#!/usr/bin/env python3
"""TrendyPorn download bot - standalone (requests only).

Flow:
  1. https://www.trendyporn.com/most-recent/  -> take the first 20 video links (page order = newest first)
  2. open each video page -> direct MP4 url from <source>, resolution from "Resolution: WxH"
  3. only 720p videos are downloaded -> downloads/<id>-<title>.mp4 (+ .json metadata)

Sliding window of 20: on every poll only the first 20 entries of the list are looked at.
Anything already in state.json is ignored; anything new that shows up at the front is downloaded.
Older videos that fall out of the top 20 are NEVER back-filled.

Usage:
  python trendyporn_bot.py            # poll forever (every 5 minutes)
  python trendyporn_bot.py --once     # single pass, then exit
  python trendyporn_bot.py --interval 120 --limit 20
"""
import argparse, html, json, re, sys, time
from pathlib import Path

import requests

BASE = "https://www.trendyporn.com"
LIST_URL = f"{BASE}/most-recent/"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
OUT_DIR = Path(__file__).parent / "downloads"  # same folder as the other bots
TARGET_HEIGHT = 720

LINK_RE = re.compile(r'href="(?:https://www\.trendyporn\.com)?(/video/[^"]*?-(\d+)\.html)"')
SRC_RE = re.compile(r'<source[^>]+src=["\']([^"\']+\.mp4[^"\']*)["\']', re.I)
RES_RE = re.compile(r"Resolution:\s*(\d+)\s*x\s*(\d+)", re.I)
TITLE_RE = re.compile(r'og:title"\s+content="([^"]*)"')

session = requests.Session()
session.headers.update({"User-Agent": UA, "Referer": BASE + "/"})


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def safe(name: str, maxlen=80) -> str:
    return re.sub(r"[^\w]+", "_", name.strip()).strip("_")[:maxlen].rstrip("_") or "untitled"


class State:
    def __init__(self, path: Path):
        self.path = path
        self.done, self.skipped = [], []
        if path.exists():
            try:
                d = json.loads(path.read_text(encoding="utf-8"))
                self.done, self.skipped = d.get("done_trendyporn", []), d.get("skipped_trendyporn", [])
            except ValueError:
                pass

    def seen(self, vid):
        return vid in self.done or vid in self.skipped

    def save(self):
        # state.json is shared with the other bots/uploader: update only our own keys
        try:
            cur = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(cur, dict):
                cur = {}
        except (OSError, ValueError):
            cur = {}
        cur["done_trendyporn"] = self.done
        cur["skipped_trendyporn"] = self.skipped
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cur, indent=1), encoding="utf-8")
        tmp.replace(self.path)


def get(url, **kw):
    for attempt in range(3):
        try:
            r = session.get(url, timeout=30, **kw)
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            if attempt == 2:
                raise
            log(f"  retry ({e})")
            time.sleep(3 * (attempt + 1))


def list_recent(limit):
    """[(id, url)] of the first `limit` videos on the most-recent page, in page order."""
    out, seen = [], set()
    for path, vid in LINK_RE.findall(get(LIST_URL).text):
        if vid not in seen:
            seen.add(vid)
            out.append((vid, BASE + path))
        if len(out) >= limit:
            break
    return out


def parse_video(url):
    page = get(url).text
    src = SRC_RE.search(page)
    res = RES_RE.search(page)
    title = TITLE_RE.search(page)
    return {
        "mp4": html.unescape(src.group(1)) if src else None,
        "height": int(res.group(2)) if res else None,
        "title": html.unescape(title.group(1)) if title else "untitled",
    }


def download(url, dest: Path):
    """Stream to <dest>.part (resumable), then rename."""
    part = dest.with_suffix(".mp4.part")
    pos = part.stat().st_size if part.exists() else 0
    headers = {"Range": f"bytes={pos}-"} if pos else {}
    with session.get(url, headers=headers, stream=True, timeout=60) as r:
        if r.status_code == 416:  # already complete
            part.replace(dest)
            return
        r.raise_for_status()
        if pos and r.status_code != 206:  # server ignored Range -> restart
            pos = 0
        total = pos + int(r.headers.get("Content-Length", 0))
        last = time.time()
        with open(part, "ab" if pos else "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                pos += len(chunk)
                if time.time() - last > 10 and total:
                    log(f"  {pos / 1e6:.0f}/{total / 1e6:.0f} MB ({pos * 100 // total}%)")
                    last = time.time()
        if total and pos < total:
            raise IOError(f"incomplete download {pos}/{total}")
    part.replace(dest)


def process(vid, url, state: State):
    info = parse_video(url)
    if not info["mp4"]:
        log(f"[{vid}] no video source found, will retry next poll")
        return
    if info["height"] != TARGET_HEIGHT:
        log(f"[{vid}] resolution {info['height']}p != {TARGET_HEIGHT}p, skipped")
        state.skipped.append(vid)
        state.save()
        return
    dest = OUT_DIR / f"{vid}-{safe(info['title'])}.mp4"
    log(f"[{vid}] downloading: {info['title']}")
    download(info["mp4"], dest)
    dest.with_suffix(".json").write_text(
        json.dumps({"id": vid, "url": url, "title": info["title"], "height": info["height"]}, indent=1),
        encoding="utf-8")
    state.done.append(vid)
    state.save()
    log(f"[{vid}] done -> {dest.name} ({dest.stat().st_size / 1e6:.0f} MB)")


def poll(limit, state):
    items = list_recent(limit)
    new = [(v, u) for v, u in items if not state.seen(v)]
    log(f"top {len(items)} fetched, {len(new)} new")
    # oldest of the new ones first, so the newest video ends up last (= most recent upload)
    for vid, url in reversed(new):
        try:
            process(vid, url, state)
        except Exception as e:  # keep the bot alive; the video is retried next poll
            log(f"[{vid}] failed: {e}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=20, help="size of the sliding window (default 20)")
    ap.add_argument("--interval", type=int, default=300, help="seconds between polls (default 300)")
    ap.add_argument("--once", action="store_true", help="single pass then exit")
    args = ap.parse_args()

    OUT_DIR.mkdir(exist_ok=True)
    state = State(OUT_DIR / "state.json")
    while True:
        try:
            poll(args.limit, state)
        except Exception as e:
            log(f"poll failed: {e}")
        if args.once:
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
