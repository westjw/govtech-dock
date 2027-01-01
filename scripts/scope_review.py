#!/usr/bin/env python3
"""The daily read of new roles: is each one a SLED job, or B2B?

    python3 scripts/scope_review.py brief --out brief.json   # what needs reading
    python3 scripts/scope_review.py apply verdicts.json      # look only
    python3 scripts/scope_review.py apply verdicts.json --write --by agent:scope-review-2026-10-28
    python3 scripts/scope_review.py unclear                  # what a person should look at
    python3 scripts/scope_review.py profiles P.json --write --by agent:...   # what each company does

WHY. Owner, 2026-10-27: "review the roles open, make sure they are just sled
jobs not b2b". Every one of the 694 openings on the board's default was read
that day (two reads, a skeptic behind each) and 308 B2B and federal roles were
ruled off. Asked about a title rule (`sled_only` on the business-first
vendors) he said "read the roles and see if that role does", and to the
daily review "yes set up the daily review": each night's new roles get the
same read, the clear B2B ones come off, and the unclear are left for him.

THE SPLIT, as read_floor.py splits it: this script is the deterministic half.
`brief` lists the openings the review reads (review_set: SELLERS, quota-carrying,
not placed outside the US; the board carries every SLED role since 2026-12-08,
and this brief is sellers only) that no scope ruling and no earlier review
covers, each with
its company and, where the company's own board feed publishes it, the full
ad. Since 2026-12-11 the nightly review (review_roles.py) also reads the waiting
roles that are NOT sellers' at a company profiled `mixed` (staff_set, staff_pending,
judged by STAFF_RULES): the owner's "read each one and show the SLED ones". The
reading is agent work against the `rules` the brief carries. `apply` takes the
verdicts:
  B2B, FEDERAL   a ruling out of scope in scope_decisions.json, through the
                 admin's journalled door (save_decisions, under desk_lock),
                 with the reader's reason and the words it quoted. A SELLER'S
                 only: the owner's 2026-10-27 ruling is about sales roles. For a
                 role that is NOT a seller's (staff_set) it is a read, kept in
                 scope_reviews.json with its quote and ad digest and no ruling:
                 the role keeps waiting, and is read again only for a changed ad
                 (staff_second_look; review, 2026-12-14)
  SLED, MIXED    stay on the board
  UNCLEAR        stays on the board, and is listed by `unclear` for a person; AT A HELD
                 COMPANY (roles.held_companies) it waits instead, off the board, until a
                 reader calls it SLED or MIXED with the role's own words (a quote)
Every verdict is kept in data/scope_reviews.json, so a role is read once.

A PERSON'S RULING IS NEVER OVERWRITTEN, either way: an opening already in
scope_decisions.json is skipped by `brief` and refused by `apply`. A B2B or
FEDERAL verdict with no quote is refused by name: a wrong B2B call takes a
real SLED job off a public board and nothing looks wrong afterwards.

`apply --write` changes the decision files only; the board is redrawn by
quick_rebuild.py --write, as for any scope ruling.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
DATA = ROOT / "data"
REVIEWS = "scope_reviews.json"
PROFILES = "scope_profiles.json"
VERDICTS = ("SLED", "B2B", "MIXED", "FEDERAL", "UNCLEAR")
OFF = ("B2B", "FEDERAL")
BUYERS = ("government-first", "mixed", "business-first", "unknown")
CONFIDENCE = ("high", "medium", "low")
# what a profile keeps, and how much of it: the file is public and the reader
# needs the gist, not a page of the company's own marketing
PROFILE_TEXT = {"does": 600, "buyers_why": 800, "generic_title_rule": 600}
PROFILE_LISTS = ("gov_line", "gov_markers", "non_gov_markers", "federal_markers")

RULES = """SLED JOBS is a public job board for SALES roles that sell to US STATE AND LOCAL
GOVERNMENT and education (SLED). The owner's rule (2026-10-27): only SLED jobs, not
B2B; roles that sell to BOTH public and private buyers stay; a role is judged by
READING it, never by a title rule. In his words (2026-11-30): "sled. government
sales / state and local sales."

UNDERSTAND THE COMPANY BEFORE ITS ROLES (owner, 2026-11-30: "you have to understand
what the company does before you decide how to approach the jobs"). The brief's
"profiles" say, for each company here that has one, what it does, who buys from it,
what it calls its state-and-local seats, the words that mark a commercial or a
federal seat there, and how a generic title reads there. Read a company's profile
before its roles and judge each role in its light. A company with NO profile has not
been understood yet: say so in "why", and a generic title there stays UNCLEAR.

One verdict per opening:
- SLED: sells to US state or local government buyers: cities, counties, states, K-12
  districts, public colleges and universities, police, fire, EMS and 911 agencies,
  public utilities, transit and airport authorities, courts, libraries, special
  districts. A vendor whose customers are overwhelmingly those buyers makes even an
  untitled "Account Executive" SLED.
- B2B: sells to private businesses (commercial, enterprise, mid-market, SMB, private
  hospitals and health systems, physicians and clinics, insurers, banks,
  manufacturers, energy companies, law firms), or to consumers.
- MIXED: sells to both public and private buyers in one territory.
- FEDERAL: sells to the US federal government, or is a role abroad selling to another
  country's government (both out of this board's scope).
- UNCLEAR: the ad, the title and the company do not settle it. At a company the board
  HOLDS UNTIL READ (a listed giant, or one whose profile says its buyers are mixed or
  business-first: HOLD UNTIL READ, owner 2026-11-30) an unclear role is not shown: it
  waits, with every role nobody has read, until a reader calls it SLED or MIXED. So at
  such a company SLED and MIXED are the verdicts that put a role on the board, and each
  needs a "quote": the role's own words (its title, team, territory or ad) that place it
  in the public sector. The company's public-sector business alone is not enough, and a
  SLED or MIXED with no quote shows nothing there. A role that waits is read again when
  its first read was UNCLEAR a fortnight ago, or SLED or MIXED with no quote.

THE ASYMMETRIC RULE: a wrong B2B call takes a real SLED job off a public board and
nothing looks wrong afterwards. B2B and FEDERAL need a "quote": the ad's own words (or
the title's) that name the buyers. At a vendor that sells to businesses and
government alike, a generic title with no ad is UNCLEAR, never B2B.

Return [{"opening_id", "verdict", "why", "quote"}] for EVERY opening in the brief.
A second reader (a skeptic) then tries to refute each B2B, FEDERAL and SLED call;
the verdict applied is the one that survives."""

# THE RULES FOR A ROLE THAT IS NOT A SELLER'S (owner, 2026-12-11: non-sales roles at
# companies that sell to government and businesses, "Read each one and show the SLED
# ones"). RULES above are a seller's: who the role SELLS to. An engineer, a support
# agent or an implementation consultant sells to nobody, so the question is whom THIS
# JOB'S WORK serves, and the same verdicts, quotes and allow-lists answer it
# (review_roles.ground). Every such role read here is at a company profiled `mixed`,
# so it is held until read: SLED or MIXED with the role's own words shows it, anything
# less leaves it waiting.
STAFF_RULES = """SLED JOBS is a public job board of open roles at technology companies that
serve US STATE AND LOCAL GOVERNMENT and education (SLED). It lists every SLED role, not
only sales (owner, 2026-12-08: "the point of sledjobs is bigger than just sales"). The
openings here are NOT sales roles: engineering, support, implementation, product,
operations, finance and the rest. Each is at a company that sells to government AND to
businesses (its profile says its buyers are "mixed"), so each is HELD UNTIL READ: it
shows on the board only once a reader shows, with the role's own words, that THIS JOB
serves state or local government or education. The owner, 2026-12-11: "read each one
and show the SLED ones".

UNDERSTAND THE COMPANY BEFORE ITS ROLES: read its profile first (what it does, who buys,
what it calls its state-and-local line, the words that mark a commercial or a federal
seat there), then judge each role in its light.

One verdict per opening, about THE JOB'S OWN WORK (whom it builds for, supports,
implements, installs, trains, serves or answers to), never about the company as a whole:
- SLED: the role's own words tie the job to US state or local government or education
  buyers or users (cities, counties, states, K-12 districts, public colleges and
  universities, police, fire, EMS and 911, public utilities, transit and airport
  authorities, courts and corrections, libraries, special districts), or to the
  company's line that sells to them, named as such (its "public sector", "state and
  local government", "public safety" or "education" team, product or customers). For
  example: an implementation consultant for "city and county customers", a support
  engineer for "911 dispatch centers", a software engineer on "our K-12 platform".
- MIXED: the role's own words name the job's public buyers (as above) AND private ones
  ("government and enterprise customers").
- B2B: the role's own words tie the job only to private businesses or consumers (a
  commercial, enterprise, retail, fleet, hospital, bank or insurer line or customers),
  and name them.
- FEDERAL: the role's own words tie the job to the US federal government or defense
  (federal agencies, the DoD, a security clearance), or to another country's government.
- UNCLEAR: anything else. A corporate or internal role (finance, HR, legal, recruiting,
  IT, facilities, the company's own marketing) whose words name no buyer, and any role
  whose ad says only what the company does, is UNCLEAR: it keeps waiting.

THE WORDS TO LOOK FOR. The owner, 2026-12-31: "there are plenty of key words and hints,
it will say sled, governments, public sector, municipalities, state and local". Read the
whole ad for them and their kin (cities, counties, states, K-12 and school districts,
public colleges and universities, police, fire, EMS and 911, public utilities, transit,
courts, libraries, tribal governments, and the state-and-local line or product the
company's profile names), including any lines from later in the ad that code adds below
it (LATER IN THE SAME AD: hints that carry such a word, never verdicts). Where one of them
ties THIS JOB'S work to such buyers or users, in the US, quote it. It names no buyer when
it is:
- a law or an equal-opportunity line ("protected by federal, state or local laws", "in
  accordance with applicable federal, state and local regulations");
- a tax, a benefit or a perk ("state and local taxes", "commuter and transit benefits",
  "public service loan forgiveness");
- a wish or a degree line ("public sector experience a plus", "a degree from an
  accredited college or university");
- a place or the office's own address ("Twin Cities", "Kansas City", "County Road 5");
- another country's government or public sector ("NSW State Government", "UK public
  sector", "Government of Canada"): FEDERAL, never SLED;
- the federal government or defense. At a company that ALSO sells to federal agencies
  or defense (its profile names federal markers), check which government the role's own
  words mean: where its ad names federal agencies, defense, the intelligence community
  or a security clearance, "government" and "public sector" there are FEDERAL, not SLED.

THE COMPANY'S OWN WORDS ARE NOT THE ROLE'S. An ad's "About us" paragraph, its mission
statement or its list of the company's customers ("we serve public safety agencies and
enterprises alike") is the company describing itself, the same words in many of its ads,
and says nothing about what THIS job works on: never quote it, and code sets aside a
quote that most of the company's other ads carry word for word. Quote the title, the
team, the product, the territory or the duties.

A wrong SLED or MIXED call shows a job that is not a SLED role; a wrong B2B or FEDERAL
call keeps a real one off the board. So every verdict but UNCLEAR needs a "quote": the
role's own words that name those buyers. When the role's words do not settle it, say
UNCLEAR: the role waits, as the owner chose ("hide until read", 2026-11-30).

Return [{"opening_id", "verdict", "why", "quote"}] for EVERY opening. A second reader (a
skeptic) then tries to refute each B2B, FEDERAL, SLED and MIXED call; the verdict
applied is the one that survives."""


def review_set(board: dict) -> dict:
    """{opening_id: [postings]} the daily review reads: SELLERS (quota-carrying), not
    placed outside the US, on the board or waiting to be read (with_held).

    It was "the board's default", the set the Jobs tab and the home page counted, until
    the owner widened the board to every SLED role (2026-12-08: "the point of sledjobs is
    bigger than just sales"; the list opens on "All SLED roles"). The review still reads
    sellers only: its nightly cap, its prompts and its rules are built for a seller's ad,
    and reading every family is a separate spend decision, his. So a note of a waiting
    role that is NOT a seller's (quota_carrying false, data/held_roles.json since
    2026-12-08) never reaches pending, brief, plan, unclear or a second look: it waits
    for its company's profile (roles.hold_for), a title that places it, or a person."""
    ops = collections.defaultdict(list)
    for p in board.get("postings") or []:
        if p.get("quota_carrying") and p.get("is_us") is not False:
            ops[p.get("opening_id") or p["id"]].append(p)
    return ops


board_default = review_set        # the old name, for anything still reading it


def staff_set(board: dict, profiles) -> dict:
    """{opening_id: [postings]} of the roles that are NOT sellers' (quota_carrying False),
    not placed outside the US, at a company whose profile says its buyers are mixed
    (roles.STAFF_READ_BUYERS) and that is not a listed giant (a giant keeps its sellers
    only, roles.giant_drops). The owner, 2026-12-11, of the non-sales roles at companies
    that sell to government and businesses: "Read each one and show the SLED ones".

    A row with no quota_carrying at all is in neither set: review_set reads a seller only
    when the row says so, and this reads a non-seller only when the row says so."""
    import roles
    ops = collections.defaultdict(list)
    for p in board.get("postings") or []:
        cid = p.get("company_id")
        if p.get("quota_carrying") is not False or p.get("is_us") is False or roles.sled_giant(cid):
            continue
        prof = (profiles or {}).get(cid)
        if isinstance(prof, dict) and prof.get("buyers") in roles.STAFF_READ_BUYERS:
            ops[p.get("opening_id") or p["id"]].append(p)
    return ops


def read_json(name: str, default):
    path = DATA / name
    return json.loads(path.read_text()) if path.exists() else default


def held_notes() -> list:
    """The roles waiting to be read (data/held_roles.json `roles`, written by the crawl and
    the redraw: a role whose company holds it until read and whose title does not place it
    in the public sector; every family since 2026-12-08, each note with its own
    quota_carrying). They are not on the board; the review reads the sellers among them
    (review_set). The file's `let_in` (roles let in that no crawl has drawn yet, their notes
    kept in case they wait again) is never read here."""
    return read_json("held_roles.json", {}).get("roles") or []


def with_held(board: dict, notes: list) -> dict:
    """The board plus the roles waiting to be read: what the review reads from."""
    return {**board, "postings": list(board.get("postings") or []) + [n for n in notes or []
                                                                       if n.get("opening_id")]}


SECOND_LOOK_DAYS = 14


def second_look(review: dict, today: str) -> bool:
    """Is a role that WAITS (held until read) and was read before due for another reader?

    HOLD UNTIL READ shows a role at a held company only on a read that called it SLED or
    MIXED with the role's own words. So a waiting role is offered again when its read was
    SLED or MIXED with no quote (the vendor alone said so: say which words, or say
    UNCLEAR), and when it was UNCLEAR and that was a fortnight ago (an ad may be
    readable now, a title may have been reposted with more words): otherwise an unclear
    verdict would hide a role for good."""
    verdict = review.get("verdict")
    if verdict in ("SLED", "MIXED"):
        return not str(review.get("quote") or "").strip()
    if verdict == "UNCLEAR":
        try:
            return (dt.date.fromisoformat(today) - dt.date.fromisoformat(str(review.get("on")))).days >= SECOND_LOOK_DAYS
        except ValueError:
            return True
    return False


def ruled(k: str, rs: list, scope: dict) -> bool:
    """Is there a ruling on this opening: on the role (keyed by its opening id) or on any
    one of its requisitions (keyed by a posting id: the desk's scope door, admin.act_scope,
    keys a person's ruling by the posting they saw, and build_board.out_of_scope reads it
    first)? A person who ruled one requisition ruled on the role: nothing reads it again."""
    return k in scope or any(p.get("id") in scope for p in rs or ())


def pending(board: dict, scope: dict, reviews: dict, waiting=frozenset(), today: str | None = None) -> dict:
    """The openings nobody has ruled on or read yet, and the waiting ones due a second look."""
    today = today or dt.date.today().isoformat()
    return {k: rs for k, rs in review_set(board).items()
            if not ruled(k, rs, scope) and (k not in reviews
                                            or (k in waiting and second_look(reviews[k], today)))}


# PAID FOR, NO VERDICT (review, 2026-12-14). A role that is not a seller's whose ad was sent
# and paid for but that came back with no usable verdict (no row, an unusable answer, a
# skeptic silent on it) is recorded UNCLEAR with the digest of that ad and `tries`, the
# paid reads of THAT ad that gave nothing (review_roles.read_company). It is read once more
# the next night (retry_due), and after STAFF_TRIES such reads only for a changed ad: the
# same ad is never bought night after night. Not on a Workday board, which the review never
# reads again: there nothing is due (no_new_words).
STAFF_TRIES = 2


def retry_due(review) -> bool:
    """Is a read that gave no usable verdict due its one more try (STAFF_TRIES)?"""
    t = (review or {}).get("tries")
    return isinstance(t, int) and not isinstance(t, bool) and 0 < t < STAFF_TRIES


def staff_second_look(review: dict, today: str) -> bool:
    """second_look, for a role that is NOT a seller's. Its B2B or FEDERAL read is no ruling
    (the owner's ruling out is a seller's; review, 2026-12-14): the role keeps waiting, so
    that read is offered again as an UNCLEAR one is, a fortnight on, and review_roles buys
    it only when the role's ad has changed since (ad_changed). A read paid for that gave no
    verdict is offered the next night, once (retry_due)."""
    if retry_due(review):
        return True
    if review.get("verdict") in OFF:
        return second_look(dict(review, verdict="UNCLEAR"), today)
    return second_look(review, today)


def workday_url(url) -> bool:
    """Is this a Workday address? The nightly review never asks one: Workday refuses
    GitHub's runners, and since 2026-12-25 nothing reads it from anywhere else either
    (the owner: "comply with cloudflare, pause the mac workday read until we are
    authorized"). The crawl asks Workday live; a board it refuses is unread."""
    import urllib.parse
    try:
        host = (urllib.parse.urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return True
    return "workday" in host


def on_workday(co, url) -> bool:
    """Is a role on a Workday board: its company's feed, or its own link?"""
    return ((co or {}).get("ats") or {}).get("type") == "workday" or workday_url(url)


def no_new_words(review, rs: list, co) -> bool:
    """Is a read on file of a role that is NOT a seller's one the nightly review can never
    buy again (review, 2026-12-14)? Then it is no second look and nothing waits for it:
      - a role on a WORKDAY board, whatever the read (a one more try too): the review never
        reads Workday, so no new words can reach the role (review_roles.staff_phase skips
        every earlier read there; nothing reads Workday from the owner's machine either);
      - a role the PAGE READER read off a careers page, for a second look: no feed gives it
        an ad, so its ad can never change (review_roles.ad_changed), and only a changed ad
        buys a second look. Its one more try (retry_due) is still bought.
    A role on a feed that gave NO AD one night is not here: its feed may give one another
    night, so it stays offered, and review_roles.read_company says it under `never` that
    night (`no_ad`: nothing to check), never as checked and unchanged."""
    p = (rs or [{}])[0]
    if on_workday(co, p.get("url")):
        return True
    return p.get("read_by") == "page-reader" and not retry_due(review)


def staff_pending(board: dict, scope: dict, reviews: dict, profiles, waiting=frozenset(),
                  today: str | None = None, cos: dict | None = None) -> dict:
    """The staff_set openings that WAIT (one on the board shows already: its title placed it,
    a reader read it in, or a person captured it) and that nobody has ruled on, nobody has
    read, or whose read is due a second look (staff_second_look). review_roles reads a second
    look again only when the role's ad has changed since (its `ad_sha`): an ad already
    read is never paid for twice.

    With `cos` ({company_id: company}), what the review can NEVER buy again is left out
    (no_new_words: a role on a Workday board read before, a page-read role's second look),
    so it is not counted night after night as waiting for a read that never comes (review,
    2026-12-14); `staff_never_again` counts it instead."""
    today = today or dt.date.today().isoformat()
    waiting = frozenset(waiting or ())
    return {k: rs for k, rs in staff_set(board, profiles).items()
            if k in waiting and not ruled(k, rs, scope)
            and (k not in reviews or (staff_second_look(reviews[k], today)
                                      and not (cos is not None
                                               and no_new_words(reviews[k], rs, cos.get(rs[0].get("company_id"))))))}


def staff_never_again(board: dict, scope: dict, reviews: dict, profiles, waiting, cos: dict,
                      today: str | None = None) -> dict:
    """The waiting roles that are not sellers' whose read on file would be due again but that
    the review can never buy again (no_new_words): what staff_pending leaves out given `cos`."""
    every = staff_pending(board, scope, reviews, profiles, waiting, today)
    buy = staff_pending(board, scope, reviews, profiles, waiting, today, cos=cos)
    return {k: rs for k, rs in every.items() if k not in buy}


def ads_for(want: dict, companies: dict, cap: int = 6000) -> dict:
    """{opening_id: ad text} from each company's own board feed, asking for the
    detail of the wanted titles only, each ad kept to `cap` characters (the
    review's buyer read keeps more: review_roles.BUYER_AD_CAP). A board that will
    not answer gives no ad, and no ad is said, never guessed."""
    import ats
    by_co = collections.defaultdict(set)
    for k, rs in want.items():
        by_co[rs[0]["company_id"]].add(rs[0]["title"])
    out, real, was = {}, ats._details, ats.FETCH_DETAILS
    ats.FETCH_DETAILS = True
    try:
        for cid, titles in by_co.items():
            def only(rows, read, titles=titles):
                real([r for r in rows if r.get("title") in titles], read)
                return rows
            ats._details = only
            try:
                rows = ats.fetch((companies.get(cid) or {}).get("ats") or {})
            except Exception:  # noqa: BLE001 - an unread board is no ad, not an error
                rows = []
            for r in rows:
                if r.get("title") in titles and r.get("jd"):
                    out.setdefault(f"{cid}::{r['title']}", r["jd"][:cap])
    finally:
        ats._details, ats.FETCH_DETAILS = real, was
    return out


# WHAT A ROLE THE PAGE READER READ IS (scripts/page_reader.py, read_by "page-reader"):
# a title copied off the company's own careers page, with at most a place beside it.
# There is no feed behind it and so no ad to fetch, and its url is that page (or the
# role's own link on it). Said on the opening itself, so a reader does not take the
# missing ad for a board that failed, or the careers page for the role's own ad.
PAGE_READ = ("read off the company's own careers page by the page reader: there is no "
             "ad from a feed, and the url is that page (or the role's own link on it). "
             "Read that page for the role; a generic title there with nothing more is "
             "UNCLEAR")


def brief(board: dict, companies: list, scope: dict, reviews: dict, fetch: bool = True,
          profiles: dict | None = None, waiting=None, held=frozenset(), want: dict | None = None) -> dict:
    """The openings to read and what a reader needs: `want` ({opening_id: [postings]}) or,
    by default, the sellers pending; review_roles passes staff_pending for the roles that
    are not sellers' (2026-12-11).

    An item is `held` when its company is held until read OR the opening itself waits
    (`waiting`, data/held_roles.json): since 2026-12-08 a seller at a government-first
    company waits when its title carries one of that profile's private or federal markers,
    and such a role shows only on a read with its own words (build_board.read_in_ids), so
    the brief must not tell the reader it is not held (review of 2026-12-08)."""
    cos = {c["id"]: c for c in companies}
    waiting = frozenset(waiting or ())
    if want is None:
        want = pending(board, scope, reviews, waiting)
    # (no feed is asked for the ad of a role read off a page: it has none, and the
    # company's careers page is not a board that answers with one)
    fed = {k: rs for k, rs in want.items() if rs[0].get("read_by") != "page-reader"}
    ads = ads_for(fed, cos) if (fetch and fed) else {}
    items = []
    for k, rs in sorted(want.items()):
        p, c = rs[0], cos.get(rs[0]["company_id"]) or {}
        items.append({"opening_id": k, "company_id": p["company_id"], "title": p["title"],
                      "company": p.get("company"),
                      "company_description": c.get("description"), "sector": c.get("sector"),
                      "places": sorted({p_.get("location") or "" for p_ in rs})[:4],
                      "url": p.get("url"), "first_seen": p.get("first_seen"),
                      "held": p["company_id"] in held or k in waiting,
                      "earlier_read": ({"verdict": reviews[k].get("verdict"), "why": reviews[k].get("why"),
                                        "on": reviews[k].get("on"),
                                        # the ad it was read with (a role that is not a seller's,
                                        # 2026-12-11): read again only when its ad has changed
                                        **({"ad_sha": reviews[k]["ad_sha"]}
                                           if isinstance(reviews[k].get("ad_sha"), str) else {}),
                                        # paid reads of that ad that gave no verdict (STAFF_TRIES)
                                        **({"tries": reviews[k]["tries"]}
                                           if isinstance(reviews[k].get("tries"), int) else {})}
                                       if k in reviews else None),
                      "ad": ads.get(k),
                      **({"read_by": "page-reader", "no_ad": PAGE_READ}
                         if p.get("read_by") == "page-reader" else {})})
    # THE COMPANY BEFORE ITS ROLES (owner, 2026-11-30): the profile of every company
    # that has an opening here and has been understood; a company with none is
    # simply absent, and RULES tell the reader what that means
    have = profiles or {}
    return {"rules": RULES,
            "profiles": {cid: have[cid] for cid in sorted({i["company_id"] for i in items}) if cid in have},
            "openings": items}


OWNER_SAID_CAP = 400


def check_profile(cid: str, p, known: set, owner: bool = False) -> tuple[dict | None, str | None]:
    """(the profile as it is kept, None) or (None, the reason it is refused).

    A profile is what a reader needs to know about a company before judging its
    roles: what it does, who buys, what it calls its state-and-local seats, the
    words that mark a commercial or a federal seat there, how a generic title
    reads. Who buys needs a page and the words it said (a claim the reader will
    lean on for hundreds of roles), unless the honest answer is "unknown".

    OR THE OWNER'S OWN WORD (2026-12-31, "yeah thales and palantir are for sure
    mixed"): two companies whose own sites will not read to the crawler, which he
    knows. With `owner` (a profile stored `by` the owner, store_profiles), an
    `owner_said` of {on: the day, words: his words as he wrote them} stands in for
    a page; it is kept on the profile, so a reader sees whose word it is. Never
    from a model's answer: without `owner`, a profile carrying one is refused.
    """
    import privacy
    if cid not in known:
        return None, "not a company on file"
    if not isinstance(p, dict):
        return None, "not an object"
    out: dict = {}
    for key, cap in PROFILE_TEXT.items():
        v = p.get(key)
        if not isinstance(v, str) or not v.strip():
            return None, f"no {key}"
        out[key] = v.strip()[:cap]
    if p.get("buyers") not in BUYERS:
        return None, f"buyers {p.get('buyers')!r} is not one of {', '.join(BUYERS)}"
    if p.get("confidence") not in CONFIDENCE:
        return None, f"confidence {p.get('confidence')!r} is not one of {', '.join(CONFIDENCE)}"
    out["buyers"], out["confidence"] = p["buyers"], p["confidence"]
    for key in PROFILE_LISTS:
        v = p.get(key)
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            return None, f"{key} is not a list of words"
        out[key] = [x.strip()[:80] for x in v if x.strip()][:30]
    # OPTIONAL, SET BY HAND (review of 2026-12-08): a government-first company's private
    # lines, which roles.hold_for applies to its non-sellers as it does federal_markers
    if "private_markers" in p:
        v = p["private_markers"]
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            return None, "private_markers is not a list of words"
        out["private_markers"] = [x.strip()[:80] for x in v if x.strip()][:30]
    src = []
    for s_ in p.get("sources") or []:
        if (isinstance(s_, dict) and str(s_.get("url") or "").startswith(("http://", "https://"))
                and str(s_.get("quote") or "").strip()):
            src.append({"url": s_["url"].strip()[:300], "quote": s_["quote"].strip()[:400]})
    said = p.get("owner_said")
    if said is not None:
        if not owner:
            return None, "owner_said is the owner's own word: only a profile he rules carries one"
        if (not isinstance(said, dict) or not isinstance(said.get("words"), str) or not said["words"].strip()
                or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(said.get("on") or ""))):
            return None, "owner_said needs the day he said it (on: YYYY-MM-DD) and his words"
        out["owner_said"] = {"on": said["on"], "words": said["words"].strip()[:OWNER_SAID_CAP]}
    if p["buyers"] != "unknown" and not src and "owner_said" not in out:
        return None, "who buys needs a source: a page address and the words it said"
    out["sources"] = src[:8]
    # the repository is public and refuses an address anywhere in a tracked file
    return privacy.redact_deep(out), None


def is_owner(by) -> bool:
    """Is a write the owner's ruling? `by` "owner", or the house label for his answer written
    down by a session ("owner (his answer in chat; written by agent:session-2026-12-31)"),
    which says who wrote the words around his (blind review, 2026-12-31). Never an agent's."""
    return isinstance(by, str) and (by == "owner" or by.startswith("owner ("))


def store_profiles(profiles, write: bool, by: str) -> int:
    """`profiles FILE`: look, or --write, the company profiles a run of readers made."""
    import admin
    if isinstance(profiles, list):
        profiles = {x.get("company_id"): x for x in profiles if isinstance(x, dict)}
    known = {c["id"] for c in read_json("companies.json", [])}
    with admin.desk_lock():
        have = read_json(PROFILES, {})
        today = dt.date.today().isoformat()
        kept, refused = {}, []
        for cid, p in sorted(profiles.items(), key=lambda kv: str(kv[0])):
            prof, why = check_profile(cid, p, known, owner=is_owner(by))
            if why:
                refused.append((cid, why))
            else:
                kept[cid] = {**prof, "read_on": today, "by": by}
        print(f"profiles: {len(kept)} kept, {len(refused)} refused")
        for cid, why in refused:
            print(f"  refused {cid}: {why}")
        for cid, prof in kept.items():
            print(f"  {cid}: {prof['buyers']} ({prof['confidence']})")
        if not write:
            print("(look only: --write records them)")
            return 1 if refused else 0
        why = (f"company profiles, {today}: {len(kept)} ruled by the owner (who buys, in his own words)"
               if is_owner(by) else
               f"company profiles, {today}: {len(kept)} read (what the company does, who buys, how it "
               f"labels its seats), per the owner's 2026-11-30 word")
        refusal = admin.save_decisions(PROFILES, {**have, **kept}, "scope-profile", why=why, by=by,
                                       force=True)
        if refusal:
            print(f"refused by the journal: {refusal}")
            return 2
    print("written")
    return 1 if refused else 0


def plan(verdicts: list, board: dict, scope: dict, reviews: dict, held=frozenset(),
         staff: dict | None = None, waiting=frozenset()) -> tuple[list, list]:
    """(accepted, refused) - each accepted row says what it will do. `staff` (staff_set) adds
    the roles that are not sellers' at a mixed company to what a verdict may be about
    (2026-12-11); without it a verdict on one is refused, as before. Such a row is marked
    `staff`: its B2B or FEDERAL verdict is a read, never a ruling (apply).

    A SLED or MIXED with no quote is refused at a held company AND for any opening that
    waits (`waiting`, the opening ids of data/held_roles.json): a waiting role shows only on
    a quoted read (build_board.read_in_ids), so a quoteless one would mark it read and leave
    it waiting (review of 2026-12-08: the sellers waiting on their own profile's marker at
    government-first companies)."""
    waiting = frozenset(waiting or ())
    sellers = review_set(board)
    on_board = {**(staff or {}), **sellers}
    ok, bad, seen = [], [], set()
    for v in verdicts:
        k, verdict = v.get("opening_id"), str(v.get("verdict") or "").upper()
        why, quote = str(v.get("why") or "").strip(), str(v.get("quote") or "").strip()
        if not k or k in seen:
            bad.append((k, "no opening id, or the same one twice")); continue
        seen.add(k)
        if verdict not in VERDICTS:
            bad.append((k, f"verdict {verdict!r} is not one of {', '.join(VERDICTS)}")); continue
        if k in scope:
            bad.append((k, "a ruling is already on file; a ruling is never overwritten")); continue
        if ruled(k, on_board.get(k), scope):
            bad.append((k, "a ruling on one of its requisitions is already on file (a person ruled the "
                           "role); a ruling is never overwritten")); continue
        if k not in on_board:
            bad.append((k, "not an opening on the board's default")); continue
        if not why:
            bad.append((k, "no reason given")); continue
        if verdict in OFF and not quote:
            bad.append((k, f"{verdict} with no quote: a role comes off only on words a reader can show")); continue
        if verdict in ("SLED", "MIXED") and not quote and (k.split("::")[0] in held or k in waiting):
            bad.append((k, f"{verdict} with no quote "
                           + ("at a company held until read" if k.split("::")[0] in held
                              else "for an opening that waits to be read")
                           + ": give the role's own words that place it in the public sector, or say UNCLEAR"))
            continue
        ok.append({"opening_id": k, "verdict": verdict, "why": why, "quote": quote,
                   "title": on_board[k][0]["title"], "company": on_board[k][0].get("company"),
                   # the ad a role that is not a seller's was read with (review_roles.ad_digest)
                   **({"ad_sha": v["ad_sha"]} if isinstance(v.get("ad_sha"), str) else {}),
                   # paid reads of that ad that gave no verdict (STAFF_TRIES, review_roles.unread)
                   **({"tries": v["tries"]} if isinstance(v.get("tries"), int)
                      and not isinstance(v.get("tries"), bool) else {}),
                   **({"staff": True} if k not in sellers else {})})
    return ok, bad


def apply(verdicts: list, write: bool, by: str) -> int:
    import admin
    import build_board as bb
    notes = held_notes()
    board = with_held(read_json("board.json", {}), notes)
    waiting = {n.get("opening_id") for n in notes}
    with admin.desk_lock():
        scope = read_json("scope_decisions.json", {})
        reviews = read_json(REVIEWS, {})
        ok, bad = plan(verdicts, board, scope, reviews, bb.held_ids(),
                       staff=staff_set(board, read_json(PROFILES, {})), waiting=waiting)
        # A RULING OUT IS A SELLER'S (the owner's 2026-10-27 ruling is about sales roles). A
        # role that is not a seller's read B2B or FEDERAL is recorded below with its quote and
        # ad digest and NO ruling: it keeps waiting, and is read again only for a changed ad
        # (staff_second_look; review, 2026-12-14)
        off = [r for r in ok if r["verdict"] in OFF and not r.get("staff")]
        kept_waiting = [r for r in ok if r["verdict"] in OFF and r.get("staff")]
        # a read PAID FOR THAT GAVE NO VERDICT (UNCLEAR with `tries`) is kept, and said as
        # "paid, no answer", never counted as a read (review, 2026-12-14)
        no_answer = [r for r in ok if "tries" in r]
        answered = [r for r in ok if "tries" not in r]
        counts = collections.Counter(r["verdict"] for r in answered)
        read_in = sum(1 for r in ok if r["verdict"] in ("SLED", "MIXED") and r["opening_id"] in waiting)
        print(f"read {len(answered)}: " + ", ".join(f"{n} {v}" for v, n in sorted(counts.items()))
              + (f"; {len(no_answer)} paid, no answer (kept UNCLEAR with the ad's digest)" if no_answer else "")
              + f"; {len(off)} come off the board"
              + (f"; {len(kept_waiting)} not a seller's read B2B or federal, kept waiting with no ruling"
                 if kept_waiting else "")
              + (f"; {read_in} waiting role(s) read in, which show from the next crawl" if read_in else ""))
        for k, why in bad:
            print(f"  refused {k}: {why}")
        for r in off:
            print(f"  off  {r['verdict']:<7} {r['company']}: {r['title']}")
        for r in kept_waiting:
            print(f"  held {r['verdict']:<7} {r['company']}: {r['title']} (not a seller's: no ruling)")
        if not write:
            print("(look only: --write records them)")
            return 1 if bad else 0
        today, stamp = dt.date.today().isoformat(), admin.now()
        for r in off:
            label = "B2B" if r["verdict"] == "B2B" else "out of scope (federal or another country's government)"
            scope[r["opening_id"]] = {
                "in_scope": False, "on": today, "at": stamp, "by": by,
                "why": f"{label}: {r['why']}"[:600],
                "saw": {"title": r["title"], "company": r["company"], "description": r["quote"][:400]}}
        for r in ok:
            reviews[r["opening_id"]] = {"verdict": r["verdict"], "why": r["why"][:600],
                                        "quote": r["quote"][:400] or None, "on": today, "by": by,
                                        **({"ad_sha": r["ad_sha"]} if "ad_sha" in r else {}),
                                        **({"tries": r["tries"]} if "tries" in r else {})}
        why = (f"daily scope review, {today}: {len(answered)} new roles read (a reader and a skeptic); "
               + (f"{len(no_answer)} paid, no answer, kept UNCLEAR with the ad's digest; " if no_answer else "")
               + f"{len(off)} B2B or federal off, per the owner's 2026-10-27 ruling"
               + (f"; {len(kept_waiting)} not sellers' read B2B or federal, kept waiting (no ruling)"
                  if kept_waiting else ""))
        # force: the count was printed above and the run's summary names
        # every role that came off; BLAST is for a person's bulk click
        if off:
            refused = admin.save_decisions("scope_decisions.json", scope, "scope",
                                           why=why, by=by, force=True)
            if refused:
                print(f"refused by the journal: {refused}")
                return 2
        refused = admin.save_decisions(REVIEWS, reviews, "scope-review", why=why, by=by,
                                       force=True)
        if refused:
            print(f"refused by the journal: {refused}")
            return 2
    print("written: now python3 scripts/quick_rebuild.py --write")
    return 1 if bad else 0


def unclear() -> int:
    notes = held_notes()
    waiting = {n["opening_id"] for n in notes if n.get("opening_id")}
    on_board = review_set(with_held(read_json("board.json", {}), notes))
    rows = [(k, v) for k, v in read_json(REVIEWS, {}).items()
            if v.get("verdict") == "UNCLEAR" and k in on_board]
    shown = sum(1 for k, _ in rows if k not in waiting)
    print(f"{len(rows)} role(s) that no reader could call: {shown} on the board, "
          f"{len(rows) - shown} waiting (held until read as SLED):")
    for k, v in sorted(rows):
        p = on_board[k][0]
        print(f"  {p.get('company')}: {p['title']}{'  [waiting]' if k in waiting else ''}\n"
              f"      {p.get('url')}\n      {v.get('why')}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("brief")
    b.add_argument("--out")
    b.add_argument("--no-ads", action="store_true", help="do not read the boards' feeds")
    a = sub.add_parser("apply")
    a.add_argument("verdicts")
    a.add_argument("--write", action="store_true")
    a.add_argument("--by", default=f"agent:scope-review-{dt.date.today().isoformat()}")
    pr = sub.add_parser("profiles")
    pr.add_argument("file")
    pr.add_argument("--write", action="store_true")
    pr.add_argument("--by", default=f"agent:scope-profiles-{dt.date.today().isoformat()}")
    sub.add_parser("unclear")
    args = ap.parse_args(argv)
    if args.cmd == "brief":
        out = brief(with_held(read_json("board.json", {}), held_notes()), read_json("companies.json", []),
                    read_json("scope_decisions.json", {}), read_json(REVIEWS, {}),
                    fetch=not args.no_ads, profiles=read_json(PROFILES, {}),
                    waiting={n.get("opening_id") for n in held_notes()},
                    held=__import__("build_board").held_ids())
        text = json.dumps(out, indent=1, ensure_ascii=False)
        if args.out:
            pathlib.Path(args.out).write_text(text)
            with_ad = sum(1 for o in out["openings"] if o["ad"])
            print(f"{len(out['openings'])} opening(s) to read ({with_ad} with their ad): {args.out}")
        else:
            print(text)
        return 0
    if args.cmd == "profiles":
        if not args.by.startswith("agent:"):
            print("--by names the agent that read them (agent:...); a person rules in the admin")
            return 2
        return store_profiles(json.loads(pathlib.Path(args.file).read_text()), args.write, args.by)
    if args.cmd == "apply":
        if not args.by.startswith("agent:"):
            print("--by names the agent that read them (agent:...); a person rules in the admin")
            return 2
        return apply(json.loads(pathlib.Path(args.verdicts).read_text()), args.write, args.by)
    return unclear()


if __name__ == "__main__":
    raise SystemExit(main())
