"""Chunker: heading paths, token budget, table splitting, SOC 2 control rows, metadata."""

from __future__ import annotations

from datetime import date

from sample_docs import SOC2_MD

from raas_core.textproc import estimate_tokens
from raas_worker.ingest.chunking import (
    MAX_TOKENS,
    chunk_document,
    exception_noted,
    is_control_table,
)
from raas_worker.ingest.parsing import Block, ParsedDocument, parse_markdown
from raas_worker.ingest.soc2 import default_valid_until, extract_report_meta


def _sentence(i: int) -> str:
    return f"Sentence number {i} describes a security control in reasonable detail for tests."


def test_heading_paths_and_new_chunk_per_section() -> None:
    doc = ParsedDocument(
        [
            Block("heading", "Policy", level=1),
            Block("paragraph", "Intro."),
            Block("heading", "Access", level=2),
            Block("paragraph", "MFA.", page=2),
            Block("paragraph", "SSO.", page=3),
            Block("heading", "Logging", level=2),
            Block("paragraph", "Logs kept 1 year."),
        ]
    )
    chunks = chunk_document(doc)
    assert [(c.heading_path, c.text) for c in chunks] == [
        (["Policy"], "Intro."),
        (["Policy", "Access"], "MFA.\n\nSSO."),
        (["Policy", "Logging"], "Logs kept 1 year."),
    ]
    assert (chunks[1].page_start, chunks[1].page_end) == (2, 3)
    assert [c.ordinal for c in chunks] == [0, 1, 2]
    assert chunks[1].embedding_text == "Policy > Access\n\nMFA.\n\nSSO."


def test_prose_is_packed_up_to_the_budget_and_long_paragraphs_split() -> None:
    paragraphs = [Block("paragraph", " ".join(_sentence(j) for j in range(10))) for _ in range(12)]
    huge = Block("paragraph", " ".join(_sentence(j) for j in range(200)))
    chunks = chunk_document(ParsedDocument([Block("heading", "H", level=1), *paragraphs, huge]))
    assert len(chunks) > 3
    assert all(c.token_count <= MAX_TOKENS for c in chunks)
    joined = " ".join(c.text.replace("\n\n", " ") for c in chunks)
    assert estimate_tokens(joined) >= estimate_tokens(huge.text)


def test_small_tables_stay_whole_large_ones_repeat_the_header() -> None:
    small = Block("table", rows=[["System", "Region"], ["API", "West Europe"]])
    rows = [["Asset", "Owner", "Notes"]] + [
        [f"asset-{i}", "platform", "x" * 120] for i in range(60)
    ]
    chunks = chunk_document(ParsedDocument([small, Block("table", rows=rows)]))
    assert chunks[0].kind == "table"
    assert chunks[0].text == "| System | Region |\n| API | West Europe |"
    parts = chunks[1:]
    assert len(parts) > 1
    assert all(p.text.startswith("| Asset | Owner | Notes |") for p in parts)
    assert all(p.token_count <= MAX_TOKENS for p in parts)
    assert sum(p.text.count("asset-") for p in parts) == 60


def test_soc2_control_rows_become_individual_chunks() -> None:
    chunks = chunk_document(parse_markdown(SOC2_MD.encode()))
    rows = [c for c in chunks if c.kind == "control_row"]
    assert [(c.control_id, c.tsc_refs, c.exception_noted) for c in rows] == [
        ("CC6.1", ["CC6.1", "CC6.2"], False),
        ("CC6.7", ["CC6.7"], False),
        ("CC7.2", ["CC7.2"], True),
    ]
    assert rows[0].heading_path[-1] == "Section 4: Tests of Controls"
    assert "Control Activity: MFA is required" in rows[0].text
    assert "Result: No exceptions noted." in rows[0].text


def test_control_table_and_exception_detection() -> None:
    assert is_control_table([["Control", "Test Results"], ["CC1.1", "ok"]])
    assert not is_control_table([["Control", "Owner"], ["CC1.1", "x"]])
    assert not is_control_table([["Control", "Result"]])
    assert exception_noted("Exception noted: 1 of 40 samples")
    assert exception_noted("Deviations identified in 2 samples")
    assert not exception_noted("No exceptions noted.")
    assert not exception_noted("Tested without exception")
    assert not exception_noted("Operating effectively")


def test_soc2_report_meta() -> None:
    meta = extract_report_meta(SOC2_MD)
    assert meta == {
        "report_type": "type2",
        "period_start": "2026-01-01",
        "period_end": "2026-09-30",
        "opinion": "unqualified",
    }
    assert default_valid_until(meta) == date(2027, 9, 30)
    assert extract_report_meta("SOC 2 Type I report as of 2026-03-31. Qualified opinion.") == {
        "report_type": "type1",
        "period_end": "2026-03-31",
        "opinion": "qualified",
    }
    assert default_valid_until({"period_end": "2028-02-29"}) == date(2029, 2, 28)
    assert default_valid_until({}) is None
