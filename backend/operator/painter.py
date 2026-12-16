from __future__ import annotations

import math
import re
from typing import Any

from PIL import Image, ImageDraw

# ---------------------------------------------------------------------------
# Windows 11 MS Paint 20 built-in palette swatches (exact sRGB approximations)
# ---------------------------------------------------------------------------
PAINT_PALETTE_RGB: dict[str, tuple[int, int, int]] = {
    "black": (0, 0, 0),
    "grey": (127, 127, 127),
    "dark red": (136, 0, 21),
    "red": (237, 28, 36),
    "orange": (255, 127, 39),
    "yellow": (255, 242, 0),
    "green": (34, 177, 76),
    "turquoise": (0, 162, 232),
    "indigo": (63, 72, 204),
    "purple": (163, 73, 164),
    "white": (255, 255, 255),
    "light grey": (195, 195, 195),
    "brown": (185, 122, 87),
    "rose": (255, 174, 201),
    "gold": (255, 201, 14),
    "light yellow": (239, 228, 176),
    "lime": (181, 230, 29),
    "light turquoise": (153, 217, 234),
    "blue-grey": (112, 146, 190),
    "lavender": (200, 191, 231),
}

# Extended artistic color dictionary (maps rich names -> exact 24-bit RGB)
ARTIST_COLORS_RGB: dict[str, tuple[int, int, int]] = {
    **PAINT_PALETTE_RGB,
    "gray": (127, 127, 127),
    "dark gray": (58, 62, 68),
    "dark grey": (58, 62, 68),
    "charcoal": (34, 37, 42),
    "asphalt": (52, 56, 64),
    "obsidian": (18, 20, 24),
    "light gray": (195, 195, 195),
    "silver": (208, 214, 222),
    "chrome": (232, 238, 245),
    "warm white": (255, 249, 236),
    "cream": (252, 243, 218),
    "crimson": (188, 20, 34),
    "cherry": (212, 24, 38),
    "maroon": (112, 12, 22),
    "burgundy": (104, 16, 32),
    "scarlet": (232, 36, 28),
    "coral": (255, 112, 92),
    "peach": (255, 186, 142),
    "sunset orange": (255, 108, 44),
    "amber": (255, 178, 24),
    "warm yellow": (255, 232, 120),
    "lemon": (255, 246, 110),
    "navy": (18, 32, 74),
    "midnight": (16, 20, 48),
    "midnight blue": (18, 26, 64),
    "deep blue": (24, 48, 112),
    "royal blue": (38, 86, 202),
    "blue": (46, 104, 214),
    "sky blue": (108, 184, 242),
    "light blue": (152, 212, 248),
    "cyan": (34, 196, 224),
    "teal": (18, 134, 146),
    "dark teal": (14, 78, 92),
    "forest green": (22, 94, 46),
    "pine green": (18, 72, 42),
    "dark green": (18, 84, 38),
    "emerald": (26, 156, 86),
    "olive": (108, 126, 48),
    "mint": (142, 226, 186),
    "dark purple": (72, 32, 98),
    "violet": (118, 56, 168),
    "magenta": (214, 42, 142),
    "pink": (248, 148, 186),
    "dark brown": (88, 50, 28),
    "tan": (208, 172, 128),
    "sand": (234, 208, 162),
    "rust": (168, 64, 32),
    "copper": (196, 104, 58),
}

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


def resolve_color_rgb(spec: Any, default: tuple[int, int, int] = (0, 0, 0)) -> tuple[int, int, int]:
    """Parses '#RRGGBB', '#RGB', [r,g,b], or an artistic/Paint color name into (r, g, b)."""
    if spec is None:
        return default
    if isinstance(spec, (list, tuple)) and len(spec) >= 3:
        try:
            return (
                max(0, min(255, int(spec[0]))),
                max(0, min(255, int(spec[1]))),
                max(0, min(255, int(spec[2]))),
            )
        except (TypeError, ValueError):
            return default
    s = str(spec).strip()
    if not s:
        return default
    m = _HEX_RE.match(s)
    if m:
        hx = m.group(1)
        if len(hx) == 3:
            hx = "".join(c * 2 for c in hx)
        return int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
    low = s.lower().replace("_", " ").strip()
    if low in ARTIST_COLORS_RGB:
        return ARTIST_COLORS_RGB[low]
    for k, rgb in ARTIST_COLORS_RGB.items():
        if low in k or k in low:
            return rgb
    return default


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def nearest_paint_swatch(rgb: tuple[int, int, int]) -> tuple[str, float]:
    """Returns the closest built-in MS Paint swatch name and Euclidean RGB distance."""
    best_name = "black"
    best_dist = 1e9
    r, g, b = rgb
    for name, (pr, pg, pb) in PAINT_PALETTE_RGB.items():
        d = math.sqrt((r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2)
        if d < best_dist:
            best_dist = d
            best_name = name
    return best_name, best_dist


def lerp_rgb(
    c1: tuple[int, int, int], c2: tuple[int, int, int], t: float
) -> tuple[int, int, int]:
    tt = max(0.0, min(1.0, float(t)))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * tt)),
        int(round(c1[1] + (c2[1] - c1[1]) * tt)),
        int(round(c1[2] + (c2[2] - c1[2]) * tt)),
    )


# ---------------------------------------------------------------------------
# Smooth curve & spline evaluators (operating in canvas100 float coordinates)
# ---------------------------------------------------------------------------
def eval_cubic_bezier(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    steps: int = 20,
) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    n = max(4, steps)
    for i in range(n + 1):
        t = i / float(n)
        u = 1.0 - t
        x = (u**3) * p0[0] + 3 * (u**2) * t * p1[0] + 3 * u * (t**2) * p2[0] + (t**3) * p3[0]
        y = (u**3) * p0[1] + 3 * (u**2) * t * p1[1] + 3 * u * (t**2) * p2[1] + (t**3) * p3[1]
        pts.append((x, y))
    return pts


def eval_catmull_rom(
    pts: list[tuple[float, float]], *, closed: bool = False, samples_per_seg: int = 10
) -> list[tuple[float, float]]:
    """Evaluates a smooth C1 Catmull-Rom spline passing directly through all control points."""
    if len(pts) < 3:
        return list(pts)
    n = len(pts)
    out: list[tuple[float, float]] = []
    seg_count = n if closed else (n - 1)
    s_n = max(4, samples_per_seg)

    def _get(idx: int) -> tuple[float, float]:
        if closed:
            return pts[idx % n]
        return pts[max(0, min(n - 1, idx))]

    for i in range(seg_count):
        p0 = _get(i - 1)
        p1 = _get(i)
        p2 = _get(i + 1)
        p3 = _get(i + 2)
        for j in range(s_n):
            t = j / float(s_n)
            t2 = t * t
            t3 = t2 * t
            x = 0.5 * (
                (2.0 * p1[0])
                + (-p0[0] + p2[0]) * t
                + (2.0 * p0[0] - 5.0 * p1[0] + 4.0 * p2[0] - p3[0]) * t2
                + (-p0[0] + 3.0 * p1[0] - 3.0 * p2[0] + p3[0]) * t3
            )
            y = 0.5 * (
                (2.0 * p1[1])
                + (-p0[1] + p2[1]) * t
                + (2.0 * p0[1] - 5.0 * p1[1] + 4.0 * p2[1] - p3[1]) * t2
                + (-p0[1] + 3.0 * p1[1] - 3.0 * p2[1] + p3[1]) * t3
            )
            out.append((x, y))
    if closed and out:
        out.append(out[0])
    elif pts:
        out.append(pts[-1])
    return out


def eval_rounded_rect_pts(
    x: float, y: float, w: float, h: float, radius: float = 3.0, corner_steps: int = 6
) -> list[tuple[float, float]]:
    r = max(0.0, min(float(radius), w * 0.45, h * 0.45))
    if r <= 0.1:
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
    corners = [
        (x + w - r, y + r, -90.0, 0.0),
        (x + w - r, y + h - r, 0.0, 90.0),
        (x + r, y + h - r, 90.0, 180.0),
        (x + r, y + r, 180.0, 270.0),
    ]
    pts: list[tuple[float, float]] = []
    for cx, cy, a0, a1 in corners:
        for i in range(corner_steps + 1):
            ang = math.radians(a0 + (a1 - a0) * (i / float(corner_steps)))
            pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    pts.append(pts[0])
    return pts


def expand_painterly_strokes(strokes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Expands high-level artistic primitives (`gradient_rect`, `bezier`, `rounded_rect`,
    `glow`, `shading_band`, smooth `polygon`/`polyline`) into normalized primitive strokes
    (`polyline`, `rect`, `circle`, `ellipse`, `arc`, `line`, `fill`) with explicit
    `#RRGGBB` colors, `opacity` (0.05..1.0), and `brush_size`.
    """
    out: list[dict[str, Any]] = []
    for raw in strokes:
        if not isinstance(raw, dict):
            continue
        stype = str(raw.get("type") or "polyline").strip().lower()
        opacity = max(0.05, min(1.0, float(raw.get("opacity", 1.0))))
        brush = raw.get("brush_size")
        color_spec = raw.get("color_name") or raw.get("color") or ""
        fill_spec = raw.get("fill_color") or ""

        if stype == "gradient_rect":
            x = float(raw.get("x", 0.0))
            y = float(raw.get("y", 0.0))
            w = float(raw.get("w", 100.0))
            h = float(raw.get("h", 50.0))
            c_top = resolve_color_rgb(raw.get("color_top") or raw.get("color_start") or color_spec or "#1b2845")
            c_bot = resolve_color_rgb(raw.get("color_bottom") or raw.get("color_end") or fill_spec or "#ff7b54")
            c_mid = resolve_color_rgb(raw.get("color_mid")) if raw.get("color_mid") else None
            bands = max(8, min(int(raw.get("bands", 20)), 32))
            bh = h / float(bands)
            for i in range(bands):
                t = i / float(max(1, bands - 1))
                if c_mid is not None:
                    rgb = lerp_rgb(c_top, c_mid, t * 2.0) if t < 0.5 else lerp_rgb(c_mid, c_bot, (t - 0.5) * 2.0)
                else:
                    rgb = lerp_rgb(c_top, c_bot, t)
                hx = rgb_to_hex(rgb)
                out.append(
                    {
                        "type": "rect",
                        "x": x,
                        "y": y + i * bh,
                        "w": w,
                        "h": bh + (0.6 if i < bands - 1 else 0.0),
                        "fill_color": hx,
                        "color_name": "",
                        "no_outline": True,
                        "opacity": opacity,
                        "brush_size": brush or 4.0,
                    }
                )
            continue

        if stype == "glow":
            cx = float(raw.get("cx", raw.get("x", 50.0)))
            cy = float(raw.get("cy", raw.get("y", 50.0)))
            r_max = min(22.0, float(raw.get("r", raw.get("rx", 10.0))))
            ry_max = raw.get("ry")
            layers = max(6, min(int(raw.get("layers", 8)), 10))
            base_rgb = resolve_color_rgb(color_spec or fill_spec or "#fff2a6")
            core_rgb = resolve_color_rgb(raw.get("core_color") or "#ffffff")
            base_op = max(0.05, min(0.55, float(raw.get("opacity", 0.22))))
            for i in range(layers):
                t = i / float(max(1, layers - 1))
                frac = 1.0 - (i / float(layers))  # outer -> inner
                layer_op = min(0.88, base_op * (0.20 + 0.95 * (t ** 1.65)))
                rgb = lerp_rgb(base_rgb, core_rgb, t ** 1.9)
                item: dict[str, Any] = {
                    "type": "ellipse" if ry_max is not None else "circle",
                    "cx": cx,
                    "cy": cy,
                    "fill_color": rgb_to_hex(rgb),
                    "color_name": "",
                    "no_outline": True,
                    "opacity": round(layer_op, 2),
                }
                if ry_max is not None:
                    item["rx"] = max(0.6, r_max * frac)
                    item["ry"] = max(0.6, float(ry_max) * frac)
                else:
                    item["r"] = max(0.6, r_max * frac)
                out.append(item)
            continue

        if stype == "rounded_rect":
            pts = eval_rounded_rect_pts(
                float(raw.get("x", 20.0)),
                float(raw.get("y", 40.0)),
                float(raw.get("w", 40.0)),
                float(raw.get("h", 20.0)),
                float(raw.get("radius", 3.5)),
            )
            out.append(
                {
                    "type": "polyline",
                    "points": [[round(p[0], 2), round(p[1], 2)] for p in pts],
                    "closed": True,
                    "color_name": color_spec,
                    "fill_color": fill_spec,
                    "no_outline": bool(raw.get("no_outline", False)),
                    "brush_size": brush,
                    "opacity": opacity,
                }
            )
            continue

        if stype in {"bezier", "spline", "shading_band"}:
            raw_pts = [
                (float(p[0]), float(p[1]))
                for p in (raw.get("points") or [])
                if isinstance(p, (list, tuple)) and len(p) >= 2
            ]
            if len(raw_pts) < 2:
                continue
            # shading_band is an open translucent brush ribbon unless closed=True is explicitly requested
            is_band = stype == "shading_band"
            closed = bool(raw.get("closed")) or (bool(fill_spec) and not is_band)
            if stype == "bezier" and len(raw_pts) == 4 and not closed:
                eval_pts = eval_cubic_bezier(raw_pts[0], raw_pts[1], raw_pts[2], raw_pts[3], steps=22)
            elif len(raw_pts) >= 3:
                eval_pts = eval_catmull_rom(raw_pts, closed=closed, samples_per_seg=8)
            else:
                eval_pts = raw_pts
            out.append(
                {
                    "type": "polyline",
                    "points": [[round(p[0], 2), round(p[1], 2)] for p in eval_pts],
                    "closed": closed,
                    "color_name": color_spec or (fill_spec if is_band else ""),
                    "fill_color": "" if is_band and not closed else fill_spec,
                    "no_outline": bool(raw.get("no_outline", False)) and not is_band,
                    "brush_size": brush or (10.0 if is_band else None),
                    "opacity": opacity if not is_band else min(opacity, 0.42),
                }
            )
            continue

        if stype in {"polyline", "polygon", "filled_polygon"} and bool(raw.get("smooth")):
            raw_pts = [
                (float(p[0]), float(p[1]))
                for p in (raw.get("points") or [])
                if isinstance(p, (list, tuple)) and len(p) >= 2
            ]
            closed = bool(raw.get("closed")) or stype in {"polygon", "filled_polygon"} or bool(fill_spec)
            eval_pts = eval_catmull_rom(raw_pts, closed=closed, samples_per_seg=8) if len(raw_pts) >= 3 else raw_pts
            out.append(
                {
                    **raw,
                    "type": "polyline",
                    "points": [[round(p[0], 2), round(p[1], 2)] for p in eval_pts],
                    "closed": closed,
                    "opacity": opacity,
                }
            )
            continue

        out.append({**raw, "opacity": opacity})
    return out


# ---------------------------------------------------------------------------
# Fast Offscreen MS Paint Simulator (PIL RGBA alpha-composited, 2x SSAA)
# ---------------------------------------------------------------------------
def _draw_thick_polyline(
    draw: ImageDraw.ImageDraw,
    pts: list[tuple[float, float]],
    rgba: tuple[int, int, int, int],
    width: int,
) -> None:
    if len(pts) < 2:
        return
    w = max(1, int(width))
    draw.line(pts, fill=rgba, width=w, joint="curve")
    # Round caps & joints matching MS Paint's round Brush tip
    r = w / 2.0
    if r >= 1.5:
        for px, py in pts:
            draw.ellipse([px - r, py - r, px + r, py + r], fill=rgba)


def render_strokes_offscreen(
    strokes: list[dict[str, Any]],
    *,
    width: int = 1200,
    height: int = 600,
    default_brush: float = 5.0,
    bg_color: tuple[int, int, int] = (255, 255, 255),
) -> tuple[Image.Image, dict[str, Any]]:
    """
    Renders a `canvas100` painterly stroke program onto an offscreen MS Paint canvas
    with authentic alpha-composited Opacity layers, round-cap brushes, and 2x antialiasing.
    Runs in ~0.08s so local Vision Critic loops can iterate rapidly without hijacking the mouse.
    """
    expanded = expand_painterly_strokes(strokes)
    scale = 2  # 2x supersampling for crisp, silky curves
    sw, sh = width * scale, height * scale
    canvas = Image.new("RGBA", (sw, sh), (*bg_color, 255))

    unit_r = min(sw, sh) / 100.0
    brush_scale = (min(width, height) / 550.0) * scale

    def _pt(x: float, y: float) -> tuple[float, float]:
        return (x / 100.0) * sw, (y / 100.0) * sh

    drawn_count = 0
    fill_count = 0
    unique_colors: set[str] = set()

    for st in expanded:
        stype = str(st.get("type") or "polyline").strip().lower()
        opacity = max(0.05, min(1.0, float(st.get("opacity", 1.0))))
        alpha = int(round(opacity * 255))
        color_spec = str(st.get("color_name") or st.get("color") or "").strip()
        fill_spec = str(st.get("fill_color") or "").strip()
        no_outline = bool(st.get("no_outline", False))
        auto_fill = fill_spec or (color_spec if stype.startswith("filled_") else "")
        b_px = max(2, int(round(float(st.get("brush_size") or default_brush) * brush_scale)))

        pts: list[tuple[float, float]] = []
        poly_pts: list[tuple[float, float]] | None = None
        ellipse_bbox: list[float] | None = None

        if stype in {"polyline", "polygon", "filled_polygon"}:
            raw_pts = st.get("points") or []
            for p in raw_pts:
                if isinstance(p, (list, tuple)) and len(p) >= 2:
                    pts.append(_pt(float(p[0]), float(p[1])))
            closed = bool(st.get("closed")) or stype in {"polygon", "filled_polygon"} or bool(auto_fill)
            if closed and len(pts) >= 3:
                poly_pts = list(pts)
                if pts[-1] != pts[0]:
                    pts.append(pts[0])
        elif stype == "line":
            pts = [
                _pt(float(st.get("x1", 0)), float(st.get("y1", 0))),
                _pt(float(st.get("x2", 0)), float(st.get("y2", 0))),
            ]
        elif stype in {"rect", "filled_rect"}:
            rx = float(st.get("x", 0))
            ry = float(st.get("y", 0))
            rw = float(st.get("w", 20))
            rh = float(st.get("h", 20))
            p1 = _pt(rx, ry)
            p2 = _pt(rx + rw, ry)
            p3 = _pt(rx + rw, ry + rh)
            p4 = _pt(rx, ry + rh)
            pts = [p1, p2, p3, p4, p1]
            poly_pts = [p1, p2, p3, p4]
        elif stype in {"circle", "ellipse", "arc", "filled_circle", "filled_ellipse"}:
            cx, cy = _pt(float(st.get("cx", 50)), float(st.get("cy", 50)))
            has_ry = "ry" in st and st.get("ry") is not None
            rx_raw = float(st.get("rx", st.get("r", 10)))
            if has_ry:
                rx_px = (rx_raw / 100.0) * sw
                ry_px = (float(st["ry"]) / 100.0) * sh
            else:
                rx_px = ry_px = rx_raw * unit_r
            angle_deg = float(st.get("angle", 0.0))
            a0 = float(st.get("start_deg", 0.0))
            a1 = float(st.get("end_deg", 360.0))
            segs = max(24, min(int(st.get("segments", 40)), 72))
            ca = math.cos(math.radians(angle_deg))
            sa = math.sin(math.radians(angle_deg))
            for i in range(segs + 1):
                ang = math.radians(a0 + (a1 - a0) * (i / float(segs)))
                lx = rx_px * math.cos(ang)
                ly = ry_px * math.sin(ang)
                pts.append((cx + lx * ca - ly * sa, cy + lx * sa + ly * ca))
            if abs(a1 - a0) >= 359.0:
                if abs(angle_deg) < 0.1:
                    ellipse_bbox = [cx - rx_px, cy - ry_px, cx + rx_px, cy + ry_px]
                else:
                    poly_pts = list(pts[:-1])

        layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        ldraw = ImageDraw.Draw(layer)
        drew_anything = False

        if auto_fill:
            frgb = resolve_color_rgb(auto_fill)
            unique_colors.add(rgb_to_hex(frgb))
            if ellipse_bbox is not None:
                ldraw.ellipse(ellipse_bbox, fill=(*frgb, alpha))
                fill_count += 1
                drew_anything = True
            elif poly_pts is not None and len(poly_pts) >= 3:
                ldraw.polygon(poly_pts, fill=(*frgb, alpha))
                fill_count += 1
                drew_anything = True

        if not no_outline and len(pts) >= 2 and (color_spec or not auto_fill):
            orgb = resolve_color_rgb(color_spec or auto_fill or "#000000")
            unique_colors.add(rgb_to_hex(orgb))
            _draw_thick_polyline(ldraw, pts, (*orgb, alpha), b_px)
            drew_anything = True

        if drew_anything:
            canvas = Image.alpha_composite(canvas, layer)
            drawn_count += 1

    final_img = canvas.convert("RGB").resize((width, height), Image.Resampling.LANCZOS)

    # Quick non-white pixel coverage metric
    thumb = final_img.resize((120, 60), Image.Resampling.BILINEAR)
    px = list(thumb.getdata())
    non_white = sum(1 for r, g, b in px if (r < 245 or g < 245 or b < 245))
    coverage_pct = round((non_white / float(len(px))) * 100.0, 1)

    return final_img, {
        "input_strokes": len(strokes),
        "expanded_strokes": len(expanded),
        "drawn_ops": drawn_count,
        "filled_ops": fill_count,
        "unique_colors": len(unique_colors),
        "coverage_pct": coverage_pct,
    }
