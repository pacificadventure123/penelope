from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from backend.db import Database, new_id
from backend.google_workspace import tools as gtools
from backend.google_workspace.auth import GoogleAuthManager
from backend.memory.store import MemoryStore
from backend.rag.retriever import HybridRetriever
from backend.tools import filesystem, shell, web
from backend.videos import service as video_service

READONLY_TOOLS = {
    "list_directory",
    "read_file",
    "search_text",
    "search_knowledge",
    "recall_memory",
    "save_memory",
    "gmail_search",
    "gmail_read",
    "gdrive_search",
    "gdrive_read",
    "gdrive_audit_penelope_folder",
    "gcalendar_list_events",
}
APPROVAL_TOOLS = {
    "write_file",
    "edit_file",
    "run_powershell",
    "gmail_create_draft",
    "gmail_send_email",
    "gdrive_save_to_penelope_folder",
    "gcalendar_create_event",
}
WEB_TOOLS = {"web_search", "fetch_url", "video_search"}


@dataclass
class PendingApproval:
    approval_id: str
    conversation_id: str
    tool_name: str
    arguments: dict[str, Any]
    preview: str
    event: asyncio.Event = field(default_factory=asyncio.Event)
    approved: bool = False


class ApprovalManager:
    """Tracks live mid-stream approval prompts waiting on the user's Approve/Deny click."""

    def __init__(self) -> None:
        self._pending: dict[str, PendingApproval] = {}

    def create(
        self,
        *,
        conversation_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        preview: str,
    ) -> PendingApproval:
        aid = new_id("appr")
        item = PendingApproval(
            approval_id=aid,
            conversation_id=conversation_id,
            tool_name=tool_name,
            arguments=arguments,
            preview=preview,
        )
        self._pending[aid] = item
        return item

    def resolve(self, approval_id: str, approved: bool) -> bool:
        item = self._pending.get(approval_id)
        if not item:
            return False
        item.approved = approved
        item.event.set()
        return True

    def pop(self, approval_id: str) -> None:
        self._pending.pop(approval_id, None)


def get_tool_schemas(
    *,
    web_enabled: bool,
    has_allowed_folders: bool,
    unrestricted: bool,
    google_enabled: bool = False,
) -> list[dict[str, Any]]:
    """Returns OpenAI-compatible tool schemas visible to the local model."""
    tools: list[dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": "search_knowledge",
                "description": "Search the user's indexed local knowledge base (documents, PDFs, notes, code).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search query"},
                        "top_k": {"type": "integer", "description": "Number of chunks to return (default 5)"},
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "recall_memory",
                "description": "Recall saved personal memories, preferences, or project notes about the user.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Topic to recall"},
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "save_memory",
                "description": "Save an important preference, fact, or project note to local personal memory.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "content": {"type": "string", "description": "Concise fact or preference to remember"},
                        "category": {
                            "type": "string",
                            "enum": ["preference", "fact", "project", "note"],
                        },
                    },
                    "required": ["content"],
                },
            },
        },
    ]

    if has_allowed_folders or unrestricted:
        tools.extend(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "list_directory",
                        "description": "List files and folders inside an allowed local directory.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string", "description": "Absolute directory path"},
                            },
                            "required": ["path"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "read_file",
                        "description": "Read lines from a local text/code file inside an allowed folder.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string", "description": "Absolute file path"},
                                "start_line": {"type": "integer", "description": "1-based start line"},
                                "end_line": {"type": "integer", "description": "1-based end line"},
                            },
                            "required": ["path"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "search_text",
                        "description": "Search for a text substring across files in an allowed local directory.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "directory": {"type": "string", "description": "Directory to search"},
                                "query": {"type": "string", "description": "Text to find"},
                            },
                            "required": ["directory", "query"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "write_file",
                        "description": "Create or overwrite a local file (requires user approval with diff preview).",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string", "description": "Absolute file path"},
                                "content": {"type": "string", "description": "Full file content to write"},
                            },
                            "required": ["path", "content"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "edit_file",
                        "description": "Replace an exact snippet in a local file (requires user approval with diff preview).",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string", "description": "Absolute file path"},
                                "old_text": {"type": "string", "description": "Exact existing snippet"},
                                "new_text": {"type": "string", "description": "Replacement text"},
                            },
                            "required": ["path", "old_text", "new_text"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "run_powershell",
                        "description": "Run a Windows PowerShell command locally (always requires explicit user approval).",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "command": {"type": "string", "description": "PowerShell command to execute"},
                                "cwd": {"type": "string", "description": "Optional working directory"},
                            },
                            "required": ["command"],
                        },
                    },
                },
            ]
        )

    if web_enabled:
        tools.extend(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "web_search",
                        "description": "Search the public web locally (only available because the user enabled Web Access).",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "query": {"type": "string", "description": "Search query"},
                            },
                            "required": ["query"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "fetch_url",
                        "description": "Fetch and read clean text from an HTTP/HTTPS web page (only available when Web Access is ON).",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "url": {"type": "string", "description": "URL to fetch"},
                            },
                            "required": ["url"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "video_search",
                        "description": "Search YouTube and online videos (only available when Web Access is ON).",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "query": {"type": "string", "description": "Video search query"},
                                "max_results": {"type": "integer", "description": "Number of videos (default 6)"},
                            },
                            "required": ["query"],
                        },
                    },
                },
            ]
        )

    if google_enabled:
        tools.extend(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "gmail_search",
                        "description": "Search the user's Gmail inbox using Gmail search syntax (e.g., 'is:unread', 'from:alice', 'newer_than:7d').",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "query": {"type": "string", "description": "Gmail search query"},
                                "max_results": {"type": "integer", "description": "Max messages to return (default 10)"},
                            },
                            "required": ["query"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gmail_read",
                        "description": "Read the full headers and body of a specific Gmail message by ID.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "message_id": {"type": "string", "description": "Gmail message ID from gmail_search"},
                            },
                            "required": ["message_id"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gmail_create_draft",
                        "description": "Create a Gmail draft (requires user approval with email preview).",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "to": {"type": "string", "description": "Recipient email address"},
                                "subject": {"type": "string", "description": "Email subject"},
                                "body": {"type": "string", "description": "Plain-text email body"},
                            },
                            "required": ["to", "subject", "body"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gmail_send_email",
                        "description": "Send an email from the user's Gmail account (ALWAYS requires user approval with full preview).",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "to": {"type": "string", "description": "Recipient email address"},
                                "subject": {"type": "string", "description": "Email subject"},
                                "body": {"type": "string", "description": "Plain-text email body"},
                            },
                            "required": ["to", "subject", "body"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gdrive_search",
                        "description": "Search or list files and folders in the user's Google Drive.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "query": {"type": "string", "description": "File name or keyword (empty string lists recent files)"},
                                "max_results": {"type": "integer", "description": "Max files to return (default 12)"},
                            },
                            "required": ["query"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gdrive_read",
                        "description": "Read the text contents of a Google Doc, Sheet, Slides, PDF, text file, or list a folder in Google Drive by file_id.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "file_id": {"type": "string", "description": "Google Drive file ID from gdrive_search"},
                            },
                            "required": ["file_id"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gdrive_save_to_penelope_folder",
                        "description": "Save or update a note/file strictly inside the user's private 'Penelope' Google Drive folder (requires user approval).",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "filename": {"type": "string", "description": "File name (e.g., notes.md or summary.txt)"},
                                "content": {"type": "string", "description": "Text or Markdown content to save"},
                            },
                            "required": ["filename", "content"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gdrive_audit_penelope_folder",
                        "description": "Verify that the user's private 'Penelope' Google Drive folder is owner-only with zero shared or public permissions.",
                        "parameters": {
                            "type": "object",
                            "properties": {},
                            "required": [],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gcalendar_list_events",
                        "description": "List upcoming events from the user's primary Google Calendar.",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "days_ahead": {"type": "integer", "description": "How many days ahead to check (default 7)"},
                                "query": {"type": "string", "description": "Optional text filter"},
                            },
                            "required": [],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "gcalendar_create_event",
                        "description": "Create an event on the user's primary Google Calendar (requires user approval).",
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "summary": {"type": "string", "description": "Event title"},
                                "start_iso": {"type": "string", "description": "Start ISO-8601 datetime with timezone (e.g. 2026-12-15T10:00:00-07:00)"},
                                "end_iso": {"type": "string", "description": "End ISO-8601 datetime with timezone"},
                                "description": {"type": "string", "description": "Optional description"},
                                "location": {"type": "string", "description": "Optional location"},
                            },
                            "required": ["summary", "start_iso", "end_iso"],
                        },
                    },
                },
            ]
        )

    return tools


class ToolExecutor:
    """Builds previews, enforces permissions, logs audit entries, and executes local tools."""

    def __init__(
        self,
        db: Database,
        retriever: HybridRetriever,
        memory: MemoryStore,
        approvals: ApprovalManager,
        google_auth: GoogleAuthManager | None = None,
    ) -> None:
        self.db = db
        self.retriever = retriever
        self.memory = memory
        self.approvals = approvals
        self.google_auth = google_auth

    def needs_approval(self, tool_name: str, settings: dict[str, Any]) -> bool:
        if tool_name in APPROVAL_TOOLS:
            return True
        if tool_name in READONLY_TOOLS:
            return not bool(settings.get("auto_approve_readonly", True))
        if tool_name in WEB_TOOLS:
            return False  # Already explicitly gated by top-bar Web toggle
        return True

    def build_preview(
        self, tool_name: str, arguments: dict[str, Any], settings: dict[str, Any]
    ) -> str:
        try:
            if tool_name == "write_file":
                return filesystem.build_write_diff(
                    str(arguments.get("path", "")),
                    str(arguments.get("content", "")),
                    settings,
                )
            if tool_name == "edit_file":
                diff, err = filesystem.build_edit_diff(
                    str(arguments.get("path", "")),
                    str(arguments.get("old_text", "")),
                    str(arguments.get("new_text", "")),
                    settings,
                )
                return f"Preview warning: {err}" if err else diff
            if tool_name == "run_powershell":
                cwd = arguments.get("cwd") or "(default workspace)"
                return f"Working Directory: {cwd}\nPS> {arguments.get('command', '')}"
            if tool_name in {"gmail_send_email", "gmail_create_draft"}:
                action = "SEND EMAIL" if tool_name == "gmail_send_email" else "CREATE GMAIL DRAFT"
                return (
                    f"[{action}]\n"
                    f"To:      {arguments.get('to', '')}\n"
                    f"Subject: {arguments.get('subject', '')}\n"
                    f"{'─' * 40}\n"
                    f"{arguments.get('body', '')}"
                )
            if tool_name == "gdrive_save_to_penelope_folder":
                return (
                    f"[SAVE TO PRIVATE PENELOPE DRIVE FOLDER]\n"
                    f"Folder ID: {settings.get('penelope_drive_folder_id', '(auto)')}\n"
                    f"Filename:  {arguments.get('filename', '')}\n"
                    f"{'─' * 40}\n"
                    f"{str(arguments.get('content', ''))[:4000]}"
                )
            if tool_name == "gcalendar_create_event":
                return (
                    f"[CREATE CALENDAR EVENT]\n"
                    f"Summary:     {arguments.get('summary', '')}\n"
                    f"Start:       {arguments.get('start_iso', '')}\n"
                    f"End:         {arguments.get('end_iso', '')}\n"
                    f"Location:    {arguments.get('location', '(none)')}\n"
                    f"Description: {arguments.get('description', '(none)')}"
                )
            return str(arguments)
        except Exception as exc:
            return f"Preview error: {exc}"

    async def execute(
        self,
        *,
        tool_name: str,
        arguments: dict[str, Any],
        settings: dict[str, Any],
        web_enabled: bool,
    ) -> str:
        try:
            if tool_name == "search_knowledge":
                hits = await self.retriever.search(
                    str(arguments.get("query", "")),
                    top_k=int(arguments.get("top_k") or settings.get("rag_top_k", 5)),
                )
                if not hits:
                    return "No matching documents found in the local knowledge base."
                lines = []
                for idx, h in enumerate(hits, start=1):
                    lines.append(
                        f"[{idx}] {h['file_path']} (chunk {h['chunk_index']})\n{h['content']}"
                    )
                return "\n\n---\n\n".join(lines)

            if tool_name == "recall_memory":
                mems = await self.memory.recall(str(arguments.get("query", "")), limit=8)
                if not mems:
                    return "No matching personal memories saved yet."
                return "\n".join(f"- [{m['category']}] {m['content']}" for m in mems)

            if tool_name == "save_memory":
                saved = await self.memory.add_memory(
                    str(arguments.get("content", "")),
                    category=str(arguments.get("category") or "fact"),
                    source="assistant",
                )
                return f"Saved to local memory ({saved['category']}): {saved['content']}"

            if tool_name == "list_directory":
                return filesystem.list_directory(str(arguments.get("path", "")), settings)

            if tool_name == "read_file":
                return filesystem.read_file_content(
                    str(arguments.get("path", "")),
                    settings,
                    start_line=int(arguments.get("start_line") or 1),
                    end_line=arguments.get("end_line"),
                )

            if tool_name == "search_text":
                return filesystem.search_text(
                    str(arguments.get("directory", "")),
                    str(arguments.get("query", "")),
                    settings,
                )

            if tool_name == "write_file":
                return filesystem.write_file_content(
                    str(arguments.get("path", "")),
                    str(arguments.get("content", "")),
                    settings,
                )

            if tool_name == "edit_file":
                return filesystem.edit_file_content(
                    str(arguments.get("path", "")),
                    str(arguments.get("old_text", "")),
                    str(arguments.get("new_text", "")),
                    settings,
                )

            if tool_name == "run_powershell":
                return await shell.run_powershell(
                    str(arguments.get("command", "")),
                    settings,
                    cwd=arguments.get("cwd"),
                )

            if tool_name == "web_search":
                return await web.web_search(
                    str(arguments.get("query", "")),
                    web_enabled=web_enabled,
                    settings=settings,
                )

            if tool_name == "fetch_url":
                return await web.fetch_url(
                    str(arguments.get("url", "")), web_enabled=web_enabled
                )

            if tool_name == "video_search":
                if not web_enabled:
                    return "Web access is OFF. Enable Web: ON in the top bar to search online videos."
                vids = await video_service.search_videos(
                    str(arguments.get("query", "")),
                    source="all",
                    limit=int(arguments.get("max_results") or 6),
                )
                if not vids:
                    return f"No online videos found for '{arguments.get('query', '')}'."
                return "\n\n".join(
                    f"- **{v['title']}** ({v.get('duration', '')}) — {v.get('channel', '')}\n  {v['url']}"
                    for v in vids
                )

            if tool_name.startswith(("gmail_", "gdrive_", "gcalendar_")):
                if not self.google_auth:
                    return "Error: Google Workspace integration is not initialized."
                if tool_name == "gmail_search":
                    return await gtools.gmail_search(
                        self.google_auth,
                        query=str(arguments.get("query") or "in:inbox"),
                        max_results=int(arguments.get("max_results") or 10),
                    )
                if tool_name == "gmail_read":
                    return await gtools.gmail_read(
                        self.google_auth, message_id=str(arguments.get("message_id") or "")
                    )
                if tool_name == "gmail_create_draft":
                    return await gtools.gmail_create_draft(
                        self.google_auth,
                        to=str(arguments.get("to") or ""),
                        subject=str(arguments.get("subject") or ""),
                        body=str(arguments.get("body") or ""),
                    )
                if tool_name == "gmail_send_email":
                    return await gtools.gmail_send_email(
                        self.google_auth,
                        to=str(arguments.get("to") or ""),
                        subject=str(arguments.get("subject") or ""),
                        body=str(arguments.get("body") or ""),
                    )
                if tool_name == "gdrive_search":
                    return await gtools.gdrive_search(
                        self.google_auth,
                        query=str(arguments.get("query") or ""),
                        max_results=int(arguments.get("max_results") or 12),
                        penelope_folder_id=str(settings.get("penelope_drive_folder_id") or ""),
                        restrict_to_penelope_folder=bool(
                            settings.get("restrict_drive_to_penelope_folder", True)
                        ),
                    )
                if tool_name == "gdrive_read":
                    return await gtools.gdrive_read(
                        self.google_auth,
                        file_id=str(arguments.get("file_id") or ""),
                        penelope_folder_id=str(settings.get("penelope_drive_folder_id") or ""),
                        restrict_to_penelope_folder=bool(
                            settings.get("restrict_drive_to_penelope_folder", True)
                        ),
                    )
                if tool_name == "gdrive_save_to_penelope_folder":
                    return await gtools.gdrive_save_to_penelope_folder(
                        self.google_auth,
                        penelope_folder_id=str(settings.get("penelope_drive_folder_id") or ""),
                        filename=str(arguments.get("filename") or ""),
                        content=str(arguments.get("content") or ""),
                    )
                if tool_name == "gdrive_audit_penelope_folder":
                    audit = await gtools.gdrive_ensure_and_audit_penelope_folder(
                        self.google_auth,
                        folder_id=str(settings.get("penelope_drive_folder_id") or ""),
                        folder_name=str(settings.get("penelope_drive_folder_name") or "Penelope"),
                    )
                    status_lbl = (
                        "PRIVATE (owner-only, zero shared permissions)"
                        if audit["is_private"]
                        else f"WARNING: Found non-owner permissions ({audit['non_owner_permissions']}) or shared files ({audit['shared_children']})"
                    )
                    return (
                        f"Penelope Drive Folder: {audit['folder_name']} (ID: {audit['folder_id']})\n"
                        f"Link: {audit['web_link']}\n"
                        f"Files inside: {audit['file_count']}\n"
                        f"Privacy Audit: {status_lbl}"
                    )
                if tool_name == "gcalendar_list_events":
                    return await gtools.gcalendar_list_events(
                        self.google_auth,
                        days_ahead=int(arguments.get("days_ahead") or 7),
                        query=str(arguments.get("query") or ""),
                    )
                if tool_name == "gcalendar_create_event":
                    return await gtools.gcalendar_create_event(
                        self.google_auth,
                        summary=str(arguments.get("summary") or ""),
                        start_iso=str(arguments.get("start_iso") or ""),
                        end_iso=str(arguments.get("end_iso") or ""),
                        description=str(arguments.get("description") or ""),
                        location=str(arguments.get("location") or ""),
                    )

            return f"Error: Unknown tool '{tool_name}'."
        except Exception as exc:
            return f"Tool error ({tool_name}): {exc}"
