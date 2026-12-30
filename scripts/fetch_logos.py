#!/usr/bin/env python3
"""Fetch a logo for each company, once, into assets/logos/.

Hotlinking a logo service would be easier and is the wrong trade: every
visitor's browsing would be reported to that service, on a board people use
to look for a job quietly from their current desk. So the images are fetched
here, committed, and served from our own origin. No runtime third party, no
key, and the board still renders with the network off.

Order of attempts per company, stopping at the first that yields a real
image: the site's own apple-touch-icon (biggest and cleanest), its declared
icon link, the icons its web app manifest names, an image the markup itself
calls a logo, og:image, then a short list of conventional paths. Nothing is
invented - a company with no reachable icon simply keeps its initials tile,
which is a fine fallback and is already what the board draws.

WHAT GOES LIVE ON ITS OWN (owner, 2026-11-01, when this joined the nightly):
only an icon the site declares for itself (`LIVE_VIA`). A logo picked out of
the page's markup or found at a guessed path is parked in assets/logos/review/
and waits for the desk's "Logos to check"; a refusal there is kept by the
image's hash, and the next run tries the page's next candidate once.

  python scripts/fetch_logos.py [--limit 400] [--all] [--retry] [--stats]
  python scripts/fetch_logos.py --audit      # offline: logos that may be
                                             # somebody else's brand
  python scripts/fetch_logos.py --proposed   # websites nobody has accepted
                                             # yet; parks them in pending/

Three rules this file exists to hold:

- **Only bytes that really are an image land on disk.** An error page saved
  as company.png renders as a broken square forever, and nobody goes back to
  check. `sniff()` reads magic bytes and refuses anything served as HTML.
- **Only the company's own origin.** Not a logo API, and not a picture of
  someone else's brand scraped off a customer wall - see `markup_logos`.
- **Only this company's brand.** The two ways a real, correctly fetched image
  turns out to be the wrong one are a redirect to an acquirer (`same_brand`)
  and a hosting platform's default favicon (`GENERIC_HASHES`). Both look
  entirely right on the page, which is why they are checked here and not left
  to be noticed later.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import html as htmllib
import json
import pathlib
import re
import sys
import time
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = ROOT / "assets" / "logos"
# A company whose website is still only a PROPOSAL gets its logo parked here
# instead. build_board.py globs assets/logos/*.* and never descends, so a file
# in this folder is not live: it goes live when the owner accepts the website
# and the file is moved up one level. Binding a logo to an unconfirmed website
# is exactly how the wrong company's mark would end up on a card permanently.
PENDING = OUT / "pending"
# PARKED FOR A PERSON'S LOOK (owner, 2026-11-01: the nightly finds logos, and
# its guesses wait). Not live for the same reason as pending/: the build never
# descends. The desk's "Logos to check" moves one up a level, or refuses it.
REVIEW = OUT / "review"
LOG = DATA / "logo_log.json"
# The desk's rulings on parked logos, {image sha256: ruling}. KEYED BY THE
# IMAGE, not the company: two refusals for one company are two keys and both
# stand, where a company key let the second erase the first and the nightly
# offered the same two wrong logos in turn (review, 2026-11-01). The desk only
# WRITES a ruling (journaled, so Undo works); apply_rulings(), run by every
# run on main, moves or deletes the file - the desk never touches assets/.
RULINGS = DATA / "logo_rulings.json"
# THE ICON A SITE DECLARES FOR ITSELF goes live on its own; a logo picked out
# of the page's markup, its share image, or one found at a guessed path waits
# for a person. Measured on the first nightly-sized batch (31, 2026-11-01): all
# three wrong logos - a customer's mark off a case study, two social-share
# photos - came from the markup; none came from a declared icon. Decided by
# WHERE candidates() found it, never by how its URL is spelled.
LIVE_VIA = {"apple-touch-icon", "declared-icon", "manifest"}
# Nothing over this goes live unattended: selftest's
# check_a_logo_is_the_size_it_is_drawn_at refuses a live logo over it, and a
# failing selftest stops every data workflow the next morning. shrink_logos
# needs macOS, so CI cannot fix one; a big one waits in review/ instead.
LIVE_MAX_BYTES = 100_000
PROPOSED_SITES = DATA / "proposed_websites.json"
MIN_BYTES = 120          # anything smaller is a 1x1 or an error page
MAX_BYTES = 220_000      # a logo, not a hero image

ICON_RE = re.compile(
    r'<link[^>]+rel=["\'][^"\']*(?:apple-touch-icon|shortcut icon|icon)[^"\']*["\'][^>]*>',
    re.I)
HREF_RE = re.compile(r'href=["\']([^"\']+)["\']', re.I)
SIZES_RE = re.compile(r'sizes=["\'](\d+)', re.I)
MANIFEST_RE = re.compile(
    r'<link[^>]+rel=["\'][^"\']*manifest[^"\']*["\'][^>]*>', re.I)

# Leading noise an SVG file is allowed to carry before its root element: the
# XML declaration, a doctype, comments, whitespace. Stripping these is what
# lets us insist the FIRST tag is <svg, rather than searching for "<svg"
# anywhere in the blob - which would happily accept an HTML error page that
# has an inline icon in its header.
SVG_LEAD_RE = re.compile(rb"^(?:\s+|<\?xml[^>]*\?>|<!DOCTYPE[^>]*>|<!--.*?-->)+",
                         re.I | re.S)


def sniff(blob: bytes, ctype: str = "") -> tuple[str | None, str]:
    """Return (extension, reason) - the extension only when the bytes really
    are an image. The reason is for the log, so a refusal is a recorded fact
    rather than a silent skip."""
    if ctype and "html" in ctype.split(";")[0].lower():
        return None, "served as html"
    if len(blob) < MIN_BYTES:
        return None, f"too small ({len(blob)}b)"
    if len(blob) > MAX_BYTES:
        return None, f"too big ({len(blob)//1024}KB)"
    if blob[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "png"
    if blob[:3] == b"\xff\xd8\xff":
        return "jpg", "jpg"
    if blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return "webp", "webp"
    if blob[:4] == b"\x00\x00\x01\x00":
        return "ico", "ico"
    if blob[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "gif"
    body = SVG_LEAD_RE.sub(b"", blob, count=1).lstrip()
    if body[:4].lower() == b"<svg":
        return "svg", "svg"
    return None, "not an image"


def looks_like_image(blob: bytes) -> str | None:
    """Back-compatible shim: the ext, or None. Kept because it is the name
    the rule is known by."""
    return sniff(blob)[0]


OG_RE = re.compile(
    r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)[^"\']*["\'][^>]*>', re.I)
CONTENT_RE = re.compile(r'content=["\']([^"\']+)["\']', re.I)
# Paths a site serves an icon from even when it declares none. Cheap to try
# and they account for most of the "no readable icon" pile: a site with no
# <link rel=icon> very often still answers on the conventional filename.
BLIND_PATHS = ["/apple-touch-icon.png", "/apple-touch-icon-precomposed.png",
               "/favicon.ico", "/favicon.png", "/favicon.svg",
               "/favicon-32x32.png", "/android-chrome-192x192.png",
               "/static/favicon.ico", "/assets/favicon.ico",
               "/images/favicon.ico", "/logo.png", "/logo.svg",
               "/assets/logo.png", "/assets/logo.svg", "/images/logo.png",
               "/images/logo.svg", "/static/logo.png",
               "/assets/images/logo.png", "/img/logo.png", "/img/logo.svg"]

# Any quoted or url()-wrapped reference to an image file. One regex covers
# src=, href=, content=, data-src=, srcset= and CSS url(), which is the point:
# the logo is referenced by a different attribute on every site.
ASSET_RE = re.compile(
    r'''["'(]\s*((?:https?:)?/{0,2}[^"'()\s,]+?\.(?:svg|png|webp|jpe?g))'''
    r'''(?:\?[^"'()\s,]*)?\s*["')]''', re.I)

# A page full of logos is usually a page full of OTHER PEOPLE'S logos - the
# customer wall, the integration grid, the award badges. Picking one of those
# would put a stranger's brand on a company's card and look entirely correct
# while doing it, which is the failure this list exists to prevent.
NOT_OURS = ("client", "customer", "partner", "sponsor", "award", "badge",
            "press", "media-kit", "mediakit", "testimonial", "review",
            "capterra", "g2crowd", "gartner", "forrester", "trustpilot",
            "app-store", "appstore", "google-play", "googleplay", "app_store",
            "linkedin", "twitter", "facebook", "instagram", "youtube", "x-logo",
            "placeholder", "logo-cloud", "logocloud", "logo-strip",
            "logo-carousel", "logo-slider", "trusted-by", "trustedby",
            "integration", "certification", "soc2", "hipaa", "sprite",
            "microsoft", "salesforce", "aws", "azure", "google-cloud")

# Platform default favicons. A site that ships none gets its host's, and the
# host's mark is a real image from the company's own origin - so every guard
# in this file passes it and the board then shows the WordPress W as an
# electric-bus company's brand. These were found by hashing the logos on file
# and looking at what several unrelated companies had in common; that check is
# `--audit`. Refusing them by URL is what stops the next pass re-fetching them.
GENERIC_ICONS = (
    "static.parastorage.com/client/pfavico",          # Wix default
    "cdn.prod.website-files.com/img/webclip",         # Webflow default
    "s0.wp.com/i/webclip",                            # WordPress.com default
    "reseller-storefront-bin.dreamscape.cloud",       # reseller storefront default
)
# The same defence by content, which is the one that actually holds: some
# platforms serve their default from the site's OWN /favicon.ico, so the URL
# is the company's own domain and only the bytes give it away. EasyPark,
# ImageSource and SotaOG - a parking firm, a document-imaging firm and an
# oil-and-gas analytics firm - were all showing the same hosting-platform
# triangle, each fetched from its own domain.
GENERIC_HASHES = {
    "9c477d8ee0088439c54a06ce9cad306b6729298a73d796b49c1d7bcd2cc6429d":
        "hosting-platform default (black circle, white triangle)",
    "33c1436f8c40ca2582d091c449fccc34ed9bf73f02526c5fdef44f4f06c6321b":
        "Wix default favicon",
    "c305e6b8ea9916705eec8eb8c281561d907fdaa0c84f3dbe7b65dac9e2ddf993":
        "Webflow default webclip",
    "cdae9c68044f1b74aa02ac5e04a403998f1fa9e5fef51002492617a93d8f2915":
        "WordPress default webclip",
    "69d66bc4b270591004ca4f2fa47036daa64ae0f94e7500777563177e95191d52":
        "reseller storefront default globe",
}

# IMAGES A PERSON LOOKED AT AND RULED NOT THIS COMPANY'S MARK, by content, so
# --retry can never land them again; the finder moves on to the next
# candidate on the page. Each was fetched from the company's own site and
# passed every rule above, which is why only an eye caught it (2026-11-01).
NOT_THEIRS = {
    "3f577144a4d8d09cb980ba90125b6d6d9f7a19cd8ead7931478dc360191eb57f":
        "a customer's logo (Charlotte Housing Authority) off implan.com's case studies",
    "7a18ef7777c9562364eadd8f0f574285d5287842726d0a255cef5272850936b3":
        "a 1200x630 social-share photo off oracle.com, not a mark",
    "6b73957a3f196893259bc4091355e1c26ed9bb0de286b359daf0460e8730bd62":
        "a 1200x1200 social-share photo off oracle.com, not a mark",
    "7c9943313c50655d0857237e0f90c061a72695b4027fcf1255b38bffc0bb39fc":
        "Aspire's logo, on the aspiretech.us site filed as Merit's",
}

WORD_RE = re.compile(r"[a-z0-9]+")

# Enough of the suffix space to find the brand label in a hostname. A real
# public-suffix list is a dependency, and this only has to be right enough to
# tell "geocomm.com" from "eunasolutions.com".
SUFFIXES = {"com", "net", "org", "io", "ai", "co", "us", "uk", "ca", "de",
            "fr", "eu", "info", "biz", "app", "dev", "tech", "cloud", "gov",
            "edu", "me", "tv", "aero", "city", "energy", "solutions", "inc",
            "online", "site", "xyz", "ie", "au", "nz", "se", "nl", "dk"}


def host_brand(host: str) -> str:
    """The brand label of a hostname: geo-comm.com -> geocomm."""
    labels = [l for l in (host or "").lower().split(".") if l and l != "www"]
    # Pop only trailing SUFFIX labels - any two-letter label is a ccTLD for
    # our purposes. Popping short labels generally would eat the brand out of
    # us.foo.com and leave "us".
    while len(labels) > 1 and (len(labels[-1]) == 2 or labels[-1] in SUFFIXES):
        labels.pop()
    return "".join(WORD_RE.findall(labels[-1])) if labels else ""


def same_brand(start: str, final: str, cid: str, name: str) -> bool:
    """Is the page we landed on still this company's?

    thecitybase.com now redirects to eunasolutions.com - Euna bought CityBase.
    Following that and keeping the icon would put the acquirer's mark on the
    acquired company's card, and it would look completely correct while being
    wrong, which is the one kind of error this dataset cannot absorb. A rename
    the brand survives (geo-comm.com -> geocomm.com, rehrig.com ->
    rehrigpacific.com) still matches and is still taken.
    """
    a, b = host_brand(urllib.parse.urlsplit(start).hostname or ""), \
        host_brand(urllib.parse.urlsplit(final).hostname or "")
    if not b or a == b:
        return True
    if a and (a in b or b in a):
        return True
    return any(t in b or b in t
               for t in brand_tokens(cid, name, start) if len(t) >= 5)


def brand_tokens(cid: str, name: str, site: str) -> set[str]:
    """Words that would appear in this company's own logo filename."""
    toks = set()
    host = urllib.parse.urlsplit(site).hostname or ""
    label = host.replace("www.", "").split(".")[0]
    if len(label) >= 3:
        toks.add(label.lower())
    for src in (cid.replace("-", " "), name or ""):
        for w in WORD_RE.findall(src.lower()):
            if len(w) >= 4 and w not in ("inc", "llc", "corp", "group",
                                         "solutions", "systems", "software",
                                         "technologies", "technology"):
                toks.add(w)
    return toks


def _address(base: str, ref: str) -> str | None:
    """`ref` read against `base`, or None where urllib.parse cannot read it:
    a candidate skipped, never a crash (review round 16: a page naming
    <img src="http://[x/logo.png"> raised ValueError out of the read, which
    then lost the refusals it had met)."""
    try:
        url = urllib.parse.urljoin(base, ref)
        urllib.parse.urlsplit(url)
    except ValueError:
        return None
    return url


def markup_logos(base: str, page: str, cid: str, name: str,
                 site: str) -> list[tuple[int, str]]:
    """Images the page's own markup calls a logo, best first.

    The favicon path misses these entirely, and on a WordPress or a modern
    JS site the header logo is very often the ONLY image of the brand on the
    origin - there is no /favicon.png to find. Two guards keep it honest: the
    filename must look like this company's own (or sit high enough in the
    document to be the header), and it must not match NOT_OURS.
    """
    toks = brand_tokens(cid, name, site)
    n = max(len(page), 1)
    out: list[tuple[int, str]] = []
    seen = set()
    for m in ASSET_RE.finditer(page):
        raw = htmllib.unescape(m.group(1)).strip()
        url = _address(base, raw)
        if url is None or url in seen:
            continue
        seen.add(url)
        path = urllib.parse.urlsplit(url).path.lower()
        if "logo" not in path:
            continue
        if any(bad in path for bad in NOT_OURS):
            continue
        stem = path.rsplit("/", 1)[-1]
        flat = "".join(WORD_RE.findall(stem))
        mine = any(t in flat for t in toks)
        # Position is the fallback signal: the header renders first, so a
        # logo in the first fifth of the document is the site's own far more
        # often than one three screens down in a customer strip.
        where = m.start() / n
        if not mine and where > 0.2:
            continue
        score = 80 if mine else 55
        score -= int(where * 10)
        if path.endswith(".svg"):
            score += 3          # crisp at any tile size
        elif path.endswith((".jpg", ".jpeg")):
            score -= 5          # a jpeg logo is usually a photo of one
        out.append((score, url))
    out.sort(reverse=True)
    return out[:4]


def manifest_icons(base: str, page: str, get) -> list[tuple[int, str]]:
    """Icons named by the site's web app manifest.

    A manifest lists icons the HTML never links - it is where a modern build
    puts the 192px and 512px marks - so it is the cheapest untried source
    left on a site that declares no <link rel=icon> at all.
    """
    urls = []
    for tag in MANIFEST_RE.findall(page or ""):
        m = HREF_RE.search(tag)
        if m and not m.group(1).startswith("data:"):
            urls.append(_address(base, htmllib.unescape(m.group(1))))
    for blind in ("/site.webmanifest", "/manifest.json"):
        urls.append(_address(base, blind))
    urls = [u for u in urls if u]
    out: list[tuple[int, str]] = []
    for u in urls[:2]:                      # two requests, never a crawl
        blob = get(u)
        if not blob:
            continue
        try:
            doc = json.loads(blob.decode("utf-8", "replace"))
        except Exception:
            continue
        # A MANIFEST IS SOMEBODY ELSE'S JSON: [] or null or icons as strings
        # raised here, outside fetch_one's try, and ended the whole run.
        icons = doc.get("icons") if isinstance(doc, dict) else None
        for icon in (icons if isinstance(icons, list) else [])[:12]:
            src = icon.get("src") if isinstance(icon, dict) else None
            if not isinstance(src, str) or not src or src.startswith("data:"):
                continue
            sizes = re.search(r"(\d+)", str(icon.get("sizes") or ""))
            px = int(sizes.group(1)) if sizes else 0
            # 512 is a splash image more often than a mark; 180-256 is the
            # sweet spot for a 42px tile at 2x.
            rank = 120 - abs(192 - px) // 16
            at = _address(u, htmllib.unescape(src))
            if at:
                out.append((rank, at))
        if out:
            break
    out.sort(reverse=True)
    return out[:4]


def candidates(site: str, page: str, cid: str = "", name: str = "",
               get=None) -> list[tuple[str, str]]:
    """(icon URL, where it came from) to try, best first.

    THE SOURCE TRAVELS WITH THE URL. Whether a find goes live is decided by
    where it came from (LIVE_VIA), and that was read back off the URL's
    spelling: a manifest icon was always "blind-path" and parked, and a
    share image named /social-icon.png was a "declared-icon" and went live
    (review, 2026-11-01). A URL found two ways keeps the stronger source."""
    out: list[tuple[int, str, str]] = []
    for tag in ICON_RE.findall(page or ""):
        m = HREF_RE.search(tag)
        if not m:
            continue
        href = m.group(1).strip()
        if href.startswith("data:"):
            continue
        size = int(SIZES_RE.search(tag).group(1)) if SIZES_RE.search(tag) else 0
        source = "declared-icon"
        if "apple-touch" in tag.lower():
            size, source = max(size, 180), "apple-touch-icon"
        out.append((size, _address(site, htmllib.unescape(href)), source))
    if get is not None:
        out += [(r, u, "manifest") for r, u in manifest_icons(site, page, get)]
    out += [(r, u, "markup-logo") for r, u in markup_logos(site, page or "", cid, name, site)]
    # og:image is the card image a site shows when shared - very often the
    # logo, and present on sites that declare no icon at all
    for tag in OG_RE.findall(page or ""):
        m = CONTENT_RE.search(tag)
        if m and not m.group(1).startswith("data:"):
            out.append((40, _address(site, htmllib.unescape(m.group(1).strip())),
                        "og-image"))
    out.sort(key=lambda t: t[0], reverse=True)
    pairs = [(u, s) for _, u, s in out]
    pairs += [(_address(site, path), "blind-path") for path in BLIND_PATHS]
    seen, uniq = set(), []
    for u, s in pairs:
        if u and u not in seen:
            seen.add(u)
            uniq.append((u, s))
    return uniq[:16]


def logo_path(cid: str, ext: str, out_dir: pathlib.Path = OUT) -> pathlib.Path:
    """Where this logo is allowed to land, or nowhere.

    out_dir / f"{cid}.{ext}" only lands under assets/logos when cid is a bare
    slug, and an id reaches here from wherever companies.json got it -
    including an outside submission. Resolving the joined path and insisting
    the parent is still out_dir is the layer that holds without trusting
    anything upstream, which is the point of having it as well as the checks
    upstream.
    """
    dest = (out_dir / f"{cid}.{ext}").resolve()
    if dest.parent != out_dir.resolve():
        raise ValueError(f"{cid!r} is not a company id, it is a path")
    return dest


def looks_blocked(status: int, page: str) -> bool:
    """A bot wall, not a website.

    Some hosts answer a non-browser request with a tiny JS-challenge shell -
    202 or 200, a couple of hundred bytes, `<link rel="icon" href="data:;">`
    and nothing else. That is not a site with no icon, and filing it as one
    would be the same lie as any other guess. We do not try to defeat it; we
    record it and move on.
    """
    if status in (401, 403, 429):
        return True
    # (a known challenge page by its title: render_fetch.CHALLENGE_TITLE, the
    # rule the browser reads by - 2026-12-25, "comply with cloudflare")
    m = re.search(r"<title[^>]*>(.*?)</title>", (page or "")[:20000], re.I | re.S)
    if m and _challenge_title(htmllib.unescape(m.group(1))):
        return True
    return len(page) < 1500 and 'href="data:;"' in page


def _challenge_title(title: str) -> bool:
    sys.path.insert(0, str(ROOT / "scripts"))
    import render_fetch
    return bool(render_fetch.CHALLENGE_TITLE.match(" ".join(str(title or "").split())))


def refused_by(exc) -> str:
    """Why `exc` is the site refusing this crawler (robots.txt, 401/403/429, a
    challenge, a host refused earlier this run), or "" for a transport failure
    or any other error: render_fetch.refusal, the rule every reader keeps."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import render_fetch
    return render_fetch.refusal(exc)


def refused_at(exc) -> str:
    """The host (ats.refusal_key) whose answer the refusal `exc` is: where
    robots.txt refused, the host whose robots.txt answered ("robots.txt on
    <host> answered ...": robots.verdict names the host robots.txt's own
    redirects reached, review round 16), else the hop that answered
    (ats.answered_host), else "" where the error names none. A redirect's
    refusal is the host it reached, never the address first asked
    (2026-12-25, "comply with cloudflare")."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import ats
    m = re.match(r"robots\.txt on (\S+) answered\b", " ".join(str(exc or "").split()))
    return ats.refusal_key(m.group(1)) if m else ats.answered_host(exc)


def fetch_one(row: tuple) -> dict:
    """One company's logo read: (id, website, name, pending[, refused]) -> its
    result, which log_entry writes into the log. `refused` is the company's
    log entry's record of the hosts that refused an earlier read of it
    ({host: why}, main() hands it on): each is walled from this read's
    start, so the logo reader asks it nothing more for this company - a
    logo that landed or was parked is looked for again once the desk
    refuses it or the website moves (due), and that read skips them - and
    the result keeps them (review round 16).

    ONE SITE'S SURPRISE IS ONE MISS, ITS REFUSALS KEPT (review round 16):
    an error the read did not expect is its result, "crashed: <Type>", with
    the refusals met before it and the earlier ones - main()'s safe() built
    a fresh result, which lost them - and so is the crawler's records not
    reading (ats.RefusalsUnread: the read ends there, nothing more is sent,
    and no host is recorded for it)."""
    cid, site, name, pending = row[:4]
    sys.path.insert(0, str(ROOT / "scripts"))
    import ats
    carried = row[4] if len(row) > 4 and isinstance(row[4], dict) else {}
    before: dict = {}
    for host, why in carried.items():
        key = ats.refusal_key(host) if isinstance(host, str) else ""
        if key:
            before.setdefault(key, " ".join(str(why or "refused").split())[:80])
    res = {"id": cid, "ok": False, "note": "", "via": None, "url": None,
           "pending": pending, "review": False, "refused": dict(before)}
    try:
        return _read_logo(cid, site, name, pending, before, res)
    except Exception as exc:                            # noqa: BLE001 - one miss, its refusals kept
        res.update(ok=False, note=f"crashed: {type(exc).__name__}", via=None, url=None, review=False)
        return res


def _read_logo(cid: str, site: str, name: str, pending: bool, before: dict, res: dict) -> dict:
    """fetch_one's read: fills `res` and returns it."""
    import requests
    import ats
    import refusal_records
    # THE HOSTS THAT REFUSED THIS READ, for the record (2026-12-27, review
    # round 15: an icon's 403 was logged "no readable icon on the site", so
    # --retry asked the site again and the board's records held nothing).
    # Each under the host that ANSWERED (refused_at: a redirect's last hop,
    # the host whose robots.txt answered; a 401/403/429 under the address it
    # came from), which may be an icon's host other than the site, and only
    # where the answer is one the board's records hold as a host refusing us
    # (refusal_records._LOGO_REFUSED: a 401, 403 or 429, a challenge) -
    # never robots.txt asking crawlers not to read a path, or answering a
    # 5xx. main() writes them, beside the earlier reads' (`before`), into the
    # company's log entry ("refused": {host: why}); refusal_records.
    # logo_refusals holds each off GitHub, ok or not; due() never asks again,
    # --retry included, a company whose read failed while its entry names
    # one, until its website on file names another host than the site last
    # read and every one of them; and a later read of the company walls
    # them from its start (fetch_one).
    record = res["refused"]                 # the entry's: the earlier reads' and this one's
    refusers: dict = {}                     # the refusals this read met: its note names the first

    def met(host: str, why: str) -> None:
        """`host` answered this read with `why`: recorded where it is a refusal."""
        why = " ".join(str(why or "").split())
        if host and refusal_records._LOGO_REFUSED.search(why):
            refusers.setdefault(host, why[:80])
            record.setdefault(host, why[:80])

    refused = refused_hashes()
    page, base, status = "", site, 0
    last = "site unreachable"
    sess = requests.Session()

    # A REFUSAL ENDS THE READ OF THAT HOST (2026-12-25, the owner: "comply
    # with cloudflare"). Cloudflare's verified-bot review asked that a target
    # that refused us is left alone: no other address form, machine or door.
    # `walled` holds the hosts that refused this company's read (keyed as the
    # run keys them, ats.refusal_key: the www/apex twin and http are one host),
    # the host asked and the host that answered, and read() sends nothing more
    # to one; the run's own list (ats.refused_host) is asked by ats.follow
    # before every hop. It starts with the hosts that refused an earlier read
    # of this company (`before`, the log entry's "refused"; review round 16).
    walled: dict = dict(before)

    class Walled(ats.AtsError):
        """An address on a host in `walled`: nothing was sent there."""

    def wall(u: str) -> None:
        """Raises Walled for an address on a host that refused this read
        already, or an earlier read of this company (it is then a refusal this
        read met). read() asks it of the address it is handed, and ats.follow
        (as its `may`) of every redirect hop BEFORE anything is sent there,
        robots.txt included: a site's icon that redirected to a CDN an earlier
        night's read had walled sent that CDN its robots.txt and the icon
        (review round 17). The site that redirected refused nothing, so it is
        neither walled nor recorded for it."""
        k = ats.refusal_key(u)
        if k in walled:
            if k in before:
                refusers.setdefault(k, before[k])
            when = "an earlier logo read of this company" if k in before else "earlier this run"
            raise Walled(f"refused {when}: {k} ({walled[k]}), so nothing more is sent there",
                         refusal=True)

    def read(url: str, timeout: int):
        """One page or file, every redirect hop asking robots.txt first
        (owner's ruling, 2026-10-09). Raises ats.RobotsRefused when refused,
        ats.Challenged for a challenge, and Walled (an ats.AtsError) for an
        address, or a redirect hop, on a host that refused this read already,
        or an earlier read of this company; a 401 or 403 notes the host for
        the run. ats.RefusalsUnread (the crawler's records would not read, so
        nothing was sent) walls and records no host: it ends the read, as it
        does at ats.refused_host below, and nobody refused anything."""
        key = ats.refusal_key(url)
        wall(url)

        def one(u):
            # PACED AT THE HOST GATE like every other reader (2026-12-25,
            # "comply with cloudflare"): its pace, a 429's hold - this job's
            # earlier steps' included - and a host refused this run, before
            # anything is sent; a 429 is then held there (ats._held).
            ats._host_gate(u)
            try:
                r = sess.get(u, headers=ats.UA, timeout=timeout, allow_redirects=False)
            except requests.RequestException:
                # (no answer: where this was the gate's one probe after a 429
                # hold, the requests waiting on it are told, 2026-12-25)
                ats.heard(u, None)
                raise
            if r.status_code == 429:
                ats._held(u, r)
            ats._answer_refuses(u, r, read=True)
            return r
        try:
            r = ats.follow(url, one, may=wall)
        except (ats.RefusalsUnread, Walled):
            raise
        except ats.AtsError as exc:
            why = refused_by(exc)
            if why:
                at = refused_at(exc) or key
                walled.setdefault(key, why)
                walled.setdefault(at, why)
                met(at, why)
            raise
        if getattr(r, "status_code", 0) in (401, 403, 429):
            at = ats.refusal_key(getattr(r, "url", None) or url) or key
            walled.setdefault(at, f"HTTP {r.status_code}")
            met(at, f"HTTP {r.status_code}")
            if r.status_code == 429:
                ats._note_seen(getattr(r, "url", None) or url, "HTTP 429")
        return r

    def get(url: str, timeout: int = 12) -> bytes | None:
        """One small file. Politeness lives here so every path pays it."""
        try:
            r = read(url, timeout)
            time.sleep(0.25)
            if not r.ok or len(r.content) > MAX_BYTES * 3:
                return None
            return r.content
        except ats.RefusalsUnread:
            raise
        except Exception:
            return None

    # ANOTHER ADDRESS FORM ONLY AFTER A TRANSPORT FAILURE (2026-12-25, the
    # owner: "comply with cloudflare"). A certificate that fails on www often
    # passes on the apex and the reverse, so a failure to connect at all - a
    # name that does not resolve, a TLS handshake that fails, a connection
    # refused or timed out - earns the sibling, and then plain http. A site
    # that ANSWERED is never asked at another form: a 403 on one used to be
    # retried on the other as "frequently a 200", and that is the retry
    # Cloudflare's review asked us not to make. robots.txt refusing, a 401,
    # 403 or 429, a challenge, a bot wall's page: the read stops there. A 404
    # or a 5xx is an answer too.
    sibling = (site.replace("://www.", "://") if "://www." in site
               else site.replace("://", "://www."))
    # Last resort: plain http, after a transport failure only. A good number
    # of these vendors let a certificate lapse years ago and still serve the
    # site, and several of them redirect straight back up to https on the
    # domain they use now. The trade is an unauthenticated hop for one public
    # image, against leaving a live company blank - and same_brand() below is
    # what stops that hop from being followed somewhere it should not go.
    plain = "http://" + site.split("://", 1)[-1] if site.startswith("https") else None
    attempts = [site, sibling] + ([plain] if plain else [])
    earlier = ats.refused_host(site)
    if earlier:
        res["note"] = f"refused earlier this run ({earlier[:80]}): not asked"
        return res
    for attempt in attempts:
        try:
            r = read(attempt, 20)
            status, base = r.status_code, (r.url or attempt)
            if r.ok:
                if not same_brand(site, base, cid, name):
                    res["note"] = (f"redirects to {urllib.parse.urlsplit(base).hostname}"
                                   f" - a different brand, not taken")
                    return res
                page = r.text
                break
            last = f"site answered {r.status_code}"
            break                   # it answered: another form tells us nothing
        except ats.RefusalsUnread:
            raise
        except ats.AtsError as exc:
            if refused_by(exc):
                said = " ".join(str(exc).split())[:120]
                # (a robots.txt that answered a 5xx, or anything but its rules,
                # refused nothing: the read stops - kept out until it answers -
                # and its note is robots.txt's own words, which --retry asks
                # again; review round 16)
                server = isinstance(exc, ats.RobotsRefused) and getattr(exc, "kind", "") == "server"
                last = said if server else f"refused: {said}"
                break
            last = f"site unreachable ({type(exc.__cause__ or exc).__name__})"
        except Exception as exc:
            last = f"site unreachable ({type(exc.__cause__ or exc).__name__})"
        time.sleep(0.3)

    if not page:
        res["note"] = last
        if status in (401, 403, 429):
            res["note"] = f"blocked to non-browser clients ({status})"
        return res
    if looks_blocked(status, page):
        # We are looking at a challenge page, not the company's site.
        res["note"] = f"bot wall, not the site ({status}, {len(page)}b)"
        if status not in (401, 403, 429):
            # A CHALLENGE IS A REFUSAL (2026-12-26, "comply with cloudflare"):
            # a known challenge page by its title, or the tiny challenge shell,
            # leaves the site alone for the job like any other refusal (a
            # 401/403/429 was noted where it was answered).
            ats._note_seen(base or site, "a challenge (a known challenge page)")
        met(ats.refusal_key(base or site), "a challenge (a known challenge page)")
        return res

    tried, oversize = 0, ""
    for url, source in candidates(base, page, cid, name, get):
        tried += 1
        if tried > 16:
            break
        if any(g in url for g in GENERIC_ICONS):
            continue            # the host's own mark, not this company's
        try:
            ir = read(url, 12)
            time.sleep(0.25)
            if not ir.ok:
                continue
            digest = hashlib.sha256(ir.content).hexdigest()
            generic = GENERIC_HASHES.get(digest)
            if generic:
                last = f"only icon is the {generic}"
                continue
            if digest in refused:
                last = f"ruled not theirs: {refused[digest]}"
                continue
            ext, why = sniff(ir.content, ir.headers.get("content-type", ""))
            if ext == "svg" and svg_runs(ir.content.decode("utf-8", "replace")):
                # an SVG is a document; one that can run is never written,
                # live or parked - build_site ships review/ to public/ too
                last = "an svg that carries script, not taken"
                continue
            if not ext:
                if why.startswith("too big") and not oversize:
                    # Worth saying out loud. This is a real logo we chose not
                    # to keep, which is a different fact from a site that has
                    # no icon - and the only one of the two a human can act on.
                    oversize = (f"logo found but {len(ir.content) // 1024}KB, "
                                f"over the {MAX_BYTES // 1024}KB cap")
                continue
            via = source
            # A DECLARED ICON ON ANOTHER BRAND'S HOST is the subsidiary page
            # naming its parent's mark - live would put the parent on the
            # card; a known CDN serving the company's own file is not that.
            final = getattr(ir, "url", None) or url
            host = (urllib.parse.urlsplit(final).hostname or "").lower()
            foreign = (not same_brand(site, final, cid, name)
                       and not any(k in host for k in CDNS))
            review = not pending and (via not in LIVE_VIA or foreign
                                      or len(ir.content) > LIVE_MAX_BYTES)
            out_dir = PENDING if pending else REVIEW if review else OUT
            try:
                dest = logo_path(cid, ext, out_dir)
            except ValueError as exc:
                res["note"] = str(exc)
                return res
            out_dir.mkdir(parents=True, exist_ok=True)
            # ONE FILE PER COMPANY PER FOLDER, as logos.py keeps it: a parked
            # .png beside an older parked .svg would show the desk either.
            for old in out_dir.glob(f"{cid}.*"):
                if old != dest:
                    old.unlink()
            if out_dir == OUT:
                # a live logo answers the question a parked one was asking
                for old in REVIEW.glob(f"{cid}.*"):
                    old.unlink()
            dest.write_bytes(ir.content)
            res.update(ok=True, note=tidy(url)[:120], url=tidy(url)[:300],
                       ext=ext, via=via, review=review, sha256=digest)
            return res
        except ats.RefusalsUnread:
            raise
        except Exception:
            continue
    # A REFUSAL AT AN ICON IS LOGGED AS ONE (2026-12-27, review round 15),
    # naming the first host that refused this read (`refusers`: a 401, 403
    # or 429, a challenge, robots.txt answering one, or a host an earlier
    # read's refusal walled), in words refused_logged and
    # refusal_records._LOGO_REFUSED read as a refusal, so --retry passes it
    # by (due). A read stopped only by robots.txt asking crawlers not to read
    # an address, or answering a 5xx, met no refusal (review round 16): its
    # note is what it found, below, which --retry may ask again - robots.txt
    # is asked first every time. The hosts themselves are the entry's
    # "refused" (log_entry), which the board's records hold.
    first = next(iter(refusers), None)
    if first:
        why = " ".join(str(refusers.get(first) or walled.get(first) or "").split())
        why = re.sub(r"^robots\.txt on \S+ answered\b", "robots.txt answered", why)
        res["note"] = f"refused at an icon on {first}: {why}"[:120]
        return res
    res["note"] = (oversize or ("no readable icon on the site" if tried
                                else "no candidate urls on the page"))
    return res


def load_rulings() -> dict:
    """{sha256: ruling} from the desk, or {} when there are none yet."""
    try:
        rulings = json.loads(RULINGS.read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in rulings.items() if isinstance(v, dict)} \
        if isinstance(rulings, dict) else {}


def refused_hashes() -> dict:
    """{sha256: why} for every image no run may land: the ones ruled by eye in
    this file, and every one the desk refused. A refusal is about the IMAGE,
    so it holds whichever company's page offers it next."""
    out = dict(NOT_THEIRS)
    for sha, r in load_rulings().items():
        if r.get("ruling") == "refuse":
            out[sha] = f"refused at the desk for {r.get('company') or '?'}" + (
                f": {r['why']}" if r.get("why") else "")
    return out


def apply_rulings() -> list[str]:
    """Carry out the desk's rulings on the parked logos. What was done, as lines.

    THE RUN APPLIES THEM, NOT THE DESK. A ruling is a record the desk writes
    and publishes like any other; this moves or deletes the file on the side
    that owns assets/logos/ - the nightly's checkout - so the desk never holds
    a logo file the nightly also writes (review, 2026-11-01). Matched by the
    file's own hash: a ruling about one image never touches another.
    """
    done: list[str] = []
    rulings = load_rulings()
    if not rulings or not REVIEW.exists():
        return done
    for f in sorted(REVIEW.glob("*.*")):
        r = rulings.get(hashlib.sha256(f.read_bytes()).hexdigest())
        if not r:
            continue
        cid = f.stem
        if r.get("ruling") == "refuse":
            f.unlink()
            done.append(f"{cid}: refused at the desk, removed")
        elif r.get("ruling") == "accept" and r.get("company") == cid:
            if any(OUT.glob(f"{cid}.*")):
                f.unlink()
                done.append(f"{cid}: accepted, but a live logo is on file; parked copy removed")
            elif f.stat().st_size > LIVE_MAX_BYTES:
                done.append(f"{cid}: accepted, but {f.stat().st_size // 1024}KB is over "
                            f"the live cap; left parked")
            else:
                f.replace(logo_path(cid, f.suffix.lstrip("."), OUT))
                done.append(f"{cid}: accepted at the desk, now live")
    return done


def svg_runs(text: str) -> bool:
    """An SVG that can run something: script, foreignObject and its kin, an
    on* handler, or a javascript: URL. The one definition, used where a logo is
    fetched and by selftest's scan of everything on file."""
    import html as _html
    u = re.sub(r"[\t\n\r]", "", _html.unescape(text))
    return bool(re.search(r"<([\w.-]+:)?(script|foreignobject|iframe|embed|object)\b", u, re.I)
                or re.search(r"[\s/\"']on[a-z]+\s*=", u, re.I)
                or re.search(r"=\s*[\"']?[\x00-\x20]*javascript:", u, re.I))


# THE NOTES A REFUSAL LEAVES IN THE LOG (fetch_one's words, and the words
# of the logs written before 2026-12-25): robots.txt or the run refusing
# ("refused: ...", "refused earlier this run ..."), an icon's host refusing
# ("refused at an icon on <host>: HTTP 403", since 2026-12-27), a 401/403/429
# ("blocked to non-browser clients (403)"), a bot wall's page, and any note
# that names a 401/403/429 or a challenge (robots.txt itself answering one).
_REFUSED_LOGGED = re.compile(r"^(?:refused\b|blocked to non-browser clients\b|bot wall\b)|"
                             r"\bHTTP (?:401|403|429)\b|\bchalleng(?:e|ed|es)\b|cf-mitigated", re.I)


def refused_logged(e) -> bool:
    """Was this log entry's last failure the site refusing us (robots.txt,
    a 401/403/429, a challenge, a bot wall, a host refused that run, an
    icon's host refusing)? Its note says so, or it names a host that refused
    a read of the company ("refused", fetch_one's record: that read's and
    the earlier ones'). A transport failure - no answer at all - is not, and
    neither is an entry whose logo landed or was parked (ok)."""
    return isinstance(e, dict) and not e.get("ok") and (
        bool(e.get("refused")) or bool(_REFUSED_LOGGED.search(str(e.get("note") or ""))))


def due(cid: str, log: dict, have: set, parked: set, retry: bool,
        site: str = "") -> bool:
    """Whether a run should look for this company's logo.

    Never when one is live or parked for a look. Otherwise when it was never
    tried, when --retry says so, when its website changed since the last look
    (the desk's website save fetches nothing itself), or when the last thing
    found was parked and is gone - the desk refused it, so the page's next
    candidate gets its turn (the refused image is skipped by its hash).

    A SITE THAT REFUSED US IS NEVER ASKED AGAIN BY --retry (2026-12-25, the
    owner: "comply with cloudflare"). --retry re-asks a failure; a refusal is
    not one - robots.txt, a 401/403/429, a challenge, a bot wall - and asking
    it again from another run, or from a person's Mac, is the retry
    Cloudflare's review asked us not to make. Only a transport failure (and
    the outcomes that are no refusal) is retried; a refused company is asked
    again only once its website on file names another host.

    A REFUSAL AT AN ICON IS THE COMPANY'S (2026-12-27, review round 15): a
    read that met one is logged as one (fetch_one), so --retry passes it by
    like a refusal at the site. "Another host" is another than the site last
    read AND than every host that refused that read ("refused": an icon's
    host may be a CDN's): a website on file naming either is not asked.

    A LOGO THAT LANDED OR WAS PARKED IS NO FAILURE (review round 16): that
    company is looked for again as above - once its website changes, or the
    parked image is gone - whatever hosts refused the read that found it.
    The read that follows walls every host in the entry's "refused" from its
    start (fetch_one), so none of them is asked anything more for this
    company, and its entry keeps them. A robots.txt that answered a 5xx, or
    asked crawlers not to read an icon's address, refused nothing: that
    read's note is what it found, which is no refusal to --retry (robots.txt
    is asked first every time).
    """
    if cid in have or cid in parked:
        return False
    e = log.get(cid)
    if e is None:
        return True
    if not isinstance(e, dict):
        return True
    moved = bool(site and e.get("site") and e["site"] != site)
    if refused_logged(e):
        import ats
        held = {ats.refusal_key(h) for h in (e.get("refused") or ()) if isinstance(h, str)}
        return moved and ats.refusal_key(site) not in held | {ats.refusal_key(e["site"])}
    if retry or moved:
        return True
    return bool(e.get("review"))


def tidy(url: str) -> str:
    """The URL without its query string, for the log.

    Some sites serve their own icon from a presigned bucket URL whose query
    is a two-kilobyte expiring signature. Keeping it would bury the log in
    noise and record a credential-shaped string we have no business holding.
    """
    return url.split("?", 1)[0]


# Hosts that legitimately serve a company's own icon on its behalf. A logo
# coming from one of these is not evidence of anything either way, so the
# audit stays quiet about it rather than crying wolf 200 times.
CDNS = ("cloudfront", "amazonaws", "akamai", "cdn", "prismic", "imgix",
        "wixstatic", "squarespace", "shopify", "hubspot", "webflow",
        "googleusercontent", "cloudinary", "ctfassets", "hs-sites", "sanity",
        "contentful", "strapi", "vercel", "netlify", "azureedge", "fastly",
        "optimole", "exactdn", "shortpixel", "storyblok", "nitrocdn",
        "framerusercontent", "i0.wp.com", "wpenginepowered", "nxedge",
        "assetcdn", "imagekit", "zyrosite", "wsimg", "parastorage",
        "storage.googleapis", "supabase", "libnet", "myocv", "simpleview")


def audit() -> int:
    """Offline: which logos on file may not belong to the company they sit on.

    Two questions, both answerable without touching the network, and both
    about the one failure that is invisible once it lands - a logo that is a
    real image, correctly fetched, of somebody else's brand.

    1. Which images are byte-identical across companies. A shared file is
       either a duplicate company record, a parent whose child inherited its
       mark, or a hosting platform's default.
    2. Which were fetched from a host that is not the company's and not a CDN.
       Very often that is an acquisition the dataset has not caught up with.

    This reports. It does not delete: which of those three a shared image is
    a question about the companies, and that is the owner's to answer.
    """
    comps = {c["id"]: c for c in json.loads((DATA / "companies.json").read_text())}
    log = json.loads(LOG.read_text()) if LOG.exists() else {}
    by_hash: dict[str, list[str]] = {}
    for f in OUT.glob("*.*"):
        by_hash.setdefault(hashlib.sha256(f.read_bytes()).hexdigest(),
                           []).append(f.stem)

    def url_of(cid):
        e = log.get(cid) or {}
        u = e.get("url") or e.get("note") or ""
        return u if u.startswith("http") else ""

    shared = {h: v for h, v in by_hash.items() if len(v) > 1}
    print(f"{len(shared)} image(s) are on file for more than one company:")
    for h, ids in sorted(shared.items(), key=lambda kv: -len(kv[1])):
        print(f"  x{len(ids)} {', '.join(sorted(ids))}")
        print(f"       {url_of(sorted(ids)[0])[:110]}")

    print()
    odd = []
    for cid in sorted(by_hash and {i for v in by_hash.values() for i in v}):
        url, c = url_of(cid), comps.get(cid)
        if not url or not c:
            continue
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if any(k in host for k in CDNS):
            continue
        if not same_brand(c.get("website") or "", url, cid, c.get("name") or cid):
            odd.append((cid, c.get("website") or "", url))
    print(f"{len(odd)} logo(s) came from a host that is neither the company's "
          f"own domain nor a CDN - check for an acquisition:")
    for cid, site, url in odd:
        print(f"  {cid:38s} {site}\n      -> {url[:110]}")
    return 0


def load_proposed() -> dict[str, str]:
    """Websites another pass has PROPOSED but nobody has accepted.

    Read only. Their logos land in assets/logos/pending/ and stay dark until
    the website itself is ruled on.
    """
    if not PROPOSED_SITES.exists():
        return {}
    try:
        doc = json.loads(PROPOSED_SITES.read_text())
    except Exception:
        return {}
    rows = doc.get("proposals", doc) if isinstance(doc, dict) else doc
    out = {}
    if isinstance(rows, dict):
        rows = [dict(v, id=k) if isinstance(v, dict) else {"id": k, "website": v}
                for k, v in rows.items()]
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        cid = row.get("id") or row.get("company") or row.get("cid")
        url = (row.get("website") or row.get("url") or row.get("proposed")
               or row.get("site"))
        if cid and isinstance(url, str) and url.startswith("http"):
            out[cid] = url
    return out


def log_entry(res: dict, site, today: str) -> dict:
    """The log's record of one fetch_one result: what it found or why not,
    the website it read, the day, and the hosts that refused the read or an
    earlier read of the company ("refused": {host: why}, ok or not - what
    refusal_records.logo_refusals holds, due() reads and the next read walls)."""
    entry = {"ok": res["ok"], "note": res["note"][:120], "site": site, "on": today}
    if isinstance(res.get("refused"), dict) and res["refused"]:
        entry["refused"] = dict(sorted(res["refused"].items()))
    if res["ok"]:
        entry["via"] = res["via"]
        entry["url"] = res["url"]
        entry["sha256"] = res.get("sha256")
        if res["pending"]:
            # not live, and the log must say so or the next reader
            # will count it as coverage it does not have
            entry["pending"] = True
        if res.get("review"):
            entry["review"] = True      # parked for the desk, not live
    return entry


def main() -> int:
    # (no abbreviations: --retry is a person's call, and argparse took '--ret'
    # for it - the nightly's pin reads its run line for the whole word;
    # review round 16)
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument("--limit", type=int, default=400)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--all", action="store_true",
                    help="every company, not just the ones with open roles")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--audit", action="store_true",
                    help="offline: logos that may belong to another brand")
    ap.add_argument("--retry", action="store_true",
                    help="re-attempt companies that failed before. A failure "
                         "is a fact about one attempt, not about the company.")
    ap.add_argument("--proposed", action="store_true",
                    help="also try companies whose only website is a proposal "
                         "in data/proposed_websites.json. Those logos land in "
                         "assets/logos/pending/ and are not live.")
    ap.add_argument("--only", default="",
                    help="comma-separated company ids, for checking one rule")
    a = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    if a.audit:
        return audit()
    companies = json.loads((DATA / "companies.json").read_text())
    board = json.loads((DATA / "board.json").read_text())
    hiring = {o["id"]: o.get("open_roles", 0)
              for o in board.get("organizations", [])}
    log = json.loads(LOG.read_text()) if LOG.exists() else {}
    have = {f.stem for f in OUT.glob("*.*")}
    parked = {f.stem for f in PENDING.glob("*.*")} if PENDING.exists() else set()
    waiting = {f.stem for f in REVIEW.glob("*.*")} if REVIEW.exists() else set()

    if a.stats:
        print(f"{len(have)} logos on file, {len(log)} companies attempted")
        print(f"  of the {sum(1 for c in companies if hiring.get(c['id'])) } hiring, "
              f"{sum(1 for c in companies if hiring.get(c['id']) and c['id'] in have)} "
              f"have one")
        if parked:
            print(f"  {len(parked)} parked in pending/ behind a proposed website")
        return 0

    for line in apply_rulings():
        print(f"  {line}")
    have = {f.stem for f in OUT.glob("*.*")}
    waiting = {f.stem for f in REVIEW.glob("*.*")} if REVIEW.exists() else set()

    proposed = load_proposed() if a.proposed else {}
    only = {s.strip() for s in a.only.split(",") if s.strip()}

    todo = []
    for c in companies:
        cid = c["id"]
        if cid in have or (only and cid not in only):
            continue
        site, pending = c.get("website"), False
        if not site:
            site, pending = proposed.get(cid), True
            if not site or cid in parked:
                continue
            # a refusal stands for a proposed website too (due(): asked again
            # only once it names another host)
            if refused_logged(log.get(cid)) and not due(cid, log, have, waiting, a.retry, site):
                continue
        elif not due(cid, log, have, waiting, a.retry, site):
            continue
        # (the hosts that refused an earlier read of it: fetch_one walls them)
        e = log.get(cid)
        held = e.get("refused") if isinstance(e, dict) and isinstance(e.get("refused"), dict) else {}
        todo.append((cid, site, c.get("name") or cid, pending, held))
    # Companies with open roles first: they are the ones actually on screen.
    todo.sort(key=lambda t: -hiring.get(t[0], 0))
    if not a.all:
        todo = [t for t in todo if hiring.get(t[0], 0) > 0]
    todo = todo[:a.limit]
    if not todo:
        print("nothing to fetch")
        return 0

    print(f"fetching {len(todo)} logos with {a.workers} workers...", flush=True)
    got = 0
    by_via: dict[str, int] = {}
    sites = {t[0]: t[1] for t in todo}
    today = time.strftime("%Y-%m-%d")

    def safe(row):
        # ONE SITE'S SURPRISE IS ONE MISS. An exception out of a worker ended
        # ex.map and with it the run, after its files were written and before
        # its log was - so the same companies were fetched every night.
        # (fetch_one returns its own result for one, the refusals it met kept;
        # this is the backstop, and it keeps the earlier reads' the row holds)
        try:
            return fetch_one(row)
        except Exception as exc:                    # noqa: BLE001
            return {"id": row[0], "ok": False, "note": f"crashed: {type(exc).__name__}",
                    "via": None, "url": None, "pending": row[3], "review": False,
                    "refused": dict(row[4]) if len(row) > 4 and isinstance(row[4], dict) else {}}

    with cf.ThreadPoolExecutor(max_workers=a.workers) as ex:
        for i, res in enumerate(ex.map(safe, todo), 1):
            entry = log_entry(res, sites.get(res["id"]), today)
            if res["ok"]:
                got += 1
                by_via[res["via"]] = by_via.get(res["via"], 0) + 1
            log[res["id"]] = entry
            if i % 10 == 0:
                # as it goes: a step timeout keeps what was already found
                LOG.write_text(json.dumps(log, indent=1))
            if i % 25 == 0:
                print(f"  {i}/{len(todo)}, {got} found", flush=True)
    LOG.write_text(json.dumps(log, indent=1))
    total = sum(f.stat().st_size for f in OUT.glob("*.*"))
    print(f"{got} of {len(todo)} found · {len(list(OUT.glob('*.*')))} on file · "
          f"{total/1024:.0f} KB total")
    waiting_now = len(list(REVIEW.glob("*.*"))) if REVIEW.exists() else 0
    if waiting_now:
        print(f"  {waiting_now} parked in review/ for the desk's \"Logos to check\"")
    for via, n in sorted(by_via.items(), key=lambda kv: -kv[1]):
        print(f"    {n:4d} via {via}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
