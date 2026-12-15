from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from backend.config import DB_PATH, DEFAULT_SETTINGS, ensure_data_dirs

_DB_LOCK = threading.RLock()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex[:12]
    return f"{prefix}_{raw}" if prefix else raw


class Database:
    """Thread-safe local SQLite store for Penelope (chats, memory, hybrid RAG, audit)."""

    def __init__(self, db_path: Path | None = None) -> None:
        ensure_data_dirs()
        self.db_path = db_path or DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with _DB_LOCK:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    model_override TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    reasoning TEXT,
                    model_used TEXT,
                    attachments_json TEXT,
                    citations_json TEXT,
                    tool_events_json TEXT,
                    tokens_per_sec REAL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_messages_conv_time
                    ON messages(conversation_id, created_at);

                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    content TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'fact',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    source TEXT NOT NULL DEFAULT 'user',
                    embedding BLOB,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS kb_sources (
                    id TEXT PRIMARY KEY,
                    path TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL,
                    file_count INTEGER NOT NULL DEFAULT 0,
                    chunk_count INTEGER NOT NULL DEFAULT 0,
                    last_indexed_at TEXT
                );

                CREATE TABLE IF NOT EXISTS kb_files (
                    id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    path TEXT NOT NULL UNIQUE,
                    sha256 TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    mtime REAL NOT NULL,
                    indexed_at TEXT NOT NULL,
                    FOREIGN KEY (source_id) REFERENCES kb_sources(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS kb_chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_id TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    embedding BLOB,
                    FOREIGN KEY (file_id) REFERENCES kb_files(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_kb_chunks_file ON kb_chunks(file_id);

                CREATE VIRTUAL TABLE IF NOT EXISTS kb_chunks_fts USING fts5(
                    content,
                    file_path,
                    content='kb_chunks',
                    content_rowid='id'
                );

                CREATE TRIGGER IF NOT EXISTS kb_chunks_ai AFTER INSERT ON kb_chunks BEGIN
                    INSERT INTO kb_chunks_fts(rowid, content, file_path)
                    VALUES (new.id, new.content, new.file_path);
                END;

                CREATE TRIGGER IF NOT EXISTS kb_chunks_ad AFTER DELETE ON kb_chunks BEGIN
                    INSERT INTO kb_chunks_fts(kb_chunks_fts, rowid, content, file_path)
                    VALUES('delete', old.id, old.content, old.file_path);
                END;

                CREATE TRIGGER IF NOT EXISTS kb_chunks_au AFTER UPDATE ON kb_chunks BEGIN
                    INSERT INTO kb_chunks_fts(kb_chunks_fts, rowid, content, file_path)
                    VALUES('delete', old.id, old.content, old.file_path);
                    INSERT INTO kb_chunks_fts(rowid, content, file_path)
                    VALUES (new.id, new.content, new.file_path);
                END;

                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT,
                    tool_name TEXT NOT NULL,
                    arguments_json TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    output_preview TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS video_bookmarks (
                    video_uid TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    video_id TEXT NOT NULL,
                    url TEXT NOT NULL,
                    embed_url TEXT,
                    title TEXT NOT NULL,
                    channel TEXT NOT NULL DEFAULT '',
                    thumbnail TEXT NOT NULL DEFAULT '',
                    duration TEXT NOT NULL DEFAULT '',
                    views TEXT NOT NULL DEFAULT '',
                    published TEXT NOT NULL DEFAULT '',
                    saved_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS video_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    video_uid TEXT NOT NULL,
                    source TEXT NOT NULL,
                    video_id TEXT NOT NULL,
                    url TEXT NOT NULL,
                    embed_url TEXT,
                    title TEXT NOT NULL,
                    channel TEXT NOT NULL DEFAULT '',
                    thumbnail TEXT NOT NULL DEFAULT '',
                    duration TEXT NOT NULL DEFAULT '',
                    watched_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_video_history_time ON video_history(watched_at DESC);

                CREATE TABLE IF NOT EXISTS video_playlists (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS video_playlist_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    playlist_id TEXT NOT NULL,
                    video_uid TEXT NOT NULL,
                    source TEXT NOT NULL,
                    video_id TEXT NOT NULL,
                    url TEXT NOT NULL,
                    embed_url TEXT,
                    title TEXT NOT NULL,
                    channel TEXT NOT NULL DEFAULT '',
                    thumbnail TEXT NOT NULL DEFAULT '',
                    duration TEXT NOT NULL DEFAULT '',
                    added_at TEXT NOT NULL,
                    UNIQUE(playlist_id, video_uid),
                    FOREIGN KEY (playlist_id) REFERENCES video_playlists(id) ON DELETE CASCADE
                );
                """
            )
            # Seed default Watch Later playlist
            conn.execute(
                "INSERT OR IGNORE INTO video_playlists(id, name, created_at) VALUES (?, ?, ?)",
                ("pl_watch_later", "Watch Later", utc_now()),
            )
            # Seed missing default settings
            for key, value in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)",
                    (key, json.dumps(value)),
                )

    # ---------- Settings ----------
    def get_settings(self) -> dict[str, Any]:
        result = dict(DEFAULT_SETTINGS)
        with self.connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        for row in rows:
            try:
                result[row["key"]] = json.loads(row["value"])
            except Exception:
                result[row["key"]] = row["value"]
        return result

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self.connect() as conn:
            for key, value in patch.items():
                if key in DEFAULT_SETTINGS:
                    conn.execute(
                        "INSERT INTO settings(key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key, json.dumps(value)),
                    )
        return self.get_settings()

    # ---------- Conversations & Messages ----------
    def list_conversations(self, query: str = "") -> list[dict[str, Any]]:
        with self.connect() as conn:
            if query.strip():
                like = f"%{query.strip()}%"
                rows = conn.execute(
                    """
                    SELECT DISTINCT c.*
                    FROM conversations c
                    LEFT JOIN messages m ON m.conversation_id = c.id
                    WHERE c.title LIKE ? OR m.content LIKE ?
                    ORDER BY c.updated_at DESC
                    LIMIT 100
                    """,
                    (like, like),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM conversations ORDER BY updated_at DESC LIMIT 100"
                ).fetchall()
        return [dict(r) for r in rows]

    def create_conversation(
        self, title: str = "New Chat", model_override: str | None = None
    ) -> dict[str, Any]:
        cid = new_id("chat")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO conversations(id, title, model_override, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (cid, title, model_override, now, now),
            )
        return {
            "id": cid,
            "title": title,
            "model_override": model_override,
            "created_at": now,
            "updated_at": now,
        }

    def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
        return dict(row) if row else None

    def rename_conversation(self, conversation_id: str, title: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (title.strip()[:120] or "New Chat", utc_now(), conversation_id),
            )

    def delete_conversation(self, conversation_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))

    def get_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE conversation_id = ? ORDER BY created_at ASC",
                (conversation_id,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["attachments"] = json.loads(item.pop("attachments_json") or "[]")
            item["citations"] = json.loads(item.pop("citations_json") or "[]")
            item["tool_events"] = json.loads(item.pop("tool_events_json") or "[]")
            out.append(item)
        return out

    # ---------- Video Bookmarks, History & Playlists ----------
    def list_video_bookmarks(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM video_bookmarks ORDER BY saved_at DESC LIMIT 200"
            ).fetchall()
        return [dict(r) for r in rows]

    def save_video_bookmark(self, video: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO video_bookmarks(
                    video_uid, source, video_id, url, embed_url, title, channel,
                    thumbnail, duration, views, published, saved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(video_uid) DO UPDATE SET
                    title=excluded.title,
                    thumbnail=excluded.thumbnail,
                    saved_at=excluded.saved_at
                """,
                (
                    video["video_uid"],
                    video.get("source", "youtube"),
                    video.get("video_id", ""),
                    video["url"],
                    video.get("embed_url", ""),
                    video["title"],
                    video.get("channel", ""),
                    video.get("thumbnail", ""),
                    video.get("duration", ""),
                    video.get("views", ""),
                    video.get("published", ""),
                    now,
                ),
            )
        return {**video, "saved_at": now}

    def delete_video_bookmark(self, video_uid: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM video_bookmarks WHERE video_uid = ?", (video_uid,))

    def list_video_history(self, limit: int = 60) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM video_history ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def record_video_watch(self, video: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            # Deduplicate recent watch of same video so history stays tidy
            conn.execute(
                "DELETE FROM video_history WHERE video_uid = ?", (video["video_uid"],)
            )
            conn.execute(
                """
                INSERT INTO video_history(
                    video_uid, source, video_id, url, embed_url, title,
                    channel, thumbnail, duration, watched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    video["video_uid"],
                    video.get("source", "youtube"),
                    video.get("video_id", ""),
                    video["url"],
                    video.get("embed_url", ""),
                    video["title"],
                    video.get("channel", ""),
                    video.get("thumbnail", ""),
                    video.get("duration", ""),
                    now,
                ),
            )
        return {**video, "watched_at": now}

    def clear_video_history(self) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM video_history")

    def list_video_playlists(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            pls = conn.execute(
                "SELECT * FROM video_playlists ORDER BY created_at ASC"
            ).fetchall()
            out: list[dict[str, Any]] = []
            for p in pls:
                items = conn.execute(
                    "SELECT * FROM video_playlist_items WHERE playlist_id = ? ORDER BY id DESC",
                    (p["id"],),
                ).fetchall()
                d = dict(p)
                d["items"] = [dict(i) for i in items]
                out.append(d)
        return out

    def create_video_playlist(self, name: str) -> dict[str, Any]:
        clean = name.strip()[:80]
        if not clean:
            raise ValueError("Playlist name cannot be empty.")
        pid = new_id("pl")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO video_playlists(id, name, created_at) VALUES (?, ?, ?)",
                (pid, clean, now),
            )
        return {"id": pid, "name": clean, "created_at": now, "items": []}

    def delete_video_playlist(self, playlist_id: str) -> None:
        if playlist_id == "pl_watch_later":
            with self.connect() as conn:
                conn.execute(
                    "DELETE FROM video_playlist_items WHERE playlist_id = ?", (playlist_id,)
                )
            return
        with self.connect() as conn:
            conn.execute("DELETE FROM video_playlists WHERE id = ?", (playlist_id,))

    def add_to_video_playlist(self, playlist_id: str, video: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO video_playlist_items(
                    playlist_id, video_uid, source, video_id, url, embed_url,
                    title, channel, thumbnail, duration, added_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    playlist_id,
                    video["video_uid"],
                    video.get("source", "youtube"),
                    video.get("video_id", ""),
                    video["url"],
                    video.get("embed_url", ""),
                    video["title"],
                    video.get("channel", ""),
                    video.get("thumbnail", ""),
                    video.get("duration", ""),
                    now,
                ),
            )
        return {**video, "playlist_id": playlist_id, "added_at": now}

    def remove_from_video_playlist(self, playlist_id: str, video_uid: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM video_playlist_items WHERE playlist_id = ? AND video_uid = ?",
                (playlist_id, video_uid),
            )

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        *,
        reasoning: str | None = None,
        model_used: str | None = None,
        attachments: list[dict[str, Any]] | None = None,
        citations: list[dict[str, Any]] | None = None,
        tool_events: list[dict[str, Any]] | None = None,
        tokens_per_sec: float | None = None,
    ) -> dict[str, Any]:
        mid = new_id("msg")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO messages(
                    id, conversation_id, role, content, reasoning, model_used,
                    attachments_json, citations_json, tool_events_json, tokens_per_sec, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    conversation_id,
                    role,
                    content,
                    reasoning,
                    model_used,
                    json.dumps(attachments or []),
                    json.dumps(citations or []),
                    json.dumps(tool_events or []),
                    tokens_per_sec,
                    now,
                ),
            )
            conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
        return {
            "id": mid,
            "conversation_id": conversation_id,
            "role": role,
            "content": content,
            "reasoning": reasoning,
            "model_used": model_used,
            "attachments": attachments or [],
            "citations": citations or [],
            "tool_events": tool_events or [],
            "tokens_per_sec": tokens_per_sec,
            "created_at": now,
        }

    # ---------- Audit Log ----------
    def log_tool_event(
        self,
        conversation_id: str | None,
        tool_name: str,
        arguments: dict[str, Any],
        decision: str,
        output_preview: str = "",
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_log(conversation_id, tool_name, arguments_json, decision, output_preview, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    tool_name,
                    json.dumps(arguments, ensure_ascii=False),
                    decision,
                    output_preview[:1000],
                    utc_now(),
                ),
            )

    def list_audit_log(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["arguments"] = json.loads(d.pop("arguments_json") or "{}")
            except Exception:
                d["arguments"] = {}
            out.append(d)
        return out

    # ---------- Video Bookmarks, History & Playlists ----------
    def list_video_bookmarks(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM video_bookmarks ORDER BY saved_at DESC LIMIT 200"
            ).fetchall()
        return [dict(r) for r in rows]

    def save_video_bookmark(self, video: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO video_bookmarks(
                    video_uid, source, video_id, url, embed_url, title, channel,
                    thumbnail, duration, views, published, saved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(video_uid) DO UPDATE SET
                    title=excluded.title,
                    thumbnail=excluded.thumbnail,
                    saved_at=excluded.saved_at
                """,
                (
                    video["video_uid"],
                    video.get("source", "youtube"),
                    video.get("video_id", ""),
                    video["url"],
                    video.get("embed_url", ""),
                    video["title"],
                    video.get("channel", ""),
                    video.get("thumbnail", ""),
                    video.get("duration", ""),
                    video.get("views", ""),
                    video.get("published", ""),
                    now,
                ),
            )
        return {**video, "saved_at": now}

    def delete_video_bookmark(self, video_uid: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM video_bookmarks WHERE video_uid = ?", (video_uid,))

    def list_video_history(self, limit: int = 60) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM video_history ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def record_video_watch(self, video: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            # Deduplicate recent watch of same video so history stays tidy
            conn.execute(
                "DELETE FROM video_history WHERE video_uid = ?", (video["video_uid"],)
            )
            conn.execute(
                """
                INSERT INTO video_history(
                    video_uid, source, video_id, url, embed_url, title,
                    channel, thumbnail, duration, watched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    video["video_uid"],
                    video.get("source", "youtube"),
                    video.get("video_id", ""),
                    video["url"],
                    video.get("embed_url", ""),
                    video["title"],
                    video.get("channel", ""),
                    video.get("thumbnail", ""),
                    video.get("duration", ""),
                    now,
                ),
            )
        return {**video, "watched_at": now}

    def clear_video_history(self) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM video_history")

    def list_video_playlists(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            pls = conn.execute(
                "SELECT * FROM video_playlists ORDER BY created_at ASC"
            ).fetchall()
            out: list[dict[str, Any]] = []
            for p in pls:
                items = conn.execute(
                    "SELECT * FROM video_playlist_items WHERE playlist_id = ? ORDER BY id DESC",
                    (p["id"],),
                ).fetchall()
                d = dict(p)
                d["items"] = [dict(i) for i in items]
                out.append(d)
        return out

    def create_video_playlist(self, name: str) -> dict[str, Any]:
        clean = name.strip()[:80]
        if not clean:
            raise ValueError("Playlist name cannot be empty.")
        pid = new_id("pl")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO video_playlists(id, name, created_at) VALUES (?, ?, ?)",
                (pid, clean, now),
            )
        return {"id": pid, "name": clean, "created_at": now, "items": []}

    def delete_video_playlist(self, playlist_id: str) -> None:
        if playlist_id == "pl_watch_later":
            with self.connect() as conn:
                conn.execute(
                    "DELETE FROM video_playlist_items WHERE playlist_id = ?", (playlist_id,)
                )
            return
        with self.connect() as conn:
            conn.execute("DELETE FROM video_playlists WHERE id = ?", (playlist_id,))

    def add_to_video_playlist(self, playlist_id: str, video: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO video_playlist_items(
                    playlist_id, video_uid, source, video_id, url, embed_url,
                    title, channel, thumbnail, duration, added_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    playlist_id,
                    video["video_uid"],
                    video.get("source", "youtube"),
                    video.get("video_id", ""),
                    video["url"],
                    video.get("embed_url", ""),
                    video["title"],
                    video.get("channel", ""),
                    video.get("thumbnail", ""),
                    video.get("duration", ""),
                    now,
                ),
            )
        return {**video, "playlist_id": playlist_id, "added_at": now}

    def remove_from_video_playlist(self, playlist_id: str, video_uid: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM video_playlist_items WHERE playlist_id = ? AND video_uid = ?",
                (playlist_id, video_uid),
            )
