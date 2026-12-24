"""What the calibration window can do. Plain Python: the Orca part (plugin.py) and the browser preview both talk to this.

handle(message) runs on Orca's window thread, so it never waits for the printer: that happens in threads, and the page
asks for the state once a second.
"""
import os
import threading
import time

from . import bench, params
from .store import MAX_PUSH, START_POS, Damaged, Store, filament_name
from .u1 import BLOCKED, U1, PrinterError, clean_host
from .version import VERSION

NO_ADDRESS = "Set the printer's address in OrcaSlicer first: the connection button next to Printer"


class App:
    def __init__(self, folder, filaments=list, address=str, process=dict, allowed=lambda name: True, temps=list):
        """The last five are functions that ask the slicer: filament names by tool, printer address, process settings,
        whether the slicer lets us reach a host, and print temperatures by tool. Trying without that brings up one question per web address."""
        self.host, self.values = "", {}
        try:
            self.store = Store(folder, lambda: self.values)
        except Damaged:                                 # keep the damaged file for the user, start with the defaults
            path = os.path.join(folder, "rollerprimer.json")
            os.replace(path, path + time.strftime(".damaged-%Y%m%d-%H%M%S"))
            self.store = Store(folder, lambda: self.values)
        self.filaments, self.address, self.process, self.allowed, self.temps = filaments, address, process, allowed, temps
        self.names, self.degrees = [], []
        self.bench = bench.Bench(self.store, self.client)
        self.printer = dict(ok=False, text=NO_ADDRESS, tools=[], when=0)
        self.refreshing = False
        self.read()

    def client(self):
        if not self.host:
            raise ValueError(NO_ADDRESS)
        if not self.allowed(self.host.split(":")[0]):
            raise PrinterError(BLOCKED)
        return U1(self.host)

    def read(self):
        """Asks the slicer. Only from its window thread, so never from a job."""
        old = self.host
        for name, fn, kind in (("names", self.filaments, list), ("host", self.address, str), ("values", self.process, dict), ("degrees", self.temps, list)):
            try:
                setattr(self, name, kind(fn() or kind()))
            except Exception:                           # the slicer is busy or closing: keep the last answer
                pass
        self.names = [filament_name(n) for n in self.names]
        s = params.BY_KEY["cal_temps"]
        self.store.temps = {n: t for n, t in zip(self.names, self.degrees) if n and isinstance(t, (int, float)) and s["lo"] <= t <= s["hi"]}
        try:
            self.host = clean_host(self.host)[7:] if self.host.strip() else ""
        except ValueError:
            self.host = ""
        if self.host != old and not self.bench.state["running"]:
            self.printer = dict(ok=False, text="Connecting" if self.host else NO_ADDRESS, tools=[], when=0)
            self.refresh(docks=True)

    # ---- printer status, in its own thread
    def refresh(self, docks=False):
        if self.refreshing or not self.host:
            return
        self.refreshing = True
        threading.Thread(target=self._refresh, args=(docks,), daemon=True).start()

    def _refresh(self, docks):
        try:
            u = self.client()
            u.ready()
            tools = [dict(state=("on the carriage" if t["active_pin"] else "parked" if t["park_pin"] else "unknown"),
                          temp=round(t["temperature"]), target=round(t.get("target") or 0)) for t in u.tools()]
            job = u.query({"print_stats": ["state"]})["print_stats"]["state"]
            if docks or not self.store.d["park"]:
                d = u.dock_positions()
                if d:
                    self.store.d["park"] = d
                    self.store.save()
            self.printer = dict(ok=True, text="Printing" if job == "printing" else "Paused" if job == "paused" else "Ready",
                                busy=job in ("printing", "paused"), tools=tools, when=time.time())
        except (PrinterError, ValueError) as e:
            self.printer = dict(ok=False, text=str(e), tools=[], when=time.time())
        except Exception:                               # something answers there, but not as a U1 does
            self.printer = dict(ok=False, text="no Snapmaker U1 at this address", tools=[], when=time.time())
        finally:
            self.refreshing = False

    # ---- messages from the page
    def handle(self, m):
        kind = m.get("type")
        self.read()
        if kind == "poll":
            if time.time() - self.printer["when"] > 5 and not self.bench.state["running"]:
                self.refresh()
            return self.state()
        if kind == "schema":
            return dict(type="schema", spec=params.SPEC, groups=params.GROUPS, bench=params.BENCH_KEYS, defaults=params.DEFAULTS, version=VERSION,
                        start=START_POS, max_push=MAX_PUSH)
        if kind == "check":
            err, warn = params.check(params.fill(m.get("values")))
            return dict(type="check", errors=err, warnings=warn)
        if kind == "action":
            try:
                fn = getattr(self, "do_" + str(m.get("name")), None)
                if fn is None:
                    raise ValueError("unknown action")
                note = fn(**(m.get("args") or {}))
                return dict(self.state(), reply=dict(id=m.get("id"), ok=True, note=note or ""))
            except (PrinterError, ValueError, KeyError, TypeError) as e:
                return dict(self.state(), reply=dict(id=m.get("id"), ok=False, note=str(e)))
            except Exception as e:                      # for example a full disk: tell the user, keep the window alive
                return dict(self.state(), reply=dict(id=m.get("id"), ok=False, note=f"{type(e).__name__}: {e}"))
        return dict(type="none")

    def state(self):
        d, s = self.store.d, self.bench.state
        p = self.store.params()
        return dict(type="state", host=self.host, printer=self.printer, values=p, filaments=self.names[:4],
                    own=[{k: q[k] for k in params.FILAMENT_KEYS} for q in (self.store.params(filament=n) for n in (self.names + [""] * 4)[:4])],
                    process=params.describe(params.changed(p, params.BLOCK_KEYS)),
                    tools=[dict(tool=t, pos=self.store.position(t), info=d["tools"].get(str(t))) for t in range(4)],
                    lengths=[dict(tool=int(k[1]), filament=k[3:], **v, stale=self.stale(k, v, p)) for k, v in sorted(d["lengths"].items())],
                    runs=d["runs"], job={k: v for k, v in s.items()}, placed=self.bench.placed)

    def stale(self, key, rec, p):
        temp = float(next(iter(rec["points"])))
        return self.store.length(int(key[1]), key[3:], temp, p)[1]

    # ---- actions
    def run(self, name, job, confirmed):
        if self.bench.placed:
            raise ValueError("a tool rests on the roller: press Accept or Park tool first")
        self.client()                                   # no address: say so before anything starts
        self.bench.start(name, job, confirmed)

    def do_scan(self, tool, confirmed=False):
        self.run(f"Roller scan, T{int(tool)}", bench.scan(int(tool)), confirmed)

    def do_calibrate(self, tool, filament, confirmed=False):
        self.run(f"Calibration, T{int(tool)}", bench.calibrate(int(tool), need(filament)), confirmed)

    def do_test(self, tool, filament, confirmed=False):
        self.run(f"Settings test, T{int(tool)}", bench.score(int(tool), need(filament)), confirmed)

    def do_place(self, tool, x, confirmed=False):
        """Moves the tool onto the roller at x for a look. Once one is there, a new value needs no new confirmation."""
        self.client()
        tool, x = int(tool), round(float(x), 2)
        self.bench.start(f"T{tool} on the roller", bench.place(tool, x), confirmed is True or bool(self.bench.placed))

    def do_accept(self):
        def source(m):
            r = next((r for r in self.store.d["runs"] if r["kind"] == "scan" and r["tool"] == m["tool"]), None)
            return "scan" if r and r["dx"] == m["dx"] else "typed"
        self.bench.start("Accept", bench.accept(source), bool(self.bench.placed))

    def do_park(self, confirmed=False):
        self.client()
        self.bench.start("Park tool", bench.park, confirmed)

    def do_stop(self):
        self.bench.cancel.set()
        return "Stopping"

    def do_reset_position(self, tool):
        self.store.d["tools"].pop(str(int(tool)), None)
        self.store.save()

    def do_accept_lengths(self, id, points):
        r = self.store.run(id)
        bad = [t for t in points if t not in r["proposed"]]
        if bad:
            raise ValueError("only temperatures that were measured can be stored")
        self.store.set_length(r["tool"], r["filament"], {t: float(v) for t, v in points.items()}, r["push_f"], "calibration", r.get("pos"), id)
        return "Stored"

    def do_forget_length(self, tool, filament):
        self.store.d["lengths"].pop(f"T{int(tool)}|{filament}", None)
        self.store.save()

    def do_save_settings(self, values, filament=""):
        """With a filament: its own settings go to its name, the others to all."""
        if filament:
            self.store.save_filament(filament, values)
            values = {k: v for k, v in dict(values).items() if k not in params.FILAMENT_KEYS}
        self.store.save_bench(values)
        return "Saved"


def need(filament):
    f = str(filament or "").strip()
    if not f:
        raise ValueError("OrcaSlicer has no filament for this tool")
    return f
