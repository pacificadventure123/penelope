from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import assert_loopback_url
from backend.db import Database
from backend.llm.lmstudio import LMStudioClient, LocalModelInfo
from backend.llm.router import ModelRouter
from backend.memory.store import MemoryStore
from backend.rag.ingest import KnowledgeIngestor
from backend.rag.retriever import HybridRetriever
from backend.tools import filesystem, web


def _fake_models() -> list[LocalModelInfo]:
    return [
        LocalModelInfo(
            model_key="qwen/qwen3.5-9b",
            display_name="Qwen3.5 9B",
            model_type="llm",
            size_bytes=10_449_384_671,
            params="9B",
            architecture="qwen35",
            quantization="Q8_0",
            vision=True,
            trained_for_tool_use=True,
            max_context_length=262144,
        ),
        LocalModelInfo(
            model_key="openai/gpt-oss-20b",
            display_name="GPT-OSS 20B",
            model_type="llm",
            size_bytes=12_109_664_217,
            params="20B",
            architecture="gpt-oss",
            quantization="MXFP4",
            vision=False,
            trained_for_tool_use=True,
            max_context_length=131072,
        ),
        LocalModelInfo(
            model_key="google/gemma-4-12b",
            display_name="Gemma 4 12B",
            model_type="llm",
            size_bytes=7_556_572_366,
            params="12B",
            architecture="gemma4",
            quantization="Q4_K_M",
            vision=True,
            trained_for_tool_use=True,
            max_context_length=262144,
        ),
    ]


class _NoEmbedLMStudio(LMStudioClient):
    async def embed(self, texts: list[str], embedding_model: str) -> list[list[float]]:
        raise RuntimeError("offline unit test")


def test_loopback_guardrail_blocks_cloud_urls() -> None:
    assert assert_loopback_url("http://127.0.0.1:1235/v1") == "http://127.0.0.1:1235/v1"
    assert assert_loopback_url("http://localhost:1235/v1/") == "http://localhost:1235/v1"
    with pytest.raises(ValueError):
        assert_loopback_url("https://api.openai.com/v1")
    with pytest.raises(ValueError):
        assert_loopback_url("https://generativelanguage.googleapis.com/v1")


def test_router_auto_and_vision_override() -> None:
    router = ModelRouter(_NoEmbedLMStudio())
    models = _fake_models()
    settings = {
        "fast_model": "qwen/qwen3.5-9b",
        "smart_model": "openai/gpt-oss-20b",
        "vision_model": "google/gemma-4-12b",
    }

    async def _run() -> None:
        d_fast = await router.decide(
            prompt="Hello Penelope!",
            has_images=False,
            route_mode="auto",
            deep_think=False,
            settings=settings,
            installed=models,
        )
        assert d_fast.model_key == "qwen/qwen3.5-9b"

        d_smart = await router.decide(
            prompt="Help me debug this concurrency race condition step by step",
            has_images=False,
            route_mode="auto",
            deep_think=False,
            settings=settings,
            installed=models,
        )
        assert d_smart.model_key == "openai/gpt-oss-20b"

        d_vision = await router.decide(
            prompt="What is on my screen?",
            has_images=True,
            route_mode="openai/gpt-oss-20b",  # non-vision manual selection should safely switch
            deep_think=False,
            settings=settings,
            installed=models,
        )
        assert d_vision.model_key == "google/gemma-4-12b"

    asyncio.run(_run())


def test_rag_and_memory_offline_sqlite(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    lms = _NoEmbedLMStudio()
    ingestor = KnowledgeIngestor(db, lms)
    retriever = HybridRetriever(db, lms)
    mem = MemoryStore(db, lms)

    docs_dir = tmp_path / "notes"
    docs_dir.mkdir()
    (docs_dir / "rx7800xt.md").write_text(
        "# GPU Notes\n\nPenelope runs locally on an AMD Radeon RX 7800 XT with 16 GB VRAM.\n",
        encoding="utf-8",
    )

    async def _run() -> None:
        summary = await ingestor.index_path(str(docs_dir))
        assert summary["indexed_files"] == 1
        assert summary["total_chunks"] >= 1

        hits = await retriever.search("Radeon RX 7800 VRAM", top_k=3)
        assert len(hits) == 1
        assert "rx7800xt.md" in hits[0]["file_path"]

        explicit = await mem.maybe_capture_explicit("Remember that I prefer concise Python scripts.")
        assert explicit is not None
        assert "concise Python scripts" in explicit["content"]

        recalled = await mem.recall("Python scripts preference")
        assert any("concise Python scripts" in m["content"] for m in recalled)

    asyncio.run(_run())


def test_filesystem_sandbox_and_diffs(tmp_path: Path) -> None:
    allowed = tmp_path / "workspace"
    allowed.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("do not read", encoding="utf-8")

    settings = {"allowed_folders": [str(allowed)], "unrestricted_filesystem": False}

    with pytest.raises(filesystem.PathAccessError):
        filesystem.read_file_content(str(outside), settings)

    target = allowed / "hello.py"
    diff = filesystem.build_write_diff(str(target), "print('hello penelope')\n", settings)
    assert "+print('hello penelope')" in diff

    msg = filesystem.write_file_content(str(target), "print('hello penelope')\n", settings)
    assert "Successfully wrote" in msg

    edit_diff, err = filesystem.build_edit_diff(
        str(target), "hello penelope", "hi penelope", settings
    )
    assert err is None
    assert "-print('hello penelope')" in edit_diff
    assert "+print('hi penelope')" in edit_diff


def test_web_tools_blocked_when_offline() -> None:
    async def _run() -> None:
        with pytest.raises(web.WebAccessDisabledError):
            await web.web_search("local ai", web_enabled=False)
        with pytest.raises(web.WebAccessDisabledError):
            await web.fetch_url("https://example.com", web_enabled=False)

    asyncio.run(_run())


def test_fastapi_endpoints_and_spa() -> None:
    from backend.main import app

    client = TestClient(app)
    resp = client.get("/api/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["app_name"] == "Penelope"
    assert data["offline_only_llm"] is True
    assert data["web_access_enabled"] is False

    # Verify built desktop UI is served at root
    html = client.get("/")
    assert html.status_code == 200
    assert "Penelope" in html.text
    assert "google" in data


def test_google_auth_manager_and_tool_schemas(tmp_path: Path) -> None:
    from backend.google_workspace.auth import GoogleAuthManager
    from backend.tools.registry import APPROVAL_TOOLS, get_tool_schemas

    auth = GoogleAuthManager(data_dir=tmp_path)
    st = auth.status()
    assert st["configured"] is False
    assert st["signed_in"] is False

    # Save manual OAuth client ID + secret locally and verify authorization URL builds cleanly
    st2 = auth.save_client_id_secret("1234567890-abc.apps.googleusercontent.com", "GOCSPX-testsecret")
    assert st2["configured"] is True
    assert st2["signed_in"] is False
    auth_url = auth.start_oauth("http://127.0.0.1:8790/api/google/callback")
    assert "accounts.google.com/o/oauth2/auth" in auth_url
    assert "gmail.modify" in auth_url
    assert "auth%2Fdrive" in auth_url or "auth/drive" in auth_url
    assert "calendar.events" in auth_url

    # Google tools are hidden when not enabled, and exposed with approval guards when enabled
    off_names = {t["function"]["name"] for t in get_tool_schemas(web_enabled=False, has_allowed_folders=False, unrestricted=False, google_enabled=False)}
    assert "gmail_search" not in off_names
    assert "gdrive_search" not in off_names

    on_names = {t["function"]["name"] for t in get_tool_schemas(web_enabled=False, has_allowed_folders=False, unrestricted=False, google_enabled=True)}
    assert {"gmail_search", "gmail_read", "gmail_send_email", "gdrive_search", "gdrive_read", "gdrive_save_to_penelope_folder", "gdrive_audit_penelope_folder", "gcalendar_list_events", "gcalendar_create_event"}.issubset(on_names)
    assert "gmail_send_email" in APPROVAL_TOOLS
    assert "gmail_create_draft" in APPROVAL_TOOLS
    assert "gdrive_save_to_penelope_folder" in APPROVAL_TOOLS
    assert "gcalendar_create_event" in APPROVAL_TOOLS


def test_video_url_resolution_and_local_library(tmp_path: Path) -> None:
    from backend.videos.service import resolve_video_url

    yt = resolve_video_url("https://youtu.be/iWS9ogMPOI0")
    assert yt is not None
    assert yt["video_uid"] == "youtube:iWS9ogMPOI0"
    assert "youtube.com/embed/iWS9ogMPOI0" in yt["embed_url"]

    vm = resolve_video_url("https://vimeo.com/76979871")
    assert vm is not None
    assert vm["source"] == "vimeo"
    assert "player.vimeo.com/video/76979871" in vm["embed_url"]

    dm = resolve_video_url("https://www.dailymotion.com/video/x8abcde")
    assert dm is not None
    assert dm["source"] == "dailymotion"

    db = Database(tmp_path / "videos.db")
    db.save_video_bookmark(yt)
    assert len(db.list_video_bookmarks()) == 1

    db.record_video_watch(yt)
    assert len(db.list_video_history()) == 1

    pl = db.create_video_playlist("AI & Coding")
    db.add_to_video_playlist(pl["id"], yt)
    pls = db.list_video_playlists()
    assert any(p["name"] == "Watch Later" for p in pls)
    custom = next(p for p in pls if p["id"] == pl["id"])
    assert len(custom["items"]) == 1


def test_vpn_proxy_validation_and_kill_switch() -> None:
    from backend.browser.engine import PrivateBrowserEngine
    from backend.browser.vpn import VPNKillSwitchBlockedError, VPNManager

    vpn = VPNManager()
    # Valid SOCKS5 proxy resolves cleanly
    p, err = vpn.resolve_proxy({"vpn_mode": "proxy", "vpn_proxy_url": "socks5h://127.0.0.1:1080"})
    assert p == "socks5h://127.0.0.1:1080"
    assert err is None

    # Invalid proxy scheme rejected
    p2, err2 = vpn.resolve_proxy({"vpn_mode": "proxy", "vpn_proxy_url": "ftp://bad:21"})
    assert p2 is None and err2 is not None

    # Kill-switch blocks navigation when proxy is missing/unconfigured
    browser = PrivateBrowserEngine(vpn)

    async def _run() -> None:
        with pytest.raises(VPNKillSwitchBlockedError):
            await browser.navigate(
                target="https://example.com",
                settings={"vpn_mode": "proxy", "vpn_proxy_url": "", "vpn_kill_switch": True},
            )

    asyncio.run(_run())
    burn = browser.burn_session()
    assert burn["ok"] is True


def test_release_date_sorting_and_live_meta_parser() -> None:
    from backend.videos.live_networks import _extract_watch_meta
    from backend.videos.service import _apply_release_sort, _extract_release_year

    assert _extract_release_year("Classic Sci-Fi Movie (1998) Full HD", "2 years ago") == 1998
    assert _extract_release_year("Home Alone (1990) Full Movie New 2027", "2 days ago") == 1990
    assert _extract_release_year("New Action Movie 2026 Full Movie", "3 days ago") == 2026

    sample = [
        {"title": "Old Classic (1985)", "release_year": 1985, "published": "4 years ago"},
        {"title": "Brand New 2026 Movie", "release_year": 2026, "published": "2 days ago"},
        {"title": "2019 Thriller", "release_year": 2019, "published": "1 year ago"},
    ]
    newest = _apply_release_sort(sample, "release_newest")
    assert [x["release_year"] for x in newest] == [2026, 2019, 1985]
    oldest = _apply_release_sort(sample, "release_oldest")
    assert [x["release_year"] for x in oldest] == [1985, 2019, 2026]

    fake_html = (
        '<title>ABC News Live - YouTube</title>'
        '<link rel="canonical" href="https://www.youtube.com/watch?v=BbQ48z3rkxw">'
        '{"isLiveNow":true}'
    )
    is_live, vid, title = _extract_watch_meta(fake_html)
    assert is_live is True
    assert vid == "BbQ48z3rkxw"
    assert title == "ABC News Live"

    from backend.videos.live_networks import classify_stream_source

    t_off, _ = classify_stream_source({"source": "hls", "hls_url": "https://amc-rushbyamc-1-us.vizio.wurl.tv/playlist.m3u8"})
    assert t_off == "official"
    t_rel, _ = classify_stream_source({"source": "hls", "hls_url": "https://jmp2.uk/plu-5cb0cae7a461406ffe3f5213.m3u8"})
    assert t_rel == "relay"
    t_q, _ = classify_stream_source({"source": "hls", "hls_url": "https://unknown-random-host.example/live.m3u8"})
    assert t_q == "questionable"

    from backend.videos.live_networks import _parse_hls_max_quality

    assert _parse_hls_max_quality("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=5000000,RESOLUTION=1920x1080\nidx.m3u8") == "1080p"
    assert _parse_hls_max_quality("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2000000,RESOLUTION=1280x720\nidx.m3u8") == "720p"
