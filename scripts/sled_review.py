#!/usr/bin/env python3
"""Does a suggested company sell to US state and local government or schools?

    python3 scripts/sled_review.py https://example.com     # one review, printed

THE PUBLIC FORM'S FIRST QUESTION (owner, 2026-11-24: "add a company doesnt
claim ownership, the system should review what the company is and whether it
actually belongs on sledjobs"). `add_company.py --review` runs this before it
proposes anything, and add-company.yml branches on the answer:

  belongs    the company's own site names a US state or local government or
             school buyer, in words quoted from the page -> the pull request
             as before, the quote in it
  not_sled   the site's own words name private buyers, and no page read
             names a public one -> the issue is closed, the quote with it
  unclear    everything else: no quote either way, a site that will not
             read, the day's budget spent, an answer the door refused -> the
             issue stays open for a person, no pull request. Five of them
             carry `held`, so the issue says which in a plain sentence:
               held "off"      no model key: the review is switched off
                               (owner, 2026-11-25: "Hold this step for later
                               but build the infrastructure now"), nothing is
                               read and nothing is asked. Adding the
                               ANTHROPIC_API_KEY repository secret turns it
                               on; no code changes (CLAUDE.md says how). The
                               ADD_COMPANY_REVIEW repository variable set to
                               anything but "on" turns it off again
               held "stranger" the issue was opened by somebody other than
                               the site's form or a maintainer: the review
                               runs on what the form sends, which caps
                               itself, never on what any GitHub account can
                               open (add-company.yml's gate; launch, owner
                               2026-12-14: "review each company by reading
                               its site" - inside his API credit)
               held "cap"      today's MAX_PER_DAY reviews are used up
               held "federal"  the pages read name no US state or local
                               government or school buyer, and do name a
                               federal one: it reads as federal-only
               held "abroad"   ...and name only public buyers outside the US
             The owner, 2026-11-25, "No, SLED only": a vendor that sells only
             to the federal government, or only outside the US, does not
             belong here. It is HELD, never closed on that ground alone,
             because a closed issue is a ruling and this is a reading.

NEVER CLOSED ON MISSING EVIDENCE. "not_sled" needs a quote naming private
buyers that is really on the page, no page read that names a public one,
AND every page picked as saying who it sells to read IN FULL; a page that
does not mention government is not a company that does not sell to it, a
page that would not read says nothing either way, and so does the part of a
page past fetch_profiles.MAX_TEXT, which grab does not keep: all of these
are "unclear" (blind review, 2026-11-24: a bot wall on /who-we-serve left
the home page alone to close the issue; a public-market footer past the cut
of a long home page never stopped the close).

THE SLED QUESTION, AT THE BUYER DOOR. write_profiles asks whether ANY
government buys (BUYER_TASK under agents.BUYER_RULES). This board lists
companies that sell to US state and local government or to schools, and
federal is out of scope (CLAUDE.md, "Federal is out of scope"), so this asks
that (SLED_RULES, sled_task): BUYER_RULES with the question and the meaning
of "yes" replaced, and every other rule as written (blind review,
2026-11-24: a federal-only vendor and a UK councils vendor both came back
"belongs"). The answer is checked at the same door, agents.check_buyer,
against the text this run fetched: a verdict stands only on a verbatim quote
of at least 20 characters that is really on the page it names, and a "yes"
quote must name a state or local government or school buyer itself, not
only a federal one or one outside the US (sled_buyer_problem), and AS A
BUYER: a county, a school or K-12 named as a place, a consumer, a past job
or under a negation is not one (second blind review, 2026-11-24, held over
to 2026-11-25: 'homeowners in 12 counties', 'homes near top-rated schools',
'K-12 students and their parents' and 'we do not sell to government
agencies or schools' each counted as a public buyer). The model's own words
are never shown to anyone; what is printed is a fixed sentence and the
checked quote.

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
7,500 tokens in and 300 out, so about 2 cents a submission (2.5 cents if the
answer ran to MAX_OUT). MAX_PER_DAY caps the calls a day, so at most about 25
cents a day. THE WORKFLOW DECIDES FIRST (add-company.yml, "Who opened it, and
today's count"): it hands the model key to the review step only when the
issue came from the site's form or a maintainer and today's count is under
MAX_PER_DAY, and passes what it decided as `gate`; the checks here are the
second fence, and they say in words why nothing was asked.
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
# MODEL CALLS A DAY. add-company.yml's REVIEWS_PER_DAY is the same number
# (selftest holds the two equal): it counts the day's add-company issues the
# review may run on - the form's and the maintainers' - and past it hands no
# key to the review step. 10, not the form's 40 (launch, 2026-12-14): at
# about 2.5 cents a review at most that is about 25 cents a day, whoever
# fills the form, inside the owner's API credit.
MAX_PER_DAY = 10
KIND = "sled-review"     # what the spend log calls it

BELONGS, NOT_SLED, UNCLEAR = "belongs", "not_sled", "unclear"
# an unclear review that says why in a plain sentence of its own (`held`)
OFF, FEDERAL_ONLY, ABROAD_ONLY = "off", "federal", "abroad"
STRANGER, CAP = "stranger", "cap"
# what add-company.yml's gate may pass: "run" lets the review ask, and the
# other three are held here before anything is read
GATES = ("run", OFF, STRANGER, CAP)
SAYS = {
    OFF: "the automatic review is switched off, so nothing was read and no "
         "model was asked",
    STRANGER: "the automatic review runs only on suggestions sent through the "
              "form on the SLED JOBS site, so nothing was read and no model "
              "was asked",
    CAP: f"today's {MAX_PER_DAY} automatic reviews are used up, so nothing "
         f"was read and no model was asked",
    FEDERAL_ONLY: "the company's own site reads as federal-only: every US "
                  "government buyer its pages name is federal, and this board "
                  "lists companies that sell to US state and local government "
                  "or schools",
    ABROAD_ONLY: "the company's own site reads as selling only to governments "
                 "outside the US, and this board lists companies that sell to "
                 "US state and local government or schools",
}

# THE QUESTION THIS BOARD ASKS. Only `question`, `sells_to_gov` and
# `buyer_evidence` differ from agents.BUYER_RULES; the absence, confidence,
# one-line quote and no-flags rules are the door's own, unchanged, because
# agents.check_buyer refuses on exactly those.
SLED_QUESTION = ("who buys this company's product, and is a US state or local "
                 "government, or a school, one of them?")
SLED_RULES = dict(
    agents.BUYER_RULES,
    question=SLED_QUESTION + " Answer from these pages only.",
    sells_to_gov=(
        "'yes' ONLY where a page names a US state or local government buyer "
        "or a school: a state agency, city, county, town, school district, "
        "college, transit agency, utility district, court, police or fire "
        "department, or state and local government or K-12 named as a market "
        "they sell to. A federal agency, the military or a government outside "
        "the US is NOT one, and where those are the only government buyers "
        "named the answer is 'unclear'. 'no' where the pages name who buys "
        "and none of them is a government or a school. 'unclear' where the "
        "pages do not say who buys."),
    buyer_evidence=(
        "a 'yes' needs buyer_url and buyer_quote: an unbroken verbatim run of "
        "at least 20 characters from that page naming the state, local or "
        "school buyer itself. A quote is the only thing that can carry a "
        "'yes'."),
)


def sled_task() -> str:
    """write_profiles.BUYER_TASK with this board's question in place of its
    own: the same instructions after it and the same JSON shape, which
    agents.check_buyer reads. Built at call time, so a BUYER_TASK reworded
    past recognition is an error inside review() ("unclear"), never the
    government question asked under this board's name."""
    import write_profiles
    t = write_profiles.BUYER_TASK
    return ("Answer ONE question about this company using ONLY the pages\n"
            f"given: {SLED_QUESTION}\n\n" + t[t.index("Obey `rules` exactly"):])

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
# names_public() reads it TOGETHER WITH every stricter list below, so the
# brake can never know fewer public buyers than the "yes" check does (blind
# review, 2026-11-24: it missed 14 of the strict list's own phrases - health
# departments, state legislatures, PSAPs - and an honest "no" on a page
# whose short 'Who we serve' lines named them closed the issue). The words
# after the first block are the ones that review found missing; where a bare
# word is everyday private usage ('libraries' of code, 'dispatch' of
# freight, 'parks' of offices), the phrase that makes it public is listed.
PUBLIC_WORDS = re.compile(
    r"\b(government(s|al)?|gov|gov ?tech|civic\w*|public[- ]sector|"
    r"public (entit\w*|agenc\w*|bodies|institutions?|organi[sz]ations?|"
    r"employers?|works|safety|transit|utilit\w*|librar\w*|health|schools?|"
    r"services?|servants?|officials?|employees?|funds?|procurement|housing|"
    r"records)|"
    r"state and local|state,? local|sled|municipal\w*|cit(y|ies)|count(y|ies)|"
    r"towns?|townships?|villages?|tribal|agenc(y|ies)|authorit(y|ies)|"
    r"schools?|districts?|k-?12|edtech|education\w*|higher ed\w*|"
    r"universit(y|ies)|colleges?|campus(es)?|utilit(y|ies)|police|sheriff\w*|"
    r"law enforcement|fire (department|service)s?|first responders?|911|"
    r"transit|courts?|judicia\w*|departments? of|dmvs?|"
    # states and their legislatures
    r"(\d+|fifty|all fifty|several|many|most|dozens of) states|"
    r"states,? (and|&|or) (territories|counties|cities|municipalities|"
    r"localities|local)|state (governments?|agenc\w*|departments?|"
    r"legislat\w*|officials?|employees?|programs?|contracts?|or local|"
    r"& local)|statewide|localit\w*|local (governments?|agenc\w*|"
    r"authorit\w*|councils?|officials?|leaders?|jurisdictions?)|"
    r"jurisdictions?|legislatures?|legislators?|legislative (bodies|branch|"
    r"staff|offices?|drafting|services)|bill drafting|lawmakers?|"
    # elections
    r"elections?|electoral|voters?|voting|ballots?|polling places?|"
    # libraries
    r"librarians?|(public|school|county|city|municipal|academic|university|"
    r"state|research|branch) librar(y|ies)|librar(y|ies) (systems?|"
    r"districts?|boards?|patrons?|branches|staff|cooperatives?|consortia)|"
    r"\d[\d,]* librar(y|ies)|"
    # corrections
    r"correctional|corrections (departments?|agenc\w*|facilit\w*|officers?|"
    r"industry|market|professionals)|inmates?|incarcerat\w*|jails?|"
    r"prisons?|detention (centers?|facilit\w*)|probation|parole|reentry|"
    # transportation
    r"(state|county|city|local|metropolitan) dots?|transportation "
    r"(departments?|agenc\w*|authorit\w*|officials?|planners?|planning|"
    r"districts?)|tolling|toll (roads?|operators?|authorit\w*|agenc\w*)|"
    r"turnpikes?|metropolitan planning|mpos?|"
    # parks
    r"parks? (and|&) rec\w*|recreation (departments?|centers?|districts?|"
    r"agenc\w*)|parks? (districts?|agenc\w*|departments?|services?)|"
    r"(state|national|city|county|municipal) parks?|"
    # emergency communications
    r"psaps?|e911|9-1-1|dispatch (centers?|centres?|agenc\w*)|"
    r"(emergency|911|public safety) dispatch\w*|emergency (communications?|"
    r"management|services|medical services)|"
    # health and human services
    r"human services|social services|health and human|health departments?|"
    r"medicaid|medicare|child welfare|child support|"
    # housing
    r"housing (authorit\w*|agenc\w*|departments?|programs?|assistance|"
    r"vouchers?)|section 8|"
    # water
    r"water (utilit\w*|districts?|departments?|agenc\w*|authorit\w*|"
    r"systems?|boards?)|wastewater|stormwater|drinking water|sewers?|"
    # permitting
    r"permitting|building permits?|permit (applications?|offices?|"
    r"counters?|review)|code enforcement|zoning|land use|planning "
    r"(departments?|commissions?|boards?|and zoning)|"
    # schools, by who is in them
    r"teachers?|students?|classrooms?|educators?|superintendents?|pupils?|"
    # federal: out of scope, but a public market, so never "private only"
    r"federal\w*|fedramp|dod|defen[cs]e (agenc\w*|departments?|industrial "
    r"base|contractors?)|military|armed forces|veterans affairs|"
    r"intelligence (community|agenc\w*)|civilian agencies|"
    # public buyers outside the US
    r"(city|county|town|borough|district|parish|local|regional|state) "
    r"councils?|\d+ councils|ministr(y|ies)|nhs|g-cloud|provincial|"
    r"parliament\w*|crown corporations?|central government|national "
    r"government|"
    # how the public sector buys
    r"cooperative (contracts?|purchasing)|sourcewell|naspo|omnia partners)\b",
    re.I)

# THE "YES" CHECK: a "yes" quote must NAME a US state or local government or
# school buyer, or the model said yes on a sentence that does not say it.
# Strict on purpose: a bare word that private buyers share is not enough -
# 'marketing agencies', 'Kansas City Royals', 'tennis courts', 'Porsche 911'
# all passed the one broad list. A head word counts bare only where nobody
# private uses it (police, municipalities, school districts, K-12); the rest
# count only with the word that makes them public ('cities' is a place in
# "offices in 12 cities"; "cities and towns" and "city governments" are
# buyers).
#
# AND NOT A FEDERAL OR FOREIGN ONE (blind review, 2026-11-24): "trusted by
# federal agencies across the Department of Defense", "case management for
# the federal government" and "the planning platform for UK local
# government" each opened a pull request that said the company sells to
# state and local government or schools. So bare 'governments', 'public
# sector', 'GovTech', 'government agencies' and 'federal agencies' are no
# longer a "yes": they do not say state, local or school, and a person reads
# them. Two tiers:
#
#   _SLED_TERMS    name a state or local government or a school by
#                  themselves: state and local, counties, city of, school
#                  districts, K-12, the Texas Department of Transportation
#   _SHARED_TERMS  public buyers that are state or local almost always but
#                  that a federal body can be too: police, law enforcement,
#                  public safety, district courts, the judiciary. They count
#                  only when the quote names nothing federal (FEDERAL).
#
# and a quote that names a place outside the US (ABROAD) counts only when it
# names the US too (IN_US).
_US_STATES = (
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado",
    "connecticut", "delaware", "florida", "georgia", "hawaii", "idaho",
    "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana", "maine",
    "maryland", "massachusetts", "michigan", "minnesota", "mississippi",
    "missouri", "montana", "nebraska", "nevada", "new hampshire", "new jersey",
    "new mexico", "new york", "north carolina", "north dakota", "ohio",
    "oklahoma", "oregon", "pennsylvania", "rhode island", "south carolina",
    "south dakota", "tennessee", "texas", "utah", "vermont", "virginia",
    "washington", "west virginia", "wisconsin", "wyoming",
    "district of columbia", "puerto rico")
_STATE_NAME = "(" + "|".join(_US_STATES) + ")"
_SLED_TERMS = (
    r"state and local", r"state,? local", r"state (or|&) local", r"localities",
    r"state (agenc\w*|departments|governments?|legislatures?|courts?|"
    r"offices|officials|employees)",
    r"state departments? of",
    _STATE_NAME + r"( state)? (department|dept\.?|office|division|agency|"
    r"bureau|board|commission) of",
    r"(state|commonwealth) of " + _STATE_NAME,
    r"local (governments?|agenc\w*|jurisdictions?|councils?|officials|"
    r"police|law enforcement|courts?|education agenc\w*)",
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
    r"(state|local|county|city|municipal|tribal|school|education|educational|"
    r"transit|housing|water|fire) agenc(y|ies)",
    r"(transit|port|airport|housing|water|parking|turnpike|toll|regional|"
    r"school|library) authorit(y|ies)",
    r"(school|special|utility|water|wastewater|sanitation|park|parks|fire|"
    r"transit|library|irrigation|hospital|conservation|improvement|"
    r"community college) districts?",
    r"schools", r"public schools?",
    r"school (districts?|boards?|systems?|divisions?|administrators?|leaders?)",
    r"k-?12", r"higher (education|ed)", r"universit(y|ies)", r"colleges?",
    r"education (agenc\w*|departments?|institutions?|market|sector|"
    r"customers?|leaders?)",
    r"sheriff\w*",
    r"fire (departments?|services?|districts?|agenc\w*|rescue|stations?)",
    r"(police|fire|sheriff'?s?|public works|transportation|health|parks|"
    r"planning|building|permitting|corrections|motor vehicles|utilities|"
    r"water) departments?",
    # 'the Department of Justice' is federal; 'departments of' (plural) are
    # the states' own, and so are these, which no federal department is named
    r"departments? of (motor vehicles|public works|corrections|revenue|"
    r"public safety|parks)",
    r"departments of (transportation|education|health|labor|justice|state)",
    r"transit (agenc\w*|authorit\w*|systems?|operators?|districts?)",
    r"public (works|transit|transportation|librar\w*|utilit\w*)",
    r"(911|e911|9-1-1) (centers?|dispatch\w*|call centers?|communications|"
    r"agenc\w*|operations|systems?)",
    r"psaps?", r"public safety answering points?",
    r"emergency communications centers?",
    r"(state|county|municipal|local|trial|superior|family|juvenile|probate|"
    r"traffic|city) courts?",
    r"election (officials?|offices?|administrators?|departments?|boards?|"
    r"jurisdictions?)", r"boards? of elections?", r"legislatures",
    r"(municipal|water|wastewater) utilit(y|ies)",
    r"utility districts?", r"parks and rec\w*", r"jails",
)
_SHARED_TERMS = (
    r"police", r"law enforcement", r"first responders?",
    r"public (safety|health)",
    r"(transportation|law enforcement|police|public safety|corrections|"
    r"emergency management) agenc(y|ies)",
    r"(district|circuit|appellate) courts?",
    r"court (systems?|administrators?|clerks?)", r"clerks? of (the )?courts?",
    r"judiciar\w*", r"judicial (branch|councils?|systems?)",
)
SLED_BUYER = re.compile(r"\b(" + "|".join(_SLED_TERMS) + r")\b", re.I)
SHARED_BUYER = re.compile(r"\b(" + "|".join(_SHARED_TERMS) + r")\b", re.I)
_BUYER_TERMS = _SLED_TERMS + _SHARED_TERMS
PUBLIC_BUYER = re.compile(r"\b(" + "|".join(_BUYER_TERMS) + r")\b", re.I)

# A federal buyer. The cabinet departments are named here in the singular,
# unqualified, which is how the federal ones are written ('the Department of
# Justice'); 'California Department of Justice' is a state's (_SLED_TERMS).
FEDERAL = re.compile(
    r"\b(federal\w*|fedramp|dod|department of (defen[cs]e|homeland security|"
    r"veterans affairs|justice|state|labor|education|transportation|health|"
    r"health and human services|energy|commerce|agriculture|interior|"
    r"treasury|the (army|navy|air force|interior|treasury))|"
    r"defen[cs]e (agenc\w*|departments?|industrial base)|military|"
    r"armed forces|army|navy|air force|marine corps|space force|coast guard|"
    r"intelligence (community|agenc\w*)|civilian agencies|"
    r"national (governments?|laborator\w*|labs?)|central governments?|"
    r"(u\.s\.|us|united states) government|veterans affairs)\b")
# A place outside the US, and the words that put the US back in the quote.
ABROAD = re.compile(
    r"(?<!\w)(uk|u\.k\.|united kingdom|great britain|britain|british|england|"
    r"scotland|scottish|wales|welsh|northern ireland|ireland|irish|canada|"
    r"canadian|australia\w*|new zealand|europe\w*|eu|emea|apac|nhs|g-cloud|"
    r"provinc(e|es|ial)|ministr(y|ies)|germany|france|netherlands|"
    r"nordic\w*|scandinavia\w*|mexico|latin america\w*|south america\w*|"
    r"asia\w*|africa\w*|middle east\w*|india|singapore|japan|philippines)"
    r"(?!\w)")
IN_US = re.compile(
    r"(?<!\w)(united states|new england|(?<!latin )(?<!south )(?<!central )"
    r"america\w*|" + "|".join(_US_STATES) + r")(?!\w)")
IN_US_RAW = re.compile(r"(?<![A-Za-z])(U\.S\.(A\.)?|USA|US)(?![A-Za-z])")

# A BUYER WORD IS A BUYER ONLY WHERE IT NAMES ONE (second blind review,
# 2026-11-24, held over to 2026-11-25). 'counties', 'schools', 'K-12' and
# 'colleges' are places and consumers as often as buyers: "serving homeowners
# in 12 counties", "homes near top-rated schools", "tutoring for K-12
# students and their parents", "jobs for college students" and "we do not
# sell to government agencies or schools" each passed the "yes" check, and a
# model that said yes on one would have opened a pull request saying the site
# names a state or local buyer. So every match of the two strict tiers is
# read in its frame, and does not count:
#
#   a place     after in / across / near / throughout / within / around /
#               at / from (up to four words such as 'the', 'top-rated', '12'
#               between), unless a use word comes first: "used in 5,000
#               schools" is a buyer, "homeowners in 12 counties" is a place
#   a consumer  before students, parents, families, kids, homeowners,
#               residents, admissions, tuition and the like, or after
#               "residents of" / "students of"
#   a past job  right after former, retired, ex- or veterans of: "founded
#               by former police officers" names no customer
#   a negation  after not, never, without, except, don't and the like, or
#               "no government (customers)", earlier in the same sentence
#
# The close brake (names_public) does NOT read frames: there a false match
# costs a person's look, never a wrong close, so it stays broad.
_MOD = (r"(?:the|a|an|our|your|their|its|this|that|all|every|each|many|most|"
        r"several|some|other|top|best|leading|local|nearby|surrounding|area|"
        r"neighbou?ring|major|[a-z]+-rated|rated|\d[\d,]*\+?|hundreds|"
        r"thousands|dozens|of)")
_PLACE_BEFORE = re.compile(
    r"\b(in|across|near|nearby|throughout|within|around|at|from|outside|"
    r"beyond|between|among)\s+(?:" + _MOD + r"\s+){0,4}$")
_USE_BEFORE = re.compile(
    r"\b(used|uses|use|deployed|installed|running|runs|live|adopted|"
    r"implemented|rolled out|in place|in use|available|trusted|operating|"
    r"operates|relied on|chosen|selected)\s+$")
_CONSUMERS = (r"students?|learners?|kids|children|child|parents?|famil(?:y|ies)|"
              r"graduates?|grads?|alumni|applicants?|athletes?|homeowners?|"
              r"homebuyers?|home buyers|residents?|tutoring|tutors?|homework|"
              r"admissions?|sports|fans?|apparel|merchandise|rankings?|"
              r"tuition|prep|essays?|tours?|dorms?|supplies|uniforms?|"
              r"photos?|friends|voters?|taxpayers?|citizens?")
_CONSUMER_AFTER = re.compile(r"^(?:'s)?[\s-]+(?:" + _CONSUMERS + r")\b")
_CONSUMER_OF = re.compile(r"\b(?:" + _CONSUMERS + r")\s+of\s+(?:" + _MOD +
                          r"\s+){0,3}$")
_PAST_BEFORE = re.compile(r"\b(former|formerly|retired|ex|onetime|one-time|"
                          r"veterans? of)[\s-]+(?:" + _MOD + r"\s+){0,2}$")
_NEGATION = re.compile(
    r"\b(not|never|nor|neither|without|except|excluding|cannot|dont|doesnt|"
    r"didnt|isnt|arent|wont|cant)\b|n't\b|\bno (longer |more )?(government|"
    r"public|state|local|city|county|municipal|school|federal|sled|education|"
    r"k-12|police|agency|agencies|customers?|clients?|buyers?|sales|"
    r"contracts?)\b")


def _framed(t: str, m: re.Match) -> bool:
    """Is this match of a buyer term in folded text `t` a place, a consumer,
    a past job or under a negation, and so not a buyer?"""
    before = t[max(0, m.start() - 120):m.start()]
    # the negation must be in the same sentence as the word it negates
    clause = re.split(r"[.!?;:]\s", before)[-1]
    if _NEGATION.search(clause):
        return True
    if _CONSUMER_AFTER.match(t[m.end():m.end() + 40]):
        return True
    if _CONSUMER_OF.search(before) or _PAST_BEFORE.search(before):
        return True
    place = _PLACE_BEFORE.search(before)
    return bool(place and not _USE_BEFORE.search(before[:place.start()]))


def _as_buyer(rx: re.Pattern, t: str) -> re.Match | None:
    """The first match of `rx` in folded text `t` that names a buyer."""
    for m in rx.finditer(t):
        if not _framed(t, m):
            return m
    return None


def _fold(text: str) -> str:
    """What the word lists read: the quote door's own fold (curly quotes
    and every dash to ASCII, NFKC, casefold, one space per run)."""
    return agents._pf_norm(str(text or ""))


def names_public(text: str) -> bool:
    """The close brake: does this text mention a public market at all? The
    broad list OR any stricter one, so it knows every buyer the "yes" check
    knows, and every federal one."""
    t = _fold(text)
    return bool(PUBLIC_WORDS.search(t) or PUBLIC_BUYER.search(t)
                or FEDERAL.search(t))


def names_public_buyer(text: str) -> bool:
    """Does this text use a word of the strict list (either tier)? Read
    without frames, for the close brake: 'homeowners in 12 counties' is True
    here and is not a buyer to the "yes" check (sled_buyer_problem)."""
    return bool(PUBLIC_BUYER.search(_fold(text)))


def sled_buyer_problem(text: str) -> str | None:
    """Why a "yes" quote does not show a US state or local government or
    school buyer, in fixed words; None when it does."""
    t = _fold(text)
    own = _as_buyer(SLED_BUYER, t)
    if not (own or _as_buyer(SHARED_BUYER, t)):
        if PUBLIC_BUYER.search(t):
            return ("the quote names a state, local or school word only as a "
                    "place, a consumer, a past job or under a negation, not "
                    "as a buyer")
        return ("the quote offered for a state, local or school buyer does "
                "not name one")
    # These two say "may be": the word that trips them can be incidental
    # ('Old Navy', 'partners in Europe'), and the reason is posted publicly.
    if ABROAD.search(t) and not (IN_US.search(t)
                                 or IN_US_RAW.search(str(text or ""))):
        return ("the quote names somewhere outside the US and not the US, so "
                "its public buyer may be outside the US")
    if not own and FEDERAL.search(t):
        return ("the quote's public buyer may be a federal one, and federal is "
                "out of scope here")
    return None


def names_sled_buyer(text: str) -> bool:
    """The belongs check: does this quote name a US state or local
    government or school buyer?"""
    return sled_buyer_problem(text) is None


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?;])\s+|\n+", str(text or ""))
            if s.strip()]


def reach(texts) -> str | None:
    """Which public buyers the pages read name, sentence by sentence: "sled"
    when any sentence names a US state or local government or school buyer
    by the "yes" check's own test (sled_buyer_problem), else FEDERAL_ONLY
    when any names a federal one, else ABROAD_ONLY when any names a public
    buyer outside the US, else None.

    THE OWNER'S RULING, 2026-11-25 ("No, SLED only"): a vendor that sells only
    to the federal government, or only outside the US, does not belong here.
    It is held for a person with a plain sentence saying how it reads, never
    closed on that alone: this reads pages, and a closed issue is a ruling."""
    fed = abroad = False
    for text in texts:
        for s in _sentences(text):
            if sled_buyer_problem(s) is None:
                return "sled"
            f = _fold(s)
            away = bool(ABROAD.search(f)) and not (IN_US.search(f)
                                                   or IN_US_RAW.search(s))
            if FEDERAL.search(f) and not away:
                fed = True
            elif away and names_public(s):
                abroad = True
    return FEDERAL_ONLY if fed else ABROAD_ONLY if abroad else None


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


def review(url: str, *, reviews_today: int | None = None,
           gate: str | None = None) -> dict:
    """One submission's answer: {verdict, reason, quote, page, read, unread}.

    `gate` is what add-company.yml decided before this step got the model
    key ("run", "off", "stranger" or "cap"); None is a run by hand.

    NEVER A CRASH (blind review, 2026-11-24: one malformed link on a readable
    home page raised out of here, and the workflow posted the traceback on
    the public issue). Anything _review did not foresee is "unclear", in
    fixed words naming only the kind of error."""
    try:
        return _review(url, reviews_today=reviews_today, gate=gate)
    except Exception as exc:                                    # noqa: BLE001
        return _unclear(f"the review stopped on an error ({type(exc).__name__}), "
                        f"so nothing was decided")


def _review(url: str, *, reviews_today: int | None = None,
            gate: str | None = None) -> dict:
    global _asked
    # THE WORKFLOW'S GATE FIRST (launch, 2026-12-14). add-company.yml hands
    # this step the model key only when its gate said "run"; whatever else it
    # said is held here in its own sentence before anything is read, so the
    # issue says why, and a gate that did not finish (an empty or unknown
    # value) asks nothing either.
    if gate is not None and gate != "run":
        if gate in (OFF, STRANGER, CAP):
            return dict(_unclear(SAYS[gate]), held=gate)
        return _unclear("the workflow's check of who opened the issue did not "
                        "finish, so nothing was read and no model was asked")
    # SWITCHED OFF UNTIL THE KEY IS THERE, AND SAID SO (owner, 2026-11-25:
    # "Hold this step for later but build the infrastructure now"). No key is
    # not an error: nothing is read, nothing is asked, and the issue is
    # labelled for a person with a sentence saying the review is off. The
    # workflow hands the ANTHROPIC_API_KEY repository secret to this step, so
    # the day the owner adds it the review runs, with no code change.
    if not llm.key():
        return dict(_unclear(SAYS[OFF]), held=OFF)
    # NOTHING TO ASK WITH, NOTHING READ: somebody else's server is not spent
    # on a review that cannot happen.
    if reviews_today is not None and reviews_today > MAX_PER_DAY:
        return dict(_unclear(SAYS[CAP]), held=CAP)
    if _asked:
        return _unclear("this run already asked once")
    pages, missed, why = read_site(url)
    if not pages:
        return _unclear(why)
    texts = {p["url"]: p["text"] for p in pages}

    def held(why: str) -> dict:
        """A person decides, the pages read. When they read as federal-only
        or as selling only outside the US, THAT is the reason, in its own
        plain sentence (owner, 2026-11-25, "No, SLED only"), and the issue
        is held open for a person, never closed on that alone."""
        r = _unclear(why, pages, missed)
        scope = reach(texts.values())
        if scope in (FEDERAL_ONLY, ABROAD_ONLY):
            r.update(reason=SAYS[scope], held=scope)
        return r

    task = sled_task()                  # the SLED question, BUYER_TASK's shape
    brief = {"id": "submission", "website": url,
             "pages": agents._brief_pages(pages), "rules": SLED_RULES}
    said = io.StringIO()            # llm prints API detail; none of it is public
    try:
        _asked += 1
        with contextlib.redirect_stderr(said):
            got = llm.ask(task, json.dumps(brief, indent=1),
                          KIND, model=MODEL, max_tokens=MAX_OUT, thinking=False)
    except llm.Refused:
        return held("the run's model budget is spent, so no answer was taken")
    if not isinstance(got, dict):
        return held("the model gave no usable answer")
    err = agents.check_buyer(got, texts)
    if err:
        rule = err.split(".", 1)[0]
        return held(f"the model's answer did not pass the quote check "
                    f"(agents.check_buyer rule {rule})")
    # WHAT LEAVES HERE IS FIXED WORDS AND THE CHECKED QUOTE. Of the model's
    # answer only the quote that carried the verdict and the page it is on
    # are kept: its why, its buyer sentence and the other quote are not.
    if got.get("sells_to_gov") == "yes":
        q, u = str(got.get("buyer_quote") or ""), str(got.get("buyer_url") or "")
        # THE QUOTE ITSELF MUST SHOW IT: a state or local government or a
        # school, named as a buyer, not only a federal buyer or one outside
        # the US.
        problem = sled_buyer_problem(q)
        if problem:
            return held(problem)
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
            return held(f"the site names private buyers, but {len(missed)} "
                        f"of its own pages about who it sells to would not "
                        f"read")
        # NOR DOES A PAGE READ IN PART. grab keeps the first MAX_TEXT
        # characters and reports the page's whole length in `chars`; what is
        # past the cut was never read, by the brake or by anyone, and a
        # public-market footer there closed the issue (blind review,
        # 2026-11-24).
        cut = [p["url"] for p in pages if _cut_short(p)]
        if cut:
            return held("the site names private buyers, but "
                        + ("one of the pages read is" if len(cut) == 1 else
                           f"{len(cut)} of the pages read are")
                        + " longer than the reader keeps, so part of the "
                          "site was never read")
        if names_public(q) or any(names_public(t) for t in texts.values()):
            return held("the site names private buyers, and its pages also "
                        "mention public ones")
        return {"verdict": NOT_SLED, "reason": "", "quote": q.strip(),
                "page": u.strip(), "read": [p["url"] for p in pages],
                "unread": []}
    return held("the company's own pages do not show that it sells to "
                "state or local government or schools")


def _cut_short(page: dict) -> bool:
    """Was this page stored in part? grab's `chars` is the whole page's
    length and `text` the first fetch_profiles.MAX_TEXT of it."""
    chars = page.get("chars")
    return isinstance(chars, int) and chars > len(page.get("text") or "")


def shown(q: str) -> str:
    """A checked quote, safe to post: one line, no fence, no @mention."""
    q = " ".join(str(q or "").split()).replace("`", "'")
    return re.sub(r"@(?=\w)", "@​", q)[:agents.BUYER_MAX]


def report(r: dict) -> str:
    """What the issue and the pull request say. Fixed words plus the quote."""
    read = "\n".join([f"    read {u}" for u in r.get("read") or []]
                     + [f"    could not read {u}" for u in r.get("unread") or []])
    if r["verdict"] == BELONGS:
        # WHAT THE QUOTE SHOWS, AND NO MORE: that the site names such a
        # buyer (sled_buyer_problem held it to that).
        return ("REVIEW: belongs. The company's own site names a state or local "
                "government or school buyer, in its own words:\n"
                f"    \"{shown(r['quote'])}\"\n    ({r['page']})"
                + (f"\n{read}" if read else ""))
    if r["verdict"] == NOT_SLED:
        return ("REVIEW: not added. The company's own site names only private "
                f"buyers: \"{shown(r['quote'])}\" ({r['page']})."
                + (f"\n{read}" if read else ""))
    if r.get("held") == OFF:
        return f"REVIEW: off. A person decides: {SAYS[OFF]}."
    if r.get("held") in (STRANGER, CAP):
        return f"REVIEW: not run. A person decides: {SAYS[r['held']]}."
    if r.get("held") in (FEDERAL_ONLY, ABROAD_ONLY):
        reason = SAYS[r["held"]]
        return (f"REVIEW: held for a person. {reason[0].upper()}{reason[1:]}."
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
