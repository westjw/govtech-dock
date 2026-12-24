#!/usr/bin/env python3
"""Keep the conference calendar honest. Confirms dates; never invents one.

    python3 scripts/conference_dates.py              # what has gone stale, no network
    python3 scripts/conference_dates.py --confirm    # also re-read the event pages
    python3 scripts/conference_dates.py --confirm --limit 20

WHY THIS DOES NOT SCRAPE DATES, which is the design and not a shortcut.

The obvious engine reads each event's own page, pulls the date out and updates
the catalogue. Measured on eight events before writing a line of it: only three
pages yielded a date-shaped string at all, and the three were wrong.

  NACo Annual        we hold July 23-26 2027. Its page offers "Dec. 3-5, 2026"
                     and "Feb. 11-15 2028" - two OTHER NACo events.
  NACo Legislative   we hold February 19-23 2027. Its page offers
                     "Feb. 21-24, 2026", last year's edition.
  USCM               we hold January 20-22 2027, which the page does carry -
                     alongside "March 15-21, 2027", a different meeting.

An association runs several events and publishes them all on one site. Picking
which one is "the" date is judgement, and a scraper doing it would propose
replacing correct entries with wrong ones - the exact false-presence this
project refuses everywhere else. 111 of 126 dates are already `high`
confidence, so the machine would mostly be degrading good data.

SO IT MAKES THE WEAKEST CLAIM THAT IS STILL USEFUL: does the date we already
hold still appear on the event's own page?

  confirmed    the page still says what we say. The strongest thing an
               automated check can honestly assert.
  not found    the page no longer carries it. NOT "the date changed" - the
               page may have been redesigned, or the date may sit in an image
               or a script. A flag for a person, never an edit.
  unreadable   we could not fetch it. We learned nothing, which is different
               from learning the date is gone.

AND THE HALF THAT NEEDS NO NETWORK AT ALL. An event whose date has passed and
whose next edition is unrecorded is stale by arithmetic - no page required, no
false positives possible, and it is the case that actually rots a calendar.
That runs by default; --confirm is the optional, slower half.

Nothing here writes to data/conferences.json. It prints, and with --json it
writes a report for a person to work from.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "scripts"))

import ats                                            # noqa: E402

_MON = ("january|february|march|april|may|june|july|august|september|"
        "october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|"
        "nov|dec")
_DATE = re.compile(
    rf"\b({_MON})\.?\s+(\d{{1,2}})(?:\s*(?:[-–—]|to)\s*"
    rf"(?:({_MON})\.?\s+)?(\d{{1,2}}))?,?\s+(20\d\d)", re.I)
_MONTH_N = {m[:3]: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"], 1)}


def load() -> list:
    return json.loads((DATA / "conferences.json").read_text())["conferences"]


def parsed(text: str) -> dt.date | None:
    """The first date in a string, as a date. None when there is not one.

    Only ever reads the START of a range. A conference that runs the 17th to
    the 21st is stale on the 22nd, and the end date does not change that.
    """
    m = _DATE.search(text or "")
    if not m:
        return None
    mon = _MONTH_N.get(m.group(1).lower()[:3])
    if not mon:
        return None
    try:
        return dt.date(int(m.group(5)), mon, int(m.group(2)))
    except ValueError:
        return None


def next_on_file(c: dict, held: dt.date | None) -> bool:
    """Is an edition LATER than the one these dates describe recorded?

    `next_edition` holds the year of the edition the row's dates are for
    ("2026", "2027", "2026 Fall Meeting"), so a non-empty value is not a next
    edition. On 2026-10-18, 16 of the 20 conferences whose 2026 edition had
    ended carried "2026" there, and q_calendar read that as "next edition on
    file" and never asked about them. Only a year after the held date's
    counts.
    """
    m = re.search(r"20\d\d", str(c.get("next_edition") or ""))
    return bool(m and held and int(m.group(0)) > held.year)


def stale(rows: list, today: dt.date) -> list:
    """Events whose date has passed. Arithmetic, no network, no false positives.

    This is what actually rots a calendar: nobody notices an event went by,
    and it sits there looking like something you could still book.
    """
    out = []
    for c in rows:
        d = parsed(c.get("dates") or "")
        if d and d < today:
            out.append({"conference": c["conference"], "tag": c.get("event_tag"),
                        "dates": c["dates"], "was": d.isoformat(),
                        "days_ago": (today - d).days,
                        "next_edition": c.get("next_edition"),
                        "next_on_file": next_on_file(c, d),
                        "url": c.get("url")})
    out.sort(key=lambda r: -r["days_ago"])
    return out


def undated(rows: list) -> list:
    """Events carrying no readable date, with the reason already on the record."""
    return [{"conference": c["conference"], "why": c.get("dates_confidence"),
             "dates": c.get("dates"), "url": c.get("url")}
            for c in rows if not parsed(c.get("dates") or "")]


def confirm(c: dict) -> dict:
    """Does the event's own page still carry the date we hold?

    THE WEAKEST CLAIM THAT IS STILL USEFUL. It never proposes a date - see the
    module docstring for the three events that proved why. It answers one
    question: is what we say still on their page.
    """
    held = parsed(c.get("dates") or "")
    url = c.get("url")
    if not held or not url:
        return {"conference": c["conference"], "state": "no date on file"}
    # THE PAGE THE DATE WAS READ OFF, as well as the event's front page. A
    # reader sets a date from the organisation's events calendar and records
    # that page as dates_source; checking only the front page then called
    # the date "not found" on a site that states it one click away.
    pages = [url]
    src = str(c.get("dates_source") or "")
    if src.startswith("http") and src.rstrip("/") != url.rstrip("/"):
        pages.append(src)
    text, why = "", None
    for page in pages:
        try:
            text += " " + " ".join(re.sub(r"<[^>]+>", " ", ats._page(page).text).split())
        except Exception as e:                        # noqa: BLE001
            why = why or type(e).__name__
    if not text.strip():
        # We learned nothing. That is not the same as the date being gone,
        # and recording it as a change would be a fact about our fetcher
        # published as a fact about their conference.
        return {"conference": c["conference"], "state": "unreadable", "why": why}
    got = seen_in(text, held)
    if got:
        return {"conference": c["conference"], "state": "confirmed",
                "held": held.isoformat(), **got}
    return {"conference": c["conference"], "state": "not found",
            "held": held.isoformat(), "url": url,
            "other_dates_on_the_page": dates_in(text),
            "note": NOT_FOUND_NOTE}


NOT_FOUND_NOTE = ("the page does not carry our date. It may have been "
                  "redesigned, or the date may be in an image. This is a "
                  "flag for a person, not a change.")


def dates_in(text: str, most: int = 4) -> list:
    """The first few date-shaped strings in a page's words, sorted: what a
    "not found" shows a person beside the date we hold. Only what _DATE
    matches (a month, days, a year), never the words around it."""
    return sorted({m.group(0) for m in _DATE.finditer(text or "")})[:most]


# HOW A PAGE WRITES A DATE, which is wider than how the catalogue does (blind
# review of the weekly scrub's dates-ahead slice, 2026-12-24). _DATE is the
# catalogue's own form, "March 2-5, 2099", and seen_in asked only that of the
# organiser's page, so a page reading "Join us March 2nd-5th, 2099" was "not
# found" for the very date it states, and so were "10-13 February 2027",
# "Feb.10-13,2027" and "2/10/2027". 13 of the 84 answers on file were "not
# found" (15%), most with no other date seen on the page at all, and from
# 2026-12-27 the scrub files that answer as a desk flag every week, on the
# nearest conferences. So the PAGE side is read in the forms pages use:
#
#   an ordinal on a day                    March 2nd-5th, 2099
#   a month closed up to its day and year  Feb.10-13,2027
#   the day before its month               10-13 February 2027, 10th of February 2027
#   numbers, read MONTH FIRST              2/10/2027 (this is a catalogue of
#                                          American conferences; read day first,
#                                          "10/2/2027" would confirm February 10
#                                          on a page that says October 2)
#   the ISO form                           2027-02-10
#
# The catalogue side is untouched: parsed() and _DATE still read one form, so
# nothing new can be WRITTEN as a date. These only widen "is it still there".
_TH = r"(?:st|nd|rd|th)?"
_GAP = r"(?:\.\s*|\s+)"                    # "Feb. 10", "Feb.10", "Feb 10"; never "Feb10"
_PAGE_MD = re.compile(
    rf"\b({_MON}){_GAP}(\d{{1,2}}){_TH}(?!\d)(?:\s*(?:[-\u2013\u2014]|to|through|thru)\s*"
    rf"(?:(?:{_MON}){_GAP})?\d{{1,2}}{_TH}(?!\d))?(?:\s*,\s*|\s+)(20\d\d)(?!\d)", re.I)
_PAGE_DM = re.compile(
    rf"(?<![\d/.,\-\u2013\u2014])(\d{{1,2}}){_TH}(?:\s*(?:[-\u2013\u2014]|to)\s*\d{{1,2}}{_TH})?"
    rf"\s+(?:of\s+)?({_MON})\b\.?,?\s+(20\d\d)(?!\d)", re.I)
_PAGE_NUM = re.compile(r"(?<![\d/.-])(\d{1,2})/(\d{1,2})/(20\d\d)(?![\d/])")
_PAGE_ISO = re.compile(r"(?<![\d-])(20\d\d)-(\d{2})-(\d{2})(?![\d-])")
# A DAY-FIRST MATCH IS NOT ONE when its day belongs to what stands before it:
# the month ("February 5 March 9": the 5 is February's) or the first day of a
# range ("10 to 13 February": the 13 is where it ends, and a held date is where
# an edition STARTS).
_NOT_A_START = re.compile(
    rf"(?:\b(?:{_MON})\.?\s*|\d{_TH}\s*(?:[-\u2013\u2014]|to|and|&)\s*)$", re.I)


def _day(y, m, d) -> dt.date | None:
    try:
        return dt.date(int(y), int(m), int(d))
    except (TypeError, ValueError):
        return None


def _starts_here(text: str, at: int) -> bool:
    return not _NOT_A_START.search(text[max(0, at - 16):at])


def _page_forms(text: str):
    """(date, the words matched, how or None) for every date a page states in
    a form _DATE does not read. See _PAGE_MD."""
    for m in _PAGE_MD.finditer(text):
        yield _day(m.group(3), _MONTH_N.get(m.group(1).lower()[:3]), m.group(2)), m.group(0), None
    for m in _PAGE_DM.finditer(text):
        if _starts_here(text, m.start()):
            yield _day(m.group(3), _MONTH_N.get(m.group(2).lower()[:3]), m.group(1)), m.group(0), None
    for m in _PAGE_NUM.finditer(text):
        yield _day(m.group(3), m.group(1), m.group(2)), m.group(0), "written as numbers, read month first"
    for m in _PAGE_ISO.finditer(text):
        yield _day(m.group(1), m.group(2), m.group(3)), m.group(0), None


def seen_in(text: str, held: dt.date) -> dict | None:
    """Do a page's words (its tags already off) carry the date `held`?
    {"saw": ...} and, for the weaker match, {"how": ...}; None when they do not.

    The text half of confirm(), apart from its fetch, so the weekly scrub's
    dates stage can ask the same question of pages its own crawler read
    (scrub_dates.still_there, 2026-12-24) and the two never drift.
    """
    text = text or ""
    for m in _DATE.finditer(text):
        d = parsed(m.group(0))
        if d == held:
            return {"saw": m.group(0)}
    for d, saw, how in _page_forms(text):
        if d == held:
            return {"saw": saw, **({"how": how} if how else {})}
    # THE YEAR IS OFTEN NOT BESIDE THE MONTH, and requiring it there called
    # nine of fourteen events "not found" that had not moved at all. ARMA
    # writes "ARMA InfoCon 2026 October 25-28" - year first, then the range -
    # and ICMA's programme lists "Sunday, October 18" with the year only in
    # the page title. A conference site says its year once and its dates
    # everywhere.
    #
    # So the fallback is month-and-start-day together, WITH the held year
    # present somewhere on the page. Weaker than a full match and stated as
    # such: it says the page still carries this date, not that it parsed one.
    #
    # AND THE MONTH IS OFTEN SHORT. IAAO lists "2027 – Aug. 30-Sept. 2" under
    # Future IAAO Conferences; a full month name only called that page "not
    # found" for a date it states. "Aug", "Aug." and September's "Sept" count.
    #
    # ...AND IN THE PAGE'S OWN FORMS (2026-12-24, see _PAGE_MD): the day may
    # carry an ordinal ("March 2nd"), the month may be closed up to it
    # ("Feb.10"), or the day may come first ("10-13 February"), which counts
    # only where that day starts what it stands in (_starts_here).
    mon = held.strftime("%B")
    names = sorted({mon, mon[:3]} | ({"Sept"} if held.month == 9 else set()),
                   key=len, reverse=True)
    if str(held.year) not in text:
        return None
    how = "month and start day, with the year elsewhere on the page"
    loose = re.compile(
        rf"\b(?:{'|'.join(names)}){_GAP}0?{held.day}{_TH}\b", re.I)
    m = loose.search(text)
    if m:
        return {"saw": m.group(0) + f" (+{held.year} on the page)", "how": how}
    first = re.compile(
        rf"(?<![\d/.,\-\u2013\u2014])0?{held.day}{_TH}(?:\s*(?:[-\u2013\u2014]|to)\s*\d{{1,2}}{_TH})?"
        rf"\s+(?:of\s+)?(?:{'|'.join(names)})\b", re.I)
    for m in first.finditer(text):
        if _starts_here(text, m.start()):
            return {"saw": m.group(0) + f" (+{held.year} on the page)", "how": how}
    return None


RULED = DATA / "conference_date_rulings.json"
# DATES THE WEEKLY SCRUB HELD AT MEDIUM CONFIDENCE (scrub_dates.DATES_MEDIUM = "hold"):
# a fully checked date one reader rated medium, kept here for the admin desk and never
# published. Written by scrub_dates.keep_medium alone; read by q_calendar. The owner,
# 2026-12-22: "admin page, differentiating them from high confidence and saying the
# problem". Looked up under DATA at each call, so a sandbox that moves DATA moves it.
MEDIUM_FILE = "conference_dates_medium.json"


def medium_held() -> dict:
    """{tag: entry} of the dates the scrub held at medium; {} when there is none."""
    try:
        doc = json.loads((DATA / MEDIUM_FILE).read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    rows = doc.get("rows") if isinstance(doc, dict) else None
    return {t: e for t, e in rows.items() if isinstance(e, dict)} if isinstance(rows, dict) else {}


# WHAT "DATE ON FILE IS RIGHT" DOES, said on the flag it answers (blind review of the
# weekly scrub's dates-ahead slice, 2026-12-24). A ruled tag drops out of q_calendar,
# of the scrub's dates stage (scrub_dates.hold_of) and of its facts stage
# (conference_facts.held_by_person), whatever the ruling was: right for "ended", but
# "ok" is the desk's one answer to a "not found" that is only noise, and the same
# rule then keeps the conference out of the dates and facts reads for good. Tried in
# the sandbox: a page reading "March 2nd-5th" was flagged, ruled "ok", and 70 days
# later, its date ten days past, the row was in no queue, never to be rolled to its
# next edition. From 2026-12-27 the scrub files such flags unattended, every week.
# What an "ok" ruling should mean is the owner's to say (register row
# conf-date-ok-ruling-holds-for-good); until he does, the flag says what the button
# does today, and that a flag which is only noise can be left alone: it is replaced
# when the scrub next finds the date on the page, and is not shown once the date has
# passed or changed.
OK_HOLDS = ("If the date on file is right you can leave this flag: it goes when the weekly scrub next "
            "finds the date on the page, or when the date passes. 'Date on file is right' does more than "
            "clear it: it takes the conference out of the weekly scrub's date and exhibitor-facts reads "
            "for good, so its next edition's dates would never be looked for.")


def rulings() -> dict:
    try:
        return json.loads(RULED.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def q_calendar(companies=None, board=None, today: dt.date | None = None) -> list:
    """Conferences whose date needs a person, strongest signal first.

    THE CALENDAR IS THE ONE PART OF THIS BOARD THAT ROTS ON A CLOCK. A company
    that stops hiring is still a true row; a conference that happened last
    month and still shows a date is a page telling somebody to book a flight
    to an event that is over. Six are in that state today and one of them went
    by 190 days ago.

    Three kinds of row, in the order a person should meet them, because they
    are different questions and only the first is urgent:

      PASSED       the date is behind us and no next edition is recorded.
                   Arithmetic - no page was read, no false positive possible.
      NOT FOUND    the event's own page no longer carries the date we hold.
                   A flag, never a change: see confirm() for why this file
                   refuses to read a new date off a page.
      UNDATED      no date on file at all, with the reason already recorded -
                   unannounced, or a page we could not read.

    A ruled event drops out and is never re-asked, the same rule every other
    queue here follows.

    `today` is the day "passed" is judged against; the weekly scrub passes its
    own, and its checks a day in 2099 so they never age.
    """
    rows = load()
    ruled = rulings()
    today = today or dt.date.today()
    report = {}
    try:
        rep = json.loads((DATA / "conference_date_report.json").read_text())
        report = {r["conference"]: r for r in (rep.get("confirmed") or [])}
    except (OSError, json.JSONDecodeError, KeyError):
        pass                       # never confirmed yet; the other two still work

    medium = medium_held()
    out = []
    for c in rows:
        tag = c.get("event_tag") or c["conference"]
        if tag in ruled:
            continue
        held = parsed(c.get("dates") or "")
        seen = report.get(c["conference"]) or {}
        # A CONFIRMATION IS ABOUT THE DATE IT CHECKED. ICMA's "not found" was
        # about 2026-10-17 and sat against September 2027 after the row rolled
        # (blind review, 2026-10-28): a flag about another date is not shown.
        if seen.get("held") and (not held or seen["held"] != held.isoformat()):
            seen = {}
        if held and held < today and not next_on_file(c, held):
            out.append({"kind": "passed", "rank": 0,
                        "says": f"ran {(today - held).days} days ago and no "
                                f"next edition is on file"})
        elif not held:
            out.append({"kind": "undated", "rank": 2,
                        "says": f"no date on file - recorded as "
                                f"{c.get('dates_confidence') or 'unknown'}"})
        elif seen.get("state") == "not found":
            other = seen.get("other_dates_on_the_page") or []
            out.append({"kind": "not_found", "rank": 1,
                        "says": "their own page no longer carries this date"
                                + (f"; it does carry {', '.join(other[:3])}"
                                   if other else "") + ". " + OK_HOLDS,
                        "other_dates": other})
        else:
            continue
        out[-1].update({
            "id": tag, "conference": c["conference"], "dates": c.get("dates"),
            "url": c.get("url"), "city": c.get("city"),
            "department": c.get("department"), "flagship": c.get("flagship"),
            "confidence": c.get("dates_confidence"),
            "source": c.get("dates_source"),
            "confirmed_state": seen.get("state"),
        })
        # HELD AT MEDIUM BY THE SCRUB: the proposal rides on the row, whose kind stays
        # passed or undated, so the scrub keeps reading it and a later high read lands
        # it. Shown only while the dates on file are not already those dates.
        m = medium.get(tag)
        if m and out[-1]["kind"] in ("passed", "undated") and m.get("dates") and \
                m["dates"] != (c.get("held_dates") if m.get("side") == "past" else c.get("dates")):
            out[-1]["medium"] = dict(m)
    # the medium-held rows first (the scrub re-sorts its own queue, scrub_dates.queue)
    out.sort(key=lambda r: (0 if r.get("medium") else 1, r["rank"], r["conference"]))
    return out


def rule(event_tag: str, outcome: str, dates: str = "", why: str = "",
         by: str = "owner") -> dict:
    """Record a decision about one event's date. Returns the stored ruling.

    outcome is one of:
      set          a date, which the caller must supply and which must parse
      unannounced  checked, and they have not published one yet
      ended        the event does not run any more
      ok           the date on file is right and the flag was noise

    NOTHING HERE TOUCHES conferences.json. The ruling is an opinion appended
    to its own file, and `conference_dates.py --apply` folds it into the
    catalogue in one place where the parse is checked - the same division the
    web admin uses, and for the same reason: a bug in the recording half must
    not be able to corrupt the catalogue.
    """
    if outcome not in ("set", "unannounced", "ended", "ok"):
        raise ValueError("outcome must be set, unannounced, ended or ok")
    if outcome == "set":
        if not parsed(dates):
            raise ValueError(
                f"{dates!r} does not read as a date. Give it the way the "
                f"catalogue writes them - 'October 17-21, 2026' - so the "
                f"calendar can place it")
    store = rulings()
    store[event_tag] = {"outcome": outcome, "dates": dates.strip() or None,
                        "why": (why or "").strip() or None,
                        "on": dt.date.today().isoformat(), "by": by}
    RULED.write_text(json.dumps(store, indent=1) + "\n")
    return store[event_tag]


def apply_rulings(rows: list | None = None) -> dict:
    """Fold recorded rulings into the catalogue. The ONE place it is edited.

    Returns a report rather than printing, so a caller can refuse to write.
    """
    rows = rows if rows is not None else load()
    ruled = rulings()
    changed, skipped = [], []
    by_tag = {(c.get("event_tag") or c["conference"]): c for c in rows}
    for tag, r in ruled.items():
        c = by_tag.get(tag)
        if not c:
            skipped.append((tag, "no such event on file"))
            continue
        if r["outcome"] == "set":
            if not parsed(r.get("dates") or ""):
                skipped.append((tag, "the ruled date no longer parses"))
                continue
            c["dates"] = r["dates"]
            c["dates_confidence"] = "owner"
            c["dates_source"] = f"ruled {r['on']} by {r['by']}"
            changed.append(tag)
        elif r["outcome"] == "unannounced":
            # THE EDITION THAT WAS HELD IS NOT ERASED WITH THE BLANK: it is
            # the edition the floor was read at, and the company page's
            # Conferences box files its exhibitors under Went to by it.
            # ONLY WHEN THE DATES ARE THE TAG'S OWN EDITION. A row that rolled
            # carries the NEXT edition's dates under its old tag (ICMA 2026,
            # September 2027): kept as "held", they booked ICMA 2026's
            # exhibitors for 2027 (blind review, 2026-10-28).
            ty = re.search(r"(20\d\d)\s*$", str(c.get("event_tag") or ""))
            was = parsed(c.get("dates") or "")
            if was and ty and was.year == int(ty.group(1)):
                c["held_dates"] = c["dates"]
                c["held_dates_source"] = c.get("dates_source")
            c["dates"] = None
            c["dates_confidence"] = "unannounced"
            c["dates_source"] = f"ruled {r['on']} by {r['by']}"
            changed.append(tag)
        elif r["outcome"] == "ended":
            c["dates_confidence"] = "ended"
            c["dates_source"] = f"ruled {r['on']} by {r['by']}"
            changed.append(tag)
        # "ok" changes nothing on purpose: the flag was noise and the row
        # simply stops being asked about.
    return {"changed": changed, "skipped": skipped, "rows": rows}


def main(argv: list | None = None, *, confirmed: list | None = None) -> int:
    """`confirmed`: confirm()-shaped answers another caller already has (the
    weekly scrub's dates stage, which asked seen_in of pages its own crawler
    read), filed with --json exactly as a --confirm --limit run's would be:
    each replaces the answer on file for its conference, the rest are kept."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--confirm", action="store_true",
                    help="also re-read each event page (slow, one fetch each)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--apply", action="store_true",
                    help="fold recorded rulings into data/conferences.json")
    ap.add_argument("--today", default="", help="YYYY-MM-DD to judge 'passed' against")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except (AttributeError, ValueError):              # pragma: no cover
        pass

    rows = load()
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()

    if a.apply:
        # THE ONE PLACE THE CATALOGUE IS EDITED. The admin appends an opinion
        # and this folds it in, so a bug in the recording half cannot corrupt
        # the file - the same division the web admin uses.
        rep = apply_rulings(rows)
        if not rep["changed"] and not rep["skipped"]:
            print("no rulings to apply. Work the Conference dates queue in "
                  "the admin first.")
            return 0
        whole = json.loads((DATA / "conferences.json").read_text())
        whole["conferences"] = rep["rows"]
        tmp = DATA / "conferences.json.tmp"
        tmp.write_text(json.dumps(whole, indent=1, ensure_ascii=False) + "\n")
        try:
            back = json.loads(tmp.read_text())
            assert len(back["conferences"]) == len(rows)
        except Exception as e:                        # noqa: BLE001
            tmp.unlink(missing_ok=True)
            print(f"refused: the result did not read back cleanly ({e})",
                  file=sys.stderr)
            return 1
        tmp.replace(DATA / "conferences.json")
        print(f"applied {len(rep['changed'])} ruling(s): "
              f"{', '.join(rep['changed'][:8])}")
        for tag, why in rep["skipped"]:
            print(f"  skipped {tag}: {why}")
        print("  build_board.py picks these up on the next run.")
        return 0
    st, un = stale(rows, today), undated(rows)

    report = {"generated": today.isoformat(), "total": len(rows),
              "stale": st, "undated": un}

    print(f"{len(rows)} conferences on file\n")
    print(f"  {len(st)} whose date has already passed:")
    for r in st[:25]:
        nxt = f"  next edition on file: {r['next_edition']}" if r.get("next_on_file") else \
              "  no next edition recorded"
        print(f"    {r['conference'][:30]:32} {r['dates'][:24]:26} "
              f"{r['days_ago']:4}d ago{nxt}")
    if not st:
        print("    none - every dated event is still ahead")
    print(f"\n  {len(un)} with no readable date, and each says why:")
    for r in un:
        print(f"    {r['conference'][:30]:32} {str(r['why'] or 'unknown'):14} "
              f"{str(r['dates'] or '')[:30]}")

    if a.confirm:
        todo = [c for c in rows if parsed(c.get("dates") or "")]
        if a.limit:
            todo = todo[:a.limit]
        print(f"\n  re-reading {len(todo)} event page(s) to confirm what we hold")
        got = []
        for c in todo:
            r = confirm(c)
            got.append(r)
            if r["state"] != "confirmed":
                print(f"    {r['state']:12} {r['conference'][:34]}")
        from collections import Counter
        print(f"\n    {dict(Counter(r['state'] for r in got))}")
        print("    'not found' is a flag, never an edit: an association runs "
              "several\n    events on one site and picking which date is THE "
              "date is judgement.")
        report["confirmed"] = got
    elif confirmed:
        report["confirmed"] = [r for r in confirmed if isinstance(r, dict) and r.get("conference")]

    if a.json:
        out = DATA / "conference_date_report.json"
        # THE CONFIRMATIONS ARE CARRIED, NEVER DROPPED (review, 2026-10-28).
        # The admin's Conference dates queue reads "not found" from this
        # block alone, and the weekly scrub ran --json with no --confirm: the
        # rewrite deleted all 20 flags and the push committed the deletion.
        # A run without --confirm keeps the block on file; a --limit run
        # replaces only the conferences it re-read.
        try:
            prior = json.loads(out.read_text()).get("confirmed") or []
        except (OSError, json.JSONDecodeError, AttributeError):
            prior = []
        fresh = {r["conference"]: r for r in report.get("confirmed") or []}
        # ...and only while it is still about the date on file: once the row
        # has another date (it rolled, or a person set one), or has left the
        # catalogue, the old answer is about nothing we hold
        now = {c["conference"]: parsed(c.get("dates") or "") for c in rows}
        kept = [r for r in prior if r.get("conference") not in fresh and r.get("conference") in now
                and (not r.get("held") or (now[r["conference"]] and
                                           now[r["conference"]].isoformat() == r["held"]))]
        if kept or fresh:
            report["confirmed"] = kept + list(fresh.values())
        out.write_text(json.dumps(report, indent=1) + "\n")
        print(f"\n  wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
