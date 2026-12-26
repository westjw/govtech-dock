#!/usr/bin/env python3
"""Refresh the "Hiring AEs?" status for every company in data/companies.json.

Usage:
  python scripts/refresh.py                 # refresh everything
  python scripts/refresh.py --company obvio # refresh one company (by id or name)
  python scripts/refresh.py --dry-run       # fetch + classify, write nothing
  python scripts/refresh.py --ci            # quieter output for GitHub Actions
  python scripts/refresh.py --force         # replace today's snapshot if re-running

What a run does:
  1. For each company, fetch its job board via scripts/ats.py and classify
     titles via scripts/classify.py.
  2. Companies whose board can't be read keep status "Unknown" (with the error
     in the note). Companies with ats.type == "unknown" are skipped and listed
     at the end - ask Claude Code to discover their ATS (see .claude/commands).
  3. Write a dated snapshot to data/hiring_history/YYYY-MM-DD.json, update the
     hiring block in data/companies.json, compute the diff vs the previous
     snapshot into data/latest_diff.json, and update data/meta.json.

The script is fully deterministic - no AI calls. Fuzzy work (new ATS discovery,
odd titles) is Claude Code's job, interactively.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import ats            # noqa: E402
import classify       # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
HISTORY = DATA / "hiring_history"


def load_json(path):
    with open(path) as fh:
        return json.load(fh)


def dump_json(path, obj):
    with open(path, "w") as fh:
        json.dump(obj, fh, indent=2)
        fh.write("\n")


def previous_snapshot(today: str):
    """Snapshot to diff against. If a run already happened today, that run is
    the baseline - otherwise a same-day re-run would report every company as
    unchanged-from-nothing and lose the real movement."""
    if (HISTORY / f"{today}.json").exists():
        return today
    snaps = sorted(p.stem for p in HISTORY.glob("*.json") if p.stem != today)
    return snaps[-1] if snaps else None


# Hosts that run job boards for other people. A board on one of these is not
# somebody else's company site, it is a vendor doing its job.
_ATS_HOSTS = (
    "greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "bamboohr.com",
    "myworkdayjobs.com", "workday.com", "recruitee.com", "breezy.hr", "gusto.com",
    "smartrecruiters.com", "jazzhr.com", "paylocity.com", "icims.com",
    "rippling.com", "applytojob.com", "taleo.net", "successfactors.com",
    "jobscore.com", "comeet.com", "teamtailor.com", "trinethire.com",
    "applicantpro.com", "hirehive.com", "hrmdirect.com", "ttcportals.com",
    "jobvite.com", "dayforcehcm.com", "adp.com", "ycombinator.com",
    "gnahiring.com", "trakstar.com", "recruiterbox.com", "oraclecloud.com", "paycomonline.net",
    "gem.com",
    "hirebridge.com",
    "isolvedhire.com",
    "pinpointhq.com",
    "zohorecruit.com",
    "comeet.co",
    "successfactors.eu", "sapsf.com", "sapsf.eu", "sapsf.cn",
    # (Eightfold's shared host, app.eightfold.ai, serves every tenant's career
    # site by ?domain=, and Eightfold AI is a company on file: 2026-11-27)
    "eightfold.ai",
    # (UKG Pro's boards, once UltiPro, and Newton's: a careers page links or
    # loads them, and the page reader refused only the boards it knew, so a
    # page linking recruiting.ultipro.ca read as having no board: 2026-12-16)
    "ukg.net", "ultipro.com", "ultipro.ca", "newtonsoftware.com",
)


def _someone_elses_site(website: str, ref) -> bool:
    """Is this board on a domain belonging to a different COMPANY?

    Five cards said "Yes - AE-type role" on the strength of a page scan of
    somebody else's careers page. Cartegraph's board is opengov.com, and its
    own description reads "part of OpenGov". ACTIVE's is activenetwork.com.
    Aladtec's is tcpsoftware.com. Every one showed zero postings, because
    build_board already refuses to count a shared board twice - so a visitor
    saw "Yes, hiring an AE" with nothing to click and no way to check.

    A page scan is the weakest evidence there is: it proves some AE-ish words
    appeared somewhere on a page. Those words appearing on the PARENT's page
    say nothing whatever about the subsidiary, and CLAUDE.md is explicit that
    reporting a parent's requisition as theirs is a false Yes.

    An ATS host does not count. greenhouse.io is not a company whose jobs
    might be mistaken for this one's; it is the filing cabinet.
    """
    from urllib.parse import urlparse

    def root(u):
        h = (urlparse(u or "").hostname or "").lower().replace("www.", "")
        parts = h.split(".")
        return ".".join(parts[-2:]) if len(parts) >= 2 else h

    if not isinstance(ref, str) or not ref.startswith("http"):
        return False
    site, board = root(website), root(ref)
    if not site or not board or site == board:
        return False
    return board not in _ATS_HOSTS


# ---------------------------------------------------------------------------
# RENDERING IS RATIONED, AND THE RATION ROTATES.
#
# _try_render was added on 2026-08-28 with no bound at all: every html board
# that failed to read got a browser, every run. 649 boards want one, at
# roughly 7-27s each, which is one to five hours added to a CI job with a
# six-hour ceiling - and always the same boards first, so a fixed cut-off
# would have starved the tail forever. build_board had exactly this pair of
# bugs and they are fixed the same way here.
#
# The ration is a COUNT rather than a wall clock, because refresh runs
# sequentially through the whole company list and a deadline alone would
# silently favour whoever sorts early. The deadline is kept as a backstop for
# a run where pages are unusually slow.
# ---------------------------------------------------------------------------
RENDER_ATTEMPTS = ROOT / "data" / "refresh_render_attempts.json"
_SECONDS_PER_RENDER = 12          # measured: 50s of budget rendered ~7 boards

_RENDER_ALLOW: set[str] = set()   # ids permitted to render this run
_RENDER_DEADLINE: float | None = None
_render_attempts: dict = {}
_render_did = 0
_render_skipped = 0


def _load_render_attempts() -> dict:
    try:
        return json.loads(RENDER_ATTEMPTS.read_text())
    except Exception:
        return {}


def _plan_renders(companies: list, budget: float) -> None:
    """Choose which boards get a browser this run, oldest attempt first."""
    global _RENDER_ALLOW, _RENDER_DEADLINE, _render_attempts
    _render_attempts = _load_render_attempts()
    _RENDER_DEADLINE = time.monotonic() + budget if budget else None
    if not budget:
        _RENDER_ALLOW = set()
        return
    html = [c for c in companies if (c.get("ats") or {}).get("type") == "html"]
    # "" sorts before any date, so a board never tried leads; the id breaks
    # ties so the order is stable rather than dict-insertion luck.
    html.sort(key=lambda c: (_render_attempts.get(c["id"], ""), c["id"]))
    _RENDER_ALLOW = {c["id"] for c in html[:max(1, int(budget // _SECONDS_PER_RENDER))]}


def _save_render_attempts() -> None:
    if not _render_attempts:
        return
    RENDER_ATTEMPTS.parent.mkdir(parents=True, exist_ok=True)
    RENDER_ATTEMPTS.write_text(json.dumps(_render_attempts, indent=0, sort_keys=True))


def _refused(exc) -> bool:
    """True when what the plain read raised is the site refusing this crawler
    (render_fetch.refusal), so the page is never drawn. With no renderer to
    ask, nothing would be drawn anyway."""
    try:
        import render_fetch
    except ImportError:                            # pragma: no cover
        return True
    return bool(render_fetch.refusal(exc))


def _try_render(kind: str, ref, cid: str = "") -> dict | None:
    """Read a JS-shelled careers page with a real browser, or return None.

    build_board.py has done this for a long time and refresh.py did not, so the
    two pipelines disagreed in public: the board listed a Strategic Account
    Executive for Frontline Education while that company's own card said
    Unknown. Eleven AE roles sat on the board under cards that would not admit
    the company was hiring.

    Optional exactly as it is there - imported lazily, skipped when Playwright
    is absent, and never able to turn a working run into a failing one. A page
    that will not render keeps the Unknown it already had, which is the honest
    answer.

    Returns None rather than an Unknown dict so the caller keeps its own,
    better-worded failure note: "page too small - likely JS-rendered" says more
    than "rendered and still nothing".
    """
    global _render_did, _render_skipped
    if kind != "html" or not ref:
        return None
    # Not this board's turn, or the run has spent its ration.
    if cid and cid not in _RENDER_ALLOW:
        _render_skipped += 1
        return None
    if _RENDER_DEADLINE is not None and time.monotonic() > _RENDER_DEADLINE:
        _render_skipped += 1
        return None
    # Stamped on the ATTEMPT, before it is made: a board that reliably crashes
    # the browser must yield its place rather than block the queue forever.
    if cid:
        _render_attempts[cid] = dt.date.today().isoformat()
    _render_did += 1
    try:
        import render_fetch
        if not render_fetch.available():
            return None
        jobs = ats.plain_rows(render_fetch.fetch_rendered(ref))
        status, note, roles = classify.rollup(jobs)
    except Exception:
        return None
    if status == "Unknown":
        return None
    return {"status": status, "note": (note + " [rendered]")[:60], "roles": roles}


def board_hosts(comp: dict) -> list[str]:
    """The addresses a board's reader asks first, where the ref names one:
    an html board's page, a host-shaped ref (a Jibe or ApplicantPro host, an
    Oracle pod before its '|'), a Workday tenant's host. A ref that is only a
    slug names none: the reader's own host is held by ats itself (ats._asked
    and the host gate raise RefusedEarlier before anything is sent)."""
    ref = (comp.get("ats") or {}).get("ref")
    if isinstance(ref, (list, tuple)) and len(ref) >= 2 and all(isinstance(x, str) for x in ref[:2]):
        return [f"https://{ref[0]}.{ref[1]}.myworkdayjobs.com/"]
    if not isinstance(ref, str) or not ref.strip():
        return []
    head = ref.strip().split("|")[0]
    if head.startswith(("http://", "https://")):
        return [head]
    return [f"https://{head}/"] if re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", head) else []


def refused_board(comp: dict) -> str:
    """Why this board is unread tonight because its host refused us earlier
    this run (ats.refused_host), or "": "refused earlier this run: <host>
    (<why>)", the words ats raises RefusedEarlier in."""
    for url in board_hosts(comp):
        why = ats.refused_host(url)
        if why:
            return f"refused earlier this run: {ats.refusal_key(url)} ({why})"
    return ""


def check_company(comp: dict) -> dict:
    """Return {"status", "note", "roles"} for one company."""
    kind = comp["ats"]["type"]
    ref = comp["ats"].get("ref")
    if kind == "unknown":
        return {"status": "Unknown", "note": "no ATS on file", "roles": [], "skipped": True}
    # A BOARD ON A HOST REFUSED THIS RUN IS NOT ASKED (2026-12-25, the
    # owner's "comply with cloudflare"): any step's 401, 403, challenge or
    # lasting 429 tonight leaves that host alone, and the board is unread -
    # Unknown with the refusal in its note, never a company with no jobs.
    earlier = refused_board(comp)
    if earlier:
        return {"status": "Unknown", "note": earlier[:40], "roles": []}
    try:
        try:
            jobs = ats.fetch(comp["ats"])
        except ats.RateLimited as exc:
            # "not so fast" is not an answer about the board (2026-11-16:
            # Workday turned 39 boards away in one crawl). Asked once more; the
            # gate holds this until the server's backoff has passed. NOT when
            # the server asked for longer than the gate holds a host
            # (exc.too_long) or the 429 is already a refusal (2026-12-25,
            # "comply with cloudflare"): asked again, it would be asked early.
            if exc.too_long or exc.refusal or refused_board(comp):
                raise
            jobs = ats.fetch(comp["ats"])
        status, note, roles = classify.rollup(jobs)
    except ats.AtsError as exc:
        # "page too small - likely JS-rendered" is the MOST render-appropriate
        # failure there is, and the first version of this fallback never saw it
        # because this branch returns before the rollup. Caselle said exactly
        # that and stayed Unknown while the board carried an Account Manager
        # for it.
        #
        # A REFUSAL IS NOT RENDERED (2026-12-25, the owner's "comply with
        # cloudflare"). This handed every failed html board to the browser,
        # a 403 bot wall, a Cloudflare challenge and a lasting 429 among them:
        # a site that said no to the crawler was asked again by Chromium.
        # render_fetch.refusal says which errors are the site saying no; such
        # a board stays Unknown with the refusal in its note.
        if _refused(exc):
            return {"status": "Unknown", "note": str(exc)[:40], "roles": []}
        rendered = _try_render(kind, ref, comp["id"])
        if rendered:
            return rendered
        return {"status": "Unknown", "note": str(exc)[:40], "roles": []}
    except Exception as exc:  # noqa: BLE001 - deliberately everything
        # One malformed job among ~1,150 boards - a null title, a payload
        # that came back as a list, a workday ref of the wrong shape - used
        # to kill the entire run, and because every write happens after the
        # loop, 40 minutes of successful fetches died with it. The review
        # reproduced nineteen distinct ways in. A company whose board cannot
        # be understood is Unknown, exactly like one whose board cannot be
        # reached; it is never a reason to lose everyone else's snapshot.
        return {"status": "Unknown",
                "note": f"fetcher crashed: {type(exc).__name__}"[:40],
                "roles": []}
    # A PAGE SCAN THAT READ NOTHING IS A SHELL, AND build_board ALREADY KNOWS
    # WHAT TO DO ABOUT IT. It falls back to a real browser; this did not, so
    # the two pipelines disagreed in public: the board listed a Strategic
    # Account Executive for Frontline Education while the company's own card
    # said Unknown. Eleven AE roles were on the board under cards that would
    # not admit the company was hiring.
    #
    # Optional exactly as it is there - imported lazily, skipped entirely when
    # Playwright is absent, and never allowed to turn a working run into a
    # failing one. A render that raises leaves the Unknown alone, which is the
    # honest answer it already had.
    if status == "Unknown":
        rendered = _try_render(kind, ref, comp["id"])
        if rendered:
            status, note, roles = (rendered["status"], rendered["note"],
                                   rendered["roles"])
    # A page-scan verdict read off someone else's careers page is not evidence
    # about this company - see _someone_elses_site. Downgraded to Unknown with
    # the reason named, rather than to "None found": we still have not looked
    # at THEIR board, and saying we found nothing would be the other false
    # claim.
    if (kind == "html" and status in ("Yes", "Sales (non-AE)")
            and _someone_elses_site(comp.get("website"), ref)):
        return {"status": "Unknown",
                "note": "board is another company's - not read"[:60],
                "roles": []}
    if kind == "html" and status == "Yes":
        note = (note + " [page scan - verify]")[:60]
    return {"status": status, "note": note, "roles": roles}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--company", help="refresh a single company by id or name")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--ci", action="store_true")
    ap.add_argument("--delay", type=float, default=0.5, help="seconds between requests")
    ap.add_argument("--render-budget", type=float, default=1200,
                    help="seconds of browser rendering this run may spend. "
                         "Boards are taken least-recently-rendered first, so "
                         "a modest budget still reaches every board over a few "
                         "runs. 0 disables rendering entirely.")
    ap.add_argument("--force", action="store_true",
                    help="overwrite today's snapshot if a run already happened today")
    args = ap.parse_args()

    today = dt.date.today().isoformat()
    if (HISTORY / f"{today}.json").exists() and not (args.force or args.dry_run):
        print(f"data/hiring_history/{today}.json already exists - a run already "
              f"happened today.\nRe-run with --force to replace it (the diff will "
              f"then be against that run), or --dry-run to look without writing.",
              file=sys.stderr)
        return 1

    # RECORDS THAT WILL NOT READ STOP THE RUN BEFORE IT WRITES (2026-12-26, the
    # owner: "comply with cloudflare"). While the refusal records will not read,
    # ats raises RefusalsUnread for every request (nothing is sent unchecked), so
    # every board would read as refused - Unknown, its roles gone from the day's
    # snapshot. Ask once here, sending nothing (an unregistered name: ats only
    # reads its records), and stop before anything is read or written.
    try:
        ats.refused_host("https://refresh-start.invalid/")
    except ats.RefusalsUnread as exc:
        print(f"the crawler's refusal records will not read, so no board is asked and nothing is "
              f"written: {exc}", file=sys.stderr)
        return 1

    companies = load_json(DATA / "companies.json")
    prev_name = previous_snapshot(today)
    prev = load_json(HISTORY / f"{prev_name}.json")["companies"] if prev_name else {}

    targets = companies
    if args.company:
        needle = args.company.lower()
        targets = [c for c in companies
                   if needle in (c["id"], c["name"].lower())]
        if not targets:
            print(f"no company matching {args.company!r}", file=sys.stderr)
            return 1

    # A company a person ruled out of scope is not fetched: it is not on the
    # board (build_board.ruled_out), and its board may be somebody else's. Nor
    # does it keep its last verdict - that froze Concourse at "Yes" off the
    # wrong company's board, into every snapshot and the daily spreadsheet
    # (review, 2026-10-07). It is written Unknown, naming the ruling.
    _plan_renders([c for c in targets if not c.get("out_of_scope")], args.render_budget)
    if _RENDER_ALLOW:
        oldest = min((_render_attempts.get(i, "") for i in _RENDER_ALLOW), default="")
        print(f"rendering up to {len(_RENDER_ALLOW)} board(s) this run "
              f"(oldest attempt {oldest or 'never'})")

    snapshot, changes, skipped, ruled_out = {}, [], [], []
    for comp in companies:
        if comp not in targets:
            # keep last known state for companies outside a --company run
            snapshot[comp["id"]] = {k: comp["hiring"][k] for k in ("status", "note", "roles")}
            continue
        ruling = comp.get("out_of_scope")
        if ruling:
            result = {"status": "Unknown", "roles": [], "skipped": True,
                      "note": f"ruled out of scope by {ruling.get('by') or 'a person'}"
                              f" on {ruling.get('on') or 'an unrecorded date'}"}
        else:
            result = check_company(comp)
        was_skipped = result.pop("skipped", False)
        # A RULING IS NOT A GAP. "needs ATS discovery" invites somebody to
        # re-wire the board a person ruled out, which is the Concourse mistake
        # (second review, 2026-10-07).
        if ruling:
            ruled_out.append(comp["name"])
        elif was_skipped:
            skipped.append(comp["name"])
        old = prev.get(comp["id"], {}).get("status", comp["hiring"]["status"])
        if result["status"] != old:
            changes.append({"company": comp["name"], "id": comp["id"],
                            "from": old, "to": result["status"], "note": result["note"]})
        if not args.ci:
            mark = "*" if result["status"] != old else " "
            print(f"{mark} {comp['name']:<34} {result['status']:<15} {result['note']}")
        comp["hiring"] = {**result, "checked": today}
        snapshot[comp["id"]] = result
        # ONLY AFTER A REQUEST WAS ACTUALLY MADE. This slept unconditionally,
        # including for the 918 companies with no board on file, which return
        # before any fetch happens. At 0.5s across 2,058 companies that was
        # ~17 minutes a run, roughly 7.6 of them spent pacing companies
        # nobody contacted. Politeness to a server we never called is just
        # a slower build.
        if not was_skipped:
            time.sleep(args.delay)

    counts = {}
    for entry in snapshot.values():
        counts[entry["status"]] = counts.get(entry["status"], 0) + 1

    print(f"\n{len(targets)} checked | " +
          " | ".join(f"{k}: {v}" for k, v in sorted(counts.items())) +
          f" | {len(changes)} changed")
    if skipped:
        print(f"needs ATS discovery ({len(skipped)}): " + ", ".join(sorted(skipped)))
    if ruled_out:
        print(f"ruled out of scope by a person, not fetched ({len(ruled_out)}): "
              + ", ".join(sorted(ruled_out)))
    if _render_did or _render_skipped:
        print(f"rendered {_render_did} board(s); {_render_skipped} waited their "
              f"turn (they are NOT zeros - each gets a browser on a later run, "
              f"oldest first)")
    for ch in changes:
        print(f"  {ch['company']}: {ch['from']} -> {ch['to']}  {ch['note']}")

    if args.dry_run:
        # The queue is deliberately NOT saved here. A dry run reports; if it
        # stamped attempts it would push boards to the back and hide them from
        # the next real run.
        print("\n(dry run - nothing written)")
        return 0

    _save_render_attempts()

    dump_json(HISTORY / f"{today}.json", {"date": today, "companies": snapshot})
    dump_json(DATA / "companies.json", companies)
    dump_json(DATA / "latest_diff.json", {"date": today, "previous": prev_name, "changes": changes})
    dump_json(DATA / "meta.json", {"last_run": today, "previous_run": prev_name,
                                   "counts": counts, "method": "ats-api refresh"})
    print(f"\nwrote data/hiring_history/{today}.json and updated companies/meta/diff")
    return 0


if __name__ == "__main__":
    sys.exit(main())
