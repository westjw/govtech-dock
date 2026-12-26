#!/usr/bin/env python3
"""Does every link the board publishes still lead where it says?

    python3 scripts/link_check.py              # check and report; nothing written
    python3 scripts/link_check.py --write      # data/link_health.json
    python3 scripts/link_check.py --id fathom
    python3 scripts/link_check.py --piles      # who has not answered for weeks; nothing fetched

THE CHECK THAT RE-ASKS. find_websites.identifies() judges a website once, at
discovery, and site_identity.py re-reads only the pages cached back then. A
domain that was a vendor's in March and a casino in September passes both,
because neither goes back and looks: gwfathom.com was taken down from the
company record on 2026-09-13 for serving crypto-casino spam and its CAREERS
link, on the same domain, was still on the public page three weeks later
(found 2026-10-05). So this fetches every outbound link the board publishes,
live - each company's website, its careers page and where it posts - and
says what each one is today.

FOUR FINDINGS, and only the first two hide a link:
  spam      the page's subject is gambling: three or more different gambling
            words, or an unmistakable one in its title - a job board sending
            visitors to slot sites under a vendor's name. Not a judgement call.
  for_sale  a for-sale or parking page, said in the words a reader sees (or a
            final address on a domain marketplace). Nothing of theirs is there.
  moved     the link now lands on a different registrable domain - usually an
            acquisition (cartegraph.com names OpenGov). The link may well be
            right; the RECORD may not be. Shown to a person, never hidden.
  unread    the fetch failed or was refused. A fact about the fetch, never about
            the company: a bot wall is not a dead link. With no HTTP answer at
            all, `why` names which silence it was (a domain gone from DNS is
            the only one that says the address is dead), and `plain_http` is
            where the same address goes over http - evidence for the record,
            and a for-sale page there hides the link like one over https.

AND IT REMEMBERS (2026-12-24). Each listed link carries `since` and `checks`:
the day it first gave this kind of answer and how many checks running it has.
Four piles come off that, each one row in the open-problems register that
--write keeps current (keep_register): published websites that gave no answer
for PILE_CHECKS checks, those that REFUSE the check (a 403 is the site turning
this network away, never a dead site: the two are never added together),
websites whose title and heading never name the company (`names`, a suspicion
for a person, never a change), and websites this check HIDES (spam or for
sale, not cleared by the owner), from the first check that hides one.
`sibling` is the same address with or without www, asked before a domain is
called gone.

build_board reads link_health.json and does not publish a link flagged spam or
for_sale (the record is untouched; a person fixes it from the admin), unless the
owner cleared that spam flag in data/link_rulings.json for the page as it was
(the same title and final host; see cleared()). Paced
per host through ats._page, identified, live (no HTTP cache - a cached 304
hides the redirect that is the whole finding).

ROBOTS.TXT AT EVERY HOP, AND A REFUSAL IS LEFT ALONE (owner, 2026-12-25:
"comply with cloudflare"). Cloudflare's verified-bot review asked that the
crawler obey robots.txt for every request and never try a refused target by
another door. A liveness check was exempt from robots.txt; it is not any
more: each link is walked through ats._page, robots.txt asked before every
hop is sent. A link robots.txt refuses is `unread` with why "robots.txt asks
us not to" (ROBOTS_REFUSED), and one the site refused in any other way with no
status to show for it - robots.txt itself answering 403, a challenge, or a 429
again after its wait (a robots.txt 401 or 404 is no rules, RFC 9309's
"unavailable": the owner's Ashby ruling, 2026-12-26), a challenge at any
status, a host the run already holds refused - with why
"refused" (REFUSED): both are refusals in their pile, never "no answer" and
never a dead site. A refused link (those, a 401/403/429, or a connection the
site hung up) is never asked again over plain http or at its other spelling:
those are other doors to the same site.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import html as htmllib
import json
import pathlib
import re
import sys
import urllib.parse as up

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "scripts"))
import ats            # noqa: E402
import site_identity  # noqa: E402

OUT = DATA / "link_health.json"
HIDE = ("spam", "for_sale")
MARKET = re.compile(r"(^|\.)(hugedomains|dan|afternic|sedo|dynadot|undeveloped|"
                    r"domainmarket|buydomains|bodis|parkingcrew|sedoparking)\.(com|net|io)$", re.I)
LANDER = re.compile(r"/lander(/|$|\?)", re.I)
TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)
TAGS = re.compile(r"<(script|style|noscript)\b.*?</\1>|<[^>]+>", re.S | re.I)
H1 = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.S | re.I)


def registrable(host: str) -> str:
    """example.co.uk -> example.co.uk, www.a.example.com -> example.com (close enough
    for "did it leave the domain": a second-level public suffix keeps three labels)."""
    h = (host or "").lower().strip(".")
    if h.startswith("www."):
        h = h[4:]
    parts = h.split(".")
    if len(parts) >= 3 and len(parts[-2]) <= 3 and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def brand_changed(url: str, final: str) -> bool:
    """A redirect onto a different NAME, not just a new address for the same one.
    automotus.co -> automotus.ai and aurelian.io -> aurelian.com are the same
    company moving house; cartegraph.com -> opengov.com is a purchase."""
    a = re.sub(r"[^a-z0-9]", "", registrable(up.urlsplit(url).hostname or "").split(".")[0])
    b = re.sub(r"[^a-z0-9]", "", registrable(up.urlsplit(final).hostname or "").split(".")[0])
    if not a or not b or a == b:
        return False
    return not (a in b or b in a or a[:5] == b[:5])


def links_of(c: dict) -> list[tuple[str, str]]:
    """(field, url) for every link the board publishes for this company."""
    out = []
    if (c.get("website") or "").strip():
        out.append(("website", c["website"].strip()))
    ats_ = c.get("ats") or {}
    if ats_.get("type") == "html" and str(ats_.get("ref") or "").startswith("http"):
        out.append(("board", ats_["ref"]))
    pa = c.get("posts_at")
    if isinstance(pa, dict) and str(pa.get("url") or "").startswith("http"):
        out.append(("posts_at", pa["url"]))
    return out


# A WORD IS NOT A SUBJECT. The first full run flagged 33 links as spam and 31
# were vendors: BondLink says "slot" seven times (time slots), Trimble "spin"
# ten (a loading spinner's name in the page text). The three real hijacks
# carry FIVE or more different gambling words - gwfathom.com casino, spins,
# jackpot, sportsbook, betting - so a page is spam when it uses at least
# three different ones, or when its title names an unmistakable one.
STRONG = re.compile(r"\b(casinos?|gacor|togel|judi|maxwin|sportsbooks?|taruhan|"
                    r"situs\s+slot|slots?\s+online|mahjong\s+ways)\b", re.I)
SPAM_DISTINCT = 3

# A FOR-SALE PAGE SAYS SO, in words a reader sees. find_websites._parked also
# counts a registrar's NAME anywhere in the first 4KB, which is right for
# rejecting a guessed domain at discovery and wrong for hiding a published
# link: legacymark.com is a real cemetery-software vendor whose page loads a
# GoDaddy script. Here only the visible text and the title count.
FOR_SALE = re.compile(r"domain (is )?for sale|buy this domain|this domain may be for sale|"
                      r"[\w-]+\.(com|net|io|co|us|ai|org)\s+(is\s+)?for sale|"
                      r"domains for sale|parked domain|parked free|domain parking", re.I)


def is_spam(title: str, text: str) -> bool:
    hits = {m.group(0).lower().rstrip("s") for m in site_identity.SPAM.finditer(text or "")}
    total = len(site_identity.SPAM.findall(text or ""))
    return (len(hits) >= SPAM_DISTINCT and total >= site_identity.SPAM_MIN) \
        or bool(STRONG.search(title or ""))


def judge(url: str, status: int | None, final: str, html: str) -> dict:
    """What the link is today."""
    m = TITLE.search(html or "")
    title = htmllib.unescape(re.sub(r"\s+", " ", m.group(1))).strip()[:160] if m else ""
    if status is None or status >= 400 or not html:
        return {"kind": "unread", "status": status, "final": final, "title": title}
    text = htmllib.unescape(TAGS.sub(" ", html[:300000]))
    if is_spam(title, text):
        return {"kind": "spam", "status": status, "final": final, "title": title}
    fhost = (up.urlsplit(final).hostname or "")
    if FOR_SALE.search(title + " " + text[:6000]) or MARKET.search(fhost) \
            or LANDER.search(up.urlsplit(final).path or ""):
        return {"kind": "for_sale", "status": status, "final": final, "title": title}
    if registrable(fhost) != registrable(up.urlsplit(url).hostname or ""):
        return {"kind": "moved", "status": status, "final": final, "title": title}
    return {"kind": "ok", "status": status, "final": final, "title": title}


# WHICH SILENCE. The 2026-10-07 run listed 61 websites as answering nothing,
# with no status and no reason, and they were five different facts: 17
# domains gone from DNS, a dozen certificates expired (thecitybase.com,
# escapetech.com - both now redirect, over plain http, to the company that
# bought them), timeouts, and dropped connections. Only the first says the
# address is dead; a person fixing the record needs to know which it is.
SILENCES = (
    ("no such domain", re.compile(r"NameResolution|getaddrinfo|nodename nor servname|"
                                  r"Name or service not known|No address associated", re.I)),
    ("certificate expired", re.compile(r"certificate has expired", re.I)),
    ("certificate is for another address", re.compile(r"[Hh]ostname mismatch|doesn't match|"
                                                      r"not valid for", re.I)),
    ("certificate not trusted", re.compile(r"CERTIFICATE_VERIFY_FAILED|SSLCertVerification", re.I)),
    ("secure connection failed", re.compile(r"SSLError|SSL:|TLSV1|WRONG_VERSION", re.I)),
    ("timed out", re.compile(r"Timeout|timed out", re.I)),
    ("connection refused", re.compile(r"ConnectionRefused|Connection refused", re.I)),
    ("connection dropped", re.compile(r"ConnectionReset|Connection reset|Connection aborted|"
                                      r"RemoteDisconnected", re.I)),
)


# The answers that are a site turning this check away rather than a site
# being gone (2026-12-25, "comply with cloudflare"): counted as refusals, and
# never asked again by another door (plain http, the other spelling).
ROBOTS_REFUSED = "robots.txt asks us not to"
REFUSED = "refused"
# (the words a robots.txt refusal was filed under until 2026-12-25, which the
# history still holds: still a refusal)
_ROBOTS_REFUSED_BEFORE = "refused by robots.txt"
REFUSALS = ("connection dropped", ROBOTS_REFUSED, REFUSED, _ROBOTS_REFUSED_BEFORE)


def why_unanswered(err: str) -> str:
    """The reason a fetch got no HTTP answer at all, from the error's text."""
    for why, pat in SILENCES:
        if pat.search(err or ""):
            return why
    return "network error"


def fetch(url: str) -> tuple[int | None, str, str, str]:
    """(status or None, final url, body, why there was no answer). Live: no
    HTTP cache."""
    ats.HTTP_CACHE = None
    try:
        # (every hop asked of robots.txt before it is sent: ats._page walks
        # the redirects itself - 2026-12-25, "comply with cloudflare")
        r = ats._page(url)
        return 200, getattr(r, "url", url) or url, getattr(r, "text", "") or "", ""
    except ats.RobotsRefused as exc:
        # (robots.txt asking us not to read the page; robots.txt ITSELF
        # refusing us - a 401/403/429 or a challenge - is the site refusing)
        return None, url, "", REFUSED if ats.refused_us(exc) else ROBOTS_REFUSED
    except ats.AtsError as exc:
        # (the status this answer began with: "refused earlier this run: ...
        # (HTTP 403)" names an earlier answer, not this one)
        m = re.match(r"HTTP (\d{3})", str(exc)) or (None if ats.refused_us(exc) else
                                                      re.search(r"HTTP (\d{3})", str(exc)))
        code = int(m.group(1)) if m else None
        if code in (401, 403, 429):
            return code, url, "", ""             # a refusal with its status (state(): refused)
        if ats.refused_us(exc):
            # a challenge answered 200 or 202 (no answer to read), a host the
            # run already holds refused: a refusal, never "no answer"
            return None, url, "", REFUSED
        if code:
            return code, url, "", ""
        return None, url, "", why_unanswered(str(exc))
    except Exception as exc:                                # noqa: BLE001
        return None, url, "", why_unanswered(repr(exc))


def moved_to(row: dict) -> str | None:
    """Where this link lands on another domain, if it does: the link itself,
    or - when the https address gave no answer - the same address over plain
    http. thecitybase.com's certificate has expired and over http it goes to
    Euna; that redirect is the acquisition evidence, even though a visitor
    clicking the https link sees only a certificate warning."""
    if row.get("kind") == "moved":
        return row.get("final")
    plain = row.get("plain_http") or {}
    if plain.get("kind") == "moved":
        return plain.get("final")
    return None


def sibling_of(url: str) -> str | None:
    """The same address at the other spelling of its host: www.example.com for
    example.com and back. None for any other host (jobs.example.com has no
    such twin)."""
    parts = up.urlsplit(url)
    host = (parts.hostname or "").lower()
    if not host or parts.port:
        return None
    if host.startswith("www."):
        other = host[4:]
    elif host == registrable(host):
        other = "www." + host
    else:
        return None
    return up.urlunsplit((parts.scheme, other, parts.path, parts.query, ""))


def headings(html: str) -> str:
    """The page's main headings as a reader sees them (the first three h1s)."""
    out = []
    for m in H1.finditer((html or "")[:300000]):
        t = re.sub(r"\s+", " ", htmllib.unescape(TAGS.sub(" ", m.group(1)))).strip()
        if t:
            out.append(t[:160])
        if len(out) == 3:
            break
    return " | ".join(out)


def check(companies: list, get=fetch, workers: int = 8, names: dict | None = None) -> dict:
    """{company_id: [{field, url, kind, status, final, title, why?, plain_http?,
    sibling?}]} for every link. Pass `names` (a dict) to have it filled with
    the websites whose title and heading never name their company
    (name_suspicion), from the pages already fetched here: no page is asked
    twice for it."""
    jobs = [(c["id"], field, url) for c in companies for field, url in links_of(c)]
    seen: dict = {}
    heads: dict = {}
    out: dict = {}

    def one(url):
        status, final, body, why = (tuple(get(url)) + ("",))[:4]
        res = judge(url, status, final, body)
        heads[url] = headings(body)
        if status is None:
            res["why"] = why or "network error"
        # PLAIN HTTP, AS EVIDENCE ONLY. The published https link stays unread
        # - that is what a visitor gets - but where the same address goes over
        # http says whether the company moved, was bought, or let the domain
        # go to a for-sale page. A dead domain has nothing to ask.
        # NEVER OF A LINK THAT WAS REFUSED (2026-12-25, "comply with
        # cloudflare"): plain http is another door to the same site.
        if status is None and res["why"] != "no such domain" and res["why"] not in REFUSALS \
                and url.lower().startswith("https://"):
            s2, f2, b2, _w = (tuple(get("http://" + url[8:])) + ("",))[:4]
            if s2 == 200 and b2:
                plain = judge(url, s2, f2, b2)
                res["plain_http"] = {"kind": plain["kind"], "final": f2, "title": plain["title"]}
        # THE OTHER SPELLING, BEFORE A DOMAIN IS CALLED GONE. Of the 14
        # websites "no such domain" on 2026-12-23, two were only the spelling
        # on file: www.sspco.com has no address and sspco.com answers. One
        # more request, for a link that gave no answer at all; evidence for
        # the record, like plain_http - the published link stays unread.
        # NEVER OF A SITE THAT ANSWERED OR HUNG UP. A 403, a 429 or a 5xx is
        # a server that is there, and so is a dropped connection (state():
        # all 40 on 2026-12-23 began the same week, a wall hanging up on this
        # network): no domain is about to be called gone, and a second
        # request at every wall, every week, is what gets a crawler refused.
        # (nor of one robots.txt refused: 2026-12-25, "comply with cloudflare")
        twin = sibling_of(url) if status is None and res["why"] not in REFUSALS else None
        if twin:
            s3, f3, b3, _w = (tuple(get(twin)) + ("",))[:4]
            # written either way: a pile row can only say "the other
            # spelling does not answer" of a link whose twin was asked
            res["sibling"] = {"url": twin, "kind": "unread"}
            if s3 == 200 and b3:
                there = judge(twin, s3, f3, b3)
                res["sibling"] = {"url": twin, "kind": there["kind"], "final": f3,
                                  "title": there["title"]}
        return res

    urls = sorted({u for _, _, u in jobs})
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(one, u): u for u in urls}
        for n, fut in enumerate(cf.as_completed(futs), 1):
            seen[futs[fut]] = fut.result()
            if n % 250 == 0:
                print(f"  ... {n}/{len(urls)} links", flush=True)
    for cid, field, url in jobs:
        out.setdefault(cid, []).append({"field": field, "url": url, **seen[url]})
    if names is not None:
        others = _names_on_file(companies)
        for c in companies:
            web = (c.get("website") or "").strip()
            r = seen.get(web)
            if not r or r["kind"] != "ok":
                continue
            found = name_suspicion(c, r.get("title") or "", heads.get(web) or "", others)
            if found:
                names[c["id"]] = {"url": web, **found}
    return out


# DOES THE PAGE NAME THE COMPANY? The 2026-12-23 hand review corrected nine
# websites that belonged to somebody else (a band, a steel firm, an agency's
# page); the weekly check had a row for one of them, because a wrong site that
# ANSWERS reads "ok". site_identity.py asks the question of page bodies cached
# on a laptop (data/site_pages/ is not in the repo), so on GitHub nothing asked
# it at all. This asks it here, of the title and h1 the check already holds:
# no new request, no model.
#
# IT IS A SUSPICION. A title is one line: it cannot tell DragonForce the band
# from DragonForce the vendor (the name is right there), and a company whose
# site uses a brand the record does not carry reads as "never names". So the
# finding goes to a person's pile and changes nothing; a name a person adds to
# also_known_as settles it for good (site_identity.names_itself counts every
# alias: "a person answered that question already").
NAME_MIN_TEXT = 12       # "Home", "Welcome" and an empty title say nothing either way
OTHER_NAME_MIN = 6       # a shorter name on file (Apex, Vector) is a word in anyone's title


def _own_names(c: dict) -> list:
    """Every name this record answers to: its name and aliases, its brands,
    the parent or board owner on file (a page naming the buyer we already
    know about is the Acquisitions queue's, not a new suspicion), and the
    label of its own address (tylertech for tylertech.com)."""
    out = [c.get("name") or ""] + [a for a in (c.get("also_known_as") or []) if isinstance(a, str)]
    out += [b.get("name") or "" for b in (c.get("brands") or []) if isinstance(b, dict)]
    out += [x for x in (c.get("parent"), c.get("board_owner")) if isinstance(x, str)]
    if isinstance(c.get("acquired"), dict):
        out.append(str(c["acquired"].get("parent") or ""))
    label = registrable(up.urlsplit(c.get("website") or "").hostname or "").split(".")[0]
    out.append(label)
    return [n for n in out if n.strip()]


def _names_on_file(companies: list) -> list:
    """(id, pattern) for every company whose name is long enough to be looked
    for as whole words in another company's title."""
    out = []
    for c in companies:
        core = " ".join(site_identity._core(c.get("name") or ""))
        if len(site_identity._norm(core)) >= OTHER_NAME_MIN:
            out.append((c["id"], re.compile(r"(?<![A-Za-z0-9])" + re.escape(core) + r"(?![A-Za-z0-9])", re.I)))
    return out


def name_suspicion(c: dict, title: str, h1: str, others: list) -> dict | None:
    """None when the title or heading names the company (or says too little to
    tell); else {kind: names_another | never_names, title, h1, other?}."""
    text = f"{title} | {h1}" if h1 else title
    if len(re.sub(r"[^A-Za-z0-9]", "", text)) < NAME_MIN_TEXT:
        return None
    own = _own_names(c)
    if site_identity.names_itself(text, own):
        return None
    # its initials, as a word of capitals: "NRC | Research for local government"
    for n in own:
        caps = "".join(t[0] for t in site_identity._core(n) if t[:1].isalpha()).upper()
        if len(caps) >= 3 and re.search(r"(?<![A-Za-z0-9])" + re.escape(caps) + r"(?![A-Za-z0-9])", text):
            return None
    found = {"title": title[:160], "h1": h1[:160]}
    for oid, pat in others:
        if oid != c.get("id") and pat.search(text):
            return {"kind": "names_another", "other": oid, **found}
    if not site_identity.dominant(text, {t.lower() for n in own for t in site_identity._core(n)}):
        return None
    return {"kind": "never_names", **found}


# HOW LONG HAS IT BEEN LIKE THIS. link_health.json was rewritten whole every
# Wednesday, so a website dead for eight weeks looked exactly like one that
# timed out once: over the eight weekly files 2026-11-04..12-23, 45 published
# companies' websites gave no answer or a 404 EVERY week and nothing said so
# (13 of them domains gone from DNS). `since` and `checks` are carried from
# the last file to this one, for as long as the link keeps giving the same
# kind of answer.
PILE_CHECKS = 3


def state(r: dict) -> str:
    """The kind of answer a link gave, for "the same as last week". No answer
    at all and a 404/410 are one state (gone: a dead domain times out one week
    and fails DNS the next); any other refusal or error status is another
    (refused: the site answered and turned the check away).

    A DROPPED CONNECTION IS A SERVER THAT IS THERE. Of the 90 websites with no
    HTTP answer for three checks on 2026-12-23, 40 were "connection dropped"
    and all 40 began in the same week (2026-12-02): a wall hanging up on
    the runner's network, which is a refusal without a status line. Counted as
    gone they would have outnumbered the 50 that are."""
    if r.get("kind") != "unread":
        return str(r.get("kind"))
    status = r.get("status")
    if status is None:
        return "refused" if r.get("why") in REFUSALS else "gone"
    if status in (404, 410):
        return "gone"
    return "refused" if isinstance(status, int) and status >= 400 else "unread"


def carry(prev: dict | None, links: dict, today: str, names: dict | None = None) -> dict:
    """Stamp `since` and `checks` on every listed link (and name suspicion)
    from the previous check's file. A row the last file lists in the same
    state keeps its `since` and counts one more check; anything else starts
    today at 1. A second run on the same day counts nothing twice. A row from
    a file written before 2026-12-24 has no `since`: that file's own day
    stands in, and it counts as one check."""
    prev = prev if isinstance(prev, dict) else {}
    prev_day = prev.get("checked_on")
    was = {(cid, r.get("field"), r.get("url")): r
           for cid, rows in (prev.get("links") or {}).items() if isinstance(rows, list)
           for r in rows if isinstance(r, dict)}

    def stamp(r: dict, p: dict | None, same: bool) -> None:
        if p and same:
            n = int(p.get("checks") or 1)
            r["since"] = p.get("since") or prev_day or today
            r["checks"] = n if prev_day == today else n + 1
        else:
            r["since"], r["checks"] = today, 1

    for cid, rows in links.items():
        for r in rows:
            p = was.get((cid, r.get("field"), r.get("url")))
            stamp(r, p, bool(p) and state(p) == state(r))
    was_named = prev.get("names") if isinstance(prev.get("names"), dict) else {}
    for cid, r in (names or {}).items():
        p = was_named.get(cid) if isinstance(was_named.get(cid), dict) else None
        stamp(r, p, bool(p) and p.get("url") == r.get("url") and p.get("kind") == r.get("kind"))
    return links


def piles(health: dict | None, companies: list, rul: dict | None = None) -> dict:
    """{"gone": [...], "refused": [...], "names": [...], "hidden": [...]}: the
    published companies (in scope, the website still the one on file) whose
    website has given no answer, or a refusal, for PILE_CHECKS checks running,
    those whose page never names them, and those whose website this check
    hides. Each row: id, name, url, since, checks, why. `rul` is the owner's
    link rulings (read from the file when not given).

    A HIDDEN WEBSITE IS IN ITS PILE FROM THE FIRST CHECK. build_board drops a
    link flagged spam or for sale, so the company publishes with no website:
    Nuvei's own site was hidden on 2026-12-09, 12-16 and 12-23 before a person
    noticed, and the first three piles could not have told him either (the
    link answered, 200, with the company's name in its title). There is no
    count to wait for: the link is gone from the site the day it is flagged.
    A flag the owner cleared (cleared()) hides nothing and is not listed; a
    link hidden for what it serves over plain http is listed here only, never
    with the ones that do not answer.

    THE TWO ARE NEVER ADDED TOGETHER. HTTP 403 rows went from 92 to 174 in the
    one week to 2026-12-23: that is sites refusing the check's network, and a
    browser opens them. Counted with the dead ones it would bury the 45 that
    are really gone under a hundred that are fine."""
    health = health if isinstance(health, dict) else {}
    live = {c["id"]: c for c in companies if isinstance(c, dict) and c.get("id")
            and not c.get("out_of_scope") and (c.get("website") or "").strip()}
    out: dict = {"gone": [], "refused": [], "names": [], "hidden": []}
    not_published = hidden(health, rul)
    for cid, rows in (health.get("links") or {}).items():
        c = live.get(cid)
        for r in rows if c and isinstance(rows, list) else []:
            if r.get("field") != "website" or r.get("url") != c["website"].strip():
                continue
            if r["url"] in not_published:
                plain = r.get("plain_http") if isinstance(r.get("plain_http"), dict) else {}
                what = r.get("kind") if r.get("kind") in HIDE else plain.get("kind")
                why = "reads as gambling spam" if what == "spam" else "a for-sale or parking page"
                out["hidden"].append({"id": cid, "name": c.get("name"), "url": r["url"],
                                      "since": r.get("since"), "checks": r.get("checks"),
                                      "why": why if r.get("kind") in HIDE else f"{why}, over plain http",
                                      "title": r.get("title") or plain.get("title") or ""})
                continue
            st = state(r)
            if st not in ("gone", "refused") or int(r.get("checks") or 0) < PILE_CHECKS:
                continue
            twin = r.get("sibling") if isinstance(r.get("sibling"), dict) else {}
            out[st].append({"id": cid, "name": c.get("name"), "url": r["url"],
                            "since": r.get("since"), "checks": r.get("checks"),
                            "why": r.get("why") or f"HTTP {r.get('status')}",
                            **({"twin_asked": True} if twin.get("url") else {}),
                            **({"answers_at": twin.get("url")} if twin.get("kind") in ("ok", "moved") else {})})
    named = health.get("names") if isinstance(health.get("names"), dict) else {}
    for cid, r in named.items():
        c = live.get(cid)
        if not c or not isinstance(r, dict) or r.get("url") != c["website"].strip():
            continue
        # asked again of the record as it is NOW: an alias added since the
        # check settles the row before the next one runs
        if site_identity.names_itself(f"{r.get('title') or ''} | {r.get('h1') or ''}", _own_names(c)):
            continue
        out["names"].append({"id": cid, "name": c.get("name"), "url": r["url"],
                             "since": r.get("since"), "checks": r.get("checks"),
                             "why": (f"names {r.get('other')}" if r.get("kind") == "names_another"
                                     else "never names the company"),
                             "title": r.get("title") or r.get("h1") or ""})
    for rows in out.values():
        rows.sort(key=lambda x: (x.get("since") or "", x["id"]))
    return out


# ONE ROW A PILE IN THE OPEN-PROBLEMS REGISTER, KEPT CURRENT HERE. The check's
# answer used to stop in link_health.json, which only the Acquisitions queue
# reads (and only for redirects): 45 dead websites for eight weeks and nobody
# was told. A pile is one register row with its count (the register's own
# rule), and its ids are these prefixes, so the desk's "Open problems" tab
# shows it with no new tab to build.
REGISTER_BY = "agent:links-weekly"
REGISTER = {
    "gone": "co-websites-not-answering",
    "refused": "co-websites-refuse-the-link-check",
    "names": "co-websites-name-suspicion",
    "hidden": "co-websites-hidden-by-the-link-check",
}
# the owner's question about what a dead or hidden website should do to the
# company's listing; the pile's next step points at it and decides nothing
OWNER_QUESTION = "co-website-hidden-or-dead-what-then"


def _register_row(kind: str, rows: list, day: str) -> dict:
    n = len(rows)
    oldest = min((r.get("since") or day) for r in rows) if rows else day
    whys: dict = {}
    for r in rows:
        whys[r["why"]] = whys.get(r["why"], 0) + 1
    reasons = ", ".join(f"{w} {k}" for w, k in sorted(whys.items(), key=lambda x: (-x[1], x[0]))[:8])
    listing = "The list, each with its reason and date: python3 scripts/link_check.py --piles."
    if kind == "gone":
        twins = sum(1 for r in rows if r.get("answers_at"))
        asked = sum(1 for r in rows if r.get("twin_asked"))
        # NEVER "0 answer at the other spelling" OF LINKS NOBODY ASKED. The
        # history rebuilt on 2026-12-24 from thirteen weekly files holds no
        # twin answers (the twin is asked from that day on), and the first
        # row filed said 0 of 50 answer there, which nothing had measured.
        spelling = (f"{twins} of the {asked} whose other spelling (with or without www) was asked answer "
                    f"there: for those only the address on file is wrong." if asked else
                    "The other spelling of each address (with or without www) has not been asked yet; "
                    "the next weekly check asks it.")
        subject = f"{n} published companies' websites have not answered for {PILE_CHECKS} weekly checks or more"
        says = (f"At the weekly link check of {day} the website on file for {n} published companies gave "
                f"no answer or a 404, each for at least {PILE_CHECKS} checks running; the longest since "
                f"{oldest}. By reason: {reasons}. {spelling} {listing}")
        nxt = ("Open each in a browser. Where the other spelling answers, save that address on the "
               "company. Where the company moved or was bought, save its new website or merge it at the "
               f"desk. Where nothing of theirs is left, it is yours to rule (see {OWNER_QUESTION}). A "
               "site that answers again leaves this pile at the next weekly check.")
    elif kind == "refused":
        subject = (f"{n} published companies' websites turn the weekly link check away "
                   f"({PILE_CHECKS} checks or more)")
        says = (f"At the weekly link check of {day} the website on file for {n} published companies "
                f"answered with a refusal or a server error, or hung up, each for at least {PILE_CHECKS} checks "
                f"running; the longest since {oldest}. By answer: {reasons}. This is the site turning the "
                f"check's network or its user agent away, not a dead site: these are kept apart from the "
                f"websites that do not answer at all. {listing}")
        # (it proposed "running the check from another network" until 2026-12-25,
        # and "open a few in a browser" until later that day: a site that
        # refused the crawler is left alone - the owner, "comply with
        # cloudflare" - no person's browser is a way round it, and the only
        # cure is the crawler being let in)
        nxt = ("Nothing to fix on the records, and none of them is opened by hand. A site that turns the "
               "check away is left alone until Cloudflare verifies the crawler (Web Bot Auth) or the site "
               "lets it in: no other door, machine or network asks it, nor a person's browser; only the "
               "weekly check itself asks again, the same way. If the count keeps growing the cure is on "
               "the crawler's side, never one record at a time.")
    elif kind == "hidden":
        subject = f"{n} published companies show no website: the link check hides it (spam or for sale)"
        says = (f"At the weekly link check of {day} the website on file for {n} published companies read as "
                f"gambling spam or as a for-sale page, so the board does not publish the link and each "
                f"company shows with no website; the longest since {oldest}. By finding: {reasons}. The "
                f"rule is sometimes wrong about a real site: a payment firm that names casinos among its "
                f"merchants was hidden for three weeks in December 2026. {listing}")
        nxt = ("Open each in a browser. If it is the company's own site, say so: your ruling on that page "
               "(data/link_rulings.json) clears a spam flag and the link publishes again at the next "
               "build. If the address was taken over or is for sale, save the company's right website "
               f"at the desk; if it has none any more, that is yours to rule (see {OWNER_QUESTION}).")
    else:
        other = sum(1 for r in rows if r["why"].startswith("names "))
        subject = f"{n} websites on file may not be the company's own (a suspicion from the page's title)"
        says = (f"A SUSPICION, not a finding. At the weekly link check of {day} the title and main "
                f"heading of the website on file for {n} published companies never name the company or "
                f"any other name on its record; {other} of those name another company on file. A site "
                f"that uses a brand the record does not carry reads the same way. Nothing was changed "
                f"and no link is hidden. {listing}")
        nxt = ("Open each site. If it is theirs under another name, add that name to the company's "
               "also-known-as and it leaves this pile. If it is another firm's site, correct the "
               "website on the company, then have its news and write-up read again.")
    return {"area": "companies", "topic": "websites", "subject": subject, "says": says, "next": nxt,
            "filed_by": REGISTER_BY, "status": "open", "kind": "pile", "count": n,
            "evidence": ["data/link_health.json", "scripts/link_check.py"],
            "subject_ids": [r["id"] for r in rows], "checked_on": day}


def _desk_dismissed(data: pathlib.Path) -> set:
    """The open-problem ids a person dismissed at the desk (admin_dismissed
    .json, queue `problems`, in either shape that file has been written)."""
    try:
        d = json.loads((data / "admin_dismissed.json").read_text())
    except (OSError, ValueError):
        return set()
    if not isinstance(d, dict):
        return set()
    nested = d.get("problems") if isinstance(d.get("problems"), dict) else {}
    return set(nested) | {k.split(":", 1)[1] for k in d if k.startswith("problems:")}


def counted(health: dict | None) -> bool:
    """Whether this file carries the count of checks at all: some listed link
    has `checks`. A file written before 2026-12-24, or one a merge put back
    without them, has none, and every row carried from it reads as two checks:
    under PILE_CHECKS, so both piles come out empty with 50 and 124 websites
    still down (run on the real files, 2026-12-24)."""
    return any(isinstance(r, dict) and isinstance(r.get("checks"), int)
               for rows in ((health or {}).get("links") or {}).values() if isinstance(rows, list)
               for r in rows)


# the piles that are a count of checks running: empty for want of a history
# is not empty
COUNTED_PILES = ("gone", "refused")


def keep_register(found: dict, day: str, register=None, dismissed: set | None = None,
                  history: bool = True) -> list:
    """Bring the pile rows of the open-problems register up to this check.
    Returns what it did, in words.

    A PERSON'S WORD ON A ROW STANDS. The register is "dismissed when it is
    settled, and no script re-opens it": so the row this updates is the newest
    one that is open and not dismissed at the desk. A row he resolved or
    dismissed is never touched again, and a NEW row (the prefix and the day)
    is filed only when the pile holds a company none of the rows HE settled
    listed. An empty pile resolves its open row, in this script's own name.

    THIS SCRIPT'S OWN "THE PILE IS EMPTY" IS NOBODY'S RULING. It was counted
    with his: a row the check resolved itself (every company on it answered,
    or got the alias the row asks for) still "settled" its companies, so one
    that came back weeks later - its domain now someone else's - was "in a row
    a person already settled; nothing filed", and no person had settled
    anything. Only a row dismissed at the desk, or resolved by anyone but
    REGISTER_BY, settles a company. A pile that fills again is filed as a new
    row; the one this script closed stays closed, as the record of when the
    pile was empty.

    AND NO ROW IS RESOLVED FOR WANT OF A HISTORY (`history`, counted() of the
    file the counts were carried from): with none, the two counted piles are
    empty whatever the websites are doing, so their rows are left as they
    stand and say so."""
    import open_problems as op
    rows = op.load() if register is None else register
    dismissed = _desk_dismissed(DATA) if dismissed is None else dismissed
    said = []
    for kind, base in REGISTER.items():
        pile = found.get(kind) or []
        mine = [r for r in rows if r["id"] == base or r["id"].startswith(base + "-2")]
        live = [r for r in mine if r.get("status") == "open" and r["id"] not in dismissed]
        if live:
            row = max(live, key=lambda r: r.get("filed_on") or "")
            if not pile and kind in COUNTED_PILES and not history:
                said.append(f"{row['id']}: left as it stands; the last file carried no count of checks, "
                            f"so an empty pile says nothing")
                continue
            if not pile:
                row.update(status="resolved", resolved_on=day, resolved_by=REGISTER_BY, count=0,
                           resolved_why=f"the pile was empty at the weekly link check of {day}")
                said.append(f"{row['id']}: resolved, the pile is empty")
                continue
            row.update(_register_row(kind, pile, day), id=row["id"], filed_on=row["filed_on"],
                       filed_by=row["filed_by"])
            said.append(f"{row['id']}: {len(pile)}")
        elif pile:
            his = [r for r in mine if r["id"] in dismissed
                   or (r.get("status") == "resolved" and r.get("resolved_by") != REGISTER_BY)]
            settled = {i for r in his for i in (r.get("subject_ids") or [])}
            new_id = f"{base}-{day}"
            if his and not [r for r in pile if r["id"] not in settled]:
                said.append(f"{base}: {len(pile)}, all in a row a person already settled; nothing filed")
                continue
            same_day = next((r for r in rows if r["id"] == new_id), None)
            if same_day is not None and same_day in his:
                said.append(f"{base}: {len(pile)}; today's row is one a person settled, nothing filed")
                continue
            if same_day is not None:
                # this script's own row of today, closed by an earlier run today
                for k in ("resolved_on", "resolved_by", "resolved_why"):
                    same_day.pop(k, None)
                same_day.update(_register_row(kind, pile, day), id=new_id, filed_on=same_day["filed_on"],
                                filed_by=same_day["filed_by"])
                said.append(f"{new_id}: open again, {len(pile)}")
                continue
            row = dict(_register_row(kind, pile, day), id=new_id, filed_on=day)
            rows.append(row)
            said.append(f"{new_id}: filed, {len(pile)}")
        else:
            continue
    for r in rows:
        if r.get("filed_by") == REGISTER_BY:
            bad = op.problems_with(r)
            if bad:
                raise SystemExit(f"the register row {r['id']} breaks the register's rules ({'; '.join(bad)}); "
                                 f"nothing was written to it")
    if register is None and said:
        op.save(rows)
    return said


def show_piles(found: dict) -> None:
    labels = {"gone": f"no answer or a 404 for {PILE_CHECKS}+ checks",
              "refused": f"refused the check for {PILE_CHECKS}+ checks (a site turning the check away, not a dead site)",
              "names": "the page never names the company (a suspicion, nothing was changed)",
              "hidden": "hidden by this check, spam or for sale: the company shows no website"}
    for kind, label in labels.items():
        rows = found.get(kind) or []
        print(f"{len(rows)} published website(s): {label}")
        for r in rows:
            extra = f"; answers at {r['answers_at']}" if r.get("answers_at") else ""
            extra += f"; title {r['title'][:60]!r}" if r.get("title") else ""
            print(f"  {r['id']:38} {r['url']:46} {r['why']}, since {r.get('since')} "
                  f"({r.get('checks')} check(s)){extra}")


RULINGS = DATA / "link_rulings.json"


def rulings() -> dict:
    """The owner's rulings on flagged links, keyed by the url ({} if none)."""
    try:
        d = json.loads(RULINGS.read_text())
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def cleared(r: dict, rul: dict) -> bool:
    """Whether the owner has ruled this spam flag wrong, for the page as it is.

    A VENDOR THAT SERVES GAMING MERCHANTS SAYS GAMBLING WORDS FOR A REAL
    REASON. nuvei.com is Nuvei's own site - a payment processor whose pages
    name casinos and sportsbooks among its merchants - and the spam rule hid
    it, so Nuvei published with no website (2026-12-23); the owner confirmed
    it is theirs. A clearance names the page it was given on: the same title
    and the same final host, exactly. A hijacked domain changes what it
    serves, and the flag comes back the day it does. Only the owner clears,
    only a spam flag (never for_sale), and never a title that names an
    unmistakable gambling word (STRONG)."""
    x = rul.get(r.get("url")) if isinstance(rul, dict) else None
    if not isinstance(x, dict) or r.get("kind") != "spam" or x.get("clears") != "spam":
        return False
    if x.get("by") != "owner" or STRONG.search(r.get("title") or ""):
        return False
    def host(u):
        return (up.urlsplit(u or "").hostname or "").lower()
    return bool(x.get("title")) and r.get("title") == x.get("title") \
        and bool(host(x.get("final"))) and host(r.get("final")) == host(x.get("final"))


def hidden(health: dict | None, rul: dict | None = None) -> set:
    """The urls build_board must not publish: flagged spam or for_sale, by
    the link itself or by the same address over plain http - unless the owner
    cleared that very spam flag (cleared())."""
    rul = rulings() if rul is None else rul
    bad = set()
    for rows in ((health or {}).get("links") or {}).values():
        for r in rows:
            # an https link that does not answer, on a domain that over plain
            # http is for sale, is not theirs either (platinumtr.com, 10-08)
            if (r.get("kind") in HIDE and not cleared(r, rul)) \
                    or (r.get("plain_http") or {}).get("kind") in HIDE:
                bad.add(r.get("url"))
    return bad


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--id", default="")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--piles", action="store_true",
                    help="print who has not answered, who refuses, whose page never names "
                         "them and whose website this check hides, from link_health.json as "
                         "it stands; fetches nothing. With "
                         "--write, also brings the open-problems rows up to that file")
    ap.add_argument("--recount", nargs="+", metavar="OLDER.json",
                    help="rebuild since/checks on link_health.json from earlier weekly files, "
                         "oldest first (git show <commit>:data/link_health.json); fetches "
                         "nothing, and saves only with --write")
    a = ap.parse_args(argv)
    companies = json.loads((DATA / "companies.json").read_text())
    if a.recount:
        try:
            now = json.loads(OUT.read_text())
            older = [json.loads(pathlib.Path(p).read_text()) for p in a.recount]
        except (OSError, ValueError) as exc:
            print(f"--recount: {exc}", file=sys.stderr)
            return 1
        for h in older + [now]:
            for rows in (h.get("links") or {}).values():
                for r in rows:
                    r.pop("since", None), r.pop("checks", None)
        prev = None
        for h in sorted(older, key=lambda h: h.get("checked_on") or "") + [now]:
            carry(prev, h.get("links") or {}, h.get("checked_on") or "", h.get("names"))
            prev = h
        show_piles(piles(now, companies))
        if a.write:
            OUT.write_text(json.dumps(now, indent=1, sort_keys=True) + "\n")
            print(f"wrote {OUT.relative_to(ROOT)}")
        return 0
    if a.piles:
        try:
            now = json.loads(OUT.read_text())
        except (OSError, ValueError) as exc:
            print(f"--piles: {exc}", file=sys.stderr)
            return 1
        found = piles(now, companies)
        show_piles(found)
        if a.write:
            for line in keep_register(found, now.get("checked_on") or dt.date.today().isoformat(),
                                      history=counted(now)):
                print(f"  open problems: {line}")
        return 0
    if a.id:
        companies = [c for c in companies if c["id"] in set(a.id.split(","))]
    names: dict = {}
    res = check(companies, workers=a.workers, names=names)
    flagged = {cid: [r for r in rows if r["kind"] != "ok"] for cid, rows in res.items()}
    flagged = {k: v for k, v in flagged.items() if v}
    counts: dict = {}
    for rows in res.values():
        for r in rows:
            counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    print(f"{sum(len(v) for v in res.values())} links checked: " +
          ", ".join(f"{n} {k}" for k, n in sorted(counts.items())))
    whys: dict = {}
    for rows in res.values():
        for r in rows:
            if r.get("why"):
                whys[r["why"]] = whys.get(r["why"], 0) + 1
    # (a refusal is not silence: said apart from the links that gave no answer)
    said_no = {w: n for w, n in whys.items() if w in REFUSALS and w != "connection dropped"}
    quiet = {w: n for w, n in whys.items() if w not in said_no}
    if said_no:
        print("  refused: " + ", ".join(f"{n} {w}" for w, n in sorted(said_no.items(), key=lambda x: -x[1])))
    if quiet:
        print("  no answer: " + ", ".join(f"{n} {w}" for w, n in sorted(quiet.items(), key=lambda x: -x[1])))
    rul = rulings()
    for kind in ("spam", "for_sale"):
        for cid, rows in sorted(flagged.items()):
            for r in rows:
                if r["kind"] == kind or (r.get("plain_http") or {}).get("kind") == kind:
                    t = r["title"] or (r.get("plain_http") or {}).get("title") or ""
                    ok = " (cleared by the owner, published)" if cleared(r, rul) else ""
                    print(f"  {kind.upper():9} {cid}: {r['field']} {r['url']} -> {t[:70]!r}{ok}")
    print(f"  {len(names)} website(s) whose title and heading never name the company "
          f"(a suspicion for a person; nothing is changed)")
    if a.write and not a.id:
        today = dt.date.today().isoformat()
        try:
            prev = json.loads(OUT.read_text())
        except (OSError, ValueError):
            prev = None
        carry(prev, flagged, today, names)
        health = {
            "note": "What every link the board publishes led to when last checked "
                    "(scripts/link_check.py). build_board does not publish a link "
                    "flagged spam or for_sale. Only links that are not ok are listed. "
                    "'why' says why a link gave no answer; 'plain_http' is where the "
                    "same address went over http and 'sibling' where its www / no-www "
                    "twin went, as evidence only. 'since' and 'checks' say how long a "
                    "link has given this kind of answer. 'names' lists websites whose "
                    "title and heading never name the company: a suspicion for a "
                    "person, never a finding.",
            "checked_on": today,
            "counts": counts, "links": flagged, "names": names}
        OUT.write_text(json.dumps(health, indent=1, sort_keys=True) + "\n")
        print(f"wrote {OUT.relative_to(ROOT)}")
        # all 2,470 records, not the --id few: a pile is about the whole file
        for line in keep_register(piles(health, companies), today, history=counted(prev)):
            print(f"  open problems: {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
