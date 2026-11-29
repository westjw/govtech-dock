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

  A LINK TO ANYWHERE BUT THE COMPANY'S OWN GROUND IS NEVER ITS CAREERS PAGE
  (sort_links, theirs). The ground is what the website on file names: its
  host and the sub-domains under it, and only its path or its host when the
  website is a page inside a larger site (www.parentco.com/milo,
  assetlife.parentco.com): the parent's /careers is the parent's. Where the
  link goes to a job platform's host it is where a board may be named, and the
  board is still held to both of the owner's checks. Where it is anybody
  else's (a parent's careers site, a sister company's jobs site) it is
  written down as "careers link goes to <domain>" for the owner and nothing
  there is read as this company's. Prepared's page links Axon's board;
  hoopla's links its parent's; a program cannot tell which.

  A PAGE WHOSE ADDRESS SAYS ONLY "JOBS" SAYS CAREERS ITSELF (page_vouches,
  page_says_careers). "Jobs" is the one careers word a print queue also has.
  Where it is the only careers word in the address, the page must show it is
  a careers page by its STRUCTURE before it is filed as one: a title or a
  heading of its own that is a careers heading ("Jobs at Acme", "Open
  positions"), a list of links that read like roles, an employer's own
  phrase ("we're hiring", "no open positions") in its own words, or two
  different careers terms there. Never the bare "jobs", "apply" or "career"
  of a product, and never the site's navigation. Nowhere else is the gate
  asked.

  A GUESS IS ASKED ONLY OF A SITE THAT OFFERED NO WORKING CAREERS PAGE, AND
  THE LIST IS SHORT (guesses). "Offered" is not "linked": a careers link
  that answers 404, or opens a page that is not a careers page, has offered
  nothing, and the real page at /careers is one guess away. The finders'
  callers keep the control request: one host in five answers 200 to an
  address that cannot exist, and there a guess says nothing. A file-ending
  guess (/jobs.htm, /careers.php) is asked only of a site whose own links
  end that way.

  A SITEMAP THE SITE'S OWN robots.txt LISTS IS THE SITE SPEAKING
  (robots.sitemaps, sitemap_candidates): an address in it whose path ENDS in
  a careers word is a candidate (never a posting under /careers/), inside the
  company's own ground only.

Nothing here makes a request, and nothing here decides whose board a board
is. Standard library only.
"""
from __future__ import annotations

import html as html_lib
import re
import typing
import urllib.parse

# How many careers-looking addresses one company may have opened beyond its
# home page, and how many guessed paths may be asked of a site that offered
# none. A sweep is ~900 other people's websites; the cost of a rule here is
# multiplied by that.
MAX_CANDIDATES = 3
MAX_GUESSES = 10
MAX_SITEMAP_READS = 2           # the sitemap, and one sitemap it names (an index)

_TWO_PART_TLD = {"co", "com", "org", "net", "gov", "ac", "edu"}
# Hosts where unrelated organisations each hold ONE label under a shared name:
# acme.github.io and parentco.github.io are two sites, and the last two labels
# alone would call them one (and file the one's careers page as the other's).
# A short list of the common shared hosts, not the public suffix list.
_SHARED_SUFFIX = frozenset({
    "github.io", "gitlab.io", "vercel.app", "netlify.app", "herokuapp.com", "wixsite.com",
    "pages.dev", "workers.dev", "web.app", "firebaseapp.com", "azurewebsites.net",
    "appspot.com", "blogspot.com", "wordpress.com", "weebly.com", "squarespace.com",
    "myshopify.com", "webflow.io", "onrender.com", "fly.dev", "notion.site", "carrd.co",
    "glitch.me", "repl.co", "surge.sh", "cloudfront.net"})
# The US locality names (austin.tx.us, ci.austin.tx.us, dallas.k12.tx.us) are
# one label under a state's own: tx.us is nobody's site.
_US_SUB = frozenset({"k12", "ci", "co", "cc", "lib", "tec", "pvt", "gen", "state", "dst",
                     "isa", "nsn", "fed", "kids"})


def host_of(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url or "").hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def registered(host: str) -> str:
    """acme.co.uk from careers.acme.co.uk: the name somebody registered, by
    rule of thumb and not the public suffix list: the last two labels, three
    under a two-part country name (co.uk), one label more under a shared host
    (acme.github.io) and under a US locality's state (austin.tx.us,
    dallas.k12.tx.us). find_site_boards._site_of IS this function."""
    labels = (host or "").lower().rstrip(".").split(".")
    n = 3 if (len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _TWO_PART_TLD) else 2
    if ".".join(labels[-2:]) in _SHARED_SUFFIX:
        n = 3
    elif len(labels) >= 3 and labels[-1] == "us" and len(labels[-2]) == 2:
        n = 4 if len(labels) >= 4 and labels[-3] in _US_SUB else 3
    return ".".join(labels[-n:])


# ---- whose address is it: the ground a website on file names -----------------
#
# MOVED HERE FROM find_site_boards (2026-11-29), where the sweep's Whose and
# site_index still use it. Discovery asked "is this address on the company's
# registered domain?", and a record whose website is a PAGE INSIDE a larger
# site (www.parentco.example/openblue) or a sub-domain of one
# (assetlife.parentco.example) read the parent's /careers as its own, and
# --write filed it as the product line's board with no one to say no: 26
# records of the 916 with no board were in that shape. One definition, so the
# two finders cannot disagree about whose page a page is.

def _host(url: str) -> str:
    u = url or ""
    try:
        h = urllib.parse.urlparse(u if "//" in u else "https://" + u).netloc
    except ValueError:              # "http://[not-an-address": a page can write anything
        return ""
    return h.lower().split(":")[0].removeprefix("www.")


def own_site(page: str, website: str) -> bool:
    """The page's host is the website's host, or one sits under the other
    (careers.acme.com and acme.com).

    THE SAME RULE AS page_belt._same_site, word for word, and selftest holds
    the two together. It is written out here because page_belt imports the
    whole admin server, and a finder that runs on a bare CI machine should
    not need the admin to know what a host is.

    IT IS THE FIRST HALF OF WHOSE PAGE AN ADDRESS IS, AND NOT ENOUGH ALONE
    (`theirs` is both halves, for one website; the sweep's Whose adds the other
    records on file). It decides which links may be followed and which
    addresses may be asked.
    """
    a, b = _host(page), _host(website)
    return bool(a and b) and (a == b or a.endswith("." + b) or b.endswith("." + a))


# A locale in an address is not a part of a site: acme.com/en-us is acme.com,
# and so is us.acme.com. THE LIST IS SHORT ON PURPOSE. A word left off it
# costs a company whose site lives under /fi its automatic answer (its
# careers page files under off_site, and a person looks). A word wrongly on
# it turns a product line's path into "the whole host" and hands that
# product the parent's board, which is the mistake this section exists to
# stop. "it" is Italian and it is also somebody's IT division: not here.
_LOCALE_WORDS = frozenset({"en", "us", "uk", "gb", "ca", "au", "de", "fr", "es", "eu",
                           "usa", "eng", "intl", "global"})
# "en-US", "fr_ca": the one shape that is a locale whatever its letters.
_LOCALE_ONLY = re.compile(r"^[a-z]{2}[-_][a-z]{2}$", re.I)
# The page a site's front door answers at is not a part of the site either.
_FRONT_DOOR = frozenset({"home", "index", "default", "main", "welcome"})
_FILE_NAME = re.compile(r"\.[a-z0-9]{2,5}$", re.I)


def _locale(word: str) -> bool:
    w = word.lower()
    if w in _LOCALE_WORDS or _LOCALE_ONLY.match(w):
        return True
    a, sep, b = w.replace("_", "-").partition("-")
    return bool(sep) and a in _LOCALE_WORDS and b in _LOCALE_WORDS      # usa_en


def _bare(host: str) -> str:
    """A host with a locale label in front taken off: us.acme.com is acme.com."""
    labels = host.split(".")
    floor = len(registered(host).split("."))
    while len(labels) > floor and _locale(labels[0]):
        labels.pop(0)
    return ".".join(labels)


def _segments(url: str) -> list[str]:
    """An address's path, lower case, with any locale in front of it taken
    off: /us/en/surveillance/x is surveillance, x."""
    try:
        path = urllib.parse.urlsplit(url if "//" in url else "https://" + url).path
    except ValueError:
        return []
    segs = [s for s in path.lower().split("/") if s]
    while segs and _locale(segs[0]):
        segs.pop(0)
    return segs


class Ground(typing.NamedTuple):
    """The part of the web a website on file names: a host and, when the
    website is a page inside a larger site, the path it lives under ("" is
    the whole host)."""
    host: str
    base: str


def ground(website: str) -> "Ground | None":
    """What a website on file claims, and no more than it claims.

      www.faac.com/milo/            faac.com, under /milo only
      security.gallagher.com        that host, and not gallagher.com above it
      www.sage.com/en-us/           all of sage.com: a locale is not a part
      lexisnexis.com/en-us/x.page   all of lexisnexis.com: a file in the root
    """
    host = _host(website or "")
    if not host:
        return None
    segs = _segments(website)
    if segs and _FILE_NAME.search(segs[-1]):
        segs.pop()
    if segs and segs[-1] in _FRONT_DOOR:
        segs.pop()
    return Ground(_bare(host), "/" + "/".join(segs) if segs else "")


def _within(page: str, g: Ground) -> bool:
    """Is this address in that part of the web: on the host or under it, and
    under the path when there is one."""
    h = _bare(_host(page))
    if not h or not (h == g.host or h.endswith("." + g.host)):
        return False
    if not g.base:
        return True
    rel = "/" + "/".join(_segments(page))
    return h == g.host and (rel == g.base or rel.startswith(g.base + "/"))


def theirs(url: str, website: str) -> bool:
    """Is this address inside what the website on file names - the host (and
    the sub-domains under it) and, for a website that is a page inside a
    larger site, only the path it lives under? A page on the parent's host
    outside it is the PARENT's, whatever the registered domain says."""
    g = ground(website)
    return g is not None and own_site(url, website) and _within(url, g)


def site_index(companies: list) -> dict:
    """Every website on file by host: {host: [(Ground, company id), ...]}.

    FROM EVERY RECORD, wired or not and in scope or not. A record that
    already reads its own board still owns its site, and the product line on
    file inside that site must not be handed the board it already holds.
    """
    out: dict = {}
    for c in companies:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        g = ground(str(c.get("website") or "").strip())
        if g:
            out.setdefault(g.host, []).append((g, c["id"]))
    return out


def claimants(url: str, mine: Ground, cid, on_file: dict) -> tuple[list, list]:
    """(better, equal): the ids of the OTHER records on file (site_index)
    whose website names this address as closely as `mine` does, or more
    closely. A page inside the part of a site that is another record's
    website is that record's (better); a website two records share reaches
    one page for both, and the page cannot say whose it is (equal).

    The sweep's Whose and discovery's --write both ask this, so the two
    finders cannot disagree about whose page a page is."""
    rank = (mine.host.count("."), mine.base.count("/"))
    better, equal = [], []
    labels = _bare(_host(url)).split(".")
    for i in range(max(1, len(labels) - 1)):
        for g, other in (on_file or {}).get(".".join(labels[i:]), ()):
            if other == cid or not _within(url, g):
                continue
            theirs_rank = (g.host.count("."), g.base.count("/"))
            if theirs_rank > rank:
                better.append(other)
            elif theirs_rank == rank:
                equal.append(other)
    return sorted(set(better)), sorted(set(equal))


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
ARTICLE_PATH = re.compile(r"/(?:blog|news|press|resources?|insights?|articles?|stories|posts?|"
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

      own       addresses inside what the company's website names (`theirs`:
                its host and sub-domains, and only its path when the website is
                a page inside a larger site) that read as careers, best first
                (a label in the nav beats a label in the body beats an address
                alone; shorter paths first)
      platform  careers-looking links to a job platform's host: where a board
                may be named, never this company's page
      leaves    [(address, registered domain)] careers-looking links to
                anywhere else - another registered domain, or the parent's
                part of the company's own: written down, never followed

    `links` is anchors()' rows, or (address, words) pairs. `is_platform(url)`
    says whether an address is on a job platform the caller knows."""
    mine: dict[str, tuple] = {}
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
        if ARTICLE_PATH.search(path) and not label:
            continue                    # a post called /blog/jobs-report
        if theirs(url, website):
            rank = (0 if label and zone == "nav" else 1 if label else 2, len(path), n)
            key = (parts.hostname or "").lower() + path.rstrip("/")
            if key not in mine or rank < mine[key][0]:
                mine[key] = (rank, url)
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
    return {"own": [u for _r, u in sorted(mine.values())], "platform": platform,
            "leaves": leaves}


def leaves_words(domains) -> str:
    """The sentence a finder files for a careers link that leaves the site.
    It does not begin "no board found": coverage.state files that as ABSENT,
    a finished state that leaves the company out of "those with a board to
    find", and a link nobody followed says the opposite of boardless."""
    names = list(dict.fromkeys(d for d in domains if d))[:3]
    return ("careers link goes to " + ", ".join(names) + ": another site (a parent's or a "
            "sister company's?), for the owner to say whose; nothing there is read as "
            "this company's")


def landed_words(host: str) -> str:
    """The sentence a finder files when the WEBSITE ON FILE lands on somebody
    else's site (an acquired company's old address answering from its
    buyer's). Not "no board found", for the reason leaves_words gives."""
    return (f"website on file lands on {host}: another site (the buyer's, or a new name "
            f"for this one?), for the owner to say which; the address is the thing to "
            f"correct, and nothing there is read as this company's")


# ---- does the page itself say it is a careers page --------------------------
#
# The link that led to a page, and the address, are somebody's label for it.
# Almost every careers word is the employer talking (careers, employment,
# join us, open positions, openings), and a page at /careers is one. THE ONE
# AMBIGUOUS WORD IS "jobs": a print queue, a work-order system and a job
# board all have a /jobs. So where the only careers word in a page's address
# is the bare "job"/"jobs" (path_is_only_jobs), the page must say careers
# ITSELF (page_vouches -> page_says_careers), and nowhere else is it asked.
#
# THE FIRST FORM OF THIS GATE ("three DIFFERENT terms of careers vocabulary,
# anywhere on the page", asked of every page) did neither job (reviewed
# 2026-11-29): "job" and "jobs" counted twice, "apply" and "benefits" are
# product words, and the site's own navigation counted, so a field-service
# product's /jobs page passed on "jobs", "job" and "apply"; and a plain
# "Careers. There are no open positions at this time." carried two terms and
# was turned away, though discovery had always filed it.
#
# THE SECOND FORM ("one careers phrase in the title, a heading or the start
# of the page") failed both ways too (second review, 2026-11-29). A page
# titled "Jobs at Acme Gov" over twelve "Account Executive ... Apply now"
# rows carried none of its phrases and was turned away: the plainest careers
# page there is. And a product's /jobs page saying "technicians can grow a
# career with us" passed on the bare word.
#
# SO THE GATE READS STRUCTURE, and any ONE of these is a careers page:
#
#   a careers HEADING   the title or the h1 (the page's name), or an h2-h3 of
#                       the page's own content (not its navigation, header
#                       or footer): "Careers", "Jobs at Acme", "Open
#                       positions", "Join our team". Never the bare "Jobs" a
#                       print queue is titled.
#   a LIST OF ROLES     three or more links in the page's own content whose
#                       words read like a job title and whose address is
#                       under the page's own path or on a job platform.
#   an EMPLOYER'S PHRASE in the page's own words: "we're hiring", "join our
#                       team", "open positions", "no openings", "equal
#                       opportunity employer". One is enough: a terse "Jobs.
#                       We have no open positions right now." is a careers
#                       page, and discovery has always filed it.
#   TWO DIFFERENT TERMS of the weaker careers vocabulary in the page's own
#                       words ("careers", "apply now", "send your resume",
#                       "full-time", a link to a job platform): each is a product's word
#                       alone, two different ones together are an employer.
#
# The bare "job"/"jobs", "apply", "benefits" and the singular "career" count
# for nothing anywhere: they are what this rule exists to see past. It is a
# veto for the page that shows none of it, and the finder that turns a page
# away says so in a note for a person: never "no board found".

_STRONG = re.compile(
    r"\b(?:join (?:us|our team|the team)|work (?:with|for) us|"
    r"we(?:'|’)?re hiring|we are hiring|now hiring|"
    r"(?:open|current|available|job|no) (?:positions?|openings?|roles?|vacanc(?:y|ies))|"
    r"employment opportunities|equal opportunity employer|internships?)\b", re.I)
# What a heading says that a sentence may not: "Careers" as a title is the
# page's name; in a sentence it is a product talking about its customers'.
_HEAD_SAYS = re.compile(
    r"\b(?:careers|career (?:opportunities|openings|cent(?:er|re)|page|site)|"
    r"jobs? (?:at|@|with|openings?|opportunities|board|listings?) ?|"
    r"current openings|vacancies|employment)\b", re.I)
# The weaker vocabulary: (name, pattern), each name counted once.
_TERMS = (
    ("careers", re.compile(r"\bcareers\b|\bcareer (?:opportunities|openings|page|site)\b", re.I)),
    ("apply", re.compile(r"\bapply (?:now|today|here|online|below)\b|\bto apply\b|"
                         r"\bapply for th(?:is|e) (?:job|position|role)\b", re.I)),
    # ("resume" bare is a verb, and "resume tips" a product: only the ask)
    ("resume", re.compile(r"\b(?:send|submit|attach|upload|email) (?:us )?(?:your |a )?"
                          r"(?:r[eé]sum[eé]|cv|cover letter)\b", re.I)),
    ("hours", re.compile(r"\b(?:full|part)[- ]time\b", re.I)),
    ("hiring", re.compile(r"\bhiring\b|\brecruit(?:ing|er|ment)\b", re.I)),
    ("applicant", re.compile(r"\b(?:applicants?|candidates?)\b", re.I)),
    ("posting", re.compile(r"\bjob (?:descriptions?|postings?|listings?|titles?)\b", re.I)),
)
# A link's words that read like a job title: the noun a role is named by.
_ROLE = re.compile(
    r"\b(?:executive|engineer|developer|manager|director|specialist|analyst|coordinator|"
    r"consultant|representative|administrator|architect|technician|recruiter|accountant|"
    r"intern|designer|associate|scientist|strategist|officer|counsel|writer|lead|"
    r"vice president|vp|head of [a-z]+)\b", re.I)
ROLE_LINKS = 3                  # this many role-like links are a list of roles
# (the page's name, and the headings inside it: each opener is read once and
# its closer looked for in the next 300 characters, never to the page's end)
_HEADING_OWN = re.compile(r"<(title|h1)\b[^<>]{0,500}>(.{0,300}?)</\1\s*>", re.I | re.S)
_HEADING_IN = re.compile(r"<(h[23])\b[^<>]{0,500}>(.{0,300}?)</\1\s*>", re.I | re.S)
_CHROME = ("script", "style", "noscript", "nav", "header", "footer")
_OWN_WORDS = 3000               # how far into a page's own words the terms are read


def _own_content(page: str) -> str:
    """The page's markup with its scripts and styles and its navigation,
    header and footer cut: the page itself, not the site around it."""
    page = (page or "")[:1_500_000]
    for tag in _CHROME:
        page = _without(page, tag)
    return page


def main_text(page: str) -> str:
    """A page's visible words with its scripts and styles and its navigation,
    header and footer cut: what the page itself says, not the site around it."""
    return re.sub(r"\s+", " ", html_lib.unescape(
        re.sub(r"<[^<>]*>", " ", _own_content(page)))).strip()


def path_is_only_jobs(path: str) -> bool:
    """Is "job"/"jobs" the ONLY careers word in this path (/jobs,
    /company/jobs.htm)? /careers/jobs and /jobs/careers are not: they say
    careers."""
    hits = [_EXT.sub("", seg) for seg in (path or "").split("/")
            if seg and _SEGMENT.fullmatch(_EXT.sub("", seg))]
    return bool(hits) and all(re.fullmatch(r"jobs?(?:-\d{1,2})?", h, re.I) for h in hits)


def page_vouches(url: str, page: str, is_platform=None) -> bool:
    """May a page at this address be taken for a careers page? Yes, unless
    the address says only "jobs" - then the page must say careers itself."""
    return ((not path_is_only_jobs(urllib.parse.urlsplit(url).path))
            or page_says_careers(page, url, is_platform))


def _headings(page: str, own: str) -> str:
    """The title and the h1 (the page's own name, wherever it sits) and the
    h2-h3 of its own content - a footer's "Careers" column heading is the
    site's, not the page's."""
    heads = [m.group(2) for m in _HEADING_OWN.finditer(page[:200_000])]
    heads += [m.group(2) for m in _HEADING_IN.finditer(own[:200_000])]
    return html_lib.unescape(" | ".join(re.sub(r"<[^<>]*>", " ", h) for h in heads))


def role_links(own: str, url: str = "", is_platform=None) -> int:
    """How many links in a page's own content read like a job title and go
    where a posting would: under the page's own path, or to a job platform.
    `own` is the page with its chrome cut; with no address to hold a link to,
    only the words are asked."""
    try:
        here = urllib.parse.urlsplit(url or "")
    except ValueError:
        here = urllib.parse.urlsplit("")
    under = (here.path or "/").rstrip("/") + "/"
    seen = set()
    for link, words, _zone in anchors(own, url or "https://page.invalid/"):
        if not (6 <= len(words) <= 120) or not _ROLE.search(words):
            continue
        if url:
            try:
                to = urllib.parse.urlsplit(link)
            except ValueError:
                continue
            mine = (to.hostname == here.hostname and (to.path or "/").startswith(under)
                    and (to.path or "/").rstrip("/") + "/" != under)
            if not mine and not (is_platform is not None and is_platform(link)):
                continue
        seen.add(words.lower())
        if len(seen) >= ROLE_LINKS:
            break
    return len(seen)


def careers_terms(page: str, url: str = "", is_platform=None) -> list[str]:
    """The different careers terms in a page's OWN words (its chrome cut; the
    first _OWN_WORDS characters), each named once, plus "platform" where its
    own content links a job platform. Never "job", "apply" or "career" bare."""
    own = _own_content(page)
    text = re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^<>]*>", " ", own)))[:_OWN_WORDS]
    out = [name for name, pat in _TERMS if pat.search(text)]
    if is_platform is not None and any(is_platform(link) for link, _w, _z in
                                       anchors(own, url or "https://page.invalid/")):
        out.append("platform")
    return out


def page_says_careers(page: str, url: str = "", is_platform=None) -> bool:
    """Does the page itself show it is a careers page: a careers heading, a
    list of roles, an employer's phrase in its own words, or two different
    careers terms there? `page` is its html (or its text); `url` its address
    and `is_platform(address)` the caller's list of job platforms, when it
    has them."""
    page = (page or "")[:1_500_000]
    own = _own_content(page)
    heads = _headings(page, own)
    if _HEAD_SAYS.search(heads) or _STRONG.search(heads):
        return True
    if role_links(own, url, is_platform) >= ROLE_LINKS:
        return True
    text = re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^<>]*>", " ", own)))[:_OWN_WORDS]
    if _STRONG.search(text):
        return True
    return len(careers_terms(page, url, is_platform)) >= 2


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
        if not theirs(url, website):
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

# (robots.sitemaps hands back the Sitemap lines of a robots.txt already read.)
# NO TWO \s* IN A ROW: `<loc>\s*(?:<!\[CDATA\[)?\s*` backtracked across a run of
# N spaces N times (a sitemap of `<loc>` and 40,000 spaces took 6.6 s, and a
# body at the 600,000-byte cap about 26 minutes, holding the GIL: reviewed
# 2026-11-29).
_LOC = re.compile(r"<loc>\s*(?:<!\[CDATA\[\s*)?(https?://[^<\]\s]{1,2000})", re.I)


def sitemap_candidates(xml: str, website: str) -> tuple[list[str], list[str]]:
    """(careers addresses a sitemap lists, sitemaps it names instead).

    Only addresses inside what the company's website names (`theirs`), and
    only paths that END in a careers word (path_ends_careers): a sitemap of
    40,000 product pages gives none, and neither does a sitemap of postings
    (/careers/account-executive-state-and-local says careers in its first
    segment and is one role, gone when it closes: reviewed 2026-11-29).
    Best first, the shortest path. The second list is a sitemap index's
    children on the same host family, the ones a page (not a post or a
    product) would be in first."""
    xml = (xml or "")[:3_000_000]
    locs = [html_lib.unescape(m.group(1)) for m in _LOC.finditer(xml)]
    index = "<sitemapindex" in xml[:4000].lower()
    uniq = list(dict.fromkeys(locs))
    if index:
        kids = sorted((u for u in uniq if own_site(u, website)),
                      key=lambda u: (0 if re.search(r"page", u, re.I) else
                                     2 if re.search(r"post|product|tag|categor|author", u, re.I)
                                     else 1))
        return [], kids
    found = []
    for u in uniq:
        path = urllib.parse.urlsplit(u).path
        if (theirs(u, website) and path_ends_careers(path) and not _NOT_A_PAGE.search(path)
                and not ARTICLE_PATH.search(path)):
            found.append(u)
    found.sort(key=lambda u: len(urllib.parse.urlsplit(u).path))
    return found[:MAX_CANDIDATES], []
