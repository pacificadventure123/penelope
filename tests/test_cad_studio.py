import pytest

from backend.cad.dsl import (
    CADSecurityError,
    apply_script_parameters,
    execute_cad_script,
    extract_script_parameters,
)
from backend.cad.engine import CAD_TEMPLATES


def test_all_builtin_cad_templates_build_watertight_stl_and_dxf() -> None:
    assert len(CAD_TEMPLATES) >= 8
    for tid, tpl in CAD_TEMPLATES.items():
        art = execute_cad_script(tpl["code"], fallback_title=tpl["title"])
        assert art.stl_bytes is not None and len(art.stl_bytes) > 500, f"{tid} STL empty"
        assert art.obj_bytes is not None and len(art.obj_bytes) > 200, f"{tid} OBJ empty"
        assert art.glb_bytes is not None and len(art.glb_bytes) > 500, f"{tid} GLB empty"
        assert b"SECTION" in art.dxf_bytes and b"EOF" in art.dxf_bytes, f"{tid} DXF invalid"
        assert "<svg" in art.blueprint_svg and "TOP VIEW" in art.blueprint_svg
        assert art.stats["has_3d"] is True
        assert art.stats["watertight"] is True, f"{tid} not watertight"
        assert art.stats["triangles"] > 20
        assert art.stats["width_mm"] > 10.0
        assert art.stats["pla_grams"] > 0.0
        assert art.stats["est_print_min"] >= 8


def test_parameter_extraction_and_application() -> None:
    code = "length = 95.0  # X length\nteeth = 24\nwall = 3.0\ncad.box(length, 40, wall)\n"
    params = extract_script_parameters(code)
    names = [p["name"] for p in params]
    assert names == ["length", "teeth", "wall"]
    assert params[1]["is_int"] is True
    updated = apply_script_parameters(code, {"length": 120.0, "teeth": 32})
    assert "length = 120.0" in updated
    assert "teeth = 32" in updated
    assert "wall = 3.0" in updated


def test_pure_2d_cad_drawing_builds_dxf_and_svg() -> None:
    code = """
cad.set_title("Mounting Plate 2D")
cad.rect2d(0, 0, 100, 60)
cad.circle2d(15, 15, 4)
cad.circle2d(85, 15, 4)
cad.circle2d(15, 45, 4)
cad.circle2d(85, 45, 4)
cad.text2d(25, 30, "100x60 PLATE")
"""
    art = execute_cad_script(code)
    assert art.stl_bytes is None
    assert art.stats["has_2d"] is True
    assert art.stats["entities_2d"] == 6
    assert b"CIRCLE" in art.dxf_bytes
    assert "<circle" in art.blueprint_svg


def test_loft_profile_and_wheel_produce_watertight_solids() -> None:
    code = """
cad.set_title("Loft & Wheel Test")
body = cad.loft_profile([
    (-65, 52, 8, 24, 0.88),
    (-25, 62, 8, 40, 0.70),
    (15, 62, 8, 40, 0.70),
    (45, 58, 8, 22, 0.85),
    (68, 46, 8, 16, 0.90),
])
axle = cad.cylinder(radius=3.5, height=62, center=True).rotate(90, 0, 0)
w = cad.wheel(outer_r=13.5, width=9.5, spokes=5)
car = body + axle.translate(38, 0, 13.5) + w.translate(38, 30, 13.5) + w.translate(38, -30, 13.5)
cad.set_result(car)
"""
    art = execute_cad_script(code)
    assert art.stats["watertight"] is True
    assert art.stats["triangles"] > 800


def test_cad_sandbox_blocks_imports_and_dunders() -> None:
    with pytest.raises(CADSecurityError):
        execute_cad_script("import os\ncad.box(10,10,10)")
    with pytest.raises(CADSecurityError):
        execute_cad_script("x = ().__class__.__bases__")


def test_opencascade_brep_ops_step_export_and_import() -> None:
    from backend.cad.brep import get_kernel_status, import_cad_bytes

    status = get_kernel_status()
    assert status["opencascade_available"] is True
    assert "step" in status["formats_export"]

    code = """
cad.set_title("OpenCASCADE B-Rep Engineering Part")
base = cad.box(60, 40, 22, center=True)
base = cad.fillet(base, 3.0)
base = cad.chamfer(base, 1.0)
hollow = cad.shell(cad.box(34, 24, 18, center=True).translate(0, 0, 20), thickness=2.5)
lathe = cad.revolve([(5, 0), (14, 0), (12, 12), (8, 18), (5, 18)], angle=360).translate(42, 0, 0)
cad.part(base, material="alloy", name="base_flange")
cad.part(hollow, material="paint_blue", name="shelled_box")
cad.part(lathe, material="chrome", name="revolved_hub")
"""
    art = execute_cad_script(code)
    assert art.stats["watertight"] is True
    assert art.stats["has_step"] is True
    assert art.step_bytes is not None
    assert b"ISO-10303-21;" in art.step_bytes
    assert b"ADVANCED_FACE" in art.step_bytes
    assert isinstance(art.stats["center_of_mass_mm"], list) and len(art.stats["center_of_mass_mm"]) == 3
    assert "aluminum_6061" in art.stats["material_masses_g"]
    assert "steel_304" in art.stats["material_masses_g"]
    assert len(art.stats["part_names"]) == 3

    # Round-trip STEP import
    mesh, brep_shape = import_cad_bytes(art.step_bytes, "test_part.step")
    assert brep_shape is not None
    assert len(mesh.faces) > 20


def test_sketch_to_3d_extrude_and_revolve() -> None:
    import asyncio
    from backend.cad.engine import CADStudioEngine

    eng = CADStudioEngine(lmstudio=None)  # type: ignore[arg-type]
    proj = asyncio.run(
        eng.build_from_sketch(
            title="Test Sketch Flange",
            plane="XY",
            operation="extrude",
            depth=15.0,
            bevel=1.2,
            shapes=[
                {"type": "rect", "x": -30, "y": -20, "w": 60, "h": 40, "mode": "add"},
                {"type": "circle", "cx": 0, "cy": 0, "r": 8, "mode": "cut"},
                {"type": "slot", "cx": 18, "cy": 0, "length": 14, "width": 6, "mode": "cut"},
            ],
        )
    )
    try:
        assert proj["stats"]["has_3d"] is True
        assert proj["stats"]["watertight"] is True
        assert "step" in proj["exports"]
        assert len(proj["parameters"]) >= 2
    finally:
        eng.delete_project(proj["id"])

    rev = asyncio.run(
        eng.build_from_sketch(
            title="Test Revolved Pulley",
            plane="XY",
            operation="revolve",
            depth=20.0,
            bevel=0.5,
            shapes=[
                {"type": "rect", "x": 6, "y": 0, "w": 18, "h": 12, "mode": "add"},
                {"type": "rect", "x": 6, "y": 12, "w": 10, "h": 14, "mode": "add"},
            ],
        )
    )
    try:
        assert rev["stats"]["has_3d"] is True
        assert rev["stats"]["watertight"] is True
        assert "step" in rev["exports"]
    finally:
        eng.delete_project(rev["id"])


def test_enhance_prompt_rejects_empty_input() -> None:
    import asyncio
    from backend.cad.engine import CADStudioEngine

    eng = CADStudioEngine(lmstudio=None)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        asyncio.run(eng.enhance_prompt(prompt="   "))


def test_sculpt_vehicle_styles_are_single_solid_watertight_and_multimaterial() -> None:
    for st in ("hypercar", "sports", "cyber_suv", "formula", "hovercar"):
        art = execute_cad_script(f'cad.set_title("Test {st}")\ncad.sculpt_vehicle(style="{st}")\n')
        assert art.stats["watertight"] is True, f"{st} not watertight"
        assert art.stats["connected_components"] == 1, f"{st} has {art.stats['connected_components']} components"
        assert art.stats["material_parts"] >= 5, f"{st} missing PBR materials"
        assert art.stats["has_step"] is True


def test_sculpt_train_and_aircraft_plus_4view_render_and_gen3d_guardrail() -> None:
    import asyncio
    from backend.cad.gen3d import generate_open_source_3d_mesh, list_gen3d_providers
    from backend.cad.vision_critic import render_4view_contact_sheet

    for st in ("steam", "diesel", "bullet"):
        art = execute_cad_script(f'cad.set_title("Train {st}")\ncad.sculpt_train(style="{st}", cars=1)\n')
        assert art.stats["watertight"] is True, f"train {st} not watertight"
        assert art.stats["connected_components"] == 1, f"train {st} has {art.stats['connected_components']} comps"
        assert art.stats["material_parts"] >= 4

    jet = execute_cad_script('cad.set_title("Jet")\ncad.sculpt_aircraft(style="stealth_jet")\n')
    assert jet.stats["watertight"] is True
    assert jet.stats["connected_components"] == 1

    # Verify fast pure-NumPy/PIL 4-view PBR contact sheet PNG renderer
    png = render_4view_contact_sheet(jet.glb_bytes, jet.stl_bytes, title="Jet", dims_str="165x120x34mm")
    assert png is not None and png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 4000

    # Verify Generative 3D provider list & strict Offline privacy guardrail
    provs = list_gen3d_providers()
    assert any(p["id"] == "hunyuan3d_2" for p in provs)
    assert any(p["id"] == "custom_local" for p in provs)
    with pytest.raises(ValueError, match="Online Web Access"):
        asyncio.run(
            generate_open_source_3d_mesh(
                provider_id="hunyuan3d_2",
                prompt="vintage steam train",
                web_access_enabled=False,
            )
        )


def test_multidomain_sculptors_all_watertight_single_component():
    """All 14 new engineering sculpt styles across tools/motors/diesel/gas/rc must be 100% watertight & 1-component."""
    from backend.cad.dsl import execute_cad_script

    scripts = [
        ("tool_wrench", "cad.sculpt_tool(style='wrench', length=160, size=14)"),
        ("tool_drill", "cad.sculpt_tool(style='drill', length=170, height=140)"),
        ("tool_hammer", "cad.sculpt_tool(style='hammer', length=180, size=75)"),
        ("tool_screwdriver", "cad.sculpt_tool(style='screwdriver', length=175, size=13)"),
        ("emotor_nema", "cad.sculpt_electric_motor(style='nema_stepper', diameter=42, length=48)"),
        ("emotor_bldc", "cad.sculpt_electric_motor(style='bldc_outrunner', diameter=36, length=36)"),
        ("emotor_ac", "cad.sculpt_electric_motor(style='ac_induction', diameter=72, length=130)"),
        ("diesel_i6", "cad.sculpt_diesel_engine(style='inline6_turbo', length=155, width=76, height=96)"),
        ("diesel_v8", "cad.sculpt_diesel_engine(style='v8_marine', length=150, width=96, height=96)"),
        ("gas_v8_blower", "cad.sculpt_gas_engine(style='v8_blower', length=138, width=100, height=105)"),
        ("gas_ohv", "cad.sculpt_gas_engine(style='ohv_single', length=125, width=95, height=100)"),
        ("rc_buggy", "cad.sculpt_rc(style='buggy', length=200, width=120, height=66)"),
        ("rc_crawler", "cad.sculpt_rc(style='crawler', length=205, width=114, height=82)"),
        ("rc_drift", "cad.sculpt_rc(style='drift_car', length=195, width=94, height=52)"),
    ]
    for name, code in scripts:
        art = execute_cad_script(code, defer_heavy_exports=True)
        assert art.stats["watertight"] is True, f"{name} not watertight"
        assert art.stats["connected_components"] == 1, f"{name} has {art.stats['connected_components']} components"
        assert art.stats["triangles"] >= 300, f"{name} too few triangles ({art.stats['triangles']})"
        assert art.stl_bytes and len(art.stl_bytes) > 84, f"{name} missing binary STL"
        assert art.glb_bytes and art.glb_bytes[:4] == b"glTF", f"{name} missing PBR GLB"
        assert art.dxf_bytes and b"ENTITIES" in art.dxf_bytes, f"{name} missing DXF"


def test_fast_compiler_multidomain_and_lazy_step_export(tmp_path, monkeypatch):
    """Fast compiler covers all 6 domains deterministically, falls back cleanly on novel prompts, and lazy STEP works."""
    import asyncio
    from backend.cad.fast_compiler import fast_compile_cad_script, fast_enhance_prompt
    from backend.cad import engine as cad_engine
    from backend.cad.engine import CADStudioEngine

    samples = [
        ("futuristic hypercar length 210mm", "vehicles"),
        ("14mm combination wrench", "tools"),
        ("NEMA 17 stepper motor 42mm", "electric_motors"),
        ("inline 6 turbo diesel engine", "diesel"),
        ("supercharged V8 muscle car gas engine", "gas"),
        ("1/10 RC desert racing buggy", "rc"),
    ]
    for prompt, expected_domain in samples:
        enh = fast_enhance_prompt(prompt)
        assert enh is not None and len(enh["enhanced_prompt"]) >= 80
        intent = fast_compile_cad_script(enh["enhanced_prompt"])
        assert intent is not None and intent.domain == expected_domain
        assert len(intent.code) > 40

    # Novel/abstract mechanical prompts must return None so local LM Studio handles them
    assert fast_compile_cad_script("custom articulated dragon figurine with runes") is None

    # Verify write-behind project cache + lazy on-demand STEP/OBJ generation via real generate_from_prompt fast path
    monkeypatch.setattr(cad_engine, "CAD_PROJECTS_DIR", tmp_path)
    eng = CADStudioEngine(lmstudio=None)  # type: ignore[arg-type]
    proj = asyncio.run(eng.generate_from_prompt(prompt="14mm combination wrench", design_mode="3d_solid"))
    assert proj["stats"]["watertight"] is True
    assert proj["stats"]["connected_components"] == 1
    assert eng.get_project(proj["id"]) is not None
    step_bytes, _, _ = eng.get_export_file(proj["id"], "step")
    assert step_bytes and b"ISO-10303-21" in step_bytes[:200]
    obj_bytes, _, _ = eng.get_export_file(proj["id"], "obj")
    assert obj_bytes and len(obj_bytes) > 200
    eng.delete_project(proj["id"])


def test_composable_engineering_primitives_watertight_and_dfm_ready() -> None:
    """All 13 general-purpose engineering primitives + stack_z/attach produce 100% print & CNC ready solids."""
    primitives = [
        ("flange_plate", "cad.part(cad.flange_plate(outer_r=36, thickness=8, bore_r=12, bolt_count=6), material='alloy')"),
        ("knurled_cylinder", "cad.part(cad.knurled_cylinder(radius=22, height=26, flutes=24, bore_r=4), material='anodized_black')"),
        ("finned_cylinder", "cad.part(cad.finned_cylinder(radius=18, height=44, fin_count=7), material='alloy')"),
        ("clevis_yoke", "cad.part(cad.clevis_yoke(width=44, depth=34, height=48), material='steel')"),
        ("impeller_rotor", "cad.part(cad.impeller_rotor(outer_r=38, hub_r=12, height=26, blades=7), material='titanium')"),
        ("spur_gear_detailed", "cad.part(cad.spur_gear_detailed(teeth=20, module=2.0, thickness=12), material='steel')"),
        ("truss_arm", "cad.part(cad.truss_arm(length=90, width=24, height=18, pockets=4), material='anodized_blue')"),
        ("ribbed_bracket", "cad.part(cad.ribbed_bracket(width=80, depth=60, height=65, gussets=2), material='alloy')"),
        ("duct_ring", "cad.part(cad.duct_ring(outer_r=42, inner_r=36, height=22, struts=4), material='carbon')"),
        ("pipe_elbow", "cad.part(cad.pipe_elbow(radius=6, bend_r=18, angle_deg=90), material='copper')"),
        ("t_slot_table", "cad.part(cad.t_slot_table(width=110, depth=80, height=12, slots=3), material='steel')"),
        ("serrated_jaw", "cad.part(cad.serrated_jaw(width=55, height=20, thickness=8, teeth=8), material='steel')"),
        ("handwheel", "cad.part(cad.handwheel(outer_r=20, spokes=3), material='chrome')"),
    ]
    for name, snippet in primitives:
        art = execute_cad_script(f'cad.set_title("{name}")\n{snippet}\n', defer_heavy_exports=True)
        assert art.stats["watertight"] is True, f"{name} not watertight"
        assert art.stats["connected_components"] == 1, f"{name} has {art.stats['connected_components']} components"
        assert art.stats["print_ready"] is True, f"{name} not print_ready"
        assert art.stats["cnc_ready"] is True, f"{name} not cnc_ready"
        assert len(art.stats["cnc_stock_mm"]) == 3 and all(v > 0 for v in art.stats["cnc_stock_mm"])
        assert art.stats["base_contact_mm2"] >= 0.0

    # Verify stack_z / attach with union=True builds a single-component multi-material CNC assembly + STEP
    asm_code = """
cad.set_title("Stacked Flange & Yoke Assembly")
base = cad.flange_plate(outer_r=36, thickness=10, bore_r=0, bolt_count=6)
post = cad.stack_z(base, cad.finned_cylinder(radius=16, height=34, fin_count=6), overlap=2.5)
ear = cad.box(12, 16, 10, center=True)
base = cad.attach(base, ear, face="+x", overlap=3.0, union=True)
cad.part(base, material="steel", name="base_flange")
cad.part(post, material="alloy", name="finned_column")
"""
    asm = execute_cad_script(asm_code)
    assert asm.stats["watertight"] is True
    assert asm.stats["connected_components"] == 1
    assert asm.stats["print_ready"] is True
    assert asm.stats["cnc_ready"] is True
    assert asm.step_bytes and b"ISO-10303-21;" in asm.step_bytes[:200]


def test_ast_guards_block_discarded_transforms_and_attach_overwrite() -> None:
    from backend.cad.dsl import CADExecutionError

    # Bare immutable transform must raise clear error
    with pytest.raises(CADExecutionError, match="IMMUTABLE"):
        execute_cad_script("p = cad.box(20, 20, 20)\np.rotate(90, 0, 0)\ncad.set_result(p)\n")

    # Destructive overwrite of base via attach() without union=True must raise clear error
    with pytest.raises(CADExecutionError, match="OVERWRITES"):
        execute_cad_script(
            "shell = cad.box(80, 60, 24)\n"
            "ear = cad.box(10, 8, 6)\n"
            "shell = cad.attach(shell, ear, face='+y', overlap=2.0)\n"
            "cad.set_result(shell)\n"
        )

    # Same call with union=True MUST succeed and preserve the full 80x60+ ear span!
    art = execute_cad_script(
        "shell = cad.box(80, 60, 24)\n"
        "ear = cad.box(10, 8, 6)\n"
        "shell = cad.attach(shell, ear, face='+y', overlap=2.0, union=True)\n"
        "cad.set_result(shell)\n",
        defer_heavy_exports=True,
    )
    assert art.stats["watertight"] is True
    assert art.stats["connected_components"] == 1
    assert art.stats["width_mm"] >= 79.0 and art.stats["depth_mm"] >= 65.0


def test_watertight_solid_repair_and_qem_step_export() -> None:
    import trimesh
    from backend.cad.engine import _mesh_to_step_bytes_qem, _repair_to_watertight_solid

    # Create main solid + stray micro-fragment floating far away (mimics raw Hunyuan3D output)
    main_box = trimesh.creation.box(extents=(60.0, 40.0, 25.0))
    main_box.apply_translation((0.0, 0.0, 20.0))
    stray_frag = trimesh.creation.icosphere(subdivisions=1, radius=1.2)
    stray_frag.apply_translation((120.0, 80.0, 50.0))
    dirty = trimesh.util.concatenate([main_box, stray_frag])

    repaired, is_wt, comps = _repair_to_watertight_solid(dirty)
    assert is_wt is True
    assert comps == 1
    assert abs(float(repaired.bounds[0][2])) < 0.05  # Grounded cleanly on z=0
    assert float(repaired.extents[0]) < 65.0  # Stray fragment stripped

    step_bytes = _mesh_to_step_bytes_qem(repaired, target_faces=400)
    assert step_bytes is not None and b"ISO-10303-21;" in step_bytes[:200]


def test_hybrid_freeze_base_mesh_attach_feature_and_desktop_bridge(tmp_path, monkeypatch) -> None:
    """Hybrid Freeze-Base cad.base_mesh() fuses tow hooks / tabs / holes onto sculpted meshes non-destructively."""
    import asyncio
    import trimesh
    from backend.cad import engine as cad_engine
    from backend.cad.engine import CADStudioEngine

    # 1) Direct DSL primitives: tow_hook, mounting_tab, slice_bottom
    prim_code = """
cad.set_title("Tow Hook & Tab Test")
b = cad.box(40, 24, 16, center=False)
hook = cad.attach(b, cad.tow_hook(ring_r=5.5, stem_len=9.0), face="+x", overlap=3.0)
tab = cad.attach(b, cad.mounting_tab(width=14.0, length=12.0, thickness=4.0, hole_r=2.2).rotate(0, 0, 180), face="-x", overlap=3.0)
b = cad.slice_bottom(b, cut_z=1.5)
cad.part(b, material="alloy", name="body")
cad.part(hook, material="paint_red", name="tow_hook")
cad.part(tab, material="steel", name="tab")
"""
    art = execute_cad_script(prim_code, defer_heavy_exports=True)
    assert art.stats["watertight"] is True
    assert art.stats["connected_components"] == 1
    assert art.stats["material_parts"] == 3

    # 2) Hybrid Freeze-Base attach_feature() on an imported STL base mesh
    monkeypatch.setattr(cad_engine, "CAD_PROJECTS_DIR", tmp_path)
    eng = CADStudioEngine(lmstudio=None)  # type: ignore[arg-type]
    raw_stl = trimesh.creation.box(extents=(60.0, 120.0, 40.0)).export(file_type="stl")
    imported = asyncio.run(eng.import_uploaded_file(raw_bytes=raw_stl, filename="sculpted_car.stl"))
    pid = imported["id"]
    try:
        assert (tmp_path / pid / "base_mesh.stl").exists()
        assert "cad.base_mesh()" in imported["code"]

        # Attach a bright red parametric tow hook on the +Y rear face
        edited = asyncio.run(
            eng.attach_feature(
                project_id=pid,
                feature_type="tow_hook",
                x=0.0,
                y=58.0,
                z=14.0,
                nx=0.0,
                ny=1.0,
                nz=0.0,
                size_mm=12.0,
                protrusion_mm=14.0,
                material="paint_red",
            )
        )
        assert edited["stats"]["watertight"] is True
        assert edited["stats"]["connected_components"] == 1
        assert edited["stats"]["material_parts"] == 2
        assert edited["stats"]["depth_mm"] > imported["stats"]["depth_mm"] + 8.0
        param_names = [p["name"] for p in edited["parameters"]]
        assert "f1_ring_r" in param_names and "f1_y" in param_names

        # Desktop CAD bridge detection always returns valid entries including explorer
        apps = eng.detect_desktop_cad_apps()
        assert any(a["id"] == "explorer" and a["installed"] is True for a in apps)
        assert any(a["id"] == "freecad" for a in apps)
        assert any(a["id"] == "blender" for a in apps)
    finally:
        eng.delete_project(pid)



