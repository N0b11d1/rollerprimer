"""Puts the two pages together: the process settings (config.html) and the calibration window (page.html)."""
import json
import pkgutil

from . import font, params


def read(name):
    return pkgutil.get_data(__package__, name).decode("utf-8")


def build(name, fonts=None):
    schema = dict(spec=[s for s in params.SPEC if s["key"] in params.BLOCK_KEYS],
                  groups=[g for g in params.GROUPS if g[0] in params.PROCESS_GROUPS])
    page = read(name)
    for mark, text in (("/*STYLE*/", font.css(fonts) + read("style.css")), ("/*COMMON*/", read("common.js")),
                       ("/*SCHEMA*/", json.dumps(schema).replace("<", "\\u003c"))):
        page = page.replace(mark, text, 1)
    return page
