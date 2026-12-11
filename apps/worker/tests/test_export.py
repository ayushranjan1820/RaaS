"""Surgical XLSX and CSV export: only target cells change; everything else is byte-identical."""

from __future__ import annotations

import io
import re
import zipfile

import openpyxl
import pytest
from sample_questionnaires import CSV, caiq_xlsx, with_member

from raas_core.questionnaires.export import CellWrite
from raas_worker.export.csvfile import patch_csv
from raas_worker.export.ooxml import ExportError, patch_sheet_xml, patch_xlsx

SHEET = "CAIQv4.0.3"
# Excel-style sheet XML: mc:Ignorable prefixes, spans, styles, shared strings, a formula,
# an extension list after sheetData.
EXCEL_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" mc:Ignorable="x14ac" '
    'xmlns:x14ac="http://schemas.microsoft.com/office/spreadsheetml/2009/9/ac">'
    '<dimension ref="A1:D3"/><sheetData>'
    '<row r="1" spans="1:4" x14ac:dyDescent="0.25"><c r="A1" s="1" t="s"><v>0</v></c>'
    '<c r="B1" s="1" t="s"><v>1</v></c></row>'
    '<row r="2" spans="1:4"><c r="A2" t="s"><v>2</v></c><c r="C2" s="7"/>'
    '<c r="D2"><f>SUM(1,2)</f><v>3</v></c></row>'
    '<row r="5" spans="1:4"><c r="B5" s="2"><v>9</v></c></row>'
    '</sheetData><extLst><ext uri="{X}"><x14:thing xmlns:x14="urn:x"/></ext></extLst>'
    "</worksheet>"
)


def test_patch_replaces_and_inserts_cells_keeping_styles() -> None:
    writes = [
        CellWrite(SHEET, "C2", "Yes", "Q1"),  # existing empty styled cell
        CellWrite(SHEET, "B2", "inserted between", "Q1"),  # new cell, sorted before C2
        CellWrite(SHEET, "D2", "never", "Q2"),  # formula: refused
        CellWrite(SHEET, "C3", "new row", "Q3"),  # row 3 does not exist: inserted before 5
        CellWrite(SHEET, "A9", "after the end", "Q4"),
    ]
    xml, written, skipped = patch_sheet_xml(EXCEL_XML, writes)
    assert written == 4
    assert [(s.cell, s.reason) for s in skipped] == [("D2", "formula cell")]
    assert '<c r="C2" s="7" t="inlineStr"><is><t xml:space="preserve">Yes</t></is></c>' in xml
    row2 = re.search(r'<row r="2"[^>]*>(.*?)</row>', xml)
    assert row2 is not None
    assert re.findall(r'<c r="([A-Z]+2)"', row2.group(1)) == ["A2", "B2", "C2", "D2"]
    assert "<f>SUM(1,2)</f>" in xml
    rows = re.findall(r'<row r="(\d+)"', xml)
    assert rows == ["1", "2", "3", "5", "9"]
    # Untouched rows, the prolog, namespaces and the extension list are byte-identical.
    assert '<row r="1" spans="1:4" x14ac:dyDescent="0.25">' in xml
    assert xml.startswith(EXCEL_XML[: EXCEL_XML.index("<sheetData>")])
    assert xml.endswith(EXCEL_XML[EXCEL_XML.index("</sheetData>") :])


def test_patch_handles_prefixed_and_empty_sheet_data() -> None:
    prefixed = (
        '<x:worksheet xmlns:x="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<x:sheetData><x:row r="2"><x:c r="A2" t="s"><x:v>0</x:v></x:c></x:row></x:sheetData>'
        "</x:worksheet>"
    )
    xml, written, _ = patch_sheet_xml(prefixed, [CellWrite(SHEET, "B2", "<b>&", "Q")])
    assert written == 1
    assert '<x:c r="B2" t="inlineStr"><x:is><x:t xml:space="preserve">&lt;b&gt;&amp;</x:t>' in xml

    empty = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData/></worksheet>"
    )
    xml, written, _ = patch_sheet_xml(empty, [CellWrite(SHEET, "C4", "x\x00y", "Q")])
    assert written == 1
    assert '<sheetData><row r="4"><c r="C4" t="inlineStr">' in xml
    assert "xy</t>" in xml  # invalid XML characters are dropped


def test_rows_without_numbers_are_refused() -> None:
    bad = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData><row><c><v>1</v></c></row></sheetData></worksheet>"
    )
    with pytest.raises(ExportError, match="rows without numbers"):
        patch_sheet_xml(bad, [CellWrite(SHEET, "A1", "x")])


def test_xlsx_golden_diff_touches_only_target_cells() -> None:
    original = caiq_xlsx(list_source="name")
    writes = [
        CellWrite(SHEET, "C4", "Yes", "A&A-01.1"),
        CellWrite(SHEET, "E4", "Policies are reviewed annually.", "A&A-01.1"),
        CellWrite(SHEET, "C7", "No", "IAM-14.1"),
        CellWrite("Missing", "C1", "x", "ZZZ"),
    ]
    patched = patch_xlsx(original, writes)
    assert patched.written == 3
    assert [s.reason for s in patched.skipped] == ["no sheet named 'Missing'"]

    before, after = zipfile.ZipFile(io.BytesIO(original)), zipfile.ZipFile(io.BytesIO(patched.data))
    assert before.namelist() == after.namelist()
    changed = [n for n in before.namelist() if before.read(n) != after.read(n)]
    assert changed == patched.changed_parts
    assert len(changed) == 1

    wb_before = openpyxl.load_workbook(io.BytesIO(original))
    wb_after = openpyxl.load_workbook(io.BytesIO(patched.data))
    targets = {"C4", "E4", "C7"}
    for ws_before in wb_before.worksheets:
        ws_after = wb_after[ws_before.title]
        for row in ws_before.iter_rows(min_row=1, max_row=12, max_col=8):
            for cell in row:
                if ws_before.title == SHEET and cell.coordinate in targets:
                    continue
                assert ws_after[cell.coordinate].value == cell.value, cell.coordinate
    ws = wb_after[SHEET]
    assert (ws["C4"].value, ws["E4"].value, ws["C7"].value) == (
        "Yes",
        "Policies are reviewed annually.",
        "No",
    )
    # The dropdown and the defined name it uses survive.
    assert str(ws.data_validations.dataValidation[0].sqref) == "C4:C7"
    assert "Answers" in wb_after.defined_names


def test_unknown_parts_survive_untouched() -> None:
    original = with_member(caiq_xlsx(), "customXml/item1.xml", b"<x>keep me</x>")
    patched = patch_xlsx(original, [CellWrite(SHEET, "C4", "Yes")])
    assert (
        zipfile.ZipFile(io.BytesIO(patched.data)).read("customXml/item1.xml") == b"<x>keep me</x>"
    )


def test_corrupt_original_is_an_export_error() -> None:
    with pytest.raises(ExportError):
        patch_xlsx(b"not a zip", [])


def test_csv_patch_keeps_dialect_bom_and_line_endings() -> None:
    patched = patch_csv(
        CSV,
        [
            CellWrite("S", "C2", "Yes"),
            CellWrite("S", "D2", "Type II; 2026"),
            CellWrite("S", "C9", "x"),
        ],
    )
    assert patched.written == 3
    assert patched.data.startswith(b"\xef\xbb\xbf")
    text = patched.data.decode("utf-8-sig")
    lines = text.split("\r\n")
    assert lines[0] == "ID;Question;Answer;Notes"
    assert lines[1] == 'Q1;Do you have a SOC 2 Type II report?;Yes;"Type II; 2026"'
    assert lines[2] == "Q2;Do you run annual penetration tests?;;"
    assert lines[8] == ";;x"
