"""
Parse an uploaded questionnaire (XLSX or CSV) into the normalised grid.

Hardening (the file is untrusted):
- XLSX is a zip: before openpyxl touches it, the archive is checked for size, member count
  and compression ratio (zip bombs), and macro or external-link parts are refused.
- openpyxl parses XML through defusedxml (installed alongside it), so entity expansion and
  external entities are disabled. VBA and external links are never loaded.
- Only cached cell values are read (`data_only=True`): formulas are never evaluated.
- Rows, columns and cell text are capped (`grid.MAX_*`); the grid records truncation.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import date, datetime, time
from typing import Any

import openpyxl
from openpyxl.worksheet.worksheet import Worksheet

from raas_core.questionnaires.grid import (
    MAX_CELL_CHARS,
    MAX_COLS,
    MAX_ROWS,
    Grid,
    Sheet,
    Validation,
)

MAX_UNCOMPRESSED = 250 * 1024 * 1024
MAX_MEMBERS = 2000
MAX_RATIO = 200
MAX_SHEETS = 30
MAX_LIST_VALUES = 50
_QUOTED_LIST = re.compile(r'^"(.*)"$', re.S)
_SHEET_RANGE = re.compile(
    r"^(?:'?(?P<sheet>[^'!]+)'?!)?(?P<range>\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?)$"
)


class ParseError(Exception):
    """The file cannot be read as a questionnaire (corrupt, unsafe or empty)."""


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        text = "TRUE" if value else "FALSE"
    elif isinstance(value, datetime):
        text = value.date().isoformat() if value.time() == time() else value.isoformat()
    elif isinstance(value, date):
        text = value.isoformat()
    elif isinstance(value, float) and value.is_integer():
        text = str(int(value))
    else:
        text = str(value)
    text = text.replace("\r\n", "\n").strip()
    return text[:MAX_CELL_CHARS] or None


def check_archive(data: bytes) -> None:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ParseError("The file is not a valid .xlsx workbook") from exc
    with archive:
        members = archive.infolist()
        if len(members) > MAX_MEMBERS:
            raise ParseError("The workbook has too many parts")
        total = 0
        for info in members:
            name = info.filename.lower()
            if name.endswith("vbaproject.bin"):
                raise ParseError("Macro-enabled workbooks are not accepted; save as .xlsx")
            total += info.file_size
            if info.compress_size and info.file_size / info.compress_size > MAX_RATIO:
                raise ParseError("The workbook is compressed suspiciously (possible zip bomb)")
        if total > MAX_UNCOMPRESSED:
            raise ParseError("The workbook is too large when uncompressed")
        if "xl/workbook.xml" not in {m.filename for m in members}:
            raise ParseError("The file is not a valid .xlsx workbook")


def _list_values(wb: openpyxl.Workbook, ws: Worksheet, formula: str | None) -> list[str]:
    if not formula:
        return []
    formula = formula.strip().lstrip("=")
    quoted = _QUOTED_LIST.match(formula)
    if quoted:
        return [v.strip() for v in quoted.group(1).split(",") if v.strip()][:MAX_LIST_VALUES]
    ref = formula
    if ref in wb.defined_names:
        ref = str(wb.defined_names[ref].attr_text).lstrip("=")
    match = _SHEET_RANGE.match(ref)
    if not match:
        return []
    target = ws
    if match.group("sheet"):
        if match.group("sheet") not in wb.sheetnames:
            return []
        target = wb[match.group("sheet")]
    try:
        cells = target[match.group("range").replace("$", "")]
    except ValueError, KeyError:
        return []
    rows = cells if isinstance(cells, tuple) else ((cells,),)
    values: list[str] = []
    for row in rows:
        for cell in row if isinstance(row, tuple) else (row,):
            text = _text(cell.value)
            if text and text not in values:
                values.append(text)
            if len(values) >= MAX_LIST_VALUES:
                return values
    return values


def parse_xlsx(data: bytes) -> Grid:
    check_archive(data)
    try:
        wb = openpyxl.load_workbook(
            io.BytesIO(data), read_only=False, data_only=True, keep_vba=False, keep_links=False
        )
    except Exception as exc:  # openpyxl raises many types for malformed parts
        raise ParseError("The workbook could not be read") from exc
    sheets: list[Sheet] = []
    for ws in wb.worksheets[:MAX_SHEETS]:
        rows: list[list[str | None]] = []
        truncated = ws.max_row > MAX_ROWS or ws.max_column > MAX_COLS
        for values in ws.iter_rows(
            min_row=1,
            max_row=min(ws.max_row, MAX_ROWS),
            max_col=min(ws.max_column, MAX_COLS),
            values_only=True,
        ):
            row = [_text(v) for v in values]
            while row and row[-1] is None:
                row.pop()
            rows.append(row)
        while rows and not rows[-1]:
            rows.pop()
        validations = []
        for dv in ws.data_validations.dataValidation:
            if dv.type != "list":
                continue
            values_ = _list_values(wb, ws, dv.formula1)
            if values_:
                validations.append(Validation(ranges=str(dv.sqref).split(), values=values_))
        sheets.append(
            Sheet(
                name=ws.title,
                hidden=ws.sheet_state != "visible",
                rows=rows,
                validations=validations,
                truncated=truncated,
            )
        )
    if not any(s.rows for s in sheets):
        raise ParseError("The workbook is empty")
    return Grid(format="xlsx", sheets=sheets)


def parse_csv(data: bytes, name: str = "Sheet1") -> Grid:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParseError("CSV files must be UTF-8") from exc
    try:
        dialect: Any = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows: list[list[str | None]] = []
    truncated = False
    for index, record in enumerate(csv.reader(io.StringIO(text), dialect)):
        if index >= MAX_ROWS:
            truncated = True
            break
        if len(record) > MAX_COLS:
            truncated = True
        row = [_text(v) for v in record[:MAX_COLS]]
        while row and row[-1] is None:
            row.pop()
        rows.append(row)
    while rows and not rows[-1]:
        rows.pop()
    if not rows:
        raise ParseError("The CSV file is empty")
    return Grid(
        format="csv", sheets=[Sheet(name=name[:100] or "Sheet1", rows=rows, truncated=truncated)]
    )
