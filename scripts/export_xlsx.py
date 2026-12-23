#!/usr/bin/env python3
"""Export the dock to the classic 6-tab styled workbook (GovTech_Company_Tracker.xlsx).

Reads data/companies.json + data/schema.json; writes exports/GovTech_Company_Tracker.xlsx.
Layout matches the original Cowork spreadsheet: one filterable table per sector tab,
Arial, banded rows, category dropdown, bold-green hiring column.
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
           "Also filed under"]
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


def main() -> None:
    companies = json.load(open(DATA / "companies.json"))
    schema = json.load(open(DATA / "schema.json"))
    meta = json.load(open(DATA / "meta.json"))
    stamp = dt.date.fromisoformat(meta["last_run"]).strftime("%-m/%-d/%y") \
        if meta.get("last_run") else "never"
    headers = HEADERS[:5] + [f"Hiring AEs? ({stamp})"] + HEADERS[6:]
    try:
        cat = json.load(open(DATA / "conferences.json")).get("conferences") or []
    except (OSError, ValueError):
        cat = []
    trace = (conference_trace.floors_on_file(DATA), conference_trace.out_of_scope(cat))

    OUT.mkdir(exist_ok=True)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    for k, sec in enumerate(schema["sectors"], start=1):
        col = get_column_letter(k)        # this tab's column on LISTS
        head, band = sec["xlsx"]["head"], sec["xlsx"]["band"]
        ws = wb.create_sheet(sec["name"])
        ws.sheet_properties.tabColor = head

        for c, h in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=c, value=h)
            cell.font = Font(name=FONT, size=11, bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor=head)
            cell.alignment = Alignment(horizontal="left", vertical="center")
            cell.border = BORDER
        ws.row_dimensions[1].height = 20

        rows = [c for c in companies if c["sector"] == sec["name"]]
        rows.sort(key=lambda c: sec["categories"].index(c["category"]))  # stable: keeps file order within category
        r = 2
        for comp in rows:
            values = row_values(comp, trace)
            h = comp["hiring"]
            for c, v in enumerate(values, start=1):
                cell = ws.cell(row=r, column=c, value=v)
                cell.border = BORDER
                if c == 3:
                    cell.number_format = "0"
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

        for i, w in enumerate([34, 26, 14, 24, 78, 34, 40], start=1):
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
    print(f"wrote {path.relative_to(ROOT)} ({len(companies)} companies, "
          f"{len(schema['sectors'])} tabs)")


if __name__ == "__main__":
    main()
