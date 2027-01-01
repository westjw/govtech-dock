#!/usr/bin/env python3
"""Hold what data/news.json already stores to the door as it stands today.

    python3 scripts/news_door.py                    # look only: what would leave, per company
    python3 scripts/news_door.py --write            # take furniture and repeated headlines out
    python3 scripts/news_door.py --dates            # look: the shared machine dates as well
    python3 scripts/news_door.py --dates --write    # ... and take those out too
    python3 scripts/news_door.py --dates --not crimewatch --write
    python3 scripts/news_door.py --id sepco         # one company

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

WHAT IT ASKS is news.shelf_door, the same function the sweep's merge applies:
furniture (rule 5, which includes a label several different stories were
headed with) and one story at several addresses (rule 8). Nothing is re-dated
or added; an item stands as stored or leaves, but for one thing: a real headline
with a card's date and reading time glued to it stands without them.

THE SHARED MACHINE DATES (RULE 7) ARE LISTED, AND LEAVE ONLY WITH --dates. The
sweep asks rule 7 once, of an item it is reading for the first time, with the
newsroom page and the article in front of it; a real busy day is excused there
by what those pages print. This command has no page in front of it, so here
nothing can excuse a cluster except what a sweep already recorded on the item
(date_printed). The first run of this command (2026-12-24) took rule 7 out
with the rest: 722 items at 80 companies, and with them CRIMEWATCH's 19 real
police posts of three days and 23 of Ease Health's 25, whose own articles
print that day. So the list is for a person to read first; --not <id> leaves a
company's dates alone; and an item taken out that was real comes back on the
next sweep, read from its own article, with a new first_seen.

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

RULES = {"5": "furniture", "7": "shared machine date", "8": "repeated headline",
         "9": "a reader's comment"}


def hold(store: dict, ids: list | None = None, dates: bool = False, skip=()) -> tuple[dict, dict]:
    """Apply the shelf door to `store` in place, and rule 7 too when `dates`
    (never to a company in `skip`). Returns ({company id: {rule: n}} for every
    company that lost an item, {company id: n} for the items rule 7 names and
    this call left in)."""
    out: dict = {}
    listed: dict = {}
    for cid in sorted(ids or store):
        rec = store.get(cid)
        if not isinstance(rec, dict) or not rec.get("items"):
            continue
        kept, refused = news.shelf_door(rec["items"])
        # the stored list as if it were read now, with no page to print anything
        _stand, late = news.cluster_door(kept, (), set())
        if dates and cid not in skip:
            refused += late
        elif late:
            listed[cid] = len(late)
        # a story's own headline with a card's date and reading time on it stands
        # without them (news.without_chip): the one thing this command re-words
        clean = {str(it.get("url")): it["headline"] for it in kept}
        for it in rec["items"]:
            it["headline"] = clean.get(str(it.get("url")), it.get("headline"))
        if not refused:
            continue
        gone = {str(it.get("url")) for it in refused}
        tally: dict = {}
        for it in refused:
            rule = str(it.get("why") or "?").split(".")[0]
            tally[rule] = tally.get(rule, 0) + 1
        rec["items"] = sorted((it for it in rec["items"] if str(it.get("url")) not in gone),
                              key=lambda x: str(x.get("date") or ""), reverse=True)
        if not rec["items"] and rec.get("state") == "items":
            rec["state"] = "none_found"
        out[cid] = tally
    return out, listed


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true", help="write data/news.json (default: look only)")
    ap.add_argument("--dates", action="store_true",
                    help="take the shared machine dates (rule 7) out as well; read the list first")
    ap.add_argument("--not", dest="skip", action="append", default=[], metavar="ID",
                    help="with --dates: leave this company's dates alone (repeatable)")
    ap.add_argument("--id", action="append", default=[], help="only this company (repeatable)")
    a = ap.parse_args(argv)
    store = news.read_store()
    before = sum(len(r.get("items") or []) for r in store.values() if isinstance(r, dict))
    with_items = sum(1 for r in store.values() if isinstance(r, dict) and r.get("items"))
    gone, listed = hold(store, a.id or None, a.dates, set(a.skip))
    rules = sorted({k for t in gone.values() for k in t})
    print(f"{'company':34} " + " ".join(f"{RULES.get(k, 'rule ' + k):>19}" for k in rules) + f" {'left':>5}")
    for cid, t in sorted(gone.items(), key=lambda kv: (-sum(kv[1].values()), kv[0])):
        print(f"{cid[:34]:34} " + " ".join(f"{t.get(k, 0):19}" for k in rules)
              + f" {len(store[cid]['items']):5}")
    total = {k: sum(t.get(k, 0) for t in gone.values()) for k in rules}
    emptied = sum(1 for cid in gone if not store[cid]["items"])
    print(f"\n{sum(total.values())} of {before} item(s) at {len(gone)} of {with_items} companies fail "
          f"the door: " + (", ".join(
              f"{n} {RULES.get(k, 'rule ' + k)} at {sum(1 for t in gone.values() if t.get(k))} companies"
              for k, n in total.items()) or "none") + f"; {emptied} companies are left with none")
    if listed:
        print(f"\nNOT TAKEN: {sum(listed.values())} item(s) at {len(listed)} companies share a "
              f"machine-read date with four or more of their company's items, and no page was "
              f"recorded printing it. Read the list; --dates takes them out, --not <id> leaves one in:")
        for cid, n in sorted(listed.items(), key=lambda kv: (-kv[1], kv[0])):
            print(f"    {cid[:34]:34} {n:4}")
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
