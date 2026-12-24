"""What the plugin remembers, in one JSON file shared by its two parts (the calibration window and the export step).

bench    settings of the calibration window (only values that differ from the defaults). The settings that change the
         print are not here: OrcaSlicer keeps them in the process preset
presets  settings that belong to a filament, by its name (only values that differ from what applies without them)
tools    roller position per tool, offset in mm from the tool's purge point
lengths  push length per tool + filament, one value per measured temperature, with the conditions it was measured in
kept     filament each tool was left retracted by a job of this window, valid until the next print starts
runs     results of scans, calibrations and settings tests, newest first
"""
import json
import os
import re
import threading
import time

from . import params

START_POS = {t: ((-6.75 if t == 0 else 6.75), -1.0) for t in range(4)}   # where the scan starts; T0 is mirrored
POS_BOX = 1.5                # a stored position may be this far from START_POS, in X and Y
MAX_PUSH = 12.0
KEEP_RUNS = 40


def filament_name(name):
    """OrcaSlicer adds "(project.3mf)" to filaments that come with a project. Without it a calibration serves every project."""
    return re.sub(r"\s*\([^()]*\.3mf\)$", "", name.strip(), flags=re.I)


class Damaged(Exception):
    pass


class Store:
    def __init__(self, folder, process=dict):
        self.process = process                          # function: the values of the process preset
        self.folder, self.path, self.lock = folder, os.path.join(folder, "rollerprimer.json"), threading.RLock()
        self.d = dict(version=2, bench={}, tools={}, lengths={}, kept={}, runs=[], park={}, presets={})
        self.temps = {}                                 # print temperature by filament name, from the slicer
        self.load()

    def load(self):
        with self.lock:
            if os.path.exists(self.path):
                try:
                    with open(self.path, encoding="utf-8") as f:
                        d = json.load(f)
                    if not isinstance(d, dict) or not all(isinstance(d.get(k), dict) for k in ("bench", "tools", "lengths")):
                        raise ValueError("not a RollerPrimer file")
                except ValueError as e:
                    raise Damaged(f"the stored values cannot be read ({self.path}): {e}") from e
                self.d.update(d)

    def save(self):
        with self.lock:
            tmp = self.path + ".new"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.d, f, indent=1)
            os.replace(tmp, self.path)

    # ---- settings
    def params(self, process=None, filament=None, preset=True):
        """All settings: process = the values of the process preset, the rest from here. filament: with its own values."""
        v, name = {**(self.process() if process is None else process), **self.d["bench"]}, filament_name(filament or "")
        if name in self.temps:
            v["cal_temps"] = [self.temps[name]]
        if name and preset:
            v.update({k: x for k, x in self.d["presets"].get(name, {}).items() if k in params.FILAMENT_KEYS})
        return params.fill(v)

    def save_bench(self, values):
        p = params.fill({k: v for k, v in dict(values).items() if k in params.BENCH_KEYS})
        err, _ = params.check(p)
        if err:
            raise ValueError("; ".join(f"{params.BY_KEY[k]['label']}: {m}" for k, m in err))
        with self.lock:
            self.d["bench"] = params.changed(p, params.BENCH_KEYS)
            self.save()

    def save_filament(self, filament, values):
        """Only what differs from what applies anyway, so a new temperature in the slicer still counts."""
        base = self.params(filament=filament, preset=False)
        p = {**base, **{k: v for k, v in dict(values).items() if k in params.FILAMENT_KEYS}}
        err, _ = params.check(p)
        if err:
            raise ValueError("; ".join(f"{params.BY_KEY[k]['label']}: {m}" for k, m in err))
        with self.lock:
            self.d["presets"][filament_name(filament)] = {k: p[k] for k in params.FILAMENT_KEYS if p[k] != base[k]}
            self.save()

    # ---- roller position
    def position(self, tool):
        r = self.d["tools"].get(str(tool))
        return (r["dx"], r["dy"]) if r else START_POS[tool]

    def set_position(self, tool, dx, dy, source):
        sx, sy = START_POS[tool]
        if abs(dx - sx) > POS_BOX or abs(dy - sy) > POS_BOX:
            raise ValueError(f"({dx:.2f}, {dy:.2f}) is more than {POS_BOX} mm from where the roller should be")
        with self.lock:
            self.d["tools"][str(tool)] = dict(dx=round(dx, 2), dy=round(dy, 2), source=source, when=stamp())
            self.save()

    # ---- push length
    def set_length(self, tool, filament, points, push_f, source, pos=None, run=None):
        """run = the result it comes from. pos = the roller position it was measured at (default: the one stored now)."""
        pts = {f"{float(t):g}": round(float(mm), 2) for t, mm in points.items()}
        if not pts or any(not 0.2 <= mm <= MAX_PUSH for mm in pts.values()):
            raise ValueError(f"push lengths must be from 0.2 to {MAX_PUSH:g} mm")
        dx, dy = pos or self.position(tool)
        with self.lock:
            self.d["lengths"][f"T{tool}|{filament_name(filament)}"] = dict(points=pts, push_f=push_f, dx=dx, dy=dy, source=source, when=stamp(), run=run)
            self.save()

    def length(self, tool, filament, temp, p):
        """(mm, "") from the calibration, or (None, why not)."""
        r = self.d["lengths"].get(f"T{tool}|{filament_name(filament)}")
        if not r:
            return None, "not calibrated"
        if r["push_f"] != p["push_f"]:
            return None, f"calibrated at {r['push_f']:g} mm/min, the push speed is now {p['push_f']:g}"
        dx, dy = self.position(tool)
        if abs(dx - r["dx"]) > 0.3 or abs(dy - r["dy"]) > 0.3:
            return None, "the roller position was changed after the calibration"
        pts = sorted((float(t), mm) for t, mm in r["points"].items())
        if temp < pts[0][0] - 5 or temp > pts[-1][0] + 5:
            return None, f"not measured near {temp:g} °C"
        if temp <= pts[0][0]:
            return pts[0][1], ""
        for (t0, a), (t1, b) in zip(pts, pts[1:]):
            if temp <= t1:
                return round(a + (b - a) * (temp - t0) / (t1 - t0), 2), ""
        return pts[-1][1], ""

    # ---- filament position after a job of the window
    def kept(self, tool, job):
        """mm retracted, or None if unknown or if a print has started since (job = start time of the last print)."""
        r = self.d["kept"].get(str(tool))
        return r[0] if r and r[1] == job else None

    def set_kept(self, tool, mm, job):
        with self.lock:
            self.d["kept"][str(tool)] = [mm, job]
            self.save()

    # ---- results
    def add_run(self, run):
        with self.lock:
            self.d["runs"] = [run] + self.d["runs"][:KEEP_RUNS - 1]
            self.save()

    def run(self, rid):
        r = next((r for r in self.d["runs"] if r["id"] == rid), None)
        if r is None:
            raise ValueError("that result is no longer stored")
        return r


def stamp():
    return time.strftime("%Y-%m-%d %H:%M")
