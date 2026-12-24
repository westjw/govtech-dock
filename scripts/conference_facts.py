#!/usr/bin/env python3
"""What a seller needs to get on a conference floor, read off the organiser's pages.

    python3 scripts/conference_facts.py brief --out brief.json    # what needs reading
    python3 scripts/conference_facts.py apply --in reads.json     # look only
    python3 scripts/conference_facts.py apply --in reads.json --write --by agent:conf-facts-2026-10-27

Owner, 2026-10-27: "what other info can we take and include on the page?
including links to their stuff? costs?" - and, of four kinds offered, all
four: COSTS (attendee registration, booth and sponsorship prices), EXHIBITOR
LINKS (prospectus, booth sign-up, floor plan, exhibit sales contact),
DEADLINES (early-bird, exhibitor, speakers, hotel), and WHO ATTENDS (stated
attendance and audience, whether a vendor may come without a booth, the
organiser). Collected by the weekly conference scrub.

EVERY FACT IS A READ, NEVER A GUESS, and carries the page it was read off
and the words that say it. A price changes every year, so every read carries
the EDITION it is for and the day it was read, and the page prints both.

THE DOOR REFUSES, item by item, saying why:
  - a source that is not an http(s) address;
  - a fact with no quote, or a cost whose figure is not in its quote: a
    number nobody can find on the page is a number we made;
  - a cost with no currency marker ("$", "USD", "EUR", a pound or euro sign);
  - a deadline that is not a real YYYY-MM-DD date;
  - a link kind we do not know, or a link that is not http(s);
  - a whole read the second reader did not confirm (`confirmed` true);
  - a read for an older edition than the one on file.
A read REPLACES the conference's facts as a whole when it lands, so a price
from last year's prospectus never sits beside this year's.

THE WEEKLY SCRUB READS THEM TOO (scripts/scrub_facts.py, round 5 of the move to
GitHub Actions, 2026-12-17), through apply_reads() - the same door as data, which
apply() prints as it always printed - with `strict` on: a cost's every figure a sum
its quote states WITH ITS CURRENCY MARK (never a booth's 10x10, a date's day, the
year or a head count), in a quote of a sentence holding every word of what it is
for; a deadline's month and day in its quote and every year there its own (a quote
with no year is held); who attends and the organiser only in the quote's own words,
and attendance only a head count the quote gives (never a year or a date's day). A
hand read meets the door it always met until the owner rules on G1.4. The brief
compares editions as YEARS.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import pathlib
import re
import sys
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
DATA = ROOT / "data"
FILE = "conference_facts.json"
LINK_KINDS = {
    "prospectus": "Exhibitor prospectus",
    "booth": "Book a booth",
    "floor_plan": "Floor plan",
    "exhibit_contact": "Exhibit sales contact",
    "registration": "Register to attend",
}
CURRENCY = re.compile(r"\$|\bUSD\b|\bEUR\b|€|£|\bGBP\b|\bCAD\b", re.I)
STALE_DAYS = 120

# THE RULES A READER IS HELD TO, split in two (the weekly scrub on GitHub Actions,
# round 5, 2026-12-17). READING_RULES is what every reader of these pages is told, a
# hand agent and the scrub's two readers alike. The FETCH line is the hand agent's
# alone: the scrub fetches the pages itself (scripts/scrub_facts.py) and sends them.
# HAND_EDITION is the hand agent's alone too: the scrub never takes an edition from the
# catalogue when a page gives no year (critique 12: "nothing guessed", the edition
# included), it holds the read. RULES is the hand brief's text exactly as it was.
INTRO = """You are reading a government-sector conference's OWN website for what a seller
needs to get on its floor. """
FETCH = """Read only the organiser's pages (the event site, its
exhibitor/sponsor pages, its registration page, a prospectus PDF it links), using
`python3 scripts/read_page.py <url>` from the repo (it honours robots.txt; at most 12
pages per conference; never any other way of fetching). """
HAND_SHAPE = """For each conference return:
  {"tag", "edition": "<the year the facts are for>",
   "costs": [{"what": "Attendee registration, member, early-bird", "amount": "$595",
              "quote": "<the words on the page that state it>", "source": "<url>"}],
   "links": [{"kind": "prospectus|booth|floor_plan|exhibit_contact|registration",
              "url": "<url>", "source": "<page that links it>"}],
   "deadlines": [{"what": "Early-bird registration ends", "date": "YYYY-MM-DD",
                  "quote": "...", "source": "<url>"}],
   "audience": {"attendance": "<as stated, e.g. 6,000+ attendees>",
                "who": "<who attends, in the organiser's words>",
                "vendors": "<whether a vendor may attend without exhibiting, as stated>",
                "organiser": "<the organising association>",
                "quote": "...", "source": "<url>"},
   "unread": "<why, if the site would not answer or says nothing>"}
"""
READING_RULES = """copy amounts and dates exactly as the page states them; a figure must appear in
its quote; no estimates, no ranges you built, no prices from a third-party site"""
HAND_EDITION = """; if the
page gives no year, the edition is the conference's next date on file"""
HAND_CLOSE = """. Leave a field
out rather than guess. A second reader then checks every item against the page and
marks the read "confirmed": true only if all of it holds."""
RULES = INTRO + FETCH + HAND_SHAPE + "Rules: " + READING_RULES + HAND_EDITION + HAND_CLOSE

# THE SCRUB'S STRICTER DOOR (check_read's `strict`, round 5). The owner has not ruled on
# G1.4 (whether hand reads are held to it too), so only the unattended scrub passes it;
# a hand agent's read meets the door it always met. What the confirming agent was the
# only guard against, code now refuses (the facts map, 2026-12-16: "$1,010" landed
# against "A 10x10 booth is $2,950." by digit substring; a deadline against "Early bird
# ends soon"; "50,000 attendees" against "Join us in Chicago").
MIN_COST_QUOTE = 25            # characters: promote_cards.MIN_QUOTE, a sentence and not a bare "$595"
_NUM = r"\d+(?:,\d{3})*(?:\.\d+)?"
_NUMBER = re.compile(_NUM)
# A SUM, as a page states one: a number with a currency mark before it ("$2,950", "US$ 2,950",
# "EUR 1,200", a pound or euro sign) or a currency's name after it ("2,950 USD"). The 10 of
# a "10x10" booth, a date's 15, the year 2099 and a head count of 500 are numbers, not sums
# (round-5 review: "$10" landed against "A 10x10 exhibit booth ... is $2,950").
_MONEY = re.compile(rf"(?:\$|€|£|\b(?:USD|EUR|GBP|CAD)\b)\s?({_NUM})|({_NUM})\s?(?:USD|EUR|GBP|CAD)\b", re.I)
# a year: four digits, never part of a sum or a longer number ("$2,099", "12,099"); a
# comma after it is a sentence's ("March 1, 2099, at noon"), one before a digit is a
# number's ("2099,500")
_YEAR = re.compile(r"(?<![\d$,.])((?:19|20)\d\d)(?!\d|,\d)")
_STOP = {"the", "and", "for", "per", "with", "each", "all", "any", "one", "not", "from", "are", "its", "our",
         "your", "this", "that", "who", "may", "can", "will", "has", "have", "into", "than", "off", "out"}
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september",
           "october", "november", "december")


def http(url) -> bool:
    try:
        p = urllib.parse.urlsplit(str(url or ""))
    except ValueError:
        return False
    return p.scheme in ("http", "https") and bool(p.netloc)


def digits(s: str) -> str:
    return re.sub(r"[^0-9]", "", s or "")


def _whole(n: str) -> str:
    n = n.replace(",", "")
    if "." in n:
        n = n.rstrip("0").rstrip(".")
    return n.lstrip("0") or "0"


def numbers(s) -> set:
    """Every number in `s` as a whole number ("$2,950.00" is 2950, "10x10" is 10 twice):
    "$1,010" is not in "A 10x10 booth is $2,950." though its digits are."""
    return {_whole(m.group(0)) for m in _NUMBER.finditer(str(s or ""))}


def money(s) -> set:
    """Every SUM in `s` (_MONEY: a number with its currency mark) as a whole number:
    "A 10x10 booth is $2,950." states 2950 and no other sum, so "$10" is not in it."""
    return {_whole(m.group(1) or m.group(2)) for m in _MONEY.finditer(str(s or ""))}


def counts(s) -> set:
    """The numbers in `s` that can be a HEAD COUNT: every number but a sum, a year, a
    date's day ("March 15", "15 March", "3/15"), a time and a size ("10x10"). "2099
    attendees" is not in "the 2099 Gamma Expo", nor "15 attendees" in "closes March 15"."""
    t = _MONEY.sub(" ", str(s or ""))
    t = re.sub(r"\b\d+\s?[x×]\s?\d+\b", " ", t, flags=re.I)
    t = _YEAR.sub(" ", t)
    names = "|".join(sorted({m for full in _MONTHS for m in (full, full[:3])} | {"sept"}, key=len, reverse=True))
    t = re.sub(rf"\b(?:{names})\.?,?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:\s*[-–]\s*\d{{1,2}})?\b", " ", t, flags=re.I)
    t = re.sub(rf"\b\d{{1,2}}(?:st|nd|rd|th)?(?:\s*[-–]\s*\d{{1,2}}(?:st|nd|rd|th)?)?\s+(?:of\s+)?(?:{names})\b", " ",
               t, flags=re.I)
    t = re.sub(r"\b\d{1,2}[:/]\d{1,2}(?:[:/]\d{2,4})?\b", " ", t)
    return numbers(t)


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith("s") else w


def content_words(s) -> set:
    """The words of `s` that say something (three letters or more, not a stop word),
    folded and singular."""
    return {_stem(w) for w in re.findall(r"[a-z0-9]+", str(s or "").lower()) if len(w) >= 3 and w not in _STOP}


def says_words(quote, s) -> bool:
    """Does `quote` carry a content word of `s`?"""
    return bool(content_words(s) & content_words(quote))


def all_words_in(s, quote) -> bool:
    """Is every content word of `s` in `quote`? (A field with none is not.)"""
    want = content_words(s)
    return bool(want) and want <= content_words(quote)


def years(quote) -> set:
    """The four-digit years `quote` names (never a price such as "$2025")."""
    return {int(y) for y in _YEAR.findall(str(quote or ""))}


def date_in(quote, day: dt.date) -> bool:
    """Does `quote` hold `day`'s month AND day: "March 1", "Mar. 1st", "1 March", "3/1",
    "2027-03-01"? (The year is years()'s to say.)"""
    q = str(quote or "")
    full = _MONTHS[day.month - 1]
    names = "|".join(dict.fromkeys([full, full[:3]] + (["sept"] if day.month == 9 else [])))
    d = rf"0?{day.day}(?:st|nd|rd|th)?"
    pats = (rf"\b(?:{names})\.?,?\s+{d}(?!\d)\b",
            rf"(?<![\d/.-]){d}\s+(?:of\s+)?(?:{names})\b",
            rf"(?<![\d/.-])0?{day.month}/0?{day.day}(?:/(?:\d{{4}}|\d{{2}}))?(?![\d/])",
            rf"(?<!\d){day.year}-{day.month:02d}-{day.day:02d}(?!\d)")
    return any(re.search(pat, q, re.I) for pat in pats)


_SPACES = re.compile(r"\s+")
# what may stand between two sums in an amount: a separator, and nothing a reader wrote
_BETWEEN = re.compile(r"(?:[\s/,;&+\u2013\u2014-]|\b(?:to|or|and|US|USD|CAD|EUR|GBP)\b)*", re.I)


def amount_is_the_pages(amount, quote) -> bool:
    """Is `amount` made of the sums its quote states, each as the quote writes it
    (_MONEY's span, spaces aside), with only separators between them (_BETWEEN)?"""
    a, q = _SPACES.sub(" ", str(amount or "")).strip(), _SPACES.sub(" ", str(quote or ""))
    spans = [m.group(0) for m in _MONEY.finditer(a)]
    if not spans or any(sp not in q for sp in spans):
        return False
    rest = _MONEY.sub(" ", a)
    return bool(_BETWEEN.fullmatch(rest))


def cost_problem(c: dict) -> tuple[str, str]:
    """(a code, why) a cost does not hold under the scrub's door, or ("", ""): THE ONE RULE
    the scrub grounds a cost by and its door checks (round-5 review: the two disagreed, and
    one cost the door refused voided a whole Sunday's facts).
      figure: a currency mark in the amount, and every number of the amount a SUM its
        quote states (money(): never a booth's 10x10, a date's day, the year or a count);
      short_quote: a quote of a sentence (MIN_COST_QUOTE), not a bare "$595";
      not_what: EVERY word of what it is for in the quote ("Exhibit booth, member" is
        not "Attendee registration for members is $595").
    A sum the quote states in another order or beside another ("$2,950 / $3,400" against
    "$3,400 for non-members and $2,950 for members") holds: a digit substring was never
    the scrub's test.
      amount_words: the AMOUNT IS THE PAGE'S SUMS AND NOTHING ELSE (whole-scrub review,
        2026-12-17): each sum in it copied as its quote writes it, with only a separator
        between them ("/", "-", "to", "or"); "$2,950 (my guess)" and "$2,950 via <a
        name>" are a reader's words, never filed."""
    what, amount, quote = (str(c.get(k) or "").strip() for k in ("what", "amount", "quote"))
    if not CURRENCY.search(amount) or not money(amount) or not numbers(amount) <= money(quote):
        return "figure", "its figure is not a sum its quote states with its currency mark"
    if not amount_is_the_pages(amount, quote):
        return "amount_words", "its amount carries words of its own beside the sums its quote states"
    if len(quote) < MIN_COST_QUOTE:
        return "short_quote", (f"its quote is under {MIN_COST_QUOTE} characters: a bare figure says nothing of "
                               f"what it is for")
    if not all_words_in(what, quote):
        return "not_what", "its quote does not say what it is for in its own words"
    return "", ""


def strict_cost(c: dict) -> str:
    """Why a cost does not hold under the scrub's door (cost_problem), or ""."""
    return cost_problem(c)[1]


def strict_deadline(d: dict) -> tuple[str, bool]:
    """(why a deadline does not hold under the scrub's door, or ""; whether it is HELD
    for the owner rather than refused): its month and day in its quote, every year in it
    the date's own, and (whole-scrub review, 2026-12-17) every word of what it is for in
    it, as a cost's (a "what" given and none of whose words the quote says is a reader's
    own; one left out is check_read's to refuse). A quote with no year at all is held
    (G2.4)."""
    try:
        day = dt.date.fromisoformat(str(d.get("date") or ""))
    except ValueError:
        return "its date is not YYYY-MM-DD", False
    quote = str(d.get("quote") or "")
    if not date_in(quote, day):
        return "its quote does not hold its month and day", False
    what = str(d.get("what") or "").strip()
    if what and not all_words_in(what, quote):
        return "its quote does not say what it is for in its own words", False
    ys = years(quote)
    if not ys:
        return "its quote names no year: held for the owner (G2.4)", True
    if ys != {day.year}:
        return "its quote names another year than its date's", False
    return "", False


def strict_audience(a: dict) -> tuple[dict, list]:
    """(the audience's fields the scrub's door keeps, why each other was dropped):
    attendance only with every figure a HEAD COUNT its quote gives (counts(): never a
    year or a date's day) AND every word of it in the quote (whole-scrub review,
    2026-12-17: "6,000 attendees, counted by <a name>" kept its figure and filed the
    rest); who attends, whether a vendor may come and the organiser only when the quote
    says so in their words."""
    quote = str(a.get("quote") or "")
    keep, why = {}, []
    att = str(a.get("attendance") or "").strip()
    if att:
        if (not numbers(att) or numbers(att) <= counts(quote)) and all_words_in(att, quote):
            keep["attendance"] = att
        else:
            why.append("attendance is not in its quote")
    for k in ("who", "vendors", "organiser"):
        v = str(a.get(k) or "").strip()
        if v:
            if all_words_in(v, quote):
                keep[k] = v
            else:
                why.append(f"{k} is not in its quote")
    return keep, why


def check_read(r: dict, on_file: dict | None, strict: bool = False) -> tuple[dict | None, list]:
    """(the facts to store, or None) and the refusals, item by item.

    THE REPOSITORY IS PUBLIC: every text field passes privacy.redact before
    it is kept, as proposal ingest does, so an exhibit-sales mailbox read off
    a page never lands in a tracked file (and a mailto: link is refused as
    not http(s)). An address is unescaped once: a page's "&amp;" is "&".

    `strict`: the weekly scrub's door (strict_cost, strict_deadline,
    strict_audience), which the scrub always asks for and a hand read does not
    until the owner rules on G1.4. A refusal never prints an item's quote."""
    import privacy
    r = privacy.redact_deep(r)
    for group in ("costs", "links", "deadlines"):
        for item in r.get(group) or []:
            for k in ("url", "source"):
                if item.get(k):
                    item[k] = html.unescape(str(item[k]))
    if (r.get("audience") or {}).get("source"):
        r["audience"]["source"] = html.unescape(str(r["audience"]["source"]))
    bad = []
    tag = r.get("tag")
    if not r.get("confirmed"):
        return None, [f"{tag}: the second reader did not confirm this read"]
    edition = str(r.get("edition") or "").strip()
    if not re.fullmatch(r"20\d\d", edition):
        return None, [f"{tag}: edition {edition!r} is not a year"]
    if on_file and str(on_file.get("edition") or "") > edition:
        return None, [f"{tag}: a {edition} read is older than the {on_file['edition']} on file"]
    out = {"edition": edition, "costs": [], "links": [], "deadlines": [], "audience": None}
    for c in r.get("costs") or []:
        what, amount, quote, src = (str(c.get(k) or "").strip() for k in ("what", "amount", "quote", "source"))
        if not (what and amount and quote):
            missing = ", ".join(k for k, v in (("what", what), ("amount", amount), ("quote", quote)) if not v)
            bad.append(f"{tag}: a cost needs what, amount and quote (it has no {missing})"); continue
        if not http(src):
            bad.append(f"{tag}: cost {what!r} has no http(s) source"); continue
        if not CURRENCY.search(amount) or not digits(amount):
            bad.append(f"{tag}: {amount!r} carries no currency and figure"); continue
        # the hand door's figure test; the strict door's is cost_problem's sums, which
        # replace it (a digit substring refused "$2,950 / $3,400" against "$3,400 ... $2,950")
        if not strict and digits(amount) not in digits(quote):
            bad.append(f"{tag}: {amount!r} is not in its quote"); continue
        why = strict and strict_cost(c)
        if why:
            bad.append(f"{tag}: cost {amount!r}: {why}"); continue
        out["costs"].append({"what": what[:120], "amount": amount[:60], "quote": quote[:300], "source": src})
    seen = set()
    for ln in r.get("links") or []:
        kind, url, src = (str(ln.get(k) or "").strip() for k in ("kind", "url", "source"))
        if kind not in LINK_KINDS:
            bad.append(f"{tag}: link kind {kind!r} is not one of {', '.join(LINK_KINDS)}"); continue
        if not http(url) or (src and not http(src)):
            bad.append(f"{tag}: the {kind} link is not an http(s) address"); continue
        if (kind, url) in seen:
            continue
        seen.add((kind, url))
        out["links"].append({"kind": kind, "url": url, "source": src or url})
    for d in r.get("deadlines") or []:
        what, date, quote, src = (str(d.get(k) or "").strip() for k in ("what", "date", "quote", "source"))
        try:
            dt.date.fromisoformat(date)
        except ValueError:
            bad.append(f"{tag}: deadline {what!r} date {date!r} is not YYYY-MM-DD"); continue
        if not (what and quote) or not http(src):
            bad.append(f"{tag}: deadline {what!r} needs what, quote and an http(s) source"); continue
        why = strict and strict_deadline(d)[0]
        if why:
            bad.append(f"{tag}: deadline {date}: {why}"); continue
        out["deadlines"].append({"what": what[:120], "date": date, "quote": quote[:300], "source": src})
    out["deadlines"].sort(key=lambda d: d["date"])
    a = r.get("audience") or {}
    fields = {k: str(a.get(k) or "").strip()[:300] for k in ("attendance", "who", "vendors", "organiser")}
    if strict and any(fields.values()):
        kept, why = strict_audience(a)
        bad += [f"{tag}: who attends: {w}" for w in why]
        fields = {k: (v if k in kept else "") for k, v in fields.items()}
    if any(fields.values()):
        if not str(a.get("quote") or "").strip() or not http(a.get("source")):
            bad.append(f"{tag}: who attends needs a quote and an http(s) source")
        else:
            out["audience"] = {**{k: v for k, v in fields.items() if v},
                               "quote": str(a["quote"]).strip()[:300], "source": a["source"]}
    if not (out["costs"] or out["links"] or out["deadlines"] or out["audience"]):
        return None, bad + [f"{tag}: nothing in this read survived the door"]
    return out, bad


def read_json(name: str, default):
    p = DATA / name
    return json.loads(p.read_text()) if p.exists() else default


def catalogue() -> list:
    """data/conferences.json's rows ({"note", "conferences": [...]})."""
    cat = read_json("conferences.json", {})
    return cat.get("conferences", []) if isinstance(cat, dict) else cat


# CONFERENCES A PERSON HOLDS (whole-scrub review, 2026-12-17), which the scrub's facts
# stage never reads and its strict door never lands: a tag the owner ruled on
# (conference_date_rulings.json: MESC 2026 "ended"), the subject of an OPEN conferences
# problem in the register WHOSE TOPIC IS THIS STAGE'S (CJJ 2026: whether its tag follows
# the 2027 Annual Conference is his to say, and filing that event's prices under CJJ
# 2026 would answer it in public), and a row whose dates_note says "Held for owner". A
# hand read is not asked.
#
# WHICH TOPICS (engines audit, 2026-12-24). The first rule was "whatever its topic",
# written when the register's only conference row with subjects was CJJ's. On
# 2026-12-23 a pile about held conference TAGS was filed (conf-tags-held-untraced,
# topic floors, 34 subjects), and one filing turned 1 hold into 20: APTA, CoSN, IAEM,
# NACo, NIGP, NLC City Summit, NRPA, NSA, NatCon, Smart Cities Connect and ten more,
# some of the largest floors on the board, would have had no booth costs or deadlines
# read until someone resolved a row about something else. So the hold is the dates
# stage's own (scrub_dates.held_subjects: an edition or a process question, which
# decides whose event the facts are) plus this stage's topic, and nothing else: a
# floors, descriptions or duplicates problem says nothing about what an exhibitor pays.
RULED = "conference_date_rulings.json"
HOLD_TOPICS = ("dates", "process", "facts")


def held_by_person(rows: list | None = None) -> dict:
    """{tag: code}: "ruled", "open_problem" or "held_for_owner", for every conference a
    person holds. The register is read for this alone, never as an instruction."""
    import open_problems as op
    out: dict = {}
    ruled = read_json(RULED, {})
    for t in (ruled if isinstance(ruled, dict) else {}):
        out[str(t)] = "ruled"
    for r in op.load(op.FILE):
        if isinstance(r, dict) and r.get("area") == "conferences" and r.get("status") == "open" \
                and r.get("topic") in HOLD_TOPICS:
            for t in r.get("subject_ids") or []:
                out.setdefault(str(t), "open_problem")
    for c in rows if rows is not None else catalogue():
        if isinstance(c, dict) and c.get("event_tag") and "held for owner" in str(c.get("dates_note") or "").lower():
            out.setdefault(c["event_tag"], "held_for_owner")
    return out


def size(facts: dict | None) -> int:
    """How many items a conference's facts hold: each cost, link and deadline, and who
    attends as one. The thin-read hold compares these."""
    f = facts or {}
    return (len(f.get("costs") or []) + len(f.get("links") or []) + len(f.get("deadlines") or [])
            + (1 if f.get("audience") else 0))


def apply_reads(reads: list, write: bool, by: str, *, strict: bool = False,
                today: dt.date | None = None) -> dict:
    """THE DOOR, as data: {landed: [tags], refused: [lines], refused_by: {tag: how many
    of its items it refused}, items: {tag: items kept}, error: the journal's refusal or
    None}. `landed` is what lands, or on a look
    (write False) what would. Writes only with `write` and something to land, through
    admin.save_decisions (the journal first). `strict`: check_read's, the weekly
    scrub's door. apply() prints this as it always printed."""
    import admin
    out = {"landed": [], "refused": [], "refused_by": {}, "items": {}, "error": None}
    if not isinstance(reads, list):
        out["error"] = "the reads must be a JSON list of reads"
        return out
    rows = catalogue()
    tags = {c.get("event_tag") for c in rows}
    # the scrub's door never lands what a person holds (held_by_person); a hand read is
    # not asked
    held = held_by_person(rows) if strict else {}
    with admin.desk_lock():
        facts = read_json(FILE, {})
        on = (today or dt.date.today()).isoformat()
        for r in reads:
            if not isinstance(r, dict):
                out["refused"].append("a read that is not a JSON object"); continue
            if r.get("tag") not in tags:
                out["refused"].append(f"{r.get('tag')!r}: not a conference in the catalogue"); continue
            if r.get("tag") in held:
                out["refused"].append(f"{r['tag']}: a person holds this conference ({held[r['tag']]}): never "
                                      f"landed by the scrub")
                out["refused_by"][r["tag"]] = out["refused_by"].get(r["tag"], 0) + 1
                continue
            got, bad = check_read(r, facts.get(r["tag"]), strict=strict)
            out["refused"] += bad
            if bad:
                out["refused_by"][r["tag"]] = out["refused_by"].get(r["tag"], 0) + len(bad)
            if got:
                facts[r["tag"]] = {**got, "read_on": on, "by": by}
                out["landed"].append(r["tag"])
                out["items"][r["tag"]] = size(got)
        if write and out["landed"]:
            n = len(out["landed"])
            out["error"] = admin.save_decisions(FILE, facts, "conference-facts",
                                                why=f"conference facts read off organisers' pages ({n}): "
                                                    f"costs, exhibitor links, deadlines, who attends; owner, "
                                                    f"2026-10-27", by=by, force=True)
    return out


def apply(reads: list, write: bool, by: str) -> int:
    got = apply_reads(reads, write, by)
    if got["error"] and not got["landed"] and not got["refused"]:
        print(f"refused: {got['error']}")
        return 2
    landed = len(got["landed"])
    print(f"{landed} conference(s) would land" if not write else f"{landed} conference(s) landed")
    for b in got["refused"]:
        print(f"  refused {b}")
    if got["error"]:
        print(f"refused by the journal: {got['error']}")
        return 2
    return 0


def year_of(s) -> int:
    """The first year a label names ("2027 Winter Training Institute", "95th Winter
    Meeting (2027)"), or 0."""
    m = re.search(r"(?<!\d)(20\d\d)(?!\d)", str(s or ""))
    return int(m.group(1)) if m else 0


def brief(limit: int | None = None, today: dt.date | None = None) -> dict:
    """Conferences whose facts are missing, stale, or for an edition before
    the next one on file - the next edition first, the flagship floors first.

    The edition is compared as a YEAR (round 5): as strings, "2027" sorted before
    "2027 Winter Training Institute", so a conference read for its 2027 edition on
    12-15 was back in the next day's brief, and so were "2027 Fall Meeting", "2027
    Winter Conference" and "95th Winter Meeting (2027)"."""
    facts = read_json(FILE, {})
    today = today or dt.date.today()
    todo = []
    for c in catalogue():
        if c.get("sled") is False or not http(c.get("url")):
            continue
        tag, f = c.get("event_tag"), facts.get(c.get("event_tag")) or {}
        nxt = str(c.get("next_edition") or c.get("event_year") or "")
        stale = (not f or (year_of(nxt) and year_of(f.get("edition")) < year_of(nxt))
                 or (today - dt.date.fromisoformat(f.get("read_on") or "2000-01-01")).days > STALE_DAYS)
        if stale:
            todo.append({"tag": tag, "name": c.get("conference"), "url": c.get("url"),
                         "exhibitor_url": c.get("exhibitor_url"), "dates": c.get("dates"),
                         "next_edition": nxt or None, "flagship": bool(c.get("flagship")),
                         "on_file": f or None})
    todo.sort(key=lambda x: (not x["flagship"], x["name"] or ""))
    return {"rules": RULES, "conferences": todo[:limit] if limit else todo}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("brief")
    b.add_argument("--out")
    b.add_argument("--limit", type=int)
    a = sub.add_parser("apply")
    a.add_argument("--in", dest="src", required=True)
    a.add_argument("--write", action="store_true")
    a.add_argument("--by", default=f"agent:conf-facts-{dt.date.today().isoformat()}")
    args = ap.parse_args(argv)
    if args.cmd == "brief":
        out = brief(args.limit)
        text = json.dumps(out, indent=1, ensure_ascii=False)
        if args.out:
            pathlib.Path(args.out).write_text(text)
            print(f"{len(out['conferences'])} conference(s) to read: {args.out}")
        else:
            print(text)
        return 0
    if not args.by.startswith("agent:"):
        print("--by names the agent that read them (agent:...)")
        return 2
    return apply(json.loads(pathlib.Path(args.src).read_text()), args.write, args.by)


if __name__ == "__main__":
    raise SystemExit(main())
