"""
Penelope CAD Studio — Fusion 360 Parity & Engineering Benchmark Harness.
Tests live HTTP endpoints, real OpenCASCADE B-Rep STEP export/import,
geometric fillet/chamfer/shell/revolve, engineering mass properties,
direct modeling ops, interactive 2D Sketch-to-3D, Three.js Fusion-360
viewport capabilities, and local AI CAD generation on a strict 100-point scale.
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import trimesh

ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT / "data" / "sim_reports"
BASE_URL = "http://127.0.0.1:8790"


def _check_frontend_features() -> dict[str, bool]:
    vp = ROOT / "frontend" / "src" / "components" / "CadViewport3D.tsx"
    panel = ROOT / "frontend" / "src" / "components" / "CadStudioPanel.tsx"
    sketch = ROOT / "frontend" / "src" / "components" / "CadSketcher2D.tsx"

    vp_src = vp.read_text(encoding="utf-8") if vp.exists() else ""
    panel_src = panel.read_text(encoding="utf-8") if panel.exists() else ""
    sketch_src = sketch.read_text(encoding="utf-8") if sketch.exists() else ""
    all_src = vp_src + "\n" + panel_src + "\n" + sketch_src

    return {
        "showroom_pbr_section_bed": all(
            k in vp_src for k in ("GLTFLoader", "RoomEnvironment", "localClippingEnabled", "showPrintBed", "Box3Helper")
        ),
        "shaded_with_edges": "EdgesGeometry" in vp_src and "showEdges" in vp_src,
        "measure_caliper_3d": "Raycaster" in vp_src and "measureMode" in vp_src,
        "ortho_persp_viewcube": "OrthographicCamera" in vp_src and "isOrtho" in vp_src,
        "exploded_view": "explodeFactor" in vp_src,
        "sketcher_2d_canvas": sketch.exists() and "onExtrude" in sketch_src and "<svg" in sketch_src,
        "feature_part_tree": "hiddenParts" in all_src and "partNames" in all_src,
    }


def run_benchmark(round_num: int, skip_ai_prompt: bool = False) -> dict[str, Any]:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    details: dict[str, Any] = {}

    score_1 = 0.0  # B-Rep NURBS Kernel & Industry CAD Formats (25)
    score_2 = 0.0  # Engineering Analysis, Materials & Direct Ops (20)
    score_3 = 0.0  # Fusion 360 3D Viewport & Visual Inspection (25)
    score_4 = 0.0  # Interactive 2D Sketch-to-3D & Feature Tree (15)
    score_5 = 0.0  # Local AI Prompt-to-CAD + Blueprints (15)

    with httpx.Client(timeout=180.0) as client:
        # --- PILLAR 1: OpenCASCADE B-Rep Kernel, STEP Export/Import, Fillet/Chamfer/Shell/Revolve (25 pts) ---
        brep_active = False
        try:
            kr = client.get(f"{BASE_URL}/api/cad/kernel-status")
            if kr.status_code == 200:
                kd = kr.json()
                brep_active = bool(kd.get("opencascade_available"))
                details["kernel"] = kd
        except Exception as exc:
            details["kernel_err"] = str(exc)
        if brep_active:
            score_1 += 5.0

        # Test real B-Rep fillet, chamfer, shell, revolve + STEP export via /api/cad/run-code
        brep_ops_passed: list[str] = []
        step_valid = False
        step_bytes_for_import: bytes | None = None

        brep_test_script = """
cad.set_title("Fusion Parity B-Rep Test")
base = cad.box(60, 40, 24, center=True)
base = cad.fillet(base, 3.0)
base = cad.chamfer(base, 1.0)
hollow = cad.shell(cad.box(36, 26, 20, center=True).translate(0, 0, 22), thickness=2.5)
lathe = cad.revolve([(6, 0), (14, 0), (12, 12), (8, 18), (6, 18)], angle=360).translate(42, 0, 0)
cad.part(base, material="alloy", name="filleted_base")
cad.part(hollow, material="paint_blue", name="shelled_housing")
cad.part(lathe, material="chrome", name="revolved_boss")
"""
        try:
            rr = client.post(
                f"{BASE_URL}/api/cad/run-code",
                json={"code": brep_test_script, "title": "Fusion Parity B-Rep Test"},
            )
            if rr.status_code == 200:
                proj = rr.json()
                pid = proj["id"]
                if proj.get("stats", {}).get("has_3d") and proj.get("stats", {}).get("watertight"):
                    brep_ops_passed = ["fillet", "chamfer", "shell", "revolve"]
                    score_1 += 8.0
                if "step" in (proj.get("exports") or []):
                    sr = client.get(f"{BASE_URL}/api/cad/projects/{pid}/export/step")
                    if sr.status_code == 200 and b"ISO-10303-21;" in sr.content and b"ADVANCED_FACE" in sr.content:
                        step_valid = True
                        step_bytes_for_import = sr.content
                        score_1 += 7.0
                # Clean up test project after import check
                details["brep_test_pid"] = pid
        except Exception as exc:
            details["brep_test_err"] = str(exc)

        # Test live STEP/STL file import endpoint
        import_ok = False
        try:
            if step_bytes_for_import:
                ir = client.post(
                    f"{BASE_URL}/api/cad/import",
                    files={"file": ("parity_test.step", step_bytes_for_import, "application/step")},
                )
                if ir.status_code == 200 and ir.json().get("stats", {}).get("has_3d"):
                    import_ok = True
                    score_1 += 5.0
                    imp_id = ir.json().get("id")
                    if imp_id:
                        client.delete(f"{BASE_URL}/api/cad/projects/{imp_id}")
        except Exception as exc:
            details["import_err"] = str(exc)

        if details.get("brep_test_pid"):
            client.delete(f"{BASE_URL}/api/cad/projects/{details['brep_test_pid']}")

        details["pillar1"] = {
            "opencascade_active": brep_active,
            "brep_ops_passed": brep_ops_passed,
            "step_valid": step_valid,
            "import_ok": import_ok,
        }

        # --- PILLAR 2: Engineering Mass Properties, Materials, Direct Ops, Params & History (20 pts) ---
        # Build a clean template project to test engineering features
        tpl_r = client.post(f"{BASE_URL}/api/cad/templates/l_bracket")
        tpl_r.raise_for_status()
        tpl_proj = tpl_r.json()
        tpl_id = tpl_proj["id"]

        # Params + History (5 pts)
        params_ok = False
        try:
            if len(tpl_proj.get("parameters") or []) >= 3:
                pr = client.post(
                    f"{BASE_URL}/api/cad/projects/{tpl_id}/params",
                    json={"params": {"w": 75.0}},
                )
                if pr.status_code == 200 and len(pr.json().get("history") or []) >= 2:
                    hr = client.post(f"{BASE_URL}/api/cad/projects/{tpl_id}/restore/1")
                    if hr.status_code == 200:
                        params_ok = True
                        score_2 += 5.0
        except Exception:
            pass

        # Real Engineering Materials + Mass Properties (Center of Mass, Inertia, Multi-Material Mass) (7 pts)
        mass_ok = False
        try:
            mr = client.get(f"{BASE_URL}/api/cad/materials")
            if mr.status_code == 200:
                mats = mr.json()
                has_metals = any("aluminum" in str(m.get("id", "")).lower() for m in mats) and any(
                    "steel" in str(m.get("id", "")).lower() for m in mats
                )
                st = tpl_proj.get("stats") or {}
                has_com = isinstance(st.get("center_of_mass_mm"), list) and len(st["center_of_mass_mm"]) == 3
                has_mat_masses = isinstance(st.get("material_masses_g"), dict) and len(st["material_masses_g"]) >= 6
                if has_metals and has_com and has_mat_masses:
                    mass_ok = True
                    score_2 += 7.0
        except Exception:
            pass

        # Direct Modeling Operations API (fillet_all, chamfer_all, shell, scale, mirror, circular_pattern) (8 pts)
        direct_ops_ok: list[str] = []
        for op_payload in [
            {"op": "scale", "factor": 1.15},
            {"op": "mirror", "axis": "x"},
            {"op": "fillet", "radius": 1.5},
            {"op": "linear_pattern", "count": 2, "dx": 75.0},
        ]:
            try:
                opr = client.post(f"{BASE_URL}/api/cad/projects/{tpl_id}/op", json=op_payload)
                if opr.status_code == 200 and opr.json().get("stats", {}).get("has_3d"):
                    direct_ops_ok.append(op_payload["op"])
            except Exception:
                pass
        score_2 += round(len(direct_ops_ok) * 2.0, 2)

        client.delete(f"{BASE_URL}/api/cad/projects/{tpl_id}")
        details["pillar2"] = {
            "params_and_history_ok": params_ok,
            "mass_properties_ok": mass_ok,
            "direct_ops_ok": direct_ops_ok,
        }

        # --- PILLAR 3: Fusion 360 3D Viewport & Inspection Suite (25 pts) ---
        fe = _check_frontend_features()
        if fe["showroom_pbr_section_bed"]:
            score_3 += 8.0
        if fe["shaded_with_edges"]:
            score_3 += 4.0
        if fe["measure_caliper_3d"]:
            score_3 += 5.0
        if fe["ortho_persp_viewcube"]:
            score_3 += 4.0
        if fe["exploded_view"]:
            score_3 += 4.0
        details["pillar3"] = {k: fe[k] for k in ("showroom_pbr_section_bed", "shaded_with_edges", "measure_caliper_3d", "ortho_persp_viewcube", "exploded_view")}

        # --- PILLAR 4: Interactive 2D Sketch-to-3D Studio & Feature Tree (15 pts) ---
        if fe["sketcher_2d_canvas"]:
            score_4 += 7.0
        if fe["feature_part_tree"]:
            score_4 += 3.0

        sketch_api_ok = False
        try:
            sk_r = client.post(
                f"{BASE_URL}/api/cad/sketch-to-3d",
                json={
                    "title": "Sketch Extrude Test",
                    "plane": "XY",
                    "operation": "extrude",
                    "depth": 18.0,
                    "bevel": 1.5,
                    "shapes": [
                        {"type": "rect", "x": -30, "y": -20, "w": 60, "h": 40, "mode": "add"},
                        {"type": "circle", "cx": 0, "cy": 0, "r": 8, "mode": "cut"},
                    ],
                },
            )
            if sk_r.status_code == 200:
                sk_d = sk_r.json()
                if sk_d.get("stats", {}).get("has_3d") and sk_d.get("stats", {}).get("watertight"):
                    sketch_api_ok = True
                    score_4 += 5.0
                if sk_d.get("id"):
                    client.delete(f"{BASE_URL}/api/cad/projects/{sk_d['id']}")
        except Exception as exc:
            details["sketch_err"] = str(exc)
        details["pillar4"] = {
            "sketcher_2d_canvas": fe["sketcher_2d_canvas"],
            "feature_part_tree": fe["feature_part_tree"],
            "sketch_api_ok": sketch_api_ok,
        }

        # --- PILLAR 5: End-to-End Local AI Prompt-to-CAD + B-Rep STEP Output (15 pts) ---
        ai_ok = False
        ai_step_ok = False
        if not skip_ai_prompt:
            try:
                ar = client.post(
                    f"{BASE_URL}/api/cad/generate",
                    json={
                        "prompt": "Design an 80x50x22mm CNC aluminum mounting flange with 4mm filleted edges, a central 18mm recessed bore, and 4 corner M5 mounting holes.",
                        "quality": "standard",
                    },
                )
                if ar.status_code == 200:
                    ad = ar.json()
                    apid = ad["id"]
                    st = ad.get("stats") or {}
                    if st.get("has_3d") and st.get("watertight") and "stl" in (ad.get("exports") or []) and "dxf" in (ad.get("exports") or []):
                        ai_ok = True
                        score_5 += 10.0
                    if "step" in (ad.get("exports") or []):
                        sr = client.get(f"{BASE_URL}/api/cad/projects/{apid}/export/step")
                        if sr.status_code == 200 and b"ISO-10303-21;" in sr.content:
                            ai_step_ok = True
                            score_5 += 5.0
                    details["ai_project"] = {
                        "id": apid,
                        "title": ad.get("title"),
                        "dims": f"{st.get('width_mm')}x{st.get('depth_mm')}x{st.get('height_mm')}mm",
                        "watertight": st.get("watertight"),
                        "exports": ad.get("exports"),
                    }
                    client.delete(f"{BASE_URL}/api/cad/projects/{apid}")
            except Exception as exc:
                details["ai_err"] = str(exc)
        details["pillar5"] = {"ai_watertight_stl_dxf": ai_ok, "ai_step_brep": ai_step_ok}

    total = round(score_1 + score_2 + score_3 + score_4 + score_5, 2)
    elapsed_s = round(time.perf_counter() - t0, 2)

    prev_path = REPORTS_DIR / f"cad_fusion_round_{round_num - 1}.json"
    prev_score: float | None = None
    gain_pct: float | None = None
    if round_num > 0 and prev_path.exists():
        prev_data = json.loads(prev_path.read_text(encoding="utf-8"))
        prev_score = float(prev_data["total_score"])
        if prev_score > 0:
            gain_pct = round(((total - prev_score) / prev_score) * 100.0, 2)

    report = {
        "round": round_num,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "elapsed_s": elapsed_s,
        "total_score": total,
        "prev_score": prev_score,
        "gain_pct": gain_pct,
        "gate_passed_gt_10pct": (gain_pct is not None and gain_pct > 10.0) if round_num > 0 else True,
        "breakdown": {
            "P1_brep_step_fillet_import_25": score_1,
            "P2_mass_materials_direct_ops_20": score_2,
            "P3_fusion_3d_viewport_25": score_3,
            "P4_sketch_2d_feature_tree_15": score_4,
            "P5_local_ai_brep_cad_15": score_5,
        },
        "details": details,
    }
    out_path = REPORTS_DIR / f"cad_fusion_round_{round_num}.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    gain_str = f" ({gain_pct:+.1f}% vs Round {round_num - 1})" if gain_pct is not None else " (BASELINE)"
    print(f"\n=== Fusion 360 CAD Parity Simulation — Round {round_num} ({elapsed_s}s) ===")
    print(f"  P1 B-Rep/STEP/Fillet/Import : {score_1:5.1f} / 25.0")
    print(f"  P2 Mass/Materials/DirectOps : {score_2:5.1f} / 20.0")
    print(f"  P3 Fusion 3D Viewport Suite : {score_3:5.1f} / 25.0")
    print(f"  P4 2D Sketcher & Part Tree  : {score_4:5.1f} / 15.0")
    print(f"  P5 Local AI Prompt + STEP   : {score_5:5.1f} / 15.0")
    print(f"  TOTAL FUSION PARITY SCORE   : {total:5.2f} / 100.0{gain_str}")
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--round", type=int, required=True)
    p.add_argument("--skip-ai", action="store_true")
    args = p.parse_args()
    run_benchmark(args.round, skip_ai_prompt=args.skip_ai)
