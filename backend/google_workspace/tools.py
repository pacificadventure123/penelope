from __future__ import annotations

import asyncio
import base64
import io
import re
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any

from bs4 import BeautifulSoup
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload
from pypdf import PdfReader

from backend.google_workspace.auth import GoogleAuthManager


def _decode_b64url(data: str) -> bytes:
    padded = data + "=" * ((4 - len(data) % 4) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _extract_email_body(payload: dict[str, Any]) -> tuple[str, list[str]]:
    """Extracts readable plain text (or stripped HTML) and attachment filenames from a Gmail payload."""
    plain_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[str] = []

    def _walk(part: dict[str, Any]) -> None:
        mime = str(part.get("mimeType") or "")
        filename = str(part.get("filename") or "").strip()
        if filename:
            attachments.append(filename)

        body = part.get("body") or {}
        data = body.get("data")
        if data:
            try:
                text = _decode_b64url(data).decode("utf-8", errors="replace")
            except Exception:
                text = ""
            if mime == "text/plain":
                plain_parts.append(text)
            elif mime == "text/html":
                html_parts.append(text)

        for child in part.get("parts") or []:
            _walk(child)

    _walk(payload)

    if plain_parts:
        return "\n".join(plain_parts).strip(), attachments
    if html_parts:
        soup = BeautifulSoup("\n".join(html_parts), "html.parser")
        for tag in soup(["script", "style"]):
            tag.decompose()
        cleaned = re.sub(r"\n{3,}", "\n\n", soup.get_text("\n", strip=True))
        return cleaned.strip(), attachments
    return "(No readable text body)", attachments


# ---------- Gmail Tools ----------


async def gmail_search(
    auth: GoogleAuthManager, query: str = "in:inbox", max_results: int = 10
) -> str:
    def _run() -> str:
        creds = auth.get_credentials()
        svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
        res = (
            svc.users()
            .messages()
            .list(userId="me", q=query, maxResults=max(1, min(int(max_results), 25)))
            .execute()
        )
        msgs = res.get("messages") or []
        if not msgs:
            return f"No Gmail messages found matching '{query}'."

        lines = [f"Found {len(msgs)} Gmail message(s) for '{query}':"]
        for m in msgs:
            meta = (
                svc.users()
                .messages()
                .get(
                    userId="me",
                    id=m["id"],
                    format="metadata",
                    metadataHeaders=["From", "Subject", "Date"],
                )
                .execute()
            )
            headers = {
                h["name"].lower(): h["value"]
                for h in (meta.get("payload") or {}).get("headers") or []
            }
            snippet = (meta.get("snippet") or "").strip()
            lines.append(
                f"- ID: {m['id']}\n"
                f"  From: {headers.get('from', '(unknown)')}\n"
                f"  Date: {headers.get('date', '')}\n"
                f"  Subject: {headers.get('subject', '(no subject)')}\n"
                f"  Snippet: {snippet[:180]}"
            )
        return "\n".join(lines)

    return await asyncio.to_thread(_run)


async def gmail_read(auth: GoogleAuthManager, message_id: str, max_chars: int = 8000) -> str:
    def _run() -> str:
        creds = auth.get_credentials()
        svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
        msg = svc.users().messages().get(userId="me", id=message_id.strip(), format="full").execute()
        payload = msg.get("payload") or {}
        headers = {h["name"].lower(): h["value"] for h in payload.get("headers") or []}
        body, attachments = _extract_email_body(payload)
        att_str = f"\nAttachments: {', '.join(attachments)}" if attachments else ""
        return (
            f"Message ID: {msg.get('id')}\n"
            f"From: {headers.get('from', '')}\n"
            f"To: {headers.get('to', '')}\n"
            f"Date: {headers.get('date', '')}\n"
            f"Subject: {headers.get('subject', '(no subject)')}"
            f"{att_str}\n\n"
            f"{body[:max_chars]}"
        )

    return await asyncio.to_thread(_run)


def _build_rfc2822(to: str, subject: str, body: str) -> str:
    em = EmailMessage()
    em["To"] = to.strip()
    em["Subject"] = subject.strip()
    em.set_content(body)
    return base64.urlsafe_b64encode(em.as_bytes()).decode("ascii")


async def gmail_create_draft(
    auth: GoogleAuthManager, to: str, subject: str, body: str
) -> str:
    def _run() -> str:
        creds = auth.get_credentials()
        svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
        raw = _build_rfc2822(to, subject, body)
        draft = (
            svc.users()
            .drafts()
            .create(userId="me", body={"message": {"raw": raw}})
            .execute()
        )
        return f"Created Gmail draft (ID: {draft.get('id')}) to {to} with subject '{subject}'."

    return await asyncio.to_thread(_run)


async def gmail_send_email(
    auth: GoogleAuthManager, to: str, subject: str, body: str
) -> str:
    def _run() -> str:
        creds = auth.get_credentials()
        svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
        raw = _build_rfc2822(to, subject, body)
        sent = svc.users().messages().send(userId="me", body={"raw": raw}).execute()
        return f"Sent email (ID: {sent.get('id')}) to {to} with subject '{subject}'."

    return await asyncio.to_thread(_run)


# ---------- Google Drive Tools (Private Penelope Folder Sandbox) ----------


def _is_inside_folder(svc: Any, file_id: str, root_folder_id: str, max_depth: int = 8) -> bool:
    """Walks parent folders up to verify `file_id` is inside `root_folder_id`."""
    if file_id == root_folder_id:
        return True
    frontier = [file_id]
    visited: set[str] = set()
    for _ in range(max_depth):
        next_frontier: list[str] = []
        for cur in frontier:
            if cur in visited:
                continue
            visited.add(cur)
            meta = svc.files().get(fileId=cur, fields="id, parents").execute()
            parents = meta.get("parents") or []
            if root_folder_id in parents:
                return True
            next_frontier.extend(parents)
        if not next_frontier:
            break
        frontier = next_frontier
    return False


async def gdrive_ensure_and_audit_penelope_folder(
    auth: GoogleAuthManager,
    folder_id: str = "",
    folder_name: str = "Penelope",
) -> dict[str, Any]:
    """
    Verifies (or creates) Penelope's dedicated Google Drive folder and audits its
    permissions to guarantee it is strictly private (owner-only, zero sharing).
    """

    def _run() -> dict[str, Any]:
        creds = auth.get_credentials()
        svc = build("drive", "v3", credentials=creds, cache_discovery=False)
        fid = folder_id.strip()
        folder_meta: dict[str, Any] | None = None

        if fid:
            try:
                m = (
                    svc.files()
                    .get(
                        fileId=fid,
                        fields="id, name, trashed, webViewLink, permissions(id, type, role, emailAddress)",
                    )
                    .execute()
                )
                if not m.get("trashed"):
                    folder_meta = m
            except Exception:
                folder_meta = None

        if not folder_meta:
            safe_name = folder_name.replace("'", "\\'")
            found = (
                svc.files()
                .list(
                    q=(
                        f"name = '{safe_name}' and "
                        "mimeType = 'application/vnd.google-apps.folder' and "
                        "trashed = false and 'root' in parents"
                    ),
                    pageSize=1,
                    fields="files(id, name, webViewLink, permissions(id, type, role, emailAddress))",
                )
                .execute()
                .get("files")
                or []
            )
            if found:
                folder_meta = found[0]
            else:
                created = (
                    svc.files()
                    .create(
                        body={
                            "name": folder_name,
                            "mimeType": "application/vnd.google-apps.folder",
                            "description": "Private folder exclusively for Penelope Local AI Assistant.",
                        },
                        fields="id, name, webViewLink, permissions(id, type, role, emailAddress)",
                    )
                    .execute()
                )
                folder_meta = created

        perms = folder_meta.get("permissions") or []
        non_owner = [p for p in perms if p.get("role") != "owner"]
        is_private = len(non_owner) == 0

        # Also check immediate children for any accidental sharing
        children = (
            svc.files()
            .list(
                q=f"'{folder_meta['id']}' in parents and trashed = false",
                pageSize=50,
                fields="files(id, name, shared)",
            )
            .execute()
            .get("files")
            or []
        )
        shared_children = [c["name"] for c in children if c.get("shared")]

        return {
            "folder_id": folder_meta["id"],
            "folder_name": folder_meta.get("name") or folder_name,
            "web_link": folder_meta.get("webViewLink")
            or f"https://drive.google.com/drive/folders/{folder_meta['id']}",
            "is_private": is_private and len(shared_children) == 0,
            "owner_count": len([p for p in perms if p.get("role") == "owner"]),
            "non_owner_permissions": non_owner,
            "shared_children": shared_children,
            "file_count": len(children),
        }

    return await asyncio.to_thread(_run)


async def gdrive_search(
    auth: GoogleAuthManager,
    query: str = "",
    max_results: int = 12,
    *,
    penelope_folder_id: str = "",
    restrict_to_penelope_folder: bool = True,
) -> str:
    def _run() -> str:
        creds = auth.get_credentials()
        svc = build("drive", "v3", credentials=creds, cache_discovery=False)

        safe_q = query.strip().replace("'", "\\'")
        clauses = ["trashed = false"]
        if restrict_to_penelope_folder and penelope_folder_id.strip():
            clauses.append(f"'{penelope_folder_id.strip()}' in parents")
        if safe_q:
            clauses.append(f"(name contains '{safe_q}' or fullText contains '{safe_q}')")
        drive_q = " and ".join(clauses)

        res = (
            svc.files()
            .list(
                q=drive_q,
                pageSize=max(1, min(int(max_results), 30)),
                orderBy="modifiedTime desc",
                fields="files(id, name, mimeType, modifiedTime, size, webViewLink)",
            )
            .execute()
        )
        files = res.get("files") or []
        scope_note = (
            " (inside private Penelope folder)"
            if restrict_to_penelope_folder and penelope_folder_id.strip()
            else ""
        )
        if not files:
            return f"No Google Drive files found matching '{query}'{scope_note}."

        lines = [f"Found {len(files)} Google Drive item(s){scope_note}:"]
        for f in files:
            lines.append(
                f"- {f.get('name')} | ID: {f.get('id')} | Type: {f.get('mimeType')} | "
                f"Modified: {f.get('modifiedTime', '')[:16]}"
            )
        return "\n".join(lines)

    return await asyncio.to_thread(_run)


async def gdrive_read(
    auth: GoogleAuthManager,
    file_id: str,
    max_chars: int = 10000,
    *,
    penelope_folder_id: str = "",
    restrict_to_penelope_folder: bool = True,
) -> str:
    def _run() -> str:
        creds = auth.get_credentials()
        svc = build("drive", "v3", credentials=creds, cache_discovery=False)
        fid = file_id.strip()
        if restrict_to_penelope_folder and penelope_folder_id.strip():
            if not _is_inside_folder(svc, fid, penelope_folder_id.strip()):
                return (
                    "Access denied: Drive access is restricted to your private 'Penelope' folder. "
                    "Move the file into the Penelope folder or disable the Drive folder sandbox in Settings."
                )

        meta = (
            svc.files()
            .get(fileId=fid, fields="id, name, mimeType, size, webViewLink")
            .execute()
        )
        name = meta.get("name") or fid
        mime = meta.get("mimeType") or ""

        buf = io.BytesIO()
        if mime == "application/vnd.google-apps.document":
            req = svc.files().export_media(fileId=fid, mimeType="text/plain")
        elif mime == "application/vnd.google-apps.spreadsheet":
            req = svc.files().export_media(fileId=fid, mimeType="text/csv")
        elif mime == "application/vnd.google-apps.presentation":
            req = svc.files().export_media(fileId=fid, mimeType="text/plain")
        elif mime == "application/vnd.google-apps.folder":
            children = (
                svc.files()
                .list(
                    q=f"'{fid}' in parents and trashed = false",
                    pageSize=30,
                    fields="files(id, name, mimeType)",
                )
                .execute()
                .get("files")
                or []
            )
            listing = "\n".join(
                f"  - {c.get('name')} (ID: {c.get('id')}, {c.get('mimeType')})" for c in children
            )
            return f"Google Drive Folder: {name}\n{listing or '  (empty)'}"
        else:
            size = int(meta.get("size") or 0)
            if size > 15 * 1024 * 1024:
                return f"File '{name}' is too large to read directly ({size:,} bytes)."
            req = svc.files().get_media(fileId=fid)

        downloader = MediaIoBaseDownload(buf, req)
        done = False
        while not done:
            _, done = downloader.next_chunk()
        raw_bytes = buf.getvalue()

        if mime == "application/pdf" or name.lower().endswith(".pdf"):
            reader = PdfReader(io.BytesIO(raw_bytes))
            pages = [(p.extract_text() or "").strip() for p in reader.pages]
            text = "\n\n".join(p for p in pages if p)
        else:
            text = raw_bytes.decode("utf-8", errors="replace")

        return f"Google Drive File: {name} ({mime})\n\n{text[:max_chars]}"

    return await asyncio.to_thread(_run)


async def gdrive_save_to_penelope_folder(
    auth: GoogleAuthManager,
    penelope_folder_id: str,
    filename: str,
    content: str,
) -> str:
    """
    Creates or updates a text/Markdown file strictly inside Penelope's private Google Drive folder.
    """
    fid = penelope_folder_id.strip()
    if not fid:
        return "Error: No Penelope Drive folder ID configured. Verify it in Settings → Google Account."

    def _run() -> str:
        creds = auth.get_credentials()
        svc = build("drive", "v3", credentials=creds, cache_discovery=False)
        safe_name = filename.strip().replace("/", "_").replace("\\", "_")
        if not safe_name:
            return "Error: Filename cannot be empty."

        mime_type = "text/markdown" if safe_name.lower().endswith(".md") else "text/plain"
        media = MediaIoBaseUpload(
            io.BytesIO(content.encode("utf-8")),
            mimetype=mime_type,
            resumable=False,
        )

        escaped = safe_name.replace("'", "\\'")
        existing = (
            svc.files()
            .list(
                q=f"name = '{escaped}' and '{fid}' in parents and trashed = false",
                pageSize=1,
                fields="files(id, name, webViewLink)",
            )
            .execute()
            .get("files")
            or []
        )

        if existing:
            updated = (
                svc.files()
                .update(
                    fileId=existing[0]["id"],
                    media_body=media,
                    fields="id, name, webViewLink",
                )
                .execute()
            )
            return (
                f"Updated '{updated['name']}' inside your private Penelope Drive folder "
                f"(ID: {updated['id']}, Link: {updated.get('webViewLink', '')})."
            )

        created = (
            svc.files()
            .create(
                body={"name": safe_name, "parents": [fid]},
                media_body=media,
                fields="id, name, webViewLink",
            )
            .execute()
        )
        return (
            f"Saved '{created['name']}' inside your private Penelope Drive folder "
            f"(ID: {created['id']}, Link: {created.get('webViewLink', '')})."
        )

    return await asyncio.to_thread(_run)


# ---------- Google Calendar Tools ----------


async def gcalendar_list_events(
    auth: GoogleAuthManager, days_ahead: int = 7, query: str = "", max_results: int = 15
) -> str:
    def _run() -> str:
        creds = auth.get_credentials()
        svc = build("calendar", "v3", credentials=creds, cache_discovery=False)
        now = datetime.now(timezone.utc)
        time_min = now.isoformat()
        time_max = (now + timedelta(days=max(1, min(int(days_ahead), 90)))).isoformat()

        kwargs: dict[str, Any] = {
            "calendarId": "primary",
            "timeMin": time_min,
            "timeMax": time_max,
            "maxResults": max(1, min(int(max_results), 30)),
            "singleEvents": True,
            "orderBy": "startTime",
        }
        if query.strip():
            kwargs["q"] = query.strip()

        res = svc.events().list(**kwargs).execute()
        events = res.get("items") or []
        if not events:
            return f"No upcoming Google Calendar events found in the next {days_ahead} day(s)."

        lines = [f"Upcoming Google Calendar events (next {days_ahead} days):"]
        for ev in events:
            start = (ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or ""
            end = (ev.get("end") or {}).get("dateTime") or (ev.get("end") or {}).get("date") or ""
            loc = f" | Location: {ev['location']}" if ev.get("location") else ""
            lines.append(f"- {ev.get('summary', '(No title)')} | {start} → {end}{loc}")
        return "\n".join(lines)

    return await asyncio.to_thread(_run)


async def gcalendar_create_event(
    auth: GoogleAuthManager,
    summary: str,
    start_iso: str,
    end_iso: str,
    description: str = "",
    location: str = "",
) -> str:
    def _run() -> str:
        creds = auth.get_credentials()
        svc = build("calendar", "v3", credentials=creds, cache_discovery=False)
        body: dict[str, Any] = {
            "summary": summary.strip(),
            "start": {"dateTime": start_iso.strip()},
            "end": {"dateTime": end_iso.strip()},
        }
        if description.strip():
            body["description"] = description.strip()
        if location.strip():
            body["location"] = location.strip()

        created = svc.events().insert(calendarId="primary", body=body).execute()
        return (
            f"Created Google Calendar event '{created.get('summary')}' "
            f"({start_iso} → {end_iso}). Link: {created.get('htmlLink', '')}"
        )

    return await asyncio.to_thread(_run)
