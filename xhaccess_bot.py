#!/usr/bin/env python3
"""xhaccess.com channel downloader (HTTP scraping, no browser needed) - separate from the other bots.

Flow, per channel (e.g. https://xhaccess.com/channels/tuktuk-patrol):
  1. read channel pages /channels/<slug>, /channels/<slug>/2 ... : the server embeds the video
     list and the page count in `window.initials` (JSON inside the HTML)
  2. open each video page, take the signed HLS master playlist (m3u8) from its HTML
  3. pick the best quality up to --quality, download all segments (parallel) and join them into
     one full-length .mp4 (H.264/AAC MP4, plays everywhere; ffmpeg - system or the bundled imageio-ffmpeg - joins the segments)
  4. save downloads_xhaccess/<channel>/<id>-<title>.mp4 (+ .json metadata)

Resumable: state.json lists finished videos; an interrupted video resumes from its segment.
Usage:
  python xhaccess_bot.py https://xhaccess.com/channels/tuktuk-patrol
  python xhaccess_bot.py tuktuk-patrol other-channel --quality 720 --max-videos 5
Only videos with the "full video" badge are downloaded (add --all-videos for every video).
"""
import argparse, json, platform, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin

import requests

BASE = "https://xhaccess.com"
_OS = "Windows NT 10.0; Win64; x64" if platform.system() == "Windows" else "X11; Linux x86_64"
UA = f"Mozilla/5.0 ({_OS}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
HEADERS = {"User-Agent": UA, "Referer": BASE + "/", "Accept-Language": "en-US,en;q=0.9"}
WIN_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                *(f"lpt{i}" for i in range(1, 10))}
INITIALS_RE = re.compile(r"window\.initials\s*=\s*(\{.*?\});\s*</script>", re.S)
M3U8_RE = re.compile(r"https://[^\"'\\ ]+/_TPL_\.av1\.mp4\.m3u8")

session = requests.Session()
session.headers.update(HEADERS)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def safe(name: str, maxlen=100) -> str:
    name = re.sub(r"[^\w]+", "_", name.strip()).strip("_")[:maxlen].rstrip("_") or "untitled"
    return f"_{name}" if name.lower() in WIN_RESERVED else name


def get(url, **kw):
    """GET with retries."""
    last = None
    for attempt in range(1, 5):
        try:
            r = session.get(url, timeout=30, **kw)
            if r.status_code == 404:
                return r
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            last = e
            time.sleep(2 * attempt)
    raise last


def initials(html: str) -> dict:
    m = INITIALS_RE.search(html)
    if not m:
        raise RuntimeError("window.initials not found (site layout changed or request blocked)")
    return json.loads(m.group(1))


class State:
    def __init__(self, path: Path):
        self.path, self.done = path, []
        if path.exists():
            try:
                self.done = json.loads(path.read_text(encoding="utf-8")).get("done_xhaccess", [])
            except ValueError:
                pass

    def mark(self, vid):
        self.done.append(vid)
        try:
            cur = json.loads(self.path.read_text(encoding="utf-8"))
            cur = cur if isinstance(cur, dict) else {}
        except (OSError, ValueError):
            cur = {}
        cur["done_xhaccess"] = self.done
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cur, indent=1), encoding="utf-8")
        tmp.replace(self.path)


# ---------------------------------------------------------------- scraping
def channel_slug(arg: str) -> str:
    m = re.search(r"/channels/([^/?#]+)", arg)
    return m.group(1) if m else arg.strip("/ ")


def channel_videos(slug):
    """Yield video dicts (newest listing order of the site) for every page of a channel."""
    page, last = 1, 1
    while page <= last:
        url = f"{BASE}/channels/{slug}" + (f"/{page}" if page > 1 else "")
        r = get(url)
        if r.status_code == 404:
            raise RuntimeError(f"channel '{slug}' not found")
        d = initials(r.text)
        lp = d["layoutPage"]
        last = (lp.get("paginationProps") or {}).get("lastPageNumber", 1)
        items = lp["videoListProps"]["videoThumbProps"]
        log(f"[{slug}] page {page}/{last}: {len(items)} videos")
        for it in items:
            if it.get("videoType", "video") == "video":
                yield it
        page += 1


def scrape_video(url):
    r = get(url)
    d = initials(r.text)
    vm = d["videoModel"]
    m = M3U8_RE.search(r.text)
    if not m:
        raise RuntimeError("no HLS playlist found on video page")
    return {
        "id": vm["id"], "slug": vm["idHashSlug"], "title": vm["title"], "duration": vm["duration"],
        "created": vm.get("created"), "views": vm.get("views"), "page": url,
        "description": vm.get("description"), "master": m.group(0),
    }


# ---------------------------------------------------------------- download
def listed_variants(master_url):
    """{height: playlist url} as listed inside the master playlist itself (some videos list only
    AV1 variants there, each with its own signed address)."""
    out = {}
    try:
        lines = session.get(master_url, timeout=30).text.splitlines()
    except requests.RequestException:
        return out
    for i, line in enumerate(lines):
        m = re.search(r"RESOLUTION=\d+x(\d+)", line)
        if m and i + 1 < len(lines) and lines[i + 1].strip() and not lines[i + 1].startswith("#"):
            out[int(m.group(1))] = urljoin(master_url, lines[i + 1].strip())
    return out


def pick_variant(master_url, max_height):
    """Best quality <= max_height: the H.264 playlist beside the master if it answers (the master
    only advertises up to 480p there, but 720p/1080p exist), else the variant the master itself
    lists (AV1 for some videos). Qualities answering 403/404 are skipped."""
    base = master_url.replace("_TPL_.av1.mp4.m3u8", "")
    listed = listed_variants(master_url)
    for h in sorted({1080, 720, 480, 240, 144} | set(listed), reverse=True):
        if h > max_height:
            continue
        for url in (f"{base}{h}p.h264.mp4.m3u8", listed.get(h)):
            if not url:
                continue
            try:
                r = session.get(url, timeout=30)
            except requests.RequestException:
                continue
            if r.status_code == 200 and "#EXTINF" in r.text:
                return url, h
    raise RuntimeError("no suitable quality found")


def ffmpeg_exe():
    import shutil
    if shutil.which("ffmpeg"):
        return "ffmpeg"
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def remux(ts: Path, dest: Path):
    """MPEG-TS -> standard MP4 (stream copy, no re-encode)."""
    import subprocess
    tmp = dest.with_suffix(".mp4.tmp")
    r = subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(ts), "-c", "copy",
                        "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart", "-f", "mp4", str(tmp)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg failed: {r.stderr[-300:]}")
    tmp.replace(dest)
    ts.unlink()


def download_hls(playlist_url, dest: Path, workers=8, retries=3):
    """Download all segments of a VOD playlist, in order, into dest (fMP4: init + segments).
    Progress (segments written + file size) is kept beside the .part file so it can resume."""
    if dest.with_suffix(".ts").exists():          # joined earlier, remux was interrupted
        return remux(dest.with_suffix(".ts"), dest)
    text = get(playlist_url).text
    init = re.search(r'#EXT-X-MAP:URI="([^"]+)"', text)
    segs = [urljoin(playlist_url, s) for s in re.findall(r"^(?!#)\S+", text, re.M)]
    if not segs:
        raise RuntimeError("playlist has no segments")
    part, prog = dest.with_suffix(".ts.part"), dest.with_suffix(".ts.progress")
    n_done = 0
    if part.exists() and prog.exists():
        try:
            n_done, size = json.loads(prog.read_text())
            with open(part, "r+b") as f:
                f.truncate(size)
        except (OSError, ValueError):
            n_done = 0
    if n_done == 0:
        part.write_bytes(b"")
        if init:
            part.write_bytes(get(urljoin(playlist_url, init.group(1))).content)

    def fetch(u):
        for attempt in range(1, retries + 1):
            try:
                return get(u).content
            except requests.RequestException:
                if attempt == retries:
                    raise
                time.sleep(2 * attempt)

    total, last_print = len(segs), time.time()
    with ThreadPoolExecutor(workers) as pool, open(part, "ab") as f:
        while n_done < total:
            batch = segs[n_done:n_done + workers * 3]
            for data in pool.map(fetch, batch):      # map keeps order
                f.write(data)
                n_done += 1
            f.flush()
            prog.write_text(json.dumps([n_done, part.stat().st_size]))
            if time.time() - last_print > 5:
                print(f"\r    {n_done}/{total} segments ({n_done * 100 // total}%) "
                      f"{part.stat().st_size / 1e6:.0f} MB", end="", flush=True)
                last_print = time.time()
    print()
    prog.unlink(missing_ok=True)
    ts = dest.with_suffix(".ts")
    part.replace(ts)
    remux(ts, dest)


# ---------------------------------------------------------------- main
def process_video(it, channel, out_dir, state, quality, min_seconds):
    vid = str(it["id"])
    if vid in state.done:
        return "done"
    if min_seconds and it["duration"] < min_seconds:
        log(f"  skip {vid} '{it['title']}' ({it['duration'] // 60} min < minimum)")
        return "short"
    folder = out_dir / safe(channel)
    folder.mkdir(parents=True, exist_ok=True)
    fname = f"{vid}-{safe(it['title'])}"
    dest = folder / f"{fname}.mp4"
    for attempt in range(1, 4):          # fresh signed URLs on every attempt; download resumes
        try:
            info = scrape_video(it["pageURL"])
            variant, height = pick_variant(info["master"], quality)
            log(f"  {vid} '{info['title']}' {info['duration'] // 60} min, {height}p")
            if not dest.exists():
                download_hls(variant, dest)
            info.update(channel=channel, file=dest.name, quality=f"{height}p")
            info.pop("master")
            (folder / f"{fname}.json").write_text(
                json.dumps(info, indent=1, ensure_ascii=False), encoding="utf-8")
            state.mark(vid)
            return "ok"
        except Exception as e:
            log(f"    attempt {attempt}/3 failed: {e}")
            time.sleep(5 * attempt)
    log(f"  FAILED {vid}")
    return "failed"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("channels", nargs="+", help="channel URL(s) or slug(s), e.g. tuktuk-patrol")
    ap.add_argument("--out", default="downloads_xhaccess")
    ap.add_argument("--quality", type=int, default=1080, help="max height, best available up to this (default 1080)")
    ap.add_argument("--max-videos", type=int, default=0, help="per channel, 0 = all")
    ap.add_argument("--min-minutes", type=float, default=0, help="skip videos shorter than this (default: none)")
    ap.add_argument("--delay", type=float, default=2.0, help="seconds between videos")
    ap.add_argument("--all-videos", action="store_true",
                    help='also download videos without the "full video" badge (default: badge only)')
    args = ap.parse_args()

    for stream in (sys.stdout, sys.stderr):
        try: stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception: pass

    out_dir = Path(args.out).resolve(); out_dir.mkdir(parents=True, exist_ok=True)
    state = State(out_dir / "state.json")
    for arg in args.channels:
        slug, n = channel_slug(arg), 0
        for it in channel_videos(slug):
            if args.max_videos and n >= args.max_videos:
                break
            if not (args.all_videos or it.get("hasProducerBadge")):
                continue      # only videos carrying the "full video" badge
            res = process_video(it, slug, out_dir, state, args.quality, args.min_minutes * 60)
            if res in ("ok", "failed"):
                n += 1
                time.sleep(args.delay)
        log(f"[{slug}] finished")


if __name__ == "__main__":
    main()
