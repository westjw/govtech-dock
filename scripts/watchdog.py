#!/usr/bin/env python3
"""Is the board still being built, and does it still say true things?

    python3 scripts/watchdog.py            # exit 1 if something is wrong
    python3 scripts/watchdog.py --json

The nightly job can stop in a way nobody notices. A failed workflow sends
GitHub's own email; a workflow that succeeds while doing nothing sends
NOTHING, and the site keeps serving yesterday's board with today's confidence.
So does a cron that silently stopped firing, a step whose `continue-on-error`
swallowed the reason, and a token that expired.

The public page carries the build date, which is the honest thing to do and is
also the thing nobody re-reads. This is the second reading: a separate job, on
its own schedule, that asks whether the first one actually ran - and it is a
SEPARATE JOB on purpose, because a check that lives inside the pipeline it
watches goes quiet at exactly the moment it is needed.

WHAT IT CHECKS, and each one is a way this has actually gone wrong or could:

  - the board is not stale. Two missed nights is a fault, not a blip.
  - the snapshot for the last run exists. build_board writing board.json and
    failing before the history snapshot would leave the audit trail with a
    hole nobody would find later.
  - the board is not suspiciously empty. A crawl that answers for every
    company and reads nothing still writes a valid file, and every card on
    the public site would say "no roles" - the false absence this project
    exists to refuse, published at once about two thousand companies.
  - coverage has not collapsed. If `structured` halves overnight, something
    broke in discovery rather than 140 companies deleting their job boards.
  - meta.json's dates agree with the history directory.
  - the last deploy went out. Everything above reads data/ in the repo, so a
    Cloudflare build that failed left an old site live with a good board
    sitting unpublished - and GitHub emails nobody about a failed check from
    an app (launch audit, 2026-10-06). See deploy_faults().
  - the daily role review still reaches main. It ran only after a refresh
    that succeeded until 2026-12-31 (now after one that failed too, never a
    cancelled one, which a timeout is), and a refresh that went red after its
    data commit left the day's roles on main with no review and nobody told.
    See role_review_faults().
  - the weekly conference scrub still reaches main, once it runs on its own.
    Written and asleep until its workflow has an automatic trigger: a button
    nobody presses is not a scrub that stopped. See scrub_faults().
  - the self-test is green on main. The nightly runs the whole suite before
    it reads a board, and a red run on a bot's push mails nobody: two nights
    were lost that way on 2026-12-13 and 12-14. See selftest_faults().
  - the board is not a crawl cycle behind main's hand-edited data. A data
    commit reaches the site only when a crawl or a redraw draws it. See
    undrawn_faults().
  - one vendor's boards have not all gone dark. Every iCIMS and Jibe board
    failed for six nights from 2026-12-18 and nothing said a whole vendor
    was down. See vendor_outage_faults().
  - the crawler's key directory is not about to expire (Web Bot Auth). Its
    signature is good for a year; from 45 days out this says so every night,
    so the owner re-signs it long before Cloudflare stops trusting it. See
    bot_directory_faults().

  - the two weekly sweeps still run: discovery (Sundays) and the link check
    (Wednesdays). A cancelled or displaced run sends no mail at all. See
    weekly_sweep_faults().

It asserts nothing about whether the numbers are GOOD. A quiet week is a quiet
week. It only reports the shapes that mean the machinery stopped.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import sys
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

# Two nights. One missed run is a slow crawl, a GitHub incident, or a rerun
# that took longer than a day - reporting that as a fault trains somebody to
# ignore this. Two is the machinery.
STALE_DAYS = 2

# A board that has lost more than this share of its postings in one run did not
# have a quiet day. The largest real single-day fall on file is 149 of ~4,450,
# about 3%; 40% is far outside anything a market does and well inside what a
# broken fetcher does.
CLIFF = 0.40


# The check run Cloudflare Pages posts on every commit it builds.
DEPLOY_CHECK = "Cloudflare Pages"
# A build normally takes a few minutes. One still running after this is stuck.
DEPLOY_GRACE = dt.timedelta(hours=2)
# How far back to look for the newest commit Pages has answered for. Ten was
# a day and a half of bot commits; an outage longer than that turned into a
# soft note and closed the issue (fifth review, 2026-10-08).
DEPLOY_LOOKBACK = 50
# Pages posts its check run when a build FINISHES, a minute or two after the
# push. A commit made hours before it was pushed looks long unbuilt during
# that minute, so an unbuilt-push fault is asked again after this long and
# stands only if the build still has not appeared.
DEPLOY_RECHECK = 180


def _github(token: str):
    def fetch(path: str):
        req = urllib.request.Request(
            "https://api.github.com" + path,
            headers={"Authorization": f"Bearer {token}",
                     "Accept": "application/vnd.github+json",
                     "User-Agent": "govtech-dock-watchdog"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    return fetch


def _when(stamp: str | None) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat((stamp or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def deploy_faults(env=None, fetch=None, now=None, sleep=None) -> list[tuple[str, str, bool]]:
    """deploy_status, asked twice when it finds an unbuilt push: once, and
    again DEPLOY_RECHECK seconds later, so a push caught mid-build is not
    reported as one Pages never picked up."""
    first = deploy_status(env, fetch, now)
    if not (first and first[0][2] and "never picked up" in first[0][0]):
        return first
    (sleep or time.sleep)(DEPLOY_RECHECK)
    later = (now + dt.timedelta(seconds=DEPLOY_RECHECK)) if now else None
    return deploy_status(env, fetch, later)


def deploy_status(env=None, fetch=None, now=None) -> list[tuple[str, str, bool]]:
    """Did the newest deploy Cloudflare Pages attempted actually go out?

    Walks main's newest commits for the newest one carrying a Cloudflare
    Pages check run. Success is fine. Failed, cancelled or timed out is a
    HARD fault: the site is serving an older build than the repo holds, and
    the staleness banner will not say so for two days. Still running past
    DEPLOY_GRACE is hard too. Still running inside it is a build in
    progress, so the commit before it is judged instead.

    Only in GitHub Actions (GITHUB_TOKEN and GITHUB_REPOSITORY set); a
    local run has nothing to ask. A failed question - the API down, a token
    without `checks: read` - is SOFT: a watchdog that opens an issue because
    GitHub hiccuped is a watchdog people learn to ignore.
    """
    env = os.environ if env is None else env
    token, repo = env.get("GITHUB_TOKEN"), env.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return []
    fetch = fetch or _github(token)
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        commits = fetch(f"/repos/{repo}/commits?sha=main&per_page={DEPLOY_LOOKBACK}")
        # UNBUILT PUSHES. Pages builds the tip of every push within a minute
        # (400 commits checked, 2026-10-08); only the middle commits of a
        # multi-commit push go unbuilt, and that push's own build starts AFTER
        # them. So a commit made after the newest Pages build started, and
        # still unbuilt past the grace, belongs to a push Pages never picked up
        # - an app that lost the repo, deploys switched off - and an older
        # success must not read as a live site. Not just the tip: the 13:00
        # news sweep usually leaves a young tip at the 15:00 run, and skipping
        # it walked straight back to the last good build (third and fourth
        # reviews, 2026-10-08).
        unbuilt: list[tuple[str, dt.datetime]] = []

        def never_built(started_at):
            start = _when(started_at)
            late = [(sha, at) for sha, at in unbuilt
                    if start and at > start and now - at > DEPLOY_GRACE]
            if not late:
                return None
            sha, at = late[-1]
            return [(f"Cloudflare Pages never picked up main at {sha[:7]}",
                     f"committed {at:%Y-%m-%d %H:%M} UTC, after the last Pages build "
                     f"started, and still unbuilt - so the public site is an older "
                     f"build than the repo holds", True)]

        for c in commits:
            sha = c["sha"]
            runs = fetch(f"/repos/{repo}/commits/{sha}/check-runs"
                         f"?check_name={urllib.request.quote(DEPLOY_CHECK)}")
            runs = sorted(runs.get("check_runs") or [],
                          key=lambda r: r.get("started_at") or "", reverse=True)
            if not runs:
                at = _when((c.get("commit") or {}).get("committer", {}).get("date"))
                if at:
                    unbuilt.append((sha, at))
                continue
            run = runs[0]
            stopped = never_built(run.get("started_at"))
            if stopped:
                return stopped
            if run.get("status") != "completed":
                started = _when(run.get("started_at"))
                if started and now - started > DEPLOY_GRACE:
                    return [(f"the deploy of {sha[:7]} has been running since "
                             f"{run.get('started_at')}",
                             "a Pages build takes minutes; this one is stuck, and "
                             "the site is still serving the build before it", True)]
                continue
            if run.get("conclusion") == "success":
                return []
            return [(f"the last deploy failed ({run.get('conclusion')}) on {sha[:7]}",
                     f"Cloudflare Pages did not publish main as of "
                     f"{run.get('completed_at')}, so the public site is an older "
                     f"build than the repo holds. {run.get('html_url') or ''}".strip(),
                     True)]
        # NOTHING BUILT IN THE WHOLE LOOKBACK. If the newest unbuilt commit
        # is past the grace, Pages has stopped: hard, not a note that lets the
        # issue close as recovered.
        old = [(sha, at) for sha, at in unbuilt if now - at > DEPLOY_GRACE]
        if old:
            sha, at = old[0]
            return [(f"Cloudflare Pages never picked up main at {sha[:7]}",
                     f"no Pages build on any of main's last {len(commits)} commits, and "
                     f"this one was committed {at:%Y-%m-%d %H:%M} UTC", True)]
        return [(f"no Cloudflare Pages result on the last {DEPLOY_LOOKBACK} commits",
                 "either builds are being skipped or the Pages app stopped "
                 "reporting to GitHub", False)]
    except Exception as e:                       # noqa: BLE001 - see docstring
        return [("could not ask GitHub whether the last deploy went out",
                 f"{type(e).__name__}: {e}", False)]


# THE DAILY ROLE REVIEW (.github/workflows/role-review.yml) runs after a nightly
# refresh that succeeded or failed (since 2026-12-31; never after a cancelled one, and a
# refresh past its timeout ends cancelled). Three days with no review on main is the machinery, not a
# blip: one or two red refreshes in a row are the next night's review's to catch up
# (it reads the oldest openings first).
ROLE_REVIEW_DAYS = 3
ROLE_REVIEW_WORKFLOW = ".github/workflows/role-review.yml"
# The review's own commit, as review_roles.main writes it ("Role review 2026-12-09: 12
# read, 3 off ..."). An allow-list of that one shape: never its dry run's ("Role review
# <date> (dry run): ..."), which reads nothing onto the board, nor the keep-bill step's
# ("Role review <date>: not committed; ..."), which means the review failed.
ROLE_REVIEW_COMMIT = re.compile(r"^Role review \d{4}-\d{2}-\d{2}: \d+ read\b")
# Pages of 100 of main's commits asked for (125 were made on main's busiest day so far).
ROLE_REVIEW_PAGES = 10


def role_review_faults(env=None, fetch=None, now=None, root=None) -> list[tuple[str, str, bool]]:
    """No role review has reached main in ROLE_REVIEW_DAYS days (pre-push review, 2026-12-08).

    role-review.yml followed only a refresh that concluded success until 2026-12-31 (now
    one that failed too; never a cancelled one). 6 of the 30 refreshes before 2026-12-08 went red, every one in a step AFTER its data
    commit: that day's roles were on main, no review ran, and nothing said so, which is
    the silence the review was moved to GitHub to end (owner, 2026-12-08: "fix please.
    move the review to github"). So this asks GitHub whether a commit of the review's
    own (ROLE_REVIEW_COMMIT) reached main in the last three days. Three nights with
    nothing new to read would also show here, and a board with no new role in three
    days is worth a look too.

    ONLY ONCE role-review.yml IS ON MAIN (this job checks main out), and only once it
    has been there the whole window: the window starts at the oldest commit on main that
    touched it, so a review that has not had three nights yet is not called stopped.

    Only in GitHub Actions (GITHUB_TOKEN and GITHUB_REPOSITORY set), like
    deploy_status. A failed question is SOFT and says "could not ask GitHub", which
    watchdog.yml reads as "leave any open issue open"."""
    env = os.environ if env is None else env
    root = ROOT if root is None else pathlib.Path(root)
    if not (root / ROLE_REVIEW_WORKFLOW).exists():
        return []
    token, repo = env.get("GITHUB_TOKEN"), env.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return []
    fetch = fetch or _github(token)
    now = now or dt.datetime.now(dt.timezone.utc)
    since = now - dt.timedelta(days=ROLE_REVIEW_DAYS)
    try:
        page, full = 0, True
        while full and page < ROLE_REVIEW_PAGES:
            page += 1
            commits = fetch(f"/repos/{repo}/commits?sha=main&since={since:%Y-%m-%dT%H:%M:%SZ}"
                            f"&per_page=100&page={page}")
            if any(ROLE_REVIEW_COMMIT.match(str((c.get("commit") or {}).get("message") or ""))
                   for c in commits):
                return []
            full = len(commits) >= 100
        if full:
            return [("could not ask GitHub whether the role review ran",
                     f"main has more than {ROLE_REVIEW_PAGES * 100} commits in {ROLE_REVIEW_DAYS} days and "
                     f"no role review among them; read the role-review runs in Actions", False)]
        touched = fetch(f"/repos/{repo}/commits?sha=main&per_page=100"
                        f"&path={urllib.request.quote(ROLE_REVIEW_WORKFLOW)}")
        dates = [d for d in (_when(((c.get("commit") or {}).get("committer") or {}).get("date"))
                             for c in touched) if d]
        if len(touched) < 100 and (not dates or min(dates) > since):
            return []
        return [(f"no role review has reached main in {ROLE_REVIEW_DAYS} days",
                 "role-review.yml reads each night's new roles after a nightly refresh that succeeded "
                 "or failed. No commit of its own (\"Role review <date>: N read ...\") is on main since "
                 f"{since:%Y-%m-%d %H:%M} UTC: the refreshes were cancelled or ran out of time (a "
                 "refresh past its timeout ends cancelled and starts no review, though its roles may "
                 "have reached main), the review itself failed every night (its runs in Actions say "
                 "why: no key, the API refusing, main's self-test failing), or it was switched off. "
                 "Roles are going unread; run it by hand from Actions (role-review, Run workflow)", True)]
    except Exception as e:                       # noqa: BLE001 - see docstring
        return [("could not ask GitHub whether the role review ran", f"{type(e).__name__}: {e}", False)]


# THE WEEKLY CONFERENCE SCRUB (.github/workflows/conference-scrub.yml, round 5 of its move to
# GitHub Actions, 2026-12-17). Nine days, a week and two: one Sunday that failed is the next
# due day's to catch up (it runs Sunday to Wednesday), two in a row is the machinery.
SCRUB_DAYS = 9
SCRUB_WORKFLOW = ".github/workflows/conference-scrub.yml"
# The scrub's own commit, as conference_scrub.commit_message writes a live run's ("Weekly
# conference scrub 2099-01-04: 12 floor name(s) read, ..."). An allow-list of that one
# shape: never a dry run's ("... (dry run): its spend log only"), the keep-bill step's
# ("...: not committed; its spend log only") or a step that stopped before its message.
SCRUB_COMMIT = re.compile(r"^Weekly conference scrub \d{4}-\d{2}-\d{2}: \d+ floor name\(s\) read\b")
SCRUB_PAGES = 10


def scrub_triggers(root=None) -> list[str]:
    """The scrub workflow's triggers other than the button (workflow_dispatch), read off
    its `on:` block: [] while it is a button and nothing else, as the owner was promised
    until he says go."""
    root = ROOT if root is None else pathlib.Path(root)
    try:
        text = (root / SCRUB_WORKFLOW).read_text()
    except OSError:
        return []
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        m = re.match(r"^(?:on|['\"]on['\"]|true):\s*(.*?)\s*(?:#.*)?$", ln)
        if not m:
            continue
        inline = m.group(1)
        if inline:
            names = re.findall(r"[A-Za-z_]+", inline)
        else:
            names = []
            for nxt in lines[i + 1:]:
                if nxt.strip() == "" or nxt.lstrip().startswith("#"):
                    continue
                if not nxt.startswith((" ", "\t")):
                    break
                k = re.match(r"^(\s+)([A-Za-z_]+)\s*:", nxt)
                if k and len(k.group(1)) <= 2:
                    names.append(k.group(2))
        return sorted(set(names) - {"workflow_dispatch"})
    return []


def scrub_faults(env=None, fetch=None, now=None, root=None) -> list[tuple[str, str, bool]]:
    """No weekly conference scrub has reached main in SCRUB_DAYS days.

    ASLEEP UNTIL THE SCRUB RUNS ON ITS OWN: while its workflow is a button and nothing
    else (scrub_triggers() empty) this says nothing and asks nothing, so it can be on main
    before the owner says go (he was promised he sees the scrub before it runs). Once a
    trigger is there it asks GitHub, as role_review_faults does, whether a live run's own
    commit (SCRUB_COMMIT) reached main in the window. And only once the workflow has been
    as it is the whole window: a commit to it inside the window (the trigger being added)
    starts the clock again.

    Only in GitHub Actions (GITHUB_TOKEN and GITHUB_REPOSITORY set). A failed question is
    SOFT and says "could not ask GitHub", which watchdog.yml reads as "leave any open issue
    open"."""
    if not scrub_triggers(root):
        return []
    env = os.environ if env is None else env
    token, repo = env.get("GITHUB_TOKEN"), env.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return []
    fetch = fetch or _github(token)
    now = now or dt.datetime.now(dt.timezone.utc)
    since = now - dt.timedelta(days=SCRUB_DAYS)
    try:
        page, full = 0, True
        while full and page < SCRUB_PAGES:
            page += 1
            commits = fetch(f"/repos/{repo}/commits?sha=main&since={since:%Y-%m-%dT%H:%M:%SZ}"
                            f"&per_page=100&page={page}")
            if any(SCRUB_COMMIT.match(str((c.get("commit") or {}).get("message") or "")) for c in commits):
                return []
            full = len(commits) >= 100
        if full:
            return [("could not ask GitHub whether the conference scrub ran",
                     f"main has more than {SCRUB_PAGES * 100} commits in {SCRUB_DAYS} days and no scrub "
                     f"among them; read the conference-scrub runs in Actions", False)]
        touched = fetch(f"/repos/{repo}/commits?sha=main&per_page=100&since={since:%Y-%m-%dT%H:%M:%SZ}"
                        f"&path={urllib.request.quote(SCRUB_WORKFLOW)}")
        if touched:
            return []
        return [(f"no weekly conference scrub has reached main in {SCRUB_DAYS} days",
                 "conference-scrub.yml runs on its own now, and no live run's commit (\"Weekly conference "
                 f"scrub <date>: N floor name(s) read ...\") is on main since {since:%Y-%m-%d %H:%M} UTC: "
                 "its runs failed (they say why in Actions: no key, the API refusing, a door's alarm), "
                 "it was not due (the tries file's last_run), or it was switched off. Conference floors, "
                 "dates and facts are going unread", True)]
    except Exception as e:                       # noqa: BLE001 - see docstring
        return [("could not ask GitHub whether the conference scrub ran", f"{type(e).__name__}: {e}", False)]


# THE SELF-TEST IS RED ON MAIN (2026-12-24). selftest.yml runs the whole suite on every
# push to main, and a red run on a bot's or the Mac's push mails nobody. The nightly
# refresh runs the same suite before it reads a single board, so it stops on the same
# check: on 2026-12-13 and 12-14 a fixture with a hard-coded date had aged out, the push
# self-test had been red for a day and a half (runs of 12-13 11:55Z and 12:39Z and 12-14
# 12:40Z), and two nights had no refresh, no snapshot and no digest before anyone knew.
SELFTEST_WORKFLOW = "selftest.yml"
# How many of main's newest runs to read for one that FINISHED. selftest.yml cancels a
# run when a newer push arrives, and a session pushes in bursts, so most are cancelled.
SELFTEST_RUNS = 30
# Conclusions that are an answer. Cancelled, skipped and neutral are not: no suite ran.
_RED = ("failure", "timed_out", "startup_failure")


def selftest_faults(env=None, fetch=None, root=None) -> list[tuple[str, str, bool]]:
    """The newest self-test run on main that finished is red.

    Asks GitHub for selftest.yml's newest runs on main and judges the newest one that
    ran to an answer: success is fine, a failure is a HARD fault naming the run and its
    commit, so the owner hears before the nightly stops on the same check. A run still
    going, or cancelled by a newer push, is passed over for the one before it.

    Only in GitHub Actions (GITHUB_TOKEN and GITHUB_REPOSITORY set; the workflow needs
    `actions: read`). A failed question is SOFT and says "could not ask GitHub", which
    watchdog.yml reads as "leave any open issue open"."""
    env = os.environ if env is None else env
    root = ROOT if root is None else pathlib.Path(root)
    if not (root / ".github" / "workflows" / SELFTEST_WORKFLOW).exists():
        return []
    token, repo = env.get("GITHUB_TOKEN"), env.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return []
    fetch = fetch or _github(token)
    try:
        got = fetch(f"/repos/{repo}/actions/workflows/{SELFTEST_WORKFLOW}/runs"
                    f"?branch=main&per_page={SELFTEST_RUNS}")
        runs = sorted((got or {}).get("workflow_runs") or [],
                      key=lambda r: r.get("created_at") or "", reverse=True)
        for r in runs:
            if r.get("status") != "completed":
                continue
            if r.get("conclusion") == "success":
                return []
            if r.get("conclusion") in _RED:
                sha = str(r.get("head_sha") or "")[:7]
                return [(f"the self-test is red on main ({r.get('conclusion')}, at {sha})",
                         f"selftest.yml's newest finished run on main, of {r.get('created_at')}, "
                         f"did not pass, and a red run on a bot's push mails nobody. The nightly "
                         f"refresh runs the same suite before it reads a board and will stop on "
                         f"the same check: no crawl, no snapshot, no digest (two nights were lost "
                         f"that way on 2026-12-13 and 12-14, to a fixture whose date had aged "
                         f"out). Read the failing check: {r.get('html_url') or 'the run in Actions'}",
                         True)]
        return [(f"no self-test run has finished on main's last {len(runs)} runs",
                 "every one was cancelled by a newer push, skipped, or is still running, so "
                 "nothing says whether the suite the nightly runs first is green", False)]
    except Exception as e:                       # noqa: BLE001 - see docstring
        return [("could not ask GitHub whether the self-test is green", f"{type(e).__name__}: {e}", False)]


# THE BOARD IS BEHIND MAIN'S DATA (2026-12-24). data/board.json is drawn by the nightly
# crawl and by a redraw (quick_rebuild.py --write: the role review, the conference scrub,
# the desk's publish). A data commit made by hand between them is not on the board, or
# the site, until one of those runs. On 2026-12-24 at 08:00Z the live site was the board
# redrawn 12-23 20:36Z with ten input commits after it: 26 companies merged away or
# removed still showed (18 postings), 98 hand captures taken down still listed, ten
# corrected websites were the wrong ones, and 614 conference tags put on hold were live.
#
# WHY THIS ASKS GITHUB FOR DATES AND DOES NOT RUN `quick_rebuild.py --check`. That is the
# exact question, and it cannot be asked from here: this job installs nothing, and
# quick_rebuild imports the crawler (build_board, ats, requests). It is also red by
# design for part of most days: every news sweep (four a day) moves `news_checked_on`,
# which only the next crawl draws - 612 of the 818 organizations that differed on
# 2026-12-24 differed in that field. So this measures the part a person must act on: a
# file people and their sessions edit, committed after the board was last drawn, and
# still undrawn a whole crawl cycle later. It is a floor, not the cure: the half day
# between a hand commit and the next crawl is not a fault here (see DRAWN_GRACE).
DRAWN_PATHS = ("data/board.json", "data/detail")
# The redraw's inputs that are edited by hand (quick_rebuild.inputs_hash reads more:
# news.json, link_health.json and the rest are swept by jobs and drawn by the crawl).
DRAWN_INPUTS = ("data/companies.json", "data/manual.json", "data/conferences.json",
                "data/scope_decisions.json", "data/scope_profiles.json", "data/claims.json")
# One crawl cycle and its lateness. From 9 to 23 December 2026 the nightly committed its
# board between 12:29Z and 02:56Z the next day, so at this job's 15:00Z a data commit made
# just after yesterday's board can be 24 hours old with tonight's board still to come.
# Replayed over main at 15:00Z for 25 November to 24 December, the oldest undrawn commit
# was 17.5 hours old (24 December, the day above) and no healthy day came near 30. Past
# 30, a night's crawl did not commit and the edit is still not on the site.
#
# IT HAS NEVER FIRED ON REPLAY, AND THAT IS ITS LIMIT, SAID PLAINLY (blind review,
# 2026-12-24). Over those thirty days it raised nothing: not on the morning described
# above, and not on 12-13 or 12-14, when no crawl ran, because the role review, the scrub
# or the desk redrew the board inside the grace. So it guards one case only, a board no
# job has drawn for more than a day, and the hours between a hand commit and the next
# redraw are guarded by nothing but the written rule (a hand data commit ends with
# `quick_rebuild.py --write`). The cures for that are a decision, filed as
# co-hand-data-commit-not-on-site-until-next-redraw in the open-problems register.
# The value is pinned by the check (31 hours is a fault, 29 is not): moved to a week it
# would say nothing, ever, and still look like a guard.
DRAWN_GRACE = dt.timedelta(hours=30)


def undrawn_faults(env=None, fetch=None, now=None) -> list[tuple[str, str, bool]]:
    """Main's data has been ahead of the board for more than a crawl cycle.

    The board was last drawn at the newest commit to data/board.json or data/detail.
    A commit to one of DRAWN_INPUTS after that, older than DRAWN_GRACE, is a HARD fault
    naming the files and how long: nothing has drawn it, and the site still shows what
    it changed. (A commit that landed while a crawl was running, before the crawl's own
    commit, is not seen: the next cycle draws it.)

    Only in GitHub Actions. A failed question is SOFT and says "could not ask GitHub"."""
    env = os.environ if env is None else env
    token, repo = env.get("GITHUB_TOKEN"), env.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return []
    fetch = fetch or _github(token)
    now = now or dt.datetime.now(dt.timezone.utc)

    def stamp(c) -> dt.datetime | None:
        return _when((((c or {}).get("commit") or {}).get("committer") or {}).get("date"))
    try:
        drawn = None
        for p in DRAWN_PATHS:
            for c in fetch(f"/repos/{repo}/commits?sha=main&per_page=1&path={urllib.request.quote(p)}"):
                at = stamp(c)
                if at and (drawn is None or at > drawn):
                    drawn = at
        if drawn is None:
            return [("could not ask GitHub when the board was last drawn",
                     "no commit to data/board.json came back", False)]
        behind = []
        for p in DRAWN_INPUTS:
            cs = fetch(f"/repos/{repo}/commits?sha=main&per_page=100&since={drawn:%Y-%m-%dT%H:%M:%SZ}"
                       f"&path={urllib.request.quote(p)}")
            # strictly after: the crawl's own commit carries companies.json too
            dates = [d for d in (stamp(c) for c in cs) if d and d > drawn]
            if dates:
                behind.append((min(dates), p, len(dates)))
        late = sorted(b for b in behind if now - b[0] > DRAWN_GRACE)
        if not late:
            return []
        hours = (now - late[0][0]).total_seconds() / 3600
        files = ", ".join(f"{p} ({n} commit{'' if n == 1 else 's'})" for _, p, n in late)
        return [(f"the board has been behind main's data for {hours:.0f} hours",
                 f"data/board.json was last drawn {drawn:%Y-%m-%d %H:%M} UTC, and since then "
                 f"{files} changed on main, first at {late[0][0]:%Y-%m-%d %H:%M} UTC. No crawl "
                 f"or redraw has reached main since, so the site still shows what those "
                 f"commits changed (a company merged away, a capture taken down, a corrected "
                 f"website). Run `python3 scripts/quick_rebuild.py --write` and push it (no "
                 f"network, no model), and see why the nightly did not commit a board", True)]
    except Exception as e:                       # noqa: BLE001 - see docstring
        return [("could not ask GitHub whether the board is drawn from main's data",
                 f"{type(e).__name__}: {e}", False)]
# ONE VENDOR'S BOARDS ALL DARK, NIGHT AFTER NIGHT (2026-12-24). Every iCIMS board
# (12 of 12) and every Jibe board (7 of 7) failed every night from 2026-12-18: 186
# postings on the 12-17 board (Granicus 48, ViaPath 31, Ellucian 74, Quarterhill 16),
# none since, and for six nights nothing said a whole vendor was down. Each company sat
# in the desk's boards queue as one more "board unreadable", the site gate counted them
# with Rippling's on 12-18 and 12-19, and the 12-19 rescope took them into its baseline
# unnamed.
#
# COUNTED OFF THE BOARD'S OWN MARKS (organizations[].unreadable, read_failed,
# unreadable_since), never data/hiring_history: that is refresh.py's earlier read of
# the same boards, and on 2026-12-23 the board marked 7 Comeet companies unreadable
# while hiring_history showed them as normal.
#
# 80% of a type's boards, failing on at least two crawls in a row (unreadable_since
# before the board's own night): one night is a blip (Comeet's robots.txt answered 504
# on 12-12, 12-15 and 12-23 and read the next night each time). Three boards at least:
# a type with one or two boards is a company's dead board, which the desk already lists.
VENDOR_DARK_SHARE = 0.80
VENDOR_MIN_BOARDS = 3
# A FAULT FOR A WEEK, THEN A NOTE. The issue this opens is how the owner hears; a
# vendor that stays down for a reason he already knows (Gusto's seven boards have
# refused the crawler since 2026-12-18 while Cloudflare reviews the bot) would hold the
# rolling issue open with a comment every day, and a watchdog that is always red is one
# nobody reads. After seven nights it is still said every night, as a note.
VENDOR_HARD_NIGHTS = 7
# A NIGHT THE CRAWL COULD ONLY PUT A FLOOR ON IS SAID AS "SINCE AT LEAST", AND AS A NOTE
# (blind review, 2026-12-24). The first crawl to keep unreadable_since dates a board that
# was already failing from the board before it (organizations[].unreadable_since_at_least,
# build_board.since_at_least). Replayed on the 12-23 board, that made four hard faults on
# the first night, each "have not read since 2026-12-23": iCIMS (12 of 12, dark since
# 12-18), Jibe (7 of 7, 12-18), Gusto (7 of 7, 12-16 or before) and Workday (51 of 61).
# The date was a week late, the seven nights a fault lasts would have been counted from
# it, and all four were already known (the first three are rows in the open-problems
# register, Workday is workday_snapshot_faults' own fault). How long such an outage has
# run cannot be counted, so it is never a fault here: it is said every night as a note,
# worded "since at least". An outage that starts after the field exists is dated exactly
# and is a fault for its first week, as above.


# A VENDOR ALREADY FILED IS SAID AS ITS ROW, AND AS A NOTE (the owner, 2027-01-01, pasting
# the watchdog's six vendor lines: Workday and SmartRecruiters were "FAULT", though both
# were rows in the open-problems register since 12-25, each waiting on something named -
# Cloudflare's review, the owner's word, a vendor's robots.txt). An OPEN register row whose
# subject_ids hold at least VENDOR_FILED_SHARE of the dark companies is the vendor's row:
# the line names it and what it waits on (its `next`, cut at VENDOR_NEXT_CAP), and is a
# note whatever its age. A vendor with no such row, or one whose row was resolved, is
# said as before: a fault for its first week.
VENDOR_FILED_SHARE = 0.80
VENDOR_NEXT_CAP = 220
# "most say" COUNTS REASONS BY THEIR SHAPE, not their words: each Workday tenant refuses
# under its own host ("refused earlier this run: aveva.wd3.myworkdayjobs.com (HTTP 4..."),
# so counted word for word 52 boards gave 30-odd reasons of one or two each, and the line
# named one company's host as if it had refused for all (2027-01-01). The board keeps each
# reason cut at 60 characters, so two boards refused the same way end at different places
# in their host. A reason's shape is its first REASON_WORDS words, a host-shaped word (a dot
# between letters, robots.txt aside) counted as one word; one example is shown, with how
# many of the dark boards share its shape.
_HOSTLIKE = re.compile(r"(?<![\w.-])(?!robots\.txt\b)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+\.?")
REASON_WORDS = 4


def _reason_shape(w: str) -> str:
    return " ".join(_HOSTLIKE.sub("<host>", w).split()[:REASON_WORDS])


def _filed_row(dark_ids: set, problems) -> dict | None:
    """The open register row that files this dark vendor (VENDOR_FILED_SHARE of its dark
    companies among the row's subject_ids), or None. The row that covers the most wins."""
    rows = problems if isinstance(problems, list) else (problems or {}).get("problems") \
        if isinstance(problems, dict) else []
    best, best_n = None, 0
    for r in rows or []:
        if not isinstance(r, dict) or r.get("status") != "open":
            continue
        ids = {i for i in r.get("subject_ids") or [] if isinstance(i, str)}
        n = len(ids & dark_ids)
        if dark_ids and n >= len(dark_ids) * VENDOR_FILED_SHARE and n > best_n:
            best, best_n = r, n
    return best


def vendor_outage_faults(board: dict | None, problems=None) -> list[tuple[str, str, bool]]:
    """Every board type whose boards have mostly failed to read two crawls running:
    the type, how many of how many, and the first night 80% of them were dark ("since
    at least" that night, and a note, where the crawl could only put a floor on it).
    `problems` is the open-problems register (data/open_problems.json): a vendor an open
    row already files is said as that row, and as a note (_filed_row)."""
    board = board or {}
    gen = str(board.get("generated") or "")[:10]
    try:
        night = dt.date.fromisoformat(gen)
    except ValueError:
        return []
    by_type: dict[str, list] = {}
    for o in board.get("organizations") or []:
        kind = o.get("ats")
        # a company with no board has nothing to read, and a follower's board is its
        # holder's (one board is one read)
        if not isinstance(kind, str) or kind in ("unknown", "html") \
                or o.get("no_board_on_file") or o.get("shares_board_with"):
            continue
        by_type.setdefault(kind, []).append(o)
    out = []
    for kind, orgs in sorted(by_type.items()):
        if len(orgs) < VENDOR_MIN_BOARDS:
            continue
        dark = sorted(((o["unreadable_since"][:10], o) for o in orgs
                       if (o.get("unreadable") or o.get("read_failed"))
                       and isinstance(o.get("unreadable_since"), str)
                       and o["unreadable_since"][:10] < gen),
                      key=lambda pair: (pair[0], str(pair[1].get("id"))))
        need = -(-len(orgs) * 4 // 5)            # 80% of the type's boards, rounded up
        if len(dark) < need or len(dark) < len(orgs) * VENDOR_DARK_SHARE:
            continue
        first = dark[need - 1][0]                # the night the 80% was reached
        # ...or only the latest night it can have been: a board among those 80% was
        # already failing on the first board that kept the night
        floor = any(o.get("unreadable_since_at_least") for _, o in dark[:need])
        try:
            nights = (night - dt.date.fromisoformat(first)).days + 1
        except ValueError:
            continue
        why, example = {}, {}
        for _, o in dark:
            w = str(o.get("unreadable") or o.get("read_failed"))
            k = _reason_shape(w)
            why[k] = why.get(k, 0) + 1
            example.setdefault(k, w)
        top = max(why, key=why.get)
        said = f"{why[top]} of {len(dark)} say: {example[top]}"
        names = ", ".join(str(o.get("name") or o.get("id")) for _, o in dark[:4])
        hard = nights <= VENDOR_HARD_NIGHTS and not floor
        row = _filed_row({str(o.get("id")) for _, o in dark}, problems)
        if row is not None:
            waits = " ".join(str(row.get("next") or "").split())
            if len(waits) > VENDOR_NEXT_CAP:
                waits = waits[:VENDOR_NEXT_CAP].rsplit(" ", 1)[0] + " ..."
            out.append((
                f"{len(dark)} of {len(orgs)} {kind} boards have not read since "
                f"{'at least ' if floor else ''}{first}: filed as {row.get('id')}",
                f"{names}{', ...' if len(dark) > 4 else ''}; {said}. Their roles are off the board "
                f"until it reads. Already in the open-problems register ({row.get('id')}: "
                f"{str(row.get('subject') or '').strip()[:160]}); it waits on: {waits or 'see the row'}. "
                f"Said as a note, not a fault: it is known, and the row says what moves it", False))
            continue
        if floor:
            out.append((
                f"{len(dark)} of {len(orgs)} {kind} boards have not read since at least {first}",
                f"they were already failing on the first board that kept the night, so when it "
                f"began is not on the board ({names}{', ...' if len(dark) > 4 else ''}; "
                f"{said}). Their roles are off the board until it reads. Said as a note, not a "
                f"fault: how long it has run cannot be counted from here. See the open-problems "
                f"register for the vendor, and file it there if it has no row", False))
            continue
        out.append((
            f"{len(dark)} of {len(orgs)} {kind} boards have not read since {first}",
            f"{nights} nights through {gen} ({names}{', ...' if len(dark) > 4 else ''}; "
            f"{said}). A whole vendor failing is not {len(dark)} companies with no "
            f"jobs: their roles are off the board until it reads. Open one of those boards in a "
            f"browser to see whether the vendor moved or is refusing the crawler (never work "
            f"around a refusal), and file what you find in the open-problems register"
            + ("" if hard else f". Said as a note, not a fault, after {VENDOR_HARD_NIGHTS} nights: "
                               f"it is still down"), hard))
    return out


# THE NEWS SWEEP (news.yml, four times a day). Nothing watched it: from
# 2026-09-13 to 09-26 fifty-five of fifty-eight runs were cancelled and for two
# weeks nothing was committed, on 12-17 one href cost eight runs in a row over
# 40 hours, and each time the company pages went on printing the news they
# had. Two questions, because a sweep can stop two ways. The DATA: every sweep
# stamps checked_on on the companies it extracts, so the newest checked_on in
# data/news.json is the last day one ran to its end. The COMMIT: each day's
# first sweep moves those stamps, so a day and a half with no "news: <stamp>
# sweep" commit on main (the message news.yml writes) is a sweep that is
# failing, cancelled or switched off even while the file still looks fresh.
NEWS_STALE_DAYS = 2
NEWS_COMMIT_HOURS = 36
NEWS_WORKFLOW = ".github/workflows/news.yml"
NEWS_COMMIT = re.compile(r"^news: \d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z sweep\b")
NEWS_PAGES = 10


def news_faults(env=None, fetch=None, now=None, root=None) -> list[tuple[str, str, bool]]:
    """The news sweep has stopped: data/news.json's newest checked_on is more than
    NEWS_STALE_DAYS days old, or no sweep's commit reached main in NEWS_COMMIT_HOURS.

    Says nothing where news.yml has no schedule (a checkout from before it, a
    sandbox) and nothing about a data/news.json that is not there at all: the
    sweep's own step fails on that. The data is read everywhere; GitHub is asked
    only in Actions (GITHUB_TOKEN and GITHUB_REPOSITORY set), and a failed
    question is SOFT and says "could not ask GitHub", which watchdog.yml reads as
    "leave any open issue open"."""
    root = pathlib.Path(root) if root else ROOT
    try:
        if "schedule:" not in (root / NEWS_WORKFLOW).read_text():
            return []
    except OSError:
        return []
    out: list[tuple[str, str, bool]] = []
    now = now or dt.datetime.now(dt.timezone.utc)
    store = load((DATA if root == ROOT else root / "data") / "news.json")
    if isinstance(store, dict):
        days = []
        for rec in store.values():
            try:
                days.append(dt.date.fromisoformat(str((rec or {}).get("checked_on"))[:10]))
            except (ValueError, AttributeError):
                pass
        if not days:
            out.append(("data/news.json has no company with a checked_on",
                        f"{len(store)} record(s) and none says when it was checked: the news sweep "
                        f"writes that stamp on every company it extracts", True))
        elif (now.date() - max(days)).days > NEWS_STALE_DAYS:
            out.append((f"the news was last checked {(now.date() - max(days)).days} days ago",
                        f"the newest checked_on in data/news.json is {max(days)}: no news sweep has "
                        f"run to its end since, and every company page is printing the news it had "
                        f"then. Read the news runs in Actions", True))
    env = os.environ if env is None else env
    token, repo = env.get("GITHUB_TOKEN"), env.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return out
    fetch = fetch or _github(token)
    since = now - dt.timedelta(hours=NEWS_COMMIT_HOURS)
    try:
        page, full = 0, True
        while full and page < NEWS_PAGES:
            page += 1
            commits = fetch(f"/repos/{repo}/commits?sha=main&since={since:%Y-%m-%dT%H:%M:%SZ}"
                            f"&per_page=100&page={page}")
            if any(NEWS_COMMIT.match(str((c.get("commit") or {}).get("message") or "")) for c in commits):
                return out
            full = len(commits) >= 100
        if full:
            return out + [("could not ask GitHub whether the news sweep ran",
                           f"main has more than {NEWS_PAGES * 100} commits in {NEWS_COMMIT_HOURS} hours and "
                           f"no sweep among them; read the news runs in Actions", False)]
        return out + [(f"no news sweep has reached main in {NEWS_COMMIT_HOURS} hours",
                       f"news.yml runs four times a day and commits \"news: <stamp> sweep\" whenever it "
                       f"read anything; none is on main since {since:%Y-%m-%d %H:%M} UTC. Its runs are "
                       f"failing, being cancelled at the timeout, or it was switched off (they say which "
                       f"in Actions)", True)]
    except Exception as e:                       # noqa: BLE001 - see docstring
        return out + [("could not ask GitHub whether the news sweep ran", f"{type(e).__name__}: {e}", False)]


def load(p: pathlib.Path, default=None):
    try:
        return json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return default


def today() -> dt.date:
    return dt.date.today()


def cliff_baseline(stem: str, prev: dict) -> tuple[str, int]:
    """(where, postings): what the one-run cliff measures tonight's board against.

    Yesterday's snapshot, except after a rescope (2026-12-08). The owner moved the board
    from sellers to every SLED role and it fell from about 15,000 postings to about 3,000
    on purpose; measured against the old-scope night this leg called it a broken fetcher
    and opened the public issue for a day or two. So while yesterday is not a night of
    the site gate's rescope record's scope (dated on or before it, or drawn by older
    code), the record's own count stands in, as it does in the gate
    (build_site.drawn_under), and the leg stays armed against it. The record is read
    through the gate's own reader, so the two never disagree about whether it is whole;
    a gate that will not import is no record (measured as before: loud, not quiet)."""
    plain = (f"on {stem}", len(prev.get("ids") or []))
    try:
        import build_site
        if build_site.ROOT / "data" != DATA:
            return plain                 # a sandboxed DATA never reads the live record
        rb = build_site.rebaseline()
        if rb and not build_site.drawn_under(stem, prev, rb):
            return (f"in the rescope record of {rb['on']}", rb["postings"])
    except Exception:                    # noqa: BLE001 - see docstring
        pass
    return plain


def check() -> list[dict]:
    """Every fault found, worst first. Empty list means the machinery is fine."""
    out: list[dict] = []

    def bad(what: str, why: str, hard: bool = True):
        out.append({"what": what, "why": why, "hard": hard})

    board = load(DATA / "board.json")
    if board is None:
        bad("board.json is missing or unreadable",
            "the public site reads this file directly - if it is gone, so is "
            "the board")
        return out

    gen = (board.get("generated") or "")[:10]
    try:
        age = (today() - dt.date.fromisoformat(gen)).days
    except ValueError:
        bad("board.json has no readable build date",
            f"generated is {board.get('generated')!r}, and the page prints "
            f"this to a visitor as the freshness claim")
        age = None

    if age is not None and age > STALE_DAYS:
        bad(f"the board is {age} days old",
            f"built {gen}; the nightly job has not produced a board in "
            f"{age} days and the site is serving it as current")

    snaps = sorted(p.stem for p in (DATA / "history").glob("*.json"))
    if gen and gen not in snaps:
        bad(f"no history snapshot for {gen}",
            "build_board wrote board.json and did not write the day's "
            "snapshot - the audit trail has a hole in it, and a hole nobody "
            "notices today cannot be filled in later")

    postings = board.get("postings") or []
    orgs = board.get("organizations") or []
    if not postings:
        bad("the board has no postings at all",
            f"{len(orgs):,} companies and zero roles - a crawl that answers "
            f"for everybody and reads nothing writes a perfectly valid file, "
            f"and every card on the site would say no roles")
    elif len(snaps) >= 2:
        prev = load(DATA / "history" / f"{snaps[-2]}.json", {})
        where, before = cliff_baseline(snaps[-2], prev)
        if before and len(postings) < before * (1 - CLIFF):
            lost = before - len(postings)
            bad(f"{lost:,} postings vanished in one run",
                f"{before:,} {where} and {len(postings):,} now, a fall "
                f"of {lost / before:.0%}. The market does not do that; a "
                f"fetcher that stopped answering does")

    cov = board.get("coverage") or {}
    if cov:
        s = cov.get("structured")
        if isinstance(s, int) and s < 100:
            bad(f"only {s} companies are on a structured API",
                "that number has been near 280 - a collapse here means "
                "discovery broke, not that companies deleted their boards")

    meta = load(DATA / "meta.json", {})
    last = meta.get("last_run")
    if last and snaps and last > snaps[-1]:
        bad(f"meta.json says the last run was {last}",
            f"but the newest snapshot is {snaps[-1]} - the run recorded "
            f"itself and did not leave the data behind", hard=False)

    for what, why, hard in vendor_outage_faults(board, load(DATA / "open_problems.json")):
        bad(what, why, hard)
    for what, why, hard in workday_snapshot_faults():
        bad(what, why, hard)
    for what, why, hard in deploy_faults():
        bad(what, why, hard)
    for what, why, hard in role_review_faults():
        bad(what, why, hard)
    for what, why, hard in scrub_faults():
        bad(what, why, hard)
    for what, why, hard in selftest_faults():
        bad(what, why, hard)
    for what, why, hard in undrawn_faults():
        bad(what, why, hard)
    for what, why, hard in news_faults():
        bad(what, why, hard)
    for what, why, hard in bot_directory_faults():
        bad(what, why, hard)
    for what, why, hard in weekly_sweep_faults():
        bad(what, why, hard)
    return out


# THE TWO WEEKLY SWEEPS (discovery.yml on Sundays, links.yml on Wednesdays).
# Nothing here read either: a run that FAILS sends GitHub's red mail (discovery
# on 2026-12-13), but both share the govtech-dock-data group with the nightly,
# the news sweep and, from 2026-12-27, the conference scrub, and a queued run
# that a newer one replaces is cancelled without a word. Nine days, as for the
# scrub: one missed week is the next run's to catch up, two is the machinery.
WEEKLY_STALE_DAYS = 9
# A desk "look for its board now" writes ONE entry in discovery_log.json; the
# weekly sweep writes hundreds (300 on 2026-12-06 and again on 2026-12-20).
# So the sweep ran if at least this many entries are dated inside the window.
# Read back over the log as it stood, this opens on 2026-12-16: the sweep of
# 12-13 failed, and nothing but that one red mail said so until 12-20.
WEEKLY_MIN_PROBES = 10


def weekly_sweep_faults(log=None, health=None, on: dt.date | None = None
                        ) -> list[tuple[str, str, bool]]:
    """The weekly discovery sweep or the weekly link check has not run in
    WEEKLY_STALE_DAYS days, read off the dates each writes into its own file
    (data/discovery_log.json's `on`, data/link_health.json's `checked_on`).
    Hard: each opens the rolling issue, as a stalled scrub does. A file that
    is missing or does not read says nothing here (a sandboxed DATA has
    neither); the files are tracked, and their absence is another fault's."""
    on = on or today()
    out = []
    log = load(DATA / "discovery_log.json") if log is None else log
    if isinstance(log, dict) and log:
        cutoff = (on - dt.timedelta(days=WEEKLY_STALE_DAYS)).isoformat()
        days = sorted((str(e.get("on") or "") for e in log.values() if isinstance(e, dict)), reverse=True)
        recent = sum(1 for d in days if d >= cutoff)
        if recent < WEEKLY_MIN_PROBES:
            last = days[WEEKLY_MIN_PROBES - 1] if len(days) >= WEEKLY_MIN_PROBES else (days[-1] if days else "never")
            out.append((f"the weekly board discovery has not run in {WEEKLY_STALE_DAYS} days",
                        f"data/discovery_log.json holds {recent} probe(s) dated since {cutoff} and the "
                        f"sweep's last full run reads {last or 'never'}: discovery.yml (Sundays) was "
                        f"cancelled, displaced in the data queue, failed, or switched off. Companies "
                        f"with no board are not being looked for; read its runs in Actions and run it "
                        f"by hand (discovery, Run workflow)", True))
    health = load(DATA / "link_health.json") if health is None else health
    if isinstance(health, dict) and health:
        stamp = str(health.get("checked_on") or "")
        try:
            age = (on - dt.date.fromisoformat(stamp)).days
        except ValueError:
            age = None
        if age is None or age > WEEKLY_STALE_DAYS:
            out.append((f"the weekly link check has not run in {WEEKLY_STALE_DAYS} days",
                        f"data/link_health.json was last written {stamp or 'on no readable date'}: "
                        f"links.yml (Wednesdays) was cancelled, displaced in the data queue, failed, "
                        f"or switched off. A website that turned to spam or went up for sale since "
                        f"then is still published; read its runs in Actions and run it by hand "
                        f"(links, Run workflow)", True))
    return out


def bot_directory_faults(path: pathlib.Path | None = None, now: float | None = None
                         ) -> list[tuple[str, str, bool]]:
    """The key directory's signature is close to running out (Web Bot Auth,
    owner 2026-12-19). functions/_bot_directory.js is signed for a year on the
    owner's Mac; nothing on GitHub can re-sign it, and a crawling workflow's
    self-test only notes the deadline (it must not stop a crawl weeks early),
    so the nightly alert is here. A hard fault from DIRECTORY_WARN_DAYS out:
    the issue it opens is assigned to the owner. Reads the file only (no
    cryptography: the self-test verifies the signature itself)."""
    import bot_auth
    path = bot_auth.DIRECTORY_FILE if path is None else path
    d = bot_auth.read_directory(path)
    fix = ("run `python3 scripts/bot_auth.py --sign-directory` on the owner's Mac and commit "
           "functions/_bot_directory.js (CLAUDE.md, Web Bot Auth)")
    if not d or not d.get("expires"):
        return [("the crawler's key directory is missing or unreadable",
                 f"{path.name} holds no signed directory, so sites cannot check the crawler's "
                 f"signatures: {fix}", True)]
    left = bot_auth.days_left(d, now=now)
    if left <= 0:
        return [("the crawler's key directory signature has expired",
                 f"Cloudflare no longer trusts the crawler's signatures: {fix}", True)]
    if bot_auth.expires_soon(d, now=now):
        return [(f"the crawler's key directory signature runs out in {left:.0f} days",
                 f"after that Cloudflare stops trusting the crawler's signatures: {fix}", True)]
    return []


WORKDAY_SNAPSHOT_STALE_HOURS = 20
WORKDAY_BOARD_STUCK_HOURS = 36


def _hours(stamp, now: dt.datetime) -> float | None:
    try:
        at = dt.datetime.fromisoformat(stamp or "")
    except (TypeError, ValueError):
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=dt.timezone.utc)
    return (now - at).total_seconds() / 3600


def workday_pause_switch() -> tuple[bool | None, str]:
    """(paused, why not read) for scripts/workday_snapshot.py's PAUSED, read
    from the file's source, as a literal: this watchdog is stdlib only, and
    importing that script imports the crawler.

    True where PAUSED is one plain literal that is true (run() asks nothing
    while `if PAUSED:` holds), False where it is one plain literal that is
    false (the owner turned the read back on); None, with why, where the
    switch cannot be read: the file missing or not parsing, no PAUSED in it,
    PAUSED bound anywhere but in one plain assignment at the top of the file,
    or bound to anything but a literal. A switch that cannot be read was
    read as "not paused", and the faults then told the owner to run the
    Mac's read (review round 10); now it is its own fault, which names no
    read to run.

    A BINDING IS ANY NODE ast SHOWS BINDING THE NAME, anywhere in the file
    (review round 11: a `def PAUSED():` or `class PAUSED:` after the
    assignment was not counted, so the switch read False and the faults
    named the Mac's read again): a name stored or deleted - an assignment,
    augmented, annotated or walrus target, a for, with or comprehension
    target, a `del` - a `global` or `nonlocal`, a def, async def or class,
    an except handler's name, a match pattern's capture (as, star or
    mapping rest), an import's bound name, a function or lambda argument,
    and a type parameter. More than one, or one that is not the plain top
    assignment, reads as None. A `from ... import *`, or a name set through
    globals(), setattr or exec, is not an ast binding of PAUSED and is not
    counted."""
    import ast
    path = ROOT / "scripts" / "workday_snapshot.py"
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return None, f"it could not be read ({type(exc).__name__})"
    except (SyntaxError, ValueError) as exc:
        return None, f"it does not parse ({type(exc).__name__})"
    top = [n for n in tree.body
           if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
           and n.targets[0].id == "PAUSED"
           or isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.target.id == "PAUSED"
           and n.value is not None]
    named = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler, ast.MatchAs,
             ast.MatchStar) + tuple(getattr(ast, t) for t in ("TypeVar", "ParamSpec", "TypeVarTuple")
                                    if hasattr(ast, t))

    def bound(n) -> bool:
        if isinstance(n, ast.Name):
            return n.id == "PAUSED" and isinstance(n.ctx, (ast.Store, ast.Del))
        if isinstance(n, (ast.Global, ast.Nonlocal)):
            return "PAUSED" in n.names
        if isinstance(n, ast.alias):              # (`import a.b` binds `a`)
            return (n.asname or n.name.split(".")[0]) == "PAUSED"
        if isinstance(n, ast.arg):
            return n.arg == "PAUSED"
        if isinstance(n, ast.MatchMapping):
            return n.rest == "PAUSED"
        return isinstance(n, named) and getattr(n, "name", None) == "PAUSED"
    binds = [n for n in ast.walk(tree) if bound(n)]
    if not top:
        return None, "it holds no plain `PAUSED = ...` at the top of the file"
    if len(top) > 1 or len(binds) > 1:
        return None, f"PAUSED is bound {max(len(top), len(binds))} times in it, so which one holds is not plain"
    try:
        said = ast.literal_eval(top[0].value)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None, "its PAUSED is not a plain literal, so what it says cannot be read without running it"
    return bool(said), ""


def mac_workday_read_paused() -> bool | None:
    """Does scripts/workday_snapshot.py hold the Mac's Workday read paused?
    True, False, or None where its switch cannot be read
    (workday_pause_switch, which says why)."""
    return workday_pause_switch()[0]


def workday_snapshot_faults(snap: dict | None = None, now: dt.datetime | None = None
                            ) -> list[tuple[str, str, bool]]:
    """The Mac's Workday read has stopped (owner, 2026-11-17).

    NOTHING WHILE THE MAC'S READ IS PAUSED (2026-12-25, the owner: "comply
    with cloudflare, pause the mac workday read until we are authorized").
    The crawl no longer reads data/workday_snapshot.json at all - it asks
    Workday live, and a board Workday refuses is unread, never zero - so the
    snapshot's age is nobody's fault, and every remedy this used to name
    (wake the Mac, run workday_snapshot.py --push) is the retry from another
    machine Cloudflare's review asked us never to make. While
    workday_snapshot.PAUSED holds it (mac_workday_read_paused), this raises
    nothing; the day the owner adds his switch to read again, it watches the
    snapshot as below. Where the switch cannot be read (workday_pause_switch),
    it raises one fault saying so, and names no read to run (review round 10).

    The crawl reads Workday from data/workday_snapshot.json because Workday
    refuses GitHub's runners. Nothing on GitHub can run that job, so the only
    way the owner hears it stopped - the Mac asleep for days, the launch agent
    unloaded, a push that keeps failing, Workday refusing the Mac too - is
    this.

    AGE IS EACH BOARD'S OWN read_at, never `generated`: a run that read
    nothing used to stamp a fresh `generated` and keep this quiet while every
    board aged out (2026-11-17 review). The writer no longer does that, and
    this would not believe it if it did.

    20 HOURS, BECAUSE THIS RUNS ONCE A DAY (15:00 UTC) and the crawl after it
    can read Workday up to ~23 hours later; the crawl stops trusting a board
    at 48 (ats.WORKDAY_SNAPSHOT_MAX_AGE). A healthy snapshot is under ~11
    hours old here, so 20 means two Mac runs missed and still fires a day
    before the board loses Workday. 36 fired after the loss.

    IT NAMES NO SINGLE REMEDY (2026-12-24). It said "Wake the Mac", and on
    2026-12-21 it opened its issue a day and a half before the board lost
    Workday with exactly that advice - while the Mac was awake and its job
    had run six times, each refused with a 429 (request signing had reached
    the Mac the night it was pushed). A refused run writes nothing, so from
    here an asleep Mac and a refused one look the same; the Mac's log tells
    them apart (workday_snapshot.kept_lines), and the fault says so.
    """
    paused = mac_workday_read_paused()
    if paused is None:
        # A SWITCH THAT CANNOT BE READ IS ITS OWN FAULT (review round 10): it was
        # read as "not paused", and the faults below then named the Mac's read as
        # the remedy - the retry from another machine Cloudflare asked us never
        # to make. One fault, naming the switch, and no read to run.
        return [("the Mac's Workday pause switch could not be read",
                 f"scripts/workday_snapshot.py: {workday_pause_switch()[1]}. Whether the owner's "
                 f"pause of the Mac's Workday read (2026-12-25, \"comply with cloudflare\") still "
                 f"holds cannot be told from here, so nothing is said of the snapshot's age and no "
                 f"read is named to run. Put PAUSED back as one plain literal at the top of that "
                 f"file", True)]
    if paused:
        return []
    now = now or dt.datetime.now(dt.timezone.utc)
    snap = load(DATA / "workday_snapshot.json") if snap is None else snap
    boards = (snap or {}).get("boards") or {}
    if not boards:
        return [("the Mac's Workday snapshot is missing",
                 "data/workday_snapshot.json is not in the repo or holds no boards, so "
                 "every Workday board is asked live from GitHub, which Workday refuses. "
                 "Run scripts/workday_snapshot.py --push on the Mac (CLAUDE.md, 'Workday "
                 "is read on the owner's Mac')", True)]
    ages = sorted(h for h in (_hours(b.get("read_at"), now) for b in boards.values())
                  if h is not None)
    if not ages:
        return [("the Mac's Workday snapshot has no readable dates",
                 "no board in data/workday_snapshot.json carries a read_at", True)]
    median = ages[len(ages) // 2]
    if median > WORKDAY_SNAPSHOT_STALE_HOURS:
        return [(f"the Mac has not read Workday in {median:.0f} hours",
                 f"half of the {len(boards)} Workday boards in data/workday_snapshot.json "
                 f"were last read {median:.0f}+ hours ago. At 48 hours the crawl asks "
                 f"Workday live, Workday refuses GitHub, and every Workday company's roles "
                 f"go with it. Two causes look the same from here, because a run that reads "
                 f"under half the boards writes nothing: the Mac's job did not run (asleep, "
                 f"away, its launch agent unloaded), or it ran and Workday refused it. "
                 f"~/Library/Logs/sledjobs-workday.log says which: a run that was refused "
                 f"names what each board answered (a 429, a challenge page). If the job has "
                 f"been running, the Mac being awake is not the fix; read what Workday "
                 f"answered and what changed on main the night it began (the job runs "
                 f"main's newest ats.py)", True)]
    stuck = sum(1 for h in ages if h > WORKDAY_BOARD_STUCK_HOURS)
    if stuck:
        return [(f"{stuck} Workday board(s) have not read on the Mac in {WORKDAY_BOARD_STUCK_HOURS}+ hours",
                 "the Mac's read keeps their last good rows while they refuse; at 48 "
                 "hours the crawl asks them live and loses them. "
                 "~/Library/Logs/sledjobs-workday.log names them", False)]
    return []


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    faults = check()
    if a.json:
        print(json.dumps({"ok": not any(f["hard"] for f in faults),
                          "faults": faults}, indent=1))
    elif not faults:
        b = load(DATA / "board.json", {})
        print(f"ok - board built {(b.get('generated') or '?')[:10]}, "
              f"{len(b.get('postings') or []):,} postings, "
              f"{len(b.get('organizations') or []):,} companies")
    else:
        for f in faults:
            print(f"{'FAULT' if f['hard'] else 'note '}: {f['what']}")
            print(f"       {f['why']}")
    # A soft fault is worth saying out loud and is not worth waking somebody
    # for; only a hard one fails the job.
    return 1 if any(f["hard"] for f in faults) else 0


if __name__ == "__main__":
    sys.exit(main())
