from __future__ import annotations

import re
from typing import Any

import numpy as np

from backend.db import Database
from backend.llm.lmstudio import LMStudioClient
from backend.rag.ingest import unpack_embedding


def _sanitize_fts_query(query: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_]{2,}", query)
    if not tokens:
        return ""
    # OR query for broad recall, ranked by BM25
    return " OR ".join(f'"{t}"' for t in tokens[:12])


class HybridRetriever:
    """
    Hybrid local search: combines SQLite FTS5 BM25 keyword search + Nomic vector cosine similarity
    via Reciprocal Rank Fusion (RRF).
    """

    def __init__(self, db: Database, lmstudio: LMStudioClient) -> None:
        self.db = db
        self.lmstudio = lmstudio

    async def search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        if not query.strip():
            return []

        with self.db.connect() as conn:
            total_chunks = conn.execute("SELECT COUNT(*) FROM kb_chunks").fetchone()[0]
        if total_chunks == 0:
            return []

        rrf_scores: dict[int, float] = {}
        chunk_meta: dict[int, dict[str, Any]] = {}
        k_const = 60.0

        # 1. Keyword FTS5 BM25 search
        fts_q = _sanitize_fts_query(query)
        if fts_q:
            try:
                with self.db.connect() as conn:
                    rows = conn.execute(
                        """
                        SELECT c.id, c.file_path, c.chunk_index, c.content, bm25(kb_chunks_fts) AS rank_score
                        FROM kb_chunks_fts f
                        JOIN kb_chunks c ON c.id = f.rowid
                        WHERE kb_chunks_fts MATCH ?
                        ORDER BY rank_score
                        LIMIT ?
                        """,
                        (fts_q, max(top_k * 4, 20)),
                    ).fetchall()
                for rank, r in enumerate(rows, start=1):
                    cid = int(r["id"])
                    rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (k_const + rank)
                    chunk_meta[cid] = {
                        "id": cid,
                        "file_path": r["file_path"],
                        "chunk_index": r["chunk_index"],
                        "content": r["content"],
                    }
            except Exception:
                pass

        # 2. Vector semantic search using local Nomic embeddings
        settings = self.db.get_settings()
        embedding_model = str(
            settings.get("embedding_model", "text-embedding-nomic-embed-text-v1.5")
        )
        try:
            q_vecs = await self.lmstudio.embed([f"search_query: {query}"], embedding_model)
            if q_vecs:
                q_vec = np.asarray(q_vecs[0], dtype=np.float32)
                q_norm = float(np.linalg.norm(q_vec)) + 1e-12

                with self.db.connect() as conn:
                    rows = conn.execute(
                        "SELECT id, file_path, chunk_index, content, embedding FROM kb_chunks WHERE embedding IS NOT NULL"
                    ).fetchall()

                scored: list[tuple[float, dict[str, Any]]] = []
                for r in rows:
                    vec = unpack_embedding(r["embedding"])
                    if vec is None or vec.shape != q_vec.shape:
                        continue
                    sim = float(np.dot(vec, q_vec) / ((np.linalg.norm(vec) + 1e-12) * q_norm))
                    scored.append(
                        (
                            sim,
                            {
                                "id": int(r["id"]),
                                "file_path": r["file_path"],
                                "chunk_index": r["chunk_index"],
                                "content": r["content"],
                            },
                        )
                    )
                scored.sort(key=lambda x: x[0], reverse=True)
                for rank, (sim, meta) in enumerate(scored[: max(top_k * 4, 20)], start=1):
                    if sim < 0.25:
                        continue
                    cid = meta["id"]
                    rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.2 / (k_const + rank)
                    chunk_meta[cid] = meta
        except Exception:
            # Gracefully degrade to FTS5-only if embedding server isn't running yet
            pass

        if not rrf_scores:
            return []

        ranked_ids = sorted(rrf_scores.keys(), key=lambda cid: rrf_scores[cid], reverse=True)
        results: list[dict[str, Any]] = []
        for cid in ranked_ids[:top_k]:
            item = dict(chunk_meta[cid])
            item["score"] = round(rrf_scores[cid], 4)
            results.append(item)
        return results
