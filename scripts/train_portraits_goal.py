from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.llm.lmstudio import LMStudioClient
from backend.operator.portrait_painter import (
    PORTRAIT_NEGATIVE_PROMPT,
    build_portrait_prompt,
    compute_portrait_metrics,
    critique_portrait_local,
    paint_portrait_local,
    push_image_to_mspaint,
)
from backend.operator.sd_refiner import (
    find_sd_cli,
    find_sd_model,
    get_sd_server_pool,
    refine_painting_img2img,
    stop_local_sd_server,
)

# 5 diverse, challenging classical & modern portrait archetypes
PORTRAIT_SUBJECTS: list[dict[str, Any]] = [
    {
        "slug": "rembrandt_elder_sailor",
        "brief": (
            "Weathered elderly sea captain in his 70s with deep-set expressive blue eyes, "
            "silver-white textured full beard and windswept silver hair, wearing a thick navy knit wool sweater "
            "under a weathered brown wool coat, warm dark umber Rembrandt studio background"
        ),
        "medium": "museum-grade Rembrandt classical oil portrait painting",
        "lighting": "rembrandt",
        "pose": "three_quarter_left",
        "underpaint": {
            "skin_hex": "#ce997b",
            "hair_hex": "#d4d2cc",
            "eye_hex": "#4e7294",
            "attire_hex": "#3b2c20",
            "hair_style": "short_sculpted",
            "beard": True,
            "beard_hex": "#d8d6cf",
        },
    },
    {
        "slug": "golden_hour_young_woman",
        "brief": (
            "Young woman in her mid-20s with warm olive skin, natural freckles, wavy chestnut-brown hair "
            "catching backlit golden sunlight, luminous hazel eyes with gentle natural smile, wearing a soft "
            "terracotta linen blouse against a warm blurred autumn park background"
        ),
        "medium": "fine art impressionist-realist oil portrait painting",
        "lighting": "golden_hour",
        "pose": "three_quarter_right",
        "underpaint": {
            "skin_hex": "#dba886",
            "hair_hex": "#4f2f1e",
            "eye_hex": "#75673e",
            "attire_hex": "#a86442",
            "hair_style": "long_flowing",
            "beard": False,
            "bokeh_count": 14,
            "bokeh_colors": ["#f5c469", "#eb9348", "#fff0c4"],
        },
    },
    {
        "slug": "baroque_noblewoman_pearl",
        "brief": (
            "Classical baroque noblewoman in her late 20s with luminous porcelain skin, dark swept-up updo hair, "
            "serene expressive dark-brown eyes looking gently toward viewer, delicate pearl drop earrings, "
            "wearing a rich deep emerald-green velvet gown with subtle gold lace collar, dark teal-umber studio backdrop"
        ),
        "medium": "museum-grade Vermeer and John Singer Sargent oil portrait painting",
        "lighting": "north_window",
        "pose": "three_quarter_left",
        "underpaint": {
            "skin_hex": "#e6c3b0",
            "hair_hex": "#241914",
            "eye_hex": "#453022",
            "attire_hex": "#164234",
            "hair_style": "updo_regal",
            "beard": False,
        },
    },
    {
        "slug": "cyber_noir_detective",
        "brief": (
            "Sharp-featured middle-aged detective in his 40s with slight stubble, intense focused dark eyes, "
            "damp tousled dark-brown hair, wearing a charcoal wool trench coat with upturned collar, "
            "moody rain-slicked night city street bokeh lights glowing cyan and amber behind him"
        ),
        "medium": "cinematic painterly digital oil portrait",
        "lighting": "split_noir",
        "pose": "three_quarter_right",
        "underpaint": {
            "skin_hex": "#c99a82",
            "hair_hex": "#221b18",
            "eye_hex": "#3d4652",
            "attire_hex": "#20252e",
            "hair_style": "short_sculpted",
            "beard": False,
            "bokeh_count": 16,
            "bokeh_colors": ["#38c2d9", "#eb8634", "#f5be58"],
        },
    },
    {
        "slug": "atelier_violinist_oil",
        "brief": (
            "Young East Asian female concert violinist in her 20s with poised expressive dark eyes, "
            "sleek dark hair swept back loosely with soft strands framing her face, wearing a dark midnight-silk "
            "concert blouse, holding the wooden scroll of a violin near her shoulder in warm golden stage spotlight "
            "against a painterly warm ochre atelier backdrop"
        ),
        "medium": "expressive alla-prima museum oil portrait painting with rich impasto brushwork",
        "lighting": "stage_spotlight",
        "pose": "three_quarter_left",
        "underpaint": {
            "skin_hex": "#deb89e",
            "hair_hex": "#1a1719",
            "eye_hex": "#2b201c",
            "attire_hex": "#1d2230",
            "hair_style": "updo_regal",
            "beard": False,
        },
    },
]


def save_portrait_gallery(items: list[tuple[str, Image.Image]], out_path: Path) -> None:
    if not items:
        return
    pw, ph = 384, 480
    cols = min(3, len(items))
    rows = (len(items) + cols - 1) // cols
    pad = 14
    hdr = 34
    sheet = Image.new(
        "RGB",
        (cols * pw + (cols + 1) * pad, rows * (ph + hdr) + (rows + 1) * pad),
        (14, 17, 24),
    )
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("segoeui.ttf", 13)
    except Exception:
        font = ImageFont.load_default()
    for idx, (label, img) in enumerate(items):
        r, c = divmod(idx, cols)
        x = pad + c * (pw + pad)
        y = pad + r * (ph + hdr + pad)
        draw.rectangle([x - 1, y - 1, x + pw + 1, y + hdr + ph + 1], outline=(76, 90, 118), width=1)
        draw.rectangle([x, y, x + pw, y + hdr], fill=(24, 30, 44))
        draw.text((x + 8, y + 8), label[:54], fill=(238, 244, 255), font=font)
        sheet.paste(img.resize((pw, ph), Image.Resampling.LANCZOS), (x, y + hdr))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="JPEG", quality=93)


async def run_cold_baseline(out_root: Path, seed: int = 42) -> list[dict[str, Any]]:
    """
    Round 0 honest baseline: cold one-shot `sd-cli.exe` (`steps=8`, `cfg=2.0`, `--vae-tiling`,
    `dpm++2m`/`karras`, generic unguided portrait prompt) — identical to the pre-optimization pipeline.
    """
    print("\n=== ROUND 0: Cold sd-cli Baseline (8 steps, cfg=2.0, tiled VAE, generic prompt) ===", flush=True)
    lms = LMStudioClient()
    await stop_local_sd_server()
    await lms.free_vram(stop_server=False)

    sd_cli = find_sd_cli()
    model = find_sd_model()
    assert sd_cli is not None and model is not None

    r0_dir = out_root / "round0_baseline"
    r0_dir.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    for item in PORTRAIT_SUBJECTS:
        slug = item["slug"]
        out_png = r0_dir / f"{slug}.png"
        prompt = f"portrait painting of {item['brief']}"
        # Cold one-shot sd-cli txt2img (matches pre-optimization cold launch overhead)
        cmd = [
            str(sd_cli),
            "-m", str(model),
            "-o", str(out_png.resolve()),
            "-p", prompt,
            "-n", PORTRAIT_NEGATIVE_PROMPT,
            "-W", "768", "-H", "960",
            "--steps", "8",
            "--cfg-scale", "2.0",
            "--sampling-method", "dpm++2m",
            "--scheduler", "karras",
            "--seed", str(seed),
            "--vae-tiling",
        ]
        t0 = time.perf_counter()
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(sd_cli.parent),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        out_bytes, _ = await proc.communicate()
        elapsed_s = round(time.perf_counter() - t0, 2)
        if proc.returncode != 0 or not out_png.is_file():
            raise RuntimeError(f"Round 0 cold sd-cli failed on {slug}: {(out_bytes or b'').decode('utf-8','replace')[-500:]}")
        img = Image.open(out_png).convert("RGB")
        metrics = compute_portrait_metrics(img)
        print(f"  [R0 BASELINE] {slug:28s} {elapsed_s:5.2f}s | sharp={metrics['sharpness_var']:.1f}", flush=True)
        records.append({
            "slug": slug,
            "brief": item["brief"],
            "path": str(out_png.resolve()),
            "elapsed_s": elapsed_s,
            "metrics": metrics,
            "config": "cold_sdcli_s8_cfg20_tiled",
        })
    return records


async def run_warm_variant(
    out_root: Path,
    tag: str,
    *,
    mode: str = "studio",
    use_underpainting: bool = False,
    strength: float | None = None,
    steps: int | None = None,
    cfg_scale: float | None = None,
    sampling_method: str | None = None,
    scheduler: str | None = None,
    width: int | None = None,
    height: int | None = None,
    seed: int = 42,
    prompt_suffix: str = "",
    live_paint: bool = False,
) -> list[dict[str, Any]]:
    print(f"\n=== WARM VARIANT: {tag} (mode={mode}, underpaint={use_underpainting}, steps={steps}, cfg={cfg_scale}, str={strength}) ===", flush=True)
    v_dir = out_root / tag
    v_dir.mkdir(parents=True, exist_ok=True)
    pool = get_sd_server_pool()
    await pool.ensure_running(free_lms_vram=True)

    # Single tiny warmup call if server wasn't warm yet so warm portrait speed is measured honestly
    # (we also record cold-including-warmup separately!)
    records: list[dict[str, Any]] = []
    for idx, item in enumerate(PORTRAIT_SUBJECTS):
        slug = item["slug"]
        out_png = v_dir / f"{slug}.png"
        up_png = (v_dir / f"{slug}_underpaint.png") if use_underpainting else None
        prompt = build_portrait_prompt(
            item["brief"],
            lighting=item["lighting"],
            pose=item["pose"],
            medium=item["medium"],
        )
        if prompt_suffix:
            prompt = f"{prompt}, {prompt_suffix}"
        img, meta = await paint_portrait_local(
            item["brief"],
            mode=mode,
            lighting=item["lighting"],
            pose=item["pose"],
            medium=item["medium"],
            use_underpainting=use_underpainting,
            underpainting_kwargs=item["underpaint"],
            strength=strength,
            steps=steps,
            cfg_scale=cfg_scale,
            sampling_method=sampling_method,
            scheduler=scheduler,
            width=width,
            height=height,
            seed=seed,
            prompt_override=prompt,
            free_lms_vram=False,
            out_path=out_png,
            underpainting_out_path=up_png,
        )
        print(
            f"  [{tag}] {slug:28s} {meta['total_s']:5.2f}s "
            f"(up={meta['underpainting_ms']:.0f}ms, sd={meta['elapsed_s']:.2f}s) | "
            f"sharp={meta['metrics']['sharpness_var']:.1f}",
            flush=True,
        )
        if live_paint:
            push_image_to_mspaint(
                img,
                banner=f"PENELOPE LIVE PAINT | {tag} • {slug} • {meta['total_s']:.2f}s",
            )
        records.append({
            "slug": slug,
            "brief": item["brief"],
            "path": str(out_png.resolve()),
            "elapsed_s": meta["total_s"],
            "sd_s": meta["elapsed_s"],
            "underpainting_ms": meta["underpainting_ms"],
            "metrics": meta["metrics"],
            "meta": meta,
            "config": tag,
        })
    return records


async def grade_all_variants(
    out_root: Path,
    variants: dict[str, list[dict[str, Any]]],
    *,
    live_paint: bool = False,
) -> dict[str, Any]:
    """Stop sd-server cleanly, load Gemma 4 12B once, and strictly grade every portrait."""
    print("\n=== STRICT LOCAL PORTRAIT VISION CRITIC GRADING (Gemma 4 12B) ===", flush=True)
    await stop_local_sd_server()
    lms = LMStudioClient()

    async def _log(m: str) -> None:
        print(f"  [GPU] {m}", flush=True)

    summary: dict[str, Any] = {}
    try:
        c_url, c_id = await lms.ensure_chat_model(
            "gemma4-12b-qat-uncensored-hauhaucs-balanced",
            context_length=8192,
            status_callback=_log,
        )
        for tag, recs in variants.items():
            gallery_items: list[tuple[str, Image.Image]] = []
            scores: list[int] = []
            times: list[float] = []
            for rec in recs:
                img = Image.open(rec["path"]).convert("RGB")
                crit = await critique_portrait_local(
                    base_url=c_url,
                    model=c_id,
                    subject=rec["brief"],
                    image=img,
                )
                sc = int(crit["total_score"])
                rec["score"] = sc
                rec["critique"] = crit
                scores.append(sc)
                times.append(float(rec["elapsed_s"]))
                print(
                    f"  [CRITIC {tag:22s}] {rec['slug']:26s} -> {sc:2d}/100 ({rec['elapsed_s']:5.2f}s) "
                    f"(Anat={crit['facial_anatomy']}, Like={crit['likeness_expression']}, "
                    f"Light={crit['lighting_volume']}, Col={crit['color_atmosphere']}, Craft={crit['painterly_craft']})",
                    flush=True,
                )
                gallery_items.append((f"{rec['slug']} — {sc}/100 ({rec['elapsed_s']:.2f}s)", img))
                if live_paint:
                    push_image_to_mspaint(
                        img,
                        banner=f"CRITIC {sc}/100 | {rec['slug']} ({rec['elapsed_s']:.2f}s) | Anat={crit['facial_anatomy']} Light={crit['lighting_volume']} Craft={crit['painterly_craft']}",
                    )

            gal_path = out_root / f"gallery_{tag}.jpg"
            save_portrait_gallery(gallery_items, gal_path)
            avg_score = round(sum(scores) / max(1, len(scores)), 2)
            # Exclude first image if it included cold model load into warm server
            warm_times = times[1:] if len(times) > 1 and tag != "round0_baseline" else times
            avg_time = round(sum(times) / max(1, len(times)), 2)
            warm_avg_time = round(sum(warm_times) / max(1, len(warm_times)), 2)
            summary[tag] = {
                "avg_score": avg_score,
                "min_score": min(scores) if scores else 0,
                "avg_time_s": avg_time,
                "warm_avg_time_s": warm_avg_time,
                "gallery_path": str(gal_path.resolve()),
                "results": recs,
            }
            print(
                f"  >>> SUMMARY [{tag}]: Avg Score = {avg_score:.2f}/100 (min {min(scores)}) | "
                f"Avg Time = {avg_time:.2f}s (Warm Avg = {warm_avg_time:.2f}s)",
                flush=True,
            )
    finally:
        await lms.free_vram(stop_server=False)
    return summary


async def main_async(phase: str) -> None:
    out_root = Path("data/sim_reports/portrait_goal")
    out_root.mkdir(parents=True, exist_ok=True)
    hist_path = out_root / "benchmark_history.json"
    history = json.loads(hist_path.read_text(encoding="utf-8")) if hist_path.is_file() else {}

    variants: dict[str, list[dict[str, Any]]] = {}
    if phase == "round0_and_1":
        variants["round0_baseline"] = await run_cold_baseline(out_root, seed=42)
        variants["r1a_direct_studio_s5_ays"] = await run_warm_variant(
            out_root,
            "r1a_direct_studio_s5_ays",
            mode="studio",
            use_underpainting=False,
            steps=5,
            cfg_scale=1.0,
            sampling_method="dpm++2m",
            scheduler="ays",
            seed=42,
        )
        variants["r1b_underpaint_studio_s5_str78"] = await run_warm_variant(
            out_root,
            "r1b_underpaint_studio_s5_str78",
            mode="studio",
            use_underpainting=True,
            strength=0.78,
            steps=5,
            cfg_scale=1.0,
            sampling_method="dpm++2m",
            scheduler="ays",
            seed=42,
        )
        variants["r1c_turbo_s4_640x832_ays"] = await run_warm_variant(
            out_root,
            "r1c_turbo_s4_640x832_ays",
            mode="turbo",
            use_underpainting=False,
            steps=4,
            cfg_scale=1.0,
            sampling_method="dpm++2m",
            scheduler="ays",
            seed=42,
        )
    elif phase == "round2":
        variants["r2a_sdapi_studio_s5_768x960"] = await run_warm_variant(
            out_root,
            "r2a_sdapi_studio_s5_768x960",
            mode="studio",
            use_underpainting=False,
            steps=5,
            cfg_scale=1.0,
            sampling_method="dpm++2m",
            scheduler="ays",
            seed=42,
        )
        variants["r2b_sdapi_turbo_s4_640x832"] = await run_warm_variant(
            out_root,
            "r2b_sdapi_turbo_s4_640x832",
            mode="turbo",
            use_underpainting=False,
            steps=4,
            cfg_scale=1.0,
            sampling_method="dpm++2m",
            scheduler="ays",
            seed=42,
        )
        variants["r2c_sdapi_turbo_s5_640x832"] = await run_warm_variant(
            out_root,
            "r2c_sdapi_turbo_s5_640x832",
            mode="turbo",
            use_underpainting=False,
            steps=5,
            cfg_scale=1.0,
            sampling_method="dpm++2m",
            scheduler="ays",
            seed=42,
        )
        variants["r2d_underpaint_sdapi_s6_str76"] = await run_warm_variant(
            out_root,
            "r2d_underpaint_sdapi_s6_str76",
            mode="studio",
            use_underpainting=True,
            strength=0.76,
            steps=6,
            cfg_scale=1.0,
            sampling_method="dpm++2m",
            scheduler="ays",
            seed=42,
        )

    elif phase == "round3":
        variants["r3a_turbo_clean_s4_640x832"] = await run_warm_variant(
            out_root,
            "r3a_turbo_clean_s4_640x832",
            mode="turbo",
            use_underpainting=False,
            steps=4,
            cfg_scale=1.0,
            sampling_method="dpm++2m",
            scheduler="ays",
            seed=42,
        )
        variants["r3b_studio_clean_s6_dpm2mv2"] = await run_warm_variant(
            out_root,
            "r3b_studio_clean_s6_dpm2mv2",
            mode="studio",
            use_underpainting=False,
            steps=6,
            cfg_scale=1.0,
            sampling_method="dpm++2mv2",
            scheduler="ays",
            seed=42,
        )
        variants["r3c_gallery_hires_2pass"] = await run_warm_variant(
            out_root,
            "r3c_gallery_hires_2pass",
            mode="gallery",
            use_underpainting=False,
            steps=4,
            cfg_scale=1.0,
            sampling_method="dpm++2m",
            scheduler="ays",
            seed=42,
        )

    graded = await grade_all_variants(out_root, variants)
    history.update(graded)
    hist_path.write_text(json.dumps(history, indent=2), encoding="utf-8")
    print(f"\nSaved benchmark history -> {hist_path.resolve()}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="1-Hour Pure-Local Portrait Accuracy & Speed Campaign")
    parser.add_argument("--phase", default="round0_and_1", choices=["round0_and_1", "round2", "round3"])
    args = parser.parse_args()
    asyncio.run(main_async(args.phase))


if __name__ == "__main__":
    main()
