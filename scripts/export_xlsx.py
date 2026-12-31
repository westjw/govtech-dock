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
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
import unicodedata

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
               "Roles not listed yet", "Ever had postings on the board", "First night with postings",
               "Last night with postings", "Most postings in one night", "Job board link",
               "Website", None, "Location", "Description"]          # None: the hiring column
ALL_HIRING = ALL_HEADERS.index(None)
ALL_WIDTHS = [34, 22, 30, 40, 16, 30, 14, 24, 18, 70, 12, 12, 14, 14, 14, 12, 44, 34, 34, 26, 78]
ALL_CENTER = {"Sells to government?", "Can we read it?", "Open roles on the board", "Roles not listed yet",
              "Ever had postings on the board", "First night with postings",
              "Last night with postings", "Most postings in one night"}
ALL_DATES = {"First night with postings", "Last night with postings"}

# whether the nightly can read a company's board, in a few filterable words
READ_YES, READ_PART, READ_NO = "Yes", "Partly", "No"
READ_NONE, READ_OFF, READ_NEW = "No board on file", "Off the board", "Not on the board yet"
SERVICE_NONE, SERVICE_OWN = "None on file", "Own careers page"
EVER_YES, EVER_NO, EVER_UNKNOWN = "Yes", "No", "Unknown"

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


def row_values(comp: dict, trace: tuple | None = None) -> list:
    """One spreadsheet row. Optional fields render blank rather than crashing
    the run: this exporter once killed a 41-minute refresh over a missing
    year_founded, taking the day's uncommitted data with it. Only the fields
    selftest's validate() actually guarantees may be indexed directly.

    `trace` is (floors, out_of_scope) from conference_trace: the description's
    "exhibited at" list is cut to the tags that show, as the board ships it.
    A tag no floor on file lists is held (owner, 2026-12-23) and the workbook
    refresh.yml commits to the public repo must not name it either."""
    h = comp["hiring"]
    hire_text = h["status"] + (f" - {h['note']}" if h.get("note") else "")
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


def not_listed(org: dict | None):
    """The roles a read board holds back until something places them in SLED (its
    `unread_waiting`: build_board.mark_waiting), or None. Beside an open count of 0 it is
    the difference between "nothing open" and "10 waiting": the site never prints the
    first over the second (index.html's company card, waitingCorner)."""
    import build_site
    if not isinstance(org, dict) or build_site.board_state(org) != "read":
        return None
    n = org.get("unread_waiting")
    return n if isinstance(n, int) and n > 0 else None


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
    "Workday (Fortive's board)", "Own careers page", "None on file; posts on LinkedIn"."""
    t = org.get("ats") if isinstance(org, dict) else (comp.get("ats") or {}).get("type")
    t = str(t or "unknown")
    if t == "unknown":
        name = SERVICE_NONE
        pa = org.get("posts_at") if isinstance(org, dict) else None
        if isinstance(pa, dict) and pa.get("label"):
            name += f"; posts on {pa['label']}"
        return name
    name = SERVICE_OWN if t == "html" else names.get(t, t)
    owner = str((org.get("board_owner") if isinstance(org, dict) else None) or "").strip()
    return name + (f", under {owner}" if owner and not same_firm(comp.get("name"), owner) else "")


def same_firm(name, owner) -> bool:
    """Whether a board's owner is only the company's own name over again. The board
    names its owner as the board itself does, so "Gainwell Technologies LLC" owns
    Gainwell's, "Eightfold" Eightfold AI's and "Veralto" that of "Hach (Veralto)",
    beside real parents (Brightly's board is Siemens', Accruent's Fortive's). The same
    firm when one name starts with the other ("VR Systems, Inc", "4M") or either's first
    word of three letters or more is inside the other, as letters and digits. An acronym
    stays shown ("Edulog" under "Education Logistics"): a wrong "under" there is the
    same firm's long name, never a stranger's."""
    def words(x):
        return re.findall(r"[a-z0-9]+", str(x or "").casefold())
    a, b = words(name), words(owner)
    if not a or not b:
        return True
    ja, jb = "".join(a), "".join(b)
    return (ja.startswith(jb) or jb.startswith(ja)
            or (len(b[0]) >= 3 and b[0] in ja) or (len(a[0]) >= 3 and a[0] in jb))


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
        hits = [h for h in ledger if h == frag] or [h for h in ledger if h.startswith(frag)]
        if len(hits) == 1:
            full += " " + str((ledger[hits[0]] or {}).get("why") or "")
            break
    t = full.lower()
    if "robots.txt" in t and ("network error" in t or "did not" in t or " did n" in t):
        return "its robots.txt did not answer, and the reader reads nothing a robots.txt has not cleared"
    if "challenge" in t:
        return "it turns our reader away with a bot challenge"
    if "robots.txt" in t and ("asks crawlers not" in t or "disallow" in t):
        return "its robots.txt asks crawlers not to read it"
    if "robots.txt answered 4" in t or ("robots.txt" in t and "403" in t):
        return "its robots.txt turns our reader away, and the reader reads nothing a robots.txt has not cleared"
    if "429" in t:
        return "it asked our reader to slow down (HTTP 429)"
    if "404" in t:
        return "the board address on file answers 'not found' (HTTP 404)"
    if "403" in t or "refused" in t:
        return "it turns our reader away (HTTP 403)"
    if "list states" in t:
        return "its list names more postings than it let us read"
    if "non-json" in t or "no jobs parsed" in t or "no enumerable" in t:
        return "it answered, but no postings could be read off it"
    return "the read failed"


def can_read(comp: dict, org: dict | None, generated, ledger: dict) -> tuple:
    """(can the nightly read this company's board, what it found), in the words the
    company page uses: build_site.board_state, no_board_note, unread_since, last_looked."""
    import build_site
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
        giants = sorted(k for k, n in (org.get("on_giants_board") or {}).items() if n)
        under = f"; its postings are read on {', '.join(giants)}'s board" if giants else ""
        if isinstance(pr, dict) and pr.get("kind"):
            return READ_YES, ("its careers page is read by the page reader"
                              + (f", last on {pr['on']}" if pr.get("on") else "") + under)
        return READ_YES, "read every night" + under
    if org.get("unreadable"):
        return READ_NO, read_trouble(org["unreadable"], ledger) + since
    last = build_site.last_looked(org)
    note = "a custom careers page the nightly reader cannot list"
    if fail:
        note += f" ({read_trouble(fail, ledger)} last night)"
    return READ_NO, note + (f"; last looked at on {last}" if last else "") + since


def postings_history(folder: pathlib.Path) -> tuple:
    """({company id: (first night, last night, most postings in one night)}, the first
    night on record or None), off the board's nightly snapshots (data/history, one
    `ids` list a night, each id "<company id>::<title>::<hash>"). None where there is no
    record at all: then nobody can say a company never had a posting."""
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
        start = day if start is None or day < start else start
        night: dict = {}
        for i in ids:
            if isinstance(i, str) and "::" in i:
                co = i.split("::", 1)[0]
                night[co] = night.get(co, 0) + 1
        for co, n in night.items():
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


def all_values(comp: dict, profiles: dict, orgs: dict, trace: tuple | None = None,
               reads: dict | None = None) -> list:
    """One row of ALL_TAB, in ALL_HEADERS order (the hiring text where the header is
    None): the sector tab's own fields (row_values) with the company's sector, who buys,
    its job board and the board's record of it beside them. `reads` carries what the
    board columns need ({"names", "ledger", "generated", "history", "start"}); without
    it they say nobody knows rather than guess."""
    reads = reads or {}
    name, location, _year, category, desc, hire_text, also = row_values(comp, trace)[:7]
    org = orgs.get(comp.get("id"))
    sells = comp.get("sells_to_gov")
    state, found = can_read(comp, org, reads.get("generated"), reads.get("ledger") or {})
    link = (org or {}).get("board_url") if isinstance(org, dict) else None
    ever = ever_values(comp, reads.get("history") or {}, reads.get("start"))
    site = comp.get("website") or ""
    if site in (reads.get("hidden") or ()) or state == READ_OFF:
        site = ""
    row = {"Company": name, "Sector": comp.get("sector", ""), "Category": category,
           "Also filed under": also, "Who buys": who_buys(comp, profiles),
           "Government line": gov_line(comp, profiles),
           "Sells to government?": SELLS.get(sells, str(sells or "")),
           "Job board service": board_service(comp, org, reads.get("names") or {}),
           "Can we read it?": state, "What the reader found": found,
           "Open roles on the board": open_roles(org), "Roles not listed yet": not_listed(org),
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
    history, start = postings_history(DATA / "history")
    ledger = _read("refusals/refresh.json", {}).get("hosts")
    reads = {"names": _ats_names(), "ledger": ledger if isinstance(ledger, dict) else {},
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
        + (f", which starts {start}" if start else " (none on file)") + ". A blank count "
        "is one nobody could take. Filter any column; edit data/companies.json, never this "
        "file.", "govtech-dock")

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
            values = row_values(comp, trace) + [who_buys(comp, profiles), open_roles(orgs.get(comp.get("id")))]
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

    path = OUT / "GovTech_Company_Tracker.xlsx"
    wb.save(path)
    said = {}
    for comp in companies:
        k = who_buys(comp, profiles)
        said[k] = said.get(k, 0) + 1
    print(f"wrote {path.relative_to(ROOT)} ({len(companies)} companies: {ALL_TAB!r} and "
          f"{len(schema['sectors'])} sector tabs; who buys: "
          + ", ".join(f"{k} {n}" for k, n in sorted(said.items(), key=lambda kv: -kv[1])) + ")")


if __name__ == "__main__":
    main()
