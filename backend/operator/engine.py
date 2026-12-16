from __future__ import annotations

import asyncio
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from backend.db import Database
from backend.llm.lmstudio import LMStudioClient, LMStudioError
from backend.operator.actions import (
    EscapeKillSwitch,
    execute_desktop_action,
    is_sensitive_action,
    resolve_action_target,
)
from backend.operator.brains import plan_hybrid_step, plan_uitars_step
from backend.operator.overlay import DesktopOverlayHUD
from backend.operator.paint_sim import run_local_masterwork_simulation
from backend.operator.screen import (
    ScreenSnapshot,
    capture_desktop_snapshot,
    list_monitors,
)

UI_TARS_HF_SPEC = "https://huggingface.co/mradermacher/UI-TARS-1.5-7B-GGUF@Q4_K_M"


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class DesktopOperatorEngine:
    """
    Penelope Pilot — 100% Local Windows Desktop Operator (Skydive-style).
    Supports:
      1. Hybrid Windows UI Automation (Set-of-Mark) + Local Vision (google/gemma-4-12b)
      2. UI-TARS-1.5-7B Native Pure-Pixel GUI Agent via LM Studio
    With live screen preview, click-through Windows HUD overlay, double-ESC emergency abort,
    sensitive-action approval pause, and full SQLite audit logging.
    """

    def __init__(self, lmstudio: LMStudioClient, db: Database) -> None:
        self.lmstudio = lmstudio
        self.db = db
        self.overlay = DesktopOverlayHUD()

        self._task: asyncio.Task[None] | None = None
        self._cancel_requested = False
        self._cancel_reason = ""

        self._approval_event: asyncio.Event | None = None
        self._approval_decision: str | None = None  # "approve" | "skip" | "abort"
        self._pending_approval: dict[str, Any] | None = None

        self._latest_snapshot: ScreenSnapshot | None = None
        self._models_cache: tuple[float, dict[str, Any]] | None = None
        self._monitors_cache: tuple[float, list[dict[str, Any]]] | None = None
        self._state: dict[str, Any] = {
            "status": "idle",  # idle | running | waiting_approval | completed | stopped | error
            "task_id": None,
            "goal": "",
            "brain": "hybrid",
            "model_key": "",
            "confirm_mode": "sensitive",
            "show_overlay": True,
            "dry_run": False,
            "max_steps": 12,
            "current_step": 0,
            "status_message": "Ready — strictly local on AMD RX 7800 XT (LM Studio).",
            "summary": "",
            "error": None,
            "started_at": None,
            "finished_at": None,
            "active_window": "",
            "detected_elements": 0,
            "steps": [],
        }

        # Background UI-TARS installer state
        self._install_proc: subprocess.Popen[str] | None = None
        self._install_state: dict[str, Any] = {
            "running": False,
            "done": False,
            "ok": False,
            "repo": UI_TARS_HF_SPEC,
            "log": "",
            "error": None,
        }

    async def list_brain_models(self, *, force_refresh: bool = False) -> dict[str, Any]:
        """Lists installed local LM Studio models suitable for Hybrid Vision and UI-TARS (10s TTL cached)."""
        now = time.monotonic()
        if not force_refresh and self._models_cache is not None and (now - self._models_cache[0]) < 10.0:
            return self._models_cache[1]
        try:
            installed = await self.lmstudio.list_installed_models()
            loaded = await self.lmstudio.list_loaded_models()
        except Exception:
            installed = []
            loaded = []

        llms = [m for m in installed if m.model_type != "embedding"]
        vision_models = [
            m.to_dict()
            for m in llms
            if m.vision
            or any(k in m.model_key.lower() for k in ("gemma4", "gemma-4", "vl", "vision", "ui-tars", "llava", "pixtral", "minicpm-v"))
        ]
        uitars_models = [
            m.to_dict()
            for m in llms
            if "ui-tars" in m.model_key.lower() or "uitars" in m.model_key.lower()
        ]
        loaded_keys = [m.get("model_key") or m.get("identifier") for m in loaded if m.get("type") != "embedding"]

        default_hybrid = next(
            (m["model_key"] for m in vision_models if "gemma4" in m["model_key"].lower() or "gemma-4" in m["model_key"].lower()),
            vision_models[0]["model_key"] if vision_models else (llms[0].model_key if llms else ""),
        )
        default_uitars = uitars_models[0]["model_key"] if uitars_models else ""

        result = {
            "vision_models": vision_models,
            "uitars_models": uitars_models,
            "uitars_installed": len(uitars_models) > 0,
            "default_hybrid_model": default_hybrid,
            "default_uitars_model": default_uitars,
            "loaded_llm_keys": loaded_keys,
            "uitars_hf_spec": UI_TARS_HF_SPEC,
        }
        self._models_cache = (now, result)
        return result

    def _get_cached_monitors(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        if self._monitors_cache is not None and (now - self._monitors_cache[0]) < 15.0:
            return self._monitors_cache[1]
        mons = list_monitors()
        self._monitors_cache = (now, mons)
        return mons

    async def inspect_screen(self, *, monitor_index: int = 1, include_uia: bool = True) -> dict[str, Any]:
        """Captures the desktop + Windows UIA elements safely without moving the mouse."""
        snap = await asyncio.to_thread(
            capture_desktop_snapshot,
            monitor_index=monitor_index,
            include_uia=include_uia,
        )
        self._latest_snapshot = snap
        self._state["active_window"] = snap.active_window
        self._state["detected_elements"] = len(snap.elements)
        return {
            "width": snap.width,
            "height": snap.height,
            "active_window": snap.active_window,
            "element_count": len(snap.elements),
            "elements": [e.to_dict() for e in snap.elements[:60]],
            "captured_at": snap.captured_at,
        }

    async def get_latest_screenshot(
        self,
        *,
        annotated: bool = True,
        refresh: bool = False,
        monitor_index: int = 1,
    ) -> bytes:
        if refresh or self._latest_snapshot is None:
            self._latest_snapshot = await asyncio.to_thread(
                capture_desktop_snapshot,
                monitor_index=monitor_index,
                include_uia=annotated,
            )
            self._state["active_window"] = self._latest_snapshot.active_window
            self._state["detected_elements"] = len(self._latest_snapshot.elements)
        return self._latest_snapshot.annotated_jpeg if annotated else self._latest_snapshot.raw_jpeg

    async def get_status(self) -> dict[str, Any]:
        models = await self.list_brain_models()
        return {
            **self._state,
            "pending_approval": self._pending_approval,
            "models": models,
            "monitors": self._get_cached_monitors(),
            "uitars_install": self._install_state,
            "has_frame": self._latest_snapshot is not None,
            "frame_ts": self._latest_snapshot.captured_at if self._latest_snapshot else 0.0,
        }

    def clear_history(self) -> dict[str, Any]:
        if self._state["status"] in {"running", "waiting_approval"}:
            return {"ok": False, "detail": "Stop the active task before clearing timeline."}
        self._state["steps"] = []
        self._state["summary"] = ""
        self._state["error"] = None
        self._state["status"] = "idle"
        self._state["status_message"] = "Ready — strictly local on AMD RX 7800 XT (LM Studio)."
        return {"ok": True}

    def stop_task(self, reason: str = "Stopped by user.") -> dict[str, Any]:
        self._cancel_requested = True
        self._cancel_reason = reason
        if self._approval_event and not self._approval_event.is_set():
            self._approval_decision = "abort"
            self._approval_event.set()
        self.overlay.hide()
        if self._state["status"] in {"running", "waiting_approval"}:
            self._state["status"] = "stopped"
            self._state["status_message"] = reason
            self._state["finished_at"] = _utc_iso()
            self._pending_approval = None
        return {"ok": True, "status": self._state["status"], "reason": reason}

    def resolve_approval(self, decision: str) -> dict[str, Any]:
        dec = decision.strip().lower()
        if dec not in {"approve", "skip", "abort"}:
            raise ValueError("Decision must be 'approve', 'skip', or 'abort'.")
        if not self._approval_event or self._pending_approval is None:
            return {"ok": False, "detail": "No pending Pilot action awaiting approval."}
        self._approval_decision = dec
        self._approval_event.set()
        return {"ok": True, "decision": dec}

    async def start_task(
        self,
        *,
        goal: str,
        brain: str = "hybrid",
        model_key: str = "",
        confirm_mode: str = "sensitive",
        show_overlay: bool = True,
        dry_run: bool = False,
        max_steps: int = 12,
        monitor_index: int = 1,
    ) -> dict[str, Any]:
        clean_goal = goal.strip()
        if not clean_goal:
            raise ValueError("Please enter a goal or voice command for Penelope Pilot.")

        if self._task and not self._task.done():
            raise RuntimeError("A Penelope Pilot task is already running. Stop it first.")

        models = await self.list_brain_models(force_refresh=True)
        brain_norm = "ui_tars" if brain.strip().lower() in {"ui_tars", "uitars", "ui-tars"} else "hybrid"

        chosen_model = model_key.strip()
        if not chosen_model:
            if brain_norm == "ui_tars":
                chosen_model = models["default_uitars_model"]
                if not chosen_model:
                    raise RuntimeError(
                        "UI-TARS-1.5-7B is not installed in LM Studio yet. "
                        "Click 'Install UI-TARS-1.5-7B' in the Pilot panel or switch to Hybrid Gemma 4 Vision."
                    )
            else:
                chosen_model = models["default_hybrid_model"]
                if not chosen_model:
                    raise RuntimeError(
                        "No local vision model found in LM Studio. Load google/gemma-4-12b in LM Studio first."
                    )

        self._cancel_requested = False
        self._cancel_reason = ""
        self._pending_approval = None
        self._approval_event = None
        self._approval_decision = None

        task_id = f"pilot_{uuid.uuid4().hex[:10]}"
        self._state = {
            "status": "running",
            "task_id": task_id,
            "goal": clean_goal,
            "brain": brain_norm,
            "model_key": chosen_model,
            "confirm_mode": confirm_mode if confirm_mode in {"sensitive", "every_step", "auto"} else "sensitive",
            "show_overlay": bool(show_overlay),
            "dry_run": bool(dry_run),
            "max_steps": max(1, min(int(max_steps), 30)),
            "current_step": 0,
            "status_message": f"Preparing local model '{chosen_model}' on AMD RX 7800 XT...",
            "summary": "",
            "error": None,
            "started_at": _utc_iso(),
            "finished_at": None,
            "active_window": "",
            "detected_elements": 0,
            "steps": [],
        }

        self._task = asyncio.create_task(
            self._run_loop(monitor_index=monitor_index),
            name=f"penelope-pilot-{task_id}",
        )
        return await self.get_status()

    async def _run_loop(self, *, monitor_index: int = 1) -> None:
        killswitch = EscapeKillSwitch(on_trigger=lambda msg: self.stop_task(msg))
        killswitch.start()
        try:
            async def _status_cb(msg: str) -> None:
                self._state["status_message"] = msg

            # Stop warm Vulkan SD server cleanly before loading Vision LLM so RX 7800 XT VRAM never collides
            try:
                from backend.operator.sd_refiner import stop_local_sd_server

                await stop_local_sd_server()
            except Exception:
                pass

            base_url, identifier = await self.lmstudio.ensure_chat_model(
                self._state["model_key"],
                context_length=8192,
                status_callback=_status_cb,
            )

            max_steps = int(self._state["max_steps"])
            brain = self._state["brain"]
            goal = self._state["goal"]

            # Pure-local Multi-Pass Masterwork Paint mode when user asks for detailed/masterwork Paint art
            goal_low = goal.lower()
            is_paint_masterwork = (
                brain == "hybrid"
                and "paint" in goal_low
                and any(
                    kw in goal_low
                    for kw in ("masterwork", "masterpiece", "detailed", "painting", "artwork", "sunset", "landscape", "shaded", "realistic")
                )
            )
            if is_paint_masterwork:
                t_mw = time.perf_counter()
                self._state["current_step"] = 1
                act_tok = self.lmstudio.begin_activity(
                    f"Paint Masterwork Sim: {goal[:36]}",
                    self._state["model_key"],
                    kind="pilot",
                )
                try:
                    sim = await run_local_masterwork_simulation(
                        base_url=base_url,
                        model=identifier,
                        subject=goal,
                        polish_rounds=2,
                        target_score=86,
                        status_callback=_status_cb,
                    )
                finally:
                    self.lmstudio.end_activity(act_tok)

                self._state["steps"].append(
                    {
                        "step": 1,
                        "thought": f"Simulated 4-stage painterly artwork offscreen ({sim['stroke_count']} strokes, Critic {sim['best_score']}/100).",
                        "action": "paint_sim",
                        "detail": f"Offscreen simulation complete — Critic {sim['best_score']}/100 ({sim['elapsed_s']}s)",
                        "ms": round((time.perf_counter() - t_mw) * 1000),
                        "status": "ok",
                    }
                )
                if self._cancel_requested:
                    self._state["status"] = "stopped"
                    self._state["finished_at"] = _utc_iso()
                    return

                self._state["current_step"] = 2
                self._state["status_message"] = "Opening MS Paint and painting winning masterwork live..."
                snap0 = await asyncio.to_thread(
                    capture_desktop_snapshot, monitor_index=monitor_index, include_uia=True
                )
                if "paint" not in (snap0.active_window or "").lower():
                    await asyncio.to_thread(
                        execute_desktop_action,
                        {"action": "open_app", "app": "paint"},
                        snap0,
                        overlay=self.overlay,
                        show_overlay=False,
                        dry_run=bool(self._state["dry_run"]),
                    )
                    await asyncio.sleep(1.2)
                    snap0 = await asyncio.to_thread(
                        capture_desktop_snapshot, monitor_index=monitor_index, include_uia=True
                    )

                t_draw = time.perf_counter()
                res_draw = await asyncio.to_thread(
                    execute_desktop_action,
                    {
                        "action": "draw_strokes",
                        "coord_space": "canvas100",
                        "brush_size": 5.0,
                        "allow_custom_rgb": True,
                        "strokes": sim.get("strokes") or [],
                    },
                    snap0,
                    overlay=self.overlay,
                    show_overlay=False,
                    dry_run=bool(self._state["dry_run"]),
                    should_cancel=lambda: self._cancel_requested,
                )
                self._state["steps"].append(
                    {
                        "step": 2,
                        "thought": "Replayed winning pure-local masterwork strokes live into MS Paint.",
                        "action": "draw_strokes",
                        "detail": res_draw.get("detail", ""),
                        "ms": round((time.perf_counter() - t_draw) * 1000),
                        "status": "ok" if res_draw.get("ok") else "error",
                    }
                )
                summary = (
                    f"Painted pure-local masterwork in MS Paint (Vision Critic {sim['best_score']}/100, "
                    f"{sim['stroke_count']} painterly strokes, saved to {sim['final_image']})."
                )
                self._state["status"] = "completed"
                self._state["summary"] = summary
                self._state["status_message"] = summary
                self._state["finished_at"] = _utc_iso()
                return

            for step_num in range(1, max_steps + 1):
                if self._cancel_requested:
                    break

                self._state["current_step"] = step_num
                self._state["status_message"] = f"Step {step_num}/{max_steps}: Observing desktop..."
                t0 = time.perf_counter()

                snap = await asyncio.to_thread(
                    capture_desktop_snapshot,
                    monitor_index=monitor_index,
                    include_uia=(brain == "hybrid"),
                )
                self._latest_snapshot = snap
                self._state["active_window"] = snap.active_window
                self._state["detected_elements"] = len(snap.elements)

                if self._cancel_requested:
                    break

                self._state["status_message"] = (
                    f"Step {step_num}/{max_steps}: Thinking locally ({self._state['model_key']})..."
                )
                act_tok = self.lmstudio.begin_activity(
                    f"Pilot step {step_num}/{max_steps}",
                    self._state["model_key"],
                    kind="pilot",
                )
                try:
                    if brain == "ui_tars":
                        plan = await plan_uitars_step(
                            base_url=base_url,
                            model_identifier=identifier,
                            goal=goal,
                            snapshot=snap,
                            history=self._state["steps"],
                        )
                    else:
                        plan = await plan_hybrid_step(
                            base_url=base_url,
                            model_identifier=identifier,
                            goal=goal,
                            snapshot=snap,
                            history=self._state["steps"],
                        )
                finally:
                    self.lmstudio.end_activity(act_tok)

                if self._cancel_requested:
                    break

                action = str(plan.get("action") or "").strip().lower()
                thought = str(plan.get("thought") or "")
                tx, ty, target_el = resolve_action_target(plan, snap)

                if action == "done":
                    elapsed = round((time.perf_counter() - t0) * 1000)
                    summary = str(plan.get("summary") or thought or "Goal completed.")
                    self._state["steps"].append(
                        {
                            "step": step_num,
                            "thought": thought,
                            "action": "done",
                            "detail": summary,
                            "ms": elapsed,
                            "status": "done",
                            "raw_uitars": plan.get("raw_uitars", ""),
                        }
                    )
                    self._state["status"] = "completed"
                    self._state["summary"] = summary
                    self._state["status_message"] = summary
                    self._state["finished_at"] = _utc_iso()
                    return

                if action == "call_user":
                    elapsed = round((time.perf_counter() - t0) * 1000)
                    msg = str(plan.get("summary") or thought or "Pilot paused and asked for your help.")
                    self._state["steps"].append(
                        {
                            "step": step_num,
                            "thought": thought,
                            "action": "call_user",
                            "detail": msg,
                            "ms": elapsed,
                            "status": "paused",
                        }
                    )
                    self._state["status"] = "completed"
                    self._state["summary"] = msg
                    self._state["status_message"] = msg
                    self._state["finished_at"] = _utc_iso()
                    return

                # Check safety confirmation gate
                sensitive, sens_reason = is_sensitive_action(plan, target_el, snap.active_window)
                confirm_mode = self._state["confirm_mode"]
                need_approval = (
                    not self._state["dry_run"]
                    and (
                        confirm_mode == "every_step"
                        or (confirm_mode == "sensitive" and sensitive)
                    )
                )

                if need_approval:
                    self._approval_event = asyncio.Event()
                    self._approval_decision = None
                    self._pending_approval = {
                        "step": step_num,
                        "action": action,
                        "thought": thought,
                        "target": target_el.name if target_el else (f"({tx}, {ty})" if tx is not None else ""),
                        "text": str(plan.get("text") or ""),
                        "keys": plan.get("keys") or [],
                        "reason": sens_reason or "Step-by-step confirmation is enabled.",
                        "sensitive": sensitive,
                    }
                    self._state["status"] = "waiting_approval"
                    self._state["status_message"] = (
                        f"Paused for your approval: {action} ({self._pending_approval['reason']})"
                    )
                    # Highlight on screen while waiting so user can see exact target!
                    if self._state["show_overlay"] and tx is not None and ty is not None:
                        self.overlay.show_target(
                            x=tx,
                            y=ty,
                            label=f"APPROVE? {action} · {self._pending_approval['target']}",
                            color="#f59e0b",
                            duration_ms=4000,
                        )

                    await self._approval_event.wait()
                    dec = self._approval_decision or "abort"
                    self._pending_approval = None
                    self._approval_event = None

                    if dec == "abort" or self._cancel_requested:
                        self._state["status"] = "stopped"
                        self._state["status_message"] = "Aborted by user during confirmation."
                        self._state["finished_at"] = _utc_iso()
                        return
                    if dec == "skip":
                        self._state["status"] = "running"
                        self._state["steps"].append(
                            {
                                "step": step_num,
                                "thought": thought,
                                "action": action,
                                "detail": "Skipped by user",
                                "ms": round((time.perf_counter() - t0) * 1000),
                                "status": "skipped",
                            }
                        )
                        continue
                    self._state["status"] = "running"

                self._state["status_message"] = f"Step {step_num}/{max_steps}: Executing {action}..."
                res = await asyncio.to_thread(
                    execute_desktop_action,
                    plan,
                    snap,
                    overlay=self.overlay,
                    show_overlay=bool(self._state["show_overlay"]),
                    dry_run=bool(self._state["dry_run"]),
                    should_cancel=lambda: self._cancel_requested,
                )
                elapsed = round((time.perf_counter() - t0) * 1000)

                step_entry = {
                    "step": step_num,
                    "thought": thought,
                    "action": action,
                    "target": target_el.name if target_el else (f"({tx}, {ty})" if tx is not None else ""),
                    "x": tx,
                    "y": ty,
                    "detail": res.get("detail", ""),
                    "ms": elapsed,
                    "status": "ok" if res.get("ok") else "error",
                    "dry_run": bool(self._state["dry_run"]),
                    "raw_uitars": plan.get("raw_uitars", ""),
                }
                self._state["steps"].append(step_entry)

                # Record in Penelope's local SQLite audit log
                try:
                    self.db.log_tool_event(
                        conversation_id=None,
                        tool_name=f"pilot_{action}",
                        arguments={
                            "goal": goal[:120],
                            "brain": brain,
                            "x": tx,
                            "y": ty,
                            "target": step_entry["target"],
                            "dry_run": self._state["dry_run"],
                        },
                        decision="executed" if res.get("ok") else "failed",
                        output_preview=str(res.get("detail") or "")[:300],
                    )
                except Exception:
                    pass

                # Stuck-loop guard: if exact same action+target repeated twice without progress, add guidance
                if len(self._state["steps"]) >= 2:
                    prev_s = self._state["steps"][-2]
                    if prev_s.get("action") == action and prev_s.get("target") == step_entry["target"] and action in {"click", "double_click"}:
                        step_entry["detail"] = f"{step_entry['detail']} (Hint: try a different element, hotkey, or open_app if unchanged)"

                # Small settle pause + refresh live snapshot so UI preview shows real post-action desktop
                await asyncio.sleep(0.45)
                try:
                    post_snap = await asyncio.to_thread(
                        capture_desktop_snapshot,
                        monitor_index=monitor_index,
                        include_uia=(brain == "hybrid"),
                    )
                    self._latest_snapshot = post_snap
                    self._state["active_window"] = post_snap.active_window
                    self._state["detected_elements"] = len(post_snap.elements)
                except Exception:
                    pass

            if self._cancel_requested:
                self._state["status"] = "stopped"
                self._state["status_message"] = self._cancel_reason or "Stopped by user."
            else:
                self._state["status"] = "completed"
                self._state["summary"] = f"Reached max steps ({max_steps}). Review screen & step log."
                self._state["status_message"] = self._state["summary"]
            self._state["finished_at"] = _utc_iso()

        except (LMStudioError, Exception) as exc:
            self._state["status"] = "error"
            self._state["error"] = str(exc)
            self._state["status_message"] = f"Pilot error: {exc}"
            self._state["finished_at"] = _utc_iso()
        finally:
            killswitch.stop()
            self.overlay.hide()
            self._pending_approval = None

    async def run_paint_masterwork(
        self,
        *,
        subject: str,
        model_key: str = "",
        polish_rounds: int = 3,
        target_score: int = 86,
        replay_in_paint: bool = False,
        allow_custom_rgb: bool = True,
        monitor_index: int = 1,
    ) -> dict[str, Any]:
        """
        Runs a pure-local multi-stage MS Paint art simulation + Vision Critic polish
        offscreen without hijacking the mouse, and optionally replays the winning
        masterwork live into Windows 11 MS Paint.
        """
        clean_subject = subject.strip()
        if not clean_subject:
            raise ValueError("Please provide a subject to paint.")

        models = await self.list_brain_models()
        chosen_model = model_key.strip() or models["default_hybrid_model"]
        if not chosen_model:
            raise RuntimeError("No local vision model found in LM Studio.")

        try:
            from backend.operator.sd_refiner import stop_local_sd_server

            await stop_local_sd_server()
        except Exception:
            pass
        base_url, identifier = await self.lmstudio.ensure_chat_model(
            chosen_model,
            context_length=8192,
        )

        act_tok = self.lmstudio.begin_activity(
            f"Paint Sim: {clean_subject[:40]}",
            chosen_model,
            kind="pilot",
        )
        try:
            sim = await run_local_masterwork_simulation(
                base_url=base_url,
                model=identifier,
                subject=clean_subject,
                polish_rounds=max(0, min(int(polish_rounds), 6)),
                target_score=max(50, min(int(target_score), 98)),
            )
        finally:
            self.lmstudio.end_activity(act_tok)

        replay_res: dict[str, Any] | None = None
        if replay_in_paint and sim.get("strokes"):
            # Launch/focus MS Paint and replay the winning strokes live
            snap0 = await asyncio.to_thread(
                capture_desktop_snapshot, monitor_index=monitor_index, include_uia=True
            )
            if "paint" not in (snap0.active_window or "").lower():
                await asyncio.to_thread(
                    execute_desktop_action,
                    {"action": "open_app", "app": "paint"},
                    snap0,
                    overlay=self.overlay,
                    show_overlay=False,
                    dry_run=False,
                )
                await asyncio.sleep(1.2)
                snap0 = await asyncio.to_thread(
                    capture_desktop_snapshot, monitor_index=monitor_index, include_uia=True
                )

            replay_res = await asyncio.to_thread(
                execute_desktop_action,
                {
                    "action": "draw_strokes",
                    "coord_space": "canvas100",
                    "brush_size": 5.0,
                    "allow_custom_rgb": allow_custom_rgb,
                    "strokes": sim["strokes"],
                },
                snap0,
                overlay=self.overlay,
                show_overlay=False,
                dry_run=False,
                should_cancel=lambda: self._cancel_requested,
            )

        return {
            **{k: v for k, v in sim.items() if k != "strokes"},
            "replay": replay_res,
        }

    def start_uitars_install(self) -> dict[str, Any]:
        """Launches `lms get mradermacher/UI-TARS-1.5-7B-GGUF@Q4_K_M --gguf -y` in the background."""
        if self._install_state.get("running"):
            return self._install_state

        lms_bin = shutil.which("lms") or "lms"
        self._install_state = {
            "running": True,
            "done": False,
            "ok": False,
            "repo": UI_TARS_HF_SPEC,
            "log": "Starting LM Studio download of UI-TARS-1.5-7B (Q4_K_M + vision projector, ~6.0 GB)...",
            "error": None,
        }

        async def _runner() -> None:
            def _exec() -> tuple[int, str]:
                proc = subprocess.Popen(
                    [lms_bin, "get", UI_TARS_HF_SPEC, "--gguf", "-y"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                self._install_proc = proc
                tail_lines: list[str] = []
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if line:
                        tail_lines.append(line)
                        tail_lines = tail_lines[-12:]
                        self._install_state["log"] = "\n".join(tail_lines)
                code = proc.wait()
                return code, "\n".join(tail_lines)

            try:
                code, out = await asyncio.to_thread(_exec)
                self._install_state["running"] = False
                self._install_state["done"] = True
                self._install_state["ok"] = code == 0
                if code != 0:
                    self._install_state["error"] = f"lms get exited with code {code}"
                self._install_state["log"] = out or ("UI-TARS-1.5-7B installed!" if code == 0 else "Install failed")
            except Exception as exc:
                self._install_state["running"] = False
                self._install_state["done"] = True
                self._install_state["ok"] = False
                self._install_state["error"] = str(exc)

        asyncio.create_task(_runner(), name="penelope-install-uitars")
        return self._install_state
