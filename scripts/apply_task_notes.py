#!/usr/bin/env python3
"""Apply what a person recorded while working the capture list.

    python3 scripts/apply_task_notes.py             # say what would change
    python3 scripts/apply_task_notes.py --write     # change it

THE DIVISION OF LABOUR, and it is the same one the web admin already runs on.
The capture extension APPENDS AN OPINION to data/task_notes.json through an
open endpoint; this applies it to companies.json in Python, behind validate(),
through save_companies so it is journalled and undoable.

That split is what lets `task-note` live in OPEN_ACTIONS at all. The line those
actions draw is not "no writes" - capture writes manual.json and submit writes
submissions.json - it is that an open action may write to a STAGING file and
never to the map. A bug in an extension can then mis-record a note and cannot
corrupt the dataset.

FIVE KINDS, because the useful answer on a company's website is often not
"here are their jobs":

  board      the address of a board a fetcher can read. Not stored as typed -
             find_ats reads the page and says which ATS is behind it, the same
             routine the admin's verify button uses. A note that names a page
             with no ATS behind it becomes `html`, which is honest: that is a
             page we can scan and not a board we can enumerate.
  founded    a founding year.
  website    a website, for the 40 companies that have none on file.
  posts-at   where they advertise when we cannot read a board - LinkedIn, a
             mailing list. Recorded and LINKED, never counted, because `ats`
             means monitored and filing LinkedIn there would make refresh try,
             fail, and record a zero.
  nothing    a person looked and there was nothing to find. The most easily
             lost finding of the five and the reason the queue keeps
             re-offering companies somebody already checked, so it is stored
             as a fact rather than dropped.

EVERY NOTE IS VALIDATED AFTER IT IS APPLIED AND ROLLED BACK IF IT BREAKS
ANYTHING. A note that cannot land stays pending and says why, rather than being
silently discarded - the person who wrote it is not here to be asked again.

NOTHING READ OFF A SITE THAT REFUSED THE CRAWLER IS APPLIED (2026-12-26, the
owner's "comply with cloudflare"). The endpoint takes no note from a refused
site (admin.act_task_note), and the records change between a note's staging
and its applying, so every note - a "nothing here" and its manual check too -
is asked again here before anything is read or written (held_back): the page
it was taken on, the address it records, the board that address names, and
the company with its own addresses. A note held back stays pending, with why.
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

import add_company                                      # noqa: E402
import admin                                            # noqa: E402
import ats                                              # noqa: E402
import coverage                                         # noqa: E402
import page_belt                                        # noqa: E402
import posts_at                                         # noqa: E402

# (read and written in admin.DATA, resolved at call time, so a sandboxed test
# reads and writes its sandbox and never the real file, 2026-12-26)
NOTES = "task_notes.json"


def pending() -> list:
    try:
        return [n for n in json.loads((admin.DATA / NOTES).read_text())
                if not n.get("applied")]
    except Exception:                                   # noqa: BLE001
        return []


def _where(value: str) -> tuple[str, str | None, str]:
    """Read a posts-at note into posts_at's own vocabulary (posts_at.from_note,
    the reader admin.act_task_note stages a note by too)."""
    return posts_at.from_note(value)


def held_back(note: dict, c: dict, held) -> str:
    """Why this note is not applied, or "": it names no web page it was
    taken on, so it cannot be checked; or admin.desk_refusal's reason
    (`held`, an admin._DeskRefusals over the companies `c` is one of) for
    that page, the note's value, the board that value names, and the
    company with its own addresses - the endpoint's own questions, asked
    again; or a website or board note's value is not an http or https
    address, so it cannot be checked.

    EVERY VALUE IS ASKED (review round 11, "comply with cloudflare"): the
    value was asked only where it began http:// or https://, so a website
    or board value staged some other way - by hand, or before the endpoint's
    shape checks - such as "https:/acme.com/" or "ht\\ttps://acme.com/" was
    applied unasked. Every value, an empty one, posts-at's two place words
    and a "nothing here" note's free text (below) aside, is now handed to
    `held`, whose reading of an address
    (admin._desk_reading, as a browser reads one) decides: an address it
    reads at a refused host is held for that, and one written so a browser
    could open another host than it names is held as not written plainly.
    A founded note's value, its year, is asked too. Then a website or board
    note whose value does not begin http:// or https:// (in any case) is
    held, as a value that cannot be checked.

    A "NOTHING HERE" NOTE'S TEXT IS ASKED ONLY WHERE IT IS AN ADDRESS
    (2026-12-27, review round 11's verifier): its value is a person's free
    text, which apply_one never writes, and handed to the address reading
    whatever it said, a note such as "no careers page \u2014 checked the
    footer", "100% sure: no jobs page" or one with a letter outside ASCII
    was held as an address not written plainly and never applied. So a
    nothing note's value is asked only where it reads as an address
    (admin._reads_as_address: read as a browser reads it, it begins http:
    or https: in any case, or two slashes; or a form the desk asks of it
    has a host name for its refusal key, as "acme.com" and "acme.com/careers
    was empty" have) - such a value at a refused host is still held - and
    every website, board and founded value is asked as above.

    AND EVERY HOST ITS WORDS NAME (2026-12-27, review round 12's open
    question; R4: a refused board is unread, never zero): free text that
    begins with a host and goes on in words ("www.acme.com answers HTTP
    403") has no host for its refusal key, so round 12 applied it unasked.
    A nothing note's value is now asked of admin.nothing_note_addresses:
    the value where it reads as an address, and every address and host
    name its words name (admin.desk_source_addresses). Free words that name
    no host are still applied; the endpoint asks the same."""
    saw = str(note.get("saw") or "").strip()
    if not (re.match(r"https?://", saw, re.I) and ats.refusal_key(saw)):
        return ("it names no web page it was taken on, so it cannot be checked against the sites "
                "that refused the crawler")
    kind = note.get("kind")
    value = str(note.get("value") or "").strip()
    address = bool(re.match(r"https?://", value, re.I))
    if kind == "posts-at" and not address:
        # (the endpoint's word rule, asked again of a note staged before it:
        # a word is applied only when it IS one of the two places that take no
        # link, nothing beside it - so no address rides in as note text)
        where, url, words = posts_at.from_note(value)
        if posts_at.check(where, url) or words:
            return (f"its value is neither an address nor one of the two places taken without a link "
                    f"({posts_at.label('email')}, {posts_at.label('recruiter')})")
    # (past the word rule, a posts-at value that is no address is one of the two words; a nothing
    # note's value is free text, asked of the addresses and host names it names)
    if kind == "nothing":
        asked = admin.nothing_note_addresses(value)
    else:
        asked = [value] if value and (address or kind != "posts-at") else []
    why = held.why(c.get("id"), [saw] + asked,
                   page_belt._block_from_url(value) if kind == "board" else None, own=True)
    if why:
        return f"{admin.desk_skipped(why)}: {why}"
    if kind in ("website", "board") and not address:
        return ("its value is not an http or https address, so it cannot be checked against the sites "
                "that refused the crawler")
    return ""


def apply_one(note: dict, c: dict, held=None) -> tuple[bool, str]:
    """Put one note onto one company record. Returns (changed, what happened).

    ASKED AGAIN FIRST, EVERY KIND (2026-12-26, "comply with cloudflare"):
    held_back, before anything is read or written; a note it names a reason
    for is not applied (False, "not applied: ..."), and main leaves it
    pending. `held`: the run's admin._DeskRefusals (main keeps one for every
    note); without one, the records on file are read here."""
    held = admin._DeskRefusals() if held is None else held
    why = held_back(note, c, held)
    if why:
        return False, f"not applied: {why}"
    kind, value = note.get("kind"), note.get("value")
    was_ats = c.get("ats") or {}

    if kind == "board":
        # READ THE PAGE, do not trust the address. A person pastes what they
        # are looking at; which ATS is behind it is a question only a fetch
        # answers, and the same one the admin's verify button asks.
        try:
            block, why, notes = add_company.find_ats(value)
        except Exception as exc:                        # noqa: BLE001
            return False, f"could not read that page: {type(exc).__name__}"
        if not block:
            # NOT FILED AS html. find_ats returns nothing when it could not
            # read the page OR found no careers page on it, and neither is a
            # board. Writing the address as an html scan here would make the
            # public card link a page nobody could read - the note stays
            # pending with the reason, for a person.
            return False, f"no board found behind that address ({'; '.join(notes)[:60]})"
        # (the board or careers page the page names, before it is wired - as
        # Add board asks it, page_belt.act_board)
        if block.get("type") not in (None, "unknown"):
            ref = block.get("ref")
            said = held.why(None, [ref] if isinstance(ref, str) and ref.startswith("http") else [], block)
            if said:
                return False, f"not applied: {admin.desk_skipped(said)}: the board that page names: {said}"
        if (block.get("type") == "html"
                and was_ats.get("type") in coverage.STRUCTURED):
            return False, (f"would replace a {was_ats.get('type')} board with a "
                           f"page scan - rule that in the admin, not from a note")
        c["ats"] = block
        was = f"{was_ats.get('type')}/{was_ats.get('ref')}" if was_ats.get("type") not in (None, "unknown") else "nothing"
        return True, f"{was} -> {block.get('type')}/{block.get('ref')}"

    if kind == "founded":
        # AN INTEGER, like every other year on the map. str(value) here once
        # passed validate() and then failed selftest on the next run.
        this_year = dt.date.today().year
        try:
            year = int(str(value).strip())
        except ValueError:
            return False, f"{value!r} is not a year"
        if not (1800 <= year <= this_year):
            return False, f"{year} is not a plausible founding year (1800-{this_year})"
        was = c.get("year_founded")
        c["year_founded"] = year
        return True, f"{was or 'unknown'} -> {year}"

    if kind == "website":
        was = c.get("website")
        c["website"] = value
        return True, f"{was or 'none'} -> {value}"

    if kind == "posts-at":
        # ITS OWN FIELD, NOT `ats`. `ats` means monitored; filing LinkedIn
        # there would make refresh try, fail, and record a zero. The card says
        # "they post here and we are not counting it" - and the record is
        # built by posts_at, whose check() refuses the shapes that mislead a
        # reader: a LinkedIn brochure instead of the jobs page, a "parent"
        # with no name, a link that is really some other service.
        where, url, free = _where(value)
        bad = posts_at.check(where, url)
        if bad:
            return False, bad
        c["posts_at"] = posts_at.build(where, url, by="capture-extension", note=free)
        return True, f"posts at {posts_at.label(where)}"

    if kind == "nothing":
        # A person looked and found nothing. Recorded on the record itself so
        # the fact is not lost - AND as a manual check, which is what the
        # worklist actually reads. _checked_recently hides a checked company
        # for manual.STALE_DAYS and then offers it again, because jobs change;
        # the note alone hid nothing, and the queue re-offered every company
        # somebody had already stood on.
        note_txt = "checked by hand, nothing to enumerate here"
        c["ats_note"] = note_txt
        note["_check"] = {"checked_on": str(note.get("at") or "")[:10]
                          or dt.date.today().isoformat(),
                          "by": "task-note", "found": False,
                          "source": note.get("saw")}
        return True, note_txt

    return False, f"unknown kind {kind!r}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()

    # BY ITS PLACE IN THE FILE (2026-12-26): a landed note is marked by its
    # index in the list read here, never by (company, kind, at) - two notes for
    # one company and kind saved in the same second, one landing and one held
    # back because its site refused the crawler, were both marked applied, and
    # the held one dropped without a word. Each note's words are kept as read,
    # so a file that changed under this run marks only the note that is still
    # where it was (_mark).
    try:
        rows = json.loads((admin.DATA / NOTES).read_text())
    except Exception:                                   # noqa: BLE001
        rows = []
    todo = [(i, n) for i, n in enumerate(rows if isinstance(rows, list) else [])
            if isinstance(n, dict) and not n.get("applied")]
    if not todo:
        print("no task notes waiting")
        return 0
    as_read = {i: _words(n) for i, n in todo}

    companies = admin.read_companies()
    by_id = {c["id"]: c for c in companies}
    held = admin._DeskRefusals(companies, admin.read("board.json", {}))
    done, failed = [], []
    landed = []         # (the notes themselves that applied: what is marked, and whose checks are written)

    for i, note in todo:
        cid = note.get("company_id")
        c = by_id.get(cid)
        if c is None:
            failed.append((cid, note.get("kind"),
                           "no such company - merged away since the note"))
            continue
        before = json.loads(json.dumps(c))
        ok, what = apply_one(note, c, held)
        if not ok:
            c.clear(); c.update(before)
            failed.append((cid, note.get("kind"), what))
            continue
        err = admin.validate(companies)
        if err:
            # ROLLED BACK, NOT DROPPED. The note stays pending and says why.
            c.clear(); c.update(before)
            failed.append((cid, note.get("kind"), err))
            continue
        done.append((cid, note.get("kind"), what))
        landed.append((i, note))

    print(f"{len(done)} note(s) would apply, {len(failed)} left pending\n"
          if not a.write else f"{len(done)} applied, {len(failed)} left pending\n")
    for cid, kind, what in done:
        print(f"  {kind:9} {cid[:26]:28} {what[:52]}")
    for cid, kind, why in failed:
        print(f"  PENDING {kind:9} {str(cid)[:22]:24} {str(why)[:48]}")
        if len(str(why)) > 48:
            print(f"{'':12}{str(why)[:400]}")       # (the whole reason: a held note says why)

    if not a.write or not done:
        if done:
            print("\n  LOOKED ONLY. Re-run with --write to apply them.")
        return 0

    # THROUGH save_companies, so the write is journalled with an author and a
    # reason and admin_undo can take it back. Never write_atomic directly.
    bad = admin.save_companies(
        companies, "apply-task-notes",
        f"{len(done)} note(s) recorded from the capture extension",
        by="owner")
    if bad:
        print(f"refused: {bad}")
        return 1

    # The "nothing" notes become manual checks, so the worklist stops
    # offering the company for STALE_DAYS. Staged file, written after the map
    # landed, so a refused map write leaves no orphan check behind.
    # (from the notes that LANDED, 2026-12-26: matched on company and kind
    # alone, a "nothing here" held back took the manual check of another that
    # landed for the same company)
    checks = {n["company_id"]: n["_check"] for _i, n in landed if n.get("_check")}
    if checks:
        man = admin.read("manual.json", {"checks": {}, "postings": []})
        man.setdefault("checks", {}).update(checks)
        admin.write_atomic("manual.json", man)

    # RE-READ BEFORE MARKING. The admin appends to this file while this runs;
    # rewriting the copy read before the board fetches would drop any note
    # saved in between, and a note this run never saw is left exactly as it
    # was. ONLY THE NOTES THAT LANDED, each by its place (_mark): a note left
    # pending - one held back because its site refused the crawler included -
    # is never marked for another that landed beside it.
    try:
        rows = json.loads((admin.DATA / NOTES).read_text())
    except Exception:                                   # noqa: BLE001
        rows = []
    for i, note in landed:
        if not _mark(rows, i, as_read[i]):
            print(f"  NOT MARKED {note.get('kind')} {note.get('company_id')}: the notes file changed "
                  f"while this ran, and the note is no longer where it was read, so it stays pending "
                  f"for the next run")
    admin.write_atomic(NOTES, rows)
    print(f"\n  applied and journalled")
    return 0


def _words(note: dict) -> str:
    """A note's words as saved - what it says, not what this run marks on it."""
    return json.dumps({k: v for k, v in note.items() if k not in ("applied", "_check")},
                      sort_keys=True, default=str)


def _mark(rows: list, i: int, words: str) -> bool:
    """Mark applied the note read at place `i` with these words: there, or -
    where the file moved under this run - the one pending note anywhere that
    says exactly the same. False where neither is found, or two match."""
    if 0 <= i < len(rows) and isinstance(rows[i], dict) and not rows[i].get("applied") \
            and _words(rows[i]) == words:
        rows[i]["applied"] = True
        return True
    same = [r for r in rows if isinstance(r, dict) and not r.get("applied") and _words(r) == words]
    if len(same) == 1:
        same[0]["applied"] = True
        return True
    return False


if __name__ == "__main__":
    sys.exit(main())
