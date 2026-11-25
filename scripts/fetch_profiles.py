#!/usr/bin/env python3
"""Pull the pages a company writes about itself. Mechanical half only.

    python3 scripts/fetch_profiles.py                      # look only
    python3 scripts/fetch_profiles.py --write --limit 40
    python3 scripts/fetch_profiles.py --write --id verkada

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
    def slim(pages):
        out = []
        for p in pages:
            e = ({"url": p["url"], "chars": p.get("chars"), "sha": p.get("sha")}
                 if p.get("text") else {"url": p["url"], "unread": p.get("unread")})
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
    return entry


def save_index(idx: dict) -> None:
    INDEX.write_text(json.dumps(idx, indent=1, sort_keys=True))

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
    """Absolute, same-registrable-domain links, in page order, deduped.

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


def grab(url: str, keep_html: bool = False, may=None) -> dict:
    """One page, as {url, text, chars, sha} or {url, unread: why}.

    `may(u)`, when given, is asked of every redirect hop before anything is
    sent to it (ats.follow) and raises to refuse it; a refused hop is a page
    that did not read."""
    late = _out_of_time()
    if late:
        return {"url": url, "unread": late}
    try:
        resp = ats._page(url, may=may)            # asks robots.txt first
    except Exception as exc:                      # ats raises its own type
        return {"url": url, "unread": str(exc)[:120]}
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
            keep.append(pg)               # a failed fetch is not a change
            continue
        if fresh.get("sha") != pg.get("sha"):
            changed.append(fresh)
        keep.append(fresh)
    # articles only from an index that moved, read off the page just fetched
    # (grab kept its markup) rather than fetching the same index twice
    for pg in changed:
        inner = links(pg.get("html") or "", pg["url"])
        for a_ in [x for x in inner
                   if ARTICLE.search(up.urlsplit(x).path or "")][:NEWS_ITEMS]:
            if any(x["url"] == a_ for x in keep):
                continue
            art = grab(a_, keep_html=True)
            art["from_index"] = pg["url"]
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
    return out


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
    def same_page(a: str, b: str) -> bool:
        pa, pb = up.urlsplit(a), up.urlsplit(b)
        return ((pa.hostname or "").lower().removeprefix("www.")
                == (pb.hostname or "").lower().removeprefix("www.")
                and (pa.path or "/").rstrip("/").lower()
                == (pb.path or "/").rstrip("/").lower())

    for u in pick(found, ABOUT):
        if same_page(u, site):
            continue
        out["about"].append(grab(u))
    for u in pick(found, NEWS):
        pg = grab(u, keep_html=True)
        out["news"].append(pg)
        # THE SECOND HOP. An index page rarely carries a machine-readable
        # date - 2 of the first 39 had <time datetime> - and the article
        # itself usually does (JSON-LD datePublished, article:published_time).
        # So the articles an index links to are fetched too, capped, and the
        # extractor takes the date from the article when the index has none.
        # A headline with no date anywhere is not an item.
        if news_depth and pg.get("html"):
            # the index grab() just read, not a second fetch of it
            inner = links(pg["html"], u)
            arts = [a for a in inner if ARTICLE.search(up.urlsplit(a).path or "")
                    and not same_page(a, u)][:NEWS_ITEMS]
            for a_ in arts:
                if any(same_page(a_, x["url"]) for x in out["news"]):
                    continue
                art = grab(a_, keep_html=True)
                art["from_index"] = u
                out["news"].append(art)

    # THE FEED, IF THEY PUBLISH ONE. Read after the news pages because that is
    # where the <link rel="alternate"> lives, and stored beside them so
    # news.extract stays pure. An unchanged feed answers 304 through the same
    # conditional request every other fetch here uses, which is what makes a
    # sweep four times a day cost almost nothing.
    try:
        import feeds as _feeds
        seen_feeds: list[str] = []
        for pg in out["news"]:
            if not pg.get("html"):
                continue
            for fu in _feeds.feed_urls(pg["html"], pg["url"]):
                if fu in seen_feeds:
                    continue
                seen_feeds.append(fu)
                got, _unchanged, note = _feeds.read(fu)
                if got:
                    out.setdefault("feed", []).append(
                        {"url": fu, "shape": _feeds.feed_shape(fu),
                         "items": got,
                         # the body is what check_news_item verifies the
                         # headline against; capped like every other page here
                         "body": " ".join(i["headline"] for i in got)})
                elif note:
                    out.setdefault("feed_notes", []).append({"url": fu, "note": note})
    except Exception:                       # a feed must never fail a visit
        pass

    if not out["news"]:
        # A REAL FINDING, and the one the news engine must not paper over.
        # No news page is not no news, and the company page has to say the
        # first thing rather than the second.
        out["no_news_page"] = True
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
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
    a = ap.parse_args()

    companies = admin.read_companies()
    if isinstance(companies, dict):
        companies = list(companies.values())
    idx = index()
    today = dt.date.today()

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
    rows.sort(key=lambda c: ((idx.get(c["id"]) or {}).get("fetched_on") or ""))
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
            save(rec)
            idx[rec["id"]] = index_entry(rec, idx.get(rec["id"]))
            done += 1
            if done % 25 == 0:
                print(f"  ... {done}/{len(rows)}")
                save_index(idx)

    _RUN_DEADLINE[0] = None
    save_index(idx)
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
    print(f"  index now holds {len(idx)} companies, {readable} readable, "
          f"{nonews} with no news page found; bodies in {DIR.relative_to(ROOT)}/")
    print("\n  UNREAD IS NOT EMPTY. A site we could not open has not been "
          "found to\n  have no customers and no news; it has not been read. "
          "Nothing here\n  writes a description in its place.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
