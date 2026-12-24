"""Printer access over Moonraker. Every safety rule of the bench scripts lives here.

What is on the carriage is read from each tool's own pins (active_pin / state), never from toolhead.extruder: that
name stays set after a tool is parked.
"""
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


BLOCKED = "OrcaSlicer has not allowed this printer address yet: switch RollerPrimer off and on in the Plugins window, and answer Yes"


class PrinterError(Exception):
    pass


def tool_name(t):
    return "extruder" if t == 0 else f"extruder{t}"


def clean_host(text):
    """'192.168.1.20' or 'http://host:7125/' -> 'http://192.168.1.20:7125'. Raises ValueError."""
    t = str(text).strip().rstrip("/")
    m = re.fullmatch(r"(?:http://)?([A-Za-z0-9.\-]+)(?::(\d{1,5}))?", t)
    if not m or not 0 < int(m[2] or 7125) < 65536:
        raise ValueError("enter the printer's address, for example 192.168.1.20")
    return f"http://{m[1]}:{m[2] or 7125}"


class U1:
    def __init__(self, host):
        self.base = clean_host(host)

    def _open(self, path, data=None, timeout=10):
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise FileNotFoundError(path) from e
            raise PrinterError(f"the printer refused a command: {e.read()[:300].decode(errors='replace')}") from e
        except (urllib.error.URLError, OSError) as e:
            if isinstance(getattr(e, "reason", e), PermissionError):
                raise PrinterError(BLOCKED) from e
            raise PrinterError(f"no answer from the printer ({getattr(e, 'reason', e)})") from e

    def query(self, objects):
        q = "&".join(urllib.parse.quote(k) + ("=" + ",".join(v) if v else "") for k, v in objects.items())
        return json.loads(self._open("/printer/objects/query?" + q))["result"]["status"]

    def ready(self):
        s = self.query({"webhooks": []})["webhooks"]
        if s.get("state") != "ready":
            raise PrinterError(f"the printer is not ready: {s.get('state')} {s.get('state_message', '')[:200]}")

    def idle(self):
        s = self.query({"print_stats": ["state"]})["print_stats"]["state"]
        if s in ("printing", "paused"):
            raise PrinterError(f"the printer is {s}: nothing was sent")

    def tools(self):
        s = self.query({tool_name(t): ["state", "active_pin", "park_pin", "temperature", "target"] for t in range(4)})
        return [s[tool_name(t)] for t in range(4)]

    def mounted(self):
        return [t for t, e in enumerate(self.tools()) if e["active_pin"]]

    def require(self, tool):
        m = self.mounted()
        if m != [tool]:
            raise PrinterError(f"T{tool} is not on the carriage (found: {', '.join(f'T{x}' for x in m) or 'nothing'})")
        for _ in range(10):
            if self.tools()[tool]["state"] == "ACTIVATE":
                return
            time.sleep(1)
        raise PrinterError(f"T{tool} did not report itself as active")

    def gcode(self, script, timeout=300):
        r = self._open("/printer/gcode/script", json.dumps({"script": script}).encode(), timeout)
        if json.loads(r).get("result") != "ok":
            raise PrinterError(f"the printer refused a command: {r[:200]!r}")
        self.ready()

    def home(self):
        if not self.query({"toolhead": ["homed_axes"]})["toolhead"]["homed_axes"].startswith("xy"):
            self.gcode("G28 X Y")

    def pickup(self, tool):
        self.ready()
        self.home()
        m = self.mounted()
        if m and m != [tool]:
            raise PrinterError(f"T{m[0]} is on the carriage: park it first")
        if not m:
            self.gcode(f"T{tool}\nM400")
        self.require(tool)

    def park(self):
        for t in self.mounted():
            self.gcode(f"PARK_{tool_name(t).upper()}\nM400")
        if self.mounted():
            raise PrinterError("a tool is still on the carriage")

    def heaters_off(self):
        """Until the printer confirms it."""
        why = "a heater is still on"
        for _ in range(4):
            try:
                self.gcode("TURN_OFF_HEATERS", 30)
                if not any(t["target"] for t in self.tools()):
                    return
            except PrinterError as e:
                why = str(e)
            time.sleep(2 * self.wait)
        raise PrinterError(f"the heaters did not switch off: {why}")

    def finish(self):
        """End of every job: heaters off, tool parked, carriage to the middle of the bed."""
        self.idle()
        self.heaters_off()
        self.home()
        self.park()
        self.gcode("G90\nG0 X135 Y167 F6000\nM400")

    def temperature(self, tool):
        n = tool_name(tool)
        return round(self.query({n: ["temperature"]})[n]["temperature"], 1)

    def fan(self, tool):
        """Speed of the tool's own part fan, 0 to 1."""
        n = "fan" if tool == 0 else f"fan_generic e{tool}_fan"
        return self.query({n: ["speed"]})[n]["speed"]

    def has_filament(self, tool):
        s = self.query({"print_task_config": ["filament_exist"]})["print_task_config"].get("filament_exist")
        return bool(s and s[tool])

    # ---- filament position: the printer follows it during prints only, not for the jobs of this plugin
    def last_job(self):
        jobs = json.loads(self._open("/server/history/list?limit=1&order=desc"))["result"]["jobs"]
        return jobs[0]["start_time"] if jobs else 0

    def retracted(self, tool):
        """mm the last print left retracted in this tool."""
        n = tool_name(tool)
        return round(min(10.0, max(0.0, -self.query({n: ["printing_e_pos"]})[n]["printing_e_pos"])), 2)

    def position(self):
        """Where the head was last sent, in the coordinates of G1."""
        return tuple(self.query({"gcode_move": ["gcode_position"]})["gcode_move"]["gcode_position"][:2])

    # ---- roller sensor
    def print_time(self):
        """The end of everything sent so far, on the clock of the sensor recordings."""
        return self.query({"toolhead": ["print_time"]})["toolhead"]["print_time"]

    def replies(self, n):
        items = json.loads(self._open(f"/server/gcode_store?count={min(n, 1000)}"))["result"]["gcode_store"]
        return [(i["time"], i["message"]) for i in items if i["type"] == "response"]

    def start_recording(self, tool, name):
        for _ in range(2):       # the command is a switch: a recording left on by an earlier stop is ended first
            self.gcode(f"FREQUENCY_MEASURE PROBE={tool_name(tool)} NAME={name}")
            if any("measurements started" in m for _, m in self.replies(4)):
                return
        raise PrinterError("the sensor recording does not start")

    def burst(self, tool, seconds, gap=0.01, workers=8):
        """Sensor values during the next seconds, [(printer's time, Hz)]. One reading and its reply take 20 to 70 ms, so
        several requests run side by side; values and times are then read once from the printer's own log. Now and then the network loses the start of
        a connection, which is then tried again a second later (real printer, 24 Dec 2026): such a reading is given up."""
        data = json.dumps({"script": f"INDUCTANCE_COIL_QUERY PROBE={tool_name(tool)}"}).encode()
        lock, sent, failed, t0 = threading.Lock(), [0], [], time.monotonic()

        def work():
            while len(failed) <= max(1, seconds / gap / 10):
                with lock:
                    i = sent[0]
                    if max(i * gap, time.monotonic() - t0) >= seconds:
                        return
                    sent[0] += 1
                time.sleep(max(0.0, t0 + i * gap - time.monotonic()))
                try:
                    self._open("/printer/gcode/script", data, 0.3)
                except Exception as e:
                    failed.append(e)
        crew = [threading.Thread(target=work, daemon=True) for _ in range(workers)]
        for c in crew:
            c.start()
        for c in crew:
            c.join()
        n = sent[0] - len(failed)
        if len(failed) > max(1, seconds / gap / 10):
            late = all(isinstance(getattr(f.__cause__, "reason", f.__cause__), TimeoutError) for f in failed)
            raise PrinterError(f"the sensor answers too slowly ({len(failed)} of {sent[0]} readings lost): is a camera stream open?") if late else \
                failed[0] if isinstance(failed[0], PrinterError) else PrinterError(f"the sensor could not be read ({failed[0]})")
        out = [(t, float(m[1])) for t, m in ((t, re.search(r"capture_freq: (\d+)", x)) for t, x in self.replies(2 * n + 10)) if m][-n:]
        if len(out) < max(3, 0.6 * seconds / gap) or max(b[0] - a[0] for a, b in zip(out, out[1:])) > 0.06:
            raise PrinterError(f"the sensor answers too slowly ({len(out)} values in {seconds:.2f} s): is a camera stream open?")
        return out

    def recording(self, tool, name, clock=False):
        """The sensor recording as [(seconds, Hz)], once the file has stopped growing. clock: the printer's own times."""
        path = f"/server/files/gcodes/frequency_data/frequency-{tool_name(tool)}-{name}.csv"
        last = 0
        for _ in range(20):
            time.sleep(1.5 * self.wait)
            try:
                rows = self._open(path, timeout=30).decode(errors="replace").splitlines()[1:]
            except FileNotFoundError:
                continue
            if len(rows) > 1000 and len(rows) == last:
                out = [tuple(map(float, r.split(",")[:2])) for r in rows if r.count(",") >= 1]
                return out if clock else [(t - out[0][0], hz) for t, hz in out]
            last = len(rows)
        raise PrinterError("no sensor recording arrived")

    wait = 1.0                   # tests shorten the waits

    def dock_positions(self):
        """The dock positions saved by the printer, {} if they cannot be read."""
        try:
            d = json.loads(self._open("/server/files/config/persistent/extruder_config.json"))
            return {str(t): d[tool_name(t)]["xy_park_position"] for t in range(4)}
        except (PrinterError, FileNotFoundError, ValueError, KeyError, TypeError):
            return {}
