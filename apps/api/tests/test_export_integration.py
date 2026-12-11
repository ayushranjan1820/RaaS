"""
The whole Phase 2 path through the API: upload an XLSX → analyze → confirm mapping → run →
review → export → download, and the export is the original with only answer cells changed.
"""

from __future__ import annotations

import io
import uuid
import zipfile
from typing import Any

import httpx
import openpyxl
import pytest
from openpyxl.worksheet.datavalidation import DataValidation
from runkit import auth, make_questionnaire, questions, run_all
from sqlalchemy import text

from raas_api.seed import ACME_TENANT_ID
from raas_core import db, storage
from raas_core.storage import LocalBlobStore
from raas_worker.export import job as exporting
from raas_worker.ingest.scanning import NoopScanner
from raas_worker.questionnaires import analyze as analyzing

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]

SHEET = "CAIQv4.0.3"


def _workbook() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = SHEET
    ws.append(["CAIQ v4.0.3"])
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
    ws.append(["CEK-03.1", "Is customer data encrypted at rest?"])
    ws.append(["TVM-07.1", "Do you operate a public bug bounty program?"])
    ws.append(["GRC-01.1", "Is there a board-approved information security policy?"])
    ws["G1"] = "=1+1"  # a formula elsewhere must survive
    dv = DataValidation(type="list", formula1='"Yes,No,NA"')
    dv.add("C4:C6")
    ws.add_data_validation(dv)
    notes = wb.create_sheet("Notes")
    notes["A1"] = "Vendor notes stay untouched"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


async def _export(client: httpx.AsyncClient, qid: uuid.UUID, **body: Any) -> httpx.Response:
    return await client.post(
        f"/api/v1/questionnaires/{qid}/exports", headers=auth("priya"), json=body
    )


async def _export_jobs() -> list[dict[str, Any]]:
    async with db.unscoped_session() as session:
        rows = await session.execute(
            text("SELECT args FROM procrastinate_jobs WHERE task_name = 'export.questionnaire'")
        )
        return [r.args for r in rows]


async def test_upload_to_download(
    drafting_client: httpx.AsyncClient, drafting_blobs: LocalBlobStore
) -> None:
    client = drafting_client
    original = _workbook()
    res = await client.post(
        "/api/v1/questionnaires",
        headers=auth("priya"),
        data={"customer": "Globex", "disclosure_level": "nda"},
        files={"file": ("globex-caiq.xlsx", io.BytesIO(original), "application/octet-stream")},
    )
    assert res.status_code == 201, res.text
    qid = uuid.UUID(res.json()["id"])
    assert await analyzing.analyze(drafting_blobs, NoopScanner(), ACME_TENANT_ID, qid) == (
        "mapping_review"
    )
    structure = (
        await client.get(f"/api/v1/questionnaires/{qid}/structure", headers=auth("priya"))
    ).json()["structure"]
    res = await client.put(
        f"/api/v1/questionnaires/{qid}/structure", headers=auth("priya"), json=structure
    )
    assert res.json()["question_count"] == 3

    # Exporting before sign-off is refused.
    assert (await _export(client, qid)).status_code == 409

    await run_all(client, qid)
    q1, q2, q3 = await questions(qid)
    assert q1.status == "ready"
    for q in (q1, q3):
        res = await client.post(
            f"/api/v1/questions/{q.id}/review",
            headers=auth("lucas"),
            json={"action": "approve", "expected_version": 1}
            if q.status == "ready"
            else {
                "action": "edit",
                "expected_version": 1,
                "short_value": "Yes",
                "answer_text": "The board approves the security policy every year.",
            },
        )
        assert res.status_code == 200, res.text
    res = await client.post(
        f"/api/v1/questions/{q2.id}/review",
        headers=auth("lucas"),
        json={"action": "skip", "expected_version": 1},
    )
    assert res.json()["questionnaire_status"] == "completed"

    res = await _export(client, qid)
    assert res.status_code == 202, res.text
    export_id = res.json()["id"]
    assert res.json()["filename"] == "globex-caiq-answered.xlsx"
    [job] = await _export_jobs()
    assert (
        await exporting.run_export(
            drafting_blobs, uuid.UUID(job["tenant_id"]), uuid.UUID(job["export_id"])
        )
        == "ready"
    )

    detail = (await client.get(f"/api/v1/exports/{export_id}", headers=auth("ana"))).json()
    assert detail["status"] == "ready"
    assert detail["cells_written"] == 4  # two short values + two narratives
    assert detail["skipped"] == []
    qn = (await client.get(f"/api/v1/questionnaires/{qid}", headers=auth("ana"))).json()
    assert qn["status"] == "exported"

    res = await client.get(f"/api/v1/exports/{export_id}/download", headers=auth("ana"))
    assert res.status_code == 200
    assert "globex-caiq-answered.xlsx" in res.headers["content-disposition"]
    filled = res.content
    wb = openpyxl.load_workbook(io.BytesIO(filled))
    ws = wb[SHEET]
    assert ws["C4"].value == "Yes"
    assert "AES-256" in ws["E4"].value
    assert ws["C5"].value is None  # skipped
    assert ws["C6"].value == "Yes"
    assert ws["E6"].value == "The board approves the security policy every year."
    assert ws["G1"].value == "=1+1"
    assert wb["Notes"]["A1"].value == "Vendor notes stay untouched"

    before, after = zipfile.ZipFile(io.BytesIO(original)), zipfile.ZipFile(io.BytesIO(filled))
    changed = [n for n in before.namelist() if before.read(n) != after.read(n)]
    assert changed == ["xl/worksheets/sheet1.xml"]
    # The stored original is untouched.
    key = storage.questionnaire_key(ACME_TENANT_ID, qid, "original.xlsx")
    assert await drafting_blobs.get(key) == original


async def test_draft_export_needs_signoff_off(
    drafting_client: httpx.AsyncClient, drafting_blobs: LocalBlobStore
) -> None:
    qid = await make_questionnaire(status="in_review")
    res = await _export(drafting_client, qid, include_unapproved=True)
    assert res.status_code == 409
    assert "sign-off" in res.json()["detail"]
    assert (
        await drafting_client.post(
            f"/api/v1/questionnaires/{qid}/exports", headers=auth("lucas"), json={}
        )
    ).status_code == 403


async def test_csv_questionnaires_export_as_csv(
    drafting_client: httpx.AsyncClient, drafting_blobs: LocalBlobStore
) -> None:
    key = f"tenants/{ACME_TENANT_ID}/questionnaires/x/original.csv"
    await drafting_blobs.put(
        key,
        b"ID,Question,Answer,Notes\r\nCEK-03.1,Is customer data encrypted at rest?,,\r\n",
        content_type="text/csv",
    )
    qid = await make_questionnaire(
        questions=[("CEK-03.1", "Is customer data encrypted at rest?")], blob_key=key, fmt="csv"
    )
    async with db.tenant_session(ACME_TENANT_ID) as session, session.begin():
        await session.execute(
            text("UPDATE questions SET locator = :loc WHERE questionnaire_id = :q"),
            {
                "loc": '{"sheet": "S", "row": 2, "answer_cell": "C2", "narrative_cell": "D2"}',
                "q": qid,
            },
        )
    run = await run_all(drafting_client, qid)
    assert run["total"] == 1
    [q] = await questions(qid)
    await drafting_client.post(
        f"/api/v1/questions/{q.id}/review",
        headers=auth("lucas"),
        json={"action": "approve", "expected_version": 1},
    )
    export_id = (await _export(drafting_client, qid)).json()["id"]
    await exporting.run_export(drafting_blobs, ACME_TENANT_ID, uuid.UUID(export_id))
    res = await drafting_client.get(f"/api/v1/exports/{export_id}/download", headers=auth("ana"))
    lines = res.content.decode().split("\r\n")
    assert lines[1].startswith("CEK-03.1,Is customer data encrypted at rest?,Yes,")
    assert res.headers["content-type"].startswith("text/csv")
