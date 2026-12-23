"""Land a conference-site read: dates, city, and a directory url. --write to land.

    python3 scripts/apply_conference_reads.py --in reads.json [--write]
    python3 scripts/apply_conference_reads.py --in reads.json --strict --require-check --unattended

A read may also carry `held_dates` (with `held_dates_source` and
`held_confidence`): the dates of the edition its floor was read at, for a row
whose next edition is unannounced. The company page's Conferences box files
that edition's exhibitors by them (2026-10-28). Refused with no source, with
held_confidence below medium, written other than "Month D-D, YYYY" (the month
in full, the catalogue's form), or in another year than the tag's.

THE INPUT IS A READ, NOT A RULING. Each row carries what a page said and the
url it was read off, so every field written here can be argued with later.

FOUR REFUSALS, and each one is a way this has gone wrong before:

  A DATE WITH NO SOURCE IS NOT WRITTEN. dates_source is the url the string was
  read off. Without it the catalogue holds a date nobody can check, and
  somebody books travel around it.

  "unreadable" IS NOT "none". A fetch that 403s or renders empty tells us
  nothing about the conference, so the row is left exactly as it was rather
  than being stamped with an absence we did not observe. This is the same rule
  scan_pagetext holds and the reason `Unknown` exists beside `None found`.

  A DIRECTORY ONLY LANDS IF THE ADVERSARIAL CHECK CONFIRMED IT. The first
  reader of IACLEA's floor counted 50 names and said "no pagination control
  was present, so 50 appears to be the whole list". The page is infinite
  scroll; it holds 99, and the read stopped at "KeyTrak" - dead on the letter
  K, the alphabetical tell. An unchecked directory url is how twenty rows in
  the admin queue came to point at association navigation.

  NOTHING OVERWRITES A FIND WITH A BLANK. A row that already carries an
  exhibitor_url keeps it unless this read confirmed a different one.

EVERY REFUSAL IS COUNTED (the weekly scrub's round 4, 2026-12-17). A read the
door could not use used to vanish: a low-confidence date, a tag the catalogue
does not hold and a file with no "events" list all printed nothing, and an
entry with no tag crashed the run halfway through its lines. Each is now a
line and a count, and --strict exits 1 when the count is not zero, so a
script that hands reads over learns the door said no. A tag read twice lands
its LAST read, as it always did by hand; the earlier one is counted refused.

A ROW HELD FOR THE OWNER IS NEVER OVERWRITTEN. A dates_note carrying "Held for
owner" (CJJ 2026's, 2026-12-15, sits after a "read ... -" prefix, so the
words are looked for anywhere in it) keeps its dates, note and city whatever
a read says; only a person's ruling moves it.

THE UNATTENDED RULES. The weekly scrub runs on GitHub with nobody watching and
always passes --require-check and --unattended; a hand read passes neither
until the owner says the rules apply to everyone (his question G1.4):

  --require-check  a date, an "unannounced", a held edition's date and a city
                   land only when `date_check` - the second reader's answer,
                   checked by code - says "confirmed" and repeats the very
                   same string.
  --unattended     dates in the catalogue's own form ("Month D-D, YYYY", the
                   month in full) and never a range that runs backwards; a
                   next edition only after the one on file and not already
                   over (a dry run once landed "February 21-24, 2026" over
                   October 3-6, 2026); "unannounced" never on a row whose
                   dates are still ahead; a held edition's dates only once it
                   has begun; a city only as "City, ST" (city_form).
                   `--today` is the day these are judged against.

THE CITY OF THE EDITION ON FILE (2026-12-23). A row whose dates rolled to the next
edition before a new edition's city was taken off the read (the rule above) kept the
city of the edition that ended: IMLA's October 2027 sat in Salt Lake City while its own
page says Denver. A read may carry `city_for`, the dates string ON FILE that its city
belongs to, with `city_source` (or `dates_source`), the page it was read off. When
`city_for` is the row's dates exactly, the read's `city` replaces the city on file; a
read that says `city_unstated: true` CLEARS it (the page does not say where that edition
is held) and the row's `city_note` says so, rather than leaving the old edition's city
beside it. A read with neither is refused (no_city): a missing city is a read that found
none, never proof the page states none. A `city_for` naming other dates, or with no
source, is refused and counted. Under
--require-check a clear needs `date_check` to say city "unstated"; under --unattended a
city is "City, ST" as everywhere. A city the door refused never turns into a clear.

--report FILE writes the counts and each refused tag with a short reason code,
so the caller can drop what was refused and compare the totals with what it
handed over. It holds tags and codes, never a page's words.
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
import admin                                                    # noqa: E402
import conference_dates                                         # noqa: E402

GOOD_DATE = ("high", "medium")
_MONTH = ("(?:January|February|March|April|May|June|July|August|September|October"
          "|November|December)")
# "June 14-17, 2026", "September 30 - October 3, 2026", "June 14, 2026"
CANON_DATES = re.compile(rf"{_MONTH} \d{{1,2}}(?:\s*[-\u2013\u2014]\s*(?:{_MONTH} )?\d{{1,2}})?, \d{{4}}")
# the same form with its parts named, to read a span's two ends
_SPAN = re.compile(rf"(?P<m1>{_MONTH}) (?P<d1>\d{{1,2}})(?:\s*[-\u2013\u2014]\s*"
                   rf"(?:(?P<m2>{_MONTH}) )?(?P<d2>\d{{1,2}}))?, (?P<y>\d{{4}})")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December")
KNOWN_CONF = GOOD_DATE + ("unannounced", "unreadable")
# THE CATALOGUE'S CITY, "City, ST": a place of letters (St. Louis, Coeur d'Alene,
# Winston-Salem) and a US state's, DC's, a territory's or a Canadian province's code.
# Under --unattended nothing else is written: a model's words after a comma once rode
# into the public catalogue as the city (round-4 review of the weekly scrub).
REGIONS = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
    "PR": "Puerto Rico", "GU": "Guam", "VI": "Virgin Islands",
    "AB": "Alberta", "BC": "British Columbia", "MB": "Manitoba", "NB": "New Brunswick",
    "NL": "Newfoundland and Labrador", "NS": "Nova Scotia", "NT": "Northwest Territories",
    "NU": "Nunavut", "ON": "Ontario", "PE": "Prince Edward Island", "QC": "Quebec",
    "SK": "Saskatchewan", "YT": "Yukon"}
_CITY = re.compile(r"(?P<place>[A-Z][A-Za-z.'\- ]{0,38}[A-Za-z.]), (?P<region>[A-Z]{2})")


def city_form(city) -> bool:
    """Is `city` written "City, ST", with ST one of REGIONS?"""
    m = _CITY.fullmatch(str(city or "").strip())
    return bool(m) and m.group("region") in REGIONS


def span(text: str) -> tuple[dt.date, dt.date] | None:
    """The first and last day of a "Month D-D, YYYY" string, or None when the
    string is not in that form, names a day the month does not have, or runs
    backwards ("October 3 - September 30, 2099" is not a range)."""
    m = _SPAN.fullmatch(str(text or "").strip())
    if not m:
        return None
    y = int(m.group("y"))
    m1 = _MONTHS.index(m.group("m1")) + 1
    m2 = _MONTHS.index(m.group("m2")) + 1 if m.group("m2") else m1
    try:
        start = dt.date(y, m1, int(m.group("d1")))
        end = dt.date(y, m2, int(m.group("d2") or m.group("d1")))
    except ValueError:
        return None
    return (start, end) if end >= start else None


def _end_on_file(c: dict) -> dt.date | None:
    """The last day of the edition on file: its span's end when the string is
    in the catalogue's form, else its first day."""
    s = span(c.get("dates") or "")
    return s[1] if s else conference_dates.parsed(c.get("dates") or "")


def held_for_owner(c: dict) -> bool:
    """A person holds this row's dates (a "Held for owner" dates_note)."""
    return "held for owner" in str(c.get("dates_note") or "").lower()


def _checked(r: dict, field: str, value) -> bool:
    """The second reader's answer, checked by code, confirms this very string."""
    chk = r.get("date_check")
    return (isinstance(chk, dict) and chk.get("verdict") == "confirmed"
            and bool(value) and str(chk.get(field) or "").strip() == str(value).strip())


def _unread_note(c: dict) -> bool:
    """The row's note says its page could not be read."""
    return "could not read" in (c.get("dates_note") or "")


def _ruled_not_a_floor(tag: str | None) -> bool:
    """A reader read the floor staged for `tag` and found nothing real on it.

    read_floor.apply writes found: false with a "reader: every one of the N
    names was the site's own text" why. The sweeper's own refusals (a page it
    could not read, too few names) are NOT this: they say nothing about
    whether the address is right, so they never let a new one in.
    """
    if not tag:
        return False
    safe = re.sub(r"[^A-Za-z0-9]+", "_", tag).strip("_")
    try:
        d = json.loads((DATA / f"exhibitors_{safe}.json").read_text())
    except (OSError, json.JSONDecodeError):
        return False
    return d.get("found") is False and str(d.get("why") or "").startswith("reader:")


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--strict", action="store_true",
                    help="exit 1 when any read or field is refused")
    ap.add_argument("--require-check", action="store_true",
                    help="dates, unannounced, held dates and a city need date_check confirmed")
    ap.add_argument("--unattended", action="store_true",
                    help="the scrub's rules: canonical, after the edition on file, not over")
    ap.add_argument("--today", default="", help="YYYY-MM-DD the rules are judged against")
    ap.add_argument("--report", default="", help="write counts and refused tags here")
    a = ap.parse_args(argv)
    now = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    today = now.isoformat()

    reads = json.loads(pathlib.Path(a.src).read_text())
    refused: list[dict] = []           # {tag, why}: what the door said no to
    lines: list[str] = []
    dated = placed = floors = skipped = disputed = 0
    unann = unread = held_n = same = 0

    def no(tag, why: str, line: str) -> None:
        nonlocal skipped
        skipped += 1
        refused.append({"tag": str(tag or "")[:120], "why": why})
        lines.append(f"  {str(tag or '(no tag)')[:38]:38} {line}")

    if isinstance(reads, dict):
        if not isinstance(reads.get("events"), list):
            no("", "no_events_list", 'REFUSED - the file holds no "events" list')
            reads = []
        else:
            reads = reads["events"]
    elif not isinstance(reads, list):
        no("", "not_a_list", "REFUSED - the file is not a list of reads")
        reads = []

    path = DATA / "conferences.json"
    doc = json.loads(path.read_text())
    rows = doc.get("conferences", doc) if isinstance(doc, dict) else doc
    known = {c.get("event_tag") for c in rows if c.get("event_tag")}

    by_tag: dict = {}
    for i, r in enumerate(reads):
        if not isinstance(r, dict):
            no("", "not_a_read", f"REFUSED - entry {i + 1} is not a read")
        elif not isinstance(r.get("tag"), str) or not r["tag"].strip():
            no("", "no_tag", f"REFUSED - entry {i + 1} names no tag")
        elif r["tag"] not in known:
            no(r["tag"], "unknown_tag", "REFUSED - not a tag in the catalogue")
        elif r["tag"] in by_tag:
            # THE LAST READ OF A TAG STANDS, as it always did by hand (a corrected read
            # appended after the first); the earlier one is counted, so --strict says no
            no(r["tag"], "second_read", "REFUSED - an earlier read of a tag read twice; the last stands")
            by_tag[r["tag"]] = r
        else:
            by_tag[r["tag"]] = r

    for c in rows:
        r = by_tag.get(c.get("event_tag"))
        if not r:
            continue
        tag = c["event_tag"]
        what = []
        conf = str(r.get("dates_confidence") or "").lower()

        def say_no(why: str, line: str) -> None:
            nonlocal skipped
            skipped += 1
            refused.append({"tag": tag[:120], "why": why})
            what.append(line)

        dates_side = bool(r.get("dates") or conf or r.get("held_dates") or r.get("city")
                          or r.get("city_for"))
        if dates_side and held_for_owner(c):
            # NOTHING A READ SAYS MOVES A ROW A PERSON IS HOLDING. Its dates,
            # note and city wait for the ruling; a directory read still lands.
            say_no("held_for_owner", "dates REFUSED - the row is held for the owner")
            r = {k: v for k, v in r.items() if k in ("tag", "directory_url", "check",
                                                      "names_visible")}
            conf = ""

        # THE UNATTENDED RULES, asked before anything moves (see the docstring)
        if r.get("dates") and conf in GOOD_DATE and r.get("dates_source"):
            s = span(r["dates"]) if a.unattended else None
            if a.require_check and not _checked(r, "dates", r["dates"]):
                say_no("not_checked", "dates REFUSED - no second reader confirmed this string")
                r = {**r, "dates": None}
            elif a.unattended and not s:
                say_no("not_canonical", f"dates REFUSED - {r['dates']!r} is not written "
                                        f"\"Month D-D, YYYY\" with the month in full, or runs backwards")
                r = {**r, "dates": None}
            elif a.unattended and _end_on_file(c) and s[0] <= _end_on_file(c):
                say_no("not_after_on_file", f"dates REFUSED - {r['dates']!r} is not after the "
                                            f"edition on file")
                r = {**r, "dates": None}
            elif a.unattended and s[1] < now:
                say_no("already_over", f"dates REFUSED - {r['dates']!r} is already over")
                r = {**r, "dates": None}
        if conf == "unannounced":
            if a.require_check and not _checked(r, "dates", "unannounced"):
                say_no("not_checked", "unannounced REFUSED - no second reader confirmed it")
                conf = ""
            elif a.unattended and _end_on_file(c) and _end_on_file(c) >= now:
                say_no("still_ahead", "unannounced REFUSED - the row's dates are still ahead")
                conf = ""

        new_edition = False
        if r.get("dates") and conf in GOOD_DATE and r.get("dates_source"):
            if c.get("dates") != r["dates"]:
                was = conference_dates.parsed(c.get("dates") or "")
                now_d = conference_dates.parsed(r["dates"])
                new_edition = bool(was and now_d and was.year != now_d.year)
                c["dates"] = r["dates"]
                # A DATE READ OFF THEIR PAGE ANSWERS THE NOTE. "No next edition
                # announced" left beside the date it was waiting for says both.
                c.pop("dates_note", None)
                c["dates_source"] = r["dates_source"]
                c["dates_confidence"] = conf
                c["dates_checked_on"] = today
                # THE EDITION THE DATES NOW DESCRIBE. next_edition holds its
                # year ("2026", "2026 Fall Meeting"); left alone, a 2027 date
                # sat under "2026" and the row read as one edition while
                # saying another. The year follows the date it was read with.
                held = conference_dates.parsed(r["dates"])
                ne = str(c.get("next_edition") or "")
                m = re.search(r"20\d\d", ne)
                if held and not m:
                    c["next_edition"] = str(held.year)
                elif held and int(m.group(0)) != held.year:
                    c["next_edition"] = ne.replace(m.group(0), str(held.year), 1)
                dated += 1
                what.append(f"dates={r['dates']!r}")
            elif c.get("dates_checked_on") != today or _unread_note(c):
                # A READ THAT CONFIRMS IS STILL A READ. The page states the
                # dates already on file, so nothing changes but the fact that
                # somebody looked and when - without this stamp a confirmed
                # row kept reading "never checked" and the next pass paid to
                # read it again (97 of 139 rows, 2026-10-15).
                c["dates_checked_on"] = today
                if not c.get("dates_source"):
                    c["dates_source"] = r["dates_source"]
                    c["dates_confidence"] = conf
                # AND IT ANSWERS "COULD NOT READ". Fourteen rows kept a note
                # saying their page turned the crawler away after a reader in
                # a browser had read the same dates off it (2026-10-20); the
                # row said both. A note about some other thing stays.
                if _unread_note(c):
                    c.pop("dates_note", None)
                same += 1
                what.append("dates confirmed as on file")
        elif r.get("dates") and not r.get("dates_source"):
            say_no("no_source", "dates REFUSED - no source url")
        elif conf == "unreadable":
            # Recorded so the next run does not re-spend the fetch, and so the
            # row says WHY it is still blank rather than looking unattempted.
            c["dates_note"] = (f"read {today}: could not read a next-edition "
                               f"date - {str(r.get('note') or r.get('directory_note') or '')[:160]}")
            unread += 1
            what.append("unreadable, noted")
        elif conf == "unannounced":
            # THE SITE READ FINE AND SAYS NOTHING ABOUT A NEXT EDITION. The
            # date on file stays (it is the last edition, labelled past), and
            # the row says when somebody looked and what they saw, so the
            # next pass starts from that rather than from nothing.
            c["dates_note"] = (f"read {today}: no next edition announced on the "
                               f"organisation's site - {str(r.get('note') or '')[:160]}")
            c["dates_checked_on"] = today
            unann += 1
            what.append("unannounced, noted")
        elif r.get("dates") and conf not in GOOD_DATE:
            # A LOW OR UNNAMED CONFIDENCE IS A REFUSAL, NOT A SILENCE: it used
            # to print nothing, and the reads handed over did not add up.
            say_no("low_confidence", f"dates REFUSED - confidence {conf or 'none'!r} is not "
                                     f"high or medium")
        elif conf and conf not in KNOWN_CONF:
            say_no("low_confidence", f"dates REFUSED - confidence {conf!r} is not one the door knows")

        # THE EDITION THE FLOOR WAS READ AT (2026-10-28). A chapter row is
        # promoted with no dates, and an "unannounced" read answers the next
        # edition, so the dates of the one the companies were at were never
        # kept and the company page's box could not say they went. A read may
        # carry them as `held_dates`, off the organiser's page like any date:
        # with its source, high or medium, and in the tag's own year.
        if r.get("held_dates") and not c.get("dates"):
            hp = conference_dates.parsed(r["held_dates"])
            ty = re.search(r"(20\d\d)\s*$", str(c.get("event_tag") or ""))
            hsrc = r.get("held_dates_source") or r.get("dates_source")
            hs = span(r["held_dates"])
            if not hsrc:
                say_no("no_source", "held_dates REFUSED - no source url")
            elif str(r.get("held_confidence") or "").lower() not in GOOD_DATE:
                # its OWN confidence: a high next-edition confidence on dates
                # that did not land once let a low held read through (review)
                say_no("low_confidence", "held_dates REFUSED - held_confidence is not high or medium")
            elif not CANON_DATES.fullmatch(str(r["held_dates"]).strip()):
                # the catalogue's own form, which the app's calRange reads; an
                # "Aug. 30 - Sept. 2" the static page read and the app did not
                # put one edition in two groups (review)
                say_no("not_canonical", f"held_dates REFUSED - {r['held_dates']!r} is not written "
                                        f"\"Month D-D, YYYY\" with the month in full")
            elif not hp or (ty and hp.year != int(ty.group(1))):
                say_no("not_the_tags_edition", f"held_dates REFUSED - {r['held_dates']!r} is not "
                                               f"the tag's edition")
            elif a.require_check and not _checked(r, "held_dates", r["held_dates"]):
                say_no("not_checked", "held_dates REFUSED - no second reader confirmed this string")
            elif a.unattended and (not hs or hs[0] > now):
                say_no("not_begun", f"held_dates REFUSED - {r['held_dates']!r} runs backwards "
                                    f"or has not begun")
            elif c.get("held_dates") != r["held_dates"]:
                c["held_dates"] = r["held_dates"]
                c["held_dates_source"] = hsrc
                held_n += 1
                what.append(f"held_dates={r['held_dates']!r}")

        city = r.get("city")
        city_refused = False
        if city and a.require_check and not _checked(r, "city", city):
            say_no("not_checked", "city REFUSED - no second reader gave the same city")
            city, city_refused = None, True
        elif city and a.unattended and not city_form(city):
            say_no("city_form", 'city REFUSED - not written "City, ST" with a state or province code')
            city, city_refused = None, True
        if r.get("city_for") is not None and not new_edition and not city_refused:
            # THE CITY OF THE EDITION ON FILE (see the docstring): set when the page
            # states it, cleared when it does not, never left as the last edition's
            src = r.get("city_source") or r.get("dates_source")
            if str(r["city_for"]).strip() != str(c.get("dates") or "").strip():
                say_no("city_for_other_edition", "city REFUSED - the read's city is for other "
                                                 "dates than the edition on file")
            elif not src:
                say_no("no_source", "city REFUSED - no source url")
            elif city:
                if c.get("city") != city:
                    was_city = c.get("city")
                    c["city"] = city
                    placed += 1
                    what.append(f"city={city!r} (the edition on file's; was {was_city!r})")
                c["city_source"] = src
                c.pop("city_note", None)
            elif r.get("city_unstated") is not True:
                # A CLEAR IS SAID, NEVER INFERRED. A read that simply carries no
                # `city` is a read that did not find one, not a page that states
                # none: NASRO's 2027 page says Nashville, and a read without the
                # city cleared it (12-23 review). Only `city_unstated: true` clears.
                say_no("no_city", "city REFUSED - no city, and the read does not say "
                                  "(city_unstated) the page states none")
            elif a.require_check and not _checked(r, "city", "unstated"):
                say_no("not_checked", "city clear REFUSED - no second reader said the page states none")
            else:
                if c.get("city"):
                    what.append(f"city cleared (was {c['city']!r}): the page does not state it")
                    placed += 1
                c["city"] = None
                c["city_source"] = src
                c["city_note"] = (f"read {today}: the organiser's page does not state where the "
                                  f"{c.get('dates')} edition is held")
            city = None                      # spent: the rules below are for a new edition
        if new_edition:
            # A NEW EDITION IS SOMEWHERE ELSE. The city on file is where the
            # edition that ended was held; kept beside next year's dates it
            # says ASBO 2027 is in Pittsburgh when its own page says Phoenix.
            # The read's city is the new edition's, and a read that names none
            # leaves the row with none rather than with last year's.
            if c.get("city") != (city or None):
                c["city"] = city or None
                placed += 1
                what.append(f"city={c['city']!r} (the new edition's)")
        elif city and not c.get("city"):
            c["city"] = city
            placed += 1
            what.append(f"city={city!r}")

        chk = (r.get("check") or {}).get("verdict")
        n = (r.get("check") or {}).get("names_seen") or r.get("names_visible")
        if r.get("directory_url") and chk == "confirmed":
            held = c.get("exhibitor_url")
            if not held:
                c["exhibitor_url"] = r["directory_url"]
                c["exhibitor_url_source"] = (
                    f"read {today}, confirmed by a second reader: "
                    f"{n} company names visible")
                floors += 1
                what.append(f"FLOOR FOUND ({n} names)")
            elif held.rstrip("/") != r["directory_url"].rstrip("/") \
                    and _ruled_not_a_floor(c.get("event_tag")):
                # THE URL ON FILE IS NOT A FIND. A reader already read the
                # floor staged from it and ruled every name the site's own
                # navigation ("this page is not a floor"), so there is no real
                # find for a second answer to replace - only a menu, and a
                # confirmed list one click away from it. Vermont League's row
                # pointed at a page whose 121 names were "Advocacy Chat" and
                # "Dental Insurance" while its Business Alliance members sat
                # behind a link (2026-10-20). The old address is kept.
                c["exhibitor_url_was"] = held
                c["exhibitor_url"] = r["directory_url"]
                c["exhibitor_url_source"] = (
                    f"read {today}, confirmed by a second reader: {n} company "
                    f"names visible; replaces {held}, which a reader ruled not a floor")
                c.pop("exhibitor_url_candidate", None)
                c.pop("exhibitor_url_candidate_note", None)
                floors += 1
                what.append(f"FLOOR REPLACED ({n} names; the old one was ruled not a floor)")
            elif held.rstrip("/") != r["directory_url"].rstrip("/"):
                # A SECOND ANSWER IS NOT A CORRECTION. The url on file may be
                # one of the twenty the admin queue already flags as pointing
                # at association navigation - but it may equally be the right
                # one, and this read cannot tell. Overwriting on a machine's
                # say-so is how a real find gets replaced by a worse one; so
                # the candidate is recorded BESIDE it, with the name count
                # that argues for it, and a person rules. Same shape as
                # candidate_url in find_event_directories.
                c["exhibitor_url_candidate"] = r["directory_url"]
                c["exhibitor_url_candidate_note"] = (
                    f"read {today}: a second reader confirmed {n} company "
                    f"names here. The url on file is {held} - rule which.")
                disputed += 1
                what.append(f"SECOND FLOOR ({n} names) - queued against the "
                            f"one on file")
        elif r.get("directory_url") and chk != "confirmed":
            say_no("directory_unconfirmed", f"directory REFUSED - second reader said {chk!r}")

        if what:
            lines.append(f"  {tag[:38]:38} {'; '.join(what)}")

    print(f"{len(reads)} read(s) against the catalogue")
    print("\n".join(lines))
    print(f"\n  {dated} date(s), {placed} city(ies), {floors} exhibitor "
          f"directory(ies), {disputed} queued against a url on file, "
          f"{skipped} field(s) refused")
    print(f"  {unann} unannounced, {unread} unreadable, {held_n} held edition date(s), "
          f"{same} confirmed as on file")

    if a.report:
        pathlib.Path(a.report).write_text(json.dumps({
            "reads": len(reads), "dated": dated, "placed": placed, "floors": floors,
            "disputed": disputed, "refused": skipped, "unannounced": unann,
            "unreadable": unread, "held_dates": held_n, "confirmed": same,
            "refusals": refused}, indent=1) + "\n")

    if a.strict and skipped:
        print(f"\n  REFUSED {skipped} field(s) under --strict; nothing written.")
        return 1
    if not a.write:
        print("\n  LOOKED ONLY. --write to land it.")
        return 0

    out = {**doc, "conferences": rows} if isinstance(doc, dict) else rows
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    json.loads(tmp.read_text())          # it parses or nothing moves
    tmp.replace(path)
    print(f"  written to {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
