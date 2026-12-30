#!/usr/bin/env python3
"""Propose a company entry from nothing but a URL.

Submit a link, and this works out the name, what they do, which sector and
category they belong in, and which applicant-tracking system fronts their
board, so the company card and the monitoring start themselves.

It PROPOSES rather than adds. Three reasons, and they are the whole design:

Sector and category are judgment, and a wrong one pollutes the market
intelligence for every company in that sector. A confident guess with its
evidence shown beats a silent assignment.

Once this is public, a submission is untrusted input. Anything that writes
straight to the dataset is a way for a stranger to put arbitrary text on the
board.

The ATS guess has to be verified by an actual fetch before monitoring can be
promised. A company added with a wrong slug looks monitored and is not, which is
worse than not being added.

  python scripts/add_company.py https://example.com [--write] [--json]

--write appends to data/companies.json after the checks pass. Without it, the
proposal is printed for review, which is what the public flow uses: an Action
runs this on an issue submission and opens a pull request.

--review asks first whether the company belongs on SLED JOBS at all: whether
its own site says it sells to US state and local government or to schools
(scripts/sled_review.py, one model call, a verdict only on a quote checked
against the page). A submission is a suggestion, not a claim to own the
company, so what it is and whether it belongs are read off the company's own
words, never off the submitter's (owner, 2026-11-24). With no model key the
review is switched off and every suggestion waits for a person (owner,
2026-11-25); the ANTHROPIC_API_KEY repository secret turns it on. --gate is
what the workflow decided before it handed this step the key: only "run"
lets the review ask (launch, 2026-12-14: the form's and the maintainers'
issues, under the day's cap).
"""
from __future__ import annotations

import argparse
import datetime as dt
import html as html_lib
import json
import pathlib
import re
import sys
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import ats            # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
# The public form's workflow reads this: 0 proposed, 1 could not, 3 we have it,
# and with --review: 4 its own site names only private buyers (the issue is
# closed), 5 the review could not tell (a person decides, no pull request),
# and three answers that hold the issue for a person in a sentence of their
# own: 6 the review is switched off (no model key; owner, 2026-11-25), 7 the
# site reads as federal-only and 8 as selling only outside the US (owner,
# 2026-11-25, "No, SLED only": held, never closed on that alone); and two
# the workflow's gate decides before any key reaches the review (launch,
# 2026-12-14): 9 the issue did not come from the site's form or a maintainer,
# 10 today's reviews are used up.
ALREADY_TRACKED = 3
NOT_SLED = 4
NEEDS_PERSON = 5
REVIEW_OFF = 6
FEDERAL_ONLY = 7
ABROAD_ONLY = 8
NOT_FROM_THE_FORM = 9
DAY_IS_FULL = 10

DATA = ROOT / "data"

CAREER_PATHS = ["/careers", "/careers/", "/company/careers", "/about/careers",
                "/jobs", "/careers/open-positions", "/about-us/careers", "/join-us"]

# ATS fingerprints, matched against page HTML. Ordered so a structured API wins
# over a generic careers URL.
ATS_MARKERS = [
    ("ashby", r"jobs\.ashbyhq\.com/(?:embed\?org=)?([a-z0-9._-]+)"),
    ("greenhouse", r"(?:job-boards|boards)\.greenhouse\.io/(?:embed/job_board(?:/js)?\?for=)?"
                   r"([a-z0-9_-]+)"),
    ("lever", r"jobs\.lever\.co/([a-z0-9_-]+)"),
    ("smartrecruiters", r"careers\.smartrecruiters\.com/([A-Za-z0-9_-]+)"),
    ("workable", r"apply\.workable\.com/([a-z0-9-]+)"),
    ("recruitee", r"([a-z0-9-]+)\.recruitee\.com"),
    ("breezy", r"([a-z0-9-]+)\.breezy\.hr"),
    ("bamboohr", r"([a-z0-9-]+)\.bamboohr\.com"),
    ("jazzhr", r"([a-z0-9-]+)\.applytojob\.com"),
    ("rippling", r"ats\.rippling\.com/([a-z0-9-]+)"),
    ("icims", r"([a-z0-9-]+)\.icims\.com"),
]

# Sector and category suggestions. First match wins, so order encodes priority.
SECTOR_HINTS: list[tuple[str, str, str]] = [
    ("Public Safety", "Police", r"\b(police|law enforcement|patrol|body.?cam|evidence|"
                                r"gunshot|dispatch|911|cad\b|first responder)\b"),
    ("Public Safety", "Fire", r"\b(fire|wildfire|wildland|ems\b|paramedic|ambulance)\b"),
    ("Public Works", "Waste & Recycling", r"\b(waste|recycl|refuse|garbage|sanitation|"
                                          r"hauler|landfill)\b"),
    ("Public Works", "Water", r"\b(water|sewer|wastewater|stormwater|hydrant|leak)\b"),
    ("Public Works", "Streets", r"\b(street|road|pavement|pothole|sidewalk|snow|"
                                r"right of way)\b"),
    ("Public Works", "Fleet & Asset Mgmt", r"\b(fleet|asset management|maintenance "
                                           r"management|public works)\b"),
    ("Transit & Parking", "Parking & Curb", r"\b(parking|curb|meter|enforcement)\b"),
    ("Transit & Parking", "Rider Experience", r"\b(transit|bus|paratransit|rail|mobility|"
                                          r"microtransit)\b"),
    ("K-12 Schools", "School Safety", r"\b(school safety|student safety|campus)\b"),
    ("K-12 Schools", "Transportation", r"\b(school bus|student transport)\b"),
    ("Parks & Rec", "Recreation Management", r"\b(parks|recreation|rec department|"
                                      r"facility booking|camp registration)\b"),
    ("General Gov", "Permitting & Licensing", r"\b(permit|licens|inspection|"
                                              r"code enforcement|zoning|land use)\b"),
    ("General Gov", "Procurement & Payments", r"\b(procure|bid|rfp|sourcing|contract management)\b"),
    ("General Gov", "Citizen Services", r"\b(citizen|resident|constituent|311|"
                                        r"agenda|meeting management|civic)\b"),
    ("General Gov", "Finance & ERP", r"\b(budget|finance|payments|billing|revenue|"
                                        r"utility billing|tax)\b"),
    ("General Gov", "HR & Workforce", r"\b(workforce|human resources|hiring|payroll)\b"),
]

TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
DESC = re.compile(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']{20,300})',
                  re.I)
OG_DESC = re.compile(r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']'
                     r'([^"\']{20,300})', re.I)
OG_SITE = re.compile(r'<meta[^>]+property=["\']og:site_name["\'][^>]+content=["\']'
                     r'([^"\']{2,60})', re.I)


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", html_lib.unescape(s or "")).strip()


def _why_unreachable(exc: Exception) -> str:
    """Name the failure, because they are not the same failure.

    A DNS miss means the host does not exist. A timeout means it did not
    answer. A broken certificate chain means it answered perfectly well and we
    refused to trust it - and that one is RECOVERABLE, by a person who looks.
    Recording all three as "unreachable" throws away the difference and files
    a live company as a dead one.
    """
    name = type(exc).__name__
    text = str(exc).lower()
    if "certificate verify failed" in text or "unable to get local issuer" in text:
        # the specific, common, fixable case: server omitted its intermediate
        return ("tls_chain: the site answered but sent an incomplete "
                "certificate chain, so the connection was refused. It is very "
                "likely alive - check it by hand before recording no board")
    if "sslerror" in name.lower() or "ssl" in text:
        return f"tls: {name}. The site answered; the TLS handshake failed"
    if "nameresolution" in name.lower() or "name or service not known" in text:
        return f"dns: {name}. That host does not resolve"
    if "timeout" in name.lower() or "timed out" in text:
        return f"timeout: {name}. The host did not answer in time"
    return f"unreachable: {name}"


def fetch(url: str, hops: list | None = None) -> tuple[str, str]:
    """Return (html, note). A 401, 403 or 429, or a challenge at any status, is
    a refusal and returns no page however large its body (2026-12-25, the
    owner: "comply with cloudflare"; until then a WAF that answered 403 while
    still sending the whole page - zencity.io does exactly this - was read for
    identification). Any other status but 200 gives its body only where it is
    large and looks like a company's site, never a block page.

    `hops`, when given, gets every address this fetch asked appended, in
    order: the last is where it LANDED. A caller that reads the page for what
    it names has to know whose page that was - a careers address that
    redirects to one Paylocity posting is no careers page
    (find_embedded_ats; review of the posting change, 2026-11-23)."""
    import requests

    asked: list = []                  # (every hop sent, whether or not the caller keeps them)

    def one(u):
        asked.append(u)
        if hops is not None:
            hops.append(u)
        # PACED, AND EVERY ANSWER READ FOR A REFUSAL AT THE HOP THAT GAVE IT
        # (2026-12-25, the owner: "comply with cloudflare"): the host gate
        # first (its pace, a 429's hold, a host refused this run); then a 429
        # is held there (ats._held), a challenge raises ats.Challenged, and a
        # 401 or 403 notes the host that answered refused for the run.
        ats._host_gate(u)
        try:
            r = requests.get(u, headers=ats.UA, timeout=ats.TIMEOUT, allow_redirects=False)
        except requests.RequestException:
            # (no answer: where this was the gate's one probe after a 429 hold,
            # the requests waiting on it are told, 2026-12-25 "comply with cloudflare")
            ats.heard(u, None)
            raise
        if r.status_code == 429:
            ats._held(u, r)
        ats._answer_refuses(u, r, read=True)
        return r
    try:
        # every hop asks robots.txt first (owner's ruling, 2026-10-09)
        r = ats.follow(url, one)
        # THE SAME PAGE, READ CORRECTLY. ats._get repairs a body served as
        # UTF-8 with no charset header, which requests otherwise reads as
        # Latin-1; this function calls requests directly and so went around
        # that fix. bettercapitalplanning.com titles itself "Decision
        # Optimization Technology(tm)" and reached the admin's website check
        # with the trademark sign as three glued characters.
        ats._fix_encoding(r)
    except ats.RobotsRefused as exc:
        if exc.kind == "disallowed":
            return "", "robots.txt asks crawlers not to read this site"
        return "", str(exc)
    except ats.AtsError as exc:
        # (a host refused earlier this run is asked nothing: ats.follow says so;
        # a challenge is said in fetch's own words for a refusal, so the caller
        # stops at this host - refused_note)
        if isinstance(exc, ats.Challenged):
            return "", f"HTTP {exc.status}: {REFUSED_NOTE} ({str(exc.said)[:60]})"
        if getattr(exc, "refusal", False):
            return "", " ".join(str(exc).split())[:200]
        note = _why_unreachable(exc.__cause__ or exc)
        return "", note
    except Exception as exc:
        # A BROKEN CERTIFICATE CHAIN IS NOT A DEAD SITE, and until now it was
        # recorded as one. kunzleigh.com - state WIC systems, Medicaid
        # third-party-liability, exactly what this board exists to find -
        # returns 0 bytes here on https, on www and on http, and HTTP 200 with
        # 275KB to curl. Their server sends the leaf certificate and omits the
        # intermediate; curl fetches the missing link itself over AIA and
        # `requests` does not, so the trust path cannot be built and the fetch
        # dies before a byte is read.
        #
        # The old note said "unreachable: SSLError", the honest-failure path
        # filed it "no website found", and the company vanished. That is the
        # "blocked is not a zero" rule in a new place: a transport failure that
        # LOOKS like absence.
        #
        # This does NOT disable verification to get around it. A board that
        # accepts any certificate is a board an attacker can write to, and the
        # fix for a site with a broken chain is that somebody notices it -
        # which is what the distinct note is for.
        # A robots.txt that did not answer is the site not answering, and
        # gets the same diagnosis: kunzleigh.com's broken chain fails there
        # first now, and must not read as a site that said no.
        note = _why_unreachable(exc.__cause__ or exc)
        return "", note
    # A REFUSAL IS AN ANSWER, NEVER A PAGE (2026-12-25, the owner: "comply
    # with cloudflare"). A 401, 403 or 429 - or a challenge, at any status - is
    # the site turning the crawler away: its body is not read, however large,
    # and the host is noted for the run (ats._note_seen) so nothing more is
    # sent there. zencity.io answers 403 with its whole 75KB homepage; that was
    # read "for identification purposes" until today, and is not now. The
    # refusal is noted under the host that ANSWERED - the last hop, where a
    # redirect took the read - never the address first asked, whose own host
    # may have said nothing but "go there".
    where = str(getattr(r, "url", None) or (asked[-1] if asked else url))
    said = ats.robots.challenge(r.status_code, getattr(r, "headers", None) or {}, (r.text or "")[:ats.CHALLENGE_SNIFF])
    if said:
        ats._note_seen(where, f"HTTP {r.status_code}: a challenge ({said})")
        return "", f"HTTP {r.status_code}: {REFUSED_NOTE} ({said[:60]})"
    if r.status_code in REFUSING_STATUSES:
        ats._note_seen(where, f"HTTP {r.status_code}")
        return "", f"HTTP {r.status_code}: {REFUSED_NOTE}"
    if r.status_code == 200:
        return r.text, ""
    # A block page can be large, and any other status is not this site's page
    # either: check that it looks like a company site rather than an error.
    if len(r.text) > 4000 and not _is_block_page(r.text):
        return r.text, f"HTTP {r.status_code} but the real page was served anyway"
    return "", f"HTTP {r.status_code} (blocked)"


# (fetch's words for a refusal, and the statuses that are one: render_fetch's)
REFUSED_NOTE = "the site refused our crawler"
REFUSING_STATUSES = frozenset({401, 403, 429})


def refused_note(why: str) -> bool:
    """Is a note fetch() gave the site refusing the crawler (a 401/403/429, a
    challenge, robots.txt itself refusing, a host refused earlier this run)?
    robots.txt asking crawlers not to read one path is not: other paths may
    be asked."""
    w = str(why or "")
    return REFUSED_NOTE in w or w.startswith("refused earlier this run")


_BLOCK_TITLE = re.compile(r"<title[^>]*>\s*(\d{3}|[^<]{0,60}?(?:forbidden|access denied|"
                          r"blocked|attention required|just a moment|are you a robot|"
                          r"security check)[^<]{0,40})\s*</title>", re.I | re.S)


def _is_block_page(html: str) -> bool:
    if _BLOCK_TITLE.search(html):
        return True
    # A real company homepage carries description metadata; a refusal does not.
    return not (DESC.search(html) or OG_DESC.search(html) or OG_SITE.search(html))


def guess_identity(home: str, url: str) -> tuple[str, str]:
    """Company name and one-line description from the homepage metadata."""
    name = ""
    m = OG_SITE.search(home)
    if m:
        name = clean(m.group(1))
    if not name:
        m = TITLE.search(home)
        if m:
            # "Acme | Permitting software for cities" -> "Acme"
            name = re.split(r"\s*[|\-–—:]\s*", clean(m.group(1)))[0].strip()
    if not name:
        name = urllib.parse.urlparse(url).netloc.replace("www.", "").split(".")[0].title()
    desc = ""
    for pat in (DESC, OG_DESC):
        m = pat.search(home)
        if m:
            desc = clean(m.group(1))
            break
    return name[:60], desc[:220]


def guess_sector(blob: str) -> tuple[str | None, str | None, str, list[str]]:
    """Sector, category, confidence, and the evidence.

    Scored by how often each rule's vocabulary appears, not by which rule happens
    to sit first in the list. One incidental word should not decide a sector:
    "revenue" alone put a strategy company in Budget & Finance, which then
    distorts the market intelligence for everyone else in that sector.
    """
    scored = []
    for sector, category, pat in SECTOR_HINTS:
        found = re.findall(pat, blob, re.I)
        if found:
            terms = {(f if isinstance(f, str) else f[0]).lower() for f in found}
            scored.append((len(found), len(terms), sector, category, sorted(terms)[:4]))
    if not scored:
        return None, None, "none", []
    scored.sort(reverse=True)
    n, distinct, sector, category, terms = scored[0]
    runner = scored[1][0] if len(scored) > 1 else 0
    # A single incidental term is always low confidence, whether or not anything
    # else matched. The old formula compared against a runner-up of zero, so one
    # hit on "revenue" reported medium.
    confidence = ("high" if distinct >= 3 and n >= max(runner * 2, 3) else
                  "medium" if distinct >= 2 else "low")
    evidence = [f"{s} / {c}: {cnt} hit(s) on {t}" for cnt, _, s, c, t in scored[:4]]
    return sector, category, confidence, evidence


def find_ats(url: str, paths: list[str] | None = None
             ) -> tuple[dict | None, str | None, list[str]]:
    """Probe the site for an ATS. Returns (ats, careers_url, notes).

    paths narrows the probe. The admin's retry button passes just the root
    and /careers, because the admin server is single-threaded and a full
    eight-path probe of a slow host freezes every other request while it
    runs. Bulk discovery keeps the full list.
    """
    base = url.rstrip("/")
    notes = []
    for path in [""] + (CAREER_PATHS if paths is None else paths):
        page_url = base + path
        html, why = fetch(page_url)
        if not html:
            # A PAGE WE MAY NOT READ, OR COULD NOT, IS NOT A PAGE WITHOUT A
            # BOARD. Thrown away, it ended as "no careers page or ATS marker
            # found", and the admin filed the company none-found for 45 days.
            # "could not fetch" is the admin's own word for blocked.
            if why and (not path or why.startswith("robots.txt") or refused_note(why)):
                notes.append(f"could not fetch {page_url}: {why}")
            # A REFUSAL ENDS THE PROBE OF THE SITE (2026-12-25, "comply with
            # cloudflare"): its next path is the same refused host
            if refused_note(why):
                return None, None, notes
            continue
        for kind, pat in ATS_MARKERS:
            m = re.search(pat, html, re.I)
            if m:
                slug = next((g for g in m.groups() if g), "")
                if slug and slug not in ("www", "jobs", "careers", "api", "embed"):
                    notes.append(f"found {kind} marker on {page_url}")
                    return {"type": kind, "ref": slug}, page_url, notes
        if path and re.search(r"\b(open positions|join our team|current openings|"
                              r"we are hiring|view (all )?jobs)\b", html, re.I):
            notes.append(f"careers page found at {page_url}, no ATS marker")
            return {"type": "html", "ref": page_url}, page_url, notes
    notes.append("no careers page or ATS marker found")
    return None, None, notes


def read_board(ats_block: dict) -> tuple[bool, str, list]:
    """verify(), and the rows it read: (ok, detail, postings with a title).

    ONE READ, NOT TWO. A door that wires a board needs verify()'s answer AND
    a few of the titles behind it, because the titles are what a person later
    judges ownership on. Calling verify() and then fetching again for the
    titles asks every board twice; this hands back the rows of the one read.
    verify() is this with the rows dropped, so there is still one definition
    of "the board reads".
    """
    try:
        jobs = ats.fetch(ats_block)
    except Exception as exc:
        return False, str(exc)[:70], []
    real = [j for j in jobs if (j.get("title") or "").strip()]
    return True, f"{len(real)} posting(s) readable", real


def verify(ats_block: dict) -> tuple[bool, str]:
    """Actually fetch the board. An unverified slug looks monitored and is not."""
    ok, detail, _rows = read_board(ats_block)
    return ok, detail


def board_total(ats_block: dict) -> tuple[int | None, str]:
    """(how many postings the WHOLE board holds by its own count, in words).

    NOT THE SAME NUMBER AS read_board's. A reader that filters cannot show a
    board is small: the Workday reader asks two sales searches, so 180 rows
    from it is as likely a company with 4,000 openings as one with 200. Where
    the vendor states a total it is asked for here in one request; everywhere
    else the answer is None with the reason, and None is "unknown" - never
    zero, and never leave to treat the board as small.
    """
    kind, ref = ats_block.get("type"), ats_block.get("ref")
    if kind == "phenom":
        # (the reader reads two keyword searches; the unfiltered search page
        # states the whole locale board's count of postings: 2026-11-27). Its
        # words whole, as Eightfold's: they are the door's, and a cut at 70
        # left the page's address and no reason (blind review of 2026-11-28)
        try:
            return ats.phenom_total(ref), "the Phenom site's own totalHits for its unfiltered search"
        except Exception as exc:
            return None, str(exc)[:300]
    if kind == "amazonjobs":
        # (the reader reads three sales searches of one business; the feed's
        # own count of the business's roles in the USA is one request for one
        # row, ats.amazonjobs_total: 2026-11-29). Its words whole, as the
        # others': they are the door's
        try:
            return ats.amazonjobs_total(ref), "amazon.jobs' own count of the business's roles in the USA"
        except Exception as exc:
            return None, str(exc)[:300]
    if kind == "ibmcareers":
        # (the reader asks one search, IBM's Sales area in the United States;
        # the unfiltered ask states the whole board's count: 2026-11-29). Its
        # words whole: they are the door's
        try:
            return ats.ibmcareers_total(ref), "IBM's careers search's own total for an unfiltered ask"
        except Exception as exc:
            return None, str(exc)[:300]
    if kind == "eightfold":
        # AN EIGHTFOLD BOARD STATES ITS COUNT ON ITS LIST'S FIRST PAGE, after its
        # careers page answered as the ref's own group (ats.eightfold_total):
        # asked before the read, so a board past the giants line is never
        # walked page by page and is said as a giant, never as a board that did
        # not read (blind reviews of 2026-11-27: one counting 900 cost 91
        # requests before the door skipped it; one counting 1,200 was filed as
        # unreadable). Inside the door's plan the read takes the same two
        # answers (ats.eightfold_kept). Its words whole: they are the door's.
        try:
            return ats.eightfold_total(ref), "the Eightfold feed's own count (data.count)"
        except Exception as exc:
            return None, str(exc)[:300]
    if kind == "oracle":
        # (the reader asks the site's sales categories; the unfiltered
        # answer states the whole site's count of jobs: 2026-11-29). Its words
        # whole, as Phenom's and Eightfold's: they are the door's
        try:
            return ats.oracle_total(ref), "the Oracle Recruiting Cloud site's own count (TotalJobsCount) for an unfiltered search"
        except Exception as exc:
            return None, str(exc)[:300]
    if kind != "workday":
        return None, f"nothing here asks a {kind} board how many postings it holds"
    try:
        return ats.workday_total(ref), "Workday's own total for an empty search"
    except Exception as exc:
        return None, str(exc)[:70]


def lands_at(url: str) -> str:
    """Where an address ends up, asking robots.txt at every hop and reading
    no page. A seam of its own so a door that needs one landing address has
    one name to call, and a test has one name to stand in for.

    ONLY A 200 IS A LANDING. ats.resolve hands back the address of whatever
    answered last, so a 429, a 404 (the posting closed since the feed was
    read) or a 503 came back as "the landing", and the door wrote "one of its
    postings opens at <the address it asked>, which names no board" - a
    failure read as an answer, and put in the owner's queue. Here a final
    answer other than 200 raises, naming its status; a 429 is honoured at the
    host gate first (ats._back_off, Retry-After and all), as every other read
    honours it; a robots.txt refusal stays the refusal ats.follow raises.
    """
    resp = ats.follow(url, lambda u: ats._one(u, stream=True))
    try:
        status = getattr(resp, "status_code", None)
        where = str(getattr(resp, "url", "") or url)
        if status == 429:
            ats._back_off(where, resp)          # raises ats.RateLimited
        if status != 200:
            raise ats.AtsError(f"HTTP {status} for {where}")
        return where
    finally:
        try:
            resp.close()
        except Exception:                       # noqa: BLE001 - a stand-in response
            pass


# WHOSE ADDRESS IS IT. "Already tracked" was `host in website`, a substring
# test, so on 2026-12-24's file bi.com read as Masabi (masabi.com), rts.com as
# 33alerts.com, box.com as PlotBox and way.com as Everway: the submitter is
# told the wrong company's name, and a short address that is NOT on file is
# turned away as a duplicate of a stranger. Two addresses are the
# same site when their registrable hosts are EQUAL (www.acme.com, acme.com,
# jobs.acme.com), and on a host that rents out names (acme.github.io) only
# when the whole host is.
SHARED_HOSTS = ("github.io", "wixsite.com", "wordpress.com", "squarespace.com", "webflow.io",
                "weebly.com", "godaddysites.com", "myshopify.com", "azurewebsites.net",
                "herokuapp.com", "netlify.app", "vercel.app", "google.com", "notion.site",
                "carrd.co", "sharepoint.com")


def site_key(url: str) -> str:
    """What two addresses of one site have in common: the registrable host,
    or the whole host on a shared one. "" for nothing readable."""
    from link_check import registrable
    u = (url or "").strip()
    if not u:
        return ""
    host = (urllib.parse.urlparse(u if "://" in u else "https://" + u).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    reg = registrable(host)
    return host if reg in SHARED_HOSTS else reg


def already_tracked(url: str, records: list) -> dict | None:
    """The record on file whose website, or a brand's (simpleviewinc.com is
    Granicus's Simpleview: review, 2026-10-08), is this site."""
    key = site_key(url)
    if not key:
        return None
    for c in records:
        sites = [c.get("website") or ""] + [b.get("website") or "" for b in (c.get("brands") or [])
                                            if isinstance(b, dict)]
        if any(site_key(s) == key for s in sites):
            return c
    return None


def keep_file_format(path: pathlib.Path, like: str) -> str:
    """Put companies.json back in the format it was read in. admin.write_atomic
    writes indent=1 and the committed file is indent 2, so the bot's first
    real pull request would have been one new company inside a 2,470-record
    reformat that conflicts with every data commit after it. The same step the
    conference scrub takes (conference_scrub.keep_main_format), through the
    same serialiser; nothing is written unless the records come back equal.
    "" when all is well, else why not."""
    import merge_data
    now = path.read_text()
    if not like or now == like:
        return ""
    records = json.loads(now)
    text = merge_data.dumps_like(records, like)
    if json.loads(text) != records:
        return "companies.json would not come back the same in the committed format: left as written"
    if text != now:
        tmp = path.with_suffix(".json.format.tmp")
        tmp.write_text(text)
        tmp.replace(path)
    return ""


# WHERE A RECORD THE PUBLIC FORM ADDED SAYS IT CAME FROM. The bot's write is
# the only one whose journal entry cannot travel with it (journal_added), so
# the record itself carries its origin and the day.
FORM_SOURCE = "add-company form"


def journal_added(by: str = "bot:add-company", why: str = "") -> tuple[list, str]:
    """File the journal entry for each company the public form added that has
    none. Returns (ids journalled, refusal). Writes the journal only;
    companies.json is not touched.

    THE ENTRY CANNOT RIDE IN THE PULL REQUEST. The bot's write is journalled
    on the runner, and on 2026-12-24 the workflow was changed to stage the
    journal with the record. But every journalled write prunes the journal's
    oldest row into the month's archive and appends at its end, the journal
    is deliberately not merge=union, and main's journal changed on 12 of the
    17 days to 12-23 (7 commits that day): `git merge-file` of one appended
    line against main's copy stops with a conflict, GitHub's merge button
    cannot settle it by row, and the entry's id (the runner's count for the
    day) would usually be one main had already issued. A pull request that
    can never be merged with the button is no pull request.

    So the pull request carries companies.json alone, the record says where
    it came from (FORM_SOURCE, added_on), and the entry is written on main,
    after a person merged it, with an id main issues: by the weekly discovery
    run, or by hand (--journal-added). It is the add as it stands on file:
    before nothing, after the record, so admin_undo can take it back.

    NEVER TWICE. A record that any companies.json entry names is left alone,
    in the live journal or, once its entry has been pruned, in the archive
    (read only when the live journal does not settle it; the whole archive,
    2,451 rows on 2026-12-24, reads in 1.2 s). A second "add" of the same
    company would let an undo remove a record that months of work have since
    been written onto. The mark is the FIRST tag of `source`: the conference
    intake appends its floors after it."""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import admin
    import journal
    companies = admin.read_companies()
    live = journal.last_after_images(journal._entries())
    todo = [c["id"] for c in companies if isinstance(c, dict) and c.get("id")
            and str(c.get("source") or "").split(";")[0].strip() == FORM_SOURCE
            and c["id"] not in live]
    if todo:
        archived = journal.last_after_images(journal.archived_rows())
        todo = [cid for cid in todo if cid not in archived]
    if not todo:
        return [], ""
    without = [c for c in companies if c.get("id") not in todo]
    _eid, refusal = journal.record(
        "companies.json", without, companies, "add-company", by,
        why or f"added from the public form and merged by a person: {', '.join(todo)}")
    return ([], refusal) if refusal else (todo, "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?")
    ap.add_argument("--journal-added", dest="journal_added", action="store_true",
                    help="file the journal entry for each company the public form added "
                         "that has none (the pull request carries companies.json alone); "
                         "writes the journal only. No url")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--by", default=None,
                    help='who is adding it: "owner", or "bot:<label>"')
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--review", action="store_true",
                    help="first ask whether the company's own site says it sells "
                         "to US state and local government or schools "
                         "(scripts/sled_review.py); the public form's workflow "
                         "passes it, the --write pass does not")
    ap.add_argument("--reviews-today", dest="reviews_today", type=int, default=None,
                    help="submissions reviewed today, counted by the workflow; "
                         "over sled_review.MAX_PER_DAY no model is asked")
    ap.add_argument("--gate", default=None,
                    help='what add-company.yml decided before this step got the '
                         'model key: "run", "off", "stranger" or "cap"; anything '
                         'but "run" reads nothing and asks nothing')
    a = ap.parse_args()

    if a.journal_added:
        filed, refusal = journal_added(a.by or "bot:add-company")
        if refusal:
            print(f"REFUSED by the journal: {refusal}", file=sys.stderr)
            return 1
        print(f"{len(filed)} add(s) from the public form journalled"
              + (f": {', '.join(filed)}" if filed else ""))
        return 0
    if not a.url:
        ap.error("a url is required")
    url = a.url if a.url.startswith("http") else "https://" + a.url
    companies = json.loads((DATA / "companies.json").read_text())
    suppliers_path = DATA / "suppliers.json"
    suppliers = json.loads(suppliers_path.read_text()) if suppliers_path.exists() else []
    dupe = already_tracked(url, companies + suppliers)
    if dupe:
        # ALREADY ON THE BOARD IS NOT A FAILURE. Somebody submitted a company
        # we track; the honest answer is "we have it", and the caller needs to
        # tell that apart from "the site would not load". The public form's
        # workflow reported both as a red X, which reads as the submission
        # being broken when the board is simply already right.
        print(f"already tracked: {dupe['name']} ({dupe['id']})")
        return ALREADY_TRACKED

    if a.review:
        # BEFORE ANYTHING IS PROPOSED, and after the duplicate check, so a
        # company already on file costs no model call. Only "belongs" goes on
        # to a proposal; the other two are answered here and nothing is
        # written, whatever the rest of this function would have found.
        import sled_review
        got = sled_review.review(url, reviews_today=a.reviews_today, gate=a.gate)
        print(sled_review.report(got))
        print()
        if got["verdict"] == sled_review.NOT_SLED:
            return NOT_SLED
        if got["verdict"] != sled_review.BELONGS:
            return {sled_review.OFF: REVIEW_OFF,
                    sled_review.FEDERAL_ONLY: FEDERAL_ONLY,
                    sled_review.ABROAD_ONLY: ABROAD_ONLY,
                    sled_review.STRANGER: NOT_FROM_THE_FORM,
                    sled_review.CAP: DAY_IS_FULL}.get(got.get("held"), NEEDS_PERSON)

    home, fetch_note = fetch(url)
    if not home:
        print(f"could not read {url}: {fetch_note}", file=sys.stderr)
        return 1
    name, desc = guess_identity(home, url)
    ats_block, careers, notes = find_ats(url)
    if fetch_note:
        notes.insert(0, fetch_note)
    sector, category, confidence, why = guess_sector(f"{name} {desc} {home[:20000]}")

    verified, detail = (False, "no ATS found")
    if ats_block:
        verified, detail = verify(ats_block)

    entry = {
        "id": re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"),
        "name": name, "website": url, "location": None, "year_founded": None,
        "sector": sector, "category": category, "description": desc,
        "ats": ats_block or {"type": "unknown", "ref": None},
        "hiring": {"status": "Unknown", "note": "just added", "roles": [],
                   "checked": None},
    }

    if a.json:
        print(json.dumps({"entry": entry, "verified": verified, "detail": detail,
                          "sector_confidence": confidence, "sector_evidence": why,
                          "ats_notes": notes}, indent=1))
        return 0

    print(f"PROPOSED: {name}")
    print(f"  {url}")
    print(f"  {desc or '(no description found)'}")
    print()
    print(f"  sector    {sector or 'UNKNOWN'} / {category or 'UNKNOWN'}"
          f"   confidence: {confidence}")
    for w in why:
        print(f"            {w}")
    if not why:
        print("            nothing matched, so this needs a human to categorise")
    print(f"  ats       {ats_block or 'none found'}")
    for n in notes:
        print(f"            {n}")
    print(f"  board     {'VERIFIED, ' + detail if verified else 'NOT VERIFIED: ' + detail}")
    print()

    blockers = []
    # A NAME ALREADY ON THE BOARD. govqa.com's own title says "Granicus", its
    # owner, so the bot proposed a second Granicus - same id as the one on
    # file - and the write would have died in the journal with an error
    # nobody could read (launch work, 2026-10-08). The site is usually a brand
    # or an acquisition of the company we track; which, a person decides.
    # The same normaliser the candidate door trusts (promote_candidates):
    # legal suffixes and parentheticals off, a looser name matched on whole
    # words - and the part INSIDE a brand's parenthetical counts as a name too,
    # because "Simpleview (Granicus Destinations)" is what simpleviewinc.com
    # calls "Granicus Destinations" (review, 2026-10-08).
    import promote_candidates as pc
    known: dict = {}
    for c in companies:
        names = [c.get("name")] + list(c.get("also_known_as") or [])
        names += [b.get("name") if isinstance(b, dict) else b for b in (c.get("brands") or [])]
        for n in names:
            for part in [n] + re.findall(r"\(([^)]*)\)", n or ""):
                k = pc.norm(part)
                if k:
                    known.setdefault(k, c)
    same = next((c for c in companies if c.get("id") == entry["id"]), None) \
        or pc.same_company(pc.norm(name), known)
    if same:
        blockers.append(f"the site calls itself {name}, which is already on the board as "
                        f"{same['name']} ({same['id']}) - probably a brand or an "
                        f"acquisition of it; a person decides")
    if not sector:
        blockers.append("no sector could be inferred")
    elif confidence == "low":
        blockers.append(f"the sector guess rests on one incidental term, so "
                        f"{sector} / {category} needs confirming")
    if not verified:
        blockers.append("the board could not be read, so monitoring cannot be promised")
    if blockers:
        print("needs a human before it can be added:")
        for b in blockers:
            print(f"  - {b}")
    else:
        print("ready to add. Monitoring starts on the next daily build.")

    if a.write:
        if blockers:
            print("\nrefusing to write while blockers remain.", file=sys.stderr)
            return 1
        # THROUGH THE JOURNAL, like every other write to this file. This wrote
        # companies.json directly, so a company added by the public-submission
        # bot arrived with no before-image and no author, and admin_undo could
        # not take it back - on the one path where nobody is watching.
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        import admin
        # READ THROUGH THE ADMIN, or the journal refuses the write: it holds
        # the file's last read to catch a stale overwrite, and a bare
        # json.loads never registers one. Every bot write was refused this
        # way, so the public form never once opened a pull request (review,
        # 2026-10-08).
        on_file = admin.DATA / "companies.json"
        like = on_file.read_text()
        companies = admin.read_companies()
        by = a.by or "bot:add-company"
        if by.startswith("bot:"):
            # the bot's record says where it came from: its journal entry is
            # written on main after the merge (journal_added), from this mark
            entry.update(source=FORM_SOURCE, added_on=dt.date.today().isoformat())
        companies.append(entry)
        bad = admin.save_companies(companies, "add-company",
                                   why=f"added {entry['id']} from {url}",
                                   by=a.by or "bot:add-company")
        if bad:
            print(f"\nREFUSED by the journal: {bad}", file=sys.stderr)
            return 1
        odd = keep_file_format(on_file, like)
        if odd:
            print(f"\n{odd}", file=sys.stderr)
        print(f"\nappended to companies.json ({len(companies)} companies)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
