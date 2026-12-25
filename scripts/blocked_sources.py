#!/usr/bin/env python3
"""The third-party sites that turn our readers away, kept as a log the admin shows.

    python3 scripts/blocked_sources.py                  # the log, as the admin tab shows it
    python3 scripts/blocked_sources.py --check          # ask each one again and record the answer
    python3 scripts/blocked_sources.py --add HOST --name NAME --kind KIND --why WHY [--page URL]

WHY THIS EXISTS. On 2026-12-01 the competitor research had its sources
checked by the repo's own fetcher and found the review and comparison sites a
buyer actually uses - G2, Capterra, GetApp, TrustRadius, Software Advice,
Gartner Peer Insights - all answer HTTP 403 to it, while Slashdot and
SourceForge answer 200. The cost is real and invisible: a competitor edge that
could cite the best page for it cites an auto-generated "Compare A vs. B" page
instead, or is not sourced at all. Nothing errors and no count looks odd, so
the only way anybody learns about it is a note in a report. This file is that
note kept: what each site said, when, what it costs us, and what worked
instead.

WHAT IT IS NOT. It is not the "Blocked boards" queue, which is a retry pile of
COMPANIES whose own website turned a probe away. These are SOURCES - pages we
cite, not companies we monitor - so they sit in their own tab, and nothing
here is retried on a clock. `--check` asks each site once, with the repo's
own fetcher, which honours robots.txt and says who it is.

`--check` RUNS ON GITHUB ONLY, AND NEVER RE-ASKS A REFUSAL (2026-12-25, the
owner: "comply with cloudflare"). Cloudflare's verified-bot review asked that
a target that refused us is not asked again from another machine or network:
a person's hand-run on the Mac is exactly that, so --check refuses to run
anywhere GITHUB_ACTIONS is not 'true' (exit 2, nothing asked), and even there
a source whose last answer was a refusal (a 401/403/429, a challenge,
robots.txt, a host refused earlier) is left alone. Only a source that last
gave no answer at all (a network error) is asked again.

A SITE THAT ANSWERS AGAIN is marked `open` and stays in the log until a person
dismisses it in the admin, so a block that lifted is seen and not assumed.
This writes only data/blocked_sources.json; it never touches a decision file.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

FILE = ROOT / "data" / "blocked_sources.json"
FIELDS = ("id", "name", "kind", "status", "answer", "first_seen", "last_checked",
          "pages_tried", "seen_in", "effect", "instead")


def load() -> list:
    try:
        rows = json.loads(FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return []
    return [r for r in rows if isinstance(r, dict) and r.get("id")] if isinstance(rows, list) else []


def save(rows: list) -> None:
    tmp = FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(rows, indent=2, ensure_ascii=True) + "\n")
    tmp.replace(FILE)


def answer(url: str) -> tuple[str, bool]:
    """(what the site said, did it let us read?). One request, our own fetcher."""
    import ats
    try:
        page = ats._page(url)
    except Exception as exc:                                  # noqa: BLE001
        return str(exc)[:120], False
    return f"read ({len(getattr(page, 'text', '') or '')} characters)", True


def refused_before(row: dict) -> bool:
    """Was this source's last answer a refusal: a 401/403/429, a challenge,
    robots.txt, a host refused earlier? (Its words, as answer() kept them;
    a network error is no refusal.)"""
    import ats
    said = " ".join(str(row.get("answer") or "").split())
    if not said or row.get("status") == "open":
        return False
    low = said.lower()
    return (ats.refused_us(ats.AtsError(said)) or low.startswith(("robots.txt", "refused earlier"))
            or "challenge" in low or "cf-mitigated" in low)


def on_github() -> bool:
    """Is this GitHub's runner (GITHUB_ACTIONS is 'true' there, and only there)?"""
    return os.environ.get("GITHUB_ACTIONS") == "true"


def check(rows: list) -> list:
    today = dt.date.today().isoformat()
    for r in rows:
        pages = r.get("pages_tried") or []
        if not pages:
            continue
        if refused_before(r):
            # (a refused source is not asked again, from any machine)
            print(f"  {r['id']}: left alone, its last answer was a refusal ({str(r.get('answer'))[:60]})")
            continue
        said, ok = answer(pages[0])
        r["answer"] = said
        r["last_checked"] = today
        r["status"] = "open" if ok else "blocked"
    return rows


def add(rows: list, host: str, name: str, kind: str, why: str, page: str | None) -> list:
    host = host.lower().strip().removeprefix("www.")
    if any(r["id"] == host for r in rows):
        raise SystemExit(f"{host} is already in the log")
    today = dt.date.today().isoformat()
    pages = [page] if page else [f"https://www.{host}/"]
    said, ok = answer(pages[0])
    rows.append({"id": host, "name": name, "kind": kind, "status": "open" if ok else "blocked",
                 "answer": said, "first_seen": today, "last_checked": today,
                 "pages_tried": pages, "seen_in": why, "effect": "", "instead": []})
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--add")
    ap.add_argument("--name", default="")
    ap.add_argument("--kind", default="site")
    ap.add_argument("--why", default="")
    ap.add_argument("--page")
    a = ap.parse_args()
    rows = load()
    if a.add:
        rows = add(rows, a.add, a.name or a.add, a.kind, a.why, a.page)
        save(rows)
    elif a.check:
        if not on_github():
            print("blocked_sources.py --check runs on GitHub only: asking these sites again from this "
                  "machine is asking a site that refused us from another machine (owner, 2026-12-25: "
                  "\"comply with cloudflare\"). Nothing was asked.", file=sys.stderr)
            return 2
        rows = check(rows)
        save(rows)
    for r in rows:
        print(f"  {r['id']:22} {r.get('status', '?'):8} {str(r.get('answer'))[:48]:48} "
              f"first {r.get('first_seen')}, last {r.get('last_checked')}")
    print(f"{len(rows)} site(s) in the log")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
