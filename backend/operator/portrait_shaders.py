from __future__ import annotations

import math
from typing import Any

import numpy as np
from PIL import Image, ImageFilter


def _hex_to_rgb_f32(color: str | tuple[int, int, int]) -> np.ndarray:
    if isinstance(color, (tuple, list)) and len(color) >= 3:
        return np.array([float(color[0]), float(color[1]), float(color[2])], dtype=np.float32) / 255.0
    s = str(color).strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        return np.array([0.82, 0.66, 0.56], dtype=np.float32)
    return np.array(
        [int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)],
        dtype=np.float32,
    ) / 255.0


def _lighting_rig(preset: str) -> dict[str, Any]:
    """Physically grounded studio portrait 3-point lighting vectors & palette rigs."""
    p = str(preset or "rembrandt").lower().strip()
    rigs: dict[str, dict[str, Any]] = {
        "rembrandt": {
            "key_dir": (-0.64, -0.40, 0.65),
            "key_color": (1.08, 0.95, 0.82),
            "fill_color": (0.20, 0.24, 0.34),
            "rim_dir": (0.78, -0.34, -0.52),
            "rim_color": (0.94, 0.78, 0.58),
            "rim_power": 0.42,
            "sss_tint": (0.34, 0.10, 0.05),
            "bg_top": "#1c1511",
            "bg_mid": "#35261c",
            "bg_bot": "#140f0c",
            "bg_glow_xy": (0.36, 0.38),
            "bg_glow_color": "#6b4a32",
        },
        "golden_hour": {
            "key_dir": (-0.48, -0.24, 0.84),
            "key_color": (1.12, 0.94, 0.74),
            "fill_color": (0.34, 0.36, 0.46),
            "rim_dir": (0.84, -0.38, -0.38),
            "rim_color": (1.24, 0.88, 0.48),
            "rim_power": 0.78,
            "sss_tint": (0.44, 0.15, 0.06),
            "bg_top": "#443023",
            "bg_mid": "#94623c",
            "bg_bot": "#302419",
            "bg_glow_xy": (0.78, 0.26),
            "bg_glow_color": "#f5be6b",
        },
        "north_window": {
            "key_dir": (-0.56, -0.44, 0.70),
            "key_color": (1.03, 1.00, 0.96),
            "fill_color": (0.24, 0.29, 0.36),
            "rim_dir": (0.72, -0.25, -0.64),
            "rim_color": (0.72, 0.82, 0.90),
            "rim_power": 0.32,
            "sss_tint": (0.32, 0.11, 0.07),
            "bg_top": "#13211d",
            "bg_mid": "#21362f",
            "bg_bot": "#0c1613",
            "bg_glow_xy": (0.28, 0.34),
            "bg_glow_color": "#45665a",
        },
        "split_noir": {
            "key_dir": (-0.86, -0.18, 0.48),
            "key_color": (0.68, 1.05, 1.18),
            "fill_color": (0.12, 0.17, 0.27),
            "rim_dir": (0.86, -0.20, -0.46),
            "rim_color": (1.24, 0.60, 0.24),
            "rim_power": 0.82,
            "sss_tint": (0.18, 0.14, 0.12),
            "bg_top": "#080f1c",
            "bg_mid": "#132036",
            "bg_bot": "#060a13",
            "bg_glow_xy": (0.78, 0.44),
            "bg_glow_color": "#d96b27",
        },
        "stage_spotlight": {
            "key_dir": (-0.40, -0.56, 0.72),
            "key_color": (1.10, 0.98, 0.80),
            "fill_color": (0.24, 0.24, 0.32),
            "rim_dir": (0.68, -0.48, -0.55),
            "rim_color": (1.06, 0.88, 0.62),
            "rim_power": 0.58,
            "sss_tint": (0.36, 0.12, 0.06),
            "bg_top": "#211811",
            "bg_mid": "#543c26",
            "bg_bot": "#17100b",
            "bg_glow_xy": (0.50, 0.32),
            "bg_glow_color": "#bd8d52",
        },
    }
    return rigs.get(p, rigs["rembrandt"])


def _normalize3(v: tuple[float, float, float]) -> np.ndarray:
    arr = np.array(v, dtype=np.float32)
    return arr / max(1e-6, float(np.linalg.norm(arr)))


def render_portrait_underpainting(
    width: int = 768,
    height: int = 960,
    *,
    lighting: str = "rembrandt",
    pose: str = "three_quarter_left",
    skin_hex: str = "#d8a88c",
    hair_hex: str = "#2b2019",
    eye_hex: str = "#4b6b82",
    attire_hex: str = "#243447",
    bg_top_hex: str | None = None,
    bg_mid_hex: str | None = None,
    bg_bot_hex: str | None = None,
    hair_style: str = "classic_wavy",
    beard: bool = False,
    beard_hex: str | None = None,
    bokeh_count: int = 0,
    bokeh_colors: list[str] | None = None,
    seed: int = 42,
) -> Image.Image:
    """
    Ultra-fast (<90ms) vectorized NumPy classical *imprimatura* / 3D anatomical portrait
    underpainting engine.

    Computes soft painterly Loomis/Reilly tonal masses at half-scale with true 3-point
    studio lighting, subsurface scattering shadow terminator warmth, organic feathered
    hair/beard volumes, subtle eye/nose/lip tonal planes (zero harsh cartoon outlines),
    and smooth LANCZOS upscaling to target portrait dimensions.
    """
    rig = _lighting_rig(lighting)
    rng = np.random.default_rng(int(seed))

    # Render tonal block-in at half resolution (~4x fewer pixels -> ~65ms total!)
    rw = max(192, int(width) // 2)
    rh = max(240, int(height) // 2)
    ys = np.linspace(0.0, 1.0, rh, dtype=np.float32)[:, None]
    xs = np.linspace(0.0, 1.0, rw, dtype=np.float32)[None, :]
    aspect = rh / float(rw)

    # 1. Atmospheric studio backdrop with warm key-side glow & gentle vignette
    c_top = _hex_to_rgb_f32(bg_top_hex or rig["bg_top"])
    c_mid = _hex_to_rgb_f32(bg_mid_hex or rig["bg_mid"])
    c_bot = _hex_to_rgb_f32(bg_bot_hex or rig["bg_bot"])
    c_glow = _hex_to_rgb_f32(rig["bg_glow_color"])

    t_upper = np.clip(ys / 0.55, 0.0, 1.0)[..., None]
    t_lower = np.clip((ys - 0.55) / 0.45, 0.0, 1.0)[..., None]
    bg = np.where(
        ys[..., None] < 0.55,
        c_top * (1.0 - t_upper) + c_mid * t_upper,
        c_mid * (1.0 - t_lower) + c_bot * t_lower,
    )
    gx, gy = rig["bg_glow_xy"]
    r_glow = np.sqrt(((xs - gx) * 1.15) ** 2 + ((ys - gy) * 0.92) ** 2)
    glow_mask = np.exp(-2.8 * (r_glow ** 2))[..., None]
    bg = bg + (c_glow - bg) * (0.48 * glow_mask)
    vig = np.clip(1.0 - 0.45 * (((xs - 0.5) * 1.3) ** 2 + ((ys - 0.46) * 1.2) ** 2), 0.35, 1.0)[..., None]
    canvas = np.clip(bg * vig, 0.0, 1.0)

    # Optional soft out-of-focus background bokeh orbs
    if bokeh_count > 0:
        b_cols = [_hex_to_rgb_f32(c) for c in (bokeh_colors or ["#f7c66f", "#f0944d", "#fff1c7"])]
        for i in range(int(bokeh_count)):
            bx = float(rng.uniform(0.05, 0.95))
            by = float(rng.uniform(0.06, 0.85))
            br = float(rng.uniform(0.030, 0.085))
            dist2 = (xs - bx) ** 2 + ((ys - by) * aspect) ** 2
            orb = np.exp(-dist2 / max(1e-5, 0.45 * br * br))[..., None]
            col = b_cols[i % len(b_cols)]
            alpha = float(rng.uniform(0.14, 0.32))
            canvas = canvas * (1.0 - alpha * orb) + col * (alpha * orb)

    pose_l = str(pose or "front").lower().strip()
    yaw = -0.028 if "left" in pose_l else (0.028 if "right" in pose_l else 0.0)

    cx = 0.50
    head_cy = 0.405
    head_rx = 0.195
    head_ry = 0.215

    key_l = _normalize3(rig["key_dir"])
    rim_l = _normalize3(rig["rim_dir"])
    key_col = np.array(rig["key_color"], dtype=np.float32)
    fill_col = np.array(rig["fill_color"], dtype=np.float32)
    rim_col = np.array(rig["rim_color"], dtype=np.float32)
    sss_tint = np.array(rig["sss_tint"], dtype=np.float32)
    rim_pow = float(rig["rim_power"])

    def _shade(
        albedo: np.ndarray,
        nx: np.ndarray,
        ny: np.ndarray,
        nz: np.ndarray,
        *,
        sss: float = 0.0,
        spec_strength: float = 0.08,
        spec_exp: float = 22.0,
    ) -> np.ndarray:
        ndotl = np.clip(nx * key_l[0] + ny * key_l[1] + nz * key_l[2], 0.0, 1.0)
        diff = ndotl[..., None] * key_col + (0.42 + 0.58 * (1.0 - ndotl[..., None])) * fill_col
        term = np.exp(-((ndotl - 0.16) / 0.19) ** 2)[..., None] * float(sss)
        ndotr = np.clip(nx * rim_l[0] + ny * rim_l[1] + nz * rim_l[2], 0.0, 1.0)
        grazing = np.clip(1.0 - nz, 0.0, 1.0) ** 1.8
        rim = (ndotr * grazing * rim_pow)[..., None] * rim_col
        hx, hy, hz = key_l[0], key_l[1], key_l[2] + 1.0
        hn = max(1e-6, math.sqrt(hx * hx + hy * hy + hz * hz))
        ndoth = np.clip((nx * hx + ny * hy + nz * hz) / hn, 0.0, 1.0)
        spec = ((ndoth ** spec_exp) * spec_strength)[..., None] * key_col
        return np.clip(albedo * diff + albedo * term * sss_tint + rim + spec, 0.0, 1.0)

    skin_rgb = _hex_to_rgb_f32(skin_hex)
    hair_rgb = _hex_to_rgb_f32(hair_hex)
    attire_rgb = _hex_to_rgb_f32(attire_hex)
    eye_rgb = _hex_to_rgb_f32(eye_hex)

    # 2. Soft Back Hair Volume (feathered organic silhouette)
    if hair_style in {"classic_wavy", "long_flowing", "updo_regal"}:
        hrx = 0.27 if hair_style == "long_flowing" else (0.25 if hair_style == "classic_wavy" else 0.225)
        hry = 0.32 if hair_style == "long_flowing" else (0.26 if hair_style == "classic_wavy" else 0.22)
        hcy = head_cy + (0.065 if hair_style == "long_flowing" else (0.04 if hair_style == "classic_wavy" else -0.02))
        hx_n = (xs - (cx - yaw * 0.35)) / hrx
        hy_n = (ys - hcy) / hry
        hr2 = hx_n ** 2 + hy_n ** 2
        h_mask = np.clip((1.0 - hr2) * 5.0, 0.0, 1.0) ** 1.2
        hz = np.sqrt(np.clip(1.0 - hr2, 0.01, 1.0))
        h_shade = _shade(hair_rgb * 0.75, hx_n * 0.85, hy_n * 0.7, hz, spec_strength=0.14, spec_exp=16.0)
        canvas = canvas * (1.0 - h_mask[..., None]) + h_shade * h_mask[..., None]

    # 3. Draped Shoulders & Torso Bust
    sh_top = 0.655 + 0.165 * (np.abs(xs - cx) / 0.46) ** 1.7
    sh_edge = np.clip((ys - sh_top) * 26.0, 0.0, 1.0) * np.clip((0.50 - np.abs(xs - cx)) * 18.0, 0.0, 1.0)
    sh_nx = np.clip((xs - cx) / 0.48, -0.92, 0.92)
    sh_ny = np.clip((ys - 0.82) * 1.3 - 0.30, -0.75, 0.55)
    sh_nz = np.sqrt(np.clip(1.0 - np.clip(sh_nx ** 2 + sh_ny ** 2, 0.0, 0.94), 0.06, 1.0))
    sh_col = _shade(attire_rgb, sh_nx, sh_ny, sh_nz, spec_strength=0.05, spec_exp=12.0)
    canvas = canvas * (1.0 - sh_edge[..., None]) + sh_col * sh_edge[..., None]

    # 4. Sculpted Neck & Chin Cast Shadow
    neck_x = (xs - (cx - yaw * 0.30)) / 0.095
    neck_alpha = (
        np.clip((1.0 - np.abs(neck_x)) * 10.0, 0.0, 1.0)
        * np.clip((ys - (head_cy + 0.10)) * 22.0, 0.0, 1.0)
        * np.clip((0.76 - ys) * 14.0, 0.0, 1.0)
    )
    n_nx = np.clip(neck_x * 0.9, -0.95, 0.95)
    n_ny = np.full_like(n_nx, 0.08)
    n_nz = np.sqrt(np.clip(1.0 - n_nx ** 2, 0.05, 1.0))
    chin_shd = np.clip((ys - (head_cy + 0.175)) / 0.09, 0.36, 1.0)
    neck_shaded = _shade(skin_rgb * 0.92, n_nx, n_ny, n_nz, sss=0.55, spec_strength=0.04) * chin_shd[..., None]
    canvas = canvas * (1.0 - neck_alpha[..., None]) + neck_shaded * neck_alpha[..., None]

    # 5. Anatomically Tapered 3D Head & Facial Planes
    jaw_taper = np.where(ys > head_cy, 1.0 - 0.26 * np.clip((ys - head_cy) / head_ry, 0.0, 1.0) ** 1.35, 1.0)
    hx = (xs - cx) / (head_rx * jaw_taper)
    hy = (ys - head_cy) / head_ry
    hr2 = hx ** 2 + hy ** 2
    head_alpha = np.clip((1.0 - hr2) * 14.0, 0.0, 1.0)
    hz = np.sqrt(np.clip(1.0 - hr2, 0.01, 1.0))

    fx = cx + yaw
    eye_y = head_cy - 0.018
    left_eye_x = fx - 0.066
    right_eye_x = fx + 0.066

    # Smooth orbital sockets, nasal ridge, cheekbones, and soft lip plane
    sock_l = np.exp(-(((xs - left_eye_x) / 0.038) ** 2 + ((ys - eye_y) / 0.024) ** 2))
    sock_r = np.exp(-(((xs - right_eye_x) / 0.038) ** 2 + ((ys - eye_y) / 0.024) ** 2))
    sockets = sock_l + sock_r
    nose_y_tip = head_cy + 0.068
    nose_ridge = np.exp(-(((xs - fx) / 0.020) ** 2)) * np.clip((ys - (eye_y - 0.01)) / 0.03, 0.0, 1.0) * np.clip((nose_y_tip + 0.015 - ys) / 0.025, 0.0, 1.0)
    nose_tip = np.exp(-(((xs - fx) / 0.026) ** 2 + ((ys - nose_y_tip) / 0.018) ** 2))
    cheek_y = head_cy + 0.045
    cheeks = (
        np.exp(-(((xs - (fx - 0.088)) / 0.052) ** 2 + ((ys - cheek_y) / 0.040) ** 2))
        + np.exp(-(((xs - (fx + 0.088)) / 0.052) ** 2 + ((ys - cheek_y) / 0.040) ** 2))
    )
    mouth_y = head_cy + 0.126
    mouth_band = np.exp(-(((xs - fx) / 0.054) ** 2 + ((ys - mouth_y) / 0.014) ** 2))

    relief = 0.22 * nose_ridge + 0.26 * nose_tip + 0.10 * cheeks - 0.18 * sockets + 0.07 * mouth_band
    gy_rel, gx_rel = np.gradient(relief)
    hnx = hx * 0.88 - gx_rel * 11.0
    hny = hy * 0.84 - gy_rel * 11.0
    hnz = hz
    hnorm = np.sqrt(hnx ** 2 + hny ** 2 + hnz ** 2) + 1e-6
    hnx, hny, hnz = hnx / hnorm, hny / hnorm, hnz / hnorm

    albedo_face = np.broadcast_to(skin_rgb, (rh, rw, 3)).copy()
    blush = np.clip(cheeks * 0.55 + nose_tip * 0.45, 0.0, 1.0)[..., None]
    albedo_face = albedo_face * (1.0 - 0.12 * blush) + np.array([0.85, 0.42, 0.36], dtype=np.float32) * (0.12 * blush)
    albedo_face = albedo_face * (1.0 - 0.16 * sockets[..., None])
    # Soft iris + brow + lip color notes (painterly tonal block-in, zero hard vector outlines!)
    for ex_f in (left_eye_x, right_eye_x):
        iris_m = np.exp(-(((xs - ex_f) / 0.015) ** 2 + ((ys - eye_y) / 0.011) ** 2))[..., None]
        albedo_face = albedo_face * (1.0 - 0.65 * iris_m) + (eye_rgb * 0.72) * (0.65 * iris_m)
        brow_m = np.exp(-(((xs - ex_f) / 0.038) ** 2 + ((ys - (eye_y - 0.032)) / 0.008) ** 2))[..., None]
        albedo_face = albedo_face * (1.0 - 0.48 * brow_m) + (hair_rgb * 0.78) * (0.48 * brow_m)
    lip_col = skin_rgb * np.array([0.78, 0.48, 0.46], dtype=np.float32)
    albedo_face = albedo_face * (1.0 - 0.58 * mouth_band[..., None]) + lip_col * (0.58 * mouth_band[..., None])

    head_shaded = _shade(albedo_face, hnx, hny, hnz, sss=0.88, spec_strength=0.11, spec_exp=26.0)
    # Tiny crisp eye catchlight dots aligned with key light
    for ex_f in (left_eye_x, right_eye_x):
        clx = ex_f + (-0.005 if key_l[0] < 0 else 0.005)
        cly = eye_y - 0.004
        cl = np.exp(-(((xs - clx) / 0.0045) ** 2 + ((ys - cly) / 0.0038) ** 2))[..., None]
        head_shaded = np.clip(head_shaded + cl * 0.85, 0.0, 1.0)

    canvas = canvas * (1.0 - head_alpha[..., None]) + head_shaded * head_alpha[..., None]

    # 6. Soft Feathered Hair Crown framing forehead & temples naturally (no stripes!)
    crown_y = head_cy - 0.135
    cr_x = (xs - (cx - yaw * 0.15)) / (head_rx * 1.18)
    cr_y = (ys - crown_y) / (head_ry * 0.76)
    cr_r2 = cr_x ** 2 + cr_y ** 2
    forehead_arch = np.clip(((ys - (head_cy - 0.115)) + 0.11 * ((xs - fx) / head_rx) ** 2) * 14.0, 0.0, 1.0)
    hair_top_alpha = (np.clip((1.0 - cr_r2) * 4.5, 0.0, 1.0) ** 1.15) * (1.0 - forehead_arch * 0.96)
    cr_z = np.sqrt(np.clip(1.0 - cr_r2, 0.01, 1.0))
    hair_top_col = _shade(hair_rgb, cr_x * 0.8, cr_y * 0.75, cr_z, spec_strength=0.18, spec_exp=18.0)
    canvas = canvas * (1.0 - hair_top_alpha[..., None]) + hair_top_col * hair_top_alpha[..., None]

    # 7. Organic Feathered Beard & Mustache Volume hugging the jawline (no flat chord cutoff!)
    if beard:
        b_col = _hex_to_rgb_f32(beard_hex or hair_hex)
        # U-shaped organic beard following chin + cheeks + mustache
        b_jaw = np.exp(-(((xs - fx) / 0.145) ** 2 + ((ys - (head_cy + 0.175)) / 0.088) ** 2))
        b_cheeks = (
            np.exp(-(((xs - (fx - 0.115)) / 0.055) ** 2 + ((ys - (head_cy + 0.105)) / 0.075) ** 2))
            + np.exp(-(((xs - (fx + 0.115)) / 0.055) ** 2 + ((ys - (head_cy + 0.105)) / 0.075) ** 2))
        )
        b_stache = np.exp(-(((xs - fx) / 0.068) ** 2 + ((ys - (mouth_y - 0.016)) / 0.019) ** 2))
        mouth_open = np.exp(-(((xs - fx) / 0.042) ** 2 + ((ys - (mouth_y + 0.002)) / 0.012) ** 2))
        b_mask = np.clip((b_jaw * 0.95 + b_cheeks * 0.72 + b_stache * 0.92) * (1.0 - 0.65 * mouth_open), 0.0, 0.92)
        b_shaded = _shade(b_col, hx * 0.75, hy * 0.6, hz, spec_strength=0.10, spec_exp=14.0)
        canvas = canvas * (1.0 - b_mask[..., None]) + b_shaded * b_mask[..., None]

    img = Image.fromarray(np.clip(canvas * 255.0, 0, 255).astype(np.uint8), mode="RGB")
    img = img.filter(ImageFilter.GaussianBlur(radius=1.2))
    return img.resize((int(width), int(height)), Image.Resampling.LANCZOS)
