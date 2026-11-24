#!/usr/bin/env python3
"""Does a suggested company sell to US state and local government or schools?

    python3 scripts/sled_review.py https://example.com     # one review, printed

THE PUBLIC FORM'S FIRST QUESTION (owner, 2026-11-24: "add a company doesnt
claim ownership, the system should review what the company is and whether it
actually belongs on sledjobs"). `add_company.py --review` runs this before it
proposes anything, and add-company.yml branches on the answer:

  belongs    the company's own site names a public buyer, in words quoted
             from the page -> the pull request as before, the quote in it
  not_sled   the site's own words name private buyers, and no page read
             names a public one -> the issue is closed, the quote with it
  unclear    everything else: no quote either way, a site that will not
             read, no model key, the day's budget spent, an answer the door
             refused -> the issue stays open for a person, no pull request

NEVER CLOSED ON MISSING EVIDENCE. "not_sled" needs a quote naming private
buyers that is really on the page AND no page read that names a public one;
a page that does not mention government is not a company that does not sell
to it, and that answer is "unclear".

ONE DEFINITION OF THE QUESTION. This asks exactly what write_profiles asks in
--buyer-only (BUYER_TASK, under agents.BUYER_RULES) and checks the answer at
the same door, agents.check_buyer, against the text this run fetched: a
verdict stands only on a verbatim quote of at least 20 characters that is
really on the page it names. The model's own words are never shown to anyone;
what is printed is a fixed sentence and the checked quote.

THE PAGES ARE READ THE WAY EVERY COMPANY PAGE IS READ: fetch_profiles.grab,
which goes through ats._page (robots.txt asked at every hop, the crawler's own
name, the per-host gate). The home page and at most OWN_PAGES of the company's
own pages about who buys from it; never another host (fetch_profiles.links).

ONE MODEL CALL PER SUBMISSION, no repair call, on the cheapest model this repo
judges with (MODEL, Sonnet 5 at $2 in / $10 out a million tokens). The prompt
is at most three pages of agents.PROFILE_PAGE_CHARS plus the rules: about
7,500 tokens in and 300 out, so about 2 cents a submission at most. MAX_PER_DAY
caps the calls across every submission, because an issue opened on GitHub
directly skips the form's own caps (functions/api/submit.js).
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import pathlib
import re
import sys
import urllib.parse as up

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import agents                                                   # noqa: E402
import fetch_profiles as fp                                     # noqa: E402
import llm                                                      # noqa: E402

# The cheapest model this repo judges with: judge.py, gate.py and the buyer
# question in write_profiles all ask llm.DEFAULT_MODEL. Named here, not
# inherited, so the cost CLAUDE.md states cannot change under it.
MODEL = "claude-sonnet-5"
MAX_OUT = 1000           # the buyer answer is ~150-300 tokens; thinking is off
OWN_PAGES = 2            # besides the home page
MAX_PER_DAY = 40         # model calls a day, every submission counted
KIND = "sled-review"     # what the spend log calls it

BELONGS, NOT_SLED, UNCLEAR = "belongs", "not_sled", "unclear"

# Which of the company's own pages say who it sells to, best first. A path
# segment that starts with one of these words; the first match ranks it.
WHO_FIRST = ("who-we-serve", "who-we-help", "who-we-work", "industries",
             "industry", "markets", "sectors", "government", "public-sector",
             "state-and-local", "local-government", "education", "k-12", "k12",
             "schools", "customers", "clients", "case-stud", "solutions",
             "about", "company")

# A PUBLIC BUYER, named in words. Used twice and both times as a brake:
#   - a "belongs" quote must name one, or the model said yes on a sentence
#     that does not say it;
#   - "not_sled" is refused if ANY page read names one, because then the
#     pages do not say "private buyers only", and a person decides.
# A false match costs a person's look, never a wrong close.
PUBLIC_BUYER = re.compile(
    r"\b(government(s|al)?|gov\b|public[- ]sector|state and local|"
    r"state,? local|municipal\w*|cit(y|ies)|"
    r"count(y|ies)|towns?|townships?|villages?|agenc(y|ies)|"
    r"schools?|(school|special|utility|water|park|fire|transit) districts?|k-?12|"
    r"universit(y|ies)|colleges?|campus(es)?|"
    r"public (works|safety|transit|utilit\w*|librar\w*|health)|police|sheriff\w*|"
    r"law enforcement|fire (department|service)s?|first responders?|911|"
    r"transit (agenc\w*|authorit\w*|systems?|operators?)|courts?|"
    r"departments? of)\b", re.I)

_asked = 0               # one call per submission: per process, at most one


def _rank(u: str) -> int | None:
    segs = [s for s in (up.urlsplit(u).path or "/").lower().split("/") if s]
    best = None
    for s in segs:
        for i, w in enumerate(WHO_FIRST):
            if s.startswith(w):
                best = i if best is None else min(best, i)
                break
    return best


def own_pages(html: str, home: str) -> list[str]:
    """At most OWN_PAGES of the company's own pages about who it sells to.

    fetch_profiles.links keeps the same site only and dedupes one page under
    two spellings; NOT_A_PAGE drops careers, privacy, login and the like."""
    home_key = ((up.urlsplit(home).hostname or "").lower().removeprefix("www."),
                (up.urlsplit(home).path or "/").rstrip("/").lower())
    scored = []
    for n, u in enumerate(fp.links(html or "", home)):
        p = up.urlsplit(u)
        if fp.NOT_A_PAGE.search(p.path or "/"):
            continue
        if ((p.hostname or "").lower().removeprefix("www."),
                (p.path or "/").rstrip("/").lower()) == home_key:
            continue
        r = _rank(u)
        if r is not None:
            scored.append((r, n, u))
    return [u for _, _, u in sorted(scored)[:OWN_PAGES]]


def read_site(url: str) -> tuple[list[dict], str]:
    """(pages read, why not) - the home page first, then its own pages."""
    home = fp.grab(url, keep_html=True)
    if home.get("unread"):
        return [], f"the company's site would not read ({home['unread'][:80]})"
    html = home.pop("html", "")
    pages = [home]
    for u in own_pages(html, url):
        pg = fp.grab(u)
        if not pg.get("unread"):
            pages.append(pg)
    return pages, ""


def _unclear(why: str, pages=()) -> dict:
    return {"verdict": UNCLEAR, "reason": why, "quote": "", "page": "",
            "read": [p["url"] for p in pages]}


def review(url: str, *, reviews_today: int | None = None) -> dict:
    """One submission's answer: {verdict, reason, quote, page, read}."""
    global _asked
    # NOTHING TO ASK WITH, NOTHING READ: somebody else's server is not spent
    # on a review that cannot happen.
    if reviews_today is not None and reviews_today > MAX_PER_DAY:
        return _unclear(f"today's {MAX_PER_DAY} reviews are used up, so no "
                        f"model was asked")
    if not llm.key():
        return _unclear("no model key is set here, so nothing was asked")
    if _asked:
        return _unclear("this run already asked once")
    pages, why = read_site(url)
    if not pages:
        return _unclear(why)
    import write_profiles                           # BUYER_TASK, one definition
    brief = {"id": "submission", "website": url,
             "pages": agents._brief_pages(pages), "rules": agents.BUYER_RULES}
    said = io.StringIO()            # llm prints API detail; none of it is public
    try:
        _asked += 1
        with contextlib.redirect_stderr(said):
            got = llm.ask(write_profiles.BUYER_TASK, json.dumps(brief, indent=1),
                          KIND, model=MODEL, max_tokens=MAX_OUT, thinking=False)
    except llm.Refused:
        return _unclear("the run's model budget is spent, so no answer was "
                        "taken", pages)
    if not isinstance(got, dict):
        return _unclear("the model gave no usable answer", pages)
    texts = {p["url"]: p["text"] for p in pages}
    err = agents.check_buyer(got, texts)
    if err:
        rule = err.split(".", 1)[0]
        return _unclear(f"the model's answer did not pass the quote check "
                        f"(agents.check_buyer rule {rule})", pages)
    if got.get("sells_to_gov") == "yes":
        q, u = str(got.get("buyer_quote") or ""), str(got.get("buyer_url") or "")
        if not PUBLIC_BUYER.search(q):
            return _unclear("the quote offered for a public buyer does not "
                            "name one", pages)
        return {"verdict": BELONGS, "reason": "", "quote": q.strip(),
                "page": u.strip(), "read": [p["url"] for p in pages]}
    if got.get("sells_to_gov") == "no" and got.get("names_other_buyers") == "yes":
        q, u = str(got.get("other_quote") or ""), str(got.get("other_url") or "")
        if PUBLIC_BUYER.search(q) or any(PUBLIC_BUYER.search(t) for t in texts.values()):
            return _unclear("the site names private buyers, and its pages also "
                            "mention public ones", pages)
        return {"verdict": NOT_SLED, "reason": "", "quote": q.strip(),
                "page": u.strip(), "read": [p["url"] for p in pages]}
    return _unclear("the company's own pages do not say who it sells to", pages)


def shown(q: str) -> str:
    """A checked quote, safe to post: one line, no fence, no @mention."""
    q = " ".join(str(q or "").split()).replace("`", "'")
    return re.sub(r"@(?=\w)", "@​", q)[:agents.BUYER_MAX]


def report(r: dict) -> str:
    """What the issue and the pull request say. Fixed words plus the quote."""
    read = "\n".join(f"    read {u}" for u in r.get("read") or [])
    if r["verdict"] == BELONGS:
        return ("REVIEW: sells to state and local government or schools, in "
                f"its own words:\n    \"{shown(r['quote'])}\"\n    ({r['page']})"
                + (f"\n{read}" if read else ""))
    if r["verdict"] == NOT_SLED:
        return ("REVIEW: not added. The company's own site names only private "
                f"buyers: \"{shown(r['quote'])}\" ({r['page']})."
                + (f"\n{read}" if read else ""))
    return (f"REVIEW: unclear, so a person decides: {r['reason']}."
            + (f"\n{read}" if read else ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--reviews-today", type=int, default=None)
    a = ap.parse_args()
    url = a.url if a.url.startswith("http") else "https://" + a.url
    r = review(url, reviews_today=a.reviews_today)
    print(report(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
