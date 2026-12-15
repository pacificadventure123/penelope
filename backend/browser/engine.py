from __future__ import annotations

import asyncio
import html as html_lib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from ddgs import DDGS

from backend.browser.vpn import VPNManager
from backend.llm.lmstudio import LMStudioClient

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

_INJECTED_STYLE = """
<style id="penelope-private-style">
  :root { color-scheme: dark; }
  html, body {
    background: #0d1018 !important;
    color: #e2e8f0 !important;
    font-family: system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif !important;
    line-height: 1.65 !important;
    margin: 0 !important;
    padding: 0 !important;
  }
  body {
    max-width: 960px;
    margin: 0 auto !important;
    padding: 24px 28px 60px !important;
    word-wrap: break-word;
  }
  a { color: #818cf8 !important; text-decoration: underline; text-underline-offset: 2px; }
  a:hover { color: #a5b4fc !important; }
  img, video, svg { max-width: 100% !important; height: auto !important; border-radius: 8px; }
  pre, code {
    background: #07090f !important;
    color: #c7d2fe !important;
    border-radius: 6px;
    padding: 2px 6px;
    font-family: ui-monospace, Consolas, monospace !important;
  }
  pre { padding: 12px 14px; overflow-x: auto; border: 1px solid rgba(255,255,255,0.08); }
  h1, h2, h3, h4 { color: #f8fafc !important; line-height: 1.3; }
  table { border-collapse: collapse; width: 100%; margin: 16px 0; }
  th, td { border: 1px solid rgba(255,255,255,0.12); padding: 8px 10px; text-align: left; }
  blockquote {
    border-left: 3px solid #6366f1;
    margin: 12px 0;
    padding: 4px 14px;
    color: #94a3b8;
  }
  .penelope-search-card {
    background: #131826;
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 12px;
    padding: 14px 16px;
    margin-bottom: 12px;
  }
  .penelope-search-url { color: #34d399; font-size: 12px; font-family: monospace; margin-top: 2px; }
  .penelope-search-body { color: #cbd5e1; font-size: 14px; margin-top: 6px; }
</style>
<script>
  document.addEventListener('click', function(e) {
    var a = e.target.closest ? e.target.closest('a') : null;
    if (!a) return;
    var href = a.getAttribute('href') || '';
    if (href.startsWith('http://') || href.startsWith('https://')) {
      e.preventDefault();
      window.parent.postMessage({ type: 'penelope-browser-nav', url: href }, '*');
    }
  }, true);
</script>
"""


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


class PrivateBrowserEngine:
    """
    Zero-persistence in-app Private Browser engine:
    - Never writes cookies, cache, or browsing history to disk
    - Strips tracking scripts, ads, beacons, and Referer headers
    - Routes all requests through VPNManager's active VPN / SOCKS5 / Tor tunnel
    - Launches isolated ephemeral Edge/Chrome windows with temporary profiles wiped on Burn
    """

    def __init__(self, vpn: VPNManager) -> None:
        self.vpn = vpn
        self._ephemeral_dirs: list[Path] = []
        self._ephemeral_procs: list[subprocess.Popen[Any]] = []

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
            f"<body><h2 style='margin-top:0'>Private Search: {html_lib.escape(query)}</h2>"
            f"<p style='color:#94a3b8;font-size:12px;margin-bottom:18px'>"
            f"Zero cookies · Zero trackers · Click any link to open inside Penelope's Private Browser"
            f"</p>{body_html}</body></html>"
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

    async def navigate(
        self,
        *,
        target: str,
        settings: dict[str, Any],
        block_images: bool = False,
        reader_mode: bool = False,
    ) -> dict[str, Any]:
        proxy_url, vpn_status = await self.vpn.assert_allowed(settings)
        raw = target.strip()
        if not raw:
            raise ValueError("Enter a URL or search query.")

        if not _looks_like_url(raw):
            res = await self._private_search_page(raw, proxy_url)
            res["vpn"] = vpn_status
            return res

        url = _normalize_url(raw)
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("Only http:// and https:// URLs are supported.")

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
            }

        soup = BeautifulSoup(raw_text, "html.parser")
        title = soup.title.get_text(" ", strip=True) if soup.title else final_url
        blocked_count = 0

        # Strip scripts, iframes, embeds, styles, and tracking elements
        for tag in soup(["script", "noscript", "iframe", "object", "embed", "style", "link"]):
            blocked_count += 1
            tag.decompose()

        for meta in soup.find_all("meta"):
            if (meta.get("http-equiv") or "").lower() == "refresh":
                blocked_count += 1
                meta.decompose()

        # Clean inline JS attributes & resolve URLs
        for el in soup.find_all(True):
            for attr in list(el.attrs.keys()):
                if attr.lower().startswith("on") or attr.lower() in {"style", "ping"}:
                    del el.attrs[attr]

            if el.name == "a" and el.get("href"):
                abs_href = urljoin(final_url, str(el["href"]))
                el["href"] = abs_href

            if el.name == "img":
                src = str(el.get("src") or el.get("data-src") or "")
                low_src = src.lower()
                is_tracker = any(d in low_src for d in _TRACKER_DOMAINS)
                is_pixel = el.get("width") in {"1", "0"} or el.get("height") in {"1", "0"}
                if block_images or is_tracker or is_pixel or not src:
                    if is_tracker or is_pixel:
                        blocked_count += 1
                    el.decompose()
                else:
                    el["src"] = urljoin(final_url, src)
                    el["referrerpolicy"] = "no-referrer"
                    el["loading"] = "lazy"

        # Extract clean Reader text
        main_node = soup.find("article") or soup.find("main") or soup.body or soup
        # Remove noisy nav/footer chrome for reader mode
        reader_soup = BeautifulSoup(str(main_node), "html.parser")
        for chrome in reader_soup(["nav", "footer", "aside", "form"]):
            chrome.decompose()
        reader_text = re.sub(r"\n{3,}", "\n\n", reader_soup.get_text("\n", strip=True))

        if reader_mode:
            paragraphs = [
                f"<p>{html_lib.escape(p.strip())}</p>"
                for p in reader_text.split("\n\n")
                if p.strip()
            ]
            rendered_body = (
                f"<h1>{html_lib.escape(title)}</h1>"
                f"<div class='penelope-search-url' style='margin-bottom:18px'>{html_lib.escape(final_url)}</div>"
                + "".join(paragraphs[:200])
            )
        else:
            rendered_body = str(main_node)

        sanitized_html = (
            f"<!doctype html><html><head><meta charset='utf-8'>"
            f"<meta name='referrer' content='no-referrer'>"
            f"{_INJECTED_STYLE}</head><body>{rendered_body}</body></html>"
        )

        return {
            "url": url,
            "final_url": final_url,
            "title": title[:160],
            "html": sanitized_html,
            "reader_text": reader_text[:18000],
            "blocked_trackers": blocked_count,
            "status_code": status_code,
            "vpn": vpn_status,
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
            # Chromium expects socks5:// (not socks5h://; Chromium resolves DNS via SOCKS5 by default)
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
            max_tokens=700,
        )
        return {"summary": summary, "model_used": target_model}
