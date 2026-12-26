"""The refusals the crawler has on record, read in ONE place.

A REFUSAL IS HONOURED BY EVERY JOB, EVERY WORKFLOW AND EVERY MACHINE
(2026-12-25, the owner: "comply with cloudflare"; Cloudflare's BotBase review
asked that a refused target is never retried from another machine or
network). Two kinds of record, both read here:

  - THE LEDGER, data/refusals/<workflow>.json, one file per workflow
    (scripts/refusals_ledger.py --merge folds each job's file of refusals
    into it before the workflow commits): {"hosts": {refusal key: {"why",
    "at"}}}. ats seeds its refused hosts from every entry younger than
    ats.REFUSED_FOR (20 hours), on GitHub and off it, so a refusal one job
    met is honoured by every other job and workflow for 20 hours
    (ledger_refusals).

  - THE BOARD'S LAST RECORDS, read off GitHub only (board_refusals): a
    company whose board's read the last GitHub run recorded as refused
    (board.json organizations[].unreadable, a hiring note in companies.json),
    a host the weekly link check (link_health.json) or the conference scrub's
    tries (conference_scrub_tries.json, while its rest lasts) recorded
    refusing GitHub's runner, a company in the desk's Blocked boards queue
    (discovery_log.json: discovery was turned away from its site), and a
    third-party source blocked_sources.py logged as blocked. On the owner's
    Mac - refresh.py, build_board.py, the finders, the readers, the desk,
    any script a person runs by hand - each of these hosts is asked nothing,
    whatever its age: a person's hand-run is not a way round a refusal.

admin.desk_refusal reads the same functions, so the desk and the crawler's
own code hold one list. Nothing here asks the network. Hosts are keyed as the
run keys them (ats.refusal_key: lower case, no port, no trailing dot, no
leading 'www.').
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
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
# host away, while its rest has not run out
LINK_REFUSED_STATUSES = (202, 401, 403, 429)
SCRUB_TURNED = ("robots", "http_401", "http_403", "http_429", "challenge")


def _ats():
    here = str(pathlib.Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import ats
    return ats


def key(url_or_host) -> str:
    """ats.refusal_key: the one name a host is refused under."""
    return _ats().refusal_key(url_or_host)


def _read(data_dir, name: str, default):
    """data/<name> as JSON, or `default` where it is missing, unreadable or
    not the shape `default` is (admin.read's rule). `data_dir` may be a
    reader itself, read(name, default): the desk hands its own (admin.read)."""
    if callable(data_dir):
        got = data_dir(name, default)
        return got if isinstance(got, type(default)) else default
    p = pathlib.Path(data_dir) / name
    try:
        got = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return got if isinstance(got, type(default)) else default


def _when(at) -> dt.datetime | None:
    """An entry's "at" as an aware UTC time, or None for none or a bad one."""
    try:
        t = dt.datetime.fromisoformat(str(at or ""))
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


# ---- the ledger ---------------------------------------------------------------

def ledger_refusals(ledger_dir=None, *, within: dt.timedelta | None = None, now=None) -> dict:
    """{host key: {"why", "at", "workflow"}} for every ledger entry noted
    within `within` of `now` (every entry with a time, when `within` is None),
    the newest where two workflows noted one host. An entry with no time, or
    a file that will not read, is passed over (refusals_ledger.py --check
    refuses both before they are committed)."""
    folder = pathlib.Path(ledger_dir) if ledger_dir is not None else LEDGER_DIR
    now = now or dt.datetime.now(dt.timezone.utc)
    out: dict = {}
    try:
        files = sorted(folder.glob("*.json"))
    except OSError:
        return out
    for f in files:
        got = _read(f.parent, f.name, {})
        hosts = got.get("hosts") if isinstance(got.get("hosts"), dict) else {}
        for k, e in hosts.items():
            k = key(k)
            at = _when((e or {}).get("at")) if isinstance(e, dict) else None
            if not k or at is None or (within is not None and now - at > within):
                continue
            have = out.get(k)
            if have is None or at > _when(have["at"]):
                out[k] = {"why": str(e.get("why") or "refused")[:200], "at": at.isoformat(timespec="seconds"),
                          "workflow": f.stem}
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
        named = re.search(r"https?://[^\s'\"()<>]+", said)
        for u in (o.get("board_url"), named.group(0) if named else None):
            k = key(u) if u else ""
            if k:
                by_host.setdefault(k, said)
    return by_co, by_host


def recorded_refusals(today: str | None = None, data_dir=None) -> dict:
    """{host key: why} for every host the last link check or the conference
    scrub's tries recorded refusing GitHub's runner. `data_dir`: data/, or a
    reader (_read)."""
    data_dir = DATA if data_dir is None else data_dir
    today = today or dt.date.today().isoformat()
    out: dict = {}
    health = _read(data_dir, "link_health.json", {})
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
    tries = _read(data_dir, "conference_scrub_tries.json", {})
    for part in ("cards", "dates", "facts", "floors"):
        sec = tries.get(part) if isinstance(tries.get(part), dict) else {}
        for name, t in sec.items():
            if not isinstance(t, dict) or str(t.get("rest_until") or "9999") < today:
                continue
            for h in t.get("refused") or []:
                if not isinstance(h, dict) or h.get("status") not in SCRUB_TURNED:
                    continue
                k = key(h.get("host") or "")
                if k:
                    out.setdefault(k, f"the conference scrub of {t.get('tried') or 'its last run'} was "
                                      f"answered {h.get('status')} for {str(name)[:60]}")
    return out


def blocked_queue_hosts(companies: list, data_dir=None) -> dict:
    """{host key: why} for the website of every company in the desk's Blocked
    boards queue: discovery's last probe of it was turned away
    (discovery_log.json: retry_soon, or a note in discovery's words for it).
    Such a site is asked again only on discovery's own schedule, on GitHub."""
    data_dir = DATA if data_dir is None else data_dir
    log = _read(data_dir, "discovery_log.json", {})
    out: dict = {}
    sites = {c["id"]: c.get("website") for c in companies or [] if isinstance(c, dict) and c.get("id")}
    for cid, e in log.items():
        if not isinstance(e, dict):
            continue
        note = str(e.get("note") or "")
        if not (e.get("retry_soon") or any(m in note for m in BLOCKED_MARKERS)):
            continue
        k = key(sites.get(cid) or "")
        if k:
            out.setdefault(k, f"discovery was turned away from it on {e.get('on') or 'its last probe'}"
                              + (f" ({note[:80]})" if note else ""))
    return out


def blocked_source_hosts(data_dir=None) -> dict:
    """{host key: why} for every third-party source blocked_sources.py logged
    as blocked (data/blocked_sources.json, status "blocked")."""
    data_dir = DATA if data_dir is None else data_dir
    out: dict = {}
    for r in _read(data_dir, "blocked_sources.json", []):
        if not isinstance(r, dict) or r.get("status") != "blocked":
            continue
        k = key(r.get("id") or "")
        if k:
            out.setdefault(k, f"a source logged blocked on {r.get('last_checked') or r.get('first_seen') or '?'}"
                              f" ({str(r.get('answer') or 'refused')[:80]})")
    return out


def board_refusals(data_dir=None, *, companies: list | None = None, board: dict | None = None,
                   today: str | None = None, last_run: dict | None = None) -> dict:
    """{host key: why} for every host the board's last records say refused the
    crawler (the module's first paragraph): what ats honours off GitHub
    whatever its age, and what admin.desk_refusal refuses an address on.
    `companies` and `board`, when handed, stand for companies.json and
    board.json (the desk's in-hand copies); `last_run`, last_run_refusals'
    {host: why} of them where the caller has it already."""
    data_dir = DATA if data_dir is None else data_dir
    companies = _read(data_dir, "companies.json", []) if companies is None else companies
    if last_run is None:
        board = _read(data_dir, "board.json", {}) if board is None else board
        last_run = last_run_refusals(companies, board)[1]
    out = dict(last_run)
    for more in (recorded_refusals(today, data_dir), blocked_queue_hosts(companies, data_dir),
                 blocked_source_hosts(data_dir)):
        for k, why in more.items():
            out.setdefault(k, why)
    return out
