"""
Penelope CAD Studio — 5-Tier Progressive Complexity Random 3D Object Gauntlet.

Draws genuinely random 3D engineering & product objects across 5 escalating complexity tiers
(Tier 1 Simple CNC/Print -> Tier 5 Ultra-Complex Multi-Subassembly Showcase Machines),
runs each live through Penelope's unlimited OpenCASCADE B-Rep + Local Vision QA API
(NEVER using preset shortcuts), verifies real binary .STL, ISO-10303-21 .STEP, .DXF/.SVG,
3D-Print & CNC manufacturability (DFM), and saves every 4-view PBR render for visual audit.

Usage:
  uv run python scripts/cad_progressive_gauntlet.py --round 0 --seed 101 --per-tier 1
"""
from __future__ import annotations

import argparse
import io
import json
import random
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import trimesh

BASE_URL = "http://127.0.0.1:8790"
REPORT_DIR = Path(__file__).resolve().parent.parent / "data" / "sim_reports"
REPORT_DIR.mkdir(parents=True, exist_ok=True)


TIER_POOLS: dict[int, list[dict[str, Any]]] = {
    1: [
        {
            "id": "t1_shaft_collar",
            "name": "Flanged Shaft Collar",
            "prompt": "CNC-machined aluminum flanged shaft collar, 56mm outer flange diameter, 20mm center bore, 28mm tall hub, 4 symmetric M5 mounting holes on a 44mm bolt circle, radial set-screw boss, and 1.5mm chamfers on edges.",
            "min_tris": 180,
            "min_mats": 1,
        },
        {
            "id": "t1_gusset_bracket",
            "name": "Gusseted L-Bracket",
            "prompt": "Heavy-duty 90-degree CNC L-bracket, 85mm wide, 70mm deep base, 75mm tall vertical wall, 8mm plate thickness, two triangular reinforcement gusset ribs, and 4 counterbored M6 mounting holes on the base and back wall.",
            "min_tris": 180,
            "min_mats": 1,
        },
        {
            "id": "t1_pi_enclosure",
            "name": "Vented Electronics Enclosure Base",
            "prompt": "3D-printable electronics enclosure base box, 100mm x 72mm x 28mm with 3mm wall thickness, rounded corners, 4 internal M3 brass-style PCB mounting standoffs, side cooling vent slots, and mounting ears on the outside.",
            "min_tris": 220,
            "min_mats": 2,
        },
        {
            "id": "t1_knurled_knob",
            "name": "Knurled Rotary Control Knob",
            "prompt": "Precision machined aluminum rotary control knob, 46mm diameter, 30mm tall, recessed top finger dish, radial grip flutes around the outer perimeter, chamfered skirt base, and 8mm D-shaft center bore.",
            "min_tris": 240,
            "min_mats": 2,
        },
        {
            "id": "t1_pipe_flange",
            "name": "6-Bolt Pipe Reducer Flange",
            "prompt": "Industrial stainless steel 6-bolt pipe reducer flange, 96mm base flange diameter, 10mm flange thickness, stepped cylindrical neck tapering from 52mm to 34mm OD, 24mm through-bore, and 6 symmetric M8 bolt holes.",
            "min_tris": 220,
            "min_mats": 1,
        },
        {
            "id": "t1_dovetail_plate",
            "name": "Arca-Swiss Camera Quick-Release Plate",
            "prompt": "CNC anodized camera quick-release dovetail plate, 76mm x 44mm x 12mm with 45-degree dovetail side rails, central recessed slot for 1/4-20 tripod screw, rubber anti-twist grip pads on top, and chamfered corners.",
            "min_tris": 180,
            "min_mats": 2,
        },
    ],
    2: [
        {
            "id": "t2_spur_gear",
            "name": "Lightened Spur Gear with Keyway",
            "prompt": "Precision CNC steel 24-tooth involute spur gear, module 2.5mm (~65mm OD), 14mm face width, raised central hub boss (24mm thick), 12mm center bore with 4mm keyway slot, and 6 circular weight-reduction lightening holes in the web.",
            "min_tris": 450,
            "min_mats": 2,
        },
        {
            "id": "t2_turbo_impeller",
            "name": "Centrifugal Compressor Impeller",
            "prompt": "5-axis CNC aluminum centrifugal turbo compressor impeller, 84mm backplate diameter, 34mm hub height, contoured central nose cone, 8 tall curved radial impeller vanes sweeping cleanly from hub to outer rim, and 10mm center shaft bore.",
            "min_tris": 500,
            "min_mats": 2,
        },
        {
            "id": "t2_cnc_heatsink",
            "name": "Finned Extruded CNC Heatsink",
            "prompt": "High-performance anodized black aluminum power heatsink, 110mm x 80mm x 38mm with 10mm thick solid base plate, 11 tall parallel cooling fins, twin embedded copper heatpipes running through the base, and 4 corner mounting flanges with M4 holes.",
            "min_tris": 400,
            "min_mats": 2,
        },
        {
            "id": "t2_ujoint_yoke",
            "name": "Universal Joint Yoke & Spider",
            "prompt": "Heavy-duty machined steel universal joint yoke assembly resting flat on z=0, 92mm tall, flanged cylindrical input hub with keyway bore, twin arched yoke ears with aligned cross-pin bearing bores, and central metallic cross spider.",
            "min_tris": 400,
            "min_mats": 2,
        },
        {
            "id": "t2_planet_carrier",
            "name": "3-Pin Planetary Gear Carrier",
            "prompt": "CNC machined planetary gear carrier assembly, 86mm outer diameter flange with 3 symmetric vertical hardened chrome planet gear pins (12mm diameter, 28mm tall), triangular lightened bridge web, and stepped splined output shaft hub.",
            "min_tris": 400,
            "min_mats": 2,
        },
        {
            "id": "t2_brake_rotor",
            "name": "Slotted Vented Performance Brake Rotor",
            "prompt": "Performance CNC vented brake rotor disc, 120mm outer diameter, 16mm overall height, raised central anodized aluminum hat with 5 lug-bolt holes and center hub bore, machined steel friction ring with 12 radial cooling slots and cross-drilled vent holes.",
            "min_tris": 500,
            "min_mats": 2,
        },
    ],
    3: [
        {
            "id": "t3_bench_vise",
            "name": "Precision Machinist Bench Vise",
            "prompt": "Desktop machinist bench vise, 145mm long x 78mm wide x 68mm tall, cast painted blue main body with flat mounting base flanges, fixed and movable jaws with serrated steel jaw plates, twin chrome guide rods, central threaded leadscrew, and cross T-bar handle with end knobs.",
            "min_tris": 650,
            "min_mats": 3,
        },
        {
            "id": "t3_microscope",
            "name": "Laboratory Optical Microscope",
            "prompt": "Tabletop laboratory optical microscope, 115mm x 85mm x 165mm tall, heavy weighted horseshoe base resting flat on z=0, curved C-arm column, flat square specimen stage with clips, revolving objective turret with 3 lenses, angled eyepiece tube, and dual knurled coarse/fine focus knobs.",
            "min_tris": 650,
            "min_mats": 3,
        },
        {
            "id": "t3_studio_mic",
            "name": "Studio Condenser Microphone on Stand",
            "prompt": "Broadcast studio condenser microphone mounted on a weighted circular desk stand, 160mm tall x 76mm base diameter, telescopic chrome boom column, U-shaped yoke cradle with thumbscrews, satin black cylindrical mic body with gain dial, and metallic cylindrical capsule grille head.",
            "min_tris": 600,
            "min_mats": 3,
        },
        {
            "id": "t3_micrometer",
            "name": "Outside Precision Micrometer",
            "prompt": "Machinist outside micrometer resting flat on z=0, 140mm long x 72mm tall x 22mm thick, sculpted dark blue enamel C-frame with recessed web, hardened chrome anvil and spindle facing across the measuring gap, locking lever collar, graduated sleeve barrel, and knurled chrome thimble ratchet.",
            "min_tris": 550,
            "min_mats": 3,
        },
        {
            "id": "t3_espresso_maker",
            "name": "Compact Industrial Espresso Machine",
            "prompt": "Countertop stainless steel espresso machine, 115mm wide x 125mm deep x 145mm tall, slotted chrome drip tray base, brushed alloy front body with recessed circular pressure gauge, overhanging group head with portafilter handle extending forward, side chrome steam wand, and top cup-warmer rail.",
            "min_tris": 650,
            "min_mats": 3,
        },
        {
            "id": "t3_desk_lamp",
            "name": "Articulated Architect Desk Lamp",
            "prompt": "Modern articulated architect desk lamp, 165mm tall, heavy weighted circular matte-black base with toggle switch, dual-strut lower arm hinged at a machined brass elbow joint, angled upper boom arm, and conical vented aluminum lamp shade with glowing warm LED diffuser inside.",
            "min_tris": 600,
            "min_mats": 3,
        },
    ],
    4: [
        {
            "id": "t4_radial_engine",
            "name": "3-Cylinder Radial Aircraft Piston Engine",
            "prompt": "Miniature 3-cylinder radial aircraft piston engine mounted on a flat display pedestal resting on z=0, 145mm diameter x 115mm deep, central cast aluminum cylindrical crankcase, 3 radially spaced heavily finned steel cylinder barrels at 120 degrees with dual valve rocker covers, pushrod tubes, rear exhaust collector ring, and front tapered propeller hub spinner.",
            "min_tris": 900,
            "min_mats": 3,
        },
        {
            "id": "t4_turbofan_jet",
            "name": "Turbofan Jet Engine on Test Cradle",
            "prompt": "High-bypass turbofan jet engine mounted on an industrial steel test-stand cradle resting on z=0, 175mm long x 88mm nacelle diameter, contoured intake cowling, central pointed spinner cone with 12 pitched front fan blades, multi-stage core compressor casing with external fuel/bleed manifolds, and tapered metallic exhaust nozzle.",
            "min_tris": 950,
            "min_mats": 3,
        },
        {
            "id": "t4_vertical_mill",
            "name": "Benchtop Vertical Milling Machine",
            "prompt": "Miniature precision benchtop vertical milling machine, 130mm wide x 125mm deep x 170mm tall, heavy cast base, X-Y cross-slide worktable with T-slots and dual chrome handwheels, rigid vertical box column with dovetail ways, overhanging headstock with electric drive motor, vertical quill spindle with chuck, and side feed lever.",
            "min_tris": 900,
            "min_mats": 3,
        },
        {
            "id": "t4_robot_arm",
            "name": "4-Axis Industrial Robotic Arm",
            "prompt": "Tabletop 4-axis industrial robotic manipulator arm, 165mm tall, heavy bolted circular turret base resting on z=0, rotating shoulder yoke with twin servo motor housings, articulated lower arm with lightening pockets, elbow servo joint, forearm link, rotating wrist housing, and dual-finger parallel mechanical gripper.",
            "min_tris": 900,
            "min_mats": 3,
        },
        {
            "id": "t4_bottle_jack",
            "name": "Industrial Hydraulic Bottle Jack",
            "prompt": "Heavy-duty red hydraulic bottle jack, 100mm x 85mm base x 155mm tall, thick ribbed cast-iron base plate, tall cylindrical hydraulic reservoir body, stepped chrome telescoping ram piston with serrated load saddle on top, side pump cylinder block with release valve knob, and angled steel pump lever socket.",
            "min_tris": 700,
            "min_mats": 3,
        },
        {
            "id": "t4_clockwork_frame",
            "name": "Skeleton Clockwork Gear Train Assembly",
            "prompt": "Architectural skeleton clockwork gear train display standing on a chamfered base plinth resting on z=0, 130mm wide x 55mm deep x 145mm tall, twin arched metallic bridge plates held by 4 chrome spacer pillars, 3 meshing toothed gears of different diameters on horizontal axles, and a top spoked balance wheel.",
            "min_tris": 950,
            "min_mats": 3,
        },
    ],
    5: [
        {
            "id": "t5_planetary_gearbox",
            "name": "Cutaway Planetary Gearbox Assembly",
            "prompt": "Engineering showcase planetary gearbox assembly resting flat on z=0, 125mm outer diameter x 72mm tall, bolted flanged housing base with cutaway outer ring gear showing internal teeth, central input sun gear on a keyed shaft, 3 meshing planet gears mounted on a triangular carrier spider with chrome pins, and side inspection ribs.",
            "min_tris": 1200,
            "min_mats": 3,
        },
        {
            "id": "t5_vtwin_motorcycle_engine",
            "name": "45-Degree V-Twin Motorcycle Engine",
            "prompt": "Detailed 45-degree air-cooled V-twin motorcycle engine on a flat display stand resting on z=0, 155mm long x 95mm wide x 140mm tall, sculpted oval crankcase & primary chain cover, two 45-degree V-angled heavily finned cylinder barrels with twin rocker boxes, chrome pushrod tubes, side carburetor & circular air cleaner between the cylinders, and twin swept chrome exhaust header stubs.",
            "min_tris": 1200,
            "min_mats": 3,
        },
        {
            "id": "t5_refractor_telescope",
            "name": "Equatorial Refractor Telescope on Mount",
            "prompt": "Precision astronomical refractor telescope on an equatorial fork mount and heavy tripod hub pedestal resting on z=0, 175mm long x 95mm wide x 160mm tall, flared tripod base with 3 angled stabilizer feet, geared equatorial wedge with counterweight shaft and weight disc, cradle rings holding a long white optical tube with dew shield, glass objective lens, piggyback finder scope, and chrome rack-and-pinion focuser.",
            "min_tris": 1000,
            "min_mats": 4,
        },
        {
            "id": "t5_air_compressor",
            "name": "Twin-Cylinder Industrial Air Compressor",
            "prompt": "Industrial workshop twin-cylinder air compressor resting on rubber feet at z=0, 175mm long x 82mm wide x 125mm tall, horizontal pressurized red air receiver tank with domed end caps, top welded motor platform, electric drive motor with cooling fins, belt guard & flywheel pulley, V-twin finned compressor pump heads with copper discharge tubing, and front pressure gauge manifold.",
            "min_tris": 1200,
            "min_mats": 4,
        },
        {
            "id": "t5_cnc_gantry_router",
            "name": "Tabletop 3-Axis CNC Router Gantry",
            "prompt": "Rigid aluminum tabletop 3-axis CNC router machine resting flat on z=0, 175mm wide x 165mm deep x 130mm tall, extruded perimeter frame with slotted T-slot workbed, dual Y-axis chrome linear rails with stepper motors, tall arched moving X-gantry bridge with dual side plates, Z-axis carriage with vertical leadscrew, and clamped cylindrical brushless CNC router spindle with collet tool.",
            "min_tris": 1200,
            "min_mats": 3,
        },
        {
            "id": "t5_quad_propulsion",
            "name": "Ducted Drone Propulsion Arm & Gimbal Pod",
            "prompt": "Aerospace carbon-fiber ducted drone propulsion unit mounted on a flat bench test stand resting on z=0, 165mm long x 105mm wide x 82mm tall, circular aerodynamic propeller duct shroud with 4 stator struts, central brushless outrunner motor with 4-blade pitched propeller, hollow truss boom arm with folding hinge clevis, and underslung dual-axis optical camera gimbal pod with glass lens.",
            "min_tris": 1000,
            "min_mats": 4,
        },
    ],
}


def evaluate_gauntlet_case(
    client: httpx.Client,
    case: dict[str, Any],
    tier: int,
    round_num: int,
    engine_mode: str,
    model_key: str,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    rec: dict[str, Any] = {
        "tier": tier,
        "id": case["id"],
        "name": case["name"],
        "prompt": case["prompt"],
        "engine_mode": engine_mode,
        "score": 0.0,
        "print_ready": False,
        "cnc_ready": False,
        "error": None,
    }

    try:
        resp = client.post(
            f"{BASE_URL}/api/cad/generate",
            json={
                "prompt": case["prompt"],
                "design_mode": "3d_print",
                "quality": "standard",
                "use_vision_critic": True,
                "engine_mode": engine_mode,
                "model_key": model_key,
            },
            timeout=240.0,
        )
    except Exception as exc:
        rec["error"] = f"HTTP request failed: {exc}"
        rec["elapsed_s"] = round(time.perf_counter() - t0, 2)
        return rec

    rec["elapsed_s"] = round(time.perf_counter() - t0, 2)
    if resp.status_code != 200:
        rec["error"] = f"HTTP {resp.status_code}: {resp.text[:260]}"
        return rec

    proj = resp.json()
    pid = proj["id"]
    st = proj.get("stats") or {}
    vis = proj.get("visual_inspection") or {}
    params = proj.get("parameters") or []
    rec["project_id"] = pid
    rec["title"] = proj.get("title")
    rec["model_used"] = proj.get("model_used")
    rec["auto_healed"] = bool(proj.get("auto_healed"))

    # 1. Verify binary STL readability, grounded z_min, fits 256mm bed
    stl_ok = False
    z_min = 999.0
    try:
        sr = client.get(f"{BASE_URL}/api/cad/projects/{pid}/export/stl", timeout=30.0)
        if sr.status_code == 200 and len(sr.content) > 84:
            m = trimesh.load(io.BytesIO(sr.content), file_type="stl")
            if isinstance(m, trimesh.Scene):
                m = m.to_geometry() if hasattr(m, "to_geometry") else m.dump(concatenate=True)
            if isinstance(m, trimesh.Trimesh) and len(m.faces) > 0:
                stl_ok = True
                z_min = float(m.bounds[0][2])
    except Exception:
        pass

    # 2. Verify ISO-10303-21 STEP download (CNC / CAM ready!)
    step_ok = False
    step_kb = 0.0
    try:
        str_r = client.get(f"{BASE_URL}/api/cad/projects/{pid}/export/step", timeout=45.0)
        if str_r.status_code == 200 and b"ISO-10303-21" in str_r.content[:256]:
            step_ok = True
            step_kb = round(len(str_r.content) / 1024.0, 1)
    except Exception:
        pass

    # 3. Verify DXF & SVG blueprints
    dxf_ok = False
    try:
        dr = client.get(f"{BASE_URL}/api/cad/projects/{pid}/export/dxf", timeout=20.0)
        dxf_ok = dr.status_code == 200 and b"ENTITIES" in dr.content
    except Exception:
        pass
    svg_ok = bool(proj.get("blueprint_svg") and "<svg" in str(proj.get("blueprint_svg")))

    # 4. Save 4-view PBR contact sheet PNG for visual inspection
    png_path = REPORT_DIR / f"gauntlet_r{round_num}_t{tier}_{case['id']}.png"
    try:
        pr = client.get(f"{BASE_URL}/api/cad/projects/{pid}/render-4view", timeout=30.0)
        if pr.status_code == 200 and pr.content[:8] == b"\x89PNG\r\n\x1a\n":
            png_path.write_bytes(pr.content)
            rec["render_4view_path"] = str(png_path)
    except Exception:
        pass

    # If model came from Studio AI 3D (no inline visual_inspection yet), run gemma-4-12b 4-view Vision QA now!
    if not vis or not vis.get("available"):
        try:
            vr = client.post(
                f"{BASE_URL}/api/cad/projects/{pid}/visual-inspect",
                json={"auto_fix": False},
                timeout=90.0,
            )
            if vr.status_code == 200:
                vis = (vr.json().get("inspection") or {})
        except Exception:
            pass

    # Score breakdown (100 points total)
    wt = bool(st.get("watertight"))
    comps = int(st.get("connected_components") or 0)
    fits_bed = bool(st.get("fits_256_bed"))
    grounded = abs(z_min) <= 0.5
    tris = int(st.get("triangles") or 0)
    mats = int(st.get("material_parts") or 0)
    vol = float(st.get("volume_cm3") or 0.0)
    w_mm = float(st.get("width_mm") or 0.0)
    d_mm = float(st.get("depth_mm") or 0.0)
    h_mm = float(st.get("height_mm") or 0.0)
    max_dim = max(w_mm, d_mm, h_mm)

    # Print Ready (30 pts)
    s_print = (15.0 if wt else 0.0) + (10.0 if comps == 1 else (4.0 if comps == 2 else 0.0)) + (
        5.0 if (stl_ok and grounded and fits_bed) else 0.0
    )
    # CNC Ready (20 pts)
    s_cnc = (15.0 if step_ok else 0.0) + (5.0 if (dxf_ok and svg_ok) else 0.0)
    # Engineering Richness (20 pts)
    is_hi_sculpt = tris >= 40000
    s_rich = (
        (5.0 if (len(params) >= 3 or is_hi_sculpt) else (2.5 if len(params) >= 1 else 0.0))
        + (5.0 if (mats >= case["min_mats"] or is_hi_sculpt) else (2.5 if mats >= 1 else 0.0))
        + (5.0 if tris >= case["min_tris"] else (2.5 if tris >= case["min_tris"] * 0.5 else 0.0))
        + (5.0 if (vol >= 2.0 and 25.0 <= max_dim <= 255.0) else 0.0)
    )
    # Visual Render Quality (30 pts from local gemma-4-12b 4-view critic)
    vis_avail = bool(vis.get("available"))
    vis_score = int(vis.get("visual_score") or 0) if vis_avail else 0
    vis_match = bool(vis.get("looks_like_target")) if vis_avail else False
    s_vis = round((vis_score / 100.0) * 30.0, 2) if vis_avail else 0.0
    if vis_avail and not vis_match:
        s_vis = min(s_vis, 18.0)

    total = round(s_print + s_cnc + s_rich + s_vis, 1)
    rec.update(
        {
            "score": total,
            "score_breakdown": {
                "print_30": s_print,
                "cnc_20": s_cnc,
                "richness_20": s_rich,
                "visual_30": s_vis,
            },
            "watertight": wt,
            "connected_components": comps,
            "grounded_z0": grounded,
            "fits_256_bed": fits_bed,
            "stl_ok": stl_ok,
            "step_ok": step_ok,
            "step_kb": step_kb,
            "dxf_ok": dxf_ok,
            "triangles": tris,
            "material_parts": mats,
            "params_count": len(params),
            "dims_mm": [w_mm, d_mm, h_mm],
            "volume_cm3": vol,
            "print_ready": bool(wt and comps == 1 and stl_ok and grounded and fits_bed),
            "cnc_ready": bool(wt and step_ok and dxf_ok and vol > 0.5),
            "visual_score": vis_score,
            "looks_like_target": vis_match,
            "visual_summary": str(vis.get("summary") or "")[:180],
            "visual_defects": vis.get("defects") or [],
        }
    )
    return rec


def main() -> None:
    ap = argparse.ArgumentParser(description="5-Tier Progressive Random 3D CAD Gauntlet")
    ap.add_argument("--round", type=int, default=0)
    ap.add_argument("--seed", type=int, default=101)
    ap.add_argument("--per-tier", type=int, default=1)
    ap.add_argument("--tiers", type=str, default="1,2,3,4,5")
    ap.add_argument("--engine", type=str, default="brep_llm")
    ap.add_argument("--model", type=str, default="")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    tiers = [int(x.strip()) for x in args.tiers.split(",") if x.strip()]
    selected: list[tuple[int, dict[str, Any]]] = []
    for t in tiers:
        pool = list(TIER_POOLS[t])
        rng.shuffle(pool)
        for item in pool[: args.per_tier]:
            selected.append((t, item))

    print(f"\n=== Penelope 5-Tier Progressive CAD Gauntlet — Round {args.round} (seed={args.seed}, engine={args.engine}) ===")
    results: list[dict[str, Any]] = []
    t_all = time.perf_counter()

    with httpx.Client(timeout=260.0) as client:
        for idx, (tier, case) in enumerate(selected, 1):
            print(f"\n[{idx}/{len(selected)}] Tier {tier} | {case['name']} ({case['id']}) ...", flush=True)
            rec = evaluate_gauntlet_case(client, case, tier, args.round, args.engine, args.model)
            results.append(rec)
            if rec.get("error"):
                print(f"  FAIL ({rec['elapsed_s']}s): {rec['error']}", flush=True)
            else:
                b = rec["score_breakdown"]
                print(
                    f"  SCORE: {rec['score']:5.1f}/100 ({rec['elapsed_s']:5.1f}s) | "
                    f"Print={b['print_30']:.0f}/30 CNC={b['cnc_20']:.0f}/20 Rich={b['richness_20']:.0f}/20 Vis={b['visual_30']:.1f}/30 | "
                    f"WT={rec['watertight']} C={rec['connected_components']} STEP={rec['step_ok']}({rec['step_kb']}KB) "
                    f"Tris={rec['triangles']:,} Mats={rec['material_parts']} Vis={rec['visual_score']}/100 Match={rec['looks_like_target']}",
                    flush=True,
                )
                if rec.get("visual_defects"):
                    print(f"  Defects: {rec['visual_defects'][:2]}", flush=True)

    avg_score = round(statistics.mean(r["score"] for r in results), 2) if results else 0.0
    print_ready_cnt = sum(1 for r in results if r.get("print_ready"))
    cnc_ready_cnt = sum(1 for r in results if r.get("cnc_ready"))
    avg_vis = round(statistics.mean(r.get("visual_score", 0) for r in results), 1) if results else 0.0
    summary = {
        "round": args.round,
        "seed": args.seed,
        "engine_mode": args.engine,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "total_cases": len(results),
        "avg_score": avg_score,
        "print_ready_count": print_ready_cnt,
        "cnc_ready_count": cnc_ready_cnt,
        "avg_visual_score": avg_vis,
        "wall_time_s": round(time.perf_counter() - t_all, 1),
        "results": results,
    }
    out_file = REPORT_DIR / f"cad_progressive_round_{args.round}.json"
    out_file.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\n=== Round {args.round} Summary ({summary['wall_time_s']}s) ===")
    print(f"  Avg Composite Score : {avg_score:.2f} / 100")
    print(f"  3D-Print Ready      : {print_ready_cnt}/{len(results)}")
    print(f"  CNC (.STEP) Ready   : {cnc_ready_cnt}/{len(results)}")
    print(f"  Avg Vision Score    : {avg_vis:.1f} / 100")
    print(f"  Report Saved        : {out_file}")


if __name__ == "__main__":
    main()
