from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse

APP_NAME = "Penelope"
APP_VERSION = "1.0.0"

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("PENELOPE_DATA_DIR", str(ROOT_DIR / "data")))
DB_PATH = DATA_DIR / "penelope.db"
UPLOADS_DIR = DATA_DIR / "uploads"
SCREENSHOTS_DIR = DATA_DIR / "screenshots"
FRONTEND_DIST_DIR = ROOT_DIR / "frontend" / "dist"

# Server bind address — strictly loopback
HOST = "127.0.0.1"
PORT = int(os.environ.get("PENELOPE_PORT", "8790"))

# Allowed loopback hosts for ALL LLM/embedding inference
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def ensure_data_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)


def assert_loopback_url(url: str) -> str:
    """Hard guardrail: reject any non-loopback LLM or embedding endpoint."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or host not in _LOOPBACK_HOSTS:
        raise ValueError(
            f"Blocked non-local model endpoint '{url}'. "
            "Penelope only permits localhost/127.0.0.1 inference."
        )
    return url.rstrip("/")


DEFAULT_SETTINGS: dict[str, object] = {
    "assistant_name": APP_NAME,
    "fast_model": "qwen/qwen3.5-9b",
    "smart_model": "openai/gpt-oss-20b",
    "vision_model": "google/gemma-4-12b",
    "embedding_model": "text-embedding-nomic-embed-text-v1.5",
    "default_route_mode": "auto",  # auto | fast | smart | vision | <explicit modelKey>
    "context_length": 16384,
    "temperature": 0.6,
    "allowed_folders": [],  # User-approved folders for file/shell tools
    "unrestricted_filesystem": False,
    "auto_approve_readonly": True,
    "auto_extract_memory": True,
    "rag_top_k": 5,
    "web_search_provider": "auto",  # auto | brave_api | tavily_api | searxng
    "brave_api_key": "",
    "tavily_api_key": "",
    "searxng_url": "",
    "google_tools_enabled": True,
    "penelope_drive_folder_id": "17LFWneMFuEkBrD4ym6o7TbEUrMg5eEgr",
    "penelope_drive_folder_name": "Penelope",
    "restrict_drive_to_penelope_folder": True,
    "vpn_mode": "system",  # system | tailscale | proxy | tor
    "vpn_proxy_url": "",
    "vpn_kill_switch": False,
    "system_prompt": (
        "You are Penelope, a helpful, sharp, privacy-first local AI assistant running "
        "100% locally on the user's Windows PC via LM Studio. Be clear, direct, and accurate. "
        "When you use local files, knowledge-base chunks, or tools, ground your answer in "
        "what you actually observed and cite file paths cleanly."
    ),
}
