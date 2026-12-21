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
deliberate refusal and goes to the manual worklist.

It returns nothing rather than something dubious. Under two plausible titles it
raises, because one match on a careers page is far more often a stray link than
a real listing.
"""
from __future__ import annotations

import os
import re
import pathlib
import sys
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
    # So, three layers:
    #   1. the address's own redirects are walked first, each hop asked, no
    #      body read, and the browser opens where they end;
    #   2. any page navigation after that (a script's redirect, a frame) is
    #      asked before it is made, and refused ones are aborted;
    #   3. the page we read from must itself be one we may read, or nothing
    #      read off it is kept.
    here = str(__import__("pathlib").Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import ats
    import robots
    # `may(u)` is a caller's own rule for where the walk may go (the page
    # reader's: still on the company's own site). It is asked of every
    # redirect hop before the browser opens, and of the address the drawn
    # page ends on, before anything is read off it.
    url = ats.resolve(url, may=may)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:                    # pragma: no cover
        raise RenderUnavailable("playwright is not installed") from exc

    def only_allowed(route):
        req = route.request
        if req.resource_type == "document" and not robots.allowed(req.url):
            route.abort("blockedbyclient")
        else:
            route.continue_()

    text, frames, status, embeds = "", [], 0, {}
    with sync_playwright() as p:
        browser = p.chromium.launch(env=browser_env())    # no secret in its environment
        ctx = browser.new_context(user_agent=UA,
                                  viewport={"width": 1280, "height": 1000})
        page = ctx.new_page()
        page.route("**/*", only_allowed)
        try:
            reply = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            status = int(getattr(reply, "status", 0) or 0)
            try:
                page.wait_for_load_state("networkidle", timeout=12000)
            except Exception:
                pass                              # some boards never go idle
            page.wait_for_timeout(settle_ms)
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
    own text, and "no roles listed" would be a zero made of a refusal.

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
    """Return [{title, location, url}] from a rendered careers page."""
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
