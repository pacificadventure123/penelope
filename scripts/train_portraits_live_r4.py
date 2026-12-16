from __future__ import annotations

import asyncio
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.llm.lmstudio import LMStudioClient
from backend.operator.paint_sim import PaintSkillLibrary
from backend.operator.portrait_painter import (
    build_portrait_prompt,
    compute_portrait_metrics,
    critique_portrait_local,
    paint_portrait_local,
    push_image_to_mspaint,
)
from backend.operator.sd_refiner import get_sd_server_pool, stop_local_sd_server
from scripts.train_portraits_goal import PORTRAIT_SUBJECTS, save_portrait_gallery

# Targeted Round 4 atelier prompts directly addressing Gemma 4's Round 1-3 critiques
# (symmetrical eye alignment, tactile brushwork, dramatic chiaroscuro, pearl earrings, natural smile)
R4_PROMPTS: dict[str, str] = {
    "rembrandt_elder_sailor": (
        "museum-grade Rembrandt classical oil portrait painting, close head-and-shoulders three-quarter portrait of a weathered "
        "elderly sea captain in his 70s, deep-set perfectly symmetrical blue eyes with crisp window catchlights, "
        "silver-white textured full beard and windswept silver hair, thick navy cable-knit wool sweater under brown wool coat, "
        "dramatic Rembrandt chiaroscuro key light with warm golden rim light on hair, rich tactile impasto oil brushwork, dark umber canvas"
    ),
    "golden_hour_young_woman": (
        "museum-grade Sargent impressionist-realist oil portrait painting, close head-and-shoulders three-quarter portrait of a "
        "young woman in her mid-20s with warm olive skin, natural freckles, gentle authentic warm smile, luminous symmetrical hazel eyes "
        "with sky catchlights, wavy chestnut-brown hair glowing with golden-hour rim light, soft terracotta linen blouse, "
        "sculpted jawline shadow depth, creamy autumn park bokeh, visible painterly oil brushwork"
    ),
    "baroque_noblewoman_pearl": (
        "museum-grade Vermeer and Rembrandt Baroque oil portrait painting, dramatic side chiaroscuro lighting with deep shadow contrast, "
        "close head-and-shoulders three-quarter portrait of a noblewoman in her late 20s with luminous porcelain skin and organic painterly texture, "
        "dark swept-up updo, glowing white pearl drop earrings, deep emerald-green velvet gown with gold lace collar, "
        "serene perfectly symmetrical dark-brown eyes with window catchlights, rich tactile oil brushstrokes, dark umber canvas"
    ),
    "cyber_noir_detective": (
        "cinematic museum-grade painterly oil portrait, close head-and-shoulders three-quarter portrait of a sharp-featured detective in his 40s, "
        "subtle stubble, intense perfectly symmetrical dark eyes with wet specular catchlights, damp tousled dark hair, "
        "charcoal wool trench coat with upturned collar, dramatic split cyan key light and warm amber rim light with deep jawline shadows, "
        "rain-slicked night city street bokeh lights, tactile brushwork"
    ),
    "atelier_violinist_oil": (
        "expressive alla-prima museum oil portrait painting by John Singer Sargent, close head-and-shoulders bust portrait of a "
        "young East Asian female concert violinist in her 20s, poised serene expression, perfectly symmetrical dark eyes with warm catchlights, "
        "sleek dark hair swept up loosely with soft face-framing strands, dark midnight-silk blouse, carved wooden violin scroll resting near shoulder, "
        "dramatic warm golden spotlight chiaroscuro, rich painterly ochre impasto backdrop"
    ),
}


async def run_live_round4() -> dict[str, Any]:
    out_root = Path("data/sim_reports/portrait_goal")
    r4_dir = out_root / "round4_live"
    r4_dir.mkdir(parents=True, exist_ok=True)
    hist_path = out_root / "benchmark_history.json"
    history = json.loads(hist_path.read_text(encoding="utf-8")) if hist_path.is_file() else {}

    print("\n=== ROUND 4 LIVE ON-SCREEN MS PAINT TRAINING (Fast Best-of-2 Warm Vulkan) ===", flush=True)
    pool = get_sd_server_pool()
    await pool.ensure_running(free_lms_vram=True)

    # Warmup once on tiny 512x640 so live Paint stream starts fast and smooth
    await pool.generate("oil portrait study", width=512, height=640, steps=2, cfg_scale=1.0, seed=1, free_lms_vram=False)

    candidates: list[dict[str, Any]] = []
    # Two blazing-fast configurations per portrait:
    # - Fast Turbo s5 (640x832, ~2.6s)
    # - Clean Studio s5 (768x960, ~3.4s)
    configs = [
        ("turbo_s5", "turbo", 640, 832, 5, 101),
        ("studio_s5", "studio", 768, 960, 5, 202),
    ]

    for item in PORTRAIT_SUBJECTS:
        slug = item["slug"]
        prompt = R4_PROMPTS[slug]
        for cfg_name, mode, w, h, st, seed in configs:
            out_png = r4_dir / f"{slug}_{cfg_name}_seed{seed}.png"
            img, meta = await paint_portrait_local(
                item["brief"],
                mode=mode,
                lighting=item["lighting"],
                pose=item["pose"],
                medium=item["medium"],
                use_underpainting=False,
                atelier_finish=False,
                hires_pass=False,
                width=w,
                height=h,
                steps=st,
                cfg_scale=1.0,
                sampling_method="dpm++2m",
                scheduler="ays",
                seed=seed,
                prompt_override=prompt,
                free_lms_vram=False,
                out_path=out_png,
            )
            print(
                f"  [LIVE PAINT] {slug:26s} {cfg_name:10s} ({w}x{h}) -> {meta['total_s']:.2f}s | sharp={meta['metrics']['sharpness_var']:.1f}",
                flush=True,
            )
            push_image_to_mspaint(
                img,
                banner=f"PENELOPE LIVE PAINT (R4) | {slug} • {cfg_name} • {meta['total_s']:.2f}s",
            )
            candidates.append({
                "slug": slug,
                "brief": item["brief"],
                "cfg_name": cfg_name,
                "path": str(out_png.resolve()),
                "elapsed_s": meta["total_s"],
                "sd_s": meta["elapsed_s"],
                "metrics": meta["metrics"],
                "meta": meta,
            })

    # Free SD VRAM cleanly, load Gemma 4 12B once, grade & update MS Paint live with scores!
    await stop_local_sd_server()
    lms = LMStudioClient()

    async def _log(m: str) -> None:
        print(f"  [GPU] {m}", flush=True)

    r4_by_cfg: dict[str, list[dict[str, Any]]] = {"r4a_turbo_s5_640x832": [], "r4b_studio_s5_768x960": []}
    try:
        c_url, c_id = await lms.ensure_chat_model(
            "gemma4-12b-qat-uncensored-hauhaucs-balanced",
            context_length=8192,
            status_callback=_log,
        )
        for cand in candidates:
            img = Image.open(cand["path"]).convert("RGB")
            crit = await critique_portrait_local(
                base_url=c_url,
                model=c_id,
                subject=cand["brief"],
                image=img,
            )
            sc = int(crit["total_score"])
            cand["score"] = sc
            cand["critique"] = crit
            print(
                f"  [CRITIC R4 {cand['cfg_name']:9s}] {cand['slug']:26s} -> {sc:2d}/100 ({cand['elapsed_s']:.2f}s) "
                f"(Anat={crit['facial_anatomy']}, Like={crit['likeness_expression']}, "
                f"Light={crit['lighting_volume']}, Col={crit['color_atmosphere']}, Craft={crit['painterly_craft']})",
                flush=True,
            )
            push_image_to_mspaint(
                img,
                banner=f"R4 SCORE {sc}/100 | {cand['slug']} ({cand['elapsed_s']:.2f}s) • Anat={crit['facial_anatomy']} Light={crit['lighting_volume']} Craft={crit['painterly_craft']}",
            )
            key = "r4a_turbo_s5_640x832" if cand["cfg_name"] == "turbo_s5" else "r4b_studio_s5_768x960"
            r4_by_cfg[key].append(cand)
    finally:
        await lms.free_vram(stop_server=False)

    # Record Round 4 variants in benchmark_history.json
    for tag, recs in r4_by_cfg.items():
        scores = [r["score"] for r in recs]
        times = [r["elapsed_s"] for r in recs]
        gal = out_root / f"gallery_{tag}.jpg"
        save_portrait_gallery([(f"{r['slug']} — {r['score']}/100 ({r['elapsed_s']:.2f}s)", Image.open(r["path"]).convert("RGB")) for r in recs], gal)
        history[tag] = {
            "avg_score": round(sum(scores) / max(1, len(scores)), 2),
            "min_score": min(scores) if scores else 0,
            "avg_time_s": round(sum(times) / max(1, len(times)), 2),
            "warm_avg_time_s": round(sum(times) / max(1, len(times)), 2),
            "gallery_path": str(gal.resolve()),
            "results": recs,
        }
        print(
            f"  >>> SUMMARY [{tag}]: Avg Score = {history[tag]['avg_score']:.2f}/100 (min {history[tag]['min_score']}) | "
            f"Warm Avg = {history[tag]['warm_avg_time_s']:.2f}s",
            flush=True,
        )

    # Assemble All-Time Best 5 Champions across ALL fast pure-local rounds (excluding slow R0 baseline)
    champions: dict[str, dict[str, Any]] = {}
    for tag, block in history.items():
        if tag == "round0_baseline":
            continue
        for r in block.get("results", []):
            slug = r["slug"]
            sc = int(r.get("score") or 0)
            t = float(r.get("elapsed_s") or 99.0)
            prev = champions.get(slug)
            if prev is None or sc > prev["score"] or (sc == prev["score"] and t < prev["elapsed_s"]):
                champions[slug] = {**r, "source_round": tag}

    champ_list = [champions[item["slug"]] for item in PORTRAIT_SUBJECTS if item["slug"] in champions]
    lib = PaintSkillLibrary()
    champ_gallery_items: list[tuple[str, Image.Image]] = []
    for c in champ_list:
        win_png = out_root / f"champion_{c['slug']}.png"
        shutil.copy2(c["path"], win_png)
        c["champion_png"] = str(win_png.resolve())
        img = Image.open(win_png).convert("RGB")
        champ_gallery_items.append((f"{c['slug']} — {c['score']}/100 ({c['elapsed_s']:.2f}s)", img))
        # Save into PaintSkillLibrary
        lib.save_masterwork(
            skill_id=f"portrait_{c['slug']}",
            subject=c["brief"],
            score=int(c["score"]),
            strokes=[],
            critique=c["critique"],
            image_path=str(win_png.resolve()),
        )

    champ_gal_path = out_root / "final_5_portraits_gallery.jpg"
    save_portrait_gallery(champ_gallery_items, champ_gal_path)
    r0 = history.get("round0_baseline", {})
    r0_score = float(r0.get("avg_score") or 83.8)
    r0_time = float(r0.get("avg_time_s") or 10.8)
    champ_avg_score = round(sum(c["score"] for c in champ_list) / max(1, len(champ_list)), 2)
    champ_avg_time = round(sum(c["elapsed_s"] for c in champ_list) / max(1, len(champ_list)), 2)

    final_summary = {
        "round0_baseline_avg_score": r0_score,
        "round0_baseline_avg_time_s": r0_time,
        "champion_avg_score": champ_avg_score,
        "champion_avg_time_s": champ_avg_time,
        "champion_speedup_x": round(r0_time / max(0.1, champ_avg_time), 2),
        "r4a_turbo_avg_score": history["r4a_turbo_s5_640x832"]["avg_score"],
        "r4a_turbo_warm_time_s": history["r4a_turbo_s5_640x832"]["warm_avg_time_s"],
        "r4a_turbo_speedup_x": round(r0_time / max(0.1, history["r4a_turbo_s5_640x832"]["warm_avg_time_s"]), 2),
        "r4b_studio_avg_score": history["r4b_studio_s5_768x960"]["avg_score"],
        "r4b_studio_warm_time_s": history["r4b_studio_s5_768x960"]["warm_avg_time_s"],
        "r4b_studio_speedup_x": round(r0_time / max(0.1, history["r4b_studio_s5_768x960"]["warm_avg_time_s"]), 2),
        "gallery_path": str(champ_gal_path.resolve()),
        "champions": champ_list,
    }
    history["final_champions"] = final_summary
    hist_path.write_text(json.dumps(history, indent=2), encoding="utf-8")
    (out_root / "portrait_campaign_summary.json").write_text(json.dumps(final_summary, indent=2), encoding="utf-8")

    # Show final 5-portrait Champion Gallery live in MS Paint!
    push_image_to_mspaint(
        champ_gal_path,
        banner=f"PENELOPE PORTRAIT CHAMPIONS | Avg {champ_avg_score:.1f}/100 • {champ_avg_time:.2f}s ({final_summary['champion_speedup_x']}x faster!)",
        max_height=820,
    )

    print("\n================ FINAL PORTRAIT GOAL SUMMARY ================", flush=True)
    for c in champ_list:
        print(
            f"  {c['slug']:26s} -> {c['score']:2d}/100 in {c['elapsed_s']:4.2f}s  (from {c['source_round']})",
            flush=True,
        )
    print(f"  BASELINE (Round 0): {r0_score:.2f}/100 in {r0_time:.2f}s", flush=True)
    print(f"  CHAMPIONS AVG:      {champ_avg_score:.2f}/100 in {champ_avg_time:.2f}s ({final_summary['champion_speedup_x']}x faster!)", flush=True)
    print("=============================================================", flush=True)
    return final_summary


if __name__ == "__main__":
    asyncio.run(run_live_round4())
