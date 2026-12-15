#!/usr/bin/env python3
"""Old group names, and where they went: schema.json `renamed`.

A GROUP IS NAMED IN PLACES THE REPO CANNOT REWRITE. An alert subscription in
KV stores its sector as free text; a saved role keeps a copy of its sector
and category; every link already mailed, bookmarked or crawled carries
?sec=, ?csec= and ?ccat=; the journal's before-images and the proposals
waiting at the desk name a group as it was when they were written. Renaming
a sector or a category in schema.json alone turns every one of those into a
dead name: the alert silently stops mailing, the link silently widens to
every company, an undo is refused, a queue proposes a move validate() will
refuse after the owner has ruled on it.

So a rename leaves the old name behind as an ALIAS, and every reader of a
stored or linked name resolves through it (the regroup the owner approved on
2026-12-15: "Before launch (with old links redirected)"):

    "renamed": {
      "Courts & Justice": "Courts, Corrections & Justice",
      "Public Safety / Corrections": "Courts, Corrections & Justice / Corrections",
      "Public Safety / Police": "Public Safety"
    }

A key and a value are each a sector name or "Sector / Category". A renamed,
moved or merged group aliases to its new name. A SPLIT or REMOVED category
aliases to where its companies went, as rename_group.py's "to" names it (a
sector, or one category), and to its parent SECTOR when no "to" is given: an
old link then opens a wider list than it used to, rather than one of the
children picked for it.
A sector key renames every category under it that keeps its name; a
"Sector / Category" key, when there is one, wins over its sector's key.

THE RULES, which problems() states and admin.validate() refuses a schema
for breaking (so the desk cannot write under a broken map, and the nightly
selftest stops before the crawl):
  - a key is never a live name. An old name still in the schema would mean
    two groups at once, and nobody could tell which a link meant;
  - a target is always a live name;
  - no chains and so no cycles: a target is never itself a key, and never
    sits under a renamed sector. ONE lookup always lands, here and in the
    JavaScript copies (index.html oldGroup, functions/_renamed.js), so none
    of them needs a loop that a bad map could send round for ever;
  - a sector key renames a sector to a sector;
  - a sector's name is a spreadsheet tab (export_xlsx.py names one tab per
    sector): at most 31 characters, none of : \\ / ? * [ ]. That keeps the
    separator " / " unambiguous too.

THE MAP IS COMMITTED EMPTY until a migration (scripts/rename_group.py) adds
to it, and an empty map changes nothing anywhere: board.json carries it only
when it has something in it.

Stdlib only. Every function takes the map explicitly where a caller has its
own copy of the schema (validate() reads the admin's DATA, which a test
moves); current() is the repo's own schema.json for readers that have none.
"""
from __future__ import annotations

import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

SEP = " / "
# Excel's own limits on a sheet name, which is what a sector becomes in
# exports/GovTech_Company_Tracker.xlsx (openpyxl raises on the characters and
# Excel refuses a longer name when the file is opened).
SHEET_MAX = 31
SHEET_BAD = set(':\\/?*[]')


def split(name: str) -> tuple[str, str | None]:
    """"Sector / Category" -> (sector, category); "Sector" -> (sector, None)."""
    s, sep, c = str(name).partition(SEP)
    return (s, c) if sep else (s, None)


def join(sector: str, category: str | None = None) -> str:
    return f"{sector}{SEP}{category}" if category else str(sector)


def live_names(schema: dict) -> dict[str, list[str]]:
    """{sector: [categories]} as schema.json holds them."""
    return {s["name"]: list(s.get("categories") or [])
            for s in (schema or {}).get("sectors") or [] if isinstance(s, dict)}


def renamed_of(schema: dict) -> dict:
    m = (schema or {}).get("renamed")
    return m if isinstance(m, dict) else {}


_CACHE: tuple | None = None


def current() -> dict:
    """The repo's own `renamed` map (data/schema.json), read once per change
    of the file: digest.matches asks once per posting per subscriber."""
    global _CACHE
    p = DATA / "schema.json"
    try:
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    if _CACHE is None or _CACHE[0] != key:
        try:
            m = renamed_of(json.loads(p.read_text()))
        except (OSError, ValueError):
            m = {}
        _CACHE = (key, m)
    return _CACHE[1]


def resolve(sector, category=None, renamed: dict | None = None):
    """(sector, category) with an old name replaced by the one it became.

    The category comes back None when the old pair was split or removed and
    now opens its whole sector. A name the map does not hold comes back as it
    went in, live or not: whether it is live is the caller's question."""
    m = current() if renamed is None else renamed
    if not m or not isinstance(sector, str) or not sector:
        return sector, category
    if isinstance(category, str) and category:
        t = m.get(join(sector, category))
        if isinstance(t, str):
            return split(t)
    t = m.get(sector)
    if isinstance(t, str):
        return split(t)[0], category
    return sector, category


def resolve_sector(name, renamed: dict | None = None):
    """A stored sector (an alert's, free text) as it is called now."""
    return resolve(name, None, renamed)[0]


def is_old(sector, category=None, renamed: dict | None = None) -> str | None:
    """What an old name is called now, or None when it is not an old name."""
    m = current() if renamed is None else renamed
    if not isinstance(sector, str):
        return None
    if isinstance(category, str) and join(sector, category) in m:
        return m[join(sector, category)]
    if sector in m:
        return join(m[sector], category) if category else m[sector]
    return None


def category_went(sector: str, category: str, renamed: dict) -> str | None:
    """Where `renamed` sends a category itself (renamed, moved, merged, split
    or removed): a "Sector / Category" or the "Sector" a split opens. None
    when it holds no entry for that category, whatever its sector became.

    Its sector may have been renamed before the category's own move or after
    it, so the category's entry is under the sector's name then: the name
    given, the one it became, or any other that became it. A category merged
    and its sector renamed after, in one run or two, is under the old sector
    name, where is_old(new sector name, category) does not look (review,
    2026-12-15, round 4: SLED HQ's key for it read as lost)."""
    if not isinstance(sector, str) or not isinstance(category, str):
        return None
    now = renamed.get(sector) if isinstance(renamed.get(sector), str) else sector
    for s in dict.fromkeys([sector, now] + sorted(
            o for o, v in renamed.items() if isinstance(o, str) and SEP not in o and v == now)):
        t = renamed.get(join(s, category))
        if isinstance(t, str):
            return t
    return None


def resolve_record(rec: dict, renamed: dict | None = None) -> dict:
    """A company or posting record with its primary filing and each `also`
    under the names they carry now. A filing whose old name was SPLIT keeps
    its old name: there is no category to put it under, and validate() says
    so by name instead of the record being refiled on a guess."""
    if not isinstance(rec, dict):
        return rec
    out = dict(rec)
    s, c = rec.get("sector"), rec.get("category")
    if isinstance(s, str):
        s2, c2 = resolve(s, c, renamed)
        if c is None or c2 is not None:
            out["sector"], out["category"] = s2, (c2 if c is not None else c)
    if isinstance(rec.get("also"), list):
        also = []
        for a in rec["also"]:
            if isinstance(a, dict) and isinstance(a.get("sector"), str):
                s2, c2 = resolve(a["sector"], a.get("category"), renamed)
                if c2 is not None or a.get("category") is None:
                    a = {**a, "sector": s2, "category": c2}
            also.append(a)
        out["also"] = also
    return out


# The journal action every entry of a rename batch carries
# (scripts/rename_group.py). An undo of one of those restores the old names on
# purpose; an undo of anything else restores them under their new ones.
RENAME_ACTION = "rename_group"
NAMED_FILES = ("companies.json", "manual.json")


def undo_restores(entry: dict, restored: dict, renamed: dict) -> dict:
    """What an undo puts back, under the names the groups carry now.

    A move made before a rename has a before-image naming the old group,
    which validate() refuses once it is an old name: the undo would be
    refused for a reason the person never chose. So every record the entry
    touched comes back resolved (a record already under live names is left
    as it is). Not a rename's own entries: their before-images ARE the old
    names, and a rename is taken back by reverting its commit, schema.json
    with it."""
    if not renamed or not isinstance(entry, dict) or entry.get("action") == RENAME_ACTION \
            or entry.get("file") not in NAMED_FILES:
        return restored
    for key in entry.get("changes") or {}:
        if key in restored:
            restored[key] = resolve_record(restored[key], renamed)
    return restored


def problems(schema: dict) -> list[str]:
    """Everything wrong with the schema's names and its `renamed` map, in
    words a person can act on; [] is a schema the board can run on."""
    out: list[str] = []
    live = live_names(schema)
    for s in live:
        bad = sorted(set(s) & SHEET_BAD)
        if len(s) > SHEET_MAX or bad:
            out.append(f"sector {s!r} cannot name a spreadsheet tab (export_xlsx.py): "
                       f"{'over ' + str(SHEET_MAX) + ' characters' if len(s) > SHEET_MAX else ''}"
                       f"{' and ' if len(s) > SHEET_MAX and bad else ''}"
                       f"{'it contains ' + ' '.join(bad) if bad else ''}")
    # one name, one group: a name in twice, or a sector's name as a category,
    # and nobody can tell which group a link or an alert means
    names = [x.get("name") for x in (schema or {}).get("sectors") or [] if isinstance(x, dict)]
    for s in sorted({n for n in names if names.count(n) > 1}):
        out.append(f"sector {s!r} is in schema.json twice")
    for s, cats in live.items():
        for c in sorted({c for c in cats if cats.count(c) > 1}):
            out.append(f"{s} / {c} is in schema.json twice")
        for c in cats:
            if c in live:
                out.append(f"{s} / {c}: a sector is never also a category")
            if SEP in c:
                out.append(f"{s} / {c}: a category name cannot hold ' / ', which separates "
                           f"a sector from its category")
    m = (schema or {}).get("renamed", {})
    if not isinstance(m, dict):
        return out + ["schema.json `renamed` must be a map of old name -> new name"]

    def is_live(name: str) -> bool:
        s, c = split(name)
        return s in live and (c is None or c in live[s])

    for k, v in m.items():
        if not (isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()):
            out.append(f"renamed {k!r} -> {v!r}: both must be names")
            continue
        ks, kc = split(k)
        vs, vc = split(v)
        if is_live(k):
            out.append(f"renamed {k!r}: still a live name in schema.json. An old name "
                       f"is an alias only once the group it named has gone")
        if kc is None and vc is not None:
            out.append(f"renamed {k!r} -> {v!r}: a sector renames to a sector; move its "
                       f"categories one by one to put them elsewhere")
        if v in m or (vc is not None and vs in m):
            seen, at = {k}, v
            while at in m and at not in seen:
                seen.add(at)
                at = m[at]
            what = "a cycle" if at in seen else "a chain"
            out.append(f"renamed {k!r} -> {v!r}: {what}, since {v!r} is itself renamed. "
                       f"Point {k!r} at where {v!r} went, so one lookup lands")
        elif not is_live(v):
            out.append(f"renamed {k!r} -> {v!r}: the target is not in schema.json")
    return out


def for_board(renamed: dict | None = None) -> dict:
    """The key board.json carries for the page: {"renamed": {...}}, or
    nothing at all while nothing has been renamed."""
    m = current() if renamed is None else renamed
    return {"renamed": dict(m)} if m else {}
