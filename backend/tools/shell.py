from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any

from backend.tools.filesystem import resolve_allowed_path


async def run_powershell(
    command: str,
    settings: dict[str, Any],
    cwd: str | None = None,
    timeout_seconds: int = 30,
) -> str:
    """Runs a Windows PowerShell command (only called AFTER explicit user approval)."""
    work_dir: str | None = None
    if cwd:
        resolved = resolve_allowed_path(cwd, settings)
        if not resolved.is_dir():
            return f"Error: Working directory does not exist: {resolved}"
        work_dir = str(resolved)
    else:
        allowed = settings.get("allowed_folders") or []
        if allowed:
            first = Path(str(allowed[0])).expanduser().resolve()
            if first.is_dir():
                work_dir = str(first)

    def _exec() -> tuple[int, str, str]:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            cwd=work_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(5, min(int(timeout_seconds), 120)),
        )
        return proc.returncode, proc.stdout, proc.stderr

    try:
        code, out, err = await asyncio.to_thread(_exec)
    except subprocess.TimeoutExpired:
        return f"Error: PowerShell command timed out after {timeout_seconds}s."
    except Exception as exc:
        return f"Error running PowerShell: {exc}"

    parts = [f"Exit code: {code}"]
    if out.strip():
        parts.append(f"STDOUT:\n{out.strip()[:6000]}")
    if err.strip():
        parts.append(f"STDERR:\n{err.strip()[:3000]}")
    return "\n\n".join(parts)
