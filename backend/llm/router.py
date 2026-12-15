from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from backend.llm.lmstudio import LMStudioClient, LocalModelInfo

_DEEP_KEYWORDS = re.compile(
    r"\b(architect|architecture|refactor|debug|root cause|trade-?offs?|prove|theorem|"
    r"algorithm|optimi[sz]e|security audit|design a system|step by step|deep dive|"
    r"compare and contrast|complex|sql query plan|concurrency|race condition)\b",
    re.IGNORECASE,
)


@dataclass
class RouteDecision:
    model_key: str
    reason: str
    role: str  # "fast" | "smart" | "vision" | "manual"


class ModelRouter:
    """Routes each turn to the best local LM Studio model for the 16 GB RX 7800 XT."""

    def __init__(self, lmstudio: LMStudioClient) -> None:
        self.lmstudio = lmstudio

    async def decide(
        self,
        *,
        prompt: str,
        has_images: bool,
        route_mode: str,
        deep_think: bool,
        settings: dict[str, Any],
        installed: list[LocalModelInfo] | None = None,
    ) -> RouteDecision:
        models = installed if installed is not None else await self.lmstudio.list_installed_models()
        llm_keys = [m.model_key for m in models if m.model_type == "llm"]
        if not llm_keys:
            raise RuntimeError(
                "No local LLM models found in LM Studio. Download at least one model in LM Studio."
            )

        def pick_or_fallback(preferred: str, require_vision: bool = False) -> str:
            if preferred in llm_keys:
                if not require_vision:
                    return preferred
                info = next((m for m in models if m.model_key == preferred), None)
                if info and info.vision:
                    return preferred
            if require_vision:
                vision_models = [m.model_key for m in models if m.model_type == "llm" and m.vision]
                if vision_models:
                    return vision_models[0]
            return llm_keys[0]

        fast_key = pick_or_fallback(str(settings.get("fast_model", "qwen/qwen3.5-9b")))
        smart_key = pick_or_fallback(str(settings.get("smart_model", "openai/gpt-oss-20b")))
        vision_key = pick_or_fallback(
            str(settings.get("vision_model", "google/gemma-4-12b")), require_vision=True
        )

        # Explicit model selection (except if images attached and selected model lacks vision)
        if route_mode and route_mode not in {"auto", "fast", "smart", "vision"}:
            selected = pick_or_fallback(route_mode)
            info = next((m for m in models if m.model_key == selected), None)
            if has_images and info and not info.vision:
                return RouteDecision(
                    model_key=vision_key,
                    reason=f"Switched to {vision_key} because {selected} does not support vision",
                    role="vision",
                )
            return RouteDecision(
                model_key=selected,
                reason="Manually selected model",
                role="manual",
            )

        if route_mode == "vision" or has_images:
            return RouteDecision(
                model_key=vision_key,
                reason="Vision model selected for image/screen analysis",
                role="vision",
            )

        if route_mode == "smart" or deep_think:
            return RouteDecision(
                model_key=smart_key,
                reason="Deep reasoning model selected",
                role="smart",
            )

        if route_mode == "fast":
            return RouteDecision(
                model_key=fast_key,
                reason="Fast local model selected",
                role="fast",
            )

        # Auto heuristics
        if len(prompt) > 2200 or _DEEP_KEYWORDS.search(prompt):
            return RouteDecision(
                model_key=smart_key,
                reason="Auto-routed to deep reasoning model for complex query",
                role="smart",
            )

        return RouteDecision(
            model_key=fast_key,
            reason="Auto-routed to fast everyday model",
            role="fast",
        )
