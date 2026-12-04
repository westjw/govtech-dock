#!/usr/bin/env python3
"""The open problems register: what is wrong or unfinished, kept where the owner rules on it.

    python3 scripts/open_problems.py                       # the open problems, as the admin tab shows them
    python3 scripts/open_problems.py --check               # the register's own rules, plus whose subject is gone
    python3 scripts/open_problems.py --add FILE.json       # file one problem or a list of them
    python3 scripts/open_problems.py --resolve ID --by agent:X --why "what fixed it"

WHY THIS EXISTS (owner, 2026-12-03: "add the problems to the admin board for both conferences and
companies (descriptions, boards, competitors, etc)"). A working session finds problems the data cannot
say for itself: a conference row whose date belongs to a sibling event, six conferences whose booth
prices nobody could read, a company on the board twice, a careers page that was read once by hand and
never reached the board. They were reported in chat, where they are read once and lost, while the
desk's twenty-odd queues are computed from the data and have no row for a judgment like that. This file
is that row. It is the same shape as the Blocked sources log: a tracked file the desk shows, that a
person dismisses when it is settled, and that no script re-opens on its own.

WHAT BELONGS HERE: a problem a PERSON has to decide or do, said in a sentence the person can check, with
what to do next and the evidence behind it. A problem that already has a row in a queue (a conference
date that has passed with no next edition is in "Conference dates") does NOT belong here; say where it
is worked in `work_in` instead, and file only what the queue cannot show. A pile (510 companies without
a write-up) is one row with its count and the queue or script that works it, never 510 rows.

WHAT IT IS NOT: a decision file, and never a place a script reads to decide anything. Resolving a row
here changes nothing on the board. Nothing in the repo is allowed to read this file as an instruction.
The repo is PUBLIC, so a row carries no e-mail address, phone number or private person's name; `check`
refuses the first two.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

FILE = ROOT / "data" / "open_problems.json"
AREAS = ("conferences", "companies")
TOPICS = ("dates", "floors", "facts", "descriptions", "boards", "competitors",
          "duplicates", "websites", "process")
KINDS = ("one", "pile")
STATUSES = ("open", "resolved")
REQUIRED = ("id", "area", "topic", "subject", "says", "next", "filed_by", "filed_on", "status")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"\(?\b\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b")


def load(path: pathlib.Path | None = None) -> list:
    """The register as a list of rows. A missing or garbled file is an empty register, never a crash."""
    try:
        rows = json.loads((path or FILE).read_text())
    except (OSError, json.JSONDecodeError):
        return []
    return [r for r in rows if isinstance(r, dict) and r.get("id")] if isinstance(rows, list) else []


def save(rows: list, path: pathlib.Path | None = None) -> None:
    p = path or FILE
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(rows, indent=2, ensure_ascii=True) + "\n")
    tmp.replace(p)


def problems_with(row: dict) -> list[str]:
    """Every rule a row breaks, in words. An empty list is a row the desk can show and a person can act on."""
    bad = []
    for f in REQUIRED:
        if not str(row.get(f) or "").strip():
            bad.append(f"no {f}")
    if row.get("area") not in AREAS:
        bad.append(f"area {row.get('area')!r} is not one of {AREAS}")
    if row.get("topic") not in TOPICS:
        bad.append(f"topic {row.get('topic')!r} is not one of {TOPICS}")
    if row.get("status") not in STATUSES:
        bad.append(f"status {row.get('status')!r} is not one of {STATUSES}")
    if row.get("kind", "one") not in KINDS:
        bad.append(f"kind {row.get('kind')!r} is not one of {KINDS}")
    if row.get("kind") == "pile" and not isinstance(row.get("count"), int):
        bad.append("a pile carries its count as a whole number")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,79}", str(row.get("id") or "")):
        bad.append("the id is lower-case words joined by hyphens")
    for f in ("says", "next"):
        n = len(str(row.get(f) or "").strip())
        if 0 < n < 25:
            bad.append(f"{f} is {n} characters: say it in a sentence a person can check")
        if n > 900:
            bad.append(f"{f} is {n} characters: one problem, said briefly")
    if not str(row.get("filed_by") or "").startswith(("agent:", "owner")):
        bad.append("filed_by names who filed it: owner or agent:<label>")
    for u in row.get("evidence") or []:
        s = str(u)
        if not (s.startswith(("https://", "http://")) or re.match(r"(data|scripts|docs)/[\w./-]+$", s)):
            bad.append(f"evidence {s!r} is neither a page address nor a path in this repo")
    if not isinstance(row.get("subject_ids") or [], list):
        bad.append("subject_ids is a list")
    if row.get("work_in") is not None and not re.fullmatch(r"[a-z]+", str(row.get("work_in"))):
        bad.append("work_in is the key of the desk tab where the problem is worked (the selftest checks it exists)")
    blob = json.dumps(row)
    if _EMAIL.search(blob):
        bad.append("carries an e-mail address: the repo is public")
    if _PHONE.search(blob):
        bad.append("carries a phone number: the repo is public")
    if row.get("status") == "resolved" and not (row.get("resolved_on") and row.get("resolved_by")):
        bad.append("a resolved row says when and by whom")
    return bad


def subjects_gone(row: dict, company_ids: set, supplier_ids: set, conference_tags: set) -> list[str]:
    """The subject ids a row names that no longer exist. A row about something that has been merged away
    or retired is not hidden for it; it is marked, so a person sees the register has gone stale."""
    known = company_ids | supplier_ids if row.get("area") == "companies" else conference_tags
    return [i for i in row.get("subject_ids") or [] if i not in known]


def known_ids() -> tuple[set, set, set]:
    def ids(name, key="id"):
        try:
            d = json.loads((ROOT / "data" / name).read_text())
        except (OSError, json.JSONDecodeError):
            return set()
        return {r.get(key) for r in d if isinstance(r, dict)}
    try:
        confs = json.loads((ROOT / "data" / "conferences.json").read_text())["conferences"]
    except (OSError, json.JSONDecodeError, KeyError):
        confs = []
    tags = {c.get("event_tag") for c in confs if isinstance(c, dict)}
    for c in confs:
        tags.update(c.get("prior_tags") or [])
    return ids("companies.json"), ids("suppliers.json"), tags


def add(rows: list, new: list) -> list:
    have = {r["id"] for r in rows}
    for r in new:
        bad = problems_with(r)
        if bad:
            raise SystemExit(f"refused {r.get('id')!r}: " + "; ".join(bad))
        if r["id"] in have:
            raise SystemExit(f"{r['id']!r} is already in the register (resolve it first, or pick a new id)")
        have.add(r["id"])
        rows.append(r)
    return rows


def resolve(rows: list, pid: str, by: str, why: str) -> list:
    r = next((x for x in rows if x["id"] == pid), None)
    if r is None:
        raise SystemExit(f"{pid!r} is not in the register")
    if not why.strip():
        raise SystemExit("say what fixed it")
    r.update(status="resolved", resolved_on=dt.date.today().isoformat(), resolved_by=by, resolved_why=why.strip())
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--add", metavar="FILE")
    ap.add_argument("--resolve", metavar="ID")
    ap.add_argument("--by", default="")
    ap.add_argument("--why", default="")
    a = ap.parse_args()
    rows = load()
    if a.add:
        new = json.loads(pathlib.Path(a.add).read_text())
        rows = add(rows, new if isinstance(new, list) else [new])
        save(rows)
    elif a.resolve:
        rows = resolve(rows, a.resolve, a.by or "owner", a.why)
        save(rows)
    errors = 0
    if a.check:
        cid, sid, tags = known_ids()
        for r in rows:
            for b in problems_with(r):
                errors += 1
                print(f"  BAD   {r['id']}: {b}")
            gone = subjects_gone(r, cid, sid, tags)
            if gone and r.get("status") == "open":
                print(f"  STALE {r['id']}: subject gone: {gone}")
    openrows = [r for r in rows if r.get("status") == "open"]
    order = lambda r: (AREAS.index(r["area"]) if r.get("area") in AREAS else 9,
                       TOPICS.index(r["topic"]) if r.get("topic") in TOPICS else 99, r.get("filed_on") or "")
    for r in sorted(openrows, key=order):
        print(f"  {r['area']:11} {r['topic']:13} {r['id']:44} {r.get('subject', '')[:50]}")
    print(f"{len(openrows)} open, {len(rows) - len(openrows)} resolved")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
