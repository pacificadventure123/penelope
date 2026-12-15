from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from backend.config import DATA_DIR, assert_loopback_url, ensure_data_dirs
from backend.cad.dsl import CADExecutionError, CADSecurityError, execute_cad_script
from backend.llm.lmstudio import LMStudioClient

CAD_PROJECTS_DIR = DATA_DIR / "cad_projects"

CAD_TEMPLATES: dict[str, dict[str, str]] = {
    "toy_car": {
        "title": "Parametric Toy Car (120mm)",
        "prompt": "Design a sleek 120mm 3D-printable toy car with sculpted cabin, 4 wheels with hub rims, wheel arches, and headlights.",
        "code": """# Parametric Toy Car — All dimensions in millimeters (mm)
cad.set_title("Parametric Toy Car (120mm)")

length = 120.0
width = 56.0
body_h = 22.0
wheel_r = 14.0
wheel_w = 10.0
axle_r = 3.5

# Sculpted side profile extruded across car width
profile = [
    (-60, 10), (60, 10), (58, 24), (36, 30),
    (18, 46), (-22, 46), (-42, 30), (-58, 27),
]
body = cad.extrude_polygon(profile, width - 10, center=True).rotate(90, 0, 0)

# Wheel arch cutouts
arch = cad.cylinder(radius=wheel_r + 3.0, height=width + 6.0, center=True).rotate(90, 0, 0)
body = body - arch.translate(34, 0, 14) - arch.translate(-34, 0, 14)

# Windshield & side window recesses
windshield = cad.box(16, width - 18, 12, center=True).rotate(0, 38, 0).translate(23, 0, 36)
body = body - windshield

# Rear spoiler
spoiler_wing = cad.rounded_box(12, width - 12, 4, r=1.5).translate(-54, 0, 34)
strut = cad.box(5, 4, 10).translate(-54, 0, 29)
body = body + spoiler_wing + strut.translate(0, -16, 0) + strut.translate(0, 16, 0)

# Front headlights
lamp = cad.cylinder(radius=4.5, height=4.0, center=True).rotate(0, 90, 0)
body = body + lamp.translate(59, -15, 20) + lamp.translate(59, 15, 20)

# Axles & 4 wheels with recessed rims
axle = cad.cylinder(radius=axle_r, height=width + 4.0, center=True).rotate(90, 0, 0)
wheel_tire = cad.cylinder(radius=wheel_r, height=wheel_w, center=True).rotate(90, 0, 0)
wheel_rim = cad.cylinder(radius=wheel_r * 0.55, height=wheel_w + 1.5, center=True).rotate(90, 0, 0)
wheel_hub = cad.cylinder(radius=wheel_r * 0.25, height=wheel_w + 2.0, center=True).rotate(90, 0, 0)
wheel = (wheel_tire - wheel_rim) + wheel_hub

wheels = cad.union(
    axle.translate(34, 0, 14),
    axle.translate(-34, 0, 14),
    wheel.translate(34, width / 2.0, 14),
    wheel.translate(34, -width / 2.0, 14),
    wheel.translate(-34, width / 2.0, 14),
    wheel.translate(-34, -width / 2.0, 14),
)

cad.set_result(body + wheels)
""",
    },
    "l_bracket": {
        "title": "Reinforced M6 L-Bracket (60×40mm)",
        "prompt": "Design a 60mm x 40mm x 40mm reinforced M6 L-bracket with 6mm thick walls, triangular gusset rib, and 4 mounting holes.",
        "code": """# Parametric M6 Mounting L-Bracket (mm)
cad.set_title("Reinforced M6 L-Bracket")

w = 60.0
d = 40.0
h = 45.0
t = 6.0
hole_r = 3.3  # M6 clearance

base = cad.rounded_box(w, d, t, r=4.0).translate(0, 0, t / 2.0)
wall = cad.rounded_box(w, t, h, r=3.0).translate(0, -d / 2.0 + t / 2.0, h / 2.0)

# Center triangular support gusset
rib_pts = [(0, 0), (d - t - 4, 0), (0, h - t - 4)]
rib = cad.extrude_polygon(rib_pts, t, center=True).rotate(90, 0, 90).translate(0, -d / 2.0 + t, t)

bracket = base + wall + rib

# 2 base holes + 2 vertical wall holes
h_base = cad.cylinder(radius=hole_r, height=20.0, center=True)
h_wall = cad.cylinder(radius=hole_r, height=20.0, center=True).rotate(90, 0, 0)

bracket = bracket - h_base.translate(-18, 6, 3) - h_base.translate(18, 6, 3)
bracket = bracket - h_wall.translate(-18, -d / 2.0 + 3, 28) - h_wall.translate(18, -d / 2.0 + 3, 28)

cad.set_result(bracket)
""",
    },
    "spur_gear": {
        "title": "24-Tooth Mechanical Spur Gear",
        "prompt": "Design a 24-tooth mechanical spur gear with 2.2mm module, 10mm thickness, center hub, and 6 weight-reduction holes.",
        "code": """# Parametric 24-Tooth Mechanical Spur Gear (mm)
cad.set_title("24-Tooth Spur Gear")

gear = cad.gear(teeth=24, module=2.2, thickness=10.0, bore_r=5.0)
hub = cad.cylinder(radius=11.0, height=16.0, center=True) - cad.cylinder(radius=5.0, height=20.0, center=True)
part = gear + hub

# 6 circular weight-reduction holes around pitch ring
for i in range(6):
    ang = radians(i * 60)
    hole = cad.cylinder(radius=4.2, height=16.0, center=True).translate(17.5 * cos(ang), 17.5 * sin(ang), 0)
    part = part - hole

cad.set_result(part)
""",
    },
    "phone_stand": {
        "title": "Desk Phone Stand with Cable Slot",
        "prompt": "Design an angled desktop phone stand 80mm wide with front retention lip and rear USB charging cable pass-through slot.",
        "code": """# Ergonomic Desk Phone Stand (mm)
cad.set_title("Desk Phone Stand")

width = 78.0
side_profile = [
    (0, 0), (88, 0), (88, 12), (72, 12), (68, 22),
    (58, 22), (56, 10), (24, 10), (46, 98), (34, 102), (0, 12),
]
stand = cad.extrude_polygon(side_profile, width, center=True).rotate(90, 0, 0)

# Charging cable pass-through cutout
cable_slot = cad.rounded_box(30, 18, 28, r=4.0).translate(32, 0, 26)
stand = stand - cable_slot

cad.set_result(stand)
""",
    },
}

_CAD_SYSTEM_PROMPT = """You are Penelope CAD Architect, an expert mechanical & automotive CAD engineer.
Write clean, self-contained parametric Python code using the pre-loaded `cad` object and `math` functions (DO NOT use any `import` statements!).
All units are millimeters (mm).

STRICT COORDINATE SYSTEM (follow strictly!):
- **X axis = LENGTH** (rear is `-X`, front is `+X`; centered around `x = 0`)
- **Y axis = WIDTH** (right is `-Y`, left is `+Y`; strictly symmetric across `y = 0`)
- **Z axis = HEIGHT UP** (ground build plate is `z = 0`, upward is `+Z`)

Available API:
- `cad.set_title("Short Model Title")`
- 3D Primitives (return `Solid`):
  - `cad.loft_profile(stations, ring_points=28)` — BEST for smooth curved vehicle bodies, hoods, cabins, fenders, and housings!
    Each station is `(x, width, z_bot, z_top, top_width_ratio)` sorted along X.
    Example sports car body: 7+ stations along X from `-70` (rear) to `+70` (front nose), smoothly varying width, `z_bot` (ground clearance ~7-9mm), `z_top` (hood ~22mm, cabin roof ~41mm, rear deck ~27mm), and `top_width_ratio` (`0.88` at fenders, `0.68` at cabin).
  - `cad.wheel(outer_r=14.0, width=10.0, spokes=5)` — Detailed 3D wheel with beveled tire, recessed rim, multi-spoke alloy star & hub, ALREADY oriented along Y (rolling along X)! Place at `(±wheelbase/2, ±track/2, outer_r)` so the tire bottom touches `z = 0`.
  - `cad.beveled_box(w, d, h, bevel=2.0, center=True)` — Smoothly chamfered box (w along X, d along Y, h along Z).
  - `cad.box(w, d, h, center=True)`
  - `cad.rounded_box(w, d, h, r=3.0, center=True)`
  - `cad.cylinder(radius, height, segments=48, center=True)` (axis along Z; use `.rotate(90, 0, 0)` for Y-axis axles!)
  - `cad.cone(r1, r2, height, segments=48, center=True)`
  - `cad.sphere(radius, segments=36)`
  - `cad.torus(major_r, minor_r)`
  - `cad.extrude_polygon([(x1,y1), (x2,y2), ...], height, center=False)`
  - `cad.gear(teeth=20, module=2.0, thickness=8.0, bore_r=4.0)`
- Transforms (method chaining on Solid):
  - `s.translate(x, y, z)`
  - `s.rotate(rx, ry, rz)`  (degrees!)
  - `s.scale(sx, sy, sz)`
  - `s.mirror(nx, ny, nz)`
- CSG Booleans:
  - Union: `a + b` or `cad.union(a, b, c)`
  - Cut/Subtract: `a - b` or `cad.cut(a, b, c)`
  - Intersect: `a & b`
- Optional explicit 2D CAD Drawing entities (for pure 2D floorplans / plates):
  - `cad.line2d(x1, y1, x2, y2)`, `cad.rect2d(x, y, w, h)`, `cad.circle2d(cx, cy, r)`, `cad.polyline2d(pts, closed=True)`, `cad.text2d(x, y, text)`
- Finalize: ALWAYS end with `cad.set_result(final_solid)` for 3D models.

CRITICAL ENGINEERING RULES:
1. Honor the user's exact requested dimensions (e.g., if they ask for 140mm length, make total X span ~140mm, width ~64mm, height ~42mm for a sports car!).
2. EVERY SINGLE PART MUST BE PHYSICALLY CONNECTED into ONE single watertight solid (`1` connected component, zero floating parts!).
   - For cars: connect all 4 wheels via solid Y-axis axles (`cad.cylinder(r=3.5, height=track).rotate(90,0,0)`) AND connect axles into the chassis floor; attach side mirrors with stalks overlapping into the cabin doors; attach the rear spoiler with 2 vertical struts overlapping into the rear deck; overlap headlights, taillights, and grille into the front/rear body!
3. Keep the center chassis underbody raised off the floor (`z_bot >= 7mm`) while the 4 wheel centers sit at `z = wheel_r` so ONLY the 4 tires touch the ground (`z = 0`).
4. Cut clean wheel arches (`wheel_r + 2.5mm` cylinders rotated 90° around X) out of the lower body BEFORE unioning the axles and wheels!
5. Return ONLY raw Python code (no explanation outside code; NEVER write `import` statements).
"""


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_python_code(raw: str) -> str:
    cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()
    m = re.search(r"```(?:python|py)?\s*\n(.*?)```", cleaned, flags=re.S | re.I)
    if m:
        return m.group(1).strip()
    # Strip stray leading/trailing backticks
    cleaned = re.sub(r"^```(?:python|py)?\s*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


class CADStudioEngine:
    """
    100% Local Prompt-to-CAD Engine powered by LM Studio (AMD RX 7800 XT)
    and manifold3d + trimesh + ezdxf.
    """

    def __init__(self, lmstudio: LMStudioClient) -> None:
        ensure_data_dirs()
        CAD_PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
        self.lmstudio = lmstudio

    def _project_dir(self, project_id: str) -> Path:
        safe = re.sub(r"[^a-zA-Z0-9_-]", "", project_id)
        if not safe:
            raise ValueError("Invalid CAD project ID.")
        return CAD_PROJECTS_DIR / safe

    def list_templates(self) -> list[dict[str, str]]:
        return [
            {"id": tid, "title": t["title"], "prompt": t["prompt"]}
            for tid, t in CAD_TEMPLATES.items()
        ]

    def list_projects(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not CAD_PROJECTS_DIR.exists():
            return out
        for d in CAD_PROJECTS_DIR.iterdir():
            meta_f = d / "meta.json"
            if d.is_dir() and meta_f.exists():
                try:
                    out.append(json.loads(meta_f.read_text(encoding="utf-8")))
                except Exception:
                    continue
        out.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
        return out

    def get_project(self, project_id: str) -> dict[str, Any]:
        pdir = self._project_dir(project_id)
        meta_f = pdir / "meta.json"
        if not meta_f.exists():
            raise FileNotFoundError(f"CAD project '{project_id}' not found.")
        meta = json.loads(meta_f.read_text(encoding="utf-8"))
        code_f = pdir / "script.py"
        svg_f = pdir / "blueprint.svg"
        meta["code"] = code_f.read_text(encoding="utf-8") if code_f.exists() else ""
        meta["blueprint_svg"] = svg_f.read_text(encoding="utf-8") if svg_f.exists() else ""
        return meta

    def delete_project(self, project_id: str) -> dict[str, Any]:
        import shutil
        pdir = self._project_dir(project_id)
        if pdir.exists():
            shutil.rmtree(pdir, ignore_errors=True)
        return {"ok": True, "id": project_id}

    def get_export_file(self, project_id: str, fmt: str) -> tuple[bytes, str, str]:
        pdir = self._project_dir(project_id)
        fmt_l = fmt.strip().lower()
        mapping = {
            "stl": ("model.stl", "model/stl", ".stl"),
            "obj": ("model.obj", "text/plain", ".obj"),
            "dxf": ("drawing.dxf", "application/dxf", ".dxf"),
            "svg": ("blueprint.svg", "image/svg+xml", ".svg"),
            "py": ("script.py", "text/x-python", ".py"),
        }
        if fmt_l not in mapping:
            raise ValueError(f"Unsupported CAD export format '{fmt}'.")
        fname, mime, ext = mapping[fmt_l]
        fpath = pdir / fname
        if not fpath.exists():
            raise FileNotFoundError(f"Export file '{fname}' not available for project '{project_id}'.")
        meta = json.loads((pdir / "meta.json").read_text(encoding="utf-8")) if (pdir / "meta.json").exists() else {}
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(meta.get("title") or project_id)).strip("_")[:48] or project_id
        return fpath.read_bytes(), mime, f"{slug}{ext}"

    def _save_build(
        self,
        *,
        project_id: str | None,
        prompt: str,
        code: str,
        model_used: str,
        fallback_title: str = "Penelope CAD Model",
    ) -> dict[str, Any]:
        artifact = execute_cad_script(code, fallback_title=fallback_title)
        pid = project_id or f"cad_{uuid.uuid4().hex[:10]}"
        pdir = self._project_dir(pid)
        pdir.mkdir(parents=True, exist_ok=True)

        now = _utc_iso()
        existing_meta: dict[str, Any] = {}
        if (pdir / "meta.json").exists():
            try:
                existing_meta = json.loads((pdir / "meta.json").read_text(encoding="utf-8"))
            except Exception:
                pass

        (pdir / "script.py").write_text(code, encoding="utf-8")
        (pdir / "blueprint.svg").write_text(artifact.blueprint_svg, encoding="utf-8")
        (pdir / "drawing.dxf").write_bytes(artifact.dxf_bytes)
        if artifact.stl_bytes:
            (pdir / "model.stl").write_bytes(artifact.stl_bytes)
        elif (pdir / "model.stl").exists():
            (pdir / "model.stl").unlink()
        if artifact.obj_bytes:
            (pdir / "model.obj").write_bytes(artifact.obj_bytes)
        elif (pdir / "model.obj").exists():
            (pdir / "model.obj").unlink()

        meta = {
            "id": pid,
            "title": artifact.title,
            "prompt": prompt,
            "model_used": model_used,
            "stats": artifact.stats,
            "created_at": existing_meta.get("created_at") or now,
            "updated_at": now,
            "exports": [
                fmt
                for fmt, exists in [
                    ("stl", artifact.stl_bytes is not None),
                    ("obj", artifact.obj_bytes is not None),
                    ("dxf", True),
                    ("svg", True),
                    ("py", True),
                ]
                if exists
            ],
        }
        (pdir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return {**meta, "code": code, "blueprint_svg": artifact.blueprint_svg}

    async def build_from_template(self, template_id: str) -> dict[str, Any]:
        tpl = CAD_TEMPLATES.get(template_id)
        if not tpl:
            raise ValueError(f"Unknown CAD template '{template_id}'.")
        return await asyncio.to_thread(
            self._save_build,
            project_id=None,
            prompt=tpl["prompt"],
            code=tpl["code"],
            model_used="built-in-parametric-template",
            fallback_title=tpl["title"],
        )

    async def run_code(
        self,
        *,
        code: str,
        project_id: str | None = None,
        title: str = "Custom CAD Model",
        prompt: str = "",
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._save_build,
            project_id=project_id,
            prompt=prompt or "Edited parametric script",
            code=code,
            model_used="manual-script",
            fallback_title=title,
        )

    async def _call_local_cad_llm(
        self,
        *,
        base_url: str,
        model_identifier: str,
        messages: list[dict[str, str]],
    ) -> str:
        url = assert_loopback_url(base_url) + "/chat/completions"
        tok = self.lmstudio.begin_activity("Designing CAD model", model_identifier, kind="cad")
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=10.0)) as client:
                resp = await client.post(
                    url,
                    json={
                        "model": model_identifier,
                        "messages": messages,
                        "temperature": 0.25,
                        "max_tokens": 2200,
                        "stream": False,
                    },
                )
                if resp.status_code != 200:
                    raise RuntimeError(f"LM Studio returned HTTP {resp.status_code}: {resp.text[:300]}")
                data = resp.json()
                choices = data.get("choices") or []
                if not choices:
                    raise RuntimeError("LM Studio returned empty response.")
                return str((choices[0].get("message") or {}).get("content") or "").strip()
        finally:
            self.lmstudio.end_activity(tok)

    async def generate_from_prompt(
        self,
        *,
        prompt: str,
        existing_code: str = "",
        project_id: str | None = None,
        model_key: str = "",
    ) -> dict[str, Any]:
        clean_prompt = prompt.strip()
        if not clean_prompt:
            raise ValueError("Please describe the CAD drawing or 3D model you want to design.")

        installed = await self.lmstudio.list_installed_models()
        llms = [m for m in installed if m.model_type != "embedding"]
        chosen = model_key.strip()
        if not chosen:
            # Prefer gpt-oss-20b (strongest parametric geometry coding), then qwen3.5-9b
            chosen = next(
                (m.model_key for m in llms if "gpt-oss" in m.model_key.lower()),
                next(
                    (m.model_key for m in llms if "qwen" in m.model_key.lower()),
                    llms[0].model_key if llms else "",
                ),
            )
        if not chosen:
            raise RuntimeError("No local LLM found in LM Studio.")

        base_url, identifier = await self.lmstudio.ensure_chat_model(chosen, context_length=16384)

        if existing_code.strip():
            user_msg = (
                f"Modify the existing parametric CAD script below to apply this user request:\n"
                f"REQUEST: {clean_prompt}\n\n"
                f"EXISTING SCRIPT:\n```python\n{existing_code.strip()}\n```\n\n"
                f"Return the complete updated Python CAD script."
            )
        else:
            user_msg = (
                f"Design this CAD model/drawing in millimeters:\n{clean_prompt}\n\n"
                "Return ONLY the complete parametric Python script using `cad`."
            )

        messages = [
            {"role": "system", "content": _CAD_SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ]

        t0 = time.perf_counter()
        raw_reply = await self._call_local_cad_llm(
            base_url=base_url,
            model_identifier=identifier,
            messages=messages,
        )
        code = _extract_python_code(raw_reply)

        # Attempt execution; if local LLM makes a geometry/syntax typo, auto-heal once!
        try:
            res = await asyncio.to_thread(
                self._save_build,
                project_id=project_id,
                prompt=clean_prompt,
                code=code,
                model_used=chosen,
                fallback_title=clean_prompt[:60],
            )
            res["generation_ms"] = round((time.perf_counter() - t0) * 1000)
            return res
        except (CADExecutionError, CADSecurityError) as first_err:
            messages.append({"role": "assistant", "content": f"```python\n{code}\n```"})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"Your CAD script failed with this error:\n{first_err}\n\n"
                        "Fix the error (remember: no imports, overlap joined parts, end with cad.set_result(solid)) "
                        "and return ONLY the corrected complete Python script."
                    ),
                }
            )
            fixed_reply = await self._call_local_cad_llm(
                base_url=base_url,
                model_identifier=identifier,
                messages=messages,
            )
            fixed_code = _extract_python_code(fixed_reply)
            res = await asyncio.to_thread(
                self._save_build,
                project_id=project_id,
                prompt=clean_prompt,
                code=fixed_code,
                model_used=chosen,
                fallback_title=clean_prompt[:60],
            )
            res["generation_ms"] = round((time.perf_counter() - t0) * 1000)
            res["auto_healed"] = True
            return res
