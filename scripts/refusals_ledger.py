#!/usr/bin/env python3
"""The crawler's committed ledger of refusals: data/refusals/<workflow>.json.

A REFUSAL OUTLIVES THE JOB THAT MET IT (2026-12-25, the owner: "comply with
cloudflare"; Cloudflare's BotBase review: "Do not retry refused targets from
another machine or network"). Each job's crawling steps share one file of
refusals in the runner's temp directory (GOVTECH_DOCK_REFUSED_HOSTS,
ats.note_refused), and that file died with the runner: a host one job saw
refuse was asked by the next workflow, and by any script run on the owner's
Mac. So every workflow that crawls runs, before its commit step,

    python scripts/refusals_ledger.py --merge "$RUNNER_TEMP/refused_hosts.json" --workflow <name>

which folds the job's refusals into data/refusals/<name>.json - one file per
workflow (a board sweep's machine: board-sweep-<part>), so two workflows'
pushes never touch one file - and the commit step stages data/refusals/.
ats reads every ledger file at first use and leaves alone, on GitHub and off
it, every host one of them noted within ats.REFUSED_FOR (20 hours)
(refusal_records.ledger_refusals).

WHAT A LEDGER HOLDS, AND NOTHING ELSE: {"hosts": {refusal key: {"why": a short
reason, "at": the ISO UTC time it was noted}}}. Host names and reasons only -
a reason's address cut down to its host, never a path or a query, no mail
address, no person. An entry older than KEEP_DAYS (14) is dropped at each
merge. The repository is public: --check holds every file to this, and the
suite runs it.

    --merge FILE --workflow NAME   fold FILE (a job's file of refusals) in
    --check                        every data/refusals/*.json holds only that
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
LEDGER_DIR = ROOT / "data" / "refusals"
KEEP_DAYS = 14
WHY_MAX = 160
# a workflow's name as its file is named: the workflow file's own name, and a
# board sweep machine's number after it
NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# a host as ats.refusal_key spells one: a DNS name, or an IPv4 or IPv6 address
HOST = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*"
                  r"|[0-9a-f:.]+)$")
_URL = re.compile(r"[a-z][a-z0-9+.-]*://[^\s'\"<>()]+", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# what --check refuses in a reason: an address with a path or a query, a mail
# address, a path or query standing alone
_PATHISH = re.compile(r"://|[?&][\w%-]+=|(?:^|\s)/[\w%.~-]+/|@[\w-]+\.[a-z]")


def _key(host) -> str:
    """ats.refusal_key, without loading ats where it cannot be (a bare runner)."""
    try:
        here = str(pathlib.Path(__file__).resolve().parent)
        if here not in sys.path:
            sys.path.insert(0, here)
        import ats
        return ats.refusal_key(host)
    except Exception:                              # noqa: BLE001 - its rule, spelled here
        import urllib.parse
        s = str(host or "").strip()
        try:
            h = (urllib.parse.urlsplit(s if "://" in s else "//" + s).hostname or "").lower().rstrip(".")
        except ValueError:
            return ""
        return h[4:] if h.startswith("www.") and len(h) > 4 else h


def clean_why(why) -> str:
    """A reason as a ledger keeps it: every address cut to its host, no mail
    address, one line, at most WHY_MAX characters."""
    s = " ".join(str(why or "refused").split())
    s = _URL.sub(lambda m: _key(m.group(0)) or "an address", s)
    s = _EMAIL.sub("a mail address", s)
    s = re.sub(r"[?&][\w%-]+=\S*", "", s)
    return (s[:WHY_MAX].rstrip() or "refused")


def _when(at) -> dt.datetime | None:
    try:
        t = dt.datetime.fromisoformat(str(at or ""))
    except ValueError:
        return None
    return t.astimezone(dt.timezone.utc) if t.tzinfo is not None else None


def _read(path: pathlib.Path) -> dict:
    try:
        got = json.loads(path.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def merge(job_file, workflow: str, *, ledger_dir=None, now=None) -> tuple[int, int]:
    """Fold `job_file`'s hosts into <ledger_dir>/<workflow>.json, the newest
    time kept where both hold a host, entries older than KEEP_DAYS dropped.
    Returns (hosts the ledger holds, of them new or newer from this job).
    A job file that is missing or will not read adds nothing; the ledger is
    still pruned. Written whole to a temporary file and moved over it."""
    if not NAME.match(workflow or ""):
        raise ValueError(f"not a workflow's name: {workflow!r}")
    folder = pathlib.Path(ledger_dir) if ledger_dir is not None else LEDGER_DIR
    now = now or dt.datetime.now(dt.timezone.utc)
    path = folder / f"{workflow}.json"
    have = _read(path).get("hosts")
    hosts: dict = {}
    for k, e in (have.items() if isinstance(have, dict) else ()):
        k, at = _key(k), _when((e or {}).get("at") if isinstance(e, dict) else None)
        if k and HOST.match(k) and at is not None:
            hosts[k] = {"why": clean_why(e.get("why")), "at": at.isoformat(timespec="seconds")}
    fresh = 0
    job = _read(pathlib.Path(job_file)).get("hosts") if job_file else None
    for k, e in (job.items() if isinstance(job, dict) else ()):
        k = _key(k)
        if not k or not HOST.match(k):
            continue
        # (a refusal the job wrote with no time on it is the job's: now)
        at = _when((e or {}).get("at") if isinstance(e, dict) else None) or now
        why = clean_why(e.get("why") if isinstance(e, dict) else e)
        old = hosts.get(k)
        if old is None or at > _when(old["at"]):
            hosts[k] = {"why": why, "at": at.isoformat(timespec="seconds")}
            fresh += 1
    keep = {k: e for k, e in sorted(hosts.items()) if now - _when(e["at"]) <= dt.timedelta(days=KEEP_DAYS)}
    if not keep and not path.exists():
        return 0, 0
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(folder))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"hosts": keep}, fh, indent=1, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return len(keep), fresh


def problems(ledger_dir=None) -> list[str]:
    """What is wrong with the ledger files, one sentence each; [] when nothing."""
    folder = pathlib.Path(ledger_dir) if ledger_dir is not None else LEDGER_DIR
    out: list[str] = []
    if not folder.exists():
        return out
    for f in sorted(folder.iterdir()):
        name = f"data/refusals/{f.name}"
        if f.is_dir() or f.suffix != ".json" or not NAME.match(f.stem):
            out.append(f"{name}: only <workflow>.json files belong in data/refusals/")
            continue
        try:
            got = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            out.append(f"{name}: does not read as JSON ({type(exc).__name__})")
            continue
        if not isinstance(got, dict) or set(got) != {"hosts"} or not isinstance(got["hosts"], dict):
            out.append(f'{name}: is not {{"hosts": {{...}}}} and nothing else')
            continue
        for k, e in got["hosts"].items():
            if not isinstance(k, str) or not HOST.match(k) or _key(k) != k:
                out.append(f"{name}: {str(k)[:60]!r} is not a host as the crawler keys one")
            if not isinstance(e, dict) or set(e) != {"why", "at"}:
                out.append(f"{name}: {str(k)[:60]}'s entry is not {{why, at}} and nothing else")
                continue
            why = e.get("why")
            if not isinstance(why, str) or not why or len(why) > WHY_MAX or _PATHISH.search(why) \
                    or _EMAIL.search(why):
                out.append(f"{name}: {str(k)[:60]}'s reason is not a short line with no address path, "
                           f"query or mail address in it")
            if _when(e.get("at")) is None:
                out.append(f"{name}: {str(k)[:60]}'s time is not an ISO time with its zone")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--merge", metavar="FILE", help="a job's file of refusals (GOVTECH_DOCK_REFUSED_HOSTS)")
    ap.add_argument("--workflow", metavar="NAME", help="the ledger it is folded into: data/refusals/NAME.json")
    ap.add_argument("--check", action="store_true", help="hold every ledger file to what it may hold")
    a = ap.parse_args(argv)
    if a.merge is not None:
        if not a.workflow:
            ap.error("--merge needs --workflow")
        try:
            held, fresh = merge(a.merge, a.workflow)
        except ValueError as exc:
            print(f"refusals_ledger: {exc}", file=sys.stderr)
            return 2
        print(f"refusals ledger {a.workflow}: {fresh} new or renewed, {held} held (counts only)")
    if a.check or a.merge is None:
        bad = problems()
        for line in bad:
            print(line, file=sys.stderr)
        if bad:
            return 1
        if a.check:
            print("refusals ledger: every file holds hosts and short reasons only")
    return 0


if __name__ == "__main__":
    sys.exit(main())
