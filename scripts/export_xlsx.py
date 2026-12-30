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
(data/scope_profiles.json: government first, mixed, business first), and "Not read yet"
where no profile is on file: never guessed from the group. The nightly rebuilds it after
the data commit, also on a night the site gate refuses the deploy (refresh.yml).
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib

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
               "Government line", "Sells to government?", "Open roles on the board",
               "Website", None, "Location", "Description"]          # [9] the hiring column
ALL_WIDTHS = [34, 22, 30, 40, 16, 30, 14, 12, 34, 34, 26, 78]

# the profile's own words, as a person reads them; anything else on file is said as it is
WHO = {"government-first": "Government first", "mixed": "Mixed",
       "business-first": "Business first", "unknown": "Unknown"}
NOT_READ = "Not read yet"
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
    """Who buys from a company, by its profile: "Not read yet" where there is none."""
    p = profiles.get(comp.get("id"))
    b = p.get("buyers") if isinstance(p, dict) else None
    return WHO.get(b, str(b)) if b else NOT_READ


def gov_line(comp: dict, profiles: dict) -> str:
    """What the company calls its government line, by its profile ("" where none)."""
    p = profiles.get(comp.get("id"))
    words = p.get("gov_line") if isinstance(p, dict) else None
    return "; ".join(str(w) for w in words if str(w).strip()) if isinstance(words, list) else ""


def open_roles(board: dict) -> dict:
    """{company id: the open roles the board shows for it}, off its organization record."""
    out = {}
    for o in board.get("organizations") or []:
        if isinstance(o, dict) and isinstance(o.get("open_roles"), int):
            out[o.get("id")] = o["open_roles"]
    return out


def all_values(comp: dict, profiles: dict, roles: dict, trace: tuple | None = None) -> list:
    """One row of ALL_TAB, in ALL_HEADERS order: the sector tab's own fields (row_values)
    with the company's sector, who buys and its board beside them."""
    name, location, _year, category, desc, hire_text, also = row_values(comp, trace)[:7]
    sells = comp.get("sells_to_gov")
    return [name, comp.get("sector", ""), category, also, who_buys(comp, profiles),
            gov_line(comp, profiles), SELLS.get(sells, str(sells or "")),
            roles.get(comp.get("id"), 0), comp.get("website") or "", hire_text, location, desc]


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
    roles = open_roles(_read("board.json", {}))
    schema = json.load(open(DATA / "schema.json"))
    meta = json.load(open(DATA / "meta.json"))
    stamp = dt.date.fromisoformat(meta["last_run"]).strftime("%-m/%-d/%y") \
        if meta.get("last_run") else "never"
    hiring = f"Hiring AEs? ({stamp})"
    headers = HEADERS[:5] + [hiring] + HEADERS[6:]
    all_headers = ALL_HEADERS[:9] + [hiring] + ALL_HEADERS[10:]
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
    for comp in sorted(companies, key=lambda c: (str(c.get("name") or "").casefold(), str(c.get("id")))):
        status = comp["hiring"]["status"]
        for c, v in enumerate(all_values(comp, profiles, roles, trace), start=1):
            cell = ws.cell(row=r, column=c, value=v)
            cell.border = BORDER
            if c == 8:
                cell.alignment = Alignment(horizontal="center")
            if c == 10:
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
        "company's profile (Not read yet where it has none). Filter any column; edit "
        "data/companies.json, never this file.", "govtech-dock")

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
            values = row_values(comp, trace) + [who_buys(comp, profiles), roles.get(comp.get("id"), 0)]
            h = comp["hiring"]
            for c, v in enumerate(values, start=1):
                cell = ws.cell(row=r, column=c, value=v)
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
