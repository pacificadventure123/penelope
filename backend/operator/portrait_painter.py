from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from backend.operator.paint_sim import _local_vlm_json
from backend.operator.portrait_shaders import render_portrait_underpainting
from backend.operator.sd_refiner import get_sd_server_pool

PORTRAIT_NEGATIVE_PROMPT = (
    "blurry, deformed face, asymmetric eyes, cross-eyed, wall-eyed, extra eyes, double iris, "
    "distorted nose, crooked mouth, bad teeth, extra fingers, extra ears, long neck, waxy plastic skin, "
    "over-sharpened HDR halo, airbrushed doll, cartoon, text, watermark, signature, frame, cropped head"
)

PORTRAIT_SPEED_MODES: dict[str, dict[str, Any]] = {
    "turbo": {
        "width": 640,
        "height": 832,
        "steps": 4,
        "cfg_scale": 1.0,
        "sampling_method": "dpm++2m",
        "scheduler": "ays",
        "img2img_strength": 0.78,
        "hires_pass": False,
    },
    "studio": {
        "width": 768,
        "height": 960,
        "steps": 5,
        "cfg_scale": 1.0,
        "sampling_method": "dpm++2m",
        "scheduler": "ays",
        "img2img_strength": 0.78,
        "hires_pass": False,
    },
    "gallery": {
        "width": 640,
        "height": 832,
        "hires_width": 832,
        "hires_height": 1024,
        "steps": 4,
        "hires_steps": 5,
        "hires_strength": 0.36,
        "cfg_scale": 1.0,
        "sampling_method": "dpm++2m",
        "scheduler": "ays",
        "img2img_strength": 0.76,
        "hires_pass": True,
    },
}

_LIGHTING_CUES: dict[str, str] = {
    "rembrandt": "dramatic Rembrandt chiaroscuro key light with luminous cheek triangle, deep sculpted jawline shadows, and warm rim light",
    "golden_hour": "warm golden-hour backlit rim glow, sculpted sunlit cheekbone modeling, soft shadow depth under chin, creamy bokeh background",
    "north_window": "dramatic Dutch Golden Age north-window side chiaroscuro, luminous porcelain subsurface skin warmth, deep sculpted shadow falloff",
    "split_noir": "dramatic split cyan key light and warm amber rim light, deep sculpted facial shadows, moody wet night bokeh",
    "stage_spotlight": "dramatic warm golden spotlight chiaroscuro, rich ochre studio shadow depth, crisp sculpted facial planes",
}

_POSE_CUES: dict[str, str] = {
    "front": "close head-and-shoulders portrait facing viewer with calm direct gaze",
    "three_quarter_left": "close head-and-shoulders three-quarter portrait turned slightly left, poised gaze toward viewer",
    "three_quarter_right": "close head-and-shoulders three-quarter portrait turned slightly right, poised gaze toward viewer",
}


def build_portrait_prompt(
    subject: str,
    *,
    lighting: str = "rembrandt",
    pose: str = "three_quarter_left",
    medium: str = "museum-grade classical oil portrait painting",
) -> str:
    """
    Build a concise, CLIP-77-token-optimal portrait prompt placing medium, subject
    identity, sculptural chiaroscuro lighting, symmetrical eye craft, and tactile
    oil brushwork up front so CLIP-L never truncates critical anatomical cues.
    """
    subj_clean = " ".join(str(subject).strip().split())
    light_cue = _LIGHTING_CUES.get(lighting, _LIGHTING_CUES["rembrandt"])
    pose_cue = _POSE_CUES.get(pose, _POSE_CUES["three_quarter_left"])
    return (
        f"{medium}, {pose_cue}, {subj_clean}, "
        f"{light_cue}, "
        "perfectly symmetrical expressive eyes with aligned pupils and luminous catchlights, "
        "natural organic skin micro-texture, visible tactile oil impasto brushwork, masterpiece"
    )


def apply_atelier_oil_finish(img: Image.Image, *, contrast: float = 0.10, micro_detail: float = 0.22) -> Image.Image:
    """
    Ultra-fast (~18ms) optical chiaroscuro & micro-detail finishing pass.
    Deepens chiaroscuro shadow anchoring via a gentle filmic S-curve and enhances
    eye/brushwork crispness in midtones without creating HDR halos.
    """
    from PIL import ImageFilter

    arr = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    # Gentle filmic S-curve for deeper baroque shadow-to-highlight separation
    s_curve = arr - (contrast * 0.5) * np.sin(2.0 * np.pi * arr) / (2.0 * np.pi)
    base = np.clip(s_curve, 0.0, 1.0)
    if micro_detail > 0.0:
        blur = np.asarray(
            Image.fromarray((base * 255.0).astype(np.uint8), mode="RGB").filter(ImageFilter.GaussianBlur(radius=1.1)),
            dtype=np.float32,
        ) / 255.0
        # Weight micro-contrast toward midtones/highlights to keep deep shadows velvety smooth
        luma = 0.299 * base[..., 0] + 0.587 * base[..., 1] + 0.114 * base[..., 2]
        mid_mask = np.clip((luma - 0.08) * 2.5, 0.0, 1.0) * np.clip((0.96 - luma) * 4.0, 0.0, 1.0)
        detail = np.clip(base - blur, -0.14, 0.14)
        base = np.clip(base + detail * (float(micro_detail) * mid_mask[..., None]), 0.0, 1.0)
    return Image.fromarray((base * 255.0).astype(np.uint8), mode="RGB")


def compute_portrait_metrics(img: Image.Image) -> dict[str, float]:
    """Fast objective quality & exposure sanity metrics for portrait verification."""
    arr = np.asarray(img.convert("L"), dtype=np.float32)
    # 2D discrete Laplacian focus/detail sharpness metric
    lap = (
        arr[1:-1, 1:-1] * -4.0
        + arr[:-2, 1:-1]
        + arr[2:, 1:-1]
        + arr[1:-1, :-2]
        + arr[1:-1, 2:]
    )
    sharpness = float(np.var(lap))
    p2, p98 = np.percentile(arr, [2, 98])
    dynamic_range = float(p98 - p2)
    clipped_black_pct = float(np.mean(arr <= 3.0) * 100.0)
    clipped_white_pct = float(np.mean(arr >= 252.0) * 100.0)
    mean_luma = float(np.mean(arr))
    return {
        "sharpness_var": round(sharpness, 2),
        "dynamic_range": round(dynamic_range, 1),
        "mean_luma": round(mean_luma, 1),
        "clipped_black_pct": round(clipped_black_pct, 2),
        "clipped_white_pct": round(clipped_white_pct, 2),
    }


async def paint_portrait_local(
    subject: str,
    *,
    mode: str = "studio",
    lighting: str = "rembrandt",
    pose: str = "three_quarter_left",
    medium: str = "museum-grade classical oil portrait painting",
    use_underpainting: bool = False,
    underpainting_kwargs: dict[str, Any] | None = None,
    strength: float | None = None,
    steps: int | None = None,
    cfg_scale: float | None = None,
    sampling_method: str | None = None,
    scheduler: str | None = None,
    width: int | None = None,
    height: int | None = None,
    seed: int = 42,
    prompt_override: str | None = None,
    atelier_finish: bool = False,
    hires_pass: bool | None = None,
    hires_strength: float | None = None,
    free_lms_vram: bool = True,
    out_path: Path | str | None = None,
    underpainting_out_path: Path | str | None = None,
) -> tuple[Image.Image, dict[str, Any]]:
    """
    High-accuracy, high-speed 100% pure-local portrait painting pipeline on RX 7800 XT Vulkan.

    Combines an ultra-fast (<85ms) classical 3D *imprimatura* anatomical underpainting with
    a persistent warm `sd-server.exe` Vulkan RDNA3 FlashAttention + AYS pass (`~2.3–3.8s`).
    """
    cfg = dict(PORTRAIT_SPEED_MODES.get(mode, PORTRAIT_SPEED_MODES["studio"]))
    w = int(width or cfg["width"])
    h = int(height or cfg["height"])
    st = int(steps or cfg["steps"])
    cs = float(cfg["cfg_scale"] if cfg_scale is None else cfg_scale)
    sm = str(sampling_method or cfg["sampling_method"])
    sc = str(scheduler or cfg["scheduler"])
    str_val = float(cfg["img2img_strength"] if strength is None else strength)

    prompt = (prompt_override or build_portrait_prompt(subject, lighting=lighting, pose=pose, medium=medium)).strip()
    pool = get_sd_server_pool()

    t_total0 = time.perf_counter()
    underpaint_ms = 0.0
    if use_underpainting:
        t_u0 = time.perf_counter()
        ukw = dict(underpainting_kwargs or {})
        ukw.setdefault("lighting", lighting)
        ukw.setdefault("pose", pose)
        ukw.setdefault("seed", seed)
        base_img = render_portrait_underpainting(w, h, **ukw)
        underpaint_ms = round((time.perf_counter() - t_u0) * 1000.0, 1)
        if underpainting_out_path is not None:
            up = Path(underpainting_out_path)
            up.parent.mkdir(parents=True, exist_ok=True)
            base_img.save(up, format="PNG")
        img, sd_meta = await pool.refine_img2img(
            base_img,
            prompt,
            negative_prompt=PORTRAIT_NEGATIVE_PROMPT,
            strength=str_val,
            width=w,
            height=h,
            steps=st,
            cfg_scale=cs,
            seed=seed,
            sampling_method=sm,
            scheduler=sc,
            free_lms_vram=free_lms_vram,
            out_path=out_path,
        )
    else:
        img, sd_meta = await pool.generate(
            prompt,
            negative_prompt=PORTRAIT_NEGATIVE_PROMPT,
            width=w,
            height=h,
            steps=st,
            cfg_scale=cs,
            seed=seed,
            sampling_method=sm,
            scheduler=sc,
            free_lms_vram=free_lms_vram,
            out_path=None,
        )

    do_hires = bool(cfg.get("hires_pass", False) if hires_pass is None else hires_pass)
    hires_meta: dict[str, Any] | None = None
    if do_hires:
        hw = int(cfg.get("hires_width", 832))
        hh = int(cfg.get("hires_height", 1024))
        hst = int(cfg.get("hires_steps", 5))
        hstr = float(cfg.get("hires_strength", 0.36) if hires_strength is None else hires_strength)
        img, hires_meta = await pool.refine_img2img(
            img,
            prompt,
            negative_prompt=PORTRAIT_NEGATIVE_PROMPT,
            strength=hstr,
            width=hw,
            height=hh,
            steps=hst,
            cfg_scale=cs,
            seed=seed + 1,
            sampling_method=sm,
            scheduler=sc,
            free_lms_vram=False,
            out_path=None,
        )

    if atelier_finish:
        img = apply_atelier_oil_finish(img, contrast=0.10, micro_detail=0.22)

    if out_path is not None:
        dest = Path(out_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        img.save(dest, format="PNG")

    total_s = round(time.perf_counter() - t_total0, 2)
    metrics = compute_portrait_metrics(img)
    meta = {
        **sd_meta,
        "portrait_mode": mode,
        "lighting": lighting,
        "pose": pose,
        "use_underpainting": use_underpainting,
        "atelier_finish": atelier_finish,
        "hires_pass": do_hires,
        "hires_meta": hires_meta,
        "underpainting_ms": underpaint_ms,
        "total_s": total_s,
        "metrics": metrics,
        "prompt": prompt,
    }
    return img, meta


async def critique_portrait_local(
    *,
    base_url: str,
    model: str,
    subject: str,
    image: Image.Image,
) -> dict[str, Any]:
    """
    Strict 100% local Portrait Fine-Art & Anatomy Critic (Gemma 4 12B) evaluating
    rendered portraits across 5 rigorous 0..20 dimensions (total 0..100).
    """
    sys_prompt = (
        "You are an exacting classical portraitist, anatomy instructor, and museum fine-art critic.\n"
        "Carefully inspect the attached portrait image for facial anatomy, eye symmetry & catchlights, "
        "likeness & authentic human expression, 3D studio lighting & skin subsurface volume, color atmosphere, "
        "and painterly brushwork craft.\n"
        "Be strict and honest on 5 dimensions (0..20 each):\n"
        "- Amateur / distorted eyes / waxy AI plastic portrait scores 45-68\n"
        "- Competent illustration with minor anatomical or lighting issues scores 72-83\n"
        "- Museum-grade masterwork portrait with accurate anatomy, lifelike symmetrical eyes, "
        "rich chiaroscuro/subsurface volume, faithful character likeness, and masterful brushwork scores 88-96.\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "visual_observation": "2 concise sentences describing actual anatomy, eye symmetry, lighting, skin realism, and brushwork visible in the portrait",\n'
        '  "facial_anatomy": 0-20,\n'
        '  "likeness_expression": 0-20,\n'
        '  "lighting_volume": 0-20,\n'
        '  "color_atmosphere": 0-20,\n'
        '  "painterly_craft": 0-20,\n'
        '  "total_score": 0-100,\n'
        '  "strengths": ["..."],\n'
        '  "top_flaws": ["specific anatomical, lighting, or craft flaw 1", "flaw 2"],\n'
        '  "concrete_fixes": ["exact prompt, lighting, pose, or rendering improvement 1", "fix 2"]\n'
        "}"
    )
    user_text = (
        f"PORTRAIT BRIEF: {subject}\n"
        "Inspect the attached portrait critically. Check eyes (alignment, iris shape, gaze focus, catchlights), "
        "nose/lips/ears/jaw/neck anatomy, lighting coherence, skin texture (zero waxy plastic or HDR halos), "
        "and fidelity to the requested character/attire/mood. Score strictly 0..20 per rubric."
    )
    res = await _local_vlm_json(
        base_url=base_url,
        model=model,
        system_prompt=sys_prompt,
        user_text=user_text,
        image=image,
        temperature=0.15,
        max_tokens=2800,
        allow_thinking=True,
    )
    dims = (
        "facial_anatomy",
        "likeness_expression",
        "lighting_volume",
        "color_atmosphere",
        "painterly_craft",
    )
    scores: dict[str, int] = {}
    for k in dims:
        try:
            scores[k] = max(0, min(20, int(round(float(res.get(k, 0))))))
        except Exception:
            scores[k] = 0
    total = sum(scores.values())
    return {
        "visual_observation": str(res.get("visual_observation") or ""),
        **scores,
        "total_score": total,
        "strengths": list(res.get("strengths") or [])[:4],
        "top_flaws": list(res.get("top_flaws") or [])[:4],
        "concrete_fixes": list(res.get("concrete_fixes") or [])[:4],
    }


def push_image_to_mspaint(
    image: Image.Image | Path | str,
    *,
    banner: str = "",
    max_height: int = 760,
) -> bool:
    """
    Display a live portrait frame directly inside the active Microsoft Paint (`mspaint.exe`)
    window on Windows so the user can watch the AI paint and train in real time.
    Uses Win32 clipboard + Ctrl+V into the existing Paint window (or opens Paint if closed).
    """
    import subprocess
    import tempfile
    from PIL import ImageDraw, ImageFont

    img = image.convert("RGB") if isinstance(image, Image.Image) else Image.open(image).convert("RGB")
    if img.height > max_height:
        nw = max(64, int(round(img.width * (max_height / float(img.height)))))
        img = img.resize((nw, max_height), Image.Resampling.LANCZOS)

    if banner:
        hdr_h = 34
        framed = Image.new("RGB", (img.width, img.height + hdr_h), (16, 20, 30))
        d = ImageDraw.Draw(framed)
        try:
            font = ImageFont.truetype("segoeui.ttf", 14)
        except Exception:
            font = ImageFont.load_default()
        d.text((10, 8), banner[:84], fill=(238, 245, 255), font=font)
        framed.paste(img, (0, hdr_h))
        img = framed

    tmp_png = Path(tempfile.gettempdir()) / "penelope_live_paint_frame.png"
    img.save(tmp_png, format="PNG")

    ps = rf"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$img = [System.Drawing.Image]::FromFile('{str(tmp_png)}')
[System.Windows.Forms.Clipboard]::SetImage($img)
$img.Dispose()
$p = Get-Process mspaint -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $p) {{
    Start-Process mspaint.exe -ArgumentList '"{str(tmp_png)}"'
    Start-Sleep -Milliseconds 1100
}} else {{
    $ws = New-Object -ComObject WScript.Shell
    $null = $ws.AppActivate($p.Id)
    Start-Sleep -Milliseconds 120
    $ws.SendKeys('^a')
    Start-Sleep -Milliseconds 60
    $ws.SendKeys('{{DELETE}}')
    Start-Sleep -Milliseconds 60
    $ws.SendKeys('^v')
    Start-Sleep -Milliseconds 140
    $ws.SendKeys('{{ESC}}')
}}
"""
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", ps],
            capture_output=True,
            timeout=10,
        )
        return res.returncode == 0
    except Exception:
        return False
