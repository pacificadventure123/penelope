"""
Penelope CAD Studio — Model Car Iterative Quality & Accuracy Simulation Harness.
Runs end-to-end against Penelope's live local server (http://127.0.0.1:8790),
asks CAD Studio to generate a model sports car via local LM Studio, and grades
the resulting STL/GLB/DXF/SVG geometry + Three.js preview renderer on a strict
100-point engineering & appearance rubric.
"""
from __future__ import annotations

import argparse
import io
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import trimesh

ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT / "data" / "sim_reports"
BASE_URL = "http://127.0.0.1:8790"

MODEL_CAR_PROMPT = (
    "Design a realistic 140mm scale model sports car with a sculpted aerodynamic body, "
    "curved hood and fenders, recessed wheel wells, 4 detailed wheels with rims and tires "
    "mounted on axles, a sloped cabin greenhouse with windshield and side windows, "
    "front headlights, rear taillights, front grille, side mirrors, and a rear spoiler."
)


def _compute_symmetry_score(mesh: trimesh.Trimesh) -> tuple[float, float]:
    """
    Measures bilateral symmetry across the car's lateral axis (smaller horizontal axis).
    Returns (score_out_of_10, mean_asymmetry_ratio).
    """
    ext = mesh.extents
    # Car length is along the longer horizontal axis (X or Y); lateral is the shorter one
    lat_axis = 1 if ext[0] >= ext[1] else 0
    lat_span = max(float(ext[lat_axis]), 1e-3)

    pts, _ = trimesh.sample.sample_surface(mesh, 1200)
    center = (mesh.bounds[0] + mesh.bounds[1]) / 2.0
    pts_c = pts - center
    mirrored = pts_c.copy()
    mirrored[:, lat_axis] = -mirrored[:, lat_axis]

    # Nearest neighbor distance from mirrored points to original surface sample
    # Vectorized in chunks to stay fast and dependency-free
    dists = np.empty(len(mirrored), dtype=np.float64)
    chunk = 200
    for i in range(0, len(mirrored), chunk):
        diff = mirrored[i : i + chunk, None, :] - pts_c[None, :, :]
        d2 = np.sum(diff * diff, axis=2)
        dists[i : i + chunk] = np.sqrt(np.min(d2, axis=1))

    mean_err = float(np.mean(dists)) / lat_span
    # Perfect symmetry ~ 0.015 (sampling jitter); > 0.14 is noticeably asymmetric
    score = max(0.0, min(10.0, 10.0 * (1.0 - max(0.0, mean_err - 0.015) / 0.12)))
    return round(score, 2), round(mean_err, 4)


def _compute_normal_entropy_score(mesh: trimesh.Trimesh) -> tuple[float, float]:
    """
    Area-weighted angular entropy of 3D face normals.
    A plain box has ~6 directions (low entropy ~1.8 bits).
    A smoothly curved car with wheels, arches, and sculpted body has >4.2 bits.
    """
    normals = mesh.face_normals
    areas = mesh.area_faces
    if len(normals) == 0 or float(np.sum(areas)) <= 0:
        return 0.0, 0.0

    # Quantize spherical angles (theta: 18 bins, phi: 10 bins = 180 directional buckets)
    nx, ny, nz = normals[:, 0], normals[:, 1], np.clip(normals[:, 2], -1.0, 1.0)
    theta = np.arctan2(ny, nx)  # [-pi, pi]
    phi = np.arccos(nz)         # [0, pi]
    b_t = np.clip(((theta + math.pi) / (2.0 * math.pi) * 18).astype(int), 0, 17)
    b_p = np.clip((phi / math.pi * 10).astype(int), 0, 9)
    bins = b_t * 10 + b_p

    hist = np.bincount(bins, weights=areas, minlength=180)
    probs = hist[hist > 0] / np.sum(hist)
    entropy = float(-np.sum(probs * np.log2(probs)))

    # 1.8 bits -> 0 pts, 5.2+ bits -> 10 pts
    score = max(0.0, min(10.0, (entropy - 1.8) / (5.2 - 1.8) * 10.0))
    return round(score, 2), round(entropy, 3)


def _compute_silhouette_and_wheels(mesh: trimesh.Trimesh) -> tuple[float, float, float, dict[str, Any]]:
    """
    Analyzes longitudinal car silhouette (hood < cabin roof > trunk) and 4-wheel ground contact.
    Returns (silhouette_score_10, wheel_contact_score_6, clearance_score_4, debug_info).
    """
    bmin, bmax = mesh.bounds
    ext = bmax - bmin
    long_ax = 0 if ext[0] >= ext[1] else 1
    lat_ax = 1 - long_ax
    length = max(float(ext[long_ax]), 1e-3)
    width = max(float(ext[lat_ax]), 1e-3)
    height = max(float(ext[2]), 1e-3)

    pts, _ = trimesh.sample.sample_surface(mesh, 4000)
    u = (pts[:, long_ax] - bmin[long_ax]) / length  # 0..1 along car length
    v = (pts[:, lat_ax] - bmin[lat_ax]) / width     # 0..1 across car width
    z = (pts[:, 2] - bmin[2]) / height              # 0..1 height

    # 1. Longitudinal silhouette across 9 bands along length
    band_max_z: list[float] = []
    for i in range(9):
        mask = (u >= i / 9.0) & (u < (i + 1) / 9.0)
        band_max_z.append(float(np.max(z[mask])) if np.any(mask) else 0.0)

    mid_peak = max(band_max_z[3:6])  # cabin center bands
    end_a = max(band_max_z[0:2])     # front or rear nose/tail
    end_b = max(band_max_z[7:9])     # opposite end
    nose_drop = mid_peak - min(end_a, end_b)
    tail_drop = mid_peak - max(end_a, end_b)

    sil_score = 0.0
    # Cabin is clearly tallest section (not a flat brick)
    if mid_peak >= 0.92:
        sil_score += 3.0
    # Clear hood taper down toward nose (ideal drop 0.25..0.60 of total height)
    if nose_drop >= 0.15:
        sil_score += min(4.0, (nose_drop / 0.35) * 4.0)
    # Clear rear deck / fastback taper (or spoiler accent)
    if tail_drop >= 0.08:
        sil_score += min(3.0, (tail_drop / 0.22) * 3.0)

    # 2. Four-wheel ground contact in 4 symmetric outer quadrants (bottom 8% of height)
    ground_mask = z <= 0.08
    q_hits = [
        np.any(ground_mask & (u < 0.42) & (v < 0.35)),  # quadrant 1
        np.any(ground_mask & (u < 0.42) & (v > 0.65)),  # quadrant 2
        np.any(ground_mask & (u > 0.58) & (v < 0.35)),  # quadrant 3
        np.any(ground_mask & (u > 0.58) & (v > 0.65)),  # quadrant 4
    ]
    n_quads = sum(bool(x) for x in q_hits)
    wheel_score = (n_quads / 4.0) * 6.0

    # 3. Underbody / center ground clearance (car rests on wheels, not a flat slab on the floor!)
    center_floor_mask = (u >= 0.35) & (u <= 0.65) & (v >= 0.28) & (v <= 0.72)
    if np.any(center_floor_mask):
        center_min_z = float(np.min(z[center_floor_mask]))
    else:
        center_min_z = 0.0
    # Ideal underbody clearance is 6%..25% of car height
    if center_min_z >= 0.04:
        clearance_score = min(4.0, (center_min_z / 0.12) * 4.0)
    else:
        clearance_score = 0.0

    return (
        round(sil_score, 2),
        round(wheel_score, 2),
        round(clearance_score, 2),
        {
            "band_max_z": [round(x, 2) for x in band_max_z],
            "wheel_quadrants_on_ground": n_quads,
            "center_underbody_clearance_ratio": round(center_min_z, 3),
        },
    )


def _check_viewport_renderer_features() -> tuple[float, list[str]]:
    """Checks actual Three.js viewport rendering capabilities in CadViewport3D.tsx."""
    vp_file = ROOT / "frontend" / "src" / "components" / "CadViewport3D.tsx"
    if not vp_file.exists():
        return 0.0, []
    src = vp_file.read_text(encoding="utf-8")
    checks = [
        ("GLB PBR Loader", "GLTFLoader" in src),
        ("Studio PMREM Environment", "PMREMGenerator" in src or "RoomEnvironment" in src),
        ("Contact Shadow Map", "shadowMap" in src and "castShadow" in src),
        ("Clearcoat Car Paint Shader", "MeshPhysicalMaterial" in src or "clearcoat" in src),
        ("Camera View Presets / ToneMapping", "ACESFilmicToneMapping" in src),
    ]
    present = [name for name, ok in checks if ok]
    return round(len(present) * 1.0, 2), present


def _count_connected_components(mesh: trimesh.Trimesh) -> int:
    """Fast dependency-free Union-Find connected components over shared mesh vertices."""
    n_v = len(mesh.vertices)
    if n_v == 0 or len(mesh.faces) == 0:
        return 0
    parent = list(range(n_v))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    used = set()
    for a, b, c in mesh.faces:
        ia, ib, ic = int(a), int(b), int(c)
        used.add(ia)
        used.add(ib)
        used.add(ic)
        ra, rb = find(ia), find(ib)
        if ra != rb:
            parent[rb] = ra
        ra, rc = find(ia), find(ic)
        if ra != rc:
            parent[rc] = ra

    return len({find(v) for v in used})


def grade_cad_project(
    *,
    project: dict[str, Any],
    stl_bytes: bytes,
    glb_bytes: bytes | None,
    dxf_bytes: bytes,
    svg_text: str,
) -> dict[str, Any]:
    mesh = trimesh.load(io.BytesIO(stl_bytes), file_type="stl")
    if isinstance(mesh, trimesh.Scene):
        mesh = mesh.dump(concatenate=True)

    bmin, bmax = mesh.bounds
    ext = bmax - bmin
    horiz = sorted([float(ext[0]), float(ext[1])], reverse=True)
    length_mm, width_mm, height_mm = horiz[0], horiz[1], float(ext[2])
    tris = int(len(mesh.faces))
    components = _count_connected_components(mesh)
    is_wt = bool(mesh.is_watertight)
    vol_cm3 = abs(float(mesh.volume)) / 1000.0
    grounded = abs(float(bmin[2])) < 0.6

    # A. Watertight & Printability (20 pts)
    score_a = 0.0
    if is_wt:
        score_a += 10.0
    if components == 1:
        score_a += 5.0
    elif components == 2:
        score_a += 2.0
    if grounded and vol_cm3 > 5.0:
        score_a += 5.0

    # B. Proportions & Dimensional Accuracy (15 pts)
    len_err = abs(length_mm - 140.0) / 140.0
    p_len = max(0.0, min(5.0, 5.0 * (1.0 - max(0.0, len_err - 0.05) / 0.35)))
    w_ratio = width_mm / max(length_mm, 1e-3)
    h_ratio = height_mm / max(length_mm, 1e-3)
    # Sports car ideal w/l ~ 0.46 (range 0.38..0.56), h/l ~ 0.29 (range 0.22..0.40)
    p_w = max(0.0, min(5.0, 5.0 * (1.0 - max(0.0, abs(w_ratio - 0.46) - 0.04) / 0.14)))
    p_h = max(0.0, min(5.0, 5.0 * (1.0 - max(0.0, abs(h_ratio - 0.30) - 0.04) / 0.14)))
    score_b = round(p_len + p_w + p_h, 2)

    # C. Bilateral Symmetry (10 pts)
    score_c, asym_err = _compute_symmetry_score(mesh)

    # D. Smoothness, Curvature & Silhouette (20 pts)
    norm_score, norm_entropy = _compute_normal_entropy_score(mesh)
    sil_score, wheel_score, clearance_score, geo_dbg = _compute_silhouette_and_wheels(mesh)
    score_d = round(norm_score + sil_score, 2)

    # E. Automotive Feature Completeness (20 pts)
    # Triangle richness (curved details, spokes, fillets): 500 -> 0.5pt, 8000+ -> 5.0pt
    detail_score = round(max(0.0, min(5.0, (math.log10(max(tris, 100)) - 2.4) / (4.1 - 2.4) * 5.0)), 2)
    # Multi-material semantic PBR parts in GLB
    glb_materials = 0
    if glb_bytes and len(glb_bytes) > 500:
        try:
            glb_scene = trimesh.load(io.BytesIO(glb_bytes), file_type="glb")
            if isinstance(glb_scene, trimesh.Scene):
                glb_materials = len(glb_scene.geometry)
            else:
                glb_materials = 1
        except Exception:
            glb_materials = 1
    mat_feature_score = round(min(5.0, max(0.0, (glb_materials - 1) * 1.25)), 2) if glb_materials >= 2 else 0.0
    score_e = round(wheel_score + clearance_score + detail_score + mat_feature_score, 2)

    # F. Preview Appearance & Blueprint Quality (15 pts)
    glb_export_score = 5.0 if (glb_bytes and len(glb_bytes) > 500 and glb_materials >= 3) else (2.0 if glb_bytes and len(glb_bytes) > 500 else 0.0)
    vp_score, vp_features = _check_viewport_renderer_features()
    bp_score = 0.0
    if "<svg" in svg_text and "TOP VIEW" in svg_text and ("SIDE PROFILE" in svg_text or "FRONT VIEW" in svg_text) and ("FRONT ELEVATION" in svg_text or "SIDE VIEW" in svg_text):
        bp_score += 3.0
    if b"SECTION" in dxf_bytes and b"EOF" in dxf_bytes and len(dxf_bytes) > 2000:
        bp_score += 2.0
    score_f = round(glb_export_score + vp_score + bp_score, 2)

    total = round(score_a + score_b + score_c + score_d + score_e + score_f, 2)

    return {
        "total_score": total,
        "breakdown": {
            "A_watertight_printability_20": round(score_a, 2),
            "B_proportions_accuracy_15": score_b,
            "C_bilateral_symmetry_10": score_c,
            "D_curvature_silhouette_20": score_d,
            "E_automotive_features_20": score_e,
            "F_preview_blueprint_15": score_f,
        },
        "metrics": {
            "watertight": is_wt,
            "connected_components": components,
            "grounded": grounded,
            "length_mm": round(length_mm, 2),
            "width_mm": round(width_mm, 2),
            "height_mm": round(height_mm, 2),
            "width_to_length": round(w_ratio, 3),
            "height_to_length": round(h_ratio, 3),
            "triangles": tris,
            "volume_cm3": round(vol_cm3, 2),
            "asymmetry_error": asym_err,
            "normal_entropy_bits": norm_entropy,
            "normal_score_10": norm_score,
            "silhouette_score_10": sil_score,
            "wheel_contact_score_6": wheel_score,
            "clearance_score_4": clearance_score,
            "detail_richness_5": detail_score,
            "glb_material_parts": glb_materials,
            "viewport_features": vp_features,
            "dxf_bytes": len(dxf_bytes),
            **geo_dbg,
        },
    }


def run_round(round_num: int, model_key: str = "", existing_project_id: str = "") -> dict[str, Any]:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    print(f"\n=== CAD Model Car Simulation — Round {round_num} ===")
    print(f"Prompt: {MODEL_CAR_PROMPT}")

    with httpx.Client(timeout=300.0) as client:
        if existing_project_id:
            r = client.get(f"{BASE_URL}/api/cad/projects/{existing_project_id}")
            r.raise_for_status()
            proj = r.json()
        else:
            r = client.post(
                f"{BASE_URL}/api/cad/generate",
                json={"prompt": MODEL_CAR_PROMPT, "model_key": model_key},
            )
            if r.status_code != 200:
                raise RuntimeError(f"POST /api/cad/generate failed HTTP {r.status_code}: {r.text[:400]}")
            proj = r.json()
        pid = proj["id"]

        stl_r = client.get(f"{BASE_URL}/api/cad/projects/{pid}/export/stl")
        stl_r.raise_for_status()
        dxf_r = client.get(f"{BASE_URL}/api/cad/projects/{pid}/export/dxf")
        dxf_r.raise_for_status()
        svg_r = client.get(f"{BASE_URL}/api/cad/projects/{pid}/export/svg")
        svg_r.raise_for_status()

        glb_bytes: bytes | None = None
        if "glb" in (proj.get("exports") or []):
            glb_r = client.get(f"{BASE_URL}/api/cad/projects/{pid}/export/glb")
            if glb_r.status_code == 200:
                glb_bytes = glb_r.content

    elapsed_s = round(time.perf_counter() - t0, 2)
    grade = grade_cad_project(
        project=proj,
        stl_bytes=stl_r.content,
        glb_bytes=glb_bytes,
        dxf_bytes=dxf_r.content,
        svg_text=svg_r.text,
    )

    # Compare to previous round if present
    prev_path = REPORTS_DIR / f"cad_car_round_{round_num - 1}.json"
    gain_pct: float | None = None
    prev_score: float | None = None
    if round_num > 0 and prev_path.exists():
        prev_data = json.loads(prev_path.read_text(encoding="utf-8"))
        prev_score = float(prev_data["grade"]["total_score"])
        if prev_score > 0:
            gain_pct = round(((grade["total_score"] - prev_score) / prev_score) * 100.0, 2)

    report = {
        "round": round_num,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "project_id": pid,
        "title": proj.get("title"),
        "model_used": proj.get("model_used"),
        "auto_healed": bool(proj.get("auto_healed", False)),
        "elapsed_s": elapsed_s,
        "prev_score": prev_score,
        "gain_pct": gain_pct,
        "grade": grade,
    }
    out_path = REPORTS_DIR / f"cad_car_round_{round_num}.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    m = grade["metrics"]
    b = grade["breakdown"]
    print(f"Project ID : {pid} ({proj.get('title')}) | model={proj.get('model_used')} | {elapsed_s}s")
    print(f"Geometry   : {m['length_mm']}x{m['width_mm']}x{m['height_mm']} mm | {m['triangles']:,} tris | watertight={m['watertight']} | parts={m['connected_components']} | GLB mats={m['glb_material_parts']}")
    print(f"Breakdown  : A(wt)={b['A_watertight_printability_20']}/20 | B(prop)={b['B_proportions_accuracy_15']}/15 | C(sym)={b['C_bilateral_symmetry_10']}/10 | D(curv/sil)={b['D_curvature_silhouette_20']}/20 | E(feat)={b['E_automotive_features_20']}/20 | F(view)={b['F_preview_blueprint_15']}/15")
    gain_str = f" ({gain_pct:+.1f}% vs Round {round_num - 1})" if gain_pct is not None else " (BASELINE)"
    print(f"TOTAL SCORE: {grade['total_score']:.2f} / 100.0{gain_str}")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--round", type=int, required=True)
    parser.add_argument("--model", type=str, default="")
    parser.add_argument("--project-id", type=str, default="")
    args = parser.parse_args()
    run_round(args.round, model_key=args.model, existing_project_id=args.project_id)
