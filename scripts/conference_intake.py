#!/usr/bin/env python3
"""Land a conference exhibitor sweep.

Input: a staged JSON file of exhibitors judged by an agent pass:

  {"conference": "GFOA 2026", "exhibitors": [
      {"name": "OpenGov", "website": "https://opengov.com",
       "is_govtech": true, "vertical": "Finance & ERP",
       "description": "Budgeting and ERP for local government"},
      {"name": "Pitney Bowes", "website": "...", "is_govtech": false,
       "vertical": "Mailing equipment"}]}

The owner's rulings (2026-08-23) drive the three-way split:
  - already on file (companies OR suppliers): extend its exhibited-at note,
    idempotently. Nothing else changes: a sweep never downgrades research.
  - new and NOT govtech: a suppliers.json row, catalogued but unresearched,
    in the exact shape the PWX sweep established.
  - new and govtech: staged to data/conference_intake/govtech_candidates.json
    for the research pass. A tech vendor never enters companies.json from a
    booth list alone: sector, category, ATS and description need research,
    and validate() would refuse a hollow row anyway - correctly.

  python scripts/conference_intake.py staged/gfoa.json [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
STAGE = DATA / "conference_intake"

SUFFIX = re.compile(r"\b(inc|llc|corp(oration)?|co|company|ltd|lp|group|"
                    r"holdings?|international|intl|usa?)\b\.?", re.I)


sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import admin                                            # noqa: E402
import privacy                                          # noqa: E402
import sweep_exhibitors as sweep                        # noqa: E402

def norm(name: str) -> str:
    # parentheticals go the way kebab() sends them, or "SoundThinking
    # (ShotSpotter)" dedupes differently than it ids and lands twice
    s = re.sub(r"\([^)]*\)", " ", (name or "").lower())
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = SUFFIX.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def kebab(name: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", name.lower())).strip("-")


def add_event(desc: str | None, event: str) -> str:
    """'... - exhibited at PWX 2026' -> '... - exhibited at PWX 2026, X'."""
    desc = desc or ""
    m = re.search(r"exhibited at ([^;.\n]+)", desc)
    if not m:
        return (desc + (" - " if desc else "") + f"exhibited at {event}").strip()
    events = [e.strip() for e in m.group(1).split(",")]
    if event in events:
        return desc
    return desc.replace(m.group(1), m.group(1) + ", " + event)


def add_source_tag(source: str | None, event: str) -> str:
    """The event tag on `source`, which is the field the public tab counts.

    `source` is a semicolon-joined list of tags, sometimes behind a prefix
    ("conference sweep: GFOA 2026"). build_board._event_tags() takes
    src.split(":")[-1].split(";"), so the prefix survives on the first tag
    and everything after a semicolon is read. Appending with "; " keeps that
    true and keeps the prefix meaningful.

    Idempotent by tag, because a re-run of the same floor must not lengthen
    the string.
    """
    src = (source or "").strip()
    if not src:
        return f"conference sweep: {event}"
    tail = src.split(":")[-1]
    if event in [t.strip() for t in tail.split(";")]:
        return src
    return f"{src}; {event}"


# the reader's verdicts that say a floor line is NOT a govtech vendor's
NOT_A_VENDOR = ("supplier", "agency")


def _host(url) -> str:
    h = (urllib.parse.urlsplit(str(url or "").strip()).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def read_as_another(kind: str, row: dict, ex: dict) -> bool:
    """Whether a reader read this floor line and said it is not the board
    company whose name it matches.

    A NAME MATCH IS NOT THE READER'S WORD. A hit tags the record on file by
    name or alias alone, whatever was said of the line. NAYS 2026 lists
    "Matterhorn", whose logo links to the association's own insurance page; the
    reader filed it `supplier`, "not the board's Court Innovations Matterhorn
    (court ODR); insurer" (2026-12-16) - and the tag went onto that company
    anyway, then onto Catalis when the two were merged and it took the alias
    "Matterhorn (Court Innovations)", which norm() reads as "matterhorn". Every
    company on the board is a govtech vendor, so a reader's `supplier` or
    `agency` on the line says it is someone else of that name. Measured over
    every floor on file on 2026-12-24: 1,906 lines name a board company, and
    this was the only one a reader had called anything but a vendor.

    Only where the line does not link the company's own website: a floor that
    links their site is them, whatever the reader made of the name."""
    if kind != "company" or (ex.get("read") or {}).get("verdict") not in NOT_A_VENDOR:
        return False
    theirs = _host(row.get("website"))
    return not (theirs and _host(ex.get("website")) == theirs)


def issued_tags() -> set:
    """Every event tag the catalog has ever issued, current and prior."""
    confs = json.loads((DATA / "conferences.json").read_text())["conferences"]
    out = {c["event_tag"] for c in confs if c.get("event_tag")}
    for c in confs:
        out.update(c.get("prior_tags") or [])
    return out


def resolve_tag(staged: dict, override: str | None) -> tuple[str | None, str | None]:
    """The string that lands in descriptions, or why it must not.

    THE TAG, NEVER THE NAME. This used to fall back to staged["conference"] -
    "AWWA ACE", "3CMA", "AIRA National Meeting (American Immunization
    Registry Association)" - and on 2026-09-02 wrote those into 988
    descriptions. A tag is "<name> <year>", assigned in conferences.json so
    acronyms cannot collide, and selftest refuses any description carrying a
    tag the catalog never issued. So the catalog is asked here, before the
    write, and a staged file with no issued tag is refused rather than
    guessed at.
    """
    tag = (override or staged.get("event_tag") or "").strip()
    if not tag:
        return None, ("the staged file carries no event_tag and none was given; "
                      "conferences.json assigns them")
    if tag not in issued_tags():
        return None, (f"{tag!r} is not a tag conferences.json ever issued - a "
                      f"description carrying it would fail selftest")
    return tag, None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--event-tag",
                    help="the string that lands in descriptions ('GFOA 2026'). "
                         "Comes from conferences.json, because acronyms collide: "
                         "three associations are called APPA and a bare "
                         "'APPA 2026' cannot be read six months later. Overrides "
                         "whatever the staged file called itself.")
    ap.add_argument("--allow-unread", action="store_true",
                    help="file names nobody has judged as suppliers anyway. The "
                         "default holds them back: a name the classifier could "
                         "not read is a question for read_floor.py, not a "
                         "supplier record")
    ap.add_argument("--default-sector", default="General Gov",
                    help="sector for suppliers the classifier left unplaced; "
                         "set from the conference's buyer block, so a courts "
                         "vendor's stenography firm files under Courts & "
                         "Justice rather than the generic bucket")
    ap.add_argument("--no-hq-export", action="store_true",
                    help="leave the supplier export as it is (a batch of "
                         "floors can run supplier_refresh.py once at the end)")
    # FOR THE WEEKLY SCRUB ON GITHUB ACTIONS (2026-12-16), which runs with nobody
    # watching. The name rule's False files a name as a supplier with no reader
    # ever having seen it (break-test 10: 4 such names sat on 3 floors intake would
    # take), and a run the cap stopped half-way leaves names like that on floors it
    # touched. So the scrub files a NEW SUPPLIER only on a reader's verdict. The
    # name rule's True still lists a research candidate: read_floor's brief never
    # offers such a name to a reader, so holding it too ended the floors' feed of
    # candidates (99 on file came that way), and a candidate is only a research
    # queue whose card lands through its own two-reader gate (round-1 review).
    ap.add_argument("--only-read", action="store_true",
                    help="file a NEW supplier only when a reader gave the name a verdict "
                         "(vendor, supplier or agency); hold every other new name the name "
                         "rule did not call govtech. A name the rule called govtech is still "
                         "listed as a research candidate, and a name already on file is "
                         "tagged as before. Outranks --allow-unread")
    # AND ONLY THIS RUN'S (whole-scrub review, 2026-12-17). The scrub runs intake on each
    # floor its door touched, and intake filed EVERY name on it that carries a verdict:
    # older hand verdicts never filed among them (NASWA 2026: "Hilton Honors Military
    # Program", a hotel's loyalty scheme read "vendor" in an earlier hand session and
    # left unfiled, would be filed as a supplier the first Sunday a reader judged any
    # other NASWA name).
    ap.add_argument("--only-names", metavar="FILE",
                    help="a JSON list of names (as norm() reads them): file a NEW supplier row only "
                         "for these, the names a reader judged THIS run; an older verdict's name is "
                         "held and counted (older_verdict). A name already on file is tagged as before")
    ap.add_argument("--report-json", metavar="FILE",
                    help="write the counts, and the ids of the records tagged, to FILE "
                         "(no names): what a caller reads instead of parsing the lines below")
    ap.add_argument("--quiet", action="store_true",
                    help="print counts only, never a name: the output may reach a public log")
    a = ap.parse_args()

    staged = json.loads(pathlib.Path(a.file).read_text())
    only_names = None
    if a.only_names:
        got = json.loads(pathlib.Path(a.only_names).read_text())
        if not isinstance(got, list):
            raise SystemExit(f"--only-names {a.only_names}: not a JSON list")
        only_names = {norm(x) for x in got if isinstance(x, str)}
    # THE LAST GATE BEFORE THE BOARD. sweep_exhibitors grades a capture `menu`
    # when its names read as the association's own navigation rather than a
    # floor. Twenty files on disk are one, holding site sections, "EXPO HALL
    # HOURS", a hotel, and in ACCG's case a county job board - and this is the
    # command that would turn them into suppliers and research candidates.
    # Refused here as well as in the classifier, because a person running this
    # by hand on one file skips the classifier entirely.
    # `doubtful` IS REFUSED TOO. It means "this reads as the association's own
    # pages" - the same finding as `menu`, reached by a different branch - and
    # nothing enforced it. Measured on the seven floors swept 2026-09-11: five
    # captured 233 names between them, every one graded doubtful by the old
    # rule and menu by the new one, and every one was navigation. NACE gave
    # their office address, Animal Care Expo gave "Cats", IMLA gave a staff
    # member, and SNA ANC gave a LOGIN PAGE - "Apple Safari", "Forgot
    # Password". A grade that says "probably not a floor" and is then ignored
    # by the only command that writes is not a grade.
    if staged.get("quality") in ("menu", "doubtful"):
        print(f"refusing {a.file}: this capture is graded "
              f"`{staged.get('quality')}` - it reads as "
              f"the association's own pages rather than an exhibitor floor. "
              f"Re-sweep it from a real directory url first.", file=sys.stderr)
        return 1
    # A PAGE THE SWEEP COULD NOT READ, OR A READER FOUND WAS NEVER A FLOOR,
    # has `found: false` and a `why`. Nothing checked it here, so a refusal
    # could be filed as an empty floor.
    if staged.get("found") is False:
        print(f"refusing {a.file}: not an exhibitor list - "
              f"{staged.get('why') or 'the sweep found nothing'}", file=sys.stderr)
        return 1
    # A ROW NEVER SWEPT FILES NOBODY (owner, 2026-09-09): out of scope, or
    # listed and not swept. Asked here too, because a file staged by hand
    # skips the sweep's own refusal (2026-10-26: TechConnect 2027).
    # The tag as resolve_tag reads it: "TechConnect 2027 " is TechConnect 2027.
    tag = (a.event_tag or staged.get("event_tag") or "").strip()
    rows = json.loads((DATA / "conferences.json").read_text()).get("conferences", [])
    if any(sweep.never_swept(r) and tag and (r.get("event_tag") == tag or tag in (r.get("prior_tags") or []))
           for r in rows):
        print(f"refusing {a.file}: {tag} is a non-SLED event, or one listed and never swept - "
              f"its floor files nobody (owner's ruling, 2026-09-09)", file=sys.stderr)
        return 1
    event, why = resolve_tag(staged, a.event_tag)
    if why:
        print(f"refused: {why}", file=sys.stderr)
        return 1
    # THROUGH admin, so the write below is journalled. This script was one of
    # the seven that wrote companies.json directly; the day it extended 196
    # descriptions with "GFOA 2026", every one of those records disagreed
    # with the journal's last after-image and nothing could say which was
    # right. read_companies() keeps the before-image save_companies needs.
    companies = admin.read_companies()
    suppliers = json.loads((DATA / "suppliers.json").read_text())
    valid_sectors = {s["name"] for s in
                     json.loads((DATA / "schema.json").read_text())["sectors"]}
    if a.default_sector not in valid_sectors:
        raise SystemExit(f"unknown --default-sector {a.default_sector!r}")

    by_name: dict[str, tuple[str, dict]] = {}
    for kind, rows in (("company", companies), ("supplier", suppliers)):
        for r in rows:
            by_name[norm(r["name"])] = (kind, r)
            for aka in r.get("also_known_as", []) or []:
                by_name[norm(aka)] = (kind, r)

    tagged = new_suppliers = 0
    marked: list[str] = []
    disputed: list[str] = []
    candidates = []
    unread: list[str] = []
    no_verdict: list[str] = []
    older_verdict: list[str] = []
    contact: list[str] = []
    another: list[str] = []
    tagged_ids: list[dict] = []
    seen_in_file: set[str] = set()
    for ex in staged["exhibitors"]:
        key = norm(ex["name"])
        if not key or key in seen_in_file:
            continue
        seen_in_file.add(key)
        hit = by_name.get(key)
        # NOBODY HAS JUDGED THIS NAME. The classifier left `is_govtech` null
        # ("nothing in the name either way") and this filed every such name
        # as a supplier - 4,023 of them by 2026-10-09, menu items among them.
        # Held back for read_floor.py unless the caller says otherwise.
        if not hit and ex.get("is_govtech") is None and (a.only_read or not a.allow_unread):
            unread.append(ex["name"])
            continue
        # NO READER'S VERDICT, ONLY THE NAME RULE'S (--only-read): held the same way,
        # unless the rule called it govtech - a candidate, below, files no supplier row
        if not hit and a.only_read and ex.get("is_govtech") is not True \
                and (ex.get("read") or {}).get("verdict") not in ("vendor", "supplier", "agency"):
            no_verdict.append(ex["name"])
            continue
        # A VERDICT FROM ANOTHER RUN (--only-names): held, counted, never filed here. A name
        # the name rule called govtech is a research candidate, as before (no reader's verdict
        # files it)
        if not hit and only_names is not None and key not in only_names and not ex.get("is_govtech"):
            older_verdict.append(ex["name"])
            continue
        # A NAME THAT CARRIES AN ADDRESS OR A PHONE NUMBER is no supplier's (whole-scrub
        # review): never filed, whatever was said of it
        if not hit and privacy.contact_in(ex["name"]):
            contact.append(ex["name"])
            continue
        if hit:
            kind, row = hit
            # THE READER SAID THIS LINE IS SOMEONE ELSE (read_as_another): the
            # company on file is not tagged, and a person is told
            if read_as_another(kind, row, ex):
                another.append(ex["name"])
                continue
            tagged_ids.append({"kind": kind, "id": row.get("id")})
            # A READER'S `agency` REACHES A SUPPLIER ALREADY ON FILE (blind
            # review, 2026-10-28): only a new row carried it, so a transit
            # authority filed off an earlier floor stayed a supplier, bound for
            # HQ, while read_floor reported it "filed not_a_supplier". A
            # reader's `supplier` on a row a reader marked an agency is a
            # disagreement for a person, never settled by which floor ran last.
            if kind == "supplier" and ex.get("not_a_supplier") and not row.get("not_a_supplier"):
                row["not_a_supplier"] = ex["not_a_supplier"]
                marked.append(row["name"])
            elif (kind == "supplier" and str(row.get("not_a_supplier") or "").startswith("reader:")
                  and (ex.get("read") or {}).get("verdict") == "supplier"):
                disputed.append(row["name"])
            row["description"] = add_event(row.get("description"), event)
            # AND THE FIELD THE SITE ACTUALLY COUNTS.
            #
            # build_board._event_tags() reads `source`; this wrote only the
            # description. So a company already on the board that turned up on
            # a new floor gained an "exhibited at" note the Conferences tab
            # could not see, and the event rendered "not mined yet" - under a
            # sentence that says an empty count "is a fact about us, not about
            # the conference". Sixteen events said that untruthfully, NLC City
            # Summit 2026 while holding 41 exhibitors.
            row["source"] = add_source_tag(row.get("source"), event)
            tagged += 1
        elif ex.get("is_govtech"):
            candidates.append({"name": ex["name"], "website": ex.get("website"),
                               "vertical": ex.get("vertical"),
                               "description": ex.get("description"),
                               "source_event": event})
        else:
            suppliers.append({
                "id": kebab(ex["name"]), "name": ex["name"],
                "website": ex.get("website"), "location": None,
                "year_founded": None,
                "sector": (ex.get("sector")
                           if ex.get("sector") in valid_sectors
                           else a.default_sector),
                "category": "Suppliers & Services",
                "description": add_event(ex.get("vertical")
                                         or ex.get("description"), event),
                "ats": {"type": "unknown", "ref": None},
                "hiring": {"status": "Unknown", "note": "not researched",
                           "roles": [], "checked": None},
                # A GOVERNMENT BODY THAT BUYS (read_floor's `agency`) is filed
                # so its name is known, and marked so the export never sends
                # it to HQ as a supplier (owner, 2026-10-23).
                **({"not_a_supplier": ex["not_a_supplier"]} if ex.get("not_a_supplier") else {}),
            })
            new_suppliers += 1

    print(f"{event}: {len(staged['exhibitors'])} staged -> {tagged} already on "
          f"file (note extended), {new_suppliers} new suppliers, "
          f"{len(candidates)} govtech candidates for research"
          + (f", {len(unread)} unread (held back)" if unread else "")
          + (f", {len(no_verdict)} with no reader's verdict (held back)" if no_verdict else "")
          + (f", {len(older_verdict)} read in another run (held back)" if older_verdict else "")
          + (f", {len(contact)} carrying an address or a phone number (never filed)" if contact else "")
          + (f", {len(another)} a reader called someone other than the company of that name "
             f"on the board (not tagged)" if another else ""))
    # NAMES ONLY WHEN SOMEBODY IS READING THIS: --quiet prints the counts above and
    # nothing else, since an unread floor name can be a person's (IMLA's gave a
    # staff member) and the scrub's output may reach a public log
    if marked:
        print(f"  {len(marked)} supplier(s) on file a reader called a government body that buys, "
              f"now not_a_supplier" + ("" if a.quiet else f": {', '.join(marked[:8])}"))
    if disputed:
        print(f"  {len(disputed)} name(s) a reader calls a supplier that an earlier reader called an "
              f"agency - left not_a_supplier, for a person" + ("" if a.quiet else f": {', '.join(disputed[:8])}"))
    if another and not a.quiet:
        print(f"  not tagged, for a person: a reader called {', '.join(another[:8])} a supplier or an "
              f"agency, and a company on the board answers to that name")
    if unread and not a.quiet:
        print(f"  unread, not filed: {', '.join(unread[:8])}"
              + (f" and {len(unread) - 8} more" if len(unread) > 8 else ""))
        print(f"  read them first: python3 scripts/read_floor.py brief --files {a.file}")
    if a.report_json:
        pathlib.Path(a.report_json).write_text(json.dumps({
            "event": event, "dry_run": bool(a.dry_run), "staged": len(staged["exhibitors"]),
            "tagged": tagged, "new_suppliers": new_suppliers, "candidates": len(candidates),
            "unread": len(unread), "no_verdict": len(no_verdict), "older_verdict": len(older_verdict),
            "contact": len(contact), "read_as_another": len(another), "marked": len(marked),
            "disputed": len(disputed), "tagged_ids": tagged_ids}, indent=1) + "\n")
    if a.dry_run:
        return 0

    err = admin.validate(companies)
    if err:
        print(f"refused: {err}", file=sys.stderr)
        return 1
    # THE JOURNALLED WRITE FIRST. suppliers.json is written bare, so when the
    # journal refused the companies write the suppliers were already on disk
    # with no way back. force: the counts were printed above, which is what
    # journal.BLAST asks for before a write touching more than 25 records. A
    # dry run is the person looking; the run without it is the person saying go.
    bad = admin.save_companies(
        companies, "conference-intake",
        f"{event}: {tagged} on file tagged, {new_suppliers} suppliers filed",
        by="agent:conference-intake", force=True)
    if bad:
        print(f"refused: {bad}", file=sys.stderr)
        return 1
    admin.write_atomic("suppliers.json", suppliers)
    STAGE.mkdir(exist_ok=True)
    cand_path = STAGE / "govtech_candidates.json"
    existing = json.loads(cand_path.read_text()) if cand_path.exists() else []
    have = {norm(c["name"]) for c in existing}
    for c in candidates:
        if norm(c["name"]) not in have:
            existing.append(c)
    cand_path.write_text(json.dumps(existing, indent=1, ensure_ascii=False))
    print(f"candidates on file: {len(existing)}")
    # THE SUPPLIER EXPORT FOLLOWS THE INTAKE (owner, 2026-10-22: "have the
    # supplier export rebuild after each intake, so it stops going stale").
    # It sat 1,248 rows wrong for two weeks, then 511 behind three days after
    # a rebuild, because every floor filed suppliers and nothing followed.
    # The intake has already landed: a failed rebuild is reported, never
    # turned into a failed intake.
    # Only for the real files: a test that points DATA at a sandbox must not
    # start a crawl and rebuild the real export.
    import supplier_refresh
    if not a.no_hq_export and DATA == supplier_refresh.DATA:
        try:
            failed = supplier_refresh.main(["--write"])
        except Exception as exc:                            # noqa: BLE001
            failed = f"{type(exc).__name__}: {exc}"
        if failed:
            print(f"the supplier export was NOT rebuilt ({failed}); run "
                  "python3 scripts/supplier_refresh.py --write", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys_exit = main()
    raise SystemExit(sys_exit)
