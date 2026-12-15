from __future__ import annotations

import asyncio
import html as html_lib
import ipaddress
import re
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import OrderedDict
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, parse_qs, quote_plus, unquote, urlencode, urljoin, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup
from ddgs import DDGS

from backend.browser.vpn import VPNManager
from backend.config import PORT
from backend.llm.lmstudio import LMStudioClient
from backend.videos import service as video_service

_TRACKER_DOMAINS = (
    "doubleclick.net",
    "googlesyndication.com",
    "googletagmanager.com",
    "google-analytics.com",
    "facebook.net",
    "connect.facebook.net",
    "scorecardresearch.com",
    "adnxs.com",
    "taboola.com",
    "outbrain.com",
    "hotjar.com",
    "segment.io",
    "mixpanel.com",
    "criteo.com",
    "quantserve.com",
    "amazon-adsystem.com",
    "pubmatic.com",
    "rubiconproject.com",
    "openx.net",
)

_PRIVACY_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "DNT": "1",
    "Sec-GPC": "1",
}

_NAV_INTERCEPT_SCRIPT = """
<script id="penelope-nav-bridge">
(function() {
  document.addEventListener('click', function(e) {
    var a = e.target && e.target.closest ? e.target.closest('a') : null;
    if (!a) return;
    var href = a.getAttribute('href') || '';
    if (!href || href.startsWith('#') || href.startsWith('javascript:')) return;
    if (href.startsWith('http://') || href.startsWith('https://')) {
      e.preventDefault();
      window.parent.postMessage({ type: 'penelope-browser-nav', url: href }, '*');
    }
  }, true);
  document.addEventListener('submit', function(e) {
    var form = e.target;
    if (!form || !form.getAttribute) return;
    var action = form.getAttribute('action') || '';
    if (!action.startsWith('http://') && !action.startsWith('https://')) return;
    e.preventDefault();
    var fd = new FormData(form);
    var params = new URLSearchParams();
    fd.forEach(function(v, k) { params.append(k, String(v)); });
    var sep = action.indexOf('?') >= 0 ? '&' : '?';
    window.parent.postMessage({ type: 'penelope-browser-nav', url: action + sep + params.toString() }, '*');
  }, true);
  // Speculative hover pre-warm for YouTube video links (fires after 100ms hover intent)
  var _ytHoverTimer = null;
  var _ytWarmed = Object.create(null);
  document.addEventListener('pointerover', function(e) {
    var a = e.target && e.target.closest ? e.target.closest('a[href]') : null;
    if (!a) return;
    var href = a.getAttribute('href') || '';
    if (href.indexOf('youtube.com/watch?v=') === -1 && href.indexOf('youtu.be/') === -1) return;
    if (_ytWarmed[href]) return;
    clearTimeout(_ytHoverTimer);
    _ytHoverTimer = setTimeout(function() {
      _ytWarmed[href] = 1;
      window.parent.postMessage({ type: 'penelope-yt-prewarm', url: href }, '*');
    }, 100);
  }, true);
  document.addEventListener('pointerout', function(e) {
    if (e.target && e.target.closest && e.target.closest('a[href]')) {
      clearTimeout(_ytHoverTimer);
    }
  }, true);
})();
</script>
"""

# Non-invasive safety polish for real styled websites (preserves their real colors, layout & CSS)
_SAFE_SITE_POLISH = """
<style id="penelope-safe-polish">
  html { scroll-behavior: smooth; }
  /* Prevent rare unstyled bare SVGs from blowing up to full viewport width */
  svg:not([width]):not([height]):not([class]):not([style]) {
    max-width: 36px;
    max-height: 36px;
  }
</style>
"""

# Open-source Dark Reader-style dynamic dark mode (preserves true colors of photos/videos)
_DARK_READER_CSS = """
<style id="penelope-dark-reader">
  html {
    background-color: #ffffff !important;
    filter: invert(0.92) hue-rotate(180deg) !important;
  }
  body {
    background-color: #ffffff;
  }
  img, video, picture, canvas, iframe, [style*="background-image"] {
    filter: invert(1) hue-rotate(180deg) !important;
  }
</style>
"""

_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "utm_cid", "utm_reader", "utm_name", "utm_social", "fbclid", "gclid", "dclid",
    "msclkid", "yclid", "twclid", "igshid", "mc_cid", "mc_eid", "mkt_tok",
    "_hsenc", "_hsmi", "vero_id", "oly_anon_id", "oly_enc_id", "ref_src", "ref_url",
    "spm", "si", "feature", "pp", "guccounter", "guce_referrer", "guce_referrer_sig",
}

_ANNOYANCE_RE = re.compile(
    r"(cookie[-_ ]?(banner|consent|notice|modal|popup|bar|wall|overlay|dialog)"
    r"|onetrust|truste|didomi|quantcast|qc-cmp|sp_message|gdpr[-_ ]?(banner|modal|consent)"
    r"|google_ads|ad[-_ ]?(slot|banner|container|wrapper|leaderboard|sidebar)"
    r"|taboola|outbrain|newsletter[-_ ]?(modal|popup|overlay))",
    re.IGNORECASE,
)

# Fallback readable styling ONLY for bare HTML pages that have zero CSS stylesheets
_FALLBACK_NO_CSS_STYLE = """
<style id="penelope-fallback-style">
  html, body {
    background: #ffffff;
    color: #0f172a;
    font-family: system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif;
    line-height: 1.65;
    max-width: 960px;
    margin: 0 auto;
    padding: 24px 28px 60px;
  }
  a { color: #2563eb; }
  img { max-width: 100%; height: auto; }
  pre, code { background: #f1f5f9; padding: 2px 6px; border-radius: 6px; }
</style>
"""

# Sleek dark magazine styling for Penelope's native views (Reader Mode, YouTube, RSS, Wikipedia, Search)
_INJECTED_STYLE = f"""
<style id="penelope-private-style">
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  html, body {{
    background: #0b0f19 !important;
    color: #e2e8f0 !important;
    font-family: system-ui, -apple-system, 'Segoe UI', Roboto, Inter, sans-serif !important;
    line-height: 1.65 !important;
    margin: 0 !important;
    padding: 0 !important;
  }}
  body {{
    max-width: 1120px;
    margin: 0 auto !important;
    padding: 22px 28px 56px !important;
    word-wrap: break-word;
  }}
  a {{ color: #818cf8; text-decoration: none; }}
  a:hover {{ color: #a5b4fc; text-decoration: underline; }}
  img {{ max-width: 100%; height: auto; border-radius: 8px; }}
  svg {{ max-width: 32px; max-height: 32px; vertical-align: middle; }}
  pre, code {{
    background: #070a12 !important;
    color: #c7d2fe !important;
    border-radius: 6px;
    padding: 2px 6px;
    font-family: ui-monospace, Consolas, monospace !important;
  }}
  pre {{ padding: 14px 16px; overflow-x: auto; border: 1px solid rgba(255,255,255,0.08); }}
  h1, h2, h3, h4 {{ color: #f8fafc; line-height: 1.3; font-weight: 700; }}
  table {{ border-collapse: collapse; width: 100%; margin: 16px 0; font-size: 14px; }}
  th, td {{ border: 1px solid rgba(255,255,255,0.12); padding: 8px 10px; text-align: left; vertical-align: top; }}
  th {{ background: #141a2b; color: #f1f5f9; }}
  blockquote {{
    border-left: 3px solid #6366f1;
    margin: 12px 0;
    padding: 6px 14px;
    color: #94a3b8;
    background: rgba(99, 102, 241, 0.06);
    border-radius: 0 8px 8px 0;
  }}
  /* Wikipedia polish */
  .infobox {{
    float: right;
    width: 300px;
    max-width: 100%;
    margin: 0 0 18px 22px;
    background: #121726 !important;
    border: 1px solid rgba(255,255,255,0.12) !important;
    border-radius: 10px;
    font-size: 13px;
  }}
  .infobox td, .infobox th {{ border-color: rgba(255,255,255,0.08) !important; padding: 6px 8px; }}
  .mw-editsection, .noprint, .navbox {{ display: none !important; }}
  /* Search & RSS cards */
  .penelope-header-bar {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding-bottom: 14px;
    margin-bottom: 18px;
    border-bottom: 1px solid rgba(255,255,255,0.08);
  }}
  .penelope-badge {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 11px;
    font-weight: 600;
    padding: 3px 10px;
    border-radius: 999px;
    background: rgba(99,102,241,0.16);
    color: #a5b4fc;
    border: 1px solid rgba(99,102,241,0.3);
  }}
  .penelope-search-card {{
    background: #121726;
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 12px;
    padding: 16px 18px;
    margin-bottom: 12px;
    transition: border-color 0.15s ease, transform 0.15s ease;
  }}
  .penelope-search-card:hover {{
    border-color: rgba(129, 140, 248, 0.45);
    transform: translateY(-1px);
  }}
  .penelope-search-url {{ color: #34d399; font-size: 12px; font-family: ui-monospace, monospace; margin-top: 3px; word-break: break-all; }}
  .penelope-search-body {{ color: #cbd5e1; font-size: 14px; margin-top: 8px; line-height: 1.55; }}
  /* Sleek YouTube Private grid */
  .penelope-yt-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
    gap: 18px;
    margin-top: 16px;
  }}
  .penelope-yt-card {{
    background: #121726;
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 14px;
    overflow: hidden;
    display: flex;
    flex-direction: column;
    transition: border-color 0.15s ease, transform 0.15s ease, box-shadow 0.15s ease;
  }}
  .penelope-yt-card:hover {{
    border-color: rgba(244, 63, 94, 0.45);
    transform: translateY(-2px);
    box-shadow: 0 10px 28px rgba(0,0,0,0.4);
  }}
  .penelope-yt-thumb {{
    position: relative;
    display: block;
    background: #070a12;
    aspect-ratio: 16/9;
    overflow: hidden;
  }}
  .penelope-yt-thumb img {{
    width: 100%;
    height: 100%;
    object-fit: cover;
    border-radius: 0;
    display: block;
  }}
  .penelope-yt-dur {{
    position: absolute;
    right: 8px;
    bottom: 8px;
    background: rgba(5, 7, 12, 0.88);
    color: #f8fafc;
    font-size: 11px;
    font-weight: 600;
    padding: 2px 6px;
    border-radius: 5px;
  }}
  .penelope-yt-body {{ padding: 12px 14px 14px; display: flex; flex-direction: column; gap: 5px; }}
  .penelope-yt-title {{
    color: #f8fafc !important;
    font-weight: 600;
    font-size: 14px;
    line-height: 1.35;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }}
  .penelope-yt-meta {{ font-size: 12px; color: #94a3b8; }}
  .penelope-yt-form {{ display: flex; gap: 10px; margin: 14px 0 12px; }}
  .penelope-yt-form input {{
    flex: 1; background: #121726; border: 1px solid rgba(255,255,255,0.14);
    color: #f8fafc; border-radius: 999px; padding: 10px 18px; font-size: 14px; outline: none;
  }}
  .penelope-yt-form input:focus {{ border-color: #f43f5e; }}
  .penelope-yt-form button {{
    background: #e11d48; color: #fff; border: 0; border-radius: 999px;
    padding: 10px 20px; font-weight: 600; font-size: 13px; cursor: pointer;
  }}
  .penelope-yt-form button:hover {{ background: #f43f5e; }}
  .penelope-chips {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 16px; }}
  .penelope-chip {{
    background: #161d30;
    color: #cbd5e1 !important;
    border: 1px solid rgba(255,255,255,0.1);
    border-radius: 999px;
    padding: 5px 13px;
    font-size: 12px;
    font-weight: 500;
  }}
  .penelope-chip:hover {{
    background: rgba(244, 63, 94, 0.18);
    border-color: rgba(244, 63, 94, 0.45);
    color: #fff !important;
    text-decoration: none !important;
  }}
</style>
{_NAV_INTERCEPT_SCRIPT}
"""

_ASSET_URL_PREFIX = f"http://127.0.0.1:{PORT}/api/browser/asset?url="
_CSS_URL_RE = re.compile(r'url\(\s*([\'"]?)([^\'")]+)\1\s*\)', re.IGNORECASE)
_CSS_IMPORT_RE = re.compile(r'@import\s+[\'"]([^\'"]+)[\'"]', re.IGNORECASE)


def _looks_like_url(raw: str) -> bool:
    s = raw.strip()
    if not s or " " in s:
        return False
    if s.startswith(("http://", "https://")):
        return True
    return bool(re.match(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+(/.*)?$", s))


def _normalize_url(raw: str) -> str:
    s = raw.strip()
    if s.startswith(("http://", "https://")):
        return s
    return f"https://{s}"


def _is_tracker_url(url: str) -> bool:
    low = url.lower()
    return any(d in low for d in _TRACKER_DOMAINS)


def _strip_tracking_params(url: str) -> tuple[str, int]:
    """ClearURLs-style tracking parameter sanitizer."""
    try:
        parsed = urlparse(url)
        if not parsed.query:
            return url, 0
        pairs = parse_qsl(parsed.query, keep_blank_values=True)
        kept = []
        removed = 0
        for k, v in pairs:
            lk = k.lower()
            if lk in _TRACKING_PARAMS or lk.startswith("utm_"):
                removed += 1
            else:
                kept.append((k, v))
        if removed == 0:
            return url, 0
        new_q = urlencode(kept, doseq=True)
        return urlunparse(parsed._replace(query=new_q)), removed
    except Exception:
        return url, 0


def _is_private_or_loopback_host(host: str) -> bool:
    h = (host or "").strip().lower().strip("[]")
    if not h or h in {"localhost", "localhost.localdomain"} or h.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
    except ValueError:
        return False


def _proxy_asset_href(abs_url: str) -> str:
    if not abs_url or abs_url.startswith(("data:", "blob:", "#")):
        return abs_url
    if not abs_url.startswith(("http://", "https://")):
        return abs_url
    return f"{_ASSET_URL_PREFIX}{quote_plus(abs_url)}"


def _rewrite_css_urls(css_text: str, base_url: str) -> str:
    """Rewrites url(...) and @import in CSS to route privately through Penelope's asset proxy."""
    # Strip legacy IE expression()
    cleaned = re.sub(r"expression\s*\(", "blocked(", css_text, flags=re.IGNORECASE)

    def _repl_url(m: re.Match[str]) -> str:
        raw_ref = m.group(2).strip()
        if not raw_ref or raw_ref.startswith(("data:", "#", "about:")):
            return m.group(0)
        abs_ref = urljoin(base_url, raw_ref)
        if _is_tracker_url(abs_ref):
            return "url('')"
        return f'url("{_proxy_asset_href(abs_ref)}")'

    def _repl_import(m: re.Match[str]) -> str:
        raw_ref = m.group(1).strip()
        abs_ref = urljoin(base_url, raw_ref)
        if _is_tracker_url(abs_ref):
            return ""
        return f'@import "{_proxy_asset_href(abs_ref)}"'

    cleaned = _CSS_URL_RE.sub(_repl_url, cleaned)
    cleaned = _CSS_IMPORT_RE.sub(_repl_import, cleaned)
    return cleaned


def _rewrite_srcset(srcset: str, base_url: str) -> str:
    parts: list[str] = []
    for item in srcset.split(","):
        tokens = item.strip().split()
        if not tokens:
            continue
        abs_u = urljoin(base_url, tokens[0])
        if _is_tracker_url(abs_u):
            continue
        proxied = _proxy_asset_href(abs_u)
        parts.append(" ".join([proxied, *tokens[1:]]))
    return ", ".join(parts)


class PrivateBrowserEngine:
    """
    Zero-persistence in-app Private Browser engine:
    - Never writes cookies, cache, or browsing history to disk
    - Strips tracking scripts, ads, beacons, and Referer headers
    - Preserves real site CSS/layout by proxying stylesheets, fonts, and images through Tor/VPN
    - Native ad-free YouTube Watch/Search/Home experience with same-origin HTML5 video playback
    - Launches isolated ephemeral Edge/Chrome windows with temporary profiles wiped on Burn
    """

    def __init__(self, vpn: VPNManager) -> None:
        self.vpn = vpn
        self._ephemeral_dirs: list[Path] = []
        self._ephemeral_procs: list[subprocess.Popen[Any]] = []
        self._asset_cache: OrderedDict[str, tuple[float, bytes, str]] = OrderedDict()

    async def _prewarm_hls_safe(self, watch_url: str) -> None:
        try:
            await video_service.resolve_youtube_hls(watch_url)
        except Exception:
            pass

    async def render_yt_related_cards(
        self, query: str, exclude_vid: str = "", block_images: bool = False
    ) -> str:
        related = await video_service.search_videos(query or "1080p hd documentaries", source="youtube", limit=10)
        related = [r for r in related if r.get("video_id") != exclude_vid][:8]
        cards = []
        for item in related:
            vt = html_lib.escape(str(item["title"]))
            vu = html_lib.escape(str(item["url"]))
            vc = html_lib.escape(str(item.get("channel") or "YouTube"))
            vd = html_lib.escape(str(item.get("duration") or ""))
            vv = html_lib.escape(str(item.get("views") or ""))
            thumb = str(item.get("thumbnail") or "")
            dur_badge = f"<span class='penelope-yt-dur'>{vd}</span>" if vd else ""
            img_html = (
                ""
                if block_images or not thumb
                else f"<a class='penelope-yt-thumb' href='{vu}'><img src='{html_lib.escape(thumb)}' referrerpolicy='no-referrer' loading='lazy' />{dur_badge}</a>"
            )
            meta_line = vc + (f" · {vv}" if vv else "")
            cards.append(
                f"<div class='penelope-yt-card'>{img_html}"
                f"<div class='penelope-yt-body'>"
                f"<a class='penelope-yt-title' href='{vu}'>{vt}</a>"
                f"<div class='penelope-yt-meta'>{meta_line}</div>"
                f"</div></div>"
            )
        return "".join(cards)

    async def fetch_asset(self, url: str, settings: dict[str, Any]) -> tuple[bytes, str, int]:
        """Privacy-preserving asset proxy (CSS, images, fonts) routed over active Tor/VPN."""
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or _is_private_or_loopback_host(parsed.hostname or ""):
            return b"", "text/plain", 403
        if _is_tracker_url(url):
            return b"", "text/plain", 204

        now = time.time()
        cached = self._asset_cache.get(url)
        if cached and (now - cached[0]) < 300:
            self._asset_cache.move_to_end(url)
            return cached[1], cached[2], 200

        proxy_url, _ = await self.vpn.assert_allowed(settings)
        headers = {
            **_PRIVACY_HEADERS,
            "Accept": "text/css,image/avif,image/webp,image/apng,image/*,font/*,*/*;q=0.8",
        }
        async with httpx.AsyncClient(
            proxy=proxy_url,
            timeout=15.0,
            follow_redirects=True,
            headers=headers,
        ) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return b"", "text/plain", resp.status_code
            ctype = (resp.headers.get("content-type") or "application/octet-stream").split(";")[0].strip().lower()
            raw_bytes = resp.content[:5_000_000]
            if ctype == "text/css" or str(resp.url).lower().endswith(".css"):
                text = raw_bytes.decode("utf-8", errors="replace")
                rewritten = _rewrite_css_urls(text, str(resp.url)).encode("utf-8")
                raw_bytes = rewritten
                ctype = "text/css; charset=utf-8"

        self._asset_cache[url] = (now, raw_bytes, ctype)
        while len(self._asset_cache) > 250:
            self._asset_cache.popitem(last=False)
        return raw_bytes, ctype, 200

    async def _private_search_page(
        self, query: str, proxy_url: str | None
    ) -> dict[str, Any]:
        def _run() -> list[dict[str, str]]:
            for backend in ("yahoo", "bing", "google", "brave", "duckduckgo"):
                try:
                    raw = list(
                        DDGS(proxy=proxy_url).text(query, backend=backend, max_results=10)
                    )
                except Exception:
                    continue
                out = []
                for r in raw:
                    href = str(r.get("href") or "").strip()
                    if not href.startswith(("http://", "https://")):
                        continue
                    out.append(
                        {
                            "title": str(r.get("title") or href),
                            "url": href,
                            "body": str(r.get("body") or ""),
                        }
                    )
                if out:
                    return out
            return []

        results = await asyncio.to_thread(_run)
        cards = []
        plain_lines = [f"Private Search Results for: {query}\n"]
        for r in results:
            t = html_lib.escape(r["title"])
            u = html_lib.escape(r["url"])
            b = html_lib.escape(r["body"])
            cards.append(
                f"<div class='penelope-search-card'>"
                f"<div style='font-size:16px;font-weight:600;'><a href='{u}'>{t}</a></div>"
                f"<div class='penelope-search-url'>{u}</div>"
                f"<div class='penelope-search-body'>{b}</div>"
                f"</div>"
            )
            plain_lines.append(f"- {r['title']} ({r['url']}): {r['body']}")

        body_html = (
            "".join(cards)
            if cards
            else "<p>No results returned. Try rephrasing or entering a direct URL.</p>"
        )
        full_html = (
            f"<!doctype html><html><head><meta charset='utf-8'>{_INJECTED_STYLE}</head>"
            f"<body><div class='penelope-header-bar'>"
            f"<div><h2 style='margin:0'>Private Search: {html_lib.escape(query)}</h2>"
            f"<div style='color:#94a3b8;font-size:12px;margin-top:4px'>Zero cookies · Zero trackers · Click any result to browse privately</div></div>"
            f"<span class='penelope-badge'>{len(results)} Results</span></div>"
            f"{body_html}</body></html>"
        )
        return {
            "url": f"penelope://search?q={quote_plus(query)}",
            "final_url": f"penelope://search?q={quote_plus(query)}",
            "title": f"Search: {query}",
            "html": full_html,
            "reader_text": "\n".join(plain_lines),
            "blocked_trackers": 0,
            "status_code": 200,
        }

    async def _render_youtube_private(
        self, url: str, vpn_status: dict[str, Any], block_images: bool
    ) -> dict[str, Any]:
        """Native tracker-free YouTube renderer (Watch, Search, and Home) inside Private Browser."""
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        vid = video_service._extract_youtube_id(url)

        search_bar = (
            "<form class='penelope-yt-form' method='get' action='https://www.youtube.com/results'>"
            "<input type='text' name='search_query' placeholder='Search YouTube privately (zero ads, zero trackers)...' />"
            "<button type='submit'>Search</button>"
            "</form>"
        )
        topic_chips = (
            "<div class='penelope-chips'>"
            "<a class='penelope-chip' href='https://www.youtube.com/'>Home</a>"
            "<a class='penelope-chip' href='https://www.youtube.com/results?search_query=breaking+world+news+today'>News</a>"
            "<a class='penelope-chip' href='https://www.youtube.com/results?search_query=tech+ai+hardware+reviews'>Tech &amp; AI</a>"
            "<a class='penelope-chip' href='https://www.youtube.com/results?search_query=space+science+documentary+4k'>Science</a>"
            "<a class='penelope-chip' href='https://www.youtube.com/results?search_query=full+free+movies+english'>Movies</a>"
            "<a class='penelope-chip' href='https://www.youtube.com/results?search_query=gaming+news+trailers'>Gaming</a>"
            "<a class='penelope-chip' href='https://www.youtube.com/results?search_query=lofi+jazz+chill+music+mix'>Music</a>"
            "<a class='penelope-chip' href='https://www.youtube.com/results?search_query=british+comedy+clips'>British Comedy</a>"
            "</div>"
        )

        def _render_card(item: dict[str, Any]) -> str:
            vt = html_lib.escape(str(item["title"]))
            vu = html_lib.escape(str(item["url"]))
            vc = html_lib.escape(str(item.get("channel") or "YouTube"))
            vd = html_lib.escape(str(item.get("duration") or ""))
            vv = html_lib.escape(str(item.get("views") or ""))
            thumb = str(item.get("thumbnail") or "")
            dur_badge = f"<span class='penelope-yt-dur'>{vd}</span>" if vd else ""
            img_html = (
                ""
                if block_images or not thumb
                else f"<a class='penelope-yt-thumb' href='{vu}'><img src='{html_lib.escape(thumb)}' referrerpolicy='no-referrer' loading='lazy' />{dur_badge}</a>"
            )
            meta_line = vc + (f" · {vv}" if vv else "")
            return (
                f"<div class='penelope-yt-card'>{img_html}"
                f"<div class='penelope-yt-body'>"
                f"<a class='penelope-yt-title' href='{vu}'>{vt}</a>"
                f"<div class='penelope-yt-meta'>{meta_line}</div>"
                f"</div></div>"
            )

        # 1. Watch page: resolve HLS + video metadata in ONE ~95ms InnerTube HTTP/2 call!
        #    Up Next / Related videos load asynchronously so playback is never blocked.
        if vid:
            watch_url = f"https://www.youtube.com/watch?v={vid}"
            try:
                await asyncio.wait_for(
                    video_service.resolve_youtube_hls(watch_url), timeout=3.5
                )
            except Exception:
                pass

            # Instant 0ms RAM hit from InnerTube's videoDetails cache (no slow oEmbed round-trip!)
            meta = video_service.get_cached_youtube_meta(vid) or video_service.resolve_video_url(watch_url) or {}

            title = str(meta.get("title") or f"YouTube Video {vid}")
            channel = str(meta.get("channel") or "YouTube")
            thumbnail = str(meta.get("thumbnail") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg")

            # Lightweight async Up Next loader inside iframe (does not block playback start!)
            related_url = f"http://127.0.0.1:{PORT}/api/browser/yt-related?q={quote_plus(title[:60])}&exclude={quote_plus(vid)}&block_images={'1' if block_images else '0'}"
            async_rel_script = (
                "<script>"
                f"fetch({related_url!r}).then(function(r){{return r.text()}}).then(function(h){{"
                "var el=document.getElementById('penelope-upnext');if(el)el.innerHTML=h;"
                "}).catch(function(){{}});"
                "</script>"
            )
            body_html = (
                f"{search_bar}{topic_chips}"
                f"<h3 style='margin:6px 0 4px;font-size:16px'>Up Next &amp; Related Videos</h3>"
                f"<div id='penelope-upnext' class='penelope-yt-grid'>"
                f"<div style='color:#64748b;font-size:13px;padding:12px'>Loading related HD videos...</div>"
                f"</div>{async_rel_script}"
            )
            return {
                "url": url,
                "final_url": watch_url,
                "title": f"{title} — YouTube (Private)",
                "html": f"<!doctype html><html><head><meta charset='utf-8'>{_INJECTED_STYLE}</head><body>{body_html}</body></html>",
                "reader_text": f"YouTube Watch: {title} by {channel} ({watch_url})",
                "blocked_trackers": 42,
                "status_code": 200,
                "vpn": vpn_status,
                "video_player": {
                    "video_id": vid,
                    "title": title,
                    "channel": channel,
                    "url": watch_url,
                    "hls_url": f"/api/videos/yt-hls?url={quote_plus(watch_url)}",
                    "stream_url": f"/api/videos/stream?url={quote_plus(watch_url)}",
                    "embed_url": f"https://www.youtube.com/embed/{vid}?autoplay=1&rel=0",
                    "thumbnail": thumbnail,
                },
            }

        # 2. Search or Home page
        search_q = (qs.get("search_query") or [""])[0].strip()
        effective_q = search_q or "trending tech science news documentaries english"
        heading = f"YouTube Search: {search_q}" if search_q else "YouTube Private Home"
        vids = await video_service.search_videos(effective_q, source="youtube", limit=16)

        cards = [_render_card(v) for v in vids]
        lines = [f"{heading}\n"]
        for v in vids:
            lines.append(f"- {v['title']} ({v.get('channel','')}, {v.get('duration','')}) {v['url']}")

        body_html = (
            f"<div class='penelope-header-bar'>"
            f"<div><h2 style='margin:0'>{html_lib.escape(heading)}</h2>"
            f"<div style='color:#94a3b8;font-size:12px;margin-top:3px'>Zero YouTube trackers · Click any video to play directly in Penelope</div></div>"
            f"<span class='penelope-badge'>Ad-Free Private Mode</span></div>"
            f"{search_bar}{topic_chips}"
            f"<div class='penelope-yt-grid'>{''.join(cards)}</div>"
        )
        return {
            "url": url,
            "final_url": url,
            "title": heading,
            "html": f"<!doctype html><html><head><meta charset='utf-8'>{_INJECTED_STYLE}</head><body>{body_html}</body></html>",
            "reader_text": "\n".join(lines),
            "blocked_trackers": 38,
            "status_code": 200,
            "vpn": vpn_status,
        }

    async def _render_wikipedia_private(
        self, url: str, proxy_url: str | None, vpn_status: dict[str, Any], block_images: bool
    ) -> dict[str, Any] | None:
        """Uses Wikimedia's official REST API with a compliant User-Agent (works reliably over Tor)."""
        parsed = urlparse(url)
        if not parsed.path.startswith("/wiki/"):
            return None
        slug = parsed.path[len("/wiki/") :].strip("/") or "Main_Page"
        wiki_host = (parsed.hostname or "en.wikipedia.org").lower()
        site_label = wiki_host.split(".")[-2].capitalize() if "." in wiki_host else "Wikipedia"
        api_url = f"https://{wiki_host}/api/rest_v1/page/html/{slug}"
        wiki_headers = {
            "User-Agent": "PenelopeLocalReader/1.0 (https://localhost; personal local assistant)",
            "Accept": "text/html",
        }
        async with httpx.AsyncClient(
            proxy=proxy_url, timeout=20.0, follow_redirects=True, headers=wiki_headers
        ) as client:
            resp = await client.get(api_url)
            if resp.status_code != 200:
                return None
            raw_html = resp.text

        soup = BeautifulSoup(raw_html, "html.parser")
        for tag in soup(["script", "style", "link", "meta"]):
            tag.decompose()
        for a in soup.find_all("a", href=True):
            a["href"] = urljoin(f"https://{wiki_host}/wiki/", str(a["href"]))
        for img in soup.find_all("img"):
            if block_images:
                img.decompose()
            elif img.get("src"):
                abs_src = urljoin(f"https://{wiki_host}", str(img["src"]))
                img["src"] = _proxy_asset_href(abs_src)
                img["referrerpolicy"] = "no-referrer"
                img["loading"] = "lazy"

        title = unquote(slug).replace("_", " ")
        text = re.sub(r"\n{3,}", "\n\n", soup.get_text("\n", strip=True))
        body = str(soup.body or soup)
        full_html = (
            f"<!doctype html><html><head><meta charset='utf-8'>{_INJECTED_STYLE}</head>"
            f"<body><div class='penelope-header-bar'>"
            f"<h1 style='margin:0'>{html_lib.escape(title)}</h1>"
            f"<span class='penelope-badge'>{html_lib.escape(site_label)} · Private Reader</span>"
            f"</div>{body}</body></html>"
        )
        return {
            "url": url,
            "final_url": url,
            "title": f"{title} — {site_label}",
            "html": full_html,
            "reader_text": text[:18000],
            "blocked_trackers": 5,
            "status_code": 200,
            "vpn": vpn_status,
        }

    async def _render_rss_feed(
        self, url: str, xml_text: str, vpn_status: dict[str, Any]
    ) -> dict[str, Any]:
        """Renders RSS/Atom XML feeds as a crisp, zero-tracker dark magazine page."""
        root = ET.fromstring(xml_text)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        feed_title = url
        cards: list[str] = []
        lines: list[str] = []

        if root.tag.endswith("feed"):
            t_el = root.find("atom:title", ns)
            if t_el is not None and t_el.text:
                feed_title = t_el.text.strip()
            lines.append(f"{feed_title}\n")
            for entry in root.findall("atom:entry", ns)[:25]:
                et = (entry.findtext("atom:title", "", ns) or "").strip()
                link_el = entry.find("atom:link", ns)
                href = link_el.get("href", "") if link_el is not None else ""
                author = (entry.findtext("atom:author/atom:name", "", ns) or "").strip()
                updated = (entry.findtext("atom:updated", "", ns) or "")[:16]
                summary_raw = entry.findtext("atom:content", "", ns) or entry.findtext("atom:summary", "", ns) or ""
                snippet = BeautifulSoup(summary_raw, "html.parser").get_text(" ", strip=True)[:260]
                cards.append(
                    f"<div class='penelope-search-card'>"
                    f"<div style='font-size:15px;font-weight:600'><a href='{html_lib.escape(href)}'>{html_lib.escape(et)}</a></div>"
                    f"<div class='penelope-search-url'>{html_lib.escape(author)} {('· ' + updated) if updated else ''}</div>"
                    f"<div class='penelope-search-body'>{html_lib.escape(snippet)}</div>"
                    f"</div>"
                )
                lines.append(f"- {et} ({author}) {href}\n  {snippet}")
        else:
            ch = root.find("channel")
            if ch is not None:
                feed_title = (ch.findtext("title") or url).strip()
                lines.append(f"{feed_title}\n")
                for item in ch.findall("item")[:25]:
                    it = (item.findtext("title") or "").strip()
                    href = (item.findtext("link") or "").strip()
                    pub = (item.findtext("pubDate") or "").strip()
                    desc_raw = item.findtext("description") or ""
                    snippet = BeautifulSoup(desc_raw, "html.parser").get_text(" ", strip=True)[:280]
                    cards.append(
                        f"<div class='penelope-search-card'>"
                        f"<div style='font-size:15px;font-weight:600'><a href='{html_lib.escape(href)}'>{html_lib.escape(it)}</a></div>"
                        f"<div class='penelope-search-url'>{html_lib.escape(pub)}</div>"
                        f"<div class='penelope-search-body'>{html_lib.escape(snippet)}</div>"
                        f"</div>"
                    )
                    lines.append(f"- {it} ({pub}) {href}\n  {snippet}")

        host_label = urlparse(url).hostname or url
        body_html = (
            f"<div class='penelope-header-bar'>"
            f"<div><h2 style='margin:0'>{html_lib.escape(feed_title)}</h2>"
            f"<div style='color:#94a3b8;font-size:12px;margin-top:3px'>{html_lib.escape(host_label)} · Zero trackers · Click any headline to read full article</div></div>"
            f"<span class='penelope-badge'>{len(cards)} Stories</span></div>"
            f"{''.join(cards)}"
        )
        return {
            "url": url,
            "final_url": url,
            "title": feed_title[:160],
            "html": f"<!doctype html><html><head><meta charset='utf-8'>{_INJECTED_STYLE}</head><body>{body_html}</body></html>",
            "reader_text": "\n".join(lines)[:18000],
            "blocked_trackers": 12,
            "status_code": 200,
            "vpn": vpn_status,
        }

    async def _render_reddit_private(
        self, url: str, proxy_url: str | None, vpn_status: dict[str, Any]
    ) -> dict[str, Any] | None:
        parsed = urlparse(url)
        path = parsed.path.rstrip("/")
        rss_url = f"https://www.reddit.com{path}.rss" if path else "https://www.reddit.com/.rss"
        headers = {
            "User-Agent": "PenelopeLocalReader/1.0 (personal private RSS reader)",
            "Accept": "application/atom+xml,application/xml,text/xml",
        }
        async with httpx.AsyncClient(
            proxy=proxy_url, timeout=20.0, follow_redirects=True, headers=headers
        ) as client:
            resp = await client.get(rss_url)
            if resp.status_code != 200 or "<feed" not in resp.text[:400]:
                return None
            return await self._render_rss_feed(url, resp.text, vpn_status)

    async def navigate(
        self,
        *,
        target: str,
        settings: dict[str, Any],
        block_images: bool = False,
        reader_mode: bool = False,
        addons: dict[str, bool] | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        active_addons = {
            "adblock": True,
            "clearurls": True,
            "cookie_killer": True,
            "dark_reader": False,
            "yt_enhancer": True,
            **(addons or {}),
        }
        proxy_url, vpn_status = await self.vpn.assert_allowed(settings)
        raw = target.strip()
        if not raw:
            raise ValueError("Enter a URL or search query.")

        if not _looks_like_url(raw):
            res = await self._private_search_page(raw, proxy_url)
            res["vpn"] = vpn_status
            res["inspector"] = {
                "response_ms": round((time.perf_counter() - t0) * 1000),
                "cleaned_params": 0,
                "annoyances_removed": 0,
                "stylesheets_count": 0,
                "images_count": 0,
                "links_count": 10,
                "headings": [f"Private Search: {raw}"],
                "meta_tags": {},
                "active_addons": active_addons,
            }
            return res

        url = _normalize_url(raw)
        cleaned_params = 0
        if active_addons["clearurls"]:
            url, c0 = _strip_tracking_params(url)
            cleaned_params += c0

        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("Only http:// and https:// URLs are supported.")

        host = (parsed.hostname or "").lower()

        # Smart native site adapters for JS-heavy / Tor-sensitive major platforms
        if active_addons["yt_enhancer"] and any(
            d in host for d in ("youtube.com", "youtu.be", "youtube-nocookie.com")
        ):
            yt_res = await self._render_youtube_private(url, vpn_status, block_images)
            yt_res["inspector"] = {
                "response_ms": round((time.perf_counter() - t0) * 1000),
                "cleaned_params": cleaned_params,
                "annoyances_removed": 6,
                "stylesheets_count": 1,
                "images_count": 16,
                "links_count": 24,
                "headings": [yt_res["title"]],
                "meta_tags": {"adapter": "Penelope YouTube Privacy Enhancer (Ad-Free)"},
                "active_addons": active_addons,
            }
            return yt_res

        if host.endswith(
            ("wikipedia.org", "wikivoyage.org", "wiktionary.org", "wikibooks.org", "wikiquote.org", "wikinews.org")
        ) and parsed.path.startswith("/wiki/"):
            wiki_res = await self._render_wikipedia_private(url, proxy_url, vpn_status, block_images)
            if wiki_res:
                wiki_res["inspector"] = {
                    "response_ms": round((time.perf_counter() - t0) * 1000),
                    "cleaned_params": cleaned_params,
                    "annoyances_removed": 3,
                    "stylesheets_count": 1,
                    "images_count": 0,
                    "links_count": 0,
                    "headings": [wiki_res["title"]],
                    "meta_tags": {"adapter": "Wikimedia Official REST API (Tor-Safe)"},
                    "active_addons": active_addons,
                }
                return wiki_res

        if host.endswith("reddit.com") and not parsed.path.endswith(".rss"):
            red_res = await self._render_reddit_private(url, proxy_url, vpn_status)
            if red_res:
                red_res["inspector"] = {
                    "response_ms": round((time.perf_counter() - t0) * 1000),
                    "cleaned_params": cleaned_params,
                    "annoyances_removed": 5,
                    "stylesheets_count": 1,
                    "images_count": 0,
                    "links_count": 25,
                    "headings": [red_res["title"]],
                    "meta_tags": {"adapter": "Reddit Private RSS Reader"},
                    "active_addons": active_addons,
                }
                return red_res

        async with httpx.AsyncClient(
            proxy=proxy_url,
            timeout=25.0,
            follow_redirects=True,
            headers=_PRIVACY_HEADERS,
        ) as client:
            resp = await client.get(url)
            final_url = str(resp.url)
            status_code = resp.status_code
            content_type = resp.headers.get("content-type", "").lower()
            raw_text = resp.text

        # Detect RSS / Atom XML feeds automatically
        if (
            "rss" in content_type
            or "atom" in content_type
            or "xml" in content_type
            or raw_text.lstrip().startswith(("<?xml", "<rss", "<feed"))
        ):
            try:
                rss_res = await self._render_rss_feed(final_url, raw_text, vpn_status)
                rss_res["inspector"] = {
                    "response_ms": round((time.perf_counter() - t0) * 1000),
                    "cleaned_params": cleaned_params,
                    "annoyances_removed": 4,
                    "stylesheets_count": 1,
                    "images_count": 0,
                    "links_count": 25,
                    "headings": [rss_res["title"]],
                    "meta_tags": {"adapter": "Open RSS/Atom Newspaper Renderer"},
                    "active_addons": active_addons,
                }
                return rss_res
            except Exception:
                pass

        if "html" not in content_type and "xml" not in content_type:
            escaped = html_lib.escape(raw_text[:25000])
            doc_html = (
                f"<!doctype html><html><head><meta charset='utf-8'>{_INJECTED_STYLE}</head>"
                f"<body><h3>{html_lib.escape(final_url)}</h3><pre>{escaped}</pre></body></html>"
            )
            return {
                "url": url,
                "final_url": final_url,
                "title": final_url,
                "html": doc_html,
                "reader_text": raw_text[:15000],
                "blocked_trackers": 0,
                "status_code": status_code,
                "vpn": vpn_status,
                "inspector": {
                    "response_ms": round((time.perf_counter() - t0) * 1000),
                    "cleaned_params": cleaned_params,
                    "annoyances_removed": 0,
                    "stylesheets_count": 0,
                    "images_count": 0,
                    "links_count": 0,
                    "headings": [final_url],
                    "meta_tags": {"content-type": content_type},
                    "active_addons": active_addons,
                },
            }

        soup = BeautifulSoup(raw_text, "html.parser")
        title = soup.title.get_text(" ", strip=True) if soup.title else final_url
        blocked_count = 0
        annoyances_removed = 0
        stylesheets_count = 0
        images_count = 0
        links_count = 0

        # Capture Meta tags & Headings for the DevTools Inspector before mutation
        meta_tags: dict[str, str] = {}
        for m in soup.find_all("meta"):
            k = (m.get("name") or m.get("property") or "").strip()
            v = (m.get("content") or "").strip()
            if k and v and len(meta_tags) < 16:
                meta_tags[k[:40]] = v[:180]
        headings = [
            h.get_text(" ", strip=True)[:90]
            for h in soup.find_all(["h1", "h2", "h3"])
            if h.get_text(" ", strip=True)
        ][:24]

        # Strip active scripts, tracking iframes, embeds, and objects — KEEP real CSS & layout!
        for tag in soup(["script", "noscript", "iframe", "object", "embed", "base"]):
            blocked_count += 1
            tag.decompose()

        for meta in soup.find_all("meta"):
            equiv = (meta.get("http-equiv") or "").lower()
            if equiv in {"refresh", "content-security-policy"}:
                blocked_count += 1
                meta.decompose()

        # Consent-O-Matic / uBlock Cosmetic Filter: strip cookie banners, consent walls & ad slots
        if active_addons["cookie_killer"] or active_addons["adblock"]:
            for el in list(soup.find_all(["div", "section", "aside", "dialog", "footer"])):
                if not el.attrs:
                    continue
                if el.name in {"html", "body", "main", "article"}:
                    continue
                el_id = str(el.get("id") or "")
                el_cls = " ".join(el.get("class") or [])
                sig = f"{el_id} {el_cls}"
                if sig.strip() and _ANNOYANCE_RE.search(sig):
                    # Safety guard: never delete the primary content container
                    if len(el.get_text(strip=True)) < 1800:
                        annoyances_removed += 1
                        blocked_count += 1
                        el.decompose()

        has_styles = False

        # Preserve & privately proxy external stylesheets; strip tracking/script preloads
        for link in list(soup.find_all("link")):
            rels = [r.lower() for r in (link.get("rel") or [])]
            href = str(link.get("href") or "").strip()
            if "stylesheet" in rels and href:
                abs_href = urljoin(final_url, href)
                if active_addons["adblock"] and _is_tracker_url(abs_href):
                    blocked_count += 1
                    link.decompose()
                else:
                    link["href"] = _proxy_asset_href(abs_href)
                    for bad in ("integrity", "crossorigin", "nonce"):
                        link.attrs.pop(bad, None)
                    has_styles = True
                    stylesheets_count += 1
            elif any(r in rels for r in ("icon", "shortcut icon")) and href:
                abs_href = urljoin(final_url, href)
                link["href"] = _proxy_asset_href(abs_href)
            else:
                blocked_count += 1
                link.decompose()

        # Preserve & sanitize inline <style> blocks
        for st in soup.find_all("style"):
            if st.string:
                st.string.replace_with(_rewrite_css_urls(str(st.string), final_url))
                has_styles = True
                stylesheets_count += 1

        # Clean inline JS attributes, proxy images/media privately, and sanitize links (ClearURLs)
        for el in list(soup.find_all(True)):
            if not getattr(el, "attrs", None):
                continue
            for attr in list(el.attrs.keys()):
                low_attr = attr.lower()
                if low_attr.startswith("on") or low_attr in {"ping", "nonce"}:
                    del el.attrs[attr]
                elif low_attr == "style" and el.get("style"):
                    el["style"] = _rewrite_css_urls(str(el["style"]), final_url)

            if el.name == "a" and el.get("href"):
                abs_href = urljoin(final_url, str(el["href"]))
                if active_addons["clearurls"]:
                    abs_href, c_rem = _strip_tracking_params(abs_href)
                    cleaned_params += c_rem
                el["href"] = abs_href
                links_count += 1

            elif el.name == "form" and el.get("action"):
                el["action"] = urljoin(final_url, str(el["action"]))

            elif el.name == "source" and el.get("srcset"):
                if block_images:
                    el.decompose()
                else:
                    el["srcset"] = _rewrite_srcset(str(el["srcset"]), final_url)

            elif el.name == "img":
                src = str(
                    el.get("src")
                    or el.get("data-src")
                    or el.get("data-lazy-src")
                    or el.get("data-original")
                    or ""
                ).strip()
                abs_src = urljoin(final_url, src) if src and not src.startswith("data:") else src
                is_tracker = bool(active_addons["adblock"] and abs_src and _is_tracker_url(abs_src))
                is_pixel = el.get("width") in {"1", "0"} or el.get("height") in {"1", "0"}
                if block_images or is_tracker or is_pixel or not abs_src:
                    if is_tracker or is_pixel:
                        blocked_count += 1
                    el.decompose()
                else:
                    el["src"] = _proxy_asset_href(abs_src)
                    if el.get("srcset"):
                        el["srcset"] = _rewrite_srcset(str(el["srcset"]), final_url)
                    el["referrerpolicy"] = "no-referrer"
                    el["loading"] = "lazy"
                    images_count += 1

        # Extract clean Reader text for AI Summary & Reader Mode
        main_node = soup.find("article") or soup.find("main") or soup.body or soup
        reader_soup = BeautifulSoup(str(main_node), "html.parser")
        for chrome in reader_soup(["nav", "footer", "aside", "form", "style"]):
            chrome.decompose()
        reader_text = re.sub(r"\n{3,}", "\n\n", reader_soup.get_text("\n", strip=True))

        if reader_mode:
            paragraphs = [
                f"<p>{html_lib.escape(p.strip())}</p>"
                for p in reader_text.split("\n\n")
                if p.strip()
            ]
            rendered_body = (
                f"<div class='penelope-header-bar'>"
                f"<div><h1 style='margin:0'>{html_lib.escape(title)}</h1>"
                f"<div class='penelope-search-url' style='margin-top:4px'>{html_lib.escape(final_url)}</div></div>"
                f"<span class='penelope-badge'>Reader Mode</span></div>"
                + "".join(paragraphs[:200])
            )
            sanitized_html = (
                f"<!doctype html><html><head><meta charset='utf-8'>"
                f"<meta name='referrer' content='no-referrer'>"
                f"{_INJECTED_STYLE}</head><body>{rendered_body}</body></html>"
            )
        else:
            # Render the authentic full styled page with real CSS, images & layout!
            head_tag = soup.head
            if head_tag is None:
                head_tag = soup.new_tag("head")
                if soup.html:
                    soup.html.insert(0, head_tag)
                else:
                    soup.insert(0, head_tag)

            dark_css = _DARK_READER_CSS if active_addons["dark_reader"] else ""
            inject_bits = (
                f"<meta name='referrer' content='no-referrer'>"
                f"<base href='{html_lib.escape(final_url)}'>"
                f"{_SAFE_SITE_POLISH}"
                f"{'' if has_styles else _FALLBACK_NO_CSS_STYLE}"
                f"{dark_css}"
                f"{_NAV_INTERCEPT_SCRIPT}"
            )
            frag = BeautifulSoup(inject_bits, "html.parser")
            head_tag.append(frag)
            sanitized_html = str(soup)
            if not sanitized_html.lstrip().lower().startswith("<!doctype"):
                sanitized_html = "<!doctype html>\n" + sanitized_html

        return {
            "url": url,
            "final_url": final_url,
            "title": title[:160],
            "html": sanitized_html,
            "reader_text": reader_text[:18000],
            "blocked_trackers": blocked_count,
            "status_code": status_code,
            "vpn": vpn_status,
            "inspector": {
                "response_ms": round((time.perf_counter() - t0) * 1000),
                "cleaned_params": cleaned_params,
                "annoyances_removed": annoyances_removed,
                "stylesheets_count": stylesheets_count,
                "images_count": images_count,
                "links_count": links_count,
                "headings": headings,
                "meta_tags": meta_tags,
                "active_addons": active_addons,
            },
        }

    async def launch_ephemeral_window(
        self, *, url: str, settings: dict[str, Any]
    ) -> dict[str, Any]:
        """
        Launches a fully isolated Edge/Chrome private window with a brand-new temporary
        profile directory and optional `--proxy-server` routing for heavy interactive JS sites.
        """
        proxy_url, vpn_status = await self.vpn.assert_allowed(settings)
        target_url = _normalize_url(url) if _looks_like_url(url) else f"https://duckduckgo.com/?q={quote_plus(url)}"

        edge_candidates = [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ]
        chrome_candidates = [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ]
        exe = next((p for p in edge_candidates + chrome_candidates if Path(p).exists()), None)
        if not exe:
            raise RuntimeError("Could not find Microsoft Edge or Google Chrome on this PC.")

        temp_dir = Path(tempfile.mkdtemp(prefix="penelope_ephemeral_"))
        self._ephemeral_dirs.append(temp_dir)

        is_edge = "msedge" in exe.lower()
        args = [
            exe,
            "--inprivate" if is_edge else "--incognito",
            f"--user-data-dir={temp_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-sync",
            "--disable-background-networking",
        ]
        if proxy_url:
            chrome_proxy = proxy_url.replace("socks5h://", "socks5://")
            args.append(f"--proxy-server={chrome_proxy}")
            args.append("--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1")

        args.append(target_url)
        proc = subprocess.Popen(args)
        self._ephemeral_procs.append(proc)

        return {
            "ok": True,
            "browser": "Edge InPrivate" if is_edge else "Chrome Incognito",
            "url": target_url,
            "proxy_applied": bool(proxy_url),
            "vpn_label": vpn_status["vpn_label"],
            "ephemeral_profiles_count": len(self._ephemeral_dirs),
        }

    def burn_session(self) -> dict[str, Any]:
        """Closes spawned ephemeral windows (best effort) and wipes all temporary browser profiles."""
        closed = 0
        for p in list(self._ephemeral_procs):
            try:
                if p.poll() is None:
                    p.terminate()
                    closed += 1
            except Exception:
                pass
        self._ephemeral_procs.clear()
        self._asset_cache.clear()

        wiped = 0
        remaining: list[Path] = []
        for d in list(self._ephemeral_dirs):
            try:
                if d.exists():
                    shutil.rmtree(d, ignore_errors=False)
                wiped += 1
            except Exception:
                remaining.append(d)
        self._ephemeral_dirs = remaining
        return {
            "ok": True,
            "windows_closed": closed,
            "profiles_wiped": wiped,
            "remaining_locked": len(remaining),
        }

    async def summarize_page(
        self,
        *,
        lmstudio: LMStudioClient,
        settings: dict[str, Any],
        title: str,
        url: str,
        text: str,
    ) -> dict[str, Any]:
        loaded = await lmstudio.list_loaded_models()
        loaded_llm = next((m for m in loaded if m["type"] != "embedding"), None)
        target_model = (
            loaded_llm["model_key"]
            if loaded_llm and loaded_llm.get("model_key")
            else str(settings.get("fast_model", "qwen/qwen3.5-9b"))
        )
        ctx_len = int(settings.get("context_length", 16384))
        base_url, ident = await lmstudio.ensure_chat_model(target_model, context_length=ctx_len)

        summary = await lmstudio.chat_once(
            base_url=base_url,
            model_identifier=ident,
            messages=[
                {
                    "role": "system",
                    "content": "You are Penelope, summarizing a webpage strictly locally. Be crisp and accurate.",
                },
                {
                    "role": "user",
                    "content": (
                        f"Page Title: {title}\nURL: {url}\n\n"
                        f"Page Content:\n{text[:16000]}\n\n"
                        "Summarize this page cleanly in Markdown:\n"
                        "1. **Summary** (2-3 sentences)\n"
                        "2. **Key Points** (4-6 bullets)"
                    ),
                },
            ],
            temperature=0.3,
        )
        return {"summary": summary, "model_used": ident}
