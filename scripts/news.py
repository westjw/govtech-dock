#!/usr/bin/env python3
"""What a company's own news page says happened, and when. A parser, not a judge.

    python3 scripts/news.py --measure              # over every stored news page
    python3 scripts/news.py --measure --id brinc
    python3 scripts/news.py --write                # data/news.json

THE OWNER'S RULING: parser plus door plus kill switch, no per-item ruling.
~20,000 items across 2,000 companies cannot be ruled one by one and do not
need to be, because nothing here decides anything. It republishes a headline
and a date that the company's own site printed, on a URL on the company's
own domain, and it refuses whenever either is missing. That is the same class
as salary.py: a derived fact behind a door, never an agent's judgment.

NO DATE, NO ITEM. This is the whole discipline. An index page that lists a
headline with no date beside it yields nothing from that page; the article
itself is then read (fetch_profiles follows one hop) for JSON-LD
datePublished, article:published_time, a <meta> date, a <time datetime>, or
a date printed near the <h1>. A headline that has no date anywhere is not
recorded, because a timeline entry with a guessed date is a false fact about
when something happened, and "recent news" with the wrong year is worse than
no news.

MEASURED BEFORE TRUSTED. --measure prints, per company, what was found, what
was dated, and what the door refused by rule, plus a sample, so the extractor
is judged on the stored pages before its output reaches a public page. The
first survey of 39 stored pages found <time datetime> on 2, JSON-LD on 11,
and plain text dates on 29 - which is why text dates near the anchor are a
first-class source here and not a fallback.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html as htmllib
import json
import pathlib
import re
import sys
import unicodedata
import urllib.parse as up

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_profiles as fp                                    # noqa: E402
import privacy                                                  # noqa: E402

STORE = DATA / "news.json"
KEEP = 25                # items kept per company, newest first
MAX_HEAD = 200
MIN_HEAD = 12
NEAR = 400               # chars either side of an anchor a date may sit in

MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
TEXT_DATE = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b"
    # THE DAY FIRST TAKES ITS ORDINAL TOO: "5th October 2026" and "1st of May, 2026"
    # are printed as plainly as "October 5th, 2026", which always parsed. Found
    # 12-19 on newsrooms the reader listed and the door refused for "no date".
    r"|\b(\d{1,2})(?:st|nd|rd|th)?(?:\s+of)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?,?\s+(\d{4})\b",
    re.I)
# NOT \b AFTER THE DAY. A JSON-LD date is "2026-06-24T14:47:57+00:00", and
# between "4" and "T" there is no word boundary, so every ISO timestamp on
# every site failed to parse and the extractor fell through to weaker sources
# or refused the item outright. 158 of 337 items were refused for "no date"
# because of this one anchor.
ISO_DATE = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)(?!\d)")
US_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(20\d\d)\b")

# CHROME THAT LOOKS LIKE A HEADLINE. Measured on the stored pages; each of
# these was an anchor text with four or more words that is not an item.
NAV_CHROME = re.compile(
    r"^(read more|learn more|view all|see all|load more|more news|all news|"
    r"back to (news|blog|top)|skip to (main )?content|subscribe to our|"
    r"sign up for|request a demo|contact (us|sales)|privacy policy|"
    r"cookie (policy|settings)|share (this|on)|follow us|next|previous|"
    r"page \d+|\d+ of \d+)\b", re.I)

# THE SITE'S OWN FURNITURE, as a whole headline. Only ever matched against the
# ENTIRE string: "News" and "Events and Trade fairs" are sections, while
# "Newsom Signs Bill..." and "Camus Energy Selected for Google for Startups
# Accelerator" contain these words and are stories. fullmatch is what keeps
# the difference.
SECTION_LABEL = re.compile(
    r"(?:(?:the|our|all|latest|company|corporate|recent)\s+){0,2}"
    r"(?:news|newsroom|press|press\s+releases?|media|media\s+library|blog|"
    r"resources?|insights?|articles?|stories|updates|announcements|events?|"
    r"trade\s+fairs?|webinars?|case\s+studies|white\s?papers?|publications?)"
    r"(?:\s*(?:&|and|,|/|\|)\s*"
    r"(?:news|press|media|blog|resources?|insights?|articles?|stories|updates|"
    r"announcements|events?|trade\s+fairs?|webinars?|case\s+studies|"
    r"white\s?papers?|publications?))*"
    r"\s*", re.I)

# KIND, BY ORDERED RULE, and the rule is recorded on the item so a person can
# see why a headline was filed where it was. First match wins.
#
# A LABEL IS A CLAIM ABOUT A REAL COMPANY, so these lean to silence: a real
# contract filed as plain news is a missed label, while "5 Signs Your Fleet
# Needs an Upgrade" filed as CONTRACT is a false statement on the company's
# page. The first rules did the second at scale - 18 of 30 sampled
# "contract" items were not contracts (launch audit, 2026-10-06): bare
# "sign" matched "Sign up" and "6 Signs You've Outgrown", "award" matched
# honours, "partners with" matched any partnership, "implement" matched
# how-to posts. Now a contract needs a contract word beside its verb, or a
# third-person adoption verb ("Nevada County adopts JusticeText"); funding
# needs money in the sentence. Measured on all 13,292 stored headlines
# (2026-10-08).
# Words that make a subject a public body: how a city, a county or an agency
# announces it chose a vendor.
_PUBLIC = (r"(city|county|co\.|state|town|village|department|dept|district|authority|"
           r"agency|commission|board|council|university|college|schools?|transit|"
           r"police|sheriff|fire|court|airport|port|library|public|station|"
           r"ministry|province|municipality|metro)")

# An honour, a list or a programme is not a customer: "Selected for Google
# for Startups Accelerator", "Selected as Top Innovator", "...of the Year".
# The lookaheads below read to the end of the line, not the next period:
# "Selected to Join U.S. Business Delegation" hid its last word behind the
# periods in "U.S." (fourth review, 2026-10-08).
# NARROW ON PURPOSE: "program" and "initiative" also end real awards
# ("Santa Monica Selects Populus to Power ... Its Shared Mobility Program"),
# so only an honour's own words cancel a selection (fifth review, 2026-10-08).
_HONOUR = (r"(awards?|honou?rs?|innovators?|accelerator|showcase|board member|delegation|"
           r"of the year|finalists?|cohort|fellowship|competition|winners?|"
           r"recogni[sz]\w*|spotlight|speaker|panel|summit|conference|incubator|"
           r"innovation (hub|lab|challenge|program)|tech lab|\d+ (by|under) \d+ list)")

# MONEY, as a figure: "$15 Million", "$2.2M", "€10mm".
_MONEY = r"(\$|€|£)\s?[\d.,]+\s*(k|m|mm|mn|million|b|bn|billion)?\b"

NEWS_RULES = (
    # A HIRE FIRST: "Black Creek Selects James Hurley as VP of Software
    # Engineering" and "LineVision Taps ... as Chief Executive Officer" are
    # people news, and the contract verbs below would file them as deals.
    ("leadership", re.compile(
        r"\bas (its |the |our |their )?(new |next |first |interim )?"
        r"(ceo|cfo|cto|coo|cro|cmo|cio|ciso|chief\b|president|vp\b|svp\b|evp\b|"
        r"vice president|head of|general manager|managing director|director of)", re.I)),
    # A SALE, MERGER OR BUYOUT, before the contract verbs: "has signed an
    # agreement to be acquired by Hiab" is an acquisition, not a contract.
    ("funding", re.compile(
        r"\b(to be acquired|acquired by|merger with|merges? with|completes? (the )?acquisition|"
        r"has acquired|announce[sd]? (a |its |their )?merger|business combination)\b|"
        r"\b(to|intent to|agreement to|plans to|will) acquire\b(?!\s+(a|an|the|new)\b)|"
        r"\bacquires\b(?!\s+(a|an|the|new|two|three|four|five|six|\d+)\b)|"
        r"\bacquisition of\b(?![^\n]{0,40}\b(kits?|equipment|units?|vehicles?|land|sites?|"
        r"property|propert(y|ies)|data|licen[cs]es?)\b)", re.I)),
    ("contract", re.compile(
        r"\baward(ed|s)?\b[^\n]{0,40}\b(contracts?|grants?|task orders?|agreements?|bids?)\b|"
        r"\b(contract|grant|task order) award(ed)? (to|for)\b|"
        r"\b(wins|won|secures|secured|lands|landed|approves|approved|signs|signed|inks|inked|"
        r"begins|began|extends|extended|renews|renewed)\b[^\n]{0,40}"
        r"\b(contract|agreement|deal|mou|memorandum of understanding|task order)\b"
        r"(?![^\n]{0,20}\b(to be acquired|acquired)\b)|"
        r"\b(a|an|the|new|\$[\d.,]+\s*\w*)\s+contract (with|for|to)\b|"
        r"\bselected (as|by|to|for)\b(?![^\n]{0,70}\b" + _HONOUR + r"\b)|"
        r"\b(selects|chooses|chose|taps)\b(?![^\n]{0,70}\b" + _HONOUR + r"\b)|"
        r"\badopts\b(?![^\n]{0,60}\b(resolution|policy|policies|standards?|framework|"
        r"plan|budget|ordinance|code|guidelines?)\b)|"
        # implements / deploys only with a public body as the subject: a
        # vendor "deploys Forward Ops" is shipping its own product
        r"\b" + _PUBLIC + r"\b[^\n]{0,50}\b(implements|deploys|rolls out|launches|picks)\b|"
        r"\b(goes|went) live (with|on)\b|"
        # a PUBLIC BODY partnering with a vendor is how a city announces a
        # contract ("Bethlehem Parking Authority Partners with Cleverciti");
        # two companies partnering is not
        r"\b" + _PUBLIC + r"\b[^\n]{0,40}\bpartners? with\b|"
        r"\bpartners? with (the )?(city|county|state|town|village|department|"
        r"district|authority|agency|university|college)\b", re.I)),
    # MONEY RAISED, said with money or with the words of a round. A charity
    # total ("Raises Over $325,000 for Crohn's"), a customer buying something
    # ("Hoboken Invests in Cleaner Streets") or "Best Places to Invest in..."
    # is not a funding round.
    ("funding", re.compile(
        r"\b(raise[sd]?|secures|secured|closes|closed|lands|landed|receives|received|gets|announces)\b"
        r"[^\n]{0,40}\b(series[- ][a-e]|seed (round|funding)|funding round|growth (equity|investment)|"
        r"venture (funding|capital|round)|strategic investment|investment round|"
        r"(funding|investment|financing) (from|led by|by))\b|"
        r"\bseries[- ][a-e]\b|\bseed (round|funding)\b|\bfunding round\b|"
        r"\b(investment|funding|financing) (from|led by|by)\b|"
        + _MONEY + r"(\s+[\w-]+)?\s+(raise|round|funding|investment|financing|series)\b"
        r"(?!\s+opportunit)|"
        r"\b(capital|partners|ventures|equity)\b[^\n]{0,40}\b(invests|invested|investment in|announces investment)\b|"
        r"\bvaluation of\b|\bat a [^\n]{0,20}valuation\b|" + _MONEY + r"\s+valuation\b|"
        # "BRINC Raises $125M to Put a 911 Response Drone on Every Station":
        # raised money, said plainly - unless it was for a cause
        r"\b(raise[sd]?|raising)\s+(\w+\s+){0,2}" + _MONEY + r"|"
        r"\b(secures|secured|closes|closed)\s+(\w+\s+){0,2}" + _MONEY +
        r"(?![^\n]{0,50}\b(orders?|contracts?|deals?|agreements?|expansion|project)\b)", re.I)),
    ("leadership", re.compile(
        r"\b(appoint(s|ed)?|names?|joins? (as|the)|hires?|promot(es|ed)|welcomes|"
        r"new (ceo|cfo|cto|coo|cro|chief|president|vp|vice president|head of)|"
        r"board of directors|as (ceo|cfo|cto|coo|cro|president))\b", re.I)),
    ("product", re.compile(
        r"\b(launch(es|ed)?|introduc(es|ed|ing)|unveil(s|ed)?|releas(es|ed)|"
        r"now available|announces? (new|the)|rolls? out|update[sd]?|version \d|"
        r"integrat(es|ion) with)\b", re.I)),
)

# A HEADLINE SHAPED LIKE A BLOG POST is never filed as a deal, a round or a
# hire: "How We Deploy AI", "Why Bismarck State Chose Nelnet", "5 Reasons
# Water Utilities Should Adopt...", "Best Places to Invest in...", anything
# that asks a question. Also after a short prefix or an opening quote -
# "Lessons in Advocacy: How Tennessee Used..." - and a question may end in a
# closing quote or sit mid-headline ("...wins more deals? Compare ...").
BLOG_SHAPE = re.compile(
    r"^\s*(?:[^:|>\n]{0,60}(?::|\||-->)\s*)?[\"“‘']?\s*"
    r"(how|why|what|when|where|which|who|is|are|do|does|can|should|read|"
    r"getting|celebrating|best|top \d+|a (look|guide) (at|to)|the (ultimate|complete) guide)\s|"
    r"^\s*(?:[^:|>\n]{0,60}(?::|\||-->)\s*)?(\d+\+?|two|three|four|five|six|seven|eight|nine|ten)"
    r"\s+(top\s+|best\s+)?(signs|reasons|ways|tips|"
    r"things|steps|questions|mistakes|trends|lessons|myths|best|key|common|keys|places)\b|"
    r"\bneed to know\b|"
    r"\?[\s\"”’']*($|[A-Z—-])", re.I)


def norm(s: str) -> str:
    s = htmllib.unescape(s or "")
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"[‐-―−]", "-", s)
    s = re.sub(r"[­​-‍﻿]", "", s)
    return re.sub(r"\s+", " ", s).strip().casefold()


def parse_date(s: str) -> str | None:
    """An ISO date out of the forms sites actually print, or None. Never guesses."""
    if not s:
        return None
    m = ISO_DATE.search(s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return _iso(y, mo, d)
    m = TEXT_DATE.search(s)
    if m:
        if m.group(1):
            mo, d, y = MONTHS.get(m.group(1)[:3].lower()), int(m.group(2)), int(m.group(3))
        else:
            d, mo, y = int(m.group(4)), MONTHS.get(m.group(5)[:3].lower()), int(m.group(6))
        return _iso(y, mo, d) if mo else None
    m = US_DATE.search(s)
    if m:
        return _iso(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    return None


# THE PRESS-RELEASE DATELINE, and why it is a rule rather than a guess.
# WeRide states no date in any machine-readable place - no JSON-LD, no
# article:published_time, no <time>, no ISO string anywhere - so twenty-five
# correctly-parsed headlines were discarded for want of one. The date is in
# the prose, in the form every wire release uses:
#
#     HONG KONG, August 31, 2026 - WeRide (Nasdaq: WRD), a global leader...
#
# What makes it safe is the shape, not the position. The SAME article says
# "changes will take effect on September 14, 2026" further down - a future
# event, and the date "first date in the body" would have published. A
# dateline is a place name, a comma, the date, and a dash or a wire tag; the
# body sentence is none of those. Anything that is not this shape is still
# refused, and the door still refuses an item with no date at all.
DATELINE = re.compile(
    r"(?:^|[>\n\.\u2014]\s{0,3})"                       # start of a line or sentence
    r"[A-Z][A-Za-z.\u2019'-]{1,24}"                       # CITY / Hong / San
    r"(?:[ \u00a0][A-Z][A-Za-z.\u2019'-]{1,24}){0,3}"     # ... KONG / Francisco
    r"(?:,[ \u00a0][A-Z][A-Za-z.]{1,14}){0,2}"            # , Calif. / , China
    # THE SEPARATOR IS A COMMA *OR* A DASH. "HONG KONG - June 22, 2026 -" and
    # "SHANGHAI, China - July 17, 2026 -" are the same dateline as the comma
    # form; requiring a comma here found 3 of WeRide's 12 and missed 5.
    r"(?:,[ \u00a0]{1,3}|[ \u00a0]{0,3}[-\u2013\u2014][ \u00a0]{0,3})"
    r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
    r"[ \u00a0]\d{1,2},?[ \u00a0]20\d\d)"              # <- the date
    r"[ \u00a0]{0,3}(?:[-\u2013\u2014]|/[A-Za-z]+/)",     # - or /PRNewswire/
    re.M)


def dateline_date(text: str) -> str | None:
    """The publication date out of a wire-service dateline, or None."""
    m = DATELINE.search(text or "")
    return parse_date(m.group(1)) if m else None


def byline_date(text: str, headline: str, window: int = 90) -> str | None:
    """A date printed immediately before the article's own headline, or None.

    The blog byline, which is where a site that states no machine-readable
    date usually states one anyway:

        ... Support center Citizen Notifications  July 27, 2026
        GOGov Customer Spotlight: Goodlettsville, TN

    ADJACENCY IN THE TEXT, NOT IN THE MARKUP, which is what makes this
    different from the near-h1 rule above and why that rule missed these.
    near-h1 measures 300 characters of RAW HTML either side of the <h1>; on a
    61,000-character page two things printed side by side can be thousands of
    characters apart in the source, and a page with no <h1> at all gets no
    look. This searches the rendered text and anchors on the headline we have
    already established, so the only date it can return is one a reader saw
    printed against that headline.

    It is still narrow on purpose: the date must be within `window` characters
    BEFORE the headline. A date further up the page, in the body, or after the
    title is not a byline and is not returned - the door then refuses the item
    for having no date, which remains the right answer.
    """
    if not text or not headline:
        return None
    head = " ".join(headline.split())[:60]
    if len(head) < 12:
        return None
    i = text.find(head)
    if i < 0:
        return None
    before = text[max(0, i - window):i]
    # the LAST date in the window: the one nearest the headline
    hits = list(TEXT_DATE.finditer(before)) or list(ISO_DATE.finditer(before))
    return parse_date(before[hits[-1].start():hits[-1].end()]) if hits else None


def _iso(y: int, mo: int, d: int) -> str | None:
    try:
        return dt.date(y, mo, d).isoformat()
    except ValueError:
        return None          # February 30 is not a date; Date() would roll it


def text_of(html: str) -> str:
    return fp.text_of(html)


# ------------------------------------------------------------ index pages --
A_TAG = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.I | re.S)
HREF = re.compile(r"""href\s*=\s*(["'])(.*?)\1""", re.I | re.S)
HEADING = re.compile(r"<h[1-6]\b[^>]*>(.*?)</h[1-6]>", re.I | re.S)
# A card built entirely from generic block elements - Framer, Webflow, most
# page builders - has NO heading to prefer. It still has structure: the
# headline is one block and the teaser is the next. Flattening the anchor to
# one string throws that away and glues them together.
BLOCK_END = re.compile(r"</(?:p|div|h[1-6]|li|section|article|figcaption)\s*>", re.I)


def _skippable(seg: str) -> bool:
    """A block a card may legitimately print ahead of its headline."""
    if not seg or len(seg.split()) < 3:
        return True                       # "5", "mins read", "Sep 4"
    return bool(NAV_CHROME.match(seg) or SECTION_LABEL.fullmatch(seg)
                or READ_TIME.match(seg) or LEAD_DATE.fullmatch(seg.strip()))


def _segments(inner_html: str) -> list[str]:
    """The card's own block texts, in order, cleaned and non-empty."""
    return [t for t in (_clean(x) for x in BLOCK_END.split(inner_html or "")) if t]
TIME_DT = re.compile(r"""<time\b[^>]*datetime\s*=\s*["']([^"']+)["']""", re.I)
INNER = re.compile(r"<[^>]+>")


# WHAT A CARD PUTS IN FRONT OF THE HEADLINE. Anchor text is the whole card,
# so it arrives as "08/10/26 BRINC Drones Adds...", "Article The Large Load
# Imperative...", "Customer stories 'We have a plan'...". The date and the
# category are true and belong in their own fields, not inside the sentence a
# reader sees. Anchored to the START only, and only the shapes measured on the
# stored pages.
LEAD_DATE = re.compile(
    r"^(?:\d{1,2}/\d{1,2}/\d{2,4}|20\d\d-\d\d-\d\d|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+20\d\d|"
    r"\d{1,2}(?:st|nd|rd|th)?(?:\s+of)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?,?\s+20\d\d)"
    r"[\s|·\u2013\u2014-]*", re.I)
# "5 mins read", "7 min read" - a reading-time chip the card prints beside the
# headline. It is not part of the story, and on sites that put it first it was
# the first thing the anchor text handed us.
READ_TIME = re.compile(r"^\s*\d{1,3}\s*min(?:ute)?s?\s+read\b[\s:|\u00b7\u2013\u2014-]*", re.I)

# THE SAME CHIPS AT THE OTHER END, and a bullet in front. YuJa's cards read
# "<headline> December 23, 2026 | < 1 min read" and KYND's "* 2 min read PRESS
# RELEASE: <headline>" behind a bullet READ_TIME's ^ never got past: 54 stored
# headlines at 8 companies carried a reading-time chip on 2026-12-24. The date
# in a trailing chip is the card's date, as a leading one is.
#
# (the lookbehind: the chip is looked for from the START of a run of
# separators only. Without it the search tried every position inside the run
# and re-read the rest of it each time - a card whose text was a rule of
# 20,000 dashes took 34 seconds here, 0.00 on main, and one page must not
# cost the sweep. Blind review's timing probe, 2026-12-24.)
LEAD_BULLET = re.compile(r"^[\s\u2022\u00b7|]+")
TAIL_CHIP = re.compile(
    r"(?<![\s|\u00b7\u2022\u2013\u2014-])[\s|\u00b7\u2022\u2013\u2014-]*"
    r"(?:(?P<date>(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+"
    r"(?:\d{1,2}(?:st|nd|rd|th)?,?\s+)?20\d\d)[\s|\u00b7\u2022\u2013\u2014-]*)?"
    r"(?:<\s*)?\d{1,3}\s*min(?:ute)?s?\.?\s+read\b[\s.]*"
    r"(?:read(?:\s+more)?\s*[\u2192\u00bb>]*\s*)?$", re.I)

LEAD_LABEL = re.compile(
    r"^(article|blog|news|press release|press|customer stor(y|ies)|case stud(y|ies)|"
    r"insight|insights|resource|resources|story|stories|update|updates|"
    r"announcement|webinar|guide|report|whitepaper|white paper|ebook|podcast|video)"
    r"[\s:|·\u2013\u2014-]+(?=[A-Z0-9])", re.I)


# WHERE A HEADLINE STOPS. A press release runs its media-contact block into
# the same text node as the story, so anchor text and og:title came back as
# "<new hire> Joins <company> as COO Media contact: <person> |
# <company> | <address> | <phone>" - a real headline with a
# named person's address and phone number welded to the end, published on a
# public company page. The headline is the part before the boilerplate.
TAIL = re.compile(
    r"\s*(?:media|press|investor|analyst)\s+(?:contact|relations|inquiries)\s*:?"
    r"|\s*(?:for\s+)?(?:more|further)\s+information\s*:?"
    r"|\s*about\s+[A-Z][\w.&-]*\s*:?\s*$"
    r"|\s*###\s*$"
    r"|\s*-30-\s*$", re.I)


# A COMMENT ON A POST IS NOT THE COMPANY'S STORY, AND IT CARRIES A PRIVATE PERSON'S NAME
# (2027-01-01). WordPress declares a comments feed on every page beside the site's own
# (<link rel=alternate ... href=".../comments/feed/">), and feed_urls took it: twelve public
# items at STC Health and Vendor Registry read "Comment on <post> by <a commenter>". Judged
# by the address's own structure, never by words: a comments feed is a `comments/feed`
# path (or WordPress's ?feed=comments-rss2 form), and a comment is an address whose
# fragment is WordPress's comment anchor (#comment-2548) or whose query is a reply form
# (?replytocom=). feeds.feed_urls, feeds.items, fetch_profiles' feed readers and the door
# (check_news_item, shelf_door) all ask these two.
COMMENT_FEED_PATH = re.compile(r"(?:^|/)comments/feed(?:/|$)", re.I)
COMMENT_FEED_QUERY = re.compile(r"(?:^|&)feed=comments-", re.I)
COMMENT_ANCHOR = re.compile(r"comment-\d+", re.I)
REPLY_QUERY = re.compile(r"(?:^|&)replytocom=", re.I)


def is_comment_feed(url: str) -> bool:
    """A feed of readers' comments (WordPress's comments feed), not of the company's posts."""
    try:
        s = up.urlsplit(url or "")
    except ValueError:
        return False
    return bool(COMMENT_FEED_PATH.search(s.path or "") or COMMENT_FEED_QUERY.search(s.query or ""))


def is_comment(url: str) -> bool:
    """An address that is one reader's comment on a post, not a post."""
    try:
        s = up.urlsplit(url or "")
    except ValueError:
        return False
    return bool(COMMENT_ANCHOR.fullmatch(s.fragment or "") or REPLY_QUERY.search(s.query or ""))


def cut_tail(head: str) -> str:
    m = TAIL.search(head or "")
    return (head[:m.start()].strip() if m else (head or "")).strip(" |-\u2013\u2014")


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(INNER.sub(" ", s or ""))).strip()


def _headline(s: str) -> tuple[str, str | None]:
    """(headline, a date the card printed in front of it), both cleaned."""
    s = _clean(s)
    date = None
    # A card prints these in whatever order its designer chose - "7 min read
    # July 31, 2026 If you want to turn ideas into reality" leads with the
    # reading time, then the date, then the story. Stripping each ONCE in a
    # fixed order left whichever one came second glued to the front, so peel
    # until nothing peels.
    for _ in range(6):
        before = s
        s = LEAD_BULLET.sub("", s)
        m = LEAD_DATE.match(s)
        if m:
            date = date or parse_date(m.group(0))
            s = s[m.end():].strip()
        m2 = READ_TIME.match(s)
        if m2:
            s = s[m2.end():].strip()
        m3 = LEAD_LABEL.match(s)
        if m3:
            s = s[m3.end():].strip()
        if s == before:
            break
    m = TAIL_CHIP.search(s)
    if m:
        date = date or parse_date(m.group("date") or "")
        s = s[:m.start()].strip()
    return s, date


def _block(html: str, i: int, j: int) -> str:
    """The enclosing list item / article / card around an anchor, roughly:
    back to the nearest <li|article|div and forward to its close, bounded."""
    start = max(html.rfind("<li", 0, i), html.rfind("<article", 0, i), html.rfind("<div", 0, i))
    start = start if start >= 0 else max(0, i - NEAR)
    end = html.find("</li>", j)
    end = end if end >= 0 and end - j < 3000 else min(len(html), j + NEAR)
    return html[max(start, i - NEAR):end]


def items_from_index(html: str, base: str) -> list[dict]:
    """Dated headlines from a list page; undated ones come back with date None
    so the article hop can supply it. Same-site article-shaped links only."""
    host = _host(base)
    out, seen = [], set()
    for m in A_TAG.finditer(html or ""):
        attrs, inner = m.group(1), m.group(2)
        hm = HREF.search(attrs)
        if not hm:
            continue
        # A link Python cannot parse - a page printed "https://[link removed]",
        # and urlsplit throws on a bracketed host that is no IP address - is
        # no article. Before this one page stopped the whole sweep (12-17).
        try:
            u = up.urljoin(base, htmllib.unescape(hm.group(2).strip()).split("#")[0])
            parts = up.urlsplit(u)
            _host(u)
        except ValueError:
            continue
        if parts.scheme not in ("http", "https") or _host(u) != host:
            continue
        if not fp.ARTICLE.search(parts.path or ""):
            continue
        key = _norm_url(u)
        if key in seen:
            continue
        block = _block(html, m.start(), m.end())
        head, lead_date = _headline(inner)
        hs = [_headline(h)[0] for h in HEADING.findall(block)]
        hs = [h for h in hs if len(h.split()) >= 4 and not NAV_CHROME.match(h)]
        if len(head.split()) < 4 or NAV_CHROME.match(head):
            # the anchor is "Read more" or an image; the headline is the
            # nearest heading in the same card
            head = hs[0] if hs else ""
        elif hs:
            # THE OPPOSITE FAILURE, and the common one: the anchor wraps the
            # WHOLE card - label, headline, teaser, byline, date - so it is
            # never short enough to trigger the fallback above and the whole
            # blob shipped as the headline. 1,669 of 11,349 stored items read
            # like "News & Press 120Water Launches Sample Manager ... Sample
            # Manager simplifies how utilities manage samp".
            # A heading element the card printed IS the headline. Take it only
            # when the anchor text actually contains it, so this can only ever
            # narrow a blob to the title inside it, never swap in some other
            # card's heading.
            inner_norm = norm(head)
            better = next((h for h in hs
                           if len(h) < len(head) and norm(h) and norm(h) in inner_norm), None)
            if better:
                head = better
        else:
            # No heading anywhere in the card. Fall back to the card's own
            # BLOCK boundaries: City Detect's cards are Framer divs where the
            # reading time, the headline and the teaser are three separate
            # <p>s, so the flattened anchor read "5 mins read Back-to-School
            # Means More than School Zones: ... As students head back to s".
            # Position first: the first block that is not chrome is the
            # headline. Taken only when it is genuinely shorter and sits
            # inside the flattened text, so it can only ever narrow.
            segs = [_headline(x)[0] for x in _segments(inner)]
            # THE HEADLINE IS THE FIRST BLOCK THAT IS NOT CHROME, and every
            # block before it must be something a card legitimately prints
            # ahead of a headline: a section label, a reading time, a date, a
            # word or two. TeamSnap's card is "Introducing: Street Lacrosse |
            # By: TeamSnap | New on TeamSnap: Street Lacrosse, from the
            # Premier Lacrosse League...". Filtering blocks by length and
            # taking the first survivor skipped the three-word headline and
            # published the TEASER - pattern before position, which is the
            # trap the capture harvester already learned.
            cand = None
            for seg in segs:
                if _skippable(seg):
                    continue
                cand = seg
                break
            if (cand and len(cand) < len(head) and norm(cand)
                    and norm(cand) in norm(head)):
                head = cand
        if not head:
            continue
        seen.add(key)
        date, src = lead_date, "card-date"
        tm = TIME_DT.search(block)
        if not date and tm:
            date, src = parse_date(tm.group(1)), "time"
        if not date:
            date, src = parse_date(_clean(block)), "index-text"
        out.append({"url": u, "headline": privacy.redact(cut_tail(head))[:MAX_HEAD], "date": date,
                    "date_source": src if date else None})
    return out


# ---------------------------------------------------------- article pages --
META = re.compile(r"""<meta\b[^>]*(?:property|name)\s*=\s*["']([^"']+)["'][^>]*content\s*=\s*["']([^"']*)["']""", re.I)
META_R = re.compile(r"""<meta\b[^>]*content\s*=\s*["']([^"']*)["'][^>]*(?:property|name)\s*=\s*["']([^"']+)["']""", re.I)
LD = re.compile(r"<script\b[^>]*application/ld\+json[^>]*>(.*?)</script>", re.I | re.S)
H1 = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.I | re.S)
TITLE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.I | re.S)


def _metas(html: str) -> dict:
    d = {}
    for k, v in META.findall(html or ""):
        d.setdefault(k.lower(), htmllib.unescape(v))
    for v, k in META_R.findall(html or ""):
        d.setdefault(k.lower(), htmllib.unescape(v))
    return d


# THE ARTICLE'S OWN NODE, NOT THE FIRST DATE IN THE BLOB (engines audit,
# 2026-12-24). This took the first "datePublished" anywhere in any JSON-LD on
# the page. A blog post's JSON-LD is very often the BLOG: one CollectionPage
# whose hasPart lists other posts, so every Holly post was stored on 2025-01-22,
# the date of the first post the list names (18 of 18 items). Whole store that
# day: 96 companies held 5 or more items on one machine-read date, 893 items.
#
# A node can be this page's only where the document says so: at the top, in
# @graph, or under mainEntity / mainEntityOfPage. Anything nested under another
# key (hasPart, itemListElement, blogPost, isPartOf, author ...) is something
# the page MENTIONS. Of those, the node whose url or headline is this page's
# is the article; a node that names another address is not; and when nothing
# matches, a date is taken only if every remaining node states the same one.
_LD_OWN = ("@graph", "mainentity", "mainentityofpage")
_LD_LISTED = re.compile(r'"(?:hasPart|itemListElement|blogPosts?|isPartOf)"', re.I)


def _ld_nodes(html: str) -> list[dict]:
    """Every JSON-LD node on the page that states a datePublished and is not
    listed under something else."""
    out = []
    for blob in LD.findall(html or ""):
        try:
            todo = [json.loads(blob)]
        except ValueError:
            # JSON a strict parser refuses (a trailing comma, a raw newline)
            # is still read when it can only mean one thing: one date, no list
            said = set(re.findall(r'"datePublished"\s*:\s*"([^"]+)"', blob))
            if len(said) == 1 and not _LD_LISTED.search(blob):
                out.append({"datePublished": said.pop()})
            continue
        while todo:
            n = todo.pop(0)
            if isinstance(n, list):
                todo[:0] = n
            elif isinstance(n, dict):
                if isinstance(n.get("datePublished"), str):
                    out.append(n)
                todo[:0] = [v for k, v in n.items()
                            if k.lower() in _LD_OWN and isinstance(v, (dict, list))]
    return out


def _same_page(u: str, page: str) -> bool:
    try:
        return _norm_url(up.urljoin(page, u.split("#")[0])) == _norm_url(page)
    except ValueError:
        return False


# THE PAGE'S OWN ADDRESS IS ALSO THE ONE IT GIVES ITSELF. A node "names
# another page" was judged against the address fetched alone, and a site that
# serves a post at one address and calls it by another lost its only date:
# HelioCampus (/blog/x fetched, /resources/blog/x named), TeamDynamix (hub.
# fetched, www. named), Opendatasoft (renamed huwise.com) and InTime, each
# with one dated node, the page's <link rel="canonical"> naming the same
# address the node does (blind review, 2026-12-24).
CANON = re.compile(r"""<link\b[^>]*\brel\s*=\s*["']?canonical\b[^>]*>""", re.I)


def _addresses(html: str, url: str, metas: dict) -> list[str]:
    """Every address this page has: the one fetched, its canonical link, its og:url."""
    out = [url] if url else []
    m = CANON.search(html or "")
    h = HREF.search(m.group(0)) if m else None
    for v in (h.group(2) if h else "", metas.get("og:url") or ""):
        v = htmllib.unescape(v).strip()
        if v:
            try:
                out.append(up.urljoin(url, v))
            except ValueError:
                pass
    return out


def _ld_date(html: str, url: str = "", head: str = "", pages=None) -> str | None:
    """The datePublished of the JSON-LD node that is THIS page, or None.
    `pages` is _addresses(): every address the page has."""
    want = norm(head)
    pages = pages or ([url] if url else [])
    own, titled, loose = [], [], []
    for n in _ld_nodes(html):
        date = parse_date(n["datePublished"])
        if not date:
            continue
        me = n.get("mainEntityOfPage")
        named = [v for v in ([n.get("url"), me] if not isinstance(me, dict)
                             else [n.get("url"), me.get("@id"), me.get("url")])
                 if isinstance(v, str) and v.strip()]
        ident = named + ([n["@id"]] if isinstance(n.get("@id"), str) else [])
        title = norm(str(n.get("headline") or n.get("name") or ""))
        if any(_same_page(v, pg) for v in ident for pg in pages):
            own.append(date)
        elif len(want) >= MIN_HEAD and len(title) >= MIN_HEAD and (want in title or title in want):
            titled.append(date)
        elif url and named:
            continue                      # it names another page: that page's date
        else:
            loose.append(date)
    # (a node that names this page's address outranks one known only by its
    # headline: BCHex's posts carry a second node under the same headline that
    # names an older address and an older day)
    own = own or titled
    if own:
        # TWO NODES THAT ARE BOTH THIS PAGE AND DISAGREE NAME NO DATE. SEPCO's
        # posts carry two BlogPosting nodes for the one page, a hand-written
        # one dated 2024-10-01 on every post and the publishing system's own
        # (read live 2026-12-24: 2024-10-01 and 2026-08-10 on one post); the
        # first was taken and all 25 of its items were stored on 2024-10-01.
        # A day apart is a time zone, more is two answers.
        days = sorted(dt.date.fromisoformat(d) for d in set(own))
        return own[0] if (days[-1] - days[0]).days <= 1 else None
    return loose[0] if len(set(loose)) == 1 else None


# A <time> IS THE ARTICLE'S ONLY WHERE IT STANDS WITH THE HEADLINE, OR WHERE
# IT IS THE ONLY ONE THE PAGE HAS. The first <time datetime> anywhere on the
# page was taken, and on Jenzabar's posts that is the first of two "Recent
# Blogs" cards 27,000 characters below the <h1>: 23 of its 25 items were
# stored on 2026-12-09 while each page prints its own date under its headline.
# Inside the <article> that holds the <h1> when there is one, else within this
# many characters of markup round the <h1>.
#
# Then, where that finds none: a page whose only <time> it is has nobody
# else's to confuse it with. The window alone refused dates that had been
# read correctly (blind review, 2026-12-24, old reader against new over 2,008
# companies' saved pages: 104 kept items at 36 companies became "no date").
# DeleteMe and GovSkills print no <h1> at all and one <time>; Rain Bird's one
# <time> is 48,000 characters of markup after its <h1>, with "Thu, 07/23/2026"
# printed directly under the headline. A template that stamps one <time> on
# every post is what shelf rule 7 is for.
#
# And a numeric date on the byline line under the headline ("07/23/2026",
# which reads two ways and so overrules nothing) picks its own <time> out of
# several: the two agreeing is the page saying it twice.
TIME_BEFORE, TIME_AFTER = 600, 3000


def _time_date(html: str, h1, numeric=()) -> str | None:
    if h1:
        lo, hi = max(0, h1.start() - TIME_BEFORE), h1.end() + TIME_AFTER
        a = html.rfind("<article", 0, h1.start())
        if a >= 0 and html.find("</article>", a, h1.start()) < 0:
            z = html.find("</article>", h1.end())
            if z >= 0:
                lo, hi = a, z
        m = TIME_DT.search(html, lo, hi)
        if m:
            return parse_date(m.group(1))
    stamps = [parse_date(s) for s in TIME_DT.findall(html)]
    if len(stamps) == 1:
        return stamps[0]
    return next((d for d in numeric if d in stamps), None)


# THE DATE A READER SEES BESIDE THE HEADLINE IS THE DATE. The ruling is a date
# the company's own site PRINTED; markup is how we usually find it, and where
# the two differ the markup is the one that is wrong. Measured live 2026-12-24:
# Intangles prints "July 7, 2026" under its headline and its JSON-LD says
# 2026-10-07 (a migration stamp).
#
# "BESIDE" IS THE ARTICLE'S OWN <h1> AND THE LINES THAT TOUCH IT, in the
# rendered text: the short lines directly under it (a byline, a chip row),
# never the body's first sentence, which names events; and, in the three
# lines directly above it, a line that is a date and little else ("Blog | April
# 14, 2025 |", "May 28, 2026 10 min read"; i-PRO prints "August 12, 2026" and
# two share labels between it and the headline). Above a headline is also
# where a notice bar and the neighbouring posts' cards stand, and those are
# sentences and titles. The first cut of this searched the text for the
# headline's words, up to three times, and took the nearest date in the 90
# characters before any of them. Blind review, 2026-12-24, over 13,772 saved
# article pages: of 8,674 whose own node states a date, 245 at 53 companies
# were re-dated by more than a day, and at least 52 at 6 companies wrongly -
# Veovo, seven items, from a site banner four lines above the headline ("Visit
# us at ACI NA Conference - 14-17 September 2026") on pages that print
# "Published June 27, 2023"; WI.Plat, twelve, from the modified half of
# "2024-09-30 02:56:38 2025-04-01 00:51:19" beside a second copy of the
# headline; Flock Safety from the next card's date; Stellic from "Open now
# through August 21, 2026" in a notice bar. The same run found the real cures
# stand on the line that touches the headline: Vapar, Agiloft, 120Water,
# Alcatraz and CyberNut print the date directly above their <h1>, Intangles
# and Forerunner directly under it.
#
# Only month-name and ISO forms: 08/10/2026 is August in one country and
# October in another, and a date that can be read two ways does not overrule
# anything. A date the page itself calls an update is not when it was
# published, wherever the label stands: "Last updated: December 1, 2026" on
# one line (JerseyWatch, on a post its JSON-LD dates 2024-05-24), "Last
# update: 31 March 2026" (Secure Schools, twelve items) and "Updated:" on a
# line of its own above the date (InitLive, seven). A bare "update" is a label
# only with "last" before it or a colon after: "Policy Update" is a category
# chip.
BESIDE_AFTER = 160       # chars of text below the headline a date line may start in
BESIDE_LINE = 100        # a line longer than this is a sentence, not a byline
BESIDE_ABOVE = 3         # lines over the headline a date chip may stand in
CHIP_WORDS = 4           # words a line may carry beside its date and still be a chip
_UPDATED = re.compile(
    r"\b(?:last\s+(?:updated?|modified|revised|reviewed|edited)|updated|modified|revised|"
    r"reviewed|edited|update\s*:)[^.\n]{0,20}$", re.I)
LABEL_REACH = 80         # characters before a date its "updated" label can stand in
_MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?,?\s+(20\d\d)"
MONTH_YEAR = re.compile(r"\b" + _MONTH + r"\b", re.I)
_CHIPS = re.compile(r"\s*[|\u00b7\u2022\u2013\u2014/]\s*|\s+-\s+")
_MONTH_CHIP = re.compile(r"\W*" + _MONTH + r"\W*", re.I)


def _plain_dates(line: str, prev: str = "", numeric: bool = False) -> list[tuple[int, str]]:
    """[(where, iso)] for every month-name or ISO date in `line` that the page
    does not call an update, in order; `prev` is the line before it, where the
    label may stand alone. `numeric` reads 07/23/2026 too (month first)."""
    out = []
    for rx in (TEXT_DATE, ISO_DATE) + ((US_DATE,) if numeric else ()):
        for m in rx.finditer(line or ""):
            # (the label is looked for in the LABEL_REACH characters before the
            # date, not the whole line before it: a page that is one line of
            # 20,000 dates took 66 seconds the other way)
            d, before = parse_date(m.group(0)), line[max(0, m.start() - LABEL_REACH):m.start()]
            if not d or _UPDATED.search(before):
                continue
            if m.start() <= LABEL_REACH and not re.search(r"\w", before) \
                    and _UPDATED.search((prev or "").strip()[-LABEL_REACH:]):
                continue
            out.append((m.start(), d))
    return sorted(out)


def stated_days(text: str) -> set:
    """Every full date the page's text prints and does not call an update."""
    out, prev = set(), ""
    for line in (text or "").split("\n"):
        if line.strip():
            out |= {d for _at, d in _plain_dates(line, prev, numeric=True)}
            prev = line
    return out


def _own_h1(html: str, head: str):
    """The <h1> that IS the headline established for the page, or None: the
    first whose words are the headline's. A logo or a section title in an <h1>
    of its own ("i-PRO") is not it.

    (Not also held to the page's <title>: tried 2026-12-24, and a post whose
    <title> words its story another way - Deepwalk's "Pilot Program Success
    Story: Edina, Minnesota" over the <h1> "Edina Proves Smarter Sidewalk Data
    Drives Better Communities" - lost the date printed under its headline.
    VitalSource's "Welcome to our blog" over every post is held by the other
    rule: its pages print the day their own node states.)"""
    want = norm(head)
    if len(want) < MIN_HEAD:
        return None
    for m in H1.finditer(html or ""):
        t = norm(_clean(m.group(1)))
        if len(t) >= MIN_HEAD and (t in want or want in t):
            return m
    return None


def _beside(html: str, h1, url: str = "") -> tuple[list, list]:
    """([(line, the line before it)] for the short lines directly under the
    <h1>, the same for the date chips in the lines directly above it).

    ABOVE THE HEADLINE, what stands inside a link to ANOTHER page is that
    page's and is not read: Enghouse prints the previous post's card, title
    and date, directly above each headline (two posts re-dated by it). A link
    to nowhere is not one: 120Water's own date is in <a href="#">. Under the
    headline links are left alone - a press release's first sentence links
    the company's name, and cutting it there leaves "SANTA ROSA, April 9,
    2026 --" looking like a byline."""
    def card(m):
        h = HREF.search(m.group(1))
        to = htmllib.unescape(h.group(2)).strip() if h else ""
        other = to and not to.startswith(("#", "javascript:", "mailto:")) and not _same_page(to, url)
        return "\n" if other else m.group(0)
    under, seen, prev = [], 0, ""
    for line in text_of(html[h1.end():])[:600].split("\n"):
        if seen > BESIDE_AFTER or len(under) == 3:
            break
        seen += len(line) + 1
        line = line.strip()
        if not line:
            continue
        if len(line) > BESIDE_LINE:
            break                         # the body began
        under.append((line, prev))
        prev = line
    # nearest the headline first; a separator on a line of its own ("|") is not a line
    up_ = [ln.strip() for ln in text_of(A_TAG.sub(card, html[:h1.start()]))[-600:].split("\n")
           if re.search(r"\w", ln)]
    above = []
    for i in range(len(up_) - 1, max(len(up_) - 1 - BESIDE_ABOVE, -1), -1):
        rest = ISO_DATE.sub(" ", TEXT_DATE.sub(" ", up_[i]))
        if len(up_[i]) <= BESIDE_LINE and len(re.findall(r"\w+", rest)) <= CHIP_WORDS:
            above.append((up_[i], up_[i - 1] if i else ""))
    return under, above


def printed_by_headline(html: str, h1, url: str = "") -> tuple[str | None, str | None, list]:
    """(the full date printed beside the article's own <h1>; else the 'YYYY-MM'
    of a month standing alone as a chip under it; the numeric dates on those
    lines). `h1` is _own_h1's match; None answers nothing."""
    if not h1:
        return None, None, []
    under, above = _beside(html or "", h1, url)
    for line, prev in under + above:
        hits = _plain_dates(line, prev)
        if hits:
            # the first on the line: of a published and a modified stamp
            # printed side by side, the published one comes first
            return hits[0][1], None, []
    month = None
    for line, _prev in under:
        for chip in _CHIPS.split(line):
            m = _MONTH_CHIP.fullmatch(chip)
            if m and not month:
                month = f"{m.group(2)}-{MONTHS[m.group(1)[:3].lower()]:02d}"
    return None, month, [d for line, prev in under for _at, d in _plain_dates(line, prev, numeric=True)]


def _headline_of(html: str, metas: dict) -> str:
    """The headline a reader saw: the <h1>, else og:title, else the <title>."""
    h1 = H1.search(html or "")
    head = _headline(h1.group(1))[0] if h1 else ""
    if len(head.split()) < 4:
        head = _headline(metas.get("og:title") or "")[0] or head
    if not head:
        tt = TITLE.search(html or "")
        head = _headline(tt.group(1))[0] if tt else ""
        # THE SITE NAME IS NOT ALWAYS THE SUFFIX. "<title>WeRide | WeRide
        # Included in HKEX Tech 100 Index..." puts it FIRST, and taking [0]
        # kept "WeRide" and threw the story away - twelve articles reduced to
        # one word, then refused for being under four. The story is the long
        # half whichever side it sits on.
        parts = [x.strip() for x in re.split(r"\s+[|\u2013\u2014-]\s+", head) if x.strip()]
        head = max(parts, key=lambda x: len(x.split())) if parts else head
    return head


def item_from_article(html: str, url: str) -> dict:
    """{url, headline, date, date_source}; date None when the page states none.
    `date_printed: True` is added when the date is the markup's and the page's
    own text prints that day too (shelf rule 7 does not then ask about it)."""
    html = html or ""
    metas = _metas(html)
    head_guess = _headline_of(html, metas)
    h1 = H1.search(html)
    own = _own_h1(html, head_guess)
    said, month, numeric = printed_by_headline(html, own, url)
    date, src = _ld_date(html, url, head_guess, _addresses(html, url, metas)), "json-ld"
    if not date:
        date, src = parse_date(metas.get("article:published_time", "")), "og:published"
    if not date:
        for k in ("date", "pubdate", "publish-date", "dc.date", "dc.date.issued", "sailthru.date"):
            if metas.get(k):
                date, src = parse_date(metas[k]), f"meta:{k}"
                if date:
                    break
    if not date:
        date, src = _time_date(html, own or h1, numeric), "time"
    body = text_of(html)
    stated = stated_days(body) if date else set()
    if said and date and date != said:
        # THE PRINTED DATE OVERRULES THE MARKUP'S ONLY WHERE THE PAGE DOES NOT
        # PRINT THE MARKUP'S TOO. A day apart is a time zone and the reader
        # saw the printed one. Further apart, a page that also prints the day
        # its own node states has said that day twice, and the other date by
        # the headline is something else: a second stamp, a featured post
        # (VitalSource, nine items, all re-dated 2026-07-01 from the post
        # under "Welcome to our blog"), an edit (ShadowDragon's 2025 year in
        # review, "20 Aug 2026" under its byline). 71 of the 245 at 18
        # companies, blind review 2026-12-24.
        apart = abs((dt.date.fromisoformat(said) - dt.date.fromisoformat(date)).days)
        if apart <= 1 or date not in stated:
            date, src = said, "near-h1"
    elif said:
        date, src = said, "near-h1"
    elif date and month and date[:7] != month:
        # THE PAGE PRINTS A MONTH AND THE MARKUP NAMES ANOTHER ONE. No day is
        # printed, so there is no date to publish: the chip is what the reader
        # sees, and markup that disagrees with it about the month is not
        # believed about the day. 5 of 13,772 saved pages (Constituo stamps
        # 2026-09-01 on posts whose chip says July 2026; BatonRoute's markup
        # is a year after its chip).
        #
        # ONLY A MONTH STANDING ALONE AS A CHIP UNDER THE HEADLINE ("A-Frame
        # Solutions / December 2026 / 7 min read"). The first cut took any
        # month named in three lines under any copy of the headline, and
        # refused 16 correct dates at 13 companies for a month in a sentence,
        # a subhead or a related card (Idox, whose three nodes and og date
        # all say 2026-05-18, for "Building momentum since July 2024"; QPR's
        # "Business Review for January-March 2026"). Where the chip and the
        # markup agree on the month the markup's day stands: ConnX, Nearmap
        # and A-Frame print the month only and date each post on its own day
        # in JSON-LD (37 pages).
        return {"url": url, "headline": privacy.redact(cut_tail(head_guess))[:MAX_HEAD],
                "date": None, "date_source": None}
    if not date and (own or h1):
        # (the JSON-LD is cut out first: a <script> printed just above the
        # <h1> put another post's datePublished inside this window of markup)
        bare = LD.sub(" ", html)
        i = (_own_h1(bare, head_guess) or H1.search(bare) or h1).start()
        date, src = parse_date(_clean(bare[max(0, i - 300):i + 600])), "near-h1"
    if not date:
        # last, and only in shapes a reader would read AS the date: the wire
        # dateline, then a byline printed against this article's own headline
        date, src = dateline_date(body), "dateline"
        if not date and head_guess:
            date, src = byline_date(body, head_guess), "byline"
    # resolved above, before the date fallbacks, because the byline rule
    # anchors on it - see _headline_of for the h1/og:title/title order
    head = head_guess
    item = {"url": url, "headline": privacy.redact(cut_tail(head))[:MAX_HEAD], "date": date,
            "date_source": src if date else None}
    if date and machine_date(src) and date in stated:
        item["date_printed"] = True
    return item


# ------------------------------------------------------------------ door --
# WHOSE PAGE THE HEADLINE IS ON decides two cases no pattern can: "Providence
# picks Passport" is a contract on Passport's page, "Ladris deploys Forward
# Ops" is Ladris shipping its own product; "SkySafe and State of Rhode Island
# Renew Multi-Year Contract" is SkySafe's deal, "NJCU and Mercer County CC
# Sign Dual Admission Transfer Agreement" is not CollegeNET's (fifth review,
# 2026-10-08). Only build_board passes names; the sweep and the feed reader
# do not, and get the name-free rules.
_GENERIC_NAME = {"inc", "corp", "corporation", "company", "group", "systems", "solutions",
                 "software", "technologies", "technology", "services", "labs", "global",
                 "international", "the", "and", "data", "health", "public", "government"}
_CUSTOMER_VERB = re.compile(r"\b(implements|deploys|picks|rolls out|launches|selects|chooses|"
                            r"taps|adopts)\b", re.I)
_OWN_DEAL = re.compile(r"\b(sign|renew|extend|win|winning|ink)\b[^\n]{0,40}"
                       r"\b(contracts?|agreements?|deal|mou|memorandum of understanding)\b", re.I)


_HONOUR_AFTER = re.compile(r"[^\n]{0,70}\b" + _HONOUR + r"\b", re.I)


def _name_tokens(names) -> list[str]:
    out = []
    for n in names or ():
        for t in re.findall(r"[a-z0-9]+", str(n).lower()):
            if len(t) >= 4 and t not in _GENERIC_NAME and t not in out:
                out.append(t)
    return out


def _names_at(headline: str, tokens: list[str]) -> list[int]:
    low = headline.lower()
    return [m.start() for t in tokens for m in re.finditer(r"\b" + re.escape(t) + r"\b", low)]


def kind(headline: str, names=None) -> tuple[str, str | None]:
    if BLOG_SHAPE.search(headline or ""):
        return "press", None
    got = _kind(headline)
    if got[0] != "press" or not names:
        return got
    tokens = _name_tokens(names)
    at = _names_at(headline, tokens)
    if not at:
        return got
    m = _CUSTOMER_VERB.search(headline)
    # the company is the OBJECT: named after the verb and not before it -
    # and an honour is still not a customer ("Selects Code Four as Small
    # Business of the Year")
    if m and min(at) > m.start() and not _HONOUR_AFTER.search(headline, m.end()):
        return "contract", m.group(0)
    m = _OWN_DEAL.search(headline)
    if m:
        return "contract", m.group(0)
    return got


# Money raised FOR A CAUSE is not a round, wherever the cause sits in the
# headline: "Heil Charity Invitational Raises Nearly $8,000 for Local
# Student Scholarships" (fifth review, 2026-10-08).
_CAUSE = re.compile(r"\b(charit\w*|donat\w*|fundrais\w*|giving\s?tuesday|crohn\w*|cancer|"
                    r"golf|invitational|toy drive|food drive|scholarships?|nonprofits?)\b", re.I)


def _kind(headline: str) -> tuple[str, str | None]:
    for name, rx in NEWS_RULES:
        if name == "funding" and _CAUSE.search(headline or ""):
            continue
        m = rx.search(headline or "")
        if m:
            return name, m.group(0)
    return "press", None


# THE CARD'S FURNITURE, AS A WHOLE HEADLINE (engines audit, 2026-12-24). Each
# of these was on a public company page as that company's news: 54 headlines
# that are a card's label, date and reading time ("Requirements December 2026
# - 7 min read", 19 of A-Frame's 25), Harmari's "Sign up on our mailing list"
# thirteen times, "SUBSCRIBE TO HANSEN NEWS", and GoGuardian's "This is some
# text inside of a div block." (Webflow's placeholder, dated 2026-12-14).
# Narrow on purpose, like every rule here: a reading-time chip left in the
# headline after _headline has peeled the ones it can, a headline that OPENS
# with the call, the placeholder sentence itself.
READ_CHIP = re.compile(r"\b\d{1,3}\s*min(?:ute)?s?\.?\s+read\b", re.I)
SIGN_UP = re.compile(r"^\W*(?:sign[\s-]?up\b|subscribe\b|join\s+our\s+(?:mailing\s+list|newsletter)\b)",
                     re.I)
PLACEHOLDER = ("this is some text inside of a div block", "lorem ipsum")


def furniture(head: str) -> str | None:
    """Why a headline is a card's or a page builder's furniture, or None."""
    h = norm(head)
    if READ_CHIP.search(h):
        return f"5. headline {head[:40]!r} carries a reading time: a card's chips, not a headline"
    if SIGN_UP.match(h):
        return f"5. headline {head[:40]!r} is a call to sign up, not a story"
    if h.rstrip(" .") == PLACEHOLDER[0] or h.startswith(PLACEHOLDER[1]):
        return f"5. headline {head[:40]!r} is the page builder's placeholder text"
    return None


def check_news_item(item: dict, texts: dict[str, str], company: dict,
                    today: str | None = None) -> str | None:
    """A sentence naming the rule that refuses the item, or None to keep it."""
    url, head, date = item.get("url") or "", item.get("headline") or "", item.get("date")
    if not date:
        return "1. no date stated on the index or the article"
    today = today or dt.date.today().isoformat()
    if date > today:
        return f"2. date {date} is in the future"
    floor = str(company.get("year_founded") or 2000)
    if date[:4] < str(floor)[:4] and date[:4] < "2000":
        return f"2. date {date} is before {floor}"
    if not own_domain(url, company.get("website") or ""):
        try:
            h = _host(url)
        except ValueError:
            h = url[:80]
        return f"3. {h!r} is not the company's own domain"
    if is_comment(url):
        return "9. a reader's comment on a post, not the company's story"
    if len(head) < MIN_HEAD or len(head) > MAX_HEAD:
        return f"4. headline length {len(head)} is outside {MIN_HEAD}..{MAX_HEAD}"
    # A SECTION INDEX IS NOT AN ITEM. /resources/insights/ matches the article
    # shape (a path segment plus a slug), so a listing page yielded its own
    # og:title - "CredibleMind" - as a news item dated by its JSON-LD. An item
    # is a sentence about something that happened; four words is the same
    # floor the index parser already applies to an anchor.
    if len(head.split()) < 4:
        return f"4. headline {head!r} is {len(head.split())} words, not a story"
    if NAV_CHROME.match(head):
        return f"5. headline {head[:40]!r} is navigation"
    # A SECTION LABEL IS NOT A STORY. jenoptik.com/news/events-and-trade-fairs
    # is a listing page with an article-shaped URL and a <time> tag, and it
    # published itself as the item "Events and Trade fairs" - four words, so
    # the word floor above let it through. The door's own note higher up
    # names this class ("a section index is not an item"); this is the same
    # refusal made explicit. A real headline says what happened; a section
    # label is a noun phrase built out of the site's own furniture.
    if SECTION_LABEL.fullmatch(head.strip()):
        return f"5. headline {head[:40]!r} is a section label, not a story"
    if re.fullmatch(r"[\d\s.,%$]+", head):
        return "5. headline is a bare number"
    if furniture(head):
        return furniture(head)
    hay = norm(" ".join(texts.values()))
    if norm(head) not in hay:
        return f"6. headline {head[:40]!r} does not appear verbatim on any fetched page"
    return None


# ------------------------------------------------------------- the shelf --
# THE RULES THAT NEED A COMPANY'S WHOLE LIST. check_news_item judges one item
# against the pages it came from; these judge the list a company's page would
# show.
#
# shelf_door - furniture, and the two rules about a headline more than one
# item carries - is asked of the whole list wherever one is put together: in
# extract() on what one sweep read, in merge_items() on what the store then
# holds, and in news_door.py over the whole store. One function, so the three
# cannot drift.
#
# cluster_door - rule 7 - is asked of an item ONCE, when it is first read,
# and never again of an item already stored (below).
CLUSTER = 5
MONTH_DAY = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b"
    r"|\b(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b",
    re.I)


def machine_date(src) -> bool:
    """Whether a date_source is markup a reader does not see."""
    src = str(src or "")
    return src in ("json-ld", "og:published", "time") or src.startswith("meta:")


def printed_days(text: str) -> set:
    """Every day a page's text prints: 'YYYY-MM-DD' for a full date, and
    '--MM-DD' for a month and a day however the year is given ("Dec 23")."""
    out = set()
    for rx in (TEXT_DATE, ISO_DATE, US_DATE):
        for m in rx.finditer(text or ""):
            d = parse_date(m.group(0))
            if d:
                out.add(d)
    for m in MONTH_DAY.finditer(text or ""):
        mo, day = MONTHS.get((m.group(1) or m.group(4))[:3].lower()), int(m.group(2) or m.group(3))
        if mo and 1 <= day <= 31:
            out.add(f"--{mo:02d}-{day:02d}")
    return out


def _slug(u: str) -> str:
    try:
        return _norm_url(str(u or "")).rsplit("/", 1)[-1]
    except ValueError:
        return ""


def _copy_slug(u: str) -> str:
    """The last path segment without the "-2" a site adds to a second copy."""
    return re.sub(r"-\d{1,2}\Z", "", _folded(_slug(u)).strip(" .,-_"))


_WORD4 = re.compile(r"[^\W\d_]{4,}")
_WORD3 = re.compile(r"[^\W\d_]{3,}")


def _folded(s: str) -> str:
    """Lower case, percent-escapes undone, accents off: a headline keeps its accents
    and its address drops them."""
    s = unicodedata.normalize("NFKD", up.unquote(str(s or "")))
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def _address_words(url: str) -> set:
    return set(_WORD4.findall(_folded(_slug(url))))


def names_its_address(head: str, url: str) -> bool:
    """Whether a headline is this address's own: three words or more of it stand in
    the address's last segment and are most of the one or of the other, or the
    segment is the headline ("what-is-a-hybrid-pac"). A label ("Want to learn
    more?", a site's own name) is in no story's address."""
    said, at = set(_WORD4.findall(_folded(head))), _address_words(url)
    both = said & at
    if len(both) >= 3 and (len(both) >= 0.6 * len(at) or len(both) >= 0.8 * len(said)):
        return True
    slug, own = _copy_slug(url), re.sub(r"[^a-z0-9]+", "-", _folded(head)).strip("-")
    return min(len(slug), len(own)) >= 12 and min(slug.count("-"), own.count("-")) >= 3 \
        and (own.startswith(slug) or slug == own)


def _ids(url: str) -> set:
    """The numbers that are whole parts of a path, years and months aside: a town's
    number on a site that serves many (crimewatch, 21193 and 8720)."""
    path = up.urlsplit(str(url or "")).path
    return {s for s in path.split("/") if s.isdigit() and len(s) >= 3 and not re.fullmatch(r"(?:19|20)\d\d", s)}


def _apart(a: dict, b: dict) -> bool:
    x, y = _ids(a.get("url")), _ids(b.get("url"))
    return bool(x and y and x != y)


def without_chip(it: dict) -> dict | None:
    """The item with the card's date and reading time taken off its headline, or
    None where what is left is a label ("Requirements", "Year in Review") and not
    a headline: four words, no chip left, no half of a date."""
    head = str(it.get("headline") or "")
    if not READ_CHIP.search(norm(head)):
        return None
    left = _headline(head)[0]
    if left == head or len(left) < MIN_HEAD or len(left.split()) < 4 or furniture(left) \
            or re.search(r"\d[\d/.-]*\Z", left):
        return None
    return {**it, "headline": left}


def _one_story(group: list) -> bool:
    """Whether items sharing a headline are one story at several addresses:
    every one reachable from the first through a pair dated within a day of
    each other (a time zone) or standing at the same last path segment, and no
    pair on two towns' pages of one site (_apart)."""
    def near(a: dict, b: dict) -> bool:
        if _apart(a, b):
            return False
        if _slug(a.get("url")) and _slug(a.get("url")) == _slug(b.get("url")):
            return True
        try:
            return abs((dt.date.fromisoformat(str(a.get("date")))
                        - dt.date.fromisoformat(str(b.get("date")))).days) <= 1
        except ValueError:
            return False
    seen, todo = {0}, [0]
    while todo:
        i = todo.pop()
        for j in range(len(group)):
            if j not in seen and near(group[i], group[j]):
                seen.add(j)
                todo.append(j)
    return len(seen) == len(group)


def _newest_first(items: list) -> list:
    """The newest, on a tie the shortest address (/news/x before /au/news/x), then
    the lowest: the same order on every sweep, whatever order they came in."""
    got = sorted(items, key=lambda x: (len(_norm_url(str(x.get("url") or ""))),
                                       _norm_url(str(x.get("url") or ""))))
    got.sort(key=lambda x: str(x.get("date") or ""), reverse=True)
    return got


def _own_stories(group: list) -> tuple[list, list]:
    """(those of a shared headline's items that stand because their own address says
    it, the second copies of those). Two addresses are one story where neither says
    a word the other lacks beyond the other's own; two that each say something more
    are two ("...-director-lynne-saint" and "...-director-richard-dammery")."""
    own = [it for it in group if names_its_address(it.get("headline") or "", str(it.get("url") or ""))]
    more = {id(it): _address_words(it.get("url")) - set(_WORD4.findall(_folded(it.get("headline") or "")))
            for it in own}
    if any(not m for m in more.values()):
        # (a sibling's address says exactly this headline; one that says something
        # else too is another story under it: "excelsior-empire-..." under
        # "Evergreen Region Selects ...")
        own = [it for it in own if not more[id(it)]]
    stand: list = []
    copies: list = []
    for it in _newest_first(own):
        # (three letters here: "-lea" and "-ana" are two people)
        mine = set(_WORD3.findall(_copy_slug(it.get("url"))))
        twin = next((k for k in stand if not _apart(k, it) and (
            mine <= set(_WORD3.findall(_copy_slug(k.get("url"))))
            or set(_WORD3.findall(_copy_slug(k.get("url")))) <= mine)), None)
        copies.append((it, twin)) if twin else stand.append(it)
    return stand, copies


def shelf_door(items: list) -> tuple[list, list]:
    """(kept, refused) for one company's whole list; each refused item carries
    `why`. Furniture and the shared-headline rules; rule 7 is cluster_door."""
    kept, refused = [], []
    for it in items:
        # a reader's comment stored before the door knew one (is_comment) leaves the
        # next time its list is put together, and news_door.py takes it out of the store
        if is_comment(it.get("url") or ""):
            refused.append({**it, "why": "9. a reader's comment on a post, not the company's story"})
            continue
        why = furniture(it.get("headline") or "")
        # A REAL HEADLINE WITH THE CARD'S CHIP ON IT IS CLEANED, NOT REFUSED
        # (2026-12-24: YuJa's 16 college announcements and KYND's ten were due
        # to leave, "read again on the next sweep" - which follows 12 articles
        # of a newsroom at most, and only what its first page still lists).
        clean = without_chip(it) if why else None
        if clean:
            kept.append(clean)
        elif why:
            refused.append({**it, "why": why})
        else:
            kept.append(it)
    # ONE HEADLINE ON SEVERAL ITEMS IS ONE OF TWO THINGS. 556 stored items on
    # 2026-12-24 repeated a headline their company already showed.
    #
    # 8. THE SAME STORY AT SEVERAL ADDRESSES: the same release under /blog/
    # and /post/ or /de/ and /au/ (Eagle Eye, one story at eleven addresses) -
    # the copies carry one date, give or take a time zone, or one slug. One
    # stands: the newest, on a tie the shortest address (/news/x before
    # /au/news/x), then the lowest, so the choice is the same on every sweep.
    #
    # 5. A LABEL READ AS THE HEADLINE OF DIFFERENT STORIES: the copies carry
    # different dates at different slugs, so they are not one story and the
    # words are not any of theirs. Rule 8 as first built let the newest stand
    # for all of them, and the blind review (2026-12-24) found what that
    # kept: of 543 items it took out, 152 were not the standing item's day
    # and 77 at 38 companies were more than a month from it - Spare Labs'
    # seven press releases (a Series B, TransLink, BC Transit) all headed
    # "Want to learn more?", one left standing under that headline; Kapsch's
    # "Lese den gesamten Artikel"; Ellucian's "Heroes of Higher Ed". Every
    # copy is refused, as furniture, and furniture is read again from its own
    # article (REREAD_RULES), where each story's own <h1> is.
    groups: dict[str, list] = {}
    for it in kept:
        groups.setdefault(norm(it.get("headline") or ""), []).append(it)
    #
    # WHAT AN ADDRESS SAYS COMES BEFORE BOTH (2026-12-24, two blind looks at the
    # 681 items the rules above took out of the store). Real stories left with no
    # copy: both of DroneShield's "Appoints Non-Executive Director", one police
    # department's "Theft from Motor Vehicles" for another's of the same day; and
    # 30 stories stood at a category page's address or another story's while the
    # copy at their own left. So where an address says the headline, that item
    # stands and the rest are judged against it; only where none does are dates
    # and slugs all there is to go by.
    #
    # An item that leaves at an address of its own is refused as a label (5: it is
    # read again from its article); only a true second copy is refused as one (8).
    gone: set = set()
    for group in groups.values():
        if len(group) < 2:
            continue
        head = str(group[0].get("headline") or "")[:40]
        label = f"5. headline {head!r} stands on {len(group)} items"
        stand, copies = _own_stories(group)
        if not stand and _one_story(group):
            stand = _newest_first(group)[:1]
            copies = [(it, stand[0]) for it in group
                      if it is not stand[0] and _copy_slug(it.get("url")) == _copy_slug(stand[0].get("url"))]
        out = {id(it): (it, f"8. the same headline already stands for this company ({k.get('url')})")
               for it, k in copies}
        for it in group:
            if id(it) not in out and not any(it is k for k in stand):
                out[id(it)] = (it, f"{label}, and this address says something else: another story's headline"
                               if stand else f"{label} of different dates: a label, not any one story's headline")
        refused += [{**it, "why": why} for it, why in out.values()]
        gone |= set(out)
    return [it for it in kept if id(it) not in gone], refused


# 7. A MACHINE DATE SHARED BY FIVE OF ONE COMPANY'S ITEMS IS THE TEMPLATE'S,
# not five articles'. A date nobody sees - JSON-LD, article:published_time, a
# <meta>, a <time datetime> - is trusted because a reader could check it
# against the page, and when a site stamps one value on every post nobody can.
# 2026-12-24: 96 companies held 5 or more items on one such date, 893 items
# (sepco 25 of 25 on 2024-10-01, jenzabar 23 on 2026-12-09, holly 18 of 18 on
# 2025-01-22, proofpoint 17 on one og:published). The skeptic's wording: the
# cheapest guard that holds.
#
# IT IS NOT A RULE AGAINST A BUSY DAY, so a date a reader CAN check is never
# counted: one read off the page's own text (index-text, card-date, near-h1, a
# feed, the reader), one the newsroom page prints (`printed`, from
# printed_days: Netchex prints "Dec 23, 2026" on ten posts), and one the
# article's own text prints (item_from_article's date_printed). The first cut
# knew only the newsroom page, and refused Ease Health's 23 items of one day
# while 7 of the 7 articles on file print that day in their own text.
#
# AND IT IS ASKED ONCE, OF AN ITEM BEING READ FOR THE FIRST TIME. The first
# cut asked it of the whole stored list on every sweep, with whatever that
# day's newsroom page printed. A busy day that was excused when it was read
# was deleted on a later sweep, once the index had scrolled past it; and the
# fifth post of a day took out the four already shown (CRIMEWATCH: 19 of 25
# real police posts of 12-19 to 12-21 gone, and the four of 12-23 due to go
# with the next one. Blind review, 2026-12-24). So: stored items are context -
# they count toward the five - and only the new ones can be refused. What a
# newsroom page or an article printed is recorded on the item (date_printed)
# and is not counted again by anything, news_door.py included.
def cluster_door(new: list, stored: list = (), printed: set | None = None) -> tuple[list, list]:
    """Rule 7 for `new`, items not stored before, against `stored`, the same
    company's items already kept. (kept, refused); a kept item whose date
    `printed` shows is marked date_printed in place. `printed` is
    printed_days() of the newsroom pages just read; None means no newsroom
    page was read, and the rule - which needs one - is not asked."""
    if printed is None:
        return list(new), []

    def unseen(it: dict) -> bool:
        return bool(machine_date(it.get("date_source")) and it.get("date")
                    and not it.get("date_printed"))
    same: dict[str, list] = {}
    for it in new:
        if unseen(it) and (it["date"] in printed or f"--{it['date'][5:]}" in printed):
            it["date_printed"] = True
        elif unseen(it):
            same.setdefault(it["date"], []).append(it)
    kept, refused = list(new), []
    for date, group in same.items():
        n = len(group) + sum(1 for it in stored if unseen(it) and it["date"] == date)
        if n < CLUSTER:
            continue
        why = f"7. {n} items share the machine-read date {date} and no page prints it"
        gone = {id(it) for it in group}
        refused += [{**it, "why": why} for it in group]
        kept = [it for it in kept if id(it) not in gone]
    return kept, refused


def _host(u: str) -> str:
    h = (up.urlsplit(u or "").hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def own_domain(url: str, website: str) -> bool:
    """Whether `url` is on the company's own domain: the website's host, or a
    subdomain of it, with or without www. THE DOOR'S RULE 3, in one place, so
    the newsroom probe (fetch_profiles.probe_news) takes no page the door
    would refuse every item of. An address that will not parse is on nobody's
    domain."""
    try:
        site_host, h = _host(website or ""), _host(url or "")
    except ValueError:
        return False
    return bool(site_host) and bool(h) and (h == site_host or h.endswith("." + site_host))


def _norm_url(u: str) -> str:
    p = up.urlsplit(u)
    return f"{_host(u)}{(p.path or '/').rstrip('/').lower()}"


# ---------------------------------------------------------------- extract --
def extract(company: dict, rec: dict, today: str | None = None) -> dict:
    """{state, items, refused} for one company from its stored news pages."""
    pages = [pg for pg in (rec.get("news") or []) if pg.get("html")]
    if rec.get("unread"):
        return {"state": "unread", "items": [], "refused": []}
    if not pages:
        return {"state": "no_news_page" if rec.get("no_news_page") else "unread",
                "items": [], "refused": []}
    texts = {pg["url"]: pg.get("text") or text_of(pg["html"]) for pg in pages}
    by_url: dict[str, dict] = {}
    # THE FEED FIRST, WHEN THERE IS ONE. 676 of these companies publish an
    # RSS or Atom feed and every line of the HTML parsing below exists to
    # recover a date the feed simply states. A feed item is not trusted more
    # than a parsed one - it goes through check_news_item exactly the same,
    # and its own body is what the headline is checked against, which is true
    # by construction and is the point: a feed is the company's own words.
    #
    # The fetch happened in fetch_profiles, so this stays pure and testable.
    for f in (rec.get("feed") or []):
        body = f.get("body") or ""
        if body:
            texts[f["url"]] = body
        for it in f.get("items") or []:
            by_url.setdefault(_norm_url(it["url"]), dict(it))
    # AN "INDEX" MAY ITSELF BE AN ARTICLE. fetch_profiles follows /news/ from
    # a homepage, and on a site whose newsroom link points at the latest post
    # that page IS the post - brinc's did. Parsed as an index, its own
    # headline came back as an anchor pointing at itself with no date beside
    # it, and the site's biggest story ("Raises $125 Million") was refused.
    # Any page whose own url is article-shaped yields its own item first, and
    # its links are still read, because a post page also lists related posts.
    for pg in pages:
        if pg.get("from_index"):
            continue
        if fp.ARTICLE.search(up.urlsplit(pg["url"]).path or ""):
            own = item_from_article(pg["html"], pg["url"])
            if own.get("headline"):
                by_url[_norm_url(pg["url"])] = {**own, "headline_source": "article"}
        for it in items_from_index(pg["html"], pg["url"]):
            by_url.setdefault(_norm_url(it["url"]), it)
    # article pages: the authoritative date, and the article's own headline.
    #
    # THE ARTICLE'S HEADLINE WINS OVER THE CARD'S (engines audit, 2026-12-24).
    # It was used only when the index gave none, so a card's label, date and
    # reading time stayed the headline of a post whose own <h1> we had read:
    # A-Frame's "SOW vs. PWS vs. SOO: What's the Difference, and Which One
    # Should You Use?" was stored as "Requirements December 2026 - 7 min
    # read". Taken only when it passes the door's own headline rules (else the
    # card's stands) and when no other article page read in this sweep prints
    # the same one: an <h1> two posts share is the template's.
    arts = [(pg, item_from_article(pg["html"], pg["url"])) for pg in pages if pg.get("from_index")]
    shared = {}
    for _pg, art in arts:
        shared[norm(art["headline"])] = shared.get(norm(art["headline"]), 0) + 1
    for pg, art in arts:
        k = _norm_url(pg["url"])
        cur = by_url.get(k)
        if art["headline"]:
            art["headline_source"] = "article"
        if cur:
            # near-h1 is the date printed beside the article's own headline,
            # which is what a card's date is a copy of
            if art["date"] and (not cur["date"] or art["date_source"] in ("json-ld", "og:published",
                                                                          "near-h1")):
                if cur["date"] and machine_date(art["date_source"]):
                    # what the card itself printed, in case the shelf refuses
                    # the markup's date (rule 7)
                    cur["_card"] = (cur["date"], cur["date_source"])
                cur["date"], cur["date_source"] = art["date"], art["date_source"]
                cur.pop("date_printed", None)
                if art.get("date_printed"):
                    cur["date_printed"] = True
            if art["headline"] and art["headline"] != cur.get("headline") and (
                    not cur.get("headline")
                    or (shared[norm(art["headline"])] == 1
                        and not check_news_item({**cur, "headline": art["headline"],
                                                 "date": cur.get("date") or today
                                                 or dt.date.today().isoformat()},
                                                texts, company, today))):
                cur["headline"] = art["headline"]
            if art["headline"] and cur.get("headline") == art["headline"]:
                cur["headline_source"] = "article"
        elif art["headline"]:
            by_url[k] = art
    kept, refused = [], []
    for it in by_url.values():
        why = check_news_item(it, texts, company, today)
        if why:
            refused.append({**it, "why": why})
            continue
        k_, rule = kind(it["headline"])
        kept.append({**it, "kind": k_, "kind_rule": rule})
    # what the newsroom pages themselves print, for the shelf's rule 7
    printed = printed_days(" ".join(texts.get(pg["url"]) or "" for pg in pages
                                    if not pg.get("from_index")))
    kept, off = shelf_door(kept)
    kept, off7 = cluster_door(kept, (), printed)
    for it in off + off7:
        # rule 7 refuses the MARKUP'S date. An item whose card printed a date
        # of its own keeps that one; an item with nothing else is refused.
        card = it.pop("_card", None)
        if card and it["why"].startswith("7."):
            kept.append({k: v for k, v in it.items() if k not in ("why", "date_printed")}
                        | {"date": card[0], "date_source": card[1]})
        else:
            refused.append(it)
    kept = [{k: v for k, v in it.items() if k != "_card"} for it in kept]
    kept.sort(key=lambda x: x["date"], reverse=True)
    state = "items" if kept else "none_found"
    # THE DAY THEIR NEWSROOM LAST ANSWERED is the day of the fetch that read a
    # newsroom page (the record's fetched_on), and only when one did: a page
    # the sweep could not re-read is carried forward with its old markup and
    # the reason it failed (fetch_profiles.revisit_news), and items read out
    # of that are not a read.
    answered = any(not pg.get("from_index") and not pg.get("failed") for pg in pages) \
        or any(f.get("items") and not f.get("failed") for f in rec.get("feed") or [])
    return {"state": state, "items": kept[:KEEP], "refused": refused, "printed": printed,
            "read_on": rec.get("fetched_on") if answered else None}


# ONE COMPANY'S PAGE MUST NOT COST THE SWEEP. The extract ran every company in
# one bare loop and wrote the store only after it, so a parser exception on any
# one of 1,796 newsrooms ended the run with nothing written: on 2026-12-17 a
# single href ("https://[link%20removed]") raised ValueError and eight runs in a
# row went red over 40 hours, each reading 600 of 600 sites first. It repeated
# because a red extract skips the commit step, so the index's fetched_on was
# never committed and the same 600 companies sorted first on the next run. The
# fetch stage has had this guard since September (fetch_profiles guarded());
# that fix (cde50199) guarded one call, this guards the stage.
#
# A company whose page raised HAS NOT BEEN READ: it is recorded unread with the
# exception as its reason and keeps what the store already holds for it. More
# than RAISED_SHARE of a run raising is no longer one bad page but a broken
# parser, and that still fails the run - after the others are written.
RAISED_SHARE = 0.05


def extract_all(ids: list, by_id: dict, today: str, load=None) -> tuple[dict, list]:
    """({cid: extract result}, [(cid, why)] for every company whose page raised)."""
    load = load or fp.load
    results, raised = {}, []
    for cid in ids:
        rec = load(cid)
        c = by_id.get(cid)
        if not rec or not c:
            continue
        try:
            results[cid] = extract(c, rec, today)
        except Exception as exc:                           # noqa: BLE001
            why = f"{type(exc).__name__}: {exc}"[:200]
            raised.append((cid, why))
            results[cid] = {"state": "unread", "items": [], "refused": [], "error": why}
    return results, raised


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--measure", action="store_true")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--id", action="append", default=[])
    ap.add_argument("--sample", type=int, default=3)
    a = ap.parse_args()

    import admin
    companies = admin.read_companies()
    seq = companies if isinstance(companies, list) else list(companies.values())
    by_id = {c["id"]: c for c in seq if c.get("id")}
    idx = fp.index()
    ids = a.id or [cid for cid, e in idx.items() if e.get("news")]
    today = dt.date.today().isoformat()

    results, raised = extract_all(ids, by_id, today)

    if a.measure or not a.write:
        tot_items = tot_ref = 0
        by_rule: dict[str, int] = {}
        by_src: dict[str, int] = {}
        print(f"{'company':22} {'state':12} {'items':>5} {'refused':>7}  top refusal")
        for cid, r in sorted(results.items(), key=lambda kv: -len(kv[1]["items"])):
            tot_items += len(r["items"]); tot_ref += len(r["refused"])
            rules: dict[str, int] = {}
            for x in r["refused"]:
                k = x["why"].split(".")[0]
                rules[k] = rules.get(k, 0) + 1
                by_rule[k] = by_rule.get(k, 0) + 1
            for x in r["items"]:
                by_src[x["date_source"] or "?"] = by_src.get(x["date_source"] or "?", 0) + 1
            top = max(rules.items(), key=lambda kv: kv[1])[0] if rules else ""
            print(f"{cid[:22]:22} {r['state']:12} {len(r['items']):5} {len(r['refused']):7}  {top}")
        print(f"\n{len(results)} companies · {tot_items} items kept · {tot_ref} refused")
        print("refusals by rule:", dict(sorted(by_rule.items())))
        print("kept, by date source:", by_src)
        kinds: dict[str, int] = {}
        for r in results.values():
            for x in r["items"]:
                kinds[x["kind"]] = kinds.get(x["kind"], 0) + 1
        print("kept, by kind:", kinds)
        print(f"\nsample of kept items:")
        shown = 0
        for cid, r in results.items():
            for x in r["items"][:1]:
                print(f"  {cid:20} {x['date']}  [{x['kind']}]  {x['headline'][:70]}")
                print(f"  {'':20} {x['url'][:90]}   ({x['date_source']})")
                shown += 1
            if shown >= a.sample * 3:
                break
        print(f"\nsample of refused:")
        shown = 0
        for cid, r in results.items():
            for x in r["refused"][:1]:
                print(f"  {cid:20} {x['why'][:60]:62} {x['headline'][:50]!r}")
                shown += 1
            if shown >= a.sample * 2:
                break

    if a.write:
        store = read_store()
        added = gone = 0
        by_rule: dict[str, int] = {}
        again = []
        for cid, r in results.items():
            before = {_norm_url(i["url"]) for i in (store.get(cid) or {}).get("items") or []}
            off: list = []
            new = merge_items(store, cid, r["items"], r["state"], today, printed=r.get("printed"),
                              read_on=r.get("read_on"), dropped=off)
            after = {_norm_url(i["url"]) for i in new["items"]}
            added += len(after - before)
            gone += len(before - after)
            for x in off:
                k = str(x.get("why") or "?").split(".")[0]
                by_rule[k] = by_rule.get(k, 0) + 1
            if any(str(x.get("why") or "").startswith(REREAD_RULES) for x in off):
                again.append(cid)
        write_store(store)
        print(f"\nwrote {STORE.relative_to(ROOT)}: {len(store)} companies")
        # THE SWEEP'S OWN TALLY. Its log said how many pages were read and
        # never what came of them; "+4 to +64 items, -1 to -52 per sweep" had
        # to be worked out from git afterwards (engines audit, 2026-12-24).
        states: dict[str, int] = {}
        for r in results.values():
            states[r["state"]] = states.get(r["state"], 0) + 1
        print(f"this run: {len(results)} companies extracted "
              f"({', '.join(f'{n} {k}' for k, n in sorted(states.items())) or 'none'}); "
              f"{added} item(s) added, {gone} dropped"
              + (f" ({', '.join(f'{n} by rule {k}' for k, n in sorted(by_rule.items()))})"
                 if by_rule else "")
              + (f"; {gone - sum(by_rule.values())} of those by the {KEEP}-item cap"
                 if gone > sum(by_rule.values()) else ""))
        if again:
            idx = fp.index()
            n = ask_again(idx, again)
            if n:
                fp.save_index(idx)
            print(f"{len(again)} company(ies) lost a stored item to its date or its headline; "
                  f"{n} newsroom page(s) will have their articles followed again on the next sweep")
        if not a.id and not results:
            # A GREEN RUN THAT READ NOTHING is the failure no red X reports:
            # the fetch step can exit 0 having saved no body (a cold runner,
            # an emptied index), and "wrote data/news.json" with nothing
            # extracted would be committed as a sweep.
            print("\nFAIL: the sweep extracted 0 companies: no newsroom body was on disk to read")
            return 1
    if raised:
        print(f"\n{len(raised)} of {len(results)} company page(s) RAISED and were recorded "
              f"unread rather than ending the run:")
        for cid, why in raised[:20]:
            print(f"    {cid}: {why}")
        if len(raised) > 20:
            print(f"    ... and {len(raised) - 20} more")
        if len(raised) > RAISED_SHARE * len(results):
            print(f"\nFAIL: that is more than {RAISED_SHARE:.0%} of the run: a parser is "
                  f"broken, not one page")
            return 1
    return 0


# ------------------------------------------------------------------ store --
# ONE MERGE, TWO WRITERS. This sweep and the model reader's land step
# (news_reader.py --land) both put items into data/news.json, and they put
# them in the same way, through these three functions: a stored url keeps its
# first_seen, the 25 newest are kept, and nothing stored is removed except by
# the shelf door (shelf_door) when its newsroom is read again.
# STORE is read at call time, so a check can point it at a sandbox.
def read_store() -> dict:
    return json.loads(STORE.read_text()) if STORE.exists() else {}


def merge_items(store: dict, cid: str, found: list[dict], state: str, today: str,
                printed: set | None = None, read_on: str | None = None,
                dropped: list | None = None) -> dict:
    """Merge one company's newly read items into `store` (in place) and return
    its new record: {checked_on: today, state, items, read_on}. `printed` is
    what the newsroom pages just read print (extract's), for rule 7; a caller
    that read no newsroom page leaves it None. `read_on` is the day a newsroom
    page answered (extract's), None when none did. `dropped`, when given, is
    filled with the stored items the shelf door took out."""
    cur = store.get(cid) or {"items": []}
    have = {_norm_url(x["url"]): x for x in cur.get("items") or []}
    before = dict(have)
    fresh: list = []
    for x in found:
        k = _norm_url(x["url"])
        was = have.get(k) or {}
        # FIRST_SEEN IS OURS AND NEVER MOVES. The headline is what the
        # company's page says, and if we read it better today then today's
        # reading is the accurate one.
        #
        # This used to skip a URL already stored, which protected the
        # date correctly and the HEADLINE by accident - so a parser fix
        # could never reach anything already published. CenterEdge kept
        # "... Joins <company> as COO Media contact: <person> |
        # <address> | <phone>" on its public page after the trim
        # that removes exactly that had shipped, because the item was
        # stored the day before.
        new = {**x, "first_seen": was.get("first_seen") or today}
        # THE FIRST DATE STICKS (engines audit, 2026-12-24). Replacing the
        # whole item let every sweep re-date it from whatever it read that
        # day, and on GitHub that is the index card on a run whose index did
        # not change (no article is fetched) and the article on a run whose
        # index did: over 14 commits of this file, 12-21 to 12-24, 70 urls
        # changed date two or more times - 67 moves index-text to json-ld and
        # 56 back; one Dataminr item read 12-07 and 12-08 five times. A
        # publication date does not move, so a second reading that disagrees
        # is evidence about the reading, not news about the date.
        #
        # NOT A RANKING OF SOURCES. Ranking article JSON-LD above index text
        # was proposed and is wrong on its own example: Intangles' index
        # prints July 7, 2026, as the article does, and its JSON-LD says
        # 2026-10-07. No source is right often enough to overrule the others,
        # so none does. A stored date that is wrong is put right by taking
        # the item out (the shelf door, news_door.py) and letting the next
        # sweep read it from nothing.
        if was.get("date"):
            # (and what was seen printed stays seen: the flag is the stored
            # one, or this reading's when it is of the same day)
            seen = was.get("date_printed") or (x.get("date_printed") and x.get("date") == was["date"])
            new["date"], new["date_source"] = was["date"], was.get("date_source")
            new.pop("date_printed", None)
            if seen:
                new["date_printed"] = True
        # AND THE ARTICLE'S OWN HEADLINE, ONCE STORED, IS NOT REPLACED BY A
        # CARD'S. On GitHub an article is fetched only on a run whose index
        # changed, so the very next sweep reads the card alone and would put
        # its words back - the same flap as the date. The item says where its
        # headline came from (headline_source: "article") so this can tell;
        # the stored one is trimmed again, so a later trim rule still reaches it.
        if was.get("headline_source") == "article" and new.get("headline_source") != "article" \
                and was.get("headline"):
            new["headline"] = privacy.redact(cut_tail(was["headline"]))[:MAX_HEAD]
            new["headline_source"] = "article"
            new["kind"], new["kind_rule"] = kind(new["headline"])
        if not was:
            fresh.append(new)
        have[k] = new
    # RULE 7, OF THE ITEMS READ FOR THE FIRST TIME ONLY (cluster_door). A
    # cluster can form across sweeps - four items one day, the fifth the next
    # - so what is stored counts toward the five; but only the newcomer can be
    # refused, and what is stored is never asked again. A stored date this
    # sweep's newsroom page prints is recorded as seen, for the same reason.
    if printed is not None:
        for it in before.values():
            if machine_date(it.get("date_source")) and it.get("date") and not it.get("date_printed") \
                    and (it["date"] in printed or f"--{it['date'][5:]}" in printed):
                it["date_printed"] = True
    _kept, late = cluster_door(fresh, list(before.values()), printed)
    for it in late:
        have.pop(_norm_url(it["url"]), None)
    # THE SHELF DOOR, ON WHAT THE STORE WOULD NOW HOLD: furniture and a
    # headline several items share are judged on the whole list, so what was
    # stored before a rule existed is held to it the next time its newsroom is
    # read. An item this refuses leaves the store; if its page still lists it,
    # the next sweep reads it again from nothing.
    shelf, off = shelf_door(list(have.values()))
    if dropped is not None:
        dropped += [x for x in off if _norm_url(x["url"]) in before]
    # (str: an item stored without a date, from before the door refused one,
    # must not stop the merge - main() calls this outside extract_all's guard)
    items = sorted(shelf, key=lambda x: str(x.get("date") or ""), reverse=True)[:KEEP]
    if state == "items" and not items:
        state = "none_found"          # read, and nothing on it stands
    store[cid] = {"checked_on": today, "state": state, "items": items}
    # CHECKED_ON IS THE DAY WE ASKED; READ_ON IS THE LAST DAY THEIR SITE
    # ANSWERED. checked_on is stamped whatever happened, so a newsroom that
    # had refused for three months looked the same as one read this morning:
    # on 2026-12-24, 73 companies in state "unread" still held 1,177 items,
    # every one stamped that day or the day before, and each page printed
    # "read <that day>". read_on moves only on a fetch that read a newsroom
    # page and is otherwise carried forward; a record from before this field
    # has none until its site next answers. What to DO about old items on a
    # silent site is the owner's question; this only stops claiming the read.
    last = max([d for d in (cur.get("read_on"), min(read_on, today) if read_on else None) if d],
               default=None)
    if last:
        store[cid]["read_on"] = last
    return store[cid]


# A STORED ITEM THE SHELF TOOK OUT FOR ITS DATE OR ITS HEADLINE IS READ AGAIN
# FROM ITS ARTICLE. On GitHub an article is fetched only on a run whose index
# page changed (fetch_profiles.revisit_news compares the page's sha with the
# committed one), so an item taken out would wait for its company's next post
# before anything read its own page - and the item's own page is where its
# date and its headline are. Forgetting the sha makes the next sweep find the
# index "changed" and follow its articles (NEWS_ITEMS at most, once). Rule 5
# (furniture, and a label several stories were headed with: each article's own
# <h1> is the cure) and rule 7 (news_door.py --dates; the sweep itself never
# takes a stored item for its date). Not rule 8: one story at two addresses
# is not cured by reading it again.
REREAD_RULES = ("5.", "7.")


def ask_again(idx: dict, cids: list) -> int:
    """Forget the stored sha of each named company's newsroom pages in the
    committed index `idx` (in place). Returns how many pages were touched."""
    n = 0
    for cid in cids:
        for pg in (idx.get(cid) or {}).get("news") or []:
            if not pg.get("from_index") and pg.get("sha"):
                del pg["sha"]
                n += 1
    return n


def write_store(store: dict) -> None:
    STORE.write_text(json.dumps(store, indent=1, sort_keys=True))


if __name__ == "__main__":
    sys.exit(main())
