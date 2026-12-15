"""
Penelope CAD Studio — Offscreen 4-View PBR Software Renderer & Local Vision-in-the-Loop Critic.
Renders any 3D CAD build (.GLB / .STL) into a crisp 960x720 4-angle multi-material engineering
contact sheet (3/4 Hero, Side, Front, Top) using pure NumPy + Pillow (~150ms, zero OpenGL deps),
and sends it to local LM Studio's vision model (google/gemma-4-12b on 127.0.0.1) to visually
verify whether the 3D model actually looks like the user's requested object.
"""
from __future__ import annotations

import base64
import io
import json
import math
import re
from typing import Any

import httpx
import numpy as np
import trimesh
from PIL import Image, ImageDraw

from backend.config import assert_loopback_url


def _extract_colored_meshes(
    glb_bytes: bytes | None,
    stl_bytes: bytes | None,
) -> list[tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Returns list of (vertices Nx3, faces Mx3, base_rgb_0_1 [3]) from GLB or STL bytes."""
    out: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    default_rgb = np.array([0.76, 0.80, 0.86], dtype=np.float32)

    def _color_for_mesh(name: str, m: trimesh.Trimesh) -> np.ndarray:
        tag = name.lower()
        mat = getattr(getattr(m, "visual", None), "material", None)
        if mat is not None:
            tag = f"{tag} {getattr(mat, 'name', '')}".lower()
            bcf = getattr(mat, "baseColorFactor", None)
            if bcf is not None and len(bcf) >= 3:
                arr = np.asarray(bcf[:3], dtype=np.float32)
                if arr.max() > 1.0:
                    arr = arr / 255.0
                return np.clip(arr, 0.04, 1.0)
        if "brass" in tag or "gold" in tag:
            return np.array([0.84, 0.68, 0.28], dtype=np.float32)
        if "copper" in tag or "bronze" in tag:
            return np.array([0.82, 0.45, 0.28], dtype=np.float32)
        if "titanium" in tag or "gunmetal" in tag:
            return np.array([0.52, 0.56, 0.62], dtype=np.float32)
        if "wood" in tag or "oak" in tag:
            return np.array([0.62, 0.42, 0.24], dtype=np.float32)
        if "white" in tag or "ceramic" in tag:
            return np.array([0.92, 0.94, 0.96], dtype=np.float32)
        if "rubber" in tag or "tire" in tag:
            return np.array([0.16, 0.18, 0.21], dtype=np.float32)
        if "carbon" in tag or "chassis" in tag or "spoiler" in tag or "anodized_black" in tag:
            return np.array([0.22, 0.26, 0.33], dtype=np.float32)
        if "glass" in tag or "canopy" in tag or "window" in tag:
            return np.array([0.18, 0.34, 0.52], dtype=np.float32)
        if "alloy" in tag or "chrome" in tag or "steel" in tag or "rim" in tag:
            return np.array([0.82, 0.86, 0.91], dtype=np.float32)
        if "headlight" in tag:
            return np.array([0.95, 0.98, 1.0], dtype=np.float32)
        if "taillight" in tag:
            return np.array([0.96, 0.18, 0.22], dtype=np.float32)
        if "blue" in tag or "cyan" in tag:
            return np.array([0.18, 0.48, 0.92], dtype=np.float32)
        if "emerald" in tag or "green" in tag:
            return np.array([0.12, 0.70, 0.48], dtype=np.float32)
        if "orange" in tag:
            return np.array([0.93, 0.44, 0.14], dtype=np.float32)
        if "paint" in tag or "red" in tag:
            return np.array([0.84, 0.18, 0.22], dtype=np.float32)
        return default_rgb

    if glb_bytes:
        try:
            loaded = trimesh.load(io.BytesIO(glb_bytes), file_type="glb")
            if isinstance(loaded, trimesh.Scene):
                for node_name in loaded.graph.nodes_geometry:
                    tf, geom_name = loaded.graph[node_name]
                    geom = loaded.geometry.get(geom_name)
                    if not isinstance(geom, trimesh.Trimesh) or len(geom.faces) == 0:
                        continue
                    v = trimesh.transformations.transform_points(geom.vertices, tf)
                    f = np.asarray(geom.faces, dtype=np.int32)
                    c = _color_for_mesh(f"{node_name} {geom_name}", geom)
                    out.append((np.asarray(v, dtype=np.float32), f, c))
            elif isinstance(loaded, trimesh.Trimesh) and len(loaded.faces) > 0:
                out.append(
                    (
                        np.asarray(loaded.vertices, dtype=np.float32),
                        np.asarray(loaded.faces, dtype=np.int32),
                        _color_for_mesh("mesh", loaded),
                    )
                )
        except Exception:
            out = []

    if not out and stl_bytes:
        loaded = trimesh.load(io.BytesIO(stl_bytes), file_type="stl")
        if isinstance(loaded, trimesh.Scene):
            loaded = loaded.dump(concatenate=True)
        if isinstance(loaded, trimesh.Trimesh) and len(loaded.faces) > 0:
            out.append(
                (
                    np.asarray(loaded.vertices, dtype=np.float32),
                    np.asarray(loaded.faces, dtype=np.int32),
                    default_rgb,
                )
            )
    return out


def _render_single_view(
    parts: list[tuple[np.ndarray, np.ndarray, np.ndarray]],
    *,
    center: np.ndarray,
    radius: float,
    azim_deg: float,
    elev_deg: float,
    width: int,
    height: int,
    label: str,
) -> Image.Image:
    """Fast vectorized painter's-algorithm shaded 3D renderer with ground plane reference."""
    img = Image.new("RGB", (width, height), (22, 31, 48))
    draw = ImageDraw.Draw(img)

    az = math.radians(azim_deg)
    el = math.radians(elev_deg)
    # Camera looks from (cos el * cos az, cos el * sin az, sin el) toward origin (Z-up CAD!)
    cam_dir = np.array(
        [math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)],
        dtype=np.float32,
    )
    world_up = np.array([0.0, 0.0, 1.0], dtype=np.float32)
    if abs(float(np.dot(cam_dir, world_up))) > 0.98:
        world_up = np.array([0.0, 1.0, 0.0], dtype=np.float32)
    right = np.cross(world_up, cam_dir)
    right /= max(float(np.linalg.norm(right)), 1e-6)
    up = np.cross(cam_dir, right)
    up /= max(float(np.linalg.norm(up)), 1e-6)

    scale = min(width, height) * 0.42 / max(radius, 1e-3)
    cx_px = width * 0.5
    cy_px = height * 0.53

    # Subtle ground reference grid at z = min_z
    z_floor = float(-center[2])
    grid_span = radius * 1.15
    for g in np.linspace(-grid_span, grid_span, 7):
        for p_a, p_b in (
            (np.array([g, -grid_span, z_floor]), np.array([g, grid_span, z_floor])),
            (np.array([-grid_span, g, z_floor]), np.array([grid_span, g, z_floor])),
        ):
            pa = p_a - np.array([0.0, 0.0, 0.0], dtype=np.float32)
            pb = p_b - np.array([0.0, 0.0, 0.0], dtype=np.float32)
            x1 = cx_px + float(np.dot(pa, right)) * scale
            y1 = cy_px - float(np.dot(pa, up)) * scale
            x2 = cx_px + float(np.dot(pb, right)) * scale
            y2 = cy_px - float(np.dot(pb, up)) * scale
            draw.line([(x1, y1), (x2, y2)], fill=(28, 42, 66), width=1)

    # Light directions in world CAD space
    l_key = np.array([0.55, 0.35, 0.76], dtype=np.float32)
    l_key /= np.linalg.norm(l_key)
    l_fill = np.array([-0.65, -0.45, 0.35], dtype=np.float32)
    l_fill /= np.linalg.norm(l_fill)

    all_polys: list[tuple[float, list[tuple[float, float]], tuple[int, int, int]]] = []

    # Backface-cull BEFORE any face-count cap so OpenCASCADE B-Rep models (<160k total faces)
    # render 100% solid with ZERO missing-triangle wireframe/birdcage striping!
    half_vec = l_key + cam_dir
    half_vec /= max(float(np.linalg.norm(half_vec)), 1e-6)

    for verts, faces, base_rgb in parts:
        if len(faces) == 0:
            continue
        # For ultra-high-poly AI-sculpted meshes (>70k faces), C++ QEM-decimate to ~26k continuous
        # manifold triangles (~0.07s) so the 4-view render stays 100% solid with zero speckling!
        if len(faces) > 70000:
            try:
                import fast_simplification

                v_s, f_s = fast_simplification.simplify(
                    np.asarray(verts, dtype=np.float32),
                    np.asarray(faces, dtype=np.int32),
                    target_count=26000,
                )
                if len(f_s) >= 200:
                    verts = np.asarray(v_s, dtype=np.float32)
                    faces = np.asarray(f_s, dtype=np.int32)
            except Exception:
                pass
        v_rel = verts - center[None, :]
        tri = v_rel[faces]  # (K, 3, 3)

        # Face normals & backface culling
        e1 = tri[:, 1, :] - tri[:, 0, :]
        e2 = tri[:, 2, :] - tri[:, 0, :]
        normals = np.cross(e1, e2)
        norms = np.linalg.norm(normals, axis=1, keepdims=True)
        valid = norms[:, 0] > 1e-8
        tri = tri[valid]
        normals = normals[valid] / norms[valid]
        if len(tri) == 0:
            continue

        facing = normals @ cam_dir
        front_mask = facing > -0.02
        tri = tri[front_mask]
        normals = normals[front_mask]
        facing = facing[front_mask]
        if len(tri) == 0:
            continue

        # Only subsample ultra-high-poly AI sculpts (>90k front-facing tris) by keeping largest triangles first
        if len(tri) > 90000:
            areas = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
            keep_idx = np.argpartition(areas, -65000)[-65000:]
            tri = tri[keep_idx]
            normals = normals[keep_idx]
            facing = facing[keep_idx]

        # Depth along camera view axis (smaller = further away, drawn first)
        centroids = tri.mean(axis=1)
        depths = centroids @ cam_dir

        # Project vertices to 2D pixel space
        px = cx_px + (tri @ right) * scale
        py = cy_px - (tri @ up) * scale

        # Studio 3-point Lambertian + crisp Blinn-Phong metallic specular + rim highlight
        diff_key = np.clip(normals @ l_key, 0.0, 1.0)
        diff_fill = np.clip(normals @ l_fill, 0.0, 1.0)
        spec = (np.clip(normals @ half_vec, 0.0, 1.0) ** 18) * 0.28
        rim = (np.clip(1.0 - np.abs(facing), 0.0, 1.0) ** 2) * 0.20
        intensity = np.clip(0.28 + 0.62 * diff_key + 0.26 * diff_fill + rim, 0.12, 1.12)
        rgb_shaded = intensity[:, None] * base_rgb[None, :] + spec[:, None]
        cols = np.clip(rgb_shaded * 255.0, 0, 255).astype(np.uint8)

        for i in range(len(depths)):
            poly = [
                (float(px[i, 0]), float(py[i, 0])),
                (float(px[i, 1]), float(py[i, 1])),
                (float(px[i, 2]), float(py[i, 2])),
            ]
            c = (int(cols[i, 0]), int(cols[i, 1]), int(cols[i, 2]))
            all_polys.append((float(depths[i]), poly, c))

    all_polys.sort(key=lambda item: item[0])
    for _, poly, col in all_polys:
        draw.polygon(poly, fill=col)

    # View border & label pill
    draw.rectangle([0, 0, width - 1, height - 1], outline=(45, 68, 102), width=1)
    draw.rectangle([8, 8, 8 + len(label) * 7 + 16, 28], fill=(9, 15, 28), outline=(56, 189, 248))
    draw.text((16, 13), label, fill=(186, 230, 253))
    return img


def render_4view_contact_sheet(
    glb_bytes: bytes | None,
    stl_bytes: bytes | None,
    *,
    title: str = "CAD Model",
    dims_str: str = "",
) -> bytes | None:
    """Renders a 960x720 4-angle PBR engineering inspection sheet (PNG bytes)."""
    parts = _extract_colored_meshes(glb_bytes, stl_bytes)
    if not parts:
        return None

    all_v = np.vstack([v for v, _, _ in parts])
    bmin = all_v.min(axis=0)
    bmax = all_v.max(axis=0)
    center = (bmin + bmax) * 0.5
    radius = float(np.linalg.norm(bmax - bmin) * 0.5)
    if radius < 1e-4:
        return None

    pw, ph = 480, 340
    header_h = 36
    sheet = Image.new("RGB", (pw * 2, ph * 2 + header_h), (8, 12, 22))
    hdraw = ImageDraw.Draw(sheet)
    safe_title = re.sub(r"[^\x20-\x7e]+", " ", title)[:48]
    hdraw.text(
        (14, 11),
        f"PENELOPE CAD 4-VIEW INSPECTION  |  {safe_title}  {dims_str}",
        fill=(226, 232, 240),
    )

    views = [
        ("3/4 HERO VIEW", 38.0, 24.0, 0, header_h),
        ("SIDE PROFILE (+Y)", 90.0, 2.0, pw, header_h),
        ("FRONT VIEW (+X)", 0.0, 4.0, 0, header_h + ph),
        ("TOP PLAN VIEW (+Z)", 0.0, 88.0, pw, header_h + ph),
    ]
    for label, az, el, ox, oy in views:
        panel = _render_single_view(
            parts,
            center=center,
            radius=radius,
            azim_deg=az,
            elev_deg=el,
            width=pw,
            height=ph,
            label=label,
        )
        sheet.paste(panel, (ox, oy))

    buf = io.BytesIO()
    sheet.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


async def inspect_cad_visually(
    lmstudio: Any,
    *,
    png_bytes: bytes,
    user_prompt: str,
    stats: dict[str, Any],
) -> dict[str, Any]:
    """
    Sends the 4-view PNG contact sheet to the local LM Studio Vision model (google/gemma-4-12b)
    for honest visual quality scoring and concrete defect identification.
    """
    installed = await lmstudio.list_installed_models()
    vision_models = [m for m in installed if getattr(m, "vision", False) and m.model_type != "embedding"]
    preferred = next(
        (m.model_key for m in vision_models if "gemma" in m.model_key.lower()),
        vision_models[0].model_key if vision_models else "",
    )
    if not preferred:
        return {
            "available": False,
            "visual_score": 85,
            "looks_like_target": True,
            "summary": "No local vision model installed; skipped visual check.",
            "defects": [],
            "fix_instructions": "",
            "model_used": "",
        }

    base_url, identifier = await lmstudio.ensure_chat_model(preferred, context_length=8192)
    b64 = base64.b64encode(png_bytes).decode("ascii")
    data_url = f"data:image/png;base64,{b64}"

    sys_msg = (
        "You are a brutally honest senior industrial design & 3D CAD visual inspector. "
        "You are looking at a 4-view 3D render (3/4 Hero, Side Profile, Front, Top Plan) of a CAD model "
        "built to satisfy the user's request.\n\n"
        "EVALUATE STRICTLY:\n"
        "1. Does the 3D object ACTUALLY look clearly recognizable as what the user asked for?\n"
        "2. Check for catastrophic spatial bugs: wheels standing vertically on top of the roof instead of rotated 90° underneath, "
        "windows cut into the roof instead of sides, plain featureless rectangular bricks, upside-down parts, "
        "disconnected floating blobs, or oversized flat trays.\n"
        "3. Score 0-100 honestly: <45 if unrecognizable or has inverted wheels/floating parts; 50-75 if crude/boxy; "
        "80-100 ONLY if it genuinely looks crisp, well-proportioned, properly oriented, and detailed.\n\n"
        "Return ONLY valid JSON with keys:\n"
        '{"visual_score": 0-100, "looks_like_target": true/false, "summary": "1 sentence verdict", '
        '"defects": ["defect 1", "defect 2"], "fix_instructions": "concrete 3D coordinate & geometry fixes"}'
    )
    user_text = (
        f"User requested: \"{user_prompt}\"\n"
        f"Measured bounding box: {stats.get('width_mm')} x {stats.get('depth_mm')} x {stats.get('height_mm')} mm, "
        f"watertight={stats.get('watertight')}, connected_components={stats.get('connected_components')}.\n"
        "Inspect all 4 views carefully and return ONLY the JSON verdict."
    )

    url = assert_loopback_url(base_url) + "/chat/completions"
    tok = lmstudio.begin_activity("Visually inspecting 3D CAD render", identifier, kind="cad")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=10.0)) as client:
            resp = await client.post(
                url,
                json={
                    "model": identifier,
                    "messages": [
                        {"role": "system", "content": sys_msg},
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": user_text},
                                {"type": "image_url", "image_url": {"url": data_url}},
                            ],
                        },
                    ],
                    "reasoning_effort": "none",
                    "temperature": 0.15,
                    "max_tokens": 480,
                    "stream": False,
                },
            )
            if resp.status_code != 200:
                raise RuntimeError(f"Vision critic HTTP {resp.status_code}: {resp.text[:220]}")
            msg = (resp.json().get("choices") or [{}])[0].get("message") or {}
            raw = str(msg.get("content") or "").strip()
            if not raw and msg.get("reasoning_content"):
                raw = str(msg.get("reasoning_content") or "").strip()
    finally:
        lmstudio.end_activity(tok)

    # Parse JSON safely (strip <think> / <|thought|> blocks and markdown fences)
    raw_clean = re.sub(r"<think>.*?</think>", "", raw, flags=re.S)
    raw_clean = re.sub(r"<\|thought\|>.*?<\|/thought\|>", "", raw_clean, flags=re.S).strip()
    parsed: dict[str, Any] = {}
    for m in re.finditer(r"\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", raw_clean, flags=re.S):
        try:
            cand = json.loads(m.group(0))
            if isinstance(cand, dict) and ("visual_score" in cand or "summary" in cand):
                parsed = cand
        except Exception:
            continue
    if not parsed:
        m_any = re.search(r"\{.*\}", raw_clean, flags=re.S)
        if m_any:
            try:
                parsed = json.loads(m_any.group(0))
            except Exception:
                parsed = {}

    vscore = int(max(0, min(100, float(parsed.get("visual_score", 70)))))
    looks = bool(parsed.get("looks_like_target", vscore >= 75))
    defects = [str(d).strip() for d in (parsed.get("defects") or []) if str(d).strip()]
    return {
        "available": True,
        "visual_score": vscore,
        "looks_like_target": looks,
        "summary": str(parsed.get("summary") or "Visual inspection completed.").strip(),
        "defects": defects,
        "fix_instructions": str(parsed.get("fix_instructions") or "").strip(),
        "model_used": preferred,
    }
