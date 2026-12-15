from __future__ import annotations

import asyncio
import re
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup
from ddgs import DDGS

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class WebAccessDisabledError(PermissionError):
    """Raised when a web tool is invoked while Offline Mode is active."""


def _format_results(query: str, items: list[tuple[str, str, str]]) -> str:
    if not items:
        return f"No web results returned for '{query}'."
    blocks = []
    for title, url, snippet in items:
        blocks.append(f"- **{title}**\n  URL: {url}\n  {snippet}")
    return f"Web search results for '{query}':\n\n" + "\n\n".join(blocks)


async def _search_ddgs(query: str, max_results: int) -> list[tuple[str, str, str]]:
    def _run() -> list[tuple[str, str, str]]:
        backends = ("yahoo", "bing", "google", "brave", "duckduckgo", "wikipedia")
        for backend in backends:
            try:
                raw = list(DDGS().text(query, backend=backend, max_results=max_results))
            except Exception:
                continue
            items: list[tuple[str, str, str]] = []
            for r in raw:
                url = str(r.get("href") or r.get("url") or "").strip()
                if not url.startswith(("http://", "https://")):
                    continue
                title = str(r.get("title") or url).strip()
                snippet = str(r.get("body") or r.get("snippet") or "").strip()
                items.append((title, url, snippet))
            if items:
                return items[:max_results]
        return []

    return await asyncio.to_thread(_run)


async def _search_brave_api(
    query: str, api_key: str, max_results: int
) -> list[tuple[str, str, str]]:
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": query, "count": max_results},
            headers={
                "Accept": "application/json",
                "X-Subscription-Token": api_key.strip(),
            },
        )
        resp.raise_for_status()
        data = resp.json()
    results = (data.get("web") or {}).get("results") or []
    return [
        (
            str(r.get("title") or r.get("url") or ""),
            str(r.get("url") or ""),
            str(r.get("description") or ""),
        )
        for r in results[:max_results]
        if r.get("url")
    ]


async def _search_tavily_api(
    query: str, api_key: str, max_results: int
) -> list[tuple[str, str, str]]:
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            "https://api.tavily.com/search",
            json={
                "api_key": api_key.strip(),
                "query": query,
                "max_results": max_results,
            },
        )
        resp.raise_for_status()
        data = resp.json()
    results = data.get("results") or []
    return [
        (
            str(r.get("title") or r.get("url") or ""),
            str(r.get("url") or ""),
            str(r.get("content") or "")[:400],
        )
        for r in results[:max_results]
        if r.get("url")
    ]


async def _search_searxng(
    query: str, base_url: str, max_results: int
) -> list[tuple[str, str, str]]:
    endpoint = base_url.rstrip("/") + "/search"
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get(
            endpoint,
            params={"q": query, "format": "json"},
            headers={"Accept": "application/json"},
        )
        resp.raise_for_status()
        data = resp.json()
    results = data.get("results") or []
    return [
        (
            str(r.get("title") or r.get("url") or ""),
            str(r.get("url") or ""),
            str(r.get("content") or "")[:400],
        )
        for r in results[:max_results]
        if r.get("url")
    ]


async def web_search(
    query: str,
    *,
    web_enabled: bool,
    settings: dict[str, Any] | None = None,
    max_results: int = 6,
) -> str:
    if not web_enabled:
        raise WebAccessDisabledError(
            "Web access is currently OFF. Click 'Offline' in the top bar to switch to 'Web: ON'."
        )

    cfg = settings or {}
    provider = str(cfg.get("web_search_provider") or "auto")

    if provider == "brave_api" and cfg.get("brave_api_key"):
        items = await _search_brave_api(query, str(cfg["brave_api_key"]), max_results)
    elif provider == "tavily_api" and cfg.get("tavily_api_key"):
        items = await _search_tavily_api(query, str(cfg["tavily_api_key"]), max_results)
    elif provider == "searxng" and cfg.get("searxng_url"):
        items = await _search_searxng(query, str(cfg["searxng_url"]), max_results)
    else:
        items = await _search_ddgs(query, max_results)

    return _format_results(query, items)


async def fetch_url(url: str, *, web_enabled: bool, max_chars: int = 8000) -> str:
    if not web_enabled:
        raise WebAccessDisabledError(
            "Web access is currently OFF. Click 'Offline' in the top bar to switch to 'Web: ON'."
        )

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return f"Error: Unsupported URL scheme '{parsed.scheme}'. Only http/https allowed."

    async with httpx.AsyncClient(
        timeout=20.0,
        follow_redirects=True,
        headers={"User-Agent": _USER_AGENT},
    ) as client:
        resp = await client.get(url)
        resp.raise_for_status()

    content_type = resp.headers.get("content-type", "").lower()
    if "html" not in content_type and "xml" not in content_type:
        return f"URL: {url}\n\n{resp.text[:max_chars]}"

    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "header"]):
        tag.decompose()

    title = soup.title.get_text(" ", strip=True) if soup.title else url
    raw_text = soup.get_text("\n", strip=True)
    cleaned = re.sub(r"\n{3,}", "\n\n", raw_text)
    return f"Title: {title}\nURL: {url}\n\n{cleaned[:max_chars]}"
