#!/usr/bin/env python3
"""Which conference tags on a company trace to a floor on file. Reads only; no network.

    python3 scripts/conference_trace.py              # the held tags, counted by conference
    python3 scripts/conference_trace.py --list TAG   # the companies held under one tag
    python3 scripts/conference_trace.py --json FILE  # the whole report, ids and counts (no names)
    python3 scripts/conference_trace.py --near       # held tags whose floor has a near match: hand check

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
    Forerunner), and never when the floor links that line to another site. A one-word
    name of five or six letters reads that way only where the company's own website is
    that name ("Xovis Germany GmbH" on xovis.com, "Altitude by Geotab" on geotab.com),
    or that name and the words after it on the line ("BRINC Drones" on brincdrones.com,
    "Kanso Software" on kansosoftware.com): "Garage - the marketplace for..." stays held
    for Garage on withgarage.com, and any name under five letters always does;
  - a research candidate filed off that floor (conference_intake/govtech_candidates,
    remaining_candidates, pass1_govtech: `source_event` is the tag) whose name is on
    the floor and whose website is the company's: the card door's own trail.

NEAR MATCHES ARE LISTED, NEVER TRACED (`near`). A held tag whose floor carries a line
spelled within a letter or two of the company's name ("Innovacer Inc" for innovaccer,
"Portqage CyberTech") or starting with a short name the rule above does not take is put
in the report's `near_matches` for a person to check against the floor. The matcher is
not loosened for them: a close spelling is as often another company.

A TAG OF AN EVENT RULED OUT OF SCOPE (`sled: false` on its row, TechConnect) is held
whatever its floor says: the tab already leaves the event out.

NOTHING IS DELETED. A held tag stays in companies.json (source and description); it is
counted here, listed by conference for tracing, and the day a floor that lists the
company is staged (the weekly scrub's floor recheck, a browser read, a reader) the tag
traces and shows with no other step.

THE OWNER'S RULING ON A NEAR MATCH (2026-12-23, "yes on all 13 near-match conference
names"). data/conference_trace_rulings.json, keyed "<tag>::<company id>", holds
{tag, company, floor_line, ruling: "listed", by: "owner", on, why}: the person held
that very floor line against the company and said it is them. The trace takes it
(`traces` -> "owner_ruling") only while the floor on file for that tag still carries
the line word for word, only by the owner, and only for that tag and company. The
misspelling is never added to also_known_as, which the board ships and other matchers
read: the ruling is about one line on one floor, not a name the company goes by.

A FLOOR READ AFTER THE SITE REFUSED THE CRAWLER IS NOT A SOURCE (2026-12-25). The
owner, answering Cloudflare's verified-bot review: "comply with cloudflare". The
review asks that a refused target is never retried from another machine, network or
browser, and eight conference sites that answer the crawler 403 or a challenge were
read on 2026-12-16 by Claude in the desktop app's built-in browser (4928ca01: PWX,
CoSN's hall, ULI, GMIS, APHSA, ALGA, NAGC, NAYS), and StormCon's refusing MapYourShow
host was drawn by render_floor on 2026-10-15. Such a file carries
`held_after_refusal` ({on, refused, read, why}, and `names` when only some of its
rows came that way): its rows, and the readers' verdicts on them, are not on the
floor, so a tag that rests only on them is held ("refused_floor") like any untraced
tag. Nothing is deleted - the names stay in the file, unshipped - and a later honest
read (the crawler, robots.txt allowing, no refusal) that finds a name releases it
(sweep_exhibitors.add_new takes it off `names`), so it traces with no other step.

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
# a one-word name shorter than MIN_PREFIX_LETTERS reads inside a floor line only on its
# own website's evidence (own_label), and never under OWN_LABEL_MIN letters
MIN_PREFIX_LETTERS = 7
OWN_LABEL_MIN = 5
# a near match (report only): the share of letters two names have in common
NEAR_RATIO = 0.86
# second-level labels a registrable name sits under (x.co.uk is "x")
_SLD = frozenset("co com org net gov ac edu ltd plc".split())
# the owner's rulings on near matches (see the module docstring)
RULINGS_FILE = "conference_trace_rulings.json"
# why a tag is held, in the report's words
WHY = {"no_floor": "no floor on file for this tag",
       "not_on_floor": "the floor on file does not list the company",
       "refused_floor": "only a list read after the site refused the crawler names it",
       "out_of_scope": "the event is ruled out of scope (sled: false)"}
# the marker on an exhibitors_*.json read after its site refused the crawler (see the
# module docstring, 2026-12-25 "comply with cloudflare")
HOLD_KEY = "held_after_refusal"


def held_names(d) -> set:
    """The exact row names of a floor file held as read after a refusal: every row when
    its `held_after_refusal` names none, else the rows it names; empty when unmarked."""
    m = d.get(HOLD_KEY) if isinstance(d, dict) else None
    if not isinstance(m, dict):
        return set()
    names = m.get("names")
    if names is None:
        return {str(e.get("name") or "") for e in d.get("exhibitors") or [] if isinstance(e, dict)}
    return {str(n) for n in names if n}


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


def own_label(website) -> str:
    """The company's own name in its website's host: xovis for www.xovis.com, diffit for
    web.diffit.me, kansosoftware for www.kansosoftware.com."""
    labels = [x for x in host(website).split(".") if x]
    if len(labels) < 2:
        return ""
    labels = labels[:-1]
    if len(labels) >= 2 and labels[-1] in _SLD:
        labels = labels[:-1]
    return re.sub(r"[^a-z0-9]", "", labels[-1])


def _parts(name) -> list:
    """A floor line and, when it names several, each of them."""
    s = str(name or "")
    bits = [b for b in re.split(r"\s*[;|]\s*|\s+/\s+", s) if b.strip()]
    return [s] + (bits if len(bits) > 1 else [])


def _floor() -> dict:
    return {"names": set(), "compact": set(), "lines": [], "hosts": set(), "files": [], "cands": [],
            "raw": [], "ruled": {}, "refused": None}


def _refused(fl: dict) -> dict:
    """The tag's held rows (read after a refusal), kept apart so held_why can say so."""
    if fl.get("refused") is None:
        fl["refused"] = _floor()
    return fl["refused"]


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
            fl["raw"].append((str(part).strip(), k, p, h))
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
    # A ROW READ AFTER ITS SITE REFUSED THE CRAWLER is kept apart, never on the floor
    # (held_after_refusal; owner, 2026-12-25: "comply with cloudflare"); so are the
    # readers' verdicts on it: {file: (every row held, the held names as intake reads them)}
    held_of_file: dict = {}
    for p in sorted(data.glob("exhibitors_*.json")):
        d = _read(p)
        if not isinstance(d, dict) or not str(d.get("event_tag") or "").strip():
            continue
        t = d["event_tag"].strip()
        tag_of_file[p.name] = t
        held = held_names(d)
        rows = [e for e in d.get("exhibitors") or [] if isinstance(e, dict)]
        kept = [e for e in rows if str(e.get("name") or "") not in held]
        if held:
            held_of_file[p.name] = (not kept, {_norm(n) for n in held})
            _refused(out[t])["files"].append(f"data/{p.name}")
        if kept or not held:
            out[t]["files"].append(f"data/{p.name}")
        for e in rows:
            on = _refused(out[t]) if str(e.get("name") or "") in held else out[t]
            _add(on, e.get("name"), e.get("website"))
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
            whole, held = held_of_file.get(f) or (False, set())
            on = _refused(out[t]) if (whole or _norm(r["name"]) in held) else out[t]
            if rel not in on["files"]:
                on["files"].append(rel)
            _add(on, r["name"], None)
    for name in CANDIDATE_FILES:
        rows = _read(data / "conference_intake" / name)
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict):
                continue
            t = str(r.get("source_event") or "").strip()
            if t in out:
                out[t]["cands"].append((_norm(r.get("name") or r.get("company_name")), host(r.get("website"))))
    # THE OWNER'S NEAR-MATCH RULINGS, on a floor that is on file (never one made up)
    rul = _read(data / RULINGS_FILE)
    for r in (rul.values() if isinstance(rul, dict) else []):
        if not isinstance(r, dict) or r.get("by") != "owner" or r.get("ruling") != "listed":
            continue
        t, cid, line = str(r.get("tag") or ""), str(r.get("company") or ""), r.get("floor_line")
        if t in out and cid and isinstance(line, str) and line:
            out[t]["ruled"][cid] = line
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


def _short(p: str) -> bool:
    """A one-word name too short to read inside a floor line on its own."""
    return len(p.split()) < 2 and len(p.replace(" ", "")) < MIN_PREFIX_LETTERS


def _within(fl: dict, plains: set, h: str, label: str = "") -> bool:
    """A floor line that starts with the company's whole name, or ends "by" it. A short
    one-word name (_short) only where `label`, its own website's name (own_label), is
    the name or the name and the words after it on that line."""
    for p in plains:
        if not p:
            continue
        short = _short(p)
        if short and (len(p) < OWN_LABEL_MIN or not label):
            continue
        for line, lh in fl["lines"]:
            if lh and h and lh != h:
                continue                     # the floor links this line to another site
            if line.startswith(p + " "):
                rest = line[len(p) + 1:].split()
                if rest[0] in ORG_WORDS:
                    continue
                if not short:
                    return True
                if label == p.replace(" ", "") or any(
                        label == (p + "".join(rest[:i])).replace(" ", "") for i in range(1, len(rest) + 1)):
                    return True
            elif line.endswith(" by " + p):
                if not short or label == p.replace(" ", ""):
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
    if _within(fl, {_plain(n) for n in names if n}, h, own_label(c.get("website"))):
        return "named_within"
    for k, ch in fl["cands"]:
        if h and ch == h and k and _named_on(fl, {k}):
            return "candidate"
    # the owner held this floor line against this company and said it is them;
    # it counts only while the floor on file still carries the line as he saw it
    line = (fl.get("ruled") or {}).get(c.get("id"))
    if line and any(raw == line for raw, _k, _p, _h in fl.get("raw") or []):
        return "owner_ruling"
    return None


def near(c: dict, fl: dict, limit: int = 3) -> list:
    """Floor lines a person should hold against a held company (report only, never a
    trace): spelled within NEAR_RATIO of its name, or starting with (or ending "by") a
    name the trace's length rule does not take. [(the floor line, how), ...]"""
    import difflib
    names = [c.get("name")] + list(c.get("also_known_as") or [])
    keys = {k.replace(" ", "") for k in (_norm(n) for n in names if n) if len(k.replace(" ", "")) >= 4}
    plains = {p for p in (_plain(n) for n in names if n) if p}
    out, seen = [], set()
    for raw, k, line, _lh in fl.get("raw") or []:
        if raw in seen:
            continue
        how = None
        for p in plains:
            if line.startswith(p + " ") or line.endswith(" by " + p):
                how = "starts with the name" if line.startswith(p + " ") else "ends by the name"
                break
        if not how and k:
            words = k.split()
            # the whole line, and its first one to three words ("Innovacer Inc")
            heads = {"".join(words[:i]) for i in range(1, min(3, len(words)) + 1)} | {k.replace(" ", "")}
            for key in keys:
                for hd in heads:
                    if abs(len(hd) - len(key)) > 2:
                        continue
                    sm = difflib.SequenceMatcher(None, key, hd)
                    if sm.real_quick_ratio() >= NEAR_RATIO and sm.quick_ratio() >= NEAR_RATIO \
                            and sm.ratio() >= NEAR_RATIO:
                        how = "close spelling"
                        break
                if how:
                    break
        if how:
            seen.add(raw)
            out.append((raw, how))
            if len(out) >= limit:
                break
    return out


def held_why(c: dict, tag: str, floors: dict, oos: set) -> str | None:
    """None when `tag` shows on `c`; else why it is held (a key of WHY)."""
    if tag in oos:
        return "out_of_scope"
    if traces(c, tag, floors):
        return None
    # a tag that only a list read after a refusal would trace is held for that reason
    # (2026-12-25, "comply with cloudflare"), so the pile says which lists to read honestly
    ref = (floors.get(tag) or {}).get("refused")
    if ref and traces(c, tag, {tag: ref}):
        return "refused_floor"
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
    nears = []
    whys: collections.Counter = collections.Counter()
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
            # A TAG CAN BE HELD BOTH WAYS (CoSN 2026: its sponsors were read, its hall was
            # read after a refusal), so the reason is counted per company, not per tag
            whys[why] += 1
            if why == "refused_floor":
                row["refused"] = row.get("refused", 0) + 1
                row["refused_files"] = list(((floors.get(t) or {}).get("refused") or {}).get("files") or [])
            row["count"] += 1
            row["companies"].append(c["id"])
            if why == "not_on_floor":
                for line, how in near(c, floors.get(t) or {}):
                    nears.append({"tag": t, "id": c["id"], "floor_line": line, "how": how})
    for row in by_tag.values():
        # the tag's reason is the one most of its held companies carry
        if row.get("refused", 0) * 2 > row["count"]:
            row["why"], row["says"] = "refused_floor", WHY["refused_floor"]
        elif row.get("refused") and row["why"] == "refused_floor":
            row["why"] = "not_on_floor" if row["floor_files"] else "no_floor"
            row["says"] = WHY[row["why"]]
    rows = sorted(by_tag.values(), key=lambda r: (-r["count"], r["tag"]))
    return {"tag_instances": instances, "companies_tagged": tagged,
            "held": sum(r["count"] for r in rows), "companies_with_a_held_tag": held_cos,
            "held_by_why": dict(whys),
            "box_empties": len(emptied), "box_empties_ids": sorted(emptied), "by_tag": rows,
            "near_matches": nears,
            "near_match_tags": len({(n["tag"], n["id"]) for n in nears})}


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--list", metavar="TAG", help="the company ids held under one tag")
    ap.add_argument("--json", metavar="FILE", help="write the report (ids, counts and the near-match "
                                                    "floor lines, no people's names) to FILE")
    ap.add_argument("--near", action="store_true", help="the held tags whose floor has a near match: "
                                                         "for a person to check against the floor")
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
    print(f"  {rep['near_match_tags']} held tag(s) whose floor has a near match - hand check "
          f"(--near lists them)")
    if a.near:
        for n in rep["near_matches"]:
            print(f"  {n['tag'][:34]:34} {n['id'][:30]:30} {n['how']:22} {n['floor_line'][:70]}")
    if a.json:
        pathlib.Path(a.json).write_text(json.dumps(rep, indent=1) + "\n")
        print(f"  wrote {a.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
