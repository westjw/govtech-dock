#!/usr/bin/env python3
"""Look for each conference's exhibitor floor again, as its date comes closer.

    python3 scripts/floor_recheck.py                  # what is due today; no network
    python3 scripts/floor_recheck.py --run            # check the due ones (nearest first), look only
    python3 scripts/floor_recheck.py --run --write    # and stage floors, stamp the rows
    python3 scripts/floor_recheck.py --run --tag "NAFA I&E 2027" --write
    python3 scripts/floor_recheck.py --json out.json  # the plan, for the scrub's report

WHY THIS EXISTS (owner, 2026-12-03: "some dont post new expo halls or exhibitor
lists until closer to the conferences"). An exhibitor list is not there when a
conference is announced. Organisers post it two to four months out and keep
adding to it until the doors open. So "we looked in October and found nothing"
is a statement about October, and the catalogue had no way to say so: a row with
no exhibitor_url was never looked at again (13 of the 15 upcoming events inside
150 days that had no floor had no address on file, last checked Oct 15-28), and
a row with one was re-swept every week alike, a conference 18 months away costing
the same fetch as one three weeks away.

THE CLOCK. How often a floor is asked about depends on how close its event is,
counted from the START of the edition the row's dates describe:

    90 days or less     every 7 days     (lists are filling; new names weekly)
    91 to 180 days      every 30 days    (lists begin to appear)
    more than 180       every 90 days    (rarely anything yet)

Nearest first, and --limit (30) per run, so the first run after a long gap takes
the closest events and the rest catch up on the next. An edition that has
started, or a row with no date we can read, is NOT this script's: that is the
dates engine (conference_dates, apply_conference_reads), and it is counted here
and left alone. A row the owner ruled never swept (`sled: false` or
`harvest: false`: the SNA food floor) is skipped, by the same test the sweep and
the intake use.

WHAT A CHECK DOES, AND WHAT IT WILL NOT SAY.
  - A row WITH an exhibitor_url is re-swept (sweep_exhibitors.sweep) and the
    result staged through sweep_exhibitors' own rules: a re-read ADDS names and
    never replaces a find, and a refusal never overwrites one. When the floor's
    edition has ended (the dates are past, or rolled on past the tag's year), the
    address is re-read only if it names the edition's year or the page's own words
    do (and name no later year); otherwise the row is `skipped`, with the reason.
  - A row WITHOUT one has its own event page read for a link to an exhibitor
    list (the words find_event_directories already uses), and each such page is
    asked whether it is a list of companies by the sweep's own harvest and
    quality. Only a page graded `good` is taken, and only when the year its link
    shows is the edition's. A `mixed` one is not taken: it is named in the note
    for a person. A list for another year is not taken either.
  - A ROLLED row's floor (its tag names a year behind its dates: `ICMA 2026`
    with 2027's dates) is the TAG's edition's: a floor is filed under the tag,
    and no script rolls a tag, so next year's exhibitors would be filed under
    last year's show. A sponsors page rolls over in place after the show (3CMA,
    2026-12-15). So on a rolled row, and on one whose edition has begun, each
    path asks for proof of the edition:
      the ADDRESS ON FILE is re-read when it names the edition's year, or when
      the page it answers with does (the rule above: else `skipped`). When that
      page cannot be read there is no proof either way, and the row is
      `unreadable`: the sweep's own fetch, seconds later, is not a second try;
      a LINK FOUND on the event's page must show the edition's year in its own
      words or address. One that shows none, or another year's, is a person's
      (`needs_person`).
  - What a check records on the row is `floor_checked_on`, `floor_check` and
    `floor_check_note` - and `floor_check` is one of:
        floor_read       the address on file answered with names (staged)
        floor_found      a list of companies was found and its address filed
        not_found_yet    the pages we could read have no list of companies
                         YET. It is a statement about today, never "there is
                         none": the next check is when it is due again.
        needs_person     a page that might be a list, which a program may not rule
        not_a_floor      the address on file answered but is not a list today
        unreadable       we could not fetch a page; we learned nothing
        no_event_page    the row has no event page to look at
        skipped          the address on file was not re-read: the floor's edition
                         has ended (its dates are past, or have rolled on past the
                         tag's year) and neither the address nor the page's own
                         words name that edition, so the page may be next year's
  - It writes nothing to companies.json, and no name reaches the board from
    here: a staged floor goes on through the reader and intake exactly as it
    did (read_floor.py, conference_intake.py).

Rows whose floor is a browser's to read (fetchability js-walled, image, picture,
pdf) AND already carry an address are not fetched: a fetch of them learns
nothing. Inside 90 days they are listed for a browser or a reader to open;
further out they are counted and listed apart (`browser_later`), each with the
day it joins that list. They were dropped from the plan without a word (on
2026-12-16, 23 of the catalogue's 179 rows were in no count and no list), so
every row now lands in exactly one of plan()'s lists.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import sys
import urllib.parse as up

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "scripts"))

import ats                                              # noqa: E402
import conference_dates as cd                           # noqa: E402
import sweep_exhibitors as sweep                        # noqa: E402
import find_event_directories as fed                    # noqa: E402

# (days out, up to and including) -> days between checks. The last row is the
# rest. One table, because the owner's rule is one sentence.
CADENCE = ((90, 7), (180, 30), (None, 90))
DEFAULT_LIMIT = 30
# PAST EDITIONS (owner, 2026-12-03: "we gotta run past conferences too"). A list is
# often taken down, or rolled over to next year, soon after the show, so the
# edition just held is the one to capture NOW: asked every 30 days for 180 days
# after it started, then never (an old floor is static; the dates engine owns the
# row). A past edition whose floor is already staged with names is done.
HELD_WINDOW = 180
HELD_EVERY = 30
MAX_CANDIDATES = 3

# The words an organiser puts on a link to its floor, and the anchor reader, are
# find_event_directories' own (it found the chapter events' floors with them).
DIRECTORY_LINK = fed.DIRECTORY_LINK

# Fetching these learns nothing: the list is drawn by a script, an image or a PDF.
BROWSER_ONLY = {"js-walled", "image", "picture", "pdf"}

KINDS = ("floor_read", "floor_found", "not_found_yet", "needs_person",
         "not_a_floor", "unreadable", "no_event_page", "skipped")


# ---------------------------------------------------------------- the clock

def every(days_out: int) -> int:
    """Days between checks for an event this many days away."""
    for upto, gap in CADENCE:
        if upto is None or days_out <= upto:
            return gap
    return CADENCE[-1][1]


def _day(s) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(s)[:10])
    except (TypeError, ValueError):
        return None


def floor_staged(tag: str | None) -> bool:
    """This event already has a staged floor holding names."""
    if not tag:
        return False
    safe = re.sub(r"[^A-Za-z0-9]+", "_", str(tag)).strip("_")
    try:
        d = json.loads((sweep.DATA / f"exhibitors_{safe}.json").read_text())
    except (OSError, json.JSONDecodeError):
        return False
    return bool(d.get("found") and d.get("exhibitors"))


def key(c: dict) -> str:
    return str(c.get("event_tag") or c.get("conference") or "")


def plan(conferences: list, today: dt.date) -> dict:
    """Sort every conference into the one place it belongs today. No network.

    due        floors to ask about now, nearest event first
    waiting    asked recently enough; each with the day it falls due
    browser    has an address, but a browser or a reader must open it (<= 90 days)
    browser_later   the same, more than 90 days out: not opened yet; each row's
               `next_due` is the day it joins `browser`
    held_done  an edition already held whose floor is staged with names: captured
    held_old   held more than 180 days ago: the dates engine's
    undated    no date we can read - the dates engine's
    never      ruled never swept by the owner

    A due row is "due" whether its event is ahead or just behind: an edition
    held within the last 180 days is asked every 30 days until its floor is
    staged, and the list is ordered by distance from today on either side.
    """
    out = {"due": [], "waiting": [], "browser": [], "browser_later": [], "held_done": [],
           "held_old": [], "undated": [], "never": []}
    for c in conferences:
        if sweep.never_swept(c):
            out["never"].append(c)
            continue
        start = cd.parsed(c.get("dates") or "")
        if start is None:
            out["undated"].append(c)
            continue
        days_out = (start - today).days
        if days_out < 0:
            if -days_out > HELD_WINDOW:
                out["held_old"].append(c)
                continue
            if floor_staged(c.get("event_tag")):
                out["held_done"].append(c)
                continue
            gap = HELD_EVERY
        else:
            gap = every(days_out)
        last = _day(c.get("floor_checked_on"))
        row = {"conf": c, "start": start, "days_out": days_out, "every": gap,
               "last": last, "next_due": (last + dt.timedelta(days=gap)) if last else today}
        if c.get("exhibitor_url") and c.get("fetchability") in BROWSER_ONLY:
            if days_out <= CADENCE[0][0]:
                out["browser"].append(row)
            else:
                row["next_due"] = start - dt.timedelta(days=CADENCE[0][0])
                out["browser_later"].append(row)
            continue
        if last is None or (today - last).days >= gap:
            out["due"].append(row)
        else:
            out["waiting"].append(row)
    out["due"].sort(key=lambda r: (abs(r["days_out"]), key(r["conf"])))
    out["waiting"].sort(key=lambda r: r["next_due"])
    out["browser"].sort(key=lambda r: abs(r["days_out"]))
    out["browser_later"].sort(key=lambda r: (r["days_out"], key(r["conf"])))
    return out


# ------------------------------------------------------------------ a check

def _read(url: str) -> tuple[str | None, str]:
    """(the page's text, "") or (None, why it could not be read)."""
    try:
        return ats._page(url).text, ""
    except Exception as exc:                            # noqa: BLE001
        return None, type(exc).__name__


def _text(url: str) -> str | None:
    return _read(url)[0]


def _years(c: dict, start: dt.date) -> set:
    """The editions a list may honestly belong to for this row: the year its
    dates describe, and the year its tag carries. On a ROLLED row (rolled_from)
    the tag's year alone: what is staged is filed under the tag."""
    old = rolled_from(c, start)
    if old:
        return {old}
    ys = {str(start.year)}
    ys.update(re.findall(r"\b(20\d\d)\b", str(c.get("event_tag") or "")))
    return ys


def rolled_from(c: dict, start: dt.date | None) -> str | None:
    """The tag's year, when the row's dates have moved on to a later edition than
    its tag names (`ICMA 2026` whose dates are 2027's); None on any other row.

    A STAGED FLOOR IS FILED UNDER THE TAG, and nothing rolls a tag: no script
    writes prior_tags or issues a new event_tag when the dates engine lands next
    year's dates. So on such a row a list read today is as likely the coming
    edition's as the tag's, and until 2026-12-24 both were staged under the old
    tag: _years took the dates' year AND the tag's, so a "2027 Exhibitors" link
    on a row tagged 2026 was `floor_found`, and an address on file was re-swept
    with no edition test at all (engines audit, 2026-12-24: a made-up row tagged
    2026 with dates in 2027 staged 20 names under the 2026 tag by each path; on
    the catalogue 115 of 179 rows were rolled, carrying about 2,200 company
    tags, 54 of them with no address on file and 31 with one that names no
    year). A company exhibiting only in 2027 would have read "went to, 2026".
    The register's stopgap (a second reader checks the edition) does not exist
    in the unattended scrub, so the check itself refuses: see check()."""
    if start is None:
        return None
    ys = [int(y) for y in re.findall(r"\b(20\d\d)\b", str(c.get("event_tag") or ""))]
    return str(max(ys)) if ys and max(ys) < start.year else None


def _other_year(text: str, url: str, years: set) -> str | None:
    """A year in the link's words or address that is not this edition's."""
    for y in re.findall(r"(?<!\d)(20\d\d)(?!\d)", f"{text} {up.unquote(url)}"):
        if y not in years:
            return y
    return None


def _shows_year(text: str, url: str, years: set) -> bool:
    """The link's words or address name one of this edition's years."""
    found = re.findall(r"(?<!\d)(20\d\d)(?!\d)", f"{text} {up.unquote(url)}")
    return any(y in years for y in found)


# A YEAR IN AN ADDRESS, written short: weftec26.mapyourshow.com, ncsl.expocad.com/ncsl26/,
# /Events/26aasa/. Two digits count only beside a run of three letters, so a host
# like s23.a2zinc.net or a page number names no year.
_SHORT_YEAR = re.compile(r"(?:(?<=[a-z]{3})(\d\d)(?![\d])|(?<![\w])(\d\d)(?=[a-z]{3}))", re.I)
# "(c) 2026" and "Copyright 2026" on a page are the site's year, not the edition's.
_COPYRIGHT_YEAR = re.compile(r"(?:\u00a9|&copy;|&#169;|copyright)\s*(?:\d{4}\s*[-\u2013]\s*)?(20\d\d)", re.I)


def _address_years(url: str) -> set:
    """The years an address names, written in full or short."""
    u = up.unquote(url or "")
    ys = set(re.findall(r"(?<!\d)(20\d\d)(?!\d)", u))
    ys.update("20" + (a or b) for a, b in _SHORT_YEAR.findall(u))
    return ys


def _page_years(page: str) -> set:
    """The years a page's own words name, the site's copyright line left out."""
    return set(re.findall(r"(?<!\d)(20\d\d)(?!\d)", _COPYRIGHT_YEAR.sub(" ", page or "")))


def ended_edition(c: dict, start: dt.date, today: dt.date) -> tuple[set, str] | None:
    """(the years of the floor's own edition, why it is over) when the edition the
    row's floor is filed under has ended, else None.

    The floor is staged under the row's tag (exhibitors_<tag>.json), so its edition
    is the tag's. It has ended when the row's dates are past, OR when the dates have
    rolled on to a later year than the tag names (3CMA 2026 carries September 8-10,
    2027): show_conferences_box files that tag under "Went to", so a name staged
    under it reads as a company that was at the edition already held."""
    tag_years = set(re.findall(r"\b(20\d\d)\b", str(c.get("event_tag") or "")))
    if tag_years and all(int(y) < start.year for y in tag_years):
        return tag_years, (f"the row's dates have rolled on to {start.year}, so its "
                           f"{'/'.join(sorted(tag_years))} edition has been held")
    if start < today:
        return _years(c, start), f"this edition began {start.isoformat()}"
    return None


def rolled_over(c: dict, start: dt.date, today: dt.date, page: str | None) -> str | None:
    """Why the address on file must NOT be re-read into this row's floor, or None.

    A FLOOR WHOSE EDITION HAS ENDED is re-read only from an address that names the
    edition (its year in the host or path, in full or short) or a page whose own
    words name the edition's year and no later one. A page that is not edition-
    specific (a sponsors page, imla.org/annual-conference/) rolls over to the next
    edition after the event: on 2026-12-15 3cma.org/401/Conference-Sponsors showed
    the 2027 sponsors and 5 of them were merged into the 3CMA 2026 floor. `page` is
    the page's text, or None when it could not be read: that is no proof, and it is
    refused like a page that names no year (check() says it as `unreadable`)."""
    ed = ended_edition(c, start, today)
    if ed is None:
        return None
    years, why = ed
    url = str(c.get("exhibitor_url") or "")
    if _address_years(url) & years:
        return None
    if page is None:
        return (f"{why}, the address on file names no {'/'.join(sorted(years))}, and the page could "
                f"not be read to see which edition it shows")
    on_page = _page_years(page)
    later = sorted(y for y in on_page if int(y) > max(int(y) for y in years))
    if on_page & years and not later:
        return None
    shows = (f"the page shows {'/'.join(later)}" if later else
             "the page names no year of its own" if not on_page else
             f"the page shows {'/'.join(sorted(on_page))}, not {'/'.join(sorted(years))}")
    return (f"skipped: {why}, and the address on file names no {'/'.join(sorted(years))} - "
            f"{shows}, so a re-read could file the next edition's names under this one")


def candidates(page: str, base: str) -> list:
    """Links on the event's own page that look like a way to its floor."""
    seen, out = set(), []
    for text, href in fed.links(page, base):
        if href.lower().split("?")[0].endswith((".pdf", ".doc", ".docx", ".zip")):
            continue
        if not (DIRECTORY_LINK.search(text) or DIRECTORY_LINK.search(href)):
            continue
        norm = href.rstrip("/")
        if norm in seen or norm == base.rstrip("/"):
            continue
        seen.add(norm)
        out.append((text, href))
    return out[:MAX_CANDIDATES]


def ruled_not_a_floor(tag: str | None) -> bool:
    """A reader read the floor staged for `tag` and found nothing real on it
    (read_floor.apply writes found: false with a "reader: ..." why). The same
    test as apply_conference_reads._ruled_not_a_floor, which is not imported
    because it brings the whole admin with it."""
    if not tag:
        return False
    safe = re.sub(r"[^A-Za-z0-9]+", "_", str(tag)).strip("_")
    try:
        d = json.loads((sweep.DATA / f"exhibitors_{safe}.json").read_text())
    except (OSError, json.JSONDecodeError):
        return False
    return d.get("found") is False and str(d.get("why") or "").startswith("reader:")


# A SWEEP THAT COULD NOT FETCH says so in its `why` as "<ExceptionName>: ...". A site
# that refused our crawler (robots.txt: RobotsRefused) or asked us to slow down (429:
# RateLimited) told us nothing about whether the page is a floor, and was filed
# `not_a_floor` until 2026-12-16 (break-test of the weekly scrub on GitHub's machines,
# where both are far more common: on 11-17 Workday answered 429 to 39 of 42 tenants
# from CI). Both are `unreadable` now, with the refusal in the note, and never retried.
_FETCH_FAIL = re.compile(r"^\w*(Error|Exception|Timeout|Warning|Refused|RateLimited)\b")


def check(c: dict, today: dt.date) -> dict:
    """One conference, asked once. Returns the outcome; writes nothing.

    {"kind", "note", "staged" (a sweep result or None),
     "exhibitor_url" / "exhibitor_url_source" (only on floor_found)}
    """
    start = cd.parsed(c.get("dates") or "") or today
    ended = start < today
    held = c.get("exhibitor_url")
    # A ROLLED ROW (rolled_from): the tag's edition is over and the dates are the
    # next one's. Its address on file is judged by ended_edition and rolled_over
    # just below (the page is read, and must name the TAG's year if the address does
    # not); `old` is for a link FOUND on the event page, which must show that year
    # itself or it is a person's.
    old = rolled_from(c, start)

    if held:
        ed = ended_edition(c, start, today)
        if ed and not (_address_years(str(held)) & ed[0]):
            # THE EDITION HAS ENDED AND THE ADDRESS NAMES NONE OF ITS YEARS: read the
            # page first, and re-read it into this floor only if its own words name
            # that edition (rolled_over says why not, as a skip)
            page, failed = _read(str(held))
            skip = rolled_over(c, start, today, page)
            if page is None:
                # AND A READ THAT FAILED ENDS HERE (merged review, 2026-12-24). It fell
                # through to the sweep, which fetches the address again with no edition
                # test: a first GET that timed out and a second that answered staged
                # the 2027 sponsors as 3CMA 2026's. 28 rows stood on this test that day
                return {"kind": "unreadable", "staged": None, "note": f"{failed}: {skip}"[:190]}
            if skip:
                return {"kind": "skipped", "staged": None, "note": skip[:190]}
        st = sweep.sweep(c)
        if st.get("found"):
            # A READER'S "THIS PAGE IS NOT A FLOOR" STANDS UNLESS THE PAGE NOW
            # READS AS COMPANIES. merge_into lets a re-read over that ruling stage
            # the names the reader never dropped - right for a menu that grew a
            # floor (Government Fleet Expo), wrong for a job board, whose "names"
            # are new every week: ACCG's marketplace page, ruled a job board, was
            # re-staged as 9 county job titles by this script's first run
            # (2026-12-03, undone). Only a list graded `good` reopens the ruling.
            if ruled_not_a_floor(c.get("event_tag")) and st.get("quality") != "good":
                return {"kind": "not_a_floor", "staged": None,
                        "note": (f"a reader ruled this page not a floor; today it reads "
                                 f"{len(st['exhibitors'])} name(s) graded {st.get('quality')}, "
                                 f"not a list of companies - the ruling stands")}
            return {"kind": "floor_read", "staged": st,
                    "note": f"{len(st['exhibitors'])} name(s) read from the address on file"}
        why = str(st.get("why") or "")
        kind = "unreadable" if _FETCH_FAIL.match(why) else "not_a_floor"
        return {"kind": kind, "staged": None,
                "note": (why or "the address on file answered with no list")[:190]}

    url = c.get("url")
    if not url:
        return {"kind": "no_event_page", "staged": None,
                "note": "the row has no event page to read for a link to its floor"}
    page = _text(url)
    if page is None:
        return {"kind": "unreadable", "staged": None,
                "note": f"could not read the event page {url}"[:190]}

    cands = candidates(page, url)
    if not cands:
        return {"kind": "not_found_yet", "staged": None,
                "note": f"no link to an exhibitor list on {url}"[:190]}

    years = _years(c, start)
    notes, person = [], None
    for text, href in cands:
        other = _other_year(text, href, years)
        sub = _text(href)
        if sub is None:
            notes.append(f"{href} did not answer")
            continue
        names = sweep.harvest(sub, sweep.host_of(c.get("event_tag")))
        if sweep.suspicious(names) or sweep.reads_as_a_menu(names):
            notes.append(f"{href} reads as the site's own pages")
            continue
        grade, why = sweep.quality(names)
        if grade == "good" and other:
            person = person or f"{href} is a list of {len(names)} names but its link says {other}, not this edition ({'/'.join(sorted(years))})"
            continue
        if grade == "good" and (ended or old) and not _shows_year(text, href, years):
            # AN EDITION THAT HAS ENDED: a list whose link names no year may be
            # this year's list rolled over in place to the next edition, and
            # filing it under the edition that was held would credit next
            # year's exhibitors with this year's show. A ROLLED ROW's tag names
            # an edition that has ended, whatever its dates now say.
            person = person or (f"{href} is a list of {len(names)} names but nothing in its link "
                                f"says which year; "
                                + (f"the row is tagged {old} and its dates are {start.year}'s" if old
                                   else f"this edition ended {start.isoformat()}"))
            continue
        if grade == "good":
            st = sweep.sweep({**c, "exhibitor_url": href})
            if st.get("found"):
                return {"kind": "floor_found", "staged": st, "exhibitor_url": href,
                        "exhibitor_url_source": (
                            f"found {today.isoformat()} by scripts/floor_recheck.py: a link "
                            f"'{text[:60]}' on the event's own page {url}; "
                            f"{len(st['exhibitors'])} company names, graded good"),
                        "note": f"{len(st['exhibitors'])} name(s) at {href}"}
            notes.append(f"{href} did not stage")
            continue
        if grade == "mixed" and len(names) >= sweep.MIN_NAMES:
            person = person or f"{href} may be a list ({len(names)} names, mixed) - worth a look"
            continue
        notes.append(f"{href} graded {grade}")
    if person:
        return {"kind": "needs_person", "staged": None, "note": person[:190]}
    return {"kind": "not_found_yet", "staged": None,
            "note": (f"{len(cands)} exhibitor-looking link(s) on the event page, none a list "
                     f"of companies today: " + "; ".join(notes))[:190]}


# ------------------------------------------------------------------ writing

def apply_outcomes(rows: list, outcomes: dict, today: dt.date, unattended: bool = False) -> list:
    """Stamp each checked row, in place. Returns what changed, one line each.

    A row is touched only if it was checked. An address is filed only on a
    floor_found and only where the row has none (a found list never replaces
    an address a person or a reader put there).

    UNATTENDED (the weekly scrub on GitHub Actions, 2026-12-16): a found address
    is filed as `exhibitor_url_candidate`, beside a note, and never as
    `exhibitor_url`. The heuristic grade `good` is all that picked it, and with
    nobody reading the run, the floor's names must be read before its address is
    the row's (break-test 15; apply_conference_reads asks a second reader's
    "confirmed" for the same field). A candidate already on file is kept. By
    hand, on the Mac, the address is filed as it always was.

    AND UNATTENDED, WHAT IS WRITTEN IS SCREENED, since conferences.json is public
    and nobody reads the run before its commit. The candidate's note is in this
    file's own words (where, how many names, held), never the organiser's link
    words: a link is picked by its address alone, so its words can be anything,
    a contact's address among them (round-1 review, 2026-12-16). A note or an
    address carrying an e-mail address or a phone number is not written.
    """
    if unattended:
        import scrub_common as sc                   # the scrub's own screen, only when it runs
    changed = []
    for c in rows:
        o = outcomes.get(key(c))
        if not o:
            continue
        note = o["note"]
        if unattended and sc.screen_problem(note):
            note = f"{o['kind']}: this note was not written (it carried {sc.screen_problem(note)})"
        c["floor_checked_on"] = today.isoformat()
        c["floor_check"] = o["kind"]
        c["floor_check_note"] = note
        line = f"{o['kind']:13} {key(c)[:34]:34} {note[:70]}"
        if o["kind"] == "floor_found" and not c.get("exhibitor_url"):
            if unattended:
                if not c.get("exhibitor_url_candidate") and not sc.screen_problem(o["exhibitor_url"]):
                    c["exhibitor_url_candidate"] = o["exhibitor_url"]
                    c["exhibitor_url_candidate_note"] = _held_note(o, today)
            else:
                c["exhibitor_url"] = o["exhibitor_url"]
                c["exhibitor_url_source"] = o["exhibitor_url_source"]
        changed.append(line)
    return changed


def _held_note(o: dict, today: dt.date) -> str:
    """An unattended find's note, in this file's words only: the day, the list's host
    and path, how many names it staged, and that it is held."""
    try:
        u = up.urlsplit(o["exhibitor_url"])
        where = f"{(u.hostname or '').lower()}{u.path}"[:160]
    except ValueError:
        where = "an address on the event's own page"
    n = len(((o.get("staged") or {}).get("exhibitors")) or [])
    note = (f"found {today.isoformat()} by scripts/floor_recheck.py, a link on the event's own page to "
            f"{where}" + (f" ({n} names, graded good)" if n else "") + " - HELD: filed by an unattended "
            f"run, so it waits until its names are read before it is the row's exhibitor_url")
    import scrub_common as sc
    if sc.screen_problem(note):
        note = (f"found {today.isoformat()} by scripts/floor_recheck.py on the event's own page - HELD: "
                f"filed by an unattended run, so it waits until its names are read")
    return note[:400]


def _dump(doc) -> str:
    return json.dumps(doc, indent=1, ensure_ascii=False) + "\n"


def write(outcomes: dict, today: dt.date, path: pathlib.Path | None = None,
          unattended: bool = False) -> list:
    """Re-read the catalogue, stamp only the checked rows, write it atomically.

    Read again here, not carried from the start of the run: a run can take
    minutes and another stage may have written the file meanwhile.
    """
    path = path or DATA / "conferences.json"
    doc = json.loads(path.read_text())
    rows = doc["conferences"] if isinstance(doc, dict) else doc
    changed = apply_outcomes(rows, outcomes, today, unattended=unattended)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(_dump(doc))
    json.loads(tmp.read_text())                         # it parses or nothing moves
    tmp.replace(path)
    return changed


# --------------------------------------------------------------------- CLI

def _show(p: dict, today: dt.date, limit: int) -> None:
    def line(r):
        c = r["conf"]
        last = r["last"].isoformat() if r["last"] else "never"
        return (f"  {r['days_out']:4}d  every {r['every']:2}d  last {last:10}  "
                f"{key(c)[:30]:30} {'url' if c.get('exhibitor_url') else 'NO URL'}")
    print(f"floor recheck, {today.isoformat()}: {len(p['due'])} due, {len(p['waiting'])} not yet, "
          f"{len(p['browser'])} for a browser, {len(p['browser_later'])} for a browser later "
          f"(more than {CADENCE[0][0]} days out), {len(p['held_done'])} past editions already captured, "
          f"{len(p['held_old'])} held over {HELD_WINDOW} days ago and {len(p['undated'])} undated "
          f"(dates engine), {len(p['never'])} never swept")
    if p["due"]:
        print(f"\nDUE, nearest first (a run takes {limit}):")
        for r in p["due"][:60]:
            print(line(r))
    if p["browser"]:
        print("\nNEEDS A BROWSER OR READER (address on file, the list is not in the page's text):")
        for r in p["browser"]:
            print(f"  {r['days_out']:4}d  {key(r['conf'])[:30]:30} {r['conf'].get('exhibitor_url')}")
    if p["browser_later"]:
        print(f"\nFOR A BROWSER LATER (the same, more than {CADENCE[0][0]} days out; "
              f"each joins the list above on the day shown):")
        for r in p["browser_later"]:
            print(f"  {r['days_out']:4}d  from {r['next_due'].isoformat()}  {key(r['conf'])[:30]:30} "
                  f"{r['conf'].get('exhibitor_url')}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--run", action="store_true", help="check the due floors (network)")
    ap.add_argument("--write", action="store_true", help="stage floors and stamp the rows")
    ap.add_argument("--tag", help="one event tag, due or not")
    ap.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    ap.add_argument("--today", help="YYYY-MM-DD, for a dry look at another day")
    ap.add_argument("--json", help="write the plan and outcomes here")
    ap.add_argument("--unattended", action="store_true",
                    help="a run nobody watches (the weekly scrub on GitHub Actions): a found "
                         "address is filed as exhibitor_url_candidate, held until its names are read")
    a = ap.parse_args()

    today = _day(a.today) or dt.date.today()
    conf = json.loads((DATA / "conferences.json").read_text())["conferences"]
    p = plan(conf, today)
    _show(p, today, a.limit)

    todo = p["due"]
    if a.tag:
        todo = [r for r in p["due"] + p["waiting"] if (r["conf"].get("event_tag") or "") == a.tag]
        if not todo:
            print(f"\n  {a.tag!r} is not a live conference with a date to come.")
            return 1
    todo = todo[:a.limit]

    outcomes: dict = {}
    if a.run:
        print(f"\nchecking {len(todo)}:")
        for r in todo:
            c = r["conf"]
            o = check(c, today)
            outcomes[key(c)] = o
            print(f"  {o['kind']:13} {key(c)[:30]:30} {o['note'][:80]}")
        tally = {k: sum(1 for o in outcomes.values() if o["kind"] == k) for k in KINDS}
        print("\n  " + ", ".join(f"{n} {k}" for k, n in tally.items() if n))
        if a.write:
            staged = 0
            for o in outcomes.values():
                if o.get("staged") and sweep.stage_write(o["staged"], o["staged"].get("event_tag")
                                                         or o["staged"].get("conference")):
                    staged += 1
            changed = write(outcomes, today, unattended=a.unattended)
            print(f"  stamped {len(changed)} row(s) in conferences.json; {staged} floor(s) staged "
                  f"in data/exhibitors_*.json. NOTHING has reached the board: read the "
                  f"staged floors (read_floor.py brief) and run conference_intake.py as before.")
        else:
            print("  LOOKED ONLY. --write to stage floors and stamp the rows.")
    elif a.write:
        print("\n  --write needs --run.")
        return 2

    if a.json:
        pathlib.Path(a.json).write_text(json.dumps({
            "today": today.isoformat(),
            "due": [{"event_tag": key(r["conf"]), "days_out": r["days_out"], "every": r["every"]}
                    for r in p["due"]],
            "browser": [{"event_tag": key(r["conf"]), "url": r["conf"].get("exhibitor_url"),
                         "days_out": r["days_out"]} for r in p["browser"]],
            "browser_later": [{"event_tag": key(r["conf"]), "url": r["conf"].get("exhibitor_url"),
                               "days_out": r["days_out"], "from": r["next_due"].isoformat()}
                              for r in p["browser_later"]],
            "outcomes": {k: {"kind": o["kind"], "note": o["note"],
                             "exhibitor_url": o.get("exhibitor_url")} for k, o in outcomes.items()},
        }, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
