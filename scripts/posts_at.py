#!/usr/bin/env python3
"""Where a company posts jobs when it has no board we can read.

WHY THIS IS NOT "no public board"

The no-board queue offered two outcomes: paste an ATS address, or dismiss the
row. So a company that advertises every opening on LinkedIn got recorded
exactly the same as one that hires by word of mouth - dismissed, and gone.

Those are opposite facts. One is "there is nothing to find". The other is
"there is plenty to find, we simply cannot enumerate it from here" - and a
person looking for a job can go and look at it in one click.

Collapsing them is the asymmetric error this whole repo is built around,
wearing a different hat: the public card ends up implying a company is not
hiring when it is advertising openly, and nothing ever contradicts it, because
"we found nothing" is indistinguishable from "we did not look in the right
place".

WHY IT IS NOT AN `ats` TYPE EITHER

`ats` means "monitored": refresh.py fetches it, counts postings, and the board
reports the number. A LinkedIn jobs page is not monitorable - scraping it
would breach their terms and the capture bookmarklet exists precisely because
we do not do that. Filing LinkedIn under `ats` would make refresh try, fail,
and record a zero, which is the false negative again.

So this is its own field, and it means exactly one thing: THIS COMPANY POSTS
PUBLICLY, HERE, AND WE ARE NOT COUNTING IT. The card says so in those words,
links out, and never claims a number.
"""
from __future__ import annotations

import datetime as dt
import re

# The places a small govtech vendor actually advertises, in the order they
# come up. "email" and "word of mouth" are deliberately present: they are real
# answers, and recording them is what stops the row being asked again forever.
WHERE = {
    "linkedin":  ("LinkedIn", r"linkedin\.com"),
    "indeed":    ("Indeed", r"indeed\.com"),
    "glassdoor": ("Glassdoor", r"glassdoor\."),
    "ziprecruiter": ("ZipRecruiter", r"ziprecruiter\.com"),
    "builtin":   ("Built In", r"builtin\."),
    # WELLFOUND, formerly AngelList Talent, and the startup default. Its
    # company pages are per-company (wellfound.com/company/<slug>/jobs), so
    # unlike a multi-tenant board the link really is only their openings.
    # There is no Wellfound reader. The weekly link check asks the page on
    # file (link_check.links_of): it answered HTTP 403 at every check from
    # 2026-10-05 to 2026-11-04 and a page at every check from 2026-11-11 to
    # 2026-12-23 (data/link_health.json lists only the links that are not
    # ok). A 202, 401, 403 or 429 to the link check there again refuses the
    # host at the desk (refusal_records.LINK_REFUSED_STATUSES), and the
    # capture list then leaves the company out.
    "wellfound": ("Wellfound", r"wellfound\.com|angel\.co"),
    "govportal": ("a government jobs portal", r"governmentjobs\.com|neogov|"
                                              r"\.gov/|usajobs\.gov"),
    "recruiter": ("an outside recruiter", None),
    "email":     ("by email only", None),
    # THE PARENT'S BOARD. Nine options and none of them was this, which is the
    # single most common answer in a market this consolidated. SAP Concur's
    # roles are on jobs.sap.com. Conduent Transportation's are on
    # careers.conduent.com. RecDesk's and Vermont Systems' are Xplor
    # Recreation's. Every one of those rows had to be answered "somewhere
    # else", which reads like an obscure job site rather than the truth.
    #
    # It matters more than a label. Sending somebody to a parent's board
    # WITHOUT saying so is the sharpest version of the mistake this file
    # exists to prevent: they land on 4,000 SAP openings and cannot tell which
    # three are Concur's. So this one carries a warning the others do not need.
    "parent":    ("their parent company's board", None),
    # THEIR OWN CAREERS PAGE, which eleven options managed not to include and
    # which is the commonest answer of all: the page is right there, a person
    # can read it, and our fetcher cannot enumerate it - JavaScript, an
    # embedded widget, a PDF, a form. Without this the only honest-looking
    # answer was "somewhere else", which sends a reader hunting for an
    # obscure job site when the openings are on the company's own site.
    #
    # It is deliberately NOT the same record as wiring the page as an `html`
    # board. That says "read this nightly and count what you find". This says
    # "the openings are here and we cannot count them" - and picking the
    # wrong one of those is the difference between a page that refreshes and
    # a page that quietly goes stale.
    "own":       ("their own careers page", None),
    "other":     ("somewhere else", None),
}

# CAN SOMEBODY GO AND GET IT, and that is a different question from where
# they post. This field exists because "advertises on LinkedIn" and "hires by
# word of mouth" were recorded identically; they were, and fixing that left
# the SAME collapse one layer down. `own` (39 companies today) means the
# openings are sitting on a page a person can open right now. `email` means
# there is nothing public to get, ever. Both currently store as "we are not
# counting it", which reads as the same finished state and is not.
#
# The three values, and each names what would actually have to happen:
#
#   capture   A person opens the page and clicks the extension. This is what
#             the extension is FOR - CLAUDE.md: "why this is usable on
#             LinkedIn when server-side scraping is not". These rows are a
#             worklist, not a finished state.
#   none      There is no public posting to read. An outside recruiter, an
#             email address, a parent's board whose 4,000 openings cannot be
#             scoped to this company. Recording it is what stops the row
#             being asked again forever, which was posts_at's whole point.
#   unknown   Nobody has said. `other` means "somewhere else", which is an
#             honest answer to WHERE and no answer at all to this.
#
# THE PARENT'S BOARD IS `none` AND THAT IS THE INTERESTING ONE. A person CAN
# read jobs.sap.com. What they cannot do is tell which three of 4,000 are
# Concur's - so capturing it would file a parent's requisitions as the
# subsidiary's, which is the mistake the `ats` rule against parent boards
# already exists to prevent. Readable is not the same as attributable.
REACH = {
    "linkedin": "capture",
    "indeed": "capture",
    "glassdoor": "capture",
    "ziprecruiter": "capture",
    "builtin": "capture",
    "wellfound": "capture",
    "govportal": "capture",
    "own": "capture",
    "parent": "none",
    "recruiter": "none",
    "email": "none",
    "other": "unknown",
}


def reach(entry) -> str:
    """'capture', 'none' or 'unknown' for one posts_at record.

    A company with several places recorded reaches as far as its BEST one: if
    any of them is capturable there is something to go and get, whatever else
    is on the list.
    """
    rows = entry if isinstance(entry, list) else ([entry] if entry else [])
    best = "unknown"
    for r in rows:
        w = (r.get("where") if isinstance(r, dict) else str(r)) or ""
        v = REACH.get(w, "unknown")
        if v == "capture":
            return "capture"
        if v == "none":
            best = "none"
    return best


# A jobs page, not a company profile. linkedin.com/company/acme is a brochure;
# linkedin.com/company/acme/jobs is the thing a job seeker wants. Sending
# somebody to the brochure and calling it "where they post" is a small lie
# that costs them a click and some faith.
JOBSY = re.compile(r"/jobs?(/|$|\?)|/careers?(/|$|\?)|/openings|/positions|"
                   r"/vacanc|/search", re.I)


def guess_where(url: str) -> str | None:
    """Which service an address belongs to, from the address alone."""
    u = (url or "").lower()
    for key, (_label, pattern) in WHERE.items():
        if pattern and re.search(pattern, u):
            return key
    return None


def label(where: str) -> str:
    return WHERE.get(where, WHERE["other"])[0]


def check(where: str, url: str, owner: str = "") -> str | None:
    """Refuse a record that would mislead somebody. Returns a problem or None."""
    if where not in WHERE:
        return f"unknown place {where!r}"
    if where == "parent" and not (owner or "").strip():
        # Without the name the card can only say "a parent company", which
        # tells a reader nothing and cannot warn them whose postings they are
        # about to be looking at.
        return ("say WHOSE board it is - the card has to name them, or it "
                "cannot warn that most of those roles are not this company's")
    if where in ("email", "recruiter"):
        return None                       # no link is expected for these
    if not url:
        return f"a link is needed to say they post on {label(where)}"
    if not url.startswith(("http://", "https://")):
        return "the link needs to start with https://"
    guessed = guess_where(url)
    if guessed and guessed != where:
        return (f"that link is {label(guessed)}, not {label(where)} - "
                f"pick the one that matches, or fix the link")
    if where == "linkedin" and not JOBSY.search(url):
        return ("that is their LinkedIn page, not their jobs page. Add /jobs "
                "to the end so the link lands on the openings.")
    return None


def from_note(value: str) -> tuple[str, str | None, str]:
    """(where, url, note) for what a person typed into a posts-at note.

    A person types either an address or a word. An address says which service
    it is; a word is matched against the places this file already knows. What
    does not match is kept as the note, not invented into a category. (Moved
    here from apply_task_notes._where, 2026-12-26, so the capture endpoint
    that stages a note and the script that applies it read it one way.)
    """
    v = str(value or "").strip()
    if v.lower().startswith(("http://", "https://")):
        return guess_where(v) or "other", v, ""
    key = v.lower().replace(" ", "")
    for k, (label_, _pat) in WHERE.items():
        if key in (k, label_.lower().replace(" ", "")):
            return k, None, ""
    if "email" in key or "mail" in key:
        return "email", None, v
    if "recruit" in key or "agency" in key:
        return "recruiter", None, v
    return "other", None, v


def build(where: str, url: str, by: str = "owner", note: str = "",
          owner: str = "") -> dict:
    """The record written onto the company."""
    rec = {
        "where": where,
        "label": label(where),
        "url": (url or "").strip() or None,
        "note": (note or "").strip() or None,
        "on": dt.date.today().isoformat(),
        "by": by or "owner",
    }
    if where == "parent":
        rec["board_owner"] = (owner or "").strip()
    return rec


def sentence(rec: dict, counted: int = 0) -> str:
    """How the public card says it. Plain, and honest about the limit.

    `counted` is how many of this company's roles the board is actually
    showing. It matters because every branch below used to end "so the roles
    are not counted here", and that stops being true the moment somebody
    captures the page: capture writes into data/manual.json, build_board keys
    those rows exactly like fetched ones, and count_openings counts them. The
    sentence would then sit directly above the roles it says are not there.
    """
    if not rec:
        return ""
    where = rec.get("where")
    if where == "email":
        return ("They do not run a public job board - openings go out by email. "
                "There may well be roles open that this page cannot show.")
    if where == "recruiter":
        return ("They hire through an outside recruiter rather than a public "
                "board, so their openings are not listed here.")
    if where == "parent":
        who = (rec.get("board_owner") or "").strip()
        whose = f"{who}\u2019s" if who else "their parent company\u2019s"
        return (f"They do not run a board of their own - their openings go on "
                f"{whose} board, alongside everyone else\u2019s. Most of the "
                f"roles there will not be theirs, so the link is a starting "
                f"point rather than a list of their jobs.")
    where_ = rec.get("label") or "another site"
    if counted:
        # READ BY HAND, AND SAID SO. A captured role is a real role and is
        # counted like any other, but nothing re-checks it on a schedule, so
        # the card must not imply the same freshness as a monitored board.
        return (f"They advertise their openings on {where_} rather than a job "
                f"board we can read. The {counted} role"
                f"{'s' if counted != 1 else ''} below "
                f"{'were' if counted != 1 else 'was'} read off that page by "
                f"hand, so nothing refreshes {'them' if counted != 1 else 'it'} "
                f"automatically - the link goes straight to their listings.")
    return (f"They advertise their openings on {where_} "
            f"rather than a job board we can read, so the roles are not counted "
            f"here - the link goes straight to their listings.")
