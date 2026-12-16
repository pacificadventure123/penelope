from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.llm.lmstudio import LMStudioClient
from backend.operator.paint_sim import PaintSkillLibrary, critique_painting_local
from backend.operator.sd_refiner import is_local_sd_available, refine_painting_img2img
from scripts.train_paint_5subjects import SUBJECTS

# Curated museum-grade painterly prompts strictly faithful to each PenelopePainter base layout
SD_PROMPTS: dict[str, str] = {
    "sunset_crimson_coupe": (
        "Museum-grade fine art digital oil painting of a sleek glossy crimson-red 1960s vintage fastback muscle sports coupe "
        "in crisp side profile facing right on a twilight desert highway at sunset, aerodynamic curved fastback roof with "
        "thin chrome window trim and tinted glass reflecting the sunset sky, mirror-like metallic clearcoat paint reflections, "
        "gleaming chrome bumpers and door handle, detailed multi-spoke chrome wire alloy wheels with dark tires firmly on the dark asphalt, "
        "bright warm golden volumetric headlight beam cone projecting far ahead across the dark highway and dashed yellow lane markings, "
        "glowing ruby taillight, distant layered snow-dusted purple desert mountains in warm atmospheric sunset haze, "
        "glowing low golden sun in a dramatic indigo-magenta-amber starry twilight sky with backlit clouds, "
        "painterly oil brushwork, rich volumetric lighting, crisp automotive craft, masterpiece"
    ),
    "alpine_sunset_lake": (
        "Breathtaking museum-grade Hudson River School and modern fine art oil painting of majestic snow-capped granite alpine "
        "mountain peaks at golden sunset, warm glowing low sun nestled in the mountain saddle casting golden atmospheric sunbeams "
        "through soft backlit twilight clouds, misty rose-gold valley haze, lush detailed evergreen pine forests and mossy boulders "
        "framing both shorelines, weathered rustic wooden lakeside pier with moored wooden rowboat in the left foreground, "
        "crystal-clear tranquil alpine lake reflecting the sunset peaks and golden shimmering water ripples, "
        "rich oil brushwork, dramatic 3D depth, luminous color harmony, masterpiece"
    ),
    "coastal_lighthouse_night": (
        "Dramatic museum-grade maritime oil painting of a moonlit coastal headland at night, tall weathered red-and-white striped "
        "stone lighthouse with dark iron gallery balcony and blazing golden glass lantern room projecting a wide luminous volumetric "
        "spotlight beam across a starry deep midnight-indigo sky, warm glowing windows in the stone keeper cottage beside coastal pines "
        "on a rugged craggy basalt cliff, luminous crescent moon reflecting across deep navy ocean waves, dramatic whitewater surf "
        "crashing against the rocky cliff base and foreground sea-stack, distant silhouetted tall-masted schooner with warm cabin lantern, "
        "rich painterly oil texture, dramatic chiaroscuro lighting, masterpiece"
    ),
    "retro_rocket_launch": (
        "Epic museum-grade retro-futuristic classic sci-fi space art oil painting in the style of Chesley Bonestell and Robert McCall, "
        "one single unified tall gleaming brushed silver-steel spacecraft rocket body with pointed crimson nosecone and three symmetrical "
        "swept crimson tail fins lifting off vertically from a twilight alien planet launchpad, steel lattice gantry tower with umbilical arms "
        "standing on the left, concrete launchpad deck, blinding incandescent white-gold exhaust flame jet shooting from the bottom nozzle "
        "into roaring fire-lit billowing volumetric smoke clouds with glowing orange embers, huge luminous banded ringed gas giant planet "
        "hovering in a deep indigo-violet starry sky above rugged distant alien mesas, crisp metallic spacecraft fuselage, masterpiece"
    ),
    "japanese_torii_autumn": (
        "Serene museum-grade fine art digital oil and woodblock-inspired painting of a majestic vermilion-red Japanese Torii gate "
        "with gracefully curved dark upturned cap, gold nameplate plaque, and warm glowing hanging paper lanterns standing in a tranquil "
        "twilight lake, iconic sweeping snow-capped Mount Fuji rising in atmospheric alpenglow mist on the horizon under a silky "
        "indigo-rose-amber dusk sky with soft pastel clouds, mossy foreground shoreline with weathered stone ishidoro shrine lantern "
        "casting warm amber light, glowing floating river lanterns drifting across rippled lake reflections, delicate gnarled autumn "
        "maple branches with glowing crimson-and-gold leaves framing the top corners, luminous brushwork, masterpiece"
    ),
}

SD_NEGATIVES: dict[str, str] = {
    "sunset_crimson_coupe": (
        "blurry, text, watermark, signature, logo, license plate text, deformed wheels, oval wheels, extra wheels, "
        "broken windshield, melted car body, facing left, cartoon clipart, flat shading, frame, border, duplicate sun"
    ),
    "alpine_sunset_lake": (
        "blurry, text, watermark, signature, frame, border, oversaturated neon, plastic cgi, flat vector clipart, "
        "distorted pier, floating boat, deformed mountains, lowres, jpeg artifacts"
    ),
    "coastal_lighthouse_night": (
        "blurry, text, watermark, signature, frame, border, crooked lighthouse, melted tower, two moons, "
        "flat vector clipart, plastic 3d render, distorted ship, lowres, jpeg artifacts"
    ),
    "retro_rocket_launch": (
        "blurry, text, watermark, signature, NASA letters, frame, border, crooked rocket, bent fins, melted gantry, "
        "split rocket, separated stage, floating nosecone, two rockets, duplicate rocket, giant orange orb behind rocket, "
        "flat vector clipart, plastic toy, lowres, jpeg artifacts"
    ),
    "japanese_torii_autumn": (
        "blurry, text, watermark, signature, kanji gibberish, frame, border, crooked torii gate, extra pillars, "
        "flat vector clipart, plastic 3d render, oversaturated neon, lowres, jpeg artifacts"
    ),
}


def _save_gallery(items: list[tuple[str, Image.Image]], out_path: Path) -> None:
    pw, ph = 560, 280
    cols = 2
    rows = (len(items) + cols - 1) // cols
    pad = 16
    hdr = 32
    sheet = Image.new(
        "RGB",
        (cols * pw + (cols + 1) * pad, rows * (ph + hdr) + (rows + 1) * pad),
        (14, 18, 26),
    )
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
        draw.text((x + 10, y + 7), label[:76], fill=(238, 244, 255), font=font)
        sheet.paste(img.resize((pw, ph), Image.Resampling.LANCZOS), (x, y + hdr))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="JPEG", quality=93)


async def run_refinement_campaign(
    *,
    slugs: list[str] | None = None,
    strengths: list[float] = [0.46, 0.54],
    seeds: list[int] = [42, 137],
    steps: int = 8,
    cfg_scale: float = 2.0,
) -> dict[str, Any]:
    if not is_local_sd_available():
        raise RuntimeError(
            "Local Vulkan stable-diffusion.cpp binary or DreamShaperXL_Turbo_v2_1.safetensors checkpoint is missing."
        )

    out_root = Path("data/sim_reports/paint_goal_5subjects")
    cand_dir = out_root / "sd_candidates"
    cand_dir.mkdir(parents=True, exist_ok=True)
    summary_path = out_root / "campaign_summary.json"
    prev_summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {}
    prev_by_slug = {r["slug"]: r for r in prev_summary.get("results", [])}

    lms = LMStudioClient()
    critic_model = "gemma4-12b-qat-uncensored-hauhaucs-balanced"
    lib = PaintSkillLibrary()

    subject_map = {slug: subj for slug, subj, _ in SUBJECTS}
    target_slugs = slugs or [slug for slug, _, _ in SUBJECTS]

    # Preserve pristine PenelopePainter base compositions so re-runs never double-refine
    base_paths: dict[str, Path] = {}
    for slug in target_slugs:
        base_png = out_root / f"base_{slug}.png"
        winner_png = out_root / f"winner_{slug}.png"
        if not base_png.is_file():
            if not winner_png.is_file():
                raise FileNotFoundError(f"Missing base composition: {winner_png}")
            shutil.copy2(winner_png, base_png)
        base_paths[slug] = base_png

    # ------------------------------------------------------------------
    # STAGE A: 100% Pure-Local Vulkan GPU Batch Refinement (VRAM clean!)
    # ------------------------------------------------------------------
    print("\n=== STAGE A: Pure-Local Vulkan img2img Painterly Refinement (RX 7800 XT) ===", flush=True)
    need_render = any(
        not (cand_dir / f"{slug}_s{int(round(st * 100))}_seed{seed}.png").is_file()
        for slug in target_slugs
        for st, seed in zip(strengths, seeds)
    )
    if need_render:
        await lms.free_vram(stop_server=False)

    candidates_by_slug: dict[str, list[dict[str, Any]]] = {slug: [] for slug in target_slugs}
    for slug in target_slugs:
        base_png = base_paths[slug]
        prompt = SD_PROMPTS[slug]
        neg = SD_NEGATIVES[slug]
        for idx, (st, seed) in enumerate(zip(strengths, seeds), start=1):
            out_png = cand_dir / f"{slug}_s{int(round(st * 100))}_seed{seed}.png"
            if out_png.is_file():
                img = Image.open(out_png).convert("RGB")
                meta = {
                    "backend": "stable-diffusion.cpp-vulkan",
                    "model": "DreamShaperXL_Turbo_v2_1.safetensors",
                    "strength": round(float(st), 2),
                    "steps": int(steps),
                    "cfg_scale": round(float(cfg_scale), 2),
                    "seed": int(seed),
                    "sampling_method": "dpm++2m",
                    "scheduler": "karras",
                    "render_size": [1152, 576],
                    "output_size": list(img.size),
                    "vae_cpu_fallback": False,
                    "reused_cached": True,
                }
                print(f"  [SD {slug}] cand {idx}/{len(strengths)}: reusing cached {out_png.name}", flush=True)
            else:
                print(f"  [SD {slug}] cand {idx}/{len(strengths)}: strength={st:.2f}, steps={steps}, seed={seed}...", flush=True)
                img, meta = await refine_painting_img2img(
                    base_png,
                    prompt,
                    negative_prompt=neg,
                    strength=st,
                    steps=steps,
                    cfg_scale=cfg_scale,
                    seed=seed,
                    width=1152,
                    height=576,
                    free_vram_first=False,  # already freed once before batch
                    out_path=out_png,
                )
                print(
                    f"    -> Done in {meta['elapsed_s']}s (vae_cpu={meta['vae_cpu_fallback']}) -> {out_png.name}",
                    flush=True,
                )
            candidates_by_slug[slug].append(
                {
                    "path": str(out_png.resolve()),
                    "image": img,
                    "meta": meta,
                }
            )

    # ------------------------------------------------------------------
    # STAGE B: Strict Unmodified Local Vision Critic (Gemma 4 12B)
    # ------------------------------------------------------------------
    print("\n=== STAGE B: Strict Local Gemma 4 12B Vision Critic Grading ===", flush=True)
    results_by_slug: dict[str, dict[str, Any]] = dict(prev_by_slug)

    async def _log(m: str) -> None:
        print(f"  [GPU] {m}", flush=True)

    try:
        c_url, c_id = await lms.ensure_chat_model(
            critic_model,
            context_length=8192,
            status_callback=_log,
        )
        for slug in target_slugs:
            subj = subject_map[slug]
            prev = prev_by_slug.get(slug, {})
            base_score = int(prev.get("base_score") or prev.get("peak_verified_score") or prev.get("score") or 0)
            best_cand: dict[str, Any] | None = None
            best_score = -1
            best_crit: dict[str, Any] | None = None

            for cand in candidates_by_slug[slug]:
                crit = await critique_painting_local(
                    base_url=c_url,
                    model=c_id,
                    subject=subj,
                    image=cand["image"],
                )
                sc = int(crit["total_score"])
                m = cand["meta"]
                print(
                    f"  [CRITIC {slug}] s={m['strength']:.2f} seed={m['seed']} -> {sc}/100 "
                    f"(Comp={crit['composition']}, Form={crit['form_proportions']}, "
                    f"Shad={crit['shading_depth']}, Color={crit['color_atmosphere']}, Det={crit['detail_craft']})",
                    flush=True,
                )
                cand["score"] = sc
                cand["critique"] = crit
                if sc > best_score:
                    best_score = sc
                    best_cand = cand
                    best_crit = crit

            assert best_cand is not None and best_crit is not None
            winner_png = out_root / f"winner_{slug}.png"
            prev_best = int(prev.get("score") or 0)
            if best_score >= prev_best:
                shutil.copy2(best_cand["path"], winner_png)
                winner_src = best_cand["path"]
                winner_meta = best_cand["meta"]
                final_score = best_score
                final_crit = best_crit
            else:
                winner_src = str(winner_png.resolve())
                winner_meta = prev.get("sd_refinement") or best_cand["meta"]
                final_score = prev_best
                final_crit = prev.get("critique") or best_crit

            # Update PaintSkillLibrary entry keeping the original DSL strokes & Python source!
            lib_json = lib.root / f"master_{slug}.json"
            lib_py = lib.root / f"master_{slug}.py"
            strokes: list[dict[str, Any]] = []
            if lib_json.is_file():
                try:
                    strokes = json.loads(lib_json.read_text(encoding="utf-8")).get("strokes") or []
                except Exception:
                    strokes = []
            lib.save_masterwork(
                skill_id=f"master_{slug}",
                subject=subj,
                score=final_score,
                strokes=strokes,
                critique=final_crit,
                image_path=str(winner_png.resolve()),
            )

            results_by_slug[slug] = {
                "slug": slug,
                "base_score": base_score,
                "score": final_score,
                "peak_verified_score": max(final_score, base_score),
                "delta": final_score - base_score,
                "subscores": {
                    "composition": final_crit["composition"],
                    "form_proportions": final_crit["form_proportions"],
                    "shading_depth": final_crit["shading_depth"],
                    "color_atmosphere": final_crit["color_atmosphere"],
                    "detail_craft": final_crit["detail_craft"],
                },
                "visual_observation": str(final_crit.get("visual_observation") or ""),
                "top_flaws": final_crit.get("top_flaws") or [],
                "sd_refinement": winner_meta,
                "strokes": int(prev.get("strokes") or len(strokes)),
                "expanded_ops": int(prev.get("expanded_ops") or 0),
                "unique_colors": int(prev.get("unique_colors") or 0),
                "base_png": str(base_paths[slug].resolve()),
                "winner_candidate_png": winner_src,
                "png": str(winner_png.resolve()),
                "py": str((out_root / f"winner_{slug}.py").resolve()),
                "library_json": str(lib_json.resolve()),
                "library_py": str(lib_py.resolve()),
            }
    finally:
        await lms.free_vram(stop_server=False)

    # Assemble updated 5-subject gallery & campaign summary
    ordered_results = [results_by_slug[slug] for slug, _, _ in SUBJECTS if slug in results_by_slug]
    avg_score = round(sum(r["score"] for r in ordered_results) / max(1, len(ordered_results)), 2)
    base_avg = round(
        sum(r.get("base_score", r["score"]) for r in ordered_results) / max(1, len(ordered_results)), 2
    )

    gallery_items: list[tuple[str, Image.Image]] = []
    for r in ordered_results:
        img = Image.open(r["png"]).convert("RGB")
        b_sc = r.get("base_score", r["score"])
        lbl = f"{r['slug']} — {r['score']}/100 (Base {b_sc} -> +{r['score'] - b_sc})"
        gallery_items.append((lbl, img))
    gallery_path = out_root / "final_5_gallery.jpg"
    _save_gallery(gallery_items, gallery_path)

    summary = {
        "refined_avg": avg_score,
        "base_verified_avg": base_avg,
        "target_avg": 85.0,
        "goal_met": avg_score >= 85.0,
        "library_count": len(ordered_results),
        "gallery_path": str(gallery_path.resolve()),
        "results": ordered_results,
    }
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("\n================ PURE-LOCAL SDXL REFINEMENT SUMMARY ================", flush=True)
    for r in ordered_results:
        print(
            f"  {r['slug']:28s}  Base {r.get('base_score', 0):2d} -> Refined {r['score']:2d}/100  "
            f"(+{r['score'] - r.get('base_score', 0)})  sub={r['subscores']}",
            flush=True,
        )
    print(f"  OVERALL AVERAGE: {base_avg:.1f} -> {avg_score:.2f}/100  (Target >= 85.0)", flush=True)
    print("====================================================================", flush=True)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Pure-local Vulkan SDXL painterly refinement campaign")
    parser.add_argument("--slugs", nargs="*", default=None, help="Optional subset of slugs to refine")
    parser.add_argument("--strengths", nargs="+", type=float, default=[0.46, 0.54])
    parser.add_argument("--seeds", nargs="+", type=int, default=[42, 137])
    parser.add_argument("--steps", type=int, default=8)
    parser.add_argument("--cfg-scale", type=float, default=2.0)
    args = parser.parse_args()
    asyncio.run(
        run_refinement_campaign(
            slugs=args.slugs,
            strengths=args.strengths,
            seeds=args.seeds,
            steps=args.steps,
            cfg_scale=args.cfg_scale,
        )
    )


if __name__ == "__main__":
    main()
