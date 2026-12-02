"""Shared by the four download services (hq, veporn, xhaccess, trendyporn).

All services write FLAT into the same `downloads/` folder (no sub folders). A file name starts with
its site prefix, so each service can tell its own videos apart:

    hq-<id>-<title>.mp4   vp-<id>-<title>.mp4   xh-<id>-<title>.mp4   tp-<id>-<title>.mp4

Quota: every service keeps at most SITE_LIMIT (5) of its own videos in the folder, and all services
together at most TOTAL_LIMIT (20). When the uploader removes a video, the freed slot is taken by the
next download. A video still downloading (.part) already counts.

History lives in downloads/state.json (one list per site, keys below), written under the same
state.json.lock the uploader uses, so the services never overwrite each other's entries.
"""
import json, os, time
from contextlib import contextmanager
from pathlib import Path

SITE_LIMIT = 5
TOTAL_LIMIT = 20
DEFAULT_OUT = Path(__file__).resolve().parent / "downloads"

PREFIX = {"hq": "hq", "veporn": "vp", "xhaccess": "xh", "trendyporn": "tp"}
_COUNTED = {".mp4", ".part", ".ts"}      # finished, in-progress and joined-but-not-remuxed files


def _log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------------------------------------------------------------- quota
def _stems(out_dir: Path, prefix=None) -> set:
    """Distinct video names in the folder (a video may be .mp4.part, .ts.part, .ts, .mp4)."""
    stems = set()
    try:
        for f in out_dir.iterdir():
            if f.is_file() and f.suffix in _COUNTED and (not prefix or f.name.startswith(prefix + "-")):
                stems.add(f.name.split(".")[0])
    except FileNotFoundError:
        pass
    return stems


def count_site(out_dir: Path, prefix: str) -> int:
    return len(_stems(out_dir, prefix))


def count_total(out_dir: Path) -> int:
    return len(_stems(out_dir))


def wait_for_slot(out_dir: Path, prefix: str, site_limit=SITE_LIMIT, total_limit=TOTAL_LIMIT,
                  poll=10.0, on_poll=None, log=_log):
    """Block until this site has < site_limit videos in the folder AND all sites together have
    < total_limit. A limit of 0 disables that check."""
    announced = False
    while True:
        site, total = count_site(out_dir, prefix), count_total(out_dir)
        if not ((site_limit and site >= site_limit) or (total_limit and total >= total_limit)):
            break
        if not announced:
            log(f"  folder full (this site {site}/{site_limit}, all sites {total}/{total_limit}) "
                f"- waiting for the uploader to remove videos...")
            announced = True
        if on_poll:
            on_poll()
        time.sleep(poll)
    if announced:
        log("  slot free, continuing")


def add_limit_args(ap):
    ap.add_argument("--limit", type=int, default=SITE_LIMIT,
                    help=f"max videos of this site kept in the folder (default {SITE_LIMIT}, 0 = no limit)")
    ap.add_argument("--total-limit", type=int, default=TOTAL_LIMIT,
                    help=f"max videos of all sites together (default {TOTAL_LIMIT}, 0 = no limit)")
    ap.add_argument("--poll", type=float, default=10.0, help="seconds between folder checks while full")


# ---------------------------------------------------------------- history (state.json)
@contextmanager
def _lock(path: Path, timeout=30):
    """Cross-process lock (state.json.lock): the same file bot.py and the uploader use."""
    lock = path.with_name("state.json.lock")
    end, acquired = time.time() + timeout, False
    while not acquired:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            acquired = True
        except (FileExistsError, PermissionError):
            try:
                if time.time() - lock.stat().st_mtime > 60:      # left behind by a crash
                    lock.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.time() > end:
                _log("warning: state.json.lock busy for 30s, writing anyway")
                break
            time.sleep(0.1)
    try:
        yield
    finally:
        if acquired:
            lock.unlink(missing_ok=True)


def _read(path: Path) -> dict:
    for attempt in range(30):       # retry while another process is replacing the file
        try:
            cur = json.loads(path.read_text(encoding="utf-8"))
            return cur if isinstance(cur, dict) else {}
        except FileNotFoundError:
            return {}
        except (PermissionError, ValueError):
            if attempt == 29:
                return {}
        time.sleep(0.1)
    return {}


class SiteState:
    """One site's history inside the shared state.json. Only this site's keys are ever written."""

    def __init__(self, path: Path, done_key: str, skipped_key: str = None):
        self.path, self.done_key, self.skipped_key = path, done_key, skipped_key
        cur = _read(path)
        self.done = list(cur.get(done_key, []))
        self.skipped = list(cur.get(skipped_key, [])) if skipped_key else []

    def seen(self, vid) -> bool:
        return vid in self.done or vid in self.skipped

    def _write(self):
        with _lock(self.path):
            cur = _read(self.path)
            for key, mine in ((self.done_key, self.done), (self.skipped_key, self.skipped)):
                if not key:
                    continue
                merged = list(cur.get(key, []))
                merged += [v for v in mine if v not in merged]      # never drop another run's entries
                cur[key] = mine[:] = merged
            tmp = self.path.with_name(f"state.json.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(cur, indent=1, ensure_ascii=False), encoding="utf-8")
            for attempt in range(50):
                try:
                    tmp.replace(self.path)
                    return
                except PermissionError:      # Windows: the uploader has it open for a moment
                    if attempt == 49:
                        raise
                    time.sleep(0.1)

    def mark(self, vid):
        if vid not in self.done:
            self.done.append(vid)
        self._write()

    def mark_skipped(self, vid):
        if vid not in self.skipped:
            self.skipped.append(vid)
        self._write()
