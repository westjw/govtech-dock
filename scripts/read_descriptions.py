#!/usr/bin/env python3
"""Read the job descriptions the daily crawl deliberately leaves unread.

    python3 scripts/read_descriptions.py --limit 300 --minutes 12   # the nightly step (refresh.yml)
    python3 scripts/read_descriptions.py --limit 50 --company verkada
    python3 scripts/read_descriptions.py --dry-run
    python3 scripts/read_descriptions.py --fill           # the one-time fill: says what it would ask
    python3 scripts/read_descriptions.py --fill --write   # ...and asks, one request a company

1,742 of the 4,452 postings on this board have never had their description
read, and the fix has existed the whole time: seven boards publish the ad text
on the posting page rather than in the list response, `ats.FETCH_DETAILS` turns
that on, and it is off because switching it on would add roughly nine hundred
requests to a daily refresh that already takes twenty minutes against other
people's servers.

So this is that work, taken OUT of the refresh: a bounded number of postings a
night, resumable, rotating so nothing waits forever, and safe to kill at any
moment. Nothing here is on the critical path - if it never runs again the board
is exactly as correct as it is today, only quieter about pay.

IT RAN NOWHERE FROM 2026-08-29 TO 2026-12-24. No workflow and no scheduled
job called it; every one of its 918 cache entries was stamped that one day in
August and 15 of those postings were still on the board. On the night it was
audited 1,440 of 3,026 postings were unread and 834 of them sat on boards
whose own ad reader already existed in ats.py behind the flag. It is a step
of refresh.yml now, before the build, and four things changed with that:

  EACH BOARD TYPE IS READ BY ITS OWN READER (READERS below), not by one
  generic ld+json parse. The generic parse read SmartRecruiters 0 of 100 in
  August (their page carries no JobPosting block; their API does) and finds no
  block on a SuccessFactors posting, whose ad is microdata: 358 unread.

  EVERY ATTEMPT HAS AN OUTCOME AND THE RUN CAN FAIL. read_one() used to turn
  every exception into "no text" and main() exited 0 at any success rate, so
  the 0-of-100 above printed "read 67%" overall and nobody saw it. Outcomes are
  counted per board type (read, gone, refused, robots, no ad on the page, not
  this posting's, error) and a type with TYPE_FLOOR_N attempts or more that
  reads under TYPE_FLOOR of them exits 2. An ad that was read and that the
  store would not or could not keep is "read, not filed": its pay and read
  mark stand, it waits RETRY_DAYS, and it costs the run nothing else.

  A READING IS REFRESHED. A posting whose ad came from its own page is asked
  again after jd_store.REREAD_DAYS; one that failed waits RETRY_DAYS, so a
  dead address is not asked every night once the backlog is gone.

  ONE HOST IS ASKED AT MOST HOST_CAP TIMES A NIGHT. Gainwell has 347 unread
  postings on one host; the pause between requests is not what makes that
  polite. AND A HOST THAT REFUSES IS LEFT ALONE FOR THE NIGHT (REFUSALS_SHUT):
  one 401, 403, 429 or challenge is an answer for the rest of that host's rows,
  never a reason to try the next one, and it is noted for the run
  (ats.note_refused) so no later step asks it either.

THREE MORE THINGS IT READS, since the review of 2026-12-24 counted what was
still unread after a fill and a night's batch (1,390 of 3,092):

  A COMPANY'S OWN PAGE WITH NO JobPosting BLOCK (114 of the 157 asked had their
  ad on the page all the same): the page's own text under the posting's own
  heading (page_ad.posting_ad), from the one request already made. It refuses
  rather than guesses: a listing, an error, a teaser, another title are "not
  read". JazzHR's posting page falls back to it too.

  FIVE VENDORS WHOSE POSTING'S ID WAS SAID TO BE MISSING. Four are in the
  posting's own address (ADP, Oracle, Eightfold, Phenom). Rippling's is not -
  every row carries the board's address - so the board's list is asked once a
  night and the record found by its title; two records under one title are
  filed only where their ads are the same words.

  A CAREERS PAGE THAT PRINTS EVERY AD ON ITSELF (page_ad.sections): asked once
  a night, each title's ad cut at the page's own boundary. A posting at an
  address it shares with another title, or that is the board or the careers page
  itself, is filed and stamped under that address and its own id (`key`, exactly
  jd_store.plan's), never the address alone: the one job on a board today is
  another next week, and it was shown the first one's ad and pay (blind review,
  2026-12-24). No id and no link on the board changes for any of this.

NOT READ HERE, and each is said in the run's own output: IBM (its page answers
our crawler 202 and empty), TriNet Hire (the owner's call, open; by address as
well as by board type - Paylocity was the other until the owner's word of
2026-12-25: _paylocity), linkedin.com (never asked), Workday
whenever ats.WORKDAY_SNAPSHOT is set (WORKDAY_SKIP: always False since the
owner's 2026-12-25 "comply with cloudflare", so Workday is asked live here
like any board, and nothing reads it from his Mac), and a posting on any other
board type at an address it shares.

WHAT READING ONE BUYS. Three things, and they compound:

  - A stated salary. salary.py finds a range in roughly three descriptions out
    of four that state one, and pay is the filter people actually use.
  - Google for Jobs, if it is ever switched back on. functions/_middleware.js
    built a JobPosting block only for postings whose description was read; the
    owner turned the markup off on 2026-10-08 (JOB_MARKUP), because Google
    requires the full description and the board kept none that day; it is
    still off, and switching it on is his call.
  - The difference between "they did not state pay" and "we never looked",
    which the board already reports honestly and which this shrinks.

WHY A CACHE FILE AND NOT A WRITE INTO board.json. board.json is rebuilt from
scratch by every crawl, so anything written into it directly is destroyed on
the next run - and hand-editing it would be the same class of mistake as
hand-editing a history snapshot. What the build needs from each description
lands in data/jd_cache.json keyed by the posting's own url (`url#posting id`
where two titles share it), and build_board
reads that cache for any row whose fetcher returned no description. A cache
entry is therefore always a FALLBACK: a fresher reading from the board itself
always wins.

TWO FILES, ONE JOB EACH. data/jd_cache.json keeps what the BUILD reads: the
text around each pay figure (salary.pay_excerpt), the day the posting was
read and the day it was last tried - never the ad. The ad itself goes to
data/jd/<company_id>.json through jd_store.put, redacted and shaped, where the
role's page fetches it (the owner's ruling of 2026-12-24: "Show it, text in
the public repo"). From 2026-10-08 until that ruling the ad was kept nowhere
in the repository: it went to a gitignored data/jd_local.json that existed in
no checkout, so nothing ever read it. That file is gone.

AFTER A RUN BY HAND, REDRAW. The store marks nothing by itself: a posting
shows its ad once board.json carries `jd_chars` for it, which the nightly
build sets and `quick_rebuild.py --write` sets (selftest holds the two
together, so ads filed with no mark fail the suite until one of them runs).

WHAT IT WILL NOT DO. It does not invent, and it does not retry forever. A
posting whose page will not load is recorded as attempted with no text, which
is a fact about the fetch and not about the job, and it goes to the back of the
rotation rather than being asked again tomorrow. The pay is not parsed here at
all - salary.py runs at build time so that a description read in August picks
up a parser fix made in October, which is the same reason captured rows are
parsed at build rather than at capture.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import pathlib
import re
import sys
import time
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import ad_contacts                                          # noqa: E402
import ats                                                  # noqa: E402
import jd_store                                             # noqa: E402
import page_ad                                              # noqa: E402
import salary                                               # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CACHE = DATA / "jd_cache.json"
# The ads themselves: one file a company, written only through jd_store.
JD = DATA / "jd"

# One request per posting on somebody else's API. ats.DETAIL_PAUSE is 0.2s
# between calls inside a single company's fetch; this is the pause between
# POSTINGS here, deliberately slower, because this script exists to be run
# unattended and a script nobody is watching should be the politest thing on
# the network.
PAUSE = 0.6
# The most one host is asked in one run (see the docstring). 347 postings on
# one career site are three nights, not one.
HOST_CAP = 120
# A posting whose page gave no ad is not asked again for this many days. It
# used to go "to the back of the rotation", which is every night once the
# rotation is shorter than --limit: a company site whose posting pages carry
# no JobPosting block (Samsara's, measured 2026-12-24) would be asked for the
# same 13 pages every night for an answer that does not change.
RETRY_DAYS = 7
# A board type that reads under this share of TYPE_FLOOR_N or more attempts is
# a reader that has stopped working, and the run exits 2 (the step is
# continue-on-error: the night goes on, the annotation is what a person sees).
TYPE_FLOOR, TYPE_FLOOR_N = 0.30, 10
# ...except the one "type" that is not one reader of one vendor's page: a
# company's own careers site. Most of those carry no JobPosting block at all
# (2 of 5 sites asked on 2026-12-24 did), so a low share there is what the web
# looks like, not a broken reader - and a run that fails every night is a run
# nobody reads. Its outcomes are still counted and printed.
NO_FLOOR = {"html"}
# The one-time fill asks a company's whole board once; this is the pause
# between companies.
FILL_PAUSE = 1.0
NEVER_HOSTS = ("linkedin.com",)          # manual.py: LinkedIn is never scraped
# Vendors waiting on the owner's ruling: not asked, whatever board type the
# posting's company is filed as (NO_KEY_TYPES holds the same one by type).
# Paylocity left this list on the owner's word, 2026-12-25.
WAITING_HOSTS = ("trinethire.com",)


def on_workday(url: str) -> bool:
    """Is `url` on Workday's own hosts, whatever board its company is filed as?

    THE SKIP WAS BY BOARD TYPE ONLY until the review of 2026-12-24, and a
    Workday page is not always a Workday company's: a company whose board is
    its own careers page (type html) links two of its roles on its parent's
    Workday tenant, and both stood at rows 36 and 150 of the first night's
    300. The rule is about WHO IS ASKED, so it is held on the address. (Since
    2026-12-25 nothing reads Workday from the owner's Mac - "comply with
    cloudflare" - and the switch it serves, ats.WORKDAY_SNAPSHOT, is off.)"""
    return bool(ats._WORKDAY_HOST.search(_host(url)))


# THE SKIP'S OWN WORDS, said by every run that skips (and pinned by the
# suite). Until 2026-12-25 it named the owner's machine as the one that asks Workday;
# the Mac's Workday read is paused on the owner's word ("comply with
# cloudflare, pause the mac workday read until we are authorized").
WORKDAY_SKIP = "workday (not asked while the Workday snapshot switch is on)"


OUTCOMES = ("read", "gone", "refused", "robots", "no_ad", "not_this_posting", "not_filed", "error")
OUTCOME_WORDS = {"read": "read", "gone": "404/410 or closed", "refused": "403/429",
                 "robots": "robots.txt", "no_ad": "no ad on the page",
                 "not_this_posting": "not this posting's",
                 # the page gave an ad and the store would not or could not keep
                 # it: an address or a number clean() could not take out
                 # (jd_store.refusal), or a text that raised
                 "not_filed": "read, not filed", "error": "other error"}
# A HOST THAT REFUSES IS NOT ASKED AGAIN THAT NIGHT. A refusal used to be
# counted and the loop moved to the next row on the same host: with every
# reader answering 403, one run made 120 requests to one career site (review,
# 2026-12-24), the next night the next 120, and on a 429 ats's own gate sleeps
# up to five minutes before each later request to that host, so one
# rate-limiting host could use up the whole 12-minute budget. A refusal is an
# answer for the rest (the Rippling rule: 40 boards refused us on 2026-12-18
# and stopped two nights). ONE refusal - a 401, a 403, a challenge (at once,
# whatever its status), robots.txt itself refusing, or a 429 - shuts the host
# for the run (2026-12-25, the owner: "comply with cloudflare"; it took two
# 401/403s running until then); its remaining rows are counted HELD and not
# stamped, so they are asked another night - and they count against the
# type's floor, because a board that has started refusing us must still fail
# the step. The refusal is noted for the run (ats.note_refused: a 429 only
# once ats calls it one, after its Retry-After was honoured), so the steps
# after this one ask that host nothing either; a host the run already holds
# refused (ats.refused_host) is not asked at all.
REFUSALS_SHUT = 1
HELD = "held"


class NoAd(Exception):
    """The page answered and carries no ad this reader can find."""


class NotThisPosting(Exception):
    """The page carries an ad, and nothing says it is this posting's."""


class Gone(Exception):
    """The site's own page says the posting has closed."""


# --- one reader per board type ---------------------------------------------
#
# Each takes a worklist row and returns the ad (ats.Ad: flat text, with its
# shape) or raises - AtsError as ats raises it (HTTP status, robots, a 429),
# NoAd, NotThisPosting. None swallows a failure: read_one() names every one.

def _schema_ad(row: dict, *, alone_is_mine: bool) -> str:
    """The ad in the posting page's schema.org JobPosting block.

    ats.jobposting_nodes finds a node alone, in a list or in an @graph, and of
    a list of types (ats._page_postings took `"@type": "JobPosting"` exactly
    and missed the other three). WHICH NODE IS THIS POSTING'S IS NEVER GUESSED:
    the one whose title is the row's, else the one that names the row's own
    address or its last path segment. `alone_is_mine` is for an ATS's own
    posting page, which carries that one posting: a single node there is the
    posting's even when its title is worded differently from the list's. On a
    company's own site it is not - a page with one JobPosting block may be a
    section page - and filing one job's description under another's title is
    worse than having none.
    """
    return _schema_ad_on(ats._page(row["url"]).text or "", row, alone_is_mine=alone_is_mine)


def _schema_ad_on(page: str, row: dict, *, alone_is_mine: bool) -> str:
    """_schema_ad, of a page already read."""
    url = row["url"]
    nodes = ats.jobposting_nodes(page)
    described = [n for n in nodes if isinstance(n.get("description"), str) and n["description"].strip()]
    if not described:
        raise NoAd(url)
    want = ats.plain(str(row.get("title") or "")).casefold()
    mine = [n for n in described if ats.plain(str(n.get("title") or "")).casefold() == want and want]
    if not mine:
        path = urllib.parse.urlsplit(url).path.rstrip("/")
        last = path.rsplit("/", 1)[-1]
        names = lambda n: json.dumps([n.get(k) for k in ("url", "@id", "identifier", "sameAs")])  # noqa: E731
        mine = [n for n in described if url in names(n) or (len(last) >= 6 and last in names(n))]
    if not mine and alone_is_mine and len(described) == 1:
        mine = described
    if len(mine) != 1:
        raise NotThisPosting(url)
    return _shape_of_page(ats.plain_html(mine[0]["description"]), page)


def _shape_of_page(jd: str, page: str) -> str:
    """`jd` in the shape the page draws it, where its own block lost it.

    A site can write its JobPosting description as one flat text (First
    Arriving's three, up to 3,710 characters with no line break) under an ad
    with paragraphs and lists. The lines of the page whose words, run together,
    are exactly the description's are the same ad; any other words and the flat
    text stands. Nothing is added to it and nothing left out."""
    if not jd_store.one_block(str(jd)):
        return jd
    bare = lambda x: re.sub(r"\W+", "", x).casefold()        # noqa: E731
    want = bare(str(jd))
    lines = ats.ad_shape(ats.plain_html(page)).split("\n")
    for i, line in enumerate(lines):
        if not bare(line) or not want.startswith(bare(line)):
            continue
        run = ""
        for k in range(i, len(lines)):
            run += bare(lines[k])
            if run == want:
                return ats.Ad(str(jd), "\n".join(lines[i:k + 1]))
            if not want.startswith(run):
                break
    return jd


def _bamboohr(row: dict) -> str:
    return ats._bamboohr_detail(row["url"].rstrip("/") + "/detail")[0]


_SR_URL = re.compile(r"https://jobs\.smartrecruiters\.com/([A-Za-z0-9_-]+)/(\d+)(?:-[^/?#]*)?/?\Z")


def _smartrecruiters(row: dict) -> str:
    """Through the posting API, as the crawl reads it behind FETCH_DETAILS. The
    public page was asked through the generic ld+json parse on 2026-08-29: 100
    attempts, 0 read, exit 0."""
    m = _SR_URL.match(row["url"])
    if not m:
        raise NotThisPosting(row["url"])
    return ats._smartrecruiters_jd(
        f"https://api.smartrecruiters.com/v1/companies/{m.group(1)}/postings/{m.group(2)}")


def _successfactors(row: dict) -> str:
    """The posting's own page on the career site's host: the ad is microdata
    (itemprop="description"), which no ld+json reader finds. A page that shows
    no posting is the posting closed where the site says so, and otherwise
    says nothing (ats.fetch_successfactors' rule)."""
    origin = ats.successfactors_origin(row["ref"])
    page = ats.successfactors_posting(row["url"], origin)
    if not ats.successfactors_shown(page):
        if ats.successfactors_filled(page):
            raise Gone(row["url"])        # "Sorry, this position has been filled."
        raise NoAd(row["url"])
    return ats.successfactors_ad(page)


def _zohorecruit(row: dict) -> str:
    ad = ats.zoho_ad(row["url"])
    if not ad:
        raise NoAd(row["url"])
    return ad


def _jobvite(row: dict) -> str:
    return ats.jobvite_ad(row["url"], ats.jobvite_slug(row["ref"]))[0]


# One answer several rows are read from (a Rippling board's list, a careers page
# that prints every ad): asked once a run, a failure included, or the second row
# would ask a host that has just refused the first.
_ONCE: dict = {}


def _once(key: tuple, ask):
    if key not in _ONCE:
        try:
            _ONCE[key] = (ask(), None)
        except Exception as exc:          # noqa: BLE001 - raised again below, for every row
            _ONCE[key] = (None, exc)
    got, exc = _ONCE[key]
    if exc is not None:
        raise exc
    return got


def _own_text(page: str, row: dict) -> str:
    """The ad as the page prints it, where it carries no JobPosting block
    (page_ad.posting_ad), with its refusals under this script's names."""
    try:
        return page_ad.posting_ad(page, row.get("title") or "", row.get("others") or (), row["url"])
    except page_ad.Closed as exc:
        raise Gone(row["url"]) from exc
    except page_ad.NotThisPosting as exc:
        raise NotThisPosting(row["url"]) from exc
    except page_ad.NoAd as exc:
        raise NoAd(row["url"]) from exc


_BAMBOO_URL = re.compile(r"https://[a-z0-9-]+\.bamboohr\.com/careers/\d+/?\Z")


def _own_site(row: dict) -> str:
    """A posting on a company's own site. Its JobPosting block where the page
    has one that names it, else the page's own text. An address that is another
    vendor's posting page is read as that vendor's. A page several postings
    share (`shares`) is asked once and each title's own section taken."""
    url = row["url"]
    if row.get("shares"):
        ads = _once(("page", url), lambda: page_ad.sections(ats._page(url).text or "", row.get("titles") or ()))
        ad = ads.get(ats.plain(str(row.get("title") or "")))
        if ad is None:
            raise NoAd(url)
        return ad
    if _BAMBOO_URL.match(url):
        return _bamboohr(row)
    if url.startswith(ats.ADP_POSTING + "?"):
        return _adp(row)
    page = ats._page(url).text or ""
    try:
        block = _schema_ad_on(page, row, alone_is_mine=False)
    except NoAd:
        return _own_text(page, row)
    # A BLOCK MAY HOLD ONLY THE AD'S OPENING (Firescape, 2026-12-24: 442
    # characters in the block, the duties and the requirements on the page under
    # it). The page's own text is taken where it is much longer AND holds the
    # block's opening words, so it is the same ad and more of it. A BLOCK THAT
    # STATES DUTIES AND REQUIREMENTS IS THE AD, whatever else stands under the
    # title (blind review, 2026-12-24: another opening the board does not carry,
    # an equal-opportunity form and a customer story were filed with it); and the
    # titles of the page's other blocks are other openings.
    if {"duties", "needs"} <= page_ad.signs(str(block)):
        return block
    more = [ats.plain(str(n.get("title") or "")) for n in ats.jobposting_nodes(page)]
    others = [*(row.get("others") or ()), *(t for t in more if t and not page_ad.same_title(row.get("title") or "", t))]
    try:
        whole = _own_text(page, dict(row, others=others))
    except Gone:
        raise                             # the page says the posting has closed
    except Exception:                     # noqa: BLE001 - the block was read and stands
        return block
    opening = _squashed(block)[:120]
    return whole if opening and opening in _squashed(whole) and len(whole) > 1.5 * len(block) else block


def _squashed(text: str) -> str:
    return re.sub(r"\W+", " ", text or "").casefold().strip()


def _jazzhr(row: dict) -> str:
    page = ats._page(row["url"]).text or ""
    try:
        return _schema_ad_on(page, row, alone_is_mine=True)
    except NoAd:
        return _own_text(page, row)


def _adp(row: dict) -> str:
    return ats.adp_ad(row["url"], row.get("title") or "")


def _paylocity(row: dict) -> str:
    """The job's own page. A job that is gone answers 200 at /JobNotFound."""
    if not ats.paylocity_job(row["url"]):
        raise NotThisPosting(row["url"])
    got = ats._page(row["url"])
    if urllib.parse.urlsplit(got.url or "").path.rstrip("/").lower().endswith("/jobnotfound"):
        raise Gone(row["url"])
    if ats.paylocity_job(got.url or row["url"]) != ats.paylocity_job(row["url"]):
        raise NotThisPosting(row["url"])
    try:
        return page_ad.paylocity_ad(got.text or "", row["ref"])
    except page_ad.NoAd as exc:
        raise NoAd(str(exc)) from exc
    except page_ad.NotThisPosting as exc:
        raise NotThisPosting(str(exc)) from exc
    except page_ad.Closed as exc:
        raise Gone(str(exc)) from exc


# The most records asked to settle which of several under one title is ours.
RIPPLING_TWINS = 3


def _rippling(row: dict) -> str:
    """The record found by title on the board's list (asked once a run). Two
    records under one title are told apart by nothing the board keeps, so the
    ad is filed only where all of them carry the same words."""
    slug, want = row["ref"], ats.plain(str(row.get("title") or ""))

    def listed():
        got = ats.rippling_records(slug)
        time.sleep(PAUSE)                 # (the record is the next request to the same host)
        return got
    ids = [uuid for title, uuid in _once(("rippling", slug), listed) if title == want]
    if not ids:
        raise Gone(row["url"])            # the list answered and no longer carries it
    if len(ids) > RIPPLING_TWINS:
        raise NotThisPosting(row["url"])
    ads = []
    for i, uuid in enumerate(ids):
        if i:
            time.sleep(PAUSE)
        ads.append(_once(("rippling", slug, uuid), lambda: ats.rippling_ad(slug, uuid, want)))
    if len(set(ads)) != 1:
        raise NotThisPosting(row["url"])
    return ads[0]


READERS = {
    "successfactors": _successfactors,
    "bamboohr": _bamboohr,
    "smartrecruiters": _smartrecruiters,
    "jobvite": _jobvite,
    "zohorecruit": _zohorecruit,
    # an ATS's own posting page carries that posting and no other
    "jazzhr": _jazzhr,
    "breezy": lambda r: _schema_ad(r, alone_is_mine=True),
    "applicantpro": lambda r: _schema_ad(r, alone_is_mine=True),
    "icims": lambda r: _schema_ad(r, alone_is_mine=True),
    "workday": lambda r: _schema_ad(r, alone_is_mine=True),
    # a company's own careers site: only a node, or a heading, that names this posting
    "html": _own_site,
    # the posting's id is in its own address; each answer is held to it and to the title
    "adp": _adp,
    "oracle": lambda r: ats.oracle_ad_at(r["url"], r["ref"], r.get("title") or ""),
    "phenom": lambda r: ats.phenom_ad_at(r["url"], r["ref"], r.get("title") or ""),
    "eightfold": lambda r: ats.eightfold_ad_at(r["url"], r["ref"], r.get("title") or ""),
    # its id is not on the board: looked up on the board's own list
    "rippling": _rippling,
    # its number is in its own address, its company's board on its page
    "paylocity": _paylocity,
}
# The types whose reader can tell postings at ONE address apart, and so the
# only ones asked about an address two titles share, or the board's own.
SHARED_TYPES = {"html", "rippling"}
# Where a type's requests go when it is not the posting's address: what the
# host cap and the refusal rule count.
ASKED_HOST = {"rippling": urllib.parse.urlsplit(ats.RIPPLING_BOARD).hostname}
# Boards that publish the description only on the posting page, AND give that
# posting a page of its own. Everything else either hands the description over
# in the list response we already make - those are free and already read - or
# has nothing a second request would find.
#
# RIPPLING IS THE INSTRUCTIVE CASE, and it is why this is not just "every
# type ats.py has a detail reader for". Its postings all carry the BOARD's url
# - 90 postings across 21 urls, `ats.rippling.com/<slug>/jobs` - so there is no
# per-posting page to open. Fetching it 90 times would download the same JS
# shell 90 times, find no JobPosting block in any of them, and record 90
# postings as read-and-empty, which is a false "they stated no pay" written 90
# times over. Caught by a real run returning 1 of 12; the eleven were all
# Rippling asking the same url. It was excluded for that until 2026-12-24; it
# is read now by its own reader, which never opens that address (_rippling).
#
# The rule this encodes is held per POSTING, not per type (worklist): an
# address that two different titles at one company carry, or that is the
# company's board itself, is asked only by a reader that finds each posting's
# own ad there (SHARED_TYPES), and every such row is keyed per posting.
# check_jd_backfill_targets_real_pages re-derives that from the board rather
# than trusting this set.
DETAIL_TYPES = set(READERS)
# In READERS and in the list answer too: the list's copy of the ad comes with
# its line breaks gone (jd_store.one_block), or as a teaser. The nightly crawl
# and --fill file it as it is, and the posting's own page is asked for the shape.
FLAT_IN_THE_LIST = {"zohorecruit"}
# Unread, with no reader: counted and said by every run, never asked.
NO_KEY_TYPES = {"trinethire": "the owner's call (robots content signals)",
                "ibmcareers": "its page answers our crawler 202 and empty"}


def load(p: pathlib.Path, default):
    try:
        return json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return default


def write_atomic(p: pathlib.Path, obj) -> None:
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n")
    tmp.replace(p)


def _host(url: str) -> str:
    return (urllib.parse.urlsplit(url or "").hostname or "").lower()


def asked_host(row: dict) -> str:
    """The host a row's requests go to."""
    return ASKED_HOST.get(row.get("ats")) or _host(row["url"])


def _under(url: str, hosts) -> bool:
    return any(_host(url) == h or _host(url).endswith("." + h) for h in hosts)


def _days_since(day: str, today: dt.date) -> int:
    try:
        return (today - dt.date.fromisoformat(day)).days
    except (TypeError, ValueError):
        return 10 ** 6


def worklist(board: dict, companies: list, only: str | None, today: dt.date | None = None,
             skipped: collections.Counter | None = None) -> list[dict]:
    """One row per posting ADDRESS that should be asked, in rotation order - or
    per posting, where an address carries more than one title.

    `key` is what a row is filed and stamped under: its address, or
    `address#posting id` where the address is no one posting's (`shares`): two
    titles carry it, or it is the company's board or careers page - THAT ONE
    EVEN WITH ONE JOB ON IT, because next week's one job stands at the same
    address (jd_store.plan's own rule, so the build finds the ad where it
    looks and never under the job that came after).

    WHAT IS ASKED: a posting on a board type with a reader here, at an address
    of its own, whose ad is not on file (data/jd/) - or is on file from the
    posting's own page and older than jd_store.REREAD_DAYS. An ad the nightly
    crawl files from the board's list answer is never asked for: the next
    crawl refreshes it at no cost.

    WHAT IS NOT, counted into `skipped` by reason: an address two different
    titles at the company carry or that is the company's board, on a type whose
    reader cannot tell them apart (SHARED_TYPES), a board type with no reader
    here - which includes every type whose LIST answer carries the ads, where
    the crawl found none for this posting -, linkedin.com, the vendors waiting
    for the owner (WAITING_HOSTS), Workday under the snapshot switch
    (WORKDAY_SKIP; off since 2026-12-25) - the board type AND any address on
    Workday's hosts (on_workday) -
    one whose last attempt failed inside RETRY_DAYS (so a killed run picks up
    where it stopped: what it read is on file, what failed waits).

    ROTATION, NOT A QUEUE. Ordered by when we last TRIED - never attempted
    first, then oldest attempt - so a posting whose page fails every night
    cannot sit at the head of the list starving everything behind it. Same
    shape as the render rotation in build_board, and for the same reason: the
    failure mode of a plain queue is that the first hundred broken things
    become the only hundred things you ever try.
    """
    today = today or dt.date.today()
    skipped = skipped if skipped is not None else collections.Counter()
    cache = load(CACHE, {})
    by_id = {c.get("id"): c for c in companies}
    import build_board                                      # noqa: E402 - half a second, once a run
    boards = build_board.own_board_addresses(companies, board.get("organizations"))
    titles: dict[tuple, set] = collections.defaultdict(set)
    open_at: dict[str, set] = collections.defaultdict(set)    # company -> every title it has open
    for p in board.get("postings", []):
        titles[(p.get("company_id"), p.get("url"))].add(p.get("title"))
        open_at[p.get("company_id")].add(p.get("title"))
    docs: dict[str, dict] = {}
    rows: dict[tuple, dict] = {}
    for p in board.get("postings", []):
        cid, url = p.get("company_id"), p.get("url")
        if only and cid != only:
            continue
        if not url or p.get("source") == "hq":
            continue
        c = by_id.get(cid) or {}
        a = c.get("ats") or {}
        atype = (a.get("type") or "").lower()
        if p.get("source") == "manual":
            # A card somebody captured from a careers page: its address is
            # whatever page the card linked, on any site, so it is read as a
            # company's own page is - only a block that names this posting -
            # whatever board the company is on.
            atype = "html"
        if atype not in READERS:
            # EVERY OTHER TYPE IS SAID TOO (merged review, 2026-12-24). Only
            # NO_KEY_TYPES was counted, so a posting on a board whose list answer
            # carries the ads (comeet, lever, greenhouse, ashby...) and gave none
            # for this one was neither asked nor listed, and the run's counts did
            # not add up to its own "have no ad on file".
            if not p.get(jd_store.MARK):
                skipped[f"no reader for {atype}" if atype in NO_KEY_TYPES else
                        f"no ad in the list answer: {atype}" if atype else
                        "no board type on file for its company"] += 1
            continue
        if cid not in docs:
            docs[cid] = jd_store.load(JD, cid)
        shares = len(titles[(cid, url)]) > 1 or jd_store.at(url) in boards.get(cid, ())
        if shares and not p.get("id"):
            continue                      # (nothing to file it under)
        key = f"{url}#{p['id']}" if shares else url
        have = docs[cid].get(key)
        if shares and not jd_store.has_text(have) and p["id"] in ((docs[cid].get(url) or {}).get("ids") or ()):
            have = docs[cid][url]         # read while it stood there alone: its own, and re-read when old
        # (a page read and itself without a line break waits like any other)
        flat = atype in FLAT_IN_THE_LIST and jd_store.has_text(have) and have.get("source") != "detail" \
            and jd_store.one_block(have["text"])
        if jd_store.has_text(have) and not flat and (have.get("source") != "detail"
                                        or _days_since(have.get("read_on"), today) < jd_store.REREAD_DAYS):
            continue
        if p.get(jd_store.MARK) and not jd_store.has_text(have):
            continue                      # its ad is on file under another address of the same job
        if ats.WORKDAY_SNAPSHOT and (atype == "workday" or on_workday(url)):
            skipped[WORKDAY_SKIP] += 1
            continue
        if _under(url, NEVER_HOSTS):
            skipped["linkedin.com (never asked)"] += 1
            continue
        if _under(url, WAITING_HOSTS):
            skipped["waiting for the owner (TriNet Hire)"] += 1
            continue
        ref = a.get("ref")
        if shares and atype not in SHARED_TYPES:
            skipped["no page of its own (shares its address)"] += 1
            continue
        prev = cache.get(key) or {}
        tried = prev.get("tried") or ""
        # (`why` is the last attempt's failure: a re-read that fails keeps the
        # old reading's `read_on`, and must wait like any other failure rather
        # than be asked every night because it "was read once")
        if tried and (prev.get("why") or not prev.get("read_on")) and _days_since(tried, today) < RETRY_DAYS:
            skipped[f"failed inside {RETRY_DAYS} days"] += 1
            continue
        row = rows.setdefault((cid, key), {
            "url": url, "key": key, "shares": shares, "titles": sorted(t for t in titles[(cid, url)] if t),
            "others": sorted(t for t in open_at[cid] if t and t != p.get("title")), "title": p.get("title"), "company": p.get("company"),
            "company_id": cid, "ats": atype, "ref": ref, "ids": [],
            "reread": jd_store.has_text(have), "tried": tried})
        if p.get("id"):
            row["ids"].append(p["id"])
    out = sorted(rows.values(), key=lambda r: (r["tried"] or "", r["key"]))
    return interleave(out)


def interleave(rows: list[dict]) -> list[dict]:
    """Round-robin by company, keeping the rotation order between companies.

    Sorted by attempt date alone, a run of 150 lands 150 requests on ONE
    company's API in a row - Adtran had 8 unread postings at the head of the
    list and a bigger board would have had all 150. The pause between calls is
    what makes this polite in aggregate; hitting one host 150 times in ninety
    seconds is not polite however long the pause is.

    So companies take turns, and the order companies take their first turn in
    is still the rotation order - a company nothing has ever been read from
    still goes before one read last week.
    """
    order: list[str] = []
    by_co: dict[str, list[dict]] = {}
    for r in rows:
        cid = r["company_id"] or ""
        if cid not in by_co:
            by_co[cid] = []
            order.append(cid)
        by_co[cid].append(r)
    out: list[dict] = []
    while order:
        for cid in list(order):
            out.append(by_co[cid].pop(0))
            if not by_co[cid]:
                order.remove(cid)
    return out


def capped(rows: list[dict], limit: int, host_cap: int = HOST_CAP) -> tuple[list[dict], int]:
    """The first `limit` rows with no host asked more than `host_cap` times,
    and how many rows the host cap held back for another night. A Rippling
    board's first row costs two: its list, then its record."""
    per: collections.Counter = collections.Counter()
    out, held = [], 0
    listed: set = set()
    for r in rows:
        if len(out) >= max(0, limit):
            break
        h = asked_host(r)
        cost = 2 if r.get("ats") == "rippling" and r.get("ref") not in listed else 1
        if per[h] + cost > host_cap:
            held += 1
            continue
        per[h] += cost
        if cost == 2:
            listed.add(r.get("ref"))
        out.append(r)
    return out, held


def outcome_of(exc: BaseException) -> str:
    """Which of OUTCOMES a failed read is. The kinds a person acts on
    differently: the posting is gone (their answer), we were refused (ours to
    respect, never to work around), the page has no ad a reader found (a
    reader to fix), or something else broke."""
    if isinstance(exc, (Gone, ats.PostingClosed)):
        return "gone"                     # (a hop to the site's list is the posting closed)
    if isinstance(exc, NoAd):
        return "no_ad"
    if isinstance(exc, (NotThisPosting, ats.OtherPosting)):
        return "not_this_posting"
    if isinstance(exc, ats.RobotsRefused):
        return "robots"
    if isinstance(exc, ats.RateLimited) or ats._rippling_refused(exc):
        return "refused"                  # (a Cloudflare challenge is one, whatever its status)
    m = re.match(r"HTTP (\d{3})\b", str(exc)) if isinstance(exc, ats.AtsError) else None
    if m:
        return "gone" if m.group(1) in ("404", "410") else "refused" if m.group(1) in ("401", "403", "429") else "error"
    return "error"


def read_one(row: dict) -> tuple[str, str]:
    """(the description behind one posting, "read") or ("", why not)."""
    return attempt(row)[:2]


def refusing(kind: str, exc) -> bool:
    """Was this read the host refusing us: a 401/403/429 or a challenge
    (outcome 'refused'), or robots.txt itself answering one (ats.refused_us)?
    robots.txt asking crawlers not to read a path is not: it is about the
    path, and the host's other rows are asked."""
    return kind == "refused" or (exc is not None and ats.refused_us(exc))


def note_refusal(host: str, exc) -> None:
    """Note a refusal for the run (ats.note_refused), so every later step
    leaves the host alone. A 429 is noted only where ats calls it a refusal
    (it came again after its hold, or asked for longer than the gate holds
    a host): a single "slow down" shuts the host for this step alone. Not
    where ats.NOTE_REFUSALS_SEEN is off (the suite's preamble).

    UNDER THE HOST THAT ANSWERED (2026-12-25, "comply with cloudflare"): a
    read whose redirect took it to another host that refused is that host's
    refusal (ats.answered_host), never the host first asked (`host`, the
    fallback where the error names none), which only said "go there". A
    refusal noted where it was met is not noted again: a host refused
    earlier (RefusedEarlier; RefusalsUnread among them - records that would
    not read refuse nothing - and a host the Mac's own rule refuses, which
    is no refusal this job met), or robots.txt refusing us (RobotsRefused:
    robots.py noted the host whose robots.txt answered, which a redirect
    makes another than the host asked)."""
    if not ats.NOTE_REFUSALS_SEEN or not host:
        return
    if isinstance(exc, (ats.RefusedEarlier, ats.RobotsRefused)):
        return
    if rate_limited(exc) and not getattr(exc, "refusal", False):
        return
    ats.note_refused(ats.answered_host(exc) or host, " ".join(str(exc or "refused").split())[:200])


def rate_limited(exc) -> bool:
    """Was this failure the host saying "slow down" (a 429)?"""
    return isinstance(exc, ats.RateLimited) or (
        isinstance(exc, ats.AtsError) and bool(re.match(r"HTTP 429\b", str(exc))))


# A posting that says its description is somewhere else (a link, a PDF, a mailbox)
# is not that description: a county's posting was its hiring conditions and "Click
# here to view the full job description" (2 of 236 read by eye, 2026-12-24). A long
# ad that also offers a PDF of itself is an ad.
_ELSEWHERE = re.compile(r"\b(?:click here|follow (?:this|the) link|for (?:a|the|our))\b[^.\n]{0,40}"
                        r"\b(?:full|complete|detailed) (?:job |position |role )description\b"
                        r"(?! of (?!(?:the|this) (?:job|position|role)))", re.I)
ELSEWHERE_MAX = 4000


def attempt(row: dict) -> tuple[str, str, BaseException | None]:
    """read_one, with the exception a failed read raised (main() needs to
    tell a 429 from a 403, and to note a refusal for the run: REFUSALS_SHUT).

    NOTHING IS SWALLOWED UNNAMED. This runs unattended over thousands of
    third-party pages; one 500 must not end the run, and a page that did not
    load is recorded as a page that did not load rather than as a posting with
    no description. But "it failed" is not one fact: until 2026-12-24 every
    exception came back as "" and a whole board type reading 0 of 100 looked
    like a slow night.
    """
    reader = READERS.get(row.get("ats"))
    if reader is None:
        return "", "error", None
    try:
        jd = reader(row)
    except Exception as exc:              # noqa: BLE001 - named, by outcome_of
        return "", outcome_of(exc), exc
    if not isinstance(jd, str) or len(jd.strip()) < jd_store.MIN_CHARS:
        return "", "no_ad", None          # a label, a teaser, an empty field: not an ad
    if len(jd) < ELSEWHERE_MAX and _ELSEWHERE.search(jd):
        return "", "no_ad", None          # it says itself that the full description is not here
    return jd, "read", None


def report(counts: dict) -> tuple[list[str], list[str]]:
    """(the outcome table, the board types under the floor)."""
    lines, low = [], []
    for atype in sorted(counts, key=lambda t: -sum(counts[t].values())):
        c = counts[atype]
        n = sum(c.get(k, 0) for k in OUTCOMES)
        held = c.get(HELD, 0)
        parts = ", ".join(f"{c[k]} {OUTCOME_WORDS[k]}" for k in OUTCOMES if c.get(k))
        lines.append(f"  {atype:<16} {c.get('read', 0):>4} of {n:<4} read   ({parts})"
                     + (f"; {held} held: host refused, not asked" if held else ""))
        # (a row held because its host refused is a row this type did not read:
        # without it a refusing host would be 0 of 2 and under TYPE_FLOOR_N)
        if atype not in NO_FLOOR and n + held >= TYPE_FLOOR_N and c.get("read", 0) / (n + held) < TYPE_FLOOR:
            low.append(atype)
    return lines, low


# --- the one-time fill -------------------------------------------------------

def fill(board: dict, companies: list, only: str | None, limit: int, write: bool) -> int:
    """File the ads the boards hand over in their LIST answer, without a crawl.

    The nightly build files these from the rows it already fetches. This is
    for the day the store is new (or lost): each company with a posting the
    board read (jd_seen) and no ad on file has its board asked ONCE, through
    ats.fetch as the crawl asks it, and every row that is a posting on the
    board - same address, same title - has its ad filed through jd_store.put.

    board.json IS NOT TOUCHED, so nothing is marked: run `quick_rebuild.py
    --write` afterwards (or wait for the nightly build) and the role pages show
    them. Dry by default; resumable, since a company whose ads are all on file
    is not asked again; never Workday, never an html page (the build's page
    reader is the only thing that reads those), never a model.
    """
    by_id = {c.get("id"): c for c in companies}
    want: dict[str, list] = collections.defaultdict(list)
    for p in board.get("postings", []):
        if p.get("jd_seen") and p.get("source") == "ats" and p.get("url") and p.get("id"):
            want[p.get("company_id")].append(p)
    todo = []
    for cid in sorted(want):
        a = (by_id.get(cid) or {}).get("ats") or {}
        atype = (a.get("type") or "").lower()
        if only and cid != only:
            continue
        if atype in ("", "unknown", "html", "workday") or (atype in READERS and atype not in FLAT_IN_THE_LIST) \
                or a.get("ref") is None:
            continue
        ads = jd_store.load(JD, cid)
        on_file = {i for e in ads.values() if jd_store.has_text(e) for i in e.get("ids") or ()}
        missing = [p for p in want[cid] if p["id"] not in on_file]
        if missing:
            todo.append((cid, atype, a, missing))
    by_type = collections.Counter(t for _, t, _, _ in todo)
    print(f"{len(todo):,} company board(s) hold {sum(len(m) for *_, m in todo):,} posting(s) the board read "
          f"and no ad on file: " + (", ".join(f"{n} {t}" for t, n in by_type.most_common()) or "none"))
    todo = todo[:max(0, limit)] if limit else todo
    if not write:
        for cid, atype, _a, missing in todo[:12]:
            print(f"  would ask  {cid} ({atype}): {len(missing)} posting(s)")
        if len(todo) > 12:
            print(f"  ... and {len(todo) - 12:,} more company(ies)")
        print("(dry run: nothing asked, nothing written; --write asks one request a company)")
        return 0
    today = dt.date.today().isoformat()
    import build_board                                      # noqa: E402 - heavy; the fill only
    boards = build_board.own_board_addresses(companies, board.get("organizations"))
    filed: collections.Counter = collections.Counter()
    asked: collections.Counter = collections.Counter()
    failed: collections.Counter = collections.Counter()
    try:
        for i, (cid, atype, a, missing) in enumerate(todo):
            if i:
                time.sleep(FILL_PAUSE)
            asked[atype] += 1
            try:
                rows = ats.fetch(a)
            except Exception as exc:      # noqa: BLE001 - one board must not end the fill
                failed[atype] += 1
                print(f"  {cid} ({atype}): not read ({outcome_of(exc)})")
                continue
            # a posting is the row with its address AND its title; texts are
            # grouped so one ad advertised in three places is one entry
            groups: dict[tuple, list] = collections.defaultdict(list)
            for p in missing:
                groups[(p["url"], ats.plain(p.get("title") or ""))].append(p["id"])
            # every title the BOARD carries at each address, not only the missing
            # ones: an address of several titles is keyed per posting, always
            # (jd_store.plan's rule; the nightly build would re-key it otherwise)
            titles_at: dict[str, set] = collections.defaultdict(set)
            for p in board.get("postings", []):
                if p.get("company_id") == cid:
                    titles_at[p.get("url")].add(p.get("title"))
            own_boards = boards.get(cid, set())
            texts_at: dict[str, set] = collections.defaultdict(set)
            found = {}
            for r in rows:
                key = (jd_store.key_of(r, _published(r.get("url"))), ats.plain(r.get("title") or ""))
                jd = r.get("jd") if isinstance(r.get("jd"), str) and not r.get("_jd_is_teaser") else ""
                if key in groups and jd.strip():
                    found[key] = ats.ad_shape(jd)
                    texts_at[key[0]].add(jd_store.digest(jd_store.clean(found[key])[0]))
            for (url, title), ids in groups.items():
                text = found.get((url, title))
                if not text:
                    continue
                # (two ads at one address are never one entry, and one ad is
                # never two titles', and an ad at the board's own address is
                # one posting's: jd_store.plan's rules)
                if len(texts_at[url]) < 2 and len(titles_at[url]) < 2 and jd_store.at(url) not in own_boards:
                    lots = [(url, ids)]
                else:
                    lots = [(f"{url}#{i}", [i]) for i in sorted(ids)]
                for key, lot in lots:
                    try:
                        if jd_store.put(JD, cid, key, text, "list", today, lot) is not None:
                            filed[atype] += len(lot)
                        else:            # said, never silent: a refused ad is a job shown without one
                            why = jd_store.refusal(text) or "no text"
                            print(f"  {cid} ({atype}): \"{title}\" was read and not filed ({why})")
                    except Exception as exc:  # noqa: BLE001 - one ad must not end the fill
                        print(f"  {cid} ({atype}): one ad could not be filed ({type(exc).__name__})")
    except KeyboardInterrupt:
        print("\n  stopped - what was filed stays filed; run it again to go on")
    for t in sorted(asked):
        print(f"  {t:<16} {asked[t]:>3} board(s) asked, {failed[t]} did not answer, "
              f"{filed[t]:,} posting(s) have their ad on file")
    print(f"filed {sum(filed.values()):,} posting(s)' ads under data/jd/. board.json was not touched: "
          f"run quick_rebuild.py --write (or wait for the nightly build) to mark them")
    return 0


def _published(url) -> str:
    """A fetched row's address as the board publishes it (build_board.safe_url),
    which is what a posting's `url` and the store's key are."""
    import build_board                                      # noqa: E402 - heavy; the fill only
    return build_board.safe_url(url or "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=150,
                    help="how many postings to read this run (default 150); with --fill, "
                         "how many companies (default: all)")
    ap.add_argument("--minutes", type=float, default=0,
                    help="stop cleanly after this many minutes (the nightly step's own timeout is a kill, "
                         "which loses up to 25 postings' attempt stamps)")
    ap.add_argument("--company", help="only this company id")
    ap.add_argument("--dry-run", action="store_true",
                    help="say what would be read, fetch nothing, write nothing")
    ap.add_argument("--fill", action="store_true",
                    help="the one-time fill of data/jd/ from the boards' list answers (dry unless --write)")
    ap.add_argument("--write", action="store_true", help="with --fill: ask the boards and file the ads")
    a = ap.parse_args()

    board = load(DATA / "board.json", {})
    companies = load(DATA / "companies.json", [])
    if isinstance(companies, dict):
        companies = companies.get("companies", [])
    if not board.get("postings"):
        print("no board.json to work from - run build_board.py first",
              file=sys.stderr)
        return 1
    if a.fill:
        return fill(board, companies, a.company, a.limit if "--limit" in sys.argv else 0, a.write)

    if not a.dry_run and (n := jd_store.pass_on(JD, board["postings"])):
        print(f"{n} ad(s) on file moved to the company that took their board over: not asked for again")
    skipped: collections.Counter = collections.Counter()
    today_d = dt.date.today()
    work = worklist(board, companies, a.company, today_d, skipped)
    postings = board["postings"]
    total_unread = sum(1 for p in postings if not p.get("jd_seen"))
    no_text = sum(1 for p in postings if not p.get(jd_store.MARK))
    print(f"{total_unread:,} postings have no description read and {no_text:,} of {len(postings):,} "
          f"have no ad on file; {len(work):,} address(es) can be asked tonight")
    for why, n in sorted(skipped.items(), key=lambda kv: -kv[1]):
        print(f"  not asked: {n:>4}  {why}")
    if not work:
        return 0

    todo, held = capped(work, a.limit)
    never = sum(1 for r in todo if not r["tried"])
    print(f"reading {len(todo):,} this run "
          f"({never} never attempted, {sum(1 for r in todo if r['reread'])} due a re-read, "
          f"oldest attempt {todo[0]['tried'] or 'never'}"
          + (f"; {held} held back by the {HOST_CAP}-a-host cap" if held else "") + ")")
    if a.dry_run:
        for atype, n in collections.Counter(r["ats"] for r in todo).most_common():
            print(f"  would read  {n:>4}  {atype}")
        for r in todo[:10]:
            print(f"  would read  {r['company']} - {r['title']}")
        if len(todo) > 10:
            print(f"  ... and {len(todo) - 10:,} more")
        return 0

    cache = load(CACHE, {})
    _ONCE.clear()
    today = today_d.isoformat()
    got = asked = 0
    counts: dict = collections.defaultdict(collections.Counter)
    in_a_row: collections.Counter = collections.Counter()     # host -> 401/403s running
    shut: dict[str, str] = {}                                 # host -> why it is not asked again tonight
    started = time.monotonic()
    try:
        for i, r in enumerate(todo):
            host = asked_host(r)
            if host not in shut:
                # (a host the run already holds refused - this step or another -
                # is not asked: ats.refused_host, 2026-12-25)
                earlier = ats.refused_host(r["url"]) or ats.refused_host(host)
                if earlier:
                    shut[host] = f"refused earlier this run: {earlier[:80]}"
                    print(f"  {host} {shut[host]}: not asked")
            if host in shut:
                counts[r["ats"]][HELD] += 1                   # not stamped: asked another night
                continue
            if asked:
                time.sleep(PAUSE)
            if a.minutes and time.monotonic() - started > a.minutes * 60:
                print(f"  {a.minutes:g} minutes are up after {i} of {len(todo)}: the rest wait for the next run")
                break
            asked += 1
            jd, kind, exc = attempt(r)
            if refusing(kind, exc):
                in_a_row[host] += 1
                if rate_limited(exc) or in_a_row[host] >= REFUSALS_SHUT:
                    shut[host] = "429" if rate_limited(exc) else (
                        "1 refusal" if in_a_row[host] == 1 else f"{in_a_row[host]} refusals running")
                    print(f"  {host} refused ({shut[host]}): not asked again this run")
                note_refusal(host, exc)
            else:
                in_a_row[host] = 0
            filed = None
            if jd:
                # ONE AD THAT WILL NOT FILE COSTS ONLY ITSELF. put() sat outside
                # any try and before the stamp below: a text that raised in the
                # store ended the step with the row unstamped, so it was asked
                # again FIRST every night (review, 2026-12-24).
                try:
                    filed = jd_store.put(JD, r["company_id"], r["key"], ats.ad_shape(jd), "detail",
                                         today, r.get("ids") or [])
                except Exception:         # noqa: BLE001 - named: not_filed
                    filed = None
                if filed is None:
                    kind = "not_filed"
            counts[r["ats"]][kind] += 1
            # STAMPED WHETHER OR NOT IT WORKED, and stamped even when it did
            # not, because that is what moves a failing posting to the back of
            # the rotation. Recording only successes is how a queue turns into
            # a hundred broken urls retried forever.
            # THE CACHE KEEPS ONLY THE TEXT AROUND PAY FIGURES (salary.faithful_excerpt):
            # it is what the build parses, from the flat text, as it has been
            # since the launch audit of 2026-10-06. `read_on` says the description
            # was read, which is what makes "no salary stated" true for an empty
            # excerpt. THE AD ITSELF goes to data/jd/ through the one writer
            # (jd_store.put: addresses and numbers out, shape kept).
            # (`ids`: whose reading it is, for the night another job stands at
            # the same address: build_board.jd_backfilled)
            entry = {"tried": today, "ids": sorted(r.get("ids") or [])}
            if jd:
                # (and masked like the ad: the lines round a figure may say where to
                # write, "send your salary needs to ...", and this file is public
                # too - two careers mailboxes stood in it on 2026-12-24)
                entry["pay_text"] = salary.faithful_excerpt(
                    ad_contacts.scrub_numbers(ad_contacts.scrub_addresses(jd)))
                entry["read_on"] = today
                if filed is None:
                    # read (the pay and the read mark are true) and no ad on
                    # file: `why` makes it wait RETRY_DAYS like any failure,
                    # or it would be asked every night for the same answer
                    entry["why"] = kind
                else:
                    got += 1
            else:
                entry["why"] = kind
                if (cache.get(r["key"]) or {}).get("read_on"):
                    # a previous run read it; keep that reading and only restamp
                    entry = dict(cache[r["key"]], tried=today, why=kind)
            cache[r["key"]] = entry
            if i and i % 25 == 0:
                write_atomic(CACHE, cache)
                print(f"  {i}/{len(todo)} - {got} description(s) so far")
    except KeyboardInterrupt:
        print("\n  stopped - keeping what was read so far")
    finally:
        # ALWAYS. This script is meant to be killed mid-run, and a run that
        # threw away an hour of reading because it was interrupted would teach
        # everyone to never interrupt it.
        write_atomic(CACHE, cache)

    took = time.monotonic() - started
    done = sum(c.get(k, 0) for c in counts.values() for k in OUTCOMES)
    print(f"read {got:,} of {done:,} attempted in {took/60:.1f} min "
          f"({got/max(1, done)*100:.0f}%), by board type:")
    lines, low = report(counts)
    print("\n".join(lines))
    print("the nightly build folds them into the board; by hand, quick_rebuild.py --write "
          "marks the postings whose ad is now on file")
    if low:
        print(f"FAILING: {', '.join(low)} read under {TYPE_FLOOR:.0%} of {TYPE_FLOOR_N}+ attempts. That is a "
              f"reader that has stopped working (or a board that has started refusing us), not a slow night.",
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
