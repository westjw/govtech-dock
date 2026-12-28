#!/usr/bin/env python3
"""A model reads a company's own newsroom; the code keeps only what the page prints.

    python3 scripts/news_reader.py --pool                     # who is read, in order (no model)
    python3 scripts/news_reader.py --batch 1 --size 10 --out STAGE.json [--max-usd 1.00]
    python3 scripts/news_reader.py --ids a,b --out STAGE.json # these companies (costs money)
    python3 scripts/news_reader.py --land STAGE.json [...]          # look: what would land
    python3 scripts/news_reader.py --land STAGE.json [...] --write  # into data/news.json

THE OWNER'S REQUEST (2026-12-17), verbatim: "can you use api credits now, to start
getting press releases up for all companies. start in batches report in batches of 10
and report the api cost. API CRDITS ONLY PLEASE!"

THE RULING IS STILL news.py's: "parser plus door plus kill switch, no per-item ruling"
- a headline and a date the company's own site printed, on a url on the company's own
domain, and NO DATE, NO ITEM. The model does one thing the parser cannot: it reads a
newsroom whose markup hides which date belongs to which headline (498 newsrooms on file
where the parser found nothing dated). It decides nothing. Every item it names passes
the CODE before it is kept:

  - its url is one of the page's own links, and on the company's own domain
    (news.check_news_item rule 3: wires such as PR Newswire stay off);
  - it is not the home page, no other headline claims it (a list page), and its
    saved link words or its address do not name another listed item instead;
  - its headline, after news.py's own trim (news.cut_tail: a "Media contact: <name>"
    block welded to a title is cut), is on the page word for word;
  - the date it gave parses (news.parse_date) and is the date printed NEAREST that
    headline, within news.NEAR, on THE PAGE'S OWN SIDE: the side - before or after the
    headline - that most of the reader's dates match. A page printing each date under
    its headline puts that date nearer the NEXT headline's top than its own, so
    "nearest on either side" pairs every item with its neighbour's date. A tie in
    sides keeps nothing, and a date with another listed headline between it and this
    one is that item's (an undated item never borrows a neighbour's date);
  - news.check_news_item passes (a story, not navigation; not in the future);
  - A SPOT CHECK opens up to two kept articles, and where an article states its own
    date (news.item_from_article) more than a day from ours, the page's pairing is not
    trusted and NOTHING from that company is kept. A day apart is a time zone.

TWO STEPS, AND ONLY THE FIRST COSTS MONEY. A read writes a staging file OUTSIDE the
repository - the pages' flattened text, their links, the raw answer, what was kept and
what was dropped (by reason code), the spot results, the calls and dollars - and never
touches data/. `--land` asks no model and fetches nothing: it runs the door again on
the SAVED pages (so a door fixed later reaches what was staged; only an item the read
itself kept can land), drops a company whose spot check disagreed, drops a headline carrying an e-mail address or a phone number,
and merges through news.merge_items - the merge news.py --write uses, so a stored url
keeps its first_seen, nothing stored is removed and the 25 newest are kept. A url the
parser already holds stays the parser's. Landing twice changes nothing but checked_on.

NO KEY IS NOT AN ERROR (llm.py's rule): a read with no key fetches nothing, asks
nothing, writes nothing and says so. --max-usd caps a run (default $1.00, never past
llm.py's own per-process caps), checked before each call against what the call could
cost.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import sys
import tempfile
import time
import urllib.parse as up

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import build_board                                              # noqa: E402
import fetch_profiles as fp                                     # noqa: E402
import llm                                                      # noqa: E402
import news                                                     # noqa: E402
import privacy                                                  # noqa: E402
import read_page                                                # noqa: E402

KIND = "news-read"            # what the spend log calls these calls
PAGE_CAP = 40_000             # characters of one newsroom's text sent
PAGES = 2                     # newsrooms on file read per company
LINKS = 400                   # links listed to the model, in page order
LINK_TEXT = 120               # characters of a link's words
MAX_TOKENS = 6000             # the answer: 25 items with long links is about 4,000 (ZOLL: 24 took 3,813)
MAX_USD = 1.00                # a run's default cap; a batch of ten cost $0.14-$0.25
CHARS_PER_TOKEN = 3           # an estimate that errs high, for the cap only
SPOT = 2                      # kept articles opened per company
SPOT_DAYS = 1                 # a stated date this far from ours is a time zone
PAUSE = 1.0                   # seconds between two fetches of one site
FORMAT = 2                    # the staging file's shape (2: each link saved with its words)

SYSTEM = """You read ONE company's own newsroom / press page, given as plain text plus the
list of links on it. List the press releases and news items the page itself prints WITH A
DATE beside them. Rules:
- headline: copy it exactly as printed (same words, same order). Never rewrite it.
- date_as_printed: copy the date exactly as printed next to THAT item (e.g. "Dec 15, 2026",
  "15 December 2026", "2026-12-15", "12/15/2026"). If the item shows no date, leave it out.
  Never use a date that belongs to another item, and never guess a year.
- url: the link from the LINKS list that opens that item (copy it exactly). If none of the
  links opens it, leave the item out.
- Skip navigation, categories, events listings, job ads, and anything that is not a news
  item or press release by this company.
- At most 25 items, newest first.
Answer with JSON only: {"items":[{"headline":"...","date_as_printed":"...","url":"..."}]}
If there is nothing dated, answer {"items":[]}."""

DATE_ANY = re.compile("|".join(p.pattern for p in (news.TEXT_DATE, news.ISO_DATE, news.US_DATE)), re.I)

# WHY AN ITEM WAS DROPPED, as a code a person can count, never a sentence
DOOR = {"1": "door_undated", "2": "door_date_out_of_range", "3": "door_not_own_domain",
        "4": "door_not_a_headline", "5": "door_navigation_or_label", "6": "door_not_verbatim"}
# a staged row that was read: not read again by --skip-staged
READ_OUTCOMES = ("items", "none_found", "unread", "excluded")


def flat(s: str) -> str:
    """ONE SPACE FOR EVERY RUN OF WHITESPACE: a card printing "Aug" "28" "2026" on three
    lines, or a headline broken by a <br>, reads as the words a person sees."""
    return re.sub(r"\s+", " ", s or "")


def _at(text: str, head: str) -> list[int]:
    """Where `head` starts in `text`, ignoring case, every occurrence."""
    if not head:
        return []
    return [m.start() for m in re.finditer(re.escape(head), text, re.I)]


def sides(text: str, head: str) -> tuple:
    """((iso, dist, lo, hi) of the nearest parseable date printed BEFORE the
    headline, the same AFTER it), over every occurrence of the headline, within
    news.NEAR. text[lo:hi] is what lies between that date and the headline."""
    before = after = None
    for i in _at(text, head):
        j = i + len(head)
        for m in DATE_ANY.finditer(text, max(0, i - news.NEAR), min(len(text), j + news.NEAR)):
            iso = news.parse_date(m.group(0))
            if not iso:
                continue
            if m.end() <= i and (before is None or i - m.end() < before[1]):
                before = (iso, i - m.end(), m.end(), i)
            elif m.start() >= j and (after is None or m.start() - j < after[1]):
                after = (iso, m.start() - j, j, m.start())
    return before, after


# words a url or a link's text shares with every headline, so never evidence of which
STOP = frozenset("""the and for with its our from into new news read more press release releases
learn view full story article blog post posts html htm php aspx index page see details click here
announces announced announcement update updates latest media""".split())


def _words(s: str, skip: frozenset = frozenset()) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower())
            if len(w) >= 3 and not w.isdigit() and w not in STOP and w not in skip}


def url_words(url: str, text: str = "", skip: frozenset = frozenset()) -> set:
    """What a link says it opens: its own words on the page (where they were saved)
    and the last segment of its address."""
    seg = [x for x in up.urlsplit(url).path.split("/") if x]
    slug = re.sub(r"\.[a-z0-9]{2,5}$", "", seg[-1].lower()) if seg else ""
    return _words(text, skip) | _words(slug, skip)


SLUG_WORDS = 4                # address words another item's headline must share


def names_other(url: str, link_text: str, head: str, others: list, hw: dict, skip) -> bool:
    """THE URL OPENS ANOTHER LISTED ITEM, NOT THIS ONE: the reader paired a headline
    with its neighbour's link. Two signs, each strong enough alone:
      - the link's own words on the page (saved since FORMAT 2) are another listed
        headline, or a part of one, and not this one's;
      - its address shares no word with this headline and SLUG_WORDS or more with
        another's ("meescan-celebrates-platinum-distinction-..." under "Meescan goes
        snowshoeing"). A blog's address often words its story differently, so one
        or two shared words say nothing; the real staged reads were measured."""
    lt = flat(link_text).strip().lower()
    h = head.lower()
    if len(_words(lt)) >= 2 and not (h in lt or lt in h):
        if any(o.lower() in lt or lt in o.lower() for o in others):
            return True
    sw = url_words(url, "", skip)
    if sw & hw.get(h, set()):
        return False
    return any(len(sw & hw.get(o.lower(), set())) >= SLUG_WORDS for o in others)


def names_of(c: dict) -> list:
    """The names a headline may call the company by (build_board.news_for_board's)."""
    return [c.get("name")] + list(c.get("also_known_as") or [])


def ground(answer, texts: dict, hrefs, company: dict, today: str) -> dict:
    """{side, kept, dropped}: the reader's answer, held to what the saved pages print.

    The same function at read and at land, on the same saved texts and links, so what
    lands is what this door says today. `hrefs` is {url: the link's words} (or, in a
    staging file written before the words were saved, a list of urls)."""
    texts = {str(k): flat(str(v)) for k, v in (texts or {}).items()}
    text = flat(" ".join(texts.values()))
    if isinstance(hrefs, dict):
        said = {str(h): flat(str(t or "")) for h, t in hrefs.items()}
    else:
        said = {str(h): "" for h in (hrefs or [])}
    links = set(said)
    # THE HOME PAGE IS NOBODY'S STORY. (A newsroom on file is sometimes an article
    # itself, printing its own headline and date, so the page read is not refused
    # as such; a list is caught by its url being claimed by two headlines.)
    home = news._norm_url(str(company.get("website") or "")) if company.get("website") else None
    skip = frozenset(w for n in names_of(company) for w in _words(str(n or "")))
    cands, dropped = [], []
    for it in (answer if isinstance(answer, list) else []):
        if not isinstance(it, dict):
            dropped.append({"headline": "", "url": "", "code": "not_an_item"})
            continue
        # THE PARSER'S TRIM, BEFORE ANY TEST: a press page welds "Media contact:
        # <a person's name> | ..." to a title, the reader copies it verbatim as told,
        # and a name alone is no e-mail or phone for privacy.contact_in to catch. The
        # part before the boilerplate is still on the page word for word.
        head = news.cut_tail(flat(str(it.get("headline") or ""))).strip()
        iso = news.parse_date(str(it.get("date_as_printed") or ""))
        url = str(it.get("url") or "").strip()
        b, f = sides(text, head)
        cands.append((head, iso, url, b, f))
    # THE PAGE'S OWN LAYOUT DECIDES WHICH SIDE A DATE SITS ON: dates printed under
    # each headline sit nearer the NEXT headline's top than their own on some pages,
    # so the side most of the reader's dates match is the side every item must match
    vb = sum(1 for _, iso, _, b, _ in cands if iso and b and b[0] == iso)
    va = sum(1 for _, iso, _, _, f in cands if iso and f and f[0] == iso)
    side = "before" if vb > va else "after" if va > vb else None
    heads = {h.lower(): h for h, *_ in cands if h}
    hw = {h.lower(): _words(h, skip) for h in heads.values()}
    # A URL PYTHON CANNOT PARSE IS NOT A LINK ON THE PAGE. The reader's url was
    # normalised here before anything asked whether the page links it, and on
    # Python 3.12 urlsplit raises ValueError on a bracketed host such as
    # "https://[link removed]/x" - the href that stopped the news sweep eight
    # runs in a row on 2026-12-17. In the one tool that spends, that would end
    # a batch with the company's call paid for and its answer lost. (This
    # Mac's 3.11 does not raise, which is why it has not happened yet.)
    def key(u: str):
        try:
            return news._norm_url(u)
        except ValueError:
            return None
    claims: dict = {}
    for h, _, u, _, _ in cands:
        if u and h and key(u):
            claims.setdefault(key(u), set()).add(h.lower())
    kept, seen = [], set()
    for head, iso, url, b, f in cands:
        near = b if side == "before" else f if side == "after" else None
        others = [h for k, h in heads.items() if k != head.lower()]
        code, extra = "", {}
        if url not in links or (url and key(url) is None):
            code = "url_not_on_page"
        elif news._norm_url(url) == home:
            code = "url_is_home_page"
        # ONE LINK, TWO HEADLINES: it opens one of them at most (or neither - a list
        # page, "Read the news" on every card), and nothing says which
        elif len(claims.get(news._norm_url(url), ())) > 1:
            code = "url_shared"
        elif not _at(text, head):
            code = "headline_not_on_page"
        elif not iso:
            code = "no_date"
        elif side is None:
            code = "no_side"
        elif not near:
            code = "no_date_on_side"
        elif near[0] != iso:
            code, extra = "date_not_nearest", {"near": near[0]}
        # A DATE IS ITS NEIGHBOUR'S WHEN ANOTHER LISTED HEADLINE SITS BETWEEN THEM: an
        # undated item takes the date of the item next to it, on the right side and
        # within NEAR. A page that prints one date over a day's items says so nowhere
        # the code can read, so it keeps only the item the date is printed against.
        elif any(near[2] <= p and p + len(h) <= near[3] for h in others for p in _at(text, h)):
            code = "date_across_headline"
        else:
            if names_other(url, said.get(url, ""), head, others, hw, skip):
                code = "url_names_other_item"
            else:
                why = news.check_news_item({"url": url, "headline": head, "date": iso,
                                            "date_source": "reader"}, texts, company, today)
                if why:
                    code = DOOR.get(why.split(".")[0], "door")
        k = (key(url) or url) if url else head
        if not code and k in seen:
            code = "duplicate"
        if code:
            dropped.append({"headline": head[:120], "url": url[:300], "code": code, **extra})
            continue
        seen.add(k)
        kind, rule = news.kind(head, names_of(company))
        kept.append({"url": url, "headline": head, "date": iso, "date_source": "reader",
                     "kind": kind, "kind_rule": rule})
    return {"side": side, "kept": kept, "dropped": dropped}


def spot_disagrees(spot) -> bool:
    """Did an opened article state a date more than SPOT_DAYS from ours? A date that
    does not parse counts as a disagreement: the staging file is not trusted further
    than its own words."""
    for s in spot or []:
        if not isinstance(s, dict) or not s.get("said") or not s.get("ours"):
            continue
        try:
            gap = abs((dt.date.fromisoformat(str(s["said"])[:10])
                       - dt.date.fromisoformat(str(s["ours"])[:10])).days)
        except ValueError:
            return True
        if gap > SPOT_DAYS:
            return True
    return False


def _pause() -> None:
    if PAUSE:
        time.sleep(PAUSE)


SPOT_OFF_SITE = "skipped: it redirects off the company's website"


def spot_check(kept: list, company: dict) -> list:
    """Open up to SPOT kept articles and record the date each states of itself.

    Each on the website's host less www. or a subdomain of it AT EVERY HOP
    (review round 16, 2026-12-27: its redirects were followed to any host, a
    wire's included): a hop off them is not asked at all, its robots.txt
    included (ats.follow asks `may` first), and the article is skipped,
    recorded with SPOT_OFF_SITE as why - no refusal, and no disagreement."""
    out = []
    website = company.get("website") or ""
    site = news._host(website)

    def stay(u: str):
        if not news.own_domain(u, website):
            raise fp.OffSite(SPOT_OFF_SITE, refusal=False)
    for k in kept[:SPOT]:
        h = news._host(k["url"])
        if not site or not (h == site or h.endswith("." + site)):
            continue
        g = fp.grab(k["url"], keep_html=True, may=stay)
        _pause()
        if not g.get("html"):
            out.append({"url": k["url"], "said": None, "ours": k["date"],
                        "why": str(g.get("unread") or "")[:120]})
            continue
        said = news.item_from_article(g["html"], k["url"]).get("date")
        out.append({"url": k["url"], "said": said, "ours": k["date"]})
    return out


# ------------------------------------------------------------------ the pool --
def newsrooms(cid: str, idx: dict) -> list[str]:
    """The newsroom pages on file for a company (never an article hopped from one)."""
    e = idx.get(cid) or {}
    urls = [p["url"] for p in (e.get("news") or []) if not p.get("from_index") and p.get("url")]
    return urls[:PAGES]


def excluded(c: dict) -> str:
    """Why a company is never read and nothing lands for it, or ""."""
    if c.get("news_hidden"):
        return "hidden"                    # the kill switch (news_for_board)
    if build_board.newsroom_owner(c):
        return "hosts_news"                # someone else's newsroom
    if not c.get("website"):
        return "no_website"                # nothing could pass the own-domain rule
    return ""


def parser_items(rec) -> list:
    if not isinstance(rec, dict):
        return []
    return [i for i in rec.get("items") or [] if isinstance(i, dict) and i.get("date_source") != "reader"]


def pool(companies: list, store: dict, idx: dict) -> tuple[list, dict]:
    """([(id, group)] in reading order, {reason: count} excluded).

    The parser read the newsroom and found nothing dated first ("none_found"; a
    company whose only items are the reader's stays here, so landing a batch does not
    move the batches after it), then the sites that did not answer the sweep
    ("unread"). By id within each."""
    groups = {"none_found": [], "unread": []}
    out_why: dict = {}
    for c in companies:
        cid = c.get("id") if isinstance(c, dict) else None
        rec = store.get(cid) if cid else None
        if not isinstance(rec, dict) or parser_items(rec) or not newsrooms(cid, idx):
            continue
        why = excluded(c)
        if why:
            out_why[why] = out_why.get(why, 0) + 1
            continue
        groups["unread" if rec.get("state") == "unread" else "none_found"].append(cid)
    return [(cid, g) for g in ("none_found", "unread") for cid in sorted(groups[g])], out_why


def _staged_rows(paths):
    files = []
    for p in paths or []:
        p = pathlib.Path(p)
        files += sorted(p.glob("*.json")) if p.is_dir() else [p]
    for f in files:
        try:
            doc = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        for row in (doc.get("rows") or []) if isinstance(doc, dict) else []:
            if isinstance(row, dict) and row.get("id"):
                yield row


def staged_ids(paths) -> set:
    """Companies a staging file already read (not those a cap stopped or the model
    failed to answer for, which are read again)."""
    return {row["id"] for row in _staged_rows(paths) if row.get("outcome") in READ_OUTCOMES}


def staged_cuts(paths) -> set:
    """Companies whose answer a staging file shows CUT OFF at MAX_TOKENS: their
    question is known not to fit, so a re-read asks it at llm.MAX_OUTPUT from the
    start. Without this, a company whose second question a cap stopped (not_asked,
    read again later) paid for the same cut-off call once more on every re-read
    (review of 2026-12-19)."""
    return {row["id"] for row in _staged_rows(paths)
            if any(isinstance(a, dict) and a.get("tokens") == MAX_TOKENS
                   and a.get("stop") == "max_tokens" for a in row.get("asks") or [])}


# ------------------------------------------------------------------- a read --
def prompt(c: dict, pages: list, hrefs: dict) -> str:
    text = "\n\n".join(p["text"] for p in pages)
    head = f"COMPANY: {c.get('name')} ({c.get('website')})\n\nPAGE TEXT:\n{text}\n\nLINKS (url | link text):\n"
    # the link list stops where llm.py would refuse the prompt, never mid-link
    room = llm.MAX_INPUT_CHARS - len(SYSTEM) - len(head) - 100
    lines = []
    for h, t in list(hrefs.items())[:LINKS]:
        line = f"{h} | {t[:LINK_TEXT]}"
        if len(line) + 1 > room:
            break
        room -= len(line) + 1
        lines.append(line)
    return head + "\n".join(lines)


def estimate(user: str, out_tokens: int = MAX_TOKENS) -> float:
    """What one call could cost at most: every character a token-third, every output
    token used."""
    return llm.price(llm.DEFAULT_MODEL, (len(SYSTEM) + len(user)) // CHARS_PER_TOKEN + 1, out_tokens)


def ask_once_more(c: dict, user: str, room, first: int = MAX_TOKENS) -> tuple:
    """(items or None, why a cap stopped it or "", [{tokens, outcome, stop}] per call).

    ONE QUESTION, AND ONE MORE ONLY WHEN ITS ANSWER DID NOT FIT. ZOLL Medical's
    newsroom (12-19) prints 24 dated releases whose links run 200 characters: the
    answer took 3,813 tokens against a cap of 3,000, the JSON was cut off and the
    paid call came to nothing. Halving the page did not help (the link list, not
    the text, is most of the question, and a half still listed every link): nine
    calls, $0.48, nothing. The answer's size is bounded by its 25 items, so a cut-off
    answer is asked once more with all the room llm.py allows, never in pieces.

    `first`: llm.MAX_OUTPUT for a company a staging file already shows cut off at
    MAX_TOKENS (staged_cuts) - one question, at the size known to be needed.

    THIS CALL'S STOP REASON, NEVER THE LAST ONE'S. llm.ask sets LAST_STOP only when
    an answer comes back; a call that failed on the network or the HTTP status left
    the previous company's "max_tokens" in place, which paid for a second question
    nobody needed and filed an overloaded API as a cut-off (review of 2026-12-19).
    It is cleared before every call. And llm.py's own caps (MAX_CALLS, MAX_SPEND)
    refusing the second question are a cap like room()'s: the row keeps the first
    call's cost and the pages it saved, and is not_asked."""
    log = []
    for cap in dict.fromkeys((first, llm.MAX_OUTPUT)):
        stop = room(estimate(user, cap))
        if stop:
            log.append({"tokens": cap, "outcome": "not_asked"})
            return None, stop, log
        llm.LAST_STOP = ""
        try:
            ans = llm.ask(SYSTEM, user, KIND, thinking=False, max_tokens=cap)
        except llm.Refused as exc:                # llm.py's own caps
            log.append({"tokens": cap, "outcome": "not_asked"})
            return None, str(exc), log
        said = llm.LAST_STOP or ""
        items = ans.get("items") if isinstance(ans, dict) else None
        if isinstance(items, list):
            log.append({"tokens": cap, "outcome": "answered", "items": len(items)})
            return items, "", log
        log.append({"tokens": cap, "outcome": "no_answer", "stop": said})
        if said != "max_tokens":
            break
    return None, "", log


def read_company(c: dict, idx: dict, today: str, room, first: int = MAX_TOKENS) -> dict:
    """One company: its newsrooms fetched, one question, the door, the spot check.
    `room(est)` says why the next call may not be made, or "". `first`: the
    question's output budget (ask_once_more)."""
    row = {"id": c["id"], "name": c.get("name"), "website": c.get("website"), "pages": [],
           "side": None, "kept": [], "dropped": [], "spot": [], "outcome": "",
           "calls": 0, "dollars": 0.0}
    pages, finals = [], set()
    for u in newsrooms(c["id"], idx):
        r = read_page.read(u, max_chars=PAGE_CAP, links=True)
        row["pages"].append({"asked": u, "url": r.get("url"), "status": r.get("status"),
                             "chars": r.get("chars"), "whole": r.get("whole"),
                             "why": str(r.get("why") or "")[:160]})
        if r.get("status") == "ok" and r.get("url") not in finals:
            finals.add(r.get("url"))
            pages.append(r)
        _pause()
    if not pages:
        row["outcome"] = "unread"
        return row
    hrefs: dict = {}
    for p in pages:
        for ln in p.get("links") or []:
            if ln.get("href"):
                hrefs.setdefault(ln["href"], ln.get("text") or "")
    # each link WITH ITS WORDS, so the land step can tell which item a link opens
    row["saved"] = {"texts": {p["url"]: flat(p["text"]) for p in pages},
                    "hrefs": {h: flat(t) for h, t in hrefs.items()}}
    user = prompt(c, pages, hrefs)
    before = llm.spent()
    try:
        items, why, asks = ask_once_more(c, user, room, first)
    finally:
        after = llm.spent()
        row["calls"], row["dollars"] = after[0] - before[0], round(after[1] - before[1], 4)
    # every question but a single one that fit is on the row: a cut at MAX_TOKENS is
    # what staged_cuts reads, so a re-read does not pay for the same cut again
    if len(asks) > 1 or (asks and asks[0].get("tokens") != MAX_TOKENS):
        row["asks"] = asks
    if why:                                   # a cap stopped the question: read it again later
        row["outcome"], row["why"] = "not_asked", why
        return row
    if items is None:
        row["outcome"], row["stop"] = "no_answer", asks[-1].get("stop") or ""
        return row
    row["answer"] = items
    g = ground(items, row["saved"]["texts"], row["saved"]["hrefs"], c, today)
    row.update(side=g["side"], kept=g["kept"], dropped=g["dropped"])
    # A SPOT CHECK ON THE ARTICLES THEMSELVES: where an article states its own date
    # (JSON-LD, og:published, a date meta), it must be ours. One disagreement means
    # the page's dates were paired off by one, and nothing from this company is kept.
    row["spot"] = spot_check(row["kept"], c)
    if spot_disagrees(row["spot"]):
        row["dropped"] += [{"headline": k["headline"][:120], "url": k["url"], "code": "spot_disagrees"}
                           for k in row["kept"]]
        row["kept"] = []
    row["outcome"] = "items" if row["kept"] else "none_found"
    return row


def _save(doc: dict, out: pathlib.Path) -> None:
    """AFTER EVERY COMPANY, and atomically: a crash mid-batch keeps what was paid for."""
    fd, tmp = tempfile.mkstemp(prefix=".news-reader-", dir=str(out.parent))
    with os.fdopen(fd, "w") as fh:
        fh.write(json.dumps(doc, indent=1))
    os.replace(tmp, out)


def run(ids: list, by_id: dict, idx: dict, out: pathlib.Path, max_usd: float, meta: dict,
        cut: set | None = None) -> int:
    """`cut`: companies a staging file shows cut off at MAX_TOKENS (staged_cuts),
    asked at llm.MAX_OUTPUT from the start."""
    today = dt.date.today().isoformat()
    base = llm.spent()
    doc = {"tool": "news_reader", "format": FORMAT,
           "made": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "today": today, "model": llm.DEFAULT_MODEL, "kind": KIND, **meta, "ids": ids,
           "max_usd": max_usd, "rows": [], "calls": 0, "dollars": 0.0, "stopped": ""}

    def spent() -> float:
        return max(0.0, llm.spent()[1] - base[1])

    def room(est: float) -> str:
        if spent() + est > max_usd:
            return (f"${spent():.4f} spent; the next call could cost up to ${est:.4f}, "
                    f"past --max-usd ${max_usd:.2f}")
        return ""

    for cid in ids:
        c = by_id.get(cid)
        why = "not_on_file" if not c else excluded(c)
        if why:
            row = {"id": cid, "outcome": "excluded", "why": why}
        elif doc["stopped"]:
            row = {"id": cid, "outcome": "not_asked", "why": doc["stopped"]}
        else:
            try:
                row = read_company(c, idx, today, room,
                                   llm.MAX_OUTPUT if cid in (cut or ()) else MAX_TOKENS)
            except llm.Refused as exc:            # llm.py's own caps
                row = {"id": cid, "outcome": "not_asked", "why": str(exc)}
            if row["outcome"] == "not_asked":
                doc["stopped"] = row["why"]
        doc["rows"].append(row)
        now = llm.spent()
        doc["calls"], doc["dollars"] = now[0] - base[0], round(now[1] - base[1], 4)
        _save(doc, out)
        print(f"  {cid:34} {row['outcome']:10} kept {len(row.get('kept') or []):2}  "
              f"dropped {len(row.get('dropped') or []):2}  ${row.get('dollars') or 0:.4f}"
              + (f"  ({row['why'][:70]})" if row.get("why") else ""))
    kept = sum(len(r.get("kept") or []) for r in doc["rows"])
    with_items = sum(1 for r in doc["rows"] if r.get("kept"))
    print(f"\n{meta.get('label', 'read')}: {len(ids)} companies, {kept} items kept for {with_items}, "
          f"{doc['calls']} call(s), ${doc['dollars']:.4f} (estimated from llm.py's price table)")
    if doc["stopped"]:
        print(f"STOPPED: {doc['stopped']}")
    print(f"staged in {out} - nothing is in data/ until --land ... --write")
    return 0


# ------------------------------------------------------------------- a land --
def land_row(row: dict, by_id: dict, store: dict, today: str) -> dict:
    """What one staged company lands: {id, code, landed, outranked, dropped}. Merges
    into `store` in place; writes nothing."""
    cid = row.get("id") if isinstance(row, dict) else None
    res = {"id": cid, "code": "", "landed": [], "outranked": 0, "dropped": []}
    c = by_id.get(cid)
    if not c:
        res["code"] = "not_on_file"
        return res
    why = excluded(c)
    if why:
        res["code"] = why
        return res
    saved = row.get("saved") if isinstance(row.get("saved"), dict) else {}
    texts, hrefs, answer = saved.get("texts"), saved.get("hrefs"), row.get("answer")
    if not isinstance(texts, dict) or not isinstance(hrefs, (list, dict)) or not isinstance(answer, list):
        res["code"] = "nothing_saved"
        return res
    g = ground(answer, texts, hrefs, c, today)
    dropped, kept = list(g["dropped"]), []
    # ONLY WHAT THE READ KEPT CAN LAND. The door runs again on the whole answer (the
    # page's side is a vote over every item), but an item the read dropped was never
    # among the articles the spot check could open, so a door loosened since the read
    # does not land it unchecked; a door tightened since drops it here.
    was = {news._norm_url(str(k.get("url"))) for k in row.get("kept") or []
           if isinstance(k, dict) and k.get("url")}
    for k in g["kept"]:
        if news._norm_url(k["url"]) in was:
            kept.append(k)
        else:
            dropped.append({"headline": k["headline"][:120], "url": k["url"], "code": "not_kept_at_read"})
    if kept and spot_disagrees(row.get("spot")):
        dropped += [{"headline": k["headline"][:120], "url": k["url"], "code": "spot_disagrees"} for k in kept]
        kept = []
    rec = store.get(cid) if isinstance(store.get(cid), dict) else {}
    held = {news._norm_url(i["url"]) for i in parser_items(rec) if i.get("url")}
    final = []
    for k in kept:
        # THE REPOSITORY IS PUBLIC: a headline carrying somebody's address or phone
        # number is not published, whoever printed it
        if privacy.contact_in(k["headline"]):
            dropped.append({"headline": "", "url": k["url"], "code": "contact_in_headline"})
        elif news._norm_url(k["url"]) in held:
            dropped.append({"headline": k["headline"][:120], "url": k["url"], "code": "parser_has_it"})
        else:
            final.append(k)
    res["dropped"] = dropped
    if not final:
        return res
    new = news.merge_items(store, cid, final, "items", today)
    keys = {news._norm_url(i["url"]) for i in new["items"]}
    res["landed"] = [k for k in final if news._norm_url(k["url"]) in keys]
    res["outranked"] = len(final) - len(res["landed"])
    return res


def _codes(dropped: list) -> str:
    n: dict = {}
    for d in dropped:
        n[d.get("code")] = n.get(d.get("code"), 0) + 1
    return ", ".join(f"{k} x{v}" for k, v in sorted(n.items()))


def land(paths: list, write: bool, today: str | None = None) -> int:
    import admin
    today = today or dt.date.today().isoformat()
    by_id = {c["id"]: c for c in admin.read_companies() if isinstance(c, dict) and c.get("id")}
    store = news.read_store()
    landed: dict = {}                     # id -> the urls it landed, over every file
    nothing = 0
    for path in paths:
        try:
            doc = json.loads(pathlib.Path(path).read_text())
        except (OSError, ValueError) as exc:
            print(f"{path}: not read ({type(exc).__name__}); nothing from it lands")
            continue
        rows = doc.get("rows") if isinstance(doc, dict) else None
        if not isinstance(rows, list):
            print(f"{path}: no rows; nothing from it lands")
            continue
        print(f"{path}: {len(rows)} companies, read {doc.get('today') or doc.get('made') or '?'}, "
              f"{doc.get('calls', '?')} call(s), ${float(doc.get('dollars') or 0):.4f}")
        for row in rows:
            r = land_row(row, by_id, store, today)
            n = len(r["landed"])
            if n:
                landed.setdefault(r["id"], set()).update(news._norm_url(k["url"]) for k in r["landed"])
            else:
                nothing += 1
            note = r["code"] or (_codes(r["dropped"]) if r["dropped"] else "")
            print(f"  {str(r['id'])[:34]:34} landed {n:2}"
                  + (f", {r['outranked']} older than the 25 kept" if r["outranked"] else "")
                  + (f"   [{note}]" if note else ""))
            for k in r["landed"]:
                print(f"      {k['date']}  [{k['kind']:10}]  {k['headline'][:90]}")
    items, cos = sum(len(v) for v in landed.values()), len(landed)
    print(f"\ntotal: {items} item(s) for {cos} compan{'y' if cos == 1 else 'ies'}; "
          f"{nothing} staged row(s) landed nothing")
    if not write:
        print("look only: nothing written. Run again with --write to put these in data/news.json.")
        return 0
    if items:
        news.write_store(store)
        print(f"wrote {news.STORE.name}: {len(store)} companies")
    else:
        print("nothing to write")
    return 0


# -------------------------------------------------------------------- main --
def _inside(p: pathlib.Path, root: pathlib.Path) -> bool:
    p, root = p.resolve(), root.resolve()
    return p == root or root in p.parents


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pool", action="store_true", help="list the companies to read, in order (no model)")
    mode.add_argument("--batch", type=int, help="read batch N of the pool (needs --out)")
    mode.add_argument("--ids", help="read these companies, comma-separated (needs --out)")
    mode.add_argument("--land", nargs="+", metavar="FILE", help="land staged files (look first; --write)")
    ap.add_argument("--size", type=int, default=10, help="companies in a batch (default 10)")
    ap.add_argument("--out", help="the staging file a read writes, outside the repository")
    ap.add_argument("--skip-staged", dest="skip_staged", nargs="+", metavar="PATH", default=[],
                    help="leave out companies these staging files (or folders of them) already read; "
                         "one they show cut off is asked at the full output budget")
    ap.add_argument("--max-usd", dest="max_usd", help=f"dollars this read may spend (default {MAX_USD:.2f})")
    ap.add_argument("--write", action="store_true", help="with --land: write data/news.json")
    a = ap.parse_args(argv)

    if a.land:
        return land(a.land, a.write)
    if a.write:
        print("--write goes with --land; a read never writes data/", file=sys.stderr)
        return 2
    if a.size < 1 or (a.batch is not None and a.batch < 1):
        print("--batch and --size are whole numbers from 1", file=sys.stderr)
        return 2

    import admin
    companies = [c for c in admin.read_companies() if isinstance(c, dict) and c.get("id")]
    by_id = {c["id"]: c for c in companies}
    store, idx = news.read_store(), fp.index()
    order, why_out = pool(companies, store, idx)
    skip = staged_ids(a.skip_staged)
    left = [cid for cid, _ in order if cid not in skip]

    if a.pool:
        n = {g: sum(1 for _, x in order if x == g) for g in ("none_found", "unread")}
        print(f"pool: {len(order)} companies with a newsroom on file and nothing dated from the parser")
        print(f"  {n['none_found']:4}  the parser read their newsroom and found nothing dated (first)")
        print(f"  {n['unread']:4}  their site did not answer the sweep (after)")
        print(f"  left out: {why_out or 'none'}")
        if a.skip_staged:
            print(f"  already staged: {len(order) - len(left)}")
        for b in range(0, len(left), a.size):
            print(f"batch {b // a.size + 1:3}: {' '.join(left[b:b + a.size])}")
        return 0

    import conference_scrub
    try:
        max_usd = conference_scrub.plain_number(a.max_usd, "--max-usd", money=True, ceiling=llm.MAX_SPEND)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    max_usd = MAX_USD if max_usd is None else max_usd
    if not a.out:
        print("a read needs --out: the staging file, outside the repository", file=sys.stderr)
        return 2
    out = pathlib.Path(a.out)
    if _inside(out, ROOT):
        print(f"--out {out} is inside the repository; staging files hold other people's pages "
              f"and stay outside it", file=sys.stderr)
        return 2
    if out.exists():
        print(f"--out {out} exists; it holds answers already paid for and is never overwritten",
              file=sys.stderr)
        return 2
    if not out.parent.is_dir():
        print(f"--out: no folder {out.parent}", file=sys.stderr)
        return 2

    if a.ids:
        ids = [x.strip() for x in a.ids.split(",") if x.strip()]
        meta = {"label": f"ids {','.join(ids)[:60]}"}
    else:
        ids = left[(a.batch - 1) * a.size: a.batch * a.size]
        meta = {"label": f"batch {a.batch}", "batch": a.batch, "size": a.size,
                "skip_staged": [str(p) for p in a.skip_staged]}
        if not ids:
            print(f"batch {a.batch} is past the end of the pool ({len(left)} companies); nothing read")
            return 0
    if not llm.key():
        print("no ANTHROPIC_API_KEY (environment or key file): nothing was fetched or asked, "
              "and no staging file was written")
        return 0
    print(f"{meta['label']}: {len(ids)} companies, at most ${max_usd:.2f}")
    return run(ids, by_id, idx, out, max_usd, meta, staged_cuts(a.skip_staged))


if __name__ == "__main__":
    sys.exit(main())
