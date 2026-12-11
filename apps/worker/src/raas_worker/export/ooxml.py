"""
Surgical XLSX writing: change only the target cells, keep every other byte of the workbook.

Round-tripping a workbook through openpyxl drops what it does not model (shapes, form controls,
comments' formatting, data-validation and conditional-formatting extensions, custom XML), and
customers notice. So the export edits the OOXML directly:

- Every zip part except the sheets that receive answers is copied unchanged (same bytes).
- In a target sheet's XML, only the `<c>` elements of target cells are replaced (or inserted, in
  column order, into an existing or new `<row>`), as inline strings that keep the cell's style.
  The rest of the sheet XML is not re-serialised, so namespaces, `mc:Ignorable` prefixes,
  extension lists and attribute order survive.
- Cells holding a formula are never overwritten: they are reported back as skipped.

The sheet XML is edited with targeted regular expressions over a well-formed document (the file
was already parsed safely during analysis); the result is re-checked by a strict XML parse.
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from xml.sax.saxutils import escape

from defusedxml import ElementTree

from raas_core.questionnaires.export import CellWrite
from raas_core.questionnaires.grid import col_index, parse_cell

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
EXCEL_CELL_LIMIT = 32_767
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")


class ExportError(Exception):
    """The workbook cannot be written safely (unknown layout, corrupt part)."""


@dataclass(frozen=True, slots=True)
class Skipped:
    ref: str
    cell: str
    reason: str


@dataclass(frozen=True, slots=True)
class Patched:
    data: bytes
    written: int
    skipped: list[Skipped]
    changed_parts: list[str]


def sheet_parts(archive: zipfile.ZipFile) -> dict[str, str]:
    """Sheet name -> zip part path, from workbook.xml and its relationships."""
    try:
        workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        rels = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    except (KeyError, ElementTree.ParseError) as exc:
        raise ExportError("The workbook structure could not be read") from exc
    targets = {}
    for rel in rels.iter(f"{{{PKG_REL_NS}}}Relationship"):
        target = rel.get("Target", "")
        path = target.lstrip("/") if target.startswith("/") else posixpath.join("xl", target)
        targets[rel.get("Id")] = posixpath.normpath(path)
    out = {}
    for sheet in workbook.iter(f"{{{MAIN_NS}}}sheet"):
        rid = sheet.get(f"{{{REL_NS}}}id")
        name = sheet.get("name")
        if name and rid in targets:
            out[name] = targets[rid]
    return out


def _clean(value: str) -> str:
    return _INVALID_XML.sub("", value)[:EXCEL_CELL_LIMIT]


def _attr(attrs: str, name: str) -> str | None:
    match = re.search(rf'\b{name}="([^"]*)"', attrs)
    return match.group(1) if match else None


def _cell_xml(prefix: str, ref: str, style: str | None, value: str) -> str:
    s = f' s="{style}"' if style is not None else ""
    text = escape(_clean(value))
    return (
        f'<{prefix}c r="{ref}"{s} t="inlineStr"><{prefix}is>'
        f'<{prefix}t xml:space="preserve">{text}</{prefix}t></{prefix}is></{prefix}c>'
    )


def _patch_row_body(
    prefix: str, body: str, writes: dict[str, CellWrite], skipped: list[Skipped]
) -> tuple[str, int]:
    cell_re = re.compile(
        rf"<{prefix}c\b(?P<attrs>[^>]*?)(?:/>|>(?P<body>.*?)</{prefix}c>)", re.DOTALL
    )
    pending = dict(writes)
    written = 0
    pieces: list[str] = []
    last = 0
    for match in cell_re.finditer(body):
        ref = _attr(match.group("attrs"), "r")
        if ref is None:
            raise ExportError("A row has cells without references; save the file in Excel")
        col = col_index(parse_cell(ref)[0])
        # Insert new cells that sort before this one.
        before = sorted(
            (w for w in pending.values() if col_index(parse_cell(w.cell)[0]) < col),
            key=lambda w: col_index(parse_cell(w.cell)[0]),
        )
        pieces.append(body[last : match.start()])
        for w in before:
            pieces.append(_cell_xml(prefix, w.cell, None, w.value))
            written += 1
            del pending[w.cell]
        if ref in pending:
            w = pending.pop(ref)
            inner = match.group("body") or ""
            if re.search(rf"<{prefix}f\b", inner):
                skipped.append(Skipped(w.ref, w.cell, "formula cell"))
                pieces.append(match.group(0))
            else:
                pieces.append(_cell_xml(prefix, ref, _attr(match.group("attrs"), "s"), w.value))
                written += 1
        else:
            pieces.append(match.group(0))
        last = match.end()
    pieces.append(body[last:])
    for w in sorted(pending.values(), key=lambda w: col_index(parse_cell(w.cell)[0])):
        pieces.append(_cell_xml(prefix, w.cell, None, w.value))
        written += 1
    return "".join(pieces), written


def patch_sheet_xml(xml: str, writes: Iterable[CellWrite]) -> tuple[str, int, list[Skipped]]:
    by_row: dict[int, dict[str, CellWrite]] = defaultdict(dict)
    for w in writes:
        _, row = parse_cell(w.cell)
        by_row[row][w.cell] = w
    skipped: list[Skipped] = []
    start = re.search(r"<(?P<p>(?:[A-Za-z_][\w.-]*:)?)sheetData\b(?P<a>[^>]*?)(?P<sc>/)?>", xml)
    if start is None:
        raise ExportError("The sheet has no cell data section")
    prefix = start.group("p")
    if start.group("sc"):
        head = f"<{prefix}sheetData{start.group('a')}>"
        inner, tail_at = "", start.end()
        close = f"</{prefix}sheetData>"
    else:
        head = start.group(0)
        close = f"</{prefix}sheetData>"
        end = xml.find(close, start.end())
        if end < 0:
            raise ExportError("The sheet's cell data is not closed")
        inner, tail_at = xml[start.end() : end], end + len(close)

    row_re = re.compile(
        rf"<{prefix}row\b(?P<attrs>[^>]*?)(?:/>|>(?P<body>.*?)</{prefix}row>)", re.DOTALL
    )
    pieces: list[str] = []
    last = 0
    written = 0
    pending_rows = dict(by_row)

    def new_row(number: int) -> str:
        nonlocal written
        body, n = _patch_row_body(prefix, "", pending_rows.pop(number), skipped)
        written += n
        return f'<{prefix}row r="{number}">{body}</{prefix}row>'

    for match in row_re.finditer(inner):
        r = _attr(match.group("attrs"), "r")
        if r is None:
            raise ExportError("The sheet has rows without numbers; save the file in Excel")
        number = int(r)
        pieces.append(inner[last : match.start()])
        for missing in sorted(n for n in pending_rows if n < number):
            pieces.append(new_row(missing))
        if number in pending_rows:
            attrs = re.sub(r'\s+spans="[^"]*"', "", match.group("attrs"))
            body, n = _patch_row_body(
                prefix, match.group("body") or "", pending_rows.pop(number), skipped
            )
            written += n
            pieces.append(f"<{prefix}row{attrs}>{body}</{prefix}row>")
        else:
            pieces.append(match.group(0))
        last = match.end()
    pieces.append(inner[last:])
    for missing in sorted(pending_rows):
        pieces.append(new_row(missing))
    patched = xml[: start.start()] + head + "".join(pieces) + close + xml[tail_at:]
    try:
        ElementTree.fromstring(patched.encode())
    except ElementTree.ParseError as exc:  # pragma: no cover - defensive
        raise ExportError("The patched sheet is not well-formed XML") from exc
    return patched, written, skipped


def patch_xlsx(data: bytes, writes: Iterable[CellWrite]) -> Patched:
    try:
        source = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ExportError("The original file is not a valid workbook") from exc
    with source:
        parts = sheet_parts(source)
        by_part: dict[str, list[CellWrite]] = defaultdict(list)
        skipped: list[Skipped] = []
        for w in writes:
            part = parts.get(w.sheet)
            if part is None:
                skipped.append(Skipped(w.ref, w.cell, f"no sheet named {w.sheet!r}"))
            else:
                by_part[part].append(w)
        patched_parts: dict[str, bytes] = {}
        written = 0
        for part, part_writes in by_part.items():
            raw = source.read(part)
            xml = raw.decode("utf-8")
            new_xml, n, part_skipped = patch_sheet_xml(xml, part_writes)
            patched_parts[part] = new_xml.encode("utf-8")
            written += n
            skipped += part_skipped
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as target:
            for info in source.infolist():
                body = patched_parts.get(info.filename)
                target.writestr(info, body if body is not None else source.read(info))
    return Patched(out.getvalue(), written, skipped, sorted(patched_parts))
