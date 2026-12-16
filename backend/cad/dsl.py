from __future__ import annotations

import ast
import atexit
import io
import math
import re
import struct
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import ezdxf
import manifold3d as mf
import numpy as np
import trimesh
from trimesh.visual.material import PBRMaterial

from backend.cad import brep as _brep

# Prototype cache for identical multi-material wheels (4 identical wheels per vehicle/RC -> O(1) translate)
_WHEEL_PROTO_CACHE: dict[tuple[float, float, float, int, bool], tuple[mf.Manifold, mf.Manifold]] = {}
atexit.register(_WHEEL_PROTO_CACHE.clear)


def _fast_stl_bytes(mesh: trimesh.Trimesh) -> bytes:
    """Ultra-fast IEEE-754 binary STL serializer (~0.3ms vs ~2.5ms trimesh.export)."""
    tris = np.asarray(mesh.triangles, dtype=np.float32)
    n = len(tris)
    v0 = tris[:, 0]
    cross = np.cross(tris[:, 1] - v0, tris[:, 2] - v0)
    norms = np.linalg.norm(cross, axis=1, keepdims=True)
    normals = np.divide(cross, norms, out=np.zeros_like(cross), where=norms > 1e-12)
    stl_dtype = np.dtype([("normal", "<f4", (3,)), ("verts", "<f4", (3, 3)), ("attr", "<u2")])
    buf = np.empty(n, dtype=stl_dtype)
    buf["normal"] = normals
    buf["verts"] = tris
    buf["attr"] = 0
    header = b"Penelope CAD Studio Binary STL".ljust(80, b"\x00")
    return header + struct.pack("<I", n) + buf.tobytes()


ENGINEERING_MATERIALS: list[dict[str, Any]] = [
    {"id": "pla", "name": "PLA Filament (FDM)", "density_g_cm3": 1.24, "yield_mpa": 50, "cost_per_kg": 20.0, "infill_factor": 0.28, "category": "3D Print"},
    {"id": "petg", "name": "PETG Filament (FDM)", "density_g_cm3": 1.27, "yield_mpa": 53, "cost_per_kg": 24.0, "infill_factor": 0.28, "category": "3D Print"},
    {"id": "abs", "name": "ABS Engineering Plastic", "density_g_cm3": 1.04, "yield_mpa": 43, "cost_per_kg": 25.0, "infill_factor": 0.30, "category": "3D Print"},
    {"id": "aluminum_6061", "name": "Aluminum 6061-T6 (CNC)", "density_g_cm3": 2.70, "yield_mpa": 276, "cost_per_kg": 8.5, "infill_factor": 1.0, "category": "Metal"},
    {"id": "steel_304", "name": "Stainless Steel 304 (CNC)", "density_g_cm3": 8.00, "yield_mpa": 215, "cost_per_kg": 6.0, "infill_factor": 1.0, "category": "Metal"},
    {"id": "titanium_ti64", "name": "Titanium Ti-6Al-4V", "density_g_cm3": 4.43, "yield_mpa": 880, "cost_per_kg": 65.0, "infill_factor": 1.0, "category": "Metal"},
    {"id": "carbon_fiber", "name": "Carbon Fiber Composite", "density_g_cm3": 1.55, "yield_mpa": 600, "cost_per_kg": 45.0, "infill_factor": 1.0, "category": "Composite"},
    {"id": "oak_wood", "name": "Hardwood Oak (CNC)", "density_g_cm3": 0.75, "yield_mpa": 40, "cost_per_kg": 12.0, "infill_factor": 1.0, "category": "Wood"},
]


CAD_MATERIALS: dict[str, dict[str, Any]] = {
    "paint": {"rgba": [195, 22, 26, 255], "metallic": 0.52, "roughness": 0.22},
    "paint_red": {"rgba": [195, 22, 26, 255], "metallic": 0.52, "roughness": 0.22},
    "paint_blue": {"rgba": [24, 78, 216, 255], "metallic": 0.56, "roughness": 0.22},
    "paint_emerald": {"rgba": [10, 150, 102, 255], "metallic": 0.50, "roughness": 0.24},
    "paint_silver": {"rgba": [190, 200, 212, 255], "metallic": 0.80, "roughness": 0.18},
    "paint_orange": {"rgba": [234, 88, 12, 255], "metallic": 0.48, "roughness": 0.24},
    "paint_black": {"rgba": [10, 11, 14, 255], "metallic": 0.42, "roughness": 0.22},
    # Precision CNC & industrial engineering showroom finishes
    "alloy": {"rgba": [218, 226, 236, 255], "metallic": 0.90, "roughness": 0.20},
    "steel": {"rgba": [172, 180, 190, 255], "metallic": 0.92, "roughness": 0.24},
    "titanium": {"rgba": [132, 140, 152, 255], "metallic": 0.88, "roughness": 0.28},
    "chrome": {"rgba": [242, 247, 255, 255], "metallic": 0.98, "roughness": 0.08},
    "brass": {"rgba": [216, 174, 68, 255], "metallic": 0.92, "roughness": 0.20},
    "copper": {"rgba": [212, 116, 72, 255], "metallic": 0.92, "roughness": 0.22},
    "anodized_blue": {"rgba": [28, 108, 228, 255], "metallic": 0.78, "roughness": 0.22},
    "anodized_red": {"rgba": [205, 34, 42, 255], "metallic": 0.78, "roughness": 0.22},
    "anodized_gold": {"rgba": [224, 178, 48, 255], "metallic": 0.84, "roughness": 0.20},
    "anodized_black": {"rgba": [26, 30, 38, 255], "metallic": 0.65, "roughness": 0.30},
    "matte_white": {"rgba": [238, 242, 248, 255], "metallic": 0.06, "roughness": 0.42},
    "matte_gray": {"rgba": [112, 120, 134, 255], "metallic": 0.12, "roughness": 0.55},
    "wood_oak": {"rgba": [168, 118, 68, 255], "metallic": 0.04, "roughness": 0.72},
    # True linear-calibrated dark values so glTF PBR renders jet-black rubber & satin carbon (not washed gray)
    "rubber": {"rgba": [16, 18, 22, 255], "metallic": 0.02, "roughness": 0.88},
    "glass": {"rgba": [16, 32, 54, 255], "metallic": 0.20, "roughness": 0.06},
    "carbon": {"rgba": [24, 28, 36, 255], "metallic": 0.32, "roughness": 0.42},
    "headlight": {"rgba": [248, 252, 255, 255], "metallic": 0.10, "roughness": 0.10, "emissive": [0.90, 0.95, 1.0]},
    "taillight": {"rgba": [245, 32, 32, 255], "metallic": 0.15, "roughness": 0.14, "emissive": [0.98, 0.10, 0.10]},
}


class CADSecurityError(RuntimeError):
    """Raised if a generated CAD script attempts unsafe operations."""


class CADExecutionError(RuntimeError):
    """Raised when a CAD script fails to produce valid geometry."""


class Solid:
    """
    Dual-kernel CAD Solid carrying BOTH a fast watertight manifold3d.Manifold AND
    (whenever constructed from exact primitives/B-Rep ops) a live OpenCASCADE NURBS Shape
    for true edge filleting, chamfering, shelling, revolving, and ISO-10303 STEP export.
    """

    def __init__(self, manifold: mf.Manifold, brep: Any | None = None) -> None:
        self._m = manifold
        self._brep = brep

    @property
    def bounds(self) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        bb = self._m.bounding_box()
        return ((float(bb[0]), float(bb[1]), float(bb[2])), (float(bb[3]), float(bb[4]), float(bb[5])))

    @property
    def size(self) -> tuple[float, float, float]:
        bmin, bmax = self.bounds
        return (bmax[0] - bmin[0], bmax[1] - bmin[1], bmax[2] - bmin[2])

    @property
    def z_min(self) -> float:
        return self.bounds[0][2]

    @property
    def z_max(self) -> float:
        return self.bounds[1][2]

    def translate(self, x: float = 0.0, y: float = 0.0, z: float = 0.0) -> "Solid":
        nb = None
        if self._brep is not None and _brep.OPENCASCADE_AVAILABLE:
            try:
                nb = _brep.brep_translate(self._brep, x, y, z)
            except Exception:
                nb = None
        return Solid(self._m.translate((float(x), float(y), float(z))), brep=nb)

    def rotate(self, rx: float = 0.0, ry: float = 0.0, rz: float = 0.0) -> "Solid":
        nb = None
        if self._brep is not None and _brep.OPENCASCADE_AVAILABLE:
            try:
                nb = _brep.brep_rotate(self._brep, rx, ry, rz)
            except Exception:
                nb = None
        return Solid(self._m.rotate((float(rx), float(ry), float(rz))), brep=nb)

    def scale(self, sx: float, sy: float | None = None, sz: float | None = None) -> "Solid":
        if sy is None:
            sy = sx
        if sz is None:
            sz = sx
        nb = None
        if self._brep is not None and _brep.OPENCASCADE_AVAILABLE:
            try:
                nb = _brep.brep_scale(self._brep, sx, sy, sz)
            except Exception:
                nb = None
        return Solid(self._m.scale((float(sx), float(sy), float(sz))), brep=nb)

    def mirror(self, nx: float = 1.0, ny: float = 0.0, nz: float = 0.0) -> "Solid":
        nb = None
        if self._brep is not None and _brep.OPENCASCADE_AVAILABLE:
            try:
                nb = _brep.brep_mirror(self._brep, nx, ny, nz)
            except Exception:
                nb = None
        return Solid(self._m.mirror((float(nx), float(ny), float(nz))), brep=nb)

    @staticmethod
    def _brep_face_count(shape: Any) -> int:
        try:
            return len(shape.faces())
        except Exception:
            return 9999

    def fillet(self, radius: float, axis: str | None = None) -> "Solid":
        if (
            self._brep is not None
            and _brep.OPENCASCADE_AVAILABLE
            and self._m.num_tri() <= 6000
            and self._brep_face_count(self._brep) <= 120
        ):
            try:
                nb = _brep.brep_fillet(self._brep, float(radius), axis=axis)
                return Solid(_brep.brep_to_manifold(nb), brep=nb)
            except Exception:
                pass
        return self

    def chamfer(self, length: float, axis: str | None = None) -> "Solid":
        if (
            self._brep is not None
            and _brep.OPENCASCADE_AVAILABLE
            and self._m.num_tri() <= 6000
            and self._brep_face_count(self._brep) <= 120
        ):
            try:
                nb = _brep.brep_chamfer(self._brep, float(length), axis=axis)
                return Solid(_brep.brep_to_manifold(nb), brep=nb)
            except Exception:
                pass
        return self

    def shell(self, thickness: float = 2.5, open_face: str = "top") -> "Solid":
        if (
            self._brep is not None
            and _brep.OPENCASCADE_AVAILABLE
            and self._m.num_tri() <= 4000
            and self._brep_face_count(self._brep) <= 80
        ):
            try:
                nb = _brep.brep_shell(self._brep, thickness=float(thickness), open_face=open_face)
                return Solid(_brep.brep_to_manifold(nb), brep=nb)
            except Exception:
                pass
        return self

    def union(self, *others: "Solid") -> "Solid":
        m = self._m
        nb = self._brep
        for o in others:
            if isinstance(o, Solid):
                m = m + o._m
                if (
                    nb is not None
                    and o._brep is not None
                    and _brep.OPENCASCADE_AVAILABLE
                    and (self._brep_face_count(nb) + self._brep_face_count(o._brep)) <= 160
                ):
                    try:
                        nb = nb + o._brep
                    except Exception:
                        nb = None
                else:
                    nb = None
        return Solid(m, brep=nb)

    def cut(self, *others: "Solid") -> "Solid":
        m = self._m
        nb = self._brep
        for o in others:
            if isinstance(o, Solid):
                m = m - o._m
                if (
                    nb is not None
                    and o._brep is not None
                    and _brep.OPENCASCADE_AVAILABLE
                    and (self._brep_face_count(nb) + self._brep_face_count(o._brep)) <= 160
                ):
                    try:
                        nb = nb - o._brep
                    except Exception:
                        nb = None
                else:
                    nb = None
        return Solid(m, brep=nb)

    def intersect(self, *others: "Solid") -> "Solid":
        m = self._m
        nb = self._brep
        for o in others:
            if isinstance(o, Solid):
                m = m ^ o._m
                if (
                    nb is not None
                    and o._brep is not None
                    and _brep.OPENCASCADE_AVAILABLE
                    and (self._brep_face_count(nb) + self._brep_face_count(o._brep)) <= 160
                ):
                    try:
                        nb = nb & o._brep
                    except Exception:
                        nb = None
                else:
                    nb = None
        return Solid(m, brep=nb)

    def __add__(self, other: "Solid") -> "Solid":
        return self.union(other)

    def __sub__(self, other: "Solid") -> "Solid":
        return self.cut(other)

    def __and__(self, other: "Solid") -> "Solid":
        return self.intersect(other)

    def to_trimesh(self) -> trimesh.Trimesh:
        mesh = self._m.to_mesh()
        verts = np.asarray(mesh.vert_properties[:, :3], dtype=np.float64)
        faces = np.asarray(mesh.tri_verts, dtype=np.int64)
        if len(verts) == 0 or len(faces) == 0:
            raise CADExecutionError("Resulting 3D solid is empty (0 triangles).")
        return trimesh.Trimesh(vertices=verts, faces=faces, process=False)


class PenelopeCAD:
    """
    Parametric 3D solid + 2D engineering drawing DSL for Penelope CAD Studio.
    All dimensions are in millimeters (mm). Z is up.
    """

    def __init__(self, base_mesh_path: Path | str | None = None) -> None:
        self._result: Solid | None = None
        self._parts: list[Solid] = []
        self._labeled_parts: list[tuple[str, str, Solid]] = []  # (name, material, solid)
        self._wheel_clearances: list[Solid] = []
        self._entities_2d: list[dict[str, Any]] = []
        self._title: str = "Penelope CAD Model"
        self._fast_manifold_mode: bool = False
        self._base_mesh_path: Path | None = Path(base_mesh_path) if base_mesh_path else None
        self._base_mesh_cache: Solid | None = None
        self._has_base_mesh: bool = False

    def base_mesh(self) -> Solid:
        """
        Loads the project's frozen high-detail sculpted base mesh (`base_mesh.stl`) as an editable
        watertight Solid so you can non-destructively add parametric attachments (`base + tow_hook`)
        or precision cuts (`base - hole`) without regenerating or mutating the sculpted base!
        """
        if self._base_mesh_cache is not None:
            self._has_base_mesh = True
            return self._base_mesh_cache
        if not self._base_mesh_path or not self._base_mesh_path.exists():
            raise CADExecutionError(
                "No frozen base mesh exists for this project. Use `cad.base_mesh()` only when refining an AI-sculpted or imported 3D model."
            )
        loaded = trimesh.load(str(self._base_mesh_path), file_type="stl")
        if isinstance(loaded, trimesh.Scene):
            loaded = loaded.dump(concatenate=True)
        if not isinstance(loaded, trimesh.Trimesh) or len(loaded.faces) == 0:
            raise CADExecutionError("Frozen base mesh is empty or invalid.")
        loaded.merge_vertices()
        m_mesh = mf.Mesh(
            vert_properties=np.asarray(loaded.vertices, dtype=np.float32),
            tri_verts=np.asarray(loaded.faces, dtype=np.uint32),
        )
        m_solid = mf.Manifold(m_mesh)
        if m_solid.num_tri() == 0:
            raise CADExecutionError("Frozen base mesh could not be loaded as a watertight Manifold solid.")
        self._base_mesh_cache = Solid(m_solid)
        self._has_base_mesh = True
        return self._base_mesh_cache

    def tow_hook(
        self,
        ring_r: float = 5.5,
        tube_r: float = 1.9,
        stem_len: float = 9.0,
        bracket_w: float = 11.0,
        bracket_h: float = 7.5,
        bracket_t: float = 3.5,
    ) -> Solid:
        """
        Precision CNC/forged tow hook extending along +X: mounting flange bracket at x=0,
        solid cylindrical stem along +X, and heavy torus recovery ring at the tip.
        """
        rr = max(2.5, float(ring_r))
        tr = max(0.9, min(float(tube_r), rr * 0.45))
        sl = max(3.0, float(stem_len))
        bw = max(6.0, float(bracket_w))
        bh = max(4.5, float(bracket_h))
        bt = max(2.0, float(bracket_t))
        bracket = self.rounded_box(bt, bw, bh, r=min(1.2, bt * 0.35), center=True).translate(bt * 0.5, 0.0, 0.0)
        stem = self.cylinder(radius=tr * 1.12, height=sl + bt * 0.6, segments=24, center=True).rotate(0, 90, 0).translate(bt * 0.5 + sl * 0.5, 0.0, 0.0)
        ring = self.torus(rr, tr, major_seg=32, minor_seg=16).translate(bt * 0.5 + sl + rr - tr * 0.5, 0.0, 0.0)
        return self.union(bracket, stem, ring)

    def mounting_tab(
        self,
        width: float = 16.0,
        length: float = 14.0,
        thickness: float = 4.0,
        hole_r: float = 2.2,
    ) -> Solid:
        """Rounded mounting ear/tab extending along +X with a centered vertical bolt clearance hole."""
        w = max(6.0, float(width))
        l = max(6.0, float(length))
        th = max(2.0, float(thickness))
        hr = max(0.0, min(float(hole_r), min(w, l) * 0.36))
        tab = self.rounded_box(l, w, th, r=min(w * 0.42, l * 0.42), center=True).translate(l * 0.5, 0.0, 0.0)
        if hr > 0.3:
            hole = self.cylinder(radius=hr, height=th + 6.0, segments=24, center=True).translate(l * 0.62, 0.0, 0.0)
            tab = tab - hole
        return tab

    def slice_bottom(self, solid: Solid, cut_z: float = 2.0) -> Solid:
        """Slices `cut_z` mm off the bottom of `solid` to create a wide, flat 3D-printable base resting on z=0."""
        bmin, bmax = solid.bounds
        cz = max(0.2, min(float(cut_z), (bmax[2] - bmin[2]) * 0.45))
        span_x = (bmax[0] - bmin[0]) + 40.0
        span_y = (bmax[1] - bmin[1]) + 40.0
        cutter_h = cz + 20.0
        cx = (bmin[0] + bmax[0]) * 0.5
        cy = (bmin[1] + bmax[1]) * 0.5
        cutter = self.box(span_x, span_y, cutter_h, center=True).translate(cx, cy, bmin[2] + cz - cutter_h * 0.5)
        sliced = solid - cutter
        return sliced.translate(0.0, 0.0, -sliced.z_min)

    @contextmanager
    def _fast_manifold(self):
        prev = self._fast_manifold_mode
        self._fast_manifold_mode = True
        try:
            yield
        finally:
            self._fast_manifold_mode = prev

    def set_title(self, title: str) -> None:
        self._title = str(title).strip()[:80] or self._title

    def set_result(self, solid: Solid) -> Solid:
        if not isinstance(solid, Solid):
            raise CADExecutionError("set_result() expects a Solid object.")
        self._result = solid
        return solid

    def add(self, solid: Solid, material: str = "paint", name: str = "") -> Solid:
        return self.part(solid, material=material, name=name)

    def from_brep(
        self,
        shape: Any,
        *,
        material: str = "alloy",
        name: str = "",
        register: bool = True,
    ) -> Solid:
        """
        Converts ANY OpenCASCADE build123d Part / Solid / Compound / BuildPart context
        directly into a watertight Penelope Solid carrying live NURBS B-Rep for true .STEP export!
        """
        if not _brep.OPENCASCADE_AVAILABLE:
            raise CADExecutionError("OpenCASCADE build123d kernel is not available.")
        obj = getattr(shape, "part", shape)
        m = _brep.brep_to_manifold(obj)
        sol = Solid(m, brep=obj)
        if register:
            self.part(sol, material=material, name=name)
        return sol

    def part(self, solid: Solid, material: str = "paint", name: str = "") -> Solid:
        """
        Registers a semantic colored/PBR solid part (e.g., material='paint'|'rubber'|'alloy'|'glass'|'headlight'|'taillight'|'carbon'|'chrome').
        All registered parts automatically combine into BOTH the single watertight STL and the multi-material PBR GLB preview!
        Calling with an existing `name` replaces that part cleanly.
        """
        if not isinstance(solid, Solid):
            raise CADExecutionError("cad.part() expects a Solid object.")
        mat_key = str(material or "paint").strip().lower()
        if mat_key not in CAD_MATERIALS:
            mat_key = "paint"
        part_name = str(name or f"{mat_key}_{len(self._labeled_parts) + 1}")
        for idx, (existing_name, _, _) in enumerate(self._labeled_parts):
            if name and existing_name == part_name:
                self._labeled_parts[idx] = (part_name, mat_key, solid)
                self._parts = [s for _, _, s in self._labeled_parts]
                return solid
        self._labeled_parts.append((part_name, mat_key, solid))
        self._parts.append(solid)
        return solid

    # --- 3D Primitives (Dual-Kernel: OpenCASCADE B-Rep + Manifold3D) ---

    def box(self, w: float, d: float, h: float, center: bool = True) -> Solid:
        fw, fd, fh = float(w), float(d), float(h)
        m = mf.Manifold.cube((fw, fd, fh), center=bool(center))
        b = None
        if _brep.OPENCASCADE_AVAILABLE and not self._fast_manifold_mode:
            try:
                b = _brep.bd.Box(fw, fd, fh)
                if not center:
                    b = _brep.brep_translate(b, fw / 2.0, fd / 2.0, fh / 2.0)
            except Exception:
                b = None
        return Solid(m, brep=b)

    def rounded_box(
        self,
        w: float,
        d: float,
        h: float,
        r: float = 3.0,
        segments: int = 16,
        center: bool = True,
    ) -> Solid:
        w, d, h = float(w), float(d), float(h)
        rad = max(0.1, min(float(r), min(w, d) / 2.0 - 0.05))
        pts: list[tuple[float, float]] = []
        hw, hd = w / 2.0, d / 2.0
        corners = [
            (hw - rad, hd - rad, 0.0, math.pi / 2.0),
            (-hw + rad, hd - rad, math.pi / 2.0, math.pi),
            (-hw + rad, -hd + rad, math.pi, 1.5 * math.pi),
            (hw - rad, -hd + rad, 1.5 * math.pi, 2.0 * math.pi),
        ]
        per_c = max(4, segments // 4)
        for cx, cy, a0, a1 in corners:
            for i in range(per_c + 1):
                a = a0 + (a1 - a0) * (i / per_c)
                pts.append((cx + rad * math.cos(a), cy + rad * math.sin(a)))
        cs = mf.CrossSection([pts])
        m = mf.Manifold.extrude(cs, h)
        if center:
            m = m.translate((0.0, 0.0, -h / 2.0))
        b = None
        if _brep.OPENCASCADE_AVAILABLE and not self._fast_manifold_mode:
            try:
                b_raw = _brep.bd.Box(w, d, h)
                if not center:
                    b_raw = _brep.brep_translate(b_raw, w / 2.0, d / 2.0, h / 2.0)
                b = _brep.brep_fillet(b_raw, rad, axis="z")
            except Exception:
                b = None
        return Solid(m, brep=b)

    def cylinder(
        self,
        radius: float | None = None,
        height: float = 10.0,
        *,
        r: float | None = None,
        d: float | None = None,
        h: float | None = None,
        segments: int = 48,
        center: bool = True,
    ) -> Solid:
        rad = float(radius if radius is not None else (r if r is not None else (d / 2.0 if d is not None else 5.0)))
        ht = float(h if h is not None else height)
        m = mf.Manifold.cylinder(ht, rad, rad, max(12, int(segments)), bool(center))
        b = None
        if _brep.OPENCASCADE_AVAILABLE and not self._fast_manifold_mode:
            try:
                b = _brep.bd.Cylinder(radius=rad, height=ht)
                if not center:
                    b = _brep.brep_translate(b, 0.0, 0.0, ht / 2.0)
            except Exception:
                b = None
        return Solid(m, brep=b)

    def cone(
        self,
        r1: float,
        r2: float,
        height: float,
        segments: int = 48,
        center: bool = True,
    ) -> Solid:
        fr1, fr2, fh = float(r1), float(r2), float(height)
        m = mf.Manifold.cylinder(fh, fr1, fr2, max(12, int(segments)), bool(center))
        b = None
        if _brep.OPENCASCADE_AVAILABLE and not self._fast_manifold_mode:
            try:
                b = _brep.bd.Cone(bottom_radius=max(0.0, fr1), top_radius=max(0.0, fr2), height=fh)
                if not center:
                    b = _brep.brep_translate(b, 0.0, 0.0, fh / 2.0)
            except Exception:
                b = None
        return Solid(m, brep=b)

    def sphere(self, radius: float | None = None, *, r: float | None = None, segments: int = 36) -> Solid:
        rad = float(radius if radius is not None else (r if r is not None else 10.0))
        m = mf.Manifold.sphere(rad, max(12, int(segments)))
        b = None
        if _brep.OPENCASCADE_AVAILABLE and not self._fast_manifold_mode:
            try:
                b = _brep.bd.Sphere(radius=rad)
            except Exception:
                b = None
        return Solid(m, brep=b)

    def torus(
        self,
        major_r: float,
        minor_r: float,
        major_seg: int = 48,
        minor_seg: int = 24,
    ) -> Solid:
        pts: list[tuple[float, float]] = []
        ms = max(8, int(minor_seg))
        for i in range(ms):
            ang = 2.0 * math.pi * (i / ms)
            pts.append((float(major_r) + float(minor_r) * math.cos(ang), float(minor_r) * math.sin(ang)))
        cs = mf.CrossSection([pts])
        m = mf.Manifold.revolve(cs, max(16, int(major_seg)))
        b = None
        if _brep.OPENCASCADE_AVAILABLE and not self._fast_manifold_mode:
            try:
                b = _brep.bd.Torus(major_radius=float(major_r), minor_radius=float(minor_r))
            except Exception:
                b = None
        return Solid(m, brep=b)

    def extrude_polygon(
        self,
        points: list[tuple[float, float]] | list[list[float]],
        height: float,
        center: bool = False,
    ) -> Solid:
        pts = [(float(p[0]), float(p[1])) for p in points]
        if len(pts) < 3:
            raise CADExecutionError("extrude_polygon requires at least 3 2D points.")
        area2 = sum(
            pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
            for i in range(len(pts))
        )
        if area2 < 0:
            pts.reverse()
        cs = mf.CrossSection([pts])
        m = mf.Manifold.extrude(cs, float(height))
        if center:
            m = m.translate((0.0, 0.0, -float(height) / 2.0))
        b = None
        if _brep.OPENCASCADE_AVAILABLE and not self._fast_manifold_mode:
            try:
                b = _brep.brep_extrude_polygon(pts, float(height), center=bool(center))
            except Exception:
                b = None
        return Solid(m, brep=b)

    # --- True OpenCASCADE B-Rep Engineering Operations (Fusion 360 Class) ---

    def fillet(self, solid: Solid, radius: float = 2.0, axis: str | None = None) -> Solid:
        """Applies true OpenCASCADE NURBS edge filleting to a Solid."""
        return solid.fillet(float(radius), axis=axis)

    def chamfer(self, solid: Solid, length: float = 1.5, axis: str | None = None) -> Solid:
        """Applies true OpenCASCADE edge chamfering to a Solid."""
        return solid.chamfer(float(length), axis=axis)

    def shell(self, solid: Solid, thickness: float = 2.5, open_face: str = "top") -> Solid:
        """Hollows any Solid into a uniform-wall shell using OpenCASCADE 3D offset."""
        return solid.shell(thickness=float(thickness), open_face=open_face)

    def revolve(
        self,
        points_rz: list[tuple[float, float]] | list[list[float]],
        angle: float = 360.0,
        segments: int = 48,
    ) -> Solid:
        """Revolves a 2D (radius, z) profile around the Z axis (lathe solid)."""
        pts = [(max(0.0, float(p[0])), float(p[1])) for p in points_rz]
        if _brep.OPENCASCADE_AVAILABLE:
            try:
                b = _brep.brep_revolve(pts, angle=float(angle))
                return Solid(_brep.brep_to_manifold(b), brep=b)
            except Exception:
                pass
        cs = mf.CrossSection([pts])
        return Solid(mf.Manifold.revolve(cs, max(16, int(segments)), float(angle)))

    def linear_pattern(
        self, solid: Solid, count: int, dx: float = 0.0, dy: float = 0.0, dz: float = 0.0
    ) -> Solid:
        n = max(1, min(int(count), 40))
        items = [solid.translate(i * float(dx), i * float(dy), i * float(dz)) for i in range(n)]
        return self.union(*items)

    def circular_pattern(
        self, solid: Solid, count: int, radius: float = 0.0, axis: str = "z"
    ) -> Solid:
        n = max(1, min(int(count), 48))
        items: list[Solid] = []
        ax = axis.strip().lower()
        for i in range(n):
            ang = i * (360.0 / n)
            s = solid.translate(float(radius), 0.0, 0.0) if radius else solid
            if ax == "x":
                items.append(s.rotate(ang, 0.0, 0.0))
            elif ax == "y":
                items.append(s.rotate(0.0, ang, 0.0))
            else:
                items.append(s.rotate(0.0, 0.0, ang))
        return self.union(*items)

    def counterbore_hole(
        self,
        bore_r: float,
        cbore_r: float,
        cbore_depth: float,
        total_depth: float = 20.0,
    ) -> Solid:
        """Creates a standard mechanical counterbore cutter (subtract with `-`)."""
        shaft = self.cylinder(radius=float(bore_r), height=float(total_depth), center=True)
        head = self.cylinder(radius=float(cbore_r), height=float(cbore_depth) + 2.0, center=False).translate(
            0.0, 0.0, float(total_depth) / 2.0 - float(cbore_depth) - 1.0
        )
        return shaft + head

    def transform_all(self, op: str, **kwargs: Any) -> None:
        """
        Fusion 360-style Direct Modeling modifier applied to all active solids in the script
        (works on both single `set_result` solids and multi-material `cad.part` assemblies).
        """
        op_l = str(op).strip().lower()

        def _apply(s: Solid) -> Solid:
            if op_l == "scale":
                f = max(0.1, min(float(kwargs.get("factor", 1.15)), 5.0))
                return s.scale(f)
            if op_l == "mirror":
                ax = str(kwargs.get("axis", "x")).lower()
                if ax == "y":
                    return s.mirror(0.0, 1.0, 0.0)
                if ax == "z":
                    return s.mirror(0.0, 0.0, 1.0)
                return s.mirror(1.0, 0.0, 0.0)
            if op_l == "fillet":
                r = max(0.2, float(kwargs.get("radius", 1.5)))
                return s.fillet(r, axis=kwargs.get("axis"))
            if op_l == "chamfer":
                d = max(0.2, float(kwargs.get("length", 1.2)))
                return s.chamfer(d, axis=kwargs.get("axis"))
            if op_l == "shell":
                t = max(0.5, float(kwargs.get("thickness", 2.5)))
                return s.shell(thickness=t, open_face=str(kwargs.get("open_face", "top")))
            if op_l == "linear_pattern":
                cnt = max(2, min(int(kwargs.get("count", 2)), 12))
                return self.linear_pattern(
                    s,
                    cnt,
                    dx=float(kwargs.get("dx", 60.0)),
                    dy=float(kwargs.get("dy", 0.0)),
                    dz=float(kwargs.get("dz", 0.0)),
                )
            if op_l == "circular_pattern":
                cnt = max(2, min(int(kwargs.get("count", 4)), 24))
                return self.circular_pattern(
                    s,
                    cnt,
                    radius=float(kwargs.get("radius", 30.0)),
                    axis=str(kwargs.get("axis", "z")),
                )
            if op_l == "hole_center":
                hr = max(0.5, float(kwargs.get("radius", 4.0)))
                cutter = self.cylinder(radius=hr, height=400.0, center=True)
                return s - cutter
            raise CADExecutionError(f"Unsupported direct operation '{op}'.")

        if self._labeled_parts:
            self._labeled_parts = [(n, m, _apply(s)) for n, m, s in self._labeled_parts]
            self._parts = [s for _, _, s in self._labeled_parts]
        if self._result is not None:
            self._result = _apply(self._result)

    def gear(
        self,
        teeth: int = 20,
        module: float = 2.0,
        thickness: float = 8.0,
        bore_r: float = 4.0,
    ) -> Solid:
        t = max(6, int(teeth))
        m = float(module)
        pitch_r = (m * t) / 2.0
        outer_r = pitch_r + m
        root_r = max(1.0, pitch_r - 1.25 * m)
        pts: list[tuple[float, float]] = []
        step = (2.0 * math.pi) / t
        for i in range(t):
            a0 = i * step
            pts.append((root_r * math.cos(a0), root_r * math.sin(a0)))
            pts.append((outer_r * math.cos(a0 + step * 0.22), outer_r * math.sin(a0 + step * 0.22)))
            pts.append((outer_r * math.cos(a0 + step * 0.48), outer_r * math.sin(a0 + step * 0.48)))
            pts.append((root_r * math.cos(a0 + step * 0.70), root_r * math.sin(a0 + step * 0.70)))
        body = self.extrude_polygon(pts, float(thickness), center=True)
        if bore_r and bore_r > 0:
            body = body - self.cylinder(radius=float(bore_r), height=float(thickness) + 4.0, center=True)
        return body

    def loft_profile(
        self,
        stations: list[tuple[float, ...]] | list[list[float]],
        *,
        ring_points: int = 36,
        subdivisions: int = 3,
    ) -> Solid:
        """
        Builds a smooth, watertight 3D lofted solid along the X axis using Catmull-Rom
        cubic spline interpolation across cross-section stations.
        Each station is `(x, width, z_bot, z_top)` or `(x, width, z_bot, z_top, top_width_ratio)`.
        `top_width_ratio` (default 0.86) controls upper tumblehome/taper for curved automotive roofs,
        fenders, hulls, or ergonomic housings.
        """
        if not stations or len(stations) < 2:
            raise CADExecutionError("loft_profile requires at least 2 stations.")

        parsed: list[tuple[float, float, float, float, float]] = []
        for st in stations:
            if len(st) < 4:
                raise CADExecutionError("Each loft_profile station needs (x, width, z_bot, z_top[, top_ratio]).")
            x = float(st[0])
            w = max(1.0, float(st[1]))
            zb = float(st[2])
            zt = max(zb + 0.8, float(st[3]))
            tr = float(st[4]) if len(st) >= 5 else 0.86
            tr = max(0.25, min(1.0, tr))
            parsed.append((x, w, zb, zt, tr))

        parsed.sort(key=lambda item: item[0])
        # Ensure strictly increasing X spacing
        base_stations: list[tuple[float, float, float, float, float]] = []
        for st in parsed:
            if base_stations and abs(st[0] - base_stations[-1][0]) < 1e-3:
                continue
            base_stations.append(st)
        if len(base_stations) < 2:
            raise CADExecutionError("loft_profile needs stations with distinct X coordinates.")

        # Catmull-Rom cubic spline subdivision along X for silky-smooth aerodynamic curvature
        sub = max(1, min(int(subdivisions), 6))
        if sub > 1 and len(base_stations) >= 3:
            def _cr(p0: float, p1: float, p2: float, p3: float, t: float) -> float:
                t2 = t * t
                t3 = t2 * t
                return 0.5 * (
                    (2.0 * p1)
                    + (-p0 + p2) * t
                    + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
                    + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
                )

            clean_stations: list[tuple[float, float, float, float, float]] = []
            m = len(base_stations)
            for i in range(m - 1):
                s0 = base_stations[max(0, i - 1)]
                s1 = base_stations[i]
                s2 = base_stations[i + 1]
                s3 = base_stations[min(m - 1, i + 2)]
                steps = sub if i < m - 2 else sub + 1
                for j in range(steps):
                    t = j / float(sub)
                    if i == m - 2 and j == sub:
                        t = 1.0
                    ix = s1[0] + (s2[0] - s1[0]) * t
                    iw = max(1.0, _cr(s0[1], s1[1], s2[1], s3[1], t))
                    izb = _cr(s0[2], s1[2], s2[2], s3[2], t)
                    izt = max(izb + 0.8, _cr(s0[3], s1[3], s2[3], s3[3], t))
                    itr = max(0.25, min(1.0, _cr(s0[4], s1[4], s2[4], s3[4], t)))
                    clean_stations.append((ix, iw, izb, izt, itr))
        else:
            clean_stations = base_stations

        k = max(16, int(ring_points))
        # Rounded superellipse cross-section parameterized counter-clockwise from +Y toward +Z
        verts: list[tuple[float, float, float]] = []
        for x, w, zb, zt, tr in clean_stations:
            hw = w / 2.0
            zh = (zt - zb) / 2.0
            zmid = (zt + zb) / 2.0
            for j in range(k):
                ang = 2.0 * math.pi * (j / k)
                ca = math.cos(ang)
                sa = math.sin(ang)
                # Superellipse exponent 0.65 gives smooth rounded automotive shoulders instead of harsh boxes
                sy = math.copysign(abs(ca) ** 0.68, ca)
                sz = math.copysign(abs(sa) ** 0.68, sa)
                # Apply upper tumblehome taper smoothly on the upper half (sz > 0)
                taper = 1.0 - (1.0 - tr) * max(0.0, sz)
                vy = sy * hw * taper
                vz = zmid + sz * zh
                verts.append((x, vy, vz))

        n_st = len(clean_stations)
        faces: list[tuple[int, int, int]] = []
        for i in range(n_st - 1):
            r0 = i * k
            r1 = (i + 1) * k
            for j in range(k):
                jn = (j + 1) % k
                v00 = r0 + j
                v01 = r0 + jn
                v10 = r1 + j
                v11 = r1 + jn
                faces.append((v00, v01, v11))
                faces.append((v00, v11, v10))

        # Back cap (-X facing)
        x0, _, zb0, zt0, _ = clean_stations[0]
        c_back = len(verts)
        verts.append((x0, 0.0, (zb0 + zt0) / 2.0))
        for j in range(k):
            jn = (j + 1) % k
            faces.append((c_back, jn, j))

        # Front cap (+X facing)
        xm, _, zbm, ztm, _ = clean_stations[-1]
        c_front = len(verts)
        verts.append((xm, 0.0, (zbm + ztm) / 2.0))
        base_last = (n_st - 1) * k
        for j in range(k):
            jn = (j + 1) % k
            faces.append((c_front, base_last + j, base_last + jn))

        mesh_obj = mf.Mesh(
            vert_properties=np.asarray(verts, dtype=np.float32),
            tri_verts=np.asarray(faces, dtype=np.uint32),
        )
        return Solid(mf.Manifold(mesh_obj))

    def beveled_box(self, w: float, d: float, h: float, bevel: float = 2.0, center: bool = True) -> Solid:
        w, d, h = float(w), float(d), float(h)
        b = max(0.2, min(float(bevel), min(w, d, h) * 0.25))
        sol = self.loft_profile(
            [
                (-w / 2.0, d - 2 * b, -h / 2.0 + b, h / 2.0 - b, 0.96),
                (-w / 2.0 + b, d, -h / 2.0, h / 2.0, 0.98),
                (w / 2.0 - b, d, -h / 2.0, h / 2.0, 0.98),
                (w / 2.0, d - 2 * b, -h / 2.0 + b, h / 2.0 - b, 0.96),
            ],
            ring_points=12 if self._fast_manifold_mode else 16,
            subdivisions=1,
        )
        if not center:
            sol = sol.translate(w / 2.0, d / 2.0, h / 2.0)
        return sol

    def wheel(
        self,
        outer_r: float = 14.0,
        width: float = 10.0,
        *,
        rim_r: float | None = None,
        spokes: int = 5,
        hub_r: float | None = None,
    ) -> Solid:
        """
        Detailed 3D mechanical wheel oriented along the Y axis (ready to roll along X).
        Includes beveled tire shoulders, recessed alloy rim barrel, multi-spoke star pattern, and center hub.
        """
        r_out = max(4.0, float(outer_r))
        w = max(3.0, float(width))
        r_rim = float(rim_r) if rim_r is not None else r_out * 0.64
        r_hub = float(hub_r) if hub_r is not None else r_rim * 0.34
        bev = min(w * 0.18, r_out * 0.14)
        mid_w = max(1.0, w - 2.0 * bev)

        # Beveled tire outer profile (along Z before rotating to Y)
        tire_mid = self.cylinder(radius=r_out, height=mid_w, segments=48, center=True)
        sh_top = self.cone(r_out, r_out - bev * 0.7, bev, segments=48, center=True).translate(0, 0, (mid_w + bev) / 2.0)
        sh_bot = self.cone(r_out - bev * 0.7, r_out, bev, segments=48, center=True).translate(0, 0, -(mid_w + bev) / 2.0)
        tire = tire_mid + sh_top + sh_bot

        # Recessed rim dish on both faces
        dish_depth = w * 0.28
        dish = self.cylinder(radius=r_rim, height=dish_depth + 1.0, segments=40, center=True)
        wheel_solid = tire - dish.translate(0, 0, (w - dish_depth) / 2.0 + 0.4) - dish.translate(0, 0, -(w - dish_depth) / 2.0 - 0.4)

        # Multi-spoke alloy star & center hub
        hub = self.cylinder(radius=r_hub, height=w * 0.88, segments=28, center=True)
        n_sp = max(3, min(int(spokes), 10))
        spoke_len = r_rim * 0.96
        spoke_w = max(1.3, r_rim * 0.19)
        spoke_h = w * 0.72
        spoke_parts: list[Solid] = [wheel_solid, hub]
        for i in range(n_sp):
            ang = i * (360.0 / n_sp)
            sp = self.box(spoke_len, spoke_w, spoke_h, center=True).translate(spoke_len / 2.0, 0, 0).rotate(0, 0, ang)
            spoke_parts.append(sp)

        return self.union(*spoke_parts).rotate(90, 0, 0)

    def add_wheel(
        self,
        x: float,
        y: float,
        z: float,
        outer_r: float = 13.5,
        width: float = 9.5,
        *,
        rim_r: float | None = None,
        spokes: int = 5,
    ) -> Solid:
        """
        Adds a multi-material wheel at (x, y, z): matte dark 'rubber' tire + metallic 'alloy' multi-spoke rim & hub.
        Registers both parts for PBR GLB preview and returns the combined watertight Solid.
        """
        r_out = max(4.0, float(outer_r))
        w = max(3.0, float(width))
        r_rim = float(rim_r) if rim_r is not None else r_out * 0.64
        r_hub = r_rim * 0.34
        bev = min(w * 0.18, r_out * 0.14)
        mid_w = max(1.0, w - 2.0 * bev)
        seg_t = 24 if self._fast_manifold_mode else 40
        seg_r = 22 if self._fast_manifold_mode else 36
        n_sp = max(3, min(int(spokes), 10))

        # Reuse identical evaluated wheel prototypes (O(1) translate for all 4 wheels!)
        proto_key = (round(r_out, 3), round(w, 3), round(r_rim, 3), n_sp, bool(self._fast_manifold_mode))
        cached_proto = _WHEEL_PROTO_CACHE.get(proto_key)
        if cached_proto is not None:
            proto_tire_m, proto_rim_m = cached_proto
            tire = Solid(proto_tire_m.translate((float(x), float(y), float(z))))
            alloy_rim = Solid(proto_rim_m.translate((float(x), float(y), float(z))))
        else:
            tire_mid = self.cylinder(radius=r_out, height=mid_w, segments=seg_t, center=True)
            sh_top = self.cone(r_out, r_out - bev * 0.7, bev, segments=seg_t, center=True).translate(0, 0, (mid_w + bev) / 2.0)
            sh_bot = self.cone(r_out - bev * 0.7, r_out, bev, segments=seg_t, center=True).translate(0, 0, -(mid_w + bev) / 2.0)
            tire_outer = self.union(tire_mid, sh_top, sh_bot)
            tire_inner_cut = self.cylinder(radius=r_rim * 0.96, height=w + 2.0, segments=seg_r, center=True)
            proto_tire = (tire_outer - tire_inner_cut).rotate(90, 0, 0)

            rim_barrel = (
                self.cylinder(radius=r_rim + 0.4, height=w * 0.76, segments=seg_r, center=True)
                - self.cylinder(radius=r_rim * 0.80, height=w * 0.90, segments=seg_r, center=True)
            )
            hub = self.cylinder(radius=r_hub, height=w * 0.86, segments=18, center=True)
            rim_parts: list[Solid] = [rim_barrel, hub]
            spoke_len = r_rim * 0.92
            spoke_w = max(1.3, r_rim * 0.19)
            spoke_h = w * 0.68
            for i in range(n_sp):
                ang = i * (360.0 / n_sp)
                sp = self.box(spoke_len, spoke_w, spoke_h, center=True).translate(spoke_len / 2.0, 0, 0).rotate(0, 0, ang)
                rim_parts.append(sp)
            proto_rim = self.union(*rim_parts).rotate(90, 0, 0)

            # Force C++ evaluation once on prototype so every translated wheel is O(1)
            _ = proto_tire._m.num_tri()
            _ = proto_rim._m.num_tri()
            if len(_WHEEL_PROTO_CACHE) >= 64:
                _WHEEL_PROTO_CACHE.pop(next(iter(_WHEEL_PROTO_CACHE)))
            _WHEEL_PROTO_CACHE[proto_key] = (proto_tire._m, proto_rim._m)
            tire = Solid(proto_tire._m.translate((float(x), float(y), float(z))))
            alloy_rim = Solid(proto_rim._m.translate((float(x), float(y), float(z))))

        self.part(tire, material="rubber", name=f"tire_{len(self._labeled_parts) + 1}")
        self.part(alloy_rim, material="alloy", name=f"rim_{len(self._labeled_parts) + 1}")
        if not self._fast_manifold_mode:
            pocket = (
                self.cylinder(radius=r_out + 2.2, height=w + 4.5, segments=32, center=True)
                .rotate(90, 0, 0)
                .translate(x, y, z)
            )
            self._wheel_clearances.append(pocket)
            return tire + alloy_rim
        return tire

    def add_axle_pair(
        self,
        x: float,
        track: float = 58.0,
        wheel_r: float = 13.5,
        wheel_w: float = 9.5,
        *,
        axle_r: float = 3.6,
        spokes: int = 5,
    ) -> Solid:
        """
        Adds a complete mechanical axle + left & right multi-material spoked wheels at X=`x`,
        strictly symmetric at `y = ±track/2` and grounded at `z = wheel_r` (tire bottom touches z=0).
        """
        half_t = float(track) / 2.0
        axle = (
            self.cylinder(radius=float(axle_r), height=float(track) + 2.0, segments=18 if self._fast_manifold_mode else 28, center=True)
            .rotate(90, 0, 0)
            .translate(float(x), 0.0, float(wheel_r))
        )
        # Vertical axle saddle struts rising slightly to merge cleanly into any chassis floor pan
        saddle = self.box(float(axle_r) * 2.4, float(track) * 0.55, 6.0, center=True).translate(
            float(x), 0.0, float(wheel_r) + 2.0
        )
        self.part(axle + saddle, material="carbon", name=f"axle_{len(self._labeled_parts) + 1}")
        wl = self.add_wheel(float(x), half_t, float(wheel_r), outer_r=wheel_r, width=wheel_w, spokes=spokes)
        wr = self.add_wheel(float(x), -half_t, float(wheel_r), outer_r=wheel_r, width=wheel_w, spokes=spokes)
        return axle if self._fast_manifold_mode else (axle + saddle + wl + wr)

    def add_symmetric_pair(
        self,
        solid: Solid,
        x: float,
        y_offset: float,
        z: float,
        *,
        material: str = "paint",
        name: str = "",
    ) -> Solid:
        """
        Places a strictly left/right symmetric pair at `(x, +y_offset, z)` and `(x, -y_offset, z)`
        and registers both with the given PBR material. Prevents X/Y swaps and guarantees perfect symmetry.
        """
        yo = abs(float(y_offset))
        left = solid.translate(float(x), yo, float(z))
        right = solid.mirror(0.0, 1.0, 0.0).translate(float(x), -yo, float(z))
        pair = left + right
        return self.part(pair, material=material, name=name)

    def add_spoiler(
        self,
        x: float = -62.0,
        z_deck: float = 25.0,
        width: float = 54.0,
        height: float = 6.5,
        *,
        material: str = "carbon",
    ) -> Solid:
        """
        Adds an aerodynamic rear wing + endplates + dual vertical struts anchored 3.5mm into the rear deck.
        """
        wing_z = float(z_deck) + float(height)
        w = max(20.0, float(width))
        wing = self.beveled_box(11.0, w, 2.8, bevel=0.7).rotate(0.0, -7.0, 0.0).translate(float(x), 0.0, wing_z)
        endplate = self.beveled_box(13.0, 2.0, 6.0, bevel=0.4)
        ep_l = endplate.translate(float(x), w / 2.0, wing_z)
        ep_r = endplate.translate(float(x), -w / 2.0, wing_z)
        strut_h = float(height) + 4.5
        strut_z = float(z_deck) - 3.5 + strut_h / 2.0
        strut = self.box(5.5, 3.2, strut_h, center=True)
        st_l = strut.translate(float(x) + 1.0, w * 0.30, strut_z)
        st_r = strut.translate(float(x) + 1.0, -w * 0.30, strut_z)
        return self.part(wing + ep_l + ep_r + st_l + st_r, material=material, name="rear_spoiler")

    def add_side_mirrors(
        self,
        x: float = 16.0,
        half_body_w: float = 29.0,
        z: float = 27.5,
        *,
        material: str = "paint",
    ) -> Solid:
        """
        Adds symmetric left/right aerodynamic side mirrors anchored 5mm deep into the cabin doors.
        """
        stalk = self.box(3.5, 8.5, 2.4, center=True).translate(0.0, 1.0, 0.0)
        cap = self.beveled_box(6.5, 5.5, 4.0, bevel=1.0).translate(-0.8, 4.2, 1.0)
        mirror = stalk + cap
        return self.add_symmetric_pair(mirror, x=float(x), y_offset=float(half_body_w), z=float(z), material=material, name="side_mirrors")

    def sculpt_vehicle(
        self,
        *,
        style: str = "hypercar",
        length: float = 160.0,
        width: float = 72.0,
        height: float = 40.0,
        ride_height: float = 6.5,
        wheel_r: float = 13.5,
        wheel_w: float = 10.5,
        spokes: int = 7,
        wing_style: str = "swan_neck",
        wing_height: float = 7.5,
        dorsal_fin: bool = True,
        roof_scoop: bool = False,
        diffuser_fins: int = 4,
        side_intakes: bool = True,
        headlight_style: str = "bar",
        taillight_style: str = "bar",
        hover_pods: bool = False,
        paint_material: str = "paint",
    ) -> Solid:
        """
        Precision showroom-grade parametric vehicle assembly builder.
        Styles: 'roadster' (sleek wingless Tesla Roadster / exotic EV coupe), 'hypercar' (futuristic wedge),
        'sports' (GT coupe), 'cyber_suv' (armored angular), 'formula' (Le Mans prototype),
        'hovercar' (anti-gravity thruster concept).
        Produces a 100% single connected watertight multi-material assembly (paint, glass, carbon,
        alloy, chrome, rubber, headlight, taillight) resting cleanly on z=0.
        """
        st = (style or "hypercar").strip().lower()
        if st == "hovercar":
            hover_pods = True
            st = "hypercar"

        L = max(80.0, min(float(length), 250.0))
        W = max(36.0, min(float(width), 130.0))
        H = max(24.0, min(float(height), 95.0))
        rh = max(4.5, min(float(ride_height), H * 0.30))
        wr = max(7.0, min(float(wheel_r), H * 0.36))
        ww = max(5.0, min(float(wheel_w), W * 0.22))
        half_L = L / 2.0
        wb = L * (0.60 if st == "roadster" else 0.58 if st == "hypercar" else 0.56 if st == "cyber_suv" else 0.59)
        fx = wb * 0.50 + L * (0.01 if st == "roadster" else 0.015)
        rx = -wb * 0.50 + L * (0.01 if st == "roadster" else 0.015)
        track = W - ww * (1.06 if st == "roadster" else 0.94)

        # Guarantee unbroken thick fender crowns strictly above the wheel-well pocket (well top = wr + wr + 1.8)
        fender_min_z = wr * 2.0 + 4.8

        # 1. Precision Catmull-Rom Multi-Station Fuselage Body
        if st == "roadster":
            # Iconic Tesla Roadster / Exotic Wingless Supercar:
            # Low pointed nose, muscular unbroken wheel-arch haunches directly over fx & rx,
            # smooth pinched waist along doors, sweeping fastback glass canopy, clean sculpted Kammback tail.
            fz_f = max(H * 0.69, fender_min_z)
            fz_r = max(H * 0.75, fender_min_z + 1.6)
            stations = [
                (-half_L,          W * 0.88, rh + 2.6, max(H * 0.63, fz_r - 3.0), 0.88),  # Sculpted clean Kammback tail
                (rx - wr * 0.55,   W * 1.02, rh + 1.0, fz_r - 0.3,                0.86),  # Rear quarter haunch
                (rx,               W * 1.06, rh + 0.4, fz_r + 1.4,                0.84),  # Muscular rear fender peak over rx
                (rx + wr * 0.85,   W * 1.00, rh,       max(H * 0.80, fz_r + 1.8), 0.78),  # Fastback buttress shoulder
                (-half_L * 0.14,   W * 0.96, rh,       H * 0.88,                  0.74),  # Lowered beltline under panoramic glass
                ( half_L * 0.08,   W * 0.96, rh,       H * 0.88,                  0.74),  # Lowered beltline under panoramic glass
                ( half_L * 0.34,   W * 0.98, rh,       max(H * 0.73, fz_f + 1.2), 0.80),  # Continuous raked windshield cowl
                (fx,               W * 1.06, rh,       fz_f + 1.0,                0.86),  # Full sculpted front fender peak over fx
                (fx + wr * 0.78,   W * 0.95, rh + 0.5, max(H * 0.54, fz_f - 3.8), 0.88),  # Low aerodynamic hood plunge
                ( half_L,          W * 0.72, rh + 1.6, H * 0.34,                  0.90),  # Razor-clean pointed Roadster nose
            ]
        elif st == "cyber_suv":
            stations = [
                (-half_L,        W * 0.92, rh + 2.0, max(H * 0.72, fender_min_z), 0.88),
                (rx,             W * 0.99, rh + 1.0, max(H * 0.84, fender_min_z + 2.0), 0.84),
                (-half_L * 0.35, W * 1.00, rh,       H * 0.96, 0.78),
                (-half_L * 0.05, W * 1.00, rh,       H * 1.00, 0.74),
                ( half_L * 0.22, W * 0.99, rh,       H * 0.92, 0.76),
                (fx,             W * 0.98, rh,       max(H * 0.68, fender_min_z), 0.86),
                ( half_L * 0.84, W * 0.95, rh + 1.0, max(H * 0.58, fender_min_z - 3.0), 0.90),
                ( half_L,        W * 0.88, rh + 2.5, H * 0.48, 0.92),
            ]
        elif st == "formula":
            stations = [
                (-half_L,        W * 0.80, rh + 1.0, max(H * 0.58, fender_min_z - 1.5), 0.82),
                (rx,             W * 0.99, rh,       max(H * 0.68, fender_min_z), 0.78),
                (-half_L * 0.32, W * 0.88, rh,       H * 0.78, 0.56),
                (-half_L * 0.06, W * 0.84, rh,       H * 0.98, 0.46),
                ( half_L * 0.18, W * 0.86, rh,       H * 0.84, 0.50),
                (fx,             W * 0.98, rh,       max(H * 0.64, fender_min_z), 0.78),
                ( half_L * 0.82, W * 0.72, rh + 0.5, H * 0.44, 0.74),
                ( half_L,        W * 0.46, rh + 1.5, H * 0.32, 0.72),
            ]
        elif st == "sports":
            stations = [
                (-half_L,        W * 0.84, rh + 1.5, max(H * 0.60, fender_min_z - 1.5), 0.86),
                (rx,             W * 1.00, rh,       max(H * 0.72, fender_min_z + 1.0), 0.84),
                (-half_L * 0.35, W * 1.00, rh,       H * 0.90, 0.68),
                (-half_L * 0.10, W * 0.98, rh,       H * 0.98, 0.64),
                ( half_L * 0.20, W * 0.96, rh,       H * 0.86, 0.70),
                (fx,             W * 1.00, rh,       max(H * 0.68, fender_min_z + 0.5), 0.84),
                ( half_L * 0.84, W * 0.92, rh,       max(H * 0.50, fender_min_z - 4.0), 0.88),
                ( half_L,        W * 0.74, rh + 1.2, H * 0.36, 0.90),
            ]
        else:
            # Futuristic Hypercar: muscular seamless front & rear fender haunches directly over axles,
            # pinched aero side-intake waist, jet-fighter canopy, and razor-low front nose tip
            waist_w = W * (0.91 if side_intakes else 0.96)
            fz_f = max(H * 0.69, fender_min_z)
            fz_r = max(H * 0.74, fender_min_z + 1.2)
            stations = [
                (-half_L,          W * 0.90, rh + 2.2, max(H * 0.62, fz_r - 3.0), 0.86),
                (rx - wr * 0.45,   W * 1.02, rh + 0.5, fz_r,                      0.85),
                (rx,               W * 1.05, rh + 0.4, fz_r + 1.0,                0.84),
                (-half_L * 0.34,   W * 0.98, rh,       max(H * 0.80, fz_r + 1.5), 0.74),
                (-half_L * 0.14,   waist_w,  rh,       H * 0.95,                  0.62),
                ( half_L * 0.06,   waist_w,  rh,       H * 0.98,                  0.60),
                ( half_L * 0.30,   W * 0.96, rh,       max(H * 0.75, fz_f + 1.5), 0.74),
                (fx,               W * 1.04, rh,       fz_f + 0.8,                0.85),
                (fx + wr * 0.75,   W * 0.94, rh,       max(H * 0.54, fz_f - 3.8), 0.88),
                ( half_L,          W * 0.74, rh + 1.0, H * 0.34,                  0.90),
            ]

        body = self.loft_profile(stations, ring_points=40)

        # Sculpted side air-intake recesses behind doors (hypercar aero channels only — clean doors on Roadster!)
        if side_intakes and st == "hypercar":
            intake_cut = (
                self.beveled_box(L * 0.22, W * 0.12, H * 0.22, bevel=1.8)
                .rotate(0.0, -5.0, 0.0)
            )
            body = (
                body
                - intake_cut.translate(-L * 0.08, W * 0.47, rh + H * 0.24)
                - intake_cut.translate(-L * 0.08, -W * 0.47, rh + H * 0.24)
            )

        # Add smooth concentric muscular wheel-arch eyebrows & carve clean unbroken wheel-well pockets!
        if not hover_pods:
            flare_inner = wr + 1.6
            flare_outer = wr + 4.4
            arch_parts: list[Solid] = [body]
            well_cuts: list[Solid] = []
            for ax in (fx, rx):
                for sy in (-1.0, 1.0):
                    # Smooth muscular fender flare collar wrapping cleanly over the tire!
                    eyebrow = (
                        self.cylinder(radius=flare_outer, height=ww + 3.4, segments=36, center=True)
                        .rotate(90, 0, 0)
                        .translate(ax, sy * (track / 2.0 - 0.8), wr + 0.4)
                    )
                    # Clip bottom of eyebrow at ride height so it never hangs below floor pan
                    clip_box = self.box(flare_outer * 2.4, ww + 6.0, wr + 6.0, center=True).translate(
                        ax, sy * (track / 2.0 - 0.8), rh + (wr + 6.0) * 0.5
                    )
                    arch_parts.append(eyebrow & clip_box)
                    well = (
                        self.cylinder(radius=flare_inner, height=ww + 4.4, segments=40, center=True)
                        .rotate(90, 0, 0)
                        .translate(ax, sy * (track / 2.0 + 1.0), wr)
                    )
                    well_cuts.append(well)
            body = self.union(*arch_parts) - self.union(*well_cuts)

        # 2. Continuous Flush Raked Windshield & Targa/Fastback Glass Canopy
        if st == "cyber_suv":
            glass = self.loft_profile([
                (-half_L * 0.62, W * 0.80, H * 0.62, H * 0.88, 0.82),
                (-half_L * 0.05, W * 0.84, H * 0.64, H * 1.01, 0.74),
                ( half_L * 0.26, W * 0.82, H * 0.62, H * 0.90, 0.78),
                ( half_L * 0.46, W * 0.76, H * 0.56, H * 0.66, 0.84),
            ], ring_points=28)
        elif st == "roadster":
            # Sleek Tesla Roadster continuous raked panoramic windshield + glass targa roof + tapered fastback glass
            glass = self.loft_profile([
                (-half_L * 0.54, W * 0.52, H * 0.64, H * 0.78, 0.78),
                (-half_L * 0.28, W * 0.72, H * 0.62, H * 0.93, 0.72),
                (-half_L * 0.06, W * 0.76, H * 0.60, H * 1.00, 0.68),
                ( half_L * 0.14, W * 0.75, H * 0.58, H * 0.96, 0.68),
                ( half_L * 0.34, W * 0.70, H * 0.54, H * 0.79, 0.74),
                ( half_L * 0.47, W * 0.60, H * 0.50, H * 0.63, 0.80),
            ], ring_points=32)
            # Cleanly recess painted beltline slightly inside glass so zero red triangles ever poke through glass!
            body = body - glass.translate(0.0, 0.0, -0.4)
        else:
            glass = self.loft_profile([
                (-half_L * 0.46, W * 0.56, H * 0.64, H * 0.76, 0.74),
                (-half_L * 0.22, W * 0.68, H * 0.62, H * 0.96, 0.64),
                ( 0.02 * half_L, W * 0.70, H * 0.60, H * 1.00, 0.62),
                ( half_L * 0.24, W * 0.66, H * 0.56, H * 0.82, 0.68),
                ( half_L * 0.42, W * 0.54, H * 0.50, H * 0.62, 0.76),
            ], ring_points=28)
            body = body - glass.translate(0.0, 0.0, -0.4)

        # 3. Sleek Tucked Carbon-Fiber Aero Package (flush with nose/skirts/diffuser — NEVER oversized!)
        carbon_parts: list[Solid] = []
        # Hidden internal spine/floor pan strictly narrower & shorter than fuselage (links axles & body into 1 solid)
        core_floor = self.beveled_box(L * 0.84, W * 0.60, 5.5, bevel=1.2).translate(0.0, 0.0, rh + 2.6)
        carbon_parts.append(core_floor)

        if st == "roadster":
            # Subtle flush lower carbon chin intake tucked cleanly under the Roadster nose (no snowplow shelf!)
            chin = self.beveled_box(L * 0.09, W * 0.66, 2.2, bevel=0.6).translate(
                half_L - L * 0.075, 0.0, rh + 1.0
            )
            carbon_parts.append(chin)
        else:
            # Tucked front aero splitter with subtle end canards (strictly <= front nose width)
            splitter_w = W * 0.78
            splitter = self.beveled_box(L * 0.14, splitter_w, 2.2, bevel=0.5).translate(
                half_L - L * 0.055, 0.0, rh + 0.6
            )
            canard = self.beveled_box(L * 0.07, 2.0, 4.8, bevel=0.4).rotate(0.0, -14.0, 0.0)
            carbon_parts.extend([
                splitter,
                canard.translate(half_L - L * 0.06, splitter_w * 0.48, rh + 2.6),
                canard.translate(half_L - L * 0.06, -splitter_w * 0.48, rh + 2.6),
            ])

        # Clean tucked side rocker sills bridging front and rear wheel arches
        skirt_len = wb - wr * 2.25
        if skirt_len > 12.0:
            skirt = self.beveled_box(skirt_len, 8.5 if st == "roadster" else 11.0, 3.0, bevel=0.7)
            skirt_y = W * (0.40 if st == "roadster" else 0.38)
            carbon_parts.append(skirt.translate((fx + rx) / 2.0, skirt_y, rh + 1.5))
            carbon_parts.append(skirt.translate((fx + rx) / 2.0, -skirt_y, rh + 1.5))
            if side_intakes and st == "hypercar":
                blade = self.beveled_box(L * 0.16, 2.4, H * 0.18, bevel=0.6).rotate(0.0, -8.0, 0.0)
                carbon_parts.append(blade.translate(-L * 0.12, W * 0.425, rh + H * 0.22))
                carbon_parts.append(blade.translate(-L * 0.12, -W * 0.425, rh + H * 0.22))

        # Sculpted rear diffuser housing + vertical aero strakes tucked cleanly under Kammback
        diff_w = W * 0.66
        diff_base = self.beveled_box(L * 0.10, diff_w, 4.6, bevel=1.0).rotate(0.0, 10.0, 0.0).translate(
            -half_L + L * 0.05, 0.0, rh + 2.6
        )
        carbon_parts.append(diff_base)
        n_fins = max(0, min(int(diffuser_fins), 6))
        if n_fins > 0:
            fin_span = diff_w * 0.76
            for i in range(n_fins):
                fy = -fin_span / 2.0 + (fin_span * i / max(n_fins - 1, 1)) if n_fins > 1 else 0.0
                fin = self.beveled_box(L * 0.08, 1.4, 4.8, bevel=0.3).translate(
                    -half_L + L * 0.04, fy, rh + 2.4
                )
                carbon_parts.append(fin)

        # Twin central turbine exhaust outlets (skip on electric Roadster!)
        if st != "roadster":
            exhaust = self.cylinder(radius=2.5, height=7.0, segments=22, center=True).rotate(0.0, 90.0, 0.0)
            exhaust_pair = exhaust.translate(-half_L + 1.5, 5.5, rh + 6.4) + exhaust.translate(-half_L + 1.5, -5.5, rh + 6.4)
            self.part(exhaust_pair, material="chrome", name="exhaust_turbines")

        # 4. Rear Aerodynamic Wing (Swan-Neck / GT / Ducktail / None — Roadster defaults clean wingless!)
        ws = (wing_style or ("none" if st == "roadster" else "swan_neck")).strip().lower()
        wh = max(2.5, min(float(wing_height), 14.0))
        deck_z = max(H * 0.66, fender_min_z)
        if ws in {"swan_neck", "gt"} and st != "roadster":
            wing_w = W * 0.86
            wing_x = -half_L + L * 0.065
            wing_z = deck_z + wh
            blade = (
                self.beveled_box(L * 0.08, wing_w, 2.2, bevel=0.7)
                .rotate(0.0, -7.5, 0.0)
                .translate(wing_x, 0.0, wing_z)
            )
            ep = self.beveled_box(L * 0.10, 1.8, 5.8, bevel=0.4).rotate(0.0, -6.0, 0.0)
            ep_l = ep.translate(wing_x - 0.5, wing_w / 2.0, wing_z - 0.5)
            ep_r = ep.translate(wing_x - 0.5, -wing_w / 2.0, wing_z - 0.5)
            pylon_h = wh + 7.5
            pylon_z = deck_z - 4.5 + pylon_h / 2.0
            pylon_tilt = -16.0 if ws == "swan_neck" else -6.0
            pylon = self.beveled_box(5.2, 2.2, pylon_h, bevel=0.5).rotate(0.0, pylon_tilt, 0.0)
            py_y = wing_w * (0.20 if ws == "swan_neck" else 0.30)
            carbon_parts.extend([
                blade,
                ep_l,
                ep_r,
                pylon.translate(wing_x + 2.5, py_y, pylon_z),
                pylon.translate(wing_x + 2.5, -py_y, pylon_z),
            ])
        elif ws == "ducktail":
            duck = (
                self.beveled_box(L * 0.08, W * 0.74, 3.0, bevel=0.9)
                .rotate(0.0, -22.0, 0.0)
                .translate(-half_L + L * 0.055, 0.0, deck_z + 0.5)
            )
            carbon_parts.append(duck)

        # Optional LMP1-style Central Dorsal Shark Fin (anchored into roof & rear deck)
        if dorsal_fin and st in {"hypercar", "formula"}:
            fin_pts = [
                (-half_L * 0.88, H * 0.62),
                (-half_L * 0.84, H * 0.80),
                (-half_L * 0.20, H * 0.95),
                (-half_L * 0.15, H * 0.66),
            ]
            dorsal = self.extrude_polygon(fin_pts, 2.4, center=True).rotate(90.0, 0.0, 0.0)
            carbon_parts.append(dorsal)

        if roof_scoop and st != "roadster":
            scoop = self.beveled_box(L * 0.16, W * 0.18, 4.8, bevel=1.4).translate(
                -half_L * 0.18, 0.0, H * 0.96
            )
            carbon_parts.append(scoop)

        # 5. Sleek A-Pillar Aero Wing Mirrors (anchored cleanly at base of windshield A-pillar!)
        m_stalk = self.beveled_box(3.8, 14.0, 2.2, bevel=0.4).translate(0.0, -3.0, 0.0)
        m_cap = self.beveled_box(6.4, 5.2, 2.8, bevel=0.9).translate(-0.8, 4.6, 0.8)
        mirror = m_stalk + m_cap
        self.add_symmetric_pair(
            mirror,
            x=half_L * (0.26 if st == "roadster" else 0.23),
            y_offset=W * 0.40,
            z=H * (0.61 if st == "roadster" else 0.61),
            material=paint_material if st == "roadster" else "carbon",
            name="aero_mirrors",
        )

        # 6. Sleek Flush LED Headlight & Taillight Signatures (anchored cleanly into sculpted fascia)
        hl_st = (headlight_style or ("twin" if st == "roadster" else "bar")).strip().lower()
        hl_z = rh + (H * 0.20 if st == "cyber_suv" else H * 0.23 if st == "roadster" else H * 0.16)
        if hl_st == "bar":
            hl_bar = self.beveled_box(6.5, W * 0.56, 2.2, bevel=0.6).translate(
                half_L - 4.5, 0.0, hl_z
            )
            self.part(hl_bar, material="headlight", name="headlight_bar")
        else:
            # Sleek swept twin LED headlight blades embedded cleanly into the front nose corners!
            hl_unit = self.beveled_box(10.0, W * 0.19, 2.8, bevel=0.7).rotate(0.0, 14.0, 20.0)
            hl_l = hl_unit.translate(half_L - 9.2, W * 0.24, hl_z + 1.8)
            hl_r = hl_unit.mirror(0.0, 1.0, 0.0).translate(half_L - 9.2, -W * 0.24, hl_z + 1.8)
            hl_pair = hl_l + hl_r
            body = body - hl_pair.translate(0.4, 0.0, 0.4)
            self.part(hl_pair, material="headlight", name="headlights")

        tl_st = (taillight_style or "bar").strip().lower()
        tl_z = max(H * 0.52, fender_min_z - 5.5) if st != "cyber_suv" else H * 0.58
        if tl_st == "bar":
            tl_bar = self.beveled_box(5.5, W * 0.72, 2.4, bevel=0.6).translate(
                -half_L + 3.4, 0.0, tl_z
            )
            self.part(tl_bar, material="taillight", name="taillight_bar")
        else:
            tl_unit = self.beveled_box(5.5, W * 0.22, 2.6, bevel=0.7)
            self.add_symmetric_pair(
                tl_unit,
                x=-half_L + 3.4,
                y_offset=W * 0.25,
                z=tl_z,
                material="taillight",
                name="taillights",
            )

        # Register core sculpted body, carbon aero & glass greenhouse
        self.part(body, material=paint_material, name="hypercar_body")
        self.part(self.union(*carbon_parts), material="carbon", name="carbon_aero")
        self.part(glass, material="glass", name="jet_canopy")

        # 7. Running Gear: 4 Deep-Dish Multi-Spoke Wheels (+ Metallic Brake Rotors on Roadster!) OR Hover Pods
        if hover_pods:
            pod_r = wr * 0.92
            pod_outer = self.cylinder(radius=pod_r, height=6.5, segments=32, center=True)
            pod_ring = pod_outer - self.cylinder(radius=pod_r * 0.62, height=8.0, segments=32, center=True)
            pod_glow = self.cylinder(radius=pod_r * 0.64, height=4.2, segments=32, center=True)
            strut = self.box(6.5, track * 0.96, 4.5, center=True)
            for ax in (fx, rx):
                self.part(strut.translate(ax, 0.0, rh + 3.0), material="carbon", name=f"hover_arm_{int(ax)}")
                for sy in (-1.0, 1.0):
                    py = sy * (track * 0.48)
                    self.part(
                        pod_ring.rotate(12.0 * sy, 0.0, 0.0).translate(ax, py, rh + 1.8),
                        material="alloy",
                        name=f"hover_ring_{int(ax)}_{int(sy)}",
                    )
                    self.part(
                        pod_glow.rotate(12.0 * sy, 0.0, 0.0).translate(ax, py, rh + 1.2),
                        material="headlight",
                        name=f"hover_thruster_{int(ax)}_{int(sy)}",
                    )
            plinth = self.beveled_box(L * 0.52, W * 0.40, rh + 1.8, bevel=1.2).translate(0.0, 0.0, (rh + 1.8) / 2.0)
            self.part(plinth, material="carbon", name="hover_display_cradle")
        else:
            self.add_axle_pair(fx, track=track, wheel_r=wr, wheel_w=ww, spokes=spokes)
            self.add_axle_pair(rx, track=track, wheel_r=wr, wheel_w=ww, spokes=spokes)
            # Visible vented metallic brake rotor discs tucked neatly behind spokes!
            rotor = self.cylinder(radius=wr * 0.54, height=2.2, segments=20, center=True).rotate(90, 0, 0)
            rotors = [
                rotor.translate(ax, sy * (track / 2.0 - ww * 0.18), wr)
                for ax in (fx, rx)
                for sy in (-1.0, 1.0)
            ]
            self.part(self.union(*rotors), material="chrome", name="brake_rotors")

        return body

    def sculpt_train(
        self,
        *,
        style: str = "steam",
        loco_length: float = 110.0,
        width: float = 34.0,
        height: float = 44.0,
        cars: int = 1,
        car_length: float = 82.0,
        wheel_r: float = 6.5,
        paint_material: str = "paint",
    ) -> Solid:
        """
        Precision showroom-grade parametric locomotive & coupled passenger train builder.
        Styles: 'steam' (classic boiler + smokestack + cowcatcher + cab), 'diesel' (streamlined
        freight/passenger diesel-electric), 'bullet' (aerodynamic high-speed bullet train).
        Produces 100% watertight single connected multi-material solid resting cleanly on z=0.
        """
        st = (style or "steam").strip().lower()
        L = max(70.0, min(float(loco_length), 180.0))
        W = max(24.0, min(float(width), 58.0))
        H = max(28.0, min(float(height), 72.0))
        wr = max(4.2, min(float(wheel_r), H * 0.24))
        n_cars = max(0, min(int(cars), 2))
        cL = max(55.0, min(float(car_length), 130.0))

        deck_z = wr * 1.45
        track_gauge = W * 0.72
        wheel_w = 3.2

        def _add_rail_axle(x_pos: float, radius: float, with_flange: bool = True) -> Solid:
            axle = (
                self.cylinder(radius=max(1.8, radius * 0.28), height=track_gauge + wheel_w, segments=20, center=True)
                .rotate(90, 0, 0)
                .translate(x_pos, 0.0, radius)
            )
            saddle = self.box(radius * 0.9, track_gauge * 0.72, deck_z - radius + 4.0, center=True).translate(
                x_pos, 0.0, (radius + deck_z) * 0.5 + 1.0
            )
            self.part(axle + saddle, material="carbon", name=f"rail_axle_{len(self._labeled_parts) + 1}")
            w_parts: list[Solid] = []
            for sy in (-1.0, 1.0):
                wy = sy * (track_gauge * 0.5)
                wheel_disc = (
                    self.cylinder(radius=radius, height=wheel_w, segments=32, center=True)
                    .rotate(90, 0, 0)
                    .translate(x_pos, wy, radius)
                )
                if with_flange:
                    flange = (
                        self.cylinder(radius=radius + 1.1, height=1.1, segments=32, center=True)
                        .rotate(90, 0, 0)
                        .translate(x_pos, wy - sy * (wheel_w * 0.45), radius)
                    )
                    wheel_disc = wheel_disc + flange
                w_parts.append(wheel_disc)
            wheels_s = self.union(*w_parts)
            self.part(wheels_s, material="alloy", name=f"rail_wheels_{len(self._labeled_parts) + 1}")
            return axle + saddle + wheels_s

        paint_parts: list[Solid] = []
        carbon_parts: list[Solid] = []
        glass_parts: list[Solid] = []
        chrome_parts: list[Solid] = []

        # Continuous heavy locomotive chassis frame sitting cleanly over wheel tops
        frame = self.beveled_box(L, W * 0.94, 5.0, bevel=0.8).translate(0.0, 0.0, deck_z + 2.2)
        carbon_parts.append(frame)

        if st == "bullet":
            # Sleek high-speed aerodynamic bullet locomotive
            nose_body = self.loft_profile([
                (-L * 0.50, W * 0.96, deck_z + 1.0, H * 0.94, 0.74),
                (-L * 0.15, W * 0.98, deck_z + 1.0, H * 0.96, 0.72),
                ( L * 0.16, W * 0.96, deck_z + 1.0, H * 0.92, 0.70),
                ( L * 0.34, W * 0.88, deck_z + 1.2, H * 0.70, 0.74),
                ( L * 0.46, W * 0.70, deck_z + 1.5, H * 0.46, 0.78),
                ( L * 0.54, W * 0.42, deck_z + 2.0, H * 0.32, 0.82),
            ], ring_points=32)
            paint_parts.append(nose_body)
            # Wrap-around bullet nose cockpit + continuous side passenger glass band
            cockpit = self.loft_profile([
                (L * 0.08, W * 0.80, H * 0.58, H * 0.89, 0.72),
                (L * 0.24, W * 0.76, H * 0.54, H * 0.80, 0.74),
                (L * 0.36, W * 0.64, H * 0.46, H * 0.64, 0.76),
            ], ring_points=24)
            side_band = self.beveled_box(L * 0.58, W * 0.99, H * 0.22, bevel=0.6).translate(
                -L * 0.19, 0.0, H * 0.65
            )
            glass_parts.extend([cockpit, side_band])
            # Roof pantograph housing + front LED strip
            panto = self.beveled_box(L * 0.18, W * 0.42, 3.2, bevel=0.8).translate(-L * 0.25, 0.0, H * 0.95)
            carbon_parts.append(panto)
            hl = self.beveled_box(4.0, W * 0.42, 2.4, bevel=0.5).translate(L * 0.50, 0.0, deck_z + 4.5)
            self.part(hl, material="headlight", name="bullet_headlight")
            for ax in (-L * 0.34, -L * 0.20, L * 0.18, L * 0.32):
                _add_rail_axle(ax, wr)

        elif st == "diesel":
            # Streamlined diesel-electric locomotive with forward angled nose cab & hood
            cab_len = L * 0.28
            hood_len = L * 0.56
            nose_len = L * 0.18
            cab = self.beveled_box(cab_len, W * 0.94, H - deck_z - 3.0, bevel=2.2).translate(
                L * 0.20, 0.0, deck_z + (H - deck_z - 3.0) * 0.5 + 1.5
            )
            nose = self.loft_profile([
                (L * 0.31, W * 0.92, deck_z + 2.0, H * 0.76, 0.82),
                (L * 0.45, W * 0.88, deck_z + 2.0, H * 0.68, 0.84),
                (L * 0.51, W * 0.80, deck_z + 2.5, H * 0.58, 0.86),
            ], ring_points=24)
            hood = self.beveled_box(hood_len, W * 0.80, (H - deck_z) * 0.76, bevel=2.0).translate(
                -L * 0.20, 0.0, deck_z + (H - deck_z) * 0.38 + 2.0
            )
            paint_parts.extend([cab, nose, hood])
            # Cab wrap-around windshield & side cab windows
            cab_win = self.beveled_box(cab_len * 0.78, W * 0.97, H * 0.22, bevel=0.6).translate(
                L * 0.22, 0.0, H * 0.78
            )
            front_ws = self.beveled_box(4.5, W * 0.72, H * 0.18, bevel=0.6).translate(
                L * 0.33, 0.0, H * 0.80
            )
            glass_parts.extend([cab_win, front_ws])
            # Roof radiator exhaust fans + front snowplow pilot + twin headlights
            for fx in (-L * 0.32, -L * 0.16, 0.0):
                fan = self.cylinder(radius=W * 0.22, height=3.2, segments=24, center=True).translate(
                    fx, 0.0, deck_z + (H - deck_z) * 0.76 + 2.5
                )
                carbon_parts.append(fan)
            plow = self.beveled_box(8.0, W * 0.88, 6.5, bevel=1.2).rotate(0, 22, 0).translate(
                L * 0.50, 0.0, deck_z - 1.5
            )
            carbon_parts.append(plow)
            hl = self.cylinder(radius=2.2, height=4.0, segments=20, center=True).rotate(0, 90, 0)
            self.part(
                hl.translate(L * 0.51, 5.5, H * 0.50) + hl.translate(L * 0.51, -5.5, H * 0.50),
                material="headlight",
                name="diesel_headlights",
            )
            for ax in (-L * 0.38, -L * 0.26, -L * 0.14, L * 0.16, L * 0.28, L * 0.40):
                _add_rail_axle(ax, wr * 0.92)

        else:
            # Classic Steam Locomotive: Cylindrical boiler, domes, flared smokestack, cowcatcher, arched cab!
            boiler_r = W * 0.38
            boiler_len = L * 0.64
            boiler_z = deck_z + boiler_r + 2.5
            boiler_cx = L * 0.14

            boiler = (
                self.cylinder(radius=boiler_r, height=boiler_len, segments=36, center=True)
                .rotate(0, 90, 0)
                .translate(boiler_cx, 0.0, boiler_z)
            )
            # Smokebox front door cap (black carbon steel)
            smokebox = (
                self.cylinder(radius=boiler_r + 0.6, height=L * 0.18, segments=36, center=True)
                .rotate(0, 90, 0)
                .translate(boiler_cx + boiler_len * 0.42, 0.0, boiler_z)
            )
            smoke_cap = (
                self.sphere(radius=boiler_r * 0.82, segments=24)
                .scale(0.32, 1.0, 1.0)
                .translate(boiler_cx + boiler_len * 0.50, 0.0, boiler_z)
            )
            # Saddle linking boiler down into chassis frame
            boiler_saddle = self.beveled_box(boiler_len * 0.92, boiler_r * 1.35, boiler_r + 3.0, bevel=1.0).translate(
                boiler_cx, 0.0, deck_z + boiler_r * 0.5 + 2.0
            )
            paint_parts.append(boiler)
            carbon_parts.extend([smokebox, smoke_cap, boiler_saddle])

            # Flared chimney smokestack at front of smokebox
            stack_x = boiler_cx + boiler_len * 0.36
            stack_z0 = boiler_z + boiler_r * 0.65
            stack_h = max(9.0, H - stack_z0)
            stack_shaft = self.cylinder(radius=3.2, height=stack_h, segments=28, center=False).translate(
                stack_x, 0.0, stack_z0
            )
            stack_flare = self.cone(3.2, 5.2, 4.0, segments=28, center=False).translate(
                stack_x, 0.0, stack_z0 + stack_h - 2.5
            )
            carbon_parts.extend([stack_shaft, stack_flare])

            # Steam dome + sand dome (polished chrome/brass accent)
            dome1 = self.cylinder(radius=4.5, height=6.5, segments=28, center=False).translate(
                boiler_cx + 4.0, 0.0, boiler_z + boiler_r * 0.65
            ) + self.sphere(radius=4.5, segments=24).translate(
                boiler_cx + 4.0, 0.0, boiler_z + boiler_r * 0.65 + 6.5
            )
            dome2 = self.cylinder(radius=3.6, height=5.0, segments=24, center=False).translate(
                boiler_cx - 14.0, 0.0, boiler_z + boiler_r * 0.65
            ) + self.sphere(radius=3.6, segments=20).translate(
                boiler_cx - 14.0, 0.0, boiler_z + boiler_r * 0.65 + 5.0
            )
            chrome_parts.extend([dome1, dome2])

            # Rear Engineer's Cab with overhanging arched roof + recessed side & front windows
            cab_len = L * 0.32
            cab_cx = -L * 0.33
            cab_h = H - deck_z - 3.5
            cab_body = self.beveled_box(cab_len, W * 0.96, cab_h, bevel=1.5).translate(
                cab_cx, 0.0, deck_z + cab_h * 0.5 + 2.0
            )
            cab_roof = (
                self.cylinder(radius=W * 0.54, height=cab_len + 4.0, segments=28, center=True)
                .rotate(0, 90, 0)
                .scale(1.0, 1.0, 0.30)
                .translate(cab_cx, 0.0, deck_z + cab_h + 2.2)
            )
            paint_parts.append(cab_body)
            carbon_parts.append(cab_roof)

            # Side & front cab windows (clearly visible dark glass on left/right sides!)
            cab_side_win = self.beveled_box(cab_len * 0.62, W * 0.99, cab_h * 0.36, bevel=0.6).translate(
                cab_cx, 0.0, deck_z + cab_h * 0.68 + 2.0
            )
            glass_parts.append(cab_side_win)

            # Front angled cowcatcher (pilot) + glowing steam headlight lamp
            cow_pts = [(0.0, 0.0), (13.0, 0.0), (0.0, 9.5)]
            cow = (
                self.extrude_polygon(cow_pts, W * 0.86, center=True)
                .rotate(90, 0, 0)
                .translate(L * 0.46, 0.0, deck_z - 4.0)
            )
            carbon_parts.append(cow)
            hl_housing = (
                self.cylinder(radius=3.6, height=4.8, segments=24, center=True)
                .rotate(0, 90, 0)
                .translate(boiler_cx + boiler_len * 0.50 + 1.5, 0.0, boiler_z + boiler_r * 0.42)
            )
            hl_lens = (
                self.cylinder(radius=2.9, height=2.2, segments=24, center=True)
                .rotate(0, 90, 0)
                .translate(boiler_cx + boiler_len * 0.50 + 3.4, 0.0, boiler_z + boiler_r * 0.42)
            )
            carbon_parts.append(hl_housing)
            self.part(hl_lens, material="headlight", name="loco_headlight")

            # Large driving wheels under boiler + lead pilot wheel + horizontal connecting rod
            drive_r = wr * 1.20
            for dx in (-L * 0.28, -L * 0.06, L * 0.16):
                _add_rail_axle(dx, drive_r)
            _add_rail_axle(L * 0.38, wr * 0.85)
            rod = self.beveled_box(L * 0.48, 1.8, 2.2, bevel=0.3)
            chrome_parts.append(rod.translate(-L * 0.06, track_gauge * 0.5 + wheel_w * 0.55, drive_r))
            chrome_parts.append(rod.translate(-L * 0.06, -(track_gauge * 0.5 + wheel_w * 0.55), drive_r))

        # Coupled Passenger Cars behind the locomotive (linked solidly by steel coupler beams!)
        prev_rear_x = -L * 0.50
        car_gap = 6.5
        for c_idx in range(n_cars):
            c_cx = prev_rear_x - car_gap - cL * 0.50
            # Solid coupler drawbar connecting car to locomotive/prior car (keeps single watertight solid!)
            coupler = self.beveled_box(car_gap + 8.0, 5.5, 3.6, bevel=0.5).translate(
                prev_rear_x - car_gap * 0.50, 0.0, deck_z + 2.2
            )
            carbon_parts.append(coupler)

            c_frame = self.beveled_box(cL, W * 0.90, 4.2, bevel=0.7).translate(c_cx, 0.0, deck_z + 2.0)
            c_h = (H - deck_z) * 0.78
            c_body = self.beveled_box(cL - 2.0, W * 0.92, c_h, bevel=1.8).translate(
                c_cx, 0.0, deck_z + c_h * 0.5 + 2.5
            )
            c_roof = (
                self.cylinder(radius=W * 0.50, height=cL + 1.5, segments=28, center=True)
                .rotate(0, 90, 0)
                .scale(1.0, 1.0, 0.28)
                .translate(c_cx, 0.0, deck_z + c_h + 2.8)
            )
            carbon_parts.extend([c_frame, c_roof])
            paint_parts.append(c_body)

            # Row of 4 crisp recessed passenger side windows along BOTH left & right sides
            for wi in range(4):
                wx = c_cx - cL * 0.33 + wi * (cL * 0.22)
                win = self.beveled_box(cL * 0.15, W * 0.96, c_h * 0.36, bevel=0.5).translate(
                    wx, 0.0, deck_z + c_h * 0.58 + 2.5
                )
                glass_parts.append(win)

            # Dual 2-axle passenger bogies on flanged steel rail wheels
            for bx in (c_cx - cL * 0.34, c_cx - cL * 0.20, c_cx + cL * 0.20, c_cx + cL * 0.34):
                _add_rail_axle(bx, wr)
            prev_rear_x = c_cx - cL * 0.50

        # Rear red tail marker lamp
        tl = self.beveled_box(3.0, W * 0.34, 2.6, bevel=0.5).translate(prev_rear_x + 0.5, 0.0, deck_z + 10.0)
        self.part(tl, material="taillight", name="train_taillight")

        body_out = self.union(*paint_parts)
        self.part(body_out, material=paint_material, name="train_body")
        self.part(self.union(*carbon_parts), material="carbon", name="train_chassis_roof")
        if glass_parts:
            self.part(self.union(*glass_parts), material="glass", name="train_windows")
        if chrome_parts:
            self.part(self.union(*chrome_parts), material="chrome", name="train_brass_chrome")
        return body_out

    def sculpt_aircraft(
        self,
        *,
        style: str = "stealth_jet",
        length: float = 165.0,
        wingspan: float = 120.0,
        height: float = 34.0,
        paint_material: str = "carbon",
    ) -> Solid:
        """
        Precision showroom-grade parametric aircraft / spacecraft builder.
        Styles: 'stealth_jet' (5th-gen twin-tail fighter), 'spaceship' (futuristic delta starfighter),
        'airliner' (swept-wing commercial jet). Single watertight multi-material solid on display cradle.
        """
        st = (style or "stealth_jet").strip().lower()
        L = max(90.0, min(float(length), 240.0))
        WS = max(60.0, min(float(wingspan), 210.0))
        H = max(20.0, min(float(height), 65.0))
        half_L = L * 0.5
        base_z = 12.0

        fuselage = self.loft_profile([
            (-half_L,        WS * 0.16, base_z + 2.0, base_z + H * 0.42, 0.78),
            (-half_L * 0.55, WS * 0.22, base_z + 1.0, base_z + H * 0.50, 0.72),
            (-half_L * 0.10, WS * 0.24, base_z,       base_z + H * 0.56, 0.66),
            ( half_L * 0.30, WS * 0.20, base_z + 0.5, base_z + H * 0.58, 0.62),
            ( half_L * 0.65, WS * 0.14, base_z + 1.5, base_z + H * 0.40, 0.72),
            ( half_L,        WS * 0.03, base_z + 3.2, base_z + H * 0.24, 0.85),
        ], ring_points=32)

        # Swept delta main wings (extruded clean wing planform)
        wing_pts = [
            (half_L * 0.22, 0.0),
            (-half_L * 0.30, WS * 0.50),
            (-half_L * 0.58, WS * 0.44),
            (-half_L * 0.68, 0.0),
            (-half_L * 0.58, -WS * 0.44),
            (-half_L * 0.30, -WS * 0.50),
        ]
        wings = self.extrude_polygon(wing_pts, 3.2, center=True).translate(0.0, 0.0, base_z + H * 0.28)

        # Twin canted stealth vertical tail fins
        fin_pts = [
            (-half_L * 0.52, 0.0),
            (-half_L * 0.94, 0.0),
            (-half_L * 0.98, H * 0.62),
            (-half_L * 0.76, H * 0.62),
        ]
        fin = self.extrude_polygon(fin_pts, 2.2, center=True).rotate(90, 0, 0)
        fin_l = fin.rotate(22, 0, 0).translate(0.0, WS * 0.09, base_z + H * 0.34)
        fin_r = fin.rotate(-22, 0, 0).translate(0.0, -WS * 0.09, base_z + H * 0.34)

        # Bubble jet-fighter canopy
        canopy = self.loft_profile([
            (half_L * 0.06, WS * 0.11, base_z + H * 0.44, base_z + H * 0.62, 0.68),
            (half_L * 0.28, WS * 0.13, base_z + H * 0.42, base_z + H * 0.76, 0.60),
            (half_L * 0.48, WS * 0.10, base_z + H * 0.36, base_z + H * 0.62, 0.66),
            (half_L * 0.62, WS * 0.06, base_z + H * 0.32, base_z + H * 0.42, 0.76),
        ], ring_points=24)

        # Twin metallic jet exhaust nozzles + glowing afterburners
        noz = self.cylinder(radius=4.6, height=10.0, segments=28, center=True).rotate(0, 90, 0)
        glow = self.cylinder(radius=3.5, height=4.0, segments=24, center=True).rotate(0, 90, 0)
        nozzles = noz.translate(-half_L + 1.0, 5.5, base_z + H * 0.28) + noz.translate(-half_L + 1.0, -5.5, base_z + H * 0.28)
        burners = glow.translate(-half_L - 2.5, 5.5, base_z + H * 0.28) + glow.translate(-half_L - 2.5, -5.5, base_z + H * 0.28)

        # Clean low-profile display stand anchored to belly & resting flat on z=0
        stand_base = self.beveled_box(42.0, 32.0, 3.5, bevel=1.0).translate(-4.0, 0.0, 1.75)
        stand_post = self.beveled_box(14.0, 5.5, base_z + 4.5, bevel=0.8).rotate(0, -14, 0).translate(-4.0, 0.0, (base_z + 4.5) * 0.5)

        airframe = fuselage + wings + fin_l + fin_r
        self.part(airframe, material=paint_material, name="aircraft_body")
        self.part(canopy, material="glass", name="cockpit_canopy")
        self.part(nozzles + stand_base + stand_post, material="alloy", name="nozzles_stand")
        self.part(burners, material="taillight" if st == "stealth_jet" else "headlight", name="afterburners")
        return airframe

    def sculpt_tool(
        self,
        *,
        style: str = "wrench",
        length: float = 150.0,
        size: float = 14.0,
        height: float = 6.5,
        bit_len: float = 34.0,
        paint_material: str = "chrome",
    ) -> Solid:
        """
        Precision showroom-grade hand & power tool builder.
        Styles: 'wrench' (combination open-end + 12-pt box), 'drill' (cordless power drill w/ 3-jaw chuck & battery),
        'hammer' (forged claw hammer), 'screwdriver' (fluted ergonomic driver).
        100% single connected watertight multi-material solid resting cleanly on z=0.
        """
        st = (style or "wrench").strip().lower()
        L = max(80.0, min(float(length), 240.0))

        if st == "drill":
            H = max(90.0, min(float(height), 190.0))
            chuck_r = max(8.0, min(float(size), 22.0))
            bit_l = max(14.0, min(float(bit_len), 60.0))
            bat_h = H * 0.24
            barrel_r = chuck_r * 1.48
            barrel_z = H - barrel_r - 2.0
            barrel_len = L * 0.62

            # Slide-on Lithium Battery Pack resting flat on z=0
            bat = self.beveled_box(L * 0.44, barrel_r * 1.78, bat_h, bevel=2.8).translate(
                -L * 0.04, 0.0, bat_h * 0.5
            )
            # Angled ergonomic pistol grip connecting battery up into motor barrel
            grip_h = barrel_z - bat_h + 12.0
            grip = (
                self.beveled_box(26.0, barrel_r * 1.12, grip_h, bevel=4.0)
                .rotate(0.0, -12.0, 0.0)
                .translate(-L * 0.05, 0.0, bat_h + grip_h * 0.5 - 4.0)
            )
            grip_overmold = (
                self.beveled_box(22.0, barrel_r * 1.22, grip_h * 0.68, bevel=3.5)
                .rotate(0.0, -12.0, 0.0)
                .translate(-L * 0.07, 0.0, bat_h + grip_h * 0.48 - 2.0)
            )
            # Ribbed main motor housing barrel
            barrel = (
                self.cylinder(radius=barrel_r, height=barrel_len, segments=32, center=True)
                .rotate(0.0, 90.0, 0.0)
                .translate(-L * 0.06, 0.0, barrel_z)
            )
            rear_cap = (
                self.sphere(radius=barrel_r * 0.96, segments=24)
                .scale(0.45, 1.0, 1.0)
                .translate(-L * 0.06 - barrel_len * 0.5, 0.0, barrel_z)
            )
            # Torque clutch collar + 3-jaw keyless metallic chuck + hex drill bit
            clutch_x = -L * 0.06 + barrel_len * 0.5 + 8.0
            clutch = (
                self.cylinder(radius=chuck_r * 1.28, height=18.0, segments=28, center=True)
                .rotate(0.0, 90.0, 0.0)
                .translate(clutch_x, 0.0, barrel_z)
            )
            chuck_x = clutch_x + 17.0
            chuck = (
                self.cylinder(radius=chuck_r, height=24.0, segments=28, center=True)
                .rotate(0.0, 90.0, 0.0)
                .translate(chuck_x, 0.0, barrel_z)
            )
            chuck_nose = (
                self.cone(chuck_r, chuck_r * 0.52, 9.0, segments=24, center=False)
                .rotate(0.0, 90.0, 0.0)
                .translate(chuck_x + 11.5, 0.0, barrel_z)
            )
            bit = (
                self.cylinder(radius=2.6, height=bit_l, segments=12, center=False)
                .rotate(0.0, 90.0, 0.0)
                .translate(chuck_x + 18.0, 0.0, barrel_z)
            )
            # Trigger + LED worklight anchored cleanly into grip & battery foot
            trigger = self.beveled_box(16.0, 9.0, 14.0, bevel=1.5).translate(
                6.0, 0.0, barrel_z - barrel_r - 10.0
            )
            led = self.beveled_box(8.0, 10.0, 6.5, bevel=1.0).translate(
                L * 0.10, 0.0, bat_h
            )
            body = barrel + rear_cap + grip
            self.part(body, material=paint_material if paint_material != "chrome" else "paint_emerald", name="drill_housing")
            self.part(bat + grip_overmold + clutch + trigger, material="rubber", name="battery_grip")
            self.part(chuck + chuck_nose + bit, material="chrome", name="keyless_chuck_bit")
            self.part(led, material="headlight", name="led_worklight")
            return body

        if st == "hammer":
            head_w = max(50.0, min(float(size), 105.0))
            face_r = max(7.0, min(float(bit_len), 18.0))
            handle_r = 9.5
            # Contoured ergonomic handle + rubber grip sleeve
            shaft = (
                self.cylinder(radius=handle_r * 0.82, height=L * 0.92, segments=24, center=True)
                .rotate(0.0, 90.0, 0.0)
                .scale(1.0, 0.78, 1.0)
                .translate(0.0, 0.0, handle_r)
            )
            grip = (
                self.cylinder(radius=handle_r, height=L * 0.48, segments=24, center=True)
                .rotate(0.0, 90.0, 0.0)
                .scale(1.0, 0.85, 1.0)
                .translate(-L * 0.22, 0.0, handle_r)
            )
            # Forged steel hammer head centered at +X end
            hx = L * 0.42
            neck = self.beveled_box(22.0, head_w * 0.42, face_r * 1.65, bevel=2.5).translate(hx, 0.0, handle_r)
            striker = (
                self.cylinder(radius=face_r, height=head_w * 0.46, segments=28, center=True)
                .rotate(90.0, 0.0, 0.0)
                .translate(hx, head_w * 0.28, handle_r)
            )
            claw = (
                self.beveled_box(16.0, head_w * 0.46, face_r * 0.95, bevel=2.0)
                .rotate(0.0, 0.0, -14.0)
                .translate(hx - 3.0, -head_w * 0.25, handle_r)
            )
            claw_slot = self.box(4.2, head_w * 0.24, face_r * 1.4, center=True).translate(
                hx - 5.0, -head_w * 0.42, handle_r
            )
            head = (neck + striker + claw) - claw_slot
            self.part(head, material="chrome", name="forged_head")
            self.part(shaft, material=paint_material if paint_material != "chrome" else "paint_blue", name="fiberglass_shaft")
            self.part(grip, material="rubber", name="rubber_grip")
            return head

        if st == "screwdriver":
            h_r = max(8.0, min(float(size), 18.0))
            s_r = max(2.0, min(float(bit_len), 6.0))
            h_len = L * 0.46
            s_len = L * 0.54
            handle = (
                self.cylinder(radius=h_r, height=h_len, segments=28, center=True)
                .rotate(0.0, 90.0, 0.0)
                .translate(-L * 0.27, 0.0, h_r)
            )
            # 6 grip flutes along handle
            for i in range(6):
                ang = math.radians(i * 60.0)
                flute = (
                    self.cylinder(radius=2.4, height=h_len * 0.78, segments=14, center=True)
                    .rotate(0.0, 90.0, 0.0)
                    .translate(-L * 0.27, (h_r + 0.4) * math.cos(ang), h_r + (h_r + 0.4) * math.sin(ang))
                )
                handle = handle - flute
            bolster = (
                self.cylinder(radius=s_r * 1.9, height=10.0, segments=6, center=True)
                .rotate(0.0, 90.0, 0.0)
                .translate(-L * 0.02, 0.0, h_r)
            )
            shank = (
                self.cylinder(radius=s_r, height=s_len, segments=20, center=True)
                .rotate(0.0, 90.0, 0.0)
                .translate(L * 0.22, 0.0, h_r)
            )
            tip = self.beveled_box(12.0, s_r * 2.2, 2.0, bevel=0.4).translate(L * 0.48, 0.0, h_r)
            self.part(handle, material=paint_material if paint_material != "chrome" else "paint_red", name="fluted_handle")
            self.part(bolster + shank + tip, material="chrome", name="steel_shank")
            return handle

        # Default Tool: Forged Metric Combination Open-End / 12-Point Box Wrench
        jaw = max(8.0, min(float(size), 28.0))
        t = max(4.2, min(float(height), 12.0))
        beam_w = max(10.0, jaw * 0.92)
        beam_l = L - jaw * 2.6

        # Recessed I-beam ergonomic handle shaft
        beam = self.beveled_box(beam_l, beam_w, t, bevel=1.2).translate(0.0, 0.0, t * 0.5)
        recess = self.beveled_box(beam_l * 0.72, beam_w * 0.46, 1.4, bevel=0.4)
        beam = beam - recess.translate(0.0, 0.0, t) - recess.translate(0.0, 0.0, 0.0)

        # +X End: 15-degree angled forged Open-End U-Jaw
        open_r = jaw * 1.06
        open_head = (
            self.cylinder(radius=open_r, height=t * 1.12, segments=32, center=True)
            .translate(beam_l * 0.5 + open_r * 0.58, 0.0, t * 0.56)
        )
        jaw_cut = (
            self.box(open_r * 1.8, jaw, t * 2.0, center=True)
            .translate(open_r * 0.65, 0.0, 0.0)
            .rotate(0.0, 0.0, 15.0)
            .translate(beam_l * 0.5 + open_r * 0.58, 0.0, t * 0.56)
        )
        open_end = open_head - jaw_cut

        # -X End: 12-point Ring Box End with hex/12-point internal bore
        box_r = jaw * 0.88
        box_cx = -beam_l * 0.5 - box_r * 0.62
        box_head = self.cylinder(radius=box_r, height=t * 1.25, segments=32, center=True).translate(
            box_cx, 0.0, t * 0.62
        )
        box_bore = self.cylinder(radius=jaw * 0.54, height=t * 2.2, segments=12, center=True).translate(
            box_cx, 0.0, t * 0.62
        )
        box_end = box_head - box_bore

        # Contrasting embossed grip inlay badge along the I-beam center
        badge = self.beveled_box(beam_l * 0.46, beam_w * 0.34, t + 0.5, bevel=0.5).translate(0.0, 0.0, t * 0.5)
        wrench = beam + open_end + box_end
        self.part(wrench, material="chrome" if paint_material == "chrome" else "alloy", name="forged_wrench_body")
        self.part(badge, material="carbon", name="grip_inlay_badge")
        return wrench

    def sculpt_electric_motor(
        self,
        *,
        style: str = "nema_stepper",
        diameter: float = 42.3,
        length: float = 42.0,
        shaft_r: float = 2.5,
        shaft_len: float = 22.0,
        fins: int = 16,
        paint_material: str = "paint_black",
    ) -> Solid:
        """
        Precision showroom-grade electric motor builder.
        Styles: 'nema_stepper' (NEMA-14/17/23 square stepper), 'bldc_outrunner' (brushless drone/RC motor),
        'ac_induction' (finned TEFC industrial AC motor). 100% single-solid watertight multi-material PBR.
        """
        st = (style or "nema_stepper").strip().lower()
        D = max(22.0, min(float(diameter), 110.0))
        L = max(22.0, min(float(length), 190.0))
        sr = max(1.8, min(float(shaft_r), D * 0.22))
        sl = max(10.0, min(float(shaft_len), 45.0))

        if st == "bldc_outrunner":
            r = D * 0.5
            # Machined 4-bolt base mounting flange resting flat on z=0
            base_h = 5.5
            base_flange = self.cylinder(radius=r * 1.04, height=base_h, segments=36, center=False)
            for a in (45, 135, 225, 315):
                ang = math.radians(a)
                ear = self.cylinder(radius=4.2, height=base_h, segments=18, center=False).translate(
                    (r + 2.2) * math.cos(ang), (r + 2.2) * math.sin(ang), 0.0
                )
                hole = self.cylinder(radius=1.7, height=base_h + 4.0, segments=14, center=False).translate(
                    (r + 2.2) * math.cos(ang), (r + 2.2) * math.sin(ang), -1.0
                )
                base_flange = (base_flange + ear) - hole
            # Inner exposed copper/orange stator core
            stator = self.cylinder(radius=r * 0.78, height=L * 0.72, segments=32, center=False).translate(
                0.0, 0.0, base_h - 1.0
            )
            # Anodized outer rotating bell with top cooling vents & radial ribs
            bell = self.cylinder(radius=r, height=L * 0.68, segments=36, center=False).translate(
                0.0, 0.0, base_h + 2.5
            )
            bell_cap = self.cone(r, r * 0.78, 4.5, segments=36, center=False).translate(
                0.0, 0.0, base_h + 2.5 + L * 0.68
            )
            bell_full = bell + bell_cap
            n_vents = max(4, min(int(fins), 8))
            for i in range(n_vents):
                ang = math.radians(i * (360.0 / n_vents))
                slot = (
                    self.beveled_box(r * 0.30, 2.2, 4.0, bevel=0.4)
                    .rotate(0.0, 0.0, i * (360.0 / n_vents))
                    .translate(r * 0.46 * math.cos(ang), r * 0.46 * math.sin(ang), base_h + 2.5 + L * 0.68 + 3.0)
                )
                bell_full = bell_full - slot
            # Precision steel prop shaft + conical spinner nut
            shaft_z0 = base_h + L * 0.68 + 4.0
            shaft = self.cylinder(radius=sr, height=sl, segments=24, center=False).translate(0.0, 0.0, shaft_z0 - 4.0)
            spinner = self.cone(sr * 2.2, sr * 0.7, 7.5, segments=24, center=False).translate(0.0, 0.0, shaft_z0 + 1.0)
            bell_mat = paint_material if paint_material not in {"paint_black", "paint_orange"} else "paint_blue"
            self.part(bell_full, material=bell_mat, name="rotor_bell")
            self.part(base_flange + shaft + spinner, material="alloy", name="flange_prop_shaft")
            self.part(stator, material="paint_orange", name="copper_windings")
            return bell_full

        if st == "ac_induction":
            r = D * 0.5
            cz = r + 7.5
            # Cylindrical stator barrel along X with radial cast cooling fins
            barrel = (
                self.cylinder(radius=r * 0.86, height=L * 0.66, segments=32, center=True)
                .rotate(0.0, 90.0, 0.0)
                .translate(0.0, 0.0, cz)
            )
            fin_parts: list[Solid] = [barrel]
            n_fins = max(8, min(int(fins), 20))
            for i in range(n_fins):
                ang = math.radians(i * (360.0 / n_fins))
                fin = (
                    self.box(L * 0.60, 2.2, r * 0.24, center=True)
                    .rotate(i * (360.0 / n_fins), 0.0, 0.0)
                    .translate(0.0, (r * 0.88) * math.sin(ang), cz + (r * 0.88) * math.cos(ang))
                )
                fin_parts.append(fin)
            # Front drive endbell + rear fan cowl
            front_bell = (
                self.cone(r * 0.86, r * 0.58, L * 0.14, segments=32, center=False)
                .rotate(0.0, 90.0, 0.0)
                .translate(L * 0.32, 0.0, cz)
            )
            rear_cowl = (
                self.cylinder(radius=r * 0.90, height=L * 0.20, segments=32, center=True)
                .rotate(0.0, 90.0, 0.0)
                .translate(-L * 0.40, 0.0, cz)
            )
            # Slotted cast mounting feet resting flat on z=0
            feet = self.beveled_box(L * 0.56, D * 0.96, 6.5, bevel=1.0).translate(0.0, 0.0, 3.25)
            feet_pedestal = self.box(L * 0.48, D * 0.62, cz - 4.0, center=True).translate(0.0, 0.0, (cz + 3.0) * 0.5)
            for sx in (-1.0, 1.0):
                for sy in (-1.0, 1.0):
                    slot = self.cylinder(radius=3.2, height=12.0, segments=16, center=True).translate(
                        sx * L * 0.20, sy * D * 0.38, 3.0
                    )
                    feet = feet - slot
            # Top terminal junction box
            jbox = self.beveled_box(L * 0.24, D * 0.42, 16.0, bevel=1.8).translate(0.0, 0.0, cz + r + 5.0)
            # Keyed stainless output shaft projecting along +X
            shaft = (
                self.cylinder(radius=sr, height=sl + 12.0, segments=28, center=False)
                .rotate(0.0, 90.0, 0.0)
                .translate(L * 0.42, 0.0, cz)
            )
            key = self.box(sl * 0.72, sr * 0.45, sr * 0.45, center=True).translate(
                L * 0.42 + sl * 0.55, 0.0, cz + sr * 0.92
            )
            stator_body = self.union(*fin_parts, front_bell, rear_cowl, feet, feet_pedestal)
            self.part(stator_body, material=paint_material if paint_material != "paint_black" else "paint_blue", name="finned_stator")
            self.part(jbox, material="carbon", name="terminal_junction_box")
            self.part(shaft + key, material="chrome", name="keyed_output_shaft")
            return stator_body

        # Default Electric Motor: Exact NEMA-14/17/23 Stepper Motor resting cleanly on z=0
        # Orientation: Shaft projects along +X, motor rests flat on its bottom side at z=0
        cz = D * 0.5
        mid_len = L * 0.58
        cap_len = L * 0.21
        stator_mid = self.beveled_box(mid_len, D, D, bevel=3.2).translate(0.0, 0.0, cz)
        front_cap = self.beveled_box(cap_len, D * 0.99, D * 0.99, bevel=3.0).translate(
            mid_len * 0.5 + cap_len * 0.5 - 0.5, 0.0, cz
        )
        rear_cap = self.beveled_box(cap_len, D * 0.99, D * 0.99, bevel=3.0).translate(
            -(mid_len * 0.5 + cap_len * 0.5 - 0.5), 0.0, cz
        )
        # 4 corner M3 mounting holes on the front faceplate
        hole_off = D * 0.365
        for sy in (-1.0, 1.0):
            for sz in (-1.0, 1.0):
                h = (
                    self.cylinder(radius=1.7, height=10.0, segments=14, center=True)
                    .rotate(0.0, 90.0, 0.0)
                    .translate(L * 0.5, sy * hole_off, cz + sz * hole_off)
                )
                front_cap = front_cap - h
        # Circular front pilot boss ring
        pilot = (
            self.cylinder(radius=D * 0.26, height=4.0, segments=32, center=False)
            .rotate(0.0, 90.0, 0.0)
            .translate(L * 0.5 - 1.0, 0.0, cz)
        )
        # Precision D-cut stainless output shaft
        shaft = (
            self.cylinder(radius=sr, height=sl + 4.0, segments=28, center=False)
            .rotate(0.0, 90.0, 0.0)
            .translate(L * 0.5 - 2.0, 0.0, cz)
        )
        d_flat = self.box(sl * 0.78, sr * 2.4, sr * 0.6, center=True).translate(
            L * 0.5 + sl * 0.55, 0.0, cz + sr * 0.95
        )
        shaft = shaft - d_flat
        # Rear JST 4-pin wiring connector housing on top-rear
        jst = self.beveled_box(10.0, 16.0, 7.0, bevel=0.8).translate(-L * 0.36, 0.0, D + 2.2)

        self.part(stator_mid, material="paint_black", name="laminated_stator")
        self.part(front_cap + rear_cap + pilot, material="alloy", name="alloy_endbells")
        self.part(shaft, material="chrome", name="d_cut_shaft")
        self.part(jst, material="headlight", name="jst_connector")
        return stator_mid

    def sculpt_diesel_engine(
        self,
        *,
        style: str = "inline6_turbo",
        length: float = 145.0,
        width: float = 74.0,
        height: float = 90.0,
        cylinders: int = 6,
        flywheel_r: float = 21.0,
        paint_material: str = "paint_red",
    ) -> Solid:
        """
        Precision showroom-grade heavy-duty diesel engine assembly builder.
        Styles: 'inline6_turbo' (cast block, 6 injectors, snail turbocharger, flywheel, pulleys & fan),
        'v8_marine' (90-deg V8 twin-turbo diesel w/ front intercooler & exhaust risers).
        100% single connected watertight multi-material solid resting cleanly on z=0.
        """
        st = (style or "inline6_turbo").strip().lower()
        L = max(95.0, min(float(length), 210.0))
        W = max(50.0, min(float(width), 125.0))
        H = max(56.0, min(float(height), 130.0))
        fw_r = max(14.0, min(float(flywheel_r), H * 0.34))

        sump_h = H * 0.22
        block_h = H * 0.44
        head_h = H * 0.22
        block_l = L * 0.74
        block_w = W * (0.52 if st == "inline6_turbo" else 0.56)

        # Ribbed heavy cast oil pan sump + mounting cradle feet resting flat on z=0
        sump = self.beveled_box(block_l * 0.94, block_w * 0.92, sump_h, bevel=3.0).translate(
            0.0, 0.0, sump_h * 0.5
        )
        mount_feet = self.beveled_box(block_l * 0.82, block_w * 1.24, 5.5, bevel=1.0).translate(0.0, 0.0, 2.75)

        # Rear toothed starter flywheel + bellhousing collar (-X end)
        fw_x = -block_l * 0.5 - 6.0
        fw_z = sump_h + block_h * 0.32
        fw_hub = (
            self.cylinder(radius=fw_r * 0.55, height=14.0, segments=28, center=True)
            .rotate(0.0, 90.0, 0.0)
            .translate(fw_x + 4.0, 0.0, fw_z)
        )
        flywheel = (
            self.cylinder(radius=fw_r, height=7.5, segments=40, center=True)
            .rotate(0.0, 90.0, 0.0)
            .translate(fw_x, 0.0, fw_z)
        )

        # Front harmonic balancer + serpentine belt pulleys + cooling fan (+X end, anchored deep into timing cover)
        front_x = block_l * 0.5 + 3.0
        pulley_crank = (
            self.cylinder(radius=fw_r * 0.54, height=12.0, segments=28, center=True)
            .rotate(0.0, 90.0, 0.0)
            .translate(front_x - 1.5, 0.0, fw_z)
        )
        pulley_wp = (
            self.cylinder(radius=fw_r * 0.36, height=12.0, segments=24, center=True)
            .rotate(0.0, 90.0, 0.0)
            .translate(front_x - 1.5, 0.0, fw_z + fw_r * 0.85)
        )
        pulley_alt = (
            self.cylinder(radius=fw_r * 0.28, height=11.0, segments=20, center=True)
            .rotate(0.0, 90.0, 0.0)
            .translate(front_x - 1.5, -block_w * 0.42, fw_z + fw_r * 0.65)
        )
        belt_1 = self.beveled_box(4.5, block_w * 0.58, fw_r * 1.05, bevel=0.8).translate(
            front_x, -block_w * 0.18, fw_z + fw_r * 0.45
        )
        # 6-blade front cooling fan
        fan_hub = (
            self.cylinder(radius=5.5, height=12.0, segments=20, center=True)
            .rotate(0.0, 90.0, 0.0)
            .translate(front_x + 4.5, 0.0, fw_z + fw_r * 0.85)
        )
        fan_parts: list[Solid] = [fan_hub]
        for bi in range(6):
            blade = (
                self.beveled_box(2.0, 5.5, fw_r * 0.95, bevel=0.4)
                .rotate(0.0, 18.0, 0.0)
                .translate(0.0, 0.0, fw_r * 0.45)
                .rotate(bi * 60.0, 0.0, 0.0)
                .translate(front_x + 7.5, 0.0, fw_z + fw_r * 0.85)
            )
            fan_parts.append(blade)

        chrome_parts: list[Solid] = [fw_hub, flywheel, pulley_crank, pulley_wp, pulley_alt]
        carbon_parts: list[Solid] = [sump, mount_feet, belt_1, *fan_parts]
        alloy_parts: list[Solid] = []

        if st == "v8_marine":
            # 90-degree heavy V8 diesel block with twin angled banks & twin top turbochargers
            core = self.beveled_box(block_l, block_w * 0.82, block_h * 0.85, bevel=2.5).translate(
                0.0, 0.0, sump_h + block_h * 0.42
            )
            bank_l = (
                self.beveled_box(block_l * 0.94, block_w * 0.56, block_h * 0.95, bevel=2.4)
                .rotate(42.0, 0.0, 0.0)
                .translate(0.0, block_w * 0.28, sump_h + block_h * 0.68)
            )
            bank_r = (
                self.beveled_box(block_l * 0.94, block_w * 0.56, block_h * 0.95, bevel=2.4)
                .rotate(-42.0, 0.0, 0.0)
                .translate(0.0, -block_w * 0.28, sump_h + block_h * 0.68)
            )
            vc_l = (
                self.beveled_box(block_l * 0.88, block_w * 0.44, 11.0, bevel=2.2)
                .rotate(42.0, 0.0, 0.0)
                .translate(0.0, block_w * 0.50, sump_h + block_h * 1.02)
            )
            vc_r = (
                self.beveled_box(block_l * 0.88, block_w * 0.44, 11.0, bevel=2.2)
                .rotate(-42.0, 0.0, 0.0)
                .translate(0.0, -block_w * 0.50, sump_h + block_h * 1.02)
            )
            # Twin top-mounted snail turbochargers + front heat-exchanger intercooler box
            t_z = H - 14.0
            ped_bot = sump_h + block_h * 0.45
            ped_h = max(20.0, t_z - ped_bot + 4.0)
            for sy in (-1.0, 1.0):
                t_scroll = (
                    self.torus(major_r=8.5, minor_r=4.6)
                    .rotate(90.0, 0.0, 0.0)
                    .translate(-block_l * 0.18, sy * (block_w * 0.28), t_z)
                )
                t_core = (
                    self.cylinder(radius=6.2, height=16.0, segments=24, center=True)
                    .rotate(0.0, 90.0, 0.0)
                    .translate(-block_l * 0.18, sy * (block_w * 0.28), t_z)
                )
                t_pipe = (
                    self.cylinder(radius=4.2, height=block_l * 0.56, segments=20, center=True)
                    .rotate(0.0, 90.0, 0.0)
                    .translate(block_l * 0.10, sy * (block_w * 0.28), t_z - 2.0)
                )
                t_ped = self.box(14.0, 8.5, ped_h, center=True).translate(
                    -block_l * 0.18, sy * (block_w * 0.28), (t_z + ped_bot) * 0.5
                )
                alloy_parts.extend([t_scroll, t_core, t_pipe, t_ped])
            intercooler = self.beveled_box(16.0, block_w * 1.15, 22.0, bevel=2.0).translate(
                block_l * 0.42, 0.0, t_z - 4.0
            )
            alloy_parts.extend([vc_l, vc_r, intercooler])
            block_main = core + bank_l + bank_r
        else:
            # Classic Heavy Inline-6 Turbo Diesel Block
            n_cyl = max(4, min(int(cylinders), 8))
            block_main = self.beveled_box(block_l, block_w, block_h, bevel=2.4).translate(
                0.0, 0.0, sump_h + block_h * 0.5 - 1.0
            )
            cyl_head = self.beveled_box(block_l * 0.96, block_w * 0.96, head_h, bevel=1.8).translate(
                0.0, 0.0, sump_h + block_h + head_h * 0.5 - 2.0
            )
            valve_cover = self.beveled_box(block_l * 0.88, block_w * 0.74, H * 0.14, bevel=2.6).translate(
                0.0, 0.0, sump_h + block_h + head_h + H * 0.05 - 2.0
            )
            alloy_parts.extend([cyl_head])
            carbon_parts.append(valve_cover)

            # Inline fuel injector bosses + exhaust manifold runners feeding side snail turbocharger!
            mani_y = block_w * 0.5 + 5.5
            mani_z = sump_h + block_h + head_h * 0.35
            mani_log = (
                self.cylinder(radius=4.5, height=block_l * 0.82, segments=22, center=True)
                .rotate(0.0, 90.0, 0.0)
                .translate(0.0, mani_y, mani_z)
            )
            carbon_parts.append(mani_log)
            for ci in range(n_cyl):
                cx = -block_l * 0.38 + (block_l * 0.76 * ci / max(n_cyl - 1, 1))
                inj = self.cylinder(radius=2.6, height=8.5, segments=16, center=True).translate(
                    cx, -block_w * 0.24, sump_h + block_h + head_h + H * 0.10
                )
                runner = (
                    self.cylinder(radius=3.2, height=11.0, segments=16, center=True)
                    .rotate(90.0, 0.0, 0.0)
                    .translate(cx, block_w * 0.5 + 1.5, mani_z)
                )
                chrome_parts.append(inj)
                carbon_parts.append(runner)

            # Iconic Side-Mounted Twin-Scroll Snail Turbocharger (turbine + compressor + charge pipe!)
            turbo_y = mani_y + 8.5
            turbo_z = mani_z + 3.0
            turbine = self.torus(major_r=8.2, minor_r=4.8).rotate(0.0, 90.0, 0.0).translate(-6.0, turbo_y, turbo_z)
            compressor = self.torus(major_r=9.2, minor_r=5.2).rotate(0.0, 90.0, 0.0).translate(7.5, turbo_y, turbo_z)
            turbo_chra = (
                self.cylinder(radius=6.0, height=18.0, segments=24, center=True)
                .rotate(0.0, 90.0, 0.0)
                .translate(0.5, turbo_y, turbo_z)
            )
            turbo_neck = self.box(10.0, 14.0, 8.5, center=True).translate(-2.0, mani_y + 3.5, mani_z)
            charge_pipe = (
                self.cylinder(radius=4.2, height=block_w * 0.92, segments=20, center=True)
                .rotate(90.0, 0.0, 0.0)
                .translate(8.0, 6.0, sump_h + block_h + head_h + 4.0)
            )
            charge_riser = self.cylinder(radius=4.2, height=18.0, segments=20, center=True).translate(
                8.0, turbo_y - 2.0, turbo_z + 8.0
            )
            carbon_parts.extend([turbine, turbo_neck])
            alloy_parts.extend([compressor, turbo_chra, charge_pipe, charge_riser])

        self.part(block_main, material=paint_material, name="diesel_engine_block")
        self.part(self.union(*alloy_parts), material="alloy", name="heads_turbo_intake")
        self.part(self.union(*carbon_parts), material="carbon", name="sump_manifold_fan")
        self.part(self.union(*chrome_parts), material="chrome", name="flywheel_pulleys")
        return block_main

    def sculpt_gas_engine(
        self,
        *,
        style: str = "v8_blower",
        length: float = 138.0,
        width: float = 100.0,
        height: float = 105.0,
        flywheel_r: float = 20.0,
        shaft_r: float = 6.0,
        paint_material: str = "paint_orange",
    ) -> Solid:
        """
        Precision showroom-grade gasoline engine builder.
        Styles: 'v8_blower' (muscle-car V8 with Roots supercharger blower, chrome scoop, belt drive & 4-into-1 headers),
        'ohv_single' (4-stroke small OHV utility gas engine with finned cylinder, fuel tank, pull starter & PTO shaft).
        100% single connected watertight multi-material solid resting cleanly on z=0.
        """
        st = (style or "v8_blower").strip().lower()
        L = max(85.0, min(float(length), 200.0))
        W = max(65.0, min(float(width), 140.0))
        H = max(65.0, min(float(height), 140.0))

        if st == "ohv_single":
            sr = max(3.5, min(float(shaft_r), 12.0))
            base = self.beveled_box(L * 0.72, W * 0.78, 6.5, bevel=1.2).translate(0.0, 0.0, 3.25)
            crankcase = self.beveled_box(L * 0.56, W * 0.58, H * 0.42, bevel=3.5).translate(
                0.0, 0.0, 6.0 + H * 0.21
            )
            # Slanted finned aluminum OHV cylinder barrel + valve cover
            cyl_base = (
                self.cylinder(radius=W * 0.21, height=H * 0.44, segments=28, center=True)
                .rotate(26.0, 0.0, 0.0)
                .translate(0.0, -W * 0.14, H * 0.54)
            )
            fin_list: list[Solid] = [crankcase, cyl_base]
            for fi in range(6):
                fin = (
                    self.cylinder(radius=W * 0.27, height=2.2, segments=28, center=True)
                    .rotate(26.0, 0.0, 0.0)
                    .translate(0.0, -W * 0.11 - fi * 2.1, H * 0.42 + fi * 4.4)
                )
                fin_list.append(fin)
            ohv_cover = (
                self.beveled_box(28.0, 26.0, 12.0, bevel=3.0)
                .rotate(26.0, 0.0, 0.0)
                .translate(0.0, -W * 0.26, H * 0.76)
            )
            # Top-mounted steel red fuel tank + chrome filler cap
            tank = self.beveled_box(L * 0.46, W * 0.42, H * 0.28, bevel=4.5).translate(
                0.0, W * 0.18, H * 0.72
            )
            cap = self.cylinder(radius=6.5, height=5.0, segments=20, center=False).translate(
                -L * 0.08, W * 0.20, H * 0.85
            )
            # Round side recoil pull-starter shroud + T-handle (-X side)
            recoil = (
                self.cylinder(radius=W * 0.28, height=15.0, segments=32, center=True)
                .rotate(0.0, 90.0, 0.0)
                .translate(-L * 0.32, 0.0, H * 0.34)
            )
            pull_handle = self.beveled_box(6.5, 16.0, 6.0, bevel=1.2).translate(-L * 0.35, W * 0.20, H * 0.48)
            pull_cord = self.cylinder(radius=3.2, height=18.0, segments=12, center=True).rotate(35, 0, 0).translate(
                -L * 0.33, W * 0.13, H * 0.41
            )
            # Black side air cleaner box + exhaust muffler box
            air_box = self.beveled_box(28.0, 22.0, 26.0, bevel=2.5).translate(L * 0.26, -W * 0.22, H * 0.62)
            muffler = self.beveled_box(30.0, 24.0, 24.0, bevel=3.0).translate(-L * 0.26, -W * 0.22, H * 0.62)
            # Horizontal keyed PTO output shaft (+X side)
            pto = (
                self.cylinder(radius=sr, height=L * 0.32, segments=24, center=False)
                .rotate(0.0, 90.0, 0.0)
                .translate(L * 0.24, 0.0, H * 0.28)
            )
            self.part(self.union(*fin_list, base), material="alloy", name="finned_engine_block")
            self.part(tank + recoil, material=paint_material if paint_material != "paint_orange" else "paint_red", name="fuel_tank_shroud")
            self.part(air_box + muffler + pull_handle + pull_cord, material="carbon", name="airbox_muffler")
            self.part(ohv_cover + cap + pto, material="chrome", name="ohv_cover_pto_shaft")
            return crankcase

        # Default Gas Engine: Iconic 90-Degree V8 Muscle Car Supercharged Blower Engine!
        fw_r = max(14.0, min(float(flywheel_r), H * 0.28))
        block_l = L * 0.72
        block_w = W * 0.48
        sump_h = H * 0.19
        block_h = H * 0.34

        sump = self.beveled_box(block_l * 0.90, block_w * 0.78, sump_h, bevel=3.0).translate(0.0, 0.0, sump_h * 0.5)
        mounts = self.beveled_box(block_l * 0.70, block_w * 1.18, 5.0, bevel=1.0).translate(0.0, 0.0, 2.5)
        v_core = self.beveled_box(block_l, block_w * 0.76, block_h, bevel=2.4).translate(
            0.0, 0.0, sump_h + block_h * 0.5 - 1.0
        )
        bank_l = (
            self.beveled_box(block_l * 0.94, block_w * 0.56, block_h * 0.95, bevel=2.2)
            .rotate(44.0, 0.0, 0.0)
            .translate(0.0, block_w * 0.26, sump_h + block_h * 0.72)
        )
        bank_r = (
            self.beveled_box(block_l * 0.94, block_w * 0.56, block_h * 0.95, bevel=2.2)
            .rotate(-44.0, 0.0, 0.0)
            .translate(0.0, -block_w * 0.26, sump_h + block_h * 0.72)
        )
        # Twin angled finned aluminum valve covers
        vc_l = (
            self.beveled_box(block_l * 0.88, block_w * 0.42, 11.0, bevel=2.2)
            .rotate(44.0, 0.0, 0.0)
            .translate(0.0, block_w * 0.48, sump_h + block_h * 1.05)
        )
        vc_r = (
            self.beveled_box(block_l * 0.88, block_w * 0.42, 11.0, bevel=2.2)
            .rotate(-44.0, 0.0, 0.0)
            .translate(0.0, -block_w * 0.48, sump_h + block_h * 1.05)
        )
        # Intake manifold valley + Towering Roots-style Ribbed Supercharger Blower + Chrome Bug-Catcher Scoop!
        valley = self.beveled_box(block_l * 0.78, block_w * 0.66, 17.0, bevel=2.0).translate(
            0.0, 0.0, sump_h + block_h + 4.5
        )
        blower_z = sump_h + block_h + 18.0
        blower = self.beveled_box(block_l * 0.66, block_w * 0.62, 18.0, bevel=3.0).translate(0.0, 0.0, blower_z)
        snout = (
            self.cylinder(radius=6.2, height=block_l * 0.34, segments=24, center=True)
            .rotate(0.0, 90.0, 0.0)
            .translate(block_l * 0.40, 0.0, blower_z)
        )
        scoop_z = blower_z + 13.5
        scoop = self.beveled_box(block_l * 0.52, block_w * 0.56, 13.0, bevel=2.4).translate(
            block_l * 0.06, 0.0, scoop_z
        )
        # 3 Iconic red butterfly intake throttle valves on front of scoop
        butterflies: list[Solid] = []
        for by in (-block_w * 0.16, 0.0, block_w * 0.16):
            bf = (
                self.cylinder(radius=3.6, height=5.0, segments=20, center=True)
                .rotate(0.0, 90.0, 0.0)
                .translate(block_l * 0.31, by, scoop_z)
            )
            butterflies.append(bf)

        # Wide toothed blower drive belt & front pulleys (+X end)
        front_x = block_l * 0.51 + 3.0
        crank_z = sump_h + block_h * 0.32
        p_top = (
            self.cylinder(radius=8.5, height=9.5, segments=28, center=True)
            .rotate(0.0, 90.0, 0.0)
            .translate(front_x, 0.0, blower_z)
        )
        p_bot = (
            self.cylinder(radius=10.5, height=9.5, segments=28, center=True)
            .rotate(0.0, 90.0, 0.0)
            .translate(front_x, 0.0, crank_z)
        )
        crank_nose = (
            self.cylinder(radius=6.0, height=12.0, segments=20, center=True)
            .rotate(0.0, 90.0, 0.0)
            .translate(block_l * 0.48, 0.0, crank_z)
        )
        belt_h = blower_z - crank_z + 4.0
        belt = self.beveled_box(8.0, 17.5, belt_h, bevel=1.2).translate(front_x, 0.0, (blower_z + crank_z) * 0.5)

        # Swept 4-into-1 chrome exhaust headers on BOTH left & right banks
        header_parts: list[Solid] = [scoop, p_top, p_bot, crank_nose]
        for sy in (-1.0, 1.0):
            collector = (
                self.cylinder(radius=5.2, height=block_l * 0.72, segments=22, center=True)
                .rotate(0.0, 90.0, 0.0)
                .translate(-block_l * 0.14, sy * (W * 0.42), sump_h + block_h * 0.34)
            )
            header_parts.append(collector)
            pipe_len = max(W * 0.36, block_h * 0.85)
            for ci in range(4):
                px = -block_l * 0.32 + ci * (block_l * 0.21)
                pipe = (
                    self.cylinder(radius=3.6, height=pipe_len, segments=16, center=True)
                    .rotate(sy * 48.0, 0.0, 0.0)
                    .translate(px, sy * (W * 0.32), sump_h + block_h * 0.54)
                )
                header_parts.append(pipe)

        # Rear clutch flywheel (-X end)
        flywheel = (
            self.cylinder(radius=fw_r, height=7.0, segments=36, center=True)
            .rotate(0.0, 90.0, 0.0)
            .translate(-block_l * 0.54, 0.0, crank_z)
        )
        fw_hub = (
            self.cylinder(radius=fw_r * 0.52, height=12.0, segments=24, center=True)
            .rotate(0.0, 90.0, 0.0)
            .translate(-block_l * 0.50, 0.0, crank_z)
        )
        header_parts.extend([flywheel, fw_hub])

        v8_block = v_core + bank_l + bank_r + self.union(*butterflies)
        self.part(v8_block, material=paint_material, name="v8_engine_block")
        self.part(vc_l + vc_r + valley + blower + snout, material="alloy", name="blower_valve_covers")
        self.part(sump + mounts + belt, material="carbon", name="oil_pan_drive_belt")
        self.part(self.union(*header_parts), material="chrome", name="chrome_scoop_headers")
        return v8_block

    def sculpt_rc(
        self,
        *,
        style: str = "buggy",
        length: float = 165.0,
        width: float = 96.0,
        height: float = 56.0,
        wheel_r: float = 22.0,
        lift: float = 11.5,
        paint_material: str = "paint_orange",
    ) -> Solid:
        """
        Precision showroom-grade 1/10-scale RC vehicle builder.
        Styles: 'buggy' (desert racing buggy w/ carbon shock towers, coilovers, tubular roll cage, brushless motor & knobby tires),
        'crawler' (4WD lifted rock crawler w/ twin ladder rails, solid axles, winch bumper, roof rack & mud tires),
        'drift_car' (low-slung widebody RC drift chassis w/ exposed upper deck & GT wing).
        100% single connected watertight multi-material solid resting cleanly on z=0.
        """
        st = (style or "buggy").strip().lower()
        L = max(100.0, min(float(length), 220.0))
        W = max(55.0, min(float(width), 135.0))
        H = max(32.0, min(float(height), 95.0))
        wr = max(11.0, min(float(wheel_r), H * 0.52))
        ww = wr * 0.72
        cl = max(6.0, min(float(lift), wr * 1.15))

        if st == "drift_car":
            return self.sculpt_vehicle(
                style="hypercar",
                length=L,
                width=W,
                height=H,
                ride_height=cl,
                wheel_r=wr,
                wheel_w=ww,
                spokes=8,
                wing_style="gt",
                wing_height=9.5,
                dorsal_fin=False,
                diffuser_fins=4,
                headlight_style="twin",
                taillight_style="bar",
                paint_material=paint_material,
            )

        wb = L * 0.62
        fx = wb * 0.50
        rx = -wb * 0.50
        track = W - ww * 0.92
        chassis_w = track * 0.50

        carbon_parts: list[Solid] = []
        alloy_parts: list[Solid] = []
        paint_parts: list[Solid] = []

        if st == "crawler":
            # 4WD Rock Crawler: Twin C-channel ladder rails, solid axle differentials, 4-link struts, armored cab & roof rack
            rail_h = 6.5
            rail_z = cl + wr * 0.42
            for sy in (-1.0, 1.0):
                rail = self.beveled_box(L * 0.92, 4.2, rail_h, bevel=0.6).translate(0.0, sy * (chassis_w * 0.42), rail_z)
                carbon_parts.append(rail)
            skid = self.beveled_box(L * 0.46, chassis_w * 0.92, 5.0, bevel=0.8).translate(0.0, 0.0, rail_z - 2.0)
            carbon_parts.append(skid)

            # Lifted front & rear solid axle housings with differential pumpkins + 4 coilover shocks
            for ax in (fx, rx):
                diff = self.sphere(radius=7.2, segments=20).translate(ax, 0.0, wr)
                carbon_parts.append(diff)
                # 4-link bars + angled coilover shock struts connecting axle up to ladder rails
                for sy in (-1.0, 1.0):
                    link = (
                        self.cylinder(radius=2.2, height=wb * 0.45, segments=12, center=True)
                        .rotate(0.0, 90.0, 0.0)
                        .translate(ax * 0.52, sy * chassis_w * 0.36, (wr + rail_z) * 0.5)
                    )
                    shock = (
                        self.cylinder(radius=3.2, height=rail_z - wr + 14.0, segments=16, center=True)
                        .translate(ax, sy * chassis_w * 0.46, (wr + rail_z) * 0.5 + 4.0)
                    )
                    alloy_parts.extend([link, shock])

            # Armored Cab-Forward Crawler Body Shell + Flatbed Rear Cage + Roof Rack + Winch Bumper
            body_z0 = rail_z + 2.0
            cab_h = H - body_z0 - 5.0
            hood = self.beveled_box(L * 0.34, chassis_w * 1.18, cab_h * 0.52, bevel=2.4).translate(
                L * 0.24, 0.0, body_z0 + cab_h * 0.26
            )
            cab = self.beveled_box(L * 0.38, chassis_w * 1.24, cab_h, bevel=2.8).translate(
                -L * 0.04, 0.0, body_z0 + cab_h * 0.50
            )
            bed = self.beveled_box(L * 0.32, chassis_w * 1.16, cab_h * 0.44, bevel=2.0).translate(
                -L * 0.32, 0.0, body_z0 + cab_h * 0.22
            )
            paint_parts.extend([hood, cab, bed])

            # Recessed tinted windshield & side cab windows
            win_front = self.beveled_box(4.5, chassis_w * 1.06, cab_h * 0.36, bevel=0.6).translate(
                L * 0.145, 0.0, body_z0 + cab_h * 0.72
            )
            win_side = self.beveled_box(L * 0.28, chassis_w * 1.28, cab_h * 0.34, bevel=0.6).translate(
                -L * 0.04, 0.0, body_z0 + cab_h * 0.72
            )
            self.part(win_front + win_side, material="glass", name="crawler_windows")

            # Roof expedition rack + front winch bumper + glowing LED roof lightbar
            rack = self.beveled_box(L * 0.34, chassis_w * 1.08, 4.0, bevel=0.7).translate(
                -L * 0.04, 0.0, H - 3.5
            )
            bumper = self.beveled_box(9.0, chassis_w * 1.32, 7.5, bevel=1.2).translate(L * 0.46, 0.0, rail_z + 2.5)
            carbon_parts.extend([rack, bumper])
            lightbar = self.beveled_box(3.5, chassis_w * 0.92, 3.2, bevel=0.5).translate(
                L * 0.13, 0.0, H - 3.5
            )
            self.part(lightbar, material="headlight", name="led_lightbar")
            tl = self.beveled_box(3.5, chassis_w * 0.94, 3.0, bevel=0.5).translate(-L * 0.48, 0.0, body_z0 + cab_h * 0.32)
            self.part(tl, material="taillight", name="crawler_taillight")
        else:
            # 1/10 Scale RC Desert Racing Buggy: Flat carbon chassis pan, slotted shock towers,
            # A-arm wishbones, 4 angled coilovers, full tubular roll cage, brushless motor, rear wing!
            pan = self.beveled_box(L * 0.84, chassis_w * 1.06, 4.5, bevel=1.0).translate(0.0, 0.0, cl + 2.2)
            # Front & Rear vertical carbon shock towers
            st_f = self.beveled_box(4.8, chassis_w * 0.86, H * 0.44, bevel=1.2).translate(
                fx, 0.0, cl + H * 0.22
            )
            st_r = self.beveled_box(4.8, chassis_w * 0.96, H * 0.52, bevel=1.2).translate(
                rx, 0.0, cl + H * 0.26
            )
            # Front bumper guard + rear downforce racing wing on dual mounts
            f_bump = self.beveled_box(12.0, chassis_w * 0.98, 5.5, bevel=1.2).rotate(0.0, -18.0, 0.0).translate(
                L * 0.44, 0.0, cl + 4.0
            )
            wing = self.beveled_box(18.0, chassis_w * 1.36, 2.8, bevel=0.7).rotate(0.0, -14.0, 0.0).translate(
                -L * 0.42, 0.0, H * 0.84
            )
            wing_h = H * 0.84 - cl
            wing_strut = self.box(7.0, 3.4, wing_h + 2.0, center=True)
            carbon_parts.extend([
                pan, st_f, st_r, f_bump, wing,
                wing_strut.translate(-L * 0.38, chassis_w * 0.30, cl + wing_h * 0.5 + 1.0),
                wing_strut.translate(-L * 0.38, -chassis_w * 0.30, cl + wing_h * 0.5 + 1.0),
            ])

            # 4 Wide A-arm suspension wishbones + 4 angled anodized coilover shocks
            for ax, tow_z in ((fx, cl + H * 0.40), (rx, cl + H * 0.48)):
                for sy in (-1.0, 1.0):
                    arm = self.beveled_box(14.0, track * 0.44, 3.6, bevel=0.6).translate(
                        ax, sy * (track * 0.26), wr * 0.82
                    )
                    carbon_parts.append(arm)
                    shock = (
                        self.cylinder(radius=3.2, height=max(16.0, tow_z - wr + 8.0), segments=16, center=True)
                        .rotate(sy * 26.0, 0.0, 0.0)
                        .translate(ax, sy * (track * 0.34), (wr + tow_z) * 0.5)
                    )
                    alloy_parts.append(shock)

            # Sculpted aerodynamic RC Buggy hood/nose shell + driver cockpit cowl
            nose_shell = self.loft_profile([
                (-L * 0.24, chassis_w * 1.12, cl + 3.0, H * 0.78, 0.64),
                ( L * 0.06, chassis_w * 1.08, cl + 3.0, H * 0.72, 0.68),
                ( L * 0.28, chassis_w * 0.90, cl + 3.0, H * 0.48, 0.76),
                ( L * 0.42, chassis_w * 0.62, cl + 3.0, H * 0.32, 0.84),
            ], ring_points=24)
            paint_parts.append(nose_shell)

            # Tubular Roll Cage framing over cockpit anchored cleanly down into chassis pan & roof rails
            cage_h = H - cl
            for sy in (-1.0, 1.0):
                cy = sy * (chassis_w * 0.40)
                rail_top = (
                    self.cylinder(radius=2.5, height=L * 0.42, segments=14, center=True)
                    .rotate(0.0, 90.0, 0.0)
                    .translate(-L * 0.08, cy, H - 3.0)
                )
                pillar_f = (
                    self.cylinder(radius=2.6, height=cage_h * 1.08, segments=14, center=True)
                    .rotate(0.0, -14.0, 0.0)
                    .translate(L * 0.14, cy, cl + cage_h * 0.50)
                )
                pillar_r = (
                    self.cylinder(radius=2.6, height=cage_h * 1.08, segments=14, center=True)
                    .rotate(0.0, 14.0, 0.0)
                    .translate(-L * 0.28, cy, cl + cage_h * 0.50)
                )
                carbon_parts.extend([rail_top, pillar_f, pillar_r])
            cross_f = self.cylinder(radius=2.5, height=chassis_w * 0.86, segments=14, center=True).rotate(90, 0, 0).translate(
                L * 0.09, 0.0, H - 3.0
            )
            cross_r = self.cylinder(radius=2.5, height=chassis_w * 0.86, segments=14, center=True).rotate(90, 0, 0).translate(
                -L * 0.24, 0.0, H - 3.0
            )
            carbon_parts.extend([cross_f, cross_r])

            # Internal brushless motor can & LiPo pack visible inside rear bay
            rc_motor = (
                self.cylinder(radius=8.5, height=22.0, segments=24, center=True)
                .rotate(0.0, 90.0, 0.0)
                .translate(-L * 0.24, chassis_w * 0.16, cl + 12.0)
            )
            alloy_parts.append(rc_motor)
            roof_led = self.beveled_box(3.2, chassis_w * 0.76, 3.0, bevel=0.5).translate(L * 0.10, 0.0, H - 2.5)
            self.part(roof_led, material="headlight", name="buggy_led_bar")

        body_out = self.union(*paint_parts)
        self.part(body_out, material=paint_material, name="rc_body_shell")
        self.part(self.union(*carbon_parts), material="carbon", name="rc_chassis_cage")
        self.part(self.union(*alloy_parts), material="alloy", name="rc_shocks_drivetrain")

        # 4 Oversized Wide Knobby / Beadlock Off-Road RC Wheels grounded on z=0
        self.add_axle_pair(fx, track=track, wheel_r=wr, wheel_w=ww, axle_r=4.0, spokes=6)
        self.add_axle_pair(rx, track=track, wheel_r=wr, wheel_w=ww, axle_r=4.0, spokes=6)
        return body_out

    # --- General-Purpose Composable Precision Engineering Primitives ---

    def stack_z(
        self,
        base: Solid,
        top: Solid,
        overlap: float = 1.5,
        *,
        align_xy: bool = True,
        union: bool = False,
    ) -> Solid:
        """Places `top` solidly onto `base`'s top face (`base.z_max - overlap`) so parts NEVER float!
        Returns ONLY the repositioned `top` unless `union=True` (which returns `base + placed`)."""
        bmin, bmax = base.bounds
        tmin, tmax = top.bounds
        dx = ((bmin[0] + bmax[0]) - (tmin[0] + tmax[0])) * 0.5 if align_xy else 0.0
        dy = ((bmin[1] + bmax[1]) - (tmin[1] + tmax[1])) * 0.5 if align_xy else 0.0
        dz = (bmax[2] - float(overlap)) - tmin[2]
        placed = top.translate(dx, dy, dz)
        return (base + placed) if union else placed

    def attach(
        self,
        base: Solid,
        part: Solid,
        face: str = "+z",
        overlap: float = 1.5,
        offset: tuple[float, float, float] = (0.0, 0.0, 0.0),
        *,
        union: bool = False,
    ) -> Solid:
        """Snaps `part` flush onto any face ('+z','-z','+x','-x','+y','-y') of `base` with exact overlap.
        Returns ONLY the repositioned `part` unless `union=True` (which returns `base + placed`)."""
        bmin, bmax = base.bounds
        pmin, pmax = part.bounds
        bc = [(bmin[i] + bmax[i]) * 0.5 for i in range(3)]
        pc = [(pmin[i] + pmax[i]) * 0.5 for i in range(3)]
        # Preserve intentional off-center coordinates on orthogonal axes; center if part is still at origin
        dx = (bc[0] - pc[0]) if abs(pc[0]) < 0.05 else 0.0
        dy = (bc[1] - pc[1]) if abs(pc[1]) < 0.05 else 0.0
        dz = (bc[2] - pc[2]) if abs(pc[2]) < 0.05 else 0.0
        ov = float(overlap)
        f = face.strip().lower()
        if f == "+z":
            dz = (bmax[2] - ov) - pmin[2]
        elif f == "-z":
            dz = (bmin[2] + ov) - pmax[2]
        elif f == "+x":
            dx = (bmax[0] - ov) - pmin[0]
        elif f == "-x":
            dx = (bmin[0] + ov) - pmax[0]
        elif f == "+y":
            dy = (bmax[1] - ov) - pmin[1]
        elif f == "-y":
            dy = (bmin[1] + ov) - pmax[1]
        placed = part.translate(dx + float(offset[0]), dy + float(offset[1]), dz + float(offset[2]))
        return (base + placed) if union else placed

    def flange_plate(
        self,
        outer_r: float = 36.0,
        thickness: float = 8.0,
        *,
        bore_r: float = 12.0,
        bolt_count: int = 6,
        bolt_circle_r: float | None = None,
        bolt_r: float = 2.6,
        center: bool = False,
    ) -> Solid:
        """CNC bolted circular flange plate with center bore and symmetric bolt circle."""
        r_out = max(6.0, float(outer_r))
        th = max(2.0, float(thickness))
        plate = self.cylinder(radius=r_out, height=th, segments=48, center=center)
        z_c = 0.0 if center else th * 0.5
        cutters: list[Solid] = []
        if bore_r > 0.2:
            cutters.append(self.cylinder(radius=float(bore_r), height=th + 6.0, segments=36, center=True).translate(0, 0, z_c))
        n_b = max(0, min(int(bolt_count), 24))
        if n_b > 0 and bolt_r > 0.2:
            bcr = float(bolt_circle_r) if bolt_circle_r is not None else (r_out + max(bore_r, 4.0)) * 0.54
            b_hole = self.cylinder(radius=float(bolt_r), height=th + 6.0, segments=18, center=True).translate(0, 0, z_c)
            cutters.append(self.circular_pattern(b_hole, n_b, radius=bcr, axis="z"))
        return self.cut(plate, *cutters) if cutters else plate

    def knurled_cylinder(
        self,
        radius: float = 22.0,
        height: float = 26.0,
        *,
        flutes: int = 28,
        flute_depth: float = 1.0,
        bore_r: float = 0.0,
        center: bool = False,
    ) -> Solid:
        """Precision machined cylindrical knob / dial / collar with radial grip flutes."""
        r = max(4.0, float(radius))
        h = max(3.0, float(height))
        body = self.cylinder(radius=r, height=h, segments=48, center=center)
        z_c = 0.0 if center else h * 0.5
        n_f = max(8, min(int(flutes), 48))
        fd = max(0.3, min(float(flute_depth), r * 0.22))
        cut = self.cylinder(radius=fd * 1.15, height=h + 4.0, segments=10, center=True).translate(0, 0, z_c)
        flute_ring = self.circular_pattern(cut, n_f, radius=r + fd * 0.25, axis="z")
        res = body - flute_ring
        if bore_r > 0.2:
            res = res - self.cylinder(radius=float(bore_r), height=h + 6.0, segments=28, center=True).translate(0, 0, z_c)
        return res

    def finned_cylinder(
        self,
        radius: float = 18.0,
        height: float = 48.0,
        *,
        fin_count: int = 8,
        fin_r_add: float = 6.0,
        fin_t: float = 1.8,
        bore_r: float = 0.0,
        center: bool = False,
    ) -> Solid:
        """Air-cooled finned engine cylinder barrel / motor housing / cylindrical heatsink."""
        r = max(4.0, float(radius))
        h = max(8.0, float(height))
        core = self.cylinder(radius=r, height=h, segments=36, center=center)
        z0 = -h * 0.5 if center else 0.0
        n_f = max(2, min(int(fin_count), 24))
        parts: list[Solid] = [core]
        margin = max(2.5, h * 0.10)
        for i in range(n_f):
            zf = z0 + margin + (h - 2.0 * margin) * (i / max(n_f - 1, 1))
            parts.append(self.cylinder(radius=r + float(fin_r_add), height=float(fin_t), segments=36, center=True).translate(0, 0, zf))
        res = self.union(*parts)
        if bore_r > 0.2:
            res = res - self.cylinder(radius=float(bore_r), height=h + 6.0, segments=28, center=True).translate(0, 0, z0 + h * 0.5)
        return res

    def clevis_yoke(
        self,
        width: float = 44.0,
        depth: float = 34.0,
        height: float = 48.0,
        *,
        ear_t: float = 9.0,
        bore_r: float = 6.0,
        base_h: float = 14.0,
    ) -> Solid:
        """Machined U-shaped clevis / universal-joint yoke with rounded ears and aligned cross-pin bearing bores."""
        w, d, h = max(16.0, float(width)), max(12.0, float(depth)), max(20.0, float(height))
        et = max(3.5, min(float(ear_t), w * 0.32))
        bh = max(5.0, min(float(base_h), h * 0.45))
        ear_h = max(8.0, h - bh)
        ear_r = d * 0.5
        base = self.rounded_box(w, d, bh, r=min(4.0, d * 0.2), center=False)
        ear_x = w * 0.5 - et * 0.5
        pin_z = h - ear_r * 0.85
        ear_rect = self.box(et, d, max(4.0, pin_z - bh + 2.0), center=False).translate(-et * 0.5, -d * 0.5, bh - 1.5)
        ear_cap = self.cylinder(radius=ear_r, height=et, segments=32, center=True).rotate(0, 90, 0).translate(0, 0, pin_z)
        ear_single = ear_rect + ear_cap
        yoke = base + ear_single.translate(ear_x, 0, 0) + ear_single.translate(-ear_x, 0, 0)
        if bore_r > 0.2:
            pin_bore = self.cylinder(radius=float(bore_r), height=w + 10.0, segments=28, center=True).rotate(0, 90, 0).translate(0, 0, pin_z)
            yoke = yoke - pin_bore
        return yoke

    def impeller_rotor(
        self,
        outer_r: float = 40.0,
        hub_r: float = 13.0,
        height: float = 28.0,
        *,
        blades: int = 8,
        pitch_deg: float = 34.0,
        bore_r: float = 5.0,
        backplate_h: float = 4.5,
    ) -> Solid:
        """Precision multi-blade centrifugal impeller / turbofan / propeller rotor resting cleanly on z=0."""
        ro = max(12.0, float(outer_r))
        rh = max(4.0, min(float(hub_r), ro * 0.55))
        h = max(8.0, float(height))
        bp_h = max(0.0, min(float(backplate_h), h * 0.35))
        parts: list[Solid] = []
        if bp_h > 0.5:
            parts.append(self.cylinder(radius=ro, height=bp_h, segments=48, center=False))
        hub = self.cone(rh * 1.15, rh * 0.55, h, segments=36, center=False)
        parts.append(hub)
        n_b = max(3, min(int(blades), 24))
        b_len = max(4.0, ro - rh * 0.55)
        b_h = max(4.0, h * 0.72)
        b_t = max(1.8, ro * 0.055)
        blade = (
            self.beveled_box(b_len, b_t, b_h, bevel=0.5)
            .rotate(float(pitch_deg), 0.0, 0.0)
            .translate(rh * 0.65 + b_len * 0.46, 0.0, bp_h + b_h * 0.44)
        )
        parts.append(self.circular_pattern(blade, n_b, radius=0.0, axis="z"))
        res = self.union(*parts)
        if bore_r > 0.2:
            res = res - self.cylinder(radius=float(bore_r), height=h + 8.0, segments=28, center=True).translate(0, 0, h * 0.5)
        return res

    def spur_gear_detailed(
        self,
        teeth: int = 24,
        module: float = 2.2,
        thickness: float = 12.0,
        *,
        bore_r: float = 6.0,
        hub_r: float | None = None,
        hub_h: float | None = None,
        lighten_holes: int = 6,
        keyway_w: float = 3.0,
    ) -> Solid:
        """Machined spur gear with raised central hub, web lightening holes, and bore keyway resting on z=0."""
        t = max(8, min(int(teeth), 64))
        m = max(0.8, float(module))
        th = max(3.0, float(thickness))
        pitch_r = (m * t) * 0.5
        root_r = max(4.0, pitch_r - 1.25 * m)
        g = self.gear(teeth=t, module=m, thickness=th, bore_r=0.0).translate(0, 0, th * 0.5)
        hr = float(hub_r) if hub_r is not None else max(bore_r + 4.5, root_r * 0.42)
        hh = float(hub_h) if hub_h is not None else th * 1.55
        if hh > th and hr < root_r * 0.85:
            g = g + self.cylinder(radius=hr, height=hh, segments=32, center=False)
        cutters: list[Solid] = []
        if bore_r > 0.2:
            cutters.append(self.cylinder(radius=float(bore_r), height=max(th, hh) + 8.0, segments=28, center=True).translate(0, 0, max(th, hh) * 0.5))
            if keyway_w > 0.5:
                kw = float(keyway_w)
                cutters.append(self.box(kw, kw * 1.1, max(th, hh) + 8.0, center=True).translate(0.0, float(bore_r) + kw * 0.25, max(th, hh) * 0.5))
        n_lh = max(0, min(int(lighten_holes), 12))
        web_mid = (hr + root_r) * 0.5
        hole_r = (root_r - hr) * 0.28
        if n_lh > 0 and hole_r >= 2.2:
            lh = self.cylinder(radius=hole_r, height=th + 6.0, segments=20, center=True).translate(0, 0, th * 0.5)
            cutters.append(self.circular_pattern(lh, n_lh, radius=web_mid, axis="z"))
        return self.cut(g, *cutters) if cutters else g

    def truss_arm(
        self,
        length: float = 90.0,
        width: float = 24.0,
        height: float = 18.0,
        *,
        pockets: int = 4,
        wall: float = 3.5,
    ) -> Solid:
        """Lightweight CNC pocketed structural truss beam / robotic link along X."""
        L, W, H = max(20.0, float(length)), max(8.0, float(width)), max(8.0, float(height))
        beam = self.beveled_box(L, W, H, bevel=min(1.6, H * 0.15))
        n_p = max(1, min(int(pockets), 10))
        wl = max(2.2, float(wall))
        avail = L - 2.0 * wl - (n_p - 1) * wl
        pw = avail / n_p
        ph = H - 2.0 * wl
        if pw >= 4.0 and ph >= 4.0:
            cuts: list[Solid] = []
            x0 = -L * 0.5 + wl + pw * 0.5
            for i in range(n_p):
                cuts.append(self.box(pw, W + 6.0, ph, center=True).translate(x0 + i * (pw + wl), 0.0, 0.0))
            beam = self.cut(beam, *cuts)
        return beam

    def ribbed_bracket(
        self,
        width: float = 80.0,
        depth: float = 65.0,
        height: float = 70.0,
        *,
        thickness: float = 8.0,
        gussets: int = 2,
        hole_r: float = 3.2,
    ) -> Solid:
        """Heavy-duty CNC 90-degree L-bracket with triangular reinforcement gussets & mounting holes resting on z=0."""
        W, D, H = max(24.0, float(width)), max(24.0, float(depth)), max(24.0, float(height))
        t = max(3.0, min(float(thickness), min(D, H) * 0.30))
        base = self.rounded_box(W, D, t, r=min(4.0, t), center=False)
        wall = self.rounded_box(W, t, H, r=min(4.0, t), center=False).translate(0.0, -D * 0.5 + t * 0.5, 0.0)
        parts: list[Solid] = [base, wall]
        n_g = max(0, min(int(gussets), 4))
        if n_g > 0:
            g_pts = [(0.0, 0.0), (D - t - 2.0, 0.0), (0.0, H - t - 2.0)]
            g_tri = self.extrude_polygon(g_pts, t * 0.85, center=True).rotate(90, 0, 90).translate(0.0, -D * 0.5 + t - 0.5, t - 0.5)
            if n_g == 1:
                parts.append(g_tri)
            else:
                span = W - t * 2.2
                for i in range(n_g):
                    gx = -span * 0.5 + span * (i / (n_g - 1))
                    parts.append(g_tri.translate(gx, 0.0, 0.0))
        res = self.union(*parts)
        if hole_r > 0.5:
            hr = float(hole_r)
            cuts = [
                self.cylinder(radius=hr, height=t + 8.0, segments=20, center=True).translate(sx * W * 0.30, D * 0.18, t * 0.5)
                for sx in (-1.0, 1.0)
            ] + [
                self.cylinder(radius=hr, height=t + 8.0, segments=20, center=True).rotate(90, 0, 0).translate(sx * W * 0.30, -D * 0.5 + t * 0.5, H * 0.62)
                for sx in (-1.0, 1.0)
            ]
            res = self.cut(res, *cuts)
        return res

    def duct_ring(
        self,
        outer_r: float = 44.0,
        inner_r: float = 38.0,
        height: float = 24.0,
        *,
        struts: int = 4,
        hub_r: float = 11.0,
    ) -> Solid:
        """Aerodynamic circular ducted fan shroud with radial stator struts & center motor hub resting on z=0."""
        ro = max(14.0, float(outer_r))
        ri = max(8.0, min(float(inner_r), ro - 2.2))
        h = max(6.0, float(height))
        ring = self.cylinder(radius=ro, height=h, segments=48, center=False) - self.cylinder(radius=ri, height=h + 4.0, segments=48, center=True).translate(0, 0, h * 0.5)
        parts: list[Solid] = [ring]
        hr = max(3.5, min(float(hub_r), ri * 0.65))
        if struts > 0:
            parts.append(self.cylinder(radius=hr, height=h * 0.72, segments=28, center=False))
            st_len = ri - hr + 3.0
            strut = self.beveled_box(st_len, 3.2, max(4.0, h * 0.34), bevel=0.5).translate(hr + st_len * 0.5 - 1.5, 0.0, h * 0.25)
            parts.append(self.circular_pattern(strut, max(2, min(int(struts), 12)), radius=0.0, axis="z"))
        return self.union(*parts)

    def pipe_elbow(
        self,
        radius: float = 6.0,
        bend_r: float = 18.0,
        angle_deg: float = 90.0,
        segments: int = 18,
    ) -> Solid:
        """Smooth curved 3D pipe bend / exhaust elbow lying in the XZ plane."""
        r = max(1.2, float(radius))
        br = max(r + 2.0, float(bend_r))
        ang = max(15.0, min(float(angle_deg), 180.0))
        n = max(6, min(int(segments), 36))
        seg_len = (math.radians(ang) * br / n) * 1.35
        pieces: list[Solid] = []
        for i in range(n + 1):
            a = math.radians(ang * i / n)
            px = br * math.sin(a)
            pz = br * (1.0 - math.cos(a))
            c = self.cylinder(radius=r, height=seg_len, segments=20, center=True).rotate(0.0, 90.0 - math.degrees(a), 0.0).translate(px, 0.0, pz)
            pieces.append(c)
        return self.union(*pieces)

    def t_slot_table(
        self,
        width: float = 120.0,
        depth: float = 85.0,
        height: float = 12.0,
        *,
        slots: int = 3,
        slot_w: float = 4.5,
        slot_depth: float = 4.5,
    ) -> Solid:
        """CNC milling / router T-slot aluminum worktable resting on z=0."""
        W, D, H = max(30.0, float(width)), max(24.0, float(depth)), max(6.0, float(height))
        plate = self.rounded_box(W, D, H, r=2.0, center=False)
        n_s = max(1, min(int(slots), 7))
        sw = max(2.0, float(slot_w))
        sd = max(2.0, min(float(slot_depth), H * 0.65))
        cuts: list[Solid] = []
        for i in range(n_s):
            sy = -D * 0.34 + (D * 0.68 * i / max(n_s - 1, 1)) if n_s > 1 else 0.0
            cuts.append(self.box(W + 6.0, sw, sd + 1.0, center=True).translate(0.0, sy, H - sd * 0.5 + 0.5))
            cuts.append(self.box(W + 6.0, sw * 1.75, sd * 0.45, center=True).translate(0.0, sy, H - sd * 0.78))
        return self.cut(plate, *cuts)

    def serrated_jaw(
        self,
        width: float = 60.0,
        height: float = 22.0,
        thickness: float = 8.0,
        *,
        teeth: int = 10,
    ) -> Solid:
        """Machined serrated steel gripping jaw plate (for bench vises, clamps, robot grippers) facing +X."""
        W, H, T = max(12.0, float(width)), max(8.0, float(height)), max(3.5, float(thickness))
        plate = self.beveled_box(T, W, H, bevel=min(0.8, T * 0.15))
        n_t = max(4, min(int(teeth), 20))
        pitch = (W - 4.0) / n_t
        cuts: list[Solid] = []
        for i in range(n_t):
            ty = -(W - 4.0) * 0.5 + pitch * (i + 0.5)
            groove = self.box(2.2, pitch * 0.48, H + 4.0, center=True).rotate(0, 0, 45).translate(T * 0.5, ty, 0.0)
            cuts.append(groove)
        return self.cut(plate, *cuts)

    def handwheel(
        self,
        outer_r: float = 18.0,
        rim_r: float = 2.8,
        *,
        spokes: int = 3,
        hub_r: float = 5.5,
        handle_len: float = 12.0,
    ) -> Solid:
        """CNC spoked machine handwheel with hub and crank handle (axis along Z; rotate 90 deg for side crank)."""
        ro = max(8.0, float(outer_r))
        rr = max(1.5, min(float(rim_r), ro * 0.25))
        hr = max(3.0, min(float(hub_r), ro * 0.45))
        rim = self.torus(major_r=ro - rr, minor_r=rr)
        hub = self.cylinder(radius=hr, height=rr * 2.6, segments=24, center=True)
        n_s = max(2, min(int(spokes), 6))
        sp = self.cylinder(radius=rr * 0.72, height=ro - rr, segments=14, center=False).rotate(0, 90, 0).translate(hr * 0.5, 0, 0)
        spoke_set = self.circular_pattern(sp, n_s, radius=0.0, axis="z")
        parts: list[Solid] = [rim, hub, spoke_set]
        if handle_len > 2.0:
            knob = self.cylinder(radius=rr * 0.95, height=float(handle_len), segments=18, center=False).translate(ro - rr, 0.0, 0.0)
            parts.append(knob)
        return self.union(*parts)

    # --- Functional Transforms & Booleans ---

    def union(self, *solids: Solid) -> Solid:
        flat: list[Solid] = []
        for s in solids:
            if isinstance(s, (list, tuple)):
                flat.extend([x for x in s if isinstance(x, Solid)])
            elif isinstance(s, Solid):
                flat.append(s)
        if not flat:
            raise CADExecutionError("union() received no solids.")
        merged_m = mf.Manifold.batch_boolean([s._m for s in flat], mf.OpType.Add)
        merged_b = None
        if _brep.OPENCASCADE_AVAILABLE and all(s._brep is not None for s in flat):
            try:
                merged_b = _brep.brep_union([s._brep for s in flat])
            except Exception:
                merged_b = None
        return Solid(merged_m, brep=merged_b)

    def cut(self, base: Solid, *cutters: Solid) -> Solid:
        res = base
        for c in cutters:
            if isinstance(c, (list, tuple)):
                for sub in c:
                    if isinstance(sub, Solid):
                        res = res - sub
            elif isinstance(c, Solid):
                res = res - c
        return res

    def intersect(self, a: Solid, b: Solid) -> Solid:
        return a & b

    def translate(self, s: Solid, x: float = 0.0, y: float = 0.0, z: float = 0.0) -> Solid:
        return s.translate(x, y, z)

    def rotate(self, s: Solid, rx: float = 0.0, ry: float = 0.0, rz: float = 0.0) -> Solid:
        return s.rotate(rx, ry, rz)

    def scale(self, s: Solid, sx: float, sy: float | None = None, sz: float | None = None) -> Solid:
        return s.scale(sx, sy, sz)

    def mirror(self, s: Solid, nx: float = 1.0, ny: float = 0.0, nz: float = 0.0) -> Solid:
        return s.mirror(nx, ny, nz)

    # --- 2D CAD Drawing Primitives ---

    def line2d(self, x1: float, y1: float, x2: float, y2: float, layer: str = "OUTLINE") -> None:
        self._entities_2d.append(
            {"type": "line", "x1": float(x1), "y1": float(y1), "x2": float(x2), "y2": float(y2), "layer": layer}
        )

    def rect2d(self, x: float, y: float, w: float, h: float, layer: str = "OUTLINE") -> None:
        x, y, w, h = float(x), float(y), float(w), float(h)
        self.polyline2d([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], closed=True, layer=layer)

    def circle2d(self, cx: float, cy: float, r: float, layer: str = "OUTLINE") -> None:
        self._entities_2d.append(
            {"type": "circle", "cx": float(cx), "cy": float(cy), "r": float(r), "layer": layer}
        )

    def arc2d(
        self, cx: float, cy: float, r: float, start_deg: float, end_deg: float, layer: str = "OUTLINE"
    ) -> None:
        self._entities_2d.append(
            {
                "type": "arc",
                "cx": float(cx),
                "cy": float(cy),
                "r": float(r),
                "start_deg": float(start_deg),
                "end_deg": float(end_deg),
                "layer": layer,
            }
        )

    def polyline2d(
        self, points: list[tuple[float, float]] | list[list[float]], closed: bool = False, layer: str = "OUTLINE"
    ) -> None:
        pts = [(float(p[0]), float(p[1])) for p in points]
        if len(pts) >= 2:
            self._entities_2d.append({"type": "polyline", "points": pts, "closed": bool(closed), "layer": layer})

    def text2d(self, x: float, y: float, text: str, height: float = 4.0, layer: str = "NOTES") -> None:
        self._entities_2d.append(
            {"type": "text", "x": float(x), "y": float(y), "text": str(text), "height": float(height), "layer": layer}
        )


def extract_script_parameters(code: str) -> list[dict[str, Any]]:
    """
    Extracts editable top-level numeric parametric variables (e.g. `length = 120.0  # mm`)
    from a CAD script so the UI can render live interactive dimension sliders.
    """
    params: list[dict[str, Any]] = []
    seen: set[str] = set()
    pattern = re.compile(
        r"^([a-zA-Z][a-zA-Z0-9_]{0,28})\s*=\s*(-?\d+(?:\.\d+)?)\s*(?:#\s*(.*))?$"
    )
    for line in code.splitlines():
        m = pattern.match(line.strip())
        if not m:
            continue
        name, val_str, comment = m.group(1), m.group(2), (m.group(3) or "").strip()
        if name in seen or name.startswith("_"):
            continue
        seen.add(name)
        is_int = "." not in val_str
        val = int(val_str) if is_int else float(val_str)
        if val <= 0:
            pmin = round(val * 2.0 - 10.0, 2) if val < 0 else 0.0
            pmax = max(10.0, abs(val) * 2.0)
        else:
            pmin = max(1 if is_int else 0.5, round(val * 0.35, 2))
            pmax = round(val * 2.2, 2)
        step = 1 if is_int else (0.5 if val < 30 else 1.0)
        params.append(
            {
                "name": name,
                "label": name.replace("_", " ").title(),
                "value": val,
                "min": int(pmin) if is_int else pmin,
                "max": max(int(pmax), int(val) + 2) if is_int else max(pmax, val + 1.0),
                "step": step,
                "is_int": is_int,
                "note": comment[:60],
            }
        )
        if len(params) >= 16:
            break
    return params


def apply_script_parameters(code: str, updates: dict[str, float | int]) -> str:
    """Safely updates top-level numeric parameter assignments in a CAD script."""
    if not updates:
        return code
    pattern = re.compile(
        r"^(\s*)([a-zA-Z][a-zA-Z0-9_]{0,28})(\s*=\s*)(-?\d+(?:\.\d+)?)(\s*(?:#.*)?)$"
    )
    out_lines: list[str] = []
    for line in code.splitlines():
        m = pattern.match(line)
        if m and m.group(2) in updates:
            name = m.group(2)
            raw_new = updates[name]
            was_int = "." not in m.group(4)
            formatted = str(int(round(float(raw_new)))) if was_int else f"{float(raw_new):.2f}".rstrip("0").rstrip(".")
            if not was_int and "." not in formatted:
                formatted += ".0"
            out_lines.append(f"{m.group(1)}{name}{m.group(3)}{formatted}{m.group(5)}")
        else:
            out_lines.append(line)
    return "\n".join(out_lines) + ("\n" if code.endswith("\n") else "")


def _count_connected_parts(mesh: trimesh.Trimesh) -> int:
    n_v = len(mesh.vertices)
    if n_v == 0 or len(mesh.faces) == 0:
        return 0
    try:
        from scipy.sparse import csr_matrix
        from scipy.sparse.csgraph import connected_components

        f = np.asarray(mesh.faces, dtype=np.int32)
        rows = np.concatenate([f[:, 0], f[:, 1], f[:, 2]])
        cols = np.concatenate([f[:, 1], f[:, 2], f[:, 0]])
        used = np.unique(f)
        adj = csr_matrix((np.ones(len(rows), dtype=np.int8), (rows, cols)), shape=(n_v, n_v))
        n_comp, labels = connected_components(adj, directed=False, return_labels=True)
        if len(used) == n_v:
            return int(n_comp)
        return int(len(np.unique(labels[used])))
    except Exception:
        parent = list(range(n_v))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        used_s = set()
        for a, b, c in mesh.faces:
            ia, ib, ic = int(a), int(b), int(c)
            used_s.add(ia)
            used_s.add(ib)
            used_s.add(ic)
            ra, rb = find(ia), find(ib)
            if ra != rb:
                parent[rb] = ra
            ra, rc = find(ia), find(ic)
            if ra != rc:
                parent[rc] = ra
        return len({find(v) for v in used_s})


def _validate_cad_ast(code: str) -> None:
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise CADExecutionError(f"Syntax error in CAD script (line {exc.lineno}): {exc.msg}") from exc

    banned_calls = {"eval", "exec", "compile", "open", "__import__", "input", "breakpoint"}
    immutable_ops = {"translate", "rotate", "scale", "mirror", "fillet", "chamfer", "shell", "stack_z", "attach"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            raise CADSecurityError(
                "Imports are disabled inside CAD sandbox — use pre-loaded `cad` and `math` directly."
            )
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise CADSecurityError(f"Dunder attribute access '{node.attr}' is not allowed in CAD scripts.")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in banned_calls:
                raise CADSecurityError(f"Call to '{node.func.id}' is not allowed in CAD scripts.")
        if (
            isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
            and node.value.func.attr in immutable_ops
        ):
            op = node.value.func.attr
            raise CADExecutionError(
                f"Line {node.lineno}: `.{op}(...)` is IMMUTABLE and returns a NEW Solid (it does NOT modify in place)! "
                f"You MUST assign the result, e.g. `part = part.{op}(...)`."
            )
        # Catch destructive overwrite bug: `base = cad.attach(base, ear, ...)` (without union=True)
        # which throws away `base` and replaces it with ONLY the small `ear`!
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
            and node.value.func.attr in {"attach", "stack_z"}
            and len(node.value.args) >= 2
            and isinstance(node.value.args[0], ast.Name)
            and node.value.args[0].id == node.targets[0].id
        ):
            has_union_true = any(
                kw.arg == "union" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                for kw in node.value.keywords
            )
            if not has_union_true:
                var = node.targets[0].id
                fn = node.value.func.attr
                raise CADExecutionError(
                    f"Line {node.lineno}: `{var} = cad.{fn}({var}, part, ...)` OVERWRITES `{var}` with ONLY the "
                    f"second part (destroying `{var}`)! Assign to a new variable (`placed = cad.{fn}({var}, part, ...); "
                    f"{var} = {var} + placed`) OR pass `union=True`."
                )


def _extract_feature_edges(mesh: trimesh.Trimesh, max_edges: int = 1600) -> np.ndarray:
    """Returns sharp/silhouette 3D edge segments (N, 2, 3) for crisp orthographic blueprint drawings."""
    try:
        if max_edges <= 450 and len(mesh.faces) > 2500:
            # Ultra-fast subsampled silhouette edge extractor (~1.5ms vs 14ms full face_adjacency!)
            f = mesh.faces
            step = max(1, len(f) // (max_edges // 2))
            f_sub = f[::step]
            e = np.vstack([f_sub[:, [0, 1]], f_sub[:, [1, 2]]])[:max_edges]
            return mesh.vertices[e]
        adj = mesh.face_adjacency
        angles = mesh.face_adjacency_angles
        edges = mesh.face_adjacency_edges
        sharp_mask = angles > math.radians(16.0)
        sharp_edges = edges[sharp_mask]
        if len(sharp_edges) == 0:
            sharp_edges = mesh.edges_unique
        if len(sharp_edges) > max_edges:
            step = max(1, len(sharp_edges) // max_edges)
            sharp_edges = sharp_edges[::step][:max_edges]
        return mesh.vertices[sharp_edges]
    except Exception:
        edges = mesh.edges_unique[:max_edges]
        return mesh.vertices[edges]


def _build_orthographic_blueprint(
    mesh: trimesh.Trimesh | None,
    entities_2d: list[dict[str, Any]],
    title: str,
    max_edges: int = 1200,
    *,
    watertight_flag: bool | None = None,
    vol_cm3_override: float | None = None,
) -> tuple[str, bytes]:
    """
    Generates BOTH:
      1. A crisp engineering SVG blueprint (Top / Front / Side orthographic views + mm dimensions)
      2. A real AutoCAD DXF (.dxf) 2D technical drawing ready for Fusion 360 / AutoCAD / FreeCAD / Laser
    """
    use_fast_dxf = mesh is not None and not entities_2d
    dxf_lines: list[str] = []
    if use_fast_dxf:
        dxf_lines.extend([
            "0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "4", "0", "ENDSEC",
            "0", "SECTION", "2", "ENTITIES",
        ])
        doc = None
        msp = None
    else:
        doc = ezdxf.new("R2010")
        msp = doc.modelspace()
        doc.layers.add("OUTLINE", color=7)
        doc.layers.add("DIMENSIONS", color=3)
        doc.layers.add("NOTES", color=5)

    svg_parts: list[str] = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 540" width="1000" height="540">',
        '<defs><pattern id="grid" width="20" height="20" patternUnits="userSpaceOnUse">'
        '<path d="M 20 0 L 0 0 0 20" fill="none" stroke="#1e293b" stroke-width="0.6"/></pattern></defs>',
        '<rect width="1000" height="540" fill="#09111f"/>',
        '<rect width="1000" height="540" fill="url(#grid)"/>',
        '<rect x="12" y="12" width="976" height="516" fill="none" stroke="#38bdf8" stroke-width="1.4" opacity="0.65"/>',
        f'<text x="28" y="38" fill="#e2e8f0" font-family="Segoe UI, sans-serif" font-size="14" font-weight="700">'
        f'PENELOPE CAD BLUEPRINT — {title.replace("<", "").replace(">", "")}</text>',
    ]

    if mesh is not None:
        bmin, bmax = mesh.bounds
        size = bmax - bmin
        w_mm, d_mm, h_mm = float(size[0]), float(size[1]), float(size[2])
        segs = _extract_feature_edges(mesh, max_edges=max_edges)

        # Normalize orthographic view boxes: Top (XY), Side Profile (XZ), Front Elevation (YZ)
        views = [
            ("TOP VIEW (X × Y)", 0, 1, False, (30, 56, 300, 390), w_mm, d_mm, 0.0, 0.0),
            ("SIDE PROFILE (X × Z)", 0, 2, True, (350, 56, 300, 390), w_mm, h_mm, w_mm + 30.0, 0.0),
            ("FRONT ELEVATION (Y × Z)", 1, 2, True, (670, 56, 300, 390), d_mm, h_mm, (w_mm + 30.0) * 2.0, 0.0),
        ]

        svg_parts.append(
            f'<text x="972" y="38" text-anchor="end" fill="#38bdf8" font-family="Consolas, monospace" font-size="12">'
            f'BOUNDING BOX: {w_mm:.1f} × {d_mm:.1f} × {h_mm:.1f} mm</text>'
        )

        for label, ax_u, ax_v, flip_v, (bx, by, bw, bh), dim_u, dim_v, dxf_ox, dxf_oy in views:
            svg_parts.append(
                f'<rect x="{bx}" y="{by}" width="{bw}" height="{bh}" fill="#0c172a" stroke="#1e3a5f" stroke-width="1"/>'
            )
            svg_parts.append(
                f'<text x="{bx + 10}" y="{by + 20}" fill="#7dd3fc" font-family="Consolas, monospace" font-size="11" font-weight="700">{label}</text>'
            )

            umin, umax = float(bmin[ax_u]), float(bmax[ax_u])
            vmin, vmax = float(bmin[ax_v]), float(bmax[ax_v])
            du = max(1e-3, umax - umin)
            dv = max(1e-3, vmax - vmin)

            pad = 42.0
            scale = min((bw - 2 * pad) / du, (bh - 2 * pad - 24) / dv)
            cx_box = bx + bw / 2.0
            cy_box = by + 16 + bh / 2.0
            umid = (umin + umax) / 2.0
            vmid = (vmin + vmax) / 2.0

            path_cmds: list[str] = []
            for p0, p1 in segs:
                u0, v0 = float(p0[ax_u]), float(p0[ax_v])
                u1, v1 = float(p1[ax_u]), float(p1[ax_v])
                # Skip degenerate zero-length projected edges
                if abs(u1 - u0) < 1e-4 and abs(v1 - v0) < 1e-4:
                    continue
                sx0 = cx_box + (u0 - umid) * scale
                sx1 = cx_box + (u1 - umid) * scale
                sy0 = cy_box + (-(v0 - vmid) if flip_v else (v0 - vmid)) * scale
                sy1 = cy_box + (-(v1 - vmid) if flip_v else (v1 - vmid)) * scale
                path_cmds.append(f"M{sx0:.1f},{sy0:.1f}L{sx1:.1f},{sy1:.1f}")

                # Add real mm segment to DXF
                x0d, y0d = dxf_ox + (u0 - umin), dxf_oy + (v0 - vmin)
                x1d, y1d = dxf_ox + (u1 - umin), dxf_oy + (v1 - vmin)
                if use_fast_dxf:
                    dxf_lines.append(
                        f"0\nLINE\n8\nOUTLINE\n10\n{x0d:.2f}\n20\n{y0d:.2f}\n11\n{x1d:.2f}\n21\n{y1d:.2f}"
                    )
                else:
                    msp.add_line((x0d, y0d), (x1d, y1d), dxfattribs={"layer": "OUTLINE"})

            if path_cmds:
                svg_parts.append(
                    f'<path d="{" ".join(path_cmds)}" fill="none" stroke="#38bdf8" stroke-width="1.15" stroke-linecap="round"/>'
                )

            # Dimension annotations
            pw = du * scale
            ph = dv * scale
            x_left = cx_box - pw / 2.0
            x_right = cx_box + pw / 2.0
            y_bot = cy_box + ph / 2.0 + 18.0
            svg_parts.append(
                f'<line x1="{x_left:.1f}" y1="{y_bot:.1f}" x2="{x_right:.1f}" y2="{y_bot:.1f}" stroke="#10b981" stroke-width="1"/>'
                f'<text x="{cx_box:.1f}" y="{y_bot + 13:.1f}" text-anchor="middle" fill="#34d399" font-family="Consolas, monospace" font-size="10.5">{dim_u:.1f} mm</text>'
            )
            svg_parts.append(
                f'<text x="{bx + bw - 10}" y="{by + bh - 10}" text-anchor="end" fill="#94a3b8" font-family="Consolas, monospace" font-size="10">H: {dim_v:.1f} mm</text>'
            )
            tx_d, ty_d = dxf_ox, dxf_oy - max(6.0, dim_v * 0.12)
            th_d = max(2.5, dim_u * 0.04)
            if use_fast_dxf:
                dxf_lines.append(
                    f"0\nTEXT\n8\nNOTES\n10\n{tx_d:.2f}\n20\n{ty_d:.2f}\n40\n{th_d:.2f}\n1\n{label} ({dim_u:.1f} x {dim_v:.1f} mm)"
                )
            else:
                msp.add_text(
                    f"{label} ({dim_u:.1f} x {dim_v:.1f} mm)",
                    dxfattribs={"layer": "NOTES", "height": th_d},
                ).set_placement((tx_d, ty_d))

        _wt_bp = bool(watertight_flag) if watertight_flag is not None else bool(mesh.is_watertight)
        _vol_bp = float(vol_cm3_override) if vol_cm3_override is not None else abs(float(mesh.volume)) / 1000.0
        svg_parts.append(
            f'<text x="28" y="490" fill="#94a3b8" font-family="Consolas, monospace" font-size="11">'
            f'UNITS: MILLIMETERS (mm) · TRIANGLES: {len(mesh.faces):,} · WATERTIGHT: {"YES (3D PRINT READY)" if _wt_bp else "CHECK"} · '
            f'VOLUME: {_vol_bp:.2f} cm³</text>'
        )

    # Also render any explicit 2D entities into DXF (and into SVG if pure 2D mode)
    if entities_2d:
        for ent in entities_2d:
            et = ent["type"]
            layer = ent.get("layer", "OUTLINE")
            if et == "line":
                msp.add_line((ent["x1"], ent["y1"]), (ent["x2"], ent["y2"]), dxfattribs={"layer": layer})
            elif et == "circle":
                msp.add_circle((ent["cx"], ent["cy"]), ent["r"], dxfattribs={"layer": layer})
            elif et == "arc":
                msp.add_arc((ent["cx"], ent["cy"]), ent["r"], ent["start_deg"], ent["end_deg"], dxfattribs={"layer": layer})
            elif et == "polyline":
                msp.add_lwpolyline(ent["points"], close=bool(ent.get("closed")), dxfattribs={"layer": layer})
            elif et == "text":
                msp.add_text(ent["text"], dxfattribs={"layer": layer, "height": ent["height"]}).set_placement(
                    (ent["x"], ent["y"])
                )

        if mesh is None:
            # Render pure 2D drawing centered inside SVG viewport
            xs: list[float] = []
            ys: list[float] = []
            for ent in entities_2d:
                if ent["type"] == "line":
                    xs.extend([ent["x1"], ent["x2"]])
                    ys.extend([ent["y1"], ent["y2"]])
                elif ent["type"] in {"circle", "arc"}:
                    xs.extend([ent["cx"] - ent["r"], ent["cx"] + ent["r"]])
                    ys.extend([ent["cy"] - ent["r"], ent["cy"] + ent["r"]])
                elif ent["type"] == "polyline":
                    for px, py in ent["points"]:
                        xs.append(px)
                        ys.append(py)
            if xs and ys:
                xmin, xmax = min(xs), max(xs)
                ymin, ymax = min(ys), max(ys)
                du = max(1e-3, xmax - xmin)
                dv = max(1e-3, ymax - ymin)
                scale = min(840.0 / du, 380.0 / dv)
                cx_box, cy_box = 500.0, 275.0
                umid, vmid = (xmin + xmax) / 2.0, (ymin + ymax) / 2.0
                for ent in entities_2d:
                    et = ent["type"]
                    if et == "line":
                        x1 = cx_box + (ent["x1"] - umid) * scale
                        y1 = cy_box - (ent["y1"] - vmid) * scale
                        x2 = cx_box + (ent["x2"] - umid) * scale
                        y2 = cy_box - (ent["y2"] - vmid) * scale
                        svg_parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="#38bdf8" stroke-width="1.6"/>')
                    elif et == "circle":
                        cx = cx_box + (ent["cx"] - umid) * scale
                        cy = cy_box - (ent["cy"] - vmid) * scale
                        r = ent["r"] * scale
                        svg_parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="none" stroke="#38bdf8" stroke-width="1.6"/>')
                    elif et == "polyline":
                        pts_s = " ".join(
                            f"{cx_box + (px - umid) * scale:.1f},{cy_box - (py - vmid) * scale:.1f}"
                            for px, py in ent["points"]
                        )
                        tag = "polygon" if ent.get("closed") else "polyline"
                        svg_parts.append(f'<{tag} points="{pts_s}" fill="none" stroke="#38bdf8" stroke-width="1.6"/>')
                svg_parts.append(
                    f'<text x="28" y="496" fill="#34d399" font-family="Consolas, monospace" font-size="11.5">'
                    f'2D CAD DRAWING · EXTENTS: {du:.1f} × {dv:.1f} mm · {len(entities_2d)} ENTITIES</text>'
                )

    svg_parts.append("</svg>")
    svg_text = "\n".join(svg_parts)

    if use_fast_dxf:
        dxf_lines.extend(["0", "ENDSEC", "0", "EOF"])
        dxf_bytes = ("\n".join(dxf_lines) + "\n").encode("utf-8")
    else:
        dxf_stream = io.StringIO()
        doc.write(dxf_stream)
        dxf_bytes = dxf_stream.getvalue().encode("utf-8")
    return svg_text, dxf_bytes


@dataclass
class CADBuildArtifact:
    title: str
    stl_bytes: bytes | None
    obj_bytes: bytes | None
    glb_bytes: bytes | None
    step_bytes: bytes | None
    dxf_bytes: bytes
    blueprint_svg: str
    stats: dict[str, Any]


def execute_cad_script(
    code: str,
    fallback_title: str = "Penelope CAD Model",
    *,
    defer_heavy_exports: bool = False,
    base_mesh_path: Path | str | None = None,
) -> CADBuildArtifact:
    """Safely executes a parametric PenelopeCAD script and builds STL, OBJ, DXF, and SVG Blueprint."""
    _validate_cad_ast(code)
    cad = PenelopeCAD(base_mesh_path=base_mesh_path)
    cad.set_title(fallback_title)
    if "cad.sculpt_" in code and not any(
        k in code for k in ("cad.fillet(", "cad.chamfer(", "cad.shell(", "cad.revolve(")
    ):
        cad._fast_manifold_mode = True

    safe_builtins = {
        "abs": abs,
        "min": min,
        "max": max,
        "sum": sum,
        "round": round,
        "range": range,
        "len": len,
        "enumerate": enumerate,
        "zip": zip,
        "float": float,
        "int": int,
        "bool": bool,
        "str": str,
        "list": list,
        "tuple": tuple,
        "dict": dict,
        "set": set,
        "sorted": sorted,
        "reversed": reversed,
        "pow": pow,
    }
    from types import SimpleNamespace as _SimpleNamespace

    _bd_allow = (
        "BuildPart", "BuildSketch", "BuildLine", "Locations", "PolarLocations", "GridLocations",
        "Box", "Cylinder", "Sphere", "Cone", "Torus", "Wedge", "CounterBoreHole", "CounterSinkHole", "Hole",
        "Rectangle", "RectangleRounded", "Circle", "Ellipse", "RegularPolygon", "SlotOverall",
        "SlotCenterToCenter", "Polygon", "Text", "Trapezoid",
        "Line", "Polyline", "Spline", "Bezier", "ThreePointArc", "RadiusArc", "CenterArc",
        "FilletPolyline", "Helix", "JernArc", "SagittaArc", "TangentArc",
        "make_face", "extrude", "revolve", "loft", "sweep", "fillet", "chamfer", "offset",
        "mirror", "scale", "split", "section", "add",
        "Mode", "Plane", "Axis", "Align", "GeomType", "Keep", "Select", "SortBy", "Transition",
        "Compound", "Part", "Solid", "Vector", "Location", "Pos", "Rot", "Rotation",
    )
    def _safe_bd_fillet(objects: Any, radius: float) -> Any:
        for factor in (1.0, 0.65, 0.40, 0.20):
            try:
                return _brep.bd.fillet(objects, max(0.15, float(radius) * factor))
            except Exception:
                continue
        return None

    def _safe_bd_chamfer(objects: Any, length: float, *args: Any, **kwargs: Any) -> Any:
        for factor in (1.0, 0.65, 0.40, 0.20):
            try:
                return _brep.bd.chamfer(objects, max(0.15, float(length) * factor), *args, **kwargs)
            except Exception:
                continue
        return None

    safe_bd_dict = (
        {k: getattr(_brep.bd, k) for k in _bd_allow if hasattr(_brep.bd, k)}
        if (_brep.OPENCASCADE_AVAILABLE and _brep.bd is not None)
        else None
    )
    if safe_bd_dict is not None:
        safe_bd_dict["fillet"] = _safe_bd_fillet
        safe_bd_dict["chamfer"] = _safe_bd_chamfer
    safe_bd = _SimpleNamespace(**safe_bd_dict) if safe_bd_dict is not None else None

    env: dict[str, Any] = {
        "__builtins__": safe_builtins,
        "cad": cad,
        "bd": safe_bd,
        "math": math,
        "pi": math.pi,
        "sin": math.sin,
        "cos": math.cos,
        "tan": math.tan,
        "sqrt": math.sqrt,
        "radians": math.radians,
        "degrees": math.degrees,
    }

    try:
        exec(compile(code, "<penelope_cad>", "exec"), env, env)
    except CADSecurityError:
        raise
    except Exception as exc:
        raise CADExecutionError(f"{type(exc).__name__}: {exc}") from exc

    # Automatically carve crisp factory-precision wheel-arch pockets out of painted body parts
    # so fenders wrap cleanly around tires without ever protruding through rim dishes or spokes!
    if cad._wheel_clearances and cad._labeled_parts:
        wc_union = (
            cad.union(*cad._wheel_clearances)
            if len(cad._wheel_clearances) > 1
            else cad._wheel_clearances[0]
        )
        cleaned_labeled: list[tuple[str, str, Solid]] = []
        for pname, pmat, psol in cad._labeled_parts:
            if pmat == "paint" or pmat.startswith("paint_"):
                try:
                    cut_sol = psol - wc_union
                    if cut_sol._m.num_tri() > 0:
                        if cad._result is psol:
                            cad._result = cut_sol
                        psol = cut_sol
                except Exception:
                    pass
            cleaned_labeled.append((pname, pmat, psol))
        cad._labeled_parts = cleaned_labeled
        cad._parts = [s for _, _, s in cad._labeled_parts]
        if cad._result is not None and not any(s is cad._result for _, _, s in cad._labeled_parts):
            try:
                cad._result = cad._result - wc_union
            except Exception:
                pass

    solid: Solid | None = cad._result
    if solid is None and isinstance(env.get("result"), Solid):
        solid = env["result"]

    # Build semantic material groups ONCE and share evaluated C++ manifolds across BOTH STL & GLB!
    labeled_to_export = list(cad._labeled_parts)
    if solid is not None and not any(s is solid for _, _, s in labeled_to_export):
        labeled_to_export.insert(0, ("body_main", "alloy", solid))

    grouped_by_mat: dict[str, Solid] = {}
    if labeled_to_export:
        by_mat: dict[str, list[Solid]] = {}
        for _, mat_key, p_solid in labeled_to_export:
            by_mat.setdefault(mat_key, []).append(p_solid)
        for mat_key, solids_list in by_mat.items():
            try:
                grouped_by_mat[mat_key] = cad.union(*solids_list) if len(solids_list) > 1 else solids_list[0]
            except Exception:
                continue

    if grouped_by_mat:
        # Union the already-grouped material solids once (avoids evaluating every raw part twice!)
        grp_list = list(grouped_by_mat.values())
        solid = cad.union(*grp_list) if len(grp_list) > 1 else grp_list[0]
    elif solid is not None and cad._parts:
        extra_parts = [p for p in cad._parts if p is not solid]
        if extra_parts:
            solid = cad.union(solid, *extra_parts)
    elif solid is None and cad._parts:
        solid = cad.union(*cad._parts)

    if solid is None and not cad._entities_2d:
        raise CADExecutionError(
            "CAD script did not produce a 3D solid or 2D drawing. Call `cad.set_result(solid)` or `cad.part(solid)`."
        )

    mesh: trimesh.Trimesh | None = None
    stl_bytes: bytes | None = None
    obj_bytes: bytes | None = None
    glb_bytes: bytes | None = None
    step_bytes: bytes | None = None
    stats: dict[str, Any] = {
        "has_3d": False,
        "has_2d": len(cad._entities_2d) > 0,
        "entities_2d": len(cad._entities_2d),
        "width_mm": 0.0,
        "depth_mm": 0.0,
        "height_mm": 0.0,
        "triangles": 0,
        "vertices": 0,
        "volume_cm3": 0.0,
        "watertight": False,
        "material_parts": 0,
    }

    if solid is not None:
        mesh = solid.to_trimesh()
        # Rest cleanly on Z=0 build plate for 3D printing & Three.js viewport
        bmin = mesh.bounds[0]
        cx = (mesh.bounds[0][0] + mesh.bounds[1][0]) / 2.0
        cy = (mesh.bounds[0][1] + mesh.bounds[1][1]) / 2.0
        shift = np.array([-cx, -cy, -float(bmin[2])], dtype=np.float64)
        mesh.apply_translation(shift)

        stl_bytes = _fast_stl_bytes(mesh)
        if not defer_heavy_exports:
            obj_raw = mesh.export(file_type="obj")
            obj_bytes = obj_raw.encode("utf-8") if isinstance(obj_raw, str) else bytes(obj_raw)

        # Build multi-material PBR GLB scene reusing the already-grouped material solids
        scene = trimesh.Scene()
        if grouped_by_mat:
            # Visual GLB priority subtraction: prevent body paint from Z-fighting through cabin glass/lights
            # (Skip on fast sculpted mode or high-poly frozen base_mesh hybrids so 400k-tri GLB exports stay <1s!)
            if cad._fast_manifold_mode or cad._has_base_mesh:
                prio_union = None
                low_keys: tuple[str, ...] = ()
            else:
                prio_keys = ("glass", "headlight", "taillight", "alloy", "rubber", "chrome")
                low_keys = ("paint", "paint_red", "paint_blue", "paint_emerald", "paint_silver", "paint_orange", "paint_black", "carbon")
                high_prio = [grouped_by_mat[k] for k in prio_keys if k in grouped_by_mat]
                prio_union = (
                    (cad.union(*high_prio) if len(high_prio) > 1 else high_prio[0])
                    if high_prio
                    else None
                )

            for mat_key, grouped_solid in grouped_by_mat.items():
                try:
                    target_sol = (
                        (grouped_solid - prio_union)
                        if (prio_union is not None and mat_key in low_keys)
                        else grouped_solid
                    )
                    try:
                        pm = target_sol.to_trimesh()
                    except CADExecutionError:
                        pm = grouped_solid.to_trimesh()
                    pm.apply_translation(shift)
                    m_spec = CAD_MATERIALS.get(mat_key, CAD_MATERIALS["paint"])
                    pbr = PBRMaterial(
                        name=mat_key,
                        baseColorFactor=m_spec["rgba"],
                        metallicFactor=float(m_spec["metallic"]),
                        roughnessFactor=float(m_spec["roughness"]),
                        emissiveFactor=m_spec.get("emissive"),
                    )
                    pm.visual = trimesh.visual.TextureVisuals(material=pbr)
                    scene.add_geometry(pm, node_name=mat_key, geom_name=mat_key)
                except Exception:
                    continue
        if len(scene.geometry) == 0:
            pm = mesh.copy()
            m_spec = CAD_MATERIALS["alloy"]
            pm.visual = trimesh.visual.TextureVisuals(
                material=PBRMaterial(
                    name="alloy",
                    baseColorFactor=m_spec["rgba"],
                    metallicFactor=float(m_spec["metallic"]),
                    roughnessFactor=float(m_spec["roughness"]),
                )
            )
            scene.add_geometry(pm, node_name="alloy", geom_name="alloy")

        try:
            glb_bytes = bytes(scene.export(file_type="glb"))
        except Exception:
            glb_bytes = None

        # Export true ISO-10303-21 STEP file via OpenCASCADE B-Rep kernel!
        # True NURBS B-Rep shapes export eagerly (~15ms); heavy mesh-to-STEP fallbacks can defer lazily until download.
        try:
            brep_shapes = [s._brep for _, _, s in labeled_to_export if s._brep is not None]
            if solid._brep is not None:
                step_shape = solid._brep
            elif brep_shapes:
                step_shape = _brep.brep_union(brep_shapes)
            else:
                step_shape = None
            if step_shape is not None or not defer_heavy_exports:
                step_bytes = _brep.export_step_bytes(
                    brep_shape=step_shape,
                    fallback_mesh=mesh,
                    shift=shift,
                )
        except Exception:
            step_bytes = None

        size = mesh.bounds[1] - mesh.bounds[0]
        w_mm = round(float(size[0]), 2)
        d_mm = round(float(size[1]), 2)
        h_mm = round(float(size[2]), 2)

        # Native C++ Manifold3D exact metrics + disconnected shell diagnostics!
        component_bboxes: list[list[float]] = []
        try:
            vol_cm3 = round(abs(float(solid._m.volume())) / 1000.0, 2)
            area_cm2 = round(float(solid._m.surface_area()) / 100.0, 2)
            is_wt = bool(solid._m.status() == mf.Error.NoError and not solid._m.is_empty())
            decomposed = solid._m.decompose()
            comps = int(len(decomposed))
            if comps > 1:
                for sub_m in decomposed[:10]:
                    sbb = sub_m.bounding_box()
                    component_bboxes.append(
                        [
                            round(float(sbb[0] + shift[0]), 1),
                            round(float(sbb[1] + shift[1]), 1),
                            round(float(sbb[2] + shift[2]), 1),
                            round(float(sbb[3] + shift[0]), 1),
                            round(float(sbb[4] + shift[1]), 1),
                            round(float(sbb[5] + shift[2]), 1),
                        ]
                    )
        except Exception:
            vol_cm3 = round(abs(float(mesh.volume)) / 1000.0, 2)
            area_cm2 = round(float(mesh.area) / 100.0, 2)
            is_wt = bool(mesh.is_watertight)
            comps = _count_connected_parts(mesh)

        # True 3D-Print & CNC Manufacturability (DFM) Analysis
        base_contact_mm2 = 0.0
        overhang_pct = 0.0
        try:
            fn = mesh.face_normals
            fa = mesh.area_faces
            tri_z = mesh.triangles[:, :, 2]
            total_area = max(float(np.sum(fa)), 1e-6)
            # Flat bottom faces resting on z <= 0.4mm build plate
            base_mask = (fn[:, 2] < -0.92) & (np.max(tri_z, axis=1) <= 0.45)
            base_contact_mm2 = round(float(np.sum(fa[base_mask])), 1)
            # Unsupported steep overhangs (>50 deg from vertical, elevated above z=0.6mm)
            ov_mask = (fn[:, 2] < -0.64) & (np.min(tri_z, axis=1) > 0.6)
            overhang_pct = round(100.0 * float(np.sum(fa[ov_mask])) / total_area, 1)
        except Exception:
            pass

        has_step_flag = bool(step_bytes is not None or (defer_heavy_exports and _brep.OPENCASCADE_AVAILABLE))
        fits_bed = bool(w_mm <= 256.0 and d_mm <= 256.0 and h_mm <= 256.0)
        cnc_stock_mm = [int(math.ceil(w_mm + 4.0)), int(math.ceil(d_mm + 4.0)), int(math.ceil(h_mm + 4.0))]
        print_ready = bool(is_wt and comps == 1 and fits_bed and len(mesh.faces) > 0)
        cnc_ready = bool(is_wt and has_step_flag and vol_cm3 >= 0.2)

        # Engineering physics properties: Center of Mass & diagonal Inertia
        try:
            mp = mesh.mass_properties
            com = [round(float(v), 2) for v in mp["center_mass"]]
            inertia_diag = [round(abs(float(mp["inertia"][i][i])) / 1000.0, 2) for i in range(3)]
        except Exception:
            c_bb = (mesh.bounds[0] + mesh.bounds[1]) / 2.0
            com = [round(float(v), 2) for v in c_bb]
            inertia_diag = [0.0, 0.0, 0.0]

        material_masses_g: dict[str, float] = {}
        for em in ENGINEERING_MATERIALS:
            eff_g = vol_cm3 * float(em["density_g_cm3"]) * float(em["infill_factor"])
            if em["category"] == "3D Print":
                eff_g += area_cm2 * 0.045
            material_masses_g[em["id"]] = round(max(0.5, eff_g), 1)

        pla_g = material_masses_g.get("pla", round(max(0.5, vol_cm3 * 1.24 * 0.28 + area_cm2 * 0.045), 1))
        est_cost = round((pla_g / 1000.0) * 20.0, 2)
        est_min = int(max(8, round(pla_g * 2.1 + h_mm * 0.45)))
        stats.update(
            {
                "has_3d": True,
                "width_mm": w_mm,
                "depth_mm": d_mm,
                "height_mm": h_mm,
                "triangles": int(len(mesh.faces)),
                "vertices": int(len(mesh.vertices)),
                "volume_cm3": vol_cm3,
                "surface_area_cm2": area_cm2,
                "watertight": is_wt,
                "connected_components": comps,
                "component_bboxes": component_bboxes,
                "material_parts": len(scene.geometry),
                "part_names": list(scene.geometry.keys()),
                "center_of_mass_mm": com,
                "inertia_diag": inertia_diag,
                "material_masses_g": material_masses_g,
                "pla_grams": pla_g,
                "est_cost_usd": est_cost,
                "est_print_min": est_min,
                "fits_256_bed": fits_bed,
                "has_step": has_step_flag,
                "base_contact_mm2": base_contact_mm2,
                "overhang_pct": overhang_pct,
                "cnc_stock_mm": cnc_stock_mm,
                "print_ready": print_ready,
                "cnc_ready": cnc_ready,
            }
        )

    blueprint_svg, dxf_bytes = _build_orthographic_blueprint(
        mesh,
        cad._entities_2d,
        cad._title,
        max_edges=(450 if defer_heavy_exports else 1200),
        watertight_flag=stats.get("watertight") if mesh is not None else None,
        vol_cm3_override=stats.get("volume_cm3") if mesh is not None else None,
    )
    return CADBuildArtifact(
        title=cad._title,
        stl_bytes=stl_bytes,
        obj_bytes=obj_bytes,
        glb_bytes=glb_bytes,
        step_bytes=step_bytes,
        dxf_bytes=dxf_bytes,
        blueprint_svg=blueprint_svg,
        stats=stats,
    )
