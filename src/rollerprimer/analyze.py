"""Numbers from sensor recordings. rec = [(seconds, Hz)], about 1000 samples a second.
Contact with the roller raises the signal, melt pressure lowers it."""
import statistics as st


class NoSignal(Exception):
    pass


def level(rec):
    """Seconds and smoothed signal, relative to the still part at the start of the recording."""
    if len(rec) < 2000:
        raise NoSignal(f"only {len(rec)} samples in the recording")
    base = st.median(v for x, v in rec if 0.3 < x < 1.5)
    return [x for x, _ in rec], smooth([v - base for _, v in rec])


def smooth(d, n=21):
    h, c = n // 2, [0]
    for v in d:
        c.append(c[-1] + v)
    return [(c[min(len(d), i + h + 1)] - c[max(0, i - h)]) / (min(len(d), i + h + 1) - max(0, i - h)) for i in range(len(d))]


def purge(rec):
    """Level at the end of a purge in free air, Hz (negative)."""
    t, s = level(rec)
    lo = min(s)
    if lo > -300:
        raise NoSignal("no pressure seen during the purge: is filament coming out?")
    end = max(x for x, v in zip(t, s) if v < lo * 0.5)
    return st.median(v for x, v in zip(t, s) if end - 0.55 < x < end - 0.05)


def reach(rec, start, speed, plateau, frac=0.9):
    """mm extruded in free air until the pressure is at frac of plateau; None if never."""
    t, s = level(rec)
    n = len(t)
    for i in range(n - 20):
        if t[i] >= start and all(v <= plateau * frac for v in s[i:i + 20]):
            return round((t[i] - start) * speed, 2)
    return None


def scan(rows, ends, near, far, speed, edge):
    """Where the nozzle touches the roller on each pass from near to far (mm from the purge point). rows = [(printer's time,
    Hz)], ends = the time each pass ended. Only passes in the direction of a print count: on the way back the signal
    peaks 1 to 1.5 mm nearer. middle = halfway between the first and the last point above edge (share of the maximum)."""
    if len(rows) < 2000:
        raise NoSignal(f"only {len(rows)} samples in the recording")
    base = st.median(v for t, v in rows if rows[0][0] + .3 < t < rows[0][0] + 1.5)
    t, s, out = [x for x, _ in rows], smooth([v - base for _, v in rows], 41), []
    for e in ends:
        p = [(far - (e - x) * speed, v) for x, v in zip(t, s) if e - (far - near) / speed <= x <= e]
        if len(p) < 800 * (far - near) / speed:
            raise NoSignal("the recording does not cover the scan")
        top = max(v for _, v in p)
        if top < 500:
            raise NoSignal("the nozzle did not touch the roller")
        on = [x for x, v in p if v > edge * top]
        if on[0] < near + .15 or on[-1] > far - .15:
            raise NoSignal(f"contact from {on[0]:.1f} to {on[-1]:.1f} mm reaches the end of the scan: no middle can be given")
        out.append(dict(middle=round((on[0] + on[-1]) / 2, 3), first=round(on[0], 2), last=round(on[-1], 2), contact=round(top),
                        curve=[(round(x, 2), round(v / 1000, 2)) for x, v in p[::max(1, len(p) // 160)]]))
    return out


SEALED = -3000               # Hz: no maximum is accepted before the pressure is at least this strong (steps of 1 mm)
TOUCH = 400                  # Hz above free air: the nozzle is on the roller


def steady(values, free, pick=min):
    """Strongest signal of a burst (pick=max: highest), relative to free air; a single odd value does not count."""
    f = [v - free for _, v in values]
    return round(pick(st.median(f[i:i + 3]) for i in range(len(f) - 2)))


def sealed(step):
    """The same for shorter steps. Between two steps the pressure falls to almost nothing and needs about 0.5 mm to come
    back, so a short step reads less (recordings of 24 Dec 2026)."""
    return SEALED * min(1, step)


def dropped(levels, share, limit=SEALED):
    """True if the last step is weaker than the strongest before it by more than share. Good pushes: 8 % at most."""
    top = min(levels[:-1], default=0)
    return top < limit and levels[-1] > (1 - share) * top


def maximum(levels, grow, limit=SEALED, weak=2):
    """The number of steps that reach full pressure: the last one that beat the strongest before it by grow (0.10 = 10 %).
    Known only after `weak` steps in a row that did not (D-58): one weak reading proves nothing (T0 and T2, 24 Dec 2026).
    levels = strongest signal per step. None: not yet."""
    top, n = min(0, levels[0]) if levels else 0, 1
    for i in range(1, len(levels)):
        if levels[i] < (1 + grow) * top:
            top, n = levels[i], i + 1
        elif top < limit and i + 1 - n >= weak:
            return n
    return None
