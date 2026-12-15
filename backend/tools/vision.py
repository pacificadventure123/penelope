from __future__ import annotations

import base64
import io
from datetime import datetime
from typing import Any

import mss
from PIL import Image

from backend.config import SCREENSHOTS_DIR, ensure_data_dirs


def capture_screen(monitor_index: int = 1, max_width: int = 1600) -> dict[str, Any]:
    """
    Captures the local Windows desktop screen offline using `mss` + `Pillow`.
    Resizes cleanly for fast local Gemma 4 12B vision inference and stores locally.
    """
    ensure_data_dirs()
    with mss.mss() as sct:
        monitors = sct.monitors
        idx = monitor_index if 0 <= monitor_index < len(monitors) else (1 if len(monitors) > 1 else 0)
        raw = sct.grab(monitors[idx])
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    if img.width > max_width:
        ratio = max_width / float(img.width)
        img = img.resize((max_width, int(img.height * ratio)), Image.Resampling.LANCZOS)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
    out_path = SCREENSHOTS_DIR / f"screen_{stamp}.jpg"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=86, optimize=True)
    img_bytes = buf.getvalue()
    out_path.write_bytes(img_bytes)

    b64 = base64.b64encode(img_bytes).decode("ascii")
    return {
        "name": out_path.name,
        "path": str(out_path),
        "width": img.width,
        "height": img.height,
        "mime": "image/jpeg",
        "data_url": f"data:image/jpeg;base64,{b64}",
    }
