#!/usr/bin/env python3
"""Does this job board actually belong to the company we filed it against?

WHY THIS EXISTS

The owner opened a "Founding Account Executive" posting on this board and asked
whether it had anything to do with government. It did not: Concourse, an AI
company for corporate finance teams, backed by a16z. Seven of its postings were
on the public board and one was counted in the headline as a seller wanted.

Somebody found "Concourse" on the NIGP 2026 exhibitor list, searched for an
ATS, found jobs.ashbyhq.com/concourse and wired it. discover_ats.slug_matches
returned TRUE, because the slug does match the name - two entirely different
companies are called Concourse. A name-based check cannot tell them apart, and
that is the failure CLAUDE.md warns about by name: never point a company at
another company's board.

WHAT THIS CHECKS INSTEAD, AND WHY NOT THE OBVIOUS THING

The obvious test - "do the postings mention government?" - is a bad one. Plenty
of genuine govtech companies post "Senior Backend Engineer" with no public
sector vocabulary anywhere in it, so that test would flag hundreds of correct
boards and teach whoever reads the report to ignore it. A check that cries wolf
is worse than no check.

So this asks the boards to identify THEMSELVES. Nearly every board states the
employer's own name somewhere - greenhouse puts company_name on every job,
workable names the account, ashby and lever name the organisation on the
board's own hosted page - and that name is written by the employer rather than
inferred by us. Comparing it to what we have on file is a direct identity
claim rather than a guess.

Where a board states no name, this falls back to the domain the apply links
point at, which is weaker and is reported as weaker. Anything it cannot judge
comes back as "unknown", never as "fine": a check that cannot see is not a
check that passed.

TWO JUDGES, AND ONLY ONE OF THEM MAY WIRE A BOARD UNATTENDED (2026-11-18)

judge() is the forgiving one. It tells a person at the desk whether a board
looks like theirs, so it lets "Tyler" stand for "Tyler Technologies" - and,
because its test is a substring with no floor, it lets "Go" stand for
"Google" too. That is how it has always read the three types that named
their employer before 2026-11-18 (greenhouse, workable, jibe), and three
doors and a finder were built on it, so on those three it is left exactly
as it was.

IT IS NOT FORGIVING ABOUT THE NAMES IT COULD NOT SEE UNTIL THAT DAY. On the
twelve types board_says reads a name on since then, judge() used to answer
"unknown", and the doors treat "unknown" as not proven. Handing those new
names to the substring test would have had the page belt wire a Lever board
calling itself "Jacobs" to "StreetLight Data (Jacobs)", and
wire_embedded --write file it as clean with no person looking (blind review,
2026-11-18). So on those types judge() says "matches" only where proven()
would pass the name; a name that merely contains theirs, or sits inside it,
is still "unknown", as that board always was.

proven() is the strict one. The owner ruled (2026-11-18) that a found board
may be wired without him only when two separate checks agree: the company's
own website points to the board, and THE BOARD ITSELF NAMES THAT COMPANY AS
THE EMPLOYER. proven() is that second check, in code. It passes only a name
the board stated in its own words (board_says' "stated"), only when EVERY
name the board states is the company's, and only on equality once case,
punctuation, a legal form and a trailing country are set aside. Never a
substring, a prefix, a slug or a host. A parent's name, an operating entity's
name, the group's bare name where the record is one country's arm of it, a
board that gives another website as its own, a board that names nobody: each
is a refusal that says why, and a refusal is the owner's queue, not a wiring.
(One unattended run goes past it, on the owner's word of 2026-12-21: the
weekly discovery sweep applies the wiring door's rulings of 2026-11-29 too -
discover_ats.WIRES_ON.)

TWO TYPES ARE EXCEPTIONS, EACH BY THE OWNER'S RULING OF 2026-11-27 AND EACH
ONLY ITS OWN.

WORKDAY states no name for a whole board, only one per posting. On workday,
and only there, a name read off a SAMPLE of its postings is the second check,
by a rule of its own: every posting sampled names this company, as one
Workday company, at least two of them, none unread - and a board naming a
parent or several entities stays held with the names quoted (proven,
_workday_proven). It is asked only inside the wiring door's plan.

ADP ("Yes, the website counts") names nobody to the public; what it shows is
the employer's own website. On adp, and only there, the website the board
links is the second check when it is the website on file - and a board that
is clearly a parent's stays held (proven, _adp_site_proven).

  python scripts/verify_boards.py [--limit 40] [--type greenhouse] [--all]
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import html as html_lib
import json
import pathlib
import re
import sys
import time
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ats  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

# Words a company name carries and a board never bothers to repeat. Stripped
# before comparison so "Tyler Technologies" still matches a board that calls
# itself "Tyler".
NOISE = {"inc", "inc.", "llc", "ltd", "limited", "corp", "corporation", "co",
         "company", "technologies", "technology", "tech", "software",
         "solutions", "systems", "group", "holdings", "labs", "the", "a"}


def squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def core(name: str) -> str:
    """The distinctive part of a name, with the corporate furniture removed."""
    words = [w for w in re.split(r"[^A-Za-z0-9]+", name or "") if w]
    keep = [w for w in words if w.lower() not in NOISE]
    return squash("".join(keep or words))


def host_of(url: str) -> str:
    try:
        return urllib.parse.urlparse(url).hostname or ""
    except ValueError:
        return ""


# ------------------------------------------------------------ the strict name
#
# FOR proven() ONLY. NOISE above is judge()'s list and is deliberately wide:
# it drops "Technologies", "Systems", "Group", so a person at the desk is not
# bothered by "Tyler" against "Tyler Technologies". That width is exactly what
# an unattended wiring cannot have. "Xplor" is not "Xplor Recreation" - it is
# the parent, and its board carries the parent's 22 requisitions. "Zonar" is
# not provably "Zonar Systems". So the strict list holds only what a REGISTERED
# name adds to a brand and nothing a second company could be told apart by.
LEGAL_FORMS = {"inc", "incorporated", "llc", "ltd", "limited", "corp",
               "corporation", "co", "company", "gmbh", "plc", "lp", "llp",
               "pty", "sa", "ag", "bv"}

# One country tag, at the very end of a name: a board that calls itself
# "Acusensus United States" is Acusensus, and "IDEMIA North America" is
# IDEMIA. Each tag keeps what it MEANS, because two names that both carry a
# tag and carry different ones ("Acme US", "Acme Canada") are two offices
# with two boards, not one name spelled twice. Longest first, so "United
# States" is read whole.
GEOGRAPHY = ((("united", "states"), "US"), (("north", "america"), "North America"),
             (("us",), "US"), (("usa",), "US"), (("americas",), "Americas"),
             (("canada",), "Canada"), (("uk",), "UK"))


def strict(name: str) -> tuple[str, str | None]:
    """A name with only its furniture removed: (the name, its country tag).

    Removed, and nothing else: case; punctuation and spacing; a leading
    "the"; the legal form at the END of the name (any number of them, so
    "Pty Ltd" and "Co., Ltd." both go); and one country tag at the end,
    which is handed back rather than thrown away.

    AT THE END ONLY, and that is the point of doing it by words rather than
    by letters. "SA Power Networks" and "Ag Leader" carry a legal-form word
    at the FRONT, where it is part of the name; and the "inc" inside "Brinc"
    is not a word at all (wire_embedded.LEGAL insists on a separator for the
    same reason: without one Brinc loses its own "inc" and is refused its
    own board). And the last word is never removed: a company called
    "Company" keeps its name.

    "US" IS A COUNTRY ONLY IN CAPITALS. Written "Us" it is the pronoun:
    Unite Us is a company on this map, and read as Unite plus a country it
    was the same company as a board calling itself "Unite" - as "Join" was
    "Join Us". "U.S." closes up to "US" first and so still counts.
    """
    words, place = _strict_words(name)
    return "".join(w for w, *_ in words), place


_CLOSE_UP = "[.'`" + chr(0x2019) + "]"


def _strict_words(name: str) -> tuple[list[tuple[str, str, str]], str | None]:
    """strict()'s name word by word - (folded, as written, as written with
    the marks it closed up) - and its country tag: the very words strict()
    joins."""
    # Full stops and apostrophes close up ("Inc." is Inc, "S.A." is SA,
    # "Moody's" is Moodys); every other mark is a space. Letters of any
    # alphabet are kept, so two names in another script cannot both squash
    # to nothing and so to each other.
    raw = str(name or "")
    text = re.sub(_CLOSE_UP, "", raw)
    folded = re.findall(r"[^\W_]+", text.casefold())
    written = re.findall(r"[^\W_]+", text)
    if len(written) != len(folded):       # a script that folds into more words
        written = folded                  # has no capital "US" to be asked about
    # each word as written with the marks that closed it up ("Unitparent.Signal"),
    # where the two spellings agree word for word, else as written
    marked = [m for m in re.findall(r"(?:[^\W_]|" + _CLOSE_UP + r")+", raw) if re.sub(_CLOSE_UP, "", m)]
    if [re.sub(_CLOSE_UP, "", m) for m in marked] != written:
        marked = written
    words = list(zip(folded, written, marked))
    if len(words) > 1 and words[0][0] == "the":
        words = words[1:]

    def shed_legal_form():
        while len(words) > 1 and words[-1][0] in LEGAL_FORMS:
            words.pop()

    place = None
    shed_legal_form()                     # "Acme USA, Inc." -> Acme USA
    for tag, means in GEOGRAPHY:
        if len(words) > len(tag) and tuple(w for w, *_ in words[-len(tag):]) == tag:
            if tag == ("us",) and words[-1][1] != "US":
                continue                  # "Unite Us": a pronoun, not a place
            del words[-len(tag):]
            place = means
            break
    shed_legal_form()                     # "Acme Inc. USA" -> Acme
    return words, place


def _same(board: tuple, ours: tuple) -> bool:
    """A board's strict name is this company's: the same name, and where OUR
    name carries a country, the board's carries that same one. An empty name
    equals nothing.

    WHICH SIDE THE COUNTRY IS ON DECIDES IT. A board that adds a country to
    our name ("Acusensus United States" for Acusensus) is one office of the
    company on file, and what it lists is theirs. The other way round is the
    parent's board: "Esri Canada" is a company of its own on this map, and a
    board that calls itself plain "Esri" is the group's, carrying the whole
    group's roles. A local arm's own site usually links the group's board,
    so the first check passes too and nothing else would have stopped it:
    all 17 names on file that end in a country passed on the bare name
    (blind review, 2026-11-18). Where the bare name really is theirs, a
    person adds it to also_known_as and it passes from then on.
    """
    return bool(board[0]) and board[0] == ours[0] and (
        ours[1] is None or board[1] == ours[1])


def _quoted(names: list) -> str:
    return ", ".join(f'"{n}"' for n in names[:4]) + (
        f" and {len(names) - 4} more" if len(names) > 4 else "")


def _site(url) -> str:
    """The host a website address names - lower case, no "www." - or ""
    when it names none."""
    if not isinstance(url, str) or not url.strip():
        return ""
    u = url.strip()
    try:
        host = urllib.parse.urlparse(u if "//" in u else "//" + u).hostname or ""
    except ValueError:
        return ""
    host = host.lower().rstrip(".").removeprefix("www.")
    return host if re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host) else ""


def _website(company: dict, said: dict) -> tuple:
    """Does the website the BOARD gives as its employer's agree with the one
    on file? ("same" | "other" | None, the board's host, the host on file).

    Ashby and JazzHR boards state the employer's website beside its name,
    typed by the employer. The same site is the same host, or one sitting
    under the other (careers.acme.com and acme.com) - page_belt._same_site's
    rule. None when either side has no website to compare: nothing to
    compare is not a disagreement.
    """
    theirs, ours = _site(said.get("site")), _site(company.get("website"))
    if not theirs or not ours:
        return None, theirs, ours
    same = theirs == ours or theirs.endswith("." + ours) or ours.endswith("." + theirs)
    return ("same" if same else "other"), theirs, ours


def _named(company: dict, said: dict) -> dict:
    """The strict NAME test, which is proven() before it looks at the
    board's stated website. judge() asks this half alone, to tell a name
    that is theirs on a board that gives somebody else's website (a second
    look) from a name that only resembles theirs (not proven)."""
    ours = _clean(company.get("name"))
    aka = company.get("also_known_as")
    aliases = [_clean(a) for a in aka if _clean(a)] if isinstance(aka, (list, tuple)) else []
    names = said.get("names")
    names = [_clean(n) for n in names if _clean(n)] if isinstance(names, (list, tuple)) else []
    how = said.get("how") or "its answer carried no name"

    def no(why: str, name=None) -> dict:
        return {"ok": False, "why": why, "name": name}

    if not strict(ours)[0]:
        return no(f'there is no company name on file to hold the board to '
                  f'(the record says "{ours}")')
    if not names or said.get("stated") is not True:
        loose = names[0] if names else _clean(said.get("name"))
        if loose:
            return no(f'"{loose}" does not count as the board naming its '
                      f'employer ({how}): only a name the board states for '
                      f'itself, over the whole of it, says anything about '
                      f'"{ours}" - never one read off a slug, an address, a '
                      f'host or the first page of a longer board')
        return no(f'the board states no employer name ({how}), so nothing on '
                  f'it says it is "{ours}"')

    mine = [(k, strict(k)) for k in [ours] + aliases]
    whose = {n: next((k for k, key in mine if _same(strict(n), key)), None)
             for n in names}
    foreign = [n for n in names if whose[n] is None]
    if foreign:
        bad, theirs = foreign[0], strict(foreign[0])
        lead = (f'the board calls itself "{bad}"' if len(names) == 1 else
                f'the board states {len(names)} employer names '
                f'({_quoted(names)}) and "{bad}" is one of them')
        known = f'"{ours}"' + (" or any other name on file for them"
                               if aliases else "")
        base = strict(ours)[0]
        # the same name with the countries apart: every such name on file
        # carries a country (or _same would have passed it)
        twins = [key for _, key in mine if theirs[0] and theirs[0] == key[0]]
        if twins and theirs[1] is None:
            reason = (f"the name on file carries a country ({twins[0][1]}) "
                      f"and the board's does not, and a board under the bare "
                      f"name is the whole group's, not that one country's "
                      f"company")
        elif twins:
            reason = ("the same name with a different country on it, which "
                      "is a different office's board")
        elif theirs[0] and (theirs[0] in base or base in theirs[0]):
            reason = ("one name only contains the other, and a name inside "
                      "another name is never taken for the same company")
        else:
            reason = ("a different name, which is what a parent's, an "
                      "operating entity's or another company's board looks "
                      "like")
        return no(f"{lead}, which is not {known}: {reason}", bad)

    # EVERY NAME IS THEIRS, BUT UNDER TWO DIFFERENT COUNTRIES: "Acme US",
    # "Acme Canada" and "Acme UK" on one board is a group hiring for several
    # of its companies at once. Each name alone would pass for "Acme"; the
    # three together say this is not one company's board.
    places = [(n, strict(n)[1]) for n in names if strict(n)[1]]
    if len({p for _, p in places}) > 1:
        odd = next(n for n, p in places if p != places[0][1])
        return no(f'the board states {len(names)} employer names '
                  f'({_quoted(names)}) under different countries '
                  f'({", ".join(sorted({p for _, p in places}))}), "{odd}" '
                  f'among them: one board hiring for several countries\' '
                  f'companies is a group\'s board, and whether it is '
                  f'"{ours}"\'s is a person\'s call', odd)

    aside = ("the same name once case, punctuation, the legal form and a "
             "trailing country are set aside")
    first, match = names[0], whose[names[0]]
    if len(names) > 1:
        why = (f'the board states {len(names)} names ({_quoted(names)}) and '
               f'every one is "{ours}" or another name on file for it')
    elif match != ours:
        why = (f'the board calls itself "{first}", and "{match}" is on file as '
               f'another name for "{ours}"' + ("" if match == first else f": {aside}"))
    else:
        why = (f'the board calls itself "{first}" and the name on file is '
               f'"{ours}": ' + ("the same name" if first == ours else aside))
    return {"ok": True, "why": why, "name": first}


# THE OWNER'S RULING FOR ADP (2026-11-27). His words, on a question card:
# "Yes, the website counts (Recommended)", answering "ADP boards never state
# the employer's name to the public ... What an ADP board does show is the
# employer's own website ... May a matching website count as the second check
# for ADP boards only?", whose option read: "For ADP only: their own site
# links the board, and the board links their website on file. A board that is
# clearly a parent's (Comtech's corporate board for Solacom) stays held."
#
# So on an adp board, and on no other type, proven() passes the website the
# board states (board_says' `site`, where `site_stated` - the adp probe alone
# sets it) when it is the site on file: the same host once "www." is set
# aside (_site), and nothing looser - not a host under the other, not a
# namesake domain. On every other type the website still only refuses, and
# the same statement on one proves nothing.
#
# THE PARENT'S BOARD STAYS HELD, and here is how it is told. The board names
# nobody, so the website on file is all it is held to - and Comtech's
# corporate board, whose logo links comtech.com, links exactly the website on
# file for the record "Comtech (Solacom)" (2026-11-27: www.comtech.com). Two
# things on a record say its website may be somebody else's than the unit's
# own, and either holds the board for a person: a name in brackets ("Comtech
# (Solacom)": a unit inside a group, or a brand beside its company), and a
# website on file that is a page on a site rather than the site
# (www.hydropoint.com/baseline/ for Baseline, HydroPoint's own board being
# its parent's). A board linking ANOTHER website - a parent's - holds with
# both named.
ADP_RULING = "2026-11-27"
#
# AND THE SITE MUST BE THE RECORD'S OWN BY ITS NAME (identity review,
# 2026-11-28). Brackets were the only sign of a parent's site, so a brand or a
# product on its maker's root website passed on the maker's board: "Parkspace
# by BookFlowGo" (bookflowgo.com), "iStrike Alerts" (anythingweather.com),
# "CityView" (municipalsoftware.com) - the Comtech/Solacom shape without the
# brackets. So a pass also needs the site's own name - a label of its host,
# its public suffix set aside - to name the record: one begins the other's
# strict name ("rekor" and "Rekor Systems", "ufainc" and "UFA, Inc."), or it
# is the name's initials ("tft", Task Force Tips; "tma1", Tax Management
# Associates). And as brackets are, so are the other ways a name sets a brand
# beside its maker (" by ", " / ", " - ", square and wide brackets); and a
# name that is one country's arm of a group ("HUB Parking Technology USA")
# passes only on a site whose name says that country too ("zennerusa"), as
# the name rule (_same) refuses the group's bare name for it. A bracket that
# is the name's own acronym or its own website ("LiveView Technologies (LVT)",
# "ROC (Rank One Computing)", "With (bewith.io)") names no unit, and the
# site's name may name either. A website on file, or a link the board gives,
# that is only the site's home page, or the site in English or for the US
# ('/en/', '/en-us/', '/us/', IBM's '/us-en', '/index.html'), is the site;
# any other page - a country's ('/ca/', '/en-ca/'), a unit's ('/hr/', the
# board's logo linking '/brands/other-unit/') - is that arm's, unit's or
# brand's statement, held with the page quoted (second repair pass,
# 2026-11-28: any two letters, and any two-and-two locale, read as the site
# in one language, so a Canadian arm's career centre linking the group's
# '/ca/' page passed for the group).
#
# A UNIT NAMED AFTER ITS PARENT, ON THE PARENT'S ROOT SITE (repair pass,
# 2026-11-28). "Comtech Solacom" with www.comtech.com on file - the owner's
# own example without its brackets - passed: the site's name, "comtech",
# begins the strict name, and Comtech's corporate board links comtech.com.
# Six records on file have that shape, each on its parent's root website
# (Cubic Transportation Systems, Jenoptik Smart Mobility, Leidos Security
# Detection & Automation, Bruker Detection, Maxar Intelligence, Intrado Life
# & Safety), and the parent's ADP board linked from that root would have
# been wired to the unit. So where the site's name is only the START of the
# record's strict name, every word of the name past it must be corporate
# furniture (_SITE_FURNITURE: judge()'s NOISE words and the legal forms):
# "Rekor Systems" on rekor.ai and "Aeries Software" on aeries.com pass;
# "Comtech Solacom" and "Cubic Transportation Systems" are held, the words
# past the site's name quoted. A site's name that ends inside a word
# reaches that word ("tylertech", Tyler Technologies). What it holds that a
# person would pass, of the 29 ADP boards queued on 2026-11-27: HydroPoint
# Data Systems ("Data"), Millerbernd Manufacturing and Tiger Correctional
# Services - the site alone cannot tell a word that describes the company
# from a unit's name, and the owner rules those.
#
# A UNIT IN ONE WORD, AND A WEBSITE IN BRACKETS (second repair pass,
# 2026-11-28). The reach walked whole words, so a unit whose name joins its
# parent's - 'UnitparentSignal', 'Unitparent.Signal', "Unitparent'Signal",
# the way SolusGuard, Active911 and FlashVote are written - passed on the
# parent's root site with the rest of the word never weighed. The word the
# site's name ends in is now split where its capitals, digits and closed-up
# marks are (_pieces, as _initials counts them), and what runs past the
# site's name inside it must be furniture too ('RekorSystems' on rekor.ai
# passes, 'UnitparentSignal' on unitparent.example is held), as must every
# piece of a word after it that is not furniture whole ('Rekor
# SoftwareSolutions' passes, 'Rekor SignalSystems' is held); a name that is
# its host spelt whole, suffix and all ('GovStream.ai' on govstream.ai,
# 'medici.tv' on edu.medici.tv, 'Abnormal AI' on abnormal.ai), names it. And a record naming its own website in brackets ('With
# (bewith.io)') skipped the site-name rule altogether, so 'Parkspace
# (bookflowgo.example)' - a brand naming its maker's site - and 'Unitparent
# Signal (unitparent.example)' passed: the name outside the brackets is held
# to the site's name now like any other, which may also end in it (bewith,
# With), since the record itself says that website is its own.
_SITE_FURNITURE = frozenset((NOISE | LEGAL_FORMS) - {"the", "a"})
_SUFFIX_2 = re.compile(r"(?:co|com|org|net|gov|ac|edu|ltd|plc|gob|nic|or|ne)\.[a-z]{2}")
_HOME_PATH = re.compile(r"/?(?:(?:en(?:[-_]us)?|us(?:[-_]en)?|index|home|default)"
                        r"(?:\.(?:html?|php|aspx?))?/?)?", re.I)
_BRAND_MARK = re.compile(r"\s(?:by|powered\s+by)\s|\s[/|–—-]\s|[\[\]{}<>"
                         r"（）【】「」]", re.I)
_TAG_SPELT = {"US": ("usa", "us", "unitedstates"), "North America": ("northamerica",),
              "Canada": ("canada",), "UK": ("uk",), "Americas": ("americas",)}


def _adp_page(url) -> str | None:
    """The page an address names beyond its site - its path and query as
    written - or "" where it names the site itself, its home page or the site
    in English or for the US, or None where it is no address."""
    u = url.strip() if isinstance(url, str) else ""
    try:
        parts = urllib.parse.urlsplit(u if "//" in u else "//" + u)
    except ValueError:
        return None
    if not parts.query and _HOME_PATH.fullmatch(parts.path or ""):
        return ""
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


def _site_labels(site: str) -> list[str]:
    """The labels of a site's host that are its own name, its public suffix
    set aside ('www.acme-gov.co.uk' -> ['acmegov']), squashed."""
    labels = [x for x in site.split(".") if x]
    cut = 2 if len(labels) > 2 and _SUFFIX_2.fullmatch(".".join(labels[-2:])) else 1
    return [squash(x) for x in labels[:-cut] if squash(x)]


def _initials(name: str) -> str:
    """The first letter of each word of a name, its words' capitals counted
    as words ('LiveView Technologies' -> 'lvt'), its legal form left off."""
    words = []
    for w in re.findall(r"[^\W_]+", re.sub("[.'`" + chr(0x2019) + "]", "", name or "")):
        words += re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+", w) or [w]
    while len(words) > 1 and words[-1].casefold() in LEGAL_FORMS:
        words.pop()
    if len(words) > 1 and words[0].casefold() == "the":
        words = words[1:]
    return "".join(w[0] for w in words).casefold()


def _pieces(word: str) -> list[str]:
    """A word as written split where its closed-up marks were and at its
    capitals and digits, as _initials counts them, every letter kept:
    'UnitparentSignal', 'Unitparent.Signal' and "Unitparent'Signal" are
    Unitparent and Signal, 'ACMESignal' ACME and Signal, 'Active911' Active
    and 911."""
    out = []
    for seg in re.split(_CLOSE_UP, word):
        cut = 0
        for i in range(1, len(seg)):
            a, b, c = seg[i - 1], seg[i], seg[i + 1:i + 2]
            if (b.isupper() and (a.islower() or a.isdigit())) \
                    or (b.isupper() and a.isupper() and c.islower()) \
                    or (b.isdigit() != a.isdigit() and (a.isalpha() or b.isalpha())):
                out.append(seg[cut:i])
                cut = i
        if seg[cut:]:
            out.append(seg[cut:])
    return out


def _word_pieces(folded: str, written: str, marked: str) -> list[tuple[str, str]]:
    """A strict word's pieces (_pieces), each (folded, as written) - or the
    word whole where its pieces do not fold back into it."""
    ps = [(p.casefold(), p) for p in _pieces(marked)]
    return ps if "".join(p for p, _ in ps) == folded else [(folded, written)]


def _site_reach(site: str, name: str, tail: bool = False) -> tuple[bool, list[str]]:
    """(does the site's own name name this name, the words of the name past
    it): see AND THE SITE MUST BE THE RECORD'S OWN BY ITS NAME, A UNIT NAMED
    AFTER ITS PARENT and A UNIT IN ONE WORD above. The words, as written, are
    the ones that run past a site's name naming only the start of the name,
    where they are not all corporate furniture - the reason it does not name
    it - else []. `tail`: the site's name may end in the name too (a record
    naming that website in brackets as its own)."""
    words, tag = _strict_words(name)
    n = "".join(w for w, *_ in words)
    ini = _initials(name)
    past: list[str] = []
    labels = [x for x in site.split(".") if x]
    if n and any(n == squash("".join(labels[i:])) for i in range(len(labels) - 1)):
        return True, []                               # its host spelt whole ('govstreamai')
    for label in _site_labels(site):
        if tag is not None:
            if any(n and label.startswith(n + w) for w in _TAG_SPELT.get(tag, ())):
                return True, []
            continue
        if n and min(len(n), len(label)) >= 3:
            if label.startswith(n) or (tail and label.endswith(n)):
                return True, []
            if n.startswith(label):
                reach, rest, beyond = 0, [], []
                for i, (w, x, m) in enumerate(words):
                    if reach + len(w) < len(label):
                        reach += len(w)
                        continue
                    # the word the site's name ends in, piece by piece
                    ps = _word_pieces(w, x, m)
                    for j, (p, _) in enumerate(ps):
                        reach += len(p)
                        if reach >= len(label):
                            rest = ps[j + 1:]
                            break
                    beyond = words[i + 1:]
                    break
                if all(p in _SITE_FURNITURE for p, _ in rest) \
                        and all(w in _SITE_FURNITURE or all(p in _SITE_FURNITURE for p, _ in
                                                            _word_pieces(w, x, m))
                                for w, x, m in beyond):
                    return True, []
                past = past or ([("".join(x for _, x in rest))] if rest else []) \
                    + [x for _, x, _ in beyond]
        if len(ini) >= 3 and label.startswith(ini) and (label[len(ini):] == ""
                                                        or label[len(ini):].isdigit()):
            return True, []
    return False, past


def _site_not_theirs(company: dict, lead: str, linked=None) -> str | None:
    """Why the website on file is NOT this record's own site, in words that
    open with `lead` - or None where it is. THE ONE TEST OF "THE WEBSITE ON
    FILE IS THE RECORD'S OWN" (see the comments above), asked by the ADP rule
    (_adp_site_proven) and by the wiring door's own-website rule
    (wire_found.website_counts, the owner's ruling of 2026-11-29) alike, so a
    board that names nobody is held to what an ADP board is held to: a
    website that is a page on a site, a name that sets a brand or a unit
    beside another, a site whose own name does not name the record, one
    country's arm of a group, a unit named after its parent. `linked`: the
    address a board links as its website, held to be a site's home page too
    (the ADP board's own link), or None where nothing is linked."""
    ours_name = _clean(company.get("name"))
    raw = company.get("website") if isinstance(company.get("website"), str) else ""
    ours = _site(raw)
    page = _adp_page(raw)
    if page is None or page:
        return (f'{lead}, but the website on file for "{ours_name}" is a page on {ours} '
                f'({_clean(raw)[:120]}), not a site of its own, so the board linking {ours} may '
                f'be the site\'s owner\'s - a parent\'s - and the website alone does not say it '
                f'is this record\'s own')
    if linked is not None:
        linked_page = _adp_page(linked)
        if linked_page is None or linked_page:
            return (f'{lead}, but what it links is a page on that site ({_clean(linked)[:120]}), '
                    f'not the site: a career centre linking a unit\'s or a brand\'s page on a site is '
                    f'that unit\'s statement, and it does not say the board is "{ours_name}"\'s own')
    if _BRAND_MARK.search(ours_name):
        return (f'{lead}, which is the website on file, but "{ours_name}" sets a brand or a unit '
                f'beside another name, and the website on file can then be the maker\'s or the '
                f'group\'s: Comtech\'s corporate board links comtech.com, the website on file for '
                f'"Comtech (Solacom)", and the owner holds that board (2026-11-27). The website '
                f'alone does not say the board is this record\'s own')
    outside = re.sub(r"\([^()]*\)", " ", ours_name)
    inside = [x.strip() for x in re.findall(r"\(([^()]*)\)", ours_name)]
    names = [ours_name]
    if "(" in ours_name or ")" in ours_name:
        own = (len(inside) == 1 and "(" not in outside and ")" not in outside and inside[0]
               and (_site(inside[0]) == ours and "." in inside[0] and " " not in inside[0]
                    or squash(inside[0]) == _initials(outside)
                    or squash(outside) == _initials(inside[0])))
        if not own:
            return (f'{lead}, which is the website on file, but "{ours_name}" names a unit or a '
                    f'brand beside another name (in brackets), and the website on file can then '
                    f'be the group\'s: Comtech\'s corporate board links comtech.com, the website '
                    f'on file for "Comtech (Solacom)", and the owner holds that board '
                    f'(2026-11-27). The website alone does not say the board is this record\'s own')
        # a website in brackets names no unit, and the name outside them is
        # held to the site's name all the same (A WEBSITE IN BRACKETS above)
        tail = _site(inside[0]) == ours
        names = [_clean(outside)] + ([] if tail else [inside[0]])
    else:
        tail = False
    tag = strict(ours_name)[1]
    if not any(_site_reach(ours, n, tail)[0] for n in names):
        if tag is not None:
            return (f'{lead}, which is the website on file, but "{ours_name}" is one country\'s '
                    f'arm ({tag}) of a group, and {ours} does not name that country: the group\'s '
                    f'own site links the group\'s board, which the name rule holds for a country\'s '
                    f'arm too, so the website alone does not say the board is this record\'s own')
        past = next((p for p in (_site_reach(ours, n, tail)[1] for n in names) if p), [])
        if past:
            return (f'{lead}, which is the website on file, but the site\'s own name '
                    f'({", ".join(_site_labels(ours))}) names only the start of "{ours_name}", and '
                    f'what runs past it ("{" ".join(past)}") is not corporate furniture such as '
                    f'Systems or Inc.: a unit named after its parent, on the parent\'s own website, '
                    f'links the parent\'s board - Comtech\'s corporate board links comtech.com, the '
                    f'website "Comtech Solacom" would have on file - and the website alone does not '
                    f'say the board is this record\'s own')
        return (f'{lead}, which is the website on file, but the site\'s own name '
                f'({", ".join(_site_labels(ours)) or ours}) does not name "{ours_name}": a brand '
                f'or a product on its maker\'s website - as "Parkspace by BookFlowGo" is on '
                f'bookflowgo.com - links the maker\'s board, and the website alone does not say '
                f'the board is this record\'s own')
    return None


def _adp_site_proven(company: dict, said: dict) -> dict:
    """proven() for an adp board that states its website and no name (see
    THE OWNER'S RULING FOR ADP above). {"ok", "why", "name": None, "site":
    the board's site or None}."""
    ours_name = _clean(company.get("name"))
    raw = company.get("website") if isinstance(company.get("website"), str) else ""
    theirs, ours = _adp_website(said.get("site")), _site(raw)
    lead = (f"the board states no employer name (ADP gives none to the public) and links "
            f"{theirs or 'no website it reads as one'} as its website")

    def no(why: str) -> dict:
        return {"ok": False, "why": why, "name": None, "site": theirs or None}

    if not strict(ours_name)[0]:
        return no(f'{lead}, and there is no company name on file to hold the board to '
                  f'(the record says "{ours_name}")')
    if not theirs:
        return no(f'{lead}, so nothing on it says it is "{ours_name}"\'s')
    if not ours:
        return no(f'{lead}, and there is no website on file for "{ours_name}" to hold it to')
    if theirs != ours:
        return no(f'{lead}, and the website on file for "{ours_name}" is {ours}: a board that '
                  f'links another company\'s website - a parent\'s, as Comtech\'s corporate board '
                  f'links comtech.com for Solacom - is held for a person')
    why = _site_not_theirs(company, lead, linked=said.get("site"))
    if why:
        return no(why)
    return {"ok": True, "name": None, "site": theirs,
            "why": (f'{lead}, which is the website on file for "{ours_name}": on an ADP board, and '
                    f'only there, the owner\'s ruling of {ADP_RULING} lets the website the board '
                    f'links count as the second check')}


# ------------------------------------------- the owner's rulings of 2026-11-29
#
# TWO RULINGS OF HIS, AND EACH IS ONE CONSTANT A PERSON CAN DELETE.
#
# (A) "THE WEBSITE COUNTS", EXTENDED. On ADP the website has been check 2
# since 2026-11-27 (ADP_RULING, above). On 2026-11-29 he extended it to a
# board that NAMES NOBODY on the families in WEBSITE_COUNTS - never Workday,
# whose name check is its own rule (_workday_proven), and never ADP, whose
# rule is above: where such a board states no employer name at all, the
# company's own website pointing at it is the second check, on the door's
# conditions (wire_found.website_counts: the sighting on the company's own
# registered domain, a site that is this record's alone, a board nobody else
# holds, a live read with openings on it, nothing on file arguing). This
# module only says WHICH families; the door holds the conditions. Remove a
# family and its boards are held as before; empty the set and the ruling is
# off.
WEBSITE_RULING = "2026-11-29"
WEBSITE_COUNTS = frozenset({
    "ashby", "greenhouse", "lever", "workable", "paylocity", "teamtailor", "breezy",
    "rippling", "bamboohr", "zohorecruit", "jazzhr", "applicantpro", "hirebridge", "icims",
    "smartrecruiters", "pinpoint", "comeet", "gusto", "successfactors", "phenom",
    "eightfold", "jibe"})

# (B) NAME-FORM BOARDS. His ruling of 2026-11-27 for 19 boards, made a rule on
# 2026-11-29: where the board's own name and the company's differ ONLY IN FORM
# the board is wired, and the board's name is recorded as one of the
# company's names (also_known_as, the alias proven() already reads). proven()
# is untouched and still refuses every one of these: name_form() is asked
# only by the wiring door, of a name proven() refused, and every pass is a
# row two blind readers re-check before it is written - except in the weekly
# discovery sweep, which has no readers and wires one on his word of
# 2026-12-21 (discover_ats.WIRES_ON).
#
# "ONLY IN FORM" IS THESE FIVE SHAPES AND NOTHING ELSE, each one name in
# NAME_FORMS (delete a name and that shape is held again; empty the tuple and
# the ruling is off):
#
#   legal-form    the same name once the legal furniture strict() does not
#                 know is also set aside: PBC, ", a public benefit
#                 corporation", and a trailing "Au" (the Australian entity:
#                 "Canibuild Au Pty Ltd" for Canibuild).
#   furniture     one name is the START of the other, whole words, and every
#                 word past it is corporate furniture (NAME_FORM_FURNITURE:
#                 "Verint" for Verint Systems, "Aventiv" for Aventiv
#                 Technologies, "Eightfold" for Eightfold AI). NEVER "group"
#                 or "holdings": a group's or a holding company's board is the
#                 umbrella's (Springbrook's holding company, 2026-11-27).
#                 Never a word that could tell two companies apart ("Xplor"
#                 is not Xplor Recreation, "Jenoptik" is not Jenoptik Smart
#                 Mobility), and never a name merely INSIDE the other.
#   short-form    the board's name carries the company's name in brackets,
#                 as a registered name carries its short form: in quotation
#                 marks ('Midwestern Software Solutions, LLC ("MS2")'), or
#                 where it is the initials of the words outside them. The
#                 BOARD's brackets only: a record called "StreetLight Data
#                 (Jacobs)" is not named by a board calling itself Jacobs.
#                 The registered name outside the brackets is never an
#                 umbrella's (NAME_FORM_UMBRELLA: 'Springbrook Holdings, Inc.
#                 ("Springbrook")' is the holding company's board) and never
#                 OUR name with other words on it ('Acme Canada Inc.
#                 ("Acme")' is a country's arm): where it starts with our
#                 name, the furniture shape alone says whether the rest is a
#                 form, and a short form does not launder what it refuses.
#   careers-page  the company's name, at most ONE department word from a
#                 closed list (NAME_FORM_DEPARTMENTS), and a careers page's
#                 own words ("LeoTech Engineering Career Page"). Any other
#                 word is somebody else's board ("Acme Canada Careers" is a
#                 country's, "Acme Holdings Careers" the parent's), and the
#                 name without the careers words ("Acme Engineering") is
#                 still compared with every other record on file
#                 (wire_found.form_proof, careers_head).
#   tagline       the company's name, a dash or a colon, and a phrase that
#                 says what the company does: at least three words, the
#                 first a present participle ("bringing"), none capitalised
#                 (a capital is a proper noun, and a proper noun after a dash
#                 is an owner: "Acme - now Tyler Technologies", "Acme -
#                 merged with Beta Corp", "Acme - a Beta unit"), none a word
#                 that names an owner or a deal (_TAGLINE_OWNER) ("Regrid -
#                 bringing the actionable unit of geography to everyone.").
#                 A list of names ("BLR | Leadership Platforms | CCMI",
#                 "Black Mountain Software / Caselle") is not a tagline, and
#                 neither is "Acme - a Tyler company" or "Acme - software for
#                 local government": the stricter rule holds a slogan that is
#                 no participle phrase for the owner, which costs one queue
#                 row and never a wrong wiring (the blind reviews of
#                 2026-11-29 wired 'now', 'merged with', 'rebranded as' and
#                 'a Beta unit' through a list of nine owner words).
#
# AND WHAT IS NOT A FORM STAYS HELD: a parent, an acquirer, a rebrand, a
# sibling ("Axon" for Prepared, "Versaterm" for Adashi Systems, "Clariti Cloud
# Inc." for Camino Technologies); and a name made of another's words that no
# shape above covers - "Education Logistics" for Edulog, "Facilities
# Management Express" for FMX - which is an ALIAS THE OWNER MUST SEE: nothing
# in a name says a company calls itself that, so it is held in those words
# and passes only once he puts it in also_known_as. A country on OUR name is
# still held to (_same): "Esri" is no form of Esri Canada.
NAME_FORM_RULING = "2026-11-29"
NAME_FORMS = ("legal-form", "furniture", "short-form", "careers-page", "tagline")
NAME_FORM_FURNITURE = frozenset({"technologies", "technology", "tech", "software",
                                 "solutions", "systems", "labs", "ai"})
NAME_FORM_LEGAL = frozenset({"pbc"})
_FORM_PHRASE = re.compile(r"[\s,]+a\s+public\s+benefit\s+corporation[\s.]*$", re.I)
_FORM_COUNTRY = {"au": "Australia"}
_CAREERS_TAILS = (("career", "page"), ("careers", "page"), ("career", "site"),
                  ("careers", "site"), ("careers",), ("jobs",), ("job", "board"))
# THE ONE WORD A CAREERS PAGE MAY PUT BETWEEN THE NAME AND ITS OWN WORDS, from
# a closed list: any other word names another entity or an owner ("Acme Canada
# Careers", "Acme Holdings Careers", "Acme Group Jobs", "Acme Capital
# Careers"). A word is added only for a department a careers page is really
# for; a country, a group word or a second company's name never is.
NAME_FORM_DEPARTMENTS = frozenset({"engineering", "product", "design", "sales", "marketing",
                                   "operations", "support", "people"})
# THE WORDS THAT MAKE A NAME AN UMBRELLA'S, A HOLDING COMPANY'S OR ANOTHER
# ARM'S, never a form of ours: refused outside our own name in a short form's
# registered name and in a tagline.
NAME_FORM_UMBRELLA = frozenset({"group", "holdings", "holding", "parent", "global",
                                "international", "worldwide", "capital", "ventures",
                                "partners", "foundation", "enterprises", "subsidiary",
                                "division", "affiliate"})
_TAGLINE_CUT = re.compile(r"\s+[-" + chr(0x2013) + chr(0x2014) + r"]\s+|:\s+")
_TAGLINE_OWNER = NAME_FORM_UMBRELLA | frozenset({
    "company", "brand", "part", "by", "formerly", "now", "merged", "rebranded", "acquired",
    "owned"})
_BRACKETED = re.compile(r"^(?P<outer>[^()]*?)\s*\(\s*(?P<inner>[^()]+?)\s*\)\s*$")
_QUOTES = "\"'" + chr(0x201c) + chr(0x201d) + chr(0x2018) + chr(0x2019)
ALIAS_WHY = ("an alias the owner must see: nothing in the two names says the company calls "
             "itself that, so it is his to put in also_known_as")


def _form_words(name: str) -> tuple[list[str], str | None]:
    """A name's strict words with the legal furniture of name_form() set
    aside too, and its country tag (strict()'s, or Australia for a trailing
    'Au')."""
    words, place = _strict_words(_FORM_PHRASE.sub("", str(name or "")))
    words = [w for w, *_ in words]
    while len(words) > 1 and words[-1] in NAME_FORM_LEGAL | LEGAL_FORMS:
        words.pop()
    if place is None and len(words) > 1 and words[-1] in _FORM_COUNTRY:
        place = _FORM_COUNTRY[words.pop()]
        while len(words) > 1 and words[-1] in NAME_FORM_LEGAL | LEGAL_FORMS:
            words.pop()
    return words, place


def _form_of(board: str, ours: str) -> str | None:
    """Which shape in NAME_FORMS makes the board's name a form of this one
    name of the company's - or None. The first that fits."""
    b, b_place = _form_words(board)
    o, o_place = _form_words(ours)
    if not b or not o or (o_place is not None and o_place != b_place):
        return None                       # a country on OUR name is held to (_same)
    for form in NAME_FORMS:
        if form == "legal-form" and b == o:
            return form
        if form == "furniture" and len(b) != len(o):
            short, long_ = (b, o) if len(b) < len(o) else (o, b)
            if long_[:len(short)] == short and all(w in NAME_FORM_FURNITURE
                                                   for w in long_[len(short):]):
                return form
        if form == "short-form":
            m = _BRACKETED.match(str(board or "").strip())
            if m:
                inner = m.group("inner").strip()
                quoted = len(inner) > 2 and inner[0] in _QUOTES and inner[-1] in _QUOTES
                bare, _p = _form_words(inner.strip(_QUOTES))
                outer = m.group("outer").strip()
                if bare == o and outer and (quoted or _initials(outer) == "".join(o)):
                    # the registered name: no umbrella's word on it, and not OUR
                    # name with something on the end (the furniture shape's call)
                    reg, _rp = _form_words(outer)
                    if reg[:len(o)] != o and not NAME_FORM_UMBRELLA & set(reg):
                        return form
        if form == "careers-page" and len(b) > len(o) and b[:len(o)] == o:
            rest = tuple(b[len(o):])
            for t in _CAREERS_TAILS:
                if rest[len(rest) - len(t):] == t:
                    mid = rest[:len(rest) - len(t)]
                    if not mid or (len(mid) == 1 and mid[0] in NAME_FORM_DEPARTMENTS):
                        return form
        if form == "tagline":
            parts = _TAGLINE_CUT.split(str(board or "").strip(), maxsplit=1)
            if len(parts) == 2:
                head, _hp = _form_words(parts[0])
                tail = re.findall(r"[^\W_]+", parts[1])
                # a phrase that says what the company does: three words at
                # least, the first a present participle, none capitalised and
                # none an owner's or a deal's word (see the comment above)
                if head == o and len(tail) >= 3 and tail[0].endswith("ing") \
                        and not any(w[:1].isupper() or w.casefold() in _TAGLINE_OWNER
                                    for w in tail):
                    return form
    return None


def careers_head(name: str) -> str:
    """A name with a careers page's own words taken off - "LeoTech Engineering
    Career Page" is "LeoTech Engineering" - or the name as given where it has
    none. What the door compares with the other records on file besides the
    whole name (wire_found.form_proof): the head of a careers page can be
    another record's name ("Acme Engineering")."""
    words, _p = _form_words(name)
    for t in _CAREERS_TAILS:
        if len(words) > len(t) and tuple(words[len(words) - len(t):]) == t:
            return " ".join(words[:len(words) - len(t)])
    return str(name or "")


def name_form(company: dict, names) -> dict:
    """THE OWNER'S NAME-FORM RULING (2026-11-29): do the names a board states
    differ from this company's ONLY IN FORM?

    {"ok", "why", "forms": {board's name: [shape, the name on file it is a
    form of]}, "alias": [the board's names to record in also_known_as]}. ok
    only when every name the board states is the company's by the strict test
    (strict, _same) or a form of its name or of an also_known_as by one shape
    in NAME_FORMS - and at least one is a form (a board proven() passes has
    no need of this). Asked by the wiring door alone, of names the board
    STATED over the whole of itself; it reads no slug, host or address, and
    it never raises. A refusal's `why` says which name is no form, and that
    such a name is an alias the owner must see."""
    ours = _clean((company or {}).get("name"))
    aka = (company or {}).get("also_known_as")
    mine = [ours] + ([_clean(a) for a in aka if _clean(a)] if isinstance(aka, (list, tuple))
                     else [])
    stated = [_clean(n) for n in names if _clean(n)] if isinstance(names, (list, tuple)) else []
    if not NAME_FORMS or not strict(ours)[0] or not stated:
        return {"ok": False, "why": "no name to compare", "forms": {}, "alias": []}
    forms = {}
    for n in stated:
        if any(_same(strict(n), strict(k)) for k in mine):
            continue
        hit = next(((f, k) for k in mine if (f := _form_of(n, k))), None)
        if hit is None:
            return {"ok": False, "forms": {}, "alias": [],
                    "why": f'"{n}" is no form of "{ours}"'
                           + (" or of any other name on file for them" if len(mine) > 1 else "")
                           + f": {ALIAS_WHY}"}
        forms[n] = [hit[0], hit[1]]
    if not forms:
        return {"ok": False, "why": "every name is the company's by the strict test",
                "forms": {}, "alias": []}
    said = "; ".join(f'"{n}" is "{k}" in another form ({f})' for n, (f, k) in forms.items())
    return {"ok": True, "forms": forms, "alias": list(forms),
            "why": f"the board's name and the company's differ only in form: {said}"}


def made_of(ours: str, board: str) -> bool:
    """Could the company's one-word name be MADE OF the board's words, in
    order - a piece of each ("Edulog" of Education Logistics, "FMX" of
    Facilities Management Express)? Each word gives at least one letter, the
    first its own first letter, the letters in the word's order.

    NEVER A PASS, ONLY THE WORDS OF A HOLD. Such a name is an alias the owner
    must see (ALIAS_WHY): the wiring door says so on the row it holds, so he
    reads "may be their own name, yours to say" and not "a parent's board"."""
    o, _p = _form_words(ours)
    b, _q = _form_words(board)
    if len(o) != 1 or len(b) < 2:
        return False
    want = o[0]

    def fits(i: int, at: int) -> bool:
        if i == len(b):
            return at == len(want)
        word, pos, took = b[i], 0, 0
        ends = []
        for j in range(at, len(want)):
            k = word.find(want[j], pos)
            if k < 0 or (i == 0 and j == at and k != 0):
                break
            pos, took = k + 1, took + 1
            ends.append(at + took)
        return any(fits(i + 1, e) for e in reversed(ends))
    return fits(0, 0)


_DOMAIN_2 = _SUFFIX_2


def registered_domain(url) -> str:
    """The registered domain an address is on - 'careers.acme.co.uk' ->
    'acme.co.uk', 'www.acme.com/jobs' -> 'acme.com' - or "" for none. The
    public suffix by the same short list _site_labels sets aside."""
    host = _site(url)
    labels = host.split(".") if host else []
    if len(labels) < 2:
        return ""
    cut = 3 if len(labels) > 2 and _DOMAIN_2.fullmatch(".".join(labels[-2:])) else 2
    return ".".join(labels[-cut:])


def proven(company: dict, said: dict) -> dict:
    """THE STRICT GATE: has this board, in its own words, named this company?

    Returns {"ok": bool, "why": str, "name": str or None}. `why` is written
    for the owner's queue and the journal, and quotes both names. `name` is
    the stated name the answer turned on: the board's name on a pass, the
    first name that is not theirs on a refusal, None when the board stated
    none.

    ok is True ONLY when all of these hold:

      1. board_says marked the answer `stated` - the employer said it through
         the board's own feed or hosted page, and over the whole board. A
         name worked out from a slug, a tenant id, the tail of an address or
         a host is somebody's guess, and the names on the first page of a
         longer board are not every name it states. ONE EXCEPTION, BY THE
         OWNER'S RULING OF 2026-11-27, FOR ONE TYPE: a Workday board states
         no name for the whole board, and its probe's sample of postings is
         judged by a rule of its own (_workday_proven). No other type's
         sample, partial page or first postings ever counts.
      2. the board states at least one name.
      3. EVERY name it states is this company's name or one of its
         also_known_as, compared with strict() and nothing looser. A country
         on OUR name must be on the board's too (_same), and the board's own
         names may not carry two different countries.
      4. where the board gives its employer's website (ashby, jazzhr) and
         there is one on file, they are the same site.

    WHAT IT REFUSES, each one a mistake this data has already made or nearly
    made: a parent's name (Prepared's own careers page links greenhouse/axon,
    some 500 requisitions, every one stamped "Axon"); an operating entity
    under another name (Circuit's board is registered to TFR Transit Inc and
    calls itself "Circuit Transit" - probably right, and "probably" is the
    owner's word to say, after which the name belongs in also_known_as so
    nobody doubts it twice); a name that merely CONTAINS theirs or sits
    inside it ("Go" in "Google", "Rave" in "Travelers" - the judge() test
    that has no floor); the group's bare name where the record is one
    country's arm ("Esri" for Esri Canada); a board stating several employers
    of which one is not them, which is what a parent's or a group's board
    looks like from outside; and ANOTHER COMPANY OF THE SAME NAME, which is
    where this module started - two companies are called Concourse, the
    board's name matched, and the website the board gave as its own was the
    other one's. The name cannot tell those two apart. The website can, so
    where a board states one it is held to the one on file: a refusal only,
    never a pass, because a website proves nothing about a name that is not
    theirs.

    It reads name, also_known_as and - only ever to refuse - website.
    parent, acquired, brands and board_owner are NOT consulted, on purpose:
    a company whose record says its parent is Axon is not thereby entitled
    to Axon's board.

    ONE MORE EXCEPTION, ADP'S, BY THE OWNER'S RULING OF 2026-11-27 (see THE
    OWNER'S RULING FOR ADP above): an adp board states no name at all, and
    where it states its website (`site_stated`, which only the adp probe
    sets) and states no name, that website is held to the one on file
    instead, and a match passes - with `name` None and `site` the site it
    turned on - unless the record's own name or website says the board may
    be a group's (_adp_site_proven). On every other type the website still
    only refuses: the same statement there proves nothing.

    A refusal is not a verdict that the board is wrong. It is "a person has
    to look", and the caller sends it to the owner's queue with `why`.
    """
    company = company if isinstance(company, dict) else {}
    said = said if isinstance(said, dict) else {}
    # A WORKDAY BOARD'S SAMPLE OF POSTINGS, and nothing else, is judged by the
    # owner's rule of 2026-11-27 (_workday_proven): an exception to rule 1
    # above for that one type, which states no name for the whole board. On
    # every other type a name read off part of a board is still no statement.
    sample = _workday_sample(said)
    if sample is not None:
        return _workday_proven(company, said, sample)
    if said.get("kind") == "workday":
        # ...and a Workday answer with no sample passes nothing, whatever it
        # says: no Workday board states a name for the whole board, so a
        # `stated` one is nobody's reading of it
        names = said.get("names") if isinstance(said.get("names"), list) else []
        return {"ok": False, "name": (_clean(names[0]) or None) if names else None, "why": (
            f'a Workday board states no name for the whole board: only a sample of its '
            f'postings, judged by the Workday rule, can show it is "{_clean(company.get("name"))}"\'s, '
            f'and this answer carries none ({said.get("how") or "it says nothing of how it was read"})')}
    # AN ADP BOARD'S WEBSITE, and nothing else, is judged by the owner's ruling
    # of 2026-11-27 (_adp_site_proven): an adp board states no name at all, and
    # where it states its website and no name that website is the second check
    if said.get("kind") == "adp" and said.get("site_stated") is True and not said.get("names"):
        return _adp_site_proven(company, said)
    v = _named(company, said)
    where, theirs, ours_site = _website(company, said)
    if where == "other" and v["ok"]:
        ours = _clean(company.get("name"))
        return {"ok": False, "name": v["name"], "why": (
            f'the board calls itself "{v["name"]}", which is a name on file '
            f'for "{ours}", but it gives its website as {theirs} and the one '
            f'on file is {ours_site}: two companies can carry one name, and '
            f'the website is what tells them apart')}
    if where == "same":
        # said for the record on a pass, and for the owner on a refusal: a
        # board under another name that gives THEIR website is usually theirs
        v = dict(v, why=f'{v["why"]}; the board gives its website as '
                        f'{theirs}, which is the one on file')
    elif where == "other":
        v = dict(v, why=f'{v["why"]}; the board also gives its website as '
                        f'{theirs}, where the one on file is {ours_site}')
    return v


# ------------------------------------------------- reading a board's own name
#
# WHERE EACH BOARD SAYS WHOSE IT IS. Measured on live boards, 2026-11-18,
# before a line of this was written (3 to 10 boards per vendor):
#
#   in the feed the reader already reads - no extra request
#     greenhouse       jobs[].company_name
#     workable         the account's name
#     jibe             jobs[].data.hiring_organization  (one page of 50 is
#                                                asked for; `stated` only when
#                                                that page is the whole board)
#     breezy           [].company.name          (an EMPTY board's feed is "[]",
#                                                so then the hosted page's
#                                                breezy-doc-title is asked)
#     recruitee        offers[].company_name
#     smartrecruiters  content[].company.name   (empty feed: the hosted page's
#                                                og:site_name)
#     gem              jobBoardExternal.teamDisplayName
#     jobvitefeed      <company>, else company_x0020_name, on every row (the
#                                                feed is the whole board in one
#                                                answer; 2026-11-23)
#
#   on the board's own hosted page - a PAGE, so robots.txt is asked at every
#   hop, and a hop that leaves the board's host ends the read (_board_page)
#     ashby            window.__appData organization.name   (the feed carries
#     lever            <meta name="twitter:title">           no name at all on
#     bamboohr         <meta property="og:site_name">        these three)
#     rippling         __NEXT_DATA__ ...jobBoard.companyName
#     jazzhr           the JSON-LD Organization block
#     gusto            <title>Careers at X</title>, agreeing with the <h1>
#     paylocity        window.pageData ModuleTitle
#     icims            the meta description's own sentence  (`n` is the first
#                                                page only: n_is_partial)
#     trinethire       the embed's <title>, 'Open Jobs | X'  (the list the
#                                                reader reads, never paged: the
#                                                whole board; 2026-11-24)
#     jobscore         the feed's <subtitle> X, agreeing with its <title>
#                                                'Careers at X' (the feed is the
#                                                whole board in one answer;
#                                                2026-11-24)
#     trakstar         the feed's channel <title> 'Jobs at X', agreeing with its
#                                                <description> 'Current open
#                                                positions at X' (the feed is the
#                                                whole board in one answer, and
#                                                states it with nothing open;
#                                                2026-12-02)
#     clearcompany     settings brandFullName, agreeing with the hosted
#                                                page's <title> 'X - Careers'
#                                                (and its brand filter's brands,
#                                                each stated; 2026-11-24)
#     phenom           the unfiltered search page's og:site_name, agreeing
#                                                with its <title> where that is
#                                                in a shape measured; with no
#                                                og:site_name, the <title> alone
#                                                (one request; `n` the page's
#                                                totalHits, the whole locale
#                                                board; 2026-11-27)
#     eightfold        pcsx-data branding.companyName, agreeing with
#                                                the careers page's <title> (or
#                                                og:title) 'Careers at X'; the
#                                                page asked with the ref's own
#                                                group and held to it (`n` is
#                                                the list's own count;
#                                                2026-11-27)
#     amazonjobs       company_name on the rows of the business's sales
#                                                category, one request (its
#                                                first page): the employing LEGAL
#                                                ENTITY, never the business -
#                                                AWS's rows state five, among them
#                                                'Amazon.com Services LLC', which
#                                                retail states too - so proven()
#                                                holds an AWS board for the owner
#                                                (`n` is that search's count, the
#                                                size the door asks apart;
#                                                2026-11-29)
#     oracle           the candidate site's own page: og:site_name agreeing
#                                                with its <title>, the page held
#                                                to the ref's host and site
#                                                number by its <base> (`n` the
#                                                site's own count of jobs; the
#                                                feed states no employer;
#                                                2026-11-29)
#   (lever's page is read as far as the end of its <head> and no further;
#   ashby, jazzhr and clearcompany also state the employer's website, which
#   proven() holds to the one on file)
#
#   on a SAMPLE of postings, never the whole board - one type, by the owner's
#   ruling of 2026-11-27, and judged by its own rule (_workday_proven), never
#   `stated`
#     workday          each posting's CXS job detail, hiringOrganization.name:
#                                                the tenant's company label, a
#                                                leading internal code in the
#                                                one shape measured ('LE-1000 ')
#                                                set aside (workday_name). One
#                                                search for 'sales', the details
#                                                of at most WORKDAY_SAMPLED of
#                                                its postings (`n` the search's
#                                                total); asked only inside the
#                                                wiring door's plan, and never
#                                                in the windows around the
#                                                owner's Mac's own Workday runs
#
#   no name, and the employer's own website instead (_adp, STATES_ITS_WEBSITE)
#     adp              the cid is opaque and every name-shaped field comes back
#                      blank to a public caller (CLIENT_NAME ""); the career
#                      centre's branding answer links the website - the logo's
#                      link or AdditionalContentPageURL - and on adp alone that
#                      website is the second check (the owner's ruling of
#                      2026-11-27, proven)
#
#   nowhere, so no probe and no pass
#     html             a page is not a board
#
# WHAT IS NEVER READ AS A NAME, because each of these sits right beside the
# name and is a different thing: the slug ("snd" is Social News Desk,
# "goswift" is Swiftly), the tail of a Paylocity address ("34ED-LLC" is
# Centegix), Breezy's friendly_id, SmartRecruiters' identifier ("Skyward1"),
# Rippling's jobBoard.title and Breezy's og:title (slogans the employer types:
# "Open Opportunities", "Come work with us."), BambooHR's <title> (the word
# "BambooHR" on every board), and an inactive JazzHR board's title ("JazzHR -
# Inactive Career Page").
#
# A PROBE THAT READS THE WRONG THING FAILS SAFE. proven() needs equality with
# the company's own name, so a vendor that redesigns its page gives us a name
# that matches nobody, and every board on it goes to the owner's queue until
# the probe is fixed. The dangerous direction would be a probe that ECHOES
# what we asked for - which is why none of these ever looks at the ref.

# HOW MUCH OF A PAGE IS READ, AND HOW. Every pattern below runs over a page
# somebody else serves, so each is written to be read in ONE pass: a tag is
# matched only as far as the next "<" or ">" ([^<>], never [^>]), and what
# lies between an opening tag and its closing tag is found by looking for
# the close once (_inside), never by a lazy (.*?) that starts again at every
# opening tag. The first versions did start again: 300 KB of unclosed <h1>
# held one board_says call for 77 seconds and 700 KB of unclosed ld+json
# script tags for 49 (blind review, 2026-11-18). Only the vendors' own hosts
# are ever read, so that was theirs to trigger and nobody else's - but a
# probe one odd page can stall is a batch that stops in the middle.
PAGE_MAX = 2_000_000     # characters of a page that any pattern is run over
HEAD_MAX = 64 * 1024     # bytes read of a page whose name is in its <head>
NAME_MAX = 200           # longer than this is not a name, whatever field held it

_META_TAG = re.compile(r"<meta\b[^<>]{0,4000}>", re.I)
_ATTR = re.compile(r"""([\w:-]{1,60})\s{0,8}=\s{0,8}(?:"([^"]*)"|'([^']*)')""")
_TAG = re.compile(r"<[^<>]*>")
# (how a block opens, how it closes) - read with _inside
_H1 = (re.compile(r"<h1\b[^<>]*>", re.I), re.compile(r"</h1\s*>", re.I))
_TITLE = (re.compile(r"<title\b[^<>]*>", re.I), re.compile(r"</title\s*>", re.I))
_LD_JSON = (re.compile(r'<script\b[^<>]*\btype="application/ld\+json"[^<>]*>', re.I),
            re.compile(r"</script\s*>", re.I))
_NEXT_DATA = (re.compile(r'<script id="__NEXT_DATA__"[^<>]*>'), re.compile(r"</script>"))
_GUSTO_NAME = re.compile(r"Careers at (\S.*)", re.I)
_ICIMS_NAME = re.compile(
    r"View all current positions at\s+(.*?)\s+across all categories and locations\.",
    re.I | re.S)
_JAZZHR_ROW = re.compile(
    r'<a\b[^<>]{0,400}?\shref="(https?://[^"<>]{0,300}applytojob\.com/apply/'
    r'[^"<>]{1,300})"[^<>]{0,400}>([^<]+)</a>')
_ICIMS_ROW = re.compile(
    r'<a\s+href="([^"<>]{1,400})"[^<>]{0,400}class="iCIMS_Anchor"[^<>]{0,400}'
    r'title="[^"<>]{1,400}"')
_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


def _clean(name) -> str:
    """A stated name as a person reads it: one line, no stray spaces. Ashby's
    Miovision is stated as "Miovision " and Gusto's GUARDIAN RFID likewise."""
    return re.sub(r"\s+", " ", name).strip() if isinstance(name, str) else ""


def _dig(obj, *keys):
    """obj[k1][k2]..., or None the moment a level is not a dict. A vendor's
    payload is somebody else's shape and may change under us."""
    for k in keys:
        obj = obj.get(k) if isinstance(obj, dict) else None
    return obj


def _count(n, fallback: int) -> int:
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else fallback


def _label(ref) -> str:
    """A slug that is safe to put in front of a vendor's domain.

    The slug of a FOUND board comes out of somebody's web page. Dropped into
    f"https://{slug}.breezy.hr" unchecked, "evil.example/x#" sends this
    crawler wherever a page author liked. One DNS label, or no request.
    """
    s = str(ref or "").strip()
    if not _LABEL.fullmatch(s):
        raise ats.AtsError(f"not a board slug: {ref!r}")
    return s


def _path(ref) -> str:
    """A slug as one path segment (an Ashby slug on file has a space in it)."""
    s = str(ref or "").strip()
    if not s or "/" in s:
        raise ats.AtsError(f"not a board slug: {ref!r}")
    return urllib.parse.quote(s, safe="")


def _meta(page: str, key: str) -> str:
    """What the first <meta> tag named `key` says, or "".

    By attribute rather than by position, because the vendors agree on
    nothing: Lever writes name= then content=, Recruitee content= first,
    Gusto name= and value=.
    """
    key = key.lower()
    for tag in _META_TAG.findall(page or ""):
        if key not in tag.lower():
            continue
        attrs = {k.lower(): (a or b) for k, a, b in _ATTR.findall(tag)}
        if key in ((attrs.get("name") or "").lower(),
                   (attrs.get("property") or "").lower()):
            return _clean(html_lib.unescape(
                attrs.get("content") or attrs.get("value") or ""))
    return ""


def _inside(page: str, tags: tuple, most: int = 1) -> list:
    """What lies between an opening tag and the closing tag after it, for
    the first `most` such pairs - found in one pass over the page.

    The close is looked for ONCE, from where the opening tag ended, and the
    next opening tag is looked for after it. A page of opening tags that are
    never closed is therefore read once and yields nothing, where a pattern
    like <h1>(.*?)</h1> reads to the end of the page again from every one
    of them.
    """
    opens, closes = tags
    out, pos = [], 0
    while len(out) < most:
        m = opens.search(page or "", pos)
        c = closes.search(page, m.end()) if m else None
        if not c:
            break
        out.append(page[m.end():c.start()])
        pos = c.end()
    return out


def _embedded(page: str, marker: str):
    """The JSON object a page assigns right after `marker`, or None.

    raw_decode reads exactly one JSON value and stops, wherever it ends. A
    pattern like \\{.*?\\}; stops at the first "};" instead, which is inside
    the first job description that happens to contain one.
    """
    m = re.search(marker, page or "")
    if not m:
        return None
    return json.JSONDecoder().raw_decode(page, m.end())[0]


def _state(out: dict, names, how: str, whole: bool = True) -> bool:
    """Record what the board STATED about its employer. The only place
    `stated` is ever set, so nothing reaches proven() as a statement unless a
    probe read it off the board.

    `whole` is False when the names come from part of a board (the first
    page of a longer jibe site). They are still recorded - the desk's
    judge() has always read a name off that page - but they are NOT marked
    `stated`: a board is held to EVERY name it states, and nobody has read
    the rest of this one.
    """
    seen = sorted({_clean(n) for n in names} - {""})
    if not seen or any(len(n) > NAME_MAX for n in seen):
        return False
    out["names"], out["name"] = seen, seen[0]
    out["stated"], out["how"] = bool(whole), how
    return True


def _failure(exc: BaseException) -> tuple:
    """Why a board could not be read: (kind, the reason in words).

    THE KIND IS FOR THE DOOR, which has to treat three things differently
    and could not tell them apart while every one of them read "could not
    read the board (AtsError)":

      refused     robots.txt closes the page, or the server answered 401,
                  403 or 429. An answer for today. Never asked again in the
                  same run, and never a reason to file the board as wrong.
      gone        404 or 410: there is no board at that address.
      unreadable  everything else - the network failed, the server erred,
                  the answer was in a shape nobody recognises, the address
                  led off to another site, the reference could not be a
                  board's address at all. Not a wrong board and not an empty
                  one; the words say which.

    THE WORDS ARE FOR A PERSON: the status and the address, which is what
    the message of an AtsError already carries. Never the text of a library's
    own exception (a connection error prints an object's memory address),
    and never a Python class name where there is a sentence to give instead:
    the one place a class name is kept is an error nobody foresaw, where it
    is all there is to go on.
    """
    text = _clean(str(exc))[:200]
    if isinstance(exc, ats.RobotsRefused):
        # "disallowed" is the site's own word; a robots.txt that answered
        # with a server error only keeps us out until it answers properly
        closed = getattr(exc, "kind", "disallowed") == "disallowed"
        return ("refused" if closed else "unreadable"), text
    if isinstance(exc, ats.AtsError):
        status = re.match(r"HTTP (\d{3})\b", text)
        if status:
            code = int(status.group(1))
            return ("refused" if code in (401, 403, 429) else
                    "gone" if code in (404, 410) else "unreadable"), text
        if text.startswith("network error") and "robots.txt" not in text:
            cause = type(exc.__cause__).__name__ if exc.__cause__ else ""
            return "unreadable", "network error: " + (
                "it timed out" if "Timeout" in cause else
                "the certificate was not accepted" if "SSL" in cause else
                "no connection could be made" if "Connection" in cause else
                "the request failed")
        return "unreadable", text
    return "unreadable", (f"the answer was in a shape this reader does not know "
                          f"({type(exc).__name__})")


def said_transient(text) -> bool:
    """Do these words - an AtsError's message, or the detail a reader hands
    back - name a failure of the day? See `transient`."""
    t = _clean(str(text or ""))
    status = re.match(r"HTTP (\d{3})\b", t)
    if status:
        code = int(status.group(1))
        return code == 429 or 500 <= code <= 599
    if t.startswith("network error"):
        return True                 # no answer at all, robots.txt's included
    # robots.txt answered with a server error: kept out until it answers
    return bool(re.match(r"robots\.txt on \S+ answered HTTP 5\d\d\b", t))


class PostingGone(ats.AtsError):
    """One posting a board's list carries answered 404 or 410 while the probe
    asked it: the list and the posting disagree for the moment, which the
    next plan asks again (transient). Never "gone": the board is there."""


class WorkdayQuiet(ats.AtsError):
    """No Workday host was asked (workday_quiet): the Mac's own Workday job is
    reading, the Mac's clock is inside one of WORKDAY_QUIET's windows around
    that job's starts, or Workday asked this plan to slow down. A failure of
    the day (transient): the next plan asks again."""


def transient(exc) -> bool:
    """WAS THIS A FAILURE OF THE DAY? True only for a network error, a
    timeout, an HTTP 5xx, an HTTP 429, or a robots.txt that did not answer
    (no answer, or a 5xx); False for everything else.

    BY CAUSE, NOT BY `failed`'s LABEL. `failed` is three piles for a person
    to read, and its "unreadable" pile also holds failures that come back
    every day: a board whose page leads off to another host, an answer in a
    shape nobody recognises, a non-JSON feed, a 400. A door that asks again
    tomorrow only for what can answer tomorrow needs this instead - and its
    429, which `failed` calls "refused", is the most passing failure there
    is. A robots.txt that DISALLOWS is the site's own word and stays so.
    """
    if isinstance(exc, ats.RobotsRefused):
        return getattr(exc, "kind", "disallowed") != "disallowed"
    if isinstance(exc, (ats.RateLimited, PostingGone, WorkdayQuiet)):
        return True
    if isinstance(exc, ats.AtsError):
        return said_transient(str(exc))
    # the network failing where nothing wrapped it (a stream cut mid-read):
    # the HTTP library's own error, told by where it was raised from
    return type(exc).__module__.split(".")[0] in ("requests", "urllib3")


def _fell_short(out: dict, exc: BaseException, lead: str) -> None:
    """A HALF-READ BOARD HAS STATED NOTHING. Whatever a probe had noted
    before it fell over is withdrawn, so "could not read" can never arrive
    at proven() carrying a name; `failed` says what kind of failure it was,
    `transient` whether it was one of the day, and `how` says it in words."""
    kind, words = _failure(exc)
    out["names"], out["name"], out["stated"], out["site"] = [], None, False, None
    out["site_stated"] = False
    out.pop("sample", None)                 # (a Workday sample is a name too)
    out["failed"], out["how"] = kind, f"{lead}: {words}"
    out["transient"] = transient(exc)


def _decoded(raw: bytes, resp) -> str:
    """The first bytes of a page, as text. A cut can land inside one UTF-8
    character, so the tail is trimmed back to a whole one before the charset
    is judged - or ats.best_charset would call an accented page Latin-1 for
    the sake of its last byte, and every name on it would read wrong."""
    for back in range(4):
        try:
            raw[:len(raw) - back].decode("utf-8")
        except UnicodeDecodeError:
            continue
        raw = raw[:len(raw) - back]
        break
    headers = getattr(resp, "headers", None) or {}
    enc = ats.best_charset(raw, headers.get("content-type", ""),
                           getattr(resp, "encoding", None))
    try:
        return raw.decode(enc or "utf-8", "replace")
    except LookupError:                       # a charset nobody has heard of
        return raw.decode("utf-8", "replace")


def _board_page(url: str, head: int = 0) -> str:
    """A board's own hosted page - and never a page its address led off to.

    A PAGE, so robots.txt is asked at every hop (owner's ruling, 2026-10-09):
    this is ats._page with one more condition on each hop, and a refusal is
    an answer, never a retry.

    THE CONDITION: every hop stays on the host that was asked. Measured
    2026-11-18 with a slug that does not exist: <slug>.applytojob.com/apply/
    answers 302 to info.jazzhr.com and on to www.jazzhr.com/job-seekers, a
    marketing page carrying a JSON-LD Organization block of its own - so
    every dead or mistyped JazzHR board "stated" that its employer was
    JazzHR. A vendor's own site is not a board, and what it says about
    itself is not an employer naming itself. The SAME HOST, not the same
    domain: BambooHR, Breezy, Recruitee and iCIMS all keep their marketing
    site on the domain their tenants' boards sit under. A redirect that
    stays on the host is followed as before (a Gusto board whose name
    segment changed still answers at its new address).

    `head` BYTES, where the name is in the page's <head>. Lever's board page
    is some 700 KB of inlined CSS with the board's name in its first
    kilobyte (jobs.lever.co/goswift: 714,503 bytes, measured 2026-11-18),
    and it was downloaded whole for one tag, once for each of the 33 Lever
    boards on file and again for every one found. Asked for as a stream and
    hung up on after `head` bytes - what ats.resolve and the robots.txt
    reader already do - it costs the first 64 KB. Any other page is read
    whole and cut at PAGE_MAX before a pattern sees it.
    """
    home = host_of(url)

    def stay(hop: str):
        # asked BEFORE the hop's robots.txt is, so a host a redirect names
        # is never sent anything (blind review, 2026-11-21)
        if host_of(hop) != home:
            raise ats.AtsError(f"{url} leads off to {host_of(hop)}, which is "
                               f"not the board")

    def one(hop: str):
        if head:
            return ats._one(hop, stream=True)
        return ats._get(hop, allow_redirects=False)

    resp = ats.follow(url, one, may=stay)
    if not head:
        return (resp.text or "")[:PAGE_MAX]
    try:
        # ats._one hands back whatever answered. The two things ats._get
        # does about that are done here: a 429 is honoured at the host gate
        # before it is reported, and anything but a 200 is not a page.
        if resp.status_code == 429:
            ats._back_off(url, resp)
        if resp.status_code != 200:
            raise ats.AtsError(f"HTTP {resp.status_code} for {url}")
        raw = b""
        for chunk in resp.iter_content(chunk_size=16384):
            raw += chunk
            if len(raw) >= head:
                break
    finally:
        resp.close()
    return _decoded(raw[:head], resp)


def _own_page(out: dict, url: str, read, head: int = 0) -> None:
    """Read the board's own hosted page for the name its feed does not state.

    Kept apart from the feed read on purpose. When the page cannot be read,
    what the feed already said - the count, the apply hosts - still stands,
    and `how` says which half failed.
    """
    try:
        read(_board_page(url, head), out)
    except Exception as exc:                        # noqa: BLE001 - see board_says
        _fell_short(out, exc, f"{out.get('how') or 'the board'}; its own page "
                              f"could not be read")


def _ashby_page(page: str, out: dict) -> None:
    # jobs.ashbyhq.com/<slug> assigns the whole board to window.__appData,
    # once per page, and its organization block carries the employer's
    # display name and the website the employer gave Ashby. The slug is in
    # there too (hostedJobsPageSlug) and is not the name: "snd" is Social
    # News Desk, "unison-software" is Unison.
    org = _dig(_embedded(page, r"window\.__appData\s*=\s*"), "organization")
    if _dig(org, "isDemoOrg") is True:
        out["how"] = "ashby marks this board a demonstration, not an employer"
    elif _state(out, [_dig(org, "name")],
                "ashby organization name, stated on the board's own page"):
        site = _dig(org, "publicWebsite")
        out["site"] = site if isinstance(site, str) and site.strip() else None
    else:
        out["how"] = "ashby apply hosts (the board's own page names no organization)"


def _lever_page(page: str, out: dict) -> None:
    # The display name the employer set in Lever ("Swiftly, Inc." where the
    # slug is goswift). twitter:title rather than <title>, which carries the
    # same name with whatever trailing space the employer typed, and rather
    # than og:title, which is the name plus the word "jobs".
    if not _state(out, [_meta(page, "twitter:title")],
                  "lever board name, stated on the board's own page"):
        out["how"] = "lever apply hosts (the board's own page names nobody)"


def _breezy(ref, out: dict) -> None:
    slug = _label(ref)
    rows = ats._json(ats._get(f"https://{slug}.breezy.hr/json"))
    if not isinstance(rows, list):
        raise ats.AtsError("unexpected breezy payload")
    out["n"] = len(rows)
    # company.name, never company.friendly_id: that one repeats the slug
    # ("vetro-fibermap-inc" where the name is "VETRO, Inc").
    if _state(out, [_dig(r, "company", "name") for r in rows],
              "breezy company name, stated on every position"):
        return
    if rows:
        out["how"] = "breezy positions name no company"
        return
    # AN EMPTY BOARD NAMES NOBODY IN ITS FEED - Polco's answers "[]", two
    # bytes. Its hosted page still says whose it is, in a tag of its own.
    # Not og:title, which is a slogan the employer types ("Join Our Team").
    out["how"] = "breezy feed is empty, so it names nobody"
    _own_page(out, f"https://{slug}.breezy.hr/", _breezy_page)


def _breezy_page(page: str, out: dict) -> None:
    if not _state(out, [_meta(page, "breezy-doc-title")],
                  "breezy board title, stated on the board's own page "
                  "(its feed is empty)"):
        out["how"] = "breezy feed is empty and the board's own page names nobody"


def _recruitee(ref, out: dict) -> None:
    slug = _label(ref)
    d = ats._json(ats._get(f"https://{slug}.recruitee.com/api/offers/"))
    offers = _dig(d, "offers")
    if not isinstance(offers, list):
        raise ats.AtsError("unexpected recruitee payload")
    out["n"] = len(offers)
    # An empty Recruitee board states nothing and gets no fallback: the
    # hosted page's og:site_name was seen on two boards only, and two is not
    # a pattern to wire companies on. It goes to the owner's queue.
    if not _state(out, [_dig(o, "company_name") for o in offers],
                  "recruitee company_name, stated on every offer"):
        out["how"] = ("recruitee offers name no company" if offers else
                      "recruitee board lists no offers, so it names nobody")


def _smartrecruiters(ref, out: dict) -> None:
    ident = _path(ref)
    d = ats._json(ats._get(f"https://api.smartrecruiters.com/v1/companies/"
                           f"{ident}/postings?limit=100&offset=0"))
    rows = _dig(d, "content")
    if not isinstance(rows, list):
        raise ats.AtsError("unexpected smartrecruiters payload")
    out["n"] = _count(_dig(d, "totalFound"), len(rows))
    # company.name, never company.identifier ("Skyward1", "IFS1"). It is the
    # ACCOUNT's name, so a product line on its parent's account reads as the
    # parent - "Xplor" for Xplor Recreation - which proven() refuses, rightly.
    if _state(out, [_dig(r, "company", "name") for r in rows],
              "smartrecruiters company name, stated on every posting read"):
        return
    if rows:
        out["how"] = "smartrecruiters postings name no company"
        return
    # NO POSTINGS, NO NAME, and this feed cannot tell a live empty board from
    # an identifier that never existed. The hosted careers page can.
    out["how"] = "smartrecruiters feed lists no postings, so it names nobody"
    _own_page(out, f"https://careers.smartrecruiters.com/{ident}",
              _smartrecruiters_page)


def _smartrecruiters_page(page: str, out: dict) -> None:
    if not _state(out, [_meta(page, "og:site_name")],
                  "smartrecruiters og:site_name, stated on the board's own "
                  "page (its feed is empty)"):
        out["how"] = ("smartrecruiters feed lists no postings and the board's "
                      "own page names nobody")


def _bamboohr(ref, out: dict) -> None:
    slug = _label(ref)
    # The list first: it is what the reader reads, it gives the count, and a
    # tenant that does not answer it is not a board to go looking further at.
    d = ats._json(ats._get(f"https://{slug}.bamboohr.com/careers/list"))
    if not isinstance(d, dict) or "result" not in d:
        raise ats.AtsError("unexpected bamboohr payload")
    rows = d.get("result") if isinstance(d.get("result"), list) else []
    out["n"] = _count(_dig(d, "meta", "totalCount"), len(rows))
    out["how"] = "bamboohr list (the feed states no employer name)"
    # The list names nobody. The careers page does, in og:site_name - and
    # NOT in its <title>, which is the bare word "BambooHR" on every board.
    _own_page(out, f"https://{slug}.bamboohr.com/careers", _bamboohr_page)


def _bamboohr_page(page: str, out: dict) -> None:
    if not _state(out, [_meta(page, "og:site_name")],
                  "bamboohr og:site_name, stated on the board's own page"):
        out["how"] = "bamboohr list (the board's own page names nobody)"


def _rippling(ref, out: dict) -> None:
    # The same page the reader reads. companyName is a field of its own,
    # separate from the board's title, which is free text ("Open
    # Opportunities", "Current Job Openings", "MCM Careers").
    page = _board_page(f"https://ats.rippling.com/{_path(ref)}/jobs")
    data = _inside(page, _NEXT_DATA)
    props = _dig(json.loads(data[0]) if data else None, "props", "pageProps")
    for q in _dig(props, "dehydratedState", "queries") or []:
        key = _dig(q, "queryKey")
        if isinstance(key, list) and "job-posts" in key:
            out["n"] = _count(_dig(q, "state", "data", "totalItems"), out["n"])
    board = _dig(props, "apiData", "jobBoard")
    if _dig(board, "isTest") is True:
        out["how"] = "rippling marks this a test board, not an employer's"
    elif not _state(out, [_dig(board, "companyName")],
                    "rippling companyName, stated on the board's own page"):
        out["how"] = "rippling page states no companyName"


def _jazzhr(ref, out: dict) -> None:
    # The same page the reader reads. The employer is a JSON-LD Organization
    # block, with the website the employer typed beside it. An INACTIVE board
    # has no block at all and is titled "JazzHR - Inactive Career Page" - so
    # the name is read from the block and never from the title, or every
    # switched-off board would say its employer is JazzHR.
    page = _board_page(f"https://{_label(ref)}.applytojob.com/apply/")
    out["n"] = sum(1 for _, t in _JAZZHR_ROW.findall(page)
                   if 4 <= len(html_lib.unescape(t).strip()) <= 90)
    for raw in _inside(page, _LD_JSON, most=20):
        try:
            block = json.loads(raw)
        except ValueError:
            continue
        if _dig(block, "@type") == "Organization" and _state(
                out, [block.get("name")],
                "jazzhr Organization block, stated on the board's own page"):
            site = block.get("url")
            out["site"] = site if isinstance(site, str) and site.strip() else None
            return
    out["how"] = "jazzhr page carries no Organization block (an inactive board has none)"


def _gem(ref, out: dict) -> None:
    # The one call the reader already makes. teamDisplayName is the name the
    # employer's Gem team carries; the reader uses it only to tell a live
    # empty board from a dead slug, and jobBoardExternal is null for a slug
    # that does not exist - which names nobody.
    data, _ = ats._gem_payload(ats._gem_slug(ref))
    posts = _dig(data, "oatsExternalJobPostings", "jobPostings")
    out["n"] = len(posts) if isinstance(posts, list) else 0
    board = _dig(data, "jobBoardExternal")
    if not isinstance(board, dict):
        out["how"] = "gem says no such board exists"
    elif not _state(out, [board.get("teamDisplayName")],
                    "gem teamDisplayName, stated by the board's own API"):
        out["how"] = "gem board states no team name"


def _gusto(ref, out: dict) -> None:
    # The same page the reader reads, and the weakest statement of the lot:
    # no field, only the title pattern "Careers at X". So it is believed only
    # when the page's first heading says the same X. A CLOSED board is titled
    # the bare word "Careers" and has no heading, and names nobody. The ref's
    # own name segment is never read: kaiden-incorporated-<uuid> is Kaiden AI
    # and now redirects to kaiden-ai-<uuid>.
    page = _board_page(ats.GUSTO_BASE + "boards/" + ats._gusto_seg(ref))
    out["n"] = len(set(ats._GUSTO_HREF.findall(page)))
    title, h1 = _inside(page, _TITLE), _inside(page, _H1)
    m = _GUSTO_NAME.fullmatch(_clean(html_lib.unescape(title[0]))) if title else None
    name = m.group(1) if m else ""
    head = _clean(html_lib.unescape(_TAG.sub(" ", h1[0]))) if h1 else ""
    if not name:
        out["how"] = "gusto page names nobody (a closed board's title is the bare word Careers)"
    elif head != name:
        out["how"] = "gusto page title and heading do not agree on a name"
    else:
        _state(out, [name], "gusto page title and heading, stated on the board's own page")


def _paylocity(ref, out: dict) -> None:
    # The board address on file IS the page. ModuleTitle is the name the
    # employer gave the board, keyed by the uuid: the same page fetched with
    # its tail cut off states the same title. It is NOT the tail - Centegix's
    # address ends "34ED-LLC" and Circuit's "TFR-Transit-Inc", while the
    # boards call themselves "Centegix" and "Circuit Transit".
    #
    # THE BOARD'S OWN ADDRESS, AS ITS PAGE STATES IT (`address`, this probe
    # only). One Paylocity board has two ids - /jobs/List/<n> and
    # /jobs/All/<uuid> - and FAAC's /List/ frame lands on its /All/ page. The
    # page gives its /All/ address in <meta property="og:url">, and its
    # pageData's LeadJoinUrl (/Recruiting/PublicLeads/New/<uuid>) the same
    # uuid (Celona's page states both, measured 2026-11-22). The wiring door
    # keys a board found by its /List/ address by it, so a record on file at
    # the bare /All/ address is met (fifth blind review, 2026-11-22). Stated
    # only when og:url is a recruiting.paylocity.com /jobs/All/<uuid> address
    # and the LeadJoinUrl, where the page gives one, is exactly the
    # /Recruiting/PublicLeads/New/<uuid> of that same uuid: a page that
    # disagrees with itself about its id states none, and so does one whose
    # LeadJoinUrl is there in another shape - another uuid with a digit more
    # was taken for no LeadJoinUrl (test review, 2026-11-22). It is an
    # address, never a name.
    url = str(ref or "").strip()
    if host_of(url) != "recruiting.paylocity.com" or not url.startswith("http"):
        out["how"] = "paylocity ref is not a recruiting.paylocity.com board"
        return
    page = _board_page(url)
    data = _embedded(page, r"window\.pageData\s*=\s*")
    jobs = _dig(data, "Jobs")
    out["n"] = sum(1 for j in jobs if str(_dig(j, "JobTitle") or "").strip()) \
        if isinstance(jobs, list) else 0
    if not _state(out, [_dig(data, "ModuleTitle")],
                  "paylocity ModuleTitle, stated on the board's own page"):
        out["how"] = "paylocity page states no ModuleTitle"
    said = _meta(page, "og:url")
    m = _PAYLOCITY_ALL.fullmatch(said)
    given = _dig(data, "LeadJoinUrl")
    lead = _PAYLOCITY_LEAD.fullmatch(str(given).strip()) if given not in (None, "") else None
    if m and host_of(said) == "recruiting.paylocity.com" \
            and (given in (None, "") or (lead and lead.group(1).lower() == m.group(1).lower())):
        out["address"] = said.rstrip("/")


# what a Paylocity board's page says its own id is (_paylocity's `address`)
_PAYLOCITY_UUID = r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
_PAYLOCITY_ALL = re.compile(r"https://recruiting\.paylocity\.com/recruiting/jobs/all/"
                            + _PAYLOCITY_UUID + r"(?:/[^/?#\s\"'<>]{1,200})?/?", re.I)
_PAYLOCITY_LEAD = re.compile(r"(?:https://recruiting\.paylocity\.com)?/recruiting/publicleads/"
                             r"new/" + _PAYLOCITY_UUID + r"/?", re.I)


def _icims(ref, out: dict) -> None:
    # The first page the reader reads. iCIMS writes one sentence of its own
    # into the meta description - "View all current positions at X across
    # all categories and locations." - and X is the ACCOUNT holder. Not the
    # <title>, which the employer rewrites on half of them. The account can
    # be a third party's: Selux's portal says "Council of Industry", an
    # association running a member's board, and that is the owner's call.
    ref = str(ref or "").strip()
    if ref.startswith("http"):
        # A FULL ADDRESS MUST BE AN iCIMS ONE. Every other probe names its
        # vendor's host itself; this one took the host from the ref, so an
        # address out of somebody's page sent the crawler to whatever host
        # it named and read what came back as an iCIMS portal.
        host = host_of(ref).lower()
        if not host.endswith(".icims.com"):
            out["how"] = "icims ref is not an icims.com board"
            return
        base = ref
    else:
        base = f"https://{_label(ref)}.icims.com/jobs/search?ss=1"
    page = _board_page(f"{base}{'&' if '?' in base else '?'}in_iframe=1&pr=0")
    # THE FIRST PAGE ONLY, AND THE ANSWER SAYS SO. The portal pages by
    # number (pr=0, pr=1, ...) and this reads one page, so `n` is what that
    # page showed - 50 on a portal of 50 and on a portal of 5,000 alike.
    # Anything that sizes a board (the owner's "skip the giants") must take
    # the count from the reader, which pages to the end.
    out["n"] = len(set(_ICIMS_ROW.findall(page)))
    out["n_is_partial"] = True
    m = _ICIMS_NAME.match(_meta(page, "description"))
    if not (m and _state(out, [m.group(1)],
                         "icims portal description, stated on the board's own page")):
        out["how"] = "icims page states no employer name"


# A type is here only once a probe for it has been measured on live boards
# and pinned by selftest (check_a_board_is_proven_only_by_its_own_stated_name).
# Everything else answers "no identity probe written for <kind>", states
# nothing, and so can never pass proven().
def _hirebridge(ref, out: dict) -> None:
    # companyname is on every row of the feed the reader reads, and
    # companyurl is the website the account gave Hirebridge (empty on
    # Tribute's), held to the one on file like ashby's. AN EMPTY FEED NAMES
    # NOBODY: a live board with nothing open and a company id nobody holds
    # both answer "[]" (cid 9999999, measured 2026-11-19).
    rows = ats.hirebridge_rows(ref)
    out["n"] = sum(1 for j in rows if ats._text(j.get("jobtitle")))
    out["hosts"] = {host_of(str(j.get("url") or "")) for j in rows[:8]}
    if not _state(out, [j.get("companyname") for j in rows],
                  "hirebridge companyname, stated on every row of the feed"):
        out["how"] = ("hirebridge rows name no company" if rows else
                      "hirebridge feed lists no jobs, so it names nobody (a company "
                      "id nobody holds answers the same way)")
        return
    sites = {ats._text(j.get("companyurl")) for j in rows} - {""}
    if len(sites) > 1:
        # every name the same and two websites: two companies sharing a name
        # on one account, which the website is there to tell apart. Not proven.
        out.update(stated=False, how=f"hirebridge rows give {len(sites)} different "
                                     f"websites ({', '.join(sorted(sites)[:3])}), so which "
                                     f"company the name is is not stated")
    elif sites:
        out["site"] = sites.pop()


def _applicantpro(ref, out: dict) -> None:
    # The board's /jobs/ page carries courierCurrentRouteData, JSON with
    # TWO names, and both are stated: career_site_name is the site the
    # employer set up, organization_name the ApplicantPro account behind it.
    # They differ on a sister brand's site - Black Mountain Software's board
    # is on Caselle's account (2026-11-19) - and a board is held to every
    # name it states, so such a board goes to the owner's queue. The page
    # gives no count, so the list it asks for is asked too, as the reader
    # does: two requests.
    host, page = ats.applicantpro_page(ref)
    # (the page tests "=== 'undefined'" before it assigns, so the
    # marker must be followed by the object itself)
    data = _embedded(page, r"courierCurrentRouteData\s*=\s*(?=\{)")
    out["hosts"] = {host}
    out["n"] = sum(1 for j in ats.applicantpro_jobs(host, page)
                   if isinstance(j, dict) and ats._text(j.get("title")))
    # The SITE's own name is required: without it the account's name alone
    # would prove a sister brand's site for the account (blind review,
    # 2026-11-21).
    if not _clean(_dig(data, "career_site_name")):
        out["how"] = "applicantpro page states no career site name"
    elif not _state(out, [_dig(data, "career_site_name"), _dig(data, "organization_name")],
                    "applicantpro career_site_name and organization_name, stated on "
                    "the board's own page"):
        out["how"] = "applicantpro page states no career site name"


def _teamtailor(ref, out: dict) -> None:
    # The feed the reader reads states the site's name as its own title, and
    # every posting repeats it as hiringOrganization.name; all of them are
    # stated, so a site posting for two companies shows both. A site with
    # nothing open still has its title (Heimdall Power, Corporater, Gecko,
    # Heja, 2026-11-19). It never states a website: hiringOrganization.sameAs
    # is the career site itself.
    host, d = ats.teamtailor_feed(ref)
    items = d["items"]
    out["n"] = sum(1 for i in items if ats._text(i.get("title")))
    out["hosts"] = {host}
    if not _state(out, [d.get("title")] + [_dig(i, "_jobposting", "hiringOrganization", "name")
                                           for i in items],
                  "teamtailor feed title and each posting's hiringOrganization, stated "
                  "by the career site"):
        out["how"] = "teamtailor feed states no name"


_PINPOINT_NAME = re.compile(r"Careers at (.+)")


def _pinpoint(ref, out: dict) -> None:
    # The feed names nobody. The board states its name in two places of its
    # own - its RSS channel title and its front page's og:title, both
    # "Careers at X" - and, like gusto's title and heading, X is believed
    # only when the two agree. An empty board still states it (Democracy
    # Works, 2026-11-19). Never the slug: "clearview" is Clearview AI.
    base = ats.pinpoint_base(ref)
    out["n"] = sum(1 for j in ats._json(ats._page(f"{base}/postings.json", same_host=True))
                   .get("data") or [] if isinstance(j, dict) and ats._text(j.get("title")))
    out["hosts"] = {host_of(base)}
    rss = ats._page(f"{base}/jobs.rss", same_host=True).text or ""
    m = re.search(r"<channel>\s*<title>(.*?)</title>", rss[:20000], re.S)
    a = _PINPOINT_NAME.fullmatch(_clean(html_lib.unescape(m.group(1)))) if m else None
    page = _board_page(base + "/")
    b = _PINPOINT_NAME.fullmatch(_clean(html_lib.unescape(_meta(page, "og:title"))))
    if not a or not b:
        out["how"] = "pinpoint board states no 'Careers at' name in its feed or on its page"
    elif a.group(1) != b.group(1):
        out["how"] = "pinpoint feed title and page title do not agree on a name"
    else:
        _state(out, [a.group(1)], "pinpoint RSS channel title and page og:title, stated by the board")


def _zohorecruit(ref, out: dict) -> None:
    # The page the reader reads: its meta input's org_info is the ACCOUNT -
    # its company_name and the website it gave - so a parent's board states
    # the parent (QuickLaunch's link goes to ElevenX Capital's). Never the
    # page's title (Cuseum's is "Jobs at Careers", the page's name) nor the
    # portal label ("exc" is ElevenX). A board set to hide the name states
    # nothing.
    _url, rows, meta = ats.zoho_board(ref)
    org = meta.get("org_info") if isinstance(meta.get("org_info"), dict) else {}
    out["n"] = sum(1 for j in rows if j.get("Publish") is True
                   and ats._text(j.get("Posting_Title") or j.get("Job_Opening_Name")))
    out["hosts"] = {host_of(str(ref))}
    page_name = ats._text(meta.get("page_name"))
    if org.get("hide_company_name") is True:
        out["how"] = "zohorecruit board hides its company name"
    elif page_name != "Careers":
        # The name is the ACCOUNT's, whatever page of it this is: a sister
        # brand's page on the account would be proven for the account (blind
        # review, 2026-11-21). Every board read had the one default page,
        # "Careers"; another page states nothing until a person looks.
        out["how"] = (f"zohorecruit page {page_name or '(unnamed)'!r} is not the account's own "
                      f"career site (Careers), and the name is the account's, not the page's")
    elif _state(out, [org.get("company_name")], "zohorecruit org_info.company_name, "
                                                "stated on the board's own page"):
        site = ats._text(org.get("website"))
        out["site"] = site or None
    else:
        out["how"] = "zohorecruit page states no company name"


def _trakstar(ref, out: dict) -> None:
    # The feed the reader reads states its employer twice, as its channel's
    # <title> ('Jobs at X') and <description> ('Current open positions at X'),
    # and X is believed only where the two agree (as gusto's title and heading
    # are, and pinpoint's) - even for a board with nothing open (Selerix,
    # Focus School Software, 2026-12-02). A feed that states no one name
    # names nobody, and then says so: never the slug (focusschoolsoftware is
    # Focus School Software), never a posting's ad, and never the tenant's
    # host as a stand-in - it holds the slug by construction, so the desk's
    # judge() would read a slug equal to the company's domain as an apply
    # link on the company's own domain. The host is handed over only with a
    # name. Nothing here asks more than the feed the reader asks: one request.
    url, name, rows = ats.trakstar_board(ref)
    out["n"] = len(rows)
    if not _state(out, [name], "trakstar feed's channel title ('Jobs at X'), agreeing with its "
                               "description ('Current open positions at X'), stated by the board"):
        out["how"] = ("trakstar feed states no one employer name (its title and description do not "
                      "read 'Jobs at X' over 'Current open positions at X')")
        return
    out["hosts"] = {host_of(url)}


def _comeet(ref, out: dict) -> None:
    # company_name on every row of the list the reader reads; a hosted
    # board's page also states the account's name and the website it gave,
    # and both are held to the record. An empty list names nobody unless the
    # board is a hosted page, which still names itself.
    _uid, rows, company = ats.comeet_board(ref)
    out["n"] = sum(1 for j in rows if ats._text(j.get("name")))
    out["hosts"] = {"www.comeet.com"}
    names = [j.get("company_name") for j in rows] + [company.get("name")]
    if not _state(out, names, "comeet company_name on every position" +
                  (", and the hosted board's own name" if company else "")):
        out["how"] = ("comeet board lists no positions, so it names nobody" if not rows
                      else "comeet positions name no company")
        return
    if ats._text(company.get("website")):
        out["site"] = ats._text(company.get("website"))


_JOBVITE_TITLE = re.compile(r"(.+?) Careers")
# How many of a board's postings the probe asks for their employer. A board
# longer than this is named on the part asked only, which proves nothing.
JOBVITE_POSTINGS_ASKED = 40


_ORG_TYPES = {"Organization", "Corporation", "LocalBusiness", "GovernmentOrganization",
              "EducationalOrganization", "NGO", "NonprofitOrganization", "MedicalOrganization",
              "SportsOrganization", "PerformingGroup", "Consortium", "OnlineBusiness"}


def _jobvite_orgs(h) -> list:
    """Every employer a JobPosting's hiringOrganization names - an
    Organization of any kind (or a node of no stated type) by its name, a bare
    string, a list item by item - with "" for one that names nobody. A Person
    is nobody's employer here."""
    if isinstance(h, list):
        return [n for x in h for n in _jobvite_orgs(x)] or [""]
    if isinstance(h, str):
        return [_clean(h)]
    if isinstance(h, dict):
        kind = h.get("@type")
        kinds = set(kind) if isinstance(kind, list) else {kind}
        if kind is None or kinds & _ORG_TYPES or any(
                isinstance(k, str) and k.endswith("Organization") for k in kinds):
            return [_clean(h.get("name"))]
    return [""]


def _jobvite(ref, out: dict) -> None:
    # The list page names its career site only in its <title>, "<Name>
    # Careers" - a pattern around a name, like gusto's - so it is believed
    # only with what EVERY posting's schema.org block says its employer is,
    # all of it stated: a site whose second posting names a sibling company
    # is not this company's alone (blind review, 2026-11-22: one posting
    # stood for the board). They can disagree outright - Absolute's title
    # says "Absolute Security" and its postings "Absolute Software"
    # (2026-11-19) - and then the board states two names and is not proven.
    # A posting that names nobody states nothing for the board. Every read
    # is held to the career site's own path (ats._jobvite_read).
    slug = ats.jobvite_slug(ref)
    _base, page = ats.jobvite_page(slug)
    rows = ats.jobvite_rows(page, slug)
    out["n"] = len(rows)
    out["hosts"] = {ats.JOBVITE_HOST}
    # (a title inside a comment, a script or a template is not the page's)
    title = _inside(ats._cut(page), _TITLE)
    m = _JOBVITE_TITLE.fullmatch(_clean(html_lib.unescape(title[0]))) if title else None
    if not m:
        out["how"] = "jobvite page title names no career site"
        return
    names, unnamed = [m.group(1)], []
    for url, job, _where in rows[:JOBVITE_POSTINGS_ASKED]:
        try:
            body = ats.jobvite_posting(url, slug)
        except ats.AtsError as exc:
            if not isinstance(exc, ats.RobotsRefused) and _failure(exc)[0] == "gone":
                # A POSTING THE LIST CARRIES THAT ANSWERS 404 closed between
                # the list and the probe: the board's answer is for the next
                # plan, never a reason to send a board both checks may pass
                # tomorrow to a person (sixth blind review, 2026-11-22). The
                # list page itself answering 404 is still "gone".
                raise PostingGone(f"jobvite posting {job!r} on the list answered "
                                  f"{_clean(str(exc))[:80]}: it closed while the board was "
                                  f"asked, so the board is asked again on the next plan") from exc
            raise
        said = [o for n in ats.jobposting_nodes(body)
                for o in _jobvite_orgs(n.get("hiringOrganization"))]
        # a posting with no block, or with one block that names nobody beside
        # another that names someone, does not say whose it is
        if not said or "" in said:
            unnamed.append(job)
        names.extend(o for o in said if o)
    if unnamed:
        out["how"] = (f"jobvite posting {unnamed[0]!r} names no employer, so the title's "
                      f"\"{_clean(m.group(1))}\" is not confirmed by every posting")
        return
    whole = len(rows) <= JOBVITE_POSTINGS_ASKED
    _state(out, names, "jobvite page title and every posting's hiringOrganization, stated "
                       "by the career site" if whole else
           f"jobvite page title and the first {JOBVITE_POSTINGS_ASKED} of {len(rows)} postings' "
           f"hiringOrganization; the rest were not asked, so these may not be every name "
           f"the board states", whole=whole)
    if len({strict(n)[0] for n in out.get("names") or []}) > 1:
        out["how"] += (f" - and they do not agree: the title says \"{_clean(m.group(1))}\" "
                       f"and a posting names another employer")


def _trinethire(ref, out: dict) -> None:
    # The list the reader reads - the board's embed, one request, never
    # paged, so the whole board - states its employer in ONE place: its
    # <title>, 'Open Jobs | {Company}', the name the employer registered with
    # TriNet ('SoundThinking, Inc.', 'Green River Data Group Inc.', 'Codoxo',
    # 'Polimorphic', measured 2026-11-23 and 11-24). Exactly that prefix is
    # taken off, the rest unescaped. Nothing else is a name: not the slug in
    # the ref (5502-fraudscope serves Codoxo, and a made-up slug serves the
    # same board), not og:site_name (the vendor, 'TriNet Applicant
    # Tracking'), not a heading. A page that is neither the list nor TriNet's
    # own 'no open jobs' (measured on two empty boards, 2026-11-24: the same
    # title, n 0) is an error (ats.trinethire_rows), never a board that names
    # nobody; every hop is held to the board's own list (ats._trinet_read),
    # and a page that shows a pager raises, so the list read is the whole
    # board. Inside the door's plan this is the answer its read had
    # (ats.trinethire_kept): one request a plan.
    _url, name, rows = ats.trinethire_board(ref)
    out["n"] = len(rows)
    out["hosts"] = {ats.TRINETHIRE_HOST}
    if not _state(out, [name], "trinethire embed's own <title> ('Open Jobs | ...'), stated by the "
                               "board's whole list (it is never paged)"):
        out["how"] = "trinethire embed's <title> names no employer a person could read"


def _jobscore(ref, out: dict) -> None:
    # The feed the reader reads - the board's whole list in one answer, never
    # paged - states its employer in two fields of its own, and the name is
    # believed only where they agree: its <subtitle>, the bare name, and its
    # <title>, 'Careers at ' and the same name (ats.jobscore_name; 'ImageTrend'
    # and 'Finalsite', 2026-11-23 and 11-24). Nothing else is a name: not
    # <author><name> ('ImageTrend HR'), not the slug, not any person - the
    # hiring team is never read (ats.jobscore_feed). A feed that is not this
    # board's whole list (another board's page as its own, a pager, an entry
    # that does not read, no entry at all: an empty feed is not measured) is
    # an error (ats.jobscore_rows), never a board that names nobody. Inside
    # the door's plan this takes the answer the read had (ats.jobscore_kept):
    # one request a plan.
    _url, name, rows = ats.jobscore_board(ref)
    out["n"] = len(rows)
    out["hosts"] = {ats.JOBSCORE_HOST}
    if not name:
        out["how"] = ("jobscore feed's <subtitle> and <title> do not state one name ('X' and "
                      "'Careers at X')")
        return
    if not _state(out, [name], "jobscore feed's own <subtitle>, agreeing with its <title> "
                               "('Careers at ...'), stated by the board's whole feed (it is never "
                               "paged)"):
        out["how"] = "jobscore feed states its employer in no form a person could read"
def _clearcompany(ref, out: dict) -> None:
    # The site states its employer in two places of its own and is believed
    # only where the two agree, as gusto's title and heading and pinpoint's
    # feed and page are: the settings' brandFullName, and the hosted page's
    # <title>, '<brand> - Careers' (an en dash) - 'Clearfield, Inc' and
    # 'Rehrig Pacific Company', measured 2026-11-23. The hosted page's footer
    # links the employer's own website (a.cc-home), which proven() holds to
    # the one on file, as ashby's and jazzhr's. A site whose brand filter
    # (filterOptions.brand) lists brands states each of them beside its name,
    # and proven() holds a board to every name it states; one listing more
    # than one names several companies, which the list does not tell apart (a
    # row names no brand), so its names are not the whole board's statement
    # and it is never proven - the door holds it. Never settings.name (the
    # site's internal label, 'Public - Clearfield, Inc - Career Site'), the
    # slug, orgId or a tenant label; and never a posting page, which answers
    # 200 titled 'Careers' for a posting that is gone. The list is read too,
    # whole (ats.clearcompany_jobs), for `n`. Three requests, every hop held
    # to the site's own addresses; inside the door's plan this is the answer
    # its read had (ats.clearcompany_kept).
    b = ats.clearcompany_board(ref)
    out["n"] = len(b["rows"])
    out["hosts"] = {ats.CLEARCOMPANY_HOST}
    brand, titled = _clean(b["brand"]), _clean(b["page_name"])
    if not brand or not titled:
        out["how"] = ("clearcompany site names nobody: no brandFullName in its settings, or a hosted "
                      "page not titled '<brand> - Careers'")
        return
    if brand != titled:
        out["how"] = ("clearcompany settings (brandFullName) and the hosted page's title do not "
                      "agree on a name")
        return
    brands = list(dict.fromkeys(_clean(x) for x in b["brands"] if _clean(x)))
    how = "clearcompany brandFullName and the hosted page's <title>, stated by the career site"
    if len(brands) > 1:
        how += (f" - and its brand filter lists {len(brands)} brands: one site naming several "
                f"companies, whose rows name no brand, so no name is the whole board's")
    elif brands:
        how += " - and its brand filter lists a brand, stated beside it"
    if _state(out, [brand] + brands, how, whole=len(brands) <= 1):
        # (the footer's link as the settings wrote it - '//www.x/' and 'www.x'
        # name a website too - and _site judges what it names; one that names
        # no host is none, as ashby's and jazzhr's are)
        out["site"] = b["home"] if _site(b["home"]) else None
    else:
        out["how"] = "clearcompany site names its employer in no form a person could read"


# A Phenom search page's <title>, in the shapes measured on the six sites'
# unfiltered search pages (2026-11-23): Phenom's own (Conduent, Adobe, Fiserv's
# second title), Fiserv's first, Qualtrics', WEX's and Snowflake's.
_PHENOM_TITLES = (
    re.compile(r"Search results \| Find available job openings at (.+)"),
    re.compile(r"Jobs at (.+)"),
    re.compile(r"Job Openings at (.+)"),
    re.compile(r"(.+?) Job Openings: Search Results"),
    re.compile(r"Job Search \| Explore Careers at (.+)"),
)


def _phenom(ref, out: dict) -> None:
    # ONE READ OF THE SITE'S UNFILTERED SEARCH PAGE (ats.phenom_site; inside
    # the door's plan the answer its size gate had, ats.phenom_kept). The site
    # is on the employer's own host and states its name in its <head>: its
    # og:site_name ('Conduent', 'Qualtrics', 'WEX', 'Fiserv', 'Adobe'), and
    # its <title> in one of the shapes measured (_PHENOM_TITLES). Where both
    # speak they must agree; with no og:site_name the title alone states it
    # (Snowflake's 'Job Search | Explore Careers at Snowflake'); a page with
    # neither in a shape measured states nothing, never a guess. NEVER a row's
    # or a posting's `client` (Conduent's rows name the end clients it serves),
    # never a posting's companyName (it can be a subsidiary's legal name,
    # 'Conduent Commercial Solutions, LLC'), never refNum, the host, or
    # twitter:site (WEX's reads '@Lychee shadow'). `n` is the page's
    # totalHits: the whole locale board, which the giants gate reads (the
    # reader's own rows are two searches, wire_found.PARTIAL). NO HOSTS (blind
    # review of 2026-11-27): judge() reads `hosts` as where apply links point,
    # and a host holding the company's first label as its own domain, so the
    # site's own host there - the employer's careers host, which a name that
    # merely contains theirs also holds (careers.acmegovholdings.example) -
    # turned a site that names nobody into 'matches'. The host is held to the
    # website on file by the door (ats.phenom_on_site), never by judge().
    s = ats.phenom_site(ref)
    out["n"] = s["total"]
    out["hosts"] = set()
    site = _clean(s["site_name"])
    titled = list(dict.fromkeys(
        _clean(m.group(1)) for t in s["titles"] for rx in _PHENOM_TITLES
        for m in [rx.fullmatch(_clean(t))] if m and _clean(m.group(1))))
    if site and any(t != site for t in titled):
        other = next(t for t in titled if t != site)
        out["how"] = (f"phenom search page's og:site_name \"{site}\" and its <title> "
                      f"(\"{other}\") do not agree on a name")
        return
    if len(titled) > 1:
        out["how"] = "phenom search page has no og:site_name, and its <title>s name more than one"
        return
    if not site and not titled:
        out["how"] = ("phenom search page states no og:site_name and no <title> in a shape "
                      "measured, so it names nobody")
        return
    how = ("phenom og:site_name of the site's search page" + (", agreeing with its <title>" if titled
                                                              else "")
           if site else "phenom search page's <title>, in a shape measured (no og:site_name)")
    if not _state(out, [site or titled[0]], how + ", stated by the career site"):
        out["how"] = "phenom site names its employer in no form a person could read"


_EIGHTFOLD_NAME = re.compile(r"Careers at (\S.*)")


def _eightfold(ref, out: dict) -> None:
    # The careers page the ref names - asked with the ref's own group, and
    # read only where it still answers as that group with PCSX on
    # (ats.eightfold_careers: a shared host answers a group it does not know
    # as another tenant) - states its employer in two places of its own, and
    # the name is believed only where they agree: its <title>, 'Careers at X'
    # (or its og:title, the same words), and its pcsx-data's
    # branding.companyName, X ('UKG', 'Curriculum Associates', 'Aventiv',
    # 'Eightfold', measured 2026-11-23). Nothing else is a name: not the group
    # (volkscience.com is Eightfold's), not the host, not the JSON-LD's sameAs,
    # not a posting's title (the shared host titles every posting 'Careers at
    # Eightfold'), never a person. `n` is data.count from the list's first
    # page, the board's own count (an empty board is not measured: it raises).
    # Two requests; inside the door's plan this is the answer its read had
    # (ats.eightfold_kept).
    b = ats.eightfold_identity(ref)
    out["n"] = b["count"]
    out["hosts"] = {b["host"]}
    page = b["page"][:PAGE_MAX]
    titled = [html_lib.unescape(_clean(t)) for t in _inside(page, _TITLE)]
    shown = [m.group(1) for m in (_EIGHTFOLD_NAME.fullmatch(_clean(s))
                                  for s in titled + [_meta(page, "og:title")] if s) if m]
    brand = _clean(b["brand"])
    if not brand or not shown:
        out["how"] = ("eightfold careers page names nobody: no branding.companyName in its "
                      "pcsx-data, or neither its <title> nor its og:title is 'Careers at ...'")
        return
    if any(_clean(s) != brand for s in shown):
        out["how"] = ("eightfold careers page's title ('Careers at ...') and its pcsx-data "
                      "branding.companyName do not agree on a name")
        return
    if not _state(out, [brand], "eightfold careers page's own <title> ('Careers at ...') and its "
                                "pcsx-data branding.companyName, stated by the career site"):
        out["how"] = "eightfold careers page states its employer in no form a person could read"


def _amazonjobs(ref, out: dict) -> None:
    # amazon.jobs lists every Amazon business, and a row's business_category is
    # what tags it to one (the ref's, the filter the read asks with and every
    # row is held to). What a row states of its EMPLOYER is company_name, the
    # employing legal entity: 'Amazon Web Services, Inc.' on 119 of AWS's 127
    # sales rows and four other entities on the rest, 'Amazon.com Services LLC'
    # among them - which retail's rows state too (measured 2026-11-29). So the
    # names stated are every distinct company_name of the first page of the
    # business's sales category (ats.amazonjobs_identity: one request), `stated`
    # only where that page is the whole search - and NEVER the ref or the
    # business tag, which would be a probe that echoes what it was asked with.
    # proven() needs every name stated to be the company's, so a business whose
    # rows state another entity is held for the owner with the names quoted.
    # `hosts` is empty as phenom's is: the host is Amazon's for every business.
    # `n` is that search's count; the door sizes a PARTIAL kind by its own
    # question (add_company.board_total), never by `n`, as for workday.
    b = ats.amazonjobs_identity(ref)
    out["n"], out["hosts"] = b["hits"], set()
    if not _state(out, b["names"],
                  "amazonjobs feed's company_name (the employing legal entity), stated by the rows "
                  "of the business's sales category" + ("" if b["whole"] else
                  f"; only the first {b['rows']} of {b['hits']} rows were read, so these may not be "
                  f"every name the board states"), whole=b["whole"]):
        out["how"] = "amazon.jobs rows state no company_name in a form a person could read"


def _oracle(ref, out: dict) -> None:
    # THE SITE'S OWN PAGE (ats.oracle_said), one request, and the site's own
    # count (ats.oracle_total), one more: the feed states no employer (every
    # row's LegalEmployer, BusinessUnit, Department and Organization are null,
    # and its organizations facet is an internal label), but the candidate
    # site's page does, twice, in its <head>: og:site_name ('Oracle') and its
    # <title> ('Oracle'), believed only where they agree. The page is held to
    # the ref first (ats.oracle_said): its <base> must state the very site
    # number and host the ref carries, so a page for another site names
    # nobody for this one. Never a row's text (an ad names its employer in
    # prose), the organizations facet, the host, the site number or a
    # person. `n` is the site's own count of jobs, the whole board (the
    # reader asks only the sales categories). No hosts, as phenom: the host is
    # the door's to hold, and the site's own host would turn a page naming
    # nobody into 'matches'.
    s = ats.oracle_said(ref)
    out["n"] = ats.oracle_total(ref)
    out["hosts"] = set()
    site = _clean(s["site_name"])
    titled = list(dict.fromkeys(_clean(t) for t in s["titles"] if _clean(t)))
    if not site or len(titled) != 1:
        out["how"] = ("oracle site's page names nobody: no og:site_name, or not exactly one <title>, "
                      "in its <head>")
        return
    if titled[0] != site:
        out["how"] = (f"oracle site's og:site_name \"{site}\" and its <title> (\"{titled[0]}\") do not "
                      f"agree on a name")
        return
    if not _state(out, [site], "oracle site's own page: its og:site_name, agreeing with its <title>, "
                               "stated by the candidate site"):
        out["how"] = "oracle site states its employer in no form a person could read"


def _jvx_said(jobs: list, field: str) -> tuple:
    """(every distinct name a feed's rows give `field`, how many rows give it
    one): a value that is blank is none."""
    names, rows = set(), 0
    for job in jobs:
        mine = {_clean(v) for v in job.get(field) or ()} - {""}
        names |= mine
        rows += bool(mine)
    return names, rows


def _jobvitefeed(ref, out: dict) -> None:
    # THE FEED IS THE WHOLE BOARD IN ONE ANSWER, so a name it states on EVERY
    # row is the board's whole statement, and nothing less is. Jobvite's own
    # field first: <company>, where any row fills it (Absolute's, 'Absolute
    # Security' on 18 of 18), and then it must be filled on every row. Where
    # no row fills it (Gigamon's is empty on 26 of 26; Tyler's feed has no
    # <company> at all), the account's custom company-name field,
    # company_x0020_name ('Tyler Technologies' on 266 of 266), on every row.
    # A field empty or missing on a row states nothing (the names are kept
    # for the desk); rows that name more than one employer, or a company-name
    # field naming another beside <company>, are every one of those names,
    # stated - which proven() refuses (measured 2026-11-20 and 2026-11-23).
    # One request, held to the reader's own path (ats.jobvitefeed_read): the
    # account's feed and nothing else. NO OTHER FIELD IS READ, a person's
    # name above all: the parser drops hiring_x0020_manager unread.
    _account, jobs, rows, _notes = ats.jobvitefeed_read(ref)
    out["hosts"] = {ats.JOBVITE_FEED_HOST}
    out["n"] = len(rows)                       # one a job: its copies are its places
    total = len(jobs)
    company, company_rows = _jvx_said(jobs, "company")
    custom, custom_rows = _jvx_said(jobs, "company_x0020_name")
    own = f"stated by the account's own feed, on every one of its {total} rows ({len(rows)} jobs)"
    whole = True
    if company_rows:
        names = company | custom
        if company_rows < total:
            whole, how = False, (f"jobvitefeed <company> names an employer on {company_rows} of "
                                 f"its {total} rows only, so it is not the whole board's statement")
        else:
            how = f"jobvitefeed <company>, {own}"
            if len(company) > 1:
                how += " - and they do not agree: its rows name more than one employer"
            if custom - company:
                how += (" - and its company-name field (company_x0020_name) names another name "
                        "beside it")
    elif custom_rows:
        names = custom
        if custom_rows < total:
            whole, how = False, (f"jobvitefeed company-name field (company_x0020_name) on "
                                 f"{custom_rows} of its {total} rows only, so it is not the whole "
                                 f"board's statement (no row fills <company>)")
        else:
            how = (f"jobvitefeed company-name field (company_x0020_name), {own} (no row fills "
                   f"<company>)")
            if len(custom) > 1:
                how += " - and they do not agree: its rows name more than one employer"
    else:
        out["how"] = ("jobvitefeed: the feed names no employer (no row fills <company> or a "
                      "company-name field)")
        return
    if not _state(out, names, how, whole=whole):
        out["how"] = "jobvitefeed: the feed names its employer in no form a person could read"


# SAP SuccessFactors' Career Site Builder names the site twice on its /search/
# page, each time as a pattern around the name in the site's own language:
# its <title> and its meta description (the search words, empty here, stand
# between "Find" and "at"). Measured 2026-11-20 on six boards and 2026-11-22
# on Gainwell's. The two must be one locale's pair and name one name.
_SF_SITE_NAMES = (
    (re.compile(r"(.+?) Jobs"), re.compile(r"Find at (.+)")),                     # en_US
    (re.compile(r"(.+?) - Stellen"), re.compile(r"Bei (.+?) nach suchen")),       # de_DE
    (re.compile(r"(.+?) ofertas de trabajo"), re.compile(r"Buscar en (.+)")),     # es_ES
)
# How many postings the probe asks whose they are. A board of this many or
# fewer is asked about every one of them, and only such a board can be stated
# whole (as jobvite's). A longer board, or one whose total is not stated, is
# asked about the first SF_POSTINGS_SAMPLED on page 1 for the desk to read,
# and states nothing for the whole board: a name stated by part of a board is
# never stated for all of it (seventh blind review, 2026-11-22).
SF_POSTINGS_ASKED = 40
SF_POSTINGS_SAMPLED = 5


def _itemprops(page: str, key: str) -> list:
    """What every <meta itemprop=key> on the page says, in page order, with ""
    for one that says nothing."""
    out, want = [], key.lower()
    for tag in _META_TAG.findall(page or ""):
        if want not in tag.lower():
            continue
        attrs = {k.lower(): (a or b) for k, a, b in _ATTR.findall(tag)}
        if (attrs.get("itemprop") or "").lower() == want:
            out.append(_clean(html_lib.unescape(attrs.get("content") or "")))
    return out


def _successfactors(ref, out: dict) -> None:
    # THE SITE'S NAME IS THE BOARD'S OWN CONFIGURATION: the /search/ page's
    # <title> ('Gainwell Technologies LLC Jobs') and meta description ('Find
    # at Gainwell Technologies LLC'), believed only when the two agree. Then
    # the postings are asked for their <meta itemprop="hiringOrganization">:
    # every one asked must carry one (a posting that names nobody states
    # nothing for the board), and one naming another employer is a second
    # name, so the board is not proven. THE WHOLE BOARD OR NOTHING: a board
    # is stated only when its total is stated and every posting on it was
    # asked (SF_POSTINGS_ASKED or fewer, read to the end by the reader's own
    # walk); a longer one keeps the names of the postings asked, for the
    # desk, and states nothing (Gainwell's 334 included).
    # A POSTING THAT HAS CLOSED PROVES NOTHING EITHER WAY - a 404 or 410, a
    # hop to the site's list, or the site's own page at its address saying so
    # (ats.successfactors_filled: Gainwell's say "Sorry, this position has
    # been filled."): it names nobody for the board and nobody against it,
    # and the next posting on the list is asked in its place,
    # SF_POSTINGS_ASKED in all at most. It is not a failure of the day: a
    # list that keeps a filled posting would answer so every night, and the
    # board would never reach a person (eighth blind review, 2026-11-22).
    # Where every posting asked answers as closed, the board states nothing
    # and goes to the owner, and says so. A posting page that shows no
    # posting and is NOT the site saying so - a block page served 200, an
    # error page, a hop anywhere else - is not a closed posting: what it
    # would name is not known, so the board is not read (unreadable, for a
    # person; repaired 2026-11-22, when five of seven such pages were passed
    # over and the board stated whole on the other two). The posting's own
    # title on a page that shows no posting is not the site saying so either:
    # every open posting carries it (blind review 9, 2026-11-23). And a board is
    # stated whole only with at most ats.SF_SLACK of its postings closed, the
    # churn the walk allows: more is a list carrying postings that name
    # nobody, and what the rest name is not the board's whole statement.
    # Postings written in more than one language are a board that lists one
    # role once in each (JENOPTIK's twins), and state nothing either. The
    # name is whatever the site's admin typed: SPX's says "our team" and Esri
    # Canada's its tenant id - stated as they are, refused by proven() by
    # name. A page off the host and a ref that is not a CSB origin fail in
    # the reader's own words (ats.successfactors_board), and state nothing;
    # a Unify site is asked through its sitemap (_successfactors_unify).
    try:
        origin, page, rows, n, total = ats.successfactors_board(ref)
    except ats.SuccessFactorsUnify as unify:
        _successfactors_unify(unify.origin, out)
        return
    out["hosts"] = {host_of(origin)}
    out["n"] = total if total is not None else len(rows)
    out["n_is_partial"] = total is None             # (no label: page 1's rows only)
    cut = ats._cut(page)
    title = _inside(cut, _TITLE)
    t = _clean(html_lib.unescape(title[0])) if title else ""
    d = _meta(cut, "description")
    said = next(((a.group(1), b.group(1)) for a, b in
                 ((by_title.fullmatch(t), by_words.fullmatch(d))
                  for by_title, by_words in _SF_SITE_NAMES) if a and b), None)
    if not said:
        out["how"] = "successfactors search page's title and description name no career site"
        return
    if _clean(said[0]) != _clean(said[1]):
        out["how"] = (f"successfactors search page's title names \"{_clean(said[0])}\" and its "
                      f"description \"{_clean(said[1])}\": they do not agree on one name")
        return
    small = total is not None and total <= SF_POSTINGS_ASKED
    listed = ats.successfactors_walk(origin, rows, n, total) if small else rows
    # (every posting the board states is on the list: none of its rows lacked
    # a posting's address, and none is past what was read)
    on_list = small and len(listed) >= total
    want = len(listed) if small else SF_POSTINGS_SAMPLED
    names, unnamed, closed, langs, answered, asked = [said[0]], [], [], set(), 0, 0
    for row in listed:
        if answered >= want or asked >= SF_POSTINGS_ASKED:
            break
        asked += 1
        try:
            body = ats.successfactors_posting(row["url"], origin)
        except ats.AtsError as exc:
            if ats.successfactors_closed(exc):
                closed.append(row["title"])
                continue
            raise
        if not ats.successfactors_shown(body):
            if not ats.successfactors_filled(body):
                raise ats.AtsError(f"successfactors posting {row['title'][:60]!r} answered a page "
                                   f"that shows no posting and does not say it has closed (a block "
                                   f"or error page), so the board is not stated")
            closed.append(row["title"])
            continue
        answered += 1
        langs.add(ats.successfactors_language(body))
        orgs = _itemprops(ats._cut(body), "hiringOrganization")
        if not orgs or "" in orgs:
            unnamed.append(row["title"])
        names.extend(o for o in orgs if o)
    if not answered:
        out["how"] = (f"none of the {asked} successfactors postings asked answered as a posting "
                      f"({closed[0] if closed else ''!r} the first): each answered as closed, and a "
                      f"closed posting names nobody, so the board states nothing")
        return
    if unnamed:
        out["how"] = (f"successfactors posting {unnamed[0]!r} names no employer "
                      f"(hiringOrganization), so the site's \"{_clean(said[0])}\" is not "
                      f"confirmed by every posting asked")
        return
    spoken = sorted(langs - {""})
    if len(spoken) > 1:
        # (the names are kept for the desk; a board listing one role once per
        # language is not stated whole, so proven() refuses it)
        _state(out, names, f"successfactors postings asked are written in more than one language "
                           f"({', '.join(spoken)}): a role may be listed once in each, so the "
                           f"board's names are not stated for it whole", whole=False)
        return
    # THE WHOLE BOARD: every posting on its list asked, and at most SF_SLACK
    # of them closed (repaired 2026-11-22)
    every_one = on_list and asked >= len(listed)
    whole = every_one and len(closed) <= ats.SF_SLACK
    gone = (f" ({len(closed)} more on its list answered as closed and name nobody)"
            if closed else "")
    if whole:
        how = (f"successfactors search page title and description, and the hiringOrganization of "
               f"every one of its {answered} open postings{gone}, stated by the career site")
    elif every_one:
        how = (f"successfactors search page title and description, and the hiringOrganization of "
               f"{answered} of its {total} postings{gone}: more than {ats.SF_SLACK} closed is not a "
               f"posting or two closing while it was asked, so these may not be every name the "
               f"board states")
    else:
        many = (f"the {len(listed)} postings on its list (it states {total})"
                if small and len(listed) > total else
                f"its {total if total is not None else 'unstated number of'} postings")
        how = (f"successfactors search page title and description, and the hiringOrganization of "
               f"{answered} of {many}{gone}; the rest were not asked, so these may not be every "
               f"name the board states")
    if not _state(out, names, how, whole=whole):
        out["how"] = "successfactors career site states no name a person could read"
        return
    if len({strict(n_)[0] for n_ in out["names"]}) > 1:
        out["how"] += (f" - and they do not agree: the site calls itself "
                       f"\"{_clean(said[0])}\" and a posting names another employer")


def _unify_languages_unpaired(copies: list, shown: list) -> list:
    """The languages of the rows a Unify read would publish, where they are
    more than one and do not pair; else []. `shown` is (language,
    requisition, address) of every copy asked that showed a posting, and
    `copies` (language, requisition) of every copy asked, closed ones too.
    The reader publishes one row a requisition, its 'en' copy where there is
    one (ats.successfactors_unify): those rows are one role each when they
    are written in one language, or when there is a language A such that
    every row in another is of a requisition a copy in A was asked of (Esri
    Canada's: each French copy the requisition of an English one, open or
    closed). A row with no requisition pairs with nothing."""
    groups: dict = {}
    for lang, req, url in shown:
        groups.setdefault(("n", req[0]) if req else ("at", url), []).append((lang, req))
    rows = [next((c for c in g if c[0] == "en"), g[0]) for g in groups.values()]
    spoken = sorted({lang for lang, _req in rows})
    if len(spoken) <= 1:
        return []
    for a in spoken:
        numbers = {req[0] for lang, req in copies if lang == a and req}
        if all(req and req[0] in numbers for lang, req in rows if lang != a):
            return []
    return spoken


def _unify_unsaid(url: str, why: str) -> str:
    """Why a Unify copy not said to be in English, showing no posting, is
    the board not read: its words are not ones this reader reads, so it is
    never called a block or error page it may not be. The reason first and
    the address after it: a person reads the first 200 characters
    (_failure), and a percent-encoded French address of about 110 cut the
    reason off when it came first (review 11's verifier, 2026-11-23)."""
    return (f"successfactors posting not said to be in English shows no posting, and {why}, so the "
            f"board is not stated: {url} (this reader knows a closed posting's words in English "
            f"only)")


def _successfactors_unify(origin: str, out: dict) -> None:
    # A UNIFY SITE NAMES ITSELF ON EACH POSTING'S OWN PAGE (2026-11-23): its
    # <title> is '<role> Job Details | <site name>' - in French '<rôle>
    # Détails de l'emploi | esricanada' - so the name is the text after the
    # LAST ' | ' ('Aurigo Software Technologies', 'esricanada', 'Octave',
    # measured on all three). Its pages carry no hiringOrganization and its
    # /search/ page lists nothing, so the postings are the board's whole
    # statement, and the list is its sitemap (ats.successfactors_sitemap,
    # the reader's own read: a sitemap robots.txt closes, one with nothing
    # on it and one past the reader's cap are errors). THE WHOLE BOARD OR
    # NOTHING, by the classic probe's rule: stated only when the sitemap
    # lists SF_POSTINGS_ASKED or fewer, every one was asked, at most
    # ats.SF_SLACK of them answered as closed, and the read passed nothing
    # it lists over (below); a longer sitemap is asked
    # about its first SF_POSTINGS_SAMPLED that answer, for the desk, and
    # states nothing. A closed posting proves nothing either way and is
    # passed over (40 asked at most) - and so is a copy in another language
    # than English that shows no posting, of a requisition a copy of which
    # answered closed, by the reader's rule (below); any other page that
    # shows no posting and is not the site saying so, and every other
    # failure, is the board not read.
    # COPIES IN MORE THAN ONE LANGUAGE are the classic probe's language rule,
    # asked of what the reader would publish: it publishes one row a
    # requisition (ats.successfactors_unify_requisition), so a board whose
    # copies in every other language are requisitions a copy in one language
    # was asked of is one role a row - Esri Canada's 16 en_US/fr_CA pairs -
    # and any other is a board that may list a role once in each, its copies
    # under two numbers or with none to pair them by, and is not stated
    # whole (blind review 10, 2026-11-23: the rule was not asked here, and
    # such a board was stated whole and proven with each role published
    # twice). The name is whatever the admin typed: "esricanada" is stated
    # as it is, and proven() refuses it by name.
    postings, passed = ats.successfactors_sitemap(origin)
    out["hosts"] = {host_of(origin)}
    out["n"], out["n_is_partial"] = len(postings), False
    small = len(postings) <= SF_POSTINGS_ASKED
    want = len(postings) if small else SF_POSTINGS_SAMPLED
    names, unnamed, closed, answered, asked = [], [], [], 0, 0
    copies, shown = [], []          # (language, requisition) of each copy asked; of each open one
    shut, blank = set(), []         # requisitions a copy of which answered closed; copies weighed after
    for url in postings:
        if answered >= want or asked >= SF_POSTINGS_ASKED:
            break
        asked += 1
        landed: list = []
        try:
            body = ats.successfactors_posting(url, origin, landed)
        except ats.AtsError as exc:
            if ats.successfactors_closed(exc):
                closed.append(url)
                hop = landed[-1] if landed else ""
                req = ats._sf_requisition(hop)
                copies.append((ats.successfactors_unify_language("", hop, origin), req))
                if req:
                    shut.add(req[0])
                continue
            raise
        where = landed[-1] if landed else url
        try:
            req = ats.successfactors_unify_requisition(body, where, origin)
            copies.append((ats.successfactors_unify_language(body, where, origin), req))
        except ats.AtsError as exc:
            # (a page stating its own address as no address at all, as the
            # reader reads it: the posting is not read, so neither is the board)
            raise ats.AtsError(f"successfactors posting {url}: {exc}, so the board is not "
                               f"stated") from exc
        if not ats.successfactors_shown(body):
            if ats.successfactors_filled(body):
                closed.append(url)
                if req:
                    shut.add(req[0])
                continue
            if copies[-1][0] != "en":
                # A COPY NOT IN ENGLISH THAT SHOWS NO POSTING is the reader's
                # rule (ats.successfactors_unify): closed where a copy of its
                # requisition answered closed - the site's words are read in
                # English only - else not read; weighed once every copy is
                # asked, as its other copy may come later (blind review 11,
                # 2026-11-23: a bilingual board with one role just closed was
                # read whole by the reader and held here "unreadable", its
                # French copy called a block or error page)
                if not req:
                    raise ats.AtsError(_unify_unsaid(url, "it names no requisition to pair with a "
                                                          "closed copy"))
                blank.append((url, req[0]))
                continue
            raise ats.AtsError(f"successfactors posting {url} answered a page that shows no "
                               f"posting and does not say it has closed (a block or error "
                               f"page), so the board is not stated")
        answered += 1
        shown.append((copies[-1][0], req, url))
        cut = ats._cut(body)
        title = _inside(cut, _TITLE)
        t = _clean(html_lib.unescape(title[0])) if title else ""
        site = _clean(t.rsplit(" | ", 1)[1]) if " | " in t else ""
        if site:
            names.append(site)
        else:
            unnamed.append(url)
        # A POSTING NAMING ITS EMPLOYER names it, as on a classic site: the
        # three Unify sites measured carry no hiringOrganization, and where a
        # page does, another employer is a second name, never passed over
        # (blind review 10, 2026-11-23: it was never read here)
        names.extend(o for o in _itemprops(cut, "hiringOrganization") if o)
    for url, n in blank:
        if n not in shut:
            raise ats.AtsError(_unify_unsaid(url, "no copy of its requisition asked answered as closed"))
    closed += [url for url, _n in blank]
    twins = (f"; {len(blank)} of them a copy that shows no posting, of a requisition another copy of "
             f"which the site says has closed" if blank else "")
    total = len(postings)
    if not answered:
        out["how"] = (f"none of the {asked} postings asked from the successfactors sitemap answered "
                      f"as a posting ({closed[0] if closed else ''!r} the first): each answered as "
                      f"closed{twins}, and a closed posting names nobody, so the board states nothing")
        return
    if unnamed:
        out["how"] = (f"successfactors posting {unnamed[0]} names no career site in its title "
                      f"('<role> Job Details | <site>'), so the board's name is not confirmed by "
                      f"every posting asked")
        return
    every_one = small and asked >= total
    # WHAT THE SITEMAP LISTS AND THE READER PASSES OVER - a sitemap its index
    # names on another origin, an address that is not a /job/ posting of this
    # site (another brand's /<Brand>/job/, www., http) - is part of the board
    # nobody asked, so nothing is stated whole while there is any (blind
    # review 10, 2026-11-23: an index's sitemap on http, and a second brand's
    # postings, were passed over and the rest stated "every one it lists
    # asked")
    spoken = _unify_languages_unpaired(copies, shown)
    whole = every_one and len(closed) <= ats.SF_SLACK and not passed and not spoken
    gone = (f" ({len(closed)} more on it answered as closed and name nobody{twins})" if closed else "")
    if whole:
        how = (f"successfactors sitemap and the titles of {answered} of its {total} postings, every "
               f"one it lists asked{gone}, stated by the career site")
    elif every_one and passed:
        how = (f"successfactors sitemap and the titles of {answered} of the {total} postings this "
               f"reader asks{gone}; the sitemap lists more it does not ask ({'; '.join(passed)}), so "
               f"these may not be every name the board states")
    elif every_one and spoken:
        # (the names are kept for the desk; a board that may list one role
        # once per language is not stated whole, so proven() refuses it)
        how = (f"successfactors postings asked are written in more than one language "
               f"({', '.join(l_ or 'none said' for l_ in spoken)}), and not every copy in another "
               f"language is a requisition a copy in one of them was asked of: a role may be listed "
               f"once in each, so the board's names are not stated for it whole")
    elif every_one:
        how = (f"successfactors sitemap and the titles of {answered} of its {total} postings{gone}: "
               f"more than {ats.SF_SLACK} closed is not a posting or two closing while it was "
               f"asked, so these may not be every name the board states")
    else:
        how = (f"successfactors sitemap and the titles of {answered} of its {total} postings{gone}; "
               f"the rest were not asked, so these may not be every name the board states")
    if not _state(out, names, how, whole=whole):
        out["how"] = "successfactors career site states no name a person could read"
        return
    if len({strict(n_)[0] for n_ in out["names"]}) > 1:
        out["how"] += (" - and they do not agree: its postings name more than one (in their titles, or "
                       "as their hiringOrganization)")


# ------------------------------------------- Workday: a sample of its postings
#
# THE OWNER'S RULING OF 2026-11-27. Asked "Build a Workday name check that
# strips the internal code and wires a board only when every job it samples
# names this company (legal forms like Inc. allowed, as today)?", he chose
# "Build the name check (Recommended)": "Own Workdays naming only the company
# get wired. Boards naming a parent or several entities stay in your queue
# with the names quoted. A few job reads per board from your Mac, only when
# the door runs, away from its 11:40 pm and 7:10 am Workday runs."
#
# WHAT A WORKDAY BOARD STATES, measured that evening (11 requests, three
# tenants): nothing for the whole board - the search names nobody and has no
# brand facet - and, on each POSTING's CXS job detail, hiringOrganization.name:
# the tenant's own company label. "LE-1000 Blackbaud, Inc." and "LE-6065
# Blackbaud Pacific Pty Ltd" on Blackbaud's own site (an internal legal-entity
# code in front, one entity per country); "N. Harris Computer Corporation -
# USA" on Cayenta's site inside Harris's tenant (the PARENT, never Cayenta);
# "ES Heil" and "AEV" on Terex's general site (short brand codes, never
# Terex). So a board is judged on a sample, by a rule of its own
# (_workday_proven), and on no other type does a sample count for anything.
#
# THE PROBE (_workday) asks ONE search for 'sales' with a small limit and the
# details of at most WORKDAY_SAMPLED of the postings it lists, reading only
# each detail's hiringOrganization.name (ats.workday_sample,
# ats.workday_hired_by: robots.txt at every hop, the one Workday gate, a 429
# honoured and never asked again, no redirect, no cache). A refusal - robots.txt
# closing it, a 401 or 403 - a 404 (what a closed posting answers is not
# measured), a redirect, and any answer in a shape not measured is an
# UNREADABLE DETAIL: no more is asked of that board, the names read so far are
# kept, and the board is held with them quoted. A failure of the day - a 429, a
# 5xx, the network, robots.txt not answering - withdraws them all and the door
# asks again on its next plan.
#
# ONLY THE DOOR ASKS (workday_sampled, which wire_found.plan opens): every
# other caller of board_says - the desk's accept, the page belt, a ruling, the
# embedded finder - gets the answer it always had, "nothing was asked". And
# NEVER WHILE THE MAC'S OWN WORKDAY JOB READS (workday_quiet, asked at the
# Workday gate right before every request the plan sends - the size, the
# read, robots.txt and the probe): not while that job holds its lock
# (ats.WORKDAY_JOB_LOCK, held by scripts/workday_snapshot.py for as long as
# it runs), not in WORKDAY_QUIET's windows around its starts on the Mac's own
# clock (deploy/launchd/com.sledjobs.workday.plist: 23:40 and 07:10, launchd
# firing on the Mac's local time), and not after Workday answered this plan
# a 429. There the probe asks nothing and the door skips the board, to be
# asked again (review of 2026-11-28: the windows alone, on New York's clock,
# missed the morning read on 6 of 10 mornings, and any zone west of it).
WORKDAY_SAMPLED = 5         # job details asked of one board, at most
WORKDAY_QUIET = ((dt.time(23, 20), dt.time(0, 20)), (dt.time(6, 50), dt.time(7, 50)))
WORKDAY_RUNS = "23:40 and 07:10"
# Workday's internal code in front of a company label, in the one shape
# measured: capital letters, a dash, digits and one space ("LE-1000 ",
# "LE-6065 "). Nothing else is ever taken off a label: one in any other shape
# is kept as written, and then simply fails the name test.
_WD_CODE = re.compile(r"[A-Z]+-[0-9]+ (?=\S)")
_WD_DOOR = 0
_WD_SINCE: float | None = None      # when the door's plan opened (time.monotonic)


def workday_name(label) -> str:
    """A Workday company label as a name: the label as a person reads it
    (_clean), with its leading internal code taken off where it is in the
    shape measured ("LE-1000 Blackbaud, Inc." is "Blackbaud, Inc."), and
    nothing else taken off anything."""
    text = _clean(label)
    code = _WD_CODE.match(text)
    return text[code.end():] if code else text


def _mac_now() -> dt.datetime:
    """The Mac's own wall clock, in its own zone: the clock launchd starts
    the Workday job on. The selftest freezes it here."""
    return dt.datetime.now().astimezone()


def workday_quiet(now: dt.datetime | None = None) -> str | None:
    """None when the wiring door may ask a Workday host now; otherwise why
    not, in words. In this order:

      - Workday answered this plan a 429 (ats._LAST_429, inside the door's
        plan only): its limit is on the caller, so no Workday host is asked
        again in the plan, whatever the gate's capped hold says;
      - the Mac's own Workday job is reading (ats.workday_job_reading: its
        lock is held), whatever the time - its morning read has run past
        08:50, and launchd starts a missed run when the Mac wakes. A lock
        that cannot be asked asks no Workday host;
      - the Mac's clock is inside a window around the job's starts (a
        backstop): 23:20 to 00:20 and 06:50 to 07:50 on the Mac's local
        wall clock, the one launchd fires on, each from its first minute up
        to, not including, its last. An aware `now` is read on the Mac's
        clock, a naive one as that clock's own. A clock that cannot be read
        asks no Workday host at all."""
    if _WD_DOOR and _WD_SINCE is not None:
        last = ats._LAST_429.get("workday")
        if last is not None and last[0] >= _WD_SINCE:
            return (f"Workday asked us to slow down at {last[1]:%H:%M} (HTTP 429), and its limit "
                    f"is on the caller, so no Workday host is asked again in this plan")
    try:
        if ats.workday_job_reading():
            return ("the Mac's own Workday read is running (scripts/workday_snapshot.py holds "
                    f"{ats.WORKDAY_JOB_LOCK.name}), and no other Workday host is asked while it "
                    f"reads")
    except Exception as exc:                            # noqa: BLE001
        return (f"whether the Mac's own Workday read is running could not be told "
                f"({type(exc).__name__}), so no Workday host is asked")
    try:
        when = _mac_now() if now is None else now
        if when.tzinfo is not None:
            when = when.astimezone()
        t = when.time()
    except Exception as exc:                            # noqa: BLE001
        return (f"the Mac's clock could not be read ({type(exc).__name__}), so no Workday "
                f"host is asked")
    for start, end in WORKDAY_QUIET:
        inside = start <= t < end if start < end else (t >= start or t < end)
        if inside:
            return (f"it is {t:%H:%M} on the Mac's clock, inside {start:%H:%M}-{end:%H:%M}, around "
                    f"its own Workday read ({WORKDAY_RUNS}, the Mac's local time), when no "
                    f"Workday host is asked")
    return None


def _workday_may(url: str) -> None:
    """Asked by the Workday gate right before each request the door's plan
    sends, after any wait (ats._GATE_MAY): raises WorkdayQuiet to keep it
    unsent. The size question, the read, robots.txt and the probe alike."""
    quiet = workday_quiet()
    if quiet:
        # (the reason first: a caller that keeps 70 characters of it - the
        # size question's - keeps why, not the address)
        raise WorkdayQuiet(f"not asked: {quiet} ({str(url)[:160]})")


@contextlib.contextmanager
def workday_sampled():
    """Inside it, board_says('workday', ...) asks a board's postings whose they
    are (_workday); outside it nothing is asked. The wiring door's plan
    opens it (wire_found.plan), and nothing else: "only when the door runs"
    (the owner, 2026-11-27). Inside it too: every Workday request is asked of
    workday_quiet at the gate, after its wait (ats._GATE_MAY); a 429 from any
    Workday host stops Workday for the rest of the plan; and the reader's
    first 'sales' reply is the probe's search (ats.workday_kept). Also a
    decorator."""
    global _WD_DOOR, _WD_SINCE
    outer = _WD_DOOR == 0
    if outer:
        _WD_SINCE = time.monotonic()
        ats._GATE_MAY["workday"] = _workday_may
    _WD_DOOR += 1
    try:
        with ats.workday_kept():
            yield
    finally:
        _WD_DOOR -= 1
        if outer:
            ats._GATE_MAY.pop("workday", None)
            _WD_SINCE = None


def _sample_words(s: dict) -> str:
    """What a Workday sample read, for `how` and for every verdict on it: how
    many postings named an employer, of how many asked, of how many the
    search lists, and every label quoted as the tenant wrote it."""
    said = (f'naming {_quoted(s["labels"])}' if s["labels"] else "naming nobody")
    gone = f'; {s["unread"]}' if s.get("unread") else ""
    return (f'workday hiringOrganization of a sample of the board\'s postings, never the whole '
            f'board: {s["named"]} of the {s["asked"]} posting(s) asked - the first {s["listed"]} '
            f'of the {s["of"]} its "{s["term"]}" search lists - {said}{gone}')


def _sampled(out: dict, labels: list, *, total: int, listed: int, asked: int,
             unread: str | None) -> None:
    """Record what a SAMPLE of a Workday board's postings named. The only
    place `sample` is ever set. Never `stated`: a sample is not the whole
    board's statement, and proven() takes it only by the Workday rule."""
    distinct = list(dict.fromkeys(labels))
    names = sorted({workday_name(x) for x in distinct})
    out["names"], out["name"], out["stated"] = names, (names[0] if names else None), False
    out["sample"] = {"term": ats.WD_NAME_TERM, "of": total, "listed": listed, "asked": asked,
                     "named": len(labels), "labels": distinct, "unread": unread}
    out["how"] = _sample_words(out["sample"])


def _workday(ref, out: dict) -> None:
    # ONLY INSIDE THE DOOR'S PLAN, AND NEVER WHILE THE MAC'S OWN JOB READS.
    # workday_quiet is asked before each request here, and again by the gate
    # after its wait, so a window, the job's lock or a 429 that comes
    # mid-sample stops it there: what was read is withdrawn (of the day).
    if not _WD_DOOR:
        out["how"] = ("workday: its identity probe reads a sample of the board's postings and is "
                      "asked only inside the wiring door's plan (wire_found.py; the owner's ruling "
                      "of 2026-11-27), so nothing was asked")
        return

    def may(what: str) -> None:
        quiet = workday_quiet()
        if quiet:
            # (the reason first, as the gate's own words put it: _failure keeps
            # 200 characters, and with the posting's title before it the
            # reason was cut mid-word - repair R3, 2026-11-28)
            raise WorkdayQuiet(f"not asked: {quiet} ({what})")
    may("the Workday board's search")
    api, total, rows = ats.workday_sample(ref, WORKDAY_SAMPLED)
    out["n"] = total
    rows = rows[:WORKDAY_SAMPLED]
    labels, unread, asked = [], None, 0
    for row in rows:
        title = row["title"][:80]
        may(f"the Workday posting {title!r}")
        asked += 1
        try:
            label = _clean(ats.workday_hired_by(api, row["path"]))
        except ats.AtsError as exc:
            if transient(exc):
                raise                      # of the day: the whole sample is withdrawn
            # a refusal or a shape not measured: nothing more is asked of the
            # board, and it is held with what was read
            unread = f"the detail of {title!r} could not be read ({_failure(exc)[1]})"
            break
        if not label or len(label) > NAME_MAX:
            unread = f"the detail of {title!r} names no employer a person could read"
            break
        labels.append(label)
    _sampled(out, labels, total=total, listed=len(rows), asked=asked, unread=unread)


def _workday_sample(said) -> dict | None:
    """The sample a Workday answer carries, where it is in the shape _sampled
    writes - counts that add up, labels as a person reads them, each once,
    and `names` exactly the labels' names - or None. Never for another type."""
    if not isinstance(said, dict) or said.get("kind") != "workday":
        return None
    s = said.get("sample")
    if not isinstance(s, dict):
        return None
    counts = [s.get(k) for k in ("of", "listed", "asked", "named")]
    labels, unread = s.get("labels"), s.get("unread")
    if not all(type(n) is int and n >= 0 for n in counts) \
            or s.get("term") != ats.WD_NAME_TERM \
            or not isinstance(labels, list) \
            or not all(isinstance(x, str) and x and _clean(x) == x and len(x) <= NAME_MAX
                       for x in labels) \
            or len(set(labels)) != len(labels) \
            or not (unread is None or (isinstance(unread, str) and unread.strip())):
        return None
    of, listed, asked, named = counts
    if not (len(labels) <= named <= asked <= listed <= min(of, WORKDAY_SAMPLED)) \
            or (named > 0) != bool(labels):
        return None
    # ONLY THE TWO SHAPES THE PROBE WRITES (review of 2026-11-28): every
    # posting listed asked and named, or the sample stopped at the one detail
    # nobody could read. A worklist's sample with a gap in its own counts and
    # its `unread` blanked - 2 named of 3 asked, 2 asked of 5 listed - is no
    # sample, and its row is not wired.
    if not ((unread is None and named == asked == listed)
            or (unread is not None and asked >= 1 and named == asked - 1)):
        return None
    if said.get("names") != sorted({workday_name(x) for x in labels}):
        return None
    return s


def _holds_name(company: dict, names: list) -> bool:
    """Does any of these names HOLD this company's own name - the record's, or
    an also_known_as - as whole words of it? The strict test (strict, _same)
    read over every run of a name's own words: "Acme Pacific Pty Ltd" holds
    "Acme", where "Pacme" and "Acmeco" do not. Not a name of theirs (that is
    _named); a name with theirs inside it, which is a country's arm of the
    company, a holding company, a longer way of writing it - the board naming
    something of ours, whose it is a person says. A country on OUR name is
    still held to (_same): "Esri" does not hold "Esri Canada", the group's bare
    name being the parent."""
    aka = company.get("also_known_as")
    keys = [strict(k) for k in [_clean(company.get("name"))]
            + ([_clean(a) for a in aka] if isinstance(aka, (list, tuple)) else [])]
    keys = [k for k in keys if k[0]]
    for name in names if isinstance(names, list) else []:
        words = re.findall(r"[^\W_]+", re.sub("[.'`" + chr(0x2019) + "]", "", _clean(name)))
        for i in range(len(words)):
            for j in range(i + 1, len(words) + 1):
                run = strict(" ".join(words[i:j]))
                if any(_same(run, k) for k in keys):
                    return True
    return False


def _workday_proven(company: dict, said: dict, s: dict) -> dict:
    """THE WORKDAY RULE (the owner's ruling of 2026-11-27): a board is this
    company's only when EVERY posting sampled names it - each name, its
    internal code set aside, equal to the record's name or an also_known_as
    by the strict test (_named: legal forms allowed, as today) - all of them
    ONE Workday company (two labels are two entities, even under one name),
    at least two postings named (one job is too little to call a board's
    employer), and no sampled posting's detail unreadable. Anything else is
    refused with every label quoted and the counts said: a parent's name, a
    brand code, another entity, too few, a detail nobody could read.
    `sampled` says which rule judged it; the door wires a Workday board on
    this rule alone."""
    ours = _clean(company.get("name"))
    labels = s["labels"]
    lead = _sample_words(s)
    # WHETHER THE SAMPLE NAMES NOBODY OF OURS (repair R4, 2026-11-28, and the
    # arm follow-up of the second blind verifier, the same night): at least one
    # posting named an employer, and not one name read is this company's - each
    # by the strict test (_named, name by name) - nor even HOLDS this company's
    # name (_holds_name: the record's name or an also_known_as, as whole words
    # of the label). That is a parent's name on a brand's site (Cayenta-shaped)
    # and a group's brand codes (Terex-shaped), and the door files it MISMATCH,
    # as a stated name that is nobody's of ours is on every other type. Two
    # entities under this company's own name, its name beside a parent's, too
    # few postings - and a country's arm of it ALONE ("Acme Pacific Pty Ltd" on
    # every posting, for Acme), or any longer name with theirs inside it - are
    # the board naming something of ours. An arm of the company is not its
    # parent, and the red parent warning on it would be false: they stay
    # `unknown`, and a person says whether the board is theirs. Never a pass.
    mine = [n for n in said["names"]
            if _named(company, {"names": [n], "stated": True, "how": lead})["ok"]]

    def no(why: str, name=None) -> dict:
        return {"ok": False, "sampled": True, "name": name, "why": f"{lead}: {why}",
                "elsewhere": bool(labels) and not mine
                and not _holds_name(company, said["names"])}
    if not labels:
        return no(f'no sampled posting names an employer, so nothing on the board says it is '
                  f'"{ours}"')
    v = _named(company, {"names": said["names"], "stated": True, "how": lead})
    reasons = [] if v["ok"] else [v["why"]]
    if v["ok"] and len(labels) > 1:
        reasons.append(f'the sampled postings name {len(labels)} different Workday companies '
                       f'({_quoted(labels)}), every one a name of "{ours}"\'s: a board hiring for '
                       f'several entities is a person\'s call')
    if s["named"] < 2:
        few = (f'its "{s["term"]}" search lists {s["of"]} posting(s)' if s["of"] < 2 else
               f'{s["named"]} of the {s["asked"]} posting(s) asked named one')
        reasons.append(f"one job is too little to call a board's employer ({few})")
    if s.get("unread"):
        reasons.append("not every posting sampled was read, and a posting nobody could read may "
                       "name anybody")
    if reasons:
        return no("; ".join(reasons), v["name"])
    return {"ok": True, "sampled": True, "name": v["name"], "why": f"{lead}: {v['why']}"}


# ADP's own hosts: a link there is the vendor's, never an employer's website
ADP_OWN_SITES = ("adp.com",)


def _adp_website(href) -> str:
    """The site a link an ADP career centre gives names, as _site reads it
    ('www.rekor.ai' and '//x/' name one too) - or "" for a link that names no
    website: another scheme (javascript:, mailto:), an '@' anywhere, no host,
    or ADP's own host."""
    h = _clean(href) if isinstance(href, str) else ""
    if not h or "@" in h:
        return ""
    try:
        scheme = urllib.parse.urlsplit(h).scheme.lower()
    except ValueError:
        return ""
    site = _site(h) if scheme in ("", "http", "https") else ""
    return "" if any(site == d or site.endswith("." + d) for d in ADP_OWN_SITES) else site


def _adp(ref, out: dict) -> None:
    # ADP STATES NO EMPLOYER NAME, so this probe states none: client-features'
    # CLIENT_NAME and CLIENT_ID are "" to a public caller, organizationalUnits
    # is [] on every row read, and recruitment.html is one static shell for
    # every cid (measured 2026-11-27, four boards). What a career centre DOES
    # state is the employer's own website, in its branding answer - the logo's
    # link, or AdditionalContentPageURL (ats.adp_links; Hidden Level, Rekor,
    # Comtech and Baron Weather, each the website on file) - and that is all
    # this states: `site`, as the career centre wrote it, and `site_stated`,
    # only where every such link names ONE website and it is not ADP's own.
    # Two websites are none, and so is a link naming no host. Never the
    # welcome text or a location label: prose and site labels are not a board
    # naming itself ('120 Water, Inc.' is a site label, Zenner's names a
    # sister company), and the welcome text is never read at all. On adp, and
    # only there, proven() lets that website be the second check (the owner's
    # ruling of 2026-11-27; see THE OWNER'S RULING FOR ADP above proven). One
    # request, the reader's own helper (robots.txt asked, no redirect
    # followed); `n` is not counted here - the reader pages the board - so it
    # is marked partial, and no posting opens anywhere but ADP's own host.
    _url, links = ats.adp_links(ref)
    out["n_is_partial"] = True
    sites: dict = {}
    for where, href in links:
        site = _adp_website(href)
        if site:
            sites.setdefault(site, []).append((where, href))
    nobody = ("ADP states no employer name to the public (CLIENT_NAME is blank), so the board "
              "names nobody")
    if len(sites) == 1:
        site, said = next(iter(sites.items()))
        out["site"], out["site_stated"] = said[0][1], True
        wheres = " and ".join(dict.fromkeys(w for w, _h in said))
        out["how"] = (f"adp career centre's own branding answer (content-links/career-center) "
                      f"gives {site} as the employer's website ({wheres}); {nobody}")
    elif sites:
        out["how"] = (f"adp career centre links {len(sites)} websites ({', '.join(sorted(sites))}), "
                      f"so it states no one website as its own; {nobody}")
    else:
        out["how"] = ("adp career centre links no website of the employer's (no logo link and no "
                      "AdditionalContentPageURL naming one" + (", or only ADP's own" if links else "")
                      + f"); {nobody}")


_PROBES = {"breezy": _breezy, "recruitee": _recruitee,
           "smartrecruiters": _smartrecruiters, "bamboohr": _bamboohr,
           "rippling": _rippling, "jazzhr": _jazzhr, "gem": _gem,
           "gusto": _gusto, "paylocity": _paylocity, "icims": _icims,
           "hirebridge": _hirebridge, "applicantpro": _applicantpro,
           "teamtailor": _teamtailor, "pinpoint": _pinpoint,
           "zohorecruit": _zohorecruit, "comeet": _comeet, "trakstar": _trakstar,
           "jobvite": _jobvite,
           "jobvitefeed": _jobvitefeed, "trinethire": _trinethire,
           "jobscore": _jobscore, "clearcompany": _clearcompany,
           "phenom": _phenom, "eightfold": _eightfold, "successfactors": _successfactors,
           "amazonjobs": _amazonjobs,
           "oracle": _oracle,
           # (on a sample of its postings, inside the wiring door only, and
           # judged by its own rule: the owner's ruling of 2026-11-27)
           "workday": _workday}
# Every type whose board can state its employer at all - the only types a
# found board can be proven on. For a caller that wants to say "no probe for
# this ATS" without making a request to find out.
NAMES_ITS_EMPLOYER = frozenset(_PROBES) | {"greenhouse", "workable", "jibe",
                                           "ashby", "lever"}
# The types whose board states no employer name at all and does state the
# employer's website, with a probe that reads it: adp alone (the owner's
# ruling of 2026-11-27). NOT in NAMES_ITS_EMPLOYER: nothing here names an
# employer, and every door that reads that set reads names.
_SITE_PROBES = {"adp": _adp}
STATES_ITS_WEBSITE = frozenset(_SITE_PROBES)


def board_says(kind: str, ref) -> dict:
    """Ask the board who it belongs to.

    Returns {name, hosts, n, how, names, stated, site, site_stated, kind,
    failed, transient, n_is_partial}:

      name    the employer name the board states, or None. Where it states
              several, the alphabetically first - kept for the callers that
              read one name. proven() reads `names`.
      hosts   the hosts its apply links point at (a set).
      n       how many postings it showed when asked.
      how     where the answer came from, in words a person can read.
      names   EVERY distinct employer name the board states, sorted; empty
              when it states none. A board that states two is saying
              something a single name hides (a parent's board, a group's).
      stated  True only when the names were stated by the employer through
              the board itself - its feed or its own hosted page - and are
              the names of the WHOLE board. Never a slug, a tenant id, the
              tail of an address or a host; and False, with the names that
              were read still listed, when only part of the board was read
              (the first page of a jibe site longer than a page).
      site    the employer's own website where the board states one (ashby,
              jazzhr, clearcompany, adp), else None. proven() holds it to
              the website on file: on every type but adp only ever to
              refuse.
      site_stated
              True only where the board stated ONE website itself, over the
              whole board, and states no name - the adp probe, and nothing
              else, sets it (_adp). On adp, and nowhere else, that website
              is the second check (the owner's ruling of 2026-11-27, proven).
      kind    the type that was asked, as given.
      failed  None when the board was read; otherwise why it was not, for a
              caller that must act on it: "refused" (robots.txt, 401, 403,
              429 - never asked again in the same run), "gone" (404, 410),
              "unreadable" (anything else; `how` says what). Set too when
              the feed answered and only the board's own page did not.
      transient
              True only when the failure was one of the day - a network
              error, a timeout, an HTTP 5xx, an HTTP 429, or a robots.txt
              that did not answer - and False otherwise, a board that read
              included. By cause, not by `failed`: see transient().
      n_is_partial
              True when `n` counts only part of the board: on icims it is
              the first page. Take a board's size from the reader
              (add_company.verify), which pages to the end.
      sample  workday only, and only where its probe read postings (inside
              the wiring door's plan): {term, of, listed, asked, named,
              labels, unread} - the search asked, its total, the postings it
              listed and asked, how many named an employer, every label as
              the tenant wrote it, and the first detail nobody could read.
              `names` are the labels' names (workday_name). Never `stated`;
              proven() judges it by the Workday rule alone.

    NEVER RAISES. A board that cannot be read, or answers in a shape nobody
    recognises, comes back with no name and `how` saying so - and no name is
    never a pass.
    """
    out = {"name": None, "hosts": set(), "n": 0, "how": None,
           "names": [], "stated": False, "site": None, "site_stated": False,
           "kind": kind, "failed": None, "transient": False, "n_is_partial": False}
    try:
        if kind == "greenhouse":
            d = ats._json(ats._get(
                f"https://boards-api.greenhouse.io/v1/boards/{ref}/jobs"))
            jobs = d.get("jobs") or []
            out["n"] = len(jobs)
            # EVERY distinct name goes into `names`. A parent's hub stamps
            # different company_names on different jobs, and `name` alone -
            # the alphabetically first, which is all this used to keep -
            # lets a hub pass whenever that one happens to match.
            _state(out, [j.get("company_name") for j in jobs],
                   "greenhouse company_name, stated by the employer")
            out["hosts"] = {host_of(j.get("absolute_url", "")) for j in jobs[:8]}
        elif kind == "html":
            # AN HTML BOARD IS A PAGE, AND THE PAGE'S HOST IS THE EVIDENCE.
            # 829 companies sit on this type and none of them could be
            # verified at all - judge() answered "unknown" for every one, so
            # a careers URL pasted onto the wrong company was checked by
            # nobody. A listing on the company's own domain cannot be
            # somebody else's board; one on a third-party host is exactly
            # what wants a second look, and says so rather than passing.
            out["hosts"] = {host_of(str(ref))}
            out["n"] = len(ats.fetch_html_titles(str(ref)))
            out["how"] = "html board: the page's own host"
        elif kind == "jibe":
            # Jibe states the employer on every row, which is the strongest
            # signal any of these boards gives: hiring_organization is what
            # the careers site prints on the posting itself.
            d = ats._json(ats._get(f"https://{ref}/api/jobs?page=1&limit=50"
                                   if not str(ref).startswith("http")
                                   else f"{str(ref).rstrip('/')}/api/jobs?page=1&limit=50"))
            jobs = [j.get("data") or {} for j in (d.get("jobs") or [])]
            total = d.get("totalCount")
            out["n"] = _count(total, 0) or len(jobs)
            # ONE PAGE IS NOT THE BOARD. This asks for the first 50 postings,
            # as it always has, and the employer is stated per POSTING - so
            # on a site of 600 the first 50 saying "Acme" says nothing about
            # the sister companies further down, and "stated on every
            # posting" was a claim about 550 rows nobody read. The names are
            # the whole board's only when the page read covers the count the
            # site gives, or - where it gives none - when the page came back
            # short of full. Otherwise they are kept for the desk and NOT
            # marked stated. (No company on file is on jibe yet. One that
            # is, and is longer than a page, goes to the owner's queue until
            # this pages to the end.)
            counted = _count(total, 0) > 0
            whole = total <= len(jobs) if counted else len(jobs) < 50
            _state(out, [j.get("hiring_organization") for j in jobs],
                   "jibe hiring_organization, stated on every posting" if whole else
                   f"jibe hiring_organization on the first {len(jobs)} of "
                   f"{total if counted else 'an unknown number of'} postings; the "
                   f"rest were not read, so these may not be every name the "
                   f"board states", whole=whole)
            out["hosts"] = {host_of(j.get("apply_url", "")) for j in jobs[:8]}
        elif kind == "ashby":
            d = ats._json(ats._get(
                f"https://api.ashbyhq.com/posting-api/job-board/{ref}"))
            jobs = d.get("jobs") or []
            out["n"] = len(jobs)
            out["hosts"] = {host_of(j.get("applyUrl") or j.get("jobUrl") or "")
                            for j in jobs[:8]}
            out["how"] = "ashby apply hosts (the feed states no employer name)"
            # THE FEED NAMES NOBODY - it is {jobs, apiVersion} and nothing
            # else - so this branch could only ever answer "unknown": of the
            # 56 ashby boards in data/board_identity.json not one matched.
            # The board's own page names the organisation. One more request,
            # and only once the feed has answered: a slug whose feed is a 404
            # is not asked a second time.
            _own_page(out, f"https://jobs.ashbyhq.com/{_path(ref)}", _ashby_page)
        elif kind == "lever":
            d = ats._json(ats._get(
                f"https://api.lever.co/v0/postings/{ref}?mode=json"))
            jobs = d if isinstance(d, list) else []
            out["n"] = len(jobs)
            out["hosts"] = {host_of(j.get("applyUrl") or j.get("hostedUrl") or "")
                            for j in jobs[:8]}
            out["how"] = "lever apply hosts (the feed states no employer name)"
            # Same shape as ashby: the feed is a bare list of postings with
            # no company key anywhere, and the hosted list page names the
            # board. That page is ~700 KB of inlined CSS with the name in
            # its first kilobyte, so only its head is read (_board_page) -
            # once, and never per posting.
            _own_page(out, f"https://jobs.lever.co/{_path(ref)}", _lever_page,
                      head=HEAD_MAX)
        elif kind == "workable":
            d = ats._json(ats._get(
                f"https://apply.workable.com/api/v1/widget/accounts/{ref}?details=true"))
            out["n"] = len(d.get("jobs") or [])
            _state(out, [d.get("name") or (d.get("account") or {}).get("name")],
                   "workable account name, stated by the employer")
        elif kind in _PROBES:
            _PROBES[kind](ref, out)
        elif kind in _SITE_PROBES:
            _SITE_PROBES[kind](ref, out)
        else:
            out["how"] = f"no identity probe written for {kind}"
    except Exception as exc:                            # noqa: BLE001
        _fell_short(out, exc, "could not read the board")
    out["hosts"] = {h for h in out["hosts"] if h}
    return out


# The types whose name judge() has read since the day it was written. Every
# other type that names its employer began doing so on 2026-11-18, when
# board_says learned to read it.
_ALWAYS_NAMED = frozenset({"greenhouse", "workable", "jibe"})


def judge(company: dict, said: dict) -> dict:
    """Compare what the board says about itself with what we have on file.

    THE FORGIVING TEST, AND WHERE IT STOPS. A name is "theirs" here when one
    name contains the other once the corporate furniture is dropped (core):
    "Tyler" for "Tyler Technologies". That is right for a person at the desk
    and wrong as proof, because it has no floor - "Jacobs" is inside
    "StreetLight Data (Jacobs)", and the core of "BS&A Software" is "bs",
    which is inside "Hobbs Group".

    It is kept, unchanged, for the answers it has always judged: the three
    types in _ALWAYS_NAMED, and an answer that does not say it was `stated`
    (a caller's own dict). On every other type this function answered
    "unknown" until 2026-11-18, and the doors were built on that: the page
    belt wires on "matches" and otherwise wants the slug to agree,
    wire_embedded files "matches" as clean with nobody looking. So a name
    this function could not see before is believed only on the strict test
    (_named, which is proven() before the website):

      matches   the strict test passes - the board's own name IS theirs.
      CHECK     it passes, but the board gives another website as its own.
                Two companies can carry one name; a person looks.
      unknown   the names only share ground. Exactly what that board
                answered before it could be read, with the reason in `why`.
      MISMATCH  the names share nothing: somebody else's board.
    """
    ours = core(company.get("name", ""))
    aliases = [core(a) for a in (company.get("also_known_as") or [])]
    site = host_of(company.get("website") or "").replace("www.", "")
    verdict, why = "unknown", said.get("how") or ""

    if said.get("name"):
        theirs = core(said["name"])
        near = bool(theirs) and (theirs == ours or theirs in aliases
                                 or theirs in ours or ours in theirs)
        kind = said.get("kind")
        # (a WORKDAY ANSWER is no older answer, whatever its sample says: the
        # substring test never read one, and a name on part of a board is held
        # to the strict test like every name read since 2026-11-18 - it is the
        # wiring door's alone. By its type, never by its sample's shape: a
        # sample the stricter shape rule refused was read loosely - review of
        # 2026-11-28)
        loosely = ((said.get("stated") is not True and kind != "workday")
                   or (isinstance(kind, str) and kind in _ALWAYS_NAMED))
        if not near:
            verdict = "MISMATCH"
            why = (f'board calls itself "{said["name"]}", '
                   f'we have it as "{company.get("name")}"')
        elif loosely:
            verdict = "matches"
            why = f'board calls itself "{said["name"]}"'
        else:
            named = _named(company, said)
            where, theirs_site, ours_site = _website(company, said)
            if not named["ok"]:
                verdict, why = "unknown", named["why"]
            elif where == "other":
                verdict = "CHECK"
                why = (f'board calls itself "{said["name"]}", but gives its '
                       f'website as {theirs_site}, and we have {ours_site}')
            else:
                verdict = "matches"
                why = f'board calls itself "{said["name"]}"'
    elif said.get("hosts"):
        # weaker: an apply host on the company's own domain is corroboration,
        # an ATS-owned host (ashby, lever) tells us nothing either way
        own = [h for h in said["hosts"] if site and site.split(".")[0] in h]
        generic = all(re.search(r"(ashbyhq|lever|greenhouse|workable|myworkday)",
                                h) for h in said["hosts"])
        if own:
            verdict, why = "matches", f"apply links point at {sorted(own)[0]}"
        elif generic:
            verdict = "unknown"
            why = ("every apply link is on the ATS's own domain, so the board "
                   "never says whose it is")
        else:
            verdict = "CHECK"
            why = f"apply links point at {sorted(said['hosts'])[:2]}"
    return {"verdict": verdict, "why": why, "postings": said.get("n", 0)}



# Government vocabulary, used ONLY as a reason to look - never as a verdict.
#
# Measured before trusting it: Concourse, the corporate-finance company that
# started all this, scores 1 hit in 37,540 characters of job descriptions.
# But Seneca - genuinely govtech, autonomous wildfire-suppression drones -
# scores ZERO in 23,540, because a drone engineer's job ad talks about drones.
#
# So a low score is not evidence a board is wrong. It is evidence nobody has
# checked. That distinction is the whole point: this produces a queue for a
# person, and the asymmetric error rule says a wrong removal is invisible and
# permanent while a wrong flag costs somebody two seconds.
GOV = re.compile(r"\b(government|public sector|municipal|municipalit\w*|county|"
                 r"citywide|state and local|SLED|agenc(y|ies)|constituent|"
                 r"resident|taxpayer|public safety|school district|K-12|"
                 r"procurement|permitting|civic|federal)\b", re.I)


def vocabulary(kind: str, ref) -> dict | None:
    """How often a board's own job descriptions talk about government.

    Only worth asking where the ATS hands descriptions over for free in the
    same call. Anything needing a request per posting is not worth 271 boards
    of somebody else's bandwidth for a signal this soft.
    """
    try:
        if kind == "ashby":
            d = ats._json(ats._get(
                f"https://api.ashbyhq.com/posting-api/job-board/{ref}"))
            texts = [j.get("descriptionPlain") or "" for j in d.get("jobs") or []]
        elif kind == "greenhouse":
            d = ats._json(ats._get(
                f"https://boards-api.greenhouse.io/v1/boards/{ref}/jobs?content=true"))
            texts = [ats.plain(j.get("content") or "") for j in d.get("jobs") or []]
        elif kind == "lever":
            d = ats._json(ats._get(
                f"https://api.lever.co/v0/postings/{ref}?mode=json"))
            texts = [j.get("descriptionPlain") or "" for j in (d if isinstance(d, list) else [])]
        else:
            return None
    except Exception:
        return None
    blob = " ".join(texts)
    if len(blob) < 2000:          # too little text to conclude anything from
        return None
    hits = len(GOV.findall(blob))
    return {"chars": len(blob), "hits": hits,
            "per1k": round(1000 * hits / len(blob), 2)}



def redirect_tell(c: dict) -> dict | None:
    """Does this company's own careers page hand you to somebody else?

    The universal acquisition signal, and the only one that works on the 187
    boards where the ATS states no owner. An acquired company's careers page
    stops being theirs: Prepared's links to Axon's greenhouse board, and the
    pattern this repo already records - Rave to Motorola, RoadBotics to
    Michelin - looks the same from outside.

    Compares the FINAL host after redirects against the company's own domain.
    An ATS host is not a tell, because everybody's board is on somebody else's
    domain; a DIFFERENT COMPANY'S domain is.
    """
    site = (c.get("website") or "").rstrip("/")
    if not site:
        return None
    own = host_of(site).replace("www.", "").split(".")[0].lower()
    for path in ("/careers", "/jobs", "/company/careers"):
        try:
            r = ats._get(site + path)
        except Exception:
            continue
        final = host_of(getattr(r, "url", "") or "")
        if not final:
            continue
        bare = final.replace("www.", "").split(".")[0].lower()
        if bare == own or ATS_HOST.search(final):
            return None                      # their own site, or any ATS
        return {"from": site + path, "to": final,
                "why": f"their careers page ends up on {final}, which is "
                       f"neither their domain nor an ATS"}
    return None


ATS_HOST = re.compile(
    r"(greenhouse|lever|ashbyhq|workable|bamboohr|myworkday|recruitee|breezy|"
    r"smartrecruiters|applytojob|paylocity|rippling|icims|jobvite|teamtailor|"
    r"trakstar|recruiterbox|workday|oraclecloud|taleo|successfactors|jazzhr)", re.I)


def slug_tell(c: dict) -> dict | None:
    """Is the board's slug somebody else's name?

    Prepared's careers page names the greenhouse slug "axon". A slug that
    shares nothing with the company's name is not proof of anything - plenty
    are legitimately odd - but combined with the redirect it is the shape of
    an acquisition, and on its own it is worth one look.
    """
    ref = (c.get("ats") or {}).get("ref")
    if not isinstance(ref, str) or ref.startswith("http") or len(ref) < 3:
        return None
    ours = core(c.get("name", ""))
    theirs = squash(ref)
    if not ours or not theirs:
        return None
    if theirs in ours or ours in theirs:
        return None
    for a in (c.get("also_known_as") or []):
        if theirs in core(a) or core(a) in theirs:
            return None
    return {"slug": ref, "why": f'the board slug is "{ref}", which shares '
                                f'nothing with "{c.get("name")}"'}


def audit(c: dict) -> dict:
    """One board on file, asked whose it is: the row main() prints and files.

    WHERE THE NAME SETTLES NOTHING, ASK WHAT THE BOARD TALKS ABOUT. That is
    every board that named nobody ("unknown") - and, since 2026-11-18, an
    ashby or lever board whose stated name matches. Those two types named
    nobody until then, so every one of them was asked this, and it is the
    only thing here that ever noticed Concourse: the name on that board IS
    the name on file, because two companies carry it. A matching name on
    them therefore still gets the vocabulary look, unless the board also
    gives the website we have on file as its own - which a second company
    of the same name cannot do.
    """
    kind, ref = c["ats"]["type"], c["ats"].get("ref")
    said = board_says(kind, ref)
    r = judge(c, said)
    homonym = (r["verdict"] == "matches" and bool(said.get("name"))
               and kind in ("ashby", "lever")
               and _website(c, said)[0] != "same")
    if r["verdict"] == "unknown" or homonym:
        v = vocabulary(kind, ref)
        if v:
            r["vocab"] = v
            if v["per1k"] < 0.05:
                r["verdict"] = "LOOK"
                r["why"] = (
                    f'board calls itself "{said["name"]}", the name we have, '
                    f'and {v["hits"]} government words in {v["chars"]:,} '
                    f'characters of its own job ads - two companies can share '
                    f'a name, and nothing else here says which one this is'
                    if homonym else
                    f'{v["hits"]} government words in {v["chars"]:,} '
                    f'characters of its own job ads - not proof it is '
                    f'the wrong board, but nothing corroborates it either')
    return {"id": c["id"], "name": c["name"], "type": kind, "ref": ref, **r}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--type", help="only this ats type")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--pause", type=float, default=0.4)
    a = ap.parse_args()

    companies = json.loads((DATA / "companies.json").read_text())
    todo = [c for c in companies
            if (c.get("ats") or {}).get("type") in
            ("greenhouse", "ashby", "lever", "workable")]
    if a.type:
        todo = [c for c in todo if c["ats"]["type"] == a.type]
    if not a.all:
        todo = todo[:a.limit]

    print(f"checking {len(todo)} boards\n")
    rows, counts = [], {"matches": 0, "MISMATCH": 0, "CHECK": 0, "unknown": 0}
    for i, c in enumerate(todo, 1):
        r = audit(c)
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
        rows.append(r)
        if r["verdict"] in ("MISMATCH", "CHECK", "LOOK"):
            print(f"  {r['verdict']:9} {c['name'][:30]:32} {r['why'][:82]}")
        if i % 25 == 0:
            print(f"  ... {i}/{len(todo)}", flush=True)
        time.sleep(a.pause)

    out = DATA / "board_identity.json"
    out.write_text(json.dumps(rows, indent=1) + "\n")
    print(f"\n{counts}")
    print(f"written to {out.relative_to(ROOT)}")
    print("\n'unknown' is not 'fine' - it means the board never said whose it "
          "is, or could not be read to say.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
