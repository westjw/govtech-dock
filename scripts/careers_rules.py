#!/usr/bin/env python3
"""Where is a company's careers page? The rules every finder shares.

MEASURED 2026-11-29. 914 companies were "no board on file". A random 48 of
them had their home page opened in a browser under the crawler's own name:
33 link no careers page at all (a real absence), 7 are closed by robots.txt
(a fact to report), and 7 have a careers page or a board the finders had
missed. None of the seven was missed for want of a cleverer guess. Each was a
rule that was wrong, or missing:

  - a home page linking /jobs.htm, where a refusal at a GUESSED /jobs threw
    the careers page already read away;
  - a stale board link on the home page, unreadable, that ended the look
    before the careers page (and the live board in its frame) was opened;
  - a careers link that leaves for ANOTHER registered domain: a separate
    jobs site, or the parent's careers site. The older finder followed any
    of them and could file the parent's page as this company's own;
  - and one page that must never be found: a white paper on "grant
    opportunities", which the word "opportunit" in a link's address was
    enough to follow.

So the rules, each with the failure it prevents:

  A LABEL IS THE WHOLE LINK, NOT A WORD IN IT (label_says_careers). "Careers",
  "Jobs at Acme", "Join our team", "Work with us", "Open positions", "We're
  hiring", "Employment". Never "Grant Opportunities", "Career Technical
  Education", "Job Safety Analysis": those are products and papers.

  A PATH SAYS CAREERS WHEN ONE OF ITS SEGMENTS IS A CAREERS WORD
  (path_says_careers): /careers, /jobs.htm, /company/careers-1,
  /careers/job-openings, /join-our-team. An allow-list of whole segments, so
  /project/white-paper-grant-opportunities-for-courts is not one, and bare
  "opportunities" is no careers word at all.

  A LINK TO ANOTHER REGISTERED DOMAIN IS NEVER THE COMPANY'S CAREERS PAGE
  (sort_links). Where that domain is a job platform's it is where a board may
  be named, and the board is still held to both of the owner's checks. Where
  it is anybody else's (a parent's careers site, a sister company's jobs
  site) it is written down as "careers link goes to <domain>" for the owner
  and nothing there is read as this company's. Prepared's page links Axon's
  board; hoopla's links its parent's; a program cannot tell which.

  A CAREERS PAGE SAYS SO ITSELF (page_says_careers). The link that led to a
  page is somebody's label for it. The page's own words must carry careers
  vocabulary before it is filed as a careers page.

  A GUESS IS ASKED ONLY OF A SITE THAT OFFERED NOTHING, AND THE LIST IS
  SHORT (guesses). The finders' callers keep the control request: one host in
  five answers 200 to an address that cannot exist, and there a guess says
  nothing. A file-ending guess (/jobs.htm, /careers.php) is asked only of a
  site whose own links end that way.

  A SITEMAP THE SITE'S OWN robots.txt LISTS IS THE SITE SPEAKING
  (sitemap_lines, sitemap_candidates): an address in it whose path says
  careers is a candidate, on the company's own registered domain only.

Nothing here makes a request, and nothing here decides whose board a board
is. Standard library only.
"""
from __future__ import annotations

import html as html_lib
import re
import urllib.parse

# How many careers-looking addresses one company may have opened beyond its
# home page, and how many guessed paths may be asked of a site that offered
# none. A sweep is ~900 other people's websites; the cost of a rule here is
# multiplied by that.
MAX_CANDIDATES = 3
MAX_GUESSES = 10
MAX_SITEMAP_READS = 2           # the sitemap, and one sitemap it names (an index)

_TWO_PART_TLD = {"co", "com", "org", "net", "gov", "ac", "edu"}


def host_of(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url or "").hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def registered(host: str) -> str:
    """acme.co.uk from careers.acme.co.uk: the name somebody registered. By
    rule of thumb, the same one find_site_boards._site_of uses (the selftest
    holds the two together)."""
    labels = (host or "").lower().rstrip(".").split(".")
    n = 3 if (len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _TWO_PART_TLD) else 2
    return ".".join(labels[-n:])


def same_site(url: str, website: str) -> bool:
    """Is `url` on the registered domain the website on file is on?"""
    a, b = host_of(url), host_of(website)
    return bool(a) and bool(b) and registered(a) == registered(b)


# ---- what a link says ------------------------------------------------------

_LABEL = re.compile(
    r"^(?:(?:our |view |see |explore )?careers?(?: page| site| opportunities| with us|"
    r" (?:at|@) [\w .&'-]{1,30})?|"
    r"jobs?(?: openings| opportunities| (?:at|@) [\w .&'-]{1,30})?|"
    r"join (?:us|our team|the team)|work (?:with|for) us|work (?:at|@) [\w .&'-]{1,30}|"
    r"(?:view |see |all |current |our )?(?:open (?:positions?|roles?|jobs)|"
    r"(?:job |current )?openings)|"
    r"we(?:'|\u2019)?re hiring|we are hiring|now hiring|hiring|vacancies|"
    r"employment(?: opportunities)?)[\s!.>\u00bb\u2192]*$", re.I)


def label_says_careers(words: str) -> bool:
    """Is this link's whole label a careers label? A paragraph is not a label."""
    words = re.sub(r"\s+", " ", words or "").strip()
    return 0 < len(words) <= 60 and bool(_LABEL.match(words))


_EXT = re.compile(r"\.(?:html?|php|aspx?|jsp|cfm)$", re.I)
_SEGMENT = re.compile(
    r"(?:careers?|jobs?)(?:-\d{1,2})?|"
    r"join-?us|join-our-team|join-the-team|work-?with-?us|work-?here|work-at-[a-z0-9-]{1,30}|"
    r"employment|(?:career|job|employment)-opportunities|"
    r"(?:current-|job-)?openings|open-?(?:positions?|roles?)|"
    r"hiring|we-are-hiring|vacancies", re.I)


def path_ends_careers(path: str) -> bool:
    """Is the path's LAST segment a careers word: /jobs.htm, /company/careers,
    /careers/job-openings - and not /careers/perks, one of a careers page's
    own sub-pages."""
    segs = [s for s in (path or "").split("/") if s]
    return bool(segs) and bool(_SEGMENT.fullmatch(_EXT.sub("", segs[-1])))


def path_says_careers(path: str) -> bool:
    """Does one whole segment of this path name a careers page?"""
    for seg in (path or "").split("/"):
        if seg and _SEGMENT.fullmatch(_EXT.sub("", seg)):
            return True
    return False


_NOT_A_PAGE = re.compile(r"\.(?:pdf|docx?|xlsx?|pptx?|zip|png|jpe?g|gif|svg|webp|mp4|mov|ics|"
                         r"xml|rss|json|css|js)$|/(?:feed|rss|wp-json)(?:/|$)", re.I)
_ARTICLE = re.compile(r"/(?:blog|news|press|resources?|insights?|articles?|stories|posts?|"
                      r"events?|webinars?|projects?|case-stud\w+|white-?papers?)(?:/|$)", re.I)


# ---- a page's links, with where on the page each sits ----------------------

_A = re.compile(r"<a\b[^<>]{0,6000}>", re.I)
_HREF = re.compile(r"""\bhref\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""", re.I)
_ZONE = re.compile(r"<(/?)(nav|header|footer)\b[^<>]{0,2000}>", re.I)
_NOT_A_LINK = re.compile(r"[{}<>\\\s;`$]|%7B", re.I)


def _without(page: str, tag: str) -> str:
    """The page with every <tag>...</tag> cut, found with str.find: a lazy
    regex rescans to the end of the page from every opener nobody closed."""
    low, out, i = page.lower(), [], 0
    while True:
        j = low.find("<" + tag, i)
        if j < 0:
            out.append(page[i:])
            return "".join(out)
        out.append(page[i:j])
        k = low.find("</" + tag, j)
        if k < 0:
            return "".join(out)
        end = low.find(">", k)
        i = (end + 1) if end > 0 else len(page)


def anchors(page: str, base: str) -> list[tuple[str, str, str]]:
    """(absolute address, the link's words, zone) for each <a href> a reader
    could follow. zone is "nav" inside a <nav>, <header> or <footer> and
    "body" anywhere else: where a site keeps its Careers link."""
    page = (page or "")[:1_500_000]
    for tag in ("script", "style", "noscript"):
        page = _without(page, tag)
    low = page.lower()
    marks = [(m.start(), m.group(1) == "") for m in _ZONE.finditer(page)]
    out, seen, depth, at = [], set(), 0, 0
    for m in _A.finditer(page):
        while at < len(marks) and marks[at][0] < m.start():
            depth = depth + 1 if marks[at][1] else max(0, depth - 1)
            at += 1
        h = _HREF.search(m.group(0))
        if not h:
            continue
        href = html_lib.unescape(h.group(1).strip("\"'")).strip()
        if (not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:"))
                or _NOT_A_LINK.search(href)):
            continue
        try:
            url = urllib.parse.urljoin(base, href).split("#")[0]
        except ValueError:
            continue
        if not url.startswith("http"):
            continue
        end = low.find("</a", m.end(), m.end() + 2000)
        inner = page[m.end():end] if end >= 0 else page[m.end():m.end() + 200]
        words = re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^<>]*>", " ", inner))).strip()
        if (url, words) not in seen:
            seen.add((url, words))
            out.append((url, words, "nav" if depth else "body"))
    return out


# Where a company posts or talks, which is nobody's careers site: a link to
# one is neither followed nor written down as "careers link goes to".
_POSTS_ON = frozenset({"linkedin", "indeed", "glassdoor", "facebook", "twitter", "x",
                       "youtube", "instagram", "google", "wellfound", "angel",
                       "ziprecruiter", "builtin", "monster", "usajobs", "governmentjobs",
                       "handshake", "joinhandshake", "themuse", "dice", "simplyhired"})


def sort_links(links, website: str, is_platform=None) -> dict:
    """A page's links sorted into what a finder may do with each.

      own       addresses on the company's own registered domain that read as
                careers, best first (a label in the nav beats a label in the
                body beats an address alone; shorter paths first)
      platform  careers-looking links to a job platform's host: where a board
                may be named, never this company's page
      leaves    [(address, registered domain)] careers-looking links to any
                other registered domain: written down, never followed

    `links` is anchors()' rows, or (address, words) pairs. `is_platform(url)`
    says whether an address is on a job platform the caller knows."""
    own: dict[str, tuple] = {}
    platform, leaves, gone = [], [], set()
    for n, row in enumerate(links or ()):
        url, words = row[0], row[1]
        zone = row[2] if len(row) > 2 else "body"
        try:
            parts = urllib.parse.urlsplit(url)
        except ValueError:
            continue
        path = parts.path or "/"
        if parts.scheme not in ("http", "https") or _NOT_A_PAGE.search(path):
            continue
        label = label_says_careers(words)
        named = path_says_careers(path)
        sub = (parts.hostname or "").lower().split(".")[0] in ("careers", "jobs")
        if not (label or named or sub):
            continue
        if _ARTICLE.search(path) and not label:
            continue                    # a post called /blog/jobs-report
        if same_site(url, website):
            rank = (0 if label and zone == "nav" else 1 if label else 2, len(path), n)
            key = (parts.hostname or "").lower() + path.rstrip("/")
            if key not in own or rank < own[key][0]:
                own[key] = (rank, url)
        elif is_platform is not None and is_platform(url):
            if url not in platform:
                platform.append(url)
        else:
            domain = registered(host_of(url))
            if domain.split(".")[0] in _POSTS_ON:
                continue
            if domain and domain not in gone:
                gone.add(domain)
                leaves.append((url, domain))
    return {"own": [u for _r, u in sorted(own.values())], "platform": platform,
            "leaves": leaves}


def leaves_words(domains) -> str:
    """The sentence a finder files for a careers link that leaves the site."""
    names = list(dict.fromkeys(d for d in domains if d))[:3]
    return ("careers link goes to " + ", ".join(names) + ": another site (a parent's or a "
            "sister company's?), for the owner to say whose; nothing there is read as "
            "this company's")


# ---- does the page itself say it is a careers page --------------------------

_VOCABULARY = re.compile(
    r"\b(?:careers?|jobs?|join (?:us|our team|the team)|work (?:with|for) us|"
    r"positions?|openings?|appl(?:y|ications?)|hiring|employment|"
    r"vacanc(?:y|ies)|resum[e\u00e9]|cv|equal opportunity|benefits|"
    r"recruit\w*|internships?)\b", re.I)


def page_says_careers(words: str) -> bool:
    """Do the page's own visible words carry careers vocabulary - three
    different terms of it, in its first screens? One "apply" is a grant
    form and one "jobs" is a print queue; "careers" beside "apply" and
    "positions" is a careers page."""
    found = {m.group(0).lower()[:4] for m in _VOCABULARY.finditer((words or "")[:6000])}
    return len(found) >= 3


# ---- guessed paths ---------------------------------------------------------

# Most likely first: the cap (MAX_GUESSES) cuts the tail, not the head.
GUESS_PATHS = ("/careers", "/jobs", "/company/careers", "/about/careers",
               "/about-us/careers", "/join-us", "/join-our-team", "/employment",
               "/openings", "/job-openings")
_ENDINGS = (".htm", ".html", ".php", ".aspx")


def site_ending(links, website: str) -> str:
    """The file ending the site's own pages carry (.htm, .php ...), or "" -
    asked of the home page's links, so /jobs.htm is guessed only of a site
    whose own addresses end that way."""
    seen: dict[str, int] = {}
    for row in links or ():
        url = row[0]
        if not same_site(url, website):
            continue
        path = urllib.parse.urlsplit(url).path.lower()
        for e in _ENDINGS:
            if path.endswith(e):
                seen[e] = seen.get(e, 0) + 1
    return max(seen, key=lambda e: (seen[e], -_ENDINGS.index(e))) if seen else ""


def guesses(links=(), website: str = "", cap: int = MAX_GUESSES) -> list[str]:
    """The paths worth one ask each of a site that offered no careers link,
    at most `cap`. A site whose own pages end .htm is asked /careers.htm,
    /jobs.htm and /employment.htm right after /careers and /jobs."""
    ending = site_ending(links, website) if website else ""
    out = list(GUESS_PATHS[:2])
    if ending:
        out += [p + ending for p in ("/careers", "/jobs", "/employment")]
    out += GUESS_PATHS[2:]
    return out[:max(0, min(cap, MAX_GUESSES))]


# ---- the sitemap a robots.txt lists -----------------------------------------

_SITEMAP_LINE = re.compile(r"^\s*sitemap\s*:\s*(https?://\S+)\s*$", re.I | re.M)
_LOC = re.compile(r"<loc>\s*(?:<!\[CDATA\[)?\s*(https?://[^<\]\s]{1,2000})", re.I)


def sitemap_lines(robots_txt: str) -> list[str]:
    """The sitemap addresses a robots.txt lists (RFC 9309 leaves the line to
    the sitemaps protocol: it belongs to no user-agent group)."""
    return list(dict.fromkeys(m.group(1) for m in _SITEMAP_LINE.finditer(robots_txt or "")))[:10]


def sitemap_candidates(xml: str, website: str) -> tuple[list[str], list[str]]:
    """(careers addresses a sitemap lists, sitemaps it names instead).

    Only addresses on the company's own registered domain, and only paths
    that say careers (path_says_careers): a sitemap of 40,000 product pages
    gives none. Best first, the shortest path. The second list is a sitemap
    index's children on the same domain, the ones a page (not a post or a
    product) would be in first."""
    xml = (xml or "")[:3_000_000]
    locs = [html_lib.unescape(m.group(1)) for m in _LOC.finditer(xml)]
    index = "<sitemapindex" in xml[:4000].lower()
    mine = [u for u in dict.fromkeys(locs) if same_site(u, website)]
    if index:
        kids = sorted(mine, key=lambda u: (0 if re.search(r"page", u, re.I) else
                                           2 if re.search(r"post|product|tag|categor|author", u, re.I)
                                           else 1))
        return [], kids
    found = []
    for u in mine:
        path = urllib.parse.urlsplit(u).path
        if path_says_careers(path) and not _NOT_A_PAGE.search(path) and not _ARTICLE.search(path):
            found.append(u)
    found.sort(key=lambda u: len(urllib.parse.urlsplit(u).path))
    return found[:MAX_CANDIDATES], []
