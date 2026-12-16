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
from backend.videos.iptv_directory import EnglishIPTVDirectory
from backend.videos.service import _HEADERS, _search_youtube

CATEGORY_ORDER: list[str] = [
    "Major US Networks",
    "Movies 24/7",
    "HD 1080p",
    "British TV",
    "Sports",
    "World & Business News",
    "TV Series & Entertainment",
    "Documentaries & Science",
    "Kids & Family",
    "Music & Radio",
    "Lifestyle & Community",
]

_MAJOR_US_PREFIXES = (
    "fox ", "livenow from fox", "nbc ", "cbs ", "abc ", "cnn", "pbs ", "ion ", "c-span",
    "scripps", "court tv", "cheddar", "newsnation",
)


def normalize_network_category(network: dict[str, Any]) -> str:
    """Maps every channel into one of 9 clean, logical TV Guide sections."""
    raw = str(network.get("category") or "").strip()
    name_low = str(network.get("name") or "").lower()

    # Keep dedicated sections intact when explicitly categorized
    if raw == "Major US Networks":
        return "Major US Networks"
    if raw == "Movies 24/7":
        return "Movies 24/7"
    if raw == "British TV" or raw == "UK & Europe":
        return "British TV"
    if raw == "Sports":
        return "Sports"

    # Promote FOX / NBC / CBS / ABC / CNN / PBS / ION / C-SPAN / Scripps into Major US Networks
    if any(name_low.startswith(p) for p in _MAJOR_US_PREFIXES) and "australia" not in name_low and "kids" not in name_low and "sports" not in name_low:
        return "Major US Networks"
    if raw in {"US News", "US & World"}:
        return "Major US Networks"

    if raw == "HD 1080p":
        return "HD 1080p"
    if raw in {"World News", "Asia-Pacific", "Canada", "Finance", "Weather", "News & Law"}:
        return "World & Business News"
    if raw in {"Entertainment", "TV Series & Entertainment"}:
        return "TV Series & Entertainment"
    if raw in {"Documentaries", "Documentary", "Science & Space", "Documentaries & Science"}:
        return "Documentaries & Science"
    if raw in {"Family & Kids", "Kids & Family"} or "kids" in name_low:
        return "Kids & Family"
    if raw in {"Music & Radio", "Lifestyle & Community"}:
        return raw
    return "TV Series & Entertainment"


def _infer_country(network: dict[str, Any], clean_cat: str) -> str:
    explicit = str(network.get("country") or "").strip().upper()
    if explicit:
        return explicit
    name_low = str(network.get("name") or "").lower()
    if clean_cat == "Major US Networks":
        return "US"
    if clean_cat == "British TV" or any(
        k in name_low for k in ("bbc", "itv", "sky news", "gb news", "channel 4", "uk", "british")
    ):
        return "UK"
    if any(k in name_low for k in ("cbc", "ctv", "cp24", "canada", "global news")):
        return "CA"
    if any(k in name_low for k in ("australia", "abc news au", "7news", "9news", "sbs")):
        return "AU"
    if any(k in name_low for k in ("us ", "usa", "america", "new york", "chicago", "miami", "dallas", "boston", "pluto", "plex", "amc", "xumo", "filmrise", "ion")):
        return "US"
    return "INTL"


LIVE_NETWORKS: list[dict[str, Any]] = [
    # === MAJOR US BROADCAST NETWORKS (FOX, NBC, CBS, ABC, CNN, PBS, ION) ===
    {
        "id": "livenow_fox",
        "name": "LiveNOW from FOX",
        "category": "Major US Networks",
        "handle": "LiveNOWfromFOX",
        "fallback_query": "LiveNOW from FOX live stream",
        "match_terms": ["livenow", "fox"],
        "badge_color": "#f97316",
    },
    {
        "id": "fox_ny_wnyw",
        "name": "FOX 5 New York (WNYW)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://cdn-uw2-prod.tsv2.amagi.tv/linear/amg00488-foxdigital-wnyw-lgus/playlist.m3u8"],
        "badge_color": "#f97316",
    },
    {
        "id": "fox_dc_wttg",
        "name": "FOX 5 Washington DC (WTTG)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://amg00488-foxdigital-fox5dcwttg-vizious-c0eh0.amagi.tv/playlist/amg00488-foxdigital-fox5dcwttg-vizious/playlist.m3u8"],
        "badge_color": "#f97316",
    },
    {
        "id": "fox_sf_ktvu",
        "name": "FOX 2 San Francisco (KTVU)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://amg00488-foxdigital-fox2sanfranciscoktvu-vizious-cshim.amagi.tv/playlist/amg00488-foxdigital-fox2sanfranciscoktvu-vizious/playlist.m3u8"],
        "badge_color": "#f97316",
    },
    {
        "id": "fox_detroit_wjbk",
        "name": "FOX 2 Detroit (WJBK)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://amg00488-foxdigital-fox2detroitwjbk-vizious-v1gln.amagi.tv/playlist/amg00488-foxdigital-fox2detroitwjbk-vizious/playlist.m3u8"],
        "badge_color": "#f97316",
    },
    {
        "id": "fox_atlanta_waga",
        "name": "FOX 5 Atlanta (WAGA)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://amg00488-foxdigital-fox5atlantawaga-vizious-3m41r.amagi.tv/playlist/amg00488-foxdigital-fox5atlantawaga-vizious/playlist.m3u8"],
        "badge_color": "#f97316",
    },
    {
        "id": "fox_philly_wtxf",
        "name": "FOX 29 Philadelphia (WTXF)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://amg00488-foxdigital-fox29philadelphiawtx-vizious-x0v1b.amagi.tv/playlist/amg00488-foxdigital-fox29philadelphiawtx-vizious/playlist.m3u8"],
        "badge_color": "#f97316",
    },
    {
        "id": "nbc_news",
        "name": "NBC News NOW",
        "category": "Major US Networks",
        "handle": "NBCNews",
        "fallback_query": "NBC News NOW live stream",
        "match_terms": ["nbc news"],
        "badge_color": "#a78bfa",
    },
    {
        "id": "nbc_chicago_wmaq",
        "name": "NBC 5 Chicago (WMAQ)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://d368vp0qqzvkid.cloudfront.net/11603/88889704/hls/master.m3u8?ads.xumo_channelId=88889704a&ads.xumo_ifaType=&ads.xumo_providerId=3818&ads.xumo_providerName=NBCNCHI"],
        "badge_color": "#a78bfa",
    },
    {
        "id": "nbc_bay_area_kntv",
        "name": "NBC Bay Area (KNTV)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://d368vp0qqzvkid.cloudfront.net/11603/88889711/hls/master.m3u8?ads.xumo_channelId=88889711a&ads.xumo_ifaType=&ads.xumo_providerId=3822&ads.xumo_providerName=NBCNBA"],
        "badge_color": "#a78bfa",
    },
    {
        "id": "nbc_miami_wtvj",
        "name": "NBC 6 South Florida (WTVJ)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://nbculocallive.akamaized.net/hls/live/2037498/miami/stream1/master.m3u8"],
        "badge_color": "#a78bfa",
    },
    {
        "id": "nbc_boston_wbts",
        "name": "NBC 10 Boston (WBTS)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://d368vp0qqzvkid.cloudfront.net/11603/88889713/hls/master.m3u8?ads.xumo_channelId=88889713a&ads.xumo_ifaType=&ads.xumo_providerId=3820&ads.xumo_providerName=NBCNBOS"],
        "badge_color": "#a78bfa",
    },
    {
        "id": "nbc_dallas_kxas",
        "name": "NBC 5 Dallas-Fort Worth (KXAS)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://d368vp0qqzvkid.cloudfront.net/11603/88889706/hls/master.m3u8?ads.xumo_channelId=88889706a&ads.xumo_ifaType=&ads.xumo_providerId=3831&ads.xumo_providerName=NBCNDAL"],
        "badge_color": "#a78bfa",
    },
    {
        "id": "nbc_lx",
        "name": "NBC LX",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://nbculocallive.akamaized.net/hls/live/2037096/lx/use1.m3u8"],
        "badge_color": "#a78bfa",
    },
    {
        "id": "cbs_news",
        "name": "CBS News 24/7",
        "category": "Major US Networks",
        "handle": "CBSNews",
        "fallback_query": "CBS News 24/7 live",
        "match_terms": ["cbs news"],
        "hls_urls": [
            "https://cbsn-us.cbsnstream.cbsnews.com/out/v1/55a8648e8f134e82a470f83d562deeca/master.m3u8"
        ],
        "badge_color": "#60a5fa",
    },
    {
        "id": "cbs_news_ny",
        "name": "CBS News New York",
        "category": "Major US Networks",
        "quality": "720p",
        "hls_urls": ["https://cbsn-ny.cbsnstream.cbsnews.com/out/v1/ec3897d58a9b45129a77d67aa247d136/master.m3u8"],
        "badge_color": "#60a5fa",
    },
    {
        "id": "cbs_news_la",
        "name": "CBS News Los Angeles",
        "category": "Major US Networks",
        "quality": "720p",
        "hls_urls": ["https://cbsn-la.cbsnstream.cbsnews.com/out/v1/57b6c4534a164accb6b1872b501e0028/master.m3u8"],
        "badge_color": "#60a5fa",
    },
    {
        "id": "cbs_news_sf",
        "name": "CBS News Bay Area",
        "category": "Major US Networks",
        "quality": "720p",
        "hls_urls": ["https://cbsn-sf.cbsnstream.cbsnews.com/out/v1/dac63c1abb3f4a2dac9f508f44bb072a/master.m3u8"],
        "badge_color": "#60a5fa",
    },
    {
        "id": "cbs_news_boston",
        "name": "CBS News Boston",
        "category": "Major US Networks",
        "quality": "720p",
        "hls_urls": ["https://cbsn-bos.cbsnstream.cbsnews.com/out/v1/589d66ec6eb8434c96c28de0370d1326/master.m3u8"],
        "badge_color": "#60a5fa",
    },
    {
        "id": "cbs_news_miami",
        "name": "CBS News Miami",
        "category": "Major US Networks",
        "quality": "720p",
        "hls_urls": ["https://cbsn-mia.cbsnstream.cbsnews.com/out/v1/ac174b7938264d24ae27e56f6584bca0/master.m3u8"],
        "badge_color": "#60a5fa",
    },
    {
        "id": "abc_news",
        "name": "ABC News Live",
        "category": "Major US Networks",
        "handle": "ABCNews",
        "fallback_query": "ABC News Live stream",
        "match_terms": ["abc news"],
        "hls_urls": ["https://abcnews-livestreams.akamaized.net/out/v1/42a9b78d0a1f4b6599bbdfb1ae512bc4/abcn-live-01-cmaf-manifest/abcn-live-01-index.m3u8"],
        "badge_color": "#38bdf8",
    },
    {
        "id": "abc_news_live_2",
        "name": "ABC News Live 2",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://abcnews-livestreams.akamaized.net/out/v1/d2152c41f0834ad585e5157619b5887b/abcn-live-02-cmaf-manifest/abcn-live-02-index.m3u8"],
        "badge_color": "#38bdf8",
    },
    {
        "id": "abc_houston_ktrk",
        "name": "ABC 13 Houston (KTRK)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://amg01438-amg01438c18-vizio-us-10901.playouts.now.amagi.tv/playlist.m3u8"],
        "badge_color": "#38bdf8",
    },
    {
        "id": "abc_baltimore_wmar",
        "name": "ABC 2 Baltimore (WMAR)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://amg01438-amg01438c22-vizio-us-10908.playouts.now.amagi.tv/playlist.m3u8"],
        "badge_color": "#38bdf8",
    },
    {
        "id": "abc_denver_kmgh",
        "name": "ABC 7 Denver (KMGH)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://content.uplynk.com/channel/64ca339f04964a5e961c3207a7771bf1.m3u8"],
        "badge_color": "#38bdf8",
    },
    {
        "id": "cnn_live",
        "name": "CNN Headlines",
        "category": "Major US Networks",
        "handle": "CNN",
        "fallback_query": "CNN live news headlines",
        "match_terms": ["cnn"],
        "badge_color": "#ef4444",
    },
    {
        "id": "cnn_originals",
        "name": "CNN Originals",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://amg01918-cnnus-amg01918c2-vizio-us-9192.playouts.now.amagi.tv/playlist/amg01918-cnnus-cnnoriginals-vizious/playlist.m3u8"],
        "badge_color": "#ef4444",
    },
    {
        "id": "pbs_kqed",
        "name": "PBS KQED (San Francisco)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://kqeddt2.lls.pbs.org/kqeddt2-hls.m3u8"],
        "badge_color": "#3b82f6",
    },
    {
        "id": "pbs_kvie",
        "name": "PBS KVIE (Sacramento)",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://kviedt2.lls.pbs.org/kviedt2-hls.m3u8"],
        "badge_color": "#3b82f6",
    },
    {
        "id": "ion_tv",
        "name": "ION TV",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://wurlewscripps.global.transmit.live/hls/68b9b0338cacd6fc468c222c/v1/scripps_ion_1/vizio_us/latest/main/hls/playlist.m3u8"],
        "badge_color": "#14b8a6",
    },
    {
        "id": "ion_mystery",
        "name": "ION Mystery",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://bdd9b4ef.wurl.com/master/f36d25e7e52f1ba8d7e56eb859c636563214f541/Vml6aW9fSU9OTXlzdGVyeV9ITFM/playlist.m3u8"],
        "badge_color": "#0d9488",
    },
    {
        "id": "ion_plus",
        "name": "ION Plus",
        "category": "Major US Networks",
        "quality": "1080p",
        "hls_urls": ["https://cdn-uw2-prod.tsv2.amagi.tv/linear/amg01438-ewscrippscompan-ionplus-tablo/playlist.m3u8"],
        "badge_color": "#2dd4bf",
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
        "name": "BBC Drama",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": [
            "https://linear-938.frequency.stream/mt/vizio/938/hls/master/playlist.m3u8"
        ],
        "badge_color": "#a855f7",
    },
    # --- Cycle 5 Expansion: +6 Verified 1080p HD Channels ---
    {
        "id": "accuweather_hd",
        "name": "AccuWeather NOW",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": [
            "https://cdn-ue1-prod.tsv2.amagi.tv/linear/amg00684-accuweather-accuweather-plex/playlist.m3u8"
        ],
        "badge_color": "#f97316",
    },
    {
        "id": "cbs_48_hours_hd",
        "name": "CBS 48 Hours",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": [
            "https://dai.google.com/linear/hls/event/JUr94WL2QAiVpGNHY5n5dA/master.m3u8"
        ],
        "badge_color": "#38bdf8",
    },
    {
        "id": "acc_digital_hd",
        "name": "ACC Digital Network",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": ["https://raycom-accdn-firetv.amagi.tv/playlist.m3u8"],
        "badge_color": "#3b82f6",
    },
    {
        "id": "motorvision_hd",
        "name": "Motorvision TV",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": ["https://mvg-mv.otteravision.com/mvg/mv/mv_1080p.m3u8"],
        "badge_color": "#ef4444",
    },
    {
        "id": "absolute_reality_hd",
        "name": "Absolute Reality by WE TV",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": ["https://amc-absolutereality-1-us.plex.wurl.tv/playlist.m3u8"],
        "badge_color": "#ec4899",
    },
    {
        "id": "ten_bold_hd",
        "name": "10 Bold Australia",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": [
            "https://dce3793146fef017.mediapackage.us-west-2.amazonaws.com/out/v1/55cdf73af7894775ba6de8f57482b66a/CMAF_HLS/index.m3u8"
        ],
        "badge_color": "#06b6d4",
    },
    # --- Cycle 5 Expansion: +6 Verified 24/7 Movie Channels ---
    {
        "id": "sony_movies_us",
        "name": "Sony Movies US",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://a-cdn.klowdtv.com/live1/smc_720p/playlist.m3u8"],
        "badge_color": "#60a5fa",
    },
    {
        "id": "scares_by_shudder",
        "name": "Scares by Shudder",
        "category": "Movies 24/7",
        "quality": "1080p",
        "hls_urls": [
            "https://aka-live1050.delivery.roku.com/bf4fff9b-e81f-4dcb-baaf-71b75e091599/t2-origin/out/v1/live.m3u8"
        ],
        "badge_color": "#dc2626",
    },
    {
        "id": "shout_factory_tv",
        "name": "Shout! Factory TV",
        "category": "Movies 24/7",
        "quality": "1080p",
        "hls_urls": ["https://d1s1wrpgemt9re.cloudfront.net/Shout_TV.m3u8"],
        "badge_color": "#f59e0b",
    },
    {
        "id": "star_trek_movies",
        "name": "Star Trek Movies",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-6400c2a6cb41a40008dbe5bc.m3u8"],
        "badge_color": "#818cf8",
    },
    {
        "id": "rifftrax_movies",
        "name": "RiffTrax",
        "category": "Movies 24/7",
        "quality": "1080p",
        "hls_urls": [
            "https://wurlrifftrax.global.transmit.live/hls/68222b9cbe836edbe6f39e74/playlist.m3u8"
        ],
        "badge_color": "#facc15",
    },
    {
        "id": "runtime_movies",
        "name": "Runtime Movies",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-6086d3f420fc8500075f8dbf.m3u8"],
        "badge_color": "#34d399",
    },
    # --- Cycle 5 Expansion: +6 Major English Satellite / Broadcast Networks ---
    {
        "id": "cbs_golazo",
        "name": "CBS Sports Golazo",
        "category": "Sports",
        "quality": "1080p",
        "hls_urls": [
            "https://dai.google.com/linear/hls/event/7f3Wv6f7QEKfQna22jHqLQ/master.m3u8"
        ],
        "badge_color": "#22c55e",
    },
    {
        "id": "pbs_kids",
        "name": "PBS Kids",
        "category": "Family & Kids",
        "quality": "720p",
        "hls_urls": [
            "https://livestream.pbskids.org/out/v1/14507d931bbe48a69287e4850e53443c/est.m3u8"
        ],
        "badge_color": "#4ade80",
    },
    {
        "id": "pbs_antiques",
        "name": "PBS Antiques Roadshow",
        "category": "Entertainment",
        "quality": "1080p",
        "hls_urls": [
            "https://amg00953-pbsusa-antiroadshow-xumo-x6ud5.amagi.tv/playlist.m3u8"
        ],
        "badge_color": "#fbbf24",
    },
    {
        "id": "mst3k_channel",
        "name": "MST3K 24/7",
        "category": "Entertainment",
        "quality": "1080p",
        "hls_urls": ["https://mst3k-roku.amagi.tv/playlist.m3u8"],
        "badge_color": "#f472b6",
    },
    {
        "id": "comedy_central_pluto",
        "name": "Comedy Central Pluto TV",
        "category": "Entertainment",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-5ca671f215a62078d2ec0abf.m3u8"],
        "badge_color": "#facc15",
    },
    # --- Cycle 5b Expansion: +10 Verified British TV (Comedy & Drama) Channels ---
    {
        "id": "doctor_who_classic",
        "name": "Doctor Who Classic",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": ["https://bbc-classicdrwho-1-us.roku.wurl.tv/playlist.m3u8"],
        "badge_color": "#38bdf8",
    },
    {
        "id": "midsomer_murders",
        "name": "Midsomer Murders",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": ["https://all3media-midsomer-1-us.roku.wurl.tv/playlist.m3u8"],
        "badge_color": "#6366f1",
    },
    {
        "id": "bbc_top_gear",
        "name": "BBC Top Gear",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": [
            "https://amg00793-amg00793c5-vizio-us-2666.playouts.now.amagi.tv/playlist/amg00793-bbcstudios-bbctopgear8minother-vizious/playlist.m3u8"
        ],
        "badge_color": "#f59e0b",
    },
    {
        "id": "british_comedy",
        "name": "British Comedy 24/7",
        "category": "British TV",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-638e11951177840007fdd6b2.m3u8"],
        "badge_color": "#f43f5e",
    },
    {
        "id": "doc_martin",
        "name": "Doc Martin",
        "category": "British TV",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-62e922f6675f71000736db3b.m3u8"],
        "badge_color": "#2dd4bf",
    },
    {
        "id": "uk_sitcoms_gb",
        "name": "British Sitcoms GB",
        "category": "British TV",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-62f53dc6ee9a0400071dc22b.m3u8"],
        "badge_color": "#fb7185",
    },
    {
        "id": "sherlock_uk",
        "name": "Sherlock (British Drama)",
        "category": "British TV",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-5dc2c00abfed110009d97243.m3u8"],
        "badge_color": "#818cf8",
    },
    {
        "id": "bbc_earth_us",
        "name": "BBC Earth",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": [
            "https://amg00793-amg00793c6-vizio-us-2670.playouts.now.amagi.tv/playlist/amg00793-bbcstudios-bbcearthaall-vizious/playlist.m3u8"
        ],
        "badge_color": "#22c55e",
    },
    {
        "id": "bbc_one_uk",
        "name": "BBC One UK",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": [
            "https://r.eu.cdn-redge.media/livehls/oeu/mt/live/bbc_one/live.livx/playlist.m3u8"
        ],
        "badge_color": "#ef4444",
    },
    {
        "id": "channel_4_uk",
        "name": "Channel 4 UK",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": [
            "https://r.eu.cdn-redge.media/livehls/oeu/mt/live/channel_4/live.livx/playlist.m3u8"
        ],
        "badge_color": "#c084fc",
    },
    # --- Cycle 6 Expansion: +6 Verified 1080p HD Channels ---
    {
        "id": "bloomberg_originals_hd",
        "name": "Bloomberg Originals",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": ["https://bloomberg.com/media-manifest/streams/qt.m3u8"],
        "badge_color": "#34d399",
    },
    {
        "id": "documentary_plus_hd",
        "name": "Documentary+",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": [
            "https://ef79b15c8c7c46c7a9de9d33001dbd07.mediatailor.us-west-2.amazonaws.com/v1/master/ba62fe743df0fe93366eba3a257d792884136c7f/LINEAR-859-DOCUMENTARYPLUS-DOCUMENTARYPLUS/mt/documentaryplus/859/hls/master/playlist.m3u8"
        ],
        "badge_color": "#f59e0b",
    },
    {
        "id": "docubay_hd",
        "name": "DocuBay TV",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": [
            "https://cc-mgr91yrk4pehy.akamaized.net/v1/master/3722c60a815c199d9c0ef36c5b73da68a62b09d1/cc-mgr91yrk4pehy/playlist.m3u8"
        ],
        "badge_color": "#fb923c",
    },
    {
        "id": "et_live_hd",
        "name": "Entertainment Tonight",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": ["https://enterbcef94b.airspace-cdn.cbsivideo.com/master.m3u8"],
        "badge_color": "#e879f9",
    },
    {
        "id": "bon_appetit_hd",
        "name": "Bon Appétit",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": ["https://bonappetit-samsung.amagi.tv/playlist.m3u8"],
        "badge_color": "#f43f5e",
    },
    {
        "id": "dronetv_hd",
        "name": "DroneTV Aerials",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": ["https://airvuz-dronetv-1-us.ohlscdn.wurl.tv/playlist.m3u8"],
        "badge_color": "#38bdf8",
    },
    # --- Cycle 6 Expansion: +6 Verified 24/7 Movie Channels ---
    {
        "id": "movies_24h_free",
        "name": "24 Hour Free Movies",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://d1j2u714xk898n.cloudfront.net/scheduler/scheduleMaster/145.m3u8"],
        "badge_color": "#60a5fa",
    },
    {
        "id": "classic_movies_30a",
        "name": "30A Classic Movies",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://30a-tv.com/feeds/pzaz/30atvmovies.m3u8"],
        "badge_color": "#fbbf24",
    },
    {
        "id": "pluto_crime_movies",
        "name": "Pluto TV Crime Movies",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-5f4d8594eb979c0007706de7.m3u8"],
        "badge_color": "#ef4444",
    },
    {
        "id": "pluto_fantasy_horror",
        "name": "Pluto TV Fantasy & Horror",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-685041d936c9361b1921c26c.m3u8"],
        "badge_color": "#9333ea",
    },
    {
        "id": "cinema_70s",
        "name": "70s Cinema",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-5f4d878d3d19b30007d2e782.m3u8"],
        "badge_color": "#f97316",
    },
    {
        "id": "rewind_80s",
        "name": "80s Rewind Movies",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-5ca525b650be2571e3943c63.m3u8"],
        "badge_color": "#ec4899",
    },
    # --- Cycle 6 Expansion: +5 Verified British TV Channels ---
    {
        "id": "bbc_two_uk",
        "name": "BBC Two HD UK",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": [
            "https://n-5-1.eu.cdn-redge.media/livehls/oeu/mt/live/bbc_two/live.livx/playlist.m3u8"
        ],
        "badge_color": "#2dd4bf",
    },
    {
        "id": "bbc_food_uk",
        "name": "BBC Food",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": ["https://d1e9r0b71zfwk7.cloudfront.net/playlist.m3u8"],
        "badge_color": "#fb7185",
    },
    {
        "id": "bbc_home_garden",
        "name": "BBC Home & Garden",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": ["https://d11r33s5i066xh.cloudfront.net/playlist.m3u8"],
        "badge_color": "#4ade80",
    },
    {
        "id": "pluto_crime_gb",
        "name": "British Crime Drama GB",
        "category": "British TV",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-5d767790d0438aceb41d03ae.m3u8"],
        "badge_color": "#f43f5e",
    },
    {
        "id": "pluto_movies_gb",
        "name": "British Movies GB",
        "category": "British TV",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-5ad8d3a31b95267e225e4e09.m3u8"],
        "badge_color": "#818cf8",
    },
    # --- Cycle 6 Expansion: +5 Major Satellite / Broadcast / Sports Networks ---
    {
        "id": "cbc_news_network_hd",
        "name": "CBC News Network HD",
        "category": "Canada",
        "quality": "1080p",
        "hls_urls": [
            "https://aka-live1050.delivery.roku.com/0c24a9ef-e9c3-485c-bf68-3f1ae5ef3e85/t2-origin/out/v1/live.m3u8"
        ],
        "badge_color": "#ef4444",
    },
    {
        "id": "draftkings_network",
        "name": "DraftKings Network",
        "category": "Sports",
        "quality": "1080p",
        "hls_urls": [
            "https://na.linear.zype.com/e0bd0e23-a958-4e43-8164-4f2fef8876a8/fd3614bd-90bf-4530-a277-65ae3a1720c8-zype/live.m3u8"
        ],
        "badge_color": "#22c55e",
    },
    {
        "id": "flohockey_live",
        "name": "FloHockey",
        "category": "Sports",
        "quality": "1080p",
        "hls_urls": [
            "https://amg02278-amg02278c2-flosports-worldwide-9916.playouts.now.amagi.tv/playlist.m3u8"
        ],
        "badge_color": "#0ea5e9",
    },
    {
        "id": "bounce_xl",
        "name": "Bounce XL",
        "category": "Entertainment",
        "quality": "1080p",
        "hls_urls": [
            "https://cdn-uw2-prod.tsv2.amagi.tv/linear/amg01438-ewscrippscompan-bouncexl-tablo/playlist.m3u8"
        ],
        "badge_color": "#f59e0b",
    },
    {
        "id": "grit_xtra",
        "name": "Grit Xtra Westerns",
        "category": "Entertainment",
        "quality": "1080p",
        "hls_urls": [
            "https://cdn-uw2-prod.tsv2.amagi.tv/linear/amg01438-ewscrippscompan-gritxtra-tablo/playlist.m3u8"
        ],
        "badge_color": "#d97706",
    },
    # --- Cycle 7 Expansion: +6 Verified 1080p HD Channels ---
    {
        "id": "fubo_sports_hd",
        "name": "Fubo Sports Network",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": ["https://dnf08l6u6uxnz.cloudfront.net/master.m3u8"],
        "badge_color": "#f97316",
    },
    {
        "id": "fuel_tv_hd",
        "name": "FUEL TV Action Sports",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": [
            "https://amg01074-fueltv-fueltvemeaen-rakuten-b6j62.amagi.tv/hls/amagi_hls_data_rakutenAA-fueltvemeaen/CDN/master.m3u8"
        ],
        "badge_color": "#ef4444",
    },
    {
        "id": "fox_soul_hd",
        "name": "Fox Soul",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": ["https://foxsoul-vizio.amagi.tv/playlist.m3u8"],
        "badge_color": "#a855f7",
    },
    {
        "id": "game_show_central_hd",
        "name": "Game Show Central",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": [
            "https://d56be438.wurl.com/master/f36d25e7e52f1ba8d7e56eb859c636563214f541/Vml6aW9fR2FtZVNob3dDZW50cmFsX0hMUw/playlist.m3u8"
        ],
        "badge_color": "#eab308",
    },
    {
        "id": "fox_sports_news_hd",
        "name": "Fox Sports News",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": [
            "https://skynewsau-live-premium.akamaized.net/hls/live/2105307/foxsportsnews/live_1080p.m3u8"
        ],
        "badge_color": "#3b82f6",
    },
    {
        "id": "gusto_tv_hd",
        "name": "Gusto TV",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": [
            "https://e75fc053c0d2406fb74cdd71d77e1a7f.mediatailor.us-east-1.amazonaws.com/v1/master/f4e8c53a8367a5b58e20ce054ea3ce25a3e904d3/RakutenTV-eu_GustoTV/playlist.m3u8"
        ],
        "badge_color": "#10b981",
    },
    # --- Cycle 7 Expansion: +6 Verified 24/7 Movie Channels ---
    {
        "id": "wu_tang_collection",
        "name": "Wu Tang Collection",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": [
            "https://dbrb49pjoymg4.cloudfront.net/10001/99991745/hls/master.m3u8?ads.xumo_channelId=99991745"
        ],
        "badge_color": "#f59e0b",
    },
    {
        "id": "watch_it_scream",
        "name": "Watch it Scream!",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://stream-us-east-1.getpublica.com/playlist.m3u8?network_id=2246"],
        "badge_color": "#dc2626",
    },
    {
        "id": "whiplash_cinema",
        "name": "Whiplash Cinema",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://cdn.whiplash.cc/whiplash-cinema/index.m3u8"],
        "badge_color": "#6366f1",
    },
    {
        "id": "tvs_classic_movies",
        "name": "TVS Classic Movies",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://rpn.bozztv.com/gusa/gusa-tvsclassicmovies/index.m3u8"],
        "badge_color": "#fbbf24",
    },
    {
        "id": "tvs_drive_in_movie",
        "name": "TVS Drive-In Movie",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://rpn.bozztv.com/gusa/gusa-tvsdriveinmovie/index.m3u8"],
        "badge_color": "#f43f5e",
    },
    {
        "id": "viafree_movies",
        "name": "Viafree Movies",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-62f64ec9eb1045000728cad6.m3u8"],
        "badge_color": "#38bdf8",
    },
    # --- Cycle 7 Expansion: +6 Verified British TV Comedy & Drama Channels ---
    {
        "id": "graham_norton_uk",
        "name": "The Graham Norton Show",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": [
            "https://amg00654-itv-amg00654c35-rakuten-gb-7598.playouts.now.amagi.tv/playlist.m3u8"
        ],
        "badge_color": "#ec4899",
    },
    {
        "id": "antiques_roadshow_uk",
        "name": "Antiques Roadshow UK",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": ["https://bbc-antiquesroadshowuk-1-us.roku.wurl.tv/playlist.m3u8"],
        "badge_color": "#a78bfa",
    },
    {
        "id": "homes_under_hammer_uk",
        "name": "Homes Under the Hammer",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": ["https://all3media-homes-under-the-hammer-1-au.samsung.wurl.tv/playlist.m3u8"],
        "badge_color": "#34d399",
    },
    {
        "id": "hells_kitchen_itv_uk",
        "name": "Hell's Kitchen (ITV UK)",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": [
            "https://amg00654-itv-amg00654c1-samsung-au-1072.playouts.now.amagi.tv/itv-hellskitchen-samsung/playlist.m3u8"
        ],
        "badge_color": "#ef4444",
    },
    {
        "id": "true_crime_uk",
        "name": "True Crime UK",
        "category": "British TV",
        "quality": "720p",
        "hls_urls": [
            "https://b6cca454.wurl.com/master/f36d25e7e52f1ba8d7e56eb859c636563214f541/U2Ftc3VuZy1nYl9UcnVlQ3JpbWVVS2Zyb21DQlNSZWFsaXR5X0hMUw/playlist.m3u8"
        ],
        "badge_color": "#f43f5e",
    },
    {
        "id": "so_real_uk",
        "name": "So... Real UK",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": ["https://all3media-soreal-1-gb.samsung.wurl.tv/playlist.m3u8"],
        "badge_color": "#2dd4bf",
    },
    # --- Cycle 7 Expansion: +6 Major English Satellite / Sports / Sci-Fi Networks ---
    {
        "id": "bein_sports_xtra",
        "name": "beIN SPORTS XTRA",
        "category": "Sports",
        "quality": "1080p",
        "hls_urls": ["https://bein-xtra-bein.amagi.tv/playlist.m3u8"],
        "badge_color": "#8b5cf6",
    },
    {
        "id": "bellator_mma",
        "name": "Bellator MMA",
        "category": "Sports",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-5ebc8688f3697d00072f7cf8.m3u8"],
        "badge_color": "#e11d48",
    },
    {
        "id": "twilight_zone_live",
        "name": "The Twilight Zone",
        "category": "Entertainment",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-6512d6c92ce8e40008bd5c81.m3u8"],
        "badge_color": "#64748b",
    },
    {
        "id": "star_trek_tng",
        "name": "Star Trek: The Next Gen",
        "category": "Entertainment",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-695c32e61ca20bb8ca802eb9.m3u8"],
        "badge_color": "#0ea5e9",
    },
    {
        "id": "star_trek_ds9",
        "name": "Star Trek: Deep Space 9",
        "category": "Entertainment",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-65c69bbfd77d450008c7ffee.m3u8"],
        "badge_color": "#38bdf8",
    },
    {
        "id": "star_trek_voyager",
        "name": "Star Trek: Voyager",
        "category": "Entertainment",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-634dacf51d90320007fcd5fa.m3u8"],
        "badge_color": "#818cf8",
    },
    # --- Cycle 8 Expansion: +6 Verified 1080p HD Channels ---
    {
        "id": "mst3k_hd",
        "name": "Mystery Science Theater 3000",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": ["https://d1c73nj8qxp55a.cloudfront.net/Mystery_Science_Theater_3000.m3u8"],
        "badge_color": "#f59e0b",
    },
    {
        "id": "nbc_comedy_vault_hd",
        "name": "NBC Comedy Vault",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": ["https://xumo-xumoent-vc-105-z0vpm.fast.nbcuni.com/live/master.m3u8"],
        "badge_color": "#facc15",
    },
    {
        "id": "nbc_lx_home_hd",
        "name": "NBC LX Home",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": ["https://plex-xumoent-ch485-e7l5l.fast.nbcuni.com/live/master_5.m3u8"],
        "badge_color": "#38bdf8",
    },
    {
        "id": "mystery_tv_hd",
        "name": "Mystery TV (A&E)",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": ["https://aenetworks-mysterytv-rakuten.amagi.tv/playlist.m3u8"],
        "badge_color": "#a855f7",
    },
    {
        "id": "naturetime_hd",
        "name": "NatureTime Wildlife",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": [
            "https://amg00090-blueantllc-lovenature-au-samsungau-wggcn.amagi.tv/playlist/amg00090-blueantllc-lovenature-au-samsungau/playlist.m3u8"
        ],
        "badge_color": "#22c55e",
    },
    {
        "id": "naruto_247_hd",
        "name": "Naruto Anime 24/7",
        "category": "HD 1080p",
        "quality": "1080p",
        "hls_urls": ["https://d21vn5eki5qsdi.cloudfront.net/playlist.m3u8"],
        "badge_color": "#fb923c",
    },
    # --- Cycle 8 Expansion: +6 Verified 24/7 Movie Channels ---
    {
        "id": "classic_movies_channel",
        "name": "Classic Movies Channel",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-561c5b0dada51f8004c4d855.m3u8"],
        "badge_color": "#fbbf24",
    },
    {
        "id": "action_50_cent",
        "name": "50 Cent Action",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-68487fb3f212bedacf5a53e3.m3u8"],
        "badge_color": "#ef4444",
    },
    {
        "id": "bet_cinema",
        "name": "BET Cinema",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-58af4c093a41ca9d4ecabe96.m3u8"],
        "badge_color": "#ec4899",
    },
    {
        "id": "frightflix_movies",
        "name": "FrightFlix Horror",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://stream-us-east-1.getpublica.com/playlist.m3u8?network_id=2229"],
        "badge_color": "#dc2626",
    },
    {
        "id": "flicks_of_fury",
        "name": "Flicks of Fury",
        "category": "Movies 24/7",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-58e55b14ad8e9c364d55f717.m3u8"],
        "badge_color": "#f97316",
    },
    {
        "id": "cindie_tv",
        "name": "CINDIE Festival Cinema",
        "category": "Movies 24/7",
        "quality": "1080p",
        "hls_urls": ["https://cc-hqw8u5r1nshjc.akamaized.net/scheduler/scheduleMaster/352.m3u8"],
        "badge_color": "#818cf8",
    },
    # --- Cycle 8 Expansion: +6 Verified British TV Comedy, Talk & Drama Channels ---
    {
        "id": "talktv_uk",
        "name": "TalkTV UK",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": [
            "https://488f4ce4.wurl.com/master/f36d25e7e52f1ba8d7e56eb859c636563214f541/TEctZ2JfVGFsa19ITFM/playlist.m3u8"
        ],
        "badge_color": "#06b6d4",
    },
    {
        "id": "talksport_uk",
        "name": "talkSPORT UK",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": [
            "https://af7a8b4e.wurl.com/master/f36d25e7e52f1ba8d7e56eb859c636563214f541/TEctZ2JfdGFsa1NQT1JUX0hMUw/playlist.m3u8"
        ],
        "badge_color": "#facc15",
    },
    {
        "id": "failarmy_uk",
        "name": "FailArmy UK Comedy",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": ["https://failarmy-international-gb.samsung.wurl.tv/playlist.m3u8"],
        "badge_color": "#f43f5e",
    },
    {
        "id": "andromeda_uk",
        "name": "Andromeda Sci-Fi UK",
        "category": "British TV",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-5e8db96bccae160007c71eec.m3u8"],
        "badge_color": "#6366f1",
    },
    {
        "id": "deadly_women_uk",
        "name": "Deadly Women UK",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": ["https://d1mgh147xpmgs8.cloudfront.net/DeadlyWomen_GB.m3u8"],
        "badge_color": "#e11d48",
    },
    {
        "id": "wonder_uk_science",
        "name": "Wonder UK Science",
        "category": "British TV",
        "quality": "1080p",
        "hls_urls": ["https://lds-wonder-rakuten.amagi.tv/playlist.m3u8"],
        "badge_color": "#14b8a6",
    },
    # --- Cycle 8 Expansion: +6 Major English Satellite / Broadcast / Sports / Docs Networks ---
    {
        "id": "abc_news_australia",
        "name": "ABC News Australia",
        "category": "World News",
        "quality": "1080p",
        "hls_urls": [
            "https://abc-news-dmd-streams-1.akamaized.net/out/v1/701126012d044971b3fa89406a440133/index.m3u8"
        ],
        "badge_color": "#0284c7",
    },
    {
        "id": "fifa_plus_live",
        "name": "FIFA+ Global Football",
        "category": "Sports",
        "quality": "1080p",
        "hls_urls": [
            "https://95cedebd.wurl.com/master/f36d25e7e52f1ba8d7e56eb859c636563214f541/Vml6aW9fRklGQVBsdXNFbmdsaXNoX0hMUw/playlist.m3u8"
        ],
        "badge_color": "#10b981",
    },
    {
        "id": "dazn_combat",
        "name": "DAZN Combat",
        "category": "Sports",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-64d626ac9b414d000820e2fc.m3u8"],
        "badge_color": "#eab308",
    },
    {
        "id": "battlestar_galactica",
        "name": "Battlestar Galactica",
        "category": "Entertainment",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-69d7ebff029c431826bd328e.m3u8"],
        "badge_color": "#38bdf8",
    },
    {
        "id": "anthony_bourdain_parts_unknown",
        "name": "Parts Unknown (Bourdain)",
        "category": "Documentary",
        "quality": "720p",
        "hls_urls": ["https://jmp2.uk/plu-69173ce8abd4703b27f71d44.m3u8"],
        "badge_color": "#f97316",
    },
    {
        "id": "autentic_history",
        "name": "Autentic History",
        "category": "Documentary",
        "quality": "1080p",
        "hls_urls": [
            "https://9e754fa707344ccca6d84955c8fcaf36.mediatailor.us-east-1.amazonaws.com/v1/master/44f73ba4d03e9607dcd9bebdcb8494d86964f1d8/RlaxxTV-eu_AutenticHistory/playlist.m3u8"
        ],
        "badge_color": "#d97706",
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
    "delivery.roku.com",
    "amazonaws.com",
    "klowdtv.com",
    "streamhoster.com",
    "bloomberg.com",
    "zype.com",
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
        "thumbnail": str(network.get("logo") or ""),
        "duration": "LIVE",
        "is_live": True,
        "views": "",
        "published": "Live Broadcast",
        "description": f"Verified direct HLS internet stream for {network['name']}.",
    }


def _parse_hls_max_quality(manifest_text: str, fallback: str = "") -> str:
    """Detects the highest video resolution declared in an HLS master playlist."""
    heights: list[int] = []
    for m in re.finditer(r"RESOLUTION=\d+x(\d+)", manifest_text):
        try:
            heights.append(int(m.group(1)))
        except ValueError:
            pass
    if heights:
        top = max(heights)
        if top >= 2160:
            return "4K"
        if top >= 1000:
            return "1080p"
        if top >= 700:
            return "720p"
    return fallback


def _is_hd_quality(quality: str) -> bool:
    return quality in {"4K", "1080p", "720p", "HD"}


class LiveNetworkManager:
    """
    Maintains popular 24/7 network livestreams with real active-link health checks
    and automatic discovery of fresh working streams whenever a link goes down or rotates.
    """

    def __init__(self, cache_path: Path | None = None) -> None:
        ensure_data_dirs()
        self.cache_path = cache_path or (DATA_DIR / "live_networks_cache.json")
        self._cache: dict[str, dict[str, Any]] = self._load_cache()
        self.directory = EnglishIPTVDirectory()

    def _curated_exclusions(self) -> tuple[set[str], set[str]]:
        urls: set[str] = set()
        names: set[str] = set()
        for net in LIVE_NETWORKS:
            names.add(str(net.get("name") or ""))
            for u in net.get("hls_urls") or []:
                urls.add(str(u))
        return urls, names

    async def sync_english_directory(self, *, force: bool = False) -> dict[str, Any]:
        ex_urls, ex_names = self._curated_exclusions()
        return await self.directory.sync(
            force=force,
            exclude_urls=ex_urls,
            exclude_names=ex_names,
        )

    async def verify_english_directory(
        self,
        *,
        category: str | None = None,
        country: str | None = None,
        channel_ids: list[str] | None = None,
        only_unverified: bool = True,
        limit: int = 80,
    ) -> dict[str, Any]:
        if not self.directory.channels:
            await self.sync_english_directory(force=False)
        return await self.directory.verify_batch(
            category=category,
            country=country,
            channel_ids=channel_ids,
            only_unverified=only_unverified,
            limit=limit,
        )

    def _format_directory_entry(self, ch: dict[str, Any]) -> dict[str, Any]:
        cid = ch["id"]
        cached = self._cache.get(cid)
        clean_cat = ch.get("category") or "TV Series & Entertainment"
        urls = ch.get("hls_urls") or []
        best_url = str(ch.get("verified_url") or (urls[0] if urls else ""))
        video = (
            (cached or {}).get("video")
            or (_build_hls_payload(ch, best_url) if best_url else None)
        )
        tier, tier_note = classify_stream_source(video)
        status = str((cached or {}).get("status") or ch.get("status") or "ready")
        quality = str((cached or {}).get("quality") or ch.get("quality") or "")
        return {
            "id": cid,
            "name": ch["name"],
            "category": clean_cat,
            "country": ch.get("country") or "INTL",
            "logo": ch.get("logo") or "",
            "curated": False,
            "geo_blocked": bool(ch.get("geo_blocked")),
            "not_24_7": bool(ch.get("not_24_7")),
            "badge_color": ch.get("badge_color") or "#6366f1",
            "status": status,
            "quality": quality,
            "is_hd": _is_hd_quality(quality),
            "source_tier": tier,
            "source_note": tier_note,
            "checked_at": str((cached or {}).get("checked_at") or ch.get("checked_at") or ""),
            "checked_ts": float((cached or {}).get("checked_ts") or ch.get("checked_ts") or 0.0),
            "video": video,
            "healed": False,
        }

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

    async def check_hls_is_live(
        self, client: httpx.AsyncClient, hls_url: str, fallback_quality: str = ""
    ) -> tuple[bool, str]:
        if not hls_url:
            return False, ""
        try:
            async with client.stream("GET", hls_url, timeout=6.0) as resp:
                if resp.status_code != 200:
                    return False, ""
                buf = bytearray()
                async for chunk in resp.aiter_bytes(chunk_size=4096):
                    buf.extend(chunk)
                    if len(buf) >= 32768:
                        break
            head_text = buf.decode("utf-8", errors="replace")
            if "#EXTM3U" in head_text[:4096]:
                return True, _parse_hls_max_quality(head_text, fallback_quality)
            return False, ""
        except Exception:
            return False, ""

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
    ) -> tuple[dict[str, Any] | None, str]:
        # Stage 0: Direct open-internet HLS (.m3u8) broadcast feeds (if preferred/configured)
        hint_q = str(network.get("quality") or "")
        for hls_url in network.get("hls_urls") or []:
            ok, detected_q = await self.check_hls_is_live(client, hls_url, hint_q)
            if ok:
                return _build_hls_payload(network, hls_url), detected_q or hint_q

        # Stage 1: Official channel `/live` endpoint (fastest & highest authority)
        handle = network.get("handle")
        if handle:
            try:
                resp = await client.get(f"https://www.youtube.com/@{handle}/live")
                if resp.status_code == 200:
                    is_live, vid, title = _extract_watch_meta(resp.text)
                    if is_live and vid:
                        return _build_video_payload(network, vid, title, network["name"]), hint_q or "HD"
            except Exception:
                pass

        # Stage 2: Auto-healing fallback via YouTube's native Live Now search
        fallback_query = str(network.get("fallback_query") or "").strip()
        if not fallback_query:
            return None, ""
        try:
            candidates = await _search_youtube(
                fallback_query, live_only=True, limit=6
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
                return (
                    _build_video_payload(
                        network,
                        vid,
                        verified_title or str(cand.get("title") or network["name"]),
                        str(cand.get("channel") or network["name"]),
                    ),
                    hint_q or "HD",
                )

        return None, ""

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
        clean_cat = normalize_network_category(network)
        if (
            not force_recheck
            and cached
            and cached.get("status") == "live"
            and cached.get("video")
            and (now - float(cached.get("checked_ts") or 0)) < _CACHE_TTL_SECONDS
        ):
            return {**cached, "category": clean_cat, "healed": False}

        # Verify existing cached video ID / HLS URL first so we know if it went down
        prev_video = (cached or {}).get("video") or {}
        prev_hls = prev_video.get("hls_url")
        prev_vid = prev_video.get("video_id")
        hint_q = str(network.get("quality") or (cached or {}).get("quality") or "")
        if prev_hls:
            hls_ok, detected_q = await self.check_hls_is_live(client, str(prev_hls), hint_q)
            if hls_ok:
                tier, tier_note = classify_stream_source(prev_video)
                q_final = detected_q or hint_q
                entry = {
                    "id": nid,
                    "name": network["name"],
                    "category": clean_cat,
                    "badge_color": network["badge_color"],
                    "status": "live",
                    "quality": q_final,
                    "is_hd": _is_hd_quality(q_final),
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
                q_final = hint_q or "HD"
                entry = {
                    "id": nid,
                    "name": network["name"],
                    "category": clean_cat,
                    "badge_color": network["badge_color"],
                    "status": "live",
                    "quality": q_final,
                    "is_hd": _is_hd_quality(q_final),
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
        fresh, detected_q = await self._discover_fresh_stream(client, network)
        if fresh:
            tier, tier_note = classify_stream_source(fresh)
            q_final = detected_q or hint_q
            entry = {
                "id": nid,
                "name": network["name"],
                "category": clean_cat,
                "badge_color": network["badge_color"],
                "status": "live",
                "quality": q_final,
                "is_hd": _is_hd_quality(q_final),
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
            "category": clean_cat,
            "badge_color": network["badge_color"],
            "status": "offline",
            "quality": hint_q,
            "is_hd": _is_hd_quality(hint_q),
            "source_tier": "official",
            "source_note": "",
            "checked_at": _utc_iso(),
            "checked_ts": now,
            "video": None,
        }
        self._cache[nid] = entry
        return {**entry, "healed": False}

    async def _background_refresh_all(self) -> None:
        try:
            sem = asyncio.Semaphore(8)
            async with httpx.AsyncClient(
                headers=_HEADERS, timeout=6.0, follow_redirects=True
            ) as client:
                async def _task(net: dict[str, Any]) -> None:
                    async with sem:
                        try:
                            await self.verify_network(net, client=client, force_recheck=False)
                        except Exception:
                            pass

                await asyncio.gather(*(_task(n) for n in LIVE_NETWORKS))
            self._save_cache()
        except Exception:
            pass
        finally:
            self._bg_refresh_task = None

    async def list_networks(
        self,
        *,
        force_recheck: bool = False,
        include_directory: bool = False,
    ) -> list[dict[str, Any]]:
        now = time.time()
        if not force_recheck:
            # Instant non-blocking return from cache/catalog; refresh stale entries in background
            results: list[dict[str, Any]] = []
            any_stale = False
            for net in LIVE_NETWORKS:
                nid = net["id"]
                cached = self._cache.get(nid)
                if cached:
                    results.append(cached)
                    if (now - float(cached.get("checked_ts") or 0.0)) >= _CACHE_TTL_SECONDS:
                        any_stale = True
                else:
                    any_stale = True
                    clean_cat = normalize_network_category(net)
                    hint_q = str(net.get("quality_hint") or "HD 1080p")
                    results.append(
                        {
                            "id": nid,
                            "name": net["name"],
                            "category": clean_cat,
                            "badge_color": net["badge_color"],
                            "status": "checking",
                            "quality": hint_q,
                            "is_hd": _is_hd_quality(hint_q),
                            "source_tier": "official",
                            "source_note": "",
                            "checked_at": "",
                            "checked_ts": 0.0,
                            "video": None,
                        }
                    )
            if any_stale and getattr(self, "_bg_refresh_task", None) is None:
                self._bg_refresh_task = asyncio.create_task(self._background_refresh_all())
        else:
            sem = asyncio.Semaphore(6)
            async with httpx.AsyncClient(
                headers=_HEADERS, timeout=8.0, follow_redirects=True
            ) as client:

                async def _task(net: dict[str, Any]) -> dict[str, Any]:
                    async with sem:
                        return await self.verify_network(
                            net, client=client, force_recheck=True
                        )

                results = await asyncio.gather(*(_task(n) for n in LIVE_NETWORKS))
            self._save_cache()

        # Normalize all categories into clean TV Guide sections
        cat_rank = {c: idx for idx, c in enumerate(CATEGORY_ORDER)}
        normalized: list[dict[str, Any]] = []
        for item, net in zip(results, LIVE_NETWORKS):
            clean_cat = normalize_network_category(net)
            normalized.append(
                {
                    **item,
                    "category": clean_cat,
                    "country": _infer_country(net, clean_cat),
                    "logo": str(net.get("logo") or ""),
                    "curated": True,
                }
            )
        normalized.sort(key=lambda x: cat_rank.get(x["category"], 99))

        if include_directory:
            if not self.directory.channels:
                try:
                    await self.sync_english_directory(force=False)
                except Exception:
                    pass
            dir_entries = [self._format_directory_entry(ch) for ch in self.directory.channels]
            normalized.extend(dir_entries)

        return normalized

    async def resolve_before_play(self, network_id: str) -> dict[str, Any]:
        """
        Pre-load health check triggered right when the user clicks a network:
        verifies the current link is actively live; if down, automatically finds a
        fresh working stream BEFORE loading the player.
        Works for both the 185 curated core channels and the full English IPTV directory.
        """
        net = next((n for n in LIVE_NETWORKS if n["id"] == network_id), None)
        is_directory = False
        if not net:
            net = self.directory.get_channel(network_id)
            is_directory = net is not None
        if not net:
            raise ValueError(f"Unknown live network '{network_id}'.")

        async with httpx.AsyncClient(
            headers=_HEADERS, timeout=12.0, follow_redirects=True
        ) as client:
            result = await self.verify_network(net, client=client, force_recheck=True)

        clean_cat = normalize_network_category(net)
        result["category"] = clean_cat
        result["country"] = _infer_country(net, clean_cat)
        result["logo"] = str(net.get("logo") or "")
        result["curated"] = not is_directory

        if is_directory:
            verified_url = str((result.get("video") or {}).get("hls_url") or "")
            self.directory.update_channel_verification(
                network_id,
                status=str(result.get("status") or "offline"),
                verified_url=verified_url,
                quality=str(result.get("quality") or ""),
            )

        self._save_cache()
        return result
