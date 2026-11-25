#!/usr/bin/env python3
"""Pull confirmed claims and claimant proposals out of KV into the repo.

    python3 scripts/sync_claims.py            # dry run, prints what it found
    python3 scripts/sync_claims.py --write

THE DIVISION OF LABOUR IS THE DESIGN, and it is the web admin's, for the same
reason. The Worker holds a KV binding and can therefore append opinions and
nothing else; Python reads them, and the map only ever changes behind
`validate()` and the journal. A bug in the claim endpoint can record a wrong
proposal. It cannot corrupt the board.

NO PERSON EVER LANDS IN THIS REPOSITORY. The KV record holds the claimant's
address because mail has to be sent to it; what comes across here is the
COMPANY, the DOMAIN and the date. The repo is about to be public and an email
is a person - the same rule the Users board follows, arrived at from the other
direction. `check_no_person_in_the_repo` is the standing guard.

A claimant's edits arrive as `claim` proposals in the ordinary agent queue,
beside the evidence, and a person accepts them. A claim is a relationship, not
a permission: it says who may send us corrections, never which corrections are
true. The one thing it changes on its own is the badge.

WHAT THEY TYPED STAYS IN KV UNTIL IT IS ACCEPTED (owner, 2026-11-25: "Private
until reviewed"). The queue row is a stub that says who sent what kind when,
and where the words are kept; held_edit() reads them back from KV for the
desk, for a person's Accept and for the self-serve lander. Nothing else
copies them anywhere.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import admin                                                    # noqa: E402
import agents                                                   # noqa: E402
import employer_log                                             # noqa: E402
import proposal_rulings                                         # noqa: E402

CLAIMS = "claims.json"
EMAILY = re.compile(r"[^\s@]+@[^\s@]+\.[a-z]{2,}", re.I)

# NOTHING A CLAIMANT TYPES CROSSES INTO THE PUBLIC REPO UNTIL IT IS ACCEPTED
# (owner, 2026-11-25: "Private until reviewed"). The legal check of
# 2026-11-22 made this an allowlist that let what is written FOR THE PAGE
# cross - a description, a longer description, a logo link, a role - and
# kept what is written TO A PERSON in KV, and claim.html said so: "copied into
# this site's public GitHub repository at the next nightly update, whether or
# not a person has reviewed it yet". The owner ruled that every word stays
# private until a person reviews it. So the row this sync writes into
# data/agent_proposals.json is a STUB: who sent it (domain, the six-character
# tail the employer log already carries), when, which kind, which of its
# fields are held (`private`), and the KV key they are held under (`held`,
# the key employer_log's proposal_sent already names). The words stay in
# their claimprop: record (claim.js, 90 days). They are read back from there,
# and only there, by held_edit(): for the desk to show them (admin.py, the
# proposals queue), when a person accepts one (proposal_rulings._accept_claim)
# and when the self-serve lander lands a verified claimant's own edit
# (land_self_serve). What lands on the company's page is public from then on,
# as a page is; what is not accepted never reaches the repo, and KV deletes
# it at its 90 days. Never add a typed field to EDIT_ALWAYS.
EDIT_ALWAYS = ("kind", "at", "by_domain", "company_id", "token_tail",
               "self_serve_expected")
# every field claim.js stores for a kind that a claimant TYPED, by kind: held
# in KV, named on the stub so the desk can say where the words are
PRIVATE_TEXT = {
    "description": ("description",),
    "profile": ("paragraphs",),
    "logo": ("url",),
    "job": ("title", "location", "url"),
    "category": ("wants", "why"),
    "contact": ("note",),
}


def _typed(v) -> bool:
    if isinstance(v, list):
        return any(str(x or "").strip() for x in v)
    return bool(str(v or "").strip())


def public_edit(p: dict) -> dict:
    """The stub of one claimant proposal: everything but what they typed."""
    out = {k: p[k] for k in EDIT_ALWAYS if k in p}
    held = [k for k in PRIVATE_TEXT.get(p.get("kind"), ()) if _typed(p.get(k))]
    if held:
        out["private"] = held
    key = str(p.get("_key") or "")
    if p.get("company_id") and key.startswith(f"claimprop:{p['company_id']}:"):
        out["held"] = key
    return out


def held_edit(edit: dict, kv=None) -> tuple[dict | None, str]:
    """A claim row's edit with the claimant's words read back from KV:
    (the edit with its words, "") or (None, why not, in fixed words).

    A COPY, NEVER THE ROW. The words must not reach the store: a merged row
    that one ruling failed on would be written into the public
    agent_proposals.json by the next ruling's save. Only an edit that points
    at a claimprop: record OF ITS OWN CLAIM is read - the same company, kind
    and claim tail - so a stub that names another key reads nothing, and
    anything address-shaped is dropped as scrub() drops it. A row that holds
    nothing (older rows, which carried their words) is returned as it is."""
    edit = dict(edit) if isinstance(edit, dict) else {}
    key = str(edit.get("held") or "")
    if not key:
        return edit, ""
    cid = str(edit.get("company_id") or "")
    if not cid or not key.startswith(f"claimprop:{cid}:"):
        return None, "this row points at words that are not its own claim's"
    kv = kv if kv is not None else _kv()
    if kv is None:
        return None, ("their words are kept privately in the site's store, and "
                      "this machine cannot read it: set CF_ACCOUNT_ID, "
                      "CF_KV_NAMESPACE_ID and CF_API_TOKEN, as verify_claims "
                      "needs")
    try:
        rec = kv.get(key)
    except Exception as e:                                  # noqa: BLE001
        return None, f"the private store could not be read ({type(e).__name__})"
    if not isinstance(rec, dict):
        return None, ("their words are no longer kept: the store deletes them "
                      "90 days after they were sent")
    if str(rec.get("company_id") or "") != cid or rec.get("kind") != edit.get("kind") \
            or str(rec.get("token_tail") or "") != str(edit.get("token_tail") or ""):
        return None, "the words kept under this row's key are another claim's"
    rec = scrub(rec)
    for k in PRIVATE_TEXT.get(edit.get("kind"), ()):
        if k in rec:
            edit[k] = rec[k]
    return edit, ""


def _kv():
    """The same client send_digests uses, or None when nothing is configured.

    Every secret here is optional on purpose: a nightly run must never fail
    because nobody set up claiming.
    """
    acct = os.environ.get("CF_ACCOUNT_ID")
    ns = os.environ.get("CF_KV_NAMESPACE_ID")
    tok = os.environ.get("CF_API_TOKEN")
    if not (acct and ns and tok):
        return None
    import send_digests
    return send_digests.KV(acct, ns, tok)


def scrub(rec: dict) -> dict:
    """What may cross into the repo. Anything address-shaped is dropped by
    VALUE, not by key name, because a field somebody adds later will not be
    called `email`."""
    out = {}
    for k, v in rec.items():
        if isinstance(v, str) and EMAILY.search(v):
            continue
        out[k] = v
    return out


def pull(kv) -> tuple[dict, list, list]:
    """Returns (claims by company id, claim proposals, the whole trail).

    The trail carries the UNCONFIRMED claims too, which the claims file
    deliberately does not: a claim that was started and never confirmed is not
    a claim, so it must never reach the badge - but it is the top of the
    funnel, and a funnel that only counts the people who finished cannot tell
    you where anybody stopped. It goes to employer_log, scrubbed, and nowhere
    else.
    """
    claims: dict = {}
    trail: list = []
    for key in kv.keys("claim:"):
        rec = kv.get(key.split("/")[-1] if "/" in key else key) or {}
        if not isinstance(rec, dict) or not rec.get("company_id"):
            continue
        # THE TAIL, NEVER THE TOKEN. The KV key IS the credential - it is the
        # whole of a claimant's identity, since this project has no passwords
        # - and this repository is public. Six characters distinguish two
        # people at one company and grant nothing, which is the same trade
        # claim.js already made when it stamped `token_tail` on a proposal.
        tok = (key.split("/")[-1] if "/" in key else key).split(":", 1)[-1]
        trail.append(dict(scrub(rec), token_tail=tok[-6:]))
        if not rec.get("confirmed"):
            continue
        cid = rec.get("company_id")
        on = str(rec.get("confirmed_at") or rec.get("created") or "")[:7]
        prior = claims.get(cid) or {}
        # the EARLIEST confirmation is the one the badge names: a second
        # person joining later does not restate when the company arrived
        claims[cid] = {"domain": rec.get("domain"), "on": min(on, prior["on"]) if prior.get("on") else on,
                       "people": (prior.get("people") or 0) + 1}
    props = []
    for key in kv.keys("claimprop:"):
        rec = kv.get(key) or {}
        if isinstance(rec, dict) and rec.get("company_id"):
            props.append(dict(scrub(rec), _key=key))
    # THE RELEASES, WHICH NO SURVIVING RECORD CAN REPORT. release() deletes
    # the claim record, so a claim handed back leaves nothing in `trail` to
    # project - it simply stops appearing, and an absence is not an event.
    # The tombstone is what makes it one.
    for key in kv.keys("claimrel:"):
        rec = kv.get(key) or {}
        if isinstance(rec, dict) and rec.get("company_id"):
            trail.append(dict(scrub(rec), _released=True))
    return claims, props, trail


def log_trail(trail: list, props: list, write: bool) -> dict:
    """Project the KV records into the employer event log.

    THE LOG IS NOT A SECOND CLAIMS FILE. claims.json answers "who holds this
    page today", which is the one thing the badge needs. This answers "when
    did that happen, and what happened before it" - the questions current
    state structurally cannot hold, and the ones every employer-side number
    will be built from. Both come from the same KV records, so neither can
    drift from the other; they are two projections, not two sources.

    Replayable by construction: each event carries the identity of the KV fact
    it came from, so a nightly run over the same records adds nothing the
    second time.
    """
    seen = employer_log.seen_keys()
    added: dict = {"claim_started": 0, "claim_confirmed": 0, "proposal_sent": 0}
    for rec in trail:
        cid, dom = rec.get("company_id"), rec.get("domain")
        tail = rec.get("token_tail") or ""
        if not (cid and dom and tail):
            continue
        if rec.get("_released"):
            when = rec.get("at") or ""
            if not write:
                if ("claim_released", f"{cid}:{tail}:{when}") not in seen:
                    added["claim_released"] = added.get("claim_released", 0) + 1
            elif employer_log.record_once(
                    "claim_released", cid, by="claimant",
                    source_key=f"{cid}:{tail}:{when}", seen=seen,
                    at=when or None, domain=dom, claim_tail=tail,
                    token_tail=tail):
                added["claim_released"] = added.get("claim_released", 0) + 1
            continue
        for kind, when in (("claim_started", rec.get("created")),
                           ("claim_confirmed", rec.get("confirmed_at"))):
            if not when:
                continue
            if not write:
                if (kind, f"{cid}:{tail}:{when}") not in seen:
                    added[kind] += 1
                continue
            if employer_log.record_once(
                    kind, cid, by="script:sync-claims",
                    source_key=f"{cid}:{tail}:{when}", seen=seen,
                    at=when, domain=dom, token_tail=tail):
                added[kind] += 1
    for p in props:
        cid, key = p.get("company_id"), p.get("_key")
        kind, dom = p.get("kind"), p.get("by_domain")
        # A proposal with no domain on it cannot be attributed, and an event
        # that cannot say who sent it is worse than no event: it inflates
        # every count built on the log while proving nothing. It is left
        # unlogged and the sync says how many, rather than filled in.
        if not (cid and key and kind and dom):
            added["unattributable"] = added.get("unattributable", 0) + 1
            continue
        if not write:
            if ("proposal_sent", key) not in seen:
                added["proposal_sent"] += 1
            continue
        if employer_log.record_once(
                "proposal_sent", cid, by="claimant", source_key=key, seen=seen,
                at=p.get("at"), domain=dom, proposal_kind=kind,
                token_tail=p.get("token_tail") or ""):
            added["proposal_sent"] += 1
    return added


def as_proposals(props: list, companies: list) -> list:
    """Claimant edits in the shape agents.ingest takes."""
    names = {c["id"]: c.get("name") for c in companies if c.get("id")}
    out = []
    for p in props:
        cid = p["company_id"]
        if cid not in names:
            continue
        # A TIMESTAMP IS NOT A KEY - the lesson claim.js already learned when
        # three proposals sent in one click landed on the same millisecond and
        # overwrote each other. Its KV key carries randomness for exactly that
        # reason, and rebuilding the store key from company + `at` alone threw
        # it away again: two proposals stamped the same millisecond would
        # collapse to one row here, and the one that vanished would do so
        # silently. The company id stays in the second segment, which is where
        # agents.ingest's id check looks for it.
        uniq = str(p.get("_key") or "").rsplit(":", 1)[-1]
        out.append({
            "key": f"claim:{cid}:{p.get('at','')}" + (f":{uniq}" if uniq else ""),
            "kind": "claim", "id": cid, "name": names[cid],
            "confidence": "medium",
            "why": f"sent by somebody at {p.get('by_domain') or 'the company'}",
            "evidence": f"claimed page, confirmed at {p.get('by_domain')}",
            "edit": public_edit(p),
        })
    return out


def land_self_serve(write: bool) -> dict:
    """Land what a VERIFIED claimant sent, with nobody reading it first.

    THE AUTHORISATION IS READ FROM THIS REPO, NEVER FROM KV. `verified` is a
    field the Worker keeps on its own claim record, and the Worker is the half
    of this system that is allowed to be wrong: the whole division of labour
    is "a bug in the claim endpoint can record a wrong proposal, it cannot
    corrupt the board". If a KV flag decided who may write to the map, that
    sentence would stop being true - a bug, or anyone who could write one KV
    record, would have edit access to 2,044 companies. So the question "may
    this land unreviewed" is answered by employer_log.verified_claims(), which
    replays an append-only file in git that only the owner's gate writes. The
    endpoint's `self_serve_expected` is read by nothing here; it exists to
    explain what the claimant was told.

    PER TAIL, NOT PER COMPANY. Two people at one company are two claims and
    two decisions. Keying on the company would let a verified colleague carry
    an unverified one straight through the gate.

    ONE RULING PER SAVE. Each `rule()` reads companies, changes one record and
    saves, so the journal's blast limit binds at 1 rather than at the size of
    the night's batch - the same lesson --land-all learned when a per-category
    loop made every save's diff the running total.

    NOTHING IS SKIPPED SILENTLY. Every proposal left for a person is counted
    under the reason it was left, because a lander that prints only what it
    landed reads as though it landed everything.
    """
    ok = employer_log.verified_claims()
    store = agents.load()
    out = {"landed": 0, "not_verified": 0, "not_self_serve": 0, "failed": []}
    for key, row in list(store.items()):
        if not isinstance(row, dict) or row.get("kind") != "claim":
            continue
        if row.get("status") != "pending":
            continue
        edit = row.get("edit") if isinstance(row.get("edit"), dict) else {}
        cid, kind = row.get("id"), edit.get("kind")
        tail = edit.get("token_tail") or ""
        if kind not in proposal_rulings.SELF_SERVE_KINDS:
            out["not_self_serve"] += 1
            continue
        if not tail or tail not in ok.get(cid, []):
            out["not_verified"] += 1
            continue
        if not write:
            out["landed"] += 1
            continue
        # THE WORDS ARE READ FROM KV, where they were kept: the row is a stub
        # (public_edit). Read first so a record that cannot be read is named
        # in fixed words; the ruling reads it again through the same door.
        _, unread = held_edit(edit)
        if unread:
            out["failed"].append({"key": key, "why": unread})
            continue
        res = proposal_rulings.rule(
            store, key, True,
            why=f"self-serve: {cid} is verified and sent this itself",
            by=proposal_rulings.SELF_SERVE_BY)
        if res.get("error"):
            # ONE BAD EDIT DOES NOT STOP THE NIGHT. It is named and left
            # pending, which puts it in front of a person - the right place
            # for something the automatic door could not land. NOT ITS
            # REASON: a door's refusal can quote what they sent (a logo's
            # address, a role's title), this prints in the nightly's public
            # log, and what is not accepted stays private. The desk shows it.
            out["failed"].append({"key": key, "why": "its door refused it; it "
                                  "waits for a person, who sees why at the "
                                  "desk"})
        else:
            out["landed"] += 1
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    kv = _kv()
    if kv is None:
        print("no CF_* secrets set; claiming is not configured. Nothing to do.")
        return 0
    claims, props, trail = pull(kv)
    print(f"{len(claims)} confirmed claim(s), {len(props)} proposal(s) waiting, "
          f"{len(trail)} claim record(s) in KV")
    for cid, rec in sorted(claims.items()):
        print(f"  {cid:28} {rec['domain']}  since {rec['on']}  "
              f"{rec['people']} person(s)")
    blob = json.dumps(claims)
    if EMAILY.search(blob):
        print("REFUSING: an address reached the claims file", file=sys.stderr)
        return 1
    would = log_trail(trail, props, write=False)
    new = {k: v for k, v in would.items() if v}
    print("  employer log: " + (", ".join(f"{v} {k}" for k, v in new.items())
                                if new else "nothing new to record"))
    if not a.write:
        # WHAT WOULD LAND WITHOUT A PERSON, shown in the dry run too. This is
        # the one step that changes the public map with nobody reading it, so
        # --write must not be the first time anybody sees its size.
        pre = land_self_serve(write=False)
        print(f"  would land unreviewed: {pre['landed']} "
              f"({pre['not_verified']} waiting on the owner's gate, "
              f"{pre['not_self_serve']} a person's call by design)")
        print("\ndry run: nothing written")
        return 0
    log_trail(trail, props, write=True)
    bad = admin.save_decisions(CLAIMS, claims, "sync-claims",
                               why=f"{len(claims)} confirmed claim(s)",
                               by="sync-claims", force=len(claims) > 25)
    if bad:
        print(f"REFUSED: {bad}", file=sys.stderr)
        return 1
    rows = as_proposals(props, admin.read_companies())
    if rows:
        rep = agents.ingest("claim", rows, model="claim:company")
        print(f"  {rep['kept']} proposal(s) into the queue, "
              f"{len(rep['refused'])} refused at the door")
        if rep.get("already_ruled"):
            print(f"  {len(rep['already_ruled'])} already ruled by a person, "
                  f"left alone")
    land = land_self_serve(write=True)
    print(f"  {land['landed']} landed unreviewed (verified claimants), "
          f"{land['not_verified']} waiting on the owner's gate, "
          f"{land['not_self_serve']} are a person's call by design")
    for f in land["failed"]:
        print(f"  COULD NOT LAND {f['key']}: {f['why']}", file=sys.stderr)
    print(f"  wrote data/{CLAIMS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
