"""Time and filament figures in the G-code: which slicer lines change once the roller blocks are added."""
import math
import re


def fmt_time(s):
    s = int(round(s))
    d, h, m = s // 86400, s % 86400 // 3600, s % 3600 // 60
    return " ".join([f"{d}d"] * (d > 0) + [f"{h}h"] * (d + h > 0) + [f"{m}m"] * (s >= 60) + [f"{s % 60}s"])


def parse_time(t):
    return sum(int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u] for n, u in re.findall(r"(\d+)([dhms])", t))


def key(lines, name):
    pre = f"; {name} = "
    return next((l[len(pre):] for l in reversed(lines) if l.startswith(pre)), None)


def nums(text):
    return [float(x) for x in re.split(r"[;,]\s*", text)] if text else []


def updates(lines, blocks):
    """{line index: new text}. blocks: dicts(at = index after which the block is added, tool, layer, used, seconds). used = mm of filament."""
    out, warn = {}, []
    total = key(lines, "estimated printing time (normal mode)")
    old = parse_time(total) if total else 0
    add = sum(b["seconds"] for b in blocks)
    if not old:
        warn.append("no print time found in the file: time not updated")
    mm = {t: sum(b["used"] for b in blocks if b["tool"] == t) for t in range(4)}
    used = nums(key(lines, "filament used [mm]"))
    per_tool = len(used) == 4
    if not per_tool:
        warn.append("filament figures are not listed per tool: filament not updated")
    dia, den = nums(key(lines, "filament_diameter")), nums(key(lines, "filament_density"))
    cost = nums(key(lines, "filament_cost"))
    cm3 = [mm[t] * math.pi * (dia[t] / 2) ** 2 / 1000 if len(dia) == 4 else 0 for t in range(4)]
    g = [cm3[t] * den[t] if len(den) == 4 else 0 for t in range(4)]
    money = [g[t] * cost[t] / 1000 if len(cost) == 4 else 0 for t in range(4)]
    order = sorted(blocks, key=lambda b: b["at"])
    k = done = 0
    for i, l in enumerate(lines):
        while k < len(order) and order[k]["at"] < i:
            done += order[k]["seconds"]
            k += 1
        m = re.match(r"^M73 P(\d+) R(\d+)$", l)
        if m and old:
            pct, left = int(m[1]), int(m[2])
            if pct < 100:
                out[i] = f"M73 P{min(99, int(100 * (old * pct / 100 + done) / (old + add)))} R{round(left + (add - done) / 60)}"
            continue
        if not l.startswith("; ") or " = " not in l:
            continue
        name, val = l[2:].split(" = ", 1)
        if name == "estimated printing time (normal mode)" and old:
            out[i] = f"; {name} = {fmt_time(old + add)}"
        elif name == "estimated first layer printing time (normal mode)":
            out[i] = f"; {name} = {fmt_time(parse_time(val) + sum(b['seconds'] for b in blocks if b['layer'] <= 0))}"
        elif per_tool and name in ("filament used [mm]", "filament used [cm3]", "filament used [g]", "filament cost"):
            plus = {"filament used [mm]": [mm[t] for t in range(4)], "filament used [cm3]": cm3, "filament used [g]": g}.get(name, money)
            v = nums(val)
            if len(v) == 4:
                out[i] = f"; {name} = " + ", ".join(f"{a + b:.2f}" for a, b in zip(v, plus))
        elif per_tool and name == "total filament used [g]":
            out[i] = f"; {name} = {float(val) + sum(g):.2f}"
        elif per_tool and name == "total filament cost":
            out[i] = f"; {name} = {float(val) + sum(money):.2f}"
    return {i: v for i, v in out.items() if v != lines[i]}, dict(seconds=add, old_seconds=old, mm=mm, grams=sum(g)), warn
