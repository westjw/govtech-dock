#!/usr/bin/env python3
"""What every stage of the weekly conference scrub shares: the budget, the one
door to the model, the tries file and the summary's screens.

    import scrub_common as sc
    b = sc.caps_from(usd="5.00")                    # flags, then SCRUB_*, then defaults
    answer, status = sc.call(b, "floors", system, user, sc.KINDS["floors"][0], 2700)

WHY (owner, 2026-12-16, asked whether the Sunday scrub moves to GitHub Actions or
stays a local task that stops at a permission prompt nobody answers: "Move to
GitHub Actions (Recommended)"). Every model call goes through scripts/llm.py under
the repository's API key ("ONLY USE API credits"), as the nightly role review's do,
and this is that review's budget and call() (review_roles.Budget / call, tested
there) COPIED rather than imported: the role review's Budget carries its own staff
and buyer shares, reads ROLE_REVIEW_* variables and asks review_roles.MODEL, and
widening it would touch the live nightly. The checks it carried are ported
(check_the_scrub_stops_before_its_caps_and_says_so).

THE BUDGET (build plan D1, D2). A run cap ($5.00 unless a flag or SCRUB_MAX_USD says
otherwise, never above llm.py's own $25) split into FIXED SHARES per stage - floor
names $0.75, company cards $1.25, dates $1.50, facts $1.50 - that scale with the cap
(a $1.00 dry run gives each stage a fifth of its share, so all four are touched)
and never roll over: a stage that runs away cannot starve the next one. Every call
is asked against its OWN worst case (the prompt at 3 characters a token, plus a
full answer) BEFORE it is made, against the stage's share, the run cap, the call
cap and the minutes. A stage that must make two calls for one item (a reader and a
second reader) asks room_for() before the first: both prompts' LENGTH first (one too
long skips that item and stops nothing), then both worst cases RESERVED, so a share
never runs out between them with the reader paid for and nothing landed (break-test
16).
On an automatic run (SCRUB_PER_WEEK) what each stage spent earlier THIS WEEK comes off
its share, and the scrub's whole spend off the cap, so a re-run cannot buy a second
week. The week is the one the due check keys on (conference_scrub.due): the New York
calendar week, Sunday 00:00 to Saturday midnight. It was a rolling 6 days, so a
Wednesday run that spent $4.90 left a due Sunday 10 cents, and that Sunday, asking
nothing, still marked its week done (round-2 review, 2026-12-17). A dry run's calls
are logged under "<kind>-dry-run" and never counted.

WHAT STOPS THE RUN, AND WHAT STOPS ONE ITEM. A cap, a request that came back with
nothing and billed nothing (no credit, a bad key: asking again would only ask
again), llm.py refusing for money, and a model llm.PRICES does not price (a $0
estimate would switch every cap off) stop the WHOLE run. A prompt longer than
llm.MAX_INPUT_CHARS stops NOTHING: that one item is skipped, said, and the run goes
on (break-test 4: llm.py raises Refused for it, and the copied call() turned every
Refused into a stop, so one long dates page would have ended dates and facts).

THE TRIES FILE (data/conference_scrub_tries.json, plan D14). Which conference or
company each stage tried, when, with what outcome, which hosts refused our crawler,
until when it rests, and a digest of what it read - NEVER page text and never a
person's name. write_tries refuses anything outside that shape.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import math
import os
import pathlib
import random
import re
import sys
import time
import urllib.parse as up
from zoneinfo import ZoneInfo

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import ats                                      # noqa: E402
import llm                                      # noqa: E402
import page_reader                              # noqa: E402
import privacy                                  # noqa: E402
import read_page                                # noqa: E402
import review_roles as rr                       # noqa: E402

ROOT = HERE.parent
DATA = ROOT / "data"
TRIES = DATA / "conference_scrub_tries.json"

MODEL = llm.DEFAULT_MODEL
MAX_USD = 5.00                 # dollars a run (SCRUB_MAX_USD), never above llm.MAX_SPEND
MAX_CALLS = 200                # calls a run (SCRUB_MAX_CALLS): a loop guard; the dollars bind first
MAX_MINUTES = 60.0             # minutes a run asks and fetches for (SCRUB_MAX_MINUTES): one call can
                               # take 30 more (llm.py: 600 s x 3 tries), inside the step's 100
NY = ZoneInfo("America/New_York")   # the owner's clock: the week, the due check and the stamp are his
# THE STAGES IN THE ORDER THEY RUN (plan D11) AND THEIR SHARES OF A $5.00 RUN (D1).
# A lower cap scales every share down in proportion; nothing rolls over.
STAGES = ("floors", "cards", "dates", "facts")
SHARES = {"floors": 0.75, "cards": 1.25, "dates": 1.50, "facts": 1.50}
# THE KINDS EACH STAGE LOGS (plan D9; the floor stage's second reader is blind since
# break-test 5, so it is a second reader, not a skeptic). Its own spend earlier
# this week is what comes off its share on an automatic run.
KINDS = {"floors": ("conf-floor", "conf-floor-second"),
         "cards": ("conf-card", "conf-card-repair", "conf-card-second"),
         "dates": ("conf-dates", "conf-dates-skeptic"),
         "facts": ("conf-facts", "conf-facts-confirm")}
ALL_KINDS = tuple(k for s in STAGES for k in KINDS[s])
DRY_RUN_KIND = rr.DRY_RUN_KIND             # "-dry-run": logged, totalled by llm.py --spend, never counted
CHARS_PER_TOKEN = 3.0                      # for the estimate only, and on the high side (English runs ~4)

# ---------------------------------------------------------------- reused, not copied
# The text rules every reader here is held to are the role review's and the page
# reader's own, by import: one spelling for comparison, one whole-word finder, one
# fence untrusted text cannot close, one cleaner for what may be kept on file.
norm = rr.norm
found = rr.found
bare_quote = rr._bare_quote
clean = rr.clean
fence = rr._fence
registered = page_reader._registered       # acme.co.uk from careers.acme.co.uk
untracked = page_reader._untracked         # an address without its tracking parameters
_UNTRUSTED_FROM = "THE ADS, POSTING PAGES, TITLES AND PLACES IN THE USER MESSAGE"
if _UNTRUSTED_FROM not in rr.UNTRUSTED:
    raise RuntimeError("review_roles.UNTRUSTED changed its words; say what the scrub's readers are handed again")
UNTRUSTED =rr.UNTRUSTED.replace(_UNTRUSTED_FROM, "THE NAMES, PAGE WORDS, TITLES AND LINKS IN THE USER MESSAGE")


# ---------------------------------------------------------------------- the budget

def shares_for(max_usd: float) -> dict:
    """Each stage's dollars under a run cap of `max_usd`: SHARES scaled by max_usd / MAX_USD."""
    k = max(0.0, float(max_usd)) / MAX_USD
    return {s: SHARES[s] * k for s in STAGES}


class Budget:
    """The run's caps, asked BEFORE each call against that call's worst case."""

    def __init__(self, max_usd: float = MAX_USD, max_calls: int = MAX_CALLS,
                 max_minutes: float = MAX_MINUTES):
        self.max_usd, self.max_calls = float(max_usd), int(max_calls)
        self.max_minutes, self.started = float(max_minutes), time.monotonic()
        self.shares = shares_for(self.max_usd)
        self.spent = {s: 0.0 for s in STAGES}       # this run, per stage
        self.calls, self.usd = 0, 0.0
        self.stopped = ""          # why the WHOLE run stopped asking, once it has
        self.failed = ""           # a request that came back with nothing (the alarm)
        self.stage_stopped: dict = {}   # stage -> why its share stopped it
        self.skipped: list = []    # one item each, too long to send: (stage, kind, characters)
        self.week_note = ""        # set when this week's earlier runs took part of the cap
        self.dry_run = False       # a dry run's calls go under their own kinds

    def _why(self, stage: str, est_usd: float, calls: int) -> tuple[str, bool]:
        """(why not, whether it stops the whole run), or ("", False) when it fits."""
        if stage not in self.shares:
            raise KeyError(f"no such stage {stage!r}; the stages are {STAGES}")
        if self.stopped:
            return self.stopped, True
        if stage in self.stage_stopped:
            return self.stage_stopped[stage], False
        if time.monotonic() - self.started >= self.max_minutes * 60:
            return (f"this run's {self.max_minutes:g} minute(s) are up; what was read is landed and the "
                    f"rest waits"), True
        if self.calls + calls > self.max_calls:
            return f"{self.calls} call(s) made; {calls} more would pass this run's cap of {self.max_calls}", True
        if self.usd + est_usd > self.max_usd:
            return (f"${self.usd:.2f} spent; the next step could cost up to ${est_usd:.2f}, past this run's "
                    f"cap of ${self.max_usd:.2f}"), True
        if self.spent[stage] + est_usd > self.shares[stage]:
            return (f"the {stage} stage spent ${self.spent[stage]:.2f}; its next step could cost up to "
                    f"${est_usd:.2f}, past its share of ${self.shares[stage]:.2f}"), False
        return "", False

    def room(self, stage: str, est_usd: float, calls: int = 1) -> str:
        """"" when `calls` more calls costing at most `est_usd` fit, else why not. Asks only."""
        return self._why(stage, est_usd, calls)[0]

    def reserve(self, stage: str, *worst: float) -> str:
        """Room for EVERY call one item will make (a reader's and its second reader's worst
        cases), asked before the first of them. "" when they all fit; otherwise why not,
        and the stage (or, for a run-wide cap, the run) stops asking: an item whose second
        call cannot be paid for is not begun. A stage asks room_for(), which asks each
        prompt's length before this, never this alone."""
        why, whole = self._why(stage, sum(worst), len(worst))
        if why:
            if whole:
                self.stopped = self.stopped or why
            else:
                self.stage_stopped.setdefault(stage, why)
        return why

    def left(self, stage: str) -> float:
        return max(0.0, min(self.shares[stage] - self.spent[stage], self.max_usd - self.usd))


def estimate(system: str, user: str, max_tokens: int) -> float:
    """The most one call can cost: its prompt at CHARS_PER_TOKEN and a full answer."""
    return llm.price(MODEL, int((len(system) + len(user)) / CHARS_PER_TOKEN) + 1, max_tokens)


def too_long(system: str, user: str, max_tokens: int) -> bool:
    """Whether llm.py would refuse to send this call: a prompt past llm.MAX_INPUT_CHARS,
    or more answer room than llm.MAX_OUTPUT."""
    return len(system) + len(user) > llm.MAX_INPUT_CHARS or max_tokens > llm.MAX_OUTPUT


def room_for(budget: "Budget", stage: str, *calls) -> tuple[str, str]:
    """Asked before an item's FIRST call, for EVERY call it will make, each given as
    (system, user, max_tokens). ("ok", "") when they can all be sent and paid for.

    ("too_long", why) when one of them is too long to send: LENGTH IS ASKED FIRST, so
    that ONE item is skipped and nothing stops. Asked after the caps, an over-long
    item's worst case reads as a cap: under the $1.00 dry run a 250,000-character
    dates page is priced at $0.36 against the stage's $0.30 and stopped the whole
    stage, or near the run's cap the whole run (round-1 review of the weekly scrub,
    2026-12-16; break-test 4 is the same rule for one call).

    ("cap", why) when their worst cases together do not fit: Budget.reserve, so the
    stage (or, for a run-wide cap, the run) stops asking and no item is begun whose
    second call could not be paid for."""
    for system, user, max_tokens in calls:
        if too_long(system, user, max_tokens):
            chars = len(system) + len(user)
            budget.skipped.append((stage, "item", chars))
            return "too_long", (f"one item's prompt is {chars:,} characters (llm.py sends at most "
                                f"{llm.MAX_INPUT_CHARS:,}): skipped, and the run goes on")
    why = budget.reserve(stage, *(estimate(s, u, m) for s, u, m in calls))
    return ("cap", why) if why else ("ok", "")


def unpriced() -> str:
    """Why no call may be made, when the model has no price: llm.price() is 0.0 for a
    model llm.PRICES does not know and llm.ask bills it $0, so no dollar cap would bind."""
    if MODEL not in llm.PRICES:
        return (f"{MODEL} has no price in llm.PRICES, so no dollar cap could bind: nothing was asked "
                f"(add its price to scripts/llm.py)")
    return ""


def _when(raw) -> dt.datetime | None:
    try:
        at = dt.datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=dt.timezone.utc)


def today_ny(now: dt.datetime | None = None) -> dt.date:
    """Today on the owner's clock, whatever the machine's (the runner is in UTC)."""
    return (now or dt.datetime.now(dt.timezone.utc)).astimezone(NY).date()


def week_of(day: dt.date) -> dt.date:
    """The Sunday that begins `day`'s calendar week (Sunday to Saturday)."""
    return day - dt.timedelta(days=(day.weekday() + 1) % 7)


def week_window(day: dt.date) -> tuple[dt.datetime, dt.datetime]:
    """`day`'s New York calendar week as instants: Sunday 00:00 in New York up to the
    next Sunday 00:00 (an hour more or less across a clock change, which is New York's)."""
    sunday = week_of(day)
    start = dt.datetime.combine(sunday, dt.time(0), tzinfo=NY)
    return start, dt.datetime.combine(sunday + dt.timedelta(days=7), dt.time(0), tzinfo=NY)


def spent_this_week(kinds, today: dt.date | None = None) -> float:
    """Dollars the spend log (data/llm_log.jsonl) shows under `kinds` in `today`'s New
    York calendar week (default: this one), the SAME week the due check keys on, so a
    run last Wednesday takes nothing off this Sunday's caps. NEVER a dry run's: a kind
    ending "-dry-run" is not counted whatever `kinds` says, since a dry run lands nothing
    and must not take the week's reading with it."""
    start, end = week_window(today or today_ny())
    want = {k for k in kinds if not str(k).endswith(DRY_RUN_KIND)}
    total = 0.0
    for r in llm.read_log():
        kind = str(r.get("kind") or "")
        if kind not in want or kind.endswith(DRY_RUN_KIND):
            continue
        at = _when(r.get("at"))
        try:
            usd = float(r.get("usd") or 0)
        except (TypeError, ValueError):
            continue
        if at is not None and start <= at < end and math.isfinite(usd) and usd > 0:
            total += usd
    return total


def _pick(flag, env: str, default, cast):
    """A flag, then the environment, then the default. A value that is not a real number,
    or is below zero, is the DEFAULT (a "nan" compares false against everything and would
    switch the cap off; a negative cap is a typo, never a wish)."""
    raw = flag if flag is not None else os.environ.get(env, "").strip()
    if raw in (None, ""):
        return default
    try:
        got = cast(raw)
    except (TypeError, ValueError):
        return default
    if isinstance(got, float) and not math.isfinite(got):
        return default
    return default if got < 0 else got


def caps_from(usd=None, calls=None, minutes=None, per_week=None, today: dt.date | None = None) -> Budget:
    """Flags first, then SCRUB_MAX_USD / SCRUB_MAX_CALLS / SCRUB_MAX_MINUTES, then the
    defaults; the dollar cap is never past llm.py's own. On an automatic run (per_week,
    or SCRUB_PER_WEEK=true) what each stage spent earlier in `today`'s New York week
    comes off its share and the scrub's whole spend off the cap; a run pressed by hand
    is the owner's dollar box."""
    b = Budget(min(_pick(usd, "SCRUB_MAX_USD", MAX_USD, float), llm.MAX_SPEND),
               _pick(calls, "SCRUB_MAX_CALLS", MAX_CALLS, int),
               _pick(minutes, "SCRUB_MAX_MINUTES", MAX_MINUTES, float))
    if per_week is None:
        per_week = os.environ.get("SCRUB_PER_WEEK", "").strip().lower() in ("true", "1", "yes")
    if per_week:
        today = today or today_ny()
        before = spent_this_week(ALL_KINDS, today)
        if before > 0:
            b.week_note = (f"${before:.2f} of this week's ${b.max_usd:.2f} was spent by an earlier run this week "
                           f"(the New York week that began Sunday {week_of(today).isoformat()}); this run may "
                           f"spend the rest")
            b.max_usd = max(0.0, b.max_usd - before)
        for s in STAGES:
            b.shares[s] = max(0.0, b.shares[s] - spent_this_week(KINDS[s], today))
    return b


def call(budget: Budget, stage: str, system: str, user: str, kind: str, max_tokens: int):
    """(answer, "ok") or (None, "too_long" | "cap" | "unusable" | "failed").

    "too_long": this ONE item's prompt is past llm.MAX_INPUT_CHARS (or asks for more
    room than llm.MAX_OUTPUT): nothing is sent, the item is skipped and said, and the
    run goes on. Checked FIRST, before the caps, so it never reads as a cap.
    "cap": no room (the stage or the run stops asking), or llm.py refused for money.
    "unusable": an answer was paid for and was not JSON (cut off, or prose): that item
    waits for the next run. "failed": nothing came back and nothing was billed, the
    call raised, or the model has no price: the whole run stops, and budget.failed is
    the alarm."""
    if unpriced():
        budget.stopped = budget.failed = unpriced()
        return None, "failed"
    if too_long(system, user, max_tokens):
        budget.skipped.append((stage, kind, len(system) + len(user)))
        return None, "too_long"
    why, whole = budget._why(stage, estimate(system, user, max_tokens), 1)
    if why:
        if whole:
            budget.stopped = budget.stopped or why
        else:
            budget.stage_stopped.setdefault(stage, why)
        return None, "cap"
    calls_before, usd_before = llm.spent()
    budget.calls += 1
    if budget.dry_run:
        kind += DRY_RUN_KIND
    try:
        answer = llm.ask(system, user, kind, thinking=False, model=MODEL, max_tokens=max_tokens)
    except llm.Refused as exc:
        budget.stopped = budget.stopped or f"llm.py refused the call: {exc}"
        return None, "cap"
    except Exception as exc:                                 # noqa: BLE001 - a reply llm.py could not read
        budget.stopped = budget.failed = f"the call failed ({type(exc).__name__})"
        return None, "failed"
    calls_after, usd_after = llm.spent()
    paid = max(0.0, usd_after - usd_before)
    budget.usd += paid
    budget.spent[stage] += paid
    if answer is None:
        if calls_after == calls_before:
            # NOTHING CAME BACK AND NOTHING WAS BILLED: no credit (the Console limit answers
            # an http 400 at $0), a bad key, no network after llm.py's own retries.
            budget.stopped = budget.failed = ("the model did not answer (the line above says what the "
                                              "API said); stopped so nothing is asked again in a loop")
            return None, "failed"
        return None, "unusable"
    return answer, "ok"


# ---------------------------------------------------------------- the clock, before every fetch

class TimeUp(BaseException):
    """The run's minutes are up, asked before a fetch. A BaseException on purpose: the
    sweep and the recheck turn every Exception a fetch raises into a finding about the
    page ("RobotsRefused: ...", "unreadable"), and running out of minutes is a fact about
    this run, never about a page. Whoever began the item drops it unstamped."""


def host_of(url) -> str:
    try:
        return (up.urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""


@contextlib.contextmanager
def fetches(deadline: float, log: list):
    """Every page fetched inside this block goes through ats._page as before, with two
    things added (break-test 9: the minutes cap covered only asking, so a step timeout
    could kill a run in the middle of its fetches and lose what it had landed):

      - BEFORE each fetch, the clock: past `deadline` (time.monotonic()) nothing is sent
        and TimeUp is raised, so the stage stops between pages and lands what it read;
      - AFTER each, one line in `log`: {host, status, seconds} - the host only, never the
        page or its words - which is what the reach check reports, and how the summary
        says which hosts turned GitHub's network away.

    The fetch itself is the crawler's own: robots.txt at every hop, our crawler's name,
    a refusal raised as it always was. Nothing here retries or goes round anything."""
    real = ats._page

    def guarded(url, *a, **kw):
        if time.monotonic() >= deadline:
            raise TimeUp(f"the run's minutes were up before {host_of(url) or 'a page'} was asked")
        t0, status = time.monotonic(), "ok"
        try:
            return real(url, *a, **kw)
        except Exception as exc:                            # noqa: BLE001 - said, and raised as it was
            status = read_page._status_of(exc)[0]
            raise
        finally:
            log.append({"host": host_of(url), "status": status, "seconds": round(time.monotonic() - t0, 2)})
    ats._page = guarded
    try:
        yield log
    finally:
        ats._page = real


def hosts(log: list) -> list[dict]:
    """The fetch log by host: fetches, each status's count, seconds in all and the
    slowest, the refused first, then the slowest."""
    by: dict = {}
    for f in log:
        h = by.setdefault(f.get("host") or "(no host)", {"host": f.get("host") or "(no host)", "fetches": 0,
                                                          "statuses": {}, "seconds": 0.0, "slowest": 0.0})
        h["fetches"] += 1
        h["statuses"][f["status"]] = h["statuses"].get(f["status"], 0) + 1
        h["seconds"] = round(h["seconds"] + float(f.get("seconds") or 0), 2)
        h["slowest"] = max(h["slowest"], float(f.get("seconds") or 0))
    return sorted(by.values(), key=lambda h: (set(h["statuses"]) <= {"ok"}, -h["slowest"], h["host"]))


# ---------------------------------------------------------------- the tries file

SECTIONS = ("facts", "dates", "cards", "floors")
OUTCOMES = ("landed", "held", "read", "nothing", "refused", "thin", "not_html", "unusable",
            "too_long", "voided", "unread", "no_website")
REST_DAYS = 28                 # a refused site, an unchanged page, a conference that gave nothing
TRIES_NOTE = ("The weekly conference scrub's own bookkeeping (scripts/scrub_common.py): which "
              "conference or company each stage tried, when, with what outcome, which hosts refused "
              "our crawler, and until when it rests. Never page text, never a person's name.")
ENTRY_KEYS = {"tried", "outcome", "rest_until", "refused", "digest", "counts"}
_KEY = re.compile(r"^[\w .&'()/:+#,!-]{1,120}$")
_HOST = re.compile(r"^[a-z0-9][a-z0-9.-]{0,252}$")
_DIGEST = re.compile(r"^[0-9a-f]{8,64}$")
_COUNT = re.compile(r"^[a-z_]{1,30}$")
_STATUS = re.compile(r"^(?:" + "|".join(read_page.STATUSES) + r"|http_\d{3})$")
MAX_REFUSED = 10


def empty_tries() -> dict:
    return {"note": TRIES_NOTE, "last_run": None, **{s: {} for s in SECTIONS}}


def _is_day(s) -> bool:
    try:
        dt.date.fromisoformat(str(s))
        return len(str(s)) == 10
    except ValueError:
        return False


def tries_problems(doc) -> list[str]:
    """Everything in `doc` that is not the tries file's own shape. An allow-list: a key,
    a field or a value it does not know is a problem, so no page's words can ride in."""
    out: list[str] = []
    if not isinstance(doc, dict):
        return ["the tries file is not an object"]
    for k in doc:
        if k not in ("note", "last_run", *SECTIONS):
            out.append(f"unknown top-level key {k!r}")
    if doc.get("note") not in (None, TRIES_NOTE):
        out.append("the note is not the file's own")
    lr = doc.get("last_run")
    if lr is not None:
        if not (isinstance(lr, dict) and set(lr) <= {"on", "dry_run"} and _is_day(lr.get("on"))
                and isinstance(lr.get("dry_run"), bool)):
            out.append(f"last_run is not {{on: a day, dry_run: true|false}}: {str(lr)[:80]}")
    for s in SECTIONS:
        sec = doc.get(s, {})
        if not isinstance(sec, dict):
            out.append(f"{s} is not an object")
            continue
        for key, e in sec.items():
            where = f"{s}[{str(key)[:40]!r}]"
            if not (isinstance(key, str) and _KEY.match(key)) or screen_problem(key):
                out.append(f"{where}: the key is not a tag, a floor or a company key")
            if not isinstance(e, dict) or not set(e) <= ENTRY_KEYS:
                out.append(f"{where}: fields {sorted(set(e) - ENTRY_KEYS) if isinstance(e, dict) else e!r} "
                           f"are not the file's own")
                continue
            if not _is_day(e.get("tried")):
                out.append(f"{where}: tried is not a day")
            if e.get("outcome") not in OUTCOMES:
                out.append(f"{where}: outcome {str(e.get('outcome'))[:30]!r} is not one of {OUTCOMES}")
            if "rest_until" in e and not _is_day(e["rest_until"]):
                out.append(f"{where}: rest_until is not a day")
            if "digest" in e and not (isinstance(e["digest"], str) and _DIGEST.match(e["digest"])):
                out.append(f"{where}: digest is not a hex digest")
            ref = e.get("refused", [])
            if not isinstance(ref, list) or len(ref) > MAX_REFUSED or not all(
                    isinstance(r, dict) and set(r) == {"host", "status"} and isinstance(r["host"], str)
                    and _HOST.match(r["host"]) and isinstance(r["status"], str) and _STATUS.match(r["status"])
                    for r in ref):
                out.append(f"{where}: refused is not a short list of {{host, status}}")
            cnt = e.get("counts", {})
            if not isinstance(cnt, dict) or not all(
                    isinstance(k, str) and _COUNT.match(k) and isinstance(v, int) and not isinstance(v, bool)
                    and v >= 0 for k, v in cnt.items()):
                out.append(f"{where}: counts is not {{code: whole number}}")
    return out


def read_tries(path: pathlib.Path | None = None) -> dict:
    """The tries file, every section present. A missing file is an empty one."""
    path = path or TRIES
    try:
        doc = json.loads(path.read_text())
    except FileNotFoundError:
        return empty_tries()
    out = empty_tries()
    out.update({k: v for k, v in doc.items() if k in out})
    return out


def write_tries(doc: dict, path: pathlib.Path | None = None) -> None:
    """Write the tries file, atomically, or raise ValueError and write nothing."""
    path = path or TRIES
    doc = {**doc, "note": TRIES_NOTE}
    bad = tries_problems(doc)
    if bad:
        raise ValueError("the tries file was not written: " + "; ".join(bad[:5]))
    text = json.dumps(doc, indent=1, ensure_ascii=False, sort_keys=True) + "\n"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(text)
    json.loads(tmp.read_text())                     # it parses or nothing moves
    tmp.replace(path)


def stamp(doc: dict, section: str, key: str, today: dt.date, outcome: str, *, rest_days: int = 0,
          refused=(), digest: str | None = None, counts: dict | None = None) -> dict:
    """Record one try in `doc` (in memory; write_tries saves it). A refused host is kept
    as (host, status) only - never the page, never its words."""
    e: dict = {"tried": today.isoformat(), "outcome": outcome}
    if rest_days:
        e["rest_until"] = (today + dt.timedelta(days=rest_days)).isoformat()
    hosts = []
    for host, status in refused:
        h = {"host": str(host).lower()[:253], "status": str(status)}
        if h not in hosts:
            hosts.append(h)
    if hosts:
        e["refused"] = hosts[:MAX_REFUSED]
    if digest:
        e["digest"] = digest
    if counts:
        e["counts"] = {k: int(v) for k, v in counts.items()}
    doc.setdefault(section, {})[key] = e
    return e


def resting(doc: dict, section: str, key: str, today: dt.date) -> bool:
    """Is `key` resting in `section` today (a rest_until still ahead)?"""
    e = (doc.get(section) or {}).get(key) or {}
    try:
        return dt.date.fromisoformat(str(e.get("rest_until"))) > today
    except ValueError:
        return False


def stamp_run(doc: dict, today: dt.date, dry_run: bool) -> None:
    """The last run's day, in the tree itself: the due check reads this on a shallow
    checkout, where git history is one commit deep (break-test 2)."""
    doc["last_run"] = {"on": today.isoformat(), "dry_run": bool(dry_run)}


# ---------------------------------------------------------------- what the scrub writes

# EVERY FILE THE SCRUB WRITES, as globs under data/ (its stages, the door, intake and
# llm.py's spend log). The repository is public: the selftest's privacy check runs the
# scrub over a fixture holding an address, a phone number, a person's name and a page's
# words, and fails on any of them found in any of these afterwards. A stage that writes
# a new file adds it here.
WRITES = ("agent_proposals.json", "exhibitors_*.json", "conference_intake/reads/*.json",
          "conference_intake/govtech_candidates.json", "suppliers.json", "companies.json",
          "conference_facts.json", "conferences.json", "conference_date_report.json",
          "conference_dates_medium.json", TRIES.name,
          "llm_log.jsonl")


def written(root: pathlib.Path) -> list[pathlib.Path]:
    """The files under `root` (a data folder) that WRITES names, sorted, each once."""
    out: list[pathlib.Path] = []
    for g in WRITES:
        out += [p for p in sorted(pathlib.Path(root).glob(g)) if p.is_file() and p not in out]
    return out


# ---------------------------------------------------------------- the summary's screens

SAMPLE = 0.05                  # of what landed, for the owner to read (his 2026-10-09 ruling)
WITHHELD = "[a line was withheld here: it carried an e-mail address or a phone number]"


def sample(items: list, today: dt.date | str, share: float = SAMPLE) -> list:
    """His 5% sample of what landed: at least one when anything landed, the same pick for
    the same day (seeded by the date, so a re-run shows the same rows), in list order."""
    items = list(items)
    if not items:
        return []
    k = min(len(items), max(1, math.ceil(len(items) * share)))
    picked = set(random.Random(f"conference-scrub {today}").sample(range(len(items)), k))
    return [x for i, x in enumerate(items) if i in picked]


def screen_problem(text) -> str:
    """What makes `text` unfit for a public log, or "": somebody's e-mail address, or a
    phone number (review_roles' patterns: ten digits however written, or an
    international number)."""
    t = str(text or "")
    if privacy.addresses(t):
        return "an e-mail address"
    if rr._PHONE.search(t) or rr._INTL_PHONE.search(t):
        return "a phone number"
    return ""


def screen(text: str) -> str:
    """`text` with every line that carries an address or a phone number replaced by
    WITHHELD. For the summary, the commit message and anything printed to a public log."""
    return "\n".join(WITHHELD if screen_problem(line) else line for line in str(text or "").split("\n"))
