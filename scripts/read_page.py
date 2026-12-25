#!/usr/bin/env python3
"""Print a page's visible text, the way the crawler reads it.

    python3 scripts/read_page.py https://example.org/exhibitors
    python3 scripts/read_page.py https://example.org/ --links      # its links too
    python3 scripts/read_page.py https://example.org/ --max 20000

FOR THE RESEARCH AGENTS, so a research pass reads the web the way the nightly
crawl does: through ats._page, which asks robots.txt at every redirect hop and
names this crawler (owner's ruling, 2026-10-09). The card research of
2026-08-23 used curl with a Chrome user agent, which the identity rule now
forbids, and WebFetch, which is somebody else's crawler. An agent that needs a
page runs this instead. It writes nothing but to stdout.

A page the crawler may not read says so and exits 3; a page that did not
answer says why and exits 2. Both are facts to report, not to work around.

FOR THE WEEKLY CONFERENCE SCRUB TOO (2026-12-16), which runs on GitHub's
machines with nobody watching: `read(url, max_chars)` is the same fetch as a
function, answering with a STATUS instead of printing - ok, robots, http_403,
http_429 (with the server's retry_after), http_<N>, network, thin or not_html -
so a refusal is listed and rested, never tried again another way. It never
fetches a PDF, a document, a spreadsheet, an archive, a calendar file or an
image (nothing here can read one, and the model is sent text only) - nor a
redirect hop to one, refused before it is asked for - and it takes only a page
served as HTML. `keep_to` (the dates stage, round 4) keeps every hop on one
registered domain: a link followed on an organiser's own site that redirects
anywhere else is refused before it is asked for (status off_site). The command line above prints exactly what it
printed before read() existed, with the same exit codes, so the hand agents'
reading is unchanged (check_read_page_answers_with_a_status_and_prints_as_before).
"""
from __future__ import annotations

import argparse
import html as html_lib
import pathlib
import re
import sys
import urllib.parse as up

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import ats                                                      # noqa: E402
import fetch_profiles as fp                                     # noqa: E402

# NEVER FETCHED, by the address's own ending: nothing in this repository reads
# their text (there is no PDF reader, and llm.ask sends text only), so a fetch
# would only spend the organiser's bandwidth and our minutes. Such a link is
# still LISTED on the page that carries it: a prospectus can land as a link.
NOT_PAGES = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".zip", ".ics", ".ppt", ".pptx",
             ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif", ".ico", ".mp3", ".mp4")
# what a page is served as. XHTML is HTML for this purpose: a site that serves
# its pages so is still a site of pages (the break-test of 2026-12-16)
HTML_TYPES = ("text/html", "application/xhtml+xml")
# fewer characters than this is a page a script draws, or an empty shell: not
# sent to the model (it costs money and reads nothing), listed instead
THIN = 200
STATUSES = ("ok", "robots", "http_403", "http_429", "network", "thin", "not_html",
            "off_site")                                                  # and http_<N>


def title_of(body: str) -> str:
    """THE TITLE, which text_of drops with the rest of <head>. It is often the
    one place a site spells its own name out ("AAAE - American Association
    of Airport Executives"), and the identity rule turns on that."""
    m = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
    return re.sub(r"\s+", " ", html_lib.unescape(m.group(1))).strip()[:200] if m else ""


def links_of(body: str, final: str) -> list[tuple[str, str, bool]]:
    """EVERY LINK, as (address, its words, on this site?), in page order, each
    address once. fetch_profiles.links keeps same-site links only, which is
    right for a company profile and wrong here: an exhibitor list sits on a2z,
    MapYourShow or the show's own domain, and the pilot read of ten conference
    sites saw the button text ("LIVE FLOOR PLAN AND EXHIBITOR LIST") and never
    its address."""
    host = up.urlsplit(final).netloc.lower()
    seen, out = set(), []
    for m in re.finditer(r'<a\b[^>]*href\s*=\s*["\']([^"\']+)["\'][^>]*>(.*?)</a>', body, re.I | re.S):
        href = up.urljoin(final, html_lib.unescape(m.group(1)).strip())
        if not href.startswith("http") or href in seen:
            continue
        seen.add(href)
        words = re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", m.group(2)))).strip()[:80]
        out.append((href, words, up.urlsplit(href).netloc.lower() == host))
    return out


def not_a_page(url: str) -> str:
    """Why `url` is never fetched (its address ends in a file kind), or ""."""
    try:
        path = up.urlsplit(url or "").path.lower()
    except ValueError:
        return ""
    for end in NOT_PAGES:
        if path.endswith(end):
            return f"a {end[1:].upper()} file: never fetched, listed instead"
    return ""


class NotAPage(Exception):
    """A redirect hop to an address that names a file (not_a_page), refused BEFORE
    anything is sent to it."""


def _refuse_files(u: str) -> None:
    """ats.follow's `may` for read(): asked of every hop before its robots.txt and
    before the request. Checking only the first address let a link to
    /prospectus that redirects to /files/prospectus.pdf fetch the whole PDF and
    refuse it afterwards (round-1 review of the weekly scrub, 2026-12-16)."""
    why = not_a_page(u)
    if why:
        raise NotAPage(f"a redirect to {u[:160]}: {why}")


class LeadsOff(Exception):
    """A hop off the registered domain a caller keeps to (read's `keep_to`),
    refused BEFORE anything is sent to it."""


def on_domain(url: str, domain: str) -> bool:
    """Is `url` on the registered domain `domain` (itself or a name under it)?"""
    try:
        host = (up.urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return False
    return bool(domain) and (host == domain or host.endswith("." + domain))


def _status_of(exc: Exception) -> tuple[str, float | None, str]:
    """(status, retry_after, why) for a fetch that raised. Most specific first:
    RobotsRefused and RateLimited are both AtsErrors."""
    why = f"{type(exc).__name__}: {str(exc)[:200]}"
    if isinstance(exc, NotAPage):
        return "not_html", None, str(exc)[:200]
    if isinstance(exc, LeadsOff):
        return "off_site", None, str(exc)[:200]
    if isinstance(exc, ats.RobotsRefused):
        return "robots", None, why
    if isinstance(exc, ats.RateLimited):
        return "http_429", exc.retry_after, why
    # A REFUSAL BY ITS OWN MARK, BEFORE ITS WORDS (2026-12-25, the owner:
    # "comply with cloudflare"). A challenge ("HTTP 200: <host> answered a
    # challenge ..."), a host refused earlier this run ("refused earlier this
    # run: ..."), Rippling's refusal: none reads "HTTP <n> for", so each fell
    # to "network" - which the scrub retries and never counts as the host
    # turning it away. Each is filed under the status it names where that is
    # a 401/403/429, else as a 403: all in the scrub's set of statuses that
    # turn a host away (scrub_dates.REFUSALS), so it is never asked again.
    if isinstance(exc, ats.AtsError) and (getattr(exc, "refusal", False) or ats.refused_us(exc)):
        named = re.match(r"HTTP (401|403|429)\b", str(exc))
        return (f"http_{named.group(1)}" if named else "http_403"), None, why
    m = re.match(r"HTTP (\d{3}) for ", str(exc))
    if isinstance(exc, ats.AtsError) and m:
        return f"http_{m.group(1)}", None, why
    return "network", None, why


def read(url: str, max_chars: int = 12000, links: bool = True, keep_to: str = "") -> dict:
    """One page through the crawler, as data. Never raises for a page.

    {url (where it ended), title, text (at most max_chars), chars (all of it),
     whole (nothing was cut), links [{href, text, onsite}], status, retry_after,
     why}. status is "ok" only for an HTML page with at least THIN characters
     of text; everything else says what happened and carries no text but a
     thin page's (so a caller can say what it drew, and send nothing).
     `keep_to`: a registered domain every hop must stay on, else off_site.
     "at": the last address a hop came to - for a refusal, the address that
     refused, which a redirect can make another site's than the one asked
     (the facts stage blames that host, round-5 review)."""
    out = {"url": url, "title": "", "text": "", "chars": 0, "whole": False, "links": [],
           "status": "", "retry_after": None, "why": "", "at": url}
    skip = not_a_page(url)
    if skip:
        out.update(status="not_html", why=skip)
        return out
    if keep_to and not on_domain(url, keep_to):
        out.update(status="off_site", why=f"not on {keep_to}: never fetched")
        return out

    def may(u: str) -> None:
        out["at"] = u
        _refuse_files(u)
        if keep_to and not on_domain(u, keep_to):
            raise LeadsOff(f"a redirect to {u[:160]}: not on {keep_to}")
    try:
        # every hop asked BEFORE it is sent: a redirect to a file is never fetched
        resp = ats._page(url, may=may)
    except Exception as exc:                                    # noqa: BLE001 - every refusal is a status
        out["status"], out["retry_after"], out["why"] = _status_of(exc)
        return out
    final = str(getattr(resp, "url", "") or url)
    out["url"] = final
    body = getattr(resp, "text", "") or ""
    # A FILE'S ADDRESS ON WHAT CAME BACK is a file too (a crawler stand-in that
    # reports where it ended without its hops): refused, its body unread
    skip = not_a_page(final)
    ctype = str((getattr(resp, "headers", None) or {}).get("Content-Type")
                or (getattr(resp, "headers", None) or {}).get("content-type") or "").lower()
    kind = ctype.split(";")[0].strip()
    if skip:
        out.update(status="not_html", why=skip)
        return out
    if keep_to and not on_domain(final, keep_to):
        out.update(status="off_site", why=f"it ended off {keep_to}: its body unread")
        return out
    # A PAGE THAT DOES NOT SAY WHAT IT IS counts as HTML only when it begins
    # as markup does; one that says it is something else is that
    if (kind and kind not in HTML_TYPES) or (not kind and not body.lstrip()[:1] == "<"):
        out.update(status="not_html", why=f"served as {kind or 'nothing it names'}, not a page")
        return out
    text = fp.text_of(body)
    out["title"] = title_of(body)
    out["chars"] = len(text)
    out["whole"] = len(text) <= max_chars
    out["text"] = text[:max_chars]
    if links:
        out["links"] = [{"href": h, "text": t, "onsite": on} for h, t, on in links_of(body, final)]
    if len(text) < THIN:
        out.update(status="thin", why=f"{len(text)} characters of text: drawn by a script, or empty")
        return out
    out["status"] = "ok"
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--links", action="store_true", help="list the page's links after the text")
    ap.add_argument("--max", type=int, default=12000, help="characters of text to print")
    a = ap.parse_args()
    try:
        resp = ats._page(a.url)
    except ats.RobotsRefused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 3
    except Exception as exc:                                    # noqa: BLE001
        print(f"UNREAD: {type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
        return 2
    body = getattr(resp, "text", "") or ""
    final = getattr(resp, "url", "") or a.url
    text = fp.text_of(body)
    print(f"URL: {final}\nTITLE: {title_of(body)}\nCHARS: {len(text)}\n")
    print(text[:a.max])
    if len(text) > a.max:
        print(f"\n[... {len(text) - a.max} more characters]")
    if a.links:
        found = links_of(body, final)
        offsite = [f"  {h}  [{t}]" for h, t, on in found if not on]
        onsite = [f"  {h}  [{t}]" for h, t, on in found if on]
        print(f"\nLINKS OFF THIS SITE ({len(offsite)}):")
        print("\n".join(offsite[:200]))
        print(f"\nLINKS ON THIS SITE ({len(onsite)}):")
        print("\n".join(onsite[:300]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
