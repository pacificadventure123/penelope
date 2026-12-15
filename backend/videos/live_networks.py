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
        "hls_urls": [
            "https://cbsn-us.cbsnstream.cbsnews.com/out/v1/55a8648e8f134e82a470f83d562deeca/master.m3u8"
        ],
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
        "hls_urls": [
            "https://dwamdstream102.akamaized.net/hls/live/2015525/dwstream102/index.m3u8"
        ],
        "badge_color": "#22d3ee",
    },
    {
        "id": "france24",
        "name": "France 24 English",
        "category": "World News",
        "handle": "FRANCE24English",
        "fallback_query": "FRANCE 24 English live",
        "match_terms": ["france 24"],
        "hls_urls": [
            "https://static.france24.com/live/F24_EN_HI_HLS/live_web.m3u8"
        ],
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
    # --- Cycle 1 Expansion (+11 Verified English Satellite & Broadcast Networks) ---
    {
        "id": "euronews",
        "name": "Euronews English",
        "category": "World News",
        "handle": "euronews",
        "fallback_query": "Euronews English live",
        "match_terms": ["euronews"],
        "badge_color": "#38bdf8",
    },
    {
        "id": "gb_news",
        "name": "GB News",
        "category": "UK & Europe",
        "handle": "GBNewsOnline",
        "fallback_query": "GB News live stream",
        "match_terms": ["gb news"],
        "badge_color": "#ef4444",
    },
    {
        "id": "cbc_news",
        "name": "CBC News",
        "category": "Canada",
        "handle": "CBCNews",
        "fallback_query": "CBC News live stream",
        "match_terms": ["cbc news"],
        "badge_color": "#f43f5e",
    },
    {
        "id": "abc_aus",
        "name": "ABC News Australia",
        "category": "Asia-Pacific",
        "handle": "NewsOnABC",
        "fallback_query": "ABC News Australia live",
        "match_terms": ["abc news"],
        "badge_color": "#2dd4bf",
    },
    {
        "id": "nhk_world",
        "name": "NHK World-Japan",
        "category": "Asia-Pacific",
        "handle": "NHKWORLDJAPAN",
        "fallback_query": "NHK World Japan live english",
        "match_terms": ["nhk"],
        "hls_urls": [
            "https://nhkwlive-ojp.akamaized.net/hls/live/2003459/nhkwlive-ojp-en/index.m3u8"
        ],
        "badge_color": "#60a5fa",
    },
    {
        "id": "cna_asia",
        "name": "CNA (Channel NewsAsia)",
        "category": "Asia-Pacific",
        "handle": "channelnewsasia",
        "fallback_query": "CNA live channel news asia",
        "match_terms": ["cna", "channel newsasia"],
        "badge_color": "#f87171",
    },
    {
        "id": "trt_world",
        "name": "TRT World",
        "category": "World News",
        "handle": "trtworld",
        "fallback_query": "TRT World live english",
        "match_terms": ["trt world"],
        "badge_color": "#06b6d4",
    },
    {
        "id": "wion",
        "name": "WION World News",
        "category": "Asia-Pacific",
        "handle": "WION",
        "fallback_query": "WION live english",
        "match_terms": ["wion"],
        "badge_color": "#f59e0b",
    },
    {
        "id": "fox_weather",
        "name": "FOX Weather",
        "category": "Weather",
        "handle": "foxweather",
        "fallback_query": "FOX Weather live stream",
        "match_terms": ["fox weather"],
        "badge_color": "#0ea5e9",
    },
    {
        "id": "yahoo_finance",
        "name": "Yahoo Finance",
        "category": "Finance",
        "handle": "YahooFinance",
        "fallback_query": "Yahoo Finance live stream",
        "match_terms": ["yahoo finance"],
        "badge_color": "#a855f7",
    },
    {
        "id": "arirang",
        "name": "Arirang TV (Korea)",
        "category": "Asia-Pacific",
        "handle": "ArirangCoKrArirangNEWS",
        "fallback_query": "Arirang TV live english",
        "match_terms": ["arirang"],
        "badge_color": "#34d399",
    },
    # --- Cycle 2 Expansion (+7 Verified English Satellite & Direct HLS Networks) ---
    {
        "id": "newsmax",
        "name": "Newsmax2 TV",
        "category": "US News",
        "handle": "NewsmaxTV",
        "fallback_query": "Newsmax live stream",
        "match_terms": ["newsmax"],
        "badge_color": "#3b82f6",
    },
    {
        "id": "reuters",
        "name": "Reuters Live",
        "category": "World News",
        "handle": "Reuters",
        "fallback_query": "Reuters live news",
        "match_terms": ["reuters"],
        "badge_color": "#f97316",
    },
    {
        "id": "talk_tv",
        "name": "TalkTV UK 24/7",
        "category": "UK & Europe",
        "handle": "TalkTV",
        "fallback_query": "TalkTV live stream UK",
        "match_terms": ["talktv", "talk"],
        "badge_color": "#e11d48",
    },
    {
        "id": "ndtv_24x7",
        "name": "NDTV 24x7 English",
        "category": "Asia-Pacific",
        "handle": "NDTV",
        "fallback_query": "NDTV 24x7 live english",
        "match_terms": ["ndtv"],
        "badge_color": "#ef4444",
    },
    {
        "id": "cgtn",
        "name": "CGTN English 24/7",
        "category": "World News",
        "handle": "CGTN",
        "fallback_query": "CGTN live english",
        "match_terms": ["cgtn"],
        "badge_color": "#2563eb",
    },
    {
        "id": "nsf_space",
        "name": "NASASpaceflight 24/7",
        "category": "Science & Space",
        "handle": "NASASpaceflight",
        "fallback_query": "NASASpaceflight Starbase Live 24/7",
        "match_terms": ["nasaspaceflight", "starbase", "space coast"],
        "badge_color": "#6366f1",
    },
    {
        "id": "cgtn_doc",
        "name": "CGTN Documentary",
        "category": "Documentaries",
        "fallback_query": "CGTN Documentary live english",
        "match_terms": ["cgtn documentary"],
        "hls_urls": [
            "https://news.cgtn.com/resource/live/document/cgtn-doc.m3u8"
        ],
        "badge_color": "#14b8a6",
    },
    # --- Cycle 3 Expansion: +8 Major 24/7 Movie Channels ---
    {
        "id": "paramount_movies",
        "name": "Paramount Movie Channel",
        "category": "Movies 24/7",
        "hls_urls": ["https://jmp2.uk/plu-5cb0cae7a461406ffe3f5213.m3u8"],
        "badge_color": "#38bdf8",
    },
    {
        "id": "amc_thrillers",
        "name": "AMC Thrillers",
        "category": "Movies 24/7",
        "hls_urls": ["https://amc-rushbyamc-1-us.vizio.wurl.tv/playlist.m3u8"],
        "badge_color": "#f59e0b",
    },
    {
        "id": "hallmark_movies",
        "name": "Hallmark Movies & More",
        "category": "Movies 24/7",
        "hls_urls": [
            "https://dbrb49pjoymg4.cloudfront.net/v1/master/3fec3e5cac39a52b2132f9c66c83dae043dc17d4/prod_default_xumo-ams-aws/master.m3u8?ads.xumo_channelId=99991709"
        ],
        "badge_color": "#c084fc",
    },
    {
        "id": "moviesphere",
        "name": "MovieSphere",
        "category": "Movies 24/7",
        "hls_urls": ["https://moviesphereuk-samsunguk.amagi.tv/playlist.m3u8"],
        "badge_color": "#fb7185",
    },
    {
        "id": "pluto_action_movies",
        "name": "Pluto TV Action Movies",
        "category": "Movies 24/7",
        "hls_urls": ["https://jmp2.uk/plu-62ea3c2e4823db00072788ed.m3u8"],
        "badge_color": "#ef4444",
    },
    {
        "id": "pluto_comedy_movies",
        "name": "Pluto TV Comedy Movies",
        "category": "Movies 24/7",
        "hls_urls": ["https://jmp2.uk/plu-62ea3d24b8e02600071fa296.m3u8"],
        "badge_color": "#facc15",
    },
    {
        "id": "dust_scifi",
        "name": "DUST Sci-Fi Movies",
        "category": "Movies 24/7",
        "hls_urls": ["https://dqi7ayt2o24fn.cloudfront.net/playlist.m3u8"],
        "badge_color": "#818cf8",
    },
    {
        "id": "gravitas_movies",
        "name": "Gravitas Movies",
        "category": "Movies 24/7",
        "hls_urls": ["https://d6dg3ebeih71x.cloudfront.net/Gravitas_Movies.m3u8"],
        "badge_color": "#34d399",
    },
    # --- Cycle 3 Expansion: +8 Major Broadcast / Satellite / Sports Networks ---
    {
        "id": "cbs_sports_hq",
        "name": "CBS Sports HQ",
        "category": "Sports",
        "hls_urls": ["https://jmp2.uk/plu-5e9f2c05172a0f0007db4786.m3u8"],
        "badge_color": "#3b82f6",
    },
    {
        "id": "nbc_sports_now",
        "name": "NBC Sports NOW",
        "category": "Sports",
        "hls_urls": [
            "https://d4whmvwm0rdvi.cloudfront.net/10007/99993008/hls/master.m3u8?ads.xumo_channelId=99993008"
        ],
        "badge_color": "#f59e0b",
    },
    {
        "id": "nfl_channel",
        "name": "NFL Channel",
        "category": "Sports",
        "hls_urls": ["https://jmp2.uk/plu-5ced7d5df64be98e07ed47b6.m3u8"],
        "badge_color": "#2563eb",
    },
    {
        "id": "nhl_network",
        "name": "NHL Network",
        "category": "Sports",
        "hls_urls": ["https://nhl-firetv.amagi.tv/playlist.m3u8"],
        "badge_color": "#94a3b8",
    },
    {
        "id": "cnbc_uk",
        "name": "CNBC UK",
        "category": "Finance",
        "hls_urls": [
            "https://amg01079-nbcuuk-amg01079c2-samsung-gb-1258.playouts.now.amagi.tv/playlist.m3u8"
        ],
        "badge_color": "#22d3ee",
    },
    {
        "id": "court_tv",
        "name": "Court TV",
        "category": "News & Law",
        "hls_urls": [
            "https://cdn-uw2-prod.tsv2.amagi.tv/linear/amg01438-ewscrippscompan-courttv-tablo/playlist.m3u8"
        ],
        "badge_color": "#fb923c",
    },
    {
        "id": "comet_tv",
        "name": "Comet Sci-Fi TV",
        "category": "Entertainment",
        "hls_urls": ["https://fast-channels.sinclairstoryline.com/COMET/index.m3u8"],
        "badge_color": "#a78bfa",
    },
    {
        "id": "ion_tv",
        "name": "ION Television",
        "category": "Entertainment",
        "hls_urls": [
            "https://wurlewscripps.global.transmit.live/hls/68b9b0338cacd6fc468c222c/v1/scripps_ion_1/vizio_us/latest/main/hls/playlist.m3u8"
        ],
        "badge_color": "#38bdf8",
    },
    # --- Cycle 4 Expansion: +8 Verified 24/7 Movie Channels ---
    {
        "id": "charge_movies",
        "name": "Charge! Action Movies",
        "category": "Movies 24/7",
        "hls_urls": ["https://fast-channels.sinclairstoryline.com/CHARGE/index.m3u8"],
        "badge_color": "#f97316",
    },
    {
        "id": "artflix_classics",
        "name": "ARTFLIX Movie Classics",
        "category": "Movies 24/7",
        "hls_urls": ["https://amogonetworx-artflix-1-nl.samsung.wurl.tv/playlist.m3u8"],
        "badge_color": "#eab308",
    },
    {
        "id": "outersphere_scifi",
        "name": "OuterSphere Sci-Fi",
        "category": "Movies 24/7",
        "hls_urls": ["https://d3o593mz1glx8d.cloudfront.net/OuterSphere_US.m3u8"],
        "badge_color": "#8b5cf6",
    },
    {
        "id": "mytime_movies",
        "name": "MyTime Movie Network",
        "category": "Movies 24/7",
        "hls_urls": [
            "https://appletree-mytimeuk-rakuten.amagi.tv/playlist.m3u8",
            "https://appletree-mytimeau-samsung.amagi.tv/playlist.m3u8",
        ],
        "badge_color": "#ec4899",
    },
    {
        "id": "pluto_thrillers",
        "name": "Pluto TV Thrillers",
        "category": "Movies 24/7",
        "hls_urls": ["https://jmp2.uk/plu-5b4e69e08291147bd04a9fd7.m3u8"],
        "badge_color": "#f43f5e",
    },
    {
        "id": "pluto_terror",
        "name": "Pluto TV Terror (Horror)",
        "category": "Movies 24/7",
        "hls_urls": ["https://jmp2.uk/plu-5c6dc88fcd232425a6e0f06e.m3u8"],
        "badge_color": "#dc2626",
    },
    {
        "id": "pluto_westerns",
        "name": "Pluto TV Westerns",
        "category": "Movies 24/7",
        "hls_urls": ["https://jmp2.uk/plu-5b4e94282d4ec87bdcbb87cd.m3u8"],
        "badge_color": "#d97706",
    },
    {
        "id": "pluto_spotlight",
        "name": "Pluto TV Spotlight Movies",
        "category": "Movies 24/7",
        "hls_urls": ["https://jmp2.uk/plu-5ba3fb9c4b078e0f37ad34e8.m3u8"],
        "badge_color": "#60a5fa",
    },
    # --- Cycle 4 Expansion: +8 Major Sports / News / Docs / Drama Networks ---
    {
        "id": "espn_ocho",
        "name": "ESPN8: The Ocho",
        "category": "Sports",
        "hls_urls": ["https://d3b6q2ou5kp8ke.cloudfront.net/ESPNTheOcho.m3u8"],
        "badge_color": "#ef4444",
    },
    {
        "id": "mlb_channel",
        "name": "MLB Channel",
        "category": "Sports",
        "hls_urls": ["https://jmp2.uk/plu-5e66968a70f34c0007d050be.m3u8"],
        "badge_color": "#2563eb",
    },
    {
        "id": "redbull_tv",
        "name": "Red Bull TV",
        "category": "Sports",
        "hls_urls": [
            "https://rbmn-live.akamaized.net/hls/live/590964/BoRB-AT/master.m3u8",
            "https://3ea22335.wurl.com/master/f36d25e7e52f1ba8d7e56eb859c636563214f541/UmFrdXRlblRWLWdiX1JlZEJ1bGxUVl9ITFM/playlist.m3u8",
        ],
        "badge_color": "#e11d48",
    },
    {
        "id": "cheddar_news",
        "name": "Cheddar News",
        "category": "Finance",
        "hls_urls": ["https://hls.livecdn.io/cheddar.com/cheddar/playlist.m3u8"],
        "badge_color": "#fbbf24",
    },
    {
        "id": "curiosity_now",
        "name": "Curiosity NOW",
        "category": "Documentaries",
        "hls_urls": [
            "https://eafbca58.wurl.com/master/319dc4325e352117ff2ba16d22f2fb8968990c39/U2VsZWN0VFZfQ3VyaW9zaXR5Tk9XVVNfSExT/playlist.m3u8"
        ],
        "badge_color": "#f59e0b",
    },
    {
        "id": "history_hit",
        "name": "History Hit",
        "category": "Documentaries",
        "hls_urls": ["https://lds-timeline-rakuten.amagi.tv/playlist.m3u8"],
        "badge_color": "#fb923c",
    },
    {
        "id": "pbs_nature",
        "name": "PBS Nature",
        "category": "Documentaries",
        "hls_urls": ["https://d3mr43kyql7wgk.cloudfront.net/PBS_Nature.m3u8"],
        "badge_color": "#22c55e",
    },
    {
        "id": "bbc_drama_us",
        "name": "BBC Drama US",
        "category": "Entertainment",
        "hls_urls": [
            "https://linear-938.frequency.stream/mt/vizio/938/hls/master/playlist.m3u8"
        ],
        "badge_color": "#a855f7",
    },
]

_CACHE_TTL_SECONDS = 900  # 15 minutes before automatic re-check on list
_IS_LIVE_NEEDLE = '"isLiveNow":true'


_OFFICIAL_CDN_HOSTS = (
    "youtube.com",
    "akamaized.net",
    "cbsnews.com",
    "cbsivideo.com",
    "france24.com",
    "amagi.tv",
    "wurl.tv",
    "wurl.com",
    "sinclairstoryline.com",
    "pbs.org",
    "pbskids.org",
    "nbcuni.com",
    "cloudfront.net",
    "cgtn.com",
    "dai.google.com",
    "livecdn.io",
    "uplynk.com",
    "transmit.live",
    "30a-tv.com",
    "otteravision.com",
    "frequency.stream",
)

_PUBLIC_RELAY_HOSTS = (
    "jmp2.uk",
    "mjh.nz",
)


def classify_stream_source(video: dict[str, Any] | None) -> tuple[str, str]:
    """
    Classifies a public stream's origin host for transparency:
      - 'official': Official broadcaster CDN or official network YouTube channel
      - 'relay': Public FAST/FTA aggregator relay (e.g. Pluto/mjh public redirector)
      - 'questionable': Unverified third-party host — highlighted in UI for user review
    """
    if not video:
        return "official", ""
    if video.get("source") == "youtube":
        return "official", "Official YouTube live feed"
    url = str(video.get("hls_url") or video.get("url") or "").lower()
    if any(h in url for h in _OFFICIAL_CDN_HOSTS):
        return "official", "Official broadcaster / FAST CDN"
    if any(h in url for h in _PUBLIC_RELAY_HOSTS):
        return "relay", "Public FAST relay — verify regional availability & source"
    return "questionable", "Third-party unverified stream host — review before use"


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
        "hls_url": "",
        "title": title or f"{network['name']} Live",
        "channel": channel or network["name"],
        "thumbnail": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "duration": "LIVE",
        "is_live": True,
        "views": "",
        "published": "Live Now",
        "description": f"Verified active livestream for {network['name']}.",
    }


def _build_hls_payload(network: dict[str, Any], hls_url: str) -> dict[str, Any]:
    return {
        "video_uid": f"hls:{network['id']}",
        "source": "hls",
        "video_id": network["id"],
        "url": hls_url,
        "embed_url": "",
        "hls_url": hls_url,
        "title": f"{network['name']} (Direct Internet Broadcast)",
        "channel": network["name"],
        "thumbnail": "",
        "duration": "LIVE",
        "is_live": True,
        "views": "",
        "published": "Live Broadcast",
        "description": f"Verified direct HLS internet stream for {network['name']}.",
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

    async def check_hls_is_live(self, client: httpx.AsyncClient, hls_url: str) -> bool:
        if not hls_url:
            return False
        try:
            resp = await client.get(hls_url, timeout=8.0)
            return resp.status_code == 200 and "#EXTM3U" in resp.text
        except Exception:
            return False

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
        # Stage 0: Direct open-internet HLS (.m3u8) broadcast feeds (if preferred/configured)
        for hls_url in network.get("hls_urls") or []:
            if await self.check_hls_is_live(client, hls_url):
                return _build_hls_payload(network, hls_url)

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

        # Verify existing cached video ID / HLS URL first so we know if it went down
        prev_video = (cached or {}).get("video") or {}
        prev_hls = prev_video.get("hls_url")
        prev_vid = prev_video.get("video_id")
        if prev_hls:
            if await self.check_hls_is_live(client, str(prev_hls)):
                tier, tier_note = classify_stream_source(prev_video)
                entry = {
                    "id": nid,
                    "name": network["name"],
                    "category": network["category"],
                    "badge_color": network["badge_color"],
                    "status": "live",
                    "source_tier": tier,
                    "source_note": tier_note,
                    "checked_at": _utc_iso(),
                    "checked_ts": now,
                    "video": prev_video,
                }
                self._cache[nid] = entry
                return {**entry, "healed": False}
            healed = True
        elif prev_vid and prev_video.get("source") == "youtube":
            still_live, title = await self.check_video_is_live(client, str(prev_vid))
            if still_live:
                video = dict(prev_video)
                if title:
                    video["title"] = title
                tier, tier_note = classify_stream_source(video)
                entry = {
                    "id": nid,
                    "name": network["name"],
                    "category": network["category"],
                    "badge_color": network["badge_color"],
                    "status": "live",
                    "source_tier": tier,
                    "source_note": tier_note,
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
            tier, tier_note = classify_stream_source(fresh)
            entry = {
                "id": nid,
                "name": network["name"],
                "category": network["category"],
                "badge_color": network["badge_color"],
                "status": "live",
                "source_tier": tier,
                "source_note": tier_note,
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
            "source_tier": "official",
            "source_note": "",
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
