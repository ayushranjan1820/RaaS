"""
Document parsing into an ordered list of blocks (headings, paragraphs, tables) with pages.

Built-in parsers cover Markdown, plain text, DOCX (python-docx, body order preserved, real
heading styles and tables) and PDF (pypdfium2 text per page, with repeated page furniture
removed and numbered/short lines promoted to headings). Docling (layout models, TableFormer,
OCR, bounding boxes) plugs in behind the same `ParsedDocument` contract (ADR-0014).

Everything here is a pure function of the input bytes: a `ParseError` is deterministic and is
not retried. Untrusted-input limits: page cap, DOCX decompression size and ratio caps.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

MAX_PAGES = 1000
MAX_DOCX_UNCOMPRESSED = 200 * 1024 * 1024
MAX_DOCX_RATIO = 100

BlockKind = Literal["heading", "paragraph", "table"]


class ParseError(Exception):
    """The file cannot be parsed (corrupt, encrypted, too large, unsupported). Not retried."""


@dataclass(frozen=True, slots=True)
class Block:
    kind: BlockKind
    text: str = ""
    level: int = 0
    page: int | None = None
    rows: list[list[str]] = field(default_factory=list)


@dataclass(slots=True)
class ParsedDocument:
    blocks: list[Block]
    page_count: int | None = None
    parser: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "parser": self.parser,
            "page_count": self.page_count,
            "blocks": [asdict(b) for b in self.blocks],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ParsedDocument:
        return cls(
            blocks=[Block(**b) for b in data["blocks"]],
            page_count=data.get("page_count"),
            parser=data.get("parser", ""),
        )


# ---------------------------------------------------------------------------------------------
# Plain-text heuristics shared by .txt and PDF text

_NUMBERED = re.compile(r"^(?P<num>(?:\d+\.)*\d+)\.?\s+(?P<title>[A-Z][^.!?]{1,90})$")
_PAGE_FURNITURE = re.compile(r"^(page\s*)?\d+(\s*(of|/)\s*\d+)?$", re.IGNORECASE)
_BULLET = re.compile(r"^\s*(?:[-*•▪]|\d+[.)])\s+")


def _heading_level(line: str) -> int:
    """0 when the line is not a heading; otherwise its outline level."""
    text = line.strip()
    if not text or len(text) > 90 or text.endswith((".", ",", ";", ":")):
        return 0
    if m := _NUMBERED.match(text):
        return min(m.group("num").count(".") + 1, 6)
    words = text.split()
    if len(words) <= 8 and text.isupper() and any(c.isalpha() for c in text):
        return 1
    return 0


def _paragraphs(lines: list[str], page: int | None) -> Iterator[Block]:
    buffer: list[str] = []

    def flush() -> Iterator[Block]:
        if buffer:
            yield Block("paragraph", " ".join(buffer), page=page)
            buffer.clear()

    for raw in lines:
        line = raw.strip()
        if not line:
            yield from flush()
        elif level := _heading_level(line):
            yield from flush()
            yield Block("heading", line, level=level, page=page)
        elif _BULLET.match(line):
            yield from flush()
            buffer.append(_BULLET.sub("", line))
        else:
            buffer.append(line)
    yield from flush()


# ---------------------------------------------------------------------------------------------
# Formats


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParseError("Text files must be UTF-8") from exc


def parse_text(data: bytes) -> ParsedDocument:
    return ParsedDocument(list(_paragraphs(_decode(data).splitlines(), None)), parser="text")


_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_MD_TABLE_SEP = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$")


def _md_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def parse_markdown(data: bytes) -> ParsedDocument:
    blocks: list[Block] = []
    lines = _decode(data).splitlines()
    buffer: list[str] = []
    in_code = False

    def flush() -> None:
        if buffer:
            blocks.append(Block("paragraph", " ".join(buffer)))
            buffer.clear()

    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        stripped = line.strip()
        if stripped.startswith("```"):
            flush()
            in_code = not in_code
        elif in_code:
            if stripped:
                buffer.append(stripped)
        elif m := _MD_HEADING.match(stripped):
            flush()
            blocks.append(Block("heading", m.group(2), level=len(m.group(1))))
        elif stripped.startswith("|"):
            flush()
            rows: list[list[str]] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                if not _MD_TABLE_SEP.match(lines[i].strip()):
                    rows.append(_md_row(lines[i]))
                i += 1
            if rows:
                blocks.append(Block("table", rows=rows))
            continue
        elif not stripped:
            flush()
        elif _BULLET.match(stripped):
            flush()
            buffer.append(_BULLET.sub("", stripped))
        else:
            buffer.append(stripped)
        i += 1
    flush()
    return ParsedDocument(blocks, parser="markdown")


def _check_zip(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            total = 0
            for info in z.infolist():
                total += info.file_size
                if info.compress_size and info.file_size / info.compress_size > MAX_DOCX_RATIO:
                    raise ParseError("The document is compressed suspiciously well (zip bomb?)")
            if total > MAX_DOCX_UNCOMPRESSED:
                raise ParseError("The document is too large when decompressed")
            if "word/document.xml" not in z.namelist():
                raise ParseError("Not a Word document")
    except zipfile.BadZipFile as exc:
        raise ParseError("The file is not a valid DOCX archive") from exc


def parse_docx(data: bytes) -> ParsedDocument:
    _check_zip(data)
    from docx import Document as load_docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        doc = load_docx(io.BytesIO(data))
    except Exception as exc:  # python-docx raises many types for corrupt input
        raise ParseError("The Word document could not be read") from exc
    blocks: list[Block] = []
    body = doc.element.body
    for child in body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            para = Paragraph(child, doc)
            text = para.text.strip()
            if not text:
                continue
            style = (para.style.name if para.style is not None else "") or ""
            if style == "Title":
                blocks.append(Block("heading", text, level=1))
            elif m := re.match(r"Heading (\d)", style):
                blocks.append(Block("heading", text, level=int(m.group(1))))
            else:
                blocks.append(Block("paragraph", text))
        elif tag == "tbl":
            rows = []
            for row in Table(child, doc).rows:
                cells: list[str] = []
                for cell in row.cells:
                    text = cell.text.strip()
                    # Horizontally merged cells repeat the same text: keep one copy.
                    if not cells or text != cells[-1]:
                        cells.append(text)
                if any(cells):
                    rows.append(cells)
            if rows:
                blocks.append(Block("table", rows=rows))
    return ParsedDocument(blocks, parser="docx")


def parse_pdf(data: bytes, *, max_pages: int = MAX_PAGES) -> ParsedDocument:
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        raise ParseError("The PDF is damaged or password-protected") from exc
    try:
        page_count = len(pdf)
        if page_count > max_pages:
            raise ParseError(f"The PDF has {page_count} pages; the limit is {max_pages}")
        pages: list[list[str]] = []
        for index in range(page_count):
            page = pdf[index]
            textpage = page.get_textpage()
            pages.append(textpage.get_text_range().replace("\r\n", "\n").split("\n"))
            textpage.close()
            page.close()
    finally:
        pdf.close()

    # Lines that repeat on most pages are headers/footers ("Confidential", "Acme Cloud").
    seen: Counter[str] = Counter()
    for lines in pages:
        seen.update({line.strip() for line in lines if 0 < len(line.strip()) <= 60})
    furniture = {
        line for line, n in seen.items() if page_count >= 3 and n >= max(3, page_count // 2)
    }
    blocks: list[Block] = []
    for number, lines in enumerate(pages, start=1):
        kept = [
            line
            for line in lines
            if line.strip() not in furniture and not _PAGE_FURNITURE.match(line.strip())
        ]
        blocks.extend(_paragraphs(kept, number))
    return ParsedDocument(blocks, page_count=page_count, parser="pdfium")


PARSERS = {
    "text/plain": parse_text,
    "text/markdown": parse_markdown,
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": parse_docx,
    "application/pdf": parse_pdf,
}


def parse(data: bytes, mime: str) -> ParsedDocument:
    parser = PARSERS.get(mime)
    if parser is None:
        raise ParseError(f"No parser for {mime}")
    return parser(data)
