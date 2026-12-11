"""Synthetic questionnaire workbooks for tests (built with openpyxl, nothing downloaded)."""

from __future__ import annotations

import io
import zipfile

import openpyxl
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

CAIQ_QUESTIONS = [
    ("A&A-01.1", "Are audit and assurance policies established, documented and maintained?"),
    ("A&A-02.1", "Are independent audit and assurance assessments conducted at least annually?"),
    ("CEK-03.1", "Is customer data encrypted at rest using industry-standard algorithms?"),
    ("IAM-14.1", "Is multi-factor authentication enforced for all privileged access?"),
]


def caiq_xlsx(*, list_source: str = "inline") -> bytes:
    """A CAIQ v4-shaped workbook: intro sheet, header on row 3, a Yes/No/NA dropdown.

    `list_source` picks how the dropdown is defined: an inline quoted list, a range on a
    (hidden) lists sheet, or a defined name pointing at that range.
    """
    wb = openpyxl.Workbook()
    intro = wb.active
    assert intro is not None
    intro.title = "Introduction"
    intro["A1"] = "Consensus Assessments Initiative Questionnaire"
    ws = wb.create_sheet("CAIQv4.0.3")
    ws["A1"] = "CAIQ v4.0.3"
    ws.append([])
    ws.append(
        [
            "Question ID",
            "Question",
            "CSP CAIQ Answer",
            "SSRM Control Ownership",
            "CSP Implementation Description (Optional/Recommended)",
        ]
    )
    for ref, text in CAIQ_QUESTIONS:
        ws.append([ref, text])
    last = 3 + len(CAIQ_QUESTIONS)
    if list_source == "inline":
        formula = '"Yes,No,NA"'
    else:
        lists = wb.create_sheet("Lists")
        lists.sheet_state = "hidden"
        for i, value in enumerate(("Yes", "No", "NA"), start=1):
            lists.cell(row=i, column=1, value=value)
        formula = "Lists!$A$1:$A$3"
        if list_source == "name":
            wb.defined_names["Answers"] = DefinedName("Answers", attr_text=formula)
            formula = "Answers"
    dv = DataValidation(type="list", formula1=formula, allow_blank=True)
    dv.add(f"C4:C{last}")
    ws.add_data_validation(dv)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def generic_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Security"
    ws.append(["#", "Requirement", "Response", "Comments"])
    ws.append([None, "Access control"])
    ws.append([1, "Do you enforce MFA for all workforce accounts?"])
    ws.append([2, "Do you review user access at least quarterly?"])
    ws.append([None, "Encryption"])
    ws.append([3, "Is customer data encrypted in transit with TLS 1.2 or later?"])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def with_member(xlsx: bytes, name: str, data: bytes) -> bytes:
    """Copy of `xlsx` with an extra zip member (e.g. a macro part)."""
    src = zipfile.ZipFile(io.BytesIO(xlsx))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            dst.writestr(info, src.read(info))
        dst.writestr(name, data)
    return out.getvalue()


CSV = (
    b"\xef\xbb\xbfID;Question;Answer;Notes\r\n"
    b"Q1;Do you have a SOC 2 Type II report?;;\r\n"
    b"Q2;Do you run annual penetration tests?;;\r\n"
    b"Q3;Is there a documented incident response plan?;;\r\n"
)
