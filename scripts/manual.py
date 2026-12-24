#!/usr/bin/env python3
"""Manual capture for companies the fetchers cannot read.

Some companies have no job board, or one behind a JS wall or a bot check, and a
few post only to LinkedIn. Those are invisible to build_board.py and always will
be: scraping LinkedIn is excluded by design, and driving an authenticated session
risks the account whose network you are job searching on.

So they get checked by hand. The point of this script is that hand-checking is
only useful if it is remembered. Each check records what was found AND when it
was looked at, so "nothing open" is a real answer with a date on it rather than
a gap indistinguishable from never having looked.

  python scripts/manual.py worklist            # what to check, prioritised
  python scripts/manual.py add <id> "Title" [--location L] [--url U] [--family F]
  python scripts/manual.py none <id>           # checked, nothing open
  python scripts/manual.py show [<id>]
  python scripts/manual.py recheck <posting id> open|closed|cannot-tell|wrong-company \
        [--how H] [--evidence URL] [--quote Q] [--by B]
  python scripts/manual.py recheck --file rulings.json [--by B]
  python scripts/manual.py recheck --live [--company <id>] [--write] [--out report.json]
  (a recheck that writes ends by redrawing the board: `--no-redraw` leaves that to you)

A CAPTURE IS SHOWN ONLY WHILE A RECENT CHECK SAYS IT IS OPEN (owner, 2026-12-23:
"Re-check each one and take down the closed ones"). Each posting carries the day
a person last saw it open (`checked_on`, else the day it was captured); one older
than RECHECK_DAYS is held off the board by build_board.merge_manual until
`recheck` says it is open again, and the worklist lists it.

Findings land in data/manual.json and are merged into the board by
build_board.py, tagged so a manual posting is never mistaken for a fetched one.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import html
import json
import pathlib
import re
import shlex
import subprocess
import sys
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import roles          # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
MANUAL = DATA / "manual.json"

# How long a hand check stays trustworthy. A month is a compromise: shorter and
# the worklist becomes a chore nobody does, longer and "nothing open" stops
# meaning anything.
# TWICE A MONTH, NOT ONCE. A board a person had to capture by hand is one
# no fetcher can enumerate, so nothing refreshes it between visits - a
# month of drift is a month of closed roles still on the site. Moved with
# admin.CAPTURE_FRESH_DAYS, which selftest holds equal to this on purpose.
STALE_DAYS = 14
# HOW LONG A HAND CAPTURE STAYS ON THE BOARD WITHOUT A RE-CHECK (owner, 2026-12-23).
# On 12-23 the board carried 113 captures, 104 of them found 2026-09-02..09-08 and
# never looked at again - "an automated run never deletes them" had become "they
# stay up forever": Labrie's and Nedap's links answered 404, AMCS's redirected to
# its careers index, and 23 of Aladtec's 32 titles had left the page they were read
# off. So a capture whose last check is older than this leaves the board (the
# build holds it: build_board.merge_manual) until somebody re-checks it, and a
# re-check that cannot tell takes down one this old: a three-month-old role nobody
# can confirm is not shown as open. Longer than STALE_DAYS on purpose: the
# worklist asks after two weeks, the board stops showing it after a month.
RECHECK_DAYS = 30
RESULTS = ("open", "closed", "cannot-tell", "wrong-company")
# Cap the worklist. A list of 43 companies gets ignored; a list of 8 gets done.
WORKLIST_CAP = 8


def load() -> dict:
    if MANUAL.exists():
        return json.loads(MANUAL.read_text())
    return {"checks": {}, "postings": []}


def save(d: dict) -> None:
    MANUAL.write_text(json.dumps(d, indent=1) + "\n")


def companies() -> list[dict]:
    return json.loads((DATA / "companies.json").read_text())


def board() -> dict:
    p = DATA / "board.json"
    return json.loads(p.read_text()) if p.exists() else {"organizations": []}


def scope_rulings() -> dict:
    """A person's rulings on whether a posting belongs on the board (scope_decisions.json)."""
    p = DATA / "scope_decisions.json"
    return json.loads(p.read_text()) if p.exists() else {}


def linkedin_url(name: str) -> str:
    """A direct search rather than a guessed company slug, which is often wrong."""
    return ("https://www.linkedin.com/jobs/search/?keywords="
            + urllib.parse.quote(name) + "&f_TPR=r604800")


def days_since(iso: str | None) -> int | None:
    if not iso:
        return None
    try:
        return (dt.date.today() - dt.date.fromisoformat(iso)).days
    except ValueError:
        return None


def last_checked(p: dict) -> str | None:
    """The day a person last saw this capture open: its re-check, else the day it
    was captured (manual.py add and the admin's capture stamp first_seen)."""
    return p.get("checked_on") or p.get("first_seen") or p.get("found_on")


def recheck_age(p: dict, today: dt.date | None = None) -> int | None:
    on = last_checked(p)
    if not on:
        return None
    try:
        return ((today or dt.date.today()) - dt.date.fromisoformat(str(on))).days
    except ValueError:
        return None


def recheck_due(p: dict, today: dt.date | None = None) -> bool:
    """Held off the board: last seen open more than RECHECK_DAYS ago. A capture with
    no date at all is not aged here (every path that writes one stamps first_seen,
    and selftest holds data/manual.json to that); a date that will not read is."""
    on = last_checked(p)
    if not on:
        return False
    age = recheck_age(p, today)
    return age is None or age > RECHECK_DAYS


def held_for_recheck(p: dict, today: dt.date | None = None) -> bool:
    """A capture the build holds for its re-check and a person should look at: due
    (recheck_due), and a listing at all - a title the build drops as no job ("Refer",
    a nav link) never shows whatever its date, and `none` clears it."""
    return recheck_due(p, today) and not roles.not_a_listing(p.get("title") or "", p.get("company"))


def needs_check(org: dict, checks: dict) -> tuple[bool, str]:
    """Only companies the fetchers genuinely cannot read. Everything else is
    already covered weekly and should not waste a manual slot.

    A PAGE SCAN THAT SAW A SALES TITLE IS THE STRONGEST REASON TO CHECK, and
    this used to be the one case it excluded.

    116 companies have a careers page that a scan read a quota-carrying title
    off and could not enumerate. Their status is "Yes" - so `unreadable` was
    false, `no_board` was false, and every one of them was filtered out as
    "already covered weekly". They are not covered: what is on the public card
    is a SYNTHETIC row titled "AE-type role (page scan)" with no location, no
    link and no company behind it. It is a marker meaning "somebody should
    look", and nobody was ever sent.

    So the worklist was 966 companies about which we have no evidence at all,
    with the 116 we have the best evidence about excluded by construction -
    the manual-checking equivalent of reading everything except the pages that
    said something.

    A company whose every role is synthetic is unread, whatever its status
    says.
    """
    unreadable = bool(org.get("unreadable"))
    no_board = org.get("ats") in (None, "unknown")
    roles = (org.get("hiring") or {}).get("roles") or []
    scan_only = bool(roles) and all(r.get("synthetic") for r in roles)
    if not (unreadable or no_board or scan_only):
        return False, ""
    age = days_since((checks.get(org["id"]) or {}).get("checked_on"))
    if age is None:
        return True, ("a scan saw a role here, nobody has read it"
                      if scan_only else "never checked")
    if age >= STALE_DAYS:
        return True, f"last checked {age} days ago"
    return False, f"checked {age} days ago"


def held_captures(d: dict, board: dict, today: dt.date | None = None, *,
                  scope: dict | None = None, giants: dict | None = None) -> list[dict]:
    """The captures the build holds off the board until somebody re-checks them
    (recheck_due) AND would show once somebody sees them open, oldest first: each is
    asked build_board.merge_manual's own questions as if re-checked today, so the
    worklist and the desk's rescrub row never send a person to look at one that stays
    off whatever its date (review, 2026-12-23: all 6 it listed that day were such):
    a company read in full, one not on the board, a title that is no listing, a scope
    ruling against it (SAP Concur's "SMB Premier", ruled B2B 10-27), a listed giant's
    cut, or a role a crawled row already carries (its opening: CourtSmart's three and
    TagMaster's two regional reps are on the board from the crawl). The hold
    until read is not asked: one that would wait is still worth seeing open, and goes
    to the daily review once it is. `board` is board.json (its organizations and
    postings); `scope` and `giants` default to the files on disk."""
    import contextlib
    import io
    import build_board as bb                     # noqa: E402  (imported here: it imports this)
    today = today or dt.date.today()
    if scope is None:
        scope = scope_rulings()
    if giants is None:
        # with the job ids on the giant's rows the board carries (roles.giant_boards)
        giants = roles.giant_boards(companies(), board.get("postings") or [])
    orgs = list(board.get("organizations") or [])
    crawled = [r for r in board.get("postings") or [] if r.get("source") != "manual"]
    # one opening (company::title) for each role the crawl carries; a posting it carries by
    # id is one of them (build_board.posting_id begins with the opening)
    openings = {r.get("opening_id") for r in crawled}
    out = []
    for p in d.get("postings", []):
        if not held_for_recheck(p, today):
            continue
        rows: list = []
        with contextlib.redirect_stdout(io.StringIO()):
            bb.merge_manual(rows, {"postings": [dict(p, checked_on=today.isoformat())]},
                            orgs, scope, giants, today=today)
        if rows and rows[0].get("opening_id") not in openings:
            out.append(p)
    return sorted(out, key=lambda p: (last_checked(p) or "", p.get("company") or "",
                                      p.get("title") or ""))


def cmd_worklist(a) -> int:
    d = load()
    b = board()
    orgs = {o["id"]: o for o in b.get("organizations", [])}
    # FIRST, THE CAPTURES OFF THE BOARD UNTIL A PERSON LOOKS AGAIN (owner, 2026-12-23).
    # They were on the board, a person found them, and the build holds them because
    # nobody has confirmed them in RECHECK_DAYS: the cheapest work on this list.
    held = held_captures(d, b)
    if held:
        print(f"{len(held)} hand capture(s) are off the board until re-checked "
              f"(last seen open more than {RECHECK_DAYS} days ago):\n")
        for p in held[:a.limit]:
            print(f"  {p.get('company')}: {p.get('title')}  (last seen open "
                  f"{last_checked(p) or 'never dated'})")
            print(f"    Open:      {p.get('url') or p.get('captured_from') or 'no address on file'}")
            # quoted for the shell, never JSON-escaped: an id holding an en dash printed as
            # "\u2013" matched no capture when pasted (review, 2026-12-23)
            print(f"    Still open: python3 scripts/manual.py recheck {shlex.quote(p['id'])} open "
                  f"--evidence \"...\"")
            print(f"    Gone:       python3 scripts/manual.py recheck {shlex.quote(p['id'])} closed "
                  f"--evidence \"...\"")
        if len(held) > a.limit:
            print(f"  ... and {len(held) - a.limit} more (python3 scripts/manual.py recheck --live "
                  f"reads them all)")
        print()
    rows = []
    for c in companies():
        o = orgs.get(c["id"], {})
        # THE BOARD ORG'S `ats` IS A STRING AND THE COMPANY'S IS A DICT, and
        # this merge puts the org's on top - so o["ats"] is "html", not
        # {"type": "html", "ref": ...}. Reading `.get("ref")` off it raises.
        # The careers URL therefore comes from the company record by name.
        o = {**c, **o}
        careers = (c.get("ats") or {}).get("ref")
        due, why = needs_check(o, d["checks"])
        if not due:
            continue
        # EVIDENCE FIRST, THEN TIER, AND NAME LAST OF ALL.
        #
        # This used to sort on (tier, never-checked, NAME), which inside tier 1
        # is the alphabet wearing a ranking's clothes. The first three it
        # offered were "'with' Community Calendar", ACI Worldwide and ADP -
        # a payroll giant whose board is enormous and mostly not govtech
        # sales - while the companies where a page scan ALREADY SAW a
        # quota-carrying title sat unreached further down.
        #
        # That distinction is the whole difference between a worklist and a
        # list. 116 of the page-only companies have a scan that read an AE-type
        # title off the careers page and could not enumerate the board: we know
        # there is something there and only a person can get it. Those are
        # worth an evening. A company nobody has any evidence about is worth
        # one when the evidenced ones run out.
        h = o.get("hiring") or {}
        _r = h.get("roles") or []
        seen = 1 if _r and all(x.get("synthetic") for x in _r) else 2
        tier = o.get("tier") or 3
        rows.append((seen, tier, 0 if why == "never checked" else 1,
                     o["name"], o, why, careers))
    rows.sort()
    total = len(rows)
    rows = rows[:a.limit]
    if not rows:
        print("nothing due. every unreadable company has been checked within "
              f"{STALE_DAYS} days.")
        return 0
    print(f"{total} companies cannot be read automatically; here are {len(rows)} "
          f"worth {len(rows) * 2} minutes:\n")
    for seen, tier, _, name, o, why, careers in rows:
        h = o.get("hiring") or {}
        mark = ("  <- a page scan already read a sales title here"
                if seen == 1 else "")
        print(f"  {name}  (tier {tier}, {o.get('sector','?')}, {why}){mark}")
        if seen == 1 and h.get("note"):
            print(f"    Scan saw:  {h['note']}")
        # THE CAREERS PAGE, which is the thing you actually open. It lives in
        # ats.ref for every one of these - `html` means "a page, not an API" -
        # and printing only the marketing site made a person hunt for the
        # careers link before they could start.
        if isinstance(careers, str) and careers.startswith("http"):
            print(f"    Careers:   {careers}")
        print(f"    LinkedIn:  {linkedin_url(name)}")
        if o.get("website"):
            print(f"    Site:      {o['website']}")
        print(f"    Record:    python3 scripts/manual.py add {o['id']} \"Title\" "
              f"--location \"...\" --url \"...\"")
        print(f"    Or empty:  python3 scripts/manual.py none {o['id']}")
        print()
    return 0


def cmd_add(a) -> int:
    d = load()
    comp = {c["id"]: c for c in companies()}.get(a.company_id)
    if comp is None:
        print(f"no company with id {a.company_id!r}", file=sys.stderr)
        return 1
    today = dt.date.today().isoformat()
    fam = a.family or roles.family(a.title)
    pid = f"{a.company_id}::{a.title}"
    d["postings"] = [p for p in d["postings"] if p["id"] != pid]
    d["postings"].append({
        "id": pid, "company": comp["name"], "company_id": a.company_id,
        "title": a.title, "family": fam,
        "quota_carrying": roles.is_quota_carrying(a.title),
        "location": a.location or "", "is_us": roles.is_us(a.location or "", a.title),
        "url": a.url, "sector": comp["sector"], "category": comp["category"],
        "first_seen": today, "source": "manual",
    })
    d["checks"][a.company_id] = {"checked_on": today, "found": True}
    save(d)
    print(f"recorded: {comp['name']} - {a.title} [{roles.LABEL.get(fam, fam)}]")
    print(f"  {sum(1 for p in d['postings'] if p['company_id']==a.company_id)} "
          f"manual posting(s) on file for this company")
    return 0


def cmd_none(a) -> int:
    d = load()
    comp = {c["id"]: c for c in companies()}.get(a.company_id)
    if comp is None:
        print(f"no company with id {a.company_id!r}", file=sys.stderr)
        return 1
    today = dt.date.today().isoformat()
    # Drop stale manual postings for this company: they were open last time and
    # are not now, which is exactly what a check is for.
    before = len(d["postings"])
    d["postings"] = [p for p in d["postings"] if p["company_id"] != a.company_id]
    d["checks"][a.company_id] = {"checked_on": today, "found": False}
    save(d)
    closed = before - len(d["postings"])
    print(f"{comp['name']}: checked {today}, nothing open"
          + (f" ({closed} previous posting(s) closed out)" if closed else ""))
    return 0


def cmd_show(a) -> int:
    d = load()
    ps = [p for p in d["postings"]
          if not a.company_id or p["company_id"] == a.company_id]
    if ps:
        print(f"{len(ps)} manual posting(s):\n")
        for p in sorted(ps, key=lambda x: x["company"]):
            q = " [quota]" if p["quota_carrying"] else ""
            print(f"  {p['company']}: {p['title']}{q}")
            print(f"    {p.get('location') or 'location not stated'} "
                  f"| seen {p['first_seen']} | last seen open {last_checked(p)}"
                  f"{' (held: re-check due)' if recheck_due(p) else ''} | {p.get('url') or 'no url'}")
    else:
        print("no manual postings on file")
    checked = d["checks"]
    if checked:
        fresh = sum(1 for v in checked.values()
                    if (days_since(v.get("checked_on")) or 999) < STALE_DAYS)
        print(f"\n{len(checked)} company check(s) recorded, {fresh} still fresh "
              f"(under {STALE_DAYS} days)")
    return 0


def apply_recheck(d: dict, pid: str, result: str, *, how: str = "", evidence: str = "",
                  quote: str = "", by: str = "owner", today: dt.date | None = None,
                  note: str = "", ad: str = "") -> str:
    """Remember one re-check of one capture, and act on it (owner, 2026-12-23). Returns
    what happened: "kept", "taken down", "recorded" (a cannot-tell on a capture still
    inside RECHECK_DAYS: the check is remembered, the date it was last seen open is
    not moved) or "no such posting".

      open           seen open today: checked_on moves to today and it stays.
      closed         gone from the page it was read off, or its address is dead.
      wrong-company  its page is another company's and does not name this one (a
                     parent's company-wide board: TCP Software's for Aladtec).
      cannot-tell    the page would not answer (blocked, JS-only, a timeout). Taken
                     down when its last open sighting is older than RECHECK_DAYS.

    A capture taken down leaves `postings` for `taken_down`, with the check that took
    it down, so the reason it went stays on file. (Nothing reads `taken_down` back: a
    person who captures the role again has seen it open, and a desk merge leaves these
    records under the id they were taken down from.)"""
    if result not in RESULTS:
        raise ValueError(f"result must be one of {', '.join(RESULTS)}, not {result!r}")
    today = today or dt.date.today()
    on = today.isoformat()
    p = next((x for x in d.get("postings", []) if x.get("id") == pid), None)
    if p is None:
        return "no such posting"
    check = {"on": on, "result": result, "by": by}
    for k, v in (("how", how), ("evidence", evidence), ("ad", ad), ("quote", quote),
                 ("note", note)):
        if v:
            check[k] = v
    if result == "open":
        p["checked_on"] = on
        p["check"] = check
        return "kept"
    if result == "cannot-tell" and not recheck_due(p, today):
        p["check"] = check
        return "recorded"
    d["postings"] = [x for x in d["postings"] if x is not p]
    d.setdefault("taken_down", []).append({
        "id": p["id"], "company_id": p.get("company_id"), "title": p.get("title"),
        "url": p.get("url"), "captured_from": p.get("captured_from"),
        "found_on": p.get("first_seen"), "last_seen_open": last_checked(p), **check})
    return "taken down"


# ---- the live re-check: the crawler's own fetch (its User-Agent, robots.txt asked at
# every hop, its per-host pacing; ats._page), one request per posting address and one
# per page a capture was read off, nothing retried and no refusal got around ----

_CLOSED_WORDS = re.compile(
    r"no longer (available|accepting|open|active)|position has been filled|"
    r"job (is )?(not found|has expired|has been closed)|this (job|position|posting) "
    r"(has )?(closed|expired)|not currently hiring|no (current )?(open )?(positions|openings|vacancies)",
    re.I)


def _norm(s: str) -> str:
    s = html.unescape(s or "").lower()
    s = re.sub(r"[\u2010-\u2015\-]+", "-", s)
    s = re.sub(r"[^a-z0-9+#&/()-]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _brand(name: str) -> str:
    """The name a company's own pages print: "Aladtec (TCP Software)" is filed with its
    parent in brackets, and no title or ad prints that whole (review, 2026-12-23)."""
    return _norm(re.sub(r"\s*\([^)]*\)", " ", name or "")) or _norm(name)


def _host(u: str | None) -> str:
    h = (urllib.parse.urlsplit(u or "").hostname or "").lower()
    parts = (h[4:] if h.startswith("www.") else h).split(".")
    keep = 3 if len(parts) >= 3 and len(parts[-2]) <= 3 and len(parts[-1]) == 2 else 2
    return ".".join(parts[-keep:])


def _read(url: str, seen: dict) -> dict:
    """{status, final, text, why}: one live fetch through the crawler, once per run."""
    if url in seen:
        return seen[url]
    import ats                                       # noqa: E402  (only a live run needs it)
    ats.HTTP_CACHE = None                            # live: a cached 304 hides a redirect
    out = {"status": None, "final": url, "text": "", "why": ""}
    try:
        r = ats._page(url)
        out.update(status=r.status_code, final=str(getattr(r, "url", "") or url),
                   text=ats.plain_html(r.text or ""))
    except ats.AtsError as exc:
        m = re.search(r"HTTP (\d{3})", str(exc))
        out.update(status=int(m.group(1)) if m else None, why=str(exc)[:200])
    except Exception as exc:                         # noqa: BLE001 - a fact about the fetch
        out["why"] = repr(exc)[:200]
    seen[url] = out
    return out


def _lines(text: str) -> set:
    return {_norm(x) for x in text.splitlines() if x.strip()}


def classify(p: dict, comp: dict | None, siblings: list, seen: dict) -> dict:
    """One capture, read live: {result, how, evidence, quote}. A proposal: `--write`
    applies it, and a person can overrule any of it with `recheck <id> <result>`.

    The posting's own address first, where it has one: 404/410 closed; a redirect to
    another page that does not carry the title closed (AMCS's go to /careers/); no
    answer cannot-tell. Then the page it was read off: the title as a line of that
    page is open; absent while the page still lists another of the company's
    captures, or says it has no openings, closed; otherwise cannot-tell (a list a
    script draws). A capture read off ANOTHER company's site (TCP Software's board
    for Aladtec) stays only if its title names this company: the ad is not read
    here, so a person who reads it may overrule with `recheck ... open`."""
    t = _norm(p.get("title"))
    url, src = p.get("url"), p.get("captured_from")
    name = (comp or {}).get("name") or p.get("company") or ""
    site = _host((comp or {}).get("website"))
    foreign = bool(site) and any(_host(u) not in ("", site) for u in (url, src) if u)
    own = url if url and url != src else None
    if own:
        r = _read(own, seen)
        if r["status"] in (404, 410):
            return {"result": "closed", "how": "posting address", "evidence": own,
                    "quote": f"HTTP {r['status']}"}
        if r["status"] is None or r["status"] != 200:
            if not src:
                return {"result": "cannot-tell", "how": "posting address", "evidence": own,
                        "quote": f"could not be read: {r['why'] or r['status']}"}
        else:
            went = urllib.parse.urlsplit(r["final"]).path.rstrip("/")
            asked = urllib.parse.urlsplit(own).path.rstrip("/")
            # A POSTING THAT NOW LANDS ON THE INDEX ABOVE IT, or on the page it was read
            # off, has gone, whatever that index prints: AMCS's captures were titled
            # with their department ("Sales & Marketing"), which its /careers/ filter
            # still prints, so "is the title on the page it landed on" kept 19 of them
            if went != asked and (asked.startswith(went + "/") or t not in _norm(r["text"])
                                  or (src and went == urllib.parse.urlsplit(src).path.rstrip("/"))):
                return {"result": "closed", "how": "posting address", "evidence": own,
                        "quote": f"redirects to {r['final']}"}
            if _CLOSED_WORDS.search(r["text"]) and t not in _lines(r["text"]):
                return {"result": "closed", "how": "posting address", "evidence": own,
                        "quote": _CLOSED_WORDS.search(r["text"]).group(0)}
            if t in _norm(r["text"]):
                if foreign and _brand(name) not in _norm(r["text"]):
                    return {"result": "wrong-company", "how": "posting page", "evidence": own,
                            "quote": f"the ad does not name {name}"}
                return {"result": "open", "how": "posting page", "evidence": own,
                        "quote": p.get("title")}
    if not src:
        return {"result": "cannot-tell", "how": "no page on file", "evidence": url or "",
                "quote": "no address to read"}
    r = _read(src, seen)
    if r["status"] != 200:
        return {"result": "cannot-tell", "how": "careers page", "evidence": src,
                "quote": f"could not be read: {r['why'] or r['status']}"}
    lines = _lines(r["text"])
    if t in lines:
        if foreign and _brand(name) not in t:
            return {"result": "wrong-company", "how": "careers page", "evidence": src,
                    "quote": f"listed on another company's board; the title does not name {name}"}
        return {"result": "open", "how": "careers page", "evidence": src, "quote": p.get("title")}
    others = [x for x in siblings if x is not p and _norm(x.get("title")) in lines]
    if others or _CLOSED_WORDS.search(r["text"]):
        return {"result": "closed", "how": "careers page", "evidence": src,
                "quote": (f"not listed; the page still lists {others[0].get('title')!r}" if others
                          else _CLOSED_WORDS.search(r["text"]).group(0))}
    return {"result": "cannot-tell", "how": "careers page", "evidence": src,
            "quote": "the page answered but lists none of this company's captures "
                     "(a list a script draws?)"}


# A RE-CHECK THAT WRITES ENDS WITH A REDRAW (2026-12-24). A capture taken down here
# leaves data/manual.json and nothing else: the board is a drawn file, and until a crawl
# or a redraw reads manual.json again the site lists the role as open. The owner's
# 2026-12-23 re-check took 98 captures down (61 closed, 27 unreadable past 30 days, 10
# another company's); the next morning all 98 were still on the live board, 11 of them
# counted as quota-carrying roles, waiting on a nightly that had failed on 5 of its last
# 11 runs. So the command that takes a capture down also draws the board without it.
def redraw_board() -> int:
    """`quick_rebuild.py --write` in its own process: no network, no model, about 20
    seconds. Its own process because it imports the crawler, which imports this file."""
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "quick_rebuild.py"),
                           "--write"]).returncode


def cmd_recheck(a, redraw=None) -> int:
    d = load()
    by = a.by or "owner"
    rulings = []
    if a.live:
        comps = {c["id"]: c for c in companies()}
        ps = [p for p in d["postings"] if not a.company or p.get("company_id") == a.company]
        seen: dict = {}
        for p in ps:
            sib = [x for x in d["postings"] if x.get("company_id") == p.get("company_id")]
            v = classify(p, comps.get(p.get("company_id")), sib, seen)
            rulings.append({"id": p["id"], "company_id": p.get("company_id"),
                            "title": p.get("title"), **v})
            print(f"  {v['result']:<13} {p.get('company')}: {p.get('title')}  ({v['quote']})")
        if a.out:
            pathlib.Path(a.out).write_text(json.dumps(rulings, indent=1) + "\n")
        if not a.write:
            print(f"\n{len(rulings)} capture(s) read; nothing written (--write applies these)")
            return 0
    elif a.file:
        rulings = json.loads(pathlib.Path(a.file).read_text())
    elif a.posting_id and a.result:
        rulings = [{"id": a.posting_id, "result": a.result, "how": a.how or "by hand",
                    "evidence": a.evidence or "", "quote": a.quote or ""}]
    else:
        print("recheck needs <posting id> <result>, --file or --live", file=sys.stderr)
        return 2
    did = collections.Counter()
    for r in rulings:
        what = apply_recheck(d, r["id"], r["result"], how=r.get("how") or "",
                             evidence=r.get("evidence") or "", quote=r.get("quote") or "",
                             by=r.get("by") or by, note=r.get("note") or "", ad=r.get("ad") or "")
        did[(r["result"], what)] += 1
        if what == "no such posting":
            print(f"  no capture with id {r['id']!r}", file=sys.stderr)
    save(d)
    for (res, what), n in sorted(did.items()):
        print(f"  {n} {res}: {what}")
    rc = 1 if any(what == "no such posting" for _res, what in did) else 0
    # "recorded" changes nothing the board draws; a sighting moves a date it prints
    if not any(what in ("kept", "taken down") for _res, what in did):
        return rc
    if getattr(a, "no_redraw", False):
        print("  the board is NOT redrawn (--no-redraw): the site lists these captures as it did "
              "until `python3 scripts/quick_rebuild.py --write` or the next crawl")
        return rc
    print("  redrawing the board from the files (quick_rebuild.py --write: no network) ...")
    if (redraw or redraw_board)():
        print("  data/manual.json is written and the board is NOT redrawn: the redraw failed (read "
              "what it printed above). The site lists these captures as it did until "
              "`python3 scripts/quick_rebuild.py --write` succeeds or the next crawl",
              file=sys.stderr)
        return 1
    return rc


def main() -> int:
    p = argparse.ArgumentParser(prog="manual.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("worklist"); w.add_argument("--limit", type=int, default=WORKLIST_CAP)
    ad = sub.add_parser("add")
    ad.add_argument("company_id"); ad.add_argument("title")
    ad.add_argument("--location"); ad.add_argument("--url"); ad.add_argument("--family")
    nn = sub.add_parser("none"); nn.add_argument("company_id")
    sh = sub.add_parser("show"); sh.add_argument("company_id", nargs="?")
    rc = sub.add_parser("recheck")
    rc.add_argument("posting_id", nargs="?"); rc.add_argument("result", nargs="?", choices=RESULTS)
    rc.add_argument("--how"); rc.add_argument("--evidence"); rc.add_argument("--quote")
    rc.add_argument("--by"); rc.add_argument("--file"); rc.add_argument("--live", action="store_true")
    rc.add_argument("--company"); rc.add_argument("--write", action="store_true")
    rc.add_argument("--no-redraw", action="store_true",
                    help="write data/manual.json only; you run quick_rebuild.py --write after")
    rc.add_argument("--out")
    a = p.parse_args()
    return {"worklist": cmd_worklist, "add": cmd_add, "none": cmd_none, "show": cmd_show,
            "recheck": cmd_recheck}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
