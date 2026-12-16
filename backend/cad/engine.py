from __future__ import annotations

import asyncio
from collections import OrderedDict
import hashlib
import json
import math
import queue
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from backend.config import DATA_DIR, assert_loopback_url, ensure_data_dirs
from backend.cad import brep as _brep
from backend.cad import gen3d as _gen3d
from backend.cad.fast_compiler import _extract_paint, fast_compile_cad_script, fast_enhance_prompt
from backend.cad.vision_critic import inspect_cad_visually, render_4view_contact_sheet
from backend.cad.dsl import (
    CAD_MATERIALS,
    ENGINEERING_MATERIALS,
    CADBuildArtifact,
    CADExecutionError,
    CADSecurityError,
    _build_orthographic_blueprint,
    _count_connected_parts,
    _fast_stl_bytes,
    apply_script_parameters,
    execute_cad_script,
    extract_script_parameters,
)
from backend.llm.lmstudio import LMStudioClient
from trimesh.visual.material import PBRMaterial as _PBRMaterial
import io as _io
import numpy as _np
import trimesh as _trimesh

CAD_PROJECTS_DIR = DATA_DIR / "cad_projects"
_ARTIFACT_CACHE: OrderedDict[str, CADBuildArtifact] = OrderedDict()
_ARTIFACT_CACHE_LOCK = threading.Lock()
_ARTIFACT_CACHE_MAX = 128

# Write-behind hot project mirror for sub-millisecond read-after-write consistency + non-blocking NTFS flush
_MEM_PROJECTS: OrderedDict[str, dict[str, Any]] = OrderedDict()
_DELETED_PIDS: set[str] = set()
_MEM_LOCK = threading.Lock()
_MEM_MAX = 64
_DISK_FLUSH_Q: queue.Queue[tuple[str, Path, dict[str, bytes], set[str]]] = queue.Queue()
_DISK_WRITER_STARTED = False


def _disk_flush_worker() -> None:
    while True:
        pid, pdir, files_map, unlink_names = _DISK_FLUSH_Q.get()
        try:
            with _MEM_LOCK:
                if pid in _DELETED_PIDS:
                    continue
            pdir.mkdir(parents=True, exist_ok=True)
            for fname, data in files_map.items():
                (pdir / fname).write_bytes(data)
            for uname in unlink_names:
                uf = pdir / uname
                if uf.exists():
                    uf.unlink()
        except Exception:
            pass
        finally:
            _DISK_FLUSH_Q.task_done()


def _ensure_disk_writer() -> None:
    global _DISK_WRITER_STARTED
    if not _DISK_WRITER_STARTED:
        _DISK_WRITER_STARTED = True
        threading.Thread(target=_disk_flush_worker, name="cad-disk-flush", daemon=True).start()

CAD_TEMPLATES: dict[str, dict[str, str]] = {
    "cyber_hypercar": {
        "title": "Futuristic Cyberpunk Hypercar (160mm)",
        "category": "Automotive",
        "prompt": "Design a 160mm futuristic cyberpunk hypercar with ultra-low wedge aero body, sculpted side intakes, wrap-around jet-fighter tinted glass canopy, satin carbon splitter/diffuser, swan-neck GT wing, dorsal shark fin, full-width LED bars, and 7-spoke deep-dish wheels.",
        "code": """# Parametric Futuristic Cyberpunk Hypercar (mm)
cad.set_title("Futuristic Cyberpunk Hypercar")

car_length = 160.0   # Overall hypercar length (mm)
car_width = 72.0     # Wide muscular fender stance (mm)
car_height = 39.5    # Ultra-low wedge roof height (mm)
ride_height = 6.2    # Ground clearance under aero splitter (mm)
wheel_r = 13.5       # Deep-dish sports wheel radius (mm)
wing_height = 7.5    # Swan-neck GT wing elevation (mm)
diffuser_fins = 4    # Rear carbon diffuser aero strakes
spokes = 7           # Brushed alloy wheel spokes

cad.sculpt_vehicle(
    style="hypercar",
    length=car_length,
    width=car_width,
    height=car_height,
    ride_height=ride_height,
    wheel_r=wheel_r,
    wheel_w=10.5,
    spokes=spokes,
    wing_style="swan_neck",
    wing_height=wing_height,
    dorsal_fin=True,
    roof_scoop=False,
    diffuser_fins=diffuser_fins,
    side_intakes=True,
    headlight_style="bar",
    taillight_style="bar",
    paint_material="paint",
)
""",
    },
    "classic_train": {
        "title": "Steam Locomotive & Passenger Train",
        "category": "Vehicles",
        "prompt": "Design a classic steam locomotive train with pressurized boiler, flared smokestack, brass steam domes, front cowcatcher, engineer cab with arched roof, flanged steel rail wheels, and a coupled passenger coach.",
        "code": """# Parametric Steam Locomotive & Coupled Passenger Coach (mm)
cad.set_title("Steam Locomotive & Passenger Train")

loco_length = 110.0  # Locomotive length (mm)
train_width = 34.0   # Body width (mm)
train_height = 44.0  # Overall height to smokestack/roof (mm)
cars = 1             # Number of coupled passenger coaches (0-2)
car_length = 82.0    # Passenger coach length (mm)
wheel_r = 6.5        # Flanged steel rail wheel radius (mm)

cad.sculpt_train(
    style="steam",
    loco_length=loco_length,
    width=train_width,
    height=train_height,
    cars=cars,
    car_length=car_length,
    wheel_r=wheel_r,
    paint_material="paint",
)
""",
    },
    "stealth_jet": {
        "title": "Futuristic Stealth Fighter Jet (165mm)",
        "category": "Vehicles",
        "prompt": "Design a 165mm 5th-generation stealth fighter jet with swept delta wings, twin canted V-tail fins, tinted bubble cockpit canopy, dual glowing afterburners, and a desktop display stand.",
        "code": """# Parametric Futuristic Stealth Fighter Jet (mm)
cad.set_title("Futuristic Stealth Fighter Jet")

jet_length = 165.0   # Fuselage length (mm)
wingspan = 122.0     # Swept delta wingspan (mm)
jet_height = 34.0    # Fuselage & tail height (mm)

cad.sculpt_aircraft(
    style="stealth_jet",
    length=jet_length,
    wingspan=wingspan,
    height=jet_height,
    paint_material="carbon",
)
""",
    },
    "combination_wrench": {
        "title": "14mm Combination Wrench",
        "category": "Tools",
        "prompt": "14mm forged combination open end box wrench",
        "code": """# Parametric 14mm Forged Combination Wrench (mm)
cad.set_title("14mm Combination Wrench")

wrench_length = 148.0  # Overall wrench length (mm)
jaw_size = 14.0        # Metric hex nut opening (mm)
beam_thickness = 6.5   # Forged I-beam thickness (mm)

cad.sculpt_tool(
    style="wrench",
    length=wrench_length,
    size=jaw_size,
    height=beam_thickness,
    paint_material="chrome",
)
""",
    },
    "nema17_stepper": {
        "title": "NEMA 17 Stepper Electric Motor",
        "category": "Motors",
        "prompt": "NEMA 17 stepper electric motor with mounting flange and D shaft",
        "code": """# Parametric NEMA 17 Stepper Electric Motor (mm)
cad.set_title("NEMA 17 Stepper Electric Motor")

flange_size = 42.3   # Standard NEMA 17 faceplate (mm)
body_length = 42.0   # Laminated stator stack length (mm)
shaft_r = 2.5        # Precision D-cut output shaft radius (mm)
shaft_length = 22.0  # Output shaft length (mm)

cad.sculpt_electric_motor(
    style="nema_stepper",
    diameter=flange_size,
    length=body_length,
    shaft_r=shaft_r,
    shaft_len=shaft_length,
    paint_material="paint_black",
)
""",
    },
    "inline6_diesel": {
        "title": "Inline-6 Turbo Diesel Engine",
        "category": "Engines",
        "prompt": "inline 6 turbo diesel engine with turbocharger and flywheel",
        "code": """# Parametric Inline-6 Turbo Diesel Engine (mm)
cad.set_title("Inline-6 Turbo Diesel Engine")

block_length = 145.0  # Cast-iron block length (mm)
block_width = 74.0    # Block + snail turbocharger span (mm)
engine_height = 90.0  # Sump-to-valve-cover height (mm)
cylinders = 6         # Inline cylinder count
flywheel_r = 21.0     # Rear starter flywheel radius (mm)

cad.sculpt_diesel_engine(
    style="inline6_turbo",
    length=block_length,
    width=block_width,
    height=engine_height,
    cylinders=cylinders,
    flywheel_r=flywheel_r,
    paint_material="paint_red",
)
""",
    },
    "v8_supercharged": {
        "title": "V8 Supercharged Gas Engine",
        "category": "Engines",
        "prompt": "V8 supercharged muscle car gas engine with blower scoop and headers",
        "code": """# Parametric V8 Supercharged Muscle Car Gas Engine (mm)
cad.set_title("V8 Supercharged Gas Engine")

block_length = 138.0  # V8 block length (mm)
block_width = 100.0   # Span across 4-into-1 chrome headers (mm)
engine_height = 105.0 # Overall height to chrome blower scoop (mm)
flywheel_r = 20.0     # Rear clutch flywheel radius (mm)

cad.sculpt_gas_engine(
    style="v8_blower",
    length=block_length,
    width=block_width,
    height=engine_height,
    flywheel_r=flywheel_r,
    paint_material="paint_orange",
)
""",
    },
    "rc_desert_buggy": {
        "title": "1/10 RC Desert Racing Buggy",
        "category": "RC",
        "prompt": "1/10 scale RC desert buggy with roll cage shock towers and knobby tires",
        "code": """# Parametric 1/10 Scale RC Desert Racing Buggy (mm)
cad.set_title("1/10 RC Desert Racing Buggy")

chassis_length = 165.0  # Overall RC buggy length (mm)
chassis_width = 96.0    # Wide A-arm track width (mm)
cage_height = 56.0      # Tubular roll-cage height (mm)
wheel_r = 22.0          # Knobby off-road tire radius (mm)
lift_height = 11.5      # Skid-plate ground clearance (mm)

cad.sculpt_rc(
    style="buggy",
    length=chassis_length,
    width=chassis_width,
    height=cage_height,
    wheel_r=wheel_r,
    lift=lift_height,
    paint_material="paint_orange",
)
""",
    },
    "toy_car": {
        "title": "Parametric Sports Car (140mm)",
        "category": "Automotive",
        "prompt": "Design a sleek 140mm 3D-printable sports car with sculpted cabin, 4 wheels with hub rims, wheel arches, and headlights.",
        "code": """# Parametric Sports Car (140mm) — Multi-Material PBR + Watertight 3D Print STL
cad.set_title("Parametric Toy Car (140mm)")

wheel_r = 13.5
wheel_w = 9.5
track = 58.0
wb = 84.0

# Smooth lofted aerodynamic sports car body (X = length, Y = width, Z = height)
body = cad.loft_profile([
    (-70, 52, 9, 24, 0.90),
    (-56, 62, 8, 28, 0.88),
    (-32, 64, 8, 39, 0.68),
    (-6,  64, 8, 41, 0.66),
    (16,  62, 8, 36, 0.72),
    (36,  62, 8, 24, 0.86),
    (56,  58, 8, 20, 0.88),
    (70,  46, 9, 15, 0.92),
], ring_points=32)

# Cut clean wheel arches
arch = cad.cylinder(radius=wheel_r + 2.6, height=track + 20.0, center=True).rotate(90, 0, 0)
body = body - arch.translate(wb / 2.0, 0, wheel_r) - arch.translate(-wb / 2.0, 0, wheel_r)

# Lower floor pan & axles linking wheels to body (100% single watertight solid!)
floor_pan = cad.beveled_box(112, 46, 6, bevel=1.5).translate(0, 0, 10.5)
axle = cad.cylinder(radius=3.5, height=track + 2.0, center=True).rotate(90, 0, 0)
chassis = floor_pan + axle.translate(wb / 2.0, 0, wheel_r) + axle.translate(-wb / 2.0, 0, wheel_r)

# Tinted cabin windshield & side glass greenhouse inlay
glass = cad.loft_profile([
    (-34, 52, 26, 38.5, 0.70),
    (-6,  54, 27, 40.5, 0.68),
    (18,  52, 25, 35.5, 0.74),
    (28,  48, 22, 27.5, 0.80),
], ring_points=24)

# Carbon-fiber rear spoiler with dual vertical struts anchored into deck
wing = cad.beveled_box(11, 56, 3.2, bevel=0.8).rotate(0, -8, 0).translate(-64, 0, 32.5)
strut = cad.box(6, 3.5, 11).translate(-62, 0, 26.5)
spoiler = wing + strut.translate(0, -17, 0) + strut.translate(0, 17, 0)

# Front grille & rear diffuser
grille = cad.beveled_box(4, 30, 6.5, bevel=1.0).translate(69.2, 0, 11.5)
diffuser = cad.beveled_box(6, 40, 5.5, bevel=1.0).translate(-68.5, 0, 10.5)

# Side mirrors attached by stalks into cabin sides
m_stalk = cad.box(4, 7, 2.5)
m_cap = cad.beveled_box(6, 5.5, 4, bevel=1.0)
mirror_l = m_stalk.translate(18, 30, 28) + m_cap.translate(17, 33.5, 29)
mirror_r = m_stalk.translate(18, -30, 28) + m_cap.translate(17, -33.5, 29)

# Glowing LED headlights & taillights
hl = cad.beveled_box(4.5, 10, 4.2, bevel=1.0).translate(68.2, 0, 16.5)
tl = cad.beveled_box(4.0, 14, 3.6, bevel=0.9).translate(-69.0, 0, 21.0)

# Register semantic PBR parts (exports both multi-color GLB and unified watertight STL!)
cad.part(body + mirror_l + mirror_r, material="paint", name="car_body")
cad.part(chassis + spoiler + grille + diffuser, material="carbon", name="trim_chassis")
cad.part(glass, material="glass", name="greenhouse")
cad.part(hl.translate(0, 17, 0) + hl.translate(0, -17, 0), material="headlight", name="headlights")
cad.part(tl.translate(0, 16, 0) + tl.translate(0, -16, 0), material="taillight", name="taillights")

# 4 detailed multi-material wheels (dark rubber tires + brushed alloy 5-spoke rims)
cad.add_wheel(wb / 2.0, track / 2.0, wheel_r, outer_r=wheel_r, width=wheel_w, spokes=5)
cad.add_wheel(wb / 2.0, -track / 2.0, wheel_r, outer_r=wheel_r, width=wheel_w, spokes=5)
cad.add_wheel(-wb / 2.0, track / 2.0, wheel_r, outer_r=wheel_r, width=wheel_w, spokes=5)
cad.add_wheel(-wb / 2.0, -track / 2.0, wheel_r, outer_r=wheel_r, width=wheel_w, spokes=5)
""",
    },
    "l_bracket": {
        "title": "Reinforced M6 L-Bracket (60×40mm)",
        "category": "Mechanical",
        "prompt": "Design a 60mm x 40mm x 40mm reinforced M6 L-bracket with 6mm thick walls, triangular gusset rib, and 4 mounting holes.",
        "code": """# Parametric M6 Mounting L-Bracket (mm)
cad.set_title("Reinforced M6 L-Bracket")

w = 60.0
d = 40.0
h = 45.0
t = 6.0
hole_r = 3.3  # M6 clearance

base = cad.rounded_box(w, d, t, r=4.0).translate(0, 0, t / 2.0)
wall = cad.rounded_box(w, t, h, r=3.0).translate(0, -d / 2.0 + t / 2.0, h / 2.0)

# Center triangular support gusset
rib_pts = [(0, 0), (d - t - 4, 0), (0, h - t - 4)]
rib = cad.extrude_polygon(rib_pts, t, center=True).rotate(90, 0, 90).translate(0, -d / 2.0 + t, t)

bracket = base + wall + rib

# 2 base holes + 2 vertical wall holes
h_base = cad.cylinder(radius=hole_r, height=20.0, center=True)
h_wall = cad.cylinder(radius=hole_r, height=20.0, center=True).rotate(90, 0, 0)

bracket = bracket - h_base.translate(-18, 6, 3) - h_base.translate(18, 6, 3)
bracket = bracket - h_wall.translate(-18, -d / 2.0 + 3, 28) - h_wall.translate(18, -d / 2.0 + 3, 28)

cad.set_result(bracket)
""",
    },
    "spur_gear": {
        "title": "24-Tooth Mechanical Spur Gear",
        "category": "Mechanical",
        "prompt": "Design a 24-tooth mechanical spur gear with 2.2mm module, 10mm thickness, center hub, and 6 weight-reduction holes.",
        "code": """# Parametric 24-Tooth Mechanical Spur Gear (mm)
cad.set_title("24-Tooth Spur Gear")

teeth = 24
module = 2.2
thickness = 10.0
bore_r = 5.0
hub_r = 11.0
hole_r = 4.2

gear = cad.gear(teeth=teeth, module=module, thickness=thickness, bore_r=bore_r)
hub = cad.cylinder(radius=hub_r, height=thickness + 6.0, center=True) - cad.cylinder(radius=bore_r, height=thickness + 10.0, center=True)
part = gear + hub

# 6 circular weight-reduction holes around pitch ring
ring_r = (teeth * module) * 0.33
for i in range(6):
    ang = radians(i * 60)
    hole = cad.cylinder(radius=hole_r, height=thickness + 8.0, center=True).translate(ring_r * cos(ang), ring_r * sin(ang), 0)
    part = part - hole

cad.part(part, material="alloy", name="spur_gear")
""",
    },
    "phone_stand": {
        "title": "Desk Phone Stand",
        "category": "Maker",
        "prompt": "Design an angled desktop phone stand 80mm wide with front retention lip and rear USB charging cable pass-through slot.",
        "code": """# Ergonomic Desk Phone Stand (mm)
cad.set_title("Desk Phone Stand")

width = 78.0
slot_w = 18.0
side_profile = [
    (0, 0), (88, 0), (88, 12), (72, 12), (68, 22),
    (58, 22), (56, 10), (24, 10), (46, 98), (34, 102), (0, 12),
]
stand = cad.extrude_polygon(side_profile, width, center=True).rotate(90, 0, 0)

# Charging cable pass-through cutout
cable_slot = cad.rounded_box(30, slot_w, 28, r=4.0).translate(32, 0, 26)
stand = stand - cable_slot

cad.part(stand, material="paint_blue", name="phone_stand")
""",
    },
    "electronics_enclosure": {
        "title": "Electronics Project Box",
        "category": "Electronics",
        "prompt": "Design a 95x65x34mm electronics enclosure box with 3mm walls, 4 corner M3 screw bosses, USB port cutout, and side cooling vents.",
        "code": """# Parametric Electronics Project Enclosure (mm)
cad.set_title("Electronics Project Box")

length = 95.0  # X length
width = 65.0   # Y width
height = 34.0  # Z height
wall = 3.0     # wall thickness
boss_r = 4.5   # corner screw boss outer radius
screw_r = 1.6  # M3 pilot bore

outer = cad.rounded_box(length, width, height, r=5.0).translate(0, 0, height / 2.0)
cavity = cad.rounded_box(length - 2 * wall, width - 2 * wall, height, r=3.0).translate(0, 0, height / 2.0 + wall)
box = outer - cavity

# 4 internal corner screw bosses with M3 holes
bx = length / 2.0 - wall - boss_r + 1.0
by = width / 2.0 - wall - boss_r + 1.0
for sx in (-1, 1):
    for sy in (-1, 1):
        boss = cad.cylinder(radius=boss_r, height=height - wall, center=True).translate(sx * bx, sy * by, height / 2.0)
        hole = cad.cylinder(radius=screw_r, height=height + 4.0, center=True).translate(sx * bx, sy * by, height / 2.0 + 3.0)
        box = (box + boss) - hole

# Side cooling vent slots + front USB-C cutout
for i in range(-2, 3):
    vent = cad.rounded_box(3.5, width + 6.0, 14.0, r=1.2).translate(i * 10.0, 0, height * 0.56)
    box = box - vent
usb = cad.rounded_box(12.0, 12.0, 7.0, r=2.0).translate(length / 2.0, 0, 12.0)
box = box - usb

cad.part(box, material="carbon", name="enclosure")
""",
    },
    "drone_frame": {
        "title": "180mm Quadcopter X-Frame",
        "category": "Automotive",
        "prompt": "Design a symmetrical 180mm carbon quadcopter drone X-frame with 4 motor mount pads, lightening slots, and 30.5mm FC mounting holes.",
        "code": """# Parametric 180mm Quadcopter X-Frame (mm)
cad.set_title("180mm Quadcopter X-Frame")

arm_span = 165.0  # diagonal motor-to-motor span
arm_w = 13.0      # arm width
plate_t = 4.0     # frame thickness
hub_w = 46.0      # center flight-controller deck width
motor_r = 12.5    # motor mount pad radius

arm1 = cad.rounded_box(arm_span, arm_w, plate_t, r=4.0).rotate(0, 0, 45)
arm2 = cad.rounded_box(arm_span, arm_w, plate_t, r=4.0).rotate(0, 0, -45)
center_deck = cad.rounded_box(hub_w + 10.0, hub_w, plate_t + 0.8, r=7.0)
frame = arm1 + arm2 + center_deck

# 4 Motor Mount Pads with shaft + 4x M2 bolt holes
half_d = (arm_span / 2.0) * cos(radians(45))
for sx in (-1, 1):
    for sy in (-1, 1):
        mx, my = sx * half_d, sy * half_d
        pad = cad.cylinder(radius=motor_r, height=plate_t + 0.6, center=True).translate(mx, my, 0)
        shaft = cad.cylinder(radius=3.5, height=plate_t + 6.0, center=True).translate(mx, my, 0)
        frame = (frame + pad) - shaft
        for a in (0, 90, 180, 270):
            bolt = cad.cylinder(radius=1.2, height=plate_t + 6.0, center=True).translate(
                mx + 8.0 * cos(radians(a)), my + 8.0 * sin(radians(a)), 0
            )
            frame = frame - bolt

# 30.5mm Flight Controller Stack mounting holes + center weight cutout
for sx in (-1, 1):
    for sy in (-1, 1):
        fc = cad.cylinder(radius=1.6, height=plate_t + 6.0, center=True).translate(sx * 15.25, sy * 15.25, 0)
        frame = frame - fc
frame = frame - cad.rounded_box(16.0, 14.0, plate_t + 6.0, r=3.0)

cad.part(frame, material="carbon", name="drone_frame")
""",
    },
    "knurled_knob": {
        "title": "Fluted Instrument Dial Knob",
        "category": "Mechanical",
        "prompt": "Design a 36mm diameter fluted rotary control knob with 18 grip flutes, chamfered top cap, pointer indicator, and 6mm shaft bore.",
        "code": """# Parametric Fluted Instrument Dial Knob (mm)
cad.set_title("Fluted Instrument Knob")

outer_r = 18.0   # knob outer radius
height = 20.0    # knob height
flutes = 18      # grip flutes count
bore_r = 3.1     # 6mm shaft clearance

base = cad.cylinder(radius=outer_r, height=height - 2.5, center=False)
cap = cad.cone(outer_r, outer_r - 2.4, 2.5, center=False).translate(0, 0, height - 2.5)
knob = base + cap

# Cut ergonomic grip flutes around perimeter
for i in range(flutes):
    ang = radians(i * (360.0 / flutes))
    cut = cad.cylinder(radius=1.8, height=height - 2.0, segments=20, center=False).translate(
        (outer_r + 0.5) * cos(ang), (outer_r + 0.5) * sin(ang), 1.5
    )
    knob = knob - cut

# Shaft bore from bottom
knob = knob - cad.cylinder(radius=bore_r, height=height - 4.0, center=False).translate(0, 0, -0.5)

# Contrasting alloy top pointer indicator
pointer = cad.beveled_box(outer_r * 0.65, 2.4, 1.6, bevel=0.4).translate(outer_r * 0.35, 0, height + 0.2)
cad.part(knob, material="carbon", name="knob_body")
cad.part(pointer, material="alloy", name="pointer_line")
""",
    },
    "hex_organizer": {
        "title": "Hexagonal Desk Tool Cup",
        "category": "Maker",
        "prompt": "Design an 82mm hexagonal desk organizer cup with chamfered base, 3mm walls, and flared top rim.",
        "code": """# Parametric Hexagonal Desk Organizer Cup (mm)
cad.set_title("Hexagonal Desk Tool Cup")

radius = 42.0   # outer hex radius
height = 88.0   # cup height
wall = 3.2      # wall thickness

hex_outer = [(radius * cos(radians(i * 60)), radius * sin(radians(i * 60))) for i in range(6)]
hex_inner = [((radius - wall) * cos(radians(i * 60)), (radius - wall) * sin(radians(i * 60))) for i in range(6)]

body = cad.extrude_polygon(hex_outer, height, center=False)
hollow = cad.extrude_polygon(hex_inner, height, center=False).translate(0, 0, wall)
rim_outer = cad.extrude_polygon([( (radius + 2.2) * cos(radians(i * 60)), (radius + 2.2) * sin(radians(i * 60))) for i in range(6)], 5.0, center=False).translate(0, 0, height - 5.0)
cup = (body + rim_outer) - hollow

cad.part(cup, material="paint_emerald", name="hex_cup")
""",
    },
}

_CAD_SYSTEM_PROMPT = """You are Penelope CAD Architect, an expert mechanical & automotive CAD engineer.
Write clean, self-contained parametric Python code using the pre-loaded `cad` object and `math` functions (DO NOT use any `import` statements!).
All units are millimeters (mm).

STRICT COORDINATE SYSTEM (follow strictly!):
- **X axis = LENGTH** (rear is `-X`, front is `+X`; centered around `x = 0`)
- **Y axis = WIDTH** (right is `-Y`, left is `+Y`; strictly symmetric across `y = 0`)
- **Z axis = HEIGHT UP** (ground build plate is `z = 0`, upward is `+Z`)

Available API:
- `cad.set_title("Short Model Title")`
- 3D Primitives (return `Solid`):
  - `cad.loft_profile(stations, ring_points=28)` — BEST for smooth curved vehicle bodies, hoods, cabins, fenders, and housings!
    Each station is `(x, width, z_bot, z_top, top_width_ratio)` sorted along X.
    Example sports car body: 7+ stations along X from `-70` (rear) to `+70` (front nose), smoothly varying width, `z_bot` (ground clearance ~7-9mm), `z_top` (hood ~22mm, cabin roof ~41mm, rear deck ~27mm), and `top_width_ratio` (`0.88` at fenders, `0.68` at cabin).
  - `cad.add_axle_pair(x, track=58.0, wheel_r=13.5, wheel_w=9.5, spokes=5)` — BEST way to add front & rear wheels! Adds ONE solid carbon axle + saddle + BOTH left (`+track/2`) and right (`-track/2`) multi-material rubber/alloy wheels touching `z = 0`! Call twice: `cad.add_axle_pair(42, track=58)` (front) and `cad.add_axle_pair(-42, track=58)` (rear).
  - `cad.add_symmetric_pair(solid, x, y_offset, z, material="headlight", name="headlights")` — Places a strictly symmetric left/right pair at `(x, +y_offset, z)` and `(x, -y_offset, z)`! ALWAYS use this for headlights (`x ≈ +66, y_offset ≈ 17`), taillights (`x ≈ -67, y_offset ≈ 16`), exhaust tips, etc. so X and Y are NEVER swapped!
  - `cad.add_spoiler(x=-62, z_deck=25, width=54, height=6.5, material="carbon")` — Adds a winged rear spoiler with endplates + vertical struts anchored solidly into the rear deck!
  - `cad.add_side_mirrors(x=16, half_body_w=28, z=27, material="paint")` — Adds symmetric left/right side mirrors anchored solidly into the cabin doors!
  - `cad.add_wheel(x, y, z, outer_r=13.5, width=9.5, spokes=5)` — Adds a single rubber+alloy wheel at `(x, y, z)`.
  - `cad.part(solid, material="alloy", name="body")` — ALWAYS register major components with distinct semantic PBR materials so Penelope renders a realistic Fusion 360 showroom 3D GLB preview AND merges everything automatically into 1 watertight `.stl` + `.step`!
    Supported engineering materials: `"alloy"` (machined aluminum), `"steel"`, `"titanium"`, `"chrome"`, `"brass"`, `"copper"`, `"anodized_blue"`, `"anodized_red"`, `"anodized_gold"`, `"anodized_black"`, `"carbon"`, `"rubber"`, `"glass"`, `"matte_white"`, `"matte_gray"`, `"wood_oak"`, `"paint_red"`, `"paint_blue"`, `"paint_emerald"`, `"paint_orange"`, `"headlight"`, `"taillight"`.
    If you use `cad.part(...)`, do NOT also call `cad.set_result(...)` (all parts auto-union into 1 watertight solid!).
  - **ZERO-FLOAT ASSEMBLY HELPERS (USE THESE SO PARTS NEVER FLOAT!):**
    - `cad.stack_z(base, top, overlap=2.0, align_xy=True, union=False)` — Snaps `top` onto `base`'s top face (`base.z_max - overlap`). Returns ONLY `top` repositioned (NEVER write `base = cad.stack_z(base, top)` unless `union=True`!).
    - `cad.attach(base, part, face="+z"|"-z"|"+x"|"-x"|"+y"|"-y", overlap=2.0, offset=(0,0,0), union=False)` — Snaps `part` onto ANY face of `base` with exact overlap! Returns ONLY `part` repositioned (use `placed = cad.attach(base, part, face="+x")` or pass `union=True`).
    - Every Solid also has `.bounds`, `.size`, `.z_min`, `.z_max` properties for exact alignment!
  - **COMPOSABLE PRECISION ENGINEERING BUILDING BLOCKS (General-Purpose CNC / Mechanical Parts):**
    - `cad.flange_plate(outer_r=36, thickness=8, bore_r=12, bolt_count=6, bolt_circle_r=None, bolt_r=2.6)` — CNC bolted circular flange.
    - `cad.knurled_cylinder(radius=22, height=26, flutes=28, flute_depth=1.0, bore_r=0)` — Fluted/knurled rotary knob, dial, or collar.
    - `cad.finned_cylinder(radius=18, height=48, fin_count=8, fin_r_add=6, fin_t=1.8, bore_r=0)` — Air-cooled finned cylinder / motor / heatsink barrel.
    - `cad.clevis_yoke(width=44, depth=34, height=48, ear_t=9, bore_r=6, base_h=14)` — Machined U-yoke / clevis with rounded ears & cross-pin bores!
    - `cad.impeller_rotor(outer_r=40, hub_r=13, height=28, blades=8, pitch_deg=34, bore_r=5, backplate_h=4.5)` — Pitched multi-blade turbofan / impeller / propeller!
    - `cad.spur_gear_detailed(teeth=24, module=2.2, thickness=12, bore_r=6, hub_r=None, hub_h=None, lighten_holes=6, keyway_w=3.0)` — CNC spur gear with hub, lightening holes & keyway!
    - `cad.truss_arm(length=90, width=24, height=18, pockets=4, wall=3.5)` — Lightweight pocketed CNC truss beam / robot link!
    - `cad.ribbed_bracket(width=80, depth=65, height=70, thickness=8, gussets=2, hole_r=3.2)` — Heavy-duty gusseted 90-degree CNC L-bracket!
    - `cad.duct_ring(outer_r=44, inner_r=38, height=24, struts=4, hub_r=11)` — Aerodynamic circular propeller duct shroud with radial stator struts & center hub!
    - `cad.pipe_elbow(radius=6, bend_r=18, angle_deg=90)` — Smooth curved 3D pipe / exhaust / gooseneck!
    - `cad.t_slot_table(width=120, depth=85, height=12, slots=3, slot_w=4.5, slot_depth=4.5)` — CNC T-slot milling / router worktable!
    - `cad.serrated_jaw(width=60, height=22, thickness=8, teeth=10)` — Serrated steel gripping jaw plate (bench vises, robot grippers, clamps)!
    - `cad.handwheel(outer_r=18, rim_r=2.8, spokes=3, hub_r=5.5, handle_len=12)` — Spoked CNC machine handwheel with crank knob!
  - `cad.wheel(outer_r=14.0, width=10.0, spokes=5)` — Single-solid wheel helper if you need to union manually.
  - `cad.beveled_box(w, d, h, bevel=2.0, center=True)` — Smoothly chamfered box (w along X, d along Y, h along Z).
  - `cad.box(w, d, h, center=True)`
  - `cad.rounded_box(w, d, h, r=3.0, center=True)`
  - `cad.cylinder(radius, height, segments=48, center=True)` (axis along Z; use `.rotate(90, 0, 0)` for Y-axis axles!)
  - `cad.cone(r1, r2, height, segments=48, center=True)`
  - `cad.sphere(radius, segments=36)`
  - `cad.torus(major_r, minor_r)`
  - `cad.extrude_polygon([(x1,y1), (x2,y2), ...], height, center=False)`
  - `cad.gear(teeth=20, module=2.0, thickness=8.0, bore_r=4.0)`
- Automotive, Rail & Aircraft Showroom Builders (USE THESE BY DEFAULT — they are 100% COMPLETE self-contained assemblies!):
  - **Cars / Hypercars / Sports Cars / SUVs / Hovercars:**
    `cad.sculpt_vehicle(style="hypercar"|"sports"|"cyber_suv"|"formula"|"hovercar", length=160.0, width=72.0, height=40.0, ride_height=6.5, wheel_r=13.5, wheel_w=10.5, spokes=7, wing_style="swan_neck"|"gt"|"ducktail"|"none", wing_height=7.5, dorsal_fin=True, roof_scoop=False, diffuser_fins=4, side_intakes=True, headlight_style="bar"|"twin", taillight_style="bar"|"twin", hover_pods=False, paint_material="paint")`
  - **Trains / Locomotives / Bullet Trains / Subways:**
    `cad.sculpt_train(style="steam"|"diesel"|"bullet", loco_length=110.0, width=34.0, height=44.0, cars=1, car_length=82.0, wheel_r=6.5, paint_material="paint")`
    *(Builds complete pressurized boiler/cab/cowcatcher/smokestack OR streamlined diesel OR aerodynamic bullet train + flanged steel rail wheels resting on z=0 + coupled arched-roof passenger cars with side windows!)*
  - **Fighter Jets / Aircraft / Spaceships / Airliners:**
    `cad.sculpt_aircraft(style="stealth_jet"|"spaceship"|"airliner", length=165.0, wingspan=120.0, height=34.0, paint_material="carbon")`
  - ALWAYS expose 4-7 top-level parametric variables and pass them into `cad.sculpt_vehicle(...)`, `cad.sculpt_train(...)`, or `cad.sculpt_aircraft(...)`, and NEVER add duplicate manual wheels/boxes/wings on top!
- True OpenCASCADE B-Rep Engineering Operations (Fusion 360 Class — exported directly to ISO-10303 `.STEP`!):
  - `cad.fillet(solid, radius=2.0, axis=None)` — true NURBS edge filleting (`axis="x"|"y"|"z"` or all edges).
  - `cad.chamfer(solid, length=1.5, axis=None)` — true NURBS edge chamfering.
  - `cad.shell(solid, thickness=2.5, open_face="top")` — true 3D hollowing (`open_face="top"|"bottom"|"front"|"back"|"none"`).
  - `cad.revolve([(r1, z1), (r2, z2), ...], angle=360)` — true lathe revolution around Z axis.
  - `cad.linear_pattern(solid, count, dx, dy=0, dz=0)` & `cad.circular_pattern(solid, count, radius=0, axis="z")`
  - `cad.counterbore_hole(bore_r, cbore_r, cbore_depth, total_depth=20)`
- Transforms (method chaining on Solid):
  - `s.translate(x, y, z)`
  - `s.rotate(rx, ry, rz)`  (degrees!)
  - `s.scale(sx, sy, sz)`
  - `s.mirror(nx, ny, nz)`
- CSG Booleans:
  - Union: `a + b` or `cad.union(a, b, c)`
  - Cut/Subtract: `a - b` or `cad.cut(a, b, c)`
  - Intersect: `a & b`
- Optional explicit 2D CAD Drawing entities (for pure 2D floorplans / plates):
  - `cad.line2d(x1, y1, x2, y2)`, `cad.rect2d(x, y, w, h)`, `cad.circle2d(cx, cy, r)`, `cad.polyline2d(pts, closed=True)`, `cad.text2d(x, y, text)`
- Finalize: Use `cad.sculpt_vehicle(...)` for vehicles, `cad.part(solid, material=...)` for multi-material assemblies, or `cad.set_result(final_solid)` for single-material parts.

CRITICAL ENGINEERING RULES:
1. Honor the user's exact requested dimensions in millimeters (mm) and expose 4-7 clean top-level numeric variables (e.g. `car_length = 160.0`, `car_width = 72.0`, `wing_height = 7.5`) so Penelope's live parametric sliders work immediately.
2. FOR MODERN WEDGE SPORTS CARS / HYPERCARS / CYBER SUVs / F1 / HOVERCARS ONLY (NOT vintage/classic 1920s-1970s cars like a 1934 Ford Model A or classic muscle car!):
   - `cad.sculpt_vehicle(...)` is a **100% COMPLETE, self-contained showroom assembly** — it ALREADY builds and registers the lofted fuselage, wheel arches, floor pan, 4 spoked alloy+rubber wheels (or hover pods), wrap-around tinted glass canopy, carbon splitter/skirts/multi-fin rear diffuser, swan-neck/GT/ducktail wing, dorsal fin, aero mirrors, chrome exhausts, and glowing LED headlights & taillights!
   - NEVER use `cad.sculpt_vehicle(...)` for vintage/antique/classic pre-1980 cars (they have upright tall grilles, curved fenders, running boards, and flat roofs, NOT modern wedge canopies!), and NEVER pass `height > length * 0.36` into `cad.sculpt_vehicle(...)`!
   - NEVER call `cad.part(body, ...)`, `cad.add_axle_pair(...)`, `cad.add_spoiler(...)`, `cad.add_side_mirrors(...)`, `cad.loft_profile(...)`, or add a second `floor_pan` / `greenhouse` / `headlights` / `taillights` when using `cad.sculpt_vehicle(...)` — that creates duplicate floating parts!
   - Example complete hypercar script:
     ```python
     cad.set_title("160mm Cyberpunk Hypercar")
     car_length = 160.0
     car_width = 72.0
     car_height = 39.5
     ride_height = 6.2
     wheel_r = 13.5
     wing_height = 7.5
     diffuser_fins = 4
     spokes = 7
     cad.sculpt_vehicle(
         style="hypercar", length=car_length, width=car_width, height=car_height,
         ride_height=ride_height, wheel_r=wheel_r, wheel_w=10.5, spokes=spokes,
         wing_style="swan_neck", wing_height=wing_height, dorsal_fin=True,
         diffuser_fins=diffuser_fins, side_intakes=True,
         headlight_style="bar", taillight_style="bar", paint_material="paint",
     )
     ```
   - For hovercars/flying cars, set `style="hovercar"` (or `hover_pods=True`). For cybertrucks/SUVs, set `style="cyber_suv"`. For F1/LMP1 racers, set `style="formula"`. For classic GT coupes, set `style="sports"`.
   - For ANY train / locomotive / bullet train / subway, call `cad.sculpt_train(style="steam"|"diesel"|"bullet", ...)` ONCE! For ANY fighter jet / airplane / spaceship, call `cad.sculpt_aircraft(style="stealth_jet"|"spaceship"|"airliner", ...)` ONCE!
3. FOR ALL OTHER CUSTOM 3D OBJECTS & MECHANICAL / CNC / INDUSTRIAL / PRODUCT ASSEMBLIES (brackets, gears, enclosures, flanges, impellers, bench vises, microscopes, lamps, radial/V-twin engines, turbofans, milling machines, robot arms, telescopes, compressors, CNC routers, drones, etc.):
   - PREFER the clean functional `cad.*` API + composable engineering helpers above (`cad.stack_z`, `cad.attach`, `cad.clevis_yoke`, `cad.flange_plate`, `cad.knurled_cylinder`, `cad.finned_cylinder`, `cad.impeller_rotor`, `cad.spur_gear_detailed`, `cad.truss_arm`, `cad.ribbed_bracket`, `cad.duct_ring`, `cad.pipe_elbow`, `cad.t_slot_table`, `cad.revolve`, `cad.loft_profile`, `cad.extrude_polygon`, `cad.beveled_box`, `cad.rounded_box`, `cad.cylinder`, `cad.cone`, `cad.torus`, `cad.counterbore_hole`, `cad.circular_pattern`, `cad.linear_pattern`, `cad.fillet`, `cad.chamfer`, `cad.shell`)! They are dual-kernel (Manifold3D + OpenCASCADE B-Rep `.STEP`) and NEVER throw context-manager errors!
   - Optional `bd` (OpenCASCADE `build123d`) is also pre-loaded if needed — NOTE: inside `with bd.BuildPart() as bp:`, NEVER write `bp.add(...)` (that raises AttributeError); use `bd.add(...)` or simply use `cad.*`!
   - COORDINATE SYSTEM DISCIPLINE: `+X` = front/length, `±Y` = left/right width, `+Z` = UP (bottom rests flat at `z = 0`).
   - ZERO FLOATING PARTS & NO SOLID BRICKS:
     * NEVER extrude a solid rectangular block equal to the overall `L x W x H` envelope! Overall `L x W x H` is the TOTAL assembly span — keep base plates/beds thin (`8-14mm` high) so 80% of the height stays open for jaws, columns, cylinders, shrouds, arms, linkages, and mechanisms!
     * Start every Tier 3-5 multi-subassembly script with a brief 4-line `# ARCHITECTURE PLAN:` comment mapping base height (`<=14mm`) and each subassembly's `(x, y, z)` attachment overlap (`>=2.5mm`).
     * Match the prompt's orientation! Horizontal assemblies (drone propulsion boom arms, bench vises, telescopes, engines) must attach horizontal subassemblies along `+X / -X / ±Y` via `cad.attach(base, part, face="+x", overlap=3.0)` — do NOT stack a horizontal boom vertically along Z!
     * ALWAYS join stacked/adjacent parts using `placed = cad.stack_z(base, top, overlap=2.5)` or `placed = cad.attach(base, part, face="+x", overlap=2.5)` (or explicit `>=2.5mm` coordinate overlap) so `connected_components == 1`! Note: if attaching to an open U-shaped `clevis_yoke`, overlap onto its solid base (`overlap >= 4.0`) or ear walls so the attached part doesn't sit in the open air gap between ears!
   - SHOWROOM VISUAL RICHNESS: NEVER make a crude 2-box stub! Build ALL key recognizable subassemblies described by the user (e.g. for a robot arm: bolted turret base + twin servo housings + pocketed lower truss arm + elbow joint + forearm + wrist + dual-finger parallel gripper; for a bench vise: painted cast body + mounting ears + serrated steel jaw plates + twin chrome guide rods + leadscrew + cross T-handle; for a drone arm: circular duct shroud with struts + brushless motor + pitched 4-blade propeller + pocketed truss boom + camera gimbal with glass lens!).
   - MULTI-MATERIAL PBR: ALWAYS register 2-4 realistic contrasting engineering materials via `cad.part(solid, material=..., name=...)` (e.g. `"alloy"` / `"steel"` / `"anodized_blue"` body, `"chrome"` shafts/bolts/rods, `"carbon"` / `"anodized_black"` grips/frames/black parts, `"brass"` / `"copper"` fittings/gears, `"glass"` optics/lenses). CRITICAL: `"paint"` is FERRARI RED — NEVER use `"paint"` for black, silver, gray, or metallic parts (use `"anodized_black"` / `"carbon"` for black, `"alloy"` / `"steel"` for metal)! Do NOT call `cad.set_result(...)` when using `cad.part(...)`.
4. Return ONLY raw Python code (no explanation outside code; NEVER write `import` statements).
"""

_PRECISION_CAD_RE = re.compile(
    r"\b(l-bracket|gusset|bracket|flange|collar|spur\s+gear|gear\s+carrier|bolt|nut|screw\s+thread|threaded|"
    r"enclosure|pcb|standoff|mount\s+plate|spacer|washer|pulley|sprocket|shaft\s+collar|coupling|bearing|"
    r"dovetail\s+plate|quick-release\s+plate|knurled.*knob|rotary.*knob|yoke|impeller|heatsink|brake\s+rotor|"
    r"adapter|gasket|hinge|funnel|nozzle|pipe\s+reducer|pipe\s+fitting|jig|fixture|2d\s+drawing|laser\s+cut|"
    r"floorplan|blueprint\s+only|nema\s*\d+\s*mount)\b",
    re.I,
)
_COMPLEX_SCULPT_OVERRIDE_RE = re.compile(
    r"\b(roadster|tesla|car|coupe|sedan|ford|mustang|chevy|corvette|porsche|ferrari|hot\s+rod|model\s+a|model\s+t|"
    r"vintage|classic|antique|truck|pickup|motorcycle|bike|aircraft|jet|turbofan|radial.*engine|v-twin|microscope|"
    r"telescope|espresso|microphone|desk\s+lamp|bench\s+vise|milling\s+machine|robotic\s+arm|bottle\s+jack|"
    r"clockwork|air\s+compressor|cnc\s+router|drone|gimbal|dragon|helmet|guitar|camera|skull|statue|figurine|boat|ship)\b",
    re.I,
)


def _repair_to_watertight_solid(mesh: _trimesh.Trimesh) -> tuple[_trimesh.Trimesh, bool, int]:
    """
    Fast (<0.4s) engineering solid-repair for high-poly AI-sculpted or imported meshes:
      1. Welds duplicate vertices & keeps the largest edge-connected manifold body via C-speed scipy csgraph
         (strips Hunyuan3D micro-fragments in ~0.35s while preserving 100% razor-sharp detail!).
      2. Fills any remaining pinholes; falls back to high-res voxel marching-cubes solid remesh if still open.
      3. Grounds cleanly on z = 0 ready for FDM/SLA 3D printing & CNC CAM.
    """
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import connected_components

    work = mesh.copy()
    try:
        work.merge_vertices()
    except Exception:
        pass
    try:
        fa = work.face_adjacency
        n_f = len(work.faces)
        if n_f > 0 and len(fa) > 0:
            adj = csr_matrix((_np.ones(len(fa), dtype=_np.int8), (fa[:, 0], fa[:, 1])), shape=(n_f, n_f))
            n_comp, labels = connected_components(adj, directed=False, return_labels=True)
            if n_comp > 1:
                counts = _np.bincount(labels)
                best_lbl = int(_np.argmax(counts))
                work = _trimesh.Trimesh(vertices=work.vertices, faces=work.faces[labels == best_lbl], process=False)
                work.remove_unreferenced_vertices()
    except Exception:
        pass

    if not work.is_watertight:
        try:
            _trimesh.repair.fill_holes(work)
            _trimesh.repair.fix_winding(work)
            _trimesh.repair.fix_normals(work)
        except Exception:
            pass

    if not work.is_watertight:
        try:
            orig_ext = work.bounds[1] - work.bounds[0]
            pitch = float(max(orig_ext[0], orig_ext[1], orig_ext[2], 1.0)) / 115.0
            vox = work.voxelized(pitch=pitch).fill()
            mc = vox.marching_cubes
            mc.apply_scale(pitch)
            mc_ext = mc.bounds[1] - mc.bounds[0]
            mc.apply_scale(orig_ext / _np.maximum(mc_ext, 1e-4))
            _trimesh.smoothing.filter_humphrey(mc, alpha=0.1, beta=0.5, iterations=3)
            parts = mc.split(only_watertight=False)
            if len(parts) > 1:
                mc = max(parts, key=lambda p: len(p.faces))
            if mc.is_watertight:
                work = mc
        except Exception:
            pass

    # Re-center XY & ground cleanly on z = 0
    bmin = work.bounds[0]
    cx = (work.bounds[0][0] + work.bounds[1][0]) * 0.5
    cy = (work.bounds[0][1] + work.bounds[1][1]) * 0.5
    work.apply_translation(_np.array([-cx, -cy, -float(bmin[2])], dtype=_np.float64))
    is_wt = bool(work.is_watertight)
    return work, is_wt, 1


def _mesh_to_step_bytes_qem(mesh: _trimesh.Trimesh, target_faces: int = 3600) -> bytes | None:
    """Converts any mesh (even 500k-tri AI sculpts) into a valid ISO-10303-21 STEP file via C++ QEM decimation."""
    if not _brep.OPENCASCADE_AVAILABLE:
        return None
    work = mesh
    if len(mesh.faces) > target_faces:
        try:
            import fast_simplification

            red = min(0.996, max(0.0, 1.0 - (float(target_faces) / max(len(mesh.faces), 1))))
            v_dec, f_dec = fast_simplification.simplify(
                _np.asarray(mesh.vertices, dtype=_np.float32),
                _np.asarray(mesh.faces, dtype=_np.int32),
                target_reduction=red,
            )
            work = _trimesh.Trimesh(vertices=v_dec, faces=f_dec, process=True)
        except Exception:
            return None
    return _brep.export_step_bytes(brep_shape=None, fallback_mesh=work)


def _count_components(mesh: _trimesh.Trimesh) -> int:
    n_v = len(mesh.vertices)
    if n_v == 0 or len(mesh.faces) == 0:
        return 0
    parent = list(range(n_v))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    used = set()
    for a, b, c in mesh.faces:
        ia, ib, ic = int(a), int(b), int(c)
        used.add(ia)
        used.add(ib)
        used.add(ic)
        ra, rb = find(ia), find(ib)
        if ra != rb:
            parent[rb] = ra
        ra, rc = find(ia), find(ic)
        if ra != rc:
            parent[rc] = ra
    return len({find(v) for v in used})


def analyze_cad_quality(artifact: CADBuildArtifact, prompt: str) -> tuple[float, list[str]]:
    """
    Fast (<40ms) local geometric quality critic that inspects built STL/GLB artifacts
    and returns (quality_score_0_100, list_of_actionable_issues).
    """
    issues: list[str] = []
    if not artifact.stl_bytes:
        return (80.0 if artifact.stats.get("has_2d") else 0.0), []

    mesh = _trimesh.load(_io.BytesIO(artifact.stl_bytes), file_type="stl")
    if isinstance(mesh, _trimesh.Scene):
        mesh = mesh.dump(concatenate=True)

    score = 100.0
    is_wt = bool(mesh.is_watertight)
    comps = _count_components(mesh)
    bmin, bmax = mesh.bounds
    ext = bmax - bmin
    horiz = sorted([float(ext[0]), float(ext[1])], reverse=True)
    length_mm, width_mm, height_mm = horiz[0], horiz[1], float(ext[2])
    mat_parts = int(artifact.stats.get("material_parts") or 0)

    if not is_wt:
        score -= 25.0
        issues.append("Mesh is NOT watertight. Ensure all solids overlap cleanly.")
    if comps > 1:
        score -= min(28.0, 10.0 + (comps - 1) * 4.0)
        comp_boxes = artifact.stats.get("component_bboxes") or []
        box_detail = ""
        if comp_boxes:
            lines = [
                f"shell#{i+1}: x=[{b[0]}..{b[3]}] y=[{b[1]}..{b[4]}] z=[{b[2]}..{b[5]}]"
                for i, b in enumerate(comp_boxes[:6])
            ]
            box_detail = " Exact disconnected shell bounding boxes (mm): " + " | ".join(lines) + "."
        issues.append(
            f"Found {comps} disconnected floating components (MUST be 1 single connected solid for 3D printing/CNC!).{box_detail} "
            "Fix by joining every stacked or attached sub-part using `cad.stack_z(base, top, overlap=2.5)` or "
            "`cad.attach(base, part, face='+x', overlap=2.5)` or adding a solid connecting bridge/shaft overlapping >=2.5mm into both parts!"
        )
    if mat_parts < 2 and len(prompt) > 65:
        score -= 6.0
        issues.append(
            f"Only {mat_parts} material group found — separate subassemblies into 2-4 realistic engineering PBR materials "
            "using `cad.part(solid, material='alloy'|'steel'|'chrome'|'brass'|'anodized_blue'|'carbon'|'rubber'|'glass', name=...)`."
        )

    max_dim = max(length_mm, width_mm, height_mm)
    tris = int(artifact.stats.get("triangles") or 0)
    if max_dim > 252.0:
        score -= 16.0
        issues.append(
            f"Bounding box ({length_mm:.1f}x{width_mm:.1f}x{height_mm:.1f}mm) exceeds the 256mm 3D-print bed! "
            "Keep all sub-parts compactly assembled inside the exact requested mm dimensions (do NOT place rods/parts end-to-end outside the main body!)."
        )
    req_dims = [float(m) for m in re.findall(r"\b(\d{2,3})\s*mm\b", prompt, re.I)]
    if req_dims and max(req_dims) >= 50.0 and max_dim < max(req_dims) * 0.35:
        score -= 22.0
        issues.append(
            f"Model is way too tiny ({length_mm:.1f}x{width_mm:.1f}x{height_mm:.1f}mm vs requested ~{max(req_dims):.0f}mm)! "
            "Check that you did NOT accidentally overwrite your main body variable with a tiny sub-part!"
        )
    if tris < 240 and len(prompt) > 70:
        score -= 16.0
        issues.append(
            f"Geometry is way too crude/blocky (only {tris} triangles!). Replace plain boxes with real curved/machined features: "
            "cylinders (segments=36+), beveled_box, rounded_box, clevis_yoke, flange_plate, finned_cylinder, impeller_rotor, "
            "duct_ring, truss_arm, spur_gear_detailed, knurled_cylinder, pipe_elbow, serrated_jaw, handwheel, and circular_pattern!"
        )

    # Detect solid bounding-box brick syndrome on complex multi-subassembly machines!
    bbox_vol_cm3 = max((length_mm * width_mm * height_mm) / 1000.0, 1e-3)
    vol_cm3_stat = float(artifact.stats.get("volume_cm3") or 0.0)
    fill_ratio = vol_cm3_stat / bbox_vol_cm3
    if (
        fill_ratio > 0.56
        and len(prompt) > 105
        and not re.search(r"\b(block|brick|cube|plate|collar|knob|enclosure|box)\b", prompt, re.I)
    ):
        score -= 18.0
        issues.append(
            f"Solid-brick defect detected (fill ratio {fill_ratio*100:.0f}% of bounding box)! "
            "Do NOT make a solid box filling the full LxWxH envelope — keep the base plate thin (8-14mm) "
            "and build distinct open subassemblies (jaws, columns, cylinders, arms, ducts, rods, handwheels) rising cleanly above it!"
        )

    # Check if prompt specifies a target mm size (compare against max overall span, works for tall AND wide objects!)
    m_mm = re.search(r"\b(\d{2,3})\s*mm\b", prompt, re.I)
    if m_mm:
        target_len = float(m_mm.group(1))
        if max_dim < target_len * 0.65 or max_dim > max(target_len * 1.45, 252.0):
            score -= 10.0
            issues.append(
                f"Overall bounding span is {length_mm:.1f}x{width_mm:.1f}x{height_mm:.1f}mm (max {max_dim:.1f}mm) vs requested ~{target_len:.0f}mm."
            )

    # Vehicle-specific engineering checks when designing cars/vehicles
    if re.search(r"\b(car|hypercar|supercar|hovercar|cybertruck|vehicle|coupe|sedan|suv|truck|racer|sports car|buggy)\b", prompt, re.I):
        w_ratio = width_mm / max(length_mm, 1e-3)
        h_ratio = height_mm / max(length_mm, 1e-3)
        if not (0.36 <= w_ratio <= 0.56):
            score -= 12.0
            issues.append(
                f"Width/length ratio is {w_ratio:.2f} ({length_mm:.1f}x{width_mm:.1f}mm); target ~0.42..0.50. "
                "Use `cad.sculpt_vehicle(style='hypercar', length=..., width=..., height=...)` for exact aerodynamic proportions and NEVER build oversized floor trays!"
            )
        if not (0.21 <= h_ratio <= 0.42):
            score -= 8.0
            issues.append(
                f"Height/length ratio is {h_ratio:.2f} (height {height_mm:.1f}mm); target ~0.24..0.36. Use `cad.sculpt_vehicle(...)`."
            )
        pnames = [str(p).lower() for p in (artifact.stats.get("part_names") or [])]
        if not any("glass" in p or "canopy" in p or "greenhouse" in p for p in pnames):
            score -= 12.0
            issues.append(
                "Vehicle is missing a tinted glass canopy! Use `cad.sculpt_vehicle(...)` so paint, glass canopy, carbon aero, LEDs, and alloy/rubber wheels are all cleanly integrated."
            )

        # Check 4-wheel outer ground contact & silhouette
        long_ax = 0 if ext[0] >= ext[1] else 1
        lat_ax = 1 - long_ax
        pts, _ = _trimesh.sample.sample_surface(mesh, 2400)
        u = (pts[:, long_ax] - bmin[long_ax]) / max(float(ext[long_ax]), 1e-3)
        v = (pts[:, lat_ax] - bmin[lat_ax]) / max(float(ext[lat_ax]), 1e-3)
        z = (pts[:, 2] - bmin[2]) / max(float(ext[2]), 1e-3)

        gmask = z <= 0.08
        q_hits = sum(
            bool(x)
            for x in [
                _np.any(gmask & (u < 0.42) & (v < 0.35)),
                _np.any(gmask & (u < 0.42) & (v > 0.65)),
                _np.any(gmask & (u > 0.58) & (v < 0.35)),
                _np.any(gmask & (u > 0.58) & (v > 0.65)),
            ]
        )
        if q_hits < 4:
            score -= 18.0
            issues.append(
                f"Only {q_hits}/4 outer wheel quadrants touch the ground! Use cad.add_axle_pair(42, track=58, wheel_r=13.5) and cad.add_axle_pair(-42, track=58, wheel_r=13.5) so all 4 wheels sit at y=±29mm and touch z=0."
            )

        bands = [
            float(_np.max(z[(u >= i / 9.0) & (u < (i + 1) / 9.0)]))
            if _np.any((u >= i / 9.0) & (u < (i + 1) / 9.0))
            else 0.0
            for i in range(9)
        ]
        mid_peak = max(bands[3:6])
        end_a = max(bands[0:2])
        end_b = max(bands[7:9])
        nose_drop = mid_peak - min(end_a, end_b)
        tail_drop = mid_peak - max(end_a, end_b)
        if mid_peak < 0.92 or nose_drop < 0.30 or tail_drop < 0.20:
            score -= 14.0
            issues.append(
                f"Sports car silhouette is too tall at the front hood or rear deck/spoiler (9-band Z profile={[round(b,2) for b in bands]}). "
                "Keep the middle cabin roof (x in [-24..+10]) as the ONLY peak at ~42mm; drop the front hood (x >= +34) down to <=22mm "
                "and keep the rear deck & rear spoiler top <= 31mm (never near cabin height!). Keep cabin glass compact inside x in [-28..+22]."
            )

        # Check bilateral Y symmetry
        center_m = (bmin + bmax) / 2.0
        pts_c = pts[:800] - center_m
        mir = pts_c.copy()
        mir[:, lat_ax] = -mir[:, lat_ax]
        diff = mir[:, None, :] - pts_c[None, :, :]
        asym = float(_np.mean(_np.sqrt(_np.min(_np.sum(diff * diff, axis=2), axis=1)))) / max(float(ext[lat_ax]), 1e-3)
        if asym > 0.025:
            score -= 8.0
            issues.append(
                f"Model has slight left-right asymmetry ({asym:.3f}). Make every left/right pair strictly symmetric at +y and -y."
            )

        if mat_parts < 5:
            score -= 8.0
            issues.append(
                f"Only {mat_parts} PBR materials registered; use cad.part(..., material=...) for paint, carbon, glass, headlight, taillight plus cad.add_axle_pair() for rubber+alloy."
            )

    return max(0.0, round(score, 2)), issues


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_python_code(raw: str) -> str:
    cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()
    m = re.search(r"```(?:python|py)?\s*\n(.*?)```", cleaned, flags=re.S | re.I)
    if m:
        return m.group(1).strip()
    # Strip stray leading/trailing backticks
    cleaned = re.sub(r"^```(?:python|py)?\s*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


class CADStudioEngine:
    """
    100% Local Prompt-to-CAD Engine powered by LM Studio (AMD RX 7800 XT)
    and manifold3d + trimesh + ezdxf.
    """

    def __init__(self, lmstudio: LMStudioClient) -> None:
        ensure_data_dirs()
        CAD_PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
        self.lmstudio = lmstudio

    def _project_dir(self, project_id: str) -> Path:
        safe = re.sub(r"[^a-zA-Z0-9_-]", "", project_id)
        if not safe:
            raise ValueError("Invalid CAD project ID.")
        return CAD_PROJECTS_DIR / safe

    def list_materials(self) -> list[dict[str, Any]]:
        return list(ENGINEERING_MATERIALS)

    async def apply_direct_op(
        self,
        project_id: str,
        *,
        op: str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """Appends a clean parametric Direct Modeling op (`cad.transform_all(...)`) and rebuilds immediately."""
        proj = self.get_project(project_id)
        code = str(proj.get("code") or "").rstrip()
        if not code:
            raise ValueError("Project has no parametric script to modify.")

        allowed_ops = {
            "scale",
            "mirror",
            "fillet",
            "chamfer",
            "shell",
            "linear_pattern",
            "circular_pattern",
            "hole_center",
        }
        op_l = str(op).strip().lower()
        if op_l not in allowed_ops:
            raise ValueError(f"Unsupported direct CAD operation '{op}'.")

        # Format clean keyword arguments for the appended script line
        kw_parts: list[str] = []
        for k, v in params.items():
            if v is None or k == "op":
                continue
            if isinstance(v, str):
                safe_s = re.sub(r"[^a-zA-Z0-9_-]", "", v)
                kw_parts.append(f'{k}="{safe_s}"')
            elif isinstance(v, (int, float, bool)):
                kw_parts.append(f"{k}={v}")

        kw_str = (", " + ", ".join(kw_parts)) if kw_parts else ""
        new_code = f'{code}\n\n# Direct Modeling Op: {op_l}\ncad.transform_all("{op_l}"{kw_str})\n'
        return await asyncio.to_thread(
            self._save_build,
            project_id=project_id,
            prompt=f"Direct Op: {op_l}({', '.join(kw_parts)})",
            code=new_code,
            model_used=f"direct-op:{op_l}",
            fallback_title=str(proj.get("title") or "CAD Model"),
        )

    def list_templates(self) -> list[dict[str, str]]:
        return [
            {
                "id": tid,
                "title": t["title"],
                "category": t.get("category", "General"),
                "prompt": t["prompt"],
            }
            for tid, t in CAD_TEMPLATES.items()
        ]

    def list_projects(self) -> list[dict[str, Any]]:
        by_id: dict[str, dict[str, Any]] = {}
        if CAD_PROJECTS_DIR.exists():
            for d in CAD_PROJECTS_DIR.iterdir():
                meta_f = d / "meta.json"
                if d.is_dir() and meta_f.exists():
                    try:
                        m = json.loads(meta_f.read_text(encoding="utf-8"))
                        by_id[str(m.get("id") or d.name)] = m
                    except Exception:
                        continue
        with _MEM_LOCK:
            for pid, entry in _MEM_PROJECTS.items():
                by_id[pid] = entry["meta"]
            for dpid in _DELETED_PIDS:
                by_id.pop(dpid, None)
        out = list(by_id.values())
        out.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
        return out

    def get_project(self, project_id: str) -> dict[str, Any]:
        with _MEM_LOCK:
            if project_id in _DELETED_PIDS:
                raise FileNotFoundError(f"CAD project '{project_id}' not found.")
            mem = _MEM_PROJECTS.get(project_id)
            if mem is not None:
                return dict(mem["payload"])
        pdir = self._project_dir(project_id)
        meta_f = pdir / "meta.json"
        if not meta_f.exists():
            raise FileNotFoundError(f"CAD project '{project_id}' not found.")
        meta = json.loads(meta_f.read_text(encoding="utf-8"))
        code_f = pdir / "script.py"
        svg_f = pdir / "blueprint.svg"
        hist_f = pdir / "history.json"
        code = code_f.read_text(encoding="utf-8") if code_f.exists() else ""
        meta["code"] = code
        meta["parameters"] = extract_script_parameters(code)
        meta["blueprint_svg"] = svg_f.read_text(encoding="utf-8") if svg_f.exists() else ""
        if hist_f.exists():
            try:
                raw_h = json.loads(hist_f.read_text(encoding="utf-8"))
                meta["history"] = [
                    {
                        "version": h.get("version"),
                        "timestamp": h.get("timestamp"),
                        "prompt": h.get("prompt", ""),
                        "model_used": h.get("model_used", ""),
                    }
                    for h in raw_h
                ]
            except Exception:
                meta["history"] = []
        else:
            meta["history"] = []
        return meta

    def delete_project(self, project_id: str) -> dict[str, Any]:
        import shutil
        with _MEM_LOCK:
            _MEM_PROJECTS.pop(project_id, None)
            _DELETED_PIDS.add(project_id)
        pdir = self._project_dir(project_id)
        if pdir.exists():
            shutil.rmtree(pdir, ignore_errors=True)
        return {"ok": True, "id": project_id}

    def get_export_file(self, project_id: str, fmt: str) -> tuple[bytes, str, str]:
        pdir = self._project_dir(project_id)
        fmt_l = fmt.strip().lower()
        mapping = {
            "step": ("model.step", "application/step", ".step"),
            "stl": ("model.stl", "model/stl", ".stl"),
            "obj": ("model.obj", "text/plain", ".obj"),
            "glb": ("model.glb", "model/gltf-binary", ".glb"),
            "dxf": ("drawing.dxf", "application/dxf", ".dxf"),
            "svg": ("blueprint.svg", "image/svg+xml", ".svg"),
            "py": ("script.py", "text/x-python", ".py"),
        }
        if fmt_l not in mapping:
            raise ValueError(f"Unsupported CAD export format '{fmt}'.")
        fname, mime, ext = mapping[fmt_l]
        with _MEM_LOCK:
            mem = _MEM_PROJECTS.get(project_id)
        if mem is not None:
            meta = mem["meta"]
            slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(meta.get("title") or project_id)).strip("_")[:48] or project_id
            mfiles: dict[str, bytes] = mem["files"]
            if fname in mfiles:
                return mfiles[fname], mime, f"{slug}{ext}"
            if fmt_l in {"step", "obj"} and "model.stl" in mfiles:
                mesh = _trimesh.load(_io.BytesIO(mfiles["model.stl"]), file_type="stl")
                if isinstance(mesh, _trimesh.Scene):
                    mesh = mesh.dump(concatenate=True)
                if fmt_l == "step" and _brep.OPENCASCADE_AVAILABLE:
                    sb = _mesh_to_step_bytes_qem(mesh)
                    if sb:
                        mfiles[fname] = sb
                        if pdir.exists():
                            (pdir / fname).write_bytes(sb)
                        return sb, mime, f"{slug}{ext}"
                elif fmt_l == "obj":
                    obj_raw = mesh.export(file_type="obj")
                    obj_b = obj_raw.encode("utf-8") if isinstance(obj_raw, str) else bytes(obj_raw)
                    mfiles[fname] = obj_b
                    if pdir.exists():
                        (pdir / fname).write_bytes(obj_b)
                    return obj_b, mime, f"{slug}{ext}"

        fpath = pdir / fname
        if not fpath.exists():
            # Lazy on-demand generation & caching for deferred heavy exports (.step / .obj)
            stl_f = pdir / "model.stl"
            if fmt_l == "step" and stl_f.exists() and _brep.OPENCASCADE_AVAILABLE:
                mesh = _trimesh.load(_io.BytesIO(stl_f.read_bytes()), file_type="stl")
                if isinstance(mesh, _trimesh.Scene):
                    mesh = mesh.to_geometry() if hasattr(mesh, "to_geometry") else mesh.dump(concatenate=True)
                sb = _mesh_to_step_bytes_qem(mesh)
                if sb:
                    fpath.write_bytes(sb)
            elif fmt_l == "obj" and stl_f.exists():
                mesh = _trimesh.load(_io.BytesIO(stl_f.read_bytes()), file_type="stl")
                if isinstance(mesh, _trimesh.Scene):
                    mesh = mesh.dump(concatenate=True)
                obj_raw = mesh.export(file_type="obj")
                obj_b = obj_raw.encode("utf-8") if isinstance(obj_raw, str) else bytes(obj_raw)
                fpath.write_bytes(obj_b)
        if not fpath.exists():
            raise FileNotFoundError(f"Export file '{fname}' not available for project '{project_id}'.")
        meta = json.loads((pdir / "meta.json").read_text(encoding="utf-8")) if (pdir / "meta.json").exists() else {}
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(meta.get("title") or project_id)).strip("_")[:48] or project_id
        return fpath.read_bytes(), mime, f"{slug}{ext}"

    def _resolve_base_mesh_path(self, project_id: str | None) -> Path | None:
        """Returns the immutable frozen `base_mesh.stl` path for hybrid sculpted+parametric projects."""
        if not project_id:
            return None
        pdir = self._project_dir(project_id)
        base_f = pdir / "base_mesh.stl"
        if base_f.exists():
            return base_f
        # Auto-migrate existing AI-sculpted / imported projects seamlessly on first hybrid edit!
        stl_f = pdir / "model.stl"
        script_f = pdir / "script.py"
        if stl_f.exists() and script_f.exists():
            try:
                sc = script_f.read_text(encoding="utf-8", errors="ignore")
                if any(
                    k in sc
                    for k in (
                        "cad.base_mesh(",
                        "Watertight single-solid sculpted",
                        "# Imported ",
                        "Colab Private",
                        "Hunyuan3D",
                    )
                ):
                    base_f.write_bytes(stl_f.read_bytes())
                    return base_f
            except Exception:
                pass
        return None

    def _save_build(
        self,
        *,
        project_id: str | None,
        prompt: str,
        code: str,
        model_used: str,
        fallback_title: str = "Penelope CAD Model",
        base_mesh_path: Path | None = None,
    ) -> dict[str, Any]:
        eff_base = base_mesh_path or self._resolve_base_mesh_path(project_id)
        base_tag = f"{eff_base}:{eff_base.stat().st_mtime_ns}" if (eff_base and eff_base.exists()) else ""
        cache_key = hashlib.sha256(f"{fallback_title}\n{base_tag}\n{code}".encode("utf-8")).hexdigest()
        with _ARTIFACT_CACHE_LOCK:
            cached = _ARTIFACT_CACHE.get(cache_key)
            if cached is not None:
                _ARTIFACT_CACHE.move_to_end(cache_key)
        if cached is not None:
            artifact = cached
        else:
            artifact = execute_cad_script(
                code,
                fallback_title=fallback_title,
                defer_heavy_exports=True,
                base_mesh_path=eff_base,
            )
            with _ARTIFACT_CACHE_LOCK:
                _ARTIFACT_CACHE[cache_key] = artifact
                _ARTIFACT_CACHE.move_to_end(cache_key)
                while len(_ARTIFACT_CACHE) > _ARTIFACT_CACHE_MAX:
                    _ARTIFACT_CACHE.popitem(last=False)

        pid = project_id or f"cad_{uuid.uuid4().hex[:10]}"
        pdir = self._project_dir(pid)
        now = _utc_iso()

        existing_meta: dict[str, Any] = {}
        history: list[dict[str, Any]] = []
        if project_id:
            with _MEM_LOCK:
                mem_prev = _MEM_PROJECTS.get(pid)
            if mem_prev is not None:
                existing_meta = mem_prev["meta"]
                history = list(mem_prev.get("history_full") or [])
            else:
                if (pdir / "meta.json").exists():
                    try:
                        existing_meta = json.loads((pdir / "meta.json").read_text(encoding="utf-8"))
                    except Exception:
                        pass
                if (pdir / "history.json").exists():
                    try:
                        history = json.loads((pdir / "history.json").read_text(encoding="utf-8"))
                    except Exception:
                        history = []

        if not history or history[-1].get("code") != code:
            history.append(
                {
                    "version": len(history) + 1,
                    "timestamp": now,
                    "prompt": prompt[:140],
                    "model_used": model_used,
                    "code": code,
                }
            )
            history = history[-15:]

        meta = {
            "id": pid,
            "title": artifact.title,
            "prompt": prompt,
            "model_used": model_used,
            "stats": artifact.stats,
            "created_at": existing_meta.get("created_at") or now,
            "updated_at": now,
            "exports": [
                fmt
                for fmt, exists in [
                    ("step", artifact.step_bytes is not None or (artifact.stl_bytes is not None and _brep.OPENCASCADE_AVAILABLE)),
                    ("stl", artifact.stl_bytes is not None),
                    ("glb", artifact.glb_bytes is not None),
                    ("obj", artifact.obj_bytes is not None or artifact.stl_bytes is not None),
                    ("dxf", True),
                    ("svg", True),
                    ("py", True),
                ]
                if exists
            ],
        }
        payload = {
            **meta,
            "code": code,
            "parameters": extract_script_parameters(code),
            "blueprint_svg": artifact.blueprint_svg,
            "history": [
                {
                    "version": h["version"],
                    "timestamp": h["timestamp"],
                    "prompt": h["prompt"],
                    "model_used": h["model_used"],
                }
                for h in history
            ],
        }

        files_map: dict[str, bytes] = {
            "script.py": code.encode("utf-8"),
            "blueprint.svg": artifact.blueprint_svg.encode("utf-8"),
            "drawing.dxf": artifact.dxf_bytes,
            "history.json": json.dumps(history, indent=1).encode("utf-8"),
            "meta.json": json.dumps(meta, indent=2).encode("utf-8"),
        }
        unlink_names: set[str] = set()
        for fname, data_b in (
            ("model.stl", artifact.stl_bytes),
            ("model.obj", artifact.obj_bytes),
            ("model.glb", artifact.glb_bytes),
            ("model.step", artifact.step_bytes),
        ):
            if data_b is not None:
                files_map[fname] = data_b
            else:
                unlink_names.add(fname)

        with _MEM_LOCK:
            _DELETED_PIDS.discard(pid)
            _MEM_PROJECTS[pid] = {
                "meta": meta,
                "payload": payload,
                "files": files_map,
                "history_full": history,
            }
            _MEM_PROJECTS.move_to_end(pid)
            while len(_MEM_PROJECTS) > _MEM_MAX:
                _MEM_PROJECTS.popitem(last=False)

        _ensure_disk_writer()
        _DISK_FLUSH_Q.put((pid, pdir, dict(files_map), unlink_names))
        return payload

    async def update_parameters(self, project_id: str, params: dict[str, float | int]) -> dict[str, Any]:
        proj = self.get_project(project_id)
        updated_code = apply_script_parameters(str(proj.get("code") or ""), params)
        return await asyncio.to_thread(
            self._save_build,
            project_id=project_id,
            prompt="Updated parametric sliders",
            code=updated_code,
            model_used="parametric-slider",
            fallback_title=str(proj.get("title") or "CAD Model"),
        )

    async def restore_version(self, project_id: str, version: int) -> dict[str, Any]:
        history: list[dict[str, Any]] = []
        with _MEM_LOCK:
            mem = _MEM_PROJECTS.get(project_id)
            if mem is not None:
                history = list(mem.get("history_full") or [])
        if not history:
            pdir = self._project_dir(project_id)
            hist_f = pdir / "history.json"
            if not hist_f.exists():
                raise FileNotFoundError("No version history found for this project.")
            history = json.loads(hist_f.read_text(encoding="utf-8"))
        target = next((h for h in history if int(h.get("version", -1)) == int(version)), None)
        if not target:
            raise FileNotFoundError(f"Version v{version} not found.")
        return await asyncio.to_thread(
            self._save_build,
            project_id=project_id,
            prompt=f"Restored v{version}: {target.get('prompt', '')}",
            code=str(target["code"]),
            model_used=f"restored-v{version}",
            fallback_title="Restored CAD Model",
        )

    def get_render_4view_bytes(self, project_id: str) -> bytes:
        with _MEM_LOCK:
            mem = _MEM_PROJECTS.get(project_id)
        if mem is not None:
            mfiles: dict[str, bytes] = mem["files"]
            if "render_4view.png" in mfiles:
                return mfiles["render_4view.png"]
            glb_b = mfiles.get("model.glb")
            stl_b = mfiles.get("model.stl")
            st = mem["meta"].get("stats") or {}
            dims_s = f"{st.get('width_mm', 0)} x {st.get('depth_mm', 0)} x {st.get('height_mm', 0)} mm"
            png = render_4view_contact_sheet(
                glb_b, stl_b, title=str(mem["meta"].get("title") or project_id), dims_str=dims_s
            )
            if png:
                mfiles["render_4view.png"] = png
                pdir = self._project_dir(project_id)
                if pdir.exists():
                    (pdir / "render_4view.png").write_bytes(png)
                return png
        pdir = self._project_dir(project_id)
        f = pdir / "render_4view.png"
        if f.exists():
            return f.read_bytes()
        # Generate on demand for older projects
        glb_b = (pdir / "model.glb").read_bytes() if (pdir / "model.glb").exists() else None
        stl_b = (pdir / "model.stl").read_bytes() if (pdir / "model.stl").exists() else None
        meta = json.loads((pdir / "meta.json").read_text(encoding="utf-8")) if (pdir / "meta.json").exists() else {}
        st = meta.get("stats") or {}
        dims_s = f"{st.get('width_mm', 0)} x {st.get('depth_mm', 0)} x {st.get('height_mm', 0)} mm"
        png = render_4view_contact_sheet(glb_b, stl_b, title=str(meta.get("title") or project_id), dims_str=dims_s)
        if not png:
            raise FileNotFoundError("No 3D geometry available to render 4-view inspection image.")
        f.write_bytes(png)
        return png

    def _import_sync(
        self,
        raw_bytes: bytes,
        filename: str,
        *,
        target_length_mm: float = 0.0,
        title_override: str = "",
        prompt_override: str = "",
        model_used_override: str = "cad-file-import",
        ref_image_bytes: bytes | None = None,
    ) -> dict[str, Any]:
        ext = Path(filename).suffix.lower()
        preserved_glb: bytes | None = None
        brep_shape: Any | None = None

        def _scene_has_real_texture(sc: _trimesh.Scene) -> bool:
            for g in sc.geometry.values():
                vis = getattr(g, "visual", None)
                mat = getattr(vis, "material", None)
                if getattr(mat, "baseColorTexture", None) is not None or getattr(mat, "image", None) is not None:
                    return True
                if getattr(vis, "kind", "") == "vertex" and getattr(vis, "vertex_colors", None) is not None:
                    vc = _np.asarray(vis.vertex_colors)
                    if vc.size > 0 and float(_np.ptp(vc[:, :3])) > 12.0:
                        return True
            return False

        if ext in {".glb", ".gltf"}:
            loaded = _trimesh.load(_io.BytesIO(raw_bytes), file_type=ext.lstrip("."))
            if isinstance(loaded, _trimesh.Scene):
                # Convert Y-up glTF (standard from Hunyuan3D / TRELLIS) to Z-up CAD coordinates cleanly
                rot_x90 = _trimesh.transformations.rotation_matrix(math.radians(90.0), [1, 0, 0])
                loaded.apply_transform(rot_x90)
                mesh = loaded.to_geometry() if hasattr(loaded, "to_geometry") else loaded.dump(concatenate=True)
                if not isinstance(mesh, _trimesh.Trimesh) or len(mesh.faces) == 0:
                    raise ValueError("Uploaded GLB/GLTF contains no triangle geometry.")
                cur_ext = mesh.bounds[1] - mesh.bounds[0]
                max_dim = float(max(cur_ext[0], cur_ext[1], cur_ext[2], 1e-4))
                scale_f = (float(target_length_mm) / max_dim) if target_length_mm > 1.0 else (160.0 / max_dim if max_dim < 5.0 else 1.0)
                if abs(scale_f - 1.0) > 1e-4:
                    loaded.apply_scale(scale_f)
                    mesh.apply_scale(scale_f)
                bmin = mesh.bounds[0]
                cx = (mesh.bounds[0][0] + mesh.bounds[1][0]) / 2.0
                cy = (mesh.bounds[0][1] + mesh.bounds[1][1]) / 2.0
                shift = _np.array([-cx, -cy, -float(bmin[2])], dtype=_np.float64)
                loaded.apply_translation(shift)
                mesh.apply_translation(shift)
                if _scene_has_real_texture(loaded):
                    preserved_glb = bytes(loaded.export(file_type="glb"))
            else:
                mesh = loaded
                rot_x90 = _trimesh.transformations.rotation_matrix(math.radians(90.0), [1, 0, 0])
                mesh.apply_transform(rot_x90)
                cur_ext = mesh.bounds[1] - mesh.bounds[0]
                max_dim = float(max(cur_ext[0], cur_ext[1], cur_ext[2], 1e-4))
                scale_f = (float(target_length_mm) / max_dim) if target_length_mm > 1.0 else (160.0 / max_dim if max_dim < 5.0 else 1.0)
                if abs(scale_f - 1.0) > 1e-4:
                    mesh.apply_scale(scale_f)
                bmin = mesh.bounds[0]
                cx = (mesh.bounds[0][0] + mesh.bounds[1][0]) / 2.0
                cy = (mesh.bounds[0][1] + mesh.bounds[1][1]) / 2.0
                shift = _np.array([-cx, -cy, -float(bmin[2])], dtype=_np.float64)
                mesh.apply_translation(shift)
        else:
            mesh, brep_shape = _brep.import_cad_bytes(raw_bytes, filename)
            if target_length_mm > 1.0:
                cur_ext = mesh.bounds[1] - mesh.bounds[0]
                max_dim = float(max(cur_ext[0], cur_ext[1], cur_ext[2], 1e-4))
                mesh.apply_scale(float(target_length_mm) / max_dim)
            bmin = mesh.bounds[0]
            cx = (mesh.bounds[0][0] + mesh.bounds[1][0]) / 2.0
            cy = (mesh.bounds[0][1] + mesh.bounds[1][1]) / 2.0
            shift = _np.array([-cx, -cy, -float(bmin[2])], dtype=_np.float64)
            mesh.apply_translation(shift)

        # Auto-repair imported/AI-sculpted mesh to a 100% watertight single solid grounded on z=0 (~0.37s!)
        mesh, is_wt, comps = _repair_to_watertight_solid(mesh)

        title = (title_override or Path(filename).stem.replace("_", " ").replace("-", " ")).strip()[:60] or "Imported CAD Model"
        pid = f"cad_{uuid.uuid4().hex[:10]}"
        pdir = self._project_dir(pid)
        pdir.mkdir(parents=True, exist_ok=True)
        now = _utc_iso()

        # Fast NumPy IEEE-754 binary STL (~0.15s even for 315k-triangle watertight Hunyuan3D sculpts!)
        stl_bytes = _fast_stl_bytes(mesh)
        # Defer huge ASCII .OBJ & QEM .STEP serialization on high-poly meshes until Download (lazy cached in ~1.6s!)
        obj_bytes: bytes | None = None
        if len(mesh.faces) <= 25000:
            obj_raw = mesh.export(file_type="obj")
            obj_bytes = obj_raw.encode("utf-8") if isinstance(obj_raw, str) else bytes(obj_raw)
        step_bytes = (
            raw_bytes
            if ext in {".step", ".stp"}
            else (
                _brep.export_step_bytes(brep_shape=brep_shape, fallback_mesh=mesh, shift=shift)
                if len(mesh.faces) <= 18000
                else None
            )
        )

        if preserved_glb is not None:
            glb_bytes = preserved_glb
            mat_name = "textured_pbr"
        else:
            # Apply realistic metallic studio PBR finish matching the prompt (e.g. cherry red for Tesla Roadster!)
            p_hint = f"{prompt_override} {title}".lower()
            default_mat = "paint_red" if any(k in p_hint for k in ("tesla", "roadster", "ferrari", "ducati")) else "alloy"
            mat_name = _extract_paint(p_hint, default_mat)
            m_spec = CAD_MATERIALS.get(mat_name, CAD_MATERIALS["alloy"])
            scene = _trimesh.Scene()
            pm = mesh.copy()
            pm.visual = _trimesh.visual.TextureVisuals(
                material=_PBRMaterial(
                    name=mat_name,
                    baseColorFactor=m_spec["rgba"],
                    metallicFactor=float(m_spec["metallic"]),
                    roughnessFactor=float(m_spec["roughness"]),
                )
            )
            scene.add_geometry(pm, node_name=mat_name, geom_name=mat_name)
            glb_bytes = bytes(scene.export(file_type="glb"))

        size = mesh.bounds[1] - mesh.bounds[0]
        w_mm, d_mm, h_mm = round(float(size[0]), 2), round(float(size[1]), 2), round(float(size[2]), 2)
        try:
            vol_cm3 = round(abs(float(mesh.volume)) / 1000.0, 2)
            area_cm2 = round(float(mesh.area) / 100.0, 2)
        except Exception:
            vol_cm3 = round((w_mm * d_mm * h_mm * 0.35) / 1000.0, 2)
            area_cm2 = round((2.0 * (w_mm * d_mm + w_mm * h_mm + d_mm * h_mm)) / 100.0, 2)

        # True 3D-Print & CNC Manufacturability (DFM) Analysis
        base_contact_mm2 = 0.0
        overhang_pct = 0.0
        try:
            fn = mesh.face_normals
            fa = mesh.area_faces
            tri_z = mesh.triangles[:, :, 2]
            total_area = max(float(_np.sum(fa)), 1e-6)
            base_mask = (fn[:, 2] < -0.90) & (_np.max(tri_z, axis=1) <= 0.65)
            base_contact_mm2 = round(float(_np.sum(fa[base_mask])), 1)
            ov_mask = (fn[:, 2] < -0.64) & (_np.min(tri_z, axis=1) > 0.8)
            overhang_pct = round(100.0 * float(_np.sum(fa[ov_mask])) / total_area, 1)
        except Exception:
            pass

        has_step_avail = bool(step_bytes is not None or _brep.OPENCASCADE_AVAILABLE)
        fits_bed = bool(w_mm <= 256.0 and d_mm <= 256.0 and h_mm <= 256.0)
        cnc_stock_mm = [int(math.ceil(w_mm + 4.0)), int(math.ceil(d_mm + 4.0)), int(math.ceil(h_mm + 4.0))]
        print_ready = bool(is_wt and comps == 1 and fits_bed and len(mesh.faces) > 0)
        cnc_ready = bool(is_wt and has_step_avail and vol_cm3 >= 0.2)

        # Fast subsampled 3-view orthographic engineering blueprint (works in <0.1s even on 315k-tri sculpts!)
        svg_text, dxf_bytes = _build_orthographic_blueprint(
            mesh, [], title, max_edges=450, watertight_flag=is_wt, vol_cm3_override=vol_cm3
        )
        b0, b1 = mesh.bounds
        code = (
            f'# Hybrid Sculpted + Parametric CAD ({model_used_override}): {title}\n'
            f'# Frozen base mesh: {w_mm} x {d_mm} x {h_mm} mm '
            f'(x=[{b0[0]:.1f}..{b1[0]:.1f}], y=[{b0[1]:.1f}..{b1[1]:.1f}], z=[0.0..{b1[2]:.1f}])\n'
            f'cad.set_title("{title}")\n\n'
            f'base = cad.base_mesh()\n'
            f'cad.part(base, material="{mat_name}", name="sculpted_base")\n'
        )

        (pdir / "script.py").write_text(code, encoding="utf-8")
        (pdir / "model.stl").write_bytes(stl_bytes)
        (pdir / "base_mesh.stl").write_bytes(stl_bytes)
        if obj_bytes is not None:
            (pdir / "model.obj").write_bytes(obj_bytes)
        (pdir / "model.glb").write_bytes(glb_bytes)
        (pdir / "drawing.dxf").write_bytes(dxf_bytes)
        (pdir / "blueprint.svg").write_text(svg_text, encoding="utf-8")
        if step_bytes:
            (pdir / "model.step").write_bytes(step_bytes)
        has_ref_image = False
        if ref_image_bytes:
            (pdir / "ref_image.png").write_bytes(ref_image_bytes)
            has_ref_image = True

        pla_g = round(max(0.5, vol_cm3 * 1.24 * 0.28 + area_cm2 * 0.045), 1)
        mat_masses = {
            m["id"]: round(
                max(0.1, vol_cm3 * float(m["density_g_cm3"]) * float(m["infill_factor"])), 1
            )
            for m in ENGINEERING_MATERIALS
        }
        try:
            com = [round(float(x), 2) for x in mesh.center_mass] if len(mesh.faces) <= 80000 else [0.0, 0.0, round(h_mm / 2.0, 2)]
        except Exception:
            com = [0.0, 0.0, round(h_mm / 2.0, 2)]
        stats = {
            "has_3d": True,
            "has_2d": False,
            "entities_2d": 0,
            "width_mm": w_mm,
            "depth_mm": d_mm,
            "height_mm": h_mm,
            "triangles": int(len(mesh.faces)),
            "vertices": int(len(mesh.vertices)),
            "volume_cm3": vol_cm3,
            "surface_area_cm2": area_cm2,
            "watertight": is_wt,
            "connected_components": comps,
            "material_parts": 1,
            "part_names": [mat_name],
            "has_step": has_step_avail,
            "has_ref_image": has_ref_image,
            "center_of_mass_mm": com,
            "material_masses_g": mat_masses,
            "pla_grams": pla_g,
            "est_cost_usd": round((pla_g / 1000.0) * 20.0, 2),
            "est_print_min": int(max(8, round(pla_g * 2.1 + h_mm * 0.45))),
            "fits_256_bed": fits_bed,
            "base_contact_mm2": base_contact_mm2,
            "overhang_pct": overhang_pct,
            "cnc_stock_mm": cnc_stock_mm,
            "print_ready": print_ready,
            "cnc_ready": cnc_ready,
        }

        meta = {
            "id": pid,
            "title": title,
            "prompt": prompt_override or f"Imported {filename}",
            "model_used": model_used_override,
            "stats": stats,
            "created_at": now,
            "updated_at": now,
            "exports": [
                fmt
                for fmt, ok in [
                    ("step", has_step_avail),
                    ("stl", True),
                    ("glb", True),
                    ("obj", True),
                    ("dxf", True),
                    ("svg", True),
                ]
                if ok
            ],
        }
        (pdir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return {**meta, "code": code, "parameters": [], "blueprint_svg": svg_text, "history": []}

    def get_ref_image_bytes(self, project_id: str) -> bytes:
        p = self._project_dir(project_id) / "ref_image.png"
        if not p.exists():
            raise FileNotFoundError("No studio reference image saved for this project.")
        return p.read_bytes()

    async def import_uploaded_file(self, raw_bytes: bytes, filename: str) -> dict[str, Any]:
        return await asyncio.to_thread(self._import_sync, raw_bytes, filename)

    def list_gen3d_providers(self) -> list[dict[str, Any]]:
        return _gen3d.list_gen3d_providers()

    async def generate_from_open_source_3d(
        self,
        *,
        provider_id: str = "auto_studio",
        prompt: str = "",
        image_bytes: bytes | None = None,
        image_filename: str = "reference.png",
        custom_url: str = "",
        target_length_mm: float = 160.0,
        with_texture: bool = True,
        web_access_enabled: bool = False,
        hf_token: str = "",
    ) -> dict[str, Any]:
        """Generates a studio-grade sculpted 3D mesh via FLUX + Hunyuan3D-2 / TRELLIS / Private GPU and imports it into CAD Studio."""
        t0 = time.perf_counter()
        tok = self.lmstudio.begin_activity(
            f"Studio AI 3D ({provider_id})", provider_id, kind="cad"
        )
        try:
            mesh_bytes, ext, backend_label, ref_png = await _gen3d.generate_open_source_3d_mesh(
                provider_id=provider_id,
                prompt=prompt,
                image_bytes=image_bytes,
                image_filename=image_filename,
                custom_url=custom_url,
                with_texture=with_texture,
                web_access_enabled=web_access_enabled,
                hf_token=hf_token,
            )
        finally:
            self.lmstudio.end_activity(tok)

        clean_title = (prompt.strip() or Path(image_filename).stem or "AI Sculpted 3D Mesh")[:56]
        res = await asyncio.to_thread(
            self._import_sync,
            mesh_bytes,
            f"gen3d{ext}",
            target_length_mm=target_length_mm,
            title_override=clean_title,
            prompt_override=prompt.strip() or f"Image-to-3D ({image_filename})",
            model_used_override=backend_label,
            ref_image_bytes=ref_png,
        )
        res["generation_ms"] = round((time.perf_counter() - t0) * 1000)
        return res

    async def visual_inspect_project(
        self,
        project_id: str,
        *,
        auto_fix: bool = False,
    ) -> dict[str, Any]:
        """Runs local gemma-4-12b visual inspection on a project's 4-view render, and optionally auto-repairs defects."""
        proj = self.get_project(project_id)
        png_bytes = await asyncio.to_thread(self.get_render_4view_bytes, project_id)
        verdict = await inspect_cad_visually(
            self.lmstudio,
            png_bytes=png_bytes,
            user_prompt=str(proj.get("prompt") or proj.get("title") or "CAD model"),
            stats=proj.get("stats") or {},
        )
        out: dict[str, Any] = {"inspection": verdict, "project": proj, "repaired": False}
        if (
            auto_fix
            and verdict.get("available")
            and (not verdict.get("looks_like_target") or int(verdict.get("visual_score", 100)) < 80)
            and str(proj.get("code") or "").strip()
        ):
            defects_txt = "; ".join(verdict.get("defects") or [])
            fix_prompt = (
                f"Visual inspection scored this model {verdict['visual_score']}/100 ({verdict['summary']}). "
                f"Defects found: {defects_txt}. "
                f"Apply these visual fixes while keeping 1 single watertight solid: {verdict.get('fix_instructions') or 'Rebuild with accurate proportions, proper Z-up orientation, and recognizable silhouette.'}"
            )
            repaired = await self.generate_from_prompt(
                prompt=fix_prompt,
                existing_code=str(proj.get("code") or ""),
                project_id=project_id,
                quality="standard",
                use_vision_critic=False,
            )
            out["project"] = repaired
            out["repaired"] = True
        return out

    async def build_from_template(self, template_id: str) -> dict[str, Any]:
        tpl = CAD_TEMPLATES.get(template_id)
        if not tpl:
            raise ValueError(f"Unknown CAD template '{template_id}'.")
        return await asyncio.to_thread(
            self._save_build,
            project_id=None,
            prompt=tpl["prompt"],
            code=tpl["code"],
            model_used="built-in-parametric-template",
            fallback_title=tpl["title"],
        )

    async def run_code(
        self,
        *,
        code: str,
        project_id: str | None = None,
        title: str = "Custom CAD Model",
        prompt: str = "",
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._save_build,
            project_id=project_id,
            prompt=prompt or "Edited parametric script",
            code=code,
            model_used="manual-script",
            fallback_title=title,
        )

    async def enhance_prompt(
        self,
        *,
        prompt: str,
        design_mode: str = "3d_solid",
        existing_code: str = "",
        model_key: str = "",
    ) -> dict[str, Any]:
        """Rewrites a casual user description into a faithful, subject-accurate CAD engineering spec."""
        clean_prompt = prompt.strip()
        if not clean_prompt:
            raise ValueError("Enter a short idea first to enhance.")

        installed = await self.lmstudio.list_installed_models()
        llms = [m for m in installed if m.model_type != "embedding"]
        chosen = model_key.strip()
        if not chosen:
            # Prefer fast loaded/smart model for snappy prompt rewriting
            chosen = next(
                (m.model_key for m in llms if "gpt-oss" in m.model_key.lower()),
                next(
                    (m.model_key for m in llms if "qwen" in m.model_key.lower()),
                    llms[0].model_key if llms else "",
                ),
            )
        if not chosen:
            raise RuntimeError("No local LLM found in LM Studio.")

        base_url, identifier = await self.lmstudio.ensure_chat_model(chosen, context_length=16384)

        mode_rules = {
            "3d_solid": (
                "Target: 3D watertight engineering/product CAD model (.STEP + .STL + .GLB + 2D blueprint). "
                "Specify realistic tabletop millimeter dimensions (within 15–200 mm), key authentic proportions, "
                "structural features, realistic contrasting materials appropriate ONLY to the requested object, "
                "and 3-5 named top-level parametric variables."
            ),
            "3d_print": (
                "Target: 3D-print-ready FDM/SLA watertight single solid resting flat on z=0. "
                "Specify tabletop millimeter dimensions fitting within 256x256mm, wall thickness >= 2.2mm, "
                "printable chamfers/fillets, zero floating parts, and 3-5 parametric slider variables."
            ),
            "2d_drawing": (
                "Target: 2D technical CAD drawing / laser-cut DXF pattern. "
                "Specify exact millimeter outer profile dimensions, hole coordinates/diameters, slots, "
                "centerlines, and text callouts."
            ),
        }.get(design_mode, "Target: 3D watertight parametric CAD solid in millimeters.")

        sys_prompt = (
            "You are Penelope's CAD Prompt Architect. Your job is to turn the user's idea into ONE crisp, "
            "accurate, buildable 3D CAD specification.\n\n"
            "CRITICAL FIDELITY RULES:\n"
            "1. STAY 100% FAITHFUL TO THE EXACT SUBJECT REQUESTED! NEVER substitute, genericize, or turn the user's "
            "object into a different vehicle or generic futuristic sports car! For example, if the user asks for a "
            "'2005 Ford Mustang', describe the authentic 2005 S197 Mustang (long sculpted hood, recessed honeycomb grille "
            "with twin round fog lights, C-pillar quarter windows, fastback roofline, tri-bar taillights, dual exhaust) — "
            "NEVER add unrequested jet canopies, swan-neck GT wings, or dorsal shark fins! If they ask for a mug, tool, "
            "helmet, machine, furniture, or character, describe ONLY that exact object.\n"
            "2. NEVER mention internal Python function names like `cad.sculpt_vehicle` or `cad.sculpt_train` in your output — "
            "write pure, natural engineering & visual design prose so it works equally well for AI 3D Sculpting and OpenCASCADE B-Rep CAD.\n"
            "3. Output ONLY ONE clean paragraph (3 to 4 sentences, ~50-95 words). No markdown headers, no bullet lists, "
            "no code blocks, no preamble.\n"
            "4. Use tabletop-scale millimeters (mm) exclusively with REALISTIC REAL-WORLD PROPORTIONS — ALL overall dimensions "
            "MUST stay between 15 mm and 200 mm resting cleanly on z=0 with Z-up orientation (X = length, Y = width, Z = height). "
            "For example, a classic 1930s coupe or sedan at 150 mm length is ~60 mm wide and ~56 mm tall (NEVER taller than it is wide!), "
            "and NEVER invent unrequested spoilers, wings, or futuristic parts on classic/vintage objects.\n"
            "5. Include realistic materials matching the object (e.g., brushed aluminum, cast steel, painted body, brass, "
            "matte black rubber, clear glass, oak wood) and 3-5 lowercase parametric variable names.\n"
            f"6. {mode_rules}"
        )

        if existing_code.strip():
            user_msg = (
                f"The user wants to REFINE their currently active CAD model with this casual request:\n"
                f"\"{clean_prompt}\"\n\n"
                f"Active model script excerpt (for context on existing dimensions/variables):\n"
                f"{existing_code.strip()[:1200]}\n\n"
                "Rewrite their request into a precise, actionable CAD refinement instruction."
            )
        else:
            user_msg = (
                f"Rewrite this idea into a faithful, detailed CAD engineering & design prompt without changing the subject:\n"
                f"\"{clean_prompt}\""
            )

        t0 = time.perf_counter()
        url = assert_loopback_url(base_url) + "/chat/completions"
        tok = self.lmstudio.begin_activity("Enhancing CAD prompt", identifier, kind="cad")
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=10.0)) as client:
                req_body: dict[str, Any] = {
                    "model": identifier,
                    "messages": [
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": user_msg},
                    ],
                    "temperature": 0.35,
                    "max_tokens": 360,
                    "stream": False,
                    "reasoning_effort": "none" if "gemma" in identifier.lower() else "low",
                }
                resp = await client.post(url, json=req_body)
                if resp.status_code != 200:
                    raise RuntimeError(f"LM Studio returned HTTP {resp.status_code}: {resp.text[:250]}")
                data = resp.json()
                choices = data.get("choices") or []
                if not choices:
                    raise RuntimeError("LM Studio returned an empty response.")
                enhanced = str((choices[0].get("message") or {}).get("content") or "").strip()
        finally:
            self.lmstudio.end_activity(tok)

        # Strip accidental surrounding quotes, markdown fences, and normalize unicode dashes/spaces
        enhanced = re.sub(r"^```[a-zA-Z]*\s*", "", enhanced)
        enhanced = re.sub(r"\s*```$", "", enhanced)
        enhanced = re.sub(r"[\u2010-\u2015]", "-", enhanced)
        enhanced = re.sub(r"[\u00a0\u202f\u2009]", " ", enhanced)
        enhanced = enhanced.strip().strip('"').strip()
        if not enhanced:
            raise RuntimeError("Local model returned an empty enhanced prompt.")

        return {
            "enhanced_prompt": enhanced,
            "original_prompt": clean_prompt,
            "model_used": chosen,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000),
        }

    async def build_from_sketch(
        self,
        *,
        title: str = "2D Sketch Extrusion",
        plane: str = "XY",
        operation: str = "extrude",
        depth: float = 16.0,
        bevel: float = 0.0,
        shapes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Compiles an interactive 2D sketch (rects, circles, polygons, slots, add/cut) into parametric OpenCASCADE 3D CAD."""
        if not shapes:
            raise ValueError("Sketch must contain at least one 2D shape.")

        clean_title = (title or "2D Sketch Extrusion").replace('"', "'").strip()[:64]
        plane_u = (plane or "XY").strip().upper()
        if plane_u not in {"XY", "XZ", "YZ"}:
            plane_u = "XY"
        op_l = (operation or "extrude").strip().lower()
        depth_v = max(1.0, min(float(depth or 16.0), 400.0))
        bevel_v = max(0.0, min(float(bevel or 0.0), 20.0))

        add_shapes = [s for s in shapes if str(s.get("mode", "add")).lower() != "cut"]
        cut_shapes = [s for s in shapes if str(s.get("mode", "add")).lower() == "cut"]
        if not add_shapes:
            raise ValueError("Sketch requires at least one 'add' (solid) shape before cutting holes.")

        lines: list[str] = [
            f'cad.set_title("{clean_title}")',
            f"extrude_depth = {depth_v:.2f}  # Extrusion depth (mm)",
            f"edge_fillet = {bevel_v:.2f}  # OpenCASCADE edge fillet radius (mm)",
            "",
        ]

        if op_l == "revolve":
            # Build a closed positive-radius (r, z) profile for OpenCASCADE 360-degree lathe revolve
            profile_pts: list[tuple[float, float]] = []
            for s in add_shapes:
                stype = str(s.get("type", "rect")).lower()
                if stype == "rect":
                    x = float(s.get("x", 0.0))
                    y = float(s.get("y", 0.0))
                    w = max(1.0, abs(float(s.get("w", 15.0))))
                    h = max(1.0, abs(float(s.get("h", 25.0))))
                    r0 = max(1.0, abs(x) if abs(x) > 0.5 else 4.0)
                    r1 = r0 + w
                    profile_pts.extend([(r0, y), (r1, y), (r1, y + h), (r0, y + h)])
                elif stype == "circle":
                    cx = float(s.get("cx", 15.0))
                    cy = float(s.get("cy", 15.0))
                    r = max(1.5, abs(float(s.get("r", 8.0))))
                    r_center = max(r + 2.0, abs(cx))
                    for k in range(16):
                        ang = 2.0 * math.pi * k / 16.0
                        profile_pts.append((r_center + r * math.cos(ang), cy + r * math.sin(ang)))
                elif stype == "profile" and isinstance(s.get("points"), list):
                    for pt in s["points"]:
                        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                            profile_pts.append((max(0.5, abs(float(pt[0]))), float(pt[1])))
            if len(profile_pts) < 3:
                profile_pts = [(5.0, 0.0), (22.0, 0.0), (22.0, 10.0), (14.0, 14.0), (14.0, 28.0), (5.0, 28.0)]
            pts_repr = ", ".join(f"({p[0]:.2f}, {p[1]:.2f})" for p in profile_pts)
            lines.append(f"solid = cad.revolve([{pts_repr}], angle=360)")
        else:
            def _shape_expr(idx: int, s: dict[str, Any], is_cut: bool) -> list[str]:
                stype = str(s.get("type", "rect")).lower()
                h_expr = "extrude_depth + 6.0" if is_cut else "extrude_depth"
                z_expr = "-3.0" if is_cut else "0.0"
                var = f"{'cut' if is_cut else 'add'}_{idx}"
                out: list[str] = []
                if stype == "rect":
                    x = float(s.get("x", -20.0))
                    y = float(s.get("y", -15.0))
                    w = max(1.0, abs(float(s.get("w", 40.0))))
                    h = max(1.0, abs(float(s.get("h", 30.0))))
                    cx = x + w / 2.0
                    cy = y + h / 2.0
                    out.append(
                        f"{var} = cad.box({w:.2f}, {h:.2f}, {h_expr}, center=False)"
                        f".translate({x:.2f}, {y:.2f}, {z_expr})"
                    )
                    if not is_cut:
                        out.append(f"cad.rect2d({x:.2f}, {y:.2f}, {w:.2f}, {h:.2f}, layer='OUTLINE')")
                    else:
                        out.append(f"cad.rect2d({x:.2f}, {y:.2f}, {w:.2f}, {h:.2f}, layer='HIDDEN')")
                elif stype == "circle":
                    cx = float(s.get("cx", 0.0))
                    cy = float(s.get("cy", 0.0))
                    r = max(0.8, abs(float(s.get("r", 10.0))))
                    out.append(
                        f"{var} = cad.cylinder({r:.2f}, {h_expr}, segments=48, center=False)"
                        f".translate({cx:.2f}, {cy:.2f}, {z_expr})"
                    )
                    layer = "HIDDEN" if is_cut else "OUTLINE"
                    out.append(f"cad.circle2d({cx:.2f}, {cy:.2f}, {r:.2f}, layer='{layer}')")
                elif stype == "polygon":
                    cx = float(s.get("cx", 0.0))
                    cy = float(s.get("cy", 0.0))
                    r = max(1.5, abs(float(s.get("r", 15.0))))
                    sides = max(3, min(12, int(s.get("sides", 6))))
                    pts = [
                        (
                            round(cx + r * math.cos(2.0 * math.pi * k / sides), 2),
                            round(cy + r * math.sin(2.0 * math.pi * k / sides), 2),
                        )
                        for k in range(sides)
                    ]
                    out.append(
                        f"{var} = cad.extrude_polygon({pts!r}, height={h_expr}).translate(0, 0, {z_expr})"
                    )
                    layer = "HIDDEN" if is_cut else "OUTLINE"
                    out.append(f"cad.polyline2d({(pts + [pts[0]])!r}, closed=True, layer='{layer}')")
                elif stype == "slot":
                    cx = float(s.get("cx", 0.0))
                    cy = float(s.get("cy", 0.0))
                    length = max(4.0, abs(float(s.get("length", 24.0))))
                    width = max(2.0, abs(float(s.get("width", 8.0))))
                    r = width / 2.0
                    span = max(0.5, length - width)
                    out.append(
                        f"{var} = cad.union(["
                        f"cad.box({span:.2f}, {width:.2f}, {h_expr}, center=False).translate({cx - span/2:.2f}, {cy - r:.2f}, {z_expr}), "
                        f"cad.cylinder({r:.2f}, {h_expr}, segments=32, center=False).translate({cx - span/2:.2f}, {cy:.2f}, {z_expr}), "
                        f"cad.cylinder({r:.2f}, {h_expr}, segments=32, center=False).translate({cx + span/2:.2f}, {cy:.2f}, {z_expr})"
                        f"])"
                    )
                    out.append(f"cad.rect2d({cx - length/2:.2f}, {cy - r:.2f}, {length:.2f}, {width:.2f}, layer='{'HIDDEN' if is_cut else 'OUTLINE'}')")
                else:
                    out.append(f"{var} = cad.box(20.0, 20.0, {h_expr}, center=False).translate(-10.0, -10.0, {z_expr})")
                return out

            add_vars: list[str] = []
            for idx, sh in enumerate(add_shapes, start=1):
                lines.extend(_shape_expr(idx, sh, is_cut=False))
                add_vars.append(f"add_{idx}")

            if len(add_vars) == 1:
                lines.append(f"solid = {add_vars[0]}")
            else:
                lines.append(f"solid = cad.union([{', '.join(add_vars)}])")

            if cut_shapes:
                cut_vars: list[str] = []
                for idx, sh in enumerate(cut_shapes, start=1):
                    lines.extend(_shape_expr(idx, sh, is_cut=True))
                    cut_vars.append(f"cut_{idx}")
                if len(cut_vars) == 1:
                    lines.append(f"solid = solid - {cut_vars[0]}")
                else:
                    lines.append(f"solid = solid - cad.union([{', '.join(cut_vars)}])")

        lines.append("if edge_fillet > 0.05:")
        lines.append("    solid = cad.fillet(solid, edge_fillet)")
        if plane_u == "XZ":
            lines.append("solid = solid.rotate(90, 0, 0)")
        elif plane_u == "YZ":
            lines.append("solid = solid.rotate(0, 90, 0)")
        lines.append('cad.part(solid, material="alloy", name="sketch_solid")')

        code = "\n".join(lines) + "\n"
        return await asyncio.to_thread(
            self._save_build,
            project_id=None,
            prompt=f"2D Sketch {op_l} on {plane_u} plane ({len(shapes)} shapes, depth {depth_v:.1f}mm)",
            code=code,
            model_used="interactive-2d-sketcher",
            fallback_title=clean_title,
        )

    async def _call_local_cad_llm(
        self,
        *,
        base_url: str,
        model_identifier: str,
        messages: list[dict[str, str]],
    ) -> str:
        url = assert_loopback_url(base_url) + "/chat/completions"
        tok = self.lmstudio.begin_activity("Designing CAD model", model_identifier, kind="cad")
        try:
            req_body: dict[str, Any] = {
                "model": model_identifier,
                "messages": messages,
                "temperature": 0.22,
                "max_tokens": 3600,
                "stream": False,
            }
            if "gemma" in model_identifier.lower():
                req_body["reasoning_effort"] = "none"
            else:
                req_body["reasoning_effort"] = "low"
            async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=10.0)) as client:
                resp = await client.post(url, json=req_body)
                if resp.status_code != 200:
                    raise RuntimeError(f"LM Studio returned HTTP {resp.status_code}: {resp.text[:300]}")
                data = resp.json()
                choices = data.get("choices") or []
                if not choices:
                    raise RuntimeError("LM Studio returned empty response.")
                return str((choices[0].get("message") or {}).get("content") or "").strip()
        finally:
            self.lmstudio.end_activity(tok)

    async def generate_from_prompt(
        self,
        *,
        prompt: str,
        existing_code: str = "",
        project_id: str | None = None,
        model_key: str = "",
        design_mode: str = "3d_solid",
        quality: str = "standard",
        use_vision_critic: bool = True,
        engine_mode: str = "auto",
        web_access_enabled: bool = False,
        gen3d_provider: str = "auto_studio",
        gen3d_custom_url: str = "",
        hf_token: str = "",
    ) -> dict[str, Any]:
        clean_prompt = prompt.strip()
        if not clean_prompt:
            raise ValueError("Please describe the CAD drawing or 3D model you want to design.")

        t0 = time.perf_counter()
        em = (engine_mode or "auto").strip().lower()

        # 0) Explicit OpenSCAD engine request (or user wrote "use openscad ..." / ".scad")
        if em == "openscad" or re.search(r"\b(openscad|\.scad)\b", clean_prompt, re.I):
            return await self.generate_openscad_project(
                prompt=clean_prompt,
                project_id=project_id,
                model_key=model_key,
                max_rounds=3 if quality != "fast" else 2,
            )

        # 1) Explicit Studio AI 3D Replica OR Auto-routed real-world sculpted / Tier 3-5 complex machine when Online / Private GPU ready
        is_precision_mech = (
            (bool(_PRECISION_CAD_RE.search(clean_prompt)) and not bool(_COMPLEX_SCULPT_OVERRIDE_RE.search(clean_prompt)))
            or design_mode == "2d_drawing"
            or bool(existing_code.strip())
        )
        private_colab_3d = _gen3d.discover_private_colab_3d_url()
        has_3d_ai_backend = bool(web_access_enabled or gen3d_custom_url.strip() or private_colab_3d)
        if em == "ai_3d" or (em == "auto" and has_3d_ai_backend and not is_precision_mech and self.lmstudio is not None):
            m_mm = re.search(r"\b(\d{2,3})\s*mm\b", clean_prompt, re.I)
            target_mm = float(m_mm.group(1)) if m_mm else 180.0
            eff_custom = gen3d_custom_url.strip() or private_colab_3d
            prov = "custom_local" if (eff_custom and not web_access_enabled) else gen3d_provider
            try:
                return await self.generate_from_open_source_3d(
                    provider_id=prov,
                    prompt=clean_prompt,
                    custom_url=eff_custom,
                    target_length_mm=target_mm,
                    with_texture=True,
                    web_access_enabled=web_access_enabled,
                    hf_token=hf_token,
                )
            except Exception:
                if em == "ai_3d":
                    raise
                # In `auto` mode, if remote ZeroGPU hits quota, fall back seamlessly to local OpenCASCADE B-Rep!

        # 2) Instant Deterministic Presets (<50ms) — ONLY when explicitly requested (`engine_mode="presets"`)
        #    or when running unit tests without an LMStudio client. NEVER hijacks unlimited B-Rep prompts!
        if em == "presets" or self.lmstudio is None:
            fast_intent = fast_compile_cad_script(
                clean_prompt,
                design_mode=design_mode,
                existing_code=existing_code,
            )
            if fast_intent is not None:
                built = await asyncio.to_thread(
                    self._save_build,
                    project_id=project_id,
                    prompt=clean_prompt,
                    code=fast_intent.code,
                    model_used=f"fast-cad-compiler ({fast_intent.domain}:{fast_intent.style})",
                    fallback_title=fast_intent.title,
                )
                built["quality_score"] = 100.0
                built["quality_issues"] = []
                built["generation_ms"] = round((time.perf_counter() - t0) * 1000, 2)
                built["auto_healed"] = False
                return built

        # 3) Unlimited Local Parametric OpenCASCADE B-Rep CAD (full build123d + Local LLM + gemma-4-12b Vision QA)
        installed = await self.lmstudio.list_installed_models()
        llms = [m for m in installed if m.model_type != "embedding"]
        chosen = model_key.strip()
        if not chosen:
            # Prefer gpt-oss-20b (strongest parametric geometry coding), then qwen3.5-9b
            chosen = next(
                (m.model_key for m in llms if "gpt-oss" in m.model_key.lower()),
                next(
                    (m.model_key for m in llms if "qwen" in m.model_key.lower()),
                    llms[0].model_key if llms else "",
                ),
            )
        if not chosen:
            raise RuntimeError("No local LLM found in LM Studio.")

        base_url, identifier = await self.lmstudio.ensure_chat_model(chosen, context_length=16384)

        mode_hint = ""
        if design_mode == "3d_print":
            mode_hint = (
                "\nDESIGN MODE: 3D PRINT OPTIMIZED — ensure a flat bottom resting cleanly on z=0, "
                "minimum wall thickness >= 2.2mm, zero floating parts, and minimal unsupported overhangs."
            )
        elif design_mode == "2d_drawing":
            mode_hint = (
                "\nDESIGN MODE: 2D TECHNICAL DRAWING / LASER CUT — use `cad.line2d`, `cad.rect2d`, "
                "`cad.circle2d`, `cad.arc2d`, `cad.polyline2d`, and `cad.text2d` to create an accurate "
                "dimensioned 2D engineering drawing in mm (do not create 3D solids)."
            )

        if quality == "ultra":
            mode_hint += "\nDETAIL LEVEL: ULTRA HIGH DETAIL — use high segment counts (ring_points=44, subdivisions=4) and rich multi-material semantic details."

        # Add concise contextual reminders of available composable engineering primitives (NOT presets!)
        pl = clean_prompt.lower()
        prim_hints: list[str] = [
            "REMEMBER: `.translate()` / `.rotate()` / `.scale()` are IMMUTABLE — ALWAYS assign `part = part.rotate(...).translate(...)`!"
        ]
        if any(k in pl for k in ("yoke", "clevis", "u-joint", "universal joint", "fork")):
            prim_hints.append("Use `cad.clevis_yoke(width=..., depth=..., height=..., ear_t=..., bore_r=..., base_h=...)` for real rounded arched yoke ears with aligned bearing bores!")
        if any(k in pl for k in ("duct", "shroud", "propeller", "impeller", "turbofan", "fan", "turbine")):
            prim_hints.append("Use `cad.duct_ring(outer_r=..., inner_r=..., height=..., struts=4, hub_r=...)` and `cad.impeller_rotor(outer_r=..., hub_r=..., height=..., blades=..., pitch_deg=32, bore_r=..., backplate_h=...)` for crisp shroud rings, stator struts & pitched blades!")
        if any(k in pl for k in ("truss", "robot", "arm", "gantry", "boom", "link", "lightening pocket")):
            prim_hints.append("Use `cad.truss_arm(length=..., width=..., height=..., pockets=4, wall=3.5)` for pocketed structural arms/links and `cad.stack_z(base, top, overlap=2.5)` to keep ZERO floating gaps!")
        if any(k in pl for k in ("fin", "heatsink", "cylinder", "radial", "v-twin", "compressor", "motor")):
            prim_hints.append("Use `cad.finned_cylinder(radius=..., height=..., fin_count=8, fin_r_add=5.5, fin_t=1.8)` for crisp air-cooled cooling fins!")
        if any(k in pl for k in ("gear", "planetary", "clockwork", "sprocket")):
            prim_hints.append("Use `cad.spur_gear_detailed(teeth=..., module=..., thickness=..., bore_r=..., lighten_holes=6, keyway_w=3.0)` for real toothed gears with hubs & lightening holes!")
        if any(k in pl for k in ("flange", "collar", "turret", "bolt circle", "lug")):
            prim_hints.append("Use `cad.flange_plate(outer_r=..., thickness=..., bore_r=..., bolt_count=6, bolt_r=2.6)` for precision bolted circular flanges!")
        if any(k in pl for k in ("knurl", "knob", "focus", "micrometer", "thimble", "handwheel")):
            prim_hints.append("Use `cad.knurled_cylinder(radius=..., height=..., flutes=28, flute_depth=1.0)` for real fluted/knurled grips & dials!")
        if any(k in pl for k in ("t-slot", "milling", "router", "worktable", "workbed")):
            prim_hints.append("Use `cad.t_slot_table(width=..., depth=..., height=..., slots=3)` for a true slotted CNC machine worktable!")
        if any(k in pl for k in ("bracket", "gusset", "l-bracket")):
            prim_hints.append("Use `cad.ribbed_bracket(width=..., depth=..., height=..., thickness=..., gussets=2, hole_r=...)` for a true gusseted L-bracket!")
        if any(k in pl for k in ("pipe", "exhaust", "wand", "elbow", "gooseneck", "tube", "manifold")):
            prim_hints.append("Use `cad.pipe_elbow(radius=..., bend_r=..., angle_deg=90)` for smooth curved pipes/exhausts/wands!")
        if any(k in pl for k in ("vise", "clamp", "jaw", "gripper")):
            prim_hints.append("Use `cad.serrated_jaw(width=..., height=..., thickness=8, teeth=10)` for serrated steel jaws; keep the vise bed/slide base thin (10-14mm) so the fixed jaw, movable jaw, twin chrome guide rods, and leadscrew stand clearly above the bed!")
        if any(k in pl for k in ("handwheel", "mill", "lathe", "valve", "crank", "leadscrew")):
            prim_hints.append("Use `cad.handwheel(outer_r=16, rim_r=2.6, spokes=3, handle_len=10)` for realistic spoked machine handwheels!")
        if any(k in pl for k in ("duct", "shroud", "propeller", "impeller", "turbofan", "fan", "turbine")):
            prim_hints.append("Keep any bench test stand thin (8-10mm base + vertical mounting post overlapping >=4mm into the duct/boom!) — NEVER make a solid box equal to the full assembly height!")
        prim_block = "\nENGINEERING TOOLBOX REMINDERS:\n- " + "\n- ".join(prim_hints)

        # Detect Hybrid Freeze-Base Refine mode (editing an AI-sculpted / imported mesh without regenerating it!)
        base_mesh_path = self._resolve_base_mesh_path(project_id) if existing_code.strip() else None
        is_hybrid_base = base_mesh_path is not None

        if is_hybrid_base and base_mesh_path is not None:
            bm = await asyncio.to_thread(_trimesh.load, str(base_mesh_path), file_type="stl")
            if isinstance(bm, _trimesh.Scene):
                bm = bm.dump(concatenate=True)
            b0, b1 = bm.bounds
            ext = b1 - b0
            long_axis = "X" if ext[0] >= ext[1] else "Y"
            # Normalize legacy stub scripts so LLM sees `base = cad.base_mesh()`
            eff_existing = existing_code.strip()
            if "cad.base_mesh(" not in eff_existing:
                eff_existing = (
                    f'cad.set_title("{clean_prompt[:55]}")\n'
                    f'base = cad.base_mesh()\n'
                    f'cad.part(base, material="alloy", name="sculpted_base")\n'
                )
            user_msg = (
                f"HYBRID FREEZE-BASE PARAMETRIC EDIT MODE:\n"
                f"You are adding or cutting precision parametric CAD features onto a FROZEN high-detail sculpted 3D model.\n"
                f"CRITICAL RULES:\n"
                f"1. ALWAYS load the frozen sculpted model with `base = cad.base_mesh()` — NEVER rebuild or replace the base object from scratch!\n"
                f"2. Exact frozen `base` bounding box (mm): x=[{b0[0]:.1f}..{b1[0]:.1f}] (width {ext[0]:.1f}), "
                f"y=[{b0[1]:.1f}..{b1[1]:.1f}] (depth {ext[1]:.1f}), z=[{b0[2]:.1f}..{b1[2]:.1f}] (height {ext[2]:.1f}). "
                f"Longest horizontal axis is {long_axis}.\n"
                f"3. Build ONLY the requested attachment(s) or cut(s) with clean top-level numeric variables (for live sliders!):\n"
                f"   - For tow hooks: `hook = cad.tow_hook(ring_r=..., tube_r=..., stem_len=..., bracket_w=..., bracket_h=...)` "
                f"(extends along +X by default; `.rotate(0, 0, 180)` for -X, `.rotate(0, 0, 90)` for +Y, `.rotate(0, 0, -90)` for -Y) "
                f"then snap flush onto the bumper/face with `hook = cad.attach(base, hook, face='-x'|'+x'|'-y'|'+y', overlap=4.0, offset=(0, 0, z_off))`!\n"
                f"   - For mounting tabs/brackets: `cad.mounting_tab(...)` or `cad.ribbed_bracket(...)` + `cad.attach(base, tab, ...)`!\n"
                f"   - For holes/cuts: `base = base - cutter` (or `base = cad.slice_bottom(base, cut_z=...)` to flatten the bottom).\n"
                f"   - Register BOTH `cad.part(base, material=..., name='sculpted_base')` AND `cad.part(new_part, material='paint_red'|'chrome'|'steel'|..., name=...)` so the added feature has contrasting PBR color and auto-fuses into 1 watertight printable solid!\n\n"
                f"USER EDIT REQUEST: {clean_prompt}{mode_hint}\n\n"
                f"EXISTING HYBRID SCRIPT:\n```python\n{eff_existing}\n```\n\n"
                f"Return ONLY the complete updated Python CAD script."
            )
        elif existing_code.strip():
            user_msg = (
                f"Modify the existing parametric CAD script below to apply this user request:\n"
                f"REQUEST: {clean_prompt}{mode_hint}{prim_block}\n\n"
                f"EXISTING SCRIPT:\n```python\n{existing_code.strip()}\n```\n\n"
                f"Return the complete updated Python CAD script."
            )
        else:
            user_msg = (
                f"Design this CAD model/drawing in millimeters:\n{clean_prompt}{mode_hint}{prim_block}\n\n"
                "Build EVERY requested subassembly with clean multi-material `cad.part(..., material=...)` calls, "
                "all connected into ONE single watertight solid resting flat on z=0 inside the exact requested mm dimensions.\n"
                "Return ONLY the complete parametric Python script using `cad`."
            )

        messages = [
            {"role": "system", "content": _CAD_SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ]

        t0 = time.perf_counter()
        raw_reply = await self._call_local_cad_llm(
            base_url=base_url,
            model_identifier=identifier,
            messages=messages,
        )
        code = _extract_python_code(raw_reply)

        # Attempt execution + critic-guided self-refinement (keeps highest-scoring watertight build!)
        max_attempts = 1 if quality == "draft" else (5 if quality == "ultra" else 4)
        best_res: dict[str, Any] | None = None
        best_q = -1.0
        auto_healed = False

        for attempt in range(max_attempts):
            try:
                artifact = await asyncio.to_thread(
                    execute_cad_script, code, clean_prompt[:60], base_mesh_path=base_mesh_path
                )
                q_score, issues = await asyncio.to_thread(
                    analyze_cad_quality, artifact, clean_prompt
                )
                if q_score > best_q:
                    best_q = q_score
                    best_res = await asyncio.to_thread(
                        self._save_build,
                        project_id=project_id or (best_res["id"] if best_res else None),
                        prompt=clean_prompt,
                        code=code,
                        model_used=chosen,
                        fallback_title=clean_prompt[:60],
                        base_mesh_path=base_mesh_path,
                    )
                    best_res["quality_score"] = q_score
                    best_res["quality_issues"] = issues

                if not issues or q_score >= 96.0 or attempt == max_attempts - 1:
                    break

                # Feed concrete geometric critic feedback back to local LM Studio (keep sliding 4-msg window!)
                auto_healed = True
                bullet_issues = "\n".join(f"- {iss}" for iss in issues)
                repair_messages = [
                    messages[0],
                    messages[1],
                    {"role": "assistant", "content": f"```python\n{code}\n```"},
                    {
                        "role": "user",
                        "content": (
                            f"Geometric inspection scored your CAD build {q_score:.0f}/100 and found these defects:\n"
                            f"{bullet_issues}\n\n"
                            "Fix EVERY defect above so the model is 1 single watertight connected solid with accurate proportions, "
                            "smooth curvature, thin base plate (8-14mm, NOT a solid brick), and full semantic PBR materials. "
                            "Return ONLY the complete improved Python script."
                        ),
                    },
                ]
                reply = await self._call_local_cad_llm(
                    base_url=base_url,
                    model_identifier=identifier,
                    messages=repair_messages,
                )
                code = _extract_python_code(reply)
            except (CADExecutionError, CADSecurityError) as err:
                if attempt == max_attempts - 1 and best_res is not None:
                    break
                if attempt == max_attempts - 1:
                    raise
                auto_healed = True
                err_messages = [
                    messages[0],
                    messages[1],
                    {"role": "assistant", "content": f"```python\n{code}\n```"},
                    {
                        "role": "user",
                        "content": (
                            f"Your CAD script failed with this error:\n{err}\n\n"
                            "Fix the error (no imports, assign immutable `.translate`/`.rotate` return values, overlap joined parts >=2.5mm) "
                            "and return ONLY the corrected complete Python script."
                        ),
                    },
                ]
                reply = await self._call_local_cad_llm(
                    base_url=base_url,
                    model_identifier=identifier,
                    messages=err_messages,
                )
                code = _extract_python_code(reply)

        assert best_res is not None

        # Vision-in-the-Loop Inspection (local gemma-4-12b actually SEES the 4-view 3D render!)
        # Runs automatically on custom 3D builds in standard/ultra mode to catch blind coordinate bugs.
        used_showroom_builder = any(
            fn in (best_res.get("code") or "")
            for fn in ("cad.sculpt_vehicle", "cad.sculpt_train", "cad.sculpt_aircraft")
        )
        should_vision_check = (
            use_vision_critic
            and quality != "draft"
            and not is_hybrid_base
            and best_res.get("stats", {}).get("has_3d")
            and (quality == "ultra" or not used_showroom_builder or best_q < 88.0)
        )
        if should_vision_check:
            try:
                png4 = await asyncio.to_thread(self.get_render_4view_bytes, best_res["id"])
                verdict = await inspect_cad_visually(
                    self.lmstudio,
                    png_bytes=png4,
                    user_prompt=clean_prompt,
                    stats=best_res.get("stats") or {},
                )
                best_res["visual_inspection"] = verdict
                if verdict.get("available") and (
                    not verdict.get("looks_like_target") or int(verdict.get("visual_score", 100)) < 76
                ):
                    # Feed visual defects back to the CAD coder for 1 sighted self-correction pass!
                    auto_healed = True
                    base_url, identifier = await self.lmstudio.ensure_chat_model(chosen, context_length=16384)
                    defects_list = "\n".join(f"- {d}" for d in (verdict.get("defects") or [])) or f"- {verdict.get('summary')}"
                    vis_messages = [
                        messages[0],
                        messages[1],
                        {"role": "assistant", "content": f"```python\n{best_res.get('code', '')}\n```"},
                        {
                            "role": "user",
                            "content": (
                                f"VISUAL INSPECTION of your rendered 4-view 3D model scored {verdict['visual_score']}/100.\n"
                                f"Verdict: {verdict['summary']}\n"
                                f"Visual defects seen in the 3D render:\n{defects_list}\n"
                                f"Required fixes: {verdict.get('fix_instructions') or 'Fix orientation, silhouette, proportions, and missing subassemblies.'}\n\n"
                                "Remember: X=length, Y=width, Z=up (bottom flat at z=0). Keep base plates thin (8-14mm), NEVER make a solid brick, "
                                "assign all `.translate()`/`.rotate()` calls, and ensure 1 single watertight connected solid (`comps=1`). "
                                "Return ONLY the corrected complete Python script."
                            ),
                        },
                    ]
                    repaired_raw = await self._call_local_cad_llm(
                        base_url=base_url,
                        model_identifier=identifier,
                        messages=vis_messages,
                    )
                    repaired_code = _extract_python_code(repaired_raw)
                    try:
                        rep_art = await asyncio.to_thread(execute_cad_script, repaired_code, clean_prompt[:60])
                        rep_q, rep_issues = await asyncio.to_thread(analyze_cad_quality, rep_art, clean_prompt)
                        # Only accept visual repair if it keeps geometry solid/connected (never regress into floating pieces!)
                        if rep_art.stats.get("watertight") and (
                            int(rep_art.stats.get("connected_components") or 99)
                            <= max(1, int(best_res.get("stats", {}).get("connected_components") or 1))
                        ):
                            repaired_res = await asyncio.to_thread(
                                self._save_build,
                                project_id=best_res["id"],
                                prompt=clean_prompt,
                                code=repaired_code,
                                model_used=chosen,
                                fallback_title=clean_prompt[:60],
                            )
                            repaired_res["quality_score"] = rep_q
                            repaired_res["quality_issues"] = rep_issues
                            # Re-inspect repaired 4-view render so visual_score reflects the actual repaired 3D model!
                            try:
                                png4_new = await asyncio.to_thread(self.get_render_4view_bytes, repaired_res["id"])
                                verdict_new = await inspect_cad_visually(
                                    self.lmstudio,
                                    png_bytes=png4_new,
                                    user_prompt=clean_prompt,
                                    stats=repaired_res.get("stats") or {},
                                )
                                repaired_res["visual_inspection"] = {
                                    **verdict_new,
                                    "auto_repaired": True,
                                    "pre_repair_score": verdict.get("visual_score"),
                                }
                            except Exception:
                                repaired_res["visual_inspection"] = {**verdict, "auto_repaired": True}
                            best_res = repaired_res
                    except Exception:
                        pass
            except Exception:
                pass

        best_res["generation_ms"] = round((time.perf_counter() - t0) * 1000)
        best_res["auto_healed"] = auto_healed
        return best_res

    async def attach_feature(
        self,
        *,
        project_id: str,
        feature_type: str,
        x: float = 0.0,
        y: float = 0.0,
        z: float = 15.0,
        nx: float = 1.0,
        ny: float = 0.0,
        nz: float = 0.0,
        size_mm: float = 12.0,
        protrusion_mm: float = 12.0,
        material: str = "paint_red",
    ) -> dict[str, Any]:
        """
        Non-destructive interactive Click-to-Edit feature attachment/cut on ANY sculpted or parametric model!
        Appends clean editable parametric code (with live sliders) onto the active project without
        regenerating or mutating the underlying solid/sculpt.
        """
        proj = self.get_project(project_id)
        if not proj:
            raise FileNotFoundError(f"CAD project '{project_id}' not found.")

        ft = (feature_type or "tow_hook").strip().lower()
        if ft not in {"tow_hook", "mounting_tab", "boss", "hole", "slice_bottom"}:
            raise ValueError(f"Unsupported feature_type '{feature_type}'.")

        base_mesh_path = self._resolve_base_mesh_path(project_id)
        code = str(proj.get("code") or "").strip()
        if base_mesh_path is not None and "cad.base_mesh(" not in code:
            title_safe = str(proj.get("title") or "Sculpted CAD").replace('"', "'")
            code = (
                f'cad.set_title("{title_safe}")\n\n'
                f'base = cad.base_mesh()\n'
                f'cad.part(base, material="alloy", name="sculpted_base")\n'
            )

        # Compute clean orientation angles aligning local +X (for tow_hook / tab) or +Z (for boss / hole) to clicked surface normal
        n_len = math.sqrt(nx * nx + ny * ny + nz * nz)
        if n_len < 1e-4:
            ux, uy, uz = 1.0, 0.0, 0.0
        else:
            ux, uy, uz = nx / n_len, ny / n_len, nz / n_len
        yaw_deg = round(math.degrees(math.atan2(uy, ux)), 1)
        pitch_deg = round(-math.degrees(math.asin(max(-1.0, min(1.0, uz)))), 1)

        # Unique sequential feature prefix so multiple attachments each get their own live sliders
        existing_idx = len(re.findall(r"# --- Click-to-Edit Feature #", code)) + 1
        tag = f"f{existing_idx}"
        mat_clean = material if material in CAD_MATERIALS else "paint_red"
        sz = max(2.0, min(float(size_mm), 60.0))
        prot = max(2.0, min(float(protrusion_mm), 60.0))
        rx, ry, rz = round(float(x), 2), round(float(y), 2), round(float(z), 2)

        if ft == "tow_hook":
            snippet = (
                f"\n# --- Click-to-Edit Feature #{existing_idx}: Parametric Tow Hook ---\n"
                f"{tag}_ring_r = {round(sz * 0.48, 2)}   # Tow hook ring radius (mm)\n"
                f"{tag}_stem = {round(prot * 0.65, 2)}     # Tow hook extension stem (mm)\n"
                f"{tag}_x = {rx}\n"
                f"{tag}_y = {ry}\n"
                f"{tag}_z = {rz}\n"
                f"_{tag} = cad.tow_hook(ring_r={tag}_ring_r, tube_r=max(1.4, {tag}_ring_r * 0.34), stem_len={tag}_stem, bracket_w={tag}_ring_r * 2.1, bracket_h={tag}_ring_r * 1.45)\n"
                f"_{tag} = _{tag}.translate(-3.0, 0.0, 0.0).rotate(0.0, {pitch_deg}, {yaw_deg}).translate({tag}_x, {tag}_y, {tag}_z)\n"
                f'cad.part(_{tag}, material="{mat_clean}", name="tow_hook_{existing_idx}")\n'
            )
            desc = f"Added parametric tow hook at ({rx}, {ry}, {rz}) mm"
        elif ft == "mounting_tab":
            snippet = (
                f"\n# --- Click-to-Edit Feature #{existing_idx}: Mounting Tab ---\n"
                f"{tag}_width = {round(sz * 1.35, 2)}   # Mounting tab width (mm)\n"
                f"{tag}_len = {round(prot, 2)}        # Mounting tab length (mm)\n"
                f"{tag}_hole_r = {round(max(1.5, sz * 0.19), 2)}  # Bolt hole radius (mm)\n"
                f"{tag}_x = {rx}\n"
                f"{tag}_y = {ry}\n"
                f"{tag}_z = {rz}\n"
                f"_{tag} = cad.mounting_tab(width={tag}_width, length={tag}_len, thickness=max(3.0, {tag}_width * 0.24), hole_r={tag}_hole_r)\n"
                f"_{tag} = _{tag}.translate(-3.0, 0.0, 0.0).rotate(0.0, {pitch_deg}, {yaw_deg}).translate({tag}_x, {tag}_y, {tag}_z)\n"
                f'cad.part(_{tag}, material="{mat_clean}", name="mounting_tab_{existing_idx}")\n'
            )
            desc = f"Added mounting tab at ({rx}, {ry}, {rz}) mm"
        elif ft == "boss":
            snippet = (
                f"\n# --- Click-to-Edit Feature #{existing_idx}: Cylindrical Boss / Pin ---\n"
                f"{tag}_radius = {round(sz * 0.5, 2)}   # Boss radius (mm)\n"
                f"{tag}_height = {round(prot, 2)}       # Boss protrusion (mm)\n"
                f"{tag}_x = {rx}\n"
                f"{tag}_y = {ry}\n"
                f"{tag}_z = {rz}\n"
                f"_{tag} = cad.cylinder(radius={tag}_radius, height={tag}_height + 4.0, segments=32, center=True).rotate(0.0, 90.0, 0.0).translate({tag}_height * 0.5 - 1.5, 0.0, 0.0)\n"
                f"_{tag} = _{tag}.rotate(0.0, {pitch_deg}, {yaw_deg}).translate({tag}_x, {tag}_y, {tag}_z)\n"
                f'cad.part(_{tag}, material="{mat_clean}", name="boss_{existing_idx}")\n'
            )
            desc = f"Added cylindrical boss at ({rx}, {ry}, {rz}) mm"
        elif ft == "hole":
            # Cut hole directly out of every registered solid in the active script
            snippet = (
                f"\n# --- Click-to-Edit Feature #{existing_idx}: Precision Drill Bore ---\n"
                f"{tag}_hole_r = {round(sz * 0.5, 2)}   # Drill hole radius (mm)\n"
                f"{tag}_depth = {round(max(prot, 18.0), 2)}  # Bore depth (mm)\n"
                f"{tag}_x = {rx}\n"
                f"{tag}_y = {ry}\n"
                f"{tag}_z = {rz}\n"
                f"_{tag}_cut = cad.cylinder(radius={tag}_hole_r, height={tag}_depth, segments=32, center=True).rotate(0.0, 90.0, 0.0).rotate(0.0, {pitch_deg}, {yaw_deg}).translate({tag}_x, {tag}_y, {tag}_z)\n"
                f"if 'base' in locals():\n"
                f"    base = base - _{tag}_cut\n"
                f"    cad._labeled_parts = [(n, m, s - _{tag}_cut) for (n, m, s) in cad._labeled_parts]\n"
                f"else:\n"
                f"    cad._labeled_parts = [(n, m, s - _{tag}_cut) for (n, m, s) in cad._labeled_parts]\n"
                f"    if cad._result is not None:\n"
                f"        cad._result = cad._result - _{tag}_cut\n"
            )
            desc = f"Drilled Ø{round(sz, 1)} mm bore at ({rx}, {ry}, {rz}) mm"
        else:  # slice_bottom
            cut_mm = round(max(0.5, min(sz, 25.0)), 2)
            snippet = (
                f"\n# --- Click-to-Edit Feature #{existing_idx}: Flat 3D-Print Base Slice ---\n"
                f"{tag}_flat_cut_z = {cut_mm}   # Bottom mm sliced flat for print bed adhesion\n"
                f"if cad._labeled_parts:\n"
                f"    cad._labeled_parts = [(n, m, cad.slice_bottom(s, cut_z={tag}_flat_cut_z)) for (n, m, s) in cad._labeled_parts]\n"
                f"elif cad._result is not None:\n"
                f"    cad._result = cad.slice_bottom(cad._result, cut_z={tag}_flat_cut_z)\n"
            )
            desc = f"Sliced bottom {cut_mm} mm flat for 3D print bed adhesion"

        new_code = code.rstrip() + "\n" + snippet
        return await asyncio.to_thread(
            self._save_build,
            project_id=project_id,
            prompt=desc,
            code=new_code,
            model_used=f"hybrid-click-edit ({ft})",
            fallback_title=str(proj.get("title") or "Edited CAD Model"),
            base_mesh_path=base_mesh_path,
        )

    @staticmethod
    def detect_desktop_cad_apps() -> list[dict[str, Any]]:
        """Detects installed desktop CAD, sculpting, and 3D-printing slicer applications on Windows."""
        import glob as _glob
        import os as _os
        import shutil as _shutil

        specs = [
            (
                "openscad",
                "OpenSCAD",
                "scad",
                "Parametric Code-CAD (.scad)",
                [_shutil.which("openscad")]
                + _glob.glob(r"C:\Program Files\OpenSCAD\openscad.exe")
                + _glob.glob(r"C:\Program Files (x86)\OpenSCAD\openscad.exe"),
            ),
            (
                "freecad",
                "FreeCAD",
                "step",
                "CNC CAM & Parametric B-Rep",
                [_shutil.which("FreeCAD"), _shutil.which("freecad")]
                + _glob.glob(r"C:\Program Files\FreeCAD*\bin\FreeCAD.exe")
                + _glob.glob(r"C:\Users\*\AppData\Local\Programs\FreeCAD*\bin\FreeCAD.exe"),
            ),
            (
                "bambu",
                "Bambu Studio",
                "stl",
                "3D Print Slicer",
                _glob.glob(r"C:\Program Files\Bambu Studio\bambu-studio.exe"),
            ),
            (
                "orcaslicer",
                "OrcaSlicer",
                "stl",
                "3D Print Slicer",
                [_shutil.which("orca-slicer")]
                + _glob.glob(r"C:\Program Files\OrcaSlicer\orca-slicer.exe")
                + _glob.glob(r"C:\Users\*\AppData\Local\Programs\OrcaSlicer\orca-slicer.exe"),
            ),
            (
                "blender",
                "Blender",
                "glb",
                "Visual Renders & Sculpting",
                [_shutil.which("blender")]
                + _glob.glob(r"C:\Program Files\Blender Foundation\Blender*\blender.exe"),
            ),
            (
                "prusaslicer",
                "PrusaSlicer",
                "stl",
                "3D Print Slicer",
                _glob.glob(r"C:\Program Files\Prusa3D\PrusaSlicer\prusa-slicer.exe"),
            ),
            (
                "cura",
                "UltiMaker Cura",
                "stl",
                "3D Print Slicer",
                _glob.glob(r"C:\Program Files\UltiMaker Cura*\UltiMaker-Cura.exe"),
            ),
            (
                "fusion360",
                "Fusion 360",
                "step",
                "CNC CAM & CAD",
                _glob.glob(r"C:\Users\*\AppData\Local\Autodesk\webdeploy\production\*\Fusion360.exe"),
            ),
        ]
        found: list[dict[str, Any]] = []
        for app_id, name, fmt, role, candidates in specs:
            exe = next((p for p in candidates if p and _os.path.exists(p)), "")
            found.append(
                {
                    "id": app_id,
                    "name": name,
                    "format": fmt,
                    "role": role,
                    "installed": bool(exe),
                    "path": exe,
                }
            )
        # Always-available OS bridge actions
        found.append(
            {
                "id": "explorer",
                "name": "Show Folder",
                "format": "stl",
                "role": "Open project files in Explorer",
                "installed": True,
                "path": "explorer.exe",
            }
        )
        return found

    def open_project_in_desktop_app(self, project_id: str, app_id: str) -> dict[str, Any]:
        """Materializes the matching CAD export (.STEP / .STL / .GLB) and opens it in an installed desktop app."""
        import subprocess as _subprocess

        pdir = self._project_dir(project_id)
        if not pdir.exists():
            raise FileNotFoundError(f"CAD project '{project_id}' not found.")

        apps = {a["id"]: a for a in self.detect_desktop_cad_apps()}
        target = apps.get((app_id or "").strip().lower())
        if not target or not target["installed"]:
            raise ValueError(f"Desktop app '{app_id}' is not installed on this machine.")

        fmt = target["format"]
        if fmt == "scad":
            fpath = (pdir / "model.scad").resolve()
            if not fpath.exists():
                # Wrap any existing STL cleanly so even sculpted/DSL models open right in OpenSCAD
                self.get_export_file(project_id, "stl")
                fpath.write_text(
                    '// Auto-wrapped by Penelope CAD Studio for OpenSCAD editing\n'
                    'import("model.stl", convexity=10);\n',
                    encoding="utf-8",
                )
        else:
            # Ensure the exact export file exists on disk (triggers lazy QEM .STEP export if needed!)
            self.get_export_file(project_id, fmt)
            fname_map = {"step": "model.step", "stl": "model.stl", "glb": "model.glb", "obj": "model.obj", "dxf": "drawing.dxf"}
            fpath = (pdir / fname_map[fmt]).resolve()
        if not fpath.exists():
            raise FileNotFoundError(f"Export file '{fpath.name}' missing for project '{project_id}'.")

        if target["id"] == "explorer":
            _subprocess.Popen(["explorer.exe", f"/select,{fpath}"])
        else:
            _subprocess.Popen([target["path"], str(fpath)])

        return {
            "ok": True,
            "app_id": target["id"],
            "app_name": target["name"],
            "file": str(fpath),
            "format": fmt,
        }

    async def generate_openscad_project(
        self,
        *,
        prompt: str,
        project_id: str | None = None,
        model_key: str = "",
        max_rounds: int = 3,
        target_score: int = 84,
        open_in_gui: bool = False,
    ) -> dict[str, Any]:
        """
        Generates a verified, watertight parametric OpenSCAD model using the local model +
        learned OpenSCAD Skill Library, compiles it to STL via OpenSCAD CLI, imports it into
        Penelope CAD Studio's live 3D viewer, and keeps `model.scad` ready for 1-click OpenSCAD launch.
        """
        from backend.cad.openscad_engine import (
            OpenSCADSkillLibrary,
            generate_verified_openscad,
        )

        # Prefer Qwen3-Coder-30B (launched cleanly via zero-mlock GPU server at ~415 MB RAM!)
        chosen_coder = model_key.strip() or await self._choose_cad_model("")
        base_url, coder_id = await self.lmstudio.ensure_chat_model(chosen_coder, context_length=8192)
        # Skip Vision Critic swap during single-call OpenSCAD generation if coder is non-vision
        # so 16GB GPU stays dedicated to Qwen3-Coder-30B with zero thrashing (uses objective mesh gate!)
        installed = await self.lmstudio.list_installed_models()
        coder_is_vision = any(m.model_key == chosen_coder and m.vision for m in installed)
        vision_id = coder_id if coder_is_vision else ""

        lib = OpenSCADSkillLibrary()
        act_tok = self.lmstudio.begin_activity(
            f"OpenSCAD: {prompt[:38]}",
            chosen_coder,
            kind="cad",
        )
        try:
            res = await generate_verified_openscad(
                base_url=base_url,
                coder_model=coder_id,
                vision_model=vision_id,
                prompt=prompt,
                library=lib,
                max_rounds=max_rounds,
                target_score=target_score,
                save_to_library=True,
            )
        finally:
            self.lmstudio.end_activity(act_tok)

        if not res.get("ok") or not res.get("stl_path"):
            raise RuntimeError(
                f"OpenSCAD failed to compile a valid solid after {max_rounds} rounds: "
                f"{(res.get('rounds') or [{}])[-1].get('errors', 'compile error')}"
            )

        stl_bytes = Path(res["stl_path"]).read_bytes()
        title = re.sub(r"\b(use|with|in)?\s*openscad\b", "", prompt, flags=re.I).strip(" :,.-")[:60] or "OpenSCAD Part"
        imported = await self.import_uploaded_file(
            filename=f"{res['run_id']}.stl",
            content=stl_bytes,
            title=f"OpenSCAD: {title}",
            project_id=project_id,
            prompt_override=prompt,
            model_used_override=f"OpenSCAD ({chosen_coder})",
            material="alloy",
        )
        # Save the parametric .scad source right inside the project directory
        pdir = self._project_dir(imported["id"])
        if res.get("scad_path") and Path(res["scad_path"]).exists():
            scad_txt = Path(res["scad_path"]).read_text(encoding="utf-8")
            (pdir / "model.scad").write_text(scad_txt, encoding="utf-8")
        if open_in_gui:
            try:
                self.open_project_in_desktop_app(imported["id"], "openscad")
            except Exception:
                pass
        return {
            **imported,
            "openscad": res,
        }

    async def train_openscad_curriculum(
        self,
        *,
        tiers: list[int] | None = None,
        model_key: str = "",
        max_rounds_per_tier: int = 3,
        target_score: int = 84,
    ) -> dict[str, Any]:
        from backend.cad.openscad_engine import run_openscad_curriculum

        chosen_coder = model_key.strip() or await self._choose_cad_model("")
        base_url, coder_id = await self.lmstudio.ensure_chat_model(chosen_coder, context_length=8192)
        installed = await self.lmstudio.list_installed_models()
        coder_is_vision = any(m.model_key == chosen_coder and m.vision for m in installed)
        vision_id = coder_id if coder_is_vision else ""

        return await run_openscad_curriculum(
            base_url=base_url,
            coder_model=coder_id,
            vision_model=vision_id,
            tiers=tiers,
            max_rounds_per_tier=max_rounds_per_tier,
            target_score=target_score,
        )

