from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from backend.config import DATA_DIR, ensure_data_dirs
from backend.videos.service import _HEADERS, _search_youtube

LIVE_NETWORKS: list[dict[str, Any]] = [
    {
        "id": "abc_news",
        "name": "ABC News Live",
        "category": "US News",
        "handle": "ABCNews",
        "fallback_query": "ABC News Live stream",
        "match_terms": ["abc news"],
        "badge_color": "#38bdf8",
    },
    {
        "id": "nbc_news",
        "name": "NBC News NOW",
        "category": "US News",
        "handle": "NBCNews",
        "fallback_query": "NBC News NOW live stream",
        "match_terms": ["nbc news"],
        "badge_color": "#a78bfa",
    },
    {
        "id": "cbs_news",
        "name": "CBS News 24/7",
        "category": "US News",
        "handle": "CBSNews",
        "fallback_query": "CBS News 24/7 live",
        "match_terms": ["cbs news"],
        "badge_color": "#60a5fa",
    },
    {
        "id": "livenow_fox",
        "name": "LiveNOW from FOX",
        "category": "US News",
        "handle": "LiveNOWfromFOX",
        "fallback_query": "LiveNOW from FOX live stream",
        "match_terms": ["livenow", "fox"],
        "badge_color": "#f97316",
    },
    {
        "id": "cnn_live",
        "name": "CNN Headlines",
        "category": "US & World",
        "handle": "CNN",
        "fallback_query": "CNN live news headlines",
        "match_terms": ["cnn"],
        "badge_color": "#ef4444",
    },
    {
        "id": "sky_news",
        "name": "Sky News",
        "category": "World News",
        "handle": "SkyNews",
        "fallback_query": "Sky News live watch",
        "match_terms": ["sky news"],
        "badge_color": "#fb7185",
    },
    {
        "id": "bbc_news",
        "name": "BBC News",
        "category": "World News",
        "handle": "BBCNews",
        "fallback_query": "BBC News live english",
        "match_terms": ["bbc"],
        "badge_color": "#f43f5e",
    },
    {
        "id": "al_jazeera",
        "name": "Al Jazeera English",
        "category": "World News",
        "handle": "AlJazeeraEnglish",
        "fallback_query": "Al Jazeera English live",
        "match_terms": ["al jazeera"],
        "badge_color": "#fbbf24",
    },
    {
        "id": "dw_news",
        "name": "DW News",
        "category": "World News",
        "handle": "DWNews",
        "fallback_query": "DW News livestream english",
        "match_terms": ["dw news"],
        "badge_color": "#22d3ee",
    },
    {
        "id": "france24",
        "name": "France 24 English",
        "category": "World News",
        "handle": "FRANCE24English",
        "fallback_query": "FRANCE 24 English live",
        "match_terms": ["france 24"],
        "badge_color": "#38bdf8",
    },
    {
        "id": "bloomberg",
        "name": "Bloomberg TV",
        "category": "Finance",
        "handle": "markets",
        "fallback_query": "Bloomberg Television live",
        "match_terms": ["bloomberg"],
        "badge_color": "#34d399",
    },
    {
        "id": "nasa_live",
        "name": "NASA Live / ISS",
        "category": "Science & Space",
        "handle": "NASA",
        "fallback_query": "NASA live ISS earth views stream",
        "match_terms": ["nasa", "iss"],
        "badge_color": "#818cf8",
    },
]

_CACHE_TTL_SECONDS = 900  # 15 minutes before automatic re-check on list
_IS_LIVE_NEEDLE = '"isLiveNow":true'


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_watch_meta(html: str) -> tuple[bool, str | None, str]:
    """Checks whether a YouTube watch/channel-live HTML page is actively live right now."""
    is_live = _IS_LIVE_NEEDLE in html
    vid = None
    # Prefer canonical URL or videoDetails.videoId
    m_canon = re.search(r'<link rel="canonical" href="https://www\.youtube\.com/watch\?v=([A-Za-z0-9_-]{8,15})"', html)
    if m_canon:
        vid = m_canon.group(1)
    else:
        m_vid = re.search(r'"videoDetails":\{"videoId":"([A-Za-z0-9_-]{8,15})"', html)
        if m_vid:
            vid = m_vid.group(1)

    title = ""
    m_title = re.search(r"<title>(.*?)</title>", html, re.DOTALL)
    if m_title:
        title = m_title.group(1).replace(" - YouTube", "").strip()
    return is_live, vid, title


def _build_video_payload(
    network: dict[str, Any], video_id: str, title: str, channel: str = ""
) -> dict[str, Any]:
    return {
        "video_uid": f"youtube:{video_id}",
        "source": "youtube",
        "video_id": video_id,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "embed_url": f"https://www.youtube.com/embed/{video_id}?autoplay=1&rel=0&playsinline=1",
        "title": title or f"{network['name']} Live",
        "channel": channel or network["name"],
        "thumbnail": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "duration": "LIVE",
        "is_live": True,
        "views": "",
        "published": "Live Now",
        "description": f"Verified active livestream for {network['name']}.",
    }


class LiveNetworkManager:
    """
    Maintains popular 24/7 network livestreams with real active-link health checks
    and automatic discovery of fresh working streams whenever a link goes down or rotates.
    """

    def __init__(self, cache_path: Path | None = None) -> None:
        ensure_data_dirs()
        self.cache_path = cache_path or (DATA_DIR / "live_networks_cache.json")
        self._cache: dict[str, dict[str, Any]] = self._load_cache()

    def _load_cache(self) -> dict[str, dict[str, Any]]:
        if not self.cache_path.exists():
            return {}
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_cache(self) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(self._cache, indent=2), encoding="utf-8")
        except Exception:
            pass

    async def check_video_is_live(self, client: httpx.AsyncClient, video_id: str) -> tuple[bool, str]:
        if not video_id:
            return False, ""
        try:
            resp = await client.get(f"https://www.youtube.com/watch?v={video_id}")
            if resp.status_code != 200:
                return False, ""
            is_live, _, title = _extract_watch_meta(resp.text)
            return is_live, title
        except Exception:
            return False, ""

    async def _discover_fresh_stream(
        self, client: httpx.AsyncClient, network: dict[str, Any]
    ) -> dict[str, Any] | None:
        # Stage 1: Official channel `/live` endpoint (fastest & highest authority)
        handle = network.get("handle")
        if handle:
            try:
                resp = await client.get(f"https://www.youtube.com/@{handle}/live")
                if resp.status_code == 200:
                    is_live, vid, title = _extract_watch_meta(resp.text)
                    if is_live and vid:
                        return _build_video_payload(network, vid, title, network["name"])
            except Exception:
                pass

        # Stage 2: Auto-healing fallback via YouTube's native Live Now search
        try:
            candidates = await _search_youtube(
                str(network["fallback_query"]), live_only=True, limit=6
            )
        except Exception:
            candidates = []

        terms = [t.lower() for t in network.get("match_terms") or []]

        # Prioritize candidates whose channel or title matches the network
        def _score(v: dict[str, Any]) -> int:
            ch = str(v.get("channel") or "").lower()
            ti = str(v.get("title") or "").lower()
            if any(t in ch for t in terms):
                return 0
            if any(t in ti for t in terms):
                return 1
            return 2

        candidates.sort(key=_score)

        for cand in candidates[:4]:
            vid = str(cand.get("video_id") or "")
            if not vid:
                continue
            is_live, verified_title = await self.check_video_is_live(client, vid)
            if is_live:
                return _build_video_payload(
                    network,
                    vid,
                    verified_title or str(cand.get("title") or network["name"]),
                    str(cand.get("channel") or network["name"]),
                )

        return None

    async def verify_network(
        self,
        network: dict[str, Any],
        *,
        client: httpx.AsyncClient,
        force_recheck: bool = False,
    ) -> dict[str, Any]:
        nid = network["id"]
        now = time.time()
        cached = self._cache.get(nid)
        healed = False

        # Fast path: reuse recently verified cached stream if not force-checking
        if (
            not force_recheck
            and cached
            and cached.get("status") == "live"
            and cached.get("video")
            and (now - float(cached.get("checked_ts") or 0)) < _CACHE_TTL_SECONDS
        ):
            return {**cached, "healed": False}

        # Verify existing cached video ID first so we know if it went down
        prev_vid = ((cached or {}).get("video") or {}).get("video_id")
        if prev_vid:
            still_live, title = await self.check_video_is_live(client, str(prev_vid))
            if still_live:
                video = dict(cached["video"])
                if title:
                    video["title"] = title
                entry = {
                    "id": nid,
                    "name": network["name"],
                    "category": network["category"],
                    "badge_color": network["badge_color"],
                    "status": "live",
                    "checked_at": _utc_iso(),
                    "checked_ts": now,
                    "video": video,
                }
                self._cache[nid] = entry
                return {**entry, "healed": False}
            healed = True  # Previous link was down -> auto-healing now!

        # Discover a fresh active stream
        fresh = await self._discover_fresh_stream(client, network)
        if fresh:
            entry = {
                "id": nid,
                "name": network["name"],
                "category": network["category"],
                "badge_color": network["badge_color"],
                "status": "live",
                "checked_at": _utc_iso(),
                "checked_ts": now,
                "video": fresh,
            }
            self._cache[nid] = entry
            return {**entry, "healed": healed}

        # No active stream found right now
        entry = {
            "id": nid,
            "name": network["name"],
            "category": network["category"],
            "badge_color": network["badge_color"],
            "status": "offline",
            "checked_at": _utc_iso(),
            "checked_ts": now,
            "video": None,
        }
        self._cache[nid] = entry
        return {**entry, "healed": False}

    async def list_networks(self, *, force_recheck: bool = False) -> list[dict[str, Any]]:
        sem = asyncio.Semaphore(6)
        async with httpx.AsyncClient(
            headers=_HEADERS, timeout=10.0, follow_redirects=True
        ) as client:

            async def _task(net: dict[str, Any]) -> dict[str, Any]:
                async with sem:
                    return await self.verify_network(
                        net, client=client, force_recheck=force_recheck
                    )

            results = await asyncio.gather(*(_task(n) for n in LIVE_NETWORKS))

        self._save_cache()
        return list(results)

    async def resolve_before_play(self, network_id: str) -> dict[str, Any]:
        """
        Pre-load health check triggered right when the user clicks a network:
        verifies the current link is actively live; if down, automatically finds a
        fresh working stream BEFORE loading the player.
        """
        net = next((n for n in LIVE_NETWORKS if n["id"] == network_id), None)
        if not net:
            raise ValueError(f"Unknown live network '{network_id}'.")

        async with httpx.AsyncClient(
            headers=_HEADERS, timeout=12.0, follow_redirects=True
        ) as client:
            result = await self.verify_network(net, client=client, force_recheck=True)

        self._save_cache()
        return result
