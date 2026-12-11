"""CSV export: write answers into the original cells, keeping dialect, BOM and line endings."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable

from raas_core.questionnaires.export import CellWrite
from raas_core.questionnaires.grid import col_index, parse_cell
from raas_worker.export.ooxml import ExportError, Patched


def patch_csv(data: bytes, writes: Iterable[CellWrite]) -> Patched:
    bom = data.startswith(b"\xef\xbb\xbf")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ExportError("The original CSV is not UTF-8") from exc
    try:
        dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(
            text[:8192], delimiters=",;\t"
        )
    except csv.Error:
        dialect = csv.excel
    newline = "\r\n" if "\r\n" in text else "\n"
    rows = list(csv.reader(io.StringIO(text), dialect))
    written = 0
    for w in writes:
        col, row = parse_cell(w.cell)
        r, c = row - 1, col_index(col) - 1
        while len(rows) <= r:
            rows.append([])
        while len(rows[r]) <= c:
            rows[r].append("")
        rows[r][c] = w.value
        written += 1
    out = io.StringIO()
    writer = csv.writer(
        out,
        delimiter=dialect.delimiter,
        quotechar=dialect.quotechar or '"',
        quoting=csv.QUOTE_MINIMAL,
        lineterminator=newline,
    )
    writer.writerows(rows)
    body = out.getvalue().encode("utf-8")
    return Patched((b"\xef\xbb\xbf" if bom else b"") + body, written, [], ["(csv)"])
