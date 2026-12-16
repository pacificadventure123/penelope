from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, AsyncIterator

from urllib.parse import quote

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.config import (
    APP_NAME,
    APP_VERSION,
    FRONTEND_DIST_DIR,
    UPLOADS_DIR,
    ensure_data_dirs,
)
from backend.browser.engine import PrivateBrowserEngine
from backend.browser.vpn import VPNKillSwitchBlockedError, VPNManager
from backend.cad.engine import CADStudioEngine
from backend.db import Database
from backend.google_workspace import tools as gtools
from backend.google_workspace.auth import GoogleAuthError, GoogleAuthManager
from backend.hub import service as hub_service
from backend.llm.lmstudio import LMStudioClient, LMStudioError
from backend.llm.router import ModelRouter
from backend.memory.store import MemoryStore
from backend.operator.engine import DesktopOperatorEngine
from backend.rag.ingest import KnowledgeIngestor
from backend.rag.retriever import HybridRetriever
from backend.tools.registry import ApprovalManager, ToolExecutor, get_tool_schemas
from backend.tools.vision import capture_screen
from backend.videos import service as video_service
from backend.videos.live_networks import LiveNetworkManager

ensure_data_dirs()

db = Database()
lmstudio = LMStudioClient()
router = ModelRouter(lmstudio)
ingestor = KnowledgeIngestor(db, lmstudio)
retriever = HybridRetriever(db, lmstudio)
memory_store = MemoryStore(db, lmstudio)
approvals = ApprovalManager()
google_auth = GoogleAuthManager()
vpn_manager = VPNManager()
private_browser = PrivateBrowserEngine(vpn_manager)
live_networks = LiveNetworkManager()
desktop_operator = DesktopOperatorEngine(lmstudio, db)
cad_studio = CADStudioEngine(lmstudio)
tool_executor = ToolExecutor(db, retriever, memory_store, approvals, google_auth=google_auth)

# Always OFF on startup — user must explicitly flip the toggle in the UI
app_state: dict[str, Any] = {
    "web_access_enabled": False,
}

from contextlib import asynccontextmanager


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    async def _bg_warmup() -> None:
        try:
            await asyncio.gather(
                video_service.warmup_youtube_fast_path(),
                vpn_manager.inspect_status(db.get_settings(), lookup_exit_ip=False),
                return_exceptions=True,
            )
        except Exception:
            pass

    asyncio.create_task(_bg_warmup())
    yield


app = FastAPI(title=f"{APP_NAME} Local AI Assistant", version=APP_VERSION, lifespan=_lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8790",
        "http://localhost:8790",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------- Pydantic Request Models ----------


class WebToggleRequest(BaseModel):
    enabled: bool


class ModelLoadRequest(BaseModel):
    model_key: str
    context_length: int | None = None


class FreeVramRequest(BaseModel):
    stop_server: bool = False


class ConversationCreateRequest(BaseModel):
    title: str = "New Chat"
    model_override: str | None = None


class ConversationRenameRequest(BaseModel):
    title: str


class AttachmentItem(BaseModel):
    name: str
    mime: str = "image/jpeg"
    data_url: str


class ChatStreamRequest(BaseModel):
    conversation_id: str
    message: str = ""
    attachments: list[AttachmentItem] = Field(default_factory=list)
    route_mode: str = "auto"  # auto | fast | smart | vision | <model_key>
    deep_think: bool = False
    use_rag: bool = True
    use_tools: bool = True


class ApprovalDecisionRequest(BaseModel):
    approved: bool


class IndexPathRequest(BaseModel):
    path: str


class KnowledgeSearchRequest(BaseModel):
    query: str
    top_k: int = 5


class MemoryCreateRequest(BaseModel):
    content: str
    category: str = "fact"
    pinned: bool = False


class MemoryUpdateRequest(BaseModel):
    content: str | None = None
    category: str | None = None
    pinned: bool | None = None


class ScreenCaptureRequest(BaseModel):
    monitor_index: int = 1


class GoogleManualCredentialsRequest(BaseModel):
    client_id: str
    client_secret: str


class VideoItemRequest(BaseModel):
    video_uid: str
    source: str = "youtube"
    video_id: str = ""
    url: str
    embed_url: str = ""
    title: str
    channel: str = ""
    thumbnail: str = ""
    duration: str = ""
    views: str = ""
    published: str = ""
    description: str = ""


class VideoUrlRequest(BaseModel):
    url: str


class VideoPlaylistCreateRequest(BaseModel):
    name: str


class VideoSummarizeRequest(BaseModel):
    video_id: str = ""
    title: str
    channel: str = ""
    url: str
    description: str = ""


class VPNConfigRequest(BaseModel):
    vpn_mode: str = "system"
    vpn_proxy_url: str = ""
    vpn_kill_switch: bool = False


class TailscaleExitNodeRequest(BaseModel):
    exit_node: str = ""


class BrowserNavigateRequest(BaseModel):
    target: str
    block_images: bool = False
    reader_mode: bool = False
    addons: dict[str, bool] | None = None


class BrowserEphemeralRequest(BaseModel):
    url: str


class BrowserSummarizeRequest(BaseModel):
    title: str
    url: str
    text: str


# ---------- Helper Utilities ----------


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _build_system_prompt(
    *,
    base_prompt: str,
    memories: list[dict[str, Any]],
    rag_hits: list[dict[str, Any]],
    settings: dict[str, Any],
    web_enabled: bool,
    google_status: dict[str, Any] | None = None,
) -> str:
    sections = [base_prompt.strip()]

    allowed = settings.get("allowed_folders") or []
    if settings.get("unrestricted_filesystem"):
        sections.append("Filesystem access: Unrestricted (all mutating actions still require user approval).")
    elif allowed:
        sections.append(
            "Approved local folders for file tools:\n" + "\n".join(f"- {f}" for f in allowed)
        )
    else:
        sections.append(
            "No local filesystem folders are approved yet. If the user asks you to read or edit "
            "files on disk, let them know they can add a folder in Penelope's Settings."
        )

    sections.append(
        "Web access status: "
        + (
            "ENABLED by user (you may use web_search and fetch_url if needed)."
            if web_enabled
            else "OFFLINE (do not attempt web browsing; answer using local models, files, and memory)."
        )
    )

    if google_status and google_status.get("signed_in") and settings.get("google_tools_enabled", True):
        who = google_status.get("email") or "connected account"
        pfid = settings.get("penelope_drive_folder_id") or ""
        restricted = bool(settings.get("restrict_drive_to_penelope_folder", True))
        drive_scope_desc = (
            f"Google Drive is sandboxed to your private 'Penelope' folder (ID: {pfid})"
            if restricted and pfid
            else f"Google Drive access is open (private 'Penelope' folder ID: {pfid})"
        )
        sections.append(
            f"Google Account connected ({who}): You have direct local OAuth tools for "
            "Gmail (gmail_search, gmail_read, gmail_create_draft, gmail_send_email), "
            f"Google Drive (gdrive_search, gdrive_read, gdrive_save_to_penelope_folder, gdrive_audit_penelope_folder — {drive_scope_desc}), "
            "and Google Calendar (gcalendar_list_events, gcalendar_create_event). "
            "Sending emails, creating drafts, saving Drive files, and creating calendar events "
            "automatically prompt the user for approval."
        )
    else:
        sections.append(
            "Google Account status: Not connected. If the user asks about Gmail, Google Drive, "
            "or Calendar, let them know they can sign in under Settings → Google Account."
        )

    if memories:
        mem_lines = [
            f"- [{m['category']}{' / pinned' if m.get('pinned') else ''}] {m['content']}"
            for m in memories
        ]
        sections.append("Saved personal memories about the user:\n" + "\n".join(mem_lines))

    if rag_hits:
        ctx_blocks = []
        for idx, hit in enumerate(rag_hits, start=1):
            ctx_blocks.append(
                f"[Source {idx}] {hit['file_path']} (chunk {hit['chunk_index']}):\n{hit['content']}"
            )
        sections.append(
            "Relevant excerpts retrieved from the user's local Knowledge Base "
            "(cite as [Source N] when used):\n\n" + "\n\n---\n\n".join(ctx_blocks)
        )

    return "\n\n".join(sections)


def _format_user_content(text: str, attachments: list[dict[str, Any]]) -> Any:
    if not attachments:
        return text
    parts: list[dict[str, Any]] = []
    if text.strip():
        parts.append({"type": "text", "text": text})
    else:
        parts.append({"type": "text", "text": "Please analyze the attached image(s)."})
    for att in attachments:
        data_url = att.get("data_url", "")
        if data_url.startswith("data:image/"):
            parts.append({"type": "image_url", "image_url": {"url": data_url}})
    return parts


def _estimate_vram_gb(loaded: list[dict[str, Any]]) -> float:
    total = sum(int(m.get("size_bytes") or 0) for m in loaded)
    return round(total / (1024**3), 2)


# ---------- Status, Models, & Settings ----------


@app.get("/api/ai-activity")
async def get_ai_activity() -> dict[str, Any]:
    """Ultra-fast (<1 ms) live indicator of whether any local LM Studio model is actively working."""
    return lmstudio.get_ai_activity()


@app.get("/api/status")
async def get_status() -> dict[str, Any]:
    server = {"running": False, "port": 1235, "base_url": "http://127.0.0.1:1235/v1"}
    installed_dicts: list[dict[str, Any]] = []
    loaded: list[dict[str, Any]] = []
    lms_error: str | None = None

    try:
        server = await lmstudio.server_status()
        installed = await lmstudio.list_installed_models()
        installed_dicts = [m.to_dict() for m in installed]
        loaded = await lmstudio.list_loaded_models()
    except Exception as exc:
        lms_error = str(exc)

    with db.connect() as conn:
        kb_chunks = conn.execute("SELECT COUNT(*) FROM kb_chunks").fetchone()[0]
        kb_sources = conn.execute("SELECT COUNT(*) FROM kb_sources").fetchone()[0]
        mem_count = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]

    return {
        "app_name": APP_NAME,
        "version": APP_VERSION,
        "offline_only_llm": True,
        "web_access_enabled": bool(app_state["web_access_enabled"]),
        "lmstudio": {
            "server": server,
            "installed_models": installed_dicts,
            "loaded_models": loaded,
            "estimated_vram_gb": _estimate_vram_gb(loaded),
            "vram_budget_gb": 16.0,
            "error": lms_error,
        },
        "stats": {
            "kb_sources": kb_sources,
            "kb_chunks": kb_chunks,
            "memories": mem_count,
        },
        "google": google_auth.status(),
        "ai_activity": lmstudio.get_ai_activity(),
    }


@app.post("/api/web-toggle")
async def set_web_toggle(req: WebToggleRequest) -> dict[str, Any]:
    app_state["web_access_enabled"] = bool(req.enabled)
    return {"web_access_enabled": app_state["web_access_enabled"]}


@app.post("/api/models/load")
async def load_model(req: ModelLoadRequest) -> dict[str, Any]:
    settings = db.get_settings()
    ctx = int(req.context_length or settings.get("context_length", 16384))
    try:
        base_url, ident = await lmstudio.ensure_chat_model(req.model_key, context_length=ctx)
        loaded = await lmstudio.list_loaded_models()
        return {
            "ok": True,
            "base_url": base_url,
            "identifier": ident,
            "loaded_models": loaded,
            "estimated_vram_gb": _estimate_vram_gb(loaded),
        }
    except LMStudioError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/models/free-vram")
async def free_vram(req: FreeVramRequest | None = None) -> dict[str, Any]:
    stop_srv = bool(req.stop_server) if req else False
    res = await lmstudio.free_vram(stop_server=stop_srv)
    return {
        "ok": True,
        "server": res["server"],
        "loaded_models": res["loaded"],
        "estimated_vram_gb": _estimate_vram_gb(res["loaded"]),
    }


@app.get("/api/settings")
async def get_settings() -> dict[str, Any]:
    return db.get_settings()


@app.put("/api/settings")
async def update_settings(patch: dict[str, Any]) -> dict[str, Any]:
    return db.update_settings(patch)


# ---------- Conversations ----------


@app.get("/api/conversations")
async def list_conversations(q: str = "") -> list[dict[str, Any]]:
    return db.list_conversations(query=q)


@app.post("/api/conversations")
async def create_conversation(req: ConversationCreateRequest) -> dict[str, Any]:
    return db.create_conversation(title=req.title, model_override=req.model_override)


@app.patch("/api/conversations/{conversation_id}")
async def rename_conversation(
    conversation_id: str, req: ConversationRenameRequest
) -> dict[str, Any]:
    conv = db.get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    db.rename_conversation(conversation_id, req.title)
    return db.get_conversation(conversation_id) or conv


@app.delete("/api/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str) -> dict[str, Any]:
    db.delete_conversation(conversation_id)
    return {"ok": True}


@app.get("/api/conversations/{conversation_id}/messages")
async def get_conversation_messages(conversation_id: str) -> list[dict[str, Any]]:
    if not db.get_conversation(conversation_id):
        raise HTTPException(status_code=404, detail="Conversation not found")
    return db.get_messages(conversation_id)


# ---------- Approvals & Vision ----------


@app.post("/api/approvals/{approval_id}")
async def resolve_approval(approval_id: str, req: ApprovalDecisionRequest) -> dict[str, Any]:
    ok = approvals.resolve(approval_id, req.approved)
    if not ok:
        raise HTTPException(status_code=404, detail="Approval request not found or expired")
    return {"ok": True, "approved": req.approved}


@app.post("/api/vision/capture-screen")
async def api_capture_screen(req: ScreenCaptureRequest | None = None) -> dict[str, Any]:
    idx = req.monitor_index if req else 1
    try:
        return await asyncio.to_thread(capture_screen, idx)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Screen capture failed: {exc}") from exc


# ---------- Streaming Agentic Chat ----------


@app.post("/api/chat/stream")
async def chat_stream(req: ChatStreamRequest) -> StreamingResponse:
    conv = db.get_conversation(req.conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    attachments_dicts = [a.model_dump() for a in req.attachments]
    if not req.message.strip() and not attachments_dicts:
        raise HTTPException(status_code=400, detail="Message or image attachment required")

    async def event_generator() -> AsyncIterator[str]:
        settings = db.get_settings()
        web_enabled = bool(app_state["web_access_enabled"])
        has_images = any(
            a.get("data_url", "").startswith("data:image/") for a in attachments_dicts
        )

        # Save user message immediately
        existing_messages = db.get_messages(req.conversation_id)
        user_msg = db.add_message(
            req.conversation_id,
            "user",
            req.message.strip(),
            attachments=attachments_dicts,
        )
        yield _sse("user_saved", {"message": user_msg})

        # Capture explicit "Remember that ..." memory right away
        explicit_mem = await memory_store.maybe_capture_explicit(req.message)
        if explicit_mem:
            yield _sse("memory_saved", {"memory": explicit_mem})

        # 0. Direct Pure-Local Paint & Picture Studio fast path (no LLM load overhead!)
        if not has_images and req.message.strip():
            from backend.operator.paint_studio import detect_paint_intent, paint_picture_local
            from backend.operator.sd_refiner import is_local_sd_available

            paint_req = detect_paint_intent(req.message)
            if paint_req and is_local_sd_available():
                yield _sse(
                    "route",
                    {
                        "model_key": "DreamShaperXL-Turbo-Vulkan",
                        "role": "painter",
                        "reason": f"Pure-local RX 7800 XT Paint Studio ({paint_req['style']} · {paint_req['aspect']})",
                    },
                )
                yield _sse(
                    "status",
                    {
                        "message": f"Painting locally on RX 7800 XT ({paint_req['style']}, {paint_req['aspect']})..."
                    },
                )
                try:
                    painted = await paint_picture_local(
                        paint_req["subject"],
                        style=paint_req["style"],
                        aspect=paint_req["aspect"],
                        lighting=paint_req["lighting"],
                        mode="studio",
                        show_on_monitor2=True,
                    )
                    alt_label = paint_req["subject"].replace("]", "").replace("[", "")[:90]
                    md = (
                        f"![Penelope Paint: {alt_label}]({painted['image_url']})\n\n"
                        f"Painted locally on your **RX 7800 XT (Vulkan)** in **{painted['elapsed_s']:.2f}s** "
                        f"(`{painted['width']}×{painted['height']}`, `{painted['style']}`)."
                    )
                    saved_msg = db.add_message(
                        req.conversation_id,
                        "assistant",
                        md,
                        model_used="DreamShaperXL-Turbo-Vulkan",
                    )
                    if len(existing_messages) == 0 and conv["title"] == "New Chat":
                        auto_title = f"Paint: {paint_req['subject'][:48]}"
                        db.rename_conversation(req.conversation_id, auto_title)
                        yield _sse("conversation_renamed", {"id": req.conversation_id, "title": auto_title})
                    yield _sse("token", {"text": md})
                    yield _sse("done", {"message": saved_msg})
                    return
                except Exception as exc:
                    yield _sse("error", {"message": f"Local Paint Studio error: {exc}"})
                    return

        # Stop warm Vulkan SD server cleanly before loading any LM Studio LLM so VRAM never collides
        try:
            from backend.operator.sd_refiner import stop_local_sd_server

            await stop_local_sd_server()
        except Exception:
            pass

        # 1. Decide which local model to use
        try:
            decision = await router.decide(
                prompt=req.message,
                has_images=has_images,
                route_mode=req.route_mode or str(settings.get("default_route_mode", "auto")),
                deep_think=req.deep_think,
                settings=settings,
            )
            yield _sse(
                "route",
                {
                    "model_key": decision.model_key,
                    "role": decision.role,
                    "reason": decision.reason,
                },
            )
        except Exception as exc:
            yield _sse("error", {"message": str(exc)})
            return

        # 2. Ensure LM Studio server & chosen model are loaded cleanly on GPU
        status_queue: asyncio.Queue[str] = asyncio.Queue()

        async def _on_status(msg: str) -> None:
            await status_queue.put(msg)

        ctx_len = int(settings.get("context_length", 16384))
        load_task = asyncio.create_task(
            lmstudio.ensure_chat_model(
                decision.model_key,
                context_length=ctx_len,
                status_callback=_on_status,
            )
        )
        while not load_task.done():
            try:
                status_msg = await asyncio.wait_for(status_queue.get(), timeout=0.25)
                yield _sse("status", {"message": status_msg})
            except asyncio.TimeoutError:
                continue
        while not status_queue.empty():
            yield _sse("status", {"message": status_queue.get_nowait()})

        try:
            base_url, model_ident = load_task.result()
        except Exception as exc:
            yield _sse("error", {"message": f"Failed to load local model: {exc}"})
            return

        # 3. Recall personal memories & local RAG context
        yield _sse("status", {"message": "Searching local memory & knowledge base..."})
        recalled_memories = await memory_store.recall(req.message, limit=6)
        rag_hits: list[dict[str, Any]] = []
        if req.use_rag and req.message.strip():
            rag_hits = await retriever.search(
                req.message, top_k=int(settings.get("rag_top_k", 5))
            )
        citations = [
            {
                "index": idx,
                "file_path": h["file_path"],
                "file_name": Path(h["file_path"]).name,
                "chunk_index": h["chunk_index"],
                "snippet": h["content"][:220],
                "score": h["score"],
            }
            for idx, h in enumerate(rag_hits, start=1)
        ]
        if citations:
            yield _sse("citations", {"citations": citations})

        # 4. Build OpenAI-compatible local message history
        google_st = google_auth.status()
        google_active = bool(
            google_st.get("signed_in") and settings.get("google_tools_enabled", True)
        )
        system_prompt = _build_system_prompt(
            base_prompt=str(settings.get("system_prompt", "")),
            memories=recalled_memories,
            rag_hits=rag_hits,
            settings=settings,
            web_enabled=web_enabled,
            google_status=google_st,
        )
        llm_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]

        # Keep recent conversation history (last 18 messages) so context stays crisp
        for hist in existing_messages[-18:]:
            role = hist["role"]
            if role not in {"user", "assistant"}:
                continue
            hist_atts = hist.get("attachments") or []
            # Only resend historical images if model supports vision (avoid error on GPT-OSS 20B)
            if role == "user" and hist_atts and decision.role == "vision":
                llm_messages.append(
                    {"role": "user", "content": _format_user_content(hist["content"], hist_atts)}
                )
            else:
                llm_messages.append({"role": role, "content": hist["content"]})

        llm_messages.append(
            {
                "role": "user",
                "content": _format_user_content(req.message.strip(), attachments_dicts),
            }
        )

        # Tool schemas (disabled for vision-only turns if user didn't enable tools)
        tools_payload = (
            get_tool_schemas(
                web_enabled=web_enabled,
                has_allowed_folders=bool(settings.get("allowed_folders")),
                unrestricted=bool(settings.get("unrestricted_filesystem", False)),
                google_enabled=google_active,
            )
            if req.use_tools
            else None
        )

        # 5. Agentic streaming loop (up to 6 tool rounds)
        collected_content_parts: list[str] = []
        collected_reasoning_parts: list[str] = []
        tool_events: list[dict[str, Any]] = []
        last_tps = 0.0
        temperature = float(settings.get("temperature", 0.6))

        yield _sse("status", {"message": f"Generating with {decision.model_key}..."})

        for _step in range(6):
            turn_content = ""
            turn_reasoning = ""
            turn_tool_calls: list[dict[str, Any]] = []

            try:
                async for ev in lmstudio.chat_stream(
                    base_url=base_url,
                    model_identifier=model_ident,
                    messages=llm_messages,
                    tools=tools_payload,
                    temperature=temperature,
                ):
                    if ev["type"] == "reasoning":
                        yield _sse("reasoning", {"text": ev["text"]})
                    elif ev["type"] == "token":
                        yield _sse("token", {"text": ev["text"]})
                    elif ev["type"] == "done":
                        turn_content = ev["content"]
                        turn_reasoning = ev["reasoning"]
                        turn_tool_calls = ev["tool_calls"]
                        last_tps = float(ev.get("tokens_per_sec") or 0.0)
            except Exception as exc:
                yield _sse("error", {"message": f"Local inference error: {exc}"})
                return

            if turn_reasoning:
                collected_reasoning_parts.append(turn_reasoning)

            if not turn_tool_calls:
                if turn_content:
                    collected_content_parts.append(turn_content)
                break

            # Append assistant tool-call message to history
            llm_messages.append(
                {
                    "role": "assistant",
                    "content": turn_content or "",
                    "tool_calls": turn_tool_calls,
                }
            )
            if turn_content:
                collected_content_parts.append(turn_content)

            # Execute each requested tool (pausing for approval when required)
            for tc in turn_tool_calls:
                fn = tc.get("function") or {}
                t_name = str(fn.get("name") or "")
                raw_args = fn.get("arguments") or "{}"
                try:
                    t_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except json.JSONDecodeError:
                    t_args = {"raw": raw_args}

                call_id = str(tc.get("id") or f"call_{len(tool_events)}")
                needs_appr = tool_executor.needs_approval(t_name, settings)
                approved = True
                decision_label = "auto_allowed"
                preview = ""

                if needs_appr:
                    preview = tool_executor.build_preview(t_name, t_args, settings)
                    pending = approvals.create(
                        conversation_id=req.conversation_id,
                        tool_name=t_name,
                        arguments=t_args,
                        preview=preview,
                    )
                    yield _sse(
                        "approval_required",
                        {
                            "approval_id": pending.approval_id,
                            "call_id": call_id,
                            "tool_name": t_name,
                            "arguments": t_args,
                            "preview": preview,
                        },
                    )
                    try:
                        await asyncio.wait_for(pending.event.wait(), timeout=300.0)
                        approved = pending.approved
                        decision_label = "approved" if approved else "denied"
                    except asyncio.TimeoutError:
                        approved = False
                        decision_label = "timed_out"
                    finally:
                        approvals.pop(pending.approval_id)
                else:
                    yield _sse(
                        "tool_call",
                        {
                            "call_id": call_id,
                            "tool_name": t_name,
                            "arguments": t_args,
                        },
                    )

                if approved:
                    result_text = await tool_executor.execute(
                        tool_name=t_name,
                        arguments=t_args,
                        settings=settings,
                        web_enabled=web_enabled,
                    )
                else:
                    result_text = f"User {decision_label} execution of tool '{t_name}'."

                db.log_tool_event(
                    req.conversation_id, t_name, t_args, decision_label, result_text
                )
                event_record = {
                    "call_id": call_id,
                    "tool_name": t_name,
                    "arguments": t_args,
                    "decision": decision_label,
                    "preview": preview,
                    "output": result_text[:4000],
                }
                tool_events.append(event_record)
                yield _sse("tool_result", event_record)

                llm_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": t_name,
                        "content": result_text,
                    }
                )

            yield _sse("status", {"message": "Continuing response with tool output..."})

        final_content = "\n\n".join(p for p in collected_content_parts if p).strip()
        final_reasoning = "\n\n".join(p for p in collected_reasoning_parts if p).strip()

        saved_msg = db.add_message(
            req.conversation_id,
            "assistant",
            final_content or "(Completed)",
            reasoning=final_reasoning or None,
            model_used=decision.model_key,
            citations=citations,
            tool_events=tool_events,
            tokens_per_sec=last_tps,
        )

        # Auto-title brand new conversation from the first user prompt
        if len(existing_messages) == 0 and conv["title"] == "New Chat":
            auto_title = (req.message.strip() or "Image Analysis").splitlines()[0][:56]
            if len(auto_title) == 56:
                auto_title = auto_title.rstrip() + "…"
            db.rename_conversation(req.conversation_id, auto_title)
            yield _sse("conversation_renamed", {"id": req.conversation_id, "title": auto_title})

        # Optional background memory extraction using the ALREADY-LOADED model (no VRAM swap)
        if settings.get("auto_extract_memory", True) and not explicit_mem and req.message.strip():
            extracted = await memory_store.maybe_extract_from_turn(
                user_message=req.message,
                base_url=base_url,
                model_identifier=model_ident,
            )
            for m in extracted:
                yield _sse("memory_saved", {"memory": m})

        yield _sse("done", {"message": saved_msg})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------- Knowledge Base (Local RAG) ----------


@app.get("/api/knowledge/sources")
async def list_kb_sources() -> list[dict[str, Any]]:
    return ingestor.list_sources()


@app.post("/api/knowledge/index-path")
async def index_kb_path(req: IndexPathRequest) -> dict[str, Any]:
    try:
        return await ingestor.index_path(req.path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/knowledge/upload")
async def upload_kb_file(file: UploadFile = File(...)) -> dict[str, Any]:
    safe_name = Path(file.filename or "document.txt").name
    dest = UPLOADS_DIR / safe_name
    content = await file.read()
    dest.write_bytes(content)
    return await ingestor.index_path(str(dest))


@app.delete("/api/knowledge/sources/{source_id}")
async def delete_kb_source(source_id: str) -> dict[str, Any]:
    ingestor.delete_source(source_id)
    return {"ok": True}


@app.post("/api/knowledge/search")
async def search_kb(req: KnowledgeSearchRequest) -> list[dict[str, Any]]:
    return await retriever.search(req.query, top_k=req.top_k)


# ---------- Personal Memory ----------


@app.get("/api/memories")
async def list_memories() -> list[dict[str, Any]]:
    return memory_store.list_memories()


@app.post("/api/memories")
async def add_memory(req: MemoryCreateRequest) -> dict[str, Any]:
    try:
        return await memory_store.add_memory(
            req.content, category=req.category, pinned=req.pinned, source="user"
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.patch("/api/memories/{memory_id}")
async def update_memory(memory_id: str, req: MemoryUpdateRequest) -> dict[str, Any]:
    updated = await memory_store.update_memory(
        memory_id, content=req.content, category=req.category, pinned=req.pinned
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Memory not found")
    return updated


@app.delete("/api/memories/{memory_id}")
async def delete_memory(memory_id: str) -> dict[str, Any]:
    memory_store.delete_memory(memory_id)
    return {"ok": True}


# ---------- Google Account OAuth (Gmail, Drive, Calendar) ----------


@app.get("/api/google/status")
async def get_google_status() -> dict[str, Any]:
    return google_auth.status()


@app.post("/api/google/credentials/upload")
async def upload_google_credentials(file: UploadFile = File(...)) -> dict[str, Any]:
    raw = (await file.read()).decode("utf-8", errors="replace")
    try:
        return google_auth.save_client_json(raw)
    except GoogleAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/google/credentials/manual")
async def save_google_credentials_manual(req: GoogleManualCredentialsRequest) -> dict[str, Any]:
    try:
        return google_auth.save_client_id_secret(req.client_id, req.client_secret)
    except GoogleAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/google/credentials")
async def clear_google_credentials() -> dict[str, Any]:
    return google_auth.clear_client_config()


@app.get("/api/google/auth-url")
async def get_google_auth_url(request: Request) -> dict[str, Any]:
    redirect_uri = str(request.base_url).rstrip("/") + "/api/google/callback"
    try:
        url = google_auth.start_oauth(redirect_uri=redirect_uri)
        return {"auth_url": url, "redirect_uri": redirect_uri}
    except GoogleAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/google/callback")
async def google_oauth_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    if error:
        return RedirectResponse(url=f"/?google_error={quote(error)}")
    if not code or not state:
        return RedirectResponse(url="/?google_error=Missing+OAuth+code+or+state")
    try:
        google_auth.complete_oauth(code=code, state=state)
        return RedirectResponse(url="/?google=connected")
    except Exception as exc:
        return RedirectResponse(url=f"/?google_error={quote(str(exc)[:220])}")


@app.post("/api/google/disconnect")
async def disconnect_google() -> dict[str, Any]:
    return google_auth.disconnect()


@app.post("/api/google/penelope-folder/verify")
async def verify_penelope_drive_folder() -> dict[str, Any]:
    settings = db.get_settings()
    try:
        result = await gtools.gdrive_ensure_and_audit_penelope_folder(
            google_auth,
            folder_id=str(settings.get("penelope_drive_folder_id") or ""),
            folder_name=str(settings.get("penelope_drive_folder_name") or "Penelope"),
        )
        db.update_settings(
            {
                "penelope_drive_folder_id": result["folder_id"],
                "penelope_drive_folder_name": result["folder_name"],
            }
        )
        return result
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------- Custom Video Search Browser (YouTube, Vimeo, Dailymotion) ----------


@app.get("/api/videos/search")
async def api_search_videos(
    q: str = "",
    source: str = "all",
    duration: str = "any",
    sort: str = "relevance",
    live_only: bool = False,
    limit: int = 24,
) -> list[dict[str, Any]]:
    try:
        return await video_service.search_videos(
            q,
            source=source,
            duration=duration,
            sort=sort,
            live_only=live_only,
            limit=max(1, min(limit, 36)),
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Video search failed: {exc}") from exc


@app.get("/api/videos/browse")
async def api_browse_videos(
    category: str = "movies",
    subfilter: str = "all",
    sort: str = "",
    limit: int = 24,
) -> list[dict[str, Any]]:
    try:
        return await video_service.browse_category(
            category=category,
            subfilter=subfilter,
            sort=sort,
            limit=max(1, min(limit, 36)),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Browse failed: {exc}") from exc


@app.get("/api/videos/live-networks")
async def api_list_live_networks(
    force_recheck: bool = False,
    include_directory: bool = False,
) -> list[dict[str, Any]]:
    return await live_networks.list_networks(
        force_recheck=force_recheck,
        include_directory=include_directory,
    )


@app.post("/api/videos/iptv-english/sync")
async def api_sync_english_iptv(force: bool = True) -> dict[str, Any]:
    """Syncs the full public English-speaking IPTV channel directory (iptv-org eng.m3u)."""
    try:
        return await live_networks.sync_english_directory(force=force)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"English IPTV sync failed: {exc}") from exc


class VerifyDirectoryRequest(BaseModel):
    category: str | None = None
    country: str | None = None
    channel_ids: list[str] | None = None
    only_unverified: bool = True
    limit: int = 80


@app.post("/api/videos/iptv-english/verify")
async def api_verify_english_iptv(req: VerifyDirectoryRequest) -> dict[str, Any]:
    """Fast concurrent HLS health-check for a slice of the English IPTV directory."""
    try:
        return await live_networks.verify_english_directory(
            category=req.category,
            country=req.country,
            channel_ids=req.channel_ids,
            only_unverified=req.only_unverified,
            limit=req.limit,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"English IPTV verification failed: {exc}") from exc


@app.get("/api/videos/iptv-english/stats")
async def api_english_iptv_stats() -> dict[str, Any]:
    return live_networks.directory.stats()


@app.post("/api/videos/live-networks/{network_id}/resolve")
async def api_resolve_live_network(network_id: str) -> dict[str, Any]:
    """Verifies a network's livestream is actively live right before loading; auto-heals if down."""
    try:
        return await live_networks.resolve_before_play(network_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


_HLS_HTTP_CLIENT: httpx.AsyncClient | None = None
# Short-lived in-memory HLS pipeline cache (master -> 1080p variant + audio -> seg0)
# Deduplicates concurrent pre-warm & hls.js fetches for instant HD playback start.
from collections import OrderedDict as _OrderedDict
import time as _time

_HLS_RAM_CACHE: _OrderedDict[str, tuple[float, bytes, str]] = _OrderedDict()
_HLS_RAM_INFLIGHT: dict[str, asyncio.Task[tuple[bytes, str]]] = {}
_HLS_RAM_TTL = 60.0
_HLS_RAM_MAX_ITEMS = 80


def _hls_ram_get(url: str) -> tuple[bytes, str] | None:
    item = _HLS_RAM_CACHE.get(url)
    if item and (_time.monotonic() - item[0]) < _HLS_RAM_TTL:
        _HLS_RAM_CACHE.move_to_end(url)
        return item[1], item[2]
    return None


def _hls_ram_put(url: str, data: bytes, media_type: str) -> None:
    if len(data) > 6_000_000:
        return
    _HLS_RAM_CACHE[url] = (_time.monotonic(), data, media_type)
    _HLS_RAM_CACHE.move_to_end(url)
    while len(_HLS_RAM_CACHE) > _HLS_RAM_MAX_ITEMS:
        _HLS_RAM_CACHE.popitem(last=False)


def _get_hls_http_client() -> httpx.AsyncClient:
    """Shared persistent HTTP/2 keep-alive pool for zero-TLS-overhead HLS manifests & segments."""
    global _HLS_HTTP_CLIENT
    if _HLS_HTTP_CLIENT is None or _HLS_HTTP_CLIENT.is_closed:
        _HLS_HTTP_CLIENT = httpx.AsyncClient(
            http2=True,
            timeout=httpx.Timeout(20.0, connect=6.0),
            follow_redirects=True,
            limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                )
            },
        )
    return _HLS_HTTP_CLIENT


def _rewrite_hls_playlist_bytes(raw_bytes: bytes, final_url: str) -> tuple[bytes, list[str], list[str]]:
    """
    Rewrites an HLS playlist for Penelope's local proxy.
    For YouTube master manifests, trims 88KB -> ~2KB Full-HD (1080p/720p H.264) + primary audio.
    Returns (rewritten_bytes, top_variant_abs_urls, primary_audio_abs_urls).
    """
    import re as _re
    from urllib.parse import quote, urljoin

    text = raw_bytes.decode("utf-8", errors="replace")
    is_yt_master = "manifest.googlevideo.com" in final_url and "#EXT-X-STREAM-INF" in text
    src_lines = text.splitlines()
    top_variants_abs: list[str] = []
    primary_audio_abs: list[str] = []

    def _rewrite_uri_attr(ln: str) -> str:
        def _rep_uri(m: _re.Match[str]) -> str:
            abs_u = urljoin(final_url, m.group(1))
            return f'URI="/api/videos/hls-proxy?url={quote(abs_u, safe="")}"'
        return _re.sub(r'URI="([^"]+)"', _rep_uri, ln)

    if is_yt_master:
        headers_out: list[str] = []
        audio_groups: dict[str, list[tuple[str, str]]] = {}
        avc_variants: list[tuple[int, int, str, str, str]] = []
        all_variants: list[tuple[int, int, str, str, str]] = []

        i = 0
        while i < len(src_lines):
            line = src_lines[i]
            stripped = line.strip()
            if stripped.startswith("#EXT-X-MEDIA:") and "TYPE=AUDIO" in stripped:
                m_gid = _re.search(r'GROUP-ID="([^"]+)"', stripped)
                gid = m_gid.group(1) if m_gid else "default"
                m_uri = _re.search(r'URI="([^"]+)"', stripped)
                abs_aud = urljoin(final_url, m_uri.group(1)) if m_uri else ""
                audio_groups.setdefault(gid, []).append((_rewrite_uri_attr(line), abs_aud))
                i += 1
                continue
            if stripped.startswith("#EXT-X-STREAM-INF:") and i + 1 < len(src_lines):
                uri_line = src_lines[i + 1].strip()
                abs_u = urljoin(final_url, uri_line)
                prox_u = f"/api/videos/hls-proxy?url={quote(abs_u, safe='')}"
                m_res = _re.search(r"RESOLUTION=(\d+)x(\d+)", stripped)
                m_bw = _re.search(r"BANDWIDTH=(\d+)", stripped)
                h_px = int(m_res.group(2)) if m_res else 0
                bw = int(m_bw.group(1)) if m_bw else 0
                entry = (h_px, bw, line, prox_u, abs_u)
                all_variants.append(entry)
                if 'CODECS="avc1' in stripped or 'CODECS="vp' not in stripped:
                    avc_variants.append(entry)
                i += 2
                continue
            if stripped and not stripped.startswith("#EXT-X-MEDIA:"):
                headers_out.append(_rewrite_uri_attr(line) if stripped.startswith("#") else line)
            i += 1

        pool = avc_variants or all_variants
        pool.sort(key=lambda x: (x[0], x[1]), reverse=True)
        hd_pool = [v for v in pool if v[0] >= 720]
        chosen = hd_pool[:3] if hd_pool else pool[:2]

        needed_gids = set()
        for _, _, vline, _, abs_u in chosen:
            top_variants_abs.append(abs_u)
            m_ag = _re.search(r'AUDIO="([^"]+)"', vline)
            if m_ag:
                needed_gids.add(m_ag.group(1))

        rewritten = list(headers_out)
        for gid in needed_gids:
            tracks = audio_groups.get(gid) or []
            preferred = [t for t in tracks if "DEFAULT=YES" in t[0] or 'LANGUAGE="en' in t[0]]
            picked = preferred[:2] if preferred else tracks[:1]
            for rline, abs_aud in picked:
                rewritten.append(rline)
                if abs_aud:
                    primary_audio_abs.append(abs_aud)
        for _, _, vline, prox_u, _ in chosen:
            rewritten.append(vline)
            rewritten.append(prox_u)
    else:
        rewritten = []
        for line in src_lines:
            stripped = line.strip()
            if not stripped:
                rewritten.append(line)
            elif stripped.startswith("#"):
                rewritten.append(_rewrite_uri_attr(line))
            else:
                abs_u = urljoin(final_url, stripped)
                top_variants_abs.append(abs_u)
                rewritten.append(f"/api/videos/hls-proxy?url={quote(abs_u, safe='')}")

    return ("\n".join(rewritten) + "\n").encode("utf-8"), top_variants_abs, primary_audio_abs


async def _fetch_hls_cached(url: str, *, allow_prewarm_children: bool = False) -> tuple[bytes, str]:
    """Fetches & caches an HLS playlist or Segment 0 with concurrent in-flight deduplication."""
    hit = _hls_ram_get(url)
    if hit is not None:
        return hit

    if url in _HLS_RAM_INFLIGHT:
        return await _HLS_RAM_INFLIGHT[url]

    async def _do_fetch() -> tuple[bytes, str]:
        try:
            client = _get_hls_http_client()
            resp = await client.get(url)
            if resp.status_code != 200:
                raise HTTPException(status_code=502, detail=f"HLS upstream HTTP {resp.status_code}")
            raw_bytes = resp.content
            final_url = str(resp.url)
            if raw_bytes.lstrip()[:7] == b"#EXTM3U":
                body, child_vids, child_auds = _rewrite_hls_playlist_bytes(raw_bytes, final_url)
                ctype = "application/vnd.apple.mpegurl"
                _hls_ram_put(url, body, ctype)
                if allow_prewarm_children and "manifest.googlevideo.com" in final_url:
                    asyncio.create_task(_prewarm_hls_children(child_vids[:1], child_auds[:1]))
                return body, ctype
            ctype = resp.headers.get("content-type") or "video/mp2t"
            _hls_ram_put(url, raw_bytes, ctype)
            return raw_bytes, ctype
        finally:
            _HLS_RAM_INFLIGHT.pop(url, None)

    task = asyncio.create_task(_do_fetch())
    _HLS_RAM_INFLIGHT[url] = task
    return await task


async def _prewarm_hls_children(video_pl_urls: list[str], audio_pl_urls: list[str]) -> None:
    """Concurrently pre-warms the 1080p video playlist, primary audio playlist, and Segment 0 of both."""
    from urllib.parse import unquote

    async def _warm_playlist_and_seg0(pl_url: str) -> None:
        try:
            pl_bytes, _ = await _fetch_hls_cached(pl_url, allow_prewarm_children=False)
            for ln in pl_bytes.decode("utf-8", errors="replace").splitlines():
                s = ln.strip()
                if s.startswith("/api/videos/hls-proxy?url="):
                    seg0_abs = unquote(s[len("/api/videos/hls-proxy?url=") :])
                    await _fetch_hls_cached(seg0_abs, allow_prewarm_children=False)
                    break
        except Exception:
            pass

    targets = [*video_pl_urls, *audio_pl_urls]
    if targets:
        await asyncio.gather(*(_warm_playlist_and_seg0(u) for u in targets), return_exceptions=True)


async def _prewarm_youtube_full_pipeline(watch_url: str) -> None:
    """End-to-end background pre-warm: InnerTube (~90ms) -> master -> 1080p pl + audio pl -> seg0."""
    try:
        manifest_url = await video_service.resolve_youtube_hls(watch_url)
        await _fetch_hls_cached(manifest_url, allow_prewarm_children=True)
    except Exception:
        pass


@app.get("/api/videos/hls-proxy")
async def api_hls_proxy(url: str) -> StreamingResponse:
    """
    CORS-safe local proxy for direct internet HLS (.m3u8) manifests & TS segments
    backed by a persistent HTTP/2 keep-alive pool, RAM pre-warm cache, and streaming passthrough.
    """
    if not url.strip().startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Invalid HLS URL")

    hit = _hls_ram_get(url)
    if hit is not None:
        return StreamingResponse(
            iter([hit[0]]),
            media_type=hit[1],
            headers={"Cache-Control": "private, max-age=60"},
        )
    if url in _HLS_RAM_INFLIGHT:
        data, ctype = await _HLS_RAM_INFLIGHT[url]
        return StreamingResponse(
            iter([data]),
            media_type=ctype,
            headers={"Cache-Control": "private, max-age=60"},
        )

    client = _get_hls_http_client()
    low_u = url.lower()
    is_likely_segment = low_u.endswith((".ts", ".m4s", ".aac", ".mp4")) or "/file/seg.ts" in low_u

    if is_likely_segment:
        try:
            req_obj = client.build_request("GET", url)
            upstream = await client.send(req_obj, stream=True)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"HLS segment error: {exc}") from exc
        if upstream.status_code != 200:
            code = upstream.status_code
            await upstream.aclose()
            raise HTTPException(status_code=502, detail=f"HLS segment HTTP {code}")
        media_type = upstream.headers.get("content-type") or "video/mp2t"

        async def _stream_seg() -> AsyncIterator[bytes]:
            try:
                async for chunk in upstream.aiter_bytes(chunk_size=65536):
                    yield chunk
            finally:
                await upstream.aclose()

        return StreamingResponse(
            _stream_seg(),
            media_type=media_type,
            headers={"Cache-Control": "private, max-age=60"},
        )

    data, ctype = await _fetch_hls_cached(url, allow_prewarm_children=True)
    return StreamingResponse(
        iter([data]),
        media_type=ctype,
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/videos/yt-prewarm")
async def api_youtube_prewarm(url: str) -> dict[str, Any]:
    """Kicks off non-blocking full 1080p HLS pipeline pre-warm on link hover/intent."""
    if url.strip().startswith(("http://", "https://")):
        asyncio.create_task(_prewarm_youtube_full_pipeline(url.strip()))
    return {"ok": True}


@app.get("/api/videos/yt-hls")
async def api_youtube_hls(url: str) -> StreamingResponse:
    """Resolves a YouTube video's native adaptive 1080p HLS manifest and serves it (with pre-warm)."""
    if not url.strip().startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Invalid YouTube URL")
    try:
        manifest_url = await video_service.resolve_youtube_hls(url)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not resolve YouTube HLS manifest: {exc}") from exc
    data, ctype = await _fetch_hls_cached(manifest_url, allow_prewarm_children=True)
    return StreamingResponse(
        iter([data]),
        media_type=ctype,
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/videos/resolve-url")
async def api_resolve_video_url(req: VideoUrlRequest) -> dict[str, Any]:
    try:
        return await video_service.enrich_direct_url(req.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/videos/stream")
async def api_stream_video(url: str, request: Request) -> StreamingResponse:
    """
    Streams a direct playable MP4/WebM video to Penelope's native HTML5 <video> player
    with full HTTP Range support for smooth seeking, zero ads, and no YouTube Error 153.
    """
    if not url.strip().startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Invalid video URL")

    try:
        stream_info = await video_service.resolve_direct_stream(url)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not extract video stream: {exc}") from exc

    upstream_headers = dict(stream_info["headers"])
    range_hdr = (request.headers.get("range") or "").strip()
    # YouTube/googlevideo strictly enforces <= 1 MiB (1,048,576 bytes) per Range request
    # on android_vr progressive MP4 streams (returning HTTP 403 for >1 MiB or open-ended
    # `Range: bytes=START-`). Clamp every request to <= 1 MiB so Chrome/Edge <video> gets
    # instant HTTP 206 Partial Content with full Content-Range and smooth seeking.
    _MAX_CHUNK_BYTES = 1024 * 1024  # 1 MiB exact YouTube CDN limit
    effective_range = f"bytes=0-{_MAX_CHUNK_BYTES - 1}"
    if range_hdr.lower().startswith("bytes="):
        spec = range_hdr[6:].split(",")[0].strip()
        if "-" in spec:
            start_s, end_s = spec.split("-", 1)
            start_s, end_s = start_s.strip(), end_s.strip()
            if start_s.isdigit():
                start_pos = int(start_s)
                if end_s.isdigit():
                    end_pos = min(int(end_s), start_pos + _MAX_CHUNK_BYTES - 1)
                else:
                    end_pos = start_pos + _MAX_CHUNK_BYTES - 1
                effective_range = f"bytes={start_pos}-{end_pos}"
    upstream_headers["Range"] = effective_range

    client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=60.0), follow_redirects=True)
    req_obj = client.build_request("GET", stream_info["stream_url"], headers=upstream_headers)
    upstream = await client.send(req_obj, stream=True)

    # If cached CDN link expired (403/410), refresh once automatically
    if upstream.status_code in {403, 410}:
        await upstream.aclose()
        try:
            stream_info = await video_service.resolve_direct_stream(url, force_refresh=True)
            upstream_headers = dict(stream_info["headers"])
            upstream_headers["Range"] = effective_range
            req_obj = client.build_request("GET", stream_info["stream_url"], headers=upstream_headers)
            upstream = await client.send(req_obj, stream=True)
        except Exception as exc:
            await client.aclose()
            raise HTTPException(status_code=502, detail=f"Stream refresh failed: {exc}") from exc

    if upstream.status_code not in {200, 206}:
        code = upstream.status_code
        await upstream.aclose()
        await client.aclose()
        raise HTTPException(status_code=502, detail=f"Upstream video returned HTTP {code}")

    resp_headers: dict[str, str] = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
        "Access-Control-Allow-Origin": "*",
        "Cross-Origin-Resource-Policy": "cross-origin",
    }
    for h in ("content-length", "content-range"):
        if h in upstream.headers:
            resp_headers[h.title()] = upstream.headers[h]

    media_type = upstream.headers.get("content-type") or stream_info["mime"]

    async def _body() -> AsyncIterator[bytes]:
        try:
            async for chunk in upstream.aiter_bytes(chunk_size=131072):
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        _body(),
        status_code=upstream.status_code,
        media_type=media_type,
        headers=resp_headers,
    )


@app.get("/api/videos/transcript/{video_id}")
async def api_video_transcript(video_id: str) -> dict[str, Any]:
    try:
        return await video_service.fetch_youtube_transcript(video_id)
    except Exception as exc:
        raise HTTPException(
            status_code=404, detail=f"Transcript not available for this video: {exc}"
        ) from exc


@app.post("/api/videos/summarize")
async def api_summarize_video(req: VideoSummarizeRequest) -> dict[str, Any]:
    settings = db.get_settings()
    try:
        return await video_service.summarize_video_locally(
            lmstudio=lmstudio,
            settings=settings,
            video_id=req.video_id,
            title=req.title,
            channel=req.channel,
            url=req.url,
            description=req.description,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Local AI summary failed: {exc}") from exc


@app.get("/api/videos/bookmarks")
async def api_list_video_bookmarks() -> list[dict[str, Any]]:
    return db.list_video_bookmarks()


@app.post("/api/videos/bookmarks")
async def api_save_video_bookmark(req: VideoItemRequest) -> dict[str, Any]:
    return db.save_video_bookmark(req.model_dump())


@app.delete("/api/videos/bookmarks/{video_uid:path}")
async def api_delete_video_bookmark(video_uid: str) -> dict[str, Any]:
    db.delete_video_bookmark(video_uid)
    return {"ok": True}


@app.get("/api/videos/history")
async def api_list_video_history() -> list[dict[str, Any]]:
    return db.list_video_history()


@app.post("/api/videos/history")
async def api_record_video_history(req: VideoItemRequest) -> dict[str, Any]:
    return db.record_video_watch(req.model_dump())


@app.delete("/api/videos/history")
async def api_clear_video_history() -> dict[str, Any]:
    db.clear_video_history()
    return {"ok": True}


@app.get("/api/videos/playlists")
async def api_list_video_playlists() -> list[dict[str, Any]]:
    return db.list_video_playlists()


@app.post("/api/videos/playlists")
async def api_create_video_playlist(req: VideoPlaylistCreateRequest) -> dict[str, Any]:
    try:
        return db.create_video_playlist(req.name)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/videos/playlists/{playlist_id}")
async def api_delete_video_playlist(playlist_id: str) -> dict[str, Any]:
    db.delete_video_playlist(playlist_id)
    return {"ok": True}


@app.post("/api/videos/playlists/{playlist_id}/items")
async def api_add_video_to_playlist(
    playlist_id: str, req: VideoItemRequest
) -> dict[str, Any]:
    return db.add_to_video_playlist(playlist_id, req.model_dump())


@app.delete("/api/videos/playlists/{playlist_id}/items/{video_uid:path}")
async def api_remove_video_from_playlist(
    playlist_id: str, video_uid: str
) -> dict[str, Any]:
    db.remove_from_video_playlist(playlist_id, video_uid)
    return {"ok": True}


# ---------- Private Browser & Real VPN Controller ----------


@app.get("/api/vpn/status")
async def api_vpn_status(lookup_ip: bool = True) -> dict[str, Any]:
    settings = db.get_settings()
    return await vpn_manager.inspect_status(settings, lookup_exit_ip=lookup_ip)


@app.put("/api/vpn/config")
async def api_vpn_config(req: VPNConfigRequest) -> dict[str, Any]:
    mode = req.vpn_mode if req.vpn_mode in {"system", "tailscale", "proxy", "tor"} else "system"
    updated = db.update_settings(
        {
            "vpn_mode": mode,
            "vpn_proxy_url": req.vpn_proxy_url.strip(),
            "vpn_kill_switch": bool(req.vpn_kill_switch),
        }
    )
    return await vpn_manager.inspect_status(updated, lookup_exit_ip=True)


@app.post("/api/vpn/tailscale-exit-node")
async def api_set_tailscale_exit_node(req: TailscaleExitNodeRequest) -> dict[str, Any]:
    try:
        await vpn_manager.set_tailscale_exit_node(req.exit_node)
        if req.exit_node.strip():
            db.update_settings({"vpn_mode": "tailscale"})
        settings = db.get_settings()
        return await vpn_manager.inspect_status(settings, lookup_exit_ip=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/vpn/tor/connect")
async def api_tor_connect() -> dict[str, Any]:
    try:
        await vpn_manager.start_builtin_tor()
        updated = db.update_settings({"vpn_mode": "tor"})
        return await vpn_manager.inspect_status(updated, lookup_exit_ip=True)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/vpn/tor/disconnect")
async def api_tor_disconnect() -> dict[str, Any]:
    await vpn_manager.stop_builtin_tor()
    updated = db.update_settings({"vpn_mode": "system"})
    return await vpn_manager.inspect_status(updated, lookup_exit_ip=True)


@app.post("/api/vpn/tor/new-ip")
async def api_tor_new_ip() -> dict[str, Any]:
    try:
        await vpn_manager.new_tor_identity()
        settings = db.get_settings()
        return await vpn_manager.inspect_status(settings, lookup_exit_ip=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/browser/yt-related")
async def api_browser_yt_related(
    q: str = "", exclude: str = "", block_images: str = "0"
) -> Response:
    """Async Up Next / Related YouTube cards so watch playback starts immediately."""
    try:
        html_frag = await private_browser.render_yt_related_cards(
            q, exclude_vid=exclude, block_images=(block_images == "1")
        )
    except Exception:
        html_frag = ""
    return Response(
        content=html_frag,
        media_type="text/html; charset=utf-8",
        headers={"Access-Control-Allow-Origin": "*", "Cache-Control": "no-store"},
    )


@app.get("/api/browser/asset")
async def api_browser_asset(url: str) -> Response:
    """Privacy-preserving asset proxy (CSS, images, fonts) routed over active Tor/VPN."""
    settings = db.get_settings()
    try:
        data, media_type, status = await private_browser.fetch_asset(url, settings)
        if status == 204:
            return Response(status_code=204)
        if status != 200:
            return Response(status_code=status)
        return Response(
            content=data,
            status_code=200,
            media_type=media_type,
            headers={
                "Cache-Control": "private, max-age=300",
                "Access-Control-Allow-Origin": "*",
                "Cross-Origin-Resource-Policy": "cross-origin",
                "X-Content-Type-Options": "nosniff",
            },
        )
    except Exception:
        return Response(status_code=502)


@app.post("/api/browser/navigate")
async def api_browser_navigate(req: BrowserNavigateRequest) -> dict[str, Any]:
    settings = db.get_settings()
    try:
        res = await private_browser.navigate(
            target=req.target,
            settings=settings,
            block_images=req.block_images,
            reader_mode=req.reader_mode,
            addons=req.addons,
        )
        # Immediately overlap master+1080p+seg0 pre-warm while HTTP response travels to browser
        vp = res.get("video_player")
        if vp and vp.get("url"):
            asyncio.create_task(_prewarm_youtube_full_pipeline(str(vp["url"])))
        return res
    except VPNKillSwitchBlockedError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to load page: {exc}") from exc


@app.post("/api/browser/launch-ephemeral")
async def api_browser_launch_ephemeral(req: BrowserEphemeralRequest) -> dict[str, Any]:
    settings = db.get_settings()
    try:
        return await private_browser.launch_ephemeral_window(url=req.url, settings=settings)
    except VPNKillSwitchBlockedError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/browser/burn")
async def api_browser_burn() -> dict[str, Any]:
    return private_browser.burn_session()


@app.post("/api/browser/summarize")
async def api_browser_summarize(req: BrowserSummarizeRequest) -> dict[str, Any]:
    settings = db.get_settings()
    try:
        return await private_browser.summarize_page(
            lmstudio=lmstudio,
            settings=settings,
            title=req.title,
            url=req.url,
            text=req.text,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Local AI summary failed: {exc}") from exc


# ---------- Penelope Pilot (Local Windows Desktop Operator + UI-TARS) ----------


class OperatorStartRequest(BaseModel):
    goal: str
    brain: str = "hybrid"  # "hybrid" (Windows UIA + Gemma 4 Vision) | "ui_tars"
    model_key: str = ""
    confirm_mode: str = "sensitive"  # "sensitive" | "every_step" | "auto"
    show_overlay: bool = True
    dry_run: bool = False
    max_steps: int = 12
    monitor_index: int = 1


class OperatorApprovalRequest(BaseModel):
    decision: str  # "approve" | "skip" | "abort"


@app.get("/api/operator/status")
async def api_operator_status() -> dict[str, Any]:
    return await desktop_operator.get_status()


@app.post("/api/operator/inspect")
async def api_operator_inspect(monitor_index: int = 1, include_uia: bool = True) -> dict[str, Any]:
    """Captures the desktop + Windows UIA Set-of-Mark elements without moving the mouse."""
    try:
        return await desktop_operator.inspect_screen(
            monitor_index=monitor_index,
            include_uia=include_uia,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Desktop inspect failed: {exc}") from exc


@app.get("/api/operator/screenshot")
async def api_operator_screenshot(
    annotated: bool = True,
    refresh: bool = False,
    monitor_index: int = 1,
) -> Response:
    try:
        img_bytes = await desktop_operator.get_latest_screenshot(
            annotated=annotated,
            refresh=refresh,
            monitor_index=monitor_index,
        )
        return Response(
            content=img_bytes,
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store, max-age=0"},
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Screenshot failed: {exc}") from exc


@app.post("/api/operator/start")
async def api_operator_start(req: OperatorStartRequest) -> dict[str, Any]:
    try:
        return await desktop_operator.start_task(
            goal=req.goal,
            brain=req.brain,
            model_key=req.model_key,
            confirm_mode=req.confirm_mode,
            show_overlay=req.show_overlay,
            dry_run=req.dry_run,
            max_steps=req.max_steps,
            monitor_index=req.monitor_index,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/operator/stop")
async def api_operator_stop() -> dict[str, Any]:
    return desktop_operator.stop_task("Stopped by user from Penelope UI.")


@app.post("/api/operator/clear")
async def api_operator_clear() -> dict[str, Any]:
    return desktop_operator.clear_history()


@app.post("/api/operator/approve")
async def api_operator_approve(req: OperatorApprovalRequest) -> dict[str, Any]:
    try:
        return desktop_operator.resolve_approval(req.decision)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class OperatorPaintSimRequest(BaseModel):
    subject: str
    model_key: str = ""
    polish_rounds: int = 3
    target_score: int = 86
    replay_in_paint: bool = False
    allow_custom_rgb: bool = True
    monitor_index: int = 1


@app.post("/api/operator/paint-sim")
async def api_operator_paint_sim(req: OperatorPaintSimRequest) -> dict[str, Any]:
    """Runs pure-local multi-pass MS Paint masterwork simulation + Vision Critic polish."""
    try:
        return await desktop_operator.run_paint_masterwork(
            subject=req.subject,
            model_key=req.model_key,
            polish_rounds=req.polish_rounds,
            target_score=req.target_score,
            replay_in_paint=req.replay_in_paint,
            allow_custom_rgb=req.allow_custom_rgb,
            monitor_index=req.monitor_index,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


class OperatorPaintSpeedRequest(BaseModel):
    speed: float = 1.0
    instant: bool = False


class OperatorPaintPortraitRequest(BaseModel):
    subject: str
    mode: str = "studio"  # "turbo" (~2.6s) | "studio" (~3.4s) | "gallery" (2-pass hires)
    lighting: str = "rembrandt"
    pose: str = "three_quarter_left"
    medium: str = "museum-grade classical oil portrait painting"
    use_underpainting: bool = False
    seed: int = 42
    show_in_paint: bool = True
    paint_speed: float | None = None
    instant: bool | None = None


@app.get("/api/operator/paint/speed")
async def api_operator_get_paint_speed() -> dict[str, Any]:
    from backend.operator.live_canvas import get_paint_speed_config, is_live_canvas_running

    cfg = get_paint_speed_config()
    return {**cfg, "studio_window_open": is_live_canvas_running()}


@app.post("/api/operator/paint/speed")
async def api_operator_set_paint_speed(req: OperatorPaintSpeedRequest) -> dict[str, Any]:
    from backend.operator.live_canvas import is_live_canvas_running, set_paint_speed_config

    cfg = set_paint_speed_config(req.speed, instant=req.instant)
    return {**cfg, "studio_window_open": is_live_canvas_running()}


@app.post("/api/operator/paint/studio/open")
async def api_operator_open_paint_studio() -> dict[str, Any]:
    """Open the zero-clipboard, zero-focus-steal Monitor 2 Live Paint Studio window."""
    from backend.operator.live_canvas import ensure_live_canvas_window, get_paint_speed_config

    ok = await asyncio.to_thread(ensure_live_canvas_window)
    return {"ok": ok, **get_paint_speed_config()}


@app.post("/api/operator/paint/portrait")
async def api_operator_paint_portrait(req: OperatorPaintPortraitRequest) -> dict[str, Any]:
    """Fast pure-local RX 7800 XT Vulkan portrait painter with zero-clipboard live Monitor 2 playback."""
    from backend.operator.portrait_painter import paint_portrait_local, push_image_to_mspaint
    from backend.operator.sd_refiner import is_local_sd_available

    if not is_local_sd_available():
        raise HTTPException(
            status_code=503,
            detail="Local Vulkan stable-diffusion.cpp binary or DreamShaperXL Turbo checkpoint not available.",
        )
    try:
        out_dir = Path("data/sim_reports/portraits_live")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_png = out_dir / f"portrait_{int(time.time())}.png"
        img, meta = await paint_portrait_local(
            req.subject,
            mode=req.mode,
            lighting=req.lighting,
            pose=req.pose,
            medium=req.medium,
            use_underpainting=req.use_underpainting,
            seed=req.seed,
            out_path=out_png,
        )
        shown = False
        if req.show_in_paint:
            shown = await asyncio.to_thread(
                push_image_to_mspaint,
                img,
                banner=f"PENELOPE PORTRAIT ({req.mode}) | {meta['total_s']:.2f}s | {req.subject[:48]}",
                speed=req.paint_speed,
                instant=req.instant,
            )
        return {
            "ok": True,
            "image_path": str(out_png.resolve()),
            "shown_in_paint": shown,
            "meta": meta,
        }
    except (ValueError, RuntimeError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


class PaintStudioCreateRequest(BaseModel):
    prompt: str
    style: str = "auto"  # auto | oil | portrait | photo | watercolor | charcoal | concept | anime
    aspect: str = "auto"  # auto | portrait | landscape | widescreen | square
    mode: str = "studio"  # turbo | studio | gallery
    lighting: str = "auto"
    seed: int | None = None
    show_on_monitor2: bool = True
    paint_speed: float | None = None
    instant: bool | None = None


class PaintStudioFileRequest(BaseModel):
    filename: str
    banner: str = ""
    speed: float | None = None
    instant: bool | None = None


@app.post("/api/paint/create")
async def api_paint_create(req: PaintStudioCreateRequest) -> dict[str, Any]:
    """Create any painting or picture 100% locally on RX 7800 XT Vulkan and stream to Monitor 2."""
    from backend.operator.paint_studio import paint_picture_local

    if not req.prompt.strip():
        raise HTTPException(status_code=400, detail="Please enter a painting or picture description.")
    try:
        return await paint_picture_local(
            req.prompt.strip(),
            style=req.style,
            aspect=req.aspect,
            mode=req.mode,
            lighting=req.lighting,
            seed=req.seed,
            show_on_monitor2=req.show_on_monitor2,
            paint_speed=req.paint_speed,
            instant=req.instant,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/paint/gallery")
async def api_paint_gallery(limit: int = 24) -> dict[str, Any]:
    from backend.operator.paint_studio import list_paint_gallery

    return {"items": list_paint_gallery(limit=limit)}


@app.get("/api/paint/image/{filename}")
async def api_paint_image(filename: str) -> FileResponse:
    from backend.operator.paint_studio import resolve_paint_image_file

    path = resolve_paint_image_file(filename)
    if path is None:
        raise HTTPException(status_code=404, detail="Painting image not found")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


@app.post("/api/paint/replay-monitor2")
async def api_paint_replay_monitor2(req: PaintStudioFileRequest) -> dict[str, Any]:
    """Replay any saved painting on Monitor 2 Live Paint Studio (zero clipboard, zero focus steal)."""
    from backend.operator.live_canvas import publish_live_paint_frame
    from backend.operator.paint_studio import resolve_paint_image_file

    path = resolve_paint_image_file(req.filename)
    if path is None:
        raise HTTPException(status_code=404, detail="Painting image not found")
    return await asyncio.to_thread(
        publish_live_paint_frame,
        path,
        banner=req.banner or f"PENELOPE REPLAY | {path.name}",
        speed=req.speed,
        instant=req.instant,
        ensure_window=True,
    )


@app.post("/api/paint/open-mspaint")
async def api_paint_open_mspaint(req: PaintStudioFileRequest) -> dict[str, Any]:
    """Open a saved painting file cleanly in Microsoft Paint via CLI path only (never touches clipboard)."""
    from backend.operator.live_canvas import open_in_mspaint_safely
    from backend.operator.paint_studio import resolve_paint_image_file

    path = resolve_paint_image_file(req.filename)
    if path is None:
        raise HTTPException(status_code=404, detail="Painting image not found")
    ok = await asyncio.to_thread(open_in_mspaint_safely, path)
    return {"ok": ok, "file": str(path.resolve())}


@app.post("/api/operator/ui-tars/install")
async def api_operator_install_uitars() -> dict[str, Any]:
    """Starts local LM Studio download of UI-TARS-1.5-7B (Q4_K_M + mmproj vision projector)."""
    return desktop_operator.start_uitars_install()


# ---------- Penelope CAD Studio (Local Prompt-to-3D/2D CAD) ----------


class CADGenerateRequest(BaseModel):
    prompt: str
    existing_code: str = ""
    project_id: str | None = None
    model_key: str = ""
    design_mode: str = "3d_solid"  # "3d_solid" | "3d_print" | "2d_drawing"
    quality: str = "standard"  # "draft" | "standard" | "ultra"
    use_vision_critic: bool = True
    engine_mode: str = "auto"  # "auto" | "ai_3d" | "brep_llm" | "presets"
    gen3d_provider: str = "auto_studio"
    gen3d_custom_url: str = ""
    hf_token: str = ""


class CADRunCodeRequest(BaseModel):
    code: str
    project_id: str | None = None
    title: str = "Custom CAD Model"
    prompt: str = ""


class CADUpdateParamsRequest(BaseModel):
    params: dict[str, float | int]


@app.get("/api/cad/kernel-status")
async def api_cad_kernel_status() -> dict[str, Any]:
    from backend.cad.brep import get_kernel_status
    return get_kernel_status()


@app.post("/api/cad/import")
async def api_cad_import(file: UploadFile = File(...)) -> dict[str, Any]:
    """Imports a .STEP/.STP (OpenCASCADE), .STL, or .OBJ file into Penelope CAD Studio."""
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Uploaded CAD file is empty.")
    try:
        return await cad_studio.import_uploaded_file(raw, file.filename or "upload.stl")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"CAD import failed: {exc}") from exc


@app.get("/api/cad/templates")
async def api_cad_templates() -> list[dict[str, str]]:
    return cad_studio.list_templates()


@app.get("/api/cad/projects")
async def api_cad_list_projects() -> list[dict[str, Any]]:
    return cad_studio.list_projects()


@app.get("/api/cad/projects/{project_id}")
async def api_cad_get_project(project_id: str) -> dict[str, Any]:
    try:
        return cad_studio.get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/cad/projects/{project_id}")
async def api_cad_delete_project(project_id: str) -> dict[str, Any]:
    return cad_studio.delete_project(project_id)


@app.post("/api/cad/templates/{template_id}")
async def api_cad_from_template(template_id: str) -> dict[str, Any]:
    try:
        return await cad_studio.build_from_template(template_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


class CADEnhancePromptRequest(BaseModel):
    prompt: str
    design_mode: str = "3d_solid"
    existing_code: str = ""
    model_key: str = ""


@app.post("/api/cad/enhance-prompt")
async def api_cad_enhance_prompt(req: CADEnhancePromptRequest) -> dict[str, Any]:
    """Converts a casual idea into a precision CAD Studio engineering specification using the local LLM."""
    try:
        return await cad_studio.enhance_prompt(
            prompt=req.prompt,
            design_mode=req.design_mode,
            existing_code=req.existing_code,
            model_key=req.model_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Prompt enhancement failed: {exc}") from exc


@app.post("/api/cad/generate")
async def api_cad_generate(req: CADGenerateRequest) -> dict[str, Any]:
    try:
        return await cad_studio.generate_from_prompt(
            prompt=req.prompt,
            existing_code=req.existing_code,
            project_id=req.project_id,
            model_key=req.model_key,
            design_mode=req.design_mode,
            quality=req.quality,
            use_vision_critic=req.use_vision_critic,
            engine_mode=req.engine_mode,
            web_access_enabled=bool(app_state.get("web_access_enabled", False)),
            gen3d_provider=req.gen3d_provider,
            gen3d_custom_url=req.gen3d_custom_url,
            hf_token=req.hf_token,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"CAD generation failed: {exc}") from exc


class CADVisualInspectRequest(BaseModel):
    auto_fix: bool = False


@app.get("/api/cad/projects/{project_id}/render-4view")
async def api_cad_render_4view(project_id: str) -> Response:
    """Returns the 960x720 4-angle PBR engineering inspection PNG for a CAD project."""
    try:
        png = await asyncio.to_thread(cad_studio.get_render_4view_bytes, project_id)
        return Response(
            content=png,
            media_type="image/png",
            headers={"Cache-Control": "no-store, max-age=0"},
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/cad/projects/{project_id}/visual-inspect")
async def api_cad_visual_inspect(project_id: str, req: CADVisualInspectRequest) -> dict[str, Any]:
    """Runs local gemma-4-12b visual inspection on a CAD model's 4-view render (and optionally auto-repairs defects)."""
    try:
        return await cad_studio.visual_inspect_project(project_id, auto_fix=req.auto_fix)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Visual inspection failed: {exc}") from exc


@app.get("/api/cad/gen3d/providers")
async def api_cad_gen3d_providers() -> list[dict[str, Any]]:
    """Lists available Open-Source Generative 3D AI mesh backends (Hunyuan3D-2, TRELLIS, Local/Colab GPU)."""
    return cad_studio.list_gen3d_providers()


@app.get("/api/cad/projects/{project_id}/ref-image")
async def api_cad_ref_image(project_id: str) -> Response:
    """Returns the FLUX studio reference image saved alongside an AI-sculpted 3D CAD project."""
    try:
        png = await asyncio.to_thread(cad_studio.get_ref_image_bytes, project_id)
        return Response(
            content=png,
            media_type="image/png",
            headers={"Cache-Control": "no-store, max-age=0"},
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/cad/gen3d/generate")
async def api_cad_gen3d_generate(
    prompt: str = Form(""),
    provider: str = Form("auto_studio"),
    custom_url: str = Form(""),
    target_length_mm: float = Form(160.0),
    with_texture: bool = Form(True),
    hf_token: str = Form(""),
    image: UploadFile | None = File(None),
) -> dict[str, Any]:
    """Generates a sculpted 3D mesh (.GLB/.STL/.STEP) via open-source Generative 3D AI and imports it into CAD Studio."""
    img_bytes = await image.read() if image is not None else None
    img_name = image.filename if (image is not None and image.filename) else "reference.png"
    try:
        return await cad_studio.generate_from_open_source_3d(
            provider_id=provider,
            prompt=prompt,
            image_bytes=img_bytes or None,
            image_filename=img_name,
            custom_url=custom_url,
            target_length_mm=target_length_mm,
            with_texture=with_texture,
            web_access_enabled=bool(app_state.get("web_access_enabled", False)),
            hf_token=hf_token,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Generative 3D failed: {exc}") from exc


@app.post("/api/cad/run-code")
async def api_cad_run_code(req: CADRunCodeRequest) -> dict[str, Any]:
    try:
        return await cad_studio.run_code(
            code=req.code,
            project_id=req.project_id,
            title=req.title,
            prompt=req.prompt,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"CAD script error: {exc}") from exc


@app.post("/api/cad/projects/{project_id}/params")
async def api_cad_update_params(project_id: str, req: CADUpdateParamsRequest) -> dict[str, Any]:
    try:
        return await cad_studio.update_parameters(project_id, req.params)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Parameter update failed: {exc}") from exc


class CADDirectOpRequest(BaseModel):
    op: str
    factor: float | None = None
    axis: str | None = None
    radius: float | None = None
    length: float | None = None
    thickness: float | None = None
    open_face: str | None = None
    count: int | None = None
    dx: float | None = None
    dy: float | None = None
    dz: float | None = None


@app.get("/api/cad/materials")
async def api_cad_materials() -> list[dict[str, Any]]:
    return cad_studio.list_materials()


@app.post("/api/cad/projects/{project_id}/op")
async def api_cad_direct_op(project_id: str, req: CADDirectOpRequest) -> dict[str, Any]:
    """Applies an instant parametric Direct Modeling operation (fillet, chamfer, shell, scale, mirror, pattern)."""
    try:
        return await cad_studio.apply_direct_op(
            project_id,
            op=req.op,
            params=req.model_dump(exclude_none=True),
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Direct operation failed: {exc}") from exc


class CADSketchTo3DRequest(BaseModel):
    title: str = "2D Sketch Extrusion"
    plane: str = "XY"  # "XY" | "XZ" | "YZ"
    operation: str = "extrude"  # "extrude" | "revolve"
    depth: float = 16.0
    bevel: float = 0.0
    shapes: list[dict[str, Any]]


@app.post("/api/cad/sketch-to-3d")
async def api_cad_sketch_to_3d(req: CADSketchTo3DRequest) -> dict[str, Any]:
    """Compiles an interactive 2D parametric sketch directly into a watertight OpenCASCADE 3D solid."""
    try:
        return await cad_studio.build_from_sketch(
            title=req.title,
            plane=req.plane,
            operation=req.operation,
            depth=req.depth,
            bevel=req.bevel,
            shapes=req.shapes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Sketch-to-3D failed: {exc}") from exc


@app.post("/api/cad/projects/{project_id}/restore/{version}")
async def api_cad_restore_version(project_id: str, version: int) -> dict[str, Any]:
    try:
        return await cad_studio.restore_version(project_id, version)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Restore failed: {exc}") from exc


class CadOpenSCADGenerateRequest(BaseModel):
    prompt: str
    project_id: str | None = None
    model_key: str = ""
    max_rounds: int = 3
    target_score: int = 84
    open_in_gui: bool = False


class CadOpenSCADTrainRequest(BaseModel):
    tiers: list[int] | None = None
    model_key: str = ""
    max_rounds_per_tier: int = 3
    target_score: int = 84


@app.get("/api/cad/openscad/library")
async def api_cad_openscad_library() -> dict[str, Any]:
    from backend.cad.openscad_engine import OPENSCAD_CURRICULUM, OpenSCADSkillLibrary, find_openscad_cli
    lib = OpenSCADSkillLibrary()
    return {
        "installed": bool(find_openscad_cli()),
        "cli_path": find_openscad_cli(),
        "learned_skills": lib.list_entries(),
        "curriculum": OPENSCAD_CURRICULUM,
    }


@app.post("/api/cad/openscad/generate")
async def api_cad_openscad_generate(req: CadOpenSCADGenerateRequest) -> dict[str, Any]:
    try:
        return await cad_studio.generate_openscad_project(
            prompt=req.prompt,
            project_id=req.project_id,
            model_key=req.model_key,
            max_rounds=req.max_rounds,
            target_score=req.target_score,
            open_in_gui=req.open_in_gui,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/cad/openscad/train")
async def api_cad_openscad_train(req: CadOpenSCADTrainRequest) -> dict[str, Any]:
    try:
        return await cad_studio.train_openscad_curriculum(
            tiers=req.tiers,
            model_key=req.model_key,
            max_rounds_per_tier=req.max_rounds_per_tier,
            target_score=req.target_score,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/cad/desktop-apps")
async def api_cad_desktop_apps() -> dict[str, Any]:
    return {"apps": cad_studio.detect_desktop_cad_apps()}


class CadOpenInAppRequest(BaseModel):
    app_id: str


@app.post("/api/cad/projects/{project_id}/open-in-app")
async def api_cad_open_in_app(project_id: str, req: CadOpenInAppRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(cad_studio.open_project_in_desktop_app, project_id, req.app_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Could not launch desktop CAD app: {exc}") from exc


class CadAttachFeatureRequest(BaseModel):
    feature_type: str = "tow_hook"
    x: float = 0.0
    y: float = 0.0
    z: float = 15.0
    nx: float = 1.0
    ny: float = 0.0
    nz: float = 0.0
    size_mm: float = 12.0
    protrusion_mm: float = 12.0
    material: str = "paint_red"


@app.post("/api/cad/projects/{project_id}/attach-feature")
async def api_cad_attach_feature(project_id: str, req: CadAttachFeatureRequest) -> dict[str, Any]:
    try:
        return await cad_studio.attach_feature(
            project_id=project_id,
            feature_type=req.feature_type,
            x=req.x,
            y=req.y,
            z=req.z,
            nx=req.nx,
            ny=req.ny,
            nz=req.nz,
            size_mm=req.size_mm,
            protrusion_mm=req.protrusion_mm,
            material=req.material,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Attach feature failed: {exc}") from exc


@app.get("/api/cad/projects/{project_id}/export/{fmt}")
async def api_cad_export(project_id: str, fmt: str) -> Response:
    try:
        data, mime, filename = cad_studio.get_export_file(project_id, fmt)
        return Response(
            content=data,
            media_type=mime,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store, max-age=0",
            },
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------- Unified Shop Hub (ShopCam, OneHome Mom/Dad, ShopDog) & App Cleanup ----------


class ShopDogChatRequest(BaseModel):
    message: str
    mode: str = "smart"


class AppCleanupActionRequest(BaseModel):
    app_id: str
    action: str  # archive | delete | open_folder | launch_skydive | stop_skydive


@app.get("/api/hub/shop/status")
async def api_hub_shop_status() -> dict[str, Any]:
    return await hub_service.get_shop_hub_status()


@app.get("/api/hub/shop/camera/{cam_id}")
async def api_hub_shop_camera(cam_id: str) -> FileResponse:
    path = hub_service.get_camera_image_path(cam_id)
    if path is None:
        raise HTTPException(status_code=404, detail=f"Camera snapshot not found: {cam_id}")
    return FileResponse(str(path), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/api/hub/shop/shopdog/chat")
async def api_hub_shopdog_chat(req: ShopDogChatRequest) -> dict[str, Any]:
    try:
        return await hub_service.send_shopdog_chat(req.message, req.mode)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/hub/shop/shopdog/restart")
async def api_hub_shopdog_restart() -> dict[str, Any]:
    return await hub_service.restart_shopdog_remote()


@app.get("/api/hub/apps/inventory")
async def api_hub_apps_inventory() -> dict[str, Any]:
    return await hub_service.get_apps_inventory()


@app.post("/api/hub/apps/action")
async def api_hub_apps_action(req: AppCleanupActionRequest) -> dict[str, Any]:
    try:
        return await hub_service.perform_app_action(req.app_id, req.action)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ---------- Audit Log ----------


@app.get("/api/audit")
async def get_audit_log(limit: int = 50) -> list[dict[str, Any]]:
    return db.list_audit_log(limit=limit)


# ---------- Static Frontend Serving (Single-Server Desktop Mode) ----------


if FRONTEND_DIST_DIR.exists():
    assets_dir = FRONTEND_DIST_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str) -> FileResponse:
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API route not found")
        candidate = FRONTEND_DIST_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(FRONTEND_DIST_DIR / "index.html"))
