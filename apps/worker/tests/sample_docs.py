"""Builders for small, valid test documents (PDF written by hand, DOCX via python-docx)."""

from __future__ import annotations

import io


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(pages: list[list[str]]) -> bytes:
    """A minimal PDF 1.4 with one Helvetica text line per entry (empty string = blank line)."""
    page_ids = [4 + 2 * i for i in range(len(pages))]
    kids = " ".join(f"{p} 0 R" for p in page_ids)
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for page_id, lines in zip(page_ids, pages, strict=True):
        ops = ["BT", "/F1 11 Tf", "14 TL", "72 760 Td"]
        ops += [f"({_escape(line)}) Tj T*" if line else "T*" for line in lines]
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1")
        objects.append(
            (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {page_id + 1} 0 R >>"
            ).encode()
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


def make_docx(
    blocks: list[tuple[str, str | list[list[str]]]],
) -> bytes:
    """Blocks: ("h1".."h3", text) | ("p", text) | ("title", text) | ("table", rows)."""
    from docx import Document

    doc = Document()
    for kind, content in blocks:
        if kind == "table":
            assert isinstance(content, list)
            table = doc.add_table(rows=len(content), cols=len(content[0]))
            for r, row in enumerate(content):
                for c, value in enumerate(row):
                    table.cell(r, c).text = value
        elif kind == "title":
            assert isinstance(content, str)
            doc.add_heading(content, level=0)
        elif kind.startswith("h"):
            assert isinstance(content, str)
            doc.add_heading(content, level=int(kind[1:]))
        else:
            assert isinstance(content, str)
            doc.add_paragraph(content)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


SOC2_MD = """# Independent Service Auditor's Report

Acme Cloud SOC 2 Type II report for the period January 1, 2026 to September 30, 2026.

In our opinion, in all material respects, the controls were suitably designed and operated
effectively. This is an unqualified opinion.

## Section 4: Tests of Controls

| Control # | Control Activity | Criteria | Test | Result |
|---|---|---|---|---|
| CC6.1 | MFA is required for all access. | CC6.1, CC6.2 | Inspect IdP. | No exceptions noted. |
| CC6.7 | Data in transit uses TLS 1.2 or higher. | CC6.7 | Inspected TLS. | No exceptions noted. |
| CC7.2 | Security events are monitored. | CC7.2 | Inspected. | Exception noted: 2 of 25 late. |
"""
