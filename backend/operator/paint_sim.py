from __future__ import annotations

import base64
import io
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageDraw, ImageFont

from backend.config import assert_loopback_url
from backend.operator.painter import expand_painterly_strokes, render_strokes_offscreen

_PRIMITIVE_GUIDE = """
COORDINATE SYSTEM (`canvas100`):
- x: 0 (left) to 100 (right), y: 0 (top) to 100 (bottom), center = (50, 50).
- Use 24-bit hex colors (`"#RRGGBB"`) or rich names (`"crimson"`, `"navy"`, `"sunset orange"`, `"sky blue"`, `"charcoal"`, `"chrome"`, `"warm white"`, `"amber"`, `"forest green"`, `"asphalt"`).
- Every stroke supports `opacity` (0.05..1.0) and `brush_size` (2..36). Set `"no_outline": true` for seamless fills/gradients/shadows/highlights!

AVAILABLE PAINTERLY PRIMITIVES:
1. Smooth vertical gradient wash:
   {"type": "gradient_rect", "x": 0, "y": 0, "w": 100, "h": 60, "color_top": "#161b40", "color_mid": "#9b2c5c", "color_bottom": "#ff884b", "bands": 12, "opacity": 1.0}
2. Smooth organic curve or closed filled contour (Catmull-Rom / cubic Bezier):
   {"type": "bezier", "points": [[20,58], [32,46], [52,40], [72,46], [82,58]], "closed": true, "fill_color": "#c91c26", "color_name": "#2a0608", "brush_size": 3.5, "opacity": 1.0}
3. Rounded rectangle:
   {"type": "rounded_rect", "x": 22, "y": 54, "w": 56, "h": 18, "radius": 4, "fill_color": "#d62229", "color_name": "#240608", "brush_size": 3.5}
4. True round circle / tilted ellipse / arc:
   {"type": "circle", "cx": 33, "cy": 72, "r": 10, "fill_color": "#1e2126", "color_name": "#0a0b0d", "brush_size": 3}
   {"type": "ellipse", "cx": 50, "cy": 79, "rx": 34, "ry": 4.5, "fill_color": "#0b0d14", "no_outline": true, "opacity": 0.38}
   {"type": "arc", "cx": 33, "cy": 72, "r": 7.5, "start_deg": 200, "end_deg": 340, "color_name": "#eef4ff", "brush_size": 2.5, "opacity": 0.7}
5. Soft multi-layer light glow (headlights, sun, lamps, reflections):
   {"type": "glow", "cx": 82, "cy": 60, "r": 9, "color_name": "#ffdf73", "core_color": "#ffffff", "opacity": 0.45, "layers": 4}
6. Translucent shading / highlight / atmospheric band:
   {"type": "shading_band", "points": [[28,55], [46,52], [68,53], [77,56]], "brush_size": 7, "color_name": "#fff5eb", "opacity": 0.32}
7. Crisp line (spokes, panel lines, horizon, lane stripes, rigging):
   {"type": "line", "x1": 20, "y1": 86, "x2": 32, "y2": 86, "color_name": "#ffd166", "brush_size": 3, "opacity": 0.9}
8. Polygon (optional `"smooth": true`):
   {"type": "polygon", "points": [[0,62], [18,44], [38,54], [60,38], [82,52], [100,45], [100,66], [0,66]], "fill_color": "#2b2147", "no_outline": true, "opacity": 0.9}
"""


def _strip_think(raw: str) -> str:
    return re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()


def _extract_json(raw: str) -> dict[str, Any]:
    cleaned = _strip_think(raw)
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        snippet = cleaned[start : end + 1]
        try:
            obj = json.loads(snippet)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            # Repair trailing comma or truncated array cleanly if possible
            repaired = re.sub(r",\s*([}\]])", r"\1", snippet)
            try:
                obj = json.loads(repaired)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                pass
    raise ValueError(f"Could not parse JSON from local model: {raw[:260]}")


def _img_to_b64_jpeg(img: Image.Image, max_width: int = 960, quality: int = 86) -> str:
    w, h = img.size
    if w > max_width:
        nh = max(1, int(round(h * (max_width / float(w)))))
        img = img.resize((max_width, nh), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


async def _local_vlm_json(
    *,
    base_url: str,
    model: str,
    system_prompt: str,
    user_text: str,
    image: Image.Image | None = None,
    temperature: float = 0.25,
    max_tokens: int = 2400,
    allow_thinking: bool = False,
) -> dict[str, Any]:
    url = assert_loopback_url(base_url) + "/chat/completions"
    user_content: Any
    if image is not None:
        b64 = _img_to_b64_jpeg(image)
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
    }
    if not allow_thinking:
        payload["reasoning_effort"] = "none"

    async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=10.0)) as client:
        resp = await client.post(url, json=payload)
        if resp.status_code == 400 and "reasoning_effort" in payload:
            payload.pop("reasoning_effort", None)
            resp = await client.post(url, json=payload)
        if resp.status_code != 200:
            raise RuntimeError(f"Local LM Studio HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        raw = str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        return _extract_json(raw)


def _save_progression_sheet(
    panels: list[tuple[str, Image.Image]], out_path: Path
) -> None:
    if not panels:
        return
    pw, ph = 540, 270
    cols = min(2, len(panels))
    rows = (len(panels) + cols - 1) // cols
    pad = 16
    hdr = 28
    sheet = Image.new(
        "RGB",
        (cols * pw + (cols + 1) * pad, rows * (ph + hdr) + (rows + 1) * pad),
        (18, 22, 30),
    )
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("segoeui.ttf", 14)
    except Exception:
        font = ImageFont.load_default()

    for idx, (title, img) in enumerate(panels):
        r = idx // cols
        c = idx % cols
        x = pad + c * (pw + pad)
        y = pad + r * (ph + hdr + pad)
        draw.rectangle([x - 1, y - 1, x + pw + 1, y + hdr + ph + 1], outline=(70, 82, 104), width=1)
        draw.rectangle([x, y, x + pw, y + hdr], fill=(28, 34, 48))
        draw.text((x + 10, y + 6), title[:68], fill=(236, 242, 255), font=font)
        resized = img.resize((pw, ph), Image.Resampling.LANCZOS)
        sheet.paste(resized, (x, y + hdr))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="JPEG", quality=92)


async def critique_painting_local(
    *,
    base_url: str,
    model: str,
    subject: str,
    image: Image.Image,
) -> dict[str, Any]:
    """Strict 100% local Vision Critic evaluating a simulated MS Paint canvas."""
    sys_prompt = (
        "You are an exacting fine-art and illustration critic evaluating a digital MS Paint artwork.\n"
        "Be honest and strict: simple flat clip-art scores 40-58, decent shaded illustration scores 65-78, "
        "gallery-grade masterwork with rich lighting, accurate anatomy/proportions, depth, and fine details scores 85-96.\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "composition": 0-20,\n'
        '  "form_proportions": 0-20,\n'
        '  "shading_depth": 0-20,\n'
        '  "color_atmosphere": 0-20,\n'
        '  "detail_craft": 0-20,\n'
        '  "total_score": 0-100,\n'
        '  "strengths": ["..."],\n'
        '  "top_flaws": ["specific visual flaw 1", "specific visual flaw 2", "specific visual flaw 3"],\n'
        '  "concrete_fixes": ["exact stroke/shading/detail fix 1 with approximate canvas100 region", "fix 2", "fix 3"]\n'
        "}"
    )
    user_text = (
        f"SUBJECT GOAL: {subject}\n"
        "Inspect the attached canvas painting critically. Score each rubric (0..20) and list the 3 highest-impact "
        "visual flaws plus exact painterly fixes (in canvas100 x=0..100, y=0..100 coordinates) to elevate it toward a masterwork."
    )
    res = await _local_vlm_json(
        base_url=base_url,
        model=model,
        system_prompt=sys_prompt,
        user_text=user_text,
        image=image,
        temperature=0.1,
        max_tokens=700,
    )
    subs = [
        int(max(0, min(20, float(res.get(k, 10)))))
        for k in ("composition", "form_proportions", "shading_depth", "color_atmosphere", "detail_craft")
    ]
    total = sum(subs)
    res["composition"], res["form_proportions"], res["shading_depth"], res["color_atmosphere"], res["detail_craft"] = subs
    res["total_score"] = total
    return res


async def run_local_masterwork_simulation(
    *,
    base_url: str,
    model: str,
    subject: str,
    polish_rounds: int = 3,
    target_score: int = 86,
    output_dir: Path | None = None,
    width: int = 1200,
    height: int = 600,
    status_callback: Any | None = None,
) -> dict[str, Any]:
    """
    Pure-Local 4-Stage Layered Artist + Vision Critic Self-Refinement Simulator.
    Runs 100% on local LM Studio without hijacking the mouse; produces a masterwork
    `strokes` program ready to paint live into MS Paint via `draw_strokes`.
    """
    run_id = f"paint_{uuid.uuid4().hex[:8]}"
    out_root = output_dir or (Path("data/sim_reports/paint_sim") / run_id)
    out_root.mkdir(parents=True, exist_ok=True)

    t_start = time.perf_counter()
    all_strokes: list[dict[str, Any]] = []
    panels: list[tuple[str, Image.Image]] = []
    rounds_log: list[dict[str, Any]] = []

    async def _notify(msg: str) -> None:
        if status_callback:
            try:
                res = status_callback(msg)
                if hasattr(res, "__await__"):
                    await res
            except Exception:
                pass

    # ------------------------------------------------------------------
    # STAGE 1: Composition, Sky/Backdrop & Atmosphere
    # ------------------------------------------------------------------
    await _notify(f"Stage 1/4: Painting backdrop & atmosphere for '{subject[:48]}'...")
    s1_sys = (
        "You are a master digital illustrator painting STAGE 1 (Backdrop, Atmosphere & Ground) in MS Paint.\n"
        "Do NOT paint the main hero subject yet — paint ONLY the rich atmospheric backdrop (sky gradient, "
        "sun/moon glow, distant layered hills/mountains/cityscape, soft clouds, and ground/road/water surface "
        "with subtle horizon perspective).\n"
        f"{_PRIMITIVE_GUIDE}\n"
        'Return ONLY valid JSON: {"palette_note": "...", "strokes": [ ... 8 to 14 strokes ... ]}'
    )
    s1_res = await _local_vlm_json(
        base_url=base_url,
        model=model,
        system_prompt=s1_sys,
        user_text=(
            f"SUBJECT TO PAINT: {subject}\n"
            "Generate Stage 1 backdrop strokes (8-14 painterly strokes) filling the entire canvas (x=0..100, y=0..100) "
            "with dramatic lighting, depth, and clean open space in the foreground/midground for the hero subject."
        ),
        temperature=0.35,
        max_tokens=2200,
    )
    s1_strokes = [s for s in (s1_res.get("strokes") or []) if isinstance(s, dict)]
    all_strokes.extend(s1_strokes)
    img_s1, meta_s1 = render_strokes_offscreen(all_strokes, width=width, height=height)
    img_s1.save(out_root / "stage1_backdrop.png")
    panels.append((f"Stage 1: Backdrop ({len(s1_strokes)} strokes)", img_s1))

    # ------------------------------------------------------------------
    # STAGE 2: Hero Subject Silhouette, Anatomy & Core Forms
    # ------------------------------------------------------------------
    await _notify("Stage 2/4: Painting hero subject silhouette & layered forms...")
    s2_sys = (
        "You are a master digital illustrator painting STAGE 2 (Hero Subject Forms & Proportions) on top of the "
        "attached Stage 1 backdrop.\n"
        "Commit to ONE crisp, unmistakable camera angle (e.g., clean SIDE PROFILE facing right for vehicles/animals, "
        "or classic layered foreground/midground/background depth for landscapes — NEVER mix front and side views!).\n"
        "Paint the main subject large, crisp, and accurately proportioned (occupying ~55-68% of canvas width, "
        "grounded naturally with a soft translucent cast shadow underneath!).\n"
        "For vehicles: sculpted lower body, clear sloped cabin greenhouse + tinted side windows, distinct dark charcoal "
        "rubber tires + metallic silver rims + inner hubcaps, headlights on the FRONT right, taillights on the REAR left.\n"
        "For landscapes: jagged snow-capped mountain peaks with lit/shadowed facets, dark foreground pine silhouettes "
        "with tiered branches (NOT plain flat triangles!), and soft mirrored reflections on the water.\n"
        "Use smooth `bezier` / `rounded_rect` / `polygon(smooth=true)` / `circle` / `ellipse` shapes.\n"
        f"{_PRIMITIVE_GUIDE}\n"
        'Return ONLY valid JSON: {"form_plan": "...", "strokes": [ ... 16 to 26 strokes ... ]}'
    )
    s2_res = await _local_vlm_json(
        base_url=base_url,
        model=model,
        system_prompt=s2_sys,
        user_text=(
            f"SUBJECT TO PAINT: {subject}\n"
            "Look at the attached Stage 1 backdrop. Paint ONLY Stage 2 hero subject forms (14-24 clean layered strokes) "
            "placed naturally in the scene with strong recognizable silhouette and accurate proportions."
        ),
        image=img_s1,
        temperature=0.28,
        max_tokens=3000,
    )
    s2_strokes = [s for s in (s2_res.get("strokes") or []) if isinstance(s, dict)]
    all_strokes.extend(s2_strokes)
    img_s2, meta_s2 = render_strokes_offscreen(all_strokes, width=width, height=height)
    img_s2.save(out_root / "stage2_forms.png")
    panels.append((f"Stage 2: Hero Forms (+{len(s2_strokes)} strokes)", img_s2))

    # ------------------------------------------------------------------
    # STAGE 3: Lighting, Shadows, Specular Highlights & Fine Details
    # ------------------------------------------------------------------
    await _notify("Stage 3/4: Adding lighting, shadows, reflections & fine details...")
    s3_sys = (
        "You are a master digital illustrator painting STAGE 3 (Shading, Reflections, Glow & Fine Details) "
        "on top of the attached Stage 2 painting.\n"
        "Elevate this from flat vector art into a rich, luminous illustration by adding:\n"
        "- Translucent dark shadow bands (`opacity: 0.25..0.45`, `no_outline: true`) on lower/underside surfaces for 3D volume\n"
        "- Glossy specular highlight ribbons (`shading_band` / `bezier`, `opacity: 0.28..0.60`, `#fff7ee` / `#ffffff`) on upper edges & glass\n"
        "- Multi-layer light `glow` halos ONLY on actual light emitters (headlights r<=5, sun/moon r<=14, lamps — NEVER put white glow blobs on tires/wheels!)\n"
        "- Crisp fine craft details (`brush_size: 2..3.5`): wheel spokes & lug hubs, chrome trim, panel seams, grille slats, ripples, foliage accents.\n"
        "DO NOT cover up or redraw the whole subject — ONLY add shading, reflections, glow, and crisp detail strokes!\n"
        f"{_PRIMITIVE_GUIDE}\n"
        'Return ONLY valid JSON: {"lighting_plan": "...", "strokes": [ ... 14 to 24 strokes ... ]}'
    )
    s3_res = await _local_vlm_json(
        base_url=base_url,
        model=model,
        system_prompt=s3_sys,
        user_text=(
            f"SUBJECT TO PAINT: {subject}\n"
            "Inspect the attached Stage 2 canvas carefully. Add 14-24 shading, highlight, reflection, glow, "
            "and fine-detail strokes aligned precisely to the subject already on screen."
        ),
        image=img_s2,
        temperature=0.28,
        max_tokens=3000,
    )
    s3_strokes = [s for s in (s3_res.get("strokes") or []) if isinstance(s, dict)]
    all_strokes.extend(s3_strokes)
    best_strokes = list(all_strokes)
    best_img, best_meta = render_strokes_offscreen(best_strokes, width=width, height=height)
    best_img.save(out_root / "stage3_detailed.png")

    # Initial Vision Critic grading
    await _notify("Stage 4/4: Local Vision Critic grading Stage 3 painting...")
    best_critique = await critique_painting_local(
        base_url=base_url, model=model, subject=subject, image=best_img
    )
    best_score = int(best_critique["total_score"])
    panels.append((f"Stage 3: Detailed — Critic {best_score}/100", best_img))
    rounds_log.append(
        {
            "round": 0,
            "label": "stage3_initial",
            "score": best_score,
            "critique": best_critique,
            "stroke_count": len(best_strokes),
            "accepted": True,
        }
    )

    # ------------------------------------------------------------------
    # STAGE 4: Closed-Loop Vision-Critic Iterative Refinement Rounds
    # ------------------------------------------------------------------
    refine_sys = (
        "You are a master digital painter performing a targeted VISION-CRITIC POLISH PASS on the attached canvas.\n"
        "You are given the exact visual flaws and concrete fixes from the Art Director.\n"
        "Add ONLY 8 to 16 surgical corrective/polish strokes (shading, highlights, cleaner curves, missing details, "
        "better reflections, stronger contrast, or clean cover-up patches) that directly resolve the listed flaws.\n"
        "NEVER cover the whole canvas or duplicate already-correct parts.\n"
        f"{_PRIMITIVE_GUIDE}\n"
        'Return ONLY valid JSON: {"fixes_applied": "...", "strokes": [ ... 8 to 16 strokes ... ]}'
    )

    for rnd in range(1, max(0, int(polish_rounds)) + 1):
        if best_score >= target_score:
            break
        await _notify(f"Polish Round {rnd}/{polish_rounds} (current best: {best_score}/100)...")
        flaws_txt = "\n".join(f"- {f}" for f in (best_critique.get("top_flaws") or []))
        fixes_txt = "\n".join(f"- {f}" for f in (best_critique.get("concrete_fixes") or []))
        try:
            ref_res = await _local_vlm_json(
                base_url=base_url,
                model=model,
                system_prompt=refine_sys,
                user_text=(
                    f"SUBJECT: {subject}\n"
                    f"CURRENT CRITIC SCORE: {best_score}/100 "
                    f"(Comp={best_critique['composition']}, Form={best_critique['form_proportions']}, "
                    f"Shading={best_critique['shading_depth']}, Color={best_critique['color_atmosphere']}, "
                    f"Detail={best_critique['detail_craft']})\n\n"
                    f"TOP FLAWS TO FIX:\n{flaws_txt}\n\n"
                    f"CONCRETE FIXES:\n{fixes_txt}\n\n"
                    "Inspect the attached image and output 8-16 surgical polish strokes that fix these flaws."
                ),
                image=best_img,
                temperature=0.25,
                max_tokens=2400,
            )
            delta_strokes = [s for s in (ref_res.get("strokes") or []) if isinstance(s, dict)]
            if not delta_strokes:
                continue

            cand_strokes = best_strokes + delta_strokes
            cand_img, cand_meta = render_strokes_offscreen(cand_strokes, width=width, height=height)
            cand_img.save(out_root / f"round{rnd}_candidate.png")

            cand_critique = await critique_painting_local(
                base_url=base_url, model=model, subject=subject, image=cand_img
            )
            cand_score = int(cand_critique["total_score"])
            accepted = cand_score > best_score

            rounds_log.append(
                {
                    "round": rnd,
                    "label": f"polish_r{rnd}",
                    "score": cand_score,
                    "delta_strokes": len(delta_strokes),
                    "fixes_applied": str(ref_res.get("fixes_applied") or ""),
                    "critique": cand_critique,
                    "stroke_count": len(cand_strokes),
                    "accepted": accepted,
                }
            )
            if accepted:
                best_strokes = cand_strokes
                best_img = cand_img
                best_meta = cand_meta
                best_critique = cand_critique
                best_score = cand_score
                panels.append((f"Polish R{rnd}: KEPT — Critic {best_score}/100", best_img))
            else:
                panels.append((f"Polish R{rnd}: Reverted ({cand_score} < {best_score})", cand_img))
        except Exception as exc:
            rounds_log.append({"round": rnd, "error": str(exc), "accepted": False})

    # Save final winning artifacts
    final_png = out_root / "final_masterwork.png"
    best_img.save(final_png)
    prog_jpg = out_root / "progression.jpg"
    _save_progression_sheet(panels[-4:] if len(panels) > 4 else panels, prog_jpg)
    strokes_json = out_root / "masterwork_strokes.json"
    strokes_json.write_text(
        json.dumps(
            {
                "run_id": run_id,
                "subject": subject,
                "model": model,
                "best_score": best_score,
                "best_critique": best_critique,
                "stroke_count": len(best_strokes),
                "expanded_count": len(expand_painterly_strokes(best_strokes)),
                "strokes": best_strokes,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    elapsed_s = round(time.perf_counter() - t_start, 1)
    return {
        "ok": True,
        "run_id": run_id,
        "subject": subject,
        "model": model,
        "elapsed_s": elapsed_s,
        "initial_score": rounds_log[0]["score"] if rounds_log else 0,
        "best_score": best_score,
        "best_critique": best_critique,
        "stroke_count": len(best_strokes),
        "expanded_count": len(expand_painterly_strokes(best_strokes)),
        "meta": best_meta,
        "rounds": rounds_log,
        "final_image": str(final_png.resolve()),
        "progression_image": str(prog_jpg.resolve()),
        "strokes_file": str(strokes_json.resolve()),
        "strokes": best_strokes,
    }
