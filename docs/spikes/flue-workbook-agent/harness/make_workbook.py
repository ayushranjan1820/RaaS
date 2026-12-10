"""Write a small but realistic questionnaire workbook using only the stdlib.

Layout: an intro sheet with a merged title, then a "Questions" sheet whose header
is on row 3 (rows 1-2 are a merged banner), with a cross-sheet dropdown list for
the answer column (Yes/No/N/A lives on a hidden "Lists" sheet).
"""

from __future__ import annotations

import sys
import zipfile
from xml.sax.saxutils import escape

STRINGS: list[str] = []


def s(text: str) -> int:
    if text not in STRINGS:
        STRINGS.append(text)
    return STRINGS.index(text)


def cell(ref: str, text: str) -> str:
    return f'<c r="{ref}" t="s"><v>{s(text)}</v></c>'


def row(n: int, cells: list[str]) -> str:
    return f'<row r="{n}">{"".join(cells)}</row>'


NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
REL_NS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'

intro = (
    f'<worksheet {NS}><sheetData>'
    + row(1, [cell("A1", "Acme Vendor Security Assessment 2026")])
    + row(3, [cell("A3", "Please answer every question on the Questions sheet.")])
    + '</sheetData><mergeCells count="1"><mergeCell ref="A1:D1"/></mergeCells></worksheet>'
)

questions = [
    ("1.1", "Access Control", "Is MFA enforced for all workforce accounts?"),
    ("1.2", "Access Control", "Are privileged accounts reviewed at least quarterly?"),
    ("2.1", "Encryption", "Is customer data encrypted at rest with AES-256?"),
    ("2.2", "Encryption", "Is TLS 1.2 or higher enforced for data in transit?"),
]
q_rows = [
    row(1, [cell("A1", "SECTION A - SECURITY CONTROLS")]),
    row(3, [cell("A3", "ID"), cell("B3", "Domain"), cell("C3", "Question"),
            cell("D3", "Response"), cell("E3", "Comments")]),
]
for i, (qid, domain, text) in enumerate(questions, start=4):
    q_rows.append(row(i, [cell(f"A{i}", qid), cell(f"B{i}", domain), cell(f"C{i}", text)]))
questions_xml = (
    f'<worksheet {NS}><sheetData>' + "".join(q_rows) + '</sheetData>'
    '<mergeCells count="1"><mergeCell ref="A1:E2"/></mergeCells>'
    '<dataValidations count="1"><dataValidation type="list" allowBlank="1" sqref="D4:D7">'
    '<formula1>Lists!$A$1:$A$3</formula1></dataValidation></dataValidations></worksheet>'
)
lists_xml = (
    f'<worksheet {NS}><sheetData>'
    + row(1, [cell("A1", "Yes")]) + row(2, [cell("A2", "No")]) + row(3, [cell("A3", "N/A")])
    + '</sheetData></worksheet>'
)

workbook = (
    f'<workbook {NS} {REL_NS}><sheets>'
    '<sheet name="Instructions" sheetId="1" r:id="rId1"/>'
    '<sheet name="Questions" sheetId="2" r:id="rId2"/>'
    '<sheet name="Lists" sheetId="3" state="hidden" r:id="rId3"/>'
    '</sheets></workbook>'
)
ws_type = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
workbook_rels = (
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    + "".join(
        f'<Relationship Id="rId{i}" Type="{ws_type}" Target="worksheets/sheet{i}.xml"/>'
        for i in (1, 2, 3)
    )
    + '<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
    'relationships/sharedStrings" Target="sharedStrings.xml"/></Relationships>'
)
root_rels = (
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
    'relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>'
)
sheet_ct = "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
content_types = (
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-'
    'officedocument.spreadsheetml.sheet.main+xml"/>'
    + "".join(
        f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{sheet_ct}"/>'
        for i in (1, 2, 3)
    )
    + '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-'
    'officedocument.spreadsheetml.sharedStrings+xml"/></Types>'
)


def main(out: str) -> None:
    sheets = [intro, questions_xml, lists_xml]  # builds STRINGS as a side effect
    sst = (
        f'<sst {NS} count="{len(STRINGS)}" uniqueCount="{len(STRINGS)}">'
        + "".join(f"<si><t>{escape(t)}</t></si>" for t in STRINGS)
        + "</sst>"
    )
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("xl/workbook.xml", workbook)
        z.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        for i, xml in enumerate(sheets, start=1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", xml)
        z.writestr("xl/sharedStrings.xml", sst)


if __name__ == "__main__":
    main(sys.argv[1])
