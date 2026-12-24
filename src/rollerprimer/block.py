"""The roller block: one template, used to write the G-code, to check it, and to run it on the bench."""
import re

CHANGE = re.compile(r"^; Change Tool(\d) -> Tool(\d) \(layer (-?\d+)\)")
UNRETRACT = re.compile(r"^G1 E(\d+(?:\.\d+)?) F1800$")
RETRACT = re.compile(r"^G1 E-(\d*\.?\d+) F\d+(?:\.\d+)?$")
# Marks name the design decisions behind each change, so a file can be compared line by line with its slice.
IDS = "D-07 D-51 D-09 D-10 D-12 D-16 D-21 D-23 D-24 D-30 D-31 D-48 D-49 D-56 D-59 D-63"
FAN = "M106 S255"                              # part fan of the tool on the carriage; the slicer sets its own again after the block
FAN_SET = re.compile(r"^(?:M106 S\d+(?:\.\d+)?|M107)\s*(?:;|$)")
WIPE = "ROUGHLY_CLEAN_NOZZLE_WITH_DISCARD"      # stock macro: to the purge point, cut, brush, discard
TO_PURGE = "MOVE_TO_DISCARD_FILAMENT_POSITION"
TO_IDLE = "MOVE_TO_XY_IDLE_POSITION_EXTRUDER"
PURGE = "INNER_PREEXTRUDE_FILAMENT"             # stock macro: purge at the purge point, retract, clean, idle position
PURGE_MM, PURGE_KEPT, PURGE_S = 20, "0.5", 12.0  # what it pushes out, what it leaves retracted, about how long it takes


STAMP = "ROLLERPRIMER"                         # name of the header block of a finished file
STARTUP_CHANGE = {"SET_PRINT_AUTO_BED_LEVELING ENABLE=1": "SET_PRINT_AUTO_BED_LEVELING ENABLE=0",
                  "SET_TIME_LAPSE_CAMERA ENABLE=1": "SET_TIME_LAPSE_CAMERA ENABLE=0"}
STARTUP_REMOVE = ("TIMELAPSE_START", "TIMELAPSE_TAKE_FRAME", "TIMELAPSE_STOP")
STARTUP_REMOVE_PREFIX = ("SM_PRINT_FLOW_CALIBRATE ", "BED_MESH_CALIBRATE ")


def startup(line):
    if line in STARTUP_CHANGE:
        return f"{STARTUP_CHANGE[line]} ; D-25 was: {line}"
    if line in STARTUP_REMOVE or line.startswith(STARTUP_REMOVE_PREFIX):
        return f"; D-25 removed: {line}"
    return line


def pause(s):
    return [f"G4 P{s * 1000:.0f}"] if s > 0 else []


def approach(p, wait):
    """To the purge point, next to the roller. The wait for the temperature is here, never after the wipe (D-56): a clean
    nozzle that hangs still while hot grows a strand."""
    return [WIPE] * p["wipes_before"] + [TO_PURGE, wait]


def onto(p, pos):
    return ["G91", f"G1 Y{pos[1]:g} F{p['station_f']:g}", f"G1 X{pos[0]:g} F{p['station_f']:g}"]


def off(p, pos):
    """From the roller back to the purge point."""
    return [f"G1 X{0 - pos[0]:g} F{p['station_f']:g}", f"G1 Y{0 - pos[1]:g} F{p['station_f']:g}", "G90"]


def leave(p, pos):
    """Off the roller, wipe, and the stock way out."""
    out = off(p, pos) + pause(p["pause_wipe_s"])
    out += [WIPE] * p["wipes_after_push"]
    out += pause(p["pause_exit_s"])
    return out + [TO_IDLE, "G90"]


def retract(p):
    """Right after the push, still on the roller (D-63). It stays retracted through the wipe and the way to the part: a full nozzle
    under pressure oozes there. at_part puts it back."""
    return [f"G1 E-{p['retract_mm']:g} F1800"] if p["retract_mm"] > 0 else []


def at_part(p):
    """The refill at the part, in place of the slicer's own; None without a retract."""
    return f"G1 E{p['retract_mm']:g} F1800" if p["retract_mm"] > 0 else None


def body(p, pos, push, refill, wait, purge=None):
    """The commands. refill = the slicer's unretract moved here, as written ("10"); wait = the slicer's M109 moved here.
    purge = temperature on a tool's first use: a purge of our own, because the printer may skip its own and nobody knows how
    much filament is retracted (D-57); refill is then what that purge leaves retracted. Refill and push run on the roller.
    The part fan runs at full speed from the pick-up to the end of the wipe (D-59): soft filament at the nozzle is not wiped off."""
    first = [FAN] + ([f"{PURGE} TEMP={purge:g}", FAN] if purge else [])        # D-59; the purge macro switches the fan off
    fill = [f"G1 E{refill} F{p['refill_f']:g}"]
    return first + approach(p, wait) + onto(p, pos) + fill + [f"G1 E{push:g} F{p['push_f']:g}"] + pause(p["hold_s"]) + retract(p) + leave(p, pos)


def template(n, p, pos, push, refill, custom, wait, purge=None):
    """custom = process settings that differ from the defaults (D-44)."""
    ids = IDS + (" D-57" if purge else "") + (" D-44" if custom else "")
    return [f"; >>> {ids} ROLLER_{n}"] + body(p, pos, push, refill, wait, purge) + [f"; <<< ROLLER_{n}"]


def before_pickup(n, tool):
    """Right before the T command of change n: part fan on while the tool is picked up (D-60). The fan is on the carriage and
    runs from the output of the mounted tool. T switches that output off, and gives the new tool the speed set before it (M106)
    only once it is out of the dock. So the new tool's own output is set as well, by name; T0's has no name."""
    own = [f"SET_FAN_SPEED FAN=e{tool}_fan SPEED=1"] if tool else []
    return [f"; >>> D-60 FAN_{n}"] + own + [FAN, f"; <<< FAN_{n}"]


def travel_retract(lines, c):
    """Index of the slicer's retract between tool change c and the way to the part (a tool's first use has one), or None."""
    for i in range(c["end"] + 1, c["stop"]):
        if RETRACT.match(lines[i]):
            return i
        if re.match(r"^G[01] .*[XY]", lines[i]):
            return None


def waits(lines, c):
    """Index of the slicer's wait for the temperature between tool change c and the way to the part, or None."""
    for i in range(c["end"] + 1, c["stop"]):
        if re.match(rf"^M109 S\d+(?:\.\d+)?(?: T{c['tool']})?\s*(?:;|$)", lines[i]):
            return i
        if re.match(r"^G[01] .*[XY]", lines[i]):
            return None


def fan_set(lines, c):
    """True if the slicer sets the part fan again between tool change c and the way to the part."""
    for i in range(c["end"] + 1, c["stop"]):
        if FAN_SET.match(lines[i]):
            return True
        if re.match(r"^G[01] .*[XY]", lines[i]):
            return False
    return False


def changes(lines):
    """Tool changes A -> B, in file order. t = index of the T command; end = index of the G90 that closes the slicer's tool-change code, None if
    the expected shape is not found; temp = the nozzle temperature last set for the new tool."""
    hdr = [i for i, l in enumerate(lines) if CHANGE.match(l)]
    first_t = next((l for l in lines if re.fullmatch(r"T\d", l)), None)
    used = {int(first_t[1])} if first_t else set()
    out = []
    for k, h in enumerate(hdr):
        a, b, layer = CHANGE.match(lines[h]).groups()
        if a == b:
            continue
        stop = hdr[k + 1] if k + 1 < len(hdr) else len(lines)
        t = next((i for i in range(h, stop) if lines[i] == f"T{b}"), None)
        end = None
        if t is not None:
            j = t + 1
            if j < stop and lines[j].startswith("SET_VELOCITY_LIMIT ACCEL=3000"):
                j += 1
            if j < stop and lines[j].startswith("SM_PRINT_PREEXTRUDE_FILAMENT"):
                j += 1
            if j < stop and lines[j] == "G90":
                end = j
        out.append(dict(n=len(out) + 1, header=h, tool=int(b), layer=int(layer), t=t, end=end, stop=stop,
                        first_use=int(b) not in used, temp=None))
        used.add(int(b))
    # temperature per tool, following the file
    temps, active, by_end = {}, None, {c["end"]: c for c in out if c["end"] is not None}
    for i, l in enumerate(lines):
        if re.fullmatch(r"T\d", l):
            active = int(l[1])
        elif l.startswith(("M104 ", "M109 ")):
            code = l.split(";", 1)[0]
            s, t = re.search(r"\bS(\d+(?:\.\d+)?)", code), re.search(r"\bT(\d)", code)
            tool = int(t[1]) if t else active
            if s and tool is not None:
                temps[tool] = float(s[1])
        if i in by_end:
            c = by_end[i]
            nxt = next((re.match(rf"M109 S(\d+)(?: T{c['tool']})?\b", lines[j]) for j in range(i + 1, min(i + 12, len(lines)))
                        if lines[j].startswith("M109 ")), None)
            c["temp"] = float(nxt[1]) if nxt else temps.get(c["tool"])
    return out
