from __future__ import annotations

import base64
import ctypes
import io
import time
from dataclasses import dataclass
from typing import Any

import mss
from PIL import Image, ImageDraw, ImageFont

# Ensure process is Per-Monitor-V2 DPI-aware on Windows so UIA, mss, and Win32 SendInput match 1:1 across dual monitors
try:
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
except Exception:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


INTERACTIVE_CONTROL_TYPES = {
    "ButtonControl",
    "EditControl",
    "HyperlinkControl",
    "MenuItemControl",
    "TabItemControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "ComboBoxControl",
    "ListItemControl",
    "TreeItemControl",
    "SplitButtonControl",
    "SliderControl",
    "DocumentControl",
    "DataItemControl",
}


@dataclass
class UIElement:
    id: int
    name: str
    control_type: str
    x: int
    y: int
    w: int
    h: int
    cx: int
    cy: int
    window: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "control_type": self.control_type,
            "x": self.x,
            "y": self.y,
            "w": self.w,
            "h": self.h,
            "cx": self.cx,
            "cy": self.cy,
            "window": self.window,
        }


@dataclass
class ScreenSnapshot:
    width: int
    height: int
    monitor_left: int
    monitor_top: int
    active_window: str
    elements: list[UIElement]
    raw_jpeg: bytes
    annotated_jpeg: bytes
    vlm_width: int
    vlm_height: int
    vlm_raw_b64: str
    vlm_annotated_b64: str
    captured_at: float
    canvas_rect: tuple[int, int, int, int] | None = None  # monitor-relative (x, y, w, h)


def list_monitors() -> list[dict[str, Any]]:
    with mss.mss() as sct:
        out: list[dict[str, Any]] = []
        for idx, mon in enumerate(sct.monitors[1:], start=1):
            out.append(
                {
                    "index": idx,
                    "left": mon["left"],
                    "top": mon["top"],
                    "width": mon["width"],
                    "height": mon["height"],
                    "primary": idx == 1,
                }
            )
        return out


def _collect_uia_elements(
    mon_left: int,
    mon_top: int,
    mon_w: int,
    mon_h: int,
    max_elements: int = 75,
    max_seconds: float = 1.1,
) -> tuple[str, list[UIElement], tuple[int, int, int, int] | None]:
    """
    Walks the active Windows foreground window + taskbar via Windows UI Automation
    to obtain exact clickable element bounding boxes within a strict time budget.
    Also detects MS Paint's drawing canvas rect when active.
    """
    elements: list[UIElement] = []
    active_title = ""
    canvas_rect: tuple[int, int, int, int] | None = None
    t0 = time.perf_counter()

    try:
        import uiautomation as auto  # type: ignore
    except Exception:
        return active_title, elements, None

    seen_centers: set[tuple[int, int]] = set()

    def _visit(ctrl: Any, win_title: str, depth: int) -> None:
        nonlocal canvas_rect
        if len(elements) >= max_elements or (time.perf_counter() - t0) > max_seconds:
            return
        if depth > 9:
            return
        try:
            ctype = ctrl.ControlTypeName or ""
            aid = ""
            try:
                aid = (ctrl.AutomationId or "").strip()
            except Exception:
                aid = ""

            # Detect MS Paint canvas surface (GroupControl AutomationId='image')
            if canvas_rect is None and aid == "image" and "paint" in win_title.lower():
                rect_c = ctrl.BoundingRectangle
                if rect_c and rect_c.width() >= 100 and rect_c.height() >= 80:
                    cx1 = max(mon_left, rect_c.left)
                    cy1 = max(mon_top, rect_c.top)
                    cx2 = min(mon_left + mon_w, rect_c.right)
                    cy2 = min(mon_top + mon_h, rect_c.bottom)
                    if cx2 - cx1 >= 80 and cy2 - cy1 >= 80:
                        canvas_rect = (
                            int(cx1 - mon_left),
                            int(cy1 - mon_top),
                            int(cx2 - cx1),
                            int(cy2 - cy1),
                        )

            if ctype in INTERACTIVE_CONTROL_TYPES:
                rect = ctrl.BoundingRectangle
                if rect and rect.width() >= 8 and rect.height() >= 8:
                    x1 = max(mon_left, rect.left)
                    y1 = max(mon_top, rect.top)
                    x2 = min(mon_left + mon_w, rect.right)
                    y2 = min(mon_top + mon_h, rect.bottom)
                    w = x2 - x1
                    h = y2 - y1
                    if w >= 8 and h >= 8 and w < mon_w * 0.96 and h < mon_h * 0.92:
                        cx = (x1 + x2) // 2
                        cy = (y1 + y2) // 2
                        # Bucket centers within 12px to avoid overlapping duplicate boxes
                        bucket = (cx // 12, cy // 12)
                        if bucket not in seen_centers:
                            name = (ctrl.Name or "").strip()
                            if not name:
                                name = aid
                            if name or ctype in {"EditControl", "ButtonControl", "ComboBoxControl"}:
                                seen_centers.add(bucket)
                                elements.append(
                                    UIElement(
                                        id=len(elements) + 1,
                                        name=(name or ctype.replace("Control", ""))[:64],
                                        control_type=ctype.replace("Control", ""),
                                        x=int(x1 - mon_left),
                                        y=int(y1 - mon_top),
                                        w=int(w),
                                        h=int(h),
                                        cx=int(cx),
                                        cy=int(cy),
                                        window=win_title[:48],
                                    )
                                )
        except Exception:
            pass

        try:
            children = ctrl.GetChildren()
        except Exception:
            return
        for child in children[:40]:
            if len(elements) >= max_elements or (time.perf_counter() - t0) > max_seconds:
                break
            _visit(child, win_title, depth + 1)

    try:
        with auto.UIAutomationInitializerInThread():
            fg = auto.GetForegroundControl()
            if fg:
                active_title = (fg.Name or "").strip()
                _visit(fg, active_title or "Active Window", 0)

            # Also include Windows Taskbar buttons if budget remains
            if (time.perf_counter() - t0) < max_seconds * 0.8 and len(elements) < max_elements:
                try:
                    taskbar = auto.PaneControl(searchDepth=1, ClassName="Shell_TrayWnd")
                    if taskbar.Exists(0.05, 0):
                        _visit(taskbar, "Taskbar", 0)
                except Exception:
                    pass
    except Exception:
        pass

    return active_title, elements, canvas_rect


def _render_som_image(img: Image.Image, elements: list[UIElement]) -> Image.Image:
    """Draws crisp Set-of-Mark numbered bounding boxes onto a copy of the screenshot."""
    annotated = img.copy()
    draw = ImageDraw.Draw(annotated)
    try:
        font = ImageFont.truetype("segoeui.ttf", 13)
    except Exception:
        font = ImageFont.load_default()

    palette = [
        (99, 102, 241),   # indigo
        (14, 165, 233),   # sky
        (16, 185, 129),   # emerald
        (245, 158, 11),   # amber
        (236, 72, 153),   # pink
    ]

    for el in elements:
        color = palette[(el.id - 1) % len(palette)]
        x1, y1 = el.x, el.y
        x2, y2 = el.x + el.w, el.y + el.h
        draw.rectangle([x1, y1, x2, y2], outline=color, width=2)
        tag = str(el.id)
        tw = max(18, len(tag) * 9 + 8)
        th = 17
        ty = max(0, y1 - th) if y1 >= th else y1
        draw.rectangle([x1, ty, x1 + tw, ty + th], fill=color)
        draw.text((x1 + 4, ty + 1), tag, fill=(255, 255, 255), font=font)

    return annotated


def _encode_jpeg(img: Image.Image, max_width: int = 1280, quality: int = 80) -> tuple[bytes, int, int]:
    w, h = img.size
    if w > max_width:
        scale = max_width / float(w)
        new_w = max_width
        new_h = max(1, int(h * scale))
        resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    else:
        resized = img
        new_w, new_h = w, h

    buf = io.BytesIO()
    resized.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue(), new_w, new_h


def capture_desktop_snapshot(
    *,
    monitor_index: int = 1,
    include_uia: bool = True,
    max_elements: int = 75,
    vlm_max_width: int = 1280,
) -> ScreenSnapshot:
    """
    Captures the Windows desktop + Windows UI Automation elements + Set-of-Mark boxes.
    Designed to run in a worker thread (`asyncio.to_thread`).
    """
    with mss.mss() as sct:
        mons = sct.monitors
        idx = monitor_index if 1 <= monitor_index < len(mons) else 1
        mon = mons[idx]
        shot = sct.grab(mon)
        img = Image.frombytes("RGB", shot.size, shot.rgb)

    mon_left = int(mon["left"])
    mon_top = int(mon["top"])
    mon_w = int(mon["width"])
    mon_h = int(mon["height"])

    active_title, elements, canvas_rect = (
        _collect_uia_elements(mon_left, mon_top, mon_w, mon_h, max_elements=max_elements)
        if include_uia
        else ("", [], None)
    )

    annotated_img = _render_som_image(img, elements) if elements else img

    raw_jpeg, vlm_w, vlm_h = _encode_jpeg(img, max_width=vlm_max_width, quality=82)
    ann_jpeg, _, _ = _encode_jpeg(annotated_img, max_width=vlm_max_width, quality=82)

    return ScreenSnapshot(
        width=mon_w,
        height=mon_h,
        monitor_left=mon_left,
        monitor_top=mon_top,
        active_window=active_title,
        elements=elements,
        raw_jpeg=raw_jpeg,
        annotated_jpeg=ann_jpeg,
        vlm_width=vlm_w,
        vlm_height=vlm_h,
        vlm_raw_b64=base64.b64encode(raw_jpeg).decode("ascii"),
        vlm_annotated_b64=base64.b64encode(ann_jpeg).decode("ascii"),
        captured_at=time.time(),
        canvas_rect=canvas_rect,
    )


def format_elements_prompt(elements: list[UIElement], max_items: int = 60) -> str:
    if not elements:
        return "(No Windows UI Automation elements detected — use direct pixel coordinates x, y.)"
    lines: list[str] = []
    for el in elements[:max_items]:
        lines.append(
            f"[{el.id}] {el.control_type} \"{el.name}\" center=({el.cx},{el.cy}) box=({el.x},{el.y},{el.w}x{el.h})"
        )
    return "\n".join(lines)
