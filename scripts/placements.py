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
# job ad names that buyer", so those words name nobody.
#
# WHAT IS CUT IS THE BOILERPLATE, NOT THE SENTENCE (second review, same day).
# Cutting every clause that held a cue word lost real buyer sentences:
# "Located in Austin, we build software used by 300 transit agencies", "drug
# testing for treatment courts and probation", "digital transit passes for
# 200 transit agencies". So each pattern in BOILERPLATE matches the SPAN it is
# about - its cue and the words the cue governs ("located in" and the place,
# up to a comma or the word that starts the next thought; "Bachelor's degree"
# and the field or school after "in" or "from") - and only that span is cut;
# the rest of the clause is still read. Each cue is held to its job-terms
# frame: "of accredited" only after a degree, "top universities" only where
# the company recruits, "guidance" only a health authority's, "drug testing"
# only what an applicant must pass, "free parking" not "checkout-free
# parking". Two frames are about hiring from end to end and cut their whole
# clause (BOILERPLATE_CLAUSES): the EEO statement, whose lists run over
# commas ("without regard to race, color, ... or Medicaid"), and an
# invitation to apply. Precision over reach still: a role no clause files is
# filed under its company's main group. selftest's
# check_a_job_ads_boilerplate_names_no_buyer holds both lists.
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
# Administration or a related field"
_NPS = _NP + r"(?:\s*,(?:\s+(?:and|or)\b)?" + _NP + r")*"
# a list of places ("near the state capitol, city hall and public library"):
# past a comma only into the item that ends the list - one holding "and" or
# "or" and running to the next mark - so "Located in Austin, police
# departments use it" and "near Chicago, and police departments in 40 states
# use it" stop at the comma
_NPL = (_NP + r"(?:\s*,(?=(?:\s+(?!(?:" + _NEXT + r")\b)[\w'/.&-]+){0,7}?\s+(?:and|or)\s)"
        + _NP + r"(?=\s*(?:[,;:.!?)]|$)))*")
# what follows "close to" / "near" when it is a place: a determiner, a
# transit word or a proper name - not "close to 500 transit agencies", not
# "near real-time"
_PLACE = (r"(?=\s+(?:(?:the|our|a|an|major|downtown|public|several|two|three|light rail"
          r"|transit|metro|commuter)\b|(?-i:[A-Z])))")
# the people a job ad invites ("former teachers", "retired police officers
# and firefighters")
_FORMER = (r"(?:(?:k-12|school|public school|law enforcement|police|fire) )?(?:teachers?"
           r"|educators?|principals?|officers?|firefighters?|librarians?|case ?workers?"
           r"|dispatchers?|nurses?|social workers?|administrators?|superintendents?|judges?"
           r"|prosecutors?|police|cops?)")
BOILERPLATE = (
    ("the degree it asks for",
     r"(?:\b(?:bachelor|master|associate|doctoral|doctorate|graduate|undergraduate|college"
     r"|university|four-year|4-year|two-year|2-year|advanced|technical|relevant|related"
     r"|equivalent)(?:'s|s'|s)? degrees?\b|\bbachelor(?:'s|s'|s)?\b|\b(?:master|associate)(?:'s|s')"
     r"|\b(?:master|bachelor|associate|doctor)s? of\b" + _NP +
     r"|(?-i:\b(?:BA|BS|BSc|MA|MS|MSc|MBA|MPA|MPH|MSW|JD|PhD|B\.A\.|B\.S\.|M\.A\.|M\.S\.)"
     r"(?:\s*/\s*(?:BA|BS|BSc|MA|MS|MSc|MBA|MPA|MPH|MSW))*(?![\w.]))"
     r"|\bdegrees?\b|\bcoursework\b|\bhigh school diploma\b|\bdiploma (?:or (?:a )?(?:ged|equivalent)"
     r"|required|preferred)\b|\bged\b|\bph\.? ?d\b)"
     r"(?:\s+(?:in|from|of|at)\b" + _NPS + r")*"
     r"|\bgraduat(?:e|es|ed|ing|ion) (?:of|from)\b" + _NPS +
     r"|\b(?:enrolled|studying|studies) (?:in|at) (?:an? )?accredited\b" + _NP +
     r"|\bequivalent combination of\b"),
    ("the experience it asks for",
     r"\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\+?(?: or more)? years?(?: of)?"
     r"(?: [\w-]+){0,2} experience\b"
     r"|\b(?:prior |previous |past )?(?:work )?experience as an?\b" + _NPS),
    ("its benefits",
     r"\bpre-?tax\b(?:" + _NP + r")?"
     r"|\b(?:commut(?:er|ing) (?:benefits?|pass(?:es)?|programs?|checks?|subsid\w*|costs?"
     r"|allowance|reimburse\w*|stipend)|(?:public )?(?:transit|transportation|commute|parking"
     r"|travel|mileage) (?:benefits?|subsid\w*|allowance|reimburse\w*|stipend))\b"
     r"(?: for (?:public |your |daily )?(?:transit|transportation|commut\w*|parking|travel"
     r"|the bus|buses|rail|trains?)\b(?:" + _NP + r")?)?"
     r"|\b(?:gym|fitness|wellness|phone|internet|home office) (?:reimburse\w*|subsid\w*|allowance"
     r"|stipend|benefits?)\b(?: for\b" + _NP + r")?"
     r"|(?<![\w-])(?:subsidi[sz]ed|free|discounted|reduced|monthly|annual|reimbursed"
     r"|company-paid|employer-paid) (?:public )?(?:transit|transportation|bus|rail|metro"
     r"|commuter|parking|train)(?: and (?:parking|transit))? (?:pass(?:es)?|cards?)\b"
     r"|\b(?:reimburse\w*|subsidi[sz]ed|allowance|stipend) for (?:public |your )?"
     r"(?:transportation|transit|parking|commut\w*)"
     r"|\b40[13] ?\(?[kb]\)?|\bpaid (?:time off|leave|holidays|parental|sick)\b|\bpto\b"
     r"|\bparental leave\b|\b(?:medical|health),? (?:and )?dental\b|\bdental,? (?:and )?vision\b"
     r"|\b(?:dental|vision) (?:insurance|coverage|plans?|benefits)\b"
     r"|\b(?:health|life|disability|medical) insurance\b|\b(?:medical|health) (?:coverage|benefits)\b"
     r"|\bbehavioral health (?:coverage|benefits|plans?)\b|\btuition (?:reimbursement|assistance)\b"
     r"(?:(?: for (?:courses|classes|degrees|coursework|study|studies|programs?))?"
     r" (?:at|from)\b" + _NPS + r")?"
     r"|\bemployee assistance(?: programs?)?\b|\bperks?\b|\bbenefits? (?:package|include|includes"
     r"|including)\b|\bcompetitive (?:salary|pay|compensation|benefits)\b"
     r"|\b(?:employee|personal) (?:development|growth)\b|\b(?:professional|career) growth\b"
     r"|\blearning and development\b"
     r"|\binvest(?:s|ing|ment)? in (?:your |our |the )?(?:people|team|employees?|staff|workforce"
     r"|careers?|professional|personal|growth|development|learning|training)\b(?:" + _NP + r")?"
     r"|\bfor (?:every|each|all|our) (?:employees?|team members?|staff(?: members?)?)\b"
     r"|\b(?:employee |exclusive )?discounts? (?:at|on)\b" + _NP),
    ("the office and what is near it",
     r"\b(?:close|next|adjacent) to\b" + _PLACE + _NPL +
     r"|\bnear(?:by)?\b" + _PLACE + _NPL +
     r"|\bminutes (?:away )?(?:from|to|of)\b" + _NPL + r"|\bminutes away\b"
     r"|\b(?:close )?proximity (?:to|of)\b" + _NPL +
     r"|\bshuttles? (?:service )?(?:to|from)\b" + _NPL +
     r"|\bwalking distance(?: (?:of|to|from)\b(?:" + _NPL + r")?)?"
     r"|\b(?:short|quick|easy) (?:walk|drive|ride|commute) (?:from|to)\b" + _NPL +
     r"|\bsteps (?:from|away from|to)\b" + _NPL +
     r"|\baccessible (?:by|via|from)\b" + _NPL +
     r"|\beasy access to(?=\s+(?:public transit|public transportation|light rail|highways?"
     r"|freeways?|interstates?|downtown|restaurants|transit|metro|the (?:airport|highway"
     r"|freeway|interstate))\b)" + _NPL +
     r"|\blocated (?:in|at|near|on|off|across|next to|downtown|just|within|close to)\b(?:" + _NPL + r")?"
     r"|\bacross (?:the street )?from\b" + _NPL +
     r"|\bconvenient(?:ly)? (?:located|to)\b(?:" + _NPL + r")?"
     r"|\b(?:office|offices|headquarters|hq|campus)(?: (?:is|are|sits|sit))?(?: located)?"
     r" (?:in|near|close to|next to|by|at|on)\b" + _NPL +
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
     r"|\b(?:recruit\w*|hir(?:e|es|ed|ing)) (?:from|at|on)\b" + _NPS + r"|\bcampus recruit\w*"
     r"|\b(?:alumni|alums|grads) (?:of|from)\b" + _NPS +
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
     r"(?: [\w-]+){0,2} background (?:checks?|screening|investigation)\b"
     r"|\bbackground (?:checks?|screening|investigation) (?:is |are |will be )?required\b"
     r"|\bsubject to\b" + _NP +
     r"|\bmust (?:pass|undergo|complete|obtain|maintain|hold|possess)\b" + _NP +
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
     r"\b(?:former|retired|ex-)\s*" + _FORMER + r"(?:(?:,| and| or|, and|, or) " + _FORMER + r")*\b"),
    ("a volunteering programme",
     r"\b(?:paid )?volunteer(?:ing)? (?:time(?: off)?|days?|hours|opportunit\w*|events?|leave)\b"
     r"(?: to (?:serve|volunteer|help|support|give back|work)(?: (?:in|at|with|for)\b)?" + _NPS + r")?"
     r"|\bvolunteer(?:s|ing|ed)? (?:at|with|in)\b" + _NP +
     r"|\bvto\b|\bgiv(?:e|es|ing) back\b(?: to\b" + _NP + r")?"
     r"|\bcommunity service\b|\bdonation matching\b|\bmatching gifts?\b"
     r"|\b(?:charitable (?:giving|donations?|contributions?|match\w*)|match(?:es|ing)? (?:your |our |"
     r"employees'? |employee )?(?:charitable )?(?:donations?|gifts?|contributions?))\b"
     r"(?: (?:to|for)\b" + _NPS + r")?"
     r"|\b(?:proud )?(?:sponsors?|supporters?) of\b" + _NP +
     r"|\b(?:coach|coaches|coaching|sponsor|sponsors|sponsoring)"
     r" (?:local |our |my |their |kids'? )?(?:youth|little league"
     r"|kids|high school|club)\b(?:" + _NP + r")?"),
)
# Frames that are about hiring from the first word of their clause to the
# last: the clause is cut whole.
BOILERPLATE_CLAUSES = (
    ("its EEO statement",
     r"\bequal (?:employment )?opportunity\b|\beeo\b|\baffirmative action\b|\bwithout regard to\b"
     r"|\bprotected (?:veteran|class|characteristic|status)|\breasonable accommodations?\b"
     r"|\be-verify\b|\bfair chance (?:ordinance|act|hiring|employer|initiative|law)s?\b"
     r"|\bgenetic information\b|\bsexual orientation\b|\bgender identity\b|\bnational origin\b"
     r"|\bpay transparency\b|\barrest (?:and|or) conviction\b"
     r"|\bqualified (?:applicants|candidates) (?:will )?(?:receive|be considered|are considered"
     r"|regardless)\b|\bqualified (?:applicants|candidates) with (?:arrest|criminal|conviction)"
     r"|\b(?:does|do|will) not discriminate\b"),
    ("an invitation to apply",
     r"\b(?:encouraged|invited|welcome|welcomed) to apply\b|\bwelcome\W*$"),
)
_BOILER = tuple((what, re.compile(src, re.I)) for what, src in BOILERPLATE)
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


def boilerplate(clause: str) -> str | None:
    """What kind of boilerplate this clause holds (BOILERPLATE_CLAUSES, then
    BOILERPLATE), or None when it holds none."""
    for what, pat in _BOILER_CLAUSES + _BOILER:
        if pat.search(clause):
            return what
    return None


def buyer_text(clause: str) -> str:
    """The clause as the buyer words read it: every span of boilerplate cut
    out, a bar in its place (no buyer word reads across one), or nothing at
    all when the clause is an EEO statement or an invitation to apply."""
    if any(pat.search(clause) for _what, pat in _BOILER_CLAUSES):
        return ""
    # every match, overlapping ones too: in "pre-tax commuter benefits for
    # public transportation" one kind's "pre-tax ..." stops at "for", and its
    # "commuter benefits for ..." starts inside it
    spans = []
    for _what, pat in _BOILER:
        m = pat.search(clause)
        while m:
            if m.end() > m.start():
                spans.append(m.span())
            m = pat.search(clause, m.start() + 1)
    spans.sort()
    out, at = [], 0
    for a, b in spans:
        if b <= at:
            continue
        out += [clause[at:a]] if a > at else []
        out.append(" | ")
        at = b
    out.append(clause[at:])
    return "".join(out)


def buyers_named(text: str, patterns: dict[str, list[re.Pattern]]) -> list[str]:
    """The sectors whose buyer this text names, in schema order: read clause
    by clause, with each clause's boilerplate cut out (buyer_text). The
    clauses are joined by a bar, which no buyer word can match across."""
    t = " | ".join(x for x in (buyer_text(c) for c in clauses(text)) if x.strip(" |"))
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
