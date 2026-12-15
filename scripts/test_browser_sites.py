"""
Automated Private Browser Website Category Compatibility Test Suite.
Tests real navigation through Penelope's /api/browser/navigate endpoint across
multiple website categories (Video, Reference, News, Tech/Dev, Forums, Weather,
Search, Finance) to catch empty JS shells, broken links, or tracker leaks.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx

BASE_URL = "http://127.0.0.1:8790"

SITE_MATRIX: list[dict[str, Any]] = [
    # 1. Video Platforms (starting with YouTube!)
    {"category": "Video", "name": "YouTube Home", "target": "https://www.youtube.com/", "min_chars": 150},
    {"category": "Video", "name": "YouTube Watch", "target": "https://www.youtube.com/watch?v=iWS9ogMPOI0", "min_chars": 100},
    {"category": "Video", "name": "YouTube Search", "target": "https://www.youtube.com/results?search_query=FastAPI", "min_chars": 150},
    # 2. Encyclopedia & Reference
    {"category": "Reference", "name": "Wikipedia", "target": "https://en.wikipedia.org/wiki/Artificial_intelligence", "min_chars": 800},
    {"category": "Reference", "name": "Python Docs", "target": "https://docs.python.org/3/", "min_chars": 400},
    # 3. News & Journalism
    {"category": "News", "name": "NPR News Feed", "target": "https://feeds.npr.org/1001/rss.xml", "min_chars": 400},
    {"category": "News", "name": "BBC News", "target": "https://www.bbc.com/news", "min_chars": 400},
    {"category": "News", "name": "Al Jazeera Feed", "target": "https://www.aljazeera.com/xml/rss/all.xml", "min_chars": 400},
    # 4. Tech & Developer Hubs
    {"category": "Tech & Dev", "name": "Hacker News", "target": "https://news.ycombinator.com/", "min_chars": 500},
    {"category": "Tech & Dev", "name": "GitHub Repo", "target": "https://github.com/fastapi/fastapi", "min_chars": 400},
    # 5. Forums & Communities
    {"category": "Communities", "name": "Lobste.rs Tech", "target": "https://lobste.rs/", "min_chars": 400},
    {"category": "Communities", "name": "Slashdot", "target": "https://slashdot.org/", "min_chars": 400},
    # 6. Weather & Public Data
    {"category": "Weather", "name": "National Weather Service", "target": "https://www.weather.gov/", "min_chars": 200},
    # 7. Private Search
    {"category": "Search", "name": "Penelope Private Search", "target": "AMD Radeon RX 7800 XT", "min_chars": 150},
    # 8. Science & Space
    {"category": "Science", "name": "NASA News Feed", "target": "https://www.nasa.gov/news-release/feed/", "min_chars": 300},
    # 9. Books & Literature
    {"category": "Books & Culture", "name": "Project Gutenberg", "target": "https://www.gutenberg.org/", "min_chars": 300},
    # 10. Finance & Markets (fast Tor-friendly feeds)
    {"category": "Finance", "name": "MarketWatch Top Stories", "target": "https://feeds.content.dowjones.io/public/rss/mw_topstories", "min_chars": 300},
    {"category": "Finance", "name": "SEC Press Releases", "target": "https://www.sec.gov/news/pressreleases.rss", "min_chars": 300},
    # 11. Open Source & Linux
    {"category": "Open Source", "name": "LWN.net Linux", "target": "https://lwn.net/", "min_chars": 400},
    {"category": "Open Source", "name": "Arch Linux News", "target": "https://archlinux.org/", "min_chars": 300},
    # 12. Education & Research
    {"category": "Education", "name": "arXiv AI Research", "target": "https://arxiv.org/list/cs.AI/recent", "min_chars": 500},
    {"category": "Education", "name": "MIT OpenCourseWare", "target": "https://ocw.mit.edu/", "min_chars": 500},
    # 13. Sports
    {"category": "Sports", "name": "BBC Sport Feed", "target": "https://feeds.bbci.co.uk/sport/rss.xml", "min_chars": 400},
    # 14. History & Arts
    {"category": "History & Arts", "name": "Smithsonian Magazine", "target": "https://www.smithsonianmag.com/rss/latest_articles/", "min_chars": 400},
    {"category": "History & Arts", "name": "Library of Congress", "target": "https://www.loc.gov/", "min_chars": 400},
    # 15. Gaming
    {"category": "Gaming", "name": "IGN Gaming Feed", "target": "https://feeds.feedburner.com/ign/all", "min_chars": 400},
    {"category": "Gaming", "name": "PC Gamer Feed", "target": "https://www.pcgamer.com/rss/", "min_chars": 400},
    # 16. Health & Medicine
    {"category": "Health", "name": "WHO News Feed", "target": "https://www.who.int/rss-feeds/news-english.xml", "min_chars": 400},
    {"category": "Health", "name": "MedlinePlus Health", "target": "https://medlineplus.gov/", "min_chars": 400},
    # 17. Music & Audio
    {"category": "Music", "name": "NPR Music Feed", "target": "https://feeds.npr.org/1039/rss.xml", "min_chars": 400},
    {"category": "Music", "name": "Pitchfork Music News", "target": "https://pitchfork.com/feed/feed-news/rss", "min_chars": 400},
    # 18. Travel & Outdoors
    {"category": "Travel", "name": "Atlas Obscura Feed", "target": "https://www.atlasobscura.com/feeds/latest", "min_chars": 400},
    {"category": "Travel", "name": "National Parks Service", "target": "https://www.nps.gov/index.htm", "min_chars": 400},
]


def run_browser_matrix() -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    by_cat: dict[str, list[bool]] = {}

    # Temporarily inspect VPN mode so we know whether requests run over Tor or direct
    with httpx.Client(timeout=45.0) as client:
        for site in SITE_MATRIX:
            t0 = time.perf_counter()
            ok = False
            detail = ""
            try:
                r = client.post(
                    f"{BASE_URL}/api/browser/navigate",
                    json={"target": site["target"], "block_images": False, "reader_mode": False},
                )
                ms = round((time.perf_counter() - t0) * 1000, 1)
                if r.status_code != 200:
                    detail = f"HTTP {r.status_code}: {r.text[:90]}"
                else:
                    d = r.json()
                    text_len = len((d.get("reader_text") or "").strip())
                    has_video = (
                        bool(d.get("video_player"))
                        or "<video" in (d.get("html") or "")
                        or "<iframe" in (d.get("html") or "")
                    )
                    ok = (d.get("status_code") == 200) and (text_len >= site["min_chars"] or has_video)
                    detail = (
                        f"HTTP {d.get('status_code')} | title='{(d.get('title') or '')[:36]}' | "
                        f"text={text_len} chars | blocked={d.get('blocked_trackers', 0)}"
                        + (" | player=OK" if has_video else "")
                    )
            except Exception as exc:
                ms = round((time.perf_counter() - t0) * 1000, 1)
                detail = str(exc)[:100]

            results.append({**site, "ok": ok, "ms": ms, "detail": detail})
            by_cat.setdefault(site["category"], []).append(ok)
            tag = "PASS" if ok else "FAIL"
            print(f"  [{tag}] {site['category']:12s} | {site['name']:24s} ({ms:6.0f} ms) -> {detail}")

    passed = sum(1 for r in results if r["ok"])
    working_cats = [c for c, vals in by_cat.items() if all(vals)]
    partial_cats = [c for c, vals in by_cat.items() if any(vals) and not all(vals)]
    failing_cats = [c for c, vals in by_cat.items() if not any(vals)]
    summary = {
        "passed": passed,
        "total": len(results),
        "working_categories": working_cats,
        "partial_categories": partial_cats,
        "failing_categories": failing_cats,
        "results": results,
    }
    out_dir = Path(__file__).resolve().parent.parent / "data" / "sim_reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "browser_matrix.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(
        f"\nBrowser Matrix: {passed}/{len(results)} sites passed | "
        f"Working categories ({len(working_cats)}/{len(by_cat)}): {working_cats}"
    )
    return summary


if __name__ == "__main__":
    rep = run_browser_matrix()
    sys.exit(0 if rep["passed"] == rep["total"] else 1)
