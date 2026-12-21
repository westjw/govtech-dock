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
  {"op": "split-to-sector", "from": "Public Works / Streets",
   "members": {"company-id": "Roads & Traffic / Streets & Roads", ...},
   "to": "Roads & Traffic / Streets & Roads"}
      the category goes. EVERY company filed under it is listed with where it
      goes now; one left out refuses the whole run, by name. "to" (optional)
      is where its old links go: a live sector or "Sector / Category". Without
      it they open the old sector, and a split that leaves none of its members
      in the old sector is refused until "to" says where they went.
  {"op": "remove", "from": "General Gov / Elections & Voting",
   "to": "General Gov / Elections"}
      an empty category goes; "to" (optional) as for a split.
  {"op": "merge", "from": "General Gov / Libraries", "to": "Libraries / Library Systems"}
      every record filed under the category moves into one that already
      exists (primary filing and `also`, postings, proposals, placements,
      suppliers), and the category goes; its old links open the target.

Every renamed, moved, split, removed or merged group leaves its old name in
schema.json `renamed` (scripts/group_names.py), so a link, an alert or a
saved role carrying it still opens what it became: a split or removed
category opens its "to", or its whole sector. The map is restated for the
Functions in functions/_renamed.js, written here too.

SLED HQ KEYS: a renamed or moved category keeps its key. A split, removed or
merged one's key is dropped - unless its "to" is a category this same run
added, which then carries the old key instead of a new one (it continues the
old industry for HQ; one key per target). When several go to one target, it
carries the key HQ joins the most suppliers on (data/supplier_categories.json
assignments), whatever the order of the moves; a remove - a category with no
company in it - carries its key only when HQ joins suppliers on it; a run
whose carry breaks that rule is refused, nothing written (_carry_unheld). A
dropped key HQ joins suppliers on (a category merged into one that keeps its
own key, or the smaller of two merged into a new one) is said with its count:
those suppliers are filed under an industry HQ will not see again until the
export is rebuilt (supplier_categories.py --write, which needs the supplier
page caches, so only on the machine that has them). Until then selftest says
each as a note with that step, where schema.json `renamed` sends the dropped
category to a live group (check_suppliers_land_in_the_govtech_categories,
check_every_category_keeps_its_industry_key); it FAILS for a dropped key
`renamed` sends nowhere live, and for a category carrying a key `renamed`
never sent there where HQ joins more suppliers on one that was. Every key a
run drops is written to supplier_categories.DROPPED_KEYS: once committed, an
empty category removed into one the run adds reads exactly as an empty one
renamed and given a new key, and only that table tells a key dropped from a
key a rename lost - which selftest FAILS, however few suppliers HQ joins on it.
Its lines stay, so a key it names is never given out again: an add whose key
(the default, "<sector key>/<category slug>", or its "category_keys") is one
is refused with the day it was dropped. Given out again, a later rename that
lost it would read as dropped, and pass.

IN CODE, the simple literals are rewritten in a fixed list of files (CODE):
a renamed sector's "Name" wherever it is a whole string, a renamed or moved
pair wherever it is written as ("Sector", "Category") or its list and JSON
forms. Where a sector alone is a valid target (the conference crosswalk, the
search phrases in semantic.py and index.html), a split, removed or merged
pair is rewritten to its "to" (a merge's target; a split's old sector when
no "to" is given) - and DROPPED instead where widening would be wrong: a
category removed with no company in it and no "to", a catch-all (Suppliers &
Services) whose target is a whole sector, or a target the phrases already
reach. A phrase list whose only target would be dropped is left as it is.
Every line rewritten or dropped that way is printed, for a person to check.
Anything else naming the old pair (add_company's hints, the supplier
vocabulary) is LISTED, because only a person can say which new category
those words belong to. Old names left anywhere else in code or pages are
listed too. selftest (check_code_maps_name_only_live_groups) is red while any
code map still names a group that is not live, so a half-done rename never
reaches the nightly.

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
import contextlib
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
# The bucket every sector carries for what is not a product. A phrase that
# reaches it (consulting, staffing) means "the catch-all", never "every
# company in the sector", so it is never widened to a whole sector.
CATCH_ALL = "Suppliers & Services"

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

def plan_schema(schema: dict, moves: list, sector_keys: dict, category_keys: dict,
                weight: dict | None = None, dropped_keys: dict | None = None) -> dict:
    """Apply the moves to schema.json's names. Returns the new schema, the
    steps the data is put through, the aliases, and the key changes.
    `weight`: the suppliers SLED HQ joins on each key (hq_weight()), which
    decides the key a category this run adds carries. `dropped_keys`:
    supplier_categories.DROPPED_KEYS ({key: the day it was dropped}), the
    keys an add may never give out again."""
    if not isinstance(moves, list) or not moves:
        raise Refused("the moves file must be a JSON list of moves")
    new = copy.deepcopy(schema)
    sectors = new["sectors"]
    old_names = set(G.renamed_of(schema))
    steps, aliases = [], []
    sk = dict(sector_keys)
    ck = dict(category_keys)
    ck_drop = []
    # the sectors and categories this run adds, under the names they end up
    # with (a later move may rename one): their keys are the lines to add.
    # `carried`: a made category that took a dropped one's key instead ->
    # (rank, the category the key came from).
    made_sec, made, carried = set(), set(), {}
    weight = weight or {}
    dropped_keys = dropped_keys or {}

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
                "add", "rename", "move-members", "split-to-sector", "remove", "merge"):
            raise Refused(f"{what}: op must be add, rename, move-members, split-to-sector, "
                          f"remove or merge")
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
                sk[s] = key
                made_sec.add(s)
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
                # A DROPPED KEY IS NEVER GIVEN OUT AGAIN (review, 2026-12-15,
                # round 7): DROPPED_KEYS lines stay, so a key given out again
                # still reads as dropped there, and a later rename that lost
                # it would pass selftest as a drop
                if key in dropped_keys:
                    raise Refused(
                        f"{what}: the SLED HQ key {key!r} for {s} / {c} was dropped on "
                        f"{dropped_keys[key]} (supplier_categories.DROPPED_KEYS), and a dropped key is "
                        f"never given out again: HQ's last export may still name it, and a later rename "
                        f"that lost it would read as dropped. Give the category another name, or keep "
                        f"the name and give it another key: \"category_keys\": "
                        f"{{{json.dumps(c, ensure_ascii=False)}: \"{sk[s]}/<another slug>\"}}")
                sector(s)["categories"].append(c)
                ck[(s, c)] = key
                made.add((s, c))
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
            made_sec = {to if x == src else x for x in made_sec}
            made = {((to if a == src else a), b) for a, b in made}
            carried = {((to if a == src else a), b): v for (a, b), v in carried.items()}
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
            if (s, c) in made:
                made.discard((s, c))
                made.add((ts, tc))
            if (s, c) in carried:
                carried[(ts, tc)] = carried.pop((s, c))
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
        elif op in ("split-to-sector", "remove", "merge"):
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
            # WHERE ITS OLD LINKS GO: "to", or the old sector. A link to a
            # group whose companies all went elsewhere must not open a sector
            # holding none of them (the 2026-12-15 regroup moves Streets out
            # of Public Works, Elections & Voting into Clerk, Records &
            # Elections).
            explicit = mv.get("to") is not None
            if op == "merge" and not explicit:
                raise Refused(f"{what}: a merge names the category its members go to: "
                              f"\"to\": \"Sector / Category\"")
            if explicit:
                to = mv["to"]
                if not isinstance(to, str) or not to.strip():
                    raise Refused(f"{what}: \"to\" must be a sector or \"Sector / Category\"")
                ts, tc = G.split(to)
                if op == "merge" and tc is None:
                    raise Refused(f"{what}: a merge goes into a category (\"Sector / Category\"), "
                                  f"not the sector {to!r}")
                if not live(ts, tc):
                    raise Refused(f"{what}: \"to\" {to!r} is not a live group (add or rename "
                                  f"it first); its old links would open nothing")
            else:
                ts, tc = s, None
                if members and not any(t[0] == s for t in members.values()):
                    went = sorted({G.join(*t) for t in members.values()})
                    raise Refused(f"{what}: none of {src}'s companies stays in {s} (they go to "
                                  f"{', '.join(went[:4])}), so its old links would open a sector "
                                  f"holding none of them. Say where they go with \"to\": a sector "
                                  f"or \"Sector / Category\" (\"to\": \"{s}\" keeps that default)")
            old_key = ck.pop((s, c), None)
            made.discard((s, c))
            carried.pop((s, c), None)
            # A CATEGORY THIS RUN MADE CONTINUES THE OLD ONE FOR SLED HQ - the
            # one HQ joins the most suppliers on, whatever the order of the
            # moves. It was first come: removing the empty Elections & Voting
            # into Clerk, Records & Elections / Elections before merging
            # General Gov / Elections in gave the target the empty one's key,
            # and dropped general-gov/elections with its 21 suppliers (review,
            # 2026-12-15). A remove has no company in it: it carries only a key
            # HQ joins suppliers on.
            w = weight.get(old_key, 0) if old_key else 0
            rank = (w, op != "remove")
            had = carried.get((ts, tc)) if tc is not None else None
            if old_key and tc is not None and (ts, tc) in made and (op != "remove" or w > 0) \
                    and (had is None or rank > had[0]):
                if had is not None:
                    ck_drop.append(had[1])          # the key it carried before goes
                ck[(ts, tc)] = old_key
                carried[(ts, tc)] = (rank, (s, c))
            else:
                ck_drop.append((s, c))
            if op == "merge":
                steps.append(("merge", (s, c), (ts, tc), i))
            else:
                steps.append(("split", (s, c), members, i, (ts, tc), explicit, op))
            aliases.append((G.join(s, c), G.join(ts, tc)))
            old_names.add(G.join(s, c))
    ck_carry = [(was, now) for now, (_rank, was) in carried.items()]
    renamed = compose(G.renamed_of(schema), aliases)
    new["renamed"] = renamed
    bad = G.problems(new)
    if bad:
        raise Refused(f"the schema these moves make is not one the board can run on: {bad[0]}")
    unheld = _carry_unheld(category_keys, renamed, ck, made, weight)
    if unheld:
        raise Refused(f"a category this run adds does not carry the SLED HQ key HQ joins the most "
                      f"suppliers on - a fault in rename_group.py, not in the moves: {unheld[0]}")
    # THE KEYS THIS RUN DROPPED, by value: every key there before that no
    # category carries after (a rename moved its key, a carry kept it). Written
    # to supplier_categories.DROPPED_KEYS, the one place a key dropped is told
    # from a key a rename lost once the run is committed (review, 2026-12-15,
    # round 6)
    kept = set(ck.values())
    keys_dropped = sorted({k for k in category_keys.values() if k not in kept})
    return {"schema": new, "steps": steps, "aliases": aliases, "renamed": renamed,
            "sector_keys": sk, "sk_add": {x: sk[x] for x in made_sec}, "category_keys": ck,
            "ck_add": {p: ck[p] for p in made}, "ck_drop": ck_drop, "ck_carry": ck_carry,
            "keys_dropped": keys_dropped}


def _carry_unheld(category_keys: dict, renamed: dict, keys_now: dict, added, weight: dict) -> list[str]:
    """The categories a run adds that break the carry rule, said: of the keys
    of the categories it sent to one (merged, split or removed into it,
    renamed or moved on the way), it carries the one HQ joins the most
    suppliers on, when HQ joins any on one of them.

    THE CARRY, HELD WHERE IT CAN BE (review, 2026-12-15, round 4). This reads
    what the run made - schema.json `renamed` and the keys - not the carry's
    own bookkeeping, so a carry that took the lighter key is refused before
    anything is written. selftest's check of the export cannot hold it: there
    a category added that carries a merged one's key reads exactly as a
    category renamed that keeps its own (`renamed` sends both old names to it
    alike), and a renamed one may keep a key HQ joins fewer suppliers on than
    one merged into it since."""
    out = []
    for now in sorted(added):
        to = G.join(*now)
        sent = sorted(((weight.get(k, 0), k) for (s, c), k in category_keys.items()
                       if G.category_went(s, c, renamed) == to), reverse=True)
        has = keys_now.get(now)
        if sent and sent[0][0] > 0 and weight.get(has, 0) < sent[0][0]:
            out.append(f"{to} carries {has} ({weight.get(has, 0)} supplier(s) HQ joins on it), not "
                       f"{sent[0][1]} ({sent[0][0]}), the most of the keys sent to it")
    return out


def hq_weight(data_dir: pathlib.Path) -> dict:
    """{SLED HQ key: suppliers HQ joins on it}, from the last export
    (data/supplier_categories.json `assignments`); {} without one."""
    p = data_dir / "supplier_categories.json"
    try:
        doc = json.loads(p.read_text()) if p.exists() else {}
    except ValueError:
        return {}
    out: dict = {}
    for a in (doc.get("assignments") if isinstance(doc, dict) else None) or []:
        if isinstance(a, dict) and isinstance(a.get("industry"), str):
            out[a["industry"]] = out.get(a["industry"], 0) + 1
    return out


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
        elif st[0] in ("pair", "merge"):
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


def _code_target(st) -> tuple:
    """Where a split, removed or merged pair goes in a map a sector alone can
    stand in (the crosswalk, the search phrases): ((sector, category or None),
    why), or (None, why) to drop it rather than widen it."""
    x = st[1][1]
    if st[0] == "merge":
        return st[2], f"merged into {G.join(*st[2])}"
    target, explicit, op = st[4], st[5], st[6]
    if x == CATCH_ALL and target[1] is None:
        return None, f"{CATCH_ALL} is a catch-all: never widened to a whole sector"
    if explicit:
        return target, f"its old links go to {G.join(*target)}"
    if op == "remove":
        return None, "removed with no company in it: not widened to its sector"
    return target, "split: widened to its sector, the default (a \"to\" sends it elsewhere)"


GO = re.compile(r'"go"\s*:\s*\[')
ENTRY = re.compile(r'\[\s*("(?:[^"\\]|\\.)*")\s*,\s*("(?:[^"\\]|\\.)*"|None|null)\s*\]')
CROSS = r'(?m)^[^\n]*\)\s*:\s*\(\s*{a}\s*,\s*{x}\s*\)[^\n]*\n'


def _go_lists(text: str) -> list[tuple[int, int]]:
    """(start, end) of each concept's "go" list, inside its outer brackets."""
    out = []
    for m in GO.finditer(text):
        i, depth, quoted = m.end(), 1, False
        while i < len(text) and depth:
            ch = text[i]
            if quoted:
                if ch == "\\":
                    i += 1
                elif ch == '"':
                    quoted = False
            elif ch == '"':
                quoted = True
            elif ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
            i += 1
        out.append((m.end(), i - 1))
    return out


def _target_lit(rel: str, to: tuple) -> str:
    s, c = to
    if rel == "index.html":
        return json.dumps([s, c], ensure_ascii=False, separators=(",", ":"))
    return "[" + json.dumps(s, ensure_ascii=False) + ", " + (
        json.dumps(c, ensure_ascii=False) if c is not None else "None") + "]"


def _retarget(rel: str, text: str, old: tuple, to, why: str, said: list) -> str:
    """The old pair, in one map a whole sector can stand in, rewritten to
    `to` or dropped (to=None). Each line touched is added to `said`."""
    a, x = old

    def line(t, at):
        return t.count("\n", 0, at) + 1

    def go(t, s, e):
        return re.sub(r"\s+", " ", t[s - 1:e + 1])[:100]

    if rel == "scripts/conference_sectors.py":
        pat = re.compile(CROSS.format(a=_lit(a), x=_lit(x)))
        while True:
            m = pat.search(text)
            if not m:
                return text
            n, was = line(text, m.start()), m.group(0).strip()[:110]
            if to is None:
                text = text[:m.start()] + text[m.end():]
                said.append(f"{rel}:{n}: {G.join(a, x)}: dropped ({why}): {was}")
                continue
            val = re.compile(r"(\)\s*:\s*\(\s*)" + _lit(a) + r"(\s*,\s*)" + _lit(x) + r"(\s*\))")
            lit = json.dumps(to[0], ensure_ascii=False)
            lit2 = json.dumps(to[1], ensure_ascii=False) if to[1] is not None else "None"
            row = val.sub(lambda v: v.group(1) + lit + v.group(2) + lit2 + v.group(3), m.group(0), 1)
            text = text[:m.start()] + row + text[m.end():]
            said.append(f"{rel}:{n}: {G.join(a, x)}: -> {G.join(*to)} ({why}): {row.strip()[:110]}")
    # semantic.py and index.html: inside each concept's "go" list
    for start, end in reversed(_go_lists(text)):
        for _ in range(8):
            inner = text[start:end]
            ents = []
            for m in ENTRY.finditer(inner):
                c = m.group(2)
                ents.append((m.start(), m.end(), json.loads(m.group(1)),
                             None if c in ("None", "null") else json.loads(c)))
            hit = next((k for k, e in enumerate(ents) if (e[2], e[3]) == (a, x)), None)
            if hit is None:
                break
            at = start + ents[hit][0]
            n = line(text, at)
            have = {(e[2], e[3]) for e in ents}
            drop = to is None or tuple(to) in have
            if drop and len(ents) == 1:
                break           # its only target: left for a person (leftovers lists it)
            if drop:
                if hit < len(ents) - 1:
                    cut = (ents[hit][0], ents[hit + 1][0])
                else:
                    cut = (ents[hit - 1][1], ents[hit][1])
                text = text[:start + cut[0]] + text[start + cut[1]:]
                end -= cut[1] - cut[0]
                said.append(f"{rel}:{n}: {G.join(a, x)}: dropped ("
                            + (why if to is None else f"{G.join(*to)} is already there")
                            + f"): \"go\": {go(text, start, end)}")
            else:
                lit = _target_lit(rel, tuple(to))
                s0, s1 = start + ents[hit][0], start + ents[hit][1]
                text = text[:s0] + lit + text[s1:]
                end += len(lit) - (s1 - s0)
                said.append(f"{rel}:{n}: {G.join(a, x)}: -> {G.join(*to)} ({why}): "
                            f"\"go\": {go(text, start, end)}")
    return text


def plan_code(root: pathlib.Path, plan: dict) -> dict:
    """{path: (before, after)} for the CODE files, the lines a split, a
    remove or a merge rewrote or dropped (each for a person to check), and
    what is left for a person."""
    out, left, retargeted = {}, [], []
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
        elif st[0] in ("split", "merge"):
            a, x = st[1]
            # where a whole sector is a valid target, the old pair goes where
            # its old links go - or is dropped where that would widen it
            to, why = _code_target(st)
            for rel in ("scripts/conference_sectors.py", "scripts/semantic.py", "index.html"):
                if rel in new:
                    new[rel] = _retarget(rel, new[rel], (a, x), to, why, retargeted)
            # and its SLED HQ key goes with it (a carried one is added back
            # under its new category with the keys this run adds, below)
            sub("scripts/supplier_categories.py", r"\n    \(" + _lit(a) + r", " + _lit(x)
                + r"\): \"[^\"]*\",(?=\n)", lambda m: "")
    sc = "scripts/supplier_categories.py"
    if sc in new:
        for s, key in plan["sk_add"].items():
            new[sc] = _insert(new[sc], "SECTOR_KEYS", f'    {json.dumps(s)}: {json.dumps(key)},\n')
        for (s, c), key in plan["ck_add"].items():
            new[sc] = _insert(new[sc], "CATEGORY_KEYS",
                              f'    ({json.dumps(s)}, {json.dumps(c)}): {json.dumps(key)},\n')
        # every key the run dropped, so selftest tells it from a key a rename
        # lost (a rename keeps its key): see supplier_categories.DROPPED_KEYS
        if plan.get("keys_dropped"):
            had = _dict_literal(new[sc], "DROPPED_KEYS")
            day = dt.date.today().isoformat()
            for key in plan["keys_dropped"]:
                if key not in had:
                    new[sc] = _insert(new[sc], "DROPPED_KEYS", f'    {json.dumps(key)}: {json.dumps(day)},\n')
    # THE BOARD'S TIER: a renamed sector's key was rewritten above and keeps its
    # value; a new sector gets a key with None (no tier printed), as a tier is
    # printed on every company page and only the owner rules one
    tier_added = []
    if "scripts/build_board.py" in new and plan["sk_add"]:
        new["scripts/build_board.py"], tier_added = _tier_add(new["scripts/build_board.py"],
                                                              sorted(plan["sk_add"]))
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
    return {"files": out, "left": left, "retargeted": retargeted, "tier_added": tier_added}


def _insert(text: str, name: str, line: str) -> str:
    m = re.search(rf"^{name} = \{{.*?\n(\}})", text, re.S | re.M)
    if not m:
        raise Refused(f"no {name} block to add a key to")
    return text[:m.start(1)] + line + text[m.start(1):]


def _tier_add(text: str, sectors: list) -> tuple[str, list]:
    """build_board.py with a TIER key, None, for each of these sectors it has
    none for, and those sectors. TIER's closing brace ends its last entry's
    line, so _insert's block form cannot find it: the dict is found by ast."""
    node = next((n for n in ast.parse(text).body if isinstance(n, ast.Assign)
                 and [getattr(x, "id", None) for x in n.targets] == ["TIER"]
                 and isinstance(n.value, ast.Dict)), None)
    if node is None:
        raise Refused("scripts/build_board.py has no TIER = {...} to give a new sector its key")
    have = {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
    add = [s for s in sectors if s not in have]
    if not add:
        return text, []
    raw = text.encode()
    starts = [0]
    for line in raw.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    close = starts[node.value.end_lineno - 1] + node.value.end_col_offset - 1
    head = raw[:close].rstrip()
    lines = ",\n        ".join(f"{json.dumps(s, ensure_ascii=False)}: None" for s in add)
    return ((head + (b"" if head.endswith((b",", b"{")) else b",") + b"\n        "
             + lines.encode() + raw[close:]).decode(), add)


def leftovers(root: pathlib.Path, plan: dict, rewritten: dict) -> list[str]:
    """Old names still written in code and pages after the rewrite: each a
    line for a person to look at (prose, tests, a widened pair's words)."""
    olds = []
    for st in plan["steps"]:
        if st[0] == "sector":
            olds.append((st[1], None))
        elif st[0] in ("pair", "split", "merge"):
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
    # any other layout - a batch written by hand or by an agent with indent=4,
    # a tab, compact separators: the file's OWN indent, read off its first
    # indented line, and its own separators, rather than one it never had
    m = re.search(r"\n([ \t]+)\S", text)
    ind = (len(m.group(1)) if "\t" not in m.group(1) else m.group(1)) if m else None
    nl = "\n" if text.endswith("\n") else ""
    for sep in ((",", ": "), (", ", ": "), (",", ":"), (", ", ":")):
        for ea in (False, True):
            if json.dumps(was, indent=ind, separators=sep, ensure_ascii=ea) + nl == text:
                return json.dumps(obj, indent=ind, separators=sep, ensure_ascii=ea) + nl
    return json.dumps(obj, indent=ind, ensure_ascii=False) + nl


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


def _replace(p: pathlib.Path, text: str) -> None:
    """One file, whole: written beside itself, then moved over it."""
    tmp = p.with_name(p.name + ".rename-tmp")
    try:
        tmp.write_text(text)
        tmp.replace(p)
    finally:
        tmp.unlink(missing_ok=True)


def _journal_files() -> list[pathlib.Path]:
    """Every file the journal is: the live file, its archive folder's files
    and the old single archive file (or its folding copy), where they are."""
    d = journal.LOG.parent
    out = [p for p in (journal.LOG, journal.legacy_archive(d), journal.folding_archive(d))
           if p.is_file()]
    a = journal.archive_dir(d)
    if a.is_dir():
        out += sorted(p for p in a.rglob("*") if p.is_file())
    return out


def _put_bytes(p: pathlib.Path, data: bytes) -> None:
    tmp = p.with_name(p.name + ".rename-tmp")
    try:
        tmp.write_bytes(data)
        tmp.replace(p)
    finally:
        tmp.unlink(missing_ok=True)


def _journal_back(was: dict, had_archive: bool) -> tuple[list[str], list[str], list[str]]:
    """The journal put back to the bytes it held before the run: (files
    restored, files this run made and removed, files that could not be put
    back), each named from the journal's folder."""
    d = journal.LOG.parent

    def rel(p):
        return p.relative_to(d).as_posix()
    restored, removed, stuck = [], [], []
    for p in _journal_files():
        if p not in was:
            try:
                p.unlink()
                removed.append(rel(p))
            except OSError as e:
                stuck.append(f"{rel(p)} ({e})")
    for p, b in was.items():
        try:
            if not p.is_file() or p.read_bytes() != b:
                _put_bytes(p, b)
                restored.append(rel(p))
        except BaseException as e:      # noqa: BLE001
            stuck.append(f"{rel(p)} ({e})")
    a = journal.archive_dir(d)
    if not had_archive and a.is_dir() and not any(a.iterdir()):
        a.rmdir()
    journal._CACHE = None           # a writer outside _write_entries invalidates, as it does
    return restored, removed, stuck


def write(plan: dict, data: dict, code: dict, data_dir: pathlib.Path, root: pathlib.Path,
          by: str, why: str, batch: str) -> list[str]:
    """Journal and write every data file, then the code. All or nothing:
    every step is checked before the first is written, and anything that
    stops it part way (a refusal, an I/O error, an interrupt) puts back
    every file already replaced, from the text read before, AND the journal
    as it was before the run, and says which files it put back.

    THE JOURNAL GOES BACK TOO (review, 2026-12-15). A run stopped part way
    put the files back and kept the entries it had made: the journal then
    said 485 companies had moved when none had, check_journal_matches_reality
    and publish.py (journal.unwritten_owner_fields) read every one as a
    write nobody journalled, and told the operator to recover the
    after-images - re-applying the half migration. So the journal and its
    archive are read before the first entry and written back on the way
    out, under the journal's lock for the whole run, so no other writer's
    entry lands in between and is lost with them."""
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
    touched: dict[pathlib.Path, tuple[str, str]] = {}   # file -> (its name, its text before this run)
    with contextlib.ExitStack() as held:
        try:
            held.enter_context(journal.journal_lock())
        except RuntimeError as e:       # another writer holds it past LOCK_WAIT: nothing written
            raise Refused(str(e)) from e
        had_archive = journal.archive_dir(journal.LOG.parent).is_dir()
        jwas = {p: p.read_bytes() for p in _journal_files()}
        try:
            for name, before, after, text in planned:
                eid, refusal = journal.record(name, before, after, G.RENAME_ACTION, by, why, True, extra)
                if refusal:
                    raise Refused(f"{name}: {refusal}")
                if eid:
                    ids.append(eid)
                p = data_dir / name
                touched.setdefault(p, (name, text))
                _replace(p, _dump_like(text, after))
            for rel, (b, a) in code["files"].items():
                touched.setdefault(root / rel, (rel, b))
                _replace(root / rel, a)
        except BaseException as e:      # noqa: BLE001 - every way out puts the tree back
            back, stuck = [], []
            for p, (name, text) in touched.items():
                try:
                    if not p.is_file() or p.read_text() != text:     # the one it stopped at may be as it was
                        _replace(p, text)
                        back.append(name)
                except BaseException as e2:     # noqa: BLE001
                    stuck.append(f"{name} ({e2})")
            restored, removed, jstuck = _journal_back(jwas, had_archive)
            for eid in ids:
                if eid in journal.WRITTEN:
                    journal.WRITTEN.remove(eid)
            jname = journal.LOG.name
            said = [f"stopped part way ({type(e).__name__}: {e}). Put back the {len(back)} file(s) "
                    f"it had written, as they were before this run" + (f": {', '.join(back)}" if back else "")]
            if stuck:
                said.append(f"COULD NOT put back {', '.join(stuck)} - restore those with git checkout")
            n = f"{len(ids)} entr{'y' if len(ids) == 1 else 'ies'}" + (f" ({ids[0]}..{ids[-1]})" if ids else "")
            if jstuck:
                said.append(f"COULD NOT put back the journal's {', '.join(jstuck)}: the {n} this run "
                            f"made name writes taken back - restore {jname} and {journal.ARCHIVE_DIR}/ "
                            f"with git checkout before anything reads them")
            elif restored or removed:
                said.append("put the journal back as it was before this run ("
                            + "; ".join(([f"{', '.join(restored)} restored"] if restored else [])
                                        + ([f"{', '.join(removed)} removed, made by this run"]
                                           if removed else []))
                            + f"): the {n} this run made are gone with the writes they named")
            else:
                said.append(f"the journal ({jname}) was not written")
            raise Refused("; ".join(said)) from e
    return ids


# ------------------------------------------------------------------ main

def run(moves: list, data_dir: pathlib.Path, root: pathlib.Path, do_write: bool,
        by: str = "owner", why: str = "", out=print) -> int:
    schema = json.loads((data_dir / "schema.json").read_text())
    sc_text = (root / "scripts" / "supplier_categories.py").read_text()
    try:
        weight = hq_weight(data_dir)
        plan = plan_schema(schema, moves, _dict_literal(sc_text, "SECTOR_KEYS"),
                           _dict_literal(sc_text, "CATEGORY_KEYS"), weight,
                           _dict_literal(sc_text, "DROPPED_KEYS"))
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
        out(f"  {name}: {n} record(s) left under a split or removed name: the readers open "
            f"what that name became")
    out("code:")
    for rel in sorted(code["files"]):
        out(f"  {rel}: rewritten")
    if code.get("tier_added"):
        out(f"  build_board.TIER: {', '.join(code['tier_added'])} added with no tier printed "
            f"(None) until the owner rules one; a renamed sector keeps its tier")
    if plan["ck_drop"]:
        out(f"  SLED HQ keys dropped with their categories: "
            f"{', '.join(G.join(*p) for p in plan['ck_drop'])}")
    for was, now in plan.get("ck_carry") or []:
        k = plan["category_keys"].get(now)
        out(f"  SLED HQ key of {G.join(*was)} ({k}, {weight.get(k, 0)} supplier(s) HQ joins on it) "
            f"carried to {G.join(*now)}, a category this run adds")
    # A KEY HQ JOINS SUPPLIERS ON, DROPPED (review, 2026-12-15, round 3): its
    # suppliers are filed under an industry no category carries until the
    # export is rebuilt, which CI cannot do (it has no supplier page cache)
    kept = set(plan["category_keys"].values())
    for k in sorted({v for v in _dict_literal(sc_text, "CATEGORY_KEYS").values()
                     if v not in kept and weight.get(v)}):
        out(f"  SLED HQ: {weight[k]} supplier(s) filed under {k} need re-filing: run "
            f"supplier_categories.py --write on the machine with the page caches")
    if code["retargeted"] or code["left"]:
        out(f"left for a person ({len(code['retargeted']) + len(code['left'])} line(s)):")
    if code["retargeted"]:
        out(f"  rewritten or dropped where a split, removed or merged group was named "
            f"({len(code['retargeted'])}); check each says what the words mean now:")
        # every one, however many: a person checks each (review, 2026-12-15)
        for line in code["retargeted"]:
            out(f"    {line}")
    if code["left"]:
        out(f"  still naming an old group ({len(code['left'])}; selftest "
            f"check_code_maps_name_only_live_groups is red while a code map does):")
        for line in code["left"][:60]:
            out(f"    {line}")
        if len(code["left"]) > 60:
            out(f"    ... and {len(code['left']) - 60} more")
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
