#!/usr/bin/env python3
"""Local admin backend: the queues that need a person, in one place.

Everything automated here has a residue. Discovery leaves 884 companies with no
board on file and 16 boards it cannot read. The website guesser leaves 106 names
too generic to guess a domain from, plus short names where the page really does
say the word and only a person can tell a Samsung ETF from a govtech company.
The role classifier leaves 386 titles that name a rank with no function. Slug
mismatches leave an acquisition queue. None of that is a bug to be fixed; it is
the part of the work that needs judgment, and until now it lived in five
different CLI flags and three JSON files nobody opens.

The public site is deliberately static and cannot write. This is the other half:
a stdlib HTTP server bound to loopback that serves admin.html and exposes a small
JSON API over data/. Every write is validated against the same invariants
selftest.py enforces and lands atomically, so a bad edit is refused rather than
half-applied. Nothing here touches data/hiring_history/ - snapshots are the audit
trail and change only through refresh.py.

  python scripts/admin.py [--port 8787]
  then open http://127.0.0.1:8787
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import csv
import datetime as dt
import functools
import hashlib
import http.server
import io
import ipaddress
import json
import os
import pathlib
import re
import secrets
import socket
import socketserver
import sys
import tempfile
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import ats  # noqa: E402
import add_company    # noqa: E402
import discover_ats   # noqa: E402
import find_websites  # noqa: E402
import group_names    # noqa: E402
import coverage       # noqa: E402
import placements     # noqa: E402
import roles          # noqa: E402
import salary         # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

# Derived from the fetchers that exist, never hand-listed. The two drifted:
# ats.py grew paylocity and oracle fetchers while this set kept the old
# fourteen, so discovery could find a board the validator then refused. A
# type is legal exactly when something can read it, plus "unknown", which
# means nothing has looked yet.
ATS_TYPES = set(ats.FETCHERS) | {"unknown"}
# A company's main group plus at most two more (owner, 2026-12-15: "Main group
# plus 2, and up to 5 for big multi-line suites you name"). The suites, and
# their own number, are data: data/placement_suites.json (placements.cap_for).
# It was two, primary included, from 2026-09-03.
MAX_PLACEMENTS = 3
STATUSES = {"Yes", "Sales (non-AE)", "None found", "Unknown"}

# A company id is a filename in every direction it travels: assets/logos/<id>.png
# is written from it, and the site, the exporter and the logo fetcher all build
# paths out of it. So a path is a legal string but not a legal id, and the file
# is where that has to be said, because an id can enter it from intake, from a
# merge, from a ruling, or from an outside submission. All 2,108 ids on file
# already match; this refuses the ones nobody meant to allow.
#
# \Z rather than $, and the difference is the whole point of the comment above:
# $ also matches immediately before a trailing newline, so "tyler-tech\n" was a
# legal id as far as this said. Nothing reaches it with one today - every
# writer strips - but the invariant is "an id is a safe filename", and a
# trailing newline is not, so the pattern has to actually say it.
ID_OK = re.compile(r"^[a-z0-9][a-z0-9-]*\Z")

# Words that carry no identity, so two records differing only by these are the
# same company: "Miovision" and "Miovision Technologies Inc." are one vendor.
LEGAL = re.compile(r"\b(inc|llc|ltd|limited|corp|corporation|co|group|holdings|"
                   r"technologies|technology|software|systems|solutions|company)\b", re.I)


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


# "Novotx, An Accela Company" and "TouchNet, A Global Payments Company" are how
# an acquired product gets renamed on its new owner's site. Both are on the
# board twice - once under the plain name, once with the tail - and neither
# pair could reach the duplicates queue, because the tail survives LEGAL and
# makes the two names different strings. The parent's name inside the tail is
# not part of this company's identity; it is a sentence about who owns it.
ACQUIRED_BY = re.compile(
    r",?\s+(?:an?|the)\s+[A-Za-z0-9&.\'-]+(?:\s+[A-Za-z0-9&.\'-]+){0,3}"
    r"\s+(?:company|business|brand)\b.*$", re.I)


def ident(name: str) -> str:
    return norm(LEGAL.sub("", ACQUIRED_BY.sub("", name or "")))


def now() -> str:
    """The stamp every ruling carries, alongside its date.

    A date answers "how many this month" and cannot answer "what did this
    sitting change" - a sitting is not a day, and two of them share one
    often. The date stays because everything already reads it; this is the
    grain the end-of-shift receipt needs, and it can only be recorded at the
    moment of the ruling, never reconstructed afterwards.
    """
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def read(name: str, default):
    p = DATA / name
    if not p.exists():
        return default
    try:
        data = json.loads(p.read_text())
    except json.JSONDecodeError:
        return default
    # A present-but-wrong-shaped file once crashed every GET endpoint and the
    # server's own startup: submissions.json as '{}' met subs["items"]. The
    # shape contract belongs here, where every reader inherits it.
    if not isinstance(data, type(default)):
        return default
    if isinstance(default, dict):
        for k, v in default.items():
            if k not in data or not isinstance(data[k], type(v)):
                data[k] = v
    return data


def write_atomic(name: str, payload) -> None:
    """Write via a temp file in the same directory, then replace.

    A partial companies.json is worse than a stale one: the site, the exporter
    and every script read it on the next run, and a truncated write during a
    refresh would take the whole dataset out.
    """
    p = DATA / name
    fd, tmp = tempfile.mkstemp(dir=str(DATA), suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(payload, fh, indent=1)
            fh.write("\n")
        os.replace(tmp, p)
    except BaseException:
        pathlib.Path(tmp).unlink(missing_ok=True)
        raise


# --- every companies.json write keeps a before-image ---------------------
#
# The journal existed for a day before anything called it, and in that day a
# rename bug wrote a marketing tagline over a company's name with no way back.
# So the journal is not an opt-in helper any more: read_companies() remembers
# what it handed out, and save_companies() diffs against that automatically.
# An action cannot forget to record, because it never had to remember.
_LAST_COMPANIES: list | None = None


def read_companies() -> list:
    global _LAST_COMPANIES
    data = read("companies.json", [])
    _LAST_COMPANIES = json.loads(json.dumps(data))   # a copy nobody can mutate
    return data


def last_read() -> list | None:
    """companies.json as read_companies() last handed it out: the before-image
    of the write in progress (None when nothing was read)."""
    return _LAST_COMPANIES


def web_address(value) -> bool:
    """Whether a website field holds an address a visitor can follow: it starts
    http:// or https://. "www.icma.org" does not, and the board would publish
    it as a link that leads nowhere on the board's own domain."""
    return str(value or "").strip().lower().startswith(("http://", "https://"))


def without_website(before: list | None, after: list) -> str | None:
    """The refusal for a write that would leave an in-scope company with no
    website it did not already lack, or None.

    THE WEBSITE RULE WAS THE OWNER'S WORDS AND NOBODY'S CODE ("nothing
    publishes without a confirmed website", 2026-10-04). The 15 records that
    broke it were cleaned by hand on 10-20 and nothing refused the next one:
    validate() never asked for a website, and three doors that add a company
    (a research candidate, an agent's card, an approved submission) wrote
    whatever website they were handed, None included. On 2026-12-24 the only
    four records with no website are out of scope; this keeps it so.

    WHAT IT DOES NOT DECIDE: a company whose website is on file and dead, or
    hidden by the link check, is untouched here (that is the owner's open
    question). It refuses only the write that would put a record on the
    board with the field empty: a NEW in-scope record with none, or an
    in-scope record whose website the write blanks. A record that already
    lacked one before the write is left alone, so an unrelated save is never
    held hostage by it.

    A WEBSITE IS A WEB ADDRESS (web_address), THE SAME QUESTION THE SELFTEST
    ASKS OF THE FILE. The gate asked only "is it empty" while the selftest's
    scan of companies.json asked "does it start http(s)://", so a write the
    gate passed could fail the Self-test step that opens every workflow: 10
    of the 695 suppliers stage_suppliers would land on 2026-12-24 carry a
    website with no scheme ("www.wealthspire.com", "www.icma.org"). Both now
    ask web_address; such a website is refused by name, with what to type."""
    def bare(c) -> bool:
        return isinstance(c, dict) and not c.get("out_of_scope") and not web_address(c.get("website"))
    was = {c.get("id"): c for c in (before or []) if isinstance(c, dict)}
    for c in after:
        if not bare(c):
            continue
        old = was.get(c.get("id"))
        if old is not None and bare(old):
            continue
        who = c.get("name") or c.get("id") or "?"
        site = str(c.get("website") or "").strip()
        if site:
            return (f"{who}: its website is given as {site!r}, which is not a web address - the board "
                    f"would publish a link that leads nowhere. Save it with https:// in front "
                    f"(nothing publishes without a confirmed website: owner, 2026-10-04)")
        if old is None:
            return (f"{who}: a new company needs a website - nothing publishes without a "
                    f"confirmed website (owner, 2026-10-04). Add its own website, or do not "
                    f"add it")
        return (f"{who}: this would leave a company on the board with no website - nothing "
                f"publishes without a confirmed website (owner, 2026-10-04). Save its right "
                f"website, or rule it out of scope in the same step")
    return None


def save_companies(companies: list, action: str, why: str = "",
                   by: str = "owner", force: bool = False,
                   extra: dict | None = None) -> str | None:
    """Journal, then write. Returns a refusal message, or None on success.

    PASS `by`. It defaults to "owner" because most writes are his, and that
    default is a trap for every write that is not: eight actions here called
    this with the action name alone, so an agent's patch, an extension's
    capture and a script's identity ruling were all recorded as rulings the
    owner made. That is not a cosmetic mislabel - the journal is what
    admin_undo reads, what re-attribution works from, and what will one day
    say which labels a classifier can trust. The 86 agent writes in
    companies.json had to be re-attributed by hand for exactly this reason,
    and re-attribution is a thing somebody has to remember to do.
    """
    import journal
    # A SAVE THAT NEVER READ HAS NOTHING TO DIFF AGAINST, and the old fallback
    # made that failure silent in the worst possible way: `before = companies`
    # is the AFTER state, so journal.record() sees no change, writes an entry
    # with an empty diff, and admin_undo.py later restores nothing while
    # reporting success. The write still lands. You would only find out by
    # trying to undo something and watching it not come back.
    #
    # Every caller today reads first. This is here for the seven pipeline
    # scripts that still write companies.json directly and will be converted:
    # the conversion must not be able to half-happen.
    if _LAST_COMPANIES is None:
        return ("refused: save_companies() was called without reading first, so "
                "there is no before-state to journal. Call admin.read_companies() "
                "and modify what it returns.")
    before = _LAST_COMPANIES
    # THE ONE DOOR EVERY ADDER USES. Three of the five scripts that append a
    # company never call validate() at all, so the website rule is asked
    # here, of the before-image only this function is sure to hold.
    bare = without_website(before, companies)
    if bare:
        return "refused: " + bare
    _eid, refusal = journal.record("companies.json", before, companies,
                                   action, by, why, force, extra)
    if refusal:
        return refusal
    write_atomic("companies.json", companies)
    return None


def save_decisions(name: str, after, action: str, why: str = "",
                   by: str = "owner", force: bool = False,
                   extra: dict | None = None) -> str | None:
    """Journal a decision-file write, then write. Refusal message, or None.

    THE RULE ONLY EVER COVERED companies.json. journal.py motivates itself
    with "one click on 'All out' writes a ruling for 108 companies and all 108
    pass every check we have" - and that click wrote vendor_scope_decisions
    .json through write_atomic with no journal entry at all. So the exact
    scenario the journal exists for was the one it did not cover: no
    before-image, nothing for --undo, and --reopen with nothing to reopen,
    which matters most here because a scope ruling is never re-asked.

    It also brings BLAST and the runaway guard to these files for the first
    time. A bulk ruling over 25 records now has to be confirmed.

    The before-state is re-read from disk rather than passed in, because every
    caller mutates the dict it read. The write has not happened yet, so disk
    still holds the before-state. journal.snapshot already handles the dict
    shape - "the decision files are already dicts" is its own comment - so
    nothing about the journal needed changing to cover them.
    """
    import journal
    # THE BEFORE-STATE IS READ AS THE SAME SHAPE AS THE AFTER. read() returns
    # its default when the file's type differs from the default's, so a list
    # file (suppliers.json, 7,919 records) read with {} came back EMPTY, and
    # every write looked like 7,919 additions - BLAST refused them all, and
    # forcing it would have journalled the whole file as new.
    before = read(name, [] if isinstance(after, list) else {})
    _eid, refusal = journal.record(name, before, after, action, by, why, force, extra)
    if refusal:
        return refusal
    write_atomic(name, after)
    return None


def validate(companies: list, before: list | None = None) -> str | None:
    """The invariants selftest.py enforces, checked before a write lands.

    Returning the first failure rather than raising keeps the browser's error
    readable, and refusing the whole write keeps the file consistent.

    `before` is the file as it was read (last_read()): given it, a write that
    would leave an in-scope company with no website is refused here, in the
    words save_companies() would use (without_website).
    """
    if before is not None:
        bare = without_website(before, companies)
        if bare:
            return bare
    schema = read("schema.json", {"sectors": []})
    cats = {s["name"]: set(s["categories"]) for s in schema["sectors"]}
    # OLD NAMES ARE ALIASES, NEVER LIVE VALUES (scripts/group_names.py). A
    # broken `renamed` map - a chain, a cycle, a target that is not in the
    # schema, an old name still live - refuses every write, as a schema that
    # cannot be read would: the links and alerts it serves go wrong silently.
    bad = group_names.problems(schema)
    if bad:
        return f"schema.json: {bad[0]}"
    renamed = group_names.renamed_of(schema)
    seen = set()
    this_year = dt.date.today().year
    suites = placements.suites(read)
    legacy = placements.legacy_also(read(placements.LEGACY_ALSO_FILE, {}), renamed)
    for c in companies:
        who = c.get("name", "?")
        # AN INTEGER OR NOTHING. Two appliers once wrote str(year); validate()
        # let it through and the next selftest failed on a file every write
        # had approved. The invariant lives here now, where the write is.
        y = c.get("year_founded")
        if y is not None and not (isinstance(y, int) and not isinstance(y, bool)
                                  and 1800 <= y <= this_year):
            return (f"{who}: year_founded must be a whole year between 1800 and "
                    f"{this_year}, or null - got {y!r}")
        # A TAG IS DERIVED, NEVER STORED. `tags` on a company record would be
        # a second copy of vendor_type and the buyer verdict, kept in step by
        # hand - "two databases with a sync produce drift, and drift makes
        # every downstream number a lie". build_board derives them per build
        # through scripts/tags.py, so there is one writer per fact. To change
        # a tag, change the fact underneath it.
        if "tags" in c:
            return (f"{who}: `tags` is derived at build time by scripts/tags.py "
                    f"and must not be stored on a record. Change vendor_type or "
                    f"the buyer verdict instead - that is the fact the tag "
                    f"reads")
        for f in ("id", "name", "sector", "category", "ats", "hiring"):
            if c.get(f) in (None, ""):
                return f"{who}: missing {f}"
        if not isinstance(c["id"], str) or not ID_OK.match(c["id"]):
            return f"{who}: id {c['id']!r} is not a slug"
        if c["id"] in seen:
            return f"duplicate id {c['id']}"
        seen.add(c["id"])
        now = group_names.is_old(c["sector"], c["category"], renamed)
        if now is not None:
            return (f"{who}: {c['sector']} / {c['category']} is an old name - it was "
                    f"renamed to {now} (schema.json `renamed`). File it under the "
                    f"new name" + (", choosing one of its categories" if
                                   group_names.split(now)[1] is None else ""))
        if c["sector"] not in cats:
            return f"{who}: unknown sector {c['sector']}"
        if c["category"] not in cats[c["sector"]]:
            return f"{who}: category {c['category']} is not in {c['sector']}"
        # A vendor can genuinely belong in several places: Tyler sells court
        # case management, municipal ERP and public-safety records, and
        # filing it under one of those hides it from people looking for the
        # other two. sector/category stay the PRIMARY home - the xlsx puts
        # each company on exactly one tab, and a canonical answer to "where
        # does this live" is worth keeping - and `also` carries the rest.
        filed = {(c["sector"], c["category"])}
        if c.get("also") is not None and not isinstance(c.get("also"), list):
            return f"{who}: also must be a list of extra groups"
        for extra in c.get("also") or []:
            # THE EVIDENCE'S SHAPE, where it is present (placements.also_problem):
            # a new extra carries {quote, url, by, on}; the 167 filed before the
            # 2026-12-15 ruling carry none and stay valid.
            bad = placements.also_problem(extra)
            if bad:
                return f"{who}: also: {bad}"
            s2, c2 = extra.get("sector"), extra.get("category")
            now = group_names.is_old(s2, c2, renamed)
            if now is not None:
                return (f"{who}: also names {s2} / {c2}, an old name - it was renamed "
                        f"to {now} (schema.json `renamed`)")
            if s2 not in cats:
                return f"{who}: also names unknown sector {s2}"
            if c2 not in cats[s2]:
                return f"{who}: also: {c2} is not a category of {s2}"
            if (s2, c2) in filed:
                return f"{who}: filed twice under {s2} / {c2}"
            # ITS EVIDENCE, whoever wrote it: a quote and a url, unless it was
            # filed before the ruling or was the company's main group
            bad = placements.unquoted_problem(c["id"], extra, legacy)
            if bad:
                return f"{who}: {bad}"
            filed.add((s2, c2))
        # A FEW SHELVES, NOT A CATALOGUE. A vendor really can sell into more
        # than one department and filing it under one hides it from the
        # others - that is why `also` exists. But a company on every shelf
        # is on none of them: the value of a placement is that somebody
        # browsing that category expected to find them there, and a record
        # that answers every filter tells a reader nothing about who it is
        # for. The owner's ruling (2026-12-15) is the main group plus two,
        # and five in all for the suites he named (placement_suites.json).
        cap = placements.cap_for(c["id"], suites, MAX_PLACEMENTS)
        if len(filed) > cap:
            shelves = ", ".join(f"{s} / {k}" for s, k in sorted(filed))
            return (f"{who}: filed on {len(filed)} shelves ({shelves}); "
                    f"a company may sit on {cap}, its main group and "
                    f"{cap - 1} more. Drop one before adding another")
        # "SELLS TO: SCHOOLS" IS A LABEL, NOT A FILING (owner, 2026-12-15: "keep
        # the school groups for school products"). It is checked for its
        # evidence and never counted above.
        if placements.SCHOOLS_LABEL in c and c[placements.SCHOOLS_LABEL] is not None:
            bad = placements.schools_label_problem(c[placements.SCHOOLS_LABEL])
            if bad:
                return f"{who}: {bad}"
            # A LABEL OR A SCHOOL FILING, NEVER BOTH (review, 2026-12-15): the
            # label is for a company the school groups do not hold. Filed under
            # one, main or extra, it is in that group's list already, and the
            # label beside it reads as a second, weaker claim about the same buyer
            school = sorted({s for s, _k in filed if s in placements.SCHOOL_GROUPS})
            if school:
                return (f"{who}: carries a 'Sells to: schools' label and is filed under "
                        f"{school[0]}. The label is for a company the school groups do "
                        f"not hold (owner: \"keep the school groups for school "
                        f"products\"): drop the label, or the {school[0]} filing")
        if (c.get("ats") or {}).get("type") not in ATS_TYPES:
            return f"{who}: bad ats type {(c.get('ats') or {}).get('type')}"
        if (c.get("hiring") or {}).get("status") not in STATUSES:
            return f"{who}: bad hiring status"
    return None


def dismissed() -> dict:
    return read("admin_dismissed.json", {})


def dismissal_records():
    """(queue, key, record) for every dismissal, whichever shape wrote it.

    Two shapes have written admin_dismissed.json: dismiss() nests
    {queue: {key: rec}}, and act_place's keep-branch wrote flat
    "miscategorized:<id>" keys at the top level. Every metric consumer read
    ONLY the flat shape - so every judgment recorded through the generic
    dismiss buttons left its queue but never counted as a ruling: absent from
    rulings_by_queue, absent from the day and sitting counters, and its typed
    why invisible to the why-coverage meter, directly contradicting dismiss()'s
    own comment that the meter counts any non-empty why. Care was being taken
    and reported as not taken.

    This is the one reader. A top-level key with a colon is flat legacy; one
    without is a queue holding nested records. All writers now nest.
    """
    for key, rec in read("admin_dismissed.json", {}).items():
        if not isinstance(rec, dict):
            continue
        if ":" in key:
            q, k = key.split(":", 1)
            yield q, k, rec
        else:
            for k, r in rec.items():
                if isinstance(r, dict):
                    yield key, k, r


def dismiss(queue: str, key: str, why: str, by: str = "owner",
            saw: dict | None = None) -> str | None:
    # `why` is null when nobody typed one, never a stand-in. The why-coverage
    # meter counts any non-empty why as a reason, so a placeholder here - the
    # page used to send the literal "dismissed in admin" - reports care that
    # nobody took, which is the one thing that meter exists to make visible.
    d = dismissed()
    rec = {"on": dt.date.today().isoformat(), "at": now(),
           "by": (by or "owner").strip(),
           "why": (why or "").strip() or None}
    if saw is not None:
        rec["saw"] = saw
    d.setdefault(queue, {})[key] = rec
    # Journalled like every other ruling. A dismissal removes a row from a
    # queue and is never re-asked, which is the same permanence a scope
    # ruling has, so it earns the same before-image and the same undo.
    return save_decisions("admin_dismissed.json", d, "dismiss", why=why, by=by)


def is_dismissed(queue: str, key: str) -> bool:
    return key in dismissed().get(queue, {})


# ---------------------------------------------------------------- queues

def q_duplicates(companies, board) -> list:
    """Records that are probably one company.

    Grouped by a normalised name, PLUS a signal that catches what a name
    cannot: two records whose logo file is byte-identical and was fetched from
    one of their own domains. That is not a coincidence to be explained away -
    it means one of these sites served the other's brand asset.

    It found 25 pairs no name test could reach, because the names really are
    different strings: policeapp / policeapp-com, sagitec / sagitec-solutions,
    zoll-medical / zoll-data-systems, revize / revize-government-websites.
    Every one of them is a company counted twice in a total this project
    quotes at strangers.

    Some of them will turn out to be a parent and its division rather than a
    duplicate - infor / infor-public-sector, xylem / xylem-vue - which is
    exactly why they arrive here as a question instead of a merge.
    """
    g = collections.defaultdict(list)
    for c in companies:
        k = ident(c["name"])
        if k:
            g[k].append(c)
    by_id = {c["id"]: c for c in companies}

    # THE SAME WEBSITE. Two records pointing at one domain are one company
    # under two spellings, or a parent and a division - either way somebody
    # has to say which, and neither the name test nor the logo test finds
    # them all. 39 domains on file are shared: revize / revize-government-
    # websites, eagleview / eagleview-technologies, aurigo-software /
    # aurigo-software-technologies-inc. Free to compute and independent of
    # both other signals, which is what makes it worth having.
    dom = collections.defaultdict(list)
    for c in companies:
        w = (c.get("website") or "").strip()
        if not w:
            continue
        d = re.sub(r"^https?://(www\.)?", "", w).rstrip("/").split("/")[0].lower()
        # a shared HOST is only a duplicate signal when it is the company's own
        # site; two firms on one platform are not one firm
        if d and d not in ("sites.google.com", "wixsite.com", "squarespace.com",
                           "godaddysites.com", "linkedin.com", "facebook.com"):
            dom[d].append(c)
    for d, v in dom.items():
        if len(v) < 2:
            continue
        key = "site:" + d
        if not any(ident(m["name"]) and len(g.get(ident(m["name"]), [])) > 1
                   for m in v):
            g[key] = v

    try:
        import acquisitions
        for cid, f in acquisitions._logo_families().items():
            if not f.get("same_company"):
                continue          # a real acquisition, not a duplicate record
            pair = sorted({cid, f["parent"]})
            key = "logo:" + "+".join(pair)
            members = [by_id[i] for i in pair if i in by_id]
            if len(members) == 2 and not any(
                    ident(m["name"]) and len(g.get(ident(m["name"]), [])) > 1
                    for m in members):
                g[key] = members
    except Exception:
        pass          # a signal that fails must not take the queue with it
    out = []
    posts = collections.Counter(p["company_id"] for p in board.get("postings", []))
    for k, v in g.items():
        if len(v) < 2 or is_dismissed("duplicates", k):
            continue
        out.append({"key": k, "members": [{
            "id": c["id"], "name": c["name"], "sector": c["sector"],
            "category": c["category"], "website": c.get("website"),
            "ats": (c.get("ats") or {}).get("type"),
            "postings": posts.get(c["id"], 0),
            "description": c.get("description")} for c in v]})
    # the pair most likely to be a real duplicate is the one where only one side
    # carries data, because merging it loses nothing
    out.sort(key=lambda r: -sum(1 for m in r["members"] if not m["website"]))
    return out


def _unblocks(name: str, companies, board) -> int | None:
    """Decisions in OTHER queues that resolving this one could make moot.

    Only the duplicates queue has this property today: every other queue asks
    about a record on its own terms, but a duplicate pair asks whether one of
    the two records should stop existing, and everything queued against the
    loser is then work nobody needed to do.

    Returns None rather than 0 for queues where the question does not apply,
    so the page can say nothing rather than say "unblocks 0", which reads as
    a claim that this queue holds nothing up.
    """
    if name != "duplicates":
        return None
    try:
        dup = {m["id"] for r in q_duplicates(companies, board)
               for m in r.get("members", [])}
        if not dup:
            return 0
        n = 0
        for other, fn in QUEUES.items():
            if other == "duplicates":
                continue
            try:
                rows = fn(companies, board)
            except Exception:
                continue
            n += sum(1 for r in rows
                     if isinstance(r, dict) and r.get("id") in dup)
        return n
    except Exception:
        return None          # a nicety must never take the queue with it


def q_websites(companies, board) -> list:
    """Companies with no website on file, and which of them are unanswerable here.

    Eleven of the fifty in this queue are one half of a duplicate pair whose
    OTHER half already carries the website: Avolve and Avolve Software, Novotx
    and "Novotx, An Accela Company", Oracle and Oracle Corporation. Researching
    a website for those is work with no possible right answer - the answer is a
    merge, and it lives in a different queue. Left unmarked, this queue quietly
    spends the owner's attention on eleven questions that cannot be settled by
    answering them.

    So the twin is named on the row. Nothing is hidden: a pair can turn out to
    be a parent and its division rather than one company, in which case the
    website question is real again, and that call is not this function's to
    make.
    """
    by_ident = {}
    for c in companies:
        k = ident(c["name"])
        if k:
            by_ident.setdefault(k, []).append(c)

    # A RESEARCHED SUGGESTION, shown on the card. proposed_websites.json held
    # a page-quoted answer for seven of these fifteen and the card never
    # showed it: the owner would have researched them again by hand. Only an
    # answer with an address is offered, and only as a suggestion - the card's
    # own Check and Save still decide.
    # An answer WITHOUT an address is a finding, and it is shown too: "closed
    # in 2019, the old domain is a casino now" or "renamed, already on the
    # board as Civix" is the answer to this row, and it is not a website.
    proposed, finding = {}, {}
    for p in read("proposed_websites.json", []) or []:
        if not isinstance(p, dict) or not p.get("id"):
            continue
        if p.get("website"):
            proposed[p["id"]] = {"website": p["website"], "confidence": p.get("confidence"),
                                 "quote": (p.get("quote") or "")[:240] or None}
        elif p.get("why"):
            finding[p["id"]] = p["why"][:600]
    out = []
    for c in companies:
        if c.get("website") or is_dismissed("websites", c["id"]):
            continue
        twins = [o for o in by_ident.get(ident(c["name"]), [])
                 if o["id"] != c["id"]]
        # only worth flagging when the twin HAS what this row is missing
        has_site = [o for o in twins if (o.get("website") or "").strip()]
        out.append({"id": c["id"], "name": c["name"], "sector": c["sector"],
                    "category": c["category"], "description": c.get("description"),
                    "also_known_as": c.get("also_known_as") or [],
                    "events": _events(c.get("description")),
                    "same_name_as": [{"id": o["id"], "name": o["name"],
                                      "website": o.get("website")}
                                     for o in (has_site or twins)] or None,
                    "proposed": proposed.get(c["id"]),
                    "finding": None if c["id"] in proposed else finding.get(c["id"]),
                    # NOT build_board.TIER (known divergence): TIER-None sectors are 2 here
                    "tier": 1 if c["sector"] in ("General Gov", "Public Works", "Parks & Rec")
                            else 2})
    return out


# "blocked at" is a PREFIX, not the full literal. discover_ats writes two
# shapes: "blocked at the door (HTTP 403)" for a homepage refusal and
# "blocked at /careers (HTTP 403)" for a refusal mid-crawl. Matching only the
# first filed twenty mid-crawl 403s as "probed, nothing found" - a refusal
# reported as evidence of absence, which is the one mistake this project's
# founding rule exists to prevent. The record's own retry_soon flag is the
# ground truth (discover_ats sets it exactly when the fetch was refused) and
# _probe honours it first.
BLOCKED_MARKERS = ("blocked at", "could not fetch", "gave up after")


def _events(description: str) -> list:
    """The conferences a company exhibited at, from its description note.

    For a company with no findable board this is often the most useful fact
    on the row: it says where a person has stood within arm's reach of them,
    and it is how the owner will actually work the list - by floor, with the
    capture extension, not alphabetically.
    """
    m = re.search(r"exhibited at ([^;.\n]+)", description or "")
    return [t.strip() for t in m.group(1).split(",")] if m else []


def _probe(cid: str, log: dict | None = None) -> dict:
    """What discovery last found for this company.

    `log` LETS A SWEEP READ THE FILE ONCE. This opened and parsed the whole
    205 KB discovery_log.json on every call, and _board_rows calls it once per
    company: 2,054 parses of one file to build one worklist, 659 ms of the
    631 ms that a person waits for when the admin draws its queues. Measured
    inside a full selftest run it was 3,668 calls costing 2,892 ms, the single
    largest cost in the suite.

    The default keeps the fresh read for every other caller, so nothing is
    cached across a request and a concurrent write is still picked up next
    time. Within one sweep it is if anything a strengthening: 2,054 companies
    now read one coherent snapshot instead of a read that could tear mid-sweep
    if a probe action wrote the log. This is also established house style for
    this exact file - build_board.py already holds it as _DISCOVERY_LOG.
    """
    log = read("discovery_log.json", {}) if log is None else log
    e = log.get(cid)
    if not e:
        return {"state": "unprobed", "note": None, "on": None}
    note = e.get("note") or ""
    state = ("blocked" if e.get("retry_soon")
             or any(mk in note for mk in BLOCKED_MARKERS)
             else "none-found")
    # HOW MANY RUNS IN A ROW IT HAS FAILED (discover_ats.log_entry): what the
    # Blocked boards tab sorts by, and why the sweep stopped asking weekly
    try:
        streak = int(e.get("failed_runs") or 0)
    except (TypeError, ValueError):
        streak = 0
    # an entry from before the count was kept, itself a failure, is one
    if not streak and discover_ats.failed(e):
        streak = 1
    return {"state": state, "note": note, "on": e.get("on"),
            "streak": streak, "since": e.get("failing_since")}


# A company somebody just worked by hand should not be back at the top of the
# list to work by hand. manual.json already records who was checked and when;
# nothing read it, so the capture worklist re-offered every company the moment
# after it was captured, which is how a list stops feeling worth working.
#
# FOURTEEN DAYS, and the number is shared: manual.py::STALE_DAYS has meant
# exactly this since the worklist was written - a hand check is good for a
# month and then the jobs have moved on. Reused rather than re-decided, so
# there is one answer to "how long is a check good for" instead of two.
#
# NOT PERMANENT, deliberately. A company that disappears the moment it is
# touched is a company nobody ever revisits, and postings change. This hides
# it for a month; it comes back on its own.
# A BOARD WE FOUND BUT STILL CANNOT READ IS THE ONE THAT GOES STALE FASTEST.
# The capture is a snapshot a person took; the fetcher still cannot enumerate
# that page, so nothing refreshes it in between. A month of drift on a board
# somebody is actively hiring from is a month of postings the site does not
# have and roles that have closed. Twice a month, not once.
CAPTURE_FRESH_DAYS = 14

# A CONFIRMED ABSENCE IS A FINDING, NOT A GAP. Somebody read the site and
# there is no public board - they hire on LinkedIn or by email, which is true
# of most of this queue. That answer does not rot in thirty days, and asking
# again every month is asking a person to keep proving the same negative.
# It is not permanent either: companies raise money and start hiring, get
# acquired and move, and `_reopened_by_news` below brings those back the
# moment their own site says something happened.
# QUARTERLY, matching the discovery sweep. A confirmed absence is a finding
# and does not rot in a month - but it is not permanent either, because the
# question is not "do they have a board" so much as "have they added one, or
# taken the old one down". Three months is the owner's call and it lines up
# with discover_ats's own retry window, so the automated probe and the human
# queue ask at roughly the same rhythm rather than drifting apart.
NO_BOARD_FRESH_DAYS = 90


# Headlines that mean "look at this company again". A funding round or a new
# owner is the single most likely reason a company that had no public board
# last year has one now: they hire, or they move onto the parent's system.
_REOPEN = re.compile(
    r"\b(raises?|raised|series\s+[a-e]\b|funding|investment|acquir\w+|"
    r"acquisition|merger|merges?|is\s+now\s+part\s+of|joins\s+forces)\b", re.I)


def _reopened_by_news(man: dict | None = None, news: dict | None = None) -> set:
    """Companies whose own site announced something AFTER we last looked.

    A check is good for a year when it found no board (above), and that
    would be too long on its own: the whole reason a boardless company grows
    a board is that something happened to it. This is the something. The
    news is already on file for 1,316 companies, dated, so "they raised in
    March and we last looked in January" is a question the data can ask
    without anybody remembering to.

    Only items dated AFTER the check count. An acquisition from 2019 is not
    a reason to re-read a page somebody read last week.
    """
    if man is None:
        man = read("manual.json", {})
    if news is None:
        news = read("news.json", {})
    out = set()
    for cid, chk in (man.get("checks") or {}).items():
        if not isinstance(chk, dict) or not chk.get("checked_on"):
            continue
        rec = news.get(cid) or {}
        for item in (rec.get("items") or []):
            when, head = item.get("date"), item.get("headline") or ""
            if not when or str(when) <= str(chk["checked_on"]):
                continue
            if item.get("kind") == "funding" or _REOPEN.search(head):
                out.add(cid)
                break
    return out


def _checked_recently(man: dict | None = None, today=None,
                      news: dict | None = None) -> set:
    """Companies a person looked at by hand inside the window.

    Three states, and they are not two. `true` is a board found; `false` is a
    person confirming there is no public board, which is a FINDING and holds
    for a year; `null` is the shape written when somebody landed on the WRONG
    PAGE - airitcareers.co.uk is a British MSP and not Air-Transport IT
    Services of Orlando - and leaves the company genuinely unchecked.

    ABSENT READ AS BOTH ANSWERS A LINE APART. `chk.get("found", True)`
    defaulted a missing key to True; a later line read the same missing key
    as falsy and gave it the long window. One read of the field now, and the
    default stays True because it is CORRECT for every record that has one:
    act_capture refused empty captures until today, so a check on file could
    only have been written when rows came off a page.
    """
    if man is None:
        try:
            man = json.loads((DATA / "manual.json").read_text())
        except Exception:                               # noqa: BLE001
            return set()
    today = today or dt.date.today()
    reopen = _reopened_by_news(man, news)
    out = set()
    for cid, chk in (man.get("checks") or {}).items():
        if cid in reopen:
            continue                      # their own site says something changed
        if not isinstance(chk, dict):
            continue
        # ABSENT MEANS FOUND, AND THAT IS NOT A GUESS. Until today
        # act_capture REFUSED an empty capture, so a check could only ever be
        # written when rows came off a page - every one of the 23 legacy
        # records is a successful find that simply predates the field.
        # Explicit null is the different thing: the shape written when
        # somebody landed on the wrong page, which leaves the company
        # genuinely unchecked.
        found = chk.get("found", True)
        if found is None:
            continue
        on = chk.get("checked_on")
        try:
            age = (today - dt.date.fromisoformat(str(on))).days
        except Exception:                               # noqa: BLE001
            continue
        # HOW LONG A CHECK IS GOOD FOR DEPENDS ON WHAT IT FOUND.
        #
        # One window for every outcome makes a finished answer look exactly
        # like an unfinished one. "I read their site and they have no public
        # board, they hire on LinkedIn" is a FINDING - re-asking it every
        # thirty days is asking somebody to keep proving a negative. A board
        # that was found is off this queue anyway, and it is the postings
        # behind it that go stale, which is what the thirty days is really
        # measuring.
        window = CAPTURE_FRESH_DAYS if found else NO_BOARD_FRESH_DAYS
        if 0 <= age < window:
            out.add(cid)
    return out


# What refresh writes into hiring.note when an html fetch was turned away
# rather than answered. These belong in Blocked boards - a retry pile - not
# in front of a person: a 403 is not evidence about the page, and a person
# opening it gets the same door. A 404 is NOT here on purpose: the address
# on file is wrong, and fixing it is exactly the job the worklist offers.
HTML_TURNED_AWAY = re.compile(
    r"^(HTTP (403|429|5\d\d)\b|network error|fetcher crashed|gave up)", re.I)


def _page_read_nothing(c: dict) -> bool:
    """An html board on file whose last scan produced no verdict at all.

    "None found" is a verdict - the page read as an empty board. "Sales
    (non-AE)" and "Yes" are verdicts. "Unknown" is refresh saying it could
    not tell, which for a page scan means no titles came back.
    """
    if (c.get("ats") or {}).get("type") != "html":
        return False
    h = c.get("hiring") or {}
    return h.get("status") == "Unknown" and not h.get("roles")


def _page_was_read(org: dict | None) -> bool:
    """The page reader (scripts/page_reader.py) read this company's careers
    page: it lists roles, or says in words that none are listed (board.json's
    organization `page_read`, coverage.PAGE_READ_KINDS).

    THAT PAGE IS READ, WHATEVER refresh.py SAID OF IT. refresh.py runs before
    the build and knows nothing of the reader, so the company it read keeps
    hiring.status "Unknown" with "page scan found no listings" - the very
    state _page_read_nothing calls a page that reads nothing. Asked only of
    that, the Boards queue listed 177 of 240 page-read companies as "careers
    page reads nothing" while their roles were on the board (blind review,
    2026-12-08), and asked the owner to find a board for each. coverage.py
    has called them "page read", not the worklist, since 2026-11-29; the desk
    says the same."""
    return ((org or {}).get("page_read") or {}).get("kind") in coverage.PAGE_READ_KINDS


def _html_probe(c: dict, pr: dict) -> dict:
    """The blocked/worklist split for a page-only board, read off refresh.

    Discovery's log is about finding a board where none is on file; for a
    company that HAS an address, the last fetch of that address is the
    evidence, and its note says which pile the row belongs in.
    """
    h = c.get("hiring") or {}
    note = (h.get("note") or "").strip()
    if HTML_TURNED_AWAY.match(note):
        return {"state": "blocked", "note": note, "on": h.get("checked")}
    return {"state": pr.get("state"), "note": note or pr.get("note"),
            "on": h.get("checked") or pr.get("on")}


def _board_rows(companies, board):
    orgs = {o["id"]: o for o in board.get("organizations", [])}
    done = _checked_recently()
    # ONE READ FOR THE WHOLE SWEEP. _probe used to open and parse the 205 KB
    # discovery log once per company; over 2,054 companies that was 659 ms of
    # the time a person waits for the admin to draw its queues.
    probe_log = read("discovery_log.json", {})
    for c in companies:
        if c["id"] in done:
            continue
        o = orgs.get(c["id"], {})
        kind = (c.get("ats") or {}).get("type")
        no_board = kind in (None, "unknown")
        # A CAREERS PAGE ON FILE THAT READS NOTHING IS THIS QUEUE'S JOB TOO.
        # refresh.py's verdict on an html board is `hiring.status`, and
        # "Unknown" with "page scan found no listings" means we asked the
        # page and it gave us no titles. build_board records that as
        # `enumerable: False`, never as `unreadable` - that flag drives five
        # public "we could not read them" messages and a page-only board is
        # not that - so the `unreadable` clause below never fired for one.
        # The 521 companies CLAUDE.md calls the single biggest hole on the
        # board sat in no queue at all: nowhere to open one, paste the board
        # it links to, or record where they post. 33 of Parks & Rec's 142
        # were in that state on 2026-09-26 while the page sweep named the
        # gap on every one of their pages.
        # (a page the page reader read is read, whatever refresh said: _page_was_read)
        page_read_nothing = _page_read_nothing(c) and not _page_was_read(o)
        if not (no_board or o.get("unreadable") or page_read_nothing):
            continue
        if is_dismissed("boards", c["id"]):
            continue
        # A company with a scan lead belongs in Warm leads, not here. Checked
        # when this was written: the two sets are already disjoint, because a
        # scan lead has an html careers page on file and this queue wants
        # companies with no board at all. This is the guard for the day that
        # stops being true, not a fix for an overlap that existed.
        if o.get("scan_lead"):
            continue
        pr = _probe(c["id"], probe_log)
        if page_read_nothing:
            pr = _html_probe(c, pr)
        yield {"id": c["id"], "name": c["name"], "sector": c["sector"],
               "website": c.get("website"), "ats": kind,
               "why": ("board unreadable" if o.get("unreadable")
                       else "careers page reads nothing" if page_read_nothing
                       else "no board on file"),
               # what refresh said about the page, so the row says WHY a
               # person is being asked rather than just that they are
               "note": c.get("ats_note") or (pr["note"] if page_read_nothing
                                              else None),
               "events": _events(c.get("description")),
               "probe": pr["state"], "probe_note": pr["note"],
               "probed_on": pr["on"],
               "streak": pr.get("streak") or 0, "failing_since": pr.get("since"),
               "tier": o.get("tier") or 3}


def q_boards(companies, board) -> list:
    """Nothing a fetcher can read: the capture-extension worklist.

    Two kinds of row, one job. Companies whose sites were probed and yielded
    no ATS and no careers page - most genuinely have no public board, they
    hire on LinkedIn or by email. And companies with a careers page ON FILE
    that answers and gives no titles: widgets in iframes, session-gated
    boards, lists drawn by JavaScript that a render did not recover either.
    The row says which. For both the fix is a person: open the page, paste
    the board it links to, capture what it shows, or record where they
    actually post. Blocked companies live in their own queue; mixing them
    in here made this list look endless and taught nobody to open it. Work
    it one sector at a time (`?sector=`), which is how it was always meant
    to be worked.

    NO ROW FOR A SITE THAT REFUSED THE CRAWLER (2026-12-25, the owner's
    "comply with cloudflare"). This is the list a person's browser works,
    with the capture extension, and a refused target is not asked again by
    any door: a capture by hand of a site that turned the crawler away is
    that site asked again. So a row is held back where desk_refusal names a
    reason for the company or for any address its row and record name
    (_DeskRefusals.of_row): its board refused the last GitHub run, it is in
    Blocked boards, an address is on a host the board's records hold
    refused (refusal_records.board_refusals) or this process does
    (ats.refused_host), or its board is on a platform the desk refuses
    (Workday while the Mac's read is paused, Rippling, Gusto). Measured on
    the 2026-12-25 data: 7 Gusto boards answering HTTP 403 were on this
    list, each one a page the extension would have opened.
    """
    rows = list(_board_rows(companies, board))
    held = _DeskRefusals(companies, board, rows=rows)
    out = [r for r in rows if r["probe"] != "blocked" and r["website"] and not held.of_row(r)]
    # by conference first: this list is worked by floor, with the extension,
    # not alphabetically. Companies seen at more floors sort earlier because
    # the owner is likelier to be within reach of them again.
    out.sort(key=lambda r: (r["tier"], -len(r["events"]),
                            r["events"][0] if r["events"] else "~", r["name"]))
    return out


def q_blocked(companies, board) -> list:
    """Blocked or unreachable when probed: a read-only list, not a worklist.

    A 403 or a timeout is not evidence of anything except that the fetcher
    was turned away. These re-probe themselves after seven days (45 once a
    company has failed four runs in a row; those sort first and say so). The
    desk's "Retry now" button is gone (owner, 2026-12-25: "comply with
    cloudflare"): a site that turned the crawler away is not asked again from
    the owner's machine, only by discovery's own schedule (act_retry_board).

    NOR OPENED IN A PERSON'S BROWSER (2026-12-26, "comply with cloudflare"):
    each row says why the desk holds its site (`refused`, desk_refusal's
    reason for the row, _DeskRefusals.of_row - "" only where it holds
    nothing), and the tab shows a held site's website as plain text, never
    a link (admin.html RENDER.blocked). Every company here is held today: a
    site in Blocked boards is asked again only by discovery.
    """
    out = _blocked_rows(companies, board)
    held = _DeskRefusals(companies, board, rows=out)
    for r in out:
        r["refused"] = held.of_row(r)
    return out


def _blocked_rows(companies, board) -> list:
    """q_blocked's rows, without the desk's refusal reason on them (what
    _DeskRefusals reads the Blocked boards queue from)."""
    out = [r for r in _board_rows(companies, board) if r["probe"] == "blocked"]
    # THE LONGEST WALL FIRST, AND THE ROW SAYS SO. 128 boardless companies had
    # failed five or more weekly probes in a row by 2026-12-20 and were asked
    # again every Sunday with nothing to tell them from a site having a bad
    # day. From discover_ats.STREAK_SLOW failures in a row the sweep asks every
    # RETRY_DAYS, and the note (the line the tab prints) carries the count. They
    # are NOT for a hand board sweep or a person's browser to take (2026-12-25,
    # the owner's "comply with cloudflare"): a site that turned the crawler
    # away is asked again only by discovery, on its own schedule; the list
    # says how long each has been refusing, and that is all it is for.
    for r in out:
        if r["streak"] >= discover_ats.STREAK_SLOW:
            r["probe_note"] = (f"{r['probe_note'] or 'blocked or unreachable'} - failed {r['streak']} "
                               f"weekly probes in a row"
                               + (f" since {r['failing_since']}" if r.get("failing_since") else "")
                               + f", so it is now asked every {discover_ats.RETRY_DAYS} days")
    out.sort(key=lambda r: (-r["streak"], r["probed_on"] or "", r["name"]))
    return out


def q_blocked_sources(companies, board) -> list:
    """Third-party sites that turn our readers away, as scripts/blocked_sources.py logs them.

    These are SOURCES, not companies: pages the competitor research would like
    to cite and a script cannot read, so they are not the "Blocked boards"
    retry pile. The rows are read as they stand in data/blocked_sources.json;
    a person dismisses one when the block does not matter to them, which
    records a desk dismissal and nothing else - only blocked_sources.py
    --check, on GitHub's runner, asks a site again and can find it answers
    (review round 10). The tab shows the pages tried as text, not links.
    Not about a company on the board, so it cannot be filtered by sector.
    """
    rows = read("blocked_sources.json", [])
    out = [r for r in rows if isinstance(r, dict) and r.get("id")
           and not is_dismissed("sources", r["id"])]
    out.sort(key=lambda r: (r.get("status") != "open", r.get("kind") or "", r.get("name") or r["id"]))
    return out


def q_problems(companies, board) -> list:
    """Open problems a working session found and the data cannot say for itself, as
    scripts/open_problems.py keeps them (owner, 2026-12-03: "add the problems to the
    admin board for both conferences and companies").

    The other queues are COMPUTED from the data; this one is a register a person
    reads. A row is dismissed with the generic dismissal under queue key `problems`
    (that settles it for the desk and nothing else changes on the board), or resolved
    in the file by whoever fixed it. A row whose subject no longer exists (a company
    merged away, a conference tag retired) is kept and marked `gone`, never hidden:
    the register has gone stale and a person should see that. Conferences first, then
    companies, each by topic, so a person works one topic at a time.
    """
    import open_problems as op
    rows = [r for r in op.load() if r.get("status") == "open" and not is_dismissed("problems", r["id"])]
    known = None
    out = []
    for r in rows:
        r = dict(r)
        if r.get("subject_ids"):
            if known is None:
                cids, sids, tags = op.known_ids()
                known = (cids | {c.get("id") for c in companies}, sids, tags)
            r["gone"] = op.subjects_gone(r, known[0], known[1], known[2])
        out.append(r)
    out.sort(key=lambda r: (op.AREAS.index(r["area"]) if r.get("area") in op.AREAS else 9,
                            op.TOPICS.index(r["topic"]) if r.get("topic") in op.TOPICS else 99,
                            r.get("filed_on") or "", r["id"]))
    return out


def q_placement(companies, board) -> list:
    """Companies whose description disagrees with the sector they are filed in.

    guess_sector is the same routine intake uses, so this asks the question
    intake would have asked if these had come in through the front door.
    """
    out = []
    for c in companies:
        desc = c.get("description")
        if not desc or is_dismissed("placement", c["id"]):
            continue
        try:
            sec, cat, conf, why = add_company.guess_sector(
                f"{c['name']} {desc}".lower())
        except Exception:
            continue
        # Descriptions here are one line, so "high" confidence is close to
        # unreachable and asking for it flagged nothing at all. The sharper
        # question is whether the sector it is filed under scores anywhere: if
        # the description contains no vocabulary from its own sector but plenty
        # from another, the filing is the thing to doubt.
        # EVERY GROUP IT IS FILED UNDER, not the main one alone: a company
        # already also filed under the guessed sector has been placed there,
        # and asking again re-opened a question somebody had answered.
        secs = placements.filing_sectors(c)
        if not sec or sec in secs or conf == "low":
            continue
        if any(line.startswith(s + " /") for s in secs for line in (why or [])):
            continue
        out.append({"id": c["id"], "name": c["name"], "description": desc,
                    "current": {"sector": c["sector"], "category": c["category"]},
                    "suggested": {"sector": sec, "category": cat},
                    "also": list(c.get("also") or []),
                    "why": why})
    return out


def q_unclassified(companies, board) -> list:
    over = read("family_overrides.json", {})
    seen, out = set(), []
    for p in board.get("postings", []):
        if p.get("family") != "other":
            continue
        t = p["title"]
        if t in over or t in seen or is_dismissed("unclassified", t):
            continue
        seen.add(t)
        out.append({"title": t, "company": p["company"], "url": p.get("url"),
                    "location": p.get("location")})
    return out


# Hosts that run job boards for other people. A board on one of these belongs
# to a vendor doing its job, not to a rival whose postings might be mistaken
# for this company's.
ATS_HOSTS = (
    "greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "bamboohr.com",
    "myworkdayjobs.com", "workday.com", "recruitee.com", "breezy.hr", "gusto.com",
    "smartrecruiters.com", "jazzhr.com", "paylocity.com", "icims.com",
    "rippling.com", "applytojob.com", "taleo.net", "successfactors.com",
    "jobscore.com", "comeet.com", "teamtailor.com", "trinethire.com",
    "applicantpro.com", "hirehive.com", "hrmdirect.com", "ttcportals.com",
    "jobvite.com", "dayforcehcm.com", "adp.com", "ycombinator.com",
    "gnahiring.com", "trakstar.com", "recruiterbox.com", "oraclecloud.com", "paycomonline.net",
    "gem.com",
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


def q_acquisitions(companies, board) -> list:
    """Boards that look like they belong to somebody else.

    Two signals now, because one was missing the plainest case there is.

    The sweep's own suspicions, from ats_suspects.json - a slug that reads but
    does not match the company's name.

    AND: a board hosted on the domain of another company ALREADY ON THIS BOARD.
    That is not a guess about a slug, it is two records this file already holds
    pointing at one place. Twenty-two of them: Cartegraph's board is
    opengov.com, Dedrone's is axon.com, ResourceX's is tylertech.com. Sixteen
    appeared in no queue at all, so nobody was ever asked - and five of them
    were meanwhile telling the public site they were hiring an AE, on the
    strength of a page scan of the parent's careers page.

    An ATS host does not count, or every real board on the site becomes a
    suspect: greenhouse.io is a filing cabinet, not a rival.
    """
    sus = read("ats_suspects.json", {})
    items = sus.get("suspects", sus) if isinstance(sus, dict) else sus
    if isinstance(items, dict):
        items = [{"id": k, **v} for k, v in items.items()]
    items = list(items)
    seen = {i.get("id") for i in items}

    def _root(u):
        h = (urllib.parse.urlparse(u or "").hostname or "").lower()
        h = h.replace("www.", "")
        parts = h.split(".")
        return ".".join(parts[-2:]) if len(parts) >= 2 else h

    sites = {}
    for c in companies:
        r = _root(c.get("website"))
        if r:
            sites.setdefault(r, c["name"])
    for c in companies:
        if c["id"] in seen:
            continue
        ref = (c.get("ats") or {}).get("ref")
        if not isinstance(ref, str) or not ref.startswith("http"):
            continue
        site, host = _root(c.get("website")), _root(ref)
        if not site or not host or site == host or host in ATS_HOSTS:
            continue
        owner = sites.get(host)
        if not owner or owner == c["name"]:
            continue
        items.append({
            "id": c["id"], "ats": c.get("ats"),
            "note": (f"this board is on {host}, which is {owner}'s own domain. "
                     f"Their postings are not necessarily {c['name']}'s"),
            # The strongest signal in this queue, and it needs its own name:
            # `slug` means a string looked odd, this means two records already
            # in this file point at one domain.
            "strength": "domain",
            "on": dt.date.today().isoformat()})
    # THIRD SIGNAL: a parent named by outside research, with its source.
    #
    # The two signals above are both things this repo noticed on its own - a
    # slug that reads oddly, and a board sitting on a domain another record
    # already claims. Neither can see an acquisition that left no trace in the
    # board address, and most do not: Book King's careers link looked ordinary
    # until somebody read the announcement. This file is research a person
    # commissioned, staged and never applied, so a parent still has to be
    # ruled here before it reaches companies.json.
    research = read("acquisitions_research.json", {})
    known = {c["id"] for c in companies}
    for cid, r in (research.items() if isinstance(research, dict) else []):
        if cid in seen or cid not in known:
            continue
        seen.add(cid)
        items.append({
            "id": cid,
            "note": r.get("says") or r.get("parent_claim") or "",
            "says": r.get("says") or r.get("parent_claim") or "",
            "parent_claim": r.get("parent_claim"),
            "confidence": r.get("confidence"),
            "strength": "research",
            "on": r.get("on")})
    items = [i for i in items if not is_dismissed("acquisitions", i.get("id", ""))]
    return [_acquisition_row(i, companies) for i in items]


# THE QUEUE WAS RENDERING BLANK, AND NOBODY COULD SEE THAT IT WAS.
#
# admin.html's RENDER.acquisitions reads `name`, `strength`, `says`,
# `postings_on_that_board`, `titles` and `board_calls_itself` - the shape
# scripts/acquisitions.py builds. This function returned `id`, `ats`, `note`
# and `on`. Nothing mapped one to the other, so every one of the 82 rows drew
# with a SLUG as its heading, the fixed band "Only the slug looks odd -
# weakest, most of these are nothing", and an EMPTY evidence line - including
# the 22 rows whose note says outright whose domain the board is on.
#
# A queue that shows a slug and no evidence is a queue nobody can rule, and
# data/acquisition_rulings.json has never been written once. That is the whole
# explanation. It is not that the question is hard; it is that the page was not
# asking it.
#
# Mapped here rather than in admin.html because the renderer's shape is the
# intended one and the other producer already emits it - making the server
# agree is one direction of change, teaching the page a second shape is two.
def _acquisition_row(item: dict, companies: list) -> dict:
    c = next((x for x in companies if x.get("id") == item.get("id")), None)
    note = item.get("note") or ""
    return {**item,
            "name": (c or {}).get("name") or item.get("id"),
            "website": (c or {}).get("website"),
            # `says` is what the renderer prints as the evidence line. The note
            # IS the evidence; it simply had no field to arrive in.
            "says": item.get("says") or note,
            "strength": item.get("strength") or "slug"}


def q_review(companies, board) -> list:
    rev = read("website_review.json", {})
    return [{"id": k, **v} for k, v in rev.items()
            if not is_dismissed("review", k)]


# Held by step 2 because the supplier's own pages did not sell into the part
# of government its conference says it sells to (supplier_categories.py).
HELD_UNCONFIRMED = "website not confirmed by what it sells"


def q_supplier_sites(companies, board) -> list:
    """Suppliers held back because their website was not confirmed, or would
    not load for our crawler.

    Step 2 of the supplier move publishes a supplier only when its own site
    sells into the sector its conference says it sells to. That test is
    cautious on purpose - a same-named business passed step 1's name check -
    and a blind audit (2026-10-05) found 40 of 87 held suppliers really did
    have their own website: pages that say too little, a catalogue with no
    sentences. Only a person can release those, one look each.

    A ruling lands in data/supplier_rulings.json (act_supplier_site) and the
    next `supplier_categories.py --write` folds it into the export SLED HQ
    reads. A ruled supplier leaves this queue at once.
    """
    cats = read("supplier_categories.json", {})
    ident = (read("supplier_identity.json", {}) or {}).get("rows") or {}
    ruled = read("supplier_rulings.json", {})
    first = {}
    for asg in cats.get("assignments") or []:
        first.setdefault(asg.get("supplier_id"), asg)
    industry = {x.get("slug"): x for x in cats.get("industries") or []}
    sector = {x.get("key"): x.get("name") for x in cats.get("sectors") or []}
    out = []
    for s in cats.get("suppliers") or []:
        sid = s.get("supplier_id")
        # Two kinds of held supplier have a website a person can judge: one
        # whose pages did not confirm it, and one whose site would not load
        # for our crawler (a bot wall is usually still their site). A
        # for-sale page, a "not theirs" ruling or no site at all is not asked.
        why = s.get("held") or ""
        if s.get("status") != "held" or not (why == HELD_UNCONFIRMED
                                             or why.startswith("website unread")):
            continue
        if sid in ruled or is_dismissed("suppliers", sid):
            continue
        row = ident.get(sid) or {}
        url = row.get("url") or row.get("website_was")
        if not url:
            continue
        asg = first.get(sid) or {}
        ind = industry.get(asg.get("industry")) or {}
        out.append({"id": sid, "name": s.get("name"), "url": url,
                    "says": row.get("says"), "step1": row.get("verdict"),
                    "unread": why.startswith("website unread"),
                    "sector": sector.get(ind.get("sector")), "category": ind.get("name"),
                    "basis": asg.get("basis"), "listed_at": (asg.get("source") or {}).get("url")})
    out.sort(key=lambda r: (r["sector"] or "~", (r["name"] or "").lower()))
    return out


def act_supplier_site(body: dict) -> dict:
    """A person's word on one held supplier's website.

    theirs: the website on file is the company's own - publish it.
    not_theirs: it belongs to somebody else - stay held.
    other: the right website is this one (a full http(s) address) - publish
    that instead. Journalled through save_decisions like every ruling here,
    with what the person was shown.
    """
    sid = (body.get("id") or "").strip()
    verdict = body.get("verdict")
    if verdict not in ("theirs", "not_theirs", "other"):
        return {"error": "verdict must be theirs, not_theirs or other"}
    cats = read("supplier_categories.json", {})
    known = {s.get("supplier_id") for s in cats.get("suppliers") or []}
    if sid not in known:
        return {"error": f"no supplier {sid!r} in supplier_categories.json"}
    url = (body.get("url") or "").strip()
    if verdict == "other":
        host = (urllib.parse.urlsplit(url).hostname or "") if url else ""
        if not url.lower().startswith(("http://", "https://")) or "." not in host:
            return {"error": "paste the full website address, starting with https://"}
    d = read("supplier_rulings.json", {})
    d[sid] = {"verdict": verdict, "url": url or None,
              "on": dt.date.today().isoformat(), "at": now(),
              "by": (body.get("by") or "owner").strip(),
              "why": (body.get("why") or "").strip() or None,
              "saw": {"url": body.get("saw_url"), "says": body.get("says")}}
    bad = save_decisions("supplier_rulings.json", d, "supplier-site",
                         why=(body.get("why") or ""), by=(body.get("by") or "owner"),
                         force=bool(body.get("force")))
    if bad:
        return {"error": bad}
    said = {"theirs": "their website - publishes",
            "not_theirs": "not their website - stays held",
            "other": "the right website saved - publishes"}[verdict]
    return {"ok": True, "message": f"{said} on the next supplier_categories --write"}


def q_scope(companies, board) -> list:
    """Postings a filter kept but could not confirm belong on this board.

    The live case is federal. A Federal Civilian Sales AE is selling technology
    to government, and it is not state and local, and no regex settles which of
    those this board is about. Rather than let a pattern decide quietly in
    either direction, the posting stays visible and asks.
    """
    decided = read("scope_decisions.json", {})
    out = []
    for p in board.get("postings", []):
        if not p.get("scope_pending") or p["id"] in decided:
            continue
        out.append({"id": p["id"], "title": p["title"], "company": p["company"],
                    "company_id": p["company_id"], "url": p.get("url"),
                    "location": p.get("location"), "family": p.get("family"),
                    "quota": p.get("quota_carrying"),
                    "sector": p.get("sector"), "category": p.get("category")})
    out.sort(key=lambda r: (r["company"], r["title"]))
    return out


def act_scope(body: dict) -> dict:
    """Rule one posting in or out of scope. The ruling beats the pattern.

    Stored by posting id, which is company::title, so a role that reposts under
    the same title keeps the ruling and is never asked about twice.
    """
    pid, keep = body.get("id"), body.get("in_scope")
    if not pid or keep is None:
        return {"error": "need a posting id and a decision"}
    d = read("scope_decisions.json", {})
    # WHO, AND WHAT THEY SAW. Every record in scope_decisions.json was
    # authorless and carried no input - once the journal entry aged out
    # nobody could say who ruled a posting out of scope or what they were
    # shown, and _is_person(None) counted it as the owner's.
    d[pid] = {"in_scope": bool(keep), "on": dt.date.today().isoformat(),
              "at": now(),
              "by": (body.get("by") or "owner").strip(),
              "why": (body.get("why") or "").strip() or None,
              "saw": {"title": body.get("title"), "company": body.get("company"),
                      "description": body.get("description")}}
    bad = save_decisions("scope_decisions.json", d, "scope",
                         why=(body.get("why") or ""),
                         by=(body.get("by") or "owner"),
                         force=bool(body.get("force")))
    if bad:
        return {"error": bad}
    return {"ok": True,
            "message": f"{'kept on the board' if keep else 'out of scope'}; "
                       f"takes effect on the next build"}


def act_scope_all(body: dict) -> dict:
    """Rule every pending posting matching a pattern at once.

    Six near-identical 'Federal Civilian Sales' rows is not six decisions, it
    is one decision asked six times.
    """
    keep, pat = body.get("in_scope"), (body.get("match") or "").strip()
    if keep is None or not pat:
        return {"error": "need a decision and something to match on"}
    board = read("board.json", {})
    d = read("scope_decisions.json", {})
    n = 0
    for p in board.get("postings", []):
        if p.get("scope_pending") and p["id"] not in d \
                and re.search(re.escape(pat), p["title"], re.I):
            d[p["id"]] = {"in_scope": bool(keep), "on": dt.date.today().isoformat(),
                          "at": now(),
                          "why": f"bulk ruling on {pat!r}"}
            n += 1
    bad = save_decisions("scope_decisions.json", d, "scope-all",
                         why=(body.get("why") or ""),
                         by=(body.get("by") or "owner"),
                         force=bool(body.get("force")))
    if bad:
        return {"error": bad}
    return {"ok": True, "message": f"{n} posting(s) ruled "
                                   f"{'in' if keep else 'out of'} scope"}


def act_suggest(body: dict) -> dict:
    """Record an argument about the LOGIC, attached to the row that provoked it.

    Every queue shows its reasoning to the person ruling - "the domain matches
    this name", "this is a holding page", "slug does not match". When that
    reasoning is wrong, the owner is the only one who ever sees it, at the one
    moment he has the context to say why, and there has never been anywhere to
    put it. So it goes in a ruling, or it goes nowhere.

    Three of those were wrong in one sitting. The rename panel offered to call
    Conduent Transportation "Conduent" without noticing the name was taken.
    The parked detector convicted wrangler.ai on the words "coming soon". The
    no-board panel said "send it to the acquisitions queue" for a queue no
    button can add to.

    This writes NOTHING to companies.json and nothing to the public board. It
    is a note to whoever fixes the logic, carrying what the panel claimed and
    what the owner says is wrong with it - because "the parked check is too
    eager" a week later is not the same as it with the page in front of you.
    """
    cid = (body.get("id") or "").strip()
    argument = (body.get("argument") or "").strip()
    if not argument:
        return {"error": "nothing to record - say what the logic got wrong"}
    notes = read("logic_notes.json", {"notes": []})
    notes["notes"].append({
        "queue": (body.get("queue") or "").strip() or None,
        "id": cid or None,
        "name": (body.get("name") or "").strip() or None,
        # what the panel actually told him, so the note is readable later
        # without reconstructing the state that produced it
        "saw": (body.get("saw") or "").strip()[:600] or None,
        "argument": argument[:2000],
        "on": dt.date.today().isoformat(),
        "at": now(),
        "by": (body.get("by") or "owner"),
    })
    bad = save_decisions("logic_notes.json", notes, "suggest",
                         why=argument[:120],
                         by=(body.get("by") or "owner"),
                         force=bool(body.get("force")))
    if bad:
        return {"error": bad}
    n = len(notes["notes"])
    return {"ok": True,
            "message": f"noted \u2014 {n} argument{'s' if n != 1 else ''} on file. "
                       f"Nothing on the board changed."}


def act_posts_at(body: dict) -> dict:
    """Record that a company advertises somewhere we cannot enumerate.

    The no-board queue had two outcomes - paste an ATS address, or dismiss -
    so a company advertising every opening on LinkedIn was recorded exactly
    like one that hires by word of mouth. Those are opposite facts, and
    collapsing them makes the public card imply nobody is hiring at a company
    that is advertising openly. Nothing ever contradicts it, because "we found
    nothing" is indistinguishable from "we did not look in the right place".
    """
    import posts_at as _pa
    cid = (body.get("id") or "").strip()
    where = (body.get("where") or "").strip()
    url = (body.get("url") or "").strip()
    owner = (body.get("owner") or "").strip()
    bad = _pa.check(where, url, owner)
    if bad:
        return {"error": bad}
    companies = read_companies()
    c = next((x for x in companies if x["id"] == cid), None)
    if c is None:
        return {"error": "no such company"}
    c["posts_at"] = _pa.build(where, url, body.get("by") or "owner",
                              body.get("note") or "", owner)
    # board_owner is the field the public card already reads to warn "some of
    # these may not be their roles". posts_at records the ruling; this makes
    # the existing rendering pick it up without a second decision.
    if where == "parent" and owner:
        c["board_owner"] = owner
    err = validate(companies)
    if err:
        return {"error": err}
    bad = save_companies(companies, "posts-at", why=(body.get("why") or ""),
                         by=(body.get("by") or "owner"))
    if bad:
        return {"error": bad}
    return {"ok": True,
            "message": f"recorded: {c['name']} advertises on {_pa.label(where)}. "
                       f"Their card now links there instead of saying no board "
                       f"was found."}


def act_identity_ruling(body: dict) -> dict:
    """Record that the identity warning was wrong (or right), and act on it.

    "It literally says the name" is a fact with a structured home. Writing it
    into also_known_as makes identifies() pass for this company from now on,
    so the correction pays for itself immediately instead of only becoming a
    statistic. The label is kept as well, because how often this check is
    wrong is a number nobody currently has.
    """
    import identity_labels
    cid = (body.get("id") or "").strip()
    verdict = (body.get("verdict") or "").strip()
    said = (body.get("said_name") or "").strip()
    if verdict not in ("same", "different"):
        return {"error": "verdict must be same or different"}
    companies = read_companies()
    c = next((x for x in companies if x["id"] == cid), None)
    if c is None:
        return {"error": "no such company"}

    added = None
    if verdict == "same":
        # "It is them" should not cost you a transcription. Read the page and
        # work out what it calls itself; only ask when it genuinely does not
        # say, and then offer what was found rather than an empty box.
        if not said:
            # (never of a site that refused the crawler: desk_refusal, 2026-12-25)
            refused = desk_refusal(cid, [body.get("url") or c.get("website") or ""], companies=companies)
            if refused:
                return {"error": f"The page was not read, {desk_skipped(refused)}: {refused}. Type the name "
                                 f"it uses.", "refused": True}
            try:
                r = add_company.fetch(body.get("url") or c.get("website") or "")
                html = r[0] if isinstance(r, tuple) else r
            except Exception:
                html = ""
            base = ""
            try:
                base = (body.get("url") or "").split("//", 1)[1].split("/")[0] \
                    .replace("www.", "").rsplit(".", 1)[0]
            except (IndexError, AttributeError):
                pass
            cands = find_websites.name_candidates(html, base)
            fresh = [x for x in cands
                     if x["name"].lower() != c["name"].lower()]
            if fresh and fresh[0]["score"] >= 80:
                said = fresh[0]["name"]
            elif fresh:
                return {"ok": True, "ask": True, "candidates": fresh[:4],
                        "message": "Which name does it use?"}
            elif cands:
                return {"ok": True, "already": True,
                        "message": (f"The page calls itself \u201c{cands[0]['name']}\u201d, "
                                    f"which is already the name on file. Nothing "
                                    f"to add - if the check still warns, the page "
                                    f"may genuinely not say it in a place we read.")}
            else:
                return {"error": "The page does not state a name we can read. "
                                 "Type the one it uses."}
        if not find_websites.plausible_name(said):
            return {"error": f"{said[:40]!r} is not a company name - a name is a "
                             f"few words. Paste the name, not the sentence."}
        if said.lower() == c["name"].lower():
            return {"error": "that is already the stored name - if the panel "
                             "still warns, the page may genuinely not say it"}
        aka = set(c.get("also_known_as") or [])
        if said not in aka:
            aka.add(said)
            c["also_known_as"] = sorted(aka)
            added = said
        err = validate(companies)
        if err:
            return {"error": err}
        bad = save_companies(companies, "identity-ruling",
                             why=(body.get("why") or ""),
                             by=(body.get("by") or "owner"))
        if bad:
            return {"error": bad}

    identity_labels.record(cid, c["name"], body.get("page_says") or "",
                           body.get("url") or "", verdict, said,
                           body.get("by") or "owner")
    if verdict == "different":
        return {"ok": True, "message": f"noted: that page is not {c['name']}. "
                                       f"The warning was right, and now we know it."}
    return {"ok": True, "recheck": True,
            "message": (f"recorded: {c['name']} also goes by \u201c{added}\u201d. "
                        f"The check will recognise that from now on.")
                       if added else "already recorded"}


def founded_provenance() -> dict:
    """Which founding years on file were written by something automated.

    On 2026-08-24 a build agent wrote 86 of them into companies.json while
    testing the belt. The owner's call was keep and requeue, not delete: they
    are mostly right - Workday 2005, Tanium 2007, DailyPay 2015, Harris 1976
    and Auror 2012 all check out - and throwing away 86 correct years to
    punish how they arrived would cost the board more than it gained. But a
    year nobody confirmed is exactly the "invented reads as checked" case this
    queue's own docstring refuses, so they cannot simply sit there either.

    Provenance is HARVESTED from the journal and then KEPT here, because
    journal.py is a ring buffer - KEEP=500 - and the day it prunes past these
    entries, an unconfirmed year would quietly become an unremarkable one. A
    fact about where data came from must not have a shorter life than the
    data.
    """
    import journal
    store = read("founded_provenance.json", {})
    grew = False
    for r in journal._entries():
        if r.get("action") not in ("set-founded", "confirm-founded"):
            continue
        if _is_person(r.get("by")):
            continue
        for cid, ch in (r.get("changes") or {}).items():
            year = ((ch.get("after") or {}).get("year_founded"))
            if not year or cid in store:
                continue
            store[cid] = {"year": year, "by": r.get("by"), "at": r.get("at"),
                          "why": r.get("why") or "", "confirmed": None}
            grew = True
    if grew:
        # NOT JOURNALLED, AND IT MUST NOT BE. This is a projection, not a
        # ruling: every record here was DERIVED by replaying journal entries
        # a moment ago. Journalling the rebuild would write a journal entry
        # about reading the journal, and the next rebuild would find it.
        # A person's confirmation on top of one of these IS a ruling, and
        # _record_confirmation journals that. See selftest's
        # check_admin_writes_are_journalled, which allows this line by name.
        write_atomic("founded_provenance.json", store)
    return store


def _q_board_proposals(companies, board) -> list:
    import board_proposals
    return board_proposals.q_board_proposals(companies, board)


def q_founded(companies, board) -> list:
    """Founding years that need a person: unconfirmed guesses first, then blanks.

    Two different jobs wear one tab, and the order between them is the whole
    argument. A BLANK year is honest - the card simply does not say. A year an
    agent wrote and nobody checked is an assertion on the public card that no
    person has ever stood behind, and a visitor cannot tell the two apart. So
    the unconfirmed ones come first: this queue's own rule is that a wrong year
    is indistinguishable from a right one forever after, and that cuts both
    ways.

    Then the blanks, hiring ones first, for the same reason every other queue
    sorts that way: a blank year on a company with 51 open roles is on screen
    in front of visitors today; a blank year on a dormant one is seen by
    nobody.

    Still deliberately NOT guessed. A founding year scraped from a copyright
    footer is wrong about as often as it is right - "(c) 2019" is when the site
    was built. Blank is honest; invented is not; and invented-then-confirmed is
    the only way one of these becomes a fact.

    NO ROW FOR A SITE THAT REFUSED THE CRAWLER (2026-12-26, "comply with
    cloudflare"). Each row links the company's site and about page, and the
    capture extension's founded list (act_worklist) already left out every
    company desk_refusal holds (_DeskRefusals.of_row); this tab, the phone
    admin's list (build_site.py ships these rows) and a shift's deal listed
    them all. They are the same rows now (founded_split): a held company is
    on no row and in no badge, and the tab says in one line how many were
    held back.
    """
    return founded_split(companies, board)[0]


def founded_split(companies, board) -> tuple[list, list, str]:
    """(offered, held back, unread) of the Founding year tab: its rows
    (_founded_rows) split by desk_refusal (_DeskRefusals.of_row), as
    act_worklist splits the capture extension's founded list, so the two
    lists agree (2026-12-26, "comply with cloudflare"). `unread` is the
    reason when the crawler's record of refused sites would not read (then
    no row with an address is offered), else ""."""
    held = _DeskRefusals(companies, board)
    offered, kept_back = [], []
    for r in _founded_rows(companies, board):
        (kept_back if held.of_row(r) else offered).append(r)
    return offered, kept_back, held.unread


def _founded_rows(companies, board) -> list:
    """q_founded's rows before the refusal split (q_founded says what and why)."""
    dismissed = read("admin_dismissed.json", {})
    hiring = {o["id"]: o.get("open_roles", 0)
              for o in board.get("organizations", [])}
    prov = founded_provenance()

    def links(c, site):
        return {
            # where the answer actually tends to live, so it is one click
            # rather than a search-engine detour
            "about": (site.rstrip("/") + "/about") if site else "",
            "linkedin": ("https://www.linkedin.com/search/results/companies/?keywords="
                         + urllib.parse.quote(c["name"])),
        }

    unconfirmed, blank = [], []
    for c in companies:
        if f"founded:{c['id']}" in dismissed \
                or c["id"] in dismissed.get("founded", {}):
            continue
        site = c.get("website") or ""
        row = {"id": c["id"], "name": c["name"],
               "description": c.get("description"), "website": site,
               "open_roles": hiring.get(c["id"], 0), **links(c, site)}
        p = prov.get(c["id"])
        if c.get("year_founded"):
            # a year on file is only queue work while it is an unconfirmed
            # machine write. Once a person has stood behind it, it is a fact
            # like any other and this queue has nothing left to ask.
            if p and not p.get("confirmed") and p.get("year") == c["year_founded"]:
                unconfirmed.append({**row, "kind": "unconfirmed",
                                    "year": c["year_founded"],
                                    "proposed_by": p.get("by"),
                                    "proposed_at": p.get("at")})
            continue
        blank.append({**row, "kind": "blank"})
    unconfirmed.sort(key=lambda r: (-r["open_roles"], r["name"]))
    blank.sort(key=lambda r: (-r["open_roles"], r["name"]))
    return unconfirmed + blank


# The most of a "where you read it" a founding year is kept with: the page
# belt keeps no more (page_belt.act_founded), and act_set_founded refuses a
# longer one rather than cut it (review round 10).
FOUNDED_SOURCE_MAX = 300


def act_set_founded(body: dict) -> dict:
    """Write a founding year somebody read off the company's own page.

    `by` is passed through to the journal rather than defaulting to "owner".
    The 86 agent writes were journalled as the owner's because nothing here
    ever asked; they had to be re-attributed by hand afterwards, and a
    re-attribution is a thing somebody has to remember to do.

    NOT FROM A SITE THAT REFUSED THE CRAWLER (2026-12-26, "comply with
    cloudflare"). A year a person read off a refused site in their own
    browser is that site asked again by hand, and a review found this - the
    Founding year tab's Save and the page belt's Founded editor - kept one
    while the capture extension's founding-year note was refused. The same
    rule as that note now: desk_refusal of the company with its own
    addresses (`own`: its website, careers page, board, where it posts, its
    board's platform aside) and of `source` ("where you read it"; the belt
    sends it, the tab sends none) as desk_typed_addresses reads it: the
    source itself where it reads as an address, and every address it names
    (desk_source_addresses). Where it names a reason, or the crawler's
    record of refused sites will not read, nothing is written
    (desk_refused_founded). So too where a host the source itself, its
    addresses or their queries name will not take its UTS 46 form
    (_host_will_not_encode: DESK_UNPLAIN_WHY, review round 10); a host-like
    run in an address's path or fragment, asked since 2026-12-27 (an
    archived copy of a refused site's page), is asked only of the refusal
    rule (desk_source_addresses' `within`). That hold is
    desk_source_refusal, which proposal_rulings._accept_fact asks of an
    agent's quote url too (review round 14's verifiers: this asked
    desk_source_addresses alone, so "zn-stra\u00dfe.com" typed alone, read as
    https://e.com, and "https://acme'.com/about", read as https://acme,
    were kept here and held there).

    A SOURCE LONGER THAN FOUNDED_SOURCE_MAX characters (each run of white
    space counted as one) is refused, writing nothing (review round 10):
    reading it for addresses grows with the square of a long host-like run,
    and the page belt keeps no more than that many characters of it. It is
    never cut and the rest read: a refused host named past the cut would
    not be asked.
    """
    cid = (body.get("id") or "").strip()
    raw = str(body.get("year") or "").strip()
    if not raw.isdigit():
        return {"error": "a four-digit year, or use Not stated"}
    year = int(raw)
    this_year = dt.date.today().year
    # 1800 rather than something tighter: municipal suppliers are genuinely
    # old. Sanborn was founded in 1866 and is on this board.
    if not (1800 <= year <= this_year):
        return {"error": f"{year} is not a plausible founding year "
                         f"(1800-{this_year})"}
    source = str(body.get("source") or "")
    told = len(re.sub(r"\s+", " ", source).strip())
    if told > FOUNDED_SOURCE_MAX:
        return {"error": f"Not saved: \"where you read it\" is {told} characters long, and the desk keeps "
                         f"at most {FOUNDED_SOURCE_MAX}. Give the address you read it at, or a few words "
                         f"saying where. Nothing was written."}
    companies = read_companies()
    c = next((x for x in companies if x["id"] == cid), None)
    if c is None:
        return {"error": "no such company"}
    held = desk_source_refusal(cid, source, companies)
    if held:
        return desk_refused_founded(held)
    was = c.get("year_founded")
    by = (body.get("by") or "owner").strip()
    c["year_founded"] = year
    err = validate(companies)
    if err:
        return {"error": err}
    bad = save_companies(companies, "set-founded",
                         f"{c['name']} founded {year}", by=by)
    if bad:
        return {"error": bad}
    # Correcting an unconfirmed machine year IS confirming the record: a
    # person looked, disagreed, and put their name on the answer. Leaving it
    # marked unconfirmed would ask again forever.
    if _is_person(by):
        _ok, bad = _record_confirmation(cid, year, by, corrected_from=was)
        if bad:
            return {"error": bad}
    return {"ok": True, "message": f"{c['name']}: founded {year}"
                                   + (f" (was {was})" if was and was != year else "")}


def _record_confirmation(cid: str, year: int, by: str,
                         corrected_from=None) -> tuple[bool, str | None]:
    """Put a person's name on a year an agent proposed.

    Returns (found, refusal). found is False when there was nothing on file to
    confirm; refusal is the journal's message when the write was refused. They
    are two different answers and a caller that cannot tell them apart reports
    the wrong one - this used to return a bare bool, and the write it guarded
    was not journalled at all.
    """
    store = founded_provenance()
    p = store.get(cid)
    if not p:
        return False, None
    p["confirmed"] = {"by": by, "at": now(), "year": year,
                      "corrected_from": corrected_from
                                        if corrected_from != year else None}
    bad = save_decisions("founded_provenance.json", store,
                         "confirm-founded", why=f"{cid} founded {year}", by=by)
    return (bad is None), bad


def act_confirm_founded(body: dict) -> dict:
    """Confirm the year an agent proposed, as one click.

    Confirming writes nothing to companies.json - the year is already there
    and is unchanged - and everything to the provenance file: who stood behind
    it and when. That is the whole point of the exercise. The record stops
    saying "an agent typed this" and starts saying "a person checked it", and
    the only difference between those two states is a name.
    """
    cid = (body.get("id") or "").strip()
    by = (body.get("by") or "owner").strip()
    if not _is_person(by):
        return {"error": "an agent cannot confirm an agent"}
    companies = read("companies.json", [])
    c = next((x for x in companies if x["id"] == cid), None)
    if c is None:
        return {"error": "no such company"}
    if not c.get("year_founded"):
        return {"error": "there is no year on that record to confirm"}
    found, bad = _record_confirmation(cid, c["year_founded"], by)
    if bad:
        return {"error": bad}
    if not found:
        return {"error": "nothing on file says that year came from an agent"}
    return {"ok": True,
            "message": f"{c['name']}: {c['year_founded']} confirmed, and the "
                       f"record now says who by"}


def board_health(companies, board) -> dict:
    """A score, and the parts it is made of, because a composite alone hides
    which input moved.

    Weighted the way the owner ranked it: public correctness first, coverage
    second. A row that is wrong in front of visitors today costs more than a
    company we have not finished researching, because the first actively
    misleads somebody and the second only fails to help them.

    Nothing here is a target to be gamed. Every part is a real count on BOTH
    sides of the fraction, and the label says what would move it.

    That last sentence used to be false. The public-correctness part read
    `max(0, 40 - visible_wrong) / 40`, and the 40 counted nothing on file - it
    was a number somebody picked. It scored a board of 2,108 companies against
    an imaginary forty, and because this score gates the CSV export, an
    invented denominator decided when a reward opened. The denominator now is
    the count it was always pretending to be: the companies a visitor can
    actually see, which is the ones with an open posting.

    And a part with nothing in its denominator is reported as UNKNOWN rather
    than as zero. `settled + pending_scope or 1` scored an empty scope queue
    as 0% - "we have not been asked yet" rendered as "you have done none of
    it", which is the same turn-an-unknown-into-a-negative this repo refuses
    everywhere else. Those parts drop out of the weighted average instead of
    dragging it down.
    """
    n = len(companies) or 0
    live = {o["id"]: o.get("open_roles", 0) for o in board.get("organizations", [])}
    # what a visitor sees at all: a company with no open posting is not a row
    # on the public board, so it can be neither right nor wrong in front of
    # anybody
    visible = sum(1 for c in companies if live.get(c["id"], 0) > 0)
    mis = q_miscategorized(companies, board)
    visible_wrong = sum(1 for r in mis if r.get("open_roles"))
    with_site = sum(1 for c in companies if c.get("website"))
    with_year = sum(1 for c in companies if c.get("year_founded"))
    structured = sum(1 for c in companies
                     if (c.get("ats") or {}).get("type") not in
                     ("html", "unknown", None))
    settled = len(read("vendor_scope_decisions.json", {}))
    pending_scope = len(q_vendor_scope(companies, board))

    parts = [
        # (label, got, of, weight, what moves it)
        #
        # "Right bucket" and not "right", because this checks exactly one kind
        # of wrongness - a record whose own vendor_type contradicts the
        # category it is filed under. The note has to say so, or the label
        # claims more than the count does.
        ("Right bucket, public rows", visible - visible_wrong, visible, 3,
         f"{visible_wrong} of the {visible} companies with an open posting are "
         f"filed under a category their own record contradicts. Nothing else "
         f"about a row is checked here"),
        ("Names reachable", with_site, n, 1,
         f"{n - with_site} companies have no website on file"),
        ("Scope settled", settled, settled + pending_scope, 2,
         f"{pending_scope} vendors are waiting on an in/out call"),
        ("Boards found", structured, n, 1,
         f"{structured} companies are on a board we can read reliably"),
        ("Founding years", with_year, n, 1,
         f"{n - with_year} cards show a blank year"),
    ]
    scored = [p for p in parts if p[2]]
    total_w = sum(w for *_, w, _ in scored)
    score = sum((got / of) * w for _, got, of, w, _ in scored)
    return {
        "score": round(100 * score / total_w) if total_w else None,
        # unrounded, for what a shift moved: a ruling moves the score by less
        # than a whole point, and "+0" after twenty real rulings is false
        "exact": round(100 * score / total_w, 3) if total_w else None,
        "visible": visible,
        "visible_wrong": visible_wrong,
        # pct is None, never 0, when the denominator is empty: no rows to be
        # right about is not the same fact as being right about none of them.
        # per_item is how far ONE settled row moves the whole score: both
        # sides are counts on file, never a picked number
        "parts": [{"label": l, "pct": round(100 * got / of) if of else None,
                   "weight": w, "note": note,
                   "of": of,
                   "per_item": round(100 * w / total_w / of, 4) if of and total_w else None}
                  for l, got, of, w, note in parts],
    }


def sessions(limit: int = 30) -> dict:
    """Rulings grouped into SESSIONS, not calendar days.

    The owner's rhythm is bursty - 9 rulings, best day 9, nothing since - and
    a daily streak against that is a machine for feeling bad. A session is a
    run of rulings with no gap longer than four hours, so an evening of work
    counts once whether it happens on a Tuesday or a Sunday.

    THIS COUNTED THE WRONG THING. The docstring said rulings, the output field
    said "rulings", and the body counted every write in the journal - so an
    overnight agent's 86 set-founded writes to companies.json arrived on
    screen as the owner's 86 rulings and a personal best of 84. It now reads
    _ruling_stamps(), which is the same definition the receipt and the
    why-coverage meter use, and which leaves out anything an agent wrote.
    """
    stamps = [t for t, _ in _ruling_stamps()]
    runs, cur = [], []
    for t in stamps:
        if cur and (t - cur[-1]).total_seconds() > SITTING_GAP:
            runs.append(cur); cur = []
        cur.append(t)
    if cur:
        runs.append(cur)

    # A PERSONAL BEST IS NOT A KEYSTROKE COUNT. "41 this sitting, personal
    # best" is exactly the achievement a fast clicker earns, and the raw
    # count is what earns it - forty-one rulings in 2.6 seconds set a record.
    # So the count is still shown, because it is true and it is the owner's
    # own tally, and the BADGE reads the paced subset: rulings far enough
    # apart to have been read. Same READ_SECONDS the agree-rate uses, so
    # there is one definition of "considered" in this file.
    def paced(run: list) -> int:
        n, prev = 0, None
        for t in run:
            if prev is None or (t - prev).total_seconds() >= READ_SECONDS:
                n += 1
            prev = t
        return n

    considered = [paced(r) for r in runs]
    # A SITTING ENDS. "7 rulings this sitting" was the last run of rulings
    # whenever it happened - a Tuesday evening read as "this sitting" the
    # following Sunday. The same four-hour gap that splits runs also closes
    # the current one: if the last ruling is older than that, nobody is
    # sitting, and the count is zero rather than a stale number that looks
    # like today's.
    live = bool(runs) and (dt.datetime.now(dt.timezone.utc) - runs[-1][-1]
                           ).total_seconds() <= SITTING_GAP
    # THE SPEC SAYS "YOUR OWN LAST 30 DAYS". best_session is the all-time
    # maximum, which can only be beaten by beating an all-time high and
    # disagrees with the phone's 30-day figure; best_session_30 is what the
    # desk shows now. All-time is kept for the record.
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)
    recent = [r for r in runs if r[-1] >= cutoff]
    return {
        "sessions": len(runs),
        "best_session": max((len(r) for r in runs), default=0),
        "best_session_30": max((len(r) for r in recent), default=0),
        "this_session": len(runs[-1]) if live else 0,
        "best_considered": max(considered, default=0),
        "this_considered": considered[-1] if live else 0,
        "rulings": len(stamps),
    }


def reversals(limit: int = 8) -> list:
    """The last few rulings and whether any were taken back.

    Shown rather than hidden, because a queue that only ever displays wins is
    not telling you how you are doing. An undo is not a black mark - it is the
    system working, and the count of them is the only honest read on whether
    the pace is right.
    """
    import journal
    rows = journal._entries()[-40:]
    undone = _undone_ids(rows)
    # ONE ROW PER DESK REQUEST: a placement journals the company and its
    # ruling, and the shift's Undo takes both back, which read as two rulings
    # and "2 taken back" (review, 2026-10-24)
    # one request named whole (journal.ruling_keys): an id can name two
    # entries once the desk's and main's same-day ids meet in one journal
    keys = journal.ruling_keys(rows)
    members: dict = collections.defaultdict(list)
    for r, k in zip(rows, keys):
        members[k].append(r)
    out, seen = [], set()
    for r, group in reversed(list(zip(rows, keys))):
        if r.get("action") in ("undo", "reopen"):
            continue
        # The strip is headed "Last rulings", so it shows the person's. It
        # was showing an overnight agent's 86 set-founded writes under that
        # heading, which is the same misattribution the sitting counter had.
        if not _is_person(r.get("by")):
            continue
        if group in seen:
            continue
        seen.add(group)
        mine = [m for m in members[group] if m.get("action") not in ("undo", "reopen")]
        first = mine[0] if mine else r
        out.append({"id": first["id"], "action": first["action"],
                    "n": sum(m.get("n", 0) for m in mine),
                    "at": first.get("at"), "why": first.get("why", ""),
                    "reversed": any(journal.entry_key(m) in undone for m in mine)})
        if len(out) >= limit:
            break
    return out


def _rule_board_proposal(cid: str, accept: bool, why: str, by: str) -> str | None:
    """board_proposals.rule()'s record, written through the journal. rule()
    writes the file directly, so undoing an accepted board took the ats back
    and left the ruling standing: the queue skips a ruled id, and the found
    board was never offered again (review, 2026-10-24). Journalled under the
    same action as the wiring, so a ruling is one ruling either way."""
    import board_proposals
    ruled = read(board_proposals.RULED.name, {})
    ruled[cid] = {"accept": bool(accept), "why": (why or "").strip(), "by": by,
                  "on": dt.date.today().isoformat(), "at": now()}
    return save_decisions(board_proposals.RULED.name, ruled, "board-proposal",
                          why=why or "", by=by)


def act_board_proposal(body: dict) -> dict:
    """Accept or refuse a board that was found inside a careers page.

    Accepting WRITES THE ATS, which is the whole point - these are the boards
    that turn a company producing nothing into one producing postings. So it
    goes through the same gate everything else does: the reference is verified
    with a real fetch first, and the board is asked whose it is, because the
    two failures already met in this data are an acquired company pointing at
    its parent (Prepared at Axon's, 500 postings) and an operating entity
    under another name (Circuit's says TFR Transit Inc).
    """
    import board_proposals, add_company, verify_boards
    cid = (body.get("id") or "").strip()
    accept = bool(body.get("accept"))
    why = (body.get("why") or "").strip()
    companies = read_companies()
    c = next((x for x in companies if x["id"] == cid), None)
    if c is None:
        return {"error": "no such company"}

    if not accept:
        bad = _rule_board_proposal(cid, False, why, body.get("by") or "owner")
        if bad:
            return {"error": bad}
        return {"ok": True, "message": f"noted: that board is not {c['name']}'s."}

    found = next((f for f in board_proposals._read(board_proposals.FOUND, [])
                  if f["id"] == cid), None)
    if not found:
        return {"error": "that proposal is no longer on file"}
    block = found["found"]
    number = block.get("ref").strip().rstrip("/") if isinstance(block.get("ref"), str) else ""
    if block.get("type") == "workable" and number.isdigit():
        # A WORKABLE ACCOUNT NUMBER READS AND DOES NOT OPEN, and accepting
        # writes the ref exactly as the row has it. wire_found.py files a
        # board it could not find the slug of under its number, and a record
        # holding a number is one board under two keys for every door after.
        return {"error": f"that board is written as Workable account number {number}, "
                         f"not as the board's own address: apply.workable.com/{number} "
                         f"is Workable's error page. Its slug is needed - open one of "
                         f"its postings, see where it lands "
                         f"(apply.workable.com/<slug>/j/...), and put the board on file "
                         f"by that slug. Nothing was written."}
    if block.get("type") == "adp":
        # AN ADP BOARD IS ACCEPTED AS ITS OWN LINK NAMES IT (reader review,
        # 2026-11-28). A row filed before 2026-11-27 lost the link's language:
        # Userful's was filed as cid|ccId, read in en_US, which answers
        # nothing, while its link names en_CA, which lists 2 - and accepting
        # it wrote the false zero onto the record. The address the row was
        # found at is read again, and where it names this career centre in one
        # spelling of its own, that spelling is the one read and written (an
        # address cut short names no other career centre: board_key keeps it
        # apart, and the row's own ref stands).
        import find_site_boards
        mine = board_proposals.board_key("adp", block.get("ref"))
        spelt = sorted({h[3] for h in find_site_boards.refs_in_address(str(found.get("saw") or ""))[0]
                        if h[2] == "adp" and board_proposals.board_key("adp", h[3]) == mine})
        if len(spelt) > 1:
            return {"error": f"the address this board was found at names it in more than one "
                             f"language ({', '.join(spelt)}), and ADP lists a career centre's "
                             f"postings in each apart: put the board on file in the language "
                             f"they hire in. Nothing was written."}
        if spelt and spelt[0] != block.get("ref"):
            block = dict(block, ref=spelt[0])
    # (read, then asked whose it is: one request for the readers that keep
    # what they read whole - a Jobvite feed, a TriNet Hire list, a JobScore
    # feed - ats.one_ask_a_board; blind review of 2026-11-24)
    # (never a board on a site that refused the crawler: desk_refusal, 2026-12-25)
    held = desk_refusal(cid, block=block, companies=companies)
    if held:
        return dict(desk_refused_answer(held), error=f"Not accepted: the board was not checked, "
                    f"{desk_skipped(held)}. {held[:1].upper()}{held[1:]}. Nothing was asked and nothing was "
                    f"written (owner, 2026-12-25: \"comply with cloudflare\").")
    with ats.one_ask_a_board():
        ok, detail = add_company.verify(block)
        said = verify_boards.board_says(block["type"], block["ref"]) if ok else None
    if not ok:
        return {"error": f"the board no longer reads: {detail}"}
    who = verify_boards.judge(c, said)
    if who["verdict"] == "MISMATCH" and not body.get("force"):
        return {"error": f"{who['why']}. If they were acquired, record the "
                         f"parent first - otherwise this reports somebody "
                         f"else's requisitions as {c['name']}'s."}
    c["ats"] = {"type": block["type"], "ref": block["ref"]}
    # (a probe that states several names - AWS's rows state five Amazon entities - names no one
    # owner: its first name by sort order is an arbitrary one of them, and board_owner is
    # published on the card)
    if said.get("name") and said["name"].lower() != c["name"].lower() \
            and len(said.get("names") or [said["name"]]) <= 1:
        c["board_owner"] = said["name"]
    err = validate(companies)
    if err:
        return {"error": err}
    bad = save_companies(companies, "board-proposal",
                         why or f"accepted the {block['type']} board found in "
                                f"{c['name']}'s careers page",
                         by=(body.get("by") or "owner"))
    if bad:
        return {"error": bad}
    bad = _rule_board_proposal(cid, True, why, body.get("by") or "owner")
    if bad:
        return {"error": f"the board is wired, and the ruling was refused: {bad}"}
    return {"ok": True, "message": f"{c['name']} now reads from "
                                   f"{block['type']} \u2014 {detail}."}


def _sweep_state(conf_row: dict) -> tuple:
    """Has this floor been read, and how do we know? (state, evidence).

    THREE RECORDS OF THE SAME FACT, and none of them wrote the others. The
    board said eleven conferences were swept; forty had been. `swept: true`
    is an old hand flag on twelve rows, `sweep: {...}` is a capture record on
    thirteen OTHERS - zero overlap between them - and twenty-eight staged
    files in conference_intake/staged sit beside both. Every one of those
    staged captures had landed: each has companies on the board. Nothing was
    lost, the bookkeeping simply never caught up.

    So this asks the question once, from all three, and the queue counts what
    is actually true rather than what one flag happens to say.
    """
    tag = conf_row.get("event_tag") or ""
    if conf_row.get("sweep"):
        s = conf_row["sweep"]
        return ("swept", f"captured {s.get('captured')} on {s.get('swept_on')}, "
                         f"{s.get('govtech')} judged govtech")
    if conf_row.get("swept"):
        return ("swept", "marked swept by hand, before capture records existed")
    slug = re.sub(r"[^A-Za-z0-9]+", "_", tag)
    raw = DATA / f"exhibitors_{slug}.json"
    if raw.exists():
        try:
            d = json.loads(raw.read_text())
        except json.JSONDecodeError:
            d = {}
        names = d.get("exhibitors") or []
        if d.get("quality") == "menu":
            return ("menu", f"{len(names)} names read, and they are the "
                            f"association's own navigation - not a floor")
        if names:
            return ("swept", f"{len(names)} names captured, graded "
                             f"{d.get('quality')}")
        # A REFUSAL IS A RESULT, AND THE QUEUE HAS TO SEE IT. sweep_exhibitors
        # stages `found: false` with the reason it refused, and this read only
        # a file WITH names - so four rows that had been swept and honestly
        # refused kept coming back as "ready", inviting the same fetch against
        # the same wrong url forever. The dismissals file exists so a queue
        # stops re-asking what somebody settled; this is the machine's own
        # version of that, and the reason travels with it so the next reader
        # knows what was tried rather than guessing.
        # BLOCKED FIRST, because the two are different facts and the file is
        # explicit about it: `blocked` means somebody tried and the SITE
        # refused us - a 403, a cookie wall, a host that answers everything -
        # and belongs on a manual worklist. `wrong_url` means we fetched fine
        # and what came back was not a floor. Checking the staged refusal
        # first collapsed all six blocked rows into wrong_url and lost the one
        # thing that tells you which of the two a person can actually fix.
        if d.get("found") is False and (d.get("note") or d.get("why")):
            if conf_row.get("sweep_blocked"):
                return ("blocked", conf_row["sweep_blocked"])
            return ("wrong_url", str(d.get("note") or d.get("why")))
    if conf_row.get("sweep_blocked"):
        return ("blocked", conf_row["sweep_blocked"])
    if conf_row.get("exhibitor_url"):
        return ("ready", "")
    return ("no_directory", "")


def q_sweeps(companies, board) -> list:
    """Which conference floors are still unread, and what each one needs.

    Ordered by how big the floor is, because this list is worked by floor -
    one afternoon on WEFTEC is worth a week of small ones - and not
    alphabetically or by how recently we looked.
    """
    conf = read("conferences.json", {}).get("conferences") or []
    tagged = {}
    for o in board.get("organizations", []):
        for t in (o.get("conferences") or ([o["conference"]] if o.get("conference") else [])):
            tagged[t] = tagged.get(t, 0) + 1
    out = []
    for c in conf:
        tag = c.get("event_tag")
        if not tag:
            continue
        state, why = _sweep_state(c)
        if state == "swept":
            continue                      # done is not a queue item
        if is_dismissed("sweeps", tag):
            continue
        out.append({
            "id": tag, "conference": c.get("conference") or tag,
            "kind": state, "says": why,
            "url": c.get("exhibitor_url") or c.get("url"),
            "site": c.get("url"),
            "fetchability": c.get("fetchability"),
            "approx": c.get("approx_count"),
            "on_board": tagged.get(tag, 0),
            "dates": c.get("dates"), "city": c.get("city"),
            "department": c.get("department"),
        })
    # biggest floor first; an unknown size sorts last rather than as zero
    out.sort(key=lambda r: -(r.get("approx") or 0))
    return out


_FLOOR_FILE = re.compile(r"^exhibitors_[A-Za-z0-9_]+\.json$")


# What a held floor name's row says on the desk. NOT the reads trail's sentence ("held
# for a person"), which reads, beside "a name a reader took for a person is never
# listed here", as though the name were a person's (review, 2026-12-22).
FLOOR_HELD_SAYS = ("Both readers agreed, but at least one was not highly confident. Only high "
                   "lands by your rule, so it is held for you: not on the board.")


def q_floornames(companies, board) -> list:
    """Floor names the Sunday scrub HELD because both readers agreed - a company
    (vendor, supplier or agency) or not a company - but not at high confidence
    (scrub_floors.FLOOR_MEDIUM = "hold"; the owner's 2026-12-22 answer: "show me
    them now and put something on admin board that flags it"). Nothing here lands:
    the name stays unsure on its floor, and a dismissal only hides the row.

    Read from the reads trail (data/conference_intake/reads/*.json), the record
    scrub_floors' door wrote: code "held_medium", or, for a record written before
    the code was kept, the held_medium sentence with the agreed verdict beside it.
    Never a person's record (kept as a code, name_sha, never turned back into a
    name), and only while the floor's own entry still carries that same unsure
    reading, so a name ruled since drops out. The two arguments are unused."""
    import conference_intake as ci
    import scrub_floors as sf
    medium_why = sf.HELD["held_medium"]
    gone = dismissed().get("floornames", {})
    floors: dict = {}
    out = []
    for p in sorted((DATA / "conference_intake" / "reads").glob("*.json")):
        try:
            recs = json.loads(p.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        for r in recs if isinstance(recs, list) else []:
            if not isinstance(r, dict) or r.get("verdict") != "unsure":
                continue
            if r.get("person") or r.get("name_sha") or not isinstance(r.get("name"), str):
                continue
            if not (r.get("code") == "held_medium"
                    or (not r.get("code") and r.get("why") == medium_why and r.get("held"))):
                continue
            f = r.get("file")
            if not (isinstance(f, str) and _FLOOR_FILE.match(f)):
                continue
            if f not in floors:
                try:
                    d = json.loads((DATA / f).read_text())
                except (OSError, json.JSONDecodeError):
                    d = {}
                d = d if isinstance(d, dict) else {}
                floors[f] = (d, {ci.norm(e.get("name")): e for e in d.get("exhibitors") or []
                                 if isinstance(e, dict)})
            d, names = floors[f]
            k = ci.norm(r["name"])
            read_now = (names.get(k) or {}).get("read") or {}
            if read_now.get("verdict") != "unsure" or read_now.get("by") != r.get("by"):
                continue
            rid = f"{f}|{k}"
            if rid in gone:
                continue
            out.append({"id": rid, "name": r["name"], "conference": d.get("conference") or r.get("event") or f,
                        "event": r.get("event") or d.get("event_tag"), "file": f, "floor_url": d.get("source_url"),
                        "agreed": r.get("held"), "readers": r.get("readers"), "confidence": r.get("confidence"),
                        "says": FLOOR_HELD_SAYS, "by": r.get("by"), "on": r.get("on")})
    out.sort(key=lambda x: (str(x["conference"]), str(x["name"]).lower()))
    return out


# What a public medium-confidence date's row says on the desk (the owner, 2026-12-22,
# asked whether the 14 such rows should come down: "leave the 14 up, flag them on admin").
SITE_MEDIUM_SAYS = ("On the public site at medium confidence: a reader rated this date medium when it "
                    "landed in an earlier hand round, before only high landed. You said leave it up and "
                    "flag it. A later Sunday read at high, or your own date in Conference dates, replaces it.")


def q_sitemedium(companies, board) -> list:
    """Conference dates ON THE PUBLIC SITE at medium confidence: data/conferences.json
    rows whose dates_confidence is "medium", landed in hand rounds before the scrub
    held medium (scrub_dates.DATES_MEDIUM). The owner, 2026-12-22: "leave the 14 up,
    flag them on admin". So they stay public and are listed here, each with its dates,
    city and the page they came from. Nothing here edits conferences.json; "Seen" only
    hides the row. A row read again at high, or set by the owner, drops out by itself
    (its confidence is no longer "medium"). The two arguments are unused."""
    gone = dismissed().get("sitemedium", {})
    out = []
    for c in read("conferences.json", {}).get("conferences") or []:
        if not isinstance(c, dict) or c.get("dates_confidence") != "medium":
            continue
        tag = c.get("event_tag") or c.get("conference")
        if not isinstance(tag, str) or not tag or tag in gone:
            continue
        out.append({"id": tag, "conference": c.get("conference") or tag, "event": tag,
                    "dates": c.get("dates"), "city": c.get("city"),
                    "source": c.get("dates_source") or c.get("url"), "checked": c.get("dates_checked_on"),
                    "says": SITE_MEDIUM_SAYS})
    out.sort(key=lambda x: str(x["conference"]).lower())
    return out


def _q_calendar(companies, board) -> list:
    """The conference-date queue, in the shape every other queue here takes.

    It reads data/conferences.json rather than companies or the board, so the
    two arguments are unused - kept so QUEUES stays one uniform table that a
    caller can iterate without special cases.
    """
    import conference_dates as cdates
    return cdates.q_calendar()


def act_conference_date(body: dict) -> dict:
    """Rule on one conference's date.

    THE CALENDAR IS THE ONE PART OF THIS BOARD THAT ROTS ON A CLOCK. A company
    that stops hiring is still a true row; a conference that happened last
    month and still shows a date is a page telling somebody to book a flight
    to an event that is over. State Healthcare IT Connect has been in that
    state for 190 days.

    Four outcomes, and they are four different facts:

      SET          a date, given by a person and parsed before it is stored.
                   conference_dates refuses to read a date off an event page
                   on purpose - measured, the three pages that yielded one all
                   yielded another event's - so a real date can only ever
                   arrive this way.
      UNANNOUNCED  checked, and they have not published one. A real answer,
                   and the reason the calendar can say so instead of leaving a
                   gap a reader has to interpret.
      ENDED        the event does not run any more.
      OK           the date on file is right and the flag was noise. Changes
                   nothing and stops the row being asked about again.

    NOTHING HERE EDITS conferences.json. The ruling is appended to its own
    file and `conference_dates.py --apply` folds it in, which is the same
    division the web admin uses: a bug in the recording half must not be able
    to corrupt the catalogue.
    """
    import conference_dates as cdates
    tag = (body.get("id") or "").strip()
    outcome = (body.get("outcome") or "").strip()
    dates = (body.get("dates") or "").strip()
    why = (body.get("why") or "").strip()
    by = body.get("by") or "owner"
    if not tag:
        return {"error": "which event?"}
    try:
        rec = cdates.rule(tag, outcome, dates, why, by=by)
    except ValueError as e:
        return {"error": str(e)}
    # Journalled through the same path every other decision file uses, so this
    # is undoable like the rest.
    err = save_decisions("conference_date_rulings.json", cdates.rulings(),
                         "conference-date", why or f"{tag}: {outcome}", by=by)
    if err:
        return {"error": err}
    msg = {"set": f"{tag} is now {rec['dates']}",
           "unannounced": f"{tag} has no date announced yet",
           "ended": f"{tag} no longer runs",
           "ok": f"{tag} keeps the date on file"}[outcome]
    return {"ok": True, "message": msg + ". Run `python3 scripts/"
                                         "conference_dates.py --apply` to "
                                         "fold it into the catalogue."}


def act_acquisition_ruling(body: dict) -> dict:
    """Rule on a board that looks like it belongs to a parent company.

    The Acquisitions queue has been READ-ONLY since it was built: 74 rows
    carrying real evidence, scripts/acquisitions.py holding a rule() nothing
    called, and acquisition_rulings.json never once written. A queue you can
    read and not answer only grows, and every sweep re-proposes what you
    already looked at - which is how somebody learns to stop opening a tab.

    Three outcomes, and they are genuinely different decisions, not three
    words for "handled":

      UNWIRE - the board is entirely the parent's and none of it is theirs.
      Prepared's greenhouse board is Axon's: 502 postings, every one stamped
      company_name "Axon". The company goes back to having no board, which is
      honest, and refresh stops reporting a parent's requisitions as theirs.

      KEEP AND LABEL - the board really does carry this company's roles among
      others. Nothing is unwired; board_owner is recorded so the card can say
      "these roles are posted on Axon's board, who acquired them, and some may
      not be Prepared roles". True, and more useful than either silence or
      deletion.

      NOT AN ACQUISITION - the slug is just odd. Vision Government Solutions
      uses "vgsi"; that is their own shorthand and nothing is wrong.

    Recording which one it is stops the next sweep asking, because
    find_embedded_ats and the audit both read the refusals back.
    """
    import acquisitions
    cid = (body.get("id") or "").strip()
    outcome = (body.get("outcome") or "").strip()
    parent = (body.get("parent") or "").strip()
    why = (body.get("why") or "").strip()
    by = (body.get("by") or "owner").strip()
    if outcome not in ("keep", "unwire", "not_acquired"):
        return {"error": "outcome must be keep, unwire or not_acquired"}
    companies = read_companies()
    c = next((x for x in companies if x["id"] == cid), None)
    if c is None:
        return {"error": "no such company"}

    # UNWIRE and KEEP both make a claim about who owns the board, and a claim
    # about ownership with no name attached cannot be checked by anybody later.
    if outcome in ("keep", "unwire") and not parent:
        return {"error": "name the company whose board this is - a ruling that "
                         "says 'someone else' cannot be checked later"}

    msg = ""
    if outcome == "unwire":
        was = c.get("ats") or {}
        c["ats"] = {"type": "unknown", "ref": None}
        c["ats_note"] = (f"unwired {dt.date.today().isoformat()}: the "
                         f"{was.get('type')} board {was.get('ref')!r} is "
                         f"{parent}'s, not {c['name']}'s"
                         + (f" - {why}" if why else ""))
        c["board_owner"] = parent
        err = validate(companies)
        if err:
            return {"error": err}
        bad = save_companies(companies, "acquisition-unwire",
                             why or f"{c['name']}'s board is {parent}'s",
                             by=by)
        if bad:
            return {"error": bad}
        msg = (f"{c['name']} no longer reads from {parent}'s board. It has no "
               f"board on file again, which is the honest state.")
    elif outcome == "keep":
        c["board_owner"] = parent
        if not (c.get("parent") or "").strip():
            c["parent"] = parent
        err = validate(companies)
        if err:
            return {"error": err}
        bad = save_companies(companies, "acquisition-keep",
                             why or f"{c['name']}'s roles are on {parent}'s "
                                    f"board among others", by=by)
        if bad:
            return {"error": bad}
        msg = (f"kept. {c['name']}'s card will say its roles are posted on "
               f"{parent}'s board and that some may not be theirs.")
    else:
        msg = f"noted: {c['name']}'s slug is just their own shorthand."

    acquisitions.rule(cid, outcome, parent, why, by)
    return {"ok": True, "message": msg}


def act_vendor_scope_all(body: dict) -> dict:
    """Rule a family of horizontal vendors in one go.

    Takes the NAMES the person was actually shown, not a pattern. A pattern
    would sweep in the ones that look alike and are not: "payments" matches
    Kipu Health and Clio, and ruling those out on a regex is the invisible,
    permanent error this whole repo is built around.
    """
    names, call = body.get("names") or [], body.get("call")
    if isinstance(names, str) or not isinstance(names, list) \
            or not all(isinstance(n, str) and n.strip() for n in names):
        # a bare string iterates per CHARACTER and writes a junk ruling for
        # each - permanent, because rulings are never re-asked
        return {"error": "names must be a list of company names"}
    if not names or call not in ("in", "sled", "out"):
        return {"error": "need names and a call of in, sled or out"}
    d = read("vendor_scope_decisions.json", {})
    # one stamp for the whole bulk, because it WAS one decision - stamping
    # each row at its own microsecond would let a sitting boundary fall in
    # the middle of a single click
    stamp = now()
    n = 0
    for name in names:
        k = _vkey(name)
        if k in d:
            continue
        # why stays null when nobody typed one. It used to be filled in with
        # "bulk ruling on <theme>", which the why-coverage meter then counted
        # as a reason - the craft signal writing its own evidence. What the
        # theme was is already recorded in `saw`, where it belongs: that is
        # what the person was shown, not what they said about it.
        d[k] = {"call": call, "name": name, "on": dt.date.today().isoformat(),
                "at": stamp,
                "by": (body.get("by") or "owner").strip(),
                "why": (body.get("why") or "").strip() or None,
                "bulk": True, "saw": {"theme": body.get("theme")}}
        n += 1
    bad = save_decisions("vendor_scope_decisions.json", d, "vendor-scope-all",
                         why=(body.get("why") or ""),
                         by=(body.get("by") or "owner"),
                         force=bool(body.get("force")))
    if bad:
        return {"error": bad}
    said = {"in": "added as full companies",
            "sled": "added, public-sector roles only",
            "out": "left off the board"}[call]
    return {"ok": True, "message": f"{n} vendor(s) {said}"}


END_STATE = {
    "miscategorized": "Clean shelves",
    "vendors": "Scope settled",
    "duplicates": "One record per vendor",
    "boards": "Every door mapped",
    "websites": "Every name reachable",
    "blocked": "Every wall retried",
}

# The queues a belt is allowed to run. Deliberately short.
#
# A belt hands you one item at a time and prepares the next, which is the
# right grip for a question you can answer from what is on the card. It is
# the WRONG grip for the acquisitions queue - where the whole job is deciding
# whether a slug belongs to a parent company, and being handed the next one
# is pressure to stop reading - and for the rows where the guesser has
# nothing to propose, which need the description read rather than a proposal
# checked. Those stay a list, on purpose. A counter there would buy speed
# with accuracy, and accuracy is the only thing this tool sells.
BELT_QUEUES = ("miscategorized", "vendors")

# Queues where the person is shown a machine PROPOSAL rather than a blank
# form. Only these can have an agree-rate, because only these have something
# to agree with.
PROPOSAL_QUEUES = ("miscategorized",)

# WHAT MAKES AN AGREE-RATE A MEASUREMENT.
#
# This used to be one number - `ruled >= 40` - and an adversarial review
# broke it in three and a half seconds: 49 accepts straight down the belt, no
# card read, no reason typed, and the admin reported a 100% agree-rate at
# high, medium AND low confidence, declared itself measured, and opened the
# CSV export. A COUNT CANNOT TELL READING FROM CLICKING. That is not a bug in
# the threshold, it is the wrong kind of evidence, and raising 40 to 400 would
# have made the attack take thirty seconds instead of three.
#
# So a count is now necessary and nowhere near sufficient. Two more conditions
# stand beside it, and neither of them is bought with volume:
#
# PACE. A ruling is CONSIDERED only if at least READ_SECONDS passed since the
# previous one. This is measured from the timestamps the server writes itself,
# not from anything the page reports, so no client can flatter it. A fast
# ruling is not punished and not deleted - it simply is not evidence that the
# card was read, which is the honest treatment of it. Forty-nine rulings in
# 3.5 seconds contribute one considered ruling, not forty-nine.
#
# DISSENT. At least MIN_DISSENT of those considered rulings must have OVERRULED
# the proposal. An unbroken run of agreement is exactly what blind accepting
# looks like, so it cannot be the evidence that the guesser is good; it is a
# record of one behaviour that happens to be consistent with two very
# different explanations. This is a floor on evidence and must never be shown
# as a target - the UI never counts down to it, because "disagree four more
# times" is an instruction to file four companies wrongly.
MEASURED_AT = 40

# Twelve seconds to read a company name, a one-line description, a proposed
# sector and category, and the evidence line under it, then decide. Chosen to
# be beatable by an attentive person on an easy row and not by a person
# holding a key down; it is a floor on plausibility, not a target pace.
READ_SECONDS = 12

# Five, not one: a single overrule can be a mis-key. Five is somebody who has
# been arguing with this guesser.
MIN_DISSENT = 5


# What an absent half of a proposal looks like once something has formatted
# it into a string. Python writes None, JavaScript writes null or undefined,
# and both arrive here as "null / null" - a pair that would otherwise pass a
# naive "/ is present" test and be scored as a proposal the guesser never
# made. This is the same rule as everywhere else in the repo: an unknown is
# reported as an unknown, never converted into a verdict.
_NULLISH = {"", "none", "null", "undefined", "nan"}


def _seen_proposal(rec: dict) -> str | None:
    """The proposal a ruling record says the person was actually shown.

    Returns None for anything that is not a real "Sector / Category" pair.
    A ruling made with no proposal on screen is not evidence about the
    guesser in either direction, and counting it as a disagreement would
    read as the guesser being wrong when it never spoke.
    """
    saw = (rec or {}).get("saw") or {}
    p = saw.get("proposed")
    if not isinstance(p, str) or "/" not in p:
        return None
    left, _, right = p.partition("/")
    if left.strip().lower() in _NULLISH or right.strip().lower() in _NULLISH:
        return None
    return p.strip()


def agree_rate() -> dict:
    """How often the person takes the placement the machine proposed.

    This number does not exist yet, and that is the point. Every wrong-bucket
    row carries a proposal from an earlier AI pass; zero have ever been ruled
    on. So the queue is not "review the AI's work", it is the measurement
    that tells us whether the AI's work was worth reviewing - and it has to
    be visible from the FIRST ruling, next to the confidence label it is
    testing, or the confidence label is just a word.

    Split by the guesser's own confidence, because "72% agreed" hides the
    only interesting question: whether high confidence means anything. And
    MEASURED per band rather than in total, for the same reason: forty medium
    rulings say nothing about what "high" is worth, so they must not be
    allowed to unlock a one-key ruling on a high-confidence card.

    Nothing here is derived from a stored verdict - it is recomputed from what
    the record says the person saw, what they chose, and WHEN the server wrote
    it down, so a client cannot flatter any of it.
    """
    seen = []          # (when|None, confidence, agreed?)

    def tally(prop: str, chose: str, conf: str, at) -> None:
        seen.append((_ts(at), (conf or "unstated"), chose == prop))

    for rec in read("placement_rulings.json", {}).values():
        # A BATCH-RULED RECORD IS NOT AN AGREEMENT. A batch takes the
        # proposal on every row, and the person read a sample, not the
        # row: counting those would hand the guesser an agree-rate of 100%
        # it never earned (scripts/desk.py; check_admin_game).
        if not isinstance(rec, dict) or rec.get("via"):
            continue
        prop = _seen_proposal(rec)
        if not prop:
            continue
        tally(prop, f"{rec.get('sector')} / {rec.get('category')}",
              (rec.get("saw") or {}).get("confidence"), rec.get("at"))
    # "Bucket is right" is an OVERRULE, not an absence of a ruling: the
    # proposal said move it, the person looked and said leave it. Dropping
    # those would measure only the cases where the guesser was already
    # trusted, which is how a model grades itself.
    for q, _k, rec in dismissal_records():
        if q != "miscategorized" or rec.get("via"):
            continue
        prop = _seen_proposal(rec)
        was = (rec.get("saw") or {}).get("was")
        if not prop or not isinstance(was, str):
            continue
        tally(prop, was.strip(), (rec.get("saw") or {}).get("confidence"),
              rec.get("at"))

    # PACE, from the server's own clock. Records written before rulings
    # carried `at` have no timestamp: they are counted in the rate and are
    # never counted as considered, because we know they happened and do not
    # know how fast - and guessing would be the invention this file refuses.
    #
    # Walked RECORD by record, not timestamp by timestamp. Marking the
    # timestamps that follow a long-enough gap and then testing membership
    # scores every ruling that shares a second with a considered one as
    # considered too - and `at` has one-second resolution, so 26 rulings
    # hammered out in the same second all inherit the first one's credit.
    # Forty-one blind accepts came back with three "considered" that way.
    ordered = sorted(((t, c, ok) for t, c, ok in seen if t),
                     key=lambda r: r[0])
    ruled = agreed = considered = dissent = 0
    by_conf: dict[str, list] = collections.defaultdict(lambda: [0, 0, 0, 0])
    for t, conf, ok in seen:
        ruled += 1
        agreed += ok
        row = by_conf[conf]
        row[0] += 1
        row[1] += ok
    prev = None
    for t, conf, ok in ordered:
        if prev is None or (t - prev).total_seconds() >= READ_SECONDS:
            considered += 1
            row = by_conf[conf]
            row[2] += 1
            if not ok:
                dissent += 1
                row[3] += 1
        prev = t

    def band(c: str) -> dict:
        n, ag, cons, dis = by_conf[c]
        return {"confidence": c, "ruled": n, "agreed": ag,
                "pct": round(100 * ag / n), "considered": cons,
                "dissent": dis,
                "measured": cons >= MEASURED_AT and dis >= MIN_DISSENT}

    # Why it is not a measurement, in words rather than as a countdown. A
    # number to chase is a target, and the two things being asked for here -
    # slow down, disagree when the guesser is wrong - are exactly the two
    # things nobody should do on purpose to move a bar.
    if considered >= MEASURED_AT and dissent >= MIN_DISSENT:
        why_not = None
    elif not ruled:
        why_not = ("nothing has been ruled on, so the guesser has never been "
                   "checked")
    elif considered < MEASURED_AT:
        why_not = (f"only {considered} of these {ruled} rulings were made far "
                   f"enough apart to be evidence that the card was read; the "
                   f"rest may be right and are not a measurement")
    else:
        why_not = ("not one of these rulings disagreed with the guesser, and "
                   "an unbroken run of agreement is what blind accepting "
                   "looks like too")

    order = ["high", "medium", "low", "unstated"]
    return {
        "ruled": ruled,
        "agreed": agreed,
        "considered": considered,
        "dissent": dissent,
        "pct": round(100 * agreed / ruled) if ruled else None,
        "measured": why_not is None,
        "why_not": why_not,
        "by_confidence": [band(c) for c in order if by_conf.get(c, [0])[0]],
    }


def rulings_by_queue() -> collections.Counter:
    """How many items each queue has already had a person's answer on.

    The counterpart to a queue's remaining length: a bar that fills toward a
    named end state needs both halves, and the done half only exists in the
    decision files.
    """
    done = collections.Counter()
    for fname, queue in (("vendor_scope_decisions.json", "vendors"),
                         ("placement_rulings.json", "miscategorized"),
                         ("scope_decisions.json", "scope")):
        done[queue] += sum(1 for r in read(fname, {}).values()
                           if isinstance(r, dict))
    for q, _k, _rec in dismissal_records():
        done[q] += 1
    # The rulings only the journal remembers. merge, save-website, set-board,
    # retry-board and their kin write through save_companies(), which journals
    # and touches no decision file - so the done half of four END_STATE queues
    # (duplicates, websites, boards, and every blocked retry) sat at zero no
    # matter how many rulings landed. _ruling_stamps counted those same events
    # into the day and sitting counters, and the code around _game insists the
    # two tallies must not be able to disagree; they disagreed from the start.
    # mine_only=False on purpose: this counter measures decisions made, not
    # who made them, same as the decision files above, which carry no filter.
    for _t, q, _eid in _journal_rulings(mine_only=False):
        done[q] += 1
    return done


def queue_state(name: str, left: int, done: collections.Counter | None = None
                ) -> dict | None:
    """The named end state a queue is heading for, and how far along it is.

    Queues do not go to zero, they reach a state with a title. "Clean
    shelves" is a thing a person finishes; "0 remaining" is a thing that
    merely stops.
    """
    label = END_STATE.get(name)
    if not label:
        return None
    d = (done if done is not None else rulings_by_queue()).get(name, 0)
    return {"queue": name, "name": label, "done": d, "left": left,
            "pct": round(100 * d / (d + left)) if (d + left) else 100}


# --- no unlocks, and why --------------------------------------------------
#
# There were two: CSV export and an API key, opened by a board-health
# threshold. An adversarial review defeated every gate protecting them, in
# fifteen distinct ways. The cheapest was one call to the bulk vendor path -
# 243 names, zero seconds, 240 rulings written, health 58 to 83, unlock open.
# Others needed nothing more than the single character "x" as a reason.
#
# The reason they are all defeatable is structural rather than a bug to patch:
# the server gated on facts THE CLIENT SUPPLIED. confidence, proposed and by
# are all posted by whoever is calling, so the confidence band that opened the
# one-key ruling was whatever the caller typed, and excluding agent writes was
# an honour system anybody could opt out of by omitting a field.
#
# That could be fixed - derive every gated fact from the proposal the server
# itself served, never from the reply. It was not fixed, because on a
# two-person team the thing being defended against is the owner, and hardening
# a lock against its own key is an arms race with no winner and a real cost in
# code nobody can follow.
#
# So the unlocks are gone and the capabilities are simply capabilities. What
# survived the review is the honest half, and it is the half CLAUDE.md argued
# for in the first place: named end states, personal bests against your own
# past, and the why-coverage craft signal. None of those hand out a prize, so
# none of them are worth gaming.

def unlocks(health: dict) -> list:
    """Nothing is gated. Kept as a function returning [] so callers and the
    page do not have to change shape, and so the reasoning above stays next to
    the thing it explains."""
    return []


# --- the CSV the unlock hands over ---------------------------------------

# A leading =, +, - or @ makes a spreadsheet treat a cell as a FORMULA, and a
# company name arrives here from an outside submission. Prefixing an
# apostrophe is the one fix that survives a round trip through Excel and
# Sheets both; quoting alone does not.
_FORMULA = re.compile(r"^[=+\-@\t\r]")

CSV_COLUMNS = ["id", "name", "sector", "category", "also", "website",
               "hiring_status", "open_roles", "ats_type", "ats_ref",
               "year_founded", "location", "vendor_type", "checked"]


def _cell(v) -> str:
    s = "" if v is None else str(v)
    return "'" + s if _FORMULA.match(s) else s


def board_csv(companies, board) -> str:
    """The board as a spreadsheet, out of the same records the site reads.

    Every column is a stored fact. Nothing is estimated, inferred or filled
    in: an unknown founding year is an empty cell, not a guess, because a
    blank reads as "we do not know" and a number reads as "we checked".
    """
    live = {o["id"]: o.get("open_roles", 0)
            for o in board.get("organizations", [])}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLUMNS)
    for c in sorted(companies, key=lambda x: (x.get("name") or "").lower()):
        h = c.get("hiring") or {}
        a = c.get("ats") or {}
        also = "; ".join(f"{x.get('sector')} / {x.get('category')}"
                         for x in (c.get("also") or []))
        w.writerow([_cell(x) for x in (
            c.get("id"), c.get("name"), c.get("sector"), c.get("category"),
            also, c.get("website"), h.get("status"), live.get(c.get("id"), 0),
            a.get("type"), a.get("ref"), c.get("year_founded"),
            c.get("location"), c.get("vendor_type"), h.get("checked"))])
    return buf.getvalue()


# --- the end-of-shift receipt --------------------------------------------

SITTING_GAP = 4 * 3600      # same four hours sessions() uses


def _ts(v) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None


# Journal actions that ARE somebody answering a queue and are recorded in no
# decision file, so the journal is the only place they can be counted from.
#
# "place" is deliberately absent: act_place journals under that name AND
# writes placement_rulings.json, so counting it here would report every
# wrong-bucket ruling twice. "move" IS here, because a Sort-board drag is a
# real ruling with no other record - which is exactly why act_move takes the
# journal name as an argument. Everything else the journal holds - patch,
# cleanup, undo, reopen, restore-name, admin - is an edit or housekeeping,
# not an answer to a question somebody was asked.
# The value is the queue the ruling answers, because the receipt draws that
# queue's bar and a ruling filed against the wrong queue would move a bar
# nothing moved. "also" and "move" answer no single queue tab, so they are
# named for the work rather than mapped onto one.
JOURNAL_RULINGS = {
    "set-founded": "founded", "confirm-founded": "founded",
    "identity-ruling": "review", "resolve-submission": "submissions",
    "set-board": "boards", "retry-board": "boards", "posts-at": "boards",
    "save-website": "websites", "merge": "duplicates",
    "also": "placement", "also-remove": "placement", "also-promote": "placement",
    "move": "placement",
    # A SITTING SPENT ACCEPTING WRITE-UPS COUNTED AS NOTHING. Proposal rulings
    # were journalled under these actions and none was in this map, so 32 of
    # the owner's rulings reached no sitting count, receipt, best or meter.
    "proposal-accept": "proposals", "proposal-reject": "proposals",
    "board-proposal": "boardfound", "proposal-board": "boardfound",
}


def _is_person(by: str | None) -> bool:
    """Was this written by the person, or by something automated.

    An agent put 86 set-founded writes into the live companies.json in one
    night, and every screen in this admin counted them as the owner's own
    work: 92 "rulings", a best sitting of 84. A count of somebody else's
    typing is not a personal best, and reporting it as one is the same
    dishonesty as an invented denominator wearing a friendlier face.
    """
    # NOT "anything that does not start with agent". Journal authors on file
    # include claude-sonnet-5:write-profiles, capture, capture-extension,
    # site-identity and "transit run ..., applied by Claude" - none of them a
    # person, all of them counted as the owner's rulings under "Last rulings"
    # and in the sitting receipt. A person is the owner, or a handle the
    # Users board granted; a web ruling arrives as "web:<handle>".
    who = str(by or "owner").strip().lower()
    if who.startswith("web:"):
        who = who[4:]
    if who == "owner":
        return True
    return who in {h.lower() for h in read_users()}


def _ruling_stamps(mine_only: bool = True) -> list[tuple[dt.datetime, str]]:
    """(when, which queue) for every ruling that recorded a full timestamp.

    Rulings have always carried a DATE, which is the right grain for "how
    many did you do this month" and the wrong grain for "what did this
    sitting change" - a sitting is not a day and two sittings can share one.
    So rulings now also carry `at`. Records written before that field
    existed have no `at` and are simply not attributed to a sitting, which
    is the honest treatment: we know they happened, we do not know when.

    This is the ONE definition of "a ruling" in this file. sessions(), the
    receipt and the sitting counter all read it, so they cannot disagree
    about what they are counting - which they did: the header said "133 this
    sitting" from the journal while the meter beside it said "23% of your
    rulings say why" from the decision files, two denominators telling one
    story.
    """
    out = []
    for fname, queue in (("vendor_scope_decisions.json", "vendors"),
                         ("placement_rulings.json", "miscategorized"),
                         ("scope_decisions.json", "scope")):
        for rec in read(fname, {}).values():
            # a batch is ONE ruling, counted below, not one per record
            if not isinstance(rec, dict) or rec.get("via"):
                continue
            if mine_only and not _is_person(rec.get("by")):
                continue
            t = _ts(rec.get("at"))
            if t:
                out.append((t, queue))
    for q, _k, rec in dismissal_records():
        if rec.get("via"):
            continue
        if mine_only and not _is_person(rec.get("by")):
            continue
        t = _ts(rec.get("at"))
        if t:
            out.append((t, q))
    for t, queue, _eid in _journal_rulings(mine_only):
        out.append((t, queue))
    import desk
    for r in desk.batch_rulings():
        t = _ts(r.get("at"))
        if t and (not mine_only or _is_person(r.get("by"))):
            out.append((t, r.get("queue")))
    return sorted(out)


def _undone_ids(rows: list) -> set:
    """The journal entries an undo has taken back and nothing has put back,
    each named WHOLE (journal.entry_key: its id and its at) - one id can
    name two entries once a publish carries the desk's and main's same-day
    ids into one journal, and keyed by the bare id an undo of one marked
    both taken back (2026-11-25 fifth review). Walked newest first, so an
    undo that was itself undone (admin_undo.py --undo on an undo) cancels
    nothing."""
    import journal
    targets = dict(journal.undo_targets(rows))
    undone: set = set()
    for i in range(len(rows) - 1, -1, -1):
        if i in targets and journal.entry_key(rows[i]) not in undone:
            undone.add(targets[i])
    return undone


# Actions that are a ruling only when a person makes them at the desk: the
# CLI lands write-ups in hundreds after a gate review, and those were never
# counted as rulings; the desk lands one, read on the card (2026-10-24).
DESK_RULINGS = {"promote-profiles": "profiles"}


def _ruling_queue(r: dict) -> str | None:
    """Which queue a journal entry is a ruling of, or None."""
    action = r.get("action")
    queue = JOURNAL_RULINGS.get(action) or (DESK_RULINGS.get(action) if r.get("desk") else None)
    # a write-up accepted or rejected is a Write-ups ruling, not a generic
    # agent proposal: the record keys say the kind
    if queue == "proposals":
        keys = list((r.get("changes") or {}).keys())
        if keys and all(str(k).startswith("profile:") for k in keys):
            return "profiles"
    return queue


def _journal_rulings(mine_only: bool = True) -> list[tuple[dt.datetime, str, str]]:
    """(when, queue, journal id) for the rulings only the journal remembers."""
    import journal
    out = []
    rows = journal._entries()
    # AN UNDONE RULING IS NOT A RULING. A decision-file ruling leaves its file
    # when it is undone, so it drops out of _ruling_stamps by itself; one only
    # the journal remembers would have gone on counting (the shift's Undo
    # made this reachable in one keystroke, 2026-10-24). Walked newest first,
    # so an undo that was itself undone (admin_undo.py --undo on an undo)
    # cancels nothing: the ruling it reversed is in force again.
    undone = _undone_ids(rows)
    # ONE DESK REQUEST IS ONE RULING. Approving a submission journals the
    # company and the submission, correcting a year journals set-founded and
    # confirm-founded: two entries, one ruling. do_POST stamps every entry a
    # request writes with the request's first (same_ruling_as), and a stamp
    # is counted once.
    counted: set = set()
    for r, one in zip(rows, journal.ruling_keys(rows)):
        queue = _ruling_queue(r)
        if not queue or journal.entry_key(r) in undone:
            continue
        if one in counted:
            continue
        counted.add(one)
        if mine_only and not _is_person(r.get("by")):
            continue
        t = _ts(r.get("at"))
        if t:
            out.append((t, queue, r.get("id")))
    return out


def receipt() -> dict:
    """What this sitting actually changed, in the units the work was done in.

    Not a score and not a congratulation. Every line is a difference between
    two states we can both observe, and a line we cannot derive is left out
    rather than approximated - a receipt that rounds is a receipt nobody
    reads twice.

    Two lines used to add up to more than happened. "55 stamped" and "133
    edits to company records" stood one above the other as though they were
    separate piles, but every one of the 55 rulings also wrote a journal
    entry, so the 55 sat INSIDE the 133 and the receipt read as 188. Both
    counts are real; what was wrong was the arrangement. The nesting is now
    stated - `edits` is the total and `stamped` is the part of it that
    carried somebody's judgment - and anything an agent wrote is counted
    separately as exactly that, rather than silently added to the owner's
    evening.
    """
    import journal
    entries = [r for r in journal._entries() if _ts(r.get("at"))]
    stamps = _ruling_stamps()
    times = sorted([_ts(r["at"]) for r in entries] + [t for t, _ in stamps])
    if not times:
        return {"open": False}
    # the last run of activity with no gap longer than four hours. Same
    # boundary sessions() uses, over a wider set of events: a sitting spent
    # ruling vendors leaves nothing in the journal at all.
    start = times[0]
    for i in range(1, len(times)):
        if (times[i] - times[i - 1]).total_seconds() > SITTING_GAP:
            start = times[i]

    sitting = [r for r in entries if _ts(r["at"]) >= start]
    mine = [r for r in sitting if _is_person(r.get("by"))]
    theirs = collections.Counter(str(r.get("by")) for r in sitting
                                 if not _is_person(r.get("by")))
    ruled = [(t, q) for t, q in stamps if t >= start]
    # A RUN WITH NOTHING OF THE PERSON'S IN IT IS NOT THEIR SITTING. It is still
    # reported - an agent's 30 writes must say whose they were - but flagged,
    # so the page does not head it "This sitting" a week after one agent
    # write, as if the owner had sat.
    agent_only = not mine and not ruled
    by_queue = collections.Counter(q for _, q in ruled)
    # one per undo, however many entries it reversed (undo_batch), as the
    # shift counts it
    reversed_n = len({r.get("undo_batch") or r.get("same_ruling_as") or r.get("id")
                      for r in mine if r.get("action") in ("undo", "reopen")})
    gone = _undone_ids(journal._entries())

    # Boards that went from "nothing we can read" to a real one, taken from
    # the journal's own before/after images rather than from a count of
    # button presses: a retry that found nothing is not a door.
    opened = []
    for r in mine:
        # a board an undo took away again is not a door this sitting opened
        if r.get("file") != "companies.json" or journal.entry_key(r) in gone:
            continue
        for cid, ch in (r.get("changes") or {}).items():
            b4 = ((ch.get("before") or {}).get("ats") or {}).get("type")
            af = ((ch.get("after") or {}).get("ats") or {}).get("type")
            if af and af != "unknown" and b4 in (None, "unknown") \
                    and cid not in opened:
                opened.append(cid)

    # read(), not read_companies(): read_companies remembers what it handed
    # out so the next write can diff against it, and a read-only report has
    # no business moving that before-image
    companies, board = read("companies.json", []), read("board.json", {})
    done_now = rulings_by_queue()
    lines = []
    # A BATCH IS ONE RULING THAT SETTLED MANY ROWS: the bar winds back by
    # the rows it landed, or a 49-row batch read "from 37% to 37%" (review,
    # 2026-11-01)
    import desk
    rows_moved = collections.Counter(by_queue)
    for b in desk.batch_rulings():
        t = _ts(b.get("at"))
        if t and t >= start:
            rows_moved[b.get("queue")] += max(0, int(b.get("landed") or 1) - 1)
    for q in ("miscategorized", "vendors"):
        n = by_queue.get(q, 0)
        if not n:
            continue
        moved = rows_moved.get(q, n)
        left_now = len(QUEUES[q](companies, board))
        now = queue_state(q, left_now, done_now)
        # a ruling moves exactly one row from left to done (a batch, the rows
        # it landed), so the state at the start of the sitting is this one
        # wound back by that many
        before = queue_state(q, left_now + moved,
                             collections.Counter({q: done_now.get(q, 0) - moved}))
        lines.append({"queue": q, "name": now["name"], "n": n,
                      "from": before["pct"], "to": now["pct"],
                      "left": now["left"]})

    return {
        "open": True,
        "agent_only": agent_only,
        "since": start.isoformat(timespec="minutes"),
        # stamped is a SUBSET of edits, and the page says so on one line.
        # They are not two piles to be added.
        "stamped": len(ruled),
        "reversed": reversed_n,
        "edits": sum(1 for r in mine if r.get("action") not in ("undo", "reopen")),
        # not the owner's work, and never folded into it again
        "by_others": [{"by": who, "n": n} for who, n in theirs.most_common()],
        "states": lines,
        "doors": opened,
        "health": board_health(companies, board).get("score"),
    }


def _game(counts: dict) -> dict:
    """The gamification layer, built strictly from ruling records.

    Three mechanics, chosen in CLAUDE.md against the owner's framework:
    quests whose reward is the product working better, personal bests
    against the user's own last 30 days, and a craft signal - why-coverage -
    because the reason on a ruling is what teaches the classifier later, and
    it is a measure of care rather than volume. Volume is deliberately never
    scored on its own: a wrong ruling is invisible and permanent here.

    WHY-COVERAGE HAS ITS OWN DENOMINATOR AND THE PAGE HAS TO SAY SO. It can
    only be computed where a typed reason has somewhere to live - the decision
    files - and that is a smaller set than "your rulings", which also includes
    the ones recorded only in the journal. Rendering "23% of your rulings say
    why" directly above "133 this sitting" told one story with two
    denominators. So this returns `why_of` as well as the percentage, and the
    page names the set it is a percentage of.

    Nothing an agent wrote is in any of these numbers. A personal best is
    personal.
    """
    per_day = collections.Counter()
    with_why = total = 0
    sources = [("vendor_scope_decisions.json", "vendors"),
               ("placement_rulings.json", "miscategorized"),
               ("scope_decisions.json", "scope")]
    # the done-per-queue tally lives in one place, because the sorties, the
    # queue headers and the receipt all draw the same bar and two of them
    # disagreeing would be invisible
    done_by_queue = rulings_by_queue()
    for fname, queue in sources:
        for r in read(fname, {}).values():
            # a batch's records all carry the batch's one why: counting them
            # would buy the meter with volume (scripts/desk.py)
            if not isinstance(r, dict) or not _is_person(r.get("by")) or r.get("via"):
                continue
            total += 1
            if (r.get("why") or "").strip():
                with_why += 1
    for _q, _k, entry in dismissal_records():
        if _is_person(entry.get("by")) and not entry.get("via"):
            total += 1
            if (entry.get("why") or "").strip():
                with_why += 1

    # The pace lines read the SAME ruling definition the sitting counter and
    # the receipt read, out of _ruling_stamps(), so "today" and "this sitting"
    # cannot disagree about what a ruling is.
    for t, _q in _ruling_stamps():
        per_day[t.date().isoformat()] += 1

    today = dt.date.today()
    days = [(today - dt.timedelta(days=i)).isoformat() for i in range(30)]
    best = max((per_day.get(d, 0) for d in days[1:]), default=0)

    # The tape: what the last few rulings were, newest first. Not a score -
    # a record of consequence, so the work reads as having caused something.
    tape = []
    for fname, verb in (("vendor_scope_decisions.json", "ruled"),
                        ("placement_rulings.json", "refiled")):
        for r in read(fname, {}).values():
            if not isinstance(r, dict) or not r.get("on") \
                    or not _is_person(r.get("by")) or r.get("via"):
                continue
            what = r.get("name") or r.get("sector")
            if verb == "refiled":
                what = f"{r.get('sector')} / {r.get('category')}"
            tape.append({"on": r["on"], "verb": verb, "what": what,
                         "call": r.get("call"), "why": r.get("why")})
    # a batch is one line on the tape, not one per record it wrote
    import desk
    for b in desk.batch_rulings():
        if b.get("on") and _is_person(b.get("by")):
            tape.append({"on": b["on"], "verb": "ruled as a batch",
                         "what": f"{b.get('landed')} rows in {LABEL.get(b.get('queue'), b.get('queue'))}",
                         "call": None, "why": b.get("why")})
    tape.sort(key=lambda t: t["on"], reverse=True)
    states = [queue_state(q, counts.get(q, 0), done_by_queue)
              for q in END_STATE
              if counts.get(q, 0) or done_by_queue.get(q, 0)]
    return {"today": per_day.get(days[0], 0), "best_30": best,
            "why_coverage": round(100 * with_why / total) if total else None,
            # the set that percentage is OF, so the page never has to guess
            "why_of": total,
            "rulings_total": total, "states": states, "tape": tape[:6]}


def floors(companies, board) -> list:
    """Per-conference progress on the capture worklist.

    The 680-company no-board pile is worked BY FLOOR - you stand on the NACo
    carpet with the extension open, not in an alphabetical list - so the
    progress that matters is per floor: of the companies we know exhibit
    there, how many now have a door we can watch. A floor with every door
    mapped is finished, and stays finished; nothing here decays.
    """
    tally = collections.defaultdict(lambda: {"mapped": 0, "left": 0})
    for c in companies:
        evs = _events(c.get("description"))
        if not evs:
            continue
        has = (c.get("ats") or {}).get("type") not in (None, "unknown")
        for ev in evs:
            tally[ev]["mapped" if has else "left"] += 1
    out = []
    for ev, t in tally.items():
        total = t["mapped"] + t["left"]
        if total < 4:            # too small to be a floor worth pacing
            continue
        out.append({"event": ev, "mapped": t["mapped"], "left": t["left"],
                    "total": total, "pct": round(100 * t["mapped"] / total)})
    # nearly-done floors first: the ones a sitting could actually finish
    out.sort(key=lambda r: (r["left"] == 0, -r["pct"] if r["left"] else 0,
                            r["left"]))
    return out


def triage(companies, board) -> dict:
    """What to work on next, and honestly how much of each pile is workable.

    Eleven tabs and two thousand items is a wall, and a wall is the thing
    people stop opening. Three facts turn it back into work:

    WHAT IT CHANGES. A wrong bucket on a company with open roles is on the
    public page; the same error on a dormant company is seen by nobody. The
    same queue can be urgent and irrelevant at once, so the recommendation
    counts the visible part separately.

    WHAT IS ACTUALLY WORKABLE. 1,033 companies have no readable board, but a
    hundred of them have no website either, so there is nothing for a person
    to open. Presenting those as pending work is how a queue teaches you to
    ignore it.

    WHAT IS ALREADY DONE. Rulings are recorded for the day they become a
    score. Until then they are the only evidence the pile is shrinking.
    """
    hiring = {o["id"]: o.get("open_roles", 0)
              for o in board.get("organizations", [])}
    counts = {k: len(f(companies, board)) for k, f in QUEUES.items()}

    # WHAT THIS SITTING HAS ALREADY DONE, per queue. "done" was written as 0
    # on every sortie, so the bar the comment beside it says "can fill" could
    # not move. This is the same definition sessions() uses: the current run
    # of person-authored ruling stamps, closed by the four-hour gap.
    done_by_queue: dict = collections.Counter()
    stamps = _ruling_stamps()
    if stamps and (dt.datetime.now(dt.timezone.utc) - stamps[-1][0]
                   ).total_seconds() <= SITTING_GAP:
        run = []
        for t, q in reversed(stamps):
            if run and (run[-1][0] - t).total_seconds() > SITTING_GAP:
                break
            run.append((t, q))
        done_by_queue.update(q for _, q in run)

    mis = q_miscategorized(companies, board)
    visible = sum(1 for r in mis if r["open_roles"])
    boards = q_boards(companies, board)
    reachable = sum(1 for r in boards if r.get("website"))
    vendors = q_vendor_scope(companies, board)
    families = collections.Counter(v["theme"] for v in vendors)
    rulable = sum(n for t, n in families.items() if t != "Everything else")

    # A sortie is scoped to what a SITTING can finish, not to the whole
    # queue. Three bars at 0-of-240 read as a mountain and kill the appetite
    # they exist to build; the same work framed as "16 of 16" is a thing you
    # close before lunch. The full queue total still shows on its tab.
    recs = []
    if visible:
        recs.append({"queue": "miscategorized", "n": visible,
                     "scope": visible, "done": done_by_queue.get("miscategorized", 0),
                     "goal": "the storefront is right",
                     "headline": f"Fix the {visible} the public can see",
                     "why": f"{visible} miscategorised companies are hiring right "
                            f"now, so they are the top rows of the public "
                            f"Companies tab. The other "
                            f"{counts.get('miscategorized', 0) - visible} are "
                            f"invisible today and can wait."})
    if families:
        top, n_top = families.most_common(1)[0]
        if top == "Everything else" and len(families) > 1:
            top, n_top = families.most_common(2)[1]
        recs.append({"queue": "vendors", "n": n_top,
                     "scope": n_top, "done": done_by_queue.get("vendors", 0),
                     "goal": f"{top} is settled",
                     "headline": f"Settle {top} in one decision",
                     "why": f"{n_top} vendors, one call. The largest family on "
                            f"the board, and the whole line leaves the queue "
                            f"with your reason on every one of them."})
    if counts.get("duplicates"):
        recs.append({"queue": "duplicates", "n": counts["duplicates"],
                     "scope": counts["duplicates"], "done": done_by_queue.get("duplicates", 0),
                     "goal": "one record per vendor",
                     "headline": f"Merge the {counts['duplicates']} duplicate pairs",
                     "why": "the whole queue is small enough to end today, and "
                            "every merge keeps the research from both sides"})
    if counts.get("submissions"):
        recs.append({"queue": "submissions", "n": counts["submissions"],
                     "scope": counts["submissions"], "done": done_by_queue.get("submissions", 0),
                     "goal": "nobody is left waiting",
                     "headline": f"Answer the {counts['submissions']} from outside",
                     "why": "a stranger submitted a company and is waiting to "
                            "see whether it landed"})

    rulings = 0
    for f in ("vendor_scope_decisions.json", "placement_rulings.json",
              "scope_decisions.json"):
        rulings += len(read(f, {}))
    return {
        "counts": counts,
        "game": _game(counts),
        "floors": floors(companies, board),
        "recommend": recs,
        "notes": [
            # boards is now website-only by construction, so the honest note is
            # about the pile's NATURE, not a second number: most of it is
            # genuinely boardless and no fetcher will ever fix it.
            f"{counts.get('boards', 0)} companies have a website and no findable "
            f"board. A field audit put 55-63% of that pile as genuinely "
            f"boardless - they hire on LinkedIn or by email - so this is the "
            f"capture extension's work, not a fetcher's.",
            f"{counts.get('blocked', 0)} more were blocked or unreachable when "
            f"probed, which is not evidence of anything; they re-probe "
            f"themselves weekly.",
            f"{counts.get('miscategorized', 0)} are in the wrong bucket; {visible} of "
            f"those are hiring, so the other {counts.get('miscategorized', 0) - visible} "
            f"are invisible to visitors today.",
        ],
        "done": rulings,
    }


# --- filtering a worklist by department -----------------------------------
#
# THE BOARD IS 2,053 COMPANIES ACROSS TEN SECTORS, and a person clearing
# queues is usually working one of them - the Police shortlists, the water
# utilities, whatever is in front of them that afternoon. Every queue count in
# the header was a whole-board number, so "180 wrong buckets" told somebody
# working Public Safety nothing about how much of it was theirs.
#
# A ROW DOES NOT ALWAYS KNOW ITS COMPANY. Eleven queues carry a company id and
# resolve exactly. Unclassified carries a posting's company NAME and resolves
# by name. Five hold rows that are not about a company on this board at all -
# a candidate vendor, a conference date, a user - and those CANNOT be filtered.
#
# What they must never do is quietly return nothing. A queue that cannot answer
# the question reports that it cannot, keeps its real count, and says so on the
# tab; a filter that silently empties a queue is the same false absence this
# project refuses everywhere else, except now it is the operator being misled.
FILTERABLE = {"profiles", "proposals", "leads", "boardfound", "founded",
              "miscategorized", "websites", "boards", "blocked", "placement",
              "acquisitions", "unclassified", "scrub", "signedoff"}


def sector_index(companies) -> tuple[dict, dict]:
    """(by id, by lowercased name) -> sector."""
    seq = companies if isinstance(companies, list) else list(companies.values())
    by_id, by_name = {}, {}
    for c in seq:
        sec = c.get("sector")
        if not sec:
            continue
        if c.get("id"):
            by_id[c["id"]] = sec
        if c.get("name"):
            by_name[c["name"].strip().lower()] = sec
    return by_id, by_name


def row_sector(row: dict, by_id: dict, by_name: dict) -> str | None:
    cid = row.get("id") or row.get("company_id")
    if cid and cid in by_id:
        return by_id[cid]
    name = row.get("company") or row.get("name")
    if name:
        return by_name.get(str(name).strip().lower())
    return None


def in_sector(name: str, rows: list, sector: str, companies) -> tuple[list, bool]:
    """(rows, filtered). filtered is False when this queue cannot answer."""
    if not sector or name not in FILTERABLE:
        return rows, False
    by_id, by_name = sector_index(companies)
    return [r for r in rows if row_sector(r, by_id, by_name) == sector], True


def coverage_split(companies, board, sector: str = "") -> dict:
    """How much of this market we can actually READ, in five honest buckets.

    scripts/coverage.py has computed this since August and nothing surfaced
    it, so the one number the admin showed about boards was a queue count -
    "722 no board found" - which says how much work is left and nothing about
    how much of the market is visible. They are different questions and the
    second is the one that decides where a night is worth spending.

    The classifier is IMPORTED from coverage.py rather than restated. Its
    buckets carry a judgement each - "blocked" is not a zero, "absent" is a
    finished state - and a second copy would drift from the definitions the
    CLI prints, which is how a project ends up with two numbers for one fact.
    """
    import coverage as cov
    seq = companies if isinstance(companies, list) else list(companies.values())
    if sector:
        seq = [c for c in seq if c.get("sector") == sector]
    log = read("discovery_log.json", {})
    orgs = {o["id"]: o for o in board.get("organizations", [])}
    n = collections.Counter(
        cov.state(c, log.get(c["id"]), orgs.get(c["id"])) for c in seq)
    order = list(cov.ORDER)
    total = sum(n.values()) or 1
    # THE DENOMINATOR THAT MEANS SOMETHING. Against every company it reads as
    # failure; against the companies that HAVE a board to find it reads as
    # progress, and coverage.py's docstring is explicit that 55-63% of the
    # boardless are genuinely boardless - small vendors hiring by email.
    findable = total - n["absent"]
    # WHICH ATS, AND WHETHER IT ACTUALLY PRODUCES. A count alone says nothing
    # about whether we can read one: greenhouse turns 77 companies into 1,752
    # postings and html turns 813 into 919. The hit rate is the column that
    # decides whether a vendor is worth wiring or a page is worth re-probing.
    posts = collections.Counter(p["company_id"] for p in board.get("postings", []))
    per: dict = {}
    for c in seq:
        t = (c.get("ats") or {}).get("type") or "none"
        e = per.setdefault(t, {"ats": t, "n": 0, "producing": 0, "postings": 0})
        e["n"] += 1
        got = posts.get(c["id"], 0)
        e["postings"] += got
        if got:
            e["producing"] += 1
    for e in per.values():
        e["rate"] = round(100 * e["producing"] / e["n"]) if e["n"] else 0

    # THE BOARDS WE HOLD AND CANNOT READ, by whose host they are on. This is
    # the only honest way to ask "is there an ATS worth adding": a name in
    # this list with a real count is a vendor, a long tail of ones and twos is
    # not. Measured 2026-09-09 it is a tail - the largest is Gusto with five,
    # and 723 of the 813 page-only boards are on the company's OWN domain,
    # which is an extraction problem and not an integration one.
    def _host(u):
        u = " ".join(u) if isinstance(u, list) else (u or "")
        return (urllib.parse.urlsplit(u).netloc or "").lower().replace("www.", "")
    def _own_board_host(c, hostf):
        h, site = hostf((c.get("ats") or {}).get("ref")), hostf(c.get("website"))
        return bool(h) and bool(site) and (
            h == site or h.endswith("." + site) or site.endswith("." + h))

    hosts: dict = {}
    for c in seq:
        st = cov.state(c, log.get(c["id"]), orgs.get(c["id"]))
        if st not in ("page only", "unchecked"):
            continue
        h = _host((c.get("ats") or {}).get("ref"))
        site = _host(c.get("website"))
        if not h or (site and (h == site or h.endswith("." + site)
                               or site.endswith("." + h))):
            continue                      # their own careers page, not a vendor
        e = hosts.setdefault(h, {"host": h, "n": 0, "ids": []})
        e["n"] += 1
        if len(e["ids"]) < 25:
            e["ids"].append(c["id"])
    # THE HEADER'S TWO NUMBERS. admin.html read cv.of_findable and cv.findable
    # and this never returned them, so the coverage box has had no headline
    # since it was drawn. Same definitions as scripts/coverage.py: findable is
    # every company minus the ones checked and boardless; of_findable is the
    # share of those with some board on file.
    findable = total - n["absent"]
    on_file = n["structured"] + n["page read"] + n["page only"]
    return {
        "sector": sector or None,
        "total": total,
        "findable": findable,
        "of_findable": round(100 * on_file / findable) if findable else None,
        # ("page read" only once the page reader has read one: with the
        # reader off this box is the five rows it always was)
        "buckets": [{"name": k, "n": n[k], "pct": round(100 * n[k] / total)}
                    for k in order if k != "page read" or n[k]],
        "by_ats": sorted(per.values(), key=lambda e: -e["n"]),
        "unread_hosts": sorted(hosts.values(), key=lambda e: -e["n"])[:20],
        # THE BUCKET NO INTEGRATION CAN REACH. A page-only board whose host is
        # the company's own domain is a careers page, not a vendor - 723 of
        # the 813, which is why unread_hosts above is a tail and not a
        # backlog. Reading these is an extraction problem.
        "own_page": len([
            c for c in seq
            if cov.state(c, log.get(c["id"]), orgs.get(c["id"])) == "page only"
            and _own_board_host(c, _host)]),
    }


def _now_named(sector, category, renamed: dict) -> tuple:
    """A proposed (sector, category) under the names they carry now
    (schema.json `renamed`). A pair since SPLIT has no category to propose
    any more: (None, None), so the row says it has no proposal instead of
    offering a move validate() would refuse after the person has ruled."""
    s2, c2 = group_names.resolve(sector, category, renamed)
    if category is not None and c2 is None:
        return None, None
    return s2, c2


def q_miscategorized(companies, board) -> list:
    """Product companies parked in the Suppliers & Services bucket.

    These records contradict themselves: vendor_type "GovTech Product" and
    govtech true, filed under the category reserved for everything that is
    NOT a product, and usually carrying the sector of whichever trade show
    found them rather than what they sell. Workday sits in Transit & Parking
    because it exhibited at APTA.

    They are the most visible rows on the public Companies tab - the ones
    hiring hardest sort to the top - so this is a front-of-house problem, not
    bookkeeping. Each row arrives with a proposed placement from the same
    guesser intake uses, and its evidence, because a proposal a person cannot
    interrogate is just a default with extra steps.
    """
    dismissed = read("admin_dismissed.json", {})
    hiring = {o["id"]: o.get("open_roles", 0)
              for o in board.get("organizations", [])}
    renamed = group_names.renamed_of(read("schema.json", {}))
    proposals = {}
    pdir = DATA / "conference_intake" / "placements"
    if pdir.exists():
        for f in sorted(pdir.glob("*.json")):
            try:
                for row in json.loads(f.read_text()).get("placements", []):
                    proposals[row["id"]] = row
            except (json.JSONDecodeError, KeyError, OSError):
                continue
    out = []
    for c in companies:
        if c.get("category") != "Suppliers & Services":
            continue
        if not (c.get("govtech") or c.get("vendor_type") == "GovTech Product"):
            continue
        if f"miscategorized:{c['id']}" in dismissed \
                or c["id"] in dismissed.get("miscategorized", {}):
            continue
        blob = f"{c['name']} {c.get('description') or ''}".lower()
        sec, cat, conf, why = add_company.guess_sector(blob)
        # A read of the description beats keyword counting on one-line
        # descriptions: the guesser could place only 92 of 238, because
        # "Endpoint management and security platform" contains none of its
        # vocabulary. Where a proposal exists it wins, and it says so.
        prop = proposals.get(c["id"])
        # A proposal written before a rename is offered under the name its
        # group carries now; one into a category since SPLIT names no
        # category any more, and the guesser's placement stands.
        if prop and prop.get("proposed_sector") and _now_named(
                prop["proposed_sector"], prop.get("proposed_category"), renamed)[1]:
            sec, cat = _now_named(prop["proposed_sector"], prop["proposed_category"], renamed)
            conf = prop.get("confidence") or "medium"
            why = [prop.get("why") or "proposed from the description"]
        out.append({
            "id": c["id"], "name": c["name"], "sector": c["sector"],
            "category": c["category"], "website": c.get("website"),
            "description": c.get("description"), "open_roles": hiring.get(c["id"], 0),
            "proposed_sector": sec, "proposed_category": cat,
            # WHERE IT IS ALREADY ALSO FILED. A vendor can genuinely sell into
            # several departments - "Tyler under Courts is not Tyler leaving
            # General Gov" is act_also's own rule - and this row never carried
            # them, so a person ruling saw one home while the record held two.
            # (act_also was an add/remove TOGGLE until 2026-12-15, so a
            # proposal matching an entry here REMOVED it; adding, removing and
            # promoting are three actions now, and the row draws each extra
            # with its own Remove and Make main, and its quote where it has one.)
            "also": list(c.get("also") or []),
            "confidence": conf, "evidence": why})
    # Hiring first: a wrong bucket on a company with 100 open roles is seen by
    # every visitor, a wrong bucket on a dormant one is seen by nobody.
    out.sort(key=lambda r: (-r["open_roles"], r["name"]))
    return out


# Horizontal vendors arrive in recognisable families, and 42 near-identical
# endpoint-security companies is not 42 decisions. These patterns only GROUP
# the queue so a person can see a family at once; they never rule. Bulk
# rulings act on explicit names the person was shown, never on the pattern,
# because "payments" also catches Kipu Health and Clio, which are arguably
# exactly the govtech this board is for.
VENDOR_THEMES = [
    ("Cybersecurity", r"security|endpoint|threat|siem|firewall|identit(y|ies)|"
                      r"zero.trust|phishing|vulnerab"),
    ("HR and payroll", r"\bhr\b|human resources|payroll|benefits|recruit|"
                       r"workforce management|talent"),
    ("Data and analytics", r"analytics|business intelligence|\bbi\b|data platform|"
                           r"data warehouse|dashboards?"),
    ("Cloud and infrastructure", r"cloud infrastructure|hosting|data cent|compute|"
                                 r"kubernetes|devops|hyperscal|storage"),
    ("Payments and finance ops", r"payment|billing|invoice|expense|treasury|"
                                 r"accounts payable|\berp\b"),
    ("Comms and collaboration", r"collaborat|messaging|video conferenc|"
                                r"work management|project management|\bcrm\b"),
    ("Health and clinical", r"clinical|patient|telehealth|behavioral health|"
                            r"\behr\b|electronic health"),
]


def _theme(text: str) -> str:
    for name, pat in VENDOR_THEMES:
        if re.search(pat, text or "", re.I):
            return name
    return "Everything else"


def q_vendor_scope(companies, board) -> list:
    """Horizontal product companies found on a government exhibit floor.

    Alteryx sells data analytics to everyone, and it took a booth at a
    university-finance show. It is a real product company, it does sell to
    public buyers, and it is not govtech the way Tyler is. The research pass
    refuses to decide these on its own for the same reason the federal roles
    are queued: a pattern that quietly rules either way is worse than a
    question, and a wrong "not govtech" is invisible and permanent.

    Three answers, each recorded with who gave it and why:
      in    a full card, monitored like any other company
      sled  a card flagged sled_only, so only public-sector roles show
      out   not on this board; the name is remembered so it is never re-asked
    """
    q = read("scope_review_queue.json", {"items": []})
    ruled = read("vendor_scope_decisions.json", {})
    out = [{**i, "key": _vkey(i["name"]),
            "theme": _theme(f"{i.get('name','')} {i.get('description','')}")}
           for i in q.get("items", []) if _vkey(i["name"]) not in ruled]
    # families together, and the biggest family first: that is the sitting
    # where one look settles the most rows.
    sizes = collections.Counter(r["theme"] for r in out)
    # biggest family first, because that is where one look settles the most
    # rows - but "Everything else" is not a family and cannot be bulk-ruled,
    # so it goes last however large it is.
    out.sort(key=lambda r: (r["theme"] == "Everything else",
                            -sizes[r["theme"]], r["theme"], r["name"]))
    return out


def slug(name: str) -> str:
    """The one way an id is made here, and never a value taken from a request.

    An id becomes a filename downstream, so a caller-chosen id is a
    caller-chosen path - which is exactly how attacker bytes once landed
    outside assets/logos.
    """
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")


def _vkey(name: str) -> str:
    return slug(name)


def _extra_target(body: dict):
    """(companies, company, sector, category) for an extra-group action, or
    an {"error"} dict saying what is missing."""
    cid, sector, category = body.get("id"), body.get("sector"), body.get("category")
    if not cid or not sector or not category:
        return {"error": "need a company, a sector and a category"}
    companies = read_companies()
    c = next((x for x in companies if x["id"] == cid), None)
    if c is None:
        return {"error": "no such company"}
    return companies, c, sector, category


def _shelves(c: dict) -> list[str]:
    return [f"{f['sector']} / {f['category']}" for f in placements.filings(c)]


def _save_extra(companies: list, c: dict, action: str, body: dict, message: str) -> dict:
    """validate(), journal, write - the one way every extra-group action lands."""
    if not c.get("also"):
        c.pop("also", None)
    err = validate(companies)
    if err:
        return {"error": err}
    bad = save_companies(companies, action, why=(body.get("why") or ""),
                         by=(body.get("by") or "owner"))
    if bad:
        return {"error": bad}
    return {"ok": True, "message": message, "sector": c["sector"],
            "category": c["category"], "also": c.get("also") or []}


def act_also(body: dict) -> dict:
    """ADD an extra group for a company, beside its main one. Never removes.

    Moving is the wrong verb for a vendor that genuinely sells into several:
    Tyler under Courts is not Tyler leaving General Gov. The main group stays
    put and this adds alongside it, so a filter on either finds them.

    IT USED TO BE A TOGGLE: the same click removed an entry already there, so a
    double-click added and then took it away, and the row looked the same
    either way. Removing is act_also_remove now, and making an extra the main
    group is act_also_promote; this only ever adds, and says so when the
    company is already filed there.

    A NEW EXTRA CARRIES ITS EVIDENCE (owner, 2026-12-15: each extra group
    "needs a quote from the company's own site naming that buyer"): `quote`
    and `url` are required, and the entry keeps them with who filed it and
    the day. The board never carries them (build_board strips `also`).
    """
    got = _extra_target(body)
    if isinstance(got, dict):
        return got
    companies, c, sector, category = got
    if (c["sector"], c["category"]) == (sector, category):
        return {"error": "that is already its main group"}
    if any((a.get("sector"), a.get("category")) == (sector, category)
           for a in c.get("also") or []):
        return {"error": f"{c['name']} is already also filed under {sector} / "
                         f"{category}; nothing to add (Remove takes it off)"}
    quote = (body.get("quote") or "").strip() if isinstance(body.get("quote"), str) else ""
    url = (body.get("url") or "").strip() if isinstance(body.get("url"), str) else ""
    if not quote or not url:
        return {"error": f"an extra group needs the words from {c['name']}'s own site "
                         f"that name {sector} as a buyer, and the link to that page"}
    if not placements.is_web_address(url):
        return {"error": f"the link must be an http(s) address, got {url!r}"}
    # THE ACTION KNOWS WHAT YOU TRIED TO DO; validate() only knows the
    # file is wrong. Its message reads "filed on 4 shelves ... drop one
    # before adding another", which is true, unhelpful, and looks like
    # the record is already broken rather than the add being refused.
    # Name the shelves it has and say how to remove one.
    also = list(c.get("also") or [])
    cap = placements.cap_for(c["id"], placements.suites(read), MAX_PLACEMENTS)
    if len(also) + 2 > cap:
        return {"error": f"{c['name']} already sits on {' and '.join(_shelves(c))}. "
                         f"A company may hold {cap}, its main group and {cap - 1} more: "
                         f"remove one first with its Remove button, then add this one."}
    also.append({"sector": sector, "category": category, "quote": quote, "url": url,
                 "by": (body.get("by") or "owner"), "on": dt.date.today().isoformat()})
    c["also"] = also
    return _save_extra(companies, c, "also", body,
                       f"{c['name']} also filed under {sector} / {category}")


def act_also_remove(body: dict) -> dict:
    """Take one extra group off a company. Never adds; the main group is not an
    extra and is never removed here (move it, or promote an extra first)."""
    got = _extra_target(body)
    if isinstance(got, dict):
        return got
    companies, c, sector, category = got
    also = [a for a in (c.get("also") or [])
            if (a.get("sector"), a.get("category")) != (sector, category)]
    if len(also) == len(c.get("also") or []):
        if (c["sector"], c["category"]) == (sector, category):
            return {"error": f"{sector} / {category} is {c['name']}'s main group, not "
                             f"an extra; move it, or make an extra the main group first"}
        return {"error": f"{c['name']} is not also filed under {sector} / {category}; "
                         f"nothing to remove"}
    c["also"] = also
    return _save_extra(companies, c, "also-remove", body,
                       f"{c['name']} no longer also in {sector} / {category}")


def act_also_promote(body: dict) -> dict:
    """Make one of a company's extra groups its main group, and the main group
    an extra: a swap, so the company sits on the same shelves after it.

    The verb act_move could not be: moving the main group onto a pair already
    in `also` was refused as "filed twice", and there was no other way to say
    "this one is what they lead with". The old main group keeps its place as
    an extra, marked who moved it and when and `from_main` (validate() takes an
    extra with no quote only when it was filed before the ruling or was a main
    group); it carries no quote because it was never filed on one. The
    promoted entry's quote and url leave with it - the main group carries no
    evidence keys - and the journal's before-image keeps them.

    A CATCH-ALL MAIN GROUP IS DROPPED, never kept as an extra (review,
    2026-12-15): Make main on a Wrong bucket row turned "Suppliers & Services"
    into an extra with no quote, the row left the queue, and the company sat
    on the catch-all's shelf with nobody shown it. An extra names a sub-group
    whose buyer the company's own words name; a catch-all names none."""
    got = _extra_target(body)
    if isinstance(got, dict):
        return got
    companies, c, sector, category = got
    also = list(c.get("also") or [])
    i = next((k for k, a in enumerate(also)
              if (a.get("sector"), a.get("category")) == (sector, category)), None)
    if i is None:
        if (c["sector"], c["category"]) == (sector, category):
            return {"error": "that is already its main group"}
        return {"error": f"{c['name']} is not also filed under {sector} / {category}: "
                         f"add it as an extra first, or move the main group there"}
    was = f"{c['sector']} / {c['category']}"
    if c["category"] == placements.CATCH_ALL:
        also.pop(i)
        kept = f"{was} was a catch-all, so it was dropped, not kept as an extra"
    else:
        also[i] = {"sector": c["sector"], "category": c["category"],
                   placements.FROM_MAIN: True,
                   "by": (body.get("by") or "owner"), "on": dt.date.today().isoformat()}
        kept = f"{was} stays as an extra"
    c["sector"], c["category"] = sector, category
    c["also"] = also
    return _save_extra(companies, c, "also-promote", body,
                       f"{c['name']}: main group is now {sector} / {category}; {kept}")


def act_place(body: dict) -> dict:
    """File a miscategorized company where it belongs, or say it is fine.

    Reuses act_move for the write, so placement goes through the one path
    that validates the whole file. Recording who ruled and what they were
    shown is the same bargain as everywhere else: it costs nothing now and
    cannot be added later.

    Two things this function used to get wrong, both of which made the craft
    signal report care that nobody had taken:

    A REASON NOBODY TYPED IS NOT A REASON. The "bucket is right" branch wrote
    the literal string "the bucket is right" whenever the why box was empty,
    and the why-coverage meter counts any non-empty why. So the one metric in
    this admin that measures care was being filled in by the admin itself. An
    untyped reason is now stored as null, exactly as the placement branch has
    always stored it, and the meter counts what a person actually wrote.

    AND A LOW-CONFIDENCE PROPOSAL CANNOT BE ACCEPTED IN SILENCE. Low
    confidence is the guesser saying it does not know; taking that placement
    with nothing typed records the machine's guess as a person's ruling, and
    the belt will hand you the next card in under a second. The owner's call,
    and the reason it is scoped this tightly: it costs nothing when somebody
    is really reading, it stops the blind run completely, and it is NOT asked
    on a high-confidence row a person simply agrees with - demanding an essay
    there would train people to type junk, which is worse than no reason.
    """
    cid = body.get("id")
    if not cid:
        return {"error": "need a company id"}
    why = (body.get("why") or "").strip()
    # What the person was shown, kept identically on both outcomes. "Bucket
    # is right" is not the absence of a ruling, it is the proposal being
    # OVERRULED, and it only counts as evidence about the guesser if the
    # record says what the guesser had proposed at the time.
    saw = {"was": body.get("was"),
           "proposed": body.get("proposed"),
           "confidence": body.get("confidence"),
           "description": body.get("description")}
    if body.get("keep"):
        bad = dismiss("miscategorized", cid, why or "",
                      by=(body.get("by") or "owner"), saw=saw)
        if bad:
            return {"error": bad}
        return {"ok": True, "message": "left where it is"}

    # Accepting = taking the proposal exactly as offered. Filing it somewhere
    # else is an overrule and needs no defence; it already disagrees.
    proposed = _seen_proposal({"saw": saw})
    chose = f"{body.get('sector')} / {body.get('category')}"
    if (body.get("confidence") or "").strip().lower() == "low" \
            and proposed and chose == proposed and not why:
        return {"error": "the guesser rated this one LOW confidence, so "
                         "taking its placement needs a line saying what you "
                         "saw that it did not. Nothing was written."}

    res = act_move({"id": cid, "sector": body.get("sector"),
                    "category": body.get("category")}, action="place")
    if res.get("error"):
        return res
    rulings = read("placement_rulings.json", {})
    rulings[cid] = {"sector": body.get("sector"), "category": body.get("category"),
                    "on": dt.date.today().isoformat(), "at": now(),
                    "by": (body.get("by") or "owner").strip(),
                    "why": why or None,
                    "saw": saw}
    bad = save_decisions("placement_rulings.json", rulings, "place-ruling",
                         why=(body.get("why") or ""),
                         by=(body.get("by") or "owner"))
    if bad:
        return {"error": bad}
    return res


def act_save_website(body: dict) -> dict:
    """Save a website, then spend it: fetch the logo and probe for a board.

    A website is not the point - it is the key. On its own it changes
    nothing a visitor sees; what it unlocks is the company's own mark on
    every card and a shot at finding where they post jobs. Doing all three
    on one paste means the work pays immediately and visibly, instead of
    waiting for whenever the next bulk pass happens to run.

    Each step reports its own outcome and none can undo the one before it.
    The website is written first and stays written even if the logo 404s and
    the board probe finds nothing, because a confirmed website is worth
    keeping on its own.
    """
    cid = body.get("id")
    url, why = outward_url(body.get("url"))
    if not cid or not url:
        return {"error": why or "need a company and a URL"}
    companies = read_companies()
    c = next((x for x in companies if x["id"] == cid), None)
    if c is None:
        return {"error": "no such company"}

    def _site(u) -> str:
        h = (urllib.parse.urlsplit(str(u or "").strip()).hostname or "").lower()
        return h[4:] if h.startswith("www.") else h
    same_site = bool(_site(url)) and _site(c.get("website")) == _site(url)
    c["website"] = url
    name = (body.get("name") or "").strip()
    if name and name.lower() != c["name"].lower():
        aka = set(c.get("also_known_as") or [])
        aka.add(c["name"])
        c["also_known_as"] = sorted(aka)
        c["name"] = name
    err = validate(companies)
    if err:
        return {"error": err}
    bad = save_companies(companies, "save-website",
                                 why=(body.get("why") or ""),
                                 by=(body.get("by") or "owner"))
    if bad:
        return {"error": bad}
    steps = [f"website saved{' and renamed to ' + name if name else ''}"]

    # 2. the logo, straight away
    # THE LOGO IS THE NIGHTLY'S, NOT THE DESK'S (2026-11-01). This called
    # fetch_one with a 2-tuple and unpacked its dict answer into three names,
    # so it raised every time and said "could not reach the site" for every
    # website saved here. Fixed, it would write logo files into the desk's
    # checkout that the nightly also writes, which the publisher never
    # carries and which block its fast-forward (review). fetch_logos.due()
    # looks again when a company's website changes, so tonight's run does it.
    got_logo = None
    steps.append("logo: tonight's run looks for it")

    # 3. the board, verified before it is written - never of a site that
    # refused the crawler (desk_refusal; owner, 2026-12-25: "comply with
    # cloudflare"). The website stays saved; the probe is skipped, said
    # plainly, and the discovery log is left exactly as the run wrote it:
    # nothing was asked, so there is no attempt to record.
    got_board = None
    crashed = ""
    refused = desk_refusal(cid, [url], companies=read("companies.json", []))
    if refused:
        steps.append(f"board probe {desk_skipped(refused)}: {refused}")
        return {"ok": True, "message": " \u00b7 ".join(steps), "logo": got_logo, "board": None,
                "probe_skipped": refused}
    try:
        ats_block, careers, notes = add_company.find_ats(url, paths=["/careers"])
        # (a board the site names on a platform that refuses the crawler, or
        # on a host that refused the last run, is not read to verify it)
        held = desk_refusal(None, block=ats_block) if ats_block else ""
        if held:
            # (and no discovery entry: "no board found" would be false, and the
            # board was not checked, so there is nothing else to record)
            steps.append(f"board found ({ats_block.get('type')}) and not checked, {desk_skipped(held)}: "
                         f"{held}; left unknown")
            return {"ok": True, "message": " \u00b7 ".join(steps), "logo": got_logo, "board": None,
                    "probe_skipped": held}
        if ats_block:
            okay, why = add_company.verify(ats_block)
            if okay:
                companies = read_companies()
                c2 = next((x for x in companies if x["id"] == cid), None)
                if c2 is not None:
                    c2["ats"] = ats_block
                    if not validate(companies):
                        bad = save_companies(companies, "save-website",
                                 why=(body.get("why") or ""),
                                 by=(body.get("by") or "owner"))
                        if bad:
                            return {"error": bad}
                        got_board = ats_block["type"]
                        steps.append(f"board found: {got_board}")
            else:
                steps.append(f"board found but unreadable, left unknown")
        else:
            # a site we could not read, or may not, is not a site with no board
            steps.append(next((n for n in notes if n.startswith("could not fetch")),
                              "no board on the site yet"))
    except Exception as exc:  # noqa: BLE001
        steps.append("could not check for a job board just now")
        crashed = f"probe crashed: {type(exc).__name__}"

    # THE ATTEMPT, NOT THE ANSWER. discovery_log records that we went
    # looking and what came back; the decision this ran alongside was
    # already journalled by save_companies above. It is the same species as
    # identity_labels.jsonl and queue_history.jsonl - a trail, allowlisted
    # in check_admin_writes_are_journalled - and undoing a ruling should not
    # rewrite the history of having tried.
    log = read("discovery_log.json", {})
    # the streak on file is the OLD address's: it carries only when the
    # website saved is on the host that was failing
    log[cid] = _desk_probe_entry(cid, log.get(cid) if same_site else None,
                                 "after website saved in admin", [crashed or steps[-1][:90]],
                                 bool(got_board))
    write_atomic("discovery_log.json", log)

    return {"ok": True, "message": " \u00b7 ".join(steps),
            "logo": got_logo, "board": got_board}


def _desk_probe_entry(cid: str, before: dict | None, lead: str, notes, found: bool) -> dict:
    """discovery_log.json's entry for a probe run from the desk, written the way
    the weekly sweep writes its own (discover_ats.log_entry).

    THE DESK'S RETRY WIPED THE STREAK ITS OWN TAB SORTS BY. "Retry now" and the
    probe after a website is saved wrote {on, found, note} and nothing else: no
    retry_soon, no failed_runs. So a company blocked nine Sundays running that
    the owner retried once dropped from the top of Blocked boards to the bottom
    (discover_ats.failed() read the desk's entry as no failure at all, streak
    0), and its next failed sweep counted as the first. A retry that is turned
    away is one more failure in the row; one that reads the site, board or no
    board, ends it, exactly as in the sweep. `before` is the entry on file, or
    None when the probe was of a different address than the one that failed.

    The failure's own words lead the note (it is cut to fit, and
    discover_ats.failed reads the note), after `lead`, which says who asked."""
    notes = [str(n) for n in (notes or []) if n]
    walls = [n for n in notes if any(w in n for w in discover_ats.FAILURE_WORDS)]
    walled = bool(walls) and not found
    said = "; ".join(walls + [n for n in notes if n not in walls])
    r = {"id": cid, "found": bool(found), "note": f"{lead}: {said[:120] or 'still nothing'}"}
    if walled:
        r["retry_soon"] = True
    return discover_ats.log_entry(r, dt.date.today().isoformat(), before)


# A BLOCKED SITE IS LEFT ALONE (owner, 2026-12-25: "comply with cloudflare").
# Cloudflare's verified-bot review asked that the crawler not retry refused
# targets from another machine or network. This desk button re-probed, from
# the owner's Mac, a company GitHub's discovery had been turned away from -
# that retry exactly. So the action refuses and asks nothing; the Blocked
# queue is a read-only list, and discovery asks each company again on its own
# schedule (discover_ats.RETRY_DAYS). Kept registered, so a desk page loaded
# before this change gets this answer instead of an unknown action.
RETRY_BOARD_REFUSED = ("A blocked site is left alone: the crawler was turned away there, and it "
                       "is not asked again from this machine. GitHub discovery asks it again on "
                       "its own schedule (owner, 2026-12-25: \"comply with cloudflare\").")


def act_retry_board(body: dict) -> dict:
    """Refused, asking nothing and writing nothing: see RETRY_BOARD_REFUSED."""
    return {"error": RETRY_BOARD_REFUSED}


# THE DESK SENDS NOTHING TO A SITE THAT REFUSED THE CRAWLER (owner, 2026-12-25:
# "comply with cloudflare"). The desk runs on the owner's Mac, and every action
# here that probes a site - the board probe after a website is saved, Check a
# board, Check a website, the name read of an identity ruling, a submission's
# inspection, the Ask box's probe, accepting a found board - is a request from
# another machine and network than the GitHub run's. Cloudflare's verified-bot
# review asked that a refused target is never retried from one. So each asks
# desk_refusal() first, and sends nothing where it names a reason:
#   - a company in the Blocked boards queue (q_blocked): discovery was turned
#     away from its site, and it is asked again only on discovery's schedule;
#   - a company, or any address on a host, that the LAST GITHUB RUN recorded as
#     refusing (board.json organizations[].unreadable, companies.json's hiring
#     note): a 401, 403 or 429, a challenge, robots.txt itself refusing,
#     "refused earlier this run" - read with render_fetch.refusal, the rule the
#     browser reads by;
#   - any Workday, Rippling or Gusto board, while those refuse (DESK_PLATFORMS_REFUSED;
#     Workday for as long as workday_snapshot.PAUSED holds the Mac's read paused);
#   - any address on a host the weekly link check (data/link_health.json) or
#     the conference scrub's tries (data/conference_scrub_tries.json) recorded
#     refusing GitHub's runner (recorded_refusals), the website of a company in
#     the Blocked boards queue, a source blocked_sources.py logged blocked - all
#     of the board's records at once, refusal_records.board_refusals, the very
#     list ats seeds its refused hosts from on this machine (2026-12-25);
#   - a host this process has seen refuse, or that the committed ledger
#     (data/refusals/) holds refused within ats.REFUSED_FOR (ats.refused_host).
# An edit the person made is still saved; the answer says plainly that the probe
# was skipped and why. A reason is a sentence the desk shows as it stands.
DESK_PLATFORMS_REFUSED = {
    "rippling": ("Rippling (ats.rippling.com) answers the crawler a Cloudflare challenge, and is "
                 "asked again only once Cloudflare verifies the crawler"),
    "gusto": ("Gusto (jobs.gusto.com) answers the crawler HTTP 403, and is asked again only once "
              "Cloudflare verifies the crawler"),
}
DESK_WORKDAY_PAUSED = ("Workday is not read from this machine: the owner paused the Mac's Workday "
                       "read until Cloudflare authorizes the crawler (2026-12-25: \"comply with "
                       "cloudflare, pause the mac workday read until we are authorized\")")
_PLATFORM_HOST = (("workday", re.compile(r"(^|\.)(myworkdayjobs|myworkdaysite)\.com$")),
                  ("rippling", re.compile(r"(^|\.)rippling\.com$")),
                  ("gusto", re.compile(r"(^|\.)gusto\.com$")))
_REFUSED_SAID = re.compile(r"refused earlier this run|refused our crawler|the site refused", re.I)
DESK_SKIPPED = "skipped, because the site refused the crawler"
# RECORDS THAT WILL NOT READ HOLD THE DESK TOO (2026-12-26, "comply with
# cloudflare"). ats.refused_host raises ats.RefusalsUnread when the crawler's
# record of the sites that turned it away cannot be read (the ledger, or on
# this machine the board's records), and the crawler then sends nothing. The
# desk fails closed the same way: _DeskRefusals.why answers that as a reason
# that begins DESK_UNREAD_WHY, so a queue lists no row it could not check, a
# probe or a write is refused in plain words with nothing written, and no
# request answers a 500. desk_skipped() picks the words an answer leads with:
# "the site refused the crawler" would be false when only the record is
# unread.
DESK_UNREAD = "skipped, because it could not be checked against the sites that refused the crawler"
DESK_UNREAD_WHY = "the crawler's record of the sites that turned it away could not be read"
# AN ADDRESS WRITTEN SO A BROWSER COULD OPEN ANOTHER HOST IS HELD TOO (2026-12-26,
# review round 10, "comply with cloudflare"): where no form of an address names a
# refusal, _DeskRefusals._addresses still holds one _desk_reading holds for its
# spelling - an http(s) address the crawler's own rule would not send
# (ats.plain_address) or whose refusal key is empty or only the scheme (one
# that begins with two slashes, "/" or "\" either, is read as https, at the
# host a browser opens it at, since review round 11's verifier: "//" with no
# host is held), or, off its ASCII fast path, one whose host will not read or
# encode. The reason ends DESK_UNPLAIN_WHY, and desk_skipped() leads with
# DESK_UNPLAIN for it: "the site refused the crawler" would be false of a host
# that refused nothing.
DESK_UNPLAIN = "skipped, because an address is not written plainly"
DESK_UNPLAIN_WHY = ("an address is written so a browser could open a different host than the one it "
                    "names, and should be typed plainly")


def desk_skipped(why) -> str:
    """The words a desk answer leads with for a reason desk_refusal gave:
    DESK_SKIPPED; DESK_UNREAD where the reason is that the crawler's record
    of refused sites would not read; DESK_UNPLAIN where it is that an
    address is written so a browser could open another host than it names
    (the reason ends DESK_UNPLAIN_WHY)."""
    s = str(why or "")
    if s.startswith(DESK_UNREAD_WHY):
        return DESK_UNREAD
    return DESK_UNPLAIN if s.endswith(DESK_UNPLAIN_WHY) else DESK_SKIPPED


def desk_hold_kind(why) -> str:
    """What kind of hold a desk_refusal reason is, for the words a screen
    puts beside it (2026-12-26, "comply with cloudflare"): "unread" where
    the crawler's record of refused sites would not read; "platform" where
    it is a platform the desk opens nothing of today - Workday while the
    Mac's read is paused, Rippling, Gusto (desk_platforms_refused, the
    reason given word for word): the owner's pause, or the platform's
    answer to every company on it, never a refusal recorded against this
    company's own site; "unplain" where an address is written so a browser
    could open another host than it names (DESK_UNPLAIN_WHY, 2026-12-26,
    review round 10); "refused" for any other reason; "" for none. The
    page belt's jobs box said "a site that turned the crawler away" of a
    Workday board the owner had paused, which turned nothing away."""
    s = str(why or "")
    if not s:
        return ""
    if desk_skipped(s) == DESK_UNREAD:
        return "unread"
    if desk_skipped(s) == DESK_UNPLAIN:
        return "unplain"
    if s in set(DESK_PLATFORMS_REFUSED.values()) | {DESK_WORKDAY_PAUSED}:
        return "platform"
    return "refused"


def _unread_reason(exc) -> str:
    """desk_refusal's reason for an ats.RefusalsUnread: DESK_UNREAD_WHY, then
    what would not read, as ats said it (its "nothing is sent:" lead and its
    closing clause left off, so the sentence is not said twice)."""
    said = " ".join(str(exc).split()).removeprefix("nothing is sent: ")
    m = re.match(re.escape(DESK_UNREAD_WHY) + r" \((.+)\), and a request\b", said)
    inner = m.group(1) if m else f"{type(exc).__name__}: {said}"
    return f"{DESK_UNREAD_WHY} ({inner[:200]})"


def _mac_workday_paused() -> bool:
    """Is the Mac's Workday read paused (workday_snapshot.PAUSED says anything)?
    A switch that cannot be read is taken as paused: it is the owner's word."""
    try:
        import workday_snapshot
    except Exception:                              # noqa: BLE001 - unreadable switch: paused
        return True
    return bool(getattr(workday_snapshot, "PAUSED", True))


def desk_platforms_refused() -> dict:
    """{board type: why} for the platforms the desk asks nothing of today."""
    out = dict(DESK_PLATFORMS_REFUSED)
    if _mac_workday_paused():
        out["workday"] = DESK_WORKDAY_PAUSED
    return out


# THE RECORDS ARE READ IN ONE PLACE (2026-12-25, the owner: "comply with
# cloudflare"): scripts/refusal_records.py, which ats reads too - off GitHub it
# seeds its refused hosts from the same records, so a script a person runs on
# this machine asks none of them either. These three are its names here.
def says_refused(said) -> bool:
    """Is a note the last run left the site refusing the crawler (refusal_records)?"""
    import refusal_records
    return refusal_records.says_refused(said)


def last_run_refusals(companies: list, board: dict) -> tuple[dict, dict]:
    """({company id: why}, {host key: why}) as the last GitHub run left them
    (refusal_records.last_run_refusals)."""
    import refusal_records
    return refusal_records.last_run_refusals(companies, board)


# THE SCHEDULED CHECKS' REFUSALS HOLD AT THE DESK TOO (2026-12-25, the owner:
# "comply with cloudflare"). The weekly link check (data/link_health.json)
# and the conference scrub (data/conference_scrub_tries.json) each record
# the sites that turned GitHub's runner away; a desk probe of one is the
# same target asked again from another machine (refusal_records holds the
# rule: which link check rows and scrub tries are refusals).
def recorded_refusals(today: str | None = None) -> dict:
    """{host key: why} for every host the last link check or the conference
    scrub's tries recorded refusing GitHub's runner, keyed as the run keys
    them (ats.refusal_key: the www/apex twin and http are one host).
    refusal_records.recorded_refusals, read with this desk's reader (read)."""
    import refusal_records
    return refusal_records.recorded_refusals(today, read)


def _platform_of(url) -> str:
    try:
        host = (urllib.parse.urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""
    return next((kind for kind, pat in _PLATFORM_HOST if pat.search(host)), "")


def _block_address(block: dict) -> str | None:
    """Where a board block is read, for its host (build_board.board_url's rule)."""
    try:
        import build_board
        return build_board.board_url({"ats": block, "website": None})
    except Exception:                              # noqa: BLE001 - no address: no host to hold
        return None


class _DeskRefusals:
    """desk_refusal's records, read once, asked of as many companies,
    addresses and boards as a caller has (2026-12-25, the owner's "comply
    with cloudflare"). A queue that hands a person's browser its rows -
    q_boards, the capture extension's act_worklist - asks of every row, and
    desk_refusal read companies.json's notes, board.json, the discovery log,
    the Blocked boards sweep and the board's refusal records once a CALL:
    once a row, for No board found's 1,247 rows on 2026-12-25. Each is read
    here the first time it is wanted, and only then. The answers are
    desk_refusal's, word for word."""

    def __init__(self, companies: list | None = None, board: dict | None = None, rows=None):
        # (`rows`: _board_rows of these, where the caller has them - the
        # Blocked boards queue is their "blocked" rows, and is not swept again)
        self.companies = read("companies.json", []) if companies is None else companies
        self.board = read("board.json", {}) if board is None else board
        self.byid: dict = {}
        for x in self.companies:
            if isinstance(x, dict):
                self.byid.setdefault(x.get("id"), x)          # (the first, as a search finds it)
        self.by_co, self.by_host = last_run_refusals(self.companies, self.board)
        self.platforms = desk_platforms_refused()
        self._log = None            # discovery_log.json
        self._blocked = None        # {company id: note} of the Blocked boards queue
        if rows is not None:
            self._blocked = {r["id"]: r.get("probe_note") for r in rows if r.get("probe") == "blocked"}
        self._recorded = None       # refusal_records.board_refusals
        self._boards = None         # {(type, ref): why} of the boards that refused the last run
        self._orgs = None           # board.json's organizations, by id
        # (the reason, once ats.refused_host raised RefusalsUnread for an address
        # asked here: the queue that kept this says why its rows were held)
        self.unread = ""

    def _probe(self, cid: str) -> dict:
        if self._log is None:
            got = read("discovery_log.json", {})
            self._log = got if isinstance(got, dict) else {}
        return _probe(cid, self._log)

    def _blocked_row(self, cid: str):
        if self._blocked is None:
            self._blocked = {r["id"]: r.get("probe_note") for r in _blocked_rows(self.companies, self.board)}
        return {"note": self._blocked[cid]} if cid in self._blocked else None

    def _refused_board(self, kind: str, ref: str) -> str:
        if self._boards is None:
            self._boards = {}
            for other in self.companies:
                a = (other.get("ats") or {}) if isinstance(other, dict) else {}
                r = str(a.get("ref") or "").strip().lower()
                if isinstance(other, dict) and other.get("id") in self.by_co and r:
                    self._boards.setdefault(((a.get("type") or "").lower(), r), self.by_co[other["id"]])
        return self._boards.get((kind, ref), "") if ref else ""

    def recorded(self) -> dict:
        if self._recorded is None:
            import refusal_records
            self._recorded = refusal_records.board_refusals(read, companies=self.companies,
                                                            board=self.board, last_run=self.by_host)
        return self._recorded

    def why(self, cid: str | None = None, urls=(), block: dict | None = None, own: bool = False) -> str:
        """desk_refusal's answer for this company, these addresses, this board
        block - and, with `own`, every address of the company's own
        (own_urls), asked as these are save the platform clause."""
        c = self.byid.get(cid) if cid else None
        name = (c or {}).get("name") or cid or "this company"
        if c is not None:
            pr = self._probe(cid)
            row = pr if pr["state"] == "blocked" else self._blocked_row(cid)
            if row is not None:
                return (f"discovery was turned away from {name}'s site"
                        + (f" ({str(row['note'])[:120]})" if row.get("note") else "")
                        + ": a site in Blocked boards is not asked again from this machine, only on "
                          "discovery's own schedule")
        if cid and cid in self.by_co:
            return (f"{name}'s board refused the last GitHub run ({self.by_co[cid][:120]}): a refused site is "
                    f"not asked again from this machine")
        if own and c is not None:
            # A COMPANY WHOSE OWN SITE REFUSED THE CRAWLER (2026-12-26, "comply
            # with cloudflare"): its website, careers page or board, the board's
            # own address or where it posts, on a host that refused - the link
            # check, the profile reader, the logo read, the ledger - holds the
            # company, as the Scrub tab holds it (of_row). Not its board's
            # PLATFORM: an address on Workday while the Mac's read is paused, or
            # on Rippling or Gusto, is left out, so such a company can still be
            # captured from another site or wired onto a clean board (a company
            # whose board there refused the last GitHub run is held above).
            said = self._addresses(self.own_urls(cid), platforms=False)
            if said:
                return said if desk_skipped(said) == DESK_UNREAD else f"{name}'s own address is held: {said}"
        kind = ((block or {}).get("type") or "").lower()
        if kind in self.platforms:
            return self.platforms[kind]
        urls = list(urls or ())
        if block:
            said = self._refused_board(kind, str(block.get("ref") or "").strip().lower())
            if said:
                return (f"that board refused the last GitHub run ({said[:120]}): a refused "
                        f"site is not asked again from this machine")
            address = _block_address(block)
            urls += [address] if address else []
        return self._addresses(urls)

    def _addresses(self, urls, platforms: bool = True) -> str:
        """why()'s answer for these addresses alone, or "". `platforms`: an
        address on a platform the desk asks nothing of today (DESK_PLATFORMS_REFUSED,
        Workday while paused) is held for that; False leaves such an address
        out of the refusal questions (why()'s `own`), though not out of the
        spelling hold below. Each address is asked in every form
        _desk_reading gives it - as typed; with its tabs and line breaks
        taken out and its outer spaces and control characters stripped;
        where that reading begins with two slashes ("/" or "\\", either), as
        https, at the host a browser opens it at; in
        _as_browsers_open's forms; and by its host's UTS 46 form - and the
        first refusal any form of any address names is the answer. Where
        none names one, and any address _desk_reading holds for its spelling
        (an http(s) address the crawler would not send, ats.plain_address,
        or one whose host does not read or will not encode), the answer is
        DESK_UNPLAIN_WHY (2026-12-26, review round 10)."""
        odd = False
        for raw in urls:
            forms, unplain = _desk_reading(str(raw or ""))
            odd = odd or unplain
            for u in forms:
                if not u:
                    continue
                plat = _platform_of(u)
                if plat in self.platforms:
                    if not platforms:
                        continue
                    return self.platforms[plat]
                k = ats.refusal_key(u)
                if k and k in self.by_host:
                    return (f"{k} refused the last GitHub run ({self.by_host[k][:120]}): a refused site is not "
                            f"asked again from this machine")
                # (refusal_records.board_refusals - the link check, the scrub's tries, the
                # Blocked boards queue, the blocked sources - read once if an address is asked about)
                recorded = self.recorded()
                if k and k in recorded:
                    return (f"{k} refused the crawler ({recorded[k][:120]}): a refused site is not asked "
                            f"again from this machine")
                try:
                    why = ats.refused_host(u)
                except ats.RefusalsUnread as exc:
                    # FAIL CLOSED (2026-12-26, "comply with cloudflare"): records that
                    # will not read clear nothing - the row is held, the write refused
                    self.unread = self.unread or _unread_reason(exc)
                    return self.unread
                if why:
                    return f"{k} refused the crawler earlier ({why[:120]}), so nothing more is sent there"
        return DESK_UNPLAIN_WHY if odd else ""

    def own_urls(self, cid) -> list:
        """The company's own addresses, as its record and the last run name
        them: the website, the careers page or board on file (an http ref),
        the board's own address (board.json's board_url) and every place it
        posts (posts_at) - of_row's, a queue row's own aside."""
        c = self.byid.get(cid) or {}
        a = c.get("ats") if isinstance(c.get("ats"), dict) else {}
        posts = c.get("posts_at") if isinstance(c.get("posts_at"), list) else [c.get("posts_at")]
        if self._orgs is None:
            self._orgs = {o.get("id"): o for o in self.board.get("organizations") or [] if isinstance(o, dict)}
        org = self._orgs.get(cid) or {}
        urls = [c.get("website"),
                a.get("ref") if isinstance(a.get("ref"), str) and a.get("ref", "").startswith("http") else None,
                org.get("board_url")]
        urls += [p.get("url") for p in posts if isinstance(p, dict)]
        return [u for u in urls if isinstance(u, str) and u]

    def of_row(self, r: dict) -> str:
        """Why a queue row a person's browser would be sent to is held back,
        or "": the company (its board, its place in Blocked boards), its
        board block, and every address the row and its record name - the
        website, the careers page or board on file, where it posts, the
        board's own address (2026-12-25, the owner's "comply with
        cloudflare": a person's browser is not a way round a refusal)."""
        cid = r.get("id")
        c = self.byid.get(cid) or {}
        a = c.get("ats") if isinstance(c.get("ats"), dict) else {}
        block = a if (a.get("type") or "unknown") != "unknown" else None
        urls = [u for u in (r.get("website"), r.get("url")) if isinstance(u, str) and u]
        return self.why(cid, urls + self.own_urls(cid), block)


def desk_refusal(cid: str | None = None, urls=(), block: dict | None = None,
                 companies: list | None = None, board: dict | None = None, own: bool = False) -> str:
    """Why the desk must send no crawler request for this company, these
    addresses or this board block - a sentence - or "" when it may. See the
    comment above DESK_PLATFORMS_REFUSED. Reads companies.json and board.json
    itself unless handed them (never through read_companies: that is the
    journal's before-image). One call's records (_DeskRefusals); a queue that
    asks of every row keeps one _DeskRefusals for them all. `own` asks the
    company's own addresses too (_DeskRefusals.own_urls, its board's platform
    left out), as a capture, a board pasted at the desk and a task note do
    (2026-12-26, "comply with cloudflare")."""
    return _DeskRefusals(companies, board).why(cid, urls, block, own=own)


def _refused_tail(why, unread: str, unplain: str, refused: str) -> str:
    """The closing words of a refused desk write, by desk_skipped(why):
    `unread` where the crawler's record of refused sites would not read,
    `unplain` where an address is written so a browser could open another
    host than it names (DESK_UNPLAIN), `refused` otherwise."""
    lead = desk_skipped(why)
    return unread if lead == DESK_UNREAD else unplain if lead == DESK_UNPLAIN else refused


def desk_refused_answer(why: str) -> dict:
    """The error a probing desk action gives when desk_refusal names a reason."""
    return {"error": f"Not checked: {desk_skipped(why)}. {why[:1].upper()}{why[1:]}. Nothing was asked "
                     f"(owner, 2026-12-25: \"comply with cloudflare\").",
            "refused": True}


def desk_refused_capture(why: str) -> dict:
    """The error act_capture gives for a page on a host desk_refusal holds
    refused: nothing is written (the capture extension sets it aside, with
    this reason, among its refused captures). Where the reason is that the
    crawler's record of refused sites would not read, it says that instead
    (2026-12-26); where an address is written so a browser could open
    another host than it names, that (review round 10)."""
    tail = _refused_tail(why, "a capture is taken only once it can be checked against that record",
                         "a capture is taken only from addresses typed plainly",
                         "a site that refused the crawler is not captured by hand either")
    return {"error": f"Not captured: {desk_skipped(why)}. {why[:1].upper()}{why[1:]}. Nothing was "
                     f"written: {tail} (owner, 2026-12-25: \"comply with cloudflare\").",
            "refused": True}


def desk_refused_note(why: str) -> dict:
    """The error act_task_note gives where desk_refusal names the page a note
    was taken on, the address it records, the board that address names or
    the company (2026-12-26, "comply with cloudflare"): nothing is written,
    so apply_task_notes.py has nothing to apply. Where the reason is that
    the crawler's record of refused sites would not read, it says that;
    where an address is written so a browser could open another host than
    it names, that (review round 10)."""
    tail = _refused_tail(why, "a note is taken only once it can be checked against that record",
                         "a note is taken only with its addresses typed plainly",
                         "what a person read off a site that refused the crawler is not kept either")
    return {"error": f"Not noted: {desk_skipped(why)}. {why[:1].upper()}{why[1:]}. Nothing was "
                     f"written: {tail} (owner, 2026-12-25: \"comply with cloudflare\").",
            "refused": True}


def desk_refused_founded(why: str) -> dict:
    """The error act_set_founded gives - the Founding year tab's Save, and
    the page belt's Founded editor through page_belt.act_founded - where
    desk_refusal names the company (with its own addresses) or the address
    the year was read at (2026-12-26, "comply with cloudflare"): the same
    rule, and the same words, as a founding-year task note
    (desk_refused_note). Nothing is written; where the reason is that the
    crawler's record of refused sites would not read, it says that; where
    an address is written so a browser could open another host than it
    names, that (review round 10). act_patch gives it too, for the company
    view's year, and proposal_rulings._accept_fact for an agent's founding
    year being accepted (review round 11)."""
    tail = _refused_tail(why, "a founding year is kept only once it can be checked against that record",
                         "a founding year is kept only with its addresses typed plainly",
                         "what a person read off a site that refused the crawler is not kept either")
    return {"error": f"Not saved: {desk_skipped(why)}. {why[:1].upper()}{why[1:]}. Nothing was "
                     f"written: {tail} (owner, 2026-12-25: \"comply with cloudflare\").",
            "refused": True}


def desk_refused_location(why: str) -> dict:
    """The error proposal_rulings._accept_fact gives for an agent's location
    where desk_refusal names the company (with its own addresses) or the
    page its quote was read on, or that page's host will not read or will
    not take its UTS 46 form (2026-12-26, review round 11, "comply with
    cloudflare"): desk_refused_founded's shape, said of a location. Nothing
    is written; where the reason is that the crawler's record of refused
    sites would not read, it says that; where an address is written so a
    browser could open another host than it names, that."""
    tail = _refused_tail(why, "a location is kept only once it can be checked against that record",
                         "a location is kept only with its addresses typed plainly",
                         "what was read off a site that refused the crawler is not kept either")
    return {"error": f"Not saved: {desk_skipped(why)}. {why[:1].upper()}{why[1:]}. Nothing was "
                     f"written: {tail} (owner, 2026-12-25: \"comply with cloudflare\").",
            "refused": True}


_SCHEMELESS = re.compile(r"(?i)[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*"
                         r"\.[a-z]{2,}\.?(?::\d+)?(?:[/?#]\S*)?")


def _as_browsers_open(u) -> list:
    """`u`, and where it differs `u` with three of its spellings undone
    (review round 9, "comply with cloudflare"): compatibility letters folded
    (a full-width "zf", U+FF5A U+FF46, is "zf"), the six zero-width
    characters below dropped, and percent-escapes decoded. A browser opens
    each of the three at the plain host, which ats.refusal_key, reading the
    host as typed, did not know - so a note, a capture or a board typed
    that way reached a refused host past every desk door. Since review
    round 11 refusal_key puts a host that is not all ASCII through UTS 46,
    so it knows full-width letters itself, and four of the six characters
    (U+200B, U+2060, U+FEFF and the soft hyphen, which UTS 46 ignores;
    U+200C and U+200D it keeps, and such a name, which will not encode,
    keeps its typed form); it still reads a percent-escaped host as typed,
    which is why the desk asks these forms. They are not every way a
    browser reads an address: _desk_reading asks these forms and more
    (review round 10)."""
    import unicodedata
    typed = str(u or "")
    plain = unicodedata.normalize("NFKC", typed)
    plain = re.sub(r"[\u200b-\u200d\u2060\ufeff\u00ad]", "", plain)
    plain = urllib.parse.unquote(plain)
    return [typed] if plain == typed else [typed, plain]


_C0_OR_SPACE = "".join(map(chr, range(0x21)))      # U+0000 to U+001F, and the space


def _host_read(u: str) -> str | None:
    """The host urlsplit reads in `u` - after '//' where `u` has no '://',
    as ats.refusal_key reads one - in lower case, "" for none; None where
    urlsplit raises (a '[' or ']' out of place)."""
    try:
        return urllib.parse.urlsplit(u if "://" in u else "//" + u).hostname or ""
    except ValueError:
        return None


@functools.lru_cache(maxsize=16384)
def _desk_reading(u: str) -> tuple[tuple, bool]:
    """(the forms of the address `u` the refusal rule is asked of, whether
    `u` is held for its spelling) - _DeskRefusals._addresses' reading of
    one address (2026-12-26, review round 10, "comply with cloudflare").
    The answer depends on the address alone, so it is worked out once a
    process: ats.plain_address prepares a request, and one act_worklist
    call asks of thousands of addresses.

    A browser read `https://acme.com\\careers`, `https:///acme.com`,
    `https:/acme.com`, a host written with U+3002 or U+FF61 for its dots or
    with a character UTS 46 ignores (U+034F, U+FE0F, U+180B, U+2063), and
    `https://a[@acme.com/` all as acme.com, while ats.refusal_key read
    another host, "https" or "" for each (and "" was taken as clean), so
    the desk handed such an address to the capture extension and staged a
    note naming it, though acme.com had refused the crawler.

    So `u` is first read with the two steps a browser takes before it reads
    an address: ASCII tab, LF and CR taken out anywhere, C0 controls and
    spaces stripped at both ends. The forms are `u` and that reading (and
    the reading's https form, below), each with _as_browsers_open's forms;
    then, unless `u` is all ASCII with no tab, LF, CR, backslash, "@", "[",
    "%" or "xn--" in it, each form's host in its UTS 46 form
    (idna.encode(host, uts46=True), the encoding requests sends a name in)
    and, for an xn-- host, its decoded form. That fast path skips only this
    IDNA step, and with it the hold below for a host that will not encode:
    in such an address every form's host is ASCII, which UTS 46 either
    lowers, as refusal_key does, or will not encode (a "_" in a label, a
    label too long) - it names no other host. "%" is off the fast path
    since review round 11: a browser decodes a host's percent-escapes
    before UTS 46 reads it, so "zu-process%E3%80%82com", an escaped
    character UTS 46 ignores (a soft hyphen or a zero-width space among
    them) and escaped full-width letters all open zu-process.com, and no
    form round 10 asked named that host.

    A READING THAT BEGINS WITH TWO SLASHES (2026-12-27, review round 11's
    verifier, "comply with cloudflare"): "//zu-process.com/", and "/" with
    "\\" in either order or twice, which a browser reads alike, are opened
    at the host after them (by the scheme of the page they are opened
    from: one target either way), while refusal_key and _host_read put
    another "//" before such an address and read no host at all, so
    "//zu-process.com/", "//ZU-PROCESS.COM/" and "//zu-process%2Ecom/" were
    held by no door. So such a reading is asked as https too: "https://"
    and what follows its two slashes, with _as_browsers_open's forms and,
    off the fast path, the UTS 46 forms, as the other forms are; and that
    https form is the one the spelling hold below asks, so "//" with no
    host after it is held as not written plainly.

    HELD FOR ITS SPELLING: a reading - or, where it begins with two
    slashes, its https form - that begins "http:" or "https:" in any case,
    whatever slashes follow, that ats.plain_address refuses (the crawler's
    own rule: it sends nothing to such an address) or whose refusal key is
    empty or only the scheme; and, off the ASCII fast path, any address one
    of whose forms has a host that will not read or will not encode.
    STRICTER OFF THE FAST PATH, AND KEPT SO (review round 11's verifier): an
    all-ASCII host UTS 46 will not encode ("my_company.com", a "_" in a
    label) is held as not written plainly wherever its address leaves the
    fast path - a "%" anywhere in it, its query included, is one way - and
    not held where the same address has none of those characters, since
    the fast path skips that hold. A browser opens my_company.com either
    way, so the words are stricter than the case; it holds more, never
    less, and stays."""
    import idna
    typed = str(u or "")
    read = re.sub(r"[\t\n\r]", "", typed).strip(_C0_OR_SPACE)
    opened = "https://" + read[2:] if re.match(r"[/\\]{2}", read) else read
    forms = _as_browsers_open(typed) + _as_browsers_open(read)
    if opened != read:
        forms += _as_browsers_open(opened)
    forms = list(dict.fromkeys(forms))
    odd = False
    if re.match(r"https?:", opened, re.I):
        try:
            ats.plain_address(opened)
        except ats.AtsError:
            odd = True
        odd = odd or ats.refusal_key(opened) in ("", "http", "https")
    if typed.isascii() and not re.search(r"[\t\n\r\\@\[%]", typed) and "xn--" not in typed.lower():
        return tuple(forms), odd
    for f in list(forms):
        host = _host_read(f)
        if host is None:
            odd = True
            continue
        if not host:
            continue
        try:
            ace = idna.encode(host, uts46=True).decode("ascii")
            forms.append(f"https://{ace}/")
            if "xn--" in ace:
                forms.append(f"https://{idna.decode(ace)}/")
        except Exception:                          # noqa: BLE001 - a host that will not encode
            odd = True
    return tuple(dict.fromkeys(forms)), odd


# (a host name as refusal_key gives one: two labels or more, of letters, digits, "-" and "_")
_HOST_NAME = re.compile(r"[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?(?:\.[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?)+")


def _reads_as_address(u) -> bool:
    """Whether `u` reads as a web address (2026-12-27, review round 11's
    verifier): its reading - tab, LF and CR taken out, C0 controls and
    spaces stripped at both ends, as _desk_reading reads it - begins
    "http:" or "https:" in any case, whatever slashes follow, or two
    slashes ("/" or "\\", either); or a form _desk_reading gives it has a
    host name for its refusal key - the host the refusal rule asks, as in
    "acme.com", "www.acme.com/careers", "acme\u3002com" and
    "acme.com/careers was empty". Free words - "no careers page \u2014
    checked the footer", "100% sure: no jobs page", "Caf\u00e9 site,
    nothing" - give no host name, so they are no address; _desk_reading
    reads such words as a host that will not encode, and holds them as an
    address not written plainly though they name none."""
    typed = str(u or "")
    read = re.sub(r"[\t\n\r]", "", typed).strip(_C0_OR_SPACE)
    if re.match(r"https?:|[/\\]{2}", read, re.I):
        return True
    return any(_HOST_NAME.fullmatch(ats.refusal_key(f)) for f in _desk_reading(typed)[0] if f)


def desk_typed_addresses(value, within: bool = True) -> list:
    """The addresses a typed value is asked of (2026-12-27, review round
    14's verifiers, "comply with cloudflare"): the value itself where it
    reads as an address (_reads_as_address), and every address and host
    name desk_source_addresses finds in it (`within`, the default: the
    runs in their paths and fragments too). One reading for the three
    doors that read typed text for addresses: a "nothing here" note's text
    (nothing_note_addresses), a founding year's "where you read it"
    (act_set_founded) and an agent's quote url (proposal_rulings.
    _accept_fact), the last two through desk_source_refusal.
    act_set_founded asked desk_source_addresses alone, so a source that is
    a host outside ASCII typed on its own ("zn-stra\u00dfe.com": the sharp s
    parts the ASCII pattern's run, and https://e.com was asked) or an
    address desk_source_addresses cuts at a quote, a space or a bracket
    ("https://acme'.com/about", read as https://acme) was kept, though the
    nothing note and the quote's url asked the value itself. Free words
    ("G2", "their about page") read as no address and give none; such a
    host inside other words ("read it at zn-stra\u00dfe.com") is still read
    as the run after its sharp s, at every door (open problem
    co-desk-address-reader-limits-2026-12-27)."""
    value = str(value or "").strip()
    if not value:
        return []
    out = [value] if _reads_as_address(value) else []
    return out + [a for a in desk_source_addresses(value, within=within) if a not in out]


def nothing_note_addresses(value) -> list:
    """The addresses a "nothing here" note's value is asked of, beside the
    page it was taken on and the company (2026-12-27, review round 12's
    open questions; R4: a refused board is unread, never zero): the value
    itself where it reads as an address (_reads_as_address), and every
    address and host name its words name (desk_source_addresses, its
    query, path and fragment runs included), wherever in the text it
    stands - so "www.acme.com answers HTTP 403", "nothing at
    acme.com/careers, checked twice" and "//acme.com/careers" are each
    asked of acme.com. Free words that name no host ("no careers page -
    checked the footer", "100% sure: no jobs page", "Caf\u00e9 site,
    nothing listed") give none. act_task_note asks these when the note is
    sent, apply_task_notes.held_back again before it is applied. Since
    review round 14 this is desk_typed_addresses, the reading the two
    founding-year doors share."""
    return desk_typed_addresses(value)


def _uts46_char(ch: str) -> str:
    """One code point as UTS 46 maps it (STD3 rules off, non-transitional):
    U+3002, U+FF61 and U+FF0E are ".", an ignored one is "", a letter is
    lower case; a code point UTS 46 rejects is kept as it is."""
    import idna
    try:
        return idna.uts46_remap(ch, std3_rules=False, transitional=False)
    except idna.IDNAError:
        return ch


def _host_will_not_encode(u) -> bool:
    """Whether the host of `u`, read as ats.refusal_key reads it, does not
    read or will not take its UTS 46 form (idna.encode(host, uts46=True)
    raises); False for no host at all."""
    import idna
    host = _host_read(str(u or ""))
    if host is None:
        return True
    try:
        if host:
            idna.encode(host, uts46=True)
    except idna.IDNAError:
        return True
    return False


def desk_source_refusal(cid, source, companies: list | None = None) -> str:
    """Why a founding year or a location read at `source` is not kept, or
    "" (2026-12-27, review round 14's verifiers, "comply with cloudflare"):
    the one hold of the two doors that keep such a fact - act_set_founded,
    for the page belt's Founded editor's "where you read it" (the Founding
    year tab's Save sends none), and proposal_rulings._accept_fact, for an
    agent's quote url. desk_refusal of the company with its own addresses
    (`own`) and of desk_typed_addresses(source); where that names nothing,
    DESK_UNPLAIN_WHY where a host the source itself, its addresses or
    their queries name does not read or will not take its UTS 46 form
    (_host_will_not_encode over desk_typed_addresses(source, within=False):
    a host-like run in a path or a fragment is asked only of the refusal
    rule, so a file name too long for UTS 46 holds nothing). Round 13's
    two doors asked different lists: the quote's url itself was asked, the
    source itself was not, so these three - hosts that will not encode,
    which desk_source_addresses cuts to https://acme, to https://ac and
    https://me.com/about, and to https://acme - were held at the Proposals
    tab and kept at the Founded editor: "https://acme'.com/about",
    "https://ac me.com/about", "https://acme(x).com/about". Not shared:
    act_set_founded alone refuses a source over FOUNDED_SOURCE_MAX
    characters, before it is read; _accept_fact alone holds a quote url
    that reads as no address."""
    held = desk_refusal(cid, desk_typed_addresses(source), companies=companies, own=True)
    if held:
        return held
    return (DESK_UNPLAIN_WHY if any(_host_will_not_encode(u) for u in desk_typed_addresses(source, within=False))
            else "")


def desk_source_addresses(text, within: bool = True) -> list:
    """Every web address a "where you read it" answer names, to ask the
    refusal rule of (2026-12-26, "comply with cloudflare"): an http(s)
    address as typed, and one typed without its scheme ("acme.com/about",
    "www.acme.com", "their about page (acme.com)") read as https - a
    schemeless address is the same site, and leaving it unasked let a
    posts-at note naming a refused host be staged (review, 2026-12-26).
    Free words ("their LinkedIn page", "Crunchbase") name none. A word
    that only looks like a host ("St.Louis") is asked too, and costs
    nothing: no refusal is recorded against it.

    ODD SPELLINGS TOO (review round 9): "//acme.com/about", "https:/acme.com",
    "ftp://acme.com", "acme.com—about page", "acme[.]com", a full-width or
    zero-width-spaced host and a percent-encoded one all reached a refused
    host past this, though a browser opens each. The text is read in its
    compatibility form with zero-width characters taken out and "[.]"
    written ".", every host-like run inside a word is asked as well as the
    whole word, and an http(s) address is asked percent-decoded too.

    HOSTS NAMED IN A QUERY (review round 11): the query of every address
    found above (urlsplit's) is percent-decoded, read in its compatibility
    form and mapped as UTS 46 maps it where it is not all ASCII, and cut at
    white space, "+", "&", "=", "?", "/" and ":"; every host-like run in
    each piece is asked as an https address too. So
    "?q=when+was+acme.com+founded", "?q=acme.com" and
    "/url?q=https://acme.com/about" are each asked of acme.com as well as
    of the search engine - the strict direction: round 10 said this of
    every query, and only a query whose words a decoded "%20" parted was
    asked so.

    AS UTS 46 READS IT (review round 10): a host written with U+3002 or
    U+FF61 for its dots, or with a character UTS 46 ignores (U+034F,
    U+FE0F, U+180B, U+2063), named the refused host to a browser and
    another host, or none, here - written with no scheme, such a host
    named nothing at all. So a text that is not all ASCII has, after its
    compatibility form, each code point mapped as UTS 46 maps it
    (idna.uts46_remap, STD3 rules off, non-transitional; a code point it
    rejects is kept as it is) before it is cut into words: those dots are
    "." and those characters gone; so is a word's percent-decoded form
    before the host-like runs inside it are found. Each address found is
    then asked through desk_refusal, which asks a host that is not plain
    ASCII in its UTS 46 form (_desk_reading), and desk_source_refusal
    (act_set_founded, proposal_rulings._accept_fact) refuses the year
    where a host the addresses above name will not encode
    (_host_will_not_encode; the runs in paths and fragments, below,
    aside).

    AND IN A PATH OR A FRAGMENT (2026-12-27, review round 11's open
    question; R2: a refusal leaves the host alone, and nothing gets round
    it): with `within` (the default), each address's path and fragment are
    read the same way, so a year quoted from an archived or cached copy of
    a refused site's page - "web.archive.org/web/2020/https://acme.com/about",
    "archive.ph/https://acme.com", "https://archive.org/details/acme.com",
    "...#q=acme.com" - is asked of acme.com, as one quoted from the site
    is. A run there that names a host which never refused costs only the
    question: "St.Louis", "report.pdf" and the like are asked and hold
    nothing, and desk_source_refusal's hold for a host that will not encode
    reads the addresses without these runs (`within` False), so a long file
    name in a path, which UTS 46 will not take, holds nothing either. A
    version number ("2.1.0") is no host-like run at all."""
    import unicodedata
    text = unicodedata.normalize("NFKC", str(text or ""))
    if not text.isascii():
        text = "".join(_uts46_char(ch) for ch in text)
    text = re.sub(r"[\u200b-\u200d\u2060\ufeff\u00ad]", "", text)
    text = re.sub(r"[\[({]\s*(?:\.|dot)\s*[\])}]", ".", text, flags=re.I)
    out = []
    for tok in re.findall(r"[^\s()<>\[\]{},;\"']+", text):
        tok = tok.rstrip(".:!?")
        if re.match(r"https?://", tok, re.I):
            out.append(tok)
            plain = urllib.parse.unquote(tok)
            if plain != tok:
                out.append(plain)
        elif _SCHEMELESS.fullmatch(tok):
            out.append("https://" + tok)
        inner = urllib.parse.unquote(tok)
        if not inner.isascii():                    # (a dot or an ignored character percent-encoded)
            inner = "".join(_uts46_char(ch) for ch in unicodedata.normalize("NFKC", inner))
        for m in _SCHEMELESS.finditer(inner):
            if "https://" + m.group(0) not in out and m.group(0) != tok:
                out.append("https://" + m.group(0).rstrip(".:!?"))
    for address in list(out):
        try:
            parts = urllib.parse.urlsplit(address)
        except ValueError:          # (one urlsplit will not split - a '[' or ']' out of place - adds none)
            continue
        _named_runs(parts.query, out)
    if within:
        for address in list(out):
            try:
                parts = urllib.parse.urlsplit(address)
            except ValueError:
                continue
            _named_runs(parts.path, out)
            _named_runs(parts.fragment, out)
    return out


def _named_runs(part: str, out: list) -> None:
    """Every host-like run in `part` - a query, a path or a fragment of an
    address desk_source_addresses found - added to `out` as an https address
    where `out` does not hold it already: `part` percent-decoded, in its
    compatibility form and mapped as UTS 46 maps it where it is not all
    ASCII, cut at white space, "+", "&", "=", "?", "/" and ":"."""
    import unicodedata
    part = urllib.parse.unquote(part or "")
    if not part.isascii():
        part = "".join(_uts46_char(ch) for ch in unicodedata.normalize("NFKC", part))
    for piece in re.split(r"[\s+&=?/:]+", part):
        for m in _SCHEMELESS.finditer(piece):
            named = "https://" + m.group(0).rstrip(".:!?")
            if named not in out:
                out.append(named)


def desk_refused_board(why: str, page_read: bool = False) -> dict:
    """The error the page belt's Add board (page_belt.act_board), and Set
    board (act_set_board: the No board found tab's Save, the Ask box's
    proposal), give when desk_refusal names the company, the pasted address
    or the board it names (2026-12-26, "comply with cloudflare": a board read
    off a refused site by a person's browser is that site asked again).
    Nothing is written, and "Wire it anyway" is not offered: no `mismatch`.
    `page_read`: the pasted page was read before the board it names was
    found refused."""
    asked = ("The page was read, and the board it names was not asked. Nothing was written"
             if page_read else "Nothing was asked and nothing was written")
    tail = _refused_tail(why, "a board is wired only once it can be checked against that record",
                         "a board is wired only once its addresses are typed plainly",
                         "a board read off a site that refused the crawler is not wired by hand either")
    return {"error": f"Not wired: {desk_skipped(why)}. {why[:1].upper()}{why[1:]}. {asked}: {tail} "
                     f"(owner, 2026-12-25: \"comply with cloudflare\").",
            "refused": True}


def act_vendor_scope(body: dict) -> dict:
    """Rule one horizontal vendor. Stored by name-key so it is asked once.

    The ruling carries an author and a reason, not because anything reads
    them today, but because a ruling without them cannot be scored, trusted,
    or used to teach the classifier later, and neither can be added after
    the fact.
    """
    name, call = body.get("name"), body.get("call")
    if not name or call not in ("in", "sled", "out"):
        return {"error": "need a name and a call of in, sled or out"}
    d = read("vendor_scope_decisions.json", {})
    d[_vkey(name)] = {"call": call, "name": name,
                      "on": dt.date.today().isoformat(), "at": now(),
                      "by": (body.get("by") or "owner").strip(),
                      "why": (body.get("why") or "").strip() or None,
                      "saw": {"description": body.get("description"),
                              "website": body.get("website"),
                              "source_event": body.get("source_event")}}
    bad = save_decisions("vendor_scope_decisions.json", d, "vendor-scope",
                         why=(body.get("why") or ""),
                         by=(body.get("by") or "owner"))
    if bad:
        return {"error": bad}
    # SAY WHAT HAPPENS, NOT WHAT SHOULD. "will be added as a full company"
    # was a promise nothing kept: no script reads an "in" or "sled" call and
    # lands the vendor on the map, so 57 rulings sat recorded and unacted on
    # while the door said otherwise. Until an applier exists (it is listed
    # under 'what is undone'), the truthful message is that the call is on
    # record and the queue will stop asking.
    msg = {"in": "recorded; the nightly run hands it to the candidate queue, "
                 "and it lands on the map once a card gives it a sector",
           "sled": "recorded as SLED-only; same path as 'in', and the flag "
                   "rides along to the landed company",
           "out": "left off the board"}[call]
    return {"ok": True, "message": f"{name}: {msg}"}


def q_submissions(companies, board) -> list:
    """Pending submissions, in the shape admin.html actually renders.

    THE SAME MISMATCH THE ACQUISITIONS QUEUE HAD. submissions.json stores `at`,
    `by` and `context`; RENDER.submissions reads `on`, `submitted_by` and
    `note`. So the row printed "sent undefined", never said who sent it, and
    swallowed the context field entirely - which on the one pending submission
    is a paragraph explaining that civira.com never mentions government
    anywhere and that this is a scope call rather than a regex's.

    The most useful thing on the card was the thing that did not render.

    Mapped here rather than in the page for the reason the acquisitions fix
    gives: the renderer's names are the intended ones, so making the producer
    agree is one direction of change.
    """
    subs = read("submissions.json", {"items": []})
    names = {c["id"]: c["name"] for c in companies}
    out = []
    for i in subs["items"]:
        if i.get("status") != "pending":
            continue
        at = i.get("at") or ""
        out.append({**i,
                    "company": names.get(i.get("company_id")),
                    # a timestamp is not a date, and the card says "sent <x>"
                    "on": i.get("on") or at[:10],
                    "submitted_by": i.get("submitted_by") or i.get("by"),
                    "note": i.get("note") or i.get("context")})
    return out


def q_leads(companies, board) -> list:
    """No board we can read, but a sales title was seen in the page text.

    Split out of the 707-row No-board-found pile because these are not the
    same job. A row here has EVIDENCE: govtech-dock's page scan found a
    quota-carrying title in the text of that careers page and could not
    enumerate the posting behind it. Somebody opening this page will find a
    live role most of the time.

    The other 632 are a person guessing where a company might hide a board.
    Mixing 75 warm doors into 707 cold ones is how the warm ones never get
    opened, and the public card already tells a visitor these are leads - the
    admin was the only place that could not see them.
    """
    orgs = {o["id"]: o for o in board.get("organizations", [])}
    out = []
    for c in companies:
        if is_dismissed("leads", c["id"]):
            continue
        o = orgs.get(c["id"]) or {}
        if not o.get("scan_lead"):
            continue
        # AN ANSWERED QUESTION IS NOT A QUEUE ROW. This queue asks "where do
        # they post?", and posts_at IS that answer - so a company that has one
        # kept coming back and being ruled again. The owner recorded AMCS on
        # the morning this accept path shipped and met it again the same
        # afternoon. Adding a way to say yes without honouring the yes is
        # worse than having no way to say it: the ruling looks lost.
        if c.get("posts_at"):
            continue
        h = c.get("hiring") or {}
        out.append({"id": c["id"], "name": c["name"], "sector": c["sector"],
                    "website": c.get("website"),
                    "board": (c.get("ats") or {}).get("ref"),
                    "note": h.get("note") or "",
                    "checked": h.get("checked"),
                    # NOT build_board.TIER (known divergence): Public Safety 1 here, TIER-None sectors 2
                    "tier": 1 if c["sector"] in ("General Gov", "Public Safety",
                                                 "Public Works", "Parks & Rec") else 2})
    out.sort(key=lambda r: (r["tier"], r["name"].lower()))
    return out


def proposal_warn(r: dict, c: dict | None) -> str | None:
    """WHOSE PAGE DID IT READ. The top two read proposals were Aladtec, read
    off tcpsoftware.com, and Nedap Identification Systems, read off nedap.com's
    group careers page - the two traps CLAUDE.md names. Accepting either files
    a parent's requisitions under a subsidiary, the false "Yes" this project
    exists to refuse. The agent cannot know; the queue can say, and so can the
    applier, which is why this is one function and not two copies.

    An ATS host is not another company: greenhouse.io is the filing cabinet.
    edovo.org against edovo.com is one company with two TLDs. Same
    second-level name means same outfit.
    """
    ev, site = r.get("evidence") or "", (c or {}).get("website") or ""
    if not (ev and site):
        return None

    def _root(u):
        h = (urllib.parse.urlparse(u).hostname or "").lower().replace("www.", "")
        bits = h.split(".")
        return ".".join(bits[-2:]) if len(bits) >= 2 else h

    _name = lambda u: _root(u).rsplit(".", 1)[0]
    if (_root(ev) and _root(site) and _root(ev) != _root(site)
            and _name(ev) != _name(site) and _root(ev) not in ATS_HOSTS):
        return (f"read off {_root(ev)}, which is not {r.get('name')}'s own "
                f"domain - check whose requisitions these are before accepting")
    return None


def q_proposals(companies, board) -> list:
    """What the agents proposed, waiting on a person.

    agents.py has written into data/agent_proposals.json since August and
    admin.py never imported it, so 85 proposals - 24 of them carrying real
    postings read off pages no fetcher can enumerate - have sat pending with
    nowhere to be accepted. The brief-out/proposal-in spine was built and its
    other end was missing.

    Every row shows what the agent SAW, because that is the rule: store the
    input alongside the answer or the ruling teaches the classifier nothing.
    A proposal claiming high confidence with no evidence is not shown as a
    confident one - intake already refuses those, and this queue would be the
    place they arrived if it ever stopped.
    """
    # A DICT keyed "read:<company-id>", not a list. read() enforces the shape
    # against its default and would hand back an empty list for a dict file,
    # silently - which is exactly what it did on the first run of this, and is
    # the shape contract working rather than failing.
    raw = read("agent_proposals.json", {})
    # THE STORE KEY IS THE ROW'S IDENTITY, and .values() threw it away. The
    # stored row carries no `key` of its own, so the fallback below rebuilt
    # one as `<kind>:<id>` - right for `board:acme`, wrong for every key with
    # a third segment. `fact:location:athletify` came back as `fact:athletify`
    # and `claim:<id>:<at>` as `claim:<id>`, neither of which is in the store,
    # so a ruling made from this tab answered "no proposal on file under ..."
    # and 20 fact proposals could not be ruled from the queue that listed
    # them. q_profiles already carried the key, by an identity map. Attached
    # to a COPY: a key written into the value it is keyed by is a second copy
    # of the same fact, and the one that can disagree.
    rows = ([dict(v, key=k) for k, v in raw.items() if isinstance(v, dict)]
            if isinstance(raw, dict) else raw)
    by_id = {c["id"]: c for c in companies}
    renamed = group_names.renamed_of(read("schema.json", {}))
    out = []
    for r in rows:
        if not isinstance(r, dict) or r.get("status") != "pending":
            continue
        # WRITE-UPS HAVE THEIR OWN TAB. A category of them lands in one batch
        # behind a gate review; what a person looks at one by one is the
        # exceptions, and q_profiles is that list. 104 pending Police
        # write-ups sat in this queue for a morning and buried the 27 reads.
        if r.get("kind") == "profile":
            continue
        # AND BUYER ANSWERS, FOR THE SAME REASON AND AT TEN TIMES THE SCALE.
        # 1,447 companies can be asked who buys off pages already on disk;
        # they land a category at a time behind promote_profiles --gate-buyer,
        # and listing them here would bury every read and board proposal under
        # a queue nobody is meant to click through one by one. proposal_rulings
        # still answers for the kind, so the web admin and gate.py can rule one.
        if r.get("kind") == "buyer":
            continue
        if is_dismissed("proposals", r.get("id", "")):
            continue
        c = by_id.get(r.get("id"))
        posts = r.get("postings") or []
        # WHOSE PAGE DID IT READ. The top two proposals in this queue are
        # Aladtec, read off tcpsoftware.com, and Nedap Identification Systems,
        # read off nedap.com's group careers page - the two traps CLAUDE.md
        # names by name. Accepting either would file a parent's requisitions
        # under a subsidiary, which is the false "Yes" this project exists to
        # refuse. The agent cannot know; the queue can say.
        # a co-bidder suggestion's evidence is a government's bid document,
        # never a careers page: the requisitions warning means nothing for it
        warn = None if r.get("kind") == "cobid" else proposal_warn(r, c)
        out.append({
            # THE STORE KEY TRAVELS WITH THE ROW. A ruling is made on a key,
            # and a row that carries only the company id cannot say which of
            # a company's several proposals (a read AND a board, say) it is.
            "key": r.get("key") or f"{r.get('kind')}:{r.get('id')}",
            "id": r.get("id"), "name": r.get("name") or (c or {}).get("name"),
            "warn": warn,
            "kind": r.get("kind"), "by": r.get("by"), "at": r.get("at"),
            "confidence": r.get("confidence"),
            "evidence": r.get("evidence"),
            "why": r.get("why"),
            "none_found": bool(r.get("none_found")),
            "n": len(posts),
            "postings": posts[:8],
            "saw": r.get("saw"),
            "sector": (c or {}).get("sector"),
            # kind-specific evidence, so one renderer can draw every kind
            # from a table rather than a per-kind function that nobody
            # writes - which is how this queue came to have none
            "rivals": r.get("rivals"),
            "ats_type": r.get("ats_type"), "ats_ref": r.get("ats_ref"),
            "rows": r.get("rows"), "sample": r.get("sample"),
            # A CLAIM PROPOSAL IS ITS `edit` AND NOTHING ELSE. admin.html's
            # claim renderer reads `p.edit` for the domain, the kind and the
            # words; this row never carried it, so a claimant's correction
            # drew as "Sent by somebody at: unknown domain / Kind: undefined"
            # and the owner ruled on a blank. The renderer was right the whole
            # time - it was never handed anything to draw.
            "edit": r.get("edit"),
            # a co-bidder suggestion: the pair and every solicitation both bid
            # on, each with the government's document to open
            "cobid": r.get("cobid"),
            # under the names the groups carry now (_now_named)
            **dict(zip(("proposed_sector", "proposed_category"),
                       _now_named(r.get("sector"), r.get("category"), renamed)
                       if r.get("kind") == "bucket" else (None, None))),
            "filed_now": (r.get("saw") or {}).get("filed_now"),
        })
    # the ones that found something first: a proposal with postings is a
    # decision worth making today, and "read produced nothing" is a record
    # rather than a task.
    out.sort(key=lambda r: (r["none_found"], not r["warn"], -(r["n"] or 0),
                           r["name"] or ""))
    return out


def _claim_words(items: list) -> list:
    """The proposals tab's claim rows with what the claimant sent, read back
    from KV for this one response.

    PRIVATE UNTIL A PERSON REVIEWS IT (owner, 2026-11-25). A claim row in
    agent_proposals.json is a stub (sync_claims.public_edit) and the words
    stay in their claimprop: record, so the person deciding reads them here,
    on the owner's own machine, and nowhere else: a COPY of each row, never
    written back. q_proposals itself stays a reader of files - the batch
    piles, the page belt and the counts call it, and none of them needs the
    words - so only the tab's own route asks KV. A row this desk cannot read
    (no CF_* variables here, or a record past its 90 days) carries
    `held_unread`, and admin.html says where the words are and why."""
    import sync_claims
    kv = None
    out = []
    for r in items:
        ed = r.get("edit") if isinstance(r, dict) else None
        if not isinstance(ed, dict) or r.get("kind") != "claim" or not ed.get("held"):
            out.append(r)
            continue
        if kv is None:
            kv = sync_claims._kv() or False
        got, why = sync_claims.held_edit(ed, kv or None)
        out.append(dict(r, edit=got if got is not None else dict(ed, held_unread=why)))
    return out


def profile_dismissed(key: str, row: dict) -> bool:
    """Is THIS draft dismissed? A dismissal that names the draft it saw
    (saw.at, the draft's own timestamp) covers that draft only: the writer
    reuses the key for the company's next draft, and a dismissal that hid
    every future draft would hide the fresh one a dismissal usually asks
    for. A dismissal with no saw.at covers the key, as it always did."""
    rec = dismissed().get("profiles", {}).get(key)
    if rec is None:
        return False
    at = ((rec.get("saw") or {}) if isinstance(rec, dict) else {}).get("at")
    return at is None or at == ((row or {}).get("at") or (row or {}).get("proposed_on"))


def q_profiles(companies, board) -> list:
    """Company write-ups that need a person: refused by the door, or written
    at medium, low or unsure confidence.

    This is the gate review as a tab. A category's write-ups land in one
    batch (promote_profiles.py --land) after --gate has printed the
    exceptions; those same exceptions live here so they can be ruled one at
    a time between batches, sentence beside quote beside URL. High-confidence
    write-ups that passed the door are NOT here: reading 2,000 of them one by
    one is the load the owner ruled out ("door only, add some gate reviews"),
    and the 5% sample of them stays in the CLI gate review.

    A refused row cannot be accepted from here or anywhere: the door said a
    sentence is not on the company's pages. It can be dismissed, which hides
    it from this list and changes nothing else; the writer's next pass for
    that company is a fresh proposal.
    """
    raw = read("agent_proposals.json", {})
    rows = list(raw.values()) if isinstance(raw, dict) else raw
    keys = {id(v): k for k, v in raw.items()} if isinstance(raw, dict) else {}
    by_id = {c["id"]: c for c in companies}
    # WHAT A REVIEWER SAID ABOUT A DRAFT, kept on this machine only
    # (data/review_notes.json is gitignored): reviewers quote pages, and pages
    # name people, and none of that belongs in the public repo.
    review_notes = read("review_notes.json", {})
    review_notes = review_notes if isinstance(review_notes, dict) else {}
    out = []
    for r in rows:
        if not isinstance(r, dict) or r.get("kind") != "profile":
            continue
        key = r.get("key") or keys.get(id(r)) or f"profile:{r.get('id')}"
        st, conf = r.get("status"), (r.get("confidence") or "unsure")
        if st == "refused":
            pass
        elif st == "pending" and conf in ("medium", "low", "unsure"):
            pass
        else:
            continue
        if profile_dismissed(key, r):
            continue
        c = by_id.get(r.get("id")) or {}
        # A REFUSED ROW KEEPS ITS DRAFT UNDER "proposal" (agents.ingest), and
        # this read only the top level, so a refused write-up showed its
        # refusal and none of its sentences: a person was asked to rule on
        # text they could not see. Read from wherever the draft is.
        src = r if r.get("paragraphs") else (r.get("proposal") or {})
        # a refused draft may be refused FOR its shape: clean it so the tab
        # can draw it (a paragraph that is not a list, a sentence that is
        # not an object)
        raw_paras = src.get("paragraphs")
        clean = [[s for s in para if isinstance(s, dict)] for para in raw_paras
                 if isinstance(para, list)] if isinstance(raw_paras, list) else []
        pages = ((r.get("saw") or src.get("saw") or {}).get("pages") or [])
        out.append({"key": key, "id": r.get("id"), "name": c.get("name") or r.get("name") or r.get("id"),
                    "sector": c.get("sector"), "category": c.get("category"),
                    "website": c.get("website"), "confidence": conf, "status": st,
                    "refused_why": r.get("refused_why"), "why": r.get("why"),
                    "evidence": r.get("evidence"), "paragraphs": clean,
                    "quote": src.get("quote") if isinstance(src.get("quote"), dict) else None,
                    "pages": [x.get("url") for x in pages if isinstance(x, dict)],
                    "by": r.get("by"), "at": r.get("at") or r.get("proposed_on"),
                    # what a reviewer said about this draft, shown on the card
                    "review_note": review_notes.get(key)})
    order = {"refused": 0, "pending": 1}
    conf_order = {"unsure": 0, "low": 1, "medium": 2}
    out.sort(key=lambda x: (order.get(x["status"], 9), conf_order.get(x["confidence"], 9), x["name"] or ""))
    return out


# ---------------------------------------------------------------- users
# WHO MAY REACH WHAT, decided by the owner and nobody else. Cloudflare Access
# says who a person IS (an email, verified by a code sent to it); this file
# says what that person may do here: "admin" rules queues from the web admin,
# "hunter" is the closed Job Hunter beta. The owner holds every role and
# cannot be revoked or granted from this board.
#
# NO ADDRESS IS EVER STORED. The repo is about to go public and an email is
# a person. What is stored is sha256 of the lower-cased address, which is
# enough for the login endpoint to recognise a signed-in person and useless
# to anyone reading the file. The owner types an address once to grant;
# the board shows the handle and the label the owner gave, never the address.
#
# THIS BOARD IS THE OWNER'S. The desk admin (this process, on the owner's
# machine) is the owner by construction. When it reaches the web admin, the
# tab must be drawn only for a session whose role is owner; a staff admin
# granting admin is how a two-person team becomes a twenty-person one.
USER_ROLES = ("admin", "hunter")
HANDLE = re.compile(r"^[a-z][a-z0-9-]{1,23}$")


def email_key(email: str) -> str:
    return hashlib.sha256((email or "").strip().lower().encode("utf-8")).hexdigest()


def read_users() -> dict:
    u = read("users.json", {})
    return u if isinstance(u, dict) else {}


def q_users(companies, board) -> list:
    """Everyone with access, owner first. Revoked people stay listed, marked,
    so a revocation is visible rather than a row that vanished."""
    rows = []
    for handle, u in read_users().items():
        if not isinstance(u, dict):
            continue
        rows.append({"handle": handle, "label": u.get("label") or "",
                     "roles": list(u.get("roles") or []),
                     "granted_on": u.get("granted_on"), "granted_by": u.get("granted_by"),
                     "revoked_on": u.get("revoked_on"),
                     "owner": "owner" in (u.get("roles") or [])})
    rows.sort(key=lambda r: (not r["owner"], bool(r["revoked_on"]), r["handle"]))
    return rows


def act_user_grant(body: dict) -> dict:
    """Grant roles to a person by email; the file keeps the hash and a handle."""
    email = (body.get("email") or "").strip()
    handle = (body.get("handle") or "").strip().lower()
    roles = [r for r in (body.get("roles") if isinstance(body.get("roles"), list) else [])
             if isinstance(r, str)]
    label = (body.get("label") or "").strip()[:80]
    by = body.get("by") or "owner"
    users = read_users()
    # A GRANT FROM THE WEB ARRIVES AS A HASH. rule.js hashes the address at
    # the edge and records only email_sha256, so the applier cannot hand this
    # an address - and must not, since nothing here may hold one.
    pre = (body.get("email_sha256") or "").strip().lower()
    if pre and not re.fullmatch(r"[0-9a-f]{64}", pre):
        return {"error": "email_sha256 is not a sha256 hex digest"}
    if handle in users and not email and not pre:
        email = None                      # re-grant by handle keeps the hash
    elif pre:
        email = None
    elif not email or "@" not in email or "." not in email.split("@")[-1]:
        return {"error": "a grant needs the person's email address; it is hashed, never stored"}
    if not HANDLE.match(handle):
        return {"error": "a handle is 2-24 characters: letters, digits, hyphens, starting with a letter"}
    bad = sorted(set(roles) - set(USER_ROLES))
    if bad:
        return {"error": f"roles this board can grant are {', '.join(USER_ROLES)}; "
                         f"not {', '.join(bad)}. The owner role is not granted from a board"}
    if not roles:
        return {"error": "grant at least one role, or revoke instead"}
    prev = users.get(handle) or {}
    if "owner" in (prev.get("roles") or []):
        return {"error": "the owner's roles are not edited from this board"}
    if email is not None or pre:
        key = pre or email_key(email)
        clash = next((h for h, u in users.items() if h != handle and isinstance(u, dict)
                      and u.get("email_sha256") == key), None)
        if clash:
            return {"error": f"that address is already on file as {clash!r}"}
        prev = dict(prev, email_sha256=key)
    users[handle] = dict(prev, roles=sorted(set(roles)), label=label or prev.get("label") or "",
                         granted_on=dt.date.today().isoformat(), granted_by=by, revoked_on=None)
    bad = save_decisions("users.json", users, "user-grant",
                         why=f"{handle}: {', '.join(sorted(set(roles)))}", by=by)
    if bad:
        return {"error": bad}
    return {"ok": True, "message": f"{handle} may now use: {', '.join(sorted(set(roles)))}",
            "user": q_users([], {})}


def act_user_revoke(body: dict) -> dict:
    handle = (body.get("handle") or "").strip().lower()
    by = body.get("by") or "owner"
    users = read_users()
    u = users.get(handle)
    if not isinstance(u, dict):
        return {"error": f"no user {handle!r}"}
    if "owner" in (u.get("roles") or []):
        return {"error": "the owner cannot be revoked"}
    users[handle] = dict(u, roles=[], revoked_on=dt.date.today().isoformat(), revoked_by=by)
    bad = save_decisions("users.json", users, "user-revoke", why=body.get("why") or handle, by=by)
    if bad:
        return {"error": bad}
    return {"ok": True, "message": f"{handle} revoked; the row stays so the revocation is visible"}


def who_is(email: str) -> dict | None:
    """The user record for a signed-in address, or None. What the login
    endpoint asks; the address goes in, a handle and roles come out."""
    key = email_key(email)
    for handle, u in read_users().items():
        if isinstance(u, dict) and u.get("email_sha256") == key and not u.get("revoked_on"):
            return {"handle": handle, "roles": list(u.get("roles") or [])}
    return None


def q_logos(companies, board) -> list:
    """Logos the nightly found by guessing, parked until a person looks.

    Owner, 2026-11-01: the nightly finds logos, and its guesses wait. An icon
    a site declares for itself goes live on its own (fetch_logos.LIVE_VIA);
    one picked out of the page's markup is parked in assets/logos/review/,
    because that is where all three wrong logos of the first batch came from -
    a customer's mark off a case study and two social-share photos. Most-hiring
    first: those are the cards most people see.
    """
    import fetch_logos as fl
    if not fl.REVIEW.exists():
        return []
    seq = companies if isinstance(companies, list) else list(companies.values())
    by_id = {c.get("id"): c for c in seq}
    hiring = {o.get("id"): o.get("open_roles", 0) or 0
              for o in (board or {}).get("organizations", [])}
    import hashlib
    log = read("logo_log.json", {})
    ruled = read("logo_rulings.json", {})
    live = {f.stem for f in fl.OUT.glob("*.*")}
    out = []
    for f in sorted(fl.REVIEW.glob("*.*")):
        cid = f.stem
        if not ID_OK.match(cid) or f.suffix.lower() not in Handler.LOGO_TYPES:
            continue
        # DECIDED, NOT YET APPLIED: tonight's run moves or deletes it
        if hashlib.sha256(f.read_bytes()).hexdigest() in ruled:
            continue
        c = by_id.get(cid) or {}
        e = log.get(cid) if isinstance(log.get(cid), dict) else {}
        size = f.stat().st_size
        out.append({"id": cid, "name": c.get("name") or cid,
                    "website": c.get("website") or "",
                    "src": "/assets/logos/review/" + urllib.parse.quote(f.name),
                    "kb": round(size / 1024, 1), "too_big": size > fl.LIVE_MAX_BYTES,
                    "via": e.get("via") or "", "url": e.get("url") or "",
                    "open_roles": hiring.get(cid, 0), "has_live": cid in live})
    out.sort(key=lambda r: (-r["open_roles"], r["name"].lower()))
    return out


def _parked_logo(body: dict):
    """(company id, its one parked file) or an error dict."""
    import fetch_logos as fl
    cid = body.get("id")
    if not isinstance(cid, str) or not ID_OK.match(cid.strip()):
        return {"error": "that is not a company id"}
    cid = cid.strip()
    files = sorted(fl.REVIEW.glob(f"{cid}.*")) if fl.REVIEW.exists() else []
    files = [f for f in files if f.stem == cid]
    if len(files) != 1:
        return {"error": f"no parked logo for {cid}" if not files
                else f"{len(files)} parked files for {cid}; expected one"}
    return cid, files[0]


def _rule_logo(cid: str, f: pathlib.Path, ruling: str, why: str, by: str,
               action: str) -> str | None:
    """Record a ruling on one parked image. Refusal message, or None.

    A RECORD ONLY, keyed by the image's sha256, journaled like every ruling:
    the desk never moves or deletes a logo file. fetch_logos.apply_rulings()
    does that on the run's side, which owns assets/logos/, so the publisher
    carries this file like any decision and Undo puts a ruling back cleanly
    (review, 2026-11-01: moving files at the desk left them unpublishable and
    blocked the checkout's fast-forward). Keyed by image, so two refusals for
    one company both stand."""
    import hashlib
    rulings = dict(read("logo_rulings.json", {}))
    log = read("logo_log.json", {})
    e = log.get(cid) if isinstance(log.get(cid), dict) else {}
    rulings[hashlib.sha256(f.read_bytes()).hexdigest()] = {
        "company": cid, "ruling": ruling, "file": f.name,
        "via": e.get("via"), "url": e.get("url"), "why": (why or "")[:200],
        "by": by or "owner",
        "at": dt.datetime.now().astimezone().isoformat(timespec="seconds")}
    return save_decisions("logo_rulings.json", rulings, action, why=why or "", by=by or "owner")


def act_logo_accept(body: dict) -> dict:
    """"Use this logo": recorded now, live after tonight's run moves it up."""
    import fetch_logos as fl
    got = _parked_logo(body)
    if isinstance(got, dict):
        return got
    cid, f = got
    if any(fl.OUT.glob(f"{cid}.*")):
        return {"error": f"{cid} already has a live logo; refuse this one instead"}
    if f.stat().st_size > fl.LIVE_MAX_BYTES:
        return {"error": f"{f.stat().st_size // 1024}KB is over the "
                         f"{fl.LIVE_MAX_BYTES // 1000}KB a live logo may be; refuse "
                         f"it, or shrink it on the Mac first (scripts/shrink_logos.py)"}
    bad = _rule_logo(cid, f, "accept", "", body.get("by"), "logo-accept")
    if bad:
        return {"error": bad}
    return {"ok": True, "message": f"{cid}: accepted; tonight's run puts it on the board"}


def act_logo_refuse(body: dict) -> dict:
    """"Not theirs": recorded now; tonight's run deletes it, never takes that
    image again, and looks once more on their site."""
    got = _parked_logo(body)
    if isinstance(got, dict):
        return got
    cid, f = got
    bad = _rule_logo(cid, f, "refuse", body.get("why") or "", body.get("by"), "logo-refuse")
    if bad:
        return {"error": bad}
    return {"ok": True, "message": f"{cid}: refused; tonight's run removes it and "
                                   f"looks once more on their site"}


def scrub_split(companies, board) -> tuple[list, list, str]:
    """(offered, held back, unread) of the Scrub tab: page_belt.q_scrub's rows
    split by desk_refusal (_DeskRefusals.of_row), as act_worklist splits its
    queues. `unread` is the reason when the crawler's record of refused sites
    would not read (then no row with an address is offered), else "".

    THE SCRUB TAB SENDS NO PERSON TO A SITE THAT REFUSED THE CRAWLER
    (2026-12-26, "comply with cloudflare"). The tab lists every careers page
    that reads nothing, and a refused page reads nothing; each row offered
    "open their careers page" in a new tab and an Add board box, so a person's
    browser became the way round the refusal. A row whose company, page,
    website, board or openings page desk_refusal names is held back: not
    listed, not in the tab's badge (badge_count counts what QUEUES["scrub"]
    gives), and counted only in the one line /api/queue/scrub sends as
    `held`."""
    rows = _page_belt().q_scrub(companies, board)
    held = _DeskRefusals(companies, board)
    offered, kept_back = [], []
    for r in rows:
        (kept_back if held.of_row(r) else offered).append(r)
    return offered, kept_back, held.unread


def q_scrub(companies, board) -> list:
    """The Scrub tab as the desk lists it: page_belt.q_scrub less every row on
    a site that refused the crawler (scrub_split)."""
    return scrub_split(companies, board)[0]


# The queues whose route also says how many rows it held back for a refusal:
# {queue: splitter(companies, board) -> (offered, held back, unread)}, where
# the splitter's offered rows are QUEUES[queue]'s (the Founding year tab's
# since 2026-12-26, "comply with cloudflare": founded_split)
HELD_SPLIT = {"scrub": scrub_split, "founded": founded_split}
# ...and of those, the ones whose badge counts only the rows due
# (badge_count), so their held line says how many of the held rows are due
HELD_DUE = {"scrub"}


QUEUES = {"users": q_users, "profiles": q_profiles, "proposals": q_proposals, "leads": q_leads, "boardfound": _q_board_proposals, "founded": q_founded, "miscategorized": q_miscategorized, "vendors": q_vendor_scope, "scope": q_scope, "submissions": q_submissions, "duplicates": q_duplicates, "websites": q_websites, "boards": q_boards, "blocked": q_blocked, "sources": q_blocked_sources, "problems": q_problems,
          "placement": q_placement, "unclassified": q_unclassified,
          "acquisitions": q_acquisitions, "review": q_review,
          "calendar": _q_calendar, "sweeps": q_sweeps, "floornames": q_floornames, "sitemedium": q_sitemedium,
          "signedoff": lambda companies, board: _page_belt().q_signedoff(companies, board),
          "scrub": q_scrub,
          "suppliers": q_supplier_sites, "logos": q_logos}


def publish_status() -> dict:
    """What the desk publisher last did, for the belt: pushed and live,
    waiting for quiet or for the 30-minute gap, paused, or refused."""
    st = read("publish_state.json", {})
    last = st.get("last") if isinstance(st.get("last"), dict) else {}
    live = st.get("live") if isinstance(st.get("live"), dict) else {}
    # INSTALLED IS A FACT ABOUT THIS MACHINE, and the belt said "edits go live
    # within about 30 min" for a week after the owner uninstalled the
    # publisher (2026-09-28): publish_state.json kept its last "pushed" and
    # nothing asked whether launchd would ever run the script again.
    import publish
    plist = pathlib.Path.home() / "Library" / "LaunchAgents" / f"{publish.LABEL}.plist"
    return {"outcome": last.get("outcome"), "at": last.get("at"),
            "why": (last.get("why") or "")[:300],
            "last_push": (st.get("last_push") or {}).get("at"),
            "live": live.get("conclusion"), "pending": bool(st.get("pending_sha")),
            "installed": plist.exists()}


@contextlib.contextmanager
def desk_lock():
    """The lock scripts/publish.py takes to snapshot and to sync. A file lock,
    so it holds across processes; the admin is single-threaded, so it never
    contends with itself."""
    import fcntl
    p = DATA / ".admin.lock"
    with open(p, "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def badge_count(key: str, rows: list) -> int:
    """The number on a tab. The Scrub tab lists the whole standing job, swept
    rows included with the day they come due; its badge is what is DUE, or
    two sweeps leave the number where it was."""
    if key == "scrub":
        return sum(1 for r in rows if isinstance(r, dict) and r.get("due"))
    return len(rows)


def _page_belt():
    import page_belt
    return page_belt

LABEL = {"users": "Users", "profiles": "Write-ups to check", "proposals": "Agent proposals", "leads": "Warm leads", "boardfound": "Boards we found", "founded": "Founding year", "miscategorized": "Wrong bucket", "vendors": "Vendor scope", "scope": "Scope review", "submissions": "Submissions", "duplicates": "Duplicates", "websites": "Missing websites",
         "boards": "No board found", "blocked": "Blocked boards", "sources": "Blocked sources", "problems": "Open problems", "placement": "Wrong placement",
         "unclassified": "Unclassified roles", "acquisitions": "Acquisitions",
         "review": "Website review", "calendar": "Conference dates",
         "sweeps": "Conference floors",
         "floornames": "Floor names held for you",
         "sitemedium": "On the site at medium confidence",
         "signedoff": "Open on approved pages",
         "scrub": "Scrub",
         "suppliers": "Supplier websites",
         "logos": "Logos to check"}


# ---------------------------------------------------------------- actions

# Fields that name another company rather than describing this one. They are
# the only fields where inheriting a value can turn a fact into nonsense.
SELF_POINTERS = ("parent", "board_owner")


def _points_at(value, company: dict) -> bool:
    """Does this pointer name the company it would be written onto?"""
    if not isinstance(value, str):
        return False
    v = ident(value)
    return bool(v) and v in {ident(company.get("name") or ""),
                             ident((company.get("id") or "").replace("-", " "))}


def _merge_aliases(keep_aliases, drop_aliases, drop_name: str) -> list:
    """Every name either side answered to, in a stable order, no duplicates."""
    out, seen = [], set()
    for name in list(keep_aliases or []) + list(drop_aliases or []) + [drop_name]:
        if not isinstance(name, str) or not name.strip():
            continue
        key = ident(name) or name.strip().lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(name.strip())
    return out


def _merge_notes(keep_notes, drop_notes) -> list:
    """Both records' notes, deduplicated by their text.

    The same evidence note was written onto four sibling brands at once, so
    concatenating without a dedupe would stack four identical paragraphs on
    the survivor.
    """
    out, seen = [], set()
    for note in list(keep_notes or []) + list(drop_notes or []):
        if not isinstance(note, dict):
            continue
        key = (note.get("text") or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(note)
    return out


def _issued_event_tags() -> set | None:
    """Every event tag the conference catalogue has issued (event_tag and
    prior_tags), or None when the catalogue cannot be read: then a tag is
    anything with a year in it, the reading build_board._event_tags falls
    back to, because a merge that carries nothing is the loss this prevents."""
    confs = read("conferences.json", {"conferences": []}).get("conferences") or []
    out = {c.get("event_tag") for c in confs if isinstance(c, dict) and c.get("event_tag")}
    for c in confs:
        if isinstance(c, dict):
            out.update(c.get("prior_tags") or [])
    return out or None


def _merge_source(keep_source, drop_source, issued: set | None):
    """The survivor's `source` with the dropped record's conference tags added.

    THE TAGS LIVE IN `source`, AND THE SURVIVOR "KEEPS EVERY FIELD IT HAS". So
    a merge threw the dropped record's tags away whenever the survivor had any
    source at all: on 2026-12-23, 17 tags on 11 survivors (Guard1 by
    TimeKeeping Systems' four floors against the survivor's "direct add"; UKG
    TeleStaff's IACP and IAFC FRI), and each company's Conferences box went
    short with nothing to re-derive it, since intake tags a company only when
    a floor is read again. A tag is read as build_board._event_tags reads it
    (after the last colon, split on semicolons, a year in it, one the
    catalogue issued) and added as conference_intake.add_source_tag adds it:
    the survivor's own words and order first, then the drop's tags it lacks."""
    def tags(src) -> list:
        out = []
        for t in str(src or "").split(":")[-1].split(";"):
            t = t.strip()
            if t and any(ch.isdigit() for ch in t) and t not in out \
                    and (issued is None or t in issued):
                out.append(t)
        return out
    src = str(keep_source or "").strip()
    have = tags(src)
    for t in tags(drop_source):
        if t not in have:
            src = f"{src}; {t}" if src else f"conference sweep: {t}"
            have.append(t)
    return src if src != str(keep_source or "").strip() else keep_source


def act_merge(body: dict) -> dict:
    """Fold one record into another. The survivor keeps every field it has and
    inherits the ones it is missing, so a merge never loses research."""
    if body.get("keep") == body.get("drop"):
        # merging a record into itself no-ops the inheritance loop and then
        # deletes the id from the file - reported as a successful merge. The
        # UI cannot send this; the API refused nothing. Now it does.
        return {"error": "keep and drop are the same company"}
    keep_id, drop_id = body.get("keep"), body.get("drop")
    companies = read_companies()
    keep = next((c for c in companies if c["id"] == keep_id), None)
    drop = next((c for c in companies if c["id"] == drop_id), None)
    if not keep or not drop:
        return {"error": "company not found"}
    # A NAMED SUITE (placement_suites.json) is the owner's ruling about that id:
    # merged away, the ruling would name a company not on file and cap nothing.
    # The ruling is changed first, by a person.
    if drop_id in (placements.suites(read).get("companies") or []):
        return {"error": f"{drop['name']} is named in data/{placements.SUITES_FILE} as a "
                         f"suite that may hold five groups; merge the other way, or change "
                         f"that ruling first"}
    filled = []
    for k, v in drop.items():
        # `also` is a UNION field, made below: inherited whole by a survivor
        # with none, the drop's extras skipped the check made there
        if k in ("id", "name", "also"):
            continue
        # A child folded into its own parent carries parent/board_owner
        # pointing AT the survivor. Inheriting one of those makes a company
        # its own parent, which the site renders as "part of itself" and
        # which no later reader can tell apart from a real ownership fact.
        # A pointer at anyone else is still ordinary research and is kept.
        if k in SELF_POINTERS and _points_at(v, keep):
            continue
        if keep.get(k) in (None, "", {}, []) and v not in (None, "", {}, []):
            keep[k] = v
            filled.append(k)
        # an unknown ATS never wins over a discovered one
        if k == "ats" and (keep.get("ats") or {}).get("type") in (None, "unknown") \
                and (v or {}).get("type") not in (None, "unknown"):
            keep["ats"] = v
            filled.append("ats")
    # Two list fields are UNIONED rather than inherited-if-missing, because
    # "the survivor already has some" is not a reason to throw the rest away.
    # also_known_as is the field whose entire job is that a dropped name still
    # finds the record; merging a third brand into a survivor that already had
    # one alias silently dropped the second brand's aliases before this.
    # notes are what a person or an agent actually saw, with a date and an
    # author - the most expensive thing in the record to re-acquire.
    keep["also_known_as"] = _merge_aliases(keep.get("also_known_as"),
                                           drop.get("also_known_as"),
                                           drop["name"])
    notes = _merge_notes(keep.get("notes"), drop.get("notes"))
    if notes:
        keep["notes"] = notes
    # and the floors the dropped record was seen on (_merge_source)
    source = _merge_source(keep.get("source"), drop.get("source"), _issued_event_tags())
    if source != keep.get("source"):
        keep["source"] = source
        filled.append("source")
    # `also` is the third union field, and it carries the drop's PRIMARY
    # placement too. A duplicate pair is often the same vendor filed on two
    # shelves - that is frequently WHY there are two records - and the merge
    # was keeping only the survivor's shelf: drop's sector/category vanished
    # whenever keep already had any `also` list, so a filter on that shelf no
    # longer found the vendor. A placement is research about where a buyer
    # looks for them; a merge never loses research.
    # THE DROP'S MAIN GROUP ARRIVES MARKED `from_main` (review, 2026-12-15):
    # it was filed as a main home, never on a quote, and validate() takes an
    # extra with no quote only when it was a main group or was filed before
    # the ruling. An extra the drop holds from before the ruling, with no
    # quote, is refused by name rather than carried: the legacy list holds it
    # under the drop's id, so under the survivor's it is an extra nobody
    # sourced, and dropping it quietly would lose research.
    merged_also = list(keep.get("also") or [])
    have = {(a.get("sector"), a.get("category")) for a in merged_also}
    have.add((keep.get("sector"), keep.get("category")))   # never also-yourself
    was_main = {"sector": drop.get("sector"), "category": drop.get("category"),
                placements.FROM_MAIN: True, "by": (body.get("by") or "owner"),
                "on": dt.date.today().isoformat()}
    # A CATCH-ALL MAIN GROUP IS NOT CARRIED (second review, 2026-12-15), as
    # Make main drops it: an extra names a sub-group whose buyer the
    # company's words name, and "Suppliers & Services" names none - carried
    # marked from_main, it was an unquoted extra validate() takes for good
    carried = [was_main]
    dropped_main = None
    if drop.get("category") == placements.CATCH_ALL:
        carried, dropped_main = [], f"{drop.get('sector')} / {drop.get('category')}"
    unsourced = []
    for a in (drop.get("also") or []) + carried:
        pair = (a.get("sector"), a.get("category"))
        if pair in have or not all(pair):
            continue
        have.add(pair)
        if not ((a.get("quote") and a.get("url")) or a.get(placements.FROM_MAIN) is True):
            unsourced.append(" / ".join(pair))
            continue
        # its evidence travels with it (quote, url, by, on), where it has any
        merged_also.append({k: a[k] for k in placements.ALSO_KEYS if k in a})
        filled.append("also")
    if unsourced:
        return {"error": f"{drop['name']} is also filed under {', '.join(unsourced)} from "
                         f"before 2026-12-15, with no quote, so it cannot move to "
                         f"{keep['name']}: an extra group carries the company's own words "
                         f"naming that buyer. Remove it from {drop['name']} first (or add it "
                         f"to {keep['name']} with its quote and link), then merge"}
    if merged_also:
        keep["also"] = merged_also
    remaining = [c for c in companies if c["id"] != drop_id]
    # AN EDGE POINTING AT A RECORD THAT NO LONGER EXISTS IS A BROKEN LINK ON
    # A PUBLIC PAGE. Merging CI Technologies into Versaterm left truleo and
    # benchmark-analytics each listing a competitor id nothing resolves. The
    # edge is repointed at the survivor, deduped when the survivor is already
    # on that shortlist, and dropped entirely when it would make a company
    # its own competitor.
    repointed = 0
    for c in remaining:
        edges = c.get("competitors")
        if not isinstance(edges, list):
            continue
        out, seen = [], set()
        for e in edges:
            eid = e.get("id") if isinstance(e, dict) else e
            if eid == drop_id:
                eid = keep_id
                repointed += 1
                if isinstance(e, dict):
                    e = dict(e, id=keep_id)
                else:
                    e = keep_id
            if eid == c["id"] or eid in seen:
                continue
            seen.add(eid)
            out.append(e)
        if out != edges:
            c["competitors"] = out
    err = validate(remaining)
    if err:
        return {"error": err}
    # THE TWIN'S RULINGS ON ITS ROLES go to the survivor's ids (_twin_rulings),
    # and two that disagree are a person's to settle before anything is written
    carry, clash, unruled = _twin_rulings(drop_id, keep_id)
    # WHAT TO RULE FIRST COMES WITH THE REFUSAL (review, 2026-12-15, round 4):
    # both said "(the Scope tab)", which lists only postings a filter held -
    # none of these - so a refused merge could be finished only by a hand-made
    # /api/scope call with an id the desk never showed. The ids are named, and
    # `rule_first` carries them: the Duplicates tab draws a row for each under
    # the pair, its In scope / Not this board posting /api/scope on each id.
    if clash:
        ids = [i for rest, _say in clash for i in (f"{drop_id}::{rest}", f"{keep_id}::{rest}")]
        return {"error": f"{drop['name']} and {keep['name']} hold scope rulings on the same "
                         f"role that disagree: {'; '.join(say for _rest, say in clash[:4])}"
                         + (f" and {len(clash) - 4} more" if len(clash) > 4 else "")
                         + f". Rule each the same way under both ids ({_ids_said(ids)}): In scope "
                           f"or Not this board on its row under this pair in the Duplicates tab "
                           f"rules both. Then merge. Nothing was written",
                "rule_first": [{"title": _role_title(rest), "ids": [f"{drop_id}::{rest}", f"{keep_id}::{rest}"],
                                "says": say} for rest, say in clash]}
    # ...and an opening's ruling or read never decides the survivor's own roles
    # with that title, which nobody read under it (review, 2026-12-15, round 3):
    # a person's ruling on the survivor's opening (company::title) settles it
    # THE TWIN'S OPENING RULING ON THAT TITLE IS RULED WITH IT (review,
    # 2026-12-15, round 5). The survivor's opening ruled the other way from
    # the twin's - the usual reason to rule it at all - and the next press was
    # refused again as rulings that disagree, a second set of rows to rule: the
    # merge finished on the third press. Where the twin holds a ruling on the
    # title's opening, its row names both ids, and one press rules them alike.
    if unruled:
        decided = read("scope_decisions.json", {})
        side = {True: "in scope", False: "out of scope"}

        def twin_ruled(t):
            v = decided.get(f"{drop_id}::{t}")
            return side[bool(v.get("in_scope"))] if isinstance(v, dict) else None

        def first_ids(t):
            return ([f"{drop_id}::{t}"] if twin_ruled(t) else []) + [f"{keep_id}::{t}"]
        ids = [i for t in unruled for i in first_ids(t)]
        return {"error": f"{keep['name']} has roles of its own titled "
                         + ", ".join(repr(t) for t in unruled[:8])
                         + (f" and {len(unruled) - 8} more" if len(unruled) > 8 else "")
                         + f", and {drop['name']}'s scope rulings or role reads on those titles "
                           f"would decide them unread: rule each title under {keep['name']} first, "
                           f"by its opening id ({_ids_said(ids)}) - In scope or Not this board on its "
                           f"row under this pair in the Duplicates tab, which rules {drop['name']}'s "
                           f"opening the same way where it holds a ruling on the title - then merge. "
                           f"Nothing was written",
                "rule_first": [{"title": t, "ids": first_ids(t),
                                "says": f"{keep['name']}'s own roles titled so, which {drop['name']}'s "
                                        f"ruling or read would decide unread"
                                        + (f"; {drop['name']} has it {twin_ruled(t)}, and this rules "
                                           f"both alike" if twin_ruled(t) else "")} for t in unruled]}
    if repointed:
        filled.append(f"repointed {repointed} competitor edge(s)")
    bad = save_companies(remaining, "merge", why=(body.get("why") or ""),
                         by=(body.get("by") or "owner"))
    if bad:
        return {"error": bad}
    msg = f"merged {drop['name']} into {keep['name']}" + (
        f", inherited {', '.join(sorted(set(filled)))}" if filled else "") + (
        f"; {drop['name']}'s main group {dropped_main} was a catch-all, so it was dropped, "
        f"not kept as an extra" if dropped_main else "")
    carried, bad = _carry_twin_rulings(carry, why=(body.get("why") or ""),
                                       by=(body.get("by") or "owner"))
    if bad:
        # the captures stay under the drop's id, which the build leaves off:
        # under the survivor's, one ruled out of scope would publish
        return {"ok": True, "warning": bad,
                "message": f"{msg} - but its rulings on its roles, and its hand captures, "
                           f"stay under {drop_id}, which the build leaves off: {bad}"}
    if carried:
        msg += ", carried " + " and ".join(
            f"{n} {what}" for what, n in carried.items() if n) + f" to {keep['name']}'s ids"
    moved, same, bad = _repoint_captures(drop_id, keep, why=(body.get("why") or ""),
                                         by=(body.get("by") or "owner"))
    if bad:
        return {"ok": True, "warning": bad,
                "message": f"{msg} - but its hand captures stay under {drop_id}, which "
                           f"the build leaves off: {bad}"}
    if moved or same:
        msg += f", moved {moved} hand capture(s)" + (
            f" ({same} the survivor already held)" if same else "")
    return {"ok": True, "message": msg}


# THE RULINGS KEYED BY A POSTING OR AN OPENING (review, 2026-12-15). A person's
# scope ruling (scope_decisions.json) and a reader's role read (scope_reviews.json:
# "a role is read once", and a SLED or MIXED read with the role's own words is the
# ruling in at a held company, build_board.read_in_ids) are keyed by a posting id
# or an opening id, and both begin with the company id (build_board.opening_id).
# A merge files the twin's hand captures - and, where the survivor inherits its
# board, its crawled rows - under the survivor's id, where a ruling keyed by the
# drop's no longer matches: a capture ruled out of scope was exempt from HOLD UNTIL
# READ (until 2026-12-23), so it went straight back on the board. SAP Concur's "SMB Premier" and
# Nearmap's "Enterprise Account Executive, Insurance" are captures ruled out today.
TWIN_RULINGS = (("scope_decisions.json", "scope ruling(s)"),
                ("scope_reviews.json", "role read(s)"))


def _twin_rulings(drop_id: str, keep_id: str) -> tuple[dict, list[tuple[str, str]], list[str]]:
    """What a merge copies to the survivor: ({file: {survivor's key: record}},
    clashes as (what follows the company id, said), titles a person rules
    first). Every record keyed by one of the
    drop's posting or opening ids is copied to the same id under the survivor,
    as written plus `merged_from` (the key it was ruled under); the drop's
    stay. One the survivor already holds is never overwritten: a reader's read
    stays the survivor's own, and a person's scope ruling that says the other
    way is a clash, named.

    AN OPENING'S RULING OR READ NEVER DECIDES THE SURVIVOR'S OWN ROLES UNREAD
    (review, 2026-12-15, round 3). An opening id is company::title, so the
    drop's ruling or read on a title, copied, became the ruling on every role
    the survivor has with that title, which nobody read: a capture of its own
    went off the board on the drop's ruling out, and at a held survivor its
    own crawled rows showed on the drop's ruling in or SLED read. A posting
    id's record always carries: it names one requisition (title::hash), the
    drop's, never a bare title. An opening's carries only where the survivor
    has no role of its own with that title (_own_titles). Where it has one,
    the title is returned for a person to rule under the survivor first, and
    the merge is refused: ruled by its opening, that ruling decides every row
    of the title, the drop's moved ones too, and the drop's opening record
    stays behind; ruled row by row (each on the board or captured, by posting
    id - the Scope tab keys one so), the drop's carries for the drop's rows."""
    pre = f"{drop_id}::"
    carry, clash, unruled = {}, [], set()
    decided = read("scope_decisions.json", {})
    own = None
    for name, _what in TWIN_RULINGS:
        d = read(name, {})
        for k, v in d.items():
            if not (isinstance(k, str) and k.startswith(pre) and isinstance(v, dict)):
                continue
            rest = k[len(pre):]
            have = d.get(f"{keep_id}::{rest}")
            if have is None:
                own = _own_titles(keep_id) if own is None else own
                if rest in own:
                    if f"{keep_id}::{rest}" in decided:
                        continue                # a person ruled the survivor's opening
                    if not (own[rest] and all(i in decided for i in own[rest])):
                        unruled.add(rest)       # its own rows, not all ruled: a person's
                        continue
                carry.setdefault(name, {})[f"{keep_id}::{rest}"] = {**v, "merged_from": k}
            elif name == "scope_decisions.json" and isinstance(have, dict) \
                    and bool(have.get("in_scope")) != bool(v.get("in_scope")):
                side = {True: "in scope", False: "out of scope"}
                clash.append((rest, f"{rest!r} is {side[bool(v.get('in_scope'))]} under {drop_id} "
                                    f"and {side[bool(have.get('in_scope'))]} under {keep_id}"))
    return carry, clash, sorted(unruled)


def _own_titles(company_id: str) -> dict:
    """{title: posting ids} for the roles a company has of its own: its rows on
    the board (board.json), its hand captures (manual.json, keyed as the build
    keys one) and its roles noted in held_roles.json (waiting to be read, or
    let in by the review). A noted role is noted once per opening, so its
    other rows have no id here: a title with one is ruled by its opening only
    (its ids come back empty). A row a crawl cut as federal or off-topic is
    on no file, so it is not here."""
    import build_board as bb
    out: dict = {}
    held = set()
    for p in (read("board.json", {}).get("postings") or []):
        if isinstance(p, dict) and p.get("company_id") == company_id and p.get("title"):
            out.setdefault(p["title"], set()).add(p.get("id"))
    for p in (read("manual.json", {"checks": {}, "postings": []}).get("postings") or []):
        if isinstance(p, dict) and p.get("company_id") == company_id and p.get("title"):
            t = ats.plain(p["title"])
            out.setdefault(t, set()).add(bb.posting_id(company_id, t, p.get("url"),
                                                       p.get("location") or ""))
    notes = read("held_roles.json", {})
    for p in (notes.get("roles") or []) + (notes.get("let_in") or []):
        if isinstance(p, dict) and p.get("company_id") == company_id and p.get("title"):
            out.setdefault(p["title"], set())
            held.add(p["title"])
    return {t: (set() if t in held else ids) for t, ids in out.items()}


def _ids_said(ids: list) -> str:
    """A refusal's ids, eight at most and how many more."""
    return ", ".join(ids[:8]) + (f" and {len(ids) - 8} more" if len(ids) > 8 else "")


def _role_title(rest: str) -> str:
    """The title in what follows the company id in an opening id (the title)
    or a posting id (title::its 8-hex digest, build_board.posting_id)."""
    t, sep, tail = rest.rpartition("::")
    return t if sep and re.fullmatch(r"[0-9a-f]{8}", tail) else rest


def _carry_twin_rulings(carry: dict, why: str, by: str) -> tuple[dict, str | None]:
    """Write what _twin_rulings found, each file journalled under the merge's
    action (one undo takes back the whole merge). FORCE, as for the captures:
    the count is the merge's, which a person chose; additions are never a
    rewrite, so RUNAWAY cannot trip. Returns ({what: copied}, refusal)."""
    done = {}
    for name, what in TWIN_RULINGS:
        add = carry.get(name) or {}
        if not add:
            continue
        d = read(name, {})
        new = {k: v for k, v in add.items() if k not in d}
        if not new:
            continue
        d.update(new)
        bad = save_decisions(name, d, "merge", why=why, by=by, force=True)
        if bad:
            return done, f"{name}: {bad}"
        done[what] = len(new)
    return done, None


def _repoint_captures(drop_id: str, keep: dict, why: str, by: str) -> tuple[int, int, str | None]:
    """THE DROPPED TWIN'S HAND CAPTURES FOLLOW THE SURVIVOR (2026-12-15).
    build_board.merge_manual leaves off a capture whose company has no
    organization, so a merge that left them under the dropped id took them
    off the board. Each is filed under the survivor and keyed the way
    act_capture keys one; one the survivor already holds (same title, link
    and place) is the same posting and goes. Returns (moved, already held,
    refusal); manual.json is written only when a capture names the drop."""
    man = read("manual.json", {"checks": {}, "postings": []})
    posts = man.get("postings") or []
    if not any(p.get("company_id") == drop_id for p in posts):
        return 0, 0, None
    kid = keep["id"]

    def sig(p):
        return (p.get("title"), (p.get("url") or "").strip(), (p.get("location") or "").strip())
    held = {sig(p) for p in posts if p.get("company_id") == kid}
    ids = {p.get("id") for p in posts if p.get("company_id") != drop_id}
    out, moved, same = [], 0, 0
    for p in posts:
        if p.get("company_id") != drop_id:
            out.append(p)
            continue
        title, url, loc = sig(p)
        pid = f"{kid}::{title}"
        if pid in ids:
            pid += "::" + hashlib.sha1(f"{url}|{loc}".encode()).hexdigest()[:8]
        if sig(p) in held or pid in ids:
            same += 1
            continue
        held.add(sig(p))
        ids.add(pid)
        out.append({**p, "id": pid, "company_id": kid, "company": keep["name"],
                    "sector": keep.get("sector"), "category": keep.get("category")})
        moved += 1
    man["postings"] = out
    # FORCE, as act_capture does: the count is the merge's, which a person
    # chose; each re-keyed capture is two records to the journal (old id
    # out, new id in), so BLAST would refuse a twin with 13. RUNAWAY stands.
    bad = save_decisions("manual.json", man, "merge", why=why, by=by, force=True)
    return (0, 0, bad) if bad else (moved, same, None)


def act_patch(body: dict) -> dict:
    """Edit one company's fields. Validation runs on the whole file, so a change
    that breaks a sector/category pairing is refused rather than written."""
    companies = read_companies()
    c = next((x for x in companies if x["id"] == body.get("id")), None)
    if not c:
        return {"error": "company not found"}
    # also_known_as is here for renames: the merge rule holds everywhere -
    # a dropped name is kept as an alias, never discarded
    allowed = {"name", "sector", "category", "website", "description",
               "location", "year_founded", "vendor_type", "parent", "ats_note",
               "also_known_as"}
    fields = body.get("fields") or {}
    # A patch that changes nothing must not report that it changed something.
    # This returned {"ok": True, "message": "updated <name>"} for a body whose
    # fields dict was empty or held only keys outside `allowed` - so a caller
    # that put a field at the top level instead of inside `fields` was told the
    # write landed, and the record was untouched. Silent no-ops are how a
    # correction gets believed and never made.
    touched = [k for k in fields if k in allowed]
    if not touched:
        rejected = sorted(set(fields) - set(allowed))
        return {"error": ("nothing to change - "
                          + (f"{', '.join(rejected)} cannot be patched here"
                             if rejected else "no fields were given")
                          + f". Editable: {', '.join(sorted(allowed))}")}
    # NO ats BACKDOOR. Two lines here used to write fields["ats"] straight onto
    # the company after the allowlist had excluded it - so an ats-ONLY patch
    # was refused with "ats cannot be patched here" while ats smuggled in next
    # to any allowed field landed unverified. That bypasses every gate a board
    # change has: act_set_board's explicit-action check and act_board_proposal's
    # live verify with its MISMATCH refusal. A wrong ref is the worst write
    # this file can make - point "prepared" at greenhouse/axon and the next
    # refresh reports Axon's ~500 requisitions as Prepared's, the exact false
    # Yes the proposal flow exists to refuse. Board changes go through
    # /api/set-board - an explicit action, which takes a known board type,
    # refuses a Workable account number and asks the desk's refusal rule
    # first (review round 10: it was said to verify the ref live, which it
    # does not) - or through the proposal flow, which verifies; or they do
    # not happen.
    if "ats" in fields:
        return {"error": "ats cannot be patched here, with or without other "
                         "fields - board changes go through set-board, which "
                         "takes a known board type and asks first whether the "
                         "company or the board refused the crawler. "
                         "Nothing was written."}
    # A YEAR ARRIVES AS TEXT FROM ANY FORM. validate() refuses a string
    # year_founded, so the approval screen's Year field could never land: a
    # digit string becomes the int, blank clears it, anything else is refused
    # by name rather than as a validation message about the whole file.
    if "year_founded" in touched:
        raw = fields["year_founded"]
        if isinstance(raw, str):
            raw = raw.strip()
            if raw == "":
                fields["year_founded"] = None
            elif raw.isdigit():
                fields["year_founded"] = int(raw)
            else:
                return {"error": f"year_founded must be a whole year, not {raw!r}"}
        # THE FOUNDING YEAR TAB'S RULE, AT THE COMPANY VIEW'S FIELD TOO (2026-12-26,
        # review round 9): act_set_founded refuses a year for a company the
        # desk holds by its own addresses, and this field saved one with no
        # question. A year set (not cleared, not left as it was) asks the
        # same desk_refusal, own=True; a refusal writes nothing. It asks of the
        # company AS IT IS ON FILE and AS IT WILL BE, and refuses where either
        # holds: the record on file, so a company held by its own website
        # cannot move that website to a clean host and set a year in one
        # patch (review round 11: asking only the record as patched saved
        # that year); and the patch's fields applied to a copy, its website
        # included, so a year sent with a refused website in one patch is
        # refused too (review round 10: the record on file passed it).
        if fields["year_founded"] is not None and fields["year_founded"] != c.get("year_founded"):
            after = dict(c, **{k: fields[k] for k in touched})
            held = desk_refusal(c["id"], [], companies=companies, own=True) or desk_refusal(
                c["id"], [], companies=[after if x is c else x for x in companies], own=True)
            if held:
                return desk_refused_founded(held)
    was = dict(c)
    for k in touched:
        c[k] = fields[k]
    # said here, in the desk's words, before the journal's door says it
    bare = without_website([was], [c])
    if bare:
        return {"error": bare + ". Nothing was written."}
    err = validate(companies)
    if err:
        return {"error": err}
    bad = save_companies(companies, "patch", why=(body.get("why") or ""),
                         by=(body.get("by") or "owner"))
    if bad:
        return {"error": bad}
    return {"ok": True, "message": f"updated {c['name']}"}


# --------------------------------------------------------- reaching outward
#
# Every fetch this server makes is aimed by whoever is talking to it, and the
# reply comes back to them: a page title, a list of anchors. So the target is
# not a detail, it is the whole question, and the answer has two halves.
#
# The first half already exists in this repo. functions/api/submit.js::validUrl
# refuses anything that is not http(s), anything with credentials in it, and
# anything without a dotted host. clean_url() below is that rule, plus the half
# a Cloudflare Worker does not need: a name is free to point at 169.254.169.254,
# so someone has to look at where it actually lands.


# Captured before anything can patch it, so only_public_hosts() has something
# honest to restore and outward_url() has a resolver that answers rather than
# raises.
_real_getaddrinfo = socket.getaddrinfo


def _public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Is this address out on the internet, rather than in here with us.

    is_global leads, and the library owns the answer, because a hand-kept list
    of "the private ranges" is precisely what let 100.64.0.0/10 through. RFC
    6598 carrier-NAT space is not private, not loopback, not link-local and not
    reserved by any flag below - and it routes straight at an ISP's own
    equipment. Python already knows: ip_address("100.64.1.1").is_global is
    False. Ask it instead of extending the list, or the next range nobody has
    heard of gets through the same way.

    The named flags stay underneath it. They are not redundant across versions,
    and quietly losing loopback here would be a different order of mistake than
    being slightly over-strict.

    BUT is_global MOVES BETWEEN PYTHON VERSIONS, and that is not a small
    caveat - it broke the daily refresh for two days. Checked against a real
    3.12 rather than guessed: 2002::/16 is the one that moved. 3.11 calls
    2002:808:808:: global, 3.12 does not, because 3.12 picked up the IANA
    special-purpose registry. Every other address this gate is tested on
    answers the same on both, including 100.64.0.0/10 and the AS112 and AMT
    ranges, which an earlier version of this comment wrongly listed as having
    moved.

    The move is in the SAFE direction, from global to not, so the gate only
    gets stricter as Python updates - which is why leaning on the library is
    still right. What is not safe is a TEST that pins the permissive answer:
    one did, for 6to4, and it passed here and failed on the runner. Anything
    whose classification is contested gets decided below rather than asserted
    above.

    Then the tunnels, which are the other half of the same lesson. An IPv6
    address can carry an IPv4 address as its passenger and answer every
    question above as an ordinary global address: 2002:7f00:1:: IS 127.0.0.1
    once a 6to4 relay unwraps it, and nothing about the outer address says so.
    The library hands the passenger over - .sixtofour, .ipv4_mapped, .teredo -
    so each one is asked the same question as itself. A 6to4 address wrapping a
    real public host still passes, because its passenger does.
    """
    if not ip.is_global:
        return False
    if (ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        # 6to4 IS REFUSED OUTRIGHT, whatever its passenger is. This used to
        # depend on the passenger, and that made the answer depend on the
        # PYTHON VERSION: 3.11 says 2002:808:808:: is_global, 3.12 says it is
        # not, because 3.12 picked up the IANA special-purpose registry's view
        # of 2002::/16. A security gate that answers differently on two
        # interpreters is broken in a way no test on one of them can see - and
        # this one broke the daily refresh for two days, on the runner rather
        # than here.
        #
        # Deciding it ourselves, and deciding it the safe way: 6to4 was
        # deprecated by RFC 7526 in 2015. A URL aimed at 2002::/16 in 2026 is
        # far more likely to be someone tunnelling at our loopback than a real
        # host, and the two mistakes do not cost the same. Refusing a genuine
        # 6to4 host costs a link nobody was going to click; accepting a forged
        # one costs the admin.
        if ip.sixtofour is not None:
            return False
        # the rest still hand their passenger over to be asked the same
        # question: each is an IPv4Address or None, so recursion is one deep
        inner = [ip.ipv4_mapped, *(ip.teredo or ())]
        if any(p is not None and not _public(p) for p in inner):
            return False
    return True


def clean_url(raw: str) -> str | None:
    """Shape only: is this a link, and is it aimed outward on its face.

    A URL with no host is not a URL. An empty box used to become 'https://',
    which fetched, returned nothing, and offered to save a page-scan board
    whose ref was literally 'https://'.

    Credentials are refused because 'http://user:pass@evil.com@127.0.0.1/'
    reads as evil.com to a person and resolves to 127.0.0.1 to a fetcher -
    the disagreement IS the trick. A literal private address is refused here
    too, since that needs no lookup to see.

    Deliberately does not resolve the name. This also runs on paths that only
    STORE a url - a submission, a website field - and a company whose DNS is
    down, or a laptop on a plane, must not make a real address unsaveable.
    Resolution belongs to the fetch gate, below.
    """
    u = (raw or "").strip()
    # a newline in the middle would let a caller write a second request line
    # into anything downstream that builds a request by hand
    if not u or re.search(r"[\s\x00-\x1f\x7f]", u):
        return None
    if not re.match(r"^[a-z][a-z0-9+.-]*://", u, re.I):
        u = "https://" + u
    try:
        parts = urllib.parse.urlsplit(u)
        host = parts.hostname
        creds = parts.username or parts.password
    except ValueError:                    # a malformed ipv6 literal, mostly
        return None
    if parts.scheme not in ("http", "https") or creds or not host:
        return None
    if "." not in host or len(host) < 4:
        return None
    try:
        if not _public(ipaddress.ip_address(host)):
            return None
    except ValueError:
        pass                              # a name, not a literal. see below.
    return u


def outward_url(raw: str) -> tuple[str | None, str | None]:
    """(url, error) for the actions that fetch whatever they are handed.

    Answers in a sentence instead of a stalled connection, which is the only
    reason it looks the name up itself. It is not the enforcement - a name
    can resolve differently here than it does at the socket a moment later -
    and only_public_hosts() is.
    """
    url = clean_url(raw)
    if not url:
        return None, "that does not look like a company website"
    host = urllib.parse.urlsplit(url).hostname or ""
    try:
        # the real resolver on purpose: inside only_public_hosts() the patched
        # one raises, and this exists to produce a readable message
        infos = _real_getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return None, f"{host} does not resolve"
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%", 1)[0])
        if not _public(ip):
            return None, (f"{host} points at {ip}, which is inside this "
                          f"network - this fetches on your behalf, so it "
                          f"will not go there")
    return url, None


class PrivateAddress(OSError):
    """Raised in place of opening a connection to an address in here."""


def _guarded_getaddrinfo(host, port, *a, **kw):
    infos = _real_getaddrinfo(host, port, *a, **kw)
    for info in infos:
        if info[0] not in (socket.AF_INET, socket.AF_INET6):
            raise PrivateAddress(f"refusing a non-IP connection to {host}")
        ip = ipaddress.ip_address(info[4][0].split("%", 1)[0])
        if not _public(ip):
            raise PrivateAddress(f"{host} resolves to {ip}, which is not public")
    return infos


@contextlib.contextmanager
def only_public_hosts():
    """Refuse, at connect time, any hop that lands inside this network.

    Checking the url a person pasted is not enough on its own, because the
    fetchers follow redirects and then read the target's own hrefs - so the
    person who chose the first hop does not choose the second, and the second
    is where a redirect to 127.0.0.1 goes. Patching the resolver for the
    length of one action puts the check in the only place that sees every
    hop, including the ones inside requests and inside fetch_logos.

    It also closes the gap the pre-check cannot: this is the address the
    socket will actually use, so a name that answers public once and loopback
    a second later is caught on the answer that matters.

    Process-wide, and safe here because the server handles one request at a
    time and no admin action has any business dialling a private address.

    What it does not close, said plainly: it only sees resolution that goes
    through socket.getaddrinfo, so anything reaching the network another way -
    a C-level resolver, an HTTP proxy that resolves for us - is outside it. It
    is installed for the length of a POST action and nothing else; a GET route
    that grew a fetch would need its own. And it refuses a host only when the
    addresses it hands back are private, so a name that answers public here
    and private to somebody else's resolver is somebody else's problem.
    """
    socket.getaddrinfo = _guarded_getaddrinfo
    try:
        yield
    finally:
        socket.getaddrinfo = _real_getaddrinfo


def act_verify_website(body: dict) -> dict:
    """Check a URL before writing it. A live page is not evidence - parked
    domains and unrelated businesses all answer on the obvious name - so this
    reports what the page says about itself and lets a person decide."""
    url, why = outward_url(body.get("url"))
    name = body.get("name") or ""
    if not url:
        return {"error": why if body.get("url") else "enter a URL first"}
    # (never of a site that refused the crawler: desk_refusal, 2026-12-25)
    refused = desk_refusal(body.get("id"), [url])
    if refused:
        return desk_refused_answer(refused)
    try:
        r = add_company.fetch(url)
        html = r[0] if isinstance(r, tuple) else r
    except Exception as exc:
        return {"error": f"could not fetch: {type(exc).__name__}"}
    # Zero bytes back is not "this page says nothing about itself". It is "we
    # learned nothing". airgus.com answers our fetcher with HTTP 202 and an
    # empty body, and the panel duly reported that the page had no title and
    # never named the company - two negative facts invented out of a failed
    # read. That is the asymmetric error the whole repo is built around, so
    # the unreadable case now says so and offers no ruling at all.
    if not (html or "").strip():
        # Said plainly, and NOT as a warning. The first version explained the
        # epistemics - "we have learned nothing about this address, which is
        # different from learning it is wrong" - in red, next to a Save button.
        # True, and it read as "something is wrong here" when the likeliest
        # thing is that the address is perfectly good and their host dislikes
        # robots. The honesty is kept; the philosophy lecture is not.
        return {"ok": True, "unreadable": True, "url": url, "tone": "neutral",
                "message": ("Their site blocks automated readers, so we could "
                            "not open it. That is about our reader, not their "
                            "address \u2014 this link may well be right. Open it "
                            "in a tab: if it is them, hit Save.")}
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    title = re.sub(r"\s+", " ", title.group(1)).strip()[:140] if title else ""
    parked = bool(find_websites.PARKED.search(html[:4000]))
    base = url.split("//", 1)[1].split("/")[0].replace("www.", "").rsplit(".", 1)[0]
    aliases = body.get("aliases") or []
    if not aliases and body.get("id"):
        c0 = next((x for x in read_companies()
                   if x["id"] == body["id"]), None)
        aliases = (c0 or {}).get("also_known_as") or []
    note = find_websites.identity_note(html, name, base, aliases)
    return {"ok": True, "title": title, "parked": parked,
            "identifies": note["ok"], "identity": note,
            "url": url}


def act_verify_board(body: dict) -> dict:
    """Detect the ATS behind a careers URL and prove it returns this company's
    jobs. slug_matches is what keeps an off-site careers link from wiring a
    company to somebody else's board, which is how acquisitions surface."""
    url, why = outward_url(body.get("url"))
    if not url:
        return {"error": why if body.get("url") else "enter a careers URL first"}
    companies = read_companies()
    c = next((x for x in companies if x["id"] == body.get("id")), None)
    # (never of a site that refused the crawler, nor a board on a platform that
    # refuses it: desk_refusal, 2026-12-25)
    refused = desk_refusal(body.get("id"), [url], companies=companies)
    if refused:
        return desk_refused_answer(refused)
    try:
        block, note, _ = add_company.find_ats(url)
    except Exception as exc:
        return {"error": f"could not read that page: {type(exc).__name__}"}
    if not block:
        titles = []
        try:
            import ats as ats_mod
            titles = [j.get("title", "") for j in ats_mod.fetch_html_titles(url)][:8]
        except Exception:
            pass
        return {"ok": True, "ats": {"type": "html", "ref": url},
                "note": note or "no known ATS detected; would be stored as a page scan",
                "jobs": len(titles), "slug_ok": None, "titles": titles,
                # A scan that read nothing has not proved the board is empty, it
                # has proved we cannot read it. Storing that as a board makes an
                # unreadable page look like a monitored one.
                "empty_scan": not titles}
    held = desk_refusal(None, block=block, companies=companies)
    if held:
        return dict(desk_refused_answer(held), ats=block)
    try:
        ok, msg = add_company.verify(block)
    except Exception as exc:
        ok, msg = False, f"{type(exc).__name__}"
    slug_ok = None
    ref = block.get("ref")
    if c and isinstance(ref, str):
        slug_ok = discover_ats.slug_matches(ref, c)
    titles = []
    try:
        import ats as ats_mod
        titles = [j.get("title", "") for j in ats_mod.fetch(block)][:8]
    except Exception:
        pass
    return {"ok": True, "ats": block, "note": msg, "verified": ok,
            "slug_ok": slug_ok, "titles": titles, "jobs": len(titles)}


def act_set_board(body: dict) -> dict:
    """Wire a company's board by hand: the No board found tab's Save, and
    the Ask box's proposal once a person clicks it. It takes a type in
    ATS_TYPES (one the crawler reads, or "unknown") and refuses a Workable
    account number; it reads no board itself, so a ref is not verified
    here.

    NOT ONTO A SITE THAT REFUSED THE CRAWLER (2026-12-26, review round 10,
    "comply with cloudflare"). The page belt's Add board refused a Rippling
    board, a Gusto one or a board on a refused host, and this door wrote
    any of them. It now asks what page_belt.act_board asks, before it
    writes anything: desk_refusal of the company with its own addresses
    (`own`) and of the new board block - its platform (Workday while the
    Mac's read is paused, Rippling, Gusto), a board that refused the last
    GitHub run, the host the block is read at. Where that names a reason,
    the crawler's record of refused sites not reading among them, nothing
    is written (desk_refused_board)."""
    companies = read_companies()
    c = next((x for x in companies if x["id"] == body.get("id")), None)
    if not c:
        return {"error": "company not found"}
    block = body.get("ats") or {}
    if block.get("type") not in ATS_TYPES:
        return {"error": f"unknown ats type {block.get('type')}"}
    number = block.get("ref").strip().rstrip("/") if isinstance(block.get("ref"), str) else ""
    if block.get("type") == "workable" and number.isdigit():
        # A WORKABLE ACCOUNT NUMBER READS AND DOES NOT OPEN, as act_board_proposal
        # says: apply.workable.com/<number> is Workable's error page, and a record
        # holding a number is one board under two keys that no door can match to
        # the slug a site links (second blind review, 2026-11-19).
        return {"error": f"workable/{number} is a Workable account number, not the board's "
                         f"own address: apply.workable.com/{number} is Workable's error page. "
                         f"Open one of its postings, see where it lands "
                         f"(apply.workable.com/<slug>/j/...), and set the board by that slug. "
                         f"Nothing was written."}
    wired = {"type": block["type"], "ref": block.get("ref")}
    held = desk_refusal(c["id"], [], block=wired, companies=companies, own=True)
    if held:
        return desk_refused_board(held)
    c["ats"] = wired
    c["ats_note"] = body.get("note") or "set by hand in admin"
    err = validate(companies)
    if err:
        return {"error": err}
    bad = save_companies(companies, "set-board",
                         why=(body.get("why") or ""),
                         by=(body.get("by") or "owner"))
    if bad:
        return {"error": bad}
    return {"ok": True, "message": f"{c['name']} now points at {block['type']}"}


def act_set_family(body: dict) -> dict:
    """Assign a role family to one exact title.

    This is data, not a classifier rule. A title like 'Manager' names a rank with
    no function, so there is no pattern to write - the judgment belongs to the
    posting, and roles.py reads these overrides on top of its patterns. A title
    that does suggest a rule still gets one in roles.py with a selftest case,
    per the house rule.
    """
    title, fam = body.get("title"), body.get("family")
    if fam not in roles.LABEL:
        return {"error": f"unknown family {fam}"}
    over = read("family_overrides.json", {})
    over[title] = {"family": fam, "on": dt.date.today().isoformat()}
    bad = save_decisions("family_overrides.json", over, "set-family",
                         why=f"{title} -> {fam}",
                         by=(body.get("by") or "owner"),
                         force=bool(body.get("force")))
    if bad:
        return {"error": bad}
    return {"ok": True, "message": f"{title} -> {roles.LABEL[fam]}"}


# WHAT DOES NOT READ LIKE A JOB, AND WHY IT IS FLAGGED RATHER THAN DROPPED.
#
# A capture used to arrive only from the bookmarklet, whose href regex filters
# nav chrome on the page before a person ever sees it. The paste form takes
# arbitrary JSON by design - that is its purpose - so the moment anything else
# produces that JSON, the server is the only filter left. `roles.is_junk`
# was supposed to be it and catches none of this: Cookie Preferences,
# CHALLENGES, SOLUTIONS, Privacy Policy and View all jobs all pass it, which
# is the exact list the harvester's first rule was written about.
#
# BUT NOT DROPPED, and this is the whole design decision. ats._TITLEISH is a
# word allowlist, and measured against real titles it rejects Head of Sales,
# Enterprise Sales, Territory Sales, Business Development, VP Marketing and
# SDR - which are not edge cases here, they are the roles this board exists to
# find. Filtering on it would silently delete the most valuable captures to
# avoid a bit of nav chrome, which is the asymmetric error wearing a tidy hat.
#
# So: a title that neither reads like a job NOR carries any sales vocabulary is
# reported back with the count, and the person who pasted it decides. Nothing
# is removed on a guess.
_SALESY = re.compile(r"\b(sales|account|business development|territory|revenue|"
                     r"partnerships?|customer success|sdr|bdr|ae|head of|vp|"
                     r"vice president|chief|director|principal)\b", re.I)


def _reads_like_nav(title: str) -> bool:
    """True when a captured title looks like page furniture rather than a job."""
    return not (ats._TITLEISH.search(title) or _SALESY.search(title))


def act_capture(body: dict, own: bool = True) -> dict:
    """Take job titles a person is looking at in their own browser.

    537 careers pages on file have no enumerable job list at all - not a JS
    shell hiding one, genuinely no job anchors - so rendering them recovers
    nothing. A person opening the page sees the jobs anyway, because their
    browser runs the widget, the iframe and the session that ours does not.
    This is the shortest path from "they can see it" to "the board has it".

    The capture is whatever is on screen when a person clicks, one page at a
    time. It does not crawl, paginate, scroll or run on its own, which is the
    line between reading a page you opened and harvesting a site.

    NOT A SITE THAT REFUSED THE CRAWLER (2026-12-25, the owner's "comply with
    cloudflare"): a refused target is not asked again by any door, and a
    person's browser is one. A capture whose page, or any job link in it,
    sits on a host desk_refusal holds refused - the board's records, this
    process's refusals, Workday while the Mac's read is paused, Rippling,
    Gusto - is refused before anything is read or written: manual.json and
    the company's check are left exactly as they were.

    AND THE COMPANY, AND A PAGE IT CAN NAME (2026-12-26, "comply with
    cloudflare"): the company is asked too, so a company-level refusal (in
    Blocked boards, or its board refused the last GitHub run) refuses a
    capture from any page; a capture that names no web page it was taken
    from (no page_url, or one with no host) cannot be checked at all, and is
    refused the same way, nothing written; and where the crawler's record
    of refused sites will not read, nothing is taken (desk_refused_capture).
    Nor is anything taken for a company whose own site refused the crawler
    (2026-12-26): its website, careers page or board, the board's own
    address or where it posts on a host that refused (desk_refusal's `own`,
    the addresses the Scrub tab holds a row back for), its board's platform
    aside - a company on Workday, Rippling or Gusto is still captured from
    another site.

    `own` is the caller's, never the request's (the HTTP route passes the
    body alone, so the capture extension always asks it). False - a
    company's own claim (proposal_rulings._accept_claim) and an approved
    job submission (act_resolve_submission), 2026-12-26 - leaves the
    company's own addresses unasked: those read nothing from the company's
    site, and the page and every job link they name are still asked, with
    the company-level refusals (Blocked boards, a board that refused the
    last GitHub run).
    """
    cid = body.get("company_id")
    companies = read_companies()
    c = next((x for x in companies if x["id"] == cid), None)
    if not c:
        return {"error": "pick a company to attribute these to"}
    raw = body.get("jobs") or []
    page = body.get("page_url").strip() if isinstance(body.get("page_url"), str) else ""
    if not (re.match(r"https?://", page, re.I) and ats.refusal_key(page)):
        return {"error": "Not captured: it names no web page it was taken from (page_url, an http or "
                         "https address), so it cannot be checked against the sites that refused the "
                         "crawler. Nothing was written (2026-12-26: \"comply with cloudflare\").",
                "refused": True}
    asked = [page] + [j.get("url") for j in raw if isinstance(j, dict)]
    refused = desk_refusal(cid, [u.strip() for u in asked if isinstance(u, str) and u.strip()],
                           companies=companies, own=own is not False)
    if refused:
        return desk_refused_capture(refused)
    # "I LOOKED AND THERE IS NOTHING HERE" IS THE COMMONEST OUTCOME ON THIS
    # QUEUE, and until now there was no way to say it. Most of the no-board
    # pile genuinely has no public board - they hire on LinkedIn or by email -
    # so the person who confirms that has done the work, and refusing their
    # empty-handed report threw it away. They had to close the panel and the
    # company came back next week looking untouched.
    #
    # It is only accepted when the caller SAYS so. An empty jobs list on its
    # own still means the page would not read, which is not the same fact and
    # must not be recorded as one.
    if not raw and body.get("found") is not False:
        return {"error": "no job titles in that capture"}
    man = read("manual.json", {"checks": {}, "postings": []})
    today = dt.date.today().isoformat()
    existing = {p["id"] for p in man["postings"]}
    # THE SAME KEY THE BOARD USES. build_board re-keys every manual row by
    # posting_id(company, title, url, location), so two requisitions with one
    # title - an Account Executive in Austin and one in Denver - are two rows
    # there. This keyed on company::title alone and kept the first, which is
    # the Xplor trap in reverse: not one advertisement counted 93 times, but
    # 93 advertisements counted once. The extension already dedups on the
    # link; this matches it. A row with no link and no location keeps the
    # plain key, so nothing already on file changes id.
    signatures = {(p.get("company_id"), p.get("title"),
                   (p.get("url") or "").strip(), (p.get("location") or "").strip()): p
                  for p in man["postings"]}
    added = again = 0
    suspect = []
    for j in raw:
        title = (j.get("title") or "").strip()
        if not title or roles.not_a_listing(title, c["name"]):
            continue
        if _reads_like_nav(title):
            suspect.append(title)
        loc = (j.get("location") or "").strip()
        url = (j.get("url") or body.get("page_url") or "").strip()
        if (cid, title, url, loc) in signatures:
            on_file = signatures[(cid, title, url, loc)]
            # A POSTING ALREADY ON FILE, SEEN OPEN AGAIN (review, 2026-12-23). The build
            # holds a capture nobody has seen open in manual.RECHECK_DAYS, and the rescrub
            # row sends a person here to look; re-capturing the page said "0 captured, N
            # skipped as duplicate" and left every one held. A person reading it off the
            # page they opened is the re-check: it is dated today, as `manual.py recheck
            # <id> open` dates it, and shows on the next build.
            if on_file is not None and (on_file.get("checked_on")
                                        or on_file.get("first_seen")) != today:
                on_file["checked_on"] = today
                on_file["check"] = {"on": today, "result": "open",
                                    "by": body.get("by") or "capture", "how": "desk capture",
                                    **({"evidence": body.get("page_url")}
                                       if body.get("page_url") else {})}
                again += 1
            continue
        pid = f"{cid}::{title}"
        if pid in existing:
            # A same-titled posting already on file with a DIFFERENT link or
            # place. A second row, keyed by what makes it different.
            pid += "::" + hashlib.sha1(f"{url}|{loc}".encode()).hexdigest()[:8]
            if pid in existing:
                continue
        signatures[(cid, title, url, loc)] = None   # captured just now: a repeat is no re-check
        terr = roles.territory(loc, title)
        # The extension's single-posting mode sends the JD body. ONLY THE TEXT
        # AROUND ITS PAY FIGURES IS KEPT (salary.faithful_excerpt): manual.json is in a public
        # repository, and the build needs nothing else from a description -
        # derived() parses pay out of `pay_text` and drops it (launch audit,
        # 2026-10-08). `jd_read` is what keeps "we read it and it stated no
        # pay" apart from "never read" when the excerpt comes back empty.
        jd = (j.get("jd_text") or "").strip()[:20000]
        pay = salary.faithful_excerpt(jd) if jd else ""
        man["postings"].append({
            "id": pid, "company": c["name"], "company_id": cid,
            **({"pay_text": pay} if pay else {}),
            **({"jd_read": True} if jd else {}),
            "title": title, "family": roles.family(title),
            "quota_carrying": roles.is_quota_carrying(title),
            "seniority": roles.seniority(title),
            "states": terr["states"], "region": terr["region"],
            "work_mode": terr["work_mode"],
            "location": loc, "is_us": roles.is_us(loc, title),
            "url": url or None,
            "sector": c["sector"], "category": c["category"],
            "first_seen": today,
            "captured_from": body.get("page_url"),
        })
        existing.add(pid)
        added += 1
    # WHAT THE PERSON FOUND, which is the whole point of their having looked.
    #
    # This wrote `found` nowhere for a month, and _checked_recently skips a
    # null on purpose - it is the shape written when somebody landed on the
    # WRONG PAGE and the company is still genuinely unchecked. So every
    # capture recorded itself as a non-check: 22 of 23 rows in this file, and
    # the thirty-day window has never once suppressed anything. A mechanism
    # read a field nothing wrote.
    #
    # Rows come off the page, so a capture that added any IS a find. Zero
    # added is genuinely ambiguous - an empty board and a page that would not
    # render look identical from here - so the caller says which, and only a
    # caller who says nothing leaves the null that means "look again".
    found = body.get("found")
    if found is None and (added or again):
        found = True
    man["checks"][cid] = {"checked_on": today,
                          "by": body.get("by") or "capture",
                          "found": found,
                          "note": (body.get("note") or "")[:200] or None,
                          "source": body.get("page_url")}
    # FORCE, DELIBERATELY. BLAST asks a person to confirm a count they did
    # not choose; a capture's count IS the page's, it is chosen by opening
    # that page, and it is reported straight back ("added 32"). One real
    # capture on file - tcpsoftware, 32 postings - already sits over the
    # limit of 25, so leaving BLAST on here would refuse honest work. What
    # actually guards a runaway page-scan is RUNAWAY, which force cannot
    # lift, plus the suspect titles this names below rather than counts.
    bad = save_decisions("manual.json", man, "capture",
                         why=(body.get("page_url") or "")[:120],
                         by=(body.get("by") or "capture"), force=True)
    if bad:
        return {"error": bad}
    # Named, not counted. "2 look like page furniture" tells somebody nothing;
    # seeing "Cookie Preferences" in the message is what makes them go back and
    # look at what they pasted.
    flag = ("" if not suspect else
            f" - but {len(suspect)} do not read like job titles and were kept "
            f"anyway: {', '.join(repr(t) for t in suspect[:4])}"
            + (f" and {len(suspect) - 4} more" if len(suspect) > 4 else "")
            + ". Nothing was dropped; check them on the company card.")
    return {"ok": True, "added": added, "seen_again": again, "company": c["name"],
            "suspect": suspect,
            "message": f"{added} posting(s) captured for {c['name']}{flag}"
                       + (f", {again} already on file seen open again (back on the board "
                          f"on the next build)" if again else "")
                       + (f", {len(raw) - added - again} skipped as duplicate or junk"
                          if len(raw) - added - again else "")}


def act_submit(body: dict) -> dict:
    """Take an outside submission - a company, or a job at a company.

    Submissions are claims, not facts. Nothing here writes to companies.json or
    the board; it lands in a queue with whoever sent it and waits for a person.
    The same rule the fact bank runs on: an outside assertion never becomes
    canon without review, because the cost of a wrong company in a market map
    is paid by everyone reading it.
    """
    kind = body.get("kind")
    if kind not in ("company", "job"):
        return {"error": "kind must be company or job"}
    url = clean_url(body.get("url"))
    # (a job too, 2026-12-26: a job with no link raised TypeError at `why=url[:120]`,
    # and could never be approved - act_capture takes no capture that names no page)
    if not url:
        return {"error": f"a {kind} submission needs a URL"}
    if kind == "job" and not (body.get("title") or "").strip():
        return {"error": "a job submission needs a title"}
    subs = read("submissions.json", {"items": []})
    sid = f"{kind}-{len(subs['items']) + 1}-{dt.date.today().isoformat()}"
    subs["items"].append({
        "id": sid, "kind": kind, "on": dt.date.today().isoformat(),
        "status": "pending",
        "url": url, "name": (body.get("name") or "").strip(),
        "title": (body.get("title") or "").strip(),
        "company_id": body.get("company_id"),
        "location": (body.get("location") or "").strip(),
        "note": (body.get("note") or "").strip(),
        "submitted_by": (body.get("submitted_by") or "").strip(),
    })
    bad = save_decisions("submissions.json", subs, "submit",
                         why=url[:120],
                         by=((body.get("submitted_by") or "").strip() or "public"))
    if bad:
        return {"error": bad}
    return {"ok": True, "id": sid,
            "message": "submitted for review; nothing is published until a "
                       "person approves it"}


def act_resolve_submission(body: dict) -> dict:
    """Approve or reject one submission.

    Approving a company runs the same intake add_company.py does - identity and
    sector are guessed from the page and shown - but still lands as a proposal
    to check, never a silent write. Approving a job writes it to manual.json,
    where an automated run will not delete it.
    """
    subs = read("submissions.json", {"items": []})
    item = next((i for i in subs["items"] if i["id"] == body.get("id")), None)
    if not item:
        return {"error": "submission not found"}
    action = body.get("action")
    if action == "reject":
        item["status"] = "rejected"
        item["resolved_on"] = dt.date.today().isoformat()
        item["why"] = body.get("why", "")
        bad = save_decisions("submissions.json", subs, "resolve-submission",
                             why=(body.get("why") or "rejected"),
                             by=(body.get("by") or "owner"))
        if bad:
            return {"error": bad}
        return {"ok": True, "message": "rejected"}
    if action != "approve":
        return {"error": "action must be approve or reject"}

    if item["kind"] == "job":
        # the person approving it is who captured it: without `by` the
        # journal said "capture" and the desk's Undo refused the approval.
        # own=False (2026-12-26): an approved job submission reads nothing
        # off the company's own site, so a company whose own site refused
        # the crawler is not refused for it; its link is still asked
        r = act_capture({"company_id": item.get("company_id"),
                         "page_url": item.get("url"), "by": body.get("by") or "owner",
                         "jobs": [{"title": item["title"], "url": item.get("url"),
                                   "location": item.get("location")}]}, own=False)
        if r.get("error"):
            return r
        # act_capture returning ok is not the same as act_capture ADDING the
        # posting: its filter drops junk and evergreen titles ("General
        # Application") and duplicates, and reports added: 0. Stamping that
        # "approved" published nothing while telling the submitter and the
        # queue it had - a silent no-op wearing a success message, the same
        # species act_patch was cured of. The reviewer gets the reason and the
        # submission stays pending for a real decision (reject it, or fix the
        # title and approve again).
        if not r.get("added"):
            return {"error": ("approving this added nothing to the board - "
                              + (r.get("message") or "the title was filtered "
                                 "as junk, evergreen, or already present")
                              + ". The submission stays pending; reject it if "
                              "it should not publish.")}
        item["status"] = "approved"
    else:
        fields = body.get("fields") or {}
        companies = read_companies()
        # Always derived, never fields["id"]. The reviewer picks the NAME; the
        # id follows from it. Letting the request name the id let a submission
        # carry "../../.." through approval and out of the repo.
        cid = slug(fields.get("name") or item["name"])
        if not cid:
            return {"error": "that submission has no name to build an id from"}
        if any(c["id"] == cid for c in companies):
            return {"error": f"{cid} is already tracked"}
        companies.append({
            "id": cid, "name": fields.get("name") or item["name"],
            "sector": fields.get("sector"), "category": fields.get("category"),
            "website": item.get("url"),
            "description": fields.get("description") or item.get("note"),
            "govtech": True, "vendor_type": "GovTech Product",
            "ats": {"type": "unknown", "ref": None},
            "hiring": {"roles": [], "status": "Unknown", "checked": None, "note":
                       "added from a submission; board not discovered yet"},
            "source": "submission", "added_on": dt.date.today().isoformat(),
        })
        bare = without_website([], companies[-1:])
        if bare:
            return {"error": bare + ". The submission stays pending."}
        err = validate(companies)
        if err:
            return {"error": err}
        bad = save_companies(companies, "resolve-submission",
                             why=(body.get("why") or ""),
                             by=(body.get("by") or "owner"))
        if bad:
            return {"error": bad}
        item["status"] = "approved"
        item["company_id"] = cid
    item["resolved_on"] = dt.date.today().isoformat()
    bad = save_decisions("submissions.json", subs, "resolve-submission",
                         why=(body.get("why") or "approved"),
                         by=(body.get("by") or "owner"))
    if bad:
        return {"error": bad}
    return {"ok": True, "message": f"approved {item.get('name') or item.get('title')}"}


def act_inspect_submission(body: dict) -> dict:
    """Guess identity and sector for a submitted company URL, showing evidence.

    Same routine intake uses. Low confidence is reported as low - a submission
    that cannot be placed confidently should be placed by hand, not filed
    wherever one incidental keyword pointed.
    """
    url, why = outward_url(body.get("url"))
    if not url:
        return {"error": why if body.get("url") else "no URL on that submission"}
    # (never of a site that refused the crawler: desk_refusal, 2026-12-25)
    refused = desk_refusal(None, [url])
    if refused:
        return desk_refused_answer(refused)
    try:
        r = add_company.fetch(url)
        html = r[0] if isinstance(r, tuple) else r
        name, desc = add_company.guess_identity(html, url)
    except Exception as exc:
        return {"error": f"could not read that page: {type(exc).__name__}"}
    sec, cat, conf, why = add_company.guess_sector(f"{name} {desc}".lower())
    return {"ok": True, "name": name, "description": desc,
            "sector": sec, "category": cat, "confidence": conf, "why": why}


def act_search_companies(body: dict) -> dict:
    """Name lookup for the capture overlay, which has no company list of its own."""
    q = norm(body.get("q") or "")
    if len(q) < 2:
        return {"results": []}

    # WHAT THE BOARD ALREADY KNOWS, sent back with each hit. The overlay used
    # to get a name and a sector and nothing else, so it could not tell the
    # person that the company they were about to capture is already read every
    # night by the crawler. On 2026-09-02 the very first real capture was
    # BusPatrol - Ashby, thirteen postings already on the board - and the tool
    # said nothing, then filed two of Ashby's own tabs as jobs.
    #
    # None of this is new data. It is three fields already on the record,
    # carried to the one place the decision is actually made.
    live = {}
    try:
        for p in (json.loads((DATA / "board.json").read_text())
                  .get("postings") or []):
            cid = p.get("company_id")
            if cid:
                live[cid] = live.get(cid, 0) + 1
    except Exception:                                   # noqa: BLE001
        live = {}

    out = []
    for c in read_companies():
        n = norm(c["name"])
        if q in n:
            a = c.get("ats") or {}
            out.append({"id": c["id"], "name": c["name"], "sector": c["sector"],
                        "ats_type": a.get("type"),
                        "postings": live.get(c["id"], 0),
                        "hiring_note": (c.get("hiring") or {}).get("note"),
                        "rank": 0 if n.startswith(q) else 1})
    out.sort(key=lambda r: (r["rank"], len(r["name"])))
    return {"results": out[:12]}


def q_rescrub(companies, board) -> list:
    """Boards only a PERSON can read, come round again.

    THE GAP THIS FILLS. The no-board queue splits into two populations that
    look identical until somebody looks: companies with no public board at
    all, and companies whose board a person can read in their browser and no
    fetcher ever will - a widget, an iframe, a login, a page that draws
    itself. The first group is finished work. The second is a STANDING JOB,
    because their postings keep changing and nothing here can see it.

    Until the capture recorded `found`, the two were written down the same
    way, so there was no list to build. Now there is: found is true means a
    person stood on that page and took rows off it, which is exactly the
    definition of "readable by you, unreadable by us".

    Ordered oldest first, because the whole point is which one has drifted
    furthest from what the site actually says.

    A COMPANY WITH A CAPTURE HELD FOR ITS RE-CHECK IS ON THIS LIST TOO (owner,
    2026-12-23): the build takes a capture nobody has seen open in
    manual.RECHECK_DAYS off the board (build_board.merge_manual), and this is
    where a person learns it is waiting, whatever its company check says - most
    capture checks were written before `found` was, and were never listed here.
    Its row says how many wait, and is dated by the oldest of them.
    """
    import manual                                 # noqa: E402  (RECHECK_DAYS, held_captures)
    man = read("manual.json", {})
    checks = man.get("checks") or {}
    byid = {c["id"]: c for c in companies}
    orgs = {o["id"]: o for o in board.get("organizations", [])}
    today = dt.date.today()
    held: dict = {}
    # only the captures a re-check would put back (manual.held_captures asks the build's own
    # questions): a row sending a person to one ruled out, or one a crawled row already
    # carries, is work that changes nothing (review, 2026-12-23)
    for p in manual.held_captures({"postings": [x for x in man.get("postings") or []
                                                if isinstance(x, dict)]},
                                  board, today, scope=read("scope_decisions.json", {}),
                                  # with the job ids on the giants' rows, as the build and
                                  # manual's own default read them (review, 2026-12-24)
                                  giants=roles.giant_boards(companies, board.get("postings") or [])):
        on = str(manual.last_checked(p) or "")
        n, oldest = held.get(p.get("company_id"), (0, on))
        held[p.get("company_id")] = (n + 1, min(oldest, on))
    out = []
    for cid in list(checks) + [i for i in held if i not in checks]:
        chk = checks.get(cid)
        waiting, oldest = held.get(cid, (0, None))
        if not waiting and (not isinstance(chk, dict) or chk.get("found") is not True):
            continue
        chk = chk if isinstance(chk, dict) else {}
        c = byid.get(cid)
        if not c or is_dismissed("rescrub", cid):
            continue
        # A company whose board we can now READ has left this job behind.
        if (c.get("ats") or {}).get("type") in coverage.STRUCTURED:
            continue
        seen = oldest if waiting else chk.get("checked_on")
        try:
            age = (today - dt.date.fromisoformat(str(seen))).days
        except (TypeError, ValueError):
            continue
        if age < CAPTURE_FRESH_DAYS and not waiting:
            continue
        o = orgs.get(cid) or {}
        note = (f"you read this board {age} days ago and took "
                f"{o.get('open_roles') or 0} role(s) off it")
        if waiting:
            note = (f"{waiting} capture(s) off the board until re-checked: nobody has seen "
                    f"them open in {manual.RECHECK_DAYS} days (manual.py recheck)")
        out.append({"id": cid, "name": c.get("name"), "sector": c.get("sector"),
                    "website": (c.get("posts_at") or {}).get("url")
                               or (c.get("ats") or {}).get("ref")
                               or c.get("website"),
                    "note": note, "held_captures": waiting or None,
                    "last_seen": seen, "age": age,
                    "by": chk.get("by")})
    out.sort(key=lambda r: r["last_seen"] or "")
    return out


def q_capture(companies, board) -> list:
    """Companies whose openings are on a page a person can read, uncaptured.

    THE QUEUE posts_at WAS ALWAYS POINTING AT. `posts_at` records "they post
    here and we are not counting it", and that sentence contains a job: 41 of
    the 45 companies carrying one have their openings on a page somebody can
    open right now, and the extension exists precisely for the places a
    fetcher may not go - CLAUDE.md, on LinkedIn: "why this is usable on
    LinkedIn when server-side scraping is not". Until now every one of those
    45 read as a finished state.

    A ROW LEAVES WHEN POSTINGS LAND, not when somebody notes where they are.
    manual.json is the evidence; 7 of the 41 are already done that way.

    Ordered by whether the board thinks they are hiring, then by name. A
    company the board already shows as hiring is one whose page a reader is
    most likely to open and find nothing on.
    """
    import posts_at as _pa
    man = read("manual.json", {})
    captured = {p.get("company_id") for p in (man.get("postings") or [])
                if isinstance(p, dict) and p.get("company_id")}
    hiring = {o.get("id"): o.get("open_roles", 0) or 0
              for o in board.get("organizations", [])}
    out = []
    for c in companies:
        if (c.get("ats") or {}).get("type") in STRUCTURED_ATS:
            continue
        if not c.get("posts_at") or c["id"] in captured:
            continue
        if _pa.reach(c["posts_at"]) != "capture":
            continue
        rows = c["posts_at"] if isinstance(c["posts_at"], list) else [c["posts_at"]]
        where = [r.get("where") for r in rows if isinstance(r, dict)]
        urls = [r.get("url") for r in rows if isinstance(r, dict) and r.get("url")]
        out.append({
            "id": c["id"], "name": c.get("name"),
            "sector": c.get("sector"), "category": c.get("category"),
            "website": c.get("website"),
            "where": [_pa.WHERE.get(w, (w, None))[0] for w in where if w],
            # THE PAGE TO OPEN. Whoever recorded posts_at pasted it; sending
            # somebody to hunt for it again is the work done twice.
            "url": urls[0] if urls else None,
            "open_roles": hiring.get(c["id"], 0),
            "note": (c.get("description") or "")[:120],
        })
    out.sort(key=lambda r: (-r["open_roles"], r["name"] or ""))
    return out


def act_worklist(body: dict) -> dict:
    """What to go and look at next, for the capture extension.

    READ-ONLY, and that is what makes it safe to leave open. OPEN_ACTIONS is
    the set the extension may call without the console code, and the line
    those actions already draw is not "no writes" - `capture` writes
    manual.json and `submit` writes submissions.json. The line is that an open
    action may write to a STAGING file and never to the map. This one writes
    nothing at all.

    Four queues, chosen because each is a task that ends with a person on
    somebody's website - which is the only kind the extension can help with:

      boards    685  read and yielded no board a fetcher can use
      founded   619  no founding year on file
      blocked   203  the probe was turned away, so we learned nothing
      websites   40  no website on file at all

    The order inside each is the queue's own and is not re-sorted here.
    q_boards in particular sorts by conference floor, most-exhibited first,
    because that list is worked by floor rather than alphabetically - the
    owner is standing on one.

    NO ROW SENDS A PERSON'S BROWSER TO A SITE THAT REFUSED THE CRAWLER
    (2026-12-25, the owner's "comply with cloudflare"). Every queue's rows
    are held to desk_refusal (_DeskRefusals.of_row), and its counts with
    them: the "blocked" queue - every company in it was turned away - hands
    the extension nothing, and a row on a host the board's records hold
    refused, or on Workday while the Mac's read is paused, Rippling or
    Gusto, is not offered from any queue.
    """
    which = (body.get("queue") or "boards").strip().lower()
    try:
        limit = max(1, min(50, int(body.get("limit") or 12)))
    except (TypeError, ValueError):
        limit = 12

    builders = {"boards": q_boards, "founded": q_founded,
                "blocked": q_blocked, "websites": q_websites,
                "rescrub": q_rescrub, "capture": q_capture,
                # the Scrub tab, due first - what the extension steps through
                "scrub": lambda cs, b: [r for r in _page_belt().q_scrub(cs, b)
                                        if r.get("due")]}
    if which not in builders:
        return {"error": f"unknown queue {which!r}",
                "queues": sorted(builders)}

    companies = read_companies()
    board = json.loads((DATA / "board.json").read_text())
    held = _DeskRefusals(companies, board)

    def offered(got: list) -> list:
        return [r for r in got if not held.of_row(r)]
    rows = offered(builders[which](companies, board))

    out = []
    for r in rows[:limit]:
        out.append({
            "id": r.get("id"),
            "name": r.get("name"),
            "sector": r.get("sector"),
            "website": r.get("website"),
            # The floors this company stands on. The reason the boards queue
            # is worth working in this order, so it travels with the row.
            "events": (r.get("events") or [])[:3],
            "note": r.get("probe_note") or r.get("note") or r.get("why"),
            # THE PAGE TO OPEN, for the capture queue. Whoever recorded
            # posts_at already pasted the address; this row shape dropped it,
            # so the extension sent somebody to hunt for a page the board
            # already knew. `where` says which kind of place it is, because
            # "their own careers page" and "LinkedIn" are opened differently.
            "url": r.get("url"),
            "where": r.get("where") or None,
            "open_roles": r.get("open_roles"),
            "last_swept": r.get("last_swept"),
            "category": r.get("category"),
        })
    return {"queue": which, "total": len(rows), "rows": out,
            "counts": {k: len(rows) if k == which else len(offered(v(companies, board)))
                       for k, v in builders.items()}}


def act_identify(body: dict) -> dict:
    """Does the page a person is standing on actually belong to this company?

    READ-ONLY, and the reason it exists is a page that did not. The first hour
    of real capturing filed twelve UK IT-support roles from airitcareers.co.uk
    - Air IT Group, "the UK's #1 MSP" - against Air-Transport IT Services of
    Orlando, an airport-technology vendor. Same name, different company. The
    panel had told the person what the board knew about the COMPANY and never
    checked that the PAGE was that company's.

    find_websites.identifies() is the check this project already trusts for
    exactly that question - CLAUDE.md calls it "the only thing standing between
    a squatter and the dataset". It reads a page's own identity fields: title,
    description/og meta, h1. The extension has the live document, so it sends
    those three and this rebuilds the fragment identifies() reads. Nothing is
    fetched; the person is already looking at the page.

    It never loosens the check. A false "not this company" costs a moment's
    doubt; a false "yes" is twelve wrong postings on a public board.
    """
    cid = (body.get("company_id") or "").strip()
    c = next((x for x in read_companies() if x["id"] == cid), None)
    if not c:
        return {"error": f"no company with id {cid!r}"}
    title = (body.get("title") or "").strip()[:300]
    meta = (body.get("meta") or "").strip()[:300]
    h1 = (body.get("h1") or "").strip()[:300]
    if not (title or meta or h1):
        return {"ok": True, "identifies": None,
                "says": "the page carries no title, description or heading to check"}
    esc = lambda s: (s.replace("&", "&amp;").replace("<", "&lt;")
                      .replace('"', "&quot;"))
    frag = (f"<title>{esc(title)}</title>"
            f'<meta name="description" content="{esc(meta)}">'
            f"<h1>{esc(h1)}</h1>")
    base = None
    try:
        host = urllib.parse.urlsplit(body.get("page_url") or "").netloc.lower()
        base = host.replace("www.", "").split(".")[0] or None
    except Exception:                                   # noqa: BLE001
        pass
    yes = find_websites.identifies(frag, c["name"], base,
                                   c.get("also_known_as") or [])
    page_says = title or h1 or meta
    return {"ok": True, "identifies": bool(yes), "name": c["name"],
            "page_says": page_says[:120],
            "says": (f"the page identifies as {c['name']}" if yes else
                     f"this page calls itself \"{page_says[:80]}\" - that is not "
                     f"{c['name']}, or not recognisably. Check before sending.")}


def act_task_note(body: dict) -> dict:
    """Record what a person found while working the list. STAGING ONLY.

    This is the half of the loop a capture cannot cover. Standing on a
    company's site, the useful answers are often not "here are their jobs":
    they are "their board is at this address", "they were founded in 2014",
    "they only post on LinkedIn", or "there is nothing here". None of those is
    a posting and all of them are worth keeping.

    WHY IT APPENDS INSTEAD OF WRITING. companies.json is the map, and the map
    changes in Python behind validate() or not at all. This is the same
    division of labour the web admin already runs on: the endpoint appends an
    OPINION and scripts/apply_task_notes.py applies it, so a bug in an
    extension can mis-record a note and cannot corrupt the dataset. It is also
    what lets this action sit in OPEN_ACTIONS without handing the extension
    the console code.

    Nothing here is validated as true - a person typed it. What IS validated
    is the shape, because a note nobody can act on later is not a note.

    NOTHING FROM A SITE THAT REFUSED THE CRAWLER (2026-12-26, "comply with
    cloudflare"). A note is what a person read off a page in their own
    browser, and apply_task_notes.py applies it: a board, a "nothing here"
    (the empty-handed report act_capture refuses), a founding year or a
    website read off a refused site is that site asked again by hand. So a
    note names the http(s) page it was taken on, as a capture does, and
    desk_refusal is asked of that page, the address the note records (a
    board, a website, where they post), the board that address names, and
    the company with its own addresses (`own`); where it names a reason, or
    the crawler's record of refused sites will not read, nothing is written
    (desk_refused_note). apply_task_notes.py asks again before it applies.
    """
    kind = (body.get("kind") or "").strip().lower()
    cid = (body.get("company_id") or "").strip()
    value = (body.get("value") or "").strip()

    KINDS = {"board", "founded", "posts-at", "website", "nothing"}
    if kind not in KINDS:
        return {"error": f"kind must be one of {sorted(KINDS)}"}
    if not cid:
        return {"error": "a note has to name the company it is about"}
    companies = read_companies()
    if not any(c["id"] == cid for c in companies):
        return {"error": f"no company with id {cid!r}"}
    # "nothing here" is the one kind whose value may be empty: it IS the
    # finding. Everything else without a value is an empty record.
    if kind != "nothing" and not value:
        return {"error": f"a {kind} note needs a value"}
    if kind in ("board", "website") and not value.startswith(("http://", "https://")):
        return {"error": "that does not look like an address"}
    if kind == "posts-at" and not re.match(r"https?://", value, re.I):
        # AN ADDRESS, AS FOR A BOARD OR A WEBSITE (2026-12-26, "comply with
        # cloudflare"): a value with no scheme was asked nothing, so
        # "acme-refused.com/jobs" was staged for a host that refused the
        # crawler - and could never land either (posts_at.check wants a link
        # for every place but two). A word is taken only for those two, the
        # places that take no link: by email only, an outside recruiter.
        import posts_at as _pa
        where, url, _note = _pa.from_note(value)
        bad = _pa.check(where, url)
        # ONLY THE PLACE'S OWN WORDS (2026-12-26, review round 9): from_note
        # keeps any text that mentions mail, recruit or agency as a free note,
        # so "recruiter: https://refused.example/jobs" was staged and applied,
        # a refused site's address kept on the record as text. A word is taken
        # only when it IS one of the two places (its key or its label), with
        # nothing beside it.
        if bad is None and _note:
            bad = "more than the place's own words"
        if bad:
            return {"error": f"that does not look like an address ({bad}): only \"{_pa.label('email')}\" "
                             f"or \"{_pa.label('recruiter')}\" is taken as a word"}
    if kind == "founded":
        # THE SAME CEILING act_set_founded USES. This once accepted 2027-2099,
        # which the founded action refuses and validate() now refuses too, so
        # the note would have sat pending forever with no way to land.
        this_year = dt.date.today().year
        if not (value.isdigit() and 1800 <= int(value) <= this_year):
            return {"error": f"a founding year is four digits between 1800 and {this_year}"}
    page = body.get("page_url").strip() if isinstance(body.get("page_url"), str) else ""
    if not (re.match(r"https?://", page, re.I) and ats.refusal_key(page)):
        return {"error": "Not noted: it names no web page it was taken on (page_url, an http or https "
                         "address), so it cannot be checked against the sites that refused the crawler. "
                         "Nothing was written (2026-12-26: \"comply with cloudflare\").",
                "refused": True}
    # A "NOTHING HERE" NOTE'S TEXT AS held_back READS IT (2026-12-27, review
    # round 12's verifier): it was asked only where it began http(s)://, so
    # "//refused.example/careers", "www.refused.example" or
    # "refused.example/careers" was staged and held only when applied. Now
    # the endpoint asks what held_back asks (nothing_note_addresses).
    asked = (nothing_note_addresses(value) if kind == "nothing"
             else [value] if re.match(r"https?://", value, re.I) else [])
    held = desk_refusal(cid, [page] + asked,
                        block=_page_belt()._block_from_url(value) if kind == "board" else None,
                        companies=companies, own=True)
    if held:
        return desk_refused_note(held)

    path = DATA / "task_notes.json"
    try:
        notes = json.loads(path.read_text())
    except Exception:                                   # noqa: BLE001
        notes = []
    notes.append({
        "company_id": cid,
        "kind": kind,
        "value": value or None,
        # WHAT THE PERSON WAS LOOKING AT. Stored with the answer for the same
        # reason every ruling here stores its brief: a note whose context is
        # gone cannot be checked later, and this project treats a label
        # without its input as useless.
        "saw": page,
        "by": "capture-extension",
        "at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "applied": False,
    })
    # write_atomic takes the OBJECT and serialises it itself. Handing it a
    # pre-serialised string writes a JSON *string* to the file, and the next
    # read comes back as str - which is exactly what the first test of this
    # function did on its second call.
    bad = save_decisions("task_notes.json", notes, "task-note",
                         why=f"{cid} {kind}", by="capture-extension")
    if bad:
        return {"error": bad}
    pending = sum(1 for n in notes if not n.get("applied"))
    return {"ok": True,
            "message": f"noted - {pending} waiting for apply_task_notes.py"}


def _ask_probe(url: str) -> dict:
    """Read a page a person pasted and say what it is. One fetch, no guessing.

    Returns {kind, ref, titles, host, error}. `kind` is an ATS type when the
    page carries that ATS's marker, "html" when our reader can enumerate job
    titles off it, and None when neither - which is an answer, not a failure,
    and the caller says so rather than wiring a page that lists nothing.

    NEVER OF A SITE THAT REFUSED THE CRAWLER (desk_refusal, 2026-12-25), and
    that is asked FIRST (review round 10): the address is asked before the
    marker table reads it, so a pasted Rippling or Gusto link, or one on a
    refused host, comes back as an error saying why and is not proposed as
    a board; the board a marker names - in the address or in the page - is
    asked too (desk_refusal of its block). Set board asks the company and
    the board again before it writes (act_set_board).
    """
    import add_company
    out = {"kind": None, "ref": None, "titles": [], "host": "", "error": None}
    clean, why = outward_url(url)
    if not clean:
        return dict(out, error=why or "that does not look like a link")
    out["host"] = (urllib.parse.urlsplit(clean).netloc or "").lower()
    refused = desk_refusal(None, [clean])
    if refused:
        return dict(out, error=f"the page was not read, {desk_skipped(refused)}: {refused}")

    def board_named(kindname, ref, read_page):
        held = desk_refusal(None, [], block={"type": kindname, "ref": ref})
        if held:
            return dict(out, error=(f"the page was read, and the {kindname} board it names was not "
                                    if read_page else f"the {kindname} board was not ")
                                   + f"proposed, {desk_skipped(held)}: {held}")
        return dict(out, kind=kindname, ref=ref)
    # the ATS marker table, against the URL itself first - a pasted
    # boards.greenhouse.io link needs no fetch to be recognised
    for kindname, pat in add_company.ATS_MARKERS:
        m = re.search(pat, clean, re.I)
        if m:
            return board_named(kindname, m.group(1), False)
    try:
        html, _note = add_company.fetch(clean)
    except Exception as exc:
        return dict(out, error=f"{type(exc).__name__}")
    if not html:
        return dict(out, error="the page could not be read")
    for kindname, pat in add_company.ATS_MARKERS:
        m = re.search(pat, html, re.I)
        if m:
            return board_named(kindname, m.group(1), True)
    try:
        rows = ats.fetch_html_titles(clean)
    except Exception as exc:
        return dict(out, error=str(exc)[:120])
    out["kind"] = "html"
    out["titles"] = [r.get("title", "") for r in rows if r.get("title")][:8]
    return out


def act_ask(body: dict) -> dict:
    """Read what somebody typed on a row and PROPOSE what to do about it.

    The row's buttons are a fixed set and the answer a person has is often
    not one of them: wiring Rain Bird's real board took four steps by hand
    when what the owner had was a link. This reads the link, probes it, and
    comes back with one proposal naming an EXISTING action and the exact
    body to send it. It writes nothing. The person clicks, and the ordinary
    action runs with all of its ordinary gates.
    """
    import ask as _ask
    cid = (body.get("id") or "").strip()
    text = (body.get("text") or "").strip()
    if not text:
        return {"error": "type something first"}
    companies = read_companies()
    c = next((x for x in companies if x.get("id") == cid), None)
    if c is None:
        return {"error": "no such company"}
    schema = read("schema.json", {"sectors": []})
    intent = _ask.read(text, c)
    out = _ask.propose(intent, c, schema=schema, companies=companies,
                       probe=_ask_probe)
    if out.get("error"):
        return {"ok": True, "understood": intent.get("kind"), "proposal": None,
                "says": out["error"]}
    action = out.get("action")
    if action not in _ask.ACCEPTABLE:
        # A PARSER BUG MAY PROPOSE THE WRONG THING; it may not propose an
        # operation nobody reviewed. The endpoint refuses rather than runs.
        return {"error": f"refusing to propose {action!r}"}
    return {"ok": True, "understood": intent.get("kind"),
            "proposal": {"action": action, "body": out["body"]},
            "says": out.get("says", ""), "evidence": out.get("evidence", [])}


def _ledger_state(cid):
    """One company's completeness, or None when the action names no company.

    Read straight off disk both times, because the point is what the WRITE
    changed - a cached view would report the ruling as having bought nothing.
    """
    if not cid:
        return None
    try:
        import ledger
        companies = read_companies()
        c = next((x for x in companies if x.get("id") == cid), None)
        if c is None:
            return None
        board = read("board.json", {})
        org = next((o for o in board.get("organizations", []) if o.get("id") == cid), None)
        return ledger.state(c, org)
    except Exception:
        # A REPORT MUST NEVER BREAK A RULING. This is commentary on a write
        # that has already happened; if it cannot be produced, the ruling
        # still stands and the person simply hears less about it.
        return None


def _ledger_unlocked(before, cid):
    after = _ledger_state(cid)
    if after is None:
        return None
    try:
        import ledger
        u = ledger.unlocked(before, after)
    except Exception:
        return None
    if not u["gained"] and not u["now_possible"]:
        return None
    lab = lambda k: ledger.FACTS[k]["label"]
    said = []
    if u["gained"]:
        said.append("now has " + ", ".join(lab(k) for k in u["gained"]))
    if u["now_possible"]:
        said.append("which puts " + ", ".join(lab(k) for k in u["now_possible"])
                    + " within reach")
    # WHAT A BOARD ACTUALLY BUYS IS ROLES, and they are not in the ledger
    # because a company with a readable board and nothing open is not
    # incomplete. But the payoff is the whole reason to wire one, so it is
    # said - and said as a promise about the next build rather than as a
    # count, because act_set_board does not fetch and claiming roles that
    # have not been read yet would be exactly the invented number this
    # project refuses everywhere else.
    if "board" in u["gained"]:
        said.append("its open roles appear on the next build")
    if "description" in u["gained"]:
        said.append("and its page now says what the company does")
    return {"gained": u["gained"], "now_possible": u["now_possible"],
            "says": "; ".join(said) + "."}


def act_dismiss(body: dict) -> dict:
    # POST {} answered 200 and journalled a dismissal keyed ""/"" as the
    # owner's ruling. A dismissal names the queue and the row or it is not one.
    queue, key = body.get("queue"), body.get("key")
    if not isinstance(queue, str) or not queue.strip() \
            or not isinstance(key, str) or not key.strip():
        return {"error": "a dismissal needs the queue and the key of the row"}
    # a write-up dismissal names the draft it saw (profile_dismissed), so the
    # company's next draft under the same key is not hidden with it
    saw = body.get("saw") if isinstance(body.get("saw"), dict) else None
    bad = dismiss(queue.strip(), key.strip(),
                  body.get("why", ""), by=(body.get("by") or "owner"), saw=saw)
    if bad:
        return {"error": bad}
    return {"ok": True, "message": "dismissed"}


def act_move(body: dict, action: str = "move") -> dict:
    """Move a company to a sector and category in one write.

    Dragging across sectors needs both fields to change together. Setting the
    sector alone would leave the old category behind, which validate() refuses -
    correctly, since 'Police' is not a category of General Gov.

    `action` is what the journal calls it, and it is not decoration. A drag on
    the Sort board is a ruling recorded NOWHERE ELSE; a wrong-bucket ruling
    goes through here too but is also written to placement_rulings.json.
    Counting both journal entries the same way either double-counts every
    placement or drops every drag, and both of those are the kind of quiet
    miscount this whole pass is about. So a placement journals as "place" and
    a drag journals as "move", and the ruling count can tell them apart.
    """
    companies = read_companies()
    c = next((x for x in companies if x["id"] == body.get("id")), None)
    if not c:
        return {"error": "company not found"}
    sec, cat = body.get("sector"), body.get("category")
    schema = read("schema.json", {"sectors": []})
    cats = {x["name"]: x["categories"] for x in schema["sectors"]}
    if sec not in cats:
        return {"error": f"unknown sector {sec}"}
    if not cat:
        # Dropping onto a sector rail says where it belongs, not which shelf.
        # Suppliers & Services is the catch-all when the sector has one.
        cat = "Suppliers & Services" if "Suppliers & Services" in cats[sec] \
              else cats[sec][0]
    if cat not in cats[sec]:
        return {"error": f"{cat} is not a category of {sec}"}
    # ONTO ONE OF ITS OWN EXTRAS is a promote, not a move: validate() would
    # refuse it as "filed twice" and name no way out.
    if any((a.get("sector"), a.get("category")) == (sec, cat) for a in c.get("also") or []):
        return {"error": f"{c['name']} is already also filed under {sec} / {cat}: "
                         f"Make main swaps it with the main group"}
    was = f"{c['sector']} / {c['category']}"
    c["sector"], c["category"] = sec, cat
    err = validate(companies)
    if err:
        return {"error": err}
    bad = save_companies(companies, action,
                         why=(body.get("why") or ""),
                         by=(body.get("by") or "owner"))
    if bad:
        return {"error": bad}
    return {"ok": True, "message": f"{c['name']}: {was} -> {sec} / {cat}",
            "sector": sec, "category": cat}


def sort_companies(sector: str) -> dict:
    companies = read_companies()
    board = read("board.json", {})
    schema = read("schema.json", {"sectors": []})
    posts = collections.Counter(p["company_id"] for p in board.get("postings", []))
    cats = {x["name"]: x["categories"] for x in schema["sectors"]}
    if sector not in cats:
        sector = next(iter(cats), "")
    # The placement queue already asked this question for some of these. Marking
    # them here means the board shows its own suggestions instead of hiding them
    # in another tab.
    flagged = {i["id"]: i["suggested"] for i in q_placement(companies, board)}
    # AN EXTRA GROUP'S CARD COUNTS THE ROLES FILED IN THAT GROUP (review,
    # 2026-12-15): it showed the company's whole posting count, so a card on
    # a board whose buyer none of its ads name sorted to the top on roles
    # that board never sees. The role rule (placements.role_also) is applied
    # here as build_board.file_roles applies it - by placements.ad_names, the
    # model's buyer read of the role where one applies, else the ad's
    # buyers_in_ad and its title - so a board drawn before the rule counts the
    # same, and the desk and the board cannot disagree.
    pats = None
    reads = read(placements.BUYER_READS_FILE, {})
    filed, why_filed = _roles_by_extra(companies, board, reads, schema, sector)

    def row(c, category, extra):
        return {"id": c["id"], "name": c["name"], "category": category,
                "description": c.get("description"), "website": c.get("website"),
                "location": c.get("location"),
                "year_founded": c.get("year_founded"),
                "events": _events(c.get("description")),
                "ats": (c.get("ats") or {}).get("type"),
                "postings": (filed.get((c["id"], sector, category), 0) if extra
                             else posts.get(c["id"], 0)),
                # the roles the rule files on an extra in another group, each with
                # its quote and 'read <date>' or the matcher's word (2026-12-15)
                **({"roles": _role_lines(why_filed, c["id"], sector, category)}
                   if extra and c["sector"] != sector else {}),
                "suggested": flagged.get(c["id"]),
                # AN EXTRA GROUP IS ON THE BOARD TOO, badged: a company filed
                # here through `also` was invisible on the board of the group
                # it is filed in. Its card names its main group, and a drag
                # of it would move the main group, so the page does not drag it.
                **({"also": True, "main": f"{c['sector']} / {c['category']}"}
                   if extra else {})}
    rows = [row(c, c["category"], False) for c in companies if c["sector"] == sector]
    rows += [row(c, a.get("category"), True) for c in companies
             if c["sector"] != sector
             for a in c.get("also") or [] if a.get("sector") == sector]
    rows += [row(c, a.get("category"), True) for c in companies
             if c["sector"] == sector
             for a in c.get("also") or []
             if a.get("sector") == sector and a.get("category") != c["category"]]
    rows.sort(key=lambda r: (-r["postings"], r["name"].lower()))
    out = {"sector": sector, "sectors": list(cats), "categories": cats[sector], "companies": rows}
    # THE BUYER READS' LINE, only once there is something to say (blind review,
    # 2026-12-15: switched off, every Sort board page said "0 read · 285 matcher"):
    # the nightly phase switched on, or reads on file. Of THIS board's roles: the
    # companies with this group as an extra in another group
    if _buyer_phase_on() or (isinstance(reads, dict) and reads):
        out["buyer_reads"] = buyer_read_check(companies, board, reads, schema,
                                              pats or placements.buyer_patterns(schema), sector=sector)
    return out


def _roles_by_extra(companies: list, board: dict, reads, schema: dict, sector: str | None = None):
    """(filed, why) of the board's roles on the groups a company is filed in besides its
    main one, as build_board.file_roles files them (placements.role_also on
    placements.ad_filing: the model's buyer read of the role where one applies, else the
    ad's buyers_in_ad and its title), so the desk and the board cannot disagree: `filed`
    counts the rows each (company id, group, category) holds, and `why`, for an extra in
    another group than the role's main one, gives each opening filed there its line
    (_filed_why: the read's quote and day, or the matcher's word and why) - ONE LINE AN
    OPENING, the matcher's word where it files any of the opening's rows, so a read that
    covers one location of it is never shown as covering them all. With `sector`, that
    group alone (the Sort board's)."""
    pats = None
    renamed = group_names.renamed_of(schema)
    filed: collections.Counter = collections.Counter()
    why: dict = collections.defaultdict(dict)
    by_id = {c["id"]: c for c in companies}
    for p in board.get("postings", []):
        if not any(isinstance(a, dict) and (sector is None or a.get("sector") == sector)
                   for a in p.get("also") or []):
            continue
        if pats is None:
            pats = placements.buyer_patterns(schema)
        f = placements.ad_filing(p, reads, pats, renamed)
        for a in placements.role_also(p["also"], p.get("sector"), f["named"]) or []:
            if sector is not None and a["sector"] != sector:
                continue
            key = (p["company_id"], a["sector"], a["category"])
            filed[key] += 1
            if a["sector"] != p.get("sector"):
                seen = why[key]
                oid = p.get("opening_id") or p.get("id")
                line = _filed_why(p, f, a["sector"], reads, _review_can_read(p, by_id.get(p["company_id"])))
                if oid not in seen or (line["by"] == "matcher" and seen[oid]["by"] == "read"):
                    seen[oid] = line
    return filed, why


def _role_lines(why: dict, cid: str, sector: str, category: str) -> list:
    """The lines of the roles one extra group holds (_roles_by_extra), by title."""
    return sorted((why.get((cid, sector, category)) or {}).values(),
                  key=lambda r: (r["title"].lower(), r["opening_id"]))


def placement_roles(items: list, companies: list, board: dict) -> list:
    """THE PLACEMENT QUEUE'S EXTRA GROUPS WITH THEIR ROLES (blind review, 2026-12-15):
    each extra in another group than the company's main one carries `roles`, the lines
    the Sort board's card shows (_role_lines: each role the rule files there, with the
    model's quote and its day, or the matcher's word and why), so a person deciding
    whether to keep, remove or promote an extra sees what it holds. Only for the items
    the page is sent (the queue's counts never need it); new dicts, the items untouched."""
    want = {i["id"] for i in items if i.get("also")}
    if not want:
        return items
    schema = read("schema.json", {"sectors": []})
    reads = read(placements.BUYER_READS_FILE, {})
    sub = {"postings": [p for p in board.get("postings", []) if p.get("company_id") in want]}
    _filed, why = _roles_by_extra([c for c in companies if c["id"] in want], sub, reads, schema)
    out = []
    for i in items:
        if i["id"] not in want:
            out.append(i)
            continue
        main = (i.get("current") or {}).get("sector")
        also = [dict(a, roles=_role_lines(why, i["id"], a.get("sector"), a.get("category")))
                if isinstance(a, dict) and a.get("sector") != main else a for a in i["also"]]
        out.append(dict(i, also=also))
    return out


def _review_roles():
    """scripts/review_roles.py, imported the first time the desk asks (it is heavy and
    the desk needs two small things of it: the switch and what its reads can reach), or
    None when it will not import."""
    try:
        import review_roles
    except Exception:                                     # noqa: BLE001 - the desk still draws
        return None
    return review_roles


def _buyer_phase_on() -> bool:
    """Is the nightly buyer read switched on (review_roles.BUYER_PHASE)?"""
    rr = _review_roles()
    return bool(rr and getattr(rr, "BUYER_PHASE", False))


def _review_can_read(p: dict, co) -> bool:
    """Can the nightly buyer read ever get this row's ad (review_roles._readable: never a
    Workday board, a hand capture, an HQ job or a page-read row)?"""
    rr = _review_roles()
    return True if rr is None else bool(rr._readable(p, co or {}))


def _read_gap(p: dict, f: dict, reads, groups, readable: bool = True) -> str:
    """Why no buyer read files this posting for `groups` and the matcher does, or "" when
    a read does (blind review, 2026-12-15: every fallback said "no read yet"):
      "group added since its read" - a read applies, but was not asked about one of them;
      "ad changed since its read"  - a read is on file of another ad (its digest);
      "no ad the review can read"  - a Workday role, a hand capture, an HQ or page-read row;
      "no read yet"                - none on file, or only a paid try with no answer."""
    r = f.get("read")
    if r:
        return "" if set(groups) <= r["asked"] else "group added since its read"
    rec = (reads or {}).get(p.get("opening_id") or "") if isinstance(reads, dict) else None
    if placements.is_read(rec):
        return "ad changed since its read"
    return "no read yet" if readable else "no ad the review can read"


def _filed_why(p: dict, f: dict, sector: str, reads=None, readable: bool = True) -> dict:
    """Why the role rule files one posting under an extra group (`sector`, not its
    main one): {title, opening_id, by, on, quote, title_names, why}. `by` is "read" when
    the model's read of its ad was asked about the group (`on` its day, `quote` its
    words when the model named it), else "matcher", and `why` says why no read applies
    (_read_gap: no read yet, ad changed since its read, group added since its read, no
    ad the review can read); `title_names` when the title alone names the buyer."""
    r = f.get("read")
    by_read = bool(r) and sector in r["asked"]
    return {"title": p.get("title") or "", "opening_id": p.get("opening_id") or p.get("id") or "",
            "by": "read" if by_read else "matcher", "on": r["on"] if by_read else None,
            "quote": (r["named"].get(sector) or None) if by_read else None,
            "title_names": sector in f["title"],
            "why": None if by_read else _read_gap(p, f, reads, [sector], readable)}


def buyer_read_check(companies: list, board: dict, reads: dict, schema: dict, pats: dict,
                     sector: str | None = None) -> dict:
    """THE MODEL AGAINST THE MATCHER, for a person to spot-check (owner, 2026-12-15:
    the desk "lists every role where the model and the matcher disagree"). Over every
    opening on the board at a company with an extra in another group
    (placements.cross_groups, from companies.json) - with `sector`, only the companies
    with THAT group as an extra in another group, the Sort board's own (blind review,
    2026-12-15) - EVERY ROW OF IT (an opening advertised in several places is one role):
    `read` openings a buyer read applies to on every row (asked about `sector`, or about
    every extra), `fallback` openings the matcher files on one row at least, `why` those
    counted by why (_read_gap), and `disagree`, each opening with a read whose filing
    the model and the matcher differ on, on any of its rows (with `sector`, on that
    group): {company, title, opening_id, on, model: [groups], matcher: [groups the
    matcher files on any row], quotes: {group: quote}, postings: rows}, its groups the
    company's extras in another group. The matcher is computed anyway, so this is a
    free, ongoing measure of both."""
    renamed = group_names.renamed_of(schema)
    cos = {c["id"]: c for c in companies
           if placements.cross_groups(c) and (sector is None or sector in placements.cross_groups(c))}
    by: dict = collections.defaultdict(list)
    for p in board.get("postings", []):
        if p.get("company_id") in cos:
            by[p.get("opening_id") or p.get("id")].append(p)
    n_read = n_fall = 0
    whys: collections.Counter = collections.Counter()
    disagree = []
    for oid, rows in by.items():
        c = cos[rows[0]["company_id"]]
        extras = set(placements.cross_groups(c))
        scope = {sector} if sector else extras
        fs = [placements.ad_filing(p, reads, pats, renamed) for p in rows]
        gaps = [g for g in (_read_gap(p, f, reads, scope, _review_can_read(p, c)) for p, f in zip(rows, fs)) if g]
        if gaps:
            n_fall += 1
            whys[gaps[0]] += 1
            continue
        n_read += 1
        r = fs[0]["read"]
        model = extras & fs[0]["named"]
        matchers = [extras & (f["title"] | f["matcher"]) for f in fs]
        if any(scope & m != scope & model for m in matchers):
            disagree.append({"company": c.get("name") or c["id"], "title": rows[0].get("title") or "",
                             "opening_id": oid, "on": r["on"], "model": sorted(model),
                             "matcher": sorted(set().union(*matchers)),
                             "quotes": {g: q for g, q in sorted(r["named"].items()) if g in extras},
                             "postings": len(rows)})
    disagree.sort(key=lambda d: (d["company"].lower(), d["title"].lower(), d["opening_id"]))
    return {"read": n_read, "fallback": n_fall, "why": dict(sorted(whys.items())), "disagree": disagree}


def sort_roles() -> dict:
    board = read("board.json", {})
    over = read("family_overrides.json", {})
    seen = {}
    for p in board.get("postings", []):
        if p.get("family") != "other":
            continue
        t = p["title"]
        if t in over or is_dismissed("unclassified", t):
            continue
        e = seen.setdefault(t, {"title": t, "company": p["company"],
                                "url": p.get("url"), "count": 0})
        e["count"] += 1
    rows = sorted(seen.values(), key=lambda r: (-r["count"], r["title"].lower()))
    return {"families": {k: v for k, v in roles.LABEL.items() if k != "other"},
            "titles": rows}


def act_proposal_ruling(body: dict) -> dict:
    """Accept or reject an agent proposal, by store key, through the one door.

    The applier is scripts/proposal_rulings.py, shared with the CLI and with
    the web admin's apply step, so the gates are identical whichever way a
    ruling arrives. This function only reads the body and passes it on; a
    gate that lived here would be a gate the CLI walked past.
    """
    import proposal_rulings, agents
    key = (body.get("key") or "").strip()
    if not key:
        return {"error": "need a proposal key"}
    store = agents.load()
    return proposal_rulings.rule(store, key, bool(body.get("accept")),
                                 why=(body.get("why") or ""),
                                 by=(body.get("by") or "owner"),
                                 force=bool(body.get("force")),
                                 expect_at=(body.get("at") if isinstance(body.get("at"), str)
                                            else None))


def act_profile_cut(body: dict) -> dict:
    """Put a write-up on the page without the sentences a person struck.

    The applier is proposal_rulings.accept_without, which sends the trimmed
    text back through the door (check_profile) before anything lands. Body:
    {key, cut: [sentence numbers counted from 0], texts: [each struck
    sentence as shown, in the order of sorted(cut)], why}. The texts are
    required from the page: a number alone cuts whatever sits there now."""
    import proposal_rulings, agents
    key = (body.get("key") or "").strip()
    if not key:
        return {"error": "need a proposal key"}
    cut = body.get("cut")
    texts = body.get("texts")
    if not isinstance(texts, list):
        return {"error": "send the struck sentences' text with their numbers"}
    # the tab always sends the draft's timestamp when the row has one; a
    # body without it is held to it anyway ("" means "the tab saw none")
    at = body.get("at") if isinstance(body.get("at"), str) else ""
    return proposal_rulings.accept_without(agents.load(), key, cut,
                                           why=(body.get("why") or ""),
                                           by=(body.get("by") or "owner"),
                                           expect=texts, expect_at=at)


def sweep_gaps(c: dict, board_org: dict | None, news: dict,
               rival_pending: set, captured: set | None = None) -> list:
    """What is outstanding on one company's public page. [] when nothing is.

    DERIVED EVERY TIME, never stored. A gap either exists in the file or it
    does not, so asking the file is always current; a cached list would be one
    more thing to keep in step. The only thing stored about a sweep is the
    person's sign-off, because that is the one fact no file can answer.

    EACH GAP NAMES THE QUEUE THAT CLOSES IT, so the sweep hands off rather
    than growing its own writes. A surface that both lists work and does it is
    a second door onto the map, and this repo has one door per fact.
    """
    captured = captured if captured is not None else set()
    out = []
    if not (c.get("description") or "").strip():
        out.append({"gap": "description", "queue": "miscategorized",
                    "what": "no one-line description"})
    if not c.get("vendor_type"):
        out.append({"gap": "tags", "queue": "miscategorized",
                    "what": "no vendor_type, so it carries no `sells` tag"})
    if not c.get("profile"):
        out.append({"gap": "write-up", "queue": "profiles",
                    "what": "no write-up on the page"})
    if "sells_to_gov" not in c:
        out.append({"gap": "buyer", "queue": "proposals",
                    "what": "nobody has read who buys it"})
    if not (c.get("competitors") or c.get("competitors_none_found")):
        out.append({"gap": "competitors", "queue": "proposals",
                    "what": ("a shortlist is proposed and waiting"
                             if c["id"] in rival_pending
                             else "no competitors, and none proposed")})
    # A BOARD, A CAPTURE, OR NOTHING TO GET - three states, not two. `ats`
    # means a fetcher reads it nightly. `posts_at` means "they post here and
    # we are not counting it", which was written to stop "advertises on
    # LinkedIn" being filed identically to "hires by word of mouth". That fix
    # left the SAME collapse one layer down: 41 of the 45 companies carrying
    # posts_at have their openings on a page a person can open right now, and
    # exactly one is genuinely finished. Calling all 45 done hides a worklist.
    #
    # So `reach` decides. `capture` is a job somebody can do - open the page,
    # click the extension - and it closes when postings actually land in
    # manual.json. `none` is finished: an outside recruiter, an email address,
    # a parent's board whose openings cannot be scoped to this company.
    if (c.get("ats") or {}).get("type") not in STRUCTURED_ATS:
        import posts_at as _pa
        if not c.get("posts_at"):
            # A PAGE SCAN THAT PRODUCED A VERDICT IS A READABLE BOARD. html
            # is not in STRUCTURED_ATS because coverage.py refuses to count
            # a page scan as coverage - fragile, yes - but "no readable
            # board" was being printed on 11 of Parks & Rec's pages whose
            # boards refresh reads every night (Rain Bird: one AE role,
            # CampLife: sales roles, none AE). A gap that names a fact the
            # file contradicts is the honesty rule inverted. The gap stays
            # for the html board whose scan read nothing, which is the
            # same row `No board found` now offers.
            # A PAGE THE PAGE READER READ is a readable board too, though
            # refresh still calls it "Unknown" (_page_was_read): `board_org`
            # is the company's organization on board.json, or None.
            h = c.get("hiring") or {}
            page_read = ((c.get("ats") or {}).get("type") == "html"
                         and (h.get("status") not in (None, "", "Unknown")
                              or _page_was_read(board_org)))
            if not page_read:
                out.append({"gap": "board", "queue": "boards",
                            "what": "no readable board and no note on where "
                                    "they post"})
        else:
            r = _pa.reach(c["posts_at"])
            if r == "capture" and c["id"] not in captured:
                out.append({"gap": "capture", "queue": "boards",
                            "what": "their openings are on a page a person "
                                    "can read - open it and click the "
                                    "extension"})
            elif r == "unknown":
                out.append({"gap": "where", "queue": "boards",
                            "what": "recorded as posting 'somewhere else', "
                                    "which says nothing about whether "
                                    "anything can be got"})
    # NEWS HAS THREE STATES AND ONLY ONE IS A GAP. "checked, none found" is an
    # answer somebody got - 501 companies carry it - and reporting it as
    # missing is the false "no listings" this project refuses everywhere else.
    if c["id"] not in news:
        out.append({"gap": "news", "queue": None,
                    "what": "never checked for news"})
    return out


# The ats types coverage.py counts as a real API. One list, one place.
STRUCTURED_ATS = {"ashby", "greenhouse", "lever", "workable", "recruitee",
                  "breezy", "smartrecruiters", "bamboohr", "workday",
                  "rippling", "jazzhr", "icims", "paylocity", "oracle",
                  "jibe", "adp", "gusto", "gem", "hirebridge", "applicantpro", "teamtailor", "pinpoint", "zohorecruit", "comeet", "trakstar", "jobvite", "jobvitefeed", "trinethire", "jobscore", "clearcompany", "phenom", "eightfold", "successfactors", "amazonjobs", "ibmcareers"}


def q_sweep(companies, board, category: str | None = None,
            sector: str | None = None) -> list:
    """One category's pages, worst-first, with what each one still needs.

    THE SECTOR IS HALF THE ADDRESS. Filtering on the category name alone
    read "Suppliers & Services" as one category and returned 180 pages from
    SIX sectors - 76 Public Safety, 55 General Gov, 24 Transit, 17 Public
    Works, 6 Parks & Rec, 2 Airports - under a heading naming one. The
    picker one level up already keys on (sector, category) and had the right
    answer; the drill-down threw the sector away. Somebody working Parks & Rec
    page by page would have been handed six sectors and told it was one
    category, which is the "a sector is never also a category" defect this
    repo names, reached from the other side.

    ORDERED BY OPEN ROLES because that is who sees the page. A company with 32
    live reqs and no write-up is a hole a visitor falls into today; the same
    hole at zero reqs is bookkeeping.
    """
    import page_reviews
    news = read("news.json", {})
    reviews = page_reviews.load()
    store = read("agent_proposals.json", {})
    rival_pending = {v.get("id") for v in (store.values()
                     if isinstance(store, dict) else [])
                     if isinstance(v, dict) and v.get("kind") == "rival"
                     and v.get("status") == "pending"}
    orgs = {o.get("id"): o for o in board.get("organizations", [])}
    jobs = {i: o.get("open_roles", 0) or 0 for i, o in orgs.items()}
    # WHAT A PERSON HAS ALREADY GONE AND GOT. A capture gap closes when the
    # postings land, not when somebody notes where they are.
    man = read("manual.json", {})
    captured = {p.get("company_id") for p in (man.get("postings") or [])
                if isinstance(p, dict) and p.get("company_id")}
    import page_belt
    ctx = page_belt.context(companies, board)
    out = []
    for c in companies:
        if sector and c.get("sector") != sector:
            continue
        if category and c.get("category") != category:
            continue
        gaps = sweep_gaps(c, orgs.get(c["id"]), news, rival_pending, captured)
        rev = reviews.get(c["id"])
        out.append({
            "id": c["id"], "name": c.get("name"),
            "sector": c.get("sector"), "category": c.get("category"),
            "open_roles": jobs.get(c["id"], 0),
            "website": c.get("website"),
            "description": c.get("description"),
            "gaps": gaps,
            "reviewed": rev or None,
            "stale": page_reviews.stale_for(rev, page_belt.reds(c, ctx)),
        })
    out.sort(key=lambda r: (-r["open_roles"], r["name"] or ""))
    return out


def page_detail(companies, board, cid: str) -> dict:
    """Everything the approval screen needs about ONE company, in one read.

    THE SCREEN IS A FINAL APPROVAL, so it has to show the same gaps the sweep
    counts, the same proposals the queues hold, and the page a stranger
    actually gets - from the same functions, not from second copies of them.
    A screen that computes "done" its own way will disagree with the queue it
    came from, and the owner will be right to stop trusting both.

    The built page is STALE BY CONSTRUCTION: it is what build_site last
    wrote, so an edit made here does not appear in it until the next build.
    `built` carries that timestamp so the screen can say so out loud rather
    than letting last week's render read as live.
    """
    import brand as _brand
    import page_reviews
    c = next((x for x in companies if x.get("id") == cid), None)
    if not c:
        return {"error": "company not found"}
    news = read("news.json", {})
    store = read("agent_proposals.json", {})
    rows = store.values() if isinstance(store, dict) else []
    rival_pending = {v.get("id") for v in rows
                     if isinstance(v, dict) and v.get("kind") == "rival"
                     and v.get("status") == "pending"}
    man = read("manual.json", {})
    captured = {x.get("company_id") for x in (man.get("postings") or [])
                if isinstance(x, dict) and x.get("company_id")}
    jobs = {o.get("id"): o for o in board.get("organizations", [])}

    # EVERY PENDING PROPOSAL ABOUT THIS COMPANY, carrying its store key, so
    # the screen can rule it through proposal_rulings rather than editing the
    # field behind the door's back.
    pending = []
    for k, v in (store.items() if isinstance(store, dict) else []):
        if not isinstance(v, dict) or v.get("id") != cid:
            continue
        if v.get("status") != "pending":
            continue
        pending.append({"key": k, "kind": v.get("kind"),
                        "confidence": v.get("confidence"),
                        "why": v.get("why"), "value": v.get("value"),
                        "field": v.get("field"),
                        "rivals": v.get("rivals"), "add": v.get("add"),
                        "paragraphs": v.get("paragraphs"),
                        "verdict": v.get("verdict")})
    pending.sort(key=lambda r: str(r.get("kind")))

    page = (ROOT / "public" / "c" / f"{cid}.html")
    rev = page_reviews.load().get(cid)
    gaps = sweep_gaps(c, jobs.get(cid), news, rival_pending, captured)
    org = jobs.get(cid) or {}
    return {
        "company": c,
        "gaps": gaps,
        "pending": pending,
        "reviewed": rev or None,
        "stale": page_reviews.stale_for(rev, _page_belt().reds(
            c, _page_belt().context(companies, board))),
        "open_roles": org.get("open_roles", 0) or 0,
        "on_board": bool(org),
        # the artifact, and when it was made
        "built": (dt.datetime.fromtimestamp(page.stat().st_mtime)
                  .isoformat(timespec="minutes") if page.exists() else None),
        # ALWAYS a preview: built if there is one, rendered if there is not.
        "preview": f"/preview/c/{cid}.html" if org else None,
        "published": page.exists(),
        # what this company is short of before build_site will publish it -
        # the same three facts has_static_page asks for, said out loud
        "needs_to_publish": ([] if page.exists() else
                             [w for w, ok in
                              (("an open role", bool(org.get("open_roles"))),
                               ("a write-up", bool((org.get("profile") or {}).get("paragraphs")
                                                   if isinstance(org.get("profile"), dict) else False)),
                               ("a competitor shortlist", bool(org.get("competitors"))))
                              if not ok]),
        # THE DOMAIN LIVES IN ONE PLACE. brand.json owns it; a literal here is
        # what check_the_domain_lives_in_one_place refuses, and it refused
        # this one.
        "live": f"{_brand.SITE}/c/{cid}",
    }


def act_page_review(body: dict) -> dict:
    """Sign one page off, or take the sign-off back.

    Not in OPEN_ACTIONS: it is a ruling with an author, and the console code
    is what says the author is the person at the terminal.
    """
    import page_reviews
    cid = str(body.get("company_id") or "").strip()
    if not cid:
        return {"error": "which company?"}
    companies = read_companies()
    c = next((x for x in companies if x.get("id") == cid), None)
    if c is None:
        return {"error": f"no company {cid!r}"}
    rows = page_reviews.load()
    by = str(body.get("by") or "owner")
    if body.get("clear"):
        if cid not in rows:
            return {"error": f"{c.get('name')} was not signed off"}
        rows.pop(cid)
        bad = page_reviews.save(rows, "page-review-clear",
                                why=f"re-opened {cid}", by=by)
        return {"error": bad} if bad else {
            "ok": True, "message": f"{c.get('name')} re-opened"}
    # ONE SIGN-OFF, WHICHEVER SCREEN IT COMES FROM. The page belt records the
    # nine-item checklist the page had at that moment, server-side; this
    # older sweep button used to record sweep_gaps' names instead, and two
    # vocabularies in one file is how "what did it lose since" goes wrong.
    import page_belt
    return page_belt.act_submit({"id": cid, "by": by,
                                 "note": body.get("note") or ""})

# --- THE SHIFT (option 5 of the admin canvas; owner, 2026-10-23: "build
# option 5 for the admin") -------------------------------------------------
#
# A shift is a time box the owner picks (10, 20 or 30 minutes) and a HAND the
# server deals from every queue: people waiting first, then the rows that
# move board health most, a few from each queue. Every number on it is a
# real board measure - the score, what one settled row moves it by
# (board_health per_item), what moved while the shift ran - and none rewards
# volume (check_admin_game). The rules the belt keeps hold here:
#   - only the belt's queues are ruled with a key (BELT_QUEUES); every other
#     card is the queue's own card, read and ruled at the speed it needs, and
#     Acquisitions is never dealt;
#   - a card is checked against its queue before it is shown, because a row
#     ruled in another tab or applied overnight would otherwise be written
#     over (shift_card);
#   - the summary counts rulings from _ruling_stamps, the one definition of
#     a ruling, never the page's clicks;
#   - the size of the deal is one card a minute: a deck size, never a pace.
SHIFT_MINUTES = (10, 20, 30)
SHIFT_QUEUES = ("submissions", "miscategorized", "websites", "vendors",
                "boardfound", "founded", "profiles")
SHIFT_KEY = {"submissions": "id", "miscategorized": "id", "websites": "id",
             "vendors": "key", "boardfound": "id", "founded": "id",
             "profiles": "key"}
SHIFT_BAR = {"miscategorized": "Right bucket, public rows",
             "websites": "Names reachable", "vendors": "Scope settled",
             "boardfound": "Boards found", "founded": "Founding years"}
SHIFT_PEOPLE = ("submissions",)
SHIFT_LOG = "admin_shifts.jsonl"


def _shift_rows(q: str, companies, board) -> list:
    """The rows of a queue a shift may deal: on the belt's queues only the
    rows the belt itself would ride (beltable() in admin.html)."""
    rows = QUEUES[q](companies, board)
    if q == "miscategorized":
        rows = [r for r in rows if r.get("proposed_sector") and r.get("confidence") != "none"]
    if q == "vendors":
        rows = [r for r in rows if (r.get("description") or "").strip()]
    return rows


def _shift_points(q: str, row: dict, per: dict) -> float:
    """How far settling this row moves the score, at most. A wrong-bucket row
    nobody can see moves nothing; confirming a year already shown moves
    nothing (only a blank one counts)."""
    bar = SHIFT_BAR.get(q)
    if not bar:
        return 0.0
    if q == "miscategorized" and not row.get("open_roles"):
        return 0.0
    if q == "founded" and row.get("kind") != "blank":
        return 0.0
    return per.get(bar) or 0.0


def _shift_rank(q: str, row: dict, per: dict) -> float:
    """Where a row sits in the deal. Its points, except that a founding year
    already on a public card ranks with the blanks: q_founded puts the
    unconfirmed years first because an agent's year nobody has stood behind
    reads as a fact, and ranking by points alone dealt every blank before
    any of them (review, 2026-10-24). The card still says it moves nothing."""
    if q == "founded":
        return per.get(SHIFT_BAR[q]) or 0.0
    return _shift_points(q, row, per)


def _shift_no_points(q: str, row: dict) -> str | None:
    """Why a card moves no points, in words, or None when it does."""
    if q in SHIFT_PEOPLE:
        return "a person is waiting"
    if q == "miscategorized" and not row.get("open_roles"):
        return "no open posting, so not a public row"
    if q == "founded" and row.get("kind") != "blank":
        return "it checks a year already shown"
    if q not in SHIFT_BAR:
        return "this queue checks work before it reaches the board"
    return None


def _health(companies, board, sector: str = "") -> dict:
    """board_health for one department, saying which part it cannot scope: a
    vendor waiting on an in/out call has no department, so Scope settled is
    the whole board's in every department (review, 2026-10-24)."""
    h = board_health(_scoped(companies, sector), board)
    if sector:
        for p in h["parts"]:
            if p["label"] == "Scope settled":
                p["note"] += " (the whole board: a vendor waiting on a call has no department)"
    return h


def _scoped(companies, sector: str):
    return [c for c in companies if c.get("sector") == sector] if sector else companies


def shift_hand(companies, board, minutes: int, sector: str = "") -> dict:
    minutes = minutes if minutes in SHIFT_MINUTES else 20
    n = minutes
    cap = max(2, -(-n // 4))            # no queue takes more than a quarter
    health = _health(companies, board, sector)
    per = {p["label"]: p.get("per_item") or 0.0 for p in health["parts"]}
    pct = {p["label"]: p.get("pct") for p in health["parts"]}
    rows_of, waiting, held, everywhere = {}, {}, {}, {}
    for q in SHIFT_QUEUES:
        # ONE MEANING OF "WAITING": the queue's rows in this department, the
        # same rows its tab lists. Rows the belt would not ride (nothing for
        # the guesser to go on) are never dealt, and the hand says how many.
        full, applies = in_sector(q, QUEUES[q](companies, board), sector, companies)
        rows, _ = in_sector(q, _shift_rows(q, companies, board), sector, companies)
        rows_of[q] = rows
        waiting[q] = len(full)
        held[q] = len(full) - len(rows)
        everywhere[q] = bool(sector) and not applies
    people = [(q, r) for q in SHIFT_PEOPLE for r in rows_of[q]][:n]
    pool = [(-_shift_rank(q, r, per), SHIFT_QUEUES.index(q), i, q, r)
            for q in SHIFT_QUEUES if q not in SHIFT_PEOPLE
            for i, r in enumerate(rows_of[q])]
    pool.sort(key=lambda x: x[:3])
    taken, per_q = [], {}
    for _p, _qi, _i, q, r in pool:
        if len(people) + len(taken) >= n:
            break
        if per_q.get(q, 0) >= cap:
            continue
        per_q[q] = per_q.get(q, 0) + 1
        taken.append((q, r))
    order = {q: i for i, q in enumerate(SHIFT_QUEUES)}
    taken.sort(key=lambda qr: order[qr[0]])          # one queue's cards together
    cards = []
    for q, r in people + taken:
        pts = _shift_points(q, r, per)
        cards.append({"queue": q, "label": LABEL[q], "key": r.get(SHIFT_KEY[q]),
                      "keyed": q in BELT_QUEUES,
                      "moves": SHIFT_BAR.get(q) if pts else None,
                      "no_points": None if pts else _shift_no_points(q, r),
                      "points": round(pts, 4), "item": r})
    groups = []
    for q in SHIFT_QUEUES:
        mine = [c for c in cards if c["queue"] == q]
        if not mine:
            continue
        bar = SHIFT_BAR.get(q)
        groups.append({"queue": q, "label": LABEL[q], "waiting": waiting[q],
                       "held": held[q],
                       "dealt": len(mine), "all_departments": everywhere[q],
                       "people": q in SHIFT_PEOPLE, "moves": bar,
                       "pct_now": pct.get(bar) if bar else None,
                       "points": round(sum(c["points"] for c in mine), 2)})
    return {"minutes": minutes, "sector": sector or None, "dealt_at": now(),
            "health": health,
            "points_open": round(100 - health["exact"], 1) if health.get("exact") is not None else None,
            "points": round(sum(c["points"] for c in cards), 2),
            "people_waiting": sum(len(rows_of[q]) for q in SHIFT_PEOPLE),
            "cards": cards, "groups": groups}


def shift_card(companies, board, queue: str, key, sector: str = "") -> dict:
    """Is this card still waiting? {pending, item}: the row as its queue holds
    it NOW, or pending false when it has left the queue."""
    if queue not in SHIFT_QUEUES:
        return {"error": f"{queue!r} is not dealt in a shift"}
    for r in _shift_rows(queue, companies, board):
        if r.get(SHIFT_KEY[queue]) == key:
            return {"pending": True, "item": r}
    return {"pending": False, "item": None}


def shift_summary(since: str, companies, board, sector: str = "") -> dict:
    """What a shift did, from the records: rulings by a person since it
    started (_ruling_stamps), the proposals among them taken as proposed, how
    many of those were made far enough apart to count (READ_SECONDS after the
    ruling before it, of ANY queue - a mixed hand must not make a fast click
    look considered), the undos, and board health now. Other people's and
    agents' writes are not counted as rulings; health is the board's, so it
    moves with anybody's write and is labelled that way."""
    t0 = _ts(since)
    if not t0:
        return {"error": "a shift summary needs the time it started"}
    stamps = _ruling_stamps(True)
    mine = [(t, q) for t, q in stamps if t >= t0]
    by_queue: dict = {}
    for _t, q in mine:
        by_queue[LABEL.get(q, q)] = by_queue.get(LABEL.get(q, q), 0) + 1
    # THE PROPOSALS, each ruled record with whether it took the proposal;
    # a wrong-bucket ruling with no proposal on file is still a ruling, and
    # still the one before the next
    props, plain = [], []
    for rec in read("placement_rulings.json", {}).values():
        if not isinstance(rec, dict) or not _is_person(rec.get("by")) or rec.get("via"):
            continue
        t, prop = _ts(rec.get("at")), _seen_proposal(rec)
        if t and prop:
            props.append((t, f"{rec.get('sector')} / {rec.get('category')}" == prop))
        elif t:
            plain.append((t, None))
    for q, _k, rec in dismissal_records():
        if q != "miscategorized" or not _is_person(rec.get("by")) or rec.get("via"):
            continue
        t = _ts(rec.get("at"))
        if t and _seen_proposal(rec):
            props.append((t, False))
        elif t:
            plain.append((t, None))
    # PACE, walked RECORD by record as agree_rate walks it, and across every
    # queue: `at` has one-second grain, and measuring each ruling against the
    # last earlier SECOND credited a burst in one second as considered, the
    # defect agree_rate's own comment describes (review, 2026-10-24). The
    # proposal rulings are a subset of the stamps, so they are walked as
    # their own records among the rest.
    others = [(t, None) for t, q in stamps if q != "miscategorized"]
    # a wrong-bucket BATCH is a ruling too, though no record of it is walked
    # above (its records say `via`): the next placement is paced against it
    import desk
    others += [(_ts(b.get("at")), None) for b in desk.batch_rulings()
               if b.get("queue") == "miscategorized" and _ts(b.get("at"))]
    walk = sorted(others + plain + [(t, i) for i, (t, _ok) in enumerate(props)],
                  key=lambda x: x[0])
    paced_at: dict = {}
    prev = None
    for t, i in walk:
        if i is not None:
            paced_at[i] = prev is None or (t - prev).total_seconds() >= READ_SECONDS
        prev = t
    ruled = agreed = paced = 0
    for i, (t, ok) in enumerate(props):
        if t < t0:
            continue
        ruled += 1
        agreed += ok
        paced += paced_at.get(i, False)
    import journal
    undone = len({r.get("undo_batch") or r.get("id") for r in journal._entries()
                  if r.get("action") == "undo" and (_ts(r.get("at")) or t0) >= t0
                  and _is_person(r.get("by"))})
    h = _health(companies, board, sector)
    return {"since": since, "ruled": len(mine), "by_queue": by_queue,
            "proposed": {"ruled": ruled, "agreed": agreed, "considered": paced},
            "undone": undone, "health": {"score": h["score"], "exact": h["exact"]}}


def act_check_code(body: dict) -> dict:
    """Writes nothing. It is a CODED action, so reaching it at all says the
    code on this page is this run's: the shift asks before dealing a hand
    rather than letting the first ruling bounce."""
    return {"ok": True, "message": "ruling code accepted for this run"}


def act_undo(body: dict) -> dict:
    """Undo one ruling: the journal entries its write made (do_POST hands them
    back as `journal`), newest first, ALL or nothing. Each is planned against
    the files as they are now and the whole undo is refused when any record
    has moved on since (journal.plan_undo), before anything is written - an
    undo must never revert newer work. Only a person's own entries, never an
    undo of an undo; scripts/admin_undo.py stays the tool for anything else.
    Written through save_companies / save_decisions, journalled as `undo`
    with undo_of, which reversals() and the receipt already read."""
    import journal
    ids = body.get("entries")

    def named(i):
        return (isinstance(i, str) and i) or (
            isinstance(i, dict) and isinstance(i.get("id"), str) and i["id"]
            and isinstance(i.get("at"), str))
    if (not isinstance(ids, list) or not ids or len(ids) > 10
            or not all(named(i) for i in ids)):
        return {"error": "an undo needs the journal ids its ruling made, at most ten"}
    rows = journal._entries()
    pos = {journal.entry_key(r): i for i, r in enumerate(rows)}
    entries, keys = [], set()
    for item in ids:
        # AN ENTRY NAMED WHOLE (the ledger sends its id and at), or by its id
        # alone - which may name two entries once the desk's and main's
        # same-day ids meet in one journal: then nothing is undone, and each
        # is named (2026-11-25 fifth review: the later was taken, main's
        # ruling reversed, and the reply said the desk's was undone)
        eid, at = (item, None) if isinstance(item, str) else (item["id"], item["at"])
        try:
            e = journal.find(eid, at, rows)
        except journal.AmbiguousId as amb:
            return {"error": f"{eid} names {len(amb.entries)} journal entries ("
                             + "; ".join(journal.describe_entry(x) for x in amb.entries)
                             + f"): the desk and main each gave it out. Nothing was undone. "
                               f"Take back the one you mean from the ledger, where each is "
                               f"a row of its own, or with scripts/admin_undo.py --undo {eid} "
                               f"--at <its at>.",
                    "ambiguous": [journal.entry_key(x) for x in amb.entries]}
        if not e:
            return {"error": f"no journal entry {eid}{' at ' + at if at else ''}; "
                             f"nothing was undone"}
        if journal.entry_key(e) in keys:
            continue
        keys.add(journal.entry_key(e))
        if e.get("action") in ("undo", "reopen") or e.get("undo_of"):
            return {"error": f"{eid} is itself an undo; nothing was undone"}
        if journal.undone(e, rows):
            return {"error": f"{eid} was already undone; nothing was undone"}
        if not _is_person(e.get("by")):
            return {"error": f"{eid} was written by {e.get('by')}, not at this desk. "
                             f"Undo it with scripts/admin_undo.py; nothing was undone"}
        entries.append(e)
    entries.sort(key=lambda e: pos[journal.entry_key(e)], reverse=True)
    state, plans = {}, []
    for e in entries:
        f = e.get("file") or ""
        if f not in state:
            p = DATA / f
            if not f or not p.exists():
                return {"error": f"{f or 'its file'} is not on disk; nothing was undone"}
            state[f] = json.loads(p.read_text())
        restored, conflicts = journal.plan_undo(e, state[f])
        # a move made before a rename comes back under the groups' names now
        group_names.undo_restores(e, restored, group_names.renamed_of(
            read("schema.json", {})))
        if conflicts:
            return {"error": f"{len(conflicts)} record(s) in {f} changed after {e['id']} "
                             f"({', '.join(conflicts[:4])}); undoing it would revert newer "
                             f"work, so nothing was undone"}
        payload = journal.as_payload(state[f], restored, f)
        if f == "companies.json":
            bad = validate(payload)
            if bad:
                return {"error": f"the restored companies.json would be invalid ({bad}); "
                                 f"nothing was undone"}
        state[f] = payload
        plans.append((e, f, payload))
    done = []
    for e, f, payload in plans:
        # one ruling can be several entries (a placement and its ruling
        # record); undo_batch keeps them one undo when a shift counts undos
        mark = {"undo_of": e["id"], "undo_of_at": e.get("at"), "undo_batch": plans[0][0]["id"]}
        if f == "companies.json":
            read_companies()                 # the before-state save_companies journals
            bad = save_companies(payload, "undo", why=f"undid {e['id']}", by="owner",
                                 force=True, extra=mark)
        else:
            bad = save_decisions(f, payload, "undo", why=f"undid {e['id']}", by="owner",
                                 force=True, extra=mark)
        if bad:
            return {"error": f"undid {', '.join(done) or 'nothing'}, then {e['id']} was "
                             f"refused: {bad}"}
        done.append(e["id"])
    return {"ok": True, "message": f"undid {len(done)} journal entr"
                                   f"{'y' if len(done) == 1 else 'ies'} ({', '.join(done)})",
            "undone": done}


def act_shift_log(body: dict) -> dict:
    """End a shift: what it did, counted by the server, appended to
    data/admin_shifts.jsonl - gitignored and appended like claude_inbox.jsonl,
    because it is this desk's own record of its sittings, not a ruling and
    not something the public repo should carry."""
    started, minutes = body.get("started_at"), body.get("minutes")
    if not isinstance(started, str) or minutes not in SHIFT_MINUTES:
        return {"error": "a shift log needs the time it started and its length"}
    sector = body.get("sector") or ""
    if not isinstance(sector, str):
        return {"error": "the department must be a name"}
    companies, board = read_companies(), read("board.json", {})
    s = shift_summary(started, companies, board, sector)
    if s.get("error"):
        return s
    start_h = body.get("health_start")
    rec = {"started_at": started, "ended_at": now(), "minutes": minutes,
           "sector": sector or None,
           "dealt": body.get("dealt") if isinstance(body.get("dealt"), int) else None,
           "skipped": body.get("skipped") if isinstance(body.get("skipped"), int) else None,
           "ruled": s["ruled"], "by_queue": s["by_queue"], "proposed": s["proposed"],
           "undone": s["undone"],
           "health_start": start_h if isinstance(start_h, (int, float)) else None,
           "health_end": s["health"]["exact"]}
    rec["moved"] = (round(rec["health_end"] - rec["health_start"], 2)
                    if rec["health_start"] is not None and rec["health_end"] is not None else None)
    with open(DATA / SHIFT_LOG, "a") as fh:
        fh.write(json.dumps(rec) + "\n")
    return {"ok": True, "message": f"shift logged: {s['ruled']} ruling(s)", "shift": rec}


def shifts(limit: int = 6) -> list:
    """The last shifts, newest first."""
    p = DATA / SHIFT_LOG
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out[::-1][:limit]


def act_desk_ask(body: dict) -> dict:
    """Ask the desk: read a typed decision and say where it leads. Writes
    nothing, so it needs no code (OPEN_ACTIONS)."""
    import desk
    return desk.ask(body.get("text") or "")


def _desk(name):
    """The five front doors' writes live in scripts/desk.py; imported on the
    call so a desk.py edit shows the stale banner like any other script."""
    def run(body):
        import desk
        return getattr(desk, name)(body)
    return run


ACTIONS = {"merge": act_merge, "patch": act_patch, "move": act_move,
           "logo-accept": act_logo_accept, "logo-refuse": act_logo_refuse,
           "batch-mark": _desk("act_batch_mark"), "batch-rule": _desk("act_batch_rule"),
           "batch-undo": _desk("act_batch_undo"), "desk-answer": _desk("act_desk_answer"),
           "desk-ask": act_desk_ask,
           "verify-website": act_verify_website, "verify-board": act_verify_board,
           "set-board": act_set_board, "set-family": act_set_family,
           "capture": act_capture, "search-companies": act_search_companies,
           "worklist": act_worklist, "task-note": act_task_note,
           "identify": act_identify,
           "check-code": act_check_code, "undo": act_undo, "shift-log": act_shift_log,
           "scope": act_scope, "scope-all": act_scope_all,
           "vendor-scope": act_vendor_scope,
           "vendor-scope-all": act_vendor_scope_all,
           "also": act_also, "also-remove": act_also_remove,
           "also-promote": act_also_promote, "retry-board": act_retry_board, "save-website": act_save_website, "posts-at": act_posts_at, "suggest": act_suggest, "board-proposal": act_board_proposal, "acquisition-ruling": act_acquisition_ruling, "conference-date": act_conference_date, "set-founded": act_set_founded, "identity-ruling": act_identity_ruling, "place": act_place,
           "submit": act_submit, "resolve-submission": act_resolve_submission,
           "inspect-submission": act_inspect_submission,
           "confirm-founded": act_confirm_founded,
           "proposal-ruling": act_proposal_ruling,
           "profile-cut": act_profile_cut,
           "dismiss": act_dismiss, "ask": act_ask,
           "page-review": act_page_review,
           "user-grant": act_user_grant, "user-revoke": act_user_revoke,
           "supplier-site": act_supplier_site}


def _page_belt_action(name: str):
    """The page belt's edits live in page_belt.py; each is a coded action here
    like every other ruling (never in OPEN_ACTIONS). Imported on first use so
    the admin starts as fast as it did."""
    def run(body: dict) -> dict:
        import page_belt
        return page_belt.ACTIONS[name](body)
    run.__name__ = "page_belt_" + name.replace("-", "_")
    return run


for _name in ("page-title", "page-website", "page-board", "page-scrub",
              "page-description", "page-writeup", "page-competitors",
              "page-news-check", "page-supplier", "page-buyer",
              "page-founded", "page-ownership", "page-explain",
              "page-submit"):
    ACTIONS[_name] = _page_belt_action(_name)


# --- who may write a ruling ----------------------------------------------
#
# THE HOLE THIS CLOSES. On 2026-08-24 an agent made 86 real rulings against
# the owner's running admin. It could not edit a file in the repository, and
# it did not need to: it asked /api/token for a token, attached it, and
# posted. The token was never the wrong idea - it is what keeps a website the
# owner happens to be visiting from driving this server, and it still does -
# but it was doing a second job it cannot do. ANYTHING A LOCAL CALLER CAN ASK
# FOR IS A THING A LOCAL CALLER CAN HAVE. Reading /api/token gets you one;
# so does curling / and grepping the shim out of the page.
#
# So the two jobs are split. The TOKEN says "you are not a web page" and is
# handed out on request, because the capture extension genuinely needs it.
# The CODE says "you are the person sitting at the terminal that started
# this", and the only way to learn it is to look at that terminal: it is
# minted per process, printed once on stdout, and served by no route, in no
# header, and in no page. A caller that can only speak HTTP cannot obtain it,
# which is the whole property being bought.
#
# The owner pays nothing for it in the normal case. main() prints the admin's
# URL with the code already in the fragment, the fragment never travels to
# the server, and the page keeps it. Opening a bookmark instead costs one
# paste. See the report: this is a speed bump for an agent on this machine,
# not a security boundary against one - anything with a shell can read a
# browser profile if it tries hard enough. It stops the accident that
# actually happened.
CODE_HEADER = "X-Admin-Code"

# Actions the code does NOT gate, and why each one is here.
#
# The capture extension is not same-origin, cannot be handed the page's
# fragment, and the owner uses it constantly - so the two calls it makes stay
# open. Both land in reviewed surfaces rather than in companies.json:
# `capture` writes data/manual.json and `submit` writes data/submissions.json,
# which the admin's own docs already call "a claim, not a fact". The other
# three write nothing at all; they fetch a URL and report what they saw.
# READ-ONLY OR STAGING, NEVER THE MAP. That is the line these six - now
# eight - have in common, and it is not "no writes": capture writes
# manual.json and submit writes submissions.json. What none of them touches is
# companies.json, which stays behind the console code.
#   worklist   reads four queues and writes nothing at all
#   task-note  appends to task_notes.json, which apply_task_notes.py then
#              applies in Python behind validate() - the same division of
#              labour the web admin already uses for rulings
# selftest::check_open_actions_never_write_the_map asserts this.
# Coded or not, these write nothing: a card's Check or Read the page sends
# them, and the shift must not hold Skip and Undo back for a remote read as
# though a ruling were on its way (review, 2026-10-24). Sent with the queue
# counts so the page has one list.
READ_ONLY_POSTS = ("search-companies", "inspect-submission", "verify-website",
                   "verify-board", "worklist", "desk-ask")

OPEN_ACTIONS = {"capture", "search-companies", "submit",
                "inspect-submission", "verify-website", "verify-board",
                "worklist", "task-note", "identify", "desk-ask"}


def _mint_code() -> str:
    """Six characters a person can read off a terminal and retype.

    No 0/O/1/I/L: this gets copied by eye at 1am, and a code that is
    ambiguous to read is a code somebody disables.
    """
    return "".join(secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789")
                   for _ in range(6))


CONSOLE_CODE = _mint_code()


# ---------------------------------------------------------------- server

CAPTURE_PAGE = """<!doctype html><meta charset=utf-8>
<title>SLED JOBS — page capture</title>
<style>
 :root{--bg:#fbfaf8;--panel:#fff;--line:#e5e1db;--ink:#1a1815;--dim:#6a655d;
       --faint:#969086;--accent:#2f6f4f;--chip:#f1eeea}
 @media (prefers-color-scheme:dark){:root{--bg:#121110;--panel:#1a1918;--line:#2f2c28;
   --ink:#eae6e0;--dim:#a09a90;--faint:#726c63;--accent:#6fb98a;--chip:#232120}}
 body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 ui-sans-serif,
      -apple-system,"Segoe UI",Roboto,sans-serif}
 main{max-width:720px;margin:0 auto;padding:34px 22px 70px}
 h1{font-size:21px;margin:0 0 4px;letter-spacing:-.015em}
 h2{font-size:14px;margin:30px 0 8px}
 p{color:var(--dim);font-size:14px}
 .drag{display:inline-block;background:var(--accent);color:#fff;font-weight:600;
   padding:11px 22px;border-radius:9px;text-decoration:none;font-size:14.5px;
   cursor:grab;margin:6px 0}
 ol{color:var(--dim);font-size:14px;padding-left:20px}
 li{margin:7px 0}
 code{background:var(--chip);padding:1px 6px;border-radius:5px;font-size:13px}
 .note{background:var(--panel);border:1px solid var(--line);border-left:3px solid var(--accent);
   border-radius:8px;padding:13px 16px;font-size:13.5px;color:var(--dim);margin:18px 0}
 a{color:var(--accent)}
</style>
<main>
<h1>Page capture</h1>
<p>For the boards the fetcher cannot read. Your browser runs the widgets,
iframes and sessions ours does not, so if you can see the jobs, this can take
them. Two ways in: the extension, which sends straight here, and the
bookmarklet, which goes by the clipboard.</p>
<div class="note">
<b>Not a site that refused the crawler.</b> A site that answered the crawler
with a 401, 403 or 429, a challenge or robots.txt is not captured by hand
either: a refused site is left alone, and your browser is not a way round it.
The admin refuses such a capture and writes nothing &mdash; a page, or a job
link, on a host the board's records hold refused, on Workday while the Mac's
read is paused, on Rippling or on Gusto (owner, 2026-12-25: &ldquo;comply with
cloudflare&rdquo;).
</div>

<h2>The extension &mdash; one click, no copying</h2>
<ol>
 <li>Open <code>chrome://extensions</code> and turn on
     <b>Developer mode</b>, top right.</li>
 <li>Click <b>Load unpacked</b> and choose the
     <code>extension/</code> folder in this repository.</li>
 <li><b>SLED JOBS Capture</b> appears in the toolbar. Pin it &mdash; the
     puzzle-piece menu, then the pin beside its name.</li>
 <li>On any careers page, click it. A panel lists the jobs, you pick the
     company, and it lands in <code>data/manual.json</code>.</li>
</ol>
<div class="note">
<b>It keeps your work when this admin is off.</b> A capture made while
<code>admin.py</code> is not running is held in the extension and sent the
moment it can reach here again &mdash; so you can work a list on a train and
start the admin afterwards. The panel tells you how many are waiting.
</div>

<h2>The bookmarklet &mdash; nothing to install</h2>
<p>Drag this to your bookmarks bar:</p>
<a class="drag" href="__LOADER__">SLED JOBS capture</a>
<p style="font-size:13px">If your bookmarks bar is hidden, press
<code>&#8984;&#8679;B</code> first. Right-clicking the button and copying the
link also works &mdash; make a bookmark by hand and paste it as the URL.</p>
<ol>
 <li>Open a careers page in your normal browser.</li>
 <li>Click <b>SLED JOBS capture</b>. A panel lists every job link it can see.</li>
 <li>Uncheck anything that is not a posting, then <b>Copy for admin</b>.</li>
 <li>Paste it into the <a href="/#capture">Capture tab</a> here and pick the
     company.</li>
</ol>
<p style="font-size:13px">The clipboard is the handoff because a bookmarklet
runs as the page, and in Chrome a page served over https cannot reach
<code>127.0.0.1</code>. That is a Chrome behaviour rather than a fact about
browsers &mdash; Firefox and Safari have not implemented it &mdash; but Chrome
is where this runs, and the clipboard needs no permission anywhere.</p>

<h2>What to point it at</h2>
<p>The <a href="/#boards">No board found</a> queue is the worklist. Those are
companies whose site was read and showed no board a fetcher can use, most of
which hire somewhere a fetcher will never read. A site that refused the
crawler is not on it, and Blocked boards is not a list to capture from. It is
sorted for this, not alphabetically, and the green chips are the conference
floors each company exhibits on &mdash; the fastest way to work it is by
floor, standing on it.</p>

<div class="note">
Captured postings are never deleted by an automated run. Absence from a refresh
means the fetcher still cannot see that company, not that the role closed, so
only <code>python scripts/manual.py none</code> closes one.
</div>

<h2>What neither of them does</h2>
<p>Both read the page you have open, once, when you click. Neither scrolls,
paginates, follows links, logs in, or runs on its own &mdash; which is the line
between reading a page you opened and harvesting a site. The extension holds
that line by construction: <code>activeTab</code> means it can read nothing at
all until you click, and then only that one tab.</p>

<h2>When it finds nothing</h2>
<p>Usually the board is inside an iframe. Right-click it &rarr; <i>This Frame</i>
&rarr; <i>Show Only This Frame</i>, then click again.</p>

<p style="margin-top:34px;font-size:13px;color:var(--faint)">
The bookmarklet carries all of <code>scripts/capture.js</code> (__LINES__ lines,
__SIZE__) in its own URL, because a page on https cannot load anything from a
loopback server in Chrome. Editing the script means dragging the button again;
the extension just needs reloading on <code>chrome://extensions</code>.
&nbsp;·&nbsp; <a href="/">back to admin</a></p>
</main>"""


# Minted per process and never written down. Any /api/ call has to echo it in
# a header, and a custom header is precisely what a cross-origin caller cannot
# attach without a preflight - which nothing here answers.
#
# That header is the whole fix for the finding that any website the owner
# visited could rewrite companies.json. CORS was never the protection people
# assume: a POST with Content-Type text/plain is a SIMPLE request, so the
# browser sends it with no preflight at all and the write lands whether or not
# the reply can be read. Blocking preflights would have changed nothing. A
# secret the attacker cannot guess does.
TOKEN = secrets.token_urlsafe(32)
TOKEN_HEADER = "X-Admin-Token"

def _head_commit() -> str:
    """The commit the working tree is on, read from disk each time it is asked.

    A STALE ADMIN CANNOT NOTICE ITSELF any other way. admin.py loads its
    queues, actions and validation once; admin.html is re-read per request,
    so page changes appear on reload and PYTHON changes do not. Three times
    in one day a fix landed and the owner met the old behaviour anyway - the
    warm-leads queue kept re-asking about a company he had already answered,
    because the process predated the fix by two hours and nothing said so.

    Reading .git directly rather than shelling out to git: this runs on every
    meta request, and a subprocess per poll is a cost for no reason.
    """
    try:
        head = (ROOT / ".git" / "HEAD").read_text().strip()
        if head.startswith("ref: "):
            ref = (ROOT / ".git" / head[5:]).read_text().strip()
            return ref[:12]
        return head[:12]
    except OSError:
        return ""


# Stamped once, at import. The whole point is that it CANNOT move while the
# process runs, so a difference from _head_commit() is proof the code on disk
# has changed underneath it.
START_COMMIT = _head_commit()


def _code_fingerprint() -> str:
    """The Python this process imported, as it is on disk now.

    THE BANNER USED TO KEY ON THE COMMIT, and a commit moves for reasons that
    change no code at all: the nightly data refresh, a publish of the owner's
    own rulings. Every one raised "this admin is running code from an earlier
    commit - stop it and start it again" over an admin whose code was
    identical (2026-09-28). admin.html is re-read on every request, so only
    the Python can go stale; this fingerprints scripts/*.py by size and mtime,
    which a data-only commit never touches.
    """
    import hashlib
    h = hashlib.sha1()
    for f in sorted((ROOT / "scripts").glob("*.py")):
        try:
            st = f.stat()
        except OSError:
            continue
        h.update(f"{f.name}:{st.st_size}:{st.st_mtime_ns};".encode())
    return h.hexdigest()[:12]


START_CODE = _code_fingerprint()

ADMIN_HTML = ROOT / "admin.html"
CAPTURE_JS = pathlib.Path(__file__).resolve().parent / "capture.js"

# Attached to admin.html on the way out rather than written into it, so the
# token lives for one process and never sits in a file - and so the page needs
# no change to cooperate.
TOKEN_SHIM = """<script>
/* Added by scripts/admin.py while serving this page. Every /api/ call needs a
   header a cross-origin caller cannot attach; this attaches it, so the page's
   own fetch() calls stay exactly as they were.

   It also carries the CONSOLE CODE, and the difference between the two is the
   point. The token is in this script because the server put it here, so
   anything that can fetch this page can read it. The code is NOT here and the
   server never sends it anywhere: it arrives in the URL fragment the admin
   printed on its own console, and a fragment is the one part of a URL a
   browser does not transmit. window.gtdCode is where the page reads and
   writes it; nothing else in this file knows it exists. */
(function () {
  var T = "__TOKEN__", H = "__HEADER__", CH = "__CODEHEADER__";
  var KEY = "gtd-admin-code", F = window.fetch;

  /* Out of the fragment on arrival, then out of the address bar - so it does
     not sit in a screenshot, a shared link or the browser's history.

     Also on hashchange, because pasting the printed URL into a tab ALREADY on
     this origin changes only the fragment, and a same-document navigation
     does not re-run this script. Without the listener that paste looks like
     it did nothing, which is the worst kind of nothing. */
  function pocket() {
    var m = /(?:^|[#&])k=([A-Za-z0-9]{4,16})\\b/.exec(location.hash || "");
    if (!m) return false;
    try { localStorage.setItem(KEY, m[1].toUpperCase()); } catch (e) {}
    history.replaceState(null, "", location.pathname + location.search);
    return true;
  }
  pocket();
  window.addEventListener("hashchange", function () {
    if (pocket()) {
      var bar = document.getElementById("codebar");
      if (bar) bar.remove();
    }
  });
  window.gtdCode = {
    get: function () {
      try { return localStorage.getItem(KEY) || ""; } catch (e) { return ""; }
    },
    set: function (v) {
      try { localStorage.setItem(KEY, (v || "").trim().toUpperCase()); }
      catch (e) {}
    }
  };

  window.fetch = function (input, init) {
    var u = typeof input === "string" ? input : (input && input.url) || "";
    var mine = false;
    try {
      var p = new URL(u, location.href);
      mine = p.origin === location.origin && p.pathname.indexOf("/api/") === 0;
    } catch (e) {}
    if (mine) {
      init = Object.assign({}, init || {});
      init.headers = new Headers(
        init.headers ||
        (typeof input === "object" && input && input.headers) || {});
      init.headers.set(H, T);
      var c = window.gtdCode.get();
      if (c) init.headers.set(CH, c);
    }
    return F.call(window, input, init);
  };
})();
</script>"""


class Handler(http.server.BaseHTTPRequestHandler):
    """Loopback, and now also same-origin only.

    Not SimpleHTTPRequestHandler any more. That served the whole repository
    root, so /.git/config, /scripts/admin.py and /data/companies.json all
    answered 200 to anything that asked. ../ traversal was blocked correctly
    the whole time - the directory itself was the exposure - and the fix is to
    stop having a directory. SEVEN routes are served (six static ones and
    /preview/c/*.html, the one route that may be framed, by the approval
    screen on this same origin) and everything else is 404
    by construction rather than by check:

        /                    the admin page
        /admin.html          the same page by its own name
        /capture             the bookmarklet install page
        /capture.js          the bookmarklet itself
        /assets/logos/*      company logos
        /assets/mascot/*     the mascot

    This said "three" while serving six, which is the drift selftest exists to
    break, so check_admin_http now asserts the list against a real server:
    /data/companies.json, /.git/config, /scripts/admin.py, /CLAUDE.md and
    /data/admin_journal.jsonl must all 404, / and /admin.html must 200.
    """

    def log_message(self, fmt, *args):        # keep the console readable
        if "/api/" in (self.path or ""):
            sys.stderr.write(f"  {self.command} {self.path}\n")

    # ------------------------------------------------------------ guards

    def _local_host(self) -> bool:
        """Is this request addressed to us by name, or only routed to us.

        A browser fills Host in from the address bar, so this is the one thing
        that still disagrees with a DNS rebinding attack: evil.example can
        resolve to 127.0.0.1, at which point every same-origin protection sides
        with the attacker, but the Host header still reads evil.example.
        """
        try:
            parts = urllib.parse.urlsplit("//" + (self.headers.get("Host") or ""))
            host, port = parts.hostname, parts.port
        except ValueError:
            return False
        if host not in ("127.0.0.1", "localhost", "::1"):
            return False
        return port in (None, self.server.server_address[1])

    def _authed(self) -> bool:
        # Compared as bytes, because http.server decodes header values as
        # latin-1: one byte over 0x7f arrives here as a non-ASCII character,
        # and secrets.compare_digest raises TypeError on a str like that. It
        # did - `X-Admin-Token: café` reached the except-nothing handler, the
        # connection was dropped mid-request and the caller got no reply at
        # all, which reads as "the admin is down" rather than "wrong token".
        # Bytes compare fine and keep the same constant-time property.
        got = (self.headers.get(TOKEN_HEADER) or "").encode("latin-1", "replace")
        return secrets.compare_digest(got, TOKEN.encode("ascii"))

    def _coded(self) -> bool:
        """Does this caller know what is printed on the admin's own console.

        Same bytes comparison as _authed and for the same reason: a header
        value with a byte over 0x7f arrives as a non-ASCII str and
        compare_digest raises TypeError on one, which drops the connection
        and reads as "the admin is down" rather than "wrong code".
        """
        got = (self.headers.get(CODE_HEADER) or "").strip().upper()
        return secrets.compare_digest(got.encode("latin-1", "replace"),
                                      CONSOLE_CODE.encode("ascii"))

    def _web_origin(self) -> bool:
        """Is this request coming from a page on some website.

        A browser attaches Origin itself and a page cannot forge or drop it,
        so this is the one thing that separates "an ordinary web page is
        asking" from "a tool, or an extension, is asking". Only http(s) counts
        as a web origin: chrome-extension:// is the capture extension, and no
        Origin at all is a plain client or a top-level navigation. Neither of
        those two can be a page reading a reply it should not have.
        """
        origin = (self.headers.get("Origin") or "").strip().lower()
        # "null" IS A WEB ORIGIN: a sandboxed iframe or a data: document on any
        # site sends it. It was neither http nor https, so it got the token.
        return origin == "null" or origin.startswith("http://") or origin.startswith("https://")

    # ------------------------------------------------------------ writing

    # A page the owner is visiting cannot attach the token header, so its own
    # requests bounce off _authed - but it can put the admin in an iframe,
    # where the framed document is on the admin's own origin, carries the
    # token shim itself, and every button works. Then it only has to be made
    # to look like something else and clicked once. A custom header is no
    # defence against a click on our own UI; refusing to be framed is.
    def _send(self, body: bytes, ctype: str, code: int = 200,
              framed: bool = False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        # nothing here is cacheable and nothing here should ever be sniffed
        # into a script tag by another page
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        # both, on purpose: frame-ancestors is the rule browsers still honour,
        # X-Frame-Options is what an older one reads. Nothing here is ever
        # meant to be embedded, so the answer is none rather than sameorigin.
        #
        # ONE EXCEPTION, AND IT IS NARROW. The approval screen frames a built
        # company page so the owner can see what a stranger sees while ruling
        # on it. `frame-ancestors 'none'` blocks that even same-origin, so
        # that ONE route answers 'self' - which still refuses every other
        # origin, and is the whole reason this is a parameter rather than a
        # relaxation of the default.
        #
        # AND IT DOES NOT ALSO SEND A CSP `sandbox` DIRECTIVE, which the first
        # version did. That directive gives the document an OPAQUE origin, and
        # `frame-ancestors 'self'` is then evaluated against an origin that is
        # no longer the admin's - so the page refused its own parent and the
        # iframe came back ERR_BLOCKED_BY_CLIENT, blank, with nothing in the
        # console to say why. The containment lives on the iframe's own
        # `sandbox=""` attribute instead: same no-allowances sandbox, set by
        # the document doing the framing, with no effect on origin.
        if framed:
            self.send_header("Content-Security-Policy", "frame-ancestors 'self'")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
        elif ctype == "image/svg+xml":
            # AN SVG IS A DOCUMENT, and a logo is fetched off somebody else's
            # site. Opened in its own tab on this origin it would run as the
            # admin; the public site serves these sandboxed, and so does this
            # (review, 2026-11-01). No script, nothing fetched, never framed.
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; img-src data:; style-src 'unsafe-inline'; "
                             "sandbox; frame-ancestors 'none'")
            self.send_header("X-Frame-Options", "DENY")
        else:
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
            self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload, code=200):
        self._send(json.dumps(payload).encode(), "application/json", code)

    # -------------------------------------------------------------- GET

    def do_GET(self):
        if not self._local_host():
            return self._json({"error": "not served on that host"}, 421)
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/api/"):
            if path == "/api/token":
                # The one route that hands the token out, and it needs no
                # token itself - it is where the capture extension gets one,
                # since an extension is not same-origin and cannot be handed
                # the shim the admin page gets.
                #
                # Two things keep that from being the hole the token closed.
                # First, a page on any other origin can SEND this request but
                # can read nothing back: no response here carries a CORS
                # header, so the reply is opaque to it, and the JSON content
                # type plus nosniff stops it being pulled in as a script
                # instead. Second, and stricter, a web page's fetch always
                # carries its own Origin and cannot drop it, so a page does not
                # even receive the bytes - only a caller with no web origin at
                # all does, which is the extension, curl, and nothing a website
                # can arrange.
                if self._web_origin():
                    return self._json(
                        {"error": "the token is not handed to a web page"}, 403)
                return self._json({"token": TOKEN, "header": TOKEN_HEADER})
            if not self._authed():
                return self._json({"error": "missing or wrong admin token"}, 403)
            return self._api_get(path)
        if path in ("/", "/admin.html"):
            return self._admin_page()
        if path == "/capture":
            return self._capture_page()
        if path == "/capture.js":
            return self._send(CAPTURE_JS.read_bytes(), "application/javascript")
        if path.startswith("/assets/logos/"):
            return self._logo(path[len("/assets/logos/"):])
        if path.startswith("/assets/mascot/"):
            return self._mascot(path[len("/assets/mascot/"):])
        if path.startswith("/preview/c/"):
            return self._company_page(path[len("/preview/c/"):])
        return self._json({"error": "not found"}, 404)

    # Logos are the one static directory the admin serves. Serving ROOT is what
    # handed out /.git/config and /data/companies.json, so this resolves the
    # file and asserts the logo directory is genuinely its parent rather than
    # trusting the string - "..%2f" and a symlink both die on the resolve.
    LOGO_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp",
                  ".ico": "image/x-icon", ".svg": "image/svg+xml", ".gif": "image/gif"}

    def _mascot(self, name: str):
        """The penguin. Same resolve-and-contain check as the logos."""
        root = (ROOT / "assets" / "mascot").resolve()
        try:
            f = (root / name).resolve()
        except (OSError, ValueError):
            return self._json({"error": "not found"}, 404)
        if root not in f.parents or not f.is_file():
            return self._json({"error": "not found"}, 404)
        kind = {".svg": "image/svg+xml", ".png": "image/png"}.get(f.suffix.lower())
        if not kind:
            return self._json({"error": "not found"}, 404)
        return self._send(f.read_bytes(), kind)

    def _company_page(self, name: str):
        """A built company page, for the approval screen's iframe only.

        WHAT A STRANGER SEES, which is the point: this is the artifact
        build_site wrote, not a second renderer that can drift from it. So it
        is also STALE BY CONSTRUCTION - it shows the last build, not the edit
        made ten seconds ago. The screen says so and prints the build time
        rather than letting a stale page read as a live one.

        Same resolve-and-contain check as _logo, and .html only: serving ROOT
        is what once handed out /.git/config, and the fix there was to prove
        the parent rather than trust the string.
        """
        root = (ROOT / "public" / "c").resolve()
        try:
            f = (root / name).resolve()
        except (OSError, ValueError):
            return self._json({"error": "not found"}, 404)
        if root not in f.parents or f.suffix.lower() != ".html":
            return self._json({"error": "not found"}, 404)
        if f.is_file():
            return self._send(f.read_bytes(), "text/html; charset=utf-8",
                              framed=True)
        # NOT BUILT IS NOT NOTHING TO WORK ON. build_site writes a page only
        # for a company with open roles, a write-up or a shortlist - 68 of the
        # 142 in Parks & Rec have none of those, which is precisely the gaps
        # the sweep is for. So the page a person needs in order to DO that
        # work is the one page that does not exist.
        #
        # Rendered here from the same company_page_html the build uses, so
        # there is no second renderer to drift, and NOT written to disk:
        # publishing 68 thin pages to make the admin convenient is the
        # argument has_static_page's own docstring already rejects. The
        # screen labels it unpublished and says what it is waiting for.
        return self._preview_unbuilt(f.stem)

    def _preview_unbuilt(self, cid: str):
        """How the page WOULD look, for a company that has not earned one."""
        try:
            import build_site as bs
            board = read("board.json", {})
            orgs = board.get("organizations", [])
            o = next((x for x in orgs if x.get("id") == cid), None)
            if not o:
                return self._json({"error": "not found"}, 404)
            brand = read("brand.json", {})
            mine = [x for x in board.get("postings", [])
                    if x.get("company_id") == cid]
            by_id = {x["id"]: x for x in orgs if x.get("id")}
            by_name = {str(x["name"]).strip().lower(): x
                       for x in orgs if x.get("name")}
            in_cat = sum(1 for x in orgs
                         if (x.get("sector"), x.get("category"))
                         == (o.get("sector"), o.get("category")))
            html_ = bs.company_page_html(o, mine, board, brand,
                                         by_id, by_name, in_cat)
        except Exception as exc:                            # noqa: BLE001
            return self._json(
                {"error": f"could not render: {type(exc).__name__}"}, 404)
        return self._send(html_.encode(), "text/html; charset=utf-8",
                          framed=True)

    def _logo(self, name: str):
        root = (ROOT / "assets" / "logos").resolve()
        try:
            f = (root / name).resolve()
        except (OSError, ValueError):
            return self._json({"error": "not found"}, 404)
        if root not in f.parents or not f.is_file():
            return self._json({"error": "not found"}, 404)
        kind = self.LOGO_TYPES.get(f.suffix.lower())
        if not kind:
            return self._json({"error": "not found"}, 404)
        return self._send(f.read_bytes(), kind)

    def _api_get(self, path: str):
        if path.startswith("/api/desk/"):
            # THE FIVE FRONT DOORS (owner, 2026-11-01): one core, scripts/desk.py,
            # read by every view, so a ruling in one is the same in all five.
            import desk
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            arg = lambda k: (qs.get(k) or [""])[0] or None
            what = path[len("/api/desk/"):]
            if what == "questions":
                return self._json(desk.questions())
            if what == "batches":
                return self._json(desk.batches(sector=arg("sector")))
            if what == "batch":
                out = desk.batch(arg("id") or "")
                return self._json(out, 404 if out.get("error") else 200)
            if what == "piles":
                q = arg("queue") or ""
                return self._json({"piles": desk.pile_counts(q, arg("sector")),
                                   "label": LABEL.get(q, q),
                                   "why": desk.NEVER.get(q) or desk.NEEDS_AGENT.get(q)})
            if what == "health":
                return self._json(desk.health())
            if what == "brief":
                return self._json(desk.brief())
            if what == "ledger":
                return self._json(desk.ledger(limit=int(arg("limit") or 60), who=arg("who")))
            return self._json({"error": "not found"}, 404)
        if path == "/api/triage":
            companies, board = read_companies(), read("board.json", {})
            # THE PAGE SAYS "every count below is <sector> only" and this
            # ignored ?sector=, so a sector view showed the whole board's
            # sorties under a caption promising otherwise.
            want = (urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query).get("sector") or [""])[0]
            if want:
                companies = [c for c in companies if c.get("sector") == want]
            t = triage(companies, board)
            t["sector"] = want or None
            t["health"] = board_health(companies, board)
            t["sessions"] = sessions()
            t["reversals"] = reversals()
            t["unlocks"] = unlocks(t["health"])
            t["agree"] = agree_rate()
            t["receipt"] = receipt()
            return self._json(t)
        if path == "/api/receipt":
            return self._json(receipt())
        if path == "/api/agree":
            # its own route, and cheap: the belt refetches this after every
            # ruling, and rebuilding the whole queue to move one number
            # would make the honest counterweight the slow part of the loop
            return self._json(agree_rate())
        if path in ("/api/health", "/api/shift", "/api/shift-card",
                    "/api/shift-progress", "/api/shifts"):
            # THE SHIFT's reads (option 5). Each reads the files fresh, so a
            # number on the shift is never older than the request for it.
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            arg = lambda k: (qs.get(k) or [""])[0]
            if path == "/api/shifts":
                return self._json({"shifts": shifts()})
            companies, board = read_companies(), read("board.json", {})
            sector = arg("sector")
            if path == "/api/health":
                return self._json(_health(companies, board, sector))
            if path == "/api/shift":
                try:
                    minutes = int(arg("minutes") or 20)
                except ValueError:
                    minutes = 20
                return self._json(shift_hand(companies, board, minutes, sector))
            if path == "/api/shift-card":
                out = shift_card(companies, board, arg("queue"), arg("key"), sector)
                return self._json(out, 400 if out.get("error") else 200)
            out = shift_summary(arg("since"), companies, board, sector)
            return self._json(out, 400 if out.get("error") else 200)
        if path == "/api/export.csv":
            # No gate. It used to open at a board-health threshold, and a
            # review took that threshold four different ways - the cheapest
            # being one bulk call that wrote 240 rulings in zero seconds. An
            # export of your own data was never a prize worth defending.
            companies, board = read_companies(), read("board.json", {})
            return self._send(board_csv(companies, board).encode(),
                              "text/csv; charset=utf-8")
        if path == "/api/coverage":
            companies, board = read_companies(), read("board.json", {})
            want = (urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query).get("sector") or [""])[0]
            return self._json(coverage_split(companies, board, want))
        if path == "/api/queues":
            companies, board = read_companies(), read("board.json", {})
            want = (urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query).get("sector") or [""])[0]
            counts = {}
            for k, f in QUEUES.items():
                rows, _did = in_sector(k, f(companies, board), want, companies)
                counts[k] = badge_count(k, rows)
            return self._json({"counts": counts,
                               "sectors": sorted({c.get("sector") for c in
                                                  (companies if isinstance(companies, list)
                                                   else companies.values())
                                                  if c.get("sector")}),
                               # which tabs the number above actually reflects
                               "filterable": sorted(FILTERABLE),
                               "read_only_posts": list(READ_ONLY_POSTS),
                               "sector": want,
                               "labels": LABEL,
                               # what this process was started from, and what
                               # is on disk now
                               "start_commit": START_COMMIT,
                               "head_commit": _head_commit(),
                               "code_changed": _code_fingerprint() != START_CODE,
                               # the desk publisher's last word (publish.py):
                               # the belt says when an edit goes live
                               "publish": publish_status(),
                               # which companies have a logo, and in what
                               # format. The page needs this to know whether to
                               # ask for an image at all - guessing the
                               # extension would mean 1,800 speculative 404s.
                               "logos": (read("board.json", {}) or {}).get("logos") or {},
                               "companies": len(companies),
                               "postings": len(board.get("postings", [])),
                               "generated": board.get("generated")})
        if path.startswith("/api/queue/"):
            name = path.rsplit("/", 1)[-1]
            if name not in QUEUES:
                return self._json({"error": "no such queue"}, 404)
            companies, board = read_companies(), read("board.json", {})
            want = (urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query).get("sector") or [""])[0]
            held_back, unread = None, ""
            if name in HELD_SPLIT:
                # (the queue and the rows it holds back for a refusal, from one read)
                items, held_back, unread = HELD_SPLIT[name](companies, board)
                held_back, _ = in_sector(name, held_back, want, companies)
            else:
                items = QUEUES[name](companies, board)
            items, did_filter = in_sector(name, items, want, companies)
            return self._json({
                # ROWS HELD BACK FOR A REFUSAL (2026-12-26, "comply with
                # cloudflare"): on no row and in no count of this reply, and
                # said in one line on the tab: how many, how many of them are
                # due, and whether it was the record of refused sites that
                # would not read
                # (`due` only where the badge counts rows due - the Scrub tab;
                # on the Founding year tab every row counts, and "(12 due)"
                # of 12 held rows would say nothing true, 2026-12-26)
                "held": (None if held_back is None else
                         {"n": len(held_back),
                          "due": badge_count(name, held_back) if name in HELD_DUE else None,
                          "unread": bool(unread)}),
                # a claim row's words come from KV, for this response only; an
                # extra group's roles on the placement card, for the rows sent
                "items": (_claim_words(items[:400]) if name == "proposals"
                          else placement_roles(items[:400], companies, board) if name == "placement"
                          else items[:400]),
                # WHETHER THE NUMBER ABOVE IS THE FILTERED ONE. A queue that
                # cannot resolve a company reports the whole thing and says so,
                # rather than answering a question it did not understand.
                "sector": want or None,
                "sector_applies": did_filter,
                # the page shows 400 at most, and must never round that up
                # into "this is the whole queue"
                "total": len(items),
                "state": queue_state(name, len(items)),
                "belt": name in BELT_QUEUES,
                # only where a machine actually proposed something. A queue
                # with no proposal reporting a 0% agree-rate would read as
                # the guesser being wrong when it never spoke.
                "agree": agree_rate() if name in PROPOSAL_QUEUES else None,
                # How much OTHER work this queue is holding up. 137 decisions
                # across eight queues sit on records that are one half of a
                # duplicate pair; if the pair merges, that research was spent
                # on a record that stops existing. Ordering is the cheapest
                # lever there is, and it is invisible unless somebody counts.
                "unblocks": _unblocks(name, companies, board),
            })
        if path in ("/api/pages", "/api/page-card", "/api/page-preview"):
            # THE PAGE BELT (owner's drawing, 2026-09-28). Read-only GETs; the
            # edits are coded ACTIONS. The preview is rendered server-side from
            # the record as it is now and handed over as a string for an
            # <iframe sandbox="" srcdoc>, exactly as the approval screen does
            # - never index.html framed on this origin, where the public page's
            # script could read the console code.
            import page_belt
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            companies, board = read_companies(), read("board.json", {})
            if path == "/api/pages":
                sec = (qs.get("sector") or [""])[0]
                if not sec:
                    return self._json({"error": "which sector?"}, 400)
                return self._json(page_belt.belt(
                    companies, board, sec, (qs.get("category") or [""])[0] or None))
            cid = (qs.get("id") or [""])[0]
            if not cid:
                return self._json({"error": "which company?"}, 400)
            if path == "/api/page-card":
                out = page_belt.card(companies, board, cid)
                return self._json(out, 404 if out.get("error") else 200)
            html_ = page_belt.preview_html(companies, board, cid)
            if html_ is None:
                return self._json({"error": "company not found"}, 404)
            return self._json({"html": html_, "crawled": board.get("generated")})
        if path == "/api/page":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            cid = (qs.get("id") or [""])[0]
            if not cid:
                return self._json({"error": "which company?"}, 400)
            detail = page_detail(read_companies(), read("board.json", {}), cid)
            # 404 for a company that is not there, like /api/queue/<name>. A
            # 200 carrying {"error": ...} read as success to anything keying
            # off status and drew an approval screen for nothing.
            return self._json(detail, 404 if isinstance(detail, dict) and detail.get("error") else 200)
        if path == "/api/sweep":
            # ONE CATEGORY AT A TIME, by the owner's choice: a sweep is a
            # reading job and 77 categories of rows at once is the queue
            # nobody clicks through. With no category it answers the
            # categories themselves, so the picker has something to draw.
            companies, board = read_companies(), read("board.json", {})
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            cat = (qs.get("category") or [""])[0]
            if not cat:
                jobs = {o.get("id"): o.get("open_roles", 0) or 0
                        for o in board.get("organizations", [])}
                import page_reviews
                seen = page_reviews.load()
                cats: dict = {}
                for c in companies:
                    k = (c.get("sector"), c.get("category"))
                    r = cats.setdefault(k, {"sector": k[0], "category": k[1],
                                            "companies": 0, "open_roles": 0,
                                            "signed_off": 0})
                    r["companies"] += 1
                    r["open_roles"] += jobs.get(c["id"], 0)
                    r["signed_off"] += c["id"] in seen
                return self._json({"categories": sorted(
                    cats.values(), key=lambda r: -r["open_roles"])})
            sec = (qs.get("sector") or [""])[0]
            rows = q_sweep(companies, board, cat, sec or None)
            return self._json({
                "category": cat, "sector": sec, "items": rows,
                "total": len(rows),
                "signed_off": sum(1 for r in rows if r["reviewed"]),
                "stale": sum(1 for r in rows if r["stale"]),
                # THE ROWS WITH NOTHING OUTSTANDING AND NO SIGN-OFF. The
                # sweep's real question: pages that look complete and that
                # nobody has actually read.
                "clean_unread": sum(1 for r in rows
                                    if not r["gaps"] and not r["reviewed"]),
            })
        if path == "/api/sort/companies":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            return self._json(sort_companies((qs.get("sector") or [""])[0]))
        if path == "/api/sort/roles":
            return self._json(sort_roles())
        if path == "/api/schema":
            return self._json(read("schema.json", {}))
        if path == "/api/families":
            return self._json(roles.LABEL)
        return self._json({"error": "not found"}, 404)

    def _admin_page(self):
        try:
            html = ADMIN_HTML.read_text()
        except OSError:
            return self._json({"error": "admin.html is missing"}, 404)
        # The token goes into the page; the console code deliberately does
        # not. If it were substituted here, curl-ing this page would hand it
        # over and the gate would be worth nothing.
        shim = TOKEN_SHIM.replace("__TOKEN__", TOKEN) \
                         .replace("__HEADER__", TOKEN_HEADER) \
                         .replace("__CODEHEADER__", CODE_HEADER)
        # After the charset declaration, which a browser only honours in the
        # first 1024 bytes of the document - a kilobyte of script ahead of it
        # would push it out of range. Still inside <head> and still well ahead
        # of the page's own script, which is all this needs to be.
        m = re.search(r"<meta[^>]+charset[^>]*>", html, re.I)
        if m:
            html = html[:m.end()] + shim + html[m.end():]
        elif "<head>" in html:
            html = html.replace("<head>", "<head>" + shim, 1)
        else:
            html = shim + html
        self._send(html.encode(), "text/html; charset=utf-8")

    def _capture_page(self):
        js = CAPTURE_JS.read_text()
        # Self-contained on purpose. Chrome blocks a page on https from loading
        # anything off http://127.0.0.1 - fetch and script tag alike - so a
        # loader bookmarklet would fail on every real careers site. The whole
        # script rides in the URL instead, which is why editing capture.js means
        # dragging the button again. It hands its result over on the clipboard
        # and never calls this server, which is why nothing here needs a token.
        loader = "javascript:" + urllib.parse.quote(js, safe="")
        html = CAPTURE_PAGE.replace("__LOADER__", loader.replace('"', "&quot;")) \
                           .replace("__LINES__", str(len(js.splitlines()))) \
                           .replace("__SIZE__", f"{len(loader) // 1024} KB")
        self._send(html.encode(), "text/html; charset=utf-8")

    # ------------------------------------------------------------- POST

    def do_POST(self):
        if not self._local_host():
            return self._json({"error": "not served on that host"}, 421)
        path = urllib.parse.urlparse(self.path).path
        if not path.startswith("/api/"):
            return self._json({"error": "not found"}, 404)
        # A JSON content type is not a permission, but demanding it takes the
        # request out of the "simple" class the browser will send cross-origin
        # without asking first. The token is the actual guard; this makes the
        # attempt fail one step earlier.
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip()
        if ctype != "application/json":
            return self._json({"error": "send application/json"}, 415)
        if not self._authed():
            return self._json({"error": "missing or wrong admin token"}, 403)
        action = path.rsplit("/", 1)[-1]
        if action not in ACTIONS:
            return self._json({"error": f"unknown action {action}"}, 404)
        # The token got you through the door. Writing a ruling needs the code
        # off the console, which no route hands out - see OPEN_ACTIONS above
        # for the six that do not need it and why.
        if action not in OPEN_ACTIONS and not self._coded():
            return self._json(
                {"error": "this writes a ruling, and a ruling needs the code "
                          "printed on the console where the admin was "
                          "started. Nothing was written.",
                 "code_required": True}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self._json({"error": "bad request body"}, 400)
        if not isinstance(body, dict):
            return self._json({"error": "bad request body"}, 400)
        # WHAT THE RULING BOUGHT, read before and after. The queues are
        # seventeen separate questions and a person answering one could not
        # see that the answer opened three more: wiring Rain Bird's board
        # turned ten invisible roles into ten live ones AND made its
        # description writable for the first time, and nothing said so. A
        # queue that cannot tell you what your last ruling opened is a queue
        # that feels like filing.
        before = _ledger_state(body.get("id"))
        # WHICH JOURNAL ENTRIES THIS WRITE MADE, handed back so the page can
        # undo exactly this ruling (act_undo) - journal.record notes every id
        # it writes, and requests here run one at a time.
        import journal
        journal.WRITTEN.clear()
        journal.DESK = True
        try:
            # Every action, not only the ones that obviously fetch: an action
            # that grows a fetch later inherits the guard instead of having to
            # remember it.
            # THE DESK LOCK: the publisher snapshots the desk's files and
            # fast-forwards the checkout holding this same lock, so it never
            # reads a multi-file action half written, and never moves a file
            # out from under one (scripts/publish.py).
            with only_public_hosts(), desk_lock():
                out = ACTIONS[action](body)
        except (AttributeError, TypeError) as exc:
            # A STRING FIELD THAT ARRIVED AS A NUMBER. Thirteen handlers do
            # body.get("id").strip() and raised out to here as a 500 with a
            # Python exception name; nothing was written, and the caller sent
            # the wrong shape, which is a 400 that names it.
            return self._json({"error": f"a field has the wrong type ({type(exc).__name__}: "
                                        f"{exc}); nothing was written"}, 400)
        except ats.RefusalsUnread as exc:
            # RECORDS THAT WILL NOT READ ARE NO 500 (2026-12-26, "comply with
            # cloudflare"): desk_refusal answers them as a reason before an
            # action asks anything, and this is the net for a request an action
            # sent after it (the crawler's gate stopped it, so nothing went out).
            # Whether anything was written before it is said from the journal.
            # "Nothing MORE was sent" (2026-12-26): a request the action made
            # before the records stopped reading may have gone out.
            why, done = _unread_reason(exc), len(journal.WRITTEN)
            wrote = (f"what this action wrote before that stands ({done} journal "
                     f"entr{'y' if done == 1 else 'ies'})" if done else "nothing was written")
            return self._json({"error": f"Not done: {desk_skipped(why)}. {why[:1].upper()}{why[1:]}. "
                                        f"Nothing more was sent to the site, and {wrote}.",
                               "refused": True}, 400)
        except Exception as exc:
            return self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)
        finally:
            journal.DESK = False
        if isinstance(out, dict) and not out.get("error") and before is not None:
            gained = _ledger_unlocked(before, body.get("id"))
            if gained:
                out["unlocked"] = gained
        if isinstance(out, dict) and not out.get("error") and journal.WRITTEN:
            out["journal"] = list(journal.WRITTEN)
        return self._json(out, 400 if out.get("error") else 200)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8787)
    a = ap.parse_args()

    companies, board = read_companies(), read("board.json", {})
    print("SLED JOBS admin\n")
    for k, f in QUEUES.items():
        print(f"  {len(f(companies, board)):>5}  {LABEL[k]}")
    # Loopback only, on purpose. This writes to companies.json with no auth in
    # front of it, so it must not be reachable from the network - and because
    # the browser can reach loopback even when the network cannot, the /api/
    # token above is what keeps a page the owner happens to be visiting from
    # driving it.
    socketserver.TCPServer.allow_reuse_address = True

    # AN OCCUPIED PORT IS ALMOST ALWAYS AN ADMIN YOU ALREADY HAVE OPEN, and
    # this used to answer it with a twenty-line socketserver traceback ending
    # in "OSError: [Errno 48] Address already in use". That is a true statement
    # and a useless one: the actual situation is "your other terminal tab has
    # one running", and the actual fix is to go and look at it.
    #
    # It matters more here than it would elsewhere, because the ruling code
    # lives ONLY in the scrollback of the terminal that started the server. A
    # person who reads that traceback as "it is broken" and kills the process
    # to fix it has just destroyed the one copy of their own code - which has
    # happened, twice, and cost a whole session's rulings each time.
    #
    # So: check first, and if something is already answering on that port, say
    # what it is and where to find it.
    try:
        probe = socket.create_connection(("127.0.0.1", a.port), timeout=0.4)
        probe.close()
    except OSError:
        pass                                  # nothing there, carry on
    else:
        print(f"\nSomething is already listening on port {a.port}.\n")
        print("  That is almost certainly an admin you started earlier, in\n"
              "  another terminal tab or window. Go and find it: the link with\n"
              "  the #k= code is in ITS scrollback, just under the queue\n"
              "  counts, and that code exists nowhere else.\n")
        print("  DO NOT kill it to clear the port unless you mean to lose that\n"
              "  code. Ruling needs it, no route serves it, and it is not in\n"
              "  the page.\n")
        print(f"  If you do want a second one, give it another port:\n"
              f"      python3 scripts/admin.py --port {a.port + 1}\n")
        return 1

    with socketserver.TCPServer(("127.0.0.1", a.port), Handler) as srv:
        # The code rides in the FRAGMENT, which browsers do not send to the
        # server - so opening this URL hands the page its code without the
        # code ever crossing the wire in either direction. Open the link and
        # there is nothing else to do; open a bookmark instead and the page
        # asks for these six characters once.
        print(f"\nhttp://127.0.0.1:{a.port}/#k={CONSOLE_CODE}"
              f"   (loopback only; ctrl-c to stop)")
        print(f"\n  code for this run: {CONSOLE_CODE}", flush=True)
        print("  Rulings need it. It is printed here and nowhere else - no\n"
              "  route serves it and it is not in the page - so a script that\n"
              "  can only talk HTTP to this port cannot make a ruling.\n")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            print("\nstopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
