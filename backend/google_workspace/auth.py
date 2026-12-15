from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any

import httpx
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow

from backend.config import DATA_DIR, PORT, ensure_data_dirs

GOOGLE_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/calendar.events",
]


class GoogleAuthError(RuntimeError):
    """Raised when Google OAuth configuration or login is missing/invalid."""


class GoogleAuthManager:
    """
    Manages Google OAuth 2.0 strictly on this local machine.
    Client secrets and refresh tokens are stored only inside Penelope's local data directory.
    """

    def __init__(self, data_dir: Path | None = None) -> None:
        ensure_data_dirs()
        base = data_dir or DATA_DIR
        base.mkdir(parents=True, exist_ok=True)
        self.creds_path = base / "google_credentials.json"
        self.token_path = base / "google_token.json"
        self.profile_path = base / "google_profile.json"
        # In-memory pending OAuth state -> {"code_verifier": ..., "redirect_uri": ...}
        self._pending_flows: dict[str, dict[str, str]] = {}

    @staticmethod
    def default_redirect_uri(port: int = PORT) -> str:
        return f"http://127.0.0.1:{port}/api/google/callback"

    def _load_client_config(self) -> dict[str, Any]:
        if not self.creds_path.exists():
            raise GoogleAuthError(
                "Google OAuth credentials are not configured yet. "
                "Upload your Google Cloud credentials.json (or enter Client ID & Secret) in Settings."
            )
        raw = json.loads(self.creds_path.read_text(encoding="utf-8"))
        if "installed" in raw or "web" in raw:
            return raw
        if "client_id" in raw and "client_secret" in raw:
            return {
                "installed": {
                    "client_id": raw["client_id"],
                    "client_secret": raw["client_secret"],
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                    "redirect_uris": [self.default_redirect_uri()],
                }
            }
        raise GoogleAuthError(
            "Invalid Google OAuth credentials JSON. Expected a Google Cloud 'installed' or 'web' OAuth client file."
        )

    def save_client_json(self, raw_json: str) -> dict[str, Any]:
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            raise GoogleAuthError(f"Invalid JSON file: {exc}") from exc

        block = parsed.get("installed") or parsed.get("web") or parsed
        if not isinstance(block, dict) or not block.get("client_id") or not block.get("client_secret"):
            raise GoogleAuthError(
                "Missing 'client_id' or 'client_secret'. Download an OAuth 2.0 Client ID JSON "
                "from Google Cloud Console (Desktop app or Web application)."
            )

        self.creds_path.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
        return self.status()

    def save_client_id_secret(self, client_id: str, client_secret: str) -> dict[str, Any]:
        cid = client_id.strip()
        csec = client_secret.strip()
        if not cid or not csec:
            raise GoogleAuthError("Both Client ID and Client Secret are required.")
        payload = {
            "installed": {
                "client_id": cid,
                "client_secret": csec,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": [self.default_redirect_uri()],
            }
        }
        self.creds_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return self.status()

    def clear_client_config(self) -> dict[str, Any]:
        self.disconnect()
        if self.creds_path.exists():
            self.creds_path.unlink()
        return self.status()

    def start_oauth(self, redirect_uri: str | None = None) -> str:
        config = self._load_client_config()
        r_uri = redirect_uri or self.default_redirect_uri()
        flow = Flow.from_client_config(config, scopes=GOOGLE_SCOPES, redirect_uri=r_uri)
        state = secrets.token_urlsafe(24)
        auth_url, _ = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
            state=state,
        )
        self._pending_flows[state] = {
            "redirect_uri": r_uri,
            "code_verifier": getattr(flow, "code_verifier", "") or "",
        }
        return auth_url

    def complete_oauth(self, code: str, state: str) -> dict[str, Any]:
        pending = self._pending_flows.pop(state, None)
        if not pending:
            raise GoogleAuthError("Invalid or expired OAuth state. Please click 'Sign in with Google' again.")

        config = self._load_client_config()
        flow = Flow.from_client_config(
            config,
            scopes=GOOGLE_SCOPES,
            state=state,
            redirect_uri=pending["redirect_uri"],
        )
        if pending.get("code_verifier"):
            flow.code_verifier = pending["code_verifier"]

        flow.fetch_token(code=code)
        creds = flow.credentials
        self.token_path.write_text(creds.to_json(), encoding="utf-8")

        # Fetch signed-in user profile (email + name)
        profile: dict[str, Any] = {}
        try:
            resp = httpx.get(
                "https://www.googleapis.com/oauth2/v2/userinfo",
                headers={"Authorization": f"Bearer {creds.token}"},
                timeout=15.0,
            )
            if resp.status_code == 200:
                info = resp.json()
                profile = {
                    "email": info.get("email") or "",
                    "name": info.get("name") or "",
                    "picture": info.get("picture") or "",
                }
        except Exception:
            pass

        self.profile_path.write_text(json.dumps(profile, indent=2), encoding="utf-8")
        return self.status()

    def get_credentials(self) -> Credentials:
        if not self.token_path.exists():
            raise GoogleAuthError(
                "Not signed in to Google. Go to Settings → Google Account and click 'Sign in with Google'."
            )
        creds = Credentials.from_authorized_user_file(str(self.token_path), GOOGLE_SCOPES)
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            self.token_path.write_text(creds.to_json(), encoding="utf-8")
        if not creds.valid:
            raise GoogleAuthError(
                "Google session expired. Please sign in again in Settings → Google Account."
            )
        return creds

    def disconnect(self) -> dict[str, Any]:
        # Best-effort revoke if token exists
        if self.token_path.exists():
            try:
                data = json.loads(self.token_path.read_text(encoding="utf-8"))
                tok = data.get("token") or data.get("refresh_token")
                if tok:
                    httpx.post(
                        "https://oauth2.googleapis.com/revoke",
                        params={"token": tok},
                        timeout=8.0,
                    )
            except Exception:
                pass
            self.token_path.unlink(missing_ok=True)
        self.profile_path.unlink(missing_ok=True)
        return self.status()

    def status(self) -> dict[str, Any]:
        configured = False
        client_type = None
        client_id_preview = ""
        if self.creds_path.exists():
            try:
                raw = json.loads(self.creds_path.read_text(encoding="utf-8"))
                if "installed" in raw:
                    client_type = "Desktop app"
                    cid = str(raw["installed"].get("client_id") or "")
                elif "web" in raw:
                    client_type = "Web application"
                    cid = str(raw["web"].get("client_id") or "")
                else:
                    client_type = "Custom"
                    cid = str(raw.get("client_id") or "")
                if cid:
                    configured = True
                    client_id_preview = cid[:16] + "…" + cid[-12:] if len(cid) > 32 else cid
            except Exception:
                configured = False

        signed_in = False
        if self.token_path.exists():
            try:
                creds = Credentials.from_authorized_user_file(str(self.token_path), GOOGLE_SCOPES)
                signed_in = bool(creds.valid or creds.refresh_token)
            except Exception:
                signed_in = False

        profile: dict[str, Any] = {}
        if signed_in and self.profile_path.exists():
            try:
                profile = json.loads(self.profile_path.read_text(encoding="utf-8"))
            except Exception:
                profile = {}

        return {
            "configured": configured,
            "client_type": client_type,
            "client_id_preview": client_id_preview,
            "signed_in": signed_in,
            "email": profile.get("email") or "",
            "name": profile.get("name") or "",
            "picture": profile.get("picture") or "",
            "redirect_uri": self.default_redirect_uri(),
            "services": ["Gmail", "Google Drive", "Google Calendar"],
        }
