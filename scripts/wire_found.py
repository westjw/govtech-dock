#!/usr/bin/env python3
"""Wire a found board to its company - only when two separate checks agree.

    python3 scripts/wire_found.py plan --results site_boards.json --out worklist.json
    python3 scripts/wire_found.py plan --results ... --doubts doubts.json --by agent:<label> --out worklist-2.json
    python3 scripts/wire_found.py apply worklist.json --by agent:<label>            # look only
    python3 scripts/wire_found.py apply worklist.json --by agent:<label> --write --expect <code>
    python3 scripts/wire_found.py settle --id <company> --board <type>/<ref> --why "<his words>" --by agent:<label>  # a look
    python3 scripts/wire_found.py settle ... --write --expect <code>

WHY THIS EXISTS. On 2026-11-18 the crawl read postings from about a quarter of
the companies on the board. Of the rest, roughly a thousand have a careers
page nothing can enumerate and over nine hundred have no board on file at
all. Many of those sites name the real board behind them - an iframe, a
script, a link - and wiring that board is the cheapest coverage this project
gets: a JSON feed the nightly crawl reads from then on.

It is also the easiest place to publish somebody else's jobs under this
company's name, and that has happened three ways already. Concourse: a board
found by search whose slug matched the name, belonging to a different company
called Concourse. Prepared: its own careers page links greenhouse/axon, 500
postings, every one stamped "Axon". Circuit: its board calls itself "TFR
Transit Inc". A name-shaped guess passed all three.

THE OWNER'S RULING, 2026-11-18. Claude may wire a found board ONLY when two
separate checks agree:

  CHECK 1  the company's own website points to the board. Evidence comes from
           find_site_boards.py, which records a board only when it was seen
           on a page whose final address is on the company's own site.
  CHECK 2  the board itself names that company as the employer
           (verify_boards.board_says, then verify_boards.proven). A slug, a
           tenant id or a host that looks like the name is not the board
           naming anybody. ON WORKDAY, which states its employer per posting
           and not per board, by the owner's ruling of 2026-11-27, check 2 is
           a sample of the board's postings naming the company, judged by a
           rule of its own (verify_boards._workday_proven); a board naming a
           parent or several entities stays held. ON ADP ALONE, by the
           owner's ruling of 2026-11-27 ("Yes, the website counts"): an ADP
           board names nobody to the public, and the website its career
           centre links as its own, where it is the website on file, is
           check 2 - and a board that is clearly a parent's stays held
           (site_proof, verify_boards._adp_site_proven).

A parent's board, a name mismatch and anything doubtful go to his "Boards we
found" queue instead. Each verified batch is written without waiting for him
and he is told after. Giants (about 500+ open roles) are skipped this round.

THREE RULINGS OF 2026-11-29, each one rule a person can delete (see "the
owner's rulings of 2026-11-29" below, and CLAUDE.md). On a listed family
(verify_boards.WEBSITE_COUNTS; never Workday, never ADP) a board that names
NOBODY passes check 2 on the company's own website pointing at it
(website_counts), and a confirmed empty list is a read (empty_list). A board
whose stated name is the company's ONLY IN ANOTHER FORM is wired and the
name recorded in also_known_as (form_proof). And the giants that sell to
state and local government (roles.SLED_GIANTS) are not skipped as giants:
their boards are kept sales-family roles only.

THREE OUTCOMES, AND NONE OF THEM IS SILENCE.
  WIRE  both checks pass, the board was read live a moment ago and has
        postings on it - at least as many as the public board already shows
        for the company - and nothing on file argues with it: no parent, no
        note about its board, no earlier refusal, no other company already
        holding the same board.
  HOLD  the board reads, and something is in doubt. The doubt is written in
        words - both names quoted, or the parent named - and the row goes to
        the owner's queue through board_proposals.file_found. (Where the
        roles are merely advertised - a link to the company's Indeed or
        LinkedIn page, the vendor's own "powered by" link - is a note on the
        row, not a doubt; and a board whose identity probe failed ON THE DAY
        - the network, a 5xx, a 429 - is listed under SKIP and asked again,
        not filed.) A READER'S DOUBT STANDS FROM THE MOMENT IT IS GIVEN:
        `plan --doubts` keeps every one in data/board_doubts.json before it
        asks any board, puts its words on a row already waiting for the
        owner, and every later plan and every apply - of any worklist - holds
        that company, and its board under any company's id, until he rules
        on the company in Boards we found after the doubt was kept, or it is
        settled on his word (`settle`). Where no ruling of his can reach it,
        the door says so and that he must be told.
  SKIP  a giant; a board nobody could show to be smaller than one; a board
        that did not read (kept with its error: a board that will not read is
        not a wrong board); a company whose site named no board, or only one
        this door cannot use; a company a person already answered about.

THE PLAN IS FROZEN, AND APPLY READS NOTHING ELSE. `plan` is the only step that
touches the network. It writes one worklist with the whole evidence for every
row. `apply` reads that file and makes no request. The failure this is built
against is a landing script that reads its inputs again at write time: they
have grown since the dry run, and rows nobody looked at go into the write. So
a write here needs --expect with the code the look printed, and that code
covers the worklist's bytes AND what the look said it would do. If either
moved, nothing is written and the look is run again.

APPLY DOES ASK THE DATA AGAIN, because the data is the one thing that moves
under a frozen file. Both checks were judged against a record: check 1
against its website, check 2 against its name. A person who corrects either
between the plan and the write has changed what the checks were about, so
the row is left alone and the plan is run again - as it is when a parent, a
refusal, a note or another holder of the board was recorded in between.

WHAT APPLY WRITES. The wired boards are ONE journalled batch through
admin.read_companies() / validate() / save_companies(), with the agent's own
label as the author - never the default 'owner'. One entry, because the live
journal is at its 500-entry cap and every extra entry pushes one of the
owner's own out of reach of admin_undo.py. force is passed only for the
journal's 25-record rule and only after the count has been printed; its
34%-of-the-file rule and validate() are never argued with. The held boards
are one journalled append to data/embedded_ats.json. The readers' doubts
are not apply's to write: `plan --doubts` kept them before its first
request (one journalled addition to data/board_doubts.json, and their words
onto the rows already waiting, in entries the journal's runaway rule takes),
so no worklist, earlier or later, and no failure of this plan can wire past
one. `settle` writes the owner's word that settles a company's doubts about
the one board his words were about - only on his word, and a look first.

Postings do not appear when this runs. The nightly crawl reads the new boards
and the site follows it.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import shlex
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import add_company                                     # noqa: E402
import admin                                           # noqa: E402
import ats                                             # noqa: E402
import board_proposals                                 # noqa: E402
import journal                                         # noqa: E402
import page_belt                                       # noqa: E402
import privacy                                         # noqa: E402
import roles                                           # noqa: E402
import verify_boards                                   # noqa: E402

# The owner's line for this round: AWS / Oracle / Salesforce / IBM size.
GIANT = 500
GIANT_WHY = "giant - skipped this round on the owner's ruling of 2026-11-18"
# A READER THAT DOES NOT READ THE WHOLE BOARD CANNOT SHOW A BOARD IS SMALL.
# The Workday reader asks two sales searches and the Oracle reader asks the
# site's sales categories, so 180 rows from either is as likely a company with
# 4,000 openings as one with 200 - and the first draft of this door wired exactly that, on
# the strength of a count that was never the board's. For these the board's
# OWN total is asked first (add_company.board_total, one request, and a giant
# is then never read at all). Where no total can be had the size is unknown,
# and unknown is skipped with the giants: "probably small" is not this door's
# to decide, and a giant in the owner's queue is what his ruling ruled out.
PARTIAL = {"workday": "the Workday reader asks only two sales searches",
           # (the site's own sales categories, each read whole in one answer
           # since 2026-11-29; the size is the unfiltered answer's count of
           # jobs, ats.oracle_total)
           "oracle": "the Oracle reader reads only the site's sales categories",
           # (its two keyword searches, each read whole through the site's
           # own API since 2026-11-28; the size is the unfiltered search
           # page's totalHits, its postings, ats.phenom_total: 2026-11-27)
           "phenom": "the Phenom reader reads only two sales searches",
           # (amazon.jobs carries every Amazon business: three sales searches
           # of ONE business, and its size is the feed's count of that
           # business's roles in the USA, ats.amazonjobs_total: 2026-11-29)
           "amazonjobs": "the amazon.jobs reader reads only three sales searches of one business",
           # (one search of IBM's own careers site, its Sales area in the
           # United States, read whole; the size is the unfiltered ask's own
           # count, ats.ibmcareers_total: 2026-11-29)
           "ibmcareers": "the IBM careers reader reads only the Sales area of the United States"}
# A READER THAT READS THE WHOLE BOARD BUT IS TOLD ITS SIZE FIRST is asked that
# total before the read too, so a giant is skipped as a giant without being
# walked: an Eightfold board's list states its count on its first page, ten
# postings a page after it (blind reviews of 2026-11-27: one counting 900
# cost 91 requests before it was skipped, and one counting 1,200 raised in
# the read and was filed as "unreadable", the words cut before "a giant").
# Unlike PARTIAL, a total that could not be had is no reason to skip: the read
# that follows reads the whole board, and says why when it cannot.
COUNTED_FIRST = {"eightfold"}
SAMPLE = 8                  # titles kept per board: what ownership is judged on
ACTION = "wire-found"
MADE = "wire_found.py plan"
# 2: rows carry what they were judged against. 3: a row's postings are its
# OPENINGS, not its rows; what may be WIRE changed (an aggregator, a vendor's
# site, a failure of the day); the readers' doubts travel with their words
# (`reader_doubts`); and a WIRE row records the waiting rows it was planned
# beside. 4: the readers' doubts were KEPT by the plan before it asked any
# board (apply writes none), and the plan records which Workable account
# numbers it followed (`workable_numbers`). 5: what each Paylocity board's
# own page stated when the plan asked it is recorded once, by the board's
# exact spelling (`page_addresses`), and a WIRE row names the addresses of
# boards on file it was compared by (`leans_on`): apply leans on an address
# only where both say it, and the look prints each (eighth blind review,
# 2026-11-22: `record_addresses` was taken on the worklist's word). 6: what each
# Paylocity posting's page the plan asked named is recorded once, by the
# posting's address (`posting_boards`), and a WIRE row found by way of a posting
# is wired only where it agrees (owner, 2026-11-23). 7: the plan asks each
# posting their site links, up to POSTING_TRIES, after one has named a board,
# and a WIRE row found by way of a posting names every posting of theirs it
# asked (`check_1.postings_asked`), each held to what the plan recorded of its
# page: a version-6 plan stopped at the first posting naming a board, so a
# second account's posting beside it was never asked (blind review of the
# Apply change, 2026-11-24). 8: a posting whose page could not be read, not on
# the day (a 400, a redirect off Paylocity's host), is no closed posting: a
# doubt beside a board, where version 7 wired past it; and the plan records a
# closed posting's page (a 404 or a 410 too) as naming no board, so apply
# holds every other posting a row says was asked to a record of its page, one
# with none (it refused, could not be read, or failed on the day) leaving the
# row alone (blind review of the asking-on change, 2026-11-24). An older
# worklist is judged by rules that are no longer the door's.
VERSION = 8
WAITING = board_proposals.WAITING
# A READER'S DOUBT STANDS FROM THE MOMENT IT IS GIVEN. One record per doubt,
# {"<company id>@<when>": {id, name, board, type, ref, why, by, on, at}} (the
# first shape, {company id: {board, why, by, on, at}}, is still read), written
# only by `plan --doubts` before its first request, through the journal, with
# the agent's own label - an ADDITION every time, never a rewrite. Every later
# plan holds such a company, and every apply of any worklist leaves its WIRE
# row alone, until the owner rules on the company in Boards we found after the
# doubt was kept, or it is settled on his word: `settle` adds a record
# {"<company id>@<when>~settled": {id, board, settles: [keys], why, by, on,
# at}}, settling only the doubts about the board his words were about
# (board_proposals.standing_doubts). No file is no doubts.
DOUBTS = board_proposals.DOUBTS
DOUBT_ACTION = "reader-doubt"
SETTLE_ACTION = "reader-doubt-settled"
# What a held row filed in Boards we found says of a standing doubt it carries:
# the row it is written on is the one his ruling settles it by.
ON_THIS_ROW = "his ruling on this row in Boards we found settles it"

# How a page points at a board, in the words the note on the record uses.
POINTS = {"href": "links to the board", "iframe": "embeds the board",
          "frame": "embeds the board", "script": "loads the board",
          "request": "loads its jobs from the board",
          "redirect": "redirects to the board", "text": "names the board"}
# ...and a posting on the board, where that is what their page points at
# (resolved_by_posting): "links a posting on the board (<address>), and the
# posting's page names that one board"
POSTING_POINTS = {"href": "links a posting on", "iframe": "embeds a posting on",
                  "frame": "embeds a posting on", "script": "loads a posting on",
                  "request": "loads a posting on", "redirect": "redirects to a posting on",
                  "text": "names a posting on"}
# Which evidence is quoted when a board was seen more than once. An embed, a
# request the page itself made or a redirect is the site USING the board; a
# link is the site sending people to it; bare text is the weakest - one
# footer line, a partner logo or a blog post can leave a slug on a page - and
# on its own it is a doubt, not a pointer (see consider).
STRENGTH = {"iframe": 0, "frame": 0, "script": 0, "request": 0, "redirect": 0,
            "href": 1, "text": 2}
# What the finder says about a page it asked for. A redirect only counts as
# theirs when the address was actually followed to where it ends: a page
# robots.txt refused, a block or an error has no known end.
FOLLOWED = ("read", "left-site")
# WHERE A COMPANY ALSO ADVERTISES IS NOT A SECOND BOARD. The finder files a
# link to a company's Indeed or LinkedIn page under `elsewhere`, beside the
# job platforms nothing here reads, and the first real run of this door
# (2026-11-18, 38 companies) held Anaplan's Greenhouse board on one: 128
# postings, loaded by Anaplan's own careers page, the board naming Anaplan,
# and held because that page also links the company's Indeed profile. An
# aggregator carries copies of the roles a company posts on its board. It is
# not somewhere the company keeps one, so it says nothing about which board
# they hire through. It stays on the row as a note and is never a doubt -
# but ONLY AS A LINK OR A MENTION (ADVERTISED_AS). A careers page that embeds
# its LinkedIn job list, or loads it by script, is showing where it hires
# today, beside whatever old board it still links: City Detect's shape,
# which is why a second platform holds a board at all. Y Combinator's Work
# at a Startup and Wellfound are not copies of anything: companies post and
# take applications there, so they are hiring channels, and a doubt.
ADVERTISED_ON = frozenset({"linkedin", "indeed"})
ADVERTISED_AS = frozenset({"href", "text"})
# THE PLATFORM'S OWN SITE, LINKED BY ITS OWN WIDGET. "Powered by JazzHR" under
# an embedded JazzHR board is a link to info.jazzhr.com; the finder files a
# careers-looking link to a host it does not know as other:<its site>, and
# the same run held Freebee's board on that one link. ONLY the site of the
# very platform the board is on, and ONLY AS A LINK (VENDOR_AS): the finder
# also files a frame from a vendor host that names no board as other:<that
# site> - a Workable posting embedded by short code (any account's), a
# Greenhouse form by token - and that is a second reference on the platform
# whose board is unknown. other:<anything else> is a careers link that
# leaves for a host nothing here knows - which is exactly what a parent's
# careers site looks like - and it still holds the board. Not listed, for
# the same reason: a domain where every tenant gets a careers site of its
# own on a host of its own (<tenant>.jibeapply.com, .applytojob.com,
# .bamboohr.com, .breezy.hr, .recruitee.com, .icims.com, .workable.com) - a
# link there can be ANOTHER tenant's careers site, a parent's for one. Kept:
# a vendor whose boards sit under a path on its board host. And only the
# platforms whose boards can be proven here: adp.com, oracle.com and
# workday.com are also the careers sites of three very large employers, and
# no board on those three is wired without a person anyway.
VENDOR_SITES = {
    "ashby": {"ashbyhq.com"}, "gem": {"gem.com"},
    "greenhouse": {"greenhouse.io", "greenhouse.com"}, "gusto": {"gusto.com"},
    "hirebridge": {"hirebridge.com"},
    "jazzhr": {"jazzhr.com"}, "lever": {"lever.co"}, "paylocity": {"paylocity.com"},
    "rippling": {"rippling.com"}, "smartrecruiters": {"smartrecruiters.com"}}
VENDOR_AS = frozenset({"href"})
# THE BOARD'S OWN PLATFORM IN A FORM THAT NAMES NO BOARD, linked or named in
# text: the "Powered by ApplicantPro" link, a Teamtailor footer. The finder
# files every address on these platforms that names a board AS a board, so
# what is left under these names names none, and as a link it is the vendor
# doing its job (blind review, 2026-11-21: it held boards that passed both
# checks, on a doubt that said "a platform the crawl cannot read"). Embedded,
# scripted or requested, it is still a doubt: a widget of another account's
# names no board either.
OWN_FORMS = {"applicantpro": {"applicantpro-other"}, "teamtailor": {"teamtailor-other"},
             "pinpoint": {"pinpoint-other"}, "zohorecruit": {"zohorecruit-other"},
             "comeet": {"comeet-other"}, "jobvite": {"jobvite-other"},
             # (every address naming a tenant on hire.trakstar.com or its old
             # name's recruiterbox.com is a board, so trakstar-other - Trakstar's
             # own site, a help page, a host with no tenant - names none: 2026-12-02)
             "trakstar": {"trakstar-other"},
             # (a Jobvite account's feed is Jobvite's board too: 2026-11-23.
             # An address naming an account, in any path, the finder files as
             # jobvite-tenant, never jobvite-other, so no link to another
             # account is this note: review 12's verifier, 2026-11-23)
             "jobvitefeed": {"jobvite-other"},
             # (every address naming a company number on app.trinethire.com is
             # a board, so trinethire-other names none: 2026-11-24)
             "trinethire": {"trinethire-other"},
             # (every jobscore.com address naming a slug in a board's form is a
             # board, and one naming an account or a job in any other shape is
             # jobscore-tenant - a doubt, never this note - so jobscore-other,
             # the 'Powered by' link or an asset host, names none: 2026-11-24)
             "jobscore": {"jobscore-other"},
             # (an address on apply.clearcompany.com naming a slug is a board,
             # so clearcompany-other names none: its scripts, its pictures, a
             # tenant host robots.txt closes; 2026-11-24)
             "clearcompany": {"clearcompany-other"},
             # (a Phenom site is named by its page's phApp object or a link to
             # its search or postings, so phenom-other - a phenompeople.com
             # address, its scripts and pictures - names none: 2026-11-27)
             "phenom": {"phenom-other"},
             # (every app.eightfold.ai/careers address asking ?domain= is a
             # board, and a career site on an employer's own host is read off
             # the page itself, so eightfold-other - Eightfold's own site, a
             # privacy page, its assets on static.vscdn.net - names none;
             # 2026-11-27)
             "eightfold": {"eightfold-other"}}
SKIP_WORDS = (("giant", "giants"), ("unreadable", "unreadable"),
              ("size-unknown", "size unknown"),
              ("no-candidate", "no board seen on their site"),
              ("unusable", "named only a board this door cannot use"),
              ("refused", "refused earlier"),
              ("not-waiting", "already on a board"),
              ("out-of-scope", "ruled out of scope"),
              ("gone", "no longer on file"),
              ("no-board", "linked only postings whose pages give no board"))

# A Workable posting's short address, and the address it opens at. The second
# carries the board's slug, which the first does not.
_WORKABLE_SHORT = re.compile(r"https://apply\.workable\.com/j/([A-Za-z0-9]{6,24})")
_WORKABLE_PAGE = re.compile(
    r"https://apply\.workable\.com/([a-z0-9][a-z0-9-]{1,59})/j/([A-Za-z0-9]{6,24})", re.I)


# ---------------------------------------------------------------- small words

board_key = board_proposals.board_key       # one LOOSE key per board (the shared reader)
_also_keys = board_proposals.also_keys      # and the others it is known by (a Paylocity tenant)


def spelling(kind, ref) -> str:
    """The board exactly as it was spelled - what a read is filed under.

    Two spellings that share a `board_key` are read separately and never
    stand in for each other: 'caseco' answering empty says nothing about
    'CaseCo'.
    """
    if isinstance(ref, str):
        ref = ref.strip().rstrip("/")
    return f"{kind}:{json.dumps(ref, sort_keys=True)}"


show = board_proposals.show


def ref_problem(kind, ref) -> str | None:
    """Why this (type, ref) cannot be handed to a fetcher, or None."""
    if kind not in ats.FETCHERS or kind == "html":
        return f"{kind!r} is not a board the crawl reads"
    if kind == "workday":
        if not (isinstance(ref, list) and len(ref) == 3
                and all(isinstance(x, str) and x.strip() for x in ref)):
            return "a Workday board is the list [tenant, pod, site]"
        # THE POD IS THE PART THAT GETS OUT OF ORDER. find_embedded_ats.py
        # wrote [tenant, site, pod] for months, and that asks
        # tenant.<site>.myworkdayjobs.com - nobody's host. Every one of the 72
        # Workday refs on file on 2026-11-18 has "wd" and digits second; the
        # other order fetch_workday takes is pod first, any tenant after it,
        # for myworkdaysite.com (ats.workday_board, since 2026-11-22: before,
        # that tenant had to begin "wd" too, and no real one did).
        if not (ats.WD_POD.fullmatch(ref[1]) or ats.WD_POD.fullmatch(ref[0])):
            return ("a Workday board is the list [tenant, pod, site], and the pod "
                    "reads 'wd' and digits")
        return None
    if not isinstance(ref, str) or not ref.strip():
        return "the board has no ref"
    if kind == "adp":
        # AN ADP BOARD IS WRITTEN AS THE FINDER WRITES IT (ats.adp_canonical;
        # identity review, 2026-11-28): '<cid> | <ccId>', hand-edited into a
        # worklist, was read by the reader as the same career centre and keyed
        # by the door as another board, so it walked past the holder check,
        # the owner's holds and the waiting rows, and was written so
        try:
            canon = ats.adp_canonical(*ats.adp_ref(ref))
        except ats.AtsError as exc:
            return str(exc)
        if canon != ref:
            return (f"an ADP board is written as its career centre's own link names it, "
                    f"{canon!r}, not {ref[:120]!r}")
    if kind == "oracle":
        # AN ORACLE BOARD IS WRITTEN AS ITS HOST AND ITS SITE NUMBER,
        # '<host>|<site number>' (ats.oracle_ref; 2026-11-29). The one-string
        # form is a bare host, read as the site CX_1 the first reader assumed:
        # the door never writes a guess. And a spelling with spaces or capitals
        # reads as the same board and keys as another (board_key lower-cases
        # and does not strip a part), so it would walk past the holder check
        why = ats.oracle_written(ref)
        if why:
            return why
    if kind in ("amazonjobs", "ibmcareers"):
        # THESE TWO TYPES HAVE ONE FORM, THEIR READER'S OWN (2026-11-29): amazon.jobs a business as
        # ats.AMAZONJOBS_BUSINESSES spells it, 'aws' ('AWS', ' aws', 'aws\n', 'Amazon Web Services' and
        # 'aws|x' are refused), IBM's careers search the one page address exactly. The reader refuses
        # every other string before it asks anything; without this the door met such a ref only as a
        # failed size question ('size unknown ... skipped with the giants') or an unreadable board,
        # never as an unusable one, and apply's own ref check passed it (review of 2026-11-29)
        try:
            (ats.amazonjobs_ref if kind == "amazonjobs" else ats.ibmcareers_ref)(ref)
        except ats.AtsError as exc:
            return str(exc)
    if board_proposals.paylocity_posting(kind, ref):
        # one job's address written as a board (an older finder's file, or one
        # made by hand): its reader would read the posting's page as a board
        # and find nothing on it. The finder writes a posting as a posting,
        # whose page this door asks which board it names
        return ("a Paylocity posting's address is one job, not a board: it is asked for its "
                "board only as a posting (paylocity-posting)")
    return None


def site_proof(kind, c: dict, said: dict, verdict: dict) -> str | None:
    """THE OWNER'S RULING FOR ADP, HELD TO ITS OWN CONTRACT (2026-11-27). His
    words: "Yes, the website counts (Recommended)", to "May a matching
    website count as the second check for ADP boards only?", whose option
    read "For ADP only: their own site links the board, and the board links
    their website on file. A board that is clearly a parent's (Comtech's
    corporate board for Solacom) stays held."

    The site check 2 turned on - or None, and check 2 then stands on a name
    as it always has. Only where ALL of these hold: the board is adp
    (verify_boards.STATES_ITS_WEBSITE); proven() passed it on a website
    (`site` in its answer); the board stated that website itself
    (`site_stated`, which only the adp probe sets) and stated no name; and
    that site is the one on file for the record, compared here again. A
    judge that passes an adp board on anything less is not believed, as a
    pass on a name the board never stated is not (BOTH LOCKS, in plan)."""
    if kind not in verify_boards.STATES_ITS_WEBSITE or not isinstance(verdict, dict) \
            or verdict.get("ok") is not True or not isinstance(said, dict) \
            or said.get("site_stated") is not True or said.get("names") or said.get("stated"):
        return None
    theirs = verify_boards._adp_website(said.get("site"))
    ours = verify_boards._site((c or {}).get("website"))
    return theirs if theirs and theirs == ours and verdict.get("site") == theirs else None


def by_website(row: dict) -> bool:
    """Does this row's check 2 stand on the website the board stated (an adp
    board, by the owner's ruling of 2026-11-27) rather than on a name?"""
    c2 = row.get("check_2") if isinstance(row.get("check_2"), dict) else {}
    return row.get("type") in verify_boards.STATES_ITS_WEBSITE and c2.get("by") == "website"


# ------------------------------------------- the owner's rulings of 2026-11-29
#
# THREE RULINGS, EACH SWITCHED OFF BY DELETING ITS RULE, and none of them
# loosens a hold the door already had: every doubt gathered in consider()
# still holds a row these pass.
#
#   A  "the website counts", extended (verify_boards.WEBSITE_COUNTS): a board
#      on a listed family that NAMES NOBODY is passed on the company's own
#      website pointing at it - website_counts(), every condition below.
#      And its reading condition, "at least one posting, or a confirmed empty
#      list from a reader that answered" (EMPTY_LIST_COUNTS, empty_list()).
#   B  name-form boards (verify_boards.NAME_FORMS): a board whose stated name
#      differs from the company's only in form is wired and the board's name
#      recorded in also_known_as - form_proof().
#   C  the giants that sell to state and local government (roles.SLED_GIANTS):
#      not skipped as giants, kept sales-family roles only - giant_lifted().
#
# WHY EACH CONDITION OF A. The board names nobody, so the website is the only
# identity it has, and each condition is one way a website points at somebody
# else's board: a sighting that is a sentence or sits on another site (an old
# slug, a directory, a news page, a partner's page); a board that gives ANOTHER
# website than the one on file (a parent's); a "website on file" that is a
# directory's or a social network's address and no domain of theirs; a domain
# two records on file share (a parent's or an umbrella's site, whose careers
# link is the group's board: Springbrook and Xpress Bill Pay); a website on
# file that is not the record's OWN site by the ADP rule's own test
# (verify_boards._site_not_theirs: a page on a site, a name that sets a brand
# or a unit beside another, a site whose name does not name the record, a
# country's arm, a unit named after its parent - Comtech and Solacom, which
# the owner held on 2026-11-27, whose parent need not be on file for the
# site to be the parent's); a board that lists nothing (an account id nobody
# holds answers the same way). The board being shared with another record,
# found for two companies, held by the owner, or argued with by discovery or
# a reader are the door's own doubts and hold the row as they always did.
WEBSITE_RULING = verify_boards.WEBSITE_RULING
# hosts that are never a company's own registered domain: a record whose
# website on file sits on one has no site of its own to point at a board
NOT_A_COMPANY_SITE = frozenset({
    "linkedin.com", "facebook.com", "twitter.com", "x.com", "instagram.com", "youtube.com",
    "indeed.com", "glassdoor.com", "wellfound.com", "ycombinator.com", "crunchbase.com",
    "zoominfo.com", "bloomberg.com", "g2.com", "capterra.com", "github.com", "medium.com",
    "wikipedia.org", "prnewswire.com", "businesswire.com", "globenewswire.com",
    "google.com", "apple.com", "wordpress.com", "wixsite.com", "squarespace.com",
    "notion.site", "linktr.ee"})
# AN EMPTY LIST COUNTS AS A READ ONLY WHERE IT IS CONFIRMED (the ruling's own
# condition). Since 2026-11-18 a board that read nothing was always held:
# "an account left behind answers empty and still states the right name".
# Confirmed here means all of: a listed family; the reader answered; the
# board STATED the company's name over the whole of itself (so the account
# exists and is theirs - a board that names nobody and lists nothing is no
# account at all); and the public board shows nothing for the company now,
# so wiring takes no role off it. False switches it off, and every empty
# board is held again.
EMPTY_LIST_COUNTS = True


def same_domain(cid: str, c: dict, by_id: dict) -> list:
    """The other records on file whose website is on this company's
    registered domain: [{id, name}]. A site two records share is not one
    record's own."""
    mine = verify_boards.registered_domain((c or {}).get("website"))
    if not mine:
        return []
    return [{"id": i, "name": o.get("name") or i} for i, o in sorted((by_id or {}).items())
            if i != cid and isinstance(o, dict)
            and verify_boards.registered_domain(o.get("website")) == mine]


def website_counts(kind, cid: str, c: dict, check_1: dict, said: dict, openings,
                   by_id: dict) -> dict | None:
    """THE OWNER'S RULING OF 2026-11-29, "THE WEBSITE COUNTS" EXTENDED: may the
    company's own website stand as check 2 for this board?

    None where the ruling does not reach the board at all - a family that is
    not listed (verify_boards.WEBSITE_COUNTS: never Workday, never ADP), or a
    board that gave any name (a name is judged as a name, always). Else
    {"ok", "failed": the one condition that failed or None, "why": words for
    the look, the note and the owner's queue, "evidence": what was checked}.

    ok only when ALL of these hold, asked in this order so a HOLD says ONE
    reason: the board was asked whose it is and answered (`probe`); the
    board gives no other website than the one on file (`stated-site`); the
    sighting is a link, embed, script, request or redirect on a page of their
    own site (`sighting`); the website on file is a registered domain of
    their own - not a directory's, a network's or a news site's - and the
    page is on it (`domain`); no other record on file is on that domain
    (`shared-site`); the website on file is this record's own site by the
    ADP rule's test, not a page on a site, a brand's or a unit's or a
    country's arm's on its maker's or its group's (`own-site`); and the live
    read has an opening on it (`reads`)."""
    said = said if isinstance(said, dict) else {}
    if kind not in verify_boards.WEBSITE_COUNTS or said.get("names") or said.get("name") \
            or said.get("stated") is True:
        return None
    c1 = check_1 if isinstance(check_1, dict) else {}
    site = verify_boards.registered_domain((c or {}).get("website"))
    page = verify_boards.registered_domain(c1.get("page"))
    others = same_domain(cid, c, by_id)
    evidence = {"site": site or None, "page": c1.get("page"), "element": c1.get("element"),
                "saw": c1.get("saw"), "times": c1.get("times"),
                "records_compared": max(0, len(by_id or {}) - 1),
                "same_domain": [o["id"] for o in others]}

    def no(code: str, why: str) -> dict:
        return {"ok": False, "failed": code, "evidence": evidence,
                "why": (f"their own website does not count as the second check here "
                        f"(owner's ruling of {WEBSITE_RULING}: every condition must hold): {why}")}

    if said.get("failed"):
        return no("probe", f"asking the board whose it is did not answer "
                           f"({str(said.get('how') or said.get('failed'))[:160]}), and a board "
                           f"nobody could ask is not shown to name nobody")
    where, theirs, ours_site = verify_boards._website(c, said)
    if where == "other":
        # (the one statement a board that names nobody can still make: whose website it is)
        return no("stated-site", f"the board gives its website as {theirs}, where the one on file "
                                 f"is {ours_site}: a board that states another website is that "
                                 f"website's own - a parent's - and their own site linking it "
                                 f"does not make it theirs")
    if c1.get("on_their_site") is not True or not c1.get("page") \
            or STRENGTH.get(c1.get("element"), 2) >= 2:
        return no("sighting", "the sighting is not a link, embed, script, request or redirect "
                              "on a page of their own site")
    if not site or site in NOT_A_COMPANY_SITE or page != site:
        return no("domain", f"the sighting ({short(c1.get('page'))}) is not on a registered "
                            f"domain of their own (the website on file is "
                            f"{short((c or {}).get('website')) or 'none'}"
                            + (", a directory's, a network's or a news site's address"
                               if site in NOT_A_COMPANY_SITE else "") + ")")
    if others:
        return no("shared-site", f"{site} is also the website of "
                                 + " and ".join(o["name"] for o in others[:4])
                                 + (f" and {len(others) - 4} more" if len(others) > 4 else "")
                                 + " on file: a site two records share is what a parent's or an "
                                   "umbrella's looks like, and its careers link is the group's "
                                   "board")
    # THE WEBSITE ON FILE MUST BE THIS RECORD'S OWN SITE, by the test the ADP rule
    # holds its own website to (one test, verify_boards._site_not_theirs): a record
    # whose website is a page on a site, a brand or a unit, a country's arm or a
    # unit named after its parent has a site that is its maker's or its group's,
    # whether or not the parent is on file
    why = verify_boards._site_not_theirs(
        c, f"the board names no employer and is linked from "
           f"{verify_boards._site((c or {}).get('website'))}")
    if why:
        return no("own-site", why)
    if not isinstance(openings, int) or isinstance(openings, bool) or openings < 1:
        return no("reads", "the board lists no opening, and a board that names nobody and "
                           "lists nothing shows no account at all (an account id nobody holds "
                           "answers the same way)")
    seen = (f"{c1.get('page')} {POINTS.get(c1.get('element'), 'points at the board')}"
            + (f" (seen {many(c1['times'], 'time')})"
               if isinstance(c1.get("times"), int) and c1["times"] > 1 else ""))
    return {"ok": True, "failed": None, "evidence": evidence,
            "why": (f"their own site points at the board ({seen}), on their own domain "
                    f"{site}, which no other of the {evidence['records_compared']} records on "
                    f"file is on; the board names no employer, and "
                    f"{many(openings, 'opening')} read")}


def by_own_website(row: dict) -> bool:
    """Does this row's check 2 stand on the company's own website (the
    owner's ruling of 2026-11-29), the board naming nobody?"""
    c2 = row.get("check_2") if isinstance(row.get("check_2"), dict) else {}
    return (row.get("type") in verify_boards.WEBSITE_COUNTS and c2.get("by") == "own-website"
            and not c2.get("names") and c2.get("stated") is False
            and isinstance(c2.get("website"), dict))


def by_name_form(row: dict) -> bool:
    """Does this row's check 2 stand on a name that is the company's in
    another form (the owner's ruling of 2026-11-29)?"""
    c2 = row.get("check_2") if isinstance(row.get("check_2"), dict) else {}
    return (bool(verify_boards.NAME_FORMS) and c2.get("by") == "name-form"
            and isinstance(c2.get("forms"), dict) and bool(c2.get("forms"))
            and isinstance(c2.get("alias"), list) and bool(c2.get("alias")))


def names_on_file(names: list, cid: str, by_id: dict) -> list:
    """The OTHER records on file that go by one of these names (their name or
    an also_known_as, by the strict test): [(the name, the record's name)]. A
    board calling itself by another record's name is that record's board."""
    keys = {verify_boards.strict(n)[0]: n for n in names if verify_boards.strict(n)[0]}
    hits = []
    for i, o in sorted((by_id or {}).items()):
        if i == cid or not isinstance(o, dict):
            continue
        for k in [o.get("name")] + _akas(o):
            if verify_boards.strict(k)[0] in keys:
                hits.append((keys[verify_boards.strict(k)[0]], o.get("name") or i))
                break
    return hits


def form_proof(kind, cid: str, c: dict, said: dict, by_id: dict) -> dict | None:
    """THE OWNER'S NAME-FORM RULING (2026-11-29), HELD TO THE DOOR'S OWN
    CONDITIONS: may check 2 stand on a name that is the company's in another
    form? None where the ruling does not reach the board: switched off, a
    Workday or an adp board (each has a rule of its own), or a board that did
    not state its names over the whole of itself. Else verify_boards.
    name_form()'s answer, refused too where the board gives another website
    than the one on file (two companies are called Concourse: the name cannot
    tell them apart and the website can), or where a name it states is
    another record's on file (a sibling's or a parent's board)."""
    said = said if isinstance(said, dict) else {}
    if not verify_boards.NAME_FORMS or kind == "workday" \
            or kind in verify_boards.STATES_ITS_WEBSITE \
            or said.get("stated") is not True or not said.get("names"):
        return None
    names = [str(n).strip() for n in said["names"] if str(n).strip()]
    got = verify_boards.name_form(c, names)
    if not got["ok"]:
        ours = str((c or {}).get("name") or "")
        maybe = [n for n in names if verify_boards.made_of(ours, n)]
        return dict(got, alias_hint=(
            f'"{ours}" could be made of the words of "{maybe[0]}", which would make it '
            f"{verify_boards.ALIAS_WHY} (name-form ruling of {verify_boards.NAME_FORM_RULING})"
            if maybe else None))
    where, theirs, ours_site = verify_boards._website(c, said)
    if where == "other":
        return dict(got, ok=False, why=(f"{got['why']} - but the board gives its website as "
                                        f"{theirs}, where the one on file is {ours_site}, so the "
                                        f"name's form does not settle whose it is"))
    # (a careers page's name WITHOUT its own words is compared too: "Acme
    # Engineering Careers" is that record's board where "Acme Engineering" is
    # on file as another record)
    taken = names_on_file(got["alias"] + [verify_boards.careers_head(n) for n in got["alias"]],
                          cid, by_id)
    if taken:
        return dict(got, ok=False, why=(f'{got["why"]} - but "{taken[0][0]}" is on file as '
                                        f'another record\'s name ({taken[0][1]}), so the board '
                                        f"may be that record's"))
    return got


def empty_list(kind, check_2: dict, shown, read=0) -> dict | None:
    """The evidence for a CONFIRMED EMPTY LIST (EMPTY_LIST_COUNTS, the reading
    condition of the ruling of 2026-11-29) - or None, and a board that read
    nothing is held as it always was. Asked only after the reader answered.

    `read`: the postings the reader returned BEFORE a listed giant's cut
    (roles.giant_keeps) took its rows. A board that lists 600 roles and has
    no seller's among them is not an empty list - the reader did not answer
    "nothing" - and is held, not recorded as "an empty list, confirmed"."""
    c2 = check_2 if isinstance(check_2, dict) else {}
    if EMPTY_LIST_COUNTS is not True or kind not in verify_boards.WEBSITE_COUNTS \
            or c2.get("ok") is not True or c2.get("stated") is not True \
            or not c2.get("names") or shown or read:
        return None
    return {"ruling": WEBSITE_RULING, "confirmed": "the reader answered an empty list, and the "
            "board itself states the company's name, so the account exists and is theirs",
            "shown_before": 0}


def giant_lifted(cid: str) -> bool:
    """Is the giants skip lifted for this company (roles.SLED_GIANTS, the
    owner's ruling of 2026-11-29)? Its board is then kept sales-family roles
    only, here as in the crawl (roles.giant_drops)."""
    return roles.sled_giant(cid)


def check_2_way(row: dict) -> str:
    """How a WIRE row's check 2 stood, in the journal's words: which of the
    owner's rulings let the board through."""
    c2 = row.get("check_2") if isinstance(row.get("check_2"), dict) else {}
    if by_name_form(row):
        return (f"a name that is the company's in another form, recorded in also_known_as "
                f"(owner's name-form ruling of {verify_boards.NAME_FORM_RULING})")
    if by_own_website(row):
        return (f"the company's own website pointing at it, the board naming nobody "
                f"(owner's ruling of {WEBSITE_RULING}: the website counts)")
    if by_website(row):
        return (f"the website the board links, which is the one on file (ADP states no "
                f"employer name; owner's ruling of {verify_boards.ADP_RULING})")
    if isinstance(c2.get("sample"), dict):
        return ("a sample of its postings, every one of which names the company "
                "(owner's ruling of 2026-11-27)")
    return ("the name the board itself states for its employer, which is the company's "
            "(owner's ruling of 2026-11-18)")


def wire_why(rows: list, short_sha: str, planned: str) -> str:
    """The journal's words for why a batch of boards was wired, built FROM THE
    ROWS: which of the owner's rulings let each through. It said, for every
    batch, that "the board itself names the company as the employer" and cited
    the ruling of 2026-11-18 alone - false for a board wired on the website
    with no name, on a name in another form or on a confirmed empty list, the
    very rows the rulings of 2026-11-29 made possible (blind review)."""
    ways: dict = {}
    for row in rows:
        way = check_2_way(row)
        ways[way] = ways.get(way, 0) + 1
    extras = []
    n_empty = sum(1 for r in rows if isinstance(r.get("empty_list"), dict))
    n_giant = sum(1 for r in rows if isinstance(r.get("giant"), dict))
    if n_empty:
        extras.append(f"{many(n_empty, 'board')} read as a confirmed empty list (owner's ruling "
                      f"of {WEBSITE_RULING}: at least one posting, or a confirmed empty list)")
    if n_giant:
        extras.append(f"{many(n_giant, 'giant')} kept to sellers' titles (owner's ruling of "
                      f"{roles.SLED_GIANTS_RULING})")
    stood = "; ".join(f"{many(n, 'board')} on {way}" for way, n in ways.items())
    return (f"{many(len(rows), 'board')} wired on two checks each: the company's own website "
            f"points to the board, and check 2 stood as follows: {stood}"
            + "".join(f"; {x}" for x in extras)
            + f"; each read live first (worklist {short_sha}, planned {planned}). Owner's "
              f"ruling of 2026-11-18: verified batches are written and he is told after")


def check_2_words(row: dict, the: str = "the ") -> str:
    """Check 2 in the words the look ('board names ...') and the record's
    note ('the board names ...') say it: the name the board states, or - on
    an adp board passed on its website - the site it links; a name in
    another form, or the company's own website where the board names nobody
    (the owner's rulings of 2026-11-29)."""
    c2 = row["check_2"]
    if by_website(row):
        return (f"{the}board links {verify_boards._adp_website(c2.get('site')) or '-'}, the website "
                f"on file (ADP states no employer name)")
    if by_own_website(row):
        return (f"{the}board names no employer, and their own domain "
                f"{c2['website'].get('site') or '-'} points at it (the website counts: owner, "
                f"{WEBSITE_RULING})")
    if by_name_form(row):
        shapes = ", ".join(dict.fromkeys(str(v[0]) for v in c2["forms"].values()
                                         if isinstance(v, list) and v))
        return (f"{the}board names \"{c2['name']}\", the company's name in another form "
                f"({shapes}; recorded as another of its names: owner, "
                f"{verify_boards.NAME_FORM_RULING})")
    return f"{the}board names \"{c2['name']}\""


def short(url: str) -> str:
    """acme.com/careers, for the one-line note on the record."""
    u = str(url or "").strip()
    for lead in ("https://", "http://"):
        if u.lower().startswith(lead):
            u = u[len(lead):]
    return u.removeprefix("www.").rstrip("/")


def many(n: int, word: str = "posting") -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def sampled_words(check_2: dict, kind) -> str:
    """' on 3 of the 3 Workday postings asked (the first 3 of the 12 its
    "sales" search lists)' - what a Workday board's check 2 read, for the
    look, a HOLD's lead and the record's note - or "" for any other row.

    ONLY COUNTS AND THE PROBE'S OWN TERM, ON A WORKDAY ROW ALONE (review of
    2026-11-28). The row's own `term`, printed as written, put "asks for it
    as Workable account N" into a wired record's note from an edited
    worklist, on any type with a sample, past note_apart - and every later
    door reads those words back as a pair on file."""
    s = check_2.get("sample") if isinstance(check_2, dict) else None
    counts = [s.get(k) for k in ("named", "asked", "listed", "of")] if isinstance(s, dict) else []
    if kind != "workday" or not counts or not all(type(n) is int for n in counts):
        return ""
    named, asked, listed, of = counts
    return (f' on {named} of the {asked} Workday posting(s) asked (the first {listed} of the '
            f'{of} its "{ats.WD_NAME_TERM}" search lists)')


def pointer(seen: dict, full: bool = True) -> str:
    """'https://acme.com/careers embeds the board (seen 3 times)'.

    A board found by way of a Paylocity posting (resolved_by_posting) is check
    1 in the owner's words of 2026-11-23: 'https://acme.com/careers links a
    posting on the board (<the posting's address>), and the posting's page
    names that one board' - or names how many it names, where it names more."""
    page = seen.get("page") or "their site"
    how = POINTS.get(seen.get("element"), "names the board")
    times = seen.get("times") or 1
    tail = f" (seen {times} times)" if times > 1 else ""
    posting = seen.get("posting")
    if posting:
        boards = seen.get("posting_boards") or []
        how = (f"{POSTING_POINTS.get(seen.get('element'), 'names a posting on')} the board "
               f"({posting if full else short(posting)}"
               f"{f', seen {times} times' if times > 1 else ''}), and the posting's page names "
               + ("that one board" if len(boards) <= 1 else many(len(boards), "board")))
        return f"{page if full else short(page)} {how}"
    return f"{page if full else short(page)} {how}{tail}"


_when = board_proposals.when


def _count(n) -> int | None:
    """`n` when it is a real count, else None. True is not one posting."""
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else None


def _akas(c: dict) -> list:
    """The other names on file for a company, in one order."""
    return sorted(str(a) for a in (c.get("also_known_as") or []) if str(a).strip())


def _encodable(obj):
    """`obj` with every string made writable: half a character is dropped.

    A feed that cuts a title in the middle of an emoji hands back half of
    one, and no file can hold that. It stopped a whole plan at its last line,
    after every board had been read, and left an empty worklist behind.
    """
    if isinstance(obj, str):
        return obj.encode("utf-8", "replace").decode("utf-8")
    if isinstance(obj, list):
        return [_encodable(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _encodable(v) for k, v in obj.items()}
    return obj


# ------------------------------------------------------- the finder's results

def load_results(paths: list) -> tuple[dict, list]:
    """(what the finder saw per company, which files said so).

    Several files are one run read two ways - a plain fetch and a rendered
    one - so a company's references are pooled. If the two disagree about
    which board the site points to, that is two boards on one site, and the
    company is held like any other with two.
    """
    merged: dict = {}
    files = []
    for p in paths:
        raw = pathlib.Path(p).read_bytes()
        doc = json.loads(raw)
        if not isinstance(doc, dict) or not isinstance(doc.get("companies"), dict):
            raise ValueError(f"{p} is not a finder results file: no 'companies' map")
        mode = doc.get("mode")
        files.append({"file": pathlib.Path(p).name,
                      "sha256": hashlib.sha256(raw).hexdigest(),
                      "generated": doc.get("generated"), "mode": mode,
                      "companies": len(doc["companies"])})
        for cid, entry in doc["companies"].items():
            if not isinstance(entry, dict):
                continue
            m = merged.setdefault(cid, {"name": entry.get("name"),
                                        "candidates": [], "pages": [],
                                        "off_site": [], "elsewhere": [],
                                        "errors": [], "read_as": []})
            for cand in entry.get("candidates") or []:
                if isinstance(cand, dict):
                    m["candidates"].append({**cand, "mode": mode})
            for field in ("pages", "off_site", "elsewhere"):
                m[field] += [x for x in entry.get(field) or [] if isinstance(x, dict)]
            if entry.get("error"):
                m["errors"].append(str(entry["error"]))
            # the website the FINDER read them at. It decides nothing - the
            # one on file now does - and it is quoted when the two differ
            site = str(entry.get("website") or "").strip()
            if site and site not in m["read_as"]:
                m["read_as"].append(site)
    return merged, files


# The types whose board_key IS the board, however its ref is spelled: a
# TriNet Hire company number selects its list whatever slug follows it (a
# stale slug, a made-up one and the bare number served one list, measured
# 2026-11-23 and 11-24), so a site that writes 41234-old-name in a frame and
# 41234-acme in a link names one board, and "where case matters those are
# different boards" is false of it (blind review 13, 2026-11-24).
ANY_SPELLING_ONE_BOARD = frozenset({"trinethire"})


def boards_named(entry: dict) -> tuple[list, list]:
    """(the distinct boards a company's own site named, references unusable).

    One record per board, with every place it was seen. Most-mentioned first:
    when a site names two boards the company is held either way, and the one
    it leans on hardest is the one offered to the person who rules.

    A board is one `board_key`, and that is loose on purpose. So each place
    it was seen keeps the ref AS IT WAS SPELLED THERE, and when a site spells
    one board two ways the record says so (`spellings`): the first draft kept
    whichever spelling came first, read 'caseco', found it empty, and never
    asked for the 'CaseCo' the page actually embeds.
    """
    boards: dict = {}
    unusable = []
    for cand in entry.get("candidates") or []:
        kind, ref = cand.get("type"), cand.get("ref")
        if kind == POSTING:
            # A POSTING IS NOT A BOARD: the board its page names is added as a
            # candidate of its own (resolved_by_posting), and what each posting
            # said is the company's (postings_of, consider)
            continue
        problem = ref_problem(kind, ref)
        if problem:
            unusable.append(f"{show(kind, ref)}: {problem}")
            continue
        if isinstance(ref, str):
            ref = ref.strip()
        key = board_key(kind, ref)
        b = boards.setdefault(key, {"type": kind, "key": key, "seen": []})
        times = cand.get("times")
        hop = cand.get("hop")
        b["seen"].append({
            "ref": ref,
            "page": str(cand.get("page") or "").strip(),
            "element": str(cand.get("element") or "").strip(),
            "saw": str(cand.get("saw") or "")[:160],
            "times": times if isinstance(times, int) and not isinstance(times, bool)
            and times > 0 else 1,
            "hop": hop if isinstance(hop, int) and not isinstance(hop, bool) else 0,
            "mode": cand.get("mode"),
            # set by named_by_number: the account number the site used, or
            # why the board's own address could not be found from it, or why
            # it was not looked for (a giant, a board that did not read, a
            # company somebody refused)
            "account": cand.get("account"), "no_address": cand.get("no_address"),
            "follow_failed": cand.get("follow_failed"), "too_big": cand.get("too_big"),
            "unread": cand.get("unread"), "declined": cand.get("declined"),
            # set by addressed_by_page: the /All/ address a Paylocity board's
            # own page states, or what its page said when it stated none
            "page_ref": cand.get("page_ref"), "page_said": cand.get("page_said"),
            # set by resolved_by_posting: the Paylocity posting their site
            # links whose page named this board, and every board it named
            "posting": cand.get("posting"), "posting_boards": cand.get("posting_boards")})
    for b in boards.values():
        b["times"] = sum(s["times"] for s in b["seen"])
        spelled = {spelling(b["type"], s["ref"]): show(b["type"], s["ref"]) for s in b["seen"]}
        if len(spelled) > 1 and b["type"] not in ANY_SPELLING_ONE_BOARD:
            b["spellings"] = sorted(spelled.values())
    return sorted(boards.values(), key=lambda b: (-b["times"], b["key"])), unusable


def their_page(seen: dict, website: str, pages: list) -> str:
    """The address on the company's OWN site behind this reference, or "".

    CHECK 1, asked again. The finder already promises it: a reference is a
    candidate only when the page finally served is on the company's own host.
    This door asks once more, against the website on file NOW, because it is
    the last gate and the two files can drift - a website corrected after the
    finder ran makes yesterday's "own site" somebody else's.

    A redirect is theirs when an address ASKED FOR on their site is what
    ended up at the board, and that asked address is the one to quote: the
    address it landed on is the board, which proves nothing about who sent
    you there. The record has to show where the asked address ENDED - a
    blank is not an address, and two blanks once compared equal, so a careers
    page robots.txt had refused was written down as "redirects to the board"
    - and that the finder really followed it there.
    """
    page = str(seen.get("page") or "").strip()
    if page_belt._same_site(page, website or ""):
        return page
    if seen.get("element") == "redirect":
        for p in pages:
            asked = str(p.get("asked") or "").strip()
            final = str(p.get("final") or "").strip()
            if final and p.get("status") in FOLLOWED \
                    and page_belt._same_site(asked, website or "") \
                    and final.rstrip("/") == page.rstrip("/"):
                return asked
    return ""


def best_seen(board: dict, website: str, pages: list) -> tuple[dict, bool]:
    """(the evidence to quote for this board, whether it is on their site).

    The page on the evidence is the company's own address wherever one was
    shown; `landed` keeps where a redirect ended up. The evidence carries
    the ref as that page spelled it, and that spelling is the one read.
    """
    def rank(s):
        return (not their_page(s, website, pages),
                STRENGTH.get(s["element"], 3), -s["times"], s["hop"])
    best = dict(sorted(board["seen"], key=rank)[0])
    own = their_page(best, website, pages)
    if own and own != best["page"]:
        best["landed"], best["page"] = best["page"], own
    return best, bool(own)


def advertising(vendor: str, kind, element=None) -> bool:
    """Is this `elsewhere` entry somewhere the roles are only advertised?

    True for an aggregator (ADVERTISED_ON) seen as a link or in text, and for
    the own site of the very platform the board is on (VENDOR_SITES[kind],
    which the finder writes as other:<site>) seen as a link. Neither is a
    second place the company keeps a board. Seen any other way - embedded,
    loaded by script or request, redirected to, or with no element recorded
    - it is how the page shows its jobs, and that is a doubt.
    """
    how = str(element or "").strip().lower()
    if vendor in ADVERTISED_ON:
        return how in ADVERTISED_AS
    if vendor in OWN_FORMS.get(kind, ()):
        return how in ADVERTISED_AS
    return vendor.startswith("other:") and how in VENDOR_AS and \
        vendor.split(":", 1)[1].strip().lower() in VENDOR_SITES.get(kind, ())


def also_seen(entry: dict, key, website: str, kind=None) -> dict:
    """What else the finder saw: {elsewhere, advertised_on, off_site,
    elsewhere_off_site}.

    `elsewhere` is a job platform this repo has no reader for, or a form of a
    platform it does read that names no board or names a tenant this door
    cannot name (find_site_boards._NO_BOARD_IN_IT, TENANT_FORMS; each is said
    for what it is), named on the company's OWN site. That one is a doubt (see
    consider): it is a second
    place they may be hiring through, and City Detect is the case on file -
    its site embedded a platform nothing here read while its old board still
    answered and still named it. A platform recorded with no page is counted
    as theirs, because nothing shows it was not.

    `advertised_on` is what the finder files in the same list and is NOT such
    a platform (see `advertising`): a link to the company's Indeed or
    LinkedIn page, or the board's own vendor linked from its own widget. A
    note, not a doubt.

    The other two were seen on pages that are NOT theirs - a different board,
    or such a platform. Neither is one of the checks and how noisy either
    list is has not been measured, so they hold nothing back; they are kept
    on the row and printed for whoever reads the plan.

    `key` is the board's key, or every key it is known by (board_keys).
    """
    keys = {key} if isinstance(key, str) else set(key or ())
    out = {}
    other = sorted({show(o.get("type"), o.get("ref")) for o in entry.get("off_site") or []
                    if board_key(o.get("type"), o.get("ref")) not in keys})
    if other:
        out["off_site"] = other[:6]
    own, away, ads = set(), set(), set()
    for e in entry.get("elsewhere") or []:
        vendor = str(e.get("vendor") or "").strip()
        page = str(e.get("page") or "").strip()
        if not vendor:
            continue
        if advertising(vendor, kind, e.get("element")):
            ads.add(vendor)
        else:
            (own if not page or page_belt._same_site(page, website or "") else away).add(vendor)
    if own:
        out["elsewhere"] = sorted(own)[:6]
    if ads - own:
        # (a vendor seen both ways is the doubt above, not a note as well)
        out["advertised_on"] = sorted(ads - own)[:6]
    if away - own:
        out["elsewhere_off_site"] = sorted(away - own)[:6]
    return out


def legacy_left(entry: dict, website: str, vendor: str = "clearcompany-legacy") -> list[dict]:
    """The legacy HRM Direct boards (ClearCompany owns HRM Direct) named on
    their OWN site that the finder did not make a board, as also_seen counts
    a page theirs: each row with its `note` - what came back when it was
    asked where ClearCompany sends it, or why it was not asked - and
    `on_the_day` where that was a failure of the day
    (find_site_boards.clearcompany_legacy). Said for what each is, never as
    another account (blind review of the finder, 2026-11-24). With `vendor`,
    that form's rows on their own site instead (clearcompany-brand)."""
    return [e for e in entry.get("elsewhere") or [] if isinstance(e, dict)
            and e.get("vendor") == vendor
            and (not str(e.get("page") or "").strip()
                 or page_belt._same_site(str(e.get("page")), website or ""))]


def legacy_words(rows: list[dict]) -> str:
    """'frames a legacy HRM Direct board (ClearCompany's), <address>, which
    <what came back>' for the first of `rows` (and how many more)."""
    e = rows[0]
    how = {"iframe": "frames", "frame": "frames", "href": "links",
           "redirect": "redirects to"}.get(str(e.get("element") or ""), "names")
    note = str(e.get("note") or "").strip() or "not asked"
    more = f", and {len(rows) - 1} more" if len(rows) > 1 else ""
    return (f"{how} a legacy HRM Direct board (ClearCompany's), {short(e.get('saw'))}, which "
            f"was not followed to the hosted site it names ({note}){more}")


# ------------------------------------------------- what is on file, no network

def read_stores() -> dict:
    """Every file this door holds a board against, read STRICTLY, once.

    NOT admin.read, which hands back its default for a file that does not
    parse or has another shape. A rulings file with merge-conflict markers
    in it read as no rulings, and the board the owner had refused planned
    WIRE and was written; a truncated agent_proposals.json lost its
    rejections the same way (second review, 2026-11-19). So a file that is
    on disk and does not read as its shape stops `plan` before its first
    request and `apply` before anything is written. Raises
    board_proposals.Unreadable; a file that is not there is empty.

    THE ACQUISITIONS QUEUE'S FILES TOO (board_proposals.ACQUISITION_FILES).
    The door holds every company in that queue, and its builders read their
    files leniently: with merge-conflict markers in acquisitions_research.json
    a company held on outside research alone planned WIRE and was written
    (review of 27eeb628, 2026-11-19). They are read here only to be shown to read.
    """
    d = admin.DATA
    for name in board_proposals.ACQUISITION_FILES:
        board_proposals.strict(name, d)
    return {"ruled": board_proposals.strict(board_proposals.RULED.name, d),
            "proposals": board_proposals.strict(board_proposals.PROPOSALS, d),
            "found": board_proposals.strict(board_proposals.FOUND.name, d),
            "suspects": board_proposals.strict(board_proposals.SUSPECTS, d),
            "doubts": board_proposals.read_doubts(d)}


def read_companies() -> list:
    """data/companies.json, read STRICTLY: a file that is on disk and does not
    read as a list of records, each with its id, raises Unreadable. Read
    through admin.read it was an empty list, and `plan --doubts` journalled
    every doubt as naming "no company on file" and put none on the rows
    waiting for the owner (review of 27eeb628, 2026-11-19)."""
    p = admin.DATA / "companies.json"
    if not p.exists():
        return []
    try:
        got = json.loads(p.read_text())
    except (OSError, ValueError) as exc:
        raise board_proposals.Unreadable(
            f"data/companies.json does not read ({' '.join(str(exc).split())[:120]})") from None
    if not (isinstance(got, list) and all(isinstance(c, dict) and isinstance(c.get("id"), str)
                                          and c["id"].strip() for c in got)):
        raise board_proposals.Unreadable("data/companies.json is not a list of records, each "
                                         "with its id")
    return got


def read_board() -> dict:
    """data/board.json, which every plan and apply compares a board's count
    with: a file that does not read, or carries no list of organizations,
    raises Unreadable (read as empty, the hold for a board that reads fewer
    postings than the public board shows would hold nothing)."""
    p = admin.DATA / "board.json"
    try:
        got = json.loads(p.read_text()) if p.exists() else None
    except (OSError, ValueError) as exc:
        raise board_proposals.Unreadable(
            f"data/board.json does not read ({' '.join(str(exc).split())[:120]})") from None
    if not (isinstance(got, dict) and isinstance(got.get("organizations"), list)):
        raise board_proposals.Unreadable(
            "data/board.json has no list of organizations, so what each company already "
            "shows on the public board cannot be compared with the board found for it")
    return got


def _stores(stores: dict | None) -> dict:
    return stores if stores is not None else read_stores()


def _suspects(stores: dict | None = None) -> dict:
    """{company id: discovery's own note} from data/ats_suspects.json."""
    sus = _stores(stores)["suspects"]
    items = sus.get("suspects", sus) if isinstance(sus, dict) else {}
    if isinstance(items, list):
        items = {i.get("id"): i for i in items if isinstance(i, dict)}
    return {k: str((v or {}).get("note") or "its slug did not match the company's name")
            for k, v in (items or {}).items() if isinstance(v, dict)}


def _refusals(stores: dict | None = None) -> dict:
    """{company id: [earlier refusals]} from the two stores that keep them
    (board_proposals.refusals, the reader all three doors share)."""
    return board_proposals.refusals(_stores(stores))


def read_doubts() -> tuple[dict, str | None]:
    """(data/board_doubts.json grouped by company - {id: [its doubts]} - or
    {} with why it cannot be used).

    NOT admin.read, which hands back its default for a file that does not
    parse: a doubts file that cannot be read would then hold nothing, and
    every board a reader doubted would plan as WIRE. A file that is there and
    does not read as records with words in them stops the door instead. The
    reader is board_proposals.read_doubts, the one discovery and
    wire_embedded.py use too.
    """
    try:
        return board_proposals.read_doubts(admin.DATA), None
    except board_proposals.Unreadable as exc:
        return {}, str(exc)


_ruled_since = board_proposals.ruled_since


def standing_doubts(grouped: dict, stores: dict | None = None) -> dict:
    """{company id: [its standing doubts]} - the doubts in `grouped` the
    owner has not settled: by a ruling on the company in Boards we found
    later than the doubt, or on his word (`settle`)
    (board_proposals.standing_doubts, the one rule every door holds a company
    to)."""
    s = _stores(stores)
    return board_proposals.standing_doubts(grouped, s["ruled"])


def settled_words(recs: list, ruling) -> str:
    """How the doubts on file about a company were settled, said plainly."""
    hows = []
    for d in recs or []:
        s = d.get("settled")
        if isinstance(s, dict):
            hows.append(f"settled on the owner's word ({s.get('by') or '?'} on "
                        f"{s.get('on') or '?'}: {str(s.get('why') or '').strip()[:160]})")
        elif isinstance(ruling, dict):
            hows.append(f"settled: the owner ruled on this company in Boards we found on "
                        f"{ruling.get('on') or '?'} (a board "
                        f"{'accepted' if ruling.get('accept') else 'refused'}), after it was "
                        f"kept")
    return "; ".join(dict.fromkeys(hows or ["settled"])) + "; it holds nothing now"


def reach(c: dict | None, rows: list, ruling, standing=None, on_file=None, refusals=None,
          fresh: bool = False) -> tuple[str, str]:
    """(code, words): what a reader's doubt about this company can reach,
    said plainly. Codes: settled, gone, wired, ruled, row, refused, none.
    `standing` are the company's standing doubts and `on_file` all of its
    doubts on file (one on file that does not stand was settled); `refusals`
    its refusals (_refusals); `fresh` that this very run kept the doubts.

    NOTHING IS PROMISED A RULING HE CANNOT MAKE, AND NOTHING SETTLED IS SAID TO
    STAND. Any ruling of his on the company in Boards we found after the doubt
    settles it, so a doubt about a company with a row on his desk (`row`) is
    his to rule on. Every other standing doubt cannot reach him - an older
    ruling (that queue never shows a ruled company again), a company already
    on a board, one merged away, one refused in Agent proposals, one with no
    row yet - so it says so, and that he must be told; on his word, `settle`
    takes it back. "Wired before the reader's doubt was kept" is said only of
    a doubt this run kept, when the board was there first (review of 27eeb628,
    2026-11-19).
    """
    standing = list(standing or [])
    if on_file and not standing:
        return "settled", settled_words(on_file, ruling)
    if c is None:
        boards = sorted({d["board"] for d in standing if d.get("board")})
        if not boards:
            return "gone", ("no company with this id is on file, and the doubt names no board, "
                            "so it holds nothing - tell the owner")
        return "gone", (f"no company with this id is on file (merged away or taken off), so no "
                        f"card of his can show it: it holds {' and '.join(boards[:3])} for any "
                        f"company whose site names it - tell the owner")
    a = c.get("ats") or {}
    if a.get("type") not in WAITING:
        return "wired", (f"it already reads from {show(a.get('type'), a.get('ref'))}"
                         + (": wired before the reader's doubt was kept" if fresh
                            else ", and a doubt does not take a board off")
                         + " - tell the owner")
    if isinstance(ruling, dict):
        return "ruled", (f"it cannot reach the owner's queue: he ruled on this company in "
                         f"Boards we found on {ruling.get('on') or '?'} (a board "
                         f"{'accepted' if ruling.get('accept') else 'refused'}), which is not "
                         f"shown to be after the doubt was kept, and that queue never shows a "
                         f"ruled company again - tell the owner")
    live = [r for r in rows or [] if isinstance(r, dict) and isinstance(r.get("found"), dict)]
    if live:
        f = live[0]["found"]
        return "row", (f"it is on its row in Boards we found ({show(f.get('type'), f.get('ref'))}), "
                       f"and any ruling of his on that row settles it")
    # refused in Agent proposals FOR THE BOARD THE DOUBT IS ABOUT: every plan
    # that finds that board skips it as refused, so no row ever carries it
    doubted = {board_key(*doubt_board(d)) for d in standing if doubt_board(d)[0]}
    rejected = [r for r in refusals or [] if r.get("store") == "Agent proposals"
                and r.get("key") in doubted]
    if rejected:
        r = rejected[0]
        return "refused", (f"the board it is about was refused for it in Agent proposals "
                           f"({r['board']}, {r['by']} on {r['on']}), so no plan files a row for "
                           f"it in Boards we found: it holds its board - tell the owner")
    return "none", ("it has no row in Boards we found, so no ruling of his can settle it yet: "
                    "it holds the board, and the next held row filed for it carries it - tell "
                    "the owner")


def doubt_words(d: dict, holds: str | None = None) -> str:
    """A standing doubt, as a held row says it - the reader's words whole,
    and, where given, what settles it (`holds`)."""
    return (f"a reader's doubt about this company stands, recorded "
            f"{d.get('on') or '?'} by {d.get('by') or '?'}"
            + (f" about {d['board']}" if d.get("board") else "")
            + f": {str(d.get('why') or '(no words recorded)').strip()}"
            + (f"; {holds}" if holds else ""))


def _waiting(stores: dict | None = None) -> dict:
    """{company id: [boards already waiting on a person for it]}.

    A row in Boards we found that nobody has ruled, or a board proposal still
    pending in Agent proposals. The SAME board found again is no new doubt -
    it is the question already asked, and the two checks may now answer it
    (a Paylocity board only where an id agrees, never by the tenant's name
    alone: consider). A DIFFERENT board is: two finders, two boards, one
    company.
    """
    s = _stores(stores)
    out = collections.defaultdict(list)
    ruled = s["ruled"]
    for r in s["found"]:
        f = r.get("found") if isinstance(r, dict) else None
        if isinstance(f, dict) and r.get("id") not in ruled:
            filed = r.get("filed") if isinstance(r.get("filed"), dict) else None
            out[r["id"]].append({"store": "Boards we found",
                                 "key": board_key(f.get("type"), f.get("ref")),
                                 # the board as the row spells it, and the /All/
                                 # address its page stated where a door filed it
                                 # (file_found's page_ref): it is met under every
                                 # address it is known by (consider; seventh blind
                                 # review, 2026-11-22: the address was dropped here)
                                 "type": f.get("type"), "ref": f.get("ref"),
                                 "page_ref": board_proposals.paylocity_address(
                                     r.get("page_ref")),
                                 "board": show(f.get("type"), f.get("ref")),
                                 # a row a door FILED (only board_proposals.file_found
                                 # writes `filed`), with the doubt it filed it on
                                 "filed": filed,
                                 "why": str(r.get("identity_why") or "").strip()})
    for key, p in s["proposals"].items():
        if isinstance(p, dict) and key.startswith("board:") and p.get("status") == "pending":
            out[p.get("id") or key.split(":", 1)[1]].append({
                "store": "Agent proposals",
                "key": board_key(p.get("ats_type"), p.get("ats_ref")),
                "type": p.get("ats_type"), "ref": p.get("ats_ref"),
                "board": show(p.get("ats_type"), p.get("ats_ref")),
                # the proposal's own words: a question put to the owner, which
                # the two checks do not answer (consider)
                "proposed": {"at": str(p.get("at") or "")[:10] or None, "by": p.get("by"),
                             "why": str(p.get("why") or "").strip()}})
    return out


def waiting_keys(w: dict, pairs: dict | None = None) -> set:
    """Every key a board waiting on a person (a `_waiting` row) is known by:
    the row's own, and each of its addresses' (found_keys: a Workable
    number's slug's too, where `pairs` ties the two). A waiting row is the
    find's own board only where one of these is one of the find's keys,
    asked in this one way by the plan (consider) and again by apply
    (wire_problem) - save a Paylocity row beside a Paylocity find, which is
    that board only by an id that agrees (paylocity_relation and
    paylocity_ids_agree). Apply asks it with the pairs said on file alone:
    the worklist's own workable_numbers, which an edit ties to any slug, waives
    nothing (review 9, 2026-11-23)."""
    return {k for x in board_proposals.board_refs(w.get("type"), w.get("ref"), w.get("page_ref"))
            for k in board_proposals.found_keys(w.get("type"), x, pairs)} | {w.get("key")}


def row_numbers(rows) -> dict:
    """{Workable account number: [slugs]} that a worklist's own rows open a
    number under: each Workable row's `account` (a number in digits, as
    account_words writes one) beside its own ref. A worklist's word, so it
    HOLDS (worklist_slugs) and never clears."""
    out: dict = {}
    for r in rows or []:
        if isinstance(r, dict) and account_words(r) and isinstance(r.get("ref"), str) \
                and r["ref"].strip() and not numbered("workable", r["ref"]):
            slug = r["ref"].strip()
            if slug not in out.setdefault(r["account"], []):
                out[r["account"]].append(slug)
    return out


def worklist_slugs(held_for: dict) -> dict:
    """{number: [every slug it is known to open under]} for apply's hold of a
    row waiting under a Workable number (number_split): the pair on file
    first, then the worklist's workable_numbers, then the slug any of the
    worklist's rows opens it under by its own account (row_numbers). The
    worklist's words are ADDED and only ever hold: an edit dropping a number
    from workable_numbers while another row still says it (X Co's row: account
    730730 under zzz) waived the company's own unruled row under the number on
    the pair on file alone (review 11's low, 2026-11-23)."""
    known = board_proposals.number_slugs(held_for.get("pairs_on_file"), held_for.get("numbers"))
    for n, slugs in (held_for.get("row_numbers") or {}).items():
        for s in slugs:
            if s not in known.setdefault(n, []):
                known[n].append(s)
    return known


def number_split(w: dict, keys, slugs: dict | None) -> list | None:
    """The slugs a row waiting under a Workable account NUMBER is known by -
    the pair on file first, the slug a run followed the number to beside it
    (board_proposals.number_slugs, `slugs`) - where there are two and not
    every one is the find's (`keys`); or None.

    WHERE THE FILE AND THE RUN SAY TWO SLUGS, THE ROW IS NEITHER BOARD
    (review 11, 2026-11-23). waiting_keys takes one slug per number, the
    file's first: a non-filed row under workable/730730 whose words open that
    number under wkco was taken for wkco's very board while this run followed
    730730 to zzz for another company - the company's own unruled row was
    waived, wired past and dropped off his queue (before review 10 the run's
    slug had replaced the file's, and the row was held). The plan (consider)
    and apply (wire_problem) both hold the find beside such a row, naming
    both slugs; in apply the second slug is the worklist's workable_numbers,
    whose word holds and never clears."""
    if not numbered(w.get("type"), w.get("ref")):
        return None
    known = (slugs or {}).get(_number(w.get("ref"))) or []
    if len(known) > 1 and not all(board_key("workable", s) in set(keys) for s in known):
        return list(known)
    return None


doubt_board = board_proposals.doubt_board


_strict_names = board_proposals.strict_names


_their_names = board_proposals.their_names


_slug_of = board_proposals.slug_of


held_boards = board_proposals.held_boards   # under any id, by key and by name


named_holds = board_proposals.named_holds


numbers_on_file = board_proposals.numbers_on_file


def names_meet(ours, theirs) -> bool:
    """Do two lists of names share one? Compared as verify_boards.strict
    leaves a name, ITS COUNTRY TAG INCLUDED: "Esri" is not "Esri Canada"
    (strict_names keeps the name part only, and on file those two are one
    name - a distributor's refusal would read as Esri's own)."""
    def keys(names):
        return {k for k in (verify_boards.strict(n) for n in names or ()
                            if isinstance(n, str) and n.strip()) if k[0]}
    return bool(keys(ours) & keys(theirs))


def duplicates_dismissed() -> dict:
    """{group key: the record} for every group the owner dismissed in the
    Duplicates queue (admin_dismissed.json, which read_stores has read
    strictly: a file that does not read stops the door first)."""
    got = (admin.dismissed() or {}).get("duplicates")
    return got if isinstance(got, dict) else {}


def duplicate_groups(companies: list, board: dict) -> dict:
    """{company id: the ids the Duplicates queue groups it with}, as the desk
    draws that queue (admin.q_duplicates: one name, one website, one logo; a
    group the owner dismissed there is not one)."""
    out = collections.defaultdict(set)
    for g in admin.q_duplicates(companies, board):
        ids = {m.get("id") for m in g.get("members") or [] if isinstance(m, dict)}
        for i in ids:
            out[i] |= ids - {i}
    return out


def _one_name(c: dict, other: dict) -> str | None:
    """How two records on file go by one name, in words that name both - one
    name, or an also_known_as either way carrying the other's (names_meet) -
    or None."""
    ours = f"{c.get('name') or c['id']} ({c['id']})"
    theirs = f"{other.get('name') or other['id']} ({other['id']})"
    if names_meet([c.get("name")], [other.get("name")]):
        return f"{theirs} and {ours} have one name"
    hit = next((a for a in _akas(other) if names_meet([a], [c.get("name")])), None)
    if hit:
        return f"the also_known_as of {theirs} carries \"{hit}\", the name of {ours}"
    hit = next((a for a in _akas(c) if names_meet([a], [other.get("name")])), None)
    if hit:
        return f"the also_known_as of {ours} carries \"{hit}\", the name of {theirs}"
    return None


def _site_address(url) -> str:
    """A website as one address - its host without www., lowercased, and its
    path without a last slash - or "" for none."""
    u = str(url or "").strip()
    if not u:
        return ""
    import urllib.parse
    parts = urllib.parse.urlparse(u if "//" in u else "https://" + u)
    host = parts.netloc.lower().split("@")[-1].split(":")[0].removeprefix("www.")
    return f"{host}{parts.path.rstrip('/')}" if host else ""


def _on_website(page, website) -> bool:
    """Is `page` an address under `website` - its host, and at or under its
    path? Stricter than page_belt._same_site, which a sub-host or another
    path of the host passes."""
    p_, w_ = _site_address(page), _site_address(website)
    return bool(p_ and w_) and (p_ == w_ or p_.startswith(w_ + "/"))


def _domain(url) -> str:
    """The host admin.q_duplicates groups a website under."""
    bare = re.sub(r"^https?://(www\.)?", "", str(url or "").strip())
    return bare.rstrip("/").split("/")[0].lower()


def dismissed_pair(c: dict, other: dict, dismissed: dict | None) -> tuple | None:
    """(the group's key, the record) where the Duplicates queue's owner
    dismissed a group holding both records - one name, one website's host or
    one logo, as admin.q_duplicates draws it - or None."""
    d = dismissed or {}
    keys = []
    name_key = admin.ident(c.get("name") or "")
    if name_key and name_key == admin.ident(other.get("name") or ""):
        keys.append(name_key)
    host = _domain(c.get("website"))
    if host and host == _domain(other.get("website")):
        keys.append("site:" + host)
    keys.append("logo:" + "+".join(sorted({c["id"], other["id"]})))
    for k in keys:
        if isinstance(d.get(k), dict):
            return k, d[k]
    return None


def refusal_tie(h: dict, c: dict, by_id: dict, dups: dict | None = None,
                dismissed: dict | None = None) -> tuple[bool, str]:
    """(is a refusal held under ANOTHER record's id - held_boards, code
    `refused` - a refusal of this board for THIS company too?, why, in
    words). The words are said either way: on a SKIP line, the tie the file
    shows; on a row filed for the owner, whose refusal it was and what the
    file does not show.

    A SKIP never reaches him again - the board is not read and nothing is
    filed - so it is taken for this company's ONLY WHERE THE FILE SHOWS IT:

      - another record on file: the two go by one name (one name, or either
        record's also_known_as carrying the other's) AND a second sign agrees
        - one website, the same address, host and path (_site_address), or,
        where a website is missing so that nothing on file tells them apart,
        one group in the Duplicates queue for this very pair (`dups`,
        duplicate_groups) - and the pair was not dismissed there (`dismissed`,
        read in every case: a pair he dismissed is two companies). Two
        websites that differ are two companies, whatever the names say, and
        so are a website and a path or a sub-host of it (a brand at
        bigco.test/brand/ or brand.bigco.test is not on its parent's
        website: sixth blind review, 2026-11-22).
      - a record no longer on file: the refusal recorded a name this company
        goes by (its name or an also_known_as: the desk's merge keeps a
        dropped name in its survivor's also_known_as), nothing on file points
        at another company - no other record goes by that name, and the
        address the refusal was recorded against (`page`) is on no other
        record's website - or that address is on this company's own website,
        at or under its path (_on_website).

    Otherwise it is another company's refusal, and the board is read and
    filed for him with the refusal and these words quoted: one look at a
    board he refused, against a board he would never see again.

    WHY THE ALIAS NEEDS A SECOND SIGN (fifth blind review, 2026-11-22). A
    parent lists an acquired brand in its also_known_as; the owner refuses
    the brand's board for the parent ("it is Brand Co's own board, not Big
    Co's"); the brand's own site embeds it and the board states "Brand Co".
    Taken as one company on the alias alone, the brand's own board was SKIP
    refused, unread and unfiled. RapidSOS goes by IamResponding on file, and
    I Am Responding is a record of its own on another website.

    WHY THE DUPLICATES QUEUE NEEDS A MISSING WEBSITE (the same review). It
    groups every pair of one name, whatever their websites
    (admin.q_duplicates), so for two companies called Concourse on two
    websites a group there is no second sign: a refusal for one SKIPped the
    other's own board. Where a website is missing it is the one thing on file
    that says one company, and the SKIP line says that a dismissal there puts
    the board in front of him.

    WHY A RECORD NO LONGER ON FILE IS HELD TO THE OTHERS (the same review).
    Compared by its name alone, a refusal for the Concourse merged away was
    the other Concourse's too. And A REFUSAL THAT RECORDED NO NAME IS NEVER
    TAKEN FOR THIS COMPANY'S, decided on purpose: the name is the only thing
    that ties a record no longer on file to its survivor, and the address it
    was refused at cannot stand in for it - one website holds a parent and
    its parts (faac.com/milo/: 41 path-bound websites on file, 19 a part of
    a host), so a page on this company's website does not show that the
    refusal was this company's. Every refusal on file today records a name;
    0d2a135e skipped a nameless one, which nothing on file could show was
    right, and 2026-11-21's code filed it saying "this company does not go
    by that name" of a name nobody recorded.

    WHY THE DIFFERENCE AT ALL (blind review, 2026-11-21). The owner refuses
    Sub Co's claim on greenhouse/parentco, "the board is Parent Co's, not
    this company's"; Parent Co's own site links that board and the board
    names Parent Co. Every door held it for Parent Co, the wiring door as
    SKIP refused, and nothing could ever put it in front of him for Parent
    Co. 10 of the 11 board proposals he had rejected name their true owner.
    Discovery and wire_embedded.py, which never wire past him, still hold it
    for every company. AND ONLY ONE COMPANY'S (third blind review,
    2026-11-21): every refusal under a record merged away was taken for this
    company's, so a desk merge of Sub Co put Parent Co's board back out of
    his reach."""
    other = by_id.get(h.get("id"))
    ours = f"{c.get('name') or c['id']} ({c['id']})"
    if other is None:
        whose = [n for n in h.get("whose") or [] if isinstance(n, str) and n.strip()]
        if not whose:
            return False, (f"refused for a record no longer on file ({h.get('id')}), and the "
                           f"refusal recorded no name, so whose it was cannot be shown")
        gone = f"refused for a record since merged away ({whose[0]})"
        if not names_meet(_their_names(c), whose):
            return False, f"{gone}, and this company does not go by that name"
        page = str(h.get("page") or "").strip()
        sites = [o for o in by_id.values() if o.get("id") != c["id"] and page
                 and str(o.get("website") or "").strip()
                 and page_belt._same_site(page, o["website"])]
        if sites:
            o = sites[0]
            return False, (f"{gone}, a name {ours} goes by, but the refusal was recorded "
                           f"against {page}, on the website of {o.get('name') or o['id']} "
                           f"({o['id']}, {short(o['website'])}), so the file does not show "
                           f"it was this company's")
        if page and _on_website(page, c.get("website")):
            return True, (f"the record since merged away ({whose[0]}) went by a name {ours} "
                          f"goes by, and the refusal was recorded against {page}, a page of "
                          f"its own website")
        twins = [o for o in by_id.values() if o.get("id") != c["id"]
                 and names_meet(_their_names(o), whose)]
        if twins:
            o = twins[0]
            return False, (f"{gone}, a name {ours} goes by - and so does "
                           f"{o.get('name') or o['id']} ({o['id']}), so which of them it was "
                           f"merged into cannot be shown")
        return True, (f"the record since merged away ({whose[0]}) went by a name {ours} goes "
                      f"by, and no other record on file does (the desk's merge keeps a dropped "
                      f"name in its survivor's also_known_as)")
    name = other.get("name") or h["id"]
    tie = _one_name(c, other)
    if tie is None:
        return False, f"refused for another company, still on file ({name})"
    held = f"refused for another company, still on file ({name})"
    gone_pair = dismissed_pair(c, other, dismissed)
    if gone_pair:
        k, rec = gone_pair
        return False, (f"{held}: {tie}, but the pair was dismissed in the Duplicates queue "
                       f"({rec.get('on') or '?'}, by {rec.get('by') or '?'}"
                       + (f": {str(rec.get('why')).strip()[:120]}"
                          if str(rec.get("why") or "").strip() else "")
                       + "), so they are two companies")
    site_c, site_o = str(c.get("website") or "").strip(), str(other.get("website") or "").strip()
    if site_c and site_o:
        if _site_address(site_c) == _site_address(site_o):
            return True, f"{tie}, on one website ({short(site_o)})"
        return False, (f"{held}: {tie}, but they are on different websites ({short(site_o)} "
                       f"and {short(site_c)}), so the file does not show they are one company")
    no_site = ("neither has a website on file" if not (site_c or site_o)
               else f"{name} ({other['id']}) has no website on file" if not site_o
               else f"{ours} has no website on file")
    if other.get("id") in (dups or {}).get(c.get("id"), ()):
        return True, (f"{tie}, the Duplicates queue groups them, and nothing on file tells them "
                      f"apart ({no_site}) - if they are two companies, dismissing that pair in "
                      f"the Duplicates queue puts this board in front of the owner for {ours}")
    return False, (f"{held}: {tie}, but {no_site} and the Duplicates queue does not group them "
                   f"(a pair the owner dismissed there is two companies), so the file does not "
                   f"show they are one company")


def acquisition_doubts(companies: list, board: dict) -> dict:
    """{company id: what the Acquisitions queue says about it}.

    Both builders are asked, because they see different things and either one
    is a reason to stop. admin.q_acquisitions is the queue the desk draws:
    discovery's slug suspects, a careers page sitting on another member's
    domain, and a parent named by outside research. acquisitions.py adds a
    website that now serves another brand, a shared logo file and a board
    that calls itself somebody else. A company in either is the owner's.
    Neither is wrapped in a try: if the queue cannot be built, "not in the
    Acquisitions queue" cannot be shown, and nothing may be wired on it.
    """
    import acquisitions
    says: dict = {}
    for r in admin.q_acquisitions(companies, board):
        if r.get("id"):
            says.setdefault(r["id"], str(r.get("says") or r.get("note") or "").strip())
    for r in acquisitions.q_acquisitions(companies, board):
        says.setdefault(r["id"], str(r.get("says") or "").strip())
    return says


holders_of = board_proposals.holders_of     # {board key: [ids reading it]}, wire_embedded's too


def shown_now(board: dict) -> dict:
    """{company id: how many postings the public board shows for it today}.

    NOT EVERY WAITING COMPANY SHOWS NOTHING. `html` means a careers page and
    not a feed, and it does not mean unread: on 2026-11-18, 114 of those
    pages were read every night and put 1,357 postings on the board. The
    first draft of this door took the whole type for empty, and would have
    swapped a page that reads eleven roles for a board that reads none.
    """
    out = {}
    for o in (board.get("organizations") or []) if isinstance(board, dict) else []:
        if isinstance(o, dict) and isinstance(o.get("id"), str):
            out[o["id"]] = _count(o.get("open_postings")) or 0
    return out


def ownership_on_file(c: dict) -> list:
    """What the record already says about who owns this company or its board.

    Any of these is the owner's by his ruling: a company with a parent may
    well hire through the parent's board, and the board its site points to is
    then exactly the one that must not be wired without a person.
    """
    name = c.get("name") or c.get("id")
    out = []
    parent = str(c.get("parent") or "").strip()
    acq = c.get("acquired") or c.get("acquired_by")
    if acq:
        who = str((acq.get("parent") if isinstance(acq, dict) else acq) or "").strip()
        year = acq.get("year") if isinstance(acq, dict) else None
        out.append(f"{name} is on file as acquired"
                   + (f' by "{who}"' if who else "") + (f" in {year}" if year else ""))
        if parent and parent == who:
            parent = ""                     # one fact, said once
    if parent:
        out.append(f'"{parent}" is on file as the parent of {name}')
    owner = str(c.get("board_owner") or "").strip()
    if owner:
        out.append(f'a board owner is already on file for {name}: "{owner}"')
    return out


def standing(companies: list, board: dict, stores: dict | None = None) -> dict:
    """Everything a plan holds a company against, read once, plus the three
    places the plan remembers what a board answered (`total`, `read`, `said`),
    each filed under the board's exact spelling. `stores` is read_stores()
    as cmd_plan read it; left out, it is read here, and a file that cannot be
    used raises rather than hold nothing."""
    s = _stores(stores)
    by_id = {c["id"]: c for c in companies}
    doubts = standing_doubts(s["doubts"], s)
    refusals = _refusals(s)
    return {"by_id": by_id,
            "companies": companies,
            "stores": s,
            "holders": holders_of(companies, s["found"]),
            "suspects": _suspects(s),
            "refusals": refusals,
            "waiting": _waiting(s),
            "doubts": doubts,
            # what each company's doubt can reach (reach)
            "on_file": s["doubts"],
            "rows": board_proposals.rows_by_id(s["found"]),
            "ruled": s["ruled"],
            # every board the owner holds under any company's id: set by
            # plan() once the pre-pass has followed this run's Workable numbers
            "held_boards": held_boards(doubts, s, by_id, {}, companies, refusals),
            "acquisitions": acquisition_doubts(companies, board),
            # which records the Duplicates queue groups, and the groups he
            # dismissed there (refusal_tie)
            "duplicates": duplicate_groups(companies, board),
            "dismissed": duplicates_dismissed(),
            # every record on a Paylocity board, with every address its board
            # is known by (board_proposals.paylocity_records)
            "paylocity_records": board_proposals.paylocity_records(companies, s["found"]),
            # which records share a board as the board build groups them
            # (left_alone)
            "shares": share_groups(companies),
            "shown": shown_now(board),
            "crawled": str((board or {}).get("generated") or "")[:10],
            "total": {}, "read": {}, "said": {}}


def share_groups(companies: list) -> dict:
    """{"sites": the Eightfold career sites on file, "groups": {key: [ids]}}:
    the records on file that share one board, as build_board.board_owners
    groups them (board_proposals.share_key)."""
    sites = board_proposals.eightfold_sites(companies)
    groups = collections.defaultdict(list)
    for c in companies:
        a = c.get("ats") or {}
        if a.get("type") in (None, "unknown") or a.get("ref") is None:
            continue
        groups[board_proposals.share_key(a["type"], a["ref"], sites)].append(c["id"])
    return {"sites": sites, "groups": groups}


def left_alone(c: dict, kind: str, ref, ctx: dict) -> list:
    """The records on file that share this company's board today and would
    not share the one it is wired to - [] for none.

    A REWIRE NEVER SPLITS A SHARED BOARD UNASKED (blind review of the
    identity, 2026-11-27). The board build gives a board two records share to
    one of them, and the other contributes nothing (build_board.board_owners):
    UKG Telestaff is on file with UKG's careers page and publishes nothing.
    Wired away from that page, a company leaves the other record holding it
    alone, its postings then published under that name as well - a parent's
    board on a product line's record, which no check of the found board
    reaches. Whichever record holds it today: a follower wired away to a board
    that is the same postings as the page its holder publishes puts them on
    the board twice, under two names (Aventiv Technologies follows Securus
    Technologies on www.aventiv.com/careers, 2026-11-27). A careers page that
    IS the Eightfold career site the company is wired to stays one board with
    it (board_proposals.share_key), so UKG's own switch splits nothing; any
    other split is held for a person, saying who."""
    was = c.get("ats") or {}
    if was.get("type") in (None, "unknown") or was.get("ref") is None:
        return []
    shares = ctx.get("shares") or share_groups(ctx["companies"])
    now = board_proposals.share_key(was["type"], was["ref"], shares["sites"])
    by_id = ctx["by_id"]
    others = [i for i in dict.fromkeys(shares["groups"].get(now) or [])
              if i != c["id"] and i in by_id]
    if not others:
        return []
    after = [dict(o, ats={"type": kind, "ref": ref}) if o.get("id") == c["id"] else o
             for o in ctx["companies"]]
    sites = board_proposals.eightfold_sites(after)
    mine = board_proposals.share_key(kind, ref, sites)
    return [by_id[i] for i in others
            if board_proposals.share_key((by_id[i].get("ats") or {}).get("type"),
                                         (by_id[i].get("ats") or {}).get("ref"), sites) != mine]


def reach_of(cid: str, ctx: dict) -> tuple[str, str]:
    """reach() for one company, as the plan's data reads (`fresh`: its doubt
    was kept by this very plan)."""
    return reach(ctx["by_id"].get(cid), (ctx.get("rows") or {}).get(cid) or [],
                 (ctx.get("ruled") or {}).get(cid), (ctx.get("doubts") or {}).get(cid),
                 (ctx.get("on_file") or {}).get(cid), (ctx.get("refusals") or {}).get(cid),
                 cid in (ctx.get("fresh") or ()))


# ------------------------------------------------- a board named by a number

def numbered(kind, ref) -> bool:
    """A Workable board written as its account number, not its slug.

    A page that embeds Workable's widget asks for the board by the account's
    NUMBER (apply.workable.com/api/v1/widget/accounts/710855), and a rendered
    read of that page sees nothing else. The number reads - it is the address
    the crawl's own reader asks - and it is not an address a person can open:
    apply.workable.com/710855 is Workable's error page, and the public site
    builds its "go and look" link from the ref (build_board.board_url). The
    first real run of this door would have published exactly that dead link
    for Archistar; a blind reviewer opened it (2026-11-19). Asked of the ref
    as the reader reads it: "710855/" is the same number.
    """
    return board_proposals.numbered(kind, ref)


_number = board_proposals.workable_number   # no space, no last slash


_DIGITS = re.compile(r"[0-9]+")


def account_words(row: dict) -> str:
    """'asks for it as Workable account 710855; its postings open under
    apply.workable.com/archistar' - the number their site asks by, kept on the
    record and on the queue row, so that if the slug ever stops answering the
    file still says which account the site embeds. "" for any other board,
    and for an account that is not a number in digits: every door after reads
    these words back as a number and its slug said together on file
    (board_proposals.workable_pairs), so they are never written of a board of
    another platform (review 9, 2026-11-23: an edited worklist's `account` put
    them on a greenhouse record, and the next door read them as a pair)."""
    account = row.get("account")
    if row.get("type") != "workable" or not isinstance(account, str) \
            or not _DIGITS.fullmatch(account):
        return ""
    return (f"asks for it as Workable account {account}; its postings open "
            f"under apply.workable.com/{row.get('ref')}")


def account_tie(row: dict, numbers: dict | None, pairs: dict | None) -> str | None:
    """How apply knows that a WIRE row's Workable account number (`account`)
    opens under the row's own slug, in the words the look prints - or None.

    A WORKABLE ROW, A NUMBER IN DIGITS, AND A TIE APPLY MAY LEAN ON: the
    plan's own record of the numbers it followed (the worklist's
    `workable_numbers`, the plan-level record a look prints this tie from) or
    a pair said on file (board_proposals.workable_pairs, `pairs`), opening
    that number under this very ref. An account only the row says is never
    leaned on (review 9, 2026-11-23): apply met the company's own unruled row
    for another board under the account's key, so an edited `account` waived
    it - and the row dropped off his queue - and the account's words went into
    the record's note, which every later door reads as a pair on file. This
    tie is what HOLDING needs (the account's key meets the holds, the holders
    and the twins); its words are written only on account_noted, and a row
    waiting under the number is taken for this board only by a pair on file
    (review 10, 2026-11-23)."""
    if not account_words(row):
        return None
    account, ref = row["account"], row.get("ref")
    if (numbers or {}).get(account) == ref:
        return f"the plan followed that number to apply.workable.com/{ref}"
    if (pairs or {}).get(account) == ref:
        return f"the file says that number opens under apply.workable.com/{ref}"
    return None


# the address a site asks Workable's widget (or its API) for an account by,
# as find_site_boards reads it out of a page and quotes it in a sighting
_ASKS_BY_NUMBER = re.compile(
    r"apply\.workable\.com/api/v[13]/(?:widget/)?accounts/([0-9]+)(?![0-9A-Za-z_-])", re.I)


def account_sighted(row: dict) -> str | None:
    """The address in check 1's own sighting (`check_1.saw`, what the finder
    saw on their site) that asks for the board by the row's account number -
    apply.workable.com/api/v1/widget/accounts/<the number> - or None."""
    c1 = row.get("check_1") if isinstance(row.get("check_1"), dict) else {}
    saw, account = c1.get("saw"), row.get("account")
    if not isinstance(saw, str) or not isinstance(account, str):
        return None
    return next((m.group(0) for m in _ASKS_BY_NUMBER.finditer(saw) if m.group(1) == account),
                None)


def account_noted(row: dict, numbers: dict | None, pairs: dict | None) -> str | None:
    """How apply knows a row's Workable account number may be WRITTEN where
    every door after reads it back as a pair on file - the wired record's
    note, a held row's doubt - in words; or None.

    MORE THAN account_tie, which is all the holding needs. A pair said on file
    already ties the number to this very slug; or check 1's own sighting asks
    for the board by that very number (account_sighted: the wire rests on it,
    their site asking for account N and its postings opening under the slug)
    and the plan's record of the numbers it followed opens it under this slug,
    with nothing on file opening it under another. The worklist's
    workable_numbers alone - a number tied to a slug their site was never seen
    asking by - is written nowhere (repair of review 9, 2026-11-23: an edit
    that gave the row that number as its `account` and tied it to the find's
    slug in workable_numbers planted the pair on file for every door after).
    Only ever of the row's OWN board: the slug written is the board the row
    wires or files, which that record or row then holds itself.

    IT CLEARS NOTHING (review 10, 2026-11-23). It used to take a row waiting
    for the company under the number for this very board as well - and
    check 1's sighting is a worklist field like the other two: edited with
    them, the company's own unruled row was waived and dropped off his queue.
    A waiting row is taken for this board under a number only where a pair
    on file says so (waiting_keys, in wire_problem)."""
    if not account_words(row):
        return None
    account, ref = row["account"], row.get("ref")
    on_file = (pairs or {}).get(account)
    if on_file == ref:
        return f"the file says that number opens under apply.workable.com/{ref}"
    asked = account_sighted(row)
    if on_file is None and asked and (numbers or {}).get(account) == ref:
        return (f"the plan followed that number to apply.workable.com/{ref}; check 1's own "
                f"sighting asks by it ({asked})")
    return None


def account_said(row: dict, numbers: dict | None, pairs: dict | None) -> str:
    """What the look prints under a wired row about its account number: what
    ties it to the slug, and whether that is written down (account_noted) or
    only holds."""
    noted = account_noted(row, numbers, pairs)
    if noted:
        return (f"their site asks for it as Workable account {row['account']}, and "
                f"{noted}; the record's note says it, a pair every door after reads (a row "
                f"waiting under the number is taken for this board only by a pair already "
                f"on file)")
    other = (pairs or {}).get(row["account"])
    why = (f"the file opens that number under apply.workable.com/{other}" if other else
           "check 1's own sighting does not ask for the board by that number, and nothing "
           "on file ties the two")
    return (f"for its holds alone, Workable account {row['account']}: "
            f"{account_tie(row, numbers, pairs) or 'nothing ties it to the slug'}, and {why}; "
            f"so no row waiting under the number is taken for this board, and the record's "
            f"note does not say it")


def workable_slug(number: str, ctx: dict) -> tuple[str | None, str, str]:
    """(the slug of the Workable board with this account number, how it is
    known, "found") - or (None, why it could not be found, what kind of
    "not found" it is):

      "hold"       an answer: no posting to follow, a robots.txt that
                   disallows the follow, a landing on no board, on another
                   posting or back under the number, a board under the slug
                   that lists other postings, or a failure that will come
                   back (a 404, a 400). The board goes to a person.
      "transient"  the follow, or the read under the slug, failed ON THE
                   DAY (verify_boards.transient: the network, a 5xx, a 429,
                   a robots.txt that did not answer). Not an answer: the row
                   is skipped and the next plan asks again - filing it would
                   park the number in the owner's queue, where a door-filed
                   row then holds the slug from being wired.
      "giant"      the number's own board holds GIANT rows or more. Nothing
                   is followed and the slug is not read: it is skipped with
                   the giants whatever its slug is.
      "unread"     the board did not read under its number; consider skips
                   it with that error, from the same read.

    The feed carries no slug. Each posting on it has a short address
    (apply.workable.com/j/<code>) that opens at the board's own
    (apply.workable.com/<slug>/j/<code>), so ONE posting is followed to where
    it lands - robots.txt asked at each hop, no page read, and only a 200 is
    a landing (add_company.lands_at) - and the slug is read off the landing
    address. Then THE SLUG IS HELD TO THE NUMBER: the board is read once under
    the slug and must list exactly the postings the number listed. An address
    that merely looks like a slug is how a board gets wired to the wrong
    company, so anything short of the same board is "could not be found", and
    the board goes to a person.

    Both reads are kept in ctx["read"] under their own spellings, so the plan
    does not ask the board again.
    """
    def read(ref):
        exact = spelling("workable", ref)
        if exact not in ctx["read"]:
            ctx["read"][exact] = (*add_company.read_board({"type": "workable", "ref": ref}),
                                  admin.now())
        return ctx["read"][exact]

    ok, detail, rows, _at = read(number)
    if not ok:
        return None, f"the board did not read under its number: {detail}", "unread"
    if len(rows) >= GIANT:
        return None, (f"it holds {len(rows)} postings under the number, so it is skipped "
                      f"with the giants and no posting was followed"), "giant"
    urls = sorted(str(r.get("url") or "").strip() for r in rows)
    short = next((u for u in urls if _WORKABLE_SHORT.fullmatch(u)), None)
    if not short:
        return None, ("it lists no posting whose address could be followed to the board's "
                      "own"), "hold"
    code = _WORKABLE_SHORT.fullmatch(short).group(1)
    try:
        landed = str(add_company.lands_at(short) or "").strip()
    except Exception as exc:                    # noqa: BLE001 - a refusal is an answer
        words = privacy.redact(" ".join(str(exc).split()))[:120]
        if verify_boards.transient(exc):
            return None, (f"following one of its postings ({short}) to the board's own "
                          f"address failed on the day: {words}"), "transient"
        return None, f"following one of its postings ({short}) to the board failed: {words}", \
            "hold"
    m = _WORKABLE_PAGE.fullmatch(landed.split("?", 1)[0].split("#", 1)[0].rstrip("/"))
    slug = m.group(1) if m else ""
    if not m or m.group(2) != code or slug.isdigit():
        return None, (f"one of its postings opens at {landed[:120] or 'no address'}, which "
                      f"names no board"), "hold"
    ok, detail, under_slug, _at = read(slug)
    if not ok:
        if verify_boards.said_transient(detail):
            return None, (f"workable/{slug}, where its postings open, did not read on the "
                          f"day: {detail}"), "transient"
        return None, f"workable/{slug}, where its postings open, did not read: {detail}", "hold"
    if urls != sorted(str(r.get("url") or "").strip() for r in under_slug):
        return None, (f"workable/{slug}, where one of its postings opens, does not list the "
                      f"same postings as account {number}"), "hold"
    return slug, f"its postings open under apply.workable.com/{slug}", "found"


def named_by_number(results: dict, ctx: dict) -> None:
    """Give every Workable board the finder wrote as a number its slug.

    Done to the finder's results BEFORE anything is keyed, so that the board
    has its slug's key everywhere after; a resolved board also keeps its
    number (`account`), and board_keys() compares it under both, because a
    record, a refusal or a waiting row may hold the same account by number.
    A company a person already answered about is not asked: out of scope, a
    board already set, or ANY refusal on file in either store (the same
    cheap questions `consider` asks first - never read a board to propose it
    again); a refused company's numbers are marked `declined`, and consider
    skips it as refused. Where the slug cannot be found the number stays,
    marked with why: `no_address` (a follow made and answered: consider holds
    it), `follow_failed` (failed on the day: consider skips it and the next
    plan asks again), `too_big` (a giant: nothing was followed, and consider
    skips it) or `unread` (the board did not read under its number, so
    nothing was followed: consider skips it with that read's error). "Could
    not be found from it" is said only of the first.
    """
    found = ctx.setdefault("slugs", {})
    for cid in sorted(results):
        c = ctx["by_id"].get(cid)
        if c is None or c.get("out_of_scope") \
                or (c.get("ats") or {}).get("type") not in WAITING:
            continue
        if ctx["refusals"].get(cid):
            # NOT ASKED, AND SAID SO. consider skips such a company as
            # refused: nothing is read, probed or filed under a number nobody
            # followed, and no row says "could not be found" of a follow that
            # was never made (second review, 2026-11-19)
            for cand in results[cid].get("candidates") or []:
                if numbered(cand.get("type"), cand.get("ref")):
                    cand["declined"] = "refused"
            continue
        for cand in results[cid].get("candidates") or []:
            if not numbered(cand.get("type"), cand.get("ref")):
                continue
            number = _number(cand["ref"])
            if number not in found:
                found[number] = workable_slug(number, ctx)
            slug, how, kind = found[number]
            if slug:
                cand["ref"], cand["account"] = slug, number
            elif kind == "transient":
                cand["follow_failed"] = how
            elif kind == "giant":
                cand["too_big"] = how
            elif kind == "unread":
                cand["unread"] = how
            else:
                cand["no_address"] = how


# ------------------------------------- a Paylocity posting, asked for its board
#
# OWNER, 2026-11-23. Asked "Ten companies link single Paylocity job postings on
# their sites instead of their board. Should 'their site links a posting, and
# that posting's page names exactly one board' count as check 1 (their own site
# points to the board)?", he answered "Yes, count it". find_site_boards writes
# such a link as a candidate of its own type (POSTING), its ref the posting's
# own address; the plan asks the posting's page which board it names, and the
# board it names is then the find, held to everything a Paylocity find is held
# to - check 2 first of all. Check 2 is unchanged.

POSTING = board_proposals.POSTING_TYPE
POSTING_HOST = "recruiting.paylocity.com"
# Posting pages asked for one company. A closed posting (Job Not Found, a 404
# or a 410, a page naming no board) says nothing about the board, so the next
# posting their site links is asked - this many at most, and then the find is
# not a board.
POSTING_TRIES = 3
_POSTING_ADDRESS = re.compile(r"https://recruiting\.paylocity\.com/recruiting/jobs/details/"
                              r"[0-9]{1,12}(?:/[A-Za-z0-9_.~%-]{1,200}){0,2}", re.I)
# a board's address on the posting's own page written without its host - the
# page's "View All Jobs" link is /Recruiting/Jobs/All/<uuid> - is an address on
# that same host
_POSTING_RELATIVE = re.compile(r"(?<![A-Za-z0-9.:/_~%-])(/recruiting/jobs/(?:all|list)/"
                               r"[^\s\"'<>?#]{1,300})", re.I)
_JOB_NOT_FOUND = re.compile(r"\bjob\s+not\s+found\b", re.I)
# what check 1 quotes when it is a posting (apply asks a row that quotes one
# for what the plan recorded of its page), and the posting's id in it
_QUOTES_A_POSTING = re.compile(r"recruiting\.paylocity\.com/recruiting/jobs/details/", re.I)
_POSTING_ID = re.compile(r"recruiting\.paylocity\.com/recruiting/jobs/details/([0-9]{1,12})", re.I)


def posting_address(ref) -> str | None:
    """`ref` when it is a Paylocity posting's own address as the finder writes
    one - https, recruiting.paylocity.com, /recruiting/jobs/Details/<id> and at
    most its tenant's and its title's segments, no query - else None. Nothing
    else is ever asked as a posting."""
    v = ref.strip() if isinstance(ref, str) else ""
    return v if v and _POSTING_ADDRESS.fullmatch(v) else None


def posting_id(ref) -> str | None:
    """The id of the Paylocity posting at `ref` (a posting_address), as its
    address writes it, or None. PAYLOCITY SERVES A POSTING BY ITS ID ALONE, so
    .../Details/8201/<Tenant>/<Title> and .../Details/8201 are one posting:
    asked once, and counted once (review of the posting change, 2026-11-23:
    the two spellings were asked twice, spent two of a company's three tries,
    and were said as two postings)."""
    address = posting_address(ref)
    m = _POSTING_ID.search(address) if address else None
    return m.group(1) if m else None


def posting_boards_in(page: str) -> tuple[list, list]:
    """(the boards a Paylocity posting's page names - ONE address each, in the
    order the page first names them - every board address it names).

    The addresses are found by the finder's own Paylocity pattern and written
    in its spelling (find_site_boards.find_refs: one form for a board, however
    a page wrote it), outside the page's comments, an address without its host
    read as one on Paylocity's. One board is every address paylocity_relation
    calls the same - the page's breadcrumb /All/<uuid>/<Tenant> and its "View
    All Jobs" /All/<uuid> are one, as the finder folds a /List/ frame into the
    /All/ address it lands on - and it is named by the fullest of them: an
    /All/ id with the tenant's name, then an /All/ id, then a /List/ one. Two
    ids of one kind that differ are two boards, whatever names follow them
    (LeoTech's postings name "LeoTech" and "LeoTech Engineering Career Page")."""
    import find_site_boards as fsb
    body, scripts = fsb._apart(page or "")
    text = fsb.soften(body + "\n" + "\n".join(scripts))
    text = _POSTING_RELATIVE.sub(lambda m: f"https://{POSTING_HOST}{m.group(1)}", text)
    named = list(dict.fromkeys(ref for _s, _e, kind, ref, _k in fsb.find_refs(text)[0]
                               if kind == "paylocity" and isinstance(ref, str)))
    groups: list[list] = []
    for ref in named:
        into = next((g for g in groups
                     if board_proposals.paylocity_relation([ref], g) == "same"), None)
        if into is None:
            groups.append([ref])
        else:
            into.append(ref)

    def fullest(ref):
        all_id, _list_id, tenant = board_proposals.paylocity_ids(ref)
        return (0 if all_id else 1, 0 if tenant else 1)
    return [min(g, key=lambda r: (fullest(r), g.index(r))) for g in groups], named


def posting_says(url) -> dict:
    """What one Paylocity posting's own page says of its board:
    {boards, named, closed, failed, transient, how}.

      boards     the boards its page names, one address each (posting_boards_in)
      named      every board address its page names
      closed     why the page is no answer about a board, or None: Paylocity
                 answers "Job Not Found" (it sends a closed posting there), a
                 404 or a 410, or the page names no board
      failed     None when the page was read; else verify_boards' word for why
                 not (refused | gone | unreadable) - an "unreadable" that is
                 not of the day (a 400, a redirect off the host, an answer in
                 a shape nobody knows) is neither closed nor transient
      transient  True only for a failure of the day (verify_boards.transient)
      how        what the page said, in words

    ASKED AS EVERY BOARD'S PAGE IS (verify_boards._board_page: robots.txt at
    every hop, never a hop off the host asked - refused before that host is
    asked anything - and paced at the host gate), and only at a posting's own
    address on recruiting.paylocity.com (posting_address): anything else is
    refused here, unasked. NEVER RAISES."""
    out = {"boards": [], "named": [], "closed": None, "failed": None, "transient": False,
           "how": ""}
    address = posting_address(url)
    if not address:
        out.update(failed="refused",
                   how=f"{str(url)[:160]} is not a posting's own address on {POSTING_HOST}, "
                       f"so it was not asked")
        return out
    import find_site_boards as fsb
    try:
        page = verify_boards._board_page(address)
    except Exception as exc:                    # noqa: BLE001 - a refusal is an answer
        kind, words = verify_boards._failure(exc)
        out.update(failed=kind, how=privacy.redact(words), transient=verify_boards.transient(exc))
        if kind == "gone":
            out["closed"] = f"the posting is gone ({out['how']})"
        return out
    out["boards"], out["named"] = posting_boards_in(page)
    if _JOB_NOT_FOUND.search(fsb._inside(page, "title") or ""):
        # where Paylocity sends a posting that has closed: whatever it links
        # is no answer about this posting's board
        out.update(boards=[], named=[], closed='Paylocity answers "Job Not Found": the '
                                                'posting has closed')
    elif not out["boards"]:
        out["closed"] = "the posting's page names no board"
    out["how"] = out["closed"] or (
        f"the posting's page names {many(len(out['boards']), 'board')}: "
        + " and ".join(show("paylocity", b) for b in out["boards"][:4]))
    return out


def _one_board(a, b) -> bool:
    """Are the Paylocity board addresses `a` and `b` one board: an id of one
    kind that agrees and none that disagrees (paylocity_relation "same",
    paylocity_ids_agree)? A tenant's name alone is never one board."""
    return isinstance(a, str) and isinstance(b, str) \
        and board_proposals.paylocity_relation([a], [b]) == "same" \
        and board_proposals.paylocity_ids_agree([a], [b])


def _site_names_it(entry: dict, board: str) -> bool:
    """Does the company's own site name this Paylocity board itself - a
    candidate of the finder's, not one a posting's page gave, whose ids agree
    with it? Then that sighting is check 1, and the posting adds no second."""
    return any(isinstance(c, dict) and c.get("type") == "paylocity" and not c.get("posting")
               and _one_board(board, c.get("ref"))
               for c in entry.get("candidates") or [])


def resolved_by_posting(results: dict, ctx: dict) -> None:
    """Give every company whose own site links Paylocity postings the board
    the posting's page names, BEFORE anything is keyed - as named_by_number
    gives a Workable number its slug - so that from here on the board is a
    Paylocity find like any other: its holders, twins, refusals, the owner's
    holds under any id, its waiting rows, the pages the plan asks, check 2.

    Each posting row the finder wrote (type POSTING) is asked in the finder's
    order, once per posting ID in the run however its address is spelled
    (posting_id; ctx["posting_ids"], whichever company linked it - and
    ctx["postings"] keeps the answer under every spelling it was linked by),
    at most POSTING_TRIES postings per company, and marked with what its
    page said: `posting_named` (it named a board: the NEXT IS ASKED TOO),
    `posting_none` (closed: "Job Not Found", a 404 or a 410, or naming no
    board - the next is asked), `posting_unread` (it could not be read, and
    not on the day: a 400, a redirect off Paylocity's host, an answer in a
    shape nobody knows - the next is asked), `posting_failed` (a failure of
    the day: consider skips the company, and the next plan asks again),
    `posting_refused` (robots.txt, a 401 or 403: the asking stops - a
    refusal is not asked twice), `posting_unasked`, or
    `posting_off` (not a posting's own address on recruiting.paylocity.com:
    refused unasked). For a page naming boards, one
    Paylocity candidate per board is ADDED, in the posting's own sighting
    (its page, element, saw, times, hop) and marked with the posting
    (`posting`) and every board its page named (`posting_boards`): one board
    is the find, two or more are held (consider). A board their site names
    itself by an id that agrees gets none: that sighting is check 1 already;
    nor does a board an earlier posting of theirs named by an id that agrees:
    that posting's sighting is.

    THE ASKING GOES ON AFTER A POSTING HAS NAMED A BOARD (blind review of the
    Apply change, 2026-11-24). It used to stop there, so a careers page
    linking its own posting and another account's was wired on the first
    one's board, the second never asked - and once a posting's own Apply link
    was no longer a doubt, that reached pages linking each posting's Apply
    form too. Two postings whose pages name different boards are two boards
    on one site: held (consider), both named with the postings that named
    them. A closed posting counts against no other, as before; where every
    posting asked that names a board names the same one, it is wired as
    before. No request beyond POSTING_TRIES a company, none twice to one
    posting, and robots.txt at every hop, as before.

    A PAGE THAT COULD NOT BE READ IS NO CLOSED POSTING (blind review of the
    asking-on change, 2026-11-24). It was marked `posting_none`, which counts
    against nothing where a posting named a board, so a careers page linking
    its own posting and a second one whose page led off Paylocity's host, or
    answered 400, was wired on the first one's board - while a refusal in the
    same place was held. Which board that posting is on is no more known than
    a refused one's: `posting_unread`, a doubt beside any board (consider),
    and SKIP unreadable where nothing names one (posting_skip). The asking
    goes on after it, as before.

    A company a person already answered about is not asked, as for a number:
    out of scope or on a board (consider says so), or with ANY refusal on file
    in either store - its postings are marked `declined`: whether a posting's
    board is the one refused is not looked at. Where nothing else on their site
    names a board, consider skips it as refused (posting_skip); beside a board
    of their own, that board is read and held as any board beside a refusal
    is, and the postings are said as not asked."""
    said_of = ctx.setdefault("postings", {})        # by the address as linked
    asked_of = ctx.setdefault("posting_ids", {})    # by the posting's id: asked once
    for cid in sorted(results):
        entry = results[cid]
        rows = [r for r in entry.get("candidates") or []
                if isinstance(r, dict) and r.get("type") == POSTING]
        if not rows:
            continue
        c = ctx["by_id"].get(cid)
        if c is None or c.get("out_of_scope") \
                or (c.get("ats") or {}).get("type") not in WAITING:
            continue
        if ctx["refusals"].get(cid):
            for r in rows:
                r["declined"] = "refused"
            continue
        tried, stop, added = [], None, []
        for r in rows:
            address = posting_address(r.get("ref"))
            if not address:
                r["posting_off"] = (f"not a posting's own address on {POSTING_HOST}, so it was "
                                    f"not asked")
                continue
            pid = posting_id(address)
            if stop or (pid not in tried and len(tried) >= POSTING_TRIES):
                r["posting_unasked"] = stop or (f"not asked: {many(POSTING_TRIES, 'posting')} "
                                                f"of theirs were asked first")
                continue
            if pid not in tried:
                tried.append(pid)
            if pid not in asked_of:
                asked_of[pid] = posting_says(address)
            s = said_of[address] = asked_of[pid]
            if s["boards"]:
                r["posting_named"] = list(s["boards"])
                for board in s["boards"]:
                    if _site_names_it(entry, board) or any(_one_board(board, a) for a in added):
                        continue
                    added.append(board)
                    entry["candidates"].append({
                        "type": "paylocity", "ref": board, "element": r.get("element"),
                        "saw": r.get("saw"), "times": r.get("times"), "page": r.get("page"),
                        "hop": r.get("hop"), "mode": r.get("mode"),
                        "posting": address, "posting_boards": list(s["boards"])})
                # NO STOP: the next posting their site links is asked too, so a
                # second account's posting beside their own is seen (above)
            elif s["transient"]:
                r["posting_failed"] = s["how"]
                stop = "not asked: an earlier posting's page failed on the day"
            elif s["failed"] == "refused":
                r["posting_refused"] = s["how"]
                stop = ("not asked: an earlier posting's page refused, and a refusal is not "
                        "asked twice")
            elif s["closed"]:
                r["posting_none"] = s["closed"]
            else:
                # could not be read, and not on the day: NOT CLOSED (above) -
                # which board it is on is not known; the next is asked
                r["posting_unread"] = s["how"] or "its page could not be read"


def postings_of(entry: dict) -> list:
    """The posting rows the finder wrote for a company (type POSTING), with
    what resolved_by_posting marked on them."""
    return [r for r in entry.get("candidates") or []
            if isinstance(r, dict) and r.get("type") == POSTING]


def _posting_key(r: dict) -> tuple:
    """One posting, however often and however spelled their site links it: its
    id (posting_id), or the row's ref where it is no posting's own address."""
    pid = posting_id(r.get("ref"))
    return ("id", pid) if pid else ("ref", str(r.get("ref")))


def _postings_linked(rows: list) -> int:
    """How many postings these rows are: one posting seen twice (a page the
    finder read twice, one link in two elements, or its id under two spellings
    of its address) is one."""
    return len({_posting_key(r) for r in rows})


# what marks a posting row as one whose page this plan asked (resolved_by_posting)
_ASKED_MARKS = ("posting_named", "posting_none", "posting_unread", "posting_failed",
                "posting_refused")


def postings_asked(rows: list) -> list:
    """Every posting whose page was asked for this company, once each (its
    id), as their site first linked it - a posting's own address."""
    first: dict = {}
    for r in rows:
        if any(r.get(m) for m in _ASKED_MARKS) and posting_address(r.get("ref")):
            first.setdefault(_posting_key(r), posting_address(r.get("ref")))
    return list(first.values())


def posting_answers(rows: list) -> list:
    """[(posting, [the boards its page named])] for every posting of theirs
    whose page named a board, once each, as their site first linked it."""
    first: dict = {}
    for r in rows:
        if r.get("posting_named") and posting_address(r.get("ref")):
            first.setdefault(_posting_key(r), (posting_address(r.get("ref")),
                                               list(r["posting_named"])))
    return list(first.values())


def boards_apart(named: list) -> list:
    """The distinct boards among these Paylocity addresses, in order: one
    board is every address `_one_board` calls one."""
    out: list = []
    for b in named:
        if not any(_one_board(b, o) for o in out):
            out.append(b)
    return out


def posting_asks(rows: list) -> str:
    """How many of the Paylocity postings their site links were asked, in
    words, and - where the tries left some unasked - that they were not, as
    the SKIP says it; "" where none was asked."""
    asked = {_posting_key(r) for r in rows if any(r.get(m) for m in _ASKED_MARKS)}
    if not asked:
        return ""
    unasked = len({_posting_key(r) for r in rows if r.get("posting_unasked")} - asked)
    return (f"{many(len(asked), 'Paylocity posting')} their site links "
            f"{'was' if len(asked) == 1 else 'were'} asked which board its page names"
            + (f", and {unasked} more of theirs were not asked (at most {POSTING_TRIES} are)"
               if unasked else ""))


def _posting_list(rows: list, field: str, n: int = 3) -> str:
    """'<posting> (<what its page said>); ...' for the rows marked `field`,
    each posting once (the first spelling of it their site linked)."""
    first: dict = {}
    for r in rows:
        if r.get(field):
            first.setdefault(_posting_key(r), r)
    picked = list(first.values())
    out = "; ".join(f"{str(r.get('ref'))[:160]} ({str(r[field])[:160]})" for r in picked[:n])
    return out + (f"; and {len(picked) - n} more" if len(picked) > n else "")


def posting_skip(base: dict, c: dict, rows: list, ctx: dict, unusable=()) -> dict:
    """The SKIP for a company whose own site names no board this door can
    use, only Paylocity postings that named none: said for what each posting's
    page said, and never a zero - a closed posting is no answer about a board.

    A BOARD THEIR SITE NAMES IN A SHAPE NO READER TAKES (`unusable`,
    boards_named) is no "no board" (review of the posting change, 2026-11-23:
    beside a closed posting it was SKIP no-board, and the reference was
    listed nowhere): every SKIP here names it, and where the postings gave
    no board the SKIP is `unusable`, listed so somebody looks at the
    reference, as it is with no posting beside it (consider)."""
    also = ("; their site also names a board this door cannot use ("
            + "; ".join(unusable[:3]) + ")") if unusable else ""

    def skip(kind, why, **more):
        return _skip(base, kind, why + also, **more)
    scope = c.get("out_of_scope")
    if scope:
        on = scope.get("on") if isinstance(scope, dict) else None
        return skip("out-of-scope",
                    f"a person ruled {base['name']} out of the board"
                    + (f" on {on}" if on else "") + "; it is not probed or proposed, and its "
                    f"site's Paylocity postings were not asked")
    was = c.get("ats") or {}
    if was.get("type") not in WAITING:
        return skip("not-waiting",
                    f"already reads from {show(was.get('type'), was.get('ref'))}; this door "
                    f"never overrules a board somebody already set, and its site's Paylocity "
                    f"postings were not asked")
    if any(r.get("declined") for r in rows):
        return skip("refused", _declined_words(base["id"], rows, ctx))
    if any(r.get("posting_failed") for r in rows):
        how = next(r["posting_failed"] for r in rows if r.get("posting_failed"))
        return skip("unreadable",
                    f"their site links a Paylocity posting, and asking the posting's page which "
                    f"board it names failed on the day ({_posting_list(rows, 'posting_failed')}); "
                    f"it is asked again on the next plan, and a failure on the day is not a "
                    f"doubt to file", error=how)
    if any(r.get("posting_refused") for r in rows):
        how = next(r["posting_refused"] for r in rows if r.get("posting_refused"))
        return skip("unreadable",
                    f"their site links a Paylocity posting, and its page refused "
                    f"({_posting_list(rows, 'posting_refused')}); a refusal is not asked "
                    f"again in this run, and which board the posting is on is not known",
                    error=how)
    if any(r.get("posting_unread") for r in rows):
        # A PAGE THAT COULD NOT BE READ IS NO CLOSED POSTING (resolved_by_posting):
        # which board the posting is on is not known, so the find is never
        # said to be "not a board" on it
        how = next(r["posting_unread"] for r in rows if r.get("posting_unread"))
        unasked = _postings_linked([r for r in rows if r.get("posting_unasked")])
        return skip("unreadable",
                    f"their site links a Paylocity posting, and its page could not be read "
                    f"({_posting_list(rows, 'posting_unread')}); which board the posting is "
                    f"on is not known, and a page that does not read is no closed posting"
                    + (f"; no other posting's page that was asked gives a board "
                       f"({_posting_list(rows, 'posting_none')})"
                       if any(r.get("posting_none") for r in rows) else "")
                    + (f"; {unasked} more of theirs were not asked (at most {POSTING_TRIES} "
                       f"are)" if unasked else ""), error=how)
    if any(r.get("posting_none") for r in rows):
        unasked = _postings_linked([r for r in rows if r.get("posting_unasked")])
        asked = (f"no posting's page that was asked gives {'a board' if unusable else 'one'} "
                 f"({_posting_list(rows, 'posting_none')})"
                 + (f", and {unasked} more of theirs were not asked (at most "
                    f"{POSTING_TRIES} are)" if unasked else ""))
        if unusable:
            return _skip(base, "unusable",
                         "their site named a board, and the finder's reference cannot be used: "
                         + "; ".join(unusable[:3]) + f"; it also links "
                         f"{many(_postings_linked(rows), 'Paylocity posting')}, and {asked}")
        return _skip(base, "no-board",
                     f"their site links {many(_postings_linked(rows), 'Paylocity posting')} "
                     f"and no board, and {asked}: the find is not a board - which says nothing "
                     f"about whether they have one")
    return skip("unusable",
                f"their site links {many(_postings_linked(rows), 'Paylocity posting')}, and "
                f"none was asked: "
                + (_posting_list(rows, "posting_off") or "the plan did not reach them"))


def _declined_words(cid: str, rows: list, ctx: dict) -> str:
    """Why a refused company's postings were not asked, in refused_first's words."""
    r = (ctx["refusals"].get(cid) or [{}])[0]
    return (f"refused earlier in {r.get('store') or '?'}: {r.get('by') or '?'} on "
            f"{r.get('on') or '?'}" + (f" - {r['why']}" if r.get("why") else "")
            + f". Their site links {many(_postings_linked(rows), 'Paylocity posting')}, and no "
            f"posting's page was asked which board it names - a company somebody said no to is "
            f"not asked of anybody; the board refused then was {r.get('board') or 'not recorded'} "
            f"- tell the owner")


# --------------------------------------- a Paylocity board known by two ids

def compared(results: dict, ctx: dict):
    """(company id, record, first board, the spelling quoted) of every
    company whose first board is a Paylocity board consider compares with
    what is on file: a company on file, in scope and waiting for a board,
    whose board consider does not skip unread as refused (refused_first, the
    question consider asks). The one filter the pages the plan asks for a
    find's sake go by - the find's own (addressed_by_page) and a record's
    (records_by_page): a board consider never compares is no reason to ask
    anybody anything (eighth blind review, 2026-11-22: a record's page was
    asked for a company out of scope, on a board, refused, or for a second
    board on its site)."""
    for cid in sorted(results):
        c = ctx["by_id"].get(cid)
        if c is None or c.get("out_of_scope") \
                or (c.get("ats") or {}).get("type") not in WAITING:
            continue
        boards, _unusable = boards_named(results[cid])
        if not boards or boards[0]["type"] != "paylocity":
            continue
        board = boards[0]
        seen, _own = best_seen(board, c.get("website") or "", results[cid].get("pages") or [])
        if refused_first(cid, c, "paylocity", seen["ref"], board_keys(board, ctx), board,
                         ctx)["skip"]:
            continue                    # consider skips it unread: so is it here
        yield cid, c, board, seen


def addressed_by_page(results: dict, ctx: dict) -> None:
    """Give every Paylocity board a site names without its /jobs/All/ id or
    its tenant's name the /jobs/All/ address its own page states (`page_ref`),
    or say what the page said instead (`page_said`: "nothing", or
    "failed: <how>").

    ONE BOARD, TWO IDS, AND ITS ADDRESS CANNOT ALWAYS TIE THEM (fifth blind
    review, 2026-11-22). /jobs/List/<n> and /jobs/All/<uuid> name one board,
    and only the tenant's name after either ties them (also_keys). Celona's
    record on file reads .../All/<uuid> with no name after it, so a
    /List/<n>/Celona-Inc find met nothing of it and was wired to a second
    record, every posting listed twice. The board's own page states its /All/
    address (verify_boards' `address`, og:url), and the identity probe reads
    that page anyway: so it is asked here, BEFORE anything is keyed - after
    the live read, as consider asks them, once per spelling, both kept
    (ctx["read"], ctx["said"]) where consider finds them, and never of a
    board that does not read or is a giant - and a board whose page states
    its address is known by it for the rest of the run (holders, twins,
    refusals, the owner's holds, waiting rows; `page_ref` on the row for
    apply) and put on file nowhere: the worklist alone carries it to apply,
    so neither the note of a record the door wires nor a row it files says it
    (note_for, queue_rows; review 10's repair, 2026-11-23). Done to the
    finder's results, as named_by_number is.

    ASKED OF EVERY BOARD CONSIDER WOULD READ, AND OF NO OTHER: a company on
    file, in scope and waiting for a board, whose first board is a Paylocity
    board that consider does not skip unread as refused (refused_first, the
    question consider asks - not "any refusal on file", which lost the tie to
    a board refused at the address its own page states: sixth blind review,
    2026-11-22), named without an /All/ id or without a tenant's name.
    """
    for cid, _c, board, seen in compared(results, ctx):
        refs = board_refs_of(board)
        if any(board_proposals.paylocity_ids(r)[0] for r in refs) \
                and board_proposals.paylocity_tenants(refs):
            continue                    # its /All/ id and its tenant's name are known
        exact = spelling("paylocity", seen["ref"])
        # IN consider's ORDER: the live read first, kept where consider finds
        # it, and a board that does not read or is a giant is not asked whose
        # it is - there or here
        if exact not in ctx["read"]:
            ctx["read"][exact] = (*add_company.read_board({"type": "paylocity",
                                                           "ref": seen["ref"]}), admin.now())
        ok, _detail, read, _at = ctx["read"][exact]
        if not ok or len(read) >= GIANT:
            continue
        if exact not in ctx["said"]:
            ctx["said"][exact] = verify_boards.board_says("paylocity", seen["ref"])
        said = ctx["said"][exact]
        address = board_proposals.paylocity_address(said.get("address"))
        mark = ({"page_ref": address} if address else
                {"page_said": f"failed: {str(said.get('how') or said.get('failed'))}"}
                if said.get("failed") else
                # stated in a form the door does not keep: said so, never
                # "did not state" (seventh blind review, 2026-11-22)
                {"page_said": f"unkept: {str(said.get('address'))[:200]}"}
                if said.get("address") else {"page_said": "nothing"})
        for cand in results[cid].get("candidates") or []:
            if cand.get("type") == "paylocity" and isinstance(cand.get("ref"), str) \
                    and board_key("paylocity", cand["ref"]) == board["key"]:
                cand.update(mark)


def holds_by_page(ctx: dict, finds: list) -> dict:
    """Ask the board of each Paylocity hold of the owner's (held_boards'
    `paylocity`: a refusal, a reader's doubt, a door-filed row, a pending
    proposal) with no /All/ id that a find consider compares cannot be
    compared with, once per spelling, for the /All/ address its own page
    states, and compare by it for the rest of the run: every hold of that
    spelling is known by it, whichever hold it was asked for (`refs`;
    `page_stated`, and `refs_on_file` without it, for the rows that lean on
    it). {exact spelling: what the page said} (page_answer), also kept in
    ctx["hold_said"] for the words.

    ONE HOLD AT A BARE /List/ ADDRESS HELD EVERY BOARD FOUND AT AN /All/ ONE
    (eighth blind review, 2026-11-22): a door-filed row whose page stated
    nothing, refused at the desk, was "cannot be compared" with every /All/
    find of every company, in all three doors, for as long as the refusal
    stood - forever - and nothing asked the held board's own page. It is the
    twin of records_by_page: asked only for a find consider compares, of
    another company than the hold's (a company's own holds are its own), and
    the answer goes to apply as the row's `leans_on`. Where the page states
    nothing the hold stands, and the words say how it clears. A hold is never
    dropped: an /All/ address its page states only shows which board it is.
    (Asked after the pre-pass, so a board the pre-pass read can still meet a
    hold its page shows to be it - and is held or skipped then, never wired.)
    """
    said_of = ctx.setdefault("hold_said", {})
    holds = (ctx.get("held_boards") or {}).get("paylocity") or []
    for h in holds:
        refs = _held_refs(h)
        if not isinstance(h.get("ref"), str) \
                or any(board_proposals.paylocity_ids(r)[0] for r in refs) \
                or not any(board_proposals.paylocity_relation(f_refs, refs) == "unknown"
                           for cid_, f_refs in finds if cid_ != h["id"]):
            continue
        exact = spelling("paylocity", h["ref"])
        # A HOLD OF A COMPANY A PERSON RULED OUT OF SCOPE IS NOT ASKED, as its
        # record is not (records_by_page): such a company is not probed at all,
        # and the hold stands, said as not asked (blind review of the eighth
        # review's fixes, 2026-11-22: the hold's page was asked, its record's not)
        # - and never in place of what that page said when another company's
        # hold of the very same spelling asked it (setdefault)
        if ((ctx.get("by_id") or {}).get(h["id"]) or {}).get("out_of_scope"):
            said_of.setdefault(exact, "out of scope")
            continue
        if exact not in ctx["said"]:
            ctx["said"][exact] = verify_boards.board_says("paylocity", h["ref"])
        said_of[exact] = page_answer(ctx["said"][exact])
    # WHAT A HELD BOARD'S PAGE STATED IS TRUE OF THAT BOARD, WHOSEVER HOLD ASKED
    # IT (review 9, 2026-11-23). The page is asked once per spelling, and every
    # hold of that spelling is known by its answer - a hold of a company ruled
    # out of scope too, which asks nothing itself: the out-of-scope hold of a
    # bare /List/ board another company's hold asked kept holding a find its page
    # shows to be another board, "cannot be shown" though the plan's own read
    # showed it. Added to the addresses it is on file by, never in their place.
    for h in holds:
        if not isinstance(h.get("ref"), str):
            continue
        refs = _held_refs(h)
        exact = spelling("paylocity", h["ref"])
        if said_of.get(exact) != "stated" or h.get("page_stated") \
                or any(board_proposals.paylocity_ids(r)[0] for r in refs):
            continue
        address = board_proposals.paylocity_address(ctx["said"][exact]["address"])
        h.update(refs_on_file=refs, page_stated=address,
                 refs=list(dict.fromkeys([*refs, address])))
    return said_of


def _held_page_words(said) -> str:
    """What a held board's own page said of its /All/ address where this
    plan asked it (holds_by_page), and how the hold stops holding the boards
    it cannot be compared with - in words true of the run."""
    if not said or said == "stated":
        return ""
    if said == "out of scope":
        return ("; the held board's own page was not asked: a person ruled its company out of "
                "the board, and a company ruled out is not probed, so nothing on file compares "
                "the two: his ruling on this row settles this board")
    rest = str(said).split(":", 1)[1].strip() if ":" in str(said) else ""
    what = ("did not state its /jobs/All/ address" if said == "nothing" else
            f"could not be read for its /jobs/All/ address ({rest[:160]})"
            if str(said).startswith(("failed:", "transient:")) else
            f"states its /jobs/All/ address in a form this door does not keep ({rest[:200]})")
    return (f"; the held board's own page, asked by this plan, {what}, so nothing on file "
            f"compares the two: every plan that finds such a board asks that page again, and "
            f"until it states its address his ruling on this row settles this board")


def page_answer(said: dict) -> str:
    """What a Paylocity board's own page said of its /All/ address when the
    plan asked it (verify_boards.board_says), in the words the rows go by:
    "stated"; "transient: <how>", a failure of the day - the find it was asked
    for is SKIPped and asked again, never filed (consider); "failed: <how>";
    "unkept: <address>", stated in a form the door does not keep - never "did
    not state" (eighth blind review, 2026-11-22: a 503 was held and filed,
    and an address with a query after it read as stated, or as nothing);
    or "nothing"."""
    if board_proposals.paylocity_address(said.get("address")):
        return "stated"
    how = str(said.get("how") or said.get("failed") or "the request failed")
    if said.get("transient") is True:
        return f"transient: {how}"
    if said.get("failed"):
        return f"failed: {how}"
    if said.get("address"):
        return f"unkept: {str(said.get('address'))[:200]}"
    return "nothing"


def records_by_page(ctx: dict, finds: list) -> dict:
    """Ask the board of each Paylocity record on file that a find of this run
    cannot be compared with, once, for the /All/ address its own page states,
    and compare by it for the rest of the run. {record id: {ref, address}} for
    the pages that stated one; what each page said is kept in
    ctx["record_said"] for the words. `finds` are [(company id, every
    address)] of the boards consider compares (compared), and only for one of
    them is a page asked: not for a company out of scope or on a board, a
    board skipped unread as refused, or a second board on a site, and never
    the board of a record a person ruled out of scope - such a company is
    not probed at all (consider), and its record is said as not asked
    (eighth blind review, 2026-11-22).

    ONE BARE /List/ RECORD HELD EVERY LATER /All/ FIND (seventh blind review,
    2026-11-22). A record read at a bare /List/<n> address - an accepted row
    whose page stated nothing, a board set by hand - has no /All/ id and no
    tenant's name, so every Paylocity board found at an /All/ address, for any
    company, was "cannot be compared" with it, and nothing the door asked
    could clear it. Its own page states its /All/ address, as a found board's
    does (addressed_by_page), so the plan asks it - one read of a board the
    crawl reads every night, through the probe and its manners, only of a
    record with no /All/ id that some find of this run cannot be compared
    with - and the worklist carries the answer to apply: `page_addresses`
    records what the page stated, and a WIRE row compared by it names it
    (`leans_on`, leans_of); apply leans on it for that row alone, while the
    record still reads that board, and prints it in the look. Where the page
    states nothing, the row names the record and says how he clears it."""
    out, said_of = {}, ctx.setdefault("record_said", {})
    if not finds:
        return out
    recs = []
    for o, o_refs in ctx.get("paylocity_records") or []:
        ref = (o.get("ats") or {}).get("ref")
        if not any(board_proposals.paylocity_ids(r)[0] for r in o_refs) and any(
                board_proposals.paylocity_relation(f_refs, o_refs) == "unknown"
                for cid_, f_refs in finds if cid_ != o["id"]):
            if o.get("out_of_scope"):
                said_of[o["id"]] = "out of scope"       # not probed, as consider
                recs.append((o, o_refs))
                continue
            exact = spelling("paylocity", ref)
            if exact not in ctx["said"]:
                ctx["said"][exact] = verify_boards.board_says("paylocity", ref)
            said = ctx["said"][exact]
            address = board_proposals.paylocity_address(said.get("address"))
            if address:
                out[o["id"]] = {"ref": ref, "address": address}
                o_refs = list(dict.fromkeys([*o_refs, address]))
                said_of[o["id"]] = "stated"
            else:
                said_of[o["id"]] = page_answer(said)
        recs.append((o, o_refs))
    # WHAT A BOARD'S PAGE STATED IS TRUE OF THAT BOARD, WHOSEVER RECORD ASKED
    # IT (review 10, 2026-11-23, the record-side twin of review 9's finding 6,
    # which holds_by_page answers for the holds): a record ruled out of scope
    # is not probed, and where another record of the very same spelling had
    # its page asked by this plan, its answer is its answer too - it asks
    # nothing more. Said "not asked", R Co's record of a bare /List/ board S
    # Co's record asked kept holding a find the page showed to be another
    # board. Added to the addresses it is on file by, never in their place.
    for i, (o, o_refs) in enumerate(recs):
        exact = spelling("paylocity", (o.get("ats") or {}).get("ref"))
        if said_of.get(o["id"]) != "out of scope" or exact not in ctx["said"]:
            continue
        said = ctx["said"][exact]
        address = board_proposals.paylocity_address(said.get("address"))
        said_of[o["id"]] = "stated" if address else page_answer(said)
        if address:
            out[o["id"]] = {"ref": (o.get("ats") or {}).get("ref"), "address": address}
            recs[i] = (o, list(dict.fromkeys([*o_refs, address])))
    ctx["paylocity_records"] = recs
    return out


def _whole(refs) -> bool:
    """Is a Paylocity board known by an /All/ id and by a tenant's name?"""
    return any(board_proposals.paylocity_ids(r)[0] for r in refs or ()) \
        and bool(board_proposals.paylocity_tenants(refs))


def _clear_words(others: list, record_said: dict | None, refs_of: dict | None = None) -> str:
    """How a record whose Paylocity board nothing compares stops holding
    every later find, and what its own page said where this run asked it.
    A record already known by its whole /All/<uuid>/<Tenant> address is not
    told to be put on file by it (`refs_of`: every address each is known by):
    the board found is the one its addresses leave short."""
    out, short_ = [], False
    for o in others[:3]:
        said = (record_said or {}).get(o["id"])
        asked = ("" if said is None else
                 "; its own page did not state its /jobs/All/ address" if said == "nothing" else
                 f"; its own page could not be read ({said[len('failed:'):].strip()[:120]})"
                 if str(said).startswith("failed:") else
                 f"; its own page could not be read on the day "
                 f"({said[len('transient:'):].strip()[:120]})"
                 if str(said).startswith("transient:") else
                 f"; its own page states its /jobs/All/ address in a form this door does not "
                 f"keep ({said[len('unkept:'):].strip()[:200]})"
                 if str(said).startswith("unkept:") else
                 "; its own page was not asked: a person ruled it out of the board, and a "
                 "company ruled out is not probed" if said == "out of scope" else "")
        out.append(f"{o.get('name') or o['id']}'s board is on file by "
                   f"{short((o.get('ats') or {}).get('ref'))}{asked}")
        short_ = short_ or not _whole((refs_of or {}).get(o["id"])
                                      or [(o.get("ats") or {}).get("ref")])
    return ("; " + "; ".join(out) + (" - put on file by its whole /jobs/All/<uuid>/<Tenant> "
                                     "address, it can be compared with any board found by an "
                                     "/All/ address or by its tenant's name" if short_ else ""))


def _page_words(refs: list, page_said) -> str:
    """What this board's own page said of its /All/ address, where its
    addresses carry no /All/ id: asked and stated nothing, could not be read,
    or was not asked (addressed_by_page's `page_said`). True of the run."""
    if any(board_proposals.paylocity_ids(r)[0] for r in refs):
        return ""
    if page_said == "nothing":
        return ", and this board's own page did not state its /jobs/All/ address"
    if isinstance(page_said, str) and page_said.startswith("unkept:"):
        return (f", and this board's own page states its /jobs/All/ address in a form this "
                f"door does not keep ({page_said[len('unkept:'):].strip()})")
    if isinstance(page_said, str) and page_said.startswith("failed:"):
        return (f", and this board's own page could not be read for its /jobs/All/ address "
                f"({page_said[len('failed:'):].strip()[:160]})")
    return ", and this board's own page was not asked for its /jobs/All/ address"


def relation_words(rl: str, board: str, other: str, refs: list, other_refs: list,
                   page_said=None, held_said=None) -> str:
    """Why a Paylocity board that may be another one on file is held for a
    person, in words true of the two addresses (paylocity_relation's
    "tenant" or "unknown"; `held_said`: what the other board's own page said
    where this plan asked it, holds_by_page)."""
    if rl == "unknown" and held_said:
        return relation_words(rl, board, other, refs, other_refs, page_said) \
            + _held_page_words(held_said)
    if rl == "tenant":
        ts = sorted(board_proposals.paylocity_tenants(refs)
                    & board_proposals.paylocity_tenants(other_refs))
        return (f"{board} and {other} end in one Paylocity tenant's name ({ts[0] if ts else '?'}) "
                f"under two ids of one kind that differ - two boards of one tenant, or one "
                f"the ids do not settle - so whether {board} is that board is not shown")
    if rl == "kinds":
        ts = sorted(board_proposals.paylocity_tenants(refs)
                    & board_proposals.paylocity_tenants(other_refs))
        return (f"{board} and {other} end in one Paylocity tenant's name ({ts[0] if ts else '?'}) "
                f"after ids of the two kinds, /jobs/List/ and /jobs/All/, that nothing on file "
                f"compares{_page_words(refs, page_said)}, so whether {board} is that board - or "
                f"another board of one tenant - is not shown")
    if board_proposals.paylocity_conflict(refs, other_refs):
        return (f"whether {board} is {other} cannot be shown: their ids agree on one kind "
                f"and disagree on the other")
    spelt = board_proposals.paylocity_near_names(refs, other_refs)
    if spelt:
        return (f"whether {board} is {other} cannot be shown: their tenants' names, "
                f"{spelt[0][0]} and {spelt[0][1]}, may be one name written two ways ({SPELT}), "
                + ("under ids of one kind that differ - two boards of one tenant, or one the "
                   "ids do not settle" if board_proposals.paylocity_ids_differ(refs, other_refs)
                   else f"and no id of one kind is on both{_page_words(refs, page_said)}"))
    return (f"whether {board} is {other} cannot be shown: one Paylocity board has a /jobs/List/ "
            f"id and a /jobs/All/ id, tied only by the tenant's name after either, and one of "
            f"the two addresses carries no such name{_page_words(refs, page_said)}")


# how two tenants' names can be one name written two ways (paylocity_near_names)
SPELT = ("the finder keeps a tenant's name only as far as its first character other than a "
         "letter, a digit, _, . or -, so the one may be the other cut short")

# every relation of a Paylocity board to a record on file that holds it for a
# person (record_relation), in the order the words say them - the plan and
# apply hold on the same ones; "same" is said as the board's holder, and only
# "apart" holds nothing
RECORD_HOLDS = ("tenant", "unknown", "spelt", "conflict")


def record_relation(refs: list, o_refs: list) -> str:
    """paylocity_relation of a board and a record on file, with "unknown"
    split: "conflict" where their ids agree on one kind and disagree on the
    other, and "spelt" where no id agrees and the tenants' names may be one
    name written two ways (paylocity_near_names), so the words say that and
    not that nothing compares them."""
    rl = board_proposals.paylocity_relation(refs, o_refs)
    if rl == "unknown" and board_proposals.paylocity_conflict(refs, o_refs):
        return "conflict"
    if rl == "unknown" and board_proposals.paylocity_near_names(refs, o_refs):
        return "spelt"
    return rl


def records_words(rl: str, refs: list, others: list, board: str, page_said=None,
                  record_said: dict | None = None, refs_of: dict | None = None) -> str:
    """What a Paylocity board that records on file may share says, in words
    that name them (`others`: their records; `refs_of`: every address each is
    known by) and, where nothing on file compares the two, say how the owner
    clears it (`record_said`: what each record's own page said where the plan
    asked it, records_by_page)."""
    names = ", ".join(f"{o.get('name') or o['id']} at {short((o.get('ats') or {}).get('ref'))}"
                      for o in others[:3]) + (f" and {len(others) - 3} more"
                                              if len(others) > 3 else "")
    n = f"{many(len(others), 'record')} on file read{'s' if len(others) == 1 else ''}"
    if rl == "conflict":
        return (f"{n} a Paylocity board whose ids agree with {board}'s on one kind and disagree "
                f"on the other ({names}), so whether {board} is already on file cannot be shown")
    if rl == "tenant":
        return (f"{n} a Paylocity board that ends in {board}'s tenant's name under another id "
                f"({names}): two boards of one tenant, or one the ids do not settle, so whether "
                f"{board} is already on file is not shown")
    if rl == "spelt":
        spelt = next((p for o in others for p in board_proposals.paylocity_near_names(
            refs, (refs_of or {}).get(o["id"]) or [])), ("?", "?"))
        return (f"{n} a Paylocity board whose tenant's name may be {board}'s written another way "
                f"({names}): {spelt[0]} and {spelt[1]} ({SPELT}), and no id on both agrees"
                f"{_page_words(refs, page_said)}, so whether {board} is already on file cannot be "
                f"shown{_clear_words(others, record_said, refs_of)}")
    return (f"{n} a Paylocity board that {board} cannot be compared with ({names}): one Paylocity "
            f"board has a /jobs/List/ id and a /jobs/All/ id, tied only by the tenant's name "
            f"after either, one of the two addresses carries no such name"
            f"{_page_words(refs, page_said)}, so whether {board} is already on file cannot be "
            f"shown{_clear_words(others, record_said, refs_of)}")


def board_keys(board: dict, ctx: dict) -> list:
    """Every key one board is known by, for the questions where boards meet:
    a holder on file, a twin in this run, a refusal, a waiting row.

    Its own key, and for a Workable board its site asks for by NUMBER, the
    number's key as well as the slug's: board_key('workable', '710855') is
    not board_key('workable', 'archistar'), and a record or a refusal that
    holds the account by number has to be seen to be the same board. A
    number the pre-pass did not resolve for this company (a company it does
    not ask about) keeps the number's key, and gains the slug's when the same
    number was resolved for another company in this run - no extra request.
    """
    keys = {board["key"]}
    slugs = ctx.get("slugs") or {}
    for s in board.get("seen") or []:
        # a Paylocity board by its tenant's name too (board_proposals.also_keys);
        # where Paylocity boards meet they are compared by every address on
        # both sides (board_refs_of, paylocity_relation), not by these keys
        keys.update(_also_keys(board["type"], s.get("ref")))
        if s.get("account"):
            keys.add(board_key("workable", s["account"]))
        elif numbered(board["type"], s.get("ref")):
            got = slugs.get(_number(s["ref"]))
            if got and got[0]:
                keys.add(board_key("workable", got[0]))
    return sorted(keys)


# ------------------------------------------------------------------ the plan

def _skip(base: dict, kind: str, why: str, **more) -> dict:
    return {"action": "SKIP", **base, "kind": kind, "why": why, **more}


def _carry(doubts: list) -> dict:
    """A SKIP made after the doubts were gathered carries them: a reader's
    words, a parent on file, the board's own count. Skipped is not cleared,
    and a skipped row that dropped them would show nobody what was in doubt."""
    return {"doubts": list(doubts)} if doubts else {}


# What the plan and the look say of a company a reader doubted whose doubt
# reaches no new queue row. The doubt itself was kept by `plan --doubts`
# before it asked anything, so "kept" is true when this is printed; what it
# can reach is said in reach's words. A doubt given again in the words of
# one the owner has settled is not kept again (D2), and is never said to
# stand: SETTLED.
UNFILED = ("a reader's doubt reaches no new row: its row is skipped ({kind}); the doubt "
           "is kept standing (data/board_doubts.json), and {reach}")
UNQUEUED = ("a reader's doubt reaches no new row: the queue cannot take the row ({why}); "
            "the doubt is kept standing (data/board_doubts.json), and {reach}")
SETTLED = ("a reader's doubt given in the words of one already on file ({reach}): it was not "
           "kept again and holds no later plan - to hold the board again, give the doubt in "
           "new words")


def _pages_note(entry: dict) -> str:
    """A page we could not read is not a page without a board; say which."""
    status = collections.Counter(str(p.get("status") or "?") for p in entry.get("pages") or [])
    if status.get("read"):
        return f"{many(status['read'], 'page')} read, none named a board"
    if status:
        return ("no page could be read (" + ", ".join(
            f"{n} {s}" for s, n in sorted(status.items())) + "), so this is not an answer")
    return "no page was read" + (f": {entry['errors'][0][:120]}" if entry.get("errors") else "")


def board_refs_of(board: dict) -> list:
    """Every address one found board is known by: each spelling a page of
    theirs gave, and for a Paylocity board the /All/ address its own page
    stated (addressed_by_page's `page_ref`)."""
    seen = board.get("seen") or []
    if board.get("type") != "paylocity":
        return [s.get("ref") for s in seen if s.get("ref") is not None]
    refs = list(dict.fromkeys(s.get("ref") for s in seen if isinstance(s.get("ref"), str)))
    stated = [board_proposals.paylocity_address(s.get("page_ref")) for s in seen]
    return refs + [a for a in dict.fromkeys(stated) if a and a not in refs]


def _held_refs(h: dict) -> list:
    return h.get("refs") or [h.get("ref")]


def refused_first(cid: str, c: dict, kind, ref, keys: list, board: dict, ctx: dict) -> dict:
    """Is the board found a board somebody refused FOR THIS COMPANY - asked
    before anything is read, so a refused board is never read again to be
    proposed again? {skip: the SKIP line or None, refused: the company's own
    refusals, hits: the owner's holds under another company's id that are
    this board, ties: {id(hold): refusal_tie} for the refused ones, loose:
    [(hold, "tenant" | "unknown")] for the Paylocity holds that may be it}.

    consider asks it, and so does addressed_by_page before it reads a board
    to ask its page - so the pre-pass never reads a board consider would skip
    unread, and skips nothing consider would read (sixth blind review,
    2026-11-22: it skipped every company with ANY refusal on file, so a
    board refused for the company itself at the address its own page states
    came back to his card as "an earlier board").

    A PAYLOCITY BOARD IS THE BOARD REFUSED, or the board a hold is about, only
    where every address it is known by says so (paylocity_relation "same"):
    the tenant's name after two ids of one kind that differ makes it a board
    to hold, never "the board refused" (sixth blind review, 2026-11-22: a
    refusal of /All/<uuid1>/Acme-Inc SKIPped /All/<uuid2>/Acme-Inc unread).
    """
    refused = ctx["refusals"].get(cid) or []
    slugs = ctx.get("slugs") or {}
    refs = board_refs_of(board) if board else [ref]
    stated = next((s["page_ref"] for s in (board or {}).get("seen") or []
                   if s.get("page_ref")), None)
    spelled = [x for x in refs if x != stated]
    out = {"skip": None, "refused": refused, "hits": [], "ties": {}, "loose": []}

    def refused_keys(r):
        # a refusal under a Workable NUMBER this run followed is the slug too
        ks = ({r["key"], *_also_keys(r.get("type"), r.get("ref"))} if r.get("key") else set())
        if numbered(r.get("type"), r.get("ref")) and _slug_of(slugs, _number(r["ref"])):
            ks.add(board_key("workable", _slug_of(slugs, _number(r["ref"]))))
        return ks

    def refusal_refs(r):
        return board_proposals.board_refs(r.get("type"), r.get("ref"), r.get("page_ref"))

    def is_it(r, these):
        # A PAYLOCITY BOARD IS THE BOARD REFUSED ONLY WHERE AN ID AGREES: the
        # tenant's name after a /List/ id and after an /All/ id is "same" by
        # paylocity_relation, and is two boards of one tenant as often as one
        # board - SKIPped unread on it, a board he never ruled on never
        # reached him, though by its /All/ address it was held (seventh blind
        # review, 2026-11-22). Such a board is read, its page asked for its
        # /All/ id, and held where that does not settle it (consider).
        if kind == "paylocity" and r.get("type") == "paylocity":
            other = refusal_refs(r)
            return board_proposals.paylocity_relation(these, other) == "same" \
                and board_proposals.paylocity_ids_agree(these, other)
        return bool(refused_keys(r) & set(keys))

    def by_page(r_refs) -> str:
        # said where only the address the board's own page states makes it
        # the board refused: "this board was refused" - its id, where the
        # site's spelling of it agreed on no id (is_it)
        if kind == "paylocity" and stated and not (
                board_proposals.paylocity_relation(spelled, r_refs) == "same"
                and board_proposals.paylocity_ids_agree(spelled, r_refs)):
            return (f"; the board found now, {show(kind, ref)}, states on its own page that "
                    f"its address is {stated}, so this board was refused")
        return ""
    # A NUMBER NOBODY ASKED ABOUT MAY BE THE BOARD THAT WAS REFUSED - EITHER
    # WAY ROUND. A refused company's Workable number is not followed to its
    # slug (the pre-pass asks nobody about a company somebody said no to), so
    # whether it is the Workable board refused under its slug is not known;
    # and a Workable board refused under a number this run did not follow may
    # be any slug found for it now (review of 27eeb628, 2026-11-19: a board refused
    # as workable/710855 was read, probed and filed again as its slug). Each
    # is taken to be the board refused: the answer that proposes nothing again.
    unknown = numbered(kind, ref) and len(keys) == 1
    same = [r for r in refused if is_it(r, refs)]
    maybe = [r for r in refused if r not in same and r.get("type") == "workable"
             and kind == "workable"
             and ((unknown and not numbered("workable", r.get("ref")))
                  or (numbered("workable", r.get("ref"))
                      and not _slug_of(slugs, _number(r["ref"]))))]
    desk = [r for r in refused if r["store"] == "Boards we found"]
    # A REFUSED COMPANY'S NUMBER WAS NOT FOLLOWED (named_by_number marks it
    # `declined`), so whatever it refused, nothing is read, probed or filed
    # under that number: filed, the row said "the board's own address could
    # not be found from it" of a follow nobody made, and the desk cannot
    # accept a number (second review, 2026-11-19).
    declined = refused and numbered(kind, ref)
    if same or maybe or desk or declined:
        r = (same or maybe or desk or refused)[0]
        why = (f"refused earlier in {r['store']}: {r['by']} on {r['on']}"
               + (f" - {r['why']}" if r["why"] else ""))
        if same:
            why += by_page(refusal_refs(r))
        elif maybe and numbered("workable", r.get("ref")):
            why += (f". The board refused then was {r['board']}, a Workable account number "
                    f"this run did not follow to its slug, so the Workable board found now, "
                    f"{show(kind, ref)}, is taken to be the board refused - tell the owner")
        elif maybe or declined:
            got = (slugs.get(_number(ref)) or (None,)) if numbered(kind, ref) else (None,)
            why += (f". The board found now is {show(kind, ref)}, a Workable account "
                    f"number, and its slug was not looked for - a company somebody said "
                    f"no to is not asked of anybody"
                    + (f" (the same number was followed for another company in this run: "
                       f"its postings open under apply.workable.com/{got[0]})" if got[0] else "")
                    + (f"; so it is taken to be the board refused, {r['board']}" if maybe
                       else f"; the board refused then was {r['board'] or 'not recorded'}")
                    + " - tell the owner")
        else:
            why += (f". The board ruled on then was {r['board'] or 'not recorded'}, the "
                    f"one found now is {show(kind, ref)}, and a ruled company is never "
                    f"shown in that queue again - tell the owner")
        out["skip"] = why
        return out
    # A BOARD REFUSED FOR ANOTHER COMPANY'S ID is refused here too
    # (held_boards) when the refusal was this company's under another record:
    # merged into its duplicate, a refused company left its refusal under the
    # id that was dropped, the survivor took its name as also_known_as, and
    # the next plan wired the board somebody had said no to (review of
    # 27eeb628, 2026-11-19). A refusal for ANOTHER COMPANY still on file is
    # not this company's answer: it is held below and filed for the owner,
    # the refusal quoted (refusal_tie; blind review, 2026-11-21). Taken for
    # this company's only where the file shows it, and the SKIP line says
    # what shows it (fifth blind review, 2026-11-22).
    owner_holds = ctx.get("held_boards") or {"keys": {}, "named": []}
    if kind == "paylocity":
        hits, loose = [], []
        for h in owner_holds.get("paylocity") or []:
            if h["id"] == cid:
                continue
            rel = board_proposals.paylocity_relation(refs, _held_refs(h))
            if rel == "same" and not board_proposals.paylocity_ids_agree(refs, _held_refs(h)):
                # the tenant's name alone, across the two kinds of id: held,
                # never "the board refused" (is_it, above)
                rel = "kinds"
            if rel == "same":
                hits.append(h)
            elif rel in ("tenant", "unknown", "kinds"):
                loose.append((h, rel))
    else:
        hits = list({id(h): h for k in keys for h in owner_holds["keys"].get(k, [])
                     if h["id"] != cid}.values())
        loose = []
    ties = {id(h): refusal_tie(h, c, ctx["by_id"], ctx.get("duplicates"), ctx.get("dismissed"))
            for h in hits if h["code"] == "refused"}
    out.update(hits=hits, ties=ties, loose=loose)
    no = [h for h in hits if ties.get(id(h), (False,))[0]]
    if no:
        out["skip"] = (f"{no[0]['words']}; the board found now is that board, "
                       f"{show(kind, ref)}, under another record, and the refusal is taken "
                       f"for this company's because {ties[id(no[0])][1]}"
                       f"{by_page(_held_refs(no[0]))} - tell the owner")
    return out


def consider(cid: str, entry: dict, boards: list, unusable: list,
             claims: dict, ctx: dict) -> dict:
    """One company: WIRE, HOLD or SKIP, with everything a later reader needs.

    The cheap questions come first and the network last, so a company a
    person already answered about is never asked of anybody: one ruled out of
    scope is not probed at all, and a board somebody refused is not read
    again to be proposed again.
    """
    c = ctx["by_id"].get(cid)
    base = {"id": cid, "name": (c or {}).get("name") or entry.get("name") or cid}
    if c is None:
        return _skip(base, "gone", "no company with this id is on file")
    # the Paylocity postings their site links, and what each one's page said
    # (resolved_by_posting); a board one of them named is among `boards`
    postings = postings_of(entry)
    if not boards and postings:
        return posting_skip(base, c, postings, ctx, unusable)
    if not boards:
        # A LEGACY HRM DIRECT BOARD THEIR SITE NAMES, NOT FOLLOWED to the board
        # it names, is said for what it is - never "none named a board" - and
        # where asking failed on the day it is asked again by the next plan
        # (blind review of the finder, 2026-11-24)
        legacy = legacy_left(entry, c.get("website") or "")
        day = [e for e in legacy if e.get("on_the_day")]
        if day:
            return _skip(base, "unreadable",
                         f"their site {legacy_words(day)}, a failure on the day; it is asked "
                         f"again on the next plan, and a failure on the day is not a doubt to file",
                         error=str(day[0].get("note") or "a failure on the day"))
        # ...and so is ONE BRAND'S VIEW of a ClearCompany site alone, which is
        # never read whole as theirs (find_site_boards.clearcompany_one_brand)
        brand = legacy_left(entry, c.get("website") or "", "clearcompany-brand")
        if unusable or legacy or brand:
            # THEIR SITE DID NAME A BOARD, and the finder wrote it down in a
            # shape no reader takes. That is not "no board seen": it is
            # listed under its own name so somebody looks at the reference
            return _skip(base, "unusable",
                         "; ".join(([f"their site {legacy_words(legacy)}"] if legacy else [])
                                   + ([f"their site links one brand's view of a ClearCompany site "
                                       f"({short(brand[0].get('saw'))}), which is never read whole "
                                       f"as theirs: such a site can carry several companies' "
                                       f"postings, and no row names its brand"] if brand else [])
                                   + (["their site named a board, and the finder's reference "
                                       "cannot be used: " + "; ".join(unusable[:3])]
                                      if unusable else [])))
        return _skip(base, "no-candidate", "the finder saw no board on their own site: "
                     + _pages_note(entry))

    first = boards[0]
    kind, key = first["type"], first["key"]
    # the board under every key it is known by: a Workable board asked for by
    # number meets a holder, a twin, a refusal or a waiting row under either
    keys = board_keys(first, ctx)
    was = c.get("ats") or {}
    website = c.get("website") or ""
    seen, own = best_seen(first, website, entry.get("pages") or [])
    ref = seen["ref"]                   # as the quoted page spelled it
    base.update({"type": kind, "ref": ref,
                 "was": {"type": was.get("type"), "ref": was.get("ref")}})
    check_1 = {"page": seen["page"], "element": seen["element"], "saw": seen["saw"],
               "times": seen["times"], "hop": seen["hop"], "on_their_site": own}
    if seen.get("landed"):
        check_1["landed"] = seen["landed"]
    if seen.get("posting"):
        # CHECK 1 BY WAY OF A POSTING (owner, 2026-11-23): their page links a
        # posting, and the posting's page names this board - and these are all
        # the boards it names (apply holds the row to the plan's record of it)
        check_1["posting"] = seen["posting"]
        check_1["posting_boards"] = list(seen.get("posting_boards") or [])
        # ...and every posting of theirs the plan asked, each once: apply
        # holds each to what the plan recorded of its page (posting_boards),
        # where two naming different boards are held
        check_1["postings_asked"] = postings_asked(postings)
    base["check_1"] = check_1
    asks = posting_asks(postings)
    if asks:
        base["posting_asks"] = asks         # the plan's words: how many were asked
    account = seen.get("account") or next(
        (s["account"] for s in first["seen"] if s.get("account")), None)
    if account:
        base["account"] = account              # the number their site asks for it by
    page_ref = next((s["page_ref"] for s in first["seen"] if s.get("page_ref")), None)
    if page_ref:
        base["page_ref"] = page_ref            # the /All/ address its own page states
    elif any(s.get("page_said") for s in first["seen"]):
        # what its page said instead, for the words apply says of it
        base["page_said"] = next(s["page_said"] for s in first["seen"] if s.get("page_said"))
    # WHAT THE CHECKS ARE JUDGED AGAINST, kept on the row. Check 1 is about a
    # website and check 2 about a name, and both are the record's as it reads
    # at this moment. apply compares them with the record as it reads THEN.
    base["judged"] = {"name": c.get("name"), "also_known_as": _akas(c), "website": website}

    scope = c.get("out_of_scope")
    if scope:
        on = scope.get("on") if isinstance(scope, dict) else None
        return _skip(base, "out-of-scope",
                     f"a person ruled {base['name']} out of the board"
                     + (f" on {on}" if on else "") + "; it is not probed or proposed")
    if was.get("type") not in WAITING:
        return _skip(base, "not-waiting",
                     f"already reads from {show(was.get('type'), was.get('ref'))}; "
                     f"this door never overrules a board somebody already set")

    # NEVER RE-PROPOSE WHAT SOMEBODY ALREADY SAID NO TO, and never read a
    # board somebody refused for this company (refused_first, which the
    # Paylocity pre-pass asks too, so the two cannot drift).
    refusal = refused_first(cid, c, kind, ref, keys, first, ctx)
    if refusal["skip"]:
        return _skip(base, "refused", refusal["skip"])
    refused, hits, ties, loose = (refusal["refused"], refusal["hits"], refusal["ties"],
                                  refusal["loose"])
    owner_holds = ctx.get("held_boards") or {"keys": {}, "named": []}

    # --- everything on file that argues with wiring it, in words -----------
    doubts = []
    if not own:
        read_as = [s for s in entry.get("read_as") or []
                   if not page_belt._same_site(s, website)]
        doubts.append(f"the page that named the board, {seen['page'] or '(none recorded)'}, "
                      f"is not on their website ({website or 'none on file'})"
                      + (f"; the finder read them at {read_as[0]}" if read_as else ""))
    elif seen["element"] == "text":
        # CHECK 1 IS THE SITE POINTING AT THE BOARD. A slug in a sentence is
        # the site mentioning one, and that is how an old board stays on a
        # page: City Detect's left answering, and still naming them, after
        # the site had moved to another platform
        doubts.append("their site names this board only in plain text - no link, embed, "
                      "script or redirect - and a slug left in a sentence can be an old board")
    elif seen["element"] not in STRENGTH:
        doubts.append(f"the finder recorded a kind of reference this door does not know "
                      f"({seen['element'] or 'none'!r}), so how their site points at the "
                      f"board is not known")
    off = ats.phenom_off_site(ref, website) if kind == "phenom" else None
    if off:
        # CHECK 1 FOR A PHENOM SITE IS ALSO ITS HOST (2026-11-27): the site sits
        # on the employer's own careers host, so one on another domain than the
        # website on file - a parent's, a group's - is not this company's board,
        # whichever of their pages linked it. The words say which half failed:
        # another domain, or a website on file that names no domain to hold
        # the host to (blind review of 2026-11-27); apply asks it again
        # (wire_problem)
        doubts.append(f"the Phenom site {short(ref)} is not shown to be on their own domain: {off}")
    off = ats.ibmcareers_off_site(ref, website) if kind == "ibmcareers" else None
    if off:
        # CHECK 1 FOR IBM'S CAREERS SEARCH IS ALSO ITS HOST (2026-11-29): the
        # feed states no employer, so the one board, IBM's own, is theirs only
        # where the website on file is ibm.com's (apply asks it again)
        doubts.append(f"the IBM careers search is not shown to be their board: {off}")
    # the boards the Paylocity postings' pages named (resolved_by_posting),
    # every posting asked: one board is the find; a posting naming more than
    # one, or two postings naming different boards, is a doubt of its own,
    # said as the postings'
    if len(boards) > 1 and not all(all(s.get("posting") for s in b["seen"]) for b in boards):
        doubts.append("their site points to more than one board: " + " and ".join(
            f"{show(b['type'], ref if b is first else b['seen'][0]['ref'])} "
            f"(seen {many(b['times'], 'time')})" for b in boards[:4]))
    named_by = posting_answers(postings)
    for posting, named in [x for x in named_by if len(x[1]) > 1][:3]:
        doubts.append(f"their site links a posting on Paylocity ({posting}), "
                      f"and the posting's page names more than one board: "
                      + " and ".join(show("paylocity", b) for b in named[:4])
                      + (f" and {len(named) - 4} more" if len(named) > 4 else "")
                      + ", so which one it is on is not settled")
    apart = boards_apart([b for _p, named in named_by for b in named])
    if len(named_by) > 1 and len(apart) > 1:
        # TWO POSTINGS, TWO BOARDS (blind review of the Apply change,
        # 2026-11-24): a careers page linking its own posting and another
        # account's is two boards on one site, whichever was asked first
        doubts.append("their site links Paylocity postings whose pages name different boards ("
                      + "; ".join(f"{p}'s page names "
                                  + " and ".join(show("paylocity", b) for b in named[:4])
                                  for p, named in named_by[:4])
                      + (f"; and {len(named_by) - 4} more" if len(named_by) > 4 else "")
                      + "), so which board they hire through today is not settled")
    if numbered(kind, ref) and seen.get("no_address"):
        # ONLY WHEN A FOLLOW WAS MADE AND ANSWERED. A follow that failed on
        # the day is skipped below and asked again; a number nobody followed
        # says why - "could not be found" is a claim about an attempt.
        doubts.append(f"their site asks for this board by its Workable account number "
                      f"({ref}), and the board's own address could not be found from it "
                      f"({seen['no_address']}): apply.workable.com/{_number(ref)} is "
                      f"Workable's error page, so the board is wired by its slug or not at "
                      f"all, and its slug has to be found first (the public site and the "
                      f"desk link their own site for a number, never that address)")
    elif numbered(kind, ref) and not seen.get("follow_failed"):
        # a giant's number is read once and nothing is followed; a number that
        # did not read cannot be followed either (review of 27eeb628, 2026-11-19)
        not_why = (f" ({seen['too_big']})" if seen.get("too_big") else
                   f" (the board did not read under its number: {seen['unread']})"
                   if seen.get("unread") else "")
        doubts.append(f"their site asks for this board by its Workable account number "
                      f"({ref}), and its slug was not looked for{not_why}: "
                      f"apply.workable.com/{_number(ref)} is Workable's error page, so the "
                      f"board is wired by its slug or not at all")
    if first.get("spellings") and kind == "adp":
        # ONE CAREER CENTRE IN TWO LANGUAGES IS NOT A CASE DIFFERENCE
        # (identity review, 2026-11-28): ADP lists a career centre's postings
        # per language - Userful's answered nothing in en_US and 2 in en_CA -
        # so which language they hire in is the question, and only the one
        # read is known
        doubts.append(f"their site links this ADP career centre in more than one language "
                      f"({' and '.join(first['spellings'][:4])}); ADP lists a career centre's "
                      f"postings in each language apart (one measured board listed none in "
                      f"en_US and 2 in en_CA), and only {show(kind, ref)} was read")
    elif first.get("spellings"):
        doubts.append(f"their site spells this board more than one way "
                      f"({' and '.join(first['spellings'][:4])}); where case matters those "
                      f"are different boards, and only {show(kind, ref)} was read")
    if unusable:
        doubts.append("their site also names a board this door cannot use ("
                      + "; ".join(unusable[:3]) + ")")
    if postings and not any(p.get("posting_named") for p in postings):
        # PAYLOCITY POSTINGS BESIDE ANOTHER BOARD, NONE OF WHOSE PAGES NAMED ONE:
        # a platform their site points at, on a board nobody could name - a
        # second place they may hire through, as a no-board form is (a failure
        # of the day is skipped below, and asked again). A refused company's
        # postings were not asked at all (resolved_by_posting): its own board
        # is read and held as any board beside a refusal is, and the postings
        # are said as not asked (where nothing else names a board, posting_skip
        # skips it as refused)
        if any(p.get("declined") for p in postings):
            doubts.append(f"their site also links "
                          f"{many(_postings_linked(postings), 'Paylocity posting')}, and no "
                          f"posting's page was asked which board it names - a company somebody "
                          f"said no to is "
                          f"not asked of anybody")
        if any(p.get("posting_none") for p in postings):
            doubts.append(f"their site also links Paylocity postings, and no posting's page "
                          f"that was asked gives a board "
                          f"({_posting_list(postings, 'posting_none')}), so which board they "
                          f"hire through today is not settled")
        if any(p.get("posting_off") for p in postings):
            doubts.append(f"their site also links a posting this door does not ask "
                          f"({_posting_list(postings, 'posting_off')})")
    if any(p.get("posting_refused") for p in postings):
        # A POSTING WHOSE PAGE REFUSED is a board nobody could name, beside a
        # board of their own or one another posting named: the asking goes on
        # after a posting names a board (resolved_by_posting), so a refusal can
        # follow one, and which board that posting is on is not known
        doubts.append(f"their site also links a Paylocity posting whose page refused "
                      f"({_posting_list(postings, 'posting_refused')}), so which board it "
                      f"is on is not known")
    if any(p.get("posting_unread") for p in postings):
        # ...AND SO IS A POSTING WHOSE PAGE COULD NOT BE READ, not on the day
        # (a 400, a redirect off Paylocity's host): no closed posting, which
        # counts against nothing (blind review of the asking-on change,
        # 2026-11-24: beside a posting naming a board it was wired past)
        doubts.append(f"their site also links a Paylocity posting whose page could not be read "
                      f"({_posting_list(postings, 'posting_unread')}), so which board it is on "
                      f"is not known")
    extra = also_seen(entry, keys, website, kind)
    if extra.get("elsewhere"):
        # A PLATFORM WE READ, in a form that names no board (a widget, a
        # script, a short link), is not "a platform the crawl cannot read":
        # it is said for what it is (blind review, 2026-11-21: Powerfleet's
        # card said so of Teamtailor's own pictures).
        import find_site_boards as _fsb
        forms = [v for v in extra["elsewhere"] if v in _fsb._NO_BOARD_IN_IT]
        tenants = [v for v in extra["elsewhere"] if v in _fsb.TENANT_FORMS]
        unread = [v for v in extra["elsewhere"] if v not in forms and v not in tenants]
        # TWO CLEARCOMPANY FORMS ARE SAID FOR WHAT THEY ARE (blind review,
        # 2026-11-24): a legacy HRM Direct board not followed - what came back,
        # never "another account" (one that failed on the day is skipped
        # below and asked again) - and one brand's view of a site
        if "clearcompany-legacy" in tenants:
            tenants.remove("clearcompany-legacy")
            legacy = [e for e in legacy_left(entry, website) if not e.get("on_the_day")]
            if legacy:
                doubts.append(f"their own site also {legacy_words(legacy)}, so whether it is this "
                              f"board is not settled")
        if "clearcompany-brand" in tenants:
            tenants.remove("clearcompany-brand")
            doubts.append("their own site also links one brand's view of a ClearCompany site (an "
                          "address on apply.clearcompany.com asking ?brand=): such a site can carry "
                          "several companies' postings, and no row names its brand, so it is never "
                          "read whole as theirs and which board they hire through is not settled")
        if tenants:
            # (true of each tenant form: another account's address, or one
            # job's, whose account the address does not show - never "another
            # account" of a link that may be to this board's own job)
            doubts.append(f"their own site also points at "
                          f"{' and '.join(dict.fromkeys(_fsb.TENANT_FORMS[v] for v in tenants))} "
                          f"somewhere this board's address does not cover ({', '.join(tenants)}): "
                          f"another account, or a job whose account the address does not show, "
                          f"so which board they hire through today is not settled")
        if unread:
            doubts.append(f"their own site also names {' and '.join(unread)}, a job "
                          f"platform the crawl cannot read, so which board they hire through "
                          f"today is not settled")
        if forms:
            doubts.append(f"their own site also loads "
                          f"{' and '.join(_fsb._NO_BOARD_IN_IT[v] for v in forms)} in a form "
                          f"that names no board ({', '.join(forms)}): a widget or a link of "
                          f"another account names none either, so which board they hire "
                          f"through today is not settled")
    doubts += ownership_on_file(c)
    note = str(c.get("ats_note") or "").strip()
    if note:
        # a note on a company with no board is somebody saying something
        # about its board - "left unwired on purpose", "their own /careers
        # page reads 11" - and wiring would write over it
        doubts.append(f'a note about its board is already on file, and wiring would '
                      f'replace it: "{note[:220]}"')
    if cid in ctx["suspects"]:
        doubts.append(f"discovery already doubted a board for this company "
                      f"({ctx['suspects'][cid]})")
    if cid in ctx["acquisitions"]:
        # the queue's line for a slug suspect IS discovery's note, just said
        said_q = ctx["acquisitions"][cid]
        fresh = said_q and said_q != ctx["suspects"].get(cid)
        doubts.append("it is in the Acquisitions queue"
                      + (f": {said_q[:220]}" if fresh else ""))
    by_id = ctx["by_id"]
    refs = board_refs_of(first)
    pl = kind == "paylocity"
    page_said = next((s["page_said"] for s in first["seen"] if s.get("page_said")), None)
    if pl:
        # A PAYLOCITY BOARD MEETS WHAT IS ON FILE BY EVERY ADDRESS IT IS KNOWN
        # BY (board_proposals.paylocity_relation), not by keys: a record at a
        # bare /List/<n> and the same board's /All/<uuid>/<Tenant> share none,
        # and one tenant's name after two ids that differ is not one board
        # (sixth blind review, 2026-11-22)
        rel_records = [(o, record_relation(refs, o_refs))
                       for o, o_refs in ctx.get("paylocity_records") or []
                       if o["id"] != cid and o["id"] in by_id]
        holding = list(dict.fromkeys(o["id"] for o, rl in rel_records if rl == "same"))
    else:
        holding = list(dict.fromkeys(i for k in keys for i in ctx["holders"].get(k, [])
                                     if i != cid and i in by_id))
    held = [by_id[i]["name"] for i in holding]
    if held:
        doubts.append(f"{show(kind, ref)} is already on file as the board of "
                      + " and ".join(held[:4])
                      + (f" (under the account number {account} or its slug)"
                         if account else "")
                      + (f" (its own page states its address is {page_ref})"
                         if page_ref else ""))
    alone = left_alone(c, kind, ref, ctx)
    if alone:
        # (left_alone: a rewire never splits a shared board unasked)
        names = " and ".join(o.get("name") or o["id"] for o in alone[:4]) \
            + (f" and {len(alone) - 4} more" if len(alone) > 4 else "")
        today = show(was.get("type"), was.get("ref"))
        doubts.append(f"{names} {'is' if len(alone) == 1 else 'are'} on file with this "
                      f"company's board today ({today}), which the board build gives to one of "
                      f"the records sharing it, the others contributing nothing; wired to "
                      f"{show(kind, ref)}, this company would leave {names} holding {today} "
                      f"without it, that board's postings published under {names} beside this "
                      f"company's own: a parent's board on another record, or one board's "
                      f"postings under two names")
    if pl:
        # A RECORD WHOSE BOARD MAY BE THIS ONE holds it for a person: one of the
        # same tenant's name under another id, one nothing on the two
        # addresses compares (fifth and sixth blind reviews, 2026-11-22), or
        # one whose ids agree on one kind and disagree on the other
        refs_of = {o["id"]: o_refs for o, o_refs in ctx.get("paylocity_records") or []}
        for rl in RECORD_HOLDS:
            others = [o for o, r_ in rel_records if r_ == rl]
            if others:
                doubts.append(records_words(rl, refs, others, show(kind, ref), page_said,
                                            ctx.get("record_said"), refs_of))
    if pl:
        rel_finds = [(i, t_refs, board_proposals.paylocity_relation(refs, t_refs))
                     for i, t_refs in ctx.get("paylocity_finds") or [] if i != cid]
        twin_ids = list(dict.fromkeys(i for i, _r, rl in rel_finds if rl == "same"))
    else:
        twin_ids = list(dict.fromkeys(i for k in keys for i in claims.get(k, []) if i != cid))
    twins = [(by_id.get(i) or {}).get("name") or i for i in twin_ids]
    if twins:
        doubts.append(f"the same board was found for {' and '.join(twins[:4])} in this run")
    if pl:
        # ONE BOARD FOUND BY ITS TWO IDS FOR TWO COMPANIES IN ONE RUN (sixth
        # blind review, 2026-11-22: both were WIRE, and apply wired both)
        for rl in ("tenant", "unknown"):
            maybe = [(i, t_refs) for i, t_refs, r_ in rel_finds if r_ == rl]
            if maybe:
                listed = "; ".join(f"{(by_id.get(i) or {}).get('name') or i} at "
                                   f"{short(t_refs[0])}" for i, t_refs in maybe[:4]) \
                    + (f"; and {len(maybe) - 4} more" if len(maybe) > 4 else "")
                one = len(maybe) == 1
                doubts.append(
                    f"{'a Paylocity board was' if one else 'Paylocity boards were'} found in "
                    f"this run for {listed}, and "
                    + relation_words(rl, show(kind, ref), "that board" if one else "each of them",
                                     refs, maybe[0][1], page_said))
    # A BOARD THE OWNER HOLDS FOR ANOTHER COMPANY'S ID is held here too: the
    # board of a standing doubt, or of an unruled row a door filed, under
    # either Workable key (held_boards; this company's own are said below).
    # A record on a Workable number whose slug this is (`number`) is said
    # once, as the board's holder above. A board refused for another company
    # still on file goes to the owner for THIS company, his refusal and whose
    # it was quoted: he said no to it for them, not for this one.
    for words in dict.fromkeys(
            (f"{h.get('refusal') or h['words']} - {ties[id(h)][1]}; whether it is "
             f"{base['name']}'s own board is the owner's to rule on")
            if h["code"] == "refused" else h["words"] for h in hits
            if not (h["code"] == "number" and h["id"] in holding)):
        doubts.append(words)
    # A PAYLOCITY BOARD THE OWNER HOLDS THAT MAY BE THIS ONE, under another
    # company's id - one of its tenant's name under another id, or one its
    # addresses do not compare with - is held, the hold quoted: a hold at a
    # bare /List/2115 and this board at /All/<uuid>/<Tenant> share no key, and
    # the plan wired past an unruled row, his refusal of it and a reader's
    # doubt (sixth blind review, 2026-11-22)
    for h, rl in loose:
        if h["code"] == "refused":
            mine, whose = refusal_tie(h, c, by_id, ctx.get("duplicates"), ctx.get("dismissed"))
            said = (f"{h.get('refusal') or h['words']} - "
                    + (f"taken for this company's, because {whose}," if mine else f"{whose};"))
        else:
            said = f"{h['words']};"
        doubts.append(f"{said} and "
                      + relation_words(rl, show(kind, ref), h["board"], refs, _held_refs(h),
                                       page_said, (ctx.get("hold_said") or {}).get(
                                           spelling("paylocity", h.get("ref")))))
    for r in refused:
        r_refs = board_proposals.board_refs(r.get("type"), r.get("ref"), r.get("page_ref"))
        rl = (board_proposals.paylocity_relation(refs, r_refs)
              if pl and r.get("type") == "paylocity" else None)
        if rl == "same" and not board_proposals.paylocity_ids_agree(refs, r_refs):
            rl = "kinds"                # the tenant's name alone (refused_first)
        doubts.append(f"an earlier board for this company was refused ({r['board']}, "
                      f"{r['by']} on {r['on']}" + (f": {r['why']}" if r["why"] else "") + ")"
                      + (", and " + relation_words(rl, show(kind, ref), r["board"], refs, r_refs,
                                                   page_said)
                         if rl in ("tenant", "unknown", "kinds") else ""))
    for r in ctx["waiting"].get(cid) or []:
        # ONE BOARD UNDER ANY ADDRESS IT IS KNOWN BY, as holders and refusals
        # are met: a Paylocity board by every address on both sides
        # (paylocity_relation, a row's `page_ref` included), any other by its
        # keys, a Workable number by the slug the file ties it to. Compared by
        # its own key alone, a company's own pending proposal for
        # /All/<uuid>/Pl-Co beside a /List/2115/Pl-Co find of the same board
        # was "a different board" (fifth blind review, 2026-11-22).
        r_refs = board_proposals.board_refs(r.get("type"), r.get("ref"), r.get("page_ref"))
        split = None
        if pl and r.get("type") == "paylocity":
            # THE SAME BOARD ONLY WHERE AN ID AGREES (eighth blind review,
            # 2026-11-22). The tenant's name after a /List/ id and after an
            # /All/ id is two boards of one tenant as often as one board, and
            # taken for "the question already asked" it let the checks answer
            # an unruled row of the company's own: the find was wired and the
            # row dropped off his queue - and the less the door knew, the more
            # it wired (the page stating another /All/ id held it). A SKIP and a
            # waiver both rest on an id that agrees (refused_first's is_it).
            rl = board_proposals.paylocity_relation(refs, r_refs)
            if rl == "same" and not board_proposals.paylocity_ids_agree(refs, r_refs):
                rl = "kinds"
            same_board = rl == "same"
        else:
            rl = None
            # a number the file opens under one slug and this run followed to
            # another is not shown to be either board (number_split; review
            # 11, 2026-11-23: on the file's slug alone the company's own
            # unruled row was waived)
            split = number_split(r, keys, owner_holds.get("slugs"))
            if split and not ({board_key("workable", s) for s in split}
                              | waiting_keys(r, owner_holds.get("pairs"))) & set(keys):
                # ...said so only of a row that could be this board under one
                # of them: under every slug it is known by it is another board,
                # and "which board the row is cannot be told" is not true of it
                # (review 11's low, 2026-11-23: said of a greenhouse find, and
                # on his card when the row was a pending proposal). Words only:
                # it is held as "a different board" either way
                split = None
            same_board = not split and bool(waiting_keys(r, owner_holds.get("pairs"))
                                            & set(keys))
        q = r.get("proposed") if isinstance(r.get("proposed"), dict) else None
        asked = ((f", proposed {q.get('at') or '?'} by {q.get('by') or '?'}"
                  + (f": \"{q['why'][:240]}\"" if q.get("why") else "")) if q else "")
        other_spelling = (f" (as {r['board']})" if r.get("board")
                          and r["key"] != board_key(kind, ref) else "")
        if not same_board:
            if rl in ("tenant", "unknown", "kinds"):
                doubts.append(f"{r['board']} is already waiting in {r['store']} for this "
                              f"company{asked}, and "
                              + relation_words(rl, show(kind, ref), r["board"], refs, r_refs,
                                               page_said))
            elif split:
                doubts.append(f"{r['board']} is already waiting in {r['store']} for this "
                              f"company{asked}, and it is not shown to be {show(kind, ref)}: "
                              f"the file opens Workable account {_number(r.get('ref'))} under "
                              f"apply.workable.com/{split[0]}, and this run followed that "
                              f"number to apply.workable.com/{split[1]}, so which board the "
                              f"row is cannot be told; a board waiting on a person is his to "
                              f"settle")
            else:
                doubts.append(f"a different board, {r['board']}, is already waiting in "
                              f"{r['store']} for this company{asked}")
        elif r.get("filed"):
            # A DOUBT THIS DOOR FILED IS THE OWNER'S UNTIL HE RULES. The same
            # board found again used to be "the question already asked, which
            # the two checks may now answer" - and for a row filed on a doubt
            # the checks do not see, that answer overrules the doubt. JustFOIA
            # was filed on two readers' doubt ("an MCCi brand") on 2026-11-19
            # with both checks passing; the next plan, run on the sweep, had it
            # WIRE. A row an older finder left, with no doubt recorded by a
            # door, may still be answered by the checks.
            f = r["filed"]
            # FILED BEFORE THE OWNER'S RULING FOR ADP (reader review,
            # 2026-11-28): the 29 ADP rows of 2026-11-19 were filed on "no
            # identity probe written for adp", which is no longer so. The row
            # stays his - a doubt filed there is his to settle - and the hold
            # says what is true now and how the ruling reaches the row
            before = (kind in verify_boards.STATES_ITS_WEBSITE
                      and f"no identity probe written for {kind}" in str(r.get("why") or "")
                      and str(f.get("on") or "") < verify_boards.ADP_RULING)
            doubts.append(f"this board{other_spelling} is already in the owner's queue "
                          f"({r['store']}), filed "
                          f"{f.get('on') or '?'} by {f.get('by')} with its doubt: "
                          f"\"{(r.get('why') or 'none recorded')[:240]}\"; a doubt filed "
                          f"there is his to settle"
                          + (f" - it was filed before his ruling of {verify_boards.ADP_RULING} "
                             f"that on an ADP board the website it links counts as the second "
                             f"check, and that board's identity is read since (this plan's "
                             f"check 2 is given here too); the ruling reaches the row when he "
                             f"rules it in {r['store']}" if before else ""))
        elif q:
            # A BOARD QUESTION PENDING IN AGENT PROPOSALS IS HIS TOO, whatever
            # board it is about (blind review, 2026-11-21). The same board,
            # proposed and waiting, was "the question already asked" here, so
            # the two checks answered it and the board was wired while the
            # proposal - "claimed by more than one company on the board - an
            # acquisition to settle" - still waited on him, and discovery and
            # wire_embedded.py held the company for it.
            doubts.append(f"this board{other_spelling} is already waiting in Agent proposals "
                          f"for this company{asked}; a board waiting on a person is his to "
                          f"settle")
    reviewed = str((ctx.get("reviewed") or {}).get(cid) or "").strip()
    stands = (ctx.get("doubts") or {}).get(cid) or []
    reach_code, holds = reach_of(cid, ctx)
    if reach_code == "none":
        # the row this plan holds is the row that carries it to him: said of
        # that row, never "no row for it is in Boards we found" on the row
        # itself (review of 27eeb628, 2026-11-19)
        holds = ON_THIS_ROW
    for d in stands:
        # A READER'S DOUBT STANDS UNTIL THE OWNER SETTLES IT. It used to hold
        # the board for the one plan that was given it: JustFOIA was filed on
        # two readers' doubt and the next plan had it WIRE, and a doubted
        # board that ended SKIP that day was filed nowhere at all. `plan
        # --doubts` keeps every doubt it is given (data/board_doubts.json)
        # before it asks anything, each its own record, and every one holds
        # the company here - in the words, and saying what settles it
        # (reach). The words this plan was given are said once, below.
        if str(d.get("why") or "").strip() != reviewed:
            doubts.append(doubt_words(d, holds))
    if reviewed:
        # A PLAN IS READ BEFORE IT IS WRITTEN, by readers who try to show each
        # board is somebody else's. What one of them could not settle is a
        # doubt like any other: it holds the board and goes to the owner in
        # the reader's words, through the same door and the same journal
        # entry as every other held row (plan --doubts).
        doubts.append(f"a reader checking this plan doubted it: {reviewed}")

    # --- the network: three questions, each asked once per spelling --------
    # From here on every SKIP carries the doubts gathered above (_carry).
    if any(p.get("posting_failed") for p in postings):
        # A POSTING'S PAGE THAT FAILED ON THE DAY IS NO ANSWER: which board it is
        # on could be this one or another, and filed on that the row would hold
        # every later plan. Listed, and asked again by the next plan - beside a
        # board another posting of theirs named too, since the asking goes on
        # after one names a board (resolved_by_posting)
        return _skip(base, "unreadable",
                     f"their site also links a Paylocity posting, and asking the posting's page "
                     f"which board it names failed on the day "
                     f"({_posting_list(postings, 'posting_failed')}); it is asked again on the "
                     f"next plan, and a failure on the day is not a doubt to file",
                     error=next(p["posting_failed"] for p in postings if p.get("posting_failed")),
                     **_carry(doubts))
    if seen.get("follow_failed"):
        # THE SLUG'S QUESTION DID NOT GET THROUGH, WHICH IS NOT AN ANSWER.
        # Held, the number went to the owner's queue - where a door-filed row
        # then holds the slug from being wired by any later plan - on a
        # timeout. Listed with the reason, and asked again by the next plan.
        return _skip(base, "unreadable",
                     f"their site asks for this board by its Workable account number "
                     f"({ref}), and {seen['follow_failed']}; it is asked again on the next "
                     f"plan, and a failure on the day is not a doubt to file",
                     error=seen["follow_failed"], **_carry(doubts))
    day = [e for e in legacy_left(entry, website) if e.get("on_the_day")]
    if day:
        # A LEGACY HRM DIRECT BOARD WHOSE FOLLOW FAILED ON THE DAY IS NO ANSWER:
        # it may be this board or another, and filed as a doubt the row would
        # hold every later plan; the same site wired on a day the follow lands
        # (blind review of the finder, 2026-11-24). Listed, and asked again.
        return _skip(base, "unreadable",
                     f"their site also {legacy_words(day)}, a failure on the day, so whether it "
                     f"is this board is not known; it is asked again on the next plan, and a "
                     f"failure on the day is not a doubt to file",
                     error=str(day[0].get("note") or "a failure on the day"), **_carry(doubts))
    if pl:
        # A RECORD'S OWN PAGE THAT FAILED ON THE DAY IS NO DOUBT TO FILE (eighth
        # blind review, 2026-11-22). records_by_page asked it because nothing
        # else compares this board with the record, and it answered 503, timed
        # out or said to slow down: held, the find was filed in his queue as
        # "its own page could not be read", and every later plan held it as
        # already there, though the next read would have answered. Listed with
        # the reason, and asked again by the next plan.
        said_of = ctx.get("record_said") or {}
        day = [(f"{o.get('name') or o['id']}'s Paylocity board is on file by "
                f"{short((o.get('ats') or {}).get('ref'))}",
                str(said_of[o["id"]])[len("transient:"):].strip())
               for o, o_refs in ctx.get("paylocity_records") or []
               if o["id"] != cid and o["id"] in by_id
               and str(said_of.get(o["id"]) or "").startswith("transient:")
               and board_proposals.paylocity_relation(refs, o_refs) == "unknown"]
        # ...and so is a HELD board's (holds_by_page)
        held_of = ctx.get("hold_said") or {}
        for h, rl in loose:
            said = str(held_of.get(spelling("paylocity", h.get("ref"))) or "")
            if rl == "unknown" and said.startswith("transient:"):
                day.append((f"the owner holds {h['board']}",
                            said[len("transient:"):].strip()))
        if day:
            whose, how = day[0]
            return _skip(base, "unreadable",
                         f"{whose}, which {show(kind, ref)} cannot be compared with but by the "
                         f"/jobs/All/ address its own page states, and asking that page failed "
                         f"on the day ({how}); it is asked again on the next plan, and a failure "
                         f"on the day is not a doubt to file", error=how, **_carry(doubts))
    block = {"type": kind, "ref": ref}
    exact = spelling(kind, ref)
    # THE GIANTS THAT SELL TO STATE AND LOCAL GOVERNMENT ARE NOT SKIPPED AS
    # GIANTS (the owner's ruling of 2026-11-29, roles.SLED_GIANTS): a listed
    # company's board is read whatever its size, and kept sales-family roles
    # only below. Every other giant is skipped exactly as before.
    lifted = giant_lifted(cid)
    # NO WORKDAY HOST AROUND THE MAC'S OWN WORKDAY RUNS (the owner's ruling of
    # 2026-11-27: "away from its 11:40 pm and 7:10 am Workday runs"). Workday's
    # limit is on the caller, and the Mac is one caller: the size question
    # and the read below would ask it as the probe would. Listed, and asked
    # again by the next plan - a failure of the day, never a doubt to file.
    #
    # ASKED AGAIN WHENEVER A WORKDAY QUESTION COMES BACK UNANSWERED (repair R3,
    # 2026-11-28). The Workday gate asks workday_quiet again right before each
    # request it sends, so a window that opens after this question, the Mac's
    # job taking its lock, a wait that runs into a window or a 429 keeps the
    # size question, the read or a posting's detail unsent - and the seams
    # (add_company.board_total and read_board keep 70 characters of the reason,
    # _failure 200) answered as a failure: 'size unknown ... skipped with the
    # giants', 'the board did not read', 'failed on the day', each cutting the
    # reason mid-word. Nothing failed and nothing is a giant. Where the door
    # may not ask Workday now, the row says that, in these words and whole.
    def held_off():
        quiet = verify_boards.workday_quiet() if kind == "workday" else None
        if not quiet:
            return None
        return _skip(base, "unreadable",
                     f"no Workday host is asked now ({quiet}); it is asked again on the next "
                     f"plan, and a failure on the day is not a doubt to file", error=quiet,
                     **_carry(doubts))
    held = held_off()
    if held:
        return held
    # HOW BIG, BEFORE ANYTHING ELSE, where the read cannot say. One request
    # instead of the hundred and twenty a full Workday read of a giant took
    # before it was skipped anyway.
    if kind in PARTIAL or kind in COUNTED_FIRST:
        if exact not in ctx["total"]:
            ctx["total"][exact] = add_company.board_total(block)
        total, how = ctx["total"][exact]
        total = _count(total)
        if total is None and kind in PARTIAL:
            return held_off() or _skip(
                base, "size-unknown",
                f"size unknown - {PARTIAL[kind]}, and the board's own total could "
                f"not be had ({how}). A board nobody can show to hold fewer than "
                f"{GIANT} postings is skipped with the giants", **_carry(doubts))
        if total is not None:
            base["board_total"] = total
            if total >= GIANT and not lifted:
                return _skip(base, "giant", f"{GIANT_WHY} (the board holds {total} postings)",
                             **_carry(doubts))

    # The live read. Two companies whose sites name one board are both held,
    # and neither needs the board asked twice to say so.
    if exact not in ctx["read"]:
        ctx["read"][exact] = (*add_company.read_board(block), admin.now())
    ok, detail, read, base["read_at"] = ctx["read"][exact]
    if not ok:
        # kept with its error and never retried: a refusal is an answer for
        # today, and a board that will not read is not a board that is wrong
        return held_off() or _skip(base, "unreadable", f"the board did not read: {detail}",
                                   error=detail, **_carry(doubts))
    if seen.get("too_big") and not lifted:
        # read once, under the number, and found to be a giant before any
        # posting was followed: it is not asked whose it is either
        return _skip(base, "giant", f"{GIANT_WHY} ({seen['too_big']})", **_carry(doubts))
    rows_read = [str(r.get("title") or "").strip() for r in read]
    rows_read = [t for t in rows_read if t]
    # A BOARD IS SIZED BY ITS OPENINGS, NOT BY ITS ROWS. The Rippling reader
    # hands back the company logo's file name as a row on every board
    # ("logo-justfoia-dots-3000px.png"); a talent-pool page and a template
    # left unfilled are rows too. The public board drops all of them through
    # one question, roles.not_a_listing, and this door asks the same one: the
    # first real batch said "3 postings" of a board with 2, and an EMPTY
    # Rippling board would have read as one posting and walked past the line
    # below that holds a board nobody is hiring through.
    titles = [t for t in rows_read if not roles.not_a_listing(t, c.get("name"), *_akas(c))]
    if len(titles) != len(rows_read):
        detail = (f"{detail}; {many(len(titles), 'opening')} among them (the rest are not "
                  f"openings: a logo's file name, a talent pool, a template)")
    if kind in PARTIAL:
        # said where the count is said: "9 postings" from a reader that
        # filters is not the size of the board, and whoever rules on the row
        # should not have to know which readers those are
        detail = f"{detail} - {PARTIAL[kind]}, and the whole board holds {total}"
    if lifted:
        # A LISTED GIANT'S BOARD IS KEPT SALES-FAMILY ROLES ONLY, here as in
        # the crawl (roles.giant_drops): the row's postings are the openings
        # the board will carry, and everything it is judged by below - the
        # public board's count, an empty read - is judged on those
        every = len(titles)
        titles = [t for t in titles if not roles.giant_drops(cid, t)]
        base["giant"] = {"listed": roles.SLED_GIANTS.get(cid), "ruling": roles.SLED_GIANTS_RULING,
                         "read": every, "kept": len(titles),
                         "families": list(roles.SALES_FAMILIES)}
        detail = (f"{detail}; {roles.SLED_GIANTS.get(cid)} is a giant that sells to state and "
                  f"local government, not skipped as a giant and kept sales-family roles only "
                  f"(owner, {roles.SLED_GIANTS_RULING}): {many(len(titles), 'opening')} of the "
                  f"{every} read are a seller's")
    shown = ctx["shown"].get(cid, 0)
    base.update({"postings": len(titles), "verified": detail, "titles": titles[:SAMPLE],
                 "shown_before": shown})
    if len(titles) >= GIANT and not lifted:
        return _skip(base, "giant", f"{GIANT_WHY} ({len(titles)} postings read)",
                     **_carry(doubts))

    if exact not in ctx["said"]:
        ctx["said"][exact] = verify_boards.board_says(kind, ref)
    said = ctx["said"][exact]
    stated_n = _count(said.get("n"))
    if stated_n is not None and stated_n >= GIANT and not lifted:
        # whatever a probe counts, it does not count more than is there: a
        # board that states 500 holds 500. (It may hold more than it states,
        # which is why a SMALL count from a probe is never read as small.)
        return _skip(base, "giant", f"{GIANT_WHY} (the board states {stated_n} postings)",
                     **_carry(doubts))
    how = str(said.get("how") or "the identity probe failed").strip()
    if said.get("transient") is True:
        # THE QUESTION DID NOT GET THROUGH, WHICH IS NOT AN ANSWER. The board
        # read; asking it whose it is timed out, or the server erred or said
        # to slow down. The first real run filed exactly that in the owner's
        # queue as "the board states no employer name" (Schneider Geospatial,
        # 2026-11-18): a row for him to rule on that the next plan would have
        # answered by itself. So it is listed here with its error and asked
        # again next time. BY CAUSE, NOT BY `failed`'s LABEL: verify_boards
        # files a page that leads off to another host, an answer in a shape
        # nobody knows and a 400 as "unreadable" too, and those come back
        # every day - skipped on that label, they never reached a person.
        # They, a page that refused and a page that is gone are held below
        # like any other board that names nobody, with the reason.
        return held_off() or _skip(
            base, "unreadable",
            f"the board read, and asking it whose it is failed on the day "
            f"({how}); it is asked again on the next plan, and a failure on the "
            f"day is not a doubt to file", error=how, **_carry(doubts))
    verdict = verify_boards.proven(c, said)
    names = [str(n).strip() for n in (said.get("names") or []) if str(n).strip()]
    stated = said.get("stated") is True
    # A WORKDAY BOARD'S SAMPLE OF POSTINGS (the owner's ruling of 2026-11-27):
    # the only answer that is not `stated` and may still pass on a NAME (an adp
    # board's website, below, passes on no name at all) - and only by
    # proven()'s Workday rule, which says so (`sampled`)
    sample = said.get("sample") if kind == "workday" and isinstance(said.get("sample"), dict) \
        else None
    # BOTH LOCKS, NOT ONE. proven() is asked, and its answer is held to its
    # own contract here: a pass on a board that stated no name itself is a
    # name-shaped guess wearing a verdict, which is how Concourse got in. A
    # Workday board passes on the Workday rule's verdict over its sample and
    # on nothing else - never on a `stated` it cannot have.
    # ON ADP ALONE the contract is the website (the owner's ruling of
    # 2026-11-27, site_proof): a pass there must turn on a website the board
    # stated itself, and it must be the one on file.
    site = site_proof(kind, c, said, verdict)
    if kind == "workday":
        passed = (bool(verdict.get("ok")) and verdict.get("sampled") is True
                  and sample is not None and bool(names))
    else:
        passed = bool(verdict.get("ok")) and ((stated and bool(names)) or site is not None)
    why_2 = str(verdict.get("why") or "").strip()
    if verdict.get("ok") and not passed:
        why_2 = (("the identity check passed a board that states no employer name "
                  "of its own, and a name read off a slug or an address is not proof"
                  + (", nor is a website the board did not state as its own, or one that is "
                     "not the website on file" if kind in verify_boards.STATES_ITS_WEBSITE
                     else ""))
                 if kind != "workday" else
                 "the identity check passed a Workday board on something other than the "
                 "Workday rule over a sample of its postings, which is the only way one passes")
    if not why_2:
        why_2 = ("the board states no employer name" if not ((stated or sample) and names)
                 else "the board's stated name was not shown to be this company's")
    # THE OWNER'S RULINGS OF 2026-11-29, asked only of a board check 2 did NOT
    # pass, and each by its own contract. (B) a board that stated its names
    # and whose names are the company's in another form (form_proof); (A) a
    # board on a listed family that names nobody, on the company's own website
    # (website_counts). A refusal of either says the one condition that
    # failed, in the hold's own words.
    form = counted = None
    if not passed:
        form = form_proof(kind, cid, c, said, ctx["by_id"])
        if form and form["ok"]:
            passed, why_2 = True, form["why"]
        elif form and form.get("alias_hint"):
            why_2 = f"{why_2}; {form['alias_hint']}"
        elif form and form.get("forms"):
            why_2 = f"{why_2}; {form['why']}"       # a form, refused on its website or a namesake
    if not passed:
        counted = website_counts(kind, cid, c, check_1, said, len(titles), ctx["by_id"])
        if counted and counted["ok"]:
            passed, why_2 = True, counted["why"]
        elif counted:
            why_2 = f"{why_2}; {counted['why']}"
    calls = (None if not ((stated or sample) and names) else names[0] if len(names) == 1
             else " / ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else ""))
    # THE NAME KEPT IS ONE THE BOARD STATED, in the board's own spelling: it
    # goes on the record as what the board calls itself, and "Acme, Inc." is
    # only worth recording because it is not how we wrote it.
    # (an adp board passed on its website states no name, and none is kept)
    judged = str(verdict.get("name") or "").strip()
    if passed and names and judged not in names:
        judged = names[0]
    elif passed and not names:
        judged = ""
    base["check_2"] = {"ok": passed,
                       "name": judged or (names[0] if names else None),
                       "names": names, "stated": stated,
                       "how": said.get("how"), "why": why_2}
    if sample is not None:
        # what the Workday probe read - the search, its total, the postings
        # asked and named, every label as written - which the look, the note
        # and the write's second asking of check 2 all go by
        base["check_2"]["sample"] = json.loads(json.dumps(sample))
    if kind not in verify_boards.STATES_ITS_WEBSITE and verify_boards._site(said.get("site")):
        # THE WEBSITE A BOARD STATES BESIDE ITS NAMES, win or hold (ashby, jazzhr and
        # others state one): apply asks the name form and the own-website rule again
        # with it, and both refuse a board that gives another website than the one on
        # file. An adp board's is kept below, as it always was.
        base["check_2"]["site"] = said.get("site")
    if kind in verify_boards.STATES_ITS_WEBSITE:
        # (what the board stated, as it wrote it, and whether that was the
        # pass: apply asks proven() again with it, of the record as it reads
        # then, and the record's note quotes the site)
        base["check_2"].update(site=said.get("site") if said.get("site_stated") is True else None,
                               by="website" if (passed and site is not None) else None)
    if form and form["ok"]:
        # (the shapes, and the names apply records in also_known_as; apply
        # asks name_form() again of the record as it reads then)
        base["check_2"].update(by="name-form", forms=form["forms"], alias=form["alias"])
    elif counted and counted["ok"]:
        # (BOTH CHECKS QUOTED: the site, the sighting, how many times, and
        # what the board was compared with - filled in below, once the
        # door's own comparisons are known)
        base["check_2"].update(by="own-website", website=dict(counted["evidence"]))
    elif counted:
        base["check_2"]["website_failed"] = counted["failed"]
    if extra:
        base["also_seen"] = extra
    # A WORKABLE ACCOUNT HELD UNDER A NUMBER THIS RUN DID NOT FOLLOW - a
    # reader's doubt, a door-filed row or a refusal under workable/710855, or
    # a record on file set to it - may be this board under its slug: held
    # beside a board that STATES one of the names that account goes by
    # (held_boards, named_holds). No longer every Workable board, which held
    # boards that state other names entirely (decided after the review of
    # 27eeb628, 2026-11-19). AND beside a board found for a company that GOES
    # BY one of them (its name or an also_known_as), as discovery and
    # wire_embedded.py hold it: a doubt about "Archi", merged into Archistar,
    # held the survivor's own board in those two doors and not in this one
    # (blind review, 2026-11-21).
    doubts += [w for _c, w in named_holds(owner_holds, kind, names if stated else [], cid,
                                          _their_names(c))]

    # WHAT THE READ ITSELF ARGUES. A board with nothing on it shows nothing
    # about where they hire today - an account left behind answers empty and
    # still states the name - and wiring one publishes "no openings" for a
    # company that may have eleven on a page nothing reads. A board that
    # reads fewer than the public board already shows for them takes roles
    # off it. Neither is this door's to decide.
    cut = (base.get("giant") or {}).get("read") or 0
    confirmed = empty_list(kind, base["check_2"], shown, cut) if not titles else None
    if confirmed:
        # A CONFIRMED EMPTY LIST IS A READ (the ruling of 2026-11-29's own
        # reading condition, empty_list): kept on the row, quoted in the look
        # and the note, and asked again by apply
        base["empty_list"] = dict(confirmed, read=detail)
    elif not titles and cut:
        # A LISTED GIANT READ DOWN TO NOTHING BY THE CUT is no empty list (the
        # reader returned `cut` postings): held, in words that say what was read
        doubts.append(f"the board lists {many(cut)} and none is a seller's title, which a "
                      f"listed giant is kept to (owner, {roles.SLED_GIANTS_RULING}), so "
                      f"nothing shows it is where they hire sellers today; a board cut to "
                      f"nothing is not an empty list")
    elif not titles:
        doubts.append("the board read no postings, so nothing shows it is the board they "
                      "hire through today"
                      + (" (an empty list counts as a read only where the board itself "
                         "states the company's name and the public board shows nothing for "
                         f"them: ruling of {WEBSITE_RULING})"
                         if EMPTY_LIST_COUNTS is True and kind in verify_boards.WEBSITE_COUNTS
                         else ""))
    elif len(titles) < shown:
        doubts.append(f"the public board already shows {many(shown)} for this company "
                      f"(crawl of {ctx['crawled'] or 'an unknown date'}) and this board read "
                      f"{many(len(titles))}; wiring it would take roles off the board")
    if said.get("failed") and how not in why_2:
        # a failure that is not of the day is a reason, and it is said
        doubts.append(f"asking the board whose it is failed in a way that does not pass "
                      f"by itself ({how}), so a person has to look")

    if base["check_2"].get("by") == "own-website":
        # what the board was compared with, for the readers and the look: the
        # records holding it, the companies it was found for in this run, the
        # owner's holds, and every other board their site named
        base["check_2"]["website"].update(
            holders=list(holding), found_for=list(twin_ids),
            owner_holds=len(hits) + len(loose),
            other_boards=[show(b["type"], b["seen"][0]["ref"]) for b in boards[1:5]])
    ruled_now = ([f"name-form boards ({verify_boards.NAME_FORM_RULING})"]
                 if base["check_2"].get("by") == "name-form" else []) \
        + ([f"the website counts ({WEBSITE_RULING})"]
           if base["check_2"].get("by") == "own-website" else []) \
        + ([f"a confirmed empty list ({WEBSITE_RULING})"] if confirmed else []) \
        + ([f"the giants that sell to state and local government ({roles.SLED_GIANTS_RULING})"]
           if lifted else [])
    if passed and ruled_now:
        # A ROW ALREADY IN HIS QUEUE STAYS HIS (below: "a doubt filed there is
        # his to settle"), and the hold says what his rulings of 2026-11-29
        # make of it now, so the row he rules reads as this plan read it
        tail = (f" - by his ruling on {' and '.join(ruled_now)} this plan's checks now pass "
                f"the board; the ruling reaches the row when he rules it in "
                f"{board_proposals.FOUND.name}")
        doubts = [d + tail if "a doubt filed there is his to settle" in d else d
                  for d in doubts]
    if passed and not doubts:
        # what was already waiting on a person for this company when it was
        # planned (only the same board, from a row no door filed, lets a
        # board through): apply leaves the row alone if anything else is
        # waiting by then
        base["waiting_seen"] = sorted([r["store"], r["key"]]
                                      for r in ctx["waiting"].get(cid) or [])
        leans = leans_of(refs, cid, ctx) if pl else {}
        if leans:
            base["leans_on"] = leans    # the boards on file it was compared by
        return {"action": "WIRE", **base}

    # A WORKDAY SAMPLE THAT NAMES NOBODY OF OURS IS MISMATCH TOO (repair R4,
    # 2026-11-28): `stated` is never true of a Workday board, so the old line
    # filed a brand's site naming its parent on every posting (the shape the
    # ruling named) as `unknown`, and the desk's red parent warning never
    # showed. proven() says it (`elsewhere`: a posting named an employer and
    # not one name read is this company's, or even holds its name as whole
    # words); two entities under their own name, a country's arm of it - alone
    # ("Acme Pacific Pty Ltd" on every posting: an arm is not a parent) or
    # beside it - its name beside a parent's and too few postings are the
    # board naming something of ours, and stay `unknown`.
    elsewhere = (kind == "workday" and verdict.get("sampled") is True
                 and verdict.get("elsewhere") is True and bool(names))
    mismatch = not passed and ((stated and bool(names)) or elsewhere)
    if not passed:
        doubts.insert(0, why_2)
    lead = ("" if not passed else
            f'the board names "{calls}"{sampled_words(base["check_2"], kind)}, which is this '
            f'company' + (" in another form" if base["check_2"].get("by") == "name-form" else "")
            + ', but ' if calls else
            f"their own domain {counted['evidence']['site']} points at the board, which names "
            f"no employer (the website counts: owner, {WEBSITE_RULING}), but "
            if base["check_2"].get("by") == "own-website" else
            f"the board links {site}, the website on file (ADP states no name), but ")
    asks = account_words(base)
    identity_why = (f"{lead}{'; '.join(doubts)}; {pointer(seen)}"
                    + (f"; their site {asks}" if asks else ""))
    return {"action": "HOLD", **base, "doubts": doubts,
            # no `page_ref` on the queue row: the /All/ address the board's own
            # page states reaches apply only through the worklist, and an
            # address only the worklist says is filed nowhere (queue_rows)
            "queue_row": {"id": cid, "name": base["name"], "was": was.get("type"),
                          "found": {"type": kind, "ref": ref},
                          "saw": seen["saw"], "times": seen["times"],
                          "verified": detail, "board_calls_itself": calls,
                          "identity": "MISMATCH" if mismatch else "unknown",
                          "identity_why": identity_why,
                          "postings": len(titles), "titles": titles[:SAMPLE],
                          "page": seen["page"]}}


# (a Jobvite account's feed is read and asked whose it is in ONE request a
# plan: the probe takes the answer the read had - ats.jobvitefeed_kept, blind
# review 12, 2026-11-23; and so is a TriNet Hire list - ats.trinethire_kept,
# blind review 13, 2026-11-24 - and a JobScore board's feed, ats.jobscore_kept, and a
# ClearCompany site's three answers - ats.clearcompany_kept, 2026-11-24 - a
# Phenom site's unfiltered page, asked for its size and its name - ats.phenom_kept -
# and an Eightfold career site's page and list - ats.eightfold_kept, 2026-11-27)
# (and a Workday board's postings are asked whose they are, on a sample, here
# and nowhere else: verify_boards.workday_sampled, the owner's ruling of
# 2026-11-27 - "only when the door runs")
@ats.jobvitefeed_kept()
@ats.trinethire_kept()
@ats.jobscore_kept()
@ats.clearcompany_kept()
@ats.phenom_kept()
@ats.eightfold_kept()
@verify_boards.workday_sampled()
def plan(results: dict, companies: list, board: dict, say=print, reviewed=None,
         stores: dict | None = None, numbers: dict | None = None, fresh=(),
         pages: dict | None = None, postings: dict | None = None,
         after_postings=None) -> list:
    """Every company in the finder's results, decided. Network happens here.

    Each row is made safe to keep - an address redacted, half a character
    dropped - BEFORE it is printed or kept, so nothing the boards sent is
    ever written or shown in a form the worklist could not hold. `stores` is
    read_stores() as cmd_plan read it (read here when left out). `numbers`,
    when given, is filled with every Workable account number this run
    followed: {number: its slug, or None}. `fresh` are the companies whose
    readers' doubts keep_doubts kept in this very run. `pages`, when given,
    is filled with what each Paylocity board's own page this run asked
    stated (page_addresses_of); `postings`, with the boards each Paylocity
    posting's page this run asked named (posting_boards_of).
    `after_postings(results, answers)`, when given, is called once the
    postings are asked (`answers`: what each posting's page said, by its id)
    and before any board is read: cmd_plan keeps the readers' doubts against
    the board a posting named there (keep_posted_doubts), and gets back the
    doubts on file as that left them and the companies it kept them for (or
    None when it wrote nothing), or raises Stopped.
    """
    ctx = standing(companies, board, stores)
    ctx["reviewed"] = {cid: reader_words(words) for cid, words in (reviewed or {}).items()}
    ctx["fresh"] = set(fresh or ())         # the doubts keep_doubts kept in this run
    named_by_number(results, ctx)
    if numbers is not None:
        numbers.update({n: got[0] for n, got in sorted(ctx["slugs"].items())})
    # what the owner holds by board, now that this run's Workable numbers are
    # followed: a held number the run resolved is held under its slug too
    ctx["held_boards"] = held_boards(ctx["doubts"], ctx["stores"], ctx["by_id"], ctx["slugs"],
                                     companies, ctx["refusals"])
    # a record on file holding a Workable NUMBER is the same board as the
    # slug that number was followed to in this run - or that the two are said
    # together on file in the door's own words (board_proposals.workable_pairs:
    # a note or a queue row). Followed only, a duplicate record linking the
    # slug was wired to the same account whenever the note was all that tied
    # them (blind review, 2026-11-21).
    slugs = ctx["held_boards"]["slugs"]     # the file's, and this run's beside it
    for c in companies:
        a = c.get("ats") or {}
        if numbered(a.get("type"), a.get("ref")):
            for slug in slugs.get(_number(a.get("ref"))) or []:
                ctx["holders"][board_key("workable", slug)].append(c["id"])
    # a Paylocity posting their site links is the board its page names (the
    # owner, 2026-11-23), before anything is keyed: from here on that board is
    # a Paylocity find like any other
    resolved_by_posting(results, ctx)
    if postings is not None:
        postings.update(posting_boards_of(ctx))
    asked = ctx.get("posting_ids") or {}             # one per posting id asked
    if asked:
        n_named = sum(1 for s in asked.values() if s["boards"])
        say(f"NOTE: asked {many(len(asked), 'Paylocity posting')} their sites link "
            f"which board its own page names; {n_named} named one or more")
    if after_postings is not None:
        # A READER'S DOUBT ABOUT A COMPANY WHOSE SITE ONLY LINKS A POSTING is
        # kept against the board the posting's page named, now that it was
        # asked (keep_posted_doubts), and from here on the plan holds that
        # board under the company's id for every other company, as every
        # door after does (review of the posting change, 2026-11-23)
        got = after_postings(results, ctx.get("posting_ids") or {})
        if got:
            on_file, kept = got
            ctx["stores"] = dict(ctx["stores"], doubts=on_file)
            ctx["on_file"] = on_file
            ctx["doubts"] = standing_doubts(on_file, ctx["stores"])
            ctx["fresh"] |= set(kept)
            ctx["held_boards"] = held_boards(ctx["doubts"], ctx["stores"], ctx["by_id"],
                                             ctx["slugs"], companies, ctx["refusals"])
    # a Paylocity board named by its /List/ address is known by the /All/
    # address its own page states, before anything is keyed (fifth blind
    # review, 2026-11-22)
    addressed_by_page(results, ctx)
    named, claims = {}, collections.defaultdict(list)
    ctx["paylocity_finds"] = []         # [(company id, every address)] in this run
    for cid, entry in results.items():
        named[cid] = boards_named(entry)
        for b in named[cid][0]:
            for k in board_keys(b, ctx):
                claims[k].append(cid)
            if b["type"] == "paylocity":
                ctx["paylocity_finds"].append((cid, board_refs_of(b)))
    # a record on file whose Paylocity board a find of this run cannot be
    # compared with is asked once for the /All/ address its page states
    # (seventh blind review, 2026-11-22) - for a find consider compares, and
    # no other (eighth blind review, 2026-11-22)
    finds = [(cid, board_refs_of(b)) for cid, _c, b, _seen in compared(results, ctx)]
    asked = records_by_page(ctx, finds)
    ctx["records_asked"] = asked
    n_asked = sum(1 for w in ctx["record_said"].values() if w != "out of scope")
    if n_asked:
        say(f"NOTE: asked {many(n_asked, 'record')} on file for the /jobs/All/ "
            f"address its Paylocity board's own page states; "
            f"{len(asked)} stated one")
    # ...and so is a board the owner holds (eighth blind review, 2026-11-22)
    held_asked = {k: w for k, w in holds_by_page(ctx, finds).items() if w != "out of scope"}
    if held_asked:
        say(f"NOTE: asked {many(len(held_asked), 'board')} the owner holds for the /jobs/All/ "
            f"address its own page states; "
            f"{sum(1 for w in held_asked.values() if w == 'stated')} stated one")
    rows = []
    for cid in sorted(results):
        boards, unusable = named[cid]
        row = privacy.redact_deep(_encodable(
            consider(cid, results[cid], boards, unusable, claims, ctx)))
        rows.append(row)
        if row["action"] == "SKIP" and row["kind"] == "no-candidate":
            continue                    # most of the file; counted, not listed
        say(_line(row))
    for line in unfiled(rows, ctx["reviewed"], reaches=reaches_of(rows, ctx)):
        say(line)
    if pages is not None:
        pages.update(page_addresses_of(ctx))
    return rows


def page_addresses_of(ctx: dict) -> dict:
    """{exact spelling: the /All/ address its own page stated} for every
    Paylocity board this run asked whose page stated one the door keeps -
    found boards, records', held boards'. The worklist carries it to apply
    (`page_addresses`): the plan's own record of what each page said, which
    a row's `page_ref` and `leans_on` must agree with to be leaned on."""
    return {k: a for k, said in sorted((ctx.get("said") or {}).items())
            if k.startswith("paylocity:")
            and (a := board_proposals.paylocity_address((said or {}).get("address")))}


def posting_boards_of(ctx: dict) -> dict:
    """{posting address: [the boards its page named]} for every Paylocity
    posting's page this run asked and read, or found CLOSED (resolved_by_posting)
    - [] for one that named none, said "Job Not Found" or answered 404 or 410 -
    under each spelling of its address their sites linked, the one answer its
    id was asked for. The worklist carries it to apply (`posting_boards`): the
    plan's own record of what each posting's page said, which a WIRE row found
    by way of a posting must agree with to be wired at all - and every other
    posting of theirs the row says was asked must have a record here, since a
    page that refused, could not be read or failed on the day leaves which
    board it is on unknown (until version 8 a 404 was not recorded, and a page
    that could not be read was wired past)."""
    return {a: list(s["boards"]) for a, s in sorted((ctx.get("postings") or {}).items())
            if not s.get("failed") or s.get("closed")}


def leans_of(refs: list, cid: str, ctx: dict) -> dict:
    """{exact spelling: address} of the boards on file this Paylocity board
    was compared by what their own page stated (records_by_page), where its
    addresses alone did not tell them apart: what a WIRE row leans on, named
    on the row. Apply leans on an address only for a row that names it, and
    only where the worklist's page_addresses says it too (eighth blind
    review, 2026-11-22: an address a worklist added cleared a record)."""
    out, asked = {}, ctx.get("records_asked") or {}
    for o, o_refs in ctx.get("paylocity_records") or []:
        got = asked.get(o["id"])
        if not got or o["id"] == cid:
            continue
        before = [r for r in o_refs if r != got["address"]]
        if board_proposals.paylocity_relation(refs, before) != "apart":
            out[spelling("paylocity", got["ref"])] = got["address"]
    # ...and a board the owner holds whose page this plan asked (holds_by_page)
    for h in (ctx.get("held_boards") or {}).get("paylocity") or []:
        if h.get("page_stated") and h["id"] != cid \
                and board_proposals.paylocity_relation(refs, h["refs_on_file"]) != "apart":
            out[spelling("paylocity", h["ref"])] = h["page_stated"]
    return dict(sorted(out.items()))


def reader_words(words) -> str:
    """A reader's doubt as it is kept and compared: whole, trimmed, written
    safely, any address taken out. One spelling for the record, the worklist
    and the row, so a doubt is found again by its words."""
    return privacy.redact(_encodable(str(words or "").strip()))


def reaches_of(rows: list, ctx: dict) -> dict:
    """{company id: reach's (code, words)} for every row, as the plan's data
    reads."""
    return {r["id"]: reach_of(r["id"], ctx) for r in rows}


def unfiled(rows: list, doubted, why_not: dict | None = None,
            reaches: dict | None = None) -> list:
    """A line for every company a reader doubted whose doubt reaches no new
    queue row: its row was skipped, or (the look's `why_not`) the queue
    cannot take it. The doubt is not lost - the plan kept it before it asked
    anything - and it is never dropped without a word, nor said to wait for
    a ruling it cannot get, nor said to stand once it was settled
    (`reaches`: reach's (code, words) for each company)."""
    by_id = {r["id"]: r for r in rows}
    out = []
    for cid in sorted(doubted or ()):
        r = by_id.get(cid)
        if r is None:
            continue
        code, where = (reaches or {}).get(cid) or (None, None)
        if code == "settled":
            if r["action"] == "HOLD" and cid not in (why_not or {}):
                continue
            line = SETTLED.format(reach=where)
        elif r["action"] != "HOLD":
            line = UNFILED.format(kind=r.get("kind") or r["action"].lower(),
                                  reach=where or "what it can reach was not asked")
        elif cid in (why_not or {}):
            line = UNQUEUED.format(why=why_not[cid], reach=where or "what it can reach was not "
                                                               "asked")
        else:
            continue
        out.append(f"  NOTE  {str(r['name'])[:28]:<30} {line}")
    return out


def _line(row: dict, name: str | None = None) -> str:
    """One row of the plan as a person reads it - under `name` where given:
    the look prints a WIRE row under the name of the record it writes
    (review 10, 2026-11-23: a row moved to another company printed the
    worklist's name, and the company wired was never named)."""
    what = show(row["type"], row["ref"]) if row.get("type") else ""
    head = (f"  {row['action']:<5} {str(row['name'] if name is None else name)[:28]:<30} "
            f"{what[:44]:<46}")
    if row["action"] == "WIRE":
        extra, note = row.get("also_seen") or {}, ""
        if extra.get("off_site"):
            note += f"; NOTE a page off their site names {', '.join(extra['off_site'])}"
        if extra.get("elsewhere_off_site"):
            # said for what each is, as consider() says it of their own site:
            # a tenant of a platform we read, a read platform's form that names
            # no board, or a platform the crawl cannot read (third review's
            # Jobvite reviewer, 2026-11-21: the note called Jobvite's own
            # no-board form unreadable)
            import find_site_boards as _fsb
            away = extra["elsewhere_off_site"]
            tenants = [v for v in away if v in _fsb.TENANT_FORMS]
            forms = [v for v in away if v in _fsb._NO_BOARD_IN_IT and v not in tenants]
            unread = [v for v in away if v not in tenants and v not in forms]
            if unread:
                note += (f"; NOTE a page off their site names {', '.join(unread)}, which the "
                         f"crawl cannot read")
            if tenants:
                note += (f"; NOTE a page off their site points at "
                         f"{' and '.join(dict.fromkeys(_fsb.TENANT_FORMS[v] for v in tenants))} "
                         f"somewhere no board here covers ({', '.join(tenants)})")
            if forms:
                note += (f"; NOTE a page off their site loads "
                         f"{' and '.join(_fsb._NO_BOARD_IN_IT[v] for v in forms)} in a form that "
                         f"names no board ({', '.join(forms)})")
        if extra.get("advertised_on"):
            note += f"; NOTE their site also links {', '.join(extra['advertised_on'])}"
        # how many of the postings their site links were asked (posting_asks)
        asks = (f"; {row['posting_asks']}, and each one whose page named a board named this one"
                if row.get("posting_asks") else "")
        if by_own_website(row):
            # BOTH CHECKS QUOTED (the owner's ruling of 2026-11-29): what the
            # board and the site were compared with, for whoever reads the look
            w = row["check_2"]["website"]
            note += (f"; THE WEBSITE COUNTS: {w.get('records_compared')} other records compared, "
                     f"{len(w.get('same_domain') or [])} on {w.get('site')}; the board is held "
                     f"by {len(w.get('holders') or [])} other record(s), was found for "
                     f"{len(w.get('found_for') or [])} other company(ies) in this run and meets "
                     f"{w.get('owner_holds') or 0} of the owner's holds; other boards on their "
                     f"site: {', '.join(w.get('other_boards') or []) or 'none'}")
        if isinstance(row.get("giant"), dict):
            g = row["giant"]
            note += (f"; A GIANT KEPT SALES-FAMILY ROLES ONLY (owner, {g.get('ruling')}): "
                     f"{g.get('kept')} of the {g.get('read')} read")
        if isinstance(row.get("empty_list"), dict):
            note += "; AN EMPTY LIST, CONFIRMED: the board states their name and lists nothing"
        # (check 2 in its words - the name, or an adp board's website - and a
        # Workday board's sample, which sampled_words says for a Workday row
        # alone)
        return (f"{head} {many(row['postings'])}; "
                f"{check_2_words(row, the='')}{sampled_words(row['check_2'], row.get('type'))}; "
                f"{pointer(row['check_1'], full=False)}{asks}{note}")
    asks = f"; {row['posting_asks']}" if row.get("posting_asks") else ""
    if row["action"] == "HOLD":
        return f"{head} {many(row['postings'])}; {'; '.join(row['doubts'])}{asks}"
    return f"{head} {row['why']}{asks}" + (f"; in doubt as well: {'; '.join(row['doubts'])}"
                                           if row.get("doubts") else "")


def counts(rows: list) -> dict:
    kinds = collections.Counter(r.get("kind") for r in rows if r["action"] == "SKIP")
    return {"wire": sum(1 for r in rows if r["action"] == "WIRE"),
            "hold": sum(1 for r in rows if r["action"] == "HOLD"),
            "skip": sum(kinds.values()), "skip_kinds": dict(sorted(kinds.items()))}


def skipped_words(n: dict) -> str:
    """'skipped 9 (giants 1, unreadable 2, no board seen on their site 6)'."""
    kinds = n.get("skip_kinds") or {}
    parts = [f"giants {kinds.get('giant', 0)}", f"unreadable {kinds.get('unreadable', 0)}"]
    parts += [f"{words} {kinds[k]}" for k, words in SKIP_WORDS[2:] if kinds.get(k)]
    return f"skipped {n.get('skip', 0)} ({', '.join(parts)})"


def board_named(entry: dict | None, c: dict | None) -> tuple:
    """(show, type, ref) of the board a plan quotes first for this company,
    from the finder's results alone - no request - or (None, None, None). A
    Workable board asked for by number is as the site wrote it: the plan
    resolves it later, and a doubt meets it under either key."""
    boards, _unusable = boards_named(entry or {})
    if not boards:
        return None, None, None
    first = boards[0]
    seen, _own = best_seen(first, (c or {}).get("website") or "",
                           (entry or {}).get("pages") or [])
    return show(first["type"], seen["ref"]), first["type"], seen["ref"]


def same_board(a: tuple, b: tuple, pairs: dict | None = None) -> bool:
    """Are the boards (type, ref) `a` and `b` one board, for one question:
    is a reader's doubt already on file about it? By board_key, never by
    spelling - "greenhouse/AcmeCo" and "greenhouse/acmeco" are one board, and
    the same words about it were written twice after the owner's ruling and
    stood again (review of 27eeb628, 2026-11-19). No board and no board are
    the same.

    A WORKABLE ACCOUNT NUMBER AND A SLUG ARE ONE BOARD ONLY WHERE A PAIR SAYS
    SO (`pairs`: {number: slug}, board_proposals.workable_pairs - what is said
    on file; the doubts are kept before the plan's first request, so nothing
    this run follows can say it). Any number beside any slug was taken for one
    account: a doubt about workable/othergroup, in the words of one the owner
    had settled about workable/710855, was dropped as "already on file", the
    plan said it was settled on his word, and the next plan wired a board he
    never saw (blind review, 2026-11-21)."""
    (ka, ra), (kb, rb) = a, b
    if not ka or not kb:
        return not ka and not kb
    if board_key(ka, ra) == board_key(kb, rb):
        return True
    if not (ka == kb == "workable" and numbered(ka, ra) != numbered(kb, rb)):
        return False
    number, slug = (ra, rb) if numbered(ka, ra) else (rb, ra)
    known = _slug_of(pairs, _number(number))
    return bool(known) and board_key("workable", known) == board_key("workable", slug)


def new_doubts(reviewed: dict, results: dict, by_id: dict, grouped: dict, taken,
               by: str, pairs: dict | None = None) -> dict:
    """{record key: record} for every reader's doubt that is not already on
    file in the same words about the same board for the same company -
    WHETHER OR NOT the owner has settled it since. A doubt he settled, given
    again by a re-plan with the same --doubts file, came back as new, with a
    stamp later than his ruling, and stood again (second review,
    2026-11-19). Each new doubt is a record of its own, under a key nothing
    else holds: keeping one is an addition to the file, never a rewrite. It
    carries the company's name as it read then: a doubt held by board under
    a Workable number is compared with a board's stated name by it, after the
    record is merged away. `pairs` are the Workable numbers and slugs said
    together on file (same_board)."""
    on, at = dt.date.today().isoformat(), admin.now()
    taken = set(taken)
    out = {}
    for cid, words in sorted(reviewed.items()):
        board, kind, ref = board_named(results.get(cid), by_id.get(cid))
        if any(str(d.get("why") or "").strip() == words
               and same_board(doubt_board(d), (kind, ref), pairs)
               for d in grouped.get(cid) or []):
            continue
        key, n = f"{cid}@{at}", 2
        while key in taken:
            key, n = f"{cid}@{at}~{n}", n + 1
        taken.add(key)
        name = (by_id.get(cid) or {}).get("name") or (results.get(cid) or {}).get("name")
        out[key] = {"id": cid, **({"name": str(name)} if name else {}), "board": board,
                    "type": kind, "ref": ref, "why": words, "by": by, "on": on, "at": at}
    return out


def doubt_line(d: dict, row: dict | None) -> str:
    """A reader's doubt as it goes onto a row already waiting for the owner:
    naming the board it is about, and saying so when that is not the board
    on his card. A doubt about greenhouse/xco went onto lever/xold's card
    with no sign it was about another board (review of 27eeb628, 2026-11-19)."""
    kind, ref = doubt_board(d)
    f = (row or {}).get("found") if isinstance((row or {}).get("found"), dict) else {}
    on_card = show(f.get("type"), f.get("ref")) if f else None
    if not kind:
        about = "this company"
    elif f and board_key(kind, ref) == board_key(f.get("type"), f.get("ref")):
        about = f"this board ({show(kind, ref)})"
    elif f and kind == f.get("type") == "workable" \
            and numbered(kind, ref) != numbered("workable", f.get("ref")):
        # a number beside a slug: said as what may be, whatever is on file
        about = (f"{show(kind, ref)} (a Workable account number; this card's board, "
                 f"{on_card}, may be the same account)")
    else:
        about = f"{show(kind, ref)}, not the board on this card" + (
            f" ({on_card})" if on_card else "")
    return (f"a reader's doubt about {about}, kept {d.get('on') or '?'} by "
            f"{d.get('by') or '?'}: {str(d.get('why') or '').strip()}")


def _without_tail(words: str) -> str:
    """A refusal without the journal's closing "Nothing was written.": said
    after the readers' doubts WERE written, it was false (review of 27eeb628)."""
    return re.sub(r"\s*Nothing was written\.?\s*$", "", str(words or "")).rstrip(". ")


def keep_doubts(reviewed: dict, results: dict, by: str, worklist: str, say=print) -> tuple:
    """Keep the readers' doubts NOW, before this plan asks any board.

    A DOUBT STANDS FROM THE MOMENT IT IS GIVEN. It used to stand from the
    moment the doubted plan's worklist was WRITTEN, so the readers' own
    worklist, planned before they spoke and fresh for a day, still wired the
    board both of them doubted, with the code its own look printed - and a
    doubted plan that was never written kept nothing (second review,
    2026-11-19). So: one journalled ADDITION to data/board_doubts.json under
    the agent's label, before the first request; then the words onto the row
    already waiting for the owner in Boards we found, where there is one
    (board_proposals.add_doubt, in entries the journal's runaway rule takes),
    so his card shows them. Under the desk lock, so a concurrent write is not
    lost. A count over the journal's 25-record limit is printed (`say`)
    BEFORE the write it confirms, never after.

    Returns (why it stopped or None, the files written, the companies whose
    doubts it kept).
    """
    wrote = []
    with admin.desk_lock():
        try:
            raw = board_proposals.strict(DOUBTS, admin.DATA)
            s = read_stores()
            companies = read_companies()
        except board_proposals.Unreadable as exc:
            return f"{exc}; no reader's doubt was kept", wrote, set()
        by_id = {c["id"]: c for c in companies}
        refusals = _refusals(s)
        rows = board_proposals.rows_by_id(s["found"])
        # a Workable number and slug are one board only where the file says so
        pairs = board_proposals.workable_pairs(companies, s["found"])
        new = new_doubts(reviewed, results, by_id, s["doubts"], raw, by, pairs)
        fresh = {r["id"] for r in new.values()}
        if new:
            by_code = collections.defaultdict(list)
            for cid in sorted(fresh):
                recs = [v for v in new.values() if v["id"] == cid]
                by_code[reach(by_id.get(cid), rows.get(cid) or [], s["ruled"].get(cid), recs,
                              recs, refusals.get(cid), fresh=True)[0]].append(cid)

            def group(code, words):
                ids = by_code[code]
                return f"{len(ids)} {words} ({', '.join(ids[:12])})" if ids else None
            parts = [f"{many(len(new), 'reader doubt')} kept, given to the wiring door's plan "
                     f"before it asked any board (worklist {worklist})"] + [p for p in (
                group("row", "hold their company's board in every later plan and every "
                             "apply, until the owner rules on the company's row in Boards we "
                             "found, which shows them"),
                group("none", "have no row in Boards we found yet: each holds its board, and "
                              "the next held row filed for it carries it - tell the owner"),
                group("ruled", "cannot reach the owner's queue - he ruled on the company in "
                               "Boards we found before, and that queue never shows it again - "
                               "tell the owner"),
                group("refused", "are about a company refused in Agent proposals, which no "
                                 "plan files a row for - tell the owner"),
                group("wired", "are about a company already on a board: wired before the "
                               "reader's doubt was kept - tell the owner"),
                group("gone", "name no company on file: each holds its board for any company "
                              "whose site names it - tell the owner")) if p]
            if len(new) > journal.BLAST:
                say(f"{len(new)} reader doubts in one journal entry is over its "
                    f"{journal.BLAST}-record limit. The count and every company, before the "
                    f"write: {', '.join(sorted(fresh))}. So the write is confirmed.")
            bad = admin.save_decisions(DOUBTS, dict(raw, **new), DOUBT_ACTION,
                                       why="; ".join(parts), by=by,
                                       force=len(new) > journal.BLAST)
            if bad:
                return (f"the doubts file would refuse the readers' doubts: "
                        f"{_without_tail(bad)}; no reader's doubt was kept"), wrote, set()
            wrote.append(f"data/{DOUBTS}")
        # THE WORDS GO WHERE THE OWNER LOOKS: onto the row already waiting for
        # him, every standing doubt of each doubted company whose words it
        # does not have, naming the board each is about
        grouped = board_proposals.read_doubts(admin.DATA)
        standing = board_proposals.standing_doubts(grouped, s["ruled"])
        carry = {cid: standing[cid] for cid in sorted(reviewed) if cid in standing
                 and reach(by_id.get(cid), rows.get(cid) or [], s["ruled"].get(cid),
                           standing[cid], grouped.get(cid), refusals.get(cid))[0] == "row"}
        rep = board_proposals.add_doubt(carry, by, write=False, force=True, line=doubt_line)
        changed = sorted(rep["added"]) + sorted(rep["stamped"])
        if not rep["error"] and changed:
            n, size = len(changed), rep["per_entry"]
            entries = -(-n // size)
            force = min(n, size) > journal.BLAST
            if force or entries > 1:
                say(f"{n} rows in Boards we found get a reader's doubt's words"
                    + (f", in {entries} journal entries of at most {size} rows each (the "
                       f"journal refuses one entry that rewrites more than a third of the file)"
                       if entries > 1 else "")
                    + (f"; over the journal's {journal.BLAST}-record limit in one entry, so "
                       f"the count and every company, before the write: " if force else
                       ": ") + ", ".join(changed) + (". So the write is confirmed." if force
                                                     else "."))
            rep = board_proposals.add_doubt(
                carry, by, write=True, force=force, line=doubt_line,
                why=(f"{many(sum(rep['added'].values()), 'reader doubt')} put on the rows "
                     f"already waiting for the owner, so his card shows them, naming the "
                     f"board each is about: the queue takes one row per company (worklist "
                     f"{worklist})"))
            if rep["entries"]:
                wrote.append(f"data/{board_proposals.FOUND.name}")
        if rep["error"]:
            done = (f"; {rep['entries']} of its entries were written first" if rep["entries"]
                    else "; the queue file was not changed")
            return ((f"the readers' doubts are kept in data/{DOUBTS}, and " if wrote else "")
                    + f"their words could not be put on the rows already waiting for the "
                      f"owner{done}: {_without_tail(rep['error'])}"), wrote, fresh
        # what each doubt can reach, said of the files as they are now
        try:
            s = read_stores()
        except board_proposals.Unreadable as exc:
            return f"{exc}, after the readers' doubts were kept", wrote, fresh
        grouped = s["doubts"]
        standing = board_proposals.standing_doubts(grouped, s["ruled"])
        rows = board_proposals.rows_by_id(s["found"])
        refusals = _refusals(s)
    say(f"READERS' DOUBTS {len(reviewed)} - kept before any board is asked "
        f"({len(fresh)} new, {len(reviewed) - len(fresh)} already on file in the same words):")
    for cid in sorted(reviewed):
        name = (by_id.get(cid) or {}).get("name") or (results.get(cid) or {}).get("name") or cid
        board, kind, ref = board_named(results.get(cid), by_id.get(cid))
        mine = [d for d in grouped.get(cid) or [] if str(d.get("why") or "").strip()
                == reviewed[cid] and same_board(doubt_board(d), (kind, ref), pairs)]
        if cid not in fresh and mine and not any(d in (standing.get(cid) or []) for d in mine):
            words = settled_words(mine, s["ruled"].get(cid))
        else:
            words = reach(by_id.get(cid), rows.get(cid) or [], s["ruled"].get(cid),
                          standing.get(cid), grouped.get(cid), refusals.get(cid),
                          fresh=cid in fresh)[1]
        say(f"  {'KEPT' if cid in fresh else 'HAD':<5} {str(name)[:28]:<30} "
            f"{str(board or '-')[:44]:<46} {words}")
    return None, wrote, fresh


def _site_own(entry: dict | None) -> dict:
    """The finder's entry with only what their own site named: none of the
    candidates resolved_by_posting added for a posting's page."""
    return {**(entry or {}), "candidates": [
        x for x in (entry or {}).get("candidates") or []
        if not (isinstance(x, dict) and x.get("posting"))]}


def _posted_view(entry: dict, answers: dict | None) -> dict | None:
    """The finder's entry with the boards its postings' pages named, as
    resolved_by_posting adds them, where this run asked those pages for
    ANOTHER company (`answers`: {posting id: what its page said}) - or None.
    A company that is not on file (merged away), or that nothing was asked
    for, still has its posting's board known when another company linked the
    same posting. Every posting of theirs whose page this run asked adds its
    boards, as resolved_by_posting adds them for a company it asks for (a
    board an earlier one named by an id that agrees adds none), and nothing
    is asked here: the asking goes on after a posting names a board, so the
    first posting's board is not the only one there is."""
    added: list = []
    for r in postings_of(entry):
        said = (answers or {}).get(posting_id(r.get("ref")))
        for b in (said or {}).get("boards") or []:
            if any(_one_board(b, a["ref"]) for a in added):
                continue
            added.append({"type": "paylocity", "ref": b, "element": r.get("element"),
                          "saw": r.get("saw"), "times": r.get("times"), "page": r.get("page"),
                          "hop": r.get("hop"), "mode": r.get("mode"),
                          "posting": posting_address(r.get("ref")),
                          "posting_boards": list(said["boards"])})
    return dict(entry, candidates=list(entry.get("candidates") or []) + added) if added else None


def keep_posted_doubts(reviewed: dict, results: dict, by: str, worklist: str,
                       say=print, answers: dict | None = None) -> tuple:
    """Keep each reader's doubt about a company whose own site names no board
    and links a Paylocity posting AGAIN, in the same words, against the board
    the posting's page named - once the plan has asked that page
    (resolved_by_posting; `results` as it left them, `answers` what each
    posting's page said by its id, asked for whichever company) and before
    it reads any board.

    A POSTING IS NOT A BOARD, so keep_doubts, before the first request, kept
    such a doubt about no board: it held the company by its id and the board
    the readers doubted under no other - in this door, discovery or
    wire_embedded - so after a desk merge, or for any other record naming
    that board, the board was wired (review of the posting change,
    2026-11-23). One journalled ADDITION, under the same label; never the same
    words about the same board twice (new_doubts), and never a doubt the
    owner has settled since: kept now, with a stamp later than his ruling, it
    would stand again. Under the desk lock. Returns (why it stopped or None,
    the files written, the companies whose doubts it kept)."""
    view = {cid: v for cid in reviewed if not board_named(results.get(cid), None)[1]
            and (v := _posted_view(results.get(cid) or {}, answers))}
    results = {**results, **view}
    posted = {cid: words for cid, words in sorted(reviewed.items())
              if not board_named(_site_own(results.get(cid)), None)[1]
              and board_named(results.get(cid), None)[1]}
    wrote, new, settled = [], {}, {}
    if not posted:
        return None, wrote, set()
    with admin.desk_lock():
        try:
            raw = board_proposals.strict(DOUBTS, admin.DATA)
            s = read_stores()
            companies = read_companies()
        except board_proposals.Unreadable as exc:
            return (f"{exc}; no reader's doubt was kept against the board a posting's page "
                    f"names"), wrote, set()
        by_id = {c["id"]: c for c in companies}
        standing_now = standing_doubts(s["doubts"], s)
        for cid, words in posted.items():
            mine = [d for d in s["doubts"].get(cid) or []
                    if str(d.get("why") or "").strip() == words]
            if mine and not any(d in (standing_now.get(cid) or []) for d in mine):
                settled[cid] = mine
        pairs = board_proposals.workable_pairs(companies, s["found"])
        new = new_doubts({c: w for c, w in posted.items() if c not in settled}, results,
                         by_id, s["doubts"], raw, by, pairs)
        if new:
            if len(new) > journal.BLAST:
                say(f"{len(new)} reader doubts in one journal entry is over its "
                    f"{journal.BLAST}-record limit. The count and every company, before the "
                    f"write: {', '.join(sorted(r['id'] for r in new.values()))}. So the write "
                    f"is confirmed.")
            bad = admin.save_decisions(
                DOUBTS, dict(raw, **new), DOUBT_ACTION, by=by, force=len(new) > journal.BLAST,
                why=(f"{many(len(new), 'reader doubt')} kept against the board a Paylocity "
                     f"posting's page names, about companies whose own site names no board and "
                     f"links the posting: kept about the company before the wiring door's plan "
                     f"asked anything, and against the board once the plan had asked the "
                     f"posting's page, before it read any board (worklist {worklist})"))
            if bad:
                return (f"the doubts file would refuse the readers' doubts against the board a "
                        f"posting's page names: {_without_tail(bad)}; they stand about the "
                        f"company alone"), wrote, set()
            wrote.append(f"data/{DOUBTS}")
    fresh = {r["id"] for r in new.values()}
    say(f"READERS' DOUBTS ABOUT A BOARD A POSTING NAMES {len(posted)} - their site names no "
        f"board and links a Paylocity posting, so each doubt is kept against the board the "
        f"posting's page named, before any board is read ({len(fresh)} new, "
        f"{len(posted) - len(fresh)} already on file or settled):")
    for cid in sorted(posted):
        name = (by_id.get(cid) or {}).get("name") or (results.get(cid) or {}).get("name") or cid
        board, _kind, _ref = board_named(results.get(cid), by_id.get(cid))
        if cid in settled:
            words = settled_words(settled[cid], s["ruled"].get(cid))
        elif cid in fresh:
            words = "it holds this board for any company whose site names it, while it stands"
        else:
            words = "already on file in the same words about this board"
        say(f"  {'KEPT' if cid in fresh else 'HAD':<5} {str(name)[:28]:<30} "
            f"{str(board or '-')[:44]:<46} {words}")
    return None, wrote, fresh


class Stopped(Exception):
    """The plan stopped after its first request, before any board was read:
    its words say why."""


def cmd_plan(a) -> int:
    if not callable(getattr(verify_boards, "proven", None)):
        print("verify_boards.proven is not in this checkout, so CHECK 2 (the board "
              "itself names the company) cannot be run and nothing may be planned "
              "for wiring. Nothing was read and nothing was written.")
        return 2
    out = pathlib.Path(a.out)
    if out.exists():
        print(f"{out} already exists. A worklist is frozen: a look may already have "
              f"been read against it. Give the new plan a new name.")
        return 2
    try:
        inside = out.resolve().is_relative_to(admin.DATA.resolve())
    except OSError:
        inside = False
    if inside:
        print("a worklist does not belong in data/: the nightly job commits "
              "everything there. Write it to a scratch folder.")
        return 2
    try:
        results, files = load_results(a.results)
    except (OSError, ValueError) as exc:
        print(f"could not read the finder's results: {exc}")
        return 2

    by = (a.by or "").strip()
    if (a.doubts or by) and (not by.startswith("agent:") or len(by) <= len("agent:")
                             or "@" in by):
        print("--doubts keeps each doubt the moment it is given, through the journal, "
              "under the agent's own label: give --by agent:<label> (a handle, never an "
              "address). Nothing was read and nothing was written.")
        return 2
    reviewed = {}
    if a.doubts:
        try:
            reviewed = json.loads(pathlib.Path(a.doubts).read_text())
        except (OSError, ValueError) as exc:
            print(f"could not read --doubts: {exc}. Nothing was read and nothing was written.")
            return 2
        if not isinstance(reviewed, dict) or not all(
                isinstance(k, str) and isinstance(v, str) and v.strip()
                for k, v in reviewed.items()):
            print("--doubts is one JSON object: a company's id, then the doubt in words. "
                  "Nothing was read and nothing was written.")
            return 2
        unknown = sorted(set(reviewed) - set(results))
        if unknown:
            # a doubt about a company this plan will not look at would be
            # dropped without a word, and the board it was about wired later
            print(f"--doubts names {', '.join(unknown[:6])}, which the finder's results do "
                  f"not hold. Nothing was read and nothing was written.")
            return 2
        reviewed = {cid: reader_words(words) for cid, words in reviewed.items()}
    # EVERY STORE A BOARD IS HELD AGAINST, read before anything else: a file
    # that cannot be read would hold nothing, and every board a refusal, a
    # doubt or a row waiting on the owner stood against would plan as WIRE
    try:
        stores = read_stores()
    except board_proposals.Unreadable as exc:
        print(f"{exc}. A refusal, a reader's doubt, a row waiting on the owner or an "
              f"Acquisitions row that cannot be read cannot hold its board, so nothing may "
              f"be planned. Nothing was read and nothing was written.")
        return 2
    # the records the checks are judged against, and what the public board
    # shows, read as strictly: read as empty, every doubt was journalled as
    # naming "no company on file" and none reached the rows waiting for him
    try:
        companies = read_companies()
        board = read_board()
    except board_proposals.Unreadable as exc:
        print(f"{exc}. Nothing was read and nothing was written.")
        return 2

    # THE WORKLIST'S NAME IS TAKEN BEFORE THE FIRST REQUEST. The file is
    # written at the very end, after every board has been read; a folder that
    # is not there, or a name somebody else took meanwhile, used to be found
    # out at that last line and threw every read away. Opening it for
    # exclusive creation now proves the folder, the permission and the name
    # in one step, and what is left behind if the plan dies is taken back.
    try:
        with open(out, "x"):
            pass
    except FileExistsError:
        print(f"{out} already exists. Give the new plan a new name.")
        return 2
    except OSError as exc:
        print(f"the worklist cannot be written to {out} ({exc.strerror or exc}). "
              f"Nothing was read. Make the folder first, or name another.")
        return 2
    part = out.with_name(out.name + ".part")
    done, kept_new, fresh = False, False, set()
    try:
        if reviewed:
            stop, wrote, fresh = keep_doubts(reviewed, results, by, out.name)
            kept_new = f"data/{DOUBTS}" in wrote
            if wrote:
                print(f"written by {by}: {', '.join(wrote)} and the journal "
                      f"(data/admin_journal.jsonl, with data/journal_archive/ "
                      f"when it rolls). Commit them together: the doubts stand from now, "
                      f"whatever becomes of this plan.")
            if stop:
                print(f"\nSTOPPED before the first request: {stop}. Nothing was read.")
                return 1
            # read again: the plan judges every row against the files as the
            # doubts just left them (and the words just put on the rows)
            try:
                stores = read_stores()
            except board_proposals.Unreadable as exc:
                print(f"\nSTOPPED before the first request: {exc}. Nothing was read.")
                return 1
            print()
        have = sum(1 for e in results.values()
                   if any(c.get("type") != POSTING for c in e.get("candidates") or []
                          if isinstance(c, dict)))
        posted = sum(1 for e in results.values() if postings_of(e))
        print(f"{len(results)} companies in the finder's results, {have} with a board "
              f"named on their own site"
              + (f", {posted} with a Paylocity posting linked there" if posted else ""))
        for f in files:
            made = _when(f.get("generated"))
            days = (dt.datetime.now().astimezone() - made).days if made else None
            if days is None or days > 3:
                # the boards are read again here; the pages are not. CHECK 1
                # is as old as the finder's run, and a careers page can change
                print(f"NOTE: {f['file']} was written "
                      f"{'at an unknown time' if days is None else f'{days} days ago'}; "
                      f"check 1 is only as fresh as the finder's run")
        print()
        numbers: dict = {}
        pages: dict = {}
        posted_pages: dict = {}
        kept_posted = []

        def after_postings(resolved, answers):
            # the readers' doubts against the board a posting's page named,
            # once the plan has asked it (keep_posted_doubts)
            said: list = []
            stop_p, wrote_p, kept_p = keep_posted_doubts(
                reviewed, resolved, by, out.name, say=lambda s: (said.append(s), print(s)),
                answers=answers)
            if wrote_p:
                kept_posted.extend(sorted(kept_p))
                print(f"written by {by}: {', '.join(wrote_p)} and the journal "
                      f"(data/admin_journal.jsonl, with data/journal_archive/ "
                      f"when it rolls). Commit them together: these doubts hold the board a "
                      f"posting names from now, whatever becomes of this plan.")
            if stop_p:
                raise Stopped(stop_p)
            if said:
                print()
            if not wrote_p:
                return None
            try:
                return read_stores()["doubts"], kept_p
            except board_proposals.Unreadable as exc:
                raise Stopped(f"{exc}, after the readers' doubts were kept against the board a "
                              f"posting's page names") from None
        try:
            rows = plan(results, companies, board, reviewed=reviewed, stores=stores,
                        numbers=numbers, fresh=fresh, pages=pages, postings=posted_pages,
                        after_postings=after_postings if reviewed else None)
        except Stopped as exc:
            print(f"\nSTOPPED once the postings their sites link were asked, before any board "
                  f"was read: {exc}. No worklist was written.")
            return 1
        n = counts(rows)
        doc = {"made": MADE, "version": VERSION, "generated": admin.now(),
               "doubted_by_a_reader": sorted(reviewed),
               # the readers' own words, redacted like every row; the plan kept
               # each one in data/board_doubts.json before it asked anything
               "reader_doubts": {cid: words for cid, words in sorted(reviewed.items())},
               "doubts_by": by or None,
               # every Workable account number this run followed, and the slug
               # it found (or null): apply holds a Workable board beside any
               # number on file that is not here
               "workable_numbers": numbers,
               # what each Paylocity board's own page this plan asked stated,
               # by the board's exact spelling: a row's page_ref and the
               # addresses a WIRE row leans on (leans_on) are leaned on in apply
               # only where this says them too
               "page_addresses": pages,
               # what each Paylocity posting's page this plan asked named: a
               # WIRE row found by way of a posting is wired in apply only where
               # this says its posting's page named that one board
               "posting_boards": privacy.redact_deep(_encodable(posted_pages)),
               "ruling": ("owner, 2026-11-18: wire only when the company's own website "
                          "points to the board AND the board itself names the company; "
                          "anything doubtful goes to Boards we found; giants skipped"),
               "results": files, "counts": n, "rows": rows}
        # ASCII, like every data file here (admin.write_atomic): it cannot
        # fail to encode on any machine, and every character comes back.
        # Written whole under another name and then moved, so a worklist is
        # either all there or not there.
        part.write_bytes((json.dumps(doc, indent=1) + "\n").encode("ascii"))
        os.replace(part, out)
        done = True
    finally:
        if not done:
            part.unlink(missing_ok=True)
            try:
                if out.stat().st_size == 0:
                    out.unlink()        # only ever our own empty placeholder
            except OSError:
                pass
    print(f"\nplan: wire {n['wire']}, hold {n['hold']}, {skipped_words(n)}")
    print(f"frozen in {out}")
    # what the plan wrote is the readers' doubts (above) and nothing else: the
    # rest WILL BE written, and only by the write the look prints
    print("nothing is wired or filed yet: the WIRE rows above will be wired, and the HOLD "
          "rows filed for the owner, when this worklist is applied with --write"
          + ("; the readers' new doubts were kept before the first request, and stand "
             "whatever becomes of it" if kept_new else
             "; no reader's doubt was new - each was already on file in the same words, as "
             "READERS' DOUBTS says" if reviewed else "")
          + (f"; and {many(len(kept_posted), 'doubt')} about a company whose site only links a "
             f"Paylocity posting {'was' if len(kept_posted) == 1 else 'were'} kept against the "
             f"board the posting's page names, before any board was read" if kept_posted
             else ""))
    print(f"next: python3 scripts/wire_found.py apply {out} --by agent:<label>")
    return 0


# ----------------------------------------------------------------- the apply

def load_worklist(path: str) -> tuple[dict, str]:
    """(the worklist, the sha256 of its bytes). Refuses anything else."""
    raw = pathlib.Path(path).read_bytes()
    doc = json.loads(raw)
    if not (isinstance(doc, dict) and doc.get("made") == MADE
            and doc.get("version") == VERSION and isinstance(doc.get("rows"), list)):
        raise ValueError(f"{path} is not a worklist this `wire_found.py plan` wrote")
    for row in doc["rows"]:
        if not isinstance(row, dict) or row.get("action") not in ("WIRE", "HOLD", "SKIP") \
                or not isinstance(row.get("id"), str):
            raise ValueError(f"{path} has a row that is not WIRE, HOLD or SKIP")
    words = doc.get("reader_doubts")
    if not isinstance(words, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in words.items()):
        # every plan writes it, empty when nobody doubted anything: a file
        # without it cannot say which of its rows a reader stood against
        raise ValueError(f"{path} does not carry its readers' doubts (reader_doubts)")
    if any(not v.strip() for v in words.values()):
        # a doubt with no words holds nothing, and would be read as none
        raise ValueError(f"{path} carries a reader's doubt with no words in it")
    numbers = doc.get("workable_numbers")
    if not isinstance(numbers, dict) or not all(
            isinstance(k, str) and (v is None or isinstance(v, str)) for k, v in numbers.items()):
        # apply holds a Workable board beside any number on file this plan did
        # not follow, and a file that does not say which it followed cannot
        raise ValueError(f"{path} does not say which Workable account numbers its plan "
                         f"followed (workable_numbers)")
    pages = doc.get("page_addresses")
    if not isinstance(pages, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in pages.items()):
        # what each board's own page stated, which apply compares by: a file
        # that does not say it, or says it in another shape, says nothing
        # apply may lean on
        raise ValueError(f"{path} does not carry what the boards' own pages stated as "
                         f"page_addresses {{board: address}}")
    posted = doc.get("posting_boards")
    if not isinstance(posted, dict) or not all(
            isinstance(k, str) and isinstance(v, list) and all(isinstance(b, str) for b in v)
            for k, v in posted.items()):
        # what each posting's page named, which a board found by way of a
        # posting is wired by: a file that does not say it says nothing apply
        # may wire such a board on
        raise ValueError(f"{path} does not carry what the Paylocity postings' own pages named "
                         f"as posting_boards {{posting: [board]}}")
    for row in doc["rows"]:
        leans = row.get("leans_on", {})
        if not isinstance(leans, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in leans.items()):
            raise ValueError(f"{path} has a row whose leans_on is not {{board: address}}")
    return doc, hashlib.sha256(raw).hexdigest()


def row_keys(row: dict) -> list:
    """Every key a planned row's board is known by: its own, and for a
    Workable board its site asks for by number, the number's (board_keys)."""
    keys = {board_key(row.get("type"), row.get("ref")),
            *_also_keys(row.get("type"), row.get("ref"))}
    if row.get("account"):
        keys.add(board_key("workable", row["account"]))
    return sorted(keys)


def row_refs(row: dict) -> list:
    """Every address a planned row's board is known by: its ref, and for a
    Paylocity board the /All/ address its own page stated."""
    return board_proposals.board_refs(row.get("type"), row.get("ref"), row.get("page_ref"))


def wire_problem(row: dict, by_id: dict, holders: dict, ruled: dict,
                 proposals: dict, twice: set, shown: dict,
                 now: dt.datetime, held_for: dict | None = None) -> tuple[str, str] | None:
    """(code, words) for a WIRE row that must be left alone, or None.

    Not a second plan: nothing is fetched and no board is asked again. Two
    kinds of question. First, does the row carry what the plan only ever
    writes on a WIRE row - both checks, a dated read with postings on it, a
    size under the giants' line - and does nothing in the worklist itself
    stand against it (a reader's doubt), because a row that cannot show them
    is not one this door wires, however it came to say WIRE. Second,
    everything that can have MOVED between the plan and this moment: a
    person wired the company by hand, corrected its website or its name,
    recorded a parent, a note or a refusal, or gave the same board to
    somebody else; a reader's doubt was kept since; or the company was put
    in front of a person since (`held_for`: the worklist's reader doubts, the
    standing doubts and what is waiting, each as it reads NOW).
    """
    held_for = held_for or {}
    cid = row["id"]
    kind, ref = row.get("type"), row.get("ref")
    c1, c2 = row.get("check_1") or {}, row.get("check_2") or {}
    judged = row.get("judged") if isinstance(row.get("judged"), dict) else {}
    n = _count(row.get("postings"))
    # (check 2 of a Workday board is a sample of its postings, never `stated`:
    # the owner's ruling of 2026-11-27)
    shown_2 = (isinstance(c2.get("sample"), dict) if kind == "workday"
               else bool(c2.get("stated")))
    # check 2 stands on a name the board stated (a Workday board's: on a sample
    # of its postings) - or, on an adp board alone, on a website it stated and
    # no name (the owner's ruling of 2026-11-27)
    on_site = by_website(row) and isinstance(c2.get("site"), str) \
        and bool(verify_boards._adp_website(c2.get("site"))) \
        and not c2.get("names") and c2.get("stated") is False
    # ...or, on a listed family, on the company's own website where the board
    # names nobody; and a confirmed empty list is a read (the owner's rulings
    # of 2026-11-29: by_own_website, empty_list - each asked again below)
    on_own = by_own_website(row)
    giant = row.get("giant") if isinstance(row.get("giant"), dict) else {}
    empty_ok = (n == 0 and isinstance(row.get("empty_list"), dict)
                and row.get("titles") == []
                and empty_list(kind, c2, shown.get(cid, 0), giant.get("read") or 0) is not None)
    if ref_problem(kind, ref) or not c1.get("page") or c1.get("on_their_site") is not True \
            or STRENGTH.get(c1.get("element"), 2) >= 2 \
            or c2.get("ok") is not True \
            or not ((c2.get("names") and shown_2) or on_site or on_own) \
            or (c2.get("by") == "own-website" and not on_own) \
            or (c2.get("by") == "name-form" and not by_name_form(row)) \
            or not (n or empty_ok) or not row.get("read_at") \
            or not isinstance(row.get("titles"), list) \
            or not isinstance(judged.get("name"), str) \
            or not isinstance(judged.get("also_known_as"), list):
        return "evidence", ("the row does not carry both checks, what they were judged "
                            "against and a live read with postings on it")
    if numbered(kind, ref):
        return "evidence", ("the board is written as a Workable account number, which "
                            "reads and does not open; a board is wired by its slug")
    # A BOARD FOUND BY WAY OF A POSTING IS WIRED ONLY AS THE PLAN RECORDED ITS
    # PAGE (owner, 2026-11-23). Check 1 is then "their site links a posting,
    # and that posting's page names exactly one board" - and which board that
    # page named is the plan's answer from the network, which reaches apply only
    # through the worklist: the row's check_1 and the plan's own record of every
    # posting page it asked (posting_boards). Both must say this posting's page
    # named this one board, and nothing else, and the look prints it; a row
    # whose check 1 quotes a posting and says nothing of its page, or a posting
    # that is not a posting's own address on Paylocity, is left alone.
    posting = c1.get("posting")
    if posting is not None or c1.get("posting_boards") is not None \
            or (kind == "paylocity" and _QUOTES_A_POSTING.search(str(c1.get("saw") or ""))):
        named = (held_for.get("postings") or {}).get(posting) if isinstance(posting, str) else None
        if kind != "paylocity" or not posting_address(posting) or not isinstance(named, list):
            return "evidence", (f"check 1 says their site links a posting "
                                f"({str(posting or c1.get('saw'))[:160]}), and the plan recorded "
                                f"no answer from that posting's own page on {POSTING_HOST} "
                                f"(posting_boards): a board found by way of a posting is wired "
                                f"only on what the plan was told - plan again")
        if named != [ref] or c1.get("posting_boards") != named:
            return "evidence", (f"the plan recorded that the posting's page "
                                f"({posting[:160]}) names "
                                + (" and ".join(show("paylocity", b)[:120] for b in named[:3])
                                   or "no board")
                                + f", and the row is {show(kind, ref)[:120]}: a board found by "
                                  f"way of a posting is wired only where its page named that "
                                  f"one board - plan again")
        # ...and the posting is the one check 1's own sighting on their page
        # quotes: another posting the plan asked (another company's) names
        # another board, and its record agrees with itself
        saw_id = _POSTING_ID.search(str(c1.get("saw") or ""))
        if not saw_id or saw_id.group(1) != _POSTING_ID.search(posting).group(1):
            return "evidence", (f"check 1's own sighting on their page "
                                f"({str(c1.get('saw'))[:160]}) does not quote the posting the row "
                                f"names ({posting[:160]}) - plan again")
        # ...and every OTHER posting of theirs the plan asked named this board
        # or none, as the plan recorded each page (blind review of the Apply
        # change, 2026-11-24: the door asks on after a posting names a board,
        # and two postings naming different boards are held)
        others = c1.get("postings_asked")
        if not isinstance(others, list) or not all(posting_address(p) for p in others) \
                or posting_id(posting) not in {posting_id(p) for p in others}:
            return "evidence", (f"check 1 does not say which postings their site links the plan "
                                f"asked (postings_asked), the posting it quotes "
                                f"({posting[:160]}) among them: a board found by way of a "
                                f"posting is wired only where every posting asked named it or "
                                f"none - plan again")
        recorded = held_for.get("postings") or {}
        for p in others:
            said_p = recorded.get(p)
            if not isinstance(said_p, list):
                # NO RECORD OF ITS PAGE: it refused, could not be read or failed
                # on the day (a closed one is recorded naming none:
                # posting_boards_of), and the plan wires past none of those
                # (blind review of the asking-on change, 2026-11-24)
                return "evidence", (f"the plan recorded no answer from the page of another "
                                    f"posting their site links ({p[:160]}): a page that refused "
                                    f"or could not be read leaves which board it is on unknown, "
                                    f"and a board found by way of a posting is wired only where "
                                    f"every posting asked named it or none - plan again")
            if any(not _one_board(b, ref) for b in said_p):
                return "evidence", (f"the plan recorded that the page of another posting their "
                                    f"site links ({p[:160]}) names "
                                    + " and ".join(show("paylocity", b)[:120] for b in said_p[:3])
                                    + f", and the row is {show(kind, ref)[:120]}: two postings "
                                      f"whose pages name different boards are held - plan again")
    # AN ADDRESS ONLY THE ROW SAYS IS NEVER LEANED ON (eighth blind review,
    # 2026-11-22): a row's page_ref clears holds and records in apply, so it is
    # leaned on only where the plan recorded that page stating it - for this
    # write alone, printed in the look: it goes on file nowhere, neither in the
    # wired record's note nor on a filed row (note_for, queue_rows; review 10's
    # repair, 2026-11-23: page_addresses is a worklist field too, and an edit
    # setting both planted an address every door after read as on file)
    pages = held_for.get("pages") or {}
    if kind == "paylocity" and row.get("page_ref") is not None \
            and pages.get(spelling(kind, ref)) != row.get("page_ref"):
        return "evidence", (f"the row says its own page states its address is "
                            f"{str(row.get('page_ref'))[:160]}, and the plan recorded no such "
                            f"answer from that page (page_addresses): an address only the "
                            f"row says is never leaned on")
    # ...NOR ONE THE PLAN NEVER ASKS (review 10, 2026-11-23): the plan asks the
    # page of a board named without its /All/ id or its tenant's name and of no
    # other (addressed_by_page), so a page_ref on a board known by both is the
    # worklist's alone - edited in with page_addresses, it put a second /All/
    # id on the record for every door after (the note says no address now)
    if kind == "paylocity" and row.get("page_ref") is not None \
            and _whole(board_proposals.board_refs(kind, ref)):
        return "evidence", (f"the row says its own page states its address is "
                            f"{str(row.get('page_ref'))[:160]}, and {show(kind, ref)} is "
                            f"already named by its /jobs/All/ id and its tenant's name: the "
                            f"plan asks no such board's page, so an address only the worklist "
                            f"says is never leaned on - plan again")
    total = _count(row.get("board_total"))
    # (the giants skip is lifted only for a company on the owner's list of
    # 2026-11-29, roles.SLED_GIANTS - by the row's own id, asked of the list
    # as it reads now - and its row must say so and carry sales-family
    # openings only)
    lifted = giant_lifted(cid) and isinstance(row.get("giant"), dict)
    if (n >= GIANT or (total or 0) >= GIANT) and not lifted:
        return "giant", GIANT_WHY
    if isinstance(row.get("giant"), dict) and not giant_lifted(cid):
        return "giant", (f"{GIANT_WHY} (the row says the giants skip is lifted for it, and it "
                         f"is not on the owner's list of {roles.SLED_GIANTS_RULING})")
    if giant_lifted(cid) and (not lifted or any(
            roles.giant_drops(cid, t) for t in row.get("titles") or [] if isinstance(t, str))):
        return "evidence", (f"{roles.SLED_GIANTS.get(cid)} is kept sales-family roles only "
                            f"(owner, {roles.SLED_GIANTS_RULING}), and the row does not say so "
                            f"or carries an opening that is no seller's - plan again")
    if kind in PARTIAL and total is None:
        return "size", (f"{PARTIAL[kind]}, and the row carries no total for the board, so "
                        f"it was never shown to be under {GIANT} postings")
    # THE COUNT IS HELD TO THE TITLES IT CAME WITH. A plan keeps the first
    # SAMPLE of the openings it read, and only openings: a row edited to
    # "postings 1" with no titles, or with a logo's file name for its one
    # title, was wired as "1 posting read" (second review, 2026-11-19).
    titles = row["titles"]
    if len(titles) != min(n, SAMPLE) or any(
            not isinstance(t, str) or not t.strip()
            or roles.not_a_listing(t, judged["name"],
                                   *[str(x) for x in judged["also_known_as"]])
            for t in titles):
        return "evidence", (f"the row's titles do not bear out its {many(n, 'opening')}: a "
                            f"plan keeps the first {SAMPLE} of the openings it read, each "
                            f"one an opening - not a logo's file name, a talent pool or a "
                            f"template")
    keys = row_keys(row)
    if cid in twice or any(k in twice for k in keys):
        return "twice", "the worklist lists this company or this board more than once"
    # AN ACCOUNT ONLY THE ROW SAYS IS NEVER LEANED ON (review 9, 2026-11-23).
    # A row's `account` is the Workable number their site asks for the board
    # by: below, the board meets the owner's holds, its holders and the rows
    # waiting for the company under that number's key too, and the record's
    # note says it, which every door after reads back as a pair on file. Taken
    # at the worklist's word, an edited `account` waived the company's own
    # unruled row for another board - and the row dropped off his queue - and
    # put Workable's words on a greenhouse record. So it is leaned on only for
    # a Workable row, in digits, where the plan's own record of the numbers it
    # followed or a pair on file opens it under this very slug (account_tie),
    # and the look prints how. (Listed twice under it, above, a row is still
    # left alone: that only ever holds.) That is enough to HOLD by. The
    # number goes into the note only on more (account_noted), and a row
    # waiting under it is taken for this board only by a pair on file (below):
    # the worklist's workable_numbers alone ties an edited account to any slug.
    if row.get("account") and not account_tie(row, held_for.get("numbers"),
                                              held_for.get("pairs_on_file")):
        acct = str(row.get("account"))[:40]
        return "evidence", (
            f"the row says their site asks for the board as Workable account {acct}, and "
            + (f"{show(kind, ref)} is not a Workable board" if kind != "workable" else
               "that is not an account number as the plan writes one (digits, as text)"
               if not isinstance(row.get("account"), str)
               or not _DIGITS.fullmatch(row["account"]) else
               f"neither the plan's record of the numbers it followed (workable_numbers) nor "
               f"anything on file opens that account under apply.workable.com/{ref}")
            + ": an account only the row says is never leaned on - plan again")
    # A READER'S DOUBT IN THIS WORKLIST IS NEVER WIRED. A doubted row carries
    # every piece of evidence a WIRE row does - both checks passed, which is
    # why it took a reader to doubt it - so a worklist edited from HOLD to
    # WIRE for it used to be wired, with the doubt still in its own header.
    doubted = held_for.get("doubted") or {}
    if cid in doubted:
        return "doubted", (f"a reader checking the plan doubted it: "
                           f"{str(doubted[cid] or '').strip()[:200] or '(no words)'}; a "
                           f"doubted board is the owner's to rule on")
    # "Verify with a real fetch immediately before writing; stored counts go
    # stale." A worklist is planned and applied in one sitting. One left over
    # from another day would wire boards on the strength of a read nobody
    # would now call live, so its rows are left alone and the plan is run
    # again. The limit is the queue door's own (board_proposals.MAX_AGE_HOURS):
    # a board is wired, and a board is filed, on reads of the same freshness.
    old = board_proposals.stale_read(row["read_at"], now)
    if old:
        return "stale", (f"the live read is {old}; a board is read again before "
                         f"it is wired - plan again")
    c = by_id.get(cid)
    if c is None:
        return "gone", "the company is no longer on file"
    now_ats = c.get("ats") or {}
    was = row.get("was") or {}
    if now_ats.get("type") == kind and now_ats.get("ref") == ref:
        return "done", "already reads from this board"
    if now_ats.get("type") not in WAITING or \
            {"type": now_ats.get("type"), "ref": now_ats.get("ref")} != \
            {"type": was.get("type"), "ref": was.get("ref")}:
        return "moved", (f"its board on file changed since the plan: was "
                         f"{show(was.get('type'), was.get('ref'))}, now "
                         f"{show(now_ats.get('type'), now_ats.get('ref'))}")
    if c.get("out_of_scope"):
        return "moved", "it was ruled out of scope since the plan"
    # THE TWO CHECKS THEMSELVES, against the record as it reads now. A
    # website on file that turned out to be another company's of the same
    # name, or a record renamed, used to be wired all the same - with a note
    # quoting the old site as "their page".
    was_aka = sorted(str(x) for x in judged["also_known_as"])
    if c.get("name") != judged["name"] or _akas(c) != was_aka:
        return "moved", (f'its name on file changed since the plan: the board\'s name was '
                         f'judged against "{judged["name"]}"'
                         + (f' (also {", ".join(was_aka)})' if was_aka else "")
                         + f', and the record now reads "{c.get("name")}"'
                         + (f' (also {", ".join(_akas(c))})' if _akas(c) else "")
                         + " - plan again")
    # CHECK 2 IS ASKED AGAIN, OF THE RECORD AS IT READS NOW (review 10,
    # 2026-11-23). The row's `judged` was held to the record, and the board's
    # names to neither: a row moved to another company - its id, its `judged`
    # and its check 1 page set to T Co's - wired X Co's board to T Co though
    # the row's own check 2 said the board names "X Co", and the note and
    # board_owner said "X Co" on T Co's record. The strict judge (no request)
    # is asked again with the names the row says the board states, and the
    # name the note and board_owner quote must be one of them.
    # ON AN ADP BOARD PASSED ON ITS WEBSITE (the owner's ruling of 2026-11-27)
    # it is the website that is asked again: the site the row says the board
    # stated, held to the website on file NOW, by the same judge and the same
    # second lock as the plan (site_proof) - a record whose website or name
    # changed since, or a row moved to another company, is not wired on it.
    judge = getattr(verify_boards, "proven", None)
    if on_own:
        # ON THE COMPANY'S OWN WEBSITE (the owner's ruling of 2026-11-29): every
        # condition is asked again of the record and the file as they read
        # now - its website, the records sharing its domain - and the site it
        # turns on must be the one the plan quoted
        now_2 = website_counts(kind, cid, c, c1, {"names": [], "stated": False,
                                                  "site": c2.get("site")}, n, by_id)
        if not (now_2 and now_2["ok"]
                and now_2["evidence"]["site"] == c2["website"].get("site")):
            return "evidence", ("check 2 does not stand on their own website as the record "
                                "and the file read now: "
                                + (str(now_2["why"])[:240] if now_2 else
                                   "the ruling does not reach this board") + " - plan again")
        again = {"ok": True}
    elif by_name_form(row):
        # A NAME IN ANOTHER FORM (the owner's ruling of 2026-11-29) is asked
        # again by name_form() itself, of the names the row says the board
        # states and the record as it reads now; the names to record must be
        # the ones it says, and the door's own conditions hold again
        said_names = c2["names"] if isinstance(c2.get("names"), list) else []
        if not said_names or c2.get("name") not in said_names:
            return "evidence", ("the row does not say which names the board states: check 2 "
                                "is not shown for this row - plan again")
        now_2 = form_proof(kind, cid, c, {"names": [str(x) for x in said_names],
                                           "stated": True, "site": c2.get("site")}, by_id)
        if not (now_2 and now_2["ok"] and sorted(now_2["alias"]) == sorted(
                str(x) for x in c2["alias"])):
            return "evidence", ("check 2 does not show the board's name is this company's in "
                                "another form as the record reads now: "
                                + (str(now_2["why"])[:240] if now_2 else
                                   "the name-form ruling does not reach this board")
                                + " - plan again")
        again = {"ok": True}
    elif on_site:
        said = {"kind": kind, "names": [], "stated": False, "site": c2["site"],
                "site_stated": True, "how": c2.get("how")}
        again = judge(c, said) if callable(judge) else None
        if isinstance(again, dict) and again.get("ok") is True \
                and site_proof(kind, c, said, again) is None:
            again = {"ok": False, "why": (f"the judge passed it on a website that is not the one on "
                                          f"file now ({c.get('website') or 'none'})")}
    else:
        said_names = c2["names"] if isinstance(c2["names"], list) else []
        if not said_names or c2.get("name") not in said_names:
            return "evidence", (f'the row says the board names "{str(c2.get("name"))[:80]}", which '
                                f'is not a name it says the board states: check 2 is not shown '
                                f'for this row - plan again')
        # A WORKDAY ROW IS ASKED AGAIN BY THE WORKDAY RULE, over the sample the
        # row says was read - never as `stated`, which would pass its names by
        # the whole-board rule past the sample's own conditions (one entity, two
        # postings at least, nothing unread)
        asked_2 = ({"kind": "workday", "names": [str(x) for x in said_names], "stated": False,
                    "how": c2.get("how"), "sample": c2.get("sample")} if kind == "workday" else
                   {"names": [str(x) for x in said_names], "stated": True,
                    "how": c2.get("how")})
        again = judge(c, asked_2) if callable(judge) else None
    if not (isinstance(again, dict) and again.get("ok") is True
            and (kind != "workday" or again.get("sampled") is True)):
        return "evidence", ("check 2 does not prove the board is this company's as the record "
                            "reads now: "
                            + (str(again.get("why") or "the strict judge said no")[:240]
                               if isinstance(again, dict) else
                               "verify_boards.proven is not in this checkout")
                            + " - plan again")
    # NOTHING BUT THE DOOR'S OWN WORDS IS READ BACK FROM THE NOTE (review 10,
    # 2026-11-23). The note quotes the page check 1 names and the name check 2
    # quotes, word for word, and every door after reads "asks for it as
    # Workable account N; its postings open under ..." (workable_pairs) and
    # "its own page states its address is ..." (stated_addresses) back out of
    # any note: an edited check_2.name, or a page on their own host carrying
    # those words, planted a pair on a greenhouse record - and the next plan,
    # unedited, waived another company's own unruled row by it - or a second
    # address on a Paylocity record. So the note is built as it will be
    # written, and those words must be found in it exactly as the door's own
    # part of it says them (which says no Paylocity address at all: note_for).
    if note_apart(row, bool(row.get("account")) and bool(account_noted(
            row, held_for.get("numbers"), held_for.get("pairs_on_file")))):
        return "evidence", ("the page check 1 quotes, or the name check 2 quotes, would put "
                            "into the record's note words every door after reads back as a "
                            "Workable account's slug or a Paylocity board's address, which the "
                            "door did not say - plan again")
    if not page_belt._same_site(c1["page"], c.get("website") or ""):
        return "moved", (f"the page that pointed at the board, {c1['page']}, is not on the "
                         f"website now on file ({c.get('website') or 'none'}) - plan again")
    # ...AND A PHENOM SITE'S HOST, held to the website as it reads now (blind
    # review of 2026-11-27): the plan holds a site off their domain, and a
    # website edited between the plan and the write - given a path, or moved
    # to a sibling host - passed the page's test above and was wired past it
    off = ats.phenom_off_site(ref, c.get("website")) if kind == "phenom" else None
    if off:
        return "moved", (f"the Phenom site {short(ref)} is not shown to be on their own domain as "
                         f"the record reads now: {off} - plan again")
    off = ats.ibmcareers_off_site(ref, c.get("website")) if kind == "ibmcareers" else None
    if off:
        return "moved", (f"the IBM careers search is not shown to be their board as the record reads "
                         f"now: {off} - plan again")
    owned = ownership_on_file(c)
    if owned:
        return "moved", f"since the plan, {owned[0]}"
    if str(c.get("ats_note") or "").strip():
        return "moved", "a note about its board was put on file since the plan"
    v = ruled.get(cid)
    p = proposals.get(f"board:{cid}")
    if (isinstance(v, dict) and not v.get("accept")) or \
            (isinstance(p, dict) and p.get("status") == "rejected"):
        return "moved", "a board was refused for it since the plan"
    # DISCOVERY'S DOUBT AND THE ACQUISITIONS QUEUE, asked again: the readers
    # read a plan for hours, and a slug suspect or an Acquisitions row
    # recorded in that window used to be wired past (second review,
    # 2026-11-19). A WIRE row was planned only for a company in neither.
    sus = (held_for.get("suspects") or {}).get(cid)
    if sus:
        return "moved", f"discovery doubted a board for it since the plan ({sus[:160]})"
    if cid in (held_for.get("acquisitions") or {}):
        said_q = held_for["acquisitions"][cid]
        return "moved", ("it entered the Acquisitions queue since the plan"
                         + (f": {said_q[:160]}" if said_q else ""))
    # A DOUBT KEPT SINCE THE PLAN, and a queue row put in front of a person
    # since. A worklist planned before the readers' doubt stays fresh for a
    # day, and so does the code its look printed: applied after the doubted
    # plan, it wired the board both readers doubted, and the row filed for the
    # owner dropped off his desk (the queue hides a company on a board). The
    # doubt is kept when it is GIVEN (plan --doubts), so every worklist meets
    # it here, whichever was planned first.
    stands = (held_for.get("standing") or {}).get(cid) or []
    if stands:
        return "standing", "since the plan, " + "; and ".join(
            doubt_words(d, ((held_for.get("reaches") or {}).get(cid) or (None, None))[1])
            for d in stands)
    # the board held for the owner under ANY company's id (held_boards): a
    # refused one, a doubted one, a door-filed one - under either Workable key.
    # A record on file on a Workable number whose slug this is (`number`) is
    # the board's holder, and is said as one below.
    owner_holds = held_for.get("boards") or {}
    reading = {i for k in keys for i in holders.get(k, [])}
    pl, refs = kind == "paylocity", row_refs(row)
    # what the pages of boards on file stated, for this row alone where it and
    # the worklist both say it (leaned): a record's, a held board's
    lean = leaned(row, pages) if pl else {}
    if pl:
        # A PAYLOCITY BOARD MEETS THE OWNER'S HOLDS BY EVERY ADDRESS ON BOTH
        # SIDES (paylocity_relation): the same board as the plan does, and any
        # it cannot tell apart from one is left alone (sixth blind review,
        # 2026-11-22: a hold at a bare /List/2115 was walked past) - a held
        # board known, for this row, by what its own page stated when the plan
        # asked it (holds_by_page; eighth blind review, 2026-11-22)
        met = []
        for h in owner_holds.get("paylocity") or []:
            if h["id"] == cid:
                continue
            a = lean.get(spelling("paylocity", h.get("ref")))
            h_refs = list(dict.fromkeys([*_held_refs(h), a])) if a else _held_refs(h)
            rl = board_proposals.paylocity_relation(refs, h_refs)
            if rl == "same" and not board_proposals.paylocity_ids_agree(refs, h_refs):
                rl = "kinds"            # the tenant's name alone (refused_first)
            if rl == "same":
                met.append(h)
            elif rl in ("tenant", "unknown", "kinds"):
                return h["code"], (f"{h.get('refusal') or h['words']}; and "
                                   + relation_words(rl, show(kind, ref), h["board"], refs,
                                                    h_refs, row.get("page_said"))
                                   + " - plan again, and the plan holds it for the owner")
    else:
        met = [h for k in keys for h in (owner_holds.get("keys") or {}).get(k) or []]
    for h in met:
        if h["id"] == cid or (h["code"] == "number" and h["id"] in reading):
            continue
        if h["code"] == "refused":
            mine, whose = refusal_tie(h, c, by_id, held_for.get("duplicates"),
                                      held_for.get("dismissed"))
            if not mine:
                # another company's refusal: the plan files it for the owner
                return h["code"], (f"since the plan, {h.get('refusal') or h['words']} - "
                                   f"{whose}: plan again, and the plan holds it for the "
                                   f"owner with the refusal quoted")
            return h["code"], (f"since the plan, {h['words']}; it is taken for this "
                               f"company's because {whose} - tell the owner")
        return h["code"], f"since the plan, {h['words']}"
    # a Workable account held under a number the plan never followed, beside
    # a board that states one of the names it goes by, or found for a company
    # that goes by one (its name or an also_known_as, as on file now: blind
    # review, 2026-11-21)
    for code, words in named_holds(owner_holds, kind, c2.get("names") if c2.get("stated") else [],
                                   cid, _their_names(c)):
        return code, f"{words} - plan again"
    seen = {tuple(x) for x in row.get("waiting_seen") or []
            if isinstance(x, list) and len(x) == 2}
    # THE KEYS A ROW WAITING FOR THE COMPANY MAY BE TAKEN FOR THIS BOARD BY are
    # the board's own, and a waiting Workable number's slug where a pair ON
    # FILE says it (waiting_keys, below) - nothing the worklist alone says.
    # Review 10, 2026-11-23: the repair of review 9 took a row waiting under
    # the row's account where check 1's own sighting asked by that number and
    # the worklist's workable_numbers opened it under this slug - and
    # check_1.saw is a worklist field like the other two: edited with them,
    # the company's own unruled row was waived, it dropped off his queue and
    # the note planted the pair. The account still holds (above).
    clearing = set(row_keys({"type": kind, "ref": ref}))
    for w in (held_for.get("waiting") or {}).get(cid) or []:
        if w.get("filed"):
            # filed by a door, on a doubt: his until he rules, whatever board
            f = w["filed"]
            return "queued", (f"{w['board']} is in the owner's queue ({w['store']}), filed "
                              f"{f.get('on') or '?'} by {f.get('by') or '?'} with its doubt, "
                              f"and a board filed there is his to settle")
        if isinstance(w.get("proposed"), dict) and (w.get("store"), w.get("key")) in seen:
            # pending in Agent proposals when the plan was made, and passed by
            # it (consider held it only after the blind review of 2026-11-21):
            # his to settle, whatever the plan saw
            return "waiting", (f"{w['board']} is waiting in Agent proposals for it"
                               + (f" (\"{w['proposed']['why'][:160]}\")"
                                  if w["proposed"].get("why") else "")
                               + "; the plan saw it and did not hold it, and a board waiting "
                                 "on a person is his to settle")
        if (w.get("store"), w.get("key")) not in seen:
            return "waiting", (f"{w['board']} was put in front of a person in {w['store']} "
                               f"since the plan, and is his to settle")
        if pl and w.get("type") == "paylocity":
            # THE PLAN PASSES A WAITING ROW ONLY AS THIS VERY BOARD, BY AN ID
            # THAT AGREES (consider): a worklist saying it saw one tied by less
            # - the tenant's name alone - is not taken at its word (eighth
            # blind review, 2026-11-22). AND BY ADDRESSES ON FILE ALONE (review
            # 10, 2026-11-23): the board as the row spells it, beside the row
            # waiting as the file keeps it (its ref and the page_ref filed with
            # it) - never the /All/ address the worklist says the find's own
            # page states (page_ref, page_addresses: both worklist fields),
            # which an edit set to the waiting row's own address, and the
            # company's own unruled row was waived, dropped off his queue, and
            # the note planted that address for every door after. (What the
            # worklist says may still HOLD: where it shows the two apart, or
            # not shown one, the row is left alone as before.)
            w_refs = board_proposals.board_refs("paylocity", w.get("ref"), w.get("page_ref"))
            own = board_proposals.board_refs(kind, ref)
            rl = board_proposals.paylocity_relation(refs, w_refs)
            by_all = rl == "same" and board_proposals.paylocity_ids_agree(refs, w_refs)
            by_own = board_proposals.paylocity_relation(own, w_refs) == "same" \
                and board_proposals.paylocity_ids_agree(own, w_refs)
            if not (by_own and by_all):
                return "waiting", (
                    f"{w['board']} is waiting in {w['store']} for it, and "
                    + (f"only the address the worklist says {show(kind, ref)}'s own page "
                       f"states ({str(row.get('page_ref'))[:160]}) ties the two by an id, "
                       f"and nothing on file says it: the worklist's word takes no row off "
                       f"his queue; a board waiting on a person is his to settle - tell the "
                       f"owner (his ruling on that row settles it)"
                       if by_all else
                       (relation_words("kinds" if rl == "same" else rl, show(kind, ref),
                                       w["board"], refs, w_refs, row.get("page_said"))
                        if rl != "apart" else f"it is another board than {show(kind, ref)}")
                       + "; a board waiting on a person is his to settle"))
        elif not waiting_keys(w, held_for.get("pairs_on_file")) & clearing:
            # ANY OTHER WAITING ROW ONLY AS THIS VERY BOARD, under a key it is
            # known by (consider): the plan holds a company beside a different
            # board waiting on a person and records none in waiting_seen, so a
            # worklist saying it saw one - another platform's board, or a row
            # of another platform beside a Paylocity board - is not taken at
            # its word (review of the eighth blind review's fixes, 2026-11-22:
            # re-checked only for a Paylocity row beside a Paylocity board, an
            # edit wired past the company's own unruled row for another board,
            # and the row dropped off his queue). BY KEYS APPLY MAY LEAN ON
            # (review 9, 2026-11-23, its repair, and review 10): the board's
            # own (`clearing`, above), and a waiting Workable number's slug
            # only where a pair on file says it - never the worklist's own
            # workable_numbers, nor the row's `account`, nor check 1's
            # sighting, each of which an edit writes: together they waived the
            # company's own unruled row under that number (they still hold:
            # held_boards and the holders read them)
            asked_by = isinstance(row.get("account"), str) \
                and w.get("key") == board_key("workable", row["account"])
            return "waiting", (
                f"{w['board']} is waiting in {w['store']} for it, and it is not shown to be "
                f"{show(kind, ref)}: "
                + (f"it is the Workable account number the row says their site asks for the "
                   f"board by, and nothing on file opens that number under "
                   f"apply.workable.com/{ref} - the numbers the plan followed and what check "
                   f"1 saw are the worklist's word, which takes no row off his queue; a board "
                   f"waiting on a person is his to settle - tell the owner"
                   if asked_by else
                   f"the two meet under no key apply may know either by (its own, or a "
                   f"Workable number's slug a pair on file says); a board waiting on a person "
                   f"is his to settle - plan again"))
        elif split := number_split(w, clearing, worklist_slugs(held_for)):
            # ...AND NOT WHERE THE WORKLIST'S WORD FOR THE NUMBER IS ANOTHER SLUG
            # (review 11, 2026-11-23): the pair on file ties the number to this
            # board and the plan followed it to another, so the row is neither
            # (number_split, as consider holds it). The worklist's word holds
            # here - its workable_numbers, and any row's own account (review
            # 11's low: an edit dropping the number from workable_numbers left
            # another row saying it, unread, and the row was waived); it never
            # clears.
            return "waiting", (
                f"{w['board']} is waiting in {w['store']} for it, and it is not shown to be "
                f"{show(kind, ref)}: the file opens Workable account {_number(w.get('ref'))} "
                f"under apply.workable.com/{split[0]}, and the worklist says the plan followed "
                f"that number to apply.workable.com/{split[1]}, so which board the row is "
                f"cannot be told; a board waiting on a person is his to settle - plan again")
    if pl:
        # a record on file whose Paylocity board is this one, or that its
        # addresses do not tell apart from it (consider; fifth and sixth blind
        # reviews, 2026-11-22) - on file since the plan, or not asked by the
        # plan that made the row
        # what a record's own page stated, for the one row whose plan was
        # compared by it and says so (leans_on), where the worklist's
        # page_addresses says it too, and while the record still reads the
        # board that page is of (eighth blind review, 2026-11-22: taken from
        # the worklist's word alone, an invented address cleared a record)
        on_file = []
        for o, o_refs in (held_for.get("paylocity_records")
                          or board_proposals.paylocity_records(list(by_id.values()))):
            if o["id"] == cid or o["id"] not in by_id:
                continue
            a = lean.get(spelling("paylocity", (o.get("ats") or {}).get("ref")))
            on_file.append((o, list(dict.fromkeys([*o_refs, a])) if a else o_refs))
        recs = [(o, record_relation(refs, o_refs)) for o, o_refs in on_file]
        same = [o for o, rl in recs if rl == "same"]
        if same:
            return "moved", f"{show(kind, ref)} is now on file as the board of {same[0]['name']}"
        for rl in RECORD_HOLDS:
            others = [o for o, r_ in recs if r_ == rl]
            if others:
                words = records_words(rl, refs, others, show(kind, ref), row.get("page_said"),
                                      refs_of={o["id"]: o_refs for o, o_refs in on_file})
                return "moved", f"{words} - plan again"
    else:
        held = [by_id[i]["name"] for i in dict.fromkeys(i for k in keys
                                                         for i in holders.get(k, []))
                if i != cid and i in by_id]
        if held:
            return "moved", f"{show(kind, ref)} is now on file as the board of {held[0]}"
    if n < shown.get(cid, 0):
        return "moved", (f"the public board now shows {many(shown[cid])} for it, more than "
                         f"the {n} this board read - plan again")
    return None


# a Workable account's words as the door writes them (board_proposals.ACCOUNT_WORDS,
# what workable_pairs reads back), with what leads into them on a held row's
# doubt ("...; their site asks for it as ...")
_ACCOUNT_LEAD = re.compile(r"(?:;\s*)?(?:their site\s+)?"
                           + board_proposals.ACCOUNT_WORDS.pattern)


def held_words(row: dict, numbers: dict | None, pairs: dict | None) -> tuple:
    """(a HOLD row's doubt - its queue_row's identity_why - as it may be
    filed, [the words taken out of it]).

    Every door after reads "asks for it as Workable account N; its postings
    open under apply.workable.com/<slug>" in a filed row's doubt as a pair on
    file (board_proposals.workable_pairs), and leans on that pair to take a
    row waiting under the number for the slug's board. So a held row files
    those words only of its own board's number where account_noted shows it
    (the plan writes them there: consider), or of a pair the file already
    says; any other such words in the worklist's doubt are taken out, as a
    queue row's page_ref always is (queue_rows). Repair of review 9,
    2026-11-23: an edit appended them to a greenhouse row's doubt, the write
    filed them, and the next plan, unedited, wired past another company's own
    unruled row by that pair."""
    q = row.get("queue_row") if isinstance(row.get("queue_row"), dict) else {}
    words = q.get("identity_why")
    if not isinstance(words, str):
        return words, []
    own = (row["account"], row.get("ref")) if row.get("account") \
        and account_noted(row, numbers, pairs) else None
    removed = []

    def keep(m):
        if (m.group(1), m.group(2)) == own or (pairs or {}).get(m.group(1)) == m.group(2):
            return m.group(0)
        removed.append(m.group(0).lstrip("; "))
        return ""
    while True:                         # what is left can spell the words again
        left = _ACCOUNT_LEAD.sub(keep, words)
        if left == words:
            return words, removed
        words = left


# why a held row of a company the worklist lists more than once is not filed
# (decide): the plan writes one row a company, so which of them is the plan's
# cannot be told, and the look and the write would each take a different one
LISTED_TWICE = ("the worklist lists this company more than once, and which of its rows the "
                "plan wrote cannot be told - plan again")


def queue_row_apart(row: dict) -> str | None:
    """Why a HOLD row's queue row is not the row's own, in words, or None.

    The plan writes the queue row of a held board from the row itself: its
    company, its board as the site spelled it, the page that named it. Filed
    as the worklist says it, an edited queue row put another board on the
    owner's card (and held it for every company after), or one company's
    board and doubt on another's card, while the look printed each row's own
    line (review 10, 2026-11-23). So a queue row is filed only where its
    company, its board and its page are the row's."""
    q = row.get("queue_row")
    if not isinstance(q, dict):
        return None                     # file_found says what is wrong with it
    f = q.get("found") if isinstance(q.get("found"), dict) else {}
    if q.get("id") != row.get("id"):
        return (f"its queue row is filed for {str(q.get('id'))[:60]!r}, not for the row's own "
                f"company - plan again")
    if (f.get("type"), f.get("ref")) != (row.get("type"), row.get("ref")):
        return (f"its queue row files {show(f.get('type'), f.get('ref'))[:120]} where the row "
                f"holds {show(row.get('type'), row.get('ref'))[:120]} - plan again")
    page = (row.get("check_1") or {}).get("page") if isinstance(row.get("check_1"), dict) \
        else None
    if q.get("page") != page:
        return (f"its queue row names the page {str(q.get('page'))[:120]} where check 1 names "
                f"{str(page)[:120]} - plan again")
    return None


def queue_rows(holds: list, standing: dict | None = None,
               numbers: dict | None = None, pairs: dict | None = None) -> list:
    """What to file for these held boards, each stamped with ITS row's read,
    and carrying every reader's doubt that stands for its company NOW.

    One stamp per row. The queue row carries no time of its own, so there is
    nothing to drift from the one this door judges the row by: a worklist
    whose reads are a month old cannot file them as today's.

    A DOUBT KEPT SINCE THE PLAN GOES ON THE ROW. His ruling on a row filed
    after a doubt was kept settles that doubt, so the row has to show him its
    words: a worklist planned before the readers spoke files its rows with
    the words of that day. They are said of THIS row (ON_THIS_ROW), never in
    words about a row that is not there yet.

    NO PAYLOCITY ADDRESS IS FILED (review 10's repair, 2026-11-23). Every
    door after meets the board by a filed row's `page_ref` - held_boards, the
    refusals, the waiting rows, and stated_addresses once the owner accepts
    the row - and the /All/ address a page stated reaches apply only through
    the worklist: its `page_ref` and its page_addresses are both worklist
    fields, so an edit setting both filed an address beside a bare /List/
    board, and the next plan, unedited, never asked that board's page and
    wired the very board, found for another company, past the owner's
    unruled row of it (the eighth blind review's rule, "only where
    page_addresses records it", was the worklist agreeing with itself). A
    held board's page is asked by the plan that needs it (holds_by_page).
    NOR IS AN ACCOUNT ONLY THE ROW SAYS: a Workable account's words go into
    the filed doubt only where held_words lets them (`numbers`, the
    worklist's workable_numbers, and `pairs`, the pairs said on file).
    """
    out = []
    for r in holds:
        q = r.get("queue_row")
        if not isinstance(q, dict):
            out.append(q)
            continue
        q = dict(q, read_at=r.get("read_at"))
        q.pop("page_ref", None)
        words = held_words(r, numbers, pairs)[0]
        if isinstance(words, str):
            q["identity_why"] = words
            more = [d for d in (standing or {}).get(r["id"]) or []
                    if str(d.get("why") or "").strip() not in words]
            if more:
                q["identity_why"] = words + "".join(
                    "; " + doubt_words(d, ON_THIS_ROW) for d in more)
        out.append(q)
    return out


def note_for(row: dict, today: str, noted: bool = False) -> str:
    """Both checks in one line, kept on the record as ats_note - and, for a
    Workable board their site asks for by number, the number: nothing else on
    file would say which account the site embeds if the slug stopped
    answering. Said only where `noted` (account_noted showed it): every door
    after reads those words back as a pair on file, so the worklist's own
    workable_numbers alone never writes them (repair of review 9,
    2026-11-23).

    NEVER A PAYLOCITY ADDRESS (review 10's repair, 2026-11-23). The note
    said "its own page states its address is <the row's page_ref>", which
    board_proposals.stated_addresses reads back for every door after - and a
    row's page_ref, with the page_addresses it must agree with, is the
    worklist's word alone: an edit setting both put an /All/ address on a
    bare /List/ record, the next plan, unedited, never asked that board's
    page (records_by_page asks only a record with no /All/ id), read the
    very board found for a second company as "apart" and wired it. A record
    at a bare /List/ address is compared by asking its own page, in the plan
    that needs it (records_by_page; seventh blind review, 2026-11-22)."""
    c1 = row["check_1"]
    read_on = str(row.get("read_at") or "")[:10]
    asks = account_words(row) if noted else ""
    # (an adp board passed on its website says the site it links, the
    # owner's ruling of 2026-11-27: check_2_words)
    return (f"wired {today}: {pointer(c1, full=False)}"
            + (f", and {asks}" if asks else "")
            + f"; {check_2_words(row)}{sampled_words(row['check_2'], row.get('type'))}; "
            + f"{many(row['postings'])} read"
            + (f" {read_on}" if read_on and read_on != today else "")
            # (the owner's rulings of 2026-11-29, said where they shaped the row)
            + (f" (an empty list, confirmed: the board states their name; ruling of "
               f"{WEBSITE_RULING})" if isinstance(row.get("empty_list"), dict) else "")
            + (f" (a giant kept sales-family roles only: owner, {roles.SLED_GIANTS_RULING})"
               if isinstance(row.get("giant"), dict) else ""))


def note_apart(row: dict, noted: bool) -> bool:
    """Would the row's own words - the page check 1 quotes, the name check 2
    quotes - put into the record's note anything every door after reads back
    as a pair or an address on file (board_proposals.ACCOUNT_WORDS,
    PAGE_WORDS) beyond what the door's own part of the note says? The note
    as it will be written, against the same note with those two quoted as
    nothing (review 10, 2026-11-23) - and with no Workday sample, whose
    words are the row's too (review of 2026-11-28)."""
    bare = dict(row, check_1=dict(row["check_1"], page="their site"),
                check_2=dict({k: v for k, v in row["check_2"].items() if k != "sample"},
                             name="-", site="-"))
    real, own = note_for(row, "0000-00-00", noted), note_for(bare, "0000-00-00", noted)
    return any(rx.findall(real) != rx.findall(own)
               for rx in (board_proposals.ACCOUNT_WORDS, board_proposals.PAGE_WORDS))


def wire_record(c: dict, row: dict, today: str, noted: bool = False) -> None:
    """What wiring a WIRE row writes on its company's record - here and in
    discover_ats.through_the_door, one definition: the board, both checks in
    one line on ats_note, and the name the board uses where it spells the
    company another way. `noted` is decide()'s word (its "noted") that the
    note says the row's Workable account number (account_noted)."""
    c["ats"] = {"type": row["type"], "ref": row["ref"]}
    c["ats_note"] = note_for(row, today, noted=noted)
    # as act_board_proposal does: the same company under its legal form
    # ("Acme, Inc.") is recorded, so the name the board really uses is on
    # file and is not doubted a second time
    stated = str(row["check_2"].get("name") or "").strip()
    if stated and stated.lower() != str(c.get("name") or "").lower():
        c["board_owner"] = stated
    if by_name_form(row):
        # THE BOARD'S NAME IS RECORDED AS ONE OF THE COMPANY'S NAMES
        # (the owner's name-form ruling, 2026-11-29): the alias every
        # door already reads, so the name is never doubted again
        c["also_known_as"] = _akas(c) + [a for a in row["check_2"]["alias"]
                                         if a not in _akas(c)]


def decide(doc: dict, companies: list, by: str, now: dt.datetime,
           stores: dict | None = None, board: dict | None = None) -> dict:
    """What applying this worklist would do against the data as it is now.
    `stores` is read_stores() and `board` read_board() as cmd_apply read
    them; left out, each is read here, and a file that cannot be used raises
    rather than hold nothing."""
    s = _stores(stores)
    by_id = {c["id"]: c for c in companies}
    # a record holding a Workable NUMBER the plan followed holds the slug too,
    # and so does one whose number and slug are said together on file
    # (workable_pairs; blind review, 2026-11-21)
    resolved = doc.get("workable_numbers") or {}
    pairs = board_proposals.workable_pairs(companies, s["found"])
    numbers = numbers_on_file(companies)
    holders = holders_of(companies, s["found"])
    # under EVERY slug the number is known by: the worklist's word is added
    # to a pair on file, never put in its place (review 10, 2026-11-23: an
    # edited workable_numbers moved a record on the number off the slug the
    # file named, and a second record was wired to the account)
    known = board_proposals.number_slugs(pairs, resolved)
    for number, ids in numbers.items():
        for slug in known.get(number) or []:
            holders[board_key("workable", slug)] += ids
    board = board if board is not None else read_board()
    shown = shown_now(board)
    wires = [r for r in doc["rows"] if r["action"] == "WIRE"]
    holds = [r for r in doc["rows"] if r["action"] == "HOLD"]
    # A COMPANY THE WORKLIST LISTS MORE THAN ONCE - two WIRE rows, two HOLD
    # rows, or one of each - is neither wired nor filed: the plan writes one
    # row a company (review 11's low, 2026-11-23: with two HOLD rows the look
    # printed the last row's board and words, and the write filed the first
    # row's, a board and a doubt nobody was shown, on his card)
    ids = collections.Counter(r["id"] for r in wires + holds)
    keys = collections.Counter(k for r in wires for k in row_keys(r))
    twice = {k for k, n in list(ids.items()) + list(keys.items()) if n > 1}
    # TWO PAYLOCITY ROWS THAT MAY BE ONE BOARD are listed twice too, whatever
    # their keys: one board by its two ids, one with no tenant's name, shares
    # none (sixth blind review, 2026-11-22: two companies naming it by its
    # two ids in one run were both wired)
    pl_rows = [(r["id"], row_refs(r)) for r in wires if r.get("type") == "paylocity"]
    for i, (a_id, a_refs) in enumerate(pl_rows):
        for b_id, b_refs in pl_rows[i + 1:]:
            if board_proposals.paylocity_relation(a_refs, b_refs) != "apart":
                twice |= {a_id, b_id}
    # what stands against a WIRE row now: this worklist's own reader doubts,
    # a doubt kept since, a board held for the owner under any id, a number
    # nobody followed, whatever is waiting on a person for it, and what
    # discovery and the Acquisitions queue say of it
    standing = standing_doubts(s["doubts"], s)
    rows_on_file = board_proposals.rows_by_id(s["found"])
    refusals = _refusals(s)
    reaches = {cid: reach(by_id.get(cid), rows_on_file.get(cid) or [], s["ruled"].get(cid),
                          standing.get(cid), s["doubts"].get(cid), refusals.get(cid))
               for cid in set(standing) | set(doc.get("reader_doubts") or {})}
    held_for = {"doubted": doc.get("reader_doubts") or {},
                "standing": standing, "reaches": reaches, "waiting": _waiting(s),
                "boards": held_boards(standing, s, by_id, resolved, companies, refusals),
                "suspects": _suspects(s),
                "acquisitions": acquisition_doubts(companies, board),
                "duplicates": duplicate_groups(companies, board),
                "dismissed": duplicates_dismissed(),
                "paylocity_records": board_proposals.paylocity_records(companies, s["found"]),
                # what the plan recorded each board's own page stating: a row's
                # page_ref and what it leans on are leaned on only where this
                # says them too
                "pages": doc.get("page_addresses") or {},
                # what the plan recorded each Paylocity posting's page naming: a
                # board found by way of a posting is wired only where this says
                # its page named that one board
                "postings": doc.get("posting_boards") or {},
                # what may tie a Workable number to a slug: a waiting row is
                # taken for a board by the pairs said on file alone (review 10,
                # 2026-11-23), and an account is written into a note by them,
                # or by the plan's own record of the numbers it followed for a
                # row's own account that check 1's own sighting asks by - never
                # the worklist's record alone (account_noted; review 9,
                # 2026-11-23, and its repair)
                "numbers": resolved, "pairs_on_file": pairs,
                # ...and the slug each of its rows opens a number under by its
                # own account: it holds a row waiting under that number beside
                # another slug (worklist_slugs), and clears nothing
                "row_numbers": row_numbers(doc["rows"])}

    wire, left = [], []
    for row in wires:
        problem = wire_problem(row, by_id, holders, s["ruled"], s["proposals"], twice, shown,
                               now, held_for=held_for)
        if problem:
            left.append({"row": row, "code": problem[0], "why": problem[1]})
        else:
            wire.append(row)
    # a queue row that is not its row's own is not filed (queue_row_apart),
    # nor one of a company the worklist lists more than once (above)
    apart = {r["id"]: why for r in holds
             if (why := (LISTED_TWICE if ids[r["id"]] > 1 else queue_row_apart(r)))}
    queued = queue_rows([r for r in holds if r["id"] not in apart], standing, resolved, pairs)
    # asked of the same door the write goes through, so the look and the
    # write cannot disagree about which rows the queue will take
    filing = board_proposals.file_found(queued, by, write=False, force=True,
                                        companies=companies)
    filing = dict(filing, skipped=[{"id": cid, "why": why} for cid, why in apart.items()]
                  + list(filing["skipped"]))
    # THE READERS' DOUBTS THIS WORKLIST CARRIES ARE ON FILE: the plan kept each
    # before it asked anything, in these words. One that is not (taken back,
    # or lost in a merge) is never dropped by a write.
    missing = sorted(cid for cid, words in (doc.get("reader_doubts") or {}).items()
                     if not any(str(d.get("why") or "").strip() == str(words).strip()
                                for d in s["doubts"].get(cid) or []))
    return {"wire": wire, "left": left, "holds": holds, "queued": queued, "filing": filing,
            # what each company to be wired reads as at this moment: the
            # code covers it, so a record corrected after the look is caught
            # even where the correction would still pass
            "on_file": {r["id"]: [by_id[r["id"]].get("name"), by_id[r["id"]].get("website"),
                                  _akas(by_id[r["id"]])] for r in wire},
            # ...and the name each held row's queue row is filed under: its
            # record's (file_found takes `name` from the record), printed in the
            # look and covered by its code (review 11, 2026-11-23: the look
            # printed a HOLD row under the worklist's own `name`, an edit's)
            "held_on_file": {r["id"]: (by_id.get(r["id"]) or {}).get("name") for r in holds},
            # every address apply leans on for a row it wires, printed in the
            # look and covered by its code
            "leans": {r["id"]: lean_lines(r, held_for["pages"]) for r in wire},
            # ...and, for a board found by way of a posting, the posting and the
            # board its page named (wire_problem passed only that one board),
            # and every other posting of theirs the plan asked, with what the
            # plan recorded of its page (that board, or none: wire_problem
            # leaves a row alone where one has no record)
            "postings": {r["id"]: [r["check_1"]["posting"],
                                   list(held_for["postings"].get(r["check_1"]["posting"]) or []),
                                   [[p, held_for["postings"].get(p)]
                                    for p in r["check_1"].get("postings_asked") or []
                                    if posting_id(p) != posting_id(r["check_1"]["posting"])]]
                         for r in wire if (r.get("check_1") or {}).get("posting")},
            # ...and the Workable account number each is asked for by, with
            # what ties it to the slug wired and whether that clears a row and
            # goes into the note (account_said): printed, and covered
            "accounts": {r["id"]: [r["account"], account_said(r, resolved, pairs)]
                         for r in wire if r.get("account")},
            # every row waiting on the owner for a company it wires, each taken
            # for this very board (wire_problem passed it): wired, the company
            # leaves his queue, so the look names each and the code covers it
            # (review 10, 2026-11-23: a waived row was never mentioned)
            "takes": {r["id"]: [[w["store"], w["board"]]
                                for w in held_for["waiting"].get(r["id"]) or []]
                      for r in wire},
            # the wired rows whose note says their account number (account_noted)
            "noted": sorted(r["id"] for r in wire if r.get("account")
                            and account_noted(r, resolved, pairs)),
            # what a held row's doubt files with, and what it is filed without
            # (held_words), as the look prints each
            "held_words": {r["id"]: held_words(r, resolved, pairs) for r in holds},
            "skips": [r for r in doc["rows"] if r["action"] == "SKIP"],
            "standing": standing, "reaches": reaches, "missing": missing,
            "doubts": s["doubts"]}


def _spelled(key) -> str | None:
    """The Paylocity ref a `spelling` key is of, or None for any other key."""
    try:
        ref = json.loads(key[len("paylocity:"):]) if str(key).startswith("paylocity:") else None
    except ValueError:
        return None
    return ref if isinstance(ref, str) else None


def leaned(row: dict, pages: dict | None) -> dict:
    """{exact spelling: address} of what a WIRE row says it was compared by
    (`leans_on`) that the worklist's page_addresses says too: an address only
    one of the two says - a worklist edited to add it - is never leaned on,
    and nor is one under a key that spells no Paylocity board."""
    return {k: a for k, a in (row.get("leans_on") or {}).items()
            if isinstance(a, str) and (pages or {}).get(k) == a and _spelled(k)
            and board_proposals.paylocity_address(a)}


def lean_lines(row: dict, pages: dict | None) -> list:
    """[whose page, address] for every address apply leans on for this row:
    its own page's (page_ref) and the pages of boards on file it was compared
    by (leaned) - each printed in the look, and in the code it prints."""
    out = []
    if row.get("type") == "paylocity" and row.get("page_ref"):
        out.append(["its own page", row["page_ref"]])
    for k, a in sorted(leaned(row, pages).items()):
        out.append([f"the page of {short(_spelled(k))}", a])
    return out


def expect_code(sha: str, d: dict, by: str) -> str:
    """The worklist's own hash, and a hash of what the look said it would do.

    Two halves so a refusal can say WHICH moved: the file, or the data under
    it. Reasons go in as short codes, not sentences - "30 hours old" becomes
    "31 hours old" on its own and must not read as the plan changing.
    """
    filing = set(d["filing"]["added"])
    doing = json.dumps({
        "by": by,
        "wire": [[r["id"], spelling(r["type"], r["ref"]), *d["on_file"][r["id"]]]
                 for r in d["wire"]],
        "left": [[x["row"]["id"], x["code"]] for x in d["left"]],
        # every address apply leans on, as the look printed each
        "leans": sorted([cid, *x] for cid, xs in d["leans"].items() for x in xs),
        # every posting a board found by way of one is wired on, and what its
        # page named
        "postings": sorted([cid, x[0], *x[1], x[2]] for cid, x in d["postings"].items()),
        # every Workable account number it leans on, and what ties each
        "accounts": sorted([cid, *x] for cid, x in d["accounts"].items()),
        # every row waiting on the owner that a wire takes off his queue
        "takes": sorted([cid, *x] for cid, xs in d["takes"].items() for x in xs),
        "file": d["filing"]["added"],
        # what each held row will say in front of the owner: a reader's doubt
        # kept between the look and the write is on it, and opens no old code
        "file_words": sorted([q.get("id"), q.get("identity_why")] for q in d["queued"]
                             if isinstance(q, dict) and q.get("id") in filing),
        # ...and the name each is filed under (its record's), as the look prints it
        "file_names": sorted([str(cid), str(d["held_on_file"].get(cid))]
                             for cid in d["filing"]["added"]),
        "not_filed": sorted(str(s.get("id")) for s in d["filing"]["skipped"]),
        "filing_error": bool(d["filing"]["error"])},
        sort_keys=True)
    return f"{sha[:16]}-{hashlib.sha256(doing.encode()).hexdigest()[:16]}"


def report(doc: dict, d: dict) -> None:
    by_row = {r["id"]: r for r in d["holds"]}
    queued = {q.get("id"): q for q in d["queued"] if isinstance(q, dict)}
    print(f"WIRE {len(d['wire'])} - their own site points to the board, and the "
          f"board names them:")
    for r in d["wire"]:
        print(_line(r, name=d["on_file"][r["id"]][0]))
        for whose, address in d["leans"].get(r["id"]) or []:
            print(f"        leans on what the plan was told: {whose} states its address is "
                  f"{address}")
        if r["id"] in d["postings"]:
            posting, named, others = d["postings"][r["id"]]
            print(f"        leans on what the plan was told: the page of the posting their site "
                  f"links, {posting}, names one board, "
                  + " and ".join(show("paylocity", b) for b in named))
            for other, said_o in others:
                # (wire_problem passes a row only where each has a record: a
                # page that refused or could not be read leaves it alone)
                print(f"        leans on what the plan was told: the page of another posting "
                      f"their site links, {other}, "
                      + ("names no board (it has closed, or names none)" if said_o == [] else
                         "names that board too, " + " and ".join(show("paylocity", b)
                                                                for b in said_o)
                         if said_o else "the plan recorded no answer from its page"))
        if r["id"] in d["accounts"]:
            print(f"        leans on its account number: {d['accounts'][r['id']][1]}")
        for store, board in d["takes"].get(r["id"]) or []:
            print(f"        takes {board}, waiting in {store} for it, as this very board: "
                  f"wired, it leaves his queue")
    if d["left"]:
        print(f"\nLEFT ALONE {len(d['left'])} - planned to wire, and not wired by this run:")
        for x in d["left"]:
            r = x["row"]
            print(f"  {str(r.get('name'))[:28]:<30} "
                  f"{show(r.get('type'), r.get('ref'))[:44]:<46} {x['why']}")
    print(f"\nHOLD {len(d['filing']['added'])} - to the owner's \"Boards we found\", "
          f"each with its doubt:")
    for cid in d["filing"]["added"]:
        # under the name of the company its queue row is filed for, as a WIRE
        # row is printed under the record it writes (review 11, 2026-11-23)
        print(_line(by_row[cid], name=d["held_on_file"].get(cid)))
        plan_words, removed = d["held_words"].get(cid) or (None, [])
        plan_words = str(plan_words or "")
        now_words = str((queued.get(cid) or {}).get("identity_why") or "")
        # WHAT HIS CARD WILL SAY, as it is filed (review 10, 2026-11-23: the
        # look printed the row's doubts, and an edited queue row filed other
        # words in front of him)
        f = (queued.get(cid) or {}).get("found") or {}
        print(f"        files for him {show(f.get('type'), f.get('ref'))}, in these words: "
              f"\"{now_words}\"")
        if now_words != plan_words and now_words.startswith(plan_words):
            print(f"        and, kept since the plan: {now_words[len(plan_words):].lstrip('; ')}")
        # the Workable accounts its doubt files, which every door after reads
        # as pairs on file, and the words no door files (held_words)
        for number, slug in board_proposals.ACCOUNT_WORDS.findall(now_words):
            print(f"        files with it, as a pair every door after reads: Workable account "
                  f"{number} opens under apply.workable.com/{slug}")
        for words in removed:
            print(f"        files it without what the worklist's doubt says of a Workable "
                  f"account nothing here shows: \"{words[:200]}\"")
    if d["filing"]["skipped"]:
        print(f"\nNOT FILED {len(d['filing']['skipped'])} - held, and the queue "
              f"cannot take the row:")
        for s in d["filing"]["skipped"]:
            r = by_row.get(s.get("id")) or {}
            print(f"  {str(r.get('name') or s.get('id'))[:28]:<30} {s['why']}")
    listed = [r for r in d["skips"] if r.get("kind") != "no-candidate"]
    n = counts(doc["rows"])
    print(f"\nSKIPPED {n['skip']}" + (":" if listed else ""))
    for r in listed:
        print(_line(r))
    doubted = doc.get("reader_doubts") or {}
    if doubted:
        # NOT A WRITE: the plan kept these before it asked any board
        names = {r["id"]: r.get("name") for r in doc["rows"]}
        print(f"\nREADERS' DOUBTS {len(doubted)} - on file in data/{DOUBTS}, where the plan "
              f"kept them before it asked any board; nothing here writes them:")
        for cid in sorted(doubted):
            recs = [x for x in d["doubts"].get(cid) or []
                    if str(x.get("why") or "").strip() == str(doubted[cid]).strip()]
            board = (recs[-1].get("board") if recs else None) or "-"
            print(f"  {str(names.get(cid) or cid)[:28]:<30} {str(board)[:44]:<46} "
                  f"{(d['reaches'].get(cid) or (None, ''))[1]}")
    why_not = {s.get("id"): s.get("why") for s in d["filing"]["skipped"]}
    notes = unfiled(doc["rows"], doubted, why_not, d["reaches"])
    if notes:
        print()
        for line in notes:
            print(line)


def cmd_apply(a) -> int:
    by = (a.by or "").strip()
    if not by.startswith("agent:") or len(by) <= len("agent:") or "@" in by:
        print("--by names the agent that planned this, as agent:<label> (a handle, "
              "never an address). A person rules in the admin; this door never "
              "writes as 'owner'.")
        return 2
    try:
        doc, sha = load_worklist(a.worklist)
    except (OSError, ValueError) as exc:
        print(f"could not read the worklist: {exc}")
        return 2
    # REDACTED AS IT IS READ, whoever wrote it. The plan redacts every row,
    # and this door still does not take a file's word for that: what a row
    # says goes into companies.json (the note, the board's stated name) and
    # into the journal, and both are public. The hash above is of the file's
    # own bytes, so the code a look prints still names the file it read.
    doc = privacy.redact_deep(doc)
    kept_by_plan = (f", with data/{DOUBTS} (and data/{board_proposals.FOUND.name} where it "
                    f"put a doubt on a row) that the plan wrote when it kept the readers' "
                    f"doubts" if doc.get("reader_doubts") else "")

    with admin.desk_lock():
        # every store a board is held against, read first and strictly: a
        # file that cannot be read cannot say which boards somebody stood
        # against, and read as empty it holds nothing
        try:
            stores = read_stores()
            read_companies()            # shown to read, before admin reads it
            board = read_board()
        except board_proposals.Unreadable as exc:
            print(f"{exc}. A refusal, a reader's doubt, a row waiting on the owner, an "
                  f"Acquisitions row or a record that cannot be read cannot hold its board, "
                  f"so nothing may be wired or filed. Nothing was written.")
            return 2
        companies = admin.read_companies()
        before = json.loads(json.dumps(companies))
        d = decide(doc, companies, by, dt.datetime.now().astimezone(), stores=stores,
                   board=board)
        code = expect_code(sha, d, by)
        n = counts(doc["rows"])
        print(f"worklist {pathlib.Path(a.worklist).name}, planned {doc.get('generated')}: "
              f"{len(doc['rows'])} rows\n  sha256 {sha}\n")
        report(doc, d)
        n_wire, n_hold = len(d["wire"]), len(d["filing"]["added"])
        tail = f"{skipped_words(n)}" + (f"; left alone {len(d['left'])}" if d["left"] else "") \
            + (f"; not filed {len(d['filing']['skipped'])}" if d["filing"]["skipped"] else "")
        if d["missing"]:
            print(f"\nSTOPPED, and nothing was written: the plan kept "
                  f"{many(len(d['missing']), 'reader doubt')} that "
                  f"{'is' if len(d['missing']) == 1 else 'are'} no longer on file in "
                  f"data/{DOUBTS} ({', '.join(d['missing'][:6])}). A reader's doubt is never "
                  f"dropped by a write: plan again with the same --doubts file, which keeps "
                  f"them again.")
            return 1

        # --- the write, built and asked about before anything lands --------
        today = dt.date.today().isoformat()
        by_id = {c["id"]: c for c in companies}
        for row in d["wire"]:
            wire_record(by_id[row["id"]], row, today, noted=row["id"] in d["noted"])
        force = n_wire > journal.BLAST
        stop = None
        if n_wire:
            stop = admin.validate(companies)
            if not stop:
                _changes, stop = journal.check("companies.json", before, companies, force)
        if not stop and d["filing"]["error"]:
            stop = f"the queue file would refuse the held rows: {d['filing']['error']}"
        if stop:
            print(f"\nSTOPPED, and nothing was written: {stop}")
            return 1
        # A WRITE GOES BY THE CODE ITS LOOK PRINTED, even when nothing would be
        # written now: a doubt kept since the look has changed what the write
        # is, and the old code is refused, not quietly turned into "nothing"
        if not a.write and not n_wire and not n_hold:
            print(f"\nnothing to write: wired 0, held 0, {tail}"
                  + ("; the readers' doubts were kept by the plan" if doc.get("reader_doubts")
                     else ""))
            return 0
        if not a.write:
            print(f"\nwould wire {n_wire}, would hold {n_hold}, {tail}")
            print("LOOKED ONLY. Nothing was written. To write exactly this:")
            print(f"  python3 scripts/wire_found.py apply {a.worklist} --by '{by}' "
                  f"--write --expect {code}")
            return 0
        if not n_wire and not n_hold and (a.expect or "").strip() in ("", code):
            print(f"\nnothing to write: wired 0, held 0, {tail}"
                  + ("; the readers' doubts were kept by the plan" if doc.get("reader_doubts")
                     else ""))
            return 0
        if (a.expect or "").strip() != code:
            given = (a.expect or "").strip()
            if not given:
                why = "--write needs --expect with the code the look printed"
            elif given.split("-")[0] != code.split("-")[0]:
                why = "the worklist file is not the one the look read"
            else:
                why = ("the worklist is the same and the data under it moved since "
                       "the look, so the write would not be what was listed")
            print(f"\nREFUSED, and nothing was written: {why}. Run the look again "
                  f"(without --write), read it, and use the code it prints.")
            return 1

        short_sha = sha[:12]
        if n_wire:
            if force:
                print(f"\n{n_wire} records in one entry is over the journal's "
                      f"{journal.BLAST}-record limit; the count and every name are "
                      f"printed above, so the write is confirmed")
            bad = admin.save_companies(
                companies, ACTION,
                wire_why(d["wire"], short_sha, str(doc.get("generated"))[:16]),
                by=by, force=force)
            if bad:
                print(f"\nSTOPPED: {bad}. Nothing was wired or filed by this write"
                      + (f"; the readers' doubts the plan kept stay on file (data/{DOUBTS})"
                         if doc.get("reader_doubts") else "") + ".")
                return 1
        if n_hold:
            if n_hold > journal.BLAST:
                print(f"\n{n_hold} held rows in one entry is over the journal's "
                      f"{journal.BLAST}-record limit; the count and every name are "
                      f"printed above, so the write is confirmed")
            rep = board_proposals.file_found(
                d["queued"], by, write=True,
                force=n_hold > journal.BLAST, companies=companies,
                why=(f"{many(n_hold, 'found board')} held for the owner: the board did "
                     f"not name the company, or something on file, or a reader, argues "
                     f"with it; each row says which (worklist {short_sha})"))
            if rep["error"] or rep["added"] != d["filing"]["added"]:
                what = (f"the held rows were NOT filed: {rep['error']}" if rep["error"]
                        else f"the queue took {len(rep['added'])} held row(s) where "
                             f"the look listed {n_hold}")
                print(f"\nSTOPPED after the wiring: {many(n_wire, 'board')} "
                      f"{'is' if n_wire == 1 else 'are'} wired, and {what}. "
                      f"Commit data/companies.json and the journal together{kept_by_plan}; "
                      f"then run the look again: it will list what is left.")
                return 1
    print(f"\nwired {n_wire}, held {n_hold}, {tail}")
    changed = ["data/companies.json"] * bool(n_wire) + ["data/embedded_ats.json"] * bool(n_hold)
    print(f"written by {by}: {', '.join(changed)} and the journal (data/admin_journal.jsonl, "
          f"with data/journal_archive/ when it rolls). Commit them together"
          f"{kept_by_plan}.")
    print("Postings appear after the nightly crawl reads the new boards, not before.")
    return 0


def settle_board(given: str) -> tuple | None:
    """(type, ref) of the board `settle --board` names, as the door writes a
    board ("greenhouse/acme", "workday/<tenant>/<pod>/<site>"; doubt_board's
    reading), or (None, None) for "-": the doubts that name no board. None
    when it is neither."""
    given = str(given or "").strip()
    if given == "-":
        return None, None
    kind, ref = doubt_board({"board": given})
    return (kind, ref) if kind else None


def _doubt_line(d: dict) -> str:
    return (f"  {str(d.get('board') or '-')[:44]:<46} kept {d.get('on') or '?'} by "
            f"{d.get('by') or '?'} (--key {d.get('key')}): {str(d.get('why') or '').strip()}")


def cmd_settle(a) -> int:
    """Settle the standing readers' doubts about ONE board of a company, on
    the owner's word.

    ON HIS WORD, AND ONLY THEN. A doubt no ruling of his in Boards we found
    can reach - an older ruling, a company already on a board, one merged
    away, one refused in Agent proposals, one with no row - holds its board
    until he is told and answers. This writes his answer down: one
    journalled ADDITION to data/board_doubts.json, {"<id>@<when>~settled":
    {id, board, settles: [the keys of the doubts it settles], why: his words,
    by, on, at}}, which every reader of the file honours
    (board_proposals.standing_doubts) - this door, discovery and
    wire_embedded.py alike. It rewrites no doubt; admin_undo.py takes it
    back, and the doubts then stand again.

    AND ONLY WHAT HIS WORDS WERE ABOUT (blind review, 2026-11-21). It settled
    every standing doubt of the company: a doubt about greenhouse/settleco,
    which he had answered, and one a later plan kept about lever/settlecob,
    which nobody had shown him - and the next plan wired lever/settlecob. And
    it settled a doubt whose row is on his desk, behind the card his own
    ruling settles it from. So `--board` names the board his words are
    about, as the plan and the look print it (`-`: the doubts that name no
    board), and only doubts about that board (board_key) are settled; a run
    without --write is a look that lists them, and everything left standing,
    and prints the code; --write needs --expect with that code, as apply's
    does; and a doubt whose company has its row in Boards we found (reach
    'row') is refused: his ruling there settles it.
    """
    by = (a.by or "").strip()
    if not by.startswith("agent:") or len(by) <= len("agent:") or "@" in by:
        print("--by names the agent that writes the owner's word down, as agent:<label> (a "
              "handle, never an address): he does not run this himself. Nothing was written.")
        return 2
    cid, words = (a.id or "").strip(), reader_words(a.why)
    if not cid or not words:
        print("settle needs --id (the company) and --why (the owner's words, as he gave "
              "them). Nothing was written.")
        return 2
    board = settle_board(a.board)
    if board is None:
        print("--board is the board the owner's words are about, as the plan prints it: "
              "<type>/<ref> (greenhouse/acme; workday/<tenant>/<pod>/<site>), or - for the "
              "doubts that name no board. Nothing was written.")
        return 2
    kind, ref = board
    key_of = board_key(kind, ref) if kind else None
    named = show(kind, ref) if kind else "no board"
    with admin.desk_lock():
        try:
            raw = board_proposals.strict(DOUBTS, admin.DATA)
            stores = read_stores()
            by_id = {c["id"]: c for c in read_companies()}
        except board_proposals.Unreadable as exc:
            print(f"{exc}. Nothing was written.")
            return 2
        on_file = stores["doubts"].get(cid) or []
        ruling = stores["ruled"].get(cid)
        if not on_file:
            print(f"no reader's doubt about {cid} is on file in data/{DOUBTS} - check the id. "
                  f"Nothing was written.")
            return 1

        # ABOUT THE BOARD as same_board says it, a Workable account number and
        # the slug the file ties it to being one (third blind review,
        # 2026-11-21: a doubt about workable/710855 was "about another board"
        # beside --board workable/archico, the file saying they are one)
        pairs = board_proposals.workable_pairs(list(by_id.values()), stores["found"])

        def about(d):
            return same_board(doubt_board(d), (kind, ref), pairs)
        mine = [d for d in on_file if about(d)]
        everything = board_proposals.standing_doubts({cid: on_file}, stores["ruled"]).get(cid) \
            or []
        candidates = [d for d in everything if about(d)]
        named_keys = list(dict.fromkeys(k.strip() for k in a.key or [] if k and k.strip()))
        standing = [d for d in candidates if not named_keys or d["key"] in named_keys]
        others = [d for d in everything if d not in standing]
        if not mine:
            print(f"no reader's doubt about {cid} is on file about {named}; those on file are "
                  f"about {', '.join(sorted({str(d.get('board') or '-') for d in on_file}))} - "
                  f"give --board as the plan printed it. Nothing was written.")
            return 1
        if not candidates:
            print(f"no reader's doubt about {cid} stands about {named} "
                  f"({settled_words(mine, ruling)})"
                  + (f"; {many(len(others), 'other doubt')} about another board still "
                     f"stand{'s' if len(others) == 1 else ''}" if others else "")
                  + ". Nothing was written.")
            return 0
        code_r, where = reach(by_id.get(cid), board_proposals.rows_by_id(stores["found"]).get(cid)
                              or [], ruling, everything, on_file, _refusals(stores).get(cid))
        if code_r == "row":
            print(f"REFUSED, and nothing was written: {where}. `settle` writes the owner's word "
                  f"only where no ruling of his can reach a doubt; this one is on his desk, and "
                  f"his own card settles it.")
            return 1
        # ONE DOUBT AT A TIME WHERE THERE ARE MORE (third blind review,
        # 2026-11-21). Every standing doubt about the board was settled: the
        # owner's words about one ("it is their own board, not the
        # parent's") settled a later reader's about the same board in other
        # words ("every posting on it is a reseller's"), and the next plan
        # wired it. So where more than one stands about the board, each one
        # his words answer is named by its key.
        unknown = [k for k in named_keys if k not in {d["key"] for d in candidates}]
        if unknown:
            print(f"--key {', '.join(unknown)} is not a standing reader's doubt about {cid} about "
                  f"{named}; those that stand about it are listed with their keys:")
            for d in candidates:
                print(_doubt_line(d))
            print("Nothing was written.")
            return 1
        if len(candidates) > 1 and not named_keys:
            print(f"{many(len(candidates), 'reader doubt')} about {cid} stand about {named}, in "
                  f"words of their own: give --key for each one the owner's words answer (a "
                  f"doubt he was not asked about is not settled by his answer to another):")
            for d in candidates:
                print(_doubt_line(d))
            print("Nothing was written.")
            return 1
        code = hashlib.sha256(json.dumps({
            "id": cid, "board": key_of, "why": words, "by": by,
            "settles": [[d["key"], str(d.get("why") or "")] for d in standing]},
            sort_keys=True).encode()).hexdigest()[:16]
        print(f"{'SETTLE' if a.write else 'WOULD SETTLE'} {many(len(standing), 'reader doubt')} "
              f"about {cid} ({named}), on the owner's word: {words}")
        for d in standing:
            print(_doubt_line(d))
        if others:
            print(f"LEFT STANDING {len(others)} - about another board, or not named by --key, "
                  f"which these words do not settle; each holds its board until the owner "
                  f"answers about it too:")
            for d in others:
                print(_doubt_line(d))
        if not a.write:
            print("LOOKED ONLY. Nothing was written. To write exactly this:")
            print(f"  python3 scripts/wire_found.py settle --id {shlex.quote(cid)} --board "
                  f"{shlex.quote(str(a.board).strip())}"
                  + "".join(f" --key {shlex.quote(k)}" for k in named_keys)
                  + f" --why {shlex.quote(words)} --by {shlex.quote(by)} --write --expect {code}")
            return 0
        if (a.expect or "").strip() != code:
            why = ("--write needs --expect with the code the look printed" if not
                   (a.expect or "").strip() else
                   "the doubts it would settle, or the words, are not the ones the look listed")
            print(f"REFUSED, and nothing was written: {why}. Run the look again (without "
                  f"--write), read it, and use the code it prints.")
            return 1
        at = admin.now()
        key, n = f"{cid}@{at}~settled", 2
        while key in raw:
            key, n = f"{cid}@{at}~settled{n}", n + 1
        rec = {"id": cid, "board": show(kind, ref) if kind else None,
               "settles": [d["key"] for d in standing], "why": words, "by": by,
               "on": dt.date.today().isoformat(), "at": at}
        bad = admin.save_decisions(
            DOUBTS, dict(raw, **{key: rec}), SETTLE_ACTION, by=by,
            why=(f"on the owner's word, {many(len(standing), 'reader doubt')} about {cid} "
                 f"({named}) settled: {words}"))
        if bad:
            print(f"the doubts file would refuse it: {bad}")
            return 1
    print(f"SETTLED {many(len(standing), 'reader doubt')} about {cid} ({named}), on the owner's "
          f"word: {words}")
    print(f"written by {by}: data/{DOUBTS} and the journal (data/admin_journal.jsonl, with "
          f"data/journal_archive/ when it rolls). Commit them together; "
          f"admin_undo.py takes it back.")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="read the boards live and freeze a worklist")
    p.add_argument("--results", action="append", required=True,
                   help="a results file find_site_boards.py wrote (repeatable)")
    p.add_argument("--out", required=True, help="where the frozen worklist goes")
    p.add_argument("--doubts", help="a JSON object {company id: the doubt in words} from "
                                    "the readers who checked an earlier plan; each one is "
                                    "kept in data/board_doubts.json before the plan asks "
                                    "any board, and holds its board for the owner (needs "
                                    "--by)")
    p.add_argument("--by", help="agent:<label>, the author the readers' doubts are kept "
                                "under (required with --doubts)")
    w = sub.add_parser("apply", help="apply a frozen worklist; a look unless --write")
    w.add_argument("worklist")
    w.add_argument("--by", required=True, help="agent:<label>, the author on the journal")
    w.add_argument("--write", action="store_true")
    w.add_argument("--expect", help="the code the look printed; required with --write")
    st = sub.add_parser("settle", help="settle a company's standing readers' doubts about one "
                                       "board - only on the owner's word; a look unless --write")
    st.add_argument("--id", required=True, help="the company the doubts are about")
    st.add_argument("--board", required=True,
                    help="the board his words are about, as the plan prints it (greenhouse/acme; "
                         "- for the doubts that name no board): only doubts about it are settled")
    st.add_argument("--key", action="append",
                    help="a doubt his words answer, by the key the look lists (repeatable); "
                         "needed where more than one doubt stands about the board")
    st.add_argument("--why", required=True, help="the owner's words, as he gave them")
    st.add_argument("--by", required=True, help="agent:<label>, the author on the journal")
    st.add_argument("--write", action="store_true")
    st.add_argument("--expect", help="the code the look printed; required with --write")
    a = ap.parse_args(argv)
    return {"plan": cmd_plan, "apply": cmd_apply, "settle": cmd_settle}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
