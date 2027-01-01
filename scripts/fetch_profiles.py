#!/usr/bin/env python3
"""Pull the pages a company writes about itself. Mechanical half only.

    python3 scripts/fetch_profiles.py                      # look only
    python3 scripts/fetch_profiles.py --write --limit 40
    python3 scripts/fetch_profiles.py --write --id verkada
    python3 scripts/fetch_profiles.py --probe-news --limit 10   # newsrooms the homepage hid

WHY THIS EXISTS. Two engines need the same thing and neither should fetch its
own: the full company write-up the page is built for (what they sell, who buys
it, named customers) and the news timeline. Both are answers only a company's
own site can supply, and both are ruined by the same failure, which is a model
filling three paragraphs from what it happens to remember about a name.

SO THE TEXT IS STORED, AND THE DOOR CHECKS AGAINST IT. Every later claim about
a company has to appear in bytes we actually fetched, on a URL we can print.
That is not a style preference: 2,058 company pages are about to be public and
indexed, and a plausible sentence about a real firm's real customers, invented,
is a defamation-shaped problem rather than a typo.

STRICTLY MECHANICAL. This finds pages, fetches them, strips them to text and
stops. It does not decide what a company sells and it does not decide what
counts as news. `agents.py` briefs those judgments and a person rules on them.

WHAT IT REFUSES, each refusal recorded as a fact rather than an empty field:
a site that will not resolve, a page under 200 characters of text, and a
homepage with no link that looks like an about or a news page. `unread` is
never `none`: a company whose site we could not read has not been found to
have no customers, and the difference is the whole project.

PACED THROUGH ats._get, which already gates per host, honours 429 with a
per-host back-off, and caches with ETag and If-Modified-Since. Re-running this
over 2,018 sites costs almost nothing on the second pass, which is what makes
a nightly news read affordable.

THIS CANNOT RUN IN A CLOUD SANDBOX, measured 2026-09-03. A scheduled cloud
routine was built to do exactly this and its first run read ZERO pages: the
sandbox's egress proxy answers 403 to every third-party host, confirmed
against example.com and google.com as well as the 129 company sites it tried.
The routine stopped rather than working around the proxy, reverted the one
file it had touched and committed nothing, which is the right behaviour and
half the reason this note exists.

The other half: the two stages of the write-up engine want different things,
and the split is clean. FETCHING needs the open web and is I/O bound, one
request per second per host, so it runs where there is a network. JUDGING
needs only the text this script has already stored, so it runs anywhere,
including a sandbox with no egress at all. Never schedule this script
somewhere it cannot reach the internet and then read its "129 site(s) unread"
as a fact about those companies. It is a fact about the network, and this
file's own first rule is that the two are not the same.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html as htmllib
import json
import pathlib
import re
import sys
import threading
import time
import urllib.parse as up

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "scripts"))

import admin                                                   # noqa: E402
import ats                                                     # noqa: E402
import robots                                                  # noqa: E402

# ONE FILE PER COMPANY, GITIGNORED, AND A SMALL INDEX THAT IS NOT. The first
# version kept every company's page text in a single committed JSON. At three
# companies that was 39KB; at 2,024 it is ~100MB of other people's words in
# the history of a repository that is going public, which is exactly the
# species .gitignore already refuses for http_cache. So the bodies live in
# data/site_pages/<id>.json and never reach git, and what IS committed is
# which pages were read, when, and a sha of each - enough for a proposal
# that quotes a page to say which bytes it was checked against, six months
# on, without the bytes themselves being in the repo.
DIR = DATA / "site_pages"
INDEX = DATA / "site_pages_index.json"


def load(cid: str) -> dict | None:
    f = DIR / f"{cid}.json"
    return json.loads(f.read_text()) if f.exists() else None


def save(rec: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / f"{rec['id']}.json").write_text(json.dumps(rec, indent=1, sort_keys=True))


def index() -> dict:
    return json.loads(INDEX.read_text()) if INDEX.exists() else {}


def index_entry(rec: dict, prior: dict | None = None) -> dict:
    """What the committed index knows about one company: never the text.

    `prior` is the entry already in the index. A run that did not READ a thing
    knows nothing new about it, and writing an empty list in its place is the
    index forgetting what it committed. That happens on exactly the runs that
    read least: the watch sweep never opens an about page, so every scheduled
    news run would have erased the about pages of every company it touched.
    Only the `test -f data/news.json` guard stopped it reaching a commit.
    """
    # THE ARTICLE FLAG IS KEPT. slim() used to drop `from_index`, so every
    # article a sweep ever read was committed as if it were a newsroom, and
    # the next cold run (CI holds no bodies, so it works from this index)
    # re-read all of them as newsrooms and hopped twelve articles from each:
    # 33,743 "newsroom" pages across 1,321 companies where visit() allows
    # six each, 1,215 for Thomson Reuters alone. No run finished between
    # 2026-09-20 and 10-05 but one.
    #
    # AND A FAILED RE-READ ERASES NEITHER WHAT WAS READ BEFORE NOR WHY IT
    # FAILED. The watch sweep keeps a page it could not re-read as it was; on
    # GitHub "as it was" is this index's own entry, which has a sha and no
    # text, and slim() wrote that back as {"url", "unread": None}: on
    # 2026-12-24 the committed index held 520 newsroom pages with no sha and
    # no reason. The sha is what tells the next sweep the page has not changed
    # (without it the first good answer looks like a change and twelve
    # articles are fetched), and the reason is the only record of which
    # newsrooms refuse us and how (revisit_news marks it `failed`).
    def slim(pages):
        out = []
        for p in pages:
            e = ({"url": p["url"], "chars": p.get("chars"), "sha": p.get("sha")}
                 if p.get("text") or p.get("sha")
                 else {"url": p["url"], "unread": p.get("failed") or p.get("unread")})
            if p.get("failed") and "sha" in e:
                e["failed"] = p["failed"]
            if p.get("from_index"):
                e["from_index"] = p["from_index"]
            out.append(e)
        return out
    prior = prior or {}
    entry = {"fetched_on": rec.get("fetched_on"), "website": rec.get("website"),
             "unread": rec.get("unread"), "unread_on": rec.get("unread_on"),
             "about": slim(rec.get("about") or []), "news": slim(rec.get("news") or []),
             "no_news_page": bool(rec.get("no_news_page"))}
    for field in ("about", "news"):
        if not entry[field] and prior.get(field):
            entry[field] = prior[field]
    if not rec.get("website") and prior.get("website"):
        entry["website"] = prior["website"]
    # WHAT THE NEWSROOM PROBE LEARNED IS KEPT BY EVERY LATER RUN. A watch sweep
    # in CI holds no bodies, so its record carries none of these, and an entry
    # rebuilt from that record alone would forget that the probe already
    # looked (and re-probe inside the 30 days) and how the newsroom was found.
    for field in PROBE_FIELDS:
        if rec.get(field) is not None:
            entry[field] = rec[field]
        elif prior.get(field) is not None:
            entry[field] = prior[field]
    # A NEWSROOM THE PROBE FOUND IS NOT LOST BY A LATER visit(). visit() looks
    # only where the homepage links, which is exactly where the probe's
    # newsroom is not, so every fresh visit says no_news_page. The news pages
    # are kept from `prior` above; the flag beside them must agree, or the
    # company page and news.extract call a company with a newsroom one with
    # none (review of 2026-12-19: write_profiles' run and the desk's "check
    # news now" both did that).
    if entry["no_news_page"] and not rec.get("news") and entry["news"] \
            and entry.get("news_probe_method"):
        entry["no_news_page"] = False
    # AND ITS FEED, so the watch sweep in CI - which holds no bodies - can
    # re-read a newsroom the probe took on its feed (revisit_news). Recorded
    # for probed newsrooms only: reading every company's feeds four times a
    # day would be a new cost on 1,200 other sites, which is the owner's call.
    if entry.get("news_probe_method"):
        import news as _news
        fl = [f["url"] for f in rec.get("feed") or [] if f.get("url")
              and not _news.is_comment_feed(f["url"])]
        old = [u for u in prior.get("feeds") or [] if not _news.is_comment_feed(u)]
        if fl or old:
            entry["feeds"] = fl or old
    return entry


# set by probe_news (see THE NEWSROOM PROBE below); index_entry keeps them
# (news_probe_v: which probe looked - PROBE_VERSION - so a wider probe asks
# again where an older one found nothing)
PROBE_FIELDS = ("news_probed_on", "news_probe_method", "news_probe_note", "homepage_unread",
                "news_probe_v")


def save_index(idx: dict) -> None:
    INDEX.write_text(json.dumps(idx, indent=1, sort_keys=True))

# WHICH NEWSROOMS THE SAVED CACHE LAST LEARNED, AND WHEN: {company id: the run's
# UTC time}. It lives INSIDE the cache it describes, so it is saved, restored
# and thrown away with the validators it speaks for, and no commit carries it.
def validators_file() -> pathlib.Path | None:
    return ats.HTTP_CACHE / "news_validators.json" if ats.HTTP_CACHE else None


def validators_seen() -> dict:
    try:
        d = json.loads(validators_file().read_text())
    except (AttributeError, OSError, json.JSONDecodeError):
        return {}
    return d if isinstance(d, dict) else {}


def watch_order(rows: list, idx: dict, seen: dict | None = None) -> list:
    """The sweep's companies, first to be read first.

    By `fetched_on`, oldest first - and, where `seen` is given (validators_seen;
    this run's cache is the one that will be SAVED), by when the saved cache last
    learned the company.

    WHY THE SAVING RUN HAS AN ORDER OF ITS OWN (merged review, 2026-12-24).
    news.yml saves one copy of the conditional-request cache a UTC day, because a
    copy a run was 6.3 GB a day against a 10 GB limit. The first run of the UTC
    day saves it, and that is the fourth sweep of the New York day: by then every
    `fetched_on` is today's, the tie falls back to file order, and it read the
    same 600 companies every night. Replayed over the 43 sweeps of 12-11 to 12-24
    in the history of data/news.json: 778 of 1,796 newsrooms never had a fresh
    validator saved, so every one whose page moves is a full download on every
    sweep after. With this order, the same runs and the same one copy a day save
    a fresh validator for all 1,796, none older than 3.5 days."""
    by_day = lambda c: (idx.get(c["id"]) or {}).get("fetched_on") or ""                 # noqa: E731
    if seen is None:
        return sorted(rows, key=by_day)
    return sorted(rows, key=lambda c: (str(seen.get(c["id"]) or ""), by_day(c)))


# WHAT WE ARE LOOKING FOR, and the two buckets are kept apart because the
# engines that read them ask different questions. `about` answers "what is
# this company"; `news` answers "what happened, and when".
ABOUT = re.compile(r"/(about|about-us|company|who-we-are|our-story|mission|"
                   r"platform|product|products|solutions|customers|clients|"
                   r"case-stud(y|ies)|why-us)(/|$|\?)", re.I)
NEWS = re.compile(r"/(news|newsroom|press|press-releases|media|announcements|"
                  r"blog|insights|resources|resources/news|company/news)(/|$|\?)", re.I)
# ONE ARTICLE: an index path plus a slug, or a dated path. Owned here, imported
# by news.py, so the fetcher and the extractor cannot disagree about what an
# article is. Peregrine files 55 of them under /resources/<slug>, which the
# first version did not count; the "8 ISO dates" a survey found on that page
# were the year inside a slug ("secure-the-2026-academy-awards").
ARTICLE = re.compile(
    r"/(news|newsroom|press|press-releases|media|announcements|blog|insights|"
    r"resources|stories|updates|articles|posts?)/[a-z0-9][a-z0-9._-]{4,}/?$|"
    r"/\d{4}/\d{1,2}/[a-z0-9-]{4,}/?$", re.I)
NEWS_ITEMS = 12          # article pages followed from one index, at most

# Pages that look like the above and are not. A careers page mentions the
# company constantly and describes none of what it sells; a privacy policy
# is the single most about-shaped document on any site.
NOT_A_PAGE = re.compile(r"/(careers?|jobs?|privacy|terms|legal|cookie|login|"
                        r"signin|sign-in|support|contact|pricing|demo|"
                        r"request|subscribe|sitemap|search)(/|$|\?)", re.I)

MIN_TEXT = 200          # below this a "page" is a shell, a redirect or a wall
MAX_PAGES = 6           # per company, per bucket
MAX_TEXT = 24000        # per page, stored
MAX_HTML = 160000       # raw markup kept for news pages only

# SENTENCES THAT ARE CHROME EVEN WHEN THEY APPEAR ONCE. A cookie banner is
# three words or more and on a one-page site nothing repeats, so the two
# rules above let it through (visionations-crimepad's brief opened with "We
# use analytics cookies to understand how visitors use this site"). Short,
# anchored, and only the shapes actually seen in the sample.
CHROME_LINE = re.compile(
    r"^(we use (analytics |essential )?cookies|this (web)?site uses cookies|"
    r"by (continuing|using|clicking).{0,60}cookies|accept (all )?cookies|"
    r"skip to (main )?(content|navigation)|privacy policy$|cookie (policy|settings)$|"
    r"manage (cookie )?preferences$)", re.I)

TAG = re.compile(r"<(script|style|noscript|svg|head)\b.*?</\1>", re.I | re.S)
# what the STORED html sheds: style, svg, and every script that is not
# JSON-LD (which is where datePublished lives). <head> stays for its metas.
STRIP_HTML = re.compile(
    r"<style\b.*?</style>|<svg\b.*?</svg>|<noscript\b.*?</noscript>|"
    r"<script\b(?![^>]*application/ld\+json)[^>]*>.*?</script>", re.I | re.S)
ANY = re.compile(r"<[^>]+>")
WS = re.compile(r"[ \t\r\f\v]+")
BLANK = re.compile(r"\n\s*\n\s*\n+")
HREF = re.compile(r"""<a\b[^>]*?href\s*=\s*(["'])(.*?)\1""", re.I | re.S)


def text_of(body: str) -> str:
    """HTML to readable text. Block tags become newlines so a list of press
    items does not arrive as one run-on line that no date parser can split."""
    s = TAG.sub(" ", body or "")
    s = re.sub(r"</(p|div|li|tr|h[1-6]|section|article|header)>", "\n", s, flags=re.I)
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = ANY.sub(" ", s)
    s = htmllib.unescape(s)
    s = WS.sub(" ", s)
    s = "\n".join(line.strip() for line in s.split("\n"))
    return BLANK.sub("\n\n", s).strip()


def dechrome(pages: list[dict]) -> list[dict]:
    """Strip navigation from a site's pages before a brief is built from them.

    THE FIRST BRIEF OPENED WITH FOURTEEN HUNDRED CHARACTERS OF MENU. brinc's
    "about" text began Products, Learn More, Back, Request a Demo, because
    text_of keeps every line the page has and a site's chrome is on every
    page. An agent handed that writes from nav labels.

    Two rules, both measured on a 25-site sample before this shipped and
    recorded in the commit that added it:
      - a line under three words is a label, not a sentence
      - a line repeated verbatim on two or more of the SAME site's pages is
        chrome, because a company's own sentences about itself do not
        repeat across its pages and its menu does
    The unit is one site's own pages. The exhibitor work found that
    "subtract the home page" was confounded because for some sites the
    listing IS the home page; here nothing is subtracted, only repeated
    lines are, and a one-page site loses nothing.

    Returns new dicts; the stored text is never modified, because the door
    checks quotes against the FULL text and a quote from a stripped line
    must still verify.
    """
    from collections import Counter
    split = [[ln.strip() for ln in (pg.get("text") or "").split("\n")] for pg in pages]

    # THE SAME PAGE UNDER TWO URLS IS ONE PAGE, and the 25-site measurement
    # found it: status-solutions-network kept 6% of its text because its
    # homepage and its /about/ were the same document, so every line
    # "repeated" and the repeat rule ate the whole site. Pages whose line
    # sets overlap by more than 85% are counted once, and only the first is
    # kept in the brief.
    keep_idx, sets = [], []
    for i, lines in enumerate(split):
        s = {ln for ln in lines if ln}
        dup = any(len(s & prev) > 0.85 * max(1, min(len(s), len(prev))) for prev in sets)
        if not dup:
            keep_idx.append(i)
            sets.append(s)
    seen = Counter()
    for i in keep_idx:
        for ln in sets[keep_idx.index(i)]:
            seen[ln] += 1
    out = []
    for i in keep_idx:
        pg, lines = pages[i], split[i]
        kept = [ln for ln in lines
                if ln and len(ln.split()) >= 3 and seen[ln] < 2
                and not CHROME_LINE.match(ln)]
        out.append({**{k: v for k, v in pg.items() if k not in ("text", "html")},
                    "text": "\n".join(kept),
                    "chars_raw": len(pg.get("text") or ""),
                    "chars_kept": sum(len(ln) for ln in kept)})
    return out


def same_site(u: str, base: str) -> bool:
    """Whether `u` is on `base`'s own site: the same host, a subdomain of it,
    or the domain it is a subdomain of, with or without www. The one rule for
    "the company's own pages": links() keeps only these, and sled_review
    refuses a redirect hop to anything else (blind review, 2026-11-24: an
    /about that 301'd to a parent company's site was read as the company's
    own words). An address that will not parse is not on anybody's site."""
    try:
        host = (up.urlsplit(base).hostname or "").lower().removeprefix("www.")
        h = (up.urlsplit(u).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return False
    return bool(h and host) and (h == host or h.endswith("." + host)
                                 or host.endswith("." + h))


def links(body: str, base: str) -> list[str]:
    """Absolute links on `base`'s own site, in page order, deduped: the
    links same_site keeps - the same host less www., a subdomain of it, or
    the domain it is a subdomain of (from news.example.com, example.com
    too), never a sibling such as press.example.com (review round 16,
    2026-12-27: this said "same-registrable-domain", which keeps siblings).

    SAME SITE ONLY. A company's press page routinely links out to the trade
    outlet that covered them, and following that would file a magazine's
    words as the company's own. The engines that read this store are told
    every URL is first-party; that has to be true here or nowhere.
    """
    out, seen = [], set()
    for _, href in HREF.findall(body or ""):
        href = htmllib.unescape(href.strip()).split("#")[0]
        if not href or href.lower().startswith(("mailto:", "tel:", "javascript:")):
            continue
        # A LINK THAT IS NO ADDRESS IS SKIPPED, NEVER A CRASH. 'http://[' (and
        # on Python 3.12 a placeholder such as 'https://[your-domain].com')
        # raises ValueError out of urljoin and urlsplit, and one such href on
        # a readable home page stopped the add-company review with a
        # traceback (blind review, 2026-11-24).
        try:
            u = up.urljoin(base, href)
            parts = up.urlsplit(u)
            h = (parts.hostname or "").lower().removeprefix("www.")
        except ValueError:
            continue
        if parts.scheme not in ("http", "https"):
            continue
        if not same_site(u, base):
            continue
        # DEDUPE ON THE PAGE, NOT THE SPELLING. www.brincdrones.com/about/
        # and brincdrones.com/about/ are one page, and the first pass fetched
        # both - a wasted request at somebody else's expense, and the same
        # words stored twice under two URLs, which would later read as two
        # independent sources for one claim.
        norm = (h, (parts.path or "/").rstrip("/").lower(), parts.query)
        if norm in seen:
            continue
        seen.add(norm)
        out.append(u)
    return out


def pick(urls: list[str], want: re.Pattern) -> list[str]:
    return [u for u in urls
            if want.search(up.urlsplit(u).path or "/")
            and not NOT_A_PAGE.search(up.urlsplit(u).path or "/")][:MAX_PAGES]


# THE RUN'S CLOCK REACHES INSIDE A VISIT. The sweep's budget stopped handing
# out companies, but a company already handed out ran to its end - and one
# company is up to ~80 fetches at one request a second per host, each allowed
# ats.TIMEOUT. So the window in flight at the deadline could outlast the job.
# grab() now refuses to START a fetch once the run's budget is spent or once
# this company has used its own share, so the most anything runs past a
# deadline is the one fetch each worker is already inside.
_RUN_DEADLINE = [None]          # monotonic seconds; set by main() under --budget-seconds
VISIT_CAP = 300                 # seconds one company may spend in one sweep
_VISIT = threading.local()
BUDGET_SPENT = "not fetched: the run's time budget was spent"


def _out_of_time() -> str | None:
    now = time.monotonic()
    if _RUN_DEADLINE[0] is not None and now >= _RUN_DEADLINE[0]:
        return BUDGET_SPENT
    until = getattr(_VISIT, "until", None)
    if until is not None and now >= until:
        return f"not fetched: this site had used its {VISIT_CAP}s of the sweep"
    return None


def grab(url: str, keep_html: bool = False, may=None, report: dict | None = None) -> dict:
    """One page, as {url, text, chars, sha} or {url, unread: why}.

    `may(u)`, when given, is asked of every redirect hop before anything is
    sent to it (ats.follow) and raises to refuse it; a refused hop is a page
    that did not read.

    `report`, when given, is filled with what the returned dict does not say:
    `final`, the address the page was read at after its redirects, and
    `error`, the exception a fetch that did not read raised (the newsroom
    probe stops a site on a refusal, and tells one from a 404 by it)."""
    late = _out_of_time()
    if late:
        return {"url": url, "unread": late}
    try:
        resp = ats._page(url, may=may)            # asks robots.txt first
    except Exception as exc:                      # ats raises its own type
        if report is not None:
            report["error"] = exc
        return {"url": url, "unread": str(exc)[:120]}
    if report is not None:
        report["final"] = str(getattr(resp, "url", "") or url)
    body = getattr(resp, "text", "") or ""
    txt = text_of(body)
    if len(txt) < MIN_TEXT:
        return {"url": url, "unread": f"only {len(txt)} chars of text"}
    out = {"url": url, "text": txt[:MAX_TEXT], "chars": len(txt),
           # the sha is of the WHOLE text, not the stored slice, so a quote
           # checked later is checked against what the page actually said
           "sha": hashlib.sha256(txt.encode("utf-8")).hexdigest()[:16]}
    if keep_html:
        # THE NEWS EXTRACTOR NEEDS ATTRIBUTES. text_of drops <head> and every
        # <time datetime>, article:published_time and JSON-LD date before a
        # parser can see them, so news pages keep their markup, capped.
        #
        # STRIPPED OF WHAT BLOATS IT FIRST. Eight of the first 39 stored news
        # pages hit the cap, and Peregrine's newsroom came back with zero
        # article links in 160KB - inline <style> and <script> had used the
        # whole budget before the list began. Those carry no date and no
        # headline; JSON-LD is the one <script> that does, and it is kept.
        out["html"] = STRIP_HTML.sub(" ", body)[:MAX_HTML]
    return out


def is_article(pg: dict) -> bool:
    """Whether a news page is SHAPED like one article. Used only to rank an
    unflagged legacy index (see revisit_news); a flag, when present, decides."""
    return bool(pg.get("from_index")) or bool(
        ARTICLE.search(up.urlsplit(pg.get("url") or "").path or ""))


# WHY A NEWS PAGE DID NOT READ, BY KIND, for the run's totals. The sweep
# printed "N site(s) unread this run", which counts sites that RAISED - 0 on
# every run - while 126 companies were in state unread and nothing said
# whether that was a bot wall, a rate limit or a dead address (engines audit,
# 2026-12-24). A 403 and a 429 are answers and are counted as what they are.
def fail_kind(why) -> str:
    said = str(why or "")
    if said == BUDGET_SPENT or said.startswith("not fetched:"):
        return "out of time"
    m = re.search(r"\bHTTP (\d{3})\b", said)
    if m:
        return m.group(1) if m.group(1) in ("202", "403", "404", "410", "429") else f"{m.group(1)[0]}xx"
    # the network first: a robots.txt that could not be FETCHED is reported as
    # "network error: robots.txt on <host> did not answer", and is not a refusal
    if said.startswith("network error"):
        return "network"
    if "robots.txt" in said:
        return "robots"
    if re.match(r"only \d+ chars of text", said):
        return "no text"
    return "other"


def revisit_news(company: dict, prior: dict, listed: dict | None = None) -> dict:
    """Re-read a company's known news pages and feeds. Nothing else.

    THE WATCH SWEEP, and the reason four times a day is affordable. `visit`
    reads the homepage, follows about links, follows news links and then hops
    to every article - right for a first read and absurd four times a day.
    This re-asks only the index pages already on file, and follows articles
    only from an index that actually CHANGED: ats._get sends the stored ETag,
    an unchanged page answers 304, and there is nothing new behind it.

    The about pages are left exactly as they were. A description is written
    from them once; it does not need re-reading because a press release
    appeared.

    THE WORKLIST COMES FROM THE COMMITTED INDEX WHEN THE BODIES ARE GONE, and
    that is the whole reason news.yml never produced a file. `data/site_pages/`
    is gitignored (1.6 GB of other people's page text) and is not in the
    workflow's cache, which holds only the ETags. So every scheduled run
    started with no bodies at all, `prior` was `{}`, this loop had nothing to
    iterate, zero pages were re-read, news.py extracted nothing, and the
    `test -f data/news.json` guard failed the job. Four times a day, since the
    day it was written.

    site_pages_index.json IS committed and carries the url and sha of every
    news page for 1,321 companies. That is the record; the bodies are a cache.
    """
    listed = listed or {}
    out = dict(prior)
    # IDENTITY COMES FROM THE COMPANY, NEVER FROM THE CACHE. `out` starts as a
    # copy of the stored body, so with bodies present it inherited id/name/
    # website and looked correct. In CI there are no bodies - site_pages/ is
    # gitignored and only the ETags are cached - so `prior` is {} and this
    # returned a record with NO id. save() then died on rec['id'] before the
    # first company finished, the extract and commit steps were skipped, and
    # the job failed. Every scheduled run, twenty in a row.
    #
    # The worklist was already fixed to come from the committed index for this
    # exact reason (see above); the RECORD it builds was still starting from
    # the cache. visit() has always stamped these three explicitly - this is
    # the same line it uses, and the company argument is the authority.
    out["id"] = company["id"]
    out["name"] = company.get("name")
    out["website"] = (company.get("website") or "").strip() or None
    out["fetched_on"] = dt.date.today().isoformat()
    keep, changed = [], []
    failed: dict[str, int] = {}
    # AT MOST MAX_PAGES NEWSROOMS, the bound visit() found them under. An
    # index committed before the article flag survived carries every article
    # unflagged, so the unflagged pages are ranked newsroom-shaped first and
    # cut at MAX_PAGES: a real index like /newsroom/press-releases is shaped
    # like an article too, so the shape orders the pages and never excludes.
    pages = (prior.get("news") or []) or (listed.get("news") or [])
    rooms = sorted((pg for pg in pages if not pg.get("from_index")),
                   key=is_article)[:MAX_PAGES]
    for pg in rooms:
        fresh = grab(pg["url"], keep_html=True)
        if fresh.get("unread"):
            # a failed fetch is not a change: the page stays as it was, and
            # says why this run could not re-read it (news.extract does not
            # count it as a read; index_entry commits the reason)
            keep.append({**pg, "failed": fresh["unread"]})
            failed[fail_kind(fresh["unread"])] = failed.get(fail_kind(fresh["unread"]), 0) + 1
            continue
        if fresh.get("sha") != pg.get("sha"):
            changed.append(fresh)
        keep.append(fresh)
    # articles only from an index that moved, read off the page just fetched
    # (grab kept its markup) rather than fetching the same index twice; every
    # hop of each on the newsroom's site (newsroom_hop: one that redirects off
    # it is skipped, unread, and is no failed fetch)
    for pg in changed:
        inner = links(pg.get("html") or "", pg["url"])
        for a_ in [x for x in inner
                   if ARTICLE.search(up.urlsplit(x).path or "")][:NEWS_ITEMS]:
            if any(x["url"] == a_ for x in keep):
                continue
            art = grab(a_, keep_html=True, may=newsroom_hop(pg["url"]))
            art["from_index"] = pg["url"]
            if art.get("unread") and art["unread"] != OFF_NEWSROOM:
                failed[fail_kind(art["unread"])] = failed.get(fail_kind(art["unread"]), 0) + 1
            keep.append(art)
    # unchanged indexes keep the articles already stored behind them
    if not changed:
        keep += [pg for pg in (prior.get("news") or []) if pg.get("from_index")]
    # A page we could not re-read at all leaves the company exactly as it was
    # rather than as an empty record. Nothing read means nothing learned.
    if not keep and prior.get("news"):
        keep = list(prior["news"])
    out["news"] = keep
    out["news_changed"] = len(changed)
    out["news_failed"] = failed           # this run's, by kind (fail_kind)
    # THE FEEDS ON FILE. A newsroom the probe took on its feed links fewer than
    # three articles by definition, so re-reading the page alone finds nothing
    # new; the committed entry names the feed (index_entry), and it is asked
    # again here - conditionally, so an unchanged feed is a 304.
    if listed.get("feeds"):
        reread_feeds(out, listed["feeds"], prior)
    return out


def _feed_entry(fu: str, got: list) -> dict:
    import feeds as _feeds
    return {"url": fu, "shape": _feeds.feed_shape(fu), "items": got,
            # the body is what check_news_item verifies the headline against;
            # capped like every other page here
            "body": " ".join(i["headline"] for i in got)}


def reread_feeds(out: dict, urls: list, prior: dict) -> None:
    """Re-read the feeds the committed index names for a probed newsroom, each
    on the company's own domain at every hop. A feed that does not answer
    keeps what was read of it before; a refusal (403, 429, 5xx, robots.txt)
    stops asking that site."""
    import feeds as _feeds
    site = out.get("website") or ""
    old = {f.get("url"): f for f in prior.get("feed") or []}

    def stay(u: str):
        if not own_domain(u, site):
            raise OffSite(f"{u} is not on the company's own domain")
    fresh: list = []
    import news as _news
    urls = [u for u in urls if not _news.is_comment_feed(u)]
    for fu in list(dict.fromkeys(urls))[:PROBE_FEEDS + 1]:
        if not site or not own_domain(fu, site) or _out_of_time():
            continue
        got, _unchanged, note = _feeds.read(fu, may=stay)
        if note:
            kinds = out.setdefault("news_failed", {})
            kinds[fail_kind(note)] = kinds.get(fail_kind(note), 0) + 1
        if got:
            fresh.append(_feed_entry(fu, got))
        elif fu in old:
            # what was read of it before, marked when this run got no answer
            fresh.append({**old[fu], "failed": note} if note
                         else {k: v for k, v in old[fu].items() if k != "failed"})
        if note and stop_reason(ats.AtsError(note)):
            break
    if fresh:
        out["feed"] = fresh


def same_page(a: str, b: str) -> bool:
    """One page under two spellings: the same host give or take www, and the
    same path give or take a trailing slash and case."""
    pa, pb = up.urlsplit(a), up.urlsplit(b)
    return ((pa.hostname or "").lower().removeprefix("www.")
            == (pb.hostname or "").lower().removeprefix("www.")
            and (pa.path or "/").rstrip("/").lower()
            == (pb.path or "/").rstrip("/").lower())


def article_links(html: str, index_url: str, keep=None) -> list[str]:
    """The article-shaped links on one newsroom page, in page order, never the
    page itself, at most NEWS_ITEMS. `keep(u)`, when given, must pass too."""
    return [a for a in links(html, index_url)
            if ARTICLE.search(up.urlsplit(a).path or "")
            and not same_page(a, index_url)
            and (keep is None or keep(a))][:NEWS_ITEMS]


# AN ARTICLE IS READ ON ITS NEWSROOM'S SITE AT EVERY HOP (review round 16,
# 2026-12-27; the owner's rule: a company's news comes from its own domain, and
# a wire's releases - PR Newswire, Business Wire and the like - only with his
# OK). links() takes an article's link only on the hosts same_site keeps for
# the newsroom's address, but its redirects were followed anywhere: a release
# on news.acme.com that 301'd to www.prnewswire.com was asked there and the
# wire's text stored under the newsroom's address. Now each hop of an article
# is asked of newsroom_hop before anything is sent to it, its robots.txt
# included (ats.follow), and a hop off those hosts is not asked at all: the
# article is skipped, kept unread with this reason. It is no refusal - the
# site said nothing - so no host is held and the probe does not stop
# (stop_reason: OffSite), and the watch sweep does not count it as a failed
# fetch.
OFF_NEWSROOM = "skipped: it redirects off the newsroom's site"


def newsroom_hop(index_url: str, may=None):
    """`may` (grab, ats.follow) for an article the newsroom at `index_url`
    links to: a hop off the hosts same_site keeps for `index_url` raises
    OffSite(OFF_NEWSROOM) before anything is sent to it; `may`, when given,
    is asked of each hop too."""
    def stay(u: str):
        if not same_site(u, index_url):
            raise OffSite(OFF_NEWSROOM, refusal=False)
        if may is not None:
            may(u)
    return stay


def hop_articles(out: dict, u: str, html: str, may=None, keep=None, report=None) -> None:
    """THE SECOND HOP. An index page rarely carries a machine-readable date -
    2 of the first 39 had <time datetime> - and the article itself usually
    does (JSON-LD datePublished, article:published_time). So the articles an
    index links to are fetched too, capped, and the extractor takes the date
    from the article when the index has none. A headline with no date
    anywhere is not an item. Read off the markup grab() already kept, not a
    second fetch of the index.

    Every hop of each article is kept on the hosts same_site keeps for `u`
    (newsroom_hop, OFF_NEWSROOM above), `may` asked of each hop too.

    `report`, when given, is passed to every grab; the hop stops at the first
    article whose fetch set report["stop"] through `may` or a refusal."""
    stay = newsroom_hop(u, may)
    for a_ in article_links(html, u, keep):
        if any(same_page(a_, x["url"]) for x in out["news"]):
            continue
        if report is not None and report.get("stop"):
            break
        art = grab(a_, keep_html=True, may=stay, report=report)
        if report is not None:
            report["stop"] = report.get("stop") or stop_reason(report.pop("error", None))
        art["from_index"] = u
        out["news"].append(art)


def read_feeds(out: dict, known: dict | None = None, ask: bool = True, *,
               may=None, report: dict | None = None, cap: int | None = None) -> None:
    """THE FEED, IF THEY PUBLISH ONE. Read after the news pages because that is
    where the <link rel="alternate"> lives, and stored beside them so
    news.extract stays pure. An unchanged feed answers 304 through the same
    conditional request every other fetch here uses, which is what makes a
    sweep four times a day cost almost nothing.

    `known`: {feed url: (items, unchanged, note)} already read by the caller
    in this visit (the probe reads one to judge a page), not asked again;
    with `ask` False only those are used and nothing is fetched.

    The probe's limits (visit() passes none): `may(u)` refuses a feed off the
    company's domain before it is asked, and every hop of one that is;
    `report["stop"]` is set by a feed's refusal (403, 429, 5xx, robots.txt)
    and nothing more is asked after it; `cap` new feeds at most (a WordPress
    post declares a comments feed of its own, twelve posts twelve feeds)."""
    try:
        import feeds as _feeds
        seen_feeds: list[str] = []
        asked = 0
        for pg in out["news"]:
            if not pg.get("html"):
                continue
            for fu in _feeds.feed_urls(pg["html"], pg["url"]):
                if fu in seen_feeds:   # (feed_urls names no comments feed)
                    continue
                seen_feeds.append(fu)
                if not ask and fu not in (known or {}):
                    continue
                had = fu in (known or {})
                if may is not None and not had:
                    try:
                        may(fu)           # off the company's domain: never asked
                    except Exception:                  # noqa: BLE001
                        continue
                if not had:
                    if report is not None and report.get("stop"):
                        continue          # the site said stop: nothing more is asked
                    if cap is not None and asked >= cap:
                        continue
                    asked += 1
                got, _unchanged, note = (known or {}).get(fu) or _feeds.read(fu, may=may)
                if note and report is not None and not had:
                    report["stop"] = report.get("stop") or stop_reason(ats.AtsError(note))
                if got:
                    out.setdefault("feed", []).append(_feed_entry(fu, got))
                elif note:
                    out.setdefault("feed_notes", []).append({"url": fu, "note": note})
    except Exception:                       # a feed must never fail a visit
        pass


def visit(company: dict, news_depth: int = 1) -> dict:
    """Everything one company's own site will tell us, or why it would not."""
    site = (company.get("website") or "").strip()
    out = {"id": company["id"], "name": company.get("name"),
           "website": site or None,
           "fetched_on": dt.date.today().isoformat(),
           "about": [], "news": [], "unread": None}
    if not site:
        out["unread"] = "no website on file"
        return out

    home = grab(site)
    if home.get("unread"):
        # THE HOMEPAGE IS THE WHOLE SITE'S READABILITY. If it will not open,
        # nothing below it will, and guessing /about on a dead host just
        # spends somebody's server twelve more times.
        out["unread"] = f"homepage: {home['unread']}"
        return out
    out["about"].append(home)

    try:
        body = "" if _out_of_time() else ats._page(site).text
    except Exception:
        body = ""
    found = links(body, site)
    for u in pick(found, ABOUT):
        if same_page(u, site):
            continue
        out["about"].append(grab(u))
    for u in pick(found, NEWS):
        pg = grab(u, keep_html=True)
        out["news"].append(pg)
        # the second hop: see hop_articles
        if news_depth and pg.get("html"):
            hop_articles(out, u, pg["html"])
    # THE FEEDS A PAGE NAMES ARE READ ON THE COMPANY'S OWN DOMAIN ONLY (2027-01-01). visit()
    # called read_feeds(out) with no `may`, so the desk's "check news now", write_profiles
    # and a first read sent requests to any feed a page declared on any host - a wire
    # service's, a podcast host's - whose items the door then refused (rule 3) after the
    # request was sent. News comes from the company's own domain; the probe and the watch
    # sweep already held feeds to it (own_domain_only), and now this does too.
    read_feeds(out, may=own_domain_only(site))

    if not out["news"]:
        # A REAL FINDING, and the one the news engine must not paper over.
        # No news page is not no news, and the company page has to say the
        # first thing rather than the second.
        out["no_news_page"] = True
    return out


# ------------------------------------------------------- the newsroom probe --
# THE NEWSROOM PROBE (owner, 2026-12-19, after the first reader pass left 1,274
# of 2,495 companies with no news: "push it when the tests pass. also thats
# nothing"). visit() looks for a newsroom only where the HOMEPAGE links one in
# its server-rendered markup. 516 companies with a website were filed
# no_news_page that way - Axon among them, with a plain /newsroom - and 257
# more never read at all, 70 of them because the homepage is drawn by script
# and has no text until a browser runs it. A script-drawn homepage often sits
# over a server-rendered /news.
#
# So the probe asks the site where its newsroom is, in the site's own words
# first: the sitemaps its robots.txt names, then /sitemap.xml and
# /sitemap_index.xml. Then the addresses newsrooms and blogs live at, and the
# subdomains they live on (blog., news., newsroom., press.). A page is
# TAKEN only on evidence: it reads through grab() (robots.txt at every hop),
# it lands on the company's own domain by the door's own rule
# (news.own_domain), it is not the homepage (a /news that redirects home is no
# newsroom), it has 200+ characters, and it links 3+ article-shaped pages of
# the company's own or declares a feed with dated items. Then the article hop
# and the feed exactly as visit() takes them.
#
# PLAIN CODE, NO MODEL: it costs nothing but the requests, at most
# PROBE_REQUESTS a site before the article hop. A robots.txt refusal, a 403, a
# 429, a 5xx or a host that will not connect STOPS THE SITE: no further
# request goes to it, and the refusal is recorded, never retried around. A
# site whose homepage already refused (403, 429, robots.txt) is not probed at
# all: asking its /news instead would be getting around the refusal.
PROBE_DAYS = 30                 # a company probed this recently is not asked again
# THE PROBE'S VERSION, recorded on every probe (news_probe_v). A company the
# probe looked at and found nothing for is probed again, inside PROBE_DAYS,
# when the probe that looked was an older one - it asked fewer places - but
# never one the site stopped ("stopped at ...", "visit stopped: ..."): that
# was a refusal, and a wider list is no reason to ask again sooner.
# 1: the first probe (13 requests, eleven paths). 2: the wider list
# (owner, 2026-12-19: "keep blogs ... and keep going").
PROBE_VERSION = 2
# per site, before the article hop: both sitemap guesses, every path and every
# subdomain guess when nothing else answers (2 + 18 + 4). robots.txt is not
# counted: every fetch asks it anyway, and robots.py keeps one host's answer a
# day. A redirect hop is a request.
PROBE_REQUESTS = 24
PROBE_MIN_ARTICLES = 3          # article-shaped own-domain links a newsroom shows
PROBE_SITEMAP_READS = 4         # sitemap files read per site, children included
PROBE_SITEMAP_CHILDREN = 2      # children of a sitemap index followed
PROBE_SITEMAP_PAGES = 3         # newsroom addresses a sitemap names, tried
# A SITEMAP IS READ AS A STREAM AND CUT HERE, never downloaded whole: the
# protocol allows 50 MB, and ats._get reads a body whole (and gzips it into the
# HTTP cache) before anybody can slice it. A newsroom index is listed near the
# top of a page sitemap; a cut sitemap is parsed as far as it arrived. One
# that drips is cut at ats.ANSWER_SECONDS. A .gz sitemap is not read at all.
PROBE_SITEMAP_BYTES = 3_000_000
PROBE_FEEDS = 2                 # new feeds asked after the article hop, at most
# WHERE NEWSROOMS AND BLOGS LIVE, most likely first. A blog or a case-study
# list on the company's own site is news (owner, 2026-12-19: "keep blogs").
# The order is measured, not guessed: the newsroom pages the homepages of the
# committed index link (data/site_pages_index.json, 2026-12-19) sit at /blog
# 813, /resources 734, /news 395, /press 105, /newsroom 94, /insights 72,
# /resources/blog 70, /press-releases 49, /media 31, /category/news 24,
# /resources/news 17, /company/news 17, /about/news 16, /company/newsroom 12,
# /about/press 11, /en/news 11, /company/press 8, /en/blog 8; and on the
# subdomain blog. 60 times. Press releases come first because they are what
# the page is for, then the blog; /resources last, because a resource hub
# lists webinars and data sheets beside the posts. (/about-us/news 5 and
# /news-events 6 of the first list gave way to better-yielding ones.)
PROBE_PATHS = ("/newsroom", "/news", "/press", "/press-releases", "/blog",
               "/insights", "/resources/blog", "/media", "/category/news",
               "/resources/news", "/company/news", "/about/news", "/company/newsroom",
               "/about/press", "/en/news", "/company/press", "/en/blog", "/resources")
# THE SUBDOMAINS A NEWSROOM OR A BLOG LIVES ON, each asked at its root
# (https://blog.<base>/, base = the website's host without www.) and judged
# exactly like a path. Asked after the first PROBE_SUBDOMAINS_AT paths: blog.
# out-yields /media and everything after it. A guessed subdomain that does not
# exist - no such name, connection refused, a certificate for another host -
# is ABSENT, not a refusal: the site is not stopped and the next address is
# asked. A 202, 403, 429, 5xx or robots.txt refusal FROM it stops the whole
# site like any other (its robots.txt is asked, per host, at every hop).
PROBE_SUBDOMAINS = ("blog", "news", "newsroom", "press")
PROBE_SUBDOMAINS_AT = 7
# a sitemap index's children worth opening: where a newsroom index or its
# posts would be listed (WordPress lists /news itself in page-sitemap.xml)
SITEMAP_CHILD = re.compile(r"news|press|media|post|blog|article|page", re.I)
SITEMAP_CHILD_FIRST = re.compile(r"news|press|media", re.I)
# a newsroom INDEX, as a sitemap lists it: the path ENDS in a newsroom word
# (not /resources: every site's sitemap lists one, and shortest-first it would
# be tried before the /press-releases the same sitemap names; it is a path guess)
NEWSROOM_PATH = re.compile(r"/(news|newsroom|press|press-releases|press-room|pressroom|"
                           r"press-center|media|media-center|media-room|announcements|"
                           r"blog|insights|news-events|news-and-events|newsandevents)/?$", re.I)
# (as careers_rules._LOC: no two \s* in a row, which backtracks quadratically)
LOC = re.compile(r"<loc>\s*(?:<!\[CDATA\[\s*)?(https?://[^<\]\s]{1,2000})", re.I)
HOME_PATHS = {"", "/index.html", "/index.htm", "/index.php", "/home", "/default.aspx"}
# a language or country segment (/en, /en-us, /us/en-us): the site's front page
# in a language is still its front page (the rule build_board.newsroom_owner uses)
LANG_SEG = re.compile(r"[a-z]{2}([-_][a-z]{2})?", re.I)
# WHERE A REDIRECT MAY LAND AND STILL BE A NEWSROOM. WordPress answers an
# address it does not have by guessing a page whose slug starts the same way
# (/newsroom -> /newsletter-signup/), and every WordPress page declares the
# site's feed and often a sidebar of recent posts - which is all a link count
# sees. A redirect is taken only to a page whose own address is newsroom-shaped.
NEWS_LANDING = re.compile(r"/(press-room|pressroom|press-center|media-center|media-room|"
                          r"news-events|news-and-events|newsandevents)(/|$|\?)", re.I)
# what stops a site: a refusal, a request to slow down, a server error, a
# host that will not connect. A 404 does not: most of PROBE_PATHS are absent
# on most sites, and that is the point of asking.
#
# A 202 STOPS IT TOO. An empty 202 is a bot wall's answer (53 homepages in the
# index said "HTTP 202"): the crawler's name is not being served, and asking
# more addresses of the same wall is getting around it, not reading.
STOP_SAID = re.compile(r"\bHTTP (202|403|429|5\d\d)\b|robots\.txt|^network error", re.I)
# A GUESSED SUBDOMAIN THAT IS NOT THERE, as the network says it in the CONNECT
# PHASE: no such name, a refused connection, a certificate for another host, no
# connection in time. Decided from the exceptions under the fetch's failure
# (absent_host), and from their words only where no type tells. NOT requests'
# ConnectionError as such: that class also covers a host that took the
# connection and then reset it or hung up, and a TLS handshake the host broke
# off - which is how many bot walls turn a crawler away (review of
# 2026-12-19). Those are a host that is there and said no: THERE_SAID, and
# they stop the site.
ABSENT_SAID = re.compile(r"NameResolution|Failed to resolve|Name or service not known|"
                         r"nodename nor servname|getaddrinfo|No address associated|"
                         r"Connection refused|NewConnectionError|"
                         r"CERTIFICATE_VERIFY_FAILED|certificate verify failed|"
                         r"ConnectTimeout|Connection to \S+ timed out", re.I)
THERE_SAID = re.compile(r"Connection aborted|Connection reset|RemoteDisconnected|"
                        r"closed connection without response|Read timed out|ReadTimeout|"
                        r"ProtocolError|ProxyError|Unable to connect to proxy|"
                        r"_ALERT_|handshake failure|Broken pipe", re.I)
HOMEPAGE_REFUSED = re.compile(r"\bHTTP (202|403|429)\b|robots\.txt asks", re.I)


class OffSite(ats.AtsError):
    """A redirect hop off the company's own domain, or an article's off its
    newsroom's site (newsroom_hop), refused before it is sent."""


class Spent(ats.AtsError):
    """A request past the probe's PROBE_REQUESTS for one site, refused before
    it is sent - a redirect hop is a request, and is counted as one."""


def own_domain(url: str, website: str) -> bool:
    import news                     # (news imports this module; asked lazily)
    return news.own_domain(url, website)


def own_domain_only(site: str):
    """A `may` for ats.follow: raises OffSite for any address, redirect hops included,
    off the company's own domain (the website's host or a subdomain of it), before it is
    sent - robots.txt included."""
    def stay(u: str):
        if not site or not own_domain(u, site):
            raise OffSite(f"{u} is not on the company's own domain")
    return stay


def stop_reason(exc) -> str | None:
    """Why a fetch's failure stops the whole site, or None when it does not."""
    if exc is None or isinstance(exc, (OffSite, Spent)):
        return None
    if isinstance(exc, ats.RateLimited):
        return "HTTP 429"
    if isinstance(exc, ats.RobotsRefused):
        said = str(exc)[:100]
        return said if "robots.txt" in said else f"robots.txt: {said}"
    said = str(exc)
    m = STOP_SAID.search(said)
    if not m:
        return None
    return f"HTTP {m.group(1)}" if m.group(1) else said[:100]


def _failure_chain(exc, most: int = 24) -> list:
    """Every exception under one failure: its cause and context, urllib3's
    MaxRetryError.reason, and an exception handed to another as an argument
    (requests' ConnectionError(MaxRetryError), urllib3's
    ProtocolError('Connection aborted.', ConnectionResetError))."""
    out, todo, seen = [], [exc], set()
    while todo and len(out) < most:
        e = todo.pop(0)
        if not isinstance(e, BaseException) or id(e) in seen:
            continue
        seen.add(id(e))
        out.append(e)
        todo += [e.__cause__, e.__context__, getattr(e, "reason", None)]
        todo += [x for x in getattr(e, "args", ()) if isinstance(x, BaseException)]
    return out


def _connect_types() -> tuple[tuple, tuple]:
    """(the types that say a host is there - it took the connection, or broke
    off the TLS handshake - and the types that say it is not)."""
    import http.client
    import socket
    import ssl
    import requests
    import urllib3.exceptions as u3
    there = (requests.exceptions.ReadTimeout, u3.ReadTimeoutError, u3.ProtocolError,
             ConnectionResetError, ConnectionAbortedError, BrokenPipeError,
             http.client.RemoteDisconnected, requests.exceptions.ProxyError, u3.ProxyError)
    # (NameResolutionError is urllib3 2's; under 1.26 a DNS failure is a NewConnectionError)
    gone = (socket.gaierror, getattr(u3, "NameResolutionError", u3.NewConnectionError), u3.NewConnectionError,
            u3.ConnectTimeoutError, requests.exceptions.ConnectTimeout,
            ConnectionRefusedError, ssl.SSLCertVerificationError)
    return there, gone


def absent_host(exc) -> bool:
    """Whether a fetch failed because its host is not there at all - no such
    name, a refused connection, a certificate for another host, no connection
    in time - as against a host that answered and said no (a status, a
    robots.txt refusal), took the connection and then reset it, hung up or
    hung (a read timeout), or broke off the TLS handshake. Only ever asked of
    a GUESSED subdomain: on the site's own host the same failure stops the
    site.

    DECIDED BY THE CONNECT PHASE, never by requests' ConnectionError class:
    that class also covers a reset, a remote disconnect and every SSL error,
    and a bot wall that resets the crawler's connection was filed as 'no such
    host' while the probe asked fifteen more addresses (review of
    2026-12-19). Anything in the chain saying a connection was made wins; a
    failure with no type that tells is read by its words, and one whose words
    do not tell either (robots.py's bare "(ConnectionError)") stops the site."""
    if exc is None or not str(stop_reason(exc) or "").startswith("network error"):
        return False
    import ssl
    chain = _failure_chain(exc)
    there, gone = _connect_types()
    for e in chain:
        if isinstance(e, there) or (isinstance(e, ssl.SSLError)
                                    and not isinstance(e, ssl.SSLCertVerificationError)):
            return False
    if any(isinstance(e, gone) for e in chain):
        return True
    said = " | ".join(str(e) for e in chain)
    return not THERE_SAID.search(said) and bool(ABSENT_SAID.search(said))


def subdomain_roots(site: str) -> list[str]:
    """https://blog.<base>/ and its kin for one website (base: its host
    without www.), in PROBE_SUBDOMAINS order. None for a host that is an
    address, carries a port, has one label, or already is such a subdomain."""
    p = up.urlsplit(site or "")
    host = (p.hostname or "").lower().rstrip(".")
    base = host.removeprefix("www.")
    if not base or "." not in base or p.port or re.fullmatch(r"[\d.]+|\[?[0-9a-f:]+\]?", base) \
            or base.split(".")[0] in PROBE_SUBDOMAINS:
        return []
    return [f"{p.scheme or 'https'}://{s}.{base}/" for s in PROBE_SUBDOMAINS]


def is_home(final: str, site: str) -> bool:
    """A page that is the company's homepage under another address: the site
    itself, /index.html and its kin, and the front page in a language or
    country (/en/, /en-us/, /us/en-us/), which multinational sites send a
    retired /newsroom to."""
    pf = up.urlsplit(final)
    if same_page(final, site):
        return True
    same_host = ((pf.hostname or "").lower().removeprefix("www.")
                 == (up.urlsplit(site).hostname or "").lower().removeprefix("www."))
    segs = [x for x in (pf.path or "").split("/") if x]
    while segs and LANG_SEG.fullmatch(segs[0]):
        segs.pop(0)
    rest = ("/" + "/".join(segs)) if segs else ""
    return same_host and rest.rstrip("/").lower() in HOME_PATHS


def lands_on_a_newsroom(asked: str, final: str) -> bool:
    """Whether a page asked at `asked` that answered at `final` is still a
    newsroom-shaped address: no redirect at all (give or take a trailing slash
    and case), or one to a path a newsroom has and no page that is not one
    (NOT_A_PAGE: a demo request, a signup, a careers page)."""
    if same_page(asked, final):
        return True
    path = up.urlsplit(final).path or "/"
    return bool((NEWS.search(path) or NEWSROOM_PATH.search(path) or NEWS_LANDING.search(path))
                and not NOT_A_PAGE.search(path))


def said_stop(unread) -> str | None:
    """stop_reason for a fetch that is known only by what it said (a page's
    `unread`, visit()'s "homepage: ..."), or None."""
    said = str(unread or "")
    said = said[len("homepage: "):] if said.startswith("homepage: ") else said
    return stop_reason(ats.AtsError(said)) if said else None


def home_sha(entry: dict | None, site: str) -> str | None:
    """The homepage text's sha as the index or a visit holds it (the homepage
    is the first about page visit() reads), for telling a catch-all server
    that answers /newsroom with the front page from a newsroom."""
    for pg in (entry or {}).get("about") or []:
        if pg.get("sha") and pg.get("url") and same_page(pg["url"], site):
            return pg["sha"]
    return None


def probe_news(company: dict, home: str | None = None) -> dict:
    """Look for one company's newsroom where its homepage did not point.

    `home`: the homepage text's sha when one is on file (home_sha); a page
    with the same text is the homepage, whatever address answered with it.

    Returns {found, method, articles, feed, requests, stop, cut, clock, why,
    news, feed, feed_notes}: `found` the newsroom's address (None when
    nothing was taken), `cut` the run's deadline cut it, `clock` what the
    site's own VISIT_CAP share said when it ran out, `method` sitemap /
    path / feed, `news` the pages exactly as
    visit() would hold them (the newsroom, then its articles flagged
    from_index). Fetches; never writes."""
    site = (company.get("website") or "").strip()
    res = {"found": None, "method": None, "articles": 0, "feed": False,
           "requests": 0, "stop": None, "cut": False, "clock": "", "why": "", "news": []}
    if not site:
        res["why"] = "no website on file"
        return res
    p = up.urlsplit(site)
    root = f"{p.scheme}://{p.netloc.lower()}"
    tried: list[str] = []
    notes: list[str] = []
    known_feeds: dict = {}
    page: dict = {}

    def stay(u: str):
        if not own_domain(u, site):
            raise OffSite(f"{u} is not on the company's own domain")

    # EVERY REQUEST IS COUNTED, A REDIRECT HOP TOO. ats.follow asks `may` of
    # each hop before it is sent, so the count is made there: a site whose
    # every address 301s twice used to cost three times PROBE_REQUESTS
    # (review of 2026-12-19: 13 counted, 39 sent).
    def counted(u: str):
        stay(u)
        if res["requests"] >= PROBE_REQUESTS:
            raise Spent(f"the probe's {PROBE_REQUESTS} requests for this site are spent")
        res["requests"] += 1

    # TWO CLOCKS, TOLD APART. The run's deadline (BUDGET_SPENT) cutting a probe
    # is not a look at the site: `cut`, nothing recorded, asked again next run.
    # The SITE'S OWN share (VISIT_CAP) running out is: a site slow enough to use
    # it up would use it up on every run, and was asked two dozen requests a run
    # and never recorded (review of 2026-12-19). That is `clock`, and a probe
    # that asked anything before it ran out is recorded as looked at.
    def timed_out(said) -> bool:
        said = str(said or "")
        if said == BUDGET_SPENT:
            res["cut"] = True
        elif said.startswith("not fetched:"):
            res["clock"] = res["clock"] or said
        return bool(res["cut"] or res["clock"])

    def spend() -> bool:
        """Whether another address may be asked (counted() counts it)."""
        if res["stop"] or res["cut"] or res["clock"] or res["requests"] >= PROBE_REQUESTS:
            return False
        return not timed_out(_out_of_time())

    def stopped(at: str, why: str | None) -> bool:
        if why:
            res["stop"] = why
            res["why"] = f"stopped at {at}: {why}"
        return bool(why)

    def raw(url: str) -> str | None:
        """One sitemap's text: robots.txt at every hop (ats.follow), streamed
        and cut at PROBE_SITEMAP_BYTES or ats.ANSWER_SECONDS, never cached."""
        if up.urlsplit(url).path.lower().endswith(".gz") or not spend():
            return None
        try:
            resp = ats.follow(url, lambda u: ats._one(u, stream=True), may=counted)
        except Exception as exc:                   # ats raises its own type
            stopped(url, stop_reason(exc))
            return None
        try:
            status = getattr(resp, "status_code", 200)
            if status == 429:
                try:
                    ats._back_off(url, resp)       # the gate holds the host, and raises
                except ats.AtsError as exc:
                    stopped(url, stop_reason(exc))
                return None
            if status != 200:
                stopped(url, stop_reason(ats.AtsError(f"HTTP {status} for {url}")))
                return None
            if not own_domain(str(getattr(resp, "url", "") or url), site):
                return None
            buf = bytearray()
            quit_at = ats._answer_began(resp) + ats.ANSWER_SECONDS   # (the look at its first bytes inside it)
            try:
                for chunk in ats._answer_chunks(resp):
                    buf += chunk
                    if len(buf) >= PROBE_SITEMAP_BYTES or time.monotonic() > quit_at:
                        break                      # parsed as far as it arrived
            except Exception as exc:               # noqa: BLE001 (a torn stream)
                stopped(url, stop_reason(ats.AtsError(f"network error: {exc}")))
                return None
        finally:
            try:
                resp.close()
            except Exception:                      # noqa: BLE001
                pass
        ctype = ((getattr(resp, "headers", None) or {}).get("content-type") or "")
        raw_bytes = bytes(buf[:PROBE_SITEMAP_BYTES])
        return raw_bytes.decode(ats.best_charset(raw_bytes, ctype, None), "replace")

    def judge(url: str, method: str, guess: bool = False) -> bool:
        """`guess`: `url` is a guessed subdomain's root, where a host that is
        not there (absent_host) is an answer - none here - not a stop."""
        if any(same_page(url, t) for t in tried) or not spend():
            return False
        tried.append(url)
        where = up.urlsplit(url).path or "/"
        if guess:
            where = (up.urlsplit(url).hostname or url) + where
        r: dict = {}
        hops: list = []

        def hop(u: str):
            counted(u)                             # raises before anything is sent
            hops.append(u)
        pg = grab(url, keep_html=True, may=hop, report=r)
        if str(pg.get("unread") or "").startswith("not fetched:"):
            timed_out(pg["unread"])                # a clock, not the site
            return False
        # A GUESSED SUBDOMAIN THAT IS NOT THERE: the failure came on the
        # guessed host itself (the last hop asked was on it - a redirect from
        # it to the site's own host that will not connect still stops the
        # site), and it is no such name, no connection, no certificate.
        if guess and hops and (up.urlsplit(hops[-1]).hostname or "").lower() \
                == (up.urlsplit(url).hostname or "").lower() and absent_host(r.get("error")):
            notes.append(f"{where}: no such host")
            return False
        if stopped(url, stop_reason(r.get("error"))):
            return False
        if pg.get("unread"):
            notes.append(f"{where}: {pg['unread'][:60]}")
            return False
        final = r.get("final") or url
        if not own_domain(final, site):
            notes.append(f"{where}: lands off the company's domain")
            return False
        if is_home(final, site) or (home and pg.get("sha") == home):
            notes.append(f"{where}: is the homepage")
            return False
        if not lands_on_a_newsroom(url, final):
            notes.append(f"{where}: redirected to a page that is no newsroom "
                         f"({(up.urlsplit(final).path or '/')[:40]})")
            return False
        html = pg.get("html") or ""
        arts = article_links(html, final, keep=lambda a: own_domain(a, site))
        by_feed = False
        if len(arts) < PROBE_MIN_ARTICLES:
            import feeds as _feeds
            for fu in [f for f in _feeds.feed_urls(html, final) if own_domain(f, site)][:1]:
                if not spend():
                    break
                got = _feeds.read(fu, may=counted)
                known_feeds[fu] = got
                if stopped(fu, stop_reason(ats.AtsError(got[2])) if got[2] else None):
                    return False
                by_feed = any(i.get("date") for i in got[0] or [])
            if not by_feed:
                notes.append(f"{where}: {len(arts)} article link(s), no dated feed")
                return False
        pg["url"] = final
        page.update(pg)
        res.update(found=final, method="feed" if by_feed else method,
                   articles=len(arts))
        return True

    # 1. THE SITE'S OWN SITEMAPS. robots.txt is read once per host (robots.py
    # keeps it a day) and the Sitemap lines it lists are kept beside its rules.
    if not _out_of_time():
        try:
            ats.ask_robots(root + "/")
        except Exception as exc:                   # noqa: BLE001
            stopped(root + "/robots.txt", stop_reason(exc) or str(exc)[:100])
    todo: list[str] = []
    for u in [s for s in robots.sitemaps(root) if own_domain(s, site)][:2] + \
            [root + "/sitemap.xml", root + "/sitemap_index.xml"]:
        if u not in todo:
            todo.append(u)
    seen_maps: set = set()
    cands: list[str] = []
    while todo and len(seen_maps) < PROBE_SITEMAP_READS and not res["stop"] and spend():
        u = todo.pop(0)
        if u in seen_maps:
            continue
        seen_maps.add(u)
        xml = raw(u)
        if not xml:
            continue
        locs = [x for x in dict.fromkeys(htmllib.unescape(m.group(1))
                                         for m in LOC.finditer(xml))
                if own_domain(x, site)]
        if "<sitemapindex" in xml[:4000].lower():
            kids = sorted((k for k in locs if SITEMAP_CHILD.search(up.urlsplit(k).path or "")),
                          key=lambda k: 0 if SITEMAP_CHILD_FIRST.search(k) else 1)
            todo = [k for k in kids[:PROBE_SITEMAP_CHILDREN] if k not in seen_maps] + todo
            continue
        for x in locs:
            path = up.urlsplit(x).path or "/"
            if NEWSROOM_PATH.search(path) and not NOT_A_PAGE.search(path) \
                    and not any(same_page(x, c) for c in cands):
                cands.append(x)
        if cands:
            break
    cands.sort(key=lambda x: (len(up.urlsplit(x).path or "/"), x))
    for u in cands[:PROBE_SITEMAP_PAGES]:
        if judge(u, "sitemap"):
            break

    # 2. THE ADDRESSES NEWSROOMS AND BLOGS LIVE AT, on the site's own host,
    # and the subdomains they live on (after the first PROBE_SUBDOMAINS_AT
    # paths), in order, until one is taken or the site's requests are spent.
    if not res["found"]:
        places = [(root + path, "path", False) for path in PROBE_PATHS]
        places[PROBE_SUBDOMAINS_AT:PROBE_SUBDOMAINS_AT] = [
            (u, "subdomain", True) for u in subdomain_roots(site)]
        for u, method, guess in places:
            if res["stop"] or res["cut"] or res["clock"] or res["requests"] >= PROBE_REQUESTS:
                break
            if judge(u, method, guess):
                break

    if not res["found"]:
        if not res["why"]:
            res["why"] = ("; ".join(notes[:4]) or "nothing answered") + \
                f" ({res['requests']} request(s))"
            if res["clock"]:
                res["why"] = f"the site's {VISIT_CAP}s were spent: {res['why']}"
        return res

    # 3. THE ARTICLE HOP AND THE FEED, exactly as visit() takes them.
    out = {"news": [page]}
    hop = {}
    hop_articles(out, res["found"], page.get("html") or "", may=stay,
                 keep=lambda a: own_domain(a, site), report=hop)
    if hop.get("stop"):
        res["stop"] = hop["stop"]            # kept what was read; the site said stop
    if any(pg.get("unread") == BUDGET_SPENT for pg in out["news"]):
        res["cut"] = True                    # the run's clock cut the hop short
    # (after a stop, only a feed already read: no further request to the site;
    # a feed off the company's domain is never asked, and a feed's refusal
    # stops the site like any other)
    fr: dict = {"stop": res["stop"]}
    read_feeds(out, known_feeds, ask=not res["stop"], may=stay, report=fr, cap=PROBE_FEEDS)
    res["stop"] = res["stop"] or fr.get("stop")
    res["news"] = out["news"]
    res["feed"] = bool(out.get("feed"))
    for k in ("feed", "feed_notes"):
        if out.get(k):
            res[k] = out[k]
    res["why"] = (f"newsroom {res['found']} ({res['method']}, {res['articles']} "
                  f"article link(s), feed {'yes' if res['feed'] else 'no'})")
    return res


def probe_record(company: dict, body: dict | None, prior: dict | None,
                 res: dict, today: str) -> tuple[dict, dict]:
    """(body, committed index entry) for a probe that FOUND a newsroom, merged
    into what is on file: the about pages, the website and every other field
    stay; the news pages and feeds are the probe's."""
    prior = prior or {}
    rec = dict(body or {})
    rec["id"] = company["id"]
    rec["name"] = company.get("name") or rec.get("name")
    rec["website"] = ((company.get("website") or "").strip() or rec.get("website")
                      or prior.get("website"))
    rec.setdefault("about", [])
    rec["fetched_on"] = today
    rec["news"] = res["news"]
    for k in ("feed", "feed_notes"):
        if res.get(k):
            rec[k] = res[k]
        else:
            rec.pop(k, None)
    rec["no_news_page"] = False
    # A HOMEPAGE THAT DID NOT READ IS NOT A SITE THAT DID NOT. news.extract
    # reads `unread` as "nothing on this site answered" and extracts nothing,
    # so a newsroom found under a script-drawn homepage would be read and then
    # thrown away. What the homepage said is kept, under its own name.
    was = rec.get("unread") or prior.get("unread")
    if was:
        rec["homepage_unread"] = was
    rec["unread"], rec["unread_on"] = None, None
    rec["news_probed_on"] = today
    rec["news_probe_method"] = res["method"]
    rec["news_probe_note"] = res["why"][:200]
    rec["news_probe_v"] = PROBE_VERSION
    return rec, {**prior, **index_entry(rec, prior)}


def keep_probed_newsroom(company: dict, rec: dict, body: dict | None,
                         entry: dict | None, reread: bool = False) -> dict:
    """A fresh visit() of a company whose newsroom THE PROBE found, made whole.

    visit() looks for a newsroom only where the homepage links one, which is
    exactly where a probed newsroom is not - so every later visit (the
    write-up run's, the desk's "check news now" --refetch) came back with no
    news page, and the body was saved that way: news.extract then said
    'no_news_page' for a company with a newsroom on file (review of
    2026-12-19). When the visit found no news page and the committed entry
    holds one the probe found, the newsroom is kept: re-read through
    revisit_news when `reread` (the desk asked for the news now), else carried
    from the stored body. A homepage that read as a script-drawn shell is
    moved to homepage_unread as probe_record does; a site that did not answer
    at all is left exactly as visit() said."""
    entry = entry or {}
    if rec.get("news") or not entry.get("news_probe_method") or not entry.get("news"):
        return rec
    why = str(rec.get("unread") or "")
    if why and not why.startswith("homepage: only "):
        return rec
    body = body or {}
    if why:
        rec["homepage_unread"] = why
        rec["unread"], rec["unread_on"] = None, None
    if reread:
        fresh = revisit_news(company, body, entry)
        rec["news"] = fresh.get("news") or []
        feed = fresh.get("feed")
    else:
        rec["news"] = list(body.get("news") or [])
        feed = body.get("feed")
    if feed:
        rec["feed"] = feed
    rec.pop("no_news_page", None)
    for f in PROBE_FIELDS:
        if entry.get(f) is not None and rec.get(f) is None:
            rec[f] = entry[f]
    return rec


def reprobe(entry: dict) -> bool:
    """Whether a company an OLDER probe looked at is asked again by this one
    inside PROBE_DAYS: it found nothing (no newsroom on file, which the
    worklist has already checked), and the site did not stop it - a
    refusal ("stopped at ...: HTTP 403", "visit stopped: ...") is never
    asked again sooner because there are more places to ask."""
    try:
        v = int(entry.get("news_probe_v") or 1)
    except (TypeError, ValueError):
        v = 1
    note = str(entry.get("news_probe_note") or "")
    return v < PROBE_VERSION and not entry.get("news_probe_method") \
        and not note.startswith(("stopped at ", "visit stopped"))


def probe_worklist(companies: list, idx: dict, today: dt.date,
                   ids: list | None = None) -> tuple[list, dict]:
    """(companies to probe, oldest probe first; {reason: count} left out).

    A company with a website and NO news page on file: filed no_news_page, or
    unread for any reason but having no website, or never read at all. Not
    one hidden from the news (news_hidden), nor one whose website leads to
    someone else's newsroom (build_board.newsroom_owner), nor one whose
    homepage refused us (a 403, a 429, robots.txt). Not one probed within
    PROBE_DAYS, unless --id names it - or an older probe (news_probe_v below
    PROBE_VERSION, or none) looked and found nothing, and the site did not
    stop it: the wider list asks places that probe never did."""
    import collections
    import build_board
    left = collections.Counter()
    rows = []
    for c in companies:
        cid = c.get("id")
        if not cid or (ids and cid not in ids):
            continue
        if not (c.get("website") or "").strip():
            left["no website"] += 1
            continue
        if c.get("news_hidden"):
            left["news hidden"] += 1
            continue
        if build_board.newsroom_owner(c):
            left["someone else's newsroom"] += 1
            continue
        e = idx.get(cid)
        if e is not None:
            why = str(e.get("unread") or "")
            if e.get("news"):
                left["has a news page"] += 1
                continue
            if why == "no website on file":
                left["filed with no website"] += 1
                continue
            if HOMEPAGE_REFUSED.search(why):
                left["homepage refused us"] += 1
                continue
            if not (e.get("no_news_page") or why):
                left["read, nothing to probe"] += 1
                continue
            last = e.get("news_probed_on")
            if last and not ids and not reprobe(e):
                try:
                    if (today - dt.date.fromisoformat(last)).days < PROBE_DAYS:
                        left[f"probed within {PROBE_DAYS} days"] += 1
                        continue
                except ValueError:
                    pass
        rows.append(c)
    rows.sort(key=lambda c: ((idx.get(c["id"]) or {}).get("news_probed_on") or "", c["id"]))
    return rows, dict(left)


def probe_one(c: dict, entry: dict | None) -> dict:
    """One company: visit() first when it was never read, then the probe
    when it still has no news page. Fetches; never writes.

    A SITE THAT REFUSED THE VISIT IS NOT PROBED. Any page visit() asked - the
    homepage, an about page, a news page - that answered 202, 403, 429, a 5xx
    or a robots.txt refusal, or a host that would not connect, stops the site
    for this run: two dozen more addresses after a 429 on /about is getting
    around it (review of 2026-12-19). The reason is returned as `stop`."""
    out = {"id": c["id"], "visited": None, "res": None, "stop": None}
    site = (c.get("website") or "").strip()
    if entry is None:
        v = visit(c)
        out["visited"] = v
        pages = (v.get("news") or []) + (v.get("about") or [])
        if v.get("news") or v.get("unread") == "no website on file" \
                or any(pg.get("unread") == BUDGET_SPENT for pg in pages) \
                or str(v.get("unread") or "").endswith(BUDGET_SPENT):
            return out
        for said in [v.get("unread")] + [pg.get("unread") for pg in pages]:
            why = said_stop(said)
            if why:
                out["stop"] = why
                return out
        entry = index_entry(v, None)
    out["res"] = probe_news(c, home_sha(entry, site))
    return out


def probe_main(a, companies: list, idx: dict) -> int:
    """--probe-news: one line a company; with --write, the bodies and the
    committed index entry, as visit() writes them, and a total."""
    import collections
    import concurrent.futures as cf
    today = dt.date.today()
    rows, left_out = probe_worklist(companies, idx, today, a.id or None)
    if a.limit:
        rows = rows[:a.limit]
    print(f"{len(rows)} company site(s) to probe for a newsroom"
          f"{'' if a.write else ' -- LOOKING ONLY, nothing is saved'}")
    if left_out:
        print("  left out: " + ", ".join(f"{k} {v}" for k, v in sorted(left_out.items())))
    print()
    tally = collections.Counter()
    deadline = time.monotonic() + a.budget_seconds if a.budget_seconds else None
    _RUN_DEADLINE[0] = deadline
    raised: list = []

    def guarded(c):
        _VISIT.until = time.monotonic() + VISIT_CAP
        try:
            return probe_one(c, idx.get(c["id"]))
        except Exception as exc:                       # noqa: BLE001
            raised.append((c["id"], f"{type(exc).__name__}: {exc}"[:200]))
            return {"id": c["id"], "raised": True}
        finally:
            _VISIT.until = None

    def results(pool):
        todo, inflight = list(rows), set()
        window = max(1, a.workers) * 2
        while todo or inflight:
            while todo and len(inflight) < window:
                if deadline is not None and time.monotonic() >= deadline:
                    tally["not reached (budget)"] += len(todo)
                    todo.clear()
                    break
                inflight.add(pool.submit(guarded, todo.pop(0)))
            if not inflight:
                break
            finished, _ = cf.wait(inflight, return_when=cf.FIRST_COMPLETED)
            for fut in finished:
                inflight.discard(fut)
                yield fut.result()

    stamp = today.isoformat()
    by_id = {c["id"]: c for c in rows}
    done = 0
    try:
        with cf.ThreadPoolExecutor(max_workers=max(1, a.workers)) as pool:
            for got in results(pool):
                cid = got["id"]
                if got.get("raised"):
                    tally["raised"] += 1
                    continue
                v, res = got.get("visited"), got.get("res")
                entry = idx.get(cid)
                body = None
                if v is not None:
                    if any(pg.get("unread") == BUDGET_SPENT
                           for pg in (v.get("news") or []) + (v.get("about") or [])) \
                            or str(v.get("unread") or "").endswith(BUDGET_SPENT):
                        tally["cut by the budget"] += 1
                        continue
                    if v.get("unread"):
                        v["unread_on"] = stamp
                    entry = index_entry(v, None)
                    body = v
                    tally["read for the first time"] += 1
                    if got.get("stop"):
                        # the visit was refused: not probed, and recorded as
                        # looked at so the next run does not ask again at once
                        tally["stopped by the site"] += 1
                        entry["news_probed_on"] = stamp
                        entry["news_probe_note"] = f"visit stopped: {got['stop']}"[:200]
                        entry["news_probe_v"] = PROBE_VERSION
                    if a.write:
                        save(v)
                        idx[cid] = entry
                    if res is None:
                        n = sum(1 for pg in v.get("news") or [] if not pg.get("from_index"))
                        said = (f"visit: {n} news page(s) linked from the homepage" if n
                                else f"STOP  visit: {got['stop']}" if got.get("stop")
                                else f"visit: {v.get('unread') or 'nothing to probe'}")
                        print(f"  {cid[:30]:32} {said[:110]}")
                        continue
                elif a.write:
                    body = load(cid)
                if res["cut"] or (res.get("clock") and not res["requests"] and not res["found"]):
                    # (a site whose share the visit used up was not probed at all:
                    # asked again next run, with no visit before it)
                    tally["cut by the budget" if res["cut"] else "cut by the site's clock"] += 1
                    print(f"  {cid[:30]:32} cut by the {'run' if res['cut'] else 'site'}'s "
                          f"clock; asked again next run")
                    continue
                if res["found"]:
                    tally[f"found ({res['method']})"] += 1
                    print(f"  {cid[:30]:32} FOUND {res['found'][:80]}  {res['method']}, "
                          f"{res['articles']} article link(s), feed {'yes' if res['feed'] else 'no'}"
                          f"{', then ' + res['stop'] if res['stop'] else ''}")
                    if a.write:
                        rec, idx[cid] = probe_record(by_id[cid], body, entry, res, stamp)
                        save(rec)
                else:
                    tally["stopped by the site" if res["stop"]
                          else "none found (site clock spent)" if res.get("clock")
                          else "none found"] += 1
                    print(f"  {cid[:30]:32} {'STOP ' if res['stop'] else 'none '} {res['why'][:110]}")
                    if a.write and entry is not None:
                        idx[cid] = {**entry, "news_probed_on": stamp,
                                    "news_probe_note": res["why"][:200],
                                    "news_probe_v": PROBE_VERSION}
                done += 1
                if a.write and done % 25 == 0:
                    save_index(idx)
    finally:
        _RUN_DEADLINE[0] = None
    if a.write:
        save_index(idx)
    print("\n  total: " + (", ".join(f"{k} {v}" for k, v in sorted(tally.items())) or "nothing"))
    for cid, why in raised[:10]:
        print(f"      raised, nothing recorded: {cid}: {why}")
    if not a.write:
        print("\n  Re-run with --write to save what was found. No model was asked.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(allow_abbrev=False)  # (argparse read '--probe' as --probe-news; review round 16)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--id", action="append", default=[])
    ap.add_argument("--sector")
    ap.add_argument("--category")
    ap.add_argument("--refetch", action="store_true",
                    help="revisit companies already in the store")
    ap.add_argument("--news", action="store_true",
                    help="WATCH MODE: re-read only the news index pages and "
                         "feeds already on file, never the homepage or the "
                         "about pages. This is what a four-times-a-day sweep "
                         "runs, and it is the whole cost argument: 4,259 "
                         "index pages answering 304 costs almost nothing, "
                         "where a full visit re-reads every site from the top.")
    ap.add_argument("--probe-news", action="store_true",
                    help="THE NEWSROOM PROBE: for companies with a website and no "
                         "news page on file, ask the site's own sitemaps, the "
                         "usual newsroom and blog addresses (/newsroom, /news, "
                         "/press, /blog...) and subdomains (blog., news.). "
                         "No model, robots.txt at every hop; a 403, 429, 5xx or "
                         "robots.txt refusal stops that site. Look only without "
                         "--write. See probe_news")
    ap.add_argument("--skip-unread-days", type=int, default=7,
                    help="do not re-ask a host that would not answer within N days")
    ap.add_argument("--workers", type=int, default=4,
                    help="companies in flight at once. ats._host_gate already "
                         "serialises callers to ONE host, so this parallelises "
                         "across hosts and a rude server stalls only its own lane")
    ap.add_argument("--budget-seconds", type=float, default=None,
                    help="stop handing out companies once this much wall-clock "
                         "time has passed. What was read is saved; what was not "
                         "sorts first next run, because the worklist rotates on "
                         "fetched_on. A job times out on the clock, not on a "
                         "row count, and this is the bound in the same unit")
    ap.add_argument("--cache-hit", default=None, metavar="HIT",
                    help="news.yml: whether today's conditional-request cache was already saved "
                         "when this run restored it (actions/cache's own cache-hit: 'true', or "
                         "anything else). A run that is NOT a hit saves the cache at its end, so it "
                         "reads the newsrooms whose saved validators are oldest (watch_order)")
    a = ap.parse_args()

    companies = admin.read_companies()
    if isinstance(companies, dict):
        companies = list(companies.values())
    idx = index()
    today = dt.date.today()
    if a.probe_news:
        return probe_main(a, companies, idx)

    rows = [c for c in companies if c.get("id")]
    if a.id:
        rows = [c for c in rows if c["id"] in set(a.id)]
    if a.sector:
        rows = [c for c in rows if c.get("sector") == a.sector]
    if a.category:
        rows = [c for c in rows if c.get("category") == a.category]
    if a.news:
        # ONLY WHAT ALREADY HAS A NEWSROOM. A company with no news page on
        # file has nothing to re-read, and asking its homepage again four
        # times a day is exactly the traffic this mode exists to avoid. New
        # newsrooms are found by the weekly full pass, not by the watch.
        rows = [c for c in rows if (idx.get(c["id"]) or {}).get("news")]
    elif not a.refetch:
        rows = [c for c in rows if c["id"] not in idx]
    # A HOST THAT WOULD NOT ANSWER LAST WEEK IS NOT ASKED AGAIN TONIGHT. The
    # discovery log learned this the hard way: two degraded runs wrote 55
    # false "gave up" notes that persisted for weeks. Here the refusal is
    # dated and expires, so a site that was down is retried and a site that
    # is gone stops costing a request a night.
    def recently_unread(c):
        e = idx.get(c["id"]) or {}
        if not e.get("unread") or not e.get("unread_on"):
            return False
        try:
            return (today - dt.date.fromisoformat(e["unread_on"])).days < a.skip_unread_days
        except ValueError:
            return False
    rows = [c for c in rows if not recently_unread(c)]
    # OLDEST FIRST, SO THE LIMIT ROTATES. rows[:limit] takes the same first
    # 600 companies in company order every time, so the watch re-read seneca
    # through byga four times a day and the 716 newsrooms after them were
    # never opened at all. A cap is a rate, not a subset - which is the rule
    # render_attempts.json already states for boards: recorded on the ATTEMPT,
    # never the outcome, because the whole point is to rotate turns. Sorting
    # by when we last fetched gives the same property with no new file, and a
    # company never fetched sorts first.
    saves = a.news and a.cache_hit is not None and a.cache_hit != "true"
    seen = validators_seen() if saves else None
    rows = watch_order(rows, idx, seen)
    if a.limit:
        rows = rows[:a.limit]

    print(f"{len(rows)} company site(s) to read"
          f"{'' if a.write else ' -- LOOKING ONLY'}\n")
    if not a.write:
        for c in rows[:12]:
            print(f"  {c['id'][:28]:30} {(c.get('website') or '(no website)')[:52]}")
        if len(rows) > 12:
            print(f"  ...and {len(rows) - 12} more")
        print("\n  Re-run with --write to fetch them.")
        return 0

    import concurrent.futures as cf
    got = {"about": 0, "news": 0, "unread": 0}
    learned: list[str] = []              # read this run, so their validators are in the cache
    failed: dict[str, int] = {}          # news fetches that did not read, by kind
    failed_cos: dict[str, int] = {}      # ... and how many companies had one
    done = 0
    with cf.ThreadPoolExecutor(max_workers=max(1, a.workers)) as pool:
        # WATCH MODE READS ONLY THE NEWSROOMS. A full visit re-reads the
        # homepage and every about page, which is right once and absurd four
        # times a day.
        one = ((lambda c: revisit_news(c, load(c["id"]) or {}, idx.get(c["id"])))
               if a.news else visit)

        # ONE SITE MUST NOT COST THE NIGHT. ThreadPoolExecutor.map re-raises a
        # worker's exception when the result is iterated, and nothing caught
        # it - so a single unreadable site out of 600 killed main(), Python
        # exited 1, and the two steps that matter ("extract behind the door",
        # "commit what changed") were skipped by the workflow. Every page read
        # before the bad one was thrown away. news.yml failed four times a day
        # for days on end while the same command with --limit 3 passed.
        #
        # A site that raises has NOT BEEN READ, which is a state this file
        # already has a name and a rule for. It is recorded as unread with the
        # exception as its reason, exactly as a refused fetch is, and the run
        # carries on. Nothing here writes a description in its place.
        # WHAT RAISED IN *THIS* RUN, recorded where it happened. Reading it
        # back off the returned record instead looked equivalent and was not:
        # revisit_news carries the stored record forward, so a site that
        # raised once kept its unread_why for ever and was reported as raising
        # on every later sweep, long after it started reading fine.
        raised: list = []
        lock = threading.Lock()

        def guarded(c):
            _VISIT.until = time.monotonic() + VISIT_CAP
            try:
                rec = one(c)
                if not a.news and (idx.get(c["id"]) or {}).get("news_probe_method"):
                    # a newsroom the probe found is not one visit() can see
                    rec = keep_probed_newsroom(c, rec, load(c["id"]), idx.get(c["id"]),
                                               reread=True)
                # last run's failure is not this run's news
                rec.pop("unread_why", None)
                # A COMPANY THE RUN'S DEADLINE CUT SHORT IS NOT A READ. It is
                # not saved, so its fetched_on stays old and it sorts first
                # next run; a company that spent its OWN share is saved, and
                # rotates to the back like any other read.
                if any(pg.get("unread") == BUDGET_SPENT
                       for pg in (rec.get("news") or []) + (rec.get("about") or [])):
                    rec["_cut"] = True
                return rec
            except Exception as exc:                       # noqa: BLE001
                why = f"{type(exc).__name__}: {exc}"[:200]
                with lock:
                    raised.append((c["id"], why))
                return {"id": c["id"], "website": c.get("website"),
                        "unread": True, "unread_why": why,
                        "about": [], "news": []}
            finally:
                _VISIT.until = None

        # THE BOUND IS A CLOCK, BECAUSE THE JOB'S IS. --limit 600 was the
        # "bounded, like the news sweep" promise, and it bounded the wrong
        # unit: news.yml times out at 90 minutes, and 600 newsrooms took
        # 76, 85 and 48 minutes on the three runs that finished. From
        # 2026-09-13 to 09-26 fifty-five of fifty-eight runs were cancelled
        # at 1h30m, and each was colder than the last - the ETag cache is
        # saved only by a run that completes, so every run since restored
        # the one 09-12 saved, sent two-week-old validators, and paid full
        # fetches plus article hops for every index that had moved. Nothing
        # was extracted and nothing was committed for two weeks.
        #
        # pool.map submits every row up front, so a deadline could not stop
        # it handing out work. This hands out a window at a time and stops
        # handing out when the budget is spent; what is in flight finishes
        # (one fetch is bounded by ats.TIMEOUT), the index is saved as it
        # always was, and the rows not reached sort first next time because
        # their fetched_on is the oldest. A cap is a rate, not a subset.
        deadline = (time.monotonic() + a.budget_seconds
                    if a.budget_seconds else None)
        _RUN_DEADLINE[0] = deadline
        window = max(1, a.workers) * 2
        todo = list(rows)
        inflight: set = set()
        left = 0

        def results():
            nonlocal left
            while todo or inflight:
                while todo and len(inflight) < window:
                    if deadline is not None and time.monotonic() >= deadline:
                        left += len(todo)
                        todo.clear()
                        break
                    inflight.add(pool.submit(guarded, todo.pop(0)))
                if not inflight:
                    break
                finished, _ = cf.wait(inflight, return_when=cf.FIRST_COMPLETED)
                for fut in finished:
                    inflight.discard(fut)
                    yield fut.result()

        for rec in results():
            if rec.pop("_cut", False):
                left += 1
                continue
            if rec.get("unread"):
                rec["unread_on"] = today.isoformat()
                got["unread"] += 1
            got["about"] += sum(1 for p in (rec.get("about") or []) if p.get("text"))
            got["news"] += sum(1 for p in (rec.get("news") or []) if p.get("text"))
            for kind, n in (rec.get("news_failed") or {}).items():
                failed[kind] = failed.get(kind, 0) + n
                failed_cos[kind] = failed_cos.get(kind, 0) + 1
            save(rec)
            idx[rec["id"]] = index_entry(rec, idx.get(rec["id"]))
            learned.append(rec["id"])
            done += 1
            if done % 25 == 0:
                print(f"  ... {done}/{len(rows)}")
                save_index(idx)

    _RUN_DEADLINE[0] = None
    save_index(idx)
    if saves and validators_file() is not None:
        now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
        on_file = {c.get("id") for c in companies}
        kept = {k: v for k, v in {**seen, **dict.fromkeys(learned, now)}.items() if k in on_file}
        validators_file().parent.mkdir(parents=True, exist_ok=True)
        validators_file().write_text(json.dumps(kept, indent=1, sort_keys=True))
        print(f"\n  this run saves the day's cache: fresh validators for {len(learned)} companies; "
              f"the oldest it holds is from {min(kept.values(), default='never')}")
    if left:
        print(f"\n  budget of {a.budget_seconds:.0f}s spent with {left} of "
              f"{len(rows)} not read. They are not skipped: fetched_on rotates, "
              f"so they sort first next run.")
    if raised:
        print(f"\n  {len(raised)} site(s) RAISED and were recorded unread "
              f"rather than ending the run:")
        for cid, why in raised[:10]:
            print(f"      {cid}: {why}")
        if len(raised) > 10:
            print(f"      ... and {len(raised) - 10} more")
    readable = sum(1 for v in idx.values() if not v.get("unread"))
    nonews = sum(1 for v in idx.values() if v.get("no_news_page"))
    print(f"\n  {got['about']} about-page(s), {got['news']} news page(s), "
          f"{got['unread']} site(s) unread this run")
    if a.news:
        # the sweep's failures by kind: a 403 wall, a 429 and a dead address
        # are three different jobs, and "0 unread" said none of them
        print(f"  news fetches that did not read: {sum(failed.values())}"
              + (" (" + ", ".join(f"{n} {kind} at {failed_cos[kind]} companies"
                                   for kind, n in sorted(failed.items(), key=lambda kv: -kv[1])) + ")"
                 if failed else ""))
    print(f"  index now holds {len(idx)} companies, {readable} readable, "
          f"{nonews} with no news page found; bodies in {DIR.relative_to(ROOT)}/")
    print("\n  UNREAD IS NOT EMPTY. A site we could not open has not been "
          "found to\n  have no customers and no news; it has not been read. "
          "Nothing here\n  writes a description in its place.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
