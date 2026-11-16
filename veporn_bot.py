#!/usr/bin/env python3
"""Veporn download bot (Playwright) - standalone, separate from the hqporner bot.

Flow:
  1. https://veporn.com/videos?sort=newest   (Videos tab, "Newest" filter)
  2. the list is infinite-scroll: scroll down to load more cards, newest first
  3. open each video page -> direct MP4 url from the player's <source>
  4. stream MP4 to downloads_veporn/<Actress>/<id>-<title>.mp4 (+ .json metadata), the same
     layout and rules as bot.py (hqporner): one folder per model, buffer of 10, resumable

State is kept in downloads_veporn/state.json so re-running resumes where it stopped.
"""
import argparse, json, platform, re, struct, sys, time
from collections import deque
from pathlib import Path
from urllib.parse import urljoin

import requests
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

BASE = "https://veporn.com"
_OS = "Windows NT 10.0; Win64; x64" if platform.system() == "Windows" else "X11; Linux x86_64"
UA = f"Mozilla/5.0 ({_OS}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
WIN_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                *(f"lpt{i}" for i in range(1, 10))}
LIST_URL = f"{BASE}/videos?sort=newest"
CARD_SEL = "main a.group[href^='/']"


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def safe(name: str, maxlen=100) -> str:
    name = re.sub(r"[^\w]+", "_", name.strip()).strip("_")[:maxlen].rstrip("_") or "untitled"
    return f"_{name}" if name.lower() in WIN_RESERVED else name


class State:
    def __init__(self, path: Path):
        self.path = path
        self.done = []
        self.skipped = []
        if path.exists():
            try:
                d = json.loads(path.read_text(encoding="utf-8"))
                self.done = d.get("done_videos", [])
                self.skipped = d.get("skipped_short_veporn", [])
            except ValueError:
                pass

    def mark_skipped(self, vid):
        self.skipped.append(vid); self.mark(None)

    def mark(self, vid):
        if vid is not None:
            self.done.append(vid)
        # the uploader keeps its own keys (uploaded_videos...) in this same file: replace only ours
        try:
            current = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(current, dict):
                current = {}
        except (OSError, ValueError):
            current = {}
        current["done_videos"] = self.done
        current["skipped_short_veporn"] = self.skipped
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(current, indent=1), encoding="utf-8")
        tmp.replace(self.path)


def model_folder(info: dict) -> str:
    """Folder name for a video: its first pornstar, spaces -> '_' (same rule as bot.py)."""
    stars = info.get("pornstars") or []
    return safe(stars[0]) if stars else "unknown"


def migrate_flat(out_dir: Path):
    """Move videos from the old flat layout into <Actress>/ folders (finished files only)."""
    for js in out_dir.glob("*.json"):
        if js.name == "state.json":
            continue
        mp4 = js.with_suffix(".mp4")
        if not mp4.exists():
            continue
        try:
            info = json.loads(js.read_text(encoding="utf-8"))
        except ValueError:
            continue
        info.setdefault("actresses", info.get("pornstars") or [])
        info["model"] = (info["actresses"] or [""])[0]
        folder = out_dir / model_folder(info)
        folder.mkdir(exist_ok=True)
        js.write_text(json.dumps(info, indent=1, ensure_ascii=False), encoding="utf-8")
        mp4.replace(folder / mp4.name)
        js.replace(folder / js.name)
        log(f"  moved {mp4.name} -> {folder.name}/")


# ---------------------------------------------------------------- scraping
def open_latest(page):
    """Go to Videos tab and pick 'Newest' in the sort filter."""
    page.goto(f"{BASE}/videos", wait_until="domcontentloaded")
    page.wait_for_selector(CARD_SEL, timeout=30000)
    sel = page.locator("select:has(option[value='newest'])").first
    sel.select_option("newest")
    page.wait_for_url(re.compile(r"sort=newest"), timeout=15000)
    page.wait_for_selector(CARD_SEL, timeout=30000)


def card_links(page):
    return page.eval_on_selector_all(CARD_SEL, "els => els.map(e => e.getAttribute('href'))")


def load_more(page, before):
    """Scroll to the bottom until more cards appear. Returns False when the list ended."""
    for _ in range(6):
        page.mouse.wheel(0, 30000)
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        try:
            page.wait_for_function(
                f"document.querySelectorAll(\"{CARD_SEL}\").length > {before}", timeout=6000)
            return True
        except PWTimeout:
            continue
    return False


def scrape_video(page, url):
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector("video.js-fluid-player source", state="attached", timeout=30000)
    src = page.eval_on_selector("video.js-fluid-player source", "e => e.src")
    title = page.evaluate("() => { const h = document.querySelector('h1'); "
                          "return h ? h.textContent.trim() : document.title; }")
    stars = page.eval_on_selector_all("a[href^='/pornstar/']", "els => [...new Set(els.map(e => e.textContent.trim()))]")
    # category links also appear in the site menu; keep only those inside <main>
    cats = page.eval_on_selector_all("main a[href^='/category/']", "els => [...new Set(els.map(e => e.textContent.trim()))]")
    return {"title": title, "pornstars": stars, "categories": cats, "download_url": src, "page": url}


# ---------------------------------------------------------------- download
def mp4_duration(url, referer):
    """Video length in seconds, read from the MP4 header (moov/mvhd box) with a few
    small Range requests - nothing is downloaded. Returns None if it can't be read."""
    headers = {"User-Agent": UA, "Referer": referer}
    total = None

    def read(off, n):
        nonlocal total
        h = {**headers, "Range": f"bytes={off}-{off + n - 1}"}
        with requests.get(url, headers=h, stream=True, timeout=30) as r:
            r.raise_for_status()
            if r.status_code != 206:
                raise IOError("server ignores Range requests")
            m = re.search(r"/(\d+)$", r.headers.get("Content-Range", ""))
            if m:
                total = int(m.group(1))
            return r.raw.read(n)

    try:
        off = 0
        for _ in range(64):                       # walk the top-level boxes
            hdr = read(off, 16)
            if len(hdr) < 8:
                return None
            size, typ = struct.unpack(">I4s", hdr[:8])
            hlen = 8
            if size == 1:
                size, hlen = struct.unpack(">Q", hdr[8:16])[0], 16
            elif size == 0:
                size = (total or 0) - off
            if size < hlen:
                return None
            if typ == b"moov":
                data = read(off + hlen, min(size - hlen, 65536))
                i = data.find(b"mvhd")
                if i < 0:
                    return None
                p = i + 4                         # version byte
                if data[p] == 1:
                    timescale, dur = struct.unpack(">IQ", data[p + 20:p + 32])
                else:
                    timescale, dur = struct.unpack(">II", data[p + 12:p + 20])
                return dur / timescale if timescale else None
            off += size
            if total and off >= total:
                return None
    except Exception as e:
        log(f"    could not read duration: {e}")
    return None


class Interrupted(Exception):
    """A newer video appeared at the front of the Newest list: the current download is paused."""


def download(url, dest: Path, referer, retries=4, should_stop=None, check_every=20):
    """Resumable MP4 download. should_stop() is polled every check_every seconds; when it returns
    True the .part file is kept (resumed later with a Range request) and Interrupted is raised."""
    part = dest.with_suffix(".mp4.part")
    for attempt in range(1, retries + 1):
        try:
            have = part.stat().st_size if part.exists() else 0
            headers = {"User-Agent": UA, "Referer": referer}
            if have:
                headers["Range"] = f"bytes={have}-"
            with requests.get(url, headers=headers, stream=True, timeout=60) as r:
                if r.status_code == 416:
                    break
                r.raise_for_status()
                if have and r.status_code != 206:
                    have = 0
                total = int(r.headers.get("Content-Length", 0)) + have
                done, last, last_check = have, time.time(), time.time()
                with open(part, "ab" if have else "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk); done += len(chunk)
                        if should_stop and time.time() - last_check > check_every:
                            last_check = time.time()
                            if should_stop():
                                print()
                                raise Interrupted()
                        if time.time() - last > 5 and total:
                            print(f"\r    {done/1e6:8.1f}/{total/1e6:.1f} MB ({done*100/total:.0f}%)",
                                  end="", flush=True)
                            last = time.time()
                print()
                if total and done < total:
                    raise IOError("incomplete download")
            break
        except Interrupted:
            raise
        except Exception as e:
            log(f"    download attempt {attempt}/{retries} failed: {e}")
            if attempt == retries:
                raise
            time.sleep(5 * attempt)
    part.replace(dest)


# ---------------------------------------------------------------- buffer limit
def wait_for_slot(out_dir: Path, limit: int, poll: float, on_poll=None):
    if not limit:
        return
    announced = False
    while sum(1 for _ in out_dir.rglob("*.mp4")) >= limit:
        if not announced:
            log(f"  buffer full ({limit} videos) - waiting for videos to be removed...")
            announced = True
        if on_poll:
            on_poll()
        time.sleep(poll)
    if announced:
        log("  slot free, continuing")


# ---------------------------------------------------------------- main loop
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="downloads_veporn")
    ap.add_argument("--max-videos", type=int, default=1000, help="stop after N latest videos, 0 = no limit")
    ap.add_argument("--delay", type=float, default=3.0, help="seconds between videos")
    ap.add_argument("--buffer", type=int, default=10,
                    help="max videos kept in the output folder; waits for another service "
                         "to delete some before downloading more (0 = no limit)")
    ap.add_argument("--poll", type=float, default=10.0, help="seconds between buffer checks")
    ap.add_argument("--min-minutes", type=float, default=11.0,
                    help="never download videos shorter than this (0 = no limit)")
    ap.add_argument("--headed", action="store_true", help="show the browser")
    args = ap.parse_args()

    for stream in (sys.stdout, sys.stderr):
        try: stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception: pass

    out_dir = Path(args.out).resolve(); out_dir.mkdir(parents=True, exist_ok=True)
    migrate_flat(out_dir)
    state = State(out_dir / "state.json")
    seen, count = set(), 0
    backlog = deque()     # older videos, in list order (newest first), filled by scrolling
    priority = deque()    # videos that appeared at the front of "Newest" while we were busy

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        ctx = browser.new_context(user_agent=UA)
        page = ctx.new_page(); page.set_default_timeout(30000)
        # separate tab for video pages so the infinite-scroll list keeps its position
        vpage = ctx.new_page(); vpage.set_default_timeout(30000)
        # third tab only re-reads the front of the Newest list to spot brand-new videos
        fpage = ctx.new_page(); fpage.set_default_timeout(30000)

        def enqueue(hrefs, target):
            added = []
            for h in hrefs:
                if h not in seen:
                    seen.add(h)
                    if h.strip("/") not in state.done:
                        added.append(h)
            # `added` is newest-first; the queue is consumed from the left
            target.extend(added)
            return added

        def check_front(force=False):
            """Look at the front of Newest; anything not seen yet is a new upload -> priority."""
            try:
                fpage.goto(LIST_URL, wait_until="domcontentloaded")
                fpage.wait_for_selector(CARD_SEL, timeout=20000)
                fresh = enqueue(card_links(fpage)[:40], priority)
            except Exception as e:
                log(f"  (front check failed: {str(e)[:80]})")
                return False
            if fresh:
                log(f"  NEW at the front of Newest: {[h.strip('/') for h in fresh]} - prioritised")
            return bool(fresh)

        def front_has_new():
            return check_front() or bool(priority)

        open_latest(page)
        log("Videos > Newest loaded")
        enqueue(card_links(page), backlog)

        while True:
            if args.max_videos and count >= args.max_videos:
                break
            if not priority and not backlog:
                if not load_more(page, len(seen)):
                    log("end of list"); break
                enqueue(card_links(page), backlog)
                continue
            # wait for a free buffer slot (keep watching the front while waiting), then pick:
            # a newer video always goes before the older backlog
            wait_for_slot(out_dir, args.buffer, args.poll, on_poll=check_front)
            check_front()
            href = priority.popleft() if priority else backlog.popleft()
            slug = href.strip("/")
            if slug in state.done:
                log(f"  skip {slug} (done)"); continue
            try:
                info = scrape_video(vpage, urljoin(BASE, href))
                m = re.search(r"-(\d+)$", slug)
                fname = f"{m.group(1) if m else 'x'}-{safe(info['title'])}"
                folder = out_dir / model_folder(info)
                folder.mkdir(parents=True, exist_ok=True)
                dest = folder / f"{fname}.mp4"
                log(f"  {slug} '{info['title']}' [{folder.name}] cats={info['categories']}")
                stars = info["pornstars"]
                info.update(id=slug, file=dest.name, actresses=stars, model=stars[0] if stars else "")
                if not dest.exists():
                    download(info["download_url"], dest, referer=BASE + "/", should_stop=front_has_new)
                (folder / f"{fname}.json").write_text(
                    json.dumps(info, indent=1, ensure_ascii=False), encoding="utf-8")
                state.mark(slug); count += 1
            except Interrupted:
                # hold this one: it resumes from its .part file right after the new videos
                log(f"  PAUSED {slug}: newer video(s) first ({len(priority)} waiting)")
                backlog.appendleft(href)
                continue
            except Exception as e:
                log(f"  FAILED {slug}: {e}")
            time.sleep(args.delay)
        browser.close()


if __name__ == "__main__":
    main()
