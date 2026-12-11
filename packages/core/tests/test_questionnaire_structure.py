"""Grid helpers, structure detection and question extraction on hand-built grids."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from raas_core.questionnaires.grid import Grid, Sheet, Validation, col_index, col_letter
from raas_core.questionnaires.structure import (
    QuestionnaireStructure,
    SheetMapping,
    StructureError,
    classify_header,
    detect,
    extract,
    sheet_summaries,
)

CAIQ_ROWS: list[list[str | None]] = [
    ["Consensus Assessments Initiative Questionnaire v4"],
    [],
    [
        "Question ID",
        "Question",
        "CSP CAIQ Answer",
        "SSRM Control Ownership",
        "CSP Implementation Description (Optional/Recommended)",
    ],
    [
        "A&A-01.1",
        "Are audit and assurance policies established, documented and maintained?",
        None,
        None,
        None,
    ],
    ["A&A-02.1", "Are independent audit and assurance assessments conducted annually?"],
    ["AIS-01.1", "Are application security policies established and documented?"],
]


def _caiq() -> Grid:
    sheet = Sheet(
        name="CAIQv4.0.3",
        rows=CAIQ_ROWS,
        validations=[Validation(ranges=["C4:C6"], values=["Yes", "No", "NA"])],
    )
    return Grid(format="xlsx", sheets=[Sheet(name="Intro", rows=[["Read me"]]), sheet])


def test_column_helpers_round_trip() -> None:
    assert [col_index(c) for c in ("A", "Z", "AA", "AZ")] == [1, 26, 27, 52]
    assert [col_letter(i) for i in (1, 26, 27, 52)] == ["A", "Z", "AA", "AZ"]
    with pytest.raises(ValueError, match="start at 1"):
        col_letter(0)


def test_validation_covers_ranges_and_single_cells() -> None:
    v = Validation(ranges=["C4:D6", "F2"], values=["Yes"])
    assert v.covers("C", 4)
    assert v.covers("D", 6)
    assert v.covers("F", 2)
    assert not v.covers("E", 5)
    assert not v.covers("C", 7)


def test_grid_round_trips_through_gzip() -> None:
    grid = _caiq()
    assert Grid.loads(grid.dumps()) == grid


@pytest.mark.parametrize(
    ("header", "role"),
    [
        ("Question ID", "id"),
        ("Question", "question"),
        ("CSP CAIQ Answer", "answer"),
        ("CSP Implementation Description", "narrative"),
        ("Domain", "section"),
        ("Unrelated", None),
    ],
)
def test_classify_header(header: str, role: str | None) -> None:
    assert classify_header(header) == role


def test_detect_caiq_template() -> None:
    proposal = detect(_caiq())
    assert proposal is not None
    assert proposal.template == "caiq_v4"
    assert proposal.confidence == 0.95
    [mapping] = proposal.sheets
    assert mapping.sheet == "CAIQv4.0.3"
    assert (mapping.header_row, mapping.first_row, mapping.last_row) == (3, 4, 6)
    assert (mapping.id_col, mapping.question_col, mapping.answer_col) == ("A", "B", "C")
    assert mapping.narrative_col == "E"


def test_extract_uses_ids_and_dropdown_formats() -> None:
    grid = _caiq()
    proposal = detect(grid)
    assert proposal is not None
    questions = extract(grid, proposal)
    assert [q.ref for q in questions] == ["A&A-01.1", "A&A-02.1", "AIS-01.1"]
    first = questions[0]
    assert first.locator.answer_cell == "C4"
    assert first.locator.narrative_cell == "E4"
    assert first.answer_format.type == "yes_no"
    assert first.answer_format.allowed_values == ("Yes", "No", "NA")


def test_generic_sheet_with_section_headings_and_no_answer_column() -> None:
    rows: list[list[str | None]] = [
        ["Vendor security review"],
        ["#", "Requirement"],
        [None, "Access control"],
        ["1", "Do you enforce MFA for all workforce accounts?"],
        ["2", "Do you review access quarterly?"],
        [None, "Encryption"],
        ["3", "Is customer data encrypted at rest?"],
    ]
    grid = Grid(format="csv", sheets=[Sheet(name="Sheet1", rows=rows)])
    proposal = detect(grid)
    assert proposal is not None
    assert proposal.template == "generic"
    [mapping] = proposal.sheets
    assert mapping.question_col == "B"
    assert mapping.answer_col == "C"  # proposed empty column
    assert any("proposing empty column C" in n for n in proposal.notes)

    questions = extract(grid, proposal)
    assert [(q.ref, q.section) for q in questions] == [
        ("1", "Access control"),
        ("2", "Access control"),
        ("3", "Encryption"),
    ]
    assert all(q.answer_format.type == "free_text" for q in questions)


def test_yes_no_header_without_dropdown_assumes_yes_no() -> None:
    rows: list[list[str | None]] = [
        ["Question", "Yes/No", "Comments"],
        ["Do you have a SOC 2 Type II report?", None, None],
        ["Do you run annual penetration tests?", None, None],
    ]
    grid = Grid(format="csv", sheets=[Sheet(name="S", rows=rows)])
    proposal = detect(grid)
    assert proposal is not None
    [mapping] = proposal.sheets
    assert mapping.allowed_values == ["Yes", "No", "N/A"]
    questions = extract(grid, proposal)
    assert questions[0].answer_format.type == "yes_no"
    assert questions[0].locator.narrative_cell == "C2"


def test_headerless_sheet_falls_back_to_question_like_column() -> None:
    rows: list[list[str | None]] = [
        [None, "Do you encrypt backups?"],
        [None, "Do you log administrator access?"],
        [None, "Is there an incident response plan?"],
    ]
    proposal = detect(Grid(format="csv", sheets=[Sheet(name="S", rows=rows)]))
    assert proposal is not None
    assert proposal.confidence == 0.3
    assert proposal.sheets[0].question_col == "B"
    assert proposal.sheets[0].answer_col == "C"


def test_nothing_question_like_returns_none() -> None:
    grid = Grid(format="csv", sheets=[Sheet(name="S", rows=[["a", "b"], ["1", "2"]])])
    assert detect(grid) is None


def test_hidden_sheets_are_not_proposed() -> None:
    grid = _caiq()
    grid.sheets[1].hidden = True
    assert detect(grid) is None


def test_duplicate_refs_are_disambiguated() -> None:
    rows: list[list[str | None]] = [
        ["ID", "Question", "Answer"],
        ["Q1", "Do you encrypt data?", None],
        ["Q1", "Do you rotate keys?", None],
    ]
    grid = Grid(format="csv", sheets=[Sheet(name="S", rows=rows)])
    structure = QuestionnaireStructure(
        sheets=[SheetMapping(sheet="S", first_row=2, question_col="B", id_col="A", answer_col="C")]
    )
    assert [q.ref for q in extract(grid, structure)] == ["Q1", "Q1 (2)"]


def test_refs_default_to_cell_addresses() -> None:
    rows: list[list[str | None]] = [["Question"], ["Do you encrypt data?"]]
    grid = Grid(format="csv", sheets=[Sheet(name="S", rows=rows)])
    structure = QuestionnaireStructure(
        sheets=[SheetMapping(sheet="S", first_row=2, question_col="A", answer_col="B")]
    )
    [q] = extract(grid, structure)
    assert q.ref == "S!A2"


def test_mapping_validation() -> None:
    with pytest.raises(ValidationError, match="answer column"):
        SheetMapping(sheet="S", first_row=2, question_col="A")
    with pytest.raises(ValidationError, match="different columns"):
        SheetMapping(sheet="S", first_row=2, question_col="A", answer_col="A")
    with pytest.raises(ValidationError, match="before first_row"):
        SheetMapping(sheet="S", first_row=5, last_row=2, question_col="A", answer_col="B")
    with pytest.raises(ValidationError):
        SheetMapping(sheet="S", first_row=2, question_col="a1", answer_col="B")
    with pytest.raises(ValidationError):
        QuestionnaireStructure.model_validate(
            {
                "sheets": [
                    {
                        "sheet": "S",
                        "first_row": 1,
                        "question_col": "A",
                        "answer_col": "B",
                        "evil": 1,
                    }
                ]
            }
        )


def test_extract_errors() -> None:
    grid = _caiq()
    with pytest.raises(StructureError, match="no sheet named"):
        extract(
            grid,
            QuestionnaireStructure(
                sheets=[SheetMapping(sheet="Nope", first_row=1, question_col="A", answer_col="B")]
            ),
        )
    with pytest.raises(StructureError, match="No questions"):
        extract(
            grid,
            QuestionnaireStructure(
                sheets=[
                    SheetMapping(sheet="CAIQv4.0.3", first_row=4, question_col="D", answer_col="F")
                ]
            ),
        )


def test_sheet_summaries_preview() -> None:
    [intro, caiq] = sheet_summaries(_caiq(), preview_rows=4)
    assert intro["rows"] == 1
    assert caiq["cols"] == 5
    assert len(caiq["preview"]) == 4
    assert caiq["preview"][2][0] == "Question ID"
