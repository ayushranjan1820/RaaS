"""
Heading-aware chunking with SOC 2 control-row detection (pure functions).

* Prose: paragraphs under the same heading path are packed greedily up to `MAX_TOKENS`
  estimated tokens; a heading change always starts a new chunk (sections are the natural
  citation unit); an oversize paragraph is split at sentence boundaries.
* Tables: a table that fits stays whole; a larger one is split by rows with the header repeated.
* Control tables (a header naming a control column and a test/result column, as in SOC 2 type II
  section 4): one `control_row` chunk per row with `control_id`, `tsc_refs` and `exception_noted`.

`Chunk.text` is the passage exactly as cited (what citation quotes are checked against);
`embedding_text` prefixes the heading breadcrumb so a passage is retrievable by its section.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Literal

from raas_core.textproc import estimate_tokens
from raas_worker.ingest.parsing import Block, ParsedDocument

MAX_TOKENS = 800

ChunkKind = Literal["text", "table", "control_row"]

_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'])")
# Trust Services Criteria references: CC1.1-CC9.2, A1.x, C1.x, PI1.x, P1.x-P8.x.
_TSC = re.compile(r"\b(?:CC[1-9]|A1|C1|PI1|P[1-8])\.\d{1,2}\b")
# Control identifiers as reports print them: CC6.1, AC-01, IAM.2, A.8.24, CTRL-12.
_CONTROL_ID = re.compile(r"\b(?:[A-Z]{1,5}[-.]?\d{1,3}(?:\.\d{1,3}){0,2}|A\.\d{1,2}\.\d{1,2})\b")
_NO_EXCEPTION = re.compile(
    r"\bno\s+(?:exceptions?|deviations?)\b|\bwithout\s+exceptions?\b", re.IGNORECASE
)
_EXCEPTION = re.compile(r"\b(?:exceptions?|deviations?)\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Chunk:
    ordinal: int
    kind: ChunkKind
    text: str
    heading_path: list[str] = field(default_factory=list)
    page_start: int | None = None
    page_end: int | None = None
    control_id: str | None = None
    tsc_refs: list[str] = field(default_factory=list)
    exception_noted: bool = False

    @property
    def token_count(self) -> int:
        return estimate_tokens(self.text)

    @property
    def embedding_text(self) -> str:
        if not self.heading_path:
            return self.text
        return " > ".join(self.heading_path) + "\n\n" + self.text


@dataclass(slots=True)
class _Piece:
    text: str
    page: int | None


def _split_long(text: str) -> list[str]:
    """Split a paragraph longer than MAX_TOKENS at sentence (then word) boundaries."""
    if estimate_tokens(text) <= MAX_TOKENS:
        return [text]
    out: list[str] = []
    current = ""
    for sentence in _SENTENCE.split(text):
        units = [sentence]
        if estimate_tokens(sentence) > MAX_TOKENS:
            words = sentence.split()
            step = MAX_TOKENS * 3  # ~0.75 tokens per word keeps each slice under budget
            units = [" ".join(words[i : i + step]) for i in range(0, len(words), step)]
        for unit in units:
            candidate = f"{current} {unit}".strip()
            if current and estimate_tokens(candidate) > MAX_TOKENS:
                out.append(current)
                current = unit
            else:
                current = candidate
    if current:
        out.append(current)
    return out


# ---------------------------------------------------------------------------------------------
# Tables


def _row_text(row: list[str]) -> str:
    return "| " + " | ".join(cell.replace("\n", " ") for cell in row) + " |"


def _table_text(rows: list[list[str]]) -> str:
    return "\n".join(_row_text(r) for r in rows)


def _find_column(header: list[str], *needles: str) -> int | None:
    for index, cell in enumerate(header):
        lowered = cell.lower()
        if any(n in lowered for n in needles):
            return index
    return None


def is_control_table(rows: list[list[str]]) -> bool:
    if len(rows) < 2:
        return False
    header = rows[0]
    control = _find_column(header, "control")
    result = _find_column(header, "result", "exception", "test")
    return control is not None and result is not None and control != result


def exception_noted(result_text: str) -> bool:
    """True when the test result reports an exception or deviation ("no exceptions" is false)."""
    if _NO_EXCEPTION.search(result_text):
        return False
    return bool(_EXCEPTION.search(result_text))


def _control_rows(rows: list[list[str]]) -> Iterator[tuple[str, str | None, list[str], bool]]:
    header = rows[0]
    id_col = _find_column(header, "control #", "control no", "control id", "ref", "#", "control")
    result_col = _find_column(header, "result", "exception")
    for row in rows[1:]:
        if not any(cell.strip() for cell in row):
            continue
        cells = row + [""] * (len(header) - len(row))
        text = "\n".join(
            f"{name or f'Column {i + 1}'}: {value}"
            for i, (name, value) in enumerate(zip(header, cells, strict=False))
            if value.strip()
        )
        # Prefer the id column; fall back to the first id-shaped token anywhere in the row.
        id_text = cells[id_col] if id_col is not None else ""
        m = _CONTROL_ID.search(id_text) or _CONTROL_ID.search(" ".join(cells))
        control_id = m.group(0) if m else None
        tsc = sorted(set(_TSC.findall(" ".join(cells))))
        noted = exception_noted(cells[result_col]) if result_col is not None else False
        yield text, control_id, tsc, noted


def _table_parts(rows: list[list[str]]) -> list[str]:
    """Whole table if it fits; otherwise row groups under a repeated header."""
    whole = _table_text(rows)
    if estimate_tokens(whole) <= MAX_TOKENS or len(rows) < 3:
        return _split_long(whole) if estimate_tokens(whole) > MAX_TOKENS else [whole]
    header, body = rows[0], rows[1:]
    parts: list[str] = []
    group: list[list[str]] = []
    for row in body:
        if group and estimate_tokens(_table_text([header, *group, row])) > MAX_TOKENS:
            parts.append(_table_text([header, *group]))
            group = []
        group.append(row)
    if group:
        parts.append(_table_text([header, *group]))
    return parts


# ---------------------------------------------------------------------------------------------
# Document


def chunk_document(doc: ParsedDocument) -> list[Chunk]:
    chunks: list[Chunk] = []
    headings: list[tuple[int, str]] = []
    buffer: list[_Piece] = []

    def path() -> list[str]:
        return [text for _, text in headings]

    def emit(kind: ChunkKind, text: str, pages: list[int | None], **extra: object) -> None:
        known = [p for p in pages if p is not None]
        chunks.append(
            Chunk(
                ordinal=len(chunks),
                kind=kind,
                text=text,
                heading_path=path(),
                page_start=min(known) if known else None,
                page_end=max(known) if known else None,
                **extra,  # type: ignore[arg-type]
            )
        )

    def flush() -> None:
        if buffer:
            emit("text", "\n\n".join(p.text for p in buffer), [p.page for p in buffer])
            buffer.clear()

    def add_paragraph(block: Block) -> None:
        for part in _split_long(block.text):
            size = sum(estimate_tokens(p.text) for p in buffer)
            if buffer and size + estimate_tokens(part) > MAX_TOKENS:
                flush()
            buffer.append(_Piece(part, block.page))

    for block in doc.blocks:
        if block.kind == "heading":
            flush()
            while headings and headings[-1][0] >= block.level:
                headings.pop()
            headings.append((block.level, block.text))
        elif block.kind == "paragraph":
            add_paragraph(block)
        elif block.kind == "table" and block.rows:
            flush()
            if is_control_table(block.rows):
                for text, control_id, tsc, noted in _control_rows(block.rows):
                    for part in _split_long(text):
                        emit(
                            "control_row",
                            part,
                            [block.page],
                            control_id=control_id,
                            tsc_refs=tsc,
                            exception_noted=noted,
                        )
            else:
                for part in _table_parts(block.rows):
                    emit("table", part, [block.page])
    flush()
    return chunks
