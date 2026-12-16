from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from ctypes import wintypes
from pathlib import Path
from typing import Any

from PIL import Image

LIVE_CANVAS_DIR = Path("data/sim_reports/live_canvas")
LIVE_STATE_PATH = LIVE_CANVAS_DIR / "state.json"
LIVE_IMAGE_PATH = LIVE_CANVAS_DIR / "current_painting.png"
SPEED_CONFIG_PATH = LIVE_CANVAS_DIR / "paint_speed_config.json"
WINDOW_PID_PATH = LIVE_CANVAS_DIR / "viewer.pid"


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def _resolve_path(rel: Path) -> Path:
    return rel if rel.is_absolute() else (_project_root() / rel)


def clamp_paint_speed(speed: float) -> float:
    return round(max(0.1, min(10.0, float(speed))), 2)


def get_paint_speed_config() -> dict[str, Any]:
    """Read persisted human paint playback speed config (default 1.0x human pace)."""
    cfg_path = _resolve_path(SPEED_CONFIG_PATH)
    default = {"speed": 1.0, "instant": False, "updated_at": 0.0}
    if not cfg_path.is_file():
        return default
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        return {
            "speed": clamp_paint_speed(raw.get("speed", 1.0)),
            "instant": bool(raw.get("instant", False)),
            "updated_at": float(raw.get("updated_at", 0.0)),
        }
    except Exception:
        return default


def set_paint_speed_config(speed: float, *, instant: bool = False) -> dict[str, Any]:
    """Persist Paint Speed Slider setting atomically so Web UI & Monitor 2 Studio stay synced."""
    cfg_path = _resolve_path(SPEED_CONFIG_PATH)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "speed": clamp_paint_speed(speed),
        "instant": bool(instant),
        "updated_at": round(time.time(), 3),
    }
    tmp = cfg_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, cfg_path)
    return data


def get_secondary_monitor_bounds() -> tuple[int, int, int, int]:
    """
    Return (left, top, width, height) of the user's secondary monitor on Windows,
    falling back cleanly to the primary monitor if only one display is connected.
    """
    monitors: list[tuple[int, int, int, int]] = []
    try:
        def _cb(_hmon: Any, _hdc: Any, lprc: Any, _data: Any) -> int:
            r = lprc.contents
            monitors.append((int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top)))
            return 1

        proc = ctypes.WINFUNCTYPE(
            ctypes.c_int,
            wintypes.HMONITOR,
            wintypes.HDC,
            ctypes.POINTER(wintypes.RECT),
            wintypes.LPARAM,
        )
        ctypes.windll.user32.EnumDisplayMonitors(0, 0, proc(_cb), 0)
    except Exception:
        pass

    if len(monitors) >= 2:
        # Prefer the non-primary monitor (the one whose origin is not (0, 0))
        for m in monitors:
            if m[0] != 0 or m[1] != 0:
                return m
        return monitors[1]
    if monitors:
        return monitors[0]
    return (0, 0, 1920, 1080)


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == 259  # STILL_ACTIVE
            return False
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return False


def is_live_canvas_running() -> bool:
    pid_path = _resolve_path(WINDOW_PID_PATH)
    if not pid_path.is_file():
        return False
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
        return _is_pid_alive(pid)
    except Exception:
        return False


def ensure_live_canvas_window() -> bool:
    """
    Launch the dedicated zero-clipboard, zero-focus-steal `Penelope Live Paint Studio`
    window on Monitor 2 if it is not already running.
    """
    if is_live_canvas_running():
        return True

    root = _project_root()
    script = root / "scripts" / "live_paint_window.py"
    if not script.is_file():
        return False

    # Prefer pythonw.exe (no console window flash!) from the active venv if present
    py_exe = Path(sys.executable)
    pyw = py_exe.with_name("pythonw.exe")
    exe = str(pyw if pyw.is_file() else py_exe)

    startupinfo = None
    creationflags = 0
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 4  # SW_SHOWNOACTIVATE — never steal focus!
        if not pyw.is_file():
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        proc = subprocess.Popen(
            [exe, str(script)],
            cwd=str(root),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            startupinfo=startupinfo,
            creationflags=creationflags,
        )
        # Wait briefly for viewer.pid to confirm window initialized cleanly
        for _ in range(15):
            if is_live_canvas_running():
                return True
            if proc.poll() is not None:
                return False
            time.sleep(0.15)
        return proc.poll() is None
    except Exception:
        return False


def publish_live_paint_frame(
    image: Image.Image | Path | str,
    *,
    banner: str = "",
    speed: float | None = None,
    instant: bool | None = None,
    ensure_window: bool = True,
) -> dict[str, Any]:
    """
    Publish a painting to the Monitor 2 `Penelope Live Paint Studio` window using
    atomic file IPC ONLY.

    CRITICAL SAFETY GUARANTEES:
    - NEVER touches the Windows clipboard (zero accidental pastes into chat boxes!).
    - NEVER calls AppActivate or SendKeys (zero focus stealing while typing!).
    """
    canvas_dir = _resolve_path(LIVE_CANVAS_DIR)
    canvas_dir.mkdir(parents=True, exist_ok=True)
    img_path = _resolve_path(LIVE_IMAGE_PATH)
    state_path = _resolve_path(LIVE_STATE_PATH)

    src_path_str = ""
    if isinstance(image, Image.Image):
        img = image.convert("RGB")
        tmp_img = img_path.with_suffix(".tmp.png")
        img.save(tmp_img, format="PNG")
        os.replace(tmp_img, img_path)
    else:
        src = Path(image)
        src_path_str = str(src.resolve())
        tmp_img = img_path.with_suffix(".tmp.png")
        if src.suffix.lower() == ".png":
            shutil.copy2(src, tmp_img)
        else:
            Image.open(src).convert("RGB").save(tmp_img, format="PNG")
        os.replace(tmp_img, img_path)

    cfg = get_paint_speed_config()
    eff_speed = clamp_paint_speed(cfg["speed"] if speed is None else speed)
    eff_instant = bool(cfg["instant"] if instant is None else instant)
    if speed is not None or instant is not None:
        set_paint_speed_config(eff_speed, instant=eff_instant)

    state = {
        "frame_id": uuid.uuid4().hex[:12],
        "image_path": str(img_path.resolve()),
        "source_path": src_path_str or str(img_path.resolve()),
        "banner": str(banner or "").strip(),
        "speed": eff_speed,
        "instant": eff_instant,
        "timestamp": round(time.time(), 3),
    }
    tmp_state = state_path.with_suffix(".tmp")
    tmp_state.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(tmp_state, state_path)

    launched = ensure_live_canvas_window() if ensure_window else is_live_canvas_running()
    return {
        "ok": True,
        "window_active": launched,
        "state": state,
    }


def open_in_mspaint_safely(image_path: Path | str) -> bool:
    """
    Explicitly open a saved painting file in Microsoft Paint via CLI argument ONLY.
    NEVER touches the Windows clipboard and NEVER sends Ctrl+V keystrokes.
    """
    p = Path(image_path)
    if not p.is_file():
        return False
    try:
        subprocess.Popen(["mspaint.exe", str(p.resolve())])
        return True
    except Exception:
        return False
