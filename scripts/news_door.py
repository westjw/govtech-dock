#!/usr/bin/env python3
"""Hold what data/news.json already stores to the door as it stands today.

    python3 scripts/news_door.py              # look only: what would leave, per company
    python3 scripts/news_door.py --write      # take it out of data/news.json
    python3 scripts/news_door.py --id sepco   # one company

NO NETWORK AND NO MODEL: it reads data/news.json, and with --write also marks
data/site_pages_index.json (below). Nothing else.

WHY THIS EXISTS. An item's date sticks once it is stored (news.merge_items), so
a rule added to the door reaches a stored item only when its newsroom is read
again - and a rule about DATES never reaches it at all, because the stored date
is the one that is kept. On 2026-12-24 the store held 893 items at 96 companies
on a machine-read date five or more of that company's items shared (the first
datePublished in a blog's JSON-LD, a sidebar's <time>, a site-wide
article:published_time), 69 headlines that were a card's furniture, and 556
items repeating a headline their company already showed. Taking them out is
what lets the next sweep read them from nothing, with the reader as it is now,
instead of keeping a wrong date for ever.

WHAT IT ASKS is news.shelf_door, the same function the sweep's merge applies,
with nothing known to be printed: this command has no newsroom page in front of
it, so rule 7's "unless a newsroom page prints that day" cannot excuse a
cluster here. A busy day that was real comes back on the next sweep, dated from
the page's own text. Nothing is re-dated, re-worded or added; an item either
stands as stored or leaves.

AND THE NEXT SWEEP IS ASKED TO READ THEIR ARTICLES. On GitHub an article is
fetched only when its newsroom page changed, so an item taken out for its date
or its headline would wait for the company's next post before anything read
its own page. --write therefore forgets the stored sha of those companies'
newsroom pages in the committed index (news.ask_again, the same thing the
sweep's own merge does): the next sweep takes each for changed and follows its
articles, fetch_profiles.NEWS_ITEMS at most per newsroom, once.

A company left with nothing is recorded none_found, as the sweep's merge
records a newsroom that was read and held nothing that stands. checked_on is
not moved: nothing was checked.
"""
from __future__ import annotations

import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import news                                                     # noqa: E402

RULES = {"5": "furniture", "7": "shared machine date", "8": "repeated headline"}


def hold(store: dict, ids: list | None = None) -> dict:
    """Apply the shelf door to `store` in place. Returns {company id: {rule: n}}
    for every company that lost an item."""
    out: dict = {}
    for cid in sorted(ids or store):
        rec = store.get(cid)
        if not isinstance(rec, dict) or not rec.get("items"):
            continue
        kept, refused = news.shelf_door(rec["items"], set())
        if not refused:
            continue
        tally: dict = {}
        for it in refused:
            rule = str(it.get("why") or "?").split(".")[0]
            tally[rule] = tally.get(rule, 0) + 1
        rec["items"] = sorted(kept, key=lambda x: x["date"], reverse=True)
        if not rec["items"] and rec.get("state") == "items":
            rec["state"] = "none_found"
        out[cid] = tally
    return out


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true", help="write data/news.json (default: look only)")
    ap.add_argument("--id", action="append", default=[], help="only this company (repeatable)")
    a = ap.parse_args(argv)
    store = news.read_store()
    before = sum(len(r.get("items") or []) for r in store.values() if isinstance(r, dict))
    with_items = sum(1 for r in store.values() if isinstance(r, dict) and r.get("items"))
    gone = hold(store, a.id or None)
    rules = sorted({k for t in gone.values() for k in t})
    print(f"{'company':34} " + " ".join(f"{RULES.get(k, 'rule ' + k):>19}" for k in rules) + f" {'left':>5}")
    for cid, t in sorted(gone.items(), key=lambda kv: (-sum(kv[1].values()), kv[0])):
        print(f"{cid[:34]:34} " + " ".join(f"{t.get(k, 0):19}" for k in rules)
              + f" {len(store[cid]['items']):5}")
    total = {k: sum(t.get(k, 0) for t in gone.values()) for k in rules}
    emptied = sum(1 for cid in gone if not store[cid]["items"])
    print(f"\n{sum(total.values())} of {before} item(s) at {len(gone)} of {with_items} companies fail "
          f"the door: " + ", ".join(
              f"{n} {RULES.get(k, 'rule ' + k)} at {sum(1 for t in gone.values() if t.get(k))} companies"
              for k, n in total.items()) + f"; {emptied} companies are left with none")
    if not a.write:
        print("LOOKED ONLY. Re-run with --write to take them out of data/news.json.")
        return 0
    news.write_store(store)
    print(f"wrote {news.STORE.name}: {before - sum(total.values())} item(s) stand")
    again = [cid for cid, t in gone.items() if any(k + "." in news.REREAD_RULES for k in t)]
    idx = news.fp.index()
    n = news.ask_again(idx, again)
    if n:
        news.fp.save_index(idx)
    print(f"{n} newsroom page(s) at {len(again)} companies will have their articles followed "
          f"again on the next sweep ({news.fp.INDEX.name})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
