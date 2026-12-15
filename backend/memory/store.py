from __future__ import annotations

import json
import re
from typing import Any

import numpy as np

from backend.db import Database, new_id, utc_now
from backend.llm.lmstudio import LMStudioClient
from backend.rag.ingest import pack_embedding, unpack_embedding

_EXPLICIT_REMEMBER = re.compile(
    r"^\s*(?:please\s+)?(?:remember(?:\s+that)?|don'?t\s+forget(?:\s+that)?|save\s+to\s+memory[:\s]+)\s+(.+)",
    re.IGNORECASE,
)


class MemoryStore:
    """Stores, recalls, pins, and updates personal memories strictly in local SQLite."""

    def __init__(self, db: Database, lmstudio: LMStudioClient) -> None:
        self.db = db
        self.lmstudio = lmstudio

    def list_memories(self) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, content, category, pinned, source, created_at, updated_at "
                "FROM memories ORDER BY pinned DESC, updated_at DESC"
            ).fetchall()
        return [
            {
                "id": r["id"],
                "content": r["content"],
                "category": r["category"],
                "pinned": bool(r["pinned"]),
                "source": r["source"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    async def _embed_text(self, text: str) -> bytes | None:
        settings = self.db.get_settings()
        model = str(settings.get("embedding_model", "text-embedding-nomic-embed-text-v1.5"))
        try:
            vecs = await self.lmstudio.embed([f"search_document: {text}"], model)
            return pack_embedding(vecs[0]) if vecs else None
        except Exception:
            return None

    async def add_memory(
        self,
        content: str,
        category: str = "fact",
        pinned: bool = False,
        source: str = "user",
    ) -> dict[str, Any]:
        cleaned = content.strip()
        if not cleaned:
            raise ValueError("Memory content cannot be empty.")

        # Deduplicate exact/near-exact case-insensitive match
        with self.db.connect() as conn:
            existing = conn.execute(
                "SELECT id, content, category, pinned, source, created_at, updated_at "
                "FROM memories WHERE lower(content) = lower(?)",
                (cleaned,),
            ).fetchone()
            if existing:
                return {
                    "id": existing["id"],
                    "content": existing["content"],
                    "category": existing["category"],
                    "pinned": bool(existing["pinned"]),
                    "source": existing["source"],
                    "created_at": existing["created_at"],
                    "updated_at": existing["updated_at"],
                }

        mid = new_id("mem")
        now = utc_now()
        emb = await self._embed_text(cleaned)
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO memories(id, content, category, pinned, source, embedding, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, cleaned, category, 1 if pinned else 0, source, emb, now, now),
            )
        return {
            "id": mid,
            "content": cleaned,
            "category": category,
            "pinned": pinned,
            "source": source,
            "created_at": now,
            "updated_at": now,
        }

    async def update_memory(
        self,
        memory_id: str,
        *,
        content: str | None = None,
        category: str | None = None,
        pinned: bool | None = None,
    ) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
            if not row:
                return None
            new_content = content.strip() if content is not None else row["content"]
            new_category = category if category is not None else row["category"]
            new_pinned = (1 if pinned else 0) if pinned is not None else row["pinned"]
            new_emb = row["embedding"]
        if content is not None and new_content != row["content"]:
            new_emb = await self._embed_text(new_content)
        now = utc_now()
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE memories SET content=?, category=?, pinned=?, embedding=?, updated_at=? WHERE id=?",
                (new_content, new_category, new_pinned, new_emb, now, memory_id),
            )
        return {
            "id": memory_id,
            "content": new_content,
            "category": new_category,
            "pinned": bool(new_pinned),
            "source": row["source"],
            "created_at": row["created_at"],
            "updated_at": now,
        }

    def delete_memory(self, memory_id: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))

    async def recall(self, query: str, limit: int = 6) -> list[dict[str, Any]]:
        """Always returns pinned memories plus top semantically relevant memories."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, content, category, pinned, embedding FROM memories"
            ).fetchall()
        if not rows:
            return []

        pinned_items: list[dict[str, Any]] = []
        candidates: list[Any] = []
        for r in rows:
            if r["pinned"]:
                pinned_items.append(
                    {
                        "id": r["id"],
                        "content": r["content"],
                        "category": r["category"],
                        "pinned": True,
                    }
                )
            else:
                candidates.append(r)

        if not candidates or not query.strip():
            return pinned_items[:limit]

        remaining = max(0, limit - len(pinned_items))
        if remaining == 0:
            return pinned_items

        recalled: list[tuple[float, dict[str, Any]]] = []
        settings = self.db.get_settings()
        model = str(settings.get("embedding_model", "text-embedding-nomic-embed-text-v1.5"))
        try:
            q_vecs = await self.lmstudio.embed([f"search_query: {query}"], model)
            q_vec = np.asarray(q_vecs[0], dtype=np.float32)
            q_norm = float(np.linalg.norm(q_vec)) + 1e-12
            for r in candidates:
                vec = unpack_embedding(r["embedding"])
                if vec is None or vec.shape != q_vec.shape:
                    continue
                sim = float(np.dot(vec, q_vec) / ((np.linalg.norm(vec) + 1e-12) * q_norm))
                if sim >= 0.35:
                    recalled.append(
                        (
                            sim,
                            {
                                "id": r["id"],
                                "content": r["content"],
                                "category": r["category"],
                                "pinned": False,
                            },
                        )
                    )
            recalled.sort(key=lambda x: x[0], reverse=True)
        except Exception:
            # Keyword fallback when embedding model isn't loaded
            q_words = {w.lower() for w in re.findall(r"[A-Za-z0-9_]{3,}", query)}
            for r in candidates:
                m_words = {w.lower() for w in re.findall(r"[A-Za-z0-9_]{3,}", r["content"])}
                overlap = len(q_words & m_words)
                if overlap > 0:
                    recalled.append(
                        (
                            float(overlap),
                            {
                                "id": r["id"],
                                "content": r["content"],
                                "category": r["category"],
                                "pinned": False,
                            },
                        )
                    )
            recalled.sort(key=lambda x: x[0], reverse=True)

        return pinned_items + [item for _, item in recalled[:remaining]]

    async def maybe_capture_explicit(self, user_message: str) -> dict[str, Any] | None:
        m = _EXPLICIT_REMEMBER.match(user_message.strip())
        if not m:
            return None
        fact = m.group(1).strip().rstrip(".")
        if len(fact) < 4:
            return None
        return await self.add_memory(fact, category="preference", pinned=False, source="explicit")

    async def maybe_extract_from_turn(
        self,
        *,
        user_message: str,
        base_url: str,
        model_identifier: str,
    ) -> list[dict[str, Any]]:
        """
        Lightweight local extraction using the ALREADY-LOADED model (zero extra VRAM swap).
        Only saves durable user preferences/facts/projects, ignoring ephemeral questions.
        """
        if len(user_message.strip()) < 18:
            return []
        prompt = (
            "Extract at most 2 durable personal facts, preferences, or ongoing project details "
            "the user stated about themselves. Ignore one-off questions or general chat. "
            'Return ONLY a JSON array like [{"content":"...","category":"preference|fact|project"}] '
            "or [] if none.\n\n"
            f"User message: {user_message[:1200]}"
        )
        try:
            raw = await self.lmstudio.chat_once(
                base_url=base_url,
                model_identifier=model_identifier,
                messages=[
                    {"role": "system", "content": "Output valid JSON array only. No prose."},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.1,
                max_tokens=200,
            )
            start = raw.find("[")
            end = raw.rfind("]")
            if start == -1 or end == -1:
                return []
            items = json.loads(raw[start : end + 1])
            saved: list[dict[str, Any]] = []
            for item in items[:2]:
                if isinstance(item, dict) and item.get("content"):
                    cat = str(item.get("category") or "fact")
                    if cat not in {"preference", "fact", "project", "note"}:
                        cat = "fact"
                    mem = await self.add_memory(
                        str(item["content"])[:280],
                        category=cat,
                        pinned=False,
                        source="auto",
                    )
                    saved.append(mem)
            return saved
        except Exception:
            return []
