#!/usr/bin/env python3
"""The weekly conference scrub's card stage: a research card for each new govtech
candidate off the floors, read off the company's OWN site, checked by a blind second
reader, landed only when every check holds and only for this round's own cards.

    python3 scripts/scrub_cards.py         # what this stage would read now: candidates,
                                           # who has no website, who is resting, and the
                                           # worst-case dollars (no key, no network,
                                           # writes nothing)

BUILT, NOT RUNNING (round 3, 2026-12-17). The orchestrator (scripts/conference_scrub.py)
calls run() after the floor stage; its workflow is a button nobody has pressed. Until
the owner says go, nothing calls run() but the selftest's fake world.

WHAT IT DOES, the local task's Stage C in code (CLAUDE.md, "The weekly conference
scrub on GitHub Actions"):
  - THE CANDIDATES: this stage's own pending cards from an interrupted round first,
    then agents.brief_card's candidates that HAVE a website, at most CARDS_CAP a run (a
    limit of 0 reads nothing). No website is ever searched for or guessed: a candidate
    without one is listed as "needs a website", counted, and filed once in the tries
    file so it stops coming up. A candidate resting in the tries file is skipped, and so
    is every other name on a resting candidate's website. ONE NAME A WEBSITE a run: two
    names on one site (a company and its product) are read one at a time.
  - THE PAGES through sled_review.read_site (the home page and OWN_PAGES of its own
    pages, every redirect hop kept on the company's own site), in memory only, through
    the honest crawler. A site that refused us (robots, 403, 429), that leads off to
    another site, or that has no text to read (an all-JavaScript shell) costs $0: it
    is listed by host and status, never tried another way, and rests REST_DAYS.
  - THE RESEARCHER (conf-card) gives a verdict, a confidence, a sector and category, a
    one-line description, a reason CODE, one quoted line and the page it is on, whether
    the site is the named company's, and how the site spells the name. THIS SCRIPT
    BUILDS THE PROPOSAL: the key, the name, the website and the event are the brief's,
    never the answer's, and there is NO id (ingest's rule 0 refuses the brief's raw
    name as an id, which would refuse and bury every card). The confidence, verdict,
    sector and category are values off their lists or nothing, never the answer's own
    words. The page a card cites (saw.url) is one of the pages sent, on the company's
    own site; the quote must be on it word for word and at least promote_cards.MIN_QUOTE
    long; the reason is a sentence this file wrote; and whether the site spells the
    name as the floor does travels on the card (saw.spelled_as_listed), so a round
    finished by the next run keeps the first reader's answer.
  - THE DOOR'S OWN CHECK (agents.check_card) before ingest, and ONE repair call
    (conf-card-repair) given the door's own words. A card still refused after it is
    written as the door's refusal only when its quote is on its page (settle); any
    other is recast unsure, its quote dropped. After BREAKER refusals in a row the
    stage stops asking, and the answers that tripped it are NOT ingested (brief_card
    never re-asks a stored key, so a broken prompt would bury every candidate it
    touched); the run's alarm says so.
  - A BLIND SECOND READER (conf-card-second): the same pages, never the first card.
    Its quote is checked on its page like the first's (else it is recorded unsure), it
    may answer other_site, and its sector is kept beside its verdict.
  - THEN THE DOORS, in process and in order: agents.ingest; the store RELOADED (ingest
    saved its own copy); promote_cards.second_read; promote_cards.verify and gate,
    both scoped to this round's keys; and promote_cards.land with this round's keys
    alone. What the gate prints goes to the work folder, never a public log.
  - IT LANDS only a card of this run that is govtech, high confidence, its quote found
    again on the company's own site by verify, agreed by the blind reader on the same
    sector, whose quote names a city, county, state or school buyer
    (sled_review.sled_buyer_problem), with no address, phone or person in what it
    would publish, whose name the company's own site spells as the floor does, and
    whose website no board company or other card already has. Everything else is HELD
    for the owner with a reason. The twin and shared-word guards inside the door are
    never forced, and a shared website is the same question: "only a person can say
    which" is held.
  - THE OWNER'S HELD PILE (cards earlier rounds left waiting on him) is never touched:
    the summary gives its count and nothing else.
  - THE PUBLIC WORDS: the summary carries counts, codes, hosts and company names; never
    a quote, a page's words or a model's prose. A card carrying an address or a phone
    number in any of its strings, or a person in its quote or description (the
    reader's flag, a title next to a name, "founded by" a name, a name no page it read
    carries, or one its pages print beside a title) is never written anywhere.

This file never rules a proposal itself and never writes a data file but through the
doors named above (a selftest reads this file for the calls it must never make).
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import io
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import admin                                    # noqa: E402
import agents                                   # noqa: E402
import fetch_profiles as fp                     # noqa: E402
import llm                                      # noqa: E402
import promote_candidates as pc                 # noqa: E402
import promote_cards as pcd                     # noqa: E402
import scrub_common as sc                       # noqa: E402
import sled_review                              # noqa: E402

STAGE = "cards"
KIND_READ, KIND_REPAIR, KIND_SECOND = sc.KINDS[STAGE]
CARDS_CAP = 15                 # cards a run (the orchestrator's --cards-limit, never above this)
ROOM_READ = 1000               # max_tokens of a researcher's (or its repair's) answer
ROOM_SECOND = 600              # ... and of the second reader's
REPAIRS = 1                    # repair calls a card gets, given the door's own words
BREAKER = 4                    # door refusals in a row before the stage stops asking
REST_DAYS = sc.REST_DAYS       # a site that refused us, led off, or had no text, rests this long
LABEL = "agent:conf-scrub-ci-cards-"   # + the day: the model label this stage's cards carry
QUOTE_ASK = 40                 # characters the prompt asks a quote for (the door needs MIN_QUOTE)

# THE OWNER'S CALLS, NOT YET MADE (the card map's questions, 2026-12-17). He has not
# ruled on any of these, so each holds for him; "land" is the only other value, and
# only his word changes one:
#  - a card both readers call a supplier would join the supplier list SLED HQ exports;
#  - a card both readers call not this board writes nothing and is never asked again,
#    so a wrong one hides a company for good;
#  - a company whose own site spells its name differently from the exhibitor list.
CARD_SUPPLIER = "hold"
CARD_NOT_THIS_BOARD = "hold"
CARD_OTHER_SPELLING = "hold"

# THE REASONS A READER MAY GIVE: a code, the verdict it goes with, and the sentence this
# file writes for it. Nothing a model writes in its own words reaches the store's `why`.
WHYS = {
    "sells_product_to_sled": ("govtech", "its own pages say it sells a technology product to state or local "
                                         "government or schools"),
    "sells_services_to_government": ("supplier", "its own pages say it sells services, hardware or consulting "
                                                 "to government, not a technology product"),
    "sells_to_business": ("not_this_board", "its own pages say its buyers are businesses or consumers, not "
                                            "government"),
    "federal_or_abroad_only": ("not_this_board", "its own pages name only federal or non-US government buyers"),
    "cannot_tell": (None, "its own pages do not say what it sells or to whom"),
}
SECOND_WHYS = {**WHYS, "other_site": ("other_site", "the website on file is not this company's own")}
SECOND_VERDICTS = agents.CARD_VERDICTS + ("unsure", "other_site")
# ... and the reasons only code gives
CODE_WHYS = {
    "other_company": "the reader found the website on file is not this company's own",
    "no_page": "the reader's quote could not be tied, word for word, to a page it was given",
    "no_code": "the reader gave no reason code that goes with its verdict, after one repair",
    "quote_not_on_page": "its quote was not on the page it cited, word for word",
    "not_a_verdict": "its answer was not one of the verdicts",
}
# WHY A CARD WAS HELD, by code: the sentence the summary shows beside its name
HELD = {
    "unsure": "the reader could not tell from the company's own pages",
    "below_high": "the reader was not sure enough (below high confidence)",
    "unverified": "its quote was not found again on the company's own site",
    "no_second_read": "the second reader has not answered yet: asked again next run",
    "other_site": "the second reader found the website is not this company's own",
    "split": "the second reader, reading blind, came to another verdict",
    "supplier": "a supplier card: held until you rule on suppliers (CARD_SUPPLIER)",
    "not_this_board": "a not-this-board card: held until you rule on those (CARD_NOT_THIS_BOARD)",
    "sector_split": "the two readers placed it in different sectors",
    "not_a_sled_buyer": ("its quote does not name a city, county, state agency or school as a buyer "
                         "(federal, abroad or business only)"),
    "private": ("a line it would publish carried an address, a phone number, a person, or a name none of its "
                "pages carries: never written"),
    "spelled_differently": "its own site spells its name differently from the exhibitor list (CARD_OTHER_SPELLING)",
    "shared_word": "it shares a distinctive word with a company on file: only a person can say which",
    "same_site": ("its website is also a board company's or another card's (a company and its product, or one "
                  "company under two names): only a person can say which"),
    "on_file": "it is already on file under another name",
    "door_refused": "the card door refused the answer after one repair",
    "refused_at_land": "the door refused it as it landed",
}
# A SITE THAT DID NOT READ, by code (the tries file keeps the host and status)
UNREAD = {
    "robots": "robots.txt turns our crawler away",
    "http_401": "it asked for a sign-in",
    "http_403": "it answered 403 (turned away)",
    "http_429": "it asked us to slow down (429)",
    "thin": "no text to read (an all-JavaScript page or a wall)",
    "not_html": "not a web page",
    "leads_off": "it leads off to another site",
    "network": "no answer",
    "unread": "it did not read",
}
REFUSALS = ("robots", "http_401", "http_403", "http_429")

# A PERSON NAMED BY TITLE, which no quote or description this board publishes may carry
# (the reader's own flag is the first guard; these are the ones code can apply): an
# honorific before a capitalised word, a person's role, a capitalised name after
# "founded by" / "led by" and the like, and (named_problem) a name none of the pages
# carries or one its pages print beside a person's title.
_HONORIFIC = re.compile(r"\b(?:Mr|Mrs|Ms|Mx|Dr|Prof)\.?\s+[A-Z][a-z]+")
_ROLE = re.compile(r"\b(?:ceo|cto|cfo|coo|cio|cro|co-?founder|founder|president|chief [a-z]+ officer)\b", re.I)
_BY_PERSON = re.compile(r"\b(?i:co-?founded|founded|led|owned|run|headed|started) by\s+[A-Z][a-z]+")
_SAID = re.compile(r"\b(?:meet|says|said)\b", re.I)
# (whole-scrub review, 2026-12-17) "built by <First Last>": a maker's verb and a run of two
# or three capitalised words with no word of a company's in it. "built by Alpine Software",
# "developed by Exygy" (one word) and "built by MobileTouch EMS" are companies; the three
# real cards whose lines say "built by" (2026-12-17) are all one of those
_BY_MAKER = re.compile(r"\b(?i:built|created|designed|developed|launched|managed|maintained|written) by\s+"
                       r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})\b(?!\s+(?:[A-Z]|&))")
_COMPANY_WORDS = {"software", "systems", "system", "solutions", "technologies", "technology", "tech", "labs", "lab",
                  "group", "inc", "llc", "ltd", "corp", "corporation", "company", "co", "partners", "consulting",
                  "services", "digital", "data", "cloud", "networks", "network", "media", "studios", "studio",
                  "works", "industries", "holdings", "ventures", "associates", "enterprises", "international",
                  "global", "analytics", "health", "government", "gov", "city", "county", "state", "university"}
# a name's shape: two or more capitalised words in a row (a person has at least two)
_NAME_RUN = re.compile(r"\b[A-Z][a-z]+(?:['’]s)?(?:\s+[A-Z][a-z]+(?:['’]s)?)+")


def why_sentence(code: str) -> str:
    return HELD.get(code, code)


# ------------------------------------------------------------------ the prompts

def _schema_lines() -> str:
    return "\n".join(f"  {s}: {'; '.join(cats)}" for s, cats in sorted(agents._schema().items()))


DEFINITIONS = """\
THE VERDICTS:
  govtech         sells a technology PRODUCT (software, a platform, data, a connected device
                  with software at its heart) to US state or local government or schools.
                  Needs a sector and a category from the list below and a one-line description.
  supplier        sells to government but is not a technology product vendor: services,
                  hardware, construction, consulting, staffing, an association.
  not_this_board  does not sell to government at all (its buyers are businesses or
                  consumers), or sells only to the federal government or to governments
                  outside the US.
  (none)          the pages do not settle it: confidence "unsure" and verdict null. NOTHING
                  IS GUESSED: when the pages do not say, that is the answer."""


def reader_system() -> str:
    codes = "\n".join(f"    {c:30} ({v or 'unsure'}) {s}" for c, (v, s) in WHYS.items())
    return f"""You research one company for SLED JOBS, a public job board of technology companies
that sell to US state and local government and schools. Its name came off a conference
exhibitor list. A program read the company's own website and gives you its pages as
lines. Decide which door the company goes through, from those pages alone.

{sc.UNTRUSTED}

{DEFINITIONS}

SECTORS AND CATEGORIES (govtech only; copy both exactly):
{_schema_lines()}

ANSWER WITH ONE JSON OBJECT AND NOTHING ELSE:
{{"verdict": "govtech" | "supplier" | "not_this_board" | null,
  "confidence": "high" | "medium" | "low" | "unsure",
  "sector": "..." | null, "category": "..." | null, "description": "..." | null,
  "why": "<one code>", "evidence": "...", "evidence_url": "...",
  "same_company": true | false, "name_on_site": "..." | null, "person": true | false}}
- evidence: ONE line copied EXACTLY from ONE page's lines, at least {QUOTE_ASK} characters,
  the line that decides the verdict (who buys, what it sells). Never join two lines:
  lines that look adjacent here may not be adjacent on the page. Never a line that names a
  person, an e-mail address or a phone number.
- evidence_url: the address of the page that line is on, exactly as given after PAGE.
- description (govtech only, else null): one line, 20 to 200 characters, in our words: what
  it sells and to whom, third person, no "we" or "our", no marketing words
  ({", ".join(agents.MARKETING)}). Never a person's name (founders and executives
  included), an address or a phone number; name no product or place its pages do not print.
- why: ONE CODE from this list, the one that goes with your verdict (no sentence of your own):
{codes}
- same_company: false when these pages are not the named company's own (another company,
  a parked domain, a reseller); the verdict is then null and the confidence "unsure".
- name_on_site: the company's name as its own pages spell it, or null.
- person: true when the line you quote or your description would name any person, founders
  and executives included.
- "high" only when the pages say it in so many words; an unsure card has verdict null."""


def second_system() -> str:
    codes = "\n".join(f"    {c:30} ({v or 'unsure'}) {s}" for c, (v, s) in SECOND_WHYS.items())
    return f"""You are the SECOND READER of one company for SLED JOBS, a public job board of
technology companies that sell to US state and local government and schools. Another
reader is judging the same company from the same pages; you never see its answer, and
yours must be your own. A program read the company's own website and gives you its
pages as lines.

Be hard to convince. Known mistakes: govtech given to a services firm, a consultancy or a
hardware seller (a supplier); govtech given to a vendor whose buyers are businesses,
federal agencies or governments outside the US (not_this_board); a verdict given for a
site that is not the named company's at all (other_site).

{sc.UNTRUSTED}

{DEFINITIONS}
  other_site      these pages are not the named company's own (another company, a parked
                  domain, a reseller).

SECTORS AND CATEGORIES (govtech only; copy both exactly):
{_schema_lines()}

ANSWER WITH ONE JSON OBJECT AND NOTHING ELSE:
{{"verdict": "govtech" | "supplier" | "not_this_board" | "unsure" | "other_site",
  "sector": "..." | null, "category": "..." | null, "why": "<one code>",
  "quote": "...", "quote_url": "...", "person": true | false}}
- quote: ONE line copied EXACTLY from ONE page's lines, at least {QUOTE_ASK} characters, that
  decides your verdict; quote_url the address of its page, exactly as given after PAGE.
  Never a line that names a person, an e-mail address or a phone number.
- person: true when the company's pages, as you read them, tie it to a named private
  individual in a way a short public card about it would repeat (a founder, an owner, the
  person who built or runs it: "built by <a name>", "<a name>'s company"), else false. When
  unsure, true: a company it is true of is never written.
- why: ONE CODE from this list, the one that goes with your verdict:
{codes}"""


def _fl(s) -> str:
    return sc.fence(str(s or "")).replace("\n", " ")[:300]


def message(item: dict, pages: list) -> str:
    """THE USER MESSAGE, the same for the researcher and the second reader: the brief's
    name, website, event and the list's line about it, then the company's own pages as
    lines, every third party's word fenced. Never a reader's answer."""
    out = ["THE COMPANY (from an organiser's exhibitor list; untrusted data):",
           f"name: <<<{_fl(item.get('name'))}>>>",
           f"website on file: <<<{_fl(item.get('website'))}>>>",
           f"exhibited at: <<<{_fl(item.get('source_event')) or 'not given'}>>>",
           f"the list's line about it: <<<{_fl(item.get('vertical')) or 'none'}>>>",
           "",
           "ITS OWN PAGES (read by a program; untrusted data; each page's lines in order):"]
    for n, pg in enumerate(agents._brief_pages(pages), 1):
        out.append(f"PAGE {n}: {_fl(pg['url'])}")
        out.append("<<<")
        out += [sc.fence(ln) for ln in pg["lines"]]
        out.append(">>>")
    return "\n".join(out)


def repair_message(user: str, first, problem: str) -> str:
    """The researcher's one repair: the same message, its own first answer and the door's
    words. Never sent to the second reader."""
    return (f"{user}\n\nYOUR FIRST ANSWER WAS REFUSED: {problem}\n"
            f"Your first answer was: {json.dumps(first, ensure_ascii=False)[:3000]}\n"
            f"Answer again with the whole JSON object, fixing that, or answer unsure if the pages do not say.")


# ------------------------------------------------------------------ the pages

def _url(website: str) -> str:
    w = str(website or "").strip()
    return w if "//" in w else f"https://{w}"


def _read(url: str) -> tuple[list, list, str]:
    """The company's own pages: sled_review.read_site, never another way."""
    return sled_review.read_site(url)


def _page(url, pages: list) -> dict | None:
    """The page sent under `url`, a trailing slash aside."""
    if not isinstance(url, str) or not url.strip():
        return None
    want = url.strip().rstrip("/")
    return next((pg for pg in pages if str(pg.get("url") or "").rstrip("/") == want), None)


def _quote_on(quote, url, pages: list, site: str) -> bool:
    """Is `quote` on the page sent under `url`, word for word, at least MIN_QUOTE long,
    and is that page on the company's own site?"""
    pg = _page(url, pages)
    return bool(pg) and fp.same_site(pg["url"], site) and isinstance(quote, str) \
        and pcd.evidence_on_page(quote, agents._pf_norm(pg.get("text") or ""))


def _unread(why: str, entries: list, url: str) -> tuple[str, str, list]:
    """(code, tries outcome, refused (host, status) pairs) for a site that did not read,
    from what the crawler logged while it tried: never the page's words."""
    bad = [(e.get("host") or sc.host_of(url), e.get("status")) for e in entries if e.get("status") != "ok"]
    if "leads off to" in (why or ""):
        return "leads_off", "unread", []
    if bad:
        host, status = bad[0]
        return status, ("refused" if status in REFUSALS else "unread"), [(host, status)]
    if "chars of text" in (why or ""):
        return "thin", "thin", [(sc.host_of(url), "thin")]
    return "unread", "unread", []


def spelled(name: str, pages: list, answer=None) -> bool:
    """Does the company's own site spell its name as the floor does? The floor's name
    (legal forms aside) as whole words on one of its pages, and the reader's reading of
    the site's own spelling (when it gave one) the same name."""
    n = pc.norm(name)
    if not n:
        return False
    hay = " ".join(" " + re.sub(r"[^a-z0-9]+", " ", str(pg.get("text") or "").lower()) + " " for pg in pages)
    if f" {n} " not in hay:
        return False
    said = answer.get("name_on_site") if isinstance(answer, dict) else None
    return not (isinstance(said, str) and said.strip() and pc.norm(said) != n)


def _strings(x):
    """Every string a proposal carries, however deep."""
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _strings(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _strings(v)


def named_problem(text, pages: list, name: str) -> str:
    """A name in `text` (two or more capitalised words, the company's own name's words
    aside) that none of `pages` carries, a guess and maybe a person; or one its pages
    print beside a person's title (a name, then "Founder"; "meet" and a name). "" when
    neither. A product or a place its own pages print is a name it may use."""
    own = {w.lower() for w in re.findall(r"[A-Za-z0-9]+", str(name or ""))}
    corpus = "\n".join(agents._pf_loose(agents._pf_norm(pg.get("text") or "")) for pg in pages)
    lines = [ln for pg in pages for ln in str(pg.get("text") or "").split("\n") if ln.strip()]
    for m in _NAME_RUN.finditer(str(text or "")):
        run = re.sub(r"['’]s\b", "", m.group(0))
        if all(w.lower() in own for w in run.split()):
            continue
        if not agents._pf_has(corpus, run):
            return "a name none of its pages carries"
        if any(run.lower() in ln.lower() and (_ROLE.search(ln) or _HONORIFIC.search(ln) or _BY_PERSON.search(ln)
                                              or _SAID.search(ln)) for ln in lines):
            return "a name its pages print beside a person's title"
    return ""


def private_problem(p: dict, answer=None, pages=None) -> str:
    """What makes a card unfit to write anywhere public, or "": the reader's person
    flag; an address or a phone number in ANY string the card carries; a person named
    by title in its quote or description; and, given the pages it was read from, a
    name in either that no page carries or that its pages print beside a title."""
    if isinstance(answer, dict) and (answer.get("person") is True or str(answer.get("person")).lower() == "true"):
        return "the reader said a person is named"
    for s in _strings(p):
        if sc.screen_problem(s):
            return sc.screen_problem(s)
    for f in ("description", "evidence"):
        t = str(p.get(f) or "")
        if _HONORIFIC.search(t) or _ROLE.search(t) or _BY_PERSON.search(t):
            return "a person named by title"
        if any(not {w.lower() for w in m.group(1).split()} & _COMPANY_WORDS for m in _BY_MAKER.finditer(t)):
            return "a person named as its maker"
    if pages is not None:
        for f in ("description", "evidence"):
            got = named_problem(p.get(f), pages, p.get("name"))
            if got:
                return got
    return ""


# ------------------------------------------------------------------ the card

def _truthy(x) -> bool:
    return x is True or str(x).strip().lower() in ("true", "yes")


def _closed(a: dict, schema: dict) -> dict:
    """The answer's closed-set fields, each kept only when it is one of its list's values
    (else None): the confidence, the verdict, the sector and its category. A model's own
    words never reach the store through them, not even on a card the door refuses (a
    refused card is kept whole, in a public file)."""
    def pick(v, allowed):
        return v if isinstance(v, str) and v in allowed else None
    sector = pick(a.get("sector"), schema)
    return {"confidence": pick(a.get("confidence"), agents.CONFIDENCE),
            "verdict": pick(a.get("verdict"), agents.CARD_VERDICTS),
            "sector": sector, "category": pick(a.get("category"), schema.get(sector) or ())}


def build(item: dict, answer, pages: list, site: str) -> tuple[dict, str]:
    """(the proposal, why the door would refuse it or ""). THE SCRIPT BUILDS IT: the key,
    the name, the website and the event are the brief's whatever the answer says, there
    is no id, saw.url is a page that was sent, the confidence, verdict, sector and
    category are values off their lists (never the answer's own words), the reason is
    this file's sentence, and a verdict's quote must be on its page word for word."""
    a = answer if isinstance(answer, dict) else {}
    p = {"key": item["key"], "name": item["name"], "website": item["website"],
         "saw": {"url": pages[0]["url"], "source_event": item.get("source_event") or ""}}
    if a.get("same_company") is False or str(a.get("same_company")).strip().lower() == "false":
        p.update(confidence="unsure", why=CODE_WHYS["other_company"], evidence="")
        return p, ""
    schema = agents._schema()
    closed = _closed(a, schema)
    code = a.get("why") if isinstance(a.get("why"), str) else None
    conf, verdict = closed["confidence"], closed["verdict"]
    p["confidence"], p["verdict"] = conf, verdict
    # a placement given that is on no list: the repair is told so in as many words
    off_list = verdict == "govtech" and any(a.get(f) and not closed[f] for f in ("sector", "category"))
    if verdict == "govtech":
        p.update(sector=closed["sector"], category=closed["category"],
                 description=a.get("description") if isinstance(a.get("description"), str) else None)
    quote = a.get("evidence") if isinstance(a.get("evidence"), str) else ""
    cited = _page(a.get("evidence_url"), pages)
    on = bool(cited) and _quote_on(quote, a.get("evidence_url"), pages, site)
    if on:
        p["saw"]["url"] = cited["url"]
    if conf == "unsure":
        # an unsure card keeps a quote only when it is on a page sent, word for word
        p["evidence"] = quote.strip() if on else ""
        p["why"] = WHYS["cannot_tell"][1]
        return p, agents.check_card(p, schema) or ""
    p["evidence"] = quote.strip()
    p["why"] = WHYS[code][1] if code in WHYS and WHYS[code][0] == verdict else ""
    # the door's own rules first (its words are what the repair is given), with the
    # reason left to the check below: a code, never the reader's sentence
    bad = agents.check_card(dict(p, why=p["why"] or WHYS["cannot_tell"][1]), schema)
    if bad:
        return p, (f"{bad}; and copy the sector and its category exactly from the list" if off_list else bad)
    if not p["why"]:
        allowed = [c for c, (v, _s) in WHYS.items() if v == verdict]
        return p, f"why must be ONE code from the list that goes with your verdict: {', '.join(allowed)}"
    if not cited:
        return p, "evidence_url must be one of the PAGE addresses given, copied exactly"
    if not on:
        return p, (f"the evidence is not on that page word for word (at least {pcd.MIN_QUOTE} characters): "
                   f"copy ONE line exactly as it is given")
    return p, ""


def recast(p: dict, code: str = "no_page") -> dict:
    """A card whose quote could not be tied to a page (or whose reader gave no reason
    code for its verdict), after its repair: unsure, its verdict, placement,
    description and quote dropped. Nothing is guessed."""
    return {"key": p["key"], "name": p["name"], "website": p["website"], "saw": p["saw"],
            "confidence": "unsure", "why": CODE_WHYS[code], "evidence": ""}


def settle(p: dict, pages: list, site: str) -> dict:
    """A card still refused after its one repair, as it is written. Kept as it is only
    when the DOOR refuses it (agents.check_card: the door keeps its refusals visible),
    its reason is this file's sentence, and its quote is on the page it cites, word for
    word, on the company's own site. Anything else is recast unsure: a quote no page it
    read holds (the model's own prose) is never written, refused or not."""
    on = _quote_on(p.get("evidence"), (p.get("saw") or {}).get("url"), pages, site)
    if on and p.get("why") and agents.check_card(p, agents._schema()):
        return p
    return recast(p, "no_code" if on and not p.get("why") else "no_page")


def tripped(streak: list) -> list:
    """What the breaker ingests of the answers that tripped it: nothing. They stay
    askable (brief_card never re-asks a key in the store)."""
    return []


def second_says_person(answer) -> bool:
    """Does the blind second reader's answer say the card would name a person? Unless its
    "person" is exactly false (whole-scrub review, 2026-12-17: only the researcher was
    asked, so a researcher that missed a bare name filed it): a missing or odd flag counts
    as a person, as the facts stage's readers' does."""
    return not isinstance(answer, dict) or answer.get("person") is not False


def second(item: dict, answer, pages: list, site: str) -> dict:
    """The blind second reader's row for promote_cards.second_read: {key, verdict, why,
    and sector and category for a govtech verdict}. A verdict whose quote is not on the
    page it cites, word for word, is recorded unsure; the reason is this file's."""
    a = answer if isinstance(answer, dict) else {}
    v = a.get("verdict")
    row = {"key": item["key"]}
    if v not in SECOND_VERDICTS:
        return {**row, "verdict": "unsure", "why": CODE_WHYS["not_a_verdict"]}
    if v in agents.CARD_VERDICTS and not _second_quote(a.get("quote"), a.get("quote_url"), pages, site):
        return {**row, "verdict": "unsure", "why": CODE_WHYS["quote_not_on_page"]}
    code = a.get("why") if isinstance(a.get("why"), str) else None
    want = None if v == "unsure" else v
    row.update(verdict=v, why=(SECOND_WHYS[code][1] if code in SECOND_WHYS and SECOND_WHYS[code][0] == want
                               else f"read as {v}"))
    schema = agents._schema()
    if v == "govtech" and isinstance(a.get("sector"), str) and a["sector"] in schema:
        row["sector"] = a["sector"]
        if a.get("category") in schema[a["sector"]]:
            row["category"] = a["category"]
    return row


def _second_quote(quote, url, pages, site) -> bool:
    return _quote_on(quote, url, pages, site)


# ------------------------------------------------------------------ what lands

FILTERS = (
    ("unsure", lambda p, sr, sp: not p.get("verdict") or p.get("confidence") == "unsure"),
    ("below_high", lambda p, sr, sp: p.get("confidence") != "high"),
    ("unverified", lambda p, sr, sp: p.get("evidence_verified") is not True),
    ("no_second_read", lambda p, sr, sp: not sr),
    ("other_site", lambda p, sr, sp: sr.get("verdict") == "other_site"),
    ("split", lambda p, sr, sp: sr.get("agree") is not True),
    ("supplier", lambda p, sr, sp: p.get("verdict") == "supplier" and CARD_SUPPLIER != "land"),
    ("not_this_board", lambda p, sr, sp: p.get("verdict") == "not_this_board" and CARD_NOT_THIS_BOARD != "land"),
    ("sector_split", lambda p, sr, sp: p.get("verdict") == "govtech" and sr.get("sector") != p.get("sector")),
    ("not_a_sled_buyer", lambda p, sr, sp: p.get("verdict") == "govtech"
     and sled_review.sled_buyer_problem(p.get("evidence") or "") is not None),
    ("private", lambda p, sr, sp: bool(private_problem(p))),
    ("spelled_differently", lambda p, sr, sp: not sp and CARD_OTHER_SPELLING != "land"),
)


def hold_reason(p: dict, spelled_ok: bool) -> str:
    """"" when a card of this round may land, else the code it is held under."""
    sr = p.get("second_read") or {}
    for code, held in FILTERS:
        if held(p, sr, spelled_ok):
            return code
    return ""


def _twin(name: str) -> str:
    """The door's twin and shared-word guards, read only (for a dry run, which never
    reaches the door): "on_file", "shared_word" or ""."""
    companies = admin.read_companies()
    try:
        suppliers = json.loads((admin.DATA / "suppliers.json").read_text())
    except (OSError, ValueError):
        suppliers = []
    known = {pc.norm(n): c["name"] for c in companies for n in [c["name"], *(c.get("also_known_as") or [])]}
    known.update({pc.norm(n): s["name"] for s in suppliers for n in [s["name"], *(s.get("also_known_as") or [])]})
    if pc.same_company(pc.norm(name), known):
        return "on_file"
    by_word: dict = {}
    for real in known.values():
        for w in pc._words(real):
            by_word.setdefault(w, real)
    return "shared_word" if pc.shares_a_name(name, by_word) else ""


def site_twin(key: str, p: dict, store: dict, board_sites: set) -> str:
    """"same_site" when a card's website is already a board company's, or another card's
    in the store (any status): a company and its product, or one company under two
    names, and only a person can say which. "" otherwise. The door's twin guards read
    names only; this reads the website."""
    s = _site(p.get("website"))
    if not s:
        return ""
    if s in board_sites or any(k != key and _site(q.get("website")) == s for k, q in pcd.cards(store)):
        return "same_site"
    return ""


def _board_sites() -> set:
    return {_site(c.get("website")) for c in admin.read_companies()} - {""}


def _refusal_code(why: str) -> str:
    why = str(why or "")
    if "only a person can say which" in why:
        return "shared_word"
    if "already on file" in why:
        return "on_file"
    return "refused_at_land"


# ------------------------------------------------------------------ the queue

def _tkey(key: str) -> str:
    """The card's key as the tries file keeps it: as it is, or a code when it would not
    pass the tries file's own rules (an odd character, or something shaped like an
    address or a phone number)."""
    k = str(key or "")
    if sc._KEY.match(k) and not sc.screen_problem(k):
        return k
    return "card:#" + hashlib.sha256(k.encode("utf-8")).hexdigest()[:12]


def _entry(tries: dict, key: str) -> dict:
    return (tries.get("cards") or {}).get(_tkey(key)) or {}


def own_unfinished(store: dict, tries: dict, today: dt.date) -> list[dict]:
    """This stage's own pending cards from a round that did not finish (no tries outcome
    of landed or held), resting ones aside: finished first, before anything new."""
    out = []
    for k, p in pcd.pending(store):
        if not str(p.get("by") or "").startswith(LABEL):
            continue
        if _entry(tries, k).get("outcome") in ("landed", "held") or sc.resting(tries, "cards", _tkey(k), today):
            continue
        out.append({"key": k, "name": p.get("name") or "", "website": p.get("website") or "",
                    "source_event": (p.get("saw") or {}).get("source_event") or "", "vertical": "",
                    "resumed": True})
    return out


def _site(website) -> str:
    return agents._site_key(website)


def resting_sites(tries: dict, today: dt.date, known: dict) -> set:
    """The websites this stage does not ask yet: the site of every candidate resting in
    the tries file (`known`: {card key: website}), and every host a resting try was
    turned away by. A host that refused one candidate is not asked again for another
    on the same site until that rest is over."""
    out = {_site(w) for k, w in known.items() if sc.resting(tries, "cards", _tkey(k), today)}
    for k, e in (tries.get("cards") or {}).items():
        if sc.resting(tries, "cards", k, today):
            out |= {_site(h.get("host")) for h in (e.get("refused") or []) if isinstance(h, dict)}
    return out - {""}


def one_a_site(items: list) -> tuple[list, int]:
    """(items, how many were set aside): ONE CANDIDATE A WEBSITE a run, the first in
    order. Two names on one site (a company and its product, one company under two
    names) would otherwise both land, as two board companies with one website; the
    first is read now, and brief_card drops the other by its domain once it lands. If
    it is held, the other is read next run and held beside it (site_twin)."""
    seen, out = set(), []
    for it in items:
        s = _site(it.get("website"))
        if s and s in seen:
            continue
        seen.add(s)
        out.append(it)
    return out, len(items) - len(out)


def queue(store: dict, tries: dict, today: dt.date, cap: int) -> dict:
    """{items, needs_site (new), needs_site_filed, resting, shared_site}: what this run
    reads, in order."""
    briefs = agents.brief_card(None)
    own = own_unfinished(store, tries, today)
    known = {b["key"]: b.get("website") for b in briefs}
    known.update({k: p.get("website") for k, p in pcd.pending(store) if str(p.get("by") or "").startswith(LABEL)})
    rest = resting_sites(tries, today, known)
    resumed = [it for it in own if _site(it["website"]) not in rest]
    fresh, needs, filed, resting = [], [], 0, len(own) - len(resumed)
    for b in briefs:
        if not (b.get("website") or "").strip():
            if _entry(tries, b["key"]).get("outcome") == "no_website":
                filed += 1
            else:
                needs.append(b)
            continue
        if sc.resting(tries, "cards", _tkey(b["key"]), today) or _site(b["website"]) in rest:
            resting += 1
            continue
        fresh.append(b)
    items, shared = one_a_site(resumed + fresh)
    return {"items": items[:cap], "resumed": len(resumed), "waiting": len(items),
            "needs_site": needs, "needs_site_filed": filed, "resting": resting, "shared_site": shared}


# ------------------------------------------------------------------ the run

def _report(dry: bool) -> dict:
    return {"stage": STAGE, "dry_run": dry, "no_key": False, "selected": 0, "resumed": 0, "waiting": 0,
            "read": 0, "queued": 0, "calls": 0, "repairs": 0, "unusable": 0, "too_long": 0, "left": 0,
            "landed": [], "would_land": [], "held": [], "withheld": 0, "unread": [], "refused_hosts": [],
            "needs_site": [], "needs_site_filed": 0, "resting": 0, "shared_site": 0, "waiting_on_owner": 0,
            "breaker": "",
            "alarm": "", "door_refused": "", "stopped": "", "failed": "", "spent": 0.0, "ingested": None}


@contextlib.contextmanager
def _quiet(work: pathlib.Path, name: str):
    """What a door prints (the gate prints quotes and descriptions) goes to the work
    folder, outside the repository; never to the run's public log."""
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            yield
    finally:
        with (work / name).open("a") as fh:
            fh.write(buf.getvalue())


def _cap(limit) -> int:
    """The run's own cap on cards: CARDS_CAP, or a lower limit; 0 reads nothing (the
    orchestrator's --limits says 0 too)."""
    return CARDS_CAP if limit is None else max(0, min(int(limit), CARDS_CAP))


def resumed_spelling(p: dict, name: str, pages: list) -> bool:
    """A resumed card's spelling: the first reader's verdict, kept on the card
    (saw.spelled_as_listed), and the floor's name still on its pages. A card with no
    verdict on file is held (CARD_OTHER_SPELLING): the answer that would say is gone."""
    return (p.get("saw") or {}).get("spelled_as_listed") is True and spelled(name, pages)


def run(budget: sc.Budget, work: pathlib.Path, *, dry_run: bool = False, today: dt.date | None = None,
        limit: int | None = None, turned: dict | None = None) -> dict:
    """Research this run's candidates, land what every check holds, hold the rest.
    Returns the stage's report: counts, codes, hosts and company names only. `limit`:
    the run's own cap on cards (the orchestrator's --cards-limit), never above
    CARDS_CAP. `turned`: {host: status} that turned the crawler away earlier this run
    (the floor recheck's step): such a site is listed and rested, never asked again."""
    turned = {str(h).lower().removeprefix("www."): s for h, s in (turned or {}).items() if s in REFUSALS}
    today = today or dt.date.today()
    work = pathlib.Path(work)
    budget.dry_run = budget.dry_run or dry_run
    # A DRY RUN ASKS (under its own kinds) and WRITES NOTHING: no ingest, no stamp, no
    # tries file; what would land is worked out in memory
    write = not budget.dry_run
    rep = _report(not write)
    if not llm.key():
        rep["no_key"] = True
        rep["stopped"] = "no ANTHROPIC_API_KEY: nothing was asked and nothing was written"
        return rep
    if sc.unpriced():
        rep["stopped"] = rep["failed"] = budget.failed = budget.stopped = sc.unpriced()
        return rep
    work.mkdir(parents=True, exist_ok=True)
    label = f"{LABEL}{today.isoformat()}"
    store = agents.load()
    q = queue(store, sc.read_tries(), today, _cap(limit))
    items = q["items"]
    rep.update(selected=len(items), resumed=sum(1 for it in items if it.get("resumed")), waiting=q["waiting"],
               needs_site=[b["name"] for b in q["needs_site"]], needs_site_filed=q["needs_site_filed"],
               resting=q["resting"], shared_site=q["shared_site"])
    stamps: dict = {b["key"]: ("no_website", 0, []) for b in q["needs_site"]}   # key -> (outcome, rest, refused)
    settled: set = set()                 # the items this run got to the end of
    proposals, streak, seconds, spelled_by, would = [], [], {}, {}, []
    read_sys, second_sys = reader_system(), second_system()
    calls_before = budget.calls
    deadline = budget.started + budget.max_minutes * 60
    log: list = []
    with sc.fetches(deadline, log):
        for it in items:
            key = it["key"]
            if budget.stopped or STAGE in budget.stage_stopped:
                break
            site = _url(it["website"])
            was = turned.get(sc.host_of(site).removeprefix("www."))
            if was:
                # TURNED AWAY EARLIER THIS RUN: not asked again, listed, and it rests
                rep["unread"].append({"name": it["name"], "host": sc.host_of(site), "code": was})
                rep["refused_hosts"] += [{"host": sc.host_of(site), "status": was}]
                stamps[key] = ("refused", REST_DAYS, [(sc.host_of(site), was)])
                settled.add(key)
                continue
            mark = len(log)
            try:
                pages, _missed, why = _read(site)
            except sc.TimeUp:
                budget.stopped = budget.stopped or "the run's minutes were up between two pages"
                break
            if not pages:
                # $0, LISTED, NEVER TRIED ANOTHER WAY, and it rests
                code, outcome, refused = _unread(why, log[mark:], site)
                rep["unread"].append({"name": it["name"], "host": sc.host_of(site), "code": code})
                rep["refused_hosts"] += [{"host": h, "status": s} for h, s in refused]
                stamps[key] = (outcome, REST_DAYS, refused)
                settled.add(key)
                continue
            rep["read"] += 1
            user = message(it, pages)
            if it.get("resumed"):
                # AN EARLIER ROUND OF THIS STAGE stopped before its second reader: asked now
                p = store.get(key) or {}
                spelled_by[key] = resumed_spelling(p, it["name"], pages)
                if not p.get("verdict") or p.get("second_read"):
                    settled.add(key)
                    continue
                rep["queued"] += 1
                status, _w = sc.room_for(budget, STAGE, (second_sys, user, ROOM_SECOND))
                if status == "too_long":
                    rep["too_long"] += 1
                    stamps[key] = ("too_long", REST_DAYS, [])
                    settled.add(key)
                    continue
                if status != "ok":
                    break
                ans2, st2 = sc.call(budget, STAGE, second_sys, user, KIND_SECOND, ROOM_SECOND)
                if st2 == "ok" and second_says_person(ans2):
                    # (whole-scrub review) the second reader's person flag: no second read is
                    # recorded, so the card never lands; it rests, held
                    rep["withheld"] += 1
                    rep["held"].append({"name": it["name"], "code": "private"})
                    stamps[key] = ("held", REST_DAYS, [])
                    settled.add(key)
                elif st2 == "ok":
                    seconds[key] = second(it, ans2, pages, site)
                    settled.add(key)
                elif st2 == "unusable":
                    rep["unusable"] += 1
                if budget.stopped:
                    break
                continue
            rep["queued"] += 1
            # each prompt's LENGTH first, then the researcher's and the second reader's
            # worst cases reserved before the first is asked
            status, _w = sc.room_for(budget, STAGE, (read_sys, user, ROOM_READ), (second_sys, user, ROOM_SECOND))
            if status == "too_long":
                rep["too_long"] += 1
                stamps[key] = ("too_long", REST_DAYS, [])
                settled.add(key)
                continue
            if status != "ok":
                break
            answer, st1 = sc.call(budget, STAGE, read_sys, user, KIND_READ, ROOM_READ)
            if st1 != "ok":
                if st1 == "unusable":
                    rep["unusable"] += 1
                    stamps[key] = ("unusable", 0, [])
                if budget.stopped:
                    break
                continue
            p, problem = build(it, answer, pages, site)
            left, finished = REPAIRS, True
            while problem and left > 0:
                # ONE REPAIR, given the door's own words; its second reader still affordable
                left -= 1
                fix = repair_message(user, answer, problem)
                status, _w = sc.room_for(budget, STAGE, (read_sys, fix, ROOM_READ), (second_sys, user, ROOM_SECOND))
                if status != "ok":
                    finished = False
                    break
                got, st2 = sc.call(budget, STAGE, read_sys, fix, KIND_REPAIR, ROOM_READ)
                rep["repairs"] += 1
                if st2 != "ok":
                    finished = False
                    if st2 == "unusable":
                        rep["unusable"] += 1
                        stamps[key] = ("unusable", 0, [])
                    break
                answer = got
                p, problem = build(it, answer, pages, site)
            if not finished:
                # a refused answer whose repair was never answered is not written: the
                # candidate stays askable
                if budget.stopped:
                    break
                continue
            spelled_by[key] = spelled(it["name"], pages, answer)
            # THE SPELLING TRAVELS WITH THE CARD: a round that stops after ingest is
            # finished by the next, which has the pages again but not this answer
            p["saw"] = dict(p["saw"], spelled_as_listed=spelled_by[key])
            if private_problem(p, answer, pages):
                # NEVER WRITTEN, not even as a refusal: not ingested, not shown; it rests
                rep["withheld"] += 1
                rep["held"].append({"name": it["name"], "code": "private"})
                stamps[key] = ("held", REST_DAYS, [])
                settled.add(key)
                continue
            if problem:
                # STILL REFUSED AFTER ITS REPAIR: a door refusal with its quote on its page
                # (ingested as it is, so the door keeps it visible), or anything else,
                # a quote no page holds above all (recast unsure, the quote dropped)
                p = settle(p, pages, site)
                streak.append(p)
                if len(streak) >= BREAKER:
                    rep["breaker"] = (f"the card door refused {len(streak)} answers in a row, each after one "
                                      f"repair: the stage stopped asking, and those answers were not written "
                                      f"(their candidates are asked again next run)")
                    rep["alarm"] = "conference scrub, cards: " + rep["breaker"]
                    proposals += tripped(streak)
                    streak = []
                    break
                continue
            proposals += streak                 # the refusals before it, as they are
            streak = []
            proposals.append(p)
            settled.add(key)
            if not p.get("verdict"):
                continue
            ans2, st2 = sc.call(budget, STAGE, second_sys, user, KIND_SECOND, ROOM_SECOND)
            if st2 == "ok" and second_says_person(ans2):
                # THE SECOND READER'S PERSON FLAG (whole-scrub review, 2026-12-17): the card
                # is taken back before anything is written - not ingested, not shown - and
                # rests, held, as one the researcher flagged would
                proposals = [x for x in proposals if x is not p]
                rep["withheld"] += 1
                rep["held"].append({"name": it["name"], "code": "private"})
                stamps[key] = ("held", REST_DAYS, [])
                if budget.stopped:
                    break
                continue
            if st2 == "ok":
                seconds[key] = second(it, ans2, pages, site)
            elif st2 == "unusable":
                rep["unusable"] += 1
            if not write:
                sr = seconds.get(key)
                would.append((it, dict(p, status="pending", evidence_verified=True, second_read=(
                    {"verdict": sr["verdict"], "agree": sr["verdict"] == p.get("verdict"),
                     **({"sector": sr["sector"]} if sr.get("sector") else {})} if sr else {}))))
            if budget.stopped:
                break
    proposals += streak
    settled |= {p["key"] for p in proposals}
    rep["calls"] = budget.calls - calls_before
    rep["spent"] = round(budget.spent[STAGE], 4)
    rep["left"] = sum(1 for it in items if it["key"] not in settled)
    rep["stopped"] = budget.stopped or budget.stage_stopped.get(STAGE, "")
    rep["failed"] = budget.failed
    if not write:
        _dry(rep, proposals, would, spelled_by)
        return rep
    _land(rep, work, today, label, items, proposals, seconds, spelled_by, stamps, deadline, settled)
    return rep


def _land(rep: dict, work: pathlib.Path, today: dt.date, label: str, items: list, proposals: list,
          seconds: dict, spelled_by: dict, stamps: dict, deadline: float, settled: set) -> None:
    """THE DOORS, in order, for this round's own keys alone (its new cards, and the
    earlier round's it got to this run): ingest; the store read back; the second reads;
    verify; the gate (to the work folder); land. Then every key's try in the tries
    file."""
    names = {it["key"]: it["name"] for it in items}
    names.update({p["key"]: p["name"] for p in proposals})
    # an earlier round's card whose site did not read this time keeps its rest: it is not
    # put through the doors (they would stamp it "read", and it would be fetched again
    # next run)
    rested = {k for k, (outcome, rest, _r) in stamps.items() if rest}
    keys = list(dict.fromkeys([it["key"] for it in items
                               if it.get("resumed") and it["key"] in settled and it["key"] not in rested]
                              + [p["key"] for p in proposals]))
    if proposals:
        with _quiet(work, "cards_doors.txt"):
            got = agents.ingest("card", proposals, model=label)
        rep["ingested"] = {"kept": got["kept"], "refused": len(got["refused"])}
        if any(r.get("key") == "*" for r in got["refused"]):
            rep["door_refused"] = "the store would not take this run's cards (the journal refused the write)"
    store = agents.load()                      # ingest saved its own copy: read it back
    keys = [k for k in keys if isinstance(store.get(k), dict)]
    landed: list = []
    refused_at_land: dict = {}
    twins: dict = {}
    reached = False
    try:
        with _quiet(work, "cards_doors.txt"):
            reads = [dict(seconds[k], key=k) for k in keys if k in seconds and store[k].get("status") == "pending"]
            if reads:
                pcd.second_read(store, reads, by=f"{LABEL}second-{today.isoformat()}")
            with sc.fetches(deadline, []):
                pcd.verify(store, keys=set(keys), by=label)
        if keys:
            with _quiet(work, "cards_gate.txt"):
                pcd.gate(store, seed=today.toordinal(), keys=set(keys))
        landing = [k for k in keys if store[k].get("status") == "pending"
                   and not hold_reason(store[k], spelled_by.get(k, False))]
        # A WEBSITE ON FILE ALREADY (a board company's, or another card's) is a twin the
        # door's name guards cannot see: held, never landed beside it
        board_sites = _board_sites()
        twins = {k: t for k in landing for t in [site_twin(k, store[k], store, board_sites)] if t}
        landing = [k for k in landing if k not in twins]
        reached = True
        if landing:
            # a card an earlier run held and this run's filters pass is no longer held
            for k in landing:
                store[k].pop("held_by_scrub", None)
            with _quiet(work, "cards_doors.txt"):
                res = pcd.land(store, label, keys=set(landing))
            refused_at_land = {k: _refusal_code(why) for k, why in res["refused"]}
            landed = [k for k in landing if store[k].get("status") == "accepted"]
    except sc.TimeUp:
        rep["stopped"] = rep["stopped"] or "the run's minutes were up between two pages; the cards wait for the next run"
    except SystemExit as exc:
        (work / "cards_door_refusal.txt").write_text(str(exc) + "\n")
        rep["door_refused"] = "a door refused this run's cards; nothing more was written (see the work folder)"
    store = agents.load()
    held_marks: dict = {}
    for k in keys:
        p = store.get(k) or {}
        name = p.get("name") or names.get(k) or ""
        if k in landed and p.get("status") == "accepted":
            rep["landed"].append({"name": name, "verdict": p.get("verdict"),
                                  "event": (p.get("saw") or {}).get("source_event") or ""})
            stamps[k] = ("landed", 0, [])
        elif p.get("status") == "refused":
            rep["held"].append({"name": name, "code": "door_refused"})
            stamps[k] = ("held", 0, [])
        elif p.get("status") != "pending" or not reached:
            stamps[k] = ("read", 0, [])           # finished next run (own_unfinished)
        else:
            code = refused_at_land.get(k) or hold_reason(p, spelled_by.get(k, False)) or twins.get(k, "")
            if code in ("", "no_second_read"):
                stamps[k] = ("read", 0, [])
            else:
                rep["held"].append({"name": name, "code": code})
                stamps[k] = ("held", 0, [])
                held_marks[k] = code
    # HELD IS WRITTEN ON THE CARD (whole-scrub review, 2026-12-17): a card these filters
    # held still "passes" promote_cards' own test (high, verified, agreed), so next week's
    # count put it in the owner's held pile and a bare --land with no keys would land it.
    # `held_by_scrub` {code, day} makes it an exception there too (promote_cards.passes).
    marks = {k: c for k, c in held_marks.items() if isinstance(store.get(k), dict)
             and (store[k].get("held_by_scrub") or {}).get("code") != c}
    if marks:
        for k, c in marks.items():
            store[k]["held_by_scrub"] = {"code": c, "day": today.isoformat()}
        with _quiet(work, "cards_doors.txt"):
            bad = agents.save(store, "card-held-by-scrub", why=json.dumps(sorted(marks)), by=label)
        if bad:
            rep["door_refused"] = rep["door_refused"] or "the store would not take the held marks (the journal refused)"
    mine = set(keys)
    # THE OWNER'S HELD PILE: counted, never touched
    rep["waiting_on_owner"] = sum(1 for k, p in pcd.pending(store) if pcd.passes(p) and k not in mine)
    doc = sc.read_tries()
    for k, (outcome, rest, refused) in stamps.items():
        sc.stamp(doc, "cards", _tkey(k), today, outcome, rest_days=rest, refused=refused)
    if stamps:
        try:
            sc.write_tries(doc)
        except ValueError as exc:
            rep["door_refused"] = rep["door_refused"] or f"the tries file was not written ({str(exc)[:120]})"


def _dry(rep: dict, proposals: list, would: list, spelled_by: dict) -> None:
    """A dry run's answer to "what would land", worked out in memory: the same filters,
    the quote already found on its page by this script, the door's twin guards read
    only. Nothing is written."""
    schema = agents._schema()
    for p in proposals:
        if agents.check_card(p, schema):
            rep["held"].append({"name": p["name"], "code": "door_refused"})
        elif not p.get("verdict") or p.get("confidence") == "unsure":
            rep["held"].append({"name": p["name"], "code": "unsure"})
    # the store as an ingest would leave it, in memory, for the website twin guard
    virtual = dict(agents.load())
    virtual.update({it["key"]: dict(sim, kind="card") for it, sim in would})
    board_sites = _board_sites()
    for it, sim in would:
        code = (hold_reason(sim, spelled_by.get(it["key"], False))
                or site_twin(it["key"], sim, virtual, board_sites) or _twin(it["name"]))
        if code:
            rep["held"].append({"name": it["name"], "code": code})
        else:
            rep["would_land"].append({"name": it["name"], "verdict": sim.get("verdict"),
                                      "event": (sim.get("saw") or {}).get("source_event") or ""})


# ------------------------------------------------------------------ the reach check

def reach(deadline: float, *, today: dt.date | None = None, limit: int | None = None,
          turned: dict | None = None) -> dict:
    """What this stage would fetch, fetched: each candidate's own site through the same
    crawler (read_site), no model, nothing written. For the orchestrator's reach check.
    `turned`, as run()'s: the hosts an earlier step of this check was turned away by,
    listed and never asked."""
    turned = {str(h).lower().removeprefix("www."): s for h, s in (turned or {}).items() if s in REFUSALS}
    today = today or dt.date.today()
    q = queue(agents.load(), sc.read_tries(), today, _cap(limit))
    rep = {"sites": 0, "read": 0, "fetched": 0, "hosts": [], "refused": [], "stopped": ""}
    log: list = []
    with sc.fetches(deadline, log):
        for it in q["items"]:
            was = turned.get(sc.host_of(_url(it["website"])).removeprefix("www."))
            if was:
                rep["sites"] += 1
                one = {"host": sc.host_of(_url(it["website"])), "status": was}
                if one not in rep["refused"]:
                    rep["refused"].append(one)
                continue
            mark = len(log)
            try:
                pages, _m, why = _read(_url(it["website"]))
            except sc.TimeUp:
                rep["stopped"] = "the reach check's minutes were up between two pages"
                break
            rep["sites"] += 1
            if pages:
                rep["read"] += 1
            else:
                code, _o, refused = _unread(why, log[mark:], _url(it["website"]))
                rep["refused"] += [{"host": h, "status": s} for h, s in refused] or \
                    [{"host": sc.host_of(_url(it["website"])), "status": code}]
    rep["fetched"] = len(log)
    rep["hosts"] = sc.hosts(log)
    return rep


# ------------------------------------------------------------------ the summary

def summary_lines(rep: dict) -> list[str]:
    """The stage's lines for the run's public summary: counts, codes, hosts and company
    names, each line screened. Never a quote, a page's words or a model's prose."""
    out = [f"Company cards: {rep['read']} site(s) read of {rep['selected']} picked "
           f"({rep['resumed']} from an earlier round of this stage); {rep['calls']} call(s), "
           f"{rep['repairs']} of them repairs, ${rep['spent']:.2f}."]
    if rep.get("no_key"):
        out.append("  " + rep["stopped"])
        return [sc.screen(x) for x in out]
    if rep["landed"]:
        out.append(f"  landed: {len(rep['landed'])}: " + ", ".join(x["name"] for x in rep["landed"]))
    if rep.get("would_land"):
        out.append(f"  would land (a dry run lands nothing): {len(rep['would_land'])}: "
                   + ", ".join(x["name"] for x in rep["would_land"]))
    if rep["held"]:
        out.append(f"  held for you: {len(rep['held'])}")
        for h in rep["held"][:60]:
            out.append(f"    {h['name']} - {why_sentence(h['code'])}")
    if rep["unread"]:
        out.append("  sites that turned us away or did not read (listed, never tried another way; each rests "
                   f"{REST_DAYS} days): " + ", ".join(f"{u['name']} on {u['host']} ({UNREAD.get(u['code'], u['code'])})"
                                                      for u in rep["unread"][:40]))
    if rep["needs_site"] or rep["needs_site_filed"]:
        out.append(f"  needs a website (none is searched for or guessed): {len(rep['needs_site'])} filed this run"
                   + (f" ({', '.join(rep['needs_site'][:30])})" if rep["needs_site"] else "")
                   + f"; {rep['needs_site_filed']} filed before")
    if rep["resting"]:
        out.append(f"  {rep['resting']} candidate(s) resting after a recent try (theirs, or one on the same site)")
    if rep.get("shared_site"):
        out.append(f"  {rep['shared_site']} candidate(s) share a website with one read this run: one a site a run")
    for k, what in (("unusable", "answer(s) paid for and unusable: asked again next run"),
                    ("too_long", "site(s) too long to send"),
                    ("withheld", "card(s) never written (an address, a phone number, a person or a name "
                                 "no page carries)")):
        if rep.get(k):
            out.append(f"  {rep[k]} {what}")
    if rep["breaker"]:
        out.append(f"  STOPPED ASKING: {rep['breaker']}")
    if rep["waiting_on_owner"]:
        out.append(f"  {rep['waiting_on_owner']} card(s) from earlier rounds pass every check and wait on you; "
                   f"this stage never lands them")
    if rep.get("door_refused"):
        out.append("  " + rep["door_refused"])
    if rep.get("stopped"):
        out.append(f"  stopped: {rep['stopped']}")
    return [sc.screen(x) for x in out]


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--max-usd", help="the run cap the shares are scaled from (default $%.2f)" % sc.MAX_USD)
    a = ap.parse_args(argv)
    b = sc.caps_from(usd=a.max_usd, per_week=False)
    today = sc.today_ny()
    q = queue(agents.load(), sc.read_tries(), today, CARDS_CAP)
    pages = "x" * (agents.PROFILE_PAGE_CHARS * (1 + sled_review.OWN_PAGES) + 2000)
    each = (2 * sc.estimate(reader_system(), pages, ROOM_READ) + sc.estimate(second_system(), pages, ROOM_SECOND))
    print(f"company cards: {len(q['items'])} to read this run ({q['resumed']} of this stage's own unfinished), "
          f"{q['waiting']} waiting with a website, {len(q['needs_site'])} need a website and are not filed yet, "
          f"{q['needs_site_filed']} filed before, {q['resting']} resting, {q['shared_site']} sharing a website "
          f"with one ahead of them; worst case "
          f"${each * len(q['items']):.2f} against this stage's share of ${b.shares[STAGE]:.2f} "
          f"(of a ${b.max_usd:.2f} run)")
    print("  nothing was asked, fetched or written. The stage runs only inside the weekly scrub.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
