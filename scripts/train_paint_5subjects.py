from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import assert_loopback_url
from backend.llm.lmstudio import LMStudioClient
from backend.operator.paint_sim import PaintSkillLibrary, critique_painting_local
from backend.operator.painter import execute_painter_script, render_strokes_offscreen

# Each entry: (slug, clean_critic_subject, scoped_artist_dsl_brief)
SUBJECTS: list[tuple[str, str, str]] = [
    (
        "sunset_crimson_coupe",
        "Gallery-grade side-profile digital painting of a glossy crimson 1960s vintage fastback sports coupe facing right on a twilight desert highway at sunset, with a rich purple-to-amber sky, glowing golden low sun, distant snow-dusted purple desert mountains in warm atmospheric haze, dark asphalt highway with dashed golden lane markings, chrome bumpers and spoked wheels, ruby taillight glow, and a warm volumetric golden headlight beam projecting onto the dark road ahead.",
        "ALLOWED SPECIAL HELPERS FOR THIS SCENE (do NOT call cottage, torii_gate, rocket_ship, pine_forest_bank, foliage_cluster, reflect_region, or ocean_surf):\n"
        "- `p.sky_gradient('#181136', '#9a3d68', '#ff9d56', y_start=0, y_end=64)`\n"
        "- `p.stars(count=45, y_max=44, color='#fff5e6', seed=7)`\n"
        "- `p.sun(82, 16, r=7.8, color='#ffd86e', glow_r=28, opacity=0.62)` + subtle `p.sunbeams(82, 16, count=5, opacity=0.14)`\n"
        "- `p.cloud(...)` (2-3 soft backlit twilight clouds)\n"
        "- `p.mountain(...)` (2-3 layered purple-plum desert mountain ridges receding into horizon mist, snow_ratio=0.14..0.22, followed by `p.mist_band(44, 64, color='#e69682', opacity=0.34)` for rich atmospheric depth haze!)\n"
        "- `p.mist_band(54, 65, color='#ffbe96', opacity=0.34)`\n"
        "- `p.desert_highway(y_horizon=62, y_bottom=100, lane_y=85)` (MUST BE CALLED BEFORE `fastback_body`!)\n"
        "- `p.fastback_body(16, 80, 74)` (sculpted glossy crimson fastback coupe ON TOP of highway!)\n"
        "- `p.light_beam(78.5, 62.5, 100, 75, width_start=2.8, width_end=26.0, color='#ffe494', opacity=0.52)`\n",
    ),
    (
        "alpine_sunset_lake",
        "Breathtaking golden-hour alpine landscape painting featuring dramatic snow-capped granite mountain peaks rising under a silky indigo-to-peach-gold sunset sky with glowing low sun and soft sunlit clouds, misty atmospheric valley haze, organic pine forests framing the left and right shorelines with boulders, and a tranquil alpine lake reflecting the sunset sky, peaks, and pines with shimmering golden water ripples.",
        "ALLOWED SPECIAL HELPERS FOR THIS SCENE (do NOT call cottage, fastback_body, rocket_ship, torii_gate, foliage_cluster, or ocean_surf):\n"
        "- `p.sky_gradient('#10193d', '#8c446e', '#ffb36b', y_start=0, y_end=64)`\n"
        "- `p.sun(63, 26, r=7.6, color='#ffd873', glow_r=28, opacity=0.62)` + subtle `p.sunbeams(63, 26, count=5, opacity=0.15)` + `p.birds(38, 17, count=5)`\n"
        "- `p.cloud(...)` (3 soft volumetric sunset clouds)\n"
        "- `p.mountain(...)` (2 subtle distant hazy lavender background peaks + 3 overlapping towering craggy foreground peaks across x=-4..106 with y_peak=13..20, snow_ratio=0.34..0.38, light_from='right', sunlit_colors=['#d9937e','#6e4964']! Keep the golden sun visible in the saddle between peaks!)\n"
        "- `p.mist_band(52, 64, color='#ffd4b2', opacity=0.34)`\n"
        "- `p.pine_forest_bank(0, 27, y_base=62.5, count=14, h_min=8, h_max=19, seed=17)` and `p.pine_forest_bank(73, 100, y_base=62.5, count=14, h_min=8, h_max=19, seed=29)`\n"
        "- `p.ground_gradient('#14284a', '#081224', y_start=62, y_end=100)`\n"
        "- `p.reflect_region(62, 100, opacity=0.78, tint_color='#0e203d', ripple_amp=5.8)`\n"
        "- `p.water_ripples(63, 62, 100, color='#ffd885', opacity=0.78)`\n"
        "- `p.wooden_pier(0, 22, y=84)` + `p.foreground_cove('alpine')` (rustic lakeside pier, moored rowboat, mossy foreground boulders & swaying reeds for dramatic 3-plane depth!)\n",
    ),
    (
        "coastal_lighthouse_night",
        "Dramatic moonlit coastal seascape painting with a deep starry midnight-indigo sky, luminous crescent moon and drifting night clouds, a craggy 3D basalt headland cliff on the left crowned by a cozy lit keeper cottage and a tall red-and-white striped stone lighthouse with iron gallery balcony and glowing golden lantern room projecting a wide volumetric spotlight beam across the night sky, crashing whitewater surf at the cliff base, and a deep navy ocean with rippled moonlight and lighthouse reflections.",
        "ALLOWED SPECIAL HELPERS FOR THIS SCENE (do NOT call fastback_body, rocket_ship, torii_gate, mountain, or foliage_cluster):\n"
        "- `p.sky_gradient('#050a1e', '#10214a', '#213a6b', y_start=0, y_end=66)`\n"
        "- `p.stars(count=75, y_max=52, color='#eef5ff', seed=9)`\n"
        "- `p.crescent_moon(84, 15, r=6.2, moon_color='#fff7d6', glow_r=22)`\n"
        "- `p.cloud(...)` (2 subtle dark-blue moonlit clouds on the right half y=10..24, NEVER blocking the lighthouse lantern!)\n"
        "- `p.ground_gradient('#0e1f40', '#050c1c', y_start=64, y_end=100)`\n"
        "- `p.rocky_cliff([(0, 82), (0, 45), (9, 42), (18, 46), (29, 50), (41, 65), (36, 82)], light_from='right')`\n"
        "- `p.cottage(4, 39, w=10.5, h=8.0)`\n"
        "- `p.pine_forest_bank(0, 16, y_base=48.5, count=6, h_min=5, h_max=9, seed=41)`\n"
        "- `p.tapered_tower(cx=23, y_top=15, y_bottom=52, w_top=4.6, w_bottom=9.8, stripes=5, colors=['#c81d25','#f2f0eb'], lit_side='right', gallery=True, lantern_glow=True)`\n"
        "- `p.distant_ship(72, 64, scale=1.05)` (moonlit silhouetted schooner with warm cabin lantern on the horizon!)\n"
        "- `p.light_beam(24.5, 11.5, 99, 6, width_start=3.6, width_end=38.0, color='#ffe89c', opacity=0.58)`\n"
        "- `p.reflect_region(64, 100, opacity=0.76, tint_color='#09152e', ripple_amp=6.0)`\n"
        "- `p.water_ripples(84, 64, 100, color='#d6e6ff', opacity=0.80)`\n"
        "- `p.ocean_surf(0, 46, y_base=66.5, count=18, seed=23)` + `p.foreground_cove('coastal')` (dramatic silhouetted foreground sea-stack & crashing surf in lower right for 3-plane depth!)\n",
    ),
    (
        "retro_rocket_launch",
        "Dramatic retro-futuristic sci-fi painting of a gleaming silver-and-crimson tapered rocket ship lifting off vertically from a twilight alien planet launchpad, under a deep space indigo-to-violet-to-amber starry sky with a huge luminous ringed gas giant planet on the upper left, rugged distant alien mesas, a tall steel lattice gantry tower with umbilical arms on the left, concrete launchpad deck with glowing blast trench and floodlights, roaring incandescent exhaust flame plume, and dramatic backlit billowing volumetric smoke clouds rolling across the launchpad.",
        "ALLOWED SPECIAL HELPERS FOR THIS SCENE (do NOT call fastback_body, cottage, torii_gate, pine_forest_bank, pine_tree, foliage_cluster, reflect_region, or ocean_surf!):\n"
        "- `p.sky_gradient('#0a0b26', '#3d1e5a', '#c95e42', y_start=0, y_end=72)`\n"
        "- `p.stars(count=70, y_max=50, color='#f2f5ff', seed=12)`\n"
        "- `p.ringed_planet(18, 22, r=14, tilt_deg=-18)`\n"
        "- `p.mountain(...)` (3-4 dark rugged alien horizon mesas across x=-4..104 with y_peak=52..58, y_base=72, snow_ratio=0.0, sunlit_colors=['#784664','#3a2447'], shadow_colors=['#231838','#120d21']!)\n"
        "- `p.mist_band(60, 73, color='#d4725a', opacity=0.26)`\n"
        "- `p.launchpad_deck(y_top=70, cx_blast=55)`\n"
        "- `p.lattice_tower(29, 14, 72, width=7.5, bays=8, arm_to_x=48)`\n"
        "- `p.rocket_ship(cx=55, y_top=9, y_bottom=58, w=11.5, flame_len=24)`\n"
        "- `p.smoke_plume(55, 78, w=72, h=28, colors=['#fff0ba','#eb945e','#34294a'], opacity=0.96, seed=77)` + `p.sparks(55, 76, w=62, h=30, count=44)` (MUST CALL BOTH LAST for dramatic 3D billowing exhaust smoke + flying hot embers!)\n",
    ),
    (
        "japanese_torii_autumn",
        "Serene dusk Japanese ukiyo-e inspired digital painting featuring a silky twilight indigo-rose-amber sky with drifting pastel clouds, an iconic sweeping snow-capped Mount Fuji rising cleanly above misty foothills at the horizon, a majestic vermilion-red Torii gate with curved upturned dark cap, gold nameplate plaque, and glowing hanging lanterns standing centered in a tranquil twilight lake with rippled reflections and shimmering water highlights, framed gracefully in the top-left and top-right corners by gnarled autumn maple branches and crimson-gold leaves.",
        "ALLOWED SPECIAL HELPERS FOR THIS SCENE (do NOT call pine_tree, pine_forest_bank, ocean_surf, fastback_body, cottage, or rocket_ship!):\n"
        "- `p.sky_gradient('#131942', '#8f4672', '#ffb076', y_start=0, y_end=64)`\n"
        "- `p.glow(50, 52, r=32, color='#ffb87a', core_color='#fff2d6', opacity=0.35)` (soft warm horizon glow behind Fuji — NO bright yellow disk stuck inside the maple leaves!)\n"
        "- `p.cloud(...)` (2-3 soft pastel rose-gold twilight clouds)\n"
        "- `p.mountain(10, 50, 90, y_peak=20, y_base=62, profile='volcano', snow_ratio=0.36, light_from='right', sunlit_colors=['#7c5678','#423154'], shadow_colors=['#2c264a','#181833'])`\n"
        "- `p.mist_band(53, 65, color='#ffccb0', opacity=0.36)`\n"
        "- `p.ground_gradient('#162445', '#0a1224', y_start=62, y_end=100)`\n"
        "- `p.torii_gate(cx=50, y_top=24, y_bottom=72, width=42, lantern_glow=True)`\n"
        "- `p.reflect_region(62, 100, opacity=0.78, tint_color='#0f1e3a', ripple_amp=5.2)`\n"
        "- `p.water_ripples(50, 62, 100, color='#ffd890', opacity=0.72)`\n"
        "- `p.floating_lanterns([(26, 80), (36, 88), (67, 85), (79, 77), (54, 92)])` (warm glowing river lanterns floating on the twilight lake!)\n"
        "- `p.foreground_cove('japanese')` + `p.stone_lantern(11, 84, scale=1.05)` (mossy foreground shore boulders, reeds, and glowing Japanese stone ishidoro shrine lantern for 3-plane depth!)\n"
        "- `p.birds(32, 20, count=4)` (delicate silhouetted birds gliding in the twilight distance)\n"
        "- `p.foliage_cluster(9, 11, rx=16, ry=11, count=72, seed=101)` and `p.foliage_cluster(91, 12, rx=16, ry=11, count=72, seed=202)` (CALL ONLY ONCE PER CORNER — do NOT loop foliage_cluster in a circle!) + 8 delicate individual drifting crimson/gold petal diamonds!\n",
    ),
]

_PAINTER_DSL_SYSTEM = """You are a world-class digital illustrator who paints gallery-grade masterworks using Python and the `PenelopePainter` object `p` (already provided in scope — DO NOT import anything!).

CANVAS & COORDINATES (`canvas100`):
- x: 0 (left) -> 100 (right), y: 0 (top) -> 100 (bottom). Aspect ratio is 2:1 widescreen (1200x600).
- CRITICAL COVERAGE RULE: ALWAYS start with `p.sky_gradient(..., y_start=0, y_end=horizon+2)` AND `p.ground_gradient(...)` (or `p.desert_highway` / `p.launchpad_deck`) covering `horizon..100` so 100% of the canvas has ZERO white gaps!
- STRICT BACK-TO-FRONT PAINTER'S ORDER:
    1. `sky_gradient` -> stars / sun / moon / ringed_planet -> soft volumetric clouds
    2. Distant background mountains/mesas -> `mist_band` for atmospheric depth
    3. Ground / water / highway / launchpad surface
    4. Midground & hero structures (cliff, cottage, lighthouse, Torii gate, pine forest banks, gantry, rocket)
    5. WATER SCENES ONLY: `p.reflect_region(horizon, 100, ...)` AFTER painting everything above the horizon, THEN `p.water_ripples(...)`, `p.ocean_surf(...)`, and subtle `p.mist_band(...)` ON TOP!
    6. Foreground overlays ON TOP: hero car (`fastback_body`), volumetric `light_beam`, `smoke_plume`, and (ONLY when requested!) top-corner `foliage_cluster` + drifting petals!
- Available globals: `p`, `math`, `sin`, `cos`, `pi`, `radians`, `sqrt`, `random`, `range`, `len`, `min`, `max`, `abs`, `round`, `int`, `float`, `enumerate`, `zip`.
- Basic primitives always available: `p.polygon`, `p.triangle`, `p.bezier`, `p.rect`, `p.rounded_rect`, `p.circle`, `p.ellipse`, `p.arc`, `p.line`, `p.ribbon`, `p.glow`.
- Exact signatures for common helpers:
  - `p.cloud(cx, cy, w=24, h=6, top_color="#ffe0bd", bottom_color="#5d3f68", opacity=0.58)`
  - `p.mountain(x_left, x_peak, x_right, y_peak, y_base=62, sunlit_colors=["#b0727a","#5f4061"], shadow_colors=["#242448","#10142b"], snow_ratio=0.36, light_from="right", seed=11, profile="alpine")`

STRICT DISCIPLINE:
- ONLY use the domain helpers explicitly listed in `ALLOWED SPECIAL HELPERS FOR THIS SCENE` + basic primitives! NEVER add unrelated objects (no cars in space, no pine trees blocking Mount Fuji, no cottages in the desert!).
- ZERO ARTIFACTS: NEVER draw crude translucent white/yellow rectangles or flat bokeh circles over the car windshield, clouds, or water! For lighting & atmosphere, use ONLY `p.glow(...)`, `p.light_beam(...)`, `p.sunbeams(...)`, `p.mist_band(...)`, `p.ribbon(..., softness=0.2)`, `p.sparks(...)`, `p.birds(...)`, `p.distant_ship(...)`, and `p.floating_lanterns(...)`!
- Return ONLY clean executable Python code (35-65 lines, using loops for repeated details) — NO intro prose, NO `import` statements!
"""


def _strip_code(raw: str) -> str:
    txt = re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()
    m = re.search(r"```(?:python|py)?\s*(.*?)```", txt, flags=re.S | re.I)
    if m:
        txt = m.group(1).strip()
    cleaned: list[str] = []
    started = False
    for ln in txt.splitlines():
        s = ln.strip()
        if re.match(r"^(import|from)\s+", s):
            continue
        # Drop stray conversational intro lines before first real Python line
        if not started:
            if not s:
                continue
            if s.startswith(("#", "p.", "for ", "while ", "if ", "def ")) or re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*\s*=", s):
                started = True
            else:
                continue
        cleaned.append(ln)
    code = "\n".join(cleaned).strip()
    # If truncated on the final line, peel back incomplete trailing lines so valid strokes survive
    lines = code.splitlines()
    while lines:
        cand = "\n".join(lines).strip()
        try:
            compile(cand, "<penelope_painter>", "exec")
            return cand
        except SyntaxError:
            lines.pop()
    return code


async def _call_coder(base_url: str, model: str, user_prompt: str, temperature: float = 0.22) -> str:
    url = assert_loopback_url(base_url) + "/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": _PAINTER_DSL_SYSTEM},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": 4000,
        "stream": False,
        "reasoning_effort": "none",
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=10.0)) as client:
        resp = await client.post(url, json=payload)
        if resp.status_code == 400:
            payload.pop("reasoning_effort", None)
            resp = await client.post(url, json=payload)
        if resp.status_code != 200:
            raise RuntimeError(f"Coder HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        return _strip_code(str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""))


def save_gallery_sheet(items: list[tuple[str, Image.Image]], out_path: Path) -> None:
    if not items:
        return
    pw, ph = 580, 290
    cols = 2
    rows = (len(items) + 1) // 2
    pad = 16
    hdr = 30
    sheet = Image.new("RGB", (cols * pw + (cols + 1) * pad, rows * (ph + hdr) + (rows + 1) * pad), (15, 18, 26))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("segoeui.ttf", 14)
    except Exception:
        font = ImageFont.load_default()
    for idx, (label, img) in enumerate(items):
        r, c = divmod(idx, cols)
        x = pad + c * (pw + pad)
        y = pad + r * (ph + hdr + pad)
        draw.rectangle([x - 1, y - 1, x + pw + 1, y + hdr + ph + 1], outline=(76, 90, 118), width=1)
        draw.rectangle([x, y, x + pw, y + hdr], fill=(24, 30, 44))
        draw.text((x + 10, y + 6), label[:74], fill=(238, 244, 255), font=font)
        sheet.paste(img.resize((pw, ph), Image.Resampling.LANCZOS), (x, y + hdr))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="JPEG", quality=92)


async def generate_dsl_painting(
    base_url: str,
    model: str,
    slug: str,
    subject: str,
    artist_brief: str,
    out_dir: Path,
    *,
    prior_code: str = "",
    critique: dict[str, Any] | None = None,
    tag: str = "r1",
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()

    if prior_code and critique:
        flaws = "\n".join(f"- {f}" for f in (critique.get("top_flaws") or []))
        fixes = "\n".join(f"- {f}" for f in (critique.get("concrete_fixes") or []))
        prompt = (
            f"SUBJECT TO PAINT: {subject}\n\n"
            f"{artist_brief}\n\n"
            f"CURRENT VISION CRITIC SCORE: {critique.get('total_score')}/100 "
            f"(Comp={critique.get('composition')}/20, Form={critique.get('form_proportions')}/20, "
            f"Shading={critique.get('shading_depth')}/20, Color={critique.get('color_atmosphere')}/20, "
            f"Detail={critique.get('detail_craft')}/20)\n\n"
            f"TOP VISUAL FLAWS IDENTIFIED:\n{flaws}\n\n"
            f"CONCRETE FIXES TO ELEVATE THIS TO 90+/100:\n{fixes}\n\n"
            f"YOUR PREVIOUS PYTHON PAINTER SCRIPT:\n```python\n{prior_code}\n```\n\n"
            "Rewrite and upgrade the Python painter script (40-70 lines) to fix EVERY flaw above, "
            "deepen 3D lighting/shading/atmospheric haze, refine reflections & highlights, and add rich craft detail. "
            "ONLY use the allowed helpers for this scene + basic primitives. Return ONLY valid Python code."
        )
    else:
        prompt = (
            f"SUBJECT TO PAINT:\n{subject}\n\n"
            f"{artist_brief}\n\n"
            "Write a CONCISE, clean 35-65 line Python `PenelopePainter` script using `p` (use loops for repeated "
            "elements like stars, boulders, or drifting petals). Create a breathtaking, gallery-grade illustration "
            "with rich atmospheric depth, dramatic 3D lighting, overlapping layered terrain, reflections/shadows, "
            "and crisp fine detail. Return ONLY valid Python code."
        )

    last_err = ""
    code = ""
    strokes: list[dict[str, Any]] = []
    for attempt in range(3):
        p_use = prompt if attempt == 0 else (
            f"{prompt}\n\nPREVIOUS CODE FAILED WITH PYTHON ERROR:\n{last_err}\n"
            f"Previous code:\n```python\n{code}\n```\nFix the Python error and return ONLY clean runnable Python code."
        )
        code = await _call_coder(base_url, model, p_use, temperature=0.20 if attempt == 0 else 0.12)
        try:
            strokes = execute_painter_script(code)
            break
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            print(f"    [retry {attempt + 1}] {slug} DSL error: {last_err}", flush=True)

    if not strokes:
        raise RuntimeError(f"{slug} failed to produce valid strokes: {last_err}")

    img, meta = render_strokes_offscreen(strokes, width=1200, height=600)
    png_path = out_dir / f"{slug}_{tag}.png"
    py_path = out_dir / f"{slug}_{tag}.py"
    img.save(png_path)
    py_path.write_text(code, encoding="utf-8")
    return {
        "slug": slug,
        "subject": subject,
        "code": code,
        "strokes": strokes,
        "png_path": str(png_path.resolve()),
        "py_path": str(py_path.resolve()),
        "meta": meta,
        "gen_s": round(time.perf_counter() - t0, 1),
    }


async def run_campaign(max_waves: int = 3, target_avg: float = 85.0) -> None:
    lms = LMStudioClient()
    artist_model = "huihui-qwen3-coder-30b-a3b-instruct-abliterated-i1"
    critic_model = "gemma4-12b-qat-uncensored-hauhaucs-balanced"
    out_root = Path("data/sim_reports/paint_goal_5subjects")
    out_root.mkdir(parents=True, exist_ok=True)
    lib = PaintSkillLibrary()

    async def _log(m: str) -> None:
        print(f"  [GPU] {m}", flush=True)

    best_by_slug: dict[str, dict[str, Any]] = {}

    try:
        for wave in range(1, max_waves + 1):
            is_first = wave == 1
            targets = SUBJECTS if is_first else [
                (slug, subj, brief) for slug, subj, brief in SUBJECTS if best_by_slug[slug]["score"] < 88
            ]
            if not targets:
                break

            print(f"\n=== WAVE {wave}A: Qwen3-Coder-30B Painting {len(targets)} Subject(s) via PenelopePainter DSL ===", flush=True)
            a_url, a_id = await lms.ensure_chat_model(artist_model, context_length=8192, status_callback=_log)
            wave_items: list[dict[str, Any]] = []
            for slug, subj, brief in targets:
                prev = best_by_slug.get(slug)
                use_prior = bool(prev and prev["score"] >= 55)
                print(f"  [{('INIT' if is_first else f'REFINE W{wave}')}] {slug}...", flush=True)
                try:
                    art = await generate_dsl_painting(
                        a_url, a_id, slug, subj, brief, out_root / f"wave{wave}",
                        prior_code=prev["code"] if use_prior else "",
                        critique=prev["critique"] if prev else None,
                        tag=f"w{wave}",
                    )
                except Exception as exc:
                    if prev is not None:
                        print(f"    [WARN] {slug} W{wave} failed ({exc}); keeping previous best ({prev['score']}/100)", flush=True)
                        continue
                    raise
                wave_items.append(art)
                print(
                    f"    -> {len(art['strokes'])} strokes ({art['meta']['expanded_strokes']} ops, "
                    f"{art['meta']['unique_colors']} colors, {art['meta']['coverage_pct']}% cov) in {art['gen_s']}s",
                    flush=True,
                )

            print(f"\n=== WAVE {wave}B: Gemma 4 12B Vision Critic Grading ===", flush=True)
            c_url, c_id = await lms.ensure_chat_model(critic_model, context_length=8192, status_callback=_log)
            for art in wave_items:
                slug = art["slug"]
                img = Image.open(art["png_path"]).convert("RGB")
                crit = await critique_painting_local(base_url=c_url, model=c_id, subject=art["subject"], image=img)
                sc = int(crit["total_score"])
                prev = best_by_slug.get(slug)
                kept = (prev is None) or (sc > prev["score"])
                prev_tag = f"{prev['score']} -> " if prev else ""
                print(
                    f"  [W{wave}] {slug}: {prev_tag}{sc}/100 "
                    f"({'KEPT' if kept else 'REVERTED'}) "
                    f"sub=({crit['composition']},{crit['form_proportions']},{crit['shading_depth']},{crit['color_atmosphere']},{crit['detail_craft']}) "
                    f"| flaws={crit.get('top_flaws', [])[:2]}",
                    flush=True,
                )
                if kept:
                    best_by_slug[slug] = {**art, "score": sc, "critique": crit}

            panels = [
                (f"W{wave} {slug} — {best_by_slug[slug]['score']}/100", Image.open(best_by_slug[slug]["png_path"]).convert("RGB"))
                for slug, _, _ in SUBJECTS
            ]
            save_gallery_sheet(panels, out_root / f"wave{wave}_gallery.jpg")
            avg = sum(v["score"] for v in best_by_slug.values()) / len(best_by_slug)
            print(f"=== AFTER WAVE {wave} AVG SCORE: {avg:.1f}/100 (target > {target_avg}) ===", flush=True)
            if avg > target_avg:
                print(f"GOAL MET! Average {avg:.1f}/100 > {target_avg}/100!", flush=True)
                break

        # Save all 5 winners to PaintSkillLibrary + final gallery
        final_panels: list[tuple[str, Image.Image]] = []
        for slug, _, _ in SUBJECTS:
            w = best_by_slug[slug]
            img = Image.open(w["png_path"]).convert("RGB")
            final_png = out_root / f"winner_{slug}.png"
            final_py = out_root / f"winner_{slug}.py"
            img.save(final_png)
            final_py.write_text(w["code"], encoding="utf-8")
            lib.save_masterwork(
                skill_id=f"master_{slug}",
                subject=w["subject"],
                score=w["score"],
                strokes=w["strokes"],
                critique=w["critique"],
                image_path=str(final_png.resolve()),
            )
            # Also store the parametric DSL source right inside data/paint_library/
            (lib.root / f"master_{slug}.py").write_text(w["code"], encoding="utf-8")
            final_panels.append((f"{slug} — {w['score']}/100", img))

        save_gallery_sheet(final_panels, out_root / "final_5_gallery.jpg")
        final_avg = sum(v["score"] for v in best_by_slug.values()) / len(best_by_slug)
        summary = {
            "avg_score": round(final_avg, 2),
            "target_met": final_avg > target_avg,
            "library_count": len(lib.list_entries()),
            "gallery_path": str((out_root / "final_5_gallery.jpg").resolve()),
            "results": [
                {
                    "slug": slug,
                    "score": best_by_slug[slug]["score"],
                    "subscores": {
                        k: best_by_slug[slug]["critique"].get(k)
                        for k in ("composition", "form_proportions", "shading_depth", "color_atmosphere", "detail_craft")
                    },
                    "strokes": len(best_by_slug[slug]["strokes"]),
                    "png": str((out_root / f"winner_{slug}.png").resolve()),
                    "py": str((out_root / f"winner_{slug}.py").resolve()),
                }
                for slug, _, _ in SUBJECTS
            ],
        }
        (out_root / "campaign_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print("\n=== FINAL 5-SUBJECT CAMPAIGN SUMMARY ===", flush=True)
        print(json.dumps(summary, indent=2), flush=True)
    finally:
        await lms.free_vram(stop_server=False)
        print("[GPU] Cleanly freed VRAM.", flush=True)


if __name__ == "__main__":
    asyncio.run(run_campaign(max_waves=4, target_avg=85.0))
