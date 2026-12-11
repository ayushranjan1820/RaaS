"""Parsers: Markdown, text, DOCX and PDF into ordered blocks; untrusted-input limits."""

from __future__ import annotations

import io
import zipfile

import pytest
from sample_docs import make_docx, make_pdf

from raas_worker.ingest.parsing import (
    Block,
    ParsedDocument,
    ParseError,
    parse,
    parse_docx,
    parse_markdown,
    parse_pdf,
    parse_text,
)

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _kinds(doc: ParsedDocument) -> list[tuple[str, str | int]]:
    return [(b.kind, b.text or len(b.rows)) for b in doc.blocks]


def test_markdown_headings_paragraphs_lists_tables_and_code() -> None:
    md = b"""# Security Policy

Intro line one
continues here.

## Access

- MFA everywhere
- SSO via the IdP

| Control | Owner |
|---|---|
| CC6.1 | Security |

```
code stays as text
```
"""
    doc = parse_markdown(md)
    assert _kinds(doc) == [
        ("heading", "Security Policy"),
        ("paragraph", "Intro line one continues here."),
        ("heading", "Access"),
        ("paragraph", "MFA everywhere"),
        ("paragraph", "SSO via the IdP"),
        ("table", 2),
        ("paragraph", "code stays as text"),
    ]
    assert doc.blocks[2].level == 2
    assert doc.blocks[5].rows == [["Control", "Owner"], ["CC6.1", "Security"]]


def test_text_detects_numbered_and_uppercase_headings() -> None:
    doc = parse_text(b"INCIDENT RESPONSE\n\n1.2 Escalation\nPage the on-call.\nThen notify.\n")
    assert _kinds(doc) == [
        ("heading", "INCIDENT RESPONSE"),
        ("heading", "1.2 Escalation"),
        ("paragraph", "Page the on-call. Then notify."),
    ]
    assert [b.level for b in doc.blocks[:2]] == [1, 2]


def test_text_must_be_utf8() -> None:
    with pytest.raises(ParseError, match="UTF-8"):
        parse_text(b"\xff\xfe\x00bad")


def test_docx_keeps_body_order_heading_levels_and_tables() -> None:
    data = make_docx(
        [
            ("title", "Acme Security Overview"),
            ("h1", "Encryption"),
            ("p", "Data at rest uses AES-256."),
            ("table", [["Control", "Result"], ["CC6.7", "No exceptions noted"]]),
            ("h2", "Keys"),
            ("p", "Keys rotate yearly."),
        ]
    )
    doc = parse(data, DOCX)
    assert _kinds(doc) == [
        ("heading", "Acme Security Overview"),
        ("heading", "Encryption"),
        ("paragraph", "Data at rest uses AES-256."),
        ("table", 2),
        ("heading", "Keys"),
        ("paragraph", "Keys rotate yearly."),
    ]
    assert [b.level for b in doc.blocks if b.kind == "heading"] == [1, 1, 2]


def test_docx_rejects_non_zip_non_word_and_zip_bombs() -> None:
    with pytest.raises(ParseError, match="valid DOCX"):
        parse_docx(b"PK\x03\x04 not really a zip")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("hello.txt", "hi")
    with pytest.raises(ParseError, match="Not a Word document"):
        parse_docx(buf.getvalue())
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", b"\0" * 5_000_000)
    with pytest.raises(ParseError, match="zip bomb"):
        parse_docx(bomb.getvalue())


def test_pdf_text_pages_headings_and_furniture_removed() -> None:
    pdf = make_pdf(
        [
            ["ACME CLOUD - CONFIDENTIAL", "1. Access Control", "MFA is enforced.", "Page 1 of 3"],
            ["ACME CLOUD - CONFIDENTIAL", "2. Encryption", "AES-256 at rest.", "Page 2 of 3"],
            ["ACME CLOUD - CONFIDENTIAL", "2.1 Keys", "Keys rotate yearly.", "3"],
        ]
    )
    doc = parse(pdf, "application/pdf")
    assert doc.page_count == 3
    assert _kinds(doc) == [
        ("heading", "1. Access Control"),
        ("paragraph", "MFA is enforced."),
        ("heading", "2. Encryption"),
        ("paragraph", "AES-256 at rest."),
        ("heading", "2.1 Keys"),
        ("paragraph", "Keys rotate yearly."),
    ]
    assert [b.page for b in doc.blocks] == [1, 1, 2, 2, 3, 3]


def test_pdf_limits_and_corruption() -> None:
    with pytest.raises(ParseError, match="limit is 1"):
        parse_pdf(make_pdf([["a"], ["b"]]), max_pages=1)
    with pytest.raises(ParseError, match="damaged"):
        parse_pdf(b"%PDF-1.7\n garbage")


def test_unknown_mime_and_json_round_trip() -> None:
    with pytest.raises(ParseError, match="No parser"):
        parse(b"x", "image/png")
    doc = ParsedDocument([Block("table", rows=[["a"]]), Block("heading", "H", level=2)], 4, "x")
    assert ParsedDocument.from_json(doc.to_json()) == doc
