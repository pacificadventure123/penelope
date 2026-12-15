# Penelope — Local AI Assistant

Penelope is a private, offline-first personal AI assistant built specifically for your Windows PC, **AMD Radeon RX 7800 XT (16 GB VRAM)**, and local **LM Studio** models.

## Launch

Double-click **`Penelope.bat`** or run:

```powershell
.\launch.ps1
```

Penelope starts a local-only FastAPI server on `http://127.0.0.1:8790` and opens in a clean desktop app window.

## Installed Local Model Roles

- **Fast Daily Driver:** `qwen/qwen3.5-9b`
- **Deep Reasoning & Coding:** `openai/gpt-oss-20b`
- **Vision & Screen Capture:** `google/gemma-4-12b`
- **Local Embeddings (RAG & Memory):** `text-embedding-nomic-embed-text-v1.5`

Only one large chat model is loaded in VRAM at a time alongside the 84 MB embedding model. Click **Free VRAM** in the top bar whenever you want to unload all models from your GPU.

## Privacy & Safety

- **Zero Cloud LLMs:** All inference endpoints are strictly restricted to loopback (`127.0.0.1` / `localhost`).
- **Offline by Default:** Web search and URL fetching start **OFF** every time Penelope launches and only activate when you flip the top-bar toggle.
- **Human-in-the-Loop Tools:** File writes/edits show a unified diff preview and PowerShell commands require explicit inline approval before running.
