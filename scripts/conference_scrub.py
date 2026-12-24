#!/usr/bin/env python3
"""The weekly conference scrub on GitHub Actions: the one command its workflow runs.

    python3 scripts/conference_scrub.py --limits      # the caps, the shares, the limits and what
                                                      # each queue holds: no key, no network,
                                                      # writes nothing
    python3 scripts/conference_scrub.py --due         # is this New York week's live run still to
                                                      # do? Read off the tries file: no git, no
                                                      # network, writes nothing
    python3 scripts/conference_scrub.py --recheck --work W
                                                      # the floor recheck: organisers' pages
                                                      # through the crawler, no model; stages
                                                      # floors and stamps rows (a dry run too)
    python3 scripts/conference_scrub.py --reach-only --work W
                                                      # what a run would fetch, fetched: host
                                                      # statuses and timings, no model, nothing
                                                      # tracked written
    python3 scripts/conference_scrub.py --require-key --work W --summary S \\
        --commit-message M --alarm A --github-output O
                                                      # the stages, with the model: SPENDS
    python3 scripts/conference_scrub.py --settle --like MAIN --work W --github-output O
                                                      # after the keyed step, whatever became
                                                      # of it: companies.json in main's format,
                                                      # the tags the data gained listed for the
                                                      # box check; no key, no network

ON, WEEKLY, SINCE THE OWNER SAID GO (2026-12-22). Built in rounds 2 to 5 (2026-12-17) as a
button only, on the promise he sees it before it runs; he saw a reach press and a $1 dry
run on 2026-12-22 and said go (OWNER_SAID_GO below, his dated words). The workflow now
also runs after the role review, live, Sunday to Wednesday until the New York week's
run is marked done (--due; a run that stops early leaves the week open), with the $5.00
cap counted over the whole week (SCRUB_PER_WEEK); the first
automatic run waits for Sunday 2026-12-27 (SCRUB_NOT_BEFORE in the workflow's due job),
since he asked for "the sunday run". CLAUDE.md, "The weekly conference scrub on GitHub
Actions", says why each rule is here.

A RUN WITH A KEY SPENDS THE OWNER'S API BALANCE ("ONLY USE API credits": every call
goes through scripts/llm.py under the key, as the nightly role review's do). --limits,
--due, --recheck and --reach-only never call the model; a run with no key asks nothing
and writes nothing (with --require-key it says so and exits 1, never a green run that
read nothing).

THE STAGES, in the plan's order (D11): floors, then cards, dates and facts. Round 2
built floors (scrub_floors.run: two blind readers, read_floor's door, then intake with
no key); round 3 the company cards (scrub_cards.run: a researcher and a blind second
reader on each candidate's own site, the card door, and promote_cards.land with this
round's own keys alone); round 4 the next-edition dates (scrub_dates.run: a reader and
a skeptic on the organiser's own pages, one link followed at most, the merge in code,
and apply_conference_reads under --strict --require-check --unattended), which reads
first the events this run tagged that have no dates; and round 5 the exhibitor facts
(scrub_facts.run: a reader and a confirmer on the organiser's own pages, the read built
in code, and conference_facts.apply_reads under its strict door), last, so that when the
minutes run short it is the biggest and least urgent backlog that waits. All four are
built; a stage not in RUNNERS would be reported "not built yet" and ask nothing.

THE RUN'S MINUTES (break-test 9). The budget is asked before every call; the same
clock is asked before every FETCH (scrub_common.fetches), so a run stops between pages
and lands what it read instead of meeting the step's timeout. The recheck has its own
clock (SCRUB_RECHECK_MINUTES, inside its step's 25).

A STEP KILLED INSIDE A STAGE (round-2 review, 2026-12-17). The outputs the workflow
reads (changed, landed) and the commit message are written BEFORE each stage as if it
landed (changed=true, landed=true on a live run, and a message that says which stage
it stopped inside), and again after it with what it did. The first draft wrote them
only after: a step its timeout killed inside the floor stage left changed=false, so
the second self-test (the privacy scan of the new floor files) was skipped and the
commit pushed them anyway, with companies.json still at intake's indent 1. Now a kill
leaves "it may have landed", which redraws and checks; the workflow gates the second
self-test on what its own stage step staged, never on this script's word; and
--settle, a step of its own with no key, puts companies.json back in main's format
and lists every event tag the data gained since main for the box check, whatever
became of this step.

THE WEEK'S STAMP. A live run marks its New York week done (the tries file's last_run,
which the due check reads) only when it read every stage built so far: each one of
this run's stages, reached, and either asked at least once or had nothing waiting. A
live press of one stage, or one whose cap left no room, asked nothing and once marked
the week done, so the automatic run would have read nothing that week (round-2
review). The summary says why a week was not marked.

WHAT IT WRITES, and nothing else: through the doors the stages call (read_floor,
conference_intake, floor_recheck's write, sweep_exhibitors.stage_write, the card
door: agents.ingest, promote_cards' second_read, verify, gate and land, and the dates
door: apply_conference_reads into conferences.json, then conference_dates.py --json
into conference_date_report.json; the facts door: conference_facts.apply_reads into
conference_facts.json, journalled), the tries
file's last_run stamp (a live run only: the due check reads it), and companies.json
put back in main's own format after intake (admin.write_atomic writes indent 1, which
made 570,000-line diffs on 12-03, 12-15 and 12-16). Everything else goes to the work
folder (--work, outside the repository): intake's words, the recheck's plan, the list
of events tagged this run for the box check. The summary, the commit message and every
line printed are public, so they carry counts, codes, company names, event tags and
hosts, never a page's words or a person's name, and each line is screened.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import conference_dates as cd                   # noqa: E402
import floor_recheck as fr                      # noqa: E402
import llm                                      # noqa: E402
import merge_data                               # noqa: E402
import read_floor as rf                         # noqa: E402
import scrub_cards as scards                    # noqa: E402
import scrub_common as sc                       # noqa: E402
import scrub_dates as sdates                    # noqa: E402
import scrub_facts as sfacts                    # noqa: E402
import scrub_floors as sf                       # noqa: E402
import sweep_exhibitors as sweep                # noqa: E402

DATA = ROOT / "data"
NY = sc.NY
# THE OWNER'S WEEK, one spelling for the due check, the stamp and the spend window
# (scrub_common: an automatic run's caps count the same Sunday-to-Saturday week)
today_ny = sc.today_ny
week_of = sc.week_of

# THE OWNER'S GO, IN HIS DATED WORDS. Empty: he has not said go, so the workflow is a
# button and nothing else (check_the_scrub_workflow_waits_for_the_owner_and_holds_the_key
# fails on any other trigger while this is empty). He said go on 2026-12-22, after the
# reach press and the $1 dry run, in the same change that added the trigger designed in
# the workflow's header. Emptying it takes the trigger out with it (the selftest).
OWNER_SAID_GO = '2026-12-22: "yes turn on the sunday run at $5"'

# THE PER-STAGE LIMITS (plan D3, G1.3; his answer to G1.3 is pending): the most a run
# takes of each queue. Each has a flag and a SCRUB_* twin.
RECHECK_LIMIT = fr.DEFAULT_LIMIT                # floors the recheck asks about (30, nearest first)
RECHECK_MINUTES = 20.0                          # its clock, inside the step's 25-minute timeout
LIMITS = {"floors": sf.NAMES_CAP, "cards": scards.CARDS_CAP, "dates": sdates.DATES_CAP, "facts": sfacts.FACTS_CAP}
# WHICH DAYS A RUN IS DUE ON, in New York: Sunday to Wednesday (Python: Monday is 0).
# If Sunday's run failed, Monday's tries again, and so on; a week whose early runs all
# failed waits for the next Sunday rather than running on Saturday and again a day later.
DUE_WEEKDAYS = (6, 0, 1, 2)
COMMIT_TITLE = "Weekly conference scrub"


def _stage_floors(budget: sc.Budget, st, recheck: dict, runner=None) -> dict:
    """The floor stage, with the floors the recheck staged this run read first.

    TWO LISTS, AND ONLY ONE OF THEM IS NEWS (engines audit, 2026-12-24). Intake's
    tagged_ids names every board company a filed floor lists, the ones that carried the
    event's tag already among them, and the commit message, the summary and the owner's
    5% sample counted that whole list as this run's tags: the 12-22 live run's commit
    said "163 tag(s) on 142 compan(y/ies)" over a companies.json diff of one new company,
    and his sample drew 8 unchanged old tags and 1 date row of 173 items, so the 11 real
    changes were barely read. `tagged` is now what the data GAINED in this stage
    (tags_gained, companies.json before and after, as the card stage counts its own);
    the on-file list stays as `box`, for the box check alone, which must still read
    every one (his 10-28 box rule) and for the dates stage's "tagged this run" rows."""
    path = DATA / "companies.json"
    like = path.read_text() if path.exists() else None
    rep = sf.run(budget, st.work, dry_run=st.dry_run, staged_now=recheck.get("staged") or [],
                 today=st.today, runner=runner, names_cap=st.limits["floors"])
    box = []
    for row in rep.get("intake") or []:
        if row.get("status") != "filed":
            continue
        for t in row.get("tagged_ids") or []:
            one = {"id": t.get("id"), "event": row.get("event")}
            if t.get("kind") == "company" and t.get("id") and one not in box:
                box.append(one)
    now = path.read_text() if path.exists() else None
    rep["box"] = box
    rep["tagged"] = [] if st.dry_run else tags_gained(like, now)
    rep["did_land"] = bool(not st.dry_run and (sum((rep.get("landed") or {}).values())
                                               or any(r.get("status") == "filed" for r in rep.get("intake") or [])))
    # what the week's stamp asks of every stage (unstamped): how many items waited, and
    # how many calls it made on them
    rep["queued"], rep["asked"] = rep.get("names", 0), rep.get("calls", 0)
    return rep


TURNED = sdates.REFUSALS          # robots, 401, 403, 429: the statuses that turn a host away


def turned_away(st, recheck: dict) -> dict:
    """{host: status}: every host that turned the crawler away EARLIER THIS RUN - in the
    floor recheck's step (its report in the work folder) and in a stage before this one
    (st.turned) - www and the bare name as one. A later stage never asks it again
    (plan section 4: "no second fetch of a refused host in that run"; round-4 review:
    the dates stage asked again a host that had answered the recheck 429 minutes
    earlier)."""
    out: dict = {}
    for r in list(recheck.get("refused") or []) + list(getattr(st, "turned", None) or []):
        if isinstance(r, dict) and r.get("status") in TURNED and r.get("host"):
            out.setdefault(str(r["host"]).lower().removeprefix("www."), r["status"])
    return out


def _turned_now(st, rep: dict) -> None:
    """Keep what turned a stage away for the stages after it (st.turned)."""
    got = [h for h in rep.get("refused_hosts") or [] if isinstance(h, dict) and h.get("status") in TURNED]
    try:
        st.turned = list(getattr(st, "turned", None) or []) + got
    except AttributeError:
        pass


def _stage_cards(budget: sc.Budget, st, recheck: dict, runner=None) -> dict:
    """The card stage, after the floors (whose intake files the candidates it reads).
    What it tags is read off companies.json itself, before and after: a card that lands
    is a new board company whose `source` carries its event, and the box check reads
    every one. A site that turned the crawler away earlier this run is not asked."""
    path = DATA / "companies.json"
    like = path.read_text() if path.exists() else None
    rep = scards.run(budget, st.work, dry_run=st.dry_run, today=st.today, limit=st.limits["cards"],
                     turned=turned_away(st, recheck))
    _turned_now(st, rep)
    now = path.read_text() if path.exists() else None
    rep["tagged"] = [] if st.dry_run else tags_gained(like, now)
    rep["did_land"] = bool(not st.dry_run and rep.get("landed"))
    # what waited for the model and how many calls it made (the week's stamp): a site
    # that did not read needed no call, and is not counted as waiting
    rep["asked"] = rep.get("calls", 0)
    return rep


def for_the_box(rep: dict) -> list:
    """Every {id, event} the box check must read after this run (the work folder's
    tagged.json): each stage's on-file matches (`box`: a board company a filed floor
    lists, tagged before or now) and the tags the data gained (`tagged`), each once, in
    the stages' order. The whole list, never the gained ones alone: a company whose tag
    is old still has to be in its event's box. The commit message, the summary and the
    sample count `tagged` only (gained_in)."""
    out: list = []
    for s in (rep.get("stages") or {}).values():
        for t in [*((s or {}).get("box") or []), *((s or {}).get("tagged") or [])]:
            if isinstance(t, dict) and t not in out:
                out.append(t)
    return out


def gained_in(rep: dict) -> list:
    """The tags the data gained this run, every stage's, each once: what the commit
    message and the summary count as this run's tags."""
    out: list = []
    for s in (rep.get("stages") or {}).values():
        for t in (s or {}).get("tagged") or []:
            if isinstance(t, dict) and t not in out:
                out.append(t)
    return out


def this_runs_tags(st) -> list:
    """The events tagged earlier in this run (the work folder's tagged.json, which the
    run rewrites after every stage), each once, in order."""
    try:
        tagged = json.loads((st.work / "tagged.json").read_text())
    except (OSError, json.JSONDecodeError):
        return []
    return list(dict.fromkeys(str(t["event"]) for t in tagged if isinstance(t, dict) and t.get("event")))


def _stage_dates(budget: sc.Budget, st, recheck: dict, runner=None) -> dict:
    """The dates stage, after the cards: an event tagged this run whose row has no
    dates is read first (the owner's 2026-10-28 box rule), then the passed and undated
    rows on the clock. It tags no company; it lands through apply_conference_reads. A
    host that turned the crawler away earlier this run is not asked again."""
    also = this_runs_tags(st)
    rep = sdates.run(budget, st.work, dry_run=st.dry_run, today=st.today, limit=st.limits["dates"], also=also,
                     turned=turned_away(st, recheck))
    _turned_now(st, rep)
    rep["also"] = len(also)
    rep["tagged"] = []
    rep["did_land"] = bool(not st.dry_run and rep.get("did_land"))
    return rep


def _stage_facts(budget: sc.Budget, st, recheck: dict, runner=None) -> dict:
    """The facts stage, last: the exhibitor facts of the conferences the brief lists, in
    the tries file's order. It tags no company; it lands through conference_facts'
    strict door. A host that turned the crawler away earlier this run is not asked."""
    rep = sfacts.run(budget, st.work, dry_run=st.dry_run, today=st.today, limit=st.limits["facts"],
                     turned=turned_away(st, recheck))
    _turned_now(st, rep)
    rep["tagged"] = []
    rep["did_land"] = bool(not st.dry_run and rep.get("did_land"))
    return rep


# THE STAGES, in the order they run, all four built (round 5). Each report carries
# "queued" (items waiting) and "asked" (calls made), which the week's stamp reads, and
# "did_land" and "tagged", which the outputs and the box check read (and "alarm", a
# stage's own reason to fail the run after what it read is kept).
RUNNERS = {"floors": _stage_floors, "cards": _stage_cards, "dates": _stage_dates, "facts": _stage_facts}


# ---------------------------------------------------------------------- the settings

def _yes(flag: bool, env: str) -> bool:
    return bool(flag) or os.environ.get(env, "").strip().lower() in ("true", "1", "yes")


def _path(flag, env: str) -> pathlib.Path | None:
    raw = flag if flag not in (None, "") else os.environ.get(env, "").strip()
    return pathlib.Path(raw) if raw else None


def stages_from(raw) -> tuple:
    """The stages asked for, in the order they always run. Empty: all of them. A name
    that is not a stage is a typo, refused before anything is fetched or asked."""
    names = [x for x in re.split(r"[\s,]+", str(raw or "").strip().lower()) if x]
    bad = [x for x in names if x not in sc.STAGES]
    if bad:
        raise ValueError(f"--stages / SCRUB_STAGES: {bad} is not a stage; the stages are {', '.join(sc.STAGES)}")
    return tuple(s for s in sc.STAGES if not names or s in names)


# A BOX THAT IS NOT A PLAIN NUMBER IS A TYPO, REFUSED (whole-scrub review, 2026-12-17): a
# money cap of "$1.00", "1,00" or "one" used to become the $5.00 default (scrub_common's
# _pick, which keeps that rule for its own callers), so a press he capped at $1 could
# spend $5, and "1e9" was taken as llm.py's $25. A leading "$" and spaces around it are
# read; anything else, a negative or a sum past llm.py's own cap is refused before
# anything is fetched or asked, as a typo in the stages is.
_PLAIN = re.compile(r"\d+(?:\.\d+)?|\.\d+")
_WHOLE = re.compile(r"\d+")


def plain_number(raw, what: str, *, whole: bool = False, money: bool = False, ceiling: float | None = None):
    """A box's value: None when it is empty (the default), else a plain number from 0 up
    to `ceiling` (an int when `whole`). Anything else raises ValueError, whose words say
    which box and why, never falling back to a default."""
    if raw is None:
        return None
    s = str(raw).strip()
    if s == "":
        return None
    if money and s.startswith("$"):
        s = s[1:].strip()
    if not (_WHOLE if whole else _PLAIN).fullmatch(s):
        raise ValueError(f"{what} {str(raw)[:40]!r} is not a plain {'whole ' if whole else ''}number"
                         + (" of dollars, such as 1.00" if money else "") + ": refused, never read as the default")
    v = int(s) if whole else float(s)
    if ceiling is not None and v > ceiling:
        raise ValueError(f"{what} {str(raw)[:40]!r} is past the most a run may take ({ceiling:g}): refused")
    return v


def parse(argv: list | None = None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--limits", action="store_true", help="say what a run may spend and read, and stop")
    ap.add_argument("--due", action="store_true",
                    help="say whether this New York week's live run is still to do (the tries file only)")
    ap.add_argument("--recheck", action="store_true",
                    help="the floor recheck: fetch the due floors, stage them, stamp the rows (no model)")
    ap.add_argument("--reach-only", dest="reach_only", action="store_true",
                    help="fetch what a run would fetch and report each host's status and time; no model, "
                         "nothing tracked written (env SCRUB_REACH_ONLY=true)")
    ap.add_argument("--dry-run", dest="dry_run", action="store_true",
                    help="ask under the dry-run kinds and land nothing; the recheck still stages and "
                         "stamps, and the workflow commits the spend log alone (env SCRUB_DRY_RUN=true)")
    ap.add_argument("--require-key", dest="require_key", action="store_true",
                    help="no key is a misconfiguration: say so, write the alarm, exit 1 "
                         "(env SCRUB_REQUIRE_KEY=true)")
    ap.add_argument("--stages", help=f"which stages, of {','.join(sc.STAGES)} (env SCRUB_STAGES; default all)")
    ap.add_argument("--max-usd", dest="max_usd", help=f"dollars this run (env SCRUB_MAX_USD; default {sc.MAX_USD:.2f})")
    ap.add_argument("--max-calls", dest="max_calls", help=f"calls this run (env SCRUB_MAX_CALLS; default {sc.MAX_CALLS})")
    ap.add_argument("--max-minutes", dest="max_minutes",
                    help=f"minutes this run asks and fetches for (env SCRUB_MAX_MINUTES; default {sc.MAX_MINUTES:g})")
    ap.add_argument("--per-week", dest="per_week", action="store_true",
                    help="an automatic run: this week's earlier spend comes off the caps (env SCRUB_PER_WEEK=true)")
    ap.add_argument("--recheck-limit", dest="recheck_limit",
                    help=f"floors the recheck asks about (env SCRUB_RECHECK_LIMIT; default {RECHECK_LIMIT})")
    ap.add_argument("--recheck-minutes", dest="recheck_minutes",
                    help=f"minutes the recheck fetches for (env SCRUB_RECHECK_MINUTES; default {RECHECK_MINUTES:g})")
    ap.add_argument("--floors-limit", dest="floors_limit",
                    help=f"floor names a run reads (env SCRUB_FLOORS_LIMIT; default {LIMITS['floors']})")
    ap.add_argument("--cards-limit", dest="cards_limit",
                    help=f"company cards a run writes (env SCRUB_CARDS_LIMIT; default {LIMITS['cards']})")
    ap.add_argument("--dates-limit", dest="dates_limit",
                    help=f"date rows a run reads (env SCRUB_DATES_LIMIT; default {LIMITS['dates']})")
    ap.add_argument("--facts-limit", dest="facts_limit",
                    help=f"conferences a run reads facts for (env SCRUB_FACTS_LIMIT; default {LIMITS['facts']})")
    ap.add_argument("--work", help="the work folder, outside the repository (env SCRUB_WORK)")
    ap.add_argument("--summary", help="append the run's summary (markdown) here (env SCRUB_SUMMARY)")
    ap.add_argument("--commit-message", dest="commit_message",
                    help="write the commit message here (env SCRUB_COMMIT_MESSAGE)")
    ap.add_argument("--alarm", help="write why here when the model stopped answering (env SCRUB_ALARM)")
    ap.add_argument("--github-output", dest="github_output",
                    help="write changed=true|false and landed=true|false here, after every stage "
                         "(env SCRUB_GITHUB_OUTPUT)")
    ap.add_argument("--settle", action="store_true",
                    help="after the keyed step, whatever became of it: put companies.json back in the format "
                         "of --like and list every event tag the data gained since it in the work folder's "
                         "tagged.json; no key, no network (env SCRUB_DRY_RUN: on a dry run nothing is landed)")
    ap.add_argument("--like", help="main's data/companies.json as checked out (git show HEAD:...), for --settle")
    ap.add_argument("--today", help="YYYY-MM-DD, for a look at another day (never in the workflow)")
    a = ap.parse_args(argv)
    try:
        today = dt.date.fromisoformat(a.today) if a.today else today_ny()
    except ValueError:
        ap.error(f"--today {a.today!r} is not YYYY-MM-DD")
    try:
        stages = stages_from(a.stages if a.stages not in (None, "") else os.environ.get("SCRUB_STAGES", ""))
    except ValueError as exc:
        ap.error(str(exc))                      # exit 2, before anything is fetched or asked
    def box(flag, env: str, what: str, **kw):
        raw = flag if flag not in (None, "") else os.environ.get(env, "")
        try:
            return plain_number(raw, f"{what} / {env}", **kw)
        except ValueError as exc:
            ap.error(str(exc))                  # exit 2, before anything is fetched or asked
    max_usd = box(a.max_usd, "SCRUB_MAX_USD", "--max-usd", money=True, ceiling=llm.MAX_SPEND)
    max_calls = box(a.max_calls, "SCRUB_MAX_CALLS", "--max-calls", whole=True)
    max_minutes = box(a.max_minutes, "SCRUB_MAX_MINUTES", "--max-minutes")
    recheck_limit = box(a.recheck_limit, "SCRUB_RECHECK_LIMIT", "--recheck-limit", whole=True)
    recheck_minutes = box(a.recheck_minutes, "SCRUB_RECHECK_MINUTES", "--recheck-minutes")
    limits = {}
    for s in sc.STAGES:
        got = box(getattr(a, f"{s}_limit"), f"SCRUB_{s.upper()}_LIMIT", f"--{s}-limit", whole=True)
        limits[s] = LIMITS[s] if got is None else got
    work = _path(a.work, "SCRUB_WORK") or pathlib.Path(tempfile.gettempdir()) / "conference-scrub"
    return argparse.Namespace(
        limits_only=a.limits, due=a.due, recheck=a.recheck, settle=a.settle,
        like=pathlib.Path(a.like) if a.like else None,
        reach_only=_yes(a.reach_only, "SCRUB_REACH_ONLY"), dry_run=_yes(a.dry_run, "SCRUB_DRY_RUN"),
        require_key=_yes(a.require_key, "SCRUB_REQUIRE_KEY"),
        stages=stages,
        max_usd=max_usd, max_calls=max_calls, max_minutes=max_minutes,
        per_week=_yes(a.per_week, "SCRUB_PER_WEEK"),
        recheck_limit=RECHECK_LIMIT if recheck_limit is None else recheck_limit,
        recheck_minutes=RECHECK_MINUTES if recheck_minutes is None else recheck_minutes,
        limits=limits, work=work.resolve(), summary=_path(a.summary, "SCRUB_SUMMARY"),
        commit_message=_path(a.commit_message, "SCRUB_COMMIT_MESSAGE"), alarm=_path(a.alarm, "SCRUB_ALARM"),
        github_output=_path(a.github_output, "SCRUB_GITHUB_OUTPUT"), today=today)


def budget_of(st) -> sc.Budget:
    # the run's own day, so an automatic run's caps count the week its due check read
    b = sc.caps_from(st.max_usd, st.max_calls, st.max_minutes, per_week=st.per_week, today=st.today)
    b.dry_run = st.dry_run
    return b


# ---------------------------------------------------------------------- is it due?

def due(today: dt.date, tries: dict) -> tuple[bool, str]:
    """(due, why), from the tries file's last_run alone (break-test 2).

    NOT FROM GIT: the workflow's checkout is one commit deep (actions/checkout with no
    fetch-depth), so a "no scrub commit in the last 6 days" read of git history sees only
    HEAD, and every role review from Sunday to Wednesday would start a live scrub. A
    LIVE run stamps last_run in data/conference_scrub_tries.json and commits it; a dry
    run never stamps (its commit is the spend log alone). KEYED ON THE NEW YORK CALENDAR
    WEEK, Sunday to Saturday, not a rolling 6 days: one Tuesday run would otherwise make
    the next Sunday "not due" and the run would stay on Tuesdays."""
    if today.weekday() not in DUE_WEEKDAYS:
        return False, (f"{today.isoformat()} is a {today:%A}: a run is due Sunday to Wednesday, so a week whose "
                       f"runs all failed waits for next Sunday")
    last = tries.get("last_run") if isinstance(tries, dict) else None
    on = None
    if isinstance(last, dict) and last.get("dry_run") is False:
        try:
            on = dt.date.fromisoformat(str(last.get("on")))
        except ValueError:
            on = None
    if on is not None and week_of(on) >= week_of(today):
        return False, f"this week's run was on {on.isoformat()} (the week began {week_of(today).isoformat()})"
    return True, (f"no live run yet in the week that began {week_of(today).isoformat()}"
                  + (f" (the last was on {on.isoformat()})" if on else " (none on file)"))


# ---------------------------------------------------------------------- the recheck

def floor_file(tag) -> str:
    """The staged floor's file name for an event tag: sweep_exhibitors.stage_write's own."""
    return "exhibitors_" + re.sub(r"[^A-Za-z0-9]+", "_", str(tag)).strip("_") + ".json"


def recheck(st, *, write: bool) -> dict:
    """floor_recheck's due floors (nearest first, st.recheck_limit of them), each asked
    once through the crawler with the clock asked before every fetch. With `write`, the
    floors it read are staged (a re-read adds names, never replaces a find) and the rows
    stamped, UNATTENDED: a found list's address is filed as a candidate, held until its
    names are read (break-test 15). A row the clock interrupted is dropped, never stamped:
    running out of minutes says nothing about the page. No model, ever.

    A DRY RUN WRITES TOO (break-test 16): the floor stage reads the floors staged THIS
    run first, so without them a dry run would never show what a live one reads. The
    workflow's commit step throws a dry run's writes away and keeps its spend log."""
    rep = {"today": st.today.isoformat(), "dry_run": st.dry_run, "reach_only": not write, "due": 0,
           "checked": 0, "kinds": {}, "staged": [], "wrote": False, "refused": [], "browser": [],
           "browser_later": 0, "crashed": [], "stopped": "", "minutes": 0.0, "fetched": 0, "hosts": []}
    if "floors" not in st.stages:
        rep["stopped"] = "the floor stage is not one of this run's stages: nothing was fetched"
        return rep
    started = time.monotonic()
    conf = json.loads((fr.DATA / "conferences.json").read_text())["conferences"]
    p = fr.plan(conf, st.today)
    rep["due"] = len(p["due"])
    rep["browser"] = [fr.key(r["conf"]) for r in p["browser"]]
    rep["browser_later"] = len(p["browser_later"])
    todo = p["due"][:st.recheck_limit]
    deadline = started + float(st.recheck_minutes) * 60
    log: list = []
    outcomes: dict = {}
    with sc.fetches(deadline, log):
        for r in todo:
            c = r["conf"]
            if time.monotonic() >= deadline:
                rep["stopped"] = (f"the recheck's {float(st.recheck_minutes):g} minute(s) were up after "
                                  f"{len(outcomes)} of {len(todo)} floor(s); the rest wait for their next turn")
                break
            try:
                o = fr.check(c, st.today)
            except sc.TimeUp:
                rep["stopped"] = (f"the recheck's {float(st.recheck_minutes):g} minute(s) ran out inside a "
                                  f"floor; it was not stamped, and the rest wait for their next turn")
                break
            except Exception as exc:                                    # noqa: BLE001 - one row, said
                rep["crashed"].append({"event": fr.key(c), "error": type(exc).__name__})
                continue
            outcomes[fr.key(c)] = o
            rep["kinds"][o["kind"]] = rep["kinds"].get(o["kind"], 0) + 1
    rep["checked"] = len(outcomes)
    rep["fetched"] = len(log)
    rep["hosts"] = sc.hosts(log)
    rep["refused"] = [{"host": h["host"], "status": s} for h in rep["hosts"] for s in sorted(h["statuses"])
                      if s != "ok"]
    if write and outcomes:
        # WHAT EACH FLOOR AND ITS ROW WERE BEFORE (whole-scrub review, 2026-12-17), for the
        # settle step: a name this recheck staged that no reader got to this run (the cap,
        # the clock, a dry floor stage) would be committed raw - and a bare name can be a
        # person's, which only a reader tells. Codes only, in the work folder.
        before = {"files": {}, "rows": {}}
        by_key = {fr.key(c): c for c in conf}
        for k, o in outcomes.items():
            st_ = o.get("staged")
            tag = (st_ or {}).get("event_tag") or (st_ or {}).get("conference")
            if not (st_ and tag):
                continue
            path = sweep.DATA / floor_file(tag)
            try:
                d = json.loads(path.read_text())
            except (OSError, ValueError):
                d = {}
            before["files"][floor_file(tag)] = {
                "row": k, "existed": path.exists(),
                "codes": sorted({rf.name_sha(e.get("name")) for e in (d.get("exhibitors") or [])
                                 if isinstance(e, dict) and e.get("name")})}
            row = by_key.get(k) or {}
            before["rows"][k] = {f: row[f] for f in RESTAMP if f in row}
        st.work.mkdir(parents=True, exist_ok=True)
        _write_whole(st.work / "recheck_before.json", json.dumps(before, indent=1) + "\n")
        for o in outcomes.values():
            st_ = o.get("staged")
            tag = (st_ or {}).get("event_tag") or (st_ or {}).get("conference")
            if st_ and tag and sweep.stage_write(st_, tag):
                rep["staged"].append(floor_file(tag))
        fr.write(outcomes, st.today, fr.DATA / "conferences.json", unattended=True)
        rep["wrote"] = True
    rep["minutes"] = round((time.monotonic() - started) / 60, 2)
    return rep


def recheck_report(work: pathlib.Path) -> dict:
    """What the recheck step left in the work folder for the scrub step: {} if nothing."""
    try:
        got = json.loads((pathlib.Path(work) / "recheck.json").read_text())
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def recheck_lines(rep: dict) -> list[str]:
    """The recheck's lines for the public summary: event tags, kinds, hosts and counts.
    Never a note (a note can carry an organiser's link words)."""
    reach = rep.get("reach_only")
    head = "Reach check (no model, nothing written)" if reach else "Floor recheck (no model)"
    out = [f"### {head}",
           f"{rep['due']} floor(s) due; {rep['checked']} checked in {rep['minutes']:g} minute(s), "
           f"{rep['fetched']} page(s) fetched" + (f"; {len(rep['staged'])} floor(s) staged" if not reach else "")]
    if rep.get("kinds"):
        out.append("- outcomes: " + ", ".join(f"{n} {k}" for k, n in sorted(rep["kinds"].items())))
    if rep.get("refused"):
        out.append("- turned away from GitHub's network (listed, never tried another way): "
                   + ", ".join(f"{r['host']} ({r['status']})" for r in rep["refused"][:40]))
    if reach:
        out.append("- each host: fetches, statuses, seconds in all, slowest")
        for h in rep.get("hosts") or []:
            out.append(f"  - {h['host']}: {h['fetches']}, "
                       + ", ".join(f"{n} {s}" for s, n in sorted(h["statuses"].items()))
                       + f", {h['seconds']:g}s, {h['slowest']:g}s")
    if rep.get("browser"):
        out.append(f"- needs a browser (inside 90 days; never fetched here): {', '.join(rep['browser'][:30])}")
    if rep.get("browser_later"):
        out.append(f"- {rep['browser_later']} more need a browser later (further out than 90 days)")
    for c in rep.get("crashed") or []:
        out.append(f"- {c['event']}: the check raised {c['error']}; not stamped")
    if rep.get("stopped"):
        out.append(f"- stopped: {rep['stopped']}")
    return [sc.screen(x) for x in out]


def reach(st) -> dict:
    """PRESS 1 (plan section 5): what a live run would fetch, fetched through the same
    crawler, with no model at all, and nothing tracked written. The recheck's pages,
    then the card stage's (each candidate's own site, scrub_cards.reach) and the dates
    stage's (each row's organiser pages, scrub_dates.reach) and the facts stage's (each
    conference's organiser pages, scrub_facts.reach) inside the same minutes. A host
    that turned the crawler away in one step is not asked by a later one, as in a live
    run (round-5 review: a host that answered the recheck 429 was asked again by the
    dates reach and again by the facts reach in one press)."""
    started = time.monotonic()
    rep = recheck(st, write=False)
    turned = turned_away(st, rep)

    def more(got: dict) -> None:
        for r in got.get("refused") or []:
            if isinstance(r, dict) and r.get("status") in TURNED and r.get("host"):
                turned.setdefault(str(r["host"]).lower().removeprefix("www."), r["status"])
    if "cards" in st.stages:
        rep["cards"] = scards.reach(started + float(st.recheck_minutes) * 60, today=st.today,
                                    limit=st.limits["cards"], turned=dict(turned))
        more(rep["cards"])
    if "dates" in st.stages:
        rep["dates"] = sdates.reach(started + float(st.recheck_minutes) * 60, today=st.today,
                                    limit=st.limits["dates"], turned=dict(turned))
        more(rep["dates"])
    if "facts" in st.stages:
        rep["facts"] = sfacts.reach(started + float(st.recheck_minutes) * 60, today=st.today,
                                    limit=st.limits["facts"], turned=dict(turned))
    rep["not_built"] = [s for s in st.stages if s not in RUNNERS]
    return rep


def reach_card_lines(rep: dict) -> list[str]:
    """The card, dates and facts stages' reach in the public summary: sites, hosts and
    statuses."""
    out = []
    for key, label in (("dates", "dates rows"), ("facts", "facts conferences")):
        d = rep.get(key)
        if not d:
            continue
        out.append(f"- {label}: {d['rows']} tried, {d['read']} read, {d['fetched']} page(s) fetched")
        if d.get("refused"):
            out.append("  - turned away or did not read (listed, never tried another way): "
                       + ", ".join(f"{r['host']} ({r['status']})" for r in d["refused"][:40]))
        for h in d.get("hosts") or []:
            out.append(f"  - {h['host']}: {h['fetches']}, "
                       + ", ".join(f"{n} {s}" for s, n in sorted(h["statuses"].items()))
                       + f", {h['seconds']:g}s, {h['slowest']:g}s")
        if d.get("stopped"):
            out.append(f"  - stopped: {d['stopped']}")
    c = rep.get("cards")
    if not c:
        return [sc.screen(x) for x in out]
    out += [f"- company card sites: {c['sites']} tried, {c['read']} read, {c['fetched']} page(s) fetched"]
    if c.get("refused"):
        out.append("  - turned away or did not read (listed, never tried another way): "
                   + ", ".join(f"{r['host']} ({r['status']})" for r in c["refused"][:40]))
    for h in c.get("hosts") or []:
        out.append(f"  - {h['host']}: {h['fetches']}, "
                   + ", ".join(f"{n} {s}" for s, n in sorted(h["statuses"].items()))
                   + f", {h['seconds']:g}s, {h['slowest']:g}s")
    if c.get("stopped"):
        out.append(f"  - stopped: {c['stopped']}")
    return [sc.screen(x) for x in out]


# ---------------------------------------------------------------------- what changed

def _watched() -> list[pathlib.Path]:
    """The data files a run could change, to tell the workflow whether it did: every
    json under data/ and conference_intake/, the journal and its archive. Not the
    spend log (a $0 night changes it and nothing else) and not the page cache."""
    out = sorted([*DATA.glob("*.json"), *DATA.glob("*.jsonl"), *(DATA / "conference_intake").rglob("*.json"),
                  *(DATA / "journal_archive").glob("*")])
    return [p for p in out if p.is_file() and p.name != "llm_log.jsonl"]


def digests() -> dict:
    out = {}
    for p in _watched():
        try:
            out[str(p.relative_to(DATA))] = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            out[str(p.relative_to(DATA))] = "unreadable"
    return out


def keep_main_format(like: str | None) -> str:
    """Put data/companies.json back in main's own format after a door wrote it.

    admin.write_atomic writes indent=1 (admin.py), main keeps companies.json at indent
    2 in ASCII with a trailing newline (refresh.py), and a scrub that commits intake's
    write as it is turns a few tags into a 570,000-line diff (12-03, 12-15, 12-16).
    merge_data.dumps_like serialises the parsed records the way `like` (the file as the
    run found it: main's) is serialised, and the parsed content must come out the same,
    or nothing is written. "" when all is well, else why not."""
    path = DATA / "companies.json"
    if not like or not path.exists():
        return ""
    now = path.read_text()
    if now == like:
        return ""
    try:
        records = json.loads(now)
    except ValueError as exc:
        return f"companies.json does not parse after the run ({exc}): left as it is"
    text = merge_data.dumps_like(records, like)
    if json.loads(text) != records:
        return "companies.json would not come back the same in main's format: left as it is"
    if text != now:
        tmp = path.with_suffix(".json.format.tmp")
        tmp.write_text(text)
        tmp.replace(path)
    return ""


def tags_gained(like: str | None, now: str | None, issued: set | None = None) -> list[dict]:
    """Every event tag a board company carries in `now` (companies.json's text) and did
    not in `like` (main's), as {id, event}: what intake tagged and what a landed card
    carries, read off the data itself rather than off a report the keyed step may never
    have finished writing. A tag is what the board counts (build_board._event_tags of
    `source`, the field intake adds the event to) and one the catalogue issued
    (`issued`, read from conferences.json when not given): a card from a research pass
    carries "research pass: <label>", which is provenance and no event, and the box
    check would fail it as a tag the catalogue never issued (round 3)."""
    import build_board
    try:
        was = {c.get("id"): c for c in json.loads(like or "[]") if isinstance(c, dict)}
        is_ = [c for c in json.loads(now or "[]") if isinstance(c, dict)]
    except ValueError:
        return []
    if issued is None:
        try:
            issued = build_board.issued_tags(json.loads((DATA / "conferences.json").read_text())["conferences"])
        except (OSError, ValueError, KeyError, TypeError):
            issued = None
    out: list[dict] = []
    for c in is_:
        old = set(build_board._event_tags((was.get(c.get("id")) or {}).get("source"), issued))
        for t in build_board._event_tags(c.get("source"), issued):
            one = {"id": c.get("id"), "event": t}
            if t not in old and c.get("id") and one not in out:
                out.append(one)
    return out


# the fields floor_recheck stamps on a row it checked (apply_outcomes, unattended)
RESTAMP = ("floor_checked_on", "floor_check", "floor_check_note", "exhibitor_url_candidate",
           "exhibitor_url_candidate_note")


def unread_new_off(st) -> tuple[int, int]:
    """(names taken off, rows left due): THE RECHECK'S UNREAD NEW NAMES, on a live run.
    Each floor the recheck staged this run (recheck_before.json, its codes before): a
    name it added that is still in read_floor's brief - no reader got to it this run, so
    nothing says it is not a person's - is taken off the floor again, and the floor's row
    gets back the stamp it had, so the recheck finds it due next week and stages the
    names again for that week's readers. A floor the recheck made new and left with no
    name is removed. Counts only, never a name (whole-scrub review, 2026-12-17: a person
    on a floor, with the floor stage out of money, was committed raw)."""
    try:
        pre = json.loads((st.work / "recheck_before.json").read_text())
    except (OSError, ValueError):
        return 0, 0
    files = pre.get("files") if isinstance(pre, dict) else None
    if not isinstance(files, dict) or not files:
        return 0, 0
    paths = [sweep.DATA / n for n in files if (sweep.DATA / n).exists()]
    unread: dict = {}
    for b in rf.brief(paths):
        unread.setdefault(b["file"], set()).add(rf.ci.norm(b["name"]))
    off, rows = 0, set()
    for n, info in files.items():
        path = sweep.DATA / n
        if n not in unread or not path.exists() or not isinstance(info, dict):
            continue
        d = json.loads(path.read_text())
        old = set(info.get("codes") or [])
        keep, gone = [], 0
        for e in d.get("exhibitors") or []:
            name = e.get("name") if isinstance(e, dict) else None
            if name and rf.ci.norm(name) in unread[n] and rf.name_sha(name) not in old:
                gone += 1
                continue
            keep.append(e)
        if not gone:
            continue
        if not info.get("existed") and not keep:
            path.unlink()
        else:
            d["exhibitors"] = keep
            _write_whole(path, json.dumps(d, indent=1) + "\n")
        off += gone
        rows.add(info.get("row"))
    if rows:
        cpath = fr.DATA / "conferences.json"
        doc = json.loads(cpath.read_text())
        for c in doc["conferences"] if isinstance(doc, dict) else doc:
            k = fr.key(c)
            if k in rows:
                was = (pre.get("rows") or {}).get(k) or {}
                for f in RESTAMP:
                    if f in was:
                        c[f] = was[f]
                    else:
                        c.pop(f, None)
        _write_whole(cpath, fr._dump(doc))
    return off, len(rows)


def settle_after(st) -> int:
    """THE SETTLE STEP: no key, no model, no network, after the keyed step WHATEVER
    BECAME OF IT (round-2 review). That step settles each stage itself, but a step its
    timeout kills inside a stage never gets there: companies.json stays at intake's
    indent 1 (admin.write_atomic), and the tags the interrupted intake filed are on no
    list the box check reads. So, against main's companies.json as checked out (`--like`,
    which `git show HEAD:data/companies.json` writes):

      - companies.json is put back in main's format (keep_main_format), and must then BE
        in it, or this exits 1 and the workflow stages nothing the run wrote;
      - every event tag the data gained since main (tags_gained) is added to the work
        folder's tagged.json, beside what the keyed step listed, for the box check;
      - `tagged=true` goes to the workflow when any was gained on a live run, which
        redraws and checks the boxes even when the keyed step never said it landed."""
    like_path = st.like
    try:
        like = like_path.read_text() if like_path else None
    except OSError:
        like = None
    if like is None:
        print("--settle needs --like, main's companies.json as checked out: nothing can be settled")
        return 1
    path = DATA / "companies.json"
    why = keep_main_format(like)
    now = path.read_text() if path.exists() else None
    if why or (now is not None and now != merge_data.dumps_like(json.loads(now), like)):
        print(f"companies.json is not in main's format after the run: {why or 'it would not re-dump the same'}")
        return 1
    if not st.dry_run:
        off, back = unread_new_off(st)
        if off:
            print(f"{off} name(s) the recheck staged that no reader got to this run were taken off again; "
                  f"{back} floor(s) left due, to be staged and read next week")
    gained = [] if st.dry_run else tags_gained(like, now)
    st.work.mkdir(parents=True, exist_ok=True)
    tagged_file = st.work / "tagged.json"
    try:
        listed = json.loads(tagged_file.read_text())
    except (OSError, ValueError):
        listed = []
    listed = [t for t in listed if isinstance(t, dict)] if isinstance(listed, list) else []
    both = listed + [t for t in gained if t not in listed]
    _write_whole(tagged_file, json.dumps(both, indent=1) + "\n")
    print(sc.screen(f"companies.json in main's format; {len(gained)} event tag(s) gained since main on "
                    f"{len({t['id'] for t in gained})} compan(y/ies), {len(both)} for the box check"))
    if st.github_output:
        _write_whole(st.github_output, f"tagged={'true' if gained else 'false'}\n")
    return 0


# ---------------------------------------------------------------------- the outputs

def _write_whole(path: pathlib.Path, text: str) -> None:
    """Write `path` whole and at once (a temporary file beside it, then a rename), so a
    step killed while writing leaves the last whole version, never half of one."""
    path = pathlib.Path(path)
    tmp = path.with_name(path.name + ".scrub.tmp")
    tmp.write_text(text)
    tmp.replace(path)


def outputs(st, rep: dict, inside: str = "") -> None:
    """changed / landed for the workflow, and the commit message.

    Written BEFORE each stage with `inside` set to it, as if it landed: on a live run
    changed=true and landed=true, and a message saying the step stopped inside that
    stage. Then again after the stage with what it did. So whatever stops the step - a
    timeout's SIGINT, a SIGTERM, a kill no handler sees - the workflow reads "it may
    have landed" and redraws, checks the boxes and self-tests, never "nothing changed"
    over writes it did not see (round-2 review). `landed` is never true on a dry run."""
    live = not st.dry_run
    changed = bool(rep["changed"]) or (live and bool(inside))
    landed = live and (bool(rep["landed"]) or bool(inside))
    if st.github_output:
        _write_whole(st.github_output, f"changed={'true' if changed else 'false'}\n"
                                       f"landed={'true' if landed else 'false'}\n")
    if st.commit_message:
        _write_whole(st.commit_message, commit_message(st, rep, inside) + "\n")


def commit_message(st, rep: dict, inside: str = "") -> str:
    """One line, counts only (the repository is public): never a name. `inside`: the
    stage the step was in when this was written, whose counts it does not have."""
    day = st.today.isoformat()
    usd = rep.get("usd", 0.0)
    if st.dry_run:
        return f"{COMMIT_TITLE} {day} (dry run): its spend log only, ${usd:.2f}"
    fl = (rep.get("stages") or {}).get("floors") or {}
    cards = len(((rep.get("stages") or {}).get("cards") or {}).get("landed") or [])
    dates = len(((rep.get("stages") or {}).get("dates") or {}).get("landed") or [])
    # F FACTS: the conferences whose exhibitor facts landed this run
    facts = len(((rep.get("stages") or {}).get("facts") or {}).get("landed") or [])
    # THE TAGS THE DATA GAINED, never the on-file matches the box check also reads (the
    # 12-22 run's message said 163 tags on 142 companies over a diff of one company)
    tagged = gained_in(rep)
    read = sum((fl.get("landed") or {}).values()) + sum((fl.get("held") or {}).values())
    return (f"{COMMIT_TITLE} {day}: {read} floor name(s) read, {len(tagged)} new tag(s) on "
            f"{len({t['id'] for t in tagged})} compan(y/ies), {cards} card(s), {facts} facts, {dates} date row(s), "
            f"${usd:.2f}"
            + (f"; stopped inside the {inside} stage, whose reads, tags and spend are not counted here"
               if inside else ""))


def summary(st, rep: dict, recheck_rep: dict | None) -> str:
    mode = "DRY RUN: asks, lands nothing" if st.dry_run else "live"
    lines = [f"## {COMMIT_TITLE}, {st.today.isoformat()} ({mode})", ""]
    b = rep.get("budget") or {}
    if b:
        lines.append(f"Caps: ${b['max_usd']:.2f} a run, {b['max_calls']} calls, {b['max_minutes']:g} minutes; "
                     f"shares " + ", ".join(f"{s} ${v:.2f}" for s, v in b["shares"].items()) + ".")
        if b.get("week_note"):
            lines.append(b["week_note"])
    if rep.get("refused_to_start"):
        lines.append(f"NOTHING WAS READ: {rep['refused_to_start']}")
    elif rep.get("no_key"):
        lines.append("No ANTHROPIC_API_KEY: nothing was asked and nothing was written.")
    if recheck_rep and not recheck_rep.get("reach_only") and recheck_rep.get("due") is not None:
        lines.append(f"Floor recheck before this step: {recheck_rep.get('checked', 0)} checked, "
                     f"{len(recheck_rep.get('staged') or [])} floor(s) staged.")
    for s in sc.STAGES:
        if s not in st.stages:
            continue
        srep = (rep.get("stages") or {}).get(s)
        lines += ["", f"### {s.capitalize()}"]
        if srep is None:
            lines.append("not reached")
        elif srep.get("not_built"):
            lines.append("not built yet (a later round): nothing asked, nothing fetched")
        elif srep.get("skipped"):
            lines.append(f"not asked: {srep['skipped']}")
        elif srep.get("crashed"):
            lines.append(f"the stage raised {srep['crashed']}; what it landed before is kept")
        elif s in ("floors", "cards", "dates", "facts"):
            lines += {"floors": sf.summary_lines, "cards": scards.summary_lines,
                      "dates": sdates.summary_lines, "facts": sfacts.summary_lines}[s](srep)
            if srep.get("tagged"):
                lines.append(f"  {len(srep['tagged'])} new event tag(s) filed on "
                             f"{len({t['id'] for t in srep['tagged']})} board compan(y/ies); the box check reads them")
            old = [t for t in srep.get("box") or [] if t not in (srep.get("tagged") or [])]
            if old:
                lines.append(f"  {len(old)} more on {len({t['id'] for t in old})} board compan(y/ies) were on file "
                             f"already (the floor lists them again): nothing changed, and the box check reads "
                             f"them too")
    stages = rep.get("stages") or {}
    landed = [f"{x['event']}: {x['name']} ({x['verdict']})"
              for x in ((stages.get("floors") or {}).get("landed_names") or [])]
    landed += [f"{t['event']}: tagged on {t['id']}" for t in ((stages.get("floors") or {}).get("tagged") or [])]
    cs_ = stages.get("cards") or {}
    landed += [f"{x['event'] or 'no event'}: {x['name']} (company card)"
               for x in (cs_.get("would_land") if st.dry_run else cs_.get("landed")) or []]
    ds_ = stages.get("dates") or {}
    landed += [f"{x['event']}: " + "; ".join(w for w in (
                   x["dates"] and f"next edition {x['dates']}", x["unannounced"] and "next edition unannounced",
                   x["held_dates"] and f"held edition {x['held_dates']}") if w) + " (dates)"
               for x in (ds_.get("would_land") if st.dry_run else ds_.get("landed")) or []]
    fs_ = stages.get("facts") or {}
    landed += [f"{x['event']}: {sfacts.said(x)} (facts, read off {x['host'] or 'its site'})"
               for x in (fs_.get("would_land") if st.dry_run else fs_.get("landed")) or []]
    if landed:
        lines += ["", "### " + ("Would have landed" if st.dry_run else "What landed")
                  + f": a 5% sample for you to read ({len(landed)} in all)"]
        lines += [f"- {x}" for x in sc.sample(landed, st.today)]
    lines += ["", f"Spend: ${rep.get('usd', 0.0):.2f} in {rep.get('calls', 0)} call(s)"
              + (" (dry run: logged under the -dry-run kinds, never counted against the week)" if st.dry_run else "")]
    if rep.get("stopped"):
        lines.append(f"Stopped: {rep['stopped']}")
    if not st.dry_run and rep.get("unstamped") and not rep.get("no_key"):
        lines.append(f"This week is NOT marked done ({rep['unstamped']}): the next due day runs it again.")
    if rep.get("failed"):
        lines.append(f"ALARM: {rep['failed']}")
    for why in rep.get("format_problems") or []:
        lines.append(f"companies.json: {why}")
    lines.append("")
    return "\n".join(sc.screen(x) for x in lines) + "\n"


# ---------------------------------------------------------------------- the run

def run(st, *, runner=None) -> dict:
    """The stages, with the model. Returns the report the summary is written from."""
    st.work.mkdir(parents=True, exist_ok=True)
    budget = budget_of(st)
    rep = {"today": st.today.isoformat(), "dry_run": st.dry_run, "stages": {}, "no_key": False,
           "refused_to_start": "", "landed": False, "changed": False, "usd": 0.0, "calls": 0, "stopped": "",
           "failed": "", "format_problems": [], "rc": 0,
           "budget": {"max_usd": budget.max_usd, "max_calls": budget.max_calls,
                      "max_minutes": budget.max_minutes, "shares": dict(budget.shares),
                      "week_note": budget.week_note}}
    recheck_rep = recheck_report(st.work)
    before = digests()
    like = (DATA / "companies.json").read_text() if (DATA / "companies.json").exists() else None
    tagged_file = st.work / "tagged.json"
    _write_whole(tagged_file, "[]\n")

    def settle():
        why = keep_main_format(like)
        if why and why not in rep["format_problems"]:
            rep["format_problems"].append(why)
            rep["rc"] = 1
        rep["usd"], rep["calls"] = round(budget.usd, 4), budget.calls
        # CHANGED: what the commit would take besides the spend log. Never on a dry run,
        # whose commit is the spend log alone (its second self-test would test nothing)
        rep["changed"] = not st.dry_run and (bool(recheck_rep.get("wrote")) or digests() != before)
        rep["landed"] = any((s or {}).get("did_land") for s in rep["stages"].values())
        _write_whole(tagged_file, json.dumps(for_the_box(rep), indent=1) + "\n")
        outputs(st, rep)

    # BEFORE ANY STAGE: what the recheck step wrote is already a change (a live run's
    # commit keeps its stamps and staged floors), so the first outputs say so
    rep["changed"] = not st.dry_run and bool(recheck_rep.get("wrote"))
    outputs(st, rep)
    if sc.unpriced():
        # A RUN NO DOLLAR CAP CAN BIND IS NOT STARTED: nothing asked, nothing fetched
        rep["refused_to_start"] = rep["failed"] = budget.failed = sc.unpriced()
        settle()
        return rep
    if not llm.key():
        rep["no_key"] = True
        if st.require_key:
            # IN CI A MISSING KEY IS A MISCONFIGURATION, never a green run that read nothing
            rep["refused_to_start"] = rep["failed"] = budget.failed = (
                "the ANTHROPIC_API_KEY repository secret is not set: nothing was read")
        settle()
        return rep
    deadline = budget.started + budget.max_minutes * 60
    log: list = []
    with sc.fetches(deadline, log):
        for stage in sc.STAGES:
            if stage not in st.stages:
                continue
            if stage not in RUNNERS:
                rep["stages"][stage] = {"not_built": True}
                continue
            if budget.stopped:
                rep["stages"][stage] = {"skipped": budget.stopped}
                continue
            # AS IF IT LANDED until it is over: a step killed inside it leaves this
            outputs(st, rep, inside=stage)
            try:
                rep["stages"][stage] = RUNNERS[stage](budget, st, recheck_rep, runner)
            except sc.TimeUp:
                budget.stopped = budget.stopped or "the run's minutes were up between two pages"
                rep["stages"][stage] = {"skipped": budget.stopped}
            except Exception as exc:                                    # noqa: BLE001 - said, the rest kept
                rep["stages"][stage] = {"crashed": type(exc).__name__}
                rep["rc"] = 1
            settle()
    rep["stopped"], rep["failed"] = budget.stopped, budget.failed
    # THE WEEK'S STAMP (the due check reads it): only a live run that read every stage
    # built so far marks its week done; anything else is tried again the next due day
    rep["unstamped"] = unstamped(st, rep, budget)
    if not rep["unstamped"]:
        doc = sc.read_tries()
        sc.stamp_run(doc, st.today, False)
        sc.write_tries(doc)
    settle()
    return rep


def unstamped(st, rep: dict, budget: sc.Budget) -> str:
    """"" when this run may mark its New York week done, else why not.

    A dry run never does (it lands nothing), nor a run the model stopped answering, nor
    one a stage of which raised. And a live run does only when it READ EVERY STAGE BUILT
    SO FAR: each is one of this run's stages, was reached, and either asked at least
    once or had nothing waiting. A stage its share or the run's cap stopped part-way
    has read its week (a big hall finishes next Sunday); one stopped before its first
    item has not. The first draft stamped any live run that did not fail, so a press of
    the unbuilt "cards" stage, or a run whose cap left no room, asked nothing and still
    marked the week done: the automatic run would then read nothing that week, and a
    test press of one stage would cancel the whole week's run (round-2 review)."""
    if st.dry_run:
        return "a dry run never marks the week"
    if budget.failed:
        return "the model stopped answering"
    if rep.get("rc"):
        return "a stage raised, or companies.json could not be put back in main's format"
    for s in (x for x in sc.STAGES if x in RUNNERS):
        srep = (rep.get("stages") or {}).get(s)
        if s not in st.stages:
            return f"the {s} stage was not one of this run's stages"
        if not srep or srep.get("skipped") or srep.get("crashed") or srep.get("not_built"):
            return f"the {s} stage was not read" + (f" ({srep['skipped']})" if (srep or {}).get("skipped") else "")
        if "queued" not in srep or "asked" not in srep:
            return f"the {s} stage did not say what waited and what it asked"
        if srep["queued"] and not srep["asked"]:
            return (f"the {s} stage asked nothing of the {srep['queued']} waiting"
                    + (f" ({srep['stopped']})" if srep.get("stopped") else ""))
    return ""


# ---------------------------------------------------------------------- --limits

def limits(st) -> int:
    """What a run may spend and read, and what each queue holds now. No key, no
    network, writes nothing. Exits 1 when the model has no price."""
    b = budget_of(st)
    print(f"model             : {sc.MODEL} (llm.DEFAULT_MODEL), thinking off")
    if sc.unpriced():
        print(f"REFUSED           : {sc.unpriced()}")
        return 1
    print(f"dollars this run  : ${b.max_usd:.2f}  (--max-usd / SCRUB_MAX_USD; llm.py allows ${llm.MAX_SPEND:.2f} "
          f"a process)")
    print(f"calls this run    : {b.max_calls}  (--max-calls / SCRUB_MAX_CALLS)")
    print(f"minutes this run  : {b.max_minutes:g} asking and fetching (--max-minutes / SCRUB_MAX_MINUTES); the "
          f"recheck {float(st.recheck_minutes):g} (--recheck-minutes / SCRUB_RECHECK_MINUTES)")
    print("stage shares      : " + ", ".join(f"{s} ${b.shares[s]:.2f}" for s in sc.STAGES)
          + " (they scale with the cap and never roll over)")
    if b.week_note:
        print(f"this week         : {b.week_note}")
    print(f"dry run           : {'yes: asks under the -dry-run kinds, lands nothing; the recheck still stages and stamps, and the commit keeps the spend log alone' if st.dry_run else 'no'}")
    print(f"reach check only  : {'yes: fetches what a run would, no model, nothing tracked written' if st.reach_only else 'no'}")
    print("stages            : " + ", ".join(f"{s}{'' if s in RUNNERS else ' (not built yet)'}" for s in st.stages))
    print(f"limits            : recheck {st.recheck_limit} floor(s); "
          + ", ".join(f"{s} {st.limits[s]}" for s in sc.STAGES))
    try:
        conf = json.loads((fr.DATA / "conferences.json").read_text())["conferences"]
        p = fr.plan(conf, st.today)
        print(f"recheck queue     : {len(p['due'])} floor(s) due, {len(p['browser'])} need a browser "
              f"(never fetched here), {len(p['browser_later'])} later")
    except (OSError, ValueError, KeyError) as exc:
        print(f"recheck queue     : unreadable ({type(exc).__name__})")
    items = sf.queue(cap=st.limits["floors"])
    print(f"floor names       : {len(items)} to read on {len({p['file'] for it in items for p in it['pairs']})} "
          f"floor(s), {len(sf.chunks(items))} batch(es) of at most {sf.CHUNK}")
    try:
        q = scards.queue(scards.agents.load(), sc.read_tries(), st.today, scards._cap(st.limits["cards"]))
        print(f"company cards     : {len(q['items'])} to read this run ({q['resumed']} of the stage's own "
              f"unfinished), {q['waiting']} waiting with a website; {len(q['needs_site'])} need a website "
              f"(never searched for or guessed), {q['needs_site_filed']} filed before; {q['resting']} resting; "
              f"{q['shared_site']} share a website with one ahead of them")
    except (OSError, ValueError, KeyError) as exc:
        print(f"company cards     : unreadable ({type(exc).__name__})")
    try:
        q = sdates.queue(st.today, sc.read_tries(), sdates._cap(st.limits["dates"]))
        print(f"dates             : {len(q['items'])} row(s) to read this run of {q['waiting']} due; "
              f"{q['resting']} resting, {q['not_due']} not due on the clock; never read, a person holds them: "
              + (", ".join(f"{len(v)} {k}" for k, v in sorted(q["held"].items())) or "none"))
        print(f"dates still ahead : {len(q['ahead'])} row(s) to re-check this run of {q['ahead_waiting']} due "
              f"(no model, no dollar: is the date on file still on the organiser's page)")
    except (OSError, ValueError, KeyError) as exc:
        print(f"dates             : unreadable ({type(exc).__name__})")
    try:
        q = sfacts.queue(st.today, sc.read_tries(), sfacts._cap(st.limits["facts"]))
        print(f"exhibitor facts   : {len(q['items'])} conference(s) to read this run of {q['waiting']} waiting; "
              f"{q['resting']} resting; never read, a person holds them: "
              + (", ".join(f"{len(v)} {k}" for k, v in sorted(q["held"].items())) or "none"))
    except (OSError, ValueError, KeyError) as exc:
        print(f"exhibitor facts   : unreadable ({type(exc).__name__})")
    ok, why = due(st.today, sc.read_tries())
    print(f"due this week     : {'yes' if ok else 'no'} - {why}")
    print("the key           : handed to the scrub's own step only, so llm.py --check in a step without it "
          "says 'nowhere'")
    return 0


# ---------------------------------------------------------------------- main

def main(argv: list | None = None, *, runner=None) -> int:
    st = parse(argv)
    if st.limits_only:
        return limits(st)
    if st.settle:
        return settle_after(st)
    if st.due:
        ok, why = due(st.today, sc.read_tries())
        # THE FIRST AUTOMATIC RUN WAITS FOR HIS SUNDAY (owner, 2026-12-22: "turn on the
        # sunday run"): the go came on a Tuesday of a week with no live run, which
        # --due alone calls due that same night. The workflow's due job sets this; a
        # date that has passed changes nothing, and a date it cannot read is refused.
        nb = os.environ.get("SCRUB_NOT_BEFORE", "").strip()
        if ok and nb:
            try:
                first = dt.date.fromisoformat(nb)
            except ValueError:
                raise SystemExit(f"SCRUB_NOT_BEFORE is {nb!r}: a date, YYYY-MM-DD")
            if st.today < first:
                ok, why = False, f"the first automatic run waits for {first.isoformat()} (SCRUB_NOT_BEFORE)"
        print(f"{'DUE' if ok else 'NOT DUE'}: {why}")
        if st.github_output:
            _write_whole(st.github_output, f"due={'true' if ok else 'false'}\n")
        return 0
    if st.reach_only or st.recheck:
        st.work.mkdir(parents=True, exist_ok=True)
        rep = reach(st) if st.reach_only else recheck(st, write=True)
        (st.work / ("reach.json" if st.reach_only else "recheck.json")).write_text(json.dumps(rep, indent=1) + "\n")
        text = "\n".join(recheck_lines(rep) + reach_card_lines(rep))
        if st.reach_only and rep.get("not_built"):
            text += f"\n- not built yet, so not fetched: {', '.join(rep['not_built'])}"
        print(text)
        if st.summary:
            with open(st.summary, "a") as fh:
                fh.write(text + "\n\n")
        if st.reach_only and st.github_output:
            _write_whole(st.github_output, "changed=false\nlanded=false\n")
        return 0
    rep = run(st, runner=runner)
    text = summary(st, rep, recheck_report(st.work) or None)
    print(text)
    if st.summary:
        with open(st.summary, "a") as fh:
            fh.write(text)
    # THE ALARM: the model stopped answering, or a stage's own reason (the card stage's
    # breaker); written after what was read is kept, and the workflow's last look fails
    # the run on it
    alarm = rep.get("failed") and f"conference scrub: {rep['failed']}"
    alarm = alarm or next((s["alarm"] for s in (rep.get("stages") or {}).values() if (s or {}).get("alarm")), "")
    if st.alarm and alarm:
        st.alarm.write_text(sc.screen(alarm) + "\n")
    # a run that could not start (no price; no key where one is required) fails the step
    return 1 if rep.get("refused_to_start") or rep.get("rc") else 0


if __name__ == "__main__":
    raise SystemExit(main())
