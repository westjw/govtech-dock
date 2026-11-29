#!/usr/bin/env python3
"""Find the real job board hiding inside a careers page nothing can enumerate.

THE IDEA, AND WHY THE LAST PASS MISSED IT

888 companies have a careers page a person can read and no fetcher can. The
standing explanation was that they are third-party widgets in iframes and
JS-only lists, and that no fetcher we write will read them. That is true of
the LIST. It is not true of the PAGE.

A page that renders its jobs through a widget still has to name the widget.
Circuit's careers page - "page scan found no listings", filed page-only,
contributing nothing for months - contains this, three times, in plain HTML:

  recruiting.paylocity.com/recruiting/jobs/All/8fd19852-.../TFR-Transit-Inc

That is a real, fetchable, structured board. Nobody had to render anything;
the reference was sitting in the source the whole time. Discovery went looking
for a board AT a URL and never looked for a board MENTIONED BY one.

WHY THIS PROPOSES AND NEVER WRITES

Note what Circuit's board calls itself: TFR Transit Inc. Probably Circuit's
operating entity, and "probably" is exactly how a company ends up pointed at
somebody else's job board - which this project has now done once, with
Concourse, and put seven of a corporate-finance company's postings on a
govtech board.

So every hit here is a PROPOSAL with its evidence attached: what was found,
where in the page, what the board calls itself, and how many postings it
returns. A person rules. The asymmetric error rule cuts the same way it always
does - a missed board costs a re-run, a wrong board publishes another
company's jobs under a name that is not theirs.

  python scripts/find_embedded_ats.py --out FILE [--limit 200] [--all] [--include-unknown]

--out is needed whenever the default file, data/embedded_ats.json, holds
anything: that file is the owner's queue and this script replaces what it
writes to (see queue_in_the_way).
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
import time
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ats            # noqa: E402
import add_company    # noqa: E402
import board_proposals  # noqa: E402
import verify_boards  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = DATA / "embedded_ats.json"

# Each entry: how the ATS appears in a page, and how to lift the reference out.
# Ordered so the most specific pattern wins - a greenhouse job link and a
# greenhouse embed script look different and only one carries the slug.
SIGS: list[tuple[str, str, str]] = [
    ("greenhouse", r"(?:boards|job-boards)\.greenhouse\.io/(?:embed/job_board\?for=)?([a-z0-9_-]{2,40})", "slug"),
    ("greenhouse", r"boards-api\.greenhouse\.io/v1/boards/([a-z0-9_-]{2,40})", "slug"),
    ("lever",      r"jobs\.lever\.co/([a-z0-9_-]{2,40})", "slug"),
    ("lever",      r"api\.lever\.co/v0/postings/([a-z0-9_-]{2,40})", "slug"),
    ("ashby",      r"jobs\.ashbyhq\.com/([a-z0-9_.-]{2,40})", "slug"),
    ("ashby",      r"api\.ashbyhq\.com/posting-api/job-board/([a-z0-9_.-]{2,40})", "slug"),
    ("workable",   r"apply\.workable\.com/(?:api/v1/widget/accounts/)?([a-z0-9_-]{2,40})", "slug"),
    ("recruitee",  r"([a-z0-9-]{2,40})\.recruitee\.com", "slug"),
    ("breezy",     r"([a-z0-9-]{2,40})\.breezy\.hr", "slug"),
    ("bamboohr",   r"([a-z0-9-]{2,40})\.bamboohr\.com/(?:jobs|careers)", "slug"),
    ("smartrecruiters", r"careers\.smartrecruiters\.com/([A-Za-z0-9_-]{2,40})", "slug"),
    ("jazzhr",     r"([a-z0-9-]{2,40})\.applytojob\.com", "slug"),
    # paylocity stores the WHOLE board url as its ref, because the fetcher
    # GETs it directly - there is no JSON API to build a url from a slug
    ("paylocity",  r"(https://recruiting\.paylocity\.com/recruiting/jobs/All/[0-9a-f-]{36}/[A-Za-z0-9_-]+)", "url"),
    # (and the embed a careers page frames: ats.rippling.com/embed/<slug>/jobs)
    ("rippling",   r"ats\.rippling\.com/(?:embed/)?([a-z0-9-]{2,60})/jobs", "slug"),
    # the address a page's own script asks: /wday/cxs/<tenant>/<site>/jobs.
    # FIRST, so the form below does not read "wday" as the site
    ("workday",    r"([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/wday/cxs/[A-Za-z0-9_-]+/([A-Za-z0-9_-]+)", "workday"),
    # the locale is not the site: adobe.wd5.myworkdayjobs.com/en-US/External
    # is the site "External" (discover_ats reads it the same way)
    ("workday",    r"([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)", "workday"),
    ("icims",      r"([a-z0-9-]{2,40})\.icims\.com", "slug"),
]

# Slugs that belong to the ATS vendor rather than to any customer. Matching one
# means the page linked to the vendor's own site, not to a board.
JUNK = {"www", "app", "api", "help", "docs", "support", "about", "careers",
        "jobs", "embed", "static", "assets", "cdn", "js", "css", "img",
        "greenhouse", "lever", "ashby", "workable", "recruitee", "breezy",
        "bamboohr", "smartrecruiters", "paylocity", "rippling", "icims"}


def careers_urls(c: dict) -> list[str]:
    """Where a careers page might be, most likely first."""
    out = []
    ref = (c.get("ats") or {}).get("ref")
    if isinstance(ref, str) and ref.startswith("http"):
        out.append(ref)
    site = (c.get("website") or "").rstrip("/")
    if site:
        out += [f"{site}/careers", f"{site}/jobs", site]
    seen, uniq = set(), []
    for u in out:
        if u not in seen:
            seen.add(u)
            uniq.append(u)
    return uniq[:3]


def scan(html: str) -> list[dict]:
    """Every ATS reference the page mentions, best first."""
    found, seen = [], set()
    for kind, pat, shape in SIGS:
        for m in re.finditer(pat, html or "", re.I):
            if shape == "workday":
                tenant, wd, site = m.group(1), m.group(2), m.group(3)
                # (tenant, pod, site): the order ats.fetch_workday reads. It
                # was [tenant, site, pod], which asked
                # tenant.SITE.myworkdayjobs.com, failed verification and
                # dropped every Workday board a careers page named, Adobe's
                # among them (found 2026-11-13; none had ever been proposed)
                #
                # AND TWO THINGS THAT ARE NOT A SITE. With the order right, a
                # link that stops at the locale (.../en-US) still read "en-US"
                # as the site, and the address a page's script asks still read
                # "wday": each a ref that fails verification without a word,
                # which is how the first mistake hid for three months.
                if site.lower() == "wday" or re.fullmatch(r"[a-z]{2}[-_][a-z]{2}", site, re.I):
                    continue
                ref = [tenant, wd, site]
                key = (kind, tenant.lower(), site.lower())
            else:
                g = m.group(1)
                if g.lower() in JUNK:
                    continue
                ref = g
                key = (kind, g.lower())
            if key in seen:
                continue
            seen.add(key)
            found.append({"type": kind, "ref": ref,
                          "saw": m.group(0)[:120],
                          # how many times the page mentions it: a board linked
                          # once in a footer is weaker than one embedded thrice
                          "times": len(re.findall(re.escape(m.group(0)), html))})
    found.sort(key=lambda f: -f["times"])
    return found


def queue_in_the_way(out_path: pathlib.Path) -> str | None:
    """Why this run may not write to `out_path`, in words, or None.

    THIS SCRIPT REPLACES ITS OUTPUT FILE WITH ONE RUN'S HITS, and its default
    output is the owner's "Boards we found" queue. That was survivable while
    this script was the file's only writer. It is not now: wire_found.py
    appends the boards it could not prove to the same file
    (board_proposals.file_found), each with the doubt that held it, and a
    bare run here would throw every one of them away - along with the rows
    already ruled on, which is where a refusal's board is read from. The
    write is not journalled, so admin_undo.py could not bring them back.

    So while that file holds anything, a run has to name its own --out. An
    empty or missing queue file is still written, as it always was.
    """
    if out_path.resolve() != OUT.resolve() or not out_path.exists():
        return None
    try:
        rows = json.loads(out_path.read_text())
    except ValueError:
        rows = None
    if isinstance(rows, list) and not rows:
        return None
    if not isinstance(rows, list):
        what = "is on disk and does not read as a list of rows"
    else:
        held = sum(1 for r in rows if isinstance(r, dict) and r.get("filed"))
        what = (f"holds {len(rows)} row(s)"
                + (f", {held} of them held for the owner by a door" if held else ""))
    return (f"{out_path} is the owner's \"Boards we found\" queue and {what}. This "
            f"script replaces its output file with this run's hits, so they would be "
            f"gone, and nothing journals it. Nothing was read and nothing was written. "
            f"Give this run its own file: --out <somewhere else>.json")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--include-unknown", action="store_true",
                    help="also sweep the companies with no board on file")
    ap.add_argument("--only-unknown", action="store_true",
                    help="sweep ONLY the no-board companies, so a finished "
                         "page-only run is not repeated")
    ap.add_argument("--out", help="write somewhere other than the default, so "
                                  "two runs do not overwrite each other")
    ap.add_argument("--pause", type=float, default=0.3)
    a = ap.parse_args()

    # asked before the first request: a sweep that reads two hundred pages
    # and only then finds it may not write has wasted every one of them
    out_path = pathlib.Path(a.out) if a.out else OUT
    stop = queue_in_the_way(out_path)
    if stop:
        print(stop)
        return 2

    companies = json.loads((DATA / "companies.json").read_text())
    kinds = ({"unknown"} if a.only_unknown
             else {"html"} | ({"unknown"} if a.include_unknown else set()))
    # A board somebody has already refused must not come back every run.
    # Concourse's ashby board was unwired by hand after seven of a
    # corporate-finance company's postings reached the public site, and the
    # next sweep proposed it straight back - which is how a queue teaches
    # somebody to stop reading it.
    try:
        refused = {k for k, v in board_proposals._read(
            board_proposals.RULED, {}).items() if not v.get("accept")}
    except Exception:
        refused = set()
    todo = [c for c in companies
            if (c.get("ats") or {}).get("type") in kinds and c.get("website")
            and c["id"] not in refused]
    if refused:
        print(f"skipping {len(refused)} already refused")
    if not a.all:
        todo = todo[:a.limit]

    print(f"scanning {len(todo)} careers pages for an embedded board\n", flush=True)
    hits, checked, left = [], 0, set()
    for i, c in enumerate(todo, 1):
        html = ""
        for url in careers_urls(c):
            hops: list = []
            try:
                r = add_company.fetch(url, hops=hops)
                got = r[0] if isinstance(r, tuple) else r
            except Exception:
                continue
            if got and (not hops or any(board_proposals.paylocity_posting(None, h)
                                        for h in hops)):
                # A PAGE A FETCH LANDED ON THAT IS A PAYLOCITY POSTING IS NOT
                # READ (review of the posting change, 2026-11-23): a careers
                # address answering 301 to one job had the board in the
                # posting's breadcrumb lifted as an embedded board, which
                # wire_embedded --write wired on the tenant's name in its
                # address, the first of two boards taken where the page named
                # two. A posting is one job, not a board: the wiring door asks
                # its page which board it names and holds that to both checks
                # (board_proposals.paylocity_posting, as discovery does). And a
                # page whose fetch cannot say where it landed is not read.
                left.add(c["id"])
                continue
            html = got
            if html and len(html) > 400:
                break
        checked += 1
        for f in scan(html)[:2]:
            # a reference is a claim; verify it returns real postings before
            # it is worth anybody's attention
            block = {"type": f["type"], "ref": f["ref"]}
            try:
                ok, detail = add_company.verify(block)
            except Exception as exc:
                ok, detail = False, f"{type(exc).__name__}"
            if ok:
                # ASK THE BOARD WHOSE IT IS. The likeliest false positive here
                # is not a junk slug, it is an ACQUIRED company whose careers
                # page links to the parent. Prepared - assistive AI for 911
                # centres - links to Axon's greenhouse board: 500 postings,
                # every one stamped company_name "Axon", because Axon bought
                # them. Wiring that up would report a parent's requisitions as
                # the subsidiary's, which is the one thing CLAUDE.md forbids by
                # name. The board states its own owner for free on greenhouse
                # and workable; where it does not, the count being wildly out
                # of scale is the other tell.
                said = verify_boards.board_says(f["type"], f["ref"])
                who = verify_boards.judge(c, said)
                row = {"id": c["id"], "name": c["name"], "was": c["ats"]["type"],
                       "found": block, "saw": f["saw"], "times": f["times"],
                       "verified": detail,
                       "board_calls_itself": said.get("name"),
                       "identity": who["verdict"], "identity_why": who["why"],
                       "postings": said.get("n") or 0}
                if who["verdict"] == "MISMATCH":
                    row["refused"] = ("the board says it belongs to somebody "
                                      "else - most likely a parent company")
                hits.append(row)
                print(f"  {c['name'][:28]:30} {f['type']:14} {detail[:40]}", flush=True)
                break
        if i % 50 == 0:
            print(f"  ... {i}/{len(todo)}, {len(hits)} found", flush=True)
        time.sleep(a.pause)

    out_path.write_text(json.dumps(hits, indent=1) + "\n")
    print(f"\n{len(hits)} verified boards found in {checked} pages")
    if left:
        print(f"{len(left)} companies have a careers address that lands on a Paylocity "
              f"posting, or a page whose fetch could not say where it landed, and that "
              f"page was not read: a posting is one job, not a board - left to the "
              f"wiring door (scripts/wire_found.py asks its page which board it names)")
    print(f"written to {out_path}")
    print("\nNOT written to companies.json. Every one needs a person to confirm "
          "the board belongs to this company - Circuit's says 'TFR Transit Inc', "
          "which is probably its operating entity and is exactly the shape of "
          "the mistake that put a finance company's jobs on this board.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
