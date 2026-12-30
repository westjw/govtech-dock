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
ats reads every ledger file at first use and leaves alone every host one of
them noted within ats.REFUSED_FOR (20 hours) on GitHub - and, off it (a
person's hand-run, 2026-12-25), every host the ledger still keeps (KEEP_DAYS),
origin/main's files read beside the working tree's
(refusal_records.ledger_refusals).

WHAT A LEDGER HOLDS, AND NOTHING ELSE: {"hosts": {refusal key: {"why": one
of PHRASES, "at": the ISO UTC time it was noted}}}. Host names and fixed
phrases only. THE REASON IS NEVER THE SITE'S OWN WORDS (2026-12-25, "comply
with cloudflare"): a refusal's reason as the crawler met it can carry what
the site sent - a challenge page's title, a header's value, an address with
its path - and a title can hold a person's name. The repository is public.
So merge writes only the phrase for the refusal's KIND (phrase()), chosen
from those words and never copying them, and runs problems() on what it is
about to write: it cannot write a file --check refuses, which would fail
every workflow's self-test. An entry older than KEEP_DAYS (14) is dropped
at each merge. --check holds every file to this, and the suite runs it.

    --merge FILE --workflow NAME   fold FILE (a job's file of refusals) in
    --seed-job DIR --into FILE     fold every ledger file under DIR (another
                                   job's, handed over as an artifact) into
                                   FILE, a job's file of refusals, so this
                                   job leaves those hosts alone too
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
# THE ONLY REASONS A LEDGER CARRIES, one per kind of refusal (phrase())
PHRASES = ("HTTP 401", "HTTP 403", "a challenge", "a 429 again after its wait",
           "Retry-After over five minutes", "robots.txt answered 403", "robots.txt answered 429",
           "robots.txt answered a challenge", "refused (other)")
_CHALLENGE_SAID = re.compile(r"challeng|cf-mitigated|sgcaptcha|captcha|bot[- ]check|bot wall", re.I)


def _key(host) -> str:
    """ats.refusal_key, without loading ats where it cannot be (a bare runner).

    Where ats will not import, its rule is spelled here, step for step:
    lower case, no port, no trailing dot, no leading 'www.', and since
    review round 11 (2026-12-27, "comply with cloudflare") its IDNA step
    too - a host with a character outside ASCII keyed by its xn-- form,
    idna.encode(host, uts46=True) (idna ships with requests), so
    'b\u00fccher.example' is 'xn--bcher-kva.example' here as there, and
    HOST keeps it. A host all in ASCII is never put through IDNA; one that
    will not encode, or where idna itself will not import, keeps its
    lower-cased form, as refusal_key keeps one that will not encode - a
    form HOST refuses, so merge drops it."""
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
        if not h.isascii():
            try:
                import idna                        # (requests' own dependency)
                h = idna.encode(h, uts46=True).decode("ascii").lower().rstrip(".")
            except Exception:                      # noqa: BLE001 - will not encode: its lower-cased form
                pass
        return h[4:] if h.startswith("www.") and len(h) > 4 else h


def clean_why(why) -> str:
    """A reason as a ledger keeps it: its kind's phrase (phrase()). Kept by
    this name for its callers."""
    return phrase(why)


def phrase(why) -> str:
    """The fixed phrase (PHRASES) for the kind of refusal `why` describes -
    robots.txt itself refusing (a 403, a 429, a challenge), a challenge, a
    429 that came again after its wait, a Retry-After past what the crawler
    holds a host, a 401, a 403 - or 'refused (other)'. It reads the words for
    their kind only and copies none of them: whatever a site put in a
    challenge's title or a header never reaches the public ledger."""
    s = " ".join(str(why or "").split())
    if s in PHRASES:
        return s
    if re.search(r"\brobots\.txt(?: itself)?(?: on \S+)? answered\b", s, re.I):
        if _CHALLENGE_SAID.search(s):
            return "robots.txt answered a challenge"
        if re.search(r"\b429\b", s):
            return "robots.txt answered 429"
        if re.search(r"\b403\b", s):
            return "robots.txt answered 403"
        return "refused (other)"
    if _CHALLENGE_SAID.search(s):
        return "a challenge"
    if re.search(r"\b429\b", s):
        if re.search(r"\bagain\b", s, re.I):
            return "a 429 again after its wait"
        if re.search(r"longer than|asking us to wait|too long", s, re.I):
            return "Retry-After over five minutes"
        return "refused (other)"
    if re.search(r"\bHTTP 401\b", s):
        return "HTTP 401"
    if re.search(r"\bHTTP 403\b", s):
        return "HTTP 403"
    return "refused (other)"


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
    time kept where both hold a host, entries older than KEEP_DAYS dropped,
    every reason its kind's phrase (phrase(): the ledger's own entries too).
    Returns (hosts the ledger holds, of them new or newer from this job).
    A job file that is missing or will not read adds nothing; the ledger is
    still pruned. Written whole to a temporary file and moved over it, and
    ONLY where file_problems() finds nothing in it: raises ValueError,
    writing nothing, where it would."""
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
            hosts[k] = {"why": phrase(e.get("why")), "at": at.isoformat(timespec="seconds")}
    fresh = 0
    job = _read(pathlib.Path(job_file)).get("hosts") if job_file else None
    for k, e in (job.items() if isinstance(job, dict) else ()):
        k = _key(k)
        if not k or not HOST.match(k):
            continue
        # (a refusal the job wrote with no time on it is the job's: now)
        at = _when((e or {}).get("at") if isinstance(e, dict) else None) or now
        why = phrase(e.get("why") if isinstance(e, dict) else e)
        old = hosts.get(k)
        if old is None or at > _when(old["at"]):
            hosts[k] = {"why": why, "at": at.isoformat(timespec="seconds")}
            fresh += 1
    keep = {k: e for k, e in sorted(hosts.items()) if now - _when(e["at"]) <= dt.timedelta(days=KEEP_DAYS)}
    if not keep and not path.exists():
        return 0, 0
    doc = {"hosts": keep}
    bad = file_problems(f"data/refusals/{path.name}", doc)
    if bad:
        raise ValueError(f"the ledger {workflow} would not pass --check, so it is not written: {bad[0]}")
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(folder))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return len(keep), fresh


def union_text(*texts, now=None) -> str:
    """One ledger file's text from several copies of it (None or text that
    will not read: nothing): every host any copy holds, the newest time kept,
    entries older than KEEP_DAYS dropped, every reason its kind's phrase -
    what merge() writes, so a ledger two jobs changed on both sides of a
    rebase is settled by host and never stops a push (2026-12-26, "comply
    with cloudflare": merge_data.merge_text settles data/refusals/ with it).
    A refusal is a fact about a host at a time, so no copy's entry is lost
    while it is kept."""
    now = now or dt.datetime.now(dt.timezone.utc)
    hosts: dict = {}
    for text in texts:
        try:
            got = json.loads(text) if text else {}
        except ValueError:
            got = {}
        have = got.get("hosts") if isinstance(got, dict) else None
        for k, e in (have.items() if isinstance(have, dict) else ()):
            k, at = _key(k), _when((e or {}).get("at") if isinstance(e, dict) else None)
            if not k or not HOST.match(k) or at is None or now - at > dt.timedelta(days=KEEP_DAYS):
                continue
            old = hosts.get(k)
            if old is None or at > _when(old["at"]):
                hosts[k] = {"why": phrase(e.get("why")), "at": at.isoformat(timespec="seconds")}
    return json.dumps({"hosts": dict(sorted(hosts.items()))}, indent=1, sort_keys=True) + "\n"


def seed_job(ledger_dir, job_file) -> tuple[int, int]:
    """Fold every ledger file under `ledger_dir` (searched to any depth: an
    artifact download keeps its own folders) into `job_file`, a job's file of
    refusals (GOVTECH_DOCK_REFUSED_HOSTS), so this job's crawl leaves those
    hosts alone as if it had met them (ats reads the file before every
    request). A board sweep's machines run one after another, and each hands
    its refusals to the next this way (board-sweep.yml). Only an entry within
    KEEP_DAYS, a host as the crawler keys one; the job file's own entries are
    kept, and its holds. Returns (files read, hosts added). A folder that is
    not there adds nothing (the first machine). A FILE THAT WILL NOT READ -
    there, or the job's own - RAISES ValueError, writing nothing: a machine
    that cannot know what the others were refused by reads nothing (fail
    closed). Written whole to a temporary file and moved over it."""
    folder = pathlib.Path(ledger_dir)
    target = pathlib.Path(job_file)
    now = dt.datetime.now(dt.timezone.utc)

    def strict(path: pathlib.Path) -> dict:
        try:
            got = json.loads(path.read_text(encoding="utf-8") or "{}")
        except (OSError, ValueError) as exc:
            raise ValueError(f"{path.name} does not read ({type(exc).__name__})") from exc
        if not isinstance(got, dict) or not isinstance(got.get("hosts", {}), dict):
            raise ValueError(f"{path.name} is not a file of refusals")
        return got
    doc = strict(target) if target.exists() else {}
    hosts = dict(doc.get("hosts") or {})
    files = sorted(f for f in folder.rglob("*.json") if f.is_file()) if folder.is_dir() else []
    added = 0
    for f in files:
        got = strict(f).get("hosts")
        for k, e in (got.items() if isinstance(got, dict) else ()):
            k, at = _key(k), _when((e or {}).get("at") if isinstance(e, dict) else None)
            if not k or not HOST.match(k) or at is None or now - at > dt.timedelta(days=KEEP_DAYS):
                continue
            if k not in hosts:
                hosts[k] = {"why": f"refused by an earlier machine of this run ({phrase(e.get('why'))})",
                            "at": at.isoformat(timespec="seconds")}
                added += 1
    out = dict(doc, hosts=dict(sorted(hosts.items())))
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return len(files), added


def file_problems(name: str, got) -> list[str]:
    """What is wrong with one ledger file's content `got`, one sentence each
    ([] when nothing): {"hosts": {...}} and nothing else, each key a host as
    the crawler keys one, each entry {why, at} and nothing else, the why one
    of PHRASES, the time an ISO time with its zone."""
    out: list[str] = []
    if not isinstance(got, dict) or set(got) != {"hosts"} or not isinstance(got["hosts"], dict):
        return [f'{name}: is not {{"hosts": {{...}}}} and nothing else']
    for k, e in got["hosts"].items():
        if not isinstance(k, str) or not HOST.match(k) or _key(k) != k:
            out.append(f"{name}: {str(k)[:60]!r} is not a host as the crawler keys one")
        if not isinstance(e, dict) or set(e) != {"why", "at"}:
            out.append(f"{name}: {str(k)[:60]}'s entry is not {{why, at}} and nothing else")
            continue
        why = e.get("why")
        if not isinstance(why, str) or not why or len(why) > WHY_MAX or _PATHISH.search(why) \
                or _EMAIL.search(why) or why not in PHRASES:
            out.append(f"{name}: {str(k)[:60]}'s reason is not one of the ledger's fixed phrases "
                       f"(refusals_ledger.PHRASES)")
        if _when(e.get("at")) is None:
            out.append(f"{name}: {str(k)[:60]}'s time is not an ISO time with its zone")
    return out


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
        out.extend(file_problems(name, got))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--merge", metavar="FILE", help="a job's file of refusals (GOVTECH_DOCK_REFUSED_HOSTS)")
    ap.add_argument("--workflow", metavar="NAME", help="the ledger it is folded into: data/refusals/NAME.json")
    ap.add_argument("--check", action="store_true", help="hold every ledger file to what it may hold")
    ap.add_argument("--seed-job", metavar="DIR", help="ledger files (another job's) to fold into a job's file")
    ap.add_argument("--into", metavar="FILE", help="the job's file of refusals --seed-job folds DIR into")
    a = ap.parse_args(argv)
    if a.seed_job is not None:
        if not a.into:
            ap.error("--seed-job needs --into")
        try:
            files, added = seed_job(a.seed_job, a.into)
        except (OSError, ValueError) as exc:
            print(f"refusals_ledger: {type(exc).__name__}: {' '.join(str(exc).split())[:160]}", file=sys.stderr)
            return 2
        print(f"refusals handed over: {files} file(s), {added} host(s) this job leaves alone (counts only)")
        return 0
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
