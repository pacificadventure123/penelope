from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageTk

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.operator.live_canvas import (
    LIVE_STATE_PATH,
    SPEED_CONFIG_PATH,
    WINDOW_PID_PATH,
    clamp_paint_speed,
    get_paint_speed_config,
    get_secondary_monitor_bounds,
    open_in_mspaint_safely,
    set_paint_speed_config,
)


def _human_speed_label(speed: float, instant: bool) -> str:
    if instant or speed >= 9.9:
        return "Instant Reveal"
    if speed <= 0.35:
        return f"{speed:.1f}x — Slow Atelier Study"
    if speed <= 0.75:
        return f"{speed:.1f}x — Careful Human Brush"
    if speed <= 1.35:
        return f"{speed:.1f}x — Natural Human Pace"
    if speed <= 3.0:
        return f"{speed:.1f}x — Brisk Studio Pace"
    return f"{speed:.1f}x — Fast Timelapse"


class BrushstrokePlaybackEngine:
    """
    Decomposes any target painting into a classical 4-phase human oil-painting
    progression (Toned Linen -> Charcoal Gesture Sketch -> Broad Oil Blocking ->
    Fine Detail Brushstrokes -> Final Glaze) rendered progressively at whatever
    live human speed the user selects on the Paint Speed Slider.
    """

    def __init__(self, target_img: Image.Image, canvas_w: int, canvas_h: int) -> None:
        self.w = canvas_w
        self.h = canvas_h
        self.target = target_img.convert("RGB").resize((canvas_w, canvas_h), Image.Resampling.LANCZOS)
        self.target_arr = np.asarray(self.target, dtype=np.float32)

        # Warm toned linen imprimatura canvas with subtle organic weave
        rng = np.random.default_rng(17)
        xs = np.linspace(0, 1, canvas_w, dtype=np.float32)[None, :]
        ys = np.linspace(0, 1, canvas_h, dtype=np.float32)[:, None]
        weave = (np.sin(xs * canvas_w * 0.6) * np.sin(ys * canvas_h * 0.6)) * 3.5 + rng.normal(0, 2.2, (canvas_h, canvas_w)).astype(np.float32)
        linen = np.zeros((canvas_h, canvas_w, 3), dtype=np.float32)
        linen[..., 0] = 216.0 + weave
        linen[..., 1] = 203.0 + weave * 0.9
        linen[..., 2] = 182.0 + weave * 0.8
        self.linen_img = Image.fromarray(np.clip(linen, 0, 255).astype(np.uint8), mode="RGB")

        # Raw-umber charcoal contour sketch layer (Phase 1)
        edges = self.target.convert("L").filter(ImageFilter.FIND_EDGES)
        e_arr = np.asarray(edges, dtype=np.float32) / 255.0
        e_arr = np.clip((e_arr - 0.08) * 2.2, 0.0, 1.0)
        sketch = linen * (1.0 - 0.68 * e_arr[..., None]) + np.array([58.0, 42.0, 32.0], dtype=np.float32) * (0.68 * e_arr[..., None])
        self.sketch_img = Image.fromarray(np.clip(sketch, 0, 255).astype(np.uint8), mode="RGB")

        # Build coarse-to-fine painterly brushstroke sequence:
        #   1) Broad underpainting dabs covering background -> torso -> head
        #   2) Medium sculptural modeling strokes
        #   3) Fine detail strokes weighted strongly toward high-gradient features (eyes, lips, hair)
        grad = e_arr
        self.strokes: list[tuple[int, int, int, int, float, tuple[int, int, int], int]] = []
        # Each tuple: (cx, cy, rx, ry, angle_deg, rgb, alpha)

        # Tier 1: Broad oil wash strokes (coarse grid, jittered, top-to-bottom)
        step1 = max(24, min(canvas_w, canvas_h) // 16)
        tier1: list[tuple[int, int, int, int, float, tuple[int, int, int], int]] = []
        for y in range(step1 // 2, canvas_h, step1):
            for x in range(step1 // 2, canvas_w, step1):
                jx = int(np.clip(x + rng.integers(-step1 // 3, step1 // 3 + 1), 0, canvas_w - 1))
                jy = int(np.clip(y + rng.integers(-step1 // 3, step1 // 3 + 1), 0, canvas_h - 1))
                rgb = tuple(int(v) for v in self.target_arr[jy, jx])
                rx = int(step1 * float(rng.uniform(0.82, 1.18)))
                ry = int(step1 * float(rng.uniform(0.45, 0.72)))
                ang = float(rng.uniform(-35, 35))
                tier1.append((jx, jy, rx, ry, ang, rgb, 215))
        # Sort roughly from outer background inward toward face center (just like a classical portraitist!)
        cx0, cy0 = canvas_w * 0.5, canvas_h * 0.42
        tier1.sort(key=lambda s: -((s[0] - cx0) ** 2 + (s[1] - cy0) ** 2))

        # Tier 2: Medium sculptural modeling strokes
        step2 = max(14, min(canvas_w, canvas_h) // 28)
        tier2: list[tuple[int, int, int, int, float, tuple[int, int, int], int]] = []
        for y in range(step2 // 2, canvas_h, step2):
            for x in range(step2 // 2, canvas_w, step2):
                jx = int(np.clip(x + rng.integers(-step2 // 2, step2 // 2 + 1), 0, canvas_w - 1))
                jy = int(np.clip(y + rng.integers(-step2 // 2, step2 // 2 + 1), 0, canvas_h - 1))
                # Focus more medium strokes where color/tonal detail lives
                if grad[jy, jx] < 0.06 and rng.random() > 0.42:
                    continue
                rgb = tuple(int(v) for v in self.target_arr[jy, jx])
                rx = int(step2 * float(rng.uniform(0.68, 1.05)))
                ry = int(step2 * float(rng.uniform(0.36, 0.62)))
                ang = float(rng.uniform(-45, 45))
                tier2.append((jx, jy, rx, ry, ang, rgb, 225))
        # Order gently top-to-bottom across face/subject
        tier2.sort(key=lambda s: (s[1] // 48, s[0] if (s[1] // 48) % 2 == 0 else -s[0]))

        # Tier 3: Fine detail brushwork weighted toward edges (eyes, lashes, nose, lips, hair, highlights)
        ys_hi, xs_hi = np.where(grad > 0.14)
        tier3: list[tuple[int, int, int, int, float, tuple[int, int, int], int]] = []
        if len(xs_hi) > 0:
            n_fine = min(380, len(xs_hi))
            idxs = rng.choice(len(xs_hi), size=n_fine, replace=False)
            for idx in idxs:
                jx, jy = int(xs_hi[idx]), int(ys_hi[idx])
                rgb = tuple(int(v) for v in self.target_arr[jy, jx])
                rx = int(rng.integers(5, 11))
                ry = int(rng.integers(3, 7))
                ang = float(rng.uniform(-55, 55))
                tier3.append((jx, jy, rx, ry, ang, rgb, 240))
            tier3.sort(key=lambda s: (s[1] // 32, s[0]))

        self.strokes = tier1 + tier2 + tier3
        self.total_strokes = max(1, len(self.strokes))
        self.reset()

    def reset(self) -> None:
        self.phase = "sketch"  # sketch -> strokes -> glaze -> done
        self.sketch_progress = 0.0
        self.stroke_idx = 0
        self.glaze_alpha = 0.0
        self.canvas_img = self.linen_img.copy().convert("RGBA")
        self.last_brush_xy: tuple[int, int] | None = None

    def complete_immediately(self) -> Image.Image:
        self.phase = "done"
        self.sketch_progress = 1.0
        self.stroke_idx = self.total_strokes
        self.glaze_alpha = 1.0
        self.last_brush_xy = None
        self.canvas_img = self.target.convert("RGBA")
        return self.target

    def step(self, speed: float) -> tuple[Image.Image, str, float]:
        """Advance playback by one UI tick (~33ms) scaled smoothly by `speed` (0.1..10.0)."""
        if self.phase == "done":
            return self.target, "Finished Masterwork", 1.0

        sp = max(0.1, float(speed))
        if self.phase == "sketch":
            # At 1.0x, charcoal sketch sweeps smoothly across canvas in ~2.2 seconds
            self.sketch_progress = min(1.0, self.sketch_progress + 0.015 * sp)
            reveal_y = int(round(self.h * self.sketch_progress))
            frame = self.linen_img.copy()
            if reveal_y > 0:
                crop = self.sketch_img.crop((0, 0, self.w, reveal_y))
                frame.paste(crop, (0, 0))
            # Moving charcoal pencil tip indicator
            bx = int(self.w * (0.5 + 0.34 * math.sin(self.sketch_progress * 26.0)))
            by = min(self.h - 4, max(4, reveal_y))
            self.last_brush_xy = (bx, by)
            if self.sketch_progress >= 1.0:
                self.canvas_img = self.sketch_img.convert("RGBA")
                self.phase = "strokes"
            return self._draw_brush_cursor(frame, self.last_brush_xy, (70, 50, 38)), "Phase 1/3: Charcoal Gesture Sketch", self.sketch_progress * 0.16

        if self.phase == "strokes":
            # At 1.0x, lay down ~4–6 brushstrokes per 33ms tick (~10 seconds total for all tiers)
            batch = max(1, int(round((self.total_strokes / 260.0) * sp)))
            # Support ultra-slow speeds (<0.4x) by pacing single strokes gently
            if sp < 0.45:
                self._sub_acc = getattr(self, "_sub_acc", 0.0) + sp * 2.2
                if self._sub_acc < 1.0:
                    pct = 0.16 + 0.76 * (self.stroke_idx / float(self.total_strokes))
                    return self._draw_brush_cursor(self.canvas_img.convert("RGB"), self.last_brush_xy, (245, 210, 140)), self._stroke_phase_label(), pct
                self._sub_acc -= 1.0
                batch = 1

            ov = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
            d = ImageDraw.Draw(ov, "RGBA")
            end_idx = min(self.total_strokes, self.stroke_idx + batch)
            last_rgb = (240, 210, 150)
            for i in range(self.stroke_idx, end_idx):
                cx, cy, rx, ry, ang, rgb, alpha = self.strokes[i]
                # Draw angled painterly brush dab polygon (8-point smooth rotated oval)
                rad = math.radians(ang)
                ca, sa = math.cos(rad), math.sin(rad)
                pts = []
                for k in range(10):
                    th = (2.0 * math.pi * k) / 10.0
                    px = math.cos(th) * rx
                    py = math.sin(th) * ry
                    pts.append((cx + px * ca - py * sa, cy + px * sa + py * ca))
                d.polygon(pts, fill=(*rgb, alpha))
                self.last_brush_xy = (cx, cy)
                last_rgb = rgb

            self.canvas_img = Image.alpha_composite(self.canvas_img, ov)
            self.stroke_idx = end_idx
            pct = 0.16 + 0.76 * (self.stroke_idx / float(self.total_strokes))
            if self.stroke_idx >= self.total_strokes:
                self.phase = "glaze"
                self.glaze_alpha = 0.0
            return self._draw_brush_cursor(self.canvas_img.convert("RGB"), self.last_brush_xy, last_rgb), self._stroke_phase_label(), pct

        # Phase 3: Final optical oil glaze into crisp 100% finished portrait
        self.glaze_alpha = min(1.0, self.glaze_alpha + 0.045 * sp)
        blended = Image.blend(self.canvas_img.convert("RGB"), self.target, self.glaze_alpha)
        pct = 0.92 + 0.08 * self.glaze_alpha
        if self.glaze_alpha >= 1.0:
            self.phase = "done"
            self.last_brush_xy = None
            return self.target, "Finished Masterwork", 1.0
        return blended, "Phase 3/3: Final Oil Glaze & Highlights", pct

    def _stroke_phase_label(self) -> str:
        frac = self.stroke_idx / float(self.total_strokes)
        if frac < 0.45:
            return "Phase 2/3: Broad Oil Underpainting"
        return "Phase 2/3: Sculpting Features & Fine Brushwork"

    @staticmethod
    def _draw_brush_cursor(img: Image.Image, xy: tuple[int, int] | None, tip_rgb: tuple[int, int, int]) -> Image.Image:
        if xy is None:
            return img
        out = img.copy()
        d = ImageDraw.Draw(out)
        bx, by = xy
        r = 7
        d.ellipse([bx - r - 2, by - r - 2, bx + r + 2, by + r + 2], outline=(255, 245, 210), width=2)
        d.ellipse([bx - r, by - r, bx + r, by + r], fill=tip_rgb, outline=(25, 25, 30), width=1)
        return out


class LivePaintStudioWindow:
    """
    Dedicated Monitor 2 `Penelope Live Paint Studio` window.
    - ZERO clipboard usage (never pastes into chat!)
    - ZERO AppActivate / SendKeys (never steals keyboard focus while typing!)
    - Live interactive Paint Speed Slider (0.2x Slow Human -> 10x Instant)
    """

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("Penelope Live Paint Studio — Monitor 2 (Zero Focus Steal)")
        self.root.configure(bg="#0d111a")

        # Position cleanly on secondary monitor (auto-detected)
        ml, mt, mw, mh = get_secondary_monitor_bounds()
        win_w = min(840, max(620, int(mw * 0.56)))
        win_h = min(920, max(680, int(mh * 0.90)))
        wx = ml + max(16, (mw - win_w) // 2)
        wy = mt + max(16, (mh - win_h) // 2)
        self.root.geometry(f"{win_w}x{win_h}+{wx}+{wy}")

        self.canvas_area_w = win_w - 36
        self.canvas_area_h = win_h - 170

        self.current_frame_id = ""
        self.current_source_path = ""
        self.current_banner = "Waiting for Penelope to paint..."
        self.engine: BrushstrokePlaybackEngine | None = None
        self.tk_photo: ImageTk.PhotoImage | None = None

        cfg = get_paint_speed_config()
        self.speed_var = tk.DoubleVar(value=float(cfg["speed"]))
        self.instant_var = tk.BooleanVar(value=bool(cfg["instant"]))
        self._last_speed_mtime = 0.0

        self._build_ui()
        self._write_pid()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Start gentle background polling & animation loop (never calls focus_force or lift!)
        self._poll_state()
        self._tick_animation()

    def _write_pid(self) -> None:
        pid_path = ROOT / WINDOW_PID_PATH
        pid_path.parent.mkdir(parents=True, exist_ok=True)
        pid_path.write_text(str(os.getpid()), encoding="utf-8")

    def _on_close(self) -> None:
        try:
            pid_path = ROOT / WINDOW_PID_PATH
            if pid_path.is_file():
                pid_path.unlink(missing_ok=True)
        except Exception:
            pass
        self.root.destroy()

    def _build_ui(self) -> None:
        # Top banner bar
        top = tk.Frame(self.root, bg="#141b29", padx=14, pady=9)
        top.pack(fill=tk.X)

        self.banner_lbl = tk.Label(
            top,
            text=self.current_banner,
            bg="#141b29",
            fg="#eef4ff",
            font=("Segoe UI Semibold", 11),
            anchor="w",
        )
        self.banner_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.phase_lbl = tk.Label(
            top,
            text="Ready",
            bg="#1e2a42",
            fg="#8cd0ff",
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=3,
        )
        self.phase_lbl.pack(side=tk.RIGHT)

        # Main Painting Canvas
        self.canvas = tk.Canvas(
            self.root,
            width=self.canvas_area_w,
            height=self.canvas_area_h,
            bg="#090c12",
            highlightthickness=1,
            highlightbackground="#253149",
        )
        self.canvas.pack(padx=16, pady=10, fill=tk.BOTH, expand=True)
        self.canvas_img_id = self.canvas.create_image(
            self.canvas_area_w // 2, self.canvas_area_h // 2, anchor=tk.CENTER
        )

        # Bottom Control Dock: Paint Speed Slider + Instant Toggle + Replay + Open in MS Paint
        dock = tk.Frame(self.root, bg="#141b29", padx=14, pady=10)
        dock.pack(fill=tk.X, side=tk.BOTTOM)

        # Row 1: Paint Speed Slider
        srow = tk.Frame(dock, bg="#141b29")
        srow.pack(fill=tk.X)

        tk.Label(
            srow,
            text="Paint Speed:",
            bg="#141b29",
            fg="#c9d6f0",
            font=("Segoe UI Semibold", 10),
        ).pack(side=tk.LEFT, padx=(0, 8))

        self.speed_scale = tk.Scale(
            srow,
            from_=0.2,
            to=10.0,
            resolution=0.1,
            orient=tk.HORIZONTAL,
            variable=self.speed_var,
            command=self._on_speed_change,
            bg="#141b29",
            fg="#eef4ff",
            troughcolor="#24304a",
            activebackground="#38bdf8",
            highlightthickness=0,
            showvalue=False,
            length=280,
        )
        self.speed_scale.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))

        self.speed_val_lbl = tk.Label(
            srow,
            text=_human_speed_label(self.speed_var.get(), self.instant_var.get()),
            bg="#141b29",
            fg="#7dd3fc",
            font=("Segoe UI Semibold", 9),
            width=26,
            anchor="w",
        )
        self.speed_val_lbl.pack(side=tk.LEFT)

        # Row 2: Instant checkbox + Replay + Open in MS Paint (zero clipboard!)
        brow = tk.Frame(dock, bg="#141b29", pady=6)
        brow.pack(fill=tk.X)

        tk.Checkbutton(
            brow,
            text="Instant",
            variable=self.instant_var,
            command=self._on_instant_toggle,
            bg="#141b29",
            fg="#dce7fa",
            selectcolor="#1d283d",
            activebackground="#141b29",
            activeforeground="#ffffff",
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT, padx=(0, 12))

        tk.Button(
            brow,
            text="Replay Brushstrokes",
            command=self._on_replay,
            bg="#2563eb",
            fg="#ffffff",
            activebackground="#1d4ed8",
            relief=tk.FLAT,
            padx=12,
            pady=4,
            font=("Segoe UI Semibold", 9),
            cursor="hand2",
        ).pack(side=tk.LEFT, padx=(0, 8))

        tk.Button(
            brow,
            text="Open Clean File in MS Paint",
            command=self._on_open_mspaint,
            bg="#1f293d",
            fg="#dbe7ff",
            activebackground="#2d3c59",
            relief=tk.FLAT,
            padx=12,
            pady=4,
            font=("Segoe UI", 9),
            cursor="hand2",
        ).pack(side=tk.LEFT)

        tk.Label(
            brow,
            text="Zero Clipboard • Zero Focus Steal",
            bg="#141b29",
            fg="#34d399",
            font=("Segoe UI", 8, "bold"),
        ).pack(side=tk.RIGHT)

    def _on_speed_change(self, _val: str) -> None:
        sp = clamp_paint_speed(self.speed_var.get())
        inst = bool(self.instant_var.get())
        self.speed_val_lbl.config(text=_human_speed_label(sp, inst))
        set_paint_speed_config(sp, instant=inst)
        try:
            self._last_speed_mtime = (ROOT / SPEED_CONFIG_PATH).stat().st_mtime
        except Exception:
            pass

    def _on_instant_toggle(self) -> None:
        self._on_speed_change("")
        if self.instant_var.get() and self.engine is not None:
            img = self.engine.complete_immediately()
            self._render_pil(img)
            self.phase_lbl.config(text="Finished (100%)")

    def _on_replay(self) -> None:
        if self.engine is not None:
            if self.instant_var.get():
                self.instant_var.set(False)
                self._on_speed_change("")
            self.engine.reset()

    def _on_open_mspaint(self) -> None:
        if self.current_source_path:
            open_in_mspaint_safely(self.current_source_path)

    def _render_pil(self, img: Image.Image) -> None:
        cw = max(200, self.canvas.winfo_width() or self.canvas_area_w)
        ch = max(200, self.canvas.winfo_height() or self.canvas_area_h)
        self.tk_photo = ImageTk.PhotoImage(img)
        self.canvas.coords(self.canvas_img_id, cw // 2, ch // 2)
        self.canvas.itemconfig(self.canvas_img_id, image=self.tk_photo)

    def _fit_dims(self, src_w: int, src_h: int) -> tuple[int, int]:
        cw = max(240, (self.canvas.winfo_width() or self.canvas_area_w) - 16)
        ch = max(240, (self.canvas.winfo_height() or self.canvas_area_h) - 16)
        scale = min(cw / float(max(1, src_w)), ch / float(max(1, src_h)))
        return max(120, int(round(src_w * scale))), max(120, int(round(src_h * scale)))

    def _load_new_frame(self, state: dict[str, Any]) -> None:
        img_path = Path(str(state.get("image_path") or ""))
        if not img_path.is_file():
            return
        try:
            img = Image.open(img_path).convert("RGB")
            img.load()
        except Exception:
            return

        self.current_frame_id = str(state.get("frame_id") or "")
        self.current_source_path = str(state.get("source_path") or img_path)
        self.current_banner = str(state.get("banner") or img_path.name)
        self.banner_lbl.config(text=self.current_banner)

        fw, fh = self._fit_dims(img.width, img.height)
        self.engine = BrushstrokePlaybackEngine(img, fw, fh)
        if bool(self.instant_var.get()) or float(self.speed_var.get()) >= 9.9:
            done_img = self.engine.complete_immediately()
            self._render_pil(done_img)
            self.phase_lbl.config(text="Finished (100%)")
        else:
            self._render_pil(self.engine.linen_img)
            self.phase_lbl.config(text="Starting Sketch (0%)")

    def _poll_state(self) -> None:
        # Sync speed slider if updated from Penelope Web UI or API
        sp_path = ROOT / SPEED_CONFIG_PATH
        try:
            if sp_path.is_file():
                mt = sp_path.stat().st_mtime
                if mt > self._last_speed_mtime:
                    self._last_speed_mtime = mt
                    cfg = get_paint_speed_config()
                    self.speed_var.set(cfg["speed"])
                    self.instant_var.set(cfg["instant"])
                    self.speed_val_lbl.config(text=_human_speed_label(cfg["speed"], cfg["instant"]))
        except Exception:
            pass

        # Check for new painting published by Penelope
        st_path = ROOT / LIVE_STATE_PATH
        try:
            if st_path.is_file():
                state = json.loads(st_path.read_text(encoding="utf-8"))
                fid = str(state.get("frame_id") or "")
                if fid and fid != self.current_frame_id:
                    self._load_new_frame(state)
        except Exception:
            pass

        self.root.after(150, self._poll_state)

    def _tick_animation(self) -> None:
        if self.engine is not None and self.engine.phase != "done":
            if bool(self.instant_var.get()) or float(self.speed_var.get()) >= 9.9:
                img = self.engine.complete_immediately()
                self._render_pil(img)
                self.phase_lbl.config(text="Finished (100%)")
            else:
                img, label, pct = self.engine.step(float(self.speed_var.get()))
                self._render_pil(img)
                self.phase_lbl.config(text=f"{label} ({int(round(pct * 100))}%)")
        self.root.after(33, self._tick_animation)

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    LivePaintStudioWindow().run()
