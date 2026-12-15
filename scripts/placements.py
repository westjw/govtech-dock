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


# A JOB AD'S BOILERPLATE NAMES NO BUYER (review, 2026-12-15). The buyer words
# name a group's buyer where the ad says who the company sells to; the same
# words turn up in the parts of an ad that are about the job itself - the
# degree it asks for ("an accredited institution of higher education"), the
# benefits ("pre-tax public transportation passes"), the office ("close to
# the airport", "access to tennis courts"), its terms ("a 90-day probation
# period"), its schedule ("time permitting"), the EEO statement, a health
# policy, a volunteering programme, an invitation ("former teachers
# welcome"). The owner's rule files a role under another group "only when the
# job ad names that buyer", so a CLAUSE of the ad that is any of these names
# nobody, whatever words it holds. Precision over reach: a role no clause
# files is still filed under its company's main group. selftest's
# check_a_job_ads_boilerplate_names_no_buyer holds both lists.
BOILERPLATE = (
    ("the degree it asks for",
     r"\bbachelor|\b(?:master|associate)(?:'s|s'|s) (?:degree|in)\b"
     r"|\b(?:master|associate|bachelor) of (?:arts|science|applied|business|public|fine)\b"
     r"|\bmba\b|\bph\.? ?d\b|\bdoctora(?:te|l)\b|\bged\b|\bdiplomas?\b|\bcoursework\b"
     r"|\b(?:college|university|four-year|4-year|two-year|2-year|graduate|undergraduate"
     r"|advanced|technical|relevant|related|equivalent) degrees?\b"
     r"|\bdegrees? (?:in|from|required|preferred|or equivalent)\b"
     r"|\b(?:from|of|at) (?:an? )?accredited\b|\baccredited (?:college|university|institution|school)"
     r"|\bgraduat(?:e|es|ed|ing) (?:of|from)\b|\bequivalent combination of\b"),
    ("its benefits",
     r"\bpre-?tax\b|\bcommuter (?:benefits?|pass(?:es)?|programs?|checks?|subsid\w*)"
     r"|\bcommuting (?:costs?|benefits?|allowance|reimburse\w*|stipend)"
     r"|\b(?:transit|transportation|commute|parking|travel|mileage|gym|fitness|wellness|phone"
     r"|internet|home office) (?:reimburse\w*|subsid\w*|allowance|stipend|benefits?|pass(?:es)?)\b"
     r"|\b(?:reimburse\w*|subsidi[sz]ed|allowance|stipend) for (?:public |your )?(?:transportation"
     r"|transit|parking|commut\w*)|\b401 ?\(?k\)?|\bpaid (?:time off|leave|holidays|parental)"
     r"|\bpto\b|\bparental leave\b|\b(?:medical|health),? (?:and )?dental\b|\bdental,? (?:and )?vision\b"
     r"|\b(?:dental|vision) (?:insurance|coverage|plans?|benefits)\b"
     r"|\b(?:health|life|disability|medical) insurance\b|\b(?:medical|health) (?:coverage|benefits)\b"
     r"|\bbehavioral health (?:coverage|benefits|plans?)\b|\btuition (?:reimbursement|assistance)"
     r"|\bemployee assistance\b|\bperks?\b|\bbenefits? (?:package|include|includes|including)\b"
     r"|\bcompetitive (?:salary|pay|compensation|benefits)\b"
     r"|\b(?:employee|personal) (?:development|growth)\b|\b(?:professional|career) growth\b"
     r"|\blearning and development\b"
     r"|\bfor (?:every|each|all|our) (?:employees?|team members?|staff)\b"),
    ("the office and what is near it",
     r"\bclose to (?:the|our|a|an|major|downtown|public|several|two|three)\b"
     r"|\bnear(?:by)? (?:the|our|a|an|major|downtown|several|two|three|light rail|public"
     r"|transit|metro|commuter)\b|\bminutes (?:away )?(?:from|to) (?:the|our|downtown|campus|headquarters)\b"
     r"|\bminutes away\b|\bwalking distance\b|\b(?:from|to) the airport\b"
     r"|\bshort walk\b|\bsteps (?:from|away)\b|\baccessible (?:by|via)\b|\beasy access to\b"
     r"|\blocated (?:in|at|near|on|off|across|next|downtown|just)\b"
     r"|\bacross (?:the street )?from\b"
     r"|\bconvenient(?:ly)? (?:located|to)\b|\b(?:office|offices|headquarters|hq) (?:is|are)"
     r" (?:located|in|near|close)\b|\baccess to (?:an? |the |our )?(?:on-?site |free )?(?:gym"
     r"|fitness|tennis|pool|aquatics|recreation|community|basketball|pickleball|amenit\w*|wellness)"
     r"|\btennis\b|\bpickleball\b|\b(?:basketball|food|padel|squash|volleyball|sports?) courts?\b"
     r"|\bamenit(?:y|ies)\b|\b(?:thriving|vibrant|booming|bustling) (?:[\w-]+ ){0,3}(?:scene|tourism"
     r"|nightlife|culture)\b|\b(?:music|food|arts?|nightlife|restaurant) scenes?\b"
     r"|\b(?:world-class|year-round|abundant) (?:[\w-]+ ){0,2}(?:outdoor|recreation|hiking|skiing|beaches)\b"
     r"|\benjoy (?:the |our |easy )?(?:[\w-]+ ){0,2}(?:outdoors?|mountains|beaches|lifestyle|sunshine)\b"
     r"|\b(?:top|leading|best|elite) (?:universities|colleges|schools)\b|\brecruit\w* (?:from|at|on)\b"
     r"|\bcampus recruit\w*"
     r"|\bfree (?:parking|lunch|lunches|snacks|meals)\b|\bon-?site (?:parking|gym|fitness|cafe"
     r"|cafeteria|childcare)\b|\bfitness (?:center|membership|reimbursement|stipend)\b"
     r"|\bparking (?:is |are )?(?:available|on-?site|provided)\b"),
    ("its terms of employment",
     r"\bprobation(?:ary)? period\b|\b(?:introductory|trial) period\b|\b\d+-(?:day|month)"
     r" probation\b|\bat-will\b|\b(?:pass|undergo|complete|subject to|satisfactory|successful)"
     r" (?:an? )?(?:[\w-]+ ){0,2}background (?:checks?|screening|investigation)\b"
     r"|\bbackground (?:checks?|screening|investigation) (?:is |are |will be )?required\b"
     r"|\bpolice (?:checks?|clearance|record)\b|\bcriminal (?:records?|history|background)"
     r" (?:check|screening)|\bdrug (?:and alcohol )?(?:tests?|testing|screens?|screening)\b"
     r"|\bmust pass\b"),
    ("its schedule",
     r"\b(?:time|weather|schedule|scheduling|budget|budgets|conditions|circumstances|workload"
     r"|space|staffing|capacity|law|laws|travel|business needs) permitting\b"
     r"|\bpermitted by (?:applicable )?law\b|\bwhere permitted\b"
     r"|\bpermitting (?:you|employees|staff|team members|remote|hybrid|flexible|work|us|them)\b"),
    ("its EEO statement",
     r"\bequal (?:employment )?opportunity\b|\beeo\b|\baffirmative action\b|\bwithout regard to\b"
     r"|\bprotected (?:veteran|class|characteristic|status)|\breasonable accommodation"
     r"|\be-verify\b|\bfair chance\b|\bdiscriminat\w*|\bgenetic information\b|\bsexual orientation\b"
     r"|\bgender identity\b|\bnational origin\b|\bpay transparency\b|\barrest (?:and|or) conviction\b"
     r"|\bjustice-involved\b"),
    ("a health policy",
     r"\bvaccinated\b|\bproof of vaccination\b|\bvaccination (?:policy|requirement|status|mandate)"
     r"|\bcovid(?:-19)? (?:policy|protocols?|safety|precautions|requirements?|guidelines)\b"
     r"|\bmasks?\b|\bpublic health (?:guidance|guidelines|emergency|orders?|recommendations)\b"
     r"|\b(?:follow|follows|following|per|according to|in line with|consistent with"
     r"|in accordance with)\b[^.;]{0,60}\bguidance\b|\bguidance (?:from|of|issued by)\b"),
    ("an invitation to apply",
     r"\bto apply\b|\b(?:are|is|also|especially|all) (?:welcome|encouraged)\b|\bwelcome\W*$"
     r"|\b(?:former|retired) (?:k-12 |school |public school |law enforcement |police )?(?:teachers?"
     r"|educators?|principals?|officers?|firefighters?|librarians?|caseworkers?|case workers?"
     r"|dispatchers?|nurses?|social workers?|administrators?|superintendents?)\b"),
    ("a volunteering programme",
     r"\bvolunteer(?:s|ing|ed)? (?:at|with|in|for|time|days?|hours|opportunit\w*|programs?"
     r"|events?)\b|\bvto\b|\bgiv(?:e|ing) back\b|\bcommunity service\b|\bdonation matching\b"
     r"|\bmatching gifts?\b|\bcharitable (?:giving|donations?|contributions?|match\w*)\b"
     r"|\b(?:coach|coaches|coaching|sponsor|sponsors"
     r"|sponsoring) (?:local |our )?(?:youth|little league|kids)"),
)
_BOILER = tuple((what, re.compile(src, re.I)) for what, src in BOILERPLATE)
# Where one clause of an ad ends: a sentence end (not the dot of "U.S." or
# "e.g."), a semicolon, a line, a bullet, a bar. plain_html already turned
# each block of the ad into its own line.
_CLAUSE_END = re.compile(r"(?<=[.!?;])(?<![A-Z]\.)(?<![a-z]\.[a-z]\.)\s+"
                         r"|\s*[\n\r|\u2022\u00b7\u25aa\u25cf\u25e6]+\s*")


def clauses(text: str) -> list[str]:
    """The text's clauses, each as the words are matched against it."""
    return [c for c in (_plain(x) for x in _CLAUSE_END.split(str(text or ""))) if c]


def boilerplate(clause: str) -> str | None:
    """What kind of boilerplate this clause is (BOILERPLATE), or None when it
    is not - when it may name a buyer."""
    for what, pat in _BOILER:
        if pat.search(clause):
            return what
    return None


def buyers_named(text: str, patterns: dict[str, list[re.Pattern]]) -> list[str]:
    """The sectors whose buyer this text names, in schema order: read clause
    by clause, a clause of boilerplate naming nobody. The clauses left are
    joined by a bar, which no buyer word can match across."""
    t = " | ".join(c for c in clauses(text) if not boilerplate(c))
    if not t:
        return []
    return [s for s, ps in patterns.items() if any(p.search(t) for p in ps)]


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
