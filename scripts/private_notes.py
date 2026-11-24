#!/usr/bin/env python3
"""What visitors wrote to a person, read from the site's KV where it is kept.

    python3 scripts/private_notes.py              # every note still kept
    python3 scripts/private_notes.py --issue 31   # the note on one submission

WHY THIS IS NOT A FILE IN THE REPO (legal check, 2026-11-22). The repository
is public, and two forms take words meant for a person:

  - "Add a company": what the visitor types beside the website. The public
    issue carries the website only; the words are kept under
    submitnote:<issue number> for 90 days (functions/api/submit.js NOTE_DAYS,
    the number the form states).
  - the claim portal's "Something else" box and a category request's "why":
    kept in their claimprop: record for its 90 days (functions/api/claim.js);
    sync_claims.public_edit keeps them out of data/agent_proposals.json.

So they stay in KV, which nothing public reads by those prefixes, and this
prints them on the terminal of whoever holds the Cloudflare token: the owner.
It reads and prints. It writes nothing, anywhere - no file, no KV key.

Needs the same three variables sync_claims and verify_claims read
(CF_ACCOUNT_ID, CF_KV_NAMESPACE_ID, CF_API_TOKEN); without them it says so.
"""
from __future__ import annotations

import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

# claimprop kinds whose free text is addressed to a person, and that field
PERSON_TEXT = {"contact": "note", "category": "why"}


def notes(kv) -> list[dict]:
    """Every private note KV still holds, oldest first."""
    out = []
    for key in kv.keys("submitnote:"):
        rec = kv.get(key) or {}
        if not isinstance(rec, dict) or not str(rec.get("note") or "").strip():
            continue
        out.append({"from": "add a company", "key": key,
                    "issue": key.split(":", 1)[-1], "at": rec.get("at") or "",
                    "about": rec.get("website") or "", "text": rec["note"]})
    for key in kv.keys("claimprop:"):
        rec = kv.get(key) or {}
        field = PERSON_TEXT.get(rec.get("kind")) if isinstance(rec, dict) else None
        if not field or not str(rec.get(field) or "").strip():
            continue
        about = rec.get("company_id") or ""
        if rec.get("kind") == "category" and rec.get("wants"):
            about += f" (asks to be filed under {rec['wants']})"
        out.append({"from": f"claim, {rec['kind']}", "key": key, "issue": "",
                    "at": rec.get("at") or "", "about": about,
                    "by": rec.get("by_domain") or "", "text": rec[field]})
    return sorted(out, key=lambda r: r["at"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue", help="only the note on this add-company issue")
    a = ap.parse_args()
    import sync_claims
    kv = sync_claims._kv()
    if kv is None:
        print("no CF_* variables here (CF_ACCOUNT_ID, CF_KV_NAMESPACE_ID, "
              "CF_API_TOKEN), so the notes cannot be read on this machine.")
        return 1
    rows = notes(kv)
    if a.issue:
        rows = [r for r in rows if r["issue"] == str(a.issue).lstrip("#")]
    if not rows:
        print("no private notes are being kept"
              + (f" for issue #{a.issue}" if a.issue else ""))
        return 0
    for r in rows:
        head = f"#{r['issue']} " if r["issue"] else ""
        by = f" from {r['by']}" if r.get("by") else ""
        print(f"{head}{r['from']}{by}, {r['at'][:10]}: {r['about']}")
        for line in str(r["text"]).splitlines() or [""]:
            print(f"    {line}")
        print()
    print(f"{len(rows)} note(s). They expire on their own; nothing here was written.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
