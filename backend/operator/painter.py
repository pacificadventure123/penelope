from __future__ import annotations

import math
import random
import re
from typing import Any

from PIL import Image, ImageDraw, ImageFilter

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
    "asphalt": (44, 48, 56),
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
    "midnight": (14, 18, 44),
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
    "pine green": (16, 56, 36),
    "dark green": (18, 72, 36),
    "emerald": (26, 156, 86),
    "olive": (108, 126, 48),
    "mint": (142, 226, 186),
    "dark purple": (64, 28, 92),
    "violet": (118, 56, 168),
    "magenta": (214, 42, 142),
    "pink": (248, 148, 186),
    "dark brown": (82, 46, 26),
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
    steps: int = 24,
) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    n = max(6, steps)
    for i in range(n + 1):
        t = i / float(n)
        u = 1.0 - t
        x = (u**3) * p0[0] + 3 * (u**2) * t * p1[0] + 3 * u * (t**2) * p2[0] + (t**3) * p3[0]
        y = (u**3) * p0[1] + 3 * (u**2) * t * p1[1] + 3 * u * (t**2) * p2[1] + (t**3) * p3[1]
        pts.append((x, y))
    return pts


def eval_catmull_rom(
    pts: list[tuple[float, float]], *, closed: bool = False, samples_per_seg: int = 12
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
    x: float, y: float, w: float, h: float, radius: float = 3.0, corner_steps: int = 8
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


def expand_painterly_strokes(
    strokes: list[dict[str, Any]], *, for_live_paint: bool = False
) -> list[dict[str, Any]]:
    """
    Expands high-level artistic primitives (`gradient_rect`, `bezier`, `rounded_rect`,
    `glow`, `shading_band`, `spoked_wheel`, `pine_tree`, `starfield`, `water_ripples`,
    `cloud_cluster`) into normalized strokes (`polyline`, `rect`, `circle`, `ellipse`,
    `arc`, `line`, `gradient_rect`, `fill`) with `#RRGGBB`, `opacity`, `softness`,
    `fill_gradient`, and `brush_size`.
    """
    out: list[dict[str, Any]] = []
    for idx_s, raw in enumerate(strokes):
        if not isinstance(raw, dict):
            continue
        stype = str(raw.get("type") or "polyline").strip().lower()
        opacity = max(0.03, min(1.0, float(raw.get("opacity", 1.0))))
        softness = max(0.0, min(1.0, float(raw.get("softness", 0.0))))
        brush = raw.get("brush_size")
        color_spec = raw.get("color_name") or raw.get("color") or ""
        fill_spec = raw.get("fill_color") or ""
        fill_grad = raw.get("fill_gradient")

        if stype == "gradient_rect":
            if not for_live_paint:
                # Offscreen simulator renders silky pixel-exact smooth gradients (zero banding!)
                out.append({**raw, "opacity": opacity, "softness": softness})
                continue
            x = float(raw.get("x", 0.0))
            y = float(raw.get("y", 0.0))
            w = float(raw.get("w", 100.0))
            h = float(raw.get("h", 50.0))
            c_top = resolve_color_rgb(raw.get("color_top") or raw.get("color_start") or color_spec or "#1b2845")
            c_bot = resolve_color_rgb(raw.get("color_bottom") or raw.get("color_end") or fill_spec or "#ff7b54")
            c_mid = resolve_color_rgb(raw.get("color_mid")) if raw.get("color_mid") else None
            bands = max(6, min(int(raw.get("bands", 10)), 14))
            bh = h / float(bands)
            for i in range(bands):
                t = i / float(max(1, bands - 1))
                if c_mid is not None:
                    rgb = lerp_rgb(c_top, c_mid, t * 2.0) if t < 0.5 else lerp_rgb(c_mid, c_bot, (t - 0.5) * 2.0)
                else:
                    rgb = lerp_rgb(c_top, c_bot, t)
                out.append(
                    {
                        "type": "rect",
                        "x": x,
                        "y": y + i * bh,
                        "w": w,
                        "h": bh + (0.6 if i < bands - 1 else 0.0),
                        "fill_color": rgb_to_hex(rgb),
                        "color_name": "",
                        "no_outline": True,
                        "opacity": opacity,
                        "brush_size": brush or 4.0,
                    }
                )
            continue

        if stype == "glow":
            if not for_live_paint:
                # Offscreen simulator renders continuous silky radial gradient glow (ZERO rings!)
                out.append({**raw, "opacity": opacity, "softness": softness})
                continue
            cx = float(raw.get("cx", raw.get("x", 50.0)))
            cy = float(raw.get("cy", raw.get("y", 50.0)))
            r_max = min(28.0, float(raw.get("r", raw.get("rx", 10.0))))
            ry_max = raw.get("ry")
            layers = max(4, min(int(raw.get("layers", 6)), 10))
            base_rgb = resolve_color_rgb(color_spec or fill_spec or "#fff2a6")
            core_rgb = resolve_color_rgb(raw.get("core_color") or "#ffffff")
            base_op = max(0.05, min(0.75, float(raw.get("opacity", 0.30))))
            for i in range(layers):
                t = i / float(max(1, layers - 1))
                frac = 1.0 - (i / float(layers))
                layer_op = min(0.92, base_op * (0.22 + 0.95 * (t**1.6)))
                rgb = lerp_rgb(base_rgb, core_rgb, t**1.8)
                item: dict[str, Any] = {
                    "type": "ellipse" if ry_max is not None else "circle",
                    "cx": cx,
                    "cy": cy,
                    "fill_color": rgb_to_hex(rgb),
                    "color_name": "",
                    "no_outline": True,
                    "opacity": round(layer_op, 2),
                    "softness": max(softness, 0.45 * (1.0 - t * 0.6)),
                }
                if ry_max is not None:
                    item["rx"] = max(0.5, r_max * frac)
                    item["ry"] = max(0.5, float(ry_max) * frac)
                else:
                    item["r"] = max(0.5, r_max * frac)
                out.append(item)
            continue

        if stype == "foliage_cluster":
            # Painterly botanical canopy: gnarled dark bough + twigs + dense dappled leaf dabs!
            cx = float(raw.get("cx", 20.0))
            cy = float(raw.get("cy", 20.0))
            rx = float(raw.get("rx", 14.0))
            ry = float(raw.get("ry", 10.0))
            colors_list = list(raw.get("colors") or ["#5e1110", "#8c1d18", "#c83e2b", "#e86a24", "#f5b841"])
            count = max(36, min(int(raw.get("count", 72)), 110))
            rng = random.Random(int(raw.get("seed", 101 + idx_s)))
            # Draw gnarled dark wooden branch originating from nearest edge (left or right)
            edge_x = 0.0 if cx < 50.0 else 100.0
            mid_x = edge_x * 0.35 + cx * 0.65
            mid_y = cy - ry * 0.15
            out.append({
                "type": "polyline",
                "points": [[round(edge_x, 2), round(cy - ry * 0.35, 2)], [round(mid_x, 2), round(mid_y, 2)], [round(cx + (rx * 0.45 if cx < 50 else -rx * 0.45), 2), round(cy + ry * 0.2, 2)]],
                "closed": False, "color_name": "#241614", "brush_size": 4.2, "opacity": 0.92,
            })
            for b_i in range(4):
                bx1 = mid_x + rng.uniform(-rx * 0.4, rx * 0.4)
                by1 = mid_y + rng.uniform(-ry * 0.25, ry * 0.25)
                bx2 = bx1 + rng.uniform(-rx * 0.55, rx * 0.55)
                by2 = by1 + rng.uniform(-ry * 0.45, ry * 0.55)
                out.append({
                    "type": "line", "x1": round(bx1, 2), "y1": round(by1, 2),
                    "x2": round(bx2, 2), "y2": round(by2, 2),
                    "color_name": "#2d1a16", "brush_size": 1.8, "opacity": 0.85,
                })
            # Layered back-to-front organic pointed maple leaves (dark core -> bright sunlit outer tips)
            for i in range(count):
                t = i / float(max(1, count - 1))
                ang = rng.uniform(0.0, math.tau)
                dist = (rng.random() ** 0.62) * (0.72 + 0.38 * t)
                lx = cx + math.cos(ang) * rx * dist
                ly = cy + math.sin(ang) * ry * dist
                lr = rng.uniform(1.1, max(2.1, min(rx, ry) * (0.24 - 0.08 * t)))
                leaf_a = rng.uniform(0.0, math.tau)
                ca, sa = math.cos(leaf_a), math.sin(leaf_a)
                # Pointed tapered leaf diamond (aspect-corrected 2:1)
                pts_leaf = [
                    [round(lx + (lr * 0.68) * ca, 2), round(ly + (lr * 1.35) * sa, 2)],
                    [round(lx - (lr * 0.34) * sa, 2), round(ly + (lr * 0.62) * ca, 2)],
                    [round(lx - (lr * 0.68) * ca, 2), round(ly - (lr * 1.35) * sa, 2)],
                    [round(lx + (lr * 0.34) * sa, 2), round(ly - (lr * 0.62) * ca, 2)],
                ]
                c_idx = min(len(colors_list) - 1, int(t * len(colors_list)))
                col = str(colors_list[c_idx])
                out.append({
                    "type": "polygon",
                    "points": pts_leaf,
                    "fill_color": col, "no_outline": True,
                    "opacity": round(min(1.0, opacity * rng.uniform(0.74, 0.98)), 2),
                    "softness": 0.0,
                })
            continue

        if stype == "mist_band":
            if not for_live_paint:
                out.append({**raw, "opacity": opacity, "softness": softness})
                continue
            y0 = float(raw.get("y_top", 54.0))
            y1 = float(raw.get("y_bottom", 68.0))
            out.append({
                "type": "rect", "x": 0.0, "y": y0, "w": 100.0, "h": max(1.0, y1 - y0),
                "fill_color": str(raw.get("color_name") or "#ffdcc2"),
                "no_outline": True, "opacity": min(0.32, opacity), "softness": 0.65,
            })
            continue

        if stype == "light_beam":
            if not for_live_paint:
                out.append({**raw, "opacity": opacity, "softness": softness})
                continue
            x0, y0 = float(raw.get("x0", 25.0)), float(raw.get("y0", 25.0))
            x1, y1 = float(raw.get("x1", 95.0)), float(raw.get("y1", 15.0))
            dx, dy = x1 - x0, y1 - y0
            ln = max(1.0, math.hypot(dx, dy))
            nx, ny = -dy / ln, dx / ln
            ws = float(raw.get("width_start", 3.0)) * 0.5
            we = float(raw.get("width_end", 24.0)) * 0.5
            out.append({
                "type": "polygon",
                "points": [
                    [round(x0 + nx * ws * 0.5, 2), round(y0 + ny * ws, 2)],
                    [round(x1 + nx * we * 0.5, 2), round(y1 + ny * we, 2)],
                    [round(x1 - nx * we * 0.5, 2), round(y1 - ny * we, 2)],
                    [round(x0 - nx * ws * 0.5, 2), round(y0 - ny * ws, 2)],
                ],
                "fill_color": str(raw.get("color_name") or "#ffe89c"),
                "no_outline": True,
                "opacity": min(0.35, opacity),
                "softness": 0.45,
            })
            continue

        if stype == "reflect_region":
            if not for_live_paint:
                out.append({**raw, "opacity": opacity})
            continue

        if stype == "crescent_moon_shape":
            if not for_live_paint:
                out.append({**raw, "opacity": opacity})
                continue
            out.append({
                "type": "circle",
                "cx": float(raw.get("cx", 80.0)), "cy": float(raw.get("cy", 18.0)),
                "r": float(raw.get("r", 6.5)),
                "fill_color": str(raw.get("moon_color") or "#fff7d6"),
                "no_outline": True, "opacity": 0.98,
            })
            continue

        if stype == "spoked_wheel":
            # Aspect-corrected precision automotive/vehicle wheel with tire, sidewall sheen,
            # dark brake barrel + red caliper, metallic rim, N centered spokes, and hubcap!
            cx = float(raw.get("cx", 32.0))
            cy = float(raw.get("cy", 72.0))
            r = max(3.5, min(18.0, float(raw.get("r", 10.5))))
            spokes = max(4, min(int(raw.get("spokes", 6)), 12))
            tire_c = str(raw.get("tire_color") or "#1c1f24")
            rim_c = str(raw.get("rim_color") or "#d8e0ea")
            caliper_c = str(raw.get("caliper_color") or "#c81d25")
            # 1. Outer tire with subtle dark gradient
            out.append({
                "type": "circle", "cx": cx, "cy": cy, "r": r,
                "fill_gradient": ["#2d323b", tire_c, "#101216"],
                "color_name": "#090a0d", "brush_size": 2.4, "opacity": 1.0,
            })
            # 2. Tire sidewall highlight arc (upper light reflection)
            out.append({
                "type": "arc", "cx": cx, "cy": cy, "r": r * 0.86,
                "start_deg": 205, "end_deg": 335,
                "color_name": "#5a6270", "brush_size": 2.0, "opacity": 0.45,
            })
            # 3. Outer alloy rim ring
            out.append({
                "type": "circle", "cx": cx, "cy": cy, "r": r * 0.66,
                "fill_gradient": ["#f4f7fb", rim_c, "#7d8796"],
                "color_name": "#3a404a", "brush_size": 1.8, "opacity": 1.0,
            })
            # 4. Dark inner brake barrel
            out.append({
                "type": "circle", "cx": cx, "cy": cy, "r": r * 0.53,
                "fill_gradient": ["#16191f", "#272c35"],
                "color_name": "#111317", "brush_size": 1.2, "opacity": 1.0,
            })
            # 5. Brake rotor & caliper accent
            out.append({
                "type": "circle", "cx": cx, "cy": cy, "r": r * 0.39,
                "fill_color": "#555d69", "no_outline": True, "opacity": 0.85,
            })
            out.append({
                "type": "arc", "cx": cx, "cy": cy, "r": r * 0.40,
                "start_deg": 325, "end_deg": 35,
                "color_name": caliper_c, "brush_size": 4.2, "opacity": 0.95,
            })
            # 6. Aspect-corrected radial chrome spokes (2:1 canvas -> dx = r * 0.5 * cos, dy = r * sin!)
            for k in range(spokes):
                ang = math.radians(k * (360.0 / spokes) + 15.0)
                r_in = r * 0.16
                r_out = r * 0.56
                x1 = cx + (r_in * 0.5) * math.cos(ang)
                y1 = cy + r_in * math.sin(ang)
                x2 = cx + (r_out * 0.5) * math.cos(ang)
                y2 = cy + r_out * math.sin(ang)
                out.append({
                    "type": "line",
                    "x1": round(x1, 2), "y1": round(y1, 2),
                    "x2": round(x2, 2), "y2": round(y2, 2),
                    "color_name": "#eef3f9", "brush_size": max(2.2, r * 0.24), "opacity": 0.96,
                })
            # 7. Center hubcap + chrome glint
            out.append({
                "type": "circle", "cx": cx, "cy": cy, "r": r * 0.19,
                "fill_gradient": ["#ffffff", "#b8c2cf", "#5b6472"],
                "color_name": "#2a2f38", "brush_size": 1.5, "opacity": 1.0,
            })
            continue

        if stype == "pine_tree":
            # Organic varied shaggy evergreen conifer (unique irregular boughs per tree — ZERO clip-art stamps!)
            bx = float(raw.get("x", 50.0))
            by = float(raw.get("y", 72.0))
            h = max(6.0, min(45.0, float(raw.get("h", 18.0))))
            w = max(3.0, min(22.0, float(raw.get("w", h * 0.44))))
            base_c = str(raw.get("fill_color") or raw.get("color_name") or "#0b2018")
            hi_c = str(raw.get("highlight_color") or "#24523c")
            rng_t = random.Random(int(round(bx * 37.0 + by * 13.0 + h * 19.0)) + idx_s)
            lean = rng_t.uniform(-w * 0.08, w * 0.08)
            # Subtle tapering trunk
            out.append({
                "type": "polygon",
                "points": [
                    [round(bx - w * 0.07, 2), round(by, 2)],
                    [round(bx + w * 0.07, 2), round(by, 2)],
                    [round(bx + lean * 0.4 + w * 0.03, 2), round(by - h * 0.72, 2)],
                    [round(bx + lean * 0.4 - w * 0.03, 2), round(by - h * 0.72, 2)],
                ],
                "fill_color": "#1c130e", "no_outline": True, "opacity": opacity,
            })
            # 7 irregular shaggy asymmetric conifer bough layers (varied droop, notches, sunlit right tips!)
            tiers = 7
            for t_i in range(tiers):
                frac = t_i / float(tiers)
                cx_t = bx + lean * frac
                ty_bot = by - h * (0.10 + frac * 0.72) + rng_t.uniform(-0.4, 0.4)
                ty_top = ty_bot - h * (0.24 - frac * 0.04)
                tw_l = w * (0.58 - frac * 0.44) * rng_t.uniform(0.78, 1.24)
                tw_r = w * (0.58 - frac * 0.44) * rng_t.uniform(0.78, 1.24)
                droop_l = h * rng_t.uniform(0.01, 0.06)
                droop_r = h * rng_t.uniform(0.01, 0.06)
                pts = [
                    [round(cx_t + rng_t.uniform(-0.3, 0.3), 2), round(ty_top, 2)],
                    [round(cx_t + tw_r * 0.48, 2), round((ty_top + ty_bot) * 0.50 + rng_t.uniform(-0.5, 0.5), 2)],
                    [round(cx_t + tw_r, 2), round(ty_bot + droop_r, 2)],
                    [round(cx_t + tw_r * 0.55, 2), round(ty_bot - h * 0.02, 2)],
                    [round(cx_t + tw_r * 0.22, 2), round(ty_bot + h * 0.03, 2)],
                    [round(cx_t, 2), round(ty_bot - h * 0.01, 2)],
                    [round(cx_t - tw_l * 0.24, 2), round(ty_bot + h * 0.03, 2)],
                    [round(cx_t - tw_l * 0.58, 2), round(ty_bot - h * 0.02, 2)],
                    [round(cx_t - tw_l, 2), round(ty_bot + droop_l, 2)],
                    [round(cx_t - tw_l * 0.50, 2), round((ty_top + ty_bot) * 0.50 + rng_t.uniform(-0.5, 0.5), 2)],
                ]
                out.append({
                    "type": "polygon",
                    "points": pts,
                    "fill_gradient": [base_c, base_c, hi_c],
                    "grad_dir": "horizontal",
                    "no_outline": True,
                    "opacity": opacity,
                })
            continue

        if stype == "cloud_cluster":
            if not for_live_paint:
                out.append({**raw, "opacity": opacity, "softness": softness})
                continue
            cx = float(raw.get("cx", 50.0))
            cy = float(raw.get("cy", 22.0))
            w = float(raw.get("w", 18.0))
            h = float(raw.get("h", 6.0))
            top_c = str(raw.get("color_top") or raw.get("color_name") or "#ffd6b0")
            bot_c = str(raw.get("color_bottom") or raw.get("fill_color") or "#6b4469")
            # Rich 8-puff layered painterly clouds: wide dark base -> bright sunlit billowy top rim!
            puffs = [
                (cx - w * 0.42, cy + h * 0.24, w * 0.24, h * 0.44, 0.45),
                (cx - w * 0.16, cy + h * 0.16, w * 0.34, h * 0.56, 0.52),
                (cx + w * 0.18, cy + h * 0.18, w * 0.32, h * 0.52, 0.50),
                (cx + w * 0.44, cy + h * 0.25, w * 0.22, h * 0.42, 0.44),
                (cx - w * 0.28, cy - h * 0.04, w * 0.24, h * 0.62, 0.58),
                (cx - w * 0.04, cy - h * 0.22, w * 0.30, h * 0.72, 0.64),
                (cx + w * 0.20, cy - h * 0.12, w * 0.26, h * 0.64, 0.60),
                (cx + w * 0.02, cy - h * 0.30, w * 0.18, h * 0.42, 0.48),
            ]
            for idx_p, (px, py, rx, ry, op_f) in enumerate(puffs):
                out.append({
                    "type": "ellipse",
                    "cx": round(px, 2), "cy": round(py, 2),
                    "rx": round(rx, 2), "ry": round(ry, 2),
                    "fill_gradient": [top_c, bot_c] if idx_p >= 4 else [bot_c, bot_c],
                    "no_outline": True,
                    "opacity": round(min(opacity, op_f), 2),
                    "softness": max(softness, 0.34 if idx_p >= 4 else 0.44),
                })
            continue

        if stype == "starfield":
            if not for_live_paint:
                out.append({**raw, "opacity": opacity})
                continue
            count = max(8, min(int(raw.get("count", 36)), 80))
            y_max = float(raw.get("y_max", 45.0))
            rng = random.Random(int(raw.get("seed", 42 + idx_s)))
            c_star = str(raw.get("color_name") or "#fff7e6")
            for _ in range(count):
                sx = round(rng.uniform(2.0, 98.0), 2)
                sy = round(rng.uniform(2.0, max(5.0, y_max)), 2)
                sr = round(rng.uniform(0.22, 0.58), 2)
                sop = round(rng.uniform(0.35, 0.95), 2)
                out.append({
                    "type": "circle",
                    "cx": sx, "cy": sy, "r": sr,
                    "fill_color": c_star, "no_outline": True,
                    "opacity": sop, "softness": 0.12,
                })
            continue

        if stype in {"mountain_3d", "cliff_3d", "smoke_plume_3d", "car_body_3d", "cylinder_3d", "planet_3d", "sun_corona"}:
            if not for_live_paint:
                out.append({**raw, "opacity": opacity, "softness": softness})
                continue
            # Clean polygonal fallback for live MS Paint replay
            if stype == "mountain_3d":
                xl, xp, xr = float(raw.get("x_left", 10)), float(raw.get("x_peak", 50)), float(raw.get("x_right", 90))
                yp, yb = float(raw.get("y_peak", 20)), float(raw.get("y_base", 62))
                out.append({"type": "polygon", "points": [[xl, yb], [xp, yp], [xr, yb]], "fill_color": str(raw.get("shadow_color") or "#252647"), "no_outline": True})
            elif stype == "cliff_3d":
                out.append({"type": "polygon", "points": raw.get("points") or [], "fill_color": str(raw.get("shadow_color") or "#141928"), "no_outline": True})
            elif stype == "smoke_plume_3d":
                out.append({"type": "ellipse", "cx": float(raw.get("cx", 50)), "cy": float(raw.get("cy", 80)), "rx": float(raw.get("w", 34)) * 0.45, "ry": float(raw.get("h", 16)) * 0.45, "fill_color": "#e8c4a8", "no_outline": True, "opacity": 0.78})
            elif stype == "car_body_3d":
                out.append({"type": "polygon", "points": raw.get("roof_points") or [], "fill_color": str(raw.get("base_color") or "#c81d25"), "no_outline": True})
                out.append({"type": "polygon", "points": raw.get("body_points") or [], "fill_color": str(raw.get("base_color") or "#c81d25"), "no_outline": True})
            elif stype == "cylinder_3d":
                cx_c, yt_c, yb_c = float(raw.get("cx", 50)), float(raw.get("y_top", 20)), float(raw.get("y_bot", 60))
                wt_c, wb_c = float(raw.get("w_top", 6)) * 0.5, float(raw.get("w_bot", 10)) * 0.5
                cols = raw.get("colors") or ["#c81d25", "#f2f0eb"]
                out.append({"type": "polygon", "points": [[cx_c - wt_c, yt_c], [cx_c + wt_c, yt_c], [cx_c + wb_c, yb_c], [cx_c - wb_c, yb_c]], "fill_color": str(cols[0]), "no_outline": True})
            elif stype == "planet_3d":
                out.append({"type": "circle", "cx": float(raw.get("cx", 18)), "cy": float(raw.get("cy", 22)), "r": float(raw.get("r", 14)), "fill_color": "#d4865c", "no_outline": True})
            elif stype == "sun_corona":
                out.append({"type": "circle", "cx": float(raw.get("cx", 63)), "cy": float(raw.get("cy", 26)), "r": float(raw.get("r", 8)), "fill_color": str(raw.get("color_name") or "#ffd873"), "no_outline": True})
            continue

        if stype == "water_ripples":
            if not for_live_paint:
                out.append({**raw, "opacity": opacity, "softness": softness})
                continue
            cx = float(raw.get("cx", 50.0))
            y0 = float(raw.get("y_top", 62.0))
            y1 = float(raw.get("y_bottom", 96.0))
            w_top = float(raw.get("w_top", 10.0))
            w_bot = float(raw.get("w_bottom", 32.0))
            lines_n = max(10, min(int(raw.get("count", 26)), 44))
            col = str(raw.get("color_name") or "#ffd580")
            rng = random.Random(int(raw.get("seed", 31 + idx_s)))
            for i in range(lines_n):
                t = i / float(max(1, lines_n - 1))
                ry = y0 + (y1 - y0) * (t**1.35)
                span = (w_top + (w_bot - w_top) * t)
                # Broken multi-segment glints across the reflection track (looks like real rippling water!)
                segs_here = 2 if t < 0.35 else 3
                for s_i in range(segs_here):
                    seg_off = ((s_i - (segs_here - 1) * 0.5) * span * 0.42) + rng.uniform(-2.0, 2.0) * (0.4 + t)
                    seg_w = span * rng.uniform(0.18, 0.42)
                    c_use = "#fff8e0" if (s_i == segs_here // 2 and i % 3 == 0) else col
                    out.append({
                        "type": "line",
                        "x1": round(cx + seg_off - seg_w * 0.5, 2), "y1": round(ry, 2),
                        "x2": round(cx + seg_off + seg_w * 0.5, 2), "y2": round(ry, 2),
                        "color_name": c_use,
                        "brush_size": round(1.1 + t * 2.1, 2),
                        "opacity": round(max(0.14, opacity * (0.82 - t * 0.35) * rng.uniform(0.65, 1.0)), 2),
                        "softness": max(softness, 0.08 + t * 0.08),
                    })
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
                    "fill_gradient": list(fill_grad) if isinstance(fill_grad, (list, tuple)) else fill_grad,
                    "grad_dir": str(raw.get("grad_dir") or "vertical"),
                    "no_outline": bool(raw.get("no_outline", False)),
                    "brush_size": brush,
                    "opacity": opacity,
                    "softness": softness,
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
            is_band = stype == "shading_band"
            closed = bool(raw.get("closed")) or ((bool(fill_spec) or bool(fill_grad)) and not is_band)
            if stype == "bezier" and len(raw_pts) == 4 and not closed:
                eval_pts = eval_cubic_bezier(raw_pts[0], raw_pts[1], raw_pts[2], raw_pts[3], steps=24)
            elif len(raw_pts) >= 3:
                eval_pts = eval_catmull_rom(raw_pts, closed=closed, samples_per_seg=10)
            else:
                eval_pts = raw_pts
            out.append(
                {
                    "type": "polyline",
                    "points": [[round(p[0], 2), round(p[1], 2)] for p in eval_pts],
                    "closed": closed,
                    "color_name": color_spec or (fill_spec if is_band else ""),
                    "fill_color": "" if is_band and not closed else fill_spec,
                    "fill_gradient": None if is_band and not closed else (
                        list(fill_grad) if isinstance(fill_grad, (list, tuple)) else fill_grad
                    ),
                    "grad_dir": str(raw.get("grad_dir") or "vertical"),
                    "no_outline": bool(raw.get("no_outline", False)) and not is_band,
                    "brush_size": brush or (9.0 if is_band else None),
                    "opacity": opacity if not is_band else min(opacity, 0.45),
                    "softness": max(softness, 0.25 if is_band else 0.0),
                }
            )
            continue

        if stype in {"polyline", "polygon", "filled_polygon"} and bool(raw.get("smooth")):
            raw_pts = [
                (float(p[0]), float(p[1]))
                for p in (raw.get("points") or [])
                if isinstance(p, (list, tuple)) and len(p) >= 2
            ]
            closed = bool(raw.get("closed")) or stype in {"polygon", "filled_polygon"} or bool(fill_spec) or bool(fill_grad)
            eval_pts = eval_catmull_rom(raw_pts, closed=closed, samples_per_seg=10) if len(raw_pts) >= 3 else raw_pts
            out.append(
                {
                    **raw,
                    "type": "polyline",
                    "points": [[round(p[0], 2), round(p[1], 2)] for p in eval_pts],
                    "closed": closed,
                    "opacity": opacity,
                    "softness": softness,
                }
            )
            continue

        out.append({**raw, "opacity": opacity, "softness": softness})
    return out


# ---------------------------------------------------------------------------
# Gallery-Grade Offscreen MS Paint Simulator (true gradients, Gaussian softness,
# RGBA alpha compositing, 2x SSAA)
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
    r = w / 2.0
    if r >= 1.5:
        for px, py in pts:
            draw.ellipse([px - r, py - r, px + r, py + r], fill=rgba)


def _make_linear_gradient_rect(
    width: int,
    height: int,
    stops: list[tuple[int, int, int]],
    alpha: int = 255,
    direction: str = "vertical",
) -> Image.Image:
    """Creates a silky smooth vertical, horizontal, or diagonal RGBA gradient."""
    h = max(1, int(height))
    w = max(1, int(width))
    n_seg = max(1, len(stops) - 1)
    gdir = str(direction or "vertical").lower()
    if gdir in {"diag", "diagonal", "diag_rev", "diagonal_rev"}:
        import numpy as np

        xs = np.linspace(0.0, 1.0, w, dtype=np.float32)
        ys = np.linspace(0.0, 1.0, h, dtype=np.float32)
        if "rev" in gdir:
            t_grid = ((1.0 - xs[None, :]) + ys[:, None]) * 0.5
        else:
            t_grid = (xs[None, :] + ys[:, None]) * 0.5
        pos = np.clip(t_grid, 0.0, 1.0) * n_seg
        i0 = np.minimum(n_seg - 1, pos.astype(np.int32))
        frac = pos - i0
        stops_arr = np.array(stops, dtype=np.float32)
        c0 = stops_arr[i0]
        c1 = stops_arr[i0 + 1]
        rgb = c0 * (1.0 - frac[:, :, None]) + c1 * frac[:, :, None]
        patch = np.empty((h, w, 4), dtype=np.uint8)
        patch[:, :, :3] = np.clip(rgb, 0, 255).astype(np.uint8)
        patch[:, :, 3] = int(alpha)
        return Image.fromarray(patch, mode="RGBA")
    if gdir == "horizontal":
        strip = Image.new("RGBA", (w, 1))
        px = strip.load()
        for x in range(w):
            t = x / float(max(1, w - 1))
            pos = t * n_seg
            i0 = min(n_seg - 1, int(pos))
            rgb = lerp_rgb(stops[i0], stops[i0 + 1], pos - i0)
            px[x, 0] = (*rgb, alpha)
        return strip.resize((w, h), Image.Resampling.BILINEAR)
    strip = Image.new("RGBA", (1, h))
    px = strip.load()
    for y in range(h):
        t = y / float(max(1, h - 1))
        pos = t * n_seg
        i0 = min(n_seg - 1, int(pos))
        rgb = lerp_rgb(stops[i0], stops[i0 + 1], pos - i0)
        px[0, y] = (*rgb, alpha)
    return strip.resize((w, h), Image.Resampling.BILINEAR)


def _make_volumetric_beam_layer(
    sw: int,
    sh: int,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    w_start: float,
    w_end: float,
    rgb: tuple[int, int, int],
    opacity: float,
) -> Image.Image:
    """
    Renders a continuous, feathered volumetric spotlight / headlight beam from (x0, y0)
    to (x1, y1) that smoothly attenuates both along its length and across its cone width!
    """
    import numpy as np

    dx, dy = x1 - x0, y1 - y0
    length = math.hypot(dx, dy)
    layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    if length < 4.0:
        return layer
    ux, uy = dx / length, dy / length
    nx, ny = -uy, ux

    pad = max(w_start, w_end) * 0.75 + 8.0
    bx0 = max(0, int(math.floor(min(x0, x1) - pad)))
    by0 = max(0, int(math.floor(min(y0, y1) - pad)))
    bx1 = min(sw, int(math.ceil(max(x0, x1) + pad)))
    by1 = min(sh, int(math.ceil(max(y0, y1) + pad)))
    if bx1 <= bx0 or by1 <= by0:
        return layer

    xs = np.arange(bx0, bx1, dtype=np.float32)[None, :] - x0
    ys = np.arange(by0, by1, dtype=np.float32)[:, None] - y0
    along = xs * ux + ys * uy
    perp = np.abs(xs * nx + ys * ny)

    t = np.clip(along / length, 0.0, 1.0)
    in_len = (along >= 0.0) & (along <= length)
    half_w = np.maximum(1.5, (w_start + (w_end - w_start) * t) * 0.5)
    radial = np.clip(1.0 - (perp / half_w), 0.0, 1.0)
    # Soft atmospheric Gaussian-like falloff across cone + smooth inverse-distance diffusion along beam
    cross_fade = radial ** 2.35
    len_fade = ((1.0 - t) ** 1.15) * np.clip(along / max(6.0, length * 0.04), 0.0, 1.0)
    alpha_f = np.where(in_len, cross_fade * len_fade * float(opacity), 0.0)

    patch = np.empty((by1 - by0, bx1 - bx0, 4), dtype=np.uint8)
    # Brighter warmer core near source
    core_boost = np.clip((1.0 - t) * radial * 0.55, 0.0, 0.55)
    for ch in range(3):
        c_val = rgb[ch] + (255.0 - rgb[ch]) * core_boost
        patch[:, :, ch] = np.clip(c_val, 0, 255).astype(np.uint8)
    patch[:, :, 3] = np.clip(alpha_f * 255.0, 0, 255).astype(np.uint8)
    layer.paste(Image.fromarray(patch, mode="RGBA"), (bx0, by0))
    return layer


def _make_radial_glow_layer(
    sw: int,
    sh: int,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    core_rgb: tuple[int, int, int],
    outer_rgb: tuple[int, int, int],
    opacity: float,
) -> Image.Image:
    """Renders a silky, ring-free continuous radial light halo using NumPy."""
    import numpy as np

    rx_f = max(2.0, float(rx))
    ry_f = max(2.0, float(ry))
    x0 = max(0, int(math.floor(cx - rx_f * 1.1)))
    y0 = max(0, int(math.floor(cy - ry_f * 1.1)))
    x1 = min(sw, int(math.ceil(cx + rx_f * 1.1)))
    y1 = min(sh, int(math.ceil(cy + ry_f * 1.1)))
    layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    if x1 <= x0 or y1 <= y0:
        return layer
    xs = (np.arange(x0, x1, dtype=np.float32) - cx) / rx_f
    ys = (np.arange(y0, y1, dtype=np.float32) - cy) / ry_f
    dist = np.sqrt(xs[None, :] ** 2 + ys[:, None] ** 2)
    t = np.clip(dist, 0.0, 1.0)
    # Smooth photographic inverse-square-like falloff
    falloff = ((1.0 - t) ** 2.2) * float(opacity)
    c_mix = np.clip(t ** 0.75, 0.0, 1.0)
    patch = np.empty((y1 - y0, x1 - x0, 4), dtype=np.uint8)
    for ch in range(3):
        val = core_rgb[ch] * (1.0 - c_mix) + outer_rgb[ch] * c_mix
        patch[:, :, ch] = np.clip(val, 0, 255).astype(np.uint8)
    patch[:, :, 3] = np.clip(falloff * 255.0, 0, 255).astype(np.uint8)
    layer.paste(Image.fromarray(patch, mode="RGBA"), (x0, y0))
    return layer


def _apply_water_reflection(
    canvas: Image.Image,
    horizon_y_pct: float,
    y_bottom_pct: float,
    *,
    opacity: float = 0.55,
    tint_rgb: tuple[int, int, int] = (14, 34, 62),
    ripple_amp: float = 5.0,
) -> Image.Image:
    """
    Flips the painted scene above `horizon_y` vertically into the water below with
    sinusoidal horizontal wave distortion, subtle depth darkening, and water tint!
    """
    import numpy as np

    sw, sh = canvas.size
    hy = max(10, min(sh - 10, int(round((horizon_y_pct / 100.0) * sh))))
    yb = max(hy + 4, min(sh, int(round((y_bottom_pct / 100.0) * sh))))
    ref_h = yb - hy
    src_h = min(hy, ref_h)
    if src_h < 4:
        return canvas

    arr = np.asarray(canvas, dtype=np.float32)
    src = arr[hy - src_h : hy, :, :3][::-1].copy()  # vertical flip
    # Stretch slightly if water band is taller than sky slice
    if src.shape[0] != ref_h:
        src_img = Image.fromarray(src.astype(np.uint8), mode="RGB").resize((sw, ref_h), Image.Resampling.BILINEAR)
        src = np.asarray(src_img, dtype=np.float32)

    # Apply organic horizontal wave-ripple displacement (increases with distance from shore)
    out_rgb = np.empty_like(src)
    xs = np.arange(sw, dtype=np.float32)
    for row in range(ref_h):
        t = row / float(max(1, ref_h - 1))
        wave = (
            math.sin(row * 0.24) * 0.65
            + math.sin(row * 0.61 + 1.3) * 0.35
        ) * ripple_amp * (0.25 + 1.15 * t) * (sw / 1200.0)
        shift = int(round(wave))
        if shift == 0:
            out_rgb[row] = src[row]
        else:
            out_rgb[row] = np.roll(src[row], shift, axis=0)

    # Softly blur vertical streaks + perspective wave normal shading + water tint
    refl_img = Image.fromarray(np.clip(out_rgb, 0, 255).astype(np.uint8), mode="RGB")
    refl_img = refl_img.filter(ImageFilter.GaussianBlur(radius=max(1.0, sw / 850.0)))
    refl_arr = np.asarray(refl_img, dtype=np.float32)

    t_col = np.linspace(0.0, 1.0, ref_h, dtype=np.float32)[:, None, None]
    tint = np.array(tint_rgb, dtype=np.float32)[None, None, :]
    # Subtle perspective horizontal wave surface shading (finer near horizon, broader toward foreground)
    ys_w = np.linspace(0.0, 1.0, ref_h, dtype=np.float32)[:, None]
    xs_w = np.linspace(0.0, 1.0, sw, dtype=np.float32)[None, :]
    phase = (ys_w ** 0.52) * 140.0 + np.sin(xs_w * 28.0 + ys_w * 18.0) * 1.4
    wave_shade = (np.sin(phase) * 0.65 + np.sin(phase * 2.3 + xs_w * 42.0) * 0.35)[:, :, None]
    wave_mod = 1.0 + wave_shade * (0.055 + 0.085 * t_col)
    # Mix reflected sky/mountains with water tint, fading softly toward bottom
    blended = (refl_arr * (1.0 - 0.30 - 0.28 * t_col) + tint * (0.30 + 0.28 * t_col)) * wave_mod
    alpha_band = np.clip(opacity * (1.0 - 0.30 * t_col), 0.08, 0.94)

    dest = arr[hy:yb, :, :3]
    arr[hy:yb, :, :3] = dest * (1.0 - alpha_band) + blended * alpha_band
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGBA")


def _apply_gradient_fill_to_layer(
    layer: Image.Image,
    mask_draw_fn: Any,
    bbox: tuple[int, int, int, int],
    stops: list[tuple[int, int, int]],
    alpha: int,
    direction: str = "vertical",
) -> None:
    """Fills any arbitrary polygon/bezier/circle mask cleanly with a smooth linear gradient."""
    sw, sh = layer.size
    x0 = max(0, min(sw - 1, int(bbox[0])))
    y0 = max(0, min(sh - 1, int(bbox[1])))
    x1 = max(x0 + 1, min(sw, int(bbox[2])))
    y1 = max(y0 + 1, min(sh, int(bbox[3])))
    gw, gh = x1 - x0, y1 - y0
    if gw <= 0 or gh <= 0:
        return
    mask = Image.new("L", (sw, sh), 0)
    mdraw = ImageDraw.Draw(mask)
    mask_draw_fn(mdraw)
    mask_crop = mask.crop((x0, y0, x1, y1))
    grad = _make_linear_gradient_rect(gw, gh, stops, alpha=alpha, direction=direction)
    if alpha < 255:
        mask_crop = mask_crop.point(lambda v: (v * alpha) // 255)
    grad.putalpha(mask_crop)
    layer.paste(grad, (x0, y0), grad)


def _blur_rgba_clean(layer: Image.Image, radius: float) -> Image.Image:
    """
    Premultiplied-alpha Gaussian blur on ONLY the tight non-empty bbox of an RGBA layer
    so soft clouds, glows, stars, and specular ribbons are 20x faster AND never get black halos!
    """
    import numpy as np

    bbox = layer.getbbox()
    if not bbox:
        return layer
    sw, sh = layer.size
    pad = int(math.ceil(radius * 3.2)) + 2
    x0 = max(0, bbox[0] - pad)
    y0 = max(0, bbox[1] - pad)
    x1 = min(sw, bbox[2] + pad)
    y1 = min(sh, bbox[3] + pad)
    crop = layer.crop((x0, y0, x1, y1))
    arr = np.asarray(crop, dtype=np.float32)
    a = arr[:, :, 3:4] / 255.0
    premul = np.empty_like(arr)
    premul[:, :, :3] = arr[:, :, :3] * a
    premul[:, :, 3:4] = arr[:, :, 3:4]
    premul_img = Image.fromarray(np.clip(premul, 0, 255).astype(np.uint8), mode="RGBA")
    blurred = premul_img.filter(ImageFilter.GaussianBlur(radius=radius))
    b_arr = np.asarray(blurred, dtype=np.float32)
    ba = b_arr[:, :, 3:4]
    safe_a = np.where(ba > 1.0, ba / 255.0, 1.0)
    out = np.empty_like(b_arr)
    out[:, :, :3] = np.where(ba > 1.0, b_arr[:, :, :3] / safe_a, 0.0)
    out[:, :, 3:4] = ba
    res = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    res.paste(Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), mode="RGBA"), (x0, y0))
    return res


def render_strokes_offscreen(
    strokes: list[dict[str, Any]],
    *,
    width: int = 1200,
    height: int = 600,
    default_brush: float = 4.5,
    bg_color: tuple[int, int, int] = (255, 255, 255),
) -> tuple[Image.Image, dict[str, Any]]:
    """
    Renders a `canvas100` painterly stroke program onto an offscreen canvas with:
    - Silky pixel-exact vertical gradients (`gradient_rect` & `fill_gradient` on ANY shape)
    - Soft airbrush / Gaussian feathering (`softness: 0..1`)
    - Authentic RGBA alpha compositing (`opacity`) and 2x supersampled antialiasing
    Runs in ~0.12s for rapid local Vision Critic training without touching the mouse.
    """
    expanded = expand_painterly_strokes(strokes, for_live_paint=False)
    scale = 2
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
        opacity = max(0.03, min(1.0, float(st.get("opacity", 1.0))))
        softness = max(0.0, min(1.0, float(st.get("softness", 0.0))))
        alpha = int(round(opacity * 255))
        color_spec = str(st.get("color_name") or st.get("color") or "").strip()
        fill_spec = str(st.get("fill_color") or "").strip()
        raw_grad = st.get("fill_gradient")
        no_outline = bool(st.get("no_outline", False))
        b_px = max(2, int(round(float(st.get("brush_size") or default_brush) * brush_scale)))

        layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        ldraw = ImageDraw.Draw(layer)
        drew_anything = False

        # 1) Special full-canvas Fresnel wave-normal water mirror reflection
        if stype == "reflect_region":
            from backend.operator.painter_shaders import apply_fresnel_water_reflection

            hy = float(st.get("horizon_y", 62.0))
            yb = float(st.get("y_bottom", 100.0))
            tint = resolve_color_rgb(st.get("tint_color") or "#102442")
            amp = float(st.get("ripple_amp", 5.5))
            canvas = apply_fresnel_water_reflection(canvas, hy, yb, opacity=opacity, tint_rgb=tint, ripple_amp=amp)
            drawn_count += 1
            continue

        # 1b) Fresnel sun/moon water sparkle glitter track (organic wave-crest highlights!)
        if stype == "water_ripples":
            from backend.operator.painter_shaders import apply_fresnel_water_reflection

            cx_g = float(st.get("cx", 50.0))
            y0_g = float(st.get("y_top", 62.0))
            y1_g = float(st.get("y_bottom", 100.0))
            g_rgb = resolve_color_rgb(color_spec or fill_spec or "#ffd885")
            canvas = apply_fresnel_water_reflection(
                canvas, y0_g, y1_g, opacity=0.35, tint_rgb=(12, 26, 52), ripple_amp=4.0,
                glint_cx_pct=cx_g, glint_rgb=g_rgb, glint_strength=max(0.55, opacity * 1.15),
            )
            drawn_count += 1
            continue

        # 1c) 3D Heightfield-shaded craggy alpine mountain / concave Mount Fuji volcano
        if stype == "mountain_3d":
            from backend.operator.painter_shaders import render_heightfield_mountain

            m_layer = render_heightfield_mountain(
                sw, sh,
                x_left_pct=float(st.get("x_left", 10.0)),
                x_peak_pct=float(st.get("x_peak", 50.0)),
                x_right_pct=float(st.get("x_right", 90.0)),
                y_peak_pct=float(st.get("y_peak", 20.0)),
                y_base_pct=float(st.get("y_base", 62.0)),
                sunlit_rgb=resolve_color_rgb(st.get("sunlit_color") or "#b0727a"),
                shadow_rgb=resolve_color_rgb(st.get("shadow_color") or "#242448"),
                snow_sun_rgb=resolve_color_rgb(st.get("snow_sun") or "#fff4e0"),
                snow_shd_rgb=resolve_color_rgb(st.get("snow_shadow") or "#7e96c2"),
                mist_rgb=resolve_color_rgb(st.get("mist_color") or "#e09ea2"),
                snow_ratio=float(st.get("snow_ratio", 0.38)),
                light_from=str(st.get("light_from") or "right"),
                profile=str(st.get("profile") or "alpine"),
                seed=int(st.get("seed", 11)),
            )
            canvas = Image.alpha_composite(canvas, m_layer)
            drawn_count += 1
            fill_count += 1
            continue

        # 1d) 3D Heightfield-shaded craggy basalt coastal headland cliff
        if stype == "cliff_3d":
            from backend.operator.painter_shaders import render_heightfield_cliff

            raw_pts = st.get("points") or []
            pts_px = [_pt(float(p[0]), float(p[1])) for p in raw_pts if isinstance(p, (list, tuple)) and len(p) >= 2]
            c_layer = render_heightfield_cliff(
                sw, sh,
                points_px=pts_px,
                sunlit_rgb=resolve_color_rgb(st.get("sunlit_color") or "#6c7ea6"),
                shadow_rgb=resolve_color_rgb(st.get("shadow_color") or "#101422"),
                light_from=str(st.get("light_from") or "right"),
                seed=int(st.get("seed", 37)),
            )
            canvas = Image.alpha_composite(canvas, c_layer)
            drawn_count += 1
            fill_count += 1
            continue

        # 1e) Volumetric 3D-lit fBm painterly clouds
        if stype == "cloud_cluster":
            from backend.operator.painter_shaders import render_volumetric_cloud

            cl_layer = render_volumetric_cloud(
                sw, sh,
                cx_pct=float(st.get("cx", 50.0)),
                cy_pct=float(st.get("cy", 20.0)),
                w_pct=float(st.get("w", 20.0)),
                h_pct=float(st.get("h", 6.0)),
                top_rgb=resolve_color_rgb(st.get("color_top") or color_spec or "#ffdcb8"),
                bot_rgb=resolve_color_rgb(st.get("color_bottom") or fill_spec or "#5c3f68"),
                opacity=opacity,
                seed=int(st.get("seed", 53 + drawn_count * 7)),
            )
            canvas = Image.alpha_composite(canvas, cl_layer)
            drawn_count += 1
            continue

        # 1f) Volumetric 3D-lit billowing launch exhaust smoke
        if stype == "smoke_plume_3d":
            from backend.operator.painter_shaders import render_volumetric_smoke

            sm_layer = render_volumetric_smoke(
                sw, sh,
                cx_pct=float(st.get("cx", 55.0)),
                cy_pct=float(st.get("cy", 82.0)),
                w_pct=float(st.get("w", 44.0)),
                h_pct=float(st.get("h", 16.0)),
                core_rgb=resolve_color_rgb(st.get("core_color") or "#ffe09e"),
                mid_rgb=resolve_color_rgb(st.get("mid_color") or "#e09876"),
                shadow_rgb=resolve_color_rgb(st.get("shadow_color") or "#362e4a"),
                opacity=opacity,
                seed=int(st.get("seed", 77)),
            )
            canvas = Image.alpha_composite(canvas, sm_layer)
            drawn_count += 1
            continue

        # 1g) Liquid-glossy 3D metallic clearcoat automotive body shader
        if stype == "car_body_3d":
            from backend.operator.painter_shaders import render_3d_shaded_automotive_body

            b_pts = eval_catmull_rom([(float(p[0]), float(p[1])) for p in (st.get("body_points") or [])], closed=True, samples_per_seg=8)
            r_pts = eval_catmull_rom([(float(p[0]), float(p[1])) for p in (st.get("roof_points") or [])], closed=True, samples_per_seg=8)
            car_layer = render_3d_shaded_automotive_body(
                sw, sh,
                body_pts_px=[_pt(p[0], p[1]) for p in b_pts],
                roof_pts_px=[_pt(p[0], p[1]) for p in r_pts],
                base_rgb=resolve_color_rgb(st.get("base_color") or "#cc1822"),
                sky_hi_rgb=resolve_color_rgb(st.get("sky_hi") or "#ffce98"),
                sky_mid_rgb=resolve_color_rgb(st.get("sky_mid") or "#b0486c"),
                ground_rgb=resolve_color_rgb(st.get("ground_color") or "#100e18"),
            )
            canvas = Image.alpha_composite(canvas, car_layer)
            drawn_count += 1
            fill_count += 1
            continue

        # 1h) True 3D weathered stone / brushed metal / lacquer cylindrical surface shader
        if stype == "cylinder_3d":
            from backend.operator.painter_shaders import render_3d_weathered_cylinder

            s_rgbs = [resolve_color_rgb(c) for c in (st.get("colors") or ["#c81d25", "#f2f0eb"])]
            cyl_layer = render_3d_weathered_cylinder(
                sw, sh,
                cx_pct=float(st.get("cx", 50.0)),
                y_top_pct=float(st.get("y_top", 20.0)),
                y_bot_pct=float(st.get("y_bot", 60.0)),
                w_top_pct=float(st.get("w_top", 5.0)),
                w_bot_pct=float(st.get("w_bot", 10.0)),
                stripes=int(st.get("stripes", 5)),
                stripe_rgbs=s_rgbs,
                lit_side=str(st.get("lit_side") or "right"),
                material=str(st.get("material") or "stone"),
                warm_top_glow=float(st.get("warm_top_glow", 0.0)),
                warm_bot_glow=float(st.get("warm_bot_glow", 0.0)),
                seed=int(st.get("seed", 61)),
            )
            canvas = Image.alpha_composite(canvas, cyl_layer)
            drawn_count += 1
            fill_count += 1
            continue

        # 1i) Photorealistic 3D banded gas giant planet with Cassini-division rings & planetary shadows
        if stype == "planet_3d":
            from backend.operator.painter_shaders import render_3d_ringed_planet

            pl_layer = render_3d_ringed_planet(
                sw, sh,
                cx_pct=float(st.get("cx", 18.0)),
                cy_pct=float(st.get("cy", 22.0)),
                r_pct=float(st.get("r", 14.0)),
                tilt_deg=float(st.get("tilt_deg", -18.0)),
                seed=int(st.get("seed", 91)),
            )
            canvas = Image.alpha_composite(canvas, pl_layer)
            drawn_count += 1
            fill_count += 1
            continue

        # 1j) Continuous photographic solar corona (zero hard disc rim!)
        if stype == "sun_corona":
            from backend.operator.painter_shaders import render_solar_corona

            sun_layer = render_solar_corona(
                sw, sh,
                cx_pct=float(st.get("cx", 63.0)),
                cy_pct=float(st.get("cy", 26.0)),
                r_pct=float(st.get("r", 7.6)),
                glow_r_pct=float(st.get("glow_r", 34.0)),
                sun_rgb=resolve_color_rgb(color_spec or "#ffd476"),
                opacity=max(0.55, opacity),
            )
            canvas = Image.alpha_composite(canvas, sun_layer)
            drawn_count += 1
            continue

        # 1k) Realistic Milky Way celestial starfield (zero uniform polka-dots!)
        if stype == "starfield":
            from backend.operator.painter_shaders import render_milky_way_starfield

            st_layer = render_milky_way_starfield(
                sw, sh,
                y_max_pct=float(st.get("y_max", 52.0)),
                count=max(110, int(st.get("count", 80)) * 2),
                nebula_strength=0.26 if float(st.get("y_max", 52.0)) >= 48.0 else 0.14,
                seed=int(st.get("seed", 9)),
            )
            canvas = Image.alpha_composite(canvas, st_layer)
            drawn_count += 1
            continue

        # 2) Silky ring-free continuous radial light glow
        if stype == "glow":
            cx, cy = _pt(float(st.get("cx", st.get("x", 50.0))), float(st.get("cy", st.get("y", 50.0))))
            has_ry = "ry" in st and st.get("ry") is not None
            r_raw = min(38.0, float(st.get("r", st.get("rx", 12.0))))
            if has_ry:
                rx_px = (r_raw / 100.0) * sw
                ry_px = (float(st["ry"]) / 100.0) * sh
            else:
                rx_px = ry_px = r_raw * unit_r
            outer_rgb = resolve_color_rgb(color_spec or fill_spec or "#ffdf73")
            core_rgb = resolve_color_rgb(st.get("core_color") or "#ffffff")
            unique_colors.add(rgb_to_hex(outer_rgb))
            glow_layer = _make_radial_glow_layer(sw, sh, cx, cy, rx_px, ry_px, core_rgb, outer_rgb, opacity)
            canvas = Image.alpha_composite(canvas, glow_layer)
            drawn_count += 1
            continue

        # 3) True masked crescent moon (zero dark hole inside glow!)
        if stype == "crescent_moon_shape":
            cx, cy = _pt(float(st.get("cx", 80.0)), float(st.get("cy", 18.0)))
            r_px = float(st.get("r", 6.5)) * unit_r
            m_rgb = resolve_color_rgb(st.get("moon_color") or "#fff7d6")
            mask = Image.new("L", (sw, sh), 0)
            md = ImageDraw.Draw(mask)
            md.ellipse([cx - r_px, cy - r_px, cx + r_px, cy + r_px], fill=255)
            # Subtract offset dark circle from mask ONLY (leaves sky/glow untouched!)
            ox = cx + r_px * 0.42
            oy = cy - r_px * 0.22
            sr = r_px * 0.86
            md.ellipse([ox - sr, oy - sr, ox + sr, oy + sr], fill=0)
            m_layer = Image.new("RGBA", (sw, sh), (*m_rgb, int(round(opacity * 255))))
            m_layer.putalpha(mask)
            canvas = Image.alpha_composite(canvas, m_layer)
            drawn_count += 1
            continue

        # 4) Soft atmospheric mist band (smooth 0 -> peak -> 0 vertical alpha bell!)
        if stype == "mist_band":
            import numpy as np

            y0 = max(0, int(round((float(st.get("y_top", 52.0)) / 100.0) * sh)))
            y1 = min(sh, int(round((float(st.get("y_bottom", 68.0)) / 100.0) * sh)))
            if y1 > y0:
                m_rgb = resolve_color_rgb(color_spec or fill_spec or "#ffdcc4")
                mh = y1 - y0
                t_y = np.linspace(0.0, math.pi, mh, dtype=np.float32)
                a_col = np.clip((np.maximum(0.0, np.sin(t_y)) ** 1.6) * opacity * 255.0, 0, 255).astype(np.uint8)
                patch = np.empty((mh, sw, 4), dtype=np.uint8)
                patch[:, :, 0] = m_rgb[0]
                patch[:, :, 1] = m_rgb[1]
                patch[:, :, 2] = m_rgb[2]
                patch[:, :, 3] = a_col[:, None]
                layer.paste(Image.fromarray(patch, mode="RGBA"), (0, y0))
                canvas = Image.alpha_composite(canvas, layer)
                drawn_count += 1
            continue

        # 5) Volumetric feathered spotlight / headlight cone beam
        if stype == "light_beam":
            p0 = _pt(float(st.get("x0", 25.0)), float(st.get("y0", 25.0)))
            p1 = _pt(float(st.get("x1", 95.0)), float(st.get("y1", 15.0)))
            w0 = float(st.get("width_start", 3.0)) * unit_r
            w1 = float(st.get("width_end", 28.0)) * unit_r
            b_rgb = resolve_color_rgb(color_spec or fill_spec or "#ffe89c")
            unique_colors.add(rgb_to_hex(b_rgb))
            beam_layer = _make_volumetric_beam_layer(sw, sh, p0[0], p0[1], p1[0], p1[1], w0, w1, b_rgb, opacity)
            canvas = Image.alpha_composite(canvas, beam_layer)
            drawn_count += 1
            continue

        # Direct smooth gradient_rect (zero stripes!)
        if stype == "gradient_rect":
            rx = float(st.get("x", 0.0))
            ry = float(st.get("y", 0.0))
            rw = float(st.get("w", 100.0))
            rh = float(st.get("h", 50.0))
            c_top = resolve_color_rgb(st.get("color_top") or st.get("color_start") or color_spec or "#1b2845")
            c_bot = resolve_color_rgb(st.get("color_bottom") or st.get("color_end") or fill_spec or "#ff7b54")
            stops = [c_top]
            if st.get("color_mid"):
                stops.append(resolve_color_rgb(st["color_mid"]))
            stops.append(c_bot)
            for srgb in stops:
                unique_colors.add(rgb_to_hex(srgb))
            p1 = _pt(rx, ry)
            p2 = _pt(rx + rw, ry + rh)
            x0, y0 = max(0, int(round(p1[0]))), max(0, int(round(p1[1])))
            x1, y1 = min(sw, int(round(p2[0]))), min(sh, int(round(p2[1])))
            if x1 > x0 and y1 > y0:
                gdir = str(st.get("grad_dir") or "vertical").lower()
                grad = _make_linear_gradient_rect(x1 - x0, y1 - y0, stops, alpha=alpha, direction=gdir)
                layer.paste(grad, (x0, y0), grad)
                fill_count += 1
                drew_anything = True
        else:
            grad_stops: list[tuple[int, int, int]] | None = None
            if isinstance(raw_grad, (list, tuple)) and len(raw_grad) >= 2:
                grad_stops = [resolve_color_rgb(c) for c in raw_grad]
                for srgb in grad_stops:
                    unique_colors.add(rgb_to_hex(srgb))

            auto_fill = fill_spec or (color_spec if stype.startswith("filled_") else "")
            pts: list[tuple[float, float]] = []
            poly_pts: list[tuple[float, float]] | None = None
            ellipse_bbox: list[float] | None = None

            if stype in {"polyline", "polygon", "filled_polygon"}:
                raw_pts = st.get("points") or []
                for p in raw_pts:
                    if isinstance(p, (list, tuple)) and len(p) >= 2:
                        pts.append(_pt(float(p[0]), float(p[1])))
                closed = bool(st.get("closed")) or stype in {"polygon", "filled_polygon"} or bool(auto_fill) or bool(grad_stops)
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
                segs = max(24, min(int(st.get("segments", 44)), 72))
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

            # 1) Gradient OR solid fill (supports vertical & horizontal cylindrical shading!)
            gdir = str(st.get("grad_dir") or "vertical").lower()
            if grad_stops is not None:
                if ellipse_bbox is not None:
                    _apply_gradient_fill_to_layer(
                        layer,
                        lambda md, bb=ellipse_bbox: md.ellipse(bb, fill=255),
                        (int(ellipse_bbox[0]), int(ellipse_bbox[1]), int(ellipse_bbox[2]), int(ellipse_bbox[3])),
                        grad_stops,
                        alpha,
                        direction=gdir,
                    )
                    fill_count += 1
                    drew_anything = True
                elif poly_pts is not None and len(poly_pts) >= 3:
                    xs = [p[0] for p in poly_pts]
                    ys = [p[1] for p in poly_pts]
                    _apply_gradient_fill_to_layer(
                        layer,
                        lambda md, pp=poly_pts: md.polygon(pp, fill=255),
                        (int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))),
                        grad_stops,
                        alpha,
                        direction=gdir,
                    )
                    fill_count += 1
                    drew_anything = True
            elif auto_fill:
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

            # 2) Outline / line stroke
            if not no_outline and len(pts) >= 2 and (color_spec or (not auto_fill and not grad_stops)):
                orgb = resolve_color_rgb(color_spec or auto_fill or "#000000")
                unique_colors.add(rgb_to_hex(orgb))
                _draw_thick_polyline(ldraw, pts, (*orgb, alpha), b_px)
                drew_anything = True

        if drew_anything:
            if softness > 0.02:
                blur_r = max(1.0, softness * 22.0 * scale * 0.5)
                layer = _blur_rgba_clean(layer, blur_r)
            canvas = Image.alpha_composite(canvas, layer)
            drawn_count += 1

    final_img = canvas.convert("RGB").resize((width, height), Image.Resampling.LANCZOS)

    # Gallery-grade optical bloom, atmospheric light-wrap, impasto brushwork, split-tone & vignette
    if drawn_count >= 12:
        from backend.operator.painter_shaders import apply_masterwork_painting_finish

        final_img = apply_masterwork_painting_finish(final_img)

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


# ---------------------------------------------------------------------------
# Parametric Painter Python DSL (`PenelopePainter`) — lets local coder LLMs
# author gallery-grade artworks with loops, math, symmetry, reflections, and
# clean editable geometry that compiles 1:1 into `painter.py` strokes!
# ---------------------------------------------------------------------------
class PenelopePainter:
    """High-level canvas100 (x: 0..100, y: 0..100) parametric painting API."""

    def __init__(self) -> None:
        self.strokes: list[dict[str, Any]] = []

    def sky_gradient(
        self,
        top: str,
        bottom: str,
        third: str | None = None,
        y_start: float = 0.0,
        y_end: float = 62.0,
        *,
        mid: str | None = None,
    ) -> None:
        # Support BOTH p.sky_gradient(top, bottom, mid=...) AND natural 3-arg p.sky_gradient(top, mid, bottom)!
        if third is not None and mid is None:
            c_top, c_mid, c_bot = top, bottom, third
        else:
            c_top, c_mid, c_bot = top, mid, bottom
        st: dict[str, Any] = {
            "type": "gradient_rect",
            "x": 0.0,
            "y": float(y_start),
            "w": 100.0,
            "h": max(1.0, float(y_end) - float(y_start)),
            "color_top": c_top,
            "color_bottom": c_bot,
            "opacity": 1.0,
        }
        if c_mid:
            st["color_mid"] = c_mid
        self.strokes.append(st)

    def ground_gradient(
        self,
        top: str,
        bottom: str,
        third: str | None = None,
        y_start: float = 62.0,
        y_end: float = 100.0,
        *,
        mid: str | None = None,
    ) -> None:
        self.sky_gradient(top, bottom, third, y_start=y_start, y_end=y_end, mid=mid)

    def gradient_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        color_top: str,
        color_bottom: str,
        color_mid: str | None = None,
        opacity: float = 1.0,
        softness: float = 0.0,
    ) -> None:
        st: dict[str, Any] = {
            "type": "gradient_rect",
            "x": float(x), "y": float(y), "w": float(w), "h": float(h),
            "color_top": color_top, "color_bottom": color_bottom,
            "opacity": float(opacity), "softness": float(softness),
        }
        if color_mid:
            st["color_mid"] = color_mid
        self.strokes.append(st)

    @staticmethod
    def _norm_grad(grad: Any) -> list[str] | None:
        if isinstance(grad, (list, tuple)) and len(grad) >= 2:
            return [str(c) for c in grad]
        return None

    def rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: str = "",
        fill_gradient: list[str] | tuple[str, ...] | None = None,
        grad_dir: str = "vertical",
        outline: str = "",
        brush: float = 2.2,
        opacity: float = 1.0,
        softness: float = 0.0,
        **kw: Any,
    ) -> None:
        fill = fill or str(kw.get("fill_color") or kw.get("color") or "")
        fill_gradient = self._norm_grad(fill_gradient or kw.get("gradient"))
        outline = outline or str(kw.get("color_name") or kw.get("stroke") or "")
        self.strokes.append({
            "type": "rect",
            "x": float(x), "y": float(y), "w": float(w), "h": float(h),
            "fill_color": fill, "fill_gradient": fill_gradient, "grad_dir": grad_dir,
            "color_name": outline, "no_outline": not bool(outline),
            "brush_size": float(kw.get("brush_size", brush)), "opacity": float(opacity), "softness": float(softness),
        })

    def rounded_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        radius: float = 3.0,
        fill: str = "",
        fill_gradient: list[str] | tuple[str, ...] | None = None,
        grad_dir: str = "vertical",
        outline: str = "",
        brush: float = 2.2,
        opacity: float = 1.0,
        softness: float = 0.0,
        **kw: Any,
    ) -> None:
        fill = fill or str(kw.get("fill_color") or kw.get("color") or "")
        fill_gradient = self._norm_grad(fill_gradient or kw.get("gradient"))
        outline = outline or str(kw.get("color_name") or kw.get("stroke") or "")
        self.strokes.append({
            "type": "rounded_rect",
            "x": float(x), "y": float(y), "w": float(w), "h": float(h),
            "radius": float(radius),
            "fill_color": fill, "fill_gradient": fill_gradient, "grad_dir": grad_dir,
            "color_name": outline, "no_outline": not bool(outline),
            "brush_size": float(kw.get("brush_size", brush)), "opacity": float(opacity), "softness": float(softness),
        })

    def polygon(
        self,
        points: list[list[float]] | list[tuple[float, float]],
        fill: str = "",
        fill_gradient: list[str] | tuple[str, ...] | None = None,
        grad_dir: str = "vertical",
        outline: str = "",
        brush: float = 2.2,
        smooth: bool = False,
        opacity: float = 1.0,
        softness: float = 0.0,
        **kw: Any,
    ) -> None:
        fill = fill or str(kw.get("fill_color") or kw.get("color") or "")
        fill_gradient = self._norm_grad(fill_gradient or kw.get("gradient"))
        outline = outline or str(kw.get("color_name") or kw.get("stroke") or "")
        self.strokes.append({
            "type": "polygon",
            "points": [[float(pt[0]), float(pt[1])] for pt in points],
            "fill_color": fill, "fill_gradient": fill_gradient, "grad_dir": grad_dir,
            "color_name": outline, "no_outline": not bool(outline),
            "brush_size": float(kw.get("brush_size", brush)), "smooth": bool(smooth),
            "opacity": float(opacity), "softness": float(softness),
        })

    def bezier(
        self,
        points: list[list[float]] | list[tuple[float, float]],
        closed: bool = True,
        fill: str = "",
        fill_gradient: list[str] | tuple[str, ...] | None = None,
        grad_dir: str = "vertical",
        outline: str = "",
        brush: float = 2.5,
        opacity: float = 1.0,
        softness: float = 0.0,
        **kw: Any,
    ) -> None:
        fill = fill or str(kw.get("fill_color") or kw.get("color") or "")
        fill_gradient = self._norm_grad(fill_gradient or kw.get("gradient"))
        outline = outline or str(kw.get("color_name") or kw.get("stroke") or "")
        self.strokes.append({
            "type": "bezier",
            "points": [[float(pt[0]), float(pt[1])] for pt in points],
            "closed": bool(closed),
            "fill_color": fill, "fill_gradient": fill_gradient, "grad_dir": grad_dir,
            "color_name": outline, "no_outline": not bool(outline),
            "brush_size": float(kw.get("brush_size", brush)), "opacity": float(opacity), "softness": float(softness),
        })

    def ribbon(
        self,
        points: list[list[float]] | list[tuple[float, float]],
        color: str = "#fff5eb",
        brush: float = 4.0,
        opacity: float = 0.45,
        softness: float = 0.25,
        **kw: Any,
    ) -> None:
        self.strokes.append({
            "type": "shading_band",
            "points": [[float(pt[0]), float(pt[1])] for pt in points],
            "color_name": str(kw.get("color_name") or color), "brush_size": float(kw.get("brush_size", brush)),
            "opacity": float(opacity), "softness": float(softness),
        })

    def circle(
        self,
        cx: float,
        cy: float,
        r: float,
        fill: str = "",
        fill_gradient: list[str] | tuple[str, ...] | None = None,
        grad_dir: str = "vertical",
        outline: str = "",
        brush: float = 2.2,
        opacity: float = 1.0,
        softness: float = 0.0,
        **kw: Any,
    ) -> None:
        fill = fill or str(kw.get("fill_color") or kw.get("color") or "")
        fill_gradient = self._norm_grad(fill_gradient or kw.get("gradient"))
        outline = outline or str(kw.get("color_name") or kw.get("stroke") or "")
        self.strokes.append({
            "type": "circle",
            "cx": float(cx), "cy": float(cy), "r": float(r),
            "fill_color": fill, "fill_gradient": fill_gradient, "grad_dir": grad_dir,
            "color_name": outline, "no_outline": not bool(outline),
            "brush_size": float(kw.get("brush_size", brush)), "opacity": float(opacity), "softness": float(softness),
        })

    def ellipse(
        self,
        cx: float,
        cy: float,
        rx: float,
        ry: float,
        angle: float = 0.0,
        fill: str = "",
        fill_gradient: list[str] | tuple[str, ...] | None = None,
        grad_dir: str = "vertical",
        outline: str = "",
        brush: float = 2.2,
        opacity: float = 1.0,
        softness: float = 0.0,
        **kw: Any,
    ) -> None:
        fill = fill or str(kw.get("fill_color") or kw.get("color") or "")
        fill_gradient = self._norm_grad(fill_gradient or kw.get("gradient"))
        outline = outline or str(kw.get("color_name") or kw.get("stroke") or "")
        self.strokes.append({
            "type": "ellipse",
            "cx": float(cx), "cy": float(cy), "rx": float(rx), "ry": float(ry),
            "angle": float(angle),
            "fill_color": fill, "fill_gradient": fill_gradient, "grad_dir": grad_dir,
            "color_name": outline, "no_outline": not bool(outline),
            "brush_size": float(kw.get("brush_size", brush)), "opacity": float(opacity), "softness": float(softness),
        })

    def arc(
        self,
        cx: float,
        cy: float,
        r: float,
        start_deg: float,
        end_deg: float,
        color: str = "#ffffff",
        brush: float = 2.5,
        opacity: float = 0.85,
        softness: float = 0.0,
        **kw: Any,
    ) -> None:
        self.strokes.append({
            "type": "arc",
            "cx": float(cx), "cy": float(cy), "r": float(r),
            "start_deg": float(start_deg), "end_deg": float(end_deg),
            "color_name": str(kw.get("color_name") or color), "brush_size": float(kw.get("brush_size", brush)),
            "opacity": float(opacity), "softness": float(softness),
        })

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        color: str = "#ffffff",
        brush: float = 2.2,
        opacity: float = 0.9,
        softness: float = 0.0,
        **kw: Any,
    ) -> None:
        self.strokes.append({
            "type": "line",
            "x1": float(x1), "y1": float(y1), "x2": float(x2), "y2": float(y2),
            "color_name": str(kw.get("color_name") or color), "brush_size": float(kw.get("brush_size", brush)),
            "opacity": float(opacity), "softness": float(softness),
        })

    def glow(
        self,
        cx: float,
        cy: float,
        r: float,
        color: str = "#ffdf73",
        core_color: str = "#ffffff",
        opacity: float = 0.42,
        layers: int = 6,
    ) -> None:
        self.strokes.append({
            "type": "glow",
            "cx": float(cx), "cy": float(cy), "r": float(r),
            "color_name": color, "core_color": core_color,
            "opacity": float(opacity), "layers": int(layers),
        })

    def light_beam(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        width_start: float = 3.0,
        width_end: float = 26.0,
        color: str = "#ffe89c",
        opacity: float = 0.45,
    ) -> None:
        """Continuous feathered volumetric spotlight / headlight beam (zero hard cone edges!)."""
        self.strokes.append({
            "type": "light_beam",
            "x0": float(x0), "y0": float(y0), "x1": float(x1), "y1": float(y1),
            "width_start": float(width_start), "width_end": float(width_end),
            "color_name": color, "opacity": float(opacity),
        })

    def mountain(
        self,
        x_left: float,
        x_peak: float,
        x_right: float,
        y_peak: float,
        y_base: float = 62.0,
        sunlit_colors: list[str] | tuple[str, ...] | None = None,
        shadow_colors: list[str] | tuple[str, ...] | None = None,
        snow_ratio: float = 0.38,
        snow_sun: str = "#fff4e0",
        snow_shadow: str = "#7e96c2",
        light_from: str = "right",
        seed: int = 11,
        profile: str = "alpine",
        mist_color: str = "#e09ea2",
    ) -> None:
        """
        Draws a 3D heightfield-shaded craggy alpine peak (`profile="alpine"`) or graceful concave
        Mount Fuji volcano (`profile="volcano"`) with true directional surface-normal lighting,
        eroded rock gullies, slope-dependent snowfields, and atmospheric base haze!
        """
        sun_c = self._norm_grad(sunlit_colors) or ["#b0727a", "#5f4061"]
        shd_c = self._norm_grad(shadow_colors) or ["#242448", "#10142b"]
        self.strokes.append({
            "type": "mountain_3d",
            "x_left": float(x_left), "x_peak": float(x_peak), "x_right": float(x_right),
            "y_peak": float(y_peak), "y_base": float(y_base),
            "sunlit_color": sun_c[0], "shadow_color": shd_c[0],
            "snow_ratio": float(snow_ratio), "snow_sun": snow_sun, "snow_shadow": snow_shadow,
            "light_from": light_from, "seed": int(seed), "profile": profile, "mist_color": mist_color,
        })

    def smoke_plume(
        self,
        cx: float,
        cy: float,
        w: float = 42.0,
        h: float = 16.0,
        colors: list[str] | tuple[str, ...] | None = None,
        count: int = 24,
        opacity: float = 0.92,
        seed: int = 77,
    ) -> None:
        """Draws dramatic 3D-lit billowing volumetric smoke illuminated from within by flame/sunlight."""
        pal = list(colors) if colors else ["#ffe09e", "#e09876", "#362e4a"]
        self.strokes.append({
            "type": "smoke_plume_3d",
            "cx": float(cx), "cy": float(cy), "w": float(w), "h": float(h),
            "core_color": pal[0], "mid_color": pal[min(1, len(pal) - 1)], "shadow_color": pal[-1],
            "opacity": float(opacity), "seed": int(seed),
        })

    def sun(
        self,
        cx: float,
        cy: float,
        r: float = 8.0,
        color: str = "#ffd476",
        glow_r: float = 34.0,
        opacity: float = 0.85,
    ) -> None:
        self.strokes.append({
            "type": "sun_corona",
            "cx": float(cx), "cy": float(cy), "r": float(r),
            "glow_r": float(glow_r), "color_name": color, "opacity": float(opacity),
        })

    def crescent_moon(
        self,
        cx: float,
        cy: float,
        r: float = 6.5,
        moon_color: str = "#fff7d6",
        glow_r: float = 18.0,
        sky_color: str = "#0b1330",
    ) -> None:
        self.glow(cx, cy, glow_r, "#b8d4ff", core_color="#fffdf0", opacity=0.38, layers=6)
        self.strokes.append({
            "type": "crescent_moon_shape",
            "cx": float(cx), "cy": float(cy), "r": float(r),
            "moon_color": moon_color, "opacity": 0.98,
        })

    def mist_band(
        self,
        y_top: float,
        y_bottom: float,
        color: str = "#ffdcc4",
        opacity: float = 0.28,
    ) -> None:
        self.strokes.append({
            "type": "mist_band",
            "y_top": float(y_top), "y_bottom": float(y_bottom),
            "color_name": color, "opacity": float(opacity),
        })

    def foliage_cluster(
        self,
        cx: float,
        cy: float,
        rx: float = 14.0,
        ry: float = 10.0,
        colors: list[str] | None = None,
        count: int = 32,
        opacity: float = 0.95,
        seed: int = 101,
    ) -> None:
        self.strokes.append({
            "type": "foliage_cluster",
            "cx": float(cx), "cy": float(cy), "rx": float(rx), "ry": float(ry),
            "colors": colors or ["#8c1d18", "#c83e2b", "#e86a24", "#f4a236"],
            "count": int(count), "opacity": float(opacity), "seed": int(seed),
        })

    def reflect_region(
        self,
        horizon_y: float = 62.0,
        y_bottom: float = 100.0,
        opacity: float = 0.58,
        tint_color: str = "#102442",
        ripple_amp: float = 5.0,
    ) -> None:
        """Creates a realistic wave-rippled mirror reflection of everything above horizon_y!"""
        self.strokes.append({
            "type": "reflect_region",
            "horizon_y": float(horizon_y), "y_bottom": float(y_bottom),
            "opacity": float(opacity), "tint_color": tint_color, "ripple_amp": float(ripple_amp),
        })

    def cloud(
        self,
        cx: float | None = None,
        cy: float | None = None,
        w: float | None = None,
        h: float | None = None,
        top_color: str = "#ffd8b8",
        bottom_color: str = "#6b4469",
        opacity: float = 0.62,
        **kw: Any,
    ) -> None:
        cx_f = float(cx if cx is not None else kw.get("x", 50.0))
        cy_f = float(cy if cy is not None else kw.get("y", 18.0))
        sz = kw.get("size", kw.get("r"))
        w_f = float(w if w is not None else (float(sz) * 2.2 if sz is not None else kw.get("width", 20.0)))
        h_f = float(h if h is not None else (float(sz) * 0.65 if sz is not None else kw.get("height", 6.0)))
        tc = str(kw.get("color_top") or kw.get("color") or top_color)
        bc = str(kw.get("color_bottom") or bottom_color)
        self.strokes.append({
            "type": "cloud_cluster",
            "cx": cx_f, "cy": cy_f, "w": w_f, "h": h_f,
            "color_top": tc, "color_bottom": bc, "opacity": float(opacity),
        })

    def stars(self, count: int = 45, y_max: float = 48.0, color: str = "#fff7e6", seed: int = 7) -> None:
        self.strokes.append({
            "type": "starfield", "count": int(count), "y_max": float(y_max),
            "color_name": color, "seed": int(seed),
        })

    def spoked_wheel(
        self,
        cx: float,
        cy: float,
        r: float = 10.5,
        spokes: int = 6,
        tire_color: str = "#1c1f24",
        rim_color: str = "#dce3ec",
        caliper_color: str = "#c81d25",
    ) -> None:
        self.strokes.append({
            "type": "spoked_wheel",
            "cx": float(cx), "cy": float(cy), "r": float(r),
            "spokes": int(spokes), "tire_color": tire_color,
            "rim_color": rim_color, "caliper_color": caliper_color,
        })

    def pine_tree(
        self,
        x: float,
        y: float,
        h: float = 18.0,
        w: float | None = None,
        fill_color: str = "#0d261d",
        highlight_color: str = "#265942",
        opacity: float = 1.0,
    ) -> None:
        self.strokes.append({
            "type": "pine_tree",
            "x": float(x), "y": float(y), "h": float(h),
            "w": float(w if w is not None else h * 0.42),
            "fill_color": fill_color, "highlight_color": highlight_color,
            "opacity": float(opacity),
        })

    def water_ripples(
        self,
        cx: float,
        y_top: float,
        y_bottom: float,
        w_top: float = 10.0,
        w_bottom: float = 26.0,
        color: str = "#ffd580",
        count: int = 18,
        opacity: float = 0.65,
    ) -> None:
        self.strokes.append({
            "type": "water_ripples",
            "cx": float(cx), "y_top": float(y_top), "y_bottom": float(y_bottom),
            "w_top": float(w_top), "w_bottom": float(w_bottom),
            "color_name": color, "count": int(count), "opacity": float(opacity),
        })

    def triangle(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        x3: float,
        y3: float,
        fill: str = "",
        fill_gradient: list[str] | tuple[str, ...] | None = None,
        grad_dir: str = "vertical",
        outline: str = "",
        brush: float = 2.2,
        opacity: float = 1.0,
        softness: float = 0.0,
        **kw: Any,
    ) -> None:
        self.polygon(
            [[x1, y1], [x2, y2], [x3, y3]],
            fill=fill, fill_gradient=fill_gradient, grad_dir=grad_dir,
            outline=outline, brush=brush, opacity=opacity, softness=softness, **kw,
        )

    def rocky_cliff(
        self,
        points: list[list[float]] | list[tuple[float, float]],
        sunlit_colors: list[str] | tuple[str, ...] | None = None,
        shadow_colors: list[str] | tuple[str, ...] | None = None,
        light_from: str = "right",
        seed: int = 37,
    ) -> None:
        """Draws a sculpted 3D heightfield-shaded craggy basalt coastal cliff with geological strata & moonlit rim."""
        pts = [[float(pt[0]), float(pt[1])] for pt in points]
        if len(pts) < 3:
            return
        shd = self._norm_grad(shadow_colors) or ["#101422", "#090c14"]
        lit = self._norm_grad(sunlit_colors) or ["#6c7ea6", "#384361"]
        self.strokes.append({
            "type": "cliff_3d",
            "points": pts,
            "sunlit_color": lit[0],
            "shadow_color": shd[0],
            "light_from": light_from,
            "seed": int(seed),
        })

    def tapered_tower(
        self,
        cx: float,
        y_top: float,
        y_bottom: float,
        w_top: float = 4.6,
        w_bottom: float = 9.4,
        stripes: int = 5,
        colors: list[str] | tuple[str, ...] | None = None,
        lit_side: str = "right",
        gallery: bool = True,
        lantern_glow: bool = True,
        cap_color: str = "#b81d24",
    ) -> None:
        """Draws a cylindrical 3D side-shaded tapered tower/lighthouse with bands, balcony, lantern room & cap."""
        cx_f, yt, yb = float(cx), float(y_top), float(y_bottom)
        wt, wb = float(w_top), float(w_bottom)
        h = max(8.0, yb - yt)
        pal = list(colors) if colors and len(colors) >= 2 else ["#c81d25", "#f2f0eb"]
        n = max(1, min(int(stripes), 10))
        right_lit = str(lit_side).lower() != "left"

        # Draw true 3D weathered stone tapered cylinder with cosine normal lighting & warm lantern spill!
        self.strokes.append({
            "type": "cylinder_3d",
            "cx": cx_f, "y_top": yt, "y_bot": yb, "w_top": wt, "w_bot": wb,
            "stripes": n, "colors": pal, "lit_side": lit_side,
            "material": "stone", "warm_top_glow": 0.45 if lantern_glow else 0.0,
            "warm_bot_glow": 0.0, "seed": 61,
        })
        self.rect(cx_f - wt * 0.52, yt, wt * 1.04, 1.8, fill="#0c101c", opacity=0.58)

        # Small vertical dark recessed slit windows + warm lantern rim spill + base arched doorway
        for w_i in range(1, min(4, n)):
            wy = yt + h * (w_i / float(n) + 0.04)
            self.rounded_rect(cx_f - 0.55, wy, 1.1, 2.5, radius=0.4, fill="#111622", outline="#4a5266", brush=0.9)
        # Subtle stone masonry seams across tower bands
        for s_i in range(1, n * 2):
            sy = yt + h * (s_i / float(n * 2))
            hw_s = (wt + (wb - wt) * (s_i / float(n * 2))) * 0.49
            self.line(cx_f - hw_s, sy, cx_f + hw_s, sy, color="#1a1f2e", brush=0.8, opacity=0.22)
        # Warm arched doorway at lighthouse base
        self.rounded_rect(cx_f - wb * 0.16, yb - h * 0.13, wb * 0.32, h * 0.13, radius=1.2,
                          fill_gradient=["#4d3422", "#221710"], outline="#6b7488", brush=1.0)

        if gallery:
            # Gallery overhang shadow + dark iron walkway deck & handrail
            gw = wt * 1.65
            self.rect(cx_f - gw * 0.5, yt - 1.2, gw, 1.6, fill_gradient=["#32394a", "#12151f"], grad_dir="vertical")
            self.line(cx_f - gw * 0.5, yt - 3.0, cx_f + gw * 0.5, yt - 3.0, color="#1b202e", brush=1.4)
            for k in range(7):
                rx = cx_f - gw * 0.48 + gw * 0.96 * (k / 6.0)
                self.line(rx, yt - 3.0, rx, yt - 1.2, color="#1b202e", brush=1.1)

            # Lantern glass room
            lw = wt * 0.82
            lh = max(4.2, h * 0.13)
            ly_top = yt - 1.2 - lh
            if lantern_glow:
                self.glow(cx_f, ly_top + lh * 0.5, r=lh * 2.8, color="#ffcf66", core_color="#fffef0", opacity=0.62)
                self.rect(cx_f - lw * 0.5, ly_top, lw, lh, fill_gradient=["#fffef2", "#ffd970", "#f5a638"], grad_dir="horizontal")
            else:
                self.rect(cx_f - lw * 0.5, ly_top, lw, lh, fill_gradient=["#9bb5d6", "#465a78"], grad_dir="horizontal")
            # Dark iron lantern mullions
            for m_f in (-0.5, -0.18, 0.18, 0.5):
                self.line(cx_f + lw * m_f, ly_top, cx_f + lw * m_f, yt - 1.2, color="#181c26", brush=1.3)
            self.line(cx_f - lw * 0.5, ly_top + lh * 0.5, cx_f + lw * 0.5, ly_top + lh * 0.5, color="#181c26", brush=1.0)

            # Conical crimson dome cap + finial spire
            cr, cg, cb = resolve_color_rgb(cap_color)
            cap_dark = rgb_to_hex((int(cr * 0.42), int(cg * 0.40), int(cb * 0.45)))
            cap_hi = rgb_to_hex((min(255, int(cr * 1.15 + 16)), min(255, int(cg * 1.1 + 10)), min(255, int(cb * 1.05 + 8))))
            cap_h = max(3.6, lh * 0.82)
            self.polygon(
                [[cx_f, ly_top - cap_h], [cx_f + lw * 0.68, ly_top + 0.3], [cx_f - lw * 0.68, ly_top + 0.3]],
                fill_gradient=[cap_dark, cap_color, cap_hi] if right_lit else [cap_hi, cap_color, cap_dark],
                grad_dir="horizontal",
            )
            self.line(cx_f, ly_top - cap_h - 2.6, cx_f, ly_top - cap_h + 0.2, color="#d8dde6", brush=1.4)

    def ringed_planet(
        self,
        cx: float,
        cy: float,
        r: float = 15.0,
        body_colors: list[str] | tuple[str, ...] | None = None,
        ring_colors: list[str] | tuple[str, ...] | None = None,
        tilt_deg: float = -18.0,
        seed: int = 91,
    ) -> None:
        """Draws a photorealistic 3D banded gas giant with turbulent cloud belts, crescent shadow & Cassini rings."""
        self.glow(float(cx), float(cy), r=float(r) * 1.55, color="#e8b88a", core_color="#fff7e6", opacity=0.22)
        self.strokes.append({
            "type": "planet_3d",
            "cx": float(cx), "cy": float(cy), "r": float(r),
            "tilt_deg": float(tilt_deg), "seed": int(seed),
        })

    def fastback_body(
        self,
        x_left: float = 16.0,
        x_right: float = 84.0,
        y_wheel: float = 75.0,
        body_colors: list[str] | tuple[str, ...] | None = None,
        glass_colors: list[str] | tuple[str, ...] | None = None,
        chrome_color: str = "#e8eff7",
        facing: str = "right",
        include_wheels: bool = True,
    ) -> None:
        """
        Draws a museum-grade sculpted side-profile 1960s fastback sports coupe with 3D paint
        gradients, tall fastback cabin greenhouse, sunset glass reflections, chrome bumpers &
        trim, compact headlight + ruby taillight glows, cast shadow, and two spoked_wheels.
        """
        xl, xr, yw = float(x_left), float(x_right), float(y_wheel)
        L = max(30.0, xr - xl)
        H = L * 0.52  # Visual 2:1 widescreen aspect -> ~3.85:1 classic GT fastback
        flip = str(facing).lower() == "left"
        b_grad = self._norm_grad(body_colors) or ["#ff5260", "#c81d25", "#5a0812"]
        g_grad = self._norm_grad(glass_colors) or ["#5b84bd", "#1c355c", "#0a1426"]

        def pt(u: float, v: float) -> list[float]:
            # u: 0 (rear tail) -> 1 (front nose); v: 0 (wheel center line) -> 1 (roof top)
            px = (xr - u * L) if flip else (xl + u * L)
            py = yw - v * H
            return [round(px, 2), round(py, 2)]

        # 1. Deep grounded contact shadow + subtle crimson wet-asphalt reflection beneath car!
        wr = round(H * 0.295, 2)
        self.ellipse(round((xl + xr) * 0.5, 2), round(yw + wr * 1.15, 2), round(L * 0.46, 2), round(wr * 0.55, 2),
                     fill="#8a1220", opacity=0.26, softness=0.45)
        self.ellipse(round((xl + xr) * 0.5, 2), round(yw + wr * 0.90, 2), round(L * 0.50, 2), round(wr * 0.44, 2),
                     fill="#05060a", opacity=0.84, softness=0.32)
        for u_w in (0.22, 0.79):
            wp = pt(u_w, 0.0)
            self.ellipse(wp[0], round(yw + wr * 0.92, 2), round(wr * 0.92, 2), round(wr * 0.22, 2),
                         fill="#020305", opacity=0.92, softness=0.14)

        # 2. Dark inner chassis underbody
        self.polygon([pt(0.06, -0.02), pt(0.94, -0.02), pt(0.92, 0.25), pt(0.08, 0.25)], fill="#0d0f14")

        # 3 & 4. Sculpted fastback cabin roof + lower crimson body with TRUE 3D curved metallic clearcoat reflection!
        roof_pts = [
            pt(0.14, 0.49), pt(0.24, 0.67), pt(0.36, 0.86), pt(0.47, 0.96),
            pt(0.58, 0.95), pt(0.67, 0.77), pt(0.74, 0.54), pt(0.75, 0.46), pt(0.14, 0.46),
        ]
        body_pts = [
            pt(0.01, 0.28), pt(0.03, 0.47), pt(0.16, 0.51), pt(0.34, 0.52),
            pt(0.66, 0.52), pt(0.84, 0.49), pt(0.96, 0.42), pt(0.99, 0.30),
            pt(0.97, 0.08), pt(0.89, 0.04), pt(0.10, 0.04), pt(0.02, 0.12),
        ]
        self.strokes.append({
            "type": "car_body_3d",
            "roof_points": roof_pts, "body_points": body_pts,
            "base_color": b_grad[1] if len(b_grad) >= 2 else b_grad[0],
            "sky_hi": "#ffd6a0", "sky_mid": "#b0486c", "ground_color": "#0e0c18",
        })

        # 5. Subtle sculpted wheel-arch haunch reflections + sleek side mirror, chin spoiler & exhaust
        self.ribbon([pt(0.11, 0.34), pt(0.22, 0.44), pt(0.32, 0.36)], color="#ffdfd4", brush=2.8, opacity=0.45, softness=0.18)
        self.ribbon([pt(0.69, 0.35), pt(0.79, 0.44), pt(0.89, 0.36)], color="#ffdfd4", brush=2.8, opacity=0.45, softness=0.18)
        self.rounded_rect(pt(0.61, 0.56)[0], pt(0.61, 0.56)[1], L * 0.042, H * 0.065, radius=1.0,
                          fill_gradient=[b_grad[0], b_grad[-1]])
        self.polygon([pt(0.90, 0.05), pt(0.99, 0.08), pt(0.98, 0.03), pt(0.89, 0.02)], fill="#161920")
        ex = pt(0.015, 0.07)
        self.rounded_rect(ex[0] - 1.5, ex[1], 3.2, 1.4, radius=0.5, fill_gradient=["#ffffff", "#98a4b5", "#3a404d"])

        # 6. Tinted fastback side greenhouse windows (rear quarter + main door window) + sunset glass glints
        win_rear = [pt(0.23, 0.55), pt(0.35, 0.78), pt(0.45, 0.87), pt(0.46, 0.55)]
        win_front = [pt(0.49, 0.55), pt(0.49, 0.87), pt(0.57, 0.86), pt(0.69, 0.55)]
        self.polygon(win_rear, fill_gradient=g_grad, grad_dir="diag", outline=chrome_color, brush=1.4)
        self.polygon(win_front, fill_gradient=g_grad, grad_dir="diag", outline=chrome_color, brush=1.4)
        # Diagonal sunset specular streaks on glass
        self.ribbon([pt(0.34, 0.76), pt(0.41, 0.58)], color="#ffcca3", brush=3.0, opacity=0.42, softness=0.12)
        self.ribbon([pt(0.52, 0.83), pt(0.61, 0.58)], color="#ffe0c2", brush=3.4, opacity=0.48, softness=0.12)
        # B-pillar & subtle door cut lines + chrome handle
        self.polygon([pt(0.455, 0.54), pt(0.45, 0.88), pt(0.49, 0.88), pt(0.495, 0.54)], fill="#1c1f26")
        self.line(*pt(0.38, 0.14), *pt(0.38, 0.48), color="#4a070d", brush=1.2, opacity=0.65)
        self.line(*pt(0.66, 0.14), *pt(0.66, 0.49), color="#4a070d", brush=1.2, opacity=0.65)
        self.rounded_rect(pt(0.42, 0.43)[0], pt(0.42, 0.43)[1], L * 0.038, H * 0.032, radius=0.4,
                          fill_gradient=["#dbe4f0", "#7d8899", "#3d4452"])
        # Subtle chrome beltline accent trim (sleek metallic gradient instead of flat white line)
        self.line(*pt(0.05, 0.31), *pt(0.94, 0.30), color="#d0dae6", brush=1.4, opacity=0.58)
        # Rear bumper
        rb = pt(0.0, 0.22)
        self.rounded_rect(rb[0] - (0.0 if not flip else L * 0.045), rb[1], L * 0.055, H * 0.13, radius=1.2,
                          fill_gradient=["#ffffff", chrome_color, "#7d8899"], outline="#3a424f", brush=1.2)
        # Front bumper
        fb = pt(0.955, 0.22)
        self.rounded_rect(fb[0] - (0.0 if not flip else L * 0.055), fb[1], L * 0.06, H * 0.13, radius=1.2,
                          fill_gradient=["#ffffff", chrome_color, "#7d8899"], outline="#3a424f", brush=1.2)

        # 8. Compact golden headlight & ruby taillight lenses + soft glows + warm headlight asphalt light pool!
        hl = pt(0.975, 0.34)
        self.glow(hl[0], hl[1], r=H * 0.26, color="#ffd86b", core_color="#ffffff", opacity=0.65)
        self.circle(hl[0], hl[1], r=H * 0.068, fill_gradient=["#ffffff", "#ffe17d", "#f5a623"], outline="#9a6b18", brush=1.0)
        # Warm golden illumination pool projected onto the dark asphalt right ahead of the car
        pool_x = hl[0] + (L * 0.24 if not flip else -L * 0.24)
        self.ellipse(round(pool_x, 2), round(yw + wr * 0.72, 2), round(L * 0.26, 2), round(wr * 0.55, 2),
                     fill_gradient=["#ffdf85", "#a86824"], opacity=0.28, softness=0.45)
        tl = pt(0.022, 0.35)
        self.glow(tl[0], tl[1], r=H * 0.24, color="#ff2a3c", core_color="#ff9ea8", opacity=0.60)
        self.rounded_rect(tl[0] - 0.8, tl[1] - 2.0, 1.6, 4.0, radius=0.6, fill="#ff2a3c", outline="#6e0710", brush=1.0)

        # 9. Dark recessed wheel-well arches + TWO full chrome spoked wheels cleanly seated!
        w_rear = pt(0.22, 0.0)
        w_front = pt(0.79, 0.0)
        for wx, wy in (w_rear, w_front):
            self.circle(wx, wy - 0.6, r=wr * 1.15, fill="#0c0e14")
            self.arc(wx, wy - 0.6, r=wr * 1.18, start_deg=190, end_deg=350, color=chrome_color, brush=2.2, opacity=0.88)
            if include_wheels:
                self.spoked_wheel(wx, wy, r=wr, spokes=6, tire_color="#1a1d24", rim_color=chrome_color, caliper_color="#d61f2c")
        # 10. Subtle rain-slicked twilight wet-asphalt reflection directly below the coupe tires!
        self.reflect_region(horizon_y=min(88.0, yw + wr * 0.92), y_bottom=100.0, opacity=0.38, tint_color="#0e1018", ripple_amp=2.0)

    def rocket_ship(
        self,
        cx: float = 52.0,
        y_top: float = 10.0,
        y_bottom: float = 64.0,
        w: float = 11.5,
        hull_colors: list[str] | tuple[str, ...] | None = None,
        accent_color: str = "#c81d25",
        flame_len: float = 24.0,
    ) -> None:
        """Draws a retro-futuristic 3D silver & crimson rocket ship with swept fins, portholes & roaring exhaust."""
        cx_f, yt, yb = float(cx), float(y_top), float(y_bottom)
        h = max(20.0, yb - yt)
        hw = float(w) * 0.5
        h_cols = self._norm_grad(hull_colors) or ["#f5f8fc", "#b4bfcf", "#445066"]
        ar, ag, ab = resolve_color_rgb(accent_color)
        acc_hi = rgb_to_hex((min(255, int(ar * 1.2 + 24)), min(255, int(ag * 1.15 + 14)), min(255, int(ab * 1.1 + 12))))
        acc_dk = rgb_to_hex((int(ar * 0.42), int(ag * 0.36), int(ab * 0.40)))

        # 1. Roaring incandescent Mach shock-diamond exhaust flame plume blasting downward!
        fl = max(10.0, float(flame_len))
        self.glow(cx_f, yb + fl * 0.40, r=fl * 1.15, color="#ff8824", core_color="#fff9db", opacity=0.78)
        self.polygon(
            [[cx_f - hw * 0.56, yb], [cx_f + hw * 0.56, yb], [cx_f + hw * 0.80, yb + fl * 0.45],
             [cx_f, yb + fl], [cx_f - hw * 0.80, yb + fl * 0.45]],
            fill_gradient=["#fff9de", "#ffbc38", "#ff4d0e"], grad_dir="vertical", softness=0.14,
        )
        self.polygon(
            [[cx_f - hw * 0.34, yb], [cx_f + hw * 0.34, yb], [cx_f + hw * 0.42, yb + fl * 0.36],
             [cx_f, yb + fl * 0.78], [cx_f - hw * 0.42, yb + fl * 0.36]],
            fill_gradient=["#ffffff", "#fff7c2", "#ffae34"], grad_dir="vertical", softness=0.06,
        )
        # Bright incandescent Mach shock diamonds pulsing inside exhaust core
        for d_f in (0.20, 0.42, 0.62):
            dy = yb + fl * d_f
            self.ellipse(cx_f, dy, hw * 0.22 * (1.1 - d_f * 0.5), fl * 0.08, fill="#ffffff", opacity=0.88, softness=0.10)

        # 2. Dark metallic engine bell nozzle
        self.polygon(
            [[cx_f - hw * 0.45, yb - 2.5], [cx_f + hw * 0.45, yb - 2.5],
             [cx_f + hw * 0.62, yb + 1.4], [cx_f - hw * 0.62, yb + 1.4]],
            fill_gradient=["#2a303d", "#748096", "#1a1e28"], grad_dir="horizontal",
        )

        # 3. Swept crimson tail fins (left & right)
        fin_top = yb - h * 0.34
        fin_bot = yb + h * 0.06
        left_fin = [
            [cx_f - hw * 0.85, fin_top],
            [cx_f - hw * 1.95, fin_top + h * 0.22],
            [cx_f - hw * 1.80, fin_bot],
            [cx_f - hw * 0.88, yb - h * 0.04],
        ]
        right_fin = [
            [cx_f + hw * 0.85, fin_top],
            [cx_f + hw * 1.95, fin_top + h * 0.22],
            [cx_f + hw * 1.80, fin_bot],
            [cx_f + hw * 0.88, yb - h * 0.04],
        ]
        self.polygon(left_fin, fill_gradient=[acc_hi, accent_color, acc_dk], grad_dir="horizontal", outline=acc_dk, brush=1.2)
        self.polygon(right_fin, fill_gradient=[accent_color, acc_dk], grad_dir="horizontal", outline=acc_dk, brush=1.2)

        # 4. True 3D brushed-aluminum metallic cylindrical fuselage with specular highlight & fiery exhaust bounce!
        self.strokes.append({
            "type": "cylinder_3d",
            "cx": cx_f, "y_top": yt + h * 0.22, "y_bot": yb - 1.0,
            "w_top": hw * 1.46, "w_bot": hw * 1.78,
            "stripes": 1, "colors": [h_cols[0]], "lit_side": "left",
            "material": "metal", "warm_top_glow": 0.0, "warm_bot_glow": 1.15, "seed": 83,
        })
        # Crimson aerodynamic waist band shaded with 3D cylindrical metal specular
        self.strokes.append({
            "type": "cylinder_3d",
            "cx": cx_f, "y_top": yt + h * 0.64, "y_bot": yt + h * 0.71,
            "w_top": hw * 1.74, "w_bot": hw * 1.76,
            "stripes": 1, "colors": [accent_color], "lit_side": "left",
            "material": "metal", "warm_top_glow": 0.0, "warm_bot_glow": 0.55, "seed": 89,
        })
        # 5. Crimson pointed nosecone with 3D metallic sheen + classic black-and-white aerospace roll-pattern band + rivets!
        nose_pts = [
            [cx_f, yt],
            [cx_f + hw * 0.48, yt + h * 0.14],
            [cx_f + hw * 0.74, yt + h * 0.23],
            [cx_f - hw * 0.74, yt + h * 0.23],
            [cx_f - hw * 0.48, yt + h * 0.14],
        ]
        self.polygon(nose_pts, fill_gradient=[acc_hi, accent_color, acc_dk], grad_dir="horizontal")
        self.line(cx_f, yt - 4.2, cx_f, yt + 0.5, color="#e8eef7", brush=1.8)
        # Classic retro-space black-and-white checkered roll-pattern band just below nosecone
        chk_y = yt + h * 0.235
        chk_h = h * 0.048
        chk_w = hw * 1.48
        for c_i in range(6):
            cx_b = (cx_f - chk_w * 0.5) + c_i * (chk_w / 6.0)
            col_c = "#171c28" if c_i % 2 == 0 else "#dce4f0"
            self.rect(cx_b, chk_y, chk_w / 6.0 + 0.1, chk_h, fill=col_c, opacity=0.88)
        # Hull panel seam lines + crisp specular reflection strip & warm fiery orange bottom reflection on fins!
        self.line(cx_f - hw * 0.78, yt + h * 0.31, cx_f + hw * 0.78, yt + h * 0.31, color="#3a4559", brush=1.1, opacity=0.7)
        self.line(cx_f - hw * 0.86, yt + h * 0.78, cx_f + hw * 0.86, yt + h * 0.78, color="#3a4559", brush=1.1, opacity=0.7)
        self.ribbon([[cx_f - hw * 0.34, yt + h * 0.24], [cx_f - hw * 0.40, yt + h * 0.58], [cx_f - hw * 0.30, yb - 4.0]],
                    color="#ffffff", brush=2.6, opacity=0.62, softness=0.12)
        self.ribbon([[cx_f + hw * 0.28, yb - h * 0.30], [cx_f + hw * 0.36, yb - 3.0]],
                    color="#ffab4c", brush=3.4, opacity=0.58, softness=0.18)

        # 6. Center dorsal crimson fin
        self.polygon(
            [[cx_f - hw * 0.14, fin_top + h * 0.04], [cx_f + hw * 0.14, fin_top + h * 0.04],
             [cx_f + hw * 0.20, fin_bot - 1.0], [cx_f - hw * 0.20, fin_bot - 1.0]],
            fill_gradient=[acc_hi, accent_color, acc_dk], grad_dir="horizontal",
        )

        # 7. Sleek aerospace recessed cockpit visor + glowing warm instrument porthole & metallic fuselage rivets
        vy = yt + h * 0.36
        vw = hw * 0.92
        vh = h * 0.085
        self.rounded_rect(cx_f - vw * 0.54, vy - vh * 0.54, vw * 1.08, vh * 1.08, radius=1.2,
                          fill_gradient=["#1c2230", "#68768f", "#141824"], grad_dir="horizontal")
        self.glow(cx_f, vy, r=vw * 1.2, color="#6ee7ff", core_color="#ffffff", opacity=0.35)
        self.rounded_rect(cx_f - vw * 0.46, vy - vh * 0.44, vw * 0.92, vh * 0.88, radius=0.9,
                          fill_gradient=["#8beeff", "#1b6fa8", "#0a1e38"], grad_dir="diag")
        self.ribbon([[cx_f - vw * 0.34, vy - vh * 0.25], [cx_f + vw * 0.12, vy - vh * 0.25]],
                    color="#ffffff", brush=1.4, opacity=0.78, softness=0.06)
        # Compact secondary circular sensor viewport with deep metallic bezel
        py2 = yt + h * 0.51
        pr2 = max(1.1, hw * 0.26)
        self.circle(cx_f, py2, pr2 * 1.32, fill_gradient=["#d8e2f0", "#4b566b", "#181d29"], outline="#11151f", brush=0.9)
        self.glow(cx_f, py2, pr2 * 1.8, color="#ffcf70", core_color="#fff7d6", opacity=0.42)
        self.circle(cx_f, py2, pr2, fill_gradient=["#fff5cc", "#f5a638", "#6e2e10"], grad_dir="diag")

    def lattice_tower(
        self,
        x: float = 28.0,
        y_top: float = 18.0,
        y_bottom: float = 72.0,
        width: float = 7.5,
        color: str = "#384259",
        highlight: str = "#8a9ab8",
        bays: int = 7,
        arm_to_x: float | None = None,
    ) -> None:
        """Draws a detailed launch gantry / steel truss tower with X-bracing and umbilical service arms."""
        x0, x1 = float(x), float(x) + float(width)
        yt, yb = float(y_top), float(y_bottom)
        n = max(3, min(int(bays), 14))
        bh = (yb - yt) / float(n)

        # Twin 3D-shaded heavy steel structural I-beam columns (cool shadow left, warm rocket-glow right!)
        self.rect(x0 - 0.55, yt, 1.1, yb - yt, fill_gradient=["#1b2130", color, highlight], grad_dir="horizontal")
        self.rect(x1 - 0.55, yt, 1.1, yb - yt, fill_gradient=[color, highlight, "#ffb878"], grad_dir="horizontal")
        # Back-plane depth columns slightly inset for authentic 3D steel gantry truss thickness!
        self.line(x0 + width * 0.22, yt, x0 + width * 0.22, yb, color="#232a3b", brush=1.6, opacity=0.65)
        self.line(x1 - width * 0.22, yt, x1 - width * 0.22, yb, color="#39445c", brush=1.6, opacity=0.65)
        for i in range(n + 1):
            yy = yt + i * bh
            self.rect(x0, yy - 0.35, width, 0.7, fill_gradient=["#2a3245", highlight], grad_dir="horizontal")
            if i < n:
                yy2 = yt + (i + 1) * bh
                self.line(x0, yy, x1, yy2, color=color, brush=1.8, opacity=0.92)
                self.line(x1, yy, x0, yy2, color=highlight, brush=1.5, opacity=0.78)
        # Volumetric gantry spotlight beaming diagonally onto the gleaming rocket fuselage!
        if arm_to_x is not None:
            self.light_beam(x1 + 0.5, yt + (yb - yt) * 0.20, float(arm_to_x) + 8.0, yt + (yb - yt) * 0.52,
                            width_start=1.6, width_end=14.0, color="#d8ecff", opacity=0.22)

        # Top crane jib & red aviation warning beacon
        self.line(x0 - 1.5, yt, x1 + 3.0, yt, color=highlight, brush=2.4)
        self.glow(x0 + width * 0.5, yt - 1.2, r=3.2, color="#ff3b3b", core_color="#fff0f0", opacity=0.55)
        self.circle(x0 + width * 0.5, yt - 1.2, r=0.8, fill="#ff4d4d")

        # Optional umbilical service arms extending toward a rocket
        if arm_to_x is not None:
            tx = float(arm_to_x)
            for frac in (0.28, 0.54):
                ay = yt + (yb - yt) * frac
                self.line(x1, ay, tx, ay, color=highlight, brush=2.4)
                self.line(x1, ay + 2.4, tx - 1.5, ay, color=color, brush=1.5)

    def torii_gate(
        self,
        cx: float = 50.0,
        y_top: float = 24.0,
        y_bottom: float = 72.0,
        width: float = 40.0,
        vermilion_colors: list[str] | tuple[str, ...] | None = None,
        cap_color: str = "#171b24",
        lantern_glow: bool = True,
    ) -> None:
        """Draws an iconic curved Japanese Torii gate with 3D cylindrical pillars, plaque, curved kasagi & lanterns."""
        cx_f, yt, yb = float(cx), float(y_top), float(y_bottom)
        w = float(width)
        h = max(16.0, yb - yt)
        v_cols = self._norm_grad(vermilion_colors) or ["#ff6045", "#d4291c", "#6e100a"]

        # Pillar positions (slightly canted inward toward top for authentic architecture)
        px_bot = w * 0.27
        px_top = w * 0.24
        pw = max(2.2, w * 0.085)

        # 1. Lower nuki crossbeam (passes through both pillars)
        nuki_y = yt + h * 0.24
        nuki_h = max(2.4, h * 0.068)
        self.rect(cx_f - w * 0.42, nuki_y, w * 0.84, nuki_h, fill_gradient=[v_cols[0], v_cols[1], v_cols[-1]], grad_dir="vertical")

        # 2. Two slightly inward-tilted TRUE 3D cylindrical lacquered vermilion pillars!
        for sign in (-1.0, 1.0):
            xb = cx_f + sign * px_bot
            xt = cx_f + sign * px_top
            self.strokes.append({
                "type": "cylinder_3d",
                "cx": (xt + xb) * 0.5, "y_top": yt + h * 0.06, "y_bot": yb,
                "w_top": pw * 0.96, "w_bot": pw * 1.14,
                "stripes": 1, "colors": [v_cols[1]], "lit_side": "right",
                "material": "lacquer", "warm_top_glow": 0.22, "warm_bot_glow": 0.0, "seed": 41 if sign < 0 else 43,
            })
            # Architectural cast shadow directly below kasagi & nuki crossbeams for authentic 3D depth!
            self.rect(xt - pw * 0.52, yt + h * 0.135, pw * 1.04, h * 0.036, fill="#1a0608", opacity=0.68)
            self.rect(xb - pw * 0.58, nuki_y + nuki_h, pw * 1.16, h * 0.036, fill="#1a0608", opacity=0.62)
            # Dark wooden pillar-top rings (daiwa) & nuki wedges
            self.rect(xt - pw * 0.62, yt + h * 0.09, pw * 1.24, h * 0.045, fill=cap_color)
            self.rect(xb - pw * 0.72, nuki_y - 0.4, pw * 1.44, nuki_h + 0.8, fill=cap_color, opacity=0.85)
            # Dark granite stone base plinths (kamebara) rising out of the water
            self.polygon(
                [[xb - pw * 0.72, yb - h * 0.14], [xb + pw * 0.72, yb - h * 0.14],
                 [xb + pw * 0.92, yb + 1.2], [xb - pw * 0.92, yb + 1.2]],
                fill_gradient=["#3a404f", "#222633", "#11141c"], grad_dir="horizontal",
            )

        # 3. Central black-and-gold nameplate tablet (gakuzuka) between kasagi and nuki
        tw = max(3.0, w * 0.11)
        self.rect(cx_f - tw * 0.5, yt + h * 0.07, tw, h * 0.18, fill="#141720", outline="#e8be5a", brush=1.6)
        # Subtle gold calligraphy marks inside tablet
        for ky in (0.11, 0.15, 0.19):
            self.line(cx_f - tw * 0.24, yt + h * ky, cx_f + tw * 0.24, yt + h * ky, color="#f5cf6e", brush=1.3)

        # 4. Gracefully upward-curving upper vermilion shimaki & overhanging dark kasagi roof cap
        shimaki_pts = [
            [cx_f - w * 0.52, yt + h * 0.02],
            [cx_f - w * 0.28, yt + h * 0.07],
            [cx_f, yt + h * 0.08],
            [cx_f + w * 0.28, yt + h * 0.07],
            [cx_f + w * 0.52, yt + h * 0.02],
            [cx_f + w * 0.48, yt + h * 0.10],
            [cx_f, yt + h * 0.135],
            [cx_f - w * 0.48, yt + h * 0.10],
        ]
        self.polygon(shimaki_pts, fill_gradient=[v_cols[0], v_cols[1], v_cols[-1]], grad_dir="vertical")

        kasagi_pts = [
            [cx_f - w * 0.56, yt - h * 0.03],
            [cx_f - w * 0.30, yt + h * 0.03],
            [cx_f, yt + h * 0.045],
            [cx_f + w * 0.30, yt + h * 0.03],
            [cx_f + w * 0.56, yt - h * 0.03],
            [cx_f + w * 0.53, yt + h * 0.035],
            [cx_f, yt + h * 0.085],
            [cx_f - w * 0.53, yt + h * 0.035],
        ]
        self.polygon(kasagi_pts, fill_gradient=["#2d3345", cap_color, "#0c0e14"], grad_dir="vertical")
        # Sunset rim highlight along the upturned roof top
        self.ribbon(
            [[cx_f - w * 0.54, yt - h * 0.02], [cx_f - w * 0.28, yt + h * 0.032], [cx_f, yt + h * 0.045],
             [cx_f + w * 0.28, yt + h * 0.032], [cx_f + w * 0.54, yt - h * 0.02]],
            color="#ffd1a3", brush=1.6, opacity=0.58, softness=0.10,
        )

        # 5. Warm glowing hanging lanterns suspended below the nuki beam
        if lantern_glow:
            for sign in (-1.0, 1.0):
                lx = cx_f + sign * (w * 0.36)
                ly = nuki_y + nuki_h + 3.6
                self.line(lx, nuki_y + nuki_h, lx, ly - 1.8, color="#1a1d26", brush=1.1)
                self.glow(lx, ly, r=7.5, color="#ffb84d", core_color="#fff7db", opacity=0.58)
                self.rounded_rect(lx - 1.1, ly - 1.8, 2.2, 3.6, radius=0.8,
                                  fill_gradient=["#fff7d6", "#ffbe55", "#e66f24"], outline="#4a2210", brush=1.0)

    def desert_highway(
        self,
        y_horizon: float = 62.0,
        y_bottom: float = 100.0,
        lane_y: float = 84.0,
        asphalt_colors: list[str] | tuple[str, ...] | None = None,
        shoulder_color: str = "#47313d",
        dash_color: str = "#ffd15c",
    ) -> None:
        """Draws a realistic textured twilight desert highway with warm sandy shoulder, asphalt sheen, and dashed lane markings."""
        yh, yb = float(y_horizon), float(y_bottom)
        a_cols = self._norm_grad(asphalt_colors) or ["#323442", "#1e202b", "#10121a"]
        # Warm twilight desert verge above the highway shoulder
        self.rect(0, yh, 100, 4.5, fill_gradient=[shoulder_color, "#291c26"], grad_dir="vertical")
        # Full textured dark asphalt surface
        self.rect(0, yh + 4.0, 100, max(4.0, yb - yh - 4.0), fill_gradient=a_cols, grad_dir="vertical")
        # Warm golden sunset sheen reflecting subtly across the upper asphalt crown
        self.mist_band(yh + 3.5, yh + 14.0, color="#c87d68", opacity=0.14)
        # Crisp white shoulder edge lines (upper & lower road borders)
        self.line(0, yh + 5.2, 100, yh + 5.2, color="#d8dde8", brush=1.4, opacity=0.72)
        self.line(0, yb - 4.5, 100, yb - 4.5, color="#9ba4b5", brush=1.6, opacity=0.48)
        # Perspective dashed golden center lane markings
        ly = float(lane_y)
        for dx in range(2, 100, 11):
            self.rounded_rect(dx, ly, 6.2, 1.8, radius=0.4, fill_gradient=["#fff0a6", dash_color, "#cc8f24"], opacity=0.92)
        # Subtle silhouetted desert brush / saguaro accents + receding twilight utility poles along the far shoulder
        for px, ph in ((14, 11.5), (42, 9.0), (74, 9.5), (96, 12.0)):
            self.line(px, yh + 3.2, px, yh + 3.2 - ph, color="#1f1422", brush=1.5, opacity=0.75)
            self.line(px - 1.8, yh + 3.2 - ph * 0.86, px + 1.8, yh + 3.2 - ph * 0.86, color="#1f1422", brush=1.2, opacity=0.75)
        self.ribbon([[0, yh - 6.5], [14, yh - 6.6], [42, yh - 4.4], [74, yh - 4.9], [96, yh - 7.1], [100, yh - 7.0]],
                    color="#211626", brush=0.8, opacity=0.45, softness=0.04)
        for sx, sh in ((6, 8.0), (11, 4.8), (89, 8.6), (94, 5.2)):
            self.line(sx, yh + 3.5, sx, yh + 3.5 - sh, color="#231624", brush=2.8)
            if sh > 6.5:
                self.line(sx, yh + 1.2 - sh * 0.4, sx - 1.5, yh + 1.2 - sh * 0.4, color="#231624", brush=2.0)
                self.line(sx - 1.5, yh + 1.2 - sh * 0.4, sx - 1.5, yh + 1.2 - sh * 0.72, color="#231624", brush=2.0)
                self.line(sx, yh + 0.5 - sh * 0.3, sx + 1.4, yh + 0.5 - sh * 0.3, color="#231624", brush=2.0)
                self.line(sx + 1.4, yh + 0.5 - sh * 0.3, sx + 1.4, yh + 0.5 - sh * 0.62, color="#231624", brush=2.0)
        # Subtle asphalt tire-wear track sheen & foreground dark desert verge rocks framing bottom corners
        self.mist_band(yh + 12.0, yh + 22.0, color="#525870", opacity=0.12)
        self.polygon([[0, yb], [0, yb - 6.5], [7, yb - 3.5], [13, yb]], fill="#0a0b12", opacity=0.92)
        self.polygon([[100, yb], [100, yb - 6.0], [92, yb - 3.2], [86, yb]], fill="#0a0b12", opacity=0.92)

    def pine_forest_bank(
        self,
        x_start: float = 0.0,
        x_end: float = 28.0,
        y_base: float = 62.5,
        count: int = 12,
        h_min: float = 8.0,
        h_max: float = 20.0,
        seed: int = 17,
    ) -> None:
        """Draws a natural organic shoreline conifer forest on a rolling boulder bank (staggered depth & height, zero ruler-straight trunks!)."""
        rng = random.Random(int(seed))
        x0, x1, yb = float(x_start), float(x_end), float(y_base)
        n = max(4, min(int(count), 26))
        # Soft rolling dark pine-covered shore bank hiding tree trunk bottoms naturally
        bank_pts = [[x0, yb + 0.5]]
        for k in range(6):
            t = k / 5.0
            bx = x0 + (x1 - x0) * t
            by = yb - (2.2 * math.sin(t * math.pi)) - rng.uniform(0.3, 1.4)
            bank_pts.append([round(bx, 2), round(by, 2)])
        bank_pts.append([x1, yb + 0.5])
        self.polygon(bank_pts, fill_gradient=["#1b3028", "#0c1714"], grad_dir="vertical")

        # Back row (mistier, taller blue-green distant evergreens)
        for i in range(n):
            t = i / float(max(1, n - 1))
            tx = x0 + (x1 - x0) * t + rng.uniform(-1.2, 1.2)
            # Taper height gently toward the inner shore edge so trees frame the mountains gracefully!
            taper = 0.62 + 0.45 * (1.0 - t if x0 < 50 else t)
            th = rng.uniform(h_min, h_max) * taper
            self.pine_tree(round(tx, 2), round(yb - rng.uniform(0.5, 2.2), 2), h=round(th, 1),
                           fill_color="#122926", highlight_color="#2a4f46", opacity=0.88)
        # Front row (rich deep shadowed foreground pines + shoreline rocks)
        for i in range(max(3, n // 2)):
            t = (i + 0.3) / float(max(1, n // 2))
            tx = x0 + (x1 - x0) * t + rng.uniform(-1.5, 1.5)
            taper = 0.55 + 0.50 * (1.0 - t if x0 < 50 else t)
            th = rng.uniform(h_min * 0.85, h_max * 0.92) * taper
            self.pine_tree(round(tx, 2), round(yb + 0.4, 2), h=round(th, 1),
                           fill_color="#091a14", highlight_color="#1d4231", opacity=1.0)
        # Shoreline boulders hugging water's edge
        for r_i in range(4):
            rx = x0 + (x1 - x0) * (r_i / 3.5) + rng.uniform(0.5, 2.5)
            self.ellipse(round(rx, 2), round(yb + 0.3, 2), round(rng.uniform(1.8, 3.8), 2), round(rng.uniform(1.0, 2.1), 2),
                         fill_gradient=["#4d5466", "#1a1f2b"])

    def ocean_surf(
        self,
        x_start: float = 0.0,
        x_end: float = 48.0,
        y_base: float = 68.0,
        count: int = 16,
        seed: int = 23,
    ) -> None:
        """Draws organic painterly foaming whitewater surf swells, lacy splashes & mist spray crashing against rocky coastlines."""
        rng = random.Random(int(seed))
        x0, x1, yb = float(x_start), float(x_end), float(y_base)
        # Soft billowing sea-spray mist plume rising at the impact zone
        self.smoke_plume(
            (x0 + x1) * 0.45, yb - 1.5, w=(x1 - x0) * 0.92, h=8.5,
            colors=["#eef6ff", "#9bbbd9", "#1e3557"], opacity=0.52, seed=seed + 5,
        )
        # Layered organic curling foam crests & spray droplets
        for i in range(max(10, count)):
            t = i / float(max(1, count - 1))
            wx = x0 + (x1 - x0) * t + rng.uniform(-1.5, 1.5)
            wy = yb + rng.uniform(-2.8, 3.2)
            rw = rng.uniform(1.8, 5.2)
            rh = rng.uniform(0.7, 1.9)
            self.ellipse(round(wx, 2), round(wy, 2), round(rw, 2), round(rh, 2),
                         angle=round(rng.uniform(-14.0, 14.0), 1),
                         fill_gradient=["#ffffff", "#a3c6e8"], opacity=round(rng.uniform(0.32, 0.68), 2), softness=0.22)
        # Sparkling flying white spray droplets near the rocky headland
        for d_i in range(18):
            dx = x0 + (x1 - x0) * rng.uniform(0.15, 0.92)
            dy = yb - rng.uniform(0.2, 5.8)
            self.circle(round(dx, 2), round(dy, 2), r=round(rng.uniform(0.22, 0.55), 2),
                        fill="#f5faff", opacity=round(rng.uniform(0.45, 0.85), 2), softness=0.06)

    def cottage(
        self,
        x: float = 6.0,
        y: float = 44.0,
        w: float = 10.5,
        h: float = 8.0,
        wall_color: str = "#262e42",
        roof_color: str = "#3d262c",
    ) -> None:
        """Draws a cozy coastal keeper cottage with pitched roof, smoking stone chimney, paned glowing window & porch lantern."""
        xf, yf, wf, hf = float(x), float(y), float(w), float(h)
        # Warm stone chimney + subtle chimney smoke
        self.rect(xf + wf * 0.72, yf - hf * 0.68, wf * 0.16, hf * 0.52, fill_gradient=["#4d5466", "#1f2430"], grad_dir="horizontal")
        self.cloud(xf + wf * 0.90, yf - hf * 0.95, w=5.0, h=2.5, top_color="#7c8ea8", bottom_color="#2a354d", opacity=0.35)
        # Cottage walls with warm side light spill from lighthouse
        self.rect(xf, yf, wf, hf, fill_gradient=["#141824", wall_color, "#43506e"], grad_dir="horizontal", outline="#0c0f18", brush=1.0)
        # Overhanging pitched roof with sunlit ridge
        self.polygon(
            [[xf - wf * 0.12, yf + 0.4], [xf + wf * 0.5, yf - hf * 0.58], [xf + wf * 1.12, yf + 0.4]],
            fill_gradient=["#1b141c", roof_color, "#66404a"], grad_dir="horizontal", outline="#0e0b12", brush=1.1,
        )
        # Glowing warm 4-pane window casting golden light on the stone sill
        wx, wy, ww, wh = xf + wf * 0.18, yf + hf * 0.28, wf * 0.30, hf * 0.36
        self.glow(wx + ww * 0.5, wy + wh * 0.5, r=hf * 0.95, color="#ffb84d", core_color="#fff7d6", opacity=0.62)
        self.rect(wx, wy, ww, wh, fill_gradient=["#fff9de", "#ffc966", "#e68a2e"], outline="#1a120c", brush=1.0)
        self.line(wx + ww * 0.5, wy, wx + ww * 0.5, wy + wh, color="#241810", brush=0.9)
        self.line(wx, wy + wh * 0.5, wx + ww, wy + wh * 0.5, color="#241810", brush=0.9)
        # Wooden door & tiny glowing porch lantern
        dx, dy, dw, dh = xf + wf * 0.62, yf + hf * 0.36, wf * 0.22, hf * 0.64
        self.rounded_rect(dx, dy, dw, dh, radius=0.4, fill_gradient=["#4d3122", "#241610"], outline="#120b08", brush=0.9)
        self.glow(dx - 0.8, dy + 0.8, r=2.6, color="#ffcf70", core_color="#ffffff", opacity=0.52)
        self.circle(dx - 0.8, dy + 0.8, r=0.45, fill="#fff6cc")

    def launchpad_deck(
        self,
        y_top: float = 70.0,
        cx_blast: float = 55.0,
        deck_colors: list[str] | tuple[str, ...] | None = None,
    ) -> None:
        """Draws a solid industrial dark steel-and-concrete rocket launchpad deck with glowing blast trench & stanchions."""
        yt = float(y_top)
        cx = float(cx_blast)
        d_cols = self._norm_grad(deck_colors) or ["#394054", "#202533", "#10131c"]
        # Main concrete & steel launchpad ground deck
        self.rect(0, yt, 100, max(6.0, 100.0 - yt), fill_gradient=d_cols, grad_dir="vertical")
        # Perspective steel deck panel apron (soft weathered concrete, zero wireframe border!)
        self.polygon(
            [[cx - 26, yt + 1.0], [cx + 26, yt + 1.0], [cx + 38, yt + 14.0], [cx - 38, yt + 14.0]],
            fill_gradient=["#3a4154", "#222736", "#12151f"], grad_dir="vertical",
        )
        # Glowing incandescent flame deflector trench directly beneath rocket
        self.glow(cx, yt + 5.5, r=20.0, color="#ff8826", core_color="#fff4c4", opacity=0.65)
        self.polygon(
            [[cx - 12, yt + 1.5], [cx + 12, yt + 1.5], [cx + 16, yt + 9.5], [cx - 16, yt + 9.5]],
            fill_gradient=["#fff3bf", "#ff9d2e", "#8f2c12"], grad_dir="vertical", softness=0.14,
        )
        # Hold-down steel clamp stanchions & perimeter floodlight masts
        for sign in (-1.0, 1.0):
            sx = cx + sign * 11.5
            self.polygon([[sx - 1.5, yt + 3.0], [sx + 1.5, yt + 3.0], [sx + 0.8, yt - 5.5], [sx - 0.8, yt - 5.5]],
                         fill_gradient=["#7a86a1", "#2c3242"], grad_dir="horizontal")
        for fx in (12.0, 86.0):
            self.line(fx, yt + 2.0, fx, yt - 11.0, color="#4d5770", brush=2.2)
            self.glow(fx, yt - 11.5, r=5.0, color="#d6ecff", core_color="#ffffff", opacity=0.45)
            self.circle(fx, yt - 11.5, r=0.9, fill="#ffffff")
            # Dramatic converging volumetric launchpad searchlight beams pointing UP at the rising rocket!
            self.light_beam(fx, yt - 11.5, cx, yt - 44.0, width_start=1.6, width_end=15.0, color="#cce6ff", opacity=0.20)
        # Dark silhouetted foreground launchpad blast bunkers framing bottom corners for 3-plane depth!
        self.polygon([[0, 100], [0, 84], [10, 88], [18, 100]], fill="#080a12", opacity=0.94)
        self.polygon([[100, 100], [100, 83], [89, 87], [81, 100]], fill="#080a12", opacity=0.94)

    def sunbeams(
        self,
        cx: float = 63.0,
        cy: float = 26.0,
        count: int = 5,
        color: str = "#ffd98a",
        opacity: float = 0.16,
    ) -> None:
        """Draws soft crepuscular golden atmospheric sunbeams fanning subtly from the low sun."""
        for i in range(max(3, min(int(count), 8))):
            ang = math.radians(-155.0 + i * (130.0 / max(1, count - 1)))
            x1 = cx + math.cos(ang) * 55.0
            y1 = cy - math.sin(ang) * 45.0
            self.light_beam(cx, cy, x1, y1, width_start=2.5, width_end=16.0, color=color, opacity=opacity)

    def floating_lanterns(
        self,
        positions: list[tuple[float, float]] | None = None,
    ) -> None:
        """Draws warm glowing Japanese paper river lanterns (toro-nagashi) floating on a twilight lake with water glows."""
        pts = positions or [(24, 78), (35, 86), (66, 84), (78, 76), (56, 92)]
        for lx, ly in pts:
            scale = 0.65 + 0.55 * max(0.0, (float(ly) - 62.0) / 38.0)
            self.glow(lx, ly + 2.5 * scale, r=6.5 * scale, color="#ffad42", core_color="#fff4c4", opacity=0.35)
            self.glow(lx, ly, r=5.0 * scale, color="#ffb84d", core_color="#fff7db", opacity=0.58)
            self.rect(lx - 1.3 * scale, ly + 0.6 * scale, 2.6 * scale, 0.7 * scale, fill="#241510")
            self.rounded_rect(lx - 0.95 * scale, ly - 1.4 * scale, 1.9 * scale, 2.0 * scale, radius=0.3,
                              fill_gradient=["#fff9de", "#ffbe55", "#e87024"], outline="#4a2110", brush=0.8)

    def sparks(
        self,
        cx: float = 55.0,
        cy: float = 78.0,
        w: float = 54.0,
        h: float = 28.0,
        count: int = 36,
        seed: int = 99,
        color: str | None = None,
        **kw: Any,
    ) -> None:
        """Draws flying incandescent orange-gold sparks, embers, or drifting fireflies."""
        rng = random.Random(int(seed))
        pal = [color] if color else ["#fff7cc", "#ffd25a", "#ff8c2b", "#ff5e1a"]
        sz = float(kw.get("size", 1.5))
        for _ in range(max(6, min(int(count), 60))):
            sx = cx + rng.uniform(-w * 0.5, w * 0.5)
            sy = cy + rng.uniform(-h * 0.65, h * 0.35)
            dx = (sx - cx) * rng.uniform(0.04, 0.11)
            dy = -rng.uniform(0.8, 2.6)
            col = rng.choice(pal)
            self.line(round(sx, 2), round(sy, 2), round(sx + dx, 2), round(sy + dy, 2),
                      color=col, brush=round(max(0.8, sz * rng.uniform(0.7, 1.3)), 1), opacity=round(rng.uniform(0.65, 0.98), 2), softness=0.06)

    def distant_ship(self, cx: float = 72.0, y: float = 64.0, scale: float = 1.0) -> None:
        """Draws a subtle moonlit silhouetted distant schooner/sailing ship with warm cabin lantern on the ocean horizon."""
        s = float(scale)
        self.polygon(
            [[cx - 3.6 * s, y - 0.8 * s], [cx + 3.8 * s, y - 0.8 * s], [cx + 2.8 * s, y + 0.6 * s], [cx - 2.8 * s, y + 0.6 * s]],
            fill="#0a1020",
        )
        self.line(cx - 0.8 * s, y - 0.8 * s, cx - 0.8 * s, y - 6.8 * s, color="#1a243d", brush=1.2)
        self.line(cx + 1.0 * s, y - 0.8 * s, cx + 1.0 * s, y - 5.4 * s, color="#1a243d", brush=1.1)
        self.polygon([[cx - 0.7 * s, y - 6.4 * s], [cx + 0.7 * s, y - 2.0 * s], [cx - 2.4 * s, y - 1.6 * s]],
                     fill_gradient=["#324263", "#121a2e"], opacity=0.88)
        self.polygon([[cx + 1.1 * s, y - 5.0 * s], [cx + 2.9 * s, y - 1.6 * s], [cx + 0.8 * s, y - 1.6 * s]],
                     fill_gradient=["#3a4d73", "#151e36"], opacity=0.85)
        self.glow(cx + 0.2 * s, y - 0.5 * s, r=2.0 * s, color="#ffca66", core_color="#ffffff", opacity=0.52)

    def birds(self, cx: float = 42.0, cy: float = 19.0, count: int = 5, seed: int = 13) -> None:
        """Draws a delicate distant flock of silhouetted birds gliding across a sunset sky."""
        rng = random.Random(int(seed))
        for i in range(max(2, min(int(count), 9))):
            bx = cx + (i - count * 0.5) * 3.2 + rng.uniform(-1.0, 1.0)
            by = cy + abs(i - count * 0.5) * 1.1 + rng.uniform(-0.8, 0.8)
            sp = rng.uniform(0.8, 1.4)
            self.ribbon(
                [[bx - sp, by + sp * 0.2], [bx - sp * 0.4, by - sp * 0.4], [bx, by + sp * 0.1],
                 [bx + sp * 0.4, by - sp * 0.4], [bx + sp, by + sp * 0.2]],
                color="#261733", brush=1.3, opacity=0.72, softness=0.04,
            )

    def foreground_cove(self, style: str = "alpine") -> None:
        """
        Adds authentic 3-plane foreground framing in the bottom corners (mossy boulders, swaying
        lakeside reeds, or jagged dark coastal sea-stack) so landscapes have museum-grade depth!
        """
        st = str(style).lower()
        if st == "coastal":
            # Dramatic dark silhouetted foreground sea-stack rock & crashing silver surf in bottom-right!
            self.rocky_cliff([(78, 100), (83, 84), (91, 79), (100, 74), (100, 100)], light_from="left", seed=73)
            self.ocean_surf(74, 100, y_base=93.5, count=10, seed=79)
            return
        # Craggy mossy dark foreground shoreline boulders framing bottom-left & bottom-right corners!
        self.rocky_cliff([(0, 100), (0, 86), (8, 89), (16, 94), (24, 100)],
                         sunlit_colors=["#464e5e", "#222936"], shadow_colors=["#121720", "#07090f"], light_from="right", seed=81)
        self.rocky_cliff([(76, 100), (84, 94), (92, 89), (100, 86), (100, 100)],
                         sunlit_colors=["#464e5e", "#222936"], shadow_colors=["#121720", "#07090f"], light_from="left", seed=83)
        # Delicate swaying dark lakeside reeds / tall grasses rising from both foreground shores!
        rng_r = random.Random(31)
        for rx_base in (3, 5.5, 8, 11, 14, 86, 89, 92, 95, 97.5):
            rh = rng_r.uniform(9.0, 17.5)
            bend = rng_r.uniform(-2.4, 2.4)
            self.ribbon(
                [[rx_base, 100], [rx_base + bend * 0.4, 100 - rh * 0.55], [rx_base + bend, 100 - rh]],
                color="#0b1314", brush=1.6, opacity=0.88, softness=0.03,
            )

    def wooden_pier(self, x_start: float = 0.0, x_end: float = 24.0, y: float = 83.0) -> None:
        """Draws a rustic weathered alpine wooden pier & moored silhouetted rowboat catching golden sunset light."""
        x0, x1, yf = float(x_start), float(x_end), float(y)
        # Pier support pilings & dark water reflections
        for px in (x0 + 4, x0 + 10, x0 + 16, x1 - 1.5):
            self.rect(px - 0.55, yf, 1.1, 12.0, fill_gradient=["#3a281d", "#140e0b"], grad_dir="horizontal")
            self.rect(px - 0.50, yf + 12.0, 1.0, 6.0, fill="#0b0c12", opacity=0.45, softness=0.14)
        # Perspective weathered wooden plank deck with blazing golden-hour top sunlight rim!
        self.polygon([[x0, yf + 3.2], [x1, yf + 0.8], [x1, yf - 0.8], [x0, yf - 1.6]],
                     fill_gradient=["#9e6e48", "#4f3220", "#1c130e"], grad_dir="vertical")
        self.ribbon([[x0, yf - 1.3], [x1, yf - 0.6]], color="#ffe4a8", brush=2.2, opacity=0.78, softness=0.10)
        # Warm glowing pier-end lantern hanging from bollard post (casts shimmering light onto water!)
        lp_x, lp_y = x1 - 1.5, yf - 5.2
        self.rect(lp_x - 0.45, lp_y, 0.9, 6.2, fill_gradient=["#5a3c28", "#1d130e"], grad_dir="horizontal")
        self.glow(lp_x + 0.6, lp_y + 1.2, r=7.5, color="#ffb84d", core_color="#fff9de", opacity=0.68)
        self.glow(lp_x + 0.6, yf + 11.0, r=6.0, color="#ffad42", core_color="#fff0b8", opacity=0.32)
        self.rounded_rect(lp_x, lp_y + 0.2, 1.3, 2.0, radius=0.4, fill_gradient=["#fffbe0", "#ffbf52", "#d96b20"])
        # Small moored wooden rowboat drifting gently off the end of the pier catching golden rim light!
        bx, by = x1 + 6.5, yf + 2.8
        self.polygon([[bx - 5.2, by - 0.8], [bx + 5.6, by - 0.8], [bx + 3.8, by + 1.6], [bx - 3.6, by + 1.6]],
                     fill_gradient=["#784d32", "#2e1c13", "#140d0a"])
        self.ribbon([[bx - 5.0, by - 0.8], [bx + 5.4, by - 0.8]], color="#ffe2a8", brush=1.6, opacity=0.85, softness=0.06)
        self.ellipse(bx, by + 2.2, 4.6, 0.9, fill="#080c16", opacity=0.55, softness=0.22)

    def stone_lantern(self, x: float = 12.0, y: float = 83.0, scale: float = 1.0) -> None:
        """Draws an authentic Japanese mossy stone shrine lantern (ishidoro) on the foreground shore with warm firebox glow."""
        xf, yf, s = float(x), float(y), float(scale)
        # Stone base pedestal & column
        self.polygon([[xf - 3.4 * s, yf + 8.0 * s], [xf + 3.4 * s, yf + 8.0 * s],
                      [xf + 2.4 * s, yf + 4.5 * s], [xf - 2.4 * s, yf + 4.5 * s]],
                     fill_gradient=["#4a4f5e", "#1d212b"], grad_dir="horizontal")
        self.rect(xf - 1.2 * s, yf - 1.5 * s, 2.4 * s, 6.2 * s, fill_gradient=["#555b6b", "#202430"], grad_dir="horizontal")
        # Firebox chamber with blazing warm golden paper-screen light spilling onto the stone!
        self.glow(xf, yf - 3.8 * s, r=9.5 * s, color="#ffb84d", core_color="#fff7d6", opacity=0.65)
        self.rect(xf - 2.1 * s, yf - 6.0 * s, 4.2 * s, 4.5 * s, fill="#1d202b")
        self.rect(xf - 1.3 * s, yf - 5.3 * s, 2.6 * s, 3.1 * s, fill_gradient=["#fffbe0", "#ffbe55", "#e67322"])
        # Curved overhanging pagoda stone roof cap (kasa) + jewel finial (hoju)
        self.polygon([[xf - 4.4 * s, yf - 5.8 * s], [xf, yf - 9.2 * s], [xf + 4.4 * s, yf - 5.8 * s],
                      [xf + 3.6 * s, yf - 5.2 * s], [xf - 3.6 * s, yf - 5.2 * s]],
                     fill_gradient=["#62697a", "#262a38", "#131620"], grad_dir="horizontal")
        self.circle(xf, yf - 9.6 * s, r=0.8 * s, fill="#5d6475")

    @staticmethod
    def mirror_y(
        points: list[list[float]] | list[tuple[float, float]],
        horizon_y: float,
        scale_y: float = 0.75,
    ) -> list[list[float]]:
        """Mirrors a polygon cleanly across horizon_y for crisp lake/water reflections."""
        return [[float(pt[0]), round(horizon_y + (horizon_y - float(pt[1])) * scale_y, 2)] for pt in points]


def execute_painter_script(code: str) -> list[dict[str, Any]]:
    """
    Executes a local LLM's PenelopePainter Python script in a strict sandbox
    (no imports, no filesystem, no builtins beyond math/range/len/min/max/round/abs/enumerate/zip).
    Returns the compiled `strokes` list ready for offscreen rendering OR live MS Paint playback.
    """
    painter = PenelopePainter()
    safe_builtins = {
        "range": range,
        "len": len,
        "min": min,
        "max": max,
        "abs": abs,
        "round": round,
        "int": int,
        "float": float,
        "enumerate": enumerate,
        "zip": zip,
        "list": list,
        "tuple": tuple,
        "sum": sum,
        "True": True,
        "False": False,
        "None": None,
    }
    class _CallableRandom(random.Random):
        def __call__(self) -> float:
            return self.random()

    env: dict[str, Any] = {
        "__builtins__": safe_builtins,
        "p": painter,
        "math": math,
        "sin": math.sin,
        "cos": math.cos,
        "pi": math.pi,
        "radians": math.radians,
        "sqrt": math.sqrt,
        "random": _CallableRandom(42),
    }
    exec(compile(code, "<penelope_painter>", "exec"), env, env)
    if not painter.strokes:
        raise ValueError("Painter script executed but drew 0 strokes.")
    return painter.strokes
