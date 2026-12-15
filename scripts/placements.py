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
on file before the ruling carry none, so the keys stay optional in the file
and validate() checks their SHAPE where present; the desk refuses a new extra
without a quote and a link (admin.act_also). The evidence never ships:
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
ALSO_KEYS = ("sector", "category", "quote", "url", "by", "on")
# The "Sells to: schools" label. Named so it cannot be read as the buyer
# verdict (`sells_to_gov`) or as a filing: it is a label and nothing else.
SCHOOLS_LABEL = "schools_label"
LABEL_KEYS = ("quote", "url", "by", "on")
# The two groups the label must never file a company under.
SCHOOL_GROUPS = ("K-12 Schools", "Higher Education")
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
    return evidence_problem(e)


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


def buyers_named(text: str, patterns: dict[str, list[re.Pattern]]) -> list[str]:
    """The sectors whose buyer this text names, in schema order."""
    t = _plain(text)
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
