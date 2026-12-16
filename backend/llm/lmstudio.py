from __future__ import annotations

import asyncio
import glob
import json
import os
import shutil
import subprocess
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Iterator

import httpx

from backend.config import assert_loopback_url


@dataclass
class LocalModelInfo:
    model_key: str
    display_name: str
    model_type: str  # "llm" | "embedding"
    size_bytes: int
    params: str
    architecture: str
    quantization: str
    vision: bool
    trained_for_tool_use: bool
    max_context_length: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_key": self.model_key,
            "display_name": self.display_name,
            "type": self.model_type,
            "size_bytes": self.size_bytes,
            "size_gb": round(self.size_bytes / (1024**3), 2),
            "params": self.params,
            "architecture": self.architecture,
            "quantization": self.quantization,
            "vision": self.vision,
            "trained_for_tool_use": self.trained_for_tool_use,
            "max_context_length": self.max_context_length,
        }


class LMStudioError(RuntimeError):
    """Raised when LM Studio CLI or local API cannot satisfy a request."""


class LMStudioClient:
    """
    Controls LM Studio strictly over localhost (127.0.0.1) + local `lms` CLI.
    Ensures safe single-LLM + tiny-embedding VRAM management for 16 GB GPUs.
    """

    def __init__(self) -> None:
        self._swap_lock = asyncio.Lock()
        self._lms_bin = shutil.which("lms") or "lms"
        self._cached_port: int = 1235
        self._activities: dict[str, dict[str, Any]] = {}
        self._last_finished: dict[str, Any] | None = None
        # Zero-mlock direct llama-server for large >=10 GB models (415 MB RAM vs 11.3 GB mlock!)
        self._direct_proc: subprocess.Popen[Any] | None = None
        self._direct_model_key: str = ""
        self._direct_port: int = 1239

    @staticmethod
    def _find_llama_server_exe() -> str | None:
        home = Path.home()
        patterns = [
            str(home / ".lmstudio" / "extensions" / "backends" / "llama.cpp-win-x86_64-vulkan-avx2-*" / "llama-server.exe"),
            str(home / ".lmstudio" / "extensions" / "backends" / "llama.cpp-win-x86_64-amd-rocm-avx2-*" / "llama-server.exe"),
        ]
        for pat in patterns:
            matches = sorted(glob.glob(pat), reverse=True)
            for m in matches:
                if os.path.isfile(m):
                    return m
        return None

    @staticmethod
    def _find_model_gguf_path(model_key: str, raw_items: list[dict[str, Any]]) -> str | None:
        home = Path.home() / ".lmstudio" / "models"
        for item in raw_items:
            if (item.get("modelKey") or "") == model_key or (item.get("indexedModelIdentifier") or "") == model_key:
                rel = str(item.get("path") or "").strip()
                if rel:
                    p = home / rel
                    if p.is_file():
                        return str(p)
        return None

    def _stop_direct_server(self) -> None:
        if self._direct_proc is not None:
            try:
                if self._direct_proc.poll() is None:
                    self._direct_proc.terminate()
                    try:
                        self._direct_proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self._direct_proc.kill()
            except Exception:
                pass
            self._direct_proc = None
            self._direct_model_key = ""

    def begin_activity(
        self,
        label: str,
        model_key: str = "",
        *,
        kind: str = "inference",
    ) -> str:
        token = f"act_{uuid.uuid4().hex[:8]}"
        self._activities[token] = {
            "id": token,
            "kind": kind,
            "label": label,
            "model_key": model_key,
            "started_at": time.time(),
            "started_mono": time.monotonic(),
        }
        return token

    def end_activity(self, token: str | None) -> None:
        if not token:
            return
        item = self._activities.pop(token, None)
        if item:
            elapsed_ms = round((time.monotonic() - float(item["started_mono"])) * 1000)
            self._last_finished = {
                "label": item["label"],
                "model_key": item["model_key"],
                "kind": item["kind"],
                "elapsed_ms": elapsed_ms,
                "finished_at": time.time(),
            }

    @contextmanager
    def track_activity(
        self,
        label: str,
        model_key: str = "",
        *,
        kind: str = "inference",
    ) -> Iterator[None]:
        token = self.begin_activity(label, model_key, kind=kind)
        try:
            yield
        finally:
            self.end_activity(token)

    def get_ai_activity(self) -> dict[str, Any]:
        now_mono = time.monotonic()
        tasks: list[dict[str, Any]] = []
        for item in self._activities.values():
            tasks.append(
                {
                    "id": item["id"],
                    "kind": item["kind"],
                    "label": item["label"],
                    "model_key": item["model_key"],
                    "started_at": item["started_at"],
                    "elapsed_ms": round((now_mono - float(item["started_mono"])) * 1000),
                }
            )
        tasks.sort(key=lambda t: t["started_at"])
        primary = tasks[-1] if tasks else None
        recent_done = None
        if not primary and self._last_finished:
            if (time.time() - float(self._last_finished.get("finished_at") or 0)) <= 4.5:
                recent_done = self._last_finished
        return {
            "active": len(tasks) > 0,
            "count": len(tasks),
            "label": primary["label"] if primary else "",
            "model_key": primary["model_key"] if primary else "",
            "kind": primary["kind"] if primary else "",
            "elapsed_ms": primary["elapsed_ms"] if primary else 0,
            "tasks": tasks,
            "recent_done": recent_done,
        }

    async def _run_lms(self, *args: str, timeout: float = 180.0) -> str:
        """Execute an `lms` CLI subcommand asynchronously without blocking the event loop."""

        def _invoke() -> tuple[int, str, str]:
            proc = subprocess.run(
                [self._lms_bin, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            return proc.returncode, proc.stdout, proc.stderr

        try:
            code, out, err = await asyncio.to_thread(_invoke)
        except FileNotFoundError as exc:
            raise LMStudioError(
                "LM Studio CLI ('lms') was not found on PATH. "
                "Install LM Studio and enable its CLI to use Penelope."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise LMStudioError(f"Command 'lms {' '.join(args)}' timed out.") from exc

        if code != 0:
            msg = (err or out or f"lms exited with code {code}").strip()
            raise LMStudioError(msg)
        return out

    @staticmethod
    def _extract_json(raw: str) -> Any:
        text = raw.strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # Handle any leading banner lines from CLI
            for idx, ch in enumerate(text):
                if ch in "{[":
                    try:
                        return json.loads(text[idx:])
                    except json.JSONDecodeError:
                        continue
            raise LMStudioError(f"Unexpected non-JSON output from lms: {text[:300]}")

    async def server_status(self) -> dict[str, Any]:
        raw = await self._run_lms("server", "status", "--json", timeout=15.0)
        data = self._extract_json(raw) or {}
        running = bool(data.get("running", False))
        port = int(data.get("port") or self._cached_port or 1235)
        self._cached_port = port
        return {
            "running": running,
            "port": port,
            "base_url": assert_loopback_url(f"http://127.0.0.1:{port}/v1"),
        }

    async def ensure_server_running(self) -> dict[str, Any]:
        status = await self.server_status()
        if status["running"]:
            return status
        await self._run_lms("server", "start", timeout=30.0)
        for _ in range(15):
            await asyncio.sleep(0.5)
            status = await self.server_status()
            if status["running"]:
                return status
        raise LMStudioError("LM Studio local server did not start in time.")

    async def list_installed_models(self) -> list[LocalModelInfo]:
        raw = await self._run_lms("ls", "--json", timeout=20.0)
        items = self._extract_json(raw) or []
        models: list[LocalModelInfo] = []
        for item in items:
            quant = item.get("quantization") or {}
            quant_name = quant.get("name", "") if isinstance(quant, dict) else str(quant)
            models.append(
                LocalModelInfo(
                    model_key=item.get("modelKey") or item.get("path") or "",
                    display_name=item.get("displayName") or item.get("modelKey") or "Unknown",
                    model_type=item.get("type") or "llm",
                    size_bytes=int(item.get("sizeBytes") or 0),
                    params=str(item.get("paramsString") or ""),
                    architecture=str(item.get("architecture") or ""),
                    quantization=quant_name,
                    vision=bool(item.get("vision", False)),
                    trained_for_tool_use=bool(item.get("trainedForToolUse", False)),
                    max_context_length=int(item.get("maxContextLength") or 8192),
                )
            )
        return models

    async def list_loaded_models(self) -> list[dict[str, Any]]:
        try:
            raw = await self._run_lms("ps", "--json", timeout=15.0)
            items = self._extract_json(raw) or []
        except LMStudioError:
            return []
        loaded: list[dict[str, Any]] = []
        for item in items:
            loaded.append(
                {
                    "identifier": item.get("identifier") or item.get("modelKey") or "",
                    "model_key": item.get("modelKey") or item.get("path") or "",
                    "type": item.get("type") or "llm",
                    "size_bytes": int(item.get("sizeBytes") or 0),
                    "context_length": item.get("contextLength"),
                    "vision": bool(item.get("vision", False)),
                    "status": item.get("status") or "loaded",
                }
            )
        return loaded

    async def ensure_chat_model(
        self,
        model_key: str,
        context_length: int = 16384,
        status_callback: Any | None = None,
    ) -> tuple[str, str]:
        """
        Ensure `model_key` is loaded in VRAM with full GPU offload.
        Unloads any OTHER loaded chat LLM first so 16 GB VRAM stays clean,
        while keeping the tiny embedding model resident.
        Returns (base_url, identifier).
        """
        async with self._swap_lock:
            srv = await self.ensure_server_running()
            base_url = srv["base_url"]
            loaded = await self.list_loaded_models()

            # Check if target large model is already running on our zero-mlock direct llama-server
            if (
                self._direct_proc is not None
                and self._direct_proc.poll() is None
                and self._direct_model_key == model_key
            ):
                return assert_loopback_url(f"http://127.0.0.1:{self._direct_port}/v1"), model_key

            # Inspect installed models (including raw path for zero-mlock direct GPU launch)
            raw_ls = await self._run_lms("ls", "--json", timeout=20.0)
            raw_items = self._extract_json(raw_ls) or []
            installed = await self.list_installed_models()
            target_info = next((i for i in installed if i.model_key == model_key), None)
            target_gb = (target_info.size_bytes / (1024**3)) if target_info else 0.0
            is_large_non_vision = target_gb >= 10.0 and not (target_info.vision if target_info else False)

            # Check if target chat model is already loaded in LM Studio
            if not is_large_non_vision:
                for m in loaded:
                    if m["type"] != "embedding" and (
                        m["model_key"] == model_key or m["identifier"] == model_key
                    ):
                        return base_url, m["identifier"] or model_key

            # Free any direct llama-server before swapping models
            if self._direct_proc is not None:
                self._stop_direct_server()

            # Unload any other loaded LM Studio models (for >=10GB models, unload everything!)
            other_models = [
                m for m in loaded
                if (target_gb >= 10.0) or m["type"] != "embedding"
            ]
            if other_models:
                if status_callback:
                    await status_callback("Unloading other models to give GPU & RAM full headroom...")
                try:
                    if target_gb >= 10.0:
                        await self._run_lms("unload", "--all", timeout=30.0)
                    else:
                        for m in other_models:
                            ident = m["identifier"] or m["model_key"]
                            if ident:
                                await self._run_lms("unload", ident, timeout=30.0)
                except LMStudioError:
                    await self._run_lms("unload", "--all", timeout=30.0)

            # Zero-mlock Direct GPU Launch for large >=10 GB LLMs (like Qwen3-Coder-30B):
            # Cuts System RAM from 11.3 GB (--load-mode mmap+mlock) down to ~415 MB!
            if is_large_non_vision:
                llama_exe = self._find_llama_server_exe()
                gguf_path = self._find_model_gguf_path(model_key, raw_items)
                if llama_exe and gguf_path:
                    max_ctx = target_info.max_context_length if target_info else context_length
                    effective_ctx = max(4096, min(int(context_length), 8192, int(max_ctx)))
                    if status_callback:
                        await status_callback(
                            f"Loading {model_key} directly onto RX 7800 XT (--load-mode none, ~415 MB RAM)..."
                        )
                    load_tok = self.begin_activity(f"Loading {model_key} (Zero-MLock GPU)", model_key, kind="loading")
                    try:
                        proc = subprocess.Popen(
                            [
                                llama_exe,
                                "--model",
                                gguf_path,
                                "--alias",
                                model_key,
                                "--host",
                                "127.0.0.1",
                                "--port",
                                str(self._direct_port),
                                "--no-webui",
                                "--jinja",
                                "--ctx-size",
                                str(effective_ctx),
                                "--n-gpu-layers",
                                "999",
                                "--parallel",
                                "1",
                                "--flash-attn",
                                "on",
                                "--kv-offload",
                                "--load-mode",
                                "none",
                            ],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        )
                        self._direct_proc = proc
                        self._direct_model_key = model_key
                        health_url = f"http://127.0.0.1:{self._direct_port}/health"
                        ready = False
                        async with httpx.AsyncClient(timeout=2.0) as hc:
                            for _ in range(45):
                                if proc.poll() is not None:
                                    break
                                try:
                                    r = await hc.get(health_url)
                                    if r.status_code == 200 and r.json().get("status") == "ok":
                                        ready = True
                                        break
                                except Exception:
                                    pass
                                await asyncio.sleep(0.75)
                        if ready:
                            return assert_loopback_url(f"http://127.0.0.1:{self._direct_port}/v1"), model_key
                        self._stop_direct_server()
                    finally:
                        self.end_activity(load_tok)

            if status_callback:
                await status_callback(f"Loading {model_key} onto RX 7800 XT (--parallel 1)...")

            load_tok = self.begin_activity(f"Loading {model_key}", model_key, kind="loading")
            try:
                max_ctx = target_info.max_context_length if target_info else context_length
                safe_cap = 8192 if target_gb >= 10.0 else int(context_length)
                effective_ctx = max(4096, min(int(context_length), safe_cap, int(max_ctx)))

                await self._run_lms(
                    "load",
                    model_key,
                    "--gpu",
                    "max",
                    "-c",
                    str(effective_ctx),
                    "--parallel",
                    "1",
                    "--identifier",
                    model_key,
                    "-y",
                    timeout=180.0,
                )
            finally:
                self.end_activity(load_tok)
            return base_url, model_key

    async def ensure_embedding_model(self, model_key: str) -> tuple[str, str]:
        """Ensure the tiny embedding model is loaded alongside any active chat LLM."""
        async with self._swap_lock:
            srv = await self.ensure_server_running()
            base_url = srv["base_url"]
            loaded = await self.list_loaded_models()
            for m in loaded:
                if m["model_key"] == model_key or m["identifier"] == model_key:
                    return base_url, m["identifier"] or model_key

            await self._run_lms(
                "load",
                model_key,
                "--gpu",
                "max",
                "--identifier",
                model_key,
                "-y",
                timeout=90.0,
            )
            return base_url, model_key

    async def free_vram(self, stop_server: bool = False) -> dict[str, Any]:
        async with self._swap_lock:
            self._stop_direct_server()
            try:
                await self._run_lms("unload", "--all", timeout=30.0)
            except LMStudioError:
                pass
            if stop_server:
                try:
                    await self._run_lms("server", "stop", timeout=20.0)
                except LMStudioError:
                    pass
            return {
                "server": await self.server_status(),
                "loaded": await self.list_loaded_models(),
            }

    async def embed(self, texts: list[str], embedding_model: str) -> list[list[float]]:
        if not texts:
            return []
        base_url, identifier = await self.ensure_embedding_model(embedding_model)
        url = assert_loopback_url(base_url) + "/embeddings"
        vectors: list[list[float]] = []
        # Batch modestly so Nomic 2048-token context stays fast and safe
        batch_size = 16
        tok = self.begin_activity("Indexing embeddings", identifier, kind="embedding")
        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                for start in range(0, len(texts), batch_size):
                    batch = [t[:6000] if t.strip() else " " for t in texts[start : start + batch_size]]
                    resp = await client.post(
                        url,
                        json={"model": identifier, "input": batch},
                    )
                    if resp.status_code != 200:
                        raise LMStudioError(
                            f"Local embedding request failed ({resp.status_code}): {resp.text[:300]}"
                        )
                    payload = resp.json()
                    data = sorted(payload.get("data", []), key=lambda x: x.get("index", 0))
                    for item in data:
                        vectors.append(item["embedding"])
        finally:
            self.end_activity(tok)
        return vectors

    async def chat_stream(
        self,
        *,
        base_url: str,
        model_identifier: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.6,
        max_tokens: int | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """
        Streams chat completions from LM Studio's loopback OpenAI-compatible API.
        Yields normalized events:
          - {"type": "reasoning", "text": "..."}
          - {"type": "token", "text": "..."}
          - {"type": "done", "content": "...", "reasoning": "...", "tool_calls": [...], "tokens_per_sec": float}
        """
        url = assert_loopback_url(base_url) + "/chat/completions"
        body: dict[str, Any] = {
            "model": model_identifier,
            "messages": messages,
            "temperature": temperature,
            "stream": True,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        if max_tokens:
            body["max_tokens"] = max_tokens

        full_content: list[str] = []
        full_reasoning: list[str] = []
        tool_calls_map: dict[int, dict[str, Any]] = {}
        token_chunks = 0
        started_at = time.perf_counter()

        # Lightweight inline <think>...</think> parser for models that emit reasoning tags in content
        in_think_tag = False
        pending_buf = ""

        act_tok = self.begin_activity("Generating response", model_identifier, kind="chat")
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=15.0)) as client:
                async with client.stream("POST", url, json=body) as resp:
                    if resp.status_code != 200:
                        err_body = (await resp.aread()).decode("utf-8", errors="replace")
                        raise LMStudioError(
                            f"LM Studio returned HTTP {resp.status_code}: {err_body[:400]}"
                        )

                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue

                        choices = chunk.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}

                        # 1. Explicit reasoning_content (used by gpt-oss / qwen / deepseek templates)
                        rc = delta.get("reasoning_content") or delta.get("reasoning")
                        if rc:
                            token_chunks += 1
                            full_reasoning.append(rc)
                            yield {"type": "reasoning", "text": rc}

                        # 2. Regular content (also splitting inline <think>...</think> if present)
                        text = delta.get("content")
                        if text:
                            token_chunks += 1
                            pending_buf += text
                            while pending_buf:
                                if not in_think_tag:
                                    start_idx = pending_buf.find("<think>")
                                    if start_idx != -1:
                                        before = pending_buf[:start_idx]
                                        if before:
                                            full_content.append(before)
                                            yield {"type": "token", "text": before}
                                        pending_buf = pending_buf[start_idx + 7 :]
                                        in_think_tag = True
                                    else:
                                        # Keep trailing partial "<think" safely buffered
                                        safe_cut = len(pending_buf)
                                        for prefix_len in range(min(6, len(pending_buf)), 0, -1):
                                            if "<think>".startswith(pending_buf[-prefix_len:]):
                                                safe_cut = len(pending_buf) - prefix_len
                                                break
                                        emit = pending_buf[:safe_cut]
                                        if emit:
                                            full_content.append(emit)
                                            yield {"type": "token", "text": emit}
                                        pending_buf = pending_buf[safe_cut:]
                                        break
                                else:
                                    end_idx = pending_buf.find("</think>")
                                    if end_idx != -1:
                                        thought = pending_buf[:end_idx]
                                        if thought:
                                            full_reasoning.append(thought)
                                            yield {"type": "reasoning", "text": thought}
                                        pending_buf = pending_buf[end_idx + 8 :]
                                        in_think_tag = False
                                    else:
                                        safe_cut = len(pending_buf)
                                        for prefix_len in range(min(7, len(pending_buf)), 0, -1):
                                            if "</think>".startswith(pending_buf[-prefix_len:]):
                                                safe_cut = len(pending_buf) - prefix_len
                                                break
                                        emit = pending_buf[:safe_cut]
                                        if emit:
                                            full_reasoning.append(emit)
                                            yield {"type": "reasoning", "text": emit}
                                        pending_buf = pending_buf[safe_cut:]
                                        break

                        # 3. Streaming tool_calls
                        for tc in delta.get("tool_calls") or []:
                            idx = int(tc.get("index", 0))
                            entry = tool_calls_map.setdefault(
                                idx,
                                {
                                    "id": tc.get("id") or f"call_{idx}",
                                    "type": "function",
                                    "function": {"name": "", "arguments": ""},
                                },
                            )
                            if tc.get("id"):
                                entry["id"] = tc["id"]
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                entry["function"]["name"] += fn["name"]
                            if fn.get("arguments"):
                                entry["function"]["arguments"] += fn["arguments"]

            # Flush any remaining buffered characters
            if pending_buf:
                if in_think_tag:
                    full_reasoning.append(pending_buf)
                    yield {"type": "reasoning", "text": pending_buf}
                else:
                    full_content.append(pending_buf)
                    yield {"type": "token", "text": pending_buf}

            elapsed = max(time.perf_counter() - started_at, 0.01)
            tps = round(token_chunks / elapsed, 1) if token_chunks else 0.0
            tool_calls = [tool_calls_map[k] for k in sorted(tool_calls_map.keys())]

            yield {
                "type": "done",
                "content": "".join(full_content).strip(),
                "reasoning": "".join(full_reasoning).strip(),
                "tool_calls": tool_calls,
                "tokens_per_sec": tps,
            }
        finally:
            self.end_activity(act_tok)

    async def chat_once(
        self,
        *,
        base_url: str,
        model_identifier: str,
        messages: list[dict[str, Any]],
        temperature: float = 0.2,
        max_tokens: int = 512,
        activity_label: str = "Analyzing locally",
    ) -> str:
        """Non-streaming helper for lightweight local utility tasks (memory extraction, titles, summaries)."""
        url = assert_loopback_url(base_url) + "/chat/completions"
        tok = self.begin_activity(activity_label, model_identifier, kind="utility")
        try:
            async with httpx.AsyncClient(timeout=90.0) as client:
                resp = await client.post(
                    url,
                    json={
                        "model": model_identifier,
                        "messages": messages,
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                        "stream": False,
                    },
                )
                if resp.status_code != 200:
                    raise LMStudioError(f"Local chat_once failed ({resp.status_code})")
                data = resp.json()
                msg = (data.get("choices") or [{}])[0].get("message") or {}
                return (msg.get("content") or "").strip()
        finally:
            self.end_activity(tok)
