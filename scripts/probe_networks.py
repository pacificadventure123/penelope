"""Quick concurrent prober for verifying candidate English-speaking live networks (HLS + YouTube)."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.videos.live_networks import _extract_watch_meta
from backend.videos.service import _HEADERS, _search_youtube


async def probe_candidate(client: httpx.AsyncClient, item: dict) -> dict:
    nid = item["id"]
    name = item["name"]

    for u in item.get("hls_urls") or []:
        try:
            r = await client.get(u, timeout=8.0)
            if r.status_code == 200 and "#EXTM3U" in r.text:
                return {"id": nid, "name": name, "ok": True, "kind": "HLS", "target": u}
        except Exception:
            pass

    handle = item.get("handle")
    if handle:
        try:
            r = await client.get(f"https://www.youtube.com/@{handle}/live", timeout=10.0)
            if r.status_code == 200:
                live, vid, title = _extract_watch_meta(r.text)
                if live and vid:
                    return {
                        "id": nid,
                        "name": name,
                        "ok": True,
                        "kind": "YT_HANDLE",
                        "target": vid,
                        "title": title[:60],
                    }
        except Exception:
            pass

    q = item.get("fallback_query")
    if q:
        try:
            vids = await _search_youtube(q, live_only=True, limit=4)
            terms = [t.lower() for t in item.get("match_terms") or []]
            for v in vids:
                ch = str(v.get("channel") or "").lower()
                ti = str(v.get("title") or "").lower()
                if terms and not any(t in ch or t in ti for t in terms):
                    continue
                vid = v["video_id"]
                r = await client.get(f"https://www.youtube.com/watch?v={vid}", timeout=8.0)
                live, _, title = _extract_watch_meta(r.text)
                if live:
                    return {
                        "id": nid,
                        "name": name,
                        "ok": True,
                        "kind": "YT_SEARCH",
                        "target": vid,
                        "channel": v.get("channel", ""),
                        "title": title[:60],
                    }
        except Exception:
            pass

    return {"id": nid, "name": name, "ok": False, "kind": "OFFLINE", "target": ""}


async def run(candidates: list[dict]) -> None:
    sem = asyncio.Semaphore(6)
    async with httpx.AsyncClient(headers=_HEADERS, follow_redirects=True) as client:
        async def _one(it: dict) -> dict:
            async with sem:
                return await probe_candidate(client, it)

        res = await asyncio.gather(*(_one(c) for c in candidates))
    for r in res:
        status = "LIVE" if r["ok"] else "OFF "
        print(f"[{status}] {r['id']:16s} | {r['kind']:9s} | {r['name']} -> {r.get('target','')} {r.get('title','')}")


if __name__ == "__main__":
    data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    asyncio.run(run(data))
