#!/usr/bin/env python3
"""Build the SLED job board dataset.

refresh.py answers one question per company: is anyone hiring an AE? That is the
right question for a prospecting tracker and the wrong one for a job board,
because it discards every non-sales opening before anything is stored.

This keeps the whole board. For each company it fetches every posting, tags it
with a role family and a US determination, and writes:

  data/board.json     every open posting, plus per-company aggregates
  data/history/*.json dated snapshot of posting ids, for repost detection

The market-intelligence signal is the family mix. A company hiring twelve
engineers and no sellers is in a different phase than one hiring eight AEs, and
that difference is invisible if you only ever counted AEs.

The fetchers also hand back each posting's description text and, where a board
publishes one, a pay range. The pay range is kept on the posting. **The
description text is kept too, but never in data/board.json**: it goes to
data/jd/<company_id>.json through jd_store (the owner's ruling of 2026-12-24,
"Show it, text in the public repo"), and a posting carries only `jd_chars`. See
derived() for the two facts a posting keeps and why the prose stays out of the
file every visitor downloads.

Two units, kept apart everywhere: a POSTING is one advertisement and a row on
the site, an OPENING is one company advertising one title and what every count
here reports. Xplor's single Account Executive opening is 93 postings. See
opening_id() for why the counts use the second one.

  python scripts/build_board.py [--limit N] [--company id] [--dry-run]
                               [--details]
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures as cf
import datetime as dt
import hashlib
import html
import json
import pathlib
import re
import sys
import time
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import ats            # noqa: E402
import board_proposals  # noqa: E402
import roles          # noqa: E402
import news           # noqa: E402
import placements     # noqa: E402
import salary         # noqa: E402
import tags           # noqa: E402
import group_names    # noqa: E402
import hq_employers   # noqa: E402
import jd_store       # noqa: E402  (the ads themselves: data/jd/, never board.json)
import manual         # noqa: E402  (a hand capture's re-check: RECHECK_DAYS, recheck_due)
import conference_trace  # noqa: E402
from conference_sectors import CROSSWALK as CONF_SECTORS  # noqa: E402

# READ ONCE, not per company. 2,044 records would otherwise re-parse
# schema.json 2,044 times to answer the same question.
_TAG_VOCAB = tags.vocabulary()

try:
    import render_fetch                            # noqa: E402  optional
except ImportError:                                # pragma: no cover
    render_fetch = None

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
HISTORY = DATA / "history"

# {DATA as a string: {sector: [pattern]}}, schema.json's buyer_words compiled
# once per data directory (see buyer_patterns).
_BUYER_PATTERNS: dict = {}


def buyer_patterns() -> dict:
    """The role rule's words: {sector: [pattern]} from each sector's
    `buyer_words` in schema.json (placements.buyer_patterns), read once per
    run. Keyed by DATA so a check pointing the build at a copy reads its own."""
    key = str(DATA)
    if key not in _BUYER_PATTERNS:
        try:
            schema = json.loads((DATA / "schema.json").read_text())
        except (OSError, json.JSONDecodeError):
            schema = {}
        _BUYER_PATTERNS[key] = placements.buyer_patterns(schema)
    return _BUYER_PATTERNS[key]


# {DATA as a string: ((stat of buyer_reads.json, stat of schema.json), (reads, renamed))}
_BUYER_READS: dict = {}


def _stat(path: pathlib.Path):
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        return None


def buyer_reads() -> tuple[dict, dict]:
    """(the model's buyer reads, schema.json's `renamed` map) for file_roles: data/
    buyer_reads.json (review_roles.buyer_phase; placements.BUYER_READS_FILE), {} when
    it is absent or unreadable, so every role files exactly as the matcher files it.
    Read again only when either file changes: a redraw files its rows one at a time
    (quick_rebuild's restamp). Keyed by DATA, like buyer_patterns."""
    key = str(DATA)
    path, schema_path = DATA / placements.BUYER_READS_FILE, DATA / "schema.json"
    stamp = (_stat(path), _stat(schema_path))
    held = _BUYER_READS.get(key)
    if held is None or held[0] != stamp:
        try:
            reads = json.loads(path.read_text()) if stamp[0] is not None else {}
        except (OSError, json.JSONDecodeError):
            reads = {}
        try:
            renamed = (json.loads(schema_path.read_text()) or {}).get("renamed")
        except (OSError, json.JSONDecodeError, AttributeError):
            renamed = None
        held = _BUYER_READS[key] = (stamp, (reads if isinstance(reads, dict) else {},
                                            renamed if isinstance(renamed, dict) else {}))
    return held[1]


def file_roles(postings: list[dict]) -> None:
    """THE ROLE RULE (owner, 2026-12-15): "Its main group gets all roles; other
    groups get a role only when the job ad names that buyer".

    Every row arrives stamped with its company's whole `also` (a crawl, a
    redraw's restamp, an HQ job). Here each keeps only the extras
    its own text names the buyer of: the groups the crawl read off its title
    and description (`buyers_in_ad`, kept on rows of companies with an extra
    group, since a redraw no longer has the description), and its title read
    again now - the whole text for an HQ job or a row read before the crawl
    kept the list. A second sub-group of the main group stays, because the
    main group gets every role. `also` leaves here as {sector, category}
    only: the evidence on a company's extras never rides on a posting. A
    HAND CAPTURE is filed here as any row whose description the board does
    not hold (review, 2026-12-15): it keeps no ad text (manual_row drops it),
    so it keeps its main group's own sub-groups and another group only where
    its title names that buyer (merge_manual stamps it with its company's
    `also` and files it through here).

    The board's sector filter (index.html inSector) and the alert digest
    (digest.matches) both read this `also`, so a group's view and its email
    follow the one rule. Idempotent: a board_payload of a board_payload is
    the same board.

    THE MODEL'S READ FIRST, WHERE THERE IS ONE (owner, 2026-12-15: "yes, build the
    model read"): the groups a role's ad names are placements.ad_names - the model's
    checked read of the role's ad (data/buyer_reads.json, review_roles.buyer_phase)
    where one applies to the row (its ad unchanged since, the group asked about),
    else exactly the matcher above. admin.sort_companies files by the same helper."""
    pats = reads = renamed = None
    for p in postings:
        if not isinstance(p, dict) or not p.get("also"):
            continue
        if pats is None:
            pats = buyer_patterns()
            reads, renamed = buyer_reads()
        named = placements.ad_names(p, reads, pats, renamed)
        p["also"] = placements.role_also(p["also"], p.get("sector"), named)


# sector -> buyer motion tier. 1 = municipal SaaS full-cycle, 2 = adjacent.
TIER = {"General Gov": 1, "Public Works": 1, "Parks & Rec": 1,
        "Public Safety": 2, "Transit & Parking": 2, "K-12 Schools": 2,
        # Municipal utilities and airports are public-sector buyers with the same
        # procurement motion, one step further from the city-hall relationship.
        "Utilities & Energy": 2, "Airports & Aviation": 2,
        # THE OWNER'S TIER RULING (2026-12-15, "set tiers as suggested"): a group
        # takes the tier of the group most of its companies came from. Housing &
        # Community Dev is 1 (it takes Permitting from General Gov); Courts &
        # Justice is 2 (it becomes Courts, Corrections & Justice and takes the
        # Corrections companies from Public Safety). Libraries, Clerk, Records &
        # Elections and Roads & Traffic are 1 when the regroup adds them.
        "Courts & Justice": 2, "Housing & Community Dev": 1,
        # NO TIER PRINTED, AS BEFORE: no ruling for these yet, and a tier is
        # printed on every company page (build_site, index.html), so None until
        # he rules. A sector schema.json adds gets a key here too, None until he
        # rules: selftest holds a key for every sector it names, each 1, 2 or
        # None, and the tiered ones to his rulings
        # (check_the_sector_maps_follow_the_schema).
        "Health & Human Services": None, "Higher Education": None}

# Which applicant-tracking systems actually rank applicants. A resume seeded with
# exact keywords helps on the first two and does close to nothing on the third.
# Kept in lockstep with job-hunter's core/parsers.py RANKS_* sets: a company
# scored "hard" in one repo and "soft" in the other would condition a resume
# score on a reader the dock says does not exist. oracle/paylocity/rippling
# were added when discovery learned those ATS families.
RANKS_HARD = {"workday", "icims", "taleo", "successfactors", "adp", "paycom",
              "oracle"}
RANKS_SOFT = {"greenhouse", "lever", "ashby", "smartrecruiters", "jazzhr",
              "workable", "recruitee", "jobvite", "bamboohr", "breezy",
              "rippling", "paylocity"}


def ats_tier(kind: str | None) -> str:
    k = (kind or "").lower()
    return "hard" if k in RANKS_HARD else "soft" if k in RANKS_SOFT else "none"



# Job-board hosts. A slug on one of these is a filing-cabinet drawer, not a
# company, so the question "is this board theirs" becomes "does the slug name
# them" - a different and much sharper test than for a bare domain.
_PROMOTE_ATS_HOSTS = (
    "greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "bamboohr.com",
    "myworkdayjobs.com", "workday.com", "recruitee.com", "breezy.hr", "gusto.com",
    "smartrecruiters.com", "jazzhr.com", "paylocity.com", "icims.com",
    "rippling.com", "applytojob.com", "taleo.net", "successfactors.com",
    "jobscore.com", "comeet.com", "teamtailor.com", "trinethire.com",
    "applicantpro.com", "hirehive.com", "hrmdirect.com", "ttcportals.com",
    "jobvite.com", "dayforcehcm.com", "adp.com", "gnahiring.com", "trakstar.com",
    "recruiterbox.com", "oraclecloud.com", "paycomonline.net",
    "hirebridge.com",
    "isolvedhire.com",
    "pinpointhq.com",
    "zohorecruit.com",
    "comeet.co",
    "successfactors.eu", "sapsf.com", "sapsf.eu", "sapsf.cn",
    # (Eightfold's shared host, app.eightfold.ai, serves every tenant's career
    # site by ?domain=, and Eightfold AI is a company on file: 2026-11-27)
    "eightfold.ai",
)

_SLUG_GENERIC = {
    "www", "jobs", "job", "boards", "board", "job-boards", "careers", "career",
    "apply", "recruiting", "hire", "hiring", "talent", "work", "people", "search",
    "eu", "us", "emea", "secure", "my", "app", "clients", "external", "en", "en-US",
}


def _brands_with_history(c: dict, companies: list) -> list | None:
    """The brands under a company, each with what it does and how it arrived.

    A bare list of names answers "who do they own" and nothing else. The
    reader's next question is always the same - what was that, and when did
    it change hands - and both facts are already on file: every company
    carries a one-line description, and an acquisition ruled through the
    queue carries its year and the sentence it was ruled from.

    Two sources, because a brand can be either. `brands` is hand-curated and
    holds the folded-away ones, which no longer have a record of their own
    (PerfectMind, ePACT). A live company pointing at this one through
    `parent` is the other kind, and it does have a record - RecDesk and
    Vermont Systems are both still on the board. Neither list alone is the
    set, so both are read and matched by was_id, then by name.

    Nothing here is composed. The paragraph is the stored description and
    the stored deal sentence; where a brand has neither, it renders as the
    name it always did.
    """
    listed = list(c.get("brands") or [])
    byid = {x["id"]: x for x in companies}
    byname = {(x.get("name") or "").strip().lower(): x for x in companies}
    seen = set()
    out = []

    def resolve(entry):
        was = entry.get("was_id")
        if was and was in byid:
            return byid[was]
        return byname.get((entry.get("name") or "").strip().lower())

    for b in listed:
        b = dict(b) if isinstance(b, dict) else {"name": str(b)}
        # A FOLDED-AWAY BRAND HAS NO RECORD TO RESOLVE TO, and it is the one
        # that most needs the paragraph: PerfectMind and ePACT exist nowhere
        # else. The write-up somebody did from their own materials is stored
        # on the brand entry itself, so it is the fallback.
        if b.get("description") and not b.get("does"):
            b["does"] = b["description"]
        kid = resolve(b)
        if kid:
            seen.add(kid["id"])
            b.setdefault("was_id", kid["id"] if kid.get("parent") else b.get("was_id"))
            b["does"] = kid.get("description") or None
            acq = kid.get("acquired") or {}
            if acq.get("year"):
                b["acquired_year"] = acq["year"]
            if acq.get("deal"):
                b["deal"] = acq["deal"]
            src = acq.get("source")
            if isinstance(src, str) and src.startswith("http"):
                b["source"] = src
        out.append(b)

    # A child that points here through `parent` and was never listed by hand.
    for kid in companies:
        if kid.get("parent") != c.get("name") or kid["id"] in seen or kid["id"] == c["id"]:
            continue
        acq = kid.get("acquired") or {}
        entry = {"name": kid.get("name"), "website": kid.get("website"),
                 "was_id": kid["id"], "does": kid.get("description") or None}
        if acq.get("year"):
            entry["acquired_year"] = acq["year"]
        if acq.get("deal"):
            entry["deal"] = acq["deal"]
        if isinstance(acq.get("source"), str) and acq["source"].startswith("http"):
            entry["source"] = acq["source"]
        out.append(entry)
    return out or None


def _domain_root(u: str) -> str:
    from urllib.parse import urlparse
    h = (urlparse(u or "").hostname or "").lower().replace("www.", "")
    parts = h.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else h


def _slug_candidates(url: str) -> list[str]:
    """Every label in a board url that could be an employer slug."""
    from urllib.parse import urlparse
    p = urlparse(url or "")
    out = []
    labels = (p.hostname or "").lower().split(".")
    for lab in labels[:-2]:                       # subdomains only
        if lab and lab not in _SLUG_GENERIC and not re.fullmatch(r"wd\d+", lab):
            out.append(lab)
    for seg in [s for s in p.path.split("/") if s][:3]:
        if seg.lower() in _SLUG_GENERIC or seg.isdigit():
            continue
        if re.fullmatch(r"[0-9a-f-]{16,}", seg):  # uuids
            continue
        out.append(seg)
    return out


def _slug_names(slug: str, names: list[str]) -> bool:
    """Does this slug name one of these companies?

    THE DIRECTION IS THE WHOLE POINT, and getting it wrong is how a parent's
    board gets adopted. A slug that EXTENDS the name is theirs: `kpaonline`
    for KPA, `d-fendsolutions` for D-Fend Solutions. A slug the name extends
    is almost always the PARENT: `xylem` for Xylem Vue, `zoll` for ZOLL Data
    Systems, `merative` for Curám by Merative. Xylem Vue sells water
    software; the sixteen roles on xylem's Workday are Rental Sales
    Representative and Treatment Senior Sales Representative, which is the
    pump business. ZOLL Data Systems sells EMS software; the fifteen roles on
    zoll's are Territory Manager Hospital/EMS and Account Executive - TherOx,
    a cardiac device. Neither set has anything to do with the company whose
    card it would have appeared on.

    So containment is allowed in one direction only.
    """
    t = _norm_slug(slug)
    if len(t) < 4:
        return False
    for n in names:
        n = _norm_slug(n)
        if len(n) < 3:
            continue
        if t == n:
            return True
        if t.startswith(n) and len(t) > len(n):   # slug extends the name: theirs
            return True
    return False


def _norm_slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _stored_roles_as_jobs(c: dict) -> list[dict]:
    """Roles the refresh pass verified, for a board that will not enumerate.

    On 2026-08-28, 98 cards said a company was hiring and showed nothing to
    click. Their boards are JavaScript shells the enumerator cannot read, but
    the refresh pass had already rendered them and stored a real role with a
    working url. The role existed; only the path from it to the board was
    missing.

    Two filters stand between that stored role and the public card, and both
    were written from failures this board has actually had:

    1. NO SYNTHETIC MARKERS. 89 of those 98 held no title at all - just
       "AE-type role (page scan)", a marker meaning AE-ish words appeared
       somewhere on a page. Publishing one would invent a posting. They are
       skipped, and their cards go on saying nothing rather than something
       false.

    2. THE ROLE MUST BE THEIRS. Own domain, or an ATS slug that names them in
       the extending direction only. Cartegraph's stored role is on
       opengov.com and Ident-A-Kid's on centegix.com; publishing those would
       rebuild the exact false Yes that five cards were fixed for.
    """
    h = c.get("hiring") or {}
    site = _domain_root(c.get("website") or "")
    names = [c.get("name") or ""] + list(c.get("also_known_as") or [])
    for b in (c.get("brands") or []):
        names.append(b.get("name") if isinstance(b, dict) else str(b))

    out = []
    for r in (h.get("roles") or []):
        title, url = (r.get("title") or "").strip(), (r.get("url") or "").strip()
        if not title or not url or r.get("synthetic"):
            continue
        if "page scan" in title.lower():          # stored before `synthetic` existed
            continue
        # The posting loop drops these anyway, but a promotion count that
        # includes roles which never reach the board is a number that lies
        # about its own work. SchoolStatus's stored role is "Account Executive
        # (Future Opportunities)" - a talent pool, not an opening.
        if roles.not_a_listing(title, *names):
            continue
        board = _domain_root(url)
        if not board:
            continue
        if board != site:
            if board not in _PROMOTE_ATS_HOSTS:
                continue                          # somebody else's domain
            if not any(_slug_names(s, names) for s in _slug_candidates(url)):
                continue                          # somebody else's drawer
        out.append({"title": title, "location": r.get("location") or "", "url": url})
    return out



def _scan_lead(c: dict) -> bool | None:
    """Did a page scan see a quota title we could not turn into a posting?

    True only when the stored evidence is the SYNTHETIC page-scan marker -
    "AE-type role (page scan)", which carries no title, no location and the
    careers page as its url. A real stored role does not come through here;
    it becomes a posting via _stored_roles_as_jobs().
    """
    h = c.get("hiring") or {}
    if h.get("status") not in ("Yes", "Sales (non-AE)"):
        return None
    for r in (h.get("roles") or []):
        if r.get("synthetic") or "page scan" in (r.get("title") or "").lower():
            return True
    return None



RENDER_ATTEMPTS = ROOT / "data" / "render_attempts.json"


def _load_render_attempts() -> dict:
    """When each board was last handed to the browser, successful or not.

    Recorded on the ATTEMPT, never on the outcome. A board that renders and
    finds nothing and a board that times out have both had their turn, and
    the whole point of this file is to rotate turns.
    """
    try:
        return json.loads(RENDER_ATTEMPTS.read_text())
    except Exception:
        return {}


def _save_render_attempts(d: dict) -> None:
    RENDER_ATTEMPTS.parent.mkdir(parents=True, exist_ok=True)
    RENDER_ATTEMPTS.write_text(json.dumps(d, indent=0, sort_keys=True))


# A JS careers page that has shown postings lately is rendered first, every
# night, while it keeps doing so. 21 days is about three turns of the old
# rotation, so a page that yields on one turn is still in the window when the
# next is due.
YIELD_DAYS = 21


def recent_yielders(today: str, days: int = YIELD_DAYS,
                    history: pathlib.Path | None = None) -> dict:
    """{company id: the last night it had a posting on the board}, over the
    snapshots of the `days` nights before `today` (data/history).

    WHY. A careers page only a browser can read publishes its roles on the
    nights it gets a render turn, and with ~920 such pages sharing a 900s
    budget a turn came round every four to seven nights. Measured over
    2026-11-03..11-19: 53 of the 152 html companies that showed postings did
    so only on some nights, 39 of them showed nothing on the last one, and
    each came back on its next turn (Caselle 11-07, 11-14, 11-17; Conduent
    11-11, 11-16; UKG 11-13, 11-17). So the page was readable all along and
    the board said "nothing open" six nights in seven. These are the pages a
    render is worth spending on first: 95% of renders of every other page
    return nothing.

    Read when called, like history_first_seen. Tonight's own snapshot is not
    read (it is written after the render), nor is anything older than the
    window, so a page that stops yielding leaves the front of the queue by
    itself.

    NOT A COMPANY WHOSE POSTINGS THAT NIGHT CAME FROM THE PAGE READER (the
    snapshot's `page_reader` list). Those roles are in the same history with
    nothing on the id to say who read them, so every company the reader read
    became a "yielder" for 21 nights and went to the FRONT of this queue,
    where its render finds nothing every time (that is why the reader had it):
    with ~180 of them the 900 s render budget is spent before the ~870 pages
    that have never had a render get one. The two queues are separate: the
    reader's own order is page_reader.order. A night the render itself read
    the company still counts.
    """
    history = HISTORY if history is None else history
    try:
        start = (dt.date.fromisoformat(today) - dt.timedelta(days=days)).isoformat()
    except ValueError:
        return {}
    out: dict = {}
    for f in sorted(history.glob("*.json")):
        if not (start <= f.stem < today):
            continue
        try:
            snap = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        day = snap.get("date") or f.stem
        by_reader = snap.get("page_reader")
        by_reader = {x for x in by_reader if isinstance(x, str)} \
            if isinstance(by_reader, list) else set()
        for i in snap.get("ids") or []:
            if isinstance(i, str) and "::" in i:
                co = i.split("::")[0]
                if co not in by_reader and day > out.get(co, ""):
                    out[co] = day
    return out


def render_order(wanted: list, attempts: dict, yielded: dict) -> list:
    """The order the render pre-pass hands boards to the browser.

    Recent yielders first (recent_yielders), then everything else least
    recently attempted first, a board never tried ahead of every dated one,
    the id breaking ties so the order is stable. Within the yielders the
    least recently attempted also goes first, so a budget that cannot reach
    all of them still rotates among them.
    """
    return sorted(wanted, key=lambda c: (c["id"] not in yielded,
                                         attempts.get(c["id"], ""), c["id"]))


def board_url(c: dict) -> str | None:
    """Where a person can go look themselves. Matters most where extraction fails."""
    a = c.get("ats") or {}
    kind, ref = a.get("type"), a.get("ref")
    if kind == "successfactors":
        # the ref is the career site's origin; its list of every posting is
        # /search/ (a ref that is not an origin is never linked: their website)
        try:
            return ats.successfactors_origin(ref) + "/search/"
        except ats.AtsError:
            return c.get("website")
    if kind == "jobvitefeed":
        # the ref is a Jobvite company id; a person looks at Jobvite's own
        # careers page for the account, never the feed (it is for programs,
        # and names a person on every row); a ref that is no id: their website
        try:
            return ats.jobvitefeed_page(ref)
        except ats.AtsError:
            return c.get("website")
    if kind == "trinethire":
        # the board's own list, its embed - the page the reader reads, every
        # opening on it, each linking its posting and its form - and never
        # /jobs, TriNet's career page, which tells a person "Currently no
        # openings available." while the list carries them (2026-11-23); a
        # ref that is no board: their website
        try:
            return ats.trinethire_url(ref)
        except ats.AtsError:
            return c.get("website")
    if kind == "jobscore":
        # the board's hosted list on careers.jobscore.com, every opening on
        # it, each linking its posting - never the feed, which is for
        # programs and names a hiring team; a ref that is no slug: their
        # website
        try:
            return ats.jobscore_page(ref)
        except ats.AtsError:
            return c.get("website")
    if kind == "trakstar":
        # the tenant's own careers page, <slug>.hire.trakstar.com: every opening
        # on it, each linking its posting - never the feed, which is for
        # programs, and never a ref that is no slug (an address would have been
        # published as it stood): their website
        try:
            return ats.trakstar_page(ref)
        except ats.AtsError:
            return c.get("website")
    if kind == "clearcompany":
        # the hosted site, apply.clearcompany.com/<slug>: every opening, each
        # linking its posting and its form - never the tenant host
        # (<tenant>.clearcompany.com), which robots.txt closes; a ref that is
        # no board: their website
        try:
            return ats.clearcompany_url(ref)
        except ats.AtsError:
            return c.get("website")
    if kind == "phenom":
        # the site's own search page, every opening on its locale board, on
        # the employer's own careers host - never a row's applyUrl, which is
        # the system behind the site (a Workday, Greenhouse or Ashby address);
        # a ref that is no site: their website
        try:
            return ats.phenom_search_url(ats.phenom_base(ref))
        except ats.AtsError:
            return c.get("website")
    if kind == "amazonjobs":
        # the site's own search for the business's sales roles, on the site
        # the reader reads - never a row's apply address (account.amazon.jobs);
        # a ref that is no business: their website
        try:
            return ats.amazonjobs_page(ref)
        except ats.AtsError:
            return c.get("website")
    if kind == "ibmcareers":
        # IBM's own careers search, https://www.ibm.com/careers/search, the
        # page that asks the API the reader asks; a ref that is not it: their
        # website
        try:
            return ats.ibmcareers_url(ref)
        except ats.AtsError:
            return c.get("website")
    if kind == "oracle":
        # the candidate site's own page, https://<host>/hcmUI/CandidateExperience/
        # en/sites/<site number>: the site the reader reads (the old one-string
        # form, a bare host, is the site CX_1); a ref that is no site: their website
        try:
            return ats.oracle_page_url(*ats.oracle_ref(ref))
        except ats.AtsError:
            return c.get("website")
    if kind == "eightfold":
        # the careers page with its group, https://<host>/careers?domain=<group>:
        # every opening, each linking its own page; a ref that is no board:
        # their website
        try:
            return ats.eightfold_url(ref)
        except ats.AtsError:
            return c.get("website")
    if kind == "html" and ats.trinethire_career(ref) is not None:
        # a careers page on file that is TriNet's career page links the same
        # board's list, its embed: that page says there are no openings
        # whatever the list carries (blind review 13, 2026-11-24: three
        # records point at it)
        parts = urllib.parse.urlsplit(ref)
        return f"https://{ats.TRINETHIRE_HOST}{parts.path.rstrip('/')}/embed"
    if isinstance(ref, str) and ref.startswith("http"):
        return ref
    pat = {"greenhouse": "https://job-boards.greenhouse.io/{r}",
           "lever": "https://jobs.lever.co/{r}",
           "ashby": "https://jobs.ashbyhq.com/{r}",
           "breezy": "https://{r}.breezy.hr",
           "recruitee": "https://{r}.recruitee.com",
           "workable": "https://apply.workable.com/{r}",
           "jazzhr": "https://{r}.applytojob.com/apply",
           "bamboohr": "https://{r}.bamboohr.com/careers",
           "rippling": "https://ats.rippling.com/{r}/jobs",
           "smartrecruiters": "https://careers.smartrecruiters.com/{r}",
           "icims": "https://{r}.icims.com/jobs/search?ss=1",
           # (Gusto's and Gem's boards are where the desk's card opens too)
           "gusto": "https://jobs.gusto.com/boards/{r}",
           "gem": "https://jobs.gem.com/{r}",
           "hirebridge": "https://recruit.hirebridge.com/v3/jobs/list.aspx?cid={r}",
           "applicantpro": "https://{r}/jobs/",
           "teamtailor": "{r}",
           "pinpoint": "https://{r}.pinpointhq.com",
           "zohorecruit": "{r}",
           "jobvite": "https://jobs.jobvite.com/{r}/jobs"}
    if kind == "workable" and isinstance(ref, str) and ref.strip().rstrip("/").isdigit():
        # A WORKABLE ACCOUNT NUMBER READS AND DOES NOT OPEN. The widget a
        # careers page embeds asks for the board by number, and the reader
        # asks the same address; apply.workable.com/<number> is Workable's
        # error page. wire_found.py wires the slug, so this is the net under
        # it: a number that reaches the record another way links their site.
        # Tested as the reader reads it - "710855/" is the same number.
        return c.get("website")
    if kind in pat and isinstance(ref, str):
        return pat[kind].format(r=ref)
    # (a comeet board on file as "<UID>|<TOKEN>" has no page of its own a
    # person can open, and the pair is never printed: their website)
    return c.get("website")


# Some companies belong here for a slice of what they do. Anthropic and OpenAI
# sell into state and local government, but their boards are 500 and 750
# postings of research and infrastructure, and importing all of it would bury
# the market this board is about under a horizontal company's headcount.
#
# This is NOT the same as Palantir or Verkada carrying engineering reqs. Those
# ARE govtech companies, and what they are building is real signal about where
# they are. A horizontal vendor's ML researcher is not.
#
# So: `sled_only: true` on a company keeps the roles that name the public sector
# and drops the rest. The company still appears with an honest count.
SLED_ROLE = re.compile(
    r"public[- ]sector|\bstate,?\s*(and|&|/)?\s*local\b|\bSLED\b|\bSLG\b|\bSLTT\b|\bpub[- ]?sec\b|"
    r"\bgov(ernments?|tech|t)?\b|"
    r"civic|municipal|federal|public safety|\bK-?12\b|higher[- ]ed", re.I)

# ...but not another country's public sector. "Account Executive - Public
# Sector (ASEAN)" and "Account Director, Public Sector - Tokyo" both matched,
# and neither is this market. This board is US state and local.
# FEDERAL IS OUT OF SCOPE FOR THIS BOARD (owner, 2026-09-12). This used to be
# AMBIGUOUS_SCOPE and the name was honest: a federal role is selling tech to
# government and it is not state and local, and only a person could settle
# which of those this board is about. That is settled - solesourcejobs.com is
# becoming a separate federal board, and these roles belong there.
#
# A PERSON'S RULING STILL BEATS IT IN BOTH DIRECTIONS. Nothing here overrides
# a scope ruling somebody made, in either direction, and the drop is COUNTED
# per company rather than silently applied: a wrong "out of scope" is the one
# mistake this board cannot see, because the company simply stops appearing.
#
# "FEDERAL WAY" IS A CITY OF 100,000 IN WASHINGTON STATE, and Federal Heights
# is one in Colorado. Both are exactly the state-and-local buyers this board
# exists for, and `\bfederal\b` matches both - the same shape as the two
# capitals that were not a US state and the city that was called "in-office
# preferred in San Mateo". None is on the board today; the guard is here so
# the day one is, it is not deleted as a federal role.
FEDERAL_ROLE = re.compile(
    r"\bfederal\b(?!\s+(way|heights|hill|hts\b))|national security|"
    r"intelligence community|\bDoD\b|civilian agenc|\bCONUS\b|"
    r"department of defen[cs]e|"
    # the services and the new name, as AWS and Oracle title their federal seats
    # (2026-11-30: "Account Executive, AWS NATSEC", "Account Manager, USAF",
    # "Senior Sales Executive - 4th Estate", "Department of War"). "DoW" alone is
    # NOT here: Dow Jones and Dow Chemical are companies, not the Pentagon.
    r"department of war|\bNATSEC\b|\b4th estate\b|\bUSAF\b|\bair force\b|\bspace force\b|"
    r"\bmarine corps\b|\bcoast guard\b|\bU\.?S\.? (army|navy)\b|"
    # CLEARANCE AND COMMAND WORDS (2026-12-08). Once the board carries every family, an
    # engineer's title says federal the way a seller's never had to: "Software Engineer
    # (TS/SCI)", "Cleared Software Engineer", "Data Scientist - Full Scope Poly",
    # "Systems Engineer, USSOCOM". Only federal and defence work carries these. NOT
    # here: "DHS" (a state's Department of Human Services is the buyer this board is
    # for), FedRAMP and StateRAMP (states buy on them too), a bare "Secret" ("Secret"
    # is only federal as "Top Secret" or "Secret clearance"; "Secretary" is never a
    # match), and a bare "clearance" (a retailer's clearance, a customs or site
    # clearance). "Cleared" is a whole word: "Uncleared" and "Clearance" are not it.
    r"\bTS\s*[/-]?\s*SCI\b|\btop[- ]secret\b|\bsecret clearance\b|\bsecurity clearance\b|"
    r"\bpolygraph\b|\b(full[- ]scope|CI|counter[- ]?intelligence)\s+poly\b|\bcleared\b|"
    r"\b(US)?SOCOM\b|\bINDOPACOM\b|"
    # THE US GOVERNMENT BY NAME, AND DEFENCE BESIDE "GOVERNMENT" (2026-12-08). "Government"
    # alone places a title in SLED, so Palantir's "Forward Deployed Software Engineer - US
    # Government" (43 postings), GitLab's "U.S. Government Support", Planet's "US Government
    # Defense & Intelligence" and Echodyne's "Defense & Government" showed as SLED work.
    # "US"/"U.S." right before "Government" (or "Gov", "Govt"), and "USG"; defence,
    # military, intelligence or national security joined to "Government" by "&", "and" or
    # "/", either way round; "Armed Forces"; military recruiting (EAB sells it to the
    # services). NOT "US State & Local Government" or "US Public Sector" (the word after US
    # is not Government), not "GovCloud", and not "Business Intelligence and Government"
    # (a reporting team, not the intelligence community). Nor where a word before it makes
    # the defence or the intelligence a state's or a business's (blind review, 2026-12-08):
    # "Public Defense" (county public defenders), "Public Safety Intelligence", "Location",
    # "Market", "Competitive", "Crime" or "Criminal Intelligence" - and since 2026-12-24
    # (open problem co-federal-defence-denylist) not by a list of those words, which let
    # every other qualifier ("Threat Intelligence & Government Affairs", "Revenue
    # Intelligence and Government Partnerships") read as federal: the defence, military or
    # intelligence word must HEAD ITS CLAUSE, at the start of the title or right after a
    # comma, a dash, a bracket, a slash, a colon, a bar or "US" - or after a semicolon, "&"
    # or "and", where a vertical is listed ("Aerospace & Defense and Government", blind
    # review of the fix: the clause-head rule alone let those read as SLED). Military recruiting only
    # as EAB names what it sells ("Military Recruitment & Marketing Solutions"): a
    # "Talent Acquisition Partner, Military Recruiting" hires veterans for the company.
    r"\bU\.\s?S\.\s*gov(ernment|t)?\b|\bUS\s+gov(ernment|t)?\b|"
    # "USG" never in a title that names a university or Georgia: the University System of
    # Georgia (USG) is a state system and a buyer this board is for (blind review of the fix)
    r"^(?!.*\b(universit(y|ies)|georgia)\b).*?\bUSG\b|"
    r"(?:^|[,;&(\[{/:|\u2013\u2014-]|\band\s|(?-i:\bU\.?S\.?)\s)\s*"
    r"(defen[cs]e|military|intelligence|national security)"
    r"\s*(&|and|/)\s*gov(ernment|t)?\b|"
    r"\bgov(ernment|t)?\s*(&|and|/)\s*(defen[cs]e|military)\b|"
    r"\barmed forces\b|\bmilitary\s+recruit(ing|ment)\s*((&|and)\s*marketing|solutions)\b", re.I)
AMBIGUOUS_SCOPE = FEDERAL_ROLE        # the old name, for anything still reading it

NOT_OUR_GOV = re.compile(
    r"\bASEAN\b|\bEMEA\b|\bAPAC\b|\bLATAM\b|\bUK\b|Tokyo|Japan|Singapore|"
    r"Korea|\bIndia\b|Australia|Canada|Germany|France|Netherlands|Nordics|Ireland|"
    r"Brazil|(?<!New )\bMexico\b|Dubai|\bUAE\b|Israel|"
    # ANOTHER COUNTRY'S STATES AND PEOPLES (2026-12-08): Thales's "Client Executive - NSW
    # State Government" and "QLD State Government" showed as SLED roles in the US list.
    # Whole words: AUS, NSW, QLD, Queensland, New South Wales, Tasmania; VIC and Victoria
    # only beside "State" or "Government" (Victoria is a US town too); German (never
    # Germantown, a US town), DACH, British, Scotland, Scottish, New Zealand, Europe, EU.
    # NEVER "Commonwealth" (Massachusetts, Virginia, Pennsylvania and Kentucky are
    # commonwealths), "Indian" (tribal governments are this board's buyers), "England"
    # (New England) or "Wales" alone (a US town). And an "International" public sector or
    # government, either way round (Dataminr's "Customer Success Manager, International
    # Public Sector" is a London seat; review_roles._NOT_LOCAL_GOV reads it the same way),
    # never a bare "International": International Falls, Minnesota is a US city.
    r"\bAUS\b|\bNSW\b|\bQLD\b|\bvic(toria|torian)?\s+(state\s+)?gov(ernment|t)?\b|"
    r"\b(state|gov(ernment|t)?)\W{1,3}VIC\b|"
    r"\bQueensland\b|New South Wales|\bTasmania|\bGerman\b|\bDACH\b|\bBritish\b|"
    r"\bScot(land|tish)\b|New Zealand|\bEurope|\bEU\b|"
    r"\binternational\s+(public[- ]sector|gov(ernments?|t)?)\b|"
    r"\b(public[- ]sector|gov(ernments?|t)?)\W{1,3}international\b(?!\W{1,2}falls\b)", re.I)


def opening_id(company_id: str, title: str) -> str:
    """The unit the board COUNTS: one company advertising one job title.

    Xplor Recreation posts "Account Executive" to 93 service areas across 15
    states while its whole board holds 7 other roles. Those are 93 real
    SmartRecruiters requisitions and they are not 93 jobs, and reporting them
    as 93 put a single advertisement third on a leaderboard of the biggest
    go-to-market pushes in the market. Civica goes further and lists ONE
    Workable requisition - same url - under six Australian cities.

    So a headline number counts openings and carries the spread next to it:
    "470 sellers wanted, advertised in 607 postings" is a sentence someone can
    check by hand. The per-location rows all stay - a reader who wants the
    Tucson requisition still gets exactly it - only the counting changes.

    This is also the id every shared link and saved role carried before
    posting_id() below started disambiguating them, which is why it stays the
    prefix of the new one.
    """
    return f"{company_id}::{title}"


def posting_key(url) -> str | None:
    """What a posting's address NAMES, for the platforms whose one posting is
    written more than one way - a TriNet Hire posting by its company number
    and job id, a ClearCompany posting by its slug and job id, a Phenom
    posting by its site's baseUrl and jobId, an Eightfold posting by its host
    and position id (2026-11-27: UKG's and Eightfold's careers pages, type
    html, listed /careers/job/<id> under titles with the place and the
    department glued on, so the reader's rows match none of them by id) - or
    None for any other address. carry_first_seen matches a posting on it when
    the reader or the place written beside it changed. posting_id hashes only
    TriNet's (see there). (A Phenom posting's address is the same under the
    html reader and its own, and the place is not: the html rows on file
    carry none, or the tail of a title the html reader cut -
    carry_first_seen.)"""
    return (ats.trinethire_posting_key(url) or ats.clearcompany_posting_key(url)
            or ats.phenom_posting_key(url) or ats.eightfold_posting_key(url))


def posting_id(company_id: str, title: str, url: str | None, location: str) -> str:
    """One id per requisition, stable across runs.

    company::title alone was the id and it is not unique: the 93 Xplor rows
    shared one, and the site resolves a role by `find(x => x.id === id)`, so
    92 of 93 readers who clicked a city opened a different city's job, and
    saving Goodyear and reopening it showed Tucson.

    url plus location is what actually separates two rows the board gave us.
    url alone does not: Workable answers six cities with one requisition url.

    Hashed rather than spliced in whole so the id stays short and there is no
    per-ATS requisition-id parsing to get wrong. Hashed from the posting's own
    content rather than from its position in the list, because an id that
    churns when a board reorders breaks every saved role and every shared link
    on every refresh, and turns the daily history diff into noise.

    ONE ADDRESS IS KEYED ON WHAT IT NAMES, not on how it is spelled: a TriNet
    Hire posting's address carries the company's CURRENT slug, which a rename
    changes (5502-fraudscope became 5502-codoxo), so it is hashed as its
    company number and job id (ats.trinethire_posting_key) and keeps its id,
    its first-seen day and its saved links across a rename (blind review 13,
    2026-11-24). Every other address is hashed as it is - a ClearCompany
    posting's too. Keyed on its slug and job id, Rehrig Pacific's eight rows
    on file (its careers page's, ?noheader=False&jobId=<id>, no place) took
    new ids at the first build after the reader merged, before any board was
    wired, and moved again when the reader gave them a place (blind review of
    the identity, 2026-11-24): saved roles key on the id. Hashed as written,
    they keep their ids until the company is moved to its reader, and move
    once then, keeping their first-seen day and their opening id
    (carry_first_seen matches them on posting_key).

    A JOBSCORE POSTING IS ITS ADDRESS ALONE (ats.jobscore_posting_key): one
    address is one posting - its 22-character id names it - so the place
    beside it is no part of its key. The hosted list a careers page reader
    reads states no place, and the feed states one, so keyed with its place
    a posting would move ids the night its company moves from type html to
    jobscore: its first-seen day reset, and every saved role and shared link
    to it broken (2026-11-24: ImageTrend's 7 on the board, first seen 09-25
    to 11-03, would all have). Keyed on its address it is the same posting,
    id and day, under either reader. A rename of the account's slug, or a
    title slug JobScore writes anew, moves the address and so the id; the
    first-seen day is carried across by the 22-character job id
    (carry_first_seen).

    A PAYLOCITY ROW IS HASHED FROM ITS BOARD'S ADDRESS, NOT ITS OWN LINK
    (2026-12-25). Its link moved from the board to the job's own page, and the
    crawl hashes the address it always did (kept_ids), so no saved role or shared link broke. So the id of a
    Paylocity row cannot be worked out from the row's `url`: carry the id, as
    quick_rebuild.takeover does.
    """
    return f"{opening_id(company_id, title)}::{posting_disc(url, location)}"


def kept_ids(cid: str, jobs: list, was: dict, ever=()) -> dict:
    """{id(row): posting id} for the rows whose link is not what their id is
    hashed from (`_id_url`, ats.fetch_paylocity). `was` is {id: url} as last seen
    (last_links), `ever` the ids first snapped since LINKS_MOVED: a board that does not
    answer publishes no rows, and one such night must not make us forget which
    job had which id (second blind review, 2026-12-25).

    SEVERAL JOBS, ONE TITLE, ONE PLACE: the board's address gives them all one
    id, and one of them can have it. AN OPEN JOB NEVER CHANGES ID (blind review,
    2026-12-25: with the lowest number simply taking it, the other job lost its
    own id the night the lowest closed, and the job on show was dated anew when
    a lower number came back). So: a job last seen under an id of its own keeps
    it; the job last seen under the shared id keeps that; and only where nobody
    open holds the shared id does the lowest-numbered newcomer take it, as a job
    put up again always has."""
    def job(url):
        return ats.paylocity_job(url) or url
    groups: dict = collections.defaultdict(list)
    plainly = set()                                  # ids that rows with no link of their own have
    for j in jobs:
        title, loc = (j.get("title") or "").strip(), j.get("location") or ""
        if j.get("_id_url") and j.get("url"):
            groups[(title, loc, j["_id_url"])].append(j)
        elif j.get("url"):
            plainly.add(posting_id(cid, title, j["url"], loc))
    out: dict = {}
    for (title, loc, board), rows in groups.items():
        shared = posting_id(cid, title, board, loc)
        own = {id(j): posting_id(cid, title, j["url"], loc) for j in rows}
        out.update(own)
        free = [j for j in rows if own[id(j)] not in was and own[id(j)] not in ever]
        holder = [j for j in free if shared in was and job(was[shared]) == job(j["url"])]
        if free and shared not in plainly:
            num = lambda j: (len(str(job(j["url"]))), str(job(j["url"])))            # noqa: E731
            out[id((holder or sorted(free, key=num))[0])] = shared
    return out


# the day Paylocity's rows took links of their own (written 2026-12-25, on main
# since 2026-12-30: no id of theirs was first snapped between). An id first snapped before it
# was hashed from an address the board stated then, and says nothing of who has which
# id now: counted, it moved one of the 148 roles on the board (measured 2026-12-25).
LINKS_MOVED = "2026-12-25"


def last_links(cache: dict, notes: list, board: list) -> dict:
    """{posting id: the link it last had}: last night's board, else the roles
    waiting to be read, else the latest page an ad was read from (jd_cache)."""
    out: dict = {}
    read = [(str(e.get("read_on") or ""), url.split("#", 1)[0], e) for url, e in (cache or {}).items()
            if isinstance(e, dict) and ats.paylocity_job(url.split("#", 1)[0])]
    for _on, url, e in sorted(read, key=lambda r: r[:2]):
        out.update((i, url) for i in e.get("ids") or () if isinstance(i, str))
    out.update((r["id"], r.get("url")) for r in [*notes, *board] if r.get("id"))
    return out


def posting_disc(url: str | None, location: str) -> str:
    """The last part of posting_id: the posting's address and place hashed,
    the part a snapshot's id carries of them (carry_first_seen looks a
    posting's earlier nights up by it)."""
    posting = ats.jobscore_posting_key(url)
    key = (f"{posting}\n" if posting else
           f"{ats.trinethire_posting_key(url) or url or ''}\n{location or ''}")
    return hashlib.blake2s(key.encode("utf-8"), digest_size=4).hexdigest()


# THE LONGEST LOCATION A POSTING PUBLISHES. A board may list every office a
# role can sit in as one location string: Zscaler's "Principal Specialist Sales
# Engineer ... Healthcare/SLED" named 14 remote states in 649 characters, the
# self-test of the board the 2026-11-20 nightly built refused it (nothing on a
# posting is prose, so nothing passes 500), and that night's board was not
# published at all. The whole string is still read - the id is hashed from
# it, and geography() and is_us() read every place in it - only the copy that
# ships is cut, at a place boundary, with how many more it named.
LOCATION_CHARS = 200
_PLACE_SEP = re.compile(r"\s*(?:;|\||\n)\s*")


def published_location(location: str) -> str:
    """The location a posting ships: the board's own words, whole places only,
    at most LOCATION_CHARS characters, ending "and N more" when places were
    left off. A location that fits is returned exactly as given."""
    loc = location or ""
    if len(loc) <= LOCATION_CHARS:
        return loc
    places = [x for x in _PLACE_SEP.split(loc) if x.strip()]
    if len(places) > 1:
        kept = []
        for i, place in enumerate(places):
            more = len(places) - (i + 1)
            tail = f"; and {more} more" if more else ""
            trial = "; ".join(kept + [place])
            if len(trial + tail) > LOCATION_CHARS:
                break
            kept.append(place)
        if kept:
            more = len(places) - len(kept)
            return "; ".join(kept) + (f"; and {more} more" if more else "")
    # one place longer than the limit, or a first place that does not fit:
    # cut at the last comma or space that leaves room for the mark
    head = loc[:LOCATION_CHARS - 1]
    cut = max(head.rfind(", "), head.rfind(" "))
    return (head[:cut] if cut > LOCATION_CHARS // 2 else head).rstrip(" ,;") + "\u2026"


def safe_url(u: str) -> str:
    """A url a browser can actually open.

    Two postings on the board carried a LITERAL SPACE in their href -
    PowerSchool's carried it in a query value ("location=CA--Remote - CAN")
    and Survalent's in a filename ("Job_Posting_Account Development Rep").
    A space is not legal in a url and a browser will not follow it, so both
    were dead links on a job board whose entire value is that the link works.
    Two out of 4,369, which is exactly the kind of defect that never shows up
    in a summary and always shows up to the one person who clicks it.

    Encodes only what is unsafe and leaves existing %XX escapes alone, so
    running this twice cannot turn %20 into %2520.
    """
    if not isinstance(u, str) or not u:
        return u
    out = []
    i = 0
    while i < len(u):
        ch = u[i]
        # an escape that is already an escape stays one
        if ch == "%" and i + 2 < len(u) and all(
                c in "0123456789abcdefABCDEF" for c in u[i + 1:i + 3]):
            out.append(u[i:i + 3])
            i += 3
            continue
        if ch == " ":
            out.append("%20")
        elif ch in "<>\"{}|\\^`" or ord(ch) < 0x21:
            out.append("%%%02X" % ord(ch))
        else:
            out.append(ch)
        i += 1
    return "".join(out)


# The contract's five pay periods (selftest's COMP_PERIODS): a block with none
# of them is not published, by the crawl or by quick_rebuild's redraw.
COMP_PERIODS = ("hour", "day", "week", "month", "year")

def derived(row: dict) -> dict:
    """The facts we keep off a fetched row's description, and the text we drop.

    ats.py hands every row a `jd` (the description as plain text) and a `comp`
    (a pay range, from the board's own field or parsed out of that text). The
    jd is the input to this function and never reaches a POSTING: 4,355
    descriptions average ~6,000 characters, so shipping them on the rows would
    put roughly 25MB into a file every visitor downloads before the board
    draws. Facts out here; the prose itself is filed apart, one file a company,
    by jd_store (data/jd/, the owner's ruling of 2026-12-24: "Show it, text in
    the public repo"; until then, from 2026-10-08, it was dropped).

    Two facts come back, in four keys.

    **comp** is the contract block verbatim - min, max, currency, period,
    source, raw. `raw` is the quote the figures came from and is what makes the
    number checkable by a person, so it is never dropped or rewritten.

    **comp_floor / comp_period** are the cheap filter, and they travel
    together on purpose. The tempting field is one annualised number so the
    site can sort every posting against every other, and it cannot be built
    honestly: turning $67.50/hour into a yearly figure means choosing hours per
    week and weeks per year, and the board would then be publishing a salary
    the employer never stated. So the number keeps the units it was stated in,
    and two rows only compare when their comp_period matches.

    comp_floor is `min` and never `max`. "Up to $200,000" states a ceiling and
    says nothing at all about the floor; reading 200000 as the floor would
    advertise a minimum nobody offered. A posting that stated only an upper
    bound therefore has a comp and a null comp_floor - which is the point of
    deriving this once here rather than letting each consumer re-derive it and
    get that case wrong.

    **jd_seen** is whether a description was actually read. "This employer did
    not state pay" and "we never read this posting" are different facts and a
    reader has to be able to tell them apart; without this field they look
    identical, and a board that silently reported the second as the first would
    be doing exactly what a false "None found" does to a warm door. The two are
    independent, not a sequence: Breezy publishes a pay range in the list
    response and no description at all, so polco's row is jd_seen false with a
    real comp on it.
    """
    # Both fields are type-checked rather than trusted. A fetcher bug must not
    # cost the whole board: everything below the fetch is one process building
    # one file, so an AttributeError on a malformed comp or jd would end the run
    # with no board written at all - which the site reads as nobody hiring
    # anywhere. A bad row costs its own pay range and nothing else.
    comp = row.get("comp")
    if not isinstance(comp, dict):
        comp = None
    # ...nor one whose period is not the contract's (2026-10-23). Recruitee
    # sent VertiGIS's "60000-70000 USD" with no interval, and a range with no
    # period cannot be told from an hourly rate, out by two thousand. Dropped
    # HERE and not at the fetch: there, a block with no comp falls back to
    # reading the text, which assumes a year (Lever's "one-time" stipend would
    # have published as a salary).
    elif comp.get("period") not in COMP_PERIODS:
        comp = None
    jd = row.get("jd")
    # A CAPTURED row carries its description under `jd_text`, not `jd`, and
    # nothing has ever read it. ats.py parses pay out of a description for
    # rows it fetched; a captured row never went through ats.py, so its text
    # sat in manual.json unparsed while the row published with no pay at all.
    # These are the postings that most need it - a captured row exists exactly
    # because no fetcher can enumerate that company's board, so the pay range
    # in that text is the only one anybody will ever get for it. Measured on
    # 279 real descriptions, salary.py finds a stated range in 216 of them.
    #
    # Parsed HERE rather than at capture time on purpose: salary.py is tuned
    # toward silence and gets loosened only by adding anchored forms, so a
    # description parsed once at capture is frozen at whatever the parser knew
    # that day, while one parsed at build time picks up every later fix.
    # A BACKFILLED DESCRIPTION HAS TO BE PARSED HERE, and this is the whole
    # reason read_descriptions.py is worth running.
    #
    # ats.plain_rows is the one place a fetched row's description is parsed for
    # pay, and it runs during the FETCH. A description read hours later by
    # read_descriptions.py and folded in by jd_backfilled() never passes
    # through it, so without this the backfill would set jd_seen true, publish
    # "we read this posting and it gave no figure", and be wrong about the one
    # thing it was run to find out. Measured on the captured rows below,
    # salary.py finds a stated range in about three descriptions in four that
    # state one.
    #
    # Guarded on `_from_cache` rather than on jd generally, so a row the
    # fetcher already put through plain_rows is not parsed twice - and an
    # ats-published `comp` is never overwritten, here or anywhere.
    #
    # WHERE THE ROW IS decides what a bare "$" is, here as in ats.plain_rows
    # (salary.parse's `abroad`, blind review 10, 2026-11-23): Harris's posting
    # in Ontario, its pay read from the jd cache with a bare "$", was
    # published as paying US dollars. See _abroad below.
    if comp is None and row.get("_from_cache"):
        try:
            comp = salary.parse(row.get("jd") or "", abroad=_abroad(row))
        except Exception:
            comp = None

    # A capture since 2026-10-08 keeps only the text around its pay figures, under
    # `pay_text`, plus `jd_read` for the reading itself (admin.act_capture).
    cap = row.get("jd_text") if "jd_text" in row else row.get("pay_text")
    cap = cap if isinstance(cap, str) and cap.strip() else None
    if cap and comp is None:
        try:
            comp = salary.parse(cap, abroad=_abroad(row))
        except Exception:
            # same reason as the type checks above: a malformed description
            # costs its own pay range, never the whole board
            comp = None
    # A TEASER IS NOT A READING (audit, 2026-12-24). Paylocity's list sends the
    # first ~110 characters of an ad and Zoho Recruit a line ending "...";
    # their fetchers flag the row `_jd_is_teaser` so pay is never parsed from
    # it, and this function did not look: derived() on a flagged 108-character
    # preview answered jd_seen True, which the page prints as "We read this
    # posting and it gave no figure". Paylocity's preview is empty today, so
    # its 151 rows say "not read" by luck alone. A flagged row is read only if
    # something else read it (the cache's `_jd_read`, a capture's `jd_read`).
    if row.get("_jd_is_teaser"):
        jd = None
    out = {"jd_seen": (bool(jd.strip()) if isinstance(jd, str) else bool(cap))
                      or row.get("_jd_read") is True or row.get("jd_read") is True,
           "comp": comp}
    if comp:
        out["comp_floor"] = comp.get("min")
        out["comp_period"] = comp.get("period")
    # THE EMPLOYER'S OWN PUBLISH DATE, and it is a different fact from
    # first_seen. first_seen is OUR date, the day this crawler first saw the
    # row - on 2026-08-31 every one of 4,442 postings had one inside thirteen
    # days, so a req opened in 2022 and one opened yesterday read identically.
    # ats.posted_date reads it from whichever field each board publishes and
    # returns None when a board publishes none, which is most of the web.
    #
    # ABSENT MEANS ABSENT. There is no fallback to first_seen: printing our
    # crawler's history under the employer's label would be invisible on every
    # row, and it is the same shape as reporting "no jobs" for a page we could
    # not read. The column simply stays empty, and the page says which date it
    # is showing.
    if row.get("posted"):
        out["posted"] = row["posted"]
    return out


def _abroad(row: dict) -> bool:
    """Whether the board lists this row outside the US, for what a bare "$"
    in its pay means (derived): the is_us a hand capture carries, as
    manual_row publishes it, else as main() reads a fetched row's is_us
    (ats._abroad, which plain_rows asks too)."""
    if "is_us" in row:
        return row["is_us"] is False
    return ats._abroad(row)


# --- descriptions read outside the crawl ---------------------------------

# read_descriptions.py reads the ad text for postings whose board publishes it
# only on the posting page - one extra request each, which is why the crawl
# does not do it. What the BUILD needs from each reading (that it was read,
# and the text around its pay figures) lands in data/jd_cache.json keyed by
# the posting url, and is folded in here. The ad itself goes to data/jd/
# (jd_store), which this function never reads: pay is parsed from the excerpt,
# as it has been since 2026-10-08.
#
# A FALLBACK, NEVER AN OVERRIDE. If the board handed us a description in this
# run's own fetch, that is the fresher reading and it wins; the cache only ever
# fills a silence. A cached description for a posting that has since been
# rewritten is stale by definition, and the way that staleness is bounded is
# that the posting url is the key and the reader asks again after
# jd_store.REREAD_DAYS: a rewritten posting at a new url simply has no cache
# entry, and one at the same url is re-read within a month. (Until 2026-12-24
# this said "re-read by the next rotation" while the reader skipped every
# posting already read: 15 postings rested on a reading 117 days old.)
_JD_CACHE: dict | None = None


def own_board_addresses(companies: list, orgs=()) -> dict[str, set]:
    """{company_id: the addresses that are its board or its careers page, as
    jd_store.at writes them}: where a person is sent to look (board_url, as
    computed and as `orgs`, the board's own records, publish it) and its ats
    ref where that is an address. ONE ANSWER FOR THE THREE THAT KEY AN AD OR A
    READING (read_descriptions.worklist and --fill, jd_store.plan by way of
    main(), jd_backfilled): two of them disagreeing files an ad where the
    third never looks, or gives one job's to the next."""
    out: dict[str, set] = collections.defaultdict(set)
    for c in companies:
        ref = (c.get("ats") or {}).get("ref")
        out[c.get("id")] |= {jd_store.at(board_url(c)), jd_store.at(ref if isinstance(ref, str) else "")}
    for o in orgs or ():
        if isinstance(o, dict):
            out[o.get("id")].add(jd_store.at(o.get("board_url")))
    return {cid: urls - {""} for cid, urls in out.items()}


def shared_addresses(c: dict, jobs: list) -> set:
    """The addresses among tonight's rows of one company that are no one
    posting's: more than one title stands there, or it is the board itself."""
    own = own_board_addresses([c]).get(c.get("id"), set())
    titles_at: dict = collections.defaultdict(set)
    for j in jobs:
        titles_at[j.get("url") or board_url(c)].add((j.get("title") or "").strip())
    return {u for u, titles in titles_at.items() if len(titles) > 1 or jd_store.at(u) in own}


def read_cache() -> dict:
    """data/jd_cache.json, read once ({} where it will not read)."""
    global _JD_CACHE
    if _JD_CACHE is None:
        try:
            _JD_CACHE = json.loads((DATA / "jd_cache.json").read_text())
        except (OSError, json.JSONDecodeError):
            _JD_CACHE = {}
        if not isinstance(_JD_CACHE, dict):
            _JD_CACHE = {}
    return _JD_CACHE


def jd_backfilled(row: dict, url: str, rid: str | None = None, shared: bool = False) -> dict:
    """`row`, with a cached description filled in if it has none of its own.

    An address two titles share, or that is the company's board, is stamped per
    posting (`url#rid`, read_descriptions.worklist), and that reading is this
    posting's alone. `shared` says this is such an address: a reading stamped
    under the bare address (made while one job stood there alone) then reaches
    only the postings it was made for (`ids`). It used to reach every posting
    there, so a job that opened beside another was published with the other's
    pay until it was read itself (blind review, 2026-12-24)."""
    cache = read_cache()
    jd = row.get("jd")
    if isinstance(jd, str) and jd.strip():
        return row
    hit = cache.get(f"{url}#{rid}") if rid else None
    if not hit:
        hit = cache.get(url)
        if shared and not (isinstance(hit, dict) and rid in (hit.get("ids") or ())):
            hit = None
    # THE CACHE HOLDS PAY EXCERPTS, NOT ADS (salary.pay_excerpt, 2026-10-08):
    # `read_on` says the description was read, `pay_text` is what parse() can
    # use from it - empty when it stated no pay, which is still a reading.
    if not isinstance(hit, dict) or not hit.get("read_on"):
        return row
    text = hit.get("pay_text")
    if not isinstance(text, str):
        text = salary.faithful_excerpt(hit.get("jd") or "")      # an older entry
    # A COPY. Mutating the fetcher's row would put the cached text back into
    # the object the fetch loop still holds, and the whole discipline in this
    # file is that ad text never travels further than derived().
    return {**row, "jd": text, "_from_cache": True, "_jd_read": True}


def read_off_the_ads(postings: list, docs: dict) -> int:
    """A posting whose ad is on file HAS been read: mark it, take the pay its ad
    states, and say how many rows that changed.

    `docs` is data/jd as it stands (jd_store.load_all, or plan's own). The page
    prints an ad under the job by `jd_chars` and "we could not read this
    posting" by `jd_seen`, and the two were set at different times: an ad read
    after the crawl (read_descriptions, --fill) was marked by the redraw while
    its reading waited for the next crawl. On 2026-12-24 that was 820 jobs
    showing the whole ad under a line saying it never reached us, 325 of them
    with their stated pay missing. The crawl and a redraw both end here.

    A row already read is left alone (the crawl's own reading of tonight's text
    wins), and a board's published pay is never overwritten.
    """
    text = {(cid, pid): e["text"] for cid, ads in docs.items() for e in ads.values()
            if jd_store.has_text(e) for pid in e.get("ids") or ()}
    n = 0
    for p in postings:
        if not isinstance(p, dict) or p.get("jd_seen") or not p.get(jd_store.MARK):
            continue
        ad = text.get((p.get("company_id"), p.get("id")))
        if not ad:
            continue
        # (one line, as every other reader hands it to parse; derived() is what
        # turns a reading into the board's fields)
        p.update(derived({"comp": p.get("comp"), "jd": " ".join(ad.split()), "_from_cache": True,
                          "_jd_read": True, "is_us": p.get("is_us")}))
        n += 1
    return n


def phase(families: dict) -> str:
    """What the family mix says about where a company is."""
    total = sum(families.values())
    if total < 4:
        return "too few openings to read"
    gtm = families.get("gtm", 0)
    build = families.get("engineering", 0) + families.get("product", 0) + \
        families.get("data", 0)
    absorb = families.get("cs", 0) + families.get("field", 0)
    if build > gtm * 1.5:
        return "building: hiring mostly engineers and product"
    if gtm > build * 1.5:
        return "selling: a go-to-market push"
    if absorb > gtm:
        return "absorbing: delivery and support for customers already won"
    return "mixed: building and selling at once"


# THE FAMILIES THE PHASE TURNS ON, one of each kind (phase() above): a seller's, a
# builder's, a delivery role's, and one that only adds to the total
_PHASE_POLES = ("gtm", "engineering", "cs", "other")


def hiring_phase(families: dict, cut: int) -> "str | None":
    """phase() of a company's WHOLE hiring (2026-12-08), or None where it cannot be read.

    `families` counts each opening once: the roles shown and the roles that wait to be
    read (mark_waiting). `cut` is at most how many of its roles this board drops and
    keeps no note of: a listed giant's non-sellers, a sled_only title filter's drops, a
    person's ruling out, federal roles. Their families are not known, so the phase is
    given only where it reads the same whichever family every one of them is in (each
    region of phase() is convex, so testing each family at its extreme tests every mix
    of them); otherwise None, and the site gives no phase rather than a tilted one."""
    base = phase(families)
    if cut > 0:
        for fam in _PHASE_POLES:
            f = collections.Counter(families)
            f[fam] += cut
            if phase(f) != base:
                return None
    return base




def _event_tags(source: str | None, issued: set | None = None) -> list:
    """The conference tags in a company's `source`, in order, deduped.

    Sweeps write "conference sweep: PLA 2026" and intake writes the tag
    itself; a company found at two shows carries both, separated by a
    semicolon. A tag has to contain a year, or "conference sweep" with no
    event behind it becomes an event.

    AND IT HAS TO BE A TAG THE CATALOGUE ISSUED. "research pass: HHS
    conference exhibitor research 2026-08-25" carries a year, so ten
    companies' pages said they exhibited at a research pass, and the tab
    offered it as an event nobody runs (found 2026-10-09). `issued` is the
    catalogue's vocabulary - event_tag and prior_tags - and a label outside
    it is provenance, not an event. None keeps the old reading for a caller
    with no catalogue to hand.
    """
    src = (source or "").strip()
    if not src:
        return []
    out = []
    for tag in src.split(":")[-1].split(";"):
        tag = tag.strip()
        if not tag or not any(ch.isdigit() for ch in tag) or tag in out:
            continue
        if issued is not None and tag not in issued:
            continue
        out.append(tag)
    return out


def shown_tags(c: dict, ctx: dict) -> list:
    """The company's conference tags that SHOW: issued by the catalogue
    (_event_tags) and traced to a floor on file that lists the company
    (conference_trace.traces), the event not ruled out of scope. A tag that
    does not trace is HELD: it stays in companies.json, counted and listed by
    `python3 scripts/conference_trace.py`, and shows the day a floor that lists
    the company is staged (owner, 2026-12-23). A ctx with no floors (a caller
    that never built one) shows nothing it cannot trace."""
    tags = _event_tags(c.get("source"), ctx.get("issued_tags"))
    return conference_trace.split(c, tags, ctx.get("floors") or {}, ctx.get("out_of_scope") or set())[0]


def _shown_description(c: dict, ctx: dict):
    """The record's description with its "exhibited at" list cut to the tags that show."""
    return conference_trace.shown_description(c.get("description"), c, ctx.get("floors") or {},
                                              ctx.get("out_of_scope") or set())


def issued_tags(cat: list) -> set:
    """Every tag the catalogue ever issued: current event_tag and prior_tags."""
    out = set()
    for c in cat or []:
        if c.get("event_tag"):
            out.add(c["event_tag"])
        out.update(c.get("prior_tags") or [])
    return out

NEWS_ON_BOARD = 12


def _news_store() -> dict:
    """data/news.json, or {} if the sweep has never run.

    Read once and passed down rather than re-read per company. Absent is a
    real answer: the page says "not checked yet" rather than "no news", which
    are opposite claims about a company.
    """
    p = DATA / "news.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


def newsroom_owner(c: dict) -> str | None:
    """Whose newsroom this company's website leads to, when it is not theirs.

    InitLive's website is bloomerang.com/volunteer, DaySmart Recreation's is
    daysmart.com/recreation and TSO Mobile's is zonar.com/acquisitions/
    tsomobile. The news sweep follows a site to its newsroom, so those pages
    printed Bloomerang's nonprofit blog, DaySmart's salon acquisitions and
    Zonar's press releases as the company's own (launch audit, 2026-10-09).
    A website that is a PAGE inside a site leads to that site's newsroom, and
    it is someone else's when the site's brand is the parent's on file, or
    is in none of the company's own names. A language path (/us, /en,
    /us-en) is the company's own site in a language, and a whole site of
    their own (cardyai.com for Cardinality.ai) is theirs whatever it is
    called. Returns the parent's name, or the site's domain."""
    import link_check
    u = urllib.parse.urlsplit(c.get("website") or "")
    segs = [x for x in u.path.split("/")
            if x and not re.fullmatch(r"[a-z]{2}([-_][a-z]{2})?", x, re.I)]
    if not segs or not u.hostname:
        return None
    def flat(x):
        return re.sub(r"[^a-z0-9]", "", str(x or "").lower())
    host = link_check.registrable(u.hostname)
    brand = flat(host.split(".")[0])
    if not brand:
        return None
    parent = str(c.get("parent") or "").strip()
    if parent and (brand in flat(parent) or flat(parent) in brand):
        return parent
    names = [c.get("name")] + list(c.get("also_known_as") or []) + \
        [b.get("name") for b in (c.get("brands") or []) if isinstance(b, dict)]
    if any(flat(n) and (brand in flat(n) or flat(n) in brand) for n in names):
        return None
    return host


def news_for_board(c: dict, store: dict) -> tuple[list | None, str | None, str | None]:
    """(items, state, checked_on) for one company.

    THE STATE IS NOT DERIVABLE FROM THE ITEMS, which is why it travels. An
    empty list means one of four different things: their news page listed
    nothing dated, they have no news page, their site could not be read, or
    nobody has looked yet. A page that renders all four as "no news" is
    making a claim about the company that the record does not support, and
    "no news" about a firm that raised a round last week is the kind of wrong
    a reader notices.
    """
    if c.get("news_hidden"):
        return None, "hidden", None
    rec = store.get(c.get("id"))
    if not isinstance(rec, dict):
        return None, None, None
    # SOMEONE ELSE'S NEWSROOM is not shown as theirs; the page says whose it is
    if newsroom_owner(c):
        return None, "hosts_news", rec.get("checked_on")
    # THE LABEL IS RE-READ FROM THE HEADLINE HERE, not taken as stored. The
    # sweep stamps a kind when it first reads an item, so a rule fixed later
    # never reached the 13,292 items already on file - which is how "5 Signs
    # Your Fleet Needs an Upgrade" stayed a CONTRACT on a real company's page
    # (launch audit). Same reason pay is parsed at build time.
    names = [c.get("name")] + list(c.get("also_known_as") or [])
    # ONLY THE COMPANY'S OWN SITE, CHECKED AGAINST THE WEBSITE ON FILE NOW.
    # The sweep takes items off the site it was given, and nothing looked
    # again when that site was corrected: Code Four's eight codefour.com items
    # stayed on its page after its website became codefour.us, and every
    # website fix on 2026-12-23 (60 items at 6 companies) had to strip the old
    # site's items by hand. A renamed company's old domain is still its own
    # when it is listed in former_websites, each entry with the redirect that
    # proves it (Just Appraised's justappraised.com now lands on alltus.com).
    sites = [c.get("website")] + [w.get("url") for w in (c.get("former_websites") or [])
                                  if isinstance(w, dict)]
    raw = [i for i in (rec.get("items") or []) if isinstance(i, dict)]
    own = [i for i in raw if any(news.own_domain(i.get("url") or "", s) for s in sites if s)]
    items = [{**i, **dict(zip(("kind", "kind_rule"),
                               news.kind(i.get("headline") or "", names)))}
             for i in own]
    items.sort(key=lambda i: i.get("date") or "", reverse=True)
    if raw and not own:
        # every item came off a site that is not theirs, so nobody has read
        # the site on file yet: the page says "not checked yet", not "none"
        return None, None, None
    # THE DATE THE PAGE PRINTS AS "read" IS THE LAST DAY THEIR SITE ANSWERED
    # (news.merge_items' read_on), not the day we last asked: checked_on is
    # stamped on every sweep, so 73 companies whose site had stopped answering
    # printed "25 items ... read <today>" (engines audit, 2026-12-24). A record
    # from before read_on existed has only checked_on, which was a read unless
    # its state says the site did not answer; then no date is claimed.
    read = rec.get("read_on") or (rec.get("checked_on") if rec.get("state") != "unread" else None)
    return (items[:NEWS_ON_BOARD] or None), rec.get("state"), read


def profile_for_board(c: dict) -> dict | None:
    """The public shape of a company's write-up, or None.

    Only the NEW shape travels - `paragraphs` - because the two legacy
    `profile` rows are a reviewer's working notes and would read as the
    company's own account of itself. The pages print the text alone (owner,
    2026-09-28); provenance stays in companies.json for the agent door, and
    a write-up the owner wrote by hand travels with hand_written so the page
    can say whose words they are.
    """
    pr = c.get("profile")
    if not isinstance(pr, dict) or not isinstance(pr.get("paragraphs"), list) \
            or not pr["paragraphs"] or c.get("profile_hidden"):
        return None
    prov = [x for x in (pr.get("provenance") or []) if isinstance(x, dict)]
    per_para: list[list[str]] = [[] for _ in pr["paragraphs"]]
    for x in prov:
        i, u = x.get("p"), x.get("url")
        if isinstance(i, int) and 0 <= i < len(per_para) and u and u not in per_para[i]:
            per_para[i].append(u)
    by = str(pr.get("by") or "")
    return {
        "paragraphs": [str(s) for s in pr["paragraphs"]],
        "quote": pr.get("quote") if isinstance(pr.get("quote"), dict) else None,
        "sources": [{"url": s.get("url"), "fetched_on": s.get("fetched_on")}
                    for s in (pr.get("sources") or []) if isinstance(s, dict) and s.get("url")],
        "paragraph_sources": per_para,
        "written_on": pr.get("written_on"),
        "by_kind": "company" if by.startswith("claim:") else "site",
        # the owner's own words (page belt, 2026-09-28): the page says
        # "written by SLED JOBS". Only when true, so nothing else changes.
        **({"hand_written": True} if pr.get("hand_written") else {}),
    }

def manual_row(mp: dict) -> dict:
    """A hand-captured posting in the board's row shape, keyed the way a
    fetched row is keyed so "one id, one row" can hold across both sources.
    EVERY text key is dropped: `jd`, the extension's `jd_text` (up to 20,000
    characters of somebody else's job-ad copy, on rows captured before
    2026-10-08) and `pay_text` (the pay excerpt kept since), plus the
    `jd_read` marker; derived() has already taken the two facts worth keeping
    off them."""
    row = {**mp, "source": "manual", **derived(mp)}
    # ...and the re-check's own record (`check`: who looked, the evidence, the quote) and
    # its date, manual.json's bookkeeping for the build's hold, not a fact of the role
    for k in ("jd", "jd_text", "pay_text", "jd_read", "check", "checked_on"):
        row.pop(k, None)
    row["title"] = ats.plain(mp.get("title") or "")
    row["opening_id"] = opening_id(mp["company_id"], row["title"])
    row["id"] = posting_id(mp["company_id"], row["title"],
                           mp.get("url"), mp.get("location") or "")
    # THE DAY A PERSON FOUND IT (2026-12-08), which the role page prints as "found by hand
    # on <date>". first_seen is the night it first shows on the board, as for any row
    # (date_captures, carry_first_seen), so the alerts mail it once.
    if mp.get("first_seen"):
        row["found_on"] = mp["first_seen"]
    return row


def dedupe_ids(postings: list[dict]) -> tuple[list[dict], int]:
    """The final list, first row per id kept. Returns (rows, dropped)."""
    seen: set = set()
    out = []
    for p in postings:
        if p.get("id") in seen:
            continue
        seen.add(p.get("id"))
        out.append(p)
    return out, len(postings) - len(out)


def count_openings(postings: list[dict], orgs: list[dict]) -> dict[str, list[dict]]:
    """Group rows into openings, stamp the spread on each row, count the orgs.

    Runs once, after dedup and the manual merge, over the final posting list -
    which is the only place all three sources are present at the same time.

    Returns opening_id -> its rows, so the caller can build totals from the
    same grouping the per-company numbers came from and the two cannot drift.
    """
    groups: dict[str, list[dict]] = collections.defaultdict(list)
    for p in postings:
        groups[p["opening_id"]].append(p)

    for rows in groups.values():
        # How widely this one opening is advertised. The site renders it as
        # "also in 92 other locations" next to a row, so a reader can see that
        # the Tucson requisition is one of 93 and not miss the other 92.
        # Both numbers, because a board that states no location at all gives
        # rows a spread with zero distinct locations in it.
        locations = len({(p.get("location") or "").strip() for p in rows
                         if (p.get("location") or "").strip()})
        for p in rows:
            p["opening_postings"] = len(rows)
            p["opening_locations"] = locations

    per_org: dict[str, dict] = {}
    for rows in groups.values():
        e = per_org.setdefault(rows[0]["company_id"],
                               {"open": 0, "postings": 0, "quota": 0,
                                "quota_postings": 0,
                                "families": collections.Counter()})
        e["open"] += 1
        e["postings"] += len(rows)
        # family and quota are read off the title, and an opening is one title,
        # so every row of a group agrees and the first row speaks for all.
        e["families"][rows[0].get("family") or "other"] += 1
        if rows[0].get("quota_carrying"):
            e["quota"] += 1
            e["quota_postings"] += len(rows)

    for o in orgs:
        e = per_org.get(o["id"])
        if e is None:                 # a company with nothing open right now
            continue
        o["open_roles"] = e["open"]
        o["open_postings"] = e["postings"]
        o["quota_roles"] = e["quota"]
        o["quota_postings"] = e["quota_postings"]
        o["families"] = dict(e["families"])
        # (the phase is not set here: it reads the company's whole hiring, the roles that
        # wait to be read too, so mark_waiting sets it once the notes are known; 2026-12-08)
    return groups


# The same markers admin.py uses to tell a refusal from a reading. Kept in
# step deliberately: if these two ever disagree, the queue and the public card
# describe the same company differently.
# "blocked at" is a prefix covering both note shapes discover_ats writes -
# see BLOCKED_MARKERS in admin.py for the twenty-record misfiling the
# full-literal version caused. Kept in sync with that tuple by selftest.
_BLOCKED_MARKERS = ("blocked at", "could not fetch", "gave up after")
_DISCOVERY_LOG: dict | None = None


def _read_discovery_log() -> dict:
    """data/discovery_log.json, or {} when it is absent or unreadable."""
    path = DATA / "discovery_log.json"
    try:
        return json.loads(path.read_text()) if path.exists() else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _probe_state(cid: str, log: dict | None = None) -> str | None:
    """"blocked", "none-found", or None when nobody has looked yet.

    `log` is the run's discovery log (see run_context). Called without one,
    the file is read once and kept in _DISCOVERY_LOG.
    """
    global _DISCOVERY_LOG
    if log is None:
        if _DISCOVERY_LOG is None:
            _DISCOVERY_LOG = _read_discovery_log()
        log = _DISCOVERY_LOG
    entry = log.get(cid)
    if not entry:
        return None
    note = entry.get("note") or ""
    return ("blocked" if entry.get("retry_soon")
            or any(m in note for m in _BLOCKED_MARKERS) else "none-found")


def load_claims() -> dict:
    """Confirmed claims by company id. Absent file means nobody has claimed
    anything yet, which is a state, not a failure."""
    p = DATA / "claims.json"
    if not p.exists():
        return {}
    try:
        d = json.loads(p.read_text())
    except (json.JSONDecodeError, OSError):
        return {}
    return d if isinstance(d, dict) else {}


def load_conference_facts() -> dict:
    """data/conference_facts.json as the board ships it: each conference's
    costs, links, deadlines and audience with their source pages, the edition
    and the day it was read. The quotes stay in the data file, for anybody who
    argues with a figure; the page links the source instead."""
    path = DATA / "conference_facts.json"
    if not path.exists():
        return {}
    out = {}
    for tag, f in json.loads(path.read_text()).items():
        aud = f.get("audience") or None
        out[tag] = {
            "edition": f.get("edition"), "read_on": f.get("read_on"),
            "costs": [{k: c.get(k) for k in ("what", "amount", "source")} for c in f.get("costs") or []],
            "links": [{k: x.get(k) for k in ("kind", "url")} for x in f.get("links") or []],
            "deadlines": [{k: d.get(k) for k in ("what", "date", "source")} for d in f.get("deadlines") or []],
            "audience": ({k: v for k, v in aud.items() if k != "quote"} if aud else None),
        }
    return out


def conference_rows(cat: list, orgs: list, companies: list, floors: dict | None = None) -> list:
    """The Conferences tab's rows, derived from the catalogue and the map.

    LIFTED OUT OF main() SO THERE IS STILL ONLY ONE WRITER. These rows depend
    on nothing that has to be fetched - the catalogue file, the companies'
    own source tags, and open-role counts already computed for `orgs` - so a
    conference date or a new floor can reach the site without re-crawling a
    few hundred third-party job boards to redraw a tab. CLAUDE.md records
    four such rebuilds run in one day for metadata-only edits.

    scripts/refresh_conference_rows.py calls this against an existing
    board.json; main() calls it during a real build. Copying the body into
    the refresher instead would have made a second writer of the same rows,
    which is the bug just fixed in the calendar feed.
    """
    conf_rows = []
    facts = load_conference_facts()
    if cat:
        issued = issued_tags(cat)
        # A COMPANY COUNTS AT A CONFERENCE ONLY WHERE ITS TAG TRACES to a floor
        # on file (owner, 2026-12-23), the rule shown_tags gives its page, so the
        # tab's count and the company's box cannot disagree. `floors` None reads
        # the floors on file.
        floors = conference_trace.floors_on_file() if floors is None else floors
        oos = conference_trace.out_of_scope(cat)
        open_by_co = {o["id"]: o.get("open_roles", 0) for o in orgs}
        by_tag = collections.defaultdict(list)
        for c in companies:
            src = (c.get("source") or "").strip()
            if not src:
                continue
            # sweeps write "conference sweep: PLA 2026"; intake writes the tag
            #
            # A COMPANY FOUND AT TWO SHOWS BELONGS TO BOTH. This split on the
            # last colon and stopped, so a record tagged "IACP 2026; NSA 2026"
            # was filed under that whole string as if it were one event's
            # name, and counted for NEITHER. 110 companies - Axon, Skydio,
            # SoundThinking among them - were missing from every conference
            # they exhibited at, and the Conferences tab understated itself
            # by that much while looking precise.
            for tag in _event_tags(src, issued):
                if conference_trace.held_why(c, tag, floors, oos):
                    continue                    # held until a floor on file lists it
                by_tag[tag].append(c["id"])
        for row in cat:
            tag = (row.get("event_tag") or "").strip()
            if not tag:
                continue
            # An event ruled out of scope stays in the catalogue file so a
            # later sweep does not rediscover it and propose it back, but it
            # is not a govcon event and does not belong in a govcon
            # catalogue. The companies found there are a separate question
            # and keep their place: where a company was found is not what a
            # company sells.
            if row.get("sled") is False:
                continue
            ids = sorted(set(by_tag.get(tag, [])))
            hiring = [i for i in ids if open_by_co.get(i, 0) > 0]
            conf_rows.append({
                "tag": tag,
                # ENTITIES DECODED ONCE, HERE. Two catalogue names were
                # scraped with their HTML entities intact - "KLC Conference
                # &amp; Expo" and a symposium title carrying "&nbsp;" - so
                # every renderer escaped them a second time and a reader saw
                # the literal "&amp;". Decoding at the render boundary would
                # mean un-escaping data on its way onto a page, which is the
                # wrong direction; the name is wrong in the record and this is
                # where the record is built.
                "name": html.unescape(row.get("conference") or tag),
                # THE EDITIONS IT ROLLED FROM. A company tagged at DISTRIBUTECH
                # 2026 keeps that tag after the row moves to 2027; the company
                # page's Conferences box reads this to call it a past edition
                # rather than a booking for next year (owner, 2026-10-28).
                "prior_tags": list(row.get("prior_tags") or []),
                # THE EDITION ITS FLOOR WAS READ AT, when the row carries no
                # dates because the next edition is unannounced (2026-10-28):
                # without it the box filed Maryland Municipal League's June
                # exhibitors under "Date not announced".
                "held_dates": row.get("held_dates") if not row.get("dates") else None,
                "block": row.get("block"),
                "department": row.get("department"),
                # THE SECTOR ITS BUYERS SIT IN, off the map supplier_categories
                # files suppliers by, so a sector's page lists its conferences
                # (owner, 2026-10-27). None where the map has no entry, said
                # rather than guessed.
                "sector": (CONF_SECTORS.get((row.get("block"), row.get("department"))) or (None,))[0],
                # WHAT A SELLER NEEDS TO GET ON THE FLOOR (owner, 2026-10-27):
                # costs, exhibitor links, deadlines, who attends, each read
                # off the organiser's page by conference_facts.py's door.
                # None where nobody has read it yet.
                "facts": facts.get(tag),
                "flagship": bool(row.get("flagship")),
                "swept": bool(row.get("swept")),
                "url": row.get("url") or None,
                # THE DOOR, CARRIED THROUGH. 61 rows in the catalogue hold an
                # exhibitor_url and not one of them reached a reader, because
                # this shape never carried the field. The conferences tab and
                # the /e/ pages both say "we have not read this floor yet -
                # that is a fact about us" and then offer nothing to do about
                # it; the organiser's own list is the one useful thing we can
                # hand somebody standing on an unmined row.
                "exhibitor_url": row.get("exhibitor_url") or None,
                "dates": row.get("dates") or None,
                # WHY the dates are missing, carried through to the page. The
                # catalogue is careful about this - "unannounced" means the
                # organiser has not published the next edition, "unreachable"
                # means their site would not answer us - and a blank on the
                # board flattened the two into "we did not bother". Absence of
                # evidence has to arrive as absence of evidence.
                "dates_confidence": row.get("dates_confidence") or None,
                "city": row.get("city") or None,
                # THE STATE WE ALREADY KNEW. 18 conferences carried no city and
                # read on the board as events happening nowhere - but 13 of
                # them were promoted out of the chapter registry and have
                # carried their state in state_event.geo the whole time. A
                # state association's conference is in that state; not knowing
                # the hotel is not the same as not knowing the place.
                #
                # Kept in its own field rather than written into `city`. "North
                # Carolina" is not a city, and a distance filter that treated
                # it as one would put the event at the middle of the state and
                # call that a venue.
                "state": (row.get("state_event") or {}).get("geo") or None,
                "approx_count": row.get("approx_count") or None,
                "companies": len(ids),
                "hiring": len(hiring),
                "open_roles": sum(open_by_co.get(i, 0) for i in ids),
            })
        # By DEPARTMENT, then name. Sorting by how many companies we happen to
        # have found makes this a report on our own sweeping progress; a
        # catalogue is ordered so somebody can find the event they came for.
        conf_rows.sort(key=lambda r: ((r.get("department") or "zz").lower(),
                                      r["name"].lower()))

    return conf_rows


# --- what a board.json organization is made of ----------------------------
#
# LIFTED OUT OF main() SO A REDRAW HAS NO SECOND COPY. Every organization used
# to be a dict literal inside main()'s fetch loop, so the only way to change a
# description on the site was to re-crawl ~2,000 job boards. main() and
# scripts/quick_rebuild.py both build every organization through org_record()
# below; the only thing they hand it differently is `crawl`.

# THE FIELDS ONLY A CRAWL CAN WRITE. Everything else on an organization
# is derived from companies.json and the side files next to it; these come
# off the fetch itself (what the board answered, what the filters dropped,
# whether the roles came from storage, what the page reader read). A redraw
# carries them from the last crawl's board rather than inventing them.
CRAWL_FIELDS = ("unreadable", "roles_from_storage", "enumerable",
                "offtopic_dropped", "federal_dropped", "scan_lead",
                "page_read", "on_giants_board", "read_failed",
                "unreadable_since", "unreadable_since_at_least", "carried_from")

# A company nobody has crawled yet. Every crawl-owned field is None - not the
# False or the count a read would have produced - because nothing was read.
# Every reader of `enumerable` tests `is not False`, so None reads as "no
# claim either way", which is the truth.
NO_CRAWL = dict.fromkeys(CRAWL_FIELDS)


def read_failed(fetch_err, from_storage: bool) -> str | None:
    """The wire error of a read that failed at a company shown with stored
    roles, or None. A board whose failed read shows nothing is already on the
    record as `unreadable`; a careers page that stopped reading is
    page_went_dark()'s, and the two share the `read_failed` key.
    A board that ANSWERED with an empty list and has a role on file is not a
    failed read (seven companies show stored roles every night that way)."""
    return str(fetch_err)[:60] if (from_storage and fetch_err) else None


# THE LAST WHOLE READ OF A BOARD THAT READS IN PART (the owner, 2026-12-30: "keep the
# last full read for Gainwell"). Gainwell's SuccessFactors list states its total, and on
# 2026-12-22, 12-28 and 12-30 its pages carried fewer rows than that, so the walk refused
# the read (ats.successfactors_walk: "read in part, so not read") and one stored role
# stood in for 316 to 333 postings. 12-22 passed the site gate (before its unread leg of
# 12-24); on 12-28 and 12-30 the gate (build_site.sanity_check) stopped the night's
# deploy and its digests. So for a company in CARRY_BOARDS the crawl keeps the rows of
# the last night its board read WHOLE (data/whole_reads.json: title, place, address and
# the employer's posted date, as the fetcher gave them), and on a night its read FAILS it
# shows those rows
# in place of the stored role, for at most CARRY_DAYS days after that read:
#  - ONLY A READ WITH NO ERROR IS KEPT. An empty answer is kept as no rows, so a board
#    that closed every role carries nothing on a failure after it.
#  - A CARRIED NIGHT NEVER RENEWS THE READ. The date kept is the read's, so a board that
#    goes on failing falls back, after CARRY_DAYS days, to its stored role and the gate.
#  - THE ROWS GO THROUGH EVERY RULE TONIGHT'S ROWS DO (titles, rulings, families, scope),
#    as a stored role does. Their ids are the ones that read gave (posting_id hashes the
#    title, the address and the place), so saved roles hold and history_first_seen dates
#    each one: a carried posting is never mailed as new.
#  - THE ORGANIZATION SAYS SO: `carried_from`, the night of that read, beside
#    `read_failed`, which stays (the read did fail: the watchdog counts it, and the
#    gate's unread leg counts what is still missing against the week's best). Each
#    role's page says it is from that night's read. (The desk's unread-board queue keys
#    on `unreadable`, which a carry clears as a stored role does, so the desk does not
#    list a carried board.)
#  - ONLY THE COMPANIES NAMED HERE: the owner chose it for Gainwell.
CARRY_BOARDS = frozenset({"gainwell-technologies"})
CARRY_DAYS = 2
# in DATA as it stands when a function here is CALLED (the suite's sandbox moves it; a
# path bound at import would read and write the real file from inside the sandbox)
WHOLE_READS = "whole_reads.json"
_WHOLE_READS_NOTE = (
    "Written by scripts/build_board.py, never by hand: the rows of the last night each "
    "board in build_board.CARRY_BOARDS read whole (title, place, address and the "
    "employer's posted date, as its fetcher gave them), shown in place of a read that fails for at most "
    "build_board.CARRY_DAYS days after `read_on` (the owner, 2026-12-30: \"keep the last "
    "full read for Gainwell\").")


def whole_read_rows(jobs) -> list[dict]:
    """The rows a whole read is kept as: title, place and address exactly as the fetcher
    gave them (posting_id hashes those three, so a carried row keeps its id), and the
    employer's own posted date where the row has one (a SuccessFactors row always says
    it, and derived() takes it only from the row: a carried night without it would drop
    "employer posted" from every role). Sorted so the file changes only where the board
    did. A row with no title or address is no posting and is not kept. These are the
    SuccessFactors row's fields; a company added to CARRY_BOARDS on another vendor needs
    its rows' fields checked against derived() first (pay, the ad)."""
    out = []
    for j in jobs or ():
        if not isinstance(j, dict):
            continue
        t, u = j.get("title"), j.get("url")
        if isinstance(t, str) and t.strip() and isinstance(u, str) and u.strip():
            r = {"title": t, "location": str(j.get("location") or ""), "url": u}
            if isinstance(j.get("posted"), str) and j["posted"]:
                r["posted"] = j["posted"]
            out.append(r)
    return sorted(out, key=lambda r: (r["url"], r["title"], r["location"]))


def load_whole_reads(path: pathlib.Path | None = None) -> dict:
    """{company id: {"read_on": day, "rows": [...]}} off data/whole_reads.json. {} for no
    file, or one that will not read: a carry is a stand-in, and a file that will not read
    carries nothing (the next whole read writes it anew)."""
    path = DATA / WHOLE_READS if path is None else path
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    boards = doc.get("boards") if isinstance(doc, dict) else None
    return {k: v for k, v in boards.items() if isinstance(v, dict)} if isinstance(boards, dict) else {}


def note_whole_read(reads: dict, cid: str, fetch_err, jobs, today: str) -> bool:
    """Keep tonight's read of a CARRY_BOARDS company when its board answered with no
    error (a read with an error is never kept: see CARRY_BOARDS). True where it changed."""
    if cid not in CARRY_BOARDS or fetch_err:
        return False
    entry = {"read_on": today, "rows": whole_read_rows(jobs)}
    if reads.get(cid) == entry:
        return False
    reads[cid] = entry
    return True


def carried_read(reads: dict, cid: str, fetch_err, today: str) -> tuple[list, str | None]:
    """(rows, the night they were read) of the last whole read, standing in for tonight's
    FAILED read of a CARRY_BOARDS company, or ([], None): no failure, no whole read on
    file, none with a row, or one read more than CARRY_DAYS days before `today`."""
    if cid not in CARRY_BOARDS or not fetch_err:
        return [], None
    e = reads.get(cid)
    if not isinstance(e, dict) or not isinstance(e.get("rows"), list):
        return [], None
    on = str(e.get("read_on") or "")
    try:
        age = (dt.date.fromisoformat(today) - dt.date.fromisoformat(on)).days
    except ValueError:
        return [], None
    if not 0 <= age <= CARRY_DAYS:
        return [], None
    rows = [dict(r) for r in e["rows"] if isinstance(r, dict)
            and isinstance(r.get("title"), str) and r["title"].strip()
            and isinstance(r.get("url"), str) and r["url"].strip()]
    return (rows, on) if rows else ([], None)


def write_whole_reads(reads: dict, path: pathlib.Path | None = None) -> bool:
    """data/whole_reads.json, rewritten only where it changed. True where it was."""
    path = DATA / WHOLE_READS if path is None else path
    text = json.dumps({"_comment": _WHOLE_READS_NOTE,
                       "boards": {k: reads[k] for k in sorted(reads)}}, indent=1) + "\n"
    try:
        if path.read_text() == text:
            return False
    except OSError:
        pass
    path.write_text(text)
    return True


def page_went_dark(c: dict, fetch_err, shown: bool, listed: int,
                   was: dict | None, prev_night: str | None) -> str | None:
    """What to keep as `read_failed` for a CAREERS PAGE (type html) that
    listed postings on last night's board and reads nothing tonight, or None.

    WHY (blind review, 2026-12-24). A careers page that fails, or reads empty,
    is never marked unreadable: it becomes `enumerable` False, the state of
    the careers pages our reader cannot list (607 of the 881 on the 12-23
    board), and that is right for a page that never listed anything. But the
    same state swallowed a page that DID list postings the night before. On
    the eight nightly boards of 2026-12-16
    to 12-23, eleven times a careers page went from listed postings to none
    (40 postings): MSAB three times ("page too small - likely JS-rendered",
    its two roles back the next night each time), WPS Parking twice (a
    network error on its robots.txt), Optibus once (an empty read, back the
    next night), VirTra's nine roles from 12-21 behind an HTTP 403 that still
    stands. Nothing recorded a failed read for any of them: the site gate's
    lost-to-unread-boards leg did not count them and the run log named none.
    Asking again does not cure these (second_asks re-asks an EMPTY answer,
    and a small or script-drawn page answers the same minutes later; an error
    is an answer and is never asked twice), so the night is kept as a read
    that failed and never as a company with no openings.

    `listed`: the postings the page itself listed on last night's board
    (listed_last_night). `shown`: something stands in tonight (rows from the
    render pre-pass, the page reader or a stored role; the page reader's
    "none posted"; a shared board) - then nothing went dark.
      - the night it stops: the wire error, or "listed N posting(s) on
        <night>, none tonight" for an answer that was empty twice;
      - the nights after, only while the read still ERRORS and last night's
        board carried the mark (VirTra's 403): a page that answers and lists
        nothing we can read is the page-only pile again, with no mark.
    The mark is a read that failed (the gate and unreadable_since read it);
    the page itself keeps saying its roles cannot be read automatically, and
    the public copy never carries the error (build_site.sanitize)."""
    if (c.get("ats") or {}).get("type") != "html" or shown:
        return None
    if listed:
        return (str(fetch_err)[:60] if fetch_err else
                f"listed {listed} posting(s) on {prev_night or 'the last board'}, none tonight")
    if fetch_err and was and was.get("read_failed"):
        return str(fetch_err)[:60]
    return None


def unreadable_since(failed, was: dict | None, prev_night: str | None, today: str) -> str | None:
    """The first night in a row this company's board would not read, or None
    when tonight's read did not fail (`failed`: tonight's `unreadable` or
    `read_failed`). `was` is the company on last night's board.

    WHY IT IS KEPT (2026-12-24). Every iCIMS board (12) and every Jibe board
    (7) failed every night from 2026-12-18: 186 postings on the 12-17 board
    (Granicus 48, Ellucian 74), none since. Each night's board said only
    "could not read on this run", the same words a one-night blip gets, so
    six nights of a whole vendor down read as nothing and the 12-19 rescope
    took those 186 into the gate's baseline unnamed. The watchdog counts
    this by board type (watchdog.vendor_outage_faults) and the page says
    since when.

    Carried from last night's board while the read keeps failing, cleared by
    a read that works. A board already failing on the last board written
    before this field existed is dated that board's night, which is only the
    latest night it can have started: since_at_least() says so beside it."""
    if not failed:
        return None
    if was and (was.get("unreadable") or was.get("read_failed")):
        return was.get("unreadable_since") or prev_night or today
    return today


def since_at_least(failed, was: dict | None) -> bool:
    """Whether unreadable_since() is a FLOOR for this company: the board was
    already failing on a board that did not say since when, so the night
    kept is the latest it can have started and not the night it did.

    WHY (blind review, 2026-12-24). The first crawl to keep the field finds
    last night's board with failures and no dates. Dated from that board,
    every outage already running reads as one night old: on the 12-23 board
    all 12 iCIMS and all 7 Jibe boards, dark since 12-18, and Gusto's 7, dark
    since 12-16 or before, would each have been published as "has not been
    read since 23 December", a week late, and counted by the watchdog as
    outages in their second night. The true nights are in git, not in
    anything the crawl can read (a run checks out one commit), so the date is
    kept with this beside it and worded "since at least" wherever it is said
    (index.html unreadSince, build_site.unread_since,
    watchdog.vendor_outage_faults, which says it as a note). Carried with the
    date while the read keeps failing; gone with it on a read that works."""
    if not failed or not was or not (was.get("unreadable") or was.get("read_failed")):
        return False
    return bool(was.get("unreadable_since_at_least")) or not was.get("unreadable_since")


def listed_last_night(prev_board: dict) -> dict:
    """{company id: postings} for the companies whose BOARD listed a posting
    on the last board: a row a fetcher read (source "ats"), not a hand
    capture, an HQ job, a role the page reader read off a careers page (its
    plain read is empty every night) or a stored role standing in for a board
    that will not list. An empty answer from one of these tonight is asked
    again (second_asks), and a careers page among them that reads nothing is
    kept as a read that failed (page_went_dark)."""
    stored = {o.get("id") for o in prev_board.get("organizations") or []
              if o.get("roles_from_storage")}
    out: dict = {}
    for p in prev_board.get("postings") or []:
        cid = p.get("company_id")
        if p.get("source") == "ats" and not p.get("read_by") and cid is not None and cid not in stored:
            out[cid] = out.get(cid, 0) + 1
    return out


# a robots.txt 5xx as read_board keeps it: robots.verdict's whole sentence,
# "robots.txt on <host> answered HTTP 504; kept out until it answers", never
# a cut of it (read_board's kept(): the host is read out of this)
_ROBOTS_5XX = re.compile(r"robots\.txt on (\S+) answered HTTP 5\d\d")


def second_asks(fetched: list, had: set, owns, ask, each=map, forget=None) -> dict:
    """Ask two kinds of board once more, at the END of the fetch pass, and
    put the second answer in `fetched` (in place). Returns what happened,
    for second_ask_lines().

    1. A BOARD THAT LISTED POSTINGS LAST NIGHT AND ANSWERS WITH AN EMPTY LIST
    (2026-12-24). An empty 200 is a company with no openings, published the
    same night with no "could not read" note, and one bad answer is enough:
    Branching Minds' Workable board answered empty on 2026-12-23 with its
    Account Executive role open every night from 11-21 and again on 12-24
    ("Yes -> None found", off the board and out of search for a day). The
    zero is published only if the second answer is empty too. A second answer
    that is an error is kept as the error: we asked twice and could not
    confirm a zero, and a board that will not read is never a company with no
    jobs.
    THIS CURES A BOARD'S FEED, NOT A CAREERS PAGE. A page (type html) that
    read empty is asked again like any other, but a small or script-drawn
    page answers the same minutes later (Optibus, 12-22), and one that
    ERRORED is not asked here at all: an error is an answer (MSAB's "page too
    small" on 12-17, 12-20 and 12-23). Those nights are kept as a read that
    failed instead (page_went_dark), never asked a third time.

    2. A BOARD KEPT OUT BY A robots.txt THAT ANSWERED 5xx. A 5xx is not a
    retry (read_board) and is held for an hour (robots.TTL_SERVER), which is
    the rest of the pass: one 504 on www.comeet.co took seven companies out
    on 2026-12-23. The host's held answer is forgotten once (robots.ask_again)
    and its boards are read again; a 4xx or a Disallow stays final.

    `ask` is read_board, so the second ask queues at the same host gates and
    honours robots.txt exactly as the first did. One more request per board,
    never a loop."""
    if forget is None:
        import robots                      # noqa: E402 - the crawler's own robots.txt cache
        forget = robots.ask_again
    empties, walled, hosts = set(), set(), set()
    for i, (c, jobs, err, _enum, _may) in enumerate(fetched):
        kind, ref = (c.get("ats") or {}).get("type"), (c.get("ats") or {}).get("ref")
        if kind in (None, "unknown") or ref is None or c["id"] in owns:
            continue
        m = _ROBOTS_5XX.search(err or "")
        if m:
            walled.add(i)
            hosts.add(m.group(1).rstrip(";,."))
        elif not jobs and not err and c["id"] in had:
            empties.add(i)
    out = {"empties": len(empties), "answered": [], "failed": [], "still_empty": [],
           "hosts": sorted(hosts), "walled": len(walled), "walled_read": []}
    for host in sorted(hosts):
        forget(host)
    again = sorted(empties | walled)
    for i, res in zip(again, list(each(lambda i: ask(fetched[i][0]), again))):
        c, jobs, err = res[0], res[1], res[2]
        name = c.get("name") or c["id"]
        if i in empties and not jobs and not err:
            out["still_empty"].append(name)
            continue
        fetched[i] = res
        if i in empties:
            out["answered" if jobs else "failed"].append(name)
        elif not err:
            out["walled_read"].append(name)
    return out


def second_ask_lines(got: dict) -> list[str]:
    """The run summary's lines for second_asks(), or [] when nothing was asked."""
    def some(names):
        return ", ".join(sorted(names)[:8]) + (f" +{len(names) - 8} more" if len(names) > 8 else "")
    lines = []
    if got["empties"]:
        lines.append(f"  {got['empties']} board(s) that listed postings last night answered with an "
                     f"empty list and were asked once more: {len(got['answered'])} listed postings "
                     f"the second time, {len(got['failed'])} failed (kept as could-not-read, not "
                     f"published as a zero), {len(got['still_empty'])} still empty (a board's feed is "
                     f"published as no openings; a careers page is kept as a read that failed)")
        for label, key in (("listed the second time", "answered"), ("failed the second time", "failed"),
                           ("empty twice", "still_empty")):
            if got[key]:
                lines.append(f"     {label}: {some(got[key])}")
    if got["walled"]:
        lines.append(f"  {got['walled']} board(s) were kept out by a robots.txt that answered 5xx "
                     f"({', '.join(got['hosts'])}); asked once more at the end of the pass, "
                     f"{len(got['walled_read'])} read"
                     + (f": {some(got['walled_read'])}" if got["walled_read"] else ""))
    return lines


def load_manual() -> dict | None:
    """data/manual.json, or None when nothing has ever been captured."""
    p = DATA / "manual.json"
    return json.loads(p.read_text()) if p.exists() else None


def board_owners(companies: list) -> tuple[dict, set]:
    """(owns, unowned): who holds each board two or more companies point at.

    `owns` maps a company id to the id of the board's owner; `unowned` holds
    the owners the slug does not name.
    """
    # Two companies pointing at ONE board is not two boards. It happens after an
    # acquisition: both the product and its acquirer end up with the parent's
    # careers URL, and the same postings get counted under both names. Twenty
    # refs were shared this way, double-counting 112 of 704 quota-carrying
    # roles - a 16% inflation of the single number this board exists to report.
    #
    # The board belongs to whoever the slug names. Everyone else sharing it is
    # marked and contributes nothing, rather than silently doubling the total.
    shared: dict[tuple, list] = collections.defaultdict(list)
    sites = board_proposals.eightfold_sites(companies)
    for c in companies:
        kind = (c.get("ats") or {}).get("type")
        ref = (c.get("ats") or {}).get("ref")
        if kind in (None, "unknown") or ref is None:
            continue
        # by the door's own LOOSE key: one board under two spellings is one
        # board (Aladtec and TCP Software both read tcpsoftware.com/careers,
        # one with www.; a Comeet board is one uid in either of its forms) -
        # and a careers page on file that IS an Eightfold career site on file
        # is that board (board_proposals.share_key: UKG Telestaff on UKG's
        # careers page keeps following UKG once UKG reads its Eightfold board)
        shared[board_proposals.share_key(kind, ref, sites)].append(c)

    owns: dict[str, str] = {}          # company id -> id of the board's owner
    unowned: set[str] = set()          # holders the slug does not name
    for _key, group in shared.items():
        if len(group) < 2:
            continue
        ref = group[0]["ats"]["ref"]
        slug = ref if isinstance(ref, str) else " ".join(str(x) for x in ref)
        norm = lambda t: re.sub(r"[^a-z0-9]", "", (t or "").lower())
        ns = norm(slug)

        def closeness(c):
            """How much of this company's name the slug accounts for.

            Taking the first name that merely CONTAINS the slug gave the Xplor
            board to "PerfectMind (Xplor Recreation)" over "Xplor Recreation",
            which is the company the slug is actually named after. The slug
            covering more of the name is the better claim.
            """
            n = norm(c["name"])
            if not n or not ns:
                return 0.0
            if n in ns or ns in n:
                return len(ns) / max(len(n), len(ns))
            return 0.0

        holder = max(group, key=closeness)
        unverified = closeness(holder) == 0
        if unverified:
            # Nobody is named by the slug. Three Catalis brands share
            # catalisgov.com and none of them IS Catalis, so whoever holds it
            # holds it arbitrarily. Keep the pick stable and say so, rather
            # than letting an arbitrary attribution look decided.
            holder = group[0]
            unowned.add(holder["id"])
        for c in group:
            if c["id"] != holder["id"]:
                owns[c["id"]] = holder["id"]
    return owns, unowned


def run_context(companies: list, manual: dict | None) -> dict:
    """What every org record in one run reads that is not the company itself.

    Read once per run, never per company: the tag vocabulary, confirmed
    claims, the news store, shared-board attribution, the discovery log and
    manual.json's hand checks.
    """
    owns, unowned = board_owners(companies)
    return {"vocab": _TAG_VOCAB, "claims": load_claims(), "news": _news_store(),
            "owns": owns, "unowned": unowned,
            # the catalogue's tag vocabulary: a source label outside it is
            # provenance, never an event on the company's page (_event_tags)
            "issued_tags": issued_tags(load_catalogue()),
            # THE FLOORS ON FILE, and the tags of events ruled out of scope: a tag
            # shows on a company only when a floor the repo keeps lists it (owner,
            # 2026-12-23: "hold the untraceable tags until each one is traced to an
            # exhibitor list"). conference_trace says how; nothing is deleted.
            "floors": conference_trace.floors_on_file(),
            "out_of_scope": conference_trace.out_of_scope(load_catalogue()),
            "discovery": _read_discovery_log(),
            "checks": (manual or {}).get("checks", {}),
            "hidden_links": hidden_links(),
            # who has a verified recruiter on SLED HQ, from a list read this
            # week (hq_employers.verified: an older one speaks for nobody)
            "hq_verified": hq_verified_now()}


def hidden_links() -> set:
    """Links link_check.py last found serving spam or a for-sale page.

    A LINK IS NOT PUBLISHED WHEN ITS PAGE IS A CASINO. gwfathom.com's careers
    link sat on the public page for three weeks after the company's website
    on the same domain was taken down for crypto-casino spam (2026-10-05).
    The record is left as it is - a person fixes it, from the evidence - and
    the board simply does not carry the link until they do."""
    p = DATA / "link_health.json"
    if not p.exists():
        return set()
    import link_check
    return link_check.hidden(json.loads(p.read_text()))


def org_record(c: dict, companies: list, ctx: dict, crawl: dict) -> dict:
    """One board.json organization, as the crawl and a redraw both write it.

    `ctx` is run_context(); `crawl` holds exactly CRAWL_FIELDS - this run's
    fetch in main(), the last crawl's board in quick_rebuild.py. The counts
    are zero here and filled in by count_openings() once every posting exists.
    """
    kind = (c.get("ats") or {}).get("type")
    ref = (c.get("ats") or {}).get("ref")
    no_board = kind in (None, "unknown") or ref is None
    # WHAT THEIR OWN SITE PRINTED, with the state beside it.
    _news_items, _news_state, _news_on = news_for_board(c, ctx["news"])
    o = {
        "id": c["id"], "name": c["name"], "sector": c["sector"],
        # the extra groups as {sector, category}: their quotes and links stay
        # in companies.json, or every organization would carry them
        "category": c["category"], "also": placements.also_pairs(c.get("also")),
        "location": c.get("location"),
        "year_founded": c.get("year_founded"),
        # the "exhibited at" tail names only the tags that show (shown_tags): a
        # held tag stays in the record, never on the page, the story or a card
        "description": _shown_description(c, ctx),
        "website": None if c.get("website") in ctx.get("hidden_links", ()) else c.get("website"),
        "board_url": None if board_url(c) in ctx.get("hidden_links", ()) else board_url(c),
        # THEIR OWN LINKEDIN, read off their own careers page by
        # find_linkedin.py and stored only where the slug matches
        # the company name. It is a LINK, never a job count: for
        # the 781 companies whose board will not enumerate, the
        # card otherwise ends at "we could not read their board".
        "linkedin": c.get("linkedin"),
        "ats": kind, "ats_ranks": ats_tier(kind),
        "tier": TIER.get(c["sector"]),
        "vendor_type": c.get("vendor_type"), "govtech": c.get("govtech"),
        # WHAT THEY SELL AND WHO BUYS IT, derived rather than stored.
        # tags.py reads vendor_type and the buyer verdict off this same
        # record, so the board's tags cannot disagree with the fields they
        # came from - there is no second copy to drift. The vocabulary
        # sits in schema.json beside sectors and categories, for the same
        # reason: a tag the schema does not hold files a company nowhere.
        "tags": tags.tags_for(c, ctx["vocab"]),
        "parent": c.get("parent"), "ats_note": c.get("ats_note"),
        # The sub-companies folded into this record by a family merge:
        # each keeps its own name, its own website and the research written
        # about it. Carried through in full because it is the ONLY place a
        # brand with no record of its own still exists - drop it here and
        # the site can never say that PerfectMind is Xplor Recreation, and
        # a visitor typing that name gets an empty page about a company we
        # actually track. `also_known_as` rides along for the same reason:
        # it is where every dropped name went, and a name has to find the
        # company.
        "brands": _brands_with_history(c, companies),
        # The other half of the same fact. A company that was bought
        # says so on its own page, with the year and the sentence it
        # was ruled from - not only on the buyer's.
        "acquired": c.get("acquired") or None,
        "also_known_as": c.get("also_known_as") or None,
        # THE SHORTLIST, AND THE TWO SILENCES BESIDE IT. A researched
        # empty and an unresearched company are different facts and the
        # page renders them differently, so both flags travel: without
        # `none_found` the page cannot tell "nobody competes with them"
        # from "nobody has looked", which is the whole point of the
        # engine that produced these.
        "competitors": c.get("competitors") or None,
        # THE WRITE-UP, in the shape the page keys on. Legacy `profile`
        # rows carry internal notes and no `paragraphs`; they come
        # through as None and the page shows the one-line record. A
        # journalled `profile_hidden` is the kill switch a person can
        # throw on any write-up on sight.
        "profile": profile_for_board(c),
        # WHAT THEIR OWN SITE PRINTED, with the state beside it. The
        # engine, the door and the four-times-a-day sweep were all built
        # and none of this was ever written onto the board, so the page
        # hardcoded "No news items have been recorded" for every company
        # on it while 10,099 dated items sat in the store.
        "news": _news_items,
        "news_state": _news_state,
        "news_checked_on": _news_on,
        "competitors_none_found": bool(c.get("competitors_none_found")) or None,
        "competitors_checked_on": c.get("competitors_checked_on") or None,
        # WHICH EVENT THIS COMPANY CAME OFF, so the Conferences tab can
        # actually open one. The tag alone, not the whole `source` string:
        # sweeps write "conference sweep: PLA 2026" and intake writes
        # "PLA 2026", and two spellings of one event would list as two
        # events. Null for anything not found at a conference.
        # EVERY EVENT THEY WERE FOUND AT, not the raw source string. A
        # record tagged "IACP 2026; NSA 2026" was shipped as one
        # conference whose name was that whole string, so the company
        # page named an event nobody runs and the tab's filter matched
        # nothing. `conferences` is the list; `conference` stays as the
        # first for every reader that expects one, so nothing that reads
        # it breaks while the list is adopted.
        # ONLY THE TAGS THAT TRACE TO A FLOOR ON FILE (owner, 2026-12-23): the
        # box, the card's "on N exhibitor lists", the story and the tab all read
        # this list, so a tag no floor lists is held on every one of them at once.
        "conferences": shown_tags(c, ctx),
        "conference": (shown_tags(c, ctx) or [None])[0],
        # Filled in by count_openings() once every posting exists. Counting
        # here counted rows, missed the manual merge below, and rescanned
        # the whole posting list once per company.
        "open_roles": 0, "open_postings": 0,
        "quota_roles": 0, "quota_postings": 0,
        "families": {}, "phase": phase({}),
        "unreadable": crawl["unreadable"],
        # THESE ROLES WERE NOT CONFIRMED ON THIS RUN. Their board failed
        # and refresh had them on file from an earlier read, so they are
        # shown - absence of a successful fetch is not evidence the job is
        # gone - but a reader is told which they are looking at.
        "roles_from_storage": crawl["roles_from_storage"],
        "sled_only": bool(c.get("sled_only")) or None,
        "offtopic_dropped": crawl["offtopic_dropped"],
        "federal_dropped": crawl["federal_dropped"],
        "shares_board_with": ctx["owns"].get(c["id"]),
        "board_owner_unverified": c["id"] in ctx["unowned"] or None,
        # A company with nothing on file has not failed; it has never been
        # tried. Counting 4,137 of those as "unreadable" made a discovery
        # backlog look like a systemic fetch failure.
        # whose board this actually is, when it is not theirs. An
        # acquired company often points at the parent, and a visitor
        # told "their hiring board" should not land on somebody
        # else's without being warned first.
        "board_owner": (c.get("acquired_by") or {}).get("board_owner")
                        or (c.get("board_owner") or None),
        "no_board_on_file": no_board,
        # WHY there is no board, when we know. "We could not find a public
        # job board" and "their site turned our reader away" are different
        # facts, and the card was telling 181 companies' visitors the first
        # when the truth was the second. One is a statement about them; the
        # other is a statement about us.
        #
        # The blocked queue has always got this right - "not evidence of
        # anything except that the fetcher was refused" - but that sentence
        # lives in the admin, and the public card never saw it.
        "probe": _probe_state(c["id"], ctx["discovery"]) if no_board else None,
        "enumerable": crawl["enumerable"],
        # (`page_read` is added below, and only where the page reader read
        # this company's careers page)
        # A LEAD, WHERE WE HAVE ONE AND CANNOT TURN IT INTO A POSTING.
        # 89 companies are in this state: a page scan found a
        # quota-carrying title in the text of their careers page, but the
        # listing itself never loaded for our reader, so there is no
        # posting to publish and the card would otherwise say nothing at
        # all. The scan is weak evidence - it proves those words appeared
        # on that page, and nothing more - which is exactly why it is
        # offered as a lead to check rather than counted as an opening.
        # It changes no number on this board.
        "scan_lead": crawl["scan_lead"],
        # WHEN WE LAST LOOKED. The card has been saying "we could not find
        # a public job board" with no date on it, which reads as a
        # permanent fact about the company rather than the result of a
        # probe on a particular day. The date is in discovery_log.json and
        # was simply never carried across; index.html has been reading for
        # three candidate field names since before one existed.
        "board_checked_on": (ctx["discovery"] or {}).get(c["id"], {}).get("on"),
        # WHERE THIS RECORD CAME FROM. 1,139 companies were found on a
        # conference floor and the card never said so, which is the single
        # most interesting provenance fact this dataset holds: it is the
        # difference between "some database" and "somebody stood in front
        # of their booth".
        # WHERE THEY POST WHEN WE CANNOT READ A BOARD. The renderers for
        # this have been in index.html the whole time and the admin has
        # written the ruling since August; the field simply never crossed
        # into board.json, so the feature was three-quarters built and
        # entirely invisible. "They advertise on LinkedIn" and "we could
        # not find a board" are opposite facts and were being shown as the
        # same one.
        "posts_at": None if (c.get("posts_at") or {}).get("url") in ctx.get("hidden_links", ())
                    else (c.get("posts_at") or None),
        "source": c.get("source") or None,
        "researched": bool(c.get("researched")) or None,
        # WHO SAYS SO. A claimed page reads differently from one we wrote
        # from a company's site, and the badge is the only thing telling a
        # reader which they have. Read from data/claims.json, which
        # sync_claims writes and which never holds a person.
        "claimed": ctx["claims"].get(c["id"]) or None,
    }
    # Hand-checked in manual.json: the date somebody last looked by hand.
    chk = ctx["checks"].get(c["id"])
    if chk:
        o["checked_by_hand"] = chk.get("checked_on")
        # and whether that look found the page EMPTY ("No openings today" in
        # the Scrub tab): the captures stay until a person closes them, and a
        # page must not call them re-checked by a read that found nothing
        # (fifth review, 2026-10-08)
        if chk.get("found") is False:
            o["checked_empty"] = True
    # whose newsroom it is, only where it is someone else's: a key on all
    # 2,040 organizations would be 37 KB of null on every first visit
    if _news_state == "hosts_news":
        o["news_by"] = newsroom_owner(c)
    # A VERIFIED RECRUITER ON SLED HQ, only where there is one, for the same
    # reason: the date their current verification began (hq_employers.py).
    # Re-checked here like an HQ job (merge_hq): a company that lost its
    # website since the read publishes nothing, the mark included.
    if (ctx.get("hq_verified") or {}).get(c["id"]) and (c.get("website") or "").strip():
        o["hq_verified"] = ctx["hq_verified"][c["id"]]
    # WHAT THE PAGE READER READ ON THEIR CAREERS PAGE, only where it read
    # one (scripts/page_reader.py): {"kind": "listings" | "none_posted",
    # "on": the day the page was last opened}. "none_posted" is "no roles
    # listed on their careers page (read <on>)" and never "not hiring". A key
    # only where there is one, so a board built with the reader off is byte
    # for byte the board it was.
    if crawl.get("page_read"):
        o["page_read"] = crawl["page_read"]
    # A LISTED GIANT'S POSTINGS THEIR BOARD LISTS ({giant's name: postings}, 2026-12-08),
    # left off here because the giant's own read carries them (roles.giants_posting): the
    # card says whose board they are on (build_site.scope_note), never that our title
    # filter dropped them. A key only where there is one.
    if crawl.get("on_giants_board"):
        o["on_giants_board"] = crawl["on_giants_board"]
    # WHAT THE BOARD ANSWERED WHEN ITS READ FAILED UNDER STORED ROLES
    # (read_failed()). `unreadable` is cleared where a stored role is shown, so
    # until 2026-12-24 a read that failed at a company with one role on file
    # left no mark at all: on 2026-12-22 Gainwell went from 323 postings to 101
    # (322 ids gone, one stored role promoted) and the site gate said "within
    # limits", because its lost-to-unread-boards leg counts marked boards only.
    # The wire error is kept for that leg (build_site.sanity_check) and the
    # desk, never on the public copy (build_site.sanitize pops it). A key only
    # where there is one. The same key holds a careers page that listed
    # postings last night and reads nothing tonight (page_went_dark()).
    if crawl.get("read_failed"):
        o["read_failed"] = crawl["read_failed"]
        # ...AND THE NIGHT OF THE WHOLE READ WHOSE ROWS STAND IN FOR IT (carried_read).
        # A key only beside a failed read, and it ships: the page says the roles are
        # from that night's read.
        if crawl.get("carried_from"):
            o["carried_from"] = crawl["carried_from"]
    # THE FIRST NIGHT IN A ROW THEIR BOARD WOULD NOT READ (unreadable_since()),
    # beside either mark above. A key only where there is one.
    if crawl.get("unreadable_since") and (crawl.get("unreadable") or crawl.get("read_failed")):
        o["unreadable_since"] = crawl["unreadable_since"]
        # ...AND WHETHER THAT NIGHT IS ONLY THE LATEST IT CAN HAVE STARTED
        # (since_at_least()). True or absent, never False.
        if crawl.get("unreadable_since_at_least"):
            o["unreadable_since_at_least"] = True
    # "SELLS TO: SCHOOLS" (owner, 2026-12-15), a label and never a filing: the
    # company stays out of the school groups. Its quote and link ride along so
    # the page can say where it comes from. A key only where there is one.
    lab = c.get(placements.SCHOOLS_LABEL)
    if isinstance(lab, dict) and not placements.schools_label_problem(lab):
        o[placements.SCHOOLS_LABEL] = {"quote": lab["quote"][:300], "url": lab["url"]}
    return o


def no_read_why(note: dict, profiles, home: set) -> "str | None":
    """Why NO NIGHTLY READ reaches the role behind a waiting note, or None where one does
    (review finding #17, 2026-12-08), so the site promises a read only where one comes
    (build_site.scope_note). The daily review reads SELLERS not placed outside the US
    (scope_review.review_set), the roles that are not sellers' at a MIXED company, not
    placed outside the US (scope_review.staff_set, since 2026-12-11: the owner's "read
    each one and show the SLED ones"), and works out who buys from a company only where
    nobody has yet and one of its waiting roles is not placed outside the US
    (review_roles.staff_queue). So:
      "abroad"   a seller placed outside the US; a role that is not a seller's, placed
                 outside the US, at a mixed company; or any role at a company nobody has
                 worked out whose every waiting role is placed outside the US (`home`:
                 the companies with a waiting role that is not)
      "b2b"      not a seller's, at a company profiled business-first (roles.HOLD_BUYERS
                 that are not roles.STAFF_READ_BUYERS)
      "marker"   not a seller's, at a government-first company: such a role waits only
                 where its title carries one of the profile's own markers of work
                 outside state and local government (roles.hold_for)
      "unknown"  not a seller's, at a company a person profiled as "unknown" (no read
                 lands one, review_roles.agree; nothing reads it again)
    A listed giant keeps no note of a role that is not a seller's (roles.giant_drops).
    On a profile file that will not read (`profiles` None, a crawl failing open) only a
    seller placed outside the US is told apart."""
    cid, title = note.get("company_id"), note.get("title") or ""
    if roles.is_quota_carrying(title):
        return "abroad" if note.get("is_us") is False else None
    if roles.sled_giant(cid) or not isinstance(profiles, dict):
        return None
    prof = profiles.get(cid)
    if not isinstance(prof, dict):
        return None if cid in home else "abroad"
    buyers = prof.get("buyers")
    if buyers in roles.STAFF_READ_BUYERS:
        # MIXED (2026-12-11): the nightly review reads it, unless it is placed outside the US
        return "abroad" if note.get("is_us") is False else None
    if buyers in roles.HOLD_BUYERS:
        return "b2b"
    if buyers in roles.STAFF_SHOW_BUYERS:
        return "marker"
    return "unknown"


# the reasons no_read_why gives, in the order the site says them (build_site.scope_note)
NO_READ = ("b2b", "marker", "abroad", "unknown")


def waiting_for(cid, profiles) -> "str | None":
    """WHY A COMPANY'S READABLE WAITING ROLES WAIT, by case, for the site's sentence
    (`waiting_for`, build_site.scope_note; review of 2026-12-08): "giant" at a listed giant
    (its sellers are read before they are listed, roles.SLED_GIANTS), "marker" at a company
    profiled government-first (only a seller whose title carries one of its own profile's
    private or federal markers waits there and is read; roles.hold_for), else None: who buys
    from it is not known yet, or it sells to businesses as well. On a profile file that will
    not read (`profiles` None) only a giant is told apart."""
    if roles.sled_giant(cid):
        return "giant"
    prof = profiles.get(cid) if isinstance(profiles, dict) else None
    if isinstance(prof, dict) and prof.get("buyers") in roles.STAFF_SHOW_BUYERS:
        return "marker"
    return None


def mark_waiting(orgs: list[dict], notes: list, postings: list = (), profiles=None,
                 scope: dict | None = None, let_in: list = ()) -> None:
    """`unread_waiting` on a company with roles WAITING TO BE READ (HOLD UNTIL READ, every
    family since 2026-12-08): how many OPENINGS, one note each in data/held_roles.json,
    whatever their place. A key only where there is one, removed where there is none;
    the crawl and the redraw both set it from the notes they write, so the two agree.
    Those openings' postings are inside the company's offtopic_dropped as before (a
    count of postings, and the card's "our public-sector title filter does not keep");
    this lets a card say "N roles wait to be read" apart from that.

    `unlisted` (2026-12-08), {why: how many} of those NO NIGHTLY READ REACHES
    (no_read_why: "b2b", "marker", "abroad", "unknown"; `profiles` is
    data/scope_profiles.json), so the site must not promise one (build_site.scope_note).
    A key only where there is one, as unread_waiting; the rest wait for a read.
    `waiting_for` (waiting_for: "giant" or "marker"), where roles wait, says why the ones a
    read reaches wait, so the site words them by case (2026-12-24).

    And `phase`, THE COMPANY'S WHOLE HIRING (hiring_phase, 2026-12-08): the openings shown
    (`postings`), the ones waiting, and the ones LET IN that no crawl has drawn yet
    (`let_in`, held_roles.json's: a redraw after the nightly review lets in the roles of a
    company it understood as government-first, and the next crawl draws them), each
    counted once. Read off the roles shown alone, a company whose engineers wait while its
    sellers show read as a sales push (Echodyne, Genetec, UKG: review finding #8). A role
    this board drops with no note is dropped only by a listed giant's cut, a sled_only
    title filter, a person's ruling out (`scope`, data/scope_decisions.json) or the federal
    rule (out_of_scope, giant_cut), so only there can the phase turn on roles nobody
    counted: at most every federal posting, every dropped posting past one per waiting
    opening at a giant or a sled_only company, and one opening per ruling out (a ruling is
    keyed by one posting or one opening, out_of_scope). A board searched for sales roles
    only (roles.SALES_ONLY_ATS) gets no phase at all: the search never saw the rest of its
    hiring, and nothing counts what it missed. `phase_unlisted`, where a phase
    is given: how many of the roles it reads are not listed here (waiting or let in), so
    the site can say the phase counts them."""
    one = _one_per_opening(notes)
    n = collections.Counter(r.get("company_id") for r in one)
    rulings_out = collections.Counter(str(k).split("::")[0] for k, v in (scope or {}).items()
                                      if not (v or {}).get("in_scope"))
    seen = collections.defaultdict(set)
    for p in postings:
        seen[p.get("company_id")].add(p.get("opening_id"))
    others = collections.defaultdict(collections.Counter)
    for r in list(one) + list(let_in or ()):
        cid, oid = r.get("company_id"), r.get("opening_id")
        if oid not in seen[cid]:
            seen[cid].add(oid)
            others[cid][roles.family(r.get("title") or "") or "other"] += 1
    home = {r.get("company_id") for r in one if r.get("is_us") is not False}
    unlisted = collections.defaultdict(collections.Counter)
    for r in one:
        why = no_read_why(r, profiles, home)
        if why:
            unlisted[r.get("company_id")][why] += 1
    for o in orgs:
        cid = o.get("id")
        o.pop("unread_waiting", None)
        o.pop("unlisted", None)
        o.pop("phase_unlisted", None)
        o.pop("waiting_for", None)
        if n.get(cid):
            o["unread_waiting"] = n[cid]
            if waiting_for(cid, profiles):
                o["waiting_for"] = waiting_for(cid, profiles)
        if unlisted.get(cid):
            o["unlisted"] = {k: unlisted[cid][k] for k in NO_READ if unlisted[cid][k]}
        # what the board dropped and kept no note of, at most (see above)
        cut = o.get("federal_dropped") or 0
        if roles.sled_giant(cid) or o.get("sled_only"):
            cut += max(0, (o.get("offtopic_dropped") or 0) - n.get(cid, 0))
        else:
            cut += rulings_out.get(cid, 0)
        # A BOARD WE SEARCH FOR SALES ROLES ONLY (roles.SALES_ONLY_ATS: Workday, Phenom,
        # Amazon, IBM, Oracle) never fetched the rest of the company's hiring, and no count
        # bounds what it missed, so its sellers read as a sales push: no phase (blind
        # review of the merged branch, 2026-12-08)
        if o.get("ats") in roles.SALES_ONLY_ATS:
            o["phase"] = None
            continue
        o["phase"] = hiring_phase(collections.Counter(o.get("families") or {}) + others[cid], cut)
        if o["phase"] and others[cid]:
            o["phase_unlisted"] = sum(others[cid].values())


def scope_profiles(strict: bool = False) -> dict | None:
    """data/scope_profiles.json as a dict ({} when there is none yet), read each time it is
    asked, so a profile landed an hour ago holds in the redraw that follows. A file that
    will not read (not JSON, not a dict): a redraw (strict) refuses, since it would drop
    the notes of every company the file holds; a crawl gets None, says so, and FAILS OPEN
    (roles.hold_for: the giants hold, a role already waiting keeps waiting, every other
    role shows as it did before 2026-12-08)."""
    path = DATA / "scope_profiles.json"
    try:
        profiles = json.loads(path.read_text()) if path.exists() else {}
    except (OSError, json.JSONDecodeError):
        profiles = None
    if not isinstance(profiles, dict):
        if strict:
            raise RuntimeError(f"{path.name} will not read; a redraw would drop the notes of "
                               f"every company it holds")
        print(f"  WARNING: {path.name} will not read; only the listed giants are held, and "
              f"only the roles already waiting keep waiting", file=sys.stderr)
        return None
    return profiles


def held_ids(strict: bool = False) -> set:
    """The companies whose SELLERS show only once read (roles.held_companies): the listed
    giants and the companies profiled mixed or business-first. On a profile file that will
    not read, a crawl holds the giants alone (scope_profiles)."""
    return roles.held_companies(scope_profiles(strict) or {})


def read_in_ids() -> set:
    """The openings a reader called SLED or MIXED WITH THE ROLE'S OWN WORDS (a quote), from
    data/scope_reviews.json. At a held company these show: the reading IS the ruling in, so
    a profile landing later cannot hide a role somebody already read, and nothing has to
    be written down twice. A SLED or MIXED read with no quote (the vendor alone said so)
    does not show a role at a company that sells to business too: it waits to be read again."""
    path = DATA / "scope_reviews.json"
    try:
        reviews = json.loads(path.read_text()) if path.exists() else {}
    except (OSError, json.JSONDecodeError):
        print(f"  WARNING: {path.name} will not read; no role is shown on its word", file=sys.stderr)
        reviews = {}
    return {k for k, v in (reviews.items() if isinstance(reviews, dict) else [])
            if isinstance(v, dict) and v.get("verdict") in ("SLED", "MIXED")
            and str(v.get("quote") or "").strip()}


def placed_in_sled(title: str) -> bool:
    """Does the title itself place the role in this board's public sector: SLED_ROLE, and
    not another country's (NOT_OUR_GOV)? Such a role shows at any company."""
    return bool(SLED_ROLE.search(title)) and not NOT_OUR_GOV.search(title)


def out_of_scope(title: str, rid: str, oid: str, scope: dict, sled_only: bool,
                 hold: "roles.Hold | None" = None, read_in=frozenset()) -> str | None:
    """"federal", "offtopic" or "unread" for a posting this board does not carry, else None.

    THE ONE RULE, for the crawl (main()), the redraw and the takeover (quick_rebuild) and a
    hand capture (merge_manual) alike, so the two builds can never drift:
      1. A person's ruling (scope_decisions.json, by posting id then opening id) wins both
         ways; with none, a FEDERAL_ROLE title is "federal" at every company.
      2. sled_only (Anthropic, OpenAI): only a title that places the role in the public
         sector (SLED_ROLE, not NOT_OUR_GOV) stays, every family; the rest "offtopic".
      3. HOLD UNTIL READ (owner, 2026-11-30 "hide until read"; 2026-12-08 every family):
         `hold` is the company's roles.hold_for(); None exempts the posting (a caller
         that holds nothing). A hand capture is held as a crawled row is (owner,
         2026-12-23; merge_manual): a person who copied a title off a page did not read
         the role as SLED, and at a mixed company a non-seller shows only once read
         (2026-12-08). A role a reader read in (`read_in`, the
         opening ids of build_board.read_in_ids) or whose title places it in the public
         sector shows. Otherwise a SELLER waits at a held company (hold.sellers), a role
         that is NOT a seller's waits unless its company is government-first and not a
         giant (hold.staff), and even there when its title carries one of that profile's
         federal_markers or private_markers (hold.markers), as a seller there does (review
         of 2026-12-08: read before it shows). A waiting role is "unread": dropped like
         "offtopic" and counted with it, and the caller keeps a note of it
         (data/held_roles.json, held_note) so the daily review can still read it.
    """
    # Scope rulings are looked up by both ids, most specific first.
    # admin.py keys a new ruling by the posting id it saw on the board,
    # which is now per-requisition; every ruling made before that is
    # keyed company::title and is a judgement about the ROLE, so it
    # still applies to all 93 rows and nobody is asked 93 times.
    ruling = scope.get(rid)
    if ruling is None:
        ruling = scope.get(oid)
    # FEDERAL FIRST, AND ON EVERY COMPANY. A federal account executive
    # is a federal role whoever employs them, so this cannot sit inside
    # the sled_only branch: 27 of the 40 federal roles on the board are
    # at companies carrying no flag at all - Motorola's eight, Workday's
    # five - where nothing looked at a title and the whole board loaded.
    # A ruling still wins, which is why this reads `ruling is None`.
    if ruling is None and FEDERAL_ROLE.search(title):
        return "federal"
    if sled_only or ruling:
        if ruling is not None:
            # A person has already decided. Their ruling beats the
            # pattern in both directions.
            if not ruling.get("in_scope"):
                return "offtopic"
        elif not SLED_ROLE.search(title) or NOT_OUR_GOV.search(title):
            return "offtopic"
        return None
    if hold is None or oid in read_in or placed_in_sled(title):
        return None
    if hold.waiting is not None and oid in hold.waiting:
        # the profile file will not read (a crawl fails open): what waited keeps waiting
        return "unread"
    if roles.is_quota_carrying(title):
        # a SELLER waits at a held company (since 2026-11-30), and at a government-first one
        # when its title carries one of that profile's markers (review of 2026-12-08): the
        # nightly review reads it, waiting, before it shows
        return "unread" if hold.sellers or (hold.markers is not None and hold.markers.search(title)) else None
    if not hold.staff:
        # GOVERNMENT-FIRST: its staff work for a public-sector business and show,
        # unless the title is one of the company's federal seats or private lines by its
        # own profile
        return "unread" if hold.markers is not None and hold.markers.search(title) else None
    return "unread"


def note_waits(note: dict, c: dict | None, scope: dict, profiles, read_in, giants=None) -> bool:
    """Does the role behind a kept note still wait today: its company on file, and
    out_of_scope saying "unread" for it there (a giant's role that is not a seller's is
    cut for good, roles.giant_drops, and never waits; nor does a listed giant's posting
    filed under another company, roles.giants_posting over `giants`, the giant_boards).
    The crawl asks it of the notes of a board that did not answer, the redraw of every
    note it kept. A HAND CAPTURE'S NOTE (source "manual") is never kept: merge_manual
    writes it afresh off manual.json on every build, so a capture taken down or held
    for its re-check leaves the wait with it (2026-12-23)."""
    if (not c or not note.get("opening_id") or note.get("source") == "manual"
            or roles.giants_posting(c["id"], note.get("url"), giants)):
        return False
    title = note.get("title") or ""
    # a note IS a role that waited: on a profile file that will not read, it keeps waiting
    hold = roles.hold_for(c["id"], profiles, {note["opening_id"]} if profiles is None else None)
    return (out_of_scope(title, note.get("id"), note["opening_id"], scope, bool(c.get("sled_only")),
                         hold, read_in) == "unread"
            and not roles.giant_drops(c["id"], title))


def note_let_in(note: dict, c: dict | None, scope: dict, profiles, read_in, giants=None) -> bool:
    """Has the role behind a note been LET IN since (a person or a reader ruled it in, its
    company was understood as government-first, its title now places it): out_of_scope
    says nothing against it at its company. Its note moves to the file's `let_in` until a
    crawl reads that board. The row that crawl draws is dated the night it first shows on
    the board (the board and the snapshots, never the note: 2026-12-08), so the next digest
    mails it once; the note's date stands only if the role waits again. (A listed giant's
    posting filed under another company is never let in there: roles.giants_posting. Nor
    is a hand capture's note: merge_manual shows the capture itself the night it is let
    in, and writes its note afresh while it waits.)"""
    if (not c or not note.get("opening_id") or note.get("source") == "manual"
            or roles.giants_posting(c["id"], note.get("url"), giants)):
        return False
    title = note.get("title") or ""
    # a note IS a role that waited: on a profile file that will not read, it keeps waiting
    hold = roles.hold_for(c["id"], profiles, {note["opening_id"]} if profiles is None else None)
    return (out_of_scope(title, note.get("id"), note["opening_id"], scope, bool(c.get("sled_only")),
                         hold, read_in) is None
            and not roles.giant_drops(c["id"], title))


def us_of(loc: str, title: str, hint) -> bool | None:
    """Is this posting in the US: the location text first, then the country the board itself
    sent (Lever sends an ISO-2 for every posting and no city). One reading, for the row and
    for the note of a role that waits."""
    us = roles.is_us(loc, title)
    if us is None and hint and hint.get("country"):
        k = str(hint["country"]).strip().lower().replace(".", "")
        if k in ("us", "usa", "united states", "united states of america"):
            us = True
        elif len(k) <= 24:
            # A named country that is not the US. Length-capped so a
            # sentence in a country field cannot assert "not US".
            us = False
    elif us is False and hint and str(hint.get("country") or "").strip().lower().replace(".", "") \
            in ("us", "usa", "united states", "united states of america") \
            and roles.namesakes_only(loc, title):
        # the board says the US, and the only foreign word is a city the US has too:
        # "Ontario" with country US is Ontario, California (2026-12-08)
        us = True
    return us


def held_note(c: dict, rid: str, oid: str, title: str, loc: str, url, day: str, us,
              read_by: str | None = None) -> dict:
    """What the daily review needs of a role that waits to be read (data/held_roles.json):
    the fields scope_review.pending() asks of a board row, and no more. `read_by`
    ("page-reader") rides along where a reader of the PAGE found the row: the review's
    brief then says the role has no ad of its own (scope_review.brief).

    Its quota_carrying, family and seniority are the role's own (roles), as a board row
    carries them, since every family waits (2026-12-08): the daily review reads the
    sellers among the notes and no other (scope_review.review_set), and a reader of the
    file can tell a waiting engineer from a waiting seller."""
    note = {"id": rid, "opening_id": oid, "company": c["name"], "company_id": c["id"],
            "title": title, "family": roles.family(title),
            "quota_carrying": roles.is_quota_carrying(title),
            "seniority": roles.seniority(title), "is_us": us,
            "location": published_location(loc), "url": safe_url(url),
            "first_seen": day, "source": "ats"}
    if read_by:
        note["read_by"] = read_by
    return note


def opening_since(notes: list) -> dict:
    """{(company id, opening id): the earliest first_seen any of `notes` holds for that
    opening}: the previous file's notes and `let_in` entries, each of which stands for its
    whole opening (write_held_roles)."""
    since: dict = {}
    for r in notes:
        k, s = (r.get("company_id"), r.get("opening_id")), r.get("first_seen")
        if k[0] and k[1] and s and s < since.get(k, "9999"):
            since[k] = s
    return since


def _one_per_opening(rows: list, since: dict | None = None) -> list:
    """ONE NOTE PER OPENING, THE MOST US-LEANING POSTING OF IT: the review reads an opening
    that has a US or unplaced posting (scope_review.review_set), so a Munich sibling must
    not be the note that stands for a Washington opening. Sorted, the same bytes on a rerun.

    IT KEEPS THE OPENING'S EARLIEST DATE (2026-12-08): the earliest first_seen of any of its
    postings, and of `since` (opening_since: the previous file's), so a new posting of a
    waiting opening (a lower id, another city) or the noted posting closing does not reset
    the date the review reads it by, oldest first."""
    one: dict = {}
    first: dict = dict(since or {})
    for r in sorted(rows, key=lambda r: (r["company_id"], r["opening_id"], r.get("is_us") is False, r["id"])):
        k = (r["company_id"], r["opening_id"])
        one.setdefault(k, r)
        s = r.get("first_seen")
        if s and s < first.get(k, "9999"):
            first[k] = s
    return [dict(r, first_seen=first[k]) if first.get(k) and first[k] != r.get("first_seen") else r
            for k, r in one.items()]


def write_held_roles(rows: list, day: str, path: pathlib.Path | None = None,
                     let_in: list | None = None, since: list | None = None) -> int:
    """data/held_roles.json: one note per OPENING waiting to be read (`roles`), sorted, so a
    rerun that changes nothing writes the same bytes. Returns how many. `since`: the notes
    and `let_in` entries of the file this replaces, whose earliest date per opening a note
    keeps (_one_per_opening).

    `let_in`, written only where there is one: the notes of roles that left the wait (ruled
    in, read in, their company understood as government-first) that no crawl has drawn
    yet, since a redraw cannot draw a row it never stored. A crawl drops one once it reads
    that company's board. IT DATES NO POSTING (2026-12-08): the row the crawl draws is dated
    the night it first shows on the board, so the alerts mail it once; the entry keeps the
    note's date for a role that waits again before it is drawn. The review never reads them."""
    path = path or (DATA / "held_roles.json")
    doc = {"generated": day, "roles": _one_per_opening(
        # a note kept from before 2026-12-08 said quota_carrying true of every role and no
        # family: each is the title's own, as the note of a role set aside today says
        [{**r, "family": roles.family(r.get("title") or ""),
          "quota_carrying": roles.is_quota_carrying(r.get("title") or ""),
          "seniority": roles.seniority(r.get("title") or "")} for r in rows],
        opening_since(since or []))}
    if let_in:
        seen: dict = {}
        for r in sorted(let_in, key=lambda r: (r["company_id"], r["id"], r.get("first_seen") or "")):
            seen.setdefault(r["id"], r)
        doc["let_in"] = [{k: r.get(k) for k in ("id", "opening_id", "company_id", "title", "url", "first_seen")}
                         for r in seen.values()]
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, indent=1) + "\n")
    tmp.replace(path)
    return len(doc["roles"])


def ruled_out(companies: list, man: dict | None) -> tuple[list, dict | None, list]:
    """(companies to publish, captures to publish, ids a person ruled out).

    A COMPANY A PERSON RULED OUT OF SCOPE IS NOT PUBLISHED. The ruling is an
    `out_of_scope` object ({by, on, why}) on the record, and until 2026-10-06
    nothing read it: the owner ruled Concourse out on 2026-08-24 (a finance-AI
    company matched to a procurement exhibitor's name), discovery re-wired its
    board on 10-04, and six of the wrong company's jobs went back on the board,
    a "Founding Account Executive" among them. The record stays in
    companies.json with its research; it is simply not drawn, its captures are
    not listed, and discover_ats and refresh leave it alone. quick_rebuild
    calls this too, so a redraw and a crawl agree about who is on the board.
    """
    out = [c["id"] for c in companies if c.get("out_of_scope")]
    if not out:
        return companies, man, []
    gone = set(out)
    keep = [c for c in companies if c["id"] not in gone]
    if man:
        man = {**man, "postings": [mp for mp in man.get("postings", [])
                                   if mp.get("company_id") not in gone]}
    return keep, man, sorted(out)


# A capture's company is READ IN FULL when its structured job feed answered
# this run: the employer's own list, every posting on it. An html page is not
# that - a capture there may come from a page the reader never sees.
def read_in_full(orgs: list[dict]) -> set:
    return {o["id"] for o in orgs or []
            if o.get("ats") not in (None, "unknown", "html")
            and o.get("enumerable") is True and not o.get("unreadable")
            # a night that fell back to stored roles: no feed answered
            # (fifth review, 2026-10-08)
            and not o.get("roles_from_storage")}


def merge_manual(postings: list[dict], man: dict | None,
                 orgs: list[dict] | None = None,
                 scope: dict | None = None, giants: dict | None = None, *,
                 today: dt.date | None = None, hold_of=None, read_in=frozenset(),
                 held_rows: list | None = None, note_day: str | None = None) -> tuple[int, int]:
    """Append manual.json's captures to `postings`. Returns (added, already_fetched).

    A CAPTURE NOBODY HAS RE-CHECKED IN A MONTH IS HELD (owner, 2026-12-23: "Re-check
    each one and take down the closed ones"). "An automated run never deletes them"
    had become "they stay up forever": 104 of the 113 captures on the board on 12-23
    were found 2026-09-02..09-08, and Labrie's, Nedap's and AMCS's links were dead. A
    capture whose last open sighting (manual.recheck_due: its re-check, else the day
    it was captured; a date that will not read counts as old) is older than
    manual.RECHECK_DAYS on `today` is left off and counted; it stays in manual.json,
    `manual.py worklist` lists it, and `manual.py recheck` puts it back the day
    somebody sees it open.

    A CAPTURE WAITS TO BE READ AS A CRAWLED ROW WAITS (owner, 2026-12-23, the
    2026-12-08 rule). `hold_of(company id)` is the crawl's roles.hold_for and
    `read_in` the openings it reads as read in: out_of_scope saying "unread" leaves a
    capture off and appends its note to `held_rows` (dated `note_day`), so the nightly role
    review reads it like any role, and a reading in lets it back. With no `hold_of`
    nothing is held (a caller that asks only the scope rulings).

    A CAPTURE AT A COMPANY READ IN FULL TONIGHT IS LEFT OFF. A capture exists
    because no fetcher could read the company; once its feed is read, the
    feed is the employer's own word, and a captured posting that is not on it
    has closed. 25 such rows at Debtbook, EverDriven, Dominion and Fotokite
    were publishing as "found by hand on a page no fetcher can read" while
    their Greenhouse, Paylocity and BambooHR feeds were read every night
    (fourth review, 2026-10-08). They stay in manual.json; the count is said.

    A CAPTURE ANSWERS TO THE SAME SCOPE RULINGS AS A CRAWLED ROW. A ruling
    out of scope never reached one: SAP Concur's "SMB Premier" and Nearmap's
    "Enterprise Account Executive, Insurance" stayed on the board after the
    2026-10-27 SLED review ruled both B2B, because both were captured by
    hand. out_of_scope() is asked of every capture now, with its company's
    sled_only, exactly as main() asks it of a fetched row.

    A CAPTURE IS FILED WHERE ITS COMPANY IS FILED TONIGHT (2026-12-15). The
    name, sector and category stamped into manual.json are the company's as
    they stood the day it was captured, and nothing restamped them: six
    greehill captures published under "Parks & Rec / Park Ops & Safety Tech",
    a category schema.json no longer holds, and three of CourtReserve's sat
    under the category it had left. Each takes its organization's name,
    sector and category, as a crawled row takes its company's, so a desk move
    or a rename reaches a capture on the next build. ITS GROUPS FOLLOW THE
    ROLE RULE AS A CRAWLED ROW'S DO (review, 2026-12-15): "Its main group gets
    all roles; other groups get a role only when the job ad names that buyer".
    A capture is stamped with its company's `also` and filed by file_roles, as
    a crawled row whose description the board does not hold: it keeps a
    second sub-group of its main group, and another group only where its own
    title names that buyer (a capture keeps no ad text: manual_row drops it).
    With `also` None, CourtReserve's three captures left its second Parks &
    Rec sub-group's filter and EverDriven's twelve its Transportation one,
    where a crawled row of either stays.

    A CAPTURE WHOSE COMPANY HAS NO ORGANIZATION TONIGHT IS LEFT OFF, as a
    ruled-out company's are (ruled_out): it would publish under a company the
    board has no card for, filed where nobody restamps it. A desk merge
    re-points the dropped twin's captures to the survivor (admin.act_merge);
    any still left are counted and said.
    """
    manual_count = manual_dupes = retired = scoped = cut = elsewhere = unfiled = 0
    stale = waiting = 0
    today = today or dt.date.today()
    note_day = note_day or today.isoformat()
    sled = {o["id"] for o in orgs or [] if o.get("sled_only")}
    filed = {o["id"]: o for o in orgs or []}
    seen_ids = {p["id"] for p in postings}
    if man is None:
        return manual_count, manual_dupes
    full = read_in_full(orgs)
    for mp in man.get("postings", []):
        if mp.get("company_id") in full:
            retired += 1
            continue
        o = filed.get(mp.get("company_id"))
        if o is None:
            unfiled += 1
            continue
        # manual.py keys a hand-captured row company::title, which names
        # the opening rather than the requisition. Re-key it the same way
        # a fetched row is keyed, so "one id, one row" holds across both
        # sources. No org counting here: count_openings() below sees these
        # rows too, and doing it twice double-counted them.
        # A captured row is a title read off a page a fetcher cannot
        # enumerate, so there is no description behind it and derived()
        # reads that correctly as jd_seen false. The dict is copied whole
        # from manual.json, so it is also the one path by which a `jd` key
        # could ever ride into the public file - derived() rebuilds the
        # pay fields from scratch and the pop removes the text itself.
        # A capture is filtered when it lands (admin.act_capture), but only by
        # the rule as it stood that day: "Exciting opportunities await you."
        # and "Aira Tech Corp." were captured 2026-09-15 and published for
        # three weeks. So the build asks again, with today's rule - and with
        # the company's name tonight as well as the one stamped that day, as a
        # crawled row is asked with its company's (DebtBook is Monetary now).
        if roles.not_a_listing(mp.get("title") or "", o.get("name"), mp.get("company")):
            continue
        # NOT SEEN OPEN IN A MONTH: off the board until somebody re-checks it
        if manual.recheck_due(mp, today):
            stale += 1
            continue
        row = manual_row(mp)
        row["company"] = o.get("name") or row.get("company")
        row["sector"], row["category"] = o.get("sector"), o.get("category")
        row["also"] = o.get("also") or None
        file_roles([row])
        # HOLD UNTIL READ, as for a crawled row (2026-12-23; it was exempt until then,
        # "a person looked at the page", and a person copying titles off a mixed
        # company's page reads none of them as SLED). Asked in the crawl's order: a
        # ruling, federal and sled_only first; the giants' cuts below; then the wait.
        why = None
        if scope is not None or hold_of is not None:
            why = out_of_scope(row["title"], row["id"], row["opening_id"], scope or {},
                               row.get("company_id") in sled,
                               hold_of(row["company_id"]) if hold_of is not None else None,
                               read_in)
        if why and why != "unread":
            scoped += 1
            continue
        # A CAPTURE AT A LISTED GIANT IS KEPT SELLERS ONLY TOO: the cut follows
        # the company's id however its board is read (roles.giant_drops, the
        # owner's ruling of 2026-11-29), and a title captured by hand off the
        # page no fetcher can read was the one way round it
        if roles.giant_drops(row.get("company_id"), row["title"]):
            cut += 1
            continue
        # ...and a listed giant's posting captured under another company is the giant's
        # (roles.giants_posting over `giants`, the giant_boards): its own read carries it
        if roles.giants_posting(row.get("company_id"), row.get("url"), giants):
            elsewhere += 1
            continue
        if why == "unread":
            waiting += 1
            if held_rows is not None:
                note = held_note(o, row["id"], row["opening_id"], row["title"],
                                 mp.get("location") or "", row.get("url"), note_day,
                                 row.get("is_us"))
                # a capture's note, written afresh every build (never kept: note_waits)
                note["source"] = "manual"
                held_rows.append(note)
            continue
        # ONE ID, ONE ROW, across both sources. A captured posting is kept
        # because the fetcher could not read the company; when the fetcher
        # CAN read it, the same requisition arrives twice - once from
        # Greenhouse and once from the extension - under the same id, and
        # the site resolves a role by id, so every duplicate opened the
        # wrong row. 8 of everdriven's rows were doubled this way on
        # 2026-09-03. The fetched row wins; the capture stays in
        # manual.json, it is simply not counted twice.
        if row["id"] in seen_ids:
            manual_dupes += 1
            continue
        seen_ids.add(row["id"])
        postings.append(row)
        manual_count += 1
    if retired:
        print(f"  {retired} captured posting(s) left off: their company's own feed "
              f"was read in full and does not list them")
    if unfiled:
        print(f"  {unfiled} captured posting(s) left off: their company is not on this "
              f"board (merged away, removed, or not drawn tonight)")
    if stale:
        print(f"  {stale} captured posting(s) held: nobody has seen them open in "
              f"{manual.RECHECK_DAYS} days (manual.py worklist lists them; manual.py "
              f"recheck puts one back)")
    if waiting:
        print(f"  {waiting} captured posting(s) wait to be read, as a crawled role at "
              f"their company would (data/held_roles.json)")
    if scoped:
        print(f"  {scoped} captured posting(s) left off: out of scope (federal, "
              f"sled_only, or a scope ruling)")
    if cut:
        print(f"  {cut} captured posting(s) left off: a listed giant is kept to "
              f"sellers' titles (roles.giant_keeps)")
    if elsewhere:
        print(f"  {elsewhere} captured posting(s) left off: on a listed giant's own board, "
              f"which the giant's own read carries (roles.giants_posting)")
    return manual_count, manual_dupes


def date_captures(postings: list[dict], day: str) -> None:
    """A CAPTURE STARTS AT THE RUN'S DAY (2026-12-08), as a fetched row starts at tonight:
    `day` is the crawl's night, or the night of the crawl a redraw redraws.
    carry_first_seen then moves it to an earlier night the board listed it on. The day a
    person found it stays in `found_on` (manual_row)."""
    for p in postings:
        if p.get("source") == "manual":
            # never before the day a person found it (blind check of the fix, 2026-12-08)
            p["first_seen"] = max(day, p.get("found_on") or day)


def load_hq_employers() -> dict | None:
    """data/hq_employers.json (scripts/hq_employers.py), or None before HQ has ever answered."""
    p = DATA / "hq_employers.json"
    return json.loads(p.read_text()) if p.exists() else None


def hq_verified_now() -> dict:
    """{company_id: verified_since} to mark, saying so when a list on file
    is too old to mark anybody (the feed's log line only says "kept")."""
    doc = load_hq_employers()
    marks = hq_employers.verified(doc)
    if doc and doc.get("employers") and not marks:
        print(f"  SLED HQ verified employers: the list on file was read "
              f"{doc.get('read_at') or 'at an unknown time'}, more than "
              f"{hq_employers.STALE_DAYS} days ago - no company is marked until a read succeeds")
    return marks


def load_hq() -> dict | None:
    """data/hq_jobs.json (scripts/hq_jobs.py), or None before HQ has ever answered."""
    p = DATA / "hq_jobs.json"
    return json.loads(p.read_text()) if p.exists() else None


def hq_row(job: dict, c: dict) -> dict:
    """One job an employer posted on SLED HQ, in the board's row shape.

    Keyed like every other row - company::title, then a hash of the url and
    location - because the site, build_site and momentum read the company id
    off the front of a posting id; HQ's own id rides along as `hq_id`. The
    pay is the employer's own statement (source "employer", no `raw` quote to
    show), and jd_seen is true because the employer wrote the posting: a job
    with no pay on it is a job whose employer stated none. The description is
    not here - it never reached hq_jobs.json - and the apply url is HQ's, so
    an applicant from the board is counted as the board's.
    """
    title = ats.plain(job.get("title") or "")
    office = job.get("office") or None
    if office and not (office.get("city") or office.get("state")):
        office = None
    terr = job.get("territory") or {}
    territory = {"states": sorted(terr.get("states") or []), "region": terr.get("region"),
                 "stated": bool(terr.get("stated"))}
    if office:
        location = ", ".join(x for x in (office.get("city"), office.get("state")) if x)
    elif job.get("work_mode") == "remote":
        location = "Remote"
    else:
        location = ""
    comp = job.get("comp")
    if comp:
        comp = {"min": comp.get("min"), "max": comp.get("max"),
                "currency": comp.get("currency") or "USD", "period": comp.get("period"),
                "source": "employer", "raw": None}
    us = (office or {}).get("state") in roles.US_CODES or bool(territory["states"])
    return {"id": posting_id(c["id"], title, job["url"], location),
            "opening_id": opening_id(c["id"], title),
            "hq_id": job["id"], "source": "hq",
            "company": c.get("name"), "company_id": c["id"], "title": title,
            "family": job.get("family"), "quota_carrying": bool(job.get("quota_carrying")),
            "seniority": job.get("seniority"), "territory": territory, "office": office,
            "states": territory["states"], "region": territory["region"],
            "work_mode": job.get("work_mode") or "not stated", "location": location,
            "is_us": True if us else None, "jd_seen": True, "comp": comp,
            "comp_floor": (comp or {}).get("min"),
            "comp_period": comp.get("period") if comp else None,
            "posted": job.get("posted"), "url": job["url"],
            "sector": c.get("sector"), "category": c.get("category"),
            "also": c.get("also") or None}


def merge_hq(postings: list[dict], hq: dict | None, companies: list[dict],
             today: dt.date | None = None) -> tuple[int, int]:
    """Append SLED HQ's jobs to `postings`. Returns (added, dropped).

    hq_jobs.py refused what the feed should not have sent; this re-checks the
    two things that can change between that read and this build: the company
    can lose its website or leave the file, and a job can pass its closing
    date while HQ is not answering (a feed that is down keeps its jobs, so a
    closed one would otherwise stay listed for as long as HQ stays down).
    """
    if not hq:
        return 0, 0
    by_id = {c["id"]: c for c in companies}
    day = (today or dt.date.today()).isoformat()
    seen = {p["id"] for p in postings}
    added = dropped = 0
    for job in hq.get("jobs") or []:
        c = by_id.get(job.get("company_id"))
        if not c or not (c.get("website") or "").strip() \
                or (job.get("closes") and job["closes"] < day):
            dropped += 1
            continue
        row = hq_row(job, c)
        # An employer types its own titles, and "General Application" is a
        # talent pool whoever posts it - the same question as every other
        # path a title enters by (second review, 2026-10-08).
        if roles.not_a_listing(row["title"], c.get("name")):
            dropped += 1
            continue
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        postings.append(row)
        added += 1
    return added, dropped


def history_first_seen(history: pathlib.Path | None = None) -> tuple[dict, dict]:
    """({posting id: first snapshot night}, {company id: first snapshot night}).

    The previous board alone is not enough to carry a date. A posting that
    left the board and came back - hidden by sled_only from 09-10 to 10-08,
    or behind a board that failed to read - was dated the night it returned:
    Granicus printed "first read here 1 day ago" over postings in our
    snapshots since 08-24 (launch audit 2, 2026-10-09). Exact ids only: the id
    holds the title, url and place, so a match is the same posting. A title
    that merely recurs is not. (carry_first_seen also matches a posting whose
    address names it - a ClearCompany posting's job id, an Eightfold
    posting's position id - on the address and place alone, under each way
    they have been written: see there.)

    `history` defaults to HISTORY as it stands when CALLED: a default bound at
    import kept reading the real data/history inside the suite's sandbox.
    """
    history = HISTORY if history is None else history
    by_id: dict = {}
    by_co: dict = {}
    for f in sorted(history.glob("*.json")):
        try:
            snap = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        day = snap.get("date") or f.stem
        for i in snap.get("ids") or []:
            if not isinstance(i, str):
                continue
            if day < by_id.get(i, "9999"):
                by_id[i] = day
            co = i.split("::")[0]
            if day < by_co.get(co, "9999"):
                by_co[co] = day
    return by_id, by_co


def sellers_before(today: str, history: pathlib.Path | None = None,
                   hiring: pathlib.Path | None = None) -> set:
    """Companies with a quota-carrying title on any record before `today`.

    Both records count: the board's own snapshots (data/history, ids carry
    the title) and the per-company hiring record (data/hiring_history, kept
    since 08-16). The home banner said "First seller req we have ever
    recorded at Urban SDK" from today's board alone, and hiring_history had
    the same two titles on 08-17 (launch audit 2, 2026-10-09). Read when
    called, like history_first_seen.
    """
    history = HISTORY if history is None else history
    hiring = (DATA / "hiring_history") if hiring is None else hiring
    seen: set = set()
    for f in sorted(history.glob("*.json")):
        if f.stem >= today:
            continue
        try:
            ids = json.loads(f.read_text()).get("ids") or []
        except (OSError, json.JSONDecodeError):
            continue
        for i in ids:
            parts = i.split("::") if isinstance(i, str) else []
            if len(parts) >= 2 and parts[0] not in seen:
                title = "::".join(parts[1:-1]) if len(parts) >= 3 else parts[1]
                if roles.is_quota_carrying(title):
                    seen.add(parts[0])
    for f in sorted(hiring.glob("*.json")):
        if f.stem >= today:
            continue
        try:
            cos = json.loads(f.read_text()).get("companies") or {}
        except (OSError, json.JSONDecodeError):
            continue
        for cid, rec in cos.items():
            if cid in seen or not isinstance(rec, dict):
                continue
            if any(isinstance(r, dict) and roles.is_quota_carrying(r.get("title") or "")
                   for r in rec.get("roles") or []):
                seen.add(cid)
    return seen


def mark_seller_debut(orgs: list[dict], postings: list[dict], today: str,
                      before: set) -> None:
    """`seller_debut` on a company whose first seller req on any record is
    one first seen `today`. The banner claims a debut only where this is set;
    absent means "not a debut, or not known to be one"."""
    fresh = {p.get("company_id") for p in postings
             if p.get("quota_carrying") and p.get("first_seen") == today}
    for o in orgs:
        o.pop("seller_debut", None)
        if o.get("id") in fresh and o["id"] not in before:
            o["seller_debut"] = True


def mark_read_since(orgs: list[dict], postings: list[dict], by_co: dict) -> None:
    """`read_since` on a company whose postings start later than our record.

    The company page says "we have only been reading this board for N days"
    from its postings' dates, and a company whose older postings have closed
    looks newly read. Set only where the snapshots go back further, so it
    costs nothing on the rest, and removed where they do not.
    """
    first: dict = {}
    for p in postings:
        t, c = p.get("first_seen"), p.get("company_id")
        if t and c and t < first.get(c, "9999"):
            first[c] = t
    for o in orgs:
        o.pop("read_since", None)
        since = by_co.get(o.get("id"))
        if since and o.get("id") in first and since < first[o["id"]]:
            o["read_since"] = since


def _address(url) -> str:
    """A url as same_link() compares it: no fragment, no trailing slash, the
    scheme and host in lower case. Two spellings of one list page are one."""
    try:
        u = urllib.parse.urlsplit(str(url or "").strip())
    except ValueError:
        return ""
    if not u.netloc:
        return ""
    return urllib.parse.urlunsplit((u.scheme.lower(), u.netloc.lower(),
                                    u.path.rstrip("/"), u.query, ""))


def board_addresses(companies: list) -> dict:
    """{company id: the addresses that are its BOARD, never one posting}: its
    public board link (board_url), a careers page it is read from (an html
    ref) and its website. A row with no address of its own is written with
    the board's (main(): `j.get("url") or board_url(c)`), so on a company with
    one role that link is unique on the board and still names no job: the
    role that closed and the one that opened would share it. same_link()
    never matches on one of these."""
    out: dict = {}
    for c in companies:
        ref = (c.get("ats") or {}).get("ref")
        urls = [board_url(c), c.get("website"), ref if isinstance(ref, str) else None]
        out[c["id"]] = {a for a in (_address(safe_url(u)) for u in urls if u) if a}
    return out


def same_link(postings: list[dict], prev_postings: list[dict], boards: dict) -> dict:
    """{tonight's posting id: last night's row} where the two are ONE job
    link at one company under two ids (carry_first_seen's last fallback).

    AN EDITED TITLE OR A REORDERED PLACE LIST MINTS A NEW ID (posting_id
    hashes the title, the address and the place), and matched on ids alone
    the posting was dated tonight: shown as new on the front page and mailed
    again. Measured on the nightly boards of 2026-12-16 to 12-23: of 536
    postings dated that night, 52 had the same company and the same job link
    as a posting on the board the night before - 33 title edits, 16 place
    changes, 3 both, 13 of them sellers. Tyler Technologies' "Account
    Executive" (first seen 12-10) was re-dated 12-22 when its ten places
    came back in another order.

    Matched only where the link can name one job and nothing else:
      - the same company, and the same address (_address);
      - the address is not the company's board, careers page or website
        (board_addresses): a row with no link of its own carries the board's;
      - exactly ONE posting at the company has it on each night. Workable
        answers six cities with one requisition address, Rippling's rows
        link to the list: those are never matched;
      - last night's id is not on tonight's board (it would be the same row);
      - neither row is a hand capture or an HQ job, which are dated by their
        own rules (date_captures, merge_hq).
    THE ID IS NOT CHANGED: tonight's row keeps the id it was minted with, so
    a saved role or shared link to the old id still breaks (that needs an
    alias map and is a separate change). Only the dates follow the link."""
    def by_link(rows) -> dict:
        seen: dict = collections.defaultdict(list)
        for p in rows:
            a = _address(p.get("url"))
            if a and p.get("company_id"):
                seen[(p["company_id"], a)].append(p)
        return seen
    was, now = by_link(prev_postings), by_link(postings)
    tonight = {p.get("id") for p in postings}
    out: dict = {}
    for (cid, a), rows in now.items():
        old = was.get((cid, a)) or []
        if len(rows) != 1 or len(old) != 1 or a in (boards.get(cid) or ()):
            continue
        p, q = rows[0], old[0]
        if q.get("id") in tonight or not q.get("first_seen"):
            continue
        if {p.get("source"), q.get("source")} & {"manual", "hq"}:
            continue
        out[p["id"]] = q
    return out


def carry_first_seen(postings: list[dict], prev_postings: list[dict],
                     nights: dict | None = None, cards: dict | None = None,
                     boards: dict | None = None) -> dict:
    """Give every posting the earliest first_seen the previous board, or any
    snapshot in `nights` ({id: night}, from history_first_seen), held for it.
    `cards` ({posting id: card}, main() fills it from the rows) is the text
    a careers page's card read for an Eightfold posting (ats.eightfold_card),
    from which the places its html rows were written with are tried.

    A JOBSCORE POSTING IS ALSO KNOWN BY ITS 22-CHARACTER JOB ID, within its
    company: its id hashes its whole address (posting_id), the account's
    slug and the title's slug in it, so a company renaming its JobScore
    account, or JobScore writing the title's slug anew, gives the same
    posting a new id - and, matched on ids alone, a new first-seen day on
    the night of the rename (blind review of 2026-11-24). The job id carries
    the day across. (The id itself still moves: keyed on the job id instead,
    ImageTrend's 7 postings on the board would all have moved ids the night
    their company moved from html to jobscore.)

    AND, LAST, BY ITS JOB LINK (2026-12-24), where `boards` is given
    (board_addresses; the crawl gives it, a redraw has no new ids to match):
    a posting no id, job id or posting key matched takes the dates of last
    night's posting at the same company with the same link (same_link, which
    says when a link names one job).

    Returns {tonight's id: last night's row} for those AND FOR THE POSTINGS OF
    A BOARD THAT CHANGED HANDS (merged review, 2026-12-24: the day followed them
    to the company that took the board over and `waited_since` did not, so a role
    let in from waiting counted as one its new holder had just opened), so
    carry_waited_since carries `waited_since` the same way."""
    prev, legacy, jobs, named, passed = {}, {}, {}, {}, {}
    handed: dict = {}                          # the rest of the id -> the holder's row
    linked = same_link(postings, prev_postings, boards) if boards is not None else {}
    for p in prev_postings:
        seen = p.get("first_seen")
        if not seen:
            continue
        if p["id"] not in prev or seen < prev[p["id"]]:
            prev[p["id"]] = seen
        # A BOARD THAT CHANGED HANDS (2026-12-24, open problem co-takeover-remails): the
        # holder of a shared board leaves the file and the company that follows it reads
        # the same board, so each posting comes back under that company's id - the same
        # title, address and place (posting_id hashes the address and the place after the
        # company) with the company half changed. Matched on ids alone it was dated the
        # night of the change and every twice-weekly and weekly digest mailed a seller the
        # board had shown for weeks again as new. The rest of its id carries the day across
        # (quick_rebuild.takeover carries it the same way for the redraw).
        cid = p.get("company_id")
        if cid and p["id"].startswith(cid + "::") and p["id"] != opening_id(cid, p.get("title")):
            rest = p["id"][len(cid) + 2:]
            if rest not in passed or seen < passed[rest]:
                passed[rest] = seen
                handed[rest] = p
        job = ats.jobscore_posting(p.get("url"))
        if job:
            key = (p.get("company_id"), job[1])
            if key not in jobs or seen < jobs[key]:
                jobs[key] = seen
        # THE SAME POSTING UNDER ANOTHER READER (2026-11-24). A company moved
        # from its careers page (type html) to its board's own reader is read
        # again posting by posting, and the id - its url and its place - is
        # not what the page gave: Rehrig Pacific's html rows are
        # ?noheader=False&jobId=<id> with no place, the ClearCompany reader's
        # ?jobId=<id> in Kenosha, WI. Tyler Technologies' 129 postings were
        # all dated the night it moved to its Jobvite feed (11-24). Where the
        # address names the posting itself (posting_key: the vendor's own job
        # id), the same company's posting under that key is the same posting,
        # whatever its place reads now, and keeps the earliest date held for it.
        key = posting_key(p.get("url"))
        if key and p.get("company_id"):
            k = (p["company_id"], key)
            if k not in named or seen < named[k]:
                named[k] = seen
        # Rows written before ids carried a requisition discriminator have
        # id == company::title exactly. Without this fallback the very
        # first run under the new scheme matches nothing, resets every
        # first_seen to today, and the site reports 4,242 roles as posted
        # this morning. It retires itself: once a board has been written
        # with discriminated ids, no row takes this branch again.
        # The oldest date wins: the old id was shared by up to 93 rows, and
        # the opening has been open since the earliest of them appeared.
        if p["id"] == opening_id(p.get("company_id"), p.get("title")):
            if p["id"] not in legacy or seen < legacy[p["id"]]:
                legacy[p["id"]] = seen
    by_address = None
    for p in postings:
        was = prev.get(p["id"]) or legacy.get(p.get("opening_id"))
        exact = bool(prev.get(p["id"]))      # the capture guard below reads only this match
        if not was:
            job = ats.jobscore_posting(p.get("url"))
            was = jobs.get((p.get("company_id"), job[1])) if job else None
        if not was and p.get("company_id"):
            key = posting_key(p.get("url"))
            was = named.get((p["company_id"], key)) if key else None
        if not was and p.get("company_id") and str(p.get("id", "")).startswith(p["company_id"] + "::"):
            rest = p["id"][len(p["company_id"]) + 2:]
            was = passed.get(rest)
            if was:
                linked[p["id"]] = handed[rest]
        # the same job link under a new id (same_link): a title edited, a
        # place list reordered. Last, so every narrower match above wins.
        if not was and p.get("id") in linked:
            was = linked[p["id"]].get("first_seen")
        # A CAPTURE IS DATED THE FIRST NIGHT A CRAWL LISTED IT (2026-12-08). A redraw draws a
        # new capture under the night of the crawl it redraws, and the review's redraw runs
        # after that night's digest has gone out, so carried from that board a capture found
        # after the digest kept a date every window had passed: 143 of the 263 in manual.json
        # reached no daily digest. A capture's date off the last board counts once a
        # snapshot, the crawl's own record of what it listed, holds it; until then the crawl
        # dates it tonight. The day a person found it is `found_on`. Only the exact-id match
        # off the last board: a date carried by the JobScore job id, the posting key or the
        # legacy id follows a posting the board listed under another id, and dropping it
        # mailed that posting again as new (blind check of the fix, 2026-12-08).
        if exact and was and nights is not None and p.get("source") == "manual" and p["id"] not in nights:
            was = None
        # a snapshot only ever moves a date EARLIER, never past one held
        night = (nights or {}).get(p["id"])
        # ...AND ON AN EARLIER NIGHT (blind verification, 2026-11-25). A
        # snapshot keeps a posting's id alone, hashed from its address as the
        # reader of that night wrote it, so one the careers page showed on an
        # earlier night but not on the previous board was dated the night of
        # the move: Rehrig's careers page showed 8-10 of its 115 postings a
        # night, 30 of the 115 are in the snapshots under their html ids and 8
        # were on the board of 11-24, so 22 were re-dated. A ClearCompany
        # posting is looked up under every address it has been written as
        # (ats.clearcompany_posting_forms), with no place or its own, by the
        # company and the address's hash: the address names the job, so
        # whatever its title read then (Rehrig retitles), it is the same
        # posting. Another job, or another company, is another hash.
        # (and a Phenom posting under the address both readers write it as,
        # with no place - the html reader's - or its own: 2026-11-27)
        # So is an Eightfold posting (ats.eightfold_posting_forms), whose html rows
        # glued the place and the department to the title, and on Eightfold's
        # own careers page "Posted N days ago" too, so its html id moved every
        # night (blind review of the reader, 2026-11-27: of 30 sampled
        # postings, 11 would have taken a later day than the snapshots held).
        # AND UNDER EVERY PLACE THE HTML ROW CAN HAVE WRITTEN (second blind
        # review, 2026-11-27): UKG's html rows wrote 'Remote' (147 of its 476)
        # or the place, department and way of working glued (172: 'Noida,UP,
        # India Accounting/Finance Hybrid'), which no place tried here matched,
        # so 11 of 30 sampled open postings were still re-dated. The card the
        # careers page drew is rebuilt from the feed (`cards`), and the place
        # is looked up as each way the html reader could have split it off
        # (ats.eightfold_html_places): of the 63 open UKG and Eightfold
        # postings read on 11-23 and 11-27 that a board or snapshot held
        # earlier, 57 keep the earliest night held, none an earlier one. A
        # card that read otherwise on a night (a place added, a title edited)
        # matches that night only where its place still does (3 keep a later
        # night), and the snapshots of 08-18 to 08-22, written before ids
        # carried an address, hold none to match (3 first seen on one of those
        # nights keep a later one).
        cc = ats.clearcompany_posting_forms(p.get("url")) if nights else []
        ph = [] if cc or not nights else ats.phenom_posting_forms(p.get("url"))
        ef = [] if cc or ph or not nights else ats.eightfold_posting_forms(p.get("url"))
        forms = cc or ph or ef
        places = ["", p.get("location") or ""]
        if ef:
            places += ats.eightfold_html_places((cards or {}).get(p.get("id")))
        if forms and by_address is None:
            by_address = _nights_by_address(nights)
        for form in forms:
            for loc in dict.fromkeys(places):
                n = by_address.get((p.get("company_id"), posting_disc(form, loc)))
                if n and (not night or n < night):
                    night = n
        # ...AND A PHENOM POSTING WHOSE TITLE THE HTML READER CUT (blind review
        # of 2026-11-27): it wrote the tail of a long title as the place -
        # Conduent's 'Medical Services Specialist with Czech and English
        # Language (100%' in 'Remote)', on the snapshots since 2026-08-26 and
        # open still - so its snapshot id is neither place above. Each cut of
        # the reader's own title at a space is looked up as that night's exact
        # id: the company, the head as the title, the address and the tail as
        # its place (ats.phenom_title_cuts). The address names the job, so
        # another job or company is another id.
        if forms and ats.phenom_posting_key(p.get("url")) and p.get("company_id"):
            for head, tail in ats.phenom_title_cuts(p.get("title")):
                for form in forms:
                    n = nights.get(posting_id(p["company_id"], head, form, tail))
                    if n and (not night or n < night):
                        night = n
        if night and (not was or night < was) and night < (p.get("first_seen") or "9999"):
            was = night
        # (A capture kept its own date when that was earlier, for the role page's "found by
        # hand on <date>": EverDriven's capture of 09-02 was printing 09-03, the night a
        # fetcher first read it, fourth review 2026-10-08. The page prints `found_on` now.)
        if was:
            p["first_seen"] = was
    return linked


def carry_waited_since(postings: list[dict], prev_postings: list[dict], notes: list,
                       linked: dict | None = None) -> None:
    """`waited_since` (2026-12-08): the earliest night the board read a posting WHILE IT
    WAITED (data/held_roles.json), where that is before the night it first showed
    (first_seen). The alerts mail by first_seen, the night a role first shows; momentum's
    rule 7 reads the earlier of the two, so a role let in from waiting is not counted as
    one its company just opened. Set where it is earlier than first_seen, else removed.

    A posting the last board holds keeps that board's (a row's dates never move after it
    is drawn, so the crawl and a redraw agree). One it does not takes the earliest of
    `notes` (the previous file's notes and `let_in` entries, each standing for its whole
    opening: by posting id, and by company + opening) and of the last board's
    `waited_since` for its opening. build_site strips it from the public copy.

    `linked` is carry_first_seen's {tonight's id: last night's row} for a posting
    that is last night's under a new id (same_link, or a board that changed hands):
    it is held as that row was,
    or a role let in from waiting whose title is then edited would lose the night
    it first waited with its old id and count as one its company just opened."""
    held = {p.get("id"): p.get("waited_since") for p in prev_postings if p.get("id")}
    for new_id, old in (linked or {}).items():
        held.setdefault(new_id, old.get("waited_since"))
    by_id: dict = {}
    for r in notes:
        s = r.get("first_seen")
        if s and r.get("id") and s < by_id.get(r["id"], "9999"):
            by_id[r["id"]] = s
    by_opening = opening_since(notes)
    for p in prev_postings:
        k, s = (p.get("company_id"), p.get("opening_id")), p.get("waited_since")
        if k[0] and k[1] and s and s < by_opening.get(k, "9999"):
            by_opening[k] = s
    for p in postings:
        if p.get("id") in held:
            w = held[p["id"]]
        else:
            w = min(filter(None, (by_id.get(p.get("id")),
                                  by_opening.get((p.get("company_id"), p.get("opening_id"))))),
                    default=None)
        if w and w < (p.get("first_seen") or ""):
            p["waited_since"] = w
        else:
            p.pop("waited_since", None)


def first_read(p: dict) -> str | None:
    """The earliest night this board read a posting, shown or waiting: the earlier of
    first_seen and waited_since (carry_waited_since)."""
    return min(filter(None, (p.get("first_seen"), p.get("waited_since"))), default=None)


def _nights_by_address(nights: dict) -> dict:
    """{(company id, posting_disc): first night} from history_first_seen's
    {id: night}, an id being company::title::posting_disc: what a snapshot
    keeps of a posting's address and place, whatever its title."""
    out: dict = {}
    for i, day in nights.items():
        k = (i.split("::", 1)[0], i.rsplit("::", 1)[-1])
        if day < out.get(k, "9999"):
            out[k] = day
    return out


def fill_geography(postings: list[dict]) -> None:
    """Territory, office and work mode for the rows that predate them."""
    for mp in postings:
        if "territory" not in mp:            # manual entries predate these fields
            g = roles.geography(mp.get("location", ""), mp.get("title", ""))
            mp.update(seniority=roles.seniority(mp.get("title", "")),
                      territory=g["territory"], office=g["office"],
                      states=g["territory"]["states"],
                      region=g["territory"]["region"], work_mode=g["work_mode"])


def drop_identical(postings: list[dict]) -> list[dict]:
    """The rows, with byte-identical duplicates removed (first kept)."""
    # Byte-identical duplicate rows are a fetcher stutter, not two jobs.
    # Rows that DIFFER - one title across 93 locations - are real and stay;
    # each now carries its own id, and posting_id() is derived from the url and
    # location, so two rows that would collide on an id are identical in every
    # other field too and one of them is dropped right here.
    unique, seen_rows = [], set()
    for mp in postings:
        key = json.dumps(mp, sort_keys=True)
        if key in seen_rows:
            continue
        seen_rows.add(key)
        unique.append(mp)
    return unique


def logos_manifest() -> dict:
    """{company id: file extension} for every logo on file, sorted by id."""
    # which companies have a logo on file, and in what format. The page
    # needs the extension to build the src, and a manifest is cheaper than
    # 2,100 speculative requests that mostly 404.
    #
    # SORTED. glob() returns files in whatever order the filesystem keeps
    # them, so the same logos wrote a differently ordered board.json on the
    # CI runner and on a laptop, and a redraw could never be byte-identical
    # to the crawl before it. The files are walked in order too, so if one
    # id ever did have two files the same one would win on every machine.
    logos = {}
    ldir = ROOT / "assets" / "logos"
    if ldir.exists():
        for f in sorted(ldir.glob("*.*")):
            logos[f.stem] = f.suffix.lstrip(".")
    return dict(sorted(logos.items()))


def cities_manifest() -> dict:
    """{city key: [lat, lon]} for every city that geocoded."""
    # Coordinates for the cities the board names, so "within 50 miles" can be
    # answered in the page. Shipped INSIDE board.json rather than as a second
    # file: the site is one fetch by design, and a filter that depends on a
    # request that might not land is a filter that silently returns nothing.
    #
    # Only cities that RESOLVED are emitted. geocode_cities.py stores a failure
    # as lat null, and a null must never reach the page: a city at no
    # coordinate is not a city at 0,0, and the distance filter has to be able
    # to tell "far away" from "we do not know where this is".
    cities = {}
    cpath = DATA / "cities.json"
    if cpath.exists():
        try:
            for key, v in json.loads(cpath.read_text()).items():
                if v.get("lat") is not None and v.get("lon") is not None:
                    cities[key] = [v["lat"], v["lon"]]
        except (json.JSONDecodeError, OSError, TypeError):
            cities = {}
    return cities


def load_catalogue() -> list:
    """data/conferences.json's catalogue rows, or [] when there is none."""
    # WHERE THESE COMPANIES WERE FOUND. 1,129 of them carry a conference
    # source tag - over half the map came off exhibitor lists - and until now
    # that was only visible as "exhibited at IACP 2026" buried in a
    # description. For a seller it is the more useful cut: which event puts
    # the most hiring govtech vendors in one room is a travel-budget question
    # with a real answer.
    #
    # EVERY conference in the catalogue ships, not only the ones a sweep has
    # touched. This filtered to swept-or-found and showed 36 of 118, which
    # turns a catalogue into a progress report on our own sweeping. The point
    # of the tab is to be the list of govcon events that does not otherwise
    # exist in one place; an event we have not mined yet is still an event,
    # and "0 companies found" is a fact about US, not about the conference.
    #
    # Counts come from the company records, never from the catalogue's own
    # claims: a swept event that yielded nothing shows zero rather than
    # inheriting a number from somewhere else.
    cpath = DATA / "conferences.json"
    if not cpath.exists():
        return []
    try:
        return json.loads(cpath.read_text()).get("conferences", [])
    except (json.JSONDecodeError, OSError):
        return []


def board_totals(postings: list[dict], groups: dict) -> dict:
    """board.json's `totals`: openings counted from `groups`, rows beside them."""
    # Everything below counts OPENINGS - see opening_id(). The row counts are
    # still here, named *_postings, because "advertised in 607 postings" is the
    # sentence that makes 470 checkable.
    fam_totals = collections.Counter(rows[0].get("family") or "other"
                                     for rows in groups.values())
    # EVERY GROUP AN OPENING IS FILED UNDER, as the board's own sector filter
    # and home's department cards count it (inSector): its main group, and an
    # extra group where its ad names that buyer (file_roles). An opening can
    # count in two, so these add up to more than `openings` and must never be
    # printed as a split of it. Counting the main group alone showed one
    # number here and another on the department card for the same sector.
    sector_totals = collections.Counter(
        sec for rows in groups.values()
        for sec in dict.fromkeys(s for p in rows for s in placements.filing_sectors(p)))
    # Where the pay numbers came from. "ats" is the board's own field, "text" is
    # salary.py reading it out of the description - a weaker claim, and the site
    # should be able to say which it is showing rather than presenting both as
    # equally settled.
    pay_source = collections.Counter(p["comp"]["source"] for p in postings
                                     if p.get("comp"))
    return {
        # rows: one per advertisement, which is what the board lists
        "postings": len(postings),
        "quota_carrying_postings": sum(1 for p in postings if p["quota_carrying"]),
        # openings: one per (company, title), which is what it counts.
        # us/non_us count an opening if ANY of its rows says so, so an
        # opening advertised on both sides of a border appears in both.
        "openings": len(groups),
        "quota_carrying": sum(1 for rows in groups.values()
                              if any(p["quota_carrying"] for p in rows)),
        "us": sum(1 for rows in groups.values()
                  if any(p["is_us"] is True for p in rows)),
        "non_us": sum(1 for rows in groups.values()
                      if any(p["is_us"] is False for p in rows)),
        "families": dict(fam_totals), "sectors": dict(sector_totals),
        # What the site can honestly say on screen about pay coverage.
        #
        # These four do NOT partition the board and must not be presented as
        # if they do. A posting can state pay without our ever having read a
        # description (Breezy publishes the range in the list response and no
        # description at all), and a posting we read in full very often
        # states no pay. The only safe readings are the direct ones: this
        # many rows carry a figure, this many rows we never read. Everything
        # else - above all "the rest pay nothing" - is invented.
        "pay_stated": sum(1 for rows in groups.values()
                          if any(p.get("comp") for p in rows)),
        "pay_stated_postings": sum(1 for p in postings if p.get("comp")),
        "pay_source": dict(pay_source),
        "jd_read_postings": sum(1 for p in postings if p.get("jd_seen")),
        "jd_unread_postings": sum(1 for p in postings if not p.get("jd_seen")),
    }


def board_payload(generated: str, orgs: list[dict], postings: list[dict],
                  groups: dict, companies: list, crawl_stats: dict,
                  manual_count: int, manual_dupes: int) -> dict:
    """board.json, in the key order the site has always been handed.

    `crawl_stats` is the run's own {"unreadable", "rendered"}; boards_read
    and coverage are set by the caller once they are known.

    Every posting's location is cut to what a posting ships
    (published_location) here, where the crawl AND quick_rebuild's redraw
    both hand their rows: a row stored before the cut existed is put right
    by the next redraw, without a crawl. Idempotent; ids are not touched.
    """
    for p in postings:
        if isinstance(p, dict) and isinstance(p.get("location"), str):
            p["location"] = published_location(p["location"])
    # each row's groups, by the owner's role rule - here, where the crawl and
    # a redraw both hand their rows, and before the totals count them
    file_roles(postings)
    return {
        "generated": generated,
        "logos": logos_manifest(),
        "cities": cities_manifest(),
        "conferences": conference_rows(load_catalogue(), orgs, companies),
        # BOARDS WE ACTUALLY READ, not companies we hold. Counted in the
        # summary loop above; see the long note at the increment for what
        # "read" means and which three lines can lie about it. Declared here
        # only so the key's order in the payload is stable.
        #
        # TWO WRONG ANSWERS BEFORE THIS ONE, and the comment that used to
        # stand here argued at length for the second of them:
        #
        #   len(companies) - every company on file. The public page printed
        #   2,113 under "boards read this run", directly above a table saying
        #   950 of those are blocked, absent or never probed.
        #
        #   structured + page only, off the coverage split. Better arithmetic,
        #   same false claim: CLAUDE.md forbids adding those two by name,
        #   because `page only` is a worklist for capture rather than
        #   coverage. 866 of the 1,163 it reported are pages a fetcher mostly
        #   cannot enumerate.
        #
        # Both describe the MAP and label it the RUN. The run reads 337.
        "boards_read": None,
        "unreadable": crawl_stats["unreadable"],
        "rendered": crawl_stats["rendered"],
        "no_board_on_file": sum(1 for o in orgs if o.get("no_board_on_file")),
        "manual_postings": manual_count,
        "manual_already_fetched": manual_dupes,
        "totals": board_totals(postings, groups),
        # Where "Claim this page" starts: SLED HQ's claim page once it is
        # live, or null for this site's own /claim (hq_employers.CLAIMS_ON_HQ).
        "claim_at": hq_employers.claim_at(),
        "hq_post_at": hq_employers.POST_AT,
        # OLD GROUP NAMES -> NEW (schema.json `renamed`), for the page to read
        # a link, a saved search or a saved role made before a rename. Only
        # while there is one: an empty map leaves board.json as it was.
        **group_names.for_board(),
        "organizations": orgs,
        "postings": postings,
    }


def coverage_split(companies: list, orgs: list[dict], log: dict) -> dict:
    """The five-way coverage split, counted over the companies on file."""
    # THE FIVE-WAY SPLIT, on the board rather than only in a script nobody
    # runs. "839 of 1,722 monitored" was wrong in both directions for months
    # because it counted a careers page nothing can enumerate the same as a
    # Greenhouse API, and counted companies with no board at all as a gap.
    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    import coverage as _cov
    orgs_by_id = {o["id"]: o for o in orgs}
    split: dict = {}
    for c in companies:
        st = _cov.state(c, log.get(c["id"]), orgs_by_id.get(c["id"]))
        split[st] = split.get(st, 0) + 1
    return split


def detail_bodies(orgs: list[dict]) -> dict[str, str]:
    """{company id: the text of data/detail/<id>.json} for every company with news or a write-up."""
    out = {}
    for o in orgs:
        d = {k: o[k] for k in ("news", "profile") if o.get(k)}
        if d:
            out[o["id"]] = json.dumps(d, indent=1) + "\n"
    return out


def write_details(bodies: dict[str, str], detail_dir: pathlib.Path) -> None:
    """Write each detail file that changed and remove each one that is gone."""
    detail_dir.mkdir(exist_ok=True)
    for cid, body in bodies.items():
        f = detail_dir / f"{cid}.json"
        # only rewrite what changed, so a nightly build does not churn 1,062
        # files through git for a board whose news did not move
        if not f.exists() or f.read_text() != body:
            f.write_text(body)
    # a company that lost its last item must lose its file, or the page keeps
    # serving news that is no longer on the board
    for f in detail_dir.glob("*.json"):
        if f.stem not in bodies:
            f.unlink()


def strip_details(orgs: list[dict]) -> None:
    """Take news and the write-up off every org; they live in data/detail/."""
    for o in orgs:
        o.pop("news", None)
        o.pop("profile", None)


def giant_cut(c: dict, title: str, tally: dict) -> bool:
    """Is this row dropped because its company is a giant kept sales-family
    roles only? Counted in `tally` either way, for a listed giant alone.

    THE OWNER'S RULING OF 2026-11-29: the giants skip is lifted for the giants
    that sell to state and local government (roles.SLED_GIANTS, by id), and
    such a board is kept sales-family roles only - a posting that is not a
    SELLER'S (roles.giant_keeps: a title in a sales family that carries a
    number, which the family alone is not at a giant) never reaches the
    company's postings. Dropped HERE, where the board is read, so the role
    review, the board and the counts downstream only ever see the survivors;
    and counted, because a drop nobody counts is the "wrong out of scope"
    this crawl cannot see: a giant that lists 900 roles and keeps none says
    so every night (giants_cut_lines), and its card says it lists roles this
    board does not show (the caller counts the drops with the title filters').
    A company that is not listed is never touched."""
    cid = c.get("id")
    if not roles.sled_giant(cid):
        return False
    row = tally.setdefault(cid, [c.get("name") or cid, 0, 0])
    drop = roles.giant_drops(cid, title)
    row[2 if drop else 1] += 1
    return drop


def giants_cut_lines(tally: dict) -> list:
    """The nightly's words for what "sales-family roles only" took off the
    listed giants' boards: one total and a line a company, or nothing where
    no listed giant's board was read."""
    if not tally:
        return []
    kept = sum(k for _n, k, _d in tally.values())
    dropped = sum(d for _n, _k, d in tally.values())
    lines = [f"{dropped} posting(s) that are no seller's title dropped from {len(tally)} "
             f"giant(s) kept sales-family roles only (owner, {roles.SLED_GIANTS_RULING}); "
             f"{kept} kept for the role review:"]
    for name, k, d in sorted(tally.values(), key=lambda x: (-x[2], str(x[0]))):
        lines.append(f"   {str(name)[:26]:<26} kept {k:>4}, dropped {d}"
                     + ("   <- EVERY ROW DROPPED: no seller's title was read"
                        if d and not k else ""))
    return lines


def giant_label(gid: str) -> str:
    """The name a card gives a listed giant's board (on_giants_board): the owner's list."""
    return roles.SLED_GIANTS.get(gid, gid)


def add_on_giants_board(was, tally) -> dict | None:
    """A company's on_giants_board with `tally` ({giant's name: postings}) added, keys sorted
    as the crawl writes them, or None (the redraw and the takeover count as the crawl does)."""
    out = collections.Counter(was or {})
    out.update(tally or {})
    return dict(sorted((k, v) for k, v in out.items() if v)) or None


def giants_elsewhere_lines(tally) -> list:
    """The nightly's words for the listed giants' postings filed under another company and
    left off there (roles.giants_posting): one line, or nothing."""
    if not tally:
        return []
    return [f"{sum(tally.values())} posting(s) on a listed giant's own board left off under "
            f"another company (the giant's own read carries them): "
            + ", ".join(f"{name} {n} ({roles.SLED_GIANTS.get(g, g)}'s)"
                        for (name, g), n in sorted(tally.items(), key=lambda x: (-x[1], str(x[0]))))]


def jd_plan_lines(jc: dict) -> list[str]:
    """What the build says about the ads on file (jd_store.plan's counts). An
    ad that was NOT kept is said on its own line: one that still carried an
    address or a number after cleaning is refused rather than committed (a
    file holding it fails the repository's address check and stops the next
    night), and one the store raised on costs only itself - both would
    otherwise be a role page quietly saying "we do not have this ad"."""
    lines = [f"  {jc.get('marked', 0)} posting(s) have their ad on file (data/jd: "
             f"{jc.get('new', 0)} new, {jc.get('changed', 0)} changed, "
             f"{jc.get('dropped', 0)} gone with their job)"]
    leak, unfiled = jc.get("refused_leak", 0), jc.get("unfiled", 0)
    if leak or unfiled:
        lines.append(f"  {leak + unfiled} ad(s) NOT kept: {leak} still carried an address or a number after "
                     f"cleaning, {unfiled} could not be filed")
    return lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int)
    ap.add_argument("--company")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-render", action="store_true",
                    help="skip the browser fallback even if Playwright is installed")
    ap.add_argument("--details", action="store_true",
                    help="read the posting page on the boards that only "
                         "publish the description there (one extra request a "
                         "posting; read_descriptions.py does the same work a "
                         "bounded number a night). Off by default: the daily run must "
                         "not get slower, and the boards that hand the "
                         "description over in the list response are read either "
                         "way. GOVTECH_DOCK_JD_DETAILS=1 does the same thing.")
    ap.add_argument("--write-partial", action="store_true",
                    help="allow a --limit/--company run to overwrite the full board")
    ap.add_argument("--render-budget", type=float, default=1800,
                    help="seconds to spend on the browser fallback in total "
                         "(default 900). Rendering is sequential and costs "
                         "~27s a page, so an uncapped render phase can run "
                         "longer than the entire parallel fetch.")
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--page-reader", dest="page_reader", action="store_true",
                    help="read the html boards nothing else could with the "
                         "model-assisted page reader (scripts/page_reader.py). "
                         "OFF unless this flag AND PAGE_READER=1 AND an API "
                         "key are all present: it spends money")
    ap.add_argument("--page-reader-budget", dest="page_reader_budget",
                    type=float, default=900,
                    help="seconds the page reader may spend drawing pages in "
                         "a browser (default 900)")
    ap.add_argument("--page-reader-calls", dest="page_reader_calls", type=int,
                    help="model calls the page reader may make this run "
                         "(env PAGE_READER_MAX_CALLS; default 150)")
    ap.add_argument("--page-reader-usd", dest="page_reader_usd", type=float,
                    help="dollars the page reader may spend this run "
                         "(env PAGE_READER_MAX_USD; default 1.00)")
    a = ap.parse_args()

    # Only ever turned ON here. ats.py reads GOVTECH_DOCK_JD_DETAILS at import,
    # so writing False on the no-flag path would quietly override the env var
    # the owner set, and the flag he passed last would lose to the flag he
    # did not pass.
    if a.details:
        ats.FETCH_DETAILS = True

    companies = json.loads((DATA / "companies.json").read_text())
    on_file_ids = {c["id"] for c in companies}      # before --company or --limit narrows the run
    every_company = {c["id"]: c for c in companies}
    # A person's rulings on whether a posting belongs on this board at all.
    # Keyed by posting id (company::title), so a role that reposts under the
    # same title keeps its ruling and is not asked about twice.
    scope_path = DATA / "scope_decisions.json"
    scope = json.loads(scope_path.read_text()) if scope_path.exists() else {}
    # HOLD UNTIL READ (roles.hold_for; owner, 2026-11-30, every family since 2026-12-08):
    # how each company's unread roles wait, and a note of each one that does, for the daily
    # review (data/held_roles.json)
    profiles = scope_profiles()     # None: it will not read, and the crawl fails open
    read_in = read_in_ids()
    # each listed giant's own board, off the whole file (before --company narrows the run):
    # a posting on one filed under another company is the giant's (roles.giants_posting)
    giants_boards = roles.giant_boards(every_company.values())
    held_rows: list[dict] = []
    answered: set = set()           # companies whose board answered this run
    held_path = DATA / "held_roles.json"
    try:
        held_doc = json.loads(held_path.read_text()) if held_path.exists() else {}
        prev_notes = held_doc.get("roles") or []
        prev_let = held_doc.get("let_in") or []
    except (OSError, json.JSONDecodeError, AttributeError):
        prev_notes, prev_let = [], []
    # a NOTE keeps its date, and so does the note of a role let in that waits again before a
    # crawl draws it (never a row on the board: see the carry below)
    prev_first: dict = {}
    for r in prev_let + prev_notes:
        if r.get("id") and r.get("first_seen") and r["first_seen"] < prev_first.get(r["id"], "9999"):
            prev_first[r["id"]] = r["first_seen"]
    # ON A PROFILE FILE THAT WILL NOT READ, what already waits keeps waiting (roles.hold_for)
    noted: dict = collections.defaultdict(set)
    for r in prev_notes:
        noted[r.get("company_id")].add(r.get("opening_id"))

    def hold_of(cid):
        return roles.hold_for(cid, profiles, noted.get(cid) if profiles is None else None)
    if a.company:
        companies = [c for c in companies if c["id"] == a.company]
    if a.limit:
        companies = companies[:a.limit]

    today = dt.date.today().isoformat()
    postings, orgs, unreadable, rendered = [], [], 0, 0
    # one row per posting drawn from a board tonight, for jd_store.plan (the ads)
    jd_rows: list[dict] = []
    # {posting id: the careers page card a reader row says it reads}: what
    # carry_first_seen looks an earlier night up by (ats.eightfold_card)
    cards: dict = {}
    render_skipped = 0
    promoted = 0
    promoted_names: list[str] = []
    # careers pages that listed postings last night and read nothing tonight
    # (page_went_dark), named in the run summary
    pages_dark: list[str] = []
    # the CARRY_BOARDS whose failed read tonight showed their last whole read instead
    # (carried_read), named in the run summary
    carried: list[str] = []

    # Fetch in parallel. Sequentially, 362 boards plus renders took 71 minutes,
    # which does not fit a daily job. Most of that is waiting on sockets, so
    # concurrency is the whole fix. Rendering stays sequential afterwards: it is
    # heavy, and only a handful of pages need it.
    def read_board(c):
        kind = (c.get("ats") or {}).get("type")
        ref = (c.get("ats") or {}).get("ref")
        if kind in (None, "unknown") or ref is None:
            return c, [], None, True, False       # nothing on file to read

        def once():
            if kind == "html" and isinstance(ref, str):
                return ats.fetch_html_titles(ref)
            return ats.fetch(c["ats"])

        # A BOARD ON A HOST REFUSED THIS RUN IS NOT ASKED (2026-12-25, the
        # owner's "comply with cloudflare"): any step's 401, 403, challenge or
        # lasting 429 tonight (ats.refused_host, the run's file) leaves that
        # host alone, and the board is unread with the refusal as its error -
        # never a company with no jobs, never drawn. The addresses a ref names
        # are asked here (an html page, a host-shaped ref, an Oracle pod
        # before its '|', a Workday tenant); a slug's reader host is held by
        # ats itself, which raises RefusedEarlier before anything is sent.
        def refused_earlier():
            import re as _re
            if isinstance(ref, (list, tuple)) and len(ref) >= 2 \
                    and all(isinstance(x, str) for x in ref[:2]):
                urls = [f"https://{ref[0]}.{ref[1]}.myworkdayjobs.com/"]
            elif isinstance(ref, str) and ref.strip():
                head = ref.strip().split("|")[0]
                urls = [head] if head.startswith(("http://", "https://")) else \
                    [f"https://{head}/"] if _re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", head) else []
            else:
                urls = []
            for u in urls:
                why = ats.refused_host(u)
                if why:
                    return f"refused earlier this run: {ats.refusal_key(u)} ({why})"
            return ""

        # WHAT IS KEPT OF AN ERROR: its first `room` characters, except a
        # robots.txt that answered 5xx, which is kept whole. second_asks reads
        # the HOST out of that sentence to ask it once more at the end of the
        # pass, and the sentence is 32 characters plus the host: cut to 60 it
        # lost every host over 28 characters (20 behind "twice: "), so
        # careers.<company>.com and <tenant>.wd5.myworkdayjobs.com were
        # skipped with no log line (blind review, 2026-12-24; 35 of the 1,555
        # boards on file are at a host that long). Tested on the sentence, not
        # the exception's type: a reader that re-raises it in its own words
        # still names the host. (Only `ats` and `time` are in reach here: a
        # check runs this function on its own.)
        def kept(exc, room):
            said = str(exc)
            if "robots.txt on " in said and " answered HTTP 5" in said:
                return said[:300]
            return said[:room]

        # WHETHER THE BROWSER MAY DRAW IT: an html board whose plain read
        # FAILED, and never one whose plain read was REFUSED (2026-12-25, the
        # owner's "comply with cloudflare"). Every non-transient html error
        # used to go to the render pre-pass and the page reader's browser, a
        # 403 bot wall, a Cloudflare challenge and a 429 among them, so a site
        # that said no to the crawler was asked again by Chromium - the
        # "another door" Cloudflare's review asks us to close. A refusal
        # (render_fetch.refusal: robots.txt, HTTP 401/403/429, a challenge)
        # is the night's answer: the board is unread, never drawn. A page that
        # answered 200 and drew nothing without its scripts still is. (Imported
        # here, not above: a check runs this function on its own.)
        def drawable(exc):
            if kind != "html":
                return False
            try:
                import render_fetch as _rf
            except ImportError:
                return False
            return not _rf.refusal(exc)

        # ONE RETRY, AND ONLY FOR A TRANSPORT FAILURE. On 2026-08-26 this run
        # marked 64 boards unreadable against 18 the day before. 47 of the 64
        # were "network error" - a socket, not an answer - and Civica (89
        # postings), Career TEAM (64) and BibliU (51) all read perfectly when
        # retried by hand minutes later. Every one of them was about to be
        # published as a company with no jobs.
        #
        # A 404 is NOT retried. It is the board answering, and the answer is
        # that the slug is gone; asking twice wastes somebody's request and
        # changes nothing. The 16 of those in the same run are a real finding
        # that a retry would only have hidden more slowly.
        #
        # A 429 IS RETRIED TOO (2026-11-16). It is the board saying "not so
        # fast", not an answer about its jobs: Workday turned 39 boards away
        # with it in one crawl, and each was about to publish as a company
        # with no openings. The retry queues at the same gate, which holds it
        # until the server's backoff has passed (ats._back_off).
        #
        # BUT NEVER A 429 THAT IS A REFUSAL (2026-12-25, the owner's "comply
        # with cloudflare"): one whose Retry-After is longer than the gate
        # holds a host (exc.too_long) would be asked early, and one that came
        # again after its hold (exc.refusal) has said no. Nor a board whose
        # host was refused while this one waited.
        earlier = refused_earlier()
        if earlier:
            return c, [], earlier[:60], True, False
        try:
            return c, once(), None, True, False
        except Exception as exc:
            transient = ("network error" in str(exc) or "timed out" in str(exc).lower()
                         or isinstance(exc, ats.RateLimited))
            if isinstance(exc, ats.RateLimited) and (exc.too_long or exc.refusal):
                transient = False
            if not transient:
                return c, [], kept(exc, 60), True, drawable(exc)
            time.sleep(1.5)
            earlier = refused_earlier()
            if earlier:
                return c, [], f"twice: {earlier[:52]}", True, False
            try:
                return c, once(), None, True, False
            except Exception as exc2:
                return c, [], f"twice: {kept(exc2, 52)}", True, drawable(exc2)

    # Everything an org record reads that is not the company: shared-board
    # attribution (board_owners - a shared board is one board), claims, news,
    # the discovery log and manual.json's hand checks. Read once, up front.
    man = load_manual()
    companies, man, ruled = ruled_out(companies, man)
    on_file_ids -= set(ruled)         # a company a person ruled out of scope keeps no notes
    ctx = run_context(companies, man)
    owns, unowned = ctx["owns"], ctx["unowned"]

    # LAST NIGHT'S BOARD, read once and before any board is asked: who was
    # already unreadable on it and since when (unreadable_since), and further
    # down the dates every posting keeps (carry_first_seen). A file that will
    # not parse stops the crawl here, as it always did at the date carry: an
    # empty stand-in would date every posting tonight.
    prev_path = DATA / "board.json"
    prev_board = json.loads(prev_path.read_text()) if prev_path.exists() else {}
    prev_orgs = {o.get("id"): o for o in prev_board.get("organizations") or []}
    prev_night = str(prev_board.get("generated") or "")[:10] or None
    # {company id: postings its board listed on that board} (listed_last_night)
    had = listed_last_night(prev_board)
    # {posting id: the link it had} last night, waiting roles too (kept_ids)
    last_url = last_links(read_cache(), prev_let + prev_notes, prev_board.get("postings") or [])
    snapped = history_first_seen()
    snapped_own = {i for i, day in snapped[0].items() if day >= LINKS_MOVED}
    # THE LAST WHOLE READ of each board the owner chose to carry (CARRY_BOARDS): what
    # stands in for a read that fails tonight, and what a whole read tonight renews
    whole_reads = load_whole_reads()

    fetched = []
    with cf.ThreadPoolExecutor(max_workers=a.workers) as ex:
        for i, res in enumerate(ex.map(read_board, companies), 1):
            fetched.append(res)
            if i % 250 == 0:
                # flush: redirected stdout is block-buffered, so an unflushed
                # progress line is invisible for the whole run. A 57-minute
                # rebuild looked hung when it was working fine.
                print(f"  fetched {i}/{len(companies)}...", flush=True)
        # THE SECOND ASK, at the end of the pass and through the same door
        # (second_asks): an empty answer from a board that listed postings
        # last night, and a board a robots.txt 5xx kept out.
        asked_twice = second_asks(fetched, had, owns, read_board, each=ex.map)
    for line in second_ask_lines(asked_twice):
        print(line, flush=True)

    # ------------------------------------------------------------------
    # RENDER PRE-PASS. Two bugs lived in doing this inline, and both made the
    # board quietly wrong rather than slow.
    #
    # THE CLOCK STARTED BEFORE THE FETCH. render_started was set above the
    # forty-minute parallel fetch, so the "render budget" was mostly spent
    # fetching. On 2026-08-28 the run printed "rendered 10 board(s), 784s
    # spent" - of which perhaps eighty seconds was rendering. The budget was
    # never really a render budget at all. It starts here now.
    #
    # THE CUT-OFF LANDED IN THE SAME PLACE EVERY RUN. Rendering happened in
    # fetch order, so the same boards were rendered every day and the 564 past
    # the cut-off were never tried ONCE - not a backlog, a permanent blind
    # spot. Raising the budget only moves the cliff. Least-recently-attempted
    # first means any budget eventually reaches everything, and a board that
    # has never been tried goes to the front.
    # ------------------------------------------------------------------
    render_started = time.monotonic()
    rendered_rows: dict[str, list] = {}
    if not a.no_render and render_fetch is not None and render_fetch.available():
        attempts = _load_render_attempts()
        today = dt.date.today().isoformat()
        # (may_render: an html board whose plain read failed and was not
        # refused - read_board's drawable; a refused board is never drawn)
        wanted = [c for c, jobs, err, enumerable, may_render in fetched
                  if err and may_render and c["id"] not in owns]
        # Recent yielders first, then least recently attempted (render_order).
        yielded = recent_yielders(today)
        wanted = render_order(wanted, attempts, yielded)
        if wanted:
            first = sum(1 for c in wanted if c["id"] in yielded)
            rest = [c for c in wanted if c["id"] not in yielded]
            print(f"  {len(wanted)} board(s) want rendering; {first} showed postings in "
                  f"the last {YIELD_DAYS} nights and go first; oldest attempt among the "
                  f"rest {(attempts.get(rest[0]['id']) or 'never') if rest else '-'}",
                  flush=True)
        for c in wanted:
            if time.monotonic() - render_started >= a.render_budget:
                render_skipped += 1
                continue
            ref = (c.get("ats") or {}).get("ref")
            # Stamped BEFORE the attempt. A board that reliably crashes the
            # renderer would otherwise keep its place at the front of the
            # queue and block everything behind it, every run, forever.
            attempts[c["id"]] = today
            try:
                rendered_rows[c["id"]] = ats.plain_rows(
                    render_fetch.fetch_rendered(ref))
                rendered += 1
            except Exception:
                rendered_rows[c["id"]] = []
            if rendered and rendered % 10 == 0:
                print(f"  rendered {rendered} board(s), "
                      f"{time.monotonic() - render_started:.0f}s spent", flush=True)
        # A dry run reports; it does not move the queue on. Stamping here
        # would let `--dry-run` silently push boards to the back and hide them
        # from the next real build.
        if not a.dry_run:
            _save_render_attempts(attempts)

    # ------------------------------------------------------------------
    # THE PAGE READER (scripts/page_reader.py), for the html boards the plain
    # read and the browser both got nothing from: a careers page that lists
    # its roles as plain text, or says there are none, or lists nothing.
    #
    # OFF UNLESS THREE THINGS AGREE: --page-reader, PAGE_READER=1 and a key
    # (page_reader.enabled). With any one missing the module is not even
    # imported and this run is the run it always was. Never on a dry run: a
    # run that writes nothing must not spend.
    # ------------------------------------------------------------------
    page_reads: dict[str, dict] = {}
    if a.page_reader and not a.dry_run:
        import page_reader
        if page_reader.enabled(a.page_reader):
            # (never a board whose plain read tonight was REFUSED - an error
            # that read_board says may not be drawn: the reader would ask the
            # page again, plain and then in a browser. 2026-12-25, the
            # owner's "comply with cloudflare")
            unread = [c for c, jobs, err, enumerable, may_render in fetched
                      if (c.get("ats") or {}).get("type") == "html"
                      and isinstance((c.get("ats") or {}).get("ref"), str)
                      and c["id"] not in owns
                      and not (err and not may_render)
                      and not jobs and not rendered_rows.get(c["id"])]
            # THE READER DOES NOT END THE NIGHT. It is an addition to a crawl
            # that has already read every board; whatever goes wrong inside it
            # (its cache, a page, the model's door), the board is still built,
            # with what is ON FILE for those pages (page_reader.on_file: last
            # night's answers, not read tonight), never with the page-read
            # roles dropped for a night.
            try:
                page_reads = page_reader.read_boards(
                    unread, today=today,
                    budget=page_reader.caps_from(a.page_reader_calls, a.page_reader_usd),
                    draw_seconds=a.page_reader_budget, workers=a.workers,
                    on_file=companies)
            except Exception as exc:               # noqa: BLE001
                try:
                    page_reads = page_reader.on_file(unread, today=today, everyone=companies)
                except Exception:                  # noqa: BLE001
                    page_reads = {}
                print(f"  page reader: failed ({type(exc).__name__}); nothing read tonight, "
                      f"{len(page_reads)} answer(s) on file carried", flush=True)
        else:
            print("  page reader: --page-reader was passed, and PAGE_READER=1 "
                  "or the API key is missing; nothing read", flush=True)

    boards_read = 0
    # what each listed giant's board lost to "sales-family roles only"
    # (giant_cut): {company id: [name, rows kept, rows dropped]}, said below
    giants_cut = {}
    # a listed giant's posting filed under another company (roles.giants_posting), left off
    # there: {(company name, giant id): postings}, said below
    giants_elsewhere: collections.Counter = collections.Counter()
    # ...and by its JOB ID (2026-12-24): a page that embeds a giant's Greenhouse board
    # names no board of the giant's (<its own host>/careers?gh_jid=<id>), so the boards are
    # read again with the ids on every row the giant's own board listed tonight, before any
    # cut, and on its rows on file (the board and the notes), as the redraw reads them
    giant_rows = [{"company_id": c["id"], "url": j.get("url")}
                  for c, jobs, *_ in fetched if roles.sled_giant(c["id"])
                  for j in [*(jobs or ()), *rendered_rows.get(c["id"], ())] if isinstance(j, dict)]
    try:
        _prev_board = DATA / "board.json"
        giant_rows += (json.loads(_prev_board.read_text()).get("postings") or []
                       if _prev_board.exists() else [])
    except (OSError, json.JSONDecodeError, AttributeError):
        pass
    giants_boards = roles.giant_boards(every_company.values(), giant_rows + prev_notes + prev_let)
    for c, jobs, err, enumerable, may_render in fetched:
        # THE ANSWER OFF THE WIRE, taken before anything below can rewrite it.
        # Three separate lines in this loop set `err = None`, and only one of
        # them means the board answered us. See the boards_read count further
        # down, which is the only thing that reads this.
        fetch_err = err
        shared = c["id"] in owns
        # A WHOLE READ OF A BOARD THE OWNER CHOSE TO CARRY, kept for the night it fails
        # (CARRY_BOARDS). The rows as the fetcher gave them, before any rule below.
        if not shared:
            note_whole_read(whole_reads, c["id"], fetch_err, jobs, today)
        if shared:
            # Somebody else's board. Keep the company on the list with its real
            # state, and no postings: a shared board is one board.
            jobs, err = [], None
        kind = (c.get("ats") or {}).get("type")
        ref = (c.get("ats") or {}).get("ref")
        no_board = kind in (None, "unknown") or ref is None

        # What the pre-pass above got, if this board was one of its turns.
        # render_fetch reads the rendered DOM, not ats.fetch(), so those rows
        # have already been through plain_rows() there.
        if c["id"] in rendered_rows:
            jobs = rendered_rows[c["id"]]
            if jobs:
                err = None
        # WHAT THE PAGE READER READ, where it was this company's turn. Roles
        # it found on the page are this run's jobs, marked so every row says
        # who read it; they go through the same title, scope and family
        # rules as any other row below.
        page_read = None
        pr = page_reads.get(c["id"]) if not jobs and not shared else None
        if pr and pr["kind"] == "listings":
            jobs = ats.plain_rows([dict(r, read_by="page-reader")
                                   for r in pr["roles"]])
            if jobs:
                err = None
                page_read = {"kind": "listings", "on": pr["on"]}
        # A BOARD THAT WILL NOT ENUMERATE IS NOT A COMPANY WITHOUT JOBS. The
        # refresh pass renders these pages and stores what it finds, so when
        # enumeration comes back empty the role is often already on file with
        # a working url. Promote it - under the ownership guard, which is the
        # only thing standing between this and a parent's requisitions.
        #
        # Never for a company zeroed just above by the shared-board rule:
        # those jobs were removed on purpose because one board is one board,
        # and putting them back under the second name is the double count
        # that rule exists to prevent.
        # ...AND ON THE NIGHT IT FAILS, THAT READ'S ROWS IN PLACE OF A STORED ROLE, for
        # CARRY_DAYS days after it (carried_read). `err` is cleared as for a stored role:
        # there are roles to show. The failure is kept as read_failed below, beside the
        # night they were read (`carried_from`).
        carried_from = None
        if not jobs and not shared:
            rows, on = carried_read(whole_reads, c["id"], fetch_err, today)
            if rows:
                jobs, err, carried_from = rows, None, on
                carried.append(f"{c['name']} ({len(rows)} row(s) read whole on {on})")
        from_storage = False
        if not jobs and c["id"] not in owns:
            stored = _stored_roles_as_jobs(c)
            if stored:
                jobs = stored
                promoted += len(stored)
                promoted_names.append(f"{c['name']} ({len(stored)})")
                # CLEARING err HERE IS DELIBERATE - there are roles to show, so
                # the "no roles because" machinery must not fire. But it makes
                # a republished role indistinguishable from one read today,
                # and the org record's `unreadable` is read 143 lines below
                # this point, so the companies whose roles ARE stale are
                # exactly the ones no staleness warning can reach.
                #
                # The fact is recorded separately rather than by leaving err
                # set, because `unreadable` drives five different "we could
                # not read them" messages in the UI and every one of them is
                # about a company showing NO roles.
                from_storage = True
                err = None

        # WHAT "READ" MEANS, counted here because this is the only place that
        # knows. We had an address, we asked for it, and a board answered -
        # either the fetch or the render pre-pass, which really did open the
        # page this run. Not "we have a careers page on file": that is the
        # claim this card used to make, and 866 of the pages it counted are
        # the `page only` pile a fetcher mostly cannot enumerate at all.
        #
        # IT READS `fetch_err`, NOT `err`, AND THAT IS THE WHOLE POINT. By the
        # time control reaches this line, `err` has been set to None by up to
        # three lines above, and only the render one means we read anything:
        #
        #   - the shared-board rule zeroes a company whose board belongs to
        #     somebody else. One board is one read, and the holder is counted
        #     on its own pass, so counting this too reports one board twice.
        #   - the stored-role promotion zeroes a company whose postings came
        #     off LAST run's stored roles. Nothing was read this run at all.
        #     Counting it is reporting old knowledge as a fresh read, which is
        #     exactly the overclaim this card has already made twice.
        #
        # Written the wrong way first, with `not err`, and caught by reading
        # the loop again while the crawl that would have shipped it was
        # already running. A counter placed after the code that rewrites its
        # input measures the rewrite.
        rendered_ok = bool(rendered_rows.get(c["id"]))
        # "NO ROLES LISTED ON THE PAGE" IS A READ, and only where nothing
        # else has a role to show: roles on file from an earlier read stand
        # (promoted just above), because one reading of a page that found
        # nothing does not close a posting somebody else saw.
        if pr and pr["kind"] == "none_posted" and not jobs:
            page_read = {"kind": "none_posted", "on": pr["on"]}
            err = None
        # ...AND A READ THIS RUN ONLY IF THE PAGE WAS OPENED THIS RUN. An
        # answer carried from an earlier night keeps its date on the company
        # page and is not one of tonight's reads.
        page_read_ok = bool(page_read and pr["fetched"])
        if not no_board and not shared and (not fetch_err or rendered_ok or page_read_ok):
            boards_read += 1
            # the board answered THIS run (fetch_err, not the rewritten err: an html board that
            # failed and a board promoted from storage both clear err): its notes are rewritten
            answered.add(c["id"])

        if err and not jobs:
            if kind == "html":
                enumerable = False
                err = None
            else:
                unreadable += 1
        # (a page the reader read as listing nothing IS enumerated: its zero
        # is what the page says, dated, not a read that failed)
        if not jobs and kind == "html" and not err and not page_read:
            enumerable = False

        sled_only = bool(c.get("sled_only"))
        dropped_offtopic = 0
        # a listed giant's postings on this board, by the giant's name (on_giants_board)
        on_giant: collections.Counter = collections.Counter()
        # FEDERAL ROLES ARE COUNTED, NOT JUST DROPPED. "A wrong 'out of scope'
        # is invisible: the company stops appearing, nothing errors, no count
        # looks odd, and nothing ever contradicts it." A number per company is
        # the cheapest thing that contradicts it.
        dropped_federal = 0
        # `pending` counted the federal roles that used to go to a person. The
        # question they were waiting on is answered, so nothing increments it
        # any more - and a counter that can only ever be zero is dead code
        # shaped like a measurement, so it is gone rather than left at 0.
        #
        # THE AD OF EACH OPENING, as the role review's buyer read gets it (scope_review.
        # ads_for: the FIRST row of the feed whose title is the opening's, exactly, with an
        # ad), so every row of an opening advertised in several places carries the digest
        # of the one ad its read is made from (blind review, 2026-12-15: each row's own ad
        # left the read applying to one row of a multi-location opening, the rest on the
        # matcher for good). Only at a company with an extra, where ad_sha is kept below.
        opening_ad: dict = {}
        if c.get("also"):
            for j in jobs:
                t, jd = j.get("title"), j.get("jd")
                if isinstance(t, str) and t == t.strip() and isinstance(jd, str) and jd:
                    opening_ad.setdefault(opening_id(c["id"], t), jd)
        no_ones = shared_addresses(c, jobs)
        kept = kept_ids(c["id"], jobs, last_url, snapped_own)
        for j in jobs:
            title = (j.get("title") or "").strip()
            if roles.not_a_listing(title, c.get("name")):
                continue
            loc = j.get("location") or ""
            url = j.get("url") or board_url(c)
            oid = opening_id(c["id"], title)
            rid = kept.get(id(j)) or posting_id(c["id"], title, url, loc)
            # A LISTED GIANT'S POSTING FILED UNDER ANOTHER COMPANY (roles.giants_posting,
            # 2026-12-08): the giant's own read carries it, under the giant's rules, so
            # here it is left off, never noted, and counted by the giant's name apart from
            # the title filters' drops, so the card says whose board it is on (the redraw,
            # the takeover and a hand capture ask the same)
            giant = roles.giants_posting(c["id"], url, giants_boards)
            if giant:
                on_giant[giant_label(giant)] += 1
                giants_elsewhere[(c.get("name") or c["id"], giant)] += 1
                continue
            # Federal first and on every company, then sled_only and a
            # person's scope ruling, which beats the pattern both ways. See
            # out_of_scope(), which a redraw applies to stored rows too.
            why = out_of_scope(title, rid, oid, scope, sled_only, hold_of(c["id"]), read_in)
            if why == "unread" and roles.giant_drops(c["id"], title):
                # a giant's role that is not a seller's does not wait: the giant cut
                # below drops it for good, and counts it where it always did
                why = None
            if why == "federal":
                dropped_federal += 1
                continue
            if why:
                dropped_offtopic += 1
                # WAITING TO BE READ, not refused: keep a note of every role the
                # review has not read, seller or not (held_roles.json; 2026-12-08)
                if why == "unread":
                    held_rows.append(held_note(c, rid, oid, title, loc, url,
                                               prev_first.get(rid) or today,
                                               us_of(loc, title, j.get("office_hint")),
                                               read_by=j.get("read_by")))
                    if isinstance(j.get("_ef_card"), str):
                        cards[rid] = j["_ef_card"]
                continue
            # A LISTED GIANT IS KEPT SALES-FAMILY ROLES ONLY (giant_cut; the
            # owner's ruling of 2026-11-29), counted and said below - and
            # counted with the title filters' drops too (offtopic_dropped), or
            # a giant cut to nothing says "empty right now" on its card, the
            # false empty this card was fixed for on 2026-10-07
            if giant_cut(c, title, giants_cut):
                dropped_offtopic += 1
                continue
            fam = roles.family(title)
            geo = roles.geography(loc, title)
            # THE BOARD'S OWN STATEMENT BEATS OUR READING OF ITS PROSE, where
            # it made one. work_mode reads "not stated" on 79% of postings and
            # office parses on 37% - both of those are facts about our regex,
            # not about what employers published. Ashby, Lever, Workable and
            # Recruitee state the mode outright and hand back a structured
            # address, in responses already downloaded.
            #
            # ONLY EVER FILLS A BLANK. If geography() read a mode or an office
            # out of the location text, that reading stands: it came from the
            # same field a human reads on the page, and quietly overwriting it
            # would make two sources disagree with no way to tell which won.
            if not geo["work_mode"] or geo["work_mode"] == "not stated":
                if j.get("mode"):
                    geo["work_mode"] = j["mode"]
                    geo["mode_src"] = "board"
            hint = j.get("office_hint")
            if hint and not geo.get("office"):
                # A COUNTRY ALONE IS NOT AN OFFICE. Lever sends an ISO-2 and no
                # city or region, and an office of {city: None, state: None}
                # is truthy - it would pass the "has a desk" test, be excluded
                # by the "no office stated" filter, and be silently skipped by
                # the map, which needs both. A place needs a place in it.
                if hint.get("city") or hint.get("state"):
                    geo["office"] = {"city": hint.get("city"),
                                     "state": hint.get("state")}
                    geo["office_src"] = "board"
            # The country is useful on its own, though, and is the honest way
            # to settle is_us for a row whose location text says nothing -
            # Lever sends one for every posting and no city at all.
            us = us_of(loc, title, hint)
            postings.append({
                # `scope_pending` USED TO RIDE HERE. It meant "kept by the
                # pattern, but the pattern is not sure", and federal was the
                # only case it ever held. That question is answered, so nothing
                # can set it - and a field that is always None is dead code
                # shaped like a measurement, which the next reader counts as
                # protection. The admin's Scope review queue reads it and is
                # now permanently empty; the mechanism comes back the day
                # there is a second genuinely ambiguous case, with whatever
                # sets it written at the same time.
                "id": rid,
                # what this row is one advertisement OF. Rows sharing it are
                # one opening; the site groups on this to count and to say
                # "also advertised in N other locations".
                "opening_id": oid,
                "company": c["name"], "company_id": c["id"],
                "title": title, "family": fam,
                "quota_carrying": roles.is_quota_carrying(title),
                "seniority": roles.seniority(title),
                # territory (what the role covers) and office (where the job
                # sits) are separate, filterable facts; states/region repeat
                # the territory half for older consumers.
                "territory": geo["territory"], "office": geo["office"],
                "states": geo["territory"]["states"],
                "region": geo["territory"]["region"],
                "work_mode": geo["work_mode"],
                # the whole string was read above (id, geography, is_us);
                # only the copy that ships is cut (published_location)
                "location": published_location(loc), "is_us": us,
                # pay and jd_seen, derived off j["jd"]. The text itself is not
                # copied into this dict and does not leave this loop.
                **derived(jd_backfilled(j, url, rid, url in no_ones)),
                "url": safe_url(url),
                "sector": c["sector"], "category": c["category"],
                # extra departments this vendor also sells into, so a
                # filter on Courts finds Tyler even though its primary
                # home is General Gov
                "also": c.get("also") or None,
                "first_seen": today, "source": "ats",
            })
            # THE AD ITSELF, for data/jd/ (jd_store, the owner's ruling of
            # 2026-12-24). Taken from the FETCHER'S row, never from the copy
            # jd_backfilled() made: that copy's `jd` is a pay excerpt out of
            # the cache, and filing an excerpt as "the full ad" is the one
            # thing the store must never do. A flagged teaser is no ad either.
            # A row with no text still goes: its address is how an ad read
            # from the posting's own page stays attached to tonight's id.
            ad = j.get("jd") if isinstance(j.get("jd"), str) and not j.get("_jd_is_teaser") else ""
            jd_rows.append({"company_id": c["id"], "id": rid,
                            "key": jd_store.key_of(j, postings[-1]["url"]),
                            "text": ats.ad_shape(ad) if ad.strip() else "", "source": "list"})
            if j.get("read_by"):
                # who read this row off the page, where it was not a board's
                # own feed or links: the role review reads this
                postings[-1]["read_by"] = j["read_by"]
            # THE GROUPS THIS AD NAMES THE BUYER OF, read off its title and
            # description while the description is still here (it never leaves
            # this loop), for file_roles(). Only where the company has an extra
            # group for it to decide, so the board grows by these rows alone.
            if c.get("also"):
                jd = j.get("jd") if isinstance(j.get("jd"), str) else ""
                named = placements.buyers_named(f"{title}\n{jd}", buyer_patterns())
                if named:
                    postings[-1][placements.AD_NAMES] = named
                # AND WHICH AD IT WAS: the digest of the same cut of the ad the role
                # review sends its buyer read (review_roles.buyer_ad_sha), so a read of
                # an older ad is never applied to this one (placements.read_of): the
                # OPENING'S ad (opening_ad above), the one the read is made from, on
                # every row of it. On the rows buyers_in_ad may be kept on (the company
                # has an extra), not only where an extra sits in another group: a sector
                # moved at the desk changes which extras are in another group, and a
                # redraw, which has no ad, must keep exactly the rows a crawl would draw
                ad = opening_ad.get(oid) or ""
                if ad.strip():
                    import review_roles                    # noqa: E402 - it imports this module
                    sha = review_roles.buyer_ad_sha(ad)
                    if sha:
                        postings[-1][placements.AD_SHA] = sha
            if isinstance(j.get("_ef_card"), str):
                cards[rid] = j["_ef_card"]

        # A READ THAT FAILED AND LEFT NO `unreadable` MARK: under a stored
        # role (read_failed), or at a careers page that listed postings last
        # night and reads nothing tonight (page_went_dark). `jobs` is still
        # every row this company was read with, before the title filters.
        failed_read = read_failed(fetch_err, from_storage or bool(carried_from)) or page_went_dark(
            c, fetch_err, bool(jobs) or bool(page_read) or shared, had.get(c["id"], 0),
            prev_orgs.get(c["id"]), prev_night)
        if failed_read and not from_storage and not carried_from:
            pages_dark.append(f"{c['name']} ({failed_read})")

        # THE ORGANIZATION, built by org_record() - the one builder a redraw
        # shares. Only `crawl` comes from this run's fetch; see CRAWL_FIELDS.
        orgs.append(org_record(c, companies, ctx, {
            "unreadable": err,
            "roles_from_storage": from_storage or None,
            "read_failed": failed_read,
            "carried_from": carried_from,
            "unreadable_since": unreadable_since(err or failed_read,
                                                 prev_orgs.get(c["id"]), prev_night, today),
            "unreadable_since_at_least": since_at_least(err or failed_read,
                                                        prev_orgs.get(c["id"])) or None,
            "enumerable": enumerable,
            "page_read": page_read,
            "offtopic_dropped": dropped_offtopic or None,
            "federal_dropped": dropped_federal or None,
            "on_giants_board": dict(sorted(on_giant.items())) or None,
            # a lead only where the board handed us nothing to publish
            "scan_lead": _scan_lead(c) if not jobs else None,
        }))

    # Merge hand-checked findings. These come from companies the fetchers cannot
    # read at all, so an automated run never deletes them: absence from this run
    # means the fetcher still cannot see the company, not that the role closed.
    # `manual.py none` and `manual.py recheck` close a manual posting. But a capture
    # is not shown forever on one sighting (owner, 2026-12-23): one nobody has
    # re-checked in manual.RECHECK_DAYS is held off the board until somebody does,
    # and one that waits to be read is noted for the daily review like a crawled
    # role. The hand-check date rides on each org already: org_record() read it from
    # `man` through run_context().
    manual_count, manual_dupes = merge_manual(postings, man, orgs, scope, giants_boards,
                                              today=dt.date.fromisoformat(today),
                                              hold_of=hold_of, read_in=read_in,
                                              held_rows=held_rows, note_day=today)
    date_captures(postings, today)
    # Jobs employers posted on SLED HQ (scripts/hq_jobs.py read the feed).
    hq_count, hq_dropped = merge_hq(postings, load_hq(), companies)
    if hq_count or hq_dropped:
        print(f"  SLED HQ: {hq_count} job(s) listed, {hq_dropped} dropped at build")

    # carry first_seen forward so a posting keeps its original date: A POSTING ON THE BOARD
    # IS DATED THE NIGHT IT FIRST SHOWED ON THE BOARD, by the last board and the snapshots
    # alone, never by a note (2026-12-08). A role that waited and is let in (ruled in, read
    # in, its company understood as government-first) is dated tonight, the night it first
    # shows, so the digest (first_seen >= the day after the last send) mails it exactly once;
    # dated by its note, a waiting time that spanned a send kept it out of every digest. A
    # role that left the board and comes back keeps its earlier night, as it always did. The
    # night a let-in role first WAITED rides beside it as `waited_since`, for momentum's
    # rule 7 (carry_waited_since). A NOTE set aside tonight is dated by the board (the
    # earliest night it read the row, first_read), the snapshots, the notes and `let_in`,
    # so a role that showed until tonight waits under the date it was first seen.
    nights, read_from = snapped
    on_board = prev_board.get("postings") or []
    # (`boards`: the same job link under a new id keeps its dates, same_link)
    boards = board_addresses(companies)
    linked = carry_first_seen(postings, on_board, nights, cards, boards=boards)
    carry_waited_since(postings, on_board, prev_notes + prev_let, linked)
    carry_first_seen(held_rows, [dict(p, first_seen=first_read(p)) for p in on_board]
                     + prev_notes + prev_let, nights, cards)

    fill_geography(postings)

    unique = drop_identical(postings)
    if len(unique) != len(postings):
        print(f"  dropped {len(postings) - len(unique)} byte-identical duplicate posting rows")
    postings = unique
    mark_read_since(orgs, postings, read_from)
    mark_seller_debut(orgs, postings, today, sellers_before(today))

    groups = count_openings(postings, orgs)

    # THE ADS ON FILE AFTER TONIGHT, and each posting's `jd_chars` (jd_store.plan:
    # tonight's text where a board gave it, the reading already on file where
    # the ad lives on the posting's own page, nothing for a job that is off the
    # board). Planned here, over the final rows, and written with board.json
    # below - never before it, or a run that stops in between leaves ads on
    # file for a board that was not written.
    jd_plan = jd_store.plan(DATA / "jd", postings, jd_rows, today,
                            own_board_addresses(companies, orgs))
    read_off_the_ads(postings, jd_plan["docs"])

    # The totals, the logo manifest, the city coordinates and the conference
    # rows are all derived from what is already here: board_payload() and the
    # functions it calls, which a redraw calls too.
    payload = board_payload(today, orgs, postings, groups, companies,
                            {"unreadable": unreadable, "rendered": rendered},
                            manual_count, manual_dupes)
    # the summary below reads these two off the totals it just built
    fam_totals = collections.Counter(payload["totals"]["families"])
    pay_source = payload["totals"]["pay_source"]

    if owns:
        by_holder = collections.Counter(owns.values())
        print(f"{len(owns)} company(ies) share a board with another and were not "
              f"counted twice:")
        names = {c["id"]: c["name"] for c in companies}
        for follower, holder in sorted(owns.items())[:8]:
            print(f"   {names.get(follower, follower)[:30]:<30} -> "
                  f"{names.get(holder, holder)[:30]}")
        if len(owns) > 8:
            print(f"   ... and {len(owns) - 8} more")
        if unowned:
            print(f"   ({len(unowned)} of those boards are held arbitrarily: the slug "
                  f"names none of the companies sharing it)")

    # (the listed giants are said by giants_cut_lines below: they are no
    # "horizontal vendor marked sled_only"). ONLY the companies marked sled_only: since
    # 2026-12-08 a role waiting to be read is inside offtopic_dropped at every company
    # (said by the "wait to be read" line), and a company whose roles wait is not a
    # horizontal vendor for it
    filtered = [o for o in orgs if o.get("offtopic_dropped") and not roles.sled_giant(o.get("id"))
                and (every_company.get(o.get("id")) or {}).get("sled_only")]
    if filtered:
        tot = sum(o["offtopic_dropped"] for o in filtered)
        print(f"{tot} off-topic posting(s) dropped from {len(filtered)} horizontal "
              f"vendor(s) marked sled_only:")
        for o in sorted(filtered, key=lambda x: -x["offtopic_dropped"])[:6]:
            # rows against rows: offtopic_dropped counts postings thrown away,
            # so the kept side has to be postings too or the pair reads wrong.
            print(f"   {o['name'][:26]:<26} kept {o['open_postings']:>3}, "
                  f"dropped {o['offtopic_dropped']}")

    for line in giants_cut_lines(giants_cut):
        print(line)
    for line in giants_elsewhere_lines(giants_elsewhere):
        print(line)

    # FEDERAL, SAID OUT LOUD EVERY BUILD. The owner ruled federal out of scope
    # on 2026-09-12 and these roles are removed silently otherwise - which is
    # exactly the mistake this board cannot see. A company that loses EVERY
    # posting to the rule is named separately, because it then renders as "not
    # hiring" when what is true is "hiring, for a market this board is not
    # about": Granicus' only two roles are both federal account executives.
    fed = [o for o in orgs if o.get("federal_dropped")]
    if fed:
        tot = sum(o["federal_dropped"] for o in fed)
        print(f"{tot} federal posting(s) dropped from {len(fed)} compan(y/ies) "
              f"- federal is out of scope here (owner, 2026-09-12):")
        for o in sorted(fed, key=lambda x: -x["federal_dropped"])[:8]:
            print(f"   {o['name'][:26]:<26} kept {o['open_postings']:>3}, "
                  f"dropped {o['federal_dropped']}")
        blank = [o for o in fed if not o.get("open_postings")]
        if blank:
            print(f"   {len(blank)} of them now show NO open roles at all, and "
                  f"that is a fact about this board's scope, not about their "
                  f"hiring: " + ", ".join(o["name"] for o in blank[:6]))

    no_board = sum(1 for o in orgs if o.get("no_board_on_file"))
    if ruled:
        # Named every run: a company that stops appearing is the one mistake
        # nobody sees, so the build says which ones it left out and why.
        print(f"{len(ruled)} compan(y/ies) not published - a person ruled them out "
              f"of scope: {', '.join(ruled)}")
    print(f"{len(companies)} companies: {len(companies) - no_board} with a board on "
          f"file, {no_board} awaiting discovery")
    print(f"  {unreadable} boards unreadable, {rendered} recovered by rendering")
    if promoted:
        # NAMED, not just counted. This path bypasses enumeration entirely and
        # publishes a role on the strength of the ownership guard alone, so it
        # is the one place a parent-board mistake would reach the public board
        # silently. A count cannot be audited; a list can.
        print(f"  {promoted} posting(s) at {len(promoted_names)} company(ies) came "
              f"from a stored role, not enumeration - their board would not "
              f"list, but refresh had already read the role:")
        for nm in sorted(promoted_names):
            print(f"     {nm}")
    if carried:
        # NAMED: each read failed tonight, and the rows of its last whole read stand in
        # for it (carried_read), for at most CARRY_DAYS days after that read
        print(f"  {len(carried)} board(s) the owner chose to carry failed to read tonight "
              f"and show their last whole read instead (data/whole_reads.json):")
        for nm in sorted(carried):
            print(f"     {nm}")
    if pages_dark:
        # NAMED: these are careers pages that listed postings on last night's
        # board and read nothing tonight (or have errored every night since
        # they stopped). Not companies with no openings, and not asked twice.
        print(f"  {len(pages_dark)} careers page(s) that listed postings read nothing "
              f"tonight and are kept as a read that failed, not as no openings:")
        for nm in sorted(pages_dark):
            print(f"     {nm}")
    if render_skipped:
        print(f"  {render_skipped} board(s) NOT TRIED - the render budget "
              f"({a.render_budget:.0f}s) ran out. These are not zeros; raise "
              f"--render-budget to reach them.")
    t = payload["totals"]
    print(f"{t['openings']} open roles, advertised in {t['postings']} postings")
    print(f"  {t['quota_carrying']} quota-carrying, "
          f"advertised in {t['quota_carrying_postings']} postings")
    src = ", ".join(f"{n} {k}" for k, n in sorted(pay_source.items())) or "none"
    print(f"  {t['pay_stated']} state pay ({t['pay_stated_postings']} postings: {src})")
    # Said as two separate facts on purpose. Reading these as one number - "the
    # rest pay nothing" - is the failure this field exists to prevent.
    # (this line ended "(--details reads ~971 more)" until 2026-12-24: a number
    # typed in August, printed every night since, 1,440 unread on the night it
    # was audited. The count of ads on file is counted.)
    print(f"  {t['jd_read_postings']} descriptions read, "
          f"{t['jd_unread_postings']} postings not read")
    for line in jd_plan_lines(jd_plan["counts"]):
        print(line)
    for f, n in fam_totals.most_common():
        print(f"  {n:>4}  {roles.LABEL.get(f, f)}")
    if a.dry_run:
        print("\n(dry run, nothing written)")
        return 0

    # A partial run must never overwrite the full board. --limit and --company are
    # for testing a fetcher, and writing 3 companies over 137 silently destroys the
    # dataset the site reads. Learned the hard way.
    if (a.limit or a.company) and not a.write_partial:
        print("\npartial run, not written. Pass --write-partial to overwrite the "
              "full board on purpose.")
        return 0

    # THE FIVE-WAY SPLIT, on the board rather than only in a script nobody
    # runs - see coverage_split().
    payload["coverage"] = coverage_split(companies, orgs, ctx["discovery"])
    # "BOARDS READ THIS RUN" IS NOW COUNTED FROM THE RUN, and it took two
    # wrong answers to get there.
    #
    # It first printed len(companies) - 2,113, every company on file - directly
    # above the table saying 950 of them are blocked, absent or never probed.
    # Replacing it with the coverage split's structured + page only was better
    # arithmetic and the same lie: CLAUDE.md says in as many words not to add
    # those two together, because `page only` is a worklist rather than
    # coverage. 866 of the 1,163 that sum reported were pages a fetcher mostly
    # cannot enumerate, and the card called all 1,163 boards we had read.
    #
    # The run knows the real answer per company and always did - it holds the
    # error off every fetch. So the number is now the count of boards we asked
    # for and got a non-error answer from, which is exactly what the label
    # claims. It is smaller. That is the point.
    payload["boards_read"] = boards_read

    # a company whose board did not answer tonight keeps the notes it had, of each role
    # that still waits there (note_waits: the same rule as a row read tonight), and a
    # role let in since (ruled in, read in, its company understood as government-first)
    # keeps its note in `let_in` until a crawl reads its board (the row that crawl draws
    # is dated by the board and the snapshots, above, not by this)
    by_id = {i: c for i, c in every_company.items() if i in on_file_ids}
    let_in = [r for r in prev_let if r.get("company_id") in on_file_ids
              and r.get("company_id") not in answered]
    for r in prev_notes:
        cid = r.get("company_id")
        if cid not in on_file_ids or cid in answered:
            continue
        if note_waits(r, by_id.get(cid), scope, profiles, read_in, giants_boards):
            held_rows.append(r)
        elif note_let_in(r, by_id.get(cid), scope, profiles, read_in, giants_boards):
            let_in.append(r)
    # how many roles wait at each company, from the notes about to be written (the redraw
    # sets it the same way)
    # (and each company's phase, over its roles shown, waiting and let in alike)
    mark_waiting(payload["organizations"], held_rows, payload["postings"], profiles, scope,
                 let_in=let_in)


    DATA.mkdir(exist_ok=True)
    HISTORY.mkdir(exist_ok=True)

    # --- the detail every visitor was downloading and almost nobody read ---
    #
    # board.json is fetched in full before the job board can draw a single
    # row, and `news` and `profile` were 3.45 MB of its 13.2 - 57% of the
    # gzipped payload - for 1,062 companies. Neither is read by the board, the
    # companies list, the map or the conferences tab: index.html touches them
    # only inside coNews() and coAbout(), which run when somebody opens ONE
    # company. Landing 545 write-ups added 1.18 MB to a file every visitor
    # pulls, to fill in pages most of them will never open.
    #
    # Split out per company: the board loads at 0.65 MB and opening a company
    # costs one more request of about a kilobyte. The static /c/ pages are
    # unaffected - build_site reads companies.json for these, not the board.
    # Written only where changed, removed where gone: see write_details().
    bodies = detail_bodies(payload["organizations"])
    write_details(bodies, DATA / "detail")
    strip_details(payload["organizations"])
    wrote = len(bodies)
    print(f"  wrote data/detail/ for {wrote} company(ies); "
          f"news and profile are no longer in board.json")

    # the ads, beside the board that marks them (jd_store.write: only what
    # changed is rewritten, and a company with no ad left loses its file)
    jd_store.write(jd_plan["bodies"], DATA / "jd")
    # the last whole read of each board the owner chose to carry, beside the board
    # that used it (write_whole_reads: only where it changed)
    if write_whole_reads(whole_reads):
        print("  wrote data/whole_reads.json (the last whole read of "
              + ", ".join(sorted(k for k in whole_reads)) + ")")
    prev_path.write_text(json.dumps(payload, indent=1) + "\n")
    waiting = write_held_roles(held_rows, today, let_in=let_in, since=prev_notes + prev_let)
    if waiting:
        sellers = sum(1 for r in _one_per_opening(held_rows) if roles.is_quota_carrying(r.get("title") or ""))
        print(f"  {waiting} role(s) wait to be read, {sellers} of them sellers (data/held_roles.json)")
    by_reader = sorted({p["company_id"] for p in postings
                        if p.get("read_by") == "page-reader"})
    # snapshot only the ids: enough for repost detection, small enough to keep
    (HISTORY / f"{today}.json").write_text(json.dumps(
        # `hiring` rides along for build_site's sanity gate. Its leg for "a big
        # fall in companies with an opening" read companies_hiring out of
        # meta.json, which nothing has ever written - so the leg was dead code
        # and the gate had been running on one leg. It lives HERE rather than in
        # meta.json because the gate must compare against the best of the last
        # week: a broken run writes a collapsed snapshot too, and comparing
        # against yesterday alone lets a bad day disarm the gate on the next.
        dict({"date": today, "ids": sorted(p["id"] for p in postings),
              "hiring": sum(1 for o in orgs if o.get("open_roles")),
              # the scope rule that drew tonight's board: after a rescope the gate counts
              # only nights drawn under the record's scope (build_site._gate_week)
              "scope": roles.BOARD_SCOPE},
             # who the PAGE READER read tonight, and only on a night it read
             # somebody (so a night without it writes the file it always
             # wrote): recent_yielders keeps them out of the render queue's front
             **({"page_reader": by_reader} if by_reader else {})), indent=1) + "\n")
    # WHAT CAME OFF. The board could say what arrived and never what left, so
    # a role a reader saw yesterday simply vanished. A posting leaving is not
    # a role filled - a board that stops answering looks the same from here -
    # so this records the fact and refuses the inference.
    prev_ids: set = set()
    prev_date = None
    for f in reversed(sorted(HISTORY.glob("*.json"))):
        if f.stem == today:
            continue
        try:
            prev_ids = set(json.loads(f.read_text()).get("ids", []))
        except (OSError, json.JSONDecodeError):
            continue
        prev_date = f.stem
        break
    now_ids = {p["id"] for p in postings}
    # Only when the two snapshots are comparable. Across the 2026-08-23 id
    # change every posting looks removed, which would publish 3,332 phantom
    # departures.
    overlap = (len(prev_ids & now_ids) / min(len(prev_ids), len(now_ids))
               if prev_ids and now_ids else 1.0)
    gone = sorted(prev_ids - now_ids) if overlap >= 0.2 else []
    (DATA / "removed.json").write_text(json.dumps(
        {"date": today, "comparable": overlap >= 0.2,
         # the snapshot actually compared against, not the newest file on
         # disk - which is today's, written moments ago, and would have this
         # field claiming the board was compared with itself
         "since": prev_date,
         "ids": gone}, indent=1) + "\n")
    print(f"  {len(gone)} posting(s) came off the board since the last run"
          + ("" if overlap >= 0.2 else " (not comparable, so none recorded)"))

    print(f"\nwrote data/board.json and data/history/{today}.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
