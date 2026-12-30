#!/usr/bin/env python3
"""Follow each unread company's HOMEPAGE and record where it actually lands.

    python3 scripts/redirect_sweep.py                        # asks nothing: says what --boardless would ask
    python3 scripts/redirect_sweep.py --boardless            # look: every boardless company not blocked
    python3 scripts/redirect_sweep.py --boardless --write    # and record into board_audit.json

WHY. acquisitions.py already treats "a page that redirects" as its second
strongest evidence - but it only ever saw redirects from a CAREERS page, read
during discovery. A company whose probe was BLOCKED never got that far, so a
blocked domain could not reveal an acquisition. ALC Schools sat in the blocked
queue for two weeks as "we learned nothing" while alcschools.com 301'd straight
to everdriven.com; a person opening it in a browser saw it in one second.

Re-probing 202 blocked companies on 2026-09-02 found nine redirects, three of
them onto companies already on the board (EverDriven, Ativion, Granicus) and
one onto a domain-for-sale page. Six of the nine were only found on a second
pass, because the first checked the HTTP status BEFORE the redirect and threw
away anything that redirected and then 403'd - which is exactly what ALC does.
A redirect is a fact even when the destination refuses; where it went is the
finding, what the destination thought of us is a separate one.

WHERE IT WRITES. board_audit.json, as a row carrying `redirect: {from, to,
why}`. q_acquisitions reads that field off any row and ranks it "redirect" -
so this needs no change to the queue, it just feeds it. A row is written only
for a redirect that leaves the company's own registrable domain; a www-to-apex
hop or a .net-to-.com move is the same company and is not an acquisition.

It probes the HOMEPAGE, paced by ats.HOST_PAUSE, one request per hop.

THE BLOCKED QUEUE IS LEFT ALONE, AND EVERY HOP ASKS robots.txt (owner,
2026-12-25: "comply with cloudflare"). Cloudflare's verified-bot review asked
that the crawler obey robots.txt on every request and never retry a refused
target from another machine or network. This sweep was started by hand on the
owner's Mac and read the Blocked queue by default - companies GitHub's
discovery had been turned away from - which is that retry exactly. So it now
reads only companies with no board that were NOT refused, the blocked ones are
counted and left to discovery's own schedule, and each hop goes through
ats.follow (robots.txt asked first, the crawler's own name, no library
following redirects for us). A hop robots.txt refuses is never sent; where the
hop before it pointed is still the finding, because that answer came from a
host that let us ask.

AND IT ASKS NOTHING UNLESS TOLD WHICH SET (2026-12-25, "comply with
cloudflare"). With the Blocked queue taken out, the default quietly became
every boardless company that was not blocked - about five times the set the
command used to ask, from the same hand-run line. A run may not widen what it
asks without saying so: the wider set is swept only with --boardless, and
without it the script asks nothing and says how many --boardless would ask.
The Blocked queue is left out either way.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import urllib.parse as up

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "scripts"))

import admin                                            # noqa: E402
import ats                                              # noqa: E402
from acquisitions import _registrable                   # noqa: E402


def landing(url: str, one=None) -> tuple[str | None, int | None]:
    """(final host, status). The host is the fact; the status rides along.

    Walked by ats.follow, so robots.txt is asked before every hop is sent
    (2026-12-25, "comply with cloudflare"). `one(u)` is one request with
    redirects off (ats._one: the host gate and ats.UA), injectable so a
    guard can drive this without a network. Where the walk stops early - a
    hop robots.txt refuses, or one that gives no answer - the last address a
    redirect named is still where the homepage went, and its status is None:
    it was not asked, or did not answer. A refusal at the homepage itself is
    nothing learned, and nothing else is tried for it."""
    hops: list[str] = []
    try:
        r = ats.follow(url, one or (lambda u: ats._one(u, stream=True)), may=hops.append)
    except ats.AtsError:
        if len(hops) > 1:
            return up.urlsplit(hops[-1]).netloc.lower(), None
        return None, None
    # A 429 IS HELD AT ITS HOST'S GATE, as every reader holds one (2026-12-25,
    # "comply with cloudflare"): ats._held records the Retry-After where the
    # gate and the job's file read it, and refuses the host for the run when
    # it came again after its hold or asked for longer than ats.HOLD_MAX - so
    # the next homepage on that host waits, or is not asked at all.
    where = str(getattr(r, "url", None) or (hops[-1] if hops else url))
    if getattr(r, "status_code", None) == 429:
        ats._held(where, r)
    try:
        r.close()
    except Exception:                                   # noqa: BLE001
        pass
    return up.urlsplit(where).netloc.lower(), r.status_code


def sweep_rows(boardless: list, blocked: list) -> list:
    """The companies with no board this sweep may ask: never one in the Blocked
    queue. A company GitHub's discovery was turned away from is left alone
    here (2026-12-25, "comply with cloudflare": a refused target is not asked
    again from another machine); discovery asks it again on its own schedule."""
    walled = {r["id"] for r in blocked}
    if walled:
        print(f"  {len(walled)} blocked company(ies) left alone: a site that turned "
              f"the crawler away is not asked again from here")
    return [r for r in boardless if r["id"] not in walled]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--boardless", action="store_true",
                    help="sweep every company with no board on file that is NOT in the Blocked queue "
                         "(the only set this sweep asks; without it nothing is asked)")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)

    companies = json.loads((DATA / "companies.json").read_text())
    board = json.loads((DATA / "board.json").read_text())
    rows = sweep_rows(admin.q_boards(companies, board), admin.q_blocked(companies, board))
    rows = [r for r in rows if r.get("website")]
    if not a.boardless:
        print(f"asked nothing: --boardless sweeps the {len(rows)} homepage(s) of companies with no board "
              f"that are not in the Blocked queue (the Blocked queue is never asked from here)")
        return 0

    by_domain = {}
    for c in companies:
        d = _registrable(up.urlsplit(c.get("website") or "").netloc.lower())
        if d:
            by_domain.setdefault(d, c)

    print(f"probing {len(rows)} homepage(s) for off-domain redirects\n")
    found = []
    for i, r in enumerate(rows):
        host, code = landing(r["website"])
        if not host:
            continue
        a_dom = _registrable(up.urlsplit(r["website"]).netloc.lower())
        b_dom = _registrable(host)
        if not b_dom or b_dom == a_dom:
            continue
        owner = by_domain.get(b_dom)
        found.append({"id": r["id"], "name": r["name"], "from": r["website"],
                      "to": host, "status": code,
                      "owner": owner["name"] if owner else None,
                      "owner_id": owner["id"] if owner else None,
                      "parked": "forsale" in host or "sedo" in host
                                or "parking" in host})
        if i and i % 60 == 0:
            print(f"  …{i}/{len(rows)}", flush=True)

    print(f"\n{len(found)} redirect(s) off their own domain:")
    for f in found:
        tag = (f"= {f['owner']} (ON THE BOARD)" if f["owner"]
               else "domain for sale" if f["parked"] else "not on the board")
        print(f"  {f['name'][:26]:28} -> {f['to'][:26]:28} [{f['status']}] {tag}")

    if not a.write:
        print("\n  LOOKED ONLY. Re-run with --write to record them for the "
              "Acquisitions queue.")
        return 0

    path = DATA / "board_audit.json"
    audit = json.loads(path.read_text()) if path.exists() else []
    have = {row.get("id") for row in audit}
    added = 0
    for f in found:
        if f["parked"]:
            continue                    # a dead domain is not an acquisition
        why = (f"their homepage {f['from']} ends up on {f['to']}"
               + (f", which is {f['owner']}'s domain" if f["owner"] else "")
               + (f" (the destination answered HTTP {f['status']})"
                  if f["status"] and f["status"] >= 400 else ""))
        rec = {"redirect": {"from": f["from"], "to": f["to"], "why": why,
                            "seen": admin.today() if hasattr(admin, "today") else None}}
        if f["id"] in have:
            for row in audit:
                if row.get("id") == f["id"]:
                    row.update(rec)
        else:
            c = next(x for x in companies if x["id"] == f["id"])
            audit.append({"id": f["id"], "name": f["name"],
                          "type": (c.get("ats") or {}).get("type"),
                          "ref": (c.get("ats") or {}).get("ref"),
                          "identity": None, "identity_why": None,
                          "slug_tell": None, "postings": 0, **rec})
        added += 1
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(audit, indent=1) + "\n")
    json.loads(tmp.read_text())
    tmp.replace(path)
    print(f"\n  recorded {added} redirect(s) in board_audit.json; the Acquisitions "
          f"queue will show them next time it is opened")
    return 0


if __name__ == "__main__":
    sys.exit(main())
