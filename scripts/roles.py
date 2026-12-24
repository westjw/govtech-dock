"""Classify any job title into a role family, and decide if a posting is US-based.

The tracker originally asked one question: is this an AE req? Everything else was
discarded before storage, so a company hiring twelve engineers and no sellers
looked identical to a company hiring nobody. For a job board that is fatal, and
for market intelligence it throws away the most useful signal there is: WHAT KIND
of hiring a company is doing tells you where it is in its life. Heavy engineering
means building. Heavy GTM means a go-to-market push. Heavy CS and field means
absorbing customers it already won.

Ordering carries the judgments. "Sales Engineer" is GTM, not engineering.
"Revenue Operations" is ops, not sales. "Associate General Counsel, Revenue" is a
lawyer, not a seller. Each is a specific decision and selftest.py pins them.
"""
from __future__ import annotations

import json
import pathlib
import re
import urllib.parse
from typing import NamedTuple

FAMILIES = ("gtm", "cs", "ops", "engineering", "product", "data", "policy",
            "ga", "exec", "field", "other")

LABEL = {
    "gtm": "GTM (sales, marketing, BD)",
    "cs": "Customer Success and Support",
    "ops": "Operations and RevOps",
    "engineering": "Engineering",
    "product": "Product and Design",
    "data": "Data, Analytics and Research",
    "policy": "Policy and Government Affairs",
    "ga": "G&A (finance, legal, people)",
    "exec": "Executive",
    "field": "Field, implementation and services",
    "other": "Unclassified",
}

# THE ROLE FILTER'S WORDS, the ones a VISITOR reads (2026-12-08, when the
# board opened on every SLED role: "the point of sledjobs is bigger than just
# sales"). LABEL above is the desk's, with its jargon (GTM, G&A); these are
# plain, and in the order the Role filter lists them. One table for the jobs
# tab (index.html FAM), the alerts page's Role select, the static company
# pages (build_site.FAM) and the emails; selftest::check_role_labels holds
# index.html, alerts.html and functions/api/alerts.js to it. The ids never
# change: board.json, the URL's fam= and every stored alert carry them.
# "Executives", not "Leadership", which is already the Level filter's word
# and would print two chips saying the same thing about different filters.
# cs and ga say what else they hold: support desks and call centres file
# under cs, executive assistants, procurement, facilities and clerks under ga.
# "Data & AI": a third of data's postings are AI and ML engineers (170 of 507
# on the 2026-12-08 board), beside analysts and data scientists.
ROLE_LABEL = {
    "gtm": "Sales & marketing",
    "engineering": "Engineering",
    "product": "Product & design",
    "data": "Data & AI",
    "cs": "Customer success & support",
    "field": "Field & implementation",
    "ops": "Operations",
    "ga": "Finance, HR, legal & admin",
    "exec": "Executives",
    "policy": "Policy & government affairs",
    "other": "Other",
}

# BOARDS WE SEARCH FOR SALES ROLES ONLY: these platforms are queried by sales terms or
# categories (scripts/ats.py: fetch_workday's "account executive" and "sales",
# PHENOM_TERMS, AMAZONJOBS_SEARCHES, IBMC_AREA, oracle_sales), so the board never sees
# the rest of such a company's hiring. build_site.sales_only_read says so on the page, and
# build_board.mark_waiting gives such a company no hiring phase (2026-12-08). index.html's
# SALES_ONLY_ATS is the same set (selftest::check_role_labels).
SALES_ONLY_ATS = frozenset({"workday", "phenom", "amazonjobs", "ibmcareers", "oracle"})

# THE GIANTS THAT SELL TO STATE AND LOCAL GOVERNMENT (owner, 2026-11-29).
# The wiring door skips a board of about 500+ open roles (wire_found.GIANT,
# his ruling of 2026-11-18). On 2026-11-29 he LIFTED that skip for the giants
# that sell to state and local government - these ten, by their id in
# data/companies.json - on one condition: such a board is kept SALES-FAMILY
# ROLES ONLY. Only a posting that is a SELLER'S (giant_keeps, below) reaches
# the company's postings; the rest is dropped where the board is read,
# counted and said in the nightly's output, and the role review then judges
# what is left as it always does.
#
# THE LIST AND THE RULE LIVE HERE AND NOWHERE ELSE. The door asks
# sled_giant() before each giants skip, and the crawl asks giant_drops() of
# every row it read: delete an id and that company is a giant like any other
# (skipped by the door, and read whole where a person wired it); empty the
# dict and the ruling is off. A company not listed here is never lifted,
# whatever it sells: the list is the owner's, by name, not a size or a sector.
SLED_GIANTS_RULING = "2026-11-29"
SLED_GIANTS = {
    "amazon-web-services": "AWS (Amazon Web Services)",
    "salesforce": "Salesforce",
    "ibm": "IBM",
    "oracle": "Oracle",
    "esri": "Esri",
    "trimble": "Trimble",
    "axon": "Axon",
    "palo-alto-networks": "Palo Alto Networks",
    "thomson-reuters": "Thomson Reuters",
    "jacobs": "Jacobs",
}
# "gtm" is LABEL's "GTM (sales, marketing, BD)": the one family the board
# files a sales role under. Customer success, operations and the rest are
# not sales families, and a giant's are not carried.
SALES_FAMILIES = ("gtm",)
# BUT THE FAMILY ALONE IS NOT A SELLER, AT A GIANT. family() is a keyword
# classifier whose broad gtm rule sits BEFORE engineering, finance and people,
# so "Senior Software Engineer, Sales Cloud", "Sales Tax Analyst", "Recruiter,
# Sales Organization", "Data Scientist, Growth", "Principal Product Manager,
# Revenue Cloud" and "Event Coordinator" are all "gtm" - and a giant lists
# thousands of titles with Sales, Revenue or Marketing as a product or a team
# (blind review, 2026-11-29). So a listed giant's board is kept to SELLERS:
# a title in a sales family that CARRIES A NUMBER (is_quota_carrying:
# account executive, account manager, sales executive / representative /
# manager / director, territory manager, regional or enterprise sales, named
# account, seller). The stricter rule is the simpler one: no list of words to
# keep growing, and the one definition of "a seller" the board already uses.
# WHAT IT DOES NOT KEEP, AT A GIANT: pre-sales (sales engineer, solutions
# architect), business development, partner and marketing roles, "sales
# specialist". Whether he wants those is the owner's call; widening it is this
# one function.


def sled_giant(company_id) -> bool:
    """Is this company one of the giants the owner lifted the giants skip
    for (2026-11-29)? By its id on file, exactly."""
    return isinstance(company_id, str) and company_id in SLED_GIANTS


def giant_keeps(title) -> bool:
    """Is this title a SELLER'S, which a listed giant's board is kept to: a
    title in a sales family that carries a number (is_quota_carrying)? See
    BUT THE FAMILY ALONE IS NOT A SELLER, AT A GIANT above."""
    return family(title) in SALES_FAMILIES and is_quota_carrying(title)


def giant_drops(company_id, title) -> bool:
    """Must this posting be dropped because its company is a listed giant,
    kept sales-family roles only, and the title is not a seller's
    (giant_keeps)? False for every company that is not listed."""
    return sled_giant(company_id) and not giant_keeps(title)


# A LISTED GIANT'S BOARD IS THE GIANT'S, WHATEVER COMPANY A POSTING IS FILED UNDER
# (2026-12-08). Prepared (Axon 911) is on file with its own careers page, and every role
# that page lists is an Axon Greenhouse posting (job-boards.greenhouse.io/axon/jobs/...).
# The giants rule keys on the company's id, so filed under "prepared" 23 of Axon's
# non-sellers (corporate accounting, fabrication, engineering) showed as SLED roles, and
# Axon's two sellers there were on the board twice. So a posting whose address is on a
# listed giant's OWN board - the board its record in data/companies.json reads
# (giant_boards) - is that giant's posting: the giant's own read carries it, under the
# giant's rules (sellers only, held until read), and under any other company it is left
# off (giants_posting), never noted as waiting and never shown twice. The crawl, the
# redraw, the takeover and a hand capture all ask it. The giant's own WEBSITE is its board
# too (blind review, 2026-12-08): Esri's Greenhouse board publishes every posting at
# www.esri.com/careers/<id>?gh_jid=<id>, which the ats ref alone never names. The
# company's card says what was left off and whose board it is (build_board's
# `on_giants_board`, never the title filter's count: build_site.scope_note).
_WD_POD = re.compile(r"wd\d+", re.I)
# the platforms whose posting address names the board in its first path segment
_SLUG_HOSTS = {"greenhouse": "greenhouse.io", "lever": "lever.co", "ashby": "ashbyhq.com"}
# hosts many employers' boards share, one employer to a first path segment
_SHARED_HOSTS = (*_SLUG_HOSTS.values(), "smartrecruiters.com", "workable.com", "myworkdaysite.com")


# A GIANT'S POSTING EMBEDDED ON ANOTHER COMPANY'S OWN SITE (2026-12-24, open problem
# co-giant-board-address-only): the address rule above reads a posting's host and path, so
# a page that embeds the giant's Greenhouse board (the shape Esri's own site uses:
# <its host>/careers?gh_jid=<id>) names no board of the giant's, and Axon's non-sellers
# would come back under Prepared the night its page switched. A Greenhouse job id (gh_jid,
# the number after /jobs/ on a Greenhouse address, the embed's token) and a Lever or Ashby
# job id (a UUID, or ashby_jid) is that one posting wherever it is shown, so a posting
# carrying an id that is on the giant's OWN rows (the rows its own board listed in the
# crawl, before any cut, and those on file) is the giant's too. Only the giants on
# Greenhouse, Lever or Ashby have such ids. A REDRAW knows the ids on file only (the
# giant's non-sellers are cut at its read and never stored), so it is the crawl that
# recognises an embedded non-seller; every redraw after it draws what that crawl kept.
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _job_ids(host: str, parts: list, query: dict) -> set:
    """The Greenhouse, Lever and Ashby job ids an address (lower-cased) carries."""
    ids = {v.strip() for v in query.get("gh_jid", []) if v.strip().isdigit()}
    if host == "greenhouse.io" or host.endswith(".greenhouse.io"):
        # /<board>/jobs/<id>, and the embed's job_app?for=<board>&token=<id>
        ids.update(parts[i + 1] for i, p in enumerate(parts[:-1])
                   if p == "jobs" and parts[i + 1].isdigit())
        ids.update(v.strip() for v in query.get("token", []) if v.strip().isdigit())
    for text in (*parts, *(v for vs in query.values() for v in vs)):
        ids.update(_UUID.findall(text))
    return ids


def _url_parts(url):
    """(host without "www.", path segments, query) of an address, lower-cased, or None."""
    if not isinstance(url, str):
        return None
    try:
        u = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return None
    host = (u.hostname or "").lower().removeprefix("www.")
    if not host:
        return None
    parts = [p for p in u.path.lower().split("/") if p]
    query = {k.lower(): [v.lower() for v in vs] for k, vs in urllib.parse.parse_qs(u.query).items()}
    return host, parts, query


def giant_boards(companies, rows=()) -> dict:
    """{giant id: (ats type, ats ref, website host, job ids)} for each listed giant on file
    with a board, read off its record in data/companies.json (never a list kept by hand).
    The website host is None where the record has none, or one on a host many employers
    share. The job ids are the Greenhouse, Lever or Ashby ids on the giant's own `rows`
    (dicts with company_id and url: the rows its board listed in a crawl, before any cut,
    and its rows on file), for a giant whose board is one of those; empty for the rest."""
    found: dict = {}
    for r in rows or ():
        cid = r.get("company_id") if isinstance(r, dict) else None
        if cid and sled_giant(cid) and (got := _url_parts(r.get("url"))):
            found.setdefault(cid, set()).update(_job_ids(*got))
    out = {}
    for c in companies or ():
        if not isinstance(c, dict) or not sled_giant(c.get("id")):
            continue
        a = c.get("ats") if isinstance(c.get("ats"), dict) else {}
        if a.get("type") not in (None, "unknown") and a.get("ref") is not None:
            ids = frozenset(found.get(c["id"], ())) if a["type"] in _SLUG_HOSTS else frozenset()
            out[c["id"]] = (a["type"], a["ref"], _site_host(c.get("website")), ids)
    return out


def _site_host(website) -> str | None:
    """A website's host without "www.", or None: no address, no dot, or a shared host."""
    if not isinstance(website, str) or not website.strip():
        return None
    w = website.strip()
    try:
        h = (urllib.parse.urlsplit(w if "://" in w else "https://" + w).hostname or "").lower()
    except ValueError:
        return None
    h = h.removeprefix("www.")
    if "." not in h or any(h == b or h.endswith("." + b) for b in _SHARED_HOSTS):
        return None
    return h


def _on_board(kind, ref, host: str, parts: list, query: dict) -> bool:
    """Is an address (its host, path segments and query, lower-cased) on this board?"""
    if kind in _SLUG_HOSTS:
        base = _SLUG_HOSTS[kind]
        if not isinstance(ref, str) or not (host == base or host.endswith("." + base)):
            return False
        if kind == "greenhouse" and parts[:2] == ["v1", "boards"]:
            parts = parts[2:]                      # the board's API, boards-api.greenhouse.io
        slug = ref.strip().lower()
        return bool(parts) and parts[0] == slug or slug in query.get("for", [])
    if kind == "workday" and isinstance(ref, (list, tuple)) and len(ref) == 3:
        # [tenant, pod, site] on <tenant>.<pod>.myworkdayjobs.com, or [pod, tenant, site] on
        # <pod>.myworkdaysite.com/recruiting/<tenant>/ (ats.workday_board): the tenant is the
        # company, on any pod and any site
        first, second = str(ref[0]).lower(), str(ref[1]).lower()
        tenant = first if _WD_POD.fullmatch(second) or not _WD_POD.fullmatch(first) else second
        if re.fullmatch(re.escape(tenant) + r"\.wd\d+\.myworkdayjobs\.com", host):
            return True
        at = parts.index("recruiting") + 1 if "recruiting" in parts else len(parts)
        return bool(re.fullmatch(r"wd\d+\.myworkdaysite\.com", host)) and parts[at:at + 1] == [tenant]
    if kind == "oracle":
        # '<host>|<site>', a two-string list of the same, or a bare host: the host is the tenant
        h = ref[0] if isinstance(ref, (list, tuple)) and ref else ref
        h = str(h).split("|", 1)[0].strip().lower().removeprefix("https://").rstrip("/")
        return bool(h) and host == h
    if kind == "amazonjobs":
        return host == "amazon.jobs"
    if isinstance(ref, str) and ref.strip().lower().startswith(("https://", "http://")):
        # a careers page of the giant's own (html, ibmcareers): its host and the hosts under
        # it - and on a host many employers share, its first path segment too
        try:
            r = urllib.parse.urlsplit(ref.strip())
            h = (r.hostname or "").lower().removeprefix("www.")
        except ValueError:                         # a ref that is no address reads as no board
            return False
        if not h or not (host == h or host.endswith("." + h)):
            return False
        if any(h == b or h.endswith("." + b) for b in _SHARED_HOSTS):
            first = [p for p in r.path.lower().split("/") if p][:1]
            return bool(first) and parts[:1] == first
        return True
    return False


def giants_posting(company_id, url, boards) -> str | None:
    """The listed giant whose own board this posting's address is on, or whose own rows
    carry this posting's Greenhouse, Lever or Ashby job id, when the posting is
    filed under another company (so it is left off there: the giant's own read carries it),
    or None. `boards` is giant_boards(); a giant's own posting is None (giant_drops judges
    it)."""
    if not boards or not isinstance(url, str) or sled_giant(company_id):
        return None
    got = _url_parts(url)
    if not got:
        return None
    host, parts, query = got
    carried = _job_ids(host, parts, query)
    for gid, board in sorted(boards.items()):
        kind, ref = board[0], board[1]
        site = board[2] if len(board) > 2 else None
        ids = board[3] if len(board) > 3 else ()
        if gid != company_id and (_on_board(kind, ref, host, parts, query)
                                  or bool(site) and (host == site or host.endswith("." + site))
                                  or bool(carried) and not carried.isdisjoint(ids)):
            return gid
    return None


# HOLD UNTIL READ (owner, 2026-11-30). He said the board was "pulling sooooo many
# non sled or even government roles" and, asked whether an unclear or unread role at
# a company that sells to business as well as government should show or wait, chose
# "hide until read". The first read of the new giant and Workday boards found 29 SLED
# roles in 272 sellers, and Fiserv's 61 were Sam's Club point-of-sale seats: a role
# at such a company has to be READ as selling to a state, a city or a school before
# it shows, instead of showing until somebody rules it off.
#   WHICH COMPANIES (for a SELLER): the listed giants (SLED_GIANTS, from the day they
#   are wired, so a new giant board cannot flood the board before anyone has read it)
#   and every company whose profile (data/scope_profiles.json, scope_review.py
#   profiles) says its buyers are `mixed` or `business-first`. A company with no
#   profile and not a giant does not hold its sellers: nobody has understood it yet,
#   and the daily review says so. (Every other role: see 2026-12-08 below.)
#   WHAT SHOWS: a role the title itself places in the public sector (build_board.
#   SLED_ROLE), and a role a person or a reader ruled in (scope_decisions.json,
#   in_scope true). Everything else waits, and is kept in data/held_roles.json so the
#   review can still read it. Federal and a ruling OFF still win.
HOLD_BUYERS = ("mixed", "business-first")
#
# EVERY SLED ROLE, NOT ONLY SELLERS (owner, 2026-12-08). "the list has to cover more
# than sales. anthropic just dumped a ton of new positions for coders specifically for
# sled", then "the point of sledjobs is bigger than just sales. sales is for me. the
# idea is that it should be a place for people looking for govtech companies or roles
# and companies to find employees and post jobs", and he chose "All SLED roles" for the
# jobs list's default. Until then only a SELLER waited: a held company's engineers
# showed unread, and once the list opens on every role that is ~2,033 US openings at
# mixed and business-first companies (Snowflake, Zscaler, Samsara, Fiserv...) and
# ~5,436 at 539 companies nobody has profiled (on the 2026-12-07 board) shown as SLED
# work without anyone having read the company. His 2026-11-30 rules carry over to
# every family: "you have to understand what the company does before you decide how
# to approach the jobs", and "hide until read". So a role that is NOT a seller's:
#   - shows where its title places it in the public sector (build_board.SLED_ROLE and
#     not NOT_OUR_GOV), at any company, or a reader read it in, or a person ruled it in;
#   - shows at a company whose profile says its buyers are GOVERNMENT-FIRST (STAFF_SHOW_
#     BUYERS) and that is not a giant: everyone there works for a public-sector
#     business, unless the title carries one of that profile's own federal_markers or
#     private_markers (profile_marker_pattern), when it waits like the rest;
#   - waits everywhere else: mixed, business-first and unknown profiles, the giants,
#     and every company with NO profile (nobody has understood it yet; the nightly
#     review writes profiles as it goes). At a mixed company the nightly review reads
#     it since 2026-12-11 (STAFF_READ_BUYERS below).
# Sellers wait at a held company (held_companies), and at a government-first one only
# when the title carries one of those markers (review of 2026-12-08). The one
# answer per company is hold_for(); build_board.out_of_scope() applies it, for the
# crawl and the redraw alike.
STAFF_SHOW_BUYERS = ("government-first",)
# THE NIGHTLY READ REACHES THEM AT A MIXED COMPANY (owner, 2026-12-11). Asked whether the
# roles that are not sellers' at a company that sells to government AND to businesses
# should be read ("Motorola shows 18 of 213 US roles, Verkada 22 of 229, Flock 0"), he
# answered "Read each one and show the SLED ones (~$0.35 a night)". So at a company whose
# profile says `mixed` (and that is not a listed giant, which keeps sellers only) a waiting
# role that is not a seller's, not placed outside the US, is read by the nightly review
# (review_roles.staff_phase) and shows once a reader ties THAT JOB to state or local
# government or education with its own words (build_board.read_in_ids), as a seller there
# does. A business-first company's other roles are NOT read: its own profile says its
# buyers are overwhelmingly private, and a public-sector seat there carries a title that
# places it (build_board.placed_in_sled), which shows without a read.
STAFF_READ_BUYERS = ("mixed",)
# THE BOARD'S SCOPE, BY NAME (2026-12-08). The crawl writes it into every data/history
# snapshot and --rescope into data/gate_rebaseline.json, so the site's gate can tell a
# night drawn under this rule from one drawn by older code (build_site._gate_week).
# BUMP IT, and re-run `build_site.py --rescope`, whenever the scope rule changes on purpose.
BOARD_SCOPE = "every-sled-role-2026-12-08"


def held_companies(profiles) -> set:
    """The ids of the companies whose SELLERS show only once read: the listed giants,
    and the companies whose profile says mixed or business-first buyers."""
    held = set(SLED_GIANTS)
    for cid, prof in (profiles or {}).items():
        if isinstance(prof, dict) and prof.get("buyers") in HOLD_BUYERS:
            held.add(cid)
    return held


class Hold(NamedTuple):
    """How one company's unread roles answer to HOLD UNTIL READ (hold_for).

    sellers  a seller waits until read (the company is in held_companies)
    staff    a role that is not a seller's waits until read
    markers  where staff show (government-first): the titles that wait all the same,
             sellers too, the profile's own federal_markers and private_markers, or None
    waiting  only when the profile file will not read (a crawl fails open): the
             openings already waiting at this company, which keep waiting"""
    sellers: bool
    staff: bool
    markers: "re.Pattern | None" = None
    waiting: "frozenset | None" = None


# a marker is a word or a name; a longer string in the list is a sentence about the
# markers ("none found on any ... page read"), never something a title says
_MARKER_WORDS = 6


def federal_marker_pattern(markers) -> "re.Pattern | None":
    """One pattern for a profile's federal_markers: each matched whole-word and in any
    case. A note in brackets is not part of the marker (profiles write "FHWA (only
    appears as a funding program ...", the bracket sometimes cut off by the profile's
    length cap), " / " separates two markers ("GSA / federal agency"), and a string
    with fewer than two letters or more than six words is no marker. None when nothing
    is left."""
    words = set()
    for m in markers if isinstance(markers, (list, tuple)) else ():
        if not isinstance(m, str):
            continue
        m = re.sub(r"\([^)]*(\)|$)", " ", m)
        for alt in re.split(r"\s+/\s+", m):
            alt = " ".join(alt.split()).strip(" ,;:-")
            if len(re.sub(r"[^A-Za-z]", "", alt)) < 2 or len(alt.split()) > _MARKER_WORDS:
                continue
            words.add(alt.lower())
    if not words:
        return None
    return re.compile("|".join(r"(?<!\w)" + r"\s+".join(re.escape(w) for w in alt.split()) + r"(?!\w)"
                               for alt in sorted(words)), re.I)


def profile_marker_pattern(prof) -> "re.Pattern | None":
    """The titles that wait at a GOVERNMENT-FIRST company all the same, read as
    federal_marker_pattern reads them: its profile's federal_markers (its federal seats)
    and private_markers (review of 2026-12-08: its private lines, named in its own
    profile, such as Circuit's hotel shuttles or Via's Citymapper app; a non-seller there
    showed as SLED work). Optional, set by hand. The profile's non_gov_markers are still
    never applied."""
    if not isinstance(prof, dict):
        return None
    words = []
    for key in ("federal_markers", "private_markers"):
        if isinstance(prof.get(key), (list, tuple)):
            words += list(prof[key])
    return federal_marker_pattern(words)


def hold_for(company_id, profiles, waiting=None) -> Hold:
    """THE ONE ANSWER, per company, to how its unread roles wait (owner, 2026-11-30 and
    2026-12-08; see STAFF_SHOW_BUYERS above). `profiles` is data/scope_profiles.json as
    a dict, or None when that file will not read: a crawl then FAILS OPEN (the giants
    hold as they always did, every other company's roles show as they did before
    2026-12-08) except that a role already waiting keeps waiting (`waiting`: the
    company's noted openings), so one damaged file cannot put thousands of unread roles
    on the board for a night (and the next night's fall trip the sanity gate's
    best-of-the-week for a week)."""
    giant = sled_giant(company_id)
    if profiles is None:
        return Hold(giant, giant, None, frozenset(waiting or ()))
    prof = profiles.get(company_id) if isinstance(profiles, dict) else None
    buyers = prof.get("buyers") if isinstance(prof, dict) else None
    if giant or buyers in HOLD_BUYERS:
        return Hold(True, True)
    if buyers in STAFF_SHOW_BUYERS:
        return Hold(False, False, profile_marker_pattern(prof))
    # unknown, or no profile at all: nobody has understood the company yet
    return Hold(False, True)


# Extraction artifacts. Some careers pages yield image filenames and stray markup;
# "Xplor_Logo_withTag_Color.png" is not an opening and must never reach the board.
JUNK = re.compile(r"\.(png|jpe?g|svg|gif|webp|pdf|css|js)\b|^\s*[\W_]+\s*$|"
                  r"^(logo|image|icon|banner|photo)\b|"
                  # a template's placeholder, published unfilled:
                  # Heron Power's "<insert job you excel at>" (2026-10-08)
                  r"^\s*<[^<>]*>\s*$|\binsert (a |your )?(job|role|title|position)\b|"
                  # Instructure's "General Job Template" (2026-10-08), and a
                  # capture of a referral form whose whole title was "Refer"
                  r"\bjob template\b|^\s*(refer|referral|apply|apply now|apply here)\s*$",
                  re.I)

# Talent-pool pages that never close. Counting them inflates every hiring number.
EVERGREEN = re.compile(
    r"general application|"
    # "Don't see your job...", "...don't see the right role?", "Don't see what
    # you're looking for?" - the old form wanted "a|the" then the noun at once
    r"don.?t see (a|an|any|the|your|what)\b|"
    r"talent (pool|community|network|pipeline)|future opportunit|open application|"
    r"future (positions|roles|openings|vacancies)|ongoing opportunit|"
    r"expression of interest|unsolicited application|resume drop|"
    r"opportunities await|"
    # "I Want to Work in Vulnerability Research & Exploit Engineering"
    # (Magnet Forensics, location TBD) is a pool, not a requisition
    r"\bi want to work\b|\binterested in working\b|"
    # "General Job Inquiry" (Wavetronix), "Open General Position" (BlueConduit)
    r"\bgeneral (job )?(inquir(y|ies)|position)\b|"
    r"speculative|join our (talent|network)|other opportunit|"
    r"submit your (resume|cv)|no (matching )?role|\(evergreen\)|\bevergreen\b|spontaneous application|interested in joining|"
    r"can.?t find|didn.?t find|general interest|future consideration|"
    r"create your own role", re.I)


def is_junk(title: str) -> bool:
    t = (title or "").strip()
    return not t or len(t) < 3 or bool(JUNK.search(t))


def is_evergreen(title: str) -> bool:
    return bool(EVERGREEN.search(title or ""))


# Real openings nobody reading this board may apply for. Minga published six,
# two of them quota-carrying, as "Account Executive (INTERNAL APPLICANTS
# ONLY)". Anchored on "only" and on the applicant noun, because "Internal
# Audit Manager" and "Internal Sales - Tendering Engineer" are real jobs.
INTERNAL_ONLY = re.compile(
    r"\binternal (applicants?|candidates?|employees?|staff) only\b|"
    r"\b(internal|employees?) only\b|\bfor internal (applicants?|candidates?)\b", re.I)


def is_internal_only(title: str) -> bool:
    return bool(INTERNAL_ONLY.search(title or ""))


# Words a company's name carries that a title never needs to repeat.
_NAME_FILLER = {"inc", "incorporated", "corp", "corporation", "co", "company", "llc",
                "ltd", "limited", "plc", "gmbh", "group", "holdings", "tech",
                "technologies", "technology", "the"}


def _name_key(s: str) -> str:
    s = re.sub(r"\([^)]*\)", " ", s or "").lower()
    return " ".join(w for w in re.findall(r"[a-z0-9]+", s) if w not in _NAME_FILLER)


def is_company_name(title: str, *names: str) -> bool:
    """A title that is only the employer's own name: a capture that read the
    page heading. "Aira Tech Corp." on Aira's careers page (2026-09-15)."""
    t = _name_key(title)
    return bool(t) and any(t == _name_key(n) for n in names if n)


def not_a_listing(title: str, *names: str) -> bool:
    """Everything that reaches a careers page and is not an opening a reader
    can apply for: extraction junk, a talent pool, an internal-only req, a
    placeholder, the employer's own name. Every path a title enters the
    board by asks this one question (launch audit, 2026-10-08: 18 such rows
    were live, across capture, crawl and the redraw of stored rows)."""
    return (is_junk(title) or is_evergreen(title) or is_internal_only(title)
            or is_company_name(title, *names))


RULES: list[tuple[str, re.Pattern]] = [
    # "Chief Services and Delivery Officer" has three words between chief and
    # officer, so a single \w+ never matched it.
    ("exec", re.compile(r"\b(chief[\w\s,&/-]{0,40}officer|chief of staff|"
                        r"\bc[efimoprt]o\b|founder|president\b|general manager)\b", re.I)),
    # Legal and admin before GTM: "Associate General Counsel, Revenue" matched the
    # GTM rule on the word "revenue" and read as a seller. It is a lawyer.
    ("ga", re.compile(r"\b(general counsel|counsel\b|paralegal|attorney|legal\b|"
                      r"office administrator|sales administrator)", re.I)),
    # Sales engineering is GTM even though "engineer" appears. Precedes engineering.
    ("gtm", re.compile(r"\b(sales engineer|solutions? (engineer|consultant|architect)|"
                       r"pre.?sales|technical account manager)\b", re.I)),
    # Policy is a real govtech lane, not a subspecies of marketing.
    ("policy", re.compile(r"\b(government affairs|public affairs|public policy|"
                          r"policy (manager|lead|advisor|analyst|director|counsel)|"
                          r"regulatory affairs|legislative|lobby|\w+ affairs\b|"
                          r"community engagement|civic engagement)\b", re.I)),
    ("ops", re.compile(r"\b(revenue operations|rev\s?ops|sales operations|"
                       r"business operations|biz\s?ops|deal desk|sales enablement|"
                       r"strategy (and|&) operations|strategy & ops|"
                       r"program manager|programme manager|transformation|"
                       r"strategy (principal|associate|manager|lead)|"
                       # "People/Talent Operations Manager" is HR, not business ops,
                       # and ops is tested before ga so it would win by position
                       r"deal operations|(?<!people )(?<!talent )operations "
                       r"(manager|lead|coordinator)|"
                       r"change manager|service delivery)\b", re.I)),
    # Bid and proposal work is how public-sector deals are actually won.
    ("gtm", re.compile(r"\b(proposals?\b|\bbids?\b|tenders?|\brfp\b|capture manager|"
                       r"account management|social media|brand marketing|"
                       r"strategic accounts?|account director|lead generation|"
                       r"partner (development|success)|alliances|enablement|"
                       r"campaign operations|commercial (director|development)|"
                       r"field marketer)\b", re.I)),
    ("gtm", re.compile(r"\b(account executive|account manager|sales|seller|"
                       r"paid media|website|seo\b|digital marketing|field marketing|"
                       r"product marketing|business development|\bbdr\b|\bsdr\b|"
                       r"territory|quota|marketing|demand gen\w*|growth|partnerships?|"
                       r"channel|revenue|go.to.market|\bgtm\b|brand|communications?|"
                       r"content|community manager|events?|account development|"
                       r"commercial (lead|manager|director|executive)|"
                       r"country (director|manager)|\bbd manager)\b", re.I)),
    ("cs", re.compile(r"\b(customer success|client success|customer experience|"
                      r"customer (engagement|service|trust|care)|"
                      r"support (analyst|lead|desk)|application support|"
                      r"technical success|technical solutions|"
                      r"customer delivery|client advocate|customer advocate|"
                      r"client services|account management associate|"
                      r"support (engineer|specialist|representative|manager|agent)|"
                      r"technical support|helpdesk|help desk|onboarding specialist|"
                      r"renewals?|call cent(er|re)|application specialist)\b", re.I)),
    ("field", re.compile(r"\b(implementation|deployment|professional services|"
                         r"training\b|curriculum|consultant\b|dispatcher|maintenance|"
                         r"mechanic|road supervisor|protection agent|fleet technician|"
                         r"service (supervisor|manager|technician)|utility worker|"
                         r"operator\b|driver\b|construction|superintendent|"
                         r"project manager|project engineer|"
                         r"safety (manager|coordinator|specialist)|"
                         r"solutions? delivery|field (service|technician|operations)|"
                         r"installation|trainer|technical program manager|"
                         r"assembler|material handler|machinist|fabrication|"
                         r"manufacturing (supervisor|technician|associate)|"
                         r"installer)\b", re.I)),
    ("data", re.compile(r"\b(data (scientist|engineer|analyst|architect|annotator)|"
                        r"business analyst|applied ai|analytics|"
                        r"scientist|research (scientist|engineer|lead)|machine learning|"
                        r"\bml\b|business intelligence|statistician)\b", re.I)),
    ("engineering", re.compile(r"\b(engineer|engineering|developer|programmer|software|"
                               r"member of technical staff|technical lead|"
                               r"site reliability|"
                               r"firmware|hardware|devops|\bsre\b|platform|"
                               r"infrastructure|security engineer|qa\b|test engineer|"
                               r"architect|technician|robotics|mechanical|electrical)\b",
                               re.I)),
    ("product", re.compile(r"\b(product manag\w*|product owner|vp,? (of )?product|"
                           r"product (specialist|lead)|director,? (of )?product|"
                           r"head of product|product design|technical writer|"
                           r"creative director|"
                           r"\bux\b|\bui\b|designer|design lead|user research)\b", re.I)),
    ("ga", re.compile(r"\b(recruit\w*|talent acquisition|people (ops|operations|"
                      r"relations|experience)|human resources|\bhr\b|fp&a|"
                      r"financial (analyst|planning)|collections|compensation|"
                      r"strategic sourcing|procurement|purchasing|vendor management|"
                      r"warehouse|facilities|finance|accountant|accounting|"
                      r"accounts (payable|receivable)|controller|payroll|compliance|"
                      r"executive assistant|office manager|administrative business "
                      r"partner|contracts? specialist|commercial contracts|"
                      r"\btax\b|pensions?|benefits? (analyst|specialist)|"
                      r"pricing|security governance|shipping|logistics|"
                      r"enrollment agent|clerk|"
                  r"administrative (assistant|manager|specialist|coordinator))\b", re.I)),
    # LAST, SO THEY ONLY CATCH TITLES NO RULE ABOVE PLACES. Each word below
    # decided the family every time it appeared in the Unclassified queue on
    # 2026-11-11, where two blind readers placed 1,060 of 1,272 titles from
    # their ads: appraiser 17/17 field, buyer 10/10 and billing 7/7 G&A,
    # database administrator 9/9 and developpeur 11/11 engineering, ventes and
    # comptes (French sales and account management) GTM. Left out because the
    # titles were mixed: "supply chain" (IT leads), "system administrator"
    # (Salesforce and CPQ admins) and "assessor" (clinical assessors).
    ("field", re.compile(r"\bappraisers?\b", re.I)),
    ("ga", re.compile(r"\b(buyers?|billing|people (and|&) culture|"
                      r"workplace (experience|services|operations)|contrats?|"
                      r"medical (coding|coder)|coding (specialist|validation)|"
                      r"validation coder)\b", re.I)),
    ("engineering", re.compile(r"\b(database administrator|\bdba\b|"
                               r"d[eé]veloppeu(r|se|r\(se\)|r\(euse\)))", re.I)),
    # "comptes" is account management only outside accounting: comptes
    # fournisseurs / clients / a payer are accounts payable and receivable.
    ("gtm", re.compile(r"\bventes?\b|"
                       r"\bcomptes?\b(?!\s+(fournisseurs|clients|[aà] payer|[aà] recevoir))|"
                       r"\bcompetitive (intelligence|insights?)\b", re.I)),
]


# Hand assignments from the admin queue, keyed by exact title. Some titles name
# a rank with no function - "Manager", "Executive", "Commercial Development" -
# and the family lives in the JD body, which the board does not fetch. There is
# no pattern to write for those, so the judgment is stored as data. A title that
# does suggest a rule still gets one below, with a selftest case.
_OVERRIDES: dict | None = None


def overrides() -> dict:
    global _OVERRIDES
    if _OVERRIDES is None:
        p = pathlib.Path(__file__).resolve().parent.parent / "data" / "family_overrides.json"
        try:
            raw = json.loads(p.read_text())
        except (OSError, json.JSONDecodeError):
            raw = {}
        _OVERRIDES = {k: v["family"] if isinstance(v, dict) else v
                      for k, v in raw.items()}
    return _OVERRIDES


def family(title: str) -> str:
    t = (title or "").strip()
    if not t:
        return "other"
    o = overrides().get(t)
    if o:
        return o
    for fam, pat in RULES:
        if pat.search(t):
            return fam
    return "other"


# GTM titles that do not carry a number: a TAM is post-sales, an SE supports a
# quota rather than owning one.
NOT_QUOTA = re.compile(r"technical account manager|sales engineer|solutions? "
                       r"(engineer|consultant|architect)|pre.?sales|"
                       r"account management associate", re.I)
QUOTA = re.compile(r"\b(account executive|account manager|sales (executive|"
                   r"representative|manager|director)|territory manager|"
                   r"regional sales|enterprise sales|named account|seller)\b", re.I)


def is_quota_carrying(title: str) -> bool:
    if family(title) != "gtm" or NOT_QUOTA.search(title or ""):
        return False
    return bool(QUOTA.search(title or ""))


NON_US = re.compile(
    # (?<!New ) England: "Associate Account Executive (New England)" in
    # Providence, RI was placed outside the US (launch audit 2, 2026-10-09)
    r"\b(EMEA|APAC|LATAM|United Kingdom|\bUK\b|(?<!New )England|Scotland|Wales|Ireland|"
    r"(?<!New )London|Manchester|Dublin|Limerick|Cork|Paris|France|Berlin|Munich|Germany|"
    r"Madrid|Barcelona|Spain|Amsterdam|Netherlands|Brussels|Belgium|Zurich|"
    r"Switzerland|Stockholm|Sweden|Oslo|Norway|Copenhagen|Denmark|Helsinki|"
    r"Warsaw|Poland|Prague|Budapest|Hungary|Vienna|Austria|Lisbon|Portugal|"
    # Tel[- ]Aviv, not "Tel Aviv": monday.com's board writes it hyphenated, and
    # the space-only spelling let "Tel-Aviv, IL" read as a US posting - IL being
    # Illinois as well as Israel's country code. Hyderabad joins for the same
    # reason, seven postings deep: the list knew Bangalore and Mumbai but not it.
    r"Milan|Rome|Italy|Athens|Greece|Istanbul|Turkey|Tel[- ]Aviv|Israel|Dubai|"
    # (?<!New ) - "Socorro, New Mexico" was reading as a posting outside the
    # United States, because the country's name is inside the state's.
    r"Toronto|Vancouver|Montreal|Ottawa|Canada|(?<!New )Mexico|Brazil|S[aã]o Paulo|"
    r"Argentina|Chile|Colombia|Sydney|Melbourne|Australia|Auckland|New Zealand|"
    r"Singapore|Tokyo|Japan|Seoul|Korea|Hong Kong|Shanghai|Beijing|China|"
    r"Bangalore|Bengaluru|Hyderabad|Mumbai|Delhi|India|Manila|Philippines|Jakarta|"
    r"Indonesia|Bangkok|Thailand|Vietnam|Johannesburg|South Africa|Nairobi|"
    r"Kenya|Cairo|Egypt|"
    # Added after four "Pakistan - Remote" AE roles reached a New York
    # shortlist banded "strong": the list knew a lot of Europe and nothing of
    # South Asia beyond India, so is_us returned None and the non-US branch of
    # the prescreen never fired.
    r"Pakistan|Islamabad|Lahore|Karachi|Bangladesh|Dhaka|Sri Lanka|Colombo|"
    r"Nepal|Kathmandu|Malaysia|Kuala Lumpur|Taiwan|Taipei|Bucharest|Romania|"
    r"Sofia|Bulgaria|Belgrade|Serbia|Zagreb|Croatia|Kyiv|Kiev|Ukraine|"
    r"Riga|Latvia|Vilnius|Lithuania|Tallinn|Estonia|Bratislava|Slovakia|"
    r"Ljubljana|Slovenia|Reykjav[ií]k|Iceland|Luxembourg|Malta|Cyprus|"
    r"Casablanca|Morocco|Tunis|Tunisia|Lagos|Nigeria|Accra|Ghana|"
    r"Abu Dhabi|\bUAE\b|Qatar|Doha|Riyadh|Saudi|Kuwait|Bahrain|Amman|Jordan|"
    r"Lima|Peru|Bogot[aá]|Quito|Ecuador|Montevideo|Uruguay|Asunci[oó]n|"
    r"San Jos[eé], Costa Rica|Costa Rica|Panama|Guatemala|Santo Domingo|"
    r"Dominican Republic|Guadalajara|Monterrey|Mexico City|CDMX|"
    # THE BOARD'S OWN SPELLINGS, 2026-12-08 (blind review of the all-roles board: 35
    # foreign rows showed in the US view on is_us None). Places as the boards write them -
    # "Frankfurt region", "München", "Gurugram, IND", "Office - Barrie, On", "Zaventem_EXC",
    # "Mississauga, Ontario" - and UKI (the UK and Ireland, "Enterprise Account Manager,
    # UKI"). Ontario and Stuttgart are US namesakes: "Ontario, CA" is California's,
    # "Stuttgart, AR" Arkansas's, and a board saying country US settles them (namesakes_only);
    # Lake Ontario is a lake.
    r"Frankfurt|M[uü]nchen|Muenchen|Stuttgart|D[uü]sseldorf|Deutschland|Groenlo|Vilvoorde|"
    r"Zaventem|Nanjing|Gurugram|Barrie|(?<!Lake )Ontario|UKI|"
    # read as US states by the code after them ("Chennai, TN, IN", "Noida, UP, IN",
    # "Bremen, Europe, DE") or by a "US" in the title ("Noida" / "(US Shift)"), and
    # the native names of namesakes ("Roma", "Torino", "Warszawa", "PRAHA"); Bremen
    # (Georgia, Indiana) and Roma (Texas) are US namesakes
    r"Chennai|Noida|(?<!New )Bremen|Roma|Torino|Warszawa|Praha|"
    # provinces a held note names bare ("Quebec Remote Work", "Victoria, British Columbia");
    # not New Brunswick, which New Jersey has a city of and boards write bare
    r"Qu[eé]bec|British Columbia)\b", re.I)
# A EUROPEAN GENDER TAG in a title: "(m/w/d)", "(w/m/d)", "(f/m/d)", "(m/w/x)", "(d/f/m)",
# "(m/f/n)", "(H/F)", "(F/H)" are how German, Austrian, Swiss, Dutch and French ads are
# written by law; Dutch "(m/v/x)", Austrian "(m/w/div.)", French bare "F/H" or "F/H/X".
# Each three-part one names m and carries d, x or n (divers, non-binary): "(M/W/F)"
# (Monday, Wednesday, Friday) and "(D/W/N)" (days, weekends, nights) are US shift tags.
# Read after the places (is_us): a location naming the US wins over it.
GENDER_TAG = re.compile(r"\((?=[^)]{0,16}m)(?=[^)]{0,16}[dxn])[mwfdv]\s?/\s?[mwfdv]\s?/\s?"
                        r"(?:[mwfdxn]|div\.?|divers)\)|"
                        r"(?<![\w/])\(?(?:h\s?/\s?f|f\s?/\s?h)(?:\s?/\s?[xn])?\)?(?![\w/])", re.I)
# The US by name, for a tagged ad: a code after a comma is as often the country's own
# ("Hamburg, DE", "Laval, QC, CA"), and "us" in "Join us" is a word
_US_WORD = re.compile(r"(?<![\w.])(?:USA|US|U\.S\.(?:A\.)?|(?i:United\s+States(?:\s+of\s+America)?))(?!\w)")
# a state code after a comma in a tagged ad, except the countries' own such ads come from
# or name ("Hamburg, DE", "Laval, QC, CA", "Pune, MH, IN")
_TAGGED_STATE = re.compile(r",\s*(?!(?:DE|CA|IN)\b)(?:" + "A[LKZR]|C[OT]|FL|GA|HI|I[DLA]|K[SY]|LA|M[EDAINSOT]|"
                           r"N[EVHJMYCD]|O[HKR]|PA|RI|S[CD]|T[NX]|UT|V[TA]|W[AVIY]|DC" + r")\b")
_JUST_MODE = re.compile(r"^\W*(?:(?:remote|hybrid|home\s*office|homeoffice|anywhere|virtual|flexible)\W*)*$", re.I)
# A location that names the US only to exclude it. "Remote (Outside of United
# States)" read as a US posting on its country name, and went to Google as a
# remote job open to US applicants (second review, 2026-10-08).
# "U.S." sits outside the trailing \b for the same reason as in US_HINT below:
# no word boundary follows a period, so "Outside the U.S." never matched
# (third review, 2026-10-08).
NOT_US = re.compile(r"\b(outside|excluding|except)\s+(of\s+)?(the\s+)?"
                    r"(?:(?:US|USA|United States)\b|U\.S\.)|\bnon[- ](?:US\b|U\.S\.)",
                    re.I)
# "U.S." is deliberately outside the trailing \b: a word boundary after a
# period needs a word character next, so "U.S. (Remote)" failed its own hint.
US_HINT = re.compile(r"\b(United States|USA?\b|remote.{0,12}\bus\b|"
                     r"\bus\b.{0,12}remote|nationwide)|U\.S\.", re.I)
# Cities that are unambiguously US and routinely appear without a state.
US_CITY = re.compile(r"\b(NYC|New York City|Los Angeles|Chicago|Boston|Seattle|"
                     r"Atlanta|Denver|Austin|Dallas|Houston|Phoenix|Philadelphia|"
                     r"San Francisco|Bay Area|Silicon Valley|Washington,? D\.?C\.?|"
                     r"Minneapolis|Detroit|Pittsburgh|Baltimore|Nashville|"
                     r"Charlotte|Portland, Oregon|Salt Lake City|Kansas City|"
                     r"St\.? Louis|San Diego|Sacramento|Tampa|Orlando|Miami)\b", re.I)
STATE = re.compile(r",\s*(A[LKZR]|C[AOT]|DE|FL|GA|HI|I[DLNA]|K[SY]|LA|M[EDAINSOT]|"
                   r"N[EVHJMYCD]|O[HKR]|PA|RI|S[CD]|T[NX]|UT|V[TA]|W[AVIY]|DC)\b")
# Spelled-out state names, minus the ones that are also common words or places
# elsewhere: Georgia is a country, Washington needs no help, and "Indiana"
# style names are safe. Built below, once STATE_NAMES exists.


AMBIGUOUS_STATE_NAMES = {"georgia"}      # also a country

# A CITY THAT IS NOT IN THE STATE ITS CODE NAMES. US_CODES below refuses two
# capitals that are not a state at all - UK, QB, UP, MH - but IL is Illinois and
# IN is Indiana, so a foreign address written with an ISO COUNTRY code passes
# every test here and files a desk six thousand miles from the job.
# "Hyderabad, Telengana, IN" is on the board today as an Indiana office, seven
# times, and reading Doorman-style card locations out of the html extractor adds
# "Tel-Aviv, IL" as an Illinois one four more.
#
# THE DATA DECIDES WHAT GOES IN HERE, exactly as it does for the "Berlin, DE"
# case a few paragraphs down: only spellings that actually appear, never a
# country list. A country list would have to refuse CA, IN, DE, MA and MD to be
# consistent, and this board carries real desks in every one of them.
# "Telengana" is the board's own spelling of Telangana and is the one that has
# to match.
NON_US_CITIES = {"tel-aviv", "tel aviv", "telengana", "telangana"}
_NON_US_CITY_RE = re.compile(
    r"\b(" + "|".join(re.escape(n) for n in sorted(NON_US_CITIES,
                                                   key=len, reverse=True)) + r")\b",
    re.I)


# ---------------------------------------------------------------- territory
STATE_CODES = {
    "AL","AK","AZ","AR","CA","CO","CT","DE","FL","GA","HI","ID","IL","IN","IA",
    "KS","KY","LA","ME","MD","MA","MI","MN","MS","MO","MT","NE","NV","NH","NJ",
    "NM","NY","NC","ND","OH","OK","OR","PA","RI","SC","SD","TN","TX","UT","VT",
    "VA","WA","WV","WI","WY","DC"}
STATE_NAMES = {
    "alabama":"AL","alaska":"AK","arizona":"AZ","arkansas":"AR","california":"CA",
    "colorado":"CO","connecticut":"CT","delaware":"DE","florida":"FL","georgia":"GA",
    "hawaii":"HI","idaho":"ID","illinois":"IL","indiana":"IN","iowa":"IA",
    "kansas":"KS","kentucky":"KY","louisiana":"LA","maine":"ME","maryland":"MD",
    "massachusetts":"MA","michigan":"MI","minnesota":"MN","mississippi":"MS",
    "missouri":"MO","montana":"MT","nebraska":"NE","nevada":"NV",
    "new hampshire":"NH","new jersey":"NJ","new mexico":"NM","new york":"NY",
    "north carolina":"NC","north dakota":"ND","ohio":"OH","oklahoma":"OK",
    "oregon":"OR","pennsylvania":"PA","rhode island":"RI","south carolina":"SC",
    "south dakota":"SD","tennessee":"TN","texas":"TX","utah":"UT","vermont":"VT",
    "virginia":"VA","washington":"WA","west virginia":"WV","wisconsin":"WI",
    "wyoming":"WY","district of columbia":"DC"}

# Word-bounded spelled-out state names, for is_us. Georgia is excluded: it is
# also a country, and NON_US is checked first only for cities inside it.
STATE_NAME_RE = re.compile(
    r"\b(" + "|".join(re.escape(n) for n in sorted(STATE_NAMES)
                       if n not in AMBIGUOUS_STATE_NAMES) + r")\b", re.I)
# A US STATE BESIDE A NAMESAKE, for _us_namesake, read inside the location or the title
# alone (never the location's last word with the title's first: "London" + "SC Cleared
# Developer" is not London, South Carolina). A code in capitals or a name in any case,
# Georgia too (after a namesake it is the state: "Athens, Georgia"):
# - after a comma, past an optional " County" or " City": "Manchester, NH", "Dublin,
#   California", "Ontario County, NY", "Panama City, FL", "Dublin, Ohio, United States";
# - joined by an underscore, as boards name an office: "FL_Melbourne_Office",
#   "OH_Dublin_Office", "Dublin_Ohio_Remote".
# A bare space or a bracket is not enough: "PARIS LA DEFENSE", "SANDYFORD, CO DUBLIN",
# "London OR Dublin", "Amsterdam (NH)" are not US (second blind review, 2026-12-08).
_US_CODE = (r"A[LKZR]|C[AOT]|DE|FL|GA|HI|I[DLNA]|K[SY]|LA|M[EDAINSOT]|N[EVHJMYCD]|O[HKR]|"
            r"PA|RI|S[CD]|T[NX]|UT|V[TA]|W[AVIY]|DC")
_US_NAME = "|".join(re.escape(n).replace(r"\ ", r"\s+")
                    for n in sorted(STATE_NAMES, key=len, reverse=True))
_NAMESAKE_AFTER = re.compile(r"(?P<county>\s+(?i:county|city))?\s*,\s*"
                             r"(?:(?P<us>(?:(?i:United\s+States|USA)|US)\b|U\.S\.(?:A\.)?)|(?P<code>" + _US_CODE
                             + r")\b|(?P<name>(?i:" + _US_NAME + r"))\b)")
# "Stuttgart AR", "Roma TX 78584": a code with no comma, ending the place (not "PARIS LA DEFENSE")
_NAMESAKE_AFTER_BARE = re.compile(r"\s+(?P<code>" + _US_CODE + r")(?=\s*$|\s*[,;(]|\s+\d)")
_NAMESAKE_AFTER_OFFICE = re.compile(r"_(?:(?P<code>" + _US_CODE + r")|(?P<name>(?i:" + _US_NAME
                                    + r")))(?=_|\s|$)")
_NAMESAKE_BEFORE_OFFICE = re.compile(r"(?:^|[\s(/,;_])(?:(?P<code>" + _US_CODE + r")|(?P<name>(?i:"
                                     + _US_NAME + r")))_$")
# a state name that is also a city: after a namesake it is the next place in a list
# ("London, New York", "London, Washington DC") unless the country follows it
_CITY_STATE_NAMES = {"new york", "washington"}
# THE COUNTRY FIRST, then the state, then the city: "US-California-Ontario" (Cloudera's
# Workday board writes "US-California-San Jose"), "United States, California, Ontario".
# The state is needed: "United States, London" is a list of two places.
# ...or the country, a dash or a bar, then the city: "US - Atlanta" (Tricentis's Workday
# board), "United States - Milpitas (Hybrid)", "US | Ontario"; a comma alone is a list
_US_FIRST_CITY = re.compile(r"(?:^|[\s,;(/])(?:US|USA|(?i:United\s+States(?:\s+of\s+America)?))\s*[-|]\s*$")
_US_FIRST = re.compile(r"(?:^|[\s,;(/])(?:US|USA|(?i:United\s+States(?:\s+of\s+America)?))\s*[-,/|]\s*"
                       r"(?:" + _US_CODE + r"|(?i:" + _US_NAME + r"))\s*[-,/|]\s*$")
_US_AFTER = re.compile(r"\s*,\s*(?:(?i:United\s+States|USA|US)\b|U\.S\.)")
# a place and a comma before: "Waterloo, Ontario" names the province - unless that place
# ends in a US state, where Ontario starts the next place ("Riverside, CA, Ontario, CA")
# what a posting writes after a namesake to say which one it is: a code ("London, GB",
# "Melbourne, VIC", "Vancouver, CA") or a foreign place ("Panama City, Panama"); another
# city of a territory, a shift or a sector says nothing ("Melbourne, Orlando & Tampa")
# a work mode before the comma is no place: "(Hybrid, Ontario)", "-Hybrid, Ontario, CA"
_MODE_BEFORE = re.compile(r"(?<!\w)(?i:remote|hybrid|on-?site|in[- ]office|office|flexible|home|virtual)\s*,\s*$")
_LIST_SEP = re.compile(r";|\||\bor\b|\band\b|&")
_COMMA_AFTER = re.compile(r"(?:\s+(?i:city|county))?\s*,\s*")
_QUALIFIED = re.compile(_COMMA_AFTER.pattern + r"[A-Z]{2,3}\b")
_PLACE_BEFORE = re.compile(r"[A-Za-z][\w .'-]*,\s*$")
_STATE_BEFORE = re.compile(r"(?:^|[\s,(/;])(?:" + _US_CODE + r"|(?i:" + _US_NAME + r"))\s*,\s*$")

REGIONS = {
    "Northeast": {"NY","NJ","CT","MA","PA","RI","VT","NH","ME","MD","DE","DC"},
    "Southeast": {"FL","GA","NC","SC","VA","WV","TN","KY","AL","MS","AR","LA"},
    "Midwest": {"OH","MI","IN","IL","WI","MN","IA","MO","ND","SD","NE","KS"},
    "Southwest": {"TX","OK","NM","AZ"},
    "West": {"CA","OR","WA","NV","ID","UT","CO","MT","WY","AK","HI"},
}
REGION_WORDS = {
    "northeast":"Northeast","north east":"Northeast","new england":"Northeast",
    "mid-atlantic":"Northeast","mid atlantic":"Northeast","tri-state":"Northeast",
    "east coast":"Northeast","eastern":"Northeast",
    "southeast":"Southeast","south east":"Southeast","gulf coast":"Southeast",
    "midwest":"Midwest","mid-west":"Midwest","great lakes":"Midwest",
    "southwest":"Southwest","south west":"Southwest",
    "west coast":"West","western":"West","pacific northwest":"West","pnw":"West",
    "mountain west":"West",
}

REMOTE_RE = re.compile(r"\bremote\b|\bwork from home\b|\bwfh\b|\banywhere\b", re.I)
HYBRID_RE = re.compile(r"\bhybrid\b", re.I)
ONSITE_RE = re.compile(r"\bon-?site\b|\bin-?office\b|\bin-?person\b", re.I)


# A DIRECTION IN FRONT OF A CONTINENT IS NOT A US REGION. "eastern" and
# "western" are in REGION_WORDS for "Eastern Territory" and "Western Region",
# and they also match "Eastern Europe" and "Western Canada". Four live
# quota-carrying postings asserted a US region they do not have: MSAB's
# "Account Executive Eastern Europe" rendered on the public jobs tab as
# "Northeast (territory)", and Via, Versaterm and Dataminr did the same. A
# seller filtering to the Northeast got a job in Poland.
#
# Exactly the shape of the [A-Z]{2} trap pinned in CITY_CASES, where
# "London, UK" and "Montreal, QB" filed postings at US states that do not
# exist - and of the "Tel-Aviv, IL" case, where a real state code names a
# foreign country. The obvious fix, dropping the bare direction words from
# REGION_WORDS, silently breaks every genuine territory title, so the guard
# is on what FOLLOWS the word rather than on the word itself.
_FOREIGN_AFTER = re.compile(
    r"\s*(europe|asia|africa|canada|australia|latin america|south america|"
    r"central america|emea|apac|latam|anz|middle east|uk|ireland|india|"
    r"japan|china|germany|france|nordics|benelux)\b", re.I)


def _region_of(codes: set, text_low: str) -> str | None:
    for word, reg in REGION_WORDS.items():
        for m in re.finditer(r"\b" + re.escape(word) + r"\b", text_low):
            if _FOREIGN_AFTER.match(text_low, m.end()):
                continue          # "Eastern Europe" is not the Northeast
            return reg
    if codes:
        for reg, members in REGIONS.items():
            if codes & members and codes <= members:
                return reg
    return None


# "Washington, D.C.", "Washington DC" and "Washington, District of Columbia" -
# the seat of a great many govtech roles, spelled a way neither the two-letter
# nor the state-name pattern below catches on its own.
_DC = re.compile(r"\bwashington,?\s*(?:d\.?\s*c\.?|district of columbia)", re.I)


def _codes_in(text: str) -> set:
    """Every US state this text names.

    A STATE NAME INSIDE A CITY'S NAME IS NOT A SECOND STATE, and counting it as
    one costs a desk. geography() reads two codes as a coverage list and refuses
    to name an office, which is right for "Ohio, Michigan" and wrong for
    "Washington, DC": the word Washington there is the city, and the posting was
    filed with no office at all. Eighteen postings lost a real desk this way -
    sixteen in DC, on a board about government technology, plus Kansas City.

    Two narrow readings fix it, and neither touches a genuine two-state list:

      "washington" attached to any spelling of D.C. is the city, so the whole
      phrase comes out before the state names are counted. Bare "Washington"
      is untouched and still means the state.

      A state name followed by "City" is part of the city's name - Kansas City,
      Nevada City, Iowa City - so it is not counted as a SECOND state.

    "Ohio, Michigan" and "Indiana, Kentucky, Tennessee" match neither reading
    and still come back as the multi-state lists they are.

    AND THE "City" READING NEVER EMPTIES THE ANSWER. Taken unconditionally it
    cost forty postings their state: a location field reading only "New York
    City" or "Kansas City" has no other state to fall back on, and geography()
    pins a seat to a bare state when it can get nothing better. Dropping the
    only code on offer turned a New York pin into no location at all - trading
    eighteen recovered desks for forty lost ones. So the strict reading applies
    only while something else survives it, which is precisely the case it was
    written for.
    """
    text = text or ""
    bare = {c for c in re.findall(r"\b([A-Z]{2})\b", text) if c in STATE_CODES}
    low = _DC.sub(" ", text.lower())

    def named(strict: bool) -> set:
        return {code for name, code in STATE_NAMES.items()
                if name not in AMBIGUOUS_STATE_NAMES
                and re.search(r"\b" + re.escape(name) + r"\b"
                              + (r"(?!\s+city\b)" if strict else ""), low)}

    return (bare | named(True)) or named(False)


# "City, ST" - the shape a location field uses for an office. The city part
# excludes digits so "9-5, TX" style noise cannot match.
_CITY_ST = re.compile(r"([A-Z][A-Za-z .'-]{1,40}?),\s*([A-Z]{2})\b")

# "City, Full State Name", with an optional country after it. This is the same
# fact in a different dress and the office parser used to see only the first
# form, which is why 917 postings naming a real city resolved to no desk at
# all: "San Francisco, California", "New York, New York, United States" and
# "BOSTON, MASSACHUSETTS, UNITED STATES" are every bit as much an address as
# "San Mateo, CA". Measured before this existed: 961 of 4,353 postings had a
# city. A distance filter built on that would have been answering "nothing
# near you" for most of the board.
#
# Georgia stays out via AMBIGUOUS_STATE_NAMES for the same reason it is
# excluded everywhere else here - it is also a country, and "Tbilisi, Georgia"
# is not an office in Atlanta.
_CITY_STATENAME = re.compile(
    r"([A-Z][A-Za-z .'-]{1,40}?),\s*(" +
    "|".join(re.escape(n) for n in sorted(STATE_NAMES, key=len, reverse=True)
             if n not in AMBIGUOUS_STATE_NAMES) +
    r")\b", re.I)

# The two-letter group above matches ANY two capitals, which is not the same
# thing as a US state. "London, UK" was being filed as a US office in a state
# called UK, and so were Cambridge UK, Montreal QB, Noida UP, Pune MH and
# "California, US" - 24 postings at 16 places that do not exist, every one of
# which would have turned up in a search for desks near a US city. A code is a
# state only if it is one.
US_CODES = frozenset(STATE_NAMES.values())

def _office_from(loc: str):
    """A city and state out of a location field, or None.

    Tries the strictest reading first. Returns the city in Title Case because
    boards shout: "BOSTON, MASSACHUSETTS, UNITED STATES" is the same desk as
    "Boston, MA" and must not sort or de-duplicate as a different one.
    """
    if not loc:
        return None
    if _NON_US_CITY_RE.search(loc):
        return None                       # an ISO country code, not a state
    if _DC.search(loc):
        return {"city": "Washington", "state": "DC"}
    m = _CITY_ST.search(loc)
    if m and m.group(2) in US_CODES:
        c = _clean_city(m.group(1).strip())
        return {"city": _title(c), "state": m.group(2)} if c else None
    m = _CITY_STATENAME.search(loc)
    if m:
        c = _clean_city(m.group(1).strip())
        return ({"city": _title(c), "state": STATE_NAMES[m.group(2).lower()]}
                if c else None)
    return None


def _clean_city(raw: str) -> str | None:
    """The city out of a phrase that merely ends in one.

    The pattern's city group starts at the first capital before the comma, so
    a location field that says more than an address hands back the whole
    sentence: "in-office preferred in San Mateo, CA" produced a city called
    "in-office preferred in San Mateo", which then became its own row in a
    city list and its own geocoder lookup. Five of those were on the board.

    A city is the TRAILING run of capitalised words, so this walks back from
    the end and stops at the first word that is not part of a name - the
    lowercase connector in "preferred in San Mateo", the dash in "Production
    AMP - Commerce City", the country in "United States - San Francisco".
    Capped at four words: "Salt Lake City" is three and nothing real is more.

    Returns None rather than a guess when nothing survives.
    """
    words = raw.replace("\u2013", "-").split()
    out = []
    for w in reversed(words):
        if len(out) == 4:
            break
        # a name word starts with a capital; a particle is only kept between
        # two of them, never as the first word of the result
        if w[:1].isupper() and w not in ("-",):
            out.append(w)
        elif out and w.lower() in ("of", "de", "la", "le", "el") :
            out.append(w)
        else:
            break
    if not out:
        return None
    return " ".join(reversed(out)).strip(" -,")


def _title(city: str) -> str:
    """Title Case that leaves already-mixed names alone.

    "BOSTON" -> "Boston", but "McLean" and "DeKalb" are not "Mclean" and
    "Dekalb": a name a person capitalised deliberately is not ours to flatten.
    """
    if city.isupper() or city.islower():
        return " ".join(w[:1].upper() + w[1:].lower() for w in city.split())
    return city


def geography(location_text: str, title: str = "") -> dict:
    """Three separate facts about a posting, each honest about absence.

      territory  what the ROLE COVERS. Territory sales put the geography in
                 the TITLE and the company HQ in the location field:
                 "Enterprise AE - NY, MA, VT, NH" listed as "Denver, CO".
                 Reading only the location field files a Northeast territory
                 under Colorado, so the title wins. stated=False is a real,
                 renderable state: "territory not stated", never invented.
      office     where the JOB SITS, read only from the location field, and
                 only when it names one place. A location listing several
                 states is a coverage or hiring-eligibility list, not a desk.
      work_mode  remote / hybrid / onsite exactly as STATED, else
                 "not stated". A bare city is an office, not proof of onsite:
                 conflating them is how a field role gets filed as desk-bound.
    """
    title = title or ""
    loc = location_text or ""
    blob = f"{title} {loc}"

    # ---- territory: the title's geography, then an explicit multi-state list
    t_codes = _codes_in(title)
    t_region = _region_of(t_codes, title.lower())
    loc_codes = _codes_in(loc)
    if not t_codes and not t_region and len(loc_codes) > 1 \
            and re.search(r"\b(territory|regional)\b", title, re.I):
        t_codes = loc_codes            # "Territory Manager" over "TX, OK"
    if not t_region:
        t_region = _region_of(t_codes, "")
    territory = {"states": sorted(t_codes), "region": t_region,
                 "stated": bool(t_codes or t_region)}

    # ---- office: one nameable place in the location field, or nothing
    office = None
    found = _office_from(loc)
    if found and len(loc_codes) <= 1:
        office = found
    elif len(loc_codes) == 1 and not REMOTE_RE.search(loc) \
            and not _NON_US_CITY_RE.search(loc):
        # a bare "Texas" or "TX" with no city still pins the seat to a state.
        # Not when the code belongs to a foreign address, though: refusing
        # "Tel-Aviv, IL" a CITY and then handing back a bare Illinois desk moves
        # the wrong answer rather than removing it, and the state page is where
        # it would show up either way.
        office = {"city": None, "state": next(iter(loc_codes))}

    # ---- work mode: only what the posting says
    if REMOTE_RE.search(blob) and not ONSITE_RE.search(blob):
        mode = "remote"
        office = None                  # "Remote - NY" is eligibility, not a desk
    elif HYBRID_RE.search(blob):
        mode = "hybrid"
    elif ONSITE_RE.search(blob):
        mode = "onsite"
    else:
        mode = "not stated"

    return {"territory": territory, "office": office, "work_mode": mode}


def territory(location_text: str, title: str = "") -> dict:
    """The flat legacy shape some consumers still read; geography() is the
    source of truth. states/region here are TERRITORY facts only."""
    g = geography(location_text, title)
    return {"states": g["territory"]["states"], "region": g["territory"]["region"],
            "work_mode": g["work_mode"]}


# ---------------------------------------------------------------- seniority
# A proxy for the years a JD will ask for, derivable from the title alone. Actual
# years live in the JD body, which is not fetched for every posting.
_LEAD = re.compile(r"\b(chief|\bc[efimoprt]o\b|founder|president|vp\b|"
                   r"vice president|head of|general manager)\b", re.I)
_SENIOR = re.compile(r"\b(senior|sr\.?|principal|staff|lead\b|director|"
                     r"strategic|major|enterprise)\b", re.I)
_JUNIOR = re.compile(r"\b(junior|jr\.?|associate|entry|intern|apprentice|"
                     r"assistant|graduate|trainee|\bsdr\b|\bbdr\b|"
                     r"sales development (rep|representative)|"
                     r"business development (rep|representative))\b", re.I)


def seniority(title: str) -> str:
    t = title or ""
    if _LEAD.search(t):
        return "leadership"
    if _SENIOR.search(t):
        return "senior"
    if _JUNIOR.search(t):
        return "junior"
    return "mid"


# A COUNTRY CODE FIRST, then a state: "US - FL - Melbourne Facility".
US_PREFIX = re.compile(r"\s*(?:US|USA)\s*[-,/]\s*(A[LKZR]|C[AOT]|DE|FL|GA|HI|I[DLNA]|"
                       r"K[SY]|LA|M[EDAINSOT]|N[EVHJMYCD]|O[HKR]|PA|RI|S[CD]|T[NX]|"
                       r"UT|V[TA]|W[AVIY]|DC)\b")
# FOREIGN CITY NAMES THAT ARE ALSO US CITIES. Followed by a US state code they
# are the US one: "Manchester, NH", "Dublin, OH / Hybrid" (OCLC's eight) and
# "Vancouver, WA" were all placed outside the US (launch audit 2). Only these
# names: "Tel-Aviv, IL" must stay Israel, IL being its country code too.
US_NAMESAKES = {"manchester", "dublin", "melbourne", "paris", "athens", "rome",
                "cairo", "lima", "london", "vancouver", "berlin", "warsaw",
                "amsterdam", "milan", "belgrade", "panama", "ontario", "stuttgart",
                "bremen", "roma", "praha", "vienna"}


# A namesake's own COUNTRY code that is also a US state code: "Vancouver, CA"
# and "London, CA" are Canada, "Berlin, DE" Germany, "Panama, PA" Panama.
# Boards do write ISO codes - "Melbourne, AU", "London, GB", "Dublin, IE".
_NAMESAKE_HOME = {"vancouver": "CA", "london": "CA", "berlin": "DE", "panama": "PA",
                  "stuttgart": "DE", "bremen": "DE"}


def _ontario_province(seg: str, m: "re.Match", after) -> bool:
    """Ontario after a place and a comma is the province ("Waterloo, Ontario, CA"), unless
    that place ends in a US state ("Riverside, CA, Ontario"), names Ontario itself (ADP's
    "Ontario, Ontario, CA, US", a venue's "Ontario Convention Center, Ontario, CA"), or a
    county follows it, or a US state ("Snake River Plant, Ontario, OR"), or "CA" and the US
    ("Remote, US, Ontario, CA, US")."""
    if m.group(0).lower() != "ontario" or not _PLACE_BEFORE.search(seg, 0, m.start()) \
            or _MODE_BEFORE.search(seg, 0, m.start()):
        return False
    item = seg[:m.start()]
    item = item[max(item.rfind(";"), item.rfind("|")) + 1:]
    # a state after it is the US's unless it is "CA", Canada's code as well as California's
    us_state = after and (after.group("name") or after.group("code") not in (None, "CA"))
    return not _STATE_BEFORE.search(seg, 0, m.start()) and "ontario" not in item.lower() \
        and not (after and (after.group("county") or us_state or _US_AFTER.match(seg, after.end())))


def _qualified(seg: str, raw: str, m: "re.Match") -> bool:
    """Whether the posting says itself which place a namesake is: a code or a foreign place
    after a comma, or Ontario as the province. Neither a board's country nor another mention
    settles it. The same name after the comma, a US city by its state, is the place itself
    written twice (ADP's "Minneapolis, Minneapolis, MN, US")."""
    after = _COMMA_AFTER.match(seg, m.end())
    nxt = after and NON_US.match(seg, after.end())
    if nxt and nxt.group(0).lower() == m.group(0).lower() and _us_namesake(seg, raw, nxt):
        return False
    return bool(_QUALIFIED.match(seg, m.end())) or bool(nxt) \
        or _ontario_province(seg, m, _NAMESAKE_AFTER.match(seg, m.end()))


def _us_namesake(seg: str, raw: str, m: "re.Match") -> bool:
    """Whether a NON_US hit is a US city of the same name, by the US state written beside
    it in the same part (the location or the title): `seg` is that part as matched, `raw`
    the same text with its underscores (an office name's joins). A namesake's own country
    code is not its state ("Vancouver, CA", "Berlin, DE", "Stuttgart, DE"), and Ontario
    after a place and a comma is the province ("Waterloo, Ontario, CA")."""
    name = m.group(0).lower()
    if name not in US_NAMESAKES:
        return False
    if _US_FIRST.search(seg, 0, m.start()) \
            or (_US_FIRST_CITY.search(seg, 0, m.start()) and not _QUALIFIED.match(seg, m.end())):
        return True
    after = _NAMESAKE_AFTER.match(seg, m.end())
    if _ontario_province(seg, m, after):
        return False
    st = after or _NAMESAKE_AFTER_BARE.match(seg, m.end()) or _NAMESAKE_AFTER_OFFICE.match(raw, m.end()) \
        or _NAMESAKE_BEFORE_OFFICE.search(raw, 0, m.start())
    if not st:
        return False
    if st.groupdict().get("us"):
        return True
    state = st.groupdict().get("name") and " ".join(st.group("name").lower().split())
    # after a comma it may be the next city of a list; a county's state, or an office
    # name's, is not ("Ontario County, New York", "Vancouver_Washington_Office")
    if state in _CITY_STATE_NAMES and st is after and not after.group("county") \
            and not _US_AFTER.match(seg, st.end()):
        return False
    code = st.group("code") or STATE_NAMES.get(state)
    return code != _NAMESAKE_HOME.get(name)


def namesakes_only(location_text: str, title: str = "") -> bool:
    """Whether every place is_us reads as foreign here is a US namesake (London, Ontario,
    Stuttgart ...) and nothing else says foreign: then a board's own word that the posting
    is in the US decides it (build_board.us_of, ats._abroad). "Ontario" from a board whose
    posting says country US is Ontario, California (blind review of 2026-12-08)."""
    blob = f"{location_text or ''} {title or ''}".replace("_", " ")
    hits = 0
    for raw in (location_text or "", title or ""):
        seg = raw.replace("_", " ")
        for h in NON_US.finditer(seg):
            # a namesake the posting qualifies itself is settled by what it wrote, not by the
            # board: "London, GB", "Melbourne, VIC", "Mississauga, Ontario" stay abroad
            if h.group(0).lower() not in US_NAMESAKES \
                    or (_qualified(seg, raw, h) and not _us_namesake(seg, raw, h)):
                return False
            hits += 1
    return bool(hits) and not NOT_US.search(blob) and not GENDER_TAG.search(title or "")


def is_us(location_text: str, title: str = "") -> bool | None:
    """True, False, or None when undeterminable.

    None matters: a posting with no location should be visibly unknown rather
    than silently dropped from a US view. Guessing 'not US' hides real openings.
    """
    # an underscore joins words in some boards' office names ("Colorado_Remote",
    # "Australia_Melbour_Office", "IN_Indianapolis_HQ"), and \b does not split on it
    raw_loc, raw_title = location_text or "", title or ""
    loc, ttl = raw_loc.replace("_", " "), raw_title.replace("_", " ")
    blob = f"{loc} {ttl}"
    if not blob.strip():
        return None
    # "US - FL - Melbourne Facility" names its country first (Badger Meter)
    if US_PREFIX.match(raw_loc):
        return True
    # "Ontario" alone is the province or California's city: unknown, shown in the US view,
    # unless the board's own country settles it (build_board.us_of). Civix's Paylocity
    # board writes it so, and sends no country.
    if loc.strip().lower() == "ontario":
        return is_us("", title)
    # a namesake is read beside its own part's state; one the other part settled is the
    # same place where this part names it bare ("Melbourne, FL" / "Territory Manager -
    # Melbourne", and the other way round), and so is one this part settles within the same
    # place of a list ("Bremen Office, Bremen, GA, US"; not "London, KY; London"), never one
    # the posting qualifies ("Dublin, IE")
    found, segs = [], {False: loc, True: ttl}
    for in_title, seg, raw in ((False, loc, raw_loc), (True, ttl, raw_title)):
        for m in NON_US.finditer(seg):
            found.append((in_title, m.group(0).lower(), _us_namesake(seg, raw, m),
                          _qualified(seg, raw, m), m.start(), m.end()))
    settled = {(part, name) for part, name, ok, *_ in found if ok}

    def same_place(part, name, s, e):
        return any(p == part and n == name and ok and not _LIST_SEP.search(segs[part], min(e, e2), max(s, s2))
                   for p, n, ok, _, s2, e2 in found)
    foreign = any(not ok and (q or ((not part, name) not in settled and not same_place(part, name, s, e)))
                  for part, name, ok, q, s, e in found)
    if NOT_US.search(blob) or foreign:
        return False
    if found:
        # every foreign word here is a US city of that name, by the US state written
        # beside it ("OH_Dublin_Office", "Athens, Georgia", "Panama City, FL"): the US
        return True
    if GENDER_TAG.search(ttl):
        # a German, Austrian, Swiss, Dutch or French ad: the US only where its location
        # says it ("Chicago, IL", "Texas Remote Work", "Remote, USA"), never by a code its
        # own countries share ("Hamburg, DE") or a state inside a foreign name ("Maine-et-
        # Loire", "Crans-Montana"); one naming the US only in its title, from nowhere in
        # particular, is unknown
        if _US_WORD.search(loc) or US_CITY.search(loc) or _TAGGED_STATE.search(loc) \
                or any(not re.match(r"-[a-z]", loc[n.end():]) and loc[n.start() - 1:n.start()] != "-"
                       for n in STATE_NAME_RE.finditer(loc)):
            return True
        return None if _US_WORD.search(ttl) and _JUST_MODE.match(loc) else False
    if US_HINT.search(blob) or STATE.search(blob) or US_CITY.search(blob):
        return True
    # STATE only matches a comma-prefixed two-letter code, so "Texas Remote
    # Work" and "Arizona Remote Work" read as undeterminable. The spelled-out
    # names were already on file for territory() and simply never consulted
    # here. Georgia is omitted on purpose - it is also a country.
    if STATE_NAME_RE.search(blob):
        return True
    if re.search(r"\bremote\b", blob, re.I):
        return None
    return None
