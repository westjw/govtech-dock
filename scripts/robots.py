#!/usr/bin/env python3
"""Whether a site's robots.txt lets this crawler read a page.

THE OWNER'S RULING, 2026-10-09: the crawler honours robots.txt. It read
LinkedIn job pages for two companies every night, and the careers pages of
seven more whose robots.txt asks crawlers to stay out - Bruker Detection's and
BigBear.ai's iCIMS portals among them, the second one marked internal: 303
postings in all. A person may still capture a role by hand; that is a reader,
not a crawler.

WHAT IT COVERS. Every request the crawler sends to somebody else's site
(owner, 2026-12-25: "comply with cloudflare"): careers pages, job-board pages,
rendered pages, newsrooms, company sites read for a write-up or a submission,
the job boards' JSON feeds and POSTs (Greenhouse, Lever, SmartRecruiters,
Workday and the rest), and every hop of a redirect on the way to any of them
(ats.follow; ats._get and ats._post_json ask it themselves). Until 2026-12-25
the JSON feeds were not asked, as interfaces published for programs, and
Cloudflare's verified-bot review found api.smartrecruiters.com read that way
under a robots.txt that disallows every crawler.

THE RULES ARE RFC 9309's, and this module reads them itself. The standard
library's urllib.robotparser predates the RFC and gets it wrong in ways that
read pages a site has closed: it takes the FIRST matching rule where the RFC
takes the longest ("Allow: /" then "Disallow: /jobs/" read /jobs/), it ignores
the * and $ wildcards the RFC says a crawler MUST support, it ends a group at
a blank line, and a byte-order mark costs it the whole first group. Found by
the blind review of the first version, 2026-10-09.

WHAT EACH ANSWER MEANS:
  - 200: the file's rules, for our product token or else `*`;
  - 401, 404, 410 and every other 4xx but 403 and 429 (RFC 9309's
    "unavailable"): no rules, so reading is allowed. THE OWNER'S RULING ON
    ASHBY, 2026-12-25 ("yes keep ashby"): api.ashbyhq.com/robots.txt answers
    401 "Unauthorized", RFC 9309 2.3.1.3 lets a crawler read a site whose
    robots.txt is unavailable, and Ashby's ~515 postings keep reading. A
    robots.txt 401 is no rules, never a refusal (from earlier on 2026-12-25
    until the ruling it was read as one);
  - 403, or a CHALLENGE at any status (a cf-mitigated header, SiteGround's
    SG-Captcha header or its 202 sgcaptcha: challenge() below): THE SITE
    REFUSED US (2026-12-25, the owner: "comply with cloudflare"). Kind
    'refused': the host is kept out (this answer held for the hour, as a
    5xx's is), ats.ask_robots raises it as a refusal (.refusal), and it is
    noted refused for the whole run (ats.note_refused), so nothing more is
    sent there - from this step or any later one, by any door. Stricter
    than RFC 9309, which lets a crawler read a site whose robots.txt
    answers a 4xx; Cloudflare's verified-bot review asks that a refusal be
    honoured, and a robots.txt the site forbids us is the site saying no;
  - 429: HELD, THEN REFUSED IF IT COMES AGAIN (the same ruling). The first
    is held at the host's gate (ats._held: its Retry-After, at most
    ats.HOLD_MAX, or ats.RATE_LIMIT_PAUSE where it names none) and the host
    is kept out for that wait (kind 'held', the answer kept for as long as
    the hold), never refused for it; once the wait is over robots.txt is
    asked once more - the gate's one probe - and a 429 again then, or a 429
    asking for longer than HOLD_MAX, is the site refusing us, kind
    'refused' as a 403 is (ats._hold notes it). Until 2026-12-25 a
    robots.txt 429 read as "no rules" on every host but Workday's (repair
    R1, 2026-11-28, which kept 48 Paylocity boards on one host read on a
    single 429);
  - 5xx (and any other answer, a 202 that is no challenge among them):
    keep out, and ask again within the hour;
  - a redirect: followed, as RFC 9309 2.3.1.2 allows (it asks a crawler
    to follow at least five), up to MAX_REDIRECTS, each hop paced at its
    own host's gate and never to a host refused this run; past that, to
    an address that is not http(s), or to one ats.plain_address refuses
    (an '@' or a backslash in its host part, a control character, a path
    that climbs, a host or port the request library would read another
    way), it is no answer, and nothing is sent to that address;
  - no answer at all: keep out for THIS request only. It is a network
    failure, not a refusal, and is reported as one ("network error: ..."), so
    the board crawl's one transient retry applies and a site that was down
    for a moment is not filed as a site that said no.
"""
from __future__ import annotations

import contextlib
import functools
import re
import threading
import time
import urllib.parse
from typing import NamedTuple

# The product token in ats.UA. Kept in step by selftest, not imported, so this
# module loads before (and without) the fetcher it serves.
TOKEN = "govtech-dock"
import brand  # noqa: E402  the domain lives in data/brand.json
UA = {"User-Agent": "Mozilla/5.0 (compatible; govtech-dock/1.0; "
                    f"+{brand.SITE}/crawler)"}
TIMEOUT = 15
MAX_BYTES = 500 * 1024        # RFC 9309 2.5: parse at least the first 500 KiB

# HOW LONG AN ANSWER HOLDS. A nightly crawl is under an hour; the admin server
# runs for days, and a cache with no expiry turned one timeout into a site
# refused until somebody restarted it.
TTL_RULES = 24 * 3600         # 200 or 4xx: the file as read
TTL_SERVER = 3600             # 5xx: keep out, and ask again within the hour
TTL_NETWORK = 0               # no answer: never cached; the next read asks
# (a 429: kept for as long as the hold its gate keeps - _held_for - and then
# asked once more)

_CACHE: dict[str, tuple[float, "_Answer"]] = {}
_TABLE = threading.Lock()                       # guards the dicts only
_HOST_LOCKS: dict[str, threading.Lock] = {}     # one robots.txt request per host


class Refused(Exception):
    """robots.txt asks crawlers not to read this page, or would not say."""

    def __init__(self, why: str, kind: str = "disallowed",
                 error: BaseException | None = None):
        super().__init__(why)
        self.kind, self.error = kind, error


class Verdict(NamedTuple):
    ok: bool
    why: str = ""                 # "" when ok
    kind: str = "allowed"         # allowed | disallowed | server | network | refused | held
    error: BaseException | None = None


ALLOWED = Verdict(True)


class _Answer(NamedTuple):
    rules: list | None            # [(allow, pattern)] for us; None = keep out
    kind: str = "allowed"         # how a None came about: server | network | refused | held
    detail: str = ""              # "HTTP 503" or the exception's name
    error: BaseException | None = None
    ttl: float = TTL_RULES
    # the host whose robots.txt answered a refusal or a 429, where robots.txt's
    # own redirects led to another (verdict names it; "" for the host asked)
    at: str = ""


# ---- the file ---------------------------------------------------------------

_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
                        "0123456789-._~")
_HEX = re.compile(rb"[0-9A-Fa-f]{2}")


def _norm(s: str) -> str:
    """One spelling for comparison (RFC 9309 2.2.2): non-ASCII and controls
    percent-encoded as UTF-8, escapes of unreserved characters decoded, every
    other escape in upper case."""
    b, out, i = s.encode("utf-8", "surrogatepass"), [], 0
    while i < len(b):
        c = b[i]
        if c == 0x25 and _HEX.fullmatch(b[i + 1:i + 3]):
            v = int(b[i + 1:i + 3], 16)
            out.append(chr(v) if chr(v) in _UNRESERVED else f"%{v:02X}")
            i += 3
            continue
        out.append(chr(c) if 0x21 <= c <= 0x7E else f"%{c:02X}")
        i += 1
    return "".join(out)


_LINE = re.compile(r"^\s*([A-Za-z-]+)\s*:\s*(.*?)\s*$")


def parse(text: str) -> list[tuple[list[str], list[tuple[bool, str]]]]:
    """The groups in a robots.txt: [(product tokens, [(allow, pattern)])].

    A group is one or more user-agent lines and the rules after them. A blank
    line does not end it (the RFC's grammar allows them inside one); the next
    user-agent line after a rule does. Lines this does not know (sitemap,
    crawl-delay) neither start nor end a group. Rules before any user-agent
    line belong to nobody.
    """
    groups, cur, in_rules = [], None, False
    for raw in (text or "").lstrip("\ufeff").splitlines():
        m = _LINE.match(raw.split("#", 1)[0])
        if not m:
            continue
        key, val = m.group(1).lower(), m.group(2)
        if key == "user-agent":
            if cur is None or in_rules:
                cur, in_rules = ([], []), False
                groups.append(cur)
            cur[0].append(_agent(val))
        elif key in ("allow", "disallow") and cur is not None:
            in_rules = True
            if val:                                     # an empty rule matches nothing
                cur[1].append((key == "allow", _norm(val)))
    return groups


def _agent(val: str) -> str:
    """The product token a user-agent line names: `*`, or its leading run of
    letters, underscores and hyphens ("govtech-dock/1.0" names govtech-dock),
    compared without case (RFC 9309 2.2.1)."""
    v = val.strip()
    if v.startswith("*"):
        return "*"
    m = re.match(r"[A-Za-z_-]+", v)
    return m.group(0).lower() if m else ""


def rules_for(groups, token: str = TOKEN) -> list[tuple[bool, str]]:
    """Every rule of every group naming us, combined; else every `*` group's."""
    token = token.lower()
    mine = [r for agents, rules in groups if token in agents for r in rules]
    if any(token in agents for agents, _ in groups):
        return mine
    return [r for agents, rules in groups if "*" in agents for r in rules]


@functools.lru_cache(maxsize=4096)
def _pattern(pat: str) -> re.Pattern:
    anchored = pat.endswith("$")
    body = pat[:-1] if anchored else pat
    return re.compile(".*".join(re.escape(p) for p in body.split("*"))
                      + (r"\Z" if anchored else ""), re.S)


def decide(rules: list[tuple[bool, str]], url: str) -> bool:
    """RFC 9309 2.2.2: the longest matching pattern decides, an Allow wins a
    tie, and with nothing matching the page may be read.

    THE PATH A SERVER SERVES IS ASKED TOO (eighth blind review, 2026-11-22).
    The request library resolves '/jobs/../private/x' to '/private/x' before
    it sends it, and a browser - or a server that reads a backslash as a
    slash - reads '/jobs\\..\\private/x' the same way: asked as written, no
    rule matched them. An http(s) page is read only when the path as written
    and the path as served (`served`) are all allowed: served as a Java
    server serves it, every ';...' path parameter cut off (blind review 9,
    2026-11-23: '/careers;jsessionid=1/private/x' is /careers/private/x),
    and as a server that knows no path parameter serves it.

    AND WITH ITS EMPTY SEGMENTS MERGED (blind review 10, 2026-11-23): nginx
    (merge_slashes, on unless turned off), Tomcat and Apache serve
    '/careers//private/x', '//careers/private/x' and '/careers/;x//private/x'
    as /careers/private/x, and each was asked only with the empty segment in
    it, which no rule matched. Each reading above is asked again with every
    run of slashes read as one, so a page is read only when it is allowed
    however a server merges or keeps them."""
    p = urllib.parse.urlsplit(url)
    query = f"?{p.query}" if p.query else ""
    paths = [p.path or "/"]
    if p.scheme in ("http", "https"):
        paths += [served(paths[0]), served(paths[0], params=False)]
        paths += [_SLASHES.sub("/", q) for q in paths]
    for path in dict.fromkeys(paths):
        asked, best = _norm(path + query), None
        for allow, pat in rules:
            if _pattern(pat).match(asked):
                key = (len(pat), allow)                 # longer, then Allow
                if best is None or key > best:
                    best = key
        if best is not None and not best[1]:
            return False
    return True


_SLASH = re.compile(r"\\|%2f|%5c", re.I)
_SLASHES = re.compile(r"/{2,}")
_DOT = re.compile(r"%2e", re.I)


def _segments(path: str) -> list[str]:
    """A path's segments as a server may read them: a backslash, and an
    escaped slash or backslash, as a slash; each '%2e' as the dot it encodes
    (the request library decodes it)."""
    return _DOT.sub(".", _SLASH.sub("/", path or "")).split("/")


# A dot segment with a path parameter after it: Tomcat, Jetty and Spring cut
# ';...' off a segment before they resolve it, and serve '/en/..;/careers/' as
# /careers/ (blind review of the eighth review's fixes, 2026-11-22: only the
# SuccessFactors and Jobvite readers' own segment rules knew it). They cut it
# off EVERY segment, which `served` does; this is climbs' rule.
_DOT_SEGMENT = re.compile(r"\.{1,2}(?:;.*)?", re.S)


def _dot(segment: str) -> str:
    """'.' or '..' where a server reads this segment as one, else ""."""
    return segment.split(";", 1)[0] if _DOT_SEGMENT.fullmatch(segment) else ""


def climbs(path: str) -> bool:
    """Has this path a '.' or '..' segment in any reading a server may give it
    (_segments) - '..;' and '.;x' too, as a Java server reads them? Such a
    path is served from another path than the one written, so
    ats.plain_address refuses it before anything is asked."""
    return any(_dot(s) for s in _segments(path))


def served(path: str, params: bool = True) -> str:
    """The path a server serves for `path`: read as _segments reads it, with
    every '.' and '..' segment resolved (RFC 3986 5.2.4) - '/private/x' for
    '/jobs/../private/x', '/jobs/%2e%2e/private/x' and '/jobs\\..\\private/x'.

    A PATH PARAMETER IS CUT OFF EVERY SEGMENT FIRST (blind review 9,
    2026-11-23). Tomcat, Jetty and Spring cut ';...' off each segment, to the
    next '/', before they decode or resolve anything (and after a browser, or
    ats.follow, has read a backslash as a slash): '/careers;jsessionid=1/
    private/x' is served as /careers/private/x, and '/jobs/x;v=1' as /jobs/x.
    A segment that is nothing but a parameter goes with it, as Tomcat merges
    the two slashes it leaves: '/a/;x/b' is /a/b. Only a dot segment's
    ('..;', '.;x') was cut before, so a parameter mid-path was asked of
    robots.txt only as written. `params=False` is that earlier reading, the
    path of a server that knows no path parameter: decide asks it too, so no
    path asked before goes unasked. A path with none of these is itself."""
    p = path or ""
    if params and ";" in p:
        parts = p.replace("\\", "/").split("/")
        p = "/".join(s.split(";", 1)[0] for i, s in enumerate(parts)
                     if not (0 < i < len(parts) - 1 and s.startswith(";")))
    if not (_SLASH.search(p) or climbs(p)):
        return p
    segs, out = _segments(p), []
    for i, s in enumerate(segs[1:], 1):
        last = i == len(segs) - 1
        if _dot(s) == "..":
            if out:
                out.pop()
            if last:
                out.append("")
        elif _dot(s) == ".":
            if last:
                out.append("")
        else:
            out.append(s)
    return "/" + "/".join(out)


# ---- a challenge ------------------------------------------------------------

# A CHALLENGE IS A REFUSAL, NEVER CONTENT (2026-12-25, the owner: "comply with
# cloudflare"). One rule for robots.txt here and for every answer ats reads
# (ats._answer_refuses): a cf-mitigated header at ANY status (Cloudflare sets
# it on a challenge it serves, a 200 included: ats.rippling.com, 2026-12-18),
# SiteGround's own SG-Captcha header at any status (since 2026-12-26, review
# round 10) and its 202 whose Location, headers or body name its sgcaptcha,
# or a body that is one of the known challenge pages. Narrow on purpose: a
# careers page that merely loads Cloudflare's scripts, or is titled "Just a
# moment", is not one. (A browser's route tests a page's title as well -
# render_fetch.title_challenge_in, since review round 10 - for there a
# challenge's own script would run.)
_CHALLENGE_PAGE = re.compile(r"window\._cf_chl_opt\b|/\.well-known/sgcaptcha\b|\bsgcaptcha\b|"
                             r"\bcf-browser-verification\b|"
                             r"<title>\s*Attention Required! \| Cloudflare\s*</title>|"
                             # OTHER VENDORS' CHALLENGE PAGES (2026-12-26, "comply with cloudflare"):
                             # each vendor's own marker of the page it serves in place of the site -
                             # Imperva/Incapsula's challenge frame (not the script it adds to ordinary
                             # pages) and incident ID, PerimeterX's px-captcha, DataDome's captcha
                             # frame, Sucuri's cloudproxy script, DDoS-Guard's title, and "Pardon Our
                             # Interruption", the title of Imperva's bot page (Distil Networks' before
                             # Imperva bought it, not DDoS-Guard's) - never a script tag an ordinary
                             # protected page also carries
                             r"_Incapsula_Resource\?CWUDNSAI=|Incapsula incident ID|\bpx-captcha\b|"
                             r"geo\.captcha-delivery\.com|\bsucuri_cloudproxy_js\b|"
                             r"<title>\s*(?:DDoS-Guard|Pardon Our Interruption)\s*</title>", re.I)
MAX_REDIRECTS = 10
# SITEGROUND'S OWN HEADER (2026-12-26, "comply with cloudflare"; review round
# 10). Its challenge is recorded (data/exhibitors_NAMD_2025.json) as HTTP 202,
# a header 'SG-Captcha: challenge' and a 210-byte meta refresh to
# /.well-known/sgcaptcha/, on every request - pages, wp-json, the sitemap,
# PDFs and images. "sgcaptcha" was looked for only in header VALUES and the
# body, and a browser reads a picture's, a font's or a script's answer by its
# status and headers alone: that answer refused nothing there. A header whose
# name is sg-captcha or sgcaptcha (any case), whatever its value and at any
# status, is that challenge.
_SG_CAPTCHA_HEADER = re.compile(r"sg-?captcha")


def challenge(status, headers, body: str = "") -> str | None:
    """What makes this answer a challenge - "cf-mitigated: challenge",
    "x-amzn-waf-action: challenge", "SiteGround's sgcaptcha", "a known
    challenge page" - or None."""
    h = {str(k).lower(): str(v) for k, v in (dict(headers or {})).items()}
    said = h.get("cf-mitigated", "").strip()
    if said:
        return f"cf-mitigated: {said[:40]}"
    # AWS WAF's challenge or CAPTCHA (a 202 or 405 with this header): its own word (2026-12-26)
    waf = h.get("x-amzn-waf-action", "").strip().lower()
    if waf in ("challenge", "captcha"):
        return f"x-amzn-waf-action: {waf}"
    if any(_SG_CAPTCHA_HEADER.fullmatch(k) for k in h):
        return "SiteGround's sgcaptcha"
    if status == 202 and ("sgcaptcha" in " ".join(h.values()).lower()
                          or "sgcaptcha" in (body or "")[:65536].lower()):
        return "SiteGround's sgcaptcha"
    if body and _CHALLENGE_PAGE.search(body[:65536]):
        return "a known challenge page"
    return None


def _note(url: str, why: str) -> None:
    """The host refused us: noted for the run (ats.note_refused, as ats
    notes what a response shows). Nothing where ats cannot be loaded."""
    try:
        import ats
    except ImportError:                                 # pragma: no cover
        return
    ats._note_seen(url, why)


def _refused_earlier(url: str) -> str | None:
    """Why ats holds `url`'s host refused this run, or None."""
    try:
        import ats
    except ImportError:                                 # pragma: no cover
        return None
    return ats.refused_host(url)


# ---- asking -----------------------------------------------------------------

# THE SITEMAPS A robots.txt LISTS, kept when the file is read (2026-11-29).
# The finders ask where a site's careers page is, and a site that lists a
# sitemap has said where its pages are. Kept here because this is the one
# place the file is read: a finder fetching robots.txt again to read one
# line would be a second request for a file already in hand.
_SITEMAPS: dict[str, list[str]] = {}
# ONE LINE AT A TIME, AND NO \s ACROSS A NEWLINE. The first form of this was
# `^\s*sitemap\s*:...` with re.M, and \s spans lines: a robots.txt of N blank
# lines cost N*N/2 steps (20,000 blank lines took 2.2 s, 40,000 took 8.8 s,
# and a file at the 512,000-byte cap about 20 minutes), run under _TABLE,
# the lock every worker takes, holding the GIL: one hostile site's file
# stopped every worker (reviewed 2026-11-29; the 2026-10-19 stall again).
_SITEMAP_LINE = re.compile(r"[ \t]*sitemap[ \t]*:[ \t]*(https?://\S+)[ \t]*$", re.I)
MAX_SITEMAPS = 10


def _sitemap_lines(text: str) -> list[str]:
    """The Sitemap addresses a robots.txt lists (RFC 9309 leaves the line to
    the sitemaps protocol: it belongs to no user-agent group), the first ten."""
    out: list[str] = []
    for line in (text or "").splitlines():
        m = _SITEMAP_LINE.match(line)
        if m and m.group(1) not in out:
            out.append(m.group(1))
            if len(out) >= MAX_SITEMAPS:
                break
    return out


def sitemaps(url: str) -> list[str]:
    """The sitemap addresses the robots.txt of `url`'s host listed when it
    was last read - none when it listed none or has not been read. IT ASKS
    NOTHING: a host's robots.txt is read before the first page on it is, so
    by the time a finder wonders where the careers page is, the answer is
    here or there is none. (Reading a sitemap is a request like any other,
    and asks robots.txt like any other.)"""
    p = urllib.parse.urlsplit(url or "")
    with _TABLE:
        return list(_SITEMAPS.get(f"{p.scheme}://{p.netloc.lower()}", ()))


def _held_for(url: str, headers) -> float:
    """How long a robots.txt 429 keeps its host out: what is left of the hold
    its gate keeps (ats.hold_remaining - _ask set it), or, for an answer no
    gate saw (a stand-in fetcher's), the wait it asked for, as ats._hold
    would hold it: its Retry-After, RATE_LIMIT_PAUSE where it names none, at
    most HOLD_MAX. Never 0 for an answer that asked a wait: a 429 is not
    asked again at once."""
    try:
        import ats
    except ImportError:                                 # pragma: no cover
        return float(TTL_SERVER)
    left = ats.hold_remaining(url)
    if left > 0:
        return left
    h = {str(k).lower(): str(v) for k, v in dict(headers or {}).items()}
    wait = ats._retry_after(h.get("retry-after"))
    return max(1.0, min(wait or ats.RATE_LIMIT_PAUSE, ats.HOLD_MAX))


def _rules(base: str, fetch=None) -> _Answer:
    """What one host's robots.txt says to us. `fetch(url) -> (status, text)`,
    or (status, text, headers), stands in for the network in tests."""
    _ANSWERED.url = None
    try:
        got = _ask(base + "/robots.txt") if fetch is None else fetch(base + "/robots.txt")
        status, text = got[0], got[1]
        headers = got[2] if len(got) > 2 else {}
    except Exception as exc:                            # noqa: BLE001 - no answer
        return _Answer(None, "network", type(exc).__name__, exc, TTL_NETWORK)
    # THE SITE REFUSING US (WHAT EACH ANSWER MEANS above): a challenge at any
    # status, or a 403 - the host is refused for the run. THE HOST THAT
    # ANSWERED IT is the one noted (2026-12-25, "comply with cloudflare"):
    # robots.txt redirected to another host that refused is that host's
    # refusal, not the first one's, which only redirected (_ask says where
    # the answer came from). A 401 is not among them: it is "unavailable",
    # no rules (the owner's Ashby ruling, 2026-12-25). The verdict names
    # that host too (_Answer.at; review round 16: it named the host asked,
    # and the logo reader recorded a refusal under a host that only
    # redirected, leaving out the one that refused)
    where = getattr(_ANSWERED, "url", None) or base
    try:
        at = urllib.parse.urlsplit(where).netloc.lower()
    except ValueError:                                  # (a hop _ask let through is plain: never here)
        at = ""
    said = challenge(status, headers, text or "")
    if said or status == 403:
        detail = f"HTTP {status}" + (f", a challenge ({said})" if said else "")
        _note(where, f"robots.txt answered {detail}")
        # (kept out as a 5xx is, for the hour: what holds it for the run is
        # ats's memory of the refusal, which a long-running process outlives)
        return _Answer(None, "refused", detail, None, TTL_SERVER, at)
    if status == 429:
        # HELD, THEN REFUSED IF IT COMES AGAIN (WHAT EACH ANSWER MEANS above).
        # _ask held it at the host's gate (ats._held), which refuses the host
        # where this 429 came after the last one's hold had ended, or asks for
        # longer than the gate holds one: then it is the site refusing us
        earlier = _refused_earlier(where)
        if earlier:
            detail = ("HTTP 429 asking for a longer wait than this crawler holds a host"
                      if "longer than" in earlier else "HTTP 429 again after its wait was honoured")
            return _Answer(None, "refused", detail, None, TTL_SERVER, at)
        return _Answer(None, "held", "HTTP 429", None, _held_for(where, headers), at)
    # (the sitemaps the file lists are kept beside its rules: sitemaps(). What
    # a read that returned no file leaves is none, never the last file's. The
    # lines are found BEFORE the lock is taken: nothing is run under it.)
    listed = _sitemap_lines(text or "") if status == 200 else []
    with _TABLE:
        if listed:
            _SITEMAPS[base] = listed
        else:
            _SITEMAPS.pop(base, None)
    if status == 200:
        return _Answer(rules_for(parse(text or "")))
    if 400 <= status < 500:
        return _Answer([])                              # unavailable: no rules
    return _Answer(None, "server", f"HTTP {status}", None, TTL_SERVER)


# Where the last robots.txt this thread asked for was answered from (_ask sets
# it, after any redirects): the host a refusal is noted under (_rules).
_ANSWERED = threading.local()


def _ask(url: str) -> tuple[int, str, dict]:
    """GET one robots.txt, PACED like every other request at that host and
    read no further than the RFC asks: (status, text, headers).

    ITS REDIRECTS ARE FOLLOWED HERE, hop by hop (RFC 9309 2.3.1.2 allows it),
    so each hop queues at its own host's gate - which refuses a host refused
    this run before anything is sent - and a hop answering a challenge
    stops there, read as that challenge. A 429 is held at its host's gate
    (ats._held), any host's.

    EVERY HOP'S ADDRESS IS ASKED TO BE PLAIN FIRST, the first included
    (2026-12-26, "comply with cloudflare"; review round 10). The gate reads
    a hop's host as urllib.parse does, and the library sends the request to
    the host urllib3 reads: a Location of
    'https://refused.example\\@other.example/robots.txt' (or
    '...refused.example\\.other.example/...') is other.example to the gate
    and refused.example to the library, so one GET went, unasked, to a host
    refused this run - or, from a hand run, to ats.rippling.com. Each hop is
    now given to ats.plain_address, as ats.follow gives every page hop,
    before its gate: an address it refuses raises here, as a hop that is not
    http(s) does, and _rules reads that as no answer. Nothing is sent to it."""
    import requests
    try:
        import ats
    except ImportError:                                 # pragma: no cover
        ats = None
    for _ in range(MAX_REDIRECTS + 1):
        if ats is not None:
            try:
                ats.plain_address(url)
            except Exception as exc:                    # noqa: BLE001 - unplain, or unreadable: sent nowhere
                raise ValueError(f"robots.txt at {url[:120]!r} is not a plain address: {exc}") from exc
            ats._host_gate(url)
        try:
            r = requests.get(url, headers=UA, timeout=TIMEOUT, stream=True, allow_redirects=False)
        except Exception:
            if ats is not None:
                ats.heard(url, None)                    # (no answer: the gate's probe, if this was it)
            raise
        if ats is not None:
            ats.heard(url, getattr(r, "status_code", None))    # (the gate's probe after a hold, answered)
        _ANSWERED.url = url
        headers = getattr(r, "headers", None) or {}
        loc = headers.get("Location") if getattr(r, "status_code", None) in (301, 302, 303, 307, 308) \
            and not challenge(r.status_code, headers) else None
        if not loc:
            break
        with contextlib.suppress(Exception):
            r.close()
        url = urllib.parse.urljoin(url, loc)
        if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
            raise ValueError(f"robots.txt redirects to {url[:120]!r}, which is not an http(s) address")
    else:
        raise ValueError(f"robots.txt redirects more than {MAX_REDIRECTS} times")
    if r.status_code == 429 and ats is not None:
        # held at the host's gate, as any 429; refused where it came again
        # after its hold, said as robots.txt's answer (the ledger's phrase)
        ats._held(url, r, what="robots.txt answered ")
    try:
        raw = b""
        for chunk in r.iter_content(chunk_size=65536):
            raw += chunk
            if len(raw) >= MAX_BYTES:
                break
    finally:
        r.close()
    return r.status_code, raw[:MAX_BYTES].decode("utf-8", errors="replace"), headers


# RFC 6761 special-use names, which no public site can hold: localhost and
# every name under .test, .example, .invalid and .localhost. There is nobody
# to ask there, so no robots.txt is asked for an address on one (verdict
# says ALLOWED; a host refused this run is still refused). (Until 2026-12-26,
# review round 10, example.com, example.net and example.org were here too;
# they are real hosts that serve pages, and are asked like any site. The
# suite adds them back for its own process: its fixtures live on them.)
_RESERVED = (".test", ".example", ".invalid", ".localhost")
_RESERVED_HOSTS = {"localhost"}


def _reserved(host: str) -> bool:
    h = host.split(":")[0].lower().rstrip(".")
    return (h in _RESERVED_HOSTS or h.endswith(_RESERVED)
            or any(h.endswith("." + r) for r in _RESERVED_HOSTS))


def verdict(url: str, fetch=None) -> Verdict:
    """May this crawler read `url`, and if not, why not."""
    p = urllib.parse.urlsplit(url or "")
    if p.scheme not in ("http", "https") or not p.netloc:
        return ALLOWED                                  # nothing to ask
    # (a backslash after the host, in a path or a query, names no other host,
    # as ats.plain_address holds: such an address is asked by its own host's
    # robots.txt like any other - seventh blind review, 2026-11-22)
    # AN ADDRESS THAT NAMES ITS HOST TWO WAYS has no one robots.txt: for
    # 'https://evil.example\\@jobs.jobvite.com/x' this file would ask
    # jobs.jobvite.com's, and the library would send the request (and the
    # robots.txt request too) to evil.example (fifth blind review, 2026-11-22).
    if "@" in p.netloc or "\\" in p.netloc or re.search(r"[\x00-\x1f\x7f]", url or ""):
        return Verdict(False, f"{url!r} names its host unplainly (an '@' in its host part, a "
                              f"backslash or a control character), so no robots.txt governs it",
                       "disallowed")
    # A HOST REFUSED THIS RUN is kept out, its robots.txt unasked (2026-12-25,
    # "comply with cloudflare": a browser that asks robots.allowed is told no)
    earlier = _refused_earlier(url)
    if earlier:
        return Verdict(False, f"refused earlier this run: {p.hostname or p.netloc} ({earlier}), so "
                              f"nothing more is sent there", "refused")
    if _reserved(p.netloc) or p.path == "/robots.txt":
        return ALLOWED
    host = p.netloc.lower()
    base = f"{p.scheme}://{host}"
    with _TABLE:
        lock = _HOST_LOCKS.setdefault(base, threading.Lock())
    # ONE REQUEST PER HOST, the rest wait for its answer. Ten workers reaching
    # a shared board host at once (jobs.gusto.com, ats.rippling.com) sent ten
    # robots.txt requests together, and whichever finished last was believed.
    with lock:
        hit = _CACHE.get(base)
        if hit is None or hit[0] <= time.monotonic():
            ans = _rules(base, fetch)
            hit = (time.monotonic() + ans.ttl, ans)
            if ans.ttl > 0:
                _CACHE[base] = hit
    ans = hit[1]
    if ans.rules is None:
        if ans.kind == "network":
            return Verdict(False, f"network error: robots.txt on {host} did not "
                                  f"answer ({ans.detail})", "network", ans.error)
        # (a refusal or a 429 names the host whose robots.txt ANSWERED it, after
        # robots.txt's own redirects - the host _rules noted; a 5xx names the
        # host asked, the one build_board's second ask forgets it under)
        if ans.kind == "refused":
            return Verdict(False, f"robots.txt on {ans.at or host} answered {ans.detail}: the site refused "
                                  f"our crawler, so nothing more is sent there this run", "refused")
        if ans.kind == "held":
            return Verdict(False, f"robots.txt on {ans.at or host} answered {ans.detail}: held at its gate for "
                                  f"the wait it asked, then asked once more; a 429 again is the "
                                  f"site refusing us", "held")
        return Verdict(False, f"robots.txt on {host} answered {ans.detail}; "
                              f"kept out until it answers", "server")
    if decide(ans.rules, url):
        return ALLOWED
    return Verdict(False, f"robots.txt asks crawlers not to read {host}",
                   "disallowed")


def ask_again(host: str) -> bool:
    """Forget a 5xx answer held for `host`, so the next read asks its robots.txt
    once more. True when there was one to forget.

    ONLY A 5xx, AND ONLY WHEN A CALLER SAYS SO. A robots.txt that answers 5xx
    keeps us out for the hour (TTL_SERVER), and that stays the rule for every
    read. But a nightly crawl is one pass of about forty minutes, so "ask again
    within the hour" meant "not tonight": www.comeet.co answered one 504 on
    2026-12-23 and seven companies' boards were out for the night, as twelve
    were on 12-12 and six on 12-15. build_board asks each such host once more
    at the END of its pass (second_asks). The file as read (a 200 or a 4xx,
    a Disallow) is never forgotten here: that is an answer, not an outage."""
    dropped = False
    for scheme in ("https", "http"):
        base = f"{scheme}://{(host or '').lower()}"
        with _TABLE:
            lock = _HOST_LOCKS.setdefault(base, threading.Lock())
        with lock:
            hit = _CACHE.get(base)
            if hit is not None and hit[1].rules is None and hit[1].kind == "server":
                del _CACHE[base]
                dropped = True
    return dropped


def allowed(url: str, fetch=None) -> bool:
    """True when robots.txt lets this crawler read `url`."""
    return verdict(url, fetch).ok


def check(url: str, fetch=None) -> None:
    """Raise Refused when this crawler may not read `url`."""
    v = verdict(url, fetch)
    if not v.ok:
        raise Refused(v.why, v.kind, v.error)
