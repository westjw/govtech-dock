#!/usr/bin/env python3
"""Read data/brand.json. One import, so nothing hardcodes the domain again."""
from __future__ import annotations

import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
_DATA = json.loads((ROOT / "data" / "brand.json").read_text())

NAME = _DATA["name"]
TAGLINE = _DATA["tagline"]
LINE = _DATA["line"]
SITE = _DATA["site"]
DOMAIN = _DATA["domain"]
FROM = f'{NAME} <{_DATA["from_email"]}>'
PUBLIC_ASSETS = _DATA["public_assets"]
PALETTE = {k: v["hex"] for k, v in _DATA["palette"].items()}


# WHO RUNS THE SITE, read out of functions/_brand.js, which is the one place
# it is written (2026-11-24). Not restated here: a second copy is the thing
# that would rot, and a Worker cannot read this side. Placeholders until the
# owner fills them in there; while one is, build_site.py refuses to build
# (placeholder_refusal), so a placeholder never reaches a deploy.
_JS = (ROOT / "functions" / "_brand.js").read_text()


def _js_const(name: str) -> str:
    import re
    m = re.search(r'^export const %s = "([^"\n]*)";' % name, _JS, re.M)
    if not m:
        raise SystemExit(f"functions/_brand.js has no plain string `export const {name}`")
    return m.group(1)


OPERATOR = _js_const("OPERATOR")
POSTAL = _js_const("POSTAL")
PHONE = _js_const("PHONE")
# the day the four policy pages go live, "24 November 2026"
EFFECTIVE = _js_const("EFFECTIVE")
CONTACT = "contact@" + DOMAIN


# A PLACEHOLDER is a capital letter and up to 80 more characters between [[
# and ]], on one line: "[[OPERATOR'S LEGAL NAME]]", or its HTML-escaped form.
# Not a JSON array of arrays, which the board's own pages carry ([["Parks"...).
PLACEHOLDER = r"\[\[[A-Z][^\[\]<>\"\n]{0,80}\]\]"


def is_placeholder(value: str) -> bool:
    """A value the owner has not filled in yet, or one with a placeholder in it."""
    import re
    return bool(re.search(PLACEHOLDER, value or "")) or not (value or "").strip()


def all_of() -> dict:
    return _DATA
