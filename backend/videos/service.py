from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import yt_dlp
from ddgs import DDGS
from youtube_transcript_api import YouTubeTranscriptApi

from backend.llm.lmstudio import LMStudioClient

# In-memory cache of resolved direct stream URLs: url_hash -> (expires_at, stream_info)
_STREAM_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def _parse_duration_seconds(text: str) -> int | None:
    if not text:
        return None
    parts = [p for p in text.strip().split(":") if p.isdigit()]
    if not parts:
        return None
    nums = [int(p) for p in parts]
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    return nums[0]


_CLICKBAIT_MEDIA_RE = re.compile(
    r"(🔥|🚨|💥|new\s+202[4-7]\s+(action|sci[- ]?fi|thriller|horror|comedy|full|hollywood|english)?\s*movie"
    r"|best\s+(action|sci[- ]?fi|thriller|comedy|hollywood)?\s*movies?\s+202[4-7]"
    r"|action\s+sci[- ]?fi\s+movies?\s+202[3-7]|new\s+horror\s+movie\s*\|"
    r"|latest\s+202[4-7]\s+(full\s+)?movie|full\s+movie\s+202[5-7]\s+(english|hd|4k)"
    r"|season\s+202[5-7]\s+full\s+episode|hindi\s+dubbed|tagalog\s+dubbed|full\s+movie\s+english\s+action\s+movies)",
    re.IGNORECASE,
)
_IMDB_YEAR_CACHE: dict[str, tuple[int | None, str]] = {}


def _is_clickbait_media_upload(title: str) -> bool:
    return bool(_CLICKBAIT_MEDIA_RE.search(title or ""))


def _clean_media_title(raw_title: str) -> str:
    """Extracts the core Movie or TV Show title from a noisy YouTube video title."""
    t = raw_title or ""
    # Split on common YouTube title separators ('|', '—', '–', ' - ')
    parts = re.split(r"\s*[\|\—\–]\s*|\s+-\s+", t)
    core = parts[0].strip() if parts else t.strip()
    # Remove leading tags like [NEW], [4K], (HD), Full Movie:
    core = re.sub(r"^(\[[^\]]+\]|\([^)]+\))\s*", "", core)
    core = re.sub(
        r"\b(full\s+(free\s+)?movie|free\s+movie|full\s+episode|official\s+full\s+movie|"
        r"season\s*\d+.*|s\d+\s*e\d+.*|ep\.?\s*\d+.*|episode\s*\d+.*|"
        r"4k\s*uhd|hd\s*1080p|1080p|720p|english\s+subtitles?|free\s+on\s+youtube)\b",
        "",
        core,
        flags=re.IGNORECASE,
    )
    core = re.sub(r"\((19[2-9]\d|20[0-2]\d)\)", "", core)
    core = re.sub(r"\s+", " ", core).strip(" -:|[]()\"'")
    return core[:65]


def _extract_release_year(title: str, published: str = "", *, allow_upload_fallback: bool = True) -> int | None:
    """
    Extracts a plausible release year (1920–2026) from a movie/show title.
    Prefers explicit parenthesized years like '(1990)' over trailing clickbait years.
    When `allow_upload_fallback=False` (used for Movies & TV Shows), NEVER treats
    YouTube's upload date ('2 days ago') as the movie/show's release year!
    """
    paren = [int(y) for y in re.findall(r"\((19[2-9]\d|20[0-2]\d)\)", title)]
    valid_paren = [y for y in paren if 1920 <= y <= 2026]
    if valid_paren:
        return valid_paren[0]

    # Ignore obvious clickbait years like "New 2026 Action Movie" unless parenthesized
    if not _is_clickbait_media_upload(title):
        years = [int(y) for y in re.findall(r"\b(19[2-9]\d|20[0-2]\d)\b", title)]
        valid = [y for y in years if 1920 <= y <= 2026]
        if valid:
            return valid[0]

    if allow_upload_fallback:
        m = re.search(r"(\d+)\s+year", published.lower())
        if m:
            return max(1920, 2026 - int(m.group(1)))
        if any(w in published.lower() for w in ("hour", "minute", "day", "week", "month")):
            return 2026
    return None


async def _lookup_real_release_year(
    clean_title: str, media_kind: str, *, hint_year: int | None = None
) -> tuple[int | None, str]:
    """
    Looks up the ACTUAL theatrical/broadcast release year of a Movie or TV Show
    via IMDb's public suggestion API (and TVMaze for TV shows), cached in RAM.
    When `hint_year` is present from an explicit parenthesized year in the title
    (e.g. 'The Guilty (1947)'), never lets a newer remake overwrite the original year.
    """
    norm = re.sub(r"[^a-z0-9]+", "_", clean_title.lower()).strip("_")
    if len(norm) < 2:
        return None, ""
    cache_key = f"{media_kind}:{norm}:{hint_year or ''}"
    if cache_key in _IMDB_YEAR_CACHE:
        return _IMDB_YEAR_CACHE[cache_key]

    want_qids = (
        {"tvSeries", "tvMiniSeries"}
        if media_kind == "tv"
        else {"movie", "tvMovie", "short", "video"}
    )
    tokens = {w for w in norm.split("_") if len(w) > 1}
    clean_low = re.sub(r"[^a-z0-9 ]+", "", clean_title.lower()).strip()
    client = _get_yt_http_client()
    found_year: int | None = None
    found_source = ""

    try:
        slug = norm[:40]
        r = await client.get(
            f"https://v3.sg.media-imdb.com/suggestion/x/{slug}.json",
            timeout=3.0,
        )
        if r.status_code == 200:
            entries = (r.json() or {}).get("d") or []
            best_score = 0.0
            for ent in entries[:8]:
                qid = str(ent.get("qid") or "")
                y = ent.get("y")
                label = str(ent.get("l") or "")
                if not isinstance(y, int) or not (1920 <= y <= 2026):
                    continue
                if qid and qid not in want_qids:
                    continue
                label_low = re.sub(r"[^a-z0-9 ]+", "", label.lower()).strip()
                ltoks = {w for w in label_low.split() if len(w) > 1}
                if not ltoks or not tokens:
                    continue
                # Use Jaccard similarity + exact-match bonus so 'Fallout' doesn't mismatch 'The Fallout'
                jaccard = len(tokens & ltoks) / max(1, len(tokens | ltoks))
                exact = 1.0 if label_low == clean_low else 0.0
                year_bonus = 0.35 if (hint_year and abs(y - hint_year) <= 1) else 0.0
                score = jaccard + (0.25 * exact) + year_bonus
                if (exact or jaccard >= 0.6) and score > best_score:
                    best_score = score
                    found_year = y
                    found_source = "IMDb"
    except Exception:
        pass

    if found_year is None and media_kind == "tv":
        try:
            r2 = await client.get(
                "https://api.tvmaze.com/search/shows",
                params={"q": clean_title[:50]},
                timeout=3.0,
            )
            if r2.status_code == 200:
                for row in (r2.json() or [])[:4]:
                    sh = row.get("show") or {}
                    prem = str(sh.get("premiered") or "")
                    name = str(sh.get("name") or "")
                    if len(prem) >= 4 and prem[:4].isdigit():
                        ntoks = {w for w in re.sub(r"[^a-z0-9]+", " ", name.lower()).split() if len(w) > 1}
                        if tokens and ntoks and (len(tokens & ntoks) / max(1, len(tokens | ntoks))) >= 0.6:
                            found_year = int(prem[:4])
                            found_source = "TVMaze"
                            break
        except Exception:
            pass

    _IMDB_YEAR_CACHE[cache_key] = (found_year, found_source)
    return found_year, found_source


async def _enrich_real_release_years(items: list[dict[str, Any]], media_kind: str) -> list[dict[str, Any]]:
    """
    Filters clickbait YouTube spam and enriches every Movie/TV Show with its ACTUAL
    theatrical or broadcast release year (never YouTube's upload date!).
    """
    cleaned = [it for it in items if not _is_clickbait_media_upload(str(it.get("title") or ""))]
    if len(cleaned) < 4:
        cleaned = list(items)

    sem = asyncio.Semaphore(8)

    async def _one(it: dict[str, Any]) -> dict[str, Any]:
        async with sem:
            title = str(it.get("title") or "")
            core = _clean_media_title(title)
            paren_matches = [int(y) for y in re.findall(r"\((19[2-9]\d|20[0-2]\d)\)", title)]
            paren_y = paren_matches[0] if paren_matches and 1920 <= paren_matches[0] <= 2026 else None
            real_y, src = await _lookup_real_release_year(core, media_kind, hint_year=paren_y)
            title_y = _extract_release_year(title, "", allow_upload_fallback=False)
            # If the title explicitly names an edition year like 'The Guilty (1947)', trust it
            # over a newer remake returned by IMDb!
            if paren_y and (not real_y or abs(real_y - paren_y) > 2):
                final_y = paren_y
                final_src = "title"
            elif real_y:
                final_y = real_y
                final_src = src
            elif title_y:
                final_y = title_y
                final_src = "title"
            else:
                final_y = None
                final_src = ""
            out = dict(it)
            out["release_year"] = final_y
            out["release_source"] = final_src
            return out

    return list(await asyncio.gather(*(_one(x) for x in cleaned)))


def _published_age_hours(published: str) -> float:
    """Converts relative YouTube published string ('3 days ago') into approximate age in hours."""
    low = (published or "").lower()
    if "live" in low or "streamed" in low and "minute" in low:
        return 0.0
    m = re.search(r"(\d+)\s+(second|minute|hour|day|week|month|year)", low)
    if not m:
        return 999999.0
    val = float(m.group(1))
    unit = m.group(2)
    mult = {
        "second": 1.0 / 3600.0,
        "minute": 1.0 / 60.0,
        "hour": 1.0,
        "day": 24.0,
        "week": 24.0 * 7.0,
        "month": 24.0 * 30.0,
        "year": 24.0 * 365.0,
    }.get(unit, 999999.0)
    return val * mult


def _apply_release_sort(
    items: list[dict[str, Any]], sort: str, *, strict_media_release: bool = False
) -> list[dict[str, Any]]:
    if sort in {"release_newest", "newest"}:
        if strict_media_release:
            # Sort strictly by ACTUAL movie/show release year (verified items first, newest release year on top — NEVER by upload date!)
            return sorted(
                items,
                key=lambda v: (
                    0 if v.get("release_year") else 1,
                    -(v.get("release_year") or 0),
                    0 if v.get("release_source") in {"IMDb", "TVMaze"} else 1,
                ),
            )
        return sorted(
            items,
            key=lambda v: (
                -(v.get("release_year") or 0),
                _published_age_hours(str(v.get("published") or "")),
            ),
        )
    if sort == "release_oldest":
        if strict_media_release:
            return sorted(
                items,
                key=lambda v: (
                    0 if v.get("release_year") else 1,
                    v.get("release_year") or 9999,
                    0 if v.get("release_source") in {"IMDb", "TVMaze"} else 1,
                ),
            )
        return sorted(
            items,
            key=lambda v: (
                v.get("release_year") or 9999,
                -_published_age_hours(str(v.get("published") or "")),
            ),
        )
    return items


def _extract_youtube_id(url: str) -> str | None:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if "youtu.be" in host:
        seg = parsed.path.strip("/").split("/")[0]
        return seg if len(seg) >= 6 else None
    if "youtube.com" in host or "youtube-nocookie.com" in host:
        if parsed.path == "/watch":
            v = parse_qs(parsed.query).get("v", [""])[0]
            return v or None
        for prefix in ("/shorts/", "/embed/", "/live/"):
            if parsed.path.startswith(prefix):
                seg = parsed.path[len(prefix) :].split("/")[0]
                return seg or None
    return None


def _extract_vimeo_id(url: str) -> str | None:
    parsed = urlparse(url.strip())
    if "vimeo.com" not in (parsed.hostname or "").lower():
        return None
    m = re.search(r"/(\d{5,})", parsed.path)
    return m.group(1) if m else None


def _extract_dailymotion_id(url: str) -> str | None:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if "dailymotion.com" not in host and "dai.ly" not in host:
        return None
    m = re.search(r"/(?:video/)?([a-zA-Z0-9]{5,12})", parsed.path)
    return m.group(1) if m else None


def resolve_video_url(url: str) -> dict[str, Any] | None:
    """Turn a direct YouTube, Vimeo, or Dailymotion URL into a playable video card."""
    clean = url.strip()
    if not clean.startswith(("http://", "https://")):
        return None

    yt_id = _extract_youtube_id(clean)
    if yt_id:
        return {
            "video_uid": f"youtube:{yt_id}",
            "source": "youtube",
            "video_id": yt_id,
            "url": f"https://www.youtube.com/watch?v={yt_id}",
            "embed_url": f"https://www.youtube.com/embed/{yt_id}?autoplay=1&rel=0&playsinline=1",
            "title": f"YouTube Video ({yt_id})",
            "channel": "YouTube",
            "thumbnail": f"https://i.ytimg.com/vi/{yt_id}/hqdefault.jpg",
            "duration": "",
            "views": "",
            "published": "",
            "description": "",
        }

    vm_id = _extract_vimeo_id(clean)
    if vm_id:
        return {
            "video_uid": f"vimeo:{vm_id}",
            "source": "vimeo",
            "video_id": vm_id,
            "url": f"https://vimeo.com/{vm_id}",
            "embed_url": f"https://player.vimeo.com/video/{vm_id}?autoplay=1",
            "title": f"Vimeo Video ({vm_id})",
            "channel": "Vimeo",
            "thumbnail": "",
            "duration": "",
            "views": "",
            "published": "",
            "description": "",
        }

    dm_id = _extract_dailymotion_id(clean)
    if dm_id:
        return {
            "video_uid": f"dailymotion:{dm_id}",
            "source": "dailymotion",
            "video_id": dm_id,
            "url": f"https://www.dailymotion.com/video/{dm_id}",
            "embed_url": f"https://geo.dailymotion.com/player.html?video={dm_id}",
            "title": f"Dailymotion Video ({dm_id})",
            "channel": "Dailymotion",
            "thumbnail": f"https://www.dailymotion.com/thumbnail/video/{dm_id}",
            "duration": "",
            "views": "",
            "published": "",
            "description": "",
        }
    return None


async def enrich_direct_url(url: str) -> dict[str, Any]:
    item = resolve_video_url(url)
    if not item:
        raise ValueError("Unsupported video URL. Paste a YouTube, Vimeo, or Dailymotion link.")

    # Instant RAM hit if InnerTube already resolved metadata for this YouTube ID
    if item["source"] == "youtube" and item.get("video_id") in _YT_META_CACHE:
        cached = _YT_META_CACHE[item["video_id"]]
        item["title"] = cached.get("title") or item["title"]
        item["channel"] = cached.get("channel") or item["channel"]
        if cached.get("thumbnail"):
            item["thumbnail"] = cached["thumbnail"]
        return item

    # Fetch oEmbed title/author/thumbnail when available (no API key needed)
    oembed_url = None
    if item["source"] == "youtube":
        oembed_url = f"https://www.youtube.com/oembed?url={item['url']}&format=json"
    elif item["source"] == "vimeo":
        oembed_url = f"https://vimeo.com/api/oembed.json?url={item['url']}"
    elif item["source"] == "dailymotion":
        oembed_url = f"https://www.dailymotion.com/services/oembed?url={item['url']}&format=json"

    if oembed_url:
        try:
            client = _get_yt_http_client()
            resp = await client.get(oembed_url, timeout=4.0)
            if resp.status_code == 200:
                data = resp.json()
                item["title"] = data.get("title") or item["title"]
                item["channel"] = data.get("author_name") or item["channel"]
                if data.get("thumbnail_url"):
                    item["thumbnail"] = data["thumbnail_url"]
                if item["source"] == "youtube" and item.get("video_id"):
                    _YT_META_CACHE[item["video_id"]] = {
                        "title": item["title"],
                        "channel": item["channel"],
                        "thumbnail": item["thumbnail"],
                    }
        except Exception:
            pass

    return item


def _runs_text(obj: Any) -> str:
    if not isinstance(obj, dict):
        return ""
    if "simpleText" in obj:
        return str(obj["simpleText"])
    runs = obj.get("runs") or []
    return "".join(str(r.get("text") or "") for r in runs if isinstance(r, dict))


async def _search_youtube(
    query: str,
    *,
    duration: str = "any",
    sort: str = "relevance",
    live_only: bool = False,
    limit: int = 20,
) -> list[dict[str, Any]]:
    # YouTube search `sp` tokens for native sorting / duration / live-now filter
    params: dict[str, str] = {"search_query": query}
    if live_only:
        params["sp"] = "EgJAAQ=="
    elif duration == "long":
        # Native YouTube >20 min filter guarantees full-length movies/episodes even when sorting by release date
        params["sp"] = "EgIYAg=="
    elif sort in {"newest", "release_newest"}:
        params["sp"] = "CAI="
    elif sort == "views":
        params["sp"] = "CAM="

    async with httpx.AsyncClient(timeout=15.0, headers=_HEADERS, follow_redirects=True) as client:
        resp = await client.get("https://www.youtube.com/results", params=params)
        resp.raise_for_status()
        html = resp.text

    m = re.search(r"var ytInitialData = (\{.*?\});</script>", html)
    if not m:
        return []
    data = json.loads(m.group(1))

    results: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    def _walk(node: Any) -> None:
        if len(results) >= limit * 2:
            return
        if isinstance(node, dict):
            vr = node.get("videoRenderer")
            if isinstance(vr, dict) and vr.get("videoId"):
                vid = str(vr["videoId"])
                if vid not in seen_ids:
                    seen_ids.add(vid)
                    dur_txt = _runs_text(vr.get("lengthText"))
                    badges_blob = str(vr.get("badges") or "") + str(vr.get("thumbnailOverlays") or "")
                    is_live = live_only or (not dur_txt and "LIVE" in badges_blob.upper()) or (not dur_txt)
                    secs = _parse_duration_seconds(dur_txt)
                    # Apply duration filter (skip for live streams)
                    if not is_live:
                        if duration == "short" and secs is not None and secs >= 240:
                            return
                        if duration == "medium" and secs is not None and (secs < 240 or secs > 1200):
                            return
                        if duration == "long" and secs is not None and secs <= 1200:
                            return

                    thumbs = (vr.get("thumbnail") or {}).get("thumbnails") or []
                    thumb = (
                        thumbs[-1]["url"]
                        if thumbs and isinstance(thumbs[-1], dict) and thumbs[-1].get("url")
                        else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                    )
                    desc_snips = vr.get("detailedMetadataSnippets") or []
                    desc = ""
                    if desc_snips and isinstance(desc_snips[0], dict):
                        desc = _runs_text(desc_snips[0].get("snippetText"))

                    title_txt = _runs_text(vr.get("title")) or f"Video {vid}"
                    pub_txt = _runs_text(vr.get("publishedTimeText"))
                    results.append(
                        {
                            "video_uid": f"youtube:{vid}",
                            "source": "youtube",
                            "video_id": vid,
                            "url": f"https://www.youtube.com/watch?v={vid}",
                            "embed_url": f"https://www.youtube.com/embed/{vid}?autoplay=1&rel=0&playsinline=1",
                            "title": title_txt,
                            "channel": _runs_text(vr.get("ownerText"))
                            or _runs_text(vr.get("longBylineText"))
                            or "YouTube",
                            "thumbnail": thumb,
                            "duration": "LIVE" if is_live else dur_txt,
                            "is_live": is_live,
                            "release_year": None if is_live else _extract_release_year(title_txt, pub_txt),
                            "views": _runs_text(vr.get("shortViewCountText"))
                            or _runs_text(vr.get("viewCountText")),
                            "published": pub_txt,
                            "description": desc,
                        }
                    )
            for v in node.values():
                _walk(v)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(data)
    return _apply_release_sort(results[:limit], sort)


async def _search_other_videos(query: str, *, limit: int = 8) -> list[dict[str, Any]]:
    """Finds Vimeo / Dailymotion / online videos using DDGS with graceful fallback."""

    def _run() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen: set[str] = set()

        # 1. Try DDGS video endpoint first
        try:
            vids = list(DDGS().videos(query, max_results=limit))
            for r in vids:
                url = str(r.get("content") or "").strip()
                resolved = resolve_video_url(url)
                if not resolved or resolved["source"] == "youtube":
                    continue
                if resolved["video_uid"] in seen:
                    continue
                seen.add(resolved["video_uid"])
                imgs = r.get("images") or {}
                thumb = (
                    imgs.get("large")
                    or imgs.get("medium")
                    or imgs.get("small")
                    or resolved["thumbnail"]
                )
                resolved["title"] = str(r.get("title") or resolved["title"])
                resolved["channel"] = str(r.get("uploader") or r.get("publisher") or resolved["channel"])
                resolved["duration"] = str(r.get("duration") or "")
                resolved["thumbnail"] = str(thumb or "")
                resolved["description"] = str(r.get("description") or "")[:240]
                out.append(resolved)
        except Exception:
            pass

        # 2. Supplement with Vimeo & Dailymotion site search via reliable web engines
        if len(out) < 4:
            for backend in ("yahoo", "bing", "google"):
                try:
                    hits = list(
                        DDGS().text(
                            f"{query} (site:vimeo.com OR site:dailymotion.com/video)",
                            backend=backend,
                            max_results=limit,
                        )
                    )
                except Exception:
                    continue
                for h in hits:
                    url = str(h.get("href") or "").strip()
                    resolved = resolve_video_url(url)
                    if not resolved or resolved["source"] == "youtube":
                        continue
                    if resolved["video_uid"] in seen:
                        continue
                    seen.add(resolved["video_uid"])
                    resolved["title"] = str(h.get("title") or resolved["title"])
                    resolved["description"] = str(h.get("body") or "")[:240]
                    out.append(resolved)
                if out:
                    break

        return out[:limit]

    return await asyncio.to_thread(_run)


async def search_videos(
    query: str,
    *,
    source: str = "all",  # all | youtube | other
    duration: str = "any",  # any | short | medium | long
    sort: str = "relevance",  # relevance | newest | views
    live_only: bool = False,
    limit: int = 24,
) -> list[dict[str, Any]]:
    q = query.strip()
    if not q:
        return []

    # Direct video URL pasted into search box
    if q.startswith(("http://", "https://")) and resolve_video_url(q):
        return [await enrich_direct_url(q)]

    tasks = []
    if source in {"all", "youtube"} or live_only:
        yt_lim = limit if (source == "youtube" or live_only) else max(12, limit - 6)
        tasks.append(
            _search_youtube(
                q, duration=duration, sort=sort, live_only=live_only, limit=yt_lim
            )
        )
    if source in {"all", "other"} and not live_only:
        other_lim = limit if source == "other" else 6
        tasks.append(_search_other_videos(q, limit=other_lim))

    groups = await asyncio.gather(*tasks, return_exceptions=True)
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for g in groups:
        if isinstance(g, Exception):
            continue
        for item in g:
            if item["video_uid"] not in seen:
                seen.add(item["video_uid"])
                merged.append(item)
    return merged[:limit]


_CATEGORY_PRESETS: dict[str, dict[str, dict[str, Any]]] = {
    "movies": {
        "all": {"q": "full movie free english Popcornflix FilmRise Shout Studios", "duration": "long", "sort": "release_newest"},
        "scifi": {"q": "sci fi full movie Popcornflix FilmRise Shout Studios", "duration": "long", "sort": "release_newest"},
        "action": {"q": "action full movie Popcornflix FilmRise MovieSphere", "duration": "long", "sort": "release_newest"},
        "thriller": {"q": "thriller mystery full movie Popcornflix FilmRise Shout Studios", "duration": "long", "sort": "release_newest"},
        "comedy": {"q": "comedy full movie Popcornflix FilmRise MovieSphere", "duration": "long", "sort": "release_newest"},
        "documentary": {"q": "full documentary film NOVA Frontline BBC National Geographic", "duration": "long", "sort": "release_newest"},
        "classic": {"q": "classic full movie film noir restored english", "duration": "long", "sort": "release_oldest"},
    },
    "tv": {
        "all": {"q": "full episode FilmRise Kitchen Nightmares Forensic Files Unsolved Mysteries", "duration": "long", "sort": "release_newest"},
        "scifi": {"q": "sci fi tv show full episode FilmRise Shout Studios", "duration": "long", "sort": "release_newest"},
        "science": {"q": "NOVA PBS full episode documentary", "duration": "long", "sort": "release_newest"},
        "crime": {"q": "Forensic Files Unsolved Mysteries full episode FilmRise", "duration": "long", "sort": "release_newest"},
        "comedy": {"q": "Taskmaster British comedy full episode", "duration": "long", "sort": "release_newest"},
        "history": {"q": "Timeline World History PBS American Experience full episode", "duration": "long", "sort": "release_newest"},
    },
    "news": {
        "all": {"q": "breaking news top headlines today english", "duration": "any", "sort": "newest"},
        "world": {"q": "world news headlines today bbc reuters ap", "duration": "any", "sort": "newest"},
        "us": {"q": "US news headlines today fox nbc cbs abc", "duration": "any", "sort": "newest"},
        "tech": {"q": "AI technology news today", "duration": "any", "sort": "newest"},
        "finance": {"q": "stock market economy business news today", "duration": "any", "sort": "newest"},
        "science": {"q": "science space astronomy news today", "duration": "any", "sort": "newest"},
    },
    "live": {
        "all": {"q": "live news 24/7 english stream", "live_only": True},
        "news": {"q": "breaking world news live stream english", "live_only": True},
        "space": {"q": "nasa iss live earth view space cam", "live_only": True},
        "music": {"q": "lofi hip hop jazz radio live stream 24/7", "live_only": True},
        "nature": {"q": "live wildlife nature city webcam 4k", "live_only": True},
        "markets": {"q": "live stock market financial news stream", "live_only": True},
        "gaming": {"q": "live gaming stream english", "live_only": True},
    },
}


async def browse_category(
    category: str,
    subfilter: str = "all",
    sort: str = "",
    limit: int = 24,
) -> list[dict[str, Any]]:
    cat = category.lower().strip()
    presets = _CATEGORY_PRESETS.get(cat)
    if not presets:
        raise ValueError(f"Unknown category '{category}'. Use movies, tv, news, or live.")
    cfg = presets.get(subfilter.lower().strip()) or presets["all"]
    effective_sort = sort.strip() if sort.strip() else str(cfg.get("sort", "relevance"))

    # For Movies & TV Shows, NEVER use YouTube's upload-date sort (`sp=CAI=`) which returns spam!
    # Fetch legitimate full-length results by relevance, enrich each with its REAL theatrical/broadcast
    # release year via IMDb/TVMaze, strip clickbait spam, and sort strictly by actual release year!
    if cat in {"movies", "tv"}:
        yt_sort = "views" if effective_sort == "views" else "relevance"
        raw_items = await _search_youtube(
            str(cfg["q"]),
            duration=str(cfg.get("duration", "long")),
            sort=yt_sort,
            live_only=False,
            limit=max(limit + 10, 28),
        )
        enriched = await _enrich_real_release_years(raw_items, "tv" if cat == "tv" else "movie")
        sorted_items = _apply_release_sort(enriched, effective_sort, strict_media_release=True)
        return sorted_items[:limit]

    return await _search_youtube(
        str(cfg["q"]),
        duration=str(cfg.get("duration", "any")),
        sort=effective_sort,
        live_only=bool(cfg.get("live_only", False)),
        limit=limit,
    )


async def fetch_youtube_transcript(video_id: str) -> dict[str, Any]:
    """Fetches YouTube captions locally using youtube-transcript-api."""

    def _run() -> dict[str, Any]:
        api = YouTubeTranscriptApi()
        try:
            fetched = api.fetch(video_id, languages=["en", "en-US", "en-GB"])
        except Exception:
            # Fallback to first available transcript language
            tlist = api.list(video_id)
            first = next(iter(tlist))
            fetched = first.fetch()

        lines: list[str] = []
        plain: list[str] = []
        for seg in fetched:
            start = int(getattr(seg, "start", 0))
            mins, secs = divmod(start, 60)
            txt = str(getattr(seg, "text", "")).replace("\n", " ").strip()
            if txt:
                lines.append(f"[{mins:02d}:{secs:02d}] {txt}")
                plain.append(txt)

        return {
            "video_id": video_id,
            "segment_count": len(lines),
            "timestamped_text": "\n".join(lines),
            "plain_text": " ".join(plain),
        }

    return await asyncio.to_thread(_run)


async def summarize_video_locally(
    *,
    lmstudio: LMStudioClient,
    settings: dict[str, Any],
    video_id: str,
    title: str,
    channel: str,
    url: str,
    description: str = "",
) -> dict[str, Any]:
    """
    Fetches the video transcript (if YouTube) and summarizes it 100% locally
    on the user's RX 7800 XT via LM Studio.
    """
    transcript_text = ""
    has_transcript = False
    if video_id and "youtube" in url.lower():
        try:
            tr = await fetch_youtube_transcript(video_id)
            transcript_text = tr["timestamped_text"]
            has_transcript = bool(transcript_text.strip())
        except Exception:
            has_transcript = False

    # Reuse already-loaded chat LLM to avoid unnecessary VRAM swaps; otherwise load fast model
    loaded = await lmstudio.list_loaded_models()
    loaded_llm = next((m for m in loaded if m["type"] != "embedding"), None)
    target_model = (
        loaded_llm["model_key"]
        if loaded_llm and loaded_llm.get("model_key")
        else str(settings.get("fast_model", "qwen/qwen3.5-9b"))
    )
    ctx_len = int(settings.get("context_length", 16384))
    base_url, ident = await lmstudio.ensure_chat_model(target_model, context_length=ctx_len)

    if has_transcript:
        source_material = f"Timestamped Transcript (truncated to fit context):\n{transcript_text[:18000]}"
    else:
        source_material = (
            f"Captions were unavailable for this video.\n"
            f"Metadata snippet: {description or '(no description)'}"
        )

    prompt = (
        f"Video Title: {title}\n"
        f"Channel: {channel}\n"
        f"URL: {url}\n\n"
        f"{source_material}\n\n"
        "Provide a crisp, well-structured Markdown summary with:\n"
        "1. **TL;DR** (2–3 sentences)\n"
        "2. **Key Takeaways** (5–7 concise bullets; include `[MM:SS]` timestamps if transcript is available)\n"
        "3. **Best For / Why Watch** (1 sentence)"
    )

    summary = await lmstudio.chat_once(
        base_url=base_url,
        model_identifier=ident,
        messages=[
            {
                "role": "system",
                "content": "You are Penelope, a sharp local AI assistant summarizing online videos clearly and concisely.",
            },
            {"role": "user", "content": prompt},
        ],
        temperature=0.3,
        max_tokens=900,
    )

    return {
        "summary": summary,
        "has_transcript": has_transcript,
        "model_used": target_model,
        "transcript_excerpt": transcript_text[:4000] if has_transcript else "",
    }


async def resolve_direct_stream(video_url: str, *, force_refresh: bool = False) -> dict[str, Any]:
    """
    Uses yt-dlp locally to extract a direct playable progressive MP4 stream URL + headers
    (bypassing YouTube iframe Error 153 / embed blocks and ads). Cached in memory for 15 min.
    """
    key = hashlib.sha256(video_url.strip().encode("utf-8")).hexdigest()
    now = time.time()
    if not force_refresh and key in _STREAM_CACHE:
        exp, cached = _STREAM_CACHE[key]
        if exp > now:
            return cached

    def _extract() -> dict[str, Any]:
        is_yt = "youtube.com" in video_url.lower() or "youtu.be" in video_url.lower()
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "format": "22/18/best[ext=mp4][acodec!=none][vcodec!=none]/best[acodec!=none][vcodec!=none]/best",
        }
        if is_yt:
            opts["extractor_args"] = {"youtube": {"player_client": ["android_vr", "web"]}}

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(video_url, download=False)

        stream_url = info.get("url")
        if not stream_url:
            for fmt in reversed(info.get("formats") or []):
                if (
                    fmt.get("url")
                    and fmt.get("vcodec") not in (None, "none")
                    and fmt.get("acodec") not in (None, "none")
                    and fmt.get("protocol") in ("http", "https")
                ):
                    stream_url = fmt["url"]
                    info = fmt
                    break

        if not stream_url:
            raise RuntimeError("No direct playable stream found for this video.")

        ext = str(info.get("ext") or "mp4").lower()
        mime = "video/webm" if ext == "webm" else "video/mp4"
        return {
            "stream_url": stream_url,
            "headers": dict(info.get("http_headers") or _HEADERS),
            "mime": mime,
            "resolution": str(info.get("resolution") or ""),
        }

    result = await asyncio.to_thread(_extract)
    _STREAM_CACHE[key] = (now + 900.0, result)
    return result


_HLS_CACHE: dict[str, tuple[float, str]] = {}
_HLS_INFLIGHT: dict[str, asyncio.Task[str]] = {}
_YT_META_CACHE: dict[str, dict[str, str]] = {}
_YT_HTTP_CLIENT: httpx.AsyncClient | None = None
_YT_VISITOR_DATA: tuple[float, str] = (0.0, "")
_VISIONOS_CLIENT_CTX: dict[str, Any] = {
    "clientName": "VISIONOS",
    "clientVersion": "1.02",
    "deviceMake": "Apple",
    "deviceModel": "RealityDevice17,1",
    "userAgent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 15_7_3) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/26.0 Safari/605.1.15"
    ),
    "osName": "visionOS",
    "osVersion": "26.5.23O471",
    "hl": "en",
}


def _get_yt_http_client() -> httpx.AsyncClient:
    global _YT_HTTP_CLIENT
    if _YT_HTTP_CLIENT is None or _YT_HTTP_CLIENT.is_closed:
        _YT_HTTP_CLIENT = httpx.AsyncClient(
            http2=True,
            timeout=httpx.Timeout(12.0, connect=6.0),
            follow_redirects=True,
            limits=httpx.Limits(max_connections=40, max_keepalive_connections=20),
            headers=_HEADERS,
        )
    return _YT_HTTP_CLIENT


async def _get_visitor_data(force: bool = False) -> str:
    global _YT_VISITOR_DATA
    now = time.time()
    if not force and _YT_VISITOR_DATA[1] and (now - _YT_VISITOR_DATA[0]) < 1800.0:
        return _YT_VISITOR_DATA[1]
    client = _get_yt_http_client()
    r = await client.get("https://www.youtube.com/sw.js_data", timeout=6.0)
    m = re.search(r'"(Cg[A-Za-z0-9_%-]{20,})"', r.text)
    if m:
        _YT_VISITOR_DATA = (now, m.group(1))
        return m.group(1)
    return _YT_VISITOR_DATA[1]


def get_cached_youtube_meta(video_id: str) -> dict[str, str] | None:
    return _YT_META_CACHE.get(video_id)


async def warmup_youtube_fast_path() -> None:
    """Pre-warms HTTP/2 connection + YouTube visitorData at startup so even click #1 takes ~90ms."""
    try:
        await _get_visitor_data()
    except Exception:
        pass


async def _resolve_hls_innertube(video_id: str) -> str | None:
    """Ultra-fast (~90ms) HTTP/2 direct YouTube visionOS InnerTube player call for HLS manifest."""
    for attempt in range(2):
        try:
            visitor_data = await _get_visitor_data(force=(attempt == 1))
            if not visitor_data:
                continue
            client = _get_yt_http_client()
            ctx = {"client": {**_VISIONOS_CLIENT_CTX, "visitorData": visitor_data}}
            headers = {
                "User-Agent": _VISIONOS_CLIENT_CTX["userAgent"],
                "X-Goog-Visitor-Id": visitor_data,
                "X-YouTube-Client-Name": "101",
                "X-YouTube-Client-Version": _VISIONOS_CLIENT_CTX["clientVersion"],
                "Origin": "https://www.youtube.com",
                "Content-Type": "application/json",
            }
            r = await client.post(
                "https://www.youtube.com/youtubei/v1/player?prettyPrint=false",
                headers=headers,
                json={
                    "videoId": video_id,
                    "context": ctx,
                    "contentCheckOk": True,
                    "racyCheckOk": True,
                },
                timeout=5.0,
            )
            if r.status_code != 200:
                continue
            data = r.json()
            vd = data.get("videoDetails") or {}
            if vd.get("title"):
                thumbs = ((vd.get("thumbnail") or {}).get("thumbnails") or [])
                thumb = thumbs[-1].get("url", "") if thumbs else ""
                _YT_META_CACHE[video_id] = {
                    "title": str(vd.get("title") or ""),
                    "channel": str(vd.get("author") or "YouTube"),
                    "thumbnail": str(thumb or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"),
                }
            hls = (data.get("streamingData") or {}).get("hlsManifestUrl")
            if hls and str(hls).startswith("https://"):
                return str(hls)
        except Exception:
            continue
    return None


async def resolve_youtube_hls(video_url: str, *, force_refresh: bool = False) -> str:
    """
    Extracts YouTube's native adaptive HLS master manifest (.m3u8, up to 1080p HD + synced audio).
    Uses direct HTTP/2 InnerTube (~90ms) first, with yt-dlp automatic fallback.
    Deduplicates concurrent in-flight extractions for the same video URL.
    """
    key = hashlib.sha256(video_url.strip().encode("utf-8")).hexdigest()
    now = time.time()
    if not force_refresh and key in _HLS_CACHE:
        exp, cached_url = _HLS_CACHE[key]
        if exp > now:
            return cached_url

    if not force_refresh and key in _HLS_INFLIGHT:
        return await _HLS_INFLIGHT[key]

    def _extract_hls_ytdlp() -> str:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(video_url, download=False)
        for fmt in info.get("formats") or []:
            if "m3u8" in (fmt.get("protocol") or "") and fmt.get("manifest_url"):
                return str(fmt["manifest_url"])
        if info.get("manifest_url"):
            return str(info["manifest_url"])
        raise RuntimeError("No HLS manifest available for this video.")

    async def _run_and_cache() -> str:
        try:
            vid = _extract_youtube_id(video_url)
            manifest_url = await _resolve_hls_innertube(vid) if vid else None
            if not manifest_url:
                manifest_url = await asyncio.to_thread(_extract_hls_ytdlp)
            _HLS_CACHE[key] = (time.time() + 900.0, manifest_url)
            return manifest_url
        finally:
            _HLS_INFLIGHT.pop(key, None)

    task = asyncio.create_task(_run_and_cache())
    _HLS_INFLIGHT[key] = task
    return await task
