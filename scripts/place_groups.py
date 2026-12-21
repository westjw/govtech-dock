#!/usr/bin/env python3
"""Place every company in the proposed groups: two blind reads, every quote code-checked, a review sheet.

    python3 scripts/place_groups.py                         # dry run: calls, tokens, dollars; asks nothing
    python3 scripts/place_groups.py --pages DIR             # the same, each company's stored site pages added
    python3 scripts/place_groups.py --out OUT --pages DIR --run --max-usd 14 --limit 40   # a trial
    python3 scripts/place_groups.py --out OUT --pages DIR --run --max-usd 14              # the pass
    python3 scripts/place_groups.py --out OUT --sheet-only  # rebuild OUT/review.html from the cached reads

THE OWNER'S DECISIONS (2026-12-15, pasted from the launch-plan page). The groups:
three new ones (Roads & Traffic; "Clerk, Records & Elections (this exact name)";
Libraries), Courts & Justice renamed "Courts, Corrections & Justice" with the
Corrections companies moved in, Permitting moved to Housing & Community Dev. The cap:
"Main group plus 2, and up to 5 for big multi-line suites you name (Tyler, Esri, Axon,
CentralSquare, Conduent, Granicus)". Schools: "Show a 'Sells to: schools' label; keep
the school groups for school products". And the pass itself: "Place every company with
two blind reads on API credit (~$12, range $9-16)": "Yes", with the page's note
"Nothing lands until you OK a review sheet, like the buyer answers". The 167 extra
placements on file ('also' entries): "Re-read them in the same pass".

THE SCHEME IS data/groups_proposed.json, NOT data/schema.json. The proposed groups
are not live until the owner OKs the sheet; the migration writes schema.json after.
Each sub-group has a short code (PS1, CJ3, ...) the model answers with, so a typo in a
long name cannot become a group nobody shows. THE CAP IS NOT IN IT: the numbers are
admin.MAX_PLACEMENTS and data/placement_suites.json (its `max`, its six ids and the
owner's words), the one source the desk's validate() caps by too (cap_of).

WHAT A READ IS GIVEN: each company's stored text and nothing else - its name, website,
description (the "exhibited at" tail cut: a conference list is not evidence), our
buyer note and the sells-to-government facts, its scope note, its write-up, the quotes
our write-up and scope profile carry from its own pages (earlier passes found them
there), and with --pages DIR the text of its stored site pages (DIR/<id>.json, the
about pages fetch_profiles.py keeps; read-only, the tool runs without them). Trimmed
to --budget characters a company (SUITE_SCALE times that for the six suites, which
sell to the most departments), in that order, the quotes holding up to QUOTE_SHARE of
it and the pages at least PAGE_SHARE when there are any. Every source is a list of
LINES and is marked by "us" (our notes, to understand the company, never quoted) or
by "company" (its own words, with the url they came from). The current filing and the
'also' entries are NOT given: a reader shown the answer agrees with it for free
(CLAUDE.md, "Council review").

TWO BLIND READS. Read A and read B are separate calls over the same text; neither ever
sees the other's answer. Batches of BATCH companies a call, and each read shuffles the
companies with its own seed, so no batch of A has B's neighbours and a batch-level
quirk cannot agree with itself. Model llm.DEFAULT_MODEL, thinking off (llm.py: the
answer shape is already in the prompt), through llm.ask, like every paid pass here.

THE CODE BELIEVES NO QUOTE IT CANNOT FIND. Every quote (an extra group's, the schools
label's) is normalised the way page_reader does (case, whitespace, quote marks and
dashes) and must sit, as whole words, inside ONE line of the text that company was
given, in a source marked "company": the owner's rule is the company's own words
naming that buyer, and our own notes about a company prove nothing about it. A quote
of fewer than QUOTE_MIN_WORDS words and QUOTE_MIN_CHARS characters ("courts") names
no buyer of anything and fails. A quote found on another of the company's lines than
the url it named keeps the url where it was found (and says so); a quote not found
voids that placement and is flagged.

AGREEMENT. The main group agrees when both reads name the same code. An extra is
proposed only when both reads name it with a checked quote. Everything else is for the
owner: a main the reads split on, a failed quote, a company put in a school group AND
given the schools label, an extra or a schools label only one read found. Each
existing 'also' entry is confirmed only when both reads name the SAME sub-group
drawing from that old pair as a checked extra (that code is its new home). A confirmed
one is NOT a choice of its own: that code is an agreed extra, and the extra's box
alone decides it (the sheet notes "takes over" the old pair on that box; results.json
records it under defaults' `takes_over`, never in `also`), so his answers cannot
untick one and keep the other. Where both put the SAME main there it "collapses into
the main", where they name different places (two different mains included) it is
"split"; neither lands unless the owner ticks it. defaults() is what lands if he
changes nothing, and results.json carries it for the migration.

MONEY. --dry-run is the default and asks nothing: it prints the calls, the tokens and
the cost (llm.price) at an expected and at a ceiling rate. --run needs --max-usd,
refuses one above MAX_USD (the top of the owner's range) and asks, before EVERY call,
whether that call's ceiling would take this pass past it - what this process has spent
(llm.spent) and what earlier runs into the same --out spent (its ledger). Every
answered batch is cached under --out by its read, its companies and the prompt it was
asked under, so a crash or a re-run never pays for a batch twice, and an answer given
under another version of the groups is set aside, never re-mapped. The first --run
freezes the plan (--out/plan.json: the seed, the batch size, the order), so a company
added or edited later cannot re-shuffle and re-price finished batches: one added is
read in batches of its own after that order (the run that first sees it freezes it
there, as one more of plan.json's "waves"), under the same ledger and --max-usd; one
deleted keeps its place in its batch, unsent, and nothing is asked again. A batch that
comes back unreadable is asked once more, then reported; one whose answer leaves
companies out is asked once more for those, then reported, and its unread companies
are on the sheet as "not read"; a call that comes back with nothing and costs nothing
(no key, no credit, no network) stops the pass so nothing is asked again in a loop.
What failed and why the run stopped is kept in --out/status.json for --sheet-only.

NOTHING LANDS. Nothing here writes data/: the cache, results.json and review.html go
to --out, refused inside ANY git checkout that does not ignore it (they hold other
companies' page text, and the repository is public; the admin checkout is one `git
add -A` from it too). llm.ask appends its usual line to data/llm_log.jsonl, the
house's bill. The owner ticks the sheet and pastes "Copy my answers" back; the
migration applies it.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import html
import json
import math
import pathlib
import random
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import admin  # noqa: E402  (MAX_PLACEMENTS: the cap the desk enforces)
import llm  # noqa: E402
import placements  # noqa: E402  (data/placement_suites.json: the six suites)

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PROPOSED = DATA / "groups_proposed.json"

MODEL = llm.DEFAULT_MODEL
KIND = "groups"                 # the spend log's kind: groups-a, groups-b
READS = ("A", "B")
BATCH = 20                      # companies a call
BUDGET = 2000                   # characters of stored text a company (the dry run prices it)
SUITE_SCALE = 2                 # the six suites' budget, in budgets: they sell to the most departments
PAGE_SHARE = 0.25               # of the budget kept for the company's own pages, when it has any
QUOTE_SHARE = 0.4               # of the budget the quotes from its own pages may take, before the pages...
QUOTE_SHARE_ALONE = 0.5         # ...and when it has no stored pages to share the room with
QUOTE_PER_URL = 400             # characters of those quotes one page may take, a BUDGET's worth (a suite: 800)
PAGES_MAX = 4                   # pages a company
SEED = "groups-2026-12-15"
MAX_USD = 16.0                  # the top of the owner's approved range ($9-16)
CHARS_PER_TOKEN = 3.0           # the ceiling's rate, on the high side (review_roles' convention)
EXPECT_CHARS_PER_TOKEN = 4.0    # the estimate's rate (English runs about 4)
EXPECT_OUT = 110                # tokens an answer, a company, expected
ROOM_BASE, ROOM_EACH = 400, 300  # max_tokens a call: the most a batch's answer may take
MIN_WORDS = 3                   # a page line shorter than this is chrome, not a sentence...
HEAD_MAX = 80                   # ...except a label in the homepage's top block (its first this many lines)
LABEL_MAX = 40                  # characters a label may have
CUT_MIN = 60                    # a cut leaving fewer characters than this leaves nothing
QUOTE_MIN_WORDS = 3             # a quote needs this many words...
QUOTE_MIN_CHARS = 15            # ...or this many characters: "courts" names no buyer of anything
QUOTE_MAX = 400
WHY_MAX = 300
SCHOOL_SECTORS = ("K-12 Schools", "Higher Education")
CATCH_ALL = "Suppliers & Services"
SECTOR_ACTIONS = ("keep", "split", "merge", "new", "rename")
GROUP_ACTIONS = ("keep", "split", "merge", "new", "rename")
REQUIRED_NAMES = (("Clerk, Records & Elections", None), ("Courts, Corrections & Justice", None),
                  ("Roads & Traffic", None), ("Libraries", None),
                  ("Housing & Community Dev", "Permitting, Inspections & Code Enforcement"))
NUMBERS_OK = {"911", "311", "811", "12"}   # NG911, 311, 811 locate tickets, K-12


# ------------------------------------------------------------------ the scheme

def load_scheme(path: pathlib.Path = PROPOSED) -> dict:
    return json.loads(pathlib.Path(path).read_text())


def groups_of(doc: dict) -> dict:
    """code -> {code, sector, name, says, from}, in the scheme's order."""
    out = {}
    for sec in doc.get("sectors") or []:
        for g in sec.get("subgroups") or []:
            out[g["code"]] = {"code": g["code"], "sector": sec["name"], "name": g["name"],
                              "says": g.get("says", ""), "from": list(g.get("from") or [])}
    return out


def cap_of(rule: dict | None = None) -> tuple[int, int, set]:
    """(extras a company may have, extras a suite may have, the suites' ids).

    ONE SOURCE: admin.MAX_PLACEMENTS (filings in all, main home included) and
    data/placement_suites.json (`max`, `companies`), read when asked, never copied -
    the desk caps every write by the same two, so the pass cannot propose a fourth
    group the desk would then refuse. `rule` is a placement_suites document (a test's)."""
    rule = placements.suites() if rule is None else rule
    cap = admin.MAX_PLACEMENTS
    suite_cap = rule.get("max") if isinstance(rule.get("max"), int) else cap
    return cap - 1, max(cap, suite_cap) - 1, set(rule.get("companies") or [])


def cap_words(rule: dict | None = None) -> str:
    """The owner's ruling on the cap, in his words, as placement_suites.json keeps them."""
    rule = placements.suites() if rule is None else rule
    return str((rule.get("ruled") or {}).get("said") or "")


def scheme_problems(doc: dict, schema: dict, company_ids: set | None = None) -> list[str]:
    """What is wrong with groups_proposed.json, as sentences; [] when it is well-formed.

    THE COVERAGE RULE: every 'Sector / Category' the live schema holds is accounted
    for - drawn from by some sub-group, retired as a catch-all, or itself a proposed
    pair (so the rule still holds the day the migration makes the new names live)."""
    bad = []
    secs = doc.get("sectors") or []
    if not secs:
        return ["no sectors"]
    if "cap" in doc:
        bad.append("groups_proposed.json carries a cap of its own; the cap is admin.MAX_PLACEMENTS and "
                   "data/placement_suites.json, and a second copy here could drift from them")
    live = {f"{s['name']} / {c}" for s in schema.get("sectors") or [] for c in s.get("categories") or []}
    retired_pairs = {r.get("old") for r in doc.get("retired") or [] if isinstance(r, dict)}
    proposed_pairs = {f"{s.get('name')} / {g.get('name')}" for s in secs for g in s.get("subgroups") or []}
    names = [s.get("name") for s in secs]
    for n, k in collections.Counter(names).items():
        if k > 1:
            bad.append(f"sector {n!r} is named {k} times")
    codes, proposed = collections.Counter(), set()
    for s in secs:
        if s.get("action") not in SECTOR_ACTIONS:
            bad.append(f"{s.get('name')!r}: action {s.get('action')!r} is not one of {SECTOR_ACTIONS}")
        subs = s.get("subgroups") or []
        if not subs:
            bad.append(f"{s.get('name')!r} has no sub-groups")
        for n, k in collections.Counter(g.get("name") for g in subs).items():
            if k > 1:
                bad.append(f"{s.get('name')} / {n} is named {k} times")
        for g in subs:
            where = f"{s.get('name')} / {g.get('name')}"
            proposed.add(where)
            codes[g.get("code")] += 1
            if not re.fullmatch(r"[A-Z]{1,3}\d{1,2}", str(g.get("code") or "")):
                bad.append(f"{where}: code {g.get('code')!r} is not letters then a number")
            if g.get("action") not in GROUP_ACTIONS:
                bad.append(f"{where}: action {g.get('action')!r} is not one of {GROUP_ACTIONS}")
            if g.get("name") == CATCH_ALL:
                bad.append(f"{where}: a catch-all is not a place to put a company")
            says = str(g.get("says") or "")
            if not says.endswith(".") or len(re.findall(r"[.!?](?:\s|$)", says)) != 1:
                bad.append(f"{where}: 'says' must be one sentence, ending in a full stop")
            stray = set(re.findall(r"\d+", says)) - NUMBERS_OK
            if stray:
                bad.append(f"{where}: 'says' carries numbers {sorted(stray)}: no estimates or counts")
            if re.search(r"\.py\b|:\d|\bline \d", says):
                bad.append(f"{where}: 'says' points at code")
            if company_ids:
                slugs = {w for w in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)+", says) if w in company_ids}
                if slugs:
                    bad.append(f"{where}: 'says' names companies {sorted(slugs)}")
            frm = g.get("from")
            if not isinstance(frm, list) or not frm:
                bad.append(f"{where}: no 'from' list")
                continue
            for f in frm:
                if str(f).count(" / ") != 1:
                    bad.append(f"{where}: from {f!r} is not 'Sector / Category'")
                elif f not in live | proposed_pairs | retired_pairs:
                    # The migration builds the renamed map and every old link's
                    # redirect from these lists: a misspelt pair is a link that
                    # leads nowhere, even while another sub-group still draws
                    # from the real one (so the coverage rule below holds).
                    bad.append(f"{where}: from {f!r} is not a live, proposed or retired pair")
            for f, k in collections.Counter(frm).items():
                if k > 1:
                    bad.append(f"{where}: from names {f!r} twice")
    for c, k in codes.items():
        if k > 1:
            bad.append(f"code {c!r} is used {k} times")
    for sector, sub in REQUIRED_NAMES:
        if sector not in names:
            bad.append(f"the owner's group {sector!r} is missing")
        elif sub and f"{sector} / {sub}" not in proposed:
            bad.append(f"the owner's sub-group {sector} / {sub} is missing")
    retired = set()
    for r in doc.get("retired") or []:
        if str(r.get("old", "")).count(" / ") != 1 or not r.get("into"):
            bad.append(f"retired entry {r!r} needs 'old' as 'Sector / Category' and 'into'")
        retired.add(r.get("old"))
    froms = {f for s in secs for g in s.get("subgroups") or [] for f in g.get("from") or []}
    for pair in sorted(live - froms - retired - proposed):
        bad.append(f"the live pair {pair!r} goes nowhere: no sub-group draws from it and it is not retired")
    extras, suite_extras, suites = cap_of()
    if (extras, suite_extras) != (2, 4):
        bad.append(f"the cap is ({extras}, {suite_extras}); the owner's is main plus 2, and 5 in all for a suite")
    if len(suites) != 6:
        bad.append(f"{len(suites)} suites named; the owner named six")
    if not cap_words():
        bad.append("data/placement_suites.json does not carry the owner's words on the cap ('ruled', 'said')")
    if company_ids is not None:
        for s in sorted(suites - set(company_ids)):
            bad.append(f"suite {s!r} is not a company id")
    return bad


def old_targets(groups: dict, doc: dict | None = None) -> dict:
    """old 'Sector / Category' -> the codes that draw from it (and a proposed pair -> itself).

    A RETIRED CATCH-ALL draws into its whole old sector: a company once filed 'Transit
    & Parking / Suppliers & Services' is confirmed anywhere that sector's companies go."""
    m = collections.defaultdict(set)
    for code, g in groups.items():
        for f in g["from"]:
            m[f].add(code)
        m[f"{g['sector']} / {g['name']}"].add(code)
    retired = {r["old"] for r in (doc or {}).get("retired") or []}
    for old in retired | {k for k in list(m) if k.endswith(" / " + CATCH_ALL)}:
        sector = old.split(" / ")[0]
        for f, cs in list(m.items()):
            if f.split(" / ")[0] == sector and not f.endswith(" / " + CATCH_ALL):
                m[old] |= cs
    return m


# ------------------------------------------------------------------ the text a read is given

_TAIL = re.compile(r"\s+-\s+exhibited at\b.*$", re.S)


def _one_line(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _clip(s: str, n: int) -> str:
    """At most n characters, cut at a word: what is sent is what is checked, so a cut
    line is still the company's words, verbatim, only shorter. A cut that would leave
    less than CUT_MIN characters leaves nothing: "Bui" is not evidence of anything."""
    if n <= 0:
        return ""
    if len(s) <= n:
        return s
    if n < CUT_MIN:
        return ""
    cut = s[:n]
    return cut.rsplit(" ", 1)[0] if " " in cut[n // 2:] else cut


# Words a menu label is made of when it says nothing about who buys: "Products
# Overview", "Contact Us", "Request a demo". A short label with any other word in
# it ("Law Enforcement", "EMS Organizations") is kept.
CHROME = frozenset("""
home about us contact log login logout in sign up register account my menu search
products product overview solutions solution services service platform features
feature pricing insights resources resource blog news press events webinars careers
jobs company team leadership partners partner customers clients support help faq docs
documentation learn more read view all see explore get started request a an the demo
quote free trial download privacy policy terms cookies cookie settings legal english
language skip to content main back top next previous close open why our who we what
how case studies stories success shop store cart portal integrations integration
""".split())


def _label(ln: str) -> bool:
    """A short line worth keeping from the top of a homepage: a "who we serve" or menu
    label such as "Law Enforcement" or "Fire Departments". Capitalised, no digits,
    at most LABEL_MAX characters, and not made only of CHROME words."""
    words = re.findall(r"[A-Za-z][A-Za-z'’]*", ln)
    return (bool(words) and ln[:1].isupper() and len(ln) <= LABEL_MAX and not re.search(r"\d", ln)
            and any(w.lower() not in CHROME for w in words))


def site_pages(cid: str, pages_dir: pathlib.Path | None) -> list[dict]:
    """[{url, lines}] of the company's stored about pages, homepage first.

    A LINE REPEATED ON A LATER PAGE IS KEPT ONCE, where it first appeared: a site's menu
    is on every page, and once is enough. A line under MIN_WORDS words goes (menus,
    buttons, names under a photo: fetch_profiles.dechrome's rule), which leaves the
    budget to sentences, where a company says who buys what - EXCEPT a label in the
    homepage's top block (the lines before its first sentence, at most HEAD_MAX), where
    a site lists the segments it serves: "Law Enforcement", "Fire Departments" are
    evidence of the main group, and the prompt's rule is "its first who we serve
    segment". The stored file is read, never written."""
    if not pages_dir:
        return []
    f = pathlib.Path(pages_dir) / f"{cid}.json"
    try:
        rec = json.loads(f.read_text())
    except (OSError, ValueError):
        return []
    out, seen = [], set()
    for pi, pg in enumerate(rec.get("about") or []):
        text, url = pg.get("text") or "", pg.get("url") or ""
        if not text or not url:
            continue
        lines, head = [], pi == 0
        for i, ln in enumerate(text.split("\n")):
            ln = _one_line(ln)
            short = len(ln.split()) < MIN_WORDS
            if head and (i >= HEAD_MAX or (not short and re.search(r"[.!?]$", ln))):
                head = False                     # the first sentence ends the top block
            if (short and not (head and _label(ln))) or ln in seen:
                continue
            seen.add(ln)
            lines.append(ln)
        if lines:
            out.append({"url": url, "lines": lines})
        if len(out) >= PAGES_MAX:
            break
    return out


def _fill(lines: list[str], room: int) -> tuple[list[str], int]:
    out, used = [], 0
    for ln in lines:
        if used >= room:
            break
        ln = _clip(ln, room - used)
        if ln:
            out.append(ln)
            used += len(ln)
    return out, used


def verified_quotes(c: dict, scope: dict | None) -> dict[str, list[str]]:
    """{url: [quote, ...]}: the company's own words our write-up and scope profile carry,
    each found on that page by the pass that wrote it - the densest evidence we hold."""
    prof = c.get("profile") if isinstance(c.get("profile"), dict) else {}
    quotes: dict[str, list[str]] = collections.OrderedDict()
    pq = prof.get("quote") or {}
    seen = set()
    for url, q in ([(pq.get("url"), pq.get("text"))]
                   + [(p.get("url"), p.get("quote")) for p in prof.get("provenance") or []]
                   + [(s.get("url"), s.get("quote")) for s in (scope or {}).get("sources") or []]):
        q = _one_line(q)
        if url and q and q not in seen:
            seen.add(q)
            quotes.setdefault(url, []).append(q)
    return quotes


def evidence(c: dict, scope: dict | None, pages: list[dict], budget: int = BUDGET) -> list[dict]:
    """The sources one company is given: [{url, by, lines}], at most `budget` characters.

    In order: our description, buyer note, scope note and write-up (the write-up shorter
    when the company's own pages are there to read); then the quotes from its own pages
    (verified_quotes, up to QUOTE_SHARE of the budget, QUOTE_SHARE_ALONE with no pages);
    then its stored pages with what is left, split across them, what one page leaves
    passed to the next, a line already sent as a quote not sent twice. THE QUOTES AND THE PAGES KEEP THEIR ROOM: our own
    notes take only what QUOTE_SHARE (as far as there are quotes) and PAGE_SHARE (when
    there are pages) leave, so a long write-up cannot crowd out the company's words.
    What does not fit is cut."""
    left = budget
    out: list[dict] = []

    def add(url: str, by: str, lines: list[str], room: int) -> int:
        nonlocal left
        kept, used = _fill([x for x in lines if x], min(room, left))
        if kept:
            out.append({"url": url, "by": by, "lines": kept})
            left -= used
        return used

    prof = c.get("profile") if isinstance(c.get("profile"), dict) else {}
    quotes = verified_quotes(c, scope)
    q_room = int(budget * (QUOTE_SHARE if pages else QUOTE_SHARE_ALONE))
    ours = budget - min(q_room, sum(len(q) for qs in quotes.values() for q in qs)) \
        - (int(budget * PAGE_SHARE) if pages else 0)

    def ours_add(url: str, lines: list[str], room: int) -> None:
        nonlocal ours
        ours -= add(url, "us", lines, min(room, ours))

    ours_add("our description", [_one_line(_TAIL.sub("", c.get("description") or ""))], 300)
    ours_add("our buyer note", [_one_line(c.get("buyer"))], 300)
    if scope:
        line = "; ".join(_one_line(x) for x in scope.get("gov_line") or [] if x)
        ours_add("our scope note", [_one_line(scope.get("does")), f"Government lines: {line}" if line else ""], 300)
    ours_add("our write-up", [_one_line(" ".join(prof.get("paragraphs") or []))], 400 if pages else 1000)
    for url, qs in quotes.items():
        q_room -= add(url, "company", qs, min(QUOTE_PER_URL * max(1, budget // BUDGET), q_room))
    sent = {ln for s in out for ln in s["lines"]}
    share = left
    for i, pg in enumerate(pages):
        share -= add(pg["url"], "company", [ln for ln in pg["lines"] if ln not in sent], share // (len(pages) - i))
    return out


def facts(c: dict) -> str:
    bits = []
    if c.get("sells_to_gov"):
        bits.append(f"sells to government: {c['sells_to_gov']}")
    if c.get("buyer_mix"):
        bits.append(f"buyer mix: {c['buyer_mix']}")
    return "; ".join(bits)


# ------------------------------------------------------------------ the prompt

def system_prompt(doc: dict) -> str:
    groups = groups_of(doc)
    extras, suite_extras, _ = cap_of()
    rule = cap_words()
    lines = [f"{g['code']}  {g['sector']} / {g['name']}: {g['says']}" for g in groups.values()]
    return f"""You place companies that sell to state and local government and schools into a fixed list of groups. You work only from the text given for each company. Answer with JSON only.

THE GROUPS. Each line is CODE, then Group / Sub-group, then what belongs there.
{chr(10).join(lines)}

THE OWNER'S RULES:
- Group cap, in his words: "{rule}".
- Schools, in his words: "Show a 'Sells to: schools' label; keep the school groups for school products".
- Each extra group needs a quote from the company's own site naming that buyer.

FOR EACH COMPANY
1. main: the ONE code for the department that buys the product line the company leads with: its first "who we serve" segment or solution, or the department most of its named customers belong to. Always give one.
2. extra: at most {extras} more codes (at most {suite_extras} for a company marked "suite": true), most specific first, only where the company's own words name that department, or a named customer of that kind, as a buyer of a specific product or module. Each extra has "q", a quote copied exactly from ONE line of a source marked "by": "company" (one continuous run of at least {QUOTE_MIN_WORDS} words and at most 30, no ellipsis, nothing added: a single word such as "courts" names no buyer and voids the extra), and "u", that source's "url" copied exactly. No quote, no extra. Never repeat the main code.
   NOT evidence: "we serve government" or "everyone"; a department named only inside a long list of markets with no product for it; private industries; conference or exhibitor lists; "college and career readiness"; airlines; "records management" inside police records software; generic "utilities" when the text means water utilities (that is PW1); what the product does when another department is the buyer.
3. schools: the K-12 Schools and Higher Education codes are for products made for schools or colleges. A horizontal product (cybersecurity, cloud, ERP, payments, data, learning or HR software) that merely lists school districts or universities among its customers gets NO school code; give "schools": {{"q": ..., "u": ...}} instead, quoting (at least {QUOTE_MIN_WORDS} words, as for an extra) a "by": "company" line that names schools or colleges as customers. Never both a school code and "schools". Otherwise "schools": null.
4. why: one plain line, at most 20 words, saying why the main code fits.

Sources marked "by": "us" are our own notes: use them to understand the company, never quote them. Code checks every quote against the line it came from, and a quote that is not there word for word voids its placement.

ANSWER
{{"companies": [{{"k": "<the company's k>", "main": "CODE", "why": "...", "extra": [{{"g": "CODE", "q": "...", "u": "..."}}], "schools": null}}]}}
One entry for every company given, nothing else."""


def user_prompt(rows: list[dict]) -> str:
    return json.dumps({"companies": rows}, ensure_ascii=False, separators=(",", ":"))


def max_tokens_for(n: int) -> int:
    return min(llm.MAX_OUTPUT, ROOM_BASE + ROOM_EACH * n)


def ceiling(system: str, user: str, max_tokens: int) -> float:
    """The most one call can cost: its prompt at CHARS_PER_TOKEN and a full answer."""
    return llm.price(MODEL, int((len(system) + len(user)) / CHARS_PER_TOKEN) + 1, max_tokens)


def expected(system: str, user: str, n: int) -> float:
    return llm.price(MODEL, int((len(system) + len(user)) / EXPECT_CHARS_PER_TOKEN) + 1, EXPECT_OUT * n)


# ------------------------------------------------------------------ the plan

def shuffled(ids, seed: str) -> list:
    out = sorted(ids)
    random.Random(seed).shuffle(out)
    return out


def prompt_hash(system: str) -> str:
    """What a read was told - the codes, what each means, the cap - as one hash. An
    answer is only ever read back under the prompt it was given: codes are positional
    (PS1, PS2...), so an answer given under an older list would land in whichever
    sub-group holds that code now."""
    return hashlib.sha256(system.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def plan(companies: list[dict], scope: dict, doc: dict, pages_dir=None, budget: int = BUDGET,
         seed: str = SEED, limit: int | None = None, batch: int | None = None,
         order: list[str] | None = None, waves: list[list[str]] | None = None) -> dict:
    """Both reads' batches, each with the exact prompt it would send.

    `order` is a frozen plan's read-A order (plan.json under --out); without one it is
    every company on file, shuffled by the seed. A FROZEN ORDER IS NEVER RE-SHUFFLED: one
    gone since keeps its place in its batch and is simply not sent ("gone"), so no
    finished batch changes its companies and none is asked twice.

    A COMPANY ADDED SINCE IS READ IN BATCHES OF ITS OWN, after the frozen order (review
    2026-12-15). `waves` are plan.json's later groups, each the companies one run found
    added and froze; each is read in its own runs of BATCH, its read B shuffled among
    itself. The companies on file in neither the order nor a wave are one more wave
    ("added"), which the next --run freezes. So a finished batch never gains a company,
    nothing is re-priced, and every company on file is read by some run into the same
    --out, under its one ledger and --max-usd.

    --limit N reads the first N of read A's order (a sample, not the first N names),
    and both reads read the same N. Read A's batches ARE that order in runs of BATCH,
    so a trial of a multiple of BATCH asks exactly the full pass's first read-A
    batches, and the full pass finds them cached; read B shuffles the trial's companies
    among themselves, so those few batches are asked again (about a dime for 20)."""
    batch = batch or BATCH
    by_id = {c["id"]: c for c in companies}
    _, _, suites = cap_of()
    full = list(order) if order is not None else shuffled(by_id, f"{seed}:A")
    waves = [list(w) for w in waves or []] if order is not None else []
    added = sorted(set(by_id) - set(full).union(*waves)) if order is not None else []
    if added:
        waves.append(shuffled(added, f"{seed}:A:{len(waves) + 1}"))
    parts, room = [], limit
    for seg in [full, *waves]:
        parts.append(seg[:max(room, 0)] if room is not None else seg)
        room = room - len(parts[-1]) if room is not None else None
    chosen = [cid for part in parts for cid in part]
    sent, with_pages = {}, 0
    for cid in chosen:
        if cid not in by_id:
            continue
        pages = site_pages(cid, pages_dir)
        with_pages += bool(pages)
        sent[cid] = evidence(by_id[cid], scope.get(cid), pages, budget * (SUITE_SCALE if cid in suites else 1))
    system = system_prompt(doc)
    prompt = prompt_hash(system)
    batches = []
    for read in READS:
        runs = []                       # the frozen order, then each wave; read B shuffles within each
        for w_i, part in enumerate(parts):
            order_r = part if read == READS[0] else shuffled(part, f"{seed}:{read}" + (f":{w_i}" if w_i else ""))
            runs += [order_r[start:start + batch] for start in range(0, len(order_r), batch)]
        for n, ids in enumerate(runs, 1):
            every = {f"c{i:02d}": cid for i, cid in enumerate(ids, 1)}
            keys = {k: cid for k, cid in every.items() if cid in by_id}
            if not keys:
                continue
            rows = []
            for k, cid in keys.items():
                c = by_id[cid]
                row = {"k": k, "name": c.get("name"), "website": c.get("website") or ""}
                if cid in suites:
                    row["suite"] = True
                if facts(c):
                    row["facts"] = facts(c)
                row["sources"] = sent[cid]
                rows.append(row)
            members = hashlib.sha256(json.dumps([read, list(every.items())]).encode()).hexdigest()[:12]
            batches.append({"read": read, "n": n, "ids": list(keys.values()), "keys": keys, "rows": rows,
                            "user": user_prompt(rows), "members": members, "prompt": prompt,
                            "max_tokens": max_tokens_for(len(keys))})
    return {"system": system, "prompt": prompt, "batches": batches, "chosen": chosen, "order": full,
            "waves": waves, "sent": sent, "with_pages": with_pages, "seed": seed, "batch": batch,
            "gone": [cid for cid in chosen if cid not in by_id], "added": added}


def cache_path(out: pathlib.Path, b: dict) -> pathlib.Path:
    """A batch's answer, by its read, its companies (in their order) and the prompt it
    was asked under - not by the text: a description edited after a batch was read
    does not make it a new batch to pay for again, and the read's quotes are checked
    against the text it WAS given, which the cache row keeps."""
    return pathlib.Path(out) / "cache" / f"{b['read']}-{b['members']}-{b['prompt'][:10]}.json"


def cached(out, b: dict) -> dict | None:
    """The cached answer for a batch, or None when there is none (or it is unreadable)."""
    if not out:
        return None
    try:
        return json.loads(cache_path(out, b).read_text())
    except (OSError, ValueError):
        return None


def done(out, b: dict) -> bool:
    """Answered for every company in it; a short answer is asked again for the rest."""
    row = cached(out, b)
    return row is not None and not row.get("missing")


PLAN_FILE = "plan.json"
STATUS_FILE = "status.json"


def frozen(out) -> dict | None:
    """--out/plan.json, the plan the first --run froze, or None."""
    if not out:
        return None
    try:
        doc = json.loads((pathlib.Path(out) / PLAN_FILE).read_text())
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and isinstance(doc.get("order"), list) else None


def waves_of(fz: dict | None) -> list[list[str]]:
    """plan.json's waves: the companies later runs found added, each read in batches of its own."""
    return [list(w["order"]) for w in (fz or {}).get("waves") or []
            if isinstance(w, dict) and isinstance(w.get("order"), list)]


def freeze(out, p: dict, fz: dict | None = None) -> None:
    """Write --out/plan.json: the first run's order, and every wave (a run that finds
    companies added since freezes them as one more, keeping the waves before it)."""
    f = pathlib.Path(out) / PLAN_FILE
    f.parent.mkdir(parents=True, exist_ok=True)
    at = {tuple(w["order"]): w.get("at") for w in (fz or {}).get("waves") or []
          if isinstance(w, dict) and isinstance(w.get("order"), list)}
    f.write_text(json.dumps({"made_at": (fz or {}).get("made_at") or _now(), "seed": p["seed"], "batch": p["batch"],
                             "companies": len(p["order"]), "order": p["order"],
                             "waves": [{"at": at.get(tuple(w)) or _now(), "order": w} for w in p["waves"]]},
                            indent=0))


def costs(p: dict) -> dict:
    exp = ceil = 0.0
    tin_e = tin_c = tout_e = tout_c = 0
    for b in p["batches"]:
        chars = len(p["system"]) + len(b["user"])
        tin_e += int(chars / EXPECT_CHARS_PER_TOKEN) + 1
        tin_c += int(chars / CHARS_PER_TOKEN) + 1
        tout_e += EXPECT_OUT * len(b["ids"])
        tout_c += b["max_tokens"]
        exp += expected(p["system"], b["user"], len(b["ids"]))
        ceil += ceiling(p["system"], b["user"], b["max_tokens"])
    return {"calls": len(p["batches"]), "in_expected": tin_e, "in_ceiling": tin_c,
            "out_expected": tout_e, "out_ceiling": tout_c, "usd_expected": exp, "usd_ceiling": ceil,
            "biggest_prompt": max((len(p["system"]) + len(b["user"]) for b in p["batches"]), default=0)}


# ------------------------------------------------------------------ the checks (plain code)

_norm_fn = None


def norm(s: str) -> str:
    """page_reader's one spelling for comparison: compatibility forms folded,
    typographic quotes and dashes made plain, case folded, whitespace one space."""
    global _norm_fn
    if _norm_fn is None:
        import page_reader
        _norm_fn = page_reader._norm
    return _norm_fn(s)


def bare(quote: str) -> str:
    """The quote as compared: normalised, with the quotation marks and the trailing
    stop a model puts around words it copied taken off."""
    return re.sub(r"""^[\s"'(\[.…]+|[\s"'.,;:!?)\]…]+$""", "", norm(quote or ""))


def _normed(sources: list[dict]) -> list[tuple[dict, list[str]]]:
    return [(s, [norm(x) for x in s["lines"]]) for s in sources]


def check_quote(quote, url, sources, normed=None) -> dict:
    """{q, u, ok, fail[, u_given]}: is the quote, as whole words, inside ONE line of a
    source marked by the company? `u` is where it was found."""
    q, url = str(quote or "").strip(), str(url or "").strip()
    out = {"q": _clip(_one_line(q), QUOTE_MAX + 40), "u": url, "ok": False, "fail": ""}
    b = bare(q)
    if not q:
        out["fail"] = "no quote"
        return out
    if len(q) > QUOTE_MAX:
        out["fail"] = "longer than a quote"
        return out
    if len(b.split()) < QUOTE_MIN_WORDS and len(b) < QUOTE_MIN_CHARS:
        out["fail"] = (f"too short to name a buyer (fewer than {QUOTE_MIN_WORDS} words and "
                       f"{QUOTE_MIN_CHARS} characters)")
        return out
    pat = re.compile((r"(?<!\w)" if b[:1].isalnum() else "") + re.escape(b)
                     + (r"(?!\w)" if b[-1:].isalnum() else ""))
    normed = normed if normed is not None else _normed(sources)
    hits = [s for s, lines in sorted(normed, key=lambda sl: sl[0]["url"] != url)
            if any(pat.search(ln) for ln in lines)]
    if not hits:
        out["fail"] = "not word for word in the text it was given"
        return out
    own = [s for s in hits if s["by"] == "company"]
    if not own:
        out["fail"] = "only in our own notes, not the company's words"
        return out
    out["ok"] = True
    if own[0]["url"] != url:
        out["u_given"], out["u"] = url, own[0]["url"]
    return out


def answer_items(got) -> list | None:
    """The answer's company entries, or None when it is not the shape asked for."""
    if isinstance(got, dict):
        got = got.get("companies")
    if not isinstance(got, list):
        return None
    return [x for x in got if isinstance(x, dict)]


def check_read(item: dict, sources: list[dict], suite: bool, groups: dict,
               cap: int = 2, suite_cap: int = 4) -> dict:
    """One read of one company, believed only as far as code can check it."""
    flags = []
    main = str(item.get("main") or "").strip().upper()
    if main not in groups:
        flags.append(f"main {main!r} is not a group code" if main else "no main group")
        main = None
    raw = item.get("extra")
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        flags.append("extra was not a list")
        raw = []
    picked, seen = [], set()
    for e in raw:
        if not isinstance(e, dict):
            continue
        g = str(e.get("g") or "").strip().upper()
        if g not in groups:
            flags.append(f"extra {g!r} is not a group code")
            continue
        if g == main:
            flags.append(f"an extra repeated the main group ({g})")
            continue
        if g in seen:
            continue
        seen.add(g)
        picked.append((g, e.get("q"), e.get("u")))
    allowed = suite_cap if suite else cap
    if len(picked) > allowed:
        flags.append(f"over the cap: {len(picked)} extras where {allowed} are allowed; the first {allowed} kept")
        picked = picked[:allowed]
    normed = _normed(sources)
    extras = [{"g": g, **check_quote(q, u, sources, normed)} for g, q, u in picked]
    schools = None
    sch = item.get("schools")
    if isinstance(sch, dict) and (sch.get("q") or sch.get("u")):
        schools = check_quote(sch.get("q"), sch.get("u"), sources, normed)
        if any(groups[x["g"]]["sector"] in SCHOOL_SECTORS for x in extras) or \
                (main and groups[main]["sector"] in SCHOOL_SECTORS):
            flags.append(SCHOOLS_BOTH)
    return {"main": main, "why": _clip(_one_line(item.get("why")), WHY_MAX), "extras": extras,
            "schools": schools, "flags": flags}


SCHOOLS_BOTH = "both a school group and the schools label"


def agree(a: dict | None, b: dict | None) -> dict:
    """The two reads of one company, side by side: what both say, what only one says,
    and what failed its check.

    A COMPANY IN A SCHOOL GROUP AND GIVEN THE SCHOOLS LABEL, by either read, is the
    owner's to settle ("keep the school groups for school products": the label is for
    a horizontal product, the group for a school one - never both). It needs his pick,
    and the label starts unticked."""
    if a is None and b is None:
        status = "not read"
    elif a is None or b is None:
        status = "missing"
    elif a["main"] and a["main"] == b["main"]:
        status = "agree"
    else:
        status = "disagree"
    main = a["main"] if status == "agree" else None
    ok = {r: ({x["g"]: x for x in read["extras"] if x["ok"]} if read else {}) for r, read in (("A", a), ("B", b))}
    both = [g for g in ok["A"] if g in ok["B"] and g != main]
    one = [(g, "A") for g in ok["A"] if g not in ok["B"] and g != main] + \
          [(g, "B") for g in ok["B"] if g not in ok["A"] and g != main]
    failed = []
    for r, read in (("A", a), ("B", b)):
        for x in (read or {}).get("extras") or []:
            if not x["ok"]:
                failed.append({"read": r, "what": "extra", "g": x["g"], "q": x["q"], "u": x["u"], "fail": x["fail"]})
        s = (read or {}).get("schools")
        if s and not s["ok"]:
            failed.append({"read": r, "what": "schools", "g": "", "q": s["q"], "u": s["u"], "fail": s["fail"]})
    sch = {r: (read or {}).get("schools") for r, read in (("A", a), ("B", b))}
    sch_ok = [r for r in ("A", "B") if sch[r] and sch[r]["ok"]]
    both_school = any(SCHOOLS_BOTH in (read or {}).get("flags", []) for read in (a, b))
    return {"status": status, "main": main,
            "extras": [{"g": g, "a": ok["A"][g], "b": ok["B"][g]} for g in both],
            "one_read": [{"g": g, "read": r, "x": ok[r][g]} for g, r in one],
            "failed": failed,
            "schools": ("agree" if len(sch_ok) == 2 else "one" if sch_ok else ""),
            "schools_quotes": {r: sch[r] for r in sch_ok},
            "schools_conflict": both_school,
            "needs_pick": status not in ("agree", "not read") or bool(failed) or both_school}


ALSO_STATUSES = ("not confirmed", "one read", "split", "collapses into the main", "confirmed")


def confirm_also(c: dict, a: dict | None, b: dict | None, targets: dict) -> list[dict]:
    """Each extra on file today: did both reads, on their own, give it ONE new home?

    "confirmed" only when both reads name the SAME sub-group drawing from that old pair
    as a checked extra, and that code is recorded as its new home. Both reads putting
    the company's MAIN group there - the same main, so the company's agreed one - is
    "collapses into the main": kept, it would file the company twice in one place. The
    reads naming different sub-groups (two different mains there included: no main is
    agreed to collapse into) or one as main, one as extra, is "split". One read placing
    it there is "one read"; neither, "not confirmed". Only "confirmed" lands by default,
    and through its new home's extra box (defaults())."""
    out = []
    for e in c.get("also") or []:
        old = f"{e.get('sector')} / {e.get('category')}"
        t = targets.get(old, set())
        hits, ext, as_main = {}, {}, {}
        for r, read in (("A", a), ("B", b)):
            read = read or {"main": None, "extras": []}
            as_main[r] = bool(read["main"] and read["main"] in t)
            ext[r] = [x for x in read["extras"] if x["ok"] and x["g"] in t]
            hits[r] = ([{"g": read["main"], "as": "main", "q": "", "u": ""}] if as_main[r] else []) + \
                      [{"g": x["g"], "as": "extra", "q": x["q"], "u": x["u"]} for x in ext[r]]
        common = [x["g"] for x in ext["A"] if x["g"] in {y["g"] for y in ext["B"]}]
        n = sum(1 for r in ("A", "B") if hits[r])
        status = ("confirmed" if common else
                  "collapses into the main" if as_main["A"] and as_main["B"] and a["main"] == b["main"] else
                  "split" if n == 2 else "one read" if n == 1 else "not confirmed")
        out.append({"old": old, "status": status, "code": common[0] if common else None,
                    "a": hits["A"], "b": hits["B"]})
    return out


def defaults(row: dict) -> dict | None:
    """What lands if the owner changes nothing: the sheet's ticks, and the migration's
    starting point (results.json carries it on every company), from one function.

    None for a company neither read answered for: nothing about it was read, so the
    migration leaves it exactly as it is. Otherwise {main, extra, schools, also, takes_over}:
      main     the code both reads agree on, or None (held until he picks)
      extra    {code: bool}: both reads found it with a checked quote, and the main
               is agreed. NOTHING OF A HELD COMPANY STARTS TICKED: its extras land
               only with the main he picks ("nothing lands until you pick").
      schools  both reads quoted it, neither also put the company in a school group,
               and the main is agreed
      also     {old pair: bool}: an extra on file with a box of its own - every one
               not confirmed - starting unticked (his also_keep lands it)
      takes_over  {old pair: code}: an extra on file "confirmed" by both reads. NOT
               A CHOICE OF ITS OWN (review 2026-12-15): its new home is an agreed
               extra, and extra[code] - that box, his extra_on/extra_off for it -
               decides both; a second box for the same sub-group would let his
               answers untick one and keep the other. It cannot lack that extra
               (both reads gave the code as a checked extra, which is what agree()
               lists), but if it ever did it would keep a box of its own in `also`,
               ticked where the main is agreed, never vanish."""
    v = row["v"]
    if v["status"] == "not read":
        return None
    on = bool(v["main"])
    extra = {x["g"]: on for x in v["extras"]}
    extra.update({x["g"]: False for x in v["one_read"]})
    agreed = {x["g"] for x in v["extras"]}
    takes = {e["old"]: e["code"] for e in row["also"] if e["status"] == "confirmed" and e["code"] in agreed}
    return {"main": v["main"], "extra": extra,
            "schools": on and v["schools"] == "agree" and not v.get("schools_conflict"),
            "also": {e["old"]: on and e["status"] == "confirmed" for e in row["also"] if e["old"] not in takes},
            "takes_over": takes}


# ------------------------------------------------------------------ asking

class Guard:
    """Before every call: would this call's ceiling take the pass past --max-usd?
    What this process spent (llm.spent, from where this pass began) and what earlier
    runs into the same --out spent (its ledger) both count."""

    def __init__(self, max_usd: float, prior: float = 0.0):
        self.max_usd, self.prior = float(max_usd), float(prior)
        self.base = llm.spent()[1]
        self.stopped = ""

    def spent(self) -> float:
        return self.prior + max(0.0, llm.spent()[1] - self.base)

    def room(self, est: float) -> str:
        if self.stopped:
            return self.stopped
        if self.spent() + est > self.max_usd:
            return (f"${self.spent():.2f} spent; the next call could cost up to ${est:.2f}, past the "
                    f"--max-usd of ${self.max_usd:.2f}")
        return ""


def ledger_total(out: pathlib.Path) -> float:
    f = pathlib.Path(out) / "ledger.jsonl"
    total = 0.0
    if f.exists():
        for ln in f.read_text().splitlines():
            try:
                usd = float(json.loads(ln).get("usd") or 0)
            except (ValueError, AttributeError, TypeError):
                continue
            if math.isfinite(usd) and usd > 0:
                total += usd
    return total


def _append(f: pathlib.Path, row: dict) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def key_of(k, keys) -> str | None:
    """The batch key an answer's "k" means: "c07", also written "c7" or " C07 "."""
    m = re.fullmatch(r"\s*[cC]0*(\d+)\s*", str(k or ""))
    k = f"c{int(m.group(1)):02d}" if m else None
    return k if k in keys else None


def answered(got, keys: dict) -> dict | None:
    """{key: item} for the batch's companies the answer covers (first entry for a key
    wins), or None when the answer is not the shape asked for."""
    items = answer_items(got)
    if items is None:
        return None
    out: dict = {}
    for it in items:
        k = key_of(it.get("k"), keys)
        if k and k not in out:
            out[k] = dict(it, k=k)
    return out


def ask_batch(p: dict, b: dict, out: pathlib.Path, guard: Guard) -> str:
    """'ok' (answered for every company and cached), 'short' (some companies left out
    after a second ask for them; what came is cached, the rest is asked again on the
    next run), 'failed' (unreadable twice, nothing cached) or 'stopped'.

    A SHORT ANSWER IS NOT AN ANSWER for the companies it leaves out: an answer is
    counted against the batch's own keys, and the second ask carries only the
    companies the first did not answer for (the same read, its own batch: still blind).
    A batch an earlier run left short starts from what that run cached.

    EACH COMPANY KEEPS THE TEXT IT WAS ASKED WITH: the row's `sent` is this run's text
    only for the companies this run asked; one an earlier run answered keeps the text
    that run gave it (a write-up refreshed between the runs must not void the quotes it
    gave), on the stopped path too (review 2026-12-15)."""
    prior = cached(out, b) or {}
    got_by = {k: it for k, it in (answered(prior.get("answer"), b["keys"]) or {}).items()}
    prior_sent = prior.get("sent") if isinstance(prior.get("sent"), dict) else {}
    asked: set = set()
    usd_all = float(prior.get("usd") or 0)
    stopped = False
    for attempt in (1, 2):
        rest = [r for r in b["rows"] if r["k"] not in got_by]
        if not rest:
            break
        user = b["user"] if len(rest) == len(b["rows"]) else user_prompt(rest)
        mt = max_tokens_for(len(rest))
        if attempt == 2 and llm.LAST_STOP == "max_tokens":
            mt = llm.MAX_OUTPUT          # the answer ran out of room: the retry gets the most there is
        why = guard.room(ceiling(p["system"], user, mt))
        if why:
            guard.stopped, stopped = why, True
            break
        calls0, usd0 = llm.spent()
        try:
            got = llm.ask(p["system"], user, f"{KIND}-{b['read'].lower()}", thinking=False,
                          model=MODEL, max_tokens=mt)
        except llm.Refused as exc:
            guard.stopped, stopped = f"llm.py refused the call: {exc}", True
            break
        asked |= {b["keys"][r["k"]] for r in rest}
        calls1, usd1 = llm.spent()
        usd = max(0.0, usd1 - usd0)
        usd_all += usd
        items = answered(got, {r["k"]: 1 for r in rest})
        if calls1 > calls0:
            _append(pathlib.Path(out) / "ledger.jsonl",
                    {"at": _now(), "read": b["read"], "batch": b["n"], "attempt": attempt,
                     "asked": len(rest), "answered": len(items or {}),
                     "usd": round(usd, 6), "ok": items is not None})
        elif got is None:
            guard.stopped, stopped = ("the model did not answer and nothing was billed (no key, no credit or "
                                      "no network: the line above says what the API said); stopped so "
                                      "nothing is asked again in a loop"), True
            break
        for k, it in (items or {}).items():
            got_by.setdefault(k, it)
    if not got_by:
        return "stopped" if stopped else "failed"
    missing = [cid for k, cid in b["keys"].items() if k not in got_by]
    f = cache_path(out, b)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"read": b["read"], "batch": b["n"], "members": b["members"], "prompt": b["prompt"],
                             "at": _now(), "usd": round(usd_all, 6), "model": MODEL, "keys": b["keys"],
                             "missing": missing,
                             "sent": {cid: p["sent"][cid] if cid in asked or cid not in prior_sent
                                      else prior_sent[cid] for cid in b["ids"]},
                             "answer": {"companies": list(got_by.values())}}, ensure_ascii=False))
    return "stopped" if stopped else "short" if missing else "ok"


# ------------------------------------------------------------------ results

def load_cache(out: pathlib.Path) -> list[dict]:
    rows = []
    for f in sorted((pathlib.Path(out) / "cache").glob("*.json")):
        try:
            rows.append(json.loads(f.read_text()))
        except (OSError, ValueError):
            continue
    return rows


def assemble(cache: list[dict], companies: list[dict], doc: dict, planned: dict | None = None,
             status: dict | None = None) -> dict:
    """Every cached read, checked; the two reads of each company compared.

    ONLY READS ASKED UNDER TODAY'S PROMPT COUNT: a cached batch asked under another
    version of the groups (its codes meant other sub-groups) is set aside and counted,
    never re-mapped. `planned` is the plan's {"order": ids, "later": ids, "added": ids}:
    every company in it is a row, read or not - a company the run never reached (a
    failed or short batch, a stop, a --limit) is "not read", with the reason, and so is
    one added to companies.json since the last run froze the plan ("added": the next
    --run reads it in a batch of its own; "later": the waves already frozen). `status`
    is the last run's {failed_batches, stopped}, for those reasons."""
    groups = groups_of(doc)
    cap, suite_cap, suites = cap_of()
    prompt = prompt_hash(system_prompt(doc))
    by_id = {c["id"]: c for c in companies}
    reads: dict = {"A": {}, "B": {}}
    set_aside = 0
    for row in sorted(cache, key=lambda r: r.get("at") or ""):
        if row.get("prompt") != prompt or row.get("read") not in reads:
            set_aside += 1
            continue
        keys, sent = row.get("keys") or {}, row.get("sent") or {}
        for k, it in (answered(row.get("answer"), keys) or {}).items():
            cid = keys[k]
            if cid in sent:
                reads[row["read"]][cid] = check_read(it, sent[cid], cid in suites, groups, cap, suite_cap)
    targets = old_targets(groups, doc)
    status = status or {}
    why_not: dict = {}
    for fb in status.get("failed_batches") or []:
        for cid in fb.get("missing") or fb.get("ids") or []:
            why_not.setdefault(cid, f"read {fb.get('read')}: {fb.get('why')}")
    planned = planned or {}
    added = set(planned.get("added") or [])
    ids = set(reads["A"]) | set(reads["B"]) | {i for i in planned.get("order") or [] if i in by_id} | added
    rows = []
    for cid in sorted(ids, key=lambda i: ((by_id.get(i) or {}).get("name") or i).lower()):
        if cid not in by_id:
            continue                    # gone from companies.json since it was read: nothing to place
        c = by_id[cid]
        a, b = reads["A"].get(cid), reads["B"].get(cid)
        row = {"id": cid, "name": c.get("name") or cid, "website": c.get("website") or "",
               "now": f"{c.get('sector')} / {c.get('category')}",
               "also_now": [f"{e.get('sector')} / {e.get('category')}" for e in c.get("also") or []],
               "suite": cid in suites, "a": a, "b": b, "v": agree(a, b),
               "also": confirm_also(c, a, b, targets) if (a or b) else []}
        if row["v"]["status"] == "not read":
            row["unread"] = ("added to companies.json since this pass's last run: the next --run into this "
                             "folder reads it in a batch of its own" if cid in added else why_not.get(cid) or
                             (f"the run stopped before its batch: {status['stopped']}" if status.get("stopped")
                              else "not asked yet"))
        row["defaults"] = defaults(row)
        rows.append(row)
    s = summary(rows, groups)
    s["set_aside_batches"] = set_aside
    if planned.get("later") or added:
        s["added_after_freeze"] = len({i for i in planned.get("later") or [] if i in by_id} | added)
    gone = [i for i in planned.get("order") or [] if i not in by_id]
    if gone:
        s["gone_after_freeze"] = len(gone)
    return {"rows": rows, "summary": s, "prompt": prompt}


def summary(rows: list[dict], groups: dict) -> dict:
    s = collections.Counter()
    for r in rows:
        v = r["v"]
        s["planned"] += 1
        if v["status"] == "not read":
            s["not_read"] += 1
            continue
        s["read"] += 1
        s["both_read"] += r["a"] is not None and r["b"] is not None
        s[f"main_{v['status']}"] += 1
        s["needs_pick"] += v["needs_pick"]
        s["failed_quote_companies"] += bool(v["failed"])
        s["failed_quotes"] += len(v["failed"])
        s["extras_agreed"] += len(v["extras"])
        s["extras_one_read"] += len(v["one_read"])
        s["schools_agreed"] += v["schools"] == "agree"
        s["schools_one_read"] += v["schools"] == "one"
        s["schools_and_school_group"] += bool(v.get("schools_conflict"))
        for e in r["also"]:
            s[f"also_{e['status'].replace(' ', '_')}"] += 1
        if v["main"]:
            old_sector = r["now"].split(" / ")[0]
            if groups[v["main"]]["sector"] not in (old_sector, RENAMED.get(old_sector)):
                s["change_group"] += 1
    return dict(s)


RENAMED = {"Courts & Justice": "Courts, Corrections & Justice"}


# ------------------------------------------------------------------ the review sheet

def _e(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def _gname(groups: dict, code: str | None) -> str:
    g = groups.get(code or "")
    return f"{g['sector']} / {g['name']}" if g else "no group"


def _quote(x: dict | None, read: str = "") -> str:
    if not x:
        return ""
    tag = f'<b class="rd">{_e(read)}</b> ' if read else ""
    moved = (f' <span class="mute">(it named {_e(x["u_given"])})</span>' if x.get("u_given") else "")
    bad = f' <span class="bad">{_e(x["fail"])}</span>' if x.get("fail") else ""
    return (f'<div class="q">{tag}<q>{_e(x.get("q"))}</q><span class="u">{_e(x.get("u"))}</span>'
            f'{moved}{bad}</div>')


def _box(a: str, k: str, on: bool, label: str, g: str = "") -> str:
    """A tick box. data-d is its default (what lands if he changes nothing); data-g is
    the sub-group it files the company under, where it names one (the cap counts them)."""
    gattr = f' data-g="{_e(g)}"' if g else ""
    return (f'<label class="tk"><input type="checkbox" data-a="{_e(a)}" data-k="{_e(k)}"{gattr} '
            f'data-d="{1 if on else 0}"{" checked" if on else ""}> {label}</label>')


def _read_col(groups: dict, r: dict | None, name: str) -> str:
    if not r:
        return f'<div class="col"><h4>Read {name}</h4><p class="bad">no answer</p></div>'
    ex = "".join(f'<li>{_e(_gname(groups, x["g"]))}{_quote(x)}</li>' for x in r["extras"])
    sch = f'<p class="small">Sells to: schools{_quote(r["schools"])}</p>' if r["schools"] else ""
    fl = "".join(f'<li class="bad">{_e(f)}</li>' for f in r["flags"])
    return (f'<div class="col"><h4>Read {name}</h4><p><b>{_e(_gname(groups, r["main"]))}</b></p>'
            f'<p class="mute small">{_e(r["why"])}</p>'
            + (f'<ul class="ex">{ex}</ul>' if ex else "") + sch
            + (f'<ul class="ex">{fl}</ul>' if fl else "") + "</div>")


def _extra_rows(groups: dict, row: dict, both_only: bool = False) -> str:
    """A company's extra groups and schools label, each a tick box ticked as defaults()
    says. ONE BOX A CHOICE: an agreed company's one-read extras and its schools label
    have sections of their own, so its row under the agreed groups (both_only) shows
    only what both found."""
    v, cid, out = row["v"], row["id"], []
    d = row["defaults"] or {"extra": {}, "schools": False}
    for x in v["extras"]:
        # A confirmed extra on file rides on this box: noted here, no box of its own.
        over = "".join(f' <span class="tag ok">takes over {_e(o)}</span>'
                       for o, g in (d.get("takes_over") or {}).items() if g == x["g"])
        out.append(f'<div class="xr">{_box("extra", cid + "|" + x["g"], d["extra"][x["g"]], "also " + _e(_gname(groups, x["g"])), x["g"])}'
                   f'{over}{_quote(x["a"], "A")}{_quote(x["b"], "B")}</div>')
    for x in [] if both_only else v["one_read"]:
        out.append(f'<div class="xr one">{_box("extra", cid + "|" + x["g"], d["extra"][x["g"]], "also " + _e(_gname(groups, x["g"])), x["g"])}'
                   f' <span class="tag">read {x["read"]} only</span>{_quote(x["x"])}</div>')
    if v["schools"] and not both_only:
        on = d["schools"]
        qs = "".join(_quote(q, r) for r, q in v["schools_quotes"].items())
        tag = ("" if v["schools"] == "agree" else f'read {"".join(v["schools_quotes"])} only')
        if v.get("schools_conflict"):
            tag = (tag + " · " if tag else "") + "also put in a school group"
        out.append(f'<div class="xr{"" if on else " one"}">{_box("schools", cid, on, "Sells to: schools label")}'
                   + (f' <span class="tag">{_e(tag)}</span>' if tag else "") + f"{qs}</div>")
    return "".join(out)


def _over(cid: str) -> str:
    return f'<p class="bad small" data-over="{_e(cid)}" hidden>More extras ticked than the cap allows.</p>'


def _pick_card(groups: dict, row: dict, suite_cap: int) -> str:
    v, cid = row["v"], row["id"]
    opts = [("hold", "Hold: decide later")]
    for r in ("a", "b"):
        m = (row[r] or {}).get("main")
        if m and m not in [o[0] for o in opts]:
            opts.append((m, f"Read {r.upper()}: {_gname(groups, m)}"))
    opts.append(("other", "Another group"))
    radios = "".join(f'<label class="opt"><input type="radio" name="pick-{_e(cid)}" data-a="pick" '
                     f'data-k="{_e(cid)}" value="{_e(val)}"{" checked" if val == "hold" else ""}> {_e(lab)}</label>'
                     for val, lab in opts)
    whys = [{"disagree": "the reads split on the main group", "missing": "one read gave no answer"}.get(v["status"], "")]
    whys += ["a quote failed its check"] if v["failed"] else []
    whys += ["put in a school group and given the schools label"] if v.get("schools_conflict") else []
    why = "; ".join(w for w in whys if w)
    fails = "".join(f'<li class="bad">Read {f["read"]} {_e(f["what"])} '
                    f'{_e(_gname(groups, f["g"]) if f["g"] else "")}: {_e(f["fail"])}</li>' for f in v["failed"])
    agreed_main = (f'<p>Both reads: <b>{_e(_gname(groups, v["main"]))}</b></p>' if v["main"] else
                   '<p class="small mute">Nothing of this company is ticked: tick its extra groups to land them '
                   'with the main group you pick.</p>')
    pick = (f'<div class="opts" role="radiogroup" aria-label="Main group for {_e(row["name"])}">{radios}'
            f'<span class="other" data-other="{_e(cid)}"></span></div>' if not v["main"] else
            _box("hold", cid, True, "Land the main group both reads agree on"))
    return (f'<article class="card" id="co-{_e(cid)}"><h3>{_e(row["name"])}</h3>'
            f'<p class="mute small">{_e(row["website"])} · filed today under {_e(row["now"])}'
            + (f" · a suite (up to {suite_cap} extras)" if row["suite"] else "") + f' · {_e(why)}</p>'
            + agreed_main
            + f'<div class="cols">{_read_col(groups, row["a"], "A")}{_read_col(groups, row["b"], "B")}</div>'
            + (f'<ul class="ex">{fails}</ul>' if fails else "")
            + f'<div class="pick">{pick}</div>{_extra_rows(groups, row)}{_over(cid)}</article>')


def _agreed_row(groups: dict, row: dict) -> str:
    v, cid = row["v"], row["id"]
    g = groups[v["main"]]
    moved = row["now"] != f"{g['sector']} / {g['name']}"
    whys = " · ".join(f"{r.upper()}: {row[r]['why']}" for r in ("a", "b") if row[r] and row[r]["why"])
    return (f'<div class="row" id="co-{_e(cid)}">'
            + _box("hold", cid, True, f'<b>{_e(row["name"])}</b>')
            + f'<span class="mute small"> {"from " + _e(row["now"]) if moved else "stays"}'
            + (" · suite" if row["suite"] else "") + f'</span>'
            + f'<p class="small mute why">{_e(whys)}</p>{_extra_rows(groups, row, both_only=True)}{_over(cid)}</div>')


ALSO_CLASS = {"confirmed": "ok", "collapses into the main": "warn", "split": "warn", "one read": "warn",
              "not confirmed": "bad"}


def _also_row(groups: dict, row: dict, e: dict) -> str:
    d = row["defaults"] or {}
    on = d.get("also", {}).get(e["old"], False)
    found = "".join(f'<div class="q"><b class="rd">{r.upper()}</b> as {_e(h["as"])}: {_e(_gname(groups, h["g"]))}'
                    + (f' <q>{_e(h["q"])}</q><span class="u">{_e(h["u"])}</span>' if h["q"] else "") + "</div>"
                    for r in ("a", "b") for h in e[r])
    home = f' <span class="small">now {_e(_gname(groups, e["code"]))}</span>' if e.get("code") else ""
    held = ' <span class="tag">held with the company</span>' if not row["v"]["main"] else ""
    if e["old"] in (d.get("takes_over") or {}):
        # No box: the extra group it became decides it (defaults()), one box a choice.
        return (f'<div class="row"><b>{_e(row["name"])}</b> also under {_e(e["old"])}'
                f' <span class="tag {ALSO_CLASS[e["status"]]}">{_e(e["status"])}</span>{home}{held}'
                f'<p class="small mute why">No box here: it lands with the box for that extra group on '
                f'<a href="#co-{_e(row["id"])}">the company\'s row</a>, marked "takes over".</p>{found}</div>')
    return (f'<div class="row">{_box("also", row["id"] + "|" + e["old"], on, "<b>" + _e(row["name"]) + "</b> also under " + _e(e["old"]), e.get("code") or "")}'
            f' <span class="tag {ALSO_CLASS[e["status"]]}">{_e(e["status"])}</span>{home}{held}{found}</div>')


CSS = """
:root{--bg:#f3f4f6;--card:#ffffff;--ink:#16181c;--mute:#596069;--line:#d5d9de;--ok:#1d6b46;--bad:#a1261c;--warn:#8a5a00;--hot:#c2410c;--chip:#eceef1}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#121417;--card:#1b1e22;--ink:#e9ebee;--mute:#9ba2ab;--line:#2e3237;--ok:#71d3a3;--bad:#f2918a;--warn:#f0c062;--hot:#ff8b4d;--chip:#24282d}}
:root[data-theme="dark"]{--bg:#121417;--card:#1b1e22;--ink:#e9ebee;--mute:#9ba2ab;--line:#2e3237;--ok:#71d3a3;--bad:#f2918a;--warn:#f0c062;--hot:#ff8b4d;--chip:#24282d}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 Archivo,system-ui,-apple-system,"Segoe UI",sans-serif;overflow-x:clip}
.wrap{max-width:1100px;margin:0 auto;padding:28px max(3vw,14px) 140px;overflow-wrap:anywhere}
h1{font-size:clamp(28px,4.2vw,44px);line-height:1.05;margin:0 0 10px;font-weight:800}
h2{font-size:24px;line-height:1.15;margin:40px 0 8px;font-weight:800}
h3{font-size:18px;margin:0 0 4px}h4{margin:0 0 4px;font-size:14px;color:var(--mute)}
p{max-width:72ch;margin:6px 0}.mute{color:var(--mute)}.small{font-size:13px}
.nums{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:18px 0}
.num{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px}
.num b{display:block;font-size:30px;font-variant-numeric:tabular-nums;line-height:1.1}
.num span{font-size:13px;color:var(--mute)}.num.hot b{color:var(--hot)}
.scroll{display:flex;gap:14px;overflow-x:auto;padding:6px 0;font-size:14px}.scroll a{flex:none;color:var(--ink)}
.card,.row,details{background:var(--card);border:1px solid var(--line);border-radius:10px}
.card{padding:14px;margin:10px 0}.row{padding:10px 12px;margin:6px 0}
details{margin:8px 0}summary{cursor:pointer;padding:12px 14px;font-weight:700}
details>div{padding:0 12px 10px}details details{margin:6px 0}
.cols{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:12px;margin:8px 0}
.col{border:1px solid var(--line);border-radius:8px;padding:10px}
.ex{margin:4px 0;padding-left:18px;font-size:14px}
.q{font-size:14px;color:var(--mute);border-left:3px solid var(--line);padding-left:8px;margin:4px 0;overflow-wrap:anywhere}
.q q{color:var(--ink)}.u{display:block;font-size:12px;overflow-wrap:anywhere}
.rd{color:var(--ink)}.bad{color:var(--bad)}.ok{color:var(--ok)}.warn{color:var(--warn)}
.tag{font-size:12px;padding:1px 7px;border-radius:9px;background:var(--chip);white-space:nowrap}
.xr{margin:6px 0 0 26px}.why{margin:2px 0 0 26px}
.opts{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0}
.opt,.tk{display:inline-flex;align-items:center;gap:6px;min-height:36px;cursor:pointer}
.opt{border:1px solid var(--line);border-radius:7px;padding:4px 10px;font-size:14px}
input[type=checkbox],input[type=radio]{width:20px;height:20px;accent-color:var(--hot)}
select{font:inherit;font-size:16px;max-width:100%;padding:6px;border:1px solid var(--line);border-radius:7px;background:var(--card);color:var(--ink)}
textarea{width:100%;min-height:140px;font:13px/1.4 ui-monospace,Menlo,monospace;background:var(--card);color:var(--ink);border:1px solid var(--line);border-radius:8px;padding:10px}
.foot{position:fixed;left:0;right:0;bottom:0;background:var(--card);border-top:1px solid var(--line);padding:10px max(3vw,14px) calc(10px + env(safe-area-inset-bottom,0px));display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap}
button{font:inherit;font-weight:700;border:0;border-radius:8px;padding:10px 16px;min-height:44px;cursor:pointer;background:var(--ink);color:var(--bg)}
button:focus-visible,input:focus-visible,summary:focus-visible,select:focus-visible{outline:2px solid var(--hot);outline-offset:2px}
@media(max-width:640px){.cols{grid-template-columns:minmax(0,1fr)}.xr,.why{margin-left:0}}
"""

JS = r"""
{
const $$ = (s) => Array.from(document.querySelectorAll(s));
const hasDoc = typeof document !== 'undefined' && !!document.getElementById;
const metaEl = hasDoc ? document.getElementById('meta') : null;
const meta = metaEl ? JSON.parse(metaEl.textContent) : {run: '', scheme: '', cap: 2, suite_cap: 4, suites: []};
const KEY = 'groups-sheet:' + meta.run;
const S = {};
function setChoice(S, a, k, v, d) { const key = a + ':' + k; if (v === d) delete S[key]; else S[key] = v; return S; }
function answersOf(S, meta) {
  const out = {sheet: 'groups', run: meta.run, scheme: meta.scheme};
  const two = {extra: ['extra_off', 'extra_on'], schools: ['schools_off', 'schools_on'], also: ['also_drop', 'also_keep']};
  for (const key of Object.keys(S).sort()) {
    const i = key.indexOf(':'), a = key.slice(0, i), k = key.slice(i + 1), v = S[key];
    if (a === 'pick') { (out.pick = out.pick || {})[k] = v; continue; }
    const f = a === 'hold' ? 'hold' : (two[a] ? two[a][v ? 1 : 0] : '');
    if (f) (out[f] = out[f] || []).push(k);
  }
  out.changes = Object.keys(S).length;
  return out;
}
function overCap(meta, boxes) {
  // Every ticked extra AND every kept extra on file counts; two boxes naming one sub-group count once.
  const n = {};
  for (const b of boxes) {
    if (!b.checked || (b.dataset.a !== 'extra' && b.dataset.a !== 'also')) continue;
    const k = String(b.dataset.k), id = k.split('|')[0];
    (n[id] = n[id] || new Set()).add(b.dataset.g || k);
  }
  return Object.keys(n).filter((id) => n[id].size > ((meta.suites || []).includes(id) ? meta.suite_cap : meta.cap)).sort();
}
globalThis.groupsSheet = {setChoice, answersOf, overCap};
function save() { try { localStorage.setItem(KEY, JSON.stringify(S)); } catch (e) { /* no storage: answers still copy */ } }
function load() { try { return JSON.parse(localStorage.getItem(KEY) || '{}') || {}; } catch (e) { return {}; } }
function otherBox(k) {
  const box = $$('[data-other]').find((el) => el.dataset.other === k);
  if (!box) return null;
  let sel = box.querySelector('select');
  if (!sel) {
    sel = document.createElement('select');
    sel.dataset.a = 'pick'; sel.dataset.k = k; sel.setAttribute('aria-label', 'Choose a group');
    const tpl = document.getElementById('opts');
    if (tpl) sel.innerHTML = tpl.innerHTML;
    box.appendChild(sel);
  }
  box.hidden = false;
  return sel;
}
function paint() {
  const ans = answersOf(S, meta);
  const out = document.getElementById('out');
  if (out) out.value = JSON.stringify(ans);
  const over = overCap(meta, $$('input[data-a]'));
  const t = document.getElementById('tally');
  if (t) t.textContent = ans.changes + (ans.changes === 1 ? ' change' : ' changes') + ' from the defaults'
    + (over.length ? ' · over the cap: ' + over.join(', ') : '');
  for (const el of $$('[data-over]')) el.hidden = !over.includes(el.dataset.over);
}
function onChange(e) {
  const el = e.target;
  if (!el || !el.dataset || !el.dataset.a) return;
  const a = el.dataset.a, k = el.dataset.k;
  if (a === 'pick') {
    if (el.tagName === 'SELECT') setChoice(S, 'pick', k, el.value || 'hold', 'hold');
    else if (el.value === 'other') { const sel = otherBox(k); setChoice(S, 'pick', k, (sel && sel.value) || 'hold', 'hold'); }
    else { const box = $$('[data-other]').find((b) => b.dataset.other === k); if (box) box.hidden = true; setChoice(S, 'pick', k, el.value, 'hold'); }
  } else setChoice(S, a, k, el.checked, el.dataset.d === '1');
  save(); paint();
}
function restore() {
  Object.assign(S, load());
  for (const el of $$('input[data-a]')) {
    const key = el.dataset.a + ':' + el.dataset.k;
    if (!(key in S)) continue;
    if (el.dataset.a !== 'pick') { el.checked = !!S[key]; continue; }
    const radios = $$('input[data-a="pick"]').filter((r) => r.dataset.k === el.dataset.k);
    if (el.value === S[key]) el.checked = true;
    else if (el.value === 'other' && !radios.some((r) => r.value === S[key])) { el.checked = true; const sel = otherBox(el.dataset.k); if (sel) sel.value = S[key]; }
  }
}
if (hasDoc) {
  document.addEventListener('change', onChange);
  const btn = document.getElementById('copy');
  if (btn) btn.addEventListener('click', async () => {
    const out = document.getElementById('out');
    try { await navigator.clipboard.writeText(out.value); btn.textContent = 'Copied'; }
    catch (e) { out.focus(); out.select(); btn.textContent = 'Selected: copy it'; }
    setTimeout(() => { btn.textContent = 'Copy my answers'; }, 2000);
  });
  restore(); paint();
}
}
"""


def _json_for_script(obj) -> str:
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))


def scheme_hash(doc: dict) -> str:
    """groups_proposed.json as one hash: the sheet's answers carry it, so the migration
    can refuse answers given against another version of the groups."""
    return hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()[:10]


def sheet(results: dict, doc: dict, run_id: str) -> str:
    """The review sheet: one self-contained page the integrator publishes as a private
    artifact. No doctype, html, head or body of its own; a <title> first; CSS and JS
    inline; nothing fetched but the Google Fonts stylesheet. Every tick box starts as
    defaults() says (data-d), and the answers it copies are only his changes from them."""
    groups = groups_of(doc)
    cap, suite_cap, suites = cap_of()
    rows, s = results["rows"], results["summary"]
    picks = sorted((r for r in rows if r["v"]["needs_pick"]),
                   key=lambda r: ({"disagree": 0, "agree": 1, "missing": 2}[r["v"]["status"]], r["name"].lower()))
    agreed = [r for r in rows if r["v"]["status"] == "agree" and not r["v"]["needs_pick"]]
    unread = [r for r in rows if r["v"]["status"] == "not read"]
    one = [r for r in agreed if r["v"]["one_read"] or r["v"]["schools"] == "one"]
    rank = {st: i for i, st in enumerate(ALSO_STATUSES)}
    also = sorted(((r, e) for r in rows for e in r["also"]),
                  key=lambda re_: (rank[re_[1]["status"]], re_[0]["name"].lower()))
    also_drop = sum(1 for r, e in also if e["old"] not in r["defaults"]["takes_over"]
                    and not r["defaults"]["also"].get(e["old"]))
    planned = len(rows) or 1
    scheme = scheme_hash(doc)

    def num(v, label, hot=False):
        return f'<div class="num{" hot" if hot else ""}"><b>{v:,}</b><span>{_e(label)}</span></div>'

    nums = "".join([
        num(s.get("read", 0), "companies read"),
        num(len(unread), "not read", hot=bool(unread)),
        num(s.get("main_agree", 0), f"main group agreed ({100 * s.get('main_agree', 0) // planned}%)"),
        num(len(picks), "need your pick", hot=True),
        num(s.get("change_group", 0), "agreed moves to another group"),
        num(s.get("extras_agreed", 0), "extra groups both reads found"),
        num(s.get("extras_one_read", 0), "extra groups one read found"),
        num(s.get("failed_quotes", 0), "quotes that failed the check", hot=bool(s.get("failed_quotes"))),
        num(s.get("schools_agreed", 0), "schools labels agreed"),
        num(s.get("also_confirmed", 0), "extras on file confirmed"),
        num(len(also) - s.get("also_confirmed", 0), "extras on file not confirmed"),
    ])
    by_code = collections.defaultdict(list)
    for r in agreed:
        by_code[r["v"]["main"]].append(r)
    sec_html = []
    for sec in doc["sectors"]:
        subs = []
        total = 0
        for g in sec["subgroups"]:
            rs = by_code.get(g["code"], [])
            total += len(rs)
            if not rs:
                continue
            subs.append(f'<details><summary>{_e(g["name"])} <span class="mute">· {len(rs):,}</span></summary>'
                        f'<div><p class="small mute">{_e(g["says"])}</p>'
                        + "".join(_agreed_row(groups, r) for r in rs) + "</div></details>")
        if subs:
            sec_html.append(f'<details><summary>{_e(sec["name"])} <span class="mute">· {total:,} companies</span>'
                            f'</summary><div>{"".join(subs)}</div></details>')
    one_html = "".join(
        f'<div class="row"><b>{_e(r["name"])}</b> <span class="mute small">main: {_e(_gname(groups, r["v"]["main"]))}</span>'
        + "".join(f'<div class="xr one">{_box("extra", r["id"] + "|" + x["g"], r["defaults"]["extra"][x["g"]], "also " + _e(_gname(groups, x["g"])), x["g"])}'
                  f' <span class="tag">read {x["read"]} only</span>{_quote(x["x"])}</div>' for x in r["v"]["one_read"])
        + (f'<div class="xr one">{_box("schools", r["id"], r["defaults"]["schools"], "Sells to: schools label")} '
           f'<span class="tag">read {"".join(r["v"]["schools_quotes"])} only</span>'
           + "".join(_quote(q) for q in r["v"]["schools_quotes"].values()) + "</div>"
           if r["v"]["schools"] == "one" else "")
        + _over(r["id"]) + "</div>" for r in one)
    sch = [r for r in agreed if r["v"]["schools"] == "agree"]
    unread_html = "".join(f'<li><b>{_e(r["name"])}</b> <span class="mute small">{_e(r["unread"])}</span></li>'
                          for r in unread)
    opts = "".join(f'<optgroup label="{_e(sec["name"])}">'
                   + "".join(f'<option value="{_e(g["code"])}">{_e(g["name"])}</option>' for g in sec["subgroups"])
                   + "</optgroup>" for sec in doc["sectors"])
    meta = {"run": run_id, "scheme": scheme, "cap": cap, "suite_cap": suite_cap, "suites": sorted(suites)}
    return f"""<title>Group placements for your OK</title>
<meta name="claude:search" content="A review sheet for a job board's company groups: two blind reads placed every company in the new groups and code checked every quote. The reader unticks agreed placements, picks where the reads split, and copies the choices as text.">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Archivo:wght@400;700;800&display=swap" rel="stylesheet">
<style>{CSS}</style>
<main class="wrap">
<h1>{s.get("main_agree", 0):,} of {len(rows):,} companies placed by two readers who agree</h1>
<p>Two readers that never saw each other's answers placed every company in the groups you approved, from the text we hold on it. Code checked every quote against that text: an extra group or a schools label only counts with the company's own words, found word for word.</p>
<p class="mute">Ticked rows land when you send your answers, and nothing lands before. Agreed placements are ticked: untick what is wrong. Where the readers split on the main group, nothing of that company is ticked and nothing lands until you pick; a quote that failed its check voids only its own extra group. The cap is the main group plus {cap}, and {suite_cap} for the six suites you named.{f" {len(unread):,} companies were not read; they are listed at the end and stay exactly as they are." if unread else ""}</p>
<div class="nums">{nums}</div>
<nav class="scroll"><a href="#pick">Your picks</a><a href="#one">One read only</a><a href="#agreed">Agreed</a><a href="#also">Extras on file</a><a href="#schools">Schools labels</a><a href="#unread">Not read</a><a href="#answers">Your answers</a></nav>
<h2 id="pick">Needs your pick: {len(picks):,}</h2>
<p class="mute">The readers split on the main group, a quote failed its check, a reader put the company in a school group and gave it the schools label, or one reader gave no answer. Both reads side by side. Where they split, the pick starts on Hold and the company's extra groups start unticked; where they agree, the main group is ticked and only the failed quote's extra is void.</p>
{"".join(_pick_card(groups, r, suite_cap) for r in picks) or '<p class="mute">None.</p>'}
<h2 id="one">Extra groups and labels only one read found: {sum(len(r["v"]["one_read"]) + (r["v"]["schools"] == "one") for r in one):,}</h2>
<p class="mute">The main group is agreed; one reader also found these with a checked quote. Unticked: tick the ones that are right.</p>
{one_html or '<p class="mute">None.</p>'}
<h2 id="agreed">Agreed placements by new group: {len(agreed):,}</h2>
<p class="mute">Each company under the sub-group both readers chose, with the extra groups both found. Untick a company to hold its move; untick an extra to drop it.</p>
{"".join(sec_html) or '<p class="mute">None.</p>'}
<h2 id="also">The extras on file today: {len(also):,}</h2>
<p class="mute">Re-read in the same pass. Confirmed means both readers, on their own, named the same new sub-group that takes over that old one as a checked extra. A confirmed one has no box here: it is that extra group, and the extra group's box on the company's row (marked "takes over") decides both, ticked where the main group is agreed. Collapses into the main means both put the company's agreed main group there (kept, it would file the company twice); split means they named different places, two different main groups included. The {also_drop:,} unticked are listed first: the migration drops them unless you tick them.</p>
{"".join(_also_row(groups, r, e) for r, e in also) or '<p class="mute">None.</p>'}
<h2 id="schools">Sells to: schools: {len(sch):,} agreed</h2>
<p class="mute">Horizontal products that list schools or colleges as customers get this label instead of a school group. The agreed ones are ticked here; those one reader found are under One read only, and a company also put in a school group is under Your picks.</p>
{"".join(f'<div class="row">{_box("schools", r["id"], r["defaults"]["schools"], "<b>" + _e(r["name"]) + "</b>")}'
         + "".join(_quote(q, rd) for rd, q in r["v"]["schools_quotes"].items()) + "</div>" for r in sch)
 or '<p class="mute">None.</p>'}
<h2 id="unread">Not read: {len(unread):,}</h2>
<p class="mute">No reader answered for these (a batch that failed or came back short, a run that stopped, or a company added since the last run). Nothing about them changes until a later --run into the same folder reads them; one added since the plan was frozen is read in a batch of its own, so no finished batch is asked again.</p>
{f'<details><summary>{len(unread):,} companies</summary><div><ul class="ex">{unread_html}</ul></div></details>' if unread else '<p class="mute">None.</p>'}
<h2 id="answers">Your answers</h2>
<p>Press Copy and paste the text into the chat. It lists only what you changed from the ticks above; an empty list means every default stands.</p>
<textarea id="out" readonly aria-label="Your answers"></textarea>
</main>
<div class="foot"><span class="small mute" id="tally">0 changes from the defaults</span><button id="copy" type="button">Copy my answers</button></div>
<template id="opts"><option value="">Choose a group</option>{opts}</template>
<script type="application/json" id="meta">{_json_for_script(meta)}</script>
<script>{JS}</script>
"""


# ------------------------------------------------------------------ the command

def out_problem(out) -> str:
    """Why --out may not hold the cache, or "" when it may.

    ANY GIT CHECKOUT, NOT ONLY THIS ONE: the cache holds other companies' page text, and
    every checkout of this repository is one `git add -A` from its public history - the
    admin checkout's data/ as much as this one's. So every folder above --out that is a
    checkout (a .git directory, or a worktree's .git file) must ignore it (`git
    check-ignore`); a checkout git cannot answer for counts as one that does not."""
    p = pathlib.Path(out).expanduser().resolve()
    for d in [p, *p.parents]:
        if not (d / ".git").exists():
            continue
        if d == p:
            return f"--out {p} is a git checkout itself"
        rel = str(p.relative_to(d))
        try:
            ignored = any(subprocess.run(["git", "-C", str(d), "check-ignore", "-q", "--", x],
                                         capture_output=True, timeout=30).returncode == 0
                          for x in (rel, rel + "/"))
        except (OSError, subprocess.SubprocessError):
            ignored = False
        if not ignored:
            return (f"--out {p} is inside the git checkout {d}, which does not ignore it: the cache holds "
                    f"other companies' page text and the repository is public; put it outside any checkout")
    return ""


def run_pass(companies: list[dict], scope: dict, doc: dict, *, out=None, pages=None,
             budget: int = BUDGET, seed: str = SEED, limit: int | None = None,
             mode: str = "dry", max_usd: float | None = None, say=print) -> int:
    """mode: 'dry' (count, ask nothing, write nothing), 'run' or 'sheet'."""
    fz = frozen(out)
    if fz and (fz.get("seed") != seed):
        say(f"  {pathlib.Path(out) / PLAN_FILE} froze seed {fz.get('seed')!r}; that plan is used, not {seed!r}")
    if mode == "sheet":
        cache = load_cache(out)
        if not cache:
            say(f"nothing cached under {out}: run --run first")
            return 1
        try:
            st = json.loads((pathlib.Path(out) / STATUS_FILE).read_text())
        except (OSError, ValueError):
            st = {}
        planned = None
        if fz:
            ids = {c["id"] for c in companies}
            later = [i for w in waves_of(fz) for i in w]
            planned = {"order": fz["order"] + later, "later": later,
                       "added": sorted(ids - set(fz["order"]) - set(later))}
        results = assemble(cache, companies, doc, planned, st)
        _write(out, results, doc, st.get("failed_batches") or [], st.get("stopped") or "")
        say(f"rebuilt {pathlib.Path(out) / 'review.html'} from {len(cache)} cached batch(es)"
            + (f"; {results['summary']['set_aside_batches']} asked under another version of the groups were "
               f"set aside" if results["summary"].get("set_aside_batches") else ""))
        return 0
    p = plan(companies, scope, doc, pages, budget, fz.get("seed", seed) if fz else seed, limit,
             batch=fz.get("batch") if fz else None, order=fz.get("order") if fz else None,
             waves=waves_of(fz) if fz else None)
    later = [i for w in p["waves"] for i in w]
    todo = [b for b in p["batches"] if not done(out, b)]
    c, t = costs(p), costs({**p, "batches": todo})
    over = [b for b in p["batches"] if len(p["system"]) + len(b["user"]) > llm.MAX_INPUT_CHARS]
    say(f"place_groups: {'dry run, nothing asked' if mode == 'dry' else 'run'}")
    say(f"  companies   {len(p['chosen']):,}" + (f"  ({p['with_pages']:,} with stored site pages)" if pages else
                                                  "  (no site pages: --pages DIR adds them)"))
    if fz:
        say(f"  plan        frozen in {pathlib.Path(out) / PLAN_FILE} ({fz.get('made_at')}); "
            f"{len(later):,} added since, read after it in batches of their own"
            + (f" ({len(p['added']):,} new since the last run: {'this run freezes' if mode == 'run' else 'a --run freezes'}"
               f" them as one more)" if p["added"] else "")
            + f"; {len(p['gone']):,} gone since (not sent, nothing re-priced)")
    say(f"  calls       {c['calls']:,} ({len(READS)} blind reads, {p['batch']} companies a call); "
        f"{len(todo):,} not cached")
    say(f"  model       {MODEL}, thinking off; {budget:,} characters a company ({budget * SUITE_SCALE:,} a suite)")
    say(f"  tokens      in ~{c['in_expected']:,} (ceiling {c['in_ceiling']:,}); out ~{c['out_expected']:,} "
        f"(ceiling {c['out_ceiling']:,})")
    say(f"  cost        ~${c['usd_expected']:.2f} expected; ${c['usd_ceiling']:.2f} if every answer ran to "
        f"its max_tokens. Not cached: ~${t['usd_expected']:.2f} (${t['usd_ceiling']:.2f})")
    if over:
        say(f"  REFUSED: {len(over)} batch(es) over llm.py's {llm.MAX_INPUT_CHARS:,}-character prompt cap; "
            f"lower --budget")
        return 1
    if mode == "dry":
        say(f"  a --run needs --out and --max-usd (at most ${MAX_USD:.0f}, counting every run into "
            f"that --out); nothing was written")
        return 0
    if not fz or p["added"]:
        freeze(out, p, fz)              # who is read with whom, for every later run: the first run's order,
        fz = frozen(out)                # and the companies added since as one more wave
    guard = Guard(max_usd, ledger_total(out))
    if guard.prior:
        say(f"  earlier runs into this --out spent ${guard.prior:.2f}; it counts against --max-usd")
    made = failed = short = 0
    fails = []
    for b in todo:
        got = ask_batch(p, b, out, guard)
        if got == "stopped":
            break
        made += 1
        if got == "failed":
            failed += 1
            fails.append({"read": b["read"], "batch": b["n"], "ids": b["ids"],
                          "why": "unreadable twice (llm.LAST_STOP: " + (llm.LAST_STOP or "?") + ")"})
        elif got == "short":
            short += 1
            row = cached(out, b) or {}
            miss = row.get("missing") or []
            fails.append({"read": b["read"], "batch": b["n"], "ids": b["ids"], "missing": miss,
                          "why": f"the answer left out {len(miss)} of {len(b['ids'])} companies, twice"})
    status = {"at": _now(), "failed_batches": fails, "stopped": guard.stopped}
    (pathlib.Path(out) / STATUS_FILE).write_text(json.dumps(status, indent=1))
    results = assemble(load_cache(out), companies, doc, {"order": p["order"] + later, "later": later}, status)
    _write(out, results, doc, fails, guard.stopped)
    this_run = guard.spent() - guard.prior
    say(f"  asked       {made:,} batch(es), ${this_run:.2f} this run, ${guard.spent():.2f} into this --out"
        + (f"; {failed} unreadable twice" if failed else "")
        + (f"; {short} left companies out twice" if short else "")
        + ("; named in results.json and status.json" if failed or short else ""))
    rest = [b for b in todo if not done(out, b)]
    if made and rest:
        say(f"  at this run's rate (${this_run / made:.3f} a batch) the {len(rest):,} batch(es) not cached "
            f"would cost ~${this_run / made * len(rest):.2f}")
    if guard.stopped:
        say(f"  STOPPED     {guard.stopped}")
    s = results["summary"]
    say(f"  read        {s.get('read', 0):,} of {s.get('planned', 0):,} companies ({s.get('not_read', 0):,} not "
        f"read); main agreed {s.get('main_agree', 0):,}, need a pick {s.get('needs_pick', 0):,}; "
        f"{s.get('failed_quotes', 0):,} quote(s) failed"
        + (f"; {s['set_aside_batches']} cached batch(es) asked under another version of the groups set aside"
           if s.get("set_aside_batches") else ""))
    say(f"  wrote       {pathlib.Path(out) / 'results.json'} and {pathlib.Path(out) / 'review.html'}")
    return 0 if not (guard.stopped or failed or short) else 1


RESULTS_NOTES = {
    "defaults": "what lands if the owner changes nothing; null: not read, leave the company exactly as it is",
    "takes_over": "an extra on file both reads confirmed has no box of its own: it lands, or not, with "
                  "defaults.extra[code] and his extra_on / extra_off for 'id|code'; also_keep and also_drop "
                  "never name it",
}


def _write(out, results: dict, doc: dict, fails: list, stopped: str) -> None:
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    read = [r["id"] for r in results["rows"] if r["v"]["status"] != "not read"]
    run_id = hashlib.sha256(json.dumps(read).encode()).hexdigest()[:10]
    (out / "results.json").write_text(json.dumps(
        {"made_at": _now(), "model": MODEL, "run": run_id, "scheme": scheme_hash(doc),
         "prompt": results.get("prompt"), "failed_batches": fails, "stopped": stopped,
         "notes": RESULTS_NOTES,
         "summary": results["summary"], "companies": results["rows"]}, ensure_ascii=False, indent=1))
    (out / "review.html").write_text(sheet(results, doc, run_id))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="count and price; ask nothing (the default)")
    mode.add_argument("--run", action="store_true", help="ask the model (needs --out and --max-usd)")
    mode.add_argument("--sheet-only", dest="sheet_only", action="store_true",
                      help="rebuild --out/review.html and results.json from the cached reads")
    ap.add_argument("--out", type=pathlib.Path, help="the folder for the cache, results.json and review.html")
    ap.add_argument("--pages", type=pathlib.Path,
                    help="a folder of stored site pages, <id>.json each (the admin checkout's data/site_pages)")
    ap.add_argument("--max-usd", dest="max_usd", type=float)
    ap.add_argument("--limit", type=int, help="read only this many companies (a sample), for a trial")
    ap.add_argument("--budget", type=int, default=BUDGET, help="characters of stored text a company")
    ap.add_argument("--seed", default=SEED)
    a = ap.parse_args(argv)
    if a.out and out_problem(a.out):
        ap.error(out_problem(a.out))
    if (a.run or a.sheet_only) and not a.out:
        ap.error("--run and --sheet-only need --out")
    if a.run:
        if a.max_usd is None:
            ap.error("--run needs --max-usd: the most this pass may spend")
        if not math.isfinite(a.max_usd) or a.max_usd <= 0:
            ap.error("--max-usd must be a positive number")
        if a.max_usd > MAX_USD:
            ap.error(f"--max-usd ${a.max_usd:.2f} is over ${MAX_USD:.0f}, the top of the owner's approved range")
        if MODEL not in llm.PRICES:
            ap.error(f"{MODEL} has no price in llm.PRICES, so no dollar cap could bind")
    if a.limit is not None and a.limit <= 0:
        ap.error("--limit must be a positive number")
    if a.budget < 400:
        ap.error("--budget below 400 characters leaves a reader nothing to read")
    if a.pages and not a.pages.is_dir():
        ap.error(f"--pages {a.pages} is not a folder")
    companies = json.loads((DATA / "companies.json").read_text())
    scope_f = DATA / "scope_profiles.json"
    scope = json.loads(scope_f.read_text()) if scope_f.exists() else {}
    doc = load_scheme()
    bad = scheme_problems(doc, json.loads((DATA / "schema.json").read_text()), {c["id"] for c in companies})
    if bad:
        print("groups_proposed.json is not well-formed:\n  " + "\n  ".join(bad), file=sys.stderr)
        return 1
    m = "sheet" if a.sheet_only else "run" if a.run else "dry"
    return run_pass(companies, scope, doc, out=a.out, pages=a.pages, budget=a.budget, seed=a.seed,
                    limit=a.limit, mode=m, max_usd=a.max_usd)


if __name__ == "__main__":
    sys.exit(main())
