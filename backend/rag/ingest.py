from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import numpy as np
from docx import Document as DocxDocument
from pypdf import PdfReader

from backend.db import Database, new_id, utc_now
from backend.llm.lmstudio import LMStudioClient

SUPPORTED_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".rst",
    ".csv",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".log",
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".html",
    ".css",
    ".scss",
    ".sql",
    ".sh",
    ".ps1",
    ".bat",
    ".c",
    ".cpp",
    ".h",
    ".hpp",
    ".cs",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".rb",
    ".php",
    ".xml",
    ".pdf",
    ".docx",
}

IGNORED_DIRS = {
    ".git",
    ".svn",
    ".hg",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".next",
    ".cache",
    "target",
    "bin",
    "obj",
}

MAX_FILE_BYTES = 15 * 1024 * 1024  # 15 MB per file safety cap


def pack_embedding(vec: list[float]) -> bytes:
    return np.asarray(vec, dtype=np.float32).tobytes()


def unpack_embedding(blob: bytes | None) -> np.ndarray | None:
    if not blob:
        return None
    return np.frombuffer(blob, dtype=np.float32)


def extract_text(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    if ext == ".pdf":
        reader = PdfReader(str(file_path))
        pages = []
        for idx, page in enumerate(reader.pages):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages.append(f"[Page {idx + 1}]\n{txt}")
        return "\n\n".join(pages)

    if ext == ".docx":
        doc = DocxDocument(str(file_path))
        parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
        return "\n\n".join(parts)

    return file_path.read_text(encoding="utf-8", errors="replace")


def chunk_text(text: str, chunk_size: int = 1200, overlap: int = 200) -> list[str]:
    cleaned = text.replace("\r\n", "\n").strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    n = len(cleaned)
    while start < n:
        end = min(start + chunk_size, n)
        # Prefer breaking on paragraph or newline boundaries near the end
        if end < n:
            split_at = cleaned.rfind("\n\n", start + chunk_size // 2, end)
            if split_at == -1:
                split_at = cleaned.rfind("\n", start + chunk_size // 2, end)
            if split_at == -1:
                split_at = cleaned.rfind(" ", start + chunk_size // 2, end)
            if split_at > start:
                end = split_at
        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            buf = f.read(65536)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


class KnowledgeIngestor:
    """Incrementally indexes local folders and uploaded files into SQLite + Nomic vectors."""

    def __init__(self, db: Database, lmstudio: LMStudioClient) -> None:
        self.db = db
        self.lmstudio = lmstudio

    def list_sources(self) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM kb_sources ORDER BY last_indexed_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_source(self, source_id: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM kb_sources WHERE id = ?", (source_id,))

    def _collect_files(self, target: Path) -> list[Path]:
        if target.is_file():
            if (
                target.suffix.lower() in SUPPORTED_EXTENSIONS
                and target.stat().st_size <= MAX_FILE_BYTES
            ):
                return [target]
            return []

        found: list[Path] = []
        for root, dirs, files in os.walk(target):
            dirs[:] = [d for d in dirs if d not in IGNORED_DIRS and not d.startswith(".")]
            for name in files:
                p = Path(root) / name
                if p.suffix.lower() not in SUPPORTED_EXTENSIONS:
                    continue
                try:
                    if p.stat().st_size <= MAX_FILE_BYTES:
                        found.append(p)
                except OSError:
                    continue
        return found

    async def index_path(self, raw_path: str) -> dict[str, Any]:
        target = Path(raw_path).expanduser().resolve()
        if not target.exists():
            raise FileNotFoundError(f"Path does not exist: {target}")

        kind = "folder" if target.is_dir() else "file"
        norm_path = str(target)
        now = utc_now()

        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM kb_sources WHERE path = ?", (norm_path,)
            ).fetchone()
            if row:
                source_id = row["id"]
            else:
                source_id = new_id("src")
                conn.execute(
                    "INSERT INTO kb_sources(id, path, kind, file_count, chunk_count, last_indexed_at) "
                    "VALUES (?, ?, ?, 0, 0, ?)",
                    (source_id, norm_path, kind, now),
                )

        files = self._collect_files(target)
        settings = self.db.get_settings()
        embedding_model = str(
            settings.get("embedding_model", "text-embedding-nomic-embed-text-v1.5")
        )

        # Load existing file hashes for incremental skip
        with self.db.connect() as conn:
            existing_rows = conn.execute(
                "SELECT id, path, sha256 FROM kb_files WHERE source_id = ?", (source_id,)
            ).fetchall()
        existing_map = {r["path"]: (r["id"], r["sha256"]) for r in existing_rows}
        current_paths = {str(p) for p in files}

        # Prune deleted files
        removed_paths = set(existing_map.keys()) - current_paths
        if removed_paths:
            with self.db.connect() as conn:
                for rp in removed_paths:
                    conn.execute("DELETE FROM kb_files WHERE path = ?", (rp,))

        indexed_files = 0
        skipped_files = 0
        new_chunks_total = 0
        errors: list[str] = []

        for fpath in files:
            spath = str(fpath)
            try:
                stat = fpath.stat()
                digest = _sha256_file(fpath)
                if spath in existing_map and existing_map[spath][1] == digest:
                    skipped_files += 1
                    continue

                text = extract_text(fpath)
                chunks = chunk_text(text)
                if not chunks:
                    skipped_files += 1
                    continue

                # Compute local embeddings (Nomic expects "search_document: " prefix for best recall)
                prefixed = [f"search_document: {c}" for c in chunks]
                embeddings: list[bytes | None]
                try:
                    vecs = await self.lmstudio.embed(prefixed, embedding_model)
                    embeddings = [pack_embedding(v) for v in vecs]
                except Exception as emb_err:
                    errors.append(f"Embedding fallback (FTS5-only) for {fpath.name}: {emb_err}")
                    embeddings = [None] * len(chunks)

                file_id = existing_map[spath][0] if spath in existing_map else new_id("file")
                with self.db.connect() as conn:
                    conn.execute("DELETE FROM kb_chunks WHERE file_id = ?", (file_id,))
                    conn.execute(
                        """
                        INSERT INTO kb_files(id, source_id, path, sha256, size_bytes, mtime, indexed_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(path) DO UPDATE SET
                            sha256=excluded.sha256,
                            size_bytes=excluded.size_bytes,
                            mtime=excluded.mtime,
                            indexed_at=excluded.indexed_at
                        """,
                        (file_id, source_id, spath, digest, stat.st_size, stat.st_mtime, utc_now()),
                    )
                    for idx, (chunk, emb) in enumerate(zip(chunks, embeddings)):
                        conn.execute(
                            "INSERT INTO kb_chunks(file_id, file_path, chunk_index, content, embedding) "
                            "VALUES (?, ?, ?, ?, ?)",
                            (file_id, spath, idx, chunk, emb),
                        )

                indexed_files += 1
                new_chunks_total += len(chunks)
            except Exception as exc:
                errors.append(f"{fpath.name}: {exc}")

        # Update source summary counts
        with self.db.connect() as conn:
            fc = conn.execute(
                "SELECT COUNT(*) FROM kb_files WHERE source_id = ?", (source_id,)
            ).fetchone()[0]
            cc = conn.execute(
                """
                SELECT COUNT(*) FROM kb_chunks c
                JOIN kb_files f ON f.id = c.file_id
                WHERE f.source_id = ?
                """,
                (source_id,),
            ).fetchone()[0]
            conn.execute(
                "UPDATE kb_sources SET file_count = ?, chunk_count = ?, last_indexed_at = ? WHERE id = ?",
                (fc, cc, utc_now(), source_id),
            )

        return {
            "source_id": source_id,
            "path": norm_path,
            "kind": kind,
            "indexed_files": indexed_files,
            "skipped_files": skipped_files,
            "removed_files": len(removed_paths),
            "new_chunks": new_chunks_total,
            "total_files": fc,
            "total_chunks": cc,
            "errors": errors[:10],
        }
