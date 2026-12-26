#!/usr/bin/env python3
"""Read an exhibitor floor that only draws in a browser.

    python3 scripts/render_floor.py --list                 # the floors that need one
    python3 scripts/render_floor.py --tag "ICC 2026"       # look
    python3 scripts/render_floor.py --all --write          # stage what reads

WHY. 29 catalogue rows hold an exhibitor list in a floor-plan app -
MapYourShow, a2z, eventScribe, goeshow, ExpoCad, Map Dynamics - whose page is
a shell the crawler reads as nothing; the names arrive from JavaScript.
sweep_exhibitors can only say "js-walled", which is true and produces no
company. A browser draws them.

WHAT IT KEEPS FROM THE CRAWLER, so a rendered floor is held to the same bar
as a fetched one:
  - robots.txt is asked at every hop, the way render_fetch and discover_js
    ask it: the address's redirects are walked first (ats.resolve), EVERY
    request the router sees a refused url for is aborted - the floor app's
    JSON and API calls included, not only its documents (2026-12-25, the
    owner's "comply with cloudflare") - and nothing is kept from a page whose
    final url is refused. The user agent names us.
  - a floor that refuses the browser is a refusal: a document answered 401,
    403 or 429, a cf-mitigated header, or a challenge page by its title
    (render_fetch.refused_answer, challenge_seen) is not read, and nothing
    more is asked of that host from the page (2026-12-25).
  - the names go through sweep_exhibitors' own harvest(), suspicious(),
    quality() and merge_into(): the same filters, the same grade, the same
    rule that a refusal never overwrites a find. A floor graded menu or
    mixed is staged for the reader, who decides, as with any other floor.
  - an edition check: an address that names a year other than the row's tag
    is not read, because its companies would be tagged with an edition they
    did not attend (the five rows rolled on 2026-10-14 are the reason).

WHAT IT DOES NOT DO. It does not log in, solve a challenge or pass as plain
Chrome; a floor behind any of those is reported as such. It clicks only
controls whose text asks to show more of the same list ("show all", "load
more", "view all"), scrolls, and reads the page and its frames once.

Optional, like discover_js: Playwright never enters refresh or the build.
  pip install playwright && python -m playwright install chromium
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import pathlib
import re
import sys
from urllib.parse import urljoin

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "scripts"))

import ats                                                     # noqa: E402
import render_fetch                                            # noqa: E402
import robots                                                  # noqa: E402
import sweep_exhibitors as sw                                  # noqa: E402

# ONE HONEST IDENTITY (2026-12-25, the owner's "comply with cloudflare"):
# every browser of ours sends render_fetch.UA, the govtech-dock User-Agent
# /crawler shows, never a string of its own that could drift from it.
UA = render_fetch.UA
MORE = re.compile(r"^\s*(show|view|see|load)\s+(all|more)\b", re.I)
# a floor of a thousand loads "Load More Results" four or five times, after a
# press or two spent on controls that redraw the same batch
MAX_CLICKS = 20
# AN INFINITE-SCROLL LIST LOADS AS IT IS SCROLLED, and one scroll is not
# the list. NCSL's EXPOCAD directory rendered exactly 100 exhibitors and
# stopped at "Distilled Spirits Council" - the letter D - because this
# scrolled once and quit unless a "show more" button had been clicked
# (2026-10-20; IACLEA's floor stopped at "KeyTrak" the same way). So it
# keeps scrolling - the window and every scrollable box on the page - while
# the page keeps growing, and stops when a round adds nothing or at the bound.
MAX_SCROLLS = 40
SIZE_JS = ("() => document.querySelectorAll('a, li, tr, [role=row]').length"
           " + document.documentElement.scrollHeight")
SCROLL_ALL_JS = ("() => { window.scrollTo(0, document.documentElement.scrollHeight);"
                 " for (const el of document.querySelectorAll('*')) {"
                 " if (el.scrollHeight > el.clientHeight + 40) el.scrollTop = el.scrollHeight; } }")


def keep_scrolling(clicked: bool, grew: bool, rounds: int) -> bool:
    """Another round: a "show more" was clicked or the list grew, within the bound."""
    return rounds < MAX_SCROLLS and (clicked or grew)


def control_key(txt: str, href: str | None) -> tuple[str, str]:
    """What makes two "show more" controls the same control."""
    return (re.sub(r"\s+", " ", txt or "").strip().lower(), href or "")


# A "LOAD MORE" IS GIVEN TIME TO LOAD. One reading 1.5 seconds after the
# press spent a control whose batch took two, and the floor stopped after one
# batch (second review, 2026-10-26: 2 of 10 batches on a 2-second fake).
GROW_WAIT_MS = 8000
GROW_STEP_MS = 500


def same_document(a: str | None, b: str | None) -> bool:
    """Two addresses name one document: they differ, at most, after the #."""
    return (a or "").split("#", 1)[0] == (b or "").split("#", 1)[0]


def leaves(href: str | None, home: str) -> bool:
    """A link to another page: "See All Speakers", "View All Sessions"."""
    if not href or href.startswith(("#", "javascript:")):
        return False
    return not same_document(urljoin(home, href), home)


async def expand(page) -> bool:
    """Press "show more" and scroll until the list stops growing. False when
    a control took the page somewhere else and it could not come back.

    A CONTROL THAT ADDED NOTHING IS NOT PRESSED AGAIN. MapYourShow puts a
    "Show All" letter filter above its "Load More Results" button, and both
    read as "show more": this pressed the first one every round, which redrew
    the same first batch, so FDIC's 924 exhibitors were read as the 198 from
    1-9 to D and DISTRIBUTECH's stopped at E (2026-10-25). Now a press that
    does not grow the page within GROW_WAIT_MS spends that control, and the
    next round reaches the one that does: four presses of "Load More
    Results" read FDIC to Z.

    "MORE OF THIS LIST" STAYS ON THIS PAGE. Once the first control was spent
    the next match was pressed, and on a floor that also links "See All
    Speakers" that was a link to the speakers, whose names would have been
    staged as the floor (second review, 2026-10-26). A link to another page
    is never pressed; a button that navigates is taken back from and spent.
    """
    spent: set = set()
    home = page.url
    seen = await page.evaluate(SIZE_JS)
    for rounds in range(1, MAX_SCROLLS + 1):
        clicked = False
        for el in (await page.query_selector_all("button, a, [role=button]")
                   if rounds <= MAX_CLICKS else []):
            try:
                txt = (await el.inner_text()).strip()
            except Exception:                                  # noqa: BLE001
                continue
            if not (MORE.match(txt) and len(txt) < 30):
                continue
            grew_now = False
            try:
                href = await el.get_attribute("href")
                key = control_key(txt, href)
                if key in spent or leaves(href, home) or not await el.is_visible():
                    continue
                before = await page.evaluate(SIZE_JS)
                await el.click(timeout=3000)
                clicked = True
                for _ in range(GROW_WAIT_MS // GROW_STEP_MS):
                    await page.wait_for_timeout(GROW_STEP_MS)
                    if not same_document(page.url, home):
                        break
                    if await page.evaluate(SIZE_JS) > before:
                        grew_now = True
                        break
            except Exception:                                  # noqa: BLE001
                continue
            if not grew_now:
                spent.add(key)
            if not same_document(page.url, home):
                try:
                    await page.go_back(wait_until="domcontentloaded", timeout=20000)
                    await page.wait_for_timeout(1500)
                except Exception:                              # noqa: BLE001
                    pass
                if not same_document(page.url, home):
                    return False
            break
        await page.mouse.move(640, 500)
        await page.mouse.wheel(0, 20000)
        await page.evaluate(SCROLL_ALL_JS)
        await page.wait_for_timeout(1200)
        now = await page.evaluate(SIZE_JS)
        grew, seen = now > seen, max(seen, now)
        if not keep_scrolling(clicked, grew, rounds):
            break
    return True


def address(c: dict) -> str | None:
    return c.get("exhibitor_url") or c.get("exhibitor_url_candidate")


def other_edition(url: str, tag: str | None) -> str | None:
    """A year in the address that is not the tag's, or None."""
    ty = re.findall(r"20[2-3]\d", tag or "")
    uy = set(re.findall(r"(?<!\d)(20[2-3]\d)(?!\d)", url or ""))
    if ty and uy and ty[-1] not in uy:
        return sorted(uy)[0]
    return None


def floor_file(tag) -> pathlib.Path:
    """Where a floor read for `tag` is staged (data/exhibitors_<tag>.json)."""
    safe = re.sub(r"[^A-Za-z0-9]+", "_", str(tag)).strip("_")
    return DATA / f"exhibitors_{safe}.json"


def held_after_refusal(tag) -> dict | None:
    """The `held_after_refusal` mark (conference_trace.HOLD_KEY) on the floor
    staged for `tag`, or None. Such a floor was read after its site refused
    the crawler, and is held unshipped until an honest read finds its names."""
    import conference_trace
    try:
        d = json.loads(floor_file(tag).read_text())
    except (OSError, ValueError):
        return None
    mark = d.get(conference_trace.HOLD_KEY) if isinstance(d, dict) else None
    return mark if isinstance(mark, dict) else None


def left_alone(c: dict) -> str:
    """Why this floor is not drawn at all, or "" (2026-12-25, the owner's
    "comply with cloudflare": a site that refused the crawler is left alone,
    never read from another machine, network or browser). A floor whose
    staged file carries held_after_refusal is one such site: its names came
    from a read after a refusal, and a browser here would be that read again;
    so is a floor whose host ats holds refused for the run."""
    mark = held_after_refusal(c.get("event_tag"))
    if mark is not None:
        return f"held after a refusal ({str(mark.get('refused') or 'the site refused the crawler')[:70]})"
    earlier = render_fetch.refused_earlier(address(c) or "")
    if earlier:
        return f"refused earlier this run ({earlier[:70]})"
    return ""


def walled(conf: list, tag: str | None = None) -> list:
    rows = [c for c in conf if c.get("fetchability") == "js-walled" and address(c)
            and not sw.never_swept(c)]
    return [c for c in rows if c.get("event_tag") == tag] if tag else rows


async def render(url: str) -> tuple[str, str | None]:
    """(the page and its frames' html, why not). robots.txt at every hop."""
    from playwright.async_api import async_playwright
    # A HOST REFUSED THIS RUN IS NOT OPENED (2026-12-25, "comply with
    # cloudflare"): not walked, not drawn (render_fetch.refused_earlier)
    earlier = render_fetch.refused_earlier(url)
    if earlier:
        return "", f"refused earlier this run ({earlier[:80]}); not opened"
    try:
        url = await asyncio.to_thread(ats.resolve, url)
    except ats.RobotsRefused:
        return "", "robots.txt asks crawlers not to read this site"
    except Exception as exc:                                   # noqa: BLE001
        return "", f"{type(exc).__name__}: {str(exc)[:80]}"
    earlier = render_fetch.refused_earlier(url)
    if earlier:
        return "", f"refused earlier this run ({earlier[:80]}); not opened"
    async with async_playwright() as p:
        # no secret in it, and no site it can reach itself (render_fetch.launch_args)
        browser = await p.chromium.launch(env=render_fetch.browser_env(), args=render_fetch.launch_args())
        try:
            # no service worker, no WebSocket, no other window, no worker
            # (2026-12-25, "comply with cloudflare": render_fetch.no_sockets,
            # only_this_page, no_workers)
            ctx = await browser.new_context(user_agent=UA, service_workers="block",
                                            viewport={"width": 1280, "height": 1000})
            await render_fetch.no_sockets_async(ctx)
            await render_fetch.only_this_page_async(ctx)
            await render_fetch.no_workers_async(ctx)
            page = await ctx.new_page()

            # hosts that answered this page with a refusal (render_fetch.note_refusal)
            refused: dict = {}
            # the floor's own document, aborted by the route as a challenge
            # (render_fetch.pass_through_async, 2026-12-26)
            stopped: dict = {}

            async def only_allowed(route):
                # EVERY REQUEST, not only a document (2026-12-25, the owner's
                # "comply with cloudflare"): a floor app's list arrives from
                # its JSON API, and that call is a request like any other
                # (and nothing to a host refused for the run: may_ask)
                # (and every redirect hop of it, asked before it is sent, and a
                # challenge never handed to the browser:
                # render_fetch.pass_through_async)
                req = route.request
                if not render_fetch.may_ask(req.url, refused) or not await asyncio.to_thread(
                        robots.allowed, req.url):
                    await route.abort("blockedbyclient")
                else:
                    no = await render_fetch.pass_through_async(route, refused)
                    if no and render_fetch.top_document(route):
                        stopped.setdefault("why", no)

            async def refused_now() -> str:
                # the floor's own document refused by the route, then the page
                # as the browser drew it (render_fetch.challenge_seen: its host
                # answered this page with a refusal, or a challenge title),
                # then its host refused this run by another door
                if stopped.get("why"):
                    return f"the floor answered the browser with {stopped['why']}"
                why = await render_fetch.challenge_seen(page, refused)
                if why:
                    return why
                earlier = render_fetch.refused_earlier(page.url)
                return f"the floor's site refused the crawler this run ({earlier[:80]})" if earlier else ""
            await page.route("**/*", only_allowed)
            page.on("response", lambda resp: render_fetch.note_refusal(resp, refused))
            try:
                reply = await page.goto(url, wait_until="domcontentloaded", timeout=40000)
            except Exception as exc:                           # noqa: BLE001
                # A FLOOR THE ROUTE REFUSED IS A REFUSAL, NOT A PAGE THAT DID
                # NOT LOAD (2026-12-26, "comply with cloudflare"):
                # render_fetch.page_refused
                why = render_fetch.page_refused(url, stopped, refused)
                if why:
                    return "", f"the floor answered the browser with {why}; nothing is read off it"
                return "", f"the page did not load: {str(exc)[:80]}"
            no = await render_fetch.browser_refused_async(url, reply) or stopped.get("why", "")
            if no:
                return "", f"the floor answered the browser with {no}; nothing is read off it"
            try:
                await page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:                                  # noqa: BLE001
                pass
            await page.wait_for_timeout(2500)
            # A REFUSAL IS ASKED BEFORE robots.txt IS (2026-12-26, "comply with
            # cloudflare"; review round 8): the floor's own document refused by
            # the route while it drew, its host refusing the page (a frame, an
            # XHR or an <object> the route refused as a challenge) or the run,
            # a challenge title. robots.allowed answers no for a host refused
            # this run, so asked first it told each of those as robots.txt
            # closing the page.
            no = await refused_now()
            if no:
                return "", f"{no}; nothing is read off it"
            if not await asyncio.to_thread(robots.allowed, page.url):
                return "", "robots.txt asks crawlers not to read the page it landed on"
            if not await expand(page):
                return "", "a control on the page left the list, and the browser could not come back to it"
            no = await refused_now()
            if no:
                return "", f"{no}; nothing is read off it"
            parts = [await page.content()]
            for fr in page.frames[1:]:
                try:
                    if not render_fetch.may_ask(fr.url, refused):
                        continue                               # a frame that refused us
                    if await asyncio.to_thread(robots.allowed, fr.url):
                        parts.append(await fr.content())
                except Exception:                              # noqa: BLE001
                    continue
            return "\n".join(parts), None
        finally:
            await browser.close()


def staged_for(c: dict, html: str, why: str | None, url: str) -> dict:
    """The staged record, exactly as sweep_exhibitors.sweep() would write it."""
    st = {"event_tag": c.get("event_tag"), "conference": c.get("conference"), "found": False,
          "source_url": url, "source_note": "", "exhibitors": [], "why": None}
    if why:
        st["why"] = why
        return st
    names = sw.harvest(html, sw.host_of(c.get("event_tag")))
    doubt = sw.suspicious(names)
    grade, note = sw.quality(names)
    if not doubt and grade == "doubtful":
        doubt = f"this url is the association's own site rather than a list of who exhibits at it ({note})"
    if doubt or len(names) < sw.MIN_NAMES:
        st["why"] = doubt or f"the rendered page held {len(names)} name(s), fewer than {sw.MIN_NAMES}"
        st["source_note"] = (f"rendered in a browser by scripts/render_floor.py; {len(names)} "
                             f"candidate name(s) after filtering. Not staged: {st['why']}")
        return st
    st["found"] = True
    st["quality"] = grade
    st["exhibitors"] = sorted(names, key=lambda r: r["name"].lower())
    st["source_note"] = (f"Rendered in a browser from {url} by scripts/render_floor.py "
                         f"(robots.txt asked at every hop). {len(names)} name(s), "
                         f"{sum(1 for n in names if n['website'])} with a website the page "
                         f"linked. Quality: {grade} ({note}). Names only.")
    return st


def add_to(st: dict, out: pathlib.Path) -> dict | None:
    """A browser read ADDS to a floor already staged, never replaces it.

    On 2026-10-15 the first --all run put a 22-item menu over WEFTEC's 1,142
    read names and IAFC FRI's 302 with 201, because a floor-plan app's address
    is not the only way a floor was ever read. sweep_exhibitors.merge_into is
    the one rule for both readers since 2026-10-28 (the static sweep replaced
    a find too): the old rows keep their names, websites and rulings; what the
    browser saw that they lack is added, unjudged, for the reader. None means
    nothing new to write.
    """
    return sw.merge_into(st, out, how=f"read in a browser from {st.get('source_url')} "
                                      f"by scripts/render_floor.py")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--tag")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    conf = json.loads((DATA / "conferences.json").read_text())["conferences"]
    todo = walled(conf, a.tag)
    if a.list or not (a.all or a.tag):
        for c in todo:
            print(f"  {str(c.get('event_tag'))[:30]:32} {address(c)[:70]}")
        print(f"\n{len(todo)} floor(s) need a browser. --all or --tag to read, --write to stage.")
        return 0
    found = 0
    for c in todo:
        url, tag = address(c), c.get("event_tag")
        alone = left_alone(c)
        if alone:
            print(f"  skipped  {str(tag)[:30]:32} {alone[:90]}")
            continue
        yr = other_edition(url, tag)
        if yr:
            print(f"  skipped  {str(tag)[:30]:32} the address is the {yr} edition's, the tag is not")
            continue
        html, why = asyncio.run(render(url))
        st = staged_for(c, html, why, url)
        if st["found"]:
            found += 1
            print(f"  {st['quality']:8} {str(tag)[:30]:32} {len(st['exhibitors']):4} name(s)")
        else:
            print(f"  refused  {str(tag)[:30]:32} {str(st['why'])[:70]}")
        if a.write:
            out = floor_file(tag)
            st = add_to(st, out)
            if st is None:
                continue
            tmp = out.with_suffix(".tmp")
            tmp.write_text(json.dumps(st, indent=1) + "\n")
            json.loads(tmp.read_text())
            tmp.replace(out)
    print(f"\n  {found} floor(s) rendered and staged" + ("" if a.write else " (look only; --write)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
