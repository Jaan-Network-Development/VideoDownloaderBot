#!/usr/bin/env python3
"""Compare average download speed of hqporner vs veporn.

For each site it resolves the real MP4 url of a few videos (using the same scraping code as the
bots), streams the first --mb megabytes of each (nothing is saved) and reports MB/s and Mbit/s.

  python speedtest.py                 # 3 samples x 30 MB per site
  python speedtest.py --samples 5 --mb 50
"""
import argparse, statistics, sys, time
from urllib.parse import urljoin

import requests
from playwright.sync_api import sync_playwright

import bot, veporn_bot


def hq_urls(page, n):
    slug = bot.get_actresses(page)[0][0]
    page.goto(f"{bot.BASE}/actress/{slug}", wait_until="domcontentloaded")
    page.wait_for_selector("h3.meta-data-title a")
    out = []
    for href, _ in bot.listing_videos(page)[:n]:
        info = bot.scrape_video(page, urljoin(bot.BASE, href), referer=bot.BASE)
        picked = bot.ui_pick_source(info.pop("_page"), info.pop("_frame"), "720")
        q, src = picked or bot.pick_source(info["sources"], "720")
        out.append((src, info["player"]))
    return out


def vp_urls(page, n):
    veporn_bot.open_latest(page)
    hrefs = veporn_bot.card_links(page)[:n]
    return [(veporn_bot.scrape_video(page, urljoin(veporn_bot.BASE, h))["download_url"],
             veporn_bot.BASE + "/") for h in hrefs]


def measure(url, referer, mb, ua):
    limit = mb * 1_000_000
    got, t0 = 0, None
    with requests.get(url, headers={"User-Agent": ua, "Referer": referer}, stream=True, timeout=60) as r:
        r.raise_for_status()
        t0 = time.time()                      # start after headers: excludes connect/TTFB
        for chunk in r.iter_content(1 << 18):
            got += len(chunk)
            if got >= limit:
                break
    return got / (time.time() - t0) / 1e6     # MB/s


def run(name, urls, mb, ua):
    speeds = []
    for i, (u, ref) in enumerate(urls, 1):
        try:
            s = measure(u, ref, mb, ua); speeds.append(s)
            print(f"  {name} sample {i}: {s:6.2f} MB/s ({s*8:6.1f} Mbit/s)", flush=True)
        except Exception as e:
            print(f"  {name} sample {i}: FAILED {e}", flush=True)
    return speeds


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--samples", type=int, default=3, help="videos tested per site")
    ap.add_argument("--mb", type=int, default=30, help="MB streamed per sample")
    args = ap.parse_args()
    for s in (sys.stdout, sys.stderr):
        try: s.reconfigure(encoding="utf-8", errors="replace")
        except Exception: pass

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_context(user_agent=bot.UA).new_page(); page.set_default_timeout(30000)
        print("Resolving video urls...", flush=True)
        sites = {"hqporner": hq_urls(page, args.samples), "veporn": vp_urls(page, args.samples)}
        browser.close()

    results = {}
    for name, urls in sites.items():
        print(f"{name}:")
        results[name] = run(name, urls, args.mb, bot.UA)

    print("\n=== Average download speed ===")
    for name, sp in results.items():
        if sp:
            print(f"{name:9s} avg {statistics.mean(sp):6.2f} MB/s ({statistics.mean(sp)*8:6.1f} Mbit/s)"
                  f"  min {min(sp):.2f}  max {max(sp):.2f}  n={len(sp)}")
        else:
            print(f"{name:9s} no successful samples")
    if all(results.values()):
        a, b = (statistics.mean(v) for v in results.values())
        fast, slow = ("hqporner", "veporn") if a > b else ("veporn", "hqporner")
        print(f"-> {fast} is {max(a,b)/min(a,b):.2f}x faster than {slow}")


if __name__ == "__main__":
    main()
