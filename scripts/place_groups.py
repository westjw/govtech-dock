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
long name cannot become a group nobody shows.

WHAT A READ IS GIVEN: each company's stored text and nothing else - its name, website,
description (the "exhibited at" tail cut: a conference list is not evidence), our
buyer note and the sells-to-government facts, its write-up, its scope profile, the
quotes those carry from its own pages, and with --pages DIR the text of its stored
site pages (DIR/<id>.json, the about pages fetch_profiles.py keeps; read-only, the
tool runs without them). Trimmed to --budget characters a company, the company's own
pages holding PAGE_SHARE of it when it has any. Every source is a list of LINES and is
marked by "us" (our notes, to understand the company, never quoted) or by "company"
(its own words, with the url they came from). The current filing and the 'also'
entries are NOT given: a reader shown the answer agrees with it for free (CLAUDE.md,
"Council review").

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
found on another of the company's lines than the url it named keeps the url where it
was found (and says so); a quote not found voids that placement and is flagged.

AGREEMENT. The main group agrees when both reads name the same code. An extra is
proposed only when both reads name it with a checked quote. Everything else is for the
owner: a main the reads split on, a failed quote, an extra or a schools label only one
read found. Each existing 'also' entry is confirmed when both reads place the company,
as main or as a checked extra, in a sub-group drawing from that old pair.

MONEY. --dry-run is the default and asks nothing: it prints the calls, the tokens and
the cost (llm.price) at an expected and at a ceiling rate. --run needs --max-usd,
refuses one above MAX_USD (the top of the owner's range) and asks, before EVERY call,
whether that call's ceiling would take this pass past it - what this process has spent
(llm.spent) and what earlier runs into the same --out spent (its ledger). Every
answered batch is cached under --out, so a crash or a re-run never pays for a batch
twice; a batch that comes back unreadable is asked once more, then reported; a call
that comes back with nothing and costs nothing (no key, no credit, no network) stops
the pass so nothing is asked again in a loop.

NOTHING LANDS. Nothing here writes data/: the cache, results.json and review.html go
to --out (refused inside this repository: they hold other companies' page text, and
the repository is public). llm.ask appends its usual line to data/llm_log.jsonl, the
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
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import llm  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PROPOSED = DATA / "groups_proposed.json"

MODEL = llm.DEFAULT_MODEL
KIND = "groups"                 # the spend log's kind: groups-a, groups-b
READS = ("A", "B")
BATCH = 20                      # companies a call
BUDGET = 2000                   # characters of stored text a company (the dry run prices it)
PAGE_SHARE = 0.5                # of the budget kept for the company's own pages, when it has any
PAGES_MAX = 4                   # pages a company
SEED = "groups-2026-12-15"
MAX_USD = 16.0                  # the top of the owner's approved range ($9-16)
CHARS_PER_TOKEN = 3.0           # the ceiling's rate, on the high side (review_roles' convention)
EXPECT_CHARS_PER_TOKEN = 4.0    # the estimate's rate (English runs about 4)
EXPECT_OUT = 110                # tokens an answer, a company, expected
ROOM_BASE, ROOM_EACH = 400, 300  # max_tokens a call: the most a batch's answer may take
MIN_WORDS = 3                   # a page line shorter than this is chrome, not a sentence
CUT_MIN = 60                    # a cut leaving fewer characters than this leaves nothing
QUOTE_MIN = 4                   # characters (spaces aside) a quote must have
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


def cap_of(doc: dict) -> tuple[int, int, set]:
    c = doc.get("cap") or {}
    return int(c.get("extras", 2)), int(c.get("suite_extras", 4)), set(c.get("suites") or [])


def scheme_problems(doc: dict, schema: dict, company_ids: set | None = None) -> list[str]:
    """What is wrong with groups_proposed.json, as sentences; [] when it is well-formed.

    THE COVERAGE RULE: every 'Sector / Category' the live schema holds is accounted
    for - drawn from by some sub-group, retired as a catch-all, or itself a proposed
    pair (so the rule still holds the day the migration makes the new names live)."""
    bad = []
    secs = doc.get("sectors") or []
    if not secs:
        return ["no sectors"]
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
    live = {f"{s['name']} / {c}" for s in schema.get("sectors") or [] for c in s.get("categories") or []}
    for pair in sorted(live - froms - retired - proposed):
        bad.append(f"the live pair {pair!r} goes nowhere: no sub-group draws from it and it is not retired")
    extras, suite_extras, suites = cap_of(doc)
    if (extras, suite_extras) != (2, 4):
        bad.append(f"the cap is ({extras}, {suite_extras}); the owner's is main plus 2, and 5 in all for a suite")
    if len(suites) != 6:
        bad.append(f"{len(suites)} suites named; the owner named six")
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


def site_pages(cid: str, pages_dir: pathlib.Path | None) -> list[dict]:
    """[{url, lines}] of the company's stored about pages, homepage first.

    A LINE REPEATED ON A LATER PAGE IS KEPT ONCE, where it first appeared: a site's menu
    is on every page, and once is enough. A line under MIN_WORDS words goes (menus,
    buttons, names under a photo: fetch_profiles.dechrome's rule), which leaves the
    budget to sentences, where a company says who buys what. The stored file is read,
    never written."""
    if not pages_dir:
        return []
    f = pathlib.Path(pages_dir) / f"{cid}.json"
    try:
        rec = json.loads(f.read_text())
    except (OSError, ValueError):
        return []
    out, seen = [], set()
    for pg in rec.get("about") or []:
        text, url = pg.get("text") or "", pg.get("url") or ""
        if not text or not url:
            continue
        lines = []
        for ln in text.split("\n"):
            ln = _one_line(ln)
            if len(ln.split()) < MIN_WORDS or ln in seen:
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


def evidence(c: dict, scope: dict | None, pages: list[dict], budget: int = BUDGET) -> list[dict]:
    """The sources one company is given: [{url, by, lines}], at most `budget` characters.

    In order: our description, buyer note and write-up (the write-up shorter when the
    company's own pages are there to read), its pages (PAGE_SHARE of the budget, split
    across them, what one page leaves passed to the next), the quotes our write-up and
    scope profile carry from its pages, our scope note. What does not fit is cut."""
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
    add("our description", "us", [_one_line(_TAIL.sub("", c.get("description") or ""))], 300)
    add("our buyer note", "us", [_one_line(c.get("buyer"))], 300)
    add("our write-up", "us", [_one_line(" ".join(prof.get("paragraphs") or []))], 400 if pages else 1000)
    share = int(budget * PAGE_SHARE)
    for i, pg in enumerate(pages):
        share -= add(pg["url"], "company", pg["lines"], share // (len(pages) - i))
    sent_lines = [ln for s in out if s["by"] == "company" for ln in s["lines"]]
    quotes: dict[str, list[str]] = collections.OrderedDict()
    pq = prof.get("quote") or {}
    for url, q in ([(pq.get("url"), pq.get("text"))]
                   + [(p.get("url"), p.get("quote")) for p in prof.get("provenance") or []]
                   + [(s.get("url"), s.get("quote")) for s in (scope or {}).get("sources") or []]):
        q = _one_line(q)
        if url and q and q not in quotes.setdefault(url, []) and not any(q in ln for ln in sent_lines):
            quotes[url].append(q)
    room = 1000
    for url, qs in quotes.items():
        room -= add(url, "company", qs, min(400, room))
    if scope:
        note = _one_line(scope.get("does"))
        line = "; ".join(_one_line(x) for x in scope.get("gov_line") or [] if x)
        add("our scope note", "us", [note, f"Government lines: {line}" if line else ""], 400)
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
    extras, suite_extras, _ = cap_of(doc)
    rule = (doc.get("cap") or {}).get("rule", "")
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
2. extra: at most {extras} more codes (at most {suite_extras} for a company marked "suite": true), most specific first, only where the company's own words name that department, or a named customer of that kind, as a buyer of a specific product or module. Each extra has "q", a quote copied exactly from ONE line of a source marked "by": "company" (one continuous run of at most 30 words, no ellipsis, nothing added), and "u", that source's "url" copied exactly. No quote, no extra. Never repeat the main code.
   NOT evidence: "we serve government" or "everyone"; a department named only inside a long list of markets with no product for it; private industries; conference or exhibitor lists; "college and career readiness"; airlines; "records management" inside police records software; generic "utilities" when the text means water utilities (that is PW1); what the product does when another department is the buyer.
3. schools: the K-12 Schools and Higher Education codes are for products made for schools or colleges. A horizontal product (cybersecurity, cloud, ERP, payments, data, learning or HR software) that merely lists school districts or universities among its customers gets NO school code; give "schools": {{"q": ..., "u": ...}} instead, quoting a "by": "company" line that names schools or colleges as customers. Otherwise "schools": null.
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


def plan(companies: list[dict], scope: dict, doc: dict, pages_dir=None, budget: int = BUDGET,
         seed: str = SEED, limit: int | None = None, batch: int | None = None) -> dict:
    """Both reads' batches, each with the exact prompt it would send.

    --limit N reads the first N of read A's shuffled order (a sample, not the first
    N names), and both reads read the same N. Read A's order IS that shuffled order, so
    a trial of a multiple of BATCH asks exactly the full pass's first read-A batches,
    and the full pass finds them cached; read B shuffles the trial's companies among
    themselves, so those few batches are asked again (about a dime for 20 companies)."""
    batch = batch or BATCH
    by_id = {c["id"]: c for c in companies}
    _, _, suites = cap_of(doc)
    chosen = shuffled(by_id, f"{seed}:A")
    if limit:
        chosen = chosen[:limit]
    sent, with_pages = {}, 0
    for cid in chosen:
        pages = site_pages(cid, pages_dir)
        with_pages += bool(pages)
        sent[cid] = evidence(by_id[cid], scope.get(cid), pages, budget)
    system = system_prompt(doc)
    batches = []
    for read in READS:
        order = chosen if read == READS[0] else shuffled(chosen, f"{seed}:{read}")
        for n, start in enumerate(range(0, len(order), batch), 1):
            ids = order[start:start + batch]
            keys = {f"c{i:02d}": cid for i, cid in enumerate(ids, 1)}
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
            user = user_prompt(rows)
            sha = hashlib.sha256((system + "\n" + user).encode("utf-8", "surrogatepass")).hexdigest()
            batches.append({"read": read, "n": n, "ids": ids, "keys": keys, "user": user,
                            "sha": sha, "max_tokens": max_tokens_for(len(ids))})
    return {"system": system, "batches": batches, "chosen": chosen, "sent": sent, "with_pages": with_pages}


def cache_path(out: pathlib.Path, b: dict) -> pathlib.Path:
    return pathlib.Path(out) / "cache" / f"{b['read']}-{b['n']:03d}-{b['sha'][:12]}.json"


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
    if len(b.replace(" ", "")) < QUOTE_MIN:
        out["fail"] = "too short to show anything"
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
            flags.append("both a school group and the schools label")
    return {"main": main, "why": _clip(_one_line(item.get("why")), WHY_MAX), "extras": extras,
            "schools": schools, "flags": flags}


def agree(a: dict | None, b: dict | None) -> dict:
    """The two reads of one company, side by side: what both say, what only one says,
    and what failed its check."""
    if a is None or b is None:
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
    return {"status": status, "main": main,
            "extras": [{"g": g, "a": ok["A"][g], "b": ok["B"][g]} for g in both],
            "one_read": [{"g": g, "read": r, "x": ok[r][g]} for g, r in one],
            "failed": failed,
            "schools": ("agree" if len(sch_ok) == 2 else "one" if sch_ok else ""),
            "schools_quotes": {r: sch[r] for r in sch_ok},
            "needs_pick": status != "agree" or bool(failed)}


def confirm_also(c: dict, a: dict | None, b: dict | None, targets: dict) -> list[dict]:
    """Each extra on file today: did both reads, on their own, put the company there?"""
    out = []
    for e in c.get("also") or []:
        old = f"{e.get('sector')} / {e.get('category')}"
        t = targets.get(old, set())
        hits = {}
        for r, read in (("A", a), ("B", b)):
            if not read:
                hits[r] = []
                continue
            placed = ([(read["main"], None)] if read["main"] else []) + \
                     [(x["g"], x) for x in read["extras"] if x["ok"]]
            hits[r] = [{"g": g, "as": "main" if x is None else "extra", "q": (x or {}).get("q", ""),
                        "u": (x or {}).get("u", "")} for g, x in placed if g in t]
        n = sum(1 for r in ("A", "B") if hits[r])
        out.append({"old": old, "status": ("confirmed" if n == 2 else "one read" if n == 1 else "not confirmed"),
                    "a": hits["A"], "b": hits["B"]})
    return out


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


def ask_batch(p: dict, b: dict, out: pathlib.Path, guard: Guard) -> str:
    """'ok' (answered and cached), 'failed' (unreadable twice), or 'stopped'."""
    mt = b["max_tokens"]
    for attempt in (1, 2):
        if attempt == 2 and llm.LAST_STOP == "max_tokens":
            mt = llm.MAX_OUTPUT          # the answer ran out of room: the retry gets the most there is
        why = guard.room(ceiling(p["system"], b["user"], mt))
        if why:
            guard.stopped = why
            return "stopped"
        calls0, usd0 = llm.spent()
        try:
            got = llm.ask(p["system"], b["user"], f"{KIND}-{b['read'].lower()}", thinking=False,
                          model=MODEL, max_tokens=mt)
        except llm.Refused as exc:
            guard.stopped = f"llm.py refused the call: {exc}"
            return "stopped"
        calls1, usd1 = llm.spent()
        usd = max(0.0, usd1 - usd0)
        if calls1 > calls0:
            _append(pathlib.Path(out) / "ledger.jsonl",
                    {"at": _now(), "read": b["read"], "batch": b["n"], "attempt": attempt,
                     "usd": round(usd, 6), "ok": answer_items(got) is not None})
        elif got is None:
            guard.stopped = ("the model did not answer and nothing was billed (no key, no credit or no "
                             "network: the line above says what the API said); stopped so nothing is "
                             "asked again in a loop")
            return "stopped"
        if answer_items(got) is not None:
            f = cache_path(out, b)
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"read": b["read"], "batch": b["n"], "sha": b["sha"], "at": _now(),
                                     "usd": round(usd, 6), "model": MODEL, "keys": b["keys"],
                                     "sent": {cid: p["sent"][cid] for cid in b["ids"]},
                                     "answer": got}, ensure_ascii=False))
            return "ok"
    return "failed"


# ------------------------------------------------------------------ results

def load_cache(out: pathlib.Path) -> list[dict]:
    rows = []
    for f in sorted((pathlib.Path(out) / "cache").glob("*.json")):
        try:
            rows.append(json.loads(f.read_text()))
        except (OSError, ValueError):
            continue
    return rows


def assemble(cache: list[dict], companies: list[dict], doc: dict) -> dict:
    """Every cached read, checked; the two reads of each company compared."""
    groups = groups_of(doc)
    cap, suite_cap, suites = cap_of(doc)
    by_id = {c["id"]: c for c in companies}
    reads: dict = {"A": {}, "B": {}}
    when: dict = {"A": {}, "B": {}}
    for row in sorted(cache, key=lambda r: r.get("at") or ""):
        items = answer_items(row.get("answer")) or []
        keys, sent = row.get("keys") or {}, row.get("sent") or {}
        seen = set()
        for it in items:
            cid = keys.get(str(it.get("k") or ""))
            if not cid or cid in seen or cid not in sent:
                continue
            seen.add(cid)
            reads[row["read"]][cid] = check_read(it, sent[cid], cid in suites, groups, cap, suite_cap)
            when[row["read"]][cid] = row.get("at")
    targets = old_targets(groups, doc)
    rows = []
    ids = sorted(set(reads["A"]) | set(reads["B"]), key=lambda i: (by_id.get(i, {}).get("name") or i).lower())
    for cid in ids:
        c = by_id.get(cid) or {"id": cid, "name": cid}
        a, b = reads["A"].get(cid), reads["B"].get(cid)
        rows.append({"id": cid, "name": c.get("name") or cid, "website": c.get("website") or "",
                     "now": f"{c.get('sector')} / {c.get('category')}",
                     "also_now": [f"{e.get('sector')} / {e.get('category')}" for e in c.get("also") or []],
                     "suite": cid in suites, "a": a, "b": b, "v": agree(a, b),
                     "also": confirm_also(c, a, b, targets)})
    return {"rows": rows, "summary": summary(rows, groups)}


def summary(rows: list[dict], groups: dict) -> dict:
    s = collections.Counter()
    for r in rows:
        v = r["v"]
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


def _box(a: str, k: str, on: bool, label: str) -> str:
    return (f'<label class="tk"><input type="checkbox" data-a="{_e(a)}" data-k="{_e(k)}" '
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
    """A company's extra groups and schools label, each a tick box. ONE BOX A CHOICE:
    an agreed company's one-read extras and its schools label have sections of their
    own, so its row under the agreed groups (both_only) shows only what both found."""
    v, cid, out = row["v"], row["id"], []
    for x in v["extras"]:
        out.append(f'<div class="xr">{_box("extra", cid + "|" + x["g"], True, "also " + _e(_gname(groups, x["g"])))}'
                   f'{_quote(x["a"], "A")}{_quote(x["b"], "B")}</div>')
    for x in [] if both_only else v["one_read"]:
        out.append(f'<div class="xr one">{_box("extra", cid + "|" + x["g"], False, "also " + _e(_gname(groups, x["g"])))}'
                   f' <span class="tag">read {x["read"]} only</span>{_quote(x["x"])}</div>')
    if v["schools"] and not both_only:
        on = v["schools"] == "agree"
        qs = "".join(_quote(q, r) for r, q in v["schools_quotes"].items())
        out.append(f'<div class="xr{"" if on else " one"}">{_box("schools", cid, on, "Sells to: schools label")}'
                   + ("" if on else f' <span class="tag">read {"".join(v["schools_quotes"])} only</span>')
                   + f"{qs}</div>")
    return "".join(out)


def _over(cid: str) -> str:
    return f'<p class="bad small" data-over="{_e(cid)}" hidden>More extras ticked than the cap allows.</p>'


def _pick_card(groups: dict, row: dict) -> str:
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
    why = {"disagree": "the reads split on the main group", "missing": "one read gave no answer",
           "agree": "a quote failed its check"}[v["status"]]
    fails = "".join(f'<li class="bad">Read {f["read"]} {_e(f["what"])} '
                    f'{_e(_gname(groups, f["g"]) if f["g"] else "")}: {_e(f["fail"])}</li>' for f in v["failed"])
    agreed_main = (f'<p>Both reads: <b>{_e(_gname(groups, v["main"]))}</b></p>' if v["main"] else "")
    pick = (f'<div class="opts" role="radiogroup" aria-label="Main group for {_e(row["name"])}">{radios}'
            f'<span class="other" data-other="{_e(cid)}"></span></div>' if not v["main"] else
            _box("hold", cid, True, "Land the main group both reads agree on"))
    return (f'<article class="card" id="co-{_e(cid)}"><h3>{_e(row["name"])}</h3>'
            f'<p class="mute small">{_e(row["website"])} · filed today under {_e(row["now"])}'
            + (" · a suite (up to 4 extras)" if row["suite"] else "") + f' · {_e(why)}</p>'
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


def _also_row(groups: dict, row: dict, e: dict) -> str:
    on = e["status"] == "confirmed"
    found = "".join(f'<div class="q"><b class="rd">{r.upper()}</b> as {_e(h["as"])}: {_e(_gname(groups, h["g"]))}'
                    + (f' <q>{_e(h["q"])}</q><span class="u">{_e(h["u"])}</span>' if h["q"] else "") + "</div>"
                    for r in ("a", "b") for h in e[r])
    cls = {"confirmed": "ok", "one read": "warn", "not confirmed": "bad"}[e["status"]]
    return (f'<div class="row">{_box("also", row["id"] + "|" + e["old"], on, "<b>" + _e(row["name"]) + "</b> also under " + _e(e["old"]))}'
            f' <span class="tag {cls}">{_e(e["status"])}</span>{found}</div>')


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
  const n = {};
  for (const b of boxes) if (b.checked) { const id = String(b.dataset.k).split('|')[0]; n[id] = (n[id] || 0) + 1; }
  return Object.keys(n).filter((id) => n[id] > ((meta.suites || []).includes(id) ? meta.suite_cap : meta.cap)).sort();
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
  const over = overCap(meta, $$('input[data-a="extra"]'));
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


def sheet(results: dict, doc: dict, run_id: str) -> str:
    """The review sheet: one self-contained page the integrator publishes as a private
    artifact. No doctype, html, head or body of its own; a <title> first; CSS and JS
    inline; nothing fetched but the Google Fonts stylesheet."""
    groups = groups_of(doc)
    cap, suite_cap, suites = cap_of(doc)
    rows, s = results["rows"], results["summary"]
    picks = sorted((r for r in rows if r["v"]["needs_pick"]),
                   key=lambda r: ({"disagree": 0, "agree": 1, "missing": 2}[r["v"]["status"]], r["name"].lower()))
    agreed = [r for r in rows if not r["v"]["needs_pick"]]
    one = [r for r in agreed if r["v"]["one_read"] or r["v"]["schools"] == "one"]
    rank = {"not confirmed": 0, "one read": 1, "confirmed": 2}
    also = sorted(((r, e) for r in rows for e in r["also"]),
                  key=lambda re_: (rank[re_[1]["status"]], re_[0]["name"].lower()))
    also_drop = sum(1 for _, e in also if e["status"] != "confirmed")
    n = len(rows) or 1
    scheme = hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()[:10]

    def num(v, label, hot=False):
        return f'<div class="num{" hot" if hot else ""}"><b>{v:,}</b><span>{_e(label)}</span></div>'

    nums = "".join([
        num(len(rows), "companies read"),
        num(s.get("main_agree", 0), f"main group agreed ({100 * s.get('main_agree', 0) // n}%)"),
        num(len(picks), "need your pick", hot=True),
        num(s.get("change_group", 0), "agreed moves to another group"),
        num(s.get("extras_agreed", 0), "extra groups both reads found"),
        num(s.get("extras_one_read", 0), "extra groups one read found"),
        num(s.get("failed_quotes", 0), "quotes that failed the check", hot=bool(s.get("failed_quotes"))),
        num(s.get("schools_agreed", 0), "schools labels agreed"),
        num(s.get("also_confirmed", 0), "extras on file confirmed"),
        num(s.get("also_one_read", 0) + s.get("also_not_confirmed", 0), "extras on file not confirmed"),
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
        + "".join(f'<div class="xr one">{_box("extra", r["id"] + "|" + x["g"], False, "also " + _e(_gname(groups, x["g"])))}'
                  f' <span class="tag">read {x["read"]} only</span>{_quote(x["x"])}</div>' for x in r["v"]["one_read"])
        + (f'<div class="xr one">{_box("schools", r["id"], False, "Sells to: schools label")} '
           f'<span class="tag">read {"".join(r["v"]["schools_quotes"])} only</span>'
           + "".join(_quote(q) for q in r["v"]["schools_quotes"].values()) + "</div>"
           if r["v"]["schools"] == "one" else "")
        + _over(r["id"]) + "</div>" for r in one)
    sch = [r for r in agreed if r["v"]["schools"] == "agree"]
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
<p class="mute">Ticked rows land when you send your answers, and nothing lands before. Agreed placements are ticked: untick what is wrong. Where the readers split on the main group, nothing lands until you pick; a quote that failed its check voids only its own extra group. The cap is the main group plus {cap}, and {suite_cap} for the six suites you named.</p>
<div class="nums">{nums}</div>
<nav class="scroll"><a href="#pick">Your picks</a><a href="#one">One read only</a><a href="#agreed">Agreed</a><a href="#also">Extras on file</a><a href="#schools">Schools labels</a><a href="#answers">Your answers</a></nav>
<h2 id="pick">Needs your pick: {len(picks):,}</h2>
<p class="mute">The readers split on the main group, a quote failed its check, or one reader gave no answer. Both reads side by side. Where they split, the pick starts on Hold; where they agree, the main group is ticked and only the failed quote's extra is void.</p>
{"".join(_pick_card(groups, r) for r in picks) or '<p class="mute">None.</p>'}
<h2 id="one">Extra groups and labels only one read found: {sum(len(r["v"]["one_read"]) + (r["v"]["schools"] == "one") for r in one):,}</h2>
<p class="mute">The main group is agreed; one reader also found these with a checked quote. Unticked: tick the ones that are right.</p>
{one_html or '<p class="mute">None.</p>'}
<h2 id="agreed">Agreed placements by new group: {len(agreed):,}</h2>
<p class="mute">Each company under the sub-group both readers chose, with the extra groups both found. Untick a company to hold its move; untick an extra to drop it.</p>
{"".join(sec_html) or '<p class="mute">None.</p>'}
<h2 id="also">The extras on file today: {len(also):,}</h2>
<p class="mute">Re-read in the same pass. Confirmed means both readers, on their own, placed the company in a sub-group that takes over that old one; those stay ticked. The {also_drop:,} not confirmed are listed first and unticked: the migration drops them unless you tick them.</p>
{"".join(_also_row(groups, r, e) for r, e in also) or '<p class="mute">None.</p>'}
<h2 id="schools">Sells to: schools: {len(sch):,} agreed</h2>
<p class="mute">Horizontal products that list schools or colleges as customers get this label instead of a school group. The agreed ones are ticked here; those one reader found are under One read only.</p>
{"".join(f'<div class="row">{_box("schools", r["id"], True, "<b>" + _e(r["name"]) + "</b>")}'
         + "".join(_quote(q, rd) for rd, q in r["v"]["schools_quotes"].items()) + "</div>" for r in sch)
 or '<p class="mute">None.</p>'}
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

def _outside_repo(out: pathlib.Path) -> bool:
    try:
        pathlib.Path(out).resolve().relative_to(ROOT.resolve())
        return False
    except ValueError:
        return True


def run_pass(companies: list[dict], scope: dict, doc: dict, *, out=None, pages=None,
             budget: int = BUDGET, seed: str = SEED, limit: int | None = None,
             mode: str = "dry", max_usd: float | None = None, say=print) -> int:
    """mode: 'dry' (count, ask nothing, write nothing), 'run' or 'sheet'."""
    if mode == "sheet":
        cache = load_cache(out)
        if not cache:
            say(f"nothing cached under {out}: run --run first")
            return 1
        _write(out, assemble(cache, companies, doc), doc, [], "")
        say(f"rebuilt {pathlib.Path(out) / 'review.html'} from {len(cache)} cached batch(es)")
        return 0
    p = plan(companies, scope, doc, pages, budget, seed, limit)
    todo = [b for b in p["batches"] if not (out and cache_path(out, b).exists())]
    c, t = costs(p), costs({**p, "batches": todo})
    over = [b for b in p["batches"] if len(p["system"]) + len(b["user"]) > llm.MAX_INPUT_CHARS]
    say(f"place_groups: {'dry run, nothing asked' if mode == 'dry' else 'run'}")
    say(f"  companies   {len(p['chosen']):,}" + (f"  ({p['with_pages']:,} with stored site pages)" if pages else
                                                  "  (no site pages: --pages DIR adds them)"))
    say(f"  calls       {c['calls']:,} ({len(READS)} blind reads, {BATCH} companies a call); "
        f"{len(todo):,} not cached")
    say(f"  model       {MODEL}, thinking off; {budget:,} characters a company")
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
    guard = Guard(max_usd, ledger_total(out))
    if guard.prior:
        say(f"  earlier runs into this --out spent ${guard.prior:.2f}; it counts against --max-usd")
    made = failed = 0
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
    results = assemble(load_cache(out), companies, doc)
    _write(out, results, doc, fails, guard.stopped)
    this_run = guard.spent() - guard.prior
    say(f"  asked       {made:,} batch(es), ${this_run:.2f} this run, ${guard.spent():.2f} into this --out"
        + (f"; {failed} unreadable twice (named in results.json)" if failed else ""))
    rest = [b for b in todo if not cache_path(out, b).exists()]
    if made and rest:
        say(f"  at this run's rate (${this_run / made:.3f} a batch) the {len(rest):,} batch(es) not cached "
            f"would cost ~${this_run / made * len(rest):.2f}")
    if guard.stopped:
        say(f"  STOPPED     {guard.stopped}")
    s = results["summary"]
    say(f"  read        {s.get('read', 0):,} companies; main agreed {s.get('main_agree', 0):,}, "
        f"need a pick {s.get('needs_pick', 0):,}; {s.get('failed_quotes', 0):,} quote(s) failed")
    say(f"  wrote       {pathlib.Path(out) / 'results.json'} and {pathlib.Path(out) / 'review.html'}")
    return 0 if not (guard.stopped or failed) else 1


def _write(out, results: dict, doc: dict, fails: list, stopped: str) -> None:
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    run_id = hashlib.sha256(json.dumps([r["id"] for r in results["rows"]]).encode()).hexdigest()[:10]
    (out / "results.json").write_text(json.dumps(
        {"made_at": _now(), "model": MODEL, "run": run_id, "failed_batches": fails, "stopped": stopped,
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
    if a.out and not _outside_repo(a.out):
        ap.error("--out must be outside this repository: the cache holds other companies' page text, "
                 "and the repository is public")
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
