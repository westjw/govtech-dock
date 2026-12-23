#!/usr/bin/env python3
"""Print a company page's Conferences box as text, off data/board.json.

    python3 scripts/show_conferences_box.py <company id> [<company id> ...]
    python3 scripts/show_conferences_box.py --expect tagged.json

The weekly conference scrub spot-checks two companies it tagged before it
commits (owner, 2026-10-28: the box must show what they went to and are
going to). This is build_site.co_conferences, the static page's own box,
with the markup taken off - one command with no quoting to get wrong.

--expect FILE IS THAT SPOT-CHECK WITH NOBODY LOOKING (the scrub on GitHub
Actions, 2026-12-17). FILE lists what a run tagged, [{"id": company id,
"event": event tag}, ...] (conference_scrub.py writes it to its work folder),
and every one must be in its company's box under the group the catalogue's
own dates say: "Going to" for an edition ahead of the board's day, "Went to"
for one behind it or a tag the catalogue has rolled on (prior_tags), "On now"
for one under way, "Date not announced" for an edition with no date on file.
That group is worked out here from the dates, not read off the box, so a box
that files an edition in the wrong group fails. A tagged event missing from
the box, or from the company's board record, or from the catalogue, exits 1
and the workflow commits nothing the run landed. A company not on the board
yet (one the crawl has not drawn) is said, not failed: it has no page to
carry a box.

A TAG HELD UNTIL A FLOOR LISTS IT (owner, 2026-12-23) is said, not failed: the
board shows a tag only where a floor on file lists the company
(conference_trace), and a held tag is rightly in no box. Held is asked of
conference_trace against companies.json and the floors on file, never read
off the board, so a box that loses a traced tag still fails.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "scripts"))
import build_site as bs                                         # noqa: E402
import conference_trace                                         # noqa: E402

GROUPS = ("On now", "Going to", "Date not announced", "Went to")


def _year(tag) -> int:
    m = re.search(r"(20\d\d)$", str(tag or ""))
    return int(m.group(1)) if m else 0


def expected_group(tag: str, board: dict) -> tuple[str | None, dict | None]:
    """(the group `tag` belongs in, the catalogue row it is drawn from), or (None,
    None) when the board's catalogue does not carry the tag at all. From the row's
    dates against the board's own day; the box's markup is never read here."""
    rows = board.get("conferences") or []
    today = bs._co_now(board)
    row = next((r for r in rows if r.get("tag") == tag), None)
    if row is None:
        row = next((r for r in rows if tag in (r.get("prior_tags") or [])), None)
        return ("Went to", row) if row else (None, None)
    ty = _year(tag)
    span = bs._ics_range(row.get("dates") or "")
    if span is None:
        # NO DATE ON FILE: the edition its floor was read at may still be named by
        # held_dates (of the tag's own year); a tag of a year already over is behind us
        held = bs._ics_range(row.get("held_dates") or "")
        if held and (not ty or held[0].year == ty):
            span = held
        elif ty and ty < today.year:
            return "Went to", row
        else:
            return "Date not announced", row
    first, last = span
    if ty and ty < first.year:
        return "Went to", row                       # the row rolled on; this tag is an edition behind it
    if ty and ty > last.year:
        return "Date not announced", row            # an edition after the dates on file
    if last < today:
        return "Went to", row
    if first > today:
        return "Going to", row
    return "On now", row


def box_groups(o: dict, board: dict) -> dict:
    """{group label: [the /e/ links listed under it]} of the company's box as the
    page draws it (build_site.co_conferences), "more" rows included."""
    box = bs.co_conferences(o, board)
    out: dict = {}
    for m in re.finditer(r'<h3 class="coconf-h">([^<]+)</h3>(.*?)(?=<h3 class="coconf-h">|<p class="note">|$)',
                         box, re.S):
        out.setdefault(m.group(1), []).extend(re.findall(r'href="(/e/[^"]+\.html)"', m.group(2)))
    return out


def _held_asker():
    """held_why(company id, tag): why conference_trace holds that tag on that company
    (a key of conference_trace.WHY), or None when it shows or the company is not on file."""
    def read(name, default):
        try:
            return json.loads((DATA / name).read_text())
        except (OSError, ValueError):
            return default
    by_id = {c.get("id"): c for c in read("companies.json", []) if isinstance(c, dict)}
    cat = (read("conferences.json", {}) or {}).get("conferences") or []
    floors, oos = conference_trace.floors_on_file(DATA), conference_trace.out_of_scope(cat)

    def held_why(cid: str, tag: str):
        c = by_id.get(cid)
        return conference_trace.held_why(c, tag, floors, oos) if c else None
    return held_why


def expect(path: str) -> int:
    """Every event in `path` in its company's box, in the right group. 0 or 1."""
    try:
        wanted = json.loads(pathlib.Path(path).read_text())
    except (OSError, ValueError) as exc:
        print(f"no list of what this run tagged at {path} ({type(exc).__name__}): nothing can be checked")
        return 1
    rows = wanted.get("tagged") if isinstance(wanted, dict) else wanted
    if not isinstance(rows, list) or not all(isinstance(r, dict) and r.get("id") and r.get("event") for r in rows):
        print(f"{path} is not a list of {{id, event}}: nothing can be checked")
        return 1
    board = json.loads((DATA / "board.json").read_text())
    orgs = {o.get("id"): o for o in board.get("organizations") or []}
    held_why = _held_asker()
    bad = ok = held = 0
    for r in rows:
        cid, tag = str(r["id"]), str(r["event"])
        o = orgs.get(cid)
        if o is None:
            print(f"  {cid}: not on the board yet (no page to carry a box): noted, not failed")
            continue
        group, row = expected_group(tag, board)
        if group is None:
            print(f"FAIL {cid}: {tag} was tagged this run and the board's catalogue does not carry it")
            bad += 1
            continue
        why = held_why(cid, tag)
        if why and tag not in (o.get("conferences") or []):
            print(f"  HELD {cid}: {tag} - {conference_trace.WHY.get(why, why)}; held until a floor "
                  f"on file lists it: noted, not failed")
            held += 1
            continue
        if tag not in (o.get("conferences") or []):
            print(f"FAIL {cid}: {tag} was tagged this run and is not on its board record")
            bad += 1
            continue
        link = f"/e/{bs._slugify(row.get('tag'))}.html"
        groups = box_groups(o, board)
        if link not in groups.get(group, []):
            where = [g for g, links in groups.items() if link in links]
            print(f"FAIL {cid}: {tag} belongs under {group!r} by its dates; the box has it under "
                  f"{', '.join(repr(w) for w in where) or 'no group at all'}")
            bad += 1
            continue
        ok += 1
    print(f"Conferences box: {ok} tagged event(s) in the right group"
          + (f", {bad} NOT" if bad else "") + (f", {held} held for tracing" if held else "")
          + f" (of {len(rows)} tagged this run)")
    return 1 if bad else 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("ids", nargs="*", help="company ids whose box to print")
    ap.add_argument("--expect", metavar="FILE",
                    help="check that every event FILE lists ([{id, event}]) is in its company's box, "
                         "in the group its dates say; exit 1 when one is not")
    a = ap.parse_args(argv)
    if a.expect:
        return expect(a.expect)
    if not a.ids:
        print(__doc__.strip().splitlines()[2].strip())
        return 2
    board = json.loads((DATA / "board.json").read_text())
    orgs = {o.get("id"): o for o in board.get("organizations") or []}
    bad = 0
    for cid in a.ids:
        o = orgs.get(cid)
        if not o:
            print(f"{cid}: no such company on the board")
            bad += 1
            continue
        box = bs.co_conferences(o, board)
        text = re.sub(r"\s*\|\s*(\|\s*)+", " | ", re.sub(r"<[^>]+>", " | ", box)).strip(" |")
        print(f"{cid}: {text or '(no Conferences box: no conference tag reaches this company)'}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
