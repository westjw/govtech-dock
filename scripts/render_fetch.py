"""Enumerate job titles from a JS-rendered careers page, using a real browser.

50 companies have a live board whose roles cannot be read server-side, because
the page is a shell and the listings arrive from JavaScript. That is precisely
why they were tagged html-type. Requests cannot see them; a browser can.

Kept as an OPTIONAL fallback, imported lazily and never required. build_board.py
tries requests first and only reaches for this when a page turns out to be a
shell, so the stdlib path still works end to end with Playwright absent. That
matters: selftest.py, a local run, and anyone cloning the repo should not need a
150MB browser to use it.

  pip install playwright && python -m playwright install chromium

Two rules that keep this honest rather than merely powerful:

It reads the rendered DOM and nothing else. No authenticated sessions, no
LinkedIn, no bot-check circumvention. A page that blocks a browser is a
deliberate refusal and goes to the manual worklist. AND A PAGE THAT REFUSED
THE PLAIN REQUEST IS NEVER HANDED TO A BROWSER (2026-12-25, the owner's
"comply with cloudflare"): the browser is for a page that answered 200 and
drew nothing without JavaScript, never a second door to one that said no
(refusal, below).

It returns nothing rather than something dubious. Under two plausible titles it
raises, because one match on a careers page is far more often a stray link than
a real listing.
"""
from __future__ import annotations

import codecs
import os
import re
import pathlib
import socket
import sys
import threading
import urllib.parse

# NO SECRET IN A BROWSER'S ENVIRONMENT. Playwright launches Chromium without its
# sandbox (chromiumSandbox is off by default) and hands it the launching
# process's whole environment, and refresh.yml's build step holds the
# repository's Anthropic key while the page reader and the render pre-pass
# draw other people's pages there: every renderer of a third-party page had the
# key in its environment (review, 2026-12-08). So every browser this repository
# launches gets browser_env() - the environment without a secret's name in it -
# and selftest holds every launch call to that
# (check_no_browser_is_launched_with_a_secret).
#
# THE NAMES: anything ending in one of SECRET_SUFFIXES, and the workflows'
# secrets that do not (an account id, a namespace id, the owner's address);
# the check reads every workflow and refuses a secret handed to a step under a
# name this does not cover. Not an allow-list of what a browser needs: Chromium
# reads HOME, fontconfig, locale and TZ variables whose set differs by machine,
# and one it needs and does not get fails quietly (fonts, dates on the page).
#
# WHAT THIS DOES NOT DO: the Python process that launches the browser (and
# Playwright's driver under it) still holds the key, and an unsandboxed browser
# runs as the same user. This takes the key out of the browser's own
# environment; it is not a sandbox.
SECRET_SUFFIXES = ("_KEY", "_TOKEN", "_SECRET", "_PASSWORD")
SECRET_NAMES = frozenset({"ALERT_TO", "CF_ACCOUNT_ID", "CF_KV_NAMESPACE_ID"})


def secret_name(name: str) -> bool:
    n = (name or "").upper()
    return n in SECRET_NAMES or n.endswith(SECRET_SUFFIXES)


def browser_env(env=None) -> dict:
    """The environment a browser is launched with: `env` (os.environ by
    default) without any variable whose name is a secret's (secret_name)."""
    src = os.environ if env is None else env
    return {k: v for k, v in src.items() if not secret_name(k)}


# THE BROWSER CAN REACH NO SITE BY ITSELF (2026-12-26, the owner's "comply
# with cloudflare": robots.txt for every request, and a refused target tried
# no other way). Every request a drawn page makes is taken by Playwright's
# route, and one the rules let through is sent by Playwright's own HTTP
# client, route.fetch, in pass_through and pass_through_async - the four
# browser readers (render_fetch, render_floor, discover_js, find_site_boards)
# send nothing any other way - and its answer is handed to the browser
# (route.fulfill), or the request is aborted. So the browser's own network
# stack never needs the network. Yet Chromium sends some requests itself,
# round the route, where no rule sees them: a speculation-rules prefetch or
# prerender, WebRTC, a beacon or keepalive fetch a page sends as it is closed
# or left, and whatever else a page finds that the init scripts (NO_WORKERS,
# NO_SPECULATION, NO_UNROUTED) and pass_through's stripping of a document's
# rules do not stop (NOT COVERED, above NO_SPECULATION: the roads measured,
# not every road there is). So every browser the crawler's scripts launch
# (render_fetch, render_floor, discover_js, find_site_boards, make_og_cards)
# is given launch_args() - the self-test's own browsers run offline, every
# name mapped to this machine or to nothing, and its dead-proxy check's
# control is launched without it on purpose:
#   --proxy-server=http://127.0.0.1:<port> - every request the browser sends
#     itself goes to a proxy that is not there: a loopback port this process
#     holds bound (so no other program can take it) and never listens on. A
#     connection to it is refused at once on Linux (GitHub's runners); on
#     macOS the kernel drops it, and the request waits until it times out.
#     Either way no connection is made, and Chromium tries no other way: a
#     proxy given by switch has no DIRECT fallback (measured on macOS: to a
#     port that refuses, ERR_PROXY_CONNECTION_FAILED and nothing heard; to
#     this one, the requests waited and nothing was heard, and the page's
#     load and network idle came as quickly as without the switches);
#   --proxy-bypass-list=<-loopback> - loopback addresses go to it too
#     (Chromium otherwise reaches 127.0.0.1 and localhost directly);
#   --force-webrtc-ip-handling-policy=disable_non_proxied_udp - WebRTC sends
#     no UDP at all (STUN), and its TCP (TURN) goes to the dead proxy.
# Playwright's own client takes no proxy from a raw switch (only from its own
# `proxy` option, which no launch or context here is given), so route.fetch
# reaches a site as before: ONLY A REQUEST THE ROUTE FULFILS FROM route.fetch
# REACHES THE NETWORK. A route that let a request go on (route.continue_, the
# suite's stand-in only) would send it nowhere now.
# MEASURED 2026-12-26 (Playwright 1.62, Chromium 151 headless shell, offline:
# every page answered from a table, test names sent to listeners on this
# machine, every other name resolving to nothing): with the init scripts off
# and every page through pass_through, 22 of 31 pages from review round 7
# (rules in a declarative shadow root behind ISO-2022-JP escapes; in a
# text/xsl document, an XML entity or an XSLT page; put in by a page's own
# script, Document.parseHTMLUnsafe, an SVG script's type setter or a split
# document.write) sent 132 connections with no switches, and none with these
# - a recording proxy put in the dead one's place was sent each as a CONNECT
# - and all 31 still drew; WebRTC sent 5 STUN packets and a TURN connection
# with no switches, 5 packets with the proxy alone, nothing with both; and a
# real route.fetch to a server on this machine (a page, its script, a
# fetch(), an image, a 302, cookies) worked the same with and without them.
# That run's javascript: page was one of the nine that sent nothing, even
# with no switches: it was built wrong (a literal end tag ended the page's
# own script, so it never went to its javascript: address), so that run
# measured nothing of that road (review round 8). MEASURED AGAIN that day,
# the same way but with the crawler's init scripts on and the pages built
# right: the javascript: page (rules in an open, and in a closed,
# declarative shadow root of the page a javascript: address makes in the
# page's own top-level window, every end tag split) sent 6 connections each
# with no switches, and none with these; so did each other road NOT COVERED
# lists, (c) by its two pages named ISO-2022-JP by a meta tag (6 connections
# each; a beacon and a keepalive fetch sent as a page is closed, or left for
# the next address, 6 each way); and with the proxy at a port that refuses
# at once, as on Linux, nothing was heard either (ERR_PROXY_CONNECTION_FAILED).
# MEASURED AGAIN for review round 10 (2026-12-26, the same way, Chromium
# 151.0.7922.34, the init scripts on): (c)'s page named ISO-2022-JP by its
# header with the katakana escape (review round 7's, not run in that second
# measurement) sent 6 connections with no switches, and none with these, nor
# with the proxy at a port that refuses at once; so did the two named so by a
# meta tag, and a page whose rules the route takes out sent none at all.
# (No --disable-features here: Playwright passes one of its own, which a
# second would replace.) selftest:
# check_every_browser_we_launch_can_reach_no_site_by_itself reads every launch
# for it; check_a_real_browser_we_launch_reaches_no_site_by_itself runs it,
# by the roads its docstring names, against a control launched without it.
DEAD_PROXY_HOST = "127.0.0.1"
_DEAD_PROXY: list = []                             # the one socket, held for the process's life
_DEAD_PROXY_LOCK = threading.Lock()


def dead_proxy_port() -> int:
    """The loopback port every browser's own requests are sent to
    (launch_args): bound by this process the first time it is asked (by any
    thread), held open for the process's life, never listened on."""
    with _DEAD_PROXY_LOCK:
        if not _DEAD_PROXY:
            held = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            held.bind((DEAD_PROXY_HOST, 0))
            _DEAD_PROXY.append(held)
        return _DEAD_PROXY[0].getsockname()[1]


def launch_args() -> list:
    """The switches every browser the crawler's scripts launch is given (above):
    its own requests go to a dead proxy on this machine, loopback included,
    and WebRTC sends nothing but through it."""
    return [f"--proxy-server=http://{DEAD_PROXY_HOST}:{dead_proxy_port()}",
            "--proxy-bypass-list=<-loopback>",
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]

# The same shape tests the requests path uses, so a title has to look like a job
# whichever way the page was read.
JOB_HREF = re.compile(r"/(job|jobs|career|careers|position|opening|vacanc|apply|"
                      r"posting|req)[/\-_?=]|jobId|requisition|gh_jid|lever\.co|"
                      r"ashbyhq|greenhouse", re.I)
TITLEISH = re.compile(r"\b(engineer|developer|manager|director|analyst|specialist|"
                      r"executive|representative|coordinator|associate|lead|architect|"
                      r"designer|scientist|consultant|administrator|technician|"
                      r"supervisor|officer|president|counsel|accountant|recruiter|"
                      r"marketer|strategist|advocate|partner|intern|apprentice|"
                      r"operator|driver|installer|trainer|writer|editor|controller|"
                      r"planner|advisor|agent|success|support|sales)\b", re.I)
NAV = re.compile(r"^(apply|apply now|learn more|read more|view (all|jobs|openings)|"
                 r"see (all|more)|careers?|jobs?|open (roles|positions)|back|next|"
                 r"previous|home|about|contact|search|filter|all departments?|"
                 r"privacy|terms|cookie|sign in|log in|menu)s?$", re.I)

# A browser's string, because the page needs a browser to draw, AND our name
# and where to read about us, the way Google's own renderer says who it is.
# It passed as plain Chrome until the owner's robots.txt ruling (2026-10-09).
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import brand  # noqa: E402  the domain lives in data/brand.json
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 "
      f"(compatible; govtech-dock/1.0; +{brand.SITE}/crawler)")

# An anchor's innerText includes its children, so a card that renders the title
# and the location as siblings arrives as one string: "Senior Revenue Accountant
# BOSTON, MASSACHUSETTS, UNITED STATES". Split the trailing location off rather
# than letting it pollute every title.
# Splitting title from location is done by scanning candidate positions rather
# than with one regex. A regex matches leftmost-first, so a pattern permissive
# enough to catch "BOSTON, MASSACHUSETTS, UNITED STATES" also swallowed the
# capitalised title words in front of it: "Senior Revenue Accountant BOSTON, ..."
# split to a title of "Senior".
_DANGLING = re.compile(r"\b(to|for|of|and|in|at|the|a|an|with|on|from)$", re.I)


def _looks_like_location(tail: str) -> bool:
    """A location tail is capitalised throughout and either has a comma or
    starts with Remote. Requiring that keeps ordinary title words out."""
    t = tail.strip()
    if not t:
        return False
    if re.match(r"^remote\b", t, re.I):
        return True
    if "," not in t:
        return False
    # A location never contains a job word. Without this, "Regional Sales Manager
    # Des Moines, IA" split at "Sales" and filed "Manager Des Moines, IA" as the
    # location.
    if TITLEISH.search(t):
        return False
    return all(w[:1].isupper() or not w[:1].isalpha() for w in t.split())


def split_location(text: str) -> tuple[str, str]:
    """Separate a trailing location from a concatenated anchor label.

    Scans split points left to right across the final words, taking the first
    that leaves a head still reading as a job title. Returns the text unchanged
    when no split qualifies: a slightly long title beats a truncated one.
    """
    words = text.split()
    if len(words) < 3:
        return text.strip(), ""
    for i in range(max(1, len(words) - 8), len(words)):
        head, tail = " ".join(words[:i]), " ".join(words[i:])
        if len(head) < 6 or not TITLEISH.search(head) or _DANGLING.search(head):
            continue
        if _looks_like_location(tail):
            return head.strip(" ,-|"), tail.strip()
    return text.strip(), ""


# A MENU'S CHOICES ARE NOT LINES OF THE PAGE (2026-12-16). Chromium's innerText
# writes out every <option> of a <select> as a line of its own, so an
# application form's "Position of interest" picker put fourteen titles - and
# its education picker's "Associate's degree" - into the drawn text, and a
# made-up answer naming six of them and the degree passed every check as seven
# roles nobody had opened (a page diagnosis, 2026-12-15). The plain reader drops these elements on
# purpose (page_reader._NOT_SHOWN); the drawn read now does too, by hiding
# them, reading innerText and putting back each one's own style attribute, in
# ONE script (_READ_WITHOUT_MENUS). WHAT IS PUT BACK, AND WHAT IS NOT (2026-12-16,
# after a second blind review ran it in a real Chromium): every element's
# style attribute, and so the page's HTML and its computed styles, come back
# exactly as they were (absent stays absent, "" stays "", a value that
# value; check_the_drawn_page_puts_back_each_menus_style runs this script).
# The page does see the hide: its MutationObservers get the attribute
# changes, a customized built-in <option>'s attributeChangedCallback runs
# inside this script, a CSS animation on a hidden menu restarts and a running
# transition on one is cancelled. None of that draws or hides a list.
# NOT REMOVED (2026-12-16, after a blind review): the first version took them
# out of the page before the first read, and a page that is then scrolled
# (_SCROLL) runs its own scripts for seconds without them - a list that clones
# a <template> row or reads a <select> filter as it loads failed to draw, the
# page's "No jobs to show." stayed, and a page that lists roles read as
# listing none (reproduced on a page served on this machine).
NOT_TEXT = ("select", "datalist", "template", "option")
_READ_WITHOUT_MENUS = (
    "tags => { const kept = [];"
    " for (const e of document.querySelectorAll(tags.join(','))) {"
    "  kept.push([e, e.getAttribute('style')]);"
    "  e.style.setProperty('display', 'none', 'important'); }"
    " const text = document.body ? document.body.innerText : '';"
    " for (const [e, s] of kept) {"
    # (Chromium writes a style changed through e.style back to the attribute
    # lazily: removed at once, an element that had none was left with
    # style="". Setting the attribute first and then removing it leaves none.)
    "  e.setAttribute('style', s === null ? '' : s);"
    "  if (s === null) e.removeAttribute('style'); }"
    " return text; }")
# WHAT A SCRIPT WILL LOAD, AND THE ELEMENTS A SCRIPT DRAWS INTO (2026-12-16).
# A board a script puts on the page leaves no link and no frame when its
# script has not run: a script delayed until a visitor moves the mouse
# (data-rocket-src, data-lazy-src), a frame given its address only on a scroll
# (data-src), or a web component that fetches its list itself
# (<recruitment-current-openings>, an ADP board). Measured on two pages that
# would otherwise be read as listing nothing once the menu-word rule landed.
# Their addresses and the custom elements' names are handed to the page
# reader, which only ever REFUSES on them (page_reader.board_on_page,
# hidden_list); nothing is loaded or opened here.
SCRIPT_ADDRESS_ATTRS = ("src", "data-src", "data-rocket-src", "data-lazy-src")
MAX_TAGS = 200
_EMBEDS = ("([attrs, most]) => { const out = [], tags = new Set();"
           " for (const e of document.querySelectorAll('script, iframe')) {"
           "  for (const a of attrs) {"
           "   if (a === 'src' && e.localName === 'iframe') continue;"
           "   const v = e.getAttribute(a); if (v) out.push(v); } }"
           " for (const e of document.querySelectorAll('*')) {"
           "  if (e.localName.includes('-')) tags.add(e.localName);"
           "  if (tags.size >= most) break; }"
           " return {scripts: out, tags: Array.from(tags)}; }")


# A PAGE THAT LOADS ITS LIST WHEN IT IS SCROLLED TO (2026-12-16). A slider or
# an embed that waits until it is scrolled into view is not drawn by a browser
# that never scrolls: one careers page drew as 102 characters while its markup
# held its three titles (a page diagnosis, 2026-12-15). When the caller's
# `scroll_when(text)` says the first read looks unfinished, the page is
# scrolled to the bottom in SCROLL_STEPS steps of a window's height with
# SCROLL_PAUSE_MS between them, given a short while to load, and read again -
# links, text, frames, script addresses - with a menu's choices left out of
# innerText again. It adds only what a person scrolling would see, and
# robots.txt and the caller's rule are asked of where the page is after it.
# Only for a caller that asks, and only when it asks: a scroll costs seconds of
# the browser's time.
SCROLL_STEPS = 8
SCROLL_PAUSE_MS = 300
SCROLL_IDLE_MS = 5000
SCROLL_SETTLE_MS = 800
_SCROLL = ("async ([steps, pause]) => { for (let i = 0; i < steps; i++) {"
           " window.scrollBy(0, Math.max(window.innerHeight, 600));"
           " await new Promise(r => setTimeout(r, pause)); }"
           " window.scrollTo(0, document.documentElement.scrollHeight); }")


class RenderUnavailable(RuntimeError):
    """Playwright is not installed. Callers fall back to the requests path."""


# A REFUSAL IS AN ANSWER, AND A BROWSER IS NOT ANOTHER DOOR (2026-12-25, the
# owner's "comply with cloudflare"). Cloudflare's verified-bot review asked
# that a target that refuses us is left alone: no other machine, network,
# browser, endpoint or door is tried for it. Until today build_board, refresh
# and the page reader handed a board whose plain read answered 403 (a bot
# wall, a Cloudflare challenge) or 429 to headless Chromium, and the browser
# never looked at the status it was given. Now:
#   - refusal(exc) says whether what a plain read raised is the site saying
#     no: robots.txt, HTTP 401, 403 or 429 (the 429 after the read's own one
#     wait for Retry-After), a challenge. Every caller that may draw a page
#     asks it first, and draws only a page that is not refused - one that
#     answered 200 and drew nothing without its scripts;
#   - the browser's own answer is held to the same rule (refused_answer): a
#     document answered 401/403/429, or with a cf-mitigated header, or a
#     known challenge page (CHALLENGE_TITLE) raises Refused and nothing is
#     read off it, and every later request to that host from the page is
#     aborted, so a challenge's own scripts do not run on our behalf - a
#     challenge the route sees before the browser has it (pass_through: its
#     status, its headers, its first bytes and, since review round 10, the
#     title in them) is never handed over; one known only once drawn (a
#     title a script set: challenged()) is refused after its scripts ran;
#   - AND THE RUN'S REFUSALS HOLD FOR THE BROWSER (2026-12-25, the same
#     words): an address whose host ats holds refused for the run
#     (refused_earlier, ats.refused_host - any step's 401, 403, challenge or
#     lasting 429 this run) is never opened, and no request a page makes is
#     sent there (may_ask); a 401 or 403 on the page's own XHR or fetch is the
#     site refusing us as much as one on the document (ASKS_FOR_DATA); a
#     refusal the browser sees (not a 429, which it cannot wait out) refuses
#     the host for the run (note_run_refusal); SiteGround's 202 captcha is a
#     refusal (refused_answer, robots.challenge); and refusal() reads what ats
#     says of its own errors (.refusal, RefusedEarlier, Challenged) before
#     their words.
REFUSING_STATUSES = frozenset({401, 403, 429})
# The titles bot walls draw, matched whole: Cloudflare's interstitials,
# DDoS-Guard's, and Imperva's "Pardon Our Interruption" (Distil Networks'
# bot page before Imperva bought it; added 2026-12-26, "comply with
# cloudflare": robots.py's known challenge pages had it and this did not).
# Only the title: a page's markup can carry Cloudflare's
# /cdn-cgi/challenge-platform/ script without being a challenge at all.
# NO TWO QUANTIFIERS SHARE ONE RUN (2026-12-27, review round 14's verifier):
# it was "...just a moment\W*|...)\s*$", and every space is also \W, so a
# title of "Just a moment", 30,000 vertical tabs (whitespace the route and
# Chromium do not collapse) and a letter took 4.2 s, quadratic, outside any
# budget and holding the event loop; "checking your browser\b.*" then "\s*"
# did the same where a newline came after the run. Each branch now ends
# itself, and the titles matched are the same: 1,000,000 random titles over
# the challenge heads and a mixed alphabet (ASCII and Unicode whitespace, VT,
# NBSP, U+3000, newlines, punctuation, letters) read alike by both; that one
# takes 0.3 ms.
CHALLENGE_TITLE = re.compile(
    r"^\s*(?:just a moment\W*|attention required!?\s*\|\s*cloudflare\s*|"
    r"please wait\W*\|\s*cloudflare\s*|checking your browser\b[^\n]*(?:\n\s*)?|ddos-guard\s*|"
    r"pardon our interruption\W*)$", re.I)
_REFUSAL_WORDS = re.compile(r"\bHTTP (?:401|403|429)\b|\bchalleng(?:e|ed|es)\b|cf-mitigated", re.I)


class Refused(ValueError):
    """The site said no to this crawler (refused_answer): nothing is read off
    the page, and it is not asked again by any other door this run. A
    ValueError, as fetch_page's "the page answered HTTP 4xx" always was."""

    refusal = True


def refused_answer(status, headers=None, body: str = "") -> str:
    """Why an answer with this status and these headers is a refusal, or "".
    `headers` is a requests or Playwright header map (either is read with
    .get, case as each keeps it). SITEGROUND'S 202 IS A REFUSAL TOO
    (2026-12-25, the owner's "comply with cloudflare"): its captcha answers
    202 with sgcaptcha in a header or the body, and robots.challenge - the
    one rule ats and robots.py read a challenge by - says so (and, since
    2026-12-26, of its own SG-Captcha header at any status); `body`, when
    the caller has it, is read for that and for a known challenge page."""
    said = ""
    try:
        said = str((headers or {}).get("cf-mitigated") or "").strip()
    except Exception:                              # noqa: BLE001 - no headers to read
        said = ""
    if said:
        return f"a Cloudflare challenge (cf-mitigated: {said[:40]})"
    try:
        code = int(status or 0)
    except (TypeError, ValueError):
        code = 0
    if code in REFUSING_STATUSES:
        return f"HTTP {code}"
    try:
        hmap = dict(headers or {})
    except Exception:                              # noqa: BLE001 - no headers to read
        hmap = {}
    try:
        why = _robots().challenge(code, hmap, body or "")
    except Exception:                              # noqa: BLE001 - nothing to read it by
        why = None
    return f"HTTP {code}: a challenge ({why})" if why else ""


# (this folder, found once: resolving it on every call cost the desk's
# Boards queue a second over its 1,247 rows, 2026-12-25 - every row's note is
# read by refusal())
_HERE = str(pathlib.Path(__file__).resolve().parent)


def _robots():
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)
    import robots
    return robots


def _ats():
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)
    import ats
    return ats


# A CHECK THAT CANNOT ANSWER IS A NO (2026-12-25, the owner's "comply with
# cloudflare"). refused_earlier and may_ask asked ats and, where asking raised
# - an ats that would not import, a refusal record or a hold table that
# raised - answered "not refused" and "may ask": every browser request went
# out to a host the job may hold refused or held. Now a check that raises
# drops what it governs (the address is not opened, the request is not sent)
# and says so on stderr once per check, not once per request
# (_check_failed): the page reader's own check of its hosts does the same
# (page_reader.Reader.host_refused).
_CHECKS_FAILED: set = set()


def _check_failed(what: str, exc: BaseException) -> str:
    """Why nothing is sent where the check `what` raised `exc` - the reason a
    caller gives as a refusal's - said on stderr the first time `what` fails.
    (The reason names the error's kind only: it can end up in a board's
    note, and an error's own words can hold a path of this machine's.)"""
    why = (f"the browser's {what} check could not answer ({type(exc).__name__}), "
           f"so nothing is sent there")
    if what not in _CHECKS_FAILED:
        _CHECKS_FAILED.add(what)
        said = " ".join(str(exc).split())[:160]
        print(f"warning: {why}{f' - {said}' if said else ''}; every request this check "
              f"governs is dropped the same way (said once)", file=sys.stderr)
    return why


def _said_host(url) -> str:
    """The host a refusal of `url` is said under (ats.refusal_key), or its
    plain host where that cannot be asked - a refusal is raised whatever
    the check that found it can still answer."""
    try:
        return str(_ats().refusal_key(url) or "") or host_of(url)
    except Exception:                              # noqa: BLE001 - the plain host then
        return host_of(url)


def refused_earlier(url) -> str:
    """Why ats holds the host of `url` refused for the run (ats.refused_host:
    a 401, 403, challenge or lasting 429 seen by any step of this job), or "".
    Every browser reader asks this before it opens an address, and of every
    request a drawn page makes (2026-12-25, the owner's "comply with
    cloudflare": a refused target is not asked again by any door). Where
    asking raises, that is the reason: nothing is sent (_check_failed)."""
    if not isinstance(url, str) or not url:
        return ""
    try:
        return str(_ats().refused_host(url) or "")
    except Exception as exc:                       # noqa: BLE001 - fails closed: a no
        return _check_failed("refusal", exc)


def note_run_refusal(url: str, why: str) -> None:
    """The host of `url` refused a browser: refused for the run, as ats notes
    what a plain answer shows (ats._note_seen, so the suite's switch holds),
    and every step sharing the run's file leaves it alone too."""
    try:
        _ats()._note_seen(url, f"a browser was refused ({why})")
    except Exception:                              # noqa: BLE001 - no ats to tell
        pass


def refusal(exc) -> str:
    """Why `exc`, what a plain read of a page raised, is the site refusing
    this crawler - "" when it is not (a page that drew nothing, a network
    failure, a 404). A page whose plain read was refused is never drawn."""
    if exc is None or not isinstance(exc, BaseException):
        return ""
    said = " ".join(str(exc).split())[:200]
    # WHAT THE ERROR SAYS OF ITSELF FIRST, its words last (2026-12-25, the
    # owner's "comply with cloudflare"): ats marks every refusal it makes
    # (.refusal - a 401/403, a challenge, a Retry-After past HOLD_MAX, a
    # host refused earlier this run) and its own refusal errors are
    # refusals whatever they say; only an error from elsewhere is read by
    # its words.
    if getattr(exc, "refusal", False):
        return said or "refused"
    robots = _robots()
    if isinstance(exc, robots.Refused):
        return said or "robots.txt"
    try:
        ats = _ats()
        if isinstance(exc, (ats.RateLimited, ats.RefusedEarlier, ats.Challenged)):
            return said or "refused"
        if isinstance(exc, ats.AtsError) and ats.refused_us(exc):
            return said or "refused"
    except ImportError:                            # pragma: no cover
        pass
    return said if _REFUSAL_WORDS.search(said) else ""


def refusal_note(note) -> str:
    """refusal() of a note a reader wrote down from an error (a company's
    hiring note, a discovery log line): "" when it records no refusal."""
    text = " ".join(str(note or "").split())
    if not text:
        return ""
    try:
        return refusal(_ats().AtsError(text))
    except Exception:                              # noqa: BLE001 - no ats to read it by
        return text if _REFUSAL_WORDS.search(text) else ""


def host_of(u: str) -> str:
    """The host part of `u`, lowercased (with any port), or "" for none."""
    try:
        return (urllib.parse.urlsplit(u or "").netloc or "").lower()
    except ValueError:
        return ""


def route_rule(route, refused=None) -> None:
    """THE RULE FOR EVERY REQUEST A DRAWN PAGE MAKES (2026-12-25, the owner's
    "comply with cloudflare"). robots.txt is asked of each one, whatever it
    is - a page, a frame, a script, an XHR or fetch to an API - and a refused
    one is aborted: before today only a 'document' was asked, so a page's
    scripts called JSON endpoints whose robots.txt closes them
    (api.smartrecruiters.com says Disallow to every crawler). A request to a
    host that has already answered this page with a refusal (`refused`, by
    note_refusal) is aborted without asking: that target is left alone.
    robots.py keeps one robots.txt per host, so this costs about one request
    per host the page reaches. A request let through is sent by
    pass_through, so each of its redirect hops is asked the same way, and
    an answer that is a challenge is aborted, not handed over. Returns
    pass_through's answer: why it refused the answer as a challenge, or ""."""
    robots = _robots()
    req = route.request
    url = getattr(req, "url", "") or ""
    if not may_ask(url, refused) or not robots.allowed(url):
        route.abort("blockedbyclient")
        return ""
    return pass_through(route, refused)


def may_ask(url: str, refused=None) -> bool:
    """May a drawn page send this request at all: not to a host that answered
    this page with a refusal (`refused`, note_refusal), and not to one ats
    holds refused for the run (refused_earlier) - by any address form, the
    www/apex twin and http included (ats.refusal_key). robots.txt is asked
    after this, by the caller.

    NOR TO ONE WHOSE GATE A 429 IS HOLDING (2026-12-25, the owner: "comply
    with cloudflare"): a drawn page cannot queue at ats's gate, so while a
    host's 429 hold runs - one this page heard (hold_browser_429), one a
    plain request heard, or one an earlier step of the job wrote into its
    file - every request the page makes to that host is dropped, not sent
    early (ats.hold_remaining).

    NOR WHILE THAT HOST'S ONE PROBE IS PENDING (2026-12-25, the same words).
    When a hold ends ats lets exactly one request out at the gate and holds
    every other until its answer (ats._probe_claim, _probe_wait); a drawn
    page takes no part in that, so its requests went out beside the probe -
    the "ask once more" was the probe and the page. So while ats says the
    host's probe is pending (ats.probe_pending: the hold has ended and the
    probe has not gone, or has gone and is not yet answered) the page's
    requests there are dropped too; the probe is a plain request's. (An ats
    without probe_pending holds no probe to wait for.)

    A CHECK THAT RAISES IS A NO (_check_failed): the request is dropped."""
    try:
        a = _ats()
        if refused:
            key = a.refusal_key(url)
            if host_of(url) in refused or (key and key in {a.refusal_key(h) for h in refused}):
                return False
    except Exception as exc:                       # noqa: BLE001 - fails closed: a no
        _check_failed("refusal", exc)
        return False
    if refused_earlier(url):
        return False
    try:
        held = float(a.hold_remaining(url))
    except Exception as exc:                       # noqa: BLE001 - fails closed: a no
        _check_failed("429 hold", exc)
        return False
    if not held <= 0:                              # (and a hold that is no number: a no)
        return False
    pending = getattr(a, "probe_pending", None)
    if callable(pending):
        try:
            if pending(url):
                return False
        except Exception as exc:                   # noqa: BLE001 - fails closed: a no
            _check_failed("one-probe", exc)
            return False
    return True


# What a drawn page asks for that is the site's data, not its furniture: a
# 401 or 403 on one of these is the site refusing the crawler, as it is on
# the document (2026-12-25, the owner's "comply with cloudflare": a page's
# script calling a board's JSON API that answers 403 had its next calls sent).
ASKS_FOR_DATA = frozenset({"document", "xhr", "fetch"})
# AND ON ANYTHING BUT A PICTURE, A SOUND OR A FONT (2026-12-25, the same
# day's review: a 401 or 403 to the page's script, stylesheet, frame,
# manifest, beacon or event stream is the host answering the crawler with
# a refusal - only those three are furniture a CDN guards by referrer, as
# hotlink protection, whoever asks). A 401 or 403 on any other kind refuses
# the host for the job (note_refusal). A CHALLENGE ON ONE OF THESE THREE
# REFUSES AS ANYWHERE (2026-12-26, "comply with cloudflare"): only a bare
# 401 or 403 is let pass on them.
PASSIVE_KINDS = frozenset({"image", "media", "font"})


def note_refusal(resp, refused: dict) -> str:
    """Write down, in `refused` ({host: why}), a host that answered a drawn
    page with a refusal, read off the answer's status and headers alone
    (refused_answer; no body is read here): a 401 or a 403 to a document
    (the page or a frame), an XHR, a fetch, a script, a stylesheet or any
    other request but a picture, a sound or video, or a font
    (PASSIVE_KINDS); and, to any request at all, those three included, a
    429 or a challenge its status and headers show (robots.challenge: a
    cf-mitigated header, AWS WAF's x-amzn-waf-action challenge or captcha,
    SiteGround's SG-Captcha header, or its 202 with sgcaptcha in a header's
    value). (A 401 or 403 alone on a picture, a sound or a font is not the
    site refusing us; a challenge or "slow down" is, whatever was asked.)
    Every later request to that host from the page is aborted (may_ask). A 401, a 403 or a challenge
    refuses the host for the run too (note_run_refusal), so no other step or
    door asks it in this job; a 429 is the page's, and is handed to ats's
    gate (hold_browser_429), since the browser cannot wait out a Retry-After
    the way ats does. Returns the reason, or ""."""
    try:
        status = getattr(resp, "status", 0)
        headers = getattr(resp, "headers", None)
        kind = getattr(getattr(resp, "request", None), "resource_type", "")
        no = refused_answer(status, headers)
        if kind in PASSIVE_KINDS and no in ("HTTP 401", "HTTP 403"):
            # ONLY A BARE 401 OR 403 IS LET PASS ON FURNITURE (2026-12-26,
            # "comply with cloudflare"; review round 8). Every reason but
            # cf-mitigated and a 429 was blanked here, so a picture, a sound
            # or a font answered 202 with AWS WAF's x-amzn-waf-action:
            # challenge, or SiteGround's sgcaptcha 202, refused nothing,
            # against what this said. A 401 or 403 that carries a challenge's
            # own header is that challenge (challenge_in: robots.challenge of
            # the status and headers, no body).
            no = challenge_in(resp)
        url = getattr(resp, "url", "") or ""
        host = host_of(url)
        if no and host:
            refused.setdefault(host, no)
            if no != "HTTP 429":
                note_run_refusal(url, no)
            else:
                hold_browser_429(url, headers)     # (the next page and plain request wait too)
        return no
    except Exception:                              # noqa: BLE001 - an answer with nothing to read
        return ""


def hold_browser_429(url: str, headers) -> None:
    """A 429 THE BROWSER WAS GIVEN HOLDS THE HOST AT ats's GATE (2026-12-25,
    the owner's "comply with cloudflare"). The browser cannot wait out a
    Retry-After itself, and before today only the page that heard it held
    back: the next page drawn of that host (ats.resolve walks it first, at
    the gate) and the next plain request went out on their usual pace. So
    the 429 is handed to ats: ats.hold_429(url, retry_after_seconds), or,
    where this ats has no hold_429, ats._held, which records the same hold
    (and refuses the host for the run when the 429 came again after its
    hold, or asked for longer than ats.HOLD_MAX). Best effort: an ats that
    cannot take it leaves the page's own refusal (note_refusal) standing."""
    try:
        a = _ats()
        try:
            said = (headers or {}).get("retry-after") or (headers or {}).get("Retry-After")
        except Exception:                          # noqa: BLE001 - no headers to read
            said = None
        secs = a._retry_after(str(said)) if said else None
        hold = getattr(a, "hold_429", None)
        if callable(hold):
            hold(url, secs)
        else:
            a._held(url, _Heard(url, 429, {"Retry-After": str(said)} if said else {}, ""))
    except Exception:                              # noqa: BLE001 - an ats that cannot take it
        pass


class _Heard:
    """An answer the browser itself never hears, as note_refusal reads one
    (a redirect fetched by the route, a hop after it: pass_through)."""

    def __init__(self, url, status, headers, kind):
        self.url, self.status, self.headers = url, status, dict(headers or {})
        self.request = type("_Asked", (), {"resource_type": kind})()


# A BROWSER'S REDIRECTS, EVERY HOP ASKED (2026-12-25, the owner's "comply
# with cloudflare": robots.txt for every request, a redirect hop included).
# Playwright's router sees only the first address of a request; where a
# server redirects it after that, the browser followed unasked - a script or
# a frame answering 302 to a host robots.txt closes, or one that had refused
# us, was fetched anyway. MEASURED 2026-12-25 on Playwright 1.62 (Chromium,
# a local server): a request answered with route.fulfill(a 302) is followed
# by the browser, and that next hop is NOT routed either. So no redirect is
# ever handed to the browser. A request the rule lets through is fetched by
# the route itself, redirects off (route.fetch(max_redirects=0)), and:
#   - an answer that is not a redirect is handed to the browser as it came;
#   - a redirect's Location is asked first: an http(s) address, a host not
#     refused (may_ask), robots.txt allowing it (`allowed`) - and the
#     request is aborted where any says no;
#   - a DOCUMENT's allowed redirect is handed to the browser as a page that
#     sends it on (ONWARD, a meta refresh): a navigation of its own, which
#     comes through the route again and is asked like the first, so the
#     page's address is where it really landed;
#   - anything else's (a script, a stylesheet, an XHR or fetch) is walked
#     here, hop by hop, each asked the same way, ats.MAX_HOPS at most, and
#     the last answer handed to the browser. A refusal on the way (a 429, a
#     challenge, a 401/403 to a data request) is written down for ITS OWN
#     host (note_refusal) and the request aborted, never handed over under
#     the first address's name. A request that is not a GET or HEAD is not
#     walked through a redirect that would change it (only 307/308 keep a
#     method): it is aborted.
# What the route fetches goes out as the browser's request would: from the
# same machine, with the browser's own headers (render_fetch.UA). A route
# with no fetch is the suite's stand-in for an old route (Playwright has had
# route.fetch since 1.29): it is let through as before.
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
ONWARD = ('<!doctype html><meta charset="utf-8">'
          '<meta http-equiv="refresh" content="0;url={to}"><title></title>')


def _hops(url: str, kind: str, method: str, refused: dict):
    """The walk pass_through describes, as steps for a driver: it yields
    ("fetch", None) - the request as the browser made it - or ("fetch", u),
    and ("allowed", u); it is sent the answer, or whether robots.txt allows
    u; it returns what to do: ("fulfill", answer), ("onward", u) or
    ("abort", why)."""
    import html as _html
    try:
        hops = int(_ats().MAX_HOPS)
    except Exception:                              # noqa: BLE001
        hops = 10
    resp = yield ("fetch", None)
    for hop in range(hops + 1):
        status = int(getattr(resp, "status", 0) or 0)
        try:
            headers = {str(k).lower(): v for k, v in dict(getattr(resp, "headers", None) or {}).items()}
        except Exception:                          # noqa: BLE001 - no headers to read
            headers = {}
        loc = headers.get("location") if status in REDIRECT_STATUSES else None
        if hop or loc:
            # an answer the browser will not hear under its own address is
            # heard here, for its own host
            if note_refusal(_Heard(url, status, headers, kind), refused):
                return ("abort", "blockedbyclient")
        if not loc:
            return ("fulfill", resp)
        try:
            to = urllib.parse.urljoin(url, str(loc))
            scheme = urllib.parse.urlsplit(to).scheme
        except ValueError:
            return ("abort", "blockedbyclient")
        if scheme not in ("http", "https") or not may_ask(to, refused):
            return ("abort", "blockedbyclient")
        if not (yield ("allowed", to)):
            return ("abort", "blockedbyclient")
        if kind == "document":
            return ("onward", _html.escape(to, quote=True))
        if str(method or "GET").upper() not in ("GET", "HEAD") and status not in (307, 308):
            return ("abort", "blockedbyclient")
        if hop >= hops:                            # (ats.MAX_HOPS followed: no more)
            return ("abort", "blockedbyclient")
        url = to
        resp = yield ("fetch", to)
    return ("abort", "blockedbyclient")            # (not reached: the loop returns)


def _walk_of(route, refused):
    req = route.request
    return _hops(getattr(req, "url", "") or "", getattr(req, "resource_type", "") or "",
                 getattr(req, "method", "GET") or "GET", refused if refused is not None else {})


# A DOCUMENT'S SPECULATION RULES, TAKEN OUT ON THE WAY IN (2026-12-26, the
# owner's "comply with cloudflare": robots.txt for every request). A page can
# ask Chromium to prefetch or prerender other addresses with speculation
# rules - a <script type=speculationrules> block, or a Speculation-Rules
# response header naming a rules file - and MEASURED 2026-12-26 on Playwright
# 1.62 (Chromium headless shell, offline: every request the route saw
# fulfilled by it, test host names sent to a listener on this machine, every
# other name resolving to nothing): Chromium sends those prefetches and
# prerenders from the browser itself, round the route, unasked - to the
# page's own host, to another host of the site, and to another site. So a
# document the route hands to the browser (pass_through) is handed over
# without them:
#   - a Speculation-Rules header is dropped, so the rules file it names is
#     never asked for;
#   - in an HTML body, each script element whose type is speculationrules
#     (any case, quoted or not, padded, or spelt with character references)
#     is cut out, start tag to end tag, read as the HTML tokenizer reads it:
#     comments, other tags' attribute values, style, title and the like, and
#     a script's own <!-- --> escapes are stepped over, and where the reading
#     is in doubt nothing is cut;
#   - then any <script start tag left anywhere at all - in a comment, in an
#     attribute value, in a template, in a declarative shadow root (whose
#     rules Chromium obeys too, and which a page's own scripts can never see
#     into) - whose type attribute could read as speculationrules is given
#     the inert type QUIET_RULES_TYPE in place. An XML body (XHTML, SVG) is
#     given only this, with any entity reference in the type counted as
#     rules (a document's own entities are not expanded here);
#   - nothing else changes: every other byte of the body and every other
#     header are handed over as they came (Content-Length aside, which
#     Playwright counts again for a body that changed - measured: a gzip or
#     deflate page, so handed over, still drew whole).
# The body is read in its own encoding where the letters of a tag are not one
# byte each (UTF-16, by its byte-order mark or any of its charset labels;
# ISO-2022-JP, by its charset), and byte for byte otherwise (every other
# encoding a browser reads keeps <, >, quotes, = and spaces one ASCII byte
# each); a body another reading could show rules in (ISO-2022-JP escapes
# taken out, or UTF-16 with no byte-order mark) is refused, not drawn, and so
# is one whose reading runs past its budget (_Work, below). A document with
# nothing to take out goes to the browser exactly as before. What a page's
# scripts add later is NO_SPECULATION's. What neither catches (NOT COVERED,
# above NO_SPECULATION) is kept off the network by the dead proxy every
# browser is launched with (launch_args).
SPECULATION_HEADER = "speculation-rules"
QUIET_RULES_TYPE = "text/x-speculationrules-off"
_TAG_WS = "\t\n\f\r "
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
_RAWTEXT = frozenset({"style", "xmp", "iframe", "noembed", "noframes", "noscript", "textarea", "title"})
_SCRIPT_TAG = re.compile(r"<script(?=[\t\n\f\r />])", re.I)
# (a prefix is any name but XML's own whitespace and delimiters, as _XML_TITLE_START's - review round
# 15, 2026-12-27: with Unicode's \s a prefix holding U+1680, a name character to XML 1.0 and libxml2,
# was never read, so an XHTML script element so prefixed kept its speculation rules)
_XML_SCRIPT_TAG = re.compile(r"<(?:[^\t\n\r <>/!?:=\"']+:)?script(?=[\s/>])", re.I)
_SNIFFED_TYPES = frozenset({"", "unknown/unknown", "application/unknown", "*/*"})
_XML_TYPES = frozenset({"application/xhtml+xml", "application/xml", "text/xml", "image/svg+xml"})


def _markup_kind(ctype) -> tuple:
    """("html" | "xml" | None, charset) for a document's Content-Type: html
    for text/html, a multipart page and a type the browser sniffs (none
    given), xml for XHTML, SVG and the other XML types, None for the rest.
    A header sent more than once (Playwright joins them with commas) counts
    as markup if any of its types is (a browser takes the last good one),
    each type read both ways _types_of reads it. The charset is the one
    Chromium reads the body by (_header_charset)."""
    kinds = set()
    for main in _types_of(str(ctype or "")):
        if main in ("text/html", "multipart/x-mixed-replace") or main in _SNIFFED_TYPES:
            kinds.add("html")
        elif main in _XML_TYPES or main.endswith("+xml"):
            kinds.add("xml")
    return ("html" if "html" in kinds else "xml" if kinds else None), _header_charset(str(ctype or ""))


def _types_of(ctype: str) -> set:
    """Every type a Content-Type header may give its answer, in ASCII lower
    case, the strict direction: each comma-separated part's type as Chromium
    reads it (to a space, a tab, ';' or '(': _mime_params, below - MEASURED
    2026-12-28 in an offline Chromium 151, a challenge page whose header was
    'text/html (x)', 'text/html x', 'text/html(' or 'application/xhtml+xml
    (x)' was drawn as that type and titled "Just a moment...", and the route
    had read it as no markup at all, so handed it over unread) and each as it
    was read before (to the ';', stripped)."""
    out = {one.partition(";")[0].strip().translate(_ASCII_LOWER) for one in ctype.split(",")}
    for part in _content_type_parts(ctype):
        kind = _mime_params(part)[0]
        if kind is not None:
            out.add(kind.translate(_ASCII_LOWER))
    return out


# THE HEADER'S CHARSET AS CHROMIUM READS IT (review round 16's verifier,
# 2026-12-27: the charset was the last parameter of that name, its quotes
# stripped, so a header 'text/html; charset="shift\_jis"' - a quoted string's
# backslash escape - named no label, and one naming charset=shift_jis and then
# charset=utf-8 was read as UTF-8; an offline Chromium read each page as
# Shift_JIS and titled it "Just a moment" and an ellipsis, and the route had
# handed both over). MEASURED that day and again 2026-12-28 in an offline
# Chromium 151, a Shift_JIS title under 68 headers (each one's charset, and
# its type, as the route now reads them): the header is cut at each comma
# outside a quoted string; in each part the type runs to a space, a tab, ';'
# or '(' ("text/html (x)" is text/html) and must hold a '/' (a part whose
# type does not is passed over, a '/' later in it or not, and so is "*/*"),
# and each parameter's name runs from past the ';' and any spaces to '=' or
# ';' ("charset =x" names no charset), its value from past the '=' and any
# spaces: a quoted string to its closing quote, each backslash taking the
# character after it as written ('charset="sh\ift_jis"' is shift_jis), the
# rest of it to the next ';' passed over, or else to the next ';', trailing
# spaces and tabs dropped; an empty value is no parameter ("charset=;
# charset=shift_jis" is Shift_JIS), an empty quoted string is one; the FIRST
# charset parameter of a part is its charset ("charset=bogus;
# charset=shift_jis" is no charset Chromium knows); and of the parts, a later
# one with a charset gives the page its charset, one of another type without
# one takes the charset away, and one of the same type (in any case) without
# one leaves it ("...; charset=utf-8, text/html; charset=shift_jis" is
# Shift_JIS, "...; charset=shift_jis, text/html" too). Single quotes are no
# quotes to it.
def _content_type_parts(ctype: str) -> list:
    """A Content-Type header cut as Chromium cuts it (above): at each comma
    outside a quoted string, each part stripped of spaces and tabs, empty ones
    dropped."""
    parts, start, quoted, escaped = [], 0, False, False
    for i, c in enumerate(ctype):
        if quoted:
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"':
                quoted = False
        elif c == '"':
            quoted = True
        elif c == ",":
            parts.append(ctype[start:i])
            start = i + 1
    parts.append(ctype[start:])
    return [p.strip(" \t") for p in parts if p.strip(" \t")]


def _mime_params(part: str) -> tuple:
    """(type, [(name, value), ...]) of one part of a Content-Type header as
    Chromium reads it (above) - type None where it holds no '/' - each value
    stripped of spaces and tabs."""
    n = len(part)
    a = len(part) - len(part.lstrip(" \t"))
    b = a
    while b < n and part[b] not in " \t;(":
        b += 1
    slash = part.find("/")
    kind = part[a:b] if 0 <= slash <= b else None
    params, i = [], part.find(";", b)
    while 0 <= i < n:
        i += 1
        while i < n and part[i] in " \t":
            i += 1
        start = i
        while i < n and part[i] not in ";=":
            i += 1
        if i >= n or part[i] == ";":
            continue
        name = part[start:i]
        i += 1
        while i < n and part[i] in " \t":
            i += 1
        if i >= n or part[i] == ";":
            continue
        if part[i] != '"':
            k = part.find(";", i)
            k = n if k < 0 else k
            params.append((name, part[i:k].rstrip(" \t")))
            i = k
            continue
        i, value = i + 1, []
        while i < n and part[i] != '"':
            if part[i] == "\\" and i + 1 < n:
                i += 1
            value.append(part[i])
            i += 1
        params.append((name, "".join(value).strip(" \t")))
        k = part.find(";", i)
        i = n if k < 0 else k
    return kind, params


def _header_charset(ctype: str) -> str:
    """The charset Chromium reads a body by, of its Content-Type (above), in
    ASCII lower case, or ""."""
    mime, charset, had = "", "", False
    for part in _content_type_parts(ctype):
        kind, params = _mime_params(part)
        if kind is None or part == "*/*":
            continue
        got = next((v for k, v in params if k.translate(_ASCII_LOWER) == "charset"), None)
        same = kind.translate(_ASCII_LOWER) == mime
        mime = kind.translate(_ASCII_LOWER)
        if (not same and had) or got is not None:
            had, charset = True, (got or "").translate(_ASCII_LOWER)
    return charset


def _header_labels(ctype: str, work: "_Work") -> list:
    """Every label a Content-Type header may name its body's charset by, for
    the title's readings (_named_codecs) - the strict direction: each charset
    parameter's value in every part as Chromium reads one (above), whatever
    the part's type, a name padded with spaces counted too, and the same as
    the header had been read before (each part to the next ';', its quotes and
    spaces stripped) - charged to `work`, and _markup_kind's reading of the
    same header for the title too."""
    work.step(6 * len(ctype) + 1)                  # (each character passed in Python: twice here, four times there)
    out = [v for part in _content_type_parts(ctype) for k, v in _mime_params(part)[1]
           if k.strip(" \t").translate(_ASCII_LOWER) == "charset"]
    for one in ctype.split(","):
        for part in one.partition(";")[2].split(";"):
            name, _, value = part.partition("=")
            if name.strip().translate(_ASCII_LOWER) == "charset":
                out.append(value.strip().strip("\"'").strip())
    return out


def _named(text: str, p: int, name: str) -> bool:
    """text[p:] spells the tag name `name` (any case) and the name ends there."""
    q = p + len(name)
    return q < len(text) and text[p:q].translate(_ASCII_LOWER) == name and text[q] in _TAG_WS + "/>"


# ONE BUDGET FOR READING A DOCUMENT (2026-12-26, "comply with cloudflare";
# review round 7). The reading below runs on every markup document the route
# hands over, inside the route's handler, and some bodies made it quadratic -
# MEASURED that day: '<script x=' repeated with no '>' (every start tag then
# read to the end of the body) took 7.7 s at 40 KB and four times as long for
# each doubling; one rules block followed by '<script><!--' and '<a' repeated
# (a look for '-->' to the end of the body at every '<') 7.5 s at 200 KB and
# 30 s at 400 KB; and 20,000 comments after a rules block (a look for '--!>'
# to the end at every comment) 6.4 s at 680 KB - so one page could hold a
# crawl for hours. Now:
#   - a '-->' or '--!>' found (or not found) is looked for again only once
#     the reading has passed it: '-->' in a script's escapes (_script_close)
#     and both of a comment's endings (_rules_blocks; its '-->' since review
#     round 8, when comments that all end '--!>', with no '-->' after them,
#     were refused: 100 KB of them in 0.13 to 0.17 s, now cleaned in 0.02
#     s): the second and third shapes read in 0.06 s and 0.1 s, cleaned;
#   - and the whole reading of a document (_quiet_in_place, _rules_blocks,
#     _script_close, _tag_attrs, the other readings _hidden_rules tries)
#     draws on one _Work: WORK_PER_CHAR units for each byte of the body and
#     WORK_FLOOR besides, a character stepped through in Python costing a
#     unit and one str.find runs over 1/_FIND_SHARE of one. A document that
#     runs out is refused (None: the page is aborted, not drawn): the first
#     shape at 200 KB in 0.2 to 0.4 s, by its spelling. Ordinary pages spend
#     well under it, though what was measured is no bound: this site's own
#     640 KB index.html with a rules block put in, 0.07 units a byte; a 5 MB
#     page of 250,000 tags and a rules block, 1.2; pages mostly of script
#     tags with several attributes each, or with long ones, 2.3 to 2.8
#     (review round 8).
WORK_PER_CHAR = 8
WORK_FLOOR = 1 << 20
_FIND_SHARE = 64


class _OutOfWork(Exception):
    """A document's reading ran past its budget (_Work): it is refused - not
    handed to the browser. The rules reader gives None for it
    (_body_without_rules); a title reading raises it to _looked_at, which
    aborts the answer (title_challenge_in: a challenge title read before it
    ran out is refused as one first). No host is refused for it: the site
    said nothing, the crawler's reading gave up."""


class _Work:
    """What one document's reading may still spend (above)."""
    __slots__ = ("left",)

    def __init__(self, size: int):
        self.left = WORK_FLOOR + WORK_PER_CHAR * size

    def step(self, units: int) -> None:
        self.left -= units
        if self.left < 0:
            raise _OutOfWork


def _find(text: str, what: str, i: int, work: _Work) -> int:
    """text.find(what, i), its run over the text charged to `work`."""
    k = text.find(what, i)
    work.step(((len(text) if k < 0 else k) - i) // _FIND_SHARE + 1)
    return k


def _tag_attrs(text: str, i: int, work: _Work) -> tuple:
    """_read_attrs (below), what it stepped through charged to `work`."""
    attrs, end = _read_attrs(text, i)
    work.step((len(text) if end < 0 else end) - i + 1)
    return attrs, end


def _read_attrs(text: str, i: int) -> tuple:
    """A tag's attributes, read from text[i] (just past its name) as the HTML
    tokenizer reads them: (attrs, end) - attrs a list of (name, value, start,
    stop), start:stop the value's place in text inside any quotes (start -1
    where the attribute has no value); end just past the tag's '>', or -1
    where the text ends inside the tag."""
    n, attrs = len(text), []
    while True:
        while i < n and (text[i] in _TAG_WS or text[i] == "/"):
            if text[i] == "/" and i + 1 < n and text[i + 1] == ">":
                return attrs, i + 2
            i += 1
        if i >= n:
            return attrs, -1
        if text[i] == ">":
            return attrs, i + 1
        start = i
        i += 1                                     # (a name may begin with '=')
        while i < n and text[i] not in _TAG_WS + "/>=":
            i += 1
        name = text[start:i].translate(_ASCII_LOWER)
        while i < n and text[i] in _TAG_WS:
            i += 1
        if i >= n or text[i] != "=":
            attrs.append((name, "", -1, -1))
            continue
        i += 1
        while i < n and text[i] in _TAG_WS:
            i += 1
        if i >= n:
            attrs.append((name, "", -1, -1))
            return attrs, -1
        if text[i] in "\"'":
            close = text.find(text[i], i + 1)
            stop = n if close < 0 else close
            attrs.append((name, text[i + 1:stop], i + 1, stop))
            if close < 0:
                return attrs, -1
            i = close + 1
            continue
        if text[i] == ">":
            attrs.append((name, "", -1, -1))
            return attrs, i + 1
        start = i
        while i < n and text[i] not in _TAG_WS + ">":
            i += 1
        attrs.append((name, text[start:i], start, i))


# (review round 15's verifier, 2026-12-27: html.unescape raises ValueError on a decimal character reference
# of more than 4,300 digits, int()'s limit, and it came out of title_challenge_in and _looked_at)
_DECIMAL_REF = re.compile(r"&#([0-9]+)")


def _decimal_digits(digits: str) -> str:
    """A decimal reference's digits as int() reads them, whatever their
    number: its leading zeros dropped (MEASURED 2026-12-27 in an offline
    Chromium: "&#" and 5,000 zeros, then "74;", read as "J" - in HTML, in
    XHTML and in an entity's value) and, eight digits or more being past
    U+10FFFF, 1114112 for one of eight or more (Chromium's U+FFFD, as
    html.unescape reads any reference past U+10FFFF)."""
    digits = digits.lstrip("0") or "0"
    return digits if len(digits) < 8 else "1114112"


_REF_STEP = 6                                      # (_unescape: each '&' html.unescape passes, a call in Python)
# (review round 16's verifier, 2026-12-27: _first_title's loop had charged a '<' it passed one unit, its
# _find's, for about 0.34 us of Python - ten times what a unit stands for - so a 64 KB body naming every
# charset, its bytes 0x80 to 0xFF and then '<' to its end, spent the whole budget in its 33 views in 0.52 s,
# and with '<1' 0.38 s, handed over; MEASURED 2026-12-28 here, a pass of that loop costs about 0.4 us, and a
# start or end tag's reading, each of its attributes and a comment's, about as much again: each is charged _LT_STEP,
# and each pass of the other loops over markup or bytes one at a time in Python, _meta_labels' and
# _iso2022jp_decoded's, the same)
_LT_STEP = 10


def _unescape(text: str, work: "_Work | None" = None) -> str:
    """html.unescape(text), a decimal character reference too long for
    int() read by its value as Chromium reads it (_decimal_digits), and
    each character and each '&' it passes charged to `work` where one is
    given (review round 15: html.unescape reads each '&' in Python, about
    six units' time, so a title of '&a' read in each of the 35 encodings a
    page named, or an entity of '&a' read at each use in an open title,
    had taken 110 to 160 ms charged a unit a character)."""
    import html as _html
    if work is not None:
        work.step(len(text) + _REF_STEP * text.count("&"))
    try:
        return _html.unescape(text)
    except ValueError:
        return _html.unescape(_DECIMAL_REF.sub(lambda m: "&#" + _decimal_digits(m.group(1)), text))


# (review round 16's verifier, 2026-12-27: in XML a character reference is the character it names - MEASURED
# that day, an offline Chromium titled an XHTML page "Just a moment&#x9A;" and "Just a moment&#154;" by U+009A,
# a control, and "Checking your browser&#x83;x" by U+0083 - and html.unescape reads &#x80; to &#x9F; by HTML's
# table, windows-1252's letters among them, so those pages were handed over; "&#X9A;" titled it "", an
# uppercase X being no reference to XML)
_XML_C1_REF = re.compile(r"&#(?:x0*([89][0-9a-fA-F])|0*(12[89]|1[3-5][0-9]));")


def _xml_unescape(text: str, work: "_Work | None" = None) -> str:
    """_unescape(text, work) as an XML title's text is decoded: a reference
    to U+0080 to U+009F (hex or decimal) read as that character, a C1 control,
    as XML reads it (above), not by HTML's table; each such reference charged
    as an '&' is."""
    if "&#" in text:
        if work is not None:
            work.step(len(text) // _FIND_SHARE + 1)
        text, count = _XML_C1_REF.subn(lambda m: chr(int(m.group(1), 16) if m.group(1) else int(m.group(2))), text)
        if work is not None:
            work.step(_REF_STEP * count)
    return _unescape(text, work)


def _is_rules(value: str, xml: bool = False) -> bool:
    """A type attribute's value a browser could read as speculation rules:
    the word in any case, padded, or spelt with character references - and,
    in XML, any value with an entity reference in it."""
    if xml and "&" in value:
        return True
    return _unescape(value).strip().translate(_ASCII_LOWER) == "speculationrules"


def _script_close(text: str, i: int, work: _Work):
    """(start, stop) of the end tag closing a script element whose text
    begins at text[i], read through the script's own <!-- --> escapes as the
    tokenizer reads them (a </script> inside <!-- <script> ... --> does not
    close it); None where the text ends first."""
    state = 0                                      # 0 script data, 1 escaped, 2 double escaped
    dash = (0, -2)                                 # (where '-->' was looked for from, where it was)
    while True:
        lt = _find(text, "<", i, work)
        if state == 0:
            if lt < 0:
                return None
            if text.startswith("</", lt) and _named(text, lt + 2, "script"):
                stop = _tag_attrs(text, lt + 8, work)[1]
                return None if stop < 0 else (lt, stop)
            if text.startswith("<!--", lt):
                state, i = 1, lt + 2               # (its own dashes count toward a closing -->)
            else:
                i = lt + 1
            continue
        # ('-->' is looked for again only once the last one found is passed: looking from every '<'
        # of an escape to the end of the text was quadratic - review round 7, the second shape above)
        if not (i >= dash[0] and (dash[1] == -1 or dash[1] >= i)):
            dash = (i, _find(text, "-->", i, work))
        out = dash[1]
        if lt < 0 and out < 0:
            return None
        if out >= 0 and (lt < 0 or out < lt):
            state, i = 0, out + 3
            continue
        if text.startswith("</", lt) and _named(text, lt + 2, "script"):
            if state == 1:
                stop = _tag_attrs(text, lt + 8, work)[1]
                return None if stop < 0 else (lt, stop)
            state, i = 1, lt + 9
            continue
        if state == 1 and _named(text, lt + 1, "script"):
            state, i = 2, lt + 8
            continue
        i = lt + 1


def _rawtext_close(text: str, i: int, name: str, work: _Work) -> int:
    """Just past the end tag closing a style, title (and the like) element
    whose text begins at text[i]; -1 where the text ends first."""
    while True:
        lt = _find(text, "</", i, work)
        if lt < 0:
            return -1
        if _named(text, lt + 2, name):
            return _tag_attrs(text, lt + 2 + len(name), work)[1]
        i = lt + 2


def _rules_blocks(text: str, work: _Work) -> list:
    """(start, stop) of each script element in an HTML body whose type is
    speculation rules, start tag to end tag, read as the tokenizer reads the
    body. Where the reading is in doubt (where a comment or a CDATA section
    ends) the longer reading is taken and what it covers skipped, so a block
    is never invented here - _quiet_in_place answers for any missed."""
    out, i, n = [], 0, len(text)
    bang = (0, -2)                                 # (where '--!>' was looked for from, where it was)
    dash = (0, -2)                                 # (and '-->' the same)
    while True:
        lt = _find(text, "<", i, work)
        if lt < 0 or lt + 1 >= n:
            return out
        nxt = text[lt + 1]
        if text.startswith("<!--", lt):
            # (a comment's other ending, '--!>', is looked for again only once the last one found is
            # passed: most pages have none, and looking from every comment to the end was quadratic;
            # and so is '-->' (2026-12-26, review round 8: comments that all end '--!>', with no '-->'
            # after them, had it looked for to the end at every one, and the page was refused))
            if not (lt + 4 >= bang[0] and (bang[1] == -1 or bang[1] >= lt + 4)):
                bang = (lt + 4, _find(text, "--!>", lt + 4, work))
            if not (lt + 2 >= dash[0] and (dash[1] == -1 or dash[1] >= lt + 2)):
                dash = (lt + 2, _find(text, "-->", lt + 2, work))
            ends = [k + 3 for k in (dash[1],) if k >= 0] + [k + 4 for k in (bang[1],) if k >= 0]
            if not ends:
                return out
            i = min(ends)
            continue
        if nxt in "!?":
            if text.startswith("<![CDATA[", lt):
                k = _find(text, "]]>", lt + 9, work)
                i = -1 if k < 0 else k + 3
            else:
                k = _find(text, ">", lt + 2, work)
                i = -1 if k < 0 else k + 1
            if i < 0:
                return out
            continue
        if nxt == "/":
            if lt + 2 < n and text[lt + 2].isascii() and text[lt + 2].isalpha():
                k = lt + 2
                while k < n and text[k] not in _TAG_WS + "/>":
                    k += 1
                work.step(k - lt)
                i = _tag_attrs(text, k, work)[1]
            else:
                k = _find(text, ">", lt + 2, work)
                i = -1 if k < 0 else k + 1
            if i < 0:
                return out
            continue
        if not (nxt.isascii() and nxt.isalpha()):
            i = lt + 1
            continue
        k = lt + 1
        while k < n and text[k] not in _TAG_WS + "/>":
            k += 1
        work.step(k - lt)
        name = text[lt + 1:k].translate(_ASCII_LOWER)
        attrs, end = _tag_attrs(text, k, work)
        if end < 0:
            return out
        if name == "script":
            close = _script_close(text, end, work)
            if close is None:
                return out
            first = next((v for a, v, _s, _t in attrs if a == "type"), None)
            if first is not None and _is_rules(first):
                out.append((lt, close[1]))
            i = close[1]
        elif name in _RAWTEXT:
            i = _rawtext_close(text, end, name, work)
            if i < 0:
                return out
        elif name == "plaintext":
            return out
        else:
            i = end


def _quiet_in_place(text: str, xml: bool, work: _Work) -> tuple:
    """(text, how many): every type attribute that could read as speculation
    rules, on anything that could be a script start tag wherever it stands,
    given QUIET_RULES_TYPE in place (inside its quotes, if it had them)."""
    spans = []
    work.step(len(text) // _FIND_SHARE + 1)
    for m in (_XML_SCRIPT_TAG if xml else _SCRIPT_TAG).finditer(text):
        for name, value, start, stop in _tag_attrs(text, m.end(), work)[0]:
            if (name.rsplit(":", 1)[-1] if xml else name) == "type" and start >= 0 and _is_rules(value, xml):
                spans.append((start, stop))
    if not spans:
        return text, 0
    merged = []
    for start, stop in sorted(spans):              # (a start tag inside another's value: one stretch)
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(stop, merged[-1][1]))
        else:
            merged.append((start, stop))
    out, last = [], 0
    for start, stop in merged:
        out += [text[last:start], QUIET_RULES_TYPE]
        last = stop
    out.append(text[last:])
    return "".join(out), len(merged)


def _text_without_rules(text: str, kind: str, work: _Work):
    """A markup body's text with its speculation rules taken out (above), the
    same object where there were none; None where they would not come out."""
    xml = kind == "xml"
    if not _quiet_in_place(text, xml, work)[1]:
        return text
    if not xml:
        blocks = _rules_blocks(text, work)
        if blocks:
            kept, last = [], 0
            for start, stop in blocks:
                kept.append(text[last:start])
                last = stop
            kept.append(text[last:])
            text = "".join(kept)
    for _ in range(3):
        text, found = _quiet_in_place(text, xml, work)
        if not found:
            return text
    return None


# (2026-12-26, "comply with cloudflare"; review round 7: a page under another
# of the Encoding Standard's UTF-16 labels, read byte for byte, was refused
# where it could be cleaned) every label the Encoding Standard gives UTF-16LE
# and UTF-16BE
_UTF16LE_LABELS = frozenset({"csunicode", "iso-10646-ucs-2", "ucs-2", "unicode", "unicodefeff", "utf-16",
                             "utf-16le"})
_UTF16BE_LABELS = frozenset({"unicodefffe", "utf-16be"})


def _codec_of(body: bytes, charset: str) -> tuple:
    """(codec, bytes to keep as they are) a browser would read the body with,
    as far as a tag's letters go: a byte-order mark first, then the charset.
    Every other encoding a browser reads keeps those letters one ASCII byte
    each, so it is read byte for byte (latin-1)."""
    if body.startswith(b"\xff\xfe"):
        return "utf-16-le", 2
    if body.startswith(b"\xfe\xff"):
        return "utf-16-be", 2
    if body.startswith(b"\xef\xbb\xbf"):
        return "latin-1", 0
    if charset in _UTF16LE_LABELS:
        return "utf-16-le", 0
    if charset in _UTF16BE_LABELS:
        return "utf-16-be", 0
    if charset in ("iso-2022-jp", "csiso2022jp"):
        return "iso2022_jp", 0
    return "latin-1", 0


def _body_without_rules(body: bytes, kind: str, charset: str):
    """The body with its speculation rules taken out (the same object where
    there were none), or None where it must be refused - its rules would not
    come out, or its reading ran past its budget (_Work, above)."""
    codec, keep = _codec_of(body, charset)
    head, rest, odd = body[:keep], body[keep:], b""
    if codec.startswith("utf-16") and len(rest) % 2:
        rest, odd = rest[:-1], rest[-1:]
    errors = "surrogatepass" if codec.startswith("utf-16") else "replace"
    text = rest.decode(codec, errors)
    work = _Work(len(body))
    try:
        new = _text_without_rules(text, kind, work)
        if new is None:
            return None
        out = body if new is text else head + new.encode(codec, errors) + odd
        return None if _hidden_rules(out, codec, kind == "xml", work) else out
    except _OutOfWork:
        return None


_ESCAPES = re.compile(rb"\x1b(?:\([BJI]|\$[@B])")


def _hidden_rules(out: bytes, codec: str, xml: bool, work: _Work) -> bool:
    """Rules another reading of the body would show that ours did not: a
    page can be read as ISO-2022-JP (by a meta tag, or sniffed), whose
    escapes can split a tag that the byte-for-byte reading then misses; and
    an XML page can be read as UTF-16 with no byte-order mark."""
    views = []
    if b"\x1b" in out:
        views.append(_ESCAPES.sub(b"", out).decode("latin-1"))
    for alt, mark in (("utf-16-le", b"<\x00"), ("utf-16-be", b"\x00<")):
        if codec != alt and mark in out:
            views.append(out[:len(out) // 2 * 2].decode(alt, "replace"))
    return any(_quiet_in_place(view, xml, work)[1] for view in views)


def without_speculation_rules(headers: dict, body):
    """A document's answer with its speculation rules taken out (above):
    (headers, body) - `headers` a dict as Playwright gives a response's,
    `body` bytes or None (not read) - the same objects back where there was
    nothing to take out, Content-Length dropped where the body changed; or
    None where the document must be refused."""
    kept = {k: v for k, v in headers.items() if str(k).lower() != SPECULATION_HEADER}
    if len(kept) == len(headers):
        kept = headers
    if not body:
        return kept, body
    ctype = next((v for k, v in headers.items() if str(k).lower() == "content-type"), "")
    kind, charset = _markup_kind(ctype)
    if kind is None:
        return kept, body
    new = _body_without_rules(bytes(body), kind, charset)
    if new is None:
        return None
    if new == body:
        return kept, body
    return {k: v for k, v in kept.items() if str(k).lower() != "content-length"}, new


def _is_document(route) -> bool:
    return (getattr(getattr(route, "request", None), "resource_type", "") or "") == "document"


def _needs_body(resp) -> bool:
    """A document answer is read only where its rules may be in it: a markup
    body, or a header to drop (the answer is then handed over whole)."""
    try:
        headers = {str(k).lower(): v for k, v in dict(getattr(resp, "headers", None) or {}).items()}
    except Exception:                              # noqa: BLE001 - no headers to read
        return False
    return SPECULATION_HEADER in headers or _markup_kind(headers.get("content-type", ""))[0] is not None


def _rules_out(resp, body) -> tuple:
    """What pass_through does with a document's answer: ("fulfill", resp) as
    it came, ("rewritten", resp, headers, body) or ("abort", why)."""
    try:
        headers = dict(getattr(resp, "headers", None) or {})
    except Exception:                              # noqa: BLE001
        headers = {}
    got = without_speculation_rules(headers, body)
    if got is None:
        return ("abort", "blockedbyclient")
    kept, new = got
    if kept is headers and new is body:
        return ("fulfill", resp)
    if new is None and not kept:                   # (Playwright would hand the old headers back)
        return ("abort", "blockedbyclient")
    return ("rewritten", resp, kept, new)


# A CHALLENGE IS NEVER HANDED TO THE BROWSER (2026-12-26, the owner's "comply
# with cloudflare"). A browser saw a challenge only by its status and headers
# (note_refusal, once the browser had the answer) or by its title once drawn
# (CHALLENGE_TITLE), so a challenge page served as a 200 - Sucuri's, whose
# script sets a cookie and loads the page again - ran its script, and the
# browser asked the site again by itself, passing the challenge for us. Now,
# before the route hands the browser a DOCUMENT (the page itself, or a frame)
# or the answer to an XHR or fetch whose content type is HTML, the answer's
# status, headers and first CHALLENGE_SNIFF bytes (ats's) are read by
# robots.challenge, the one rule every plain read uses (a cf-mitigated or AWS
# WAF header, SiteGround's SG-Captcha header or sgcaptcha, a known challenge
# page: Cloudflare's, Imperva's, PerimeterX's, DataDome's, Sucuri's,
# DDoS-Guard's), and - since review round 10 - the same bytes for its title
# (title_challenge_in, below). A challenge is aborted, never fulfilled: its
# host is written down as refusing the page (`refused`) and refused for the
# run (note_run_refusal), and pass_through returns why, so a reader whose own
# page it was raises a refusal, not "did not load" (_drawn, find_site_boards'
# session, render_floor, discover_js: top_document, page_refused). Any other
# XHR or fetch is read by its status and headers alone. A SCRIPT'S BODY IS
# NEVER READ FOR IT: DataDome's and PerimeterX's own client scripts carry
# their markers on ordinary pages. pass_through_async does the reading itself
# on the event loop and the rest of the look (_looked_at: the challenge test,
# the speculation rules) off it.
def _sniff() -> int:
    """How much of an answer's body is read for a challenge: ats.CHALLENGE_SNIFF."""
    try:
        return int(_ats().CHALLENGE_SNIFF)
    except Exception:                              # noqa: BLE001 - the same 64 KB robots.challenge reads
        return 65536


def _html_answer(resp) -> bool:
    """The answer says it is an HTML page (text/html or XHTML)."""
    try:
        ctype = next((str(v) for k, v in dict(getattr(resp, "headers", None) or {}).items()
                      if str(k).lower() == "content-type"), "")
    except Exception:                              # noqa: BLE001 - no headers to read
        return False
    return bool(_types_of(ctype) & {"text/html", "application/xhtml+xml"})   # (each type both ways: _types_of)


def _looks_into(route, resp):
    """What pass_through reads of an answer before the browser has it: True,
    its status, headers and body (a document whose rules may be in its body,
    _needs_body; an XHR's or fetch's HTML answer); False, its status and
    headers (any other document, XHR or fetch); None, nothing (a script, a
    stylesheet, a picture and the rest are handed over as they came)."""
    kind = getattr(getattr(route, "request", None), "resource_type", "") or ""
    if kind == "document":
        return _needs_body(resp)
    if kind in ("xhr", "fetch"):
        return _html_answer(resp)
    return None


def challenge_in(resp, body=None) -> str:
    """Why an answer the route fetched is a challenge, in refused_answer's
    words ("a Cloudflare challenge (cf-mitigated: ...)", "HTTP 200: a
    challenge (a known challenge page)"), or "": robots.challenge of its
    status, its headers and the first CHALLENGE_SNIFF bytes of `body` (bytes,
    or None where it was not read)."""
    try:
        status = int(getattr(resp, "status", 0) or 0)
    except (TypeError, ValueError):
        status = 0
    try:
        headers = {str(k).lower(): str(v) for k, v in dict(getattr(resp, "headers", None) or {}).items()}
    except Exception:                              # noqa: BLE001 - no headers to read
        headers = {}
    text = ""
    if isinstance(body, (bytes, bytearray)) and body:
        text = bytes(body[:_sniff()]).decode("utf-8", errors="replace")
    elif isinstance(body, str):
        text = body[:_sniff()]
    said = _robots().challenge(status, headers, text)
    if not said:
        return ""
    return f"a Cloudflare challenge ({said})" if said.startswith("cf-mitigated") \
        else f"HTTP {status}: a challenge ({said})"


# A CHALLENGE KNOWN BY ITS TITLE IS NOT HANDED TO THE BROWSER EITHER
# (2026-12-26, "comply with cloudflare"; review round 10). Some challenges
# are told only by their title (CHALLENGE_TITLE: "Just a moment...",
# "Checking your browser...", "Please wait | Cloudflare"), which
# robots.challenge does not count (robots.py says why), and the title was
# tested only once the page was drawn (challenged(), challenge_seen()):
# after the challenge's script had run and asked the site again, so one
# that passed itself was read and its host never refused. MEASURED that
# day, offline: a page titled "Just a moment..." whose script asked the
# site once more was refused only after that request reached the site, and
# one whose script set a cookie and loaded the page again was read, its
# host not refused. Now every markup answer the challenge test above reads
# the body of (a document, a frame's, an XHR's or fetch's HTML answer) has
# its title read from the same first CHALLENGE_SNIFF bytes: the text of its
# first title element as the tokenizer reads the body (_first_title), its
# character references decoded and its ASCII whitespace collapsed, as
# document.title gives it. A title CHALLENGE_TITLE matches is a challenge:
# aborted, its host refused as a body marker's is. The bytes are read as
# the answer names them (a byte-order mark, a UTF-16 or ISO-2022-JP
# charset), else as UTF-8, and where they hold ISO-2022-JP's escapes,
# without them as well. SINCE REVIEW ROUND 11 (2026-12-26), as Chromium
# reads a title: in HTML a title inside a template element is passed over
# (a template's content is not the page's), template start and end tags
# counted, until the first svg or math start tag (a template inside those
# is theirs, closed with them; from that tag on every title is read as the
# page's, as before); in XML (XHTML) a CDATA section inside the title is
# its text, as written, not decoded, and an end tag inside one ends
# nothing; and where the body runs past those bytes, a title whose end
# tag is not within them is not read - MEASURED that day: a page whose
# 64 KB cut fell inside "Just a moment of your time - Careers at Acme",
# after "Just a moment", was refused, though Chromium's title was the whole
# (a body that ends inside its title is read to its end, as Chromium reads
# it). READ OTHERWISE THAN CHROMIUM DOES: an inline SVG's or MathML's
# markup is read as the page's own, so a title of theirs before the
# page's is taken for it, and from their first start tag on so is a title
# inside a template; in XHTML a title in any namespace, and one inside a
# template, is taken for the page's, and a comment, a processing
# instruction, an element or an entity of the page's own DTD inside the
# title is read as written - and, since review round 14, as Chromium
# takes the title's text too (MEASURED 2026-12-27, below
# _every_xml_title: _xml_title_texts); in HTML a title inside a frameset
# is taken for the page's, though Chromium then gives the page no title at all (it can
# only refuse a page: closed); and in XHTML a title spelt in capitals
# (<TITLE>) is taken for it, though it is not Chromium's title element -
# alone, closed the same way, and before the page's own title it passes
# that title over, as a title in another namespace does; and a charset's
# bytes, where Python's codec and the Encoding Standard's decoder part, as
# the codec reads them (_web_decoded: MEASURED 2026-12-27 with every lead
# byte and every next byte, each such character a letter or a mark to the
# Standard and a mark or U+FFFD here - the strict direction; but GB 18030's
# two characters the two read the other way round, read as the Standard
# reads them, and ISO-2022-JP, read as the Standard's decoder and as
# Chromium's read it, _iso2022jp_decoded: review round 15 had MEASURED
# twenty of its escapes and errors and found none a title only Chromium's
# reading took for a challenge's, and review round 16's verifier found 37
# that were; MEASURED 2026-12-28, 149,216 inputs Chromium's TextDecoder read
# as _iso2022jp_decoded does). SO IN XHTML EVERY
# TITLE IS TESTED (2026-12-27, review round 12's verifier): title_challenge_in
# reads each title element in those bytes, in any case and namespace
# (_every_xml_title), so a challenge's title so passed over is refused
# before the browser is given the page, not found once it is drawn - and
# in an XML body that is not XHTML too (an Atom or RSS feed opened as a
# page is refused by an entry's title, though Chromium gives it no title:
# the strict direction). A reading of the titles that runs past its budget
# hands the browser nothing (_OutOfWork, review round 13's verifiers).
# MEASURED 2026-12-27 in an offline Chromium (every page answered from a
# table): a frameset's "Just a moment..." and a lone <TITLE>Just a
# moment...</TITLE> gave the page no title, and <TITLE>Careers</TITLE>
# before <title>Just a moment...</title> gave it "Just a moment...", which
# _first_title reads as "Careers" and _every_xml_title refuses. AND SINCE
# REVIEW ROUND 14 (2026-12-27, its verifier and its lead; each page below an
# offline Chromium titled "Just a moment..." that day - "Just a moment" and
# an ellipsis, U+2026, for the two charsets - where the route had handed it
# over): each XML title read as written runs only to its end tag or the next
# title start, whichever comes first, so one pass reads them all (40
# '<title>' literals in a script's CDATA had each been read to the end of
# the text, and the honest page aborted); a title's prefix is any name but
# XML's whitespace and delimiters (one holding U+1680, a name character, had
# been read by no reading); each title is also read as Chromium takes its
# text (_xml_title_texts, above it) with the page's own entities where it
# uses them, and every general entity the internal subset declares is read
# for titles, its value's character references decoded (a title element
# "&#60;title>..." builds had no title start in the text); and the bytes are
# read as each charset the answer names (a Shift_JIS or Big5 ellipsis, two
# bytes, read as UTF-8 had ended in a letter) - since review round 15 by the
# Encoding Standard's labels and as its decoders read them, however many
# are named (_WEB_ENCODINGS, _web_decoded) - and, where they hold '<' and a
# zero byte, as UTF-16 with no byte-order mark, either order
# (title_challenge_in) - every reading of every view on the one budget. AND
# SINCE REVIEW ROUND 16'S VERIFIER (2026-12-27; each page an offline
# Chromium titled a challenge's title where the route had handed it over,
# MEASURED again 2026-12-28): the header's types and its charset are read
# as Chromium reads them (_types_of, _header_charset: "text/html (x)" is
# HTML, and a quoted charset's backslash escapes are read), and every
# charset parameter the header names, every meta tag's charset attribute and
# every "charset=" in its content attribute (the tag's attributes read as
# the tokenizer reads them, a quoted '>' and character references too) is a
# view of its own (_header_labels, _meta_labels: the strict direction); in
# XML a character reference to 0x80 to 0x9F is that C1 control, as Chromium
# reads it, not windows-1252's character (_xml_unescape); and each '<' a
# title reading passes, each tag, attribute and comment it reads, is charged
# what it costs (_LT_STEP: a body of '<' after 35 metas had spent the budget
# in 0.52 s, and with '<1' been handed over). NOT
# READ HERE: a title past those bytes or not ending within them (but for an
# XML title's text as it stood at each node in them, _xml_title_texts:
# MEASURED, a parse error past the bytes leaves Chromium's title so), one in
# a body the route hands over unread, and one only a script sets - that last
# is still found once the page is drawn (challenged()); in an entity's value
# read as written, an entity it refers to (its use in the body is read), and
# a parameter entity's or an external entity's text anywhere (MEASURED:
# Chromium read neither); entities nested past _ENTITY_DEPTH (an _OutOfWork;
# Chromium's parse failed at 60); and a body Chromium decodes by guessing,
# no charset named - MEASURED: an unlabeled Shift_JIS page titled "Just a
# moment" and an ellipsis was decoded so and titled by it, and the route
# reads it as UTF-8 and hands it over.
def _first_title(text: str, xml: bool, work: _Work, cut: bool = False):
    """The text of a markup body's first title element, read as the
    tokenizer reads the body (as _rules_blocks reads it: comments, other
    markup declarations and end tags passed over, and in HTML the text of
    script, style and the like): its start tag in any case and with any
    attributes (in XML any prefix), in HTML one inside a template element
    passed over until an svg or math start tag is met (above), its text read
    by _title_text - "" for an XML <title/>. None where no title starts, or
    where `cut` (`text` is the first bytes of a longer body) and the title
    does not end within `text`."""
    i, n = 0, len(text)
    bang = (0, -2)                                 # (where '--!>' was looked for from, where it was)
    dash = (0, -2)                                 # (and '-->' the same: as _rules_blocks keeps them)
    depth, foreign = 0, False                      # (HTML: templates open; an svg or math start tag met)
    while True:
        lt = _find(text, "<", i, work)
        work.step(_LT_STEP)                        # (the pass itself, a '<' read: _LT_STEP)
        if lt < 0 or lt + 1 >= n:
            return None
        nxt = text[lt + 1]
        if text.startswith("<!--", lt):
            work.step(_LT_STEP)                    # (a comment's reading: _LT_STEP)
            if not xml and not (lt + 4 >= bang[0] and (bang[1] == -1 or bang[1] >= lt + 4)):
                bang = (lt + 4, _find(text, "--!>", lt + 4, work))
            if not (lt + 2 >= dash[0] and (dash[1] == -1 or dash[1] >= lt + 2)):
                dash = (lt + 2, _find(text, "-->", lt + 2, work))
            ends = [k + 3 for k in (dash[1],) if k >= 0] + [k + 4 for k in (bang[1],) if k >= 0 and not xml]
            if not ends:
                return None
            i = min(ends)
            continue
        if nxt in "!?":
            if xml and text.startswith("<![CDATA[", lt):
                k = _find(text, "]]>", lt + 9, work)
                i = -1 if k < 0 else k + 3
            elif xml and nxt == "?":
                k = _find(text, "?>", lt + 2, work)
                i = -1 if k < 0 else k + 2
            else:                                  # (in HTML a CDATA section is a bogus comment)
                k = _find(text, ">", lt + 2, work)
                i = -1 if k < 0 else k + 1
            if i < 0:
                return None
            continue
        if nxt == "/":
            if lt + 2 < n and text[lt + 2].isascii() and text[lt + 2].isalpha():
                k = lt + 2
                while k < n and text[k] not in _TAG_WS + "/>":
                    k += 1
                work.step(k - lt)
                if depth and not xml and text[lt + 2:k].translate(_ASCII_LOWER) == "template":
                    depth -= 1
                attrs, i = _tag_attrs(text, k, work)
                work.step(_LT_STEP * (len(attrs) + 1))   # (the tag, and each attribute: _LT_STEP)
            else:
                k = _find(text, ">", lt + 2, work)
                i = -1 if k < 0 else k + 1
            if i < 0:
                return None
            continue
        if not (nxt.isascii() and nxt.isalpha()):
            i = lt + 1
            continue
        k = lt + 1
        while k < n and text[k] not in _TAG_WS + "/>":
            k += 1
        work.step(k - lt)
        name = text[lt + 1:k].translate(_ASCII_LOWER)
        attrs, end = _tag_attrs(text, k, work)
        work.step(_LT_STEP * (len(attrs) + 1))       # (the tag, and each attribute: _LT_STEP)
        if end < 0:
            return None
        if (name.rsplit(":", 1)[-1] if xml else name) == "title" and (xml or foreign or not depth):
            if xml and text.startswith("/>", end - 2):
                return ""
            return _title_text(text, end, name, xml, cut, work)
        if xml:
            i = end
        elif name == "script":
            close = _script_close(text, end, work)
            if close is None:
                return None
            i = close[1]
        elif name in _RAWTEXT:                     # (a title inside a template too: passed over)
            i = _rawtext_close(text, end, name, work)
            if i < 0:
                return None
        elif name == "plaintext":
            return None
        else:
            if name == "template":
                depth += 1
            elif name in ("svg", "math"):
                foreign = True
            i = end


def _find_before(text: str, what: str, i: int, stop: int, work: _Work) -> int:
    """text.find(what, i, stop) - `what` wholly before `stop` - its run over the text charged to `work`
    as _find's is."""
    k = text.find(what, i, stop)
    work.step(max(0, (stop if k < 0 else k) - i) // _FIND_SHARE + 1)
    return k


def _title_text(text: str, end: int, name: str, xml: bool, cut: bool, work: _Work, memo=None, limit=None):
    """The text of the title element whose start tag `name` ends at
    text[end], as document.title takes it before its whitespace is
    collapsed: its character references decoded (_unescape) and, in
    XML, each CDATA section in it as written (an end tag inside one ends
    nothing; one the text ends in is no text). It runs to the first end tag
    `name` spells, or where there is none to the end of `text`; None where
    `cut` (`text` is the first bytes of a longer body) and that end tag, or
    the end of a CDATA section in it, is not within `text`. ALL OF IT
    CHARGED TO `work` (review round 13's verifiers, 2026-12-27): each pass of
    its loop, and each character it decodes - an unclosed title's text runs
    to the end of `text`, and _every_xml_title reads one a title start, so
    a crafted 64 KB XHTML body cost seconds uncharged. `memo` (a dict one
    reading shares, _every_xml_title's) keeps where the next CDATA section
    starts and where the next ']]>' is, so each is looked for once a scan,
    not again from every title - a page of thousands of icon titles reads in
    milliseconds. AND IT STOPS AT `limit` (review round 14's verifier,
    2026-12-27: _every_xml_title's, where the next title start is) where no
    end tag comes before it: the text as written up to there, a CDATA section
    the limit falls in included to it - an unclosed title had been read to
    the end of `text` once each, so 40 '<title>' literals in a page's script
    ran the reading out and an honest page was aborted. The text so cut ends
    just before a '<' that a title's name follows, a letter, which only
    CHALLENGE_TITLE's "checking your browser" may hold, and that one is told
    by the title's first words, so whatever the whole text matches this
    matches too (a CDATA section that never ends is still no text: the
    whole's reading)."""
    stop_at = len(text) if limit is None else limit

    def decoded(a: int, b: int) -> str:
        return _xml_unescape(text[a:b], work) if xml else _unescape(text[a:b], work)

    def memoized(what: str, i: int) -> int:
        """_find(text, what, i), from `memo` where it holds the answer: the first `what` at or past i."""
        if memo is None:
            return _find(text, what, i, work)
        since, at_ = memo.get(what, (None, -1))
        if since is not None and since <= i and (at_ < 0 or at_ >= i):
            return at_                             # (none from `since` on, or the first is past i)
        k = _find(text, what, i, work)
        memo[what] = (i, k)
        return k
    parts, seg, at = [], end, end
    data = memoized("<![CDATA[", end) if xml else -1
    close = _find_before(text, "</", at, stop_at, work)
    while True:
        work.step(32)
        if 0 <= data < stop_at and (close < 0 or data < close):
            stop = memoized("]]>", data + 9)
            if stop < 0:
                return None if cut else "".join(parts) + decoded(seg, data)
            if stop >= stop_at:                    # (the next title start is inside this section)
                return "".join(parts) + decoded(seg, data) + text[data + 9:stop_at]
            parts += [decoded(seg, data), text[data + 9:stop]]
            seg = at = stop + 3
            data = memoized("<![CDATA[", at)
            if 0 <= close < at:                    # (a '</' inside the section ends nothing)
                close = _find_before(text, "</", at, stop_at, work)
            continue
        if close < 0:
            if stop_at < len(text):                # (a title start comes first: as written to it)
                return "".join(parts) + decoded(seg, stop_at)
            return None if cut else "".join(parts) + decoded(seg, len(text))
        if _named(text, close + 2, name):
            return "".join(parts) + decoded(seg, close)
        at = close + 2
        close = _find_before(text, "</", at, stop_at, work)


# (a prefix is any name but XML's own whitespace and delimiters - review round 14's verifier, 2026-12-27:
# with Unicode's \s, a prefix holding U+1680, a name character to XML 1.0 and libxml2, was never read,
# and an offline Chromium titled such a page by it)
_XML_TITLE_START = re.compile(r"<((?:[^\t\n\r <>/!?:=\"']+:)?title)(?=[\s/>])", re.I)


def _every_xml_title(text: str, cut: bool, work: _Work, out=None) -> list:
    """The text of every title element in an XML (XHTML) body, wherever it
    stands - in a comment or a CDATA section too, the strict direction - in
    any case and with any prefix (above: Chromium takes only the XHTML
    namespace's lower-case <title> for the page's, so a <TITLE> or another
    namespace's title before it passed that title over in _first_title),
    each added to `out` (a list, returned) as it is read, so a reading that
    runs past `work` (_OutOfWork) leaves the titles it had read there. A
    self-closed one is passed over; one whose start tag never ends (an
    unpaired quote in a comment) is passed over too, and the next read
    (review round 13's verifiers: it had ended the scan, so the page's own
    title after it went untested); where `cut`, one whose end tag is not
    within `text` is not read (_title_text). Each is read up to its end tag
    or the next title start after its start tag, whichever comes first
    (_title_text's `limit`, review round 14), so the scan costs a pass of the
    text, not one a title."""
    import bisect
    out = [] if out is None else out
    memo: dict = {}
    found = list(_XML_TITLE_START.finditer(text))
    starts = [m.start() for m in found]
    for m in found:
        work.step(m.end() - m.start())
        end = _tag_attrs(text, m.end(), work)[1]
        if end < 0 or text.startswith("/>", end - 2):
            continue
        k = bisect.bisect_left(starts, end)
        got = _title_text(text, end, m.group(1).translate(_ASCII_LOWER), True, cut, work, memo,
                          starts[k] if k < len(starts) else None)
        if got is not None:
            out.append(got)
    return out


# THE TEXT CHROMIUM TAKES FOR AN XML TITLE, AND THE PAGE'S OWN ENTITIES
# (2026-12-27, "comply with cloudflare"; review round 14). MEASURED that day
# in an offline Chromium (every page answered from a table): an XHTML page's
# document.title is its title element's child text - its own text and CDATA
# children, references decoded; a comment, a processing instruction and a
# nested element (its text with it) left out - so "<title>Just a
# <!---->moment...</title>", "Just a <?x y?>moment...", "Just a
# <b>x</b>moment...", "Just a <b/>moment...", "<title>x</title>Just a
# moment..." and "Just a moment...<b>x</b>" each titled the page "Just a
# moment...", where the title read as written is none; where the parse
# stops in error (a mismatched end tag, a bare '&' or '<', an undefined
# entity), the title is its child text as it stood at the last node before
# the error ("Just a moment...<b></c>xyz", "Just a moment...<b/>xyz</c>",
# "Just a moment...<!---->& xyz": each "Just a moment..."; text right
# before the error is lost: "Just a moment...</b>" gave "") - and so where
# the error is past the route's 64 KB too: "<title>Just a moment...<b/>",
# 70,000 letters, "& z</title>" gave "Just a moment...", and the same with
# no '&', whose first 64 KB are the same bytes, the whole (so a title
# those bytes cut gives its text as it stood at each node in them); an SVG
# document's title is the text of its title's whole subtree as it stood
# when the title's last direct child came ("Just a <b>x</b>moment..." gave
# "Just a xmoment...", "Just a <b>moment...</b>" gave "Just a",
# "<b>Just a moment...</b><!---->" gave "Just a moment...", and
# "<b>Just a moment...</b>" alone ""; an SVG document in error is an error
# page, untitled); and an entity the page's own DTD declares is read where
# it is used, its text and markup, nested to 30 levels ("Just a &m;..."
# with m "moment"; a title element an entity's value builds,
# "&#60;title>Just a moment...&#60;/title>" or "&#x3C;...", and one built
# across two entities: each "Just a moment..."), an entity loop and 60
# levels an error and no title, a parameter entity's declarations and an
# external entity not read. So _xml_title_texts reads an XML body as
# libxml2 does, in one pass: each title element outside comments, CDATA
# sections, processing instructions and the DOCTYPE (a title start in those
# is read as written only, by _every_xml_title), in any case and with any
# prefix, giving its child text as it ends and as it stood at each node in
# it, and a child of the root's subtree text at its last child; the
# internal subset's general entities are read where the body uses them (at
# most _ENTITY_DEPTH deep: deeper is an _OutOfWork), and each one's value,
# its character references decoded, by _every_xml_title as well (a title
# start in it read as written, used or not: the strict direction).
_XML_S = " \t\r\n"
_XML_ENTITY_DECL = re.compile(r"<!ENTITY[ \t\r\n]+(%[ \t\r\n]+)?([^ \t\r\n%&;<>\"'\[\]]+)[ \t\r\n]+"
                              r"(?:\"([^\"]*)\"|'([^']*)')?")
_XML_CHAR_REF = re.compile(r"&#(?:[xX]([0-9a-fA-F]+)|([0-9]+));")
_XML_ENTITY_REF = re.compile(r"&([^ \t\r\n&;<>\"'#]+);")
_XML_PREDEFINED = frozenset({"lt", "gt", "amp", "apos", "quot"})
_ENTITY_DEPTH = 40
_WALK_STEP, _ENTITY_STEP = 16, 64                  # (_xml_title_texts: each pass of its loop and each use of an
#                                                    entity that is text alone; each other entity it reads)


def _xml_char_refs(value: str, work: _Work) -> str:
    """An entity's literal value with its character references decoded, as XML makes its replacement
    text (an entity reference in it is read where the entity is used)."""
    work.step(len(value) + 1)

    def one(m):
        try:
            return chr(int(m.group(1), 16) if m.group(1) else int(_decimal_digits(m.group(2))))
        except (ValueError, OverflowError):
            return m.group(0)
    return _XML_CHAR_REF.sub(one, value)


def _xml_doctype(text: str, i: int, work: _Work) -> tuple:
    """(just past the DOCTYPE declaration at text[i], or -1 where the text
    ends inside it; the general entities its internal subset declares with a
    literal value, name to literal, the first declaration of a name kept), as
    the XML grammar reads it: a quoted literal passed over whole, and in the
    internal subset a comment and a processing instruction too, so neither a
    ']' nor a '>' in any of them ends it."""
    n, k, ents, subset = len(text), i + 9, {}, False
    while k < n:
        work.step(1)
        c = text[k]
        m = _XML_ENTITY_DECL.match(text, k) if subset and text.startswith("<!ENTITY", k) else None
        if m is not None:
            work.step(m.end() - k)
            value = m.group(3) if m.group(3) is not None else m.group(4)
            if m.group(1) is None and value is not None:
                ents.setdefault(m.group(2), value)
            k = m.end()
        elif c in "\"'":
            q = _find(text, c, k + 1, work)
            if q < 0:
                return -1, ents
            k = q + 1
        elif not subset:
            if c == ">":
                return k + 1, ents
            subset = c == "["
            k += 1
        elif c == "]":
            j = k + 1
            while j < n and text[j] in _XML_S:
                j += 1
            work.step(j - k)
            if j < n and text[j] == ">":
                return j + 1, ents
            k = j
        elif text.startswith("<!--", k) or text.startswith("<?", k):
            comment = text[k + 1] == "!"
            q = _find(text, "-->" if comment else "?>", k + 2, work)
            if q < 0:
                return -1, ents
            k = q + (3 if comment else 2)
        else:
            k += 1
    return -1, ents


def _declared_refs(src: str, start: int, ents: dict, work: _Work) -> tuple:
    """(starts, matches) of the references in src[start:] to entities the
    internal subset declares (not XML's own five), found in one pass, each
    match the pass meets charged (review round 15's verifier, 2026-12-27:
    they had been looked for again at each use of an entity, every '&name;'
    passed in Python and charged as a find's run, so a crafted 64 KB body
    took 1.2 to 1.8 s)."""
    work.step(max(0, len(src) - start) // _FIND_SHARE + 1)
    starts, found = [], []
    for m in _XML_ENTITY_REF.finditer(src, start):
        work.step(m.end() - m.start())
        if m.group(1) in ents and m.group(1) not in _XML_PREDEFINED:
            starts.append(m.start())
            found.append(m)
    return starts, found


def _xml_title_texts(text: str, cut: bool, work: _Work, out=None) -> list:
    """Each title element of an XML body as Chromium takes its text (above),
    added to `out` (a list, returned): its child text (an XHTML page's
    document.title) as the title ends, and as it stood at each node that
    came to the title before then (where the document is in error there,
    Chromium's parse stops with the title so far); and for a title that is
    a child of the root element, its subtree's text as it stood when its
    last direct child came (an SVG document's) - in any case and with any
    prefix, nested ones too, an end tag closing the innermost element open.
    Where `cut`, a title the text ends in gives its text as it stood at each
    node in it, not the text it ends with (the whole, not known: MEASURED,
    above); otherwise it is read as far as the text goes. A comment, CDATA
    section, processing instruction or tag the text ends in ends the
    reading. All of it charged to `work`: each pass, each character decoded
    (and each '&', _unescape) or added, each text given. An entity whose
    text holds no '<' and no '&' (its character references decoded:
    "&#160;" for nbsp) is text alone, so its text is added where it is
    used, at a pass's cost, not read as an input of its own (review round
    15's verifier, 2026-12-27: each use had cost about 100 units a reading,
    so an honest XHTML page dense with &nbsp; that named a charset ran its
    budget out and was aborted)."""
    import bisect
    out = [] if out is None else out
    ents: dict = {}                                # (the internal subset's general entities: name to text)
    plain: dict = {}                               # (those whose text is text alone: added where used)
    refs: dict = {}                                # (each other one's references to declared entities)
    inputs = [[text, 0, -1, None, 0]]              # (the body and each entity being read: text, where, next '<',
    #                                                 its references to declared entities, the next of them)
    depth, titles = 0, []                          # (each: depth, child parts, parts so far given, subtree
    #                                                 parts, the subtree parts as at its last child)
    started = doctype = False                      # (a start tag met; a DOCTYPE read)

    def give(got: str) -> None:
        work.step(len(got) + 1)
        out.append(got)

    def node_came(child: bool) -> None:            # (markup at `depth`: the text before it is the title's so far,
        if titles:                                 # and a `child` node of the root's title is its last child)
            t = titles[-1]
            if t[0] == depth and len(t[1]) > t[2]:
                t[2] = len(t[1])
                give("".join(t[1]))
            if child and titles[0][0] == 2 and depth == 2:
                titles[0][4] = len(titles[0][3])

    def add_text(s: str) -> None:
        work.step(len(s) + 1)
        if titles:
            if titles[-1][0] == depth:
                titles[-1][1].append(s)
            if titles[0][0] == 2:
                titles[0][3].append(s)
                if depth == 2:
                    titles[0][4] = len(titles[0][3])

    def decoded(src: str, a: int, b: int) -> str:
        return _xml_unescape(src[a:b], work)

    def ended(t) -> None:
        if len(t[1]) > t[2] or not t[1]:
            give("".join(t[1]))
        if t[0] == 2:
            give("".join(t[3][:t[4]]))
    while inputs:
        work.step(_WALK_STEP)
        top = inputs[-1]
        src, p = top[0], top[1]
        n = len(src)
        if top[2] < p:                             # (where this input's next '<' is: looked for once)
            top[2] = _find(src, "<", p, work)
            if top[2] < 0:
                top[2] = n
        lt = top[2]
        if top[3] is not None and p < lt:          # (an entity the page declares, used in its text)
            starts, found = top[3]
            k, pushed = bisect.bisect_left(starts, p, top[4]), False
            while k < len(starts) and starts[k] < lt:
                ref, k = found[k], k + 1
                if titles:
                    add_text(decoded(src, p, ref.start()))
                p = ref.end()
                if ref.group(1) in plain:          # (text alone: added here, at a pass's cost)
                    work.step(_WALK_STEP)
                    if titles:
                        add_text(plain[ref.group(1)])
                    continue
                if len(inputs) > _ENTITY_DEPTH:
                    raise _OutOfWork
                work.step(_ENTITY_STEP)
                inputs.append([ents[ref.group(1)], 0, -1, refs.get(ref.group(1)), 0])
                pushed = True
                break
            top[1], top[4] = p, k
            if pushed:
                continue
        if titles and p < lt:
            add_text(decoded(src, p, lt))
        if lt + 1 >= n:
            inputs.pop()
            continue
        nxt, i = src[lt + 1], -1
        node_came(nxt != "/")
        if src.startswith("<!--", lt):
            q = _find(src, "-->", lt + 4, work)
            i = -1 if q < 0 else q + 3
        elif src.startswith("<![CDATA[", lt):
            q = _find(src, "]]>", lt + 9, work)
            if q >= 0:
                add_text(src[lt + 9:q])
                i = q + 3
        elif nxt == "?":
            q = _find(src, "?>", lt + 2, work)
            i = -1 if q < 0 else q + 2
        elif nxt == "!":
            if len(inputs) == 1 and not (started or doctype) and src[lt + 2:lt + 9].upper() == "DOCTYPE":
                doctype = True
                i, found = _xml_doctype(src, lt, work)
                for name, value in found.items():
                    ents[name] = _xml_char_refs(value, work)
                    _every_xml_title(ents[name], False, work, out)
                    if "<" not in ents[name] and "&" not in ents[name]:
                        plain[name] = ents[name]
                if ents and i >= 0:                # (each one's references, and the body's, found once)
                    for name, value in ents.items():
                        if name not in plain:
                            refs[name] = _declared_refs(value, 0, ents, work)
                    top[3], top[4] = _declared_refs(src, i, ents, work), 0
            else:
                q = _find(src, ">", lt + 2, work)
                i = -1 if q < 0 else q + 1
        elif nxt == "/":
            k = lt + 2
            while k < n and src[k] not in _TAG_WS + "/>":
                k += 1
            work.step(k - lt)
            i = _tag_attrs(src, k, work)[1]
            if i >= 0:
                if titles and titles[-1][0] == depth:
                    ended(titles.pop())
                depth = max(0, depth - 1)
        elif nxt in _XML_S + "<>=\"'":
            add_text("<")
            i = lt + 1
        else:
            k = lt + 1
            while k < n and src[k] not in _TAG_WS + "/>":
                k += 1
            work.step(k - lt)
            i = _tag_attrs(src, k, work)[1]
            if i >= 0:
                started = True
                if not src.startswith("/>", i - 2):
                    depth += 1
                    if src[lt + 1:k].rsplit(":", 1)[-1].translate(_ASCII_LOWER) == "title":
                        titles.append([depth, [], 0, [], 0])
        if i < 0:                                  # (the text ends inside markup: the reading ends)
            break
        top[1] = i
    if not cut:
        for t in reversed(titles):
            ended(t)
    return out


_ASCII_WS_RUN = re.compile(r"[\t\n\f\r ]+")
# THE ENCODING STANDARD'S LABELS, EACH READ BY THE WIDEST PYTHON CODEC FOR ITS
# ENCODING (review round 15's verifier, 2026-12-27: a label had been read by
# the Python codec of its name, narrower than the Standard's decoder - or by
# none, for x-sjis, windows-31j, cn-big5 and x-gbk - so a page a meta tag or
# its header named gb2312, shift_jis, x-sjis, windows-31j, cn-big5 or x-gbk,
# titled "Just a moment" and a punctuation mark two bytes long, which an
# offline Chromium titled so, was handed over). MEASURED that day in an
# offline Chromium: each label below is one its TextDecoder knows, for that
# encoding, and each other name tried (cp932, cp936, big5hkscs, latin-1,
# utf16 and more) is none; a label is matched with its ASCII whitespace
# stripped, in any ASCII case; and each single-byte decoder read every byte
# as its codec here does but where the codec has no character for it - a C1
# control there, U+FFFD here: to the title test both neither a letter nor a
# space - and KOI8-U's 0xAE and 0xBE, letters there, box drawings here (the
# strict direction). "utf-16" stands for UTF-16's labels, "replacement" for
# the encodings Chromium reads no text in (a page so named had no title),
# and "x-user-defined" for the one whose bytes past ASCII are U+F780 on.
_WEB_ENCODINGS = (
    ("utf-8", "unicode-1-1-utf-8 unicode11utf8 unicode20utf8 utf-8 utf8 x-unicode20utf8"),
    ("cp866", "866 cp866 csibm866 ibm866"),
    ("iso8859_2", "csisolatin2 iso-8859-2 iso-ir-101 iso8859-2 iso88592 iso_8859-2 iso_8859-2:1987 l2 latin2"),
    ("iso8859_3", "csisolatin3 iso-8859-3 iso-ir-109 iso8859-3 iso88593 iso_8859-3 iso_8859-3:1988 l3 latin3"),
    ("iso8859_4", "csisolatin4 iso-8859-4 iso-ir-110 iso8859-4 iso88594 iso_8859-4 iso_8859-4:1988 l4 latin4"),
    ("iso8859_5", "csisolatincyrillic cyrillic iso-8859-5 iso-ir-144 iso8859-5 iso88595 iso_8859-5 "
                  "iso_8859-5:1988"),
    ("iso8859_6", "arabic asmo-708 csiso88596e csiso88596i csisolatinarabic ecma-114 iso-8859-6 iso-8859-6-e "
                  "iso-8859-6-i iso-ir-127 iso8859-6 iso88596 iso_8859-6 iso_8859-6:1987"),
    ("iso8859_7", "csisolatingreek ecma-118 elot_928 greek greek8 iso-8859-7 iso-ir-126 iso8859-7 iso88597 "
                  "iso_8859-7 iso_8859-7:1987 sun_eu_greek"),
    ("iso8859_8", "csiso88598e csisolatinhebrew hebrew iso-8859-8 iso-8859-8-e iso-ir-138 iso8859-8 iso88598 "
                  "iso_8859-8 iso_8859-8:1988 visual csiso88598i iso-8859-8-i logical"),
    ("iso8859_10", "csisolatin6 iso-8859-10 iso-ir-157 iso8859-10 iso885910 l6 latin6"),
    ("iso8859_13", "iso-8859-13 iso8859-13 iso885913"),
    ("iso8859_14", "iso-8859-14 iso8859-14 iso885914"),
    ("iso8859_15", "csisolatin9 iso-8859-15 iso8859-15 iso885915 iso_8859-15 l9"),
    ("iso8859_16", "iso-8859-16"),
    ("koi8_r", "cskoi8r koi koi8 koi8-r koi8_r"),
    ("koi8_u", "koi8-ru koi8-u"),
    ("mac_roman", "csmacintosh mac macintosh x-mac-roman"),
    ("cp874", "dos-874 iso-8859-11 iso8859-11 iso885911 tis-620 windows-874"),
    ("cp1250", "cp1250 windows-1250 x-cp1250"),
    ("cp1251", "cp1251 windows-1251 x-cp1251"),
    ("cp1252", "ansi_x3.4-1968 ascii cp1252 cp819 csisolatin1 ibm819 iso-8859-1 iso-ir-100 iso8859-1 iso88591 "
               "iso_8859-1 iso_8859-1:1987 l1 latin1 us-ascii windows-1252 x-cp1252"),
    ("cp1253", "cp1253 windows-1253 x-cp1253"),
    ("cp1254", "cp1254 csisolatin5 iso-8859-9 iso-ir-148 iso8859-9 iso88599 iso_8859-9 iso_8859-9:1989 l5 "
               "latin5 windows-1254 x-cp1254"),
    ("cp1255", "cp1255 windows-1255 x-cp1255"),
    ("cp1256", "cp1256 windows-1256 x-cp1256"),
    ("cp1257", "cp1257 windows-1257 x-cp1257"),
    ("cp1258", "cp1258 windows-1258 x-cp1258"),
    ("mac_cyrillic", "x-mac-cyrillic x-mac-ukrainian"),
    ("gb18030", "chinese csgb2312 csiso58gb231280 gb2312 gb_2312 gb_2312-80 gbk iso-ir-58 x-gbk gb18030"),
    ("big5hkscs", "big5 big5-hkscs cn-big5 csbig5 x-x-big5"),
    ("euc_jp", "cseucpkdfmtjapanese euc-jp x-euc-jp"),
    ("iso2022_jp_ext", "csiso2022jp iso-2022-jp"),
    ("cp932", "csshiftjis ms932 ms_kanji shift-jis shift_jis sjis windows-31j x-sjis"),
    ("cp949", "cseuckr csksc56011987 euc-kr iso-ir-149 korean ks_c_5601-1987 ks_c_5601-1989 ksc5601 ksc_5601 "
              "windows-949"),
    ("utf-16", "csunicode iso-10646-ucs-2 ucs-2 unicode unicodefeff utf-16 utf-16le unicodefffe utf-16be"),
    ("replacement", "csiso2022kr hz-gb-2312 iso-2022-cn iso-2022-cn-ext iso-2022-kr replacement"),
    ("x-user-defined", "x-user-defined"))
_WEB_LABELS = {label: codec for codec, labels in _WEB_ENCODINGS for label in labels.split()}
_CJK_CODECS = frozenset({"gb18030", "big5hkscs", "euc_jp", "cp932", "cp949"})
_X_USER_DEFINED = "".join(map(chr, range(128))) + "".join(chr(0xF780 + b) for b in range(128))
# A META TAG'S CHARSET AS CHROMIUM READS IT (review round 16's verifier,
# 2026-12-27: each meta tag was read by a pattern that stopped at the tag's
# first '>' and took its first "charset=", so a tag whose quoted value held
# '>' before its charset, one whose content="charset=utf-8" came before its
# charset attribute, and charset="&#115;hift_jis" named no Shift_JIS, and an
# offline Chromium read each such page by it and titled it "Just a moment"
# and an ellipsis - all four handed over). MEASURED that day in an offline
# Chromium 151, a Shift_JIS title under 31 meta tags: a meta tag's attributes
# are the tokenizer's (a quoted value may hold '>', character references in
# a value are decoded, a name in any ASCII case, charset=shift_jis/ is the
# label "shift_jis/" and none); its charset attribute names the page's
# charset (the last of two), before any content attribute; else a content
# attribute does where an http-equiv of content-type stands in the tag, by
# its first "charset", spaces or controls, '=' and spaces or controls, then a
# value quoted (either quote) or to a control, space, quote or ';'; a meta
# tag in a comment or a script's text names nothing. Every one is read here,
# the strict direction: each <meta start in the bytes, wherever it stands
# (inside a comment, a script or another tag's value too), its attributes
# read as the tokenizer reads them (_tag_attrs), every charset attribute and
# every "charset=" in every content attribute, http-equiv or not.
_META_START = re.compile(rb"<[Mm][Ee][Tt][Aa](?=[\t\n\f\r /])")
_CONTENT_CHARSET = re.compile(r"charset[\x00- ]*=[\x00- ]*(?:\"([^\"]*)\"|'([^']*)'|([^\x00- \"';]+))", re.I | re.A)
_XML_DECL_ENCODING = re.compile(rb"<\?xml[^<>]*?encoding[\t\n\r ]*=[\t\n\r ]*[\"']([A-Za-z0-9._:+-]{1,40})")


def _meta_labels(raw: bytes, work: "_Work") -> list:
    """Every label the meta tags in the bytes may name their charset by
    (above), in order, the reading charged to `work`."""
    work.step(len(raw) // _FIND_SHARE + 1)
    text, out = None, []
    for m in _META_START.finditer(raw):
        if text is None:                           # (one byte one character: a tag's letters are ASCII)
            text = raw.decode("latin-1")
            work.step(len(raw) // _FIND_SHARE + 1)
        work.step(_LT_STEP + m.end() - m.start())
        attrs = _tag_attrs(text, m.end(), work)[0]
        work.step(_LT_STEP * len(attrs))           # (each attribute read: _LT_STEP)
        for name, value, _, _ in attrs:
            if name == "charset":
                out.append(_unescape(value, work))
            elif name == "content" and ("&" in value or "charset" in value.translate(_ASCII_LOWER)):
                value = _unescape(value, work)
                work.step(len(value) // _FIND_SHARE + 1)
                for c in _CONTENT_CHARSET.finditer(value):
                    work.step(c.end() - c.start())
                    out.append(next(g for g in c.groups() if g is not None))
    return out


def _web_error(exc):
    """A byte a CJK codec has no character for, read as the Encoding
    Standard's decoder reads it (review round 15, 2026-12-27): one U+FFFD
    for it and each byte the Standard's decoder takes with it - a lead
    byte's next byte where that is not ASCII, GB 18030's four bytes its
    ranges do not map, EUC-JP's three of JIS X 0212 - and GBK's 0x80 as the
    euro sign. Python's codecs take the lead byte alone and read the next
    again as a character of its own: MEASURED that day, a GBK, Shift_JIS or
    EUC-JP "Just a moment" and two or four such bytes, which an offline
    Chromium titled "Just a moment" and U+FFFD, had been read as ending in a
    letter (with a TextDecoder: 25,141 such GBK sequences, 952 EUC-JP's and
    544 Shift_JIS's of every lead byte with every next byte; none since)."""
    if not isinstance(exc, UnicodeDecodeError):
        raise exc
    raw, s, enc = exc.object, exc.start, exc.encoding
    n, b = len(raw), raw[s]
    if enc == "gb18030":
        if b == 0x80:
            return "\u20ac", s + 1
        if 0x81 <= b <= 0xFE and s + 1 < n and 0x30 <= raw[s + 1] <= 0x39:
            if s + 2 >= n or (0x81 <= raw[s + 2] <= 0xFE and s + 3 >= n):
                return "\ufffd", n                 # (the bytes end inside the four)
            if 0x81 <= raw[s + 2] <= 0xFE and 0x30 <= raw[s + 3] <= 0x39:
                return "\ufffd", s + 4
            return "\ufffd", s + 1
    lead = (0x81 <= b <= 0x9F or 0xE0 <= b <= 0xFC) if enc == "cp932" else \
        (b in (0x8E, 0x8F) or 0xA1 <= b <= 0xFE) if enc == "euc_jp" else 0x81 <= b <= 0xFE
    if not lead:
        return "\ufffd", s + 1
    if s + 1 >= n:
        return "\ufffd", n
    if enc == "euc_jp" and b == 0x8F and 0xA1 <= raw[s + 1] <= 0xFE:
        return "\ufffd", (n if s + 2 >= n else s + 3 if raw[s + 2] >= 0x80 else s + 2)
    return "\ufffd", (s + 2 if raw[s + 1] >= 0x80 else s + 1)


codecs.register_error("render_fetch.web", _web_error)


_GB18030_SWAPPED = {0x1E3F: 0xE7C7, 0xE7C7: 0x1E3F}


def _web_decoded(raw: bytes, codec: str, work: _Work) -> str:
    """The bytes as the Encoding Standard's decoder reads them, by a codec
    of _WEB_ENCODINGS, the decoding charged to `work`: a CJK codec's
    errors as the Standard reads them (_web_error), each charged, and the
    characters of its that read otherwise and could make a title a
    challenge's - MEASURED 2026-12-27 with every lead byte and every next
    byte: GB 18030's 0xA3A0, U+3000 to the Standard and U+E5E5 to Python,
    and Big5's 0x8862 and 0x8864, which Chromium read as U+0093 and U+FFFD
    and Python reads as a letter and a mark - and GB 18030's two that the
    Standard and Python read the other way round (review round 16's
    verifier: 81 35 F4 37 is U+E7C7 to Chromium, a mark, and U+1E3F to
    Python, a letter, so "Just a moment" and those four bytes were handed
    over, the one fail-open of all 1,587,600 four-byte sequences; and
    MEASURED that day, A8 BC is U+1E3F to Chromium and U+E7C7 to Python,
    under gbk, gb18030 and GB2312 alike) - read as the Standard's. (Its
    other characters that read otherwise are a letter or a mark to it and a
    mark or U+FFFD here: the strict direction.)"""
    work.step(len(raw) // _FIND_SHARE + 1)
    if codec == "x-user-defined":
        return codecs.charmap_decode(raw, "strict", _X_USER_DEFINED)[0]
    if codec not in _CJK_CODECS:
        return raw.decode(codec, "replace")
    text = raw.decode(codec, "render_fetch.web")
    work.step(text.count("\ufffd"))                # (each error a call in Python)
    if codec == "gb18030":
        text = text.replace("\ue5e5", "\u3000")
        if "\u1e3f" in text or "\ue7c7" in text:
            work.step(len(text) // 8 + 1)          # (a dictionary looked up for each character)
            text = text.translate(_GB18030_SWAPPED)
        return text
    if codec == "big5hkscs":
        return text.replace("\u00ca\u0304", "\ufffd").replace("\u00ca\u030c", "\ufffd")
    return text


# ISO-2022-JP AS THE ENCODING STANDARD'S DECODER READS IT, AND AS CHROMIUM'S
# DOES (review round 16's verifier, 2026-12-27: Python's codec reads an escape
# after an escape, a byte its state does not take and an escape it does not
# know otherwise - it skips them, or reads JIS X 0208 to the end of the body -
# so a page named ISO-2022-JP and titled "Checking your browser", ESC $ @,
# ESC ( B and "x", which an offline Chromium titled "Checking your browser",
# U+FFFD and "x", was read as "Checking your browserx" by every reading and
# handed over, and 36 more like it). The Standard's decoder, its states as it
# gives them: an escape directly after an escape (no character between), a
# byte the state does not take, an escape it does not know (its two bytes
# after ESC read again in the state before it) and ESC inside a pair each
# give U+FFFD; a pair is its index jis0208 character, read here through
# cp932, whose double bytes for those pointers are the same table
# (_jis0208), U+FFFD where it has none. MEASURED 2026-12-28 against an
# offline Chromium 151's TextDecoder, a new one for each input (one used
# again read some inputs otherwise): every one of the 8,836 pairs, every byte in each
# state, 26,000 random strings over escapes, pairs, kana and stray bytes, and
# all 113,100 strings of up to four of twelve bytes (ESC, $, (, B, @, J, I,
# x, !, ~, 0x0E, 0x82) after each state's escape. Chromium's decoder is the
# Standard's but for two things, and with them the two read all 149,216
# alike: of the two bytes an unknown escape has read again, an error the
# second gives is not shown (ESC $ 0x82 is U+FFFD and "$", not U+FFFD, "$"
# and U+FFFD), and an unknown escape the end cuts gives U+FFFD and its
# second byte as written (ESC ( at the end of a katakana run is U+FFFD and
# "(", not U+FFFD and U+FF68, a letter: "Just a moment", ESC, ESC $ B, "!A",
# ESC ( I and ESC ( at the end of a body, which Chromium titled "Just a
# moment" and U+FFFD, U+FF5E, U+FFFD and "(", was handed over). Each is read
# here (chromium=True: the Standard's reading otherwise), the strict
# direction.
_JIS0208: dict = {}
_ISO2022JP_ASCII = re.compile(rb"[\x00-\x0d\x10-\x1a\x1c-\x7f]+")
_ISO2022JP_ROMAN = re.compile(rb"[\x00-\x0d\x10-\x1a\x1c-\x5b\x5d-\x7d\x7f]+")
_ISO2022JP_KANA = re.compile(rb"[\x21-\x5f]+")
_ISO2022JP_PAIRS = re.compile(rb"(?:[\x21-\x7e]{2})+")


def _jis0208(lead: int, trail: int) -> str:
    """The index jis0208 character of an ISO-2022-JP pair (each byte 0x21 to 0x7E), or U+FFFD."""
    pointer = (lead - 0x21) * 94 + trail - 0x21
    got = _JIS0208.get(pointer)
    if got is None:
        a, b = divmod(pointer, 188)
        try:
            got = bytes([a + (0x81 if a < 0x1F else 0xC1), b + (0x40 if b < 0x3F else 0x41)]).decode("cp932")
        except UnicodeDecodeError:
            got = "\ufffd"
        _JIS0208[pointer] = got if len(got) == 1 else "\ufffd"
        got = _JIS0208[pointer]
    return got


def _iso2022jp_decoded(raw: bytes, work: _Work, chromium: bool = False) -> str:
    """The bytes as the Encoding Standard's ISO-2022-JP decoder reads them,
    or where `chromium` as Chromium's does (above), each pass of its loop and
    each byte it reads in Python charged to `work`."""
    work.step(len(raw) // _FIND_SHARE + 1)
    out, n, i = [], len(raw), 0
    state = shown = "ascii"                        # (the decoder's state; the state it reads text in)
    flag, lead, first = False, 0, 0                # (an escape came last; an escape's second byte; a pair's first)
    hush = -1                                      # (chromium: the byte whose error is not shown)
    while True:
        work.step(_LT_STEP)
        if state == "escape start":
            if i < n and raw[i] in (0x24, 0x28):
                state, lead, i = "escape", raw[i], i + 1
                continue
            out.append("\ufffd")                   # (that byte read again, in the state it reads text in)
            flag, state = False, shown
            continue
        if state == "escape":
            b = raw[i] if i < n else -1
            to = ({0x42: "ascii", 0x4A: "roman", 0x49: "katakana"} if lead == 0x28
                  else {0x40: "lead", 0x42: "lead"}).get(b)
            if to is None and chromium and b < 0:  # (an unknown escape the end cuts: its second byte as written)
                return "".join(out) + "\ufffd" + chr(lead)
            if to is None:                         # (an escape it does not know: the two bytes read again)
                out.append("\ufffd")
                flag, state, i = False, shown, i - 1
                if chromium:
                    hush = i + 1
                continue
            if flag:                               # (an escape directly after an escape)
                out.append("\ufffd")
            flag, state, shown, i = True, to, to, i + 1
            continue
        if i >= n:
            if state == "trail":
                out.append("\ufffd")
            return "".join(out)
        b = raw[i]
        if b == 0x1B:
            if state == "trail" and i != hush:
                out.append("\ufffd")
            state, i = "escape start", i + 1
            continue
        if state == "trail":                       # (a pair's second byte that is none: read, U+FFFD)
            got = _jis0208(first, b) if 0x21 <= b <= 0x7E else "\ufffd"
            if got != "\ufffd" or i != hush:
                out.append(got)
            state, i = "lead", i + 1
            continue
        flag = False
        m = (_ISO2022JP_ASCII if state == "ascii" else _ISO2022JP_ROMAN if state == "roman"
             else _ISO2022JP_KANA if state == "katakana" else _ISO2022JP_PAIRS).match(raw, i)
        if m is None:
            if state == "lead" and 0x21 <= b <= 0x7E:
                state, first = "trail", b
            elif state == "roman" and b in (0x5C, 0x7E):
                out.append("\u00a5" if b == 0x5C else "\u203e")
            elif i != hush:
                out.append("\ufffd")
            i += 1
            continue
        run, i = m.group(), m.end()
        if state in ("ascii", "roman"):
            work.step(len(run) // _FIND_SHARE)
            out.append(run.decode("ascii"))
        elif state == "katakana":
            work.step(2 * len(run))
            out.append("".join(chr(0xFF40 + c) for c in run))
        else:
            work.step(2 * len(run))
            chars = [_jis0208(run[k], run[k + 1]) for k in range(0, len(run), 2)]
            if m.start() + 1 == hush and chars[0] == "\ufffd":
                del chars[0]                       # (a pair the escape's two bytes made, none: not shown)
            out += chars


def _named_codecs(raw: bytes, labels: list, kind: str, work: _Work) -> list:
    """The codecs (_WEB_ENCODINGS) of the charsets an answer names for its
    bytes, in order, once each (review rounds 14 and 15's verifiers,
    2026-12-27): its Content-Type's (`labels`, _header_labels: since review
    round 16 each charset parameter of it), and in HTML each meta tag's
    (_meta_labels: since review round 16 as the tokenizer reads its
    attributes) and an XML declaration's encoding, in XML the
    declaration's - each label matched as the Encoding Standard matches
    one, each charged to `work`. MEASURED in an offline Chromium: the first
    of these it knows is the one it reads by (a header naming one it does
    not know, or a first meta that does not, passes to the next; a meta in
    the head past the first 1024 bytes still counts; and in HTML an XML
    declaration's too); every one is read here, the strict direction. And
    as Chromium reads them (MEASURED 2026-12-27): UTF-16 that a meta tag or
    the XML declaration names is UTF-8 (the header's is the main view,
    _codec_of), x-user-defined that a meta tag names is windows-1252 (the
    header's or the declaration's is itself), and an encoding Chromium
    reads no text in ("replacement") gives no reading."""
    found = [("header", label) for label in labels]
    if kind == "html":
        found += [("meta", label) for label in _meta_labels(raw, work)]
    decl = _XML_DECL_ENCODING.match(raw)
    if decl:
        found.append(("declaration", decl.group(1).decode("ascii")))
    work.step(len(found) + 1)
    names: list = []
    for where, label in found:
        name = _WEB_LABELS.get(label.strip(_TAG_WS).translate(_ASCII_LOWER))
        if name == "utf-16":
            name = None if where == "header" else "utf-8"
        elif name == "x-user-defined" and where == "meta":
            name = "cp1252"
        if name not in (None, "replacement") and name not in names:
            names.append(name)
    return names


def _views(raw: bytes, charset: str, labels: list, kind: str, work: _Work):
    """Each reading of an answer's bytes title_challenge_in tests (its
    docstring says which), made as it is wanted, each charged to `work`:
    `charset` the header's as Chromium reads it, `labels` every one the
    header may name (_header_labels)."""
    codec, keep = _codec_of(raw, charset)
    rest = raw[keep:]
    work.step(len(raw) // _FIND_SHARE + 1)
    if codec.startswith("utf-16"):
        yield rest[:len(rest) // 2 * 2].decode(codec, "replace")
    else:
        yield rest.decode("utf-8" if codec == "latin-1" else codec, "replace")
    if b"\x1b" in raw:                             # (and where the header names ISO-2022-JP: below)
        work.step(len(raw) // _FIND_SHARE + 1)
        yield _ESCAPES.sub(b"", raw).decode("utf-8", "replace")
    for alt, mark in (("utf-16-le", b"<\x00"), ("utf-16-be", b"\x00<")):
        if codec != alt and mark in raw:
            work.step(len(raw) // _FIND_SHARE + 1)
            yield raw[:len(raw) // 2 * 2].decode(alt, "replace")
    for name in _named_codecs(raw, labels, kind, work):
        yield _web_decoded(raw, name, work)
        if name == "iso2022_jp_ext":               # (and as the Standard's decoder and Chromium's read it)
            yield _iso2022jp_decoded(raw, work)
            yield _iso2022jp_decoded(raw, work, chromium=True)


def title_challenge_in(resp, body=None) -> str:
    """Why an answer the route read is a challenge by its title (above), in
    refused_answer's words ("HTTP 200: a challenge page by its title ('Just
    a moment...')"), or "": its body (bytes, or None where it was not read)
    a markup one whose first title CHALLENGE_TITLE matches - in XML
    (XHTML), any of its titles (_every_xml_title), each also as Chromium
    takes its text (_xml_title_texts). Where the body
    is longer than the CHALLENGE_SNIFF bytes (_sniff) read here - counted
    in bytes, a UTF-16 body's too (a str body's in characters) - a title
    must end within them (above). A reading that runs past its budget
    raises _OutOfWork (review round 13's verifiers, 2026-12-27: it had been
    passed over, and the page handed to the browser), once the titles it
    had read are tested: _looked_at then hands the browser nothing and
    refuses no host. THE BYTES ARE READ EVERY WAY CHROMIUM MAY DECODE THEM
    (review round 14's verifier, 2026-12-27): as the answer names them (a
    byte-order mark, a UTF-16 or ISO-2022-JP charset), else as UTF-8; where
    they hold ISO-2022-JP's escapes, without them (where the header names
    ISO-2022-JP too, since review round 15: Python's decoder reads an
    escape it does not know as written, so "Just a moment", ESC and ESC ( B
    had read as ending in a letter, and Chromium's TextDecoder read U+FFFD);
    where they hold '<' and a zero byte, as UTF-16 with no byte-order mark,
    either order (Chromium reads a body that starts '<?x' so: MEASURED, an
    XHTML page and an HTML one titled "Just a moment..." that way); and as
    each charset it names (_named_codecs: a Shift_JIS or Big5 "Just a
    moment" and an ellipsis, whose second byte UTF-8 reads as a letter, was
    handed over), by the Encoding Standard's labels and its decoders
    (_WEB_ENCODINGS, _web_decoded: review round 15's verifier) - since
    review round 16's verifier every charset the header or a meta tag may
    name, each read as Chromium reads them (_header_labels, _meta_labels),
    and ISO-2022-JP as the Standard's decoder and as Chromium's read it
    (_iso2022jp_decoded), the header's own charset as Chromium reads that
    (_header_charset). Every
    view's every reading draws on one budget for the answer, so the views
    do not multiply its cost - each distinct view read, however many
    charsets the answer names (review round 15's verifier: past three of
    them the reading had given up, so an honest page that named four was
    aborted)."""
    if not isinstance(body, (bytes, bytearray, str)) or not body:
        return ""
    try:
        status = int(getattr(resp, "status", 0) or 0)
    except (TypeError, ValueError):
        status = 0
    try:
        ctype = next((str(v) for k, v in dict(getattr(resp, "headers", None) or {}).items()
                      if str(k).lower() == "content-type"), "")
    except Exception:                              # noqa: BLE001 - no headers to read
        return ""
    kind, charset = _markup_kind(ctype)
    if kind is None:
        return ""
    size = _sniff()
    cut = len(body) > size                         # (review round 11: the body runs past what is read)
    work = _Work(len(body[:size]))                 # (one budget, every view's every reading)
    views = [body[:size]] if isinstance(body, str) else \
        _views(bytes(body[:size]), charset, _header_labels(ctype, work), kind, work)
    seen: set = set()
    for text in views:
        if text in seen:
            continue
        seen.add(text)
        got = _first_title(text, kind == "xml", work, cut)                # (_OutOfWork: to _looked_at)
        titles = [] if got is None else [got]
        short = None
        if kind == "xml":
            try:
                _every_xml_title(text, cut, work, titles)
                _xml_title_texts(text, cut, work, titles)
            except _OutOfWork as exc:              # (what it had read is tested first)
                short = exc
        for got in titles:
            title = _ASCII_WS_RUN.sub(" ", got).strip(" ")
            if CHALLENGE_TITLE.match(title):
                return f"HTTP {status}: a challenge page by its title ({title[:60]!r})"
        if short is not None:
            raise short
    return ""


def _looked_at(document: bool, resp, body) -> tuple:
    """(why the answer is a challenge, or ""; what to do with it): a challenge
    - by robots.challenge (challenge_in) or by its title (title_challenge_in)
    - is aborted; a document is handed over without its speculation rules
    (_rules_out); anything else as it came. One whose title reading ran
    past its budget (_OutOfWork) is aborted too, no host refused for it."""
    try:
        no = challenge_in(resp, body) or title_challenge_in(resp, body)
    except _OutOfWork:                             # (not drawn: the site said nothing, our reading gave up)
        return "", ("abort", "blockedbyclient")
    if no:
        return no, ("abort", "blockedbyclient")
    if document:
        return "", _rules_out(resp, body)
    return "", ("fulfill", resp)


def _refused_by_route(route, resp, why: str, refused) -> None:
    """A challenge the route aborted: its host refuses this page (`refused`)
    and is refused for the run (note_run_refusal)."""
    url = getattr(resp, "url", "") or getattr(getattr(route, "request", None), "url", "") or ""
    host = host_of(url)
    if host and refused is not None:
        refused.setdefault(host, why)
    note_run_refusal(url, why)


def pass_through(route, refused=None, allowed=None) -> str:
    """Send a request the rule has let through, every redirect hop asked
    (the walk above), for Playwright's sync route; a document is handed over
    without its speculation rules, and a challenge not at all (above).
    `allowed(u)`: robots.txt's answer for a hop (robots.allowed unless
    given). Returns why the answer was refused as a challenge, or ""."""
    fetch = getattr(route, "fetch", None)
    if not callable(fetch):
        route.continue_()                          # (the suite's stand-in: see above)
        return ""
    allowed = allowed or _robots().allowed
    walk = _walk_of(route, refused)
    try:
        step = next(walk)
        while True:
            what, arg = step
            if what == "fetch":
                got = fetch(max_redirects=0) if arg is None else fetch(url=arg, max_redirects=0)
            else:
                got = bool(allowed(arg))
            step = walk.send(got)
    except StopIteration as done:
        act = done.value
    except Exception:                              # noqa: BLE001 - the network, or a closed page
        act = ("abort", "failed")
    no = ""
    try:
        if act[0] == "fulfill":
            resp = act[1]
            look = _looks_into(route, resp)
            if look is not None:
                read = getattr(resp, "body", None) if look else None
                no, act = _looked_at(_is_document(route), resp, read() if callable(read) else None)
                if no:
                    _refused_by_route(route, resp, no, refused)
    except Exception:                              # noqa: BLE001 - its body could not be read
        act = ("abort", "failed")
    try:
        if act[0] == "fulfill":
            route.fulfill(response=act[1])
        elif act[0] == "rewritten":
            _, resp, headers, body = act
            if body is None:
                route.fulfill(response=resp, headers=headers)
            else:
                route.fulfill(status=int(getattr(resp, "status", 200) or 200), headers=headers, body=body)
        elif act[0] == "onward":
            route.fulfill(status=200, content_type="text/html; charset=utf-8",
                          body=ONWARD.format(to=act[1]))
        else:
            route.abort(act[1])
    except Exception:                              # noqa: BLE001 - the page closed meanwhile
        pass
    return no


async def pass_through_async(route, refused=None, allowed=None) -> str:
    """pass_through for Playwright's async route (render_floor, discover_js,
    find_site_boards), a document's speculation rules taken out and a
    challenge refused the same way - the body read on the event loop, the
    look at it (_looked_at) off it. `allowed(u)`: an async robots.txt answer
    for a hop (robots.allowed off the event loop unless given). Returns why
    the answer was refused as a challenge, or ""."""
    import asyncio
    fetch = getattr(route, "fetch", None)
    if not callable(fetch):
        await route.continue_()                    # (the suite's stand-in: see above)
        return ""
    if allowed is None:
        async def allowed(u):
            return await asyncio.to_thread(_robots().allowed, u)
    walk = _walk_of(route, refused)
    try:
        step = next(walk)
        while True:
            what, arg = step
            if what == "fetch":
                got = await (fetch(max_redirects=0) if arg is None else fetch(url=arg, max_redirects=0))
            else:
                got = bool(await allowed(arg))
            step = walk.send(got)
    except StopIteration as done:
        act = done.value
    except Exception:                              # noqa: BLE001 - the network, or a closed page
        act = ("abort", "failed")
    no = ""
    try:
        if act[0] == "fulfill":
            resp = act[1]
            look = _looks_into(route, resp)
            if look is not None:
                read = getattr(resp, "body", None) if look else None
                body = (await read()) if callable(read) else None
                # (the challenge test and the speculation rules are work, not
                # waiting: off the loop, so one large page does not hold every
                # other page's requests while it is looked at - 2026-12-26)
                no, act = await asyncio.to_thread(_looked_at, _is_document(route), resp, body)
                if no:
                    _refused_by_route(route, resp, no, refused)   # (on the loop: `refused` is the page's)
    except Exception:                              # noqa: BLE001 - its body could not be read
        act = ("abort", "failed")
    try:
        if act[0] == "fulfill":
            await route.fulfill(response=act[1])
        elif act[0] == "rewritten":
            _, resp, headers, body = act
            if body is None:
                await route.fulfill(response=resp, headers=headers)
            else:
                await route.fulfill(status=int(getattr(resp, "status", 200) or 200), headers=headers,
                                    body=body)
        elif act[0] == "onward":
            await route.fulfill(status=200, content_type="text/html; charset=utf-8",
                                body=ONWARD.format(to=act[1]))
        else:
            await route.abort(act[1])
    except Exception:                              # noqa: BLE001 - the page closed meanwhile
        pass
    return no


# EVERY CRAWLING CONTEXT: NO SERVICE WORKER, NO WEBSOCKET, NO OTHER WINDOW
# (2026-12-25, the owner's "comply with cloudflare"). A service worker's own
# fetches and a WebSocket never pass through the route, so neither is
# robots.txt's to judge: every browser context that draws a third-party page
# is made with service_workers="block" (selftest reads every new_context in
# the crawling files for it), and `no_sockets` routes every WebSocket to a
# handler that never connects it to the server (Playwright's
# route_web_socket, since 1.48: a socket whose route does not call
# connect_to_server is never opened to the server - measured 2026-12-25, no
# upgrade request reached a local server; its close() hung the sync driver,
# so the handler does nothing). `only_this_page` routes the context too:
# a page's own route runs first, so it still decides for that page, and
# a request from any other window - one window.open made, which a page's
# route never sees - is aborted.
_ANY = re.compile(r".*")


def _leave_socket(ws) -> None:
    """A WebSocket's route that never connects it to the server."""
    return None


def no_sockets(ctx) -> None:
    """No WebSocket from this (sync) context reaches a server."""
    shut = getattr(ctx, "route_web_socket", None)
    if callable(shut):
        shut(_ANY, _leave_socket)


async def no_sockets_async(ctx) -> None:
    """no_sockets for an async context."""
    shut = getattr(ctx, "route_web_socket", None)
    if callable(shut):
        await shut(_ANY, _leave_socket)


def _abort_stray(route):
    return route.abort("blockedbyclient")


def only_this_page(ctx) -> None:
    """Abort any request in this (sync) context its pages' routes do not
    take: a window a page opened."""
    ctx.route("**/*", _abort_stray)


async def only_this_page_async(ctx) -> None:
    """only_this_page for an async context."""
    await ctx.route("**/*", _abort_stray)


# AND NO WORKER OF THE PAGE'S, NOR ANYTHING ELSE THE ROUTE NEVER SEES
# (2026-12-25, the owner's "comply with cloudflare": robots.txt for every
# request). MEASURED that day on Playwright 1.62 (Chromium 151 headless shell,
# every request fulfilled by the route and every host name resolving to
# nothing, so nothing left the machine): a dedicated Worker's script and its
# fetches pass the route; a SharedWorker's script does, but ITS OWN fetches
# never did - they went to the network unasked; nor did an AudioWorklet's
# module or a WebTransport session. So every crawling context is given
# NO_WORKERS before its first page (no_workers): in every frame of every page
# - measured: the top document, a srcdoc frame, an empty frame a script made,
# another site's frame, a window the page opened - Worker, SharedWorker and
# WebTransport are undefined for good (not writable, not configurable:
# assigning or deleting them back does nothing, redefining them throws), and a
# worklet's addModule refuses without loading anything. A page that needs one
# draws without it. selftest reads every new_context in the crawling files for
# it, and runs the script (check_every_crawling_browser_context_runs_no_worker).
# NOT COVERED that day, NARROWED 2026-12-26: a page's speculation rules - see
# NO_SPECULATION below, and launch_args above, which keeps what they ask for
# off the network.
NO_WORKERS = (
    "(() => { const shut = (o, name, value) => {"
    " try { Object.defineProperty(o, name, {value, writable: false, configurable: false,"
    " enumerable: false}); }"
    " catch (e) { try { o[name] = value; } catch (e2) {} } };"
    " for (const name of ['Worker', 'SharedWorker', 'WebTransport']) shut(globalThis, name, undefined);"
    " const W = globalThis.Worklet;"
    " if (typeof W === 'function' && W.prototype) shut(W.prototype, 'addModule',"
    " function addModule() { return Promise.reject(typeof DOMException === 'function'"
    " ? new DOMException('not loaded: this crawler runs no worklet', 'NotAllowedError')"
    " : new Error('not loaded: this crawler runs no worklet')); }); })();")
WORKER_NAMES = ("Worker", "SharedWorker", "WebTransport")

# NO SPECULATION RULES FROM A PAGE'S OWN SCRIPTS (2026-12-26, the owner's
# "comply with cloudflare": robots.txt for every request). The rules a
# document arrives with are taken out on the way in (pass_through, above);
# NO_SPECULATION keeps the page from adding any once it runs, in every frame,
# before the page's own scripts: HTMLScriptElement.supports('speculationrules')
# is false, and no script element can be given that type - the type setter
# (an HTML script's and an SVG script's), setAttribute, setAttributeNS, an
# Attr's value, nodeValue or textContent, setAttributeNode(NS) and
# setNamedItem(NS) all give it QUIET_RULES_TYPE instead, and hand every
# other attribute's value on as it came; a node handed to any insertion
# (appendChild and the others, a Range's, a contextual fragment's) has such
# scripts in its own tree made inert first (a template's clone, a node taken
# from a parsed document); that look does not enter a shadow root, so a node
# cloned in from a document whose markup these scripts never read - an
# iframe's srcdoc, a blob: frame's document, XSLTProcessor's
# transformToDocument - can carry rules in inside one, open or closed
# (review round 8: NOT COVERED, below); what document.write hands the
# parser, and the markup Document.parseHTMLUnsafe is given, is read as the
# tokenizer reads a script start tag, so such a type is made inert in the
# markup itself (in a declarative shadow root too, which no script can see
# into once parsed) and markup with none is handed on as it came; a write
# that stops inside a type that could still become speculationrules has it
# broken, and the next write is read on from there (a page that splits a
# script's type across two writes may find that script not run); and
# whatever the parser puts in a page anyway is made inert and taken out by a
# MutationObserver, which the parser runs before it reads a script. A window
# a page opens is given a document of its own at once, so the next one it is
# sent to gets a new window, where these scripts run again (Chromium
# otherwise keeps the window, and runs no init script for the next
# document); a page's own blob: or data: address in a top-level window is
# stopped before it is read.
# MEASURED 2026-12-26 (offline, as above, each page's rules asking for its
# own host): of 74 ways tried for a page to have speculation rules acted on -
# inline in every spelling, the header and its rules file, a script given the
# type by each door above, innerHTML, insertAdjacentHTML, outerHTML,
# setHTMLUnsafe, templates and their clones, DOMParser and an XHR document,
# document.write while parsing and after, declarative shadow roots served,
# written and moved, frames of every kind, windows opened by window.open, a
# named or blank target, a form, a blob: or javascript: address, a
# three-argument document.open, XHTML and an XSLT page - 54 had Chromium send
# 4 connections round the route with the code before this change, and 72 sent
# none with it; so did rules for another host of the site and another site,
# and a document rule acted on when a link is hovered. supports
# ('speculationrules') answered false, and every page's own script still ran.
# Review round 7 that day found more, now stopped here: an SVG script typed
# once it is in the page (its type setter is its own), and the markup of
# Document.parseHTMLUnsafe (a declarative shadow root the page clones into
# its own); and two costs, now cut: every attribute value and every write was
# made a string (a page enforcing Trusted Types with no default policy threw,
# and drew less) - now only a type's value, and a write with something to
# make inert; and the whole page was looked over after every write (20,000
# written rows, 0.7 to 2.9 s) - now only after one whose markup could make a
# script element.
# NOT COVERED: the roads MEASURED 2026-12-26 to get past these scripts and
# pass_through together - what was tried and found, not a list of every way
# there is. Speculation rules in a declarative shadow root the browser
# parses where neither sees it: (a) in the page a javascript: address makes
# in the page's own top-level window (open and closed); (b) in the page's
# own markup finishing a script start tag that a document.write left open
# (inside its name, or after it or an attribute; open and closed); (c) in an
# ISO-2022-JP page whose escapes hide the type from the route (named so by a
# meta tag only, or by its header with the katakana escape); (d) in the page
# an XML document's XSLT stylesheet builds; and (e, review round 8) in a
# node cloned in from a document whose markup neither reads, open and closed
# - an iframe's srcdoc (set by property or by setAttribute), a blob: frame's
# document, the document XSLTProcessor's transformToDocument makes (its
# transformToFragment attaches no shadow root: measured, nothing heard) -
# since an insertion's look does not enter a shadow root. Each had Chromium
# send requests for the addresses its rules name round the route, the page's
# own host and others (measured again for review round 8 with these scripts
# on: 6 connections from each page tried - (c) by its two pages named so by a
# meta tag; its page named so by its header with the katakana escape was
# measured again for review round 10: 6 connections, and none with
# launch_args). And (f, review round 8) a beacon or a keepalive fetch a page
# sends at pagehide or visibilitychange, as page.close() or a navigation to
# the next address ends it, goes round the route (NO_UNROUTED, below).
# (Rules in a text/xsl document, an XML entity, or a page sent with no
# Content-Type that begins <?xml - Chromium reads it as XML, the route as
# HTML - pass pass_through, and these scripts take them out: measured, none
# heard.) No Chromium switch tried turns speculation
# rules off (--disable-blink-features and --disable-features with
# SpeculationRules, Prerender2, Prefetch and the like). THE GUARANTEE IS
# launch_args (above), NOT THIS LIST: whatever the browser sends by itself
# goes to a proxy that is not there - measured, nothing reached a listener by
# any of (a) to (f) with it, nor with the proxy at a port that refuses at
# once, as on Linux.
# selftest's check_a_real_browser_we_launch_reaches_no_site_by_itself runs
# (a), (b), (d), (e) by srcdoc and (f) by page.close(), among its roads, with
# launch_args and with a control launched without it.
NO_SPECULATION = r"""
(() => {
  const SR = 'speculationrules', INERT = 'text/x-speculationrules-off';
  const G = globalThis, call = Reflect.apply, gopd = Object.getOwnPropertyDescriptor;
  const dp = Object.defineProperty;
  const own = (o, n) => { try { return (o && gopd(o, n)) || {}; } catch (e) { return {}; } };
  const put = (o, n, d) => {
    try { if (o) { d.configurable = true; d.enumerable = false; dp(o, n, d); } } catch (e) {} };
  const SP = String.prototype, trim = SP.trim, lower = SP.toLowerCase, cut = SP.slice, find = SP.indexOf,
        last = SP.lastIndexOf;
  const str = v => `${v}`, low = s => call(lower, s, []);
  const isSR = s => typeof s === 'string' && low(call(trim, s, [])) === SR;
  const quiet = s => isSR(s) ? INERT : s;
  const isTypeName = n => {
    const i = call(last, n, [':']); return low(i < 0 ? n : call(cut, n, [i + 1])) === 'type'; };
  const D = G.Document, DP = D && D.prototype, nOpen = DP && DP.open, nClose = DP && DP.close,
        nWrite = DP && DP.write, nWriteln = DP && DP.writeln;
  // A top-level window the route served no document for draws nothing of its own: a page's own blob: or
  // data: address is stopped before it is read, and a window a page opened starts on a document of its own,
  // so the next one it is sent to gets a new window, where these scripts run again (Chromium otherwise keeps
  // the first window, and no init script runs for the next document).
  try {
    if (G.top === G) {
      const href = str(G.location.href);
      if (/^(blob|data|filesystem):/i.test(href)) G.stop();
      else if (href === 'about:blank' && G.opener !== null && typeof nOpen === 'function') {
        call(nOpen, G.document, []); call(nClose, G.document, []);
      }
    }
  } catch (e) {}
  const E = G.Element, N = G.Node, A = G.Attr, F = G.DocumentFragment, S = G.HTMLScriptElement;
  if (typeof E !== 'function' || typeof N !== 'function') return;
  const EP = E.prototype, NP = N.prototype, AP = A && A.prototype, FP = F && F.prototype;
  const setA = EP.setAttribute, setANS = EP.setAttributeNS, getANS = EP.getAttributeNS, removeEl = EP.remove;
  const nodeType = own(NP, 'nodeType').get, tagOf = own(EP, 'localName').get;
  const attrName = own(AP, 'localName').get, attrGet = own(AP, 'value').get, attrSet = own(AP, 'value').set;
  const NL = G.NodeList && G.NodeList.prototype, nlLen = own(NL, 'length').get, nlItem = NL && NL.item;
  const qsa = [[1, EP.querySelectorAll], [11, FP && FP.querySelectorAll], [9, DP && DP.querySelectorAll]];
  const isTypeAttr = a => { try { return call(nodeType, a, []) === 2 && low(call(attrName, a, [])) === 'type'; }
                            catch (e) { return false; } };
  // a script element whose type is speculation rules is given the inert type (and, once in a document,
  // taken out of it)
  const quietScript = (el, drop) => {
    try {
      if (call(tagOf, el, []) !== 'script') return;
      const t = call(getANS, el, [null, 'type']);
      if (t !== null && isSR(t)) { call(setANS, el, [null, 'type', INERT]); if (drop) call(removeEl, el, []); }
    } catch (e) {}
  };
  const quietTree = (node, drop) => {
    try {
      const k = call(nodeType, node, []);
      if (k === 1) quietScript(node, drop);
      for (let j = 0; j < qsa.length; j++) {
        if (qsa[j][0] !== k || typeof qsa[j][1] !== 'function') continue;
        const found = call(qsa[j][1], node, ['script']);
        for (let i = 0, n = call(nlLen, found, []); i < n; i++) quietScript(call(nlItem, found, [i]), drop);
      }
    } catch (e) {}
  };
  // HTMLScriptElement.supports('speculationrules') is false, and a script's type is never that - an SVG
  // script's either, whose type setter is its own (review round 7: an SVG script typed once in a page had
  // its rules acted on)
  if (typeof S === 'function') {
    const sup = S.supports;
    if (typeof sup === 'function') put(S, 'supports', {writable: true, value: function supports(type) {
      const s = str(type); return isSR(s) ? false : call(sup, S, [s]); }});
  }
  for (const K of [S, G.SVGScriptElement]) {
    const ty = typeof K === 'function' ? own(K.prototype, 'type') : {};
    if (ty.set) put(K.prototype, 'type', {get: ty.get,
      set: function type(v) { call(ty.set, this, [quiet(str(v))]); }});
  }
  // nor is any attribute named type, by any door: setAttribute, setAttributeNS, an Attr's value, nodeValue
  // or textContent, setAttributeNode(NS), setNamedItem(NS). Only a type's value is read (made a string);
  // any other is handed on as it came, so a Trusted Types page's TrustedScriptURL still passes (review
  // round 7: made strings, they threw, and the page drew less)
  put(EP, 'setAttribute', {writable: true, value: function setAttribute(n, v) {
    if (arguments.length < 2) return call(setA, this, arguments);
    const name = str(n);
    return call(setA, this, [name, isTypeName(name) ? quiet(str(v)) : v]); }});
  put(EP, 'setAttributeNS', {writable: true, value: function setAttributeNS(ns, n, v) {
    if (arguments.length < 3) return call(setANS, this, arguments);
    const name = str(n);
    return call(setANS, this, [ns, name, isTypeName(name) ? quiet(str(v)) : v]); }});
  if (attrSet) put(AP, 'value', {get: attrGet, set: function value(v) {
    call(attrSet, this, [isTypeAttr(this) ? quiet(str(v)) : v]); }});
  for (const n of ['nodeValue', 'textContent']) {
    const d = own(NP, n);
    if (d.set) put(NP, n, {get: d.get, set: { [n](v) {
      return call(d.set, this, [isTypeAttr(this) && v !== null ? quiet(str(v)) : v]); } }[n]});
  }
  const quietAttr = a => {
    try { if (isTypeAttr(a) && isSR(call(attrGet, a, []))) call(attrSet, a, [INERT]); } catch (e) {} };
  const NNM = G.NamedNodeMap && G.NamedNodeMap.prototype;
  for (const [P, n] of [[EP, 'setAttributeNode'], [EP, 'setAttributeNodeNS'], [NNM, 'setNamedItem'],
                       [NNM, 'setNamedItemNS']]) {
    const f = P && P[n];
    if (typeof f === 'function') put(P, n, {writable: true,
      value: { [n](a) { quietAttr(a); return call(f, this, arguments); } }[n]});
  }
  // nothing put into a page carries such a script in its own tree: every node handed to an insertion is made
  // inert first (a template's clone, a node from a parsed document, a contextual fragment) - not inside its
  // shadow roots, which this look does not enter (review round 8: launch_args keeps what they ask for off the
  // network)
  const wrap = (P, n) => {
    const f = P && P[n];
    if (typeof f === 'function') put(P, n, {writable: true, value: { [n]() {
      for (let i = 0; i < arguments.length; i++) {
        const a = arguments[i]; if (a !== null && typeof a === 'object') quietTree(a, false); }
      return call(f, this, arguments); } }[n]});
  };
  for (const n of ['appendChild', 'insertBefore', 'replaceChild']) wrap(NP, n);
  for (const P of [EP, DP, FP])
    for (const n of ['append', 'prepend', 'replaceChildren', 'moveBefore']) wrap(P, n);
  const CP = G.CharacterData && G.CharacterData.prototype, TP = G.DocumentType && G.DocumentType.prototype;
  for (const P of [EP, CP, TP])
    for (const n of ['before', 'after', 'replaceWith']) wrap(P, n);
  wrap(EP, 'insertAdjacentElement');
  const RP = G.Range && G.Range.prototype;
  wrap(RP, 'insertNode'); wrap(RP, 'surroundContents');
  const ccf = RP && RP.createContextualFragment;
  if (typeof ccf === 'function') put(RP, 'createContextualFragment', {writable: true,
    value: function createContextualFragment() {
      const fr = call(ccf, this, arguments); quietTree(fr, false); return fr; }});
  // What document.write hands the parser is read first, as the HTML tokenizer reads a tag, wherever a
  // <script start tag could stand (a declarative shadow root's included, which no script can see into
  // once parsed): a type that could read as speculation rules is made inert in the markup itself. A write
  // that stops inside a script start tag has what could still become such a type broken (an 'x' put in),
  // and the next write to that document is read on from it. What the parser made of it is checked again
  // after (made inert and taken out).
  const WS = c => c === ' ' || c === '\n' || c === '\t' || c === '\f' || c === '\r';
  const toSR = v => {
    const s = low(call(trim, v, [])); return call(find, s, ['&']) >= 0 || call(cut, SR, [0, s.length]) === s; };
  // a tag's attributes from s[i], just past its name, read as the tokenizer reads them: each(name, value,
  // start, stop) for each (start -1: no value); returns just past the '>', or -1 (s ends inside the tag),
  // with at.what saying where: 'name', 'eq' (after a name and '='), 'value' (inside one), or 'gap'
  const at = {what: 'gap', name: '', value: ''};
  const readTag = (s, i, each) => {
    const n = s.length;
    for (;;) {
      while (i < n && (WS(s[i]) || s[i] === '/')) {
        if (s[i] === '/' && i + 1 < n && s[i + 1] === '>') return i + 2;
        i++;
      }
      if (i >= n) { at.what = 'gap'; return -1; }
      if (s[i] === '>') return i + 1;
      let b = i++;
      while (i < n && !WS(s[i]) && s[i] !== '/' && s[i] !== '>' && s[i] !== '=') i++;
      const name = low(call(cut, s, [b, i]));
      if (i >= n) { at.what = 'name'; at.name = name; return -1; }
      while (i < n && WS(s[i])) i++;
      if (i >= n) { at.what = 'name'; at.name = name; return -1; }
      if (s[i] !== '=') { each(name, '', -1, -1); continue; }
      i++;
      while (i < n && WS(s[i])) i++;
      if (i >= n) { at.what = 'eq'; at.name = name; return -1; }
      const q = s[i];
      if (q === '"' || q === "'") {
        const c = call(find, s, [q, i + 1]);
        if (c < 0) {
          at.what = 'value'; at.name = name; at.value = call(cut, s, [i + 1]);
          each(name, at.value, i + 1, n); return -1;
        }
        each(name, call(cut, s, [i + 1, c]), i + 1, c); i = c + 1; continue;
      }
      if (q === '>') { each(name, '', -1, -1); return i + 1; }
      b = i;
      while (i < n && !WS(s[i]) && s[i] !== '>') i++;
      if (i >= n) {
        at.what = 'value'; at.name = name; at.value = call(cut, s, [b]); each(name, at.value, b, n); return -1;
      }
      each(name, call(cut, s, [b, i]), b, i);
    }
  };
  // s with each speculation-rules type made inert from `from` on (what is before it was written already),
  // where the text ends inside a script start tag: `open`, its '<', and `tail`, what breaks a type there
  const quietMarkup = (s, from) => {
    const spans = [];
    let open = -1, tail = '', i = 0;
    for (;;) {
      const j = call(find, s, ['<', i]);
      if (j < 0) break;
      const rest = s.length - j;
      if (rest <= 7 && low(call(cut, s, [j])) === call(cut, '<script', [0, rest])) {
        if (open < 0) open = j;
        break;
      }
      const c = s[j + 7];
      if (low(call(cut, s, [j + 1, j + 7])) === 'script' && (WS(c) || c === '/' || c === '>')) {
        const end = readTag(s, j + 7, (name, value, start, stop) => {
          if (name === 'type' && start >= 0 && stop > from && (call(find, value, ['&']) >= 0 || isSR(value)))
            dp(spans, spans.length, {value: [start < from ? from : start, stop], writable: true,
                                     enumerable: true, configurable: true});
        });
        if (end < 0) {
          if (open < 0) open = j;
          if ((at.what === 'name' && call(cut, 'type', [0, at.name.length]) === at.name) ||
              (at.what === 'eq' && at.name === 'type') ||
              (at.what === 'value' && at.name === 'type' && toSR(at.value))) tail = 'x ';
        }
      }
      i = j + 1;
    }
    for (let a = 1; a < spans.length; a++)
      for (let b = a; b > 0 && spans[b - 1][0] > spans[b][0]; b--) {
        const t = spans[b]; spans[b] = spans[b - 1]; spans[b - 1] = t;
      }
    let out = '', k = from;
    for (let a = 0; a < spans.length; a++) {
      let x = spans[a][0], y = spans[a][1];
      while (a + 1 < spans.length && spans[a + 1][0] < y) { a++; if (spans[a][1] > y) y = spans[a][1]; }
      if (x < k) x = k;
      if (y <= k) continue;
      out += call(cut, s, [k, x]) + INERT; k = y;
    }
    return {out: out + call(cut, s, [k]) + tail, open, tail};
  };
  // The markup a write or a parse is given, and whether what was given may be handed on as it came: a
  // string, or a TrustedHTML read by its own toString as the page found it (a page that changes
  // TrustedHTML's toString changes nothing read here); anything else is read once, as a string, and that
  // string is what is handed on (an object read twice could give other markup the second time)
  const TH = G.TrustedHTML, thStr = TH && TH.prototype && TH.prototype.toString;
  const textOf = v => {
    if (typeof v === 'string') return [v, true];
    if (typeof thStr === 'function' && v !== null && typeof v === 'object')
      try { const t = call(thStr, v, []); if (typeof t === 'string') return [t, true]; } catch (e) {}
    return [str(v), false];
  };
  const WM = G.WeakMap, wmGet = WM.prototype.get, wmSet = WM.prototype.set, wmDel = WM.prototype.delete;
  const carry = new WM();
  // A write with nothing to make inert is handed to the browser's own write (or writeln) as it came, so a
  // Trusted Types page's TrustedHTML still passes; and the page is looked over again after a write only
  // when its markup could have made a script element (review round 7: looking after every write made a
  // page of 20,000 written rows take 0.7 to 2.9 s)
  const writeAll = (doc, args, nl) => {
    let s = '', before = '', whole = true;
    for (let i = 0; i < args.length; i++) { const t = textOf(args[i]); s += t[0]; if (!t[1]) whole = false; }
    if (nl) s += '\n';
    try { const b = call(wmGet, carry, [doc]); if (typeof b === 'string') before = b; } catch (e) {}
    const all = before + s, q = quietMarkup(all, before.length);
    try {
      if (q.open >= 0) call(wmSet, carry, [doc, call(cut, all, [q.open]) + q.tail]);
      else call(wmDel, carry, [doc]);
    } catch (e) {}
    const same = whole && q.out === s && (!nl || typeof nWriteln === 'function');
    try { return same ? call(nl ? nWriteln : nWrite, doc, args) : call(nWrite, doc, [q.out]); }
    finally { if (q.open >= 0 || call(find, low(all), ['<script']) >= 0) quietTree(doc, true); }
  };
  // and Document.parseHTMLUnsafe's markup is read the same way before it is parsed: the document it makes
  // can hold a declarative shadow root that a page clones into its own, out of every script's sight
  // (review round 7: its rules were acted on); handed on as it came where nothing changes
  const phu = D && D.parseHTMLUnsafe;
  if (typeof phu === 'function') put(D, 'parseHTMLUnsafe', {writable: true,
    value: function parseHTMLUnsafe(h) {
      if (arguments.length < 1) return call(phu, this, arguments);
      const t = textOf(h), q = quietMarkup(t[0], 0);
      const o = q.tail ? call(cut, q.out, [0, q.out.length - q.tail.length]) : q.out;
      if (t[1] && o === t[0]) return call(phu, this, arguments);
      const a = [o];
      for (let i = 1; i < arguments.length; i++)
        dp(a, i, {value: arguments[i], writable: true, enumerable: true, configurable: true});
      return call(phu, this, a); }});
  if (typeof nWrite === 'function') {
    put(DP, 'write', {writable: true, value: function write() { return writeAll(this, arguments, false); }});
    put(DP, 'writeln', {writable: true, value: function writeln() { return writeAll(this, arguments, true); }});
    for (const n of ['open', 'close']) {
      const f = DP[n];
      if (typeof f === 'function') put(DP, n, {writable: true, value: { [n]() {
        try { call(wmDel, carry, [this]); } catch (e) {} return call(f, this, arguments); } }[n]});
    }
  }
  // and whatever a parser puts in a page anyway (one these scripts saw no markup of) is made inert and
  // taken out as it arrives: the parser runs this before it reads a script, so the rules are never read
  const MO = G.MutationObserver, added = own(G.MutationRecord && G.MutationRecord.prototype, 'addedNodes').get;
  if (typeof MO === 'function' && added && typeof G.document === 'object' && G.document) {
    try {
      const seen = recs => { for (let i = 0; i < recs.length; i++) { const l = call(added, recs[i], []);
        for (let j = 0, n = call(nlLen, l, []); j < n; j++) quietTree(call(nlItem, l, [j]), true); } };
      call(MO.prototype.observe, new MO(seen), [G.document, {childList: true, subtree: true}]);
    } catch (e) {}
  }
})();
"""

# NOR ANYTHING ELSE A PAGE COULD SEND ROUND THE ROUTE (2026-12-26, "comply
# with cloudflare"). MEASURED that day (offline, as above): fetchLater, a
# WebSocketStream, a shared-storage worklet's module, a FedCM sign-in
# (navigator.credentials.get) and an interest group joined and put to an ad
# auction each sent connections the route never saw; WebRTC
# (RTCPeerConnection, with webkitRTCPeerConnection, RTCDataChannel and
# RTCIceCandidate) makes connections no route sees. NO_UNROUTED makes each
# undefined for good, as NO_WORKERS does its names - measured gone in the
# page, a srcdoc frame (and one inside it), an empty frame a script made and
# read in the same breath, another site's frame, and windows opened by a
# blank, a noopener and a named target; assigning, deleting or redefining
# them back does nothing or throws - and window.open, and document.open given
# a window's three arguments, open no window (only_this_page aborts a
# window's requests, but not what a page writes into it). And, the same
# day, every browser is launched with launch_args (above), so WebRTC could
# send nothing even with these names left: no UDP at all, and its TCP only
# to the dead proxy (measured with them left, a STUN server and a TURN
# server on this machine: 5 STUN packets and a TURN connection without the
# switches, none with them). Measured passing the route, so left as they
# are: sendBeacon and a keepalive fetch while the page lives - but NOT sent
# at pagehide or visibilitychange, as page.close() (discover_js and
# find_site_boards close each page) or a navigation to the next address ends
# the page: then they go round the route, unasked (review round 8, measured
# with these scripts on: 6 connections each way with no switches, none of
# them seen by the route, and none with launch_args, which is what keeps
# them off the network); EventSource, <a ping>,
# link and Link-header prefetch, preload and modulepreload, CSS @import and
# url(), web fonts, img srcset and picture, a CSP report, a compression
# dictionary, media, object, embed, SVG images and attributionsrc. Measured
# sending nothing at all in the headless shell, so left too: preconnect,
# dns-prefetch, prerender and next links and headers, icons, the manifest,
# PaymentRequest, fenced frames and the Reporting API (75 seconds). Not
# measured: the attribution reports Chromium would send later.
NO_UNROUTED = r"""
(() => {
  const G = globalThis, call = Reflect.apply, dp = Object.defineProperty;
  const shut = (o, n) => {
    try { if (o) dp(o, n, {value: undefined, writable: false, configurable: false, enumerable: false}); }
    catch (e) { try { o[n] = undefined; } catch (e2) {} }
  };
  // what a page could send that never passes the route (measured 2026-12-26): a WebRTC connection, a
  // fetchLater request, a WebSocketStream, a shared-storage worklet, a FedCM sign-in, an interest group or
  // an ad auction - each undefined for good
  for (const n of ['RTCPeerConnection', 'webkitRTCPeerConnection', 'RTCDataChannel', 'RTCIceCandidate',
                   'fetchLater', 'WebSocketStream', 'sharedStorage', 'SharedStorage', 'SharedStorageWorklet',
                   'IdentityCredential', 'IdentityProvider']) shut(G, n);
  const NP = G.Navigator && G.Navigator.prototype;
  if (NP) {
    shut(NP, 'credentials');
    for (const n of Object.getOwnPropertyNames(NP))
      if (/AdInterestGroup|AdAuction|^deprecated(URNToURL|ReplaceInURN)$|^createAuctionNonce$|^protectedAudience$/
          .test(n)) shut(NP, n);
  }
  // and no window of the page's own: window.open, and document.open given a window's three arguments, open
  // none (a window's documents never pass the route, and its requests are aborted)
  try { dp(G, 'open', {value: function open() { return null; }, writable: true, configurable: true,
                       enumerable: true}); } catch (e) {}
  const DP = G.Document && G.Document.prototype, dopen = DP && DP.open;
  if (typeof dopen === 'function') try {
    dp(DP, 'open', {value: function open() { return arguments.length > 2 ? null : call(dopen, this, arguments); },
                    writable: true, configurable: true, enumerable: true});
  } catch (e) {}
})();
"""
UNROUTED_NAMES = ("RTCPeerConnection", "webkitRTCPeerConnection", "RTCDataChannel", "RTCIceCandidate",
                  "fetchLater", "WebSocketStream", "sharedStorage", "SharedStorage", "SharedStorageWorklet",
                  "IdentityCredential", "IdentityProvider")
CONTEXT_SCRIPTS = (NO_WORKERS, NO_SPECULATION, NO_UNROUTED)


def no_workers(ctx) -> None:
    """No page of this (sync) context can start a worker, add speculation
    rules or open a connection the route never sees (NO_WORKERS,
    NO_SPECULATION and NO_UNROUTED, in every frame)."""
    add = getattr(ctx, "add_init_script", None)
    if callable(add):
        for script in CONTEXT_SCRIPTS:
            add(script=script)


async def no_workers_async(ctx) -> None:
    """no_workers for an async context."""
    add = getattr(ctx, "add_init_script", None)
    if callable(add):
        for script in CONTEXT_SCRIPTS:
            await add(script=script)


def top_document(route) -> bool:
    """The route's request is the page's own document - its main frame's
    navigation - not a frame's, a script's or a data request's."""
    try:
        req = route.request
        if (getattr(req, "resource_type", "") or "") != "document":
            return False
        return getattr(req.frame, "parent_frame", None) is None
    except Exception:                              # noqa: BLE001 - a request with no frame to ask
        return False


def page_refused(url: str, stopped=None, refused=None) -> str:
    """Why the page at `url` was refused while the browser opened it, or "":
    the route refused the page's own document as a challenge (`stopped`, as a
    reader's route rule keeps it: top_document and pass_through's answer),
    its host answered the page with a refusal (`refused`, note_refusal), or
    the run holds the host refused (refused_earlier). A page.goto that
    raised after any of these is the site refusing us (2026-12-26, the
    owner's "comply with cloudflare"), never a page that did not load."""
    return str((stopped or {}).get("why") or (refused or {}).get(host_of(url))
               or refused_earlier(url) or "")


def _challenge_why(url: str, title, refused: dict) -> str:
    """Why the page at `url`, titled `title`, is a refusal, or ""."""
    host = host_of(url or "")
    if host and host in (refused or {}):
        return f"{host} answered the browser with {refused[host]}"
    if isinstance(title, str) and CHALLENGE_TITLE.match(title):
        return f"{host or 'the page'} drew a challenge page ({title.strip()[:60]!r})"
    return ""


def challenged(page, refused: dict) -> None:
    """Raise Refused when the page the browser is on is a refusal: its host
    answered this page with one (note_refusal), or it is a challenge page by
    its title (CHALLENGE_TITLE). Nothing is read off it."""
    said = ""
    title = getattr(page, "title", None)
    if callable(title):
        try:
            said = title()
        except Exception:                          # noqa: BLE001 - a page between documents
            said = ""
    why = _challenge_why(getattr(page, "url", "") or "", said, refused)
    if why and "HTTP 429" not in why:            # (a 429 is the page's: note_refusal)
        note_run_refusal(getattr(page, "url", "") or "", why)
    if why:
        raise Refused(f"{why}; nothing is read off it")


async def challenge_seen(page, refused: dict) -> str:
    """challenged() for Playwright's async page (render_floor, discover_js):
    the reason the page is a refusal, or ""."""
    said = ""
    title = getattr(page, "title", None)
    if callable(title):
        try:
            said = await title()
        except Exception:                          # noqa: BLE001
            said = ""
    why = _challenge_why(getattr(page, "url", "") or "", said, refused)
    if why and "HTTP 429" not in why:            # (a 429 is the page's: note_refusal)
        note_run_refusal(getattr(page, "url", "") or "", why)
    return why


def browser_refused(url: str, reply) -> str:
    """Why the browser's answer for the document at `url` is a refusal, or
    "": refused_answer of its status and headers, and of its body when it
    answered 202 and they showed none (a SiteGround captcha sent without its
    SG-Captcha header names sgcaptcha only there). A refusal other than a
    429 refuses the host for the run (note_run_refusal)."""
    status = getattr(reply, "status", 0)
    headers = getattr(reply, "headers", None)
    no = refused_answer(status, headers)
    if not no and status == 202:
        text = getattr(reply, "text", None)
        try:
            body = text() if callable(text) else ""
        except Exception:                          # noqa: BLE001 - no body to read
            body = ""
        if isinstance(body, str):
            no = refused_answer(status, headers, body)
    if no and no != "HTTP 429":
        note_run_refusal(url, no)
    return no


async def browser_refused_async(url: str, reply) -> str:
    """browser_refused for Playwright's async reply (render_floor, discover_js)."""
    status = getattr(reply, "status", 0)
    headers = getattr(reply, "headers", None)
    no = refused_answer(status, headers)
    if not no and status == 202:
        text = getattr(reply, "text", None)
        try:
            body = await text() if callable(text) else ""
        except Exception:                          # noqa: BLE001
            body = ""
        if isinstance(body, str):
            no = refused_answer(status, headers, body)
    if no and no != "HTTP 429":
        note_run_refusal(url, no)
    return no


def available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return False
    return True


def _drawn(url: str, *, timeout_ms: int = 25000, settle_ms: int = 2200,
           want_text: bool = False, may=None,
           scroll_when=None) -> tuple[str, str, list, str, list, int, dict]:
    """Open `url` in the browser and hand back (the address its redirects
    end on, the address the drawn page says it is, its links as [href, text]
    pairs, and - only when asked - its visible text and the addresses of
    its frames, the HTTP status the page answered, 0 when the browser
    gave none, and - only when asked - {"scripts": addresses its scripts and
    lazy frames load, "tags": its custom elements' names}).

    THE ONE PLACE A PAGE IS DRAWN HERE. fetch_rendered and fetch_page both
    come through it, so the three robots.txt layers below hold for both and
    a second reader cannot grow its own, weaker copy of them."""
    # ROBOTS.TXT, AT EVERY STEP A BROWSER TAKES ON ITS OWN (owner's ruling,
    # 2026-10-09; scripts/robots.py). A browser follows redirects and scripts
    # without asking anybody, and Playwright's router sees only the first URL
    # of a server redirect (measured: a 302 to a refused host loaded anyway).
    # So, four layers:
    #   1. the address's own redirects are walked first, each hop asked, no
    #      body read, and the browser opens where they end;
    #   2. EVERY REQUEST the page makes after that - a navigation, a frame,
    #      a script, a stylesheet, an XHR or fetch to a JSON endpoint - is
    #      asked before it is made, and refused ones are aborted (2026-12-25,
    #      the owner's "comply with cloudflare": Cloudflare asked that robots.txt
    #      be obeyed for every request, JSON and API endpoints included, and
    #      this asked only of a 'document'; only_allowed), and EVERY REDIRECT
    #      HOP of each is asked the same way before it is sent (pass_through,
    #      2026-12-25: the router's one-address limit above held for every
    #      script, frame and XHR until then);
    #   3. the page we read from must itself be one we may read, or nothing
    #      read off it is kept;
    #   4. a document the site answered with a refusal (refused_answer: 401,
    #      403, 429, cf-mitigated) or a challenge page raises Refused, and
    #      every later request to that host is aborted (2026-12-25) - a
    #      challenge the route recognised in the page's own document is
    #      aborted before the browser has it, and raises Refused too, not "did
    #      not load" (pass_through, page_refused; 2026-12-26).
    here = str(__import__("pathlib").Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import ats
    import robots
    # `may(u)` is a caller's own rule for where the walk may go (the page
    # reader's: still on the company's own site). It is asked of every
    # redirect hop before the browser opens, and of the address the drawn
    # page ends on, before anything is read off it.
    # A HOST REFUSED THIS RUN IS NOT OPENED (2026-12-25, the owner's "comply
    # with cloudflare"): not walked, not drawn - asked before anything leaves
    earlier = refused_earlier(url)
    if earlier:
        raise Refused(f"refused earlier this run: {_said_host(url)} ({earlier}); "
                      f"{url} is not opened")
    url = ats.resolve(url, may=may)
    earlier = refused_earlier(url)
    if earlier:
        raise Refused(f"refused earlier this run: {_said_host(url)} ({earlier}); "
                      f"{url} is not opened")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:                    # pragma: no cover
        raise RenderUnavailable("playwright is not installed") from exc

    # hosts that answered this page's browser with a refusal (refused_answer):
    # nothing more is asked of them from this page
    refused: dict = {}
    # the page's own document, aborted by the route as a challenge
    # (pass_through): the page is a refusal, whatever the browser then shows
    stopped: dict = {}

    def only_allowed(route):
        no = route_rule(route, refused)
        if no and top_document(route):
            stopped.setdefault("why", no)

    def heard(resp):
        note_refusal(resp, refused)

    def refused_page():
        # (the page's own document refused by the route, then the page as
        # the browser drew it: challenged)
        if stopped.get("why"):
            raise Refused(f"{url} answered the browser with {stopped['why']}; nothing is read off it")
        challenged(page, refused)

    text, frames, status, embeds = "", [], 0, {}
    with sync_playwright() as p:
        # no secret in its environment, and no site it can reach itself (launch_args)
        browser = p.chromium.launch(env=browser_env(), args=launch_args())
        # (no service worker, no WebSocket, no other window, no worker:
        # no_sockets, only_this_page, no_workers)
        ctx = browser.new_context(user_agent=UA, service_workers="block",
                                  viewport={"width": 1280, "height": 1000})
        no_sockets(ctx)
        only_this_page(ctx)
        no_workers(ctx)
        page = ctx.new_page()
        page.route("**/*", only_allowed)
        if callable(getattr(page, "on", None)):
            page.on("response", heard)
        try:
            try:
                reply = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            except Exception:
                # A DOCUMENT THE ROUTE REFUSED IS THE SITE REFUSING US, NOT A
                # PAGE THAT DID NOT LOAD (2026-12-26, the owner's "comply with
                # cloudflare"): an aborted navigation makes goto raise, before
                # anything below could read the refusal
                why = page_refused(url, stopped, refused)
                if why:
                    raise Refused(f"{url} answered the browser with {why}; nothing is read off it") from None
                raise
            status = int(getattr(reply, "status", 0) or 0)
            # THE BROWSER'S OWN ANSWER, read before anything else is waited
            # for: a refusal raises here, and the page is not left to run
            no = browser_refused(url, reply) or stopped.get("why", "")
            if no:
                raise Refused(f"{url} answered the browser with {no}; nothing is read off it")
            try:
                page.wait_for_load_state("networkidle", timeout=12000)
            except Exception:
                pass                              # some boards never go idle
            page.wait_for_timeout(settle_ms)
            refused_page()
            robots.check(page.url)
            if may is not None:
                may(page.url)                     # a script can send a browser on

            def read_links():
                return page.eval_on_selector_all(
                    "a[href]",
                    "els => els.map(e => [e.getAttribute('href') || '', "
                    "(e.innerText || '').trim()])")

            def read_text(embeds):
                # what scripts and lazy frames will load, and the custom
                # elements a script draws into (_EMBEDS), read off the page
                # as drawn (after a scroll, added to what the first read found)
                more = page.evaluate(_EMBEDS, [list(SCRIPT_ADDRESS_ATTRS), MAX_TAGS]) or {}
                if isinstance(more, dict):
                    for k in ("scripts", "tags"):
                        have = embeds.setdefault(k, [])
                        have += [x for x in more.get(k) or [] if x not in have]
                # what a person sees: innerText leaves out scripts, styles
                # and anything the page hides - and a menu's choices
                # (NOT_TEXT), hidden for the read and put back in the same
                # script, so the page is the same page after it
                return embeds, page.evaluate(_READ_WITHOUT_MENUS, list(NOT_TEXT)) or ""

            links = read_links()
            if want_text:
                embeds, text = read_text({})
                if scroll_when is not None and scroll_when(text):
                    # a list that loads when it is scrolled to (SCROLL_STEPS);
                    # a script that sends the page on mid-scroll ends the
                    # scroll, not the read: where it went is asked below
                    try:
                        page.evaluate(_SCROLL, [SCROLL_STEPS, SCROLL_PAUSE_MS])
                    except Exception:
                        pass
                    try:
                        page.wait_for_load_state("networkidle", timeout=SCROLL_IDLE_MS)
                    except Exception:
                        pass
                    page.wait_for_timeout(SCROLL_SETTLE_MS)
                    refused_page()
                    robots.check(page.url)
                    if may is not None:
                        may(page.url)
                    links = read_links()
                    embeds, text = read_text(embeds)
                # a board in a frame has no link on the page: its address is
                # how the reader knows a board is there (never opened here)
                frames = page.eval_on_selector_all(
                    "iframe[src]", "els => els.map(e => e.getAttribute('src') || '')")
            landed = page.url
        finally:
            browser.close()
    return url, landed, links, text, frames, status, embeds


def _join(base: str, ref: str) -> str:
    """urljoin, or "" for an address that cannot be joined: a page can write
    'http://[x' as an href, urljoin raises on it, and one such link anywhere
    on a page must not make the whole page unreadable."""
    try:
        return urllib.parse.urljoin(base, ref)
    except ValueError:
        return ""


def fetch_page(url: str, *, timeout_ms: int = 25000,
               settle_ms: int = 2200, may=None, scroll_when=None) -> dict:
    """{url, text, links, frames, scripts, tags}: the drawn page's own
    address, its visible text (a menu's choices left out: NOT_TEXT), its
    links as (text, absolute address) pairs, its frames' addresses, the
    absolute addresses its scripts and lazy frames load (SCRIPT_ADDRESS_ATTRS)
    and its custom elements' names. For scripts/page_reader.py, which reads a
    page that lists its roles as plain text; nothing here decides what is a
    job.

    A PAGE THAT ANSWERED AN ERROR IS NOT A PAGE (HTTP 400 and up: a bot wall's
    403, a 404, a 503). It raises, so the reader never sends it to a model and
    never records a read off it: what the browser drew there is the error's
    own text, and "no roles listed" would be a zero made of a refusal. A
    401, 403 or 429, a cf-mitigated header or a challenge page raises
    Refused (a ValueError) before the page is waited on (_drawn, 2026-12-25).

    `may(u)` raises to refuse an address: asked of every redirect hop and of
    the address the drawn page ends on (_drawn). `scroll_when(text)`, when
    given, says from the first read's text whether the page is scrolled to
    the bottom and read again (a list that loads when scrolled to: _SCROLL)."""
    _, landed, links, text, frames, status, embeds = _drawn(
        url, timeout_ms=timeout_ms, settle_ms=settle_ms, want_text=True, may=may,
        scroll_when=scroll_when)
    if status >= 400:
        raise ValueError(f"the page answered HTTP {status}")
    pairs = [(re.sub(r"\s+", " ", raw or "").strip(), _join(landed, href))
             for href, raw in links if href]
    embeds = embeds if isinstance(embeds, dict) else {}
    return {"url": landed, "text": text,
            "frames": [u for u in (_join(landed, f) for f in frames if f) if u],
            "links": [(t, u) for t, u in pairs if u],
            "scripts": [u for u in (_join(landed, s) for s in embeds.get("scripts") or []
                                    if isinstance(s, str) and s) if u],
            "tags": [t.lower() for t in embeds.get("tags") or []
                     if isinstance(t, str) and "-" in t][:MAX_TAGS]}


def fetch_rendered(url: str, *, timeout_ms: int = 25000,
                   settle_ms: int = 2200) -> list[dict]:
    """Return [{title, location, url}] from a rendered careers page.

    Only for a page whose plain read was not refused (refusal); a page that
    refuses the browser raises Refused and nothing is parsed off it (_drawn,
    2026-12-25, the owner's "comply with cloudflare")."""
    # relative links are joined to where the redirects ended, as they
    # always were here
    url, _, links, _, _, _, _ = _drawn(url, timeout_ms=timeout_ms, settle_ms=settle_ms)
    out, seen = [], set()

    # THE COUNT RULE LIVES IN ats.py AND IS IMPORTED, NOT COPIED. This
    # extractor has its own NAV filter and never learned that a count is not a
    # job title, so Nutanix came back as hiring "102 open vacancies in Sales".
    # ats.fetch_html_titles has refused that shape since the LinkedIn browse
    # rail put "Engineer jobs 555,845 open jobs" on the public board - and a
    # rule that only one of two extractors knows is a rule with a hole in it.
    #
    # THAT SENTENCE WAS WRITTEN HERE AND THEN IGNORED, one file over. strip_cta
    # was added to fetch_html_titles alone to take Adobe's "Apply Now" off the
    # front of nine job titles, and the very next rebuild published all nine
    # unchanged - because Adobe's board is JavaScript and comes through THIS
    # extractor, not that one. The commit message said they would correct on
    # the next run. They did not.
    from ats import _JOB_COUNT, strip_cta

    for href, raw in links:
        raw = re.sub(r"\s+", " ", raw or "").strip()
        if not (6 <= len(raw) <= 160) or NAV.match(raw):
            continue
        if _JOB_COUNT.search(raw):
            continue
        if not (JOB_HREF.search(href or "") and TITLEISH.search(raw)):
            continue
        # Before the split, not after: "Apply Now" sits in front of the title
        # and would otherwise be what split_location reads as the head.
        raw = strip_cta(raw)
        title, loc = split_location(raw)
        if not TITLEISH.search(title):
            title, loc = raw, ""      # never lose a role to an over-eager split
        if not (5 <= len(title) <= 120):
            continue
        key = title.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({"title": title, "location": loc,
                    "url": urllib.parse.urljoin(url, href)})
    if len(out) < 2:
        raise ValueError("no enumerable job links in the rendered page")
    return out


if __name__ == "__main__":
    if not available():
        print("playwright not installed", file=sys.stderr)
        raise SystemExit(2)
    for u in sys.argv[1:]:
        try:
            jobs = fetch_rendered(u)
            print(f"{u}: {len(jobs)} titles")
            for j in jobs[:6]:
                print(f"   {j['title'][:70]}")
        except Exception as exc:
            print(f"{u}: {exc}")
