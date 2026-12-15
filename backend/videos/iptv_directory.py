from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from backend.config import DATA_DIR, ensure_data_dirs
from backend.videos.service import _HEADERS

IPTV_ENG_M3U_URL = "https://iptv-org.github.io/iptv/languages/eng.m3u"
CATALOG_TTL_SECONDS = 60 * 60 * 24  # refresh daily on demand

_MAJOR_US_REGEX = re.compile(
    r"^(fox\b|livenow from fox|nbc\b|cbs\b|abc\b|cnn\b|pbs\b|ion\b|c-span|scripps|court tv|cheddar|newsnation|the cw\b|cw\s+\d)",
    re.I,
)

_BRITISH_REGEX = re.compile(
    r"\b(bbc|itv|channel 4|channel 5|sky news|gb news|talktv|uktv|dave|dram[a]?\s+uk|britbox|british|london live|stv\b|s4c)\b",
    re.I,
)

_CATEGORY_COLORS: dict[str, str] = {
    "Major US Networks": "#f97316",
    "Movies 24/7": "#ec4899",
    "HD 1080p": "#0ea5e9",
    "British TV": "#f43f5e",
    "Sports": "#22c55e",
    "World & Business News": "#38bdf8",
    "TV Series & Entertainment": "#a855f7",
    "Documentaries & Science": "#14b8a6",
    "Kids & Family": "#f59e0b",
    "Music & Radio": "#c084fc",
    "Lifestyle & Community": "#64748b",
}


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return s[:48] or "ch"


def _map_iptv_category(name: str, group: str, country: str, quality: str) -> str:
    g_low = group.lower()
    n_low = name.lower()
    groups = [x.strip() for x in g_low.split(";") if x.strip()]

    # Major US broadcast affiliates first (except explicit kids/sports/australia)
    if (
        _MAJOR_US_REGEX.search(name)
        and country in {"", "US"}
        and "australia" not in n_low
        and "kids" not in n_low
        and "sports" not in n_low
    ):
        return "Major US Networks"

    # British TV / UK broadcasters
    if country == "UK" or _BRITISH_REGEX.search(name):
        if "movies" in groups:
            return "Movies 24/7"
        if "sports" in groups:
            return "Sports"
        return "British TV"

    if "movies" in groups or "movie" in n_low or "cinema" in n_low or "film" in n_low:
        return "Movies 24/7"
    if "sports" in groups or "outdoor" in groups:
        return "Sports"
    if any(x in groups for x in ("kids", "family")) or "kids" in n_low:
        return "Kids & Family"
    if any(x in groups for x in ("news", "business", "weather", "legislative")):
        return "World & Business News"
    if any(x in groups for x in ("documentary", "science", "education", "culture", "travel", "auto")):
        return "Documentaries & Science"
    if "music" in groups or "radio" in n_low:
        return "Music & Radio"
    if any(x in groups for x in ("series", "entertainment", "comedy", "classic", "animation")):
        return "TV Series & Entertainment"
    if any(x in groups for x in ("lifestyle", "cooking", "religious", "shop")):
        return "Lifestyle & Community"
    if quality in {"4K", "1080p"}:
        return "HD 1080p"
    return "TV Series & Entertainment"


def _is_hd(quality: str) -> bool:
    return quality in {"4K", "1080p", "720p", "HD"}


def _normalize_quality(raw_q: str) -> str:
    q = raw_q.strip().lower()
    if not q:
        return ""
    if "2160" in q or "4k" in q:
        return "4K"
    if "1080" in q:
        return "1080p"
    if "720" in q:
        return "720p"
    return q


def _parse_eng_m3u(text: str) -> list[dict[str, Any]]:
    lines = text.splitlines()
    raw_entries: list[dict[str, Any]] = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("#EXTINF"):
            j = i + 1
            stream_url = ""
            while j < len(lines):
                nxt = lines[j].strip()
                if nxt and not nxt.startswith("#"):
                    stream_url = nxt
                    break
                j += 1
            if stream_url and stream_url.startswith(("http://", "https://")):
                m_id = re.search(r'tvg-id="([^"]*)"', line)
                m_logo = re.search(r'tvg-logo="([^"]*)"', line)
                m_grp = re.search(r'group-title="([^"]*)"', line)
                tvg_id = m_id.group(1).strip() if m_id else ""
                logo = m_logo.group(1).strip() if m_logo else ""
                group = m_grp.group(1).strip() if m_grp else ""
                raw_name = line.split(",", 1)[1].strip() if "," in line else ""
                if not raw_name:
                    i = j + 1
                    continue

                geo = "[geo-blocked]" in raw_name.lower()
                not_24_7 = "[not 24/7]" in raw_name.lower()
                q_m = re.search(r"\((\d{3,4}p|4k)\)", raw_name, re.I)
                quality = _normalize_quality(q_m.group(1)) if q_m else ""
                clean_name = re.sub(r"\s*\[[^\]]+\]", "", raw_name)
                clean_name = re.sub(r"\s*\(\d{3,4}p\)", "", clean_name, flags=re.I)
                clean_name = re.sub(r"\s*\(4K\)", "", clean_name, flags=re.I).strip()
                if not clean_name:
                    clean_name = raw_name

                cc_m = re.search(r"\.([a-z]{2})(?:@|$)", tvg_id.lower())
                country = cc_m.group(1).upper() if cc_m else ""

                raw_entries.append(
                    {
                        "tvg_id": tvg_id,
                        "name": clean_name,
                        "quality": quality,
                        "geo_blocked": geo,
                        "not_24_7": not_24_7,
                        "country": country,
                        "logo": logo,
                        "group": group,
                        "url": stream_url,
                    }
                )
            i = j + 1
        else:
            i += 1

    # Deduplicate by tvg_id base or normalized name, collecting failover URLs
    grouped: dict[str, dict[str, Any]] = {}
    for e in raw_entries:
        base_key = (
            e["tvg_id"].split("@")[0].lower()
            if e["tvg_id"]
            else re.sub(r"[^a-z0-9]+", "", e["name"].lower())
        )
        if not base_key:
            continue
        if base_key not in grouped:
            grouped[base_key] = {
                **e,
                "hls_urls": [e["url"]],
            }
        else:
            g = grouped[base_key]
            if e["url"] not in g["hls_urls"]:
                g["hls_urls"].append(e["url"])
            # Prefer higher quality metadata
            rank = {"4K": 4, "1080p": 3, "720p": 2, "HD": 2, "": 0}
            if rank.get(e["quality"], 1) > rank.get(g["quality"], 0):
                g["quality"] = e["quality"]
            if not g["logo"] and e["logo"]:
                g["logo"] = e["logo"]
            if not g["country"] and e["country"]:
                g["country"] = e["country"]
            if not e["geo_blocked"]:
                g["geo_blocked"] = False

    channels: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for base_key, item in grouped.items():
        short_hash = hashlib.md5(base_key.encode("utf-8")).hexdigest()[:6]
        cid = f"iptv_{_slugify(item['name'])}_{short_hash}"
        if cid in seen_ids:
            continue
        seen_ids.add(cid)

        category = _map_iptv_category(
            item["name"], item["group"], item["country"], item["quality"]
        )
        badge_color = _CATEGORY_COLORS.get(category, "#6366f1")
        quality = item["quality"]
        channels.append(
            {
                "id": cid,
                "name": item["name"],
                "category": category,
                "raw_group": item["group"],
                "country": item["country"] or "INTL",
                "quality": quality,
                "is_hd": _is_hd(quality),
                "logo": item["logo"],
                "geo_blocked": item["geo_blocked"],
                "not_24_7": item["not_24_7"],
                "badge_color": badge_color,
                "hls_urls": item["hls_urls"][:5],
                "directory_source": "iptv-org-eng",
            }
        )

    # Sort deterministically: US/UK/CA/AU first, then HD, then alphabetical
    country_prio = {"US": 0, "UK": 1, "CA": 2, "AU": 3, "IE": 4, "NZ": 5}
    channels.sort(
        key=lambda c: (
            country_prio.get(c["country"], 9),
            0 if c["is_hd"] else 1,
            1 if c["geo_blocked"] else 0,
            c["name"].lower(),
        )
    )
    return channels


class EnglishIPTVDirectory:
    """
    Manages the full public open-source English-speaking IPTV channel catalog
    (iptv-org languages/eng.m3u — ~2,500+ free-to-air & FAST English channels)
    with local disk caching, deduplication, and on-demand/batch HLS health verification.
    """

    def __init__(self, catalog_path: Path | None = None) -> None:
        ensure_data_dirs()
        self.catalog_path = catalog_path or (DATA_DIR / "iptv_eng_catalog.json")
        self._data: dict[str, Any] = self._load()
        self._by_id: dict[str, dict[str, Any]] = {
            c["id"]: c for c in self._data.get("channels", [])
        }

    def _load(self) -> dict[str, Any]:
        if not self.catalog_path.exists():
            return {"synced_at": "", "synced_ts": 0.0, "source_url": IPTV_ENG_M3U_URL, "channels": []}
        try:
            raw = json.loads(self.catalog_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("channels"), list):
                return raw
        except Exception:
            pass
        return {"synced_at": "", "synced_ts": 0.0, "source_url": IPTV_ENG_M3U_URL, "channels": []}

    def _save(self) -> None:
        try:
            self.catalog_path.parent.mkdir(parents=True, exist_ok=True)
            self.catalog_path.write_text(json.dumps(self._data, indent=1), encoding="utf-8")
        except Exception:
            pass

    @property
    def channels(self) -> list[dict[str, Any]]:
        return self._data.get("channels", [])

    def get_channel(self, channel_id: str) -> dict[str, Any] | None:
        return self._by_id.get(channel_id)

    def stats(self) -> dict[str, Any]:
        chans = self.channels
        by_country: dict[str, int] = {}
        by_category: dict[str, int] = {}
        live_count = 0
        offline_count = 0
        for c in chans:
            cc = c.get("country") or "INTL"
            by_country[cc] = by_country.get(cc, 0) + 1
            cat = c.get("category") or "TV Series & Entertainment"
            by_category[cat] = by_category.get(cat, 0) + 1
            st = c.get("status")
            if st == "live":
                live_count += 1
            elif st == "offline":
                offline_count += 1
        return {
            "total": len(chans),
            "verified_live": live_count,
            "verified_offline": offline_count,
            "unverified": max(0, len(chans) - live_count - offline_count),
            "synced_at": self._data.get("synced_at") or "",
            "source_url": IPTV_ENG_M3U_URL,
            "by_country": dict(sorted(by_country.items(), key=lambda x: x[1], reverse=True)[:12]),
            "by_category": by_category,
        }

    async def sync(
        self,
        *,
        force: bool = False,
        exclude_urls: set[str] | None = None,
        exclude_names: set[str] | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        if (
            not force
            and self.channels
            and (now - float(self._data.get("synced_ts") or 0.0)) < CATALOG_TTL_SECONDS
        ):
            return self.stats()

        async with httpx.AsyncClient(
            headers=_HEADERS, timeout=30.0, follow_redirects=True
        ) as client:
            resp = await client.get(IPTV_ENG_M3U_URL)
            resp.raise_for_status()
            parsed = _parse_eng_m3u(resp.text)

        # Preserve prior verification statuses across re-syncs
        prev_status_by_id: dict[str, dict[str, Any]] = {
            c["id"]: {
                "status": c.get("status"),
                "verified_url": c.get("verified_url"),
                "quality": c.get("quality"),
                "checked_at": c.get("checked_at"),
                "checked_ts": c.get("checked_ts"),
            }
            for c in self.channels
            if c.get("status") in {"live", "offline"}
        }

        ex_urls = {u.strip().lower() for u in (exclude_urls or set()) if u}
        ex_names = {re.sub(r"[^a-z0-9]+", "", n.lower()) for n in (exclude_names or set()) if n}

        deduped: list[dict[str, Any]] = []
        for ch in parsed:
            norm_name = re.sub(r"[^a-z0-9]+", "", ch["name"].lower())
            if norm_name in ex_names:
                continue
            if any(u.strip().lower() in ex_urls for u in ch["hls_urls"]):
                continue

            prev = prev_status_by_id.get(ch["id"])
            if prev:
                ch["status"] = prev["status"]
                if prev.get("verified_url"):
                    ch["verified_url"] = prev["verified_url"]
                if prev.get("quality"):
                    ch["quality"] = prev["quality"]
                    ch["is_hd"] = _is_hd(ch["quality"])
                ch["checked_at"] = prev.get("checked_at") or ""
                ch["checked_ts"] = prev.get("checked_ts") or 0.0
            else:
                ch["status"] = "ready"
                ch["checked_at"] = ""
                ch["checked_ts"] = 0.0
            deduped.append(ch)

        self._data = {
            "synced_at": _utc_iso(),
            "synced_ts": now,
            "source_url": IPTV_ENG_M3U_URL,
            "channels": deduped,
        }
        self._by_id = {c["id"]: c for c in deduped}
        self._save()
        return self.stats()

    def update_channel_verification(
        self,
        channel_id: str,
        *,
        status: str,
        verified_url: str = "",
        quality: str = "",
    ) -> None:
        ch = self._by_id.get(channel_id)
        if not ch:
            return
        ch["status"] = status
        if verified_url:
            ch["verified_url"] = verified_url
        if quality:
            ch["quality"] = quality
            ch["is_hd"] = _is_hd(quality)
        ch["checked_at"] = _utc_iso()
        ch["checked_ts"] = time.time()
        self._save()

    async def verify_batch(
        self,
        *,
        category: str | None = None,
        country: str | None = None,
        channel_ids: list[str] | None = None,
        only_unverified: bool = True,
        limit: int = 80,
        concurrency: int = 24,
    ) -> dict[str, Any]:
        """Fast concurrent HLS health check for a slice of the English IPTV directory."""
        targets: list[dict[str, Any]] = []
        id_set = set(channel_ids or [])
        for ch in self.channels:
            if id_set and ch["id"] not in id_set:
                continue
            if category and category != "All" and ch.get("category") != category:
                continue
            if country and country != "ALL" and ch.get("country") != country:
                continue
            if only_unverified and ch.get("status") in {"live", "offline"}:
                continue
            targets.append(ch)
            if len(targets) >= max(1, min(limit, 300)):
                break

        if not targets:
            return {"checked": 0, "live": 0, "offline": 0, "stats": self.stats()}

        sem = asyncio.Semaphore(concurrency)
        live_n = 0
        offline_n = 0

        async def _read_m3u_head(client: httpx.AsyncClient, u: str) -> str:
            async with client.stream("GET", u, timeout=4.0) as resp:
                if resp.status_code != 200:
                    return ""
                buf = bytearray()
                async for chunk in resp.aiter_bytes(chunk_size=4096):
                    buf.extend(chunk)
                    if len(buf) >= 24576:
                        break
                return buf.decode("utf-8", errors="replace")

        async def _probe_one(client: httpx.AsyncClient, ch: dict[str, Any]) -> None:
            nonlocal live_n, offline_n
            async with sem:
                found_url = ""
                detected_q = ch.get("quality") or ""
                for u in ch.get("hls_urls") or []:
                    try:
                        head_text = await asyncio.wait_for(_read_m3u_head(client, u), timeout=5.0)
                        if "#EXTM3U" in head_text[:4096]:
                            found_url = u
                            heights = [
                                int(m.group(1))
                                for m in re.finditer(r"RESOLUTION=\d+x(\d+)", head_text)
                            ]
                            if heights:
                                top = max(heights)
                                if top >= 2160:
                                    detected_q = "4K"
                                elif top >= 1000:
                                    detected_q = "1080p"
                                elif top >= 700:
                                    detected_q = "720p"
                            break
                    except Exception:
                        continue

                if found_url:
                    ch["status"] = "live"
                    ch["verified_url"] = found_url
                    if detected_q:
                        ch["quality"] = detected_q
                        ch["is_hd"] = _is_hd(detected_q)
                    live_n += 1
                else:
                    ch["status"] = "offline"
                    offline_n += 1
                ch["checked_at"] = _utc_iso()
                ch["checked_ts"] = time.time()

        async with httpx.AsyncClient(
            headers=_HEADERS,
            timeout=5.0,
            follow_redirects=True,
            limits=httpx.Limits(max_connections=concurrency + 8),
        ) as client:
            await asyncio.gather(*(_probe_one(client, c) for c in targets))

        self._save()
        return {
            "checked": len(targets),
            "live": live_n,
            "offline": offline_n,
            "stats": self.stats(),
        }
