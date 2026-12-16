from __future__ import annotations

import base64
import io
import json
import math
import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import trimesh
from PIL import Image, ImageDraw, ImageFont

from backend.config import assert_loopback_url

OPENSCAD_SEARCH_PATHS = [
    r"C:\Program Files\OpenSCAD\openscad.com",
    r"C:\Program Files (x86)\OpenSCAD\openscad.com",
    r"C:\Program Files\OpenSCAD\openscad.exe",
    r"C:\Program Files (x86)\OpenSCAD\openscad.exe",
]

OPENSCAD_GUI_PATHS = [
    r"C:\Program Files\OpenSCAD\openscad.exe",
    r"C:\Program Files (x86)\OpenSCAD\openscad.exe",
]

# 6-Tier Progressive Curriculum: Simple Shapes -> Complicated Jet Turbine Engine
OPENSCAD_CURRICULUM: list[dict[str, Any]] = [
    {
        "tier": 1,
        "id": "t1_bolted_flange",
        "title": "Precision Bolted Pipe Flange",
        "tags": ["flange", "bolt_circle", "chamfer", "cylinder", "polar_array", "mounting"],
        "prompt": (
            "Create a precision parametric bolted pipe flange in OpenSCAD: outer diameter 90 mm, "
            "flange thickness 10 mm, raised collar hub (OD 46 mm, height 22 mm), central through-bore "
            "ID 30 mm with 1.5 mm inner chamfer, and 8 evenly spaced M6 clearance bolt holes (6.5 mm dia) "
            "on a 70 mm bolt circle with recessed counterbores. Clean top-level parameters and modular design."
        ),
    },
    {
        "tier": 2,
        "id": "t2_helical_gear_hub",
        "title": "Helical Spur Gear with Keyed Hub",
        "tags": ["gear", "helical", "linear_extrude", "twist", "polygon", "keyway", "mechanical"],
        "prompt": (
            "Create a parametric helical gear in OpenSCAD using linear_extrude with twist=20 and slices=20: "
            "24 involute-approximated trapezoidal teeth (pitch dia 64 mm, face width 16 mm), recessed web pockets "
            "with 6 radial lightening holes, a raised central boss (OD 24 mm, height 22 mm), and a 10 mm bore with "
            "a 3x1.5 mm rectangular shaft keyway. Must be 100% manifold watertight."
        ),
    },
    {
        "tier": 3,
        "id": "t3_twisted_airfoil_blade",
        "title": "Twisted Aerodynamic Turbine Blade",
        "tags": ["airfoil", "blade", "hull", "loft", "twist", "taper", "turbine", "compressor", "dovetail"],
        "prompt": (
            "Create a single parametric twisted aerodynamic turbine/compressor blade in OpenSCAD: "
            "a dovetail fir-tree mounting root block at the base (z=0..10 mm), smoothly transitioning into "
            "a 55 mm span cambered airfoil blade built by hull()-lofting 12 thin airfoil cross-section slices "
            "that progressively taper in chord (26 mm at root -> 16 mm at tip) and twist from 42 deg at root "
            "to 18 deg at tip. Must compile cleanly and be watertight."
        ),
    },
    {
        "tier": 4,
        "id": "t4_axial_compressor_rotor",
        "title": "Axial Compressor Rotor Stage with Spinner Cone",
        "tags": ["rotor", "compressor", "blades", "spinner", "hub", "shroud", "turbine", "radial_array"],
        "prompt": (
            "Create a parametric axial-flow compressor rotor wheel in OpenSCAD: "
            "central disk hub (OD 56 mm, length 26 mm) with 12 mm shaft bore and keyway, aerodynamic ogive nose "
            "spinner cone (rotate_extrude) mounted cleanly to the front of the hub, 18 evenly spaced twisted "
            "cambered airfoil blades (hull-lofted radial sections) extending from the hub to outer radius 58 mm, "
            "and a thin concentric outer shroud ring (ID 114 mm, OD 120 mm) uniting all blade tips into one "
            "watertight printable solid."
        ),
    },
    {
        "tier": 5,
        "id": "t5_annular_combustor_casing",
        "title": "Annular Jet Combustor & Split Flange Casing",
        "tags": ["combustor", "casing", "housing", "flange", "nozzle", "injector", "shells", "turbine"],
        "prompt": (
            "Create a parametric annular jet-engine combustor housing section in OpenSCAD: "
            "cylindrical outer pressure casing (OD 136 mm, wall 4 mm, length 75 mm) with bolted front and rear "
            "mounting flanges (OD 156 mm, 12 bolt holes each), 12 radial fuel injector bosses around the perimeter "
            "with threaded/bored ports, an inner concentric flame-tube liner (OD 92 mm, wall 3 mm) supported by "
            "6 radial strut vanes, and two staggered rings of circular dilution air holes punched through the liner."
        ),
    },
    {
        "tier": 6,
        "id": "t6_axial_jet_turbine_engine",
        "title": "Multi-Stage Axial-Flow Jet Turbine Engine (Cutaway Showcase)",
        "tags": ["jet_engine", "turbine_engine", "compressor", "combustor", "exhaust_nozzle", "cutaway", "masterwork"],
        "prompt": (
            "Create a showcase-grade parametric multi-stage axial-flow jet turbine engine in OpenSCAD "
            "(total length 220 mm, outer diameter 132 mm, ALL coaxial stages strictly aligned along the Z axis "
            "centered at X=0, Y=0 from z=0 to z=220, with cutaway_angle=110 applied ONLY to the outer casing & combustor "
            "so all internal rotating stages stay 360-deg intact and clearly visible): "
            "(1) z=0..28: contoured intake bellmouth cowling (rotate_extrude) + aerodynamic nose spinner cone at (0,0,0..28); "
            "(2) z=20..195: continuous central shaft (r=12 mm) along Z uniting every rotor hub; "
            "(3) z=38 and z=68: two axial compressor rotor stages centered at (0,0,z), each with hub (r=24 mm) + 16 radial twisted airfoil blades (span=34 mm using fast linear_extrude twist=-28 scale=[0.75,0.85] slices=5); "
            "(4) z=90..145: annular combustor flame-tube liner supported by 6 radial struts + external fuel manifold ring with 8 radial injector bosses; "
            "(5) z=160: high-pressure turbine rotor stage at (0,0,160) with hub + 18 radial twisted blades; "
            "(6) z=178..220: converging exhaust nozzle shell + central exhaust tailcone; "
            "(7) z=20..182: outer cutaway pressure casing (rotate_extrude angle=360-cutaway_angle, ID=118, OD=128) with front/rear bolted mounting flanges and 2 pylon mounting lugs. "
            "Every single stage MUST be centered at (0,0,z) along Z (NEVER translate stages along X or Y!) and solidly connected into 1 watertight manifold solid."
        ),
    },
]


def find_openscad_cli() -> str | None:
    found = shutil.which("openscad.com") or shutil.which("openscad")
    if found:
        return found
    for p in OPENSCAD_SEARCH_PATHS:
        if os.path.isfile(p):
            return p
    return None


def find_openscad_gui() -> str | None:
    for p in OPENSCAD_GUI_PATHS:
        if os.path.isfile(p):
            return p
    return shutil.which("openscad")


def _strip_code_fences(raw: str) -> str:
    txt = re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()
    m = re.search(r"```(?:openscad|scad|c|cpp)?\s*(.*?)```", txt, flags=re.S | re.I)
    if m:
        return m.group(1).strip()
    return txt


def _extract_json(raw: str) -> dict[str, Any]:
    cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    s = cleaned.find("{")
    e = cleaned.rfind("}")
    if s != -1 and e > s:
        snippet = re.sub(r",\s*([}\]])", r"\1", cleaned[s : e + 1])
        return json.loads(snippet)
    raise ValueError(f"Could not parse JSON: {raw[:240]}")


def _extract_scad_params(scad_code: str) -> list[dict[str, Any]]:
    """Extracts top-level numeric parametric variables from an OpenSCAD script."""
    params: list[dict[str, Any]] = []
    for line in scad_code.splitlines():
        s = line.strip()
        if not s or s.startswith(("//", "/*", "*", "module ", "function ", "use ", "include ")):
            continue
        if s.startswith("module ") or "{" in s:
            break
        m = re.match(r"^([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*(-?\d+(?:\.\d+)?)\s*;", s)
        if m:
            name, val_s = m.group(1), m.group(2)
            if name.startswith("$"):
                continue
            params.append({"name": name, "value": float(val_s)})
    return params[:20]


@dataclass
class OpenSCADCompileResult:
    ok: bool
    stl_path: str | None
    preview_4view_path: str | None
    elapsed_s: float
    stdout: str
    stderr: str
    warnings: list[str]
    errors: list[str]
    mesh_stats: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "stl_path": self.stl_path,
            "preview_4view_path": self.preview_4view_path,
            "elapsed_s": self.elapsed_s,
            "warnings": self.warnings,
            "errors": self.errors,
            "mesh_stats": self.mesh_stats,
        }


def compile_and_render_scad(
    scad_code: str,
    out_dir: Path,
    *,
    stem: str = "model",
    timeout_s: int = 90,
) -> OpenSCADCompileResult:
    """
    Compiles `.scad` into `.stl` via headless OpenSCAD CLI, inspects watertight/manifold
    quality with trimesh, and renders a crisp 4-view PNG contact sheet via OpenSCAD.
    """
    cli = find_openscad_cli()
    if not cli:
        return OpenSCADCompileResult(
            ok=False,
            stl_path=None,
            preview_4view_path=None,
            elapsed_s=0.0,
            stdout="",
            stderr="OpenSCAD CLI not installed on this machine.",
            warnings=[],
            errors=["OpenSCAD CLI not found."],
            mesh_stats={},
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    scad_path = out_dir / f"{stem}.scad"
    stl_path = out_dir / f"{stem}.stl"
    scad_path.write_text(scad_code, encoding="utf-8")

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            [cli, "-o", str(stl_path), str(scad_path)],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return OpenSCADCompileResult(
            ok=False,
            stl_path=None,
            preview_4view_path=None,
            elapsed_s=round(time.perf_counter() - t0, 2),
            stdout="",
            stderr=f"OpenSCAD timed out after {timeout_s}s (simplify $fn or CSG complexity).",
            warnings=[],
            errors=[f"OpenSCAD timeout ({timeout_s}s)."],
            mesh_stats={},
        )

    stderr = (proc.stderr or "").strip()
    stdout = (proc.stdout or "").strip()
    lines = (stderr + "\n" + stdout).splitlines()
    errors = [ln.strip() for ln in lines if "ERROR:" in ln or "Parser error" in ln or "Syntax error" in ln]
    warnings = [ln.strip() for ln in lines if "WARNING:" in ln]

    if proc.returncode != 0 or not stl_path.exists() or stl_path.stat().st_size < 100:
        return OpenSCADCompileResult(
            ok=False,
            stl_path=None,
            preview_4view_path=None,
            elapsed_s=round(time.perf_counter() - t0, 2),
            stdout=stdout,
            stderr=stderr,
            warnings=warnings[:10],
            errors=errors[:10] or [stderr[:400] or f"OpenSCAD exit code {proc.returncode}"],
            mesh_stats={},
        )

    # Mesh verification with trimesh
    mesh_stats: dict[str, Any] = {}
    try:
        mesh = trimesh.load(str(stl_path), force="mesh")
        if isinstance(mesh, trimesh.Scene):
            mesh = mesh.dump(concatenate=True)
        ext = [round(float(v), 2) for v in mesh.extents]
        comps = len(mesh.split(only_watertight=False)) if len(mesh.faces) < 120000 else 1
        mesh_stats = {
            "triangles": int(len(mesh.faces)),
            "vertices": int(len(mesh.vertices)),
            "watertight": bool(mesh.is_watertight),
            "volume_mm3": round(abs(float(mesh.volume)), 1),
            "extents_mm": ext,
            "components": int(comps),
            "stl_kb": round(stl_path.stat().st_size / 1024.0, 1),
        }
    except Exception as exc:
        mesh_stats = {"error": str(exc)}

    # Render 4 crisp views directly from the compiled STL so preview shows 100% true CGAL solid
    # with zero OpenCSG Z-fighting and sub-second render time per view!
    stl_view_scad = out_dir / f"{stem}_preview_stl.scad"
    stl_view_scad.write_text(
        f'color([0.74, 0.78, 0.84]) import("{stl_path.name}", convexity=10);\n',
        encoding="utf-8",
    )
    views = [
        ("ISO", "0,0,0,58,0,38,0"),
        ("FRONT", "0,0,0,90,0,0,0"),
        ("SIDE", "0,0,0,90,0,90,0"),
        ("TOP", "0,0,0,0,0,0,0"),
    ]
    view_imgs: list[tuple[str, Image.Image]] = []
    for label, cam in views:
        v_png = out_dir / f"{stem}_{label.lower()}.png"
        try:
            subprocess.run(
                [
                    cli,
                    "--autocenter",
                    "--viewall",
                    f"--camera={cam}",
                    "--imgsize=560,420",
                    "--colorscheme=Tomorrow Night",
                    "-o",
                    str(v_png),
                    str(stl_view_scad),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if v_png.exists() and v_png.stat().st_size > 200:
                view_imgs.append((label, Image.open(v_png).convert("RGB")))
        except Exception:
            pass

    preview_path: str | None = None
    if view_imgs:
        sheet = Image.new("RGB", (1140, 880), (20, 24, 34))
        draw = ImageDraw.Draw(sheet)
        try:
            font = ImageFont.truetype("segoeui.ttf", 14)
        except Exception:
            font = ImageFont.load_default()
        for idx, (label, img) in enumerate(view_imgs[:4]):
            r, c = divmod(idx, 2)
            x = 10 + c * 565
            y = 10 + r * 435
            sheet.paste(img.resize((555, 415), Image.Resampling.LANCZOS), (x, y + 18))
            draw.rectangle([x, y, x + 555, y + 18], fill=(32, 38, 52))
            draw.text((x + 8, y + 1), label, fill=(230, 238, 255), font=font)
        p4 = out_dir / f"{stem}_4view.jpg"
        sheet.save(p4, format="JPEG", quality=90)
        preview_path = str(p4.resolve())

    return OpenSCADCompileResult(
        ok=True,
        stl_path=str(stl_path.resolve()),
        preview_4view_path=preview_path,
        elapsed_s=round(time.perf_counter() - t0, 2),
        stdout=stdout,
        stderr=stderr,
        warnings=warnings[:10],
        errors=[],
        mesh_stats=mesh_stats,
    )


class OpenSCADSkillLibrary:
    """
    Persistent self-learning OpenSCAD module library (`data/openscad_library/`).
    Stores verified, watertight, high-scoring `.scad` scripts and learned engineering
    patterns from curriculum training and user prompts, and retrieves the best matching
    verified modules via keyword/tag similarity on every new prompt.
    """

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or Path("data/openscad_library")
        self.root.mkdir(parents=True, exist_ok=True)
        self.index_path = self.root / "library.json"

    def _load(self) -> list[dict[str, Any]]:
        if not self.index_path.exists():
            return []
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _save(self, entries: list[dict[str, Any]]) -> None:
        self.index_path.write_text(json.dumps(entries, indent=2), encoding="utf-8")

    def list_entries(self) -> list[dict[str, Any]]:
        return self._load()

    def save_skill(
        self,
        *,
        skill_id: str,
        title: str,
        tier: int,
        tags: list[str],
        prompt: str,
        scad_code: str,
        score: int,
        mesh_stats: dict[str, Any],
        lessons: list[str],
        preview_path: str | None = None,
        stl_path: str | None = None,
    ) -> dict[str, Any]:
        entries = self._load()
        scad_file = self.root / f"{skill_id}.scad"
        scad_file.write_text(scad_code, encoding="utf-8")

        record = {
            "id": skill_id,
            "title": title,
            "tier": tier,
            "tags": tags,
            "prompt": prompt,
            "scad_path": str(scad_file.resolve()),
            "preview_path": preview_path,
            "stl_path": stl_path,
            "score": int(score),
            "mesh_stats": mesh_stats,
            "params": _extract_scad_params(scad_code),
            "lessons": lessons[:6],
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        # Upsert (keep highest score if same skill_id)
        replaced = False
        for i, e in enumerate(entries):
            if e.get("id") == skill_id:
                if int(score) >= int(e.get("score", 0)):
                    entries[i] = record
                replaced = True
                break
        if not replaced:
            entries.append(record)
        entries.sort(key=lambda x: (int(x.get("tier", 99)), -int(x.get("score", 0))))
        self._save(entries)
        return record

    def retrieve_relevant(self, query: str, top_k: int = 2) -> list[dict[str, Any]]:
        entries = self._load()
        if not entries:
            return []
        q_tokens = set(re.findall(r"[a-z0-9_]+", query.lower()))
        scored: list[tuple[float, dict[str, Any]]] = []
        for e in entries:
            bag = set(re.findall(r"[a-z0-9_]+", f"{e.get('title','')} {' '.join(e.get('tags') or [])} {e.get('prompt','')}".lower()))
            overlap = len(q_tokens & bag)
            # Prefer relevant matches, breaking ties by tier richness & score
            rank = overlap * 10.0 + (float(e.get("score", 0)) / 20.0) + (float(e.get("tier", 0)) * 0.4)
            scored.append((rank, e))
        scored.sort(key=lambda x: x[0], reverse=True)
        out: list[dict[str, Any]] = []
        for _, entry in scored[:top_k]:
            p = Path(entry.get("scad_path") or "")
            code = p.read_text(encoding="utf-8") if p.exists() else ""
            out.append({**entry, "scad_code": code})
        return out


async def _call_local_llm(
    *,
    base_url: str,
    model: str,
    system_prompt: str,
    user_text: str,
    image_path: str | None = None,
    temperature: float = 0.18,
    max_tokens: int = 3200,
) -> str:
    url = assert_loopback_url(base_url) + "/chat/completions"
    user_content: Any
    if image_path and Path(image_path).exists():
        img = Image.open(image_path).convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        user_content = [
            {"type": "text", "text": user_text},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
        ]
    else:
        user_content = user_text

    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
        "reasoning_effort": "none",
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=10.0)) as client:
        resp = await client.post(url, json=payload)
        if resp.status_code == 400:
            payload.pop("reasoning_effort", None)
            resp = await client.post(url, json=payload)
        if resp.status_code != 200:
            raise RuntimeError(f"Local LM Studio HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        return str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()


async def critique_scad_4view(
    *,
    base_url: str,
    vision_model: str,
    prompt: str,
    preview_path: str,
    mesh_stats: dict[str, Any],
) -> dict[str, Any]:
    sys_prompt = (
        "You are a senior mechanical CAD & OpenSCAD engineer reviewing a 4-view OpenSCAD render (ISO, FRONT, SIDE, TOP).\n"
        "Grade strictly and honestly:\n"
        "- silhouette_accuracy (0..25): matches the exact mechanical part/assembly requested\n"
        "- mechanical_detail (0..25): realistic features (airfoils, flanges, ribs, bolts, hubs, cutaways, chamfers)\n"
        "- structural_integrity (0..25): all parts solidly connected (no floating blades/rings), clean proportions\n"
        "- manufacturability (0..25): watertight manifold solid, clean wall thicknesses, printable/machinable\n"
        'Return ONLY valid JSON: {"silhouette_accuracy":0-25,"mechanical_detail":0-25,"structural_integrity":0-25,'
        '"manufacturability":0-25,"total_score":0-100,"flaws":["..."],"fixes":["..."],"lessons":["reusable OpenSCAD tip"]}'
    )
    user_text = (
        f"TARGET DESIGN: {prompt}\n"
        f"MESH STATS: {json.dumps(mesh_stats)}\n"
        "Inspect the 4-view render and grade strictly. List concrete OpenSCAD code fixes if any parts look crude, "
        "disconnected, overly simplified, or non-watertight."
    )
    raw = await _call_local_llm(
        base_url=base_url,
        model=vision_model,
        system_prompt=sys_prompt,
        user_text=user_text,
        image_path=preview_path,
        temperature=0.1,
        max_tokens=700,
    )
    res = _extract_json(raw)
    vals = [
        int(max(0, min(25, float(res.get(k, 14)))))
        for k in ("silhouette_accuracy", "mechanical_detail", "structural_integrity", "manufacturability")
    ]
    res["silhouette_accuracy"], res["mechanical_detail"], res["structural_integrity"], res["manufacturability"] = vals
    # Penalize non-watertight or disconnected meshes objectively
    total = sum(vals)
    if not mesh_stats.get("watertight", True):
        total = min(total, 65)
    if int(mesh_stats.get("components", 1)) > 2:
        total = min(total, 70)
    res["total_score"] = total
    return res


_OPENSCAD_CODER_SYSTEM = """You are an elite OpenSCAD mechanical CAD engineer.
Write clean, 100% self-contained, manifold-watertight OpenSCAD code (OpenSCAD 2021.01 compatible — NO external libraries like BOSL2 or MCAD!).

CRITICAL OPENSCAD ENGINEERING RULES:
1. Top-level parametric variables FIRST (clean dimensions in mm), then `$fn = 48;` (keep `$fn <= 64` so CGAL compiles fast and clean).
2. Break complex parts into clean reusable `module ...()` definitions.
3. STRICT `difference()` / `union()` SCOPING (NEVER leave bolt holes, bores, or cutouts outside `difference()`!):
   ```openscad
   difference() {
       union() {
           // ALL positive solid bodies go inside this single union()
       }
       // ALL holes, bores, keyways, lightening pockets, and cutaway wedges go HERE (2nd+ children of difference!)
       // Always extend cutters by eps=0.2 on both sides so there are zero coplanar faces!
   }
   ```
4. NEVER leave floating parts — overlap every mating joint by `0.5..1.5` mm inside `union()` (e.g., blade roots sink 1.5 mm INTO the hub, blade tips sink 0.8 mm INTO the shroud, struts span completely from inner liner into outer casing).
5. Idiomatic twisted aerodynamic turbine/compressor blade (ULTRA-FAST in CGAL — NEVER use 10 nested hull() calls per blade in multi-stage engines!):
   ```openscad
   module airfoil_profile(chord, thick) {
       hull() {
           translate([chord*0.25, 0]) circle(r=thick*0.5, $fn=12);
           translate([-chord*0.35, 0]) circle(r=thick*0.22, $fn=10);
           translate([0, thick*0.18]) circle(r=thick*0.35, $fn=10);
       }
   }
   module twisted_blade(span, c_root, c_tip, t_root, t_tip, twist_deg=-28) {
       // Single linear_extrude with twist & scale compiles 30x faster in OpenSCAD 2021.01 CGAL!
       linear_extrude(height=span, twist=twist_deg, scale=[c_tip/c_root, t_tip/t_root], slices=6)
           airfoil_profile(c_root, t_root);
   }
   ```
   When mounting blades radially around a rotor hub of radius `r_hub` along the Z axis:
   `for (k = [0 : n_blades - 1]) rotate([0, 0, k * 360 / n_blades]) rotate([0, 90, 0]) translate([0, 0, r_hub - 1.5]) twisted_blade(...);`
   For multi-stage turbine engines, keep `$fn = 36` on outer shells and `n_blades = 14..18` so OpenSCAD compiles a full multi-stage cutaway engine cleanly in < 30 seconds!
6. STRICT SINGLE-AXIS COAXIAL ALIGNMENT: Build ALL rotary/cylindrical assemblies (flanges, gears, rotors, turbines, engines, nozzles, casings) STRICTLY coaxial along the Z axis (`translate([0, 0, z_pos])`, centered at X=0, Y=0)! NEVER mix X-axis translations with Z-axis cylinders!
7. For contoured cones, bellmouths, nozzles, and casings:
   Use `rotate_extrude(angle=360 - cutaway_angle, $fn=44) polygon(points=[[r0, z0], [r1, z1], ...]);`
   CRITICAL: In `rotate_extrude`, each 2D point is `[RADIUS, Z_HEIGHT]` (FIRST value = radius >= 0.1, SECOND value = axial Z height — NEVER swap `[z, r]`!).
8. Return ONLY raw valid OpenSCAD code (no prose outside comments).
"""


async def generate_verified_openscad(
    *,
    base_url: str,
    coder_model: str,
    vision_model: str,
    prompt: str,
    library: OpenSCADSkillLibrary,
    out_dir: Path | None = None,
    max_rounds: int = 3,
    target_score: int = 84,
    save_to_library: bool = True,
    skill_id: str | None = None,
    title: str | None = None,
    tier: int = 0,
    tags: list[str] | None = None,
    status_callback: Any | None = None,
) -> dict[str, Any]:
    """
    Generates, compiles, visually critiques, and self-heals a parametric OpenSCAD model
    using 100% local LM Studio models + headless OpenSCAD CLI + learned Skill Library RAG.
    """
    run_id = skill_id or f"scad_{uuid.uuid4().hex[:8]}"
    work_dir = out_dir or (Path("data/sim_reports/openscad") / run_id)
    work_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()

    async def _notify(msg: str) -> None:
        if status_callback:
            try:
                r = status_callback(msg)
                if hasattr(r, "__await__"):
                    await r
            except Exception:
                pass

    # Retrieve relevant learned modules from Skill Library
    refs = library.retrieve_relevant(prompt, top_k=2)
    ref_block = ""
    if refs:
        parts = []
        for rf in refs:
            snippet = (rf.get("scad_code") or "")[:2200]
            parts.append(
                f"// === LEARNED VERIFIED REFERENCE: {rf['title']} (Score {rf['score']}/100) ===\n{snippet}"
            )
        ref_block = "\n\nRELEVANT VERIFIED OPENSCAD PATTERNS YOU ALREADY LEARNED:\n" + "\n\n".join(parts)

    best_code = ""
    best_compile: OpenSCADCompileResult | None = None
    best_critique: dict[str, Any] = {}
    best_score = -1
    history: list[dict[str, Any]] = []

    last_code = ""
    last_feedback = ""

    for rnd in range(1, max(1, int(max_rounds)) + 1):
        await _notify(f"OpenSCAD Round {rnd}/{max_rounds}: Generating parametric .scad code...")
        if rnd == 1:
            user_prompt = (
                f"DESIGN REQUEST:\n{prompt}\n"
                f"{ref_block}\n\n"
                "Write the complete, watertight, modular OpenSCAD 2021.01 script now."
            )
            img_for_coder = None
        else:
            user_prompt = (
                f"DESIGN REQUEST:\n{prompt}\n\n"
                f"PREVIOUS OPENSCAD CODE:\n```openscad\n{last_code[:5500]}\n```\n\n"
                f"FEEDBACK / ERRORS FROM ROUND {rnd - 1}:\n{last_feedback}\n\n"
                "Rewrite and upgrade the full OpenSCAD script to fix every single compiler/geometry error "
                "and visual flaw listed above. Return ONLY the complete improved OpenSCAD code."
            )
            img_for_coder = (
                best_compile.preview_4view_path
                if (best_compile and best_compile.preview_4view_path and vision_model == coder_model)
                else None
            )

        raw = await _call_local_llm(
            base_url=base_url,
            model=coder_model,
            system_prompt=_OPENSCAD_CODER_SYSTEM,
            user_text=user_prompt,
            image_path=img_for_coder,
            temperature=0.16 if rnd == 1 else 0.14,
            max_tokens=3600,
        )
        code = _strip_code_fences(raw)
        last_code = code

        await _notify(f"OpenSCAD Round {rnd}/{max_rounds}: Compiling STL & rendering 4-view PNG...")
        comp = compile_and_render_scad(code, work_dir, stem=f"r{rnd}")
        if not comp.ok:
            last_feedback = (
                "OPENSCAD COMPILE FAILED!\n"
                f"Errors: {comp.errors}\nWarnings: {comp.warnings}\nStderr: {comp.stderr[:600]}"
            )
            history.append({"round": rnd, "compiled": False, "errors": comp.errors, "score": 0})
            continue

        # Grade with local Vision Critic (if a vision model is provided) or objective geometry rubric
        if vision_model and comp.preview_4view_path:
            await _notify(f"OpenSCAD Round {rnd}/{max_rounds}: Local Vision Critic grading 4-view render...")
            crit = await critique_scad_4view(
                base_url=base_url,
                vision_model=vision_model,
                prompt=prompt,
                preview_path=comp.preview_4view_path,
                mesh_stats=comp.mesh_stats,
            )
        else:
            wt = bool(comp.mesh_stats.get("watertight", False))
            comps = int(comp.mesh_stats.get("components", 99))
            tris = int(comp.mesh_stats.get("triangles", 0))
            obj_score = (45 if wt else 15) + (25 if comps == 1 else (12 if comps <= 3 else 4)) + (20 if tris >= 600 else 10)
            crit = {
                "total_score": obj_score,
                "flaws": ([] if wt else ["Mesh is not watertight"]) + ([] if comps == 1 else [f"Mesh has {comps} disconnected components — fuse into 1 solid"]),
                "fixes": ([] if (wt and comps == 1) else ["Ensure all mating parts overlap >= 0.8 mm inside union() and extend difference() cutters by eps=0.2"]),
                "lessons": ["Verified manifold OpenSCAD CSG solid."],
            }

        score = int(crit.get("total_score", 0))
        history.append(
            {
                "round": rnd,
                "compiled": True,
                "score": score,
                "mesh_stats": comp.mesh_stats,
                "flaws": crit.get("flaws") or [],
                "preview": comp.preview_4view_path,
            }
        )

        if score > best_score:
            best_score = score
            best_code = code
            best_compile = comp
            best_critique = crit

        if score >= target_score and comp.mesh_stats.get("watertight", False):
            break

        last_feedback = (
            f"Compiled OK (score {score}/100, mesh={comp.mesh_stats}).\n"
            f"Visual flaws: {crit.get('flaws')}\n"
            f"Required fixes: {crit.get('fixes')}\n"
            f"OpenSCAD warnings: {comp.warnings}"
        )

    # Save best artifacts cleanly as final.scad / final.stl / final_4view.jpg
    final_scad = work_dir / "final.scad"
    final_stl = work_dir / "final.stl"
    final_preview = work_dir / "final_4view.jpg"
    if best_code and best_compile and best_compile.ok:
        final_scad.write_text(best_code, encoding="utf-8")
        if best_compile.stl_path and Path(best_compile.stl_path).exists():
            shutil.copy2(best_compile.stl_path, final_stl)
        if best_compile.preview_4view_path and Path(best_compile.preview_4view_path).exists():
            shutil.copy2(best_compile.preview_4view_path, final_preview)

        if save_to_library and best_score >= 70:
            library.save_skill(
                skill_id=run_id,
                title=title or prompt[:64],
                tier=tier,
                tags=tags or re.findall(r"[a-z]{4,}", prompt.lower())[:8],
                prompt=prompt,
                scad_code=best_code,
                score=best_score,
                mesh_stats=best_compile.mesh_stats,
                lessons=[str(x) for x in (best_critique.get("lessons") or [])],
                preview_path=str(final_preview.resolve()) if final_preview.exists() else None,
                stl_path=str(final_stl.resolve()) if final_stl.exists() else None,
            )

    return {
        "ok": bool(best_compile and best_compile.ok),
        "run_id": run_id,
        "title": title or prompt[:64],
        "tier": tier,
        "best_score": max(0, best_score),
        "best_critique": best_critique,
        "mesh_stats": best_compile.mesh_stats if best_compile else {},
        "params": _extract_scad_params(best_code),
        "scad_path": str(final_scad.resolve()) if final_scad.exists() else None,
        "stl_path": str(final_stl.resolve()) if final_stl.exists() else None,
        "preview_4view_path": str(final_preview.resolve()) if final_preview.exists() else None,
        "used_references": [r["id"] for r in refs],
        "rounds": history,
        "elapsed_s": round(time.perf_counter() - t0, 1),
    }


async def run_openscad_curriculum(
    *,
    base_url: str,
    coder_model: str,
    vision_model: str,
    tiers: list[int] | None = None,
    max_rounds_per_tier: int = 3,
    target_score: int = 84,
    status_callback: Any | None = None,
) -> dict[str, Any]:
    """
    Trains the local model progressively through Tiers 1..6 (Bolted Flange -> Helical Gear ->
    Twisted Airfoil Blade -> Axial Compressor Rotor -> Annular Combustor -> Multi-Stage Jet
    Turbine Engine), saving each mastered module into the persistent Skill Library so later
    tiers (and all future user prompts!) build on verified learned OpenSCAD patterns.
    """
    lib = OpenSCADSkillLibrary()
    selected = [
        item for item in OPENSCAD_CURRICULUM
        if tiers is None or item["tier"] in tiers
    ]
    results: list[dict[str, Any]] = []
    t0 = time.perf_counter()

    for item in selected:
        if status_callback:
            r = status_callback(f"Tier {item['tier']}/6: {item['title']}...")
            if hasattr(r, "__await__"):
                await r
        res = await generate_verified_openscad(
            base_url=base_url,
            coder_model=coder_model,
            vision_model=vision_model,
            prompt=item["prompt"],
            library=lib,
            out_dir=Path("data/sim_reports/openscad_curriculum") / item["id"],
            max_rounds=max_rounds_per_tier,
            target_score=target_score,
            save_to_library=True,
            skill_id=item["id"],
            title=item["title"],
            tier=item["tier"],
            tags=item["tags"],
            status_callback=status_callback,
        )
        results.append(res)

    passed = sum(1 for r in results if r["ok"] and r["best_score"] >= 75)
    avg_score = round(sum(r["best_score"] for r in results) / max(1, len(results)), 1)
    return {
        "ok": passed > 0,
        "tiers_run": len(results),
        "tiers_passed": passed,
        "avg_score": avg_score,
        "library_size": len(lib.list_entries()),
        "elapsed_s": round(time.perf_counter() - t0, 1),
        "results": results,
    }
