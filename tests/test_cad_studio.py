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
