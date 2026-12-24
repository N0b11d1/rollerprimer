"""The roller block: one template, used to write the G-code, to check it, and to run it on the bench."""
import re

CHANGE = re.compile(r"^; Change Tool(\d) -> Tool(\d) \(layer (-?\d+)\)")
UNRETRACT = re.compile(r"^G1 E(\d+(?:\.\d+)?) F1800$")
# Marks name the design decisions behind each change, so a file can be compared line by line with its slice.
IDS = "D-07 D-51 D-09 D-10 D-12 D-16 D-21 D-23 D-24 D-30 D-31 D-48 D-49"
WIPE = "ROUGHLY_CLEAN_NOZZLE_WITH_DISCARD"      # stock macro: to the purge point, cut, brush, discard
TO_PURGE = "MOVE_TO_DISCARD_FILAMENT_POSITION"
TO_IDLE = "MOVE_TO_XY_IDLE_POSITION_EXTRUDER"


def pause(s):
    return [f"G4 P{s * 1000:.0f}"] if s > 0 else []


def approach(p):
    """To the purge point, next to the roller."""
    return [WIPE] * p["wipes_before"] + [TO_PURGE]


def onto(p, pos):
    return ["G91", f"G1 Y{pos[1]:g} F{p['station_f']:g}", f"G1 X{pos[0]:g} F{p['station_f']:g}"]


def leave(p, pos):
    """Off the roller, wipe, and the stock way out."""
    out = [f"G1 X{0 - pos[0]:g} F{p['station_f']:g}", f"G1 Y{0 - pos[1]:g} F{p['station_f']:g}", "G90"]
    out += pause(p["pause_wipe_s"])
    r = p["wipe_retract_mm"]
    out += [f"G1 E-{r:g} F{p['wipe_retract_f']:g}"] if r > 0 else []
    out += [WIPE] * p["wipes_after_push"]
    out += pause(p["pause_exit_s"])
    out += [f"G1 E{r:g} F{p['wipe_retract_f']:g}"] if r > 0 else []
    return out + [TO_IDLE, "G90"]


def body(p, pos, push, refill):
    """The commands. refill = the slicer's unretract moved here, as written ("10"), or None on a tool's first use, when
    the stock purge has just filled the nozzle. Refill and push both run on the roller: nothing comes out in free air."""
    fill = [f"G1 E{refill} F{p['refill_f']:g}"] if refill else []
    return approach(p) + onto(p, pos) + fill + [f"G1 E{push:g} F{p['push_f']:g}"] + pause(p["hold_s"]) + leave(p, pos)


def template(n, p, pos, push, refill, custom):
    """custom = process settings that differ from the defaults (D-44)."""
    return [f"; >>> {IDS + (' D-44' if custom else '')} ROLLER_{n}"] + body(p, pos, push, refill) + [f"; <<< ROLLER_{n}"]


def changes(lines):
    """Tool changes A -> B, in file order. end = index of the G90 that closes the slicer's tool-change code, None if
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
        out.append(dict(n=len(out) + 1, header=h, tool=int(b), layer=int(layer), end=end, stop=stop,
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
