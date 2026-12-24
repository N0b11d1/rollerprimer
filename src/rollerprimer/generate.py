"""Slice in, slice with roller blocks out. Pure functions: no printer, no slicer, no files."""
import json

from . import block, checker, figures, params
from .store import filament_name
from .version import VERSION

STARTUP_CHANGE = {"SET_PRINT_AUTO_BED_LEVELING ENABLE=1": "SET_PRINT_AUTO_BED_LEVELING ENABLE=0",
                  "SET_TIME_LAPSE_CAMERA ENABLE=1": "SET_TIME_LAPSE_CAMERA ENABLE=0"}
STARTUP_REMOVE = ("TIMELAPSE_START", "TIMELAPSE_TAKE_FRAME", "TIMELAPSE_STOP")
STARTUP_REMOVE_PREFIX = ("SM_PRINT_FLOW_CALIBRATE ", "BED_MESH_CALIBRATE ")
STAMP = "ROLLERPRIMER"


class Refused(Exception):
    """The file is left as the slicer wrote it; the message is for the user."""


def startup(line):
    if line in STARTUP_CHANGE:
        return f"{STARTUP_CHANGE[line]} ; D-25 was: {line}"
    if line in STARTUP_REMOVE or line.startswith(STARTUP_REMOVE_PREFIX):
        return f"; D-25 removed: {line}"
    return line


def filaments(lines):
    v = figures.key(lines, "filament_settings_id") or ""
    return [filament_name(x.strip().strip('"')) for x in v.split(";")] if v else []


def done_already(lines):
    return any(l.startswith("; >>> ") and l.rstrip().endswith(" " + STAMP) for l in lines)


def build(lines, store, process=None):
    """Returns (new lines, report). Raises Refused. report["notes"] = things the user should know."""
    p = store.params(process)
    err, warn = params.check(p)
    if err:
        raise Refused("the RollerPrimer settings cannot be used: " + "; ".join(f"{params.BY_KEY[k]['label']}: {m}" for k, m in err))
    if (figures.key(lines, "printer_model") or "").strip() != "Snapmaker U1":
        raise Refused("this file is not sliced for the Snapmaker U1")
    if any(l.startswith(("; >>> ", "; <<< ")) or " was: " in l and l.count("D-") for l in lines):
        raise Refused("the file already carries roller marks from another tool")
    if any(l.startswith("; WIPE_TOWER_START") for l in lines) or figures.key(lines, "enable_prime_tower") == "1":
        raise Refused("the prime tower is on: turn it off under Multimaterial, or remove RollerPrimer under Others, and slice again")
    if figures.key(lines, "print_sequence") == "by object":
        raise Refused("printing by object is not supported: the way to the roller could cross a finished part")
    ch = block.changes(lines)
    tools_used = {l for l in lines if len(l) == 2 and l[0] == "T" and l[1].isdigit()}
    odd = sorted(tools_used - {"T0", "T1", "T2", "T3"} | {f"T{c['tool']}" for c in ch if c["tool"] > 3})
    if odd:
        raise Refused(f"the file uses {', '.join(odd)}: the U1 has T0 to T3")
    if not ch:
        if len(tools_used) > 1:
            raise Refused("tool changes without the U1's own tool-change code: is this the standard U1 profile?")
        return list(lines), dict(blocks=[], notes=["one tool only: nothing to prime"], figures=None)
    names = filaments(lines)
    custom = any(p[k] != params.DEFAULTS[k] for k in params.BLOCK_KEYS if k not in ("skip_startup", "uncalibrated"))
    insert, moved, blocks, notes = {}, set(), [], [m for _, m in warn]
    for c in ch:
        where = lines[c["header"]][2:].strip()
        if c["end"] is None:
            raise Refused(f"{where}: the end of the tool-change code was not found")
        refill, at = None, None
        if not c["first_use"]:
            at = next((i for i in range(c["end"] + 1, c["stop"]) if block.UNRETRACT.match(lines[i])), None)
            if at is None or block.UNRETRACT.match(lines[at]).group(1) != "10":
                raise Refused(f"{where}: the slicer's 10 mm refill was not found (found: {lines[at] if at is not None else 'none'})")
            refill = "10"
            moved.add(at)
        fil = names[c["tool"]] if c["tool"] < len(names) else "?"
        if c["temp"] is None:
            mm, why = None, "nozzle temperature not found in the file"
        else:
            mm, why = store.length(c["tool"], fil, c["temp"], p)
        if mm is None:
            if p["uncalibrated"] == "stop":
                raise Refused(f"T{c['tool']} with {fil}: {why}. Run the calibration, or allow the uncalibrated length")
            mm = p["start_push_mm"]
            note = f"T{c['tool']} with {fil}: {why}; {mm:g} mm used"
            if note not in notes:
                notes.append(note)
        pos = store.position(c["tool"])
        insert[c["end"]] = block.template(c["n"], p, pos, mm, refill, custom)
        blocks.append(dict(n=c["n"], at=c["end"], tool=c["tool"], layer=c["layer"], mm=mm, seconds=params.seconds(p, mm),
                           refill=refill, pos=pos, custom=custom, temp=c["temp"]))
    new_fig, fig, fwarn = figures.updates(lines, blocks)
    out, first = [], ch[0]["header"]
    for i, l in enumerate(lines):
        if i in moved:
            out.append(f"; D-48 removed: {l}")
        elif i in new_fig:
            out.append(new_fig[i])
        elif p["skip_startup"] and (i < first or l.startswith("TIMELAPSE_")):
            out.append(startup(l))
        else:
            out.append(l)
        out += insert.get(i, [])
    stamp = [f"; >>> D-33 D-44 {STAMP}", f"; RollerPrimer {VERSION}",
             f"; changed from default: {json.dumps(params.changed(p, params.BLOCK_KEYS), sort_keys=True)}",
             "; push: " + ", ".join(sorted({f"T{b['tool']} {b['mm']:g} mm at {b['temp'] or 0:g} C" for b in blocks})),
             f"; <<< {STAMP}"]
    tail = 1 if out and out[-1] == "" else 0
    out = out[:len(out) - tail] + stamp + out[len(out) - tail:]
    problems = checker.verify(out, lines, p, blocks, new_fig, store.d.get("park"))
    if problems:
        raise Refused("the finished file failed its own check, so nothing was changed: " + "; ".join(problems[:4]))
    return out, dict(blocks=blocks, notes=notes + fwarn, figures=fig)

