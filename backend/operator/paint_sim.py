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
- ASPECT RATIO NOTE: Canvas is 2:1 widescreen (1200x600). Circles stay truly round using `r` in % of HEIGHT, so a circle of radius `r` spans `cx ± r/2` in X and `cy ± r` in Y! Keep spoke lines strictly inside `dx = ±(rim_r * 0.48)`, `dy = ±(rim_r * 0.95)`, and keep headlights compact (`r = 2.2..3.0`, NEVER `r >= 6`).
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


class PaintSkillLibrary:
    """
    Persistent self-learning MS Paint art skill library (`data/paint_library/`).
    Saves verified high-scoring multi-stage painterly stroke compositions and
    artistic lessons so future local Paint prompts build on mastered techniques.
    """

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or Path("data/paint_library")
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

    def save_masterwork(
        self,
        *,
        skill_id: str,
        subject: str,
        score: int,
        strokes: list[dict[str, Any]],
        critique: dict[str, Any],
        image_path: str | None = None,
    ) -> dict[str, Any]:
        entries = self._load()
        sf = self.root / f"{skill_id}.json"
        sf.write_text(json.dumps({"subject": subject, "score": score, "strokes": strokes}, indent=2), encoding="utf-8")
        tags = list(dict.fromkeys(re.findall(r"[a-z]{3,}", subject.lower())))[:12]
        rec = {
            "id": skill_id,
            "subject": subject,
            "tags": tags,
            "score": int(score),
            "stroke_count": len(strokes),
            "strokes_path": str(sf.resolve()),
            "image_path": image_path,
            "strengths": (critique.get("strengths") or [])[:4],
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        replaced = False
        for i, e in enumerate(entries):
            if e.get("id") == skill_id:
                if int(score) >= int(e.get("score", 0)):
                    entries[i] = rec
                replaced = True
                break
        if not replaced:
            entries.append(rec)
        entries.sort(key=lambda x: -int(x.get("score", 0)))
        self._save(entries)
        return rec

    def retrieve_relevant(self, subject: str, top_k: int = 1) -> list[dict[str, Any]]:
        entries = self._load()
        if not entries:
            return []
        q = set(re.findall(r"[a-z]{3,}", subject.lower()))
        scored = []
        for e in entries:
            bag = set(e.get("tags") or []) | set(re.findall(r"[a-z]{3,}", str(e.get("subject", "")).lower()))
            rank = len(q & bag) * 10.0 + float(e.get("score", 0)) / 10.0
            scored.append((rank, e))
        scored.sort(key=lambda x: x[0], reverse=True)
        out: list[dict[str, Any]] = []
        for _, e in scored[:top_k]:
            p = Path(e.get("strokes_path") or "")
            sample = []
            if p.exists():
                try:
                    sample = (json.loads(p.read_text(encoding="utf-8")).get("strokes") or [])[:18]
                except Exception:
                    pass
            out.append({**e, "sample_strokes": sample})
        return out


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
    artist_is_vision: bool = True,
    critic_base_url: str | None = None,
    critic_model: str | None = None,
    lmstudio_client: Any | None = None,
) -> dict[str, Any]:
    """
    Pure-Local 4-Stage Layered Artist + Vision Critic Self-Refinement Simulator.
    Supports both single-model VLM mode (Gemma 4 12B) and Dual-Model Pro mode
    (Qwen3-Coder-30B Artist at ~415 MB RAM + Gemma 4 12B Vision Critic) with
    persistent PaintSkillLibrary learning.
    """
    run_id = f"paint_{uuid.uuid4().hex[:8]}"
    out_root = output_dir or (Path("data/sim_reports/paint_sim") / run_id)
    out_root.mkdir(parents=True, exist_ok=True)
    paint_lib = PaintSkillLibrary()
    refs = paint_lib.retrieve_relevant(subject, top_k=1)
    ref_hint = ""
    if refs:
        rf = refs[0]
        ref_hint = (
            f"\nLEARNED MASTERED REFERENCE ({rf['subject']}, Score {rf['score']}/100):\n"
            f"Strengths: {rf.get('strengths')}\n"
            f"Example geometry patterns: {json.dumps(rf.get('sample_strokes', [])[:8])[:1200]}\n"
        )

    t_start = time.perf_counter()
    all_strokes: list[dict[str, Any]] = []
    panels: list[tuple[str, Image.Image]] = []
    rounds_log: list[dict[str, Any]] = []

    c_url = critic_base_url or base_url
    c_model = critic_model or model
    dual_swap = (lmstudio_client is not None) and (c_model != model)

    async def _use_artist() -> tuple[str, str]:
        if dual_swap:
            return await lmstudio_client.ensure_chat_model(model, context_length=8192)
        return base_url, model

    async def _use_critic() -> tuple[str, str]:
        if dual_swap:
            return await lmstudio_client.ensure_chat_model(c_model, context_length=8192)
        return c_url, c_model

    async def _notify(msg: str) -> None:
        if status_callback:
            try:
                res = status_callback(msg)
                if hasattr(res, "__await__"):
                    await res
            except Exception:
                pass

    a_url, a_model = await _use_artist()

    # ------------------------------------------------------------------
    # STAGE 1: Composition, Sky/Backdrop & Full Ground Coverage (0..100%)
    # ------------------------------------------------------------------
    await _notify(f"Stage 1/4: Painting backdrop & atmosphere for '{subject[:48]}'...")
    s1_sys = (
        "You are a master digital illustrator painting STAGE 1 (Backdrop, Atmosphere & Ground) in MS Paint.\n"
        "CRITICAL: Cover 100% of the canvas (y=0..100, x=0..100) — NEVER leave raw white background gaps at the bottom!\n"
        "Paint ONLY the atmospheric backdrop: rich sky `gradient_rect` (y=0..62), subtle glowing sun/moon `glow` (r<=15), "
        "layered distant mountain/mesa/horizon silhouettes (`polygon`, `no_outline: true`), soft dusk clouds, AND a full "
        "ground/highway/lake surface (`gradient_rect` y=62..100 with road edge/perspective markings or water reflections).\n"
        f"{_PRIMITIVE_GUIDE}{ref_hint}\n"
        'Return ONLY valid JSON: {"palette_note": "...", "horizon_y": 62, "strokes": [ ... 10 to 16 strokes ... ]}'
    )
    s1_res = await _local_vlm_json(
        base_url=a_url,
        model=a_model,
        system_prompt=s1_sys,
        user_text=(
            f"SUBJECT TO PAINT: {subject}\n"
            "Generate Stage 1 backdrop strokes (10-16 painterly strokes) covering y=0..100 completely "
            "with dramatic sunset/twilight lighting, crisp horizon at y≈60..64, and a clean dark foreground surface y=62..100."
        ),
        temperature=0.32,
        max_tokens=2400,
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
        "You are a master digital illustrator painting STAGE 2 (Hero Subject Forms & Proportions).\n"
        "Commit to ONE unmistakable camera angle (for vehicles: clean SIDE PROFILE facing RIGHT!).\n"
        "For cars/vehicles — USE AUTHENTIC AUTOMOTIVE PROPORTIONS (NOT a flat cigar or rectangle!):\n"
        "- Soft dark cast shadow ellipse under car at y=80..85 (`opacity: 0.45`, `no_outline: true`)\n"
        "- Sculpted lower body (`bezier` closed=true, x=18..82, y=54..73) with curved front nose, rear deck, and raised fender arches\n"
        "- Distinct tall cabin greenhouse/roofline (`bezier` closed=true, x=32..68, y=38..56) with raked windshield on right and fastback rear pillar on left!\n"
        "- Dark blue-tinted side windows (`polygon`/`bezier`, x=36..64, y=42..54) separated by a crisp B-pillar post!\n"
        "- Front & rear chrome bumpers (`rounded_rect`), recessed dark wheel wells, and TWO perfectly round dark charcoal rubber tires (`circle`, r=10.5 at cx=31,cy=73 and cx=69,cy=73), each with bright silver alloy rim (`r=6.5`), dark inner barrel (`r=4.8`), and chrome center hubcap (`r=2.0`)!\n"
        "- Distinct headlight housing on RIGHT front nose (x≈81, y≈60) and ruby taillight on LEFT rear (x≈19, y≈60).\n"
        f"{_PRIMITIVE_GUIDE}\n"
        'Return ONLY valid JSON: {"form_plan": "...", "strokes": [ ... 18 to 28 strokes ... ]}'
    )
    s1_summary = json.dumps(s1_strokes[:6])[:900]
    s2_res = await _local_vlm_json(
        base_url=a_url,
        model=a_model,
        system_prompt=s2_sys,
        user_text=(
            f"SUBJECT TO PAINT: {subject}\n"
            f"STAGE 1 BACKDROP SUMMARY: horizon_y={s1_res.get('horizon_y', 62)}, palette={s1_res.get('palette_note', '')}, sample={s1_summary}\n"
            "Paint ONLY Stage 2 hero subject forms (18-28 precise layered strokes) grounded cleanly on the road/surface "
            "with strong 3-box/fastback silhouette, distinct roofline + windows, and crisp wheels."
        ),
        image=img_s1 if artist_is_vision else None,
        temperature=0.22,
        max_tokens=3400,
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
        "You are a master digital illustrator painting STAGE 3 (Shading, Reflections, Glow & Fine Details).\n"
        "Elevate Stage 2 into a luminous, gallery-grade illustration by adding:\n"
        "- Deep lower-body contour shadow (`shading_band`, `#3a040a`, `opacity: 0.38`, `no_outline: true`) along the lower door rocker panel\n"
        "- Crisp glossy sunset specular highlight ribbons (`shading_band` / `bezier`, `#ffe8d6` / `#ffffff`, `opacity: 0.42..0.65`) along the upper fender shoulder, hood crest, and roofline!\n"
        "- Diagonal sky-reflection glints across the side windows (`polygon`/`line`, `#ffd4a3`, `opacity: 0.35`, `no_outline: true`)\n"
        "- 5 to 6 crisp radial chrome wheel spokes (`line`, `#e8eef5`, `brush_size: 2.2`) inside BOTH rims + lug nut center dot!\n"
        "- Door shut-lines, chrome door handle, side mirror, subtle racing stripe or chrome side spear, and a tight forward-casting headlight beam cone (`polygon` `#fff0a8` `opacity: 0.20`, `no_outline: true`) + compact headlight `glow` (`r=4.5` ONLY on headlight, NEVER on wheels!) + soft red taillight `glow` (`r=3.5`).\n"
        "DO NOT redraw or cover up the car body or wheels — ONLY add shading, speculars, spokes, trim, and light!\n"
        f"{_PRIMITIVE_GUIDE}\n"
        'Return ONLY valid JSON: {"lighting_plan": "...", "strokes": [ ... 16 to 26 strokes ... ]}'
    )
    s2_coords = json.dumps(s2_strokes)[:2800]
    s3_res = await _local_vlm_json(
        base_url=a_url,
        model=a_model,
        system_prompt=s3_sys,
        user_text=(
            f"SUBJECT TO PAINT: {subject}\n"
            f"STAGE 2 HERO STROKES ALREADY ON CANVAS:\n{s2_coords}\n\n"
            "Add 16-26 shading, specular reflection, wheel spoke, chrome trim, and volumetric headlight/taillight strokes "
            "aligned EXACTLY to the Stage 2 coordinates above."
        ),
        image=img_s2 if artist_is_vision else None,
        temperature=0.22,
        max_tokens=3200,
    )
    s3_strokes = [s for s in (s3_res.get("strokes") or []) if isinstance(s, dict)]
    all_strokes.extend(s3_strokes)
    best_strokes = list(all_strokes)
    best_img, best_meta = render_strokes_offscreen(best_strokes, width=width, height=height)
    best_img.save(out_root / "stage3_detailed.png")

    # Initial Vision Critic grading
    await _notify("Stage 4/4: Local Vision Critic grading Stage 3 painting...")
    cr_url, cr_model = await _use_critic()
    best_critique = await critique_painting_local(
        base_url=cr_url, model=cr_model, subject=subject, image=best_img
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
        "You are a master digital painter performing a targeted VISION-CRITIC POLISH PASS.\n"
        "You are given the exact visual flaws and concrete fixes from the Art Director.\n"
        "Add ONLY 8 to 16 surgical corrective/polish strokes (shading, highlights, spokes, cleaner window glints, "
        "trim, road reflections, or stronger tonal contrast) that directly resolve the listed flaws.\n"
        "NEVER cover the car with big solid boxes or duplicate already-correct wheels/bodies.\n"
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
            a_url, a_model = await _use_artist()
            ref_res = await _local_vlm_json(
                base_url=a_url,
                model=a_model,
                system_prompt=refine_sys,
                user_text=(
                    f"SUBJECT: {subject}\n"
                    f"CURRENT CRITIC SCORE: {best_score}/100 "
                    f"(Comp={best_critique['composition']}, Form={best_critique['form_proportions']}, "
                    f"Shading={best_critique['shading_depth']}, Color={best_critique['color_atmosphere']}, "
                    f"Detail={best_critique['detail_craft']})\n\n"
                    f"TOP FLAWS TO FIX:\n{flaws_txt}\n\n"
                    f"CONCRETE FIXES:\n{fixes_txt}\n\n"
                    f"HERO COORDINATE SUMMARY:\n{json.dumps(s2_strokes[:14])[:1800]}\n\n"
                    "Output 8-16 surgical polish strokes that fix these flaws cleanly."
                ),
                image=best_img if artist_is_vision else None,
                temperature=0.22,
                max_tokens=2400,
            )
            delta_strokes = [s for s in (ref_res.get("strokes") or []) if isinstance(s, dict)]
            if not delta_strokes:
                continue

            cand_strokes = best_strokes + delta_strokes
            cand_img, cand_meta = render_strokes_offscreen(cand_strokes, width=width, height=height)
            cand_img.save(out_root / f"round{rnd}_candidate.png")

            cr_url, cr_model = await _use_critic()
            cand_critique = await critique_painting_local(
                base_url=cr_url, model=cr_model, subject=subject, image=cand_img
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
                panels.append((f"Polish R{rnd}: Reverted ({cand_score} <= {best_score})", cand_img))
        except Exception as exc:
            rounds_log.append({"round": rnd, "error": str(exc), "accepted": False})

    # Save final winning artifacts + persist to PaintSkillLibrary if strong
    final_png = out_root / "final_masterwork.png"
    best_img.save(final_png)
    prog_jpg = out_root / "progression.jpg"
    _save_progression_sheet(panels[-4:] if len(panels) > 4 else panels, prog_jpg)
    if best_score >= 65:
        paint_lib.save_masterwork(
            skill_id=run_id,
            subject=subject,
            score=best_score,
            strokes=best_strokes,
            critique=best_critique,
            image_path=str(final_png.resolve()),
        )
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
