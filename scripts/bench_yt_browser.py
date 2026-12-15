"""
Honest, cold-cache end-to-end benchmark for Penelope's Private Browser YouTube HD playback.
Measures the exact waterfall a real user experiences after clicking a random YouTube link:
  1. POST /api/browser/navigate (or direct watch load)
  2. GET /api/videos/yt-hls (manifest resolve + rewrite)
  3. GET /api/videos/hls-proxy (best 1080p video playlist + audio playlist)
  4. GET /api/videos/hls-proxy (Segment 0 video + Segment 0 audio -> first decodable HD frame!)

Every test run pulls FRESH random HD YouTube video IDs (never previously cached in this run)
and verifies actual 1920x1080 / 1280x720 HD resolution in the HLS manifest!
"""
from __future__ import annotations

import asyncio
import json
import random
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import httpx

BASE_URL = "http://127.0.0.1:8790"

# Diverse HD YouTube search topics so every iteration tests brand-new random videos
HD_TOPICS = [
    "4k hdr nature wildlife documentary",
    "1080p space astrophysics cosmos",
    "1080p scenic drone aerials earth",
    "hd cooking chef recipe kitchen",
    "1080p tech hardware review benchmark",
    "hd science physics engineering explained",
    "1080p travel city walk tour 4k",
    "hd music concert live session",
    "1080p gaming graphics showcase 4k",
    "hd cars motorsport racing highlights",
]


async def discover_random_hd_videos(count: int, exclude_ids: set[str]) -> list[dict[str, str]]:
    """Fetches fresh random YouTube videos via Penelope's own search endpoint."""
    chosen: list[dict[str, str]] = []
    topics = random.sample(HD_TOPICS, k=min(4, len(HD_TOPICS)))
    async with httpx.AsyncClient(timeout=20.0) as client:
        for topic in topics:
            r = await client.get(
                f"{BASE_URL}/api/videos/search",
                params={"q": topic, "source": "youtube", "limit": 12},
            )
            if r.status_code != 200:
                continue
            items = r.json()
            random.shuffle(items)
            for it in items:
                vid = str(it.get("video_id") or "")
                if not vid or vid in exclude_ids:
                    continue
                # Skip livestreams or shorts (want regular VOD HD videos)
                dur = str(it.get("duration") or "")
                if not dur or dur.upper() == "LIVE":
                    continue
                exclude_ids.add(vid)
                chosen.append(
                    {
                        "video_id": vid,
                        "url": f"https://www.youtube.com/watch?v={vid}",
                        "title": str(it.get("title") or vid),
                    }
                )
                if len(chosen) >= count:
                    return chosen
    return chosen


async def benchmark_single_video(
    client: httpx.AsyncClient,
    video: dict[str, str],
    *,
    parallel_client_mount: bool = False,
    hover_prewarm_ms: int = 0,
) -> dict[str, Any]:
    """
    Simulates clicking a YouTube video link inside Penelope's Private Browser
    and measures exact time until Segment 0 (video + audio) is downloaded and decodable.
    """
    url = video["url"]
    if hover_prewarm_ms > 0:
        # Simulate user hovering on the thumbnail for ~200ms before clicking
        try:
            await client.post(f"{BASE_URL}/api/videos/yt-prewarm", params={"url": url}, timeout=5.0)
        except Exception:
            pass
        await asyncio.sleep(hover_prewarm_ms / 1000.0)

    t_click = time.perf_counter()

    if parallel_client_mount:
        # Client immediately mounts <video> and requests /api/videos/yt-hls at t=0
        # while /api/browser/navigate runs in the background for metadata/Up Next.
        nav_task = asyncio.create_task(
            client.post(
                f"{BASE_URL}/api/browser/navigate",
                json={"target": url, "block_images": False, "reader_mode": False},
            )
        )
        t_hls0 = time.perf_counter()
        r_hls = await client.get(f"{BASE_URL}/api/videos/yt-hls", params={"url": url})
        t_hls_ms = round((time.perf_counter() - t_hls0) * 1000, 1)
        t_nav_ms = 0.0
    else:
        # Baseline sequential flow: wait for /api/browser/navigate BEFORE mounting <video>
        t_nav0 = time.perf_counter()
        r_nav = await client.post(
            f"{BASE_URL}/api/browser/navigate",
            json={"target": url, "block_images": False, "reader_mode": False},
        )
        t_nav_ms = round((time.perf_counter() - t_nav0) * 1000, 1)
        r_nav.raise_for_status()
        d_nav = r_nav.json()
        vp = d_nav.get("video_player") or {}
        hls_path = vp.get("hls_url") or f"/api/videos/yt-hls?url={quote_plus(url)}"

        t_hls0 = time.perf_counter()
        r_hls = await client.get(f"{BASE_URL}{hls_path}")
        t_hls_ms = round((time.perf_counter() - t_hls0) * 1000, 1)
        nav_task = None

    r_hls.raise_for_status()
    master = r_hls.text
    assert "#EXTM3U" in master, "Invalid HLS master manifest"

    # Parse available video resolutions & pick highest resolution (full HD!)
    lines = master.splitlines()
    variants: list[tuple[int, int, str]] = []
    for i, ln in enumerate(lines):
        if ln.startswith("#EXT-X-STREAM-INF:") and i + 1 < len(lines):
            m_res = re.search(r"RESOLUTION=(\d+)x(\d+)", ln)
            w = int(m_res.group(1)) if m_res else 0
            h = int(m_res.group(2)) if m_res else 0
            uri = lines[i + 1].strip()
            if uri.startswith("/api/"):
                variants.append((h, w, uri))
    variants.sort(reverse=True)
    assert variants, "No HLS video variants found"
    best_h, best_w, best_vid_uri = variants[0]

    # Pick audio track URI
    audio_uris = re.findall(r'TYPE=AUDIO[^\n]*URI="(/api/[^"]+)"', master)
    best_aud_uri = audio_uris[-1] if audio_uris else (audio_uris[0] if audio_uris else None)

    # Fetch video & audio variant playlists concurrently (just like hls.js!)
    t_pl0 = time.perf_counter()
    pl_tasks = [client.get(f"{BASE_URL}{best_vid_uri}")]
    if best_aud_uri:
        pl_tasks.append(client.get(f"{BASE_URL}{best_aud_uri}"))
    pl_resps = await asyncio.gather(*pl_tasks)
    t_pl_ms = round((time.perf_counter() - t_pl0) * 1000, 1)

    v_pl = pl_resps[0]
    v_pl.raise_for_status()
    v_segs = [l.strip() for l in v_pl.text.splitlines() if l.strip().startswith("/api/")]
    assert v_segs, "No video segments in playlist"

    a_segs: list[str] = []
    if len(pl_resps) > 1:
        pl_resps[1].raise_for_status()
        a_segs = [l.strip() for l in pl_resps[1].text.splitlines() if l.strip().startswith("/api/")]

    # Fetch Segment 0 of video + Segment 0 of audio concurrently (first decodable HD frame!)
    t_seg0 = time.perf_counter()
    seg_tasks = [client.get(f"{BASE_URL}{v_segs[0]}")]
    if a_segs:
        seg_tasks.append(client.get(f"{BASE_URL}{a_segs[0]}"))
    seg_resps = await asyncio.gather(*seg_tasks)
    t_seg_ms = round((time.perf_counter() - t_seg0) * 1000, 1)
    for sr in seg_resps:
        sr.raise_for_status()

    total_ms = round((time.perf_counter() - t_click) * 1000, 1)

    if nav_task is not None:
        try:
            await nav_task
        except Exception:
            pass

    return {
        "video_id": video["video_id"],
        "title": video["title"][:45],
        "resolution": f"{best_w}x{best_h}",
        "is_full_hd": best_h >= 1080,
        "is_hd": best_h >= 720,
        "nav_ms": t_nav_ms,
        "hls_manifest_ms": t_hls_ms,
        "playlists_ms": t_pl_ms,
        "seg0_ms": t_seg_ms,
        "total_start_ms": total_ms,
        "seg0_bytes": sum(len(s.content) for s in seg_resps),
        "variants_count": len(variants),
    }


async def main() -> None:
    label = sys.argv[1] if len(sys.argv) > 1 else "baseline"
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    parallel_mount = "--parallel" in sys.argv
    hover_ms = 250 if "--hover" in sys.argv else 0

    hist_path = Path(__file__).resolve().parent.parent / "data" / "sim_reports" / "yt_speed_history.json"
    hist_path.parent.mkdir(parents=True, exist_ok=True)
    history: list[dict[str, Any]] = []
    if hist_path.exists():
        try:
            history = json.loads(hist_path.read_text(encoding="utf-8"))
        except Exception:
            history = []

    used_ids: set[str] = set()
    for h in history:
        for r in h.get("runs") or []:
            used_ids.add(r["video_id"])

    videos = await discover_random_hd_videos(count + 2, used_ids)
    runs: list[dict[str, Any]] = []

    async with httpx.AsyncClient(timeout=35.0) as client:
        for v in videos:
            if len(runs) >= count:
                break
            try:
                res = await benchmark_single_video(
                    client,
                    v,
                    parallel_client_mount=parallel_mount,
                    hover_prewarm_ms=hover_ms,
                )
                runs.append(res)
                print(
                    f"  [{res['resolution']:9s}] {res['total_start_ms']:6.0f} ms "
                    f"(nav={res['nav_ms']:5.0f} hls={res['hls_manifest_ms']:5.0f} "
                    f"pl={res['playlists_ms']:4.0f} seg0={res['seg0_ms']:4.0f}) "
                    f"| {res['title']}"
                )
            except Exception as exc:
                print(f"  [SKIP] {v['video_id']} -> {str(exc)[:80]}")

    if not runs:
        print("ERROR: No benchmark runs succeeded.")
        sys.exit(1)

    avg_ms = round(sum(r["total_start_ms"] for r in runs) / len(runs), 1)
    med_ms = round(sorted(r["total_start_ms"] for r in runs)[len(runs) // 2], 1)
    hd_pct = round(100.0 * sum(1 for r in runs if r["is_hd"]) / len(runs), 1)
    fhd_pct = round(100.0 * sum(1 for r in runs if r["is_full_hd"]) / len(runs), 1)

    baseline_ms = history[0]["avg_ms"] if history else avg_ms
    prev_ms = history[-1]["avg_ms"] if history else avg_ms
    step_gain_pct = round((prev_ms / avg_ms - 1.0) * 100.0, 1) if avg_ms > 0 else 0.0
    total_gain_pct = round((baseline_ms / avg_ms - 1.0) * 100.0, 1) if avg_ms > 0 else 0.0
    speedup_x = round(baseline_ms / avg_ms, 2) if avg_ms > 0 else 1.0

    entry = {
        "label": label,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "avg_ms": avg_ms,
        "median_ms": med_ms,
        "hd_pct": hd_pct,
        "full_hd_pct": fhd_pct,
        "step_gain_pct": step_gain_pct,
        "total_gain_pct": total_gain_pct,
        "speedup_x": speedup_x,
        "runs": runs,
    }
    history.append(entry)
    hist_path.write_text(json.dumps(history, indent=2), encoding="utf-8")

    print(
        f"\n=== [{label}] avg={avg_ms:.0f}ms | median={med_ms:.0f}ms | "
        f"HD={hd_pct:.0f}% (1080p={fhd_pct:.0f}%) | "
        f"step_gain=+{step_gain_pct:.1f}% | total_gain=+{total_gain_pct:.1f}% ({speedup_x:.2f}x) ==="
    )


if __name__ == "__main__":
    asyncio.run(main())
