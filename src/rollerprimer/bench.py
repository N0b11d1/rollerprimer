"""Jobs that move the printer: roller scan, a look at the found position, filament calibration, settings test.

Each runs in its own thread, one at a time. Nothing starts unless the user confirmed that the bed, the nozzle and the
roller are clear. Any failure or stop request leaves the roller, closes the recording and turns the heaters off; the
tool then stays where it is, so the user can look before parking it.
"""
import math
import statistics as st
import threading
import time
import traceback

from . import analyze, block, params
from .store import MAX_PUSH, POS_BOX, START_POS, stamp
from .u1 import PrinterError, tool_name

SWAP_RETRACT = 10            # mm, what the slicer retracts before a tool change
PREHEAT = 30                 # s in the dock at print temperature before the pick-up, as in a print
SCAN_END = 9.5               # mm from the purge point; the checked station area ends at 10
QUEUE = 0.25                 # s the printer waits before it starts a move sent to an empty queue
WIPE, TO_PURGE = block.WIPE, block.TO_PURGE


class Stopped(Exception):
    pass


class Bench:
    """Runs one job at a time and keeps its progress for the screen."""

    def __init__(self, store, client):
        self.store, self.client = store, client       # client: function returning a U1 for the stored address
        self.lock, self.thread = threading.Lock(), None
        self.cancel = threading.Event()
        self.state = dict(name="", running=False, step="", done=0, total=0, log=[], error="", result=None)
        self.placed = None                            # dict(tool, dx, dy) while a tool rests on the roller for the user to look at

    def start(self, name, fn, confirmed):
        if confirmed is not True:
            raise ValueError("first confirm that the bed, the nozzle and the roller are clear")
        with self.lock:
            if self.state["running"]:
                raise ValueError(f"{self.state['name']} is still running")
            self.cancel.clear()
            self.hot = False                          # True: the command that turns the heaters off did not get through
            self.state = dict(name=name, running=True, step="Starting", done=0, total=0, log=[], error="", result=None)
            self.thread = threading.Thread(target=self._run, args=(fn,), daemon=True)
            self.thread.start()

    def _run(self, fn):
        try:
            self.state["result"] = fn(self)
            self.step("Done")
        except Stopped:
            self.state["error"] = "Stopped. Heaters are off and the tool is still on the carriage."
        except (PrinterError, analyze.NoSignal, ValueError) as e:
            self.state["error"] = str(e)
        except Exception as e:                         # a bug must still end the job visibly
            traceback.print_exc()
            self.state["error"] = f"internal error: {type(e).__name__}: {e}"
        finally:
            if self.hot:
                self.state["error"] = ("The heaters may still be on: switch them off at the printer. " +
                                       self.state["error"].replace("Heaters are off and the tool", "The tool"))
            self.state["running"] = False

    def step(self, text, done=None, total=None):
        self.state["step"] = text
        if total is not None:
            self.state["total"] = total
        if done is not None:
            self.state["done"] = done

    def log(self, text):
        self.state["log"] = self.state["log"][-199:] + [f"{time.strftime('%H:%M:%S')}  {text}"]

    def check(self):
        if self.cancel.is_set():
            raise Stopped()

    def sleep(self, seconds):
        if self.cancel.wait(seconds):
            raise Stopped()


class Rig:
    """One tool on one printer during a job."""

    def __init__(self, bench, tool, filament=None):
        self.b, self.u, self.t, self.probe = bench, bench.client(), tool, tool_name(tool)
        self.p, self.pos = bench.store.params(filament=filament), bench.store.position(tool)   # as they are now: both may change during a job
        self.id = time.strftime("%Y%m%d%H%M%S")
        self.rec, self.on_roller, self.purge_at, self.blowing = None, False, None, False
        err, _ = params.check(self.p)
        if err:
            raise ValueError(f"{params.BY_KEY[err[0][0]]['label']}: {err[0][1]}")

    def __enter__(self):
        self.u.ready()
        self.u.idle()
        return self

    def __exit__(self, kind, exc, tb):
        if kind is None:
            return False
        try:
            self.u.heaters_off()
        except Exception as e:                         # whatever happens, still try to leave the roller
            self.b.log(f"while stopping: {e}")
            self.b.hot = True
        for do in ([self.back] if self.on_roller else []) + \
                ([lambda: self.u.gcode(f"FREQUENCY_MEASURE PROBE={self.probe} NAME={self.rec}", 60)] if self.rec else []) + \
                ([lambda: self.u.gcode("M107", 30)] if self.blowing else []):
            try:
                do()
            except Exception as e:
                self.b.log(f"while stopping: {e}")
        return False

    def at_purge(self):
        """The head is at the purge point now: the way back from the roller ends here."""
        self.purge_at = self.u.position()

    def back(self):
        """Off the roller after a fault, wherever the head stopped: sideways first, then away from it, the way it came.
        The stock move alone would start while the nozzle still presses on the roller."""
        (x, y), (x0, y0) = self.u.position(), self.purge_at
        if abs(x - x0) <= 10.5 and abs(y - y0) <= 2.5:
            self.u.gcode(f"G90\nG1 X{x0:.3f} F600\nG1 Y{y0:.3f} F600\nM400", 60)
        self.u.gcode(f"G90\n{TO_PURGE}\nM400", 60)
        self.on_roller = False

    def g(self, *lines, timeout=300):
        self.b.check()
        self.u.gcode("\n".join(lines), timeout)

    def record(self, name, lines, roller=False):
        """Runs lines between the start and the end of a sensor recording and returns the recording."""
        self.b.check()
        self.rec, self.on_roller = f"rp{self.id}-{name}", roller
        mark = f"FREQUENCY_MEASURE PROBE={self.probe} NAME={self.rec}"
        self.u.gcode("\n".join([mark, *lines, mark]), 300)
        n, self.rec, self.on_roller = self.rec, None, False
        return self.u.recording(self.t, n)

    # ---- filament left retracted
    def retracted(self):
        own = self.b.store.kept(self.t, self.u.last_job())
        return own if own is not None else self.u.retracted(self.t)

    def keep(self, mm):
        self.b.store.set_kept(self.t, mm, self.u.last_job())

    # ---- known start of the push calibration
    def fill(self):
        """Fills the nozzle, whatever was left retracted before, and leaves it clean in the dock with 10 mm retracted, as
        after a print."""
        p, u, b, t = self.p, self.u, self.b, self.t
        temp = max(p["cal_temps"])
        b.step(f"Heating to {temp:g} °C")
        u.pickup(t)
        self.g(f"M104 S{temp:g} T{t} A0", TO_PURGE, "M400")
        for _ in range(150):
            b.sleep(u.wait)
            if u.temperature(t) >= temp - 2:
                break
        else:
            raise PrinterError(f"T{t} did not reach {temp:g} °C")
        b.sleep(p["cal_soak_s"] * u.wait)
        refill = self.retracted()
        goal = self.purge_clean(temp, p["cal_prep_mm"], refill)
        u.park()
        return dict(refill=refill, mm=p["cal_prep_mm"], temp=temp, wipe=goal)

    def purge_clean(self, temp, mm, refill=0):
        """At the purge point, hot: refill, purge, retract, cool, one wipe; heater off. The fan cools the strand and the
        nozzle: a wipe at print temperature leaves the strand hanging. Returns the temperature of the wipe."""
        p, u, b, t = self.p, self.u, self.b, self.t
        b.step("Purging")
        self.blowing = True
        self.g("M106 S255")
        b.sleep(2 * u.wait)
        if u.fan(t) < 0.99:
            raise PrinterError(f"the part fan of T{t} does not start: the nozzle could not be wiped clean")
        self.keep(0)
        self.g("M83", *([f"G1 E{refill:g} F{p['refill_f']:g}"] if refill else []), f"G1 E{mm:g} F360", f"G1 E-{SWAP_RETRACT} F3600", "M400")
        self.keep(SWAP_RETRACT)
        u.heaters_off()
        goal = temp - p["cal_wipe_drop"]
        b.step(f"Cooling to {goal:g} °C, then wipe")
        for _ in range(240):
            if u.temperature(t) <= goal:
                break
            b.sleep(0.5 * u.wait)
        else:
            raise PrinterError(f"T{t} did not cool to {goal:g} °C")
        self.g(WIPE, "M400", "M107")
        self.blowing = False
        b.log(f"purge: refill {refill:g} mm, {mm:g} mm at {temp:g} °C, wiped at {goal:g} °C")
        return goal

    # ---- hot steps of the settings test: it needs a known starting point, so it purges in free air
    def prepare(self, temp):
        """Wipe first, then refill what the last job retracted, then a long purge."""
        if not self.u.has_filament(self.t):
            raise PrinterError(f"the printer reports no filament in T{self.t}")
        self.b.step(f"Picking up T{self.t}, heating to {temp:g} °C")
        self.u.pickup(self.t)
        refill = self.retracted()
        self.keep(0)
        self.g(f"M109 S{temp:g} T{self.t}", TO_PURGE, WIPE, TO_PURGE, "M83", *([f"G1 E{refill:g} F1800"] if refill else []),
               f"G1 E{self.p['cal_first_mm']:g} F360", "M400")

    def purge(self, name, temp):
        self.g(f"M109 S{temp:g} T{self.t}", f"G4 P{self.p['cal_soak_s'] * 1000:.0f}", "M83", TO_PURGE, "M400")
        self.at_purge()
        rec = self.record(name, ["G4 P2000", f"G1 E{self.p['cal_purge_mm']:g} F{self.p['push_f']:g}", "M400", "G4 P1000"])
        return rec, analyze.purge(rec)

    def wipes(self):
        self.g(*[WIPE] * self.p["cal_wipes"], "M400")

    def reference(self, temp):
        """Purges until three in a row agree: the known starting point."""
        seen = []
        for i in range(8):
            self.b.step(f"Reference purge {i + 1}")
            rec, hz = self.purge(f"ref{i}", temp)
            seen.append((hz, rec))
            self.wipes()
            last = [h for h, _ in seen[-3:]]
            m = st.median(last)
            if len(last) == 3 and all(abs(h - m) <= self.p["cal_ref_tol"] / 100 * abs(m) for h in last):
                self.b.log(f"reference purge {m / 1000:.2f} kHz")
                return m, rec
        raise PrinterError("the reference purges do not agree: no known starting point. Values: " +
                           ", ".join(f"{h / 1000:.2f}" for h, _ in seen))

    def reset(self, name, temp, ref):
        for i in range(3):
            rec, hz = self.purge(f"{name}-{i}", temp)
            if abs(hz - ref) <= self.p["cal_reset_tol"] / 100 * abs(ref):
                return hz, rec
            self.b.log(f"check purge {hz / 1000:.2f} kHz, reference {ref / 1000:.2f}: again")
            self.wipes()
        raise PrinterError("three check purges in a row were off the reference: no known starting point")

    def cool_wipe(self):
        """Retract as for a tool change, then wipe below the melting range so no strand stays on the nozzle."""
        self.g("M83", f"G1 E-{SWAP_RETRACT} F3600", "M400", "M106 S255", f"M109 S{self.p['cal_cool_temp']:g} T{self.t}", "M107",
               *[WIPE] * self.p["cal_wipes"], "M400")
        self.keep(SWAP_RETRACT)

    def dock(self, temp):
        """In the dock as during a print, then heated there and picked up again."""
        self.u.park()
        self.g(f"M104 S{self.p['cal_dock_temp']:g} T{self.t} A0")
        self.b.sleep(self.p["cal_dock_s"] * self.u.wait)
        low = self.u.temperature(self.t)
        self.g(f"M109 S{temp:g} T{self.t}")
        self.u.pickup(self.t)
        return low

    def leave_after_fault(self):
        """The job ends normally although a move failed: heaters off and off the roller first."""
        self.u.heaters_off()
        if self.on_roller:
            self.back()

    def finish(self):
        self.b.step("Parking")
        self.u.finish()


def save(r, kind, **data):
    run = dict(id=time.strftime("%Y%m%d-%H%M%S"), kind=kind, tool=r.t, when=stamp(), settings=params.describe(params.changed(r.p, params.BLOCK_KEYS)), **data)
    r.b.store.add_run(run)
    return run["id"]


# ---------------------------------------------------------------- roller scan
def cold(u, tool):
    hot = u.temperature(tool)
    if hot > 60:
        raise PrinterError(f"T{tool} is still at {hot:g} °C: it must be below 60 °C to touch the roller")


def scan(tool):
    """Cold and slow over the roller, outward as a print arrives, twice. Nothing is stored: the user looks first."""
    def job(b):
        with Rig(b, tool) as r:
            p, (x0, y0) = r.p, START_POS[tool]
            cold(r.u, tool)
            sign, near, v = -1 if x0 < 0 else 1, p["scan_from_mm"], p["scan_f"] / 60
            b.step(f"Picking up T{tool}", 0, 2)
            r.u.pickup(tool)
            r.g(TO_PURGE, "M400")
            r.at_purge()
            name = f"rp{r.id}-scan"
            r.u.start_recording(tool, name)
            r.rec = name
            b.sleep(2)                                 # the still part: the level of free air
            r.on_roller, ends, f = True, [], f"{p['station_f']:g}"
            r.g("G91", "M204 S10000", f"G1 Y{y0:g} F{f}")
            for i in range(2):
                b.step(f"Pass {i + 1} of 2", i)
                r.g(f"G1 X{sign * near:g} F{f}", f"G1 X{sign * (SCAN_END - near):g} F{p['scan_f']:g}", "M400")
                ends.append(r.u.print_time())
                r.g(f"G1 X{0 - sign * SCAN_END:g} F{f}", "M400")
            r.g(f"G1 Y{0 - y0:g} F{f}", "G90", "M400")
            r.on_roller = False
            r.u.gcode(f"FREQUENCY_MEASURE PROBE={r.probe} NAME={name}")
            r.rec = None
            out = analyze.scan(r.u.recording(tool, name, clock=True), ends, near, SCAN_END, v, p["scan_edge_pct"] / 100)
            for i, a in enumerate(out):
                b.log(f"pass {i + 1}: contact from {a['first']:.2f} to {a['last']:.2f}, middle at X {sign * a['middle']:+.2f} mm")
            r.finish()
            gap = abs(out[0]["middle"] - out[1]["middle"])
            mid = round(sign * (out[0]["middle"] + out[1]["middle"]) / 2, 2)
            if gap > p["scan_tol_mm"]:
                raise PrinterError(f"the two passes disagree by {gap:.2f} mm: scan again, or type a value")
            if abs(mid - x0) > POS_BOX:
                raise PrinterError(f"the middle is at X {mid:+.2f} mm, too far from where the roller should be")
            return save(r, "scan", dx=mid, dy=y0, gap=round(gap, 3), contact=out[0]["contact"],
                        curves=[dict(label=f"pass {i + 1}", points=o["curve"]) for i, o in enumerate(out)])
    return job


# ---------------------------------------------------------------- a look at a position, then accept
def off_roller(b, u):
    """Back from the position the user looked at. The tool stays on the carriage."""
    m = b.placed
    u.require(m["tool"])
    u.gcode(f"G91\nG1 X{0 - m['dx']:g} F600\nG1 Y{0 - m['dy']:g} F600\nG90\n{TO_PURGE}\nM400")
    b.placed = None                                    # only now: until the nozzle is off the roller, the buttons can be tried again


def place(tool, dx):
    """Puts the cold nozzle on the roller at dx and leaves it there. A tool already there is docked first."""
    dy = START_POS[tool][1]
    if not abs(dx - START_POS[tool][0]) <= POS_BOX:
        raise ValueError(f"X for T{tool} must be from {START_POS[tool][0] - POS_BOX:g} to {START_POS[tool][0] + POS_BOX:g} mm")

    def job(b):
        with Rig(b, tool) as r:
            cold(r.u, tool)
            if b.placed:
                b.step(f"Docking T{b.placed['tool']}")
                off_roller(b, r.u)
                r.u.park()
            b.step(f"T{tool} to X {dx:+.2f} mm")
            r.u.pickup(tool)
            r.g(TO_PURGE, "M400")
            r.at_purge()
            r.on_roller = True
            r.g("G91", f"G1 Y{dy:g} F600", f"G1 X{dx:g} F600", "G90", "M400")
            r.on_roller = False
            b.placed = dict(tool=tool, dx=dx, dy=dy)
    return job


def accept(source):
    """Stores the position the nozzle is at now, then parks."""
    def job(b):
        m = b.placed
        if not m:
            raise ValueError("press Move there first")
        u = b.client()
        u.idle()
        u.require(m["tool"])
        b.store.set_position(m["tool"], m["dx"], m["dy"], source(m))
        b.log(f"T{m['tool']}: roller stored at X {m['dx']:+.2f} mm")
        b.step("Parking")
        off_roller(b, u)
        u.finish()
    return job


def park(b):
    b.step("Parking")
    u = b.client()
    u.idle()
    if b.placed and u.mounted() == [b.placed["tool"]]:
        off_roller(b, u)
    b.placed = None
    u.finish()


# ---------------------------------------------------------------- filament calibration
def order(temps, rounds):
    """Every temperature once per round, starting one place further each round."""
    return [t for r in range(rounds) for t in (temps[r % len(temps):] + temps[:r % len(temps)])]


SPREAD = 1.0                 # mm: runs of one tool that differ by more give no length


def peaks(pushes, temp):
    return sorted(q["peak"] for q in pushes if q["temp"] == temp and q["peak"] and not q["rising"])


def propose(pushes, margin):
    """Middle reading per temperature + margin, rounded up to 0.1 mm (D-58). None if the readings differ too much."""
    out = {}
    for t in sorted({q["temp"] for q in pushes}):
        v = peaks(pushes, t)
        if v and v[-1] - v[0] <= SPREAD + 1e-6:
            out[f"{t:g}"] = min(MAX_PUSH, math.ceil(round((st.median_high(v) + margin) * 10, 6)) / 10)
    return out


def scattered(pushes):
    """What to tell about the temperatures without a length, or ""."""
    return "; ".join(f"not reliable at {t:g} °C: {v[0]:g} to {v[-1]:g} mm" for t in sorted({q["temp"] for q in pushes})
                     for v in [peaks(pushes, t)] if v and v[-1] - v[0] > SPREAD + 1e-6)


def calibrate(tool, filament):
    """How much a tool must push on the roller after a tool change. One purge first, so that the nozzle is full (Rig.fill).
    Then every step before the push is the one of a print: docked and retracted, preheated in the dock, picked up, straight
    onto the roller, refill there. Then it pushes step by step until the pressure no longer rises, and stops. Last, a short
    purge and the same wipe as after the first one."""
    def job(b):
        with Rig(b, tool, filament) as r:
            p, u, pushes, note = r.p, r.u, [], ""
            plan, v, step = order(sorted(p["cal_temps"]), p["cal_rounds"]), p["push_f"] / 60, p["cal_step_mm"]
            listen = QUEUE + step / v + v / 5000 + 0.05
            if step / v < 0.08:
                raise ValueError(f"a step of {step:g} mm at {p['push_f']:g} mm/min is too short to be read: use longer steps")
            if not u.has_filament(tool):
                raise PrinterError(f"the printer reports no filament in T{tool}")
            m = u.mounted()
            if m:
                raise PrinterError(f"T{m[0]} is on the carriage: press Park tool first")
            u.home()
            b.step("Starting", 0, len(plan))
            start = r.fill()
            sealed = analyze.sealed(step)

            def heat(temp):
                r.g(f"M104 S{p['cal_dock_temp']:g} T{tool} A0")
                if u.temperature(tool) > p["cal_dock_temp"] + 5:
                    b.sleep(p["cal_dock_s"] * u.wait)
                low = u.temperature(tool)
                b.step(f"Heating to {temp:g} °C")
                r.g(f"M104 S{temp:g} T{tool} A0")
                for i in range(150):
                    b.sleep(u.wait)
                    if i >= PREHEAT and u.temperature(tool) >= temp - 2:
                        return low
                raise PrinterError(f"T{tool} did not reach {temp:g} °C")

            def cycle(temp):
                low = heat(temp)
                u.pickup(tool)
                if abs(u.temperature(tool) - temp) > 6:
                    raise PrinterError(f"T{tool} is at {u.temperature(tool):g} °C instead of {temp:g}")
                refill = r.retracted()
                r.blowing = True
                r.g("M83", block.FAN, *block.approach(p, f"M109 S{temp:g} T{tool}"), "M400")      # the fan as in a print (D-59)
                r.at_purge()
                free = st.median(x for _, x in u.burst(tool, 0.15))
                r.on_roller = True
                r.keep(0)                              # before the refill: after a stop it must not run a second time
                r.g("M204 S10000", *block.onto(p, r.pos), "G4 P200", *([f"G1 E{refill:g} F{p['refill_f']:g}"] if refill else []))
                there = u.burst(tool, QUEUE + 0.4 + math.hypot(*r.pos) / p["station_f"] * 60)
                if analyze.steady(there, free, max) < analyze.TOUCH:
                    raise PrinterError("the nozzle does not touch the roller: check the roller position of this tool")
                r.g("M400")
                levels, n = [], None
                while n is None and (len(levels) + 1) * step <= p["cal_push_mm"] + 1e-6:
                    r.g(f"G1 E{step:g} F{p['push_f']:g}", "G4 P0")
                    levels.append(analyze.steady(u.burst(tool, listen), free))
                    b.step(f"{len(levels) * step:g} mm, {levels[-1] / 1000:.1f} kHz")
                    if analyze.dropped(levels, p["cal_drop_pct"] / 100, sealed):
                        b.log(f"kHz per step {', '.join(f'{x / 1000:.1f}' for x in levels)}")
                        raise PrinterError(f"the pressure fell from {min(levels) / 1000:.1f} to {levels[-1] / 1000:.1f} kHz at {len(levels) * step:g} mm: the motor may have skipped")
                    n = analyze.maximum(levels, p["cal_grow_pct"] / 100, sealed)
                r.g("M400", *block.off(p, r.pos), "M400")
                r.on_roller = False
                r.purge_clean(temp, p["cal_end_mm"])
                u.park()
                return dict(temp=temp, peak=n and round(n * step, 2), rising=n is None, lowest=min(levels), refill=refill, dock=low, levels=levels)
            try:
                for i, temp in enumerate(plan):
                    b.step("Cooling in the dock", i)
                    a = cycle(temp)
                    pushes.append(a)
                    b.log(f"{temp:g} °C: " + (f"no maximum within {p['cal_push_mm']:g} mm" if a["rising"] else f"full pressure after {a['peak']:g} mm") +
                          f", kHz per step {', '.join(f'{x / 1000:.1f}' for x in a['levels'])}")
                    if a["rising"]:
                        note = f"stopped: no maximum within {p['cal_push_mm']:g} mm at {temp:g} °C"
                        break
            except (PrinterError, analyze.NoSignal) as e:
                if not pushes:
                    raise
                note = f"stopped after {len(pushes)} of {len(plan)} pushes: {e}"      # the pushes so far are good
                b.log(note)
                r.leave_after_fault()
            odd = scattered(pushes)
            if odd:
                b.log(odd)
                note = "; ".join(x for x in (note, odd) if x)
            r.finish()
            return save(r, "calibration", filament=filament, pos=r.pos, push_f=p["push_f"], note=note, purge=start, pushes=pushes,
                        proposed=propose(pushes, p["margin_mm"]),
                        curves=[dict(label=f"{a['temp']:g} °C", points=[(round((k + 1) * step, 2), round(x / 1000, 2)) for k, x in enumerate(a["levels"])])
                                for a in pushes])
    return job


# ---------------------------------------------------------------- settings test
def score(tool, filament):
    """Runs the real roller block after a real tool swap, then the travel and the refill at the part, and measures
    how much filament is still missing: mm extruded before the flow is at 90 %, compared with a full nozzle."""
    def job(b):
        with Rig(b, tool, filament) as r:
            p, base = r.p, params.cal_base(r.p)
            mm, why = b.store.length(tool, filament, base, p)
            if mm is None:
                mm = p["start_push_mm"]
                b.log(f"{why}: {mm:g} mm used")
            speed, tr, back = p["push_f"] / 60, p["score_travel_s"], p["retract_mm"]
            b.step("Starting", 0, p["score_rounds"])
            r.prepare(base)
            ref, _ = r.reference(base)
            out = []
            for i in range(p["score_rounds"]):
                b.step(f"Round {i + 1} of {p['score_rounds']}", i)
                hz, full = r.reset(f"chk{i}", base, ref)
                r.wipes()
                r.g("M83", f"G1 E-{SWAP_RETRACT} F3600", "M400")
                r.keep(SWAP_RETRACT)
                r.dock(base)
                r.on_roller = True
                r.keep(0)
                r.blowing = True
                r.g(*block.body(p, r.pos, mm, str(SWAP_RETRACT), f"M109 S{base:g} T{tool}"), "M400", "M107")
                r.on_roller = r.blowing = False
                r.keep(back)                                  # the block leaves it retracted (D-63)
                r.g(TO_PURGE, "M400")
                rec = r.record(f"test{i}", [f"G4 P{tr * 1000:.0f}", *([block.at_part(p)] if back else []), f"G1 E{p['cal_purge_mm']:g} F{p['push_f']:g}",
                                            "M400", "G4 P1000"])
                r.keep(0)
                full_mm = analyze.reach(full, 2.0, speed, hz)
                got = analyze.reach(rec, tr + back / 30, speed, hz)
                r.wipes()
                if got is None or full_mm is None:
                    raise PrinterError("the flow never reached its normal level after the block")
                out.append(round(got - full_mm, 2))
                b.log(f"round {i + 1}: {out[-1]:+.2f} mm missing")
            r.cool_wipe()
            r.finish()
            return save(r, "test", filament=filament, push_mm=mm, missing=out, mean=round(st.mean(out), 2))
    return job
