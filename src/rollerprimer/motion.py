"""Snapmaker U1 motion model for G-code checking (10 Dec 2026).

Geometry comes from the printer's own config and firmware source, not from guesses:
- park positions: printer_data/config/persistent/extruder_config.json (PARK below),
  which the firmware prefers over printer.cfg (kinematics/extruder.py, get_extruder_config);
- grab_dir, horizontal_move_x 10, retract_x_dist 1.5, y_idle 250, speeds: printer.cfg [extruderN];
- idle point: extras/flow_calibrator.py cmd_MOVE_TO_XY_IDLE_POSITION (Y out first when above y_idle);
- discard offsets and the cut / brush / discard relative moves: fluidd.cfg stock macros.
"""
MACHINE = {"x": (0.0, 271.0), "y": (0.0, 335.0)}          # stepper position_min/max
PRINTABLE = {"x": (0.5, 270.5), "y": (1.0, 271.0)}        # machine printable_area (Orca preset)
MAX_VELOCITY = 500.0                                       # mm/s, [printer]
Y_IDLE = 250.0
STATION_Y = PRINTABLE["y"][1]                              # beyond the bed: purge / roller / brush / docks
GRAB_DIR = {0: True, 1: False, 2: False, 3: False}         # extruder_grab_dir
H_MOVE_X, RETRACT_X = 10.0, 1.5
FAST_MOVE, SLOW_MOVE, GRAB_SPEED = 400.0, 60.0, 10.0       # mm/s, tool change speeds
IDLE_SPEED = 200.0                                         # MOVE_TO_XY_IDLE_POSITION default SPEED
ROLLER_DX, ROLLER_DY = 6.75, -1.0                          # roller centre from the purge point (T0 mirrored)
# ROUGHLY_CLEAN_NOZZLE_WITH_DISCARD = MOVE_TO_DISCARD_FILAMENT_POSITION + these three, in this order (fluidd.cfg);
# their relative moves sum to zero, so the stock wipe ends at the purge point
STOCK_WIPE = ("INNER_CUTOFF_BASE_DISCARD", "INNER_ROUGHLY_CLEAN_NOZZLE_BASE_DISCARD",
              "INNER_DISCARD_FILAMENT_BASE_DISCARD")


# Dock positions of the printer this was developed on. Another U1 differs by a few tenths of a millimetre; the
# plugin reads that printer's own values when it connects (set_park). They only matter for the check: the blocks
# themselves use moves relative to the stock purge point.
PARK = {0: (34.87, 332.2), 1: (102.43, 332.2), 2: (169.86, 332.2), 3: (237.38, 332.2)}
DEFAULT_PARK = dict(PARK)


def set_park(d):
    """d = {"0": [x, y], ...} read from the printer; anything incomplete or far off is ignored."""
    PARK.update(DEFAULT_PARK)
    try:
        new = {int(k): (float(v[0]), float(v[1])) for k, v in (d or {}).items()}
    except (TypeError, ValueError, IndexError):
        return False
    if set(new) != set(DEFAULT_PARK) or any(abs(new[t][i] - DEFAULT_PARK[t][i]) > 5 for t in new for i in (0, 1)):
        return False
    PARK.update(new)
    return True


def idle_point(t, x_off=0.0, y_off=0.0):
    px = PARK[t][0]
    x = px + (1 if GRAB_DIR[t] else -1) * (H_MOVE_X - RETRACT_X)
    if t == 0:
        x -= 2
    return (x + x_off, Y_IDLE + y_off)


def discard_offset(t):
    """X/Y offsets of MOVE_TO_DISCARD_FILAMENT_POSITION from the idle point (fluidd.cfg; T0 mirrored)."""
    return (3.5 if t == 0 else -1.5), 50.5


def discard_point(t):
    return idle_point(t, *discard_offset(t))


def roller_point(t, pos=None):
    x, y = discard_point(t)
    dx, dy = pos or (-ROLLER_DX if t == 0 else ROLLER_DX, ROLLER_DY)
    return (x + dx, y + dy)


def path_to_idle(pos, t, x_off=0.0, y_off=0.0):
    """Waypoints of MOVE_TO_XY_IDLE_POSITION_EXTRUDER (firmware order)."""
    tx, ty = idle_point(t, x_off, y_off)
    x, y = pos
    if (x, y) == (tx, ty):
        return []
    if y > Y_IDLE:
        return [(x, Y_IDLE), (tx, Y_IDLE), (tx, ty)]
    return [(tx, y), (tx, ty)]


INSERT_BUFFER = 5.0                                        # insertion_buffer_dist default


def _approach(pos, x_target, grab):
    """Firmware approach to a dock column: Y out first when above y_idle, else X first then Y."""
    x, y = pos
    o = (1 if not grab else -1) * 0.5      # [1, -1][grab_dir] * 0.5
    if y > Y_IDLE:
        return [((x, Y_IDLE), FAST_MOVE), ((x_target + o, Y_IDLE), FAST_MOVE), ((x_target, Y_IDLE), FAST_MOVE)]
    return [((x_target + o, y), FAST_MOVE), ((x_target, y), FAST_MOVE), ((x_target, Y_IDLE), FAST_MOVE)]


def path_tool_change(pos, old, new):
    """Waypoints (point, speed mm/s) of T<new>, in the order of kinematics/extruder.py:
    park the active tool (if another one), then pick the new tool; ends at the new tool's idle point.
    T<n> for the tool already on the carriage does nothing ("Extruder ... already active")."""
    if old == new:
        return []
    pts = []
    cur = pos
    if old is not None:
        px, py = PARK[old]
        xm = px + (-1 if not GRAB_DIR[old] else 1) * (H_MOVE_X - RETRACT_X)
        pts += _approach(cur, xm, GRAB_DIR[old])
        yb = max(py - INSERT_BUFFER, Y_IDLE)
        pts += [((xm, yb), FAST_MOVE), ((xm, py), SLOW_MOVE), ((px, py), SLOW_MOVE), ((px, Y_IDLE), FAST_MOVE)]
        cur = (px, Y_IDLE)
    nx, ny = PARK[new]
    g = GRAB_DIR[new]
    pts += _approach(cur, nx, g)
    yb = max(ny - INSERT_BUFFER, Y_IDLE)
    xg = nx + (1 if g else -1) * H_MOVE_X
    pts += [((nx, yb), FAST_MOVE), ((nx, ny), SLOW_MOVE), ((xg, ny), GRAB_SPEED),
            ((xg + (-1 if g else 1) * RETRACT_X, ny), GRAB_SPEED), ((xg + (-1 if g else 1) * RETRACT_X, Y_IDLE), FAST_MOVE)]
    return pts


def rel_path(pos, steps):
    pts, (x, y) = [], pos
    for dx, dy in steps:
        x, y = x + dx, y + dy
        pts.append((x, y))
    return pts


def cutoff_steps(t):  # INNER_CUTOFF_BASE_DISCARD
    s = 9.5 if t != 0 else -9.5
    return [(0, -1)] + [(s, 0), (-s, 0)] * 3 + [(0, 1)]


def clean_steps(t):  # INNER_ROUGHLY_CLEAN_NOZZLE_BASE_DISCARD ACTION=4 (default)
    m = 1 if t != 0 else -1
    body = [(m, 15), (0, -15), (m, 15), (0, -15), (m, 15), (0, -15), (m, 15), (m, -8), (-5 * m, -7)]
    return [(0, 10)] + body + [(0, -10)]


def discard_steps(t, d=8.0):  # INNER_DISCARD_FILAMENT_BASE_DISCARD (d = 5.5..8, rotating; worst case)
    s = 10 if t != 0 else -10
    return [(0, -d)] + [(s, 0), (-s, 0)] * 2 + [(0, d)]
