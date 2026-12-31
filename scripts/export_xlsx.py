#!/usr/bin/env python3
"""Export the dock to the styled workbook (GovTech_Company_Tracker.xlsx).

Reads data/companies.json + data/schema.json (and, where they are, data/scope_profiles.json
and data/board.json); writes exports/GovTech_Company_Tracker.xlsx. Layout matches the
original Cowork spreadsheet: one filterable table per sector tab, Arial, banded rows,
category dropdown, bold-green hiring column.

THE RUNNING LIST OF EVERY COMPANY (the owner, 2026-12-30: "we need a large running list of
companies and their catagories saved somewhere"). The workbook opens on ALL_TAB: every
company on file in one filterable table, A to Z, with its group (sector and category, and
every other group it is filed under), who buys from it, its website and its open roles on
the board. Every tab also says who buys. WHO BUYS is the company's profile
(data/scope_profiles.json: government first, mixed, business first), and "No profile yet"
where none is on file: never guessed from the group, and never "not read", because 278 of
those companies have a buyer answer on file that no profile has taken up yet (review,
2026-12-31). The nightly rebuilds it after the data commit, also on a night the site gate
refuses the deploy (refresh.yml): the sheet is then that night's board, the one the gate
kept off the site, and its unread boards say so row by row. A website the link check found
serving spam or a for-sale page is left off, as the board leaves it off (build_board.
org_record), and a company the owner took off the board shows none. Text that starts with
"=" is written as text: openpyxl would store it as a live formula, and this file is public.

WHERE EACH COMPANY POSTS AND WHAT THE BOARD HAS EVER READ THERE (the owner, 2026-12-30:
"Same sheet should say what service they use, if it can be read, and if it's ever pulled
jobs"). ALL_TAB also says the job board service (board.json's `ats`, named as page_belt
names it), whether the nightly can read it and why not (build_site's own rules: board_state,
no_board_note, unread_since, last_looked, so the sheet says what the company page says), and
the board's record of it: whether it has ever had postings on the board, the first and last
night it did and the most in one night, off the nightly snapshots in data/history. Why a
board does not read is said in plain words only, never the endpoint or the raw error: the
public copy of the board never carries those (build_site.sanitize), and this workbook is
committed to the public repo. A count the board could not take is left blank, never 0
(board_state: ONLY a board we read makes a zero a fact).

SAID AS THE COMPANY PAGE SAYS IT (second review, 2026-12-31). No board on file links no
board: board_url there is the homepage, and the page never calls it a hiring board. A
careers page is "Careers page", never "Own": 22 sit on another firm's service (ApplicantPro,
Teamtailor, LinkedIn) and some on a parent's site, so one on another domain names that
domain. A company filed under another's board (`shares_board_with`) is read, and its roles
listed, under the holder: the sheet says so and takes the holder's read, never "read every
night, 0". Roles a read board holds back are split as the site splits them (build_site.
waiting_split): the ones a nightly read reaches wait to be read; the rest are not listed,
with no promise of a read. A careers page whose host is in a refusals ledger says it turned
our crawler away. A record merged into another (its name now one of the survivor's
also_known_as, e.g. Emergency Reporting into ESO on 2026-12-23) has its postings counted under the
survivor. A hiring note that is a raw read error is said in the same plain words.
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import os
import pathlib
import re
import unicodedata
import zipfile

import openpyxl
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

import conference_trace
import placements

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = ROOT / "exports"

FONT = "Arial"
HEADERS = ["Company", "Location", "Year Founded", "Category", "Description", None,  # [5] set at runtime
           "Also filed under", "Who buys", "Open roles on the board"]

ALL_TAB = "All companies"
ALL_HEAD, ALL_BAND = "34495E", "F2F4F4"
ALL_HEADERS = ["Company", "Sector", "Category", "Also filed under", "Who buys",
               "Government line", "Sells to government?", "Job board service",
               "Can we read it?", "What the reader found", "Open roles on the board",
               "Roles waiting to be read", "Roles not listed, and why",
               "Ever had postings on the board", "First night with postings",
               "Last night with postings", "Most postings in one night", "Job board link",
               "Website", None, "Location", "Description"]          # None: the hiring column
ALL_HIRING = ALL_HEADERS.index(None)
ALL_WIDTHS = [34, 22, 30, 40, 16, 30, 14, 24, 18, 70, 12, 12, 40, 14, 14, 14, 12, 44, 34, 34, 26, 78]
ALL_CENTER = {"Sells to government?", "Can we read it?", "Open roles on the board", "Roles waiting to be read",
              "Ever had postings on the board", "First night with postings",
              "Last night with postings", "Most postings in one night"}
ALL_DATES = {"First night with postings", "Last night with postings"}

# whether the nightly can read a company's board, in a few filterable words
READ_YES, READ_PART, READ_NO = "Yes", "Partly", "No"
READ_NONE, READ_OFF, READ_NEW = "No board on file", "Off the board", "Not on the board yet"
SERVICE_NONE, SERVICE_PAGE = "None on file", "Careers page"
EVER_YES, EVER_NO, EVER_UNKNOWN = "Yes", "No", "Unknown"
# its board's roles were read, and none was listed (fifth review, 2026-12-31: the owner asked
# "if it's ever pulled jobs"; NISC's 27 read last night are held, never listed)
EVER_HELD = "Pulled jobs, none listed"
# why a read board leaves a role it holds unlisted (build_site.NOT_LISTED), in a few words
NOT_LISTED_WHY = {"b2b": "they also sell to businesses",
                  "marker": "the title names work outside state and local government",
                  "abroad": "placed outside the US", "unknown": "who buys from them is not known"}
# the refusal ledgers every crawler on the board's address keeps (data/refusals/)
LEDGERS = ("refresh", "links", "news", "conference-scrub", "role-review")
# a hiring note that is a raw read error (a host, an address, an HTTP status), never printed
RAW_NOTE = re.compile(r"https?://|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|io|net|org|co|us|ai|gov|app|"
                      r"cloud|hr)\b|HTTP \d{3}|network error|non-JSON|no jobs parsed|"
                      r"refused earlier this run|robots\.txt on|robots\.txt asks crawlers not|redirects from", re.I)
# a record merged away whose postings were never its survivor's, by hand from the journal
# (third and fourth reviews, 2026-12-31): {removed id: (whose they were, or None, and why)}.
# The merge moved the name; the past postings stay with the board they were read off.
HAND_FOLDS = {
    # read Concourse AI's board, another company not on file, until it was ruled out
    # (2026-09-08#264); merged into Concourse Tech by name only (2026-10-20#167)
    "concourse": (None, "its postings were Concourse AI's, another company"),
    # read Civix's own Paylocity board (2026-09-08#167; 2026-12-23#10: "the Paylocity board on
    # file is Civix's own"); the same four postings moved to civix on 2026-10-25
    "gcr": ("civix", "its postings were read off Civix's own board"),
}

# the profile's own words, as a person reads them; anything else on file is said as it is
WHO = {"government-first": "Government first", "mixed": "Mixed",
       "business-first": "Business first", "unknown": "Unknown"}
NOT_READ = "No profile yet"
SELLS = {"yes": "Yes", "no": "No", "unclear": "Unclear"}
STATUS_COLOR = {"Yes": "1E8449", "Sales (non-AE)": "B9770E",
                "None found": "7F8C8D", "Unknown": "7F8C8D"}
THIN = Side(style="thin", color="D9D9D9")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

# THE CATEGORY DROPDOWNS READ A HIDDEN SHEET (2026-12-15). Each list was a
# literal formula, '"Fire,Police,..."', and Excel refuses one over 255
# characters: Parks & Rec's ran to 355, and four of its names carry a comma,
# which split each into two choices. A list read off cells has neither limit.
# LISTS holds one column per sector tab, its name in row 1 and its categories
# below, in schema.json order. The dropdown covers the Category column to the
# sheet's last row (it stopped at row 500, and General Gov has 620 companies).
LISTS = "Lists"
LAST_ROW = 1048576            # Excel's last row


def row_values(comp: dict, trace: tuple | None = None, ledger: dict | None = None) -> list:
    """One spreadsheet row. Optional fields render blank rather than crashing
    the run: this exporter once killed a 41-minute refresh over a missing
    year_founded, taking the day's uncommitted data with it. Only the fields
    selftest's validate() actually guarantees may be indexed directly.

    `trace` is (floors, out_of_scope) from conference_trace: the description's
    "exhibited at" list is cut to the tags that show, as the board ships it.
    A tag no floor on file lists is held (owner, 2026-12-23) and the workbook
    refresh.yml commits to the public repo must not name it either.

    A note that is a raw read error ("HTTP 404 for https://api.ashbyhq.com/pos", "refused
    earlier this run: ats.rippling.c") is said in read_trouble's plain words: the board
    never ships it, and this file is public (second review, 2026-12-31)."""
    h = comp["hiring"]
    note = h.get("note")
    if note and h.get("status") == "Unknown" and RAW_NOTE.search(str(note)):
        note = read_trouble(note, ledger or {})
    hire_text = h["status"] + (f" - {note}" if note else "")
    # EVERY OTHER GROUP IT IS FILED UNDER (placements.filings): the company
    # sits on its main group's tab only, so this column is the one place the
    # workbook says it is on other shelves too
    also = "; ".join(f"{f['sector']} / {f['category']}"
                     for f in placements.filings(comp)[1:])
    desc = comp.get("description", "")
    if trace is not None:
        desc = conference_trace.shown_description(desc, comp, *trace)
    return [comp["name"], comp.get("location", ""), comp.get("year_founded"),
            comp["category"], desc, hire_text, also]


def _read(name: str, empty):
    """A data file the workbook ADDS to (profiles, the board): `empty` where it is not
    there or will not read, so a missing one costs its columns, never the workbook."""
    try:
        got = json.load(open(DATA / name))
    except (OSError, ValueError):
        return empty
    return got if isinstance(got, type(empty)) else empty


def who_buys(comp: dict, profiles: dict) -> str:
    """Who buys from a company, by its profile: "No profile yet" where there is none."""
    p = profiles.get(comp.get("id"))
    b = p.get("buyers") if isinstance(p, dict) else None
    return WHO.get(b, str(b)) if b else NOT_READ


def gov_line(comp: dict, profiles: dict) -> str:
    """What the company calls its government line, by its profile ("" where none)."""
    p = profiles.get(comp.get("id"))
    words = p.get("gov_line") if isinstance(p, dict) else None
    return "; ".join(str(w) for w in words if str(w).strip()) if isinstance(words, list) else ""


def hidden_links() -> set:
    """The links the board does not carry (build_board.hidden_links: spam or a for-sale
    page), read off this workbook's own data folder."""
    health = _read("link_health.json", {})
    if not health:
        return set()
    try:
        import link_check
        return set(link_check.hidden(health))
    except Exception:                              # noqa: BLE001 - no list, no link left off
        return set()


def refusals() -> tuple:
    """(the refresh ledger's hosts, every ledger's hosts with the latest refusal of each):
    data/refusals/<name>.json {"hosts": {host: {"at", "why"}}}. The first names why a board
    the nightly reads would not answer; the second, why a careers page it cannot list
    turned a crawler away (the link check and the newsroom reader ask the same hosts)."""
    def hosts(name):
        h = _read(f"refusals/{name}.json", {}).get("hosts")
        return {k: v for k, v in h.items() if isinstance(v, dict)} if isinstance(h, dict) else {}
    refresh, every = hosts("refresh"), {}
    for name in LEDGERS:
        for host, e in hosts(name).items():
            if str(e.get("at") or "") >= str((every.get(host) or {}).get("at") or ""):
                every[host] = e
    return refresh, every


def host_key(url) -> str:
    """The one name a host is refused under (ats.refusal_key), "" for none."""
    try:
        import ats
        return ats.refusal_key(url)
    except Exception:                              # noqa: BLE001 - no key, no lookup
        return ""


def turned_away(org: dict, every: dict) -> str:
    """"; <why> (noted <date>)" where the board's own host is in a refusals ledger."""
    e = every.get(host_key(org.get("board_url"))) if every else None
    if not isinstance(e, dict) or not e.get("why"):
        return ""
    on = str(e.get("at") or "")[:10]
    return f"; {read_trouble(e['why'], {})}" + (f" (noted {on})" if on else "")


def orgs_by_id(board: dict) -> dict:
    """{company id: its organization record on the board}."""
    return {o.get("id"): o for o in board.get("organizations") or [] if isinstance(o, dict)}


def open_roles(org: dict | None):
    """The open roles the board shows for a company, or None (a blank cell) where nobody
    could count them: a board on file that did not read, no board on file, or no record on
    the board at all. build_site.open_count prints an em dash in the same places."""
    import build_site
    if not isinstance(org, dict):
        return None
    n = org.get("open_roles")
    n = n if isinstance(n, int) else 0
    return n if n or build_site.board_state(org) == "read" else None


def waiting(org: dict | None) -> tuple:
    """(roles waiting to be read, "N: why" of the roles not listed) for a read board, as
    build_site.waiting_split and index.html's waitingCorner split its `unread_waiting`: a
    role a nightly read reaches waits to be read; one none reaches is not listed, with no
    promise of a read (the review of 2026-12-08). (None, "") off a read board, and where
    nothing is held: beside an open count of 0 the split is the difference between
    "nothing open", "10 waiting" and "10 not listed"."""
    import build_site
    if not isinstance(org, dict) or build_site.board_state(org) != "read":
        return None, ""
    if not isinstance(org.get("unread_waiting"), int) or org["unread_waiting"] <= 0:
        return None, ""
    try:
        wait, rest = build_site.waiting_split(org)
    except (TypeError, ValueError):
        return None, ""
    gone = sum(k for _, k in rest)
    if len(rest) == 1:
        why = NOT_LISTED_WHY.get(rest[0][0], rest[0][0])
    else:
        why = "; ".join(f"{k} {NOT_LISTED_WHY.get(w, w)}" for w, k in rest)
    return (wait or None), (f"{gone} ({why})" if gone else "")


def sort_key(comp: dict) -> tuple:
    """A to Z as a person reads it: accents set aside ("Pérennia" among the "Pe" names,
    where casefold alone put it after every plain P name), case aside, id to break ties."""
    name = unicodedata.normalize("NFKD", str(comp.get("name") or ""))
    plain = "".join(ch for ch in name if not unicodedata.combining(ch))
    return (plain.casefold(), str(comp.get("id")))


def as_text(cell) -> None:
    """Keep a value that starts with "=" a string: openpyxl stores one as a live formula,
    and names, lines and addresses here come from outside."""
    if isinstance(cell.value, str) and cell.value.startswith("="):
        cell.data_type = "s"


def _ats_names() -> dict:
    try:
        import page_belt
        return dict(page_belt.ATS_NAME)
    except Exception:                              # noqa: BLE001 - a name is a nicety
        return {}


def board_service(comp: dict, org: dict | None, names: dict) -> str:
    """The job board service a company posts on, as a person names it: "Greenhouse",
    "Workable, under Facilities Management Express", "Careers page on applicantpro.com",
    "None on file; posts on LinkedIn"."""
    t = org.get("ats") if isinstance(org, dict) else (comp.get("ats") or {}).get("type")
    t = str(t or "unknown")
    if t == "unknown":
        name = SERVICE_NONE
        pa = org.get("posts_at") if isinstance(org, dict) else None
        if isinstance(pa, dict) and pa.get("label"):
            name += f"; posts on {pa['label']}"
        return name
    name = names.get(t, t)
    if t == "html":
        # NEVER "Own" (second review, 2026-12-31): a careers page is often a page on another
        # firm's service (genasys.applicantpro.com, ycombinator.com) or a parent's site
        name = SERVICE_PAGE
        import build_site
        site = _domain(comp.get("website"))
        # only off a link the company page would show (build_site._safe_url: http(s) and a
        # host), never "on javascript" off a stranger's careers link (third review)
        page = (_domain(build_site._safe_url(org.get("board_url"))) if isinstance(org, dict)
                and isinstance(org.get("board_url"), str) and build_site.board_state(org) != "none" else "")
        if page and page != site:
            name += f" on {page}"
    owner = str((org.get("board_owner") if isinstance(org, dict) else None) or "").strip()
    if owner and not same_firm(comp.get("name"), owner, comp.get("also_known_as")):
        name += f", under {owner}"
    return name


def _domain(url) -> str:
    """A link's domain as a person reads it: its last two labels, three under a two-letter
    country's "co"/"com"/"org"/"gov"/"ac" ("example.co.uk"), "" for none."""
    k = host_key(url) if url else ""
    parts = [p for p in k.split(".") if p]
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in ("co", "com", "org", "gov", "ac", "net"):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else k


def same_firm(name, owner, aka=None) -> bool:
    """Whether a board's owner is only the company's own name over again. The board
    names its owner as the board itself does, so "Gainwell Technologies LLC" owns
    Gainwell's, "Eightfold" Eightfold AI's and "Veralto" that of "Hach (Veralto)",
    beside real parents (Brightly's board is Siemens', Accruent's Fortive's). The same
    firm when one name starts with the other ("VR Systems, Inc", "4M") or either's first
    word of three letters or more is inside the other, as letters and digits; also when
    the owner is one of the company's own other names (`also_known_as`: "Edulog" is
    "Education Logistics") or the company's name is the owner's initials ("GET" is "Global
    Enterprise Technologies"). One left shown ("FMX" under "Facilities Management Express")
    is the same firm's long name, never a stranger's."""
    def words(x):
        return re.findall(r"[a-z0-9]+", str(x or "").casefold())
    a, b = words(name), words(owner)
    if not a or not b:
        return True
    ja, jb = "".join(a), "".join(b)
    if (ja.startswith(jb) or jb.startswith(ja)
            or (len(b[0]) >= 3 and b[0] in ja) or (len(a[0]) >= 3 and a[0] in jb)):
        return True
    if any("".join(words(n)) == jb for n in (aka if isinstance(aka, list) else [])):
        return True
    initials = "".join(w[0] for w in b)
    return len(initials) >= 3 and (a[0] == initials or ja == initials)


_HOST = re.compile(r"[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)+", re.I)


def read_trouble(text, ledger: dict) -> str:
    """Why a board would not read, in plain words and never the endpoint or the raw error
    (build_site.sanitize keeps both off the public copy). The board cuts its reason at 60
    characters ("refused earlier this run: bonterra.wd1.myworkdayjobs.com (ro"), so the
    host it names is looked up, by its start, in the refusals ledger
    (data/refusals/refresh.json), which keeps the whole answer the host gave."""
    raw = str(text or "")
    full = raw
    for frag in _HOST.findall(raw):
        frag = frag.lower().rstrip(".-")
        # the ledger keys a host as ats.refusal_key does ("www.daxko.com" is daxko.com)
        bare = frag[4:] if frag.startswith("www.") else frag
        exact = {frag, bare, host_key("https://" + frag)}
        hits = ([h for h in ledger if h in exact]
                or sorted({h for h in ledger if h.startswith(frag) or h.startswith(bare)}))
        if len(hits) == 1:
            e = ledger[hits[0]]
            full += " " + str((e.get("why") if isinstance(e, dict) else e) or "")
            break
    tail = re.search(r"(?:refused earlier this run:|robots\.txt on)\s+([a-z0-9][a-z0-9-]{3,})\s*$", raw, re.I)
    if full == raw and tail:
        # cut before its dot ("refused earlier this run: governmentwind"): its start, one hit
        frag = tail.group(1).lower()
        hits = sorted({h for h in ledger if h.startswith(frag) or h.startswith("www." + frag)})
        if len(hits) == 1:
            e = ledger[hits[0]]
            full += " " + str((e.get("why") if isinstance(e, dict) else e) or "")
    t = full.lower()
    # a status is a status only as one ("HTTP 404", "answered 403"): Gainwell's reason
    # names a posting count ("list states 404 postings"), never an answer
    status = set(re.findall(r"(?:http|answered|status|a)\s*:?\s*(\d{3})\b", t))
    if "robots.txt" in t and ("network error" in t or "did not" in t or " did n" in t):
        return "its robots.txt did not answer, and the reader reads nothing a robots.txt has not cleared"
    if "challenge" in t:
        return "it turns our reader away with a bot challenge"
    if "robots.txt" in t and ("asks crawlers not" in t or "disallow" in t):
        return "its robots.txt asks crawlers not to read it"
    if "robots.txt" in t and ("until it answers" in t or any(c.startswith("5") for c in status)):
        return ("its robots.txt answered with a server error, and the reader reads nothing a robots.txt "
                "has not cleared")
    if "robots.txt" in t and ("refused" in t or "held at its gate" in t or any(c.startswith("4") for c in status)):
        return "its robots.txt turns our reader away, and the reader reads nothing a robots.txt has not cleared"
    if "robots.txt" in t:
        return "its robots.txt did not clear our reader, and the reader reads nothing a robots.txt has not cleared"
    if "list states" in t:
        return "its list names more postings than it let us read"
    if "429" in status:
        return "it asked our reader to slow down (HTTP 429)"
    if "404" in status:
        return "the board address on file answers 'not found' (HTTP 404)"
    if "410" in status:
        return "the board address on file answers 'gone' (HTTP 410)"
    if "redirects" in t:
        return "the board address on file sends our reader round in redirects"
    if "401" in status:
        return "it asks our reader to sign in (HTTP 401)"
    if "403" in status:
        return "it turns our reader away (HTTP 403)"
    if any(c.startswith("5") for c in status):
        return "its server answered with an error"
    if "refused" in t:
        return "it turned our reader away earlier in the same run"
    if "non-json" in t or "no jobs parsed" in t or "no enumerable" in t:
        return "it answered, but no postings could be read off it"
    return "the read failed"


def can_read(comp: dict, org: dict | None, generated, ledger: dict,
             every: dict | None = None, listed=None) -> tuple:
    """(can the nightly read this company's board, what it found), in the words the
    company page uses: build_site.board_state, no_board_note, unread_since, last_looked.
    `every` is every ledger's hosts (refusals()): a careers page the nightly cannot list,
    or one the page reader reads, whose own host turned a crawler away says so. A board
    that did not read where the company page is wrong says what is true (fifth review,
    2026-12-31): a careers page whose address answered "not found" or whose robots.txt
    refused is no page "the reader cannot list", and one the board listed postings for
    (`listed`, the last such night) did list, until then."""
    import build_site
    every = every or {}
    if not isinstance(org, dict):
        oos = comp.get("out_of_scope")
        if oos:
            on = oos.get("on") if isinstance(oos, dict) else None
            return READ_OFF, "taken off the board" + (f" on {on}" if on else "")
        return READ_NEW, "on file since the last board was built; the next nightly reads it"
    state = build_site.board_state(org)
    if state == "none":
        return READ_NONE, build_site.no_board_note(org)
    if org.get("carried_from"):
        return READ_PART, ("last night's read came back incomplete; the board shows its "
                           f"last whole read, of {org['carried_from']}")
    fail = org.get("read_failed")
    since = build_site.unread_since(org, generated)
    since = f"; not read since {since}" if since else ""
    if state == "read" and fail:
        if org.get("roles_from_storage"):
            return READ_PART, (f"last night's read failed ({read_trouble(fail, ledger)}); "
                               "the board shows the roles stored from its last good read")
        return READ_NO, read_trouble(fail, ledger) + " last night" + since
    if state == "read":
        pr = org.get("page_read")
        g = org.get("on_giants_board")
        giants = sorted(str(k) for k, n in (g.items() if isinstance(g, dict) else ()) if n)
        under = f"; its postings are read on {', '.join(giants)}'s board" if giants else ""
        if isinstance(pr, dict) and pr.get("kind"):
            return READ_YES, ("its careers page is read by the page reader"
                              + (f", last on {pr['on']}" if pr.get("on") else "")
                              + turned_away(org, every) + under)
        return READ_YES, "read every night" + under
    if org.get("unreadable"):
        return READ_NO, read_trouble(org["unreadable"], ledger) + since
    last = build_site.last_looked(org)
    # build_board drops a careers page's own read error (a page that read nothing is "not
    # enumerable", never "failed"), so the company's hiring note from the same night is
    # the one record of a dead address or a refusal (CODY Systems' 404, Ensight's robots.txt)
    h = comp.get("hiring") if isinstance(comp.get("hiring"), dict) else {}
    err = str(h.get("note") or "")
    tonight = bool(generated) and str(h.get("checked") or "")[:10] == str(generated)[:10]
    away = turned_away(org, every)
    if not fail and tonight and h.get("status") == "Unknown" and RAW_NOTE.search(err):
        why = read_trouble(err, ledger)
        same = away.startswith(f"; {why}")     # the same refusal, said once
        if re.search(r"refused earlier this run", err, re.I):
            # A HOLD, NOT A READ (sixth review): the nightly sent nothing to a host another
            # crawler was refused by within the day (ats.RefusedEarlier), so never "last
            # night": the refusal as the ledger dates it
            note = away[2:] if same else why
        else:
            note = why + " last night"
        if same:
            away = ""
    elif listed:
        note = (read_trouble(fail, ledger) if fail else
                "no postings could be read off its careers page") + " last night"
    else:
        note = "a custom careers page the nightly reader cannot list"
        if fail:
            note += f" ({read_trouble(fail, ledger)} last night)"
    if listed:
        note += f"; the board last listed postings for it on {listed}"
    note += away
    if last and not (listed and str(last) <= str(listed)):
        note += f"; last looked at on {last}"
    return READ_NO, note + since


def shared_read(comp: dict, org: dict | None, orgs: dict, names: dict, reads: dict):
    """(holder's name, its can_read) where this company is filed under another company's
    board (`shares_board_with`: build_board reads the board once, under the holder, and
    lists its roles there), or None. Nobody reads a board for the follower itself, so its
    own record says "read every night" over a count of 0 that nobody took. It says the two
    share one board, filed under the holder: never "read and listed" where the holder's
    board reads nothing, and never "X's board" where the holder was picked arbitrarily
    (board_owner_unverified: Vermont Systems and RecDesk are both Xplor's) (third review)."""
    hid = org.get("shares_board_with") if isinstance(org, dict) else None
    holder = orgs.get(hid) if isinstance(hid, str) else None
    if not isinstance(holder, dict):
        return None
    hname = str(holder.get("name") or hid)
    state, found = can_read(holder, holder, reads.get("generated"), reads.get("ledger") or {},
                            reads.get("every") or {})
    return hname, state, f"it shares one board with {hname}, filed under {hname}: {found}"


def merged_ids(companies: list) -> dict:
    """{an id no longer on file: the company it was merged into}, where exactly one company
    names it: a brand's `was_id` / `was_also` (the fold's own record of the id it removed:
    PerfectMind on Xplor Recreation, Simpleview on Granicus), or one of its own other names
    (`also_known_as`, a brand's name: a merge writes the removed record's name there,
    "Emergency Reporting" on ESO), whole or before a bracket ("Matterhorn (Court Innovations)" on Catalis).
    A name two companies claim folds nowhere, a live id never: a wrong fold would hand one
    firm another's record. HAND_FOLDS overrules the names: where a removed record's postings
    were another firm's, they go to that firm, or where that firm was merged, else nowhere
    (fifth review: a firm merged away from the web admin never stops the nightly)."""
    def slug(n):
        return re.sub(r"[^a-z0-9]+", "-", str(n or "").casefold()).strip("-")
    live = {c.get("id") for c in companies}
    seen: dict = {}
    for c in companies:
        if not isinstance(c, dict):
            continue
        aka, brands = c.get("also_known_as"), c.get("brands")
        aka = aka if isinstance(aka, list) else []
        brands = brands if isinstance(brands, list) else []
        keys = set()
        for n in aka + [b.get("name") if isinstance(b, dict) else b for b in brands]:
            if isinstance(n, str):
                keys |= {slug(n), slug(n.split("(", 1)[0])}
        for b in brands:
            if isinstance(b, dict):
                was = [b.get("was_id")] + (b.get("was_also") if isinstance(b.get("was_also"), list) else [])
                keys |= {w for w in was if isinstance(w, str)}
        for k in keys:
            if k and k not in live and k not in HAND_FOLDS:
                seen.setdefault(k, set()).add(c.get("id"))
    folds = {k: next(iter(v)) for k, v in seen.items() if len(v) == 1}
    for k, (to, _why) in HAND_FOLDS.items():
        to = to if to in live else folds.get(to)
        if to in live and k not in live:
            folds[k] = to
    return folds


def postings_history(folder: pathlib.Path, merged: dict | None = None) -> tuple:
    """({company id: (first night, last night, most postings in one night)}, the first
    night on record or None), off the board's nightly snapshots (data/history, one
    `ids` list a night, each id "<company id>::<title>::<hash>"). None where there is no
    record at all: then nobody can say a company never had a posting. A company's own early
    ids each count, as the board counted them (an early night's id has no hash, so one title
    listed 17 times is 17 ids: Recycle Track Systems' 20); a hashed id twice on one night is
    one posting (EverDriven's 2026-09-03: 15, never 23). An id merged away (merged_ids)
    counts under its survivor, and a posting both records listed on one night once: by
    its title, the most either record listed it, since the two copies' links, so their
    hashes, differ (Emergency Reporting's 16 were ESO's 16, never 32: third review). A
    night whose date is no real date is skipped, never a crash that leaves the nightly's
    sheet stale."""
    merged = merged or {}
    by: dict = {}
    start = None
    for f in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            snap = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        ids = snap.get("ids") if isinstance(snap, dict) else None
        day = str((snap.get("date") if isinstance(snap, dict) else None) or f.stem)[:10]
        if not isinstance(ids, list) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            continue
        try:
            dt.date.fromisoformat(day)
        except ValueError:
            continue
        start = day if start is None or day < start else start
        night: dict = {}
        seen: set = set()
        for i in ids:
            if isinstance(i, str) and "::" in i:
                co, rest = i.split("::", 1)
                # a hashed id (since 2026-08-23: url + location) twice on one night is one
                # posting on two rows (b6457ddd: EverDriven's 8, captured and fetched); an
                # early id has no hash, so its repeats are postings the id cannot tell apart
                if "::" in rest:
                    if i in seen:
                        continue
                    seen.add(i)
                # one title however its dashes and spaces were typed ("EMS/Fire – (East)")
                title = " ".join(re.sub(r"[\W_]+", " ", unicodedata.normalize(
                    "NFKD", rest.split("::", 1)[0])).casefold().split())
                night.setdefault(merged.get(co, co), {}).setdefault(co, collections.Counter())[title] += 1
        for co, sources in night.items():
            union = collections.Counter()
            for listed in sources.values():
                union |= listed
            n = sum(union.values())
            first, last, most = by.get(co, (day, day, 0))
            by[co] = (min(first, day), max(last, day), max(most, n))
    return by, start


def ever_values(comp: dict, history: dict, start) -> list:
    """[ever had postings, first night, last night, most in one night] for ALL_TAB."""
    if start is None:
        return [EVER_UNKNOWN, None, None, None]
    got = history.get(comp.get("id"))
    if not got:
        return [EVER_NO, None, None, None]
    first, last, most = got
    return [EVER_YES, dt.date.fromisoformat(first), dt.date.fromisoformat(last), most]


def pulled(org: dict | None) -> int:
    """The roles the board read off this company's board and holds unlisted: waiting to be
    read, off topic or federal (build_board's unread_waiting, offtopic_dropped,
    federal_dropped). History records only listed postings, so these are the only record
    that a board with no listed night pulled jobs."""
    if not isinstance(org, dict):
        return 0
    return sum(n for n in (org.get(k) for k in ("unread_waiting", "offtopic_dropped", "federal_dropped"))
               if isinstance(n, int) and not isinstance(n, bool) and n > 0)


def _bare_url(url) -> str:
    """A link as one site: no scheme, no www., no trailing slash, any case."""
    u = str(url or "").strip().casefold()
    u = re.sub(r"^[a-z][a-z0-9+.-]*://", "", u)
    return (u[4:] if u.startswith("www.") else u).rstrip("/")


def same_book(new: pathlib.Path, old: pathlib.Path) -> bool:
    """Whether two workbooks hold the same sheets. openpyxl stamps each save's time in
    docProps/core.xml, so a list rebuilt on unchanged data differs byte for byte: the
    nightly then committed 766 KB of nothing (fifth review, 2026-12-31)."""
    try:
        with zipfile.ZipFile(new) as x, zipfile.ZipFile(old) as y:
            names = sorted(set(x.namelist()) - {"docProps/core.xml"})
            if names != sorted(set(y.namelist()) - {"docProps/core.xml"}):
                return False
            return all(x.read(n) == y.read(n) for n in names)
    except Exception:                          # noqa: BLE001 - a book that will not compare is
        return False                           # no reason to keep it (zlib.error, EOFError: sixth review)


def all_values(comp: dict, profiles: dict, orgs: dict, trace: tuple | None = None,
               reads: dict | None = None) -> list:
    """One row of ALL_TAB, in ALL_HEADERS order (the hiring text where the header is
    None): the sector tab's own fields (row_values) with the company's sector, who buys,
    its job board and the board's record of it beside them. `reads` carries what the
    board columns need ({"names", "ledger", "generated", "history", "start"}); without
    it they say nobody knows rather than guess."""
    import build_site
    reads = reads or {}
    name, location, _year, category, desc, hire_text, also = row_values(
        comp, trace, reads.get("ledger"))[:7]
    org = orgs.get(comp.get("id"))
    sells = comp.get("sells_to_gov")
    names = reads.get("names") or {}
    service = board_service(comp, org, names)
    ever = ever_values(comp, reads.get("history") or {}, reads.get("start"))
    state, found = can_read(comp, org, reads.get("generated"), reads.get("ledger") or {},
                            reads.get("every") or {}, ever[2].isoformat() if ever[2] else None)
    # no board on file links no board: board_url there is the homepage (build_site, the
    # company page: "Open their hiring board" only where state != "none"); nor does a
    # board whose board_url is the homepage again (build_board.board_url falls back to the
    # website for a Workday, ADP, Jibe or Comeet board: Adtran's is www.adtran.com)
    link = org.get("board_url") if isinstance(org, dict) and build_site.board_state(org) != "none" else None
    if link and _bare_url(link) == _bare_url(comp.get("website")):
        link = None
    count, (wait, gone) = open_roles(org), waiting(org)
    shared = shared_read(comp, org, orgs, names, reads)
    if shared:
        hname, state, found = shared
        service += f", shared with {hname}"
        count, wait, gone = None, None, ""
        if ever[0] == EVER_NO:
            held = ever_values(orgs[org["shares_board_with"]], reads.get("history") or {},
                               reads.get("start"))
            if held[0] == EVER_YES:
                ever = [f"Yes, under {hname}", None, None, None]
    elif ever[0] == EVER_NO and pulled(org):
        ever = [EVER_HELD, None, None, None]
    site = comp.get("website") or ""
    if site in (reads.get("hidden") or ()) or state == READ_OFF:
        site = ""
    row = {"Company": name, "Sector": comp.get("sector", ""), "Category": category,
           "Also filed under": also, "Who buys": who_buys(comp, profiles),
           "Government line": gov_line(comp, profiles),
           "Sells to government?": SELLS.get(sells, str(sells or "")),
           "Job board service": service,
           "Can we read it?": state, "What the reader found": found,
           "Open roles on the board": count, "Roles waiting to be read": wait,
           "Roles not listed, and why": gone,
           "Ever had postings on the board": ever[0], "First night with postings": ever[1],
           "Last night with postings": ever[2], "Most postings in one night": ever[3],
           "Job board link": str(link) if link and str(link).startswith("http") else "",
           "Website": site, None: hire_text, "Location": location,
           "Description": desc}
    return [row[h] for h in ALL_HEADERS]


def _header(ws, headers: list, head: str) -> None:
    for c, h in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=c, value=h)
        cell.font = Font(name=FONT, size=11, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=head)
        cell.alignment = Alignment(horizontal="left", vertical="center")
        cell.border = BORDER
    ws.row_dimensions[1].height = 20


def main() -> None:
    companies = json.load(open(DATA / "companies.json"))
    profiles = _read("scope_profiles.json", {})
    board = _read("board.json", {})
    orgs = orgs_by_id(board)
    history, start = postings_history(DATA / "history", merged_ids(companies))
    refresh, every = refusals()
    # a read's reason names its host: the refresh's own ledger first, then any other
    # crawler's (a host the link check was refused by is skipped by the nightly too)
    ledger = {**every, **refresh}
    reads = {"names": _ats_names(), "ledger": ledger, "every": every,
             "generated": board.get("generated"), "history": history, "start": start,
             "hidden": hidden_links()}
    schema = json.load(open(DATA / "schema.json"))
    meta = json.load(open(DATA / "meta.json"))
    stamp = dt.date.fromisoformat(meta["last_run"]).strftime("%-m/%-d/%y") \
        if meta.get("last_run") else "never"
    hiring = f"Hiring AEs? ({stamp})"
    headers = HEADERS[:5] + [hiring] + HEADERS[6:]
    all_headers = [hiring if h is None else h for h in ALL_HEADERS]
    try:
        cat = json.load(open(DATA / "conferences.json")).get("conferences") or []
    except (OSError, ValueError):
        cat = []
    trace = (conference_trace.floors_on_file(DATA), conference_trace.out_of_scope(cat))

    OUT.mkdir(exist_ok=True)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    # THE RUNNING LIST: every company, A to Z, opened first
    ws = wb.create_sheet(ALL_TAB)
    ws.sheet_properties.tabColor = ALL_HEAD
    _header(ws, all_headers, ALL_HEAD)
    r = 2
    for comp in sorted(companies, key=sort_key):
        status = comp["hiring"]["status"]
        for c, v in enumerate(all_values(comp, profiles, orgs, trace, reads), start=1):
            h = ALL_HEADERS[c - 1]
            cell = ws.cell(row=r, column=c, value=v)
            as_text(cell)
            cell.border = BORDER
            if h in ALL_CENTER:
                cell.alignment = Alignment(horizontal="center")
            if h in ALL_DATES:
                cell.number_format = "yyyy-mm-dd"
            if h is None:
                cell.font = Font(name=FONT, size=11, color=STATUS_COLOR.get(status, "7F8C8D"),
                                 bold=(status == "Yes"))
            else:
                cell.font = Font(name=FONT, size=11)
            if r % 2 == 0:
                cell.fill = PatternFill("solid", fgColor=ALL_BAND)
        r += 1
    for i, w in enumerate(ALL_WIDTHS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.auto_filter.ref = f"A1:{get_column_letter(len(all_headers))}{r - 1}"
    ws.freeze_panes = "B2"
    ws.cell(row=1, column=1).comment = Comment(
        "Every company on file, rebuilt each night from the govtech-dock repo. Who buys is the "
        "company's profile (No profile yet where it has none). Can we read it? is last night's "
        "read of its job board, also on a night the site gate kept that board off the site. "
        "The postings columns are the board's nightly record"
        + (f", which starts {start}" if start else " (none on file)") + ", a record merged "
        "into another counted under the one kept; \"Pulled jobs, none listed\" where the board read "
        "roles off its board and listed none. A blank count is one nobody could take; a "
        "company filed under another's board has its roles counted there. Roles waiting are "
        "read once something places them in SLED; roles not listed are not. Filter any "
        "column; edit data/companies.json, never this file.", "govtech-dock")

    for k, sec in enumerate(schema["sectors"], start=1):
        col = get_column_letter(k)        # this tab's column on LISTS
        head, band = sec["xlsx"]["head"], sec["xlsx"]["band"]
        ws = wb.create_sheet(sec["name"])
        ws.sheet_properties.tabColor = head

        _header(ws, headers, head)

        rows = [c for c in companies if c["sector"] == sec["name"]]
        rows.sort(key=lambda c: sec["categories"].index(c["category"]))  # stable: keeps file order within category
        r = 2
        for comp in rows:
            org = orgs.get(comp.get("id"))
            values = row_values(comp, trace, ledger) + [
                who_buys(comp, profiles), None if shared_read(comp, org, orgs, {}, reads) else open_roles(org)]
            h = comp["hiring"]
            for c, v in enumerate(values, start=1):
                cell = ws.cell(row=r, column=c, value=v)
                as_text(cell)
                cell.border = BORDER
                if c == 3:
                    cell.number_format = "0"
                    cell.alignment = Alignment(horizontal="center")
                if c == 9:
                    cell.alignment = Alignment(horizontal="center")
                if c == 6:
                    cell.font = Font(name=FONT, size=11,
                                     color=STATUS_COLOR.get(h["status"], "7F8C8D"),
                                     bold=(h["status"] == "Yes"))
                else:
                    cell.font = Font(name=FONT, size=11)
                if r % 2 == 0:
                    cell.fill = PatternFill("solid", fgColor=band)
            r += 1

        for i, w in enumerate([34, 26, 14, 24, 78, 34, 40, 16, 12], start=1):
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{r - 1}"
        ws.freeze_panes = "A2"

        # WARN, DO NOT REFUSE: openpyxl leaves showErrorMessage off, so Excel
        # took any typed category without a word; a warning names the list
        # and still lets a person keep what they typed
        dv = DataValidation(type="list",
                            formula1=f"'{LISTS}'!${col}$2:${col}${len(sec['categories']) + 1}",
                            allow_blank=True, showErrorMessage=True, errorStyle="warning")
        # one short line: Excel's error message holds 225 characters, and a
        # list of every category ran past it
        dv.error = f"Pick a category from the {sec['name']} list."
        dv.errorTitle = "Invalid category"
        ws.add_data_validation(dv)
        dv.add(f"D2:D{LAST_ROW}")
        ws.cell(row=1, column=1).comment = Comment(
            "Exported from the govtech-dock repo - edit data/companies.json and re-run "
            "scripts/export_xlsx.py rather than editing this file.", "govtech-dock")

    lists = wb.create_sheet(LISTS)
    lists.sheet_state = "hidden"
    for k, sec in enumerate(schema["sectors"], start=1):
        for r, v in enumerate([sec["name"]] + sec["categories"], start=1):
            lists.cell(row=r, column=k, value=v)

    # SAVED BESIDE, THEN SWAPPED IN (fifth review, 2026-12-31): a save that dies part way
    # (a full disk) leaves the tracked file whole, and the nightly's commit step never runs
    # after a failed export; a list that came out the same keeps the old file untouched
    path = OUT / "GovTech_Company_Tracker.xlsx"
    tmp = path.with_name(path.name + ".tmp")
    try:
        wb.save(tmp)
        if path.exists() and same_book(tmp, path):
            tmp.unlink()
        else:
            os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    said = {}
    for comp in companies:
        k = who_buys(comp, profiles)
        said[k] = said.get(k, 0) + 1
    print(f"wrote {path.relative_to(ROOT)} ({len(companies)} companies: {ALL_TAB!r} and "
          f"{len(schema['sectors'])} sector tabs; who buys: "
          + ", ".join(f"{k} {n}" for k, n in sorted(said.items(), key=lambda kv: -kv[1])) + ")")


if __name__ == "__main__":
    main()
