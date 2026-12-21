#!/usr/bin/env python3
"""The reader between a staged exhibitor floor and intake.

    python3 scripts/read_floor.py brief                   # what needs reading, as a brief
    python3 scripts/read_floor.py brief --out brief.json
    python3 scripts/read_floor.py apply verdicts.json     # look only
    python3 scripts/read_floor.py apply verdicts.json --write

WHY A READER. sweep_exhibitors reads the names off a page; classify_exhibitors
sets `is_govtech` from the name alone and leaves "nothing in the name either
way" as null; conference_intake filed every null as a supplier. So 4,024 names
sat unjudged across 54 floors, and the floors graded `menu` - real sponsors
buried in an association's own navigation (Deloitte and Conduent on NCSEA's
partner page, Granicus and CivicPlus on 3CMA's) - were refused whole. The
owner's ruling, 2026-10-09: Claude reads the floors, a skeptic reads behind,
and a person reads a 5% sample. This script is the deterministic half of that:
it assembles the brief and applies the verdicts. The reading itself is agent
work, and the agent never edits the dataset (CLAUDE.md, "briefs out, proposals
in").

WHAT A VERDICT IS. One of five words per name:
  vendor         sells a technology product to government - worth a research
                 card (is_govtech true; conference_intake makes it a candidate)
  supplier       exhibits to government but is not a product vendor - services,
                 hardware, consulting, a trade body, a university's programme
                 (is_govtech false)
  agency         a government body that BUYS: a city, a county, a state or
                 federal department, a regional council or planning agency, a
                 port, a transit or utility authority, a school district. It
                 stays on the floor and intake files it with not_a_supplier
                 (owner, 2026-10-23: "an agency is none"), so the name is
                 known and nothing is sent to HQ for it. A public body that
                 SELLS to government (a degree programme) is a supplier.
  not_a_company  the association's own navigation, a programme item, a person,
                 a bare domain: it leaves the staged file
  unsure         stays null; intake holds it back rather than filing it
A floor whose every remaining name carries a verdict is graded `read`, which
intake accepts where it refused `menu`. A floor with NOTHING real on it - ACCG's
"good"-graded page was a job board, APPA Public Power's and Animal Care Expo's
were navigation - becomes `found: false` with the reason, the same honest
answer the sweeper gives a page it could not read, so the admin's floor queue
shows a wrong address rather than a swept floor. A supplier row that was filed
off one of these names (no website, same name) leaves with it, through the
journal. The verdicts are kept beside the floor in
data/conference_intake/reads/ so the reading can be read back.

The brief leaves out what is already settled: a name on the board, a name
already queued as a candidate, a supplier a research pass already stamped.
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import hashlib
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
READS = DATA / "conference_intake" / "reads"
sys.path.insert(0, str(ROOT / "scripts"))

import conference_intake as ci                                   # noqa: E402

VERDICTS = ("vendor", "supplier", "agency", "not_a_company", "unsure")
COMPANY_VERDICTS = ("vendor", "supplier", "agency")
# A PERSON'S NAME IS NEVER KEPT (the repository is public; 2026-12-16 break-test of
# the weekly scrub: 34 not_a_company records in reads/ were people - speakers, staff
# - kept by name for ever). A verdict marked `person` is kept in the reads trail as
# a CODE, the digest of its spelling (name_sha), and its reason as this sentence,
# whatever the reader wrote; the sweep's add_new matches a re-read name against the
# same digest, so a dropped person never comes back to be read and billed again.
PERSON_WHY = "a private individual's name (kept as a code, never the name)"
# A NAME A READER TOOK FOR A PERSON'S BUT NOBODY DROPPED FOR GOOD (`unsure` with
# `person`: one reader said so, or not at high confidence, or a hold caught it) still
# LEAVES THE PUBLIC FLOOR, and is kept in the trail as a code beside this sentence. It
# kept its place on the floor, labelled a private individual's, until the round-1
# review of the weekly scrub (2026-12-16): the label marked the name for anyone
# reading the file, and the brief never offered it again. No supplier row is purged
# for it - that waits for a person - and the sweep keeps it off the floor as well.
PERSON_HELD_WHY = ("a reader took it for a private individual's name: held for a person "
                   "(kept as a code, never the name)")
# a floor file is a staged exhibitor list in data/, named by its tag, and nothing else
FLOOR_FILE = re.compile(r"^exhibitors_[A-Za-z0-9_]+\.json$")


def name_sha(name) -> str:
    """The code a name is kept under when it must not be kept itself: the digest of
    its spelling for comparison (conference_intake.norm), so every spelling the
    door treats as one name is one code."""
    return hashlib.sha256(ci.norm(str(name or "")).encode()).hexdigest()[:16]


def record_key(r: dict) -> str:
    """One key for a reads record, named or coded: a later reading of the same name
    replaces an earlier one either way (so a coded record also replaces an earlier
    record that still carried the name)."""
    return str(r.get("name_sha") or name_sha(r.get("name")))


def _person(v: dict) -> bool:
    return v.get("person") is True or str(v.get("person")).strip().lower() in ("true", "yes")


def staged_files() -> list[pathlib.Path]:
    return sorted(pathlib.Path(p) for p in glob.glob(str(DATA / "exhibitors_*.json")))


def settled() -> tuple[set, set, set]:
    """Names that need no reader: on the board, already a candidate, or a
    supplier a research pass has already judged."""
    companies = json.loads((DATA / "companies.json").read_text())
    suppliers = json.loads((DATA / "suppliers.json").read_text())
    cands = json.loads((DATA / "conference_intake" / "govtech_candidates.json").read_text())
    board = {ci.norm(c["name"]) for c in companies}
    board |= {ci.norm(a) for c in companies for a in (c.get("also_known_as") or [])}
    # every name a researched supplier is known by: a merged twin's name lives
    # on as the survivor's alias (merge_supplier_records), and reading it as
    # unjudged put six of them back in front of floor readers
    researched = {ci.norm(n) for s in suppliers
                  if s.get("researched") or s.get("govtech") is not None
                  for n in [s["name"], *(s.get("also_known_as") or [])]}
    queued = {ci.norm(c["name"]) for c in cands if isinstance(c, dict)}
    return board, queued, researched


def brief(files: list[pathlib.Path] | None = None) -> list[dict]:
    board, queued, researched = settled()
    out = []
    for f in files or staged_files():
        d = json.loads(f.read_text())
        if not d.get("found"):
            continue
        for e in d.get("exhibitors") or []:
            k = ci.norm(e.get("name"))
            if not k or k in board or k in queued or k in researched:
                continue
            if e.get("is_govtech") is True or (e.get("read") or {}).get("verdict"):
                continue
            out.append({"file": f.name, "event": d.get("event_tag"),
                        "page": d.get("source_url"), "grade": d.get("quality"),
                        "name": e["name"], "website": e.get("website"),
                        "classifier": e.get("is_govtech"),
                        "classifier_why": e.get("is_govtech_why")})
    return out


def purge_plan(dropped: list[tuple[str, str | None]]) -> tuple[list, list]:
    """(the supplier rows to keep, the rows a purge of `dropped` would remove), read
    only: the purge's own selection, so a caller can count it before anything is
    written (the weekly scrub holds a run's drops when they would purge more than 25)."""
    import supplier_categories as SC
    rows = json.loads((DATA / "suppliers.json").read_text())
    gone: dict[str, set] = {}
    for name, tag in dropped:
        gone.setdefault(ci.norm(name), set()).add(tag)
    def filed_here_alone(r: dict) -> bool:
        tags = set(SC.tags_of(r))
        return bool(tags) and tags <= gone[ci.norm(r["name"])]
    keep, out = [], []
    for r in rows:
        (out if (ci.norm(r["name"]) in gone and not r.get("website") and filed_here_alone(r))
         else keep).append(r)
    return keep, out


def purge_suppliers(dropped: list[tuple[str, str | None]], by: str, why: str) -> tuple[int, str | None]:
    """Remove supplier rows filed off names a reader judged not a company.

    `dropped` is (name, the floor's event tag). Only a row with NO website (a
    supplier with a site is a record somebody checked, whatever its name looks
    like), and only one this floor filed ALONE: every show the row carries is
    this floor's. A reader on one floor judges that floor's name; a row another
    floor filed was judged there. BuyBoard (NSBA, NRPA) and Eastern Kentucky
    University (IAFC FRI) were deleted because a TRB or FDIC reader called the
    name a government body (2026-10-26, undone). Through admin.save_decisions,
    so the journal keeps the before-image and the blast rule sees the count.
    """
    import admin
    keep, out = purge_plan(dropped)
    n = len(out)
    if not n:
        return 0, None
    bad = admin.save_decisions("suppliers.json", keep, "purge-navigation",
                               why=f"{n} confirmed: {why}"[:300], by=by, force=n > 25)
    return n, bad


def apply(verdicts: list[dict], by: str, write: bool, unattended: bool = False) -> dict:
    """Stamp verdicts into the staged files. Returns a report.

    `unattended` (the weekly scrub on GitHub Actions): EVERY not_a_company is kept in
    the public reads trail as a code (name_sha), not only a name marked a person. A
    speaker both readers drop as a programme item without the person flag is still a
    person, the repository has no name detector to catch it, and a dropped name is
    never needed in words: the sweep and this door match records on the code (round-1
    review, 2026-12-16). By hand, a drop that is not a person keeps its name as before.
    """
    by_file: dict[str, dict[str, dict]] = {}
    for i, v in enumerate(verdicts):
        # (a refusal names a person's verdict by its place in the list, never by
        # the name: this line is printed)
        where = f"verdict {i}" + ("" if _person(v) else f" ({v.get('name')!r})")
        if v.get("verdict") not in VERDICTS:
            raise SystemExit(f"{where}: verdict must be one of {VERDICTS}, "
                             f"got {v.get('verdict')!r}")
        if v["verdict"] != "unsure" and len((v.get("why") or "").strip()) < 4:
            raise SystemExit(f"{where}: say why, in a word or more a person can check")
        if _person(v) and v["verdict"] in COMPANY_VERDICTS:
            raise SystemExit(f"{where}: a person's name is never a company: person goes with "
                             f"not_a_company (or unsure, held)")
        by_file.setdefault(v.get("file"), {})[ci.norm(v.get("name"))] = v
    # EVERY FLOOR NAMED EXISTS, ASKED BEFORE ANYTHING IS WRITTEN. A missing one used to
    # raise in the middle of the loop below, after the floors before it were written
    # and their reads kept (break-test of the weekly scrub, 2026-12-16).
    for fname in by_file:
        if not (isinstance(fname, str) and FLOOR_FILE.match(fname) and (DATA / fname).is_file()):
            raise SystemExit(f"{str(fname)[:80]!r} is not a staged floor in {DATA.name}/ "
                             f"(exhibitors_<tag>.json): nothing was written")
    on = dt.date.today().isoformat()
    report = {"files": 0, "vendor": 0, "supplier": 0, "agency": 0, "dropped": 0, "unsure": 0,
              "persons_held": 0, "now_read": [], "dropped_names": [], "not_a_floor": [],
              "suppliers_purged": 0, "purge_refused": None}
    # A NAME THE BOARD ALREADY HOLDS IS JUDGED. The brief leaves it out, so no
    # verdict arrives for it; counting it unread kept 3CMA graded `menu` with
    # Granicus, CivicPlus and Catalis on it, and intake never tagged them.
    board, queued, researched = settled()
    def judged(e: dict) -> bool:
        k = ci.norm(e.get("name"))
        return (bool((e.get("read") or {}).get("verdict")) or e.get("is_govtech") is not None
                or k in board or k in queued or k in researched)
    for fname, verd in sorted(by_file.items()):
        path = DATA / fname
        d = json.loads(path.read_text())
        kept, dropped, unread = [], [], 0
        for e in d.get("exhibitors") or []:
            v = verd.get(ci.norm(e.get("name")))
            if not v:
                if not judged(e):
                    unread += 1
                kept.append(e)
                continue
            if v["verdict"] == "not_a_company":
                dropped.append(e["name"]); report["dropped"] += 1
                continue
            if v["verdict"] == "unsure" and _person(v):
                # OFF THE PUBLIC FLOOR, HELD: kept in the trail below as a code, and
                # never in `dropped`, so no supplier row is purged for it
                report["persons_held"] += 1
                continue
            if v["verdict"] == "unsure":
                # a reading, recorded as one: the name stays null and intake
                # holds it, but the floor is not unread because of it
                e["read"] = {"verdict": "unsure", "why": (v.get("why") or "").strip(), "by": by, "on": on}
                # the name rule's earlier False would file it as a supplier;
                # a reader's "unsure" outranks that and holds the name
                e["is_govtech"] = None
                report["unsure"] += 1
                kept.append(e)
                continue
            e["is_govtech"] = v["verdict"] == "vendor"
            e["is_govtech_why"] = f"reader: {v['why'].strip()}"
            e["read"] = {"verdict": v["verdict"], "why": v["why"].strip(), "by": by, "on": on}
            # A BUYER IS NOT A SUPPLIER (review, 2026-10-28): the APA floors
            # filed 36 cities, counties and state departments as suppliers,
            # because "an agency" was in the supplier verdict's own list.
            if v["verdict"] == "agency":
                e["not_a_supplier"] = f"reader: {v['why'].strip()}"
            else:
                e.pop("not_a_supplier", None)
            report[v["verdict"]] += 1
            kept.append(e)
        d["exhibitors"] = kept
        if dropped:
            d["read_dropped"] = int(d.get("read_dropped") or 0) + len(dropped)
            report["dropped_names"] += [(fname, n) for n in dropped]
            report.setdefault("dropped_tags", []).extend((n, d.get("event_tag")) for n in dropped)
        if dropped and not kept:
            # NOTHING REAL WAS ON IT. Not a swept floor with zero exhibitors -
            # a page that was never an exhibitor list, said the way the
            # sweeper says it, so the queue shows the address is wrong.
            d["found"] = False
            d["why"] = (f"reader: every one of the {d['read_dropped']} names was the "
                        f"site's own text, not an exhibitor; this page is not a floor")
            d.pop("quality", None)
            report["not_a_floor"].append(fname)
        # EVERY NAME LEFT HAS BEEN JUDGED, so the floor is one a reader
        # separated from the chrome around it, whatever the grade rule said
        elif kept and unread == 0 and all(judged(e) for e in kept):
            if d.get("quality") != "read":
                d["quality_was"] = d.get("quality")
                d["quality"] = "read"
                report["now_read"].append(fname)
        report["files"] += 1
        if write:
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n")
            json.loads(tmp.read_text())
            tmp.replace(path)
            READS.mkdir(parents=True, exist_ok=True)
            rec = READS / fname.replace("exhibitors_", "")
            prior = json.loads(rec.read_text()) if rec.exists() else []
            # one record per name, the latest reading winning, so a re-run
            # does not double the trail. Keyed by the name's code, so a person's
            # coded record replaces an earlier one that still carried the name.
            latest = {record_key(r): r for r in prior}
            for v in verd.values():
                r = {**v, "by": by, "on": on}
                if _person(v) or (unattended and v["verdict"] == "not_a_company"):
                    # THE CODE, NEVER THE NAME: the file, the verdict, the day, a hold's
                    # verdict, and a reason this repository wrote
                    r = {k2: r[k2] for k2 in ("file", "event", "verdict", "confidence", "held", "by", "on")
                         if k2 in r}
                    r["name_sha"] = name_sha(v.get("name"))
                    if _person(v):
                        r.update(why=PERSON_HELD_WHY if v["verdict"] == "unsure" else PERSON_WHY, person=True)
                    else:
                        r["why"] = (v.get("why") or "").strip()
                latest[record_key(r)] = r
            rec.write_text(json.dumps(list(latest.values()), indent=1, ensure_ascii=False) + "\n")
    if write and report["dropped_names"]:
        n, bad = purge_suppliers(report.get("dropped_tags") or [], by,
                                 "filed off a floor as an exhibitor; a reader judged "
                                 "the name the site's own text, not a company")
        report["suppliers_purged"], report["purge_refused"] = n, bad
    return report


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("brief")
    b.add_argument("--out")
    b.add_argument("--files", nargs="*")
    a = sub.add_parser("apply")
    a.add_argument("verdicts")
    a.add_argument("--by", default="agent:reader")
    a.add_argument("--write", action="store_true")
    args = ap.parse_args()
    if args.cmd == "brief":
        files = [pathlib.Path(f) for f in args.files] if args.files else None
        rows = brief(files)
        if args.out:
            pathlib.Path(args.out).write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
        print(f"{len(rows)} name(s) to read across "
              f"{len({r['file'] for r in rows})} floor(s)"
              + (f" -> {args.out}" if args.out else ""))
        return 0
    verdicts = json.loads(pathlib.Path(args.verdicts).read_text())
    rep = apply(verdicts, args.by, args.write)
    print(f"{rep['files']} floor(s): {rep['vendor']} vendor, {rep['supplier']} supplier, "
          f"{rep['agency']} agency (filed not_a_supplier), "
          f"{rep['dropped']} not a company (dropped), {rep['unsure']} unsure (held)")
    if rep["now_read"]:
        print(f"  graded `read`: {', '.join(rep['now_read'])}")
    if rep["not_a_floor"]:
        print(f"  not a floor at all (now found: false): {', '.join(rep['not_a_floor'])}")
    if rep["suppliers_purged"] or rep["purge_refused"]:
        print(f"  supplier rows filed off dropped names: {rep['suppliers_purged']} removed"
              + (f"; REFUSED: {rep['purge_refused']}" if rep["purge_refused"] else ""))
    if not args.write:
        print("  looked only. --write to stamp the floors.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
