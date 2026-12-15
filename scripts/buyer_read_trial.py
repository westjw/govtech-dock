#!/usr/bin/env python3
"""A trial of the role review's BUYER READ, by hand, on ads a person already has.

    python3 scripts/buyer_read_trial.py ADS.json                  # at most $1.00
    python3 scripts/buyer_read_trial.py ADS.json --max-usd 0.50
    python3 scripts/buyer_read_trial.py ADS.json --dry            # the prompts' size and worst case; asks nothing

WHY. The owner said yes to the buyer read on 2026-12-15 ("yes, build the model read"), and
it ships switched off until the groups sheet lands (review_roles.BUYER_PHASE). Before it is
switched on, this asks the model the buyer phase's EXACT question about ads already in
hand, checks every quote with the phase's own code, and prints, opening by opening, the
groups the model names against the groups the hand-written matcher names: where they
disagree is what a person reads before trusting either.

ADS.json is a JSON list, or JSON lines, of rows {opening_id, company, title, ad}, with an
optional "extras": [groups] (the company's extras in another group; the disagreement is
then judged on those alone, as the board files them). THAT FILE MUST BE OUTSIDE THE
REPOSITORY: the repository is public, so a path inside it is refused (exit 2) before it
is read, and this script never writes an ad anywhere.

THE SAME READ AS THE NIGHTLY PHASE: review_roles.buyer_system (the owner's rule word for
word, every group in data/schema.json), buyer_message (each ad cut at BUYER_AD_CAP and
fenced as untrusted), and review_roles.ask_buyers (BUYER_CHUNK openings a call per
company, an answer cut off at max_tokens asked again in halves, and ground_buyers: a
quote of at least three words or fifteen characters, found as whole words in THAT
opening's title and ad, holding that group's buyer words in the ad's own spelling). The
matcher is placements.buyers_named on the title and the ad, as the crawl reads them
(buyers_in_ad).

SPEND: only through scripts/llm.py with the API key (the house rule: API credits only),
logged as kind role-review-buyer-trial (so the nightly's day cap never counts it), each
call asked about BEFORE it is made against --max-usd (default $1.00, never past llm.py's
own cap). No key: nothing is asked, and it says so. A request that comes back with
nothing stops the trial.
"""
from __future__ import annotations

import argparse
import collections
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import llm                                      # noqa: E402
import placements                               # noqa: E402
import review_roles as rr                       # noqa: E402

KIND_TRIAL = "role-review-buyer-trial"
MAX_USD = 1.00


def in_repo(path) -> bool:
    """Is `path`, every link followed, the repository or inside it?"""
    p, root = pathlib.Path(path).resolve(), ROOT.resolve()
    return p == root or root in p.parents


def load_rows(path: pathlib.Path) -> list[dict]:
    """The rows of ADS.json (a list, or one JSON object a line), each with an opening_id,
    a title and an ad; anything else is set aside, and said."""
    text = path.read_text()
    try:
        got = json.loads(text)
        rows = got if isinstance(got, list) else [got]
    except ValueError:
        rows = []
        for line in text.splitlines():
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    rows.append(None)
    out, bad, seen = [], 0, set()
    for r in rows:
        ok = (isinstance(r, dict) and isinstance(r.get("opening_id"), str) and r["opening_id"]
              and isinstance(r.get("title"), str) and isinstance(r.get("ad"), str) and r["ad"].strip()
              and r["opening_id"] not in seen)
        if not ok:
            bad += 1
            continue
        seen.add(r["opening_id"])
        out.append(r)
    if bad:
        print(f"set aside {bad} row(s) with no opening_id, title or ad (or an opening_id twice)")
    return out


def trial(rows: list[dict], schema: dict, budget: rr.Budget) -> dict:
    """{opening_id: {model, matcher, quotes, read}} for the rows read, and the run's counts:
    the phase's question and checks, chunked by company. Prints nothing."""
    patterns = placements.buyer_patterns(schema)
    groups = rr.buyer_groups(schema)
    system = rr.buyer_system(schema)
    by: dict = collections.defaultdict(list)
    for r in rows:
        by[str(r.get("company") or r["opening_id"].split("::")[0])].append(r)
    out: dict = {}
    counts = {"voided": collections.Counter(), "cut_off": 0}
    for company, its in sorted(by.items()):
        if budget.stopped:
            break
        items = [{"opening_id": r["opening_id"], "title": r["title"], "ad": rr.buyer_ad(r["ad"])} for r in its]
        got, tried = rr.ask_buyers({"id": company, "name": company}, items, system, groups, patterns, budget,
                                   KIND_TRIAL, counts)
        for it in items:
            if it["opening_id"] not in got and it["opening_id"] not in tried:
                continue                     # not asked: the trial stopped first
            named = got.get(it["opening_id"])
            out[it["opening_id"]] = {"read": named is not None,
                                     "model": sorted({n["group"] for n in named or []}),
                                     "quotes": {n["group"]: n["quote"] for n in named or []}}
    for r in rows:
        got = out.setdefault(r["opening_id"], {"read": False, "model": [], "quotes": {}, "unasked": True})
        got["matcher"] = sorted(placements.buyers_named(f"{r['title']}\n{r['ad']}", patterns))
        extras = [g for g in r.get("extras") or [] if isinstance(g, str)]
        scope = set(extras) if extras else set(groups)
        got["agree"] = (set(got["model"]) & scope) == (set(got["matcher"]) & scope)
        got["title"], got["company"] = r["title"], r.get("company") or ""
    return {"rows": out, "voided": counts["voided"], "cut_off": counts["cut_off"]}


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("file", help="a JSON list or JSON lines of {opening_id, company, title, ad} (outside the repo)")
    ap.add_argument("--max-usd", dest="max_usd", type=float, default=MAX_USD,
                    help=f"dollars the trial may spend, checked before every call (default {MAX_USD:.2f})")
    ap.add_argument("--max-calls", dest="max_calls", type=int, default=100, help="calls the trial may make")
    ap.add_argument("--dry", action="store_true", help="say what would be asked and its worst case; ask nothing")
    a = ap.parse_args(argv)
    if in_repo(a.file):
        print(f"refused: {a.file} is inside the repository, which is public; keep the ads file outside it "
              f"(nothing was read)")
        return 2
    rows = load_rows(pathlib.Path(a.file))
    if not rows:
        print("no rows to read")
        return 1
    schema = json.loads((rr.sr.DATA / "schema.json").read_text())
    if a.dry or not llm.key():
        system = rr.buyer_system(schema)
        worst = sum(rr.estimate(system, rr.buyer_message({"id": "x", "name": "x"},
                                                        [{"opening_id": r["opening_id"], "title": r["title"],
                                                          "ad": rr.buyer_ad(r["ad"])}]), rr.buyer_room(1))
                    for r in rows)
        print(f"{len(rows)} opening(s); worst case about ${worst:.2f} asked one at a time (less in chunks); "
              f"the system prompt is {len(system):,} characters")
        if not a.dry:
            print("no ANTHROPIC_API_KEY set: nothing asked.")
        return 0
    budget = rr.Budget(max_calls=a.max_calls, max_usd=min(max(0.0, a.max_usd), llm.MAX_SPEND), max_pages=0,
                       max_profiles=0, staff_usd=0.0, buyer_usd=0.0)
    budget.cap_name = "the trial's cap (--max-usd)"
    got = trial(rows, schema, budget)
    res = got["rows"]
    for oid in sorted(res):
        r = res[oid]
        mark = "  " if r["agree"] else "! "
        said = "not read" if not r["read"] else (", ".join(r["model"]) or "none")
        print(f"{mark}{oid}\n    model  : {said}\n    matcher: {', '.join(r['matcher']) or 'none'}")
        for g, q in sorted(r["quotes"].items()):
            print(f"      {g}: \"{q}\"")
    read = [r for r in res.values() if r["read"]]
    dis = [oid for oid, r in sorted(res.items()) if r["read"] and not r["agree"]]
    print(f"\n{len(read)} of {len(res)} read; {len(read) - len(dis)} agree with the matcher, {len(dis)} disagree"
          + (f": {', '.join(dis)}" if dis else ""))
    for why, n in sorted(got["voided"].items()):
        print(f"code check: {n} {why}")
    if got["cut_off"]:
        print(f"{got['cut_off']} answer(s) cut off at max_tokens, asked again in halves")
    print(f"spent ${budget.usd:.4f} of ${budget.max_usd:.2f} in {budget.calls} call(s) to {rr.MODEL}"
          + (f"; stopped: {budget.stopped}" if budget.stopped else ""))
    return 1 if budget.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
