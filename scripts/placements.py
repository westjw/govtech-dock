#!/usr/bin/env python3
"""Where a company is filed, and which of its roles are filed with it.

THE OWNER'S RULINGS OF 2026-12-15, from his answers on the launch plan:

  - "Main group plus 2, and up to 5 for big multi-line suites you name
    (Tyler, Esri, Axon, CentralSquare, Conduent, Granicus)". A company keeps
    ONE main home - `sector` / `category`, which drives its card, its
    breadcrumb, its xlsx tab and its tier - and up to two more in `also`.
    The six suites may hold five in all; their ids are DATA, in
    data/placement_suites.json, never a list in code.
  - "Its main group gets all roles; other groups get a role only when the job
    ad names that buyer". A role is filed under its company's main group
    always, and under one of the company's other groups only where the
    posting's OWN text (its title, and its description where the board sent
    one) names that group's buyer. The buyer words are data too, per sector in
    data/schema.json (`buyer_words`). The board's group view and that group's
    alert digest read the same `also` on the posting, so they cannot disagree.
  - "Show a 'Sells to: schools' label; keep the school groups for school
    products". A cyber, cloud, ERP or LMS company that merely lists schools
    among its customers gets `schools_label` - a label, never a filing: it is
    not counted toward the cap and never files the company under K-12 Schools
    or Higher Education.

EVERY EXTRA GROUP CARRIES ITS EVIDENCE once a person or the placement pass
adds it: {sector, category, quote, url, by, on}, the quote being the company's
own words naming that buyer and the url the page they are on. The 167 extras
on file before the ruling carry none; they are listed, by company id, sector
and category, in data/placement_legacy_also.json, and validate() lets an extra
stand without a quote and url only when it is one of those or a main group
that Make main or a merge demoted (`from_main`). Every other extra needs both,
however it was written; the desk says so before validate() does
(admin.act_also). The evidence never ships:
build_board strips every `also` to {sector, category} (also_pairs), or the
8.7 MB board.json would carry a quote per posting.

This file holds the rules and nothing that writes. admin.validate() enforces
them on every write, build_board applies the role rule, and index.html's
coFilings is filings() below in JavaScript.
"""
from __future__ import annotations

import bisect
import datetime as dt
import json
import pathlib
import re
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

# What an `also` entry may hold. A key outside this set is refused rather than
# kept: a misspelt "qoute" would otherwise sit on the record looking like
# evidence nobody checks.
ALSO_KEYS = ("sector", "category", "quote", "url", "by", "on", "from_main")
# An extra that was the company's MAIN group until Make main or a merge moved
# it: filed by a person as the main home, never on a quote, and so exempt from
# the evidence rule. Exactly True or absent.
FROM_MAIN = "from_main"
# The 167 extras on file before the 2026-12-15 ruling, which carry no evidence.
LEGACY_ALSO_FILE = "placement_legacy_also.json"
# The "Sells to: schools" label. Named so it cannot be read as the buyer
# verdict (`sells_to_gov`) or as a filing: it is a label and nothing else.
SCHOOLS_LABEL = "schools_label"
LABEL_KEYS = ("quote", "url", "by", "on")
# The two groups the label must never file a company under.
SCHOOL_GROUPS = ("K-12 Schools", "Higher Education")
# Every group's catch-all sub-group. It is never an extra: an extra names the
# sub-group whose buyer the company's own words name, and a catch-all names none.
CATCH_ALL = "Suppliers & Services"
# The owner's named multi-line suites, and how many filings each may hold.
SUITES_FILE = "placement_suites.json"
# What a posting carries from its crawl: the groups whose buyer its own text
# named, kept only where the company has an extra group for it to matter.
AD_NAMES = "buyers_in_ad"
# ... and the digest of the ad the crawl read (review_roles.buyer_ad_sha), on rows
# of companies with an extra group, as buyers_in_ad: a model's read of the role applies
# only while its ad is the one the read was made from (ad_names). Dropped from the
# public copy (build_site.DROP_POSTING), like buyers_in_ad.
AD_SHA = "ad_sha"
# The model's buyer reads (review_roles.buyer_phase): {opening_id: {ad_sha, asked,
# named: [{group, quote}], on, model[, tries][, checked]}}. Absent or empty, every role
# is filed exactly as the matcher files it.
BUYER_READS_FILE = "buyer_reads.json"


def filings(c: dict) -> list[dict]:
    """Every place a company (or a posting) is filed, main home first, each as
    {sector, category}. index.html's coFilings, in Python."""
    out = [{"sector": c.get("sector"), "category": c.get("category")}]
    for a in c.get("also") or []:
        if isinstance(a, dict):
            out.append({"sector": a.get("sector"), "category": a.get("category")})
    return out


def filing_sectors(c: dict) -> list[str]:
    """The sectors of filings(c), each once, the main one first."""
    seen: list[str] = []
    for f in filings(c):
        if f["sector"] and f["sector"] not in seen:
            seen.append(f["sector"])
    return seen


def also_pairs(also) -> list[dict] | None:
    """`also` as the board carries it: {sector, category} and nothing else, or
    None for none. The evidence stays in companies.json."""
    out = [{"sector": a.get("sector"), "category": a.get("category")}
           for a in also or [] if isinstance(a, dict)]
    return out or None


# --------------------------------------------------------------- the evidence

def is_web_address(v) -> bool:
    """An http(s) address with a host, written plainly."""
    if not isinstance(v, str) or not v or v != v.strip() or any(ch.isspace() for ch in v):
        return False
    u = urllib.parse.urlsplit(v)
    return u.scheme in ("http", "https") and bool(u.netloc)


def is_day(v) -> bool:
    """A calendar day written YYYY-MM-DD."""
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        return False
    try:
        dt.date.fromisoformat(v)
    except ValueError:
        return False
    return True


def evidence_problem(e: dict) -> str | None:
    """What is wrong with the quote/url/by/on of one entry, or None.

    Each is checked only where present - the 167 extras filed before the
    ruling carry none - but a quote and its url travel together: a quote with
    no page behind it cannot be checked, and a page with no quote says nothing
    about which buyer it names."""
    if "quote" in e and not (isinstance(e["quote"], str) and e["quote"].strip()):
        return "its quote must be the company's own words, not empty"
    if "url" in e and not is_web_address(e["url"]):
        return f"its url must be an http(s) address, got {e['url']!r}"
    if ("quote" in e) != ("url" in e):
        return "a quote and its url go together: give both or neither"
    if "by" in e and not (isinstance(e["by"], str) and e["by"].strip()):
        return "its `by` must say who filed it"
    if "on" in e and not is_day(e["on"]):
        return f"its `on` must be a day written YYYY-MM-DD, got {e['on']!r}"
    return None


def also_problem(e) -> str | None:
    """The shape of one `also` entry beyond its sector and category."""
    if not isinstance(e, dict):
        return f"an entry must be {{sector, category, ...}}, got {e!r}"
    extra = sorted(set(e) - set(ALSO_KEYS))
    if extra:
        return (f"an entry holds {extra}; an extra group carries only "
                f"{', '.join(ALSO_KEYS)}")
    if FROM_MAIN in e and e[FROM_MAIN] is not True:
        return f"its `{FROM_MAIN}` is true or absent, got {e[FROM_MAIN]!r}"
    return evidence_problem(e)


def legacy_also(doc, renamed: dict | None = None) -> set:
    """{(company id, sector, category)} from data/placement_legacy_also.json:
    the extras filed before the ruling, which carry no evidence. Each is held
    under the name it was filed under and the name it carries now (schema.json
    `renamed`), so the regroup's renames and moves keep them; a split
    category has no new name, and validate() names the old one first."""
    import group_names
    out = set()
    rows = doc.get("also") if isinstance(doc, dict) else None
    for row in rows if isinstance(rows, list) else []:
        if not (isinstance(row, list) and len(row) == 3 and all(isinstance(x, str) for x in row)):
            continue
        cid, s, k = row
        out.add((cid, s, k))
        s2, k2 = group_names.resolve(s, k, renamed or {})
        if k2 is not None:
            out.add((cid, s2, k2))
    return out


def unquoted_problem(cid: str, e: dict, legacy: set) -> str | None:
    """None when an extra carries its quote and url, was its company's main
    group (`from_main`), or is one of the legacy extras; else what it needs.

    THE EVIDENCE RULE WAS THE DESK'S ALONE (review, 2026-12-15): validate()
    took an extra with no quote from any other writer - a script, a merge, a
    hand edit - so "an extra added at the desk must bring a quote" held for
    one door of several."""
    if e.get("quote") and e.get("url"):
        return None
    if e.get(FROM_MAIN) is True:
        return None
    if (cid, e.get("sector"), e.get("category")) in legacy:
        return None
    return (f"also: {e.get('sector')} / {e.get('category')} carries no quote and url. "
            f"An extra group needs the company's own words naming that buyer and the "
            f"page they are on; only the extras filed before 2026-12-15 "
            f"({LEGACY_ALSO_FILE}) stand without them")


def schools_label_problem(label) -> str | None:
    """The shape of a company's `schools_label`, or None when it is fine.

    Unlike a legacy `also`, nothing carries one from before the ruling, so the
    quote and the url are required: the label is a claim on a public page."""
    if not isinstance(label, dict):
        return f"`{SCHOOLS_LABEL}` must be {{quote, url, by, on}}, got {label!r}"
    extra = sorted(set(label) - set(LABEL_KEYS))
    if extra:
        return f"`{SCHOOLS_LABEL}` holds {extra}; it carries only {', '.join(LABEL_KEYS)}"
    if "quote" not in label or "url" not in label:
        return (f"`{SCHOOLS_LABEL}` needs the quote from their own site that names "
                f"schools as buyers, and its url")
    bad = evidence_problem(label)
    return f"`{SCHOOLS_LABEL}`: {bad}" if bad else None


# ---------------------------------------------------------------------- the cap

def suites(read=None) -> dict:
    """{"max": n, "companies": [ids]} from data/placement_suites.json, or an
    empty ruling when there is none. `read` is admin.read when admin asks, so a
    sandboxed admin reads its own sandbox."""
    if read is not None:
        doc = read(SUITES_FILE, {})
    else:
        p = DATA / SUITES_FILE
        doc = json.loads(p.read_text()) if p.exists() else {}
    return doc if isinstance(doc, dict) else {}


def suites_problem(doc: dict, known_ids, default_cap: int) -> str | None:
    """What is wrong with the suite ruling, or None. Every id must be a company
    on file - an id that is not would cap nothing and read as if it did."""
    ids = doc.get("companies")
    if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
        return "`companies` must be a list of company ids"
    m = doc.get("max")
    if not (isinstance(m, int) and not isinstance(m, bool) and m > default_cap):
        return f"`max` must be a whole number above the default cap of {default_cap}, got {m!r}"
    missing = sorted(set(ids) - set(known_ids))
    if missing:
        return f"names companies that are not on file: {missing}"
    if len(set(ids)) != len(ids):
        return "names a company twice"
    return None


def suites_dropped(doc: dict, before, after) -> str | None:
    """A refusal when a write of companies.json takes a named suite off it,
    or None.

    THE RULING NAMES IDS, so a write that removes one - a merge, a move to the
    supplier registry, a new id - leaves it naming a company not on file: it
    caps nothing, and the nightly selftest (check_the_suite_ruling_names_
    companies_on_file) stops the board. validate() cannot see it (it is shown
    one list, often a check's fixture, never what was there before), so the
    journal's check() asks this of every companies.json write - the desk's,
    a script's, an undo, a desk batch - before anything is written."""
    ids = [x for x in (doc or {}).get("companies") or [] if isinstance(x, str)]
    if not ids:
        return None
    had = {c.get("id") for c in before or () if isinstance(c, dict)}
    has = {c.get("id") for c in after or () if isinstance(c, dict)}
    gone = [x for x in ids if x in had and x not in has]
    if not gone:
        return None
    one = len(gone) == 1
    return (f"refusing: {', '.join(gone)} {'is' if one else 'are'} named in data/{SUITES_FILE} "
            f"as {'a suite' if one else 'suites'} that may hold {doc.get('max')} groups, and this "
            f"write takes {'it' if one else 'them'} off companies.json (a merge, a move to the "
            f"supplier registry, a new id). Merge the other way, or change that ruling first. "
            f"Nothing was written.")


def cap_for(cid: str, doc: dict, default_cap: int) -> int:
    """How many filings, main home included, this company may hold."""
    m = doc.get("max")
    if cid in (doc.get("companies") or []) and isinstance(m, int) and m > default_cap:
        return m
    return default_cap


# ------------------------------------------------------- the role rule's words

_DASHES = re.compile("[\u2010-\u2015\u2212]")


def _plain(text: str) -> str:
    """Text as the buyer words are matched against it: one kind of dash, a
    curly apostrophe as a straight one, '&' read as 'and', whitespace
    collapsed. Case is kept (see _word_pattern)."""
    t = _DASHES.sub("-", str(text or "")).replace("\u00a0", " ").replace("\u2019", "'")
    t = re.sub(r"\s*&\s*", " and ", t)
    return re.sub(r"\s+", " ", t).strip()


def _word_pattern(word: str) -> re.Pattern:
    """One buyer word as a pattern: whole words only, an optional plural 's',
    and the case ignored - EXCEPT for an acronym written in capitals (EMS,
    SNAP, HUD), which matches only in capitals, because 'snap' and 'ems' are
    ordinary words in a job ad and SNAP is a benefits programme."""
    w = _plain(word)
    letters = [ch for ch in w if ch.isalpha()]
    acronym = len(letters) >= 2 and all(ch.isupper() for ch in letters)
    body = r"\s+".join(re.escape(t) for t in w.split(" "))
    return re.compile(r"(?<![A-Za-z0-9])" + body + r"(?:s|S)?(?![A-Za-z0-9])",
                      0 if acronym else re.I)


def buyer_patterns(schema: dict) -> dict[str, list[re.Pattern]]:
    """{sector: [pattern, ...]} from each sector's `buyer_words` in schema.json.
    A sector with no words names no buyer, so no role reaches it through
    `also` - the migration must give every new group its words
    (selftest's check_every_group_names_its_buyers)."""
    out: dict[str, list[re.Pattern]] = {}
    for s in (schema or {}).get("sectors") or []:
        words = [w for w in s.get("buyer_words") or [] if isinstance(w, str) and w.strip()]
        out[s["name"]] = [_word_pattern(w) for w in words]
    return out


# A BUYER WORD NAMES A BUYER ONLY IN A BUYER'S FRAME (third review,
# 2026-12-15). The owner: "other groups get a role only when the job ad names
# that buyer". The buyer words name a group's buyer where the ad presents
# that buyer as the company's customer, its user or its market; the same
# words turn up, as often as not, in the parts of an ad about the job itself
# - the degree it asks for ("an accredited institution of higher
# education"), the benefits ("a public transit pass"), the office ("near
# city hall"), a background check ("conducted by the state police"), the EEO
# statement, a hobby ("a thriving music scene and outdoor recreation").
# Two designs failed on fresh sentences both ways: reading every word read
# the boilerplate, and cutting each job term's span (below) cut too little
# of the boilerplate and too much of the buyer sentences.
#
# So a buyer word counts only inside a FRAME that presents it as a buyer:
#   - a customer cue before it, in its clause (_CUES): "software for" (but
#     not "a stipend for", _PERK), serve, help, power, support, "used by /
#     at / on", "trusted by", "built for", sell to, "partner with", "work
#     with", "customers include", "markets:", targets, "aimed at", "provides
#     ... with", "implementations at", across, "on behalf of" - but none
#     before the company's own people ("we support employees who coach",
#     _OWN_PEOPLE), and "can be used on" is a perk's use; "experience in"
#     and its kin for a market only (_MARKET_CUE, never an occupation);
#   - the subject of its clause, before "rely on us", "use our", "run their
#     billing on Acme", "trust our", "manage ... with us", "struggle", "are
#     among our customers", "make up our largest market" (_SUBJECT);
#   - a market word after it (_AFTER): "<buyer> sales", "market",
#     "customers", "accounts", "account executive", "software",
#     "<buyer> experience" for a market (K-12, higher education, public
#     safety) and never an occupation (police, teaching, 911 dispatch,
#     _OCCUPATION), and organisations in the plural ("police departments",
#     "youth sports orgs");
#   - a count of them ("300 transit agencies", "hundreds of colleges",
#     _COUNT) or their reach ("school districts nationwide", "in 40
#     states", _REACH);
#   - organisations named after "at" ("pricing at airport parking
#     facilities", _AT), a role's title ("Account Executive, K-12", _TITLE)
#     or the product as its clause's subject ("Our platform keeps school
#     districts safe", _PRODUCT);
#   - a product line for government buyers ("Medicaid claims and pharmacy
#     for states", _FOR_GOV), or a market named first ("In higher
#     education, it supports ...", _IN).
# A job term frames a buyer as none of these: "pre-tax transit passes",
# "near the airport", "a background check by the state police", "community
# college coursework", "two years of police experience" name nobody.
#
# FOURTH REVIEW (same day). The sales and implementation lines of an ad are
# frames too - "call on", "prospect into", "RFPs from", "calls with", "train
# ... on", "a network among", "the sales cycle with", "revenue comes from",
# "<buyer> go-to-market", "customer base is" - and so is a product line
# followed by the functions it covers ("software: permitting, licensing,
# code enforcement"). Giving is no buyer: a sponsor or supporter OF anything
# is cut, unless a count, a reach or a list of organisations follows; what
# a perk pays for is cut ("a stipend for public transit users", "an FSA can
# be used for youth sports programs"). The perk before "for" is read in the
# text before the cuts ("paid leave | for foster care placement"), and a
# cue stops at a cut bar unless the cut was an aside (_governs).
#
# THE BOILERPLATE IS STILL CUT FIRST, so a frame word inside a job term
# reads nothing - "commuter benefits for public transit", "paid volunteer
# days to serve in public schools", "proud supporters of local youth
# sports". Each pattern in BOILERPLATE matches the SPAN it is about - its cue
# and the words the cue governs ("located in" and the place; "Bachelor's
# degree" and the field or school after "in" or "from") - and only that span
# is cut; the rest of the clause is still read. Each cue is held to its
# job-terms frame: "of accredited" only after a degree, a degree only as a
# requirement ("a degree", "degree in"; not "we verify degrees"), "top
# universities" only where the company recruits, an office only the
# company's own ("our office in Denver"; not "district attorney offices in
# Texas"), "guidance" only a health authority's, "drug testing" only what an
# applicant must pass, "free parking" not "checkout-free parking", a sponsor
# only of the local team. Two frames are about hiring from end to end and
# cut their whole clause (BOILERPLATE_CLAUSES): the EEO statement, whose
# lists run over commas ("without regard to race, color, ... or Medicaid"),
# and an invitation to apply. Precision over reach still: a role no frame
# files is filed under its company's main group. selftest's
# check_a_job_ads_boilerplate_names_no_buyer holds both lists: every
# review's sentences, and a held-out set written before the frames were
# tuned on it. buyer_frames says which frame read each word.
#
# The words a cue governs (_NP): a determiner or two, then up to eight words,
# never across a comma, a bar or a clause end, and never past a word that
# starts the next thought (_NEXT: "Located in Austin and serving transit
# agencies" stops at "serving", "a 3.0 GPA" at "with"), nor past a number
# ("located in 40 states and 300 transit agencies").
_NEXT = (r"we|our|us|you|they|it|that|which|who|whose|where|when|while|if|because|but|so"
         r"|for|by|with|without|to|into|is|are|was|were|be|been|has|have|had|will|would|can"
         r"|could|may|must|should|do|does|did|plus|across|nationwide|worldwide|globally"
         r"|serv\w*|us(?:e|es|ed|ing)|trust\w*|help\w*|build\w*|built|sell\w*|sold"
         r"|partner\w*|power\w*|provid\w*|mak(?:e|es|ing)|made|enabl\w*|run|runs|running"
         r"|rel(?:y|ies|ied)|support\w*|work|works|working|offer\w*|includ\w*|experience\w*"
         r"|years?|knowledge|familiar\w*|ability|skills?")
_NP = (r"(?:\s+(?:the|a|an|our|your|their|its|this|local|major|several|two|three)\b)*"
       r"(?:\s+(?!(?:" + _NEXT + r")\b)(?!\d[\d,.]*%?(?![\w-]))[\w'/.&-]+){1,8}")
# a list of them, as a degree names its fields: "in Criminal Justice, Public
# Administration or a related field" - of at most sixteen items, so a cut is
# linear on a long comma list: _cut searches again from inside each match,
# and an unbounded list made every search run to the list's end (fifth
# review: 1.1 to 1.5 s of CPU on 25,000 characters of "checks of the public
# schools, ...", against 0.1 s before the fourth review's cuts)
_NPS = _NP + r"(?:\s*,(?:\s+(?:and|or)\b)?" + _NP + r"){0,15}"
# a list of places ("near the state capitol, city hall and public library"):
# past a comma only into the item that ends the list - one holding "and" or
# "or" and running to the next mark - so "Located in Austin, police
# departments use it" and "near Chicago, and police departments in 40 states
# use it" stop at the comma
_NPL = (_NP + r"(?:\s*,(?=(?:\s+(?!(?:" + _NEXT + r")\b)[\w'/.&-]+){0,7}?,?\s+(?:and|or)\s)"
        + _NP + r"(?=\s*(?:[,;:.!?)]|$)))*")
# what follows "close to" / "near" when it is a place: a determiner, a
# transit word or a proper name - not "close to 500 transit agencies", not
# "near real-time", and not the organisations a company serves ("we stay
# close to the transit agencies that rely on us"); a town's hall is a place
# in lower case too ("our office near city hall, the light rail station, and
# the public library", sixth review)
_PLACE = (r"(?=\s+(?:(?:the|our|a|an|major|downtown|public|several|two|three|light rail"
          r"|transit|metro|commuter|city hall|town hall)\b|(?-i:[A-Z])))"
          r"(?!(?:\s+[\w'.-]+){1,4}?\s+(?:agencies|departments|districts|authorities|customers"
          r"|clients|users|partners|operators|providers|organi[sz]ations)\b)")
# a commute's object, not the transit agencies a company sells commuter
# programs to
_COMMUTE = (r"(?: for (?:public |your |daily )?(?:transit|transportation|commut\w*|parking|travel"
            r"|the bus|buses|rail|trains?)\b(?!\s+(?:agenc|authorit|operator|district|provider|system"
            r"|rider|user|customer|employer)\w*)(?:" + _NP + r")?)?")
# the people a job ad invites ("former teachers", "retired police officers
# and firefighters")
_FORMER = (r"(?:(?:k-12|school|public school|law enforcement|police|fire) )?(?:teachers?"
           r"|educators?|principals?|officers?|firefighters?|librarians?|case ?workers?"
           r"|dispatchers?|nurses?|social workers?|administrators?|superintendents?|judges?"
           r"|prosecutors?|police|cops?)")
# ... and the later items of their list, each with a word or two of where
# they served ("former city managers, county administrators and transit
# agency staff", sixth review), by the same titles as the list's first item
# ("police chiefs and transit agency staff", "county executives and transit
# agency leaders", seventh review)
_FORMER_MORE = (r"(?:(?:,| and| or|, and|, or) (?:[\w-]+ ){0,2}(?:" + _FORMER
                + r"|staff|managers?|officials?|employees|planners?|clerks?|personnel"
                r"|professionals?|workers?|leaders?|executives?|directors?|chiefs?|members?"
                r"|trustees?|commissioners?))")
# who conducts or grants it ("a background check conducted by the state
# police"), and what a check is for ("a TSA background check for airport
# access")
_BY = (r"(?:\s+(?:conducted|administered|performed|completed|run|processed|done|issued))?"
       r"(?:\s+(?:by|through|with|from|via)\b" + _NPS + r")?")
_CHECK_BY = _BY.replace("by|through", "by|for|through")
BOILERPLATE = (
    ("the degree it asks for",
     r"(?:\b(?:bachelor|master|associate|doctoral|doctorate|graduate|undergraduate|college"
     r"|university|four-year|4-year|two-year|2-year|advanced|technical|relevant|related"
     r"|equivalent)(?:'s|s'|s)? degrees?\b|\bbachelor(?:'s|s'|s)?\b|\b(?:master|associate)(?:'s|s')"
     r"|\b(?:master|bachelor|associate|doctor)s? of\b" + _NP +
     r"|(?-i:\b(?:BA|BS|BSc|MA|MS|MSc|MBA|MPA|MPH|MSW|JD|PhD|B\.A\.|B\.S\.|M\.A\.|M\.S\.)"
     r"(?:\s*/\s*(?:BA|BS|BSc|MA|MS|MSc|MBA|MPA|MPH|MSW))*(?![\w.]))"
     r"|\b(?:an?|your|the)\s+degree\b|\bdegrees?(?=\s+(?:in|from)\b)|\bdegrees? (?:is |are )?"
     r"(?:required|preferred)\b"
     r"|(?:\b(?:some|college|university|graduate|undergraduate|community college|related|relevant"
     r"|prior|technical)\s+)*\bcoursework\b|\bhigh school diploma\b|\bdiploma (?:or (?:a )?(?:ged|equivalent)"
     r"|required|preferred)\b|\bged\b|\bph\.? ?d\b)"
     r"(?:\s+(?:in|from|of|at)\b" + _NPS + r")*"
     r"|\bgraduat(?:e|es|ed|ing|ion) (?:of|from)\b" + _NPS +
     r"|\b(?:enrolled|studying|studies) (?:in|at) (?:an? )?accredited\b" + _NP +
     r"|\bequivalent combination of\b"),
    ("its benefits",
     r"\bpre-?tax\b(?:" + _NP + r")?"
     r"|\b(?:gym|fitness|wellness|phone|internet|home office) (?:reimburse\w*|subsid\w*|allowance"
     r"|stipend|benefits?)\b(?: for\b(?!(?:\s+[\w'-]+){0,4}?\s+(?:employees|staff|agencies"
     r"|departments|districts|members|workers|personnel|teams)\b)" + _NP + r")?"
     r"|\b(?:reimburse\w*|subsidi[sz]ed|allowance|stipend) for (?:public |your )?"
     r"(?:transportation|transit|parking|commut\w*)\b(?!\s+(?:agenc|authorit|operator|district"
     r"|provider|system|rider|user|customer|employer)\w*)"
     r"|\b40[13] ?\(?[kb]\)?|\bpaid (?:time off|leave|holidays|parental|sick)\b|\bpto\b"
     r"|\bparental leave\b|\b(?:medical|health),? (?:and )?dental\b|\bdental,? (?:and )?vision\b"
     r"|\b(?:dental|vision) (?:insurance|coverage|plans?|benefits)\b"
     r"|\b(?:health|life|disability|medical) insurance\b|\b(?:medical|health) (?:coverage|benefits)\b"
     r"|\bbehavioral health (?:coverage|benefits|plans?)\b|\btuition (?:reimbursement|assistance)\b"
     r"(?:(?: (?:is|are) (?:also )?available)?(?: for (?:courses|classes|degrees|coursework|study"
     r"|studies|programs?))?"
     r" (?:at|from)\b" + _NPS + r")?"
     # (an employee assistance program is no cut: "Employee assistance
     # programs for first responders" is a product line, and the perk before
     # "for" is read in the company's own voice, _PERK_OWN)
     r"|\bperks?\b|\bbenefits? (?:package|include|includes"
     r"|including)\b|\bcompetitive (?:salary|pay|compensation|benefits)\b"
     r"|\b(?:employee|personal) (?:development|growth)\b|\b(?:professional|career) growth\b"
     r"|\blearning and development\b"
     r"|\binvest(?:s|ing|ment)? in (?:your |our |the )?(?:people|team|employees?|staff|workforce"
     r"|careers?|professional|personal|growth|development|learning|training)\b(?:" + _NP + r")?"
     r"|\bfor (?:every|each|all|our) (?:employees?|team members?|staff(?: members?)?)\b"),
    ("the office and what is near it",
     r"\b(?:close|next|adjacent) to\b" + _PLACE + _NPL +
     r"|\bnear(?:by)?\b" + _PLACE + _NPL +
     r"|\bminutes (?:away )?(?:from|to|of)\b" + _NPL + r"|\bminutes away\b"
     r"|\b(?:close )?proximity (?:to|of)\b" + _NPL +
     r"|\bshuttles? (?:service )?(?:to|from)\b" + _NPL +
     r"|\bwalking distance(?: (?:of|to|from)\b(?:" + _NPL + r")?)?"
     r"|\b(?:short|quick|easy) (?:walk|drive|ride|commute) (?:from|to)\b" + _NPL +
     r"|\bsteps (?:from|away from|to)\b" + _NPL +
     r"|\baccessible (?:by|via|from)\b" + _PLACE + _NPL +
     r"|\beasy access to(?=\s+(?:public transit|public transportation|light rail|highways?"
     r"|freeways?|interstates?|downtown|restaurants|transit|metro|the (?:airport|highway"
     r"|freeway|interstate))\b)" + _NPL +
     r"|\blocated (?:in|at|near|on|off|across|next to|downtown|just|within|close to)\b(?:"
     + _PLACE + _NPL + r")?"
     r"|\bacross (?:the street )?from\b" + _NPL +
     r"|\bconvenient(?:ly)? (?:located|to)\b(?:" + _NPL + r")?"
     r"|\b(?:our|the|an?|its|their|company|corporate|main|regional)\s+(?:(?-i:[A-Z])[\w-]*\s+)?"
     r"(?:office|offices|headquarters|hq|campus)(?: (?:is|are|sits|sit))?(?: located)?"
     r" (?:in|near|close to|next to|by|at|on)\b" + _PLACE + _NPL +
     r"|\baccess to (?:an? |the |our )?(?:on-?site |free |nearby )?(?:gym|fitness|tennis|pool"
     r"|aquatics|recreation|community|basketball|pickleball|amenit\w*|wellness|parks?|trails?)\b"
     r"(?:" + _NPL + r")?"
     r"|\b(?:tennis|pickleball|basketball|padel|squash|volleyball|food|sports?)(?: and (?:tennis"
     r"|pickleball|basketball|padel|squash|volleyball))? courts?\b"
     r"|\b(?:thriving|vibrant|booming|bustling) (?:[\w-]+ ){0,3}(?:scene|tourism|nightlife"
     r"|culture)\b|\b(?:music|food|arts?|nightlife|restaurant) scenes?\b"
     r"|\b(?:world-class|year-round|abundant) (?:[\w-]+ ){0,2}(?:outdoor recreation|outdoors?"
     r"|recreation|hiking|skiing|beaches)\b"
     r"|\benjoy (?:the |our |easy )?(?:[\w-]+ ){0,2}(?:outdoor recreation|outdoors?|mountains"
     r"|beaches|lifestyle|sunshine)\b"
     r"|(?<![\w-])free (?:on-street |on-site |covered |garage |street |employee )?(?:parking"
     r"|lunch(?:es)?|snacks|meals)\b"
     r"|\bon-?site (?:parking|gym|fitness|cafe|cafeteria|childcare|clinic|pool|community center"
     r"|recreation center)\b"
     r"|\bfitness (?:center|membership|reimbursement|stipend)s?\b"
     r"|\bparking (?:is |are )?(?:available|on-?site|provided)\b"),
    ("its terms of employment",
     r"\bprobation(?:ary)? period\b|\bprobationary\b|\b(?:introductory|trial) period\b"
     r"|\b(?:\d+|one|two|three|four|six|nine|twelve)[- ](?:day|week|month|year) probation\b"
     r"|\bat-will\b"
     r"|\b(?:pass|passing|undergo|complete|satisfactory|successful(?:ly)?)\b(?: (?:an?|the)\b)?"
     r"(?: [\w-]+){0,2} background (?:checks?|screening|investigation)\b" + _CHECK_BY +
     # who sees a check ("background check results may be shared with law
     # enforcement agencies"); what it reads is _OWN's
     r"|\bbackground (?:checks?|screening|investigation)(?: results?| reports?)?"
     r"\s+(?:may|will|can|must)\s+be\s+(?:shared|reported|provided|disclosed|sent)\s+(?:with|to)\b"
     + _NPS +
     r"|\bbackground (?:checks?|screening|investigation) (?:is |are |will be )?(?:required\b"
     r"|(?:conducted|administered|performed|completed|run|processed|done)\b" + _CHECK_BY + r")"
     r"|\b(?:security |cjis |tsa |police )?clearances? (?:from|by|through|with|for|to (?:work|access"
     r"|enter)(?: in| at| on)?)\b" + _NPS +
     r"|\bsubject to\b" + _NP +
     r"|\bmust (?:pass|undergo|complete|obtain|hold|possess)\b" + _NP + _BY +
     r"|\bpolice (?:checks?|clearance|record)\b|\bcriminal (?:records?|history|background)"
     r" (?:checks?|screening)\b"
     r"|\b(?:pre-employment|random|post-accident|reasonable suspicion) (?:drug|alcohol)\b"
     r"(?: and alcohol)?(?: (?:tests?|testing|screens?|screening))?"
     r"|\b(?:department of transportation|dot|fta|faa)(?:[- ](?:regulated|mandated))?"
     r" (?:drug|alcohol)\b(?: and alcohol)?(?: (?:tests?|testing|screens?|screening))?"
     r"|\bdrug-free workplace\b"),
    ("its schedule",
     r"\b(?:time|weather|schedule|scheduling|budget|budgets|conditions|circumstances|workload"
     r"|space|staffing|capacity|law|laws|travel|business needs) permitting\b"
     r"|\bpermitted by (?:applicable )?laws?\b|\bwhere permitted\b"
     r"|\bpermitting (?:you|employees|staff|team members|remote|hybrid|flexible|us|them)\b"),
    ("a health policy",
     r"\b(?:fully )?vaccinated\b(?: against\b" + _NP + r")?"
     r"|\bproof of vaccination\b|\bvaccination (?:policy|requirement|mandate)s?\b"
     r"|\bcovid(?:-19)? (?:vaccin\w*|policy|protocols?|safety|precautions|requirements?"
     r"|guidelines)\b|\bmasks?\b"
     r"|\b(?:(?:local|state|county|federal|public|cdc)\s+)*health (?:departments?'? |officials'? "
     r"|authorit(?:y|ies)'? |agency'? )?(?:guidance|guidelines|orders?|recommendations"
     r"|mandates?|protocols)\b"
     r"|\b(?:cdc|osha) (?:guidance|guidelines)\b"),
    ("an invitation to apply",
     r"\b(?:former|retired|ex-)\s*(?:[\w-]+\s+){0,3}(?:" + _FORMER + r"|employees?|staff|personnel"
     r"|professionals?|workers?|leaders?|officials?|executives?|directors?|chiefs?|managers?)"
     + _FORMER_MORE + r"{0,15}\b"),
)
# The organisations a perk's object never names, nor their staff: "stipends
# for agencies", "employee discounts for state agencies and school
# districts", "employee discounts for school district staff" are product
# lines.
_NOT_ORGS = (r"(?!(?:\s+[\w'&-]+){0,4}?\s+(?:agencies|departments|districts|authorities|governments"
             r"|municipalities|cities|counties|utilities|operators|customers|clients)\b"
             r"|(?:\s+[\w'&-]+){0,3}?\s+(?:district|agency|department|city|county|state"
             r"|government|municipal|public|school|campus|court|transit|utility)"
             r"\s+(?:staff|employees|personnel|workers|teams)\b)")
# What a perk is and what may stand between it and the word it governs ("a
# dependent care FSA can be used for")
_PERK_WORDS = (r"(?:stipends?|reimburse(?:s|d|ment|ments)?|allowances?|subsid(?:y|ies)"
               r"|(?:dependent care |health care |limited purpose )?(?:fsa|hsa)s?"
               r"|flexible spending accounts?|health savings accounts?|(?:care|spending|savings)"
               r" accounts?|(?:registration|entry|league|camp|membership|program|tuition) fees?)")
_PERK_UNTIL = (r"(?:,?\s+(?:is|are|can|may|could|be|also|used|use|usable|you|they|employees|that"
               r"|which|available|paid|including|dollars|funds|money|pay|pays|cover|covers))*")
# A giving campaign or drive, and whom it serves - "hosted" when the company
# holds it ("Blood drives hosted in partnership with the public health
# department")
_GIVING_NOUN = (r"(?:giving|donation|fundraising|charity|charitable|toy|food|coat|book|blood"
                r"|clothing|school supply|backpack|canned food)"
                r" (?:campaigns?|programs?|drives?|days?|events?|matches|efforts?)\b")
# ... a drive of goods, which only a company holds
_DRIVE = (r"(?:toy|food|coat|book|blood|clothing|school supply|supply|backpack|canned food|holiday)"
          r" drives?\b")
_GIVING_TO = (r"(?:in partnership with|in support of|on behalf of|with|for|to|at|through"
              r"|benefit(?:s|ing|ting|ed)?|support(?:s|ing|ed)?|help(?:s|ing|ed)?"
              r"|rais(?:e|es|ing|ed) (?:money |funds )?for)\b")
_GIVING = (_GIVING_NOUN + r"(?:,? (?:(?:is|are|was|were) )?(?:(?:hosted|held|run|organi[sz]ed"
           r"|sponsored|coordinated) )?" + _GIVING_TO + _NPS + r")?")
_GIVING_HOSTED = (_GIVING_NOUN + r",? (?:(?:is|are|was|were) )?"
                  r"(?:hosted|held|sponsored|coordinated) " + _GIVING_TO + _NOT_ORGS + _NPS)
# What a company holds, hosts or runs as its own (_OWN_VOICE): a drive, its
# giving or volunteering, or an event of its own - not a paid service, a
# workshop, a camp, a portal or a payments engine it runs for agencies ("We
# host STEM workshops for school districts as a paid professional development
# service", "We host the online donation portals where residents donate to
# parks and recreation departments", "Donations to public libraries flow
# through our own payments engine", eighth review)
_HELD_FIRST = (r"\s+(?:(?:an?|the|our|its|this|each|every|annual|quarterly|monthly|weekly|yearly"
               r"|seasonal|regular|holiday|company|company-wide|employee|internal|free|two|three"
               r"|several|\d+)\s+){0,3}(?:[\w'-]+\s+){0,2}?")
# ... (a drive, its volunteering or an event of its own: what its own staff
# set up or roll out too, _STAFF_DOES)
_HELD_OWN = (r"(?:" + _DRIVE + r"|volunteer(?:ing)?\s+(?:days?|hours|events?|shifts?|opportunit\w*)"
             r"|(?:company|team|employee|staff|all-hands|internal|holiday|summer|annual)\s+(?:events?"
             r"|part(?:y|ies)|picnics?|outings?|retreats?|offsites?|gatherings?|celebrations?)"
             r"|picnics?|retreats?|offsites?|happy hours?|lunch-and-learns?|hackathons?|5ks?"
             r"|fun runs?|walkathons?|(?:summer )?intern(?:ship)? programs?)")
_HELD = _HELD_FIRST + r"(?:" + _HELD_OWN + r"|" + _GIVING_NOUN + r")"
# ... and what a perk may be used at ("Fitness reimbursement may be used at
# any recreation center", "Childcare stipend usable at K-12 after-school
# programs")
_PERK_USED = (r"(?:,?\s+(?:is|are|can|may|could|be|also|you|they|employees|that|which|available"
              r"|paid|including))*,?\s+(?:used|use|usable)")
# The words that name a product (_voice)
_PRODUCT_NOUNS = (r"software|platforms?|apps?|applications?|systems?|solutions?|tools?|products?"
                  r"|portals?|suites?|engines?|marketplaces?|technolog(?:y|ies)|(?-i:SaaS)")
# the people a product word may name ("Our software engineers", "Our
# solutions architects", "Our product team")
_PEOPLE = (r"engineers?|engineering|developers?|designers?|managers?|management|leaders?|leadership"
           r"|architects?|scientists?|analysts?|specialists?|consultants?|executives?|reps?"
           r"|representatives?|marketers?|marketing|recruiters?|strategists?|owners?|leads?|teams?"
           r"|staff|people|experts?|advocates?|admins?|administrators?|trainers?|writers?"
           r"|testers?|members?|employees|directors?|officers?|vps?|heads?|chiefs?|interns?|crews?"
           r"|groups?|org|organi[sz]ation|folks|support|ops|operations|sales|success|evangelists?")
# THE COMPANY'S OWN PEOPLE AND ITS GIVING (fifth and sixth reviews,
# 2026-12-15). What a perk pays for, where the team volunteers, what it gives
# to, whom it hires from, what an applicant's check reads: each of these cuts
# the words after it, and each is also how a govtech product line reads -
# "Collect registration fees for K-12 activities", "Our software tracks
# volunteer hours for parks and recreation departments", "Our platform runs
# online fundraising campaigns for school districts", "We connect talent from
# community colleges ... with local employers". So a cut of BOILERPLATE_OWN
# is skipped where the product GOVERNS it - where it is the object of a
# product verb that heads its clause (_voice, _governed) - and only that cut:
# "Proud supporters of youth sports and public libraries, we put our software
# to work for good causes" is still giving.
BOILERPLATE_OWN = (
    ("its benefits",
     # what a perk pays for, or what the employee may spend it on ("a
     # stipend for public transit users", "our dependent care FSA can be used
     # for summer camps and youth sports programs", "we reimburse
     # registration fees for kids' youth sports programs") - not the
     # organisations a company sells a benefit to ("stipends for agencies")
     r"\b" + _PERK_WORDS + _PERK_UNTIL + r"\s+for\b" + _NOT_ORGS + _NPS +
     r"(?:\s+(?:run|operated|offered|hosted|organi[sz]ed|provided) by\b" + _NPS + r")?"
     r"|\b" + _PERK_WORDS + _PERK_USED + r"\s+(?:at|toward|towards)\b" + _NOT_ORGS + _NPS +
     # a flexible schedule, and what it is for ("flexible schedules for school
     # bus pickups and teacher conferences") - not the organisations a
     # product schedules ("Flexible scheduling for transit operators")
     r"|\bflexible (?:work(?:ing)? )?(?:schedules?|scheduling|hours|arrangements?|time off|pto)\b"
     r"(?: for\b" + _NOT_ORGS + _NPS + r")?"
     # an employee's discount, and what it is on or for ("employee discounts
     # for youth sports programs"; an employee purchasing program is no
     # purchasing cue, _CUES)
     r"|\b(?:(?:employee|exclusive|member|staff|corporate) discounts?"
     r"|discounts?(?= (?:at|on) (?:local|nearby|area|partner|select|participating|popular)\b))"
     r" (?:at|on|for|to)\b" + _NOT_ORGS + _NPS +
     # what a perk covers ("Our childcare stipend covers summer camps run by
     # city parks departments", seventh review)
     r"|\b" + _PERK_WORDS + r"\s+(?:(?:can|may|also|will)\s+)?(?:covers?|pays? for)\b" + _NOT_ORGS
     + _NPS +
     r"(?:\s+(?:run|operated|offered|hosted|organi[sz]ed|provided) by\b" + _NPS + r")?"
     # backup care, and through whom ("backup child care through our
     # partnership with family services providers", seventh review)
     r"|\bback-?up (?:child |elder |dependent |family )?care\b(?:\s+(?:through|via|from|with)\b"
     r"(?:\s+(?:a|an|our)\s+(?:[\w-]+\s+)?partnerships?\s+with\b)?" + _NPS + r")?"
     # a perk for the families of anyone ("Tutoring stipends for families of
     # school district employees", seventh review)
     r"|\b" + _PERK_WORDS + _PERK_UNTIL + r"\s+for\s+(?:the\s+)?(?:families|dependents|children"
     r"|kids)\s+of\b" + _NPS +
     # an employee assistance program, unless "for" says whom it serves
     # ("Employee assistance programs for first responders" is a product)
     r"|\bemployee assistance(?! programs? for\b)(?! for\b)(?: programs?)?\b"
     # a commuter benefit, and for what - not the programs a product sells
     # ("We sell commuter pass programs to employers and universities",
     # "We sell commuter benefits programs to transit agencies", seventh
     # review)
     r"|\b(?:commut(?:er|ing) (?:benefits?|pass(?:es)?|programs?|checks?|subsid\w*|costs?"
     r"|allowance|reimburse\w*|stipend)|(?:public )?(?:transit|transportation|commute|parking"
     r"|travel|mileage) (?:benefits?|subsid\w*|allowance|reimburse\w*|stipend))\b" + _COMMUTE +
     # a discounted pass for the commute ("a subsidized transit pass") - not
     # the passes a product sells ("We sell discounted transit passes to
     # employers and universities", seventh review) -
     r"|(?<![\w-])(?:subsidi[sz]ed|free|discounted|reduced|monthly|annual|reimbursed"
     r"|company-paid|employer-paid) (?:public )?(?:transit|transportation|bus|rail|metro"
     r"|commuter|parking|train)(?: and (?:parking|transit))? (?:pass(?:es)?|cards?)\b" + _COMMUTE +
     # ... and named after the pass ("Discounted passes for public transit
     # users"), not a fare a product discounts ("discounted
     # fares for paratransit riders") nor the riders a product sells passes
     # to ("Our mobile ticketing app sells discounted passes for public
     # transit riders", seventh review)
     r"|(?<![\w-])(?:subsidi[sz]ed|free|discounted|reduced|reimbursed|company-paid|employer-paid)"
     r" (?:pass(?:es)?|cards?) for (?:public |your |daily )?(?:transit|transportation|commut\w*"
     r"|the bus|buses|rail|trains?)\b(?!\s+(?:agenc|authorit|operator|district|provider|system"
     r"|customer|employer|rider)\w*)"
     # the company's employee resource groups and whom they support ("Our
     # employee resource groups support veterans, parents, and the families
     # of first responders", sixth review) - not the groups a product serves
     # ("Our platform helps employee resource groups support veterans at
     # state government agencies", seventh review)
     r"|(?:\b(?:employee|business) resource groups?|(?-i:\bERGs?))\b(?:\s+(?:that|which|who))?"
     r"(?:\s+(?:support|serve|celebrate|champion|represent|include|connect)\w*\b" + _NPS + r")?"
     # what its own people use a perk for ("Paid sabbatical after five years,
     # which many employees use for teaching at universities", sixth review)
     # - not what a customer's staff use the product for ("Front-desk staff
     # use it at recreation centers", "Caseworkers and staff use it for
     # child welfare", seventh review)
     r"|(?:\b(?:employees|team members|teammates|you)|\b(?:our|all|many|most|some|your)\s+staff)"
     r"\s+(?:can\s+|may\s+|often\s+|typically\s+|usually\s+)?(?:use|uses|used)\s+(?:it\s+|them\s+"
     r"|this\s+|these\s+)?(?:for|to|at|toward)\b" + _NPS),
    ("its hiring",
     # the schools it hires and recruits from and at
     r"\b(?:recruit\w* (?:from|at|on)|hir(?:e|es|ed|ing) (?:from|out of)|(?:guest )?(?:speakers?"
     r"|instructors?|mentors?|interns?|graduates?|grads|talent|hires) (?:from|of|at))\b"
     r"(?=(?:\s+[\w'-]+){0,3}?\s+(?:universities|colleges|campus"
     r"|campuses|schools|programs|bootcamps|academies|hbcus)\b)" + _NPS + r"|\bcampus recruit\w*"
     r"|\b(?:alumni|alums|grads) (?:of|from)\b" + _NPS +
     # where it holds its hiring events ("held at public libraries and
     # community centers throughout the metro")
     r"|\b(?:hiring|recruiting|recruitment) (?:events?|fairs?|days?|sessions?|open houses?)\b"
     r"(?: (?:are|is|will be|were))?(?: (?:held|hosted|run))?(?: (?:at|in|across|throughout)\b"
     + _NPS + r")?"
     # its internship partnerships ("Launch an internship partnership with
     # local community colleges"), and whom it partners with to hire ("We
     # partner with workforce development programs to hire apprentices")
     r"|\b(?:internship|apprenticeship|externship|co-?op|recruiting|recruitment|hiring|campus"
     r"|university|scholarship) partnerships? (?:with|at)\b" + _NPS +
     r"|\bpartner(?:s|ed|ing)? with\b" + _NP + r" to hire (?:[\w-]+ ){0,2}?(?:apprentices|interns"
     r"|graduates|grads|students|veterans)\b"
     # ... or to recruit ("We partner with workforce development programs to
     # recruit apprentices", eighth review) - though students are an
     # enrollment product's to recruit
     r"|\bpartner(?:s|ed|ing)? with\b" + _NPS + r" to recruit (?:[\w-]+ ){0,2}?(?:apprentices"
     r"|interns|graduates|grads|veterans)\b"
     # ... for itself: the hire ends the clause or joins its own program, never
     # a customer's ("to recruit veterans as bus operators", "to recruit
     # graduates into teaching roles" name the buyer; ninth review)
     r"(?=\s*(?:[.;:!?,)]|$)|\s+(?:for|into|to\s+join|in|on)\s+(?:our|its|us)\b)"
     # where its people come from and once worked ("our people come from
     # police departments, hospitals and city governments", "many of our
     # engineers previously worked at airports, transit agencies and
     # utilities")
     r"|\b(?:our|we|whose)\s+(?:[\w-]+\s+)?(?:people|team|teams|employees|staff|engineers|founders"
     r"|leaders|team members|colleagues)\s+(?:all\s+)?(?:come|came|hail)\s+from\b" + _NPS +
     r"|\b(?:previously|formerly)\s+(?:worked|served|interned)\s+(?:at|in|for|with)\b" + _NPS +
     # ... and where they went next ("Former colleagues have gone on to work
     # at public health departments", seventh review)
     r"|\b(?:gone|went|go|going|moved|move) on to (?:work|serve|lead|careers?|roles?|jobs?)\b"
     r"(?:\s+(?:at|in|for|with)\b)?" + _NPS +
     # its recruiting partners ("Our recruiting partners include public
     # universities", seventh review)
     r"|\b(?:recruiting|recruitment|hiring|campus|talent|internship|apprenticeship|university)"
     r" partners\s+(?:include|including|are|such as)\b" + _NPS +
     # the credit its interns earn ("we partner with universities to provide
     # academic credit", seventh review)
     r"|\bpartner(?:s|ed|ing)? with\b" + _NP + r" to (?:offer|provide|award|grant|give)"
     r" (?:academic|course|college) credit\b"),
    ("its terms of employment",
     # what an applicant's check reads ("a check of the national sex offender
     # registry and state court records") - not a product's checks
     # ("automated income checks against HUD rules")
     r"(?:\b(?:a|an) (?:[\w-]+ ){0,2}?check|\b(?:background|criminal|reference|records?|registry"
     r"|fingerprint|driving|motor vehicle|mvr|credit|sex offender|police|security) checks?)"
     r" (?:of|against)\b" + _NPS),
    ("a volunteering programme",
     # a seat its people volunteer on ("Our Product Manager for Transit
     # volunteers on her city's public transit advisory board", eighth review)
     r"\bvolunteers?\s+(?:on|for)\s+(?:her|his|their|a|an|the|our|its)\s+(?:[\w'-]+\s+){0,4}?"
     r"(?:boards?|councils?|commissions?|committees?|task forces?)\b"
     r"|\b(?:paid )?volunteer(?:ing)? (?:time(?: off)?|days?|hours|opportunit\w*|events?|leave)\b"
     r"(?: (?:a|per|each|every) (?:year|month|quarter|week))?"
     r"(?: to (?:serve|volunteer|help|support|give back|work)(?: (?:in|at|with|for)\b)?"
     + _NPS +
     r"| (?:at|with|in|for)\b" + _NPS + r")?"
     # volunteering, and where ("at food banks, animal shelters, and public
     # schools", "grants for volunteering at public schools") - but not the
     # volunteers a product serves ("software for volunteers at parks
     # departments", "helps volunteers at ...")
     r"|(?<!\bhelp )(?<!\bhelps )(?<!helping )(?<!manage )(?<!manages )"
     r"(?:(?<!\bfor )\bvolunteers|\bvolunteer(?:ing|ed)?) (?:at|with|in)\b" + _NPS +
     # ... a group named for a cause, and whom it helps ("volunteer with Code
     # for America brigades helping city governments", seventh review)
     r"(?:\s+for\s+(?-i:[A-Z])[\w-]*(?:\s+[\w-]+)?)?(?:,?\s+(?:helping|supporting|serving"
     r"|benefiting)\b" + _NPS + r")?" +
     # giving back, to whom, and - after a colon - how ("We believe in giving
     # back: our team has built playgrounds with city parks departments",
     # sixth review); never a product or a company named after the colon
     # ("Built for giving back: our donation platform helps public
     # libraries", "Our mission is giving back: Acme's fundraising platform
     # helps school districts", seventh review)
     r"|\bvto\b|\bgiv(?:e|es|ing) back\b(?:\s*:(?!\s+(?:(?:our|the|its|this|their|a|an|one)\s+"
     r"(?:[\w'&.-]+\s+){0,3}?(?:" + _PRODUCT_NOUNS + r")\b(?!\s+(?:" + _PEOPLE + r")\b)"
     r"|(?-i:[A-Z])[\w&.-]*(?:'s\b|\s+(?:" + _PRODUCT_NOUNS + r")\b)))(?:\s+[^\s|]+){1,40}"
     r"|\s+to\b" + _NP + r")?"
     r"|\bcommunity service\b|\bdonation matching(?: programs?)?\b"
     # a giving programme's partners ("Our community impact program partners
     # with public libraries on digital literacy", seventh review)
     r"|\b(?:(?-i:CSR)|community impact|social impact|giving|volunteer\w*|philanthrop\w*"
     r"|corporate (?:social )?responsibility)\s+(?:programs?|initiatives?|teams?|arm|efforts?)\s+"
     r"(?:also\s+)?(?:partner|work)(?:s|ed)?\s+with\b" + _NPS +
     r"|\bmatching gifts?(?: programs?)?\b"
     # a giving campaign and whom it is for - not the organisations a product
     # raises money for ("online fundraising campaigns for school districts
     # and PTAs")
     r"|\b(?:giving|donation|fundraising|charity) (?:campaigns?|programs?|drives?|days?|events?"
     r"|matches|committees?)\b"
     r"(?:\s+(?:supports?|benefits?|helps?|raises? (?:money|funds) for|for|to)\b"
     + _NOT_ORGS + _NPS + r")?"
     # ... or the company's own campaign, named as its own ("Holiday toy
     # drive benefiting child welfare and foster care organizations", "an
     # annual giving campaign supporting public schools", "blood drives
     # hosted in partnership with the public health department")
     r"|\b(?:(?:employee|annual|holiday|workplace|corporate|company|internal) )+" + _GIVING +
     # ... hosted by it ("Company-hosted blood drives in partnership with the
     # American Red Cross and local EMS", eighth review)
     r"|\b(?:company|employee|team|staff)-(?:hosted|run|organi[sz]ed|sponsored|led) " + _GIVING +
     r"|\b" + _GIVING_HOSTED +
     r"|\b(?:charitable (?:giving|donations?|contributions?|match\w*)|match(?:es|ing)? (?:your |our |"
     r"employees'? |employee )?(?:charitable )?(?:donations?|gifts?|contributions?))\b"
     r"(?: (?:to|for)\b" + _NPS + r")?"
     # a sponsor or supporter of anything is giving ("proud supporters of
     # youth sports in our hometown", "big supporters of public libraries and
     # the arts", "of the Denver Public Schools Foundation") - unless what
     # follows is plainly a list of customers, a count of them or their reach
     # ("supporters of 300 transit agencies", "youth sports leagues
     # nationwide"), which another frame reads
     r"|\b(?:proud )?(?:sponsors?|supporters?) of\b"
     r"(?!(?:\s+(?:the|our|a|an|over|more than|nearly|about|some))*\s+(?:\d|hundreds|thousands"
     r"|dozens)|(?:\s+[\w'&.-]+){1,10}?\s+(?:agencies|departments|districts|authorities|leagues"
     r"|utilities|operators|organi[sz]ations|cities|counties|municipalities|governments"
     r"|institutions|associations)\s+(?:nationwide|worldwide|statewide|across the (?:country|nation)"
     r"|in \d+ states|in all 50 states))" + _NP +
     r"|\b(?:coach|coaches|coaching|sponsor|sponsors|sponsoring)"
     r" (?:(?:local|our|my|their|your|kids'?|children's|child's) ){0,2}(?:youth|little league"
     r"|kids|high school|club)\b(?:" + _NP + r")?"
     # running for office ("we encourage employees to run for school board
     # or city council", "paid leave to campaign for city council")
     r"|\b(?:run|runs|ran|running|campaign|campaigns|campaigning) for\b(?=(?: [\w'-]+){0,4}?"
     r" (?:office|boards?|councils?|commissions?|seats?|elections?|mayor)\b)" + _NPS),
)
# THE CUTS THE FIFTH REVIEW ADDED NEED THE COMPANY'S OWN VOICE (sixth review,
# 2026-12-15). Made wherever the clause was not a product line, they swallowed
# govtech product lines that name no product: "We partner with school
# districts to provide tutoring and mentoring for students", "Discounted fares
# for paratransit riders ... are built into every fare system we ship", "Set
# up sibling and team discounts for youth sports leagues", "Book drives for
# public libraries and school districts, organized in one place", "Parents
# donate to their school district through Acme's online giving tools",
# "Registration fees at recreation centers ... are collected online". These
# are made only in a clause in the company's own voice (_OWN_VOICE: "we
# offer", "employees", "our team", "our engineers", "our internship", "you'll
# get", "benefits include", "perks", "we donate", "giving back", "join us"),
# and like BOILERPLATE_OWN not where a product verb governs them. So is what
# the company's own paid leave is for ("PTO for jury duty at county courts",
# "paid leave to coach at public schools and parks departments") - in a
# product line PTO for firefighters is a product's - and what its people do
# as volunteers: "volunteer as mentors in K-12 STEM programs", "run a coding
# camp for public schools", "built a volunteer scheduling app for the local
# animal shelter as a giving-back project".
#
# A company's recruiters seek its OWN hires (eighth review): the schools and
# programmes it hires from, or a hire of its own after "to" or "for" ("to find
# great candidates", "to hire apprentices", "for internships", "to fill our
# roles"). A staffing vendor's recruiters fill its customers' openings, and
# those name its buyer: "Our recruiters partner with school districts to fill
# substitute teacher openings", "Our talent team partners with public safety
# agencies to staff 911 centers", "Our hiring team works with police
# departments to run their entry-level testing".
_HIRING_SOURCE = (r"(?:(?:the|a|an|our|local|area|nearby|regional|public|private|state|top|leading"
                  r"|partner|several|many|four-year|two-year|[\w-]+')\s+){0,3}"
                  r"(?:universities|university|(?:community |technical |junior )?colleges?|hbcus?"
                  r"|bootcamps?|coding schools?|trade schools?|technical schools?|high schools?"
                  r"|academies|workforce (?:development )?(?:boards?|agencies|programs?|centers?"
                  r"|organi[sz]ations|partners)|(?:veterans'?|military|transition|nonprofit|alumni)"
                  r" (?:organi[sz]ations|groups|programs?|networks?|associations|services))\b")
_HIRING_SOURCES = (_HIRING_SOURCE + r"(?:\s*,?(?:\s+(?:and|or|&))?\s+" + _HIRING_SOURCE
                   + r"){0,8}")
_OWN_HIRE = (r"(?:to|for|on)\s+(?:(?:help\s+(?:us\s+)?)?(?:find|hire|recruit|source|attract|identify"
             r"|meet|reach|engage|build|grow|diversify|connect\s+with)\s+)?(?:(?:great|top|diverse"
             r"|qualified|local|new|talented|future|young|early-career|entry-level|more|strong"
             r"|motivated|the\s+best|the\s+next)\s+)*(?:talent|candidates|applicants|interns"
             r"|internships|apprentices|apprenticeships|externships|co-?ops|graduates|grads|students"
             r"|veterans|new\s+hires|hires|campus\s+recruiting|(?:recruiting|hiring|career)\s+"
             r"(?:events?|fairs?))\b"
             r"|(?:to|for|on)\s+(?:[\w-]+\s+){0,3}?(?:our|us)\b")
# The company's own people, named in a clause (a perk's or a volunteer's):
# its employees and teams - never a customer's ("transit agency employees",
# "their staff") nor its customer-facing or field staff ("our account
# managers", "our drivers")
_OWN_FOLK = (r"(?<!state )(?<!agency )(?<!city )(?<!county )(?<!district )(?<!government )"
             r"(?<!public )(?<!school )(?<!their )\b(?:employees|staff members|team members"
             r"|teammates|coworkers|colleagues|interns)\b"
             r"|\b(?:all|our|every|each|for)\s+staff\b"
             r"|\bour\s+(?!(?:account|implementation|customer|client|solutions?|professional|onboarding"
             r"|support|field|service|drivers?|dispatchers?|operators?)\b)(?:[\w-]+\s+){0,2}?(?:people"
             r"|employees|engineers|developers|designers|managers|leaders|architects|scientists"
             r"|analysts|interns|team members|teammates|volunteers)\b"
             r"|\byou(?:'ll|\s+will)?\s+(?:get|receive|enjoy|earn|have|ride|save)\b"
             r"|\bour\s+teams?\s+(?:also\s+)?(?:gets?|receives?|enjoys?|earns?|rides?|saves?)\b"
             r"|\byour\s+(?:family|families|kids|children|dependents|commute)\b")
BOILERPLATE_OWN_VOICE = (
    ("its benefits",
     # where a perk is spent ("Childcare stipends can be used at ...")
     r"\b" + _PERK_WORDS + _PERK_UNTIL + r"\s+(?:at|toward|towards)\b" + _NOT_ORGS + _NPS +
     r"(?:\s+(?:run|operated|offered|hosted|organi[sz]ed|provided) by\b" + _NPS + r")?"
     # a team's or a discounted price, and what it is on or for
     r"|\b(?:team discounts?|(?<![\w-])discounted (?:[\w-]+ ){0,2}?(?:pass(?:es)?|tickets?|fares?"
     r"|memberships?|admission|rates?|cards?)) (?:at|on|for|to)\b" + _NOT_ORGS + _NPS +
     # what a wellness program includes ("our wellness program includes
     # access to a behavioral health app and public health resources")
     r"|\bwellness (?:programs?|benefits?|plans?|perks?|offerings?) (?:includes?|including|offers?"
     r"|covers?|provides?|gives?|features?)\b(?: (?:free )?(?:access|discounts?|subscriptions?"
     r"|memberships?) (?:to|on|for)\b)?" + _NPS +
     # what professional development pays for ("including conferences,
     # certifications and community college courses")
     r"|\bprofessional development,? (?:including|such as|like)\b" + _NPS +
     # what its paid leave is for
     r"|\b(?:paid (?:time off|leave|holidays|parental leave|sick leave|sabbaticals?)|pto"
     r"|sabbaticals?) (?:for|to)\b" + _NOT_ORGS + _NPS),
    # a perk had through a partner ("We offer discounted fares for employees
    # through our partnership with the regional transit authority", "Our
    # product managers mentor high school students through a partnership with
    # public schools", seventh review) - only where the clause names the
    # company's own people (_OWN_FOLK), so a service had through a partner
    # keeps it: "Through our partnerships with state Medicaid agencies, we
    # offer non-emergency medical transportation", "We offer free and reduced
    # fares to riders through our partnerships with transit agencies" (eighth
    # review). Only the "cut" group is cut (_spans).
    ("its benefits",
     r"^(?=.*?(?:" + _OWN_FOLK + r")).*?(?P<cut>\b(?:through|via)\s+(?:a|an|our)\s+"
     r"(?:[\w-]+\s+)?partnerships?\s+with\b" + _NPS + r")"),
    ("its hiring",
     # whom it hires from ("we hire from the military, law enforcement, and
     # fire service communities")
     r"\bhir(?:e|es|ed|ing) (?:from|out of)\b" + _NPS +
     # where it holds career fairs (a product runs them too: "Career fairs at
     # community colleges and universities, run end to end by Acme")
     r"|\b(?:career|job|info|information|informational) (?:events?|fairs?|days?|sessions?|nights?"
     r"|open houses?)\b"
     r"(?: (?:are|is|will be|were))?(?: (?:held|hosted|run))?"
     r"(?: (?:at|in|across|throughout)\b" + _NPS + r")?"
     # its recruiters, and whom they work with for its own hires ("our
     # recruiters partner with community colleges and universities", "Our
     # recruiters partner with workforce development boards to find great
     # candidates", seventh review) - see _OWN_HIRE
     r"|\b(?:recruiters?|recruiting (?:team|partners?)|talent (?:acquisition )?(?:team|partners?)"
     r"|hiring (?:team|managers?)|campus team|university relations(?: team)?)\s+(?:also\s+)?"
     r"(?:partner|work|team)(?:s|ed)?\s+(?:up\s+)?with\b(?:\s+" + _HIRING_SOURCES
     + r"(?![^.;:!?]{0,200}\b(?:to|for)\s)|" + _NPS + r"(?=\s+(?:" + _OWN_HIRE + r")))"
     # whom it partners with for its interns ("we partner with local
     # community colleges for our internship program") - not programs its
     # product runs ("Our account managers partner with school districts to
     # run mentoring programs on our platform", seventh review)
     r"|\bpartner(?:s|ed|ing)? with\b" + _NP + r" (?:for|on|through|to (?:offer|host|run|provide"
     r"|create|teach|lead|hold|organi[sz]e)) (?:(?:our|their|an?|paid|free"
     r"|summer) )*(?:[\w-]+ ){0,2}?(?:internships?|interns?|apprenticeships?|externships?"
     r"|co-?ops?|hiring|recruiting|recruitment|mentorships?|mentoring|scholarships?|camps?|clubs?"
     r"|classes|workshops?|bootcamps?|hackathons?|drives?)\b"
     r"(?!(?:\s+programs?)?\s+(?:on|through|with|using|via|in)\s+(?:our|its|the)\s+"
     r"(?:[\w-]+\s+){0,2}?(?:" + _PRODUCT_NOUNS + r")\b)(?: programs?)?"),
    # donations, and to whom ("Matching gifts for donations to public radio,
    # public libraries and public schools") - not where a product carries
    # them in the clause: a product's name, or donations that flow, settle or
    # are made on a portal or page ("Donations to public libraries and animal
    # shelters flow through our own payments engine", "Built on our own
    # platform, donations to public libraries ... settle in a day", eighth
    # review) - though the company's own giving tool is no such product
    # ("Through our giving platform, employee donations to public schools are
    # matched"). Only the "cut" group is cut (_spans).
    ("a volunteering programme",
     r"^(?!.*(?<!giving )(?<!matching )(?<!charitable )(?<!volunteer )(?<!volunteering )"
     r"(?<!benefits )(?<!perks )\b(?:" + _PRODUCT_NOUNS + r"|flow(?:s|ed|ing)?"
     r"|settl(?:e|es|ed|ing|ement)|portals?|pages?)\b).*?(?P<cut>\bdonations "
     r"(?:(?!(?:" + _PRODUCT_NOUNS + r")\b)[\w$%.,-]+ ){0,4}?(?:to|toward|towards)\b" + _NPS + r")"),
    ("a volunteering programme",
     # giving, and to whom ("our foundation donates to affordable housing
     # nonprofits", "we donate to public schools")
     r"\bdonat(?:e|es|ed|ing) (?:(?!(?:" + _PRODUCT_NOUNS + r")\b)[\w$%.,-]+ ){0,4}?"
     r"(?:to|toward|towards)\b" + _NPS +
     # ... and whom its time helps ("Our engineers donate time to help public
     # libraries with digital literacy classes", eighth review) - not the
     # hours a team gives a customer ("Our team donates implementation hours
     # to help public libraries go live on our catalog system")
     r"|\bdonat(?:e|es|ed|ing)\s+(?:(?:their|our|his|her|its|some|free|spare)\s+)?time\s+to\s+"
     r"(?:help|support|serve|teach|tutor|mentor|coach)\b" + _NPS +
     # the scholarships it funds ("We sponsor a scholarship for students at
     # community colleges", seventh review)
     r"|\b(?:sponsor|fund|endow|award|offer)(?:s|ed|ing)?\s+"
     r"(?:(?:an?|our|the|annual|two|three)\s+)*(?:[\w-]+\s+){0,2}?scholarships?\b"
     r"(?:\s+(?:for|at|to|with|through)\b" + _NPS + r")?"
     # the volunteer hours its people put toward a cause ("Employees use
     # their volunteer hours toward school district events", eighth review)
     r"|\b(?:paid\s+)?volunteer(?:ing)?\s+(?:time(?: off)?|days?|hours)\s+(?:toward|towards)\b"
     + _NPS +
     # a giving budget, and what it supports ("Each team gets a giving
     # budget to support public schools", seventh review); pro bono work, and
     # for whom ("pro bono projects for public health departments"); and
     # serving at an election ("serve as poll workers for local election
     # officials") - in its own voice only, so a product's grants, hours and
     # poll workers keep their buyer ("Volunteer grants for parks departments
     # are tracked in one dashboard", "Pro bono hours for legal aid
     # organizations are logged automatically", "Residents who volunteer as
     # poll workers for election officials sign up through our app", eighth
     # review)
     r"|\b(?:giving|donation|charity|volunteer\w*) (?:budgets?|funds?|stipends?|grants?|allowances?"
     r"|credits?)\b(?:\s+(?:to|for)(?:\s+(?:support|help|give to|donate to))?\b" + _NPS + r")?"
     r"|\bpro[- ]bono\b(?:\s+(?:[\w-]+\s+){0,2}?(?:projects?|work|engagements?|hours|services"
     r"|consulting))?(?:\s+(?:for|with|at|to)\b" + _NPS + r")?"
     r"|\b(?:serve|serves|serving|served|work|works|working|volunteer\w*)\s+as\s+(?:an?\s+)?"
     r"(?:poll workers?|poll watchers?|election (?:judges?|workers?|officials?)|jurors?)\b"
     r"(?:\s+(?:for|at|with|in)\b" + _NPS + r")?" +
     # volunteering in a role ("Our engineers volunteer as mentors in K-12
     # STEM programs"), building with a community ("spent the summer
     # building playgrounds with city parks departments"), the classes and
     # camps its people run ("run a coding camp for public schools every
     # summer"), and what they build as a giving project ("built a volunteer
     # scheduling app for the local animal shelter as a giving-back project")
     r"|\bvolunteer(?:s|ing|ed)? as (?:an? )?[\w-]+(?: [\w-]+)? (?:at|with|in|for)\b" + _NPS +
     r"|\b(?:build|builds|built|building) (?:playgrounds?|homes|houses|gardens|trails)\b"
     r"(?: (?:with|for|at|in)\b" + _NPS + r")?"
     r"|\b(?:run|runs|ran|running|host|hosts|hosted|hosting|teach|teaches|taught|teaching|lead"
     r"|leads|led|leading|sponsor|sponsors|sponsored|sponsoring)\s+"
     r"(?:(?:an?|free|weekly|monthly|annual|summer)\s+)*(?:[\w-]+\s+){0,2}?"
     r"(?:camps?|clubs?|class(?:es)?|workshops?|bootcamps?|hackathons?)\s+(?:for|at|in|with)\b"
     + _NPS +
     # the meals its people pack ("our employees packed 20,000 meals for SNAP
     # recipients", seventh review)
     r"|\b(?:pack|packs|packed|packing|cook|cooked|prepare|prepared|assemble|assembled)\s+"
     r"(?:[\d,]+\s+)?(?:meals|lunches|food boxes|care packages|hygiene kits)\b"
     r"(?:\s+(?:for|to|at|with)\b" + _NPS + r")?" +
     r"|\b(?:build|builds|built|building|made|make|makes|making|creat(?:e|es|ed|ing)|develop"
     r"(?:s|ed|ing)?)\b(?:\s+[\w'-]+){1,12}?\s+as\s+(?:a|an|our)\s+(?:giving[- ]back|pro[- ]bono"
     r"|volunteer|charity|community[- ]service)\s+(?:project|effort|initiative)\b"
     # the company's drives, whomever they are for ("a book drive for the
     # public library", "toy drives for foster care agencies", "a coat drive
     # for school districts in our area", seventh review), and its campaigns
     # - not the organisations a product raises money for ("online
     # fundraising campaigns for school districts and PTAs")
     r"|\b" + _DRIVE + r"(?:,? (?:(?:is|are|was|were) )?(?:(?:hosted|held|run|organi[sz]ed"
     r"|sponsored|coordinated) )?" + _GIVING_TO + _NPS + r")?"
     r"|\b" + _GIVING_NOUN + r"(?:,? (?:(?:is|are|was|were) )?(?:(?:hosted|held|run|organi[sz]ed"
     r"|sponsored|coordinated) )?" + _GIVING_TO + _NOT_ORGS + _NPS + r")?"),
)
# Frames that are about hiring from the first word of their clause to the
# last: the clause is cut whole. An EEO term followed by what a company makes
# of it is a product line, not the statement ("E-Verify compliance software
# for school districts", "affirmative action plan software", "reasonable
# accommodation case management").
_AS_PRODUCT = (r"(?![\s),(/-]+(?:[\w-]+[\s),(/-]+){0,3}?(?:software|tools?|platforms?|solutions?"
               r"|compliance|case management|management|data|plans?|reporting|tracking|analytics"
               r"|training|services|modules?|workflows?)\b)")
BOILERPLATE_CLAUSES = (
    ("its EEO statement",
     r"(?:\bequal (?:employment )?opportunity\b|\beeo\b|\baffirmative action\b|\bwithout regard to\b"
     r"|\bprotected (?:veteran|class|characteristic|status)|\breasonable accommodations?\b"
     r"|\be-verify\b|\bfair chance (?:ordinance|act|hiring|employer|initiative|law)s?\b"
     r"|\bgenetic information\b|\bsexual orientation\b|\bgender identity\b|\bnational origin\b"
     r"|\bpay transparency\b|\barrest (?:and|or) conviction\b"
     r"|\bqualified (?:applicants|candidates) (?:will )?(?:receive|be considered|are considered"
     r"|regardless)\b|\bqualified (?:applicants|candidates) with (?:arrest|criminal|conviction)"
     r"|\b(?:does|do|will) not discriminate\b)" + _AS_PRODUCT),
    ("an invitation to apply",
     r"\b(?:encouraged|invited|welcome|welcomed) to apply\b|\bwelcome\W*$"
     # ... and whom it welcomes ("We welcome applicants from courts,
     # prosecutor offices and legal aid organizations", eighth review)
     r"|\bwe\s+(?:also\s+|especially\s+)?(?:welcome|encourage)\s+(?:applicants|candidates)\b"),
    # where it finds its people ("Hiring sources: we post roles with
    # veterans' organizations, universities and workforce development boards",
    # eighth review)
    ("its hiring", r"^\W*(?:hiring|candidate|talent|recruiting) sources?\s*:"),
)
_BOILER = tuple((what, re.compile(src, re.I)) for what, src in BOILERPLATE)
_BOILER_OWN = tuple((what, re.compile(src, re.I)) for what, src in BOILERPLATE_OWN)
_BOILER_OWN_VOICE = tuple((what, re.compile(src, re.I)) for what, src in BOILERPLATE_OWN_VOICE)
_BOILER_CLAUSES = tuple((what, re.compile(src, re.I)) for what, src in BOILERPLATE_CLAUSES)
# Where one clause of an ad ends: a sentence end, a semicolon, a line, a
# bullet, a bar. plain_html already turned each block of the ad into its own
# line. A full stop ends a sentence even after a capital ("in the U.S. Our
# headquarters", "911 centers and EMS. We offer"); only an abbreviation's
# dots ("U.S.", "e.g.", an initial) followed by a lower-case word do not
# ("Used by U.S. transit agencies").
_CLAUSE_END = re.compile(r"(?<=[!?;])\s+"
                         r"|(?<=\.)(?:(?<![A-Za-z]\.[A-Za-z]\.)(?<!\b[A-Za-z]\.)|(?!\s+[a-z]))\s+"
                         r"|\s*[\n\r|\u2022\u00b7\u25aa\u25cf\u25e6]+\s*")


def clauses(text: str) -> list[str]:
    """The text's clauses, each as the words are matched against it."""
    return [c for c in (_plain(x) for x in _CLAUSE_END.split(str(text or ""))) if c]


# A PRODUCT LINE, OR THE COMPANY'S OWN VOICE (fifth and sixth reviews,
# 2026-12-15). A clause is a PRODUCT LINE only where the product is the
# subject at its head and does something ("Our software tracks", "Our payment
# platform collects", "Scheduling software that manages", "tools that
# collect", "We connect", "Acme builds"), or an imperative product verb heads
# it ("Collect", "Manage", "Automate", "Discover and win", "Run", "Track") -
# and in either case what it acts on is not the company's own people, hires
# or offices ("Process background checks of candidates", "Manage flexible
# scheduling for parents", "Run our internal giving campaign", "for the
# Denver office"). Surface words alone are not enough: "Our software
# engineers", "Our product managers", "Our technology leaders" are people
# (_PEOPLE), and "using our own scheduling software" or "we put our software
# to work" later in a clause makes no product line of a giving line. In a
# product line no "for" is a perk's (_perk_for), and the cut its verb governs
# is not made (_governed). A clause is in the company's OWN VOICE when it is
# about its people or giving (_OWN_VOICE), and only there are the cuts of
# BOILERPLATE_OWN_VOICE made. A clause in neither voice is cut as before.
# Only the verb's OBJECT is asked for the company's own (seventh review,
# same day): it ends where an adjunct or the next thought starts
# (_OBJECT_END), so "through our mobile checkout", "on behalf of our agency
# customers" and "so our customers can report impact" leave a product line
# one, and any cut that starts inside that object is the verb's ("Our app
# makes it easy to collect registration fees for", "Our software lets
# agencies set up and run fundraising campaigns for"). What a product IS
# heads a product line too ("Our recruiting platform is built for"), and so
# do the company's customer-facing people at a product's work ("Our
# solutions engineers configure", _STAFF).
_IMPERATIVE = (r"collect|manage|automate|discover|run(?!\s+for\b)|track|process|accept|issue"
               r"|verify|screen|streamline|simplify|digitize|modernize|administer|distribute"
               r"|disburse|launch|reconcile|monitor")
# what a product does, after its name
_DOES = (r"(?:collect|manage|automate|run|track|process|accept|issue|verif(?:y|ie)|screen"
         r"|streamline"
         r"|digitize|modernize|administer|distribute|disburse|launch|reconcile|monitor|help|let"
         r"|bring|offer|provide|deliver|power|handle|support|host|take|capture|enable|make|keep"
         r"|give|send|calculate|connect|match|schedule|route|book|sell|build|organi[sz]e"
         r"|coordinate|integrate|centrali[sz]e|replace|serve|pay|record|simplif(?:y|ie)"
         r"|unif(?:y|ie)|appl(?:y|ie))(?:s|es)?")
_HEAD_IMPERATIVE = re.compile(r"\W*(?:" + _IMPERATIVE + r")\b"
                              r"(?:,?\s+(?:and|or|&)\s+[a-z][\w-]*\b)?", re.I)
# the company's customer-facing people at a product's work for its customers
# ("Our solutions engineers configure team discounts for youth sports
# leagues", "Our implementation consultants set up donation programs for
# public libraries", "Our customer success managers help agencies collect
# registration fees", seventh review) - never its people at their giving
# ("Our solutions engineers coach youth sports on weekends")
_STAFF = (r"account (?:managers?|executives?|teams?)|solutions? (?:engineers?|consultants?"
          r"|architects?|teams?)|implementation (?:consultants?|specialists?|managers?|engineers?"
          r"|teams?)|(?:customer|client) success (?:managers?|teams?)|professional services"
          r" (?:consultants?|teams?)|onboarding (?:specialists?|teams?)")
_STAFF_DOES = (r"(?:(?:configur|implement|deploy|onboard|integrat|migrat)\w*|launch(?:es)?"
               r"|sets?\s+up|rolls?\s+out)\b"
               # ... never a drive, volunteering or event of its own ("Our
               # customer success team set up a book drive for public
               # libraries", eighth review) - a donation programme is a
               # product's ("Our implementation consultants set up donation
               # programs for public libraries")
               r"(?!" + _HELD_FIRST + _HELD_OWN + r"\b|\s+to\s+volunteer\b)"
               r"|helps?\s+(?:agencies|customers|clients|cities|counties"
               r"|districts|departments|governments|utilities|courts|schools|colleges"
               r"|universities)\b")
# A product's head: its name and what it does ("Our software tracks"), or
# what it is ("Our recruiting platform is built for campus recruiting", "Our
# donation platform is how parents donate", seventh review)
_HEAD_PRODUCT = re.compile(
    r"\W*(?:(?:our|the|its|this|their|a|an|one)\s+(?:(?!(?:own|internal)\b)[\w'&.-]+\s+){0,3}?"
    r"(?:" + _PRODUCT_NOUNS + r")\b(?!\s+(?:" + _PEOPLE + r")\b)(?:\s+(?:that|which))?"
    r"|(?:[\w'&.-]+\s+){0,3}?(?:" + _PRODUCT_NOUNS + r")\s+(?:that|which))"
    r"\s+(?:also\s+|now\s+)?(?:" + _DOES + r"|is|are)\b"
    r"|\W*(?:our|the|its|their)\s+(?:[\w-]+\s+){0,2}?(?:" + _STAFF + r")\s+(?:also\s+)?(?:"
    + _STAFF_DOES + r")\b"
    r"|\W*(?:[\w'&.-]+\s+){0,2}?we\s+(?:connect|build|develop|design|sell)\b"
    r"|\W*(?-i:[A-Z])[\w&.'-]*(?:\s+(?-i:[A-Z])[\w&.'-]*){0,2}\s+(?:builds|develops|designs|sells"
    r"|connects|powers|automates|digitizes|modernizes)\b", re.I)
# ... but what a perk or the company's own is heads no product line: a perk
# noun just before the product's name ("Our benefits platform is easy to use,
# with pre-tax commuter passes", "Our volunteer platform is how we organize
# volunteer days"), or "we" or "you" just after it ("Our recruiting platform
# is how we hire from universities", "Our benefits app is where you enroll",
# eighth review)
_IS_HEAD = re.compile(r"\s(?:is|are)$", re.I)
_PERK_PRODUCT = re.compile(r"\W*(?:[\w'&.-]+\s+){0,3}?(?:benefits?|perks?|wellness|volunteer\w*"
                           r"|commuter)\s+(?:" + _PRODUCT_NOUNS + r")\b", re.I)
_IS_OWN = re.compile(r"(?:\s+[\w'-]+){0,2}?\s+(?:we|you)\b", re.I)
# a feature, named as built into every product it ships ("Discounted passes
# for public transit riders are built into every fare system we ship", eighth
# review) - a product line, though nothing heads it
_BUILT_IN = re.compile(r"\b(?:is|are)\s+(?:built|baked)\s+(?:in|into)\s+(?:every|each)\s+"
                       r"(?:(?!(?:benefits?|perks?|wellness|commuter)\b)[\w-]+\s+){0,2}?"
                       r"(?:" + _PRODUCT_NOUNS + r")\b", re.I)
# Where the object of a product verb ends: at a clause mark, or at a word
# that starts an adjunct or the next thought - so "through our mobile
# checkout", "on behalf of our agency customers", "without a trip to the
# front office" and "so our customers can report impact" are no part of it
# (seventh review)
_OBJECT_END = re.compile(
    r"\s*[;:()]|,\s+(?:and\s+|but\s+)?(?:we|our|you|it|they|then|so|which|who|while|plus)\b"
    r"|\s+(?:so|because|while|whereas|without|through|via|using|on behalf of|in order to"
    r"|which|who|whose|where|when|but|then|thanks to|instead of)\b", re.I)
# what a product verb never acts on: the company's own people, hires and
# offices, or a thing of its own ("Run our internal giving campaign", "Run
# the annual giving campaign", "Our platform runs company giving campaigns",
# "Manage flexible scheduling for parents") - not a customer's public, its
# customers or its office ("Our platform lets parents pay registration
# fees", "stipends for foster care providers and kinship caregivers", "our
# agency customers", "a trip to the front office", seventh review)
_OWN_OBJECT = re.compile(
    r"\b(?:candidates?|applicants?|new hires)\b"
    r"|\bfor\s+(?:(?:working|new|busy|all)\s+)?(?:parents|caregivers)\b"
    r"|(?<!state )(?<!agency )(?<!city )(?<!county )(?<!district )(?<!government )(?<!public )"
    r"(?<!school )\b(?:employees|staff members|team members|teammates|coworkers)\b"
    r"|\b(?:our|your|my)\s+(?!(?:[\w'&.-]+\s+){0,2}?(?:" + _PRODUCT_NOUNS + r"|customers?"
    r"|clients?|users?|partners?|checkout)\b)"
    r"|\b(?:our|your|my)\s+(?:own|internal)\b"
    r"|\bthe\s+(?!front\b)(?:[\w'&.-]+\s+){0,2}?(?:office|offices|headquarters|hq)\b"
    r"|\b(?:the|our)\s+(?:annual|holiday|company|company-wide|employee|internal)\b"
    r"|\b(?:company|company-wide|team|staff|employee)\s+(?:[\w-]+\s+)?(?:giving|volunteer\w*"
    r"|donations?|charit\w*|drives?|matching|matches|picnics?|retreats?|outings?)\b"
    r"|\b(?:company|company-wide|staff|employee)\s+(?:[\w-]+\s+)?(?:stipends?|benefits?|perks?"
    r"|discounts?|reimburse\w*|allowances?)\b"
    r"|\bthe\s+(?:whole|entire)\s+(?:company|team)\b", re.I)
_OWN_VOICE = re.compile(
    r"\b(?:employees|staff members|team members|teammates|interns|coworkers|colleagues"
    r"|our\s+(?:[\w-]+\s+){0,2}?(?:team|teams|people|employees|staff|crew|colleagues|benefits?"
    r"|perks?|wellness|foundation|founders?|ceo|culture|engineers|developers|designers|managers"
    r"|leaders|architects|scientists|analysts|specialists|consultants|executives|recruiters"
    r"|internships?|interns|apprenticeships?|scholarships?|mentorships?|mentoring|hiring|recruiting"
    r"|recruitment|giving|donations?|charit\w*|volunteer\w*|matching)"
    r"|you(?:'ll| will)?\s+(?:get|receive|enjoy|earn|have access)"
    r"|your\s+(?:family|families|kids|children|dependents|spouse|commute|own|wellness|health)"
    r"|we\s+(?:also\s+)?(?:offer|give|donate|volunteer|match|sponsor|reimburse|cover|celebrate"
    r"|encourage|hire|recruit|pay\s+for)"
    r"|(?:competitive|comprehensive|generous|great|full)\s+benefits?"
    r"|benefits?\s+(?:include|including|package)|join us|proud(?:ly)?\s+(?:to\s+)?(?:sponsor"
    r"|support)|perks?|giv(?:e|es|ing)[\s-]?back|paid\s+(?:internships?|apprenticeships?"
    r"|externships?|co-?ops?)"
    # ... and the giving it holds and the people it hires (seventh review):
    # "we hold", "the company hosts", "Our ERGs", "our own technicians", "all
    # staff", "run by Acme volunteers", "are run by Acme every quarter", "to
    # provide internships" - what it holds being its giving or an event of
    # its own, and what is its own being its people or giving (_HELD, eighth
    # review)
    r"|we\s+(?:also\s+)?(?:hold|host|run|organi[sz]e)" + _HELD
    + r"|(?:the|our)\s+(?:company|office|offices|hq|headquarters)\s+(?:also\s+)?(?:holds|hosts|runs"
    r"|organi[sz]es|sponsors)" + _HELD
    + r"|(?:employee|business)\s+resource\s+groups?|(?-i:ERGs?)"
    r"|our\s+own\s+(?:[\w-]+\s+){0,2}?(?:technicians|employees|people|team|teams|staff|engineers"
    r"|developers|crews?|volunteers|interns|colleagues|teammates|team members)|our\s+own" + _HELD
    + r"|(?:all|full-time)\s+(?:staff|employees)"
    # ... and each of its teams and people ("Each team gets a giving budget",
    # eighth review)
    r"|(?:each|every)\s+(?:team|employee|team member|teammate|staff member)"
    r"|(?:run|hosted|held|organi[sz]ed|led)\s+by\s+(?:(?-i:[A-Z])[\w&.-]*\s+)?"
    r"(?:volunteers|employees"
    r"|staff|team members|teammates)"
    r"|(?:is|are|was|were)\s+(?:run|hosted|held|organi[sz]ed|sponsored|led)\s+by\s+(?:us|our"
    r"|(?-i:[A-Z])[\w&.-]*\b(?!'s))"
    r"|(?:offer|provide|host|create)\s+(?:paid\s+|summer\s+)?(?:internships|apprenticeships"
    r"|externships)"
    # ... and its causes ("we put our software to work for good causes", "Our
    # CSR program")
    r"|good\s+causes|(?-i:CSR)|corporate\s+(?:social\s+)?responsibility"
    r"|(?:community|social)\s+impact)\b"
    # ("Acme holds food drives for SNAP families", "The Company hosts")
    r"|^\W*(?-i:[A-Z])[\w&.'-]*(?:\s+(?-i:[A-Z])[\w&.'-]*){0,2}\s+(?:also\s+)?(?:holds|hosts"
    r"|organi[sz]es|sponsors)" + _HELD + r"\b", re.I)
# A headline whose product predicate follows it: "Donation programs for
# public libraries and animal shelters, built into one app", "Stipends for
# foster care families and kinship caregivers are disbursed on time",
# "Subsidies for affordable housing ..., calculated automatically". The cut at
# its head is the product's - unless the clause names the company's own
# people or payroll ("Stipends for teachers who mentor our interns are
# disbursed monthly").
_TRAIL = re.compile(r"(?:,\s*|\s+(?:are|is)\s+(?:all\s+)?)"
                    r"(?:(?:built|baked|integrated)\s+in(?:to)?\b|disbursed\b"
                    r"|calculated\s+(?:automatically|instantly|in real time)\b)", re.I)
_TRAIL_OWN = re.compile(r"\b(?:our|your|my|interns|employees|staff|team members|teammates"
                        r"|payroll|paychecks?)\b", re.I)


def _voice(clause: str) -> tuple[str | None, int, int, bool]:
    """The clause's voice - "product", "own" or None - with where its
    product head ends and where that verb's object ends (-1 for none), and
    whether the head is an imperative (see _OWN_VOICE). Only the object is
    asked for the company's own people and things (_OWN_OBJECT). A clause
    nothing heads is a product line where it names a feature built into
    every product the company ships (_BUILT_IN, eighth review)."""
    m = _HEAD_IMPERATIVE.match(clause)
    imperative = bool(m)
    m = m or _HEAD_PRODUCT.match(clause)
    if m and _IS_HEAD.search(m.group(0)) and (_PERK_PRODUCT.match(clause)
                                              or _IS_OWN.match(clause, m.end())):
        m = None
    if m:
        stop = _OBJECT_END.search(clause, m.end())
        end = stop.start() if stop else len(clause)
        if not _OWN_OBJECT.search(clause, m.end(), end):
            return "product", m.end(), end, imperative
    if _OWN_VOICE.search(clause):
        return "own", -1, -1, False
    return ("product" if _BUILT_IN.search(clause) else None), -1, -1, False


def _governed(a: int, what: str, head: int, end: int, imperative: bool) -> bool:
    """Whether the product verb heading the clause (ending at head) governs
    the cut that starts at a: the cut starts inside the verb's object, which
    ends at end ("Our app makes it easy to collect | registration fees for",
    "Our software lets agencies set up and run | fundraising campaigns for",
    seventh review). An imperative governs no hiring ("Manage campus
    recruiting at universities" is the company's own)."""
    return 0 <= head <= a < end and not (imperative and what == "its hiring")


def _spans(clause: str) -> tuple[list[tuple], str | None]:
    """Every span of boilerplate the clause holds, (start, end, kind), in
    order, overlapping ones too - in "pre-tax commuter benefits for public
    transportation" one kind's "pre-tax ..." stops at "for", and its
    "commuter benefits for ..." starts inside it - and the clause's voice."""
    voice, head, end, imperative = _voice(clause)
    first = re.search(r"\w", clause)
    lead = first.start() if first else 0
    spans = []
    owned = _BOILER_OWN + (_BOILER_OWN_VOICE if voice == "own" else ())
    for kind, (what, pat) in [(0, x) for x in _BOILER] + [(1, x) for x in owned]:
        m = pat.search(clause)
        while m:
            # a pattern with a "cut" group cuts that group alone: what it
            # matched before it is a condition, a lookbehind of any length
            a, b = m.span("cut") if "cut" in pat.groupindex and m.start("cut") >= 0 else m.span()
            if b > a:
                if (kind and a == lead and _TRAIL.search(clause, a)
                        and not _TRAIL_OWN.search(clause)):
                    voice = "product"
                elif not (kind and voice == "product" and _governed(a, what, head, end,
                                                                     imperative)):
                    spans.append((a, b, what))
            m = pat.search(clause, a + 1)
    spans.sort()
    return spans, voice


def boilerplate(clause: str) -> str | None:
    """What kind of boilerplate this clause holds (BOILERPLATE_CLAUSES, then
    the first span _cut would cut), or None when it holds none."""
    for what, pat in _BOILER_CLAUSES:
        if pat.search(clause):
            return what
    spans = _spans(clause)[0]
    return spans[0][2] if spans else None


def buyer_text(clause: str) -> str:
    """The clause as the buyer words read it: every span of boilerplate cut
    out, a bar in its place (no buyer word reads across one), or nothing at
    all when the clause is an EEO statement or an invitation to apply."""
    return _cut(clause)[0]


# The kinds of boilerplate after which a "for" names no customer, whatever
# the cut ended on: "volunteer with Habitat | for Humanity and local
# affordable housing nonprofits".
_PERK_KINDS = ("its benefits", "a volunteering programme")


def _cut(clause: str) -> tuple[str, list[int], str | None, list[int]]:
    """buyer_text, where in it each bar ends that stands for a perk - a
    benefit or volunteering, or a cut whose own words end in a perk (_PERK,
    read in the clause BEFORE the cut: "paid leave", "tuition
    reimbursement") - the clause's voice (_voice), and where each bar ends
    that stands for a list of former or retired people. A "for" right after
    a perk's bar is the perk's, not a customer cue (_frames), outside a
    product line; a list connective right after a former list's bar carries
    on that list (_governs)."""
    if any(pat.search(clause) for _what, pat in _BOILER_CLAUSES):
        return "", [], None, []
    spans, voice = _spans(clause)
    out, perks, former, at, n = [], [], [], 0, 0
    for a, b, what in spans:
        if b <= at:
            continue
        if a > at:
            out.append(clause[at:a])
            n += a - at
        out.append(" | ")
        n += 3
        if what in _PERK_KINDS or _PERK.search(clause[max(0, b - 40):b] + " "):
            perks.append(n)
        if what == "an invitation to apply":
            former.append(n)
        at = b
    out.append(clause[at:])
    return "".join(out), perks, voice, former


def _read(text: str) -> tuple[str, list[int], list[tuple], list[int]]:
    """The text as the frames read it - its clauses, each cut (_cut), joined
    by _CLAUSE - where each perk's bar ends in it, each clause's (start,
    voice), and where each former list's bar ends."""
    sep = f" {_CLAUSE} "
    parts, perks, voices, former, n = [], [], [], [], 0
    for c in clauses(text):
        x, ends, voice, lists = _cut(c)
        if not x.strip(" |"):
            continue
        if parts:
            n += len(sep)
        perks += [n + e for e in ends]
        former += [n + e for e in lists]
        voices.append((n, voice))
        parts.append(x)
        n += len(x)
    return sep.join(parts), perks, voices, former


# ------------------------------------------------- the frames that name a buyer

# The occupations a market frame ("<buyer> experience", "experience in
# <buyer>") never reads as a buyer: "two years of police experience" is a job
# history; "5 years of K-12 experience" is a market.
_OCCUPATION = re.compile(
    r"police|law enforcement|sheriff|first responder|firefight|fire (?:department|service|rescue)"
    r"|fire and EMS|(?-i:EMS)|emergency medical|911|9-1-1|dispatch|emergency communications"
    r"|correction|jail|detention|teacher|case ?worker|librarian|probation|parole|judge|prosecut"
    r"|public defender|legal aid|engineer|planner|clerk|manager|administrator|superintendent"
    r"|criminal justice|child welfare|foster care|social services|human services", re.I)
# A customer cue, governing the rest of its clause.
_CUES = (
    # what the company does for them
    # (not "served by": what follows serves, it is not served - "families
    # served by the county's child welfare office")
    r"\bserv(?:e|es|ed|ing)\b(?!\s+(?:as|on|in|by)\b)",
    # not the help a perk gives ("help finding affordable housing near the
    # office")
    # ... nor enrolling an employee's family ("help enrolling family members
    # in Medicaid is available through our benefits concierge")
    r"\bhelp(?:s|ed|ing)?\b(?!\s+(?:finding|find|locating|locate|you find|with relocation"
    r"|(?:you\s+|with\s+)?(?:enroll\w*|sign\w* up)\s+(?:in\s+|for\s+)?(?:your\s+)?(?:family"
    r"|families|dependents?|spouses?|kids|children|loved ones))\b)",
    r"(?<!public )\bpower(?:s|ed|ing)?\b",
    r"\bsupport(?:s|ed|ing|ers? of)?\b(?!\s+(?:our |the )?local\s+(?!(?:governments?|agencies"
    r"|jurisdictions|municipalities|law enforcement|public sector)\b))"
    # (nor the causes a team gives to: "support causes like public schools")
    r"(?!\s+(?:local\s+)?(?:causes|charities|charitable)\b)",
    r"\b(?:equip|enabl|empower|connect|protect|moderniz|digitiz|streamlin|automat|simplif)\w*",
    # who uses it
    r"(?<!can be )(?<!may be )(?<!could be )"
    r"\b(?:used|deployed|installed|adopted|chosen|selected|relied on|licensed|implemented|operated"
    r"|live|trusted|loved|preferred|contracted|offered|sold|marketed|delivered)\s+(?:\w+\s+){0,2}?"
    r"(?:by|in|at|on|across|throughout|with|to)\b",
    r"\b(?:built|designed|made|purpose-built|tailored|created|developed|engineered|optimi[sz]ed)"
    r"\s+(?:\w+\s+){0,2}?for\b",
    # selling to them, working with them
    r"\bsell(?:s|ing)?\b|\bsold\b|\bsales (?:to|into)\b",
    r"\b(?:provid|deliver|bring|market|pitch|present|demo)\w*\s+(?:[\w'/.&-]+\s+){0,6}?(?:to|into)\b",
    r"\bappl(?:ies|ied|ying)\s+(?:[\w'/.&-]+\s+){1,6}?to\b",
    # ("provides state and local governments with AI tools"; not the "with"
    # of another verb: "offer pet insurance and partner with a local
    # animal shelter")
    r"\b(?:provid|offer|giv|equip|furnish)\w*\b(?=(?:\s+(?!(?:partner|work|collaborat|engag|connect"
    r"|meet|volunteer)\w*\b)[\w'/.&-]+){1,8}?\s+with\b)",
    r"\btarget(?:s|ed|ing)?\b|\baim(?:s|ed|ing)?\s+(?:\w+\s+)?at\b|\bcater(?:s|ed|ing)?\s+to\b"
    r"|\b(?:geared|oriented)\s+(?:to|toward|towards|for)\b|\baddress(?:es|ed|ing)\b"
    r"|\bpitch(?:es|ed|ing)\b|\b(?:lists|names)\b(?!\s+of\b)",
    r"\b(?:implementations?|deployments?|installations?|rollouts?|pilots?)\s+(?:\w+\s+){0,2}?"
    r"(?:at|with|in|across|for)\b",
    # not one local charity a team gives time to ("partner with a local animal
    # shelter for adoption days")
    r"\bpartner(?:s|ed|ing|ships?)?\s+(?:\w+\s+)?(?:with|of|to|for)\b"
    r"(?!\s+an?\s+(?:local|nearby|neighborhood)\b)",
    # (not what a training teaches: "how to work with first responders on
    # site")
    r"(?<!\bhow to )\b(?:work|works|working|worked)\s+(?:\w+\s+){0,3}?(?:with|alongside)\b",
    r"\b(?:relationships?|engage\w*|collaborat\w*|footprint|presence)\s+(?:\w+\s+)?"
    r"(?:with|among)\b",
    r"\brepresent(?:s|ed|ing)?\s+(?:\w+\s+){0,2}?at\b",
    r"\b(?:advisor|adviser|partner|provider|vendor|supplier)\s+(?:to|of|for)\b",
    r"\b(?:customers?|clients?|buyers?|audiences?|markets?|sectors?|segments?|verticals?|industries"
    r"|settings|spaces|site types|uses|use cases|sector headings|customer base|client base|user base"
    r"|users|kinds of (?:clients|customers|buyers))"
    r"\s+(?:\w+\s+){0,6}?(?:include|includes|included|including|such as|like|are|range"
    r"|ranges|ranging|span|spans|spanning|across|in|from|cover|covers|counts?|as)\b",
    # ... and "is", "was", "were" after the plural or the base ("our customer
    # base is mostly public utilities"), or right after the singular ("our
    # first client was a city fire department", "our largest segment is
    # municipal water utilities") - never a team named for its customers
    # ("our customer success team is passionate about public transit")
    r"\b(?:customers|clients|buyers|audiences|markets|sectors|segments|verticals|industries|users"
    r"|(?:customer|client|user) base)\s+(?:\w+\s+){0,6}?(?:is|was|were)\b"
    r"|\b(?:customer|client|buyer|audience|market|sector|segment|vertical|industry)\s+(?:is|was"
    r"|were)\b",
    # the lines of a sales or implementation ad (fourth review): "call on
    # planning directors", "prospect into community colleges", "respond to
    # RFPs from housing authorities", "run discovery calls with economic
    # development directors", "train judges and court clerks on our e-filing
    # system", "deep network among police chiefs", "the full sales cycle
    # with", "over half of our revenue comes from K-12"
    r"\bcall(?:s|ed|ing)?\s+on\b|\bengages?\b(?!\s+in\b)",
    r"\b(?:new\s+|net-new\s+)?(?:business|deals|contracts|logos)\s+(?:with|from|across|among|at)\b",
    # (not an employee purchasing program; "map the buying centers inside
    # state courts")
    r"\b(?:procurement|pipeline|purchasing|buying)\s+(?!programs?\b)(?:\w+\s+){0,2}?(?:with|among"
    r"|across|at|within|inside)\b",
    r"\bprospect(?:s|ed|ing)?\s+(?:in|into|to|across|within|among)\b",
    r"\b(?:rfps?|rfqs?|rfis?|rfos?|bids?|solicitations?|tenders?)\s+(?:\w+\s+){0,2}?"
    r"from\b",
    r"\b(?:calls?|meetings?|demos?|demonstrations?|conversations?|discussions?)\s+(?:\w+\s+){0,2}?"
    r"with\b",
    r"\b(?:train|trains|trained|training|onboard|onboards|onboarded|onboarding)\b"
    r"(?=(?:\s+[\w'/.&-]+){1,8}?\s+on(?:to)?\b)",
    r"\b(?:networks?|contacts|connections|rolodex)\s+(?:of\s+(?:\w+\s+){1,2})?(?:in|among|across"
    r"|within)\b",
    r"\bsales cycles?\s+(?:\w+\s+){0,2}?(?:with|for|in|at|into)\b",
    r"\b(?:revenue|bookings|business|sales|growth|arr)\s+(?:\w+\s+){0,2}?"
    r"(?:comes?|came|coming|derives?|derived|split|splits|divided)\s+(?:\w+\s+)?"
    r"(?:from|between|across|among)\b",
    # a product line and the functions it covers ("Municipal operations
    # software: permitting, licensing, code enforcement", "management
    # software including permits, licenses and code enforcement")
    r"\b(?:software|platforms?|solutions?|suites?|systems?|modules?|products?|applications?"
    r"|apps?)\s*(?::|\s(?:including|includes|such as|covering|spanning)\b)",
    r"\b(?:customers?|clients?|buyers?|markets?|sectors?|segments?|verticals?|industries|audiences?)"
    r"\s*:",
    r"\b(?:case stud(?:y|ies)|customer stor(?:y|ies)|testimonials?)\b",
    r"\bon behalf of\b",
    r"\b(?:expand|grow)\w*\s+(?:\w+\s+){0,2}?(?:into|in|across|within)\b",
    r"\b(?:focus(?:ed|es|ing)?|speciali[sz]\w+|dedicated|exclusively)\s+(?:on|in|to)\b",
    r"\b(?:territory|territories|book of business|accounts?|portfolio)\s+(?:of|across|in|covering"
    r"|covers|with|at|including|includes|include|spans|spanning)\b"
    r"|\b(?:territory|territories|book of business)\s*:",
    r"\bacross\b(?!\s+(?:the street\s+)?from\b)",
    r"\bthroughout\b",
)
# Every cue is found, overlapping ones too: in "our Public Sector team
# selling to cities and counties in ..." the market cue "Sector team ... in"
# must not swallow "selling to" (each match is the group inside a lookahead).
_CUE = re.compile("(?=(" + "|".join(_CUES) + "))", re.I)
# ... and none of them frames the company's own people ("we support
# employees who coach youth sports", "a program for employees of public
# universities"): a cue followed by them names no customer. Families are its
# own too ("Our holiday giving drive collects toys for families served by the
# county's child welfare office", "Backup care and tutoring for families with
# children in public schools", seventh review) - but a product's public where
# a product verb heads the clause ("Help families enroll in Medicaid and SNAP
# with one application", sixth review).
_OWN_PEOPLE = re.compile(r"\s+(?:(?:our|all|every|each|eligible|new|full-time|its|your)\s+)?"
                         r"(?:employees?|staff|team ?members?|team|people|you|yourself|everyone"
                         r"|new hires)\b"
                         r"|\s+(?:our|all|every|each|eligible|its|your|employees'?)\s+(?:families"
                         r"|dependents)\b"
                         r"|\s+your\s+(?:local|own|nearby|neighborhood|child's|kids'?|children's)\b",
                         re.I)
_FAMILIES = re.compile(r"\s+(?:families|dependents)\b", re.I)
# ... a product verb heading the clause ("Help families enroll")
_HEAD_VERB = re.compile(r"\W*(?:" + _DOES + r")\b", re.I)
# "for" presents its object as the customer ("software for transit
# agencies"), unless what comes before it is a perk or a sum ("a stipend
# for", "commuter benefits for", "time off for", "$100 a month for", "an FSA
# can be used for", "registration fees for", "grants for", "qualify for") -
# read in the text BEFORE its cuts, so "paid leave for" and "tuition
# reimbursement for" are perks too (_read) - and unless what follows is the
# organisations a company sells to ("employee assistance programs for state
# government and school districts"). An assistance, wellness or rewards
# program is a perk only in the company's own voice (_PERK_OWN): "Employees
# can enroll in our employee assistance program for", but "Employee
# assistance programs for first responders" and "Mobile wellness programs
# for law enforcement, fire and EMS" are product lines. In a product line no
# "for" is a perk's (_voice).
_FOR = re.compile(r"\bfor\b", re.I)
# In a product line, whom donations go to is its customer ("Process
# donations to public schools and education foundations through one portal",
# seventh review); elsewhere it is a cause the company gives to.
_DONATIONS_TO = re.compile(r"\bdonat(?:e|es|ed|ing|ions?)\s+(?:[\w$%.,'-]+\s+){0,4}?"
                           r"(?:to|toward|towards)\b", re.I)
# what may stand between a perk and its "for" ("paid parental leave,
# including for", "a dependent care account you can use for")
_PERK_FILL = (r"(?:,?\s+(?:is|are|be|also|can|may|could|used|use|usable|you|employees|including"
              r"|incl\.|even|especially))*")
_PERK = re.compile(
    r"(?:\b(?:stipends?|reimburse\w*|allowances?|subsid\w*|budgets?|credits?|discounts?|pass(?:es)?"
    r"|mileage"
    r"|cards?|benefits?|insurance|coverage|leave|off|pto|days?|hours?|weeks?|months?|years?"
    r"|available|eligible|covered|paid|memberships?|match(?:es|ing)?|perks?|funds?|dollars|money"
    r"|time|fsas?|hsas?|fees?|grants?|qualif(?:y|ies|ied)|(?:care|spending|savings) accounts?"
    r"|(?:discount|perks?|benefits?|giving|matching) programs?)|\$[\d,.]+k?|\b\d[\d,.]*k?)"
    + _PERK_FILL + r",?\s+$", re.I)
_PERK_OWN = re.compile(r"\b(?:assistance|wellness|rewards?|recognition|referral|loyalty)"
                       r" programs?" + _PERK_FILL + r",?\s+$", re.I)
_PERK_ONLY = re.compile(_PERK_FILL + r",?\s*", re.I)
_FOR_ORGS = re.compile(r"(?:\s+[\w'&-]+){0,4}?\s+(?:agencies|departments|districts|governments?"
                       r"|municipalities|cities|counties|authorities|utilities|jurisdictions|operators"
                       r"|courts|co-ops|cooperatives)\b", re.I)
# A market cue: a market, never an occupation ("experience in K-12", not
# "experience in law enforcement").
_MARKET_CUE = re.compile(
    r"\b(?:experience|expertise|background|knowledge|familiarity|understanding|track record)"
    r"\s+(?:\w+\s+){0,2}?(?:in|with|within|across|of|serving|supporting)\b", re.I)
# A role's title: the role, then a separator, then the market it serves
# ("Account Executive, K-12", "Sales Director - Higher Education",
# "Implementation Consultant-Enterprise Courts and Justice").
_ROLE = (r"account (?:executive|manager|director|lead)|sales(?:\s+[\w-]+){0,2}?"
         r"|business development(?:\s+[\w-]+)?|(?:customer|client) (?:success|experience|services?)"
         r"(?:\s+[\w-]+)?|implementation(?:\s+[\w-]+)?|solutions? (?:engineer|consultant|architect"
         r"|specialist|executive)|consultant|specialist|strategist|executive|representative|director"
         r"|manager|engineer|lead|analyst|architect|vp|vice president|head|trainer|advisor")
_TITLE = re.compile(r"\b(?:" + _ROLE + r")\s*(?:[,:(/]|\s-\s|-(?=(?-i:[A-Z]))|\s-(?=\s))", re.I)
# The product as its clause's subject ("Our platform keeps school districts
# safe", "Grants management that keeps housing authorities in line").
_PRODUCTS = (r"platforms?|software|solutions?|products?|apps?|applications?|systems?|tools?"
             r"|technolog(?:y|ies)|services|sensors?|cameras?|assistants?|marketplace|portal|network"
             r"|registr(?:y|ies)|management|suite|modules?|(?-i:AI|EHR|CAD|RMS|ERP|CRM|SaaS)")
# ... never a product word that names the people who make it ("Our
# software developers donate to public schools", "Our technology leaders
# mentor students at community colleges", sixth review)
_PRODUCT = re.compile(r"\b(?:our|the|its|this|their)\s+(?:[\w'-]+\s+){0,3}?(?:" + _PRODUCTS + r")\b"
                      r"(?!\s+(?:" + _PEOPLE + r")\b)"
                      r"|\b(?:" + _PRODUCTS + r")\s+(?:that|which)\b", re.I)
_GOVERNING = (_CUE, _TITLE, _PRODUCT)
# The subject of its clause: what comes before these, back to the last cut.
_SUBJECT = re.compile(
    r"\b(?:rel(?:y|ies|ied)|depend(?:s|ed)?|count(?:s|ed)?)\s+on\b"
    r"|\b(?:runs?|ran)\s+(?:[\w'-]+\s+){0,3}?on\s+(?:us|our|it|(?-i:[A-Z])[\w-]+)\b"
    r"|\b(?:use|uses|used|using|choose|chooses|chose|trust|trusts|trusted|license|licenses|licensed|buy"
    r"|buys|bought|purchase|purchases|purchased|adopt|adopts|adopted|deploy|deploys|deployed|turn"
    r"|turns|turned|love|loves|partner|partners|partnered|work|works|worked)\s+(?:to\s+|with\s+)?"
    r"(?:us|our|it|its|this|these|the\s+(?:\w+\s+)?(?:platform|product|software|app|system"
    r"|solution|tool|technolog(?:y|ie)|data|service|network|database)s?"
    r"|(?:the\s+)?(?-i:[A-Z])[\w-]+)\b"
    r"|\b(?:manage|manages|managed|log|logs|logged|sign|signs|signed)\s+(?:\w+\s+){0,2}?"
    r"(?:with|through|via|on|in|into)\s+(?:us|our)\b"
    r"|\b(?:struggle|struggles|struggled|struggling|need|needs|face|faces|spend|spends|lack|lacks"
    r"|deserve|deserves|waste|wastes|get|gets|gain|gains)\b"
    # "Fire departments are among the buyers", "Colleges form another named
    # group", "transit operators are listed"
    r"|\b(?:is|are|was|were|form|forms|remain|remains|become|becomes|make up|makes up|made up)"
    r"\s+(?:\w+\s+){0,4}?"
    r"(?:buyers?|customers?|clients?|users|markets?|audiences?|verticals?|segments?|groups?"
    r"|partners)\b"
    r"|\bamong\s+(?:\w+\s+){0,3}?(?:clients|customers|buyers|users|markets|sectors|settings"
    r"|deployments|industries|segments|verticals|audiences)\b"
    r"|\b(?:named|listed|cited|featured)\s+(?:on|in|as|among)\b"
    r"|\b(?:is|are)\s+(?:also\s+)?(?:listed|named|cited|featured|served|supported|targeted"
    r"|represented)\b|\b(?:appears?|appeared)\s+(?:\w+\s+)?(?:on|in|among)\b"
    r"|\b(?:is|are|was|were)\s+(?:also\s+|now\s+|already\s+)?using\b", re.I)
# ... and what flows through the company's product or is run by it
# ("Donations to public libraries and animal shelters flow through Acme's
# checkout", "Career fairs at community colleges and universities, run end to
# end by Acme", sixth review) - by the company, not by a charity's name, and
# never in the company's own voice ("Employee donations to public schools
# flow through our giving platform")
_SUBJECT_PRODUCT = re.compile(
    r"\bflow(?:s|ed|ing)?\s+through\s+(?:us\b|our\b|(?-i:[A-Z])[\w-]*'s\b)"
    r"|\b(?:run|managed|operated|hosted|powered|handled)\s+(?:end[- ]to[- ]end\s+|entirely\s+)?"
    r"by\s+(?:us\b|(?-i:[A-Z])[\w-]+\b(?!\s+(?:for|of|and|(?-i:[A-Z]))))", re.I)
# A market word after it: what the buyer is to the company, or what the
# company makes for it. Organisations in the plural only ("police
# departments"): a single one ("the local police department") is a place.
_MARKETS = (r"sales|selling|markets?|marketplace|customers?|clients?|accounts?|verticals?|sector"
            r"|space|segments?|industry|buyers?|prospects?|territor(?:y|ies)|deals?|contracts?"
            r"|procurement|rfps?|partners|practice|business|community|communities|members"
            r"|beneficiaries|recipients|enrollees|participants|populations?|staff|employees"
            r"|personnel|workforce|leaders|administrators|professionals|teams|users"
            r"|departments|agencies|districts|authorities|offices|organi[sz]ations|orgs"
            r"|institutions|operators|providers|leagues|clubs|associations|boards|bureaus"
            r"|governments|entities|software|platforms?|solutions?|technolog(?:y|ies)|tech|tools"
            r"|apps?|applications|products|case management|management|modernization|scheduling"
            r"|routing|ticketing|payments?|billing|registration|analytics|compliance|reporting"
            r"|workflows?|operations|(?-i:SaaS|CAD|RMS|ERP|CRM|EHR)|systems|suites?|network"
            r"|communications|notifications?|data|courseware|curriculum|content|equipment|devices"
            r"|hardware|vehicles|cameras|radios|drones|signage|displays|kiosks|sensors|assessments"
            r"|reports|report writing|call handling|enrollment|eligibility|records management"
            r"|broadband|modules|programs|go-to-market|go to market|copilots?|plan review"
            r"|account (?:executives?|managers?|directors?)|business development|(?-i:BDRs?|SDRs?)"
            r"|customer success|client success|solutions? (?:engineers?|consultants?|architects?)"
            r"|implementations?|consultants?|specialists?|strategists?|(experience)")
# (never past a perk: "youth sports discounts and family programs")
_GAP = (r"(?:'s|s')?(?:(?:,?\s+|/)(?!(?:for|to|at|in|with|by|from|near|of|on|is|are|was|were|be|has|have"
        r"|that|which|who|we|our|you|the|a|an|its|their|discounts?|stipends?|reimbursements?"
        r"|allowances?|subsid(?:y|ies)|perks?|memberships?)\b)[\w'/-]+){0,4}?")
_AFTER = re.compile(_GAP + r"\s+(?:" + _MARKETS + r")\b", re.I)
# How many of them ("300 transit agencies", "hundreds of colleges"), not a
# span of time or distance ("5 years of", "50 miles of").
_COUNT = re.compile(
    r"(?:(?<![\w$.,/-])\d{1,3}(?:,\d{3})+|(?<![\w$.,/-])\d+|\bhundreds|\bthousands|\bdozens"
    r"|\bmillions|\bhalf|\bmajority|\bevery|\beach)\+?%?(?:\s+of)?"
    r"(?:\s+(?!(?:years?|yrs|months?|weeks?|days?|hours?|hrs|minutes?|mins|miles?|km|seconds?"
    r"|percent|people|employees|staff|members|times|per|a|an|x|dollars|million|billion|am|pm"
    r"|the|with|for|to|at|in|on|by|from|near|into|our|your|their)\b)"
    r"[\w.'&-]+){0,3}?\s+$", re.I)
# How far they reach ("school districts nationwide", "in 40 states").
_REACH = re.compile(
    r"(?:'s|s')?(?:\s+[\w'-]+){0,2}?,?\s+(?:nationwide|worldwide|statewide|countrywide|globally"
    r"|around the (?:world|country|globe)|across (?:the )?(?:country|nation|u\.?s\.?a?\.?"
    r"|united states|north america|america|globe|world|continent|state|region|(?-i:[A-Z])[\w.-]+)"
    r"|(?:in|across) (?:over |more than |nearly |all |every )?(?:\d+|fifty|all 50) (?:states|countries"
    r"|provinces|counties|cities)|in (?:the )?(?:u\.?s\.?a?\.?|united states|north america|nation"
    r"|country)(?![\w])|of (?:all|every) (?:sizes?|types?|kinds?|shapes))", re.I)
# A product line for government buyers ("Medicaid enterprise systems for
# states", "School bus cameras for districts", "Code enforcement software for
# small and mid-size agencies"): every buyer word before it in the line names
# the market the product is made for.
_FOR_GOV = re.compile(
    r"\bfor\s+(?:(?:small|mid-?si[sz]ed?|large|larger|local|state|county|city|public|municipal"
    r"|government|federal|regional|rural|urban|tribal|and|or|&|,|-)\s*)*(?:states|districts|agencies"
    r"|cities|counties|municipalities|governments|govs?|councils|jurisdictions|judiciaries|campuses"
    r"|institutions|utilities|co-ops|cooperatives|authorities|operators|public sector|government)\b",
    re.I)
# A market named first, at the head of its clause ("In higher education,
# it supports ..."), never after a cut (what a cut leaves may be its tail).
_IN = re.compile(r"\s*in\s+(?:the\s+)?", re.I)
# Organisations named after "at" ("pricing at airport parking facilities").
# ... never where someone worked ("previously worked at transit agencies")
_WORKED = re.compile(r"\b(?:work|works|worked|working|employed|employment|interned|internships?"
                     r"|careers?|tenure|stints?|previously|formerly)\s+(?:\w+\s+){0,2}?$", re.I)
_AT = re.compile(r"\bat\s+(?:[\w'&-]+\s+){0,5}?(?:departments|agencies|districts|authorities"
                 r"|facilities|offices|organi[sz]ations|orgs|institutions|operators|providers"
                 r"|governments)\b", re.I)


def _perk_for(t: str, m: re.Match, perks, voice: str | None = None) -> bool:
    """Whether the "for" m of t is a perk's (_PERK, before or across its
    cut; _PERK_OWN in the company's own voice) rather than a customer cue -
    which it still is when the organisations a company sells to follow it
    (_FOR_ORGS), and always in a product line."""
    if voice == "product":
        return False
    s = m.start()
    # only the nearest bar before it can be a perk's: a bar between them
    # stops the filler
    i = bisect.bisect_right(perks, s)
    perk = (_PERK.search(t, max(0, s - 40), s) or (i and _PERK_ONLY.fullmatch(t, perks[i - 1], s))
            or (voice == "own" and _PERK_OWN.search(t, max(0, s - 40), s)))
    if not perk:
        return False
    end = t.find("|", m.end())
    org = _FOR_ORGS.match(t, m.end(), len(t) if end < 0 else end)
    return not (org and _CLAUSE not in org.group(0))


def _frames(t: str, perks=(), voices=(), former=()) -> dict:
    """Where the frames sit in t, a text of clauses joined by _CLAUSE (each
    clause's boilerplate already cut to a bar): the ends of the governing
    cues, the starts of the subject predicates, and the spans after "at".
    perks: where in t each perk's bar ends; voices: where each clause
    starts and its voice; former: where each former list's bar ends
    (_read)."""
    gov, market = [], []
    for pat in _GOVERNING:
        gov += [m.end(1) if pat is _CUE else m.end() for m in pat.finditer(t)]
    perks = sorted(perks)
    former = set(former)
    starts = [n for n, _v in voices]

    def voice(at: int) -> str | None:
        i = bisect.bisect_right(starts, at)
        return voices[i - 1][1] if i else None

    def verb_head(at: int) -> bool:
        i = bisect.bisect_right(starts, at)
        return bool(i) and starts[i - 1] in heads
    heads = {n for n in starts if _HEAD_VERB.match(t, n)}
    gov += [m.end() for m in _FOR.finditer(t) if not _perk_for(t, m, perks, voice(m.start()))]
    gov += [m.end() for m in _DONATIONS_TO.finditer(t) if voice(m.start()) == "product"]
    gov = [e for e in gov if not (_OWN_PEOPLE.match(t, e)
                                  or (_FAMILIES.match(t, e) and voice(e) != "product"
                                      and not verb_head(e)))]
    market += [m.end() for m in _MARKET_CUE.finditer(t)]
    bars = [i for i, ch in enumerate(t) if ch == "|"]
    return {"gov": sorted(gov), "market": sorted(market), "perks": set(perks), "bars": bars,
            "stops": [q for q in bars if (q + 2 in perks and _PERKS_OBJECT.match(t, q + 1))
                      or (q + 2 in former and _FORMER_ON.match(t, q + 1))],
            "subject": sorted([m.start() for m in _SUBJECT.finditer(t)]
                              + [m.start() for m in _SUBJECT_PRODUCT.finditer(t)
                                 if voice(m.start()) != "own"]),
            "for_gov": sorted(m.start() for m in _FOR_GOV.finditer(t)),
            "at": [m.span() for m in _AT.finditer(t)
                   if not _WORKED.search(t, max(0, m.start() - 40), m.start())]}


# A CUE STOPS AT A CUT BAR THAT IS ITS OWN OBJECT (fourth and fifth
# reviews, 2026-12-15). When the bar directly follows the cue - apart from
# filler, _OBJECT - the cut may have been the very thing it governed, and the
# cue reads on past it only if the cut is no benefit or volunteering (a
# perk's bar, _cut) and the words after the bar begin the cue's own object
# rather than carry on the cut's list. "Our customers are | : transit
# agencies and MPOs" reads (the cut was "subject to Title VI"); "Join us for
# quarterly | : food banks, animal shelters and public schools" (the cut was
# "volunteer days at local nonprofits") and "We support | and EMS crews" (the
# cut was "former police officers, firefighters") do not. A bar further on
# is an aside inside the cue's object - an item of its list that holds a
# benefit term - and the list goes on past it: "We sell to employers with |
# , and transit agencies" (commuter benefits), "Trusted by transit agencies,
# parking operators that offer | , and airports" (free parking), "Our
# platform serves cities offering | , and public libraries" (paid parental
# leave). Only a perk's own object stops it there ("We serve cities and
# offer | for foster care placement").
_LIST_ON = re.compile(r"\s*(?:,|(?:and|or|nor|plus)\b)", re.I)
_OBJECT = re.compile(r"(?:\s+(?:to|for|with|by|at|on|in|into|of|from|among|across|the|a|an|our|your"
                     r"|their|its|this|these|those|local|nearby|area|monthly|quarterly|annual"
                     r"|annually|weekly|yearly|regular|paid|free|company|team|employee|holiday|up"
                     r"|\d[\d,.]*%?|hours?|days?))*\s*", re.I)
_PERKS_OBJECT = re.compile(r"\s*(?:for|to|toward|towards|on|at)\b", re.I)
# ... and a former list goes on past its bar only into more people (", and
# EMS crews", ", and EMS chiefs"), never into a customer list it sat inside
# ("Our customers include school districts that hired former teachers, and
# public libraries", seventh review)
_FORMER_ON = re.compile(r"\s*(?:,\s*)?(?:(?:and|or|nor|plus)\s+)?(?:[\w'-]+\s+){0,3}?(?:" + _FORMER
                        + r"|staff|crews?|chiefs?|workers?|personnel|officials?|managers?|employees"
                        r"|leaders?|executives?|directors?|professionals?|veterans?|responders?"
                        r"|paramedics?|emts?|deputies|troopers?|clerks?|planners?|colleagues)\b",
                        re.I)


def _governs(t: str, ends: list[int], start: int, a: int, f: dict) -> bool:
    """Whether a cue in its clause (ends: where the cues end, sorted; start:
    where the clause starts) governs the word at a. Only the nearest cue
    before the word need be asked: a bar that stops it stops every cue
    before it too. Only the first bar after a cue can be its object; every
    later one is an aside, and the asides that stop a cue are found once
    per text (f["stops"], _frames), so a long list costs no walk per word."""
    i = bisect.bisect_right(ends, a)
    if not i or ends[i - 1] < start:
        return False
    e = ends[i - 1]
    bars, stops = f["bars"], f["stops"]
    j = bisect.bisect_left(bars, e)
    if j == len(bars) or bars[j] >= a:
        return True
    q = bars[j]
    if _OBJECT.fullmatch(t, e, q):
        if q + 2 in f["perks"] or _LIST_ON.match(t, q + 1):
            return False
        k = bisect.bisect_right(stops, q)
    else:
        k = bisect.bisect_left(stops, q)
    return k == len(stops) or stops[k] >= a


# A clause about the company's own people has none of them as its buyer
# subject ("Employees who are volunteer EMS responders get paid time off",
# sixth review).
_OWN_SUBJECT = re.compile(r"[\s|]*(?:(?:our|all|many|most|some|the)\s+)?(?:employees|staff members"
                          r"|team members|teammates|colleagues|coworkers|interns)\b"
                          # ... but a customer's are no own people ("Employees at school
                          # districts and transit agencies use our app", seventh review)
                          r"(?!\s+(?:at|of)\s+(?!our\b|(?-i:[A-Z])))", re.I)


def _framed(t: str, m: re.Match, f: dict) -> str | None:
    """Which frame presents the buyer word m of t as a buyer, or None."""
    a, b = m.span()
    start = t.rfind(_CLAUSE, 0, a) + 1
    end = t.find(_CLAUSE, b)
    end = len(t) if end < 0 else end
    job = bool(_OCCUPATION.search(m.group(0)))
    if _governs(t, f["gov"], start, a, f):
        return "cue"
    if not job and _governs(t, f["market"], start, a, f):
        return "market cue"
    cut = max(t.rfind("|", 0, a), start)
    if (any(b <= s < end and "|" not in t[b:s] for s in f["subject"])
            and not _OWN_SUBJECT.match(t, start)):
        return "subject"
    after = _AFTER.match(t, b, end)
    if after and (not after.group(1) or not job):
        return "after"
    if _COUNT.search(t, max(cut, a - 80), a):
        return "count"
    if _REACH.match(t, b, end):
        return "reach"
    if any(x <= a and b <= y for x, y in f["at"]):
        return "at"
    if any(b <= x < end and "|" not in t[b:x] for x in f["for_gov"]):
        return "product line"
    if _IN.fullmatch(t, start, a):
        return "market first"
    return None


# Clauses are joined by this mark, which no buyer word, cue or frame reads
# across (a cut inside a clause is a bar, which frames do read across).
_CLAUSE = "¦"


_FIRST_WORD: dict[str, str] = {}


def _first_word(p: re.Pattern) -> str:
    """The first word of a buyer word's pattern (_word_pattern), lower case:
    a text without it cannot hold the word, and a substring test is much
    cheaper than the pattern's scan. "" (always there) for any other shape."""
    w = _FIRST_WORD.get(p.pattern)
    if w is None:
        head = r"(?<![A-Za-z0-9])"
        body = p.pattern[len(head):] if p.pattern.startswith(head) else ""
        body = body.split(r"\s+")[0].split("(?:s|S)?")[0]
        w = _FIRST_WORD[p.pattern] = re.sub(r"\\(.)", r"\1", body).lower()
    return w


# A ROLE'S TITLE IS READ WHOLE. The first line of an ad - or a title read
# alone - is its title when it reads like one: twenty words at most, no
# sentence ends in it, and its words in capitals, as a title's are
# ("Regional Account Executive EMS/Fire", "Senior Account Executive- Public
# Safety", "State and Local Government (SLG) Account Executive", "Medicaid
# Call Center Representative"). A title holds no boilerplate, and every
# buyer word in it names the line of work the role is hired for. An ad's
# sentences are not written so, and only its first line can be its title
# (build_board reads "<title>\n<ad>", admin the title alone).
# (three letters before the stop are as good as more for a search, and do
# not rescan a long run of letters from each of its letters: 25,000
# characters with no space took 2.8 s of CPU)
_SENTENCE_END = re.compile(r"[.!?][\"')\]]*\s*$|[a-z]{3}[.!?]\s+[A-Z]")
_SMALL = {"a", "an", "and", "or", "of", "the", "for", "to", "in", "at", "on", "with", "by", "from",
          "&", "-", "|", "/", "+", "–", "—", "nor", "per", "vs", "via", "into"}


def _title(text: str) -> str:
    """The text's first line if it reads as a role's title, else ""."""
    head = str(text or "").split("\n", 1)[0].strip()
    words = [w for w in re.findall(r"[^\s]+", head) if w.lower() not in _SMALL]
    alpha = [w for w in words if re.match(r"[\W\d]*[A-Za-z]", w)]
    if not alpha or len(head.split()) > 20 or _SENTENCE_END.search(head):
        return ""
    caps = sum(1 for w in alpha if re.match(r"[\W\d]*[A-Z]", w))
    return head if caps >= 0.75 * len(alpha) else ""


def buyers_named(text: str, patterns: dict[str, list[re.Pattern]]) -> list[str]:
    """The sectors whose buyer this text names, in schema order: read clause
    by clause, each clause's boilerplate cut out (_read), and a buyer word
    counted only in a frame that presents it as a buyer (_framed)."""
    t, perks, voices, former = _read(text)
    if not t:
        return []
    f = None
    named = []
    low = t.lower()
    title = " | ".join(buyer_text(c) for c in clauses(_title(text)))
    for s, ps in patterns.items():
        if title and any(p.search(title) for p in ps):
            named.append(s)
            continue
        for p in ps:
            if _first_word(p) not in low:
                continue
            for m in p.finditer(t):
                if f is None:
                    f = _frames(t, perks, voices, former)
                if _framed(t, m, f):
                    break
            else:
                continue
            named.append(s)
            break
    return named


def buyer_frames(text: str, patterns: dict[str, list[re.Pattern]]) -> list[tuple]:
    """Every buyer word in the text as (sector, the words, its frame or None):
    what buyers_named read and why, for a check's message or a person."""
    t, perks, voices, former = _read(text)
    f = _frames(t, perks, voices, former)
    title = " | ".join(buyer_text(c) for c in clauses(_title(text)))
    return [(s, m.group(0), _framed(t, m, f) or ("title" if title and m.group(0) in title else None))
            for s, ps in patterns.items() for p in ps for m in p.finditer(t)]


def role_also(also, primary: str | None, named) -> list[dict] | None:
    """The extra filings ONE ROLE takes from its company's `also`.

    Its main group gets every role, so an extra in the main group's own sector
    (a second sub-group of it) stays. An extra in another group stays only
    when `named` - the groups whose buyer the posting's own text names -
    holds it. Stripped to {sector, category} either way."""
    named = set(named or ())
    keep = [a for a in also_pairs(also) or []
            if a["sector"] == primary or a["sector"] in named]
    return keep or None


# ------------------------------------------------------- the model's buyer reads
#
# THE OWNER'S YES OF 2026-12-15 ("yes, build the model read"): the nightly role
# review asks the model, once per ad, which groups' buyer a role's ad names, each
# with a quote the code finds in that ad and that holds one of the group's buyer
# words (review_roles.buyer_phase, data/buyer_reads.json). The hand-written
# matcher above (buyers_named) stays, FROZEN, as the backup for every role with no
# read: a Workday role, a hand capture, a night with no credit or no refresh, an ad
# changed since its read, a group added since. ONE HELPER, ad_names, is what both
# build_board.file_roles (the crawl and every redraw) and admin.sort_companies (the
# desk) file a role by, so the board and the desk cannot disagree. role_also does
# not change: it is handed the groups named either way.

def cross_groups(c: dict) -> list[str]:
    """The groups a company's extras file it under BESIDES its main group's own
    sector, in its `also` order: the extras the role rule decides role by role (an
    extra in the main group's own sector takes every role)."""
    main = (c or {}).get("sector")
    out: list[str] = []
    for a in also_pairs((c or {}).get("also")) or []:
        if a["sector"] != main and a["sector"] not in out:
            out.append(a["sector"])
    return out


def is_read(rec) -> bool:
    """Is a buyer_reads.json record a READ the role rule may apply: the model's
    answer for one ad, its quotes checked, with the groups it was asked about and
    the digest of the ad it read? A paid try that gave no usable answer is kept
    (with `tries`, no `named`) so the same ad is not bought night after night, and
    files nothing: the matcher decides that role."""
    return (isinstance(rec, dict) and isinstance(rec.get("named"), list)
            and isinstance(rec.get("asked"), list)
            and isinstance(rec.get(AD_SHA), str) and bool(rec.get(AD_SHA)))


def read_of(posting: dict, reads, renamed=None):
    """(asked, {group: quote}, on) of the read that applies to this posting, or None.

    A read applies when there is one for the posting's opening and the posting
    carries no ad digest or the very one the read was made from (an ad changed
    since its read is decided by the matcher until it is read again). Group names
    are read through schema.json `renamed` (`renamed`, the map; None is no map), so
    a read made before a rename speaks of the group by its name now; a group the
    read named that it was not asked about is no group."""
    import group_names
    m = renamed if isinstance(renamed, dict) else {}
    rec = (reads or {}).get((posting or {}).get("opening_id") or "") if isinstance(reads, dict) else None
    if not is_read(rec):
        return None
    sha = (posting or {}).get(AD_SHA)
    if sha and sha != rec[AD_SHA]:
        return None
    asked = {group_names.resolve_sector(g, m) for g in rec["asked"] if isinstance(g, str) and g}
    named: dict = {}
    for n in rec["named"]:
        if isinstance(n, dict) and isinstance(n.get("group"), str):
            g = group_names.resolve_sector(n["group"], m)
            if g in asked:
                named.setdefault(g, str(n.get("quote") or ""))
    return asked, named, rec.get("on")


def ad_filing(posting: dict, reads, patterns: dict, renamed=None) -> dict:
    """How the role rule reads ONE posting: {named, title, matcher, read}.

    `named` is the groups whose buyer the posting names, what role_also is handed:
      - the groups its TITLE names (buyers_named on the title alone), always;
      - where a read applies (read_of): the groups the model named with a checked
        quote, and for a group the read was NOT asked about (added since) the
        matcher's word on it;
      - otherwise EXACTLY today's matcher: the groups the crawl read off its title
        and ad (`buyers_in_ad`), and its title.
    `read` is {asked, named: {group: quote}, on} of the read applied, or None."""
    title = set(buyers_named((posting or {}).get("title") or "", patterns))
    matcher = set((posting or {}).get(AD_NAMES) or ())
    got = read_of(posting, reads, renamed)
    if got is None:
        return {"named": title | matcher, "title": title, "matcher": matcher, "read": None}
    asked, model, on = got
    return {"named": title | set(model) | (matcher - asked), "title": title, "matcher": matcher,
            "read": {"asked": asked, "named": model, "on": on}}


def ad_names(posting: dict, reads, patterns: dict, renamed=None) -> set:
    """The groups whose buyer ONE posting names, for role_also: ad_filing's `named`.
    The one rule build_board.file_roles and admin.sort_companies both file by."""
    return ad_filing(posting, reads, patterns, renamed)["named"]


def quote_names(quote: str, group: str, patterns: dict) -> bool:
    """Does a quote hold one of `group`'s buyer words (schema.json buyer_words, read
    as the matcher reads them: whole words, a plural s, an acronym in capitals)?
    The code's half of a buyer read: the model says a mention presents a buyer,
    and the words must be that group's."""
    t = _plain(quote)
    return bool(t) and any(p.search(t) for p in (patterns or {}).get(group) or [])
