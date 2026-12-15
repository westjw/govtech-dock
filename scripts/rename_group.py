#!/usr/bin/env python3
"""Rename, move, split or remove a group: everywhere its name is stored.

    python3 scripts/rename_group.py MOVES.json                 # dry run: what would change
    python3 scripts/rename_group.py MOVES.json --write --why "the 2026-12-15 regroup"

A GROUP'S NAME IS STORED IN MORE PLACES THAN schema.json. Each company's
primary filing and every `also`, the manual postings, the proposals waiting at
the desk and in data/proposals_in/, the conference placements, the placement
rulings, the supplier records and staged exhibitor lists, the write-up gates
(.profiles_read, .buyer_read) - and, in code, the conference crosswalk, the
search phrases (semantic.py and its copy in index.html), add_company's
hints, the supplier vocabulary and the SLED HQ keys, the board's tier and
crawl orders. Renaming a group in schema.json alone leaves every one of them
naming a group that is gone; this does them all in ONE journalled batch, so a
rename either lands whole or not at all.

MOVES.json is a JSON list, applied in order. Each move names groups as they
stand after the moves before it; a group is "Sector" or "Sector / Category":

  {"op": "add", "sector": "Libraries", "categories": ["Library Systems"],
   "xlsx": {"head": "4B3F72", "band": "E9E4F2"}, "key": "libraries"}
      a new sector: its spreadsheet colours and its SLED HQ key are required.
      Without xlsx, `categories` are added to an existing sector. Optional
      "category_keys": {"Library Systems": "libraries/library-systems"}.
  {"op": "rename", "from": "Courts & Justice", "to": "Courts, Corrections & Justice"}
      a sector renamed. It keeps its SLED HQ key, and so do its categories.
  {"op": "rename", "from": "Public Safety / Corrections",
   "to": "Courts, Corrections & Justice / Corrections"}
      a category renamed, or moved to another sector, members and all. It
      keeps its SLED HQ key.
  {"op": "move-members", "from": "General Gov / Permitting & Licensing",
   "to": "Housing & Community Dev / Permitting", "members": ["id", ...] or "all"}
      companies move (primary filing and `also`, and their manual postings);
      both groups stay, so no old name is left behind.
  {"op": "split-to-sector", "from": "Public Safety / Police",
   "members": {"company-id": "Public Safety / Patrol & Investigations", ...}}
      the category goes. EVERY company filed under it is listed with where it
      goes now; one left out refuses the whole run, by name.
  {"op": "remove", "from": "Public Safety / Police"}
      an empty category goes.

Every renamed, moved, split or removed group leaves its old name in
schema.json `renamed` (scripts/group_names.py), so a link, an alert or a
saved role carrying it still opens what it became: a split or removed
category opens its whole sector. The map is restated for the Functions in
functions/_renamed.js, written here too.

IN CODE, the simple literals are rewritten in a fixed list of files (CODE):
a renamed sector's "Name" wherever it is a whole string, a renamed or moved
pair wherever it is written as ("Sector", "Category") or its list and JSON
forms. A split or removed pair is widened to its sector where a sector alone
is a valid target (the conference crosswalk, the search phrases), and its
SLED HQ key is dropped; anything else naming it (add_company's hints, the
supplier vocabulary) is LISTED, because only a person can say which new
category those words belong to. Old names left anywhere else in code or
pages are listed too. selftest (check_code_maps_name_only_live_groups) is red
while any code map still names a group that is not live, so a half-done
rename never reaches the nightly.

History is left as it was written: what a person saw when ruling (`saw`),
a merged brand's `was`, accepted and rejected proposals, data/history/.
data/board.json and data/sectors.json are build output: rebuild after.
Undo a whole rename with git revert of its commit; scripts/admin_undo.py
takes back one file's entry, as for any ruling.

Stdlib only. Never calls a model.
"""
from __future__ import annotations

import argparse
import ast
import copy
import datetime as dt
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import admin          # noqa: E402
import group_names as G  # noqa: E402
import journal        # noqa: E402

SEP = G.SEP
HEX = re.compile(r"^[0-9A-Fa-f]{6}$")
KEY = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

# The code files whose literals are rewritten. Anything else naming an old
# group is listed for a person (SCAN).
CODE = ("scripts/conference_sectors.py", "scripts/semantic.py", "scripts/add_company.py",
        "scripts/supplier_categories.py", "scripts/build_board.py", "scripts/discover_ats.py",
        "scripts/admin.py", "index.html")
SCAN = ("scripts/*.py", "*.html", "functions/*.js", "functions/**/*.js")
RENAMED_JS = "functions/_renamed.js"
SCAN_SKIP = {"scripts/group_names.py", "scripts/rename_group.py", RENAMED_JS}
JS_MAP = re.compile(r"(/\* RENAMED \*/)(.*?)(/\* /RENAMED \*/)", re.S)


class Refused(Exception):
    pass


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower().replace("&", "and")).strip("-")


def _pair(name, what: str) -> tuple[str, str]:
    if not isinstance(name, str):
        raise Refused(f"{what}: {name!r} is not a group name")
    s, c = G.split(name)
    if not c:
        raise Refused(f"{what}: {name!r} names a sector; this move takes \"Sector / Category\"")
    return s, c


def _dict_literal(text: str, name: str) -> dict:
    """A module-level dict literal read out of a source file (SECTOR_KEYS,
    CATEGORY_KEYS), so a run against another checkout reads THAT checkout."""
    m = re.search(rf"^{name} = (\{{.*?\n\}})", text, re.S | re.M)
    if not m:
        raise Refused(f"scripts/supplier_categories.py has no {name} = {{...}} block")
    return ast.literal_eval(m.group(1))


# --------------------------------------------------------------- the schema

def plan_schema(schema: dict, moves: list, sector_keys: dict, category_keys: dict) -> dict:
    """Apply the moves to schema.json's names. Returns the new schema, the
    steps the data is put through, the aliases, and the key changes."""
    if not isinstance(moves, list) or not moves:
        raise Refused("the moves file must be a JSON list of moves")
    new = copy.deepcopy(schema)
    sectors = new["sectors"]
    old_names = set(G.renamed_of(schema))
    steps, aliases = [], []
    sk = dict(sector_keys)
    ck = dict(category_keys)
    sk_add, ck_add, ck_drop = {}, {}, []

    def sector(name):
        return next((x for x in sectors if x["name"] == name), None)

    def live(s, c=None):
        x = sector(s)
        return bool(x) and (c is None or c in x["categories"])

    def fresh(name: str, what: str):
        if name in old_names:
            raise Refused(f"{what}: {name!r} is an old name (schema.json `renamed`); a link "
                          f"carrying it opens another group. Pick a name nobody's old link carries")

    def category_name(c: str, what: str):
        if not c or not c.strip() or SEP.strip() in c:
            raise Refused(f"{what}: {c!r} cannot be a category name")
        if sector(c) or c in sk:
            raise Refused(f"{what}: {c!r} is a sector; a sector is never also a category")

    for i, mv in enumerate(moves, 1):
        what = f"move {i}"
        if not isinstance(mv, dict) or mv.get("op") not in (
                "add", "rename", "move-members", "split-to-sector", "remove"):
            raise Refused(f"{what}: op must be add, rename, move-members, split-to-sector or remove")
        op = mv["op"]
        what = f"move {i} ({op})"
        if op == "add":
            s, cats = mv.get("sector"), mv.get("categories") or []
            if not isinstance(s, str) or not s.strip() or not isinstance(cats, list):
                raise Refused(f"{what}: needs a sector and a list of categories")
            if mv.get("xlsx") is not None:
                if sector(s):
                    raise Refused(f"{what}: {s!r} is already a sector")
                fresh(s, what)
                xl = mv["xlsx"]
                if not (isinstance(xl, dict) and HEX.match(str(xl.get("head", "")))
                        and HEX.match(str(xl.get("band", "")))):
                    raise Refused(f"{what}: xlsx needs head and band as six hex digits "
                                  f"(the spreadsheet tab's colours)")
                if not cats:
                    raise Refused(f"{what}: a new sector needs at least one category")
                key = mv.get("key") or _slug(s)
                if not KEY.match(key) or key in sk.values():
                    raise Refused(f"{what}: SLED HQ key {key!r} is taken or malformed")
                sectors.append({"name": s, "categories": [], "xlsx": {"head": xl["head"].upper(),
                                                                      "band": xl["band"].upper()}})
                sk[s] = sk_add[s] = key
            elif not sector(s):
                raise Refused(f"{what}: {s!r} is not a sector; a new one needs its xlsx colours")
            for c in cats:
                category_name(c, what)
                if live(s, c):
                    raise Refused(f"{what}: {s} / {c} is already a category")
                fresh(G.join(s, c), what)
                key = (mv.get("category_keys") or {}).get(c) or f"{sk[s]}/{_slug(c)}"
                if key in ck.values():
                    raise Refused(f"{what}: the SLED HQ key {key!r} for {s} / {c} is taken")
                sector(s)["categories"].append(c)
                ck[(s, c)] = ck_add[(s, c)] = key
            bad = [p for p in G.problems(new) if "spreadsheet" in p]
            if bad:
                raise Refused(f"{what}: {bad[0]}")
            continue
        src = mv.get("from")
        if op == "rename" and isinstance(src, str) and SEP not in src:
            to = mv.get("to")
            if not live(src):
                raise Refused(f"{what}: {src!r} is not a sector")
            if not isinstance(to, str) or not to.strip() or SEP in to:
                raise Refused(f"{what}: a sector renames to a sector name, not {to!r}")
            if sector(to):
                raise Refused(f"{what}: {to!r} is already a sector. Sectors are not merged: "
                              f"SLED HQ keeps one key per sector")
            fresh(to, what)
            sector(src)["name"] = to
            sk[to] = sk.pop(src)
            ck = {((to if a == src else a), b): v for (a, b), v in ck.items()}
            steps.append(("sector", src, to))
            aliases.append((src, to))
            old_names.add(src)
            bad = [p for p in G.problems(new) if "spreadsheet" in p]
            if bad:
                raise Refused(f"{what}: {bad[0]}")
            continue
        s, c = _pair(src, what)
        if not live(s, c):
            raise Refused(f"{what}: {src!r} is not a category in schema.json")
        if op == "rename":
            ts, tc = _pair(mv.get("to"), what)
            if not live(ts):
                raise Refused(f"{what}: {ts!r} is not a sector (add or rename it first)")
            if live(ts, tc):
                raise Refused(f"{what}: {ts} / {tc} is already a category. Categories are not "
                              f"merged here: move the members, then remove the empty one")
            category_name(tc, what)
            fresh(G.join(ts, tc), what)
            cats = sector(s)["categories"]
            if ts == s:
                cats[cats.index(c)] = tc
            else:
                if len(cats) == 1:
                    raise Refused(f"{what}: {c} is the last category of {s}; rename the sector")
                cats.remove(c)
                sector(ts)["categories"].append(tc)
            ck[(ts, tc)] = ck.pop((s, c))
            steps.append(("pair", (s, c), (ts, tc)))
            aliases.append((G.join(s, c), G.join(ts, tc)))
            old_names.add(G.join(s, c))
        elif op == "move-members":
            ts, tc = _pair(mv.get("to"), what)
            if not live(ts, tc):
                raise Refused(f"{what}: {ts} / {tc} is not a category (add it first)")
            members = mv.get("members")
            if members != "all" and not (isinstance(members, list) and members
                                         and all(isinstance(x, str) for x in members)):
                raise Refused(f"{what}: members must be a list of company ids, or \"all\"")
            steps.append(("members", (s, c), (ts, tc),
                          None if members == "all" else set(members), i))
        elif op in ("split-to-sector", "remove"):
            members = {}
            if op == "split-to-sector":
                raw = mv.get("members")
                if not isinstance(raw, dict) or not raw:
                    raise Refused(f"{what}: members must map every company filed under "
                                  f"{src} to the \"Sector / Category\" it goes to")
                for cid, to in raw.items():
                    members[cid] = _pair(to, f"{what}, member {cid}")
            cats = sector(s)["categories"]
            if len(cats) == 1:
                raise Refused(f"{what}: {c} is the last category of {s}")
            cats.remove(c)
            for cid, (ts, tc) in members.items():
                if not live(ts, tc):
                    raise Refused(f"{what}: member {cid} goes to {ts} / {tc}, which is not a "
                                  f"category (add it first)")
            ck.pop((s, c), None)
            ck_drop.append((s, c))
            steps.append(("split", (s, c), members, i))
            aliases.append((G.join(s, c), s))
            old_names.add(G.join(s, c))
    renamed = compose(G.renamed_of(schema), aliases)
    new["renamed"] = renamed
    bad = G.problems(new)
    if bad:
        raise Refused(f"the schema these moves make is not one the board can run on: {bad[0]}")
    return {"schema": new, "steps": steps, "aliases": aliases, "renamed": renamed,
            "sector_keys": sk, "sk_add": sk_add, "category_keys": ck, "ck_add": ck_add,
            "ck_drop": ck_drop}


def compose(existing: dict, aliases: list) -> dict:
    """The old map and this run's aliases as ONE map with no chains: every
    old name, this run's and every earlier one, lands in one lookup."""
    m = dict(existing)
    for k, v in aliases:
        m[k] = v
    for _ in range(len(m) + 2):
        changed = False
        for k, v in list(m.items()):
            s, c = G.split(v)
            if c and G.join(s, c) in m:
                nv = m[G.join(s, c)]
            elif s in m:
                nv = G.join(G.split(m[s])[0], c)
            else:
                continue
            if nv != v:
                m[k], changed = nv, True
        if not changed:
            break
    # an old pair under a sector renamed before: "Old Sector / Category" must
    # land too, or a link made before both moves opens a dead pair
    for k, v in list(m.items()):
        s, c = G.split(k)
        if c:
            for o, to in list(m.items()):
                if G.split(o)[1] is None and to == s and G.join(o, c) not in m:
                    m[G.join(o, c)] = v
    return m


# ------------------------------------------------------------------ the data

def translate(steps, s, c, cid, used):
    """(sector, category, widened) after every step. A record a split or a
    remove leaves with no category stops there, under the name it had at
    that step - an alias key, so the readers open its sector."""
    for st in steps:
        if st[0] == "sector":
            if s == st[1]:
                s = st[2]
        elif st[0] == "pair":
            if (s, c) == st[1]:
                s, c = st[2]
        elif st[0] == "members":
            if (s, c) == st[1] and cid is not None and (st[3] is None or cid in st[3]):
                s, c = st[2]
                used.setdefault(st[4], set()).add(cid)
        elif st[0] == "split":
            if (s, c) == st[1]:
                to = st[2].get(cid) if cid is not None else None
                if not to:
                    return s, c, True
                used.setdefault(st[3], set()).add(cid)
                s, c = to
    return s, c, False


def _move(rec, sk, ck, steps, cid, used, counts, problems, strict, where):
    """One record's (sk, ck) fields, in place. True when it changed."""
    if not isinstance(rec, dict) or not isinstance(rec.get(sk), str):
        return False
    s, c = rec.get(sk), rec.get(ck)
    s2, c2, widened = translate(steps, s, c, cid, used)
    if widened:
        if strict:
            problems.append(f"{where}: filed under {s2} / {c2}, which this run splits or "
                            f"removes, and the moves do not say where it goes")
        else:
            counts["left"] += 1
        return False
    if (s2, c2) == (s, c):
        return False
    rec[sk] = s2
    if ck in rec or c2 is not None:
        rec[ck] = c2
    counts["moved"] += 1
    return True


def _company(c, steps, used, counts, problems):
    cid = c.get("id")
    _move(c, "sector", "category", steps, cid, used, counts, problems, True, f"companies.json {cid}")
    if isinstance(c.get("also"), list):
        also, seen = [], {(c.get("sector"), c.get("category"))}
        for a in c["also"]:
            if isinstance(a, dict):
                a = dict(a)
                _move(a, "sector", "category", steps, cid, used, counts, problems, True,
                      f"companies.json {cid} also")
                if (a.get("sector"), a.get("category")) in seen:
                    counts["merged"] += 1
                    continue
                seen.add((a.get("sector"), a.get("category")))
            also.append(a)
        c["also"] = also


def _pending(r) -> bool:
    return isinstance(r, dict) and r.get("status") == "pending"


# (file or glob, shape, how each record is moved). strict: a record under a
# split or removed group with nowhere to go refuses the run.
PLACES = (
    ("companies.json", "list", "company"),
    ("manual.json", "manual", "posting"),
    ("agent_proposals.json", "dict", "proposal"),
    ("placement_rulings.json", "dict", "ruling"),
    ("conference_intake/placements/*.json", "placements", "placement"),
    ("proposals_in/*.json", "list", "brief"),
    ("suppliers.json", "list", "supplier"),
    ("exhibitors_*.json", "exhibitors", "exhibitor"),
)


def _records(shape, obj):
    """(record, id) pairs to move, in place on obj."""
    if shape == "list":
        return [(r, r.get("id")) for r in obj if isinstance(r, dict)] if isinstance(obj, list) else []
    if shape == "manual":
        return [(p, p.get("company_id") or p.get("id"))
                for p in (obj.get("postings") or []) if isinstance(p, dict)]
    if shape == "dict":
        return [(r, r.get("id") or k) for k, r in obj.items() if isinstance(r, dict)]
    if shape == "placements":
        return [(r, r.get("id")) for r in (obj.get("placements") or []) if isinstance(r, dict)]
    if shape == "exhibitors":
        return [(r, None) for r in (obj.get("exhibitors") or []) if isinstance(r, dict)]
    return []


def plan_data(data_dir: pathlib.Path, plan: dict) -> dict:
    steps = plan["steps"]
    used: dict = {}
    problems: list[str] = []
    out: dict = {}
    for pattern, shape, kind in PLACES:
        for p in sorted(data_dir.glob(pattern)):
            name = p.relative_to(data_dir).as_posix()
            text = p.read_text()
            before = json.loads(text)
            after = copy.deepcopy(before)
            counts = {"moved": 0, "left": 0, "merged": 0}
            for rec, rid in _records(shape, after):
                if kind == "company":
                    _company(rec, steps, used, counts, problems)
                elif kind == "posting":
                    _move(rec, "sector", "category", steps, rid, used, counts, problems, True,
                          f"manual.json posting {rec.get('id')}")
                elif kind == "proposal":
                    if not _pending(rec):
                        continue
                    for sub in (rec, rec.get("proposal"), (rec.get("proposal") or {}).get("company")
                                if isinstance(rec.get("proposal"), dict) else None):
                        _move(sub, "sector", "category", steps, None, used, counts, problems,
                              False, name)
                elif kind == "ruling":
                    if rec.get("applied"):
                        continue
                    _move(rec, "sector", "category", steps, None, used, counts, problems, False, name)
                elif kind == "placement":
                    _move(rec, "proposed_sector", "proposed_category", steps, None, used, counts,
                          problems, False, name)
                elif kind == "brief":
                    _move(rec.get("company"), "sector", "category", steps, None, used, counts,
                          problems, False, name)
                elif kind == "supplier":
                    _move(rec, "sector", "category", steps, None, used, counts, problems, False, name)
                elif kind == "exhibitor":
                    _move(rec, "sector", "category", steps, None, used, counts, problems, False, name)
            if after != before:
                out[name] = {"before": before, "after": after, "text": text, "counts": counts}
            elif counts["left"]:
                out[name] = {"before": before, "after": before, "text": text, "counts": counts}
    # every member listed is one the moves found filed there: a typo in an
    # id would otherwise leave a company behind under a dead name in silence
    for st in steps:
        if st[0] in ("split", "members") and (st[0] == "split" or st[3] is not None):
            listed = set(st[2]) if st[0] == "split" else st[3]
            n = st[3] if st[0] == "split" else st[4]
            missing = sorted(listed - used.get(n, set()))
            if missing:
                problems.append(f"move {n}: {len(missing)} member(s) listed are not filed under "
                                f"{G.join(*st[1])}: {', '.join(missing[:8])}")
    # THE EXTRAS FILED BEFORE THE RULING MOVE WITH THEIR COMPANIES
    # (placements.LEGACY_ALSO_FILE): validate() takes an extra with no quote
    # only when that list holds it, and a members or split move re-files an
    # extra by company id, which no `renamed` alias can say. Each entry is
    # moved as its company's extra is; one a split leaves keeps its old name,
    # as the extra does.
    lp = data_dir / admin.placements.LEGACY_ALSO_FILE
    if lp.exists():
        text = lp.read_text()
        before = json.loads(text)
        after = copy.deepcopy(before)
        counts = {"moved": 0, "left": 0, "merged": 0}
        rows = after.get("also") if isinstance(after, dict) else None
        for i, row in enumerate(rows if isinstance(rows, list) else []):
            if isinstance(row, list) and len(row) == 3 and all(isinstance(x, str) for x in row):
                s2, c2, widened = translate(steps, row[1], row[2], row[0], {})
                if not widened and c2 is not None and (s2, c2) != (row[1], row[2]):
                    rows[i] = [row[0], s2, c2]
                    counts["moved"] += 1
        if after != before:
            out[lp.name] = {"before": before, "after": after, "text": text, "counts": counts}
    if "companies.json" in out and not problems:
        rulings = {}
        for name in (admin.placements.SUITES_FILE, admin.placements.LEGACY_ALSO_FILE):
            if name in out:
                rulings[name] = out[name]["after"]
            elif (data_dir / name).exists():
                rulings[name] = json.loads((data_dir / name).read_text())
        err = _validate(out["companies.json"]["after"], plan["schema"], rulings)
        if err:
            problems.append(f"companies.json after the moves: {err}")
    return {"files": {k: v for k, v in out.items() if v["after"] != v["before"]},
            "left": {k: v["counts"]["left"] for k, v in out.items() if v["counts"]["left"]},
            "problems": problems}


def _validate(companies: list, schema: dict, rulings: dict | None = None) -> str | None:
    """admin.validate() against the schema these moves make: it reads
    schema.json from admin.DATA, so it is pointed at a copy of the new one.
    The placement rulings it also reads (the suites' cap, the extras filed
    before the ruling) go with it: without them a suite on four groups, or an
    extra from before 2026-12-15, read as a company breaking the rules."""
    import shutil
    import tempfile
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="rename-group-"))
    keep = admin.DATA
    try:
        for name, doc in (rulings or {}).items():
            (tmp / name).write_text(json.dumps(doc))
        (tmp / "schema.json").write_text(json.dumps(schema))
        admin.DATA = tmp
        return admin.validate(companies)
    finally:
        admin.DATA = keep
        shutil.rmtree(tmp, ignore_errors=True)


def gates(data_dir: pathlib.Path, plan: dict) -> dict:
    """The write-up gates, keyed by a BARE category name: a renamed category
    keeps its gate under its new name (when no other category still carries
    the old one); a split or removed one's gate stays where it is, read by
    nothing, and its successors start ungated."""
    live = {c for x in plan["schema"]["sectors"] for c in x["categories"]}
    moves = {}
    for st in plan["steps"]:
        if st[0] == "pair" and st[1][1] != st[2][1]:
            moves[st[1][1]] = st[2][1]
    out = {}
    for name in (".profiles_read", ".buyer_read"):
        p = data_dir / name
        if not p.exists() or not moves:
            continue
        before = json.loads(p.read_text())
        if isinstance(before, dict):
            after = dict(before)
            for old, new in moves.items():
                if old in after and old not in live:
                    t = after.pop(old)
                    after[new] = min(t, after[new]) if isinstance(after.get(new), str) \
                        and isinstance(t, str) else t
        elif isinstance(before, list):
            after = []
            for c in before:
                c = moves.get(c, c) if c not in live else c
                if c not in after:
                    after.append(c)
        else:
            continue
        if after != before:
            out[name] = {"before": before, "after": after, "text": p.read_text(),
                         "counts": {"moved": 1, "left": 0, "merged": 0}}
    return out


# ------------------------------------------------------------------ the code

def _lit(s: str) -> str:
    return re.escape(json.dumps(s, ensure_ascii=False))


def plan_code(root: pathlib.Path, plan: dict) -> dict:
    """{path: (before, after)} for the CODE files, and what is left for a person."""
    out, left = {}, []
    texts = {rel: (root / rel).read_text() for rel in CODE if (root / rel).exists()}
    new = dict(texts)

    def sub(rel, pattern, repl, flags=0):
        if rel in new:
            new[rel] = re.sub(pattern, repl, new[rel], flags=flags)

    for st in plan["steps"]:
        if st[0] == "sector":
            a, b = st[1], json.dumps(st[2], ensure_ascii=False)
            for rel in new:
                if rel == "scripts/conference_sectors.py":
                    # values only: a key is the conference's own block label
                    sub(rel, r"(:\s*\(\s*)" + _lit(a) + r"(?=\s*,)", lambda m: m.group(1) + b)
                else:
                    sub(rel, r"(?<![\w\"])" + _lit(a) + r"(?![\w\"])", lambda m: b)
        elif st[0] == "pair":
            (a, x), (b, y) = st[1], st[2]
            jb, jy = json.dumps(b, ensure_ascii=False), json.dumps(y, ensure_ascii=False)
            for rel in new:
                pre = r"(:\s*\(\s*)" if rel == "scripts/conference_sectors.py" else r"()"
                sub(rel, pre + _lit(a) + r"(\s*,\s*)" + _lit(x) + r"(?![\w])",
                    lambda m: m.group(1) + jb + m.group(2) + jy)
                sub(rel, r"(\"sector\"\s*:\s*)" + _lit(a) + r"(\s*,\s*\"category\"\s*:\s*)"
                    + _lit(x), lambda m: m.group(1) + jb + m.group(2) + jy)
        elif st[0] == "split":
            a, x = st[1]
            ja = json.dumps(a, ensure_ascii=False)
            # where a whole sector is a valid target, the old pair widens to it
            sub("scripts/conference_sectors.py", r"(:\s*\(\s*)" + _lit(a) + r"(\s*,\s*)"
                + _lit(x) + r"(\s*\))", lambda m: m.group(1) + ja + m.group(2) + "None" + m.group(3))
            sub("scripts/semantic.py", r"\[\s*" + _lit(a) + r"(\s*,\s*)" + _lit(x) + r"\s*\]",
                lambda m: "[" + ja + m.group(1) + "None]")
            sub("index.html", r"\[" + _lit(a) + r",\s*" + _lit(x) + r"\]",
                lambda m: "[" + ja + ",null]")
            # and its SLED HQ key goes with it
            sub("scripts/supplier_categories.py", r"\n    \(" + _lit(a) + r", " + _lit(x)
                + r"\): \"[^\"]*\",(?=\n)", lambda m: "")
    sc = "scripts/supplier_categories.py"
    if sc in new:
        for s, key in plan["sk_add"].items():
            new[sc] = _insert(new[sc], "SECTOR_KEYS", f'    {json.dumps(s)}: {json.dumps(key)},\n')
        for (s, c), key in plan["ck_add"].items():
            new[sc] = _insert(new[sc], "CATEGORY_KEYS",
                              f'    ({json.dumps(s)}, {json.dumps(c)}): {json.dumps(key)},\n')
    js = root / RENAMED_JS
    if js.exists():
        t = js.read_text()
        texts[RENAMED_JS] = t
        new[RENAMED_JS] = JS_MAP.sub(lambda m: m.group(1) + json.dumps(
            plan["renamed"], ensure_ascii=False, indent=1) + m.group(3), t, 1)
    for rel in new:
        if new[rel] != texts[rel]:
            out[rel] = (texts[rel], new[rel])
    left = leftovers(root, plan, {rel: v[1] for rel, v in out.items()})
    return {"files": out, "left": left}


def _insert(text: str, name: str, line: str) -> str:
    m = re.search(rf"^{name} = \{{.*?\n(\}})", text, re.S | re.M)
    if not m:
        raise Refused(f"no {name} block to add a key to")
    return text[:m.start(1)] + line + text[m.start(1):]


def leftovers(root: pathlib.Path, plan: dict, rewritten: dict) -> list[str]:
    """Old names still written in code and pages after the rewrite: each a
    line for a person to look at (prose, tests, a widened pair's words)."""
    olds = []
    for st in plan["steps"]:
        if st[0] == "sector":
            olds.append((st[1], None))
        elif st[0] == "pair" or st[0] == "split":
            olds.append(st[1])
    files = set()
    for pat in SCAN:
        files.update(p for p in root.glob(pat) if p.is_file())
    out = []
    for p in sorted(files):
        rel = p.relative_to(root).as_posix()
        if rel in SCAN_SKIP:
            continue
        text = rewritten.get(rel) or p.read_text(errors="replace")
        for n, line in enumerate(text.splitlines(), 1):
            for s, c in olds:
                hit = (re.search(_lit(s) + r"\s*,\s*" + _lit(c), line) if c else
                       (re.search(r"(?<![\w\"])" + _lit(s) + r"(?![\w\"])", line)
                        or re.search(r"(?<![\w'])" + re.escape(f"'{s}'"), line)
                        or (p.suffix == ".html" and (s in line or s.replace("&", "&amp;") in line))))
                if hit:
                    out.append(f"{rel}:{n}: {G.join(s, c)}: {line.strip()[:110]}")
                    break
    return out


# ------------------------------------------------------------------ writing

def _dump_like(text: str, obj) -> str:
    """obj written the way the file it came from was written, so the diff is
    the names that moved and nothing else."""
    was = json.loads(text)
    for ind in (1, 2, None):
        for ea in (True, False):
            for nl in ("\n", ""):
                if json.dumps(was, indent=ind, ensure_ascii=ea) + nl == text:
                    return json.dumps(obj, indent=ind, ensure_ascii=ea) + nl
    # one record a line, under one key: the conference placement batches
    if isinstance(was, dict) and len(was) == 1 and isinstance(next(iter(was.values())), list):
        k = next(iter(was))
        for head, pad, tail in (('{"%s": [\n' % k, "", "\n]}\n"),
                                ('{\n  "%s": [\n' % k, "    ", "\n  ]\n}\n")):
            for sep in ((",", ":"), (", ", ": ")):
                for ea in (True, False):
                    def one(d, head=head, pad=pad, tail=tail, sep=sep, ea=ea):
                        return head + ",\n".join(pad + json.dumps(r, separators=sep, ensure_ascii=ea)
                                                  for r in d[k]) + tail
                    if one(was) == text:
                        return one(obj)
    return json.dumps(obj, indent=1, ensure_ascii=False) + "\n"


def _steps(name, before, after):
    """The payloads to journal and write in order, each under the journal's
    RUNAWAY share: a rename of a big group is a migration, not a runaway, so
    it lands in steps as the desk's batches do, each its own entry."""
    _ch, refusal = journal.check(name, before, after, force=True)
    if not refusal:
        return [(before, after)]
    b, a = journal.snapshot(before, name), journal.snapshot(after, name)
    changed = [k for k in a if b.get(k) != a.get(k)]
    cap = max(1, int(journal.RUNAWAY * max(len(b), 1)))
    steps, cur = [], before
    for i in range(0, len(changed), cap):
        take = set(changed[:i + cap])
        if i + cap >= len(changed):
            payload = after
        elif isinstance(after, list):
            payload = [x if isinstance(x, dict) and x.get("id") in take else y
                       for x, y in zip(after, before)]
        elif isinstance(after, dict) and name == "manual.json":
            payload = dict(after, postings=[
                x if f"postings|{x.get('id')}" in take else y
                for x, y in zip(after["postings"], before["postings"])])
        else:
            payload = {k: (after[k] if k in take else before[k]) for k in after}
        steps.append((cur, payload))
        cur = payload
    return steps


def write(plan: dict, data: dict, code: dict, data_dir: pathlib.Path, root: pathlib.Path,
          by: str, why: str, batch: str) -> list[str]:
    """Journal and write every data file, then the code. All or nothing for
    the data: every step is checked before the first is written."""
    files = dict(data["files"])
    schema_text = (data_dir / "schema.json").read_text()
    files["schema.json"] = {"before": json.loads(schema_text), "after": plan["schema"],
                            "text": schema_text}
    planned = []
    for name, f in files.items():
        for before, after in _steps(name, f["before"], f["after"]):
            _ch, refusal = journal.check(name, before, after, force=True)
            if refusal:
                raise Refused(f"{name}: {refusal}")
            planned.append((name, before, after, f["text"]))
    ids = []
    extra = {"rename_batch": batch}
    for name, before, after, text in planned:
        eid, refusal = journal.record(name, before, after, G.RENAME_ACTION, by, why, True, extra)
        if refusal:
            raise Refused(f"{name}: {refusal} (the journal holds what was written before it)")
        if eid:
            ids.append(eid)
        p = data_dir / name
        tmp = p.with_name(p.name + ".rename-tmp")
        tmp.write_text(_dump_like(text, after))
        tmp.replace(p)
    for rel, (_b, a) in code["files"].items():
        (root / rel).write_text(a)
    return ids


# ------------------------------------------------------------------ main

def run(moves: list, data_dir: pathlib.Path, root: pathlib.Path, do_write: bool,
        by: str = "owner", why: str = "", out=print) -> int:
    schema = json.loads((data_dir / "schema.json").read_text())
    sc_text = (root / "scripts" / "supplier_categories.py").read_text()
    try:
        plan = plan_schema(schema, moves, _dict_literal(sc_text, "SECTOR_KEYS"),
                           _dict_literal(sc_text, "CATEGORY_KEYS"))
        data = plan_data(data_dir, plan)
        data["files"].update(gates(data_dir, plan))
        code = plan_code(root, plan)
    except Refused as e:
        out(f"refused: {e}. Nothing was written.")
        return 1
    out(f"{len(moves)} move(s). Old names kept in schema.json `renamed` "
        f"({len(plan['renamed'])} in all):")
    for k, v in plan["aliases"]:
        out(f"  {k}  ->  {plan['renamed'].get(k, v)}")
    out("data:")
    for name, f in sorted(data["files"].items()):
        c = f["counts"]
        out(f"  {name}: {c['moved']} name(s) moved" + (f", {c['merged']} duplicate also dropped"
                                                         if c["merged"] else ""))
    for name, n in sorted(data["left"].items()):
        out(f"  {name}: {n} record(s) left under a split or removed name: the readers open its "
            f"sector")
    out("code:")
    for rel in sorted(code["files"]):
        out(f"  {rel}: rewritten")
    if plan["ck_drop"]:
        out(f"  SLED HQ keys dropped with their categories: "
            f"{', '.join(G.join(*p) for p in plan['ck_drop'])}")
    if code["left"]:
        out(f"left for a person ({len(code['left'])} line(s) still name an old group; selftest "
            f"check_code_maps_name_only_live_groups is red while a code map does):")
        for line in code["left"][:60]:
            out(f"  {line}")
        if len(code["left"]) > 60:
            out(f"  ... and {len(code['left']) - 60} more")
    if data["problems"]:
        out(f"refused: {len(data['problems'])} problem(s). Nothing was written.")
        for p in data["problems"][:40]:
            out(f"  {p}")
        return 1
    if not do_write:
        out("dry run: nothing was written. --write lands it, journalled as one batch.")
        return 0
    batch = f"rename-{dt.datetime.now().astimezone().isoformat(timespec='seconds')}"
    try:
        ids = write(plan, data, code, data_dir, root, by, why, batch)
    except Refused as e:
        out(f"refused: {e}")
        return 1
    out(f"written: {len(ids)} journal entr{'y' if len(ids) == 1 else 'ies'} under "
        f"rename_batch {batch}. Rebuild the board (quick_rebuild.py) and run selftest.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("moves", help="JSON list of moves (see the top of this file)")
    ap.add_argument("--write", action="store_true", help="land it (default: dry run)")
    ap.add_argument("--by", default="owner")
    ap.add_argument("--why", default="")
    a = ap.parse_args(argv)
    if a.write and not a.why.strip():
        print("refused: --write needs --why: a regroup is a ruling, and a ruling says why")
        return 1
    moves = json.loads(pathlib.Path(a.moves).read_text())
    return run(moves, admin.DATA, ROOT, a.write, a.by, a.why)


if __name__ == "__main__":
    sys.exit(main())
