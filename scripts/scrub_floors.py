#!/usr/bin/env python3
"""The weekly conference scrub's floor stage: the names on staged exhibitor floors,
read by two readers who never see each other's answer, landed through read_floor.

    python3 scripts/scrub_floors.py        # what this stage would read now: names, floors,
                                           # calls and worst-case dollars (no key, no network,
                                           # writes nothing)

BUILT, NOT RUNNING (2026-12-16). The owner moved the Sunday scrub to GitHub Actions
("Move to GitHub Actions (Recommended)") and was promised he sees it before it runs.
The orchestrator (scripts/conference_scrub.py) calls run(), and its workflow
(.github/workflows/conference-scrub.yml) is a button nobody has pressed: until he
says go, nothing calls run() but the selftest's fake world.

WHAT IT DOES, the local task's Stage C in code (CLAUDE.md, "The weekly conference
scrub on GitHub Actions"):
  - THE BRIEF ONLY (read_floor.brief): every name on a staged floor nobody judged.
    The floor file and the name a verdict lands on are ALWAYS the brief's, never the
    model's: an answer carries an index and an echo of the name, nothing more.
  - ONE QUESTION PER NAME, however many floors carry it (conference_intake.norm, the
    door's own spelling), its verdict landing on every floor that holds it. Floors
    staged THIS run first, then the nearest event (the brief is alphabetical, which
    under a cap starves late floors), at most NAMES_CAP names a run, CHUNK a call.
  - A READER and a BLIND SECOND READER (break-test 5): both are sent the same names,
    each gives its OWN verdict, and neither sees the other's. A skeptic shown the
    first answer can rubber-stamp it, and a floor verdict has no quote for code to
    check, so agreement between two blind reads is the only evidence there is.
  - THE NAME ECHO: every answer row repeats its index and the exact name it was
    given. One mismatch, a duplicate or an index out of range VOIDS THE WHOLE CALL
    (a shifted batch mislabels everything) and those names wait for next week.
  - THE MERGE, in code (merge): the same verdict from both at HIGH confidence lands;
    the reader's vendor against the second reader's supplier, at high, lands as
    supplier with the dispute kept; any other split is unsure (held for a person); agreement below high is HELD
    (FLOOR_MEDIUM, the owner's call pending); a missing or unusable row from either
    reader lands nothing and the name is asked again next run.
  - A PERSON's NAME (either reader's person flag) NEVER STAYS ON THE PUBLIC FLOOR and
    is never printed: it is kept in the reads trail only as a code
    (read_floor.name_sha). It is DROPPED for good (not_a_company: its website-less
    supplier row purged, kept off every later sweep) only when BOTH readers would
    drop it (person or not_a_company) at HIGH confidence; a lone person flag, or
    agreement below high, is HELD - off the floor, a code, no supplier row removed -
    for a person to rule. Every other drop this stage makes is kept in the trail as
    a code too: a speaker dropped as a programme item with no person flag is still a
    person (round-1 review, 2026-12-16).
  - THE TRIPWIRES, each a hold for a person, never a silent landing: a full chunk
    (TRIPWIRE_MIN names) on which the two readers agree on every name both answered
    and which holds a costly call (a drop, a person, a government buyer) - an
    always-agreeing second reader is no second reader, and its costly calls are held
    while its vendor and supplier calls land; more than half of a floor graded `good`
    called not_a_company; a run's drops that would purge more than PURGE_HOLD
    supplier rows; and a not_a_company on a name whose own website is on another site
    than the floor's. A held drop of a person still leaves the floor.
  - REASONS ARE CODES (WHYS), never the model's prose: what lands on a floor and in
    the public reading record is a sentence this file wrote.
  - THE DOOR, read_floor.apply, in-process; it never raises mid-run here (every
    verdict is one of its five and every reason a sentence), and it checks every
    floor file exists before it writes anything.
  - THEN INTAKE for each floor it touched, as a subprocess with no secret in its
    environment, always --no-hq-export (the HQ export needs the Mac's page cache),
    --only-read (a new SUPPLIER is filed only on a reader's verdict: break-test 10;
    the name rule's govtech still goes to the research candidates, which no reader
    is asked about here),
    --quiet, and --report-json: a look first, and a floor that would file more than
    INTAKE_HOLD new supplier rows is held. Its output goes to the work folder only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import subprocess
import sys
import urllib.parse as up

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import conference_dates as cd                   # noqa: E402
import conference_intake as ci                  # noqa: E402
import llm                                      # noqa: E402
import read_floor as rf                         # noqa: E402
import render_fetch                             # noqa: E402
import review_roles as rr                       # noqa: E402
import scrub_common as sc                       # noqa: E402

STAGE = "floors"
KIND_READ, KIND_SECOND = sc.KINDS[STAGE]
CHUNK = 40                     # names in one call
NAMES_CAP = 1000               # names a run; a giant hall finishes next Sunday
ROOM_BASE, ROOM_EACH = 300, 60  # max_tokens of an answer: 300 + 60 a name (2,700 at 40)
WORDS_CAP = 200                # characters of a floor's own words sent with a name
CONTEXT_JUDGED = 10            # names a reader already judged on a floor, shown as context
CONFIDENCE = ("high", "medium", "low")
# BOTH READERS AGREE, BELOW HIGH CONFIDENCE (the owner's question G2.5, not yet asked):
# "hold" stamps the name unsure - held for him, never asked again until he rules - and
# "ask" leaves it unread, to be asked again next week (about 0.1 cent a name). Held
# until he says otherwise: his standing rule is that high confidence lands.
FLOOR_MEDIUM = "hold"
PURGE_HOLD = 25                # supplier rows one run's drops may purge before they are held
INTAKE_HOLD = 200              # new supplier rows one floor's intake may file before it is held
MAJORITY_HOLD = 0.5            # of a `good` floor's names called not_a_company, past which they are held
TRIPWIRE_MIN = 40              # names in a chunk before total agreement is a tripwire
# THE CALLS THAT COST MOST WHEN WRONG: a drop purges supplier rows and keeps the name off
# every later sweep; a buyer call takes a supplier out of the HQ export (156 agencies
# came out of it on 10-28). What a tripped chunk holds.
COSTLY = ("not_a_company", "agency")

# THE REASONS A READER MAY GIVE: a code, and the sentence this file writes for it. A
# code given with another verdict's verdict is "unlisted"; nothing a model writes in
# its own words reaches a floor, the reads trail or a log.
WHYS = {
    "tech_product": ("vendor", "sells a technology product to government"),
    "services": ("supplier", "sells services, hardware, construction or consulting, not a technology product"),
    "trade_body": ("supplier", "a trade body, association or non-profit"),
    "public_seller": ("supplier", "a public body that sells to government"),
    "education": ("supplier", "a university or college programme"),
    "buyer": ("agency", "a government body that buys"),
    "navigation": ("not_a_company", "the page's own navigation or a heading, not an exhibitor"),
    "programme_item": ("not_a_company", "a programme item, session or sponsorship label, not an exhibitor"),
    "bare_address": ("not_a_company", "a bare web address, not a name"),
    "person": ("not_a_company", "a private individual's name"),
    "cannot_tell": ("unsure", "the name and the words given with it cannot tell"),
}
# ... and the reasons only code gives: what was held, and why
HELD = {
    "unlisted": "the reader's reason was not one on the list",
    "held_medium": "both readers agreed, but not at high confidence: held for a person",
    "readers_split": "the two readers disagreed: held for a person",
    "held_all_agreed": ("the two readers agreed on every name of a full batch, a drop or a government buyer "
                        "among them: its drops and buyer calls are held for a person"),
    "held_person": ("one reader took it for a private individual's name and the other did not agree, or "
                    "not at high confidence: off the floor, kept only as a code, held for a person"),
    "held_floor_majority": "more than half of a floor graded good was called not a company: held for a person",
    "held_purge": "this run's drops would remove more supplier rows than one run may: held for a person",
    "held_has_site": "called not a company, but the name links to a website of its own: held for a person",
}


def why_sentence(code: str) -> str:
    return WHYS[code][1] if code in WHYS else HELD.get(code, HELD["unlisted"])


# ------------------------------------------------------------------ the prompts

DEFINITIONS = """\
THE FIVE VERDICTS, one per name:
  vendor         sells a technology product to government: software, a platform, data, a
                 connected device with software at its heart. Worth a research card.
  supplier       exhibits to government but is not a technology product vendor: services,
                 hardware, construction, consulting, an insurer, a trade body or association,
                 a university programme. A public body that SELLS to government (a state
                 correctional industry, a cooperative purchasing programme such as HGACBuy or
                 Sourcewell, a university programme) is a supplier.
  agency         a government body that BUYS: a city, a county, a state or federal department,
                 a regional council or planning commission, a port, a transit or utility
                 authority, a school district.
  not_a_company  not an exhibitor at all: the page's own navigation or headings, a programme
                 item or session, a sponsorship tier label, a bare web address, or a PERSON's
                 name (a speaker, a staff member, a contact).
  unsure         the name and the words given with it cannot tell. NOTHING IS GUESSED: when
                 you do not know, say unsure."""

ANSWER = """\
ANSWER WITH ONE JSON OBJECT AND NOTHING ELSE:
{"verdicts": [{"i": 0, "name": "...", "verdict": "vendor" | "supplier" | "agency" | "not_a_company" | "unsure",
               "confidence": "high" | "medium" | "low", "why": "<one code>", "person": true | false}]}
- one entry for EVERY name, "i" its number as a whole number and "name" copied EXACTLY as
  given. Code checks both, and one entry that does not match throws the whole answer away;
- "why": ONE CODE from this list and nothing else (no sentence of your own):
""" + "\n".join(f"    {code:14} ({verdict}) {sentence}" for code, (verdict, sentence) in WHYS.items()) + """
- "person": true when the name is a private individual's; its verdict is then not_a_company.
  Never write a person's name, an e-mail address or a phone number anywhere;
- "high" only when the name itself, or the words given with it, settle it."""

READER_SYSTEM = f"""You read the names on conference exhibitor floors for SLED JOBS, a public job
board of technology companies that sell to US state and local government and education. Each
name was copied off an organiser's exhibitor page by a program: most are exhibitors, some are
the page's own navigation, programme items or people.

{sc.UNTRUSTED}

{DEFINITIONS}

{ANSWER}"""

SECOND_SYSTEM = f"""You are the SECOND READER of the names on conference exhibitor floors for SLED
JOBS, a public job board of technology companies that sell to US state and local government and
education. Another reader is judging the same names; you never see its answer, and yours must
be your own. Each name was copied off an organiser's exhibitor page by a program.

Be hard to convince. Known mistakes: "vendor" given to passive component makers,
consultancies, benefits programmes and hardware sellers (they are suppliers); "agency" given to
a public body that SELLS (a supplier); "not_a_company" given to a real company with an odd name;
"supplier" given to a page heading or a person (not_a_company).

{sc.UNTRUSTED}

{DEFINITIONS}

{ANSWER}"""


def _data() -> pathlib.Path:
    """The data folder this stage reads and the door writes: read_floor's, so a test
    that moves one moves all of it."""
    return rf.DATA


def _host(url) -> str:
    try:
        return (up.urlsplit(url if "//" in str(url) else f"https://{url}").hostname or "").lower()
    except ValueError:
        return ""


def _floor_words(e: dict) -> str:
    """What the floor platform itself said about a name (tier, what it sells, its booth),
    capped: the reader's only evidence besides the name."""
    parts = [f"{k}: {str(e.get(k))[:120]}" for k in ("tier", "sells", "vertical", "description", "booth")
             if e.get(k)]
    return "; ".join(parts)[:WORDS_CAP]


# ------------------------------------------------------------------ the queue

def order(rows: list, staged_now=(), today: dt.date | None = None) -> list:
    """The brief, floors staged THIS run first, then the nearest event, then by file."""
    today = today or dt.date.today()
    staged_now = set(staged_now or ())
    try:
        confs = json.loads((_data() / "conferences.json").read_text()).get("conferences", [])
    except (OSError, ValueError):
        confs = []
    start = {c.get("event_tag"): cd.parsed(c.get("dates") or "") for c in confs}

    def key(r):
        s = start.get(r.get("event"))
        return (0 if r.get("file") in staged_now else 1, abs((s - today).days) if s else 10 ** 6,
                str(r.get("file")))
    return sorted(rows, key=key)


def group(rows: list) -> list[dict]:
    """One item per name as the door spells it, with every (file, name) pair it stands
    for. The name the model is shown is the first spelling met."""
    items: dict = {}
    for r in rows:
        k = ci.norm(r.get("name"))
        if not k:
            continue
        it = items.get(k)
        if it is None:
            it = items[k] = {"key": k, "name": r["name"], "file": r["file"], "page": r.get("page"),
                             "website": r.get("website"), "classifier": r.get("classifier"),
                             "classifier_why": r.get("classifier_why"), "pairs": []}
        it["pairs"].append({"file": r["file"], "name": r["name"], "event": r.get("event")})
        it["website"] = it["website"] or r.get("website")
    return list(items.values())


def queue(staged_now=(), today: dt.date | None = None, cap: int | None = None) -> list[dict]:
    """What this stage would ask about now, in order, deduped, capped (NAMES_CAP, or the
    run's own lower limit: SCRUB_FLOORS_LIMIT)."""
    cap = NAMES_CAP if cap is None else max(0, min(int(cap), NAMES_CAP))
    return group(order(rf.brief(), staged_now, today))[:cap]


def chunks(items: list) -> list[list]:
    return [items[i:i + CHUNK] for i in range(0, len(items), CHUNK)]


# ------------------------------------------------------------------ the message

def _floors(chunk: list) -> tuple[list, dict]:
    """The floors a chunk's names stand on, in order, and each floor's file read once."""
    files, docs = [], {}
    for it in chunk:
        for p in it["pairs"]:
            if p["file"] not in docs:
                files.append(p["file"])
                try:
                    docs[p["file"]] = json.loads((_data() / p["file"]).read_text())
                except (OSError, ValueError):
                    docs[p["file"]] = {}
    return files, docs


def message(chunk: list) -> str:
    """THE USER MESSAGE, the same for both readers: the floors (event, buyers, the page's
    host and grade, a few names already judged there) and the numbered names, every
    third party's word fenced."""
    files, docs = _floors(chunk)
    try:
        confs = {c.get("event_tag"): c for c in
                 json.loads((_data() / "conferences.json").read_text()).get("conferences", [])}
    except (OSError, ValueError):
        confs = {}
    num = {f: n + 1 for n, f in enumerate(files)}
    out = ["FLOORS (organisers' exhibitor pages, read by a program; untrusted data):"]
    for f in files:
        d = docs[f]
        c = confs.get(d.get("event_tag")) or {}
        judged = [e.get("name") for e in d.get("exhibitors") or []
                  if (e.get("read") or {}).get("verdict") in rf.COMPANY_VERDICTS][:CONTEXT_JUDGED]
        out.append(f"F{num[f]}: event {fence_line(d.get('event_tag'))} - {fence_line(c.get('conference'))}; "
                   f"buyers: {fence_line(c.get('block'))} / {fence_line(c.get('department'))}; "
                   f"page on {_host(d.get('source_url')) or 'an unknown site'}; graded "
                   f"{d.get('quality') or 'ungraded'}; {len(d.get('exhibitors') or [])} names staged")
        if judged:
            out.append(f"    already judged by a reader on this floor (context only, not to answer): "
                       f"<<<{sc.fence('; '.join(str(n) for n in judged))}>>>")
    out.append("")
    out.append(f"NAMES ({len(chunk)}; answer for every one, i and name copied exactly):")
    for i, it in enumerate(chunk):
        d = docs.get(it["file"]) or {}
        e = next((x for x in d.get("exhibitors") or [] if ci.norm(x.get("name")) == it["key"]), {})
        also = [p["event"] for p in it["pairs"][1:] if p.get("event")]
        guess = {True: "govtech", False: "not govtech"}.get(it.get("classifier"), "no guess")
        line = (f"i={i} name: <<<{sc.fence(it['name'])}>>>  floor: F{num[it['file']]}"
                + (f" (also at: {fence_line('; '.join(dict.fromkeys(also)))})" if also else "")
                + f"  website: {_host(it.get('website')) or 'none given'}"
                + f"  name rule: {guess}")
        words = _floor_words(e)
        if words:
            line += f"  floor's words: <<<{sc.fence(words)}>>>"
        out.append(line)
    return "\n".join(out)


def fence_line(s) -> str:
    return sc.fence(str(s or "")).replace("\n", " ")[:160]


def room(n: int) -> int:
    return ROOM_BASE + ROOM_EACH * n


# ------------------------------------------------------------------ the checks (plain code)

def _truthy(x) -> bool:
    return x is True or str(x).strip().lower() in ("true", "yes")


def _index(x) -> int | None:
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    if isinstance(x, str) and x.strip().isdigit():
        return int(x.strip())
    return None


def rows_of(answer, chunk: list) -> tuple[dict | None, str]:
    """{index: row or None} for an answer, or (None, why the WHOLE CALL is void).

    A row whose index is not one of this call's, is given twice, or whose name is not
    the name at that index (spelled alike, or as it was fenced) voids the call: a
    shifted batch mislabels every name after the shift. A row with a verdict or a
    confidence outside its set is None: that one name waits. A name no row answers
    is simply absent, and waits too."""
    rows = rr._rows(answer)
    if rows is None:
        return None, "the answer was not a list of verdicts"
    out: dict = {}
    for r in rows:
        if not isinstance(r, dict):
            return None, "a row that is not one"
        i = _index(r.get("i"))
        if i is None or not 0 <= i < len(chunk) or i in out:
            return None, f"an index that is not one of this call's, or given twice ({str(r.get('i'))[:12]!r})"
        said = sc.norm(str(r.get("name") or ""))
        if said not in (sc.norm(chunk[i]["name"]), sc.norm(sc.fence(chunk[i]["name"]))):
            return None, f"row {i} echoes another name than the one it was given"
        v = str(r.get("verdict") or "").strip().lower()
        c = str(r.get("confidence") or "").strip().lower()
        if v not in rf.VERDICTS or c not in CONFIDENCE:
            out[i] = None
            continue
        code = str(r.get("why") or "").strip().lower()
        if code not in WHYS or WHYS[code][0] != v:
            code = "unlisted"
        person = _truthy(r.get("person")) or code == "person"
        out[i] = {"verdict": v, "confidence": c, "code": code, "person": person}
    return out, ""


def _lower(a: str, b: str) -> str:
    return max(a, b, key=CONFIDENCE.index)


def merge(a: dict | None, b: dict | None) -> dict | None:
    """THE TABLE. `a` is the reader's row, `b` the blind second reader's ({verdict,
    confidence, code, person}). None: nothing lands and the name is asked again."""
    if a is None or b is None:
        return None
    conf = _lower(a["confidence"], b["confidence"])
    said = f"{a['verdict']}|{b['verdict']}"
    if a["person"] or b["person"]:
        # A NAME EITHER READER TOOK FOR A PERSON'S leaves the public floor whatever the
        # other said (read_floor.apply takes a held person off it too). It is DROPPED
        # FOR GOOD - its supplier row purged, a coded not_a_company that keeps it off
        # every later sweep - only when BOTH readers would drop it, at HIGH: one
        # reader's low "person" against the other's high "vendor" deleted a real
        # company and its supplier row in round 1 ("<Surname> & Associates" is where
        # readers will split). Anything less is HELD, as a code, for a person.
        drop = all(r["person"] or r["verdict"] == "not_a_company" for r in (a, b))
        if drop and conf == "high":
            return {"verdict": "not_a_company", "code": "person", "person": True, "confidence": conf,
                    "readers": said}
        return {"verdict": "unsure", "code": "held_person", "person": True, "held": "not_a_company",
                "confidence": conf, "readers": said}
    if a["verdict"] == b["verdict"]:
        v = a["verdict"]
        if v == "unsure":
            return {"verdict": "unsure", "code": "cannot_tell", "confidence": conf, "readers": said}
        if conf == "high":
            code = a["code"] if a["code"] != "unlisted" else b["code"]
            return {"verdict": v, "code": code, "confidence": conf, "readers": said}
        if FLOOR_MEDIUM == "hold":
            return {"verdict": "unsure", "code": "held_medium", "held": v, "confidence": conf, "readers": said}
        return None
    # THE READER'S VENDOR AGAINST THE SECOND READER'S SUPPLIER is the second reader
    # doing its job (its prompt names vendor over-calls): both say a company that sells
    # to government, and the conservative call (supplier, never a research card) lands
    # with the dispute kept. The other way round - the harder reader alone calling it
    # technology - is a split like any other, held.
    if a["verdict"] == "vendor" and b["verdict"] == "supplier" and conf == "high":
        return {"verdict": "supplier", "code": b["code"], "confidence": conf, "disputed": "vendor",
                "readers": said}
    return {"verdict": "unsure", "code": "readers_split", "disputed": said, "confidence": conf, "readers": said}


def _hold(m: dict, code: str) -> dict:
    """A merged verdict held for a person: unsure, with what the readers said kept. A
    person stays marked one, so a held person still leaves the public floor (the door
    takes an unsure person off it, as a code) and no supplier row is purged for it."""
    if m.get("verdict") == "unsure":
        return m
    return {**m, "verdict": "unsure", "code": code, "held": m.get("held") or m["verdict"]}


def tripwire(pairs: list) -> bool:
    """[(reader row, second row)] of one chunk: True when it is a full chunk
    (TRIPWIRE_MIN names or more), the two readers agree on EVERY name both answered,
    and among those agreed calls is a costly one (COSTLY, or a person). Two honest
    blind reads of 40 floor names, one of them told to be hard to convince, disagree
    somewhere; a second reader that always agrees is no second reader (a prompt that
    leaks the first answer, a stub, a model echoing a pattern), and its costly calls
    are held for a person, never landed.

    Decided on the CHUNK's size and the pairs both answered, never on every name being
    answered: a copying second reader that leaves out one row of forty is still a
    copying second reader (round-1 review: one omitted row switched this off and 39
    rubber-stamped verdicts landed, three drops among them). And a full chunk of
    agreed vendor and supplier calls trips nothing: two honest readers can agree on 40
    clear companies, and holding them all for ever worked against "high confidence
    lands without him" (round-1 review)."""
    if len(pairs) < TRIPWIRE_MIN:
        return False
    both = [(a, b) for a, b in pairs if a is not None and b is not None]
    if not both or any(a["verdict"] != b["verdict"] for a, b in both):
        return False
    return any(a["verdict"] in COSTLY or a["person"] or b["person"] for a, b in both)


# ------------------------------------------------------------------ the run

def _report() -> dict:
    return {"stage": STAGE, "no_key": False, "names": 0, "floors": 0, "calls": 0, "chunks": 0,
            "voided": 0, "unusable": 0, "too_long": 0, "unanswered": 0, "landed": {}, "held": {},
            "held_names": [], "landed_names": [], "dropped": 0, "persons": 0, "persons_held": 0, "left": 0,
            "door": None,
            "door_refused": "", "intake": [], "touched": [], "stopped": "", "failed": "", "spent": 0.0}


def run(budget: sc.Budget, work: pathlib.Path, *, dry_run: bool = False, staged_now=(),
        write: bool = True, today: dt.date | None = None, runner=None, names_cap: int | None = None) -> dict:
    """Read this run's floor names, land what two blind readers agree on, intake the
    floors touched. Returns the stage's report (counts, codes and company names only:
    never a dropped name, never a person's). `names_cap`: the run's own limit on names
    (the orchestrator's --floors-limit), never above NAMES_CAP."""
    today = today or dt.date.today()
    work = pathlib.Path(work)
    budget.dry_run = budget.dry_run or dry_run
    # A DRY RUN ASKS (under its own kinds, never counted against the week) and lands
    # nothing: the door is shown the verdicts and writes none of them
    write = write and not budget.dry_run
    rep = _report()
    if not llm.key():
        rep["no_key"] = True
        rep["stopped"] = "no ANTHROPIC_API_KEY: nothing was asked and nothing was written"
        return rep
    if sc.unpriced():
        rep["stopped"] = rep["failed"] = budget.failed = budget.stopped = sc.unpriced()
        return rep
    work.mkdir(parents=True, exist_ok=True)
    items = queue(staged_now, today, cap=names_cap)
    rep["names"] = len(items)
    rep["floors"] = len({p["file"] for it in items for p in it["pairs"]})
    merged: dict = {}                     # item key -> merged verdict
    calls_before = budget.calls
    for chunk in chunks(items):
        user = message(chunk)
        mt = room(len(chunk))
        # each prompt's LENGTH first (one too long skips this chunk, never the stage),
        # then both readers' worst cases reserved before the first is asked
        status, _why = sc.room_for(budget, STAGE, (READER_SYSTEM, user, mt), (SECOND_SYSTEM, user, mt))
        if status == "too_long":
            rep["too_long"] += 1
            continue
        if status != "ok":
            break
        rep["chunks"] += 1
        got = []
        for system, kind in ((READER_SYSTEM, KIND_READ), (SECOND_SYSTEM, KIND_SECOND)):
            answer, status = sc.call(budget, STAGE, system, user, kind, mt)
            if status != "ok":
                if status in ("too_long", "unusable"):
                    rep[status] += 1
                got = None
                break
            rows, void = rows_of(answer, chunk)
            if rows is None:
                rep["voided"] += 1
                got = None
                break
            got.append(rows)
        if got is None:
            if budget.stopped:
                break
            continue
        pairs = [(got[0].get(i), got[1].get(i)) for i in range(len(chunk))]
        tripped = tripwire(pairs)
        for it, (a, b) in zip(chunk, pairs):
            m = merge(a, b)
            if m is None:
                rep["unanswered"] += 1
                continue
            # a tripped chunk holds its COSTLY calls; its agreed vendors and suppliers land
            if tripped and (m["verdict"] in COSTLY or m.get("person")):
                m = _hold(m, "held_all_agreed")
            merged[it["key"]] = m
        if budget.stopped:
            break
    rep["calls"] = budget.calls - calls_before
    rep["left"] = len(items) - len(merged)
    rep["spent"] = round(budget.spent[STAGE], 4)
    rep["stopped"] = budget.stopped or budget.stage_stopped.get(STAGE, "")
    rep["failed"] = budget.failed
    by_key = {it["key"]: it for it in items}
    _guard(merged, by_key)
    verdicts = _verdicts(merged, by_key)
    if not verdicts:
        return rep
    by = f"agent:conf-scrub-ci-{today.isoformat()}"
    try:
        # unattended: every drop is kept in the public reads trail as a code
        door = rf.apply(verdicts, by, write, unattended=True)
    except SystemExit as exc:
        # never expected (every verdict and reason here is one the door takes); said,
        # and its words kept in the work folder only, since they may carry a name
        (work / "floors_door_refusal.txt").write_text(str(exc) + "\n")
        rep["door_refused"] = "the door refused this run's verdicts; nothing was written (see the work folder)"
        return rep
    rep["door"] = {k: door[k] for k in ("files", "vendor", "supplier", "agency", "dropped", "unsure",
                                        "persons_held", "suppliers_purged")}
    rep["door"]["purge_refused"] = bool(door.get("purge_refused"))
    # AN UNSURE IS HELD FOR A PERSON whatever made it one (the brief never offers it
    # again), so it is counted as held, by its code
    for m in merged.values():
        if m["verdict"] == "unsure":
            rep["held"][m["code"]] = rep["held"].get(m["code"], 0) + 1
        else:
            rep["landed"][m["verdict"]] = rep["landed"].get(m["verdict"], 0) + 1
    rep["persons"] = sum(1 for m in merged.values() if m.get("person") and m["verdict"] == "not_a_company")
    rep["persons_held"] = sum(1 for m in merged.values() if m.get("person") and m["verdict"] == "unsure")
    rep["dropped"] = sum(1 for m in merged.values() if m["verdict"] == "not_a_company")
    # THE HELD NAMES THE SUMMARY MAY SHOW: only one BOTH readers called a company
    # (vendor, supplier or agency), so neither thought it a person, a heading or a
    # thing it could not tell. Every other held name is counted, never shown: an
    # unflagged person's name read as "unsure" must not reach a public log.
    for k, m in merged.items():
        said = str(m.get("readers") or "").split("|")
        if m["verdict"] == "unsure" and not m.get("person") and len(said) == 2 \
                and all(x in rf.COMPANY_VERDICTS for x in said):
            it = by_key[k]
            rep["held_names"].append({"event": it["pairs"][0].get("event"), "name": it["name"], "code": m["code"]})
    # WHAT LANDED, FOR THE OWNER'S 5% SAMPLE: a name that landed as a company (vendor,
    # supplier, agency) and neither reader took for a person. A drop is never listed -
    # it may be a person's name - only counted.
    for k, m in merged.items():
        if m["verdict"] in rf.COMPANY_VERDICTS and not m.get("person"):
            it = by_key[k]
            rep["landed_names"].append({"event": it["pairs"][0].get("event"), "name": it["name"],
                                        "verdict": m["verdict"]})
    rep["touched"] = sorted({v["file"] for v in verdicts})
    # each floor's names THIS run's readers called a company: intake files a new supplier
    # off these alone (whole-scrub review, 2026-12-17: an older verdict on a floor it
    # touched was filed as well)
    judged: dict = {}
    for v in verdicts:
        if v["verdict"] in rf.COMPANY_VERDICTS:
            judged.setdefault(v["file"], []).append(v["name"])
    rep["intake"] = intake(rep["touched"], work, write=write, runner=runner, judged=judged)
    return rep


def _guard(merged: dict, by_key: dict) -> None:
    """The holds that look past one name: a drop of a name with a site of its own, more
    than half of a good floor dropped, and more supplier rows purged than one run may."""
    floors: dict = {}
    for k, m in merged.items():
        it = by_key[k]
        if m["verdict"] == "not_a_company" and not m.get("person") and it.get("website"):
            site, page = _host(it["website"]), _host(it.get("page"))
            if site and sc.registered(site) != sc.registered(page or ""):
                merged[k] = _hold(m, "held_has_site")
    for k, m in merged.items():
        if m["verdict"] == "not_a_company":
            for p in by_key[k]["pairs"]:
                floors.setdefault(p["file"], set()).add(k)
    for f, keys in floors.items():
        try:
            d = json.loads((_data() / f).read_text())
        except (OSError, ValueError):
            continue
        if (d.get("quality") == "good" or d.get("quality_was") == "good") and \
                len(keys) > MAJORITY_HOLD * max(1, len(d.get("exhibitors") or [])):
            for k in keys:
                merged[k] = _hold(merged[k], "held_floor_majority")
    drops = [(p["name"], p.get("event")) for k, m in merged.items() if m["verdict"] == "not_a_company"
             for p in by_key[k]["pairs"]]
    if drops:
        try:
            _keep, out = rf.purge_plan(drops)
        except (OSError, ValueError):
            out = []
        if len(out) > PURGE_HOLD:
            for k, m in list(merged.items()):
                if m["verdict"] == "not_a_company":
                    merged[k] = _hold(m, "held_purge")


def _verdicts(merged: dict, by_key: dict) -> list[dict]:
    """What the door is handed: one row per (file, name) the BRIEF gave, the verdict
    merged in code, the reason a sentence written here and its code (the admin desk's
    held-names tab finds a held_medium by it; a person's coded record never keeps it)."""
    out = []
    for k, m in merged.items():
        for p in by_key[k]["pairs"]:
            v = {"file": p["file"], "name": p["name"], "event": p.get("event"), "verdict": m["verdict"],
                 "why": why_sentence(m["code"]), "code": m["code"], "confidence": m["confidence"],
                 "readers": m["readers"]}
            for extra in ("disputed", "held"):
                if m.get(extra):
                    v[extra] = m[extra]
            if m.get("person"):
                v["person"] = True
            out.append(v)
    return out


# ------------------------------------------------------------------ intake

def intake_env() -> dict:
    """Intake's environment: this one's with every secret's name taken out (the API key
    first). It calls no model; nothing it runs should hold the key."""
    return render_fetch.browser_env()


def _run(argv: list, log: pathlib.Path) -> int:
    with log.open("a") as fh:
        return subprocess.run(argv, env=intake_env(), stdout=fh, stderr=fh, cwd=str(ROOT),
                              timeout=600).returncode


def intake(files: list, work: pathlib.Path, *, write: bool, runner=None, judged: dict | None = None) -> list[dict]:
    """conference_intake.py for each floor this run touched: a look (--dry-run) and,
    unless it would file more than INTAKE_HOLD new supplier rows, the real run. Always
    --no-hq-export --only-read --quiet --report-json, and --only-names: the names THIS
    run's readers called a company on that floor (`judged`, {file: [names]}), written to
    the work folder (untracked), so an older verdict on the floor files nothing.
    `runner(argv, log)` is the subprocess (a test's stand-in); the real one runs only on
    the repository's own data folder, since the subprocess can write no other."""
    if runner is None:
        if _data().resolve() != (ROOT / "data").resolve():
            return [{"file": f, "status": "skipped: the data folder is not the repository's"} for f in files]
        runner = _run
    out = []
    for f in files:
        try:
            d = json.loads((_data() / f).read_text())
        except (OSError, ValueError):
            out.append({"file": f, "status": "unreadable"})
            continue
        tag = d.get("event_tag")
        row = {"file": f, "event": tag}
        if not d.get("found") or d.get("quality") in ("menu", "doubtful") or not tag:
            row["status"] = "not yet: the floor still reads as a menu, or is no floor"
            out.append(row)
            continue
        log = work / f"intake_{f.replace('.json', '')}.log"
        report = work / f"intake_{f.replace('.json', '')}.json"
        names = work / f"intake_{f.replace('.json', '')}.names.json"
        names.write_text(json.dumps(sorted((judged or {}).get(f) or [])) + "\n")
        base = [sys.executable, str(HERE / "conference_intake.py"), str(_data() / f), "--event-tag", tag,
                "--no-hq-export", "--only-read", "--quiet", "--report-json", str(report),
                "--only-names", str(names)]
        rc = runner(base + ["--dry-run"], log)
        try:
            counts = json.loads(report.read_text())
        except (OSError, ValueError):
            counts = {}
        row["counts"] = {k: counts.get(k) for k in ("tagged", "new_suppliers", "candidates", "unread",
                                                    "no_verdict", "older_verdict", "contact", "marked",
                                                    "disputed")}
        if rc != 0:
            row["status"] = f"intake refused (exit {rc}); its words are in the work folder"
        elif (counts.get("new_suppliers") or 0) > INTAKE_HOLD:
            row["status"] = f"held: it would file {counts['new_suppliers']} new supplier rows (more than {INTAKE_HOLD})"
        elif not write:
            row["status"] = "looked only"
        else:
            rc = runner(base, log)
            row["status"] = "filed" if rc == 0 else f"intake refused (exit {rc}); its words are in the work folder"
            try:
                row["tagged_ids"] = json.loads(report.read_text()).get("tagged_ids") or []
            except (OSError, ValueError):
                row["tagged_ids"] = []
        out.append(row)
    return out


# ------------------------------------------------------------------ the summary

def summary_lines(rep: dict) -> list[str]:
    """The stage's lines for the run's public summary: counts, codes and the held
    company names, each line screened (scrub_common.screen). Never a dropped name."""
    out = [f"Floor names: {rep['names']} waiting on {rep['floors']} floor(s); {rep['chunks']} batch(es) read "
           f"in {rep['calls']} call(s), ${rep['spent']:.2f}."]
    if rep.get("no_key"):
        out.append("  " + rep["stopped"])
        return [sc.screen(x) for x in out]
    if rep["landed"]:
        out.append("  landed: " + ", ".join(f"{n} {v}" for v, n in sorted(rep["landed"].items())))
    if rep["persons"]:
        out.append(f"  {rep['persons']} were people's names: dropped, kept in the reading record only as "
                   f"a code, never shown")
    if rep.get("persons_held"):
        out.append(f"  {rep['persons_held']} may be people's names (a reader said so, not both at high "
                   f"confidence, or a hold caught it): taken off the floor, kept only as a code, no "
                   f"supplier row removed, never shown; held for you")
    if rep["held"]:
        out.append("  held for you: " + ", ".join(f"{n} ({why_sentence(c)})" for c, n in sorted(rep["held"].items())))
    for h in rep["held_names"][:60]:
        out.append(f"    {h['event']}: {h['name']} - {why_sentence(h['code'])}")
    for k, what in (("voided", "batch(es) voided (an answer echoed the wrong name)"),
                    ("unusable", "answer(s) paid for and unusable"),
                    ("too_long", "batch(es) too long to send"),
                    ("unanswered", "name(s) one reader did not answer: asked again next run"),
                    ("left", "name(s) not settled this run: they wait for the next")):
        if rep.get(k):
            out.append(f"  {rep[k]} {what}")
    if rep.get("door_refused"):
        out.append("  " + rep["door_refused"])
    for row in rep.get("intake") or []:
        out.append(f"  intake {row.get('event') or row['file']}: {row['status']}")
    if rep.get("stopped"):
        out.append(f"  stopped: {rep['stopped']}")
    return [sc.screen(x) for x in out]


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--max-usd", help="the run cap the shares are scaled from (default $%.2f)" % sc.MAX_USD)
    a = ap.parse_args(argv)
    b = sc.caps_from(usd=a.max_usd, per_week=False)
    items = queue()
    cs = chunks(items)
    worst = sum(sc.estimate(READER_SYSTEM, message(c), room(len(c)))
                + sc.estimate(SECOND_SYSTEM, message(c), room(len(c))) for c in cs)
    print(f"floor names: {len(items)} to read on {len({p['file'] for it in items for p in it['pairs']})} "
          f"floor(s), {len(cs)} batch(es) of at most {CHUNK}, {2 * len(cs)} call(s); worst case "
          f"${worst:.2f} against this stage's share of ${b.shares[STAGE]:.2f} (of a ${b.max_usd:.2f} run)")
    print("  nothing was asked, fetched or written. The stage runs only inside the weekly scrub.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
