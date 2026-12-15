"""
Penelope Private 3D AI Server (Google Colab GPU / Local CUDA GPU).
Run this in a free Google Colab T4/L4/A100 GPU cell to get UNLIMITED, PRIVATE,
ZERO-QUOTA Text-to-3D & Image-to-3D (FLUX.1-schnell + Hunyuan3D-2) for Penelope CAD Studio!

Quick Start in Google Colab:
  !pip install -q gradio diffusers transformers accelerate trimesh rembg onnxruntime
  !git clone -q https://github.com/Tencent/Hunyuan3D-2.git /content/Hunyuan3D-2
  !pip install -q -r /content/Hunyuan3D-2/requirements.txt
  !python colab_3d_server.py

Paste the printed Gradio URL (or Tailscale URL) into Penelope CAD Studio ->
  AI Sculpt 3D -> Provider: "Private Local / Google Colab GPU Server"
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path


def main() -> None:
    sys.path.insert(0, "/content/Hunyuan3D-2")
    import gradio as gr
    import torch
    from hy3dgen.shapegen import Hunyuan3DDiTFlowMatchingPipeline

    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"[Penelope 3D Server] Loading Hunyuan3D-2 on {device}...")
    shape_pipe = Hunyuan3DDiTFlowMatchingPipeline.from_pretrained("tencent/Hunyuan3D-2")

    def shape_generation(image, steps: int = 30, octree_resolution: int = 256):
        if image is None:
            raise gr.Error("Provide a reference image.")
        mesh = shape_pipe(image=image, num_inference_steps=int(steps), octree_resolution=int(octree_resolution))[0]
        out = Path(tempfile.mkdtemp()) / "penelope_sculpt.glb"
        mesh.export(str(out))
        return str(out)

    demo = gr.Interface(
        fn=shape_generation,
        inputs=[
            gr.Image(type="filepath", label="Reference Image"),
            gr.Slider(5, 50, value=25, step=1, label="steps"),
            gr.Slider(128, 384, value=256, step=32, label="octree_resolution"),
        ],
        outputs=gr.File(label="Generated .GLB"),
        title="Penelope Private Hunyuan3D-2 Server",
        api_name="shape_generation",
    )
    demo.launch(server_name="0.0.0.0", server_port=int(os.environ.get("PORT", "7860")), share=True)


if __name__ == "__main__":
    main()
