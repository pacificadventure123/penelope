"""
Penelope Private 3D AI Server (Google Colab A100/L4/T4 GPU over Encrypted Tailscale).
Runs 100% ungated open-source Text-to-3D & Image-to-3D:
  Stage 1: SG161222/RealVisXL_V4.0_Lightning (1024x1024 studio product photo in ~1.8s on A100)
  Stage 2: rembg foreground cutout + tencent/Hunyuan3D-2 (300k-500k triangle sculpted .GLB in ~10s)
Penelope CAD Studio automatically discovers this server at http://<colab-tailscale-ip>:7860/health
even when Online Web Access is OFF (100% private Tailscale VPN, zero HuggingFace ZeroGPU quotas!).
"""
from __future__ import annotations

import base64
import gc
import io
import json
import os
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, "/content/Hunyuan3D-2")

import torch
from fastapi import FastAPI, HTTPException
from PIL import Image
from pydantic import BaseModel

app = FastAPI(title="Penelope Private Colab A100 3D AI Server")
_LOCK = threading.Lock()
_IMG_PIPE = None
_SHAPE_PIPE = None
_REMBG_SESS = None


def _ensure_vram_gb(needed_gb: float = 14.0) -> None:
    if not torch.cuda.is_available():
        return
    free_b, _ = torch.cuda.mem_get_info()
    if free_b / (1024**3) >= needed_gb:
        return
    try:
        ps = json.loads(urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=2).read().decode())
        for m in ps.get("models", []):
            req = urllib.request.Request(
                "http://127.0.0.1:11434/api/generate",
                data=json.dumps({"model": m["name"], "keep_alive": 0}).encode(),
                headers={"Content-Type": "application/json"},
            )
            urllib.request.urlopen(req, timeout=5).read()
    except Exception:
        pass
    gc.collect()
    torch.cuda.empty_cache()


def _get_img_pipe():
    global _IMG_PIPE
    if _IMG_PIPE is None:
        from diffusers import AutoPipelineForText2Image, DPMSolverMultistepScheduler

        pipe = AutoPipelineForText2Image.from_pretrained(
            "SG161222/RealVisXL_V4.0_Lightning",
            torch_dtype=torch.float16,
            variant="fp16",
        )
        pipe.scheduler = DPMSolverMultistepScheduler.from_config(
            pipe.scheduler.config,
            algorithm_type="sde-dpmsolver++",
            use_karras_sigmas=True,
        )
        pipe.to("cuda", dtype=torch.float16)
        pipe.set_progress_bar_config(disable=True)
        _IMG_PIPE = pipe
    return _IMG_PIPE


def _get_shape_pipe():
    global _SHAPE_PIPE
    if _SHAPE_PIPE is None:
        from hy3dgen.shapegen import Hunyuan3DDiTFlowMatchingPipeline

        _SHAPE_PIPE = Hunyuan3DDiTFlowMatchingPipeline.from_pretrained(
            "tencent/Hunyuan3D-2",
            subfolder="hunyuan3d-dit-v2-0",
            variant="fp16",
            device="cuda",
        )
    return _SHAPE_PIPE


def _remove_bg(pil_img: Image.Image) -> Image.Image:
    global _REMBG_SESS
    from rembg import new_session, remove

    if _REMBG_SESS is None:
        _REMBG_SESS = new_session("u2net")
    rgba = remove(pil_img.convert("RGB"), session=_REMBG_SESS).convert("RGBA")
    bbox = rgba.getbbox()
    if bbox:
        rgba = rgba.crop(bbox)
    w, h = rgba.size
    side = int(max(w, h) * 1.18)
    canvas = Image.new("RGBA", (side, side), (255, 255, 255, 0))
    canvas.paste(rgba, ((side - w) // 2, (side - h) // 2), rgba)
    return canvas


def _build_studio_prompt(raw: str) -> str:
    clean = " ".join((raw or "").strip().split())
    short = " ".join(clean.split()[:26])
    return (
        f"studio product photo of {short}, 3/4 front angle, whole complete object centered, "
        "pure seamless white background, sharp realistic detail, studio lighting"
    )


class Gen3DRequest(BaseModel):
    prompt: str = ""
    image_b64: str | None = None
    steps: int = 25
    octree_resolution: int = 256
    seed: int = 42


@app.get("/health")
def health():
    gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu"
    free_gb = round(torch.cuda.mem_get_info()[0] / (1024**3), 1) if torch.cuda.is_available() else 0.0
    total_gb = round(torch.cuda.mem_get_info()[1] / (1024**3), 1) if torch.cuda.is_available() else 0.0
    return {
        "ok": True,
        "service": "penelope-colab-3d",
        "gpu": gpu,
        "vram_free_gb": free_gb,
        "vram_total_gb": total_gb,
        "models": ["SG161222/RealVisXL_V4.0_Lightning", "tencent/Hunyuan3D-2"],
        "img_loaded": _IMG_PIPE is not None,
        "shape_loaded": _SHAPE_PIPE is not None,
    }


@app.post("/generate_3d")
def generate_3d(req: Gen3DRequest):
    if not req.prompt.strip() and not req.image_b64:
        raise HTTPException(status_code=400, detail="Provide prompt or image_b64.")
    t0 = time.perf_counter()
    with _LOCK:
        try:
            _ensure_vram_gb(16.0)
            if req.image_b64:
                ref_img = Image.open(io.BytesIO(base64.b64decode(req.image_b64))).convert("RGB")
            else:
                img_pipe = _get_img_pipe()
                gen = torch.Generator("cuda").manual_seed(int(req.seed))
                studio_p = _build_studio_prompt(req.prompt)
                neg_p = "cropped, cut off, multiple views, collage, blurry, deformed, cartoon, text, watermark, dark background, pedestal, stand"
                with torch.amp.autocast("cuda", dtype=torch.float16):
                    ref_img = img_pipe(
                        prompt=studio_p,
                        negative_prompt=neg_p,
                        width=1024,
                        height=1024,
                        num_inference_steps=6,
                        guidance_scale=2.0,
                        generator=gen,
                    ).images[0]
                gc.collect()
                torch.cuda.empty_cache()

            ref_buf = io.BytesIO()
            ref_img.save(ref_buf, format="PNG")
            ref_png_bytes = ref_buf.getvalue()

            clean_rgba = _remove_bg(ref_img)

            shape_pipe = _get_shape_pipe()
            with torch.amp.autocast("cuda", dtype=torch.float16):
                mesh = shape_pipe(
                    image=clean_rgba,
                    num_inference_steps=max(10, min(int(req.steps), 50)),
                    octree_resolution=max(128, min(int(req.octree_resolution), 384)),
                    generator=torch.Generator("cuda").manual_seed(int(req.seed)),
                )[0]
            gc.collect()
            torch.cuda.empty_cache()

            out_path = Path(tempfile.mkdtemp()) / "penelope_a100_sculpt.glb"
            mesh.export(str(out_path))
            glb_bytes = out_path.read_bytes()
            elapsed = round(time.perf_counter() - t0, 2)
            gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu"
            return {
                "ok": True,
                "glb_b64": base64.b64encode(glb_bytes).decode("ascii"),
                "ref_png_b64": base64.b64encode(ref_png_bytes).decode("ascii"),
                "elapsed_s": elapsed,
                "gpu": gpu,
                "engine": f"Colab Private {gpu} (RealVisXL-Lightning -> Hunyuan3D-2)",
            }
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Colab 3D generation failed: {e}")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "7860")))
