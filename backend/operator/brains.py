from __future__ import annotations

import json
import re
from typing import Any

import httpx

from backend.config import assert_loopback_url
from backend.operator.screen import ScreenSnapshot, format_elements_prompt

_HYBRID_SYSTEM_PROMPT = """You are Penelope Pilot, a fast, local Windows Desktop Operator running on the user's PC.
You see a Windows screenshot overlaid with numbered Set-of-Mark boxes [1], [2], [3]... from Windows UI Automation, plus a structured list of those clickable elements.

Respond with ONLY a single valid JSON object (no markdown fences, no extra text) representing the NEXT SINGLE action to accomplish the user's goal:
{
  "thought": "Brief 1-sentence observation and plan",
  "action": "click | double_click | right_click | type_text | press_key | hotkey | scroll | drag | draw_strokes | open_app | wait | done | call_user",
  "element_id": 12,
  "x": null,
  "y": null,
  "text": "",
  "press_enter": false,
  "key": "",
  "keys": [],
  "direction": "down",
  "amount": 420,
  "app": "",
  "strokes": [],
  "sensitive": false,
  "summary": ""
}

Rules:
1. Prefer `element_id` from the numbered Windows UIA list whenever the target button/input/menu is listed (it gives pixel-exact coordinates!).
2. If the target is NOT in the UIA list (e.g., web page canvas or icon), omit `element_id` and supply pixel `x` and `y` in the screenshot's dimensions (0..vlm_width, 0..vlm_height).
3. To open a Windows app fast, use `action: "open_app"` with `app: "calculator" | "notepad" | "explorer" | "settings" | "paint" | "terminal" | "<app name>"`.
4. For drawing in MS Paint or any canvas, use `action: "draw_strokes"` with `"coord_space": "canvas100"`, `"brush_size": 6`, and a rich, layered `strokes` list in ONE step!
   In `"coord_space": "canvas100"`, x=0..100 is left-to-right across the white canvas, y=0..100 is top-to-bottom, and (50, 50) is dead center (circles use uniform radius so r=12 is always a true round circle!).
   Each stroke supports layered Painter's-Algorithm solid fills (`fill_color` paints opaquely BEFORE the crisp `color_name` outline, so overlapping wheels, windows, hubcaps, and headlights stack cleanly without bleeding!):
   - `{"type": "rect", "x": 22, "y": 46, "w": 56, "h": 22, "color_name": "Black", "fill_color": "Red"}`
   - `{"type": "polyline", "points": [[33, 46], [40, 26], [60, 26], [67, 46]], "closed": true, "color_name": "Black", "fill_color": "Red"}`
   - `{"type": "polyline", "points": [[42, 44], [45, 30], [53, 30], [53, 44]], "closed": true, "color_name": "Black", "fill_color": "Light turquoise"}`
   - `{"type": "circle", "cx": 34, "cy": 70, "r": 11, "color_name": "Black", "fill_color": "Grey"}`
   - `{"type": "circle", "cx": 34, "cy": 70, "r": 5, "color_name": "Black", "fill_color": "Light grey"}`
   - `{"type": "ellipse", "cx": 78, "cy": 54, "rx": 3, "ry": 4.5, "color_name": "Black", "fill_color": "Yellow"}`
   - `{"type": "arc", "cx": 50, "cy": 50, "r": 12, "start_deg": 0, "end_deg": 180, "color_name": "Black"}`
   - `{"type": "line", "x1": 10, "y1": 84, "x2": 90, "y2": 84, "color_name": "Grey"}`
   Drawing best practices:
   - As soon as MS Paint is open on screen, call `action: "draw_strokes"` IMMEDIATELY — do NOT click Rectangle/Oval/Brush/Color buttons yourself (draw_strokes automatically selects Brush, sets size, switches colors, and paints layered fills!).
   - Keep all coordinates cleanly inside x=10..90, y=12..88 so nothing clips at the edges.
   - Paint back-to-front in ONE complete `strokes` array (e.g. ground/sky -> main body -> cabin/windows -> details/doors/headlights -> outer tires -> inner wheel rims).
   - Supported Paint `color_name` / `fill_color` values: Black, Grey, Dark red, Red, Orange, Yellow, Green, Turquoise, Indigo, Purple, White, Light grey, Brown, Rose, Gold, Light yellow, Lime, Light turquoise, Blue-grey, Lavender.
   - CRITICAL: Once `RECENT STEPS` already contains a successful `draw_strokes` AND the drawn object is visible on the canvas, return `action: "done"` IMMEDIATELY! Never draw a duplicate second pass on top.
5. Set `"sensitive": true` before deleting files, sending messages/emails, making purchases, or running destructive commands.
6. As soon as the user's goal is clearly achieved on screen, return `action: "done"` with a concise `summary`.
7. Never repeat the exact same failed click more than twice — try a different element, hotkey, or `call_user` if blocked.
"""

_UITARS_PROMPT_TEMPLATE = """You are a GUI agent. You are given a task and your action history, with screenshots. You need to perform the next action to complete the task.

## Output Format
```
Thought: ...
Action: ...
```

## Action Space
click(start_box='<|box_start|>(x1,y1)<|box_end|>')
left_double(start_box='<|box_start|>(x1,y1)<|box_end|>')
right_single(start_box='<|box_start|>(x1,y1)<|box_end|>')
drag(start_box='<|box_start|>(x1,y1)<|box_end|>', end_box='<|box_start|>(x3,y3)<|box_end|>')
hotkey(key='ctrl c') # Split keys with a space and use lowercase. Also, do not use more than 3 keys in one hotkey action.
type(content='xxx') # Use escape characters \\', \\", and \\n in content part to ensure we can parse the content in normal python string format. If you want to submit your input, use \\n at the end of content.
scroll(start_box='<|box_start|>(x1,y1)<|box_end|>', direction='down or up or right or left')
wait() # Sleep for 5s and take a screenshot to check for any changes.
finished(content='xxx') # Use escape characters \\', \\", and \\n in content part to ensure we can parse the content in normal python string format.

## Note
- Use English in `Thought` part.
- Write a small plan and finally summarize your next action (with its target element) in one sentence in `Thought` part.

## User Instruction
{instruction}
"""


def _strip_think(raw: str) -> str:
    return re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()


def _extract_json_object(raw: str) -> dict[str, Any]:
    cleaned = _strip_think(raw)
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        snippet = cleaned[start : end + 1]
        try:
            obj = json.loads(snippet)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    raise ValueError(f"Could not parse JSON action from local vision model: {raw[:240]}")


def _parse_box_coords(expr: str) -> tuple[float, float] | None:
    # Matches '(x, y)', '(x1, y1, x2, y2)', '<|box_start|>(x,y)<|box_end|>', 'x y'
    nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", expr)]
    if len(nums) >= 4:
        return (nums[0] + nums[2]) / 2.0, (nums[1] + nums[3]) / 2.0
    if len(nums) >= 2:
        return nums[0], nums[1]
    return None


def parse_uitars_output(raw: str, vlm_width: int, vlm_height: int) -> dict[str, Any]:
    """
    Parses UI-TARS-1.5 / UI-TARS native `Thought: ... / Action: ...` response
    into Penelope's normalized action dictionary.
    """
    text = _strip_think(raw)
    thought = ""
    m_th = re.search(r"Thought:\s*(.*?)(?=\nAction:|\Z)", text, flags=re.S | re.I)
    if m_th:
        thought = m_th.group(1).strip()

    m_act = re.search(r"Action:\s*(.+)", text, flags=re.S | re.I)
    act_line = m_act.group(1).strip() if m_act else text.strip()
    act_line = act_line.splitlines()[0].strip()

    m_fn = re.match(r"([a-zA-Z_]+)\((.*)\)", act_line)
    if not m_fn:
        return {
            "thought": thought or text[:180],
            "action": "call_user",
            "summary": f"UI-TARS returned unrecognized action: {act_line[:140]}",
        }

    fn = m_fn.group(1).lower()
    args_str = m_fn.group(2)

    def _arg(name: str) -> str:
        m = re.search(rf"{name}\s*=\s*(['\"])((?:\\.|(?!\1).)*)\1", args_str)
        if m:
            val = m.group(2)
            return val.replace("\\n", "\n").replace("\\'", "'").replace('\\"', '"')
        return ""

    # Determine coordinate space: UI-TARS-1.5 uses smart-resized pixel coordinates (0..vlm_w),
    # while UI-TARS-1.0 uses normalized 0..1000. If either x or y > 1000 -> definitely vlm pixels;
    # otherwise vlm_width ~ 1280 makes vlm vs norm1000 unambiguous if > 1000.
    # For UI-TARS-1.5-7B specifically, official inference uses vlm image pixel space!
    def _coord_space_for(x: float, y: float) -> str:
        if x <= 1.0 and y <= 1.0:
            return "norm1000"  # edge case 0..1
        # UI-TARS-1.5 outputs direct pixel coords on the input image sent to the VLM
        return "vlm"

    if fn in {"click", "left_single", "left_double", "right_single"}:
        box = _arg("start_box") or _arg("point") or args_str
        coords = _parse_box_coords(box)
        act_map = {
            "click": "click",
            "left_single": "click",
            "left_double": "double_click",
            "right_single": "right_click",
        }
        if not coords:
            return {"thought": thought, "action": "call_user", "summary": "UI-TARS omitted click coordinates."}
        x, y = coords
        if x <= 1.0 and y <= 1.0:
            x, y = x * 1000.0, y * 1000.0
            cs = "norm1000"
        else:
            cs = _coord_space_for(x, y)
        return {
            "thought": thought,
            "action": act_map[fn],
            "x": x,
            "y": y,
            "coord_space": cs,
            "raw_uitars": act_line,
        }

    if fn == "drag":
        s_coords = _parse_box_coords(_arg("start_box"))
        e_coords = _parse_box_coords(_arg("end_box"))
        if not s_coords or not e_coords:
            return {"thought": thought, "action": "call_user", "summary": "UI-TARS drag missing start/end box."}
        return {
            "thought": thought,
            "action": "drag",
            "x": s_coords[0],
            "y": s_coords[1],
            "end_x": e_coords[0],
            "end_y": e_coords[1],
            "coord_space": _coord_space_for(s_coords[0], s_coords[1]),
            "raw_uitars": act_line,
        }

    if fn == "type":
        content = _arg("content")
        return {
            "thought": thought,
            "action": "type_text",
            "text": content,
            "press_enter": content.endswith("\n"),
            "raw_uitars": act_line,
        }

    if fn == "hotkey":
        key_str = _arg("key")
        keys = [k for k in re.split(r"[\s+]+", key_str) if k]
        return {
            "thought": thought,
            "action": "hotkey",
            "keys": keys,
            "raw_uitars": act_line,
        }

    if fn == "scroll":
        coords = _parse_box_coords(_arg("start_box"))
        direction = (_arg("direction") or "down").lower()
        return {
            "thought": thought,
            "action": "scroll",
            "x": coords[0] if coords else None,
            "y": coords[1] if coords else None,
            "coord_space": _coord_space_for(coords[0], coords[1]) if coords else "vlm",
            "direction": direction,
            "amount": 480,
            "raw_uitars": act_line,
        }

    if fn == "wait":
        return {"thought": thought, "action": "wait", "seconds": 1.5, "raw_uitars": act_line}

    if fn == "finished":
        return {
            "thought": thought,
            "action": "done",
            "summary": _arg("content") or thought or "Task completed.",
            "raw_uitars": act_line,
        }

    if fn == "call_user":
        return {
            "thought": thought,
            "action": "call_user",
            "summary": _arg("content") or thought or "UI-TARS requested user assistance.",
            "raw_uitars": act_line,
        }

    return {
        "thought": thought,
        "action": "call_user",
        "summary": f"Unhandled UI-TARS action: {act_line[:140]}",
    }


async def _call_local_vlm(
    *,
    base_url: str,
    model_identifier: str,
    messages: list[dict[str, Any]],
    temperature: float = 0.1,
    max_tokens: int = 384,
    disable_thinking: bool = True,
) -> str:
    """Strictly loopback call to local LM Studio VLM (127.0.0.1)."""
    url = assert_loopback_url(base_url) + "/chat/completions"
    payload: dict[str, Any] = {
        "model": model_identifier,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if disable_thinking:
        payload["reasoning_effort"] = "none"

    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0)) as client:
        resp = await client.post(url, json=payload)
        if resp.status_code == 400 and disable_thinking:
            # Fallback if a specific model/runtime doesn't accept reasoning_effort
            payload.pop("reasoning_effort", None)
            resp = await client.post(url, json=payload)
        if resp.status_code != 200:
            raise RuntimeError(
                f"Local LM Studio vision model returned HTTP {resp.status_code}: {resp.text[:300]}"
            )
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("Local LM Studio returned empty choices.")
        return str((choices[0].get("message") or {}).get("content") or "").strip()


async def plan_hybrid_step(
    *,
    base_url: str,
    model_identifier: str,
    goal: str,
    snapshot: ScreenSnapshot,
    history: list[dict[str, Any]],
) -> dict[str, Any]:
    """Option 1 Brain: Hybrid Windows UI Automation Set-of-Mark + Local Vision (Gemma 4 / Qwen VL)."""
    hist_lines = [
        f"Step {h['step']}: {h['action']} -> {h.get('detail', '')}"
        for h in history[-6:]
    ]
    hist_block = "\n".join(hist_lines) if hist_lines else "(None yet)"
    elements_text = format_elements_prompt(snapshot.elements, max_items=60)

    canvas_note = ""
    if snapshot.canvas_rect is not None and snapshot.width > 0 and snapshot.height > 0:
        cx, cy, cw, ch = snapshot.canvas_rect
        sx = snapshot.vlm_width / float(snapshot.width)
        sy = snapshot.vlm_height / float(snapshot.height)
        vl = int(round(cx * sx))
        vt = int(round(cy * sy))
        vr = int(round((cx + cw) * sx))
        vb = int(round((cy + ch) * sy))
        vcx = (vl + vr) // 2
        vcy = (vt + vb) // 2
        canvas_note = (
            f"PAINT CANVAS BOUNDS (VLM px): left={vl}, top={vt}, right={vr}, bottom={vb}, "
            f"width={vr - vl}, height={vb - vt}, center=({vcx}, {vcy})\n"
        )

    user_prompt = (
        f"GOAL: {goal}\n"
        f"ACTIVE WINDOW: {snapshot.active_window or 'Desktop'}\n"
        f"IMAGE SIZE: {snapshot.vlm_width}x{snapshot.vlm_height} (screen {snapshot.width}x{snapshot.height})\n"
        f"{canvas_note}\n"
        f"RECENT STEPS:\n{hist_block}\n\n"
        f"NUMBERED WINDOWS UI ELEMENTS (prefer element_id!):\n{elements_text}\n\n"
        "Return ONLY the next single JSON action object."
    )

    messages = [
        {"role": "system", "content": _HYBRID_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": user_prompt},
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:image/jpeg;base64,{snapshot.vlm_annotated_b64}"
                    },
                },
            ],
        },
    ]

    raw = await _call_local_vlm(
        base_url=base_url,
        model_identifier=model_identifier,
        messages=messages,
        temperature=0.1,
        max_tokens=1400,
    )
    plan = _extract_json_object(raw)
    if plan.get("action") == "draw_strokes":
        cs = str(plan.get("coord_space") or "").strip().lower()
        if cs in {"canvas100", "vlm", "norm1000", "screen"}:
            plan["coord_space"] = cs
        else:
            # Auto-detect canvas100 (all stroke coords <= 105) vs vlm pixels
            max_coord = 0.0
            for st in plan.get("strokes") or []:
                if not isinstance(st, dict):
                    continue
                for k in ("x", "y", "x1", "y1", "x2", "y2", "cx", "cy"):
                    v = st.get(k)
                    if isinstance(v, (int, float)):
                        max_coord = max(max_coord, abs(float(v)))
                for pt in st.get("points") or []:
                    if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                        max_coord = max(max_coord, abs(float(pt[0])), abs(float(pt[1])))
            plan["coord_space"] = "canvas100" if (0 < max_coord <= 105.0) else "vlm"
    elif plan.get("element_id") is None and plan.get("x") is not None:
        plan["coord_space"] = "vlm"
    plan["brain"] = "hybrid"
    return plan


async def plan_uitars_step(
    *,
    base_url: str,
    model_identifier: str,
    goal: str,
    snapshot: ScreenSnapshot,
    history: list[dict[str, Any]],
) -> dict[str, Any]:
    """Option 2 Brain: Native UI-TARS-1.5-7B Pure Pixel-to-Action GUI Model via LM Studio."""
    hist_note = ""
    if history:
        lines = [
            f"- Step {h['step']}: {h.get('raw_uitars') or h.get('action')} ({h.get('detail', '')})"
            for h in history[-5:]
        ]
        hist_note = "\nPrevious actions taken:\n" + "\n".join(lines)

    prompt = _UITARS_PROMPT_TEMPLATE.format(instruction=goal + hist_note)
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:image/jpeg;base64,{snapshot.vlm_raw_b64}"
                    },
                },
            ],
        }
    ]

    raw = await _call_local_vlm(
        base_url=base_url,
        model_identifier=model_identifier,
        messages=messages,
        temperature=0.0,
        max_tokens=256,
    )
    plan = parse_uitars_output(raw, snapshot.vlm_width, snapshot.vlm_height)
    plan["brain"] = "ui_tars"
    return plan
