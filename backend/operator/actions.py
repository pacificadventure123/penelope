from __future__ import annotations

import ctypes
import ctypes.wintypes
import math
import os
import re
import subprocess
import threading
import time
from typing import Any, Callable

import pyautogui

from backend.operator.overlay import DesktopOverlayHUD
from backend.operator.painter import (
    expand_painterly_strokes,
    nearest_paint_swatch,
    resolve_color_rgb,
    rgb_to_hex,
)
from backend.operator.screen import ScreenSnapshot, UIElement

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.03

# ---------------------------------------------------------------------------
# True Win32 SendInput(INPUT_MOUSE) helpers (required for Windows 11 WinUI 3
# apps like MS Paint, which ignore SetCursorPos during mouse drags!).
# ---------------------------------------------------------------------------
_INPUT_MOUSE = 0
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_VIRTUALDESK = 0x4000
_MOUSEEVENTF_ABSOLUTE = 0x8000

_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.wintypes.LONG),
        ("dy", ctypes.wintypes.LONG),
        ("mouseData", ctypes.wintypes.DWORD),
        ("dwFlags", ctypes.wintypes.DWORD),
        ("time", ctypes.wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


def _win32_abs_coords(x: int, y: int) -> tuple[int, int]:
    """Maps virtual-desktop pixel (x, y) to Win32 0..65535 SendInput space."""
    user32 = ctypes.windll.user32
    vx = int(user32.GetSystemMetrics(_SM_XVIRTUALSCREEN))
    vy = int(user32.GetSystemMetrics(_SM_YVIRTUALSCREEN))
    vw = max(1, int(user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN)))
    vh = max(1, int(user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN)))
    ax = int(round(((x - vx) * 65535.0) / max(1, vw - 1)))
    ay = int(round(((y - vy) * 65535.0) / max(1, vh - 1)))
    return max(0, min(65535, ax)), max(0, min(65535, ay))


def _win32_send_mouse(flags: int, x: int | None = None, y: int | None = None) -> None:
    """Injects a genuine Win32 hardware-style mouse event via SendInput."""
    ax = 0
    ay = 0
    eff_flags = flags
    if x is not None and y is not None:
        ax, ay = _win32_abs_coords(int(x), int(y))
        eff_flags |= _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK
    inp = _INPUT()
    inp.type = _INPUT_MOUSE
    inp.union.mi = _MOUSEINPUT(ax, ay, 0, eff_flags, 0, None)
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def _win32_click(x: int, y: int, *, settle: float = 0.035) -> None:
    _win32_send_mouse(0, x, y)
    time.sleep(settle)
    _win32_send_mouse(_MOUSEEVENTF_LEFTDOWN, x, y)
    time.sleep(0.025)
    _win32_send_mouse(_MOUSEEVENTF_LEFTUP, x, y)
    time.sleep(settle)


def _win32_smooth_stroke(
    pts: list[tuple[int, int]],
    *,
    step_px: float = 5.0,
    step_delay: float = 0.0022,
    should_cancel: Callable[[], bool] | None = None,
) -> None:
    """
    Draws a silky-smooth continuous mouse drag through `pts` using dense
    Win32 SendInput(MOUSEEVENTF_MOVE | ABSOLUTE | VIRTUALDESK) events so
    Windows 11 WinUI 3 canvases (MS Paint, etc.) paint crisp unbroken strokes.
    """
    if len(pts) < 2:
        return
    x0, y0 = int(pts[0][0]), int(pts[0][1])
    _win32_send_mouse(0, x0, y0)
    time.sleep(0.025)
    _win32_send_mouse(_MOUSEEVENTF_LEFTDOWN, x0, y0)
    time.sleep(0.025)
    try:
        cx, cy = x0, y0
        for nx, ny in pts[1:]:
            if should_cancel and should_cancel():
                break
            nx_i, ny_i = int(nx), int(ny)
            dist = math.hypot(nx_i - cx, ny_i - cy)
            steps = max(3, int(math.ceil(dist / max(2.0, step_px))))
            for s in range(1, steps + 1):
                if should_cancel and should_cancel():
                    break
                t = s / steps
                ix = int(round(cx + (nx_i - cx) * t))
                iy = int(round(cy + (ny_i - cy) * t))
                _win32_send_mouse(0, ix, iy)
                if step_delay > 0:
                    time.sleep(step_delay)
            cx, cy = nx_i, ny_i
    finally:
        _win32_send_mouse(_MOUSEEVENTF_LEFTUP, cx, cy)
    time.sleep(0.03)


_PAINT_COLOR_ALIASES: dict[str, list[str]] = {
    "black": ["black"],
    "white": ["white"],
    "red": ["red", "dark red"],
    "dark red": ["dark red", "red"],
    "dark_red": ["dark red", "red"],
    "crimson": ["dark red", "red"],
    "maroon": ["dark red", "red"],
    "orange": ["orange", "gold"],
    "yellow": ["yellow", "gold", "light yellow"],
    "gold": ["gold", "yellow"],
    "light yellow": ["light yellow", "yellow"],
    "green": ["green", "lime"],
    "lime": ["lime", "green"],
    "light green": ["lime", "green"],
    "blue": ["indigo", "turquoise", "blue-grey"],
    "dark blue": ["indigo", "blue-grey"],
    "indigo": ["indigo", "turquoise"],
    "sky blue": ["light turquoise", "turquoise", "indigo"],
    "light blue": ["light turquoise", "turquoise"],
    "cyan": ["turquoise", "light turquoise"],
    "turquoise": ["turquoise", "light turquoise"],
    "light turquoise": ["light turquoise", "turquoise"],
    "blue-grey": ["blue-grey", "grey"],
    "purple": ["purple", "lavender"],
    "violet": ["purple", "lavender"],
    "lavender": ["lavender", "purple"],
    "pink": ["rose", "lavender"],
    "rose": ["rose"],
    "brown": ["brown", "dark red"],
    "grey": ["grey", "light grey", "blue-grey"],
    "gray": ["grey", "light grey", "blue-grey"],
    "dark grey": ["grey", "black"],
    "dark gray": ["grey", "black"],
    "light grey": ["light grey", "grey"],
    "light gray": ["light grey", "grey"],
    "silver": ["light grey", "grey"],
}


def _discover_paint_ui() -> dict[str, Any]:
    """
    Inspects the active Windows 11 MS Paint window via UIA to locate:
    - exact canvas bounding rect (left, top, right, bottom)
    - Brushes / Fill / Pencil tool button centers
    - all 20 Colour palette swatch centers
    - Size slider control handle (for instant RangeValuePattern brush sizing)
    """
    info: dict[str, Any] = {
        "found": False,
        "canvas": None,
        "colors": {},
        "tools": {},
        "size_slider_rect": None,
    }
    try:
        import uiautomation as auto  # type: ignore
    except Exception:
        return info

    try:
        with auto.UIAutomationInitializerInThread():
            win = auto.WindowControl(searchDepth=1, SubName="Paint")
            if not win.Exists(0.6, 0):
                return info
            info["found"] = True
            wr = win.BoundingRectangle
            if wr and wr.width() > 200 and wr.height() > 200:
                info["window_rect"] = (int(wr.left), int(wr.top), int(wr.right), int(wr.bottom))
            try:
                win.SetFocus()
            except Exception:
                pass

            def _walk(ctrl: Any, depth: int = 0) -> None:
                if depth > 10:
                    return
                try:
                    ct = ctrl.ControlTypeName or ""
                    nm = (ctrl.Name or "").strip()
                    aid = (ctrl.AutomationId or "").strip()
                    r = ctrl.BoundingRectangle
                    if r and r.width() > 4 and r.height() > 4:
                        cx = (r.left + r.right) // 2
                        cy = (r.top + r.bottom) // 2
                        if aid == "image" and r.width() >= 100 and r.height() >= 80:
                            info["canvas"] = (int(r.left), int(r.top), int(r.right), int(r.bottom))
                        elif ct == "ListItemControl" and nm and nm.lower() != "empty":
                            info["colors"][nm.lower()] = (int(cx), int(cy))
                        elif aid == "BrushesSplitButton" or (ct == "RadioButtonControl" and nm.lower() == "brushes"):
                            # Split button: click upper 28% icon area so it activates Brush instead of opening dropdown
                            info["tools"]["brush"] = (int(cx), int(r.top + max(6, int(r.height() * 0.28))))
                        elif ct == "ButtonControl" and nm.lower() in {"fill", "fill with colour", "fill with color"}:
                            info["tools"]["fill"] = (int(cx), int(cy))
                        elif aid == "PencilTool" or (ct == "ButtonControl" and nm.lower() == "pencil"):
                            info["tools"]["pencil"] = (int(cx), int(cy))
                        elif aid == "EraserTool" or (ct == "ButtonControl" and nm.lower() == "eraser"):
                            info["tools"]["eraser"] = (int(cx), int(cy))
                        elif ct == "SliderControl" and nm.lower() == "size":
                            info["size_slider_rect"] = (int(r.left), int(r.top), int(r.right), int(r.bottom))
                        elif ct == "SliderControl" and nm.lower() == "opacity":
                            info["opacity_slider_rect"] = (int(r.left), int(r.top), int(r.right), int(r.bottom))
                        elif ct == "ButtonControl" and nm.lower() in {"edit colours", "edit colors"}:
                            info["tools"]["edit_colors"] = (int(cx), int(cy))
                except Exception:
                    pass
                try:
                    for ch in ctrl.GetChildren():
                        _walk(ch, depth + 1)
                except Exception:
                    pass

            _walk(win, 0)
    except Exception:
        pass
    return info


def _set_paint_slider(slider_name: str, value: float) -> bool:
    """Sets MS Paint's Size or Opacity slider directly via UIA RangeValuePattern."""
    try:
        import uiautomation as auto  # type: ignore
    except Exception:
        return False
    try:
        with auto.UIAutomationInitializerInThread():
            win = auto.WindowControl(searchDepth=1, SubName="Paint")
            if not win.Exists(0.4, 0):
                return False
            sl = win.SliderControl(Name=slider_name)
            if not sl.Exists(0.4, 0):
                return False
            pat = sl.GetRangeValuePattern()
            target = max(float(pat.Minimum), min(float(pat.Maximum), float(value)))
            pat.SetValue(target)
            time.sleep(0.03)
            return True
    except Exception:
        return False


def _set_paint_brush_size(size_px: float) -> bool:
    return _set_paint_slider("Size", size_px)


def _set_paint_opacity(opacity_0_1: float) -> bool:
    pct = max(5.0, min(100.0, float(opacity_0_1) * 100.0))
    return _set_paint_slider("Opacity", pct)


def _set_paint_custom_hex(hex_color: str, paint_ui: dict[str, Any]) -> bool:
    """
    Sets any 24-bit #RRGGBB color in Windows 11 MS Paint via the Edit colours
    modal using direct window-centered geometry (zero slow UIA modal traversal!).
    """
    edit_btn = (paint_ui.get("tools") or {}).get("edit_colors")
    wr = paint_ui.get("window_rect")
    if not edit_btn or not wr:
        return False
    clean_hex = hex_color.lstrip("#").upper()
    if len(clean_hex) != 6:
        return False

    try:
        wl, wt, wri, wb = wr
        wcx = (wl + wri) // 2
        wcy = (wt + wb) // 2
        # Windows 11 Paint Edit colours ContentDialog is fixed-size & centered in Paint window:
        # Measured at 2048x864 window (center 1345,588): HexTextBox=(1493,302), OK=(1149,957)
        hex_pos = (wcx + 148, wcy - 286)
        ok_pos = (wcx - 196, wcy + 369)

        _win32_click(edit_btn[0], edit_btn[1], settle=0.05)
        time.sleep(0.24)
        _win32_click(hex_pos[0], hex_pos[1], settle=0.03)
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.02)
        pyautogui.write(clean_hex, interval=0.008)
        time.sleep(0.05)
        _win32_click(ok_pos[0], ok_pos[1], settle=0.05)
        time.sleep(0.16)
        return True
    except Exception:
        try:
            pyautogui.press("escape")
        except Exception:
            pass
        return False


def _pick_paint_color(
    color_spec: str,
    paint_ui: dict[str, Any],
    snapshot: ScreenSnapshot,
    *,
    allow_custom_rgb: bool = True,
) -> bool:
    raw = color_spec.strip()
    if not raw:
        return False
    low = raw.lower()
    colors: dict[str, tuple[int, int]] = paint_ui.get("colors") or {}

    # 1. Exact built-in swatch match (instant!)
    if low in colors:
        cx, cy = colors[low]
        _win32_click(cx, cy, settle=0.04)
        return True

    # 2. Resolve to 24-bit RGB and check closeness to Paint's 20 swatches
    rgb = resolve_color_rgb(raw)
    nearest_name, dist = nearest_paint_swatch(rgb)
    if dist <= 32.0 and nearest_name in colors:
        cx, cy = colors[nearest_name]
        _win32_click(cx, cy, settle=0.04)
        return True

    # 3. True custom 24-bit RGB color via Paint's Edit colours dialog
    if allow_custom_rgb and (paint_ui.get("tools") or {}).get("edit_colors"):
        if _set_paint_custom_hex(rgb_to_hex(rgb), paint_ui):
            return True

    # 4. Alias / nearest swatch fallback
    candidates = _PAINT_COLOR_ALIASES.get(low, [nearest_name, low])
    for cand in candidates:
        if cand in colors:
            cx, cy = colors[cand]
            _win32_click(cx, cy, settle=0.04)
            return True

    match_el = next(
        (e for e in snapshot.elements if e.name.strip().lower() == low),
        None,
    )
    if match_el:
        _win32_click(match_el.cx, match_el.cy, settle=0.04)
        return True
    return False

_SENSITIVE_TERMS = re.compile(
    r"\b(delete|remove|erase|format|wipe|uninstall|shutdown|restart|reboot|purchase|checkout|buy now|place order|pay now|send email|send message|transfer money|wire|rm\s+-|remove-item|del\s+/|format\s+[a-z]:)\b",
    re.I,
)

_SAFE_APPS: dict[str, list[str]] = {
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "notepad": ["notepad.exe"],
    "paint": ["mspaint.exe"],
    "ms paint": ["mspaint.exe"],
    "mspaint": ["mspaint.exe"],
    "microsoft paint": ["mspaint.exe"],
    "explorer": ["explorer.exe"],
    "file explorer": ["explorer.exe"],
    "settings": ["cmd", "/c", "start", "ms-settings:"],
    "terminal": ["wt.exe"],
    "cmd": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "task manager": ["taskmgr.exe"],
    "snipping tool": ["snippingtool.exe"],
    "edge": ["cmd", "/c", "start", "msedge"],
    "chrome": ["cmd", "/c", "start", "chrome"],
}


class EscapeKillSwitch:
    """
    Monitors Windows global ESC key state while Pilot is active.
    Double-tapping ESC within 0.65s immediately trips the emergency abort flag.
    """

    def __init__(self, on_trigger: Any) -> None:
        self._on_trigger = on_trigger
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._stop_evt.clear()
        self._thread = threading.Thread(
            target=self._watch, name="penelope-esc-killswitch", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()

    def _watch(self) -> None:
        VK_ESCAPE = 0x1B
        was_down = False
        last_tap = 0.0
        while not self._stop_evt.is_set():
            try:
                state = ctypes.windll.user32.GetAsyncKeyState(VK_ESCAPE)
                is_down = bool(state & 0x8000)
                if is_down and not was_down:
                    now = time.monotonic()
                    if (now - last_tap) <= 0.65:
                        try:
                            self._on_trigger("Double-ESC emergency takeover triggered by user.")
                        except Exception:
                            pass
                        return
                    last_tap = now
                was_down = is_down
            except Exception:
                return
            time.sleep(0.03)


def resolve_action_target(
    plan: dict[str, Any],
    snapshot: ScreenSnapshot,
) -> tuple[int | None, int | None, UIElement | None]:
    """
    Resolves an action's target into absolute Windows screen coordinates (x, y)
    plus the matched UIElement (if element_id was used).
    """
    el_id = plan.get("element_id")
    if el_id is not None:
        try:
            idx = int(el_id)
            el = next((e for e in snapshot.elements if e.id == idx), None)
            if el is not None:
                return el.cx, el.cy, el
        except (TypeError, ValueError):
            pass

    rx = plan.get("x")
    ry = plan.get("y")
    if rx is not None and ry is not None:
        try:
            fx = float(rx)
            fy = float(ry)
            coord_space = str(plan.get("coord_space") or "screen").lower()
            if coord_space == "norm1000":
                px = snapshot.monitor_left + int((fx / 1000.0) * snapshot.width)
                py = snapshot.monitor_top + int((fy / 1000.0) * snapshot.height)
            elif coord_space == "vlm":
                px = snapshot.monitor_left + int((fx / max(1, snapshot.vlm_width)) * snapshot.width)
                py = snapshot.monitor_top + int((fy / max(1, snapshot.vlm_height)) * snapshot.height)
            else:
                px = int(fx)
                py = int(fy)
            # Clamp cleanly to monitor bounds
            px = max(snapshot.monitor_left + 1, min(snapshot.monitor_left + snapshot.width - 2, px))
            py = max(snapshot.monitor_top + 1, min(snapshot.monitor_top + snapshot.height - 2, py))
            return px, py, None
        except (TypeError, ValueError):
            pass

    return None, None, None


def is_sensitive_action(
    plan: dict[str, Any],
    target_element: UIElement | None,
    active_window: str,
) -> tuple[bool, str]:
    """Detects potentially destructive or irreversible desktop actions for safety pause."""
    if bool(plan.get("sensitive")):
        return True, "Model flagged this action as sensitive."

    act = str(plan.get("action") or "").lower()
    text = str(plan.get("text") or "")
    keys = " ".join(str(k) for k in (plan.get("keys") or []))
    target_name = target_element.name if target_element else ""
    combined = f"{target_name} {text} {plan.get('thought') or ''}"

    m = _SENSITIVE_TERMS.search(combined)
    if m:
        return True, f"Sensitive keyword detected ('{m.group(0)}')."

    if act == "hotkey" and any(
        bad in keys.lower() for bad in ("alt+f4", "ctrl+alt+del", "win+l")
    ):
        return True, f"System-level shortcut '{keys}'."

    if act == "type_text" and any(
        term in active_window.lower() for term in ("powershell", "command prompt", "terminal", "cmd")
    ):
        if _SENSITIVE_TERMS.search(text):
            return True, "Destructive shell command detected."

    return False, ""


def _normalize_key_name(key: str) -> str:
    k = key.strip().lower()
    mapping = {
        "control": "ctrl",
        "ctl": "ctrl",
        "return": "enter",
        "escape": "esc",
        "super": "win",
        "meta": "win",
        "windows": "win",
        "cmd": "win",
        "page_up": "pageup",
        "page_down": "pagedown",
        "arrowup": "up",
        "arrowdown": "down",
        "arrowleft": "left",
        "arrowright": "right",
        "del": "delete",
        "bs": "backspace",
        " ": "space",
    }
    return mapping.get(k, k)


def execute_desktop_action(
    plan: dict[str, Any],
    snapshot: ScreenSnapshot,
    *,
    overlay: DesktopOverlayHUD | None = None,
    show_overlay: bool = True,
    dry_run: bool = False,
    should_cancel: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """
    Executes one desktop action (or highlights it only when dry_run=True).
    Runs in a worker thread.
    """
    action = str(plan.get("action") or "").strip().lower()
    tx, ty, target_el = resolve_action_target(plan, snapshot)

    box = (
        (
            snapshot.monitor_left + target_el.x,
            snapshot.monitor_top + target_el.y,
            target_el.w,
            target_el.h,
        )
        if target_el
        else None
    )

    label_target = target_el.name if target_el else (f"({tx}, {ty})" if tx is not None else "")
    caption = f"Penelope: {action.replace('_', ' ').title()}" + (
        f" · {label_target}" if label_target else ""
    )
    if action == "type_text":
        preview = str(plan.get("text") or "")[:36]
        caption = f"Penelope: Type \"{preview}\""
    elif action == "hotkey":
        caption = f"Penelope: Hotkey {'+'.join(plan.get('keys') or [])}"
    elif action == "open_app":
        caption = f"Penelope: Open {plan.get('app') or plan.get('text') or ''}"

    if show_overlay and overlay is not None:
        hx = tx if tx is not None else (snapshot.monitor_left + snapshot.width // 2)
        hy = ty if ty is not None else (snapshot.monitor_top + 64)
        overlay.show_target(
            x=hx,
            y=hy,
            label=("[DRY RUN] " if dry_run else "") + caption,
            box=box,
            color="#f59e0b" if dry_run else "#38bdf8",
            duration_ms=1400,
        )
        time.sleep(0.18)

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "action": action,
            "x": tx,
            "y": ty,
            "target": label_target,
            "detail": f"Dry run highlighted: {caption}",
        }

    if action == "click":
        if tx is None or ty is None:
            return {"ok": False, "detail": "Missing target coordinates/element_id for click."}
        pyautogui.moveTo(tx, ty, duration=0.14)
        pyautogui.click(tx, ty)
        return {"ok": True, "action": action, "x": tx, "y": ty, "detail": f"Clicked {label_target} at ({tx},{ty})"}

    if action == "double_click":
        if tx is None or ty is None:
            return {"ok": False, "detail": "Missing target coordinates/element_id for double_click."}
        pyautogui.moveTo(tx, ty, duration=0.14)
        pyautogui.doubleClick(tx, ty)
        return {"ok": True, "action": action, "x": tx, "y": ty, "detail": f"Double-clicked {label_target} at ({tx},{ty})"}

    if action == "right_click":
        if tx is None or ty is None:
            return {"ok": False, "detail": "Missing target coordinates/element_id for right_click."}
        pyautogui.moveTo(tx, ty, duration=0.14)
        pyautogui.rightClick(tx, ty)
        return {"ok": True, "action": action, "x": tx, "y": ty, "detail": f"Right-clicked {label_target} at ({tx},{ty})"}

    if action == "move":
        if tx is None or ty is None:
            return {"ok": False, "detail": "Missing target coordinates for move."}
        pyautogui.moveTo(tx, ty, duration=0.18)
        return {"ok": True, "action": action, "x": tx, "y": ty, "detail": f"Moved cursor to ({tx},{ty})"}

    if action == "drag":
        if tx is None or ty is None:
            return {"ok": False, "detail": "Missing start coordinates for drag."}
        end_plan = {
            "x": plan.get("end_x"),
            "y": plan.get("end_y"),
            "coord_space": plan.get("coord_space"),
        }
        ex, ey, _ = resolve_action_target(end_plan, snapshot)
        if ex is None or ey is None:
            return {"ok": False, "detail": "Missing end coordinates for drag."}
        if overlay is not None:
            overlay.hide()
        _win32_smooth_stroke(
            [(tx, ty), (ex, ey)],
            step_px=6.0,
            step_delay=0.003,
            should_cancel=should_cancel,
        )
        return {"ok": True, "action": action, "x": ex, "y": ey, "detail": f"Dragged ({tx},{ty}) -> ({ex},{ey})"}

    if action == "type_text":
        text = str(plan.get("text") or "")
        if tx is not None and ty is not None:
            pyautogui.click(tx, ty)
            time.sleep(0.08)
        if text:
            # Handle trailing newline cleanly
            ends_nl = text.endswith("\n")
            clean_txt = text.rstrip("\n")
            if clean_txt:
                pyautogui.write(clean_txt, interval=0.015)
            if ends_nl or bool(plan.get("press_enter")):
                pyautogui.press("enter")
        elif bool(plan.get("press_enter")):
            pyautogui.press("enter")
        return {"ok": True, "action": action, "x": tx, "y": ty, "detail": f"Typed {len(text)} chars"}

    if action == "press_key":
        key = _normalize_key_name(str(plan.get("key") or plan.get("text") or "enter"))
        pyautogui.press(key)
        return {"ok": True, "action": action, "detail": f"Pressed key '{key}'"}

    if action == "hotkey":
        raw_keys = plan.get("keys") or []
        if isinstance(raw_keys, str):
            raw_keys = [k for k in re.split(r"[+\s]+", raw_keys) if k]
        keys = [_normalize_key_name(str(k)) for k in raw_keys if str(k).strip()]
        if not keys:
            return {"ok": False, "detail": "No keys provided for hotkey."}
        pyautogui.hotkey(*keys)
        return {"ok": True, "action": action, "detail": f"Pressed hotkey {'+'.join(keys)}"}

    if action == "scroll":
        direction = str(plan.get("direction") or "down").lower()
        amount = int(plan.get("amount") or 420)
        clicks = abs(amount) if direction == "up" else -abs(amount)
        if tx is not None and ty is not None:
            pyautogui.moveTo(tx, ty, duration=0.08)
        pyautogui.scroll(clicks)
        return {"ok": True, "action": action, "x": tx, "y": ty, "detail": f"Scrolled {direction} ({amount})"}

    if action == "open_app":
        app_name = str(
            plan.get("app")
            or plan.get("app_name")
            or plan.get("application")
            or plan.get("text")
            or ""
        ).strip()
        low = app_name.lower()
        if not low:
            # Infer from thought if model omitted `app` field
            thought_low = str(plan.get("thought") or "").lower()
            for known in _SAFE_APPS:
                if known in thought_low:
                    app_name = known
                    low = known
                    break
        if not low:
            return {"ok": False, "detail": "Missing app name for open_app."}
        if low in _SAFE_APPS:
            subprocess.Popen(_SAFE_APPS[low], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(1.0)
            return {"ok": True, "action": action, "detail": f"Launched {app_name}"}
        for known, cmd in _SAFE_APPS.items():
            if known in low:
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                time.sleep(1.0)
                return {"ok": True, "action": action, "detail": f"Launched {known}"}
        if low.startswith(("http://", "https://")):
            os.startfile(app_name)
            time.sleep(0.8)
            return {"ok": True, "action": action, "detail": f"Opened URL {app_name}"}
        # Fallback: Windows Start search
        pyautogui.press("win")
        time.sleep(0.35)
        pyautogui.write(app_name, interval=0.02)
        time.sleep(0.35)
        pyautogui.press("enter")
        time.sleep(0.9)
        return {"ok": True, "action": action, "detail": f"Opened via Start menu: {app_name}"}

    if action == "wait":
        secs = max(0.2, min(float(plan.get("seconds") or 1.2), 5.0))
        time.sleep(secs)
        return {"ok": True, "action": action, "detail": f"Waited {secs:.1f}s"}

    if action == "draw_strokes":
        strokes = plan.get("strokes") or []
        if not isinstance(strokes, list) or not strokes:
            return {"ok": False, "detail": "No strokes provided for draw_strokes."}
        coord_space = str(plan.get("coord_space") or "vlm").lower()

        # Hide HUD overlay so nothing sits above the drawing canvas
        if overlay is not None:
            overlay.hide()
            time.sleep(0.05)

        is_paint = "paint" in (snapshot.active_window or "").lower()
        paint_ui = _discover_paint_ui() if is_paint else {"found": False, "canvas": None, "colors": {}, "tools": {}}
        canvas_box = paint_ui.get("canvas")
        if canvas_box is None and snapshot.canvas_rect is not None:
            cx0, cy0, cw0, ch0 = snapshot.canvas_rect
            canvas_box = (
                snapshot.monitor_left + cx0,
                snapshot.monitor_top + cy0,
                snapshot.monitor_left + cx0 + cw0,
                snapshot.monitor_top + cy0 + ch0,
            )

        def _clamp_canvas(px: int, py: int) -> tuple[int, int]:
            if canvas_box:
                l, t, r, b = canvas_box
                margin = 8
                if (r - l) > 24 and (b - t) > 24:
                    px = max(l + margin, min(r - margin, px))
                    py = max(t + margin, min(b - margin, py))
            return px, py

        # Reference rectangle for canvas100 (0..100 percentage coords inside white canvas)
        if canvas_box:
            ref_l, ref_t, ref_r, ref_b = canvas_box
            ref_w = max(40, ref_r - ref_l)
            ref_h = max(40, ref_b - ref_t)
        else:
            ref_l = snapshot.monitor_left + int(snapshot.width * 0.15)
            ref_t = snapshot.monitor_top + int(snapshot.height * 0.25)
            ref_w = max(40, int(snapshot.width * 0.70))
            ref_h = max(40, int(snapshot.height * 0.65))

        def _map_pt(px_val: float, py_val: float) -> tuple[int, int]:
            if coord_space == "canvas100":
                mx = int(round(ref_l + (px_val / 100.0) * ref_w))
                my = int(round(ref_t + (py_val / 100.0) * ref_h))
                return _clamp_canvas(mx, my)
            rx, ry, _ = resolve_action_target(
                {"x": px_val, "y": py_val, "coord_space": coord_space}, snapshot
            )
            return _clamp_canvas(rx or (snapshot.monitor_left + 100), ry or (snapshot.monitor_top + 100))

        def _map_radius(rx_val: float, ry_val: float | None = None) -> tuple[float, float]:
            """Maps radii into screen pixels; keeps circles truly round in canvas100."""
            if coord_space == "canvas100":
                unit = min(ref_w, ref_h) / 100.0
                if ry_val is None:
                    return rx_val * unit, rx_val * unit
                return (rx_val / 100.0) * ref_w, (ry_val / 100.0) * ref_h
            sx = snapshot.width / max(1.0, float(snapshot.vlm_width))
            sy = snapshot.height / max(1.0, float(snapshot.vlm_height))
            if coord_space == "norm1000":
                sx = snapshot.width / 1000.0
                sy = snapshot.height / 1000.0
            elif coord_space == "screen":
                sx = sy = 1.0
            if ry_val is None:
                u = min(sx, sy)
                return rx_val * u, rx_val * u
            return rx_val * sx, ry_val * sy

        # Ensure MS Paint starts on the Brush tool with crisp brush size & opacity
        active_tool = "brush"
        default_brush = float(plan.get("brush_size") or 6.0)
        allow_custom_rgb = bool(plan.get("allow_custom_rgb", True))
        current_brush: float | None = None
        current_opacity: float | None = None
        current_color: str = ""

        def _ensure_tool(tool_name: str) -> None:
            nonlocal active_tool
            if not paint_ui.get("found"):
                return
            if active_tool == tool_name:
                return
            pos = (paint_ui.get("tools") or {}).get(tool_name)
            if pos:
                _win32_click(pos[0], pos[1], settle=0.05)
                active_tool = tool_name

        def _set_brush(size_val: float) -> None:
            nonlocal current_brush
            if not paint_ui.get("found"):
                return
            bval = max(2.0, min(80.0, float(size_val)))
            if current_brush is None or abs(bval - current_brush) >= 0.5:
                if _set_paint_brush_size(bval):
                    current_brush = bval

        def _set_opacity(op_val: float) -> None:
            nonlocal current_opacity
            if not paint_ui.get("found"):
                return
            oval = max(0.05, min(1.0, float(op_val)))
            if current_opacity is None or abs(oval - current_opacity) >= 0.03:
                if _set_paint_opacity(oval):
                    current_opacity = oval

        if paint_ui.get("found"):
            bpos = (paint_ui.get("tools") or {}).get("brush")
            if bpos:
                _win32_click(bpos[0], bpos[1], settle=0.05)
                active_tool = "brush"
            _set_brush(default_brush)
            _set_opacity(1.0)

        def _select_color(cname: str, cel_id: Any = None) -> None:
            nonlocal current_color
            if cel_id is not None:
                cx, cy, _ = resolve_action_target({"element_id": cel_id}, snapshot)
                if cx is not None and cy is not None:
                    _win32_click(cx, cy, settle=0.04)
                    current_color = f"id:{cel_id}"
                    return
            spec = cname.strip()
            if not spec:
                return
            key = rgb_to_hex(resolve_color_rgb(spec))
            if key != current_color:
                if _pick_paint_color(spec, paint_ui, snapshot, allow_custom_rgb=allow_custom_rgb):
                    current_color = key

        def _painter_fill_polygon(poly_pts: list[tuple[int, int]], fcolor: str) -> None:
            """
            True Painter's-Algorithm opaque scanline fill using MS Paint's thick Brush.
            Unlike flood-fill bucket, this paints cleanly OVER overlapping shapes/edges
            with zero bleeding and zero outline-hit glitches!
            """
            if len(poly_pts) < 3 or not paint_ui.get("found"):
                return
            ys = [p[1] for p in poly_pts]
            min_y, max_y = min(ys), max(ys)
            h_px = max_y - min_y
            if h_px < 4:
                return
            # Choose crisp brush proportional to shape height with tight edge inset
            # so curved polygons, hills, and cast shadows never bulge out with rounded pill-ends
            fill_brush = max(8.0, min(22.0, h_px * 0.22))
            step_y = max(5, int(fill_brush * 0.62))
            _ensure_tool("brush")
            _set_brush(fill_brush)
            _select_color(fcolor)

            # Horizontal scanline intersections
            n = len(poly_pts)
            y = min_y + max(2, int(fill_brush * 0.45))
            end_y = max_y - max(2, int(fill_brush * 0.45))
            if y > end_y:
                y = (min_y + max_y) // 2
                end_y = y
            flip = False
            while y <= end_y:
                if should_cancel and should_cancel():
                    break
                xs: list[float] = []
                for i in range(n):
                    x1, y1 = poly_pts[i]
                    x2, y2 = poly_pts[(i + 1) % n]
                    if (y1 <= y < y2) or (y2 <= y < y1):
                        t = (y - y1) / float(y2 - y1)
                        xs.append(x1 + t * (x2 - x1))
                xs.sort()
                for k in range(0, len(xs) - 1, 2):
                    span = xs[k + 1] - xs[k]
                    inset = min(fill_brush * 0.48, span * 0.32)
                    lx = int(round(xs[k] + inset))
                    rx = int(round(xs[k + 1] - inset))
                    if rx - lx >= 2:
                        seg = [(rx, y), (lx, y)] if flip else [(lx, y), (rx, y)]
                        _win32_smooth_stroke(seg, step_px=20.0, step_delay=0.0008, should_cancel=should_cancel)
                        flip = not flip
                y += step_y

        def _painter_fill_ellipse(cx_px: int, cy_px: int, rx_px: float, ry_px: float, fcolor: str) -> None:
            """Opaque concentric-ring / dot painter's fill for circles & ellipses."""
            if not paint_ui.get("found"):
                return
            r_min = min(rx_px, ry_px)
            if r_min < 2:
                return
            _ensure_tool("brush")
            _select_color(fcolor)
            # Small circles: single thick brush dot/stroke!
            if max(rx_px, ry_px) <= 36 and abs(rx_px - ry_px) <= 8:
                _set_brush(max(8.0, min(80.0, r_min * 1.9)))
                _win32_smooth_stroke(
                    [(cx_px - 1, cy_px), (cx_px + 1, cy_px)],
                    step_px=2.0,
                    step_delay=0.002,
                    should_cancel=should_cancel,
                )
                return
            # Larger circles/ellipses: scanline fill via dense polygon
            ring_pts = [
                _clamp_canvas(
                    int(round(cx_px + rx_px * math.cos(math.radians(a)))),
                    int(round(cy_px + ry_px * math.sin(math.radians(a)))),
                )
                for a in range(0, 360, 15)
            ]
            _painter_fill_polygon(ring_pts, fcolor)

        expanded_strokes = expand_painterly_strokes(strokes, for_live_paint=True)
        drawn = 0
        filled = 0
        for stroke in expanded_strokes[:240]:
            if should_cancel and should_cancel():
                break
            if not isinstance(stroke, dict):
                continue

            stype = str(stroke.get("type") or "polyline").lower()
            color_el_id = stroke.get("color_element_id")
            color_name = str(stroke.get("color_name") or stroke.get("color") or "").strip()
            raw_fg = stroke.get("fill_gradient")
            fill_color = str(stroke.get("fill_color") or (raw_fg[len(raw_fg) // 2] if isinstance(raw_fg, list) and raw_fg else "") or "").strip()
            no_outline = bool(stroke.get("no_outline", False))
            stroke_opacity = max(0.05, min(1.0, float(stroke.get("opacity", 1.0))))
            outline_brush = float(stroke.get("brush_size") or default_brush)

            # Optional explicit flood-fill bucket action
            if stype == "fill":
                fx_val = stroke.get("x", stroke.get("cx"))
                fy_val = stroke.get("y", stroke.get("cy"))
                if fx_val is not None and fy_val is not None:
                    fx, fy = _map_pt(float(fx_val), float(fy_val))
                    _ensure_tool("fill")
                    _set_opacity(1.0)
                    _select_color(color_name or fill_color or "red", color_el_id)
                    _win32_click(fx, fy, settle=0.06)
                    filled += 1
                    drawn += 1
                continue

            pts: list[tuple[int, int]] = []
            auto_fill = fill_color or (color_name if stype.startswith("filled_") else "")
            ellipse_fill_args: tuple[int, int, float, float] | None = None
            poly_fill_pts: list[tuple[int, int]] | None = None

            if stype in {"polyline", "polygon", "filled_polygon"}:
                raw_pts = stroke.get("points") or []
                for p in raw_pts:
                    if isinstance(p, (list, tuple)) and len(p) >= 2:
                        pts.append(_map_pt(float(p[0]), float(p[1])))
                is_closed = bool(stroke.get("closed")) or stype in {"polygon", "filled_polygon"} or bool(auto_fill)
                if is_closed and len(pts) >= 3:
                    poly_fill_pts = list(pts)
                    if pts[-1] != pts[0]:
                        pts.append(pts[0])
            elif stype == "line":
                pts = [
                    _map_pt(float(stroke.get("x1", 0)), float(stroke.get("y1", 0))),
                    _map_pt(float(stroke.get("x2", 0)), float(stroke.get("y2", 0))),
                ]
            elif stype in {"rect", "filled_rect"}:
                rx0 = float(stroke.get("x", 0))
                ry0 = float(stroke.get("y", 0))
                rw = float(stroke.get("w", 30))
                rh = float(stroke.get("h", 20))
                p1 = _map_pt(rx0, ry0)
                p2 = _map_pt(rx0 + rw, ry0)
                p3 = _map_pt(rx0 + rw, ry0 + rh)
                p4 = _map_pt(rx0, ry0 + rh)
                pts = [p1, p2, p3, p4, p1]
                poly_fill_pts = [p1, p2, p3, p4]
            elif stype in {"circle", "ellipse", "arc", "filled_circle", "filled_ellipse"}:
                cx_v = float(stroke.get("cx", 50))
                cy_v = float(stroke.get("cy", 50))
                cx_px, cy_px = _map_pt(cx_v, cy_v)
                has_separate_ry = "ry" in stroke and stroke.get("ry") is not None
                rx_raw = float(stroke.get("rx", stroke.get("r", 10)))
                ry_raw = float(stroke["ry"]) if has_separate_ry else None
                rx_px, ry_px = _map_radius(rx_raw, ry_raw)
                angle_deg = float(stroke.get("angle", 0.0))
                ca = math.cos(math.radians(angle_deg))
                sa = math.sin(math.radians(angle_deg))
                start_deg = float(stroke.get("start_deg", 0))
                end_deg = float(stroke.get("end_deg", 360))
                segs = max(20, min(int(stroke.get("segments", 36)), 64))
                for i in range(segs + 1):
                    ang = math.radians(start_deg + (end_deg - start_deg) * (i / segs))
                    lx = rx_px * math.cos(ang)
                    ly = ry_px * math.sin(ang)
                    pts.append(
                        _clamp_canvas(
                            int(round(cx_px + lx * ca - ly * sa)),
                            int(round(cy_px + lx * sa + ly * ca)),
                        )
                    )
                if abs(end_deg - start_deg) >= 359.0:
                    if abs(angle_deg) < 0.1:
                        ellipse_fill_args = (cx_px, cy_px, rx_px, ry_px)
                    else:
                        poly_fill_pts = list(pts[:-1])

            # 1) Paint opaque/translucent interior fill FIRST (Painter's Algorithm -> clean z-order!)
            if auto_fill and paint_ui.get("found"):
                _set_opacity(stroke_opacity)
                if ellipse_fill_args is not None:
                    _painter_fill_ellipse(*ellipse_fill_args, auto_fill)
                    filled += 1
                    if no_outline:
                        drawn += 1
                elif poly_fill_pts is not None:
                    _painter_fill_polygon(poly_fill_pts, auto_fill)
                    filled += 1
                    if no_outline:
                        drawn += 1

            # 2) Paint crisp outline stroke on top
            if not no_outline and len(pts) >= 2 and (color_name or not auto_fill):
                _ensure_tool("brush")
                _set_opacity(stroke_opacity)
                _set_brush(outline_brush)
                _select_color(color_name or auto_fill or "black", color_el_id)
                try:
                    from backend.operator.live_canvas import get_paint_speed_config

                    sp_cfg = get_paint_speed_config()
                    p_speed = float(plan.get("paint_speed") or sp_cfg.get("speed") or 1.0)
                    p_instant = bool(sp_cfg.get("instant", False))
                    s_delay = 0.0008 if (p_instant or p_speed >= 9.5) else min(0.035, max(0.001, 0.006 / max(0.15, p_speed)))
                except Exception:
                    s_delay = 0.002
                _win32_smooth_stroke(
                    pts,
                    step_px=5.0,
                    step_delay=s_delay,
                    should_cancel=should_cancel,
                )
                drawn += 1

        # Leave Paint cleanly back on Brush tool with default size & 100% opacity
        if paint_ui.get("found"):
            _ensure_tool("brush")
            _set_brush(default_brush)
            _set_opacity(1.0)

        return {
            "ok": drawn > 0,
            "action": action,
            "detail": (
                f"Drew {drawn} smooth layered stroke(s)"
                + (f" ({filled} solid fills)" if filled else "")
                + " on canvas — drawing applied."
            ),
        }

    return {"ok": False, "detail": f"Unsupported action '{action}'"}
