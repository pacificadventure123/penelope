"""
Penelope Continuous Simulation & QA Harness.
Runs unit tests, frontend build verification, and live end-to-end simulations against
Penelope's local server (http://127.0.0.1:8790), logging results to data/sim_reports/.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT / "data" / "sim_reports"
BASE_URL = "http://127.0.0.1:8790"


def _timed(fn) -> tuple[bool, float, Any]:
    t0 = time.perf_counter()
    try:
        res = fn()
        return True, round((time.perf_counter() - t0) * 1000, 1), res
    except Exception as exc:
        return False, round((time.perf_counter() - t0) * 1000, 1), str(exc)


def run_simulation() -> dict[str, Any]:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    checks: list[dict[str, Any]] = []

    def record(name: str, ok: bool, ms: float, detail: Any) -> None:
        checks.append({"name": name, "ok": ok, "ms": ms, "detail": detail})
        tag = "PASS" if ok else "FAIL"
        print(f"  [{tag}] {name:34s} ({ms:6.1f} ms) -> {str(detail)[:110]}")

    # 1. Pytest regression suite
    ok, ms, det = _timed(
        lambda: subprocess.run(
            ["uv", "run", "pytest", "-q"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip().splitlines()[-1]
    )
    record("pytest_regression", ok, ms, det)

    # 2. Live server status & local-only LLM guardrail
    with httpx.Client(timeout=20.0) as client:
        def _chk_status():
            r = client.get(f"{BASE_URL}/api/status")
            r.raise_for_status()
            d = r.json()
            assert d["app_name"] == "Penelope"
            assert d["offline_only_llm"] is True
            models = len(d["lmstudio"]["installed_models"])
            return f"v{d['version']}, {models} local models, web={d['web_access_enabled']}"

        record("api_status_and_local_guardrail", *_timed(_chk_status))

        # 3. Conversation CRUD simulation
        def _chk_conv():
            c = client.post(f"{BASE_URL}/api/conversations", json={"title": "Sim Test Chat"}).json()
            cid = c["id"]
            lst = client.get(f"{BASE_URL}/api/conversations").json()
            assert any(x["id"] == cid for x in lst)
            client.delete(f"{BASE_URL}/api/conversations/{cid}").raise_for_status()
            return f"created & cleaned {cid}"

        record("conversation_crud_sim", *_timed(_chk_conv))

        # 4. Personal Memory CRUD simulation
        def _chk_mem():
            m = client.post(
                f"{BASE_URL}/api/memories",
                json={"content": "Sim test preference marker", "category": "note", "pinned": False},
            ).json()
            mid = m["id"]
            client.delete(f"{BASE_URL}/api/memories/{mid}").raise_for_status()
            return f"created & cleaned {mid}"

        record("memory_crud_sim", *_timed(_chk_mem))

        # 5. Movies & TV Shows release-date sort simulation
        def _chk_movies():
            r = client.get(
                f"{BASE_URL}/api/videos/browse",
                params={"category": "movies", "sort": "release_newest", "limit": 6},
            )
            r.raise_for_status()
            items = r.json()
            assert len(items) >= 3
            return f"{len(items)} movies, top='{items[0]['title'][:42]}' ({items[0].get('release_year')})"

        record("movies_release_sort_sim", *_timed(_chk_movies))

        def _chk_tv():
            r = client.get(
                f"{BASE_URL}/api/videos/browse",
                params={"category": "tv", "sort": "release_newest", "limit": 6},
            )
            r.raise_for_status()
            items = r.json()
            assert len(items) >= 3
            return f"{len(items)} shows, top='{items[0]['title'][:42]}'"

        record("tv_shows_release_sort_sim", *_timed(_chk_tv))

        # 6. Live Networks health check & auto-healing audit
        def _chk_live_networks():
            r = client.get(
                f"{BASE_URL}/api/videos/live-networks",
                params={"force_recheck": "true"},
                timeout=90.0,
            )
            r.raise_for_status()
            nets = r.json()
            live = [n for n in nets if n["status"] == "live"]
            offline = [n["name"] for n in nets if n["status"] != "live"]
            healed = [n["name"] for n in nets if n.get("healed")]
            return {
                "total": len(nets),
                "live": len(live),
                "offline": offline,
                "healed": healed,
            }

        ok_ln, ms_ln, det_ln = _timed(_chk_live_networks)
        if ok_ln and isinstance(det_ln, dict):
            summary_str = (
                f"{det_ln['live']}/{det_ln['total']} LIVE"
                + (f" | healed={det_ln['healed']}" if det_ln["healed"] else "")
                + (f" | offline={det_ln['offline']}" if det_ln["offline"] else "")
            )
            record("live_networks_health_audit", det_ln["live"] > 0, ms_ln, summary_str)
        else:
            record("live_networks_health_audit", False, ms_ln, det_ln)

        # 7. Direct MP4 Video Stream Range check (simulating real browser open-ended Range: bytes=0-)
        def _chk_stream():
            with client.stream(
                "GET",
                f"{BASE_URL}/api/videos/stream",
                params={"url": "https://www.youtube.com/watch?v=iWS9ogMPOI0"},
                headers={"Range": "bytes=0-"},
                timeout=25.0,
            ) as r:
                assert r.status_code in (200, 206), f"HTTP {r.status_code}"
                first_chunk = next(r.iter_bytes(chunk_size=32768), b"")
                assert len(first_chunk) > 1024
                return (
                    f"HTTP {r.status_code}, chunk={len(first_chunk)}B, "
                    f"range={r.headers.get('content-range')} ({r.headers.get('content-type')})"
                )

        record("direct_video_stream_sim", *_timed(_chk_stream))

        # 8. HLS Broadcast Proxy check
        def _chk_hls_proxy():
            r = client.get(
                f"{BASE_URL}/api/videos/hls-proxy",
                params={"url": "https://amc-rushbyamc-1-us.vizio.wurl.tv/playlist.m3u8"},
                timeout=15.0,
            )
            r.raise_for_status()
            assert "#EXTM3U" in r.text
            assert "/api/videos/hls-proxy?url=" in r.text
            return f"HTTP {r.status_code}, {len(r.text)} bytes rewritten manifest"

        record("hls_broadcast_proxy_sim", *_timed(_chk_hls_proxy))

        # 9. Private Browser & VPN check
        def _chk_browser():
            vpn = client.get(f"{BASE_URL}/api/vpn/status", params={"lookup_ip": "false"}).json()
            nav = client.post(
                f"{BASE_URL}/api/browser/navigate",
                json={"target": "https://example.com", "block_images": False, "reader_mode": False},
                timeout=60.0,
            )
            nav.raise_for_status()
            d = nav.json()
            assert "Example" in d["title"]
            return f"vpn={vpn['vpn_label']} | page='{d['title']}' | blocked={d['blocked_trackers']}"

        record("private_browser_vpn_sim", *_timed(_chk_browser))

    passed = sum(1 for c in checks if c["ok"])
    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "passed": passed,
        "total": len(checks),
        "all_passed": passed == len(checks),
        "live_networks": det_ln if ok_ln and isinstance(det_ln, dict) else {},
        "checks": checks,
    }
    out_file = REPORTS_DIR / f"sim_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    out_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
    (REPORTS_DIR / "latest.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nSimulation complete: {passed}/{len(checks)} passed -> {out_file.name}")
    return report


if __name__ == "__main__":
    rep = run_simulation()
    sys.exit(0 if rep["all_passed"] else 1)
