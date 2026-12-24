"""Orca's own interface font for the page. The font files are 8 MB each, so only the Latin letters are taken from the
copy in the running OrcaSlicer (plugins may read its resources folder). Without it the page uses the system font."""
import base64
import os
import struct
import sys

NAME = "HarmonyOS_Sans_SC_%s.ttf"
CHARS = [*range(0x20, 0x7F), *range(0xA0, 0x180), *range(0x2010, 0x2028), 0x2030, 0x20AC, *range(0x2190, 0x2194), 0x2212, 0x2248, 0x2264, 0x2265]


def folder():
    """OrcaSlicer's fonts folder, looked for upwards from its bundled Python."""
    for start in (sys.prefix, os.path.dirname(sys.executable or "")):
        d = os.path.abspath(start)
        for _ in range(5):
            f = os.path.join(d, "resources", "fonts")
            if os.path.isfile(os.path.join(f, NAME % "Regular")):
                return f
            d = os.path.dirname(d)
    return None


def css(fonts=None):
    try:
        fonts = fonts or folder()
        out = ""
        for name, weight in (("Regular", 400), ("Bold", 700)):
            with open(os.path.join(fonts, NAME % name), "rb") as f:
                data = base64.b64encode(subset(f.read())).decode()
            out += f"@font-face{{font-family:Orca;font-weight:{weight};src:url(data:font/ttf;base64,{data})}}\n"
        return out
    except Exception:                                   # only looks: never keep the page from opening
        return ""


def cmap(t):
    """{character: glyph} from the format 12 or format 4 table."""
    n = struct.unpack(">H", t[2:4])[0]
    subs = {struct.unpack(">H", t[o:o + 2])[0]: o for o in (struct.unpack(">I", t[8 + 8 * i:12 + 8 * i])[0] for i in range(n))}
    m = {}
    if 12 in subs:
        o = subs[12]
        for i in range(struct.unpack(">I", t[o + 12:o + 16])[0]):
            a, b, g = struct.unpack(">3I", t[o + 16 + 12 * i:o + 28 + 12 * i])
            m.update((c, g + c - a) for c in CHARS if a <= c <= b)
        return m
    o = subs[4]
    k = struct.unpack(">H", t[o + 6:o + 8])[0]
    for c in CHARS:
        for i in range(0, k, 2):
            end = struct.unpack(">H", t[o + 14 + i:o + 16 + i])[0]
            if c <= end:
                start, delta, ro = (struct.unpack(">H", t[p:p + 2])[0] for p in (o + 16 + k * j + i for j in (1, 2, 3)))
                if c >= start:
                    p = o + 16 + 3 * k + i + ro + 2 * (c - start)
                    g = struct.unpack(">H", t[p:p + 2])[0] if ro else c
                    if g:
                        m[c] = (g + delta) & 0xFFFF
                break
    return m


def parts(g):
    """Offsets of the glyph numbers inside a composite glyph."""
    if len(g) < 10 or struct.unpack(">h", g[:2])[0] >= 0:
        return
    p = 10
    while True:
        flags = struct.unpack(">H", g[p:p + 2])[0]
        yield p + 2
        p += 4 + (4 if flags & 1 else 2) + (2 if flags & 8 else 4 if flags & 0x40 else 8 if flags & 0x80 else 0)
        if not flags & 0x20:
            return


def subset(data):
    tab = {}
    for i in range(struct.unpack(">H", data[4:6])[0]):
        tag, _, o, n = struct.unpack(">4s3I", data[12 + 16 * i:28 + 16 * i])
        tab[tag.decode()] = data[o:o + n]
    num = struct.unpack(">H", tab["maxp"][4:6])[0]
    long = struct.unpack(">h", tab["head"][50:52])[0]
    loca = struct.unpack(f">{num + 1}{'I' if long else 'H'}", tab["loca"][:(num + 1) * (4 if long else 2)])
    scale = 1 if long else 2
    metrics = struct.unpack(">H", tab["hhea"][34:36])[0]

    def glyph(g):
        return tab["glyf"][loca[g] * scale:loca[g + 1] * scale]

    chars = {c: g for c, g in cmap(tab["cmap"]).items() if 0 < g < num}
    keep = [0]
    for g in chars.values():
        if g not in keep:
            keep.append(g)
    for g in keep:                                      # grows while parts of composite glyphs are added
        for p in parts(glyph(g)):
            q = struct.unpack(">H", glyph(g)[p:p + 2])[0]
            if q not in keep:
                keep.append(q)
    new = {g: i for i, g in enumerate(keep)}

    glyf, pos, hmtx = b"", [0], b""
    for g in keep:
        b = bytearray(glyph(g))
        for p in list(parts(b)):
            b[p:p + 2] = struct.pack(">H", new[struct.unpack(">H", b[p:p + 2])[0]])
        glyf += bytes(b) + b"\0" * (-len(b) % 4)
        pos.append(len(glyf))
        if g < metrics:
            hmtx += tab["hmtx"][4 * g:4 * g + 4]
        else:
            hmtx += tab["hmtx"][4 * metrics - 4:4 * metrics - 2] + tab["hmtx"][2 * metrics + 2 * g:2 * metrics + 2 * g + 2]

    cs = sorted(chars)
    k = len(cs) + 1                                     # one segment per character, plus the closing one
    e = k.bit_length() - 1
    seg = struct.pack(f">{k}H", *cs, 0xFFFF)
    sub = (struct.pack(">4H", 2 * k, 2 << e, e, 2 * k - (2 << e)) + seg + b"\0\0" + seg
           + struct.pack(f">{k}H", *((new[chars[c]] - c) & 0xFFFF for c in cs), 1) + b"\0\0" * k)
    out = {t: tab[t] for t in ("OS/2", "name", "cvt ", "fpgm", "prep", "gasp") if t in tab}
    out["cmap"] = struct.pack(">4HI3H", 0, 1, 3, 1, 12, 4, len(sub) + 6, 0) + sub
    out["glyf"], out["hmtx"], out["loca"] = glyf, hmtx, struct.pack(f">{len(pos)}I", *pos)
    out["head"] = tab["head"][:50] + struct.pack(">h", 1) + tab["head"][52:]
    out["hhea"] = tab["hhea"][:34] + struct.pack(">H", len(keep))
    out["maxp"] = tab["maxp"][:4] + struct.pack(">H", len(keep)) + tab["maxp"][6:]
    out["post"] = struct.pack(">I", 0x30000) + tab["post"][4:32]

    n = len(out)
    e = n.bit_length() - 1
    head, body = data[:4] + struct.pack(">4H", n, 16 << e, e, 16 * n - (16 << e)), b""
    for t in sorted(out):
        b = out[t] + b"\0" * (-len(out[t]) % 4)
        head += struct.pack(">4s3I", t.encode(), sum(struct.unpack(f">{len(b) // 4}I", b)) & 0xFFFFFFFF, 12 + 16 * n + len(body), len(out[t]))
        body += b
    return head + body
