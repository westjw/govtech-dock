#!/usr/bin/env python3
"""File a careers page the board sweep read, for a company with no board on file.

    python3 scripts/file_careers_pages.py --results sweep/*.json            # a look
    python3 scripts/file_careers_pages.py --results sweep/*.json --by agent:<label> \
        --write --expect <the count the look printed>

WHY. find_site_boards opens a company's own site in a browser and writes down
what its pages name. A board it names goes to the wiring door (wire_found.py)
and is held to both of the owner's checks. A careers page that names NO board
went nowhere: the sweep read Caliper's /jobs.htm, a page the plain finder is
refused at the door of, and the company stayed "no board on file". A careers
page with no ATS behind it is still the company's `html` board - the record
the page reader and the render queue work from - and discover_ats has always
filed one in these words: "careers page, no ATS behind it (<path>)".

WHAT IT FILES, AND ONLY THIS. A company whose record says no board
(`unknown`), for which the finder marked a page `careers`: read, on the
company's own site and nobody else's, its path or title saying careers and
its own words saying careers where its address says only "jobs"
(find_site_boards.absorb, careers_rules.page_vouches). And only when the site named NO board and
no platform anywhere: a site that names one is the wiring door's, and filing
its careers page here would take the company off that door's list.

WHAT IT NEVER DOES. It wires no board, reads no page and makes no request.
It never files a page outside what the company's website names (a parent's
careers site, or the parent's part of the same site: careers_rules.theirs),
never touches a company a person ruled on - out of scope, held by the owner
under its id OR under the board (the same holds the other three doors ask),
dismissed from "No board found", or carrying a note about its board - and
never replaces a board or a page already on file. It files no address that
is not a web page, no page that is already another record's board (or that
two records in this run would both be given), and nothing from a results
file older than MAX_AGE_DAYS (a sweep's findings go stale: the page may be
gone) or dated in the future. A company it skips is listed with the reason; none is silence.

ONE JOURNALLED WRITE, under the agent's own label: admin.read_companies(),
validate(), save_companies(by=...). `--expect` must repeat the count the look
printed: a results file that grew since the look is looked at again.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import sys
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import board_proposals  # noqa: E402
import careers_rules  # noqa: E402

FILED = "careers page, no ATS behind it"
FILED_EMPTY = "careers page, says it has no openings"
# A results file's `generated` is the date of its OLDEST record. Past this a
# careers page it names may be gone, or the company's site may have moved.
MAX_AGE_DAYS = 14


def load(paths) -> dict:
    """{company id: the finder's record}, pooled over the files given. A
    company in two files keeps every page and every reference of both: a
    board either read named is a board the site names."""
    out: dict = {}
    for p in paths:
        doc = json.loads(pathlib.Path(p).read_text())
        if not isinstance(doc, dict) or not isinstance(doc.get("companies"), dict):
            raise ValueError(f"{p} is not a finder results file: no 'companies' map")
        for cid, rec in doc["companies"].items():
            if not isinstance(rec, dict):
                continue
            m = out.setdefault(cid, {"website": [], "pages": [], "candidates": [],
                                     "off_site": [], "elsewhere": [],
                                     "says_no_openings": False})
            site = str(rec.get("website") or "").strip()
            if site and site not in m["website"]:
                m["website"].append(site)
            for k in ("pages", "candidates", "off_site", "elsewhere"):
                m[k] += [x for x in rec.get(k) or [] if isinstance(x, dict)]
            m["says_no_openings"] = m["says_no_openings"] or bool(rec.get("says_no_openings"))
    return out


def _site(url) -> str:
    return str(url or "").strip().rstrip("/").lower()


def consider(cid: str, rec: dict, company: dict | None, held: dict,
             boards_held: dict | None = None, dismissed=(), on_file: dict | None = None) -> dict:
    """One company: {"id", "action": FILE | SKIP, "why", and for FILE "ref"
    and "note"}. `held` is the owner's holds by company id; `boards_held`
    (board_proposals.held_boards_for_the_owner) the holds by BOARD, which the
    other three doors ask too (a refusal of this page under an id since
    merged away holds it here); `dismissed` the ids a person dismissed from
    "No board found"; `on_file` {board_key: [ids]} of the html pages already
    on file."""
    def skip(why):
        return {"id": cid, "action": "SKIP", "why": why}
    if company is None:
        return skip("no company with this id is on file")
    if company.get("out_of_scope"):
        return skip("ruled out of scope by a person")
    kind = (company.get("ats") or {}).get("type") or "unknown"
    if kind != "unknown":
        return skip(f"a {'careers page' if kind == 'html' else 'board'} is already on file")
    if cid in held:
        return skip("held for the owner: " + str(held[cid]))
    if cid in dismissed:
        return skip("dismissed from the No board found queue by a person")
    if str(company.get("ats_note") or "").strip():
        # somebody said something about its board ("unwired on purpose",
        # "website cleared"); filing a page writes over it (wire_found.py's
        # door holds the same record the same way)
        return skip("a note about its board is on file: "
                    + str(company["ats_note"]).strip()[:60])
    website = str(company.get("website") or "")
    if not website or [_site(w) for w in rec["website"]] != [_site(website)]:
        return skip("the website on file is not the one the finder read")
    if rec["candidates"] or rec["off_site"]:
        return skip("their site names a board: that is the wiring door's")
    named = sorted({str(e.get("vendor")) for e in rec["elsewhere"]
                    if not str(e.get("vendor") or "").startswith("other:")})
    if named:
        return skip("their site names a platform (" + ", ".join(named[:3]) + "), so the page "
                    "is not one with nothing behind it")
    mine = [p for p in rec["pages"]
            if p.get("careers") is True and p.get("status") == "read"
            and p.get("same_site") is True
            and careers_rules.theirs(str(p.get("final") or ""), website)]
    if not mine:
        return skip("no careers page of their own was read")
    ref = str(mine[0]["final"])
    parts = urllib.parse.urlsplit(ref)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return skip("the page is not a web address")
    path = parts.path or "/"
    hit = board_proposals.held_board(boards_held or {}, "html", ref, cid,
                                     board_proposals.their_names(company))
    if hit:
        return skip(f"held for the owner, by its page: {hit[1]}")
    twins = sorted(i for i in (on_file or {}).get(board_proposals.board_key("html", ref), [])
                   if i != cid)
    if twins:
        return skip(f"that page is already the html board of {', '.join(twins[:3])}")
    note = FILED_EMPTY if rec["says_no_openings"] and len(mine) == 1 else FILED
    return {"id": cid, "action": "FILE", "ref": ref, "note": f"{note} ({path[:44]})",
            "why": "a careers page of their own, no board or platform named on their site"}


def plan(results: dict, companies: list, held: dict, boards_held: dict | None = None,
         dismissed=()) -> list[dict]:
    by_id = {c.get("id"): c for c in companies}
    on_file: dict = {}
    for c in companies:
        a = c.get("ats") or {}
        if a.get("type") == "html" and a.get("ref"):
            on_file.setdefault(board_proposals.board_key("html", a["ref"]), []).append(c.get("id"))
    rows = [consider(cid, rec, by_id.get(cid), held, boards_held, dismissed, on_file)
            for cid, rec in sorted(results.items())]
    # TWO RECORDS THIS RUN WOULD GIVE ONE PAGE: a website two records share
    # reaches the same careers page for both, and a page is one record's
    # board. Neither is filed: which of them it is, the page cannot say.
    same: dict = {}
    for r in rows:
        if r["action"] == "FILE":
            same.setdefault(board_proposals.board_key("html", r["ref"]), []).append(r["id"])
    for r in rows:
        twins = same.get(board_proposals.board_key("html", r.get("ref") or ""), [])
        if r["action"] == "FILE" and len(twins) > 1:
            r.update(action="SKIP", why="two records would be given the same page ("
                     + ", ".join(sorted(twins)[:3]) + "): a page is one record's board")
            r.pop("ref", None)
            r.pop("note", None)
    return rows


def stale_why(paths, now=None) -> str | None:
    """Why these results files are too old to file from, or None. A file's
    `generated` is the date of its OLDEST record; an undated file is stale,
    and so is one dated more than an hour ahead of the clock."""
    now = now or dt.datetime.now(dt.timezone.utc)
    for p in paths:
        try:
            stamp = json.loads(pathlib.Path(p).read_text()).get("generated")
        except (OSError, ValueError, AttributeError):
            stamp = None
        when = board_proposals.when(stamp)
        if when is None:
            return f"{p} carries no date for its findings"
        if when - now > dt.timedelta(hours=1):
            # (board_proposals.stale_read refuses the same: a stamp ahead of
            # the clock is never "over 14 days ago", so a file dated 2099
            # was fresh for ever and --write filed from findings of any age)
            return (f"{p} is dated {str(stamp)[:10]}, in the future: its findings cannot "
                    f"be dated. Sweep again")
        if now - when > dt.timedelta(days=MAX_AGE_DAYS):
            return (f"{p} is dated {str(stamp)[:10]}, over {MAX_AGE_DAYS} days ago: a page it "
                    f"names may be gone. Sweep again")
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", nargs="+", required=True)
    ap.add_argument("--by", help="who is writing, as agent:<label>")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--expect", type=int, help="the count the look printed")
    ap.add_argument("--show", action="store_true", help="list every company and why")
    a = ap.parse_args(argv)

    import admin
    try:
        results = load(a.results)
        held = board_proposals.held_for_the_owner(admin.DATA)
        companies = admin.read_companies()
        boards_held = board_proposals.held_boards_for_the_owner(admin.DATA, companies)
        dismissed = (admin.dismissed().get("boards") or {})
    except (ValueError, OSError, board_proposals.Unreadable) as exc:
        print(f"{exc}. Nothing was written.", file=sys.stderr)
        return 2
    old = stale_why(a.results)
    if old:
        print(f"{old}.", file=sys.stderr if a.write else sys.stdout)
        if a.write:
            print("Nothing was written.", file=sys.stderr)
            return 2
    rows = plan(results, companies, held, boards_held, dismissed)
    files = [r for r in rows if r["action"] == "FILE"]
    why: dict = {}
    for r in rows:
        if r["action"] == "SKIP":
            why[r["why"].split(":")[0].split(" (")[0]] = why.get(
                r["why"].split(":")[0].split(" (")[0], 0) + 1
    print(f"{len(rows)} company record(s) in the results; {len(files)} would be filed as a "
          f"careers page with no ATS behind it.")
    for k, n in sorted(why.items(), key=lambda kv: -kv[1]):
        print(f"  {n:>5}  left alone: {k}")
    if a.show:
        for r in rows:
            print(f"  {r['action']:<4} {r['id']:<34} {r.get('ref') or r['why']}")
    if not a.write:
        print(f"a look. To write: --by agent:<label> --write --expect {len(files)}")
        return 0
    if not (a.by or "").startswith("agent:") or len(a.by) <= len("agent:"):
        print("--write needs --by agent:<label>: this is not the owner's ruling. "
              "Nothing was written.", file=sys.stderr)
        return 2
    if a.expect != len(files):
        print(f"--expect {a.expect} is not the {len(files)} this look would file. Look "
              f"again. Nothing was written.", file=sys.stderr)
        return 2
    if not files:
        print("nothing to file.")
        return 0
    by_id = {c.get("id"): c for c in companies}
    for r in files:
        by_id[r["id"]]["ats"] = {"type": "html", "ref": r["ref"]}
    bad = admin.validate(companies)
    if bad:
        print(f"refused by the data's own rules: {bad}. Nothing was written.", file=sys.stderr)
        return 1
    refusal = admin.save_companies(
        companies, "file_careers_pages",
        why=f"{len(files)} careers page(s) the board sweep read on companies' own sites, "
            f"no board or platform named there",
        by=a.by, force=len(files) > 25)
    if refusal:
        print(f"{refusal}. Nothing was written.", file=sys.stderr)
        return 1
    log = admin.read("discovery_log.json", {})
    today = dt.date.today().isoformat()
    for r in files:
        log[r["id"]] = {"on": today, "found": True, "note": r["note"], "weak": True}
    admin.write_atomic("discovery_log.json", log)
    print(f"filed {len(files)} careers page(s) as html boards, by {a.by}. The nightly crawl "
          f"and the render queue read them from here.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
