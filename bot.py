#!/usr/bin/env python3
"""HQporner download bot (Playwright).

Flow:
  1. /girls                      -> list of actress slugs
  2. /actress/<slug>[/N]         -> all video links, page by page (follows "Next")
  3. /hdporn/<id>-<name>.html    -> title, actresses, categories
  4. player iframe (mydaddy.cc)  -> <source> MP4 urls read straight from the DOM
                                    (same URLs the player's download button uses)
  5. stream MP4 to downloads/<Actress>/<id>-<title>.mp4 (+ .json metadata),
     then continue with next video / next page / next actress.

State is kept in downloads/state.json so re-running resumes where it stopped.
"""
import argparse, json, platform, re, sys, time
from pathlib import Path
from urllib.parse import urljoin

import requests
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

BASE = "https://hqporner.com"
_OS = "Windows NT 10.0; Win64; x64" if platform.system() == "Windows" else "X11; Linux x86_64"
UA = f"Mozilla/5.0 ({_OS}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
WIN_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                *(f"lpt{i}" for i in range(1, 10))}
QUALITY_ORDER = ["1080", "720", "hd", "360", "sd"]
PLAYER_SEL = ("iframe[src*='/video/'], iframe[src*='flyflv.com/movies/player'], "
              "iframe[src*='hqwo.cc/player'], iframe[src*='/player/']")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def safe(name: str, maxlen=100) -> str:
    """Filesystem-safe name with no spaces: 'abbey brooks' -> 'abbey_brooks'."""
    name = re.sub(r"[^\w]+", "_", name.strip())   # spaces, hyphens, punctuation -> _
    name = name.strip("_")[:maxlen].rstrip("_") or "untitled"
    return f"_{name}" if name.lower() in WIN_RESERVED else name   # CON, NUL... are illegal on Windows


class State:
    def __init__(self, path: Path):
        self.path = path
        self.data = {"done_videos": [], "done_actresses": []}
        if path.exists():
            self.data.update(json.loads(path.read_text(encoding="utf-8")))

    OWN_KEYS = ("done_videos", "done_actresses")

    def save(self):
        # The uploader writes its own keys (uploaded_videos, uploaded_actresses) to this same
        # file, so re-read it and replace only our keys; never overwrite the whole file.
        try:
            current = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(current, dict):
                current = {}
        except (OSError, ValueError):
            current = {}
        for k in self.OWN_KEYS:
            current[k] = self.data[k]
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(current, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def video_done(self, vid): return vid in self.data["done_videos"]
    def actress_done(self, s): return s in self.data["done_actresses"]

    def mark_video(self, vid):
        self.data["done_videos"].append(vid); self.save()

    def mark_actress(self, s):
        self.data["done_actresses"].append(s); self.save()


# ---------------------------------------------------------------- scraping
def get_actresses(page):
    page.goto(f"{BASE}/girls", wait_until="domcontentloaded")
    items = page.eval_on_selector_all(
        'a[href^="/actress/"]',
        "els => els.map(e => [e.getAttribute('href'), e.textContent.trim()])")
    seen, out = set(), []
    for href, name in items:
        slug = href.split("/actress/")[1].strip("/").split("/")[0]
        if slug and slug not in seen:
            seen.add(slug); out.append((slug, name or slug))
    return out


def listing_videos(page):
    return page.eval_on_selector_all(
        "h3.meta-data-title a[href^='/hdporn/']",
        "els => els.map(e => [e.getAttribute('href'), e.textContent.trim()])")


def next_page_url(page):
    href = page.evaluate("""() => {
        const a = [...document.querySelectorAll('ul.pagination a')]
                    .find(a => a.textContent.trim() === 'Next');
        return a ? a.getAttribute('href') : null; }""")
    return urljoin(BASE, href) if href else None


def scrape_video(page, url, referer):
    page.goto(url, wait_until="domcontentloaded", referer=referer)
    page.wait_for_selector(PLAYER_SEL, state="attached", timeout=30000)
    title = page.evaluate("""() => {
        const h = [...document.querySelectorAll('h1.main-h1')]
                    .find(h => !/why do i see it/i.test(h.textContent));
        return h ? h.textContent.trim() : document.title; }""")
    actresses = page.eval_on_selector_all(
        "ul.meta a[href^='/actress/']", "els => els.map(e => e.textContent.trim())")
    categories = page.evaluate("""() => {
        const h = [...document.querySelectorAll('h3')]
                    .find(h => /belongs to the following categories/i.test(h.textContent));
        if (!h) return [];
        return [...h.parentElement.querySelectorAll('a.tag-link')]
                    .map(a => a.textContent.trim()); }""")

    # Player lives in an iframe; its <source> tags hold the direct MP4 urls
    # (the same ones the player's built-in download button offers).
    iframe_el = page.query_selector(PLAYER_SEL)
    frame = iframe_el.content_frame()
    frame.wait_for_selector("video source", state="attached", timeout=30000)
    sources = frame.eval_on_selector_all(
        "video source", "els => els.map(e => [e.getAttribute('src'), e.getAttribute('title')])")
    urls = {}
    for src, t in sources:
        m = re.search(r"/(hd|sd)/[^/]*\.mp4", src) or \
            re.search(r"/(360|480|720|1080|1440|2160)\.mp4", src)
        if m:
            urls[m.group(1)] = urljoin(frame.url, src)
    return {"title": title, "actresses": actresses, "categories": categories,
            "sources": urls, "player": frame.url, "page": url, "_frame": frame, "_page": page}


def ui_pick_source(page, frame, quality):
    """Use the player UI (#flvv_fluid_control_video_source_list items) to select a
    quality, then read the URL the player switched to. Returns (q, url) or None."""
    try:
        items = frame.eval_on_selector_all(
            "#flvv_fluid_control_video_source_list .fluid_video_source_list_item",
            "els => els.map(e => e.id)")
        avail = {re.search(r"flvv_(\d+)p", i).group(1): i for i in items if re.search(r"flvv_(\d+)p", i)}
        if not avail:
            return None
        order = quality_order(quality)
        q = next(q for q in order if q in avail)
        frame.hover("#fluid_video_wrapper_flvv")
        frame.click("#flvv_fluid_control_video_source")
        frame.click(f'[id="{avail[q]}"]')
        frame.wait_for_function(
            f"document.querySelector('#flvv').currentSrc.includes('/{q}.mp4')", timeout=10000)
        return q, urljoin(frame.url, frame.eval_on_selector("#flvv", "v => v.currentSrc"))
    except Exception:
        return None


# ---------------------------------------------------------------- download
def quality_order(quality):
    """720 preferred; older flyflv players only offer hd/sd, so hd is next."""
    if quality == "best":
        return QUALITY_ORDER
    pref = {"720": ["720", "hd", "360", "sd", "1080"],
            "1080": ["1080", "720", "hd", "360", "sd"],
            "360": ["360", "sd", "720", "hd", "1080"]}
    return pref[quality]


def pick_source(sources, quality):
    order = quality_order(quality)
    for q in order:
        if q in sources:
            return q, sources[q]
    raise RuntimeError("no mp4 source found")


def download(url, dest: Path, referer, retries=4):
    part = dest.with_suffix(".mp4.part")
    for attempt in range(1, retries + 1):
        try:
            have = part.stat().st_size if part.exists() else 0
            headers = {"User-Agent": UA, "Referer": referer}
            if have:
                headers["Range"] = f"bytes={have}-"
            with requests.get(url, headers=headers, stream=True, timeout=60) as r:
                if r.status_code == 416:       # already complete
                    break
                r.raise_for_status()
                if have and r.status_code != 206:
                    have = 0                   # server ignored Range; restart
                total = int(r.headers.get("Content-Length", 0)) + have
                mode = "ab" if have else "wb"
                done, last = have, time.time()
                with open(part, mode) as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk); done += len(chunk)
                        if time.time() - last > 5 and total:
                            print(f"\r    {done/1e6:8.1f}/{total/1e6:.1f} MB "
                                  f"({done*100/total:.0f}%)", end="", flush=True)
                            last = time.time()
                print()
                if total and done < total:
                    raise IOError("incomplete download")
            break
        except Exception as e:
            log(f"    download attempt {attempt}/{retries} failed: {e}")
            if attempt == retries:
                raise
            time.sleep(5 * attempt)
    part.replace(dest)   # replace(), not rename(): rename fails on Windows if dest exists


# ---------------------------------------------------------------- buffer limit
def count_videos(out_dir: Path) -> int:
    """Finished .mp4 files currently sitting in the downloads folder."""
    return sum(1 for _ in out_dir.rglob("*.mp4"))


def wait_for_slot(out_dir: Path, limit: int, poll: float):
    """Block until the folder holds fewer than `limit` videos. Another service
    consumes and deletes videos; each deletion frees a slot for the next one."""
    if not limit:
        return
    announced = False
    while count_videos(out_dir) >= limit:
        if not announced:
            log(f"  buffer full ({limit} videos) - waiting for videos to be removed...")
            announced = True
        time.sleep(poll)
    if announced:
        log("  slot free, continuing")


# ---------------------------------------------------------------- main loop
def process_actress(page, slug, name, args, state, out_dir):
    folder = out_dir / safe(name)
    folder.mkdir(parents=True, exist_ok=True)
    url = f"{BASE}/actress/{slug}"
    referer = f"{BASE}/girls"
    pageno, count = 1, 0
    while url:
        page.goto(url, wait_until="domcontentloaded", referer=referer)
        try:
            page.wait_for_selector("h3.meta-data-title a", timeout=15000)
        except PWTimeout:
            log(f"  no videos on {url}"); break
        videos = listing_videos(page)
        nxt = next_page_url(page)
        log(f"[{name}] page {pageno}: {len(videos)} videos")
        for href, _ in videos:
            if args.max_videos and count >= args.max_videos:
                return
            vurl = urljoin(BASE, href)
            vid = re.search(r"/hdporn/(\d+)", href).group(1)
            if state.video_done(vid):
                log(f"  skip {vid} (done)"); continue
            wait_for_slot(out_dir, args.buffer, args.poll)
            try:
                info = scrape_video(page, vurl, referer=url)
                picked = ui_pick_source(info.pop("_page"), info.pop("_frame"), args.quality)
                q, src = picked or pick_source(info["sources"], args.quality)
                fname = f"{vid}-{safe(info['title'])}"
                dest = folder / f"{fname}.mp4"
                log(f"  {vid} '{info['title']}' [{q}{'p' if q.isdigit() else ''}] cats={info['categories']}")
                if not dest.exists():
                    download(src, dest, referer=info["player"])
                info.update(id=vid, quality=q, download_url=src, model=name, file=dest.name)
                (folder / f"{fname}.json").write_text(json.dumps(info, indent=1, ensure_ascii=False),
                                                          encoding="utf-8")
                state.mark_video(vid); count += 1
            except Exception as e:
                log(f"  FAILED {vid}: {e}")
            time.sleep(args.delay)
        if args.max_pages and pageno >= args.max_pages:
            break
        referer, url, pageno = url, nxt, pageno + 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--actress", nargs="*", help="slugs to download (default: all from /girls)")
    ap.add_argument("--quality", default="720", choices=["best", "1080", "720", "360"])
    ap.add_argument("--out", default="downloads")
    ap.add_argument("--max-actresses", type=int, default=0, help="0 = no limit")
    ap.add_argument("--max-pages", type=int, default=0, help="per actress, 0 = all")
    ap.add_argument("--max-videos", type=int, default=0, help="per actress, 0 = all")
    ap.add_argument("--delay", type=float, default=3.0, help="seconds between videos")
    ap.add_argument("--buffer", type=int, default=10,
                    help="max videos kept in the output folder; waits for another "
                         "service to delete some before downloading more (0 = no limit)")
    ap.add_argument("--poll", type=float, default=10.0, help="seconds between buffer checks")
    ap.add_argument("--headed", action="store_true", help="show the browser")
    args = ap.parse_args()

    # Windows consoles default to a legacy codepage; titles may contain any Unicode
    for stream in (sys.stdout, sys.stderr):
        try: stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception: pass

    out_dir = Path(args.out).resolve(); out_dir.mkdir(parents=True, exist_ok=True)
    state = State(out_dir / "state.json")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        ctx = browser.new_context(user_agent=UA)
        page = ctx.new_page()
        page.set_default_timeout(30000)

        girls = get_actresses(page)
        log(f"{len(girls)} actresses listed")
        if args.actress:
            lookup = dict(girls)
            girls = [(s, lookup.get(s, s)) for s in args.actress]
        n = 0
        for slug, name in girls:
            if args.max_actresses and n >= args.max_actresses:
                break
            if state.actress_done(slug):
                log(f"skip actress {name} (done)"); continue
            log(f"=== {name} ({slug}) ===")
            process_actress(page, slug, name, args, state, out_dir)
            if not (args.max_videos or args.max_pages):
                state.mark_actress(slug)
            n += 1
        browser.close()


if __name__ == "__main__":
    main()
