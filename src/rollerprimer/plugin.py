"""What OrcaSlicer sees: the slicing step with its settings (process preset), and the calibration window."""
import json
import os

import orca

from . import generate, params, ui
from .app import App
from .store import Store
from .u1 import clean_host


def folder():
    """The same folder for every version. Orca's own name for it carries the file name, so also the version number."""
    d = os.path.join(os.path.dirname(str(orca.host.plugin.storage()).rstrip("/\\")), "rollerprimer")
    os.makedirs(d, exist_ok=True)
    return d


def filaments():
    return list(orca.host.preset_bundle().current_filament_preset_names())


def temps():
    """Print temperature by tool, from the filament presets."""
    out = []
    for p in orca.host.preset_bundle().current_filament_presets():
        v = p.config_value("nozzle_temperature")
        v = v[0] if isinstance(v, (list, tuple)) else str(v).split(",")[0]
        out.append(float(v))
    return out


def address():
    return orca.host.preset_bundle().current_printer_preset().config_value("print_host")


asked = []                                              # hosts the user was asked about in this session


def hosts_file():
    """Orca does not tell a plugin its folder while it loads, so this goes by where the plugin itself sits."""
    here = os.path.abspath(__file__)
    while os.path.dirname(here) != here:
        here = os.path.dirname(here)
        if os.path.basename(here) == "orca_plugins":
            return os.path.join(here, "plugin_data", "rollerprimer", "hosts.json")
    return None


def hosts():
    """The printers the user has been asked about, kept in a file: at start-up Orca may load plugins before the presets."""
    try:
        with open(hosts_file(), encoding="utf-8") as f:
            return asked + [h for h in json.load(f) if isinstance(h, str) and h not in asked]
    except (OSError, ValueError, TypeError):
        return list(asked)


def ask_permissions():
    """Everything in one question. A bare host covers every page on it; without this Orca asks for each web address."""
    known = hosts()
    try:
        name = clean_host(address())[7:].split(":")[0]
    except Exception:                                   # no address yet, or presets not loaded
        name = None
    if name and name not in known:
        known.append(name)
        try:
            os.makedirs(os.path.dirname(hosts_file()), exist_ok=True)
            with open(hosts_file(), "w", encoding="utf-8") as f:
                json.dump(known, f)
        except (OSError, TypeError):                    # not kept: Orca asks again next time
            pass
    asked[:] = known
    # threading: the printer jobs run beside the window, not in it
    orca.request_permissions(threading=True, **({"network_http": [f"http://{h}" for h in known]} if known else {}))


class RollerPrimerBlocks(orca.slicing.SlicingPipelineCapabilityBase):
    """Runs on the slicing thread: no windows from here. It reads the stored values fresh at every slice."""
    live = None                                         # the one Orca made; the calibration window asks it for the settings

    def on_load(self):
        RollerPrimerBlocks.live = self

    def on_unload(self):
        RollerPrimerBlocks.live = None

    def get_name(self):
        return "RollerPrimer"

    # ---- settings, kept by Orca in the process preset
    def has_config_ui(self):
        return True

    def get_config_ui(self):
        return ui.build("config.html")

    def values(self):
        v = json.loads(self.get_config() or "{}")
        return {k: x for k, x in v.items() if k in params.BLOCK_KEYS}

    def execute(self, ctx):
        if ctx.step != orca.slicing.Step.psGCodePostProcess:
            return orca.ExecutionResult.success()
        try:
            with open(ctx.gcode_path, encoding="utf-8", newline="") as f:
                text = f.read()
            nl = "\r\n" if "\r\n" in text else "\n"
            lines = text.split(nl)
            if generate.done_already(lines):
                return orca.ExecutionResult.skipped("already done")
            out, report = generate.build(lines, Store(folder()), self.values())
        except generate.Refused as e:
            return orca.ExecutionResult.failure(orca.PluginResult.FatalError, f"RollerPrimer: {e}")
        except Exception as e:                         # the file has not been touched yet
            return orca.ExecutionResult.failure(orca.PluginResult.FatalError, f"RollerPrimer: {type(e).__name__}: {e}")
        with open(ctx.gcode_path, "w", encoding="utf-8", newline="") as f:
            f.write(nl.join(out))
        print(f"RollerPrimer: {summary(report)}", flush=True)
        return orca.ExecutionResult.success(summary(report))


class RollerPrimerCalibration(orca.script.ScriptPluginCapabilityBase):
    """Started from the Plugins window or the Speed Dial. Opens one window; a second start brings nothing new."""
    app = window = None

    def get_name(self):
        return "RollerPrimer calibration"

    def execute(self):
        if self.app is None:
            self.app = App(folder(), filaments, address, lambda: RollerPrimerBlocks.live.values(),
                           lambda name: name in hosts(), temps)
        if self.window is None or not self.window.is_open():
            self.window = orca.host.ui.create_window(html=ui.build("page.html"), title="RollerPrimer calibration", width=1180, height=720,
                                                     on_message=self.on_message, on_close=self.on_close)
        return orca.ExecutionResult.success()

    def on_message(self, data):
        if self.window is not None:
            self.window.post(self.app.handle(data))

    def on_close(self):
        self.window = None                              # a running job goes on; opening the window again shows it


def summary(r):
    if not r["blocks"]:
        return "; ".join(r["notes"])
    f = r["figures"]
    return (f"{len(r['blocks'])} roller blocks, +{f['seconds'] / 60:.1f} min, "
            f"+{sum(f['mm'].values()):.0f} mm filament" + ("; " + "; ".join(r["notes"]) if r["notes"] else ""))


@orca.plugin
class RollerPrimerPlugin(orca.base):
    def register_capabilities(self):
        ask_permissions()
        orca.register_capability(RollerPrimerBlocks)
        orca.register_capability(RollerPrimerCalibration)
