#!/usr/bin/env python3
"""Read every Workday board on file from THIS machine and write the snapshot
the GitHub crawl reads instead of asking Workday itself.

PAUSED (owner, 2026-12-25: "comply with cloudflare, pause the mac workday read
until we are authorized"). Cloudflare's verified-bot review asked, among other
things, that the crawler not retry refused targets from another machine or
network, and named this: Workday refused GitHub's runners, and this script
read it from the owner's Mac instead. So run() refuses before anything is
asked - no git fetch, no robots.txt, no Workday request, no file written - and
exits non-zero. The GitHub crawl no longer takes Workday from the snapshot
(refresh.yml sets no GOVTECH_DOCK_WORKDAY_SNAPSHOT): it asks Workday itself,
and a board Workday refuses there is unread, never zero roles. The launchd job
on the Mac is unloaded and disabled. It may run again only when the owner adds
an explicit switch for it, after the authorization; PAUSED below is not that
switch, and emptying it without the owner's word is the retry Cloudflare asked
us not to make.

    python3 scripts/workday_snapshot.py            # read, write data/workday_snapshot.json
    python3 scripts/workday_snapshot.py --push     # the nightly job: update, read, commit, push

WHY THIS EXISTS (owner, 2026-11-17: "Read Workday from my Mac"). From
2026-11-16 Workday answered 429 to GitHub's runners from the first request of
a run - 39 of 42 tenants - while this same code read all 42 from the owner's
Mac the same hour. Three nightly crawls in a row lost ~2,400 postings (24% of
the board) and the sanity gate rightly refused to publish any of them. GitHub's
addresses are shared with every scraper on Azure; the Mac's are not. ats.py
(WORKDAY_SNAPSHOT) is the reading half; this is the writing half.

Same crawler, same rules: robots.txt at every hop, our own name on every
request, Workday paced as one service (ats._gate_key). Nothing here reads a
page any differently from the nightly crawl; it reads from a different place.

WHAT A BAD NIGHT DOES. A board that refuses for a moment (429, timeout, a
connection that dropped) keeps the rows it had at its last good read, with
that read's date, so ats.WORKDAY_SNAPSHOT_MAX_AGE still ages it out and a
board that stays down becomes the crawl's live failure, named as such. Workday
being down (a 5xx, a maintenance page) counts as a refusal for now. A board
that answers with a real error (404, a changed site) records the error: the
crawl reports exactly what the Mac saw. And if most boards were not read
tonight, in any way - the Mac is offline, Workday refuses or is down for
everyone - nothing is written at all, so the file's age stays honest.

--push runs only in a checkout whose ONLY change is the snapshot (a dedicated
worktree, ~/govtech-dock-workday), moves it to origin/main, reads, commits
data/workday_snapshot.json alone and pushes, rebasing on a race. The file is
written by nothing else, so a rebase cannot conflict.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import ats  # noqa: E402

SNAP = ROOT / "data" / "workday_snapshot.json"
REL = "data/workday_snapshot.json"
WORKERS = 4                 # Workday is one gate (ats._gate_key); threads only overlap latency
MOSTLY_FAILED = 0.5         # more than this share NOT read tonight: write nothing
FETCH_TRIES, FETCH_WAIT = 10, 30   # a Mac that just woke may not have its network yet
# THE PAUSE (owner, 2026-12-25). While this says anything, run() asks nothing
# and exits PAUSED_EXIT. See the module's first paragraph.
PAUSED = ("the Mac's Workday read is paused on the owner's word of 2026-12-25: \"comply with "
          "cloudflare, pause the mac workday read until we are authorized\". A target that "
          "refused the crawler is not read again from another machine or network. This runs "
          "again only when the owner adds an explicit switch for it; nothing was asked and "
          "nothing was written.")
PAUSED_EXIT = 3


def workday_refs(companies: list[dict]) -> dict[str, list]:
    """Every distinct Workday ref on file, by snapshot key."""
    out = {}
    for c in companies:
        a = c.get("ats") or {}
        if a.get("type") == "workday" and a.get("ref"):
            out[ats.workday_key(a["ref"])] = a["ref"]
    return out


_SERVER_DOWN = re.compile(r"\bhttp 5\d\d\b|non-json response")


def transient(exc: Exception) -> bool:
    """A refusal for now, not an answer: worth keeping yesterday's rows over.

    A 5xx, or a 200 that is an HTML maintenance page ("non-JSON response"), is
    Workday being down, not the board having changed - the 2026-11-17 review
    found a Workday-wide outage would otherwise replace 42 boards' good rows
    with 42 errors and publish them. A 404 or a robots refusal is an answer."""
    s = str(exc).lower()
    return (isinstance(exc, ats.RateLimited) or "network error" in s
            or "timed out" in s or "timeout" in s or bool(_SERVER_DOWN.search(s)))


def read_one(ref, fetch=None) -> tuple[list[dict] | None, Exception | None]:
    fetch = fetch or ats.fetch
    for attempt in (1, 2):
        try:
            return fetch({"type": "workday", "ref": ref}), None
        except Exception as exc:  # noqa: BLE001 - every failure is recorded, none is fatal
            if attempt == 1 and transient(exc):
                continue        # the shared gate already holds Workday after a 429
            return None, exc
    return None, None           # unreachable


def build(refs: dict[str, list], old: dict, now: str, fetch=None,
          kept: dict | None = None) -> tuple[dict, dict]:
    """(new snapshot, counts). Pure apart from `fetch`, so selftest can drive it.
    `kept`, when given, is filled with {board: what Workday answered tonight}
    for every board whose last good rows were kept (kept_lines): the answer
    is for the log only and never written into the snapshot."""
    boards, counts = {}, {"read": 0, "kept": 0, "error": 0, "postings": 0}
    old_boards = (old or {}).get("boards") or {}
    with cf.ThreadPoolExecutor(WORKERS) as pool:
        futs = {k: pool.submit(read_one, ref, fetch) for k, ref in refs.items()}
        for k in sorted(futs):
            rows, exc = futs[k].result()
            if exc is None:
                boards[k] = {"read_at": now, "rows": rows}
                counts["read"] += 1
                counts["postings"] += len(rows)
            elif transient(exc) and (old_boards.get(k) or {}).get("rows") is not None \
                    and not old_boards[k].get("error"):
                boards[k] = old_boards[k]           # its own old date: it still ages out
                counts["kept"] += 1
                if kept is not None:
                    kept[k] = " ".join(str(exc).split())[:300]
            else:
                boards[k] = {"read_at": now, "error": " ".join(str(exc).split())[:300],
                             "transient": transient(exc)}
                counts["error"] += 1
    snap = {"_comment": "Written by scripts/workday_snapshot.py on the owner's machine; "
                        "read by ats.fetch when GOVTECH_DOCK_WORKDAY_SNAPSHOT=1 (refresh.yml). "
                        "Never edit by hand.",
            "generated": now, "boards": boards}
    return snap, counts


# THE LOG NAMES WHAT WORKDAY ANSWERED (2026-12-24). A board that refuses for a
# moment keeps its last rows, and until now it kept them without a word: six
# runs from 2026-12-20 23:56 to 12-23 07:37 read 10 to 20 of 61 boards, every
# other board "kept", errors 0, and each run ended "most boards were not read
# tonight (offline? Workday refusing or down?)". The answer was a 429 on every
# kept board, begun the night request signing reached this machine (the job
# runs main's newest ats.py), and nothing on this machine or in the watchdog's
# issue said so for three days; the board lost Workday on 12-23.
def what_it_said(text: str) -> str:
    """An error cut down to its kind, so 47 boards' answers group as one:
    "HTTP 429 rate limited for https://acme.wd1..." -> "HTTP 429 rate limited"."""
    cut = re.split(r"\s+(?:for|on|at)\s+https?://|\s*https?://|\(host=", str(text or ""))[0]
    cut = re.sub(r"(robots\.txt on )\S+", r"\1its host", cut)
    return " ".join(cut.split()).rstrip(" :,;-")[:60] or "no error text"


def kept_lines(kept: dict, snap: dict) -> list[str]:
    """One log line per board whose last good rows were kept tonight: the
    date of the rows it keeps and what Workday answered this time."""
    out = []
    for k in sorted(kept):
        at = str((snap.get("boards") or {}).get(k, {}).get("read_at") or "?")[:16]
        out.append(f"  {k}: kept its rows of {at}; tonight it answered: {kept[k][:120]}")
    return out


def why_not_read(kept: dict, snap: dict) -> str:
    """What the boards NOT read tonight answered, by kind and most common
    first ("47 x HTTP 429 rate limited, 4 x network error"), or ""."""
    kinds: dict[str, int] = {}
    said = list(kept.values()) + [b["error"] for b in (snap.get("boards") or {}).values()
                                  if b.get("error") and b.get("read_at") == snap.get("generated")]
    for text in said:
        kinds[what_it_said(text)] = kinds.get(what_it_said(text), 0) + 1
    return ", ".join(f"{n} x {k}" for k, n in sorted(kinds.items(), key=lambda kv: (-kv[1], kv[0])))


def mostly_failed(snap: dict, n: int) -> bool:
    """Most boards were NOT read tonight - kept from an older read, or failed
    in any way. Counting only transient errors (as first written) missed the
    normal case: from the second night on every board has rows, so a night
    when Workday refused the Mac everything was all "kept", wrote a fresh
    `generated`, pushed, and kept the watchdog quiet while the rows aged out
    (2026-11-17 review, three reviewers)."""
    fresh = sum(1 for b in snap["boards"].values()
                if b.get("read_at") == snap["generated"] and not b.get("error"))
    return n > 0 and (n - fresh) / n > MOSTLY_FAILED


def write(snap: dict) -> None:
    tmp = SNAP.with_suffix(".tmp")
    tmp.write_text(json.dumps(snap, indent=1, ensure_ascii=True, sort_keys=True) + "\n")
    tmp.replace(SNAP)


def git(*args, check=True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(ROOT), *args], text=True,
                          capture_output=True, check=check)


def cleanup_plan(porcelain: str) -> tuple[list[str], str | None]:
    """(other changed paths, what to do with the snapshot: None, "restore" or "delete").

    An UNTRACKED snapshot (a run that died before `git add`, or a plain run in
    this worktree before main carried the file) cannot be `git checkout --`'d;
    trying wedged every later run (2026-11-17 review)."""
    others, snap = [], None
    for ln in porcelain.splitlines():
        if not ln.strip():
            continue
        status, path = ln[:2], ln[3:]
        if path == REL:
            snap = "delete" if status == "??" else "restore"
        else:
            others.append(path)
    return others, snap


def prepare_checkout(sleep=time.sleep) -> None:
    """Refuse unless the only change here is the snapshot, then stand on origin/main."""
    others, snap = cleanup_plan(git("status", "--porcelain").stdout)
    if others:
        raise SystemExit(f"refusing --push: this checkout has other changes ({others[:5]}); "
                         f"run it in its own worktree (~/govtech-dock-workday)")
    if snap == "restore":
        git("checkout", "--", REL)
    elif snap == "delete":
        SNAP.unlink(missing_ok=True)
    for i in range(FETCH_TRIES):
        r = git("fetch", "-q", "origin", "main", check=False)
        if r.returncode == 0:
            break
        print(f"git fetch failed (try {i + 1} of {FETCH_TRIES}): {r.stderr.strip()[:120]}")
        if i + 1 == FETCH_TRIES:
            raise SystemExit("no network to reach GitHub; the next scheduled run will try again")
        sleep(FETCH_WAIT)
    git("checkout", "-q", "--detach", "origin/main")


def push(counts: dict) -> None:
    git("add", REL)
    if not git("diff", "--cached", "--quiet", check=False).returncode:
        print("nothing changed; nothing to push")
        return
    msg = (f"workday: {counts['read']} board(s) read on the owner's machine, "
           f"{counts['postings']:,} posting(s); {counts['kept']} kept from the last read, "
           f"{counts['error']} error(s)")
    git("commit", "-q", "-m", msg)
    for _ in range(3):
        if git("push", "-q", "origin", "HEAD:main", check=False).returncode == 0:
            print(f"pushed: {msg}")
            return
        git("fetch", "-q", "origin", "main")
        git("rebase", "-q", "origin/main")
    raise SystemExit("could not push the snapshot after three tries")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--push", action="store_true", help="the nightly job: update, read, commit, push")
    ap.add_argument("--updated", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    # HELD FROM THE TOP OF THE RUN TO ITS EXIT (review of 2026-11-28): while
    # this lock is held the wiring door asks no Workday host
    # (verify_boards.workday_quiet). Its morning read ran past 07:50 on 6 of
    # the 10 mornings from 11-18, and launchd starts a missed run whenever
    # the Mac wakes, so the door follows the run, not the clock. The re-exec
    # below lets it go for a moment, and the new process takes it again
    # before it reads anything. A lock this job cannot make never stops it
    # (the second blind verifier, 2026-11-28): workday_job_lock prints one
    # warning line to stderr - the log - and the read runs without it.
    with ats.workday_job_lock():
        return run(a)


def run(a) -> int:
    if PAUSED:
        # BEFORE ANYTHING IS ASKED: no git fetch, no robots.txt, no Workday
        # request, no file written (2026-12-25, "comply with cloudflare")
        print(f"{dt.datetime.now():%Y-%m-%d %H:%M} refused: {PAUSED}", file=sys.stderr)
        return PAUSED_EXIT
    if a.push and not a.updated:
        # Move to origin/main, then start again: this process imported
        # yesterday's ats.py, and tonight's read should be main's.
        prepare_checkout()
        os.execv(sys.executable, [sys.executable, str(pathlib.Path(__file__).resolve()),
                                  "--push", "--updated"])
    ats.WORKDAY_SNAPSHOT = False            # this IS the live read
    companies = json.loads((ROOT / "data" / "companies.json").read_text())
    refs = workday_refs(companies)
    old = json.loads(SNAP.read_text()) if SNAP.exists() else {}
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    kept: dict = {}
    snap, counts = build(refs, old, now, kept=kept)
    print(f"{dt.datetime.now():%Y-%m-%d %H:%M} {len(refs)} Workday board(s): {counts}")
    for k, b in sorted(snap["boards"].items()):
        if b.get("error"):
            print(f"  {k}: {b['error'][:120]}")
    for line in kept_lines(kept, snap):
        print(line)
    if mostly_failed(snap, len(refs)):
        # Nothing written, so `generated` and every board's read_at keep
        # their real age and the watchdog sees the Mac has stopped reading.
        print(f"most boards were not read tonight ({why_not_read(kept, snap) or 'no answer recorded'}) - "
              f"the snapshot is left as it was. This job RAN: if every board says the same thing, "
              f"Workday is refusing this machine, and waking it changes nothing")
        return 1
    write(snap)
    if a.push:
        push(counts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
