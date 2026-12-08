#!/usr/bin/env python3
"""Which companies are actually pushing right now, from our own snapshots.

    python3 scripts/momentum.py
    python3 scripts/momentum.py --json

A badge saying "active" is better than a number saying "247 clicks", and not
only because it reads better. A click counter measures OUR TRAFFIC. This
measures THEIR HIRING, which is the thing a job seeker actually wants to know
and the thing this board is uniquely able to see: 13 daily snapshots of every
posting at 2,113 companies.

It also means no visitor is tracked to produce it. Nothing is counted about the
person reading the page.

EIGHT RULES, AND EACH ONE EXISTS BECAUSE THE OBVIOUS VERSION IS WRONG.

1. THE BASELINE MUST BE COMPARABLE. Posting ids gained a url+location hash on
   2026-08-23, so the 08-22 and 08-23 snapshots share not one id in three
   thousand. Diffing across that boundary reports every posting as new: the
   first run of this reported Palantir +307 and Samsara +217, which is a schema
   change wearing a hiring boom's clothes. Walk forward to the oldest snapshot
   that genuinely overlaps.

2. COUNT FROM THE SNAPSHOT, NOT THROUGH TODAY'S BOARD. Looking up the baseline
   ids in the current posting list silently drops everything that has since
   come off, so the "before" number is only what survived. That produced
   "Samsara went from 0 to 217". The posting id is company::title::hash, so the
   snapshot can be counted on its own.

3. A COMPANY WE COULD NOT READ BEFORE IS NOT A COMPANY THAT WAS NOT HIRING.
   This is the one that matters. Granicus reads 0 to 53 and Adobe 0 to 9 over
   the last week, and neither of them started hiring last week: we started
   READING THEM. Publishing that as their momentum would be printing our own
   crawler's history as somebody else's news, which is the same error as
   reporting a page we could not read as a company with no jobs. A company
   with no postings at the baseline is excluded, because from a snapshot alone
   "they had none" and "we could not see them" are indistinguishable.

4. EVERY SLED ROLE ON THE BOARD, since 2026-12-08. It was quota-carrying
   roles only ("a company opening nine engineering reqs is not news to a
   seller") while the board was a sellers' board; the owner opened it on
   every SLED role that day ("the point of sledjobs is bigger than just
   sales"), and a company opening nine engineering reqs is news to the
   engineers who read it now. Both sides are still counted on one basis:
   every title in the snapshot.

5. COUNT OPENINGS, NOT ROWS. This one shipped wrong and put a false badge on a
   real company. Mueller Water Products went 4 quota-carrying rows to 6 and
   lit up - but that is 4 openings to 5, one new requisition, under the floor.
   The sixth row was an existing job relisted in another city. CLAUDE.md says
   the headline counts openings not rows, for exactly this reason, and a badge
   is a leaderboard with one row on it.

6. A NIGHT WE STARTED READING MORE OF A BOARD IS NOT A NIGHT THEY HIRED.
   Rule 3 covers a company we could not read at all; this is the same error
   at a nonzero baseline. On 2026-09-02 the crawler began reading whole
   boards: Motorola Solutions went from 33 openings to 357 overnight, ZOLL 34
   to 120, Xylem 31 to 183. The badge then read "23 quota-carrying roles on
   2026-08-23, 62 now" for Motorola, whose quota-carrying openings had FALLEN
   from 69 since the night its board was read in full. Clearing sled_only on
   2026-10-08 did it again (Arrive 0 to 79). So a night on which a company's
   openings of every family grew by JUMP_ADDED and by half again, against the
   last night it had any, moves that company's baseline to that night.
   Counted over all families, because coverage is what changed, not selling.
   It will also swallow a real surge that lands in one night; a missed badge
   is the cheaper mistake.

7. A ROLE LET IN FROM WAITING IS NOT A ROLE THEY JUST OPENED. Since
   2026-12-08 a role the board cannot yet place in SLED waits off the board
   (data/held_roles.json) and comes on when its company is understood. That
   is rule 6's error in a smaller size: a company profiled government-first
   moves four waiting engineers on in one night, under JUMP_ADDED, and the
   badge would call it hiring. So a posting on the board now that the
   baseline snapshot did not hold counts only if the board first READ it
   after the baseline, shown or waiting. A let-in role is dated the night it
   first shows (first_seen, which the alerts mail by), and carries the night
   it first waited beside it (`waited_since`, build_board.carry_waited_since);
   the earlier of the two is the one read here, so a role that waited since
   before the baseline is left out of `now`. A posting the board holds no
   date for counts, as before.

8. NOW IS WHAT THE BOARD SHOWS (2026-12-08). `now` came from the newest
   snapshot alone, and a redraw (quick_rebuild) changes the board without
   writing one. The redraw to every SLED role kept 3,038 of that night's
   15,116 ids, and the next build badged 56 companies, 26 of them with no role
   on the board: EagleView "2 open roles on 2026-09-04, 12 now" with none
   shown, its 12 all waiting. So the newest snapshot's ids count only where
   board.json still carries them, and every id counted then has the board's
   first_seen for rule 7 to date. Rule 2 is unchanged: the baseline is still
   counted off its own snapshot.

WHAT IT SAID ON 2026-12-08, re-derived rather than remembered: on the
2026-12-07 board, whose snapshots reach back comparably to 2026-09-04, 57
companies qualify counting every title (EagleView 2 -> 12, SAP Concur 2 -> 11)
where 14 qualified counting sellers only. That board still carried roles the
board now keeps waiting; once it carries SLED roles only, the older snapshots
hold more than today's and fewer companies qualify until the history
deepens. Run it rather than quoting this paragraph - an earlier version of it
said "exactly one company qualifies, by one role" and stayed on the page after
the code could no longer produce that answer at all. MIN_ADDED is 2, so "by one role" describes an outcome this
module forbids; it also said the badge stays dark while the badge was lit on
three companies, one of them wrongly.
"""
from __future__ import annotations

import argparse
import collections
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import roles  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

# Two snapshots that share less than this fraction of ids are not two readings
# of the same board. See rule 1.
COMPARABLE = 0.2

# Below this a "surge" is one requisition, which every company posts sometimes.
# It is a floor on the CHANGE, not on the company's size: a two-person vendor
# going from one seller to three is the news, and a giant adding three to two
# hundred is not.
MIN_ADDED = 2
MIN_GROWTH = 0.5          # and it has to be half again as many, at least

# A one-night rise this large, in openings of every family, is a change in what
# we read. See rule 6. On the nights of known coverage changes (09-02, 10-08)
# the rises ran +16 to +324; a night's ordinary churn at one company is a few.
JUMP_ADDED = 15
JUMP_GROWTH = 0.5


def load(p: pathlib.Path):
    try:
        return json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def snapshots() -> list[tuple[str, set]]:
    out = []
    for f in sorted((DATA / "history").glob("*.json")):
        d = load(f)
        if d and isinstance(d.get("ids"), list):
            out.append((d.get("date") or f.stem, set(d["ids"])))
    return out


def _title_of(pid: str) -> str:
    """The title out of a posting id.

    `company::title::hash`, and the title itself can contain a colon, so it is
    everything between the first and last separator rather than field [1].
    """
    parts = pid.split("::")
    return "::".join(parts[1:-1]) if len(parts) >= 3 else (
        parts[1] if len(parts) == 2 else "")


def per_company(ids: set, quota_only: bool = False) -> collections.Counter:
    """OPENINGS per company id, read straight off the snapshot. See rule 2.

    RULE 5, AND IT IS THE SAME RULE THE HEADLINE HAS FOLLOWED ALL ALONG. This
    counted posting ROWS, and CLAUDE.md's most-repeated instruction is that
    the headline counts OPENINGS, not rows, because Xplor advertised one
    requisition in 93 cities and counting rows put a single advertisement
    third on a leaderboard of the biggest pushes in the market.

    A badge is a leaderboard with one row. Mueller Water Products went from 4
    quota-carrying rows to 6 and lit the badge - but 4 rows were 4 openings
    and 6 rows are 5 openings, so the real change is ONE requisition, under
    MIN_ADDED, and the badge fired because somebody relisted an existing job
    in a second city. It shipped that way, on a public page, as a claim about
    a real company's hiring.

    The posting id is company::title::hash, so the opening is recoverable from
    the snapshot alone - the same property rule 2 relies on. Counting the set
    of distinct titles is what "how many jobs do they have open" means.

    BOTH SIDES MUST BE COUNTED THE SAME WAY, and the first version of this was
    not. It took `keep=quota`, a set of TODAY's quota-carrying posting ids, and
    the caller passed it for `now` and omitted it for `was` - so the comparison
    was quota-roles-today against all-roles-then. 125 companies came out with a
    negative `added` and the function returned nobody. That empty output was
    reported as "the honest empty"; it was arithmetic error wearing honesty's
    clothes, which is worse than a wrong number because it argues for itself.

    A set of today's ids cannot answer "was this a seller req in August" - the
    posting may be gone. But the id CONTAINS the title, and classify is the
    same rule the board uses, so the question can be asked of both snapshots
    identically. That is the only basis on which a difference means anything.
    """
    openings: dict[str, set] = collections.defaultdict(set)
    for i in ids:
        t = _title_of(i)
        if quota_only and not roles.is_quota_carrying(t):
            continue
        openings[i.split("::")[0]].add(t)
    return collections.Counter({k: len(v) for k, v in openings.items()})


def coverage_jumps(snaps: list[tuple[str, set]]) -> dict[str, str]:
    """{company id: the last night its openings jumped}, per rule 6.

    Measured against the last night the company had ANY openings, so a board
    that failed for a night and came back is not a jump, and one that was
    hidden for a month and came back larger is.
    """
    last: dict[str, int] = {}
    out: dict[str, str] = {}
    for date, ids in snaps:
        for cid, n in per_company(ids).items():
            before = last.get(cid, 0)
            if n - before >= JUMP_ADDED and n >= before * (1 + JUMP_GROWTH):
                out[cid] = date
            last[cid] = n
    return out


def surge() -> dict:
    """The comparable window, whatever length it happens to be.

    THIS TOOK A `window_days: int = 7` PARAMETER AND IGNORED IT. Nothing
    passed one, and passing 30 would have returned the identical answer,
    because rule 1 decides the window: walk back to the oldest snapshot that
    still shares ids with today and stop. A caller reading the signature would
    have believed they were asking about a week.

    The real window is a fact about our own history, not a setting - it is
    eight days today because that is how far back the id scheme reaches, and
    it lengthens on its own. `since` is returned so a reader never has to
    assume it, and every caller prints it.
    """
    snaps = snapshots()
    if len(snaps) < 2:
        return {"ready": False,
                "why": "fewer than two snapshots; there is nothing to compare"}
    today, now_ids = snaps[-1]
    board = load(DATA / "board.json") or {}
    # rule 8: `now` is what the board shows. A redraw since the snapshot took roles
    # off the board (2026-12-08: 12,078 of its 15,116 ids now wait), and the badge
    # counted them.
    if isinstance(board.get("postings"), list):
        now_ids = now_ids & {p.get("id") for p in board["postings"] if isinstance(p, dict)}
    base = None
    for date, ids in snaps[:-1]:
        if not ids or not now_ids:
            continue
        if len(ids & now_ids) / min(len(ids), len(now_ids)) >= COMPARABLE:
            base = (date, ids)
            break
    if base is None:
        return {"ready": False,
                "why": "no snapshot on file is comparable with today; the "
                       "posting id scheme changed and nothing since is old "
                       "enough to diff against"}
    base_date, base_ids = base

    names = {o["id"]: o["name"] for o in board.get("organizations", [])}

    # rule 4: every title, on both sides
    was = per_company(base_ids)
    # rule 6: a company whose coverage jumped after the window opened is
    # measured from the night it jumped
    jumps = {cid: d for cid, d in coverage_jumps(snaps).items() if d > base_date}
    on = dict(snaps)
    then = {d: per_company(on[d]) for d in set(jumps.values())}
    # rule 7: `now` as it stands against each baseline night, without the
    # postings that night did not hold and the board had read before it,
    # shown (first_seen) or waiting (waited_since)
    first = {p.get("id"): min(filter(None, (p.get("first_seen"), p.get("waited_since"))), default="")
             for p in board.get("postings", []) if isinstance(p, dict)}

    def arrived(night: str, held: set) -> collections.Counter:
        return per_company({i for i in now_ids
                            if i in held or not first.get(i) or first[i] > night})
    now_at = {d: arrived(d, on[d]) for d in {base_date, *jumps.values()}}

    rows = []
    for cid in set(per_company(now_ids)):
        since = jumps.get(cid, base_date)
        n = now_at[since].get(cid, 0)
        before = (then[since] if since in then else was).get(cid, 0)
        if before == 0:
            continue                      # rule 3
        added = n - before
        # max(before, 1) so removing the rule-3 exclusion above produces a
        # WRONG ANSWER rather than a ZeroDivisionError. A guard whose removal
        # crashes cannot be mutation-tested, and a crash is not the failure
        # anybody would actually ship - the failure is a company being called
        # active because we started reading it.
        if added < MIN_ADDED or added / max(before, 1) < MIN_GROWTH:
            continue
        rows.append({"id": cid, "name": names.get(cid, cid),
                     "since": since,
                     "was": before, "now": n, "added": added,
                     "growth": round(added / max(before, 1), 2)})
    rows.sort(key=lambda r: (-r["growth"], -r["added"]))
    return {"ready": True, "since": base_date, "on": today,
            "days": len(snaps), "companies": rows}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = surge()
    if a.json:
        print(json.dumps(r, indent=1))
        return 0
    if not r["ready"]:
        print(r["why"])
        return 0
    if not r["companies"]:
        # THE HONEST EMPTY. Not "no companies are hiring" - that would be a
        # claim about the market. This is a claim about the window: seven days
        # of comparable history is not long enough for a surge to show, and
        # saying so is the same discipline as the weekly report refusing to
        # dress a quiet week as a good one.
        print(f"nothing to call active yet.\n")
        print(f"  {r['days']} snapshots on file, comparable back to {r['since']}.")
        print(f"  No company we can read at both ends has grown its "
              f"open\n  roles by {int(MIN_GROWTH*100)}% and at least "
              f"{MIN_ADDED} roles in that window.")
        print(f"\n  That is a fact about the window, not about the market. The "
              f"badge\n  switches itself on as the history deepens.")
        return 0
    print(f"active since {r['since']} ({r['days']} snapshots on file)\n")
    for c in r["companies"]:
        print(f"  {c['name'][:30]:32} {c['was']:>3} -> {c['now']:<3} "
              f"(+{c['added']}, {c['growth']:.0%})"
              + (f"  from {c['since']}" if c["since"] != r["since"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
