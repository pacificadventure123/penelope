from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageStat

DEFAULT_SD_REPO = "Lykon/dreamshaper-xl-v2-turbo"
DEFAULT_SD_FILENAME = "DreamShaperXL_Turbo_v2_1.safetensors"
DEFAULT_SD_SERVER_PORT = 8795

DEFAULT_NEGATIVE_PROMPT = (
    "blurry, low quality, lowres, jpeg artifacts, watermark, signature, text, letters, logo, "
    "frame, border, distorted proportions, deformed wheels, melted shapes, flat vector clipart, "
    "plastic 3d render, oversaturated neon noise, extra limbs, duplicate objects, cropped"
)


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def find_sd_cli() -> Path | None:
    """Locate the local Vulkan stable-diffusion.cpp CLI (`sd-cli.exe` or `sd-cli`)."""
    env_bin = os.environ.get("PENELOPE_SD_CLI", "").strip()
    if env_bin:
        p = Path(env_bin)
        if p.is_file():
            return p

    root = _project_root()
    for cand in (
        root / "tools" / "sd_cpp" / "sd-cli.exe",
        root / "tools" / "sd_cpp" / "sd-cli",
        root / "tools" / "sd_cpp" / "sd.exe",
    ):
        if cand.is_file():
            return cand
    return None


def find_sd_server() -> Path | None:
    """Locate the local Vulkan persistent `sd-server.exe` daemon binary."""
    env_bin = os.environ.get("PENELOPE_SD_SERVER", "").strip()
    if env_bin:
        p = Path(env_bin)
        if p.is_file():
            return p

    root = _project_root()
    for cand in (
        root / "tools" / "sd_cpp" / "sd-server.exe",
        root / "tools" / "sd_cpp" / "sd-server",
    ):
        if cand.is_file():
            return cand
    return None


def find_sd_model() -> Path | None:
    """Locate the cached local SDXL-Turbo single-file checkpoint (strictly offline)."""
    env_model = os.environ.get("PENELOPE_SD_MODEL", "").strip()
    if env_model:
        p = Path(env_model)
        if p.is_file():
            return p

    root = _project_root()
    for folder in (root / "tools" / "sd_cpp" / "models", root / "data" / "models"):
        if folder.is_dir():
            preferred = folder / DEFAULT_SD_FILENAME
            if preferred.is_file():
                return preferred
            for f in sorted(folder.glob("*.safetensors")):
                if f.is_file():
                    return f

    try:
        from huggingface_hub import hf_hub_download

        cached = hf_hub_download(
            repo_id=DEFAULT_SD_REPO,
            filename=DEFAULT_SD_FILENAME,
            local_files_only=True,
        )
        p = Path(cached)
        if p.is_file():
            return p
    except Exception:
        pass
    return None


def is_local_sd_available() -> bool:
    """Return True iff local Vulkan SD binary and `.safetensors` checkpoint exist on disk."""
    return (find_sd_cli() is not None or find_sd_server() is not None) and find_sd_model() is not None


def _round_dim64(val: int, minimum: int = 512, maximum: int = 1536) -> int:
    clamped = max(minimum, min(maximum, int(val)))
    return max(minimum, (clamped // 64) * 64)


def build_sd_server_cmd(
    *,
    sd_server: Path,
    model_path: Path,
    port: int = DEFAULT_SD_SERVER_PORT,
    backend: str = "vulkan0",
    attn_type: str = "flash",
    conv_direct: str = "on",
    conditioning_cache_size: int = 32,
    weight_residency_ttl: int = 180,
) -> list[str]:
    """Build the RX 7800 XT Vulkan-optimized persistent `sd-server` launch command."""
    return [
        str(sd_server),
        "--listen-ip",
        "127.0.0.1",
        "--listen-port",
        str(int(port)),
        "-m",
        str(model_path),
        "--backend",
        backend,
        "--attn-type",
        attn_type,
        "--conv-direct",
        conv_direct,
        "--conditioning-cache-size",
        str(max(0, int(conditioning_cache_size))),
        "--weight-residency-ttl",
        str(int(weight_residency_ttl)),
    ]


def build_sd_extra_args_tag(
    *,
    negative_prompt: str = "",
    steps: int = 5,
    cfg_scale: float = 1.0,
    seed: int = 42,
    sampling_method: str = "dpm++2m",
    scheduler: str = "ays",
    strength: float | None = None,
) -> str:
    """Build the exact nested `<sd_cpp_extra_args>` JSON tag parsed by `sd-server`."""
    payload: dict[str, Any] = {
        "seed": int(seed),
        "sample_params": {
            "sample_steps": max(1, int(steps)),
            "sample_method": sampling_method,
            "scheduler": scheduler,
            "guidance": {"txt_cfg": round(float(cfg_scale), 3)},
        },
    }
    if negative_prompt and float(cfg_scale) > 1.0:
        payload["negative_prompt"] = negative_prompt.strip()
    if strength is not None:
        payload["strength"] = round(max(0.05, min(0.95, float(strength))), 3)
    return f"<sd_cpp_extra_args>{json.dumps(payload, separators=(',', ':'))}</sd_cpp_extra_args>"


def build_sd_img2img_cmd(
    *,
    sd_cli: Path,
    model_path: Path,
    init_img_path: Path,
    out_img_path: Path,
    prompt: str,
    negative_prompt: str = DEFAULT_NEGATIVE_PROMPT,
    width: int = 1152,
    height: int = 576,
    steps: int = 7,
    cfg_scale: float = 2.0,
    strength: float = 0.48,
    seed: int = 42,
    sampling_method: str = "dpm++2m",
    scheduler: str = "karras",
    vae_tiling: bool = True,
    vae_on_cpu: bool = False,
    force_sdxl_vae_conv_scale: bool = False,
) -> list[str]:
    """Build a deterministic `sd-cli` img2img command line."""
    w64 = _round_dim64(width)
    h64 = _round_dim64(height)
    clamped_strength = max(0.05, min(0.95, float(strength)))
    cmd = [
        str(sd_cli),
        "-m",
        str(model_path),
        "-i",
        str(init_img_path),
        "-o",
        str(out_img_path),
        "-p",
        prompt.strip(),
        "-n",
        (negative_prompt or DEFAULT_NEGATIVE_PROMPT).strip(),
        "-W",
        str(w64),
        "-H",
        str(h64),
        "--steps",
        str(max(1, int(steps))),
        "--cfg-scale",
        f"{float(cfg_scale):.2f}",
        "--strength",
        f"{clamped_strength:.2f}",
        "--sampling-method",
        sampling_method,
        "--scheduler",
        scheduler,
        "--seed",
        str(int(seed)),
    ]
    if vae_tiling:
        cmd.append("--vae-tiling")
    if vae_on_cpu:
        cmd.extend(["--backend", "vae=cpu"])
    if force_sdxl_vae_conv_scale:
        cmd.append("--force-sdxl-vae-conv-scale")
    return cmd


def _mean_luma(img: Image.Image) -> float:
    stat = ImageStat.Stat(img.convert("L"))
    return float(stat.mean[0]) if stat.mean else 0.0


class LocalSDServerPool:
    """
    Manages a persistent warm local Vulkan `sd-server.exe` daemon on loopback
    `127.0.0.1:8795` to eliminate the ~5s per-image model reload penalty on RX 7800 XT.
    Safely frees LM Studio VRAM before starting and releases 100% of VRAM on `stop()`.
    """

    def __init__(self, port: int = DEFAULT_SD_SERVER_PORT) -> None:
        self.port = int(port)
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._proc: subprocess.Popen[Any] | None = None
        self._lock = asyncio.Lock()

    async def is_healthy(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                r = await client.get(f"{self.base_url}/v1/models")
                return r.status_code == 200
        except Exception:
            return False

    async def ensure_running(self, *, free_lms_vram: bool = True) -> str:
        async with self._lock:
            if self._proc is not None and self._proc.poll() is None and await self.is_healthy():
                return self.base_url
            if await self.is_healthy():
                return self.base_url

            sd_srv = find_sd_server()
            model = find_sd_model()
            if sd_srv is None or model is None:
                raise FileNotFoundError(
                    "Local Vulkan sd-server.exe or DreamShaperXL_Turbo_v2_1.safetensors checkpoint not found."
                )

            if free_lms_vram:
                try:
                    from backend.llm.lmstudio import LMStudioClient

                    await LMStudioClient().free_vram(stop_server=False)
                except Exception:
                    pass

            cmd = build_sd_server_cmd(sd_server=sd_srv, model_path=model, port=self.port)
            self._proc = subprocess.Popen(
                cmd,
                cwd=str(sd_srv.parent),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for _ in range(80):
                if await self.is_healthy():
                    return self.base_url
                if self._proc.poll() is not None:
                    raise RuntimeError(f"sd-server exited early (rc={self._proc.returncode})")
                await asyncio.sleep(0.2)
            raise RuntimeError("Timed out waiting for local Vulkan sd-server to become ready.")

    async def stop(self) -> None:
        async with self._lock:
            if self._proc is not None:
                try:
                    if self._proc.poll() is None:
                        self._proc.terminate()
                        try:
                            self._proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            self._proc.kill()
                except Exception:
                    pass
                self._proc = None

    async def generate(
        self,
        prompt: str,
        *,
        negative_prompt: str = "",
        width: int = 768,
        height: int = 960,
        steps: int = 5,
        cfg_scale: float = 1.0,
        seed: int = 42,
        sampling_method: str = "dpm++2m",
        scheduler: str = "ays",
        free_lms_vram: bool = True,
        out_path: Path | str | None = None,
        timeout_s: float = 90.0,
    ) -> tuple[Image.Image, dict[str, Any]]:
        url = await self.ensure_running(free_lms_vram=free_lms_vram)
        w64 = _round_dim64(width)
        h64 = _round_dim64(height)
        payload: dict[str, Any] = {
            "prompt": prompt.strip(),
            "negative_prompt": negative_prompt.strip() if float(cfg_scale) > 1.0 else "",
            "width": w64,
            "height": h64,
            "steps": max(1, int(steps)),
            "cfg_scale": round(float(cfg_scale), 3),
            "sampler_name": sampling_method,
            "scheduler": scheduler,
            "seed": int(seed),
            "batch_size": 1,
            "n_iter": 1,
        }
        t0 = time.perf_counter()
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            r = await client.post(f"{url}/sdapi/v1/txt2img", json=payload)
        if r.status_code != 200:
            raise RuntimeError(f"sd-server txt2img HTTP {r.status_code}: {r.text[:400]}")
        b64 = r.json()["images"][0]
        img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
        img.load()
        if img.size != (int(width), int(height)):
            img = img.resize((int(width), int(height)), Image.Resampling.LANCZOS)
        if out_path is not None:
            dest = Path(out_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            img.save(dest, format="PNG")
        elapsed_s = round(time.perf_counter() - t0, 2)
        return img, {
            "backend": "sd-server-vulkan-sdapi",
            "mode": "txt2img",
            "steps": int(steps),
            "cfg_scale": round(float(cfg_scale), 2),
            "seed": int(seed),
            "sampling_method": sampling_method,
            "scheduler": scheduler,
            "render_size": [w64, h64],
            "output_size": list(img.size),
            "elapsed_s": elapsed_s,
        }

    async def refine_img2img(
        self,
        init_image: Image.Image | Path | str,
        prompt: str,
        *,
        negative_prompt: str = "",
        strength: float = 0.78,
        width: int = 768,
        height: int = 960,
        steps: int = 6,
        cfg_scale: float = 1.0,
        seed: int = 42,
        sampling_method: str = "dpm++2m",
        scheduler: str = "ays",
        free_lms_vram: bool = True,
        out_path: Path | str | None = None,
        timeout_s: float = 90.0,
    ) -> tuple[Image.Image, dict[str, Any]]:
        url = await self.ensure_running(free_lms_vram=free_lms_vram)
        src_img = init_image.convert("RGB") if isinstance(init_image, Image.Image) else Image.open(init_image).convert("RGB")
        w64 = _round_dim64(width)
        h64 = _round_dim64(height)
        src_resized = src_img.resize((w64, h64), Image.Resampling.LANCZOS) if src_img.size != (w64, h64) else src_img
        buf = io.BytesIO()
        src_resized.save(buf, format="PNG")
        b64_in = base64.b64encode(buf.getvalue()).decode("ascii")
        clamped_str = round(max(0.05, min(0.95, float(strength))), 3)
        payload: dict[str, Any] = {
            "prompt": prompt.strip(),
            "negative_prompt": negative_prompt.strip() if float(cfg_scale) > 1.0 else "",
            "init_images": [b64_in],
            "denoising_strength": clamped_str,
            "width": w64,
            "height": h64,
            "steps": max(1, int(steps)),
            "cfg_scale": round(float(cfg_scale), 3),
            "sampler_name": sampling_method,
            "scheduler": scheduler,
            "seed": int(seed),
            "batch_size": 1,
            "n_iter": 1,
        }
        t0 = time.perf_counter()
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            r = await client.post(f"{url}/sdapi/v1/img2img", json=payload)
        if r.status_code != 200:
            raise RuntimeError(f"sd-server img2img HTTP {r.status_code}: {r.text[:400]}")
        b64 = r.json()["images"][0]
        img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
        img.load()
        if img.size != (int(width), int(height)):
            img = img.resize((int(width), int(height)), Image.Resampling.LANCZOS)
        if out_path is not None:
            dest = Path(out_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            img.save(dest, format="PNG")
        elapsed_s = round(time.perf_counter() - t0, 2)
        return img, {
            "backend": "sd-server-vulkan-sdapi",
            "mode": "img2img",
            "strength": clamped_str,
            "steps": int(steps),
            "cfg_scale": round(float(cfg_scale), 2),
            "seed": int(seed),
            "sampling_method": sampling_method,
            "scheduler": scheduler,
            "render_size": [w64, h64],
            "output_size": list(img.size),
            "elapsed_s": elapsed_s,
        }


_GLOBAL_SD_POOL: LocalSDServerPool | None = None


def get_sd_server_pool() -> LocalSDServerPool:
    global _GLOBAL_SD_POOL
    if _GLOBAL_SD_POOL is None:
        _GLOBAL_SD_POOL = LocalSDServerPool()
    return _GLOBAL_SD_POOL


async def stop_local_sd_server() -> None:
    if _GLOBAL_SD_POOL is not None:
        await _GLOBAL_SD_POOL.stop()


async def _run_sd_subprocess(cmd: list[str], cwd: Path, timeout_s: float = 180.0) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        out_bytes, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        raise RuntimeError(f"sd-cli timed out after {timeout_s:.0f}s")
    text = (out_bytes or b"").decode("utf-8", errors="replace")
    return int(proc.returncode or 0), text


async def refine_painting_img2img(
    init_image: Image.Image | Path | str,
    prompt: str,
    *,
    negative_prompt: str = DEFAULT_NEGATIVE_PROMPT,
    strength: float = 0.48,
    steps: int = 7,
    cfg_scale: float = 2.0,
    seed: int = 42,
    width: int = 1152,
    height: int = 576,
    sampling_method: str = "dpm++2m",
    scheduler: str = "karras",
    vae_tiling: bool = True,
    vae_on_cpu: bool = False,
    free_vram_first: bool = True,
    out_path: Path | str | None = None,
    timeout_s: float = 180.0,
) -> tuple[Image.Image, dict[str, Any]]:
    """
    100% pure-local Vulkan GPU img2img painterly refinement pass on top of a
    `PenelopePainter` base composition using `stable-diffusion.cpp` + DreamShaperXL Turbo.
    """
    sd_cli = find_sd_cli()
    if sd_cli is None:
        raise FileNotFoundError(
            "Local stable-diffusion.cpp binary not found (expected tools/sd_cpp/sd-cli.exe)."
        )
    model_path = find_sd_model()
    if model_path is None:
        raise FileNotFoundError(
            f"Local SDXL checkpoint not found in cache ({DEFAULT_SD_REPO}/{DEFAULT_SD_FILENAME})."
        )

    if free_vram_first:
        try:
            from backend.llm.lmstudio import LMStudioClient

            await LMStudioClient().free_vram(stop_server=False)
        except Exception:
            pass

    if isinstance(init_image, Image.Image):
        src_img = init_image.convert("RGB")
    else:
        src_img = Image.open(init_image).convert("RGB")
    orig_size = src_img.size

    t0 = time.perf_counter()
    used_vae_fallback = False
    with tempfile.TemporaryDirectory(prefix="penelope_sd_") as tmpdir:
        tmp = Path(tmpdir)
        in_png = tmp / "init.png"
        out_png = tmp / "refined.png"
        src_img.save(in_png, format="PNG")

        cmd = build_sd_img2img_cmd(
            sd_cli=sd_cli,
            model_path=model_path,
            init_img_path=in_png,
            out_img_path=out_png,
            prompt=prompt,
            negative_prompt=negative_prompt,
            width=width,
            height=height,
            steps=steps,
            cfg_scale=cfg_scale,
            strength=strength,
            seed=seed,
            sampling_method=sampling_method,
            scheduler=scheduler,
            vae_tiling=vae_tiling,
            vae_on_cpu=vae_on_cpu,
        )
        rc, log_text = await _run_sd_subprocess(cmd, cwd=sd_cli.parent, timeout_s=timeout_s)
        if rc != 0 or not out_png.is_file():
            raise RuntimeError(f"sd-cli failed (rc={rc}): {log_text[-800:]}")

        refined = Image.open(out_png).convert("RGB")
        if _mean_luma(refined) < 4.0 and not vae_on_cpu:
            used_vae_fallback = True
            cmd_fb = build_sd_img2img_cmd(
                sd_cli=sd_cli,
                model_path=model_path,
                init_img_path=in_png,
                out_img_path=out_png,
                prompt=prompt,
                negative_prompt=negative_prompt,
                width=width,
                height=height,
                steps=steps,
                cfg_scale=cfg_scale,
                strength=strength,
                seed=seed,
                sampling_method=sampling_method,
                scheduler=scheduler,
                vae_tiling=vae_tiling,
                vae_on_cpu=True,
                force_sdxl_vae_conv_scale=True,
            )
            rc, log_text = await _run_sd_subprocess(cmd_fb, cwd=sd_cli.parent, timeout_s=timeout_s)
            if rc != 0 or not out_png.is_file():
                raise RuntimeError(f"sd-cli VAE fallback failed (rc={rc}): {log_text[-800:]}")
            refined = Image.open(out_png).convert("RGB")

        refined.load()

    if refined.size != orig_size:
        refined = refined.resize(orig_size, Image.Resampling.LANCZOS)

    if out_path is not None:
        dest = Path(out_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        refined.save(dest, format="PNG")

    elapsed_s = round(time.perf_counter() - t0, 2)
    meta = {
        "backend": "stable-diffusion.cpp-vulkan",
        "model": model_path.name,
        "strength": round(float(strength), 2),
        "steps": int(steps),
        "cfg_scale": round(float(cfg_scale), 2),
        "seed": int(seed),
        "sampling_method": sampling_method,
        "scheduler": scheduler,
        "render_size": [_round_dim64(width), _round_dim64(height)],
        "output_size": list(refined.size),
        "vae_cpu_fallback": used_vae_fallback or vae_on_cpu,
        "elapsed_s": elapsed_s,
    }
    return refined, meta
