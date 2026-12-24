"""Every tunable value, in one list. The UI, the validation and the G-code all read this list (one place per value).

Speeds are G-code F values (mm/min), as they appear in the file. The defaults give the roller block that was
developed on the bench: straight onto the roller, refill and push there, one wipe.
Values that belong to one tool (roller position) or one tool + filament (push length) are measured, not typed here:
they live in store.py.
"""


def P(key, group, label, default, lo=None, hi=None, unit="", step=1, kind="number", help="", needs=None, choices=None):
    return dict(key=key, group=group, label=label, default=default, lo=lo, hi=hi, unit=unit, step=step, kind=kind,
                help=help, needs=needs, choices=choices)


GROUPS = [("before", "Before push"), ("push", "Push"), ("after", "After push"), ("job", "General"),
          ("fil", "Filament"), ("cal", "Push length"), ("score", "Settings test"), ("scan", "Roller scan")]

SPEC = [
    P("wipes_before", "before", "Wipes before", 0, 0, 4,
      help="Each one costs 3 s, in which filament can ooze out."),
    P("refill_f", "before", "Refill speed", 1800, 300, 3600, "mm/min", 60,
      help="For the 10 mm the slicer retracted before the tool change."),
    P("push_f", "push", "Push speed", 360, 60, 900, "mm/min", 30,
      help="Changing it makes the stored push lengths out of date."),
    P("start_push_mm", "push", "Default push", 2.0, 0.2, 12, "mm", 0.1, needs=("uncalibrated", "start"),
      help="For a tool and filament without a valid push length."),
    P("uncalibrated", "push", "If not calibrated", "start", kind="choice",
      choices=[("start", "Use default push"), ("stop", "Stop the export")]),
    P("hold_s", "push", "Hold after push", 0.0, 0, 10, "s", 0.1,
      help="On the roller."),
    P("pause_wipe_s", "after", "Pause before wiping", 0.0, 0, 10, "s", 0.1,
      help="Off the roller."),
    P("retract_mm", "after", "Retract after push", 1.2, 0, 3, "mm", 0.1,
      help="Until the nozzle is at the part."),
    P("wipes_after_push", "after", "Wipes after", 1, 0, 4),
    P("pause_exit_s", "after", "Pause after wiping", 0.0, 0, 10, "s", 0.1, needs=("wipes_after_push", ">0")),
    P("station_f", "job", "Move speed", 5000, 600, 6000, "mm/min", 100,
      help="At the roller."),
    P("skip_startup", "job", "Skip mesh, flow, timelapse", True, kind="bool",
      help="Skips the bed mesh, the flow calibration and the timelapse."),
    P("cal_temps", "fil", "Temperatures", [220], 180, 300, "°C", kind="list",
      help="The print temperature. Taken from the filament preset until you change it."),
    P("cal_prep_mm", "fil", "Purge", 10, 5, 40, "mm", 1,
      help="Fills the nozzle once, before the first push."),
    P("cal_end_mm", "fil", "Final purge", 5, 2, 40, "mm", 1,
      help="After the push, then cooled and wiped the same way."),
    P("cal_wipe_drop", "fil", "Cool before wiping", 20, 0, 80, "°C", 5,
      help="After the purge the nozzle cools by this much, with the part fan on, and is then wiped. Too hot leaves a strand."),
    P("cal_rounds", "cal", "Rounds", 3, 1, 5,
      help="Per temperature. The middle length counts."),
    P("cal_step_mm", "cal", "Step", 0.5, 0.5, 2, "mm", 0.5,
      help="The pressure is read during each step."),
    P("cal_grow_pct", "cal", "Minimum gain per step", 10, 3, 30, "%",
      help="Full pressure is reached when two steps in a row stay below this gain over the strongest one."),
    P("cal_push_mm", "cal", "Maximum push", 10.0, 3, 12, "mm", 0.5),
    P("cal_drop_pct", "cal", "Stop on pressure drop", 30, 15, 80, "%", 5,
      help="A step this much weaker than the strongest one: the motor may have skipped."),
    P("margin_mm", "cal", "Margin", 0.0, 0, 2, "mm", 0.1,
      help="Added to the measured length."),
    P("cal_dock_temp", "cal", "Dock temperature", 70, 0, 200, "°C", 5,
      help="Also used by the settings test."),
    P("cal_dock_s", "cal", "Dock time", 90, 5, 900, "s", 5,
      help="Before each push. Also used by the settings test."),
    P("score_rounds", "score", "Rounds", 3, 1, 10),
    P("score_travel_s", "score", "Travel time", 2.0, 2, 10, "s", 0.5,
      help="A pause that stands in for the travel."),
    P("cal_cool_temp", "score", "Wipe temperature", 170, 120, 220, "°C", 5,
      help="Before docking."),
    P("cal_first_mm", "score", "First purge", 20, 5, 60, "mm", 5),
    P("cal_soak_s", "score", "Soak time", 10, 0, 120, "s", 5,
      help="At temperature, before a check purge."),
    P("cal_wipes", "score", "Purge wipes", 2, 1, 4,
      help="After each purge."),
    P("cal_purge_mm", "score", "Check purge", 10.0, 5, 20, "mm", 1),
    P("cal_ref_tol", "score", "Reference tolerance", 5, 1, 20, "%",
      help="Three reference purges in a row must agree within this."),
    P("cal_reset_tol", "score", "Check tolerance", 10, 1, 30, "%",
      help="A check purge must match the reference within this."),
    P("scan_from_mm", "scan", "Start", 2.5, 2, 4, "mm", 0.25,
      help="Distance from the purge point. The nozzle must not touch the roller yet."),
    P("scan_f", "scan", "Speed", 60, 30, 180, "mm/min", 10),
    P("scan_edge_pct", "scan", "Contact threshold", 25, 10, 50, "%", 5,
      help="Share of the highest signal. The middle is halfway between the first and last contact."),
    P("scan_tol_mm", "scan", "Tolerance", 0.2, 0.05, 0.5, "mm", 0.05,
      help="The two passes must agree within this."),
]
BY_KEY = {s["key"]: s for s in SPEC}
DEFAULTS = {s["key"]: s["default"] for s in SPEC}
# The first four groups change the print: OrcaSlicer keeps them in the process preset. The others only steer the jobs of
# the calibration window, which keeps them itself (store.py).
PROCESS_GROUPS = ("before", "push", "after", "job")
BLOCK_KEYS = [s["key"] for s in SPEC if s["group"] in PROCESS_GROUPS]
BENCH_KEYS = [k for k in BY_KEY if k not in BLOCK_KEYS]
FILAMENT_KEYS = [s["key"] for s in SPEC if s["group"] == "fil"]      # kept per filament name


def changed(p, keys=None):
    """Only what differs from the defaults."""
    return {k: p[k] for k in keys or BY_KEY if p[k] != DEFAULTS[k]}


def describe(values):
    """The changed process settings in words, for results and messages."""
    return ", ".join(f"{BY_KEY[k]['label'].lower()} {v:g} {BY_KEY[k]['unit']}".rstrip() if BY_KEY[k]["kind"] == "number"
                     else f"{BY_KEY[k]['label'].lower()}: {v}" for k, v in values.items()) or "default settings"


def fill(p):
    """Stored values over the defaults; unknown keys (older versions) are dropped."""
    return {**DEFAULTS, **{k: v for k, v in (p or {}).items() if k in BY_KEY}}


def cal_base(p):
    t = sorted(p["cal_temps"])
    return t[len(t) // 2]


def check(p):
    """(errors, warnings): lists of (key, message). Errors: out of range, or settings that cannot work together."""
    err, warn = [], []
    for s in SPEC:
        v, k = p.get(s["key"]), s["key"]
        if s["kind"] == "bool":
            if not isinstance(v, bool):
                err.append((k, "must be on or off"))
        elif s["kind"] == "choice":
            if v not in [c[0] for c in s["choices"]]:
                err.append((k, "unknown choice"))
        elif s["kind"] == "list":
            if not isinstance(v, list) or not v or len(v) > 6 or len(set(map(str, v))) != len(v) or \
                    any(isinstance(x, bool) or not isinstance(x, (int, float)) or not s["lo"] <= x <= s["hi"] for x in v):
                err.append((k, f"1 to 6 different values from {s['lo']} to {s['hi']} {s['unit']}"))
        elif isinstance(v, bool) or not isinstance(v, (int, float)) or not s["lo"] <= v <= s["hi"]:
            err.append((k, f"must be from {s['lo']:g} to {s['hi']:g} {s['unit']}".strip()))
        elif s["step"] == 1 and not s["unit"] and v != int(v):
            err.append((k, "must be a whole number"))
    if err:
        return err, warn
    if p["wipes_after_push"] == 0:
        warn.append(("wipes_after_push", "pushed filament can end up on the part"))
        if p["pause_exit_s"] > 0:
            err.append(("pause_exit_s", "same moment as the pause before wiping when there is no wipe: use that one"))
    lo = min(p["cal_temps"])
    if p["cal_cool_temp"] >= lo:
        err.append(("cal_cool_temp", f"must be below the lowest test temperature ({lo:g} °C)"))
    if p["cal_dock_temp"] >= p["cal_cool_temp"]:
        err.append(("cal_dock_temp", f"must be below the wipe temperature ({p['cal_cool_temp']:g} °C)"))
    if lo - p["cal_wipe_drop"] <= p["cal_dock_temp"]:
        err.append(("cal_wipe_drop", f"the wipe must stay above the dock temperature ({p['cal_dock_temp']:g} °C)"))
    if p["cal_push_mm"] < 3 * p["cal_step_mm"]:
        err.append(("cal_push_mm", f"must be at least 3 steps ({3 * p['cal_step_mm']:g} mm), or no maximum can be seen"))
    if p["cal_reset_tol"] < p["cal_ref_tol"]:
        err.append(("cal_reset_tol", f"cannot be tighter than the reference purges' own limit ({p['cal_ref_tol']:g} %)"))
    if p["uncalibrated"] == "start" and p["start_push_mm"] > p["cal_push_mm"]:
        warn.append(("start_push_mm", "longer than the calibration may push: never measured"))
    return err, warn


def seconds(p, push_mm):
    """Time one block adds to the print. The refill only moves, so it adds nothing. One stock wipe about 3.0 s and
    1.0 s of station moves: from two prints of the same slice, 16 blocks with 2 wipes and a 2 mm push = +117 s."""
    wipes = p["wipes_before"] + p["wipes_after_push"]
    r = p["retract_mm"] / 1800 * 60
    return 1.0 + 3.0 * wipes + push_mm / p["push_f"] * 60 + p["hold_s"] + p["pause_wipe_s"] + p["pause_exit_s"] + r
