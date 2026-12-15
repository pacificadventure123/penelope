"""
Discovers and live-verifies free, legal, open-internet English FTA/FAST Movie channels
and Satellite/Broadcast TV networks from the open-source iptv-org English directory.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend.videos.live_networks import LIVE_NETWORKS


def parse_m3u(text: str) -> list[dict]:
    lines = text.splitlines()
    out: list[dict] = []
    for i in range(len(lines) - 1):
        meta = lines[i]
        url = lines[i + 1].strip()
        if not meta.startswith("#EXTINF") or not url.startswith("https://"):
            continue
        low_meta = meta.lower()
        if "[geo-blocked]" in low_meta or "[not 24/7]" in low_meta:
            continue
        name = meta.split(",")[-1].strip()
        m_grp = re.search(r'group-title="([^"]+)"', meta)
        group = m_grp.group(1) if m_grp else ""
        # Strip resolution suffix for clean display name
        clean_name = re.sub(r"\s*\(\d+p\)\s*", " ", name).strip()
        out.append({"name": clean_name, "raw_name": name, "group": group, "url": url})
    return out


async def verify_streams(candidates: list[dict], limit: int = 80) -> list[dict]:
    sem = asyncio.Semaphore(16)
    verified: list[dict] = []
    async with httpx.AsyncClient(
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
        timeout=7.0,
        follow_redirects=True,
    ) as client:

        async def _check(item: dict) -> None:
            async with sem:
                try:
                    r = await client.get(item["url"])
                    if r.status_code == 200 and "#EXTM3U" in r.text:
                        verified.append(item)
                except Exception:
                    pass

        await asyncio.gather(*(_check(c) for c in candidates[:limit]))
    return verified


async def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "both"
    offset = int(sys.argv[2]) if len(sys.argv) > 2 else 0

    existing_names = {n["name"].lower() for n in LIVE_NETWORKS}
    existing_urls = {u for n in LIVE_NETWORKS for u in (n.get("hls_urls") or [])}

    r = httpx.get(
        "https://iptv-org.github.io/iptv/languages/eng.m3u",
        timeout=25.0,
        follow_redirects=True,
    )
    r.raise_for_status()
    all_items = parse_m3u(r.text)

    def _fresh(it: dict) -> bool:
        return it["url"] not in existing_urls and it["name"].lower() not in existing_names

    movies = [
        it
        for it in all_items
        if _fresh(it)
        and (
            "movies" in it["group"].lower()
            or any(
                k in it["name"].lower()
                for k in (
                    "movie",
                    "cinema",
                    "amc ",
                    "filmrise",
                    "cinevault",
                    "miramax",
                    "lionsgate",
                    "hallmark",
                    "mgm",
                    "shout!",
                    "rifftrax",
                    "mst3k",
                    "grjngo",
                    "horror",
                    "western",
                    "thriller",
                )
            )
        )
    ]

    networks = [
        it
        for it in all_items
        if _fresh(it)
        and it not in movies
        and any(
            g in it["group"].lower()
            for g in ("news", "business", "weather", "science", "documentary", "sports", "general", "entertainment")
        )
    ]

    print(f"Catalog total fresh: movies={len(movies)}, networks={len(networks)}")

    if mode == "british":
        # Merge both the English catalog (matching UK keywords) and the dedicated UK country playlist
        uk_r = httpx.get(
            "https://iptv-org.github.io/iptv/countries/uk.m3u",
            timeout=25.0,
            follow_redirects=True,
        )
        uk_country_items = parse_m3u(uk_r.text) if uk_r.status_code == 200 else []
        uk_keys = (
            "bbc", "british", "britbox", "itv", "uk ", " gb", "(uk)", "united kingdom",
            "doctor who", "sherlock", "midsomer", "mr bean", "mr. bean", "top gear",
            "great!", "channel 4", "channel 5", "sky ", "sitcoms gb", "comedy gb",
            "drama gb", "downton", "monty python", "fawlty", "benny hill", "gordon ramsay",
            "kitchen nightmares", "hell's kitchen", "agatha", "poirot", "marple",
            "call the midwife", "death in paradise", "father brown", "doc martin",
            "peep show", "taskmaster", "london", "talktv", "gb news", "scotland",
            "crime", "mystery", "antiques roadshow", "silent witness", "luther",
            "classic comedy", "uktv", "channel 4", "more4", "e4 ", "film4", "dave ",
        )
        seen_u: set[str] = set()
        uk_cands: list[dict] = []
        for it in uk_country_items + [
            x for x in all_items if any(k in x["name"].lower() or k in x["url"].lower() for k in uk_keys)
        ]:
            if _fresh(it) and it["url"] not in seen_u:
                seen_u.add(it["url"])
                uk_cands.append(it)
        v_uk = await verify_streams(uk_cands[offset:], limit=120)
        print(f"\n=== VERIFIED LIVE BRITISH TV CHANNELS ({len(v_uk)} of {len(uk_cands)}) ===")
        for x in v_uk[:45]:
            print(f"  [UK | {x['group'][:16]:16s}] {x['name']:36s} | {x['url']}")
        return

    if mode == "hd":
        hd_cands = [
            it
            for it in all_items
            if _fresh(it) and ("(1080p)" in it["raw_name"] or "(1080i)" in it["raw_name"])
        ]
        v_hd = await verify_streams(hd_cands[offset:], limit=90)
        print(f"\n=== VERIFIED LIVE 1080p HD CHANNELS ({len(v_hd)} of {len(hd_cands)}) ===")
        for x in v_hd[:35]:
            print(f"  [1080p | {x['group'][:14]:14s}] {x['name']:34s} | {x['url']}")
        return

    if mode == "majors":
        brand_keys = (
            "comet", "grit", "ion ", "court tv", "cheddar", "scripps", "weathernation",
            "red bull", "paramount", "miramax", "mgm", "sony ", "lionsgate", "hallmark",
            "filmrise", "cinevault", "shout", "rifftrax", "mst3k", "pbs", "c-span",
            "nfl", "nhl", "mlb", "tennis", "ufc", "pluto tv", "curiosity", "smithsonian",
            "history", "real stories", "timeline", "bbc ", "fox soul", "nbc ", "cbs ",
            "abc ", "hbo", "showtime", "starz", "cinemax", "amc", "tcm", "fx ", "syfy",
            "usa network", "tnt", "tbs", "espn", "discovery", "nat geo", "national geographic",
            "animal planet", "a&e", "bravo", "comedy central", "mtv", "vh1", "bet ",
        )
        majors = [it for it in all_items if _fresh(it) and any(k in it["name"].lower() for k in brand_keys)]
        v_maj = await verify_streams(majors[offset:], limit=100)
        print(f"\n=== VERIFIED LIVE MAJOR BRANDS ({len(v_maj)} of {len(majors)}) ===")
        for x in v_maj[:45]:
            print(f"  [{x['group'][:16]:16s}] {x['name']:36s} | {x['url']}")
        return

    if mode in ("both", "movies"):
        v_movies = await verify_streams(movies[offset:], limit=60)
        print(f"\n=== VERIFIED LIVE MOVIES ({len(v_movies)}) ===")
        for m in v_movies[:25]:
            print(f"  [MOVIE] {m['name']:36s} | {m['group']:16s} | {m['url']}")

    if mode in ("both", "networks"):
        v_nets = await verify_streams(networks[offset:], limit=60)
        print(f"\n=== VERIFIED LIVE NETWORKS ({len(v_nets)}) ===")
        for n in v_nets[:25]:
            print(f"  [NET  ] {n['name']:36s} | {n['group']:16s} | {n['url']}")


if __name__ == "__main__":
    asyncio.run(main())
