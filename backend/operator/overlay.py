from __future__ import annotations

import ctypes
import queue
import threading
from typing import Any


class DesktopOverlayHUD:
    """
    Skydive-style lightweight click-through transparent Windows overlay HUD.
    Briefly highlights the exact target box / click reticle + action caption directly on screen
    without stealing window focus or blocking mouse clicks.
    """

    def __init__(self) -> None:
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._running = False
        self._lock = threading.Lock()

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._running = True
            self._thread = threading.Thread(
                target=self._run_loop, name="penelope-hud-overlay", daemon=True
            )
            self._thread.start()

    def show_target(
        self,
        *,
        x: int,
        y: int,
        label: str,
        box: tuple[int, int, int, int] | None = None,
        color: str = "#38bdf8",
        duration_ms: int = 1250,
    ) -> None:
        self._ensure_thread()
        try:
            self._queue.put_nowait(
                {
                    "type": "highlight",
                    "x": int(x),
                    "y": int(y),
                    "label": str(label)[:72],
                    "box": box,
                    "color": color,
                    "duration_ms": int(duration_ms),
                }
            )
        except Exception:
            pass

    def hide(self) -> None:
        try:
            self._queue.put_nowait({"type": "hide"})
        except Exception:
            pass

    def _run_loop(self) -> None:
        try:
            import tkinter as tk
        except Exception:
            return

        try:
            root = tk.Tk()
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            transparent_key = "#010203"
            root.configure(bg=transparent_key)
            root.attributes("-transparentcolor", transparent_key)

            # Span the entire Windows virtual screen (supports dual monitors & negative coords!)
            try:
                vx = int(ctypes.windll.user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
                vy = int(ctypes.windll.user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
                sw = int(ctypes.windll.user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
                sh = int(ctypes.windll.user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN
                if sw <= 0 or sh <= 0:
                    raise ValueError("Invalid virtual screen metrics")
            except Exception:
                vx, vy = 0, 0
                sw = root.winfo_screenwidth()
                sh = root.winfo_screenheight()

            geo_x = f"+{vx}" if vx >= 0 else f"{vx}"
            geo_y = f"+{vy}" if vy >= 0 else f"{vy}"
            root.geometry(f"{sw}x{sh}{geo_x}{geo_y}")

            canvas = tk.Canvas(
                root,
                width=sw,
                height=sh,
                bg=transparent_key,
                highlightthickness=0,
                bd=0,
            )
            canvas.pack(fill="both", expand=True)
            root.update_idletasks()

            # Make window click-through & non-focus-stealing via Win32 extended styles
            try:
                hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
                GWL_EXSTYLE = -20
                WS_EX_LAYERED = 0x00080000
                WS_EX_TRANSPARENT = 0x00000020
                WS_EX_NOACTIVATE = 0x08000000
                WS_EX_TOOLWINDOW = 0x00000080
                style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                ctypes.windll.user32.SetWindowLongW(
                    hwnd,
                    GWL_EXSTYLE,
                    style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
                )
            except Exception:
                pass

            root.withdraw()
            hide_job: list[str | None] = [None]

            def _clear() -> None:
                canvas.delete("all")
                root.withdraw()

            def _poll() -> None:
                if not self._running:
                    root.destroy()
                    return
                try:
                    while True:
                        msg = self._queue.get_nowait()
                        if msg is None:
                            root.destroy()
                            return
                        if msg.get("type") == "hide":
                            _clear()
                            continue
                        if msg.get("type") == "highlight":
                            if hide_job[0]:
                                try:
                                    root.after_cancel(hide_job[0])
                                except Exception:
                                    pass
                                hide_job[0] = None

                            canvas.delete("all")
                            x = int(msg["x"]) - vx
                            y = int(msg["y"]) - vy
                            color = str(msg.get("color") or "#38bdf8")
                            label = str(msg.get("label") or "Penelope Pilot")
                            box = msg.get("box")

                            # Draw element bounding box if known
                            if box and len(box) == 4:
                                bx, by, bw, bh = box
                                bx -= vx
                                by -= vy
                                canvas.create_rectangle(
                                    bx - 2,
                                    by - 2,
                                    bx + bw + 2,
                                    by + bh + 2,
                                    outline=color,
                                    width=3,
                                )

                            # Target reticle rings
                            canvas.create_oval(
                                x - 18, y - 18, x + 18, y + 18, outline=color, width=3
                            )
                            canvas.create_oval(
                                x - 6, y - 6, x + 6, y + 6, fill=color, outline="#ffffff", width=2
                            )

                            # Floating action pill
                            pill_w = min(420, max(150, len(label) * 7 + 28))
                            px = min(max(12, x + 22), max(12, sw - pill_w - 12))
                            py = max(12, y - 34) if y > 56 else min(sh - 44, y + 24)
                            canvas.create_rectangle(
                                px, py, px + pill_w, py + 28, fill="#0f172a", outline=color, width=2
                            )
                            canvas.create_text(
                                px + 12,
                                py + 14,
                                text=label,
                                fill="#f8fafc",
                                anchor="w",
                                font=("Segoe UI", 10, "bold"),
                            )
                            root.deiconify()
                            dur = max(400, int(msg.get("duration_ms") or 1250))
                            hide_job[0] = root.after(dur, _clear)
                except queue.Empty:
                    pass
                root.after(40, _poll)

            root.after(40, _poll)
            root.mainloop()
        except Exception:
            pass
