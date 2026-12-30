"""The refusals the crawler has on record, read in ONE place.

A REFUSAL IS HONOURED BY EVERY JOB, EVERY WORKFLOW AND EVERY MACHINE
(2026-12-25, the owner: "comply with cloudflare"; Cloudflare's BotBase review
asked that a refused target is never retried from another machine or
network). Two kinds of record, both read here:

  - THE LEDGER, data/refusals/<workflow>.json, one file per workflow
    (scripts/refusals_ledger.py --merge folds each job's file of refusals
    into it before the workflow commits): {"hosts": {refusal key: {"why",
    "at"}}}. ats seeds its refused hosts from it (ledger_refusals): on GitHub
    every entry younger than ats.REFUSED_FOR (20 hours), so a refusal one job
    met is honoured by every other job and workflow for 20 hours; OFF GITHUB
    every entry the ledger keeps (refusals_ledger.KEEP_DAYS, 14 days), read
    from origin/main as well as from the working tree - the newer entry for
    a host wins - so a checkout that is behind still knows what main knows.
    The read asks git nothing over the network: a person running a script
    by hand should `git fetch` first, and origin/main is then current.

  - THE BOARD'S LAST RECORDS, read off GitHub only (board_refusals): a
    company whose board's read the last GitHub run recorded as refused
    (board.json organizations[].unreadable, a hiring note in companies.json),
    a host the weekly link check (link_health.json) or the conference scrub's
    tries (conference_scrub_tries.json, whatever its rest) recorded refusing
    GitHub's runner, a company page read the profile reader recorded refused
    (site_pages_index.json), a host that refused a logo read (logo_log.json:
    the site, or an icon's host such as a CDN's), a supplier site that
    answered 401 or 403 (supplier_identity.json), a company in the desk's
    Blocked boards queue whose probe was refused (discovery_log.json),
    and a third-party source blocked_sources.py logged as blocked. On the
    owner's Mac - refresh.py, build_board.py, the finders, the readers, the
    desk, any script a person runs by hand - each of these hosts is asked
    nothing, whatever its age: a person's hand-run is not a way round a
    refusal.

A HOST IS TAKEN FROM A WHOLE ADDRESS ONLY (2026-12-25, "comply with
cloudflare"). The records cut their notes short - a hiring note at 40
characters, a board's at 60 - and a host cut mid-name is somebody else's
name, or nobody's ("https://careers.frontlineed" was read as a host).
So a host comes from a field that holds an address (a board's board_url, a
row's url) or a host key whole (a logo row's "refused", written by
fetch_logos from the address that answered), or from an address in a note
whose host ends inside the note
(a '/', a '?', a ':', a space after it) or runs to the end of a note shorter
than its cap; never from a hiring note's text. And only a refusal is a
refusal: the Blocked boards queue's rows that say the site could not be
fetched or that discovery gave up (a timeout, a dead name, a TLS failure)
refuse nothing.

READ STRICTLY FOR ats (strict=True): a record file that is there but will
not read raises Unreadable, and ats then sends nothing (it fails closed: a
request it cannot check against the records might be the retry Cloudflare
asked us never to make). A file that is not there holds nothing.

admin.desk_refusal reads the same functions, so the desk and the crawler's
own code hold one list. Nothing here asks the network. Hosts are keyed as the
run keys them (ats.refusal_key: lower case, no port, no trailing dot, no
leading 'www.').
"""

from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
LEDGER_DIR = DATA / "refusals"

# discovery's own words for a probe the site turned away (admin.BLOCKED_MARKERS,
# the desk's Blocked boards queue; selftest holds the two the same)
BLOCKED_MARKERS = ("blocked at", "could not fetch", "gave up after")
_REFUSED_SAID = re.compile(r"refused earlier this run|refused our crawler|the site refused", re.I)
# a link check row is a refusal where it answered one of these, or was filed
# "refused" (a challenge, robots.txt itself refusing, a host the run held
# refused); a scrub try where a host it names is in the statuses that turn a
# host away, whatever its rest (recorded_refusals)
LINK_REFUSED_STATUSES = (202, 401, 403, 429)
SCRUB_TURNED = ("robots", "http_401", "http_403", "http_429", "challenge")
# A BLOCKED BOARDS ROW IS A REFUSAL WHERE ITS NOTE SAYS ONE (2026-12-25): a
# 401, 403 or 429, SiteGround's 202 at the door, a challenge, robots.txt
# itself answering a 403 or a 429 - not "could not fetch the site
# (ConnectionError)" or "gave up after 45s", which say the site did not
# answer, and not robots.txt asking crawlers not to read a path, which is
# about the path (ats never notes a Disallow: each request asks robots.txt
# for itself). A row about a board discovery found ("<type>:<ref> found but
# unreadable (...)") names the board's host, not the company's site: that
# is board.json's to record.
_BLOCKED_REFUSAL = re.compile(r"\bHTTP (?:401|403|429)\b|\bblocked at\b[^()]*\(HTTP 202\)"
                              r"|\bchalleng(?:e|ed|es)\b|cf-mitigated|captcha|"
                              r"robots\.txt (?:on \S+ )?answered (?:HTTP )?(?:403|429)\b|"
                              r"refused earlier this run|refused our crawler|the site refused", re.I)
_BOARD_FOUND = re.compile(r"\bfound but unreadable\b")
# the place discovery names in "blocked at <place> (" and "could not fetch <place> (":
# an address of its own, where it is one
_BLOCKED_PLACE = re.compile(r"\b(?:blocked at|could not fetch) (https?://\S+) \(")
# a logo read the site refused (fetch_logos.refused_logged's words for one),
# and the answers fetch_logos.fetch_one records a host refusing for (its
# "refused": a 401, 403 or 429, a challenge - never a Disallow, which is
# about a path)
_LOGO_REFUSED = re.compile(r"^(?:blocked to non-browser clients\b|bot wall\b)|"
                           r"\bHTTP (?:401|403|429)\b|\bchalleng(?:e|ed|es)\b|cf-mitigated", re.I)
# a supplier site's refusal as supplier_identity.py writes it: the error's
# name, then its words (cut at 120)
_SUPPLIER_REFUSED = re.compile(r"^AtsError: HTTP (?:401|403)\b")
# THE CAPS THE RECORDS CUT A NOTE AT: a host that runs to the end of a note
# this long may be cut (whole_hosts)
BOARD_NOTE_CAP = 60              # board.json organizations[].unreadable (build_board)
PAGE_NOTE_CAP = 120              # site_pages_index.json news[]/about[] (fetch_profiles)
HOME_NOTE_CAP = 130              # site_pages_index.json unread: "homepage: " and 120
PROBE_NOTE_CAP = 200             # site_pages_index.json news_probe_note
SUPPLIER_NOTE_CAP = 120          # supplier_identity.json rows[].why (its name, then 120)
_ADDRESS = re.compile(r"https?://([^\s/?#:'\"()<>,;\\]+)", re.I)


class Unreadable(ValueError):
    """A record file that is there and will not read (strict reading)."""


def _ats():
    here = str(pathlib.Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import ats
    return ats


def key(url_or_host) -> str:
    """ats.refusal_key: the one name a host is refused under."""
    return _ats().refusal_key(url_or_host)


def _read(data_dir, name: str, default, *, strict: bool = False):
    """data/<name> as JSON, or `default` where it is missing, unreadable or
    not the shape `default` is (admin.read's rule). `data_dir` may be a
    reader itself, read(name, default): the desk hands its own (admin.read).
    `strict`: a file that is there but will not read, or is not that shape,
    raises Unreadable (what ats seeds from: it fails closed); one that is not
    there is still `default`."""
    if callable(data_dir):
        got = data_dir(name, default)
        return got if isinstance(got, type(default)) else default
    p = pathlib.Path(data_dir) / name
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as exc:          # (a UnicodeDecodeError is a ValueError)
        if strict:
            raise Unreadable(f"{name} is there and will not read ({type(exc).__name__})") from exc
        return default
    try:
        got = json.loads(text)
    except ValueError as exc:
        if strict:
            raise Unreadable(f"{name} is not JSON ({type(exc).__name__})") from exc
        return default
    if not isinstance(got, type(default)):
        if strict:
            raise Unreadable(f"{name} is not the {type(default).__name__} it should be")
        return default
    return got


def whole_hosts(note, cap: int | None = None) -> list[str]:
    """The hosts (keyed) of the addresses in `note` whose host is WHOLE: it
    ends inside the note (a '/', '?', '#', ':', a space, a bracket after it),
    or runs to the end of a note shorter than `cap`, the length the record
    cuts its notes at (so nothing of it was cut). With no `cap`, a host at
    the note's very end is never taken. The module's paragraph on whole
    addresses says why."""
    s = str(note or "")
    out: list[str] = []
    for m in _ADDRESS.finditer(s):
        if m.end(1) >= len(s) and (cap is None or len(s) >= cap):
            continue
        k = key("https://" + m.group(1))
        if k and "." in k and k not in out:
            out.append(k)
    return out


def _when(at) -> dt.datetime | None:
    """An entry's "at" as an aware UTC time, or None for none or a bad one."""
    try:
        t = dt.datetime.fromisoformat(str(at or ""))
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


# ---- the ledger ---------------------------------------------------------------

def _git(top, *args: str) -> subprocess.CompletedProcess:
    """git in `top`, asking nothing over the network and nobody at a prompt."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    return subprocess.run(["git", "-C", str(top), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=20, env=env)


def main_ledger(folder) -> list[tuple[str, str]] | None:
    """[(workflow, the file's text)] for every ledger file origin/main holds
    in `folder`'s place, or None where there is no origin/main to read: the
    folder is not in a git checkout, git is not here, or the checkout has no
    origin/main ref. `git show origin/main:data/refusals/<f>` - nothing is
    fetched (a person running a script by hand should `git fetch` first).
    A ref that is there and cannot be read raises Unreadable."""
    folder = pathlib.Path(folder)
    here = folder
    while not here.exists():
        if here.parent == here:
            return None
        here = here.parent
    try:
        r = _git(here, "rev-parse", "--show-toplevel")
    except (OSError, subprocess.SubprocessError):
        return None                                 # (no git on this machine)
    if r.returncode != 0 or not r.stdout.strip():
        return None
    top = pathlib.Path(r.stdout.strip()).resolve()
    try:
        rel = folder.resolve().relative_to(top).as_posix()
    except ValueError:
        return None
    ref = "refs/remotes/origin/main"
    try:
        if _git(top, "rev-parse", "--verify", "--quiet", ref + "^{commit}").returncode != 0:
            return None
        r = _git(top, "ls-tree", "--name-only", ref, "--", rel + "/")
        if r.returncode != 0:
            raise Unreadable(f"origin/main's {rel}/ could not be listed ({r.stderr.strip()[:80]})")
        out = []
        for path in r.stdout.splitlines():
            if not path.endswith(".json"):
                continue
            got = _git(top, "show", f"{ref}:{path}")
            if got.returncode != 0:
                raise Unreadable(f"origin/main's {path} could not be read ({got.stderr.strip()[:80]})")
            out.append((pathlib.PurePosixPath(path).stem, got.stdout))
    except (OSError, subprocess.SubprocessError) as exc:
        raise Unreadable(f"origin/main's ledger could not be read ({type(exc).__name__})") from exc
    return out


def ledger_refusals(ledger_dir=None, *, within: dt.timedelta | None = None, now=None,
                    main: bool = False, strict: bool = False) -> dict:
    """{host key: {"why", "at", "workflow"}} for every ledger entry noted
    within `within` of `now` (every entry with a time, when `within` is None),
    the newest where two workflows noted one host. An entry with no time is
    passed over (refusals_ledger.py --check refuses it before it is
    committed). `main`: origin/main's copy of the ledger is read beside the
    working tree's, entry by entry, the newer kept (main_ledger; off GitHub,
    where a checkout may be behind). `strict`: a file that is there and will
    not read raises Unreadable, never passed over (ats: fail closed)."""
    folder = pathlib.Path(ledger_dir) if ledger_dir is not None else LEDGER_DIR
    now = now or dt.datetime.now(dt.timezone.utc)
    out: dict = {}
    try:
        files = sorted(folder.glob("*.json"))
    except OSError as exc:
        if strict:
            raise Unreadable(f"the ledger ({folder.name}/) could not be listed ({type(exc).__name__})") from exc
        return out
    sources = [(f.stem, _read(f.parent, f.name, {}, strict=strict)) for f in files]
    for stem, text in (main_ledger(folder) or []) if main else []:
        try:
            got = json.loads(text or "{}")
        except ValueError as exc:
            if strict:
                raise Unreadable(f"origin/main's {stem}.json is not JSON") from exc
            continue
        if not isinstance(got, dict):
            if strict:
                raise Unreadable(f"origin/main's {stem}.json is not an object")
            continue
        sources.append((stem, got))
    for stem, got in sources:
        hosts = got.get("hosts") if isinstance(got.get("hosts"), dict) else {}
        for k, e in hosts.items():
            k = key(k)
            at = _when((e or {}).get("at")) if isinstance(e, dict) else None
            if not k or at is None or (within is not None and now - at > within):
                continue
            have = out.get(k)
            if have is None or at > _when(have["at"]):
                out[k] = {"why": str(e.get("why") or "refused")[:200], "at": at.isoformat(timespec="seconds"),
                          "workflow": stem}
    return out


# ---- the board's last records ----------------------------------------------------

def says_refused(said) -> bool:
    """Is a note the last run left (an `unreadable` reason, a hiring note) the site
    refusing the crawler? render_fetch.refusal's rule, read off its words."""
    s = " ".join(str(said or "").split())
    if not s:
        return False
    here = str(pathlib.Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import render_fetch
    return bool(render_fetch.refusal(_ats().AtsError(s)) or _REFUSED_SAID.search(s))


def last_run_refusals(companies: list, board: dict) -> tuple[dict, dict]:
    """({company id: why}, {host key: why}) as the last GitHub run left them: a
    company whose board's read was refused, and the host it was refused at (its
    board's address, and the address its note names)."""
    orgs = {o.get("id"): o for o in (board or {}).get("organizations") or [] if isinstance(o, dict)}
    by_co: dict = {}
    by_host: dict = {}
    for c in companies or []:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        o = orgs.get(c["id"]) or {}
        h = c.get("hiring") if isinstance(c.get("hiring"), dict) else {}
        notes = [o.get("unreadable")]
        if (h.get("status") or "Unknown") == "Unknown":
            notes.append(h.get("note"))
        said = next((str(n) for n in notes if n and says_refused(n)), "")
        if not said:
            continue
        by_co[c["id"]] = said
        # (the host refused: the board's own address, and a WHOLE address the
        # board's note names - the hiring note's 40 characters name none: the
        # module's paragraph on whole addresses)
        hosts = [key(o["board_url"])] if isinstance(o.get("board_url"), str) and o.get("board_url") else []
        if said == o.get("unreadable"):
            hosts += whole_hosts(said, BOARD_NOTE_CAP)
        for k in hosts:
            if k:
                by_host.setdefault(k, said)
    return by_co, by_host


def recorded_refusals(today: str | None = None, data_dir=None, *, strict: bool = False) -> dict:
    """{host key: why} for every host the last link check or the conference
    scrub's tries recorded refusing GitHub's runner. `data_dir`: data/, or a
    reader (_read). A scrub try's refusal holds WHATEVER ITS REST: the rest is
    how long the scrub leaves the conference, not how long the host's
    refusal lasts (2026-12-25, "comply with cloudflare"). `today` is kept
    for the callers that hand it."""
    data_dir = DATA if data_dir is None else data_dir
    out: dict = {}
    health = _read(data_dir, "link_health.json", {}, strict=strict)
    links = health.get("links") if isinstance(health.get("links"), dict) else {}
    for rows in links.values():
        for r in rows if isinstance(rows, list) else ():
            if not isinstance(r, dict) or r.get("kind") != "unread":
                continue
            status = r.get("status")
            if not (status in LINK_REFUSED_STATUSES or (status is None and r.get("why") == "refused")):
                continue
            said = (f"the link check of {health.get('checked_on') or 'last week'} was answered "
                    + (f"HTTP {status}" if status is not None else "with a refusal"))
            for u in (r.get("final"), r.get("url")):
                k = key(u) if isinstance(u, str) and u else ""
                if k:
                    out.setdefault(k, said)
    tries = _read(data_dir, "conference_scrub_tries.json", {}, strict=strict)
    for part in ("cards", "dates", "facts", "floors"):
        sec = tries.get(part) if isinstance(tries.get(part), dict) else {}
        for name, t in sec.items():
            if not isinstance(t, dict):
                continue
            for h in t.get("refused") or []:
                if not isinstance(h, dict) or h.get("status") not in SCRUB_TURNED:
                    continue
                k = key(h.get("host") or "")
                if k:
                    out.setdefault(k, f"the conference scrub of {t.get('tried') or 'its last run'} was "
                                      f"answered {h.get('status')} for {str(name)[:60]}")
    return out


def blocked_queue_hosts(companies: list, data_dir=None, *, strict: bool = False) -> dict:
    """{host key: why} for every company in the desk's Blocked boards queue
    whose probe was REFUSED (discovery_log.json: retry_soon, or a note in
    discovery's words for it, AND a note that says a refusal - _BLOCKED_REFUSAL;
    a site that did not answer refuses nothing). The host is the place the
    note names where that is a whole address ("blocked at https://careers.x.com
    (HTTP 403)"), else the company's website. Such a site is asked again only
    on discovery's own schedule, on GitHub."""
    data_dir = DATA if data_dir is None else data_dir
    log = _read(data_dir, "discovery_log.json", {}, strict=strict)
    out: dict = {}
    sites = {c["id"]: c.get("website") for c in companies or [] if isinstance(c, dict) and c.get("id")}
    for cid, e in log.items():
        if not isinstance(e, dict):
            continue
        note = str(e.get("note") or "")
        if not (e.get("retry_soon") or any(m in note for m in BLOCKED_MARKERS)):
            continue
        if not _BLOCKED_REFUSAL.search(note) or _BOARD_FOUND.search(note):
            continue
        # (the place is cut at 60 characters - discover_ats's place(): a host
        # that runs to the cut is not whole, and the website stands for it)
        place = _BLOCKED_PLACE.search(note)
        k = (whole_hosts(place.group(1), 60)[:1] or [""])[0] if place else ""
        k = k or key(sites.get(cid) or "")
        if k:
            out.setdefault(k, f"discovery was turned away from it on {e.get('on') or 'its last probe'}"
                              + (f" ({note[:80]})" if note else ""))
    return out


def blocked_source_hosts(data_dir=None, *, strict: bool = False) -> dict:
    """{host key: why} for every third-party source blocked_sources.py logged
    as blocked (data/blocked_sources.json, status "blocked")."""
    data_dir = DATA if data_dir is None else data_dir
    out: dict = {}
    for r in _read(data_dir, "blocked_sources.json", [], strict=strict):
        if not isinstance(r, dict) or r.get("status") != "blocked":
            continue
        k = key(r.get("id") or "")
        if k:
            out.setdefault(k, f"a source logged blocked on {r.get('last_checked') or r.get('first_seen') or '?'}"
                              f" ({str(r.get('answer') or 'refused')[:80]})")
    return out


def site_page_refusals(companies: list, data_dir=None, *, strict: bool = False) -> dict:
    """{host key: why} for every company page read the profile reader
    (fetch_profiles.py) recorded refused, in data/site_pages_index.json: the
    record's `unread` and `homepage_unread` (its homepage), its
    `news_probe_note` (its newsroom probe), and each news[] and about[] page
    whose `failed` or `unread` says a refusal (says_refused). The host is the
    one the note's whole address names - the page that ANSWERED, a redirect's
    last hop - else the page's own address, else the company's website."""
    data_dir = DATA if data_dir is None else data_dir
    index = _read(data_dir, "site_pages_index.json", {}, strict=strict)
    sites = {c["id"]: c.get("website") for c in companies or [] if isinstance(c, dict) and c.get("id")}
    out: dict = {}

    def take(note, cap, *fallbacks):
        if not isinstance(note, str) or not note or not says_refused(note):
            return
        hosts = whole_hosts(note, cap) or [k for k in (key(u) for u in fallbacks if isinstance(u, str) and u)
                                           if k][:1]
        for k in hosts:
            out.setdefault(k, f"the profile reader's read was refused ({note[:80]})")
    for cid, rec in index.items():
        if not isinstance(rec, dict):
            continue
        site = rec.get("website") or sites.get(cid)
        take(rec.get("unread"), HOME_NOTE_CAP, site)
        take(rec.get("homepage_unread"), HOME_NOTE_CAP, site)
        take(rec.get("news_probe_note"), PROBE_NOTE_CAP, site)
        for part in ("news", "about"):
            for page in rec.get(part) or []:
                if isinstance(page, dict):
                    for field in ("failed", "unread"):
                        take(page.get(field), PAGE_NOTE_CAP, page.get("url"), site)
    return out


def logo_refusals(companies: list, data_dir=None, *, strict: bool = False) -> dict:
    """{host key: why} for every host that refused a company's last logo read
    (data/logo_log.json).

    THE HOST THAT REFUSED (2026-12-27, review round 15): a row names the hosts
    that answered its read with a refusal ("refused": {host key: why},
    fetch_logos.fetch_one's record since 2026-12-27) - an icon's host, which
    may be a CDN's rather than the company's site, or the host a redirect
    reached - and each is held, whether or not a logo landed after it; the
    site is not held for a refusal it did not make. A row without that
    record (one written before it) is held as it always was: not ok, and a
    note saying a 401, 403 or 429, a challenge, "blocked to non-browser
    clients", a bot wall - under the site the logo was read from, the row's
    own, else the company's website."""
    data_dir = DATA if data_dir is None else data_dir
    log = _read(data_dir, "logo_log.json", {}, strict=strict)
    sites = {c["id"]: c.get("website") for c in companies or [] if isinstance(c, dict) and c.get("id")}
    out: dict = {}
    for cid, e in log.items():
        if not isinstance(e, dict):
            continue
        said = e.get("refused")
        if isinstance(said, dict) and said:
            for h, why in said.items():
                k = key(h) if isinstance(h, str) else ""
                if k and "." in k:
                    out.setdefault(k, f"the logo read was refused ({' '.join(str(why).split())[:80]})")
            continue
        if e.get("ok") or not _LOGO_REFUSED.search(str(e.get("note") or "")):
            continue
        site = e.get("site") or sites.get(cid)
        k = key(site) if isinstance(site, str) and site else ""
        if k:
            out.setdefault(k, f"the logo read was refused ({str(e.get('note'))[:80]})")
    return out


def supplier_refusals(data_dir=None, *, strict: bool = False) -> dict:
    """{host key: why} for every supplier site supplier_identity.py recorded
    answering a 401 or a 403 (data/supplier_identity.json rows[].why
    "AtsError: HTTP 403 for <address>"). The host is the one the whole
    address names - the hop that answered - else the row's final address,
    else its own."""
    data_dir = DATA if data_dir is None else data_dir
    doc = _read(data_dir, "supplier_identity.json", {}, strict=strict)
    rows = doc.get("rows") if isinstance(doc.get("rows"), dict) else {}
    out: dict = {}
    for r in rows.values():
        why = str((r or {}).get("why") or "") if isinstance(r, dict) else ""
        if not _SUPPLIER_REFUSED.match(why):
            continue
        hosts = whole_hosts(why, len("AtsError: ") + SUPPLIER_NOTE_CAP) or [
            k for k in (key(u) for u in (r.get("final"), r.get("url")) if isinstance(u, str) and u) if k][:1]
        for k in hosts:
            out.setdefault(k, f"the supplier check was refused ({why[:80]})")
    return out


def board_refusals(data_dir=None, *, companies: list | None = None, board: dict | None = None,
                   today: str | None = None, last_run: dict | None = None, strict: bool = False) -> dict:
    """{host key: why} for every host the board's last records say refused the
    crawler (the module's first paragraph): what ats honours off GitHub
    whatever its age, and what admin.desk_refusal refuses an address on.
    `companies` and `board`, when handed, stand for companies.json and
    board.json (the desk's in-hand copies); `last_run`, last_run_refusals'
    {host: why} of them where the caller has it already. `strict`: a record
    that is there and will not read raises Unreadable (_read)."""
    data_dir = DATA if data_dir is None else data_dir
    companies = _read(data_dir, "companies.json", [], strict=strict) if companies is None else companies
    if last_run is None:
        board = _read(data_dir, "board.json", {}, strict=strict) if board is None else board
        last_run = last_run_refusals(companies, board)[1]
    out = dict(last_run)
    for more in (recorded_refusals(today, data_dir, strict=strict),
                 blocked_queue_hosts(companies, data_dir, strict=strict),
                 blocked_source_hosts(data_dir, strict=strict),
                 site_page_refusals(companies, data_dir, strict=strict),
                 logo_refusals(companies, data_dir, strict=strict),
                 supplier_refusals(data_dir, strict=strict)):
        for k, why in more.items():
            out.setdefault(k, why)
    return out
