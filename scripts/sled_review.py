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
buyers that is really on the page, no page read that names a public one,
AND every page picked as saying who it sells to actually read; a page that
does not mention government is not a company that does not sell to it, a
page that would not read says nothing either way, and both answers are
"unclear" (blind review, 2026-11-24: a bot wall on /who-we-serve left the
home page alone to close the issue).

ONE DEFINITION OF THE QUESTION. This asks exactly what write_profiles asks in
--buyer-only (BUYER_TASK, under agents.BUYER_RULES) and checks the answer at
the same door, agents.check_buyer, against the text this run fetched: a
verdict stands only on a verbatim quote of at least 20 characters that is
really on the page it names. The model's own words are never shown to anyone;
what is printed is a fixed sentence and the checked quote.

THE PAGES ARE READ THE WAY EVERY COMPANY PAGE IS READ: fetch_profiles.grab,
which goes through ats._page (robots.txt asked at every hop, the crawler's own
name, the per-host gate). The home page and at most OWN_PAGES of the company's
own pages about who buys from it; never another host: the links are the
site's own (fetch_profiles.links), and a redirect hop off the site is refused
before it is asked for (fetch_profiles.same_site, through grab's `may`), so a
page that 301s to a parent company is a page that did not read, never the
parent's words filed as the company's own.

NEVER A CRASH. Whatever this review did not foresee is "unclear" in fixed
words, because a traceback is what a crash would post on the public issue.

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
import ats                                                      # noqa: E402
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

# TWO WORD LISTS, BECAUSE THE TWO BRAKES PULL OPPOSITE WAYS (blind review,
# 2026-11-24). Both are matched on agents._pf_norm-folded text, the fold the
# quote door uses, so 'K–12' (en dash) and 'K‑12' (non-breaking hyphen) read
# as 'k-12' (they did not, and a schools vendor's issue was closed).
#
# PUBLIC_WORDS, the close brake: "not_sled" is refused if ANY page read, or
# the quote itself, so much as mentions a public market, because then the
# pages do not say "private buyers only" and a person decides. Broad on
# purpose: a false match costs a person's look, never a wrong close.
PUBLIC_WORDS = re.compile(
    r"\b(government(s|al)?|gov|gov ?tech|civic\w*|public[- ]sector|"
    r"public (entit\w*|agenc\w*|bodies|institutions?|organi[sz]ations?|"
    r"employers?|works|safety|transit|utilit\w*|librar\w*|health|schools?)|"
    r"state and local|state,? local|sled|municipal\w*|cit(y|ies)|count(y|ies)|"
    r"towns?|townships?|villages?|tribal|agenc(y|ies)|authorit(y|ies)|"
    r"schools?|districts?|k-?12|edtech|education\w*|higher ed\w*|"
    r"universit(y|ies)|colleges?|campus(es)?|utilit(y|ies)|police|sheriff\w*|"
    r"law enforcement|fire (department|service)s?|first responders?|911|"
    r"transit|courts?|judicia\w*|departments? of|dmvs?)\b", re.I)

# PUBLIC_BUYER, the belongs check: a "yes" quote must NAME a public buyer (a
# government, a state or local body, a school), or the model said yes on a
# sentence that does not say it. It asks what BUYER_RULES asks - a government
# buyer - so a federal one counts here too, as it does in write_profiles.
# Strict on purpose: a bare word that private buyers share is not enough -
# 'marketing agencies', 'Kansas City Royals', 'tennis courts', 'Porsche 911'
# all passed the one broad list. A head word counts bare only where nobody
# private uses it (police, municipalities, school districts, K-12); the rest
# count only with the word that makes them public ('cities' is a place in
# "offices in 12 cities"; "cities and towns" and "city governments" are
# buyers).
_BUYER_TERMS = (
    r"governments?", r"governmental", r"gov ?tech", r"public[- ]sector",
    r"state and local", r"state,? local", r"state (agenc\w*|departments?)",
    r"sled (market|customers?|agenc\w*|sector|space|organi[sz]ations?|"
    r"entit\w*|accounts?|buyers?)",
    r"municipal\w*", r"cities (and|&) (counties|towns|villages)",
    r"city (of|and county|governments?|halls?|clerks?|managers?|councils?|"
    r"departments?|agenc\w*|staff|officials?|leaders?)",
    r"counties", r"county of",
    r"county (governments?|agenc\w*|departments?|clerks?|offices?|officials?|"
    r"staff|commissions?|boards?|courts?|jails?|sheriffs?|level|and cit\w*|"
    r"and state|and municipal\w*)",
    r"towns? (governments?|halls?|clerks?|managers?|councils?)", r"townships",
    r"tribal (governments?|nations?)",
    r"(government|public|state|local|county|city|municipal|transit|"
    r"transportation|law enforcement|police|public safety|emergency|regulatory|"
    r"tribal|housing|water|environmental|education|educational|school|fire|"
    r"federal) agenc(y|ies)",
    r"(transit|port|airport|housing|public|water|parking|turnpike|toll|"
    r"regional|school|library) authorit(y|ies)",
    r"(school|special|utility|water|wastewater|sanitation|park|parks|fire|"
    r"transit|library|irrigation|hospital|conservation|improvement|"
    r"community college) districts?",
    r"schools", r"public schools?",
    r"school (districts?|boards?|systems?|divisions?|administrators?|leaders?)",
    r"k-?12", r"higher (education|ed)", r"universit(y|ies)", r"colleges?",
    r"education (agenc\w*|departments?|institutions?|market|sector|"
    r"customers?|leaders?)",
    r"police", r"sheriff\w*", r"law enforcement", r"first responders?",
    r"public (safety|works|transit|transportation|utilit\w*|librar\w*|health|"
    r"entit\w*|agenc\w*|bodies|institutions?|organi[sz]ations?|employers?)",
    r"fire (departments?|services?|districts?|agenc\w*|rescue|stations?)",
    r"(police|fire|sheriff'?s?|public works|transportation|health|parks|"
    r"planning|building|permitting|corrections|motor vehicles|utilities|"
    r"water) departments?",
    r"departments? of (transportation|motor vehicles|public works|education|"
    r"corrections|health|revenue|labor|state|justice|public safety|parks)",
    r"transit (agenc\w*|authorit\w*|systems?|operators?|districts?)",
    r"(911|e911|9-1-1) (centers?|dispatch\w*|call centers?|communications|"
    r"agenc\w*|operations|systems?)",
    r"psaps?", r"public safety answering points?",
    r"emergency communications centers?",
    r"(state|county|municipal|local|trial|district|superior|circuit|appellate|"
    r"family|juvenile|probate) courts?",
    r"court (systems?|administrators?|clerks?)", r"clerks? of (the )?courts?",
    r"judiciar\w*", r"judicial (branch|councils?|systems?)",
    r"election (officials?|offices?|administrators?|departments?|boards?|"
    r"jurisdictions?)", r"boards? of elections?", r"legislatures?",
    r"(public|municipal|water|wastewater) utilit(y|ies)",
    r"utility districts?", r"parks and rec\w*", r"jails",
)
PUBLIC_BUYER = re.compile(r"\b(" + "|".join(_BUYER_TERMS) + r")\b", re.I)


def _fold(text: str) -> str:
    """What the two word lists read: the quote door's own fold (curly quotes
    and every dash to ASCII, NFKC, casefold, one space per run)."""
    return agents._pf_norm(str(text or ""))


def names_public(text: str) -> bool:
    """The close brake: does this text mention a public market at all?"""
    return bool(PUBLIC_WORDS.search(_fold(text)))


def names_public_buyer(text: str) -> bool:
    """The belongs check: does this text name a public buyer?"""
    return bool(PUBLIC_BUYER.search(_fold(text)))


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


def stay_on(home: str):
    """The hop rule for every page this review reads: the company's own site
    (fetch_profiles.same_site). Asked by ats.follow BEFORE a hop is sent,
    its robots.txt included, so another host is never asked for anything."""
    def may(u: str) -> None:
        if fp.same_site(u, home):
            return
        try:
            there = up.urlsplit(u).hostname or "?"
        except ValueError:
            there = "?"
        raise ats.AtsError(f"leads off to {there}, which is not the company's "
                           f"own site")
    return may


def read_site(url: str) -> tuple[list[dict], list[str], str]:
    """(pages read, own pages picked that did not read, why nothing read) -
    the home page first, then its own pages, none of them off its site."""
    may = stay_on(url)
    home = fp.grab(url, keep_html=True, may=may)
    if home.get("unread"):
        return [], [], f"the company's site would not read ({home['unread'][:80]})"
    html = home.pop("html", "")
    pages, missed = [home], []
    for u in own_pages(html, url):
        pg = fp.grab(u, may=may)
        if pg.get("unread"):
            missed.append(u)
        else:
            pages.append(pg)
    return pages, missed, ""


def _unclear(why: str, pages=(), missed=()) -> dict:
    return {"verdict": UNCLEAR, "reason": why, "quote": "", "page": "",
            "read": [p["url"] for p in pages], "unread": list(missed)}


def review(url: str, *, reviews_today: int | None = None) -> dict:
    """One submission's answer: {verdict, reason, quote, page, read, unread}.

    NEVER A CRASH (blind review, 2026-11-24: one malformed link on a readable
    home page raised out of here, and the workflow posted the traceback on
    the public issue). Anything _review did not foresee is "unclear", in
    fixed words naming only the kind of error."""
    try:
        return _review(url, reviews_today=reviews_today)
    except Exception as exc:                                    # noqa: BLE001
        return _unclear(f"the review stopped on an error ({type(exc).__name__}), "
                        f"so nothing was decided")


def _review(url: str, *, reviews_today: int | None = None) -> dict:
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
    pages, missed, why = read_site(url)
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
                        "taken", pages, missed)
    if not isinstance(got, dict):
        return _unclear("the model gave no usable answer", pages, missed)
    texts = {p["url"]: p["text"] for p in pages}
    err = agents.check_buyer(got, texts)
    if err:
        rule = err.split(".", 1)[0]
        return _unclear(f"the model's answer did not pass the quote check "
                        f"(agents.check_buyer rule {rule})", pages, missed)
    # WHAT LEAVES HERE IS FIXED WORDS AND THE CHECKED QUOTE. Of the model's
    # answer only the quote that carried the verdict and the page it is on
    # are kept: its why, its buyer sentence and the other quote are not.
    if got.get("sells_to_gov") == "yes":
        q, u = str(got.get("buyer_quote") or ""), str(got.get("buyer_url") or "")
        if not names_public_buyer(q):
            return _unclear("the quote offered for a public buyer does not "
                            "name one", pages, missed)
        # A partial read still proves a "yes": the quote is on a page read.
        return {"verdict": BELONGS, "reason": "", "quote": q.strip(),
                "page": u.strip(), "read": [p["url"] for p in pages],
                "unread": missed}
    if got.get("sells_to_gov") == "no" and got.get("names_other_buyers") == "yes":
        q, u = str(got.get("other_quote") or ""), str(got.get("other_url") or "")
        # A PARTIAL READ NEVER PROVES "ONLY PRIVATE BUYERS": the page that
        # was picked as saying who it sells to is the one most likely to name
        # a public buyer, and it said nothing because it was not read.
        if missed:
            return _unclear(f"the site names private buyers, but {len(missed)} "
                            f"of its own pages about who it sells to would not "
                            f"read", pages, missed)
        if names_public(q) or any(names_public(t) for t in texts.values()):
            return _unclear("the site names private buyers, and its pages also "
                            "mention public ones", pages, missed)
        return {"verdict": NOT_SLED, "reason": "", "quote": q.strip(),
                "page": u.strip(), "read": [p["url"] for p in pages],
                "unread": []}
    return _unclear("the company's own pages do not say who it sells to",
                    pages, missed)


def shown(q: str) -> str:
    """A checked quote, safe to post: one line, no fence, no @mention."""
    q = " ".join(str(q or "").split()).replace("`", "'")
    return re.sub(r"@(?=\w)", "@​", q)[:agents.BUYER_MAX]


def report(r: dict) -> str:
    """What the issue and the pull request say. Fixed words plus the quote."""
    read = "\n".join([f"    read {u}" for u in r.get("read") or []]
                     + [f"    could not read {u}" for u in r.get("unread") or []])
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
