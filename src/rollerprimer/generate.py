"""Slice in, slice with roller blocks out. Pure functions: no printer, no slicer, no files."""
import json

from . import block, checker, figures, params
from .store import filament_name
from .version import VERSION

STAMP = block.STAMP


class Refused(Exception):
    """The file is left as the slicer wrote it; the message is for the user."""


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
    insert, before, part, drop, waits, blocks, notes = {}, {}, {}, set(), set(), [], [m for _, m in warn]
    for c in ch:
        where = lines[c["header"]][2:].strip()
        if c["end"] is None:
            raise Refused(f"{where}: the end of the tool-change code was not found")
        if c["temp"] is None:
            raise Refused(f"{where}: the nozzle temperature was not found")
        if not block.fan_set(lines, c):
            raise Refused(f"{where}: the slicer does not set the part fan after the tool change")
        w = block.waits(lines, c)
        wait = lines[w].split(";", 1)[0].strip() if w is not None else f"M109 S{c['temp']:g} T{c['tool']}"
        if w is not None:
            waits.add(w)
        at = next((i for i in range(c["end"] + 1, c["stop"]) if block.UNRETRACT.match(lines[i])), None)
        if c["first_use"]:
            refill = block.PURGE_KEPT
            if p["retract_mm"] > 0:                       # ours replaces the slicer's own pair
                down = block.travel_retract(lines, c)
                if down is None or at is None or float(block.RETRACT.match(lines[down])[1]) != float(block.UNRETRACT.match(lines[at])[1]):
                    raise Refused(f"{where}: the slicer's retract on the way to the part was not found")
                drop.add(down)
                part[at] = ("D-63", block.at_part(p))
        else:
            if at is None or block.UNRETRACT.match(lines[at]).group(1) != "10":
                raise Refused(f"{where}: the slicer's 10 mm refill was not found (found: {lines[at] if at is not None else 'none'})")
            refill = "10"
            part[at] = ("D-48 D-63", block.at_part(p))
        fil = names[c["tool"]] if c["tool"] < len(names) else "?"
        mm, why = store.length(c["tool"], fil, c["temp"], p)
        if mm is None:
            if p["uncalibrated"] == "stop":
                raise Refused(f"T{c['tool']} with {fil}: {why}. Run the calibration, or allow the uncalibrated length")
            mm = p["start_push_mm"]
            note = f"T{c['tool']} with {fil}: {why}; {mm:g} mm used"
            if note not in notes:
                notes.append(note)
        pos, purge = store.position(c["tool"]), c["temp"] if c["first_use"] else None
        before[c["t"]] = block.before_pickup(c["n"], c["tool"])
        insert[c["end"]] = block.template(c["n"], p, pos, mm, refill, custom, wait, purge)
        blocks.append(dict(n=c["n"], at=c["end"], tool=c["tool"], layer=c["layer"], mm=mm, seconds=params.seconds(p, mm) + (block.PURGE_S if purge else 0),
                           used=mm + (block.PURGE_MM if purge else 0), wait=wait, purge=purge, refill=refill, pos=pos, custom=custom, temp=c["temp"]))
    new_fig, fig, fwarn = figures.updates(lines, blocks)
    out, first = [], ch[0]["header"]
    for i, l in enumerate(lines):
        out += before.get(i, [])
        if i in part:
            ids, new = part[i]
            out.append(f"; D-48 removed: {l}" if new is None else l if new == l else f"{new} ; {ids} was: {l}")
        elif i in drop:
            out.append(f"; D-63 removed: {l}")
        elif i in waits:
            out.append(f"; D-56 removed: {l}")
        elif i in new_fig:
            out.append(new_fig[i])
        elif p["skip_startup"] and (i < first or l.startswith("TIMELAPSE_")):
            out.append(block.startup(l))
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

