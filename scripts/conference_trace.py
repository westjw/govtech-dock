#!/usr/bin/env python3
"""Which conference tags on a company trace to a floor on file. Reads only; no network.

    python3 scripts/conference_trace.py              # the held tags, counted by conference
    python3 scripts/conference_trace.py --list TAG   # the companies held under one tag
    python3 scripts/conference_trace.py --json FILE  # the whole report, ids and counts (no names)

THE OWNER, 2026-12-23: "Hold the untraceable tags until each one is traced to an
exhibitor list." A tag on a company (its `source`, as build_board._event_tags reads
it) says the company's name was on that edition's exhibitor or sponsor list. Most of
the 2,993 tags came through a floor the repo keeps; about 640 did not. 449 sit on tags
with no floor on file at all (IACP 2026, ICMA 2025, NSA 2026, AAAE 2026, TechConnect
2026, Broadband Nation 2026), tagged on 2026-08-18 (f2a8c74b) before the floor door
existed; the rest on tags whose floor on file does not list the company (NACo 2026,
whose reader dropped 68 menu names, NIGP, ICMA 2026, APTA). Nothing on file says they
were on those lists, so the site does not say it either.

A TAG SHOWS ONLY WHEN IT TRACES (`traces`): a floor on file for that very tag lists the
company. The floors on file are the three records the floor door keeps:

  data/exhibitors_*.json                    a staged floor (sweep, browser, reader)
  data/conference_intake/staged/*.json      a hand-staged floor (the first sweeps)
  data/conference_intake/reads/*.json       a reader's verdict on a floor's name
                                            (vendor, supplier, agency, unsure;
                                            never not_a_company)

and a company is LISTED on one when, in this order:
  - a name on the floor reads as the company's name or one of its also_known_as, the
    way intake matched it (conference_intake.norm), or the same with the spaces out
    ("Open Gov" is OpenGov); a floor line naming several ("Honeywell; US Digital
    Designs; Fiplex") is read part by part;
  - the floor links the company's own website (same host);
  - a floor name STARTS with the company's whole name and goes on with words that are
    not another company's ("Vaisala Xweather", "Bullard Thermal Imaging"), or ENDS
    "by <the company>" ("IamResponding by RapidSOS"). Only for a name of two words or
    seven letters, never past an organisation word ("Forerunner Industries" is held for
    Forerunner), and never when the floor links that line to another site;
  - a research candidate filed off that floor (conference_intake/govtech_candidates,
    remaining_candidates, pass1_govtech: `source_event` is the tag) whose name is on
    the floor and whose website is the company's: the card door's own trail.

A TAG OF AN EVENT RULED OUT OF SCOPE (`sled: false` on its row, TechConnect) is held
whatever its floor says: the tab already leaves the event out.

NOTHING IS DELETED. A held tag stays in companies.json (source and description); it is
counted here, listed by conference for tracing, and the day a floor that lists the
company is staged (the weekly scrub's floor recheck, a browser read, a reader) the tag
traces and shows with no other step. There is no person's ruling for conference tags in
the repo (2026-12-23); a person traces a held tag by staging the floor that lists it.

build_board reads this for the organisations' `conferences`, the Conferences tab's
counts and the "exhibited at" tail it ships in a description, so the company page's
box, the card's "on N exhibitor lists", the story and the tab cannot disagree.
"""
from __future__ import annotations

import argparse
import collections
import json
import pathlib
import re
import sys
import urllib.parse as up

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "scripts"))

# the reader verdicts that say a name on a floor is a real exhibitor or sponsor
LISTED_VERDICTS = ("vendor", "supplier", "agency", "unsure")
CANDIDATE_FILES = ("govtech_candidates.json", "remaining_candidates.json", "pass1_govtech.json")
# words after a company's name that make the floor line another organisation's name
# ("Forerunner Industries" is not Forerunner): a prefix match stops at one of these
ORG_WORDS = frozenset("""industries industry systems system solutions solution technologies
technology tech services service consulting consultants partners labs laboratories
enterprises enterprise products manufacturing associates foundation association institute
council society agency authority university college school district county city state
department""".split())
# why a tag is held, in the report's words
WHY = {"no_floor": "no floor on file for this tag",
       "not_on_floor": "the floor on file does not list the company",
       "out_of_scope": "the event is ruled out of scope (sled: false)"}


def _norm(name) -> str:
    import conference_intake as ci          # its matcher, so a trace reads names as intake filed them
    return ci.norm(str(name or ""))


def _plain(name) -> str:
    """Lower-case words and digits only, nothing taken off but parentheticals: what a
    prefix match reads (norm takes "US" and "Group" off, and "US Digital Designs" must
    never read as a name inside "Honeywell Technologies Digital Designs")."""
    s = re.sub(r"\([^)]*\)", " ", str(name or "").lower())
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", s)).strip()


def host(url) -> str:
    u = str(url or "").strip()
    if not u:
        return ""
    h = up.urlsplit(u if "//" in u else "//" + u).netloc.lower().split(":")[0]
    return h[4:] if h.startswith("www.") else h


def _parts(name) -> list:
    """A floor line and, when it names several, each of them."""
    s = str(name or "")
    bits = [b for b in re.split(r"\s*[;|]\s*|\s+/\s+", s) if b.strip()]
    return [s] + (bits if len(bits) > 1 else [])


def _floor() -> dict:
    return {"names": set(), "compact": set(), "lines": [], "hosts": set(), "files": [], "cands": []}


def _add(fl: dict, name, website) -> None:
    h = host(website)
    for part in _parts(name):
        k = _norm(part)
        if k:
            fl["names"].add(k)
            fl["compact"].add(k.replace(" ", ""))
        p = _plain(part)
        if p:
            fl["lines"].append((p, h))
    if h:
        fl["hosts"].add(h)


def _read(p: pathlib.Path):
    try:
        return json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def floors_on_file(data: pathlib.Path | None = None) -> dict:
    """{tag: floor} for every floor the repo keeps; see the module docstring."""
    data = data or DATA
    out: dict = collections.defaultdict(_floor)
    tag_of_file: dict = {}
    for p in sorted(data.glob("exhibitors_*.json")):
        d = _read(p)
        if not isinstance(d, dict) or not str(d.get("event_tag") or "").strip():
            continue
        t = d["event_tag"].strip()
        tag_of_file[p.name] = t
        out[t]["files"].append(f"data/{p.name}")
        for e in d.get("exhibitors") or []:
            if isinstance(e, dict):
                _add(out[t], e.get("name"), e.get("website"))
    for p in sorted((data / "conference_intake" / "staged").glob("*.json")):
        d = _read(p)
        if not isinstance(d, dict):
            continue
        t = str(d.get("event_tag") or d.get("conference") or "").strip()
        if not t:
            continue
        out[t]["files"].append(f"data/conference_intake/staged/{p.name}")
        for e in d.get("exhibitors") or []:
            if isinstance(e, dict):
                _add(out[t], e.get("name"), e.get("website"))
    for p in sorted((data / "conference_intake" / "reads").glob("*.json")):
        recs = _read(p)
        for r in recs if isinstance(recs, list) else []:
            if not isinstance(r, dict) or r.get("verdict") not in LISTED_VERDICTS:
                continue
            if r.get("person") or not isinstance(r.get("name"), str):
                continue
            f = str(r.get("file") or "")
            t = tag_of_file.get(f) or str(r.get("event") or "").strip()
            if not t:
                continue
            rel = f"data/conference_intake/reads/{p.name}"
            if rel not in out[t]["files"]:
                out[t]["files"].append(rel)
            _add(out[t], r["name"], None)
    for name in CANDIDATE_FILES:
        rows = _read(data / "conference_intake" / name)
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict):
                continue
            t = str(r.get("source_event") or "").strip()
            if t in out:
                out[t]["cands"].append((_norm(r.get("name") or r.get("company_name")), host(r.get("website"))))
    return dict(out)


def out_of_scope(cat: list) -> set:
    """Every tag (current and prior) of a catalogue row ruled out of scope."""
    out = set()
    for c in cat or []:
        if isinstance(c, dict) and c.get("sled") is False:
            if c.get("event_tag"):
                out.add(c["event_tag"])
            out.update(c.get("prior_tags") or [])
    return out


def _named_on(fl: dict, keys: set) -> bool:
    return any(k and (k in fl["names"] or k.replace(" ", "") in fl["compact"]) for k in keys)


def _within(fl: dict, plains: set, h: str) -> bool:
    """A floor line that starts with the company's whole name, or ends "by" it."""
    for p in plains:
        if not p or (len(p.split()) < 2 and len(p.replace(" ", "")) < 7):
            continue
        for line, lh in fl["lines"]:
            if lh and h and lh != h:
                continue                     # the floor links this line to another site
            if line.startswith(p + " "):
                nxt = line[len(p) + 1:].split()[0]
                if nxt not in ORG_WORDS:
                    return True
            elif line.endswith(" by " + p):
                return True
    return False


def traces(c: dict, tag: str, floors: dict) -> str | None:
    """How `tag` on company `c` traces to a floor on file, or None when it does not."""
    fl = floors.get(tag)
    if not fl:
        return None
    names = [c.get("name")] + list(c.get("also_known_as") or [])
    keys = {_norm(n) for n in names if n}
    h = host(c.get("website"))
    if _named_on(fl, keys):
        return "name"
    if h and h in fl["hosts"]:
        return "website"
    if _within(fl, {_plain(n) for n in names if n}, h):
        return "named_within"
    for k, ch in fl["cands"]:
        if h and ch == h and k and _named_on(fl, {k}):
            return "candidate"
    return None


def held_why(c: dict, tag: str, floors: dict, oos: set) -> str | None:
    """None when `tag` shows on `c`; else why it is held (a key of WHY)."""
    if tag in oos:
        return "out_of_scope"
    if traces(c, tag, floors):
        return None
    return "not_on_floor" if (floors.get(tag) or {}).get("files") else "no_floor"


def split(c: dict, tags: list, floors: dict, oos: set) -> tuple[list, list]:
    """(the tags that show, [(held tag, why), ...]) in `tags`' order."""
    shown, held = [], []
    for t in tags:
        why = held_why(c, t, floors, oos)
        if why:
            held.append((t, why))
        else:
            shown.append(t)
    return shown, held


_TAIL = re.compile(r"(\s*-?\s*)exhibited at ([^;.\n]+)")


def shown_description(desc, c: dict, floors: dict, oos: set):
    """The description with its "exhibited at" list cut to the tags that show; the
    whole tail goes when none does. The record itself is never changed."""
    if not desc:
        return desc
    m = _TAIL.search(desc)
    if not m:
        return desc
    items = [e.strip() for e in m.group(2).split(",") if e.strip()]
    keep = [e for e in items if not held_why(c, e, floors, oos)]
    if keep == items:
        return desc
    if keep:
        return desc[:m.start(2)] + ", ".join(keep) + desc[m.end(2):]
    return (desc[:m.start()] + desc[m.end():]).strip()


def report(companies: list, cat: list, floors: dict | None = None) -> dict:
    """Every held tag, counted by conference, with the companies whose box empties."""
    import build_board
    floors = floors_on_file() if floors is None else floors
    issued, oos = build_board.issued_tags(cat), out_of_scope(cat)
    by_tag: dict = {}
    tagged = held_cos = 0
    instances = 0
    emptied = []
    for c in companies:
        tags = build_board._event_tags(c.get("source"), issued)
        if not tags:
            continue
        tagged += 1
        shown, held = split(c, tags, floors, oos)
        instances += len(tags)
        if held:
            held_cos += 1
        if held and not shown:
            emptied.append(c["id"])
        for t, why in held:
            row = by_tag.setdefault(t, {"tag": t, "why": why, "says": WHY[why], "count": 0,
                                        "floor_files": list((floors.get(t) or {}).get("files") or []),
                                        "companies": []})
            row["count"] += 1
            row["companies"].append(c["id"])
    rows = sorted(by_tag.values(), key=lambda r: (-r["count"], r["tag"]))
    return {"tag_instances": instances, "companies_tagged": tagged,
            "held": sum(r["count"] for r in rows), "companies_with_a_held_tag": held_cos,
            "held_by_why": dict(collections.Counter(r["why"] for r in rows for _ in r["companies"])),
            "box_empties": len(emptied), "box_empties_ids": sorted(emptied), "by_tag": rows}


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--list", metavar="TAG", help="the company ids held under one tag")
    ap.add_argument("--json", metavar="FILE", help="write the report (ids and counts, no names) to FILE")
    a = ap.parse_args(argv)
    import admin
    companies = admin.read_companies()
    cat = json.loads((DATA / "conferences.json").read_text()).get("conferences") or []
    rep = report(companies, cat)
    if a.list:
        row = next((r for r in rep["by_tag"] if r["tag"] == a.list), None)
        if not row:
            print(f"{a.list}: nothing held")
            return 0
        print(f"{a.list}: {row['count']} held - {row['says']}")
        for cid in row["companies"]:
            print(f"  {cid}")
        return 0
    print(f"{rep['tag_instances']} conference tag(s) on {rep['companies_tagged']} companies; "
          f"{rep['held']} held on {rep['companies_with_a_held_tag']} companies "
          f"({rep['box_empties']} whose Conferences box empties)")
    for why, n in sorted(rep["held_by_why"].items()):
        print(f"  {n:4} {WHY[why]}")
    for r in rep["by_tag"]:
        print(f"  {r['count']:4}  {r['tag'][:44]:44} {r['why']}")
    if a.json:
        pathlib.Path(a.json).write_text(json.dumps(rep, indent=1) + "\n")
        print(f"  wrote {a.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
