from __future__ import annotations

import difflib
import os
from pathlib import Path
from typing import Any


class PathAccessError(PermissionError):
    """Raised when a requested path is outside Penelope's approved workspace folders."""


def resolve_allowed_path(raw_path: str, settings: dict[str, Any]) -> Path:
    target = Path(raw_path).expanduser().resolve()
    if settings.get("unrestricted_filesystem", False):
        return target

    allowed_raw = settings.get("allowed_folders") or []
    if not allowed_raw:
        raise PathAccessError(
            "No allowed folders are configured yet. Add an allowed folder in Settings "
            "(or enable Unrestricted Filesystem Access) before using file tools."
        )

    for folder in allowed_raw:
        try:
            root = Path(str(folder)).expanduser().resolve()
            target.relative_to(root)
            return target
        except ValueError:
            continue

    allowed_str = ", ".join(str(f) for f in allowed_raw)
    raise PathAccessError(
        f"Access denied: '{target}' is outside approved folders ({allowed_str})."
    )


def list_directory(path: str, settings: dict[str, Any], max_entries: int = 120) -> str:
    target = resolve_allowed_path(path, settings)
    if not target.exists():
        return f"Error: Directory does not exist: {target}"
    if not target.is_dir():
        return f"Error: Path is not a directory: {target}"

    entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    lines = [f"Directory listing for {target} ({len(entries)} items):"]
    for item in entries[:max_entries]:
        if item.is_dir():
            lines.append(f"  [DIR]  {item.name}/")
        else:
            try:
                sz = item.stat().st_size
                lines.append(f"  [FILE] {item.name} ({sz:,} bytes)")
            except OSError:
                lines.append(f"  [FILE] {item.name}")
    if len(entries) > max_entries:
        lines.append(f"  ... ({len(entries) - max_entries} more items truncated)")
    return "\n".join(lines)


def read_file_content(
    path: str,
    settings: dict[str, Any],
    start_line: int = 1,
    end_line: int | None = 300,
) -> str:
    target = resolve_allowed_path(path, settings)
    if not target.exists():
        return f"Error: File does not exist: {target}"
    if not target.is_file():
        return f"Error: Path is not a file: {target}"
    if target.stat().st_size > 5 * 1024 * 1024:
        return f"Error: File exceeds 5 MB read limit: {target}"

    text = target.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    s = max(1, int(start_line or 1))
    e = min(len(lines), int(end_line)) if end_line else min(len(lines), s + 299)
    numbered = [f"{i:4d} | {lines[i - 1]}" for i in range(s, e + 1)]
    header = f"File: {target} (lines {s}-{e} of {len(lines)})"
    return header + "\n" + "\n".join(numbered)


def search_text(
    directory: str,
    query: str,
    settings: dict[str, Any],
    max_matches: int = 40,
) -> str:
    target = resolve_allowed_path(directory, settings)
    if not target.exists() or not target.is_dir():
        return f"Error: Directory not found: {target}"

    q_lower = query.lower()
    matches: list[str] = []
    skip_dirs = {".git", "node_modules", ".venv", "__pycache__", "dist", "build"}

    for root, dirs, files in os.walk(target):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for fname in files:
            fpath = Path(root) / fname
            try:
                if fpath.stat().st_size > 2 * 1024 * 1024:
                    continue
                with fpath.open("r", encoding="utf-8", errors="ignore") as f:
                    for lineno, line in enumerate(f, start=1):
                        if q_lower in line.lower():
                            matches.append(f"{fpath}:{lineno}: {line.strip()[:180]}")
                            if len(matches) >= max_matches:
                                return "\n".join(matches) + "\n... (max matches reached)"
            except OSError:
                continue

    return "\n".join(matches) if matches else f"No matches found for '{query}' in {target}."


def build_write_diff(path: str, new_content: str, settings: dict[str, Any]) -> str:
    target = resolve_allowed_path(path, settings)
    old_lines: list[str] = []
    if target.exists() and target.is_file():
        old_lines = target.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    new_lines = new_content.splitlines(keepends=True)
    diff = difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile=f"a/{target.name}" if old_lines else "/dev/null",
        tofile=f"b/{target.name}",
        n=3,
    )
    rendered = "".join(diff)
    return rendered[:8000] if rendered else "(No changes)"


def write_file_content(path: str, content: str, settings: dict[str, Any]) -> str:
    target = resolve_allowed_path(path, settings)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"Successfully wrote {len(content):,} characters to {target}"


def build_edit_diff(
    path: str, old_text: str, new_text: str, settings: dict[str, Any]
) -> tuple[str, str | None]:
    target = resolve_allowed_path(path, settings)
    if not target.exists() or not target.is_file():
        return "", f"File does not exist: {target}"
    original = target.read_text(encoding="utf-8", errors="replace")
    if old_text not in original:
        return "", f"Target snippet not found in {target}"
    updated = original.replace(old_text, new_text, 1)
    diff = difflib.unified_diff(
        original.splitlines(keepends=True),
        updated.splitlines(keepends=True),
        fromfile=f"a/{target.name}",
        tofile=f"b/{target.name}",
        n=3,
    )
    return "".join(diff)[:8000] or "(No changes)", None


def edit_file_content(
    path: str, old_text: str, new_text: str, settings: dict[str, Any]
) -> str:
    target = resolve_allowed_path(path, settings)
    if not target.exists() or not target.is_file():
        return f"Error: File does not exist: {target}"
    original = target.read_text(encoding="utf-8", errors="replace")
    if old_text not in original:
        return f"Error: Target text was not found in {target}"
    updated = original.replace(old_text, new_text, 1)
    target.write_text(updated, encoding="utf-8")
    return f"Successfully updated {target}"
