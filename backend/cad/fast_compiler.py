"""
Penelope CAD Studio — Sub-Millisecond Deterministic Semantic CAD Intent Compiler & Fast Enhancer.
Parses plain-English CAD prompts across 6 core engineering & automotive domains:
  1. Vehicles (hypercars, sports cars, cyber SUVs, formula, hovercars, steam/diesel/bullet trains, jets/spaceships)
  2. Tools (combination wrenches, cordless power drills, claw hammers, screwdrivers, bench vises)
  3. Electric Motors (NEMA-14/17/23 steppers, brushless BLDC outrunners, TEFC AC induction motors)
  4. Diesel Engines (inline-6 turbo diesel, V8 marine/generator twin-turbo diesel)
  5. Gas Engines (V8 supercharged blower muscle engine, 4-stroke OHV small gas engine)
  6. RC Models (1/10 RC desert buggy, 4WD RC rock crawler, RC drift car, FPV quadcopter)

Produces BOTH:
  - Instant (<0.5ms) tabletop-scale CAD engineering specifications (`fast_enhance_prompt`)
  - Instant (<0.5ms) editable parametric Python CAD scripts (`fast_compile_cad_script`)
    with top-level numeric variables for live sliders and 100% single-solid watertight PBR output.

Any open-ended, unrecognized, or code-refinement prompt returns `None` so Penelope
seamlessly delegates to local LM Studio + gemma-4-12b Vision QA.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass
class CADIntent:
    domain: str
    builder: str
    style: str
    title: str
    params: dict[str, Any]
    enhanced_spec: str
    code: str


def _extract_paint(text: str, default: str = "paint") -> str:
    t = text.lower()
    if re.search(r"\b(blue|cobalt|navy|sapphire)\b", t):
        return "paint_blue"
    if re.search(r"\b(green|emerald|lime|olive)\b", t):
        return "paint_emerald"
    if re.search(r"\b(orange|amber|copper)\b", t):
        return "paint_orange"
    if re.search(r"\b(silver|chrome|steel|titanium|grey|gray|white|pearl)\b", t):
        return "paint_silver"
    if re.search(r"\b(black|matte black|stealth|obsidian|carbon)\b", t):
        return "paint_black"
    if re.search(r"\b(red|crimson|scarlet|cherry)\b", t):
        return "paint_red"
    return default


def _extract_mm(text: str, *, lo: float, hi: float, default: float, keywords: tuple[str, ...] = ()) -> float:
    t = text.lower()
    for kw in keywords:
        m = re.search(rf"\b{kw}\s*(?:of|=|:|is)?\s*(\d+(?:\.\d+)?)\s*mm\b", t)
        if m:
            v = float(m.group(1))
            if lo <= v <= hi:
                return v
    # Fall back to any realistic mm value in range
    for m in re.finditer(r"\b(\d+(?:\.\d+)?)\s*mm\b", t):
        v = float(m.group(1))
        if lo <= v <= hi:
            return v
    return default


def _extract_int(text: str, pattern: str, lo: int, hi: int, default: int) -> int:
    m = re.search(pattern, text.lower())
    if m:
        try:
            return max(lo, min(hi, int(m.group(1))))
        except Exception:
            pass
    return default


def classify_cad_intent(prompt: str) -> CADIntent | None:
    """Classifies plain-English or enhanced CAD prompts into a deterministic parametric CAD build."""
    raw = (prompt or "").strip()
    if not raw:
        return None
    t = raw.lower()

    # --- DOMAIN 6: RC MODELS (check before generic vehicles/cars!) ---
    if re.search(r"\b(rc|r/c|radio[\s-]?control|remote[\s-]?control|rock\s+crawler|desert\s+buggy|truggy|basher|drift\s+chassis)\b", t):
        paint = _extract_paint(t, "paint_orange")
        length = _extract_mm(t, lo=100.0, hi=220.0, default=165.0, keywords=("length", "long", "chassis"))
        if re.search(r"\b(crawler|mud|trail|monster|lifted|rock)\b", t):
            width = round(length * 0.56, 1)
            height = round(length * 0.42, 1)
            wheel_r = round(length * 0.145, 1)
            code = f"""# Parametric 4WD RC Rock Crawler (mm)
cad.set_title("4WD RC Rock Crawler")

chassis_length = {length:.1f}   # Overall RC crawler length (mm)
chassis_width = {width:.1f}    # Wide lifted track width (mm)
body_height = {height:.1f}     # Overall cab & roof-rack height (mm)
wheel_r = {wheel_r:.1f}         # Oversized mud-terrain beadlock tire radius (mm)
lift_height = 14.0             # Lifted solid-axle ground clearance (mm)

cad.sculpt_rc(
    style="crawler",
    length=chassis_length,
    width=chassis_width,
    height=body_height,
    wheel_r=wheel_r,
    lift=lift_height,
    paint_material="{paint}",
)
"""
            spec = (
                f"Design a {length:.0f}mm 4WD RC rock crawler using cad.sculpt_rc (style='crawler') with twin ladder frame rails, "
                f"lifted solid axle differentials, 4-link suspension struts, tall coilover shocks, front winch bumper with LED lightbar, "
                f"armored cab with roof rack, and 4 oversized {wheel_r*2:.0f}mm mud-terrain beadlock tires. "
                f"Expose parametric variables chassis_length, chassis_width, body_height, wheel_r, and lift_height."
            )
            return CADIntent("rc", "sculpt_rc", "crawler", "4WD RC Rock Crawler", {"length": length}, spec, code)

        if re.search(r"\b(drift|touring|on[\s-]?road)\b", t):
            width = round(length * 0.48, 1)
            height = round(length * 0.27, 1)
            wheel_r = round(length * 0.10, 1)
            code = f"""# Parametric 1/10 RC Drift Chassis (mm)
cad.set_title("RC Drift Car Chassis")

chassis_length = {length:.1f}   # Overall RC drift chassis length (mm)
chassis_width = {width:.1f}    # Widebody stance width (mm)
body_height = {height:.1f}     # Low-slung drift stance height (mm)
wheel_r = {wheel_r:.1f}         # Deep-dish drift wheel radius (mm)
lift_height = 6.5              # Low drift chassis clearance (mm)

cad.sculpt_rc(
    style="drift_car",
    length=chassis_length,
    width=chassis_width,
    height=body_height,
    wheel_r=wheel_r,
    lift=lift_height,
    paint_material="{paint}",
)
"""
            spec = (
                f"Design a {length:.0f}mm 1/10 scale RC drift car chassis using cad.sculpt_rc (style='drift_car') with exposed carbon upper deck, "
                f"anodized brushless motor mount, widebody aero shell, oversized carbon GT wing, and 4 deep-dish drift wheels resting on z=0. "
                f"Expose parametric variables chassis_length, chassis_width, body_height, wheel_r, and lift_height."
            )
            return CADIntent("rc", "sculpt_rc", "drift_car", "RC Drift Car Chassis", {"length": length}, spec, code)

        # Default RC: Desert Racing Buggy
        width = round(length * 0.58, 1)
        height = round(length * 0.34, 1)
        wheel_r = round(length * 0.135, 1)
        code = f"""# Parametric 1/10 Scale RC Desert Racing Buggy (mm)
cad.set_title("1/10 RC Desert Racing Buggy")

chassis_length = {length:.1f}   # Overall RC buggy length (mm)
chassis_width = {width:.1f}    # Wide A-arm track width (mm)
cage_height = {height:.1f}     # Tubular roll-cage peak height (mm)
wheel_r = {wheel_r:.1f}         # Knobby off-road tire radius (mm)
lift_height = 11.5             # Skid-plate ground clearance (mm)

cad.sculpt_rc(
    style="buggy",
    length=chassis_length,
    width=chassis_width,
    height=cage_height,
    wheel_r=wheel_r,
    lift=lift_height,
    paint_material="{paint}",
)
"""
        spec = (
            f"Design a {length:.0f}mm 1/10 scale RC desert racing buggy using cad.sculpt_rc (style='buggy') with carbon chassis pan, "
            f"front and rear slotted shock towers, 4 angled coilover shocks, suspension wishbones, full tubular roll cage, "
            f"brushless motor & battery pack, rear wing, and 4 wide knobby off-road tires grounded on z=0. "
            f"Expose parametric variables chassis_length, chassis_width, cage_height, wheel_r, and lift_height."
        )
        return CADIntent("rc", "sculpt_rc", "buggy", "1/10 RC Desert Racing Buggy", {"length": length}, spec, code)

    # --- DOMAIN 4: DIESEL ENGINES ---
    if re.search(r"\b(diesel|cummins|duramax|powerstroke|turbodiesel|turbo[\s-]?diesel)\b", t):
        length = _extract_mm(t, lo=95.0, hi=210.0, default=145.0, keywords=("length", "long", "block"))
        if re.search(r"\b(v8|v-8|v12|marine|twin\s*turbo|generator)\b", t):
            width = round(length * 0.68, 1)
            height = round(length * 0.64, 1)
            code = f"""# Parametric Heavy-Duty V8 Marine Twin-Turbo Diesel Engine (mm)
cad.set_title("V8 Marine Twin-Turbo Diesel Engine")

block_length = {length:.1f}    # Cast V8 engine block length (mm)
block_width = {width:.1f}     # Twin cylinder bank span (mm)
engine_height = {height:.1f}   # Overall height from sump to turbos (mm)
flywheel_r = 22.0              # Rear starter flywheel radius (mm)

cad.sculpt_diesel_engine(
    style="v8_marine",
    length=block_length,
    width=block_width,
    height=engine_height,
    flywheel_r=flywheel_r,
    paint_material="paint_blue",
)
"""
            spec = (
                f"Design a {length:.0f}mm heavy-duty V8 marine diesel engine using cad.sculpt_diesel_engine (style='v8_marine') with 90-degree V8 cast block, "
                f"deep marine oil sump, dual cylinder heads, twin top-mounted turbochargers, front heat-exchanger intercooler, "
                f"rear starter flywheel, and exhaust risers as a single watertight multi-material assembly. "
                f"Expose parametric variables block_length, block_width, engine_height, and flywheel_r."
            )
            return CADIntent("diesel", "sculpt_diesel_engine", "v8_marine", "V8 Marine Twin-Turbo Diesel Engine", {"length": length}, spec, code)

        # Default Diesel: Inline-6 Turbo Diesel
        width = round(length * 0.50, 1)
        height = round(length * 0.62, 1)
        cyls = _extract_int(t, r"\b(?:inline|i)[-\s]?(\d)\b", 4, 8, 6)
        code = f"""# Parametric Inline-{cyls} Turbo Diesel Engine (mm)
cad.set_title("Inline-{cyls} Turbo Diesel Engine")

block_length = {length:.1f}    # Cast-iron cylinder block length (mm)
block_width = {width:.1f}     # Block + turbocharger width (mm)
engine_height = {height:.1f}   # Overall sump-to-valve-cover height (mm)
cylinders = {cyls}                # Inline cylinder count
flywheel_r = 21.0              # Rear flywheel radius (mm)

cad.sculpt_diesel_engine(
    style="inline6_turbo",
    length=block_length,
    width=block_width,
    height=engine_height,
    cylinders=cylinders,
    flywheel_r=flywheel_r,
    paint_material="paint_red",
)
"""
        spec = (
            f"Design a {length:.0f}mm inline-{cyls} turbo diesel engine using cad.sculpt_diesel_engine (style='inline6_turbo') with ribbed cast oil sump, "
            f"machined cylinder head, {cyls} injector bosses, side exhaust manifold feeding a twin-scroll snail turbocharger with charge pipe, "
            f"rear toothed flywheel, and front serpentine pulleys and cooling fan. "
            f"Expose parametric variables block_length, block_width, engine_height, cylinders, and flywheel_r."
        )
        return CADIntent("diesel", "sculpt_diesel_engine", "inline6_turbo", f"Inline-{cyls} Turbo Diesel Engine", {"length": length}, spec, code)

    # --- DOMAIN 5: GAS ENGINES ---
    if re.search(r"\b(gas\s+engine|gasoline\s+engine|petrol\s+engine|v8\s+(?:engine|supercharged|blower|muscle|hemi)|supercharged\s+.*engine|ohv|4[\s-]?stroke|2[\s-]?stroke|lawn\s*engine|small\s+engine|pull\s*start)\b", t):
        length = _extract_mm(t, lo=85.0, hi=200.0, default=138.0, keywords=("length", "long", "block"))
        if re.search(r"\b(single|1[\s-]?cyl|ohv|4[\s-]?stroke|lawn|small|pull\s*start|honda|predator|mower)\b", t):
            width = round(length * 0.82, 1)
            height = round(length * 0.84, 1)
            code = f"""# Parametric Single-Cylinder 4-Stroke OHV Small Gas Engine (mm)
cad.set_title("4-Stroke OHV Gas Engine")

engine_length = {length:.1f}   # Overall base-to-shaft length (mm)
engine_width = {width:.1f}    # Width across tank & pull starter (mm)
engine_height = {height:.1f}   # Height to top fuel cap (mm)
shaft_r = 6.0                  # Horizontal keyed PTO output shaft radius (mm)

cad.sculpt_gas_engine(
    style="ohv_single",
    length=engine_length,
    width=engine_width,
    height=engine_height,
    shaft_r=shaft_r,
    paint_material="paint_red",
)
"""
            spec = (
                f"Design a {length:.0f}mm single-cylinder 4-stroke OHV small gas engine using cad.sculpt_gas_engine (style='ohv_single') with finned aluminum cylinder barrel, "
                f"slanted OHV valve cover, top-mounted red steel fuel tank with cap, side air cleaner housing, muffler shroud, "
                f"round recoil pull-starter with T-handle, horizontal keyed PTO output shaft, and slotted mounting baseplate. "
                f"Expose parametric variables engine_length, engine_width, engine_height, and shaft_r."
            )
            return CADIntent("gas", "sculpt_gas_engine", "ohv_single", "4-Stroke OHV Gas Engine", {"length": length}, spec, code)

        # Default Gas: V8 Supercharged Muscle Car Engine
        width = round(length * 0.72, 1)
        height = round(length * 0.76, 1)
        paint = _extract_paint(t, "paint_orange")
        code = f"""# Parametric V8 Supercharged Muscle Car Gas Engine (mm)
cad.set_title("V8 Supercharged Gas Engine")

block_length = {length:.1f}    # V8 block length (mm)
block_width = {width:.1f}     # Span across swept exhaust headers (mm)
engine_height = {height:.1f}   # Overall height to chrome blower scoop (mm)
flywheel_r = 20.0              # Rear clutch flywheel radius (mm)

cad.sculpt_gas_engine(
    style="v8_blower",
    length=block_length,
    width=block_width,
    height=engine_height,
    flywheel_r=flywheel_r,
    paint_material="{paint}",
)
"""
        spec = (
            f"Design a {length:.0f}mm V8 supercharged muscle car gas engine using cad.sculpt_gas_engine (style='v8_blower') with 90-degree V-block, "
            f"ribbed oil pan, twin finned aluminum valve covers, towering Roots supercharger blower with chrome triple-butterfly scoop and drive belt, "
            f"swept 4-into-1 chrome exhaust headers on both banks, front pulleys, and rear flywheel. "
            f"Expose parametric variables block_length, block_width, engine_height, and flywheel_r."
        )
        return CADIntent("gas", "sculpt_gas_engine", "v8_blower", "V8 Supercharged Gas Engine", {"length": length}, spec, code)

    # --- DOMAIN 3: ELECTRIC MOTORS ---
    if re.search(r"\b(electric\s+motor|stepper\s+motor|nema[\s-]?\d+|bldc|brushless\s+motor|outrunner|induction\s+motor|ac\s+motor|dc\s+motor|servo\s+motor)\b", t):
        if re.search(r"\b(bldc|brushless|outrunner|drone\s+motor|propeller\s+motor)\b", t):
            diam = _extract_mm(t, lo=20.0, hi=90.0, default=38.0, keywords=("diameter", "diam", "bell", "size"))
            height = round(diam * 0.78, 1)
            code = f"""# Parametric Brushless BLDC Outrunner Electric Motor (mm)
cad.set_title("Brushless BLDC Outrunner Motor")

bell_diameter = {diam:.1f}     # Anodized rotor bell outer diameter (mm)
motor_height = {height:.1f}    # Stator + bell housing height (mm)
shaft_r = 2.5                  # Precision prop-adapter shaft radius (mm)
vent_slots = 8                 # Radial top bell cooling vents

cad.sculpt_electric_motor(
    style="bldc_outrunner",
    diameter=bell_diameter,
    length=motor_height,
    shaft_r=shaft_r,
    fins=vent_slots,
    paint_material="{_extract_paint(t, 'paint_blue')}",
)
"""
            spec = (
                f"Design a {diam:.0f}mm diameter brushless BLDC outrunner electric motor using cad.sculpt_electric_motor (style='bldc_outrunner') "
                f"with slotted anodized bell housing, radial top cooling vents, exposed copper/alloy stator core, machined 4-bolt base mounting flange, "
                f"and precision prop-adapter shaft with spinner nut resting flat on z=0. "
                f"Expose parametric variables bell_diameter, motor_height, shaft_r, and vent_slots."
            )
            return CADIntent("electric_motors", "sculpt_electric_motor", "bldc_outrunner", "Brushless BLDC Outrunner Motor", {"diameter": diam}, spec, code)

        if re.search(r"\b(induction|industrial|tefc|ac\s+motor|cooling\s+fins)\b", t) and not re.search(r"\b(nema|stepper)\b", t):
            length = _extract_mm(t, lo=75.0, hi=190.0, default=125.0, keywords=("length", "long"))
            diam = round(length * 0.56, 1)
            code = f"""# Parametric TEFC Industrial AC Induction Electric Motor (mm)
cad.set_title("TEFC AC Induction Electric Motor")

motor_length = {length:.1f}    # Stator barrel + fan cowl length (mm)
motor_diameter = {diam:.1f}   # Finned stator outer diameter (mm)
shaft_r = 7.0                  # Keyed steel output shaft radius (mm)
cooling_fins = 16              # Radial cast cooling fin count

cad.sculpt_electric_motor(
    style="ac_induction",
    diameter=motor_diameter,
    length=motor_length,
    shaft_r=shaft_r,
    fins=cooling_fins,
    paint_material="{_extract_paint(t, 'paint_blue')}",
)
"""
            spec = (
                f"Design a {length:.0f}mm TEFC industrial AC induction electric motor using cad.sculpt_electric_motor (style='ac_induction') "
                f"with 16 radial cooling fins around the stator barrel, slotted cast mounting feet resting on z=0, top terminal junction box, "
                f"rear cooling fan cowl, and keyed steel output shaft. "
                f"Expose parametric variables motor_length, motor_diameter, shaft_r, and cooling_fins."
            )
            return CADIntent("electric_motors", "sculpt_electric_motor", "ac_induction", "TEFC AC Induction Electric Motor", {"length": length}, spec, code)

        # Default Electric Motor: NEMA Stepper Motor (NEMA 14 / 17 / 23)
        nema = _extract_int(t, r"\bnema[\s-]?(\d{2})\b", 14, 34, 17)
        flange = 56.4 if nema >= 23 else (35.2 if nema <= 14 else 42.3)
        body_len = _extract_mm(t, lo=26.0, hi=90.0, default=(54.0 if nema >= 23 else 42.0), keywords=("length", "body", "long"))
        shaft_r = 3.175 if nema >= 23 else 2.5
        code = f"""# Parametric NEMA {nema} Stepper Electric Motor (mm)
cad.set_title("NEMA {nema} Stepper Electric Motor")

flange_size = {flange:.1f}      # Standard NEMA {nema} faceplate width (mm)
body_length = {body_len:.1f}    # Laminated stator stack length (mm)
shaft_r = {shaft_r:.2f}          # Precision D-cut stainless output shaft radius (mm)
shaft_length = 22.0            # Output shaft projection (mm)

cad.sculpt_electric_motor(
    style="nema_stepper",
    diameter=flange_size,
    length=body_length,
    shaft_r=shaft_r,
    shaft_len=shaft_length,
    paint_material="paint_black",
)
"""
        spec = (
            f"Design a standard NEMA {nema} ({flange:.1f}x{flange:.1f}mm) stepper electric motor using cad.sculpt_electric_motor (style='nema_stepper') "
            f"with {body_len:.0f}mm laminated stator stack, brushed alloy front and rear endbells, 4 corner mounting holes, precision pilot boss ring, "
            f"22mm D-cut steel output shaft, and rear JST connector housing. "
            f"Expose parametric variables flange_size, body_length, shaft_r, and shaft_length."
        )
        return CADIntent("electric_motors", "sculpt_electric_motor", "nema_stepper", f"NEMA {nema} Stepper Electric Motor", {"length": body_len}, spec, code)

    # --- DOMAIN 2: TOOLS ---
    if re.search(r"\b(wrench|spanner|power\s+drill|cordless\s+drill|impact\s+driver|hammer|mallet|screwdriver|bench\s+vise|vise)\b", t):
        if re.search(r"\b(drill|impact\s+driver)\b", t):
            length = _extract_mm(t, lo=110.0, hi=220.0, default=165.0, keywords=("length", "long"))
            paint = _extract_paint(t, "paint_emerald")
            code = f"""# Parametric Cordless Power Drill (mm)
cad.set_title("Cordless Power Drill")

drill_length = {length:.1f}    # Overall housing + chuck length (mm)
drill_height = 148.0           # Overall height from battery pack to top barrel (mm)
chuck_r = 14.5                 # 3-jaw keyless metallic chuck radius (mm)
bit_length = 34.0              # Hex drill bit projection (mm)

cad.sculpt_tool(
    style="drill",
    length=drill_length,
    height=drill_height,
    size=chuck_r,
    bit_len=bit_length,
    paint_material="{paint}",
)
"""
            spec = (
                f"Design a {length:.0f}mm cordless electric power drill using cad.sculpt_tool (style='drill') with ergonomic rubber-overmolded pistol grip, "
                f"slide-on lithium battery pack resting flat on z=0, ribbed cooling-vent motor barrel, 3-jaw keyless metallic chuck with hex drill bit, "
                f"trigger, and LED work light. Expose parametric variables drill_length, drill_height, chuck_r, and bit_length."
            )
            return CADIntent("tools", "sculpt_tool", "drill", "Cordless Power Drill", {"length": length}, spec, code)

        if re.search(r"\b(hammer|mallet)\b", t):
            length = _extract_mm(t, lo=120.0, hi=240.0, default=185.0, keywords=("length", "long"))
            code = f"""# Parametric Forged Claw Hammer (mm)
cad.set_title("Forged Steel Claw Hammer")

handle_length = {length:.1f}   # Overall hammer length (mm)
head_width = 76.0              # Forged steel head span (mm)
face_radius = 11.5             # Chamfered striking face radius (mm)

cad.sculpt_tool(
    style="hammer",
    length=handle_length,
    size=head_width,
    bit_len=face_radius,
    paint_material="{_extract_paint(t, 'paint_blue')}",
)
"""
            spec = (
                f"Design a {length:.0f}mm forged claw hammer using cad.sculpt_tool (style='hammer') with contoured ergonomic rubber grip handle, "
                f"machined chrome-steel head, chamfered circular striking face, and curved split nail-pulling claw resting cleanly on z=0. "
                f"Expose parametric variables handle_length, head_width, and face_radius."
            )
            return CADIntent("tools", "sculpt_tool", "hammer", "Forged Steel Claw Hammer", {"length": length}, spec, code)

        if re.search(r"\b(screwdriver)\b", t):
            length = _extract_mm(t, lo=110.0, hi=230.0, default=165.0, keywords=("length", "long"))
            code = f"""# Parametric Fluted Precision Screwdriver (mm)
cad.set_title("Fluted Precision Screwdriver")

total_length = {length:.1f}    # Overall screwdriver length (mm)
handle_radius = 12.5           # Ergonomic fluted grip radius (mm)
shank_radius = 3.2             # Chrome-vanadium steel shaft radius (mm)

cad.sculpt_tool(
    style="screwdriver",
    length=total_length,
    size=handle_radius,
    bit_len=shank_radius,
    paint_material="{_extract_paint(t, 'paint_red')}",
)
"""
            spec = (
                f"Design a {length:.0f}mm precision screwdriver using cad.sculpt_tool (style='screwdriver') with fluted ergonomic grip handle, "
                f"hex bolster, chrome-vanadium cylindrical shank, and tapered flathead tip. "
                f"Expose parametric variables total_length, handle_radius, and shank_radius."
            )
            return CADIntent("tools", "sculpt_tool", "screwdriver", "Fluted Precision Screwdriver", {"length": length}, spec, code)

        # Default Tool: Combination Open-End / Box Wrench
        jaw_mm = _extract_mm(t, lo=8.0, hi=28.0, default=14.0, keywords=("size", "jaw", "open", "box"))
        length = _extract_mm(t, lo=100.0, hi=220.0, default=round(max(125.0, jaw_mm * 10.5), 1), keywords=("length", "long"))
        code = f"""# Parametric {jaw_mm:.0f}mm Forged Combination Open-End Box Wrench (mm)
cad.set_title("{jaw_mm:.0f}mm Combination Wrench")

wrench_length = {length:.1f}   # Overall wrench length (mm)
jaw_size = {jaw_mm:.1f}        # Metric hex nut opening width (mm)
beam_thickness = 6.5           # Forged I-beam shank thickness (mm)

cad.sculpt_tool(
    style="wrench",
    length=wrench_length,
    size=jaw_size,
    height=beam_thickness,
    paint_material="chrome",
)
"""
        spec = (
            f"Design a {jaw_mm:.0f}mm forged chrome-vanadium combination wrench ({length:.0f}mm long) using cad.sculpt_tool (style='wrench') "
            f"with recessed I-beam shaft, 15-degree angled precision U-jaw open end, and 12-point ring box end resting flat on z=0. "
            f"Expose parametric variables wrench_length, jaw_size, and beam_thickness."
        )
        return CADIntent("tools", "sculpt_tool", "wrench", f"{jaw_mm:.0f}mm Combination Wrench", {"size": jaw_mm, "length": length}, spec, code)

    # --- DOMAIN 1: VEHICLES (Trains, Aircraft, Cars/Hypercars) ---
    if re.search(r"\b(train|locomotive|railroad|railway|bullet\s+train|shinkansen|freight\s+train|steam\s+engine|subway)\b", t):
        st = "bullet" if re.search(r"\b(bullet|high[\s-]?speed|shinkansen|maglev|futuristic)\b", t) else (
            "diesel" if re.search(r"\b(diesel|freight|electric\s+locomotive)\b", t) else "steam"
        )
        loco_len = _extract_mm(t, lo=80.0, hi=165.0, default=110.0, keywords=("loco", "locomotive", "length", "long"))
        cars = _extract_int(t, r"\b(\d)\s*(?:passenger|coach|car|wagon|carriage)", 0, 2, 1)
        if re.search(r"\btwo\s+(?:passenger|coach|car|wagon|carriage)", t):
            cars = 2
        paint = _extract_paint(t, "paint_red" if st != "bullet" else "paint_silver")
        title = {"steam": "Steam Locomotive & Passenger Train", "diesel": "Diesel-Electric Locomotive Train", "bullet": "High-Speed Bullet Train"}[st]
        code = f"""# Parametric {title} (mm)
cad.set_title("{title}")

loco_length = {loco_len:.1f}   # Locomotive body length (mm)
train_width = 34.0             # Rail car width (mm)
train_height = 44.0            # Overall height to roof/smokestack (mm)
cars = {cars}                       # Coupled passenger coaches (0-2)
car_length = 82.0              # Passenger coach length (mm)
wheel_r = 6.5                  # Flanged steel rail wheel radius (mm)

cad.sculpt_train(
    style="{st}",
    loco_length=loco_length,
    width=train_width,
    height=train_height,
    cars=cars,
    car_length=car_length,
    wheel_r=wheel_r,
    paint_material="{paint}",
)
"""
        spec = (
            f"Design a {loco_len:.0f}mm {st} locomotive train with {cars} coupled passenger coach(es) using cad.sculpt_train (style='{st}') "
            f"with flanged steel rail wheels resting on z=0, recessed dark glass side windows, arched roofs, glowing headlamp, and solid drawbar couplers. "
            f"Expose parametric variables loco_length, train_width, train_height, cars, car_length, and wheel_r."
        )
        return CADIntent("vehicles", "sculpt_train", st, title, {"loco_length": loco_len, "cars": cars}, spec, code)

    if re.search(r"\b(fighter\s+jet|stealth\s+jet|aircraft|airplane|aeroplane|spaceship|starfighter|airliner|jet\s+plane)\b", t):
        st = "spaceship" if re.search(r"\b(spaceship|starfighter|spacecraft)\b", t) else (
            "airliner" if re.search(r"\b(airliner|commercial|boeing|airbus)\b", t) else "stealth_jet"
        )
        length = _extract_mm(t, lo=100.0, hi=220.0, default=165.0, keywords=("length", "long"))
        wingspan = round(length * 0.74, 1)
        code = f"""# Parametric {st.replace('_', ' ').title()} (mm)
cad.set_title("{st.replace('_', ' ').title()}")

jet_length = {length:.1f}      # Fuselage length (mm)
wingspan = {wingspan:.1f}      # Swept delta wingspan (mm)
jet_height = 34.0              # Overall fuselage & tail height (mm)

cad.sculpt_aircraft(
    style="{st}",
    length=jet_length,
    wingspan=wingspan,
    height=jet_height,
    paint_material="{_extract_paint(t, 'carbon')}",
)
"""
        spec = (
            f"Design a {length:.0f}mm {st.replace('_', ' ')} using cad.sculpt_aircraft (style='{st}') with lofted fuselage, "
            f"swept delta wings ({wingspan:.0f}mm wingspan), twin canted vertical stabilizers, bubble tinted glass cockpit canopy, "
            f"glowing twin exhaust nozzles, and integrated display stand resting flat on z=0. "
            f"Expose parametric variables jet_length, wingspan, and jet_height."
        )
        return CADIntent("vehicles", "sculpt_aircraft", st, st.replace("_", " ").title(), {"length": length}, spec, code)

    if re.search(
        r"\b(roadster|tesla|hypercar|supercar|sports\s+car|cyberpunk\s+car|concept\s+car|race\s*car|hovercar|flying\s+car|"
        r"cybertruck|f1\s+car|formula\s+car|model\s+car|toy\s+car|coupe|convertible|ferrari|porsche|lamborghini|corvette|"
        r"mclaren|bugatti|mustang|camaro|muscle\s+car|ev\s+car|electric\s+car)\b",
        t,
    ):
        hover = bool(re.search(r"\b(hover|flying|anti[\s-]?grav)\b", t))
        is_roadster = bool(
            re.search(r"\b(roadster|tesla|convertible|porsche|ferrari|corvette|gt\s+coupe|electric\s+car|ev\s+car)\b", t)
            and not re.search(r"\b(cybertruck|suv|truck|formula|f1|wing)\b", t)
        )
        st = "hovercar" if hover else (
            "cyber_suv" if re.search(r"\b(cybertruck|suv|truck|armored)\b", t) else (
                "formula" if re.search(r"\b(formula|f1|lmp|indy)\b", t) else (
                    "roadster" if is_roadster else (
                        "sports" if re.search(r"\b(classic|vintage|toy\s+car|mustang|camaro|muscle\s+car)\b", t) else "hypercar"
                    )
                )
            )
        )
        default_len = 180.0 if st == "roadster" else 160.0
        length = _extract_mm(t, lo=110.0, hi=220.0, default=default_len, keywords=("length", "long"))
        width = round(length * (0.455 if st == "roadster" else 0.45), 1)
        height = round(length * (0.31 if st == "cyber_suv" else 0.245 if st == "roadster" else 0.25), 1)
        spokes = _extract_int(t, r"\b(\d{1,2})[\s-]?spoke", 5, 10, 10 if st == "roadster" else 7)
        paint = _extract_paint(t, "paint_red" if "tesla" in t or "ferrari" in t else "paint")
        if st == "roadster":
            title = "Tesla Roadster Replica" if "tesla" in t else f"{length:.0f}mm Exotic Roadster"
            wing_st = "none"
            hl_st = "twin"
            dorsal_flag = False
            intakes_flag = False
        else:
            title = f"{length:.0f}mm Futuristic {st.replace('_', ' ').title()}"
            wing_st = "swan_neck"
            hl_st = "bar"
            dorsal_flag = True
            intakes_flag = True

        code = f"""# Parametric {title} (mm)
cad.set_title("{title}")

car_length = {length:.1f}      # Overall aerodynamic length (mm)
car_width = {width:.1f}       # Muscular fender stance width (mm)
car_height = {height:.1f}      # Sleek low-slung roof height (mm)
ride_height = 5.4              # Ground clearance under lower diffuser (mm)
wheel_r = 13.8                 # Low-profile performance wheel radius (mm)
wing_height = 6.5              # Optional rear aero wing height (mm)
diffuser_fins = 4              # Carbon rear diffuser aero strakes
spokes = {spokes}                    # Concave alloy turbine wheel spokes

cad.sculpt_vehicle(
    style="{st}",
    length=car_length,
    width=car_width,
    height=car_height,
    ride_height=ride_height,
    wheel_r=wheel_r,
    wheel_w=10.8,
    spokes=spokes,
    wing_style="{wing_st}",
    wing_height=wing_height,
    dorsal_fin={dorsal_flag},
    diffuser_fins=diffuser_fins,
    side_intakes={intakes_flag},
    headlight_style="{hl_st}",
    taillight_style="bar",
    hover_pods={hover},
    paint_material="{paint}",
)
"""
        if st == "roadster":
            spec = (
                f"Design a sleek {length:.0f}mm wingless {title} using cad.sculpt_vehicle (style='roadster') with unbroken sculpted "
                f"muscular front & rear fender arches, continuous raked panoramic glass windshield and targa fastback canopy, flush A-pillar "
                f"mirrors, sharp swept twin LED headlight blades, full-width crimson LED taillight bar, tucked carbon rear diffuser, "
                f"and {spokes}-spoke concave alloy turbine wheels with visible metallic brake rotors. "
                f"Expose parametric variables car_length, car_width, car_height, ride_height, wheel_r, diffuser_fins, and spokes."
            )
        else:
            spec = (
                f"Design a {length:.0f}mm futuristic {st.replace('_', ' ')} using cad.sculpt_vehicle (style='{st}') with Catmull-Rom lofted wedge fenders, "
                f"wrap-around tinted jet-fighter glass canopy, satin carbon front splitter, side intakes, multi-fin rear diffuser, swan-neck GT wing, "
                f"dorsal shark fin, full-width glowing LED bars, and {'anti-gravity hover pods' if hover else f'{spokes}-spoke deep-dish alloy wheels'}. "
                f"Expose parametric variables car_length, car_width, car_height, ride_height, wheel_r, wing_height, diffuser_fins, and spokes."
            )
        return CADIntent("vehicles", "sculpt_vehicle", st, title, {"length": length, "spokes": spokes}, spec, code)

    return None


def fast_enhance_prompt(
    prompt: str,
    *,
    design_mode: str = "3d_solid",
    existing_code: str = "",
) -> dict[str, Any] | None:
    """Sub-millisecond CAD Prompt Architect for recognized engineering & vehicle domains."""
    if existing_code.strip() or design_mode == "2d_drawing":
        return None
    intent = classify_cad_intent(prompt)
    if not intent:
        return None
    spec = intent.enhanced_spec
    if design_mode == "3d_print":
        spec += " Ensure flat bottom resting cleanly on z=0 with >=2.2mm printable walls fitting within a 256mm 3D printer bed."
    return {
        "enhanced_prompt": spec,
        "original_prompt": prompt.strip(),
        "model_used": f"fast-cad-architect ({intent.domain})",
        "elapsed_ms": 0.2,
    }


def fast_compile_cad_script(
    prompt: str,
    *,
    design_mode: str = "3d_solid",
    existing_code: str = "",
) -> CADIntent | None:
    """Sub-millisecond parametric CAD script compiler for recognized engineering & vehicle domains."""
    if existing_code.strip() or design_mode == "2d_drawing":
        return None
    return classify_cad_intent(prompt)
