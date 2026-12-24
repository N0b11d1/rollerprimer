"""Check of a finished file before it replaces the slicer's: replays every move with a model of the U1.

Rules (print section = from the first "; Change Tool" to PRINT_END):
  POS_UNKNOWN      an XY move while the position is unknown (after an unmodelled macro)
  OUT_OF_MACHINE   a move ends outside the stepper limits
  OUT_OF_BED       a file move on the bed side ends outside the printable area
  STATION_CROSSING a file move goes between the bed (Y <= 271) and the station area (purge, roller,
                   brush, docks); only the stock macros may do that, they exit Y-first at 200 mm/s
  STATION_MOVE     a file move inside the station area that is not a short (<= 10 mm), axis-aligned,
                   slow (<= 100 mm/s) move within 10 mm of the active tool's purge point
  STATION_EXTRUDE  extrusion in the station area away from the purge point / roller
  MACRO_REL_MODE   an XY move in relative mode left over by a stock macro (G91 not written by the file)
  UNKNOWN_COMMAND  a command with no motion model and not on the no-motion list
  E_ABSOLUTE       an E move in the print section while extrusion is absolute (M82); the model reads E as relative
  E_BALANCE        an extruding move on the bed while the filament is not back at a full nozzle: the sum of
                   retracts and unretracts since the last full nozzle is not 0 (+-0.02 mm), reported once per
                   state. Positive E without XY in the station area refills first, the excess is purged. The printer's
                   own purge at a tool's first use is not trusted: it can be skipped (real print, 24 Dec 2026), so the
                   tool counts as 10 mm retracted until the block's own purge (D-57)
  BLOCK            a roller block that is missing, misplaced or different from the template, or a push or refill the
                   model does not place on the roller; or a pick-up without the fan lines right before it (D-60)
  DIFF             any other difference from the slicer's file. Marks are not trusted: the lines that may differ are worked out again
The motion model comes from the printer's own macros and firmware source. Stock macro moves are trusted.
"""
import math
import re

from . import block, motion as U

OPEN = re.compile(r"^; >>> (?:D-\d{2}\s+)+(\S+)\s*$")
CLOSE = re.compile(r"^; <<< (\S+)\s*$")


NO_MOTION = {
    "M104", "M109", "M106", "M107", "M140", "M190", "M141", "M400", "M204", "M73", "M220", "M221",
    "G4", "G21", "G92", "SET_VELOCITY_LIMIT", "SET_PRESSURE_ADVANCE", "SET_FAN_SPEED", "EXCLUDE_OBJECT_START",
    "EXCLUDE_OBJECT_END", "EXCLUDE_OBJECT_DEFINE", "SET_PRINT_STATS_INFO",
    "DEFECT_DETECTION_DETECT",   # extras/defect_detection.py: camera request only
    "TIMELAPSE_TAKE_FRAME",      # extras/timelapse.py: no move calls
    "TIMELAPSE_STOP", "M83", "M82", "G90", "G91",
}
STATION_MAX_LEN, STATION_MAX_SPEED, STATION_RADIUS = 10.0, 100.0, 10.0


def parse(line):
    code = line.split(";", 1)[0].strip()
    if not code:
        return None, {}
    parts = code.split()
    cmd = parts[0].upper()
    args = {}
    if re.match(r"^[GMT]\d", cmd):
        for p in parts[1:]:
            if len(p) >= 1 and p[0].isalpha():
                try:
                    args[p[0].upper()] = float(p[1:]) if p[1:] else 0.0
                except ValueError:
                    pass
    else:
        for p in parts[1:]:
            if "=" in p:
                k, v = p.split("=", 1)
                args[k.upper()] = v
    return cmd, args


class Sim:
    def __init__(self, lines, pos=None):
        self.roller = pos or {}     # tool -> stored roller offset
        self.L = lines
        self.pos = None            # (x, y) or None = unknown
        self.z = None
        self.absolute = True
        self.rel_by_macro = False
        self.e_abs = False
        self.f = 1800.0
        self.tool = None
        self.purged = set()        # SM_PRINT_PREEXTRUDE_FILAMENT runs once per tool per print
        self.retract, self.balance_flagged = 0.0, False   # filament vs a full nozzle, mm (negative = retracted)
        self.e_pos = {}            # line_no -> head (x, y) at each E move without XY
        self.segs = []            # dicts: x0 y0 x1 y1 v kind line extrude flag
        self.issues = []           # (level, rule, line, msg)
        self.section = "start"
        self.print_start = next((i for i, l in enumerate(lines) if l.startswith("; Change Tool")), None)
        self.print_end = next((i for i, l in enumerate(lines) if l.strip().startswith("PRINT_END")), len(lines))

    def issue(self, level, rule, i, msg):
        if level == "FAIL" and self.section != "print":
            level = "INFO"     # start / end sections are checked by STOCK_DIFF against the reference
        self.issues.append((level, rule, i + 1, msg))

    def stock(self, pts, i, v, label):
        for p in pts:
            if isinstance(p[0], tuple):      # (point, speed) pairs from the firmware model
                p, v = p
            if self.pos is not None:
                self.segs.append(dict(x0=self.pos[0], y0=self.pos[1], x1=p[0], y1=p[1], v=v,
                                      kind="stock", line=i + 1, extrude=False, flag=None, label=label))
            self.pos = p

    def at_prime_point(self, p):
        """True if p is within 0.5 mm of the active tool's purge point or roller centre."""
        if self.tool is None:
            return False
        return any(math.hypot(p[0] - q[0], p[1] - q[1]) <= 0.5
                   for q in (U.discard_point(self.tool), U.roller_point(self.tool, self.roller.get(self.tool))))

    # ---- stock macros -------------------------------------------------------
    def stock_wipe(self, i):
        """ROUGHLY_CLEAN_NOZZLE_WITH_DISCARD: to the purge point, then cut, brush, discard."""
        self.macro("MOVE_TO_DISCARD_FILAMENT_POSITION", {}, i)
        for c in U.STOCK_WIPE:
            self.macro(c, {}, i)

    def macro(self, cmd, a, i):
        t = self.tool
        if re.fullmatch(r"T\d", cmd):
            new = int(cmd[1])
            if self.pos is None:
                self.pos = U.idle_point(new) if self.tool != new else None
            else:
                self.stock(U.path_tool_change(self.pos, self.tool, new), i, U.FAST_MOVE, cmd)
            self.tool = new
            return True
        if cmd in ("MOVE_TO_XY_IDLE_POSITION_EXTRUDER", "MOVE_TO_DISCARD_FILAMENT_POSITION"):
            if t is None:
                self.issue("FAIL", "POS_UNKNOWN", i, f"{cmd} with no tool known")
                return True
            if cmd == "MOVE_TO_DISCARD_FILAMENT_POSITION":
                xo, yo = U.discard_offset(t)
            else:
                xo, yo = float(a.get("X_OFFSET", 0)), float(a.get("Y_OFFSET", 0))
            v = float(a.get("SPEED", U.IDLE_SPEED))
            if self.pos is None:
                self.pos = U.idle_point(t, xo, yo)
            else:
                self.stock(U.path_to_idle(self.pos, t, xo, yo), i, v, cmd)
            return True   # restores the caller's G90/G91
        if cmd in U.STOCK_WIPE or cmd == "ROUGHLY_CLEAN_NOZZLE_WITH_DISCARD":
            if t is None or self.pos is None:
                self.issue("FAIL", "POS_UNKNOWN", i, f"{cmd} with unknown tool/position")
                return True
            if cmd == "ROUGHLY_CLEAN_NOZZLE_WITH_DISCARD":
                self.stock_wipe(i)
                return True
            f = float(a.get("SPEED", 10000 if "CLEAN" in cmd else 5000)) / 60
            steps = {"INNER_CUTOFF_BASE_DISCARD": U.cutoff_steps,
                     "INNER_ROUGHLY_CLEAN_NOZZLE_BASE_DISCARD": U.clean_steps,
                     "INNER_DISCARD_FILAMENT_BASE_DISCARD": U.discard_steps}[cmd](t)
            self.stock(U.rel_path(self.pos, steps), i, f, cmd)
            self.absolute, self.rel_by_macro = False, True   # these macros end in G91
            return True
        if cmd in ("SM_PRINT_PREEXTRUDE_FILAMENT", "INNER_PREEXTRUDE_FILAMENT"):
            idx = int(a.get("INDEX", t if t is not None else -1))
            if cmd == "SM_PRINT_PREEXTRUDE_FILAMENT":
                if idx in self.purged and not int(a.get("FORCE", 0)):
                    return True   # print_stats.py: already purged in this print -> returns at once
                self.purged.add(idx)
                if self.tool != idx:
                    self.macro(f"T{idx}", {}, i)
            self.set_retract(-float(block.PURGE_KEPT) if cmd == block.PURGE else -10.0)
            saved = (self.absolute, self.rel_by_macro)
            self.stock_wipe(i)
            self.macro("MOVE_TO_XY_IDLE_POSITION_EXTRUDER", {}, i)
            self.absolute, self.rel_by_macro = saved        # SAVE/RESTORE_GCODE_STATE
            return True
        return False

    # ---- file moves -----------------------------------------------------------
    def move(self, a, i, raw):
        if "F" in a:
            self.f = a["F"]
        if "Z" in a:
            self.z = (self.z or 0) + a["Z"] if not self.absolute and self.z is not None else a["Z"]
        has_xy = "X" in a or "Y" in a
        e = a.get("E", 0.0)
        if not has_xy:
            return
        v = self.f / 60
        if v > U.MAX_VELOCITY:
            self.issue("WARN", "SPEED_CLAMPED", i, f"F{self.f:.0f} > {U.MAX_VELOCITY:.0f} mm/s")
            v = U.MAX_VELOCITY
        if self.pos is None:
            if self.absolute and "X" in a and "Y" in a:
                self.issue("FAIL", "POS_UNKNOWN", i, "move starts from an unknown position: " + raw.strip())
                self.pos = (a["X"], a["Y"])
            else:
                self.issue("FAIL", "POS_UNKNOWN", i, "move from unknown position: " + raw.strip())
            return
        x0, y0 = self.pos
        if self.absolute:
            x1, y1 = a.get("X", x0), a.get("Y", y0)
        else:
            if self.rel_by_macro:
                self.issue("FAIL", "MACRO_REL_MODE", i, "relative mode left by a stock macro: " + raw.strip())
            x1, y1 = x0 + a.get("X", 0.0), y0 + a.get("Y", 0.0)
        seg = dict(x0=x0, y0=y0, x1=x1, y1=y1, v=v, kind="file", line=i + 1, extrude=e > 0, flag=None, label="")
        self.check(seg, i, raw)
        self.segs.append(seg)
        self.pos = (x1, y1)

    def check(self, s, i, raw):
        x1, y1 = s["x1"], s["y1"]
        fails = []
        if not (U.MACHINE["x"][0] <= x1 <= U.MACHINE["x"][1] and U.MACHINE["y"][0] <= y1 <= U.MACHINE["y"][1]):
            fails.append(("OUT_OF_MACHINE", f"ends at ({x1:.1f},{y1:.1f})"))
        in0, in1 = s["y0"] > U.STATION_Y, y1 > U.STATION_Y
        length = math.hypot(x1 - s["x0"], y1 - s["y0"])
        if in0 != in1:
            fails.append(("STATION_CROSSING", f"({s['x0']:.1f},{s['y0']:.1f})->({x1:.1f},{y1:.1f}) "
                          f"at {s['v']:.0f} mm/s"))
        elif in0 and in1:
            ref = U.discard_point(self.tool) if self.tool is not None else None
            axis = abs(x1 - s["x0"]) < 1e-6 or abs(y1 - s["y0"]) < 1e-6
            near = ref is not None and all(math.hypot(px - ref[0], py - ref[1]) <= STATION_RADIUS
                                           for px, py in ((s["x0"], s["y0"]), (x1, y1)))
            if not (axis and near and length <= STATION_MAX_LEN and s["v"] <= STATION_MAX_SPEED):
                fails.append(("STATION_MOVE", f"len {length:.1f} mm, {s['v']:.0f} mm/s, "
                              f"axis-aligned={axis}, near purge point={near}"))
            if s["extrude"] and not self.at_prime_point((x1, y1)):
                fails.append(("STATION_EXTRUDE", f"extrusion at ({x1:.1f},{y1:.1f})"))
        else:
            if not (U.PRINTABLE["x"][0] <= x1 <= U.PRINTABLE["x"][1] and U.PRINTABLE["y"][0] <= y1 <= U.PRINTABLE["y"][1]):
                fails.append(("OUT_OF_BED", f"ends at ({x1:.1f},{y1:.1f})"))
        for rule, msg in fails:
            self.issue("FAIL", rule, i, msg + " | " + raw.strip())
        if fails and self.section == "print":
            s["flag"] = fails[0][0]

    def extrude_only(self, a, i):
        e = a.get("E", 0.0)
        in_station = self.pos is not None and self.pos[1] > U.STATION_Y
        self.e_pos[i + 1] = self.pos
        if e > 0 and in_station and not self.at_prime_point(self.pos):
            self.issue("FAIL", "STATION_EXTRUDE", i, f"E{e} at ({self.pos[0]:.1f},{self.pos[1]:.1f})")
        # at the station a push beyond a full nozzle comes out (purge); on the bed side it is a pressure error
        self.set_retract(min(0.0, self.retract + e) if e > 0 and in_station else self.retract + e)

    def set_retract(self, v):
        self.retract, self.balance_flagged = v, False

    def check_balance(self, i, raw):
        """Called for each extruding XY move: on the bed the filament must be back at a full nozzle."""
        if self.section == "print" and not self.balance_flagged and abs(self.retract) > 0.02 \
                and self.pos is not None and self.pos[1] <= U.STATION_Y:
            self.issue("FAIL", "E_BALANCE", i, f"extrusion with the filament at {self.retract:+.3f} mm from a full "
                                                f"nozzle: {raw.strip()}")
            self.balance_flagged = True

    def run(self):
        for i, raw in enumerate(self.L):
            if self.print_start is not None and i == self.print_start:
                self.section = "print"
                self.set_retract(0.0)
            if i == self.print_end:
                self.section = "end"
            cmd, a = parse(raw)
            if cmd is None:
                continue
            if cmd in ("G0", "G1"):
                if "E" in a and self.e_abs:
                    self.issue("FAIL", "E_ABSOLUTE", i, "E move with absolute extrusion (M82): " + raw.strip())
                self.move(a, i, raw)
                if "E" in a and "X" not in a and "Y" not in a:
                    self.extrude_only(a, i)
                elif a.get("E", 0.0) < 0:
                    self.set_retract(self.retract + a["E"])      # retract while wiping
                elif a.get("E", 0.0) > 0:
                    self.check_balance(i, raw)
                continue
            if cmd == "G90":
                self.absolute, self.rel_by_macro = True, False
                continue
            if cmd == "G91":
                self.absolute, self.rel_by_macro = False, False
                continue
            if cmd in ("M82", "M83"):
                self.e_abs = cmd == "M82"
                continue
            if self.macro(cmd, a, i):
                continue
            if cmd in NO_MOTION:
                continue
            if cmd == "G28":
                if self.section == "print":
                    self.issue("FAIL", "UNKNOWN_COMMAND", i, "homing inside the print: " + raw.strip())
                self.pos = None
                continue
            if self.section == "print":
                self.issue("FAIL", "UNKNOWN_COMMAND", i, raw.strip())
            else:
                self.pos = None      # unmodelled start/end macro: position unknown until re-established
        return self


def without_blocks(lines):
    """The file without the plugin's blocks. Returns (lines, {index of its first line: name of the block}, problems)."""
    out, opened, bad, name = [], {}, [], None
    for k, l in enumerate(lines):
        if name is not None:
            m = CLOSE.match(l)
            if m:
                if m[1] != name:
                    bad.append(f"DIFF line {k + 1}: block {name} closed as {m[1]}")
                name = None
            elif name == block.STAMP and not l.startswith(";"):
                bad.append(f"BLOCK line {k + 1}: a command in the header block")
            continue
        m = OPEN.match(l)
        if m:
            name = opened[k] = m[1]
        else:
            out.append(l)
    if name is not None:
        bad.append(f"DIFF block {name} never closed")
    return out, opened, bad


def expected(ref, p, new_figures):
    """The slicer's lines as they must be in the finished file: only these few may differ, a mark alone proves nothing.
    Worked out here once more, not taken from generate.py."""
    out, ch = list(ref), block.changes(ref)
    if p["skip_startup"]:
        for i, l in enumerate(ref):
            if ch and (i < ch[0]["header"] or l.startswith("TIMELAPSE_")):
                out[i] = block.startup(l)
    for i, l in new_figures.items():
        if ref[i].startswith(("M73 ", "; ")) and l.startswith(ref[i].split(" ", 1)[0] + " "):
            out[i] = l
    for c in ch:
        if c["end"] is None:
            continue
        w, new = block.waits(ref, c), block.at_part(p)
        if w is not None:
            out[w] = f"; D-56 removed: {ref[w]}"
        at = next((i for i in range(c["end"] + 1, c["stop"]) if block.UNRETRACT.match(ref[i])), None)
        if at is None:
            continue
        if not c["first_use"]:
            out[at] = f"{new} ; D-48 D-63 was: {ref[at]}" if new else f"; D-48 removed: {ref[at]}"
        elif new:
            out[at] = ref[at] if new == ref[at] else f"{new} ; D-63 was: {ref[at]}"
            down = block.travel_retract(ref, c)
            if down is not None:
                out[down] = f"; D-63 removed: {ref[down]}"
    return out


def verify(lines, ref, p, blocks, new_figures, park=None):
    """Problems found, as text; empty = safe to use. blocks and new_figures: from generate.build."""
    U.set_park(park)
    pos = {b["tool"]: b["pos"] for b in blocks}
    sim = Sim(lines, pos).run()
    bad = [f"{rule} line {ln}: {msg[:120]}" for level, rule, ln, msg in sim.issues if level == "FAIL"]
    if sim.print_start is None:
        bad.append("no tool change found")
    rest, opened, diff = without_blocks(lines)
    bad += diff
    if len(rest) != len(ref):
        bad.append(f"DIFF {len(rest)} lines instead of {len(ref)} without the blocks")
    else:
        for i, (a, b) in enumerate(zip(rest, expected(ref, p, new_figures))):
            if a != b:
                bad.append(f"DIFF slicer line {i + 1}: '{ref[i][:50]}' became '{a[:50]}'")
    # every tool change has its block, right after the tool-change code, on the right spot
    want = {b["n"]: b for b in blocks}
    found = block.changes(lines)
    if len(found) != len(blocks):
        bad.append(f"BLOCK {len(blocks)} blocks for {len(found)} tool changes")
    stamps = [i for i, name in opened.items() if name == block.STAMP]
    opened = set(opened) - set(stamps[:1])
    for c in found:
        b = want.get(c["n"])
        if b is None or c["end"] is None:
            bad.append(f"BLOCK tool change {c['n']} has no block")
            continue
        fan = block.before_pickup(b["n"], b["tool"])
        if lines[c["t"] - len(fan):c["t"]] != fan:
            bad.append(f"BLOCK {b['n']}: the part fan is not switched on right before the pick-up")
        else:
            opened.discard(c["t"] - len(fan))
        a, exp = c["end"] + 1, block.template(b["n"], p, b["pos"], b["mm"], b["refill"], b["custom"], b["wait"], b["purge"])
        if lines[a:a + len(exp)] != exp:
            bad.append(f"BLOCK {b['n']} is not the expected one")
            continue
        opened.discard(a)
        on_roller = {f"G1 E{b['mm']:g} F{p['push_f']:g}", f"G1 E{b['refill']} F{p['refill_f']:g}", *block.retract(p)}
        at_roller = [i for i in range(a, a + len(exp)) if lines[i] in on_roller and near(sim.e_pos.get(i + 1), U.roller_point(b["tool"], b["pos"]))]
        if len(at_roller) != 2 + len(block.retract(p)):
            bad.append(f"BLOCK {b['n']}: the refill, the push and the retract are not all on the roller")
        first = next((l for l in lines[a + len(exp):c["stop"]] if l.startswith("G1 E")), "")
        if block.at_part(p) and first.split(" ;")[0] != block.at_part(p):
            bad.append(f"BLOCK {b['n']}: the retract is not put back at the part (D-63)")
        for i in range(a, a + len(exp)):
            if lines[i].startswith("G1 E") and i not in at_roller and not near(sim.e_pos.get(i + 1), U.discard_point(b["tool"])):
                bad.append(f"BLOCK {b['n']}: '{lines[i]}' is not at the purge point")
    bad += [f"BLOCK line {i + 1}: a block outside a tool change" for i in sorted(opened)]
    return bad


def near(a, b):
    return a is not None and math.hypot(a[0] - b[0], a[1] - b[1]) <= 0.05
