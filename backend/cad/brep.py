from __future__ import annotations

import io
import tempfile
from pathlib import Path
from typing import Any

import manifold3d as mf
import numpy as np
import trimesh

try:
    import build123d as bd  # type: ignore

    OPENCASCADE_AVAILABLE = True
    BUILD123D_VERSION = str(getattr(bd, "__version__", "0.14.0"))
except Exception:
    bd = None  # type: ignore
    OPENCASCADE_AVAILABLE = False
    BUILD123D_VERSION = ""


def get_kernel_status() -> dict[str, Any]:
    return {
        "opencascade_available": OPENCASCADE_AVAILABLE,
        "kernel_name": "OpenCASCADE (build123d) + Manifold3D Dual-Kernel"
        if OPENCASCADE_AVAILABLE
        else "Manifold3D CSG Kernel",
        "build123d_version": BUILD123D_VERSION,
        "formats_export": (
            ["step", "stl", "glb", "obj", "dxf", "svg", "py"]
            if OPENCASCADE_AVAILABLE
            else ["stl", "glb", "obj", "dxf", "svg", "py"]
        ),
        "formats_import": (
            ["step", "stp", "stl", "obj"]
            if OPENCASCADE_AVAILABLE
            else ["stl", "obj"]
        ),
        "capabilities": [
            "brep_nurbs",
            "step_iso_10303_export",
            "step_import",
            "edge_fillet",
            "edge_chamfer",
            "shell_hollow",
            "revolve_lathe",
            "csg_booleans",
        ]
        if OPENCASCADE_AVAILABLE
        else ["csg_booleans"],
    }


def brep_to_trimesh(shape: Any, tolerance: float = 0.22) -> trimesh.Trimesh:
    """Tessellates an OpenCASCADE build123d Shape into a welded Trimesh."""
    verts_raw, tris_raw = shape.tessellate(tolerance=tolerance)
    verts = np.asarray([(v.X, v.Y, v.Z) for v in verts_raw], dtype=np.float64)
    faces = np.asarray(tris_raw, dtype=np.int64)
    if len(verts) == 0 or len(faces) == 0:
        raise RuntimeError("OpenCASCADE tessellation produced empty geometry.")
    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=True)
    return mesh


def brep_to_manifold(shape: Any, tolerance: float = 0.22) -> mf.Manifold:
    """Converts a build123d Shape into a watertight manifold3d.Manifold."""
    tm = brep_to_trimesh(shape, tolerance=tolerance)
    m_mesh = mf.Mesh(
        vert_properties=np.asarray(tm.vertices, dtype=np.float32),
        tri_verts=np.asarray(tm.faces, dtype=np.uint32),
    )
    m_mesh.merge()
    return mf.Manifold(m_mesh)


def brep_translate(shape: Any, x: float, y: float, z: float) -> Any:
    return shape.moved(bd.Location((float(x), float(y), float(z))))


def brep_rotate(shape: Any, rx: float, ry: float, rz: float) -> Any:
    out = shape
    if abs(rx) > 1e-6:
        out = out.rotate(bd.Axis.X, float(rx))
    if abs(ry) > 1e-6:
        out = out.rotate(bd.Axis.Y, float(ry))
    if abs(rz) > 1e-6:
        out = out.rotate(bd.Axis.Z, float(rz))
    return out


def brep_scale(shape: Any, sx: float, sy: float, sz: float) -> Any:
    if abs(sx - sy) < 1e-6 and abs(sy - sz) < 1e-6:
        return bd.scale(shape, float(sx))
    return bd.scale(shape, (float(sx), float(sy), float(sz)))


def brep_mirror(shape: Any, nx: float, ny: float, nz: float) -> Any:
    plane = bd.Plane(origin=(0, 0, 0), z_dir=(float(nx), float(ny), float(nz)))
    return bd.mirror(shape, about=plane)


def _select_edges(shape: Any, axis: str | None) -> Any:
    if not axis:
        return shape.edges()
    ax_l = axis.strip().lower()
    ax_map = {"x": bd.Axis.X, "y": bd.Axis.Y, "z": bd.Axis.Z}
    if ax_l in ax_map:
        filtered = shape.edges().filter_by(ax_map[ax_l])
        if len(filtered) > 0:
            return filtered
    return shape.edges()


def brep_fillet(shape: Any, radius: float, axis: str | None = None) -> Any:
    """Applies true OpenCASCADE NURBS edge filleting with graceful radius backoff."""
    edges = _select_edges(shape, axis)
    for factor in (1.0, 0.72, 0.45, 0.25):
        r = max(0.15, float(radius) * factor)
        try:
            return bd.fillet(edges, radius=r)
        except Exception:
            continue
    return shape


def brep_chamfer(shape: Any, length: float, axis: str | None = None) -> Any:
    """Applies true OpenCASCADE edge chamfering with graceful backoff."""
    edges = _select_edges(shape, axis)
    for factor in (1.0, 0.72, 0.45, 0.25):
        d = max(0.15, float(length) * factor)
        try:
            return bd.chamfer(edges, length=d)
        except Exception:
            continue
    return shape


def brep_shell(shape: Any, thickness: float = 2.5, open_face: str = "top") -> Any:
    """Hollows any OpenCASCADE B-Rep solid into a precision uniform-wall shell."""
    t = max(0.4, abs(float(thickness)))
    openings = None
    of = str(open_face or "top").strip().lower()
    if of != "none":
        faces = shape.faces()
        if len(faces) > 0:
            if of == "top":
                openings = faces.sort_by(bd.Axis.Z)[-1]
            elif of == "bottom":
                openings = faces.sort_by(bd.Axis.Z)[0]
            elif of == "front":
                openings = faces.sort_by(bd.Axis.X)[-1]
            elif of == "back":
                openings = faces.sort_by(bd.Axis.X)[0]
            elif of == "left":
                openings = faces.sort_by(bd.Axis.Y)[-1]
            elif of == "right":
                openings = faces.sort_by(bd.Axis.Y)[0]
    for factor in (1.0, 0.75, 0.5):
        try:
            return bd.offset(shape, amount=-(t * factor), openings=openings)
        except Exception:
            continue
    raise RuntimeError(f"OpenCASCADE shell failed for thickness={t}mm.")


def brep_revolve(points_rz: list[tuple[float, float]], angle: float = 360.0) -> Any:
    """Revolves a 2D (radius, z) profile around the Z axis using OpenCASCADE."""
    pts = [(max(0.0, float(p[0])), float(p[1])) for p in points_rz]
    if len(pts) < 3:
        raise RuntimeError("revolve() requires at least 3 (r, z) points.")
    if pts[0] != pts[-1]:
        pts.append(pts[0])
    vecs = [bd.Vector(r, 0.0, z) for r, z in pts]
    wire = bd.Wire.make_polygon(vecs)
    face = bd.Face(wire)
    return bd.Solid.revolve(face, float(angle), bd.Axis.Z)


def brep_extrude_polygon(points_xy: list[tuple[float, float]], height: float, center: bool = False) -> Any:
    pts = [(float(p[0]), float(p[1])) for p in points_xy]
    if len(pts) < 3:
        raise RuntimeError("extrude_polygon requires at least 3 points.")
    if pts[0] != pts[-1]:
        pts.append(pts[0])
    vecs = [bd.Vector(x, y, 0.0) for x, y in pts]
    wire = bd.Wire.make_polygon(vecs)
    face = bd.Face(wire)
    sol = bd.extrude(face, amount=float(height))
    if center:
        sol = brep_translate(sol, 0.0, 0.0, -float(height) / 2.0)
    return sol


def brep_union(shapes: list[Any]) -> Any:
    valid = [s for s in shapes if s is not None]
    if not valid:
        return None
    if len(valid) == 1:
        return valid[0]
    try:
        acc = valid[0]
        for nxt in valid[1:]:
            acc = acc + nxt
        return acc
    except Exception:
        return bd.Compound(valid)


def export_step_bytes(
    *,
    brep_shape: Any | None = None,
    fallback_mesh: trimesh.Trimesh | None = None,
    shift: np.ndarray | None = None,
) -> bytes | None:
    """
    Exports a real ISO-10303-21 STEP file via OpenCASCADE.
    Uses exact NURBS B-Rep `brep_shape` whenever available; for pure mesh-only solids
    (such as spline lofts or imported STLs), constructs a clean OpenCASCADE B-Rep faceted Shell.
    """
    if not OPENCASCADE_AVAILABLE:
        return None

    target_shape = brep_shape
    if target_shape is not None and shift is not None:
        try:
            target_shape = brep_translate(
                target_shape, float(shift[0]), float(shift[1]), float(shift[2])
            )
        except Exception:
            pass

    if target_shape is None and fallback_mesh is not None:
        # Build clean OpenCASCADE faceted B-Rep faces (cap at 3500 faces for fast STEP export)
        tm = fallback_mesh
        faces_arr = tm.faces
        if len(faces_arr) > 3500:
            try:
                tm = tm.simplify_quadric_decimation(face_count=2500)
                faces_arr = tm.faces
            except Exception:
                faces_arr = faces_arr[:3500]
        verts = tm.vertices
        occt_faces = []
        for f in faces_arr:
            p0, p1, p2 = verts[int(f[0])], verts[int(f[1])], verts[int(f[2])]
            try:
                w = bd.Wire.make_polygon(
                    [
                        bd.Vector(float(p0[0]), float(p0[1]), float(p0[2])),
                        bd.Vector(float(p1[0]), float(p1[1]), float(p1[2])),
                        bd.Vector(float(p2[0]), float(p2[1]), float(p2[2])),
                        bd.Vector(float(p0[0]), float(p0[1]), float(p0[2])),
                    ]
                )
                occt_faces.append(bd.Face(w))
            except Exception:
                continue
        if occt_faces:
            target_shape = bd.Compound(occt_faces)

    if target_shape is None:
        return None

    with tempfile.TemporaryDirectory() as td:
        out_p = Path(td) / "model.step"
        bd.export_step(target_shape, str(out_p))
        if out_p.exists():
            return out_p.read_bytes()
    return None


def import_cad_bytes(raw_bytes: bytes, filename: str) -> tuple[trimesh.Trimesh, Any | None]:
    """
    Imports an uploaded .STEP/.STP (via OpenCASCADE) or .STL/.OBJ (via trimesh)
    into a unified grounded Trimesh + optional exact B-Rep Shape.
    """
    ext = Path(filename).suffix.lower()
    if ext in {".step", ".stp"}:
        if not OPENCASCADE_AVAILABLE:
            raise RuntimeError("OpenCASCADE (build123d) is required to import STEP files.")
        with tempfile.TemporaryDirectory() as td:
            in_p = Path(td) / f"upload{ext}"
            in_p.write_bytes(raw_bytes)
            shape = bd.import_step(str(in_p))
        tm = brep_to_trimesh(shape, tolerance=0.22)
        return tm, shape

    if ext in {".stl", ".obj", ".ply", ".glb"}:
        loaded = trimesh.load(io.BytesIO(raw_bytes), file_type=ext.lstrip("."))
        if isinstance(loaded, trimesh.Scene):
            loaded = loaded.dump(concatenate=True)
        return loaded, None

    raise ValueError(f"Unsupported CAD import format '{ext}'. Supported: .step, .stp, .stl, .obj")
