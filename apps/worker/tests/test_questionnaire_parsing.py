"""Questionnaire parsing: XLSX (dropdowns, sheets, hardening) and CSV into the grid."""

from __future__ import annotations

import io
import zipfile

import openpyxl
import pytest
from sample_questionnaires import CAIQ_QUESTIONS, CSV, caiq_xlsx, generic_xlsx, with_member

from raas_core.questionnaires.structure import detect, extract
from raas_worker.questionnaires import parsing
from raas_worker.questionnaires.parsing import ParseError, parse_csv, parse_xlsx


@pytest.mark.parametrize("source", ["inline", "range", "name"])
def test_caiq_workbook_parses_and_detects(source: str) -> None:
    grid = parse_xlsx(caiq_xlsx(list_source=source))
    assert grid.format == "xlsx"
    sheet = grid.sheet("CAIQv4.0.3")
    assert sheet.cell(3, "A") == "Question ID"
    assert sheet.allowed_values("C", 5) == ["Yes", "No", "NA"]
    if source != "inline":
        assert grid.sheet("Lists").hidden

    proposal = detect(grid)
    assert proposal is not None
    assert proposal.template == "caiq_v4"
    questions = extract(grid, proposal)
    assert [(q.ref, q.text) for q in questions] == CAIQ_QUESTIONS
    assert questions[0].answer_format.type == "yes_no"
    assert questions[-1].locator.answer_cell == "C7"
    assert questions[-1].locator.narrative_cell == "E7"


def test_generic_workbook_sections_and_numbers() -> None:
    grid = parse_xlsx(generic_xlsx())
    sheet = grid.sheet("Security")
    assert sheet.cell(3, "A") == "1"  # integer floats are written without ".0"
    proposal = detect(grid)
    assert proposal is not None
    questions = extract(grid, proposal)
    assert [(q.ref, q.section) for q in questions] == [
        ("1", "Access control"),
        ("2", "Access control"),
        ("3", "Encryption"),
    ]
    assert questions[0].locator.answer_cell == "C3"
    assert questions[0].locator.narrative_cell == "D3"


def test_formulas_are_not_evaluated() -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws["A1"] = "Question"
    ws["A2"] = '=HYPERLINK("http://attacker.example","Click")'
    out = io.BytesIO()
    wb.save(out)
    grid = parse_xlsx(out.getvalue())
    # No cached value was saved, so the cell is empty: the formula text never becomes data.
    assert grid.sheets[0].cell(2, "A") is None


def test_macro_part_is_refused() -> None:
    data = with_member(generic_xlsx(), "xl/vbaProject.bin", b"\x00" * 64)
    with pytest.raises(ParseError, match="Macro"):
        parse_xlsx(data)


def test_zip_bomb_ratio_is_refused() -> None:
    data = with_member(generic_xlsx(), "xl/media/padding.bin", b"\x00" * 5_000_000)
    with pytest.raises(ParseError, match="zip bomb"):
        parse_xlsx(data)


def test_too_many_members_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parsing, "MAX_MEMBERS", 5)
    with pytest.raises(ParseError, match="too many parts"):
        parse_xlsx(generic_xlsx())


@pytest.mark.parametrize("data", [b"PK\x03\x04garbage", b"not a zip"])
def test_corrupt_files_are_refused(data: bytes) -> None:
    with pytest.raises(ParseError, match="not a valid"):
        parse_xlsx(data)


def test_zip_without_workbook_is_refused() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("hello.txt", "hi")
    with pytest.raises(ParseError, match="not a valid"):
        parse_xlsx(out.getvalue())


def test_xxe_payload_does_not_expand() -> None:
    # A shared-strings part with an external entity: defusedxml makes openpyxl refuse it.
    evil = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>'
        b'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="1" '
        b'uniqueCount="1"><si><t>&e;</t></si></sst>'
    )
    src = zipfile.ZipFile(io.BytesIO(generic_xlsx()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            dst.writestr(info, evil if info.filename == "xl/sharedStrings.xml" else src.read(info))
    try:
        grid = parse_xlsx(out.getvalue())
    except ParseError:
        return
    text = repr(grid.model_dump())
    assert "root:" not in text


def test_csv_semicolon_bom_and_detection() -> None:
    grid = parse_csv(CSV, "Vendor review")
    sheet = grid.sheets[0]
    assert sheet.name == "Vendor review"
    assert sheet.cell(1, "A") == "ID"
    proposal = detect(grid)
    assert proposal is not None
    questions = extract(grid, proposal)
    assert [q.ref for q in questions] == ["Q1", "Q2", "Q3"]
    assert questions[0].locator.narrative_cell == "D2"


def test_csv_must_be_utf8_and_non_empty() -> None:
    with pytest.raises(ParseError, match="UTF-8"):
        parse_csv(b"\xff\xfe\x00Q")
    with pytest.raises(ParseError, match="empty"):
        parse_csv(b"\r\n\r\n")


def test_csv_caps_columns_and_cell_length() -> None:
    wide = ",".join(f"c{i}" for i in range(60)).encode() + b"\n"
    long_cell = b'"' + b"x" * 10_000 + b'"\n'
    grid = parse_csv(wide + long_cell)
    sheet = grid.sheets[0]
    assert sheet.truncated
    assert sheet.max_col == parsing.MAX_COLS
    assert len(sheet.cell(2, "A") or "") == parsing.MAX_CELL_CHARS
