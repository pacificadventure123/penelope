from __future__ import annotations

import math
from typing import Any

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter, map_coordinates


def _fbm_2d(
    h: int,
    w: int,
    *,
    octaves: int = 5,
    base_sigma: tuple[float, float] = (18.0, 22.0),
    persistence: float = 0.52,
    seed: int = 42,
) -> np.ndarray:
    """Fast multi-octave smooth fractional Brownian motion field in [0, 1]."""
    rng = np.random.default_rng(int(seed))
    acc = np.zeros((h, w), dtype=np.float32)
    amp = 1.0
    norm = 0.0
    sy, sx = float(base_sigma[0]), float(base_sigma[1])
    for _ in range(octaves):
        raw = rng.normal(0.0, 1.0, size=(h, w)).astype(np.float32)
        layer = gaussian_filter(raw, sigma=(max(0.6, sy), max(0.6, sx)))
        std = float(np.std(layer)) + 1e-6
        acc += (layer / std) * amp
        norm += amp
        amp *= persistence
        sy *= 0.52
        sx *= 0.52
    acc = acc / max(1e-6, norm)
    lo, hi = float(np.percentile(acc, 2)), float(np.percentile(acc, 98))
    return np.clip((acc - lo) / max(1e-5, hi - lo), 0.0, 1.0)


def _fbm_1d(n: int, *, octaves: int = 4, base_sigma: float = 16.0, seed: int = 11) -> np.ndarray:
    rng = np.random.default_rng(int(seed))
    acc = np.zeros(n, dtype=np.float32)
    amp = 1.0
    norm = 0.0
    s = float(base_sigma)
    for _ in range(octaves):
        raw = rng.normal(0.0, 1.0, size=n).astype(np.float32)
        layer = gaussian_filter(raw, sigma=max(0.8, s))
        acc += (layer / (float(np.std(layer)) + 1e-6)) * amp
        norm += amp
        amp *= 0.52
        s *= 0.50
    return acc / max(1e-6, norm)


def render_heightfield_mountain(
    sw: int,
    sh: int,
    *,
    x_left_pct: float,
    x_peak_pct: float,
    x_right_pct: float,
    y_peak_pct: float,
    y_base_pct: float,
    sunlit_rgb: tuple[int, int, int] = (176, 114, 122),
    shadow_rgb: tuple[int, int, int] = (34, 34, 68),
    snow_sun_rgb: tuple[int, int, int] = (255, 244, 224),
    snow_shd_rgb: tuple[int, int, int] = (126, 150, 194),
    mist_rgb: tuple[int, int, int] = (224, 158, 162),
    snow_ratio: float = 0.38,
    light_from: str = "right",
    profile: str = "alpine",
    seed: int = 11,
) -> Image.Image:
    """
    Renders a rich painterly 3D heightfield-shaded mountain peak (craggy alpine OR graceful
    concave Mount Fuji volcano) with true directional surface-normal lighting (N dot L),
    eroded rocky gullies, organic slope-dependent snow fields, and atmospheric base haze!
    """
    xl = int(round((x_left_pct / 100.0) * sw))
    xp = int(round((x_peak_pct / 100.0) * sw))
    xr = int(round((x_right_pct / 100.0) * sw))
    yp = int(round((y_peak_pct / 100.0) * sh))
    yb = int(round((y_base_pct / 100.0) * sh))

    peak_h = max(12.0, float(yb - yp))
    left_span = max(12.0, float(xp - xl))
    right_span = max(12.0, float(xr - xp))

    bx0 = max(0, min(xl, xr) - 16)
    bx1 = min(sw, max(xl, xr) + 16)
    by0 = max(0, int(round(yp - peak_h * 0.18)) - 12)
    by1 = min(sh, yb + 4)
    layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    bw, bh = bx1 - bx0, by1 - by0
    if bw < 8 or bh < 8:
        return layer

    xs = np.arange(bx0, bx1, dtype=np.float32)
    ys = np.arange(by0, by1, dtype=np.float32)

    is_volcano = str(profile).lower() in {"volcano", "fuji"}
    if is_volcano:
        # Sweeping concave Mount Fuji cone with gently cupped volcanic crown
        crown_w = (left_span + right_span) * 0.042
        dist_l = np.maximum(0.0, (xp - crown_w) - xs) / max(10.0, left_span - crown_w)
        dist_r = np.maximum(0.0, xs - (xp + crown_w)) / max(10.0, right_span - crown_w)
        u = np.where(xs < xp, dist_l, dist_r)
        ridge_h = np.clip(1.0 - (np.clip(u, 0.0, 1.2) ** 0.72), 0.0, 1.0)
        ridge_noise = _fbm_1d(bw, octaves=3, base_sigma=max(8.0, bw * 0.05), seed=seed) * 0.015
        ridge_y = yb - peak_h * np.clip(ridge_h + ridge_noise * np.clip(1.0 - u, 0.0, 1.0), 0.0, 1.0)
    else:
        # Asymmetric sharp craggy alpine peak (Matterhorn/Dolomites feel — NEVER flat-topped or undercut!)
        u_l = np.clip((xp - xs) / left_span, 0.0, 1.4)
        u_r = np.clip((xs - xp) / right_span, 0.0, 1.4)
        u = np.where(xs <= xp, u_l, u_r)
        rng = np.random.default_rng(int(seed))
        sub_side = -1.0 if (seed % 2 == 0) else 1.0
        sub_pos = xp + sub_side * (left_span if sub_side < 0 else right_span) * float(rng.uniform(0.36, 0.56))
        sub_w = (left_span + right_span) * 0.16
        sub_bump = 0.20 * np.exp(-0.5 * ((xs - sub_pos) / max(8.0, sub_w)) ** 2)
        # Sharp pointed summit flaring naturally outward into the valley (monotone-safe at base!)
        base_env = np.clip((1.0 - np.clip(u, 0.0, 1.0) ** 0.84) + sub_bump * np.clip(1.0 - u * 1.1, 0.0, 1.0), 0.0, 1.0)
        crag = _fbm_1d(bw, octaves=5, base_sigma=max(3.5, bw * 0.048), seed=seed + 17)
        # Zero crag near exact summit tip (keeps sharp Matterhorn point) and near base (prevents overhang undercut!)
        taper_env = np.clip(u * 6.0, 0.0, 1.0) * np.clip((0.96 - u) * 5.0, 0.0, 1.0)
        ridge_y = yb - peak_h * np.clip(base_env + crag * 0.12 * taper_env, 0.0, 1.0)

    # Anti-aliased silhouette alpha mask
    y_grid = ys[:, None]
    x_grid = xs[None, :]
    dy_from_ridge = y_grid - ridge_y[None, :]
    in_mtn = np.clip(dy_from_ridge * 0.55 + 0.5, 0.0, 1.0) * (y_grid <= yb).astype(np.float32)

    # Build a true 3D heightfield H(y, x) across the mountain face!
    # Main spine ridge curves organically down from peak to base
    t_down = np.clip((y_grid - yp) / peak_h, 0.0, 1.0)
    spine_shift = np.sin(t_down * 5.2 + seed) * (left_span + right_span) * 0.032
    spine_x = xp + spine_shift
    # Distance from curved central spine creates 3D pyramidal ridge + eroded radial ribs
    dx_spine = (x_grid - spine_x) / max(24.0, (left_span + right_span) * 0.5)
    # 2D multi-octave craggy rock relief + eroded gullies running down the slope
    fbm_rock = _fbm_2d(bh, bw, octaves=5, base_sigma=(max(4.0, bh * 0.08), max(4.0, bw * 0.045)), seed=seed + 31)
    fbm_fine = _fbm_2d(bh, bw, octaves=3, base_sigma=(max(2.0, bh * 0.025), max(2.0, bw * 0.015)), seed=seed + 71)
    # Sharp ridgeline fold along spine + rocky spurs
    if is_volcano:
        # Smooth radial cone heightfield with delicate radial lava/snow couloirs
        ang_rad = np.arctan2(y_grid - yp + 8.0, x_grid - xp)
        flutes = np.sin(ang_rad * 14.0 + seed) * 0.04 + np.sin(ang_rad * 27.0) * 0.02
        height_3d = (1.0 - np.abs(dx_spine) * 0.85) * (1.0 - t_down * 0.55) + flutes + fbm_rock * 0.14
    else:
        ridge_fold = np.maximum(0.0, 1.0 - np.abs(dx_spine) * 1.45)
        height_3d = ridge_fold * 0.72 + (1.0 - t_down) * 0.35 + fbm_rock * 0.42 + fbm_fine * 0.14

    # Compute 3D surface normals (nx, ny, nz) from heightfield gradients!
    gy, gx = np.gradient(height_3d)
    scale_n = 24.0 if not is_volcano else 15.0
    nx = -gx * scale_n
    ny = -gy * scale_n
    nz = np.ones_like(nx, dtype=np.float32) * 0.44
    n_len = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-6
    nx /= n_len
    ny /= n_len
    nz /= n_len

    # Directional golden-hour light vector (dramatic high-contrast 3D relief on BOTH Alps & Mount Fuji!)
    right_lit = str(light_from).lower() != "left"
    lx, ly, lz = (0.88 if right_lit else -0.88), -0.34, 0.33
    ndotl = np.clip(nx * lx + ny * ly + nz * lz, 0.0, 1.0)
    macro_side = 1.0 / (1.0 + np.exp((-dx_spine if right_lit else dx_spine) * (12.5 if not is_volcano else 6.8)))
    lit_factor = np.clip((ndotl ** 1.25) * 0.65 + macro_side * 0.52 - 0.18, 0.0, 1.0)

    # Organic slope-dependent snow cap: clings cleanly to upper summits & high gullies, leaving lower 58%+ dramatic exposed granite!
    sr = max(0.0, min(0.55, float(snow_ratio)))
    elev = np.clip(1.0 - t_down, 0.0, 1.0)  # 1 at peak, 0 at base
    if is_volcano:
        ang_v = np.arctan2(y_grid - yp + 6.0, x_grid - xp)
        fingers = 0.075 * np.sin(ang_v * 15.0 + 0.6) + 0.045 * np.cos(ang_v * 23.0)
        snow_thresh = (1.0 - sr) + fingers + (fbm_rock - 0.5) * 0.09
        snow_mask = np.clip((elev - snow_thresh) * 15.0, 0.0, 1.0)
    else:
        steepness = np.sqrt(gx * gx + gy * gy) * 20.0
        snow_thresh = (1.0 - sr) + 0.06
        snow_score = elev + (fbm_rock - 0.52) * 0.24 + (fbm_fine - 0.5) * 0.12 - np.clip(steepness - 0.22, 0.0, 0.70) * 0.62
        snow_mask = np.clip((snow_score - snow_thresh) * 14.0, 0.0, 1.0) * np.clip((elev - 0.30) * 5.0, 0.0, 1.0)

    # Shade rock (deep violet-indigo shadow -> warm rose/granite sunlit rock) + snow (cool blue shadow -> warm peach-white sun)
    sun_r = np.array(sunlit_rgb, dtype=np.float32)
    shd_r = np.array(shadow_rgb, dtype=np.float32)
    sn_sun = np.array(snow_sun_rgb, dtype=np.float32)
    sn_shd = np.array(snow_shd_rgb, dtype=np.float32)
    mist_c = np.array(mist_rgb, dtype=np.float32)

    # Subtle rock strata variation
    rock_var = (0.86 + 0.28 * fbm_fine)[:, :, None]
    rock_col = (shd_r[None, None, :] * (1.0 - lit_factor[:, :, None]) + sun_r[None, None, :] * lit_factor[:, :, None]) * rock_var
    snow_col = sn_shd[None, None, :] * (1.0 - lit_factor[:, :, None]) + sn_sun[None, None, :] * lit_factor[:, :, None]

    # Blend rock & snow
    col = rock_col * (1.0 - snow_mask[:, :, None]) + snow_col * snow_mask[:, :, None]

    # Dramatic warm golden-rose alpenglow rim & sunlit flank boost (especially stunning on Mount Fuji & Alpine peaks!)
    rim_band = np.clip(1.0 - dy_from_ridge / max(4.0, bh * 0.055), 0.0, 1.0) * macro_side
    col = col + np.array([255.0, 214.0, 162.0], dtype=np.float32)[None, None, :] * (rim_band[:, :, None] * 0.42)
    if is_volcano:
        alpenglow = np.clip(macro_side * (0.45 + 0.55 * elev) * (0.55 + 0.45 * ndotl), 0.0, 1.0)
        col = col + np.array([255.0, 168.0, 128.0], dtype=np.float32)[None, None, :] * (alpenglow[:, :, None] * 0.28)

    # Atmospheric aerial perspective mist softly enveloping the mountain base
    base_haze = np.clip((t_down - 0.58) / 0.42, 0.0, 1.0) ** 1.75
    col = col * (1.0 - base_haze[:, :, None] * 0.42) + mist_c[None, None, :] * (base_haze[:, :, None] * 0.42)

    patch = np.empty((bh, bw, 4), dtype=np.uint8)
    patch[:, :, :3] = np.clip(col, 0, 255).astype(np.uint8)
    patch[:, :, 3] = np.clip(in_mtn * 255.0, 0, 255).astype(np.uint8)
    layer.paste(Image.fromarray(patch, mode="RGBA"), (bx0, by0))
    return layer


def render_heightfield_cliff(
    sw: int,
    sh: int,
    *,
    points_px: list[tuple[float, float]],
    sunlit_rgb: tuple[int, int, int] = (108, 126, 166),
    shadow_rgb: tuple[int, int, int] = (14, 18, 30),
    light_from: str = "right",
    seed: int = 37,
) -> Image.Image:
    """Renders a craggy 3D basalt coastal headland cliff with real directional rock-normal shading & strata."""
    from PIL import ImageDraw

    layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    if len(points_px) < 3:
        return layer
    xs = [p[0] for p in points_px]
    ys = [p[1] for p in points_px]
    bx0 = max(0, int(math.floor(min(xs))) - 4)
    by0 = max(0, int(math.floor(min(ys))) - 4)
    bx1 = min(sw, int(math.ceil(max(xs))) + 4)
    by1 = min(sh, int(math.ceil(max(ys))) + 4)
    bw, bh = bx1 - bx0, by1 - by0
    if bw < 6 or bh < 6:
        return layer

    # Rasterize cliff polygon mask, then sculpt its top silhouette with genuine jagged fractal basalt crags!
    mask_img = Image.new("L", (bw, bh), 0)
    md = ImageDraw.Draw(mask_img)
    local_pts = [(p[0] - bx0, p[1] - by0) for p in points_px]
    md.polygon(local_pts, fill=255)
    mask_raw = np.asarray(mask_img, dtype=np.float32) / 255.0

    # Organic craggy basalt silhouette displacement (breaks up straight polygon edges!)
    crag_1d = _fbm_1d(bw, octaves=5, base_sigma=max(3.0, bw * 0.045), seed=seed + 7)
    yy_c, xx_c = np.mgrid[0:bh, 0:bw].astype(np.float32)
    y_disp = np.clip(yy_c + crag_1d[None, :] * max(4.0, bh * 0.075), 0.0, bh - 1.0)
    mask_arr = map_coordinates(mask_raw, [y_disp, xx_c], order=1, mode="nearest")

    # High-contrast 3D craggy basalt rock heightfield with angular columnar joints & vertical crevices
    fbm_macro = _fbm_2d(bh, bw, octaves=5, base_sigma=(max(3.0, bh * 0.065), max(3.5, bw * 0.045)), seed=seed)
    fbm_strata = _fbm_2d(bh, bw, octaves=4, base_sigma=(max(1.8, bh * 0.02), max(8.0, bw * 0.11)), seed=seed + 19)
    fbm_cracks = _fbm_2d(bh, bw, octaves=3, base_sigma=(max(6.0, bh * 0.12), max(1.5, bw * 0.018)), seed=seed + 41)
    h_field = fbm_macro * 0.52 + fbm_strata * 0.28 + fbm_cracks * 0.20
    gy, gx = np.gradient(h_field)
    g_n = 1.0 / (float(np.percentile(np.abs(gx) + np.abs(gy), 94)) + 1e-5)
    nx, ny, nz = -gx * g_n * 1.35, -gy * g_n * 1.35, np.ones_like(gx) * 0.42
    nl = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-6
    nx /= nl
    ny /= nl
    nz /= nl

    right_lit = str(light_from).lower() != "left"
    lx, ly, lz = (0.76 if right_lit else -0.76), -0.56, 0.33
    ndotl = np.clip(nx * lx + ny * ly + nz * lz, 0.0, 1.0) ** 1.25
    # Deep ambient occlusion in rock crevices + wet dark rock base near surf!
    crevice_ao = np.clip(0.45 + 0.75 * h_field, 0.25, 1.15)
    t_y = np.linspace(0.0, 1.0, bh, dtype=np.float32)[:, None]
    lit = np.clip(ndotl * crevice_ao * (1.25 - 0.62 * t_y), 0.0, 1.0)

    sun_c = np.array(sunlit_rgb, dtype=np.float32)
    shd_c = np.array(shadow_rgb, dtype=np.float32)
    col = shd_c[None, None, :] * (1.0 - lit[:, :, None]) + sun_c[None, None, :] * lit[:, :, None]

    # Crisp moonlit silver-blue rim light along jagged upper rock ledges!
    mask_blur = gaussian_filter(mask_arr, sigma=2.5)
    top_edge = np.clip((mask_arr - np.roll(mask_blur, 4, axis=0)) * 2.8, 0.0, 1.0) * (1.0 - t_y * 0.8)
    col = col + np.array([196.0, 218.0, 250.0], dtype=np.float32)[None, None, :] * (top_edge[:, :, None] * 0.48)

    patch = np.empty((bh, bw, 4), dtype=np.uint8)
    patch[:, :, :3] = np.clip(col, 0, 255).astype(np.uint8)
    patch[:, :, 3] = np.clip(mask_arr * 255.0, 0, 255).astype(np.uint8)
    layer.paste(Image.fromarray(patch, mode="RGBA"), (bx0, by0))
    return layer


def render_volumetric_cloud(
    sw: int,
    sh: int,
    *,
    cx_pct: float,
    cy_pct: float,
    w_pct: float,
    h_pct: float,
    top_rgb: tuple[int, int, int],
    bot_rgb: tuple[int, int, int],
    opacity: float = 0.65,
    seed: int = 53,
) -> Image.Image:
    """
    Renders a true 3D-sculpted multi-puff cumulus cloud with real sphere-union heightfield
    normals (nx, ny, nz), bright sunlit golden/silver rim lighting, deep shaded creases
    between billows, and wispy fBm fringes!
    """
    cx = (cx_pct / 100.0) * sw
    cy = (cy_pct / 100.0) * sh
    rx = max(18.0, (w_pct / 100.0) * sw * 0.58)
    ry = max(12.0, (h_pct / 100.0) * sh * 0.90)
    bx0 = max(0, int(math.floor(cx - rx * 1.45)))
    by0 = max(0, int(math.floor(cy - ry * 1.55)))
    bx1 = min(sw, int(math.ceil(cx + rx * 1.45)))
    by1 = min(sh, int(math.ceil(cy + ry * 1.35)))
    layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    bw, bh = bx1 - bx0, by1 - by0
    if bw < 8 or bh < 8:
        return layer

    yy, xx = np.mgrid[by0:by1, bx0:bx1].astype(np.float32)
    rng = np.random.default_rng(int(seed))
    # Build a smooth organic 3D heightfield via log-sum-exp soft union (ZERO hard circular outlines!)
    k_sm = 7.5
    acc_exp = np.zeros((bh, bw), dtype=np.float32)
    for i in range(16):
        t = (i / 15.0) * 2.0 - 1.0
        px = cx + t * rx * 0.84 + float(rng.uniform(-rx * 0.08, rx * 0.08))
        crown = max(0.22, 1.0 - t * t)
        py = cy + ry * (0.28 - crown * 0.56) + float(rng.uniform(-ry * 0.14, ry * 0.12))
        prx = rx * float(rng.uniform(0.22, 0.42)) * (0.65 + 0.45 * crown)
        pry = ry * float(rng.uniform(0.36, 0.72)) * (0.60 + 0.55 * crown)
        d2 = ((xx - px) / max(4.0, prx)) ** 2 + ((yy - py) / max(4.0, pry)) ** 2
        puff_h = np.sqrt(np.maximum(0.0, 1.0 - d2)) * (0.68 + 0.35 * crown)
        acc_exp += np.exp(k_sm * puff_h) - 1.0
    h_field = np.log1p(acc_exp) / k_sm

    # Add rich multi-octave wispy fBm cloud texture & edge erosion
    noise = _fbm_2d(bh, bw, octaves=5, base_sigma=(max(2.0, bh * 0.09), max(3.5, bw * 0.06)), seed=seed + 13)
    h_organic = np.clip(h_field + (noise - 0.48) * 0.46 * np.clip(h_field * 2.2, 0.0, 1.0), 0.0, 1.25)
    alpha_f = np.clip(((h_organic - 0.10) / 0.44), 0.0, 1.0) ** 0.95 * float(opacity)

    # Normalized 3D cumulus billow normals!
    gy, gx = np.gradient(gaussian_filter(h_organic, sigma=1.6))
    g_scale = 1.0 / (float(np.percentile(np.abs(gy) + np.abs(gx), 95)) + 1e-5)
    nx = -gx * g_scale * 0.95
    ny = -gy * g_scale * 0.95
    nz = np.ones_like(nx) * 0.65
    nl = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-6
    nx /= nl
    ny /= nl
    nz /= nl

    # Directional golden-hour / moonlight cloud illumination (bright upper rim + silver lining!)
    ndotl = np.clip(nx * 0.35 + ny * (-0.82) + nz * 0.45, 0.0, 1.0)
    silver_rim = np.clip((1.0 - h_organic) * 1.4, 0.0, 1.0) * np.clip(-ny * 0.8 + 0.35, 0.0, 1.0)
    lit = np.clip(ndotl * 0.78 + silver_rim * 0.45, 0.0, 1.0)

    t_c = np.array(top_rgb, dtype=np.float32)
    b_c = np.array(bot_rgb, dtype=np.float32)
    col = b_c[None, None, :] * (1.0 - lit[:, :, None]) + t_c[None, None, :] * lit[:, :, None]

    patch = np.empty((bh, bw, 4), dtype=np.uint8)
    patch[:, :, :3] = np.clip(col, 0, 255).astype(np.uint8)
    patch[:, :, 3] = np.clip(alpha_f * 255.0, 0, 255).astype(np.uint8)
    layer.paste(Image.fromarray(patch, mode="RGBA"), (bx0, by0))
    return layer


def render_volumetric_smoke(
    sw: int,
    sh: int,
    *,
    cx_pct: float,
    cy_pct: float,
    w_pct: float,
    h_pct: float,
    core_rgb: tuple[int, int, int] = (255, 236, 178),
    mid_rgb: tuple[int, int, int] = (232, 138, 86),
    shadow_rgb: tuple[int, int, int] = (46, 38, 68),
    opacity: float = 0.96,
    seed: int = 77,
) -> Image.Image:
    """
    Renders dramatic 3D-sculpted billowing rocket launch exhaust smoke using 28 overlapping
    3D spherical smoke billows with normalized bump normals, blazing incandescent blast-core
    internal scattering, warm fiery mid-billows, and deep smoky indigo-violet shadow rolls!
    """
    cx = (cx_pct / 100.0) * sw
    cy = (cy_pct / 100.0) * sh
    rx = max(32.0, (w_pct / 100.0) * sw * 0.54)
    ry = max(20.0, (h_pct / 100.0) * sh * 0.72)
    bx0 = max(0, int(math.floor(cx - rx * 1.40)))
    by0 = max(0, int(math.floor(cy - ry * 1.50)))
    bx1 = min(sw, int(math.ceil(cx + rx * 1.40)))
    by1 = min(sh, int(math.ceil(cy + ry * 1.25)))
    layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    bw, bh = bx1 - bx0, by1 - by0
    if bw < 8 or bh < 8:
        return layer

    yy, xx = np.mgrid[by0:by1, bx0:bx1].astype(np.float32)
    rng = np.random.default_rng(int(seed))
    # Smooth soft-max (logsumexp) 3D billowing exhaust volume — melts spheres into authentic swirling NASA exhaust smoke!
    k_sm = 6.5
    acc_exp = np.zeros((bh, bw), dtype=np.float32)
    for i in range(34):
        t = (i / 33.0) * 2.0 - 1.0
        px = cx + t * rx * 0.94 + float(rng.uniform(-rx * 0.09, rx * 0.09))
        wing_lift = 0.22 + 0.60 * (abs(t) ** 0.78) * (1.0 - 0.32 * t * t)
        py = cy + ry * (0.28 - wing_lift * float(rng.uniform(0.30, 1.08)))
        pr = max(14.0, ry * float(rng.uniform(0.30, 0.60)) * (1.08 - 0.28 * abs(t)))
        d2 = ((xx - px) / (pr * 1.22)) ** 2 + ((yy - py) / pr) ** 2
        puff = np.sqrt(np.maximum(0.0, 1.0 - d2)) * float(rng.uniform(0.78, 1.12))
        acc_exp += np.exp(k_sm * puff) - 1.0
    h_field = np.log1p(acc_exp) / k_sm

    # Strong multi-scale turbulent fBm billowing curl erosion so smoke looks 100% organic, NEVER circular!
    noise_macro = _fbm_2d(bh, bw, octaves=5, base_sigma=(max(3.5, bh * 0.09), max(4.5, bw * 0.055)), seed=seed + 29)
    noise_fine = _fbm_2d(bh, bw, octaves=3, base_sigma=(max(1.5, bh * 0.025), max(2.0, bw * 0.02)), seed=seed + 59)
    h_org = np.clip(h_field + (noise_macro - 0.46) * 0.62 * np.clip(h_field * 2.0, 0.0, 1.0) + (noise_fine - 0.5) * 0.22 * np.clip(h_field * 1.8, 0.0, 1.0), 0.0, 1.45)
    alpha_f = np.clip((h_org - 0.14) / 0.38, 0.0, 1.0) ** 0.92 * float(opacity)

    # True normalized 3D billow surface normals!
    gy, gx = np.gradient(gaussian_filter(h_org, sigma=1.8))
    g_scale = 1.0 / (float(np.percentile(np.abs(gy) + np.abs(gx), 94)) + 1e-5)
    nx = -gx * g_scale * 1.15
    ny = -gy * g_scale * 1.15
    nz = np.ones_like(nx) * 0.58
    nl = np.sqrt(nx * nx + ny * ny + nz * nz) + 1e-6
    nx /= nl
    ny /= nl
    nz /= nl

    # Point-light vector radiating FROM the incandescent rocket exhaust core at (cx, cy - ry*0.45)!
    lx_v = (cx - xx)
    ly_v = (cy - ry * 0.48) - yy
    lz_v = np.full_like(xx, ry * 0.55)
    ldist = np.sqrt(lx_v * lx_v + ly_v * ly_v + lz_v * lz_v) + 1e-5
    ndotl = np.clip((nx * lx_v + ny * ly_v + nz * lz_v) / ldist, 0.0, 1.0)
    # Distance falloff from roaring fiery center
    xn = (xx - cx) / max(10.0, rx)
    yn = (yy - (cy - ry * 0.35)) / max(10.0, ry)
    core_falloff = np.clip(1.0 - np.sqrt((xn * 1.15) ** 2 + (yn * 1.05) ** 2), 0.0, 1.0) ** 1.3

    c_core = np.array(core_rgb, dtype=np.float32)
    c_mid = np.array(mid_rgb, dtype=np.float32)
    c_shd = np.array(shadow_rgb, dtype=np.float32)

    # Deeply sculpted 3D internal smoke lighting: dramatic dark creases vs blazing fiery highlights!
    lit_mid = np.clip((ndotl ** 1.35) * 0.92 + core_falloff * 0.45 - 0.22, 0.0, 1.0)
    col = c_shd[None, None, :] * (1.0 - lit_mid[:, :, None]) + c_mid[None, None, :] * lit_mid[:, :, None]
    hot = np.clip((core_falloff ** 1.1) * (0.35 + 0.95 * ndotl), 0.0, 1.0)
    col = col * (1.0 - hot[:, :, None] * 0.92) + c_core[None, None, :] * (hot[:, :, None] * 0.92)
    # Subtle hot fiery rim-edge backlighting on smoke billows facing the exhaust!
    rim_smoke = np.clip((1.0 - h_org * 0.75) * ndotl * core_falloff * 1.4, 0.0, 0.65)
    col = col + np.array([255.0, 198.0, 112.0], dtype=np.float32)[None, None, :] * rim_smoke[:, :, None]

    patch = np.empty((bh, bw, 4), dtype=np.uint8)
    patch[:, :, :3] = np.clip(col, 0, 255).astype(np.uint8)
    patch[:, :, 3] = np.clip(alpha_f * 255.0, 0, 255).astype(np.uint8)
    layer.paste(Image.fromarray(patch, mode="RGBA"), (bx0, by0))
    return layer


def render_3d_shaded_automotive_body(
    sw: int,
    sh: int,
    *,
    body_pts_px: list[tuple[float, float]],
    roof_pts_px: list[tuple[float, float]],
    base_rgb: tuple[int, int, int] = (204, 24, 34),
    sky_hi_rgb: tuple[int, int, int] = (255, 206, 152),
    sky_mid_rgb: tuple[int, int, int] = (176, 72, 108),
    ground_rgb: tuple[int, int, int] = (16, 14, 24),
    seed: int = 19,
) -> Image.Image:
    """
    Renders a liquid-glossy 3D metallic clearcoat automotive body using curved surface normals
    (ny curving from sky-facing hood/roof -> crisp sunset horizon line at the shoulder crease
    -> ground-facing sculpted lower door & rocker) + Fresnel specular clearcoat!
    """
    from PIL import ImageDraw

    layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    all_pts = body_pts_px + roof_pts_px
    if len(all_pts) < 6:
        return layer
    xs = [p[0] for p in all_pts]
    ys = [p[1] for p in all_pts]
    bx0 = max(0, int(math.floor(min(xs))) - 4)
    by0 = max(0, int(math.floor(min(ys))) - 4)
    bx1 = min(sw, int(math.ceil(max(xs))) + 4)
    by1 = min(sh, int(math.ceil(max(ys))) + 4)
    bw, bh = bx1 - bx0, by1 - by0
    if bw < 12 or bh < 12:
        return layer

    mask = Image.new("L", (bw, bh), 0)
    md = ImageDraw.Draw(mask)
    md.polygon([(p[0] - bx0, p[1] - by0) for p in roof_pts_px], fill=255)
    md.polygon([(p[0] - bx0, p[1] - by0) for p in body_pts_px], fill=255)
    m_arr = np.asarray(mask, dtype=np.float32) / 255.0

    # Curved 3D automotive surface coordinate: v=0 (roof top) -> 0.48 (beltline shoulder) -> 1.0 (bottom rocker)
    v = np.linspace(0.0, 1.0, bh, dtype=np.float32)[:, None]
    u = np.linspace(0.0, 1.0, bw, dtype=np.float32)[None, :]

    # Sculpted curved fender & door profile normal ny(u, v)
    # Shoulder crease sits around v=0.52 (with subtle S-curve over front & rear haunches!)
    haunch = -0.04 * np.exp(-((u - 0.22) / 0.14) ** 2) - 0.035 * np.exp(-((u - 0.78) / 0.14) ** 2)
    v_rel = (v - (0.54 + haunch)) / 0.46  # negative above crease (sky-facing), positive below (ground-facing)
    # Curved outward normal (ny > 0 points UP to sunset sky, ny < 0 points DOWN to dark asphalt!)
    ny = np.clip(-np.tanh(v_rel * 2.6), -0.95, 0.95)
    # Subtle lengthwise fender curvature nx (front nose curves toward light on right!)
    nx = np.clip((u - 0.48) * 1.15, -0.75, 0.75)
    nz = np.sqrt(np.maximum(0.05, 1.0 - 0.65 * ny * ny - 0.25 * nx * nx))

    # 1. Metallic base coat diffuse shading (key light from upper-right sunset sun!)
    lx, ly, lz = 0.55, 0.72, 0.42
    ndotl = np.clip(nx * lx + ny * ly + nz * lz, 0.0, 1.0)
    base_c = np.array(base_rgb, dtype=np.float32)
    # Candy-apple metallic flop (deep burgundy shadow -> vibrant ruby midtone -> bright cherry highlight)
    dark_base = base_c * np.array([0.22, 0.14, 0.20], dtype=np.float32)
    mid_paint = dark_base[None, None, :] * (1.0 - ndotl[:, :, None]) + base_c[None, None, :] * (0.28 + 0.95 * ndotl[:, :, None])

    # 2. Glossy clearcoat environment reflection (sharp sunset horizon line at ny ≈ 0.08!)
    sky_hi = np.array(sky_hi_rgb, dtype=np.float32)
    sky_mid = np.array(sky_mid_rgb, dtype=np.float32)
    gnd_c = np.array(ground_rgb, dtype=np.float32)

    # Reflected vertical coordinate
    refl_sky = np.clip((ny + 0.06) / 0.96, 0.0, 1.0)
    is_sky = 1.0 / (1.0 + np.exp(-(ny + 0.04) * 16.0))
    env_sky = sky_hi[None, None, :] * (1.0 - refl_sky[:, :, None] ** 0.65) + sky_mid[None, None, :] * (refl_sky[:, :, None] ** 0.65)
    # Warm horizon glare right along the sculpted shoulder crease!
    horizon_glint = np.exp(-((ny - 0.08) / 0.13) ** 2) * (0.55 + 0.45 * u)
    # Deep dark asphalt reflection below the crease + subtle warm bounce at very bottom
    env_gnd = gnd_c[None, None, :] * (0.85 + 0.30 * np.clip(-ny, 0.0, 1.0)[:, :, None])
    env_col = env_gnd * (1.0 - is_sky[:, :, None]) + env_sky * is_sky[:, :, None]

    # Fresnel clearcoat mix: RAZOR-CRISP showroom automotive specular horizon reflection band!
    fresnel = np.clip(0.22 + 0.52 * ((1.0 - nz) ** 1.25), 0.20, 0.68)
    col = mid_paint * (1.0 - fresnel[:, :, None]) + env_col * fresnel[:, :, None]
    # Crisp mirror-bright sunset horizon reflection streak right along sculpted beltline crease!
    horizon_glint_sharp = np.exp(-((ny - 0.12) / 0.055) ** 2) * (0.55 + 0.45 * u)
    col = col + np.array([255.0, 240.0, 212.0], dtype=np.float32)[None, None, :] * (horizon_glint_sharp[:, :, None] * 0.78)
    col = col + np.array([255.0, 224.0, 184.0], dtype=np.float32)[None, None, :] * (horizon_glint[:, :, None] * 0.36)
    # Blazing glossy clearcoat roof & hood crown highlight!
    spec_top = np.exp(-((ny - 0.82) / 0.11) ** 2) * (0.52 + 0.48 * u)
    col = col + np.array([255.0, 248.0, 234.0], dtype=np.float32)[None, None, :] * (spec_top[:, :, None] * 0.62)
    # Sculpted curved lower-door reflected warm road rim bounce
    rim_low = np.exp(-((ny + 0.78) / 0.14) ** 2)
    col = col + np.array([210.0, 75.0, 72.0], dtype=np.float32)[None, None, :] * (rim_low[:, :, None] * 0.28)

    # Subtle ambient occlusion darkening right at the very bottom rocker edge
    ao_bot = 1.0 - 0.45 * np.clip((v - 0.86) / 0.14, 0.0, 1.0)
    col = col * ao_bot[:, :, None]

    patch = np.empty((bh, bw, 4), dtype=np.uint8)
    patch[:, :, :3] = np.clip(col, 0, 255).astype(np.uint8)
    patch[:, :, 3] = np.clip(m_arr * 255.0, 0, 255).astype(np.uint8)
    layer.paste(Image.fromarray(patch, mode="RGBA"), (bx0, by0))
    return layer


def render_3d_weathered_cylinder(
    sw: int,
    sh: int,
    *,
    cx_pct: float,
    y_top_pct: float,
    y_bot_pct: float,
    w_top_pct: float,
    w_bot_pct: float,
    stripes: int = 5,
    stripe_rgbs: list[tuple[int, int, int]] | None = None,
    lit_side: str = "right",
    material: str = "stone",
    warm_top_glow: float = 0.0,
    warm_bot_glow: float = 0.0,
    seed: int = 61,
) -> Image.Image:
    """
    Renders a true 3D curved cylindrical surface (weathered stone lighthouse OR brushed aluminum
    rocket fuselage OR lacquered Torii pillar) with genuine cylindrical cosine normal lighting,
    micro-surface bump texture, specular highlight strip, and top/bottom bounce illumination!
    """
    cx = (cx_pct / 100.0) * sw
    yt = (y_top_pct / 100.0) * sh
    yb = (y_bot_pct / 100.0) * sh
    wt = max(4.0, (w_top_pct / 100.0) * sw)
    wb = max(4.0, (w_bot_pct / 100.0) * sw)

    max_hw = max(wt, wb) * 0.55 + 4.0
    bx0 = max(0, int(math.floor(cx - max_hw)))
    by0 = max(0, int(math.floor(yt)) - 2)
    bx1 = min(sw, int(math.ceil(cx + max_hw)))
    by1 = min(sh, int(math.ceil(yb)) + 2)
    layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    bw, bh = bx1 - bx0, by1 - by0
    if bw < 4 or bh < 6:
        return layer

    ys = np.arange(by0, by1, dtype=np.float32)[:, None]
    xs = np.arange(bx0, bx1, dtype=np.float32)[None, :]
    t_y = np.clip((ys - yt) / max(1.0, yb - yt), 0.0, 1.0)
    hw = (wt + (wb - wt) * t_y) * 0.5
    u = (xs - cx) / np.maximum(1.0, hw)  # -1 (left edge) .. +1 (right edge)
    in_cyl = np.clip((1.0 - np.abs(u)) * np.maximum(2.0, hw * 0.45), 0.0, 1.0) * ((ys >= yt) & (ys <= yb)).astype(np.float32)

    # True 3D cylindrical surface normals (nx = u, nz = sqrt(1 - u^2))
    nx = np.clip(u, -0.99, 0.99)
    nz = np.sqrt(np.maximum(0.02, 1.0 - nx * nx))

    # Material micro-texture bump perturbation
    if material == "stone":
        tex = _fbm_2d(bh, bw, octaves=4, base_sigma=(max(1.5, bh * 0.018), max(2.5, bw * 0.06)), seed=seed)
        # Subtle horizontal stone masonry courses
        courses = np.sin(t_y * stripes * 6.0 * math.pi) * 0.08
        nx_b = np.clip(nx + (tex - 0.5) * 0.24, -0.99, 0.99)
        tex_mod = 0.88 + 0.22 * tex - np.clip(-courses, 0.0, 0.12)
    elif material == "metal":
        tex = _fbm_2d(bh, bw, octaves=3, base_sigma=(max(2.0, bh * 0.04), max(1.0, bw * 0.02)), seed=seed)
        nx_b = np.clip(nx + (tex - 0.5) * 0.08, -0.99, 0.99)
        tex_mod = 0.94 + 0.12 * tex
    else:
        tex = _fbm_2d(bh, bw, octaves=3, base_sigma=(max(3.0, bh * 0.05), max(1.5, bw * 0.04)), seed=seed)
        nx_b = np.clip(nx + (tex - 0.5) * 0.12, -0.99, 0.99)
        tex_mod = 0.90 + 0.18 * tex

    # Base stripe albedo color
    pal = stripe_rgbs or [(200, 29, 37), (242, 240, 235)]
    n_st = max(1, int(stripes))
    band_idx = np.minimum(n_st - 1, (t_y * n_st).astype(np.int32)) % len(pal)
    pal_arr = np.array(pal, dtype=np.float32)
    albedo = pal_arr[band_idx[:, 0]][:, None, :]  # (bh, 1, 3)

    # Directional 3D key light + cool sky ambient fill + metallic/gloss specular strip!
    right_lit = str(lit_side).lower() != "left"
    lx, lz = (0.76 if right_lit else -0.76), 0.65
    ndotl = np.clip(nx_b * lx + nz * lz, 0.0, 1.0)
    # Rim light on opposite edge (subtle cool twilight bounce)
    rim = np.clip((1.0 - nz) ** 2.2, 0.0, 1.0) * 0.24
    # Specular reflection highlight (tight & bright on brushed aluminum metal, broader on lacquer/stone)
    hx = lx * 0.55
    hz = (lz + 1.0) * 0.5
    hl = math.hypot(hx, hz)
    ndoth = np.clip(nx_b * (hx / hl) + nz * (hz / hl), 0.0, 1.0)
    spec_pow = 18.0 if material == "metal" else (10.0 if material == "lacquer" else 4.5)
    spec_str = 0.65 if material == "metal" else (0.30 if material == "lacquer" else 0.14)
    spec = (ndoth ** spec_pow) * spec_str

    ambient = np.array([0.14, 0.17, 0.30], dtype=np.float32) if material != "lacquer" else np.array([0.24, 0.16, 0.22], dtype=np.float32)
    # Scene-harmonized night/twilight lighting: avoids stark daytime-white cutout contrast!
    if material == "stone":
        key_col = np.array([0.84, 0.88, 1.00], dtype=np.float32)  # cool silver moonlight key
        albedo = albedo * np.array([0.84, 0.87, 0.96], dtype=np.float32)
    elif material == "metal":
        # True brushed-aerospace metallic environment reflection: twilight indigo sky above -> blazing fiery orange exhaust below!
        key_col = np.array([0.96, 0.96, 1.12], dtype=np.float32)
        albedo = albedo * np.array([0.78, 0.82, 0.94], dtype=np.float32)
        spec_pow = 24.0
        spec_str = 0.92
        spec = (ndoth ** spec_pow) * spec_str
        # Secondary chrome horizon reflection band wrapping around the curved cylinder
        env_sky_band = np.exp(-((nx_b + 0.38) / 0.22) ** 2) * (1.0 - t_y * 0.5)
        env_fire_band = np.exp(-((nx_b - 0.15) / 0.48) ** 2) * (t_y ** 1.45)
        shaded = albedo * (ambient[None, None, :] + key_col[None, None, :] * (ndotl[:, :, None] ** 1.15)) * tex_mod[:, :, None]
        shaded = shaded + np.array([255.0, 250.0, 240.0], dtype=np.float32)[None, None, :] * spec[:, :, None]
        shaded = shaded + np.array([150.0, 120.0, 210.0], dtype=np.float32)[None, None, :] * (env_sky_band[:, :, None] * 0.42)
        shaded = shaded + np.array([255.0, 148.0, 56.0], dtype=np.float32)[None, None, :] * (env_fire_band[:, :, None] * 0.85)
        shaded = shaded + np.array([132.0, 162.0, 224.0], dtype=np.float32)[None, None, :] * rim[:, :, None]
        if warm_bot_glow > 0.01:
            bot_fall = np.exp(-(1.0 - t_y) * 2.1) * float(warm_bot_glow) * (0.40 + 0.60 * nz)
            shaded = shaded + np.array([255.0, 162.0, 68.0], dtype=np.float32)[None, None, :] * bot_fall[:, :, None]
        patch = np.empty((bh, bw, 4), dtype=np.uint8)
        patch[:, :, :3] = np.clip(shaded, 0, 255).astype(np.uint8)
        patch[:, :, 3] = np.clip(in_cyl * 255.0, 0, 255).astype(np.uint8)
        layer.paste(Image.fromarray(patch, mode="RGBA"), (bx0, by0))
        return layer
    else:
        key_col = np.array([1.14, 1.02, 0.92], dtype=np.float32)  # warm dusk golden-rose key

    shaded = albedo * (ambient[None, None, :] + key_col[None, None, :] * (ndotl[:, :, None] ** 1.15)) * tex_mod[:, :, None]
    shaded = shaded + np.array([255.0, 248.0, 236.0], dtype=np.float32)[None, None, :] * spec[:, :, None]
    shaded = shaded + np.array([132.0, 162.0, 224.0], dtype=np.float32)[None, None, :] * rim[:, :, None]

    # Warm downward lantern spill (top) OR dramatic fiery rocket exhaust bounce wrapping up fuselage (bottom)!
    if warm_top_glow > 0.01:
        top_fall = np.exp(-t_y * 3.8) * float(warm_top_glow) * (0.42 + 0.58 * nz)
        shaded = shaded + np.array([255.0, 206.0, 112.0], dtype=np.float32)[None, None, :] * top_fall[:, :, None]
    if warm_bot_glow > 0.01:
        bot_fall = np.exp(-(1.0 - t_y) * 2.4) * float(warm_bot_glow) * (0.38 + 0.62 * nz)
        shaded = shaded + np.array([255.0, 146.0, 52.0], dtype=np.float32)[None, None, :] * bot_fall[:, :, None]

    patch = np.empty((bh, bw, 4), dtype=np.uint8)
    patch[:, :, :3] = np.clip(shaded, 0, 255).astype(np.uint8)
    patch[:, :, 3] = np.clip(in_cyl * 255.0, 0, 255).astype(np.uint8)
    layer.paste(Image.fromarray(patch, mode="RGBA"), (bx0, by0))
    return layer


def render_3d_ringed_planet(
    sw: int,
    sh: int,
    *,
    cx_pct: float = 18.0,
    cy_pct: float = 22.0,
    r_pct: float = 14.0,
    tilt_deg: float = -18.0,
    seed: int = 91,
) -> Image.Image:
    """
    Renders a photorealistic 3D Jupiter/Saturn gas giant with swirling turbulent equatorial
    cloud belts, storm eddies, true spherical directional lighting & deep crescent shadow,
    luminous atmospheric limb scattering, and translucent Cassini-division rings casting a
    subtle ring shadow across the sphere!
    """
    unit_r = min(sw, sh) / 100.0
    cx = (cx_pct / 100.0) * sw
    cy = (cy_pct / 100.0) * sh
    r_px = max(18.0, float(r_pct) * unit_r)
    rx_ring = r_px * 2.35
    bx0 = max(0, int(math.floor(cx - rx_ring * 1.15)))
    by0 = max(0, int(math.floor(cy - rx_ring * 0.90)))
    bx1 = min(sw, int(math.ceil(cx + rx_ring * 1.15)))
    by1 = min(sh, int(math.ceil(cy + rx_ring * 0.90)))
    layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    bw, bh = bx1 - bx0, by1 - by0
    if bw < 16 or bh < 16:
        return layer

    yy, xx = np.mgrid[by0:by1, bx0:bx1].astype(np.float32)
    dx = (xx - cx) / r_px
    dy = (yy - cy) / r_px
    tilt = math.radians(float(tilt_deg))
    ct, st = math.cos(tilt), math.sin(tilt)
    # Rotated planet-local coordinates (u along equator, v along polar axis)
    u = dx * ct + dy * st
    v = -dx * st + dy * ct

    # Ring plane projection (tilted elliptical disk in 3D space!)
    ring_y_scale = 0.28
    ring_r = np.sqrt(u * u + (v / ring_y_scale) ** 2)
    in_ring_band = (ring_r >= 1.30) & (ring_r <= 2.28)
    # Fine multi-ring Cassini divisions & optical density ripples
    ring_tex = (
        0.55
        + 0.25 * np.sin(ring_r * 38.0)
        + 0.20 * np.cos(ring_r * 74.0)
    )
    cassini = 1.0 - 0.85 * np.exp(-((ring_r - 1.84) / 0.045) ** 2)
    ring_edge = np.clip((ring_r - 1.30) * 14.0, 0.0, 1.0) * np.clip((2.28 - ring_r) * 10.0, 0.0, 1.0)
    ring_alpha = np.where(in_ring_band, np.clip(ring_tex * cassini * ring_edge * 0.78, 0.0, 0.85), 0.0)
    # Shadow of planet cast onto the rear-right portion of the rings!
    planet_shd_on_ring = np.where((u > 0.15) & (v < 0.08), np.clip(1.0 - np.exp(-((u - 0.85) ** 2 + (v + 0.10) ** 2) * 3.5), 0.18, 1.0), 1.0)
    ring_col_base = np.where(ring_r[:, :, None] > 1.84, np.array([185.0, 152.0, 168.0], dtype=np.float32), np.array([246.0, 214.0, 174.0], dtype=np.float32))
    ring_col = ring_col_base * (0.65 + 0.45 * ring_tex[:, :, None]) * planet_shd_on_ring[:, :, None]

    # 3D Sphere geometry & swirling turbulent gas-giant bands!
    r2 = dx * dx + dy * dy
    in_sphere = np.clip((1.0 - np.sqrt(np.maximum(0.0, r2))) * (r_px * 0.45), 0.0, 1.0)
    nz = np.sqrt(np.maximum(0.0, 1.0 - np.clip(r2, 0.0, 1.0)))
    # Latitude bands warped by 2D turbulent fBm atmospheric eddies!
    turb = _fbm_2d(bh, bw, octaves=4, base_sigma=(max(2.0, r_px * 0.06), max(4.0, r_px * 0.14)), seed=seed)
    lat = v + (turb - 0.5) * 0.22
    band1 = np.sin(lat * 15.0) * 0.5 + 0.5
    band2 = np.cos(lat * 29.0 + turb * 3.2) * 0.5 + 0.5
    # Rich Jupiter/Saturn cream, ochre, terracotta, and violet-slate cloud belts!
    c_cream = np.array([250.0, 218.0, 174.0], dtype=np.float32)
    c_ochre = np.array([212.0, 134.0, 92.0], dtype=np.float32)
    c_rust = np.array([148.0, 74.0, 76.0], dtype=np.float32)
    c_polar = np.array([104.0, 78.0, 124.0], dtype=np.float32)
    sphere_albedo = c_cream * (1.0 - band1[:, :, None]) + c_ochre * band1[:, :, None]
    sphere_albedo = sphere_albedo * (1.0 - band2[:, :, None] * 0.42) + c_rust * (band2[:, :, None] * 0.42)
    polar_mix = np.clip((np.abs(v) - 0.55) / 0.45, 0.0, 1.0)
    sphere_albedo = sphere_albedo * (1.0 - polar_mix[:, :, None] * 0.65) + c_polar * (polar_mix[:, :, None] * 0.65)

    # True 3D spherical lighting (sun from upper-left!) + crescent atmospheric scattering + ring shadow across equator!
    ndotl = np.clip((-dx) * 0.68 + (-dy) * 0.52 + nz * 0.52, 0.0, 1.0)
    ring_shadow_on_planet = 1.0 - 0.48 * np.exp(-((v - 0.14) / 0.09) ** 2) * (v > 0.0)
    amb_space = np.array([0.08, 0.07, 0.18], dtype=np.float32)
    lit_planet = sphere_albedo * (amb_space[None, None, :] + (ndotl[:, :, None] ** 0.85) * 1.15) * ring_shadow_on_planet[:, :, None]
    # Luminous atmospheric Rayleigh limb scattering glow on sunlit edge!
    limb = np.clip((1.0 - nz) ** 2.4, 0.0, 1.0) * np.clip(ndotl * 1.6, 0.0, 1.0)
    lit_planet = lit_planet + np.array([255.0, 224.0, 178.0], dtype=np.float32)[None, None, :] * (limb[:, :, None] * 0.55)

    # Composite strictly back-to-front: Back Ring (v < 0) -> 3D Sphere -> Front Ring (v >= 0)!
    back_r_a = np.where(v < 0.0, ring_alpha, 0.0)
    front_r_a = np.where(v >= 0.0, ring_alpha, 0.0)

    out_rgb = ring_col * back_r_a[:, :, None]
    out_a = back_r_a.copy()
    # Over with sphere
    out_rgb = lit_planet * in_sphere[:, :, None] + out_rgb * (1.0 - in_sphere[:, :, None])
    out_a = in_sphere + out_a * (1.0 - in_sphere)
    # Over with front ring
    out_rgb = ring_col * front_r_a[:, :, None] + out_rgb * (1.0 - front_r_a[:, :, None])
    out_a = front_r_a + out_a * (1.0 - front_r_a)

    patch = np.empty((bh, bw, 4), dtype=np.uint8)
    patch[:, :, :3] = np.clip(out_rgb, 0, 255).astype(np.uint8)
    patch[:, :, 3] = np.clip(out_a * 255.0, 0, 255).astype(np.uint8)
    layer.paste(Image.fromarray(patch, mode="RGBA"), (bx0, by0))
    return layer


def render_solar_corona(
    sw: int,
    sh: int,
    *,
    cx_pct: float = 63.0,
    cy_pct: float = 26.0,
    r_pct: float = 7.6,
    glow_r_pct: float = 34.0,
    sun_rgb: tuple[int, int, int] = (255, 212, 118),
    opacity: float = 0.85,
) -> Image.Image:
    """
    Renders a continuous photographic solar corona: incandescent white-gold core melting
    seamlessly through golden-amber limb glow into wide atmospheric sunset scattering
    (ZERO hard circular clip-art cutout edge!).
    """
    unit_r = min(sw, sh) / 100.0
    cx = (cx_pct / 100.0) * sw
    cy = (cy_pct / 100.0) * sh
    r_core = max(10.0, float(r_pct) * unit_r)
    r_halo = max(r_core * 2.5, float(glow_r_pct) * unit_r)

    bx0 = max(0, int(math.floor(cx - r_halo * 1.15)))
    by0 = max(0, int(math.floor(cy - r_halo * 1.15)))
    bx1 = min(sw, int(math.ceil(cx + r_halo * 1.15)))
    by1 = min(sh, int(math.ceil(cy + r_halo * 1.15)))
    layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    bw, bh = bx1 - bx0, by1 - by0
    if bw < 8 or bh < 8:
        return layer

    yy, xx = np.mgrid[by0:by1, bx0:bx1].astype(np.float32)
    dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
    # Soft feathered photosphere disc (melts smoothly into corona instead of razor circle!)
    disc = 1.0 / (1.0 + np.exp((dist - r_core * 0.92) / max(3.5, r_core * 0.16)))
    inner_corona = np.exp(-((dist / max(8.0, r_core * 1.85)) ** 1.35)) * 0.82
    outer_scatter = np.clip(1.0 - dist / r_halo, 0.0, 1.0) ** 2.1 * float(opacity) * 0.65

    alpha_f = np.clip(np.maximum(disc * 0.98, np.maximum(inner_corona, outer_scatter)), 0.0, 1.0)
    # Color shifts smoothly from pure incandescent white core -> golden yellow -> warm peach-amber outer halo!
    core_w = np.clip(1.0 - dist / (r_core * 1.15), 0.0, 1.0) ** 1.2
    mid_w = np.clip(1.0 - dist / (r_core * 2.6), 0.0, 1.0)
    c_white = np.array([255.0, 253.0, 240.0], dtype=np.float32)
    c_sun = np.array(sun_rgb, dtype=np.float32)
    c_amber = np.array([255.0, 146.0, 74.0], dtype=np.float32)

    col = c_amber[None, None, :] * (1.0 - mid_w[:, :, None]) + c_sun[None, None, :] * mid_w[:, :, None]
    col = col * (1.0 - core_w[:, :, None]) + c_white[None, None, :] * core_w[:, :, None]

    patch = np.empty((bh, bw, 4), dtype=np.uint8)
    patch[:, :, :3] = np.clip(col, 0, 255).astype(np.uint8)
    patch[:, :, 3] = np.clip(alpha_f * 255.0, 0, 255).astype(np.uint8)
    layer.paste(Image.fromarray(patch, mode="RGBA"), (bx0, by0))
    return layer


def apply_masterwork_painting_finish(img: Image.Image) -> Image.Image:
    """
    Gallery-grade fine-art finishing pass:
    - Dual-scale optical atmospheric bloom & light-wrap (bleeds bright sun/lantern/flame glow
      softly across adjacent dark silhouettes so hero subjects sit organically in the air!)
    - Subtle tactile gouache/oil impasto edge relief & fine painterly brush grain
    - Filmic warm-highlight / luminous-shadow contrast curve + subtle framing vignette
    """
    width, height = img.size
    arr = np.asarray(img, dtype=np.float32)
    lum = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]

    # 1. Dual-scale photographic bloom + light-wrap around luminous sources
    bright_hi = np.clip((lum - 195.0) / 60.0, 0.0, 1.0)[:, :, None]
    if float(bright_hi.max()) > 0.05:
        b_tight = gaussian_filter(arr * bright_hi, sigma=(max(4.0, height / 75.0), max(4.0, height / 75.0), 0.0))
        b_wide = gaussian_filter(arr * bright_hi, sigma=(max(14.0, height / 24.0), max(14.0, height / 24.0), 0.0))
        arr = arr + b_tight * 0.34 + b_wide * 0.24

    # 2. Subtle directional painterly impasto texture (tactile canvas brushwork without muddying sky!)
    rng_np = np.random.default_rng(42)
    raw_n = rng_np.normal(0.0, 1.0, size=(height, width)).astype(np.float32)
    brush_h = gaussian_filter(raw_n, sigma=(1.0, 5.5))
    brush_d = gaussian_filter(rng_np.normal(0.0, 1.0, size=(height, width)).astype(np.float32), sigma=(2.6, 2.6))
    brush_field = brush_h * 0.62 + brush_d * 0.38
    brush_field = brush_field / (float(np.std(brush_field)) + 1e-5)
    mid_weight = np.clip(1.0 - np.abs(lum - 110.0) / 140.0, 0.14, 0.85)
    arr = arr + (brush_field * mid_weight * 2.4)[:, :, None]

    # 3. Gentle filmic S-curve + warm-highlight / cool-twilight shadow depth harmony
    norm = np.clip(arr / 255.0, 0.0, 1.0)
    s_curve = norm * norm * (3.0 - 2.0 * norm)
    norm = norm * 0.78 + s_curve * 0.22
    # Subtle warm highlight lift + cool shadow depth
    hi_w = np.clip((norm.mean(axis=2, keepdims=True) - 0.55) / 0.45, 0.0, 1.0)
    sh_w = np.clip((0.35 - norm.mean(axis=2, keepdims=True)) / 0.35, 0.0, 1.0)
    norm = norm + hi_w * np.array([0.025, 0.012, -0.008], dtype=np.float32) + sh_w * np.array([-0.006, 0.002, 0.018], dtype=np.float32)
    arr = np.clip(norm * 255.0, 0.0, 255.0)

    # 4. Soft edge vignette focusing the viewer on the hero composition
    vx = np.linspace(-1.0, 1.0, width, dtype=np.float32)[None, :]
    vy = np.linspace(-1.0, 1.0, height, dtype=np.float32)[:, None]
    vign = 1.0 - 0.16 * np.clip((vx * vx * 0.72 + vy * vy) - 0.32, 0.0, 1.25)
    arr = arr * vign[:, :, None]

    # 5. Whisper-fine canvas linen grain
    grain = rng_np.normal(0.0, 1.5, size=(height, width, 1)).astype(np.float32)
    arr = np.clip(arr + grain, 0.0, 255.0).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB")


def render_milky_way_starfield(
    sw: int,
    sh: int,
    *,
    y_max_pct: float = 56.0,
    count: int = 160,
    nebula_strength: float = 0.28,
    seed: int = 9,
) -> Image.Image:
    """
    Renders a realistic deep-night celestial sky with a subtle diagonal Milky Way dust/nebula
    band and clustered multi-temperature pinpoint stars (blue-white, warm gold, soft cyan) —
    ZERO uniform polka-dot grids!
    """
    ym = max(16, min(sh, int(round((y_max_pct / 100.0) * sh))))
    layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    yy, xx = np.mgrid[0:ym, 0:sw].astype(np.float32)
    xn = xx / float(sw)
    yn = yy / float(ym)

    # Diagonal Milky Way faint luminous nebula ribbon sweeping from lower-left to upper-right
    diag_dist = np.abs((yn - 0.78) + (xn - 0.15) * 0.85)
    band = np.exp(-((diag_dist / 0.24) ** 2)) * np.clip(1.0 - yn * 0.75, 0.15, 1.0)
    neb = _fbm_2d(ym, sw, octaves=4, base_sigma=(max(8.0, ym * 0.12), max(12.0, sw * 0.08)), seed=seed + 3)
    neb_alpha = np.clip(band * (0.45 + 0.95 * neb) * float(nebula_strength), 0.0, 0.52)

    patch = np.zeros((ym, sw, 4), dtype=np.float32)
    # Subtle dusty cosmic sapphire-violet-cream Milky Way tint
    patch[:, :, 0] = 152.0 + 68.0 * neb
    patch[:, :, 1] = 176.0 + 52.0 * neb
    patch[:, :, 2] = 235.0 + 20.0 * neb
    patch[:, :, 3] = neb_alpha * 255.0

    # Clustered natural pinpoint stars (varying brightness power-law + star temperatures!)
    rng = np.random.default_rng(int(seed))
    n_stars = max(40, min(int(count), 320))
    star_colors = [
        (255, 250, 240),  # warm white
        (210, 232, 255),  # blue-white O/B star
        (255, 232, 196),  # golden K star
        (235, 244, 255),  # crisp white
    ]
    for i in range(n_stars):
        # 55% of stars cluster loosely along the Milky Way band, 45% scattered across sky
        if i < int(n_stars * 0.55):
            sx = float(rng.uniform(0.02, 0.98))
            sy_center = 0.78 - (sx - 0.15) * 0.85
            sy = float(np.clip(sy_center + rng.normal(0.0, 0.16), 0.02, 0.96))
        else:
            sx = float(rng.uniform(0.02, 0.98))
            sy = float(rng.uniform(0.02, 0.95))
        px = int(round(sx * (sw - 1)))
        py = int(round(sy * (ym - 1)))
        # Power-law magnitude distribution: mostly crisp tiny 1-2px pinpoints, few bright stars with soft cross-glint!
        mag = float(rng.random() ** 2.8)
        rad = 1.1 + mag * 3.4
        bright = 0.35 + mag * 0.65
        scol = star_colors[i % len(star_colors)]
        r_i = int(math.ceil(rad * 2.2))
        y0, y1 = max(0, py - r_i), min(ym, py + r_i + 1)
        x0, x1 = max(0, px - r_i), min(sw, px + r_i + 1)
        dy_s = np.arange(y0, y1, dtype=np.float32)[:, None] - py
        dx_s = np.arange(x0, x1, dtype=np.float32)[None, :] - px
        d2 = (dx_s * dx_s + dy_s * dy_s) / max(0.6, rad * rad)
        g = np.exp(-d2 * 1.8) * bright
        for ch in range(3):
            patch[y0:y1, x0:x1, ch] = np.maximum(patch[y0:y1, x0:x1, ch], scol[ch] * g + patch[y0:y1, x0:x1, ch] * (1.0 - g))
        patch[y0:y1, x0:x1, 3] = np.clip(patch[y0:y1, x0:x1, 3] + g * 255.0, 0.0, 255.0)

    layer.paste(Image.fromarray(np.clip(patch, 0, 255).astype(np.uint8), mode="RGBA"), (0, 0))
    return layer


def apply_fresnel_water_reflection(
    canvas: Image.Image,
    horizon_y_pct: float,
    y_bottom_pct: float,
    *,
    opacity: float = 0.68,
    tint_rgb: tuple[int, int, int] = (14, 34, 62),
    ripple_amp: float = 5.5,
    glint_cx_pct: float | None = None,
    glint_rgb: tuple[int, int, int] = (255, 224, 152),
    glint_strength: float = 0.0,
) -> Image.Image:
    """
    True 2D perspective wave-normal water shader:
    - Computes a physically plausible perspective wave heightfield (fine micro-ripples near horizon,
      broad rolling swells toward foreground)
    - Refracts the inverted sky/mountain/structure reflection per-pixel in BOTH X and Y!
    - Adds realistic Fresnel wave-crest shading and optional shimmering sun/moon glitter path!
    """
    sw, sh = canvas.size
    hy = max(10, min(sh - 10, int(round((horizon_y_pct / 100.0) * sh))))
    yb = max(hy + 4, min(sh, int(round((y_bottom_pct / 100.0) * sh))))
    ref_h = yb - hy
    src_h = min(hy, ref_h)
    if src_h < 6:
        return canvas

    arr = np.asarray(canvas, dtype=np.float32)
    src = arr[hy - src_h : hy, :, :3][::-1].copy()
    if src.shape[0] != ref_h:
        src_img = Image.fromarray(src.astype(np.uint8), mode="RGB").resize((sw, ref_h), Image.Resampling.BILINEAR)
        src = np.asarray(src_img, dtype=np.float32)

    # Perspective depth coordinate t in [0 (horizon) .. 1 (foreground)]
    t_y = np.linspace(0.0, 1.0, ref_h, dtype=np.float32)[:, None]
    x_n = np.linspace(0.0, 1.0, sw, dtype=np.float32)[None, :]
    # Perspective foreshortened wave coordinate (non-linear spacing!)
    z_persp = (t_y + 0.04) ** 0.45
    rng = np.random.default_rng(108)
    raw_w = rng.normal(0.0, 1.0, size=(ref_h, sw)).astype(np.float32)
    w_noise = gaussian_filter(raw_w, sigma=(1.8, 18.0))
    w_noise = w_noise / (float(np.std(w_noise)) + 1e-6)

    wave_h = (
        np.sin(z_persp * 185.0 + x_n * 19.0 + w_noise * 1.4) * 0.55
        + np.sin(z_persp * 340.0 - x_n * 33.0) * 0.25
        + w_noise * 0.45
    )
    dwy, dwx = np.gradient(wave_h)

    # Per-pixel organic 2D reflection distortion (stronger toward foreground)
    amp_px = float(ripple_amp) * (sw / 1200.0) * (0.20 + 1.45 * t_y)
    yy, xx = np.meshgrid(np.arange(ref_h, dtype=np.float32), np.arange(sw, dtype=np.float32), indexing="ij")
    sample_x = np.clip(xx + dwx * amp_px * 12.0, 0.0, sw - 1.0)
    sample_y = np.clip(yy + dwy * amp_px * 3.8, 0.0, ref_h - 1.0)

    refl = np.empty_like(src)
    for ch in range(3):
        refl[:, :, ch] = map_coordinates(src[:, :, ch], [sample_y, sample_x], order=1, mode="nearest")

    # Subtle Fresnel reflection factor (higher reflectivity near grazing horizon, deeper water tint near foreground)
    fresnel = np.clip(0.84 - 0.34 * (t_y ** 0.75), 0.35, 0.88)
    tint = np.array(tint_rgb, dtype=np.float32)[None, None, :]
    # Subtle wave-slope normal brightening/darkening across entire surface
    slope_mod = 1.0 + np.clip(dwy * 0.45, -0.22, 0.25) * (0.35 + 0.65 * t_y)
    blended = (refl * fresnel[:, :, None] + tint * (1.0 - fresnel[:, :, None])) * slope_mod[:, :, None]

    # Optional physically plausible sparkling Fresnel glitter path under sun/moon + subtle ambient wave glints across whole sea!
    if glint_cx_pct is not None and glint_strength > 0.01:
        gx_c = float(glint_cx_pct) / 100.0
        half_span = 0.055 + 0.16 * (t_y ** 0.85)
        lateral = np.exp(-0.5 * ((x_n - gx_c) / half_span) ** 2)
        crest_glint = np.clip((dwy * 1.45 + 0.14), 0.0, 1.0) ** 3.0
        ambient_glint = np.clip((dwy * 1.2 + 0.06), 0.0, 1.0) ** 4.2 * 0.24
        sparkle = (lateral * crest_glint + ambient_glint) * float(glint_strength) * (1.15 - 0.30 * t_y)
        g_col = np.array(glint_rgb, dtype=np.float32)[None, None, :]
        blended = blended + g_col * sparkle[:, :, None] * 1.42

    alpha_band = np.clip(float(opacity) * (1.0 - 0.18 * t_y), 0.15, 0.96)[:, :, None]
    dest = arr[hy:yb, :, :3]
    arr[hy:yb, :, :3] = dest * (1.0 - alpha_band) + blended * alpha_band
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGBA")
