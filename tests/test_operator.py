from backend.operator.actions import is_sensitive_action, resolve_action_target
from backend.operator.brains import parse_uitars_output
from backend.operator.screen import ScreenSnapshot, UIElement


def _fake_snapshot() -> ScreenSnapshot:
    return ScreenSnapshot(
        width=1920,
        height=1080,
        monitor_left=0,
        monitor_top=0,
        active_window="Calculator",
        elements=[
            UIElement(id=1, name="Seven", control_type="Button", x=100, y=200, w=60, h=40, cx=130, cy=220),
            UIElement(id=2, name="Delete All Files", control_type="Button", x=300, y=400, w=120, h=40, cx=360, cy=420),
        ],
        raw_jpeg=b"",
        annotated_jpeg=b"",
        vlm_width=1280,
        vlm_height=720,
        vlm_raw_b64="",
        vlm_annotated_b64="",
        captured_at=0.0,
    )


def test_uitars_output_parser_click_and_type() -> None:
    raw_click = "Thought: Click the Start button.\nAction: click(start_box='<|box_start|>(640,360)<|box_end|>')"
    plan = parse_uitars_output(raw_click, 1280, 720)
    assert plan["action"] == "click"
    assert plan["x"] == 640.0
    assert plan["y"] == 360.0
    assert plan["coord_space"] == "vlm"

    snap = _fake_snapshot()
    tx, ty, _ = resolve_action_target(plan, snap)
    assert tx == 960
    assert ty == 540

    raw_type = "Thought: Type query.\nAction: type(content='hello world\\n')"
    tplan = parse_uitars_output(raw_type, 1280, 720)
    assert tplan["action"] == "type_text"
    assert tplan["text"] == "hello world\n"
    assert tplan["press_enter"] is True

    raw_done = "Thought: All set.\nAction: finished(content='Done!')"
    dplan = parse_uitars_output(raw_done, 1280, 720)
    assert dplan["action"] == "done"
    assert dplan["summary"] == "Done!"


def test_uia_element_resolution_and_sensitivity_guard() -> None:
    snap = _fake_snapshot()
    tx, ty, el = resolve_action_target({"action": "click", "element_id": 1}, snap)
    assert (tx, ty) == (130, 220)
    assert el is not None and el.name == "Seven"
    sens, _ = is_sensitive_action({"action": "click", "element_id": 1}, el, "Calculator")
    assert sens is False

    _, _, del_el = resolve_action_target({"action": "click", "element_id": 2}, snap)
    sens_del, reason = is_sensitive_action({"action": "click", "element_id": 2}, del_el, "Explorer")
    assert sens_del is True
    assert "delete" in reason.lower()


def test_sd_refiner_command_builder(tmp_path) -> None:
    from backend.operator.sd_refiner import build_sd_img2img_cmd

    cmd = build_sd_img2img_cmd(
        sd_cli=tmp_path / "sd-cli.exe",
        model_path=tmp_path / "DreamShaperXL_Turbo_v2_1.safetensors",
        init_img_path=tmp_path / "init.png",
        out_img_path=tmp_path / "out.png",
        prompt="sunset crimson fastback coupe on desert highway",
        width=1200,
        height=600,
        steps=7,
        cfg_scale=2.0,
        strength=0.48,
        seed=77,
        vae_tiling=True,
        vae_on_cpu=True,
    )
    assert cmd[0].endswith("sd-cli.exe")
    assert "-W" in cmd and cmd[cmd.index("-W") + 1] == "1152"
    assert "-H" in cmd and cmd[cmd.index("-H") + 1] == "576"
    assert "--strength" in cmd and cmd[cmd.index("--strength") + 1] == "0.48"
    assert "--vae-tiling" in cmd
    assert "--backend" in cmd and cmd[cmd.index("--backend") + 1] == "vae=cpu"


def test_sd_server_cmd_and_portrait_engine(tmp_path) -> None:
    from backend.operator.portrait_painter import (
        PORTRAIT_SPEED_MODES,
        build_portrait_prompt,
        compute_portrait_metrics,
    )
    from backend.operator.portrait_shaders import render_portrait_underpainting
    from backend.operator.sd_refiner import build_sd_extra_args_tag, build_sd_server_cmd

    srv_cmd = build_sd_server_cmd(
        sd_server=tmp_path / "sd-server.exe",
        model_path=tmp_path / "DreamShaperXL_Turbo_v2_1.safetensors",
        port=8795,
    )
    assert "--attn-type" in srv_cmd and srv_cmd[srv_cmd.index("--attn-type") + 1] == "flash"
    assert "--conv-direct" in srv_cmd and srv_cmd[srv_cmd.index("--conv-direct") + 1] == "on"
    assert "--backend" in srv_cmd and srv_cmd[srv_cmd.index("--backend") + 1] == "vulkan0"

    tag = build_sd_extra_args_tag(steps=5, cfg_scale=1.0, scheduler="ays", strength=0.76)
    assert "<sd_cpp_extra_args>" in tag and '"sample_steps":5' in tag and '"strength":0.76' in tag

    assert set(PORTRAIT_SPEED_MODES.keys()) == {"turbo", "studio", "gallery"}
    prompt = build_portrait_prompt("weathered sea captain", lighting="rembrandt", pose="three_quarter_left")
    assert "Rembrandt" in prompt and "weathered sea captain" in prompt

    img = render_portrait_underpainting(384, 480, lighting="rembrandt", beard=True, bokeh_count=4)
    assert img.size == (384, 480) and img.mode == "RGB"
    metrics = compute_portrait_metrics(img)
    assert metrics["dynamic_range"] > 30.0
    assert metrics["mean_luma"] > 10.0


def test_live_canvas_zero_clipboard_and_speed_config(tmp_path) -> None:
    import inspect
    from PIL import Image
    from backend.operator import live_canvas, portrait_painter

    # Regression guard: push_image_to_mspaint executable code must NEVER touch Clipboard or SendKeys!
    src = inspect.getsource(portrait_painter.push_image_to_mspaint)
    code_only = src.split('"""')[-1]
    assert "Clipboard" not in code_only
    assert "SendKeys" not in code_only
    assert "AppActivate" not in code_only

    # Speed clamping & persistence
    assert live_canvas.clamp_paint_speed(0.01) == 0.1
    assert live_canvas.clamp_paint_speed(42.0) == 10.0
    cfg = live_canvas.set_paint_speed_config(0.8, instant=False)
    assert cfg["speed"] == 0.8 and cfg["instant"] is False
    loaded = live_canvas.get_paint_speed_config()
    assert loaded["speed"] == 0.8 and loaded["instant"] is False

    # Atomic file IPC publish without launching UI window
    sample = Image.new("RGB", (128, 160), (140, 90, 70))
    res = live_canvas.publish_live_paint_frame(
        sample,
        banner="Unit Test Frame",
        speed=1.0,
        instant=False,
        ensure_window=False,
    )
    assert res["ok"] is True
    assert res["state"]["speed"] == 1.0
    assert res["state"]["banner"] == "Unit Test Frame"


def test_paint_studio_intent_detection_and_security() -> None:
    from backend.operator.paint_studio import (
        build_studio_prompt,
        detect_paint_intent,
        resolve_paint_image_file,
    )

    p1 = detect_paint_intent("Paint me a Rembrandt portrait of an elderly fisherman")
    assert p1 is not None
    assert p1["category"] == "portrait"
    assert p1["aspect"] == "portrait"
    assert "fisherman" in p1["subject"].lower()

    p2 = detect_paint_intent("Create a realistic picture of a red sports car on a desert highway at sunset")
    assert p2 is not None
    assert p2["category"] == "artwork"
    assert p2["style"] == "photo"
    assert p2["aspect"] == "landscape"

    # Must NOT trigger on non-painting questions or CAD/code requests
    assert detect_paint_intent("How do you paint house walls?") is None
    assert detect_paint_intent("Who painted the Mona Lisa?") is None
    assert detect_paint_intent("Design a 3D print CAD model of a gear") is None

    prompt = build_studio_prompt("snowy alpine cabin", category="artwork", style="watercolor")
    assert "watercolor" in prompt.lower() and "snowy alpine cabin" in prompt.lower()

    # Path traversal guard
    assert resolve_paint_image_file("../secret.txt") is None
    assert resolve_paint_image_file("..\\..\\Windows\\win.ini") is None


def test_pilot_skydive_vram_audit_and_virtual_screen_overlay() -> None:
    import inspect
    from backend.operator import engine, overlay

    eng_src = inspect.getsource(engine.DesktopOperatorEngine)
    # Audit logging must call real Database.log_tool_event (never nonexistent log_audit)
    assert "log_tool_event(" in eng_src
    assert "log_audit(" not in eng_src
    # Must stop warm Vulkan SD server before loading LM Studio Vision LLM
    assert "stop_local_sd_server" in eng_src
    # Must detect both gemma4 and gemma-4 keys
    assert '"gemma4"' in eng_src

    ov_src = inspect.getsource(overlay.DesktopOverlayHUD._run_loop)
    # Must query Windows Virtual Screen metrics (76..79) so Monitor 2 negative coords work
    assert "GetSystemMetrics(76)" in ov_src
    assert "GetSystemMetrics(78)" in ov_src
