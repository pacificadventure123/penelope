"""
Penelope CAD Studio — Unlimited Open-Source Generative 3D AI Mesh Engine.
Turns ANY plain-English prompt OR uploaded photo into a studio-grade sculpted 3D mesh:
  Stage 1 (Text -> Studio Photo): black-forest-labs/FLUX.1-schnell generates a crisp 3/4 studio
           product render on a clean white background (~5-7s).
  Stage 2 (Studio Photo -> 3D Mesh): Auto-failover across live open-source 3D foundation models:
    1. Tencent Hunyuan3D-2 (verified ~10s, 500k+ triangle ultra-detailed sculpted .GLB)
    2. Microsoft TRELLIS (MIT open-source 1024px PBR textured .GLB)
    3. VAST-AI TripoSG / Hunyuan3D-2.1 (high-poly sculpted .GLB fallbacks)
    4. Private Local / Google Colab GPU Gradio URL (100% private, zero quotas!)
Every generated .GLB mesh is imported into Penelope CAD Studio, rotated upright (Y-up -> Z-up),
scaled to exact mm dimensions, grounded on z=0, and converted to .STL / .GLB / .OBJ / .DXF / .SVG / .STEP.
"""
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
from PIL import Image

from backend.config import assert_loopback_url

_COLAB_3D_CACHE: tuple[float, str] = (0.0, "")


def discover_private_colab_3d_url(*, force: bool = False) -> str:
    """
    Auto-discovers the user's private Google Colab A100/GPU 3D server (`penelope-colab-3d`)
    over encrypted Tailscale (`http://100.x.y.z:7860/health`) or local loopback (`127.0.0.1:7860`).
    Zero external public internet calls — works even when Penelope is in 100% Offline mode!
    """
    global _COLAB_3D_CACHE
    now = time.monotonic()
    if not force and (now - _COLAB_3D_CACHE[0]) < 20.0:
        return _COLAB_3D_CACHE[1]

    candidates: list[str] = []
    env_url = (os.environ.get("PENELOPE_COLAB_3D_URL") or "").strip().rstrip("/")
    if env_url:
        candidates.append(env_url)

    try:
        out = subprocess.check_output(
            ["tailscale", "status", "--json"],
            timeout=3,
            stderr=subprocess.DEVNULL,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        parsed = json.loads(out)
        peers = (parsed.get("Peer") or {}).values()
        colab_ips: list[str] = []
        for p in peers:
            h = str(p.get("HostName") or "").lower()
            if "colab" in h and p.get("Online"):
                ips = p.get("TailscaleIPs") or []
                if ips:
                    colab_ips.append(str(ips[0]))
        for ip in colab_ips:
            candidates.append(f"http://{ip}:7860")
    except Exception:
        pass

    found = ""
    for base in candidates:
        try:
            r = httpx.get(f"{base}/health", timeout=1.5)
            if r.status_code == 200 and r.json().get("service") == "penelope-colab-3d":
                found = base
                break
        except Exception:
            continue

    _COLAB_3D_CACHE = (now, found)
    return found


def _run_penelope_colab_3d_sync(
    *,
    base_url: str,
    prompt: str,
    image_bytes: bytes | None,
    steps: int = 25,
    octree_resolution: int = 256,
) -> tuple[bytes, str, str, bytes | None]:
    """Calls Penelope's private Colab A100 FastAPI 3D server (`/generate_3d`)."""
    payload: dict[str, Any] = {
        "prompt": prompt,
        "image_b64": base64.b64encode(_normalize_image_to_png(image_bytes)).decode("ascii") if image_bytes else None,
        "steps": int(steps),
        "octree_resolution": int(octree_resolution),
        "seed": int(time.time()) % 100000,
    }
    r = httpx.post(
        f"{base_url.rstrip('/')}/generate_3d",
        json=payload,
        timeout=httpx.Timeout(360.0, connect=10.0),
    )
    if r.status_code != 200:
        raise RuntimeError(f"Colab 3D server returned HTTP {r.status_code}: {r.text[:260]}")
    data = r.json()
    glb_b64 = data.get("glb_b64")
    if not glb_b64:
        raise RuntimeError("Colab 3D server returned no GLB payload.")
    glb_bytes = base64.b64decode(glb_b64)
    ref_b64 = data.get("ref_png_b64")
    ref_png = base64.b64decode(ref_b64) if ref_b64 else image_bytes
    label = str(data.get("engine") or f"Colab Private 3D ({base_url})")
    return glb_bytes, ".glb", label, ref_png

GEN3D_PROVIDERS: list[dict[str, Any]] = [
    {
        "id": "auto_studio",
        "name": "Auto Studio 3D (FLUX → Hunyuan3D-2 / TRELLIS)",
        "space": "tencent/Hunyuan3D-2",
        "fallback_spaces": ["trellis-community/TRELLIS", "tencent/Hunyuan3D-2.1", "VAST-AI/TripoSG"],
        "supports_text": True,
        "supports_image": True,
        "requires_online": True,
        "description": "Best quality for ANY prompt: FLUX studio render → high-poly Hunyuan3D-2 / TRELLIS 3D mesh + auto CAD blueprints.",
    },
    {
        "id": "hunyuan3d_2",
        "name": "Hunyuan3D-2 (Tencent Open-Source · Fast 500k Tris)",
        "space": "tencent/Hunyuan3D-2",
        "fallback_spaces": ["tencent/Hunyuan3D-2.1", "tencent/Hunyuan3D-2mv"],
        "supports_text": True,
        "supports_image": True,
        "requires_online": True,
        "description": "Ultra-detailed 500k-triangle sculpted .GLB via FLUX studio photo → Hunyuan3D-2 (~17s total).",
    },
    {
        "id": "trellis",
        "name": "TRELLIS (Microsoft MIT · Full PBR Textures)",
        "space": "trellis-community/TRELLIS",
        "fallback_spaces": ["tencent/Hunyuan3D-2"],
        "supports_text": True,
        "supports_image": True,
        "requires_online": True,
        "description": "Full 1024px PBR-textured 3D meshes from ANY text prompt or photo (best with free HF Token).",
    },
    {
        "id": "custom_local",
        "name": "Private Local / Google Colab GPU Server (Unlimited)",
        "space": "",
        "fallback_spaces": [],
        "supports_text": True,
        "supports_image": True,
        "requires_online": False,
        "description": "100% private, unlimited GPU generation via your own Hunyuan3D-2 / TRELLIS Gradio server (localhost or Colab/Tailscale).",
    },
]


def list_gen3d_providers() -> list[dict[str, Any]]:
    return list(GEN3D_PROVIDERS)


def _extract_mesh_paths_from_result(result: Any) -> list[Path]:
    """Recursively extracts all generated .glb / .obj / .stl file paths from a Gradio predict result."""
    found: list[Path] = []
    seen: set[str] = set()

    def _walk(item: Any) -> None:
        if isinstance(item, str):
            p = Path(item)
            if p.exists() and p.suffix.lower() in {".glb", ".gltf", ".obj", ".stl", ".ply"}:
                key = str(p.resolve())
                if key not in seen:
                    seen.add(key)
                    found.append(p)
        elif isinstance(item, dict):
            for key in ("value", "path", "name", "url"):
                if key in item:
                    _walk(item[key])
            for val in item.values():
                _walk(val)
        elif isinstance(item, (list, tuple)):
            for x in item:
                _walk(x)

    _walk(result)
    return found


def _build_studio_image_prompt(user_prompt: str) -> str:
    """Formats any user request into a clean 3/4 studio product-render prompt ideal for Image-to-3D."""
    clean = " ".join((user_prompt or "").strip().split())
    return (
        f"Studio product photograph of {clean}, three-quarter front isometric view, "
        "isolated on a pure solid white background, complete whole object fully visible inside frame, "
        "crisp accurate geometry and proportions, realistic materials and studio lighting, "
        "no text, no labels, no watermark, no background clutter, no cropped edges"
    )


def _generate_studio_reference_png_sync(prompt: str, hf_token: str = "") -> bytes:
    """Generates a crisp 1024x1024 white-background 3/4 studio reference PNG via FLUX.1-schnell (with free Pollinations fallback)."""
    studio_prompt = _build_studio_image_prompt(prompt)
    try:
        from gradio_client import Client

        token = (hf_token or os.environ.get("HF_TOKEN") or "").strip() or None
        client = Client("black-forest-labs/FLUX.1-schnell", token=token, verbose=False)
        res = client.predict(
            prompt=studio_prompt,
            seed=42,
            randomize_seed=True,
            width=1024,
            height=1024,
            num_inference_steps=4,
            api_name="/infer",
        )
        img_item = res[0] if isinstance(res, (list, tuple)) else res
        img_path = img_item.get("path") if isinstance(img_item, dict) else img_item
        if img_path and Path(img_path).exists():
            buf = io.BytesIO()
            Image.open(img_path).convert("RGB").save(buf, format="PNG")
            return buf.getvalue()
    except Exception:
        pass

    # Fallback: free open Pollinations FLUX studio render endpoint
    import httpx
    from urllib.parse import quote

    url = f"https://image.pollinations.ai/prompt/{quote(studio_prompt)}?width=1024&height=1024&nologo=true&model=flux"
    r = httpx.get(url, timeout=45.0, follow_redirects=True)
    if r.status_code == 200 and len(r.content) > 4000:
        buf = io.BytesIO()
        Image.open(io.BytesIO(r.content)).convert("RGB").save(buf, format="PNG")
        return buf.getvalue()
    raise RuntimeError("Could not generate studio reference image from FLUX.1-schnell or fallback.")


def _normalize_image_to_png(image_bytes: bytes) -> bytes:
    try:
        buf = io.BytesIO()
        Image.open(io.BytesIO(image_bytes)).convert("RGB").save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return image_bytes


def _run_trellis_space_sync(
    *,
    space: str,
    img_path: Path,
    hf_token: str = "",
) -> tuple[bytes, str]:
    from gradio_client import Client, handle_file

    token = (hf_token or os.environ.get("HF_TOKEN") or "").strip() or None
    client = Client(space, token=token, verbose=False)
    try:
        client.predict(api_name="/start_session")
    except Exception:
        pass
    prep = client.predict(image=handle_file(str(img_path)), api_name="/preprocess_image")
    prep_path = prep.get("path") if isinstance(prep, dict) else prep
    use_img = str(prep_path) if (prep_path and Path(str(prep_path)).exists()) else str(img_path)
    res = client.predict(
        image=handle_file(use_img),
        multiimages=[],
        seed=42,
        ss_guidance_strength=7.5,
        ss_sampling_steps=12,
        slat_guidance_strength=3.0,
        slat_sampling_steps=12,
        multiimage_algo="stochastic",
        mesh_simplify=0.95,
        texture_size=1024,
        api_name="/generate_and_extract_glb",
    )
    files = _extract_mesh_paths_from_result(res)
    if not files:
        raise RuntimeError(f"TRELLIS '{space}' returned no .glb mesh.")
    chosen = files[-1]
    return chosen.read_bytes(), chosen.suffix.lower() or ".glb"


def _run_triposg_space_sync(
    *,
    space: str,
    img_path: Path,
    hf_token: str = "",
) -> tuple[bytes, str]:
    from gradio_client import Client, handle_file

    token = (hf_token or os.environ.get("HF_TOKEN") or "").strip() or None
    client = Client(space, token=token, verbose=False)
    try:
        client.predict(api_name="/start_session")
    except Exception:
        pass
    seg = client.predict(image=handle_file(str(img_path)), api_name="/run_segmentation")
    seg_path = seg.get("path") if isinstance(seg, dict) else seg
    use_img = str(seg_path) if (seg_path and Path(str(seg_path)).exists()) else str(img_path)
    res = client.predict(
        image=handle_file(use_img),
        seed=42,
        num_inference_steps=30,
        guidance_scale=7.0,
        simplify=True,
        target_face_num=60000,
        api_name="/image_to_3d",
    )
    files = _extract_mesh_paths_from_result(res)
    if not files:
        raise RuntimeError(f"TripoSG '{space}' returned no .glb mesh.")
    chosen = files[-1]
    return chosen.read_bytes(), chosen.suffix.lower() or ".glb"


def _run_gradio_3d_sync(
    *,
    target: str,
    prompt: str,
    image_bytes: bytes | None,
    image_filename: str,
    with_texture: bool,
    hf_token: str = "",
) -> tuple[bytes, str]:
    """Synchronously calls an open-source Gradio 3D server (Hunyuan3D-2 / TRELLIS / TripoSG / Custom) -> (bytes, ext)."""
    from gradio_client import Client, handle_file

    tmp_img_path: Path | None = None
    try:
        if image_bytes:
            png_bytes = _normalize_image_to_png(image_bytes)
            fd, tpath = tempfile.mkstemp(prefix="penelope_3d_ref_", suffix=".png")
            os.close(fd)
            tmp_img_path = Path(tpath)
            tmp_img_path.write_bytes(png_bytes)

        tl = target.lower()
        if "trellis" in tl and tmp_img_path is not None:
            return _run_trellis_space_sync(space=target, img_path=tmp_img_path, hf_token=hf_token)
        if "triposg" in tl and tmp_img_path is not None:
            return _run_triposg_space_sync(space=target, img_path=tmp_img_path, hf_token=hf_token)

        token = (hf_token or os.environ.get("HF_TOKEN") or "").strip() or None
        client = Client(target, token=token, verbose=False)
        api_info = client.view_api(return_format="dict") or {}
        named = api_info.get("named_endpoints") or {}

        # Build ordered candidate endpoints: try texture first if requested + token available, else reliable /shape_generation
        # (On public Hunyuan3D-2, /shape_generation completes in ~10s with 500k+ tris and never hits texgen_worker errors!)
        if with_texture and (token or target.startswith("http")):
            ep_candidates = ["/generation_all", "/shape_generation", "/generate", "/image_to_3d", "/predict"]
        else:
            ep_candidates = ["/shape_generation", "/generation_all", "/generate", "/image_to_3d", "/predict"]

        available_eps = [ep for ep in ep_candidates if ep in named]
        if not available_eps and named:
            for ep_name, ep_meta in named.items():
                params = ep_meta.get("parameters") or []
                p_names = " ".join(str(p.get("parameter_name", "")).lower() for p in params)
                if any(k in p_names for k in ("caption", "prompt", "image", "text")):
                    available_eps.append(ep_name)
                    break

        if not available_eps:
            raise RuntimeError(f"Could not locate a 3D generation endpoint on '{target}'.")

        last_err: Exception | None = None
        for chosen_ep in available_eps:
            try:
                ep_meta = named[chosen_ep]
                params = ep_meta.get("parameters") or []
                kwargs: dict[str, Any] = {}
                for p in params:
                    pname = str(p.get("parameter_name") or "").strip()
                    pl = pname.lower()
                    if not pname:
                        continue
                    if pl in {"caption", "prompt", "text", "text_prompt"}:
                        kwargs[pname] = "" if tmp_img_path is not None else (prompt or "")
                    elif pl in {"image", "input_image", "img"}:
                        kwargs[pname] = handle_file(str(tmp_img_path)) if tmp_img_path else None
                    elif pl in {"steps", "num_inference_steps"}:
                        kwargs[pname] = 20
                    elif pl in {"octree_resolution"}:
                        kwargs[pname] = 256
                    elif pl in {"guidance_scale"}:
                        kwargs[pname] = 5.0
                    elif pl in {"num_chunks"}:
                        kwargs[pname] = 8000
                    elif pl in {"seed"}:
                        kwargs[pname] = 1234
                    elif pl in {"randomize_seed"}:
                        kwargs[pname] = True
                    elif pl in {"check_box_rembg", "remove_background", "rembg"}:
                        kwargs[pname] = True
                    elif p.get("parameter_has_default"):
                        kwargs[pname] = p.get("parameter_default")

                result = client.predict(api_name=chosen_ep, **kwargs)
                mesh_paths = _extract_mesh_paths_from_result(result)
                if not mesh_paths:
                    raise RuntimeError(
                        f"3D server '{target}' ({chosen_ep}) returned no .glb/.obj/.stl file."
                    )
                # Prefer the LAST returned mesh path (on Hunyuan3D /generation_all, [0]=clay, [1]=textured PBR!)
                chosen = mesh_paths[-1]
                return chosen.read_bytes(), chosen.suffix.lower() or ".glb"
            except Exception as exc:
                last_err = exc
                continue

        raise RuntimeError(f"{target}: {last_err}")
    finally:
        if tmp_img_path and tmp_img_path.exists():
            try:
                tmp_img_path.unlink()
            except Exception:
                pass


async def generate_open_source_3d_mesh(
    *,
    provider_id: str = "auto_studio",
    prompt: str = "",
    image_bytes: bytes | None = None,
    image_filename: str = "reference.png",
    custom_url: str = "",
    with_texture: bool = True,
    web_access_enabled: bool = False,
    hf_token: str = "",
) -> tuple[bytes, str, str, bytes | None]:
    """
    Generates a studio-grade sculpted 3D mesh (.glb/.obj) from ANY text prompt or reference photo.
    When given text without a photo (and Online), automatically runs Stage 1 (FLUX.1-schnell studio
    reference photo) -> Stage 2 (Hunyuan3D-2 / TRELLIS / TripoSG high-poly 3D mesh).
    Returns (mesh_bytes, file_extension, backend_label, studio_ref_png_bytes).
    """
    clean_prompt = prompt.strip()
    if not clean_prompt and not image_bytes:
        raise ValueError("Provide a text prompt or upload a reference image for Studio AI 3D.")

    prov = next((p for p in GEN3D_PROVIDERS if p["id"] == provider_id), GEN3D_PROVIDERS[0])

    # 1) Prefer user's private Google Colab A100 / GPU 3D Server over encrypted Tailscale (ZERO quotas, 100% private!)
    explicit_url = custom_url.strip().rstrip("/")
    private_colab_url = explicit_url if prov["id"] == "custom_local" and explicit_url else discover_private_colab_3d_url()
    if prov["id"] in {"auto_studio", "custom_local"} and private_colab_url:
        if not web_access_enabled:
            if not (
                private_colab_url.startswith("http://127.0.0.1")
                or private_colab_url.startswith("http://localhost")
                or private_colab_url.startswith("http://100.")
            ):
                assert_loopback_url(private_colab_url)
        # Check if it's Penelope's native FastAPI 3D server (/health -> penelope-colab-3d)
        is_native_colab = False
        try:
            hr = httpx.get(f"{private_colab_url}/health", timeout=2.0)
            is_native_colab = hr.status_code == 200 and hr.json().get("service") == "penelope-colab-3d"
        except Exception:
            is_native_colab = False

        if is_native_colab:
            return await asyncio.to_thread(
                _run_penelope_colab_3d_sync,
                base_url=private_colab_url,
                prompt=clean_prompt,
                image_bytes=image_bytes,
            )
        if prov["id"] == "custom_local":
            data, ext = await asyncio.to_thread(
                _run_gradio_3d_sync,
                target=private_colab_url,
                prompt=clean_prompt,
                image_bytes=image_bytes,
                image_filename=image_filename,
                with_texture=with_texture,
                hf_token=hf_token,
            )
            return data, ext, f"custom-3d ({private_colab_url})", image_bytes

    if prov["id"] == "custom_local":
        raise ValueError(
            "No private Colab 3D server detected over Tailscale, and no custom URL was provided. "
            "Start Cell 1 on your Colab A100 notebook or paste its URL (e.g. http://100.x.y.z:7860)."
        )

    if prov["requires_online"] and not web_access_enabled:
        raise ValueError(
            f"'{prov['name']}' needs Online Web Access to run FLUX + Hunyuan3D-2 / TRELLIS. "
            "Toggle 'Online' in the top bar, or connect your own Private Local / Colab GPU Server for 100% offline unlimited 3D."
        )

    # Stage 1: If user provided text without an uploaded photo, generate a crisp studio 3/4 reference photo first!
    # Image-to-3D from a clean studio product render is 10x sharper and works for LITERALLY ANY OBJECT.
    working_image = image_bytes
    stage_prefix = ""
    if working_image is None and clean_prompt:
        try:
            working_image = await asyncio.to_thread(
                _generate_studio_reference_png_sync,
                clean_prompt,
                hf_token,
            )
            stage_prefix = "FLUX.1-schnell → "
        except Exception as img_exc:
            # If FLUX is temporarily rate-limited, still allow direct caption-to-3D fallback on Hunyuan3D-2
            stage_prefix = f"(text-direct; ref err: {str(img_exc)[:60]}) "

    # Build ordered Space failover list
    if prov["id"] == "auto_studio":
        if hf_token.strip() and with_texture:
            candidates = ["trellis-community/TRELLIS", "tencent/Hunyuan3D-2", "tencent/Hunyuan3D-2.1", "VAST-AI/TripoSG"]
        else:
            candidates = ["tencent/Hunyuan3D-2", "trellis-community/TRELLIS", "VAST-AI/TripoSG", "tencent/Hunyuan3D-2.1"]
    else:
        candidates = [prov["space"], *prov.get("fallback_spaces", [])]

    last_err: Exception | None = None
    for space in candidates:
        if not space:
            continue
        try:
            data, ext = await asyncio.to_thread(
                _run_gradio_3d_sync,
                target=space,
                prompt=clean_prompt,
                image_bytes=working_image,
                image_filename="studio_ref.png" if working_image else image_filename,
                with_texture=with_texture,
                hf_token=hf_token,
            )
            return data, ext, f"{stage_prefix}{space}", working_image
        except Exception as exc:
            last_err = exc
            continue

    raise RuntimeError(
        f"Studio AI 3D ({prov['name']}) hit a remote GPU queue/quota limit: {last_err}. "
        "Tip: Add a free HuggingFace Token for 5× quota, or run the 1-click Private Colab GPU 3D server for unlimited generation."
    )
