from __future__ import annotations

import ctypes
import math
import os
import re
import subprocess
import threading
import time
from typing import Any, Callable

import pyautogui

from backend.operator.overlay import DesktopOverlayHUD
from backend.operator.screen import ScreenSnapshot, UIElement

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.05

_SENSITIVE_TERMS = re.compile(
    r"\b(delete|remove|erase|format|wipe|uninstall|shutdown|restart|reboot|purchase|checkout|buy now|place order|pay now|send email|send message|transfer money|wire|rm\s+-|remove-item|del\s+/|format\s+[a-z]:)\b",
    re.I,
)

_SAFE_APPS: dict[str, list[str]] = {
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "notepad": ["notepad.exe"],
    "paint": ["mspaint.exe"],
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
        pyautogui.moveTo(tx, ty, duration=0.12)
        pyautogui.dragTo(ex, ey, duration=0.35, button="left")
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
        app_name = str(plan.get("app") or plan.get("text") or "").strip()
        low = app_name.lower()
        if low in _SAFE_APPS:
            subprocess.Popen(_SAFE_APPS[low], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(0.9)
            return {"ok": True, "action": action, "detail": f"Launched {app_name}"}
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

        def _map_pt(px_val: float, py_val: float) -> tuple[int, int]:
            rx, ry, _ = resolve_action_target(
                {"x": px_val, "y": py_val, "coord_space": coord_space}, snapshot
            )
            return (rx or snapshot.monitor_left + 100), (ry or snapshot.monitor_top + 100)

        def _trace_points(pts: list[tuple[int, int]]) -> None:
            if len(pts) < 2:
                return
            x0, y0 = pts[0]
            pyautogui.moveTo(x0, y0, duration=0.05)
            pyautogui.mouseDown(button="left")
            try:
                for x1, y1 in pts[1:]:
                    if should_cancel and should_cancel():
                        break
                    pyautogui.moveTo(x1, y1, duration=0.015)
            finally:
                pyautogui.mouseUp(button="left")
            time.sleep(0.03)

        drawn = 0
        for stroke in strokes[:60]:
            if should_cancel and should_cancel():
                break
            if not isinstance(stroke, dict):
                continue

            # Optional color pick by UIA element_id or toolbar name (e.g. "Red", "Blue", "Black")
            color_el_id = stroke.get("color_element_id")
            color_name = str(stroke.get("color_name") or "").strip().lower()
            if color_el_id is not None:
                cx, cy, _ = resolve_action_target({"element_id": color_el_id}, snapshot)
                if cx is not None and cy is not None:
                    pyautogui.click(cx, cy)
                    time.sleep(0.06)
            elif color_name:
                match_el = next(
                    (e for e in snapshot.elements if e.name.strip().lower() == color_name),
                    None,
                )
                if match_el:
                    pyautogui.click(match_el.cx, match_el.cy)
                    time.sleep(0.06)

            stype = str(stroke.get("type") or "polyline").lower()
            pts: list[tuple[int, int]] = []
            if stype == "polyline":
                raw_pts = stroke.get("points") or []
                for p in raw_pts:
                    if isinstance(p, (list, tuple)) and len(p) >= 2:
                        pts.append(_map_pt(float(p[0]), float(p[1])))
                if bool(stroke.get("closed")) and len(pts) >= 3:
                    pts.append(pts[0])
            elif stype == "line":
                pts = [
                    _map_pt(float(stroke.get("x1", 0)), float(stroke.get("y1", 0))),
                    _map_pt(float(stroke.get("x2", 0)), float(stroke.get("y2", 0))),
                ]
            elif stype == "rect":
                rx0 = float(stroke.get("x", 0))
                ry0 = float(stroke.get("y", 0))
                rw = float(stroke.get("w", 80))
                rh = float(stroke.get("h", 50))
                p1 = _map_pt(rx0, ry0)
                p2 = _map_pt(rx0 + rw, ry0)
                p3 = _map_pt(rx0 + rw, ry0 + rh)
                p4 = _map_pt(rx0, ry0 + rh)
                pts = [p1, p2, p3, p4, p1]
            elif stype in {"circle", "ellipse", "arc"}:
                cx_v = float(stroke.get("cx", 400))
                cy_v = float(stroke.get("cy", 400))
                rx_v = float(stroke.get("rx", stroke.get("r", 40)))
                ry_v = float(stroke.get("ry", stroke.get("r", 40)))
                start_deg = float(stroke.get("start_deg", 0))
                end_deg = float(stroke.get("end_deg", 360))
                segs = max(12, min(int(stroke.get("segments", 28)), 48))
                for i in range(segs + 1):
                    ang = math.radians(start_deg + (end_deg - start_deg) * (i / segs))
                    pts.append(_map_pt(cx_v + rx_v * math.cos(ang), cy_v + ry_v * math.sin(ang)))

            if len(pts) >= 2:
                _trace_points(pts)
                drawn += 1

        return {
            "ok": drawn > 0,
            "action": action,
            "detail": f"Drew {drawn} stroke(s) smoothly on canvas",
        }

    return {"ok": False, "detail": f"Unsupported action '{action}'"}
