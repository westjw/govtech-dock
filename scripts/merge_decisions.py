#!/usr/bin/env python3
"""Resolve a rebase conflict in a decision file by keeping BOTH sides' keys.

    python3 scripts/merge_decisions.py --resolve      # inside a stopped rebase
    python3 scripts/merge_decisions.py --after-rebase # before the push, always
    python3 scripts/merge_decisions.py --carry PATH START MINE   # see carry()

WHY A RULING FROM A PHONE COULD VANISH WITH NO ERROR ANYWHERE. rule.js
commits a ruling to main the moment it is made. The nightly refresh runs for
minutes, and its push step said `git pull --rebase -X theirs`: on a conflict
the bot's version of the file wins wholesale. The bot's run touches the same
decision files (apply_web_rulings flips `applied` flags in placement_rulings
and web_founded_rulings), so a ruling committed while the bot was running
conflicted with the bot's copy of that file and was dropped - the phone had
said "1 ruling saved" and the commit existed, and the next build shipped a
rulings.json without it.

These files are dicts keyed by id. Two writers appending different keys is
not a conflict in any sense but git's, so this merges them the way the data
means: start from the side that includes the other person's writes (during a
rebase that is "ours", the upstream), overlay the keys the bot's commit
changed (its `applied` flags), and stage the result. Anything that is not a
JSON dict is left for a person - this refuses rather than guesses.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

# The dict decision files whose rule is "both sides' keys, the bot's flag
# changes overlay" (union below). Every OTHER data file is merged by
# merge_data.merge_text - the same rule the desk publisher uses: companies.json
# field by field (the desk changes posts_at, names and parents while the bot
# changes hiring; since 2026-09-28 both write it), crawl records by the later
# read, journals by line, the journal's archive by row (journal.resolve).
# Files a build draws (board.json, data/detail/...) take the bot's freshly
# built copy; the publisher redraws them from the merged inputs on its next
# cycle.
DECISION_FILES = {
    "data/placement_rulings.json", "data/vendor_scope_decisions.json",
    "data/web_merge_rulings.json", "data/web_founded_rulings.json",
    "data/web_user_rulings.json", "data/admin_dismissed.json",
    # the desk's logo rulings, keyed by company (2026-11-01)
    "data/logo_rulings.json",
}


def _show(stage: int, path: str) -> dict | None:
    r = subprocess.run(["git", "show", f":{stage}:{path}"], capture_output=True,
                       text=True, cwd=ROOT)
    if r.returncode != 0:
        return None
    try:
        d = json.loads(r.stdout)
    except json.JSONDecodeError:
        return None
    return d if isinstance(d, dict) else None


def union(base: dict | None, upstream: dict, replayed: dict) -> dict:
    """upstream's view, plus every key replayed CHANGED against the base.

    A key replayed did not touch keeps upstream's value (that is the other
    writer's ruling, kept). A key replayed changed - an `applied` flag, a
    `landed` stamp - takes replayed's value. A key only replayed has is added.
    Nested one level, because admin_dismissed is {queue: {key: rec}}.
    """
    out = dict(upstream)
    base = base or {}
    for k, v in replayed.items():
        if k not in out:
            out[k] = v
        elif isinstance(v, dict) and isinstance(out.get(k), dict) \
                and isinstance(base.get(k), dict) and not _is_record(v):
            out[k] = union(base.get(k), out[k], v)
        elif v != base.get(k):
            out[k] = v
    return out


def _is_record(d: dict) -> bool:
    """A ruling record, as opposed to a queue of them."""
    return any(k in d for k in ("on", "call", "applied", "year", "keep", "roles"))


def _text(stage: int, path: str) -> str | None:
    r = subprocess.run(["git", "show", f":{stage}:{path}"], capture_output=True,
                       text=True, cwd=ROOT)
    return r.stdout if r.returncode == 0 else None


def resolve() -> int:
    """Settle every conflicted path of a stopped rebase, or leave it for a
    person and return 1. During a rebase stage 2 is the upstream (a phone
    ruling, the desk publisher) and stage 3 is the bot's commit being
    replayed."""
    import merge_data
    r = subprocess.run(["git", "diff", "--name-only", "--diff-filter=U"],
                       capture_output=True, text=True, cwd=ROOT)
    conflicted = [p for p in r.stdout.split() if p]
    if not conflicted:
        print("nothing is conflicted")
        return 0
    rc = 0
    import journal
    # THE JOURNAL ARCHIVE (data/journal_archive/, one file per month) is
    # settled by row, after everything else - the live journal included,
    # which decides what is sealed. A sealed part is gzip, which _text()
    # cannot decode, and the conflicts a seal makes (a month sealed on one
    # side and appended to on the other; two seals of one month) are no
    # conflict at all row by row: upstream's files stand, and every row the
    # bot's commit had that they lack is filed by journal.py's own rules.
    archive = [p for p in conflicted if journal.is_archive_path(p)]
    for path in conflicted:
        if path in archive:
            continue
        if path in DECISION_FILES:
            base, ours, theirs = _show(1, path), _show(2, path), _show(3, path)
            if ours is None or theirs is None:
                print(f"  {path}: a side is not a JSON dict, left for a person", file=sys.stderr)
                rc = 1
                continue
            merged = union(base, ours, theirs)
            (ROOT / path).write_text(json.dumps(merged, indent=1, ensure_ascii=False) + "\n")
            subprocess.run(["git", "add", path], cwd=ROOT, check=True)
            print(f"  {path}: merged {len(ours)} + {len(theirs)} keys -> {len(merged)}")
            continue
        if merge_data.is_generated(path):
            bot = _text(3, path)
            if bot is None:
                subprocess.run(["git", "rm", "-q", "--cached", "--ignore-unmatch", path],
                               cwd=ROOT, check=True)
                (ROOT / path).unlink(missing_ok=True)
                print(f"  {path}: the bot's build has no such file; removed")
            else:
                (ROOT / path).write_text(bot)
                subprocess.run(["git", "add", path], cwd=ROOT, check=True)
                print(f"  {path}: the bot's freshly built copy")
            continue
        if path.startswith("assets/logos/"):
            # A LOGO FILE BOTH SIDES WROTE: a hand fetch_logos run pushed while
            # the nightly ran (it fetches logos since 2026-11-01). Upstream's
            # stands - a person ran it - and the bot's next run sees it on file.
            # existence only: a logo is binary, and _text() decodes
            if subprocess.run(["git", "cat-file", "-e", f":2:{path}"],
                              cwd=ROOT, capture_output=True).returncode != 0:
                subprocess.run(["git", "rm", "-q", "--cached", "--ignore-unmatch", path],
                               cwd=ROOT, check=True)
                (ROOT / path).unlink(missing_ok=True)
                print(f"  {path}: upstream removed it; removed")
            else:
                subprocess.run(["git", "checkout", "--ours", "--", path], cwd=ROOT, check=True)
                subprocess.run(["git", "add", path], cwd=ROOT, check=True)
                print(f"  {path}: upstream's copy")
            continue
        if path == "data/logo_log.json":
            # A RECORD OF ATTEMPTS, not a ruling: both sides' companies are
            # kept, and where both looked at one, upstream's entry stands, to
            # match the logo file kept above.
            base, ours, theirs = _show(1, path), _show(2, path), _show(3, path)
            if ours is None or theirs is None:
                print(f"  {path}: a side is not a JSON dict, left for a person", file=sys.stderr)
                rc = 1
                continue
            merged = dict(theirs)
            for k, v in ours.items():
                if base is None or base.get(k) != v or k not in merged:
                    merged[k] = v
            (ROOT / path).write_text(json.dumps(merged, indent=1, ensure_ascii=False) + "\n")
            subprocess.run(["git", "add", path], cwd=ROOT, check=True)
            print(f"  {path}: merged attempts, upstream's where both looked")
            continue
        if not path.startswith("data/"):
            print(f"  {path}: not a data file, left for a person", file=sys.stderr)
            rc = 1
            continue
        # the bot's commit is carried onto the upstream, whose formatting wins
        text, conflicts = merge_data.merge_text(path, _text(1, path), _text(3, path),
                                                _text(2, path))
        if conflicts:
            for c in conflicts[:12]:
                print(f"  {path}: {c}", file=sys.stderr)
            rc = 1
            continue
        if text is None:
            subprocess.run(["git", "rm", "-q", "--cached", "--ignore-unmatch", path],
                           cwd=ROOT, check=True)
            (ROOT / path).unlink(missing_ok=True)
        else:
            (ROOT / path).write_text(text)
            subprocess.run(["git", "add", path], cwd=ROOT, check=True)
        print(f"  {path}: merged record by record")
    if archive:
        # IN A REBASE stage 2 is the upstream (main). IN A MERGE it is HEAD,
        # whichever branch that is: passing 2 in a merge of main into a
        # branch let the branch's sealed file stand over main's (2026-11-24
        # second review). A merge asks journal.main_side, as journal.py
        # --resolve does, and is refused when neither side is main.
        merging = subprocess.run(["git", "rev-parse", "-q", "--verify", "MERGE_HEAD"],
                                 cwd=ROOT, capture_output=True).returncode == 0
        up = journal.main_side(ROOT) if merging else 2
        if up is None:
            print("  the journal archive: in this merge neither HEAD nor MERGE_HEAD is main, so "
                  "there is no telling whose archive files stand; left for a person: "
                  "python3 scripts/journal.py --resolve --upstream 2 (HEAD's stand) or 3 "
                  "(MERGE_HEAD's)", file=sys.stderr)
            return 1
        try:
            print("  " + journal.resolve(ROOT, archive, upstream=up))
        except Exception as exc:                                # noqa: BLE001
            print(f"  the journal archive could not be settled ({exc}); left for a "
                  f"person: python3 scripts/journal.py --resolve", file=sys.stderr)
            rc = 1
    return rc


def after_rebase() -> int:
    """The board and the job ads in step again, before a push. Run by every
    push step whose commit may carry data/board.json or data/jd/ (refresh, role
    review, conference scrub), after its `git pull --rebase`, WHETHER OR NOT
    anything conflicted: git joins two edits of one file cleanly without asking
    the resolver, and the board can be the only file that did conflict.

    The bot's board stands whole in a rebase, so ads that reached main while a
    crawl ran are on no posting of it (jd_store.settle says what that did to
    the night after). What settle() changes is folded into the bot's own commit;
    where the rebase left none of ours on top (it was all on main already) it
    is a commit of its own, because amending would rewrite main's.

    Returns 1 with the board and the ads still out of step, which stops the
    push for a person: pushed, they would stop every job after this one."""
    def git(*args) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    path, jd_dir = ROOT / "data" / "board.json", ROOT / "data" / "jd"
    if not path.exists():
        print("  no data/board.json: no ads to put in step")
        return 0
    import jd_store
    try:
        board = json.loads(path.read_text())
    except ValueError as exc:
        print(f"  data/board.json does not parse ({exc}): left for a person", file=sys.stderr)
        return 1
    did = jd_store.settle(jd_dir, board)
    if did["left"]:
        print(f"  the board and data/jd are out of step and could not be put right; nothing is pushed "
              f"({len(did['left'])} problem(s)):", file=sys.stderr)
        for line in did["left"][:12]:
            print(f"    {line}", file=sys.stderr)
        return 1
    if did["marks"]:
        # build_board's and quick_rebuild's own serialisation
        path.write_text(json.dumps(board, indent=1) + "\n")
    if not (did["marks"] or did["wrote"] or did["removed"]):
        print("  the board and data/jd are in step")
        return 0
    git("add", "-A", "--", *[p for p in ("data/board.json", "data/jd")
                             if (ROOT / p).exists() or git("ls-files", "--", p).stdout.strip()])
    ours = git("rev-list", "--count", "origin/main..HEAD")
    if ours.returncode == 0 and ours.stdout.strip() == "0":
        r = git("commit", "-q", "-m", "chore: the board re-marked for the ads on main")
    else:
        r = git("commit", "-q", "--amend", "--no-edit", "--allow-empty")
    if r.returncode != 0:
        print(f"  the settled board could not be committed: {r.stderr.strip()[-300:]}", file=sys.stderr)
        return 1
    print(f"  the board put in step with data/jd after the rebase: marks {'re-drawn' if did['marks'] else 'as they were'}, "
          f"{did['wrote']} ad file(s) rewritten, {did['removed']} removed, {did['dropped']} ad(s) dropped")
    return 0


# WHAT --carry MAY PUT ONTO MAIN, and how each file is written: an allow-list,
# each with its writer's own format (page_reader.save_cache: indent 1, sorted
# keys, unescaped), so a carried file is the bytes the next night writes.
CARRY = {"data/page_reads.json": {"indent": 1, "sort_keys": True, "ensure_ascii": False}}


def _doc(path) -> object:
    """A file's JSON, "absent" for no file, None for one that is not JSON."""
    try:
        return json.loads(pathlib.Path(path).read_text())
    except FileNotFoundError:
        return "absent"
    except (OSError, ValueError):
        return None


def carry(path: str, start_file: str, mine_file: str) -> int:
    """Carry the records a run changed in `path` onto the working tree's copy
    of it (main as it is now), record by record, keeping every record main has.

        python3 scripts/merge_decisions.py --carry data/page_reads.json START MINE

    START is the file as the run began (its checkout, $GITHUB_SHA) and MINE as
    the run left it. refresh.yml's last step keeps the page reader's answers
    on a night the data commit did not happen; it copied MINE over main's, so
    a record main gained since START was silently lost (review, 2026-12-08:
    START {c1}, main {c1, c5}, the run {c1, c9}; main ended {c1, c9}).

    THE RULE IS merge_data's, the one a conflicted rebase is settled by
    (resolve, above): a record changed on one side takes that side's, a record
    added on either side is added. A record BOTH sides changed differently
    keeps MAIN's, and is named: another writer's record is never overwritten,
    and the run's answer for that page is asked again on a later night. The
    data commit stops for a person there; this step is the night's last
    chance to keep the run's other answers and its bill, so it does not.

    Returns 1, writing nothing, for a file not on the CARRY list or a side
    that is not a JSON object."""
    import merge_data
    if path not in CARRY:
        print(f"  {path}: not a file --carry may put onto main ({', '.join(sorted(CARRY))})",
              file=sys.stderr)
        return 1
    start, mine, main = _doc(start_file), _doc(mine_file), _doc(ROOT / path)
    start = {} if start == "absent" else start
    main = {} if main == "absent" else main
    if not all(isinstance(d, dict) for d in (start, mine, main)):
        print(f"  {path}: a side is not a JSON object; main's copy is left as it is",
              file=sys.stderr)
        return 1
    merged, conflicts = merge_data.merge_dict(start, mine, main, path)
    for c in conflicts:
        print(f"  {c}: main's record stands", file=sys.stderr)
    (ROOT / path).write_text(json.dumps(merged, **CARRY[path]) + "\n")
    changed = sum(1 for k in set(mine) | set(start) if mine.get(k) != start.get(k))
    print(f"  {path}: carried the {changed} record(s) the run changed (added, rewrote or "
          f"dropped) onto main's {len(main)}; {len(merged)} now")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--resolve", action="store_true")
    ap.add_argument("--after-rebase", action="store_true",
                    help="after the rebase and before the push: the board's ad marks and data/jd in step")
    ap.add_argument("--carry", nargs=3, metavar=("PATH", "START", "MINE"),
                    help="carry the records a run changed in PATH (START to MINE) onto "
                         "the working tree's PATH, record by record")
    a = ap.parse_args()
    if a.carry:
        return carry(*a.carry)
    if a.after_rebase:
        return after_rebase()
    if not a.resolve:
        ap.error("--resolve, inside a stopped rebase, or --after-rebase before the push")
    return resolve()


if __name__ == "__main__":
    sys.exit(main())
