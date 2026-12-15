"""
Penelope CAD Studio — Open-Source Generative 3D AI Mesh Engine.
Supports Text-to-3D and Image-to-3D via open-source Gradio servers:
  1. Tencent Hunyuan3D-2 (official open-source SOTA Text/Image-to-3D)
  2. Microsoft TRELLIS (MIT open-source Image-to-3D)
  3. Custom Local / Google Colab GPU Gradio URL (100% private GPU server)
Every generated .GLB mesh is imported into Penelope CAD Studio, normalized to target
millimeter scale, grounded on z=0, and converted to .STL / .OBJ / .GLB / .STEP / .DXF / Blueprints.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path
from typing import Any

from backend.config import assert_loopback_url

GEN3D_PROVIDERS: list[dict[str, Any]] = [
    {
        "id": "hunyuan3d_2",
        "name": "Hunyuan3D-2 (Tencent Open-Source)",
        "space": "tencent/Hunyuan3D-2",
        "fallback_spaces": ["tencent/Hunyuan3D-2mini-Turbo", "tencent/Hunyuan3D-2mv"],
        "supports_text": True,
        "supports_image": True,
        "requires_online": True,
        "description": "Studio-grade open-source Text-to-3D & Image-to-3D sculpted .GLB meshes.",
    },
    {
        "id": "trellis",
        "name": "TRELLIS (Microsoft MIT Open-Source)",
        "space": "trellis-community/TRELLIS",
        "fallback_spaces": ["JeffreyXiang/TRELLIS"],
        "supports_text": False,
        "supports_image": True,
        "requires_online": True,
        "description": "High-detail Image-to-3D structured-latent mesh generator (upload any photo).",
    },
    {
        "id": "custom_local",
        "name": "Local / Colab GPU Server (Gradio URL)",
        "space": "",
        "fallback_spaces": [],
        "supports_text": True,
        "supports_image": True,
        "requires_online": False,
        "description": "Connect to your own private Hunyuan3D-2 / TripoSR / TRELLIS Gradio server (localhost or Tailscale).",
    },
]


def list_gen3d_providers() -> list[dict[str, Any]]:
    return list(GEN3D_PROVIDERS)


def _extract_mesh_path_from_result(result: Any) -> Path | None:
    """Recursively extracts a generated .glb / .obj / .stl file path from a Gradio predict result."""
    if isinstance(result, str):
        p = Path(result)
        if p.exists() and p.suffix.lower() in {".glb", ".gltf", ".obj", ".stl", ".ply"}:
            return p
    elif isinstance(result, dict):
        for key in ("value", "path", "name", "url"):
            if key in result:
                found = _extract_mesh_path_from_result(result[key])
                if found:
                    return found
        for val in result.values():
            found = _extract_mesh_path_from_result(val)
            if found:
                return found
    elif isinstance(result, (list, tuple)):
        for item in result:
            found = _extract_mesh_path_from_result(item)
            if found:
                return found
    return None


def _run_gradio_3d_sync(
    *,
    target: str,
    prompt: str,
    image_bytes: bytes | None,
    image_filename: str,
    with_texture: bool,
) -> tuple[bytes, str]:
    """Synchronously calls an open-source Gradio 3D server (Hunyuan3D-2 / TRELLIS / TripoSR) and returns (bytes, ext)."""
    from gradio_client import Client, handle_file

    tmp_img_path: Path | None = None
    try:
        if image_bytes:
            suffix = Path(image_filename or "ref.png").suffix or ".png"
            fd, tpath = tempfile.mkstemp(prefix="penelope_3d_ref_", suffix=suffix)
            os.close(fd)
            tmp_img_path = Path(tpath)
            tmp_img_path.write_bytes(image_bytes)

        client = Client(target, verbose=False)
        api_info = client.view_api(return_format="dict") or {}
        named = api_info.get("named_endpoints") or {}

        # Prefer shape+texture or shape-only endpoints on Hunyuan3D-2, or generic generate endpoints
        preferred_names = (
            ["/generation_all", "/shape_generation", "/generate", "/image_to_3d", "/predict"]
            if with_texture
            else ["/shape_generation", "/generation_all", "/generate", "/image_to_3d", "/predict"]
        )
        chosen_ep: str | None = None
        for cand in preferred_names:
            if cand in named:
                chosen_ep = cand
                break
        if not chosen_ep and named:
            # Pick first endpoint that accepts caption/prompt or image
            for ep_name, ep_meta in named.items():
                params = ep_meta.get("parameters") or []
                p_names = " ".join(str(p.get("parameter_name", "")).lower() for p in params)
                if any(k in p_names for k in ("caption", "prompt", "image", "text")):
                    chosen_ep = ep_name
                    break

        if not chosen_ep:
            raise RuntimeError(f"Could not locate a 3D generation endpoint on '{target}'.")

        ep_meta = named[chosen_ep]
        params = ep_meta.get("parameters") or []
        kwargs: dict[str, Any] = {}
        for p in params:
            pname = str(p.get("parameter_name") or "").strip()
            pl = pname.lower()
            if not pname:
                continue
            if pl in {"caption", "prompt", "text", "text_prompt"}:
                kwargs[pname] = prompt or None
            elif pl in {"image", "input_image", "img"}:
                kwargs[pname] = handle_file(str(tmp_img_path)) if tmp_img_path else None
            elif pl in {"steps", "num_inference_steps"}:
                kwargs[pname] = 20
            elif pl in {"octree_resolution"}:
                kwargs[pname] = 256
            elif pl in {"seed"}:
                kwargs[pname] = 1234
            elif pl in {"randomize_seed"}:
                kwargs[pname] = True
            elif pl in {"check_box_rembg", "remove_background", "rembg"}:
                kwargs[pname] = True
            elif p.get("parameter_has_default"):
                kwargs[pname] = p.get("parameter_default")

        result = client.predict(api_name=chosen_ep, **kwargs)
        mesh_path = _extract_mesh_path_from_result(result)
        if not mesh_path:
            raise RuntimeError(
                f"3D server '{target}' returned no .glb/.obj/.stl file (response type: {type(result).__name__})."
            )
        return mesh_path.read_bytes(), mesh_path.suffix.lower() or ".glb"
    finally:
        if tmp_img_path and tmp_img_path.exists():
            try:
                tmp_img_path.unlink()
            except Exception:
                pass


async def generate_open_source_3d_mesh(
    *,
    provider_id: str,
    prompt: str = "",
    image_bytes: bytes | None = None,
    image_filename: str = "reference.png",
    custom_url: str = "",
    with_texture: bool = True,
    web_access_enabled: bool = False,
) -> tuple[bytes, str, str]:
    """
    Generates a sculpted 3D mesh (.glb/.obj) from text or an image using an open-source 3D AI backend.
    Returns (mesh_bytes, file_extension, backend_label).
    """
    clean_prompt = prompt.strip()
    if not clean_prompt and not image_bytes:
        raise ValueError("Provide a text prompt or upload a reference image for Generative 3D.")

    prov = next((p for p in GEN3D_PROVIDERS if p["id"] == provider_id), GEN3D_PROVIDERS[0])

    if prov["id"] == "custom_local":
        url = custom_url.strip()
        if not url:
            raise ValueError(
                "Enter your local or Colab Gradio server URL (e.g. http://127.0.0.1:7860)."
            )
        if not web_access_enabled:
            # Allow localhost/127.0.0.1 or Tailscale 100.x private tunnel when Offline
            if not (url.startswith("http://127.0.0.1") or url.startswith("http://localhost") or url.startswith("http://100.")):
                assert_loopback_url(url)
        data, ext = await asyncio.to_thread(
            _run_gradio_3d_sync,
            target=url,
            prompt=clean_prompt,
            image_bytes=image_bytes,
            image_filename=image_filename,
            with_texture=with_texture,
        )
        return data, ext, f"custom-3d ({url})"

    if prov["requires_online"] and not web_access_enabled:
        raise ValueError(
            f"'{prov['name']}' requires Online Web Access to reach the open-source HuggingFace Space. "
            "Toggle 'Online' in the top bar, or switch Provider to 'Local / Colab GPU Server' for 100% private generation."
        )

    if not prov["supports_text"] and not image_bytes:
        raise ValueError(
            f"'{prov['name']}' is an Image-to-3D model — upload a reference photo, or switch to Hunyuan3D-2 for Text-to-3D."
        )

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
                image_bytes=image_bytes,
                image_filename=image_filename,
                with_texture=with_texture,
            )
            return data, ext, f"gen3d:{space}"
        except Exception as exc:
            last_err = exc
            continue

    raise RuntimeError(
        f"Open-source 3D generator ({prov['name']}) could not complete right now "
        f"(HuggingFace Space queue/quota or timeout): {last_err}"
    )
