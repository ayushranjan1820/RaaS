"""
Questionnaires end to end against real Postgres: upload → (worker) analyze → structure proposal
→ confirm mapping → questions, plus validation, roles, failures, re-mapping, delete and RLS.
"""

from __future__ import annotations

import io
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import openpyxl
import pytest
from openpyxl.worksheet.datavalidation import DataValidation
from sqlalchemy import select, text

from raas_api.auth import mint_dev_token
from raas_api.main import create_app
from raas_api.seed import ACME_TENANT_ID, _seed, subject
from raas_core import db, storage
from raas_core.models import AuditEvent, Question, Questionnaire, RunEvent
from raas_core.storage import LocalBlobStore
from raas_worker.ingest.scanning import NoopScanner, ScanResult
from raas_worker.questionnaires import analyze as analyzing

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]

OTHER_TENANT = uuid.UUID("9b0f8a5e-3333-4c4c-8888-000000000003")
QUESTIONS = [
    ("A&A-01.1", "Are audit and assurance policies established, documented and maintained?"),
    ("CEK-03.1", "Is customer data encrypted at rest using industry-standard algorithms?"),
    ("IAM-14.1", "Is multi-factor authentication enforced for all privileged access?"),
]


def _caiq_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "CAIQv4.0.3"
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
    for ref, question in QUESTIONS:
        ws.append([ref, question])
    dv = DataValidation(type="list", formula1='"Yes,No,NA"')
    dv.add("C4:C6")
    ws.add_data_validation(dv)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


CSV = b"Question,Answer\nDo you encrypt backups?,\nDo you log admin access?,\n"


def _auth(sub: str, tenant: uuid.UUID = ACME_TENANT_ID) -> dict[str, str]:
    token = mint_dev_token(subject=sub, tenant_id=tenant, email=f"{sub}@example.test", name=sub)
    return {"Authorization": f"Bearer {token}"}


class _Infected:
    async def scan(self, key: str, data: bytes) -> ScanResult:
        return ScanResult(clean=False, detail="Eicar-Test-Signature")


@pytest.fixture
def blobs(tmp_path: Path) -> Iterator[LocalBlobStore]:
    store = LocalBlobStore(tmp_path / "blobs")
    storage.set_blob_store(store)
    yield store
    storage.set_blob_store(None)


@pytest.fixture
async def client(blobs: LocalBlobStore) -> AsyncIterator[httpx.AsyncClient]:
    async with db.tenant_session(ACME_TENANT_ID) as session:
        await _seed(session)
        await session.execute(text("DELETE FROM questionnaires"))
        await session.commit()
    async with db.unscoped_session() as session:
        await session.execute(text("DELETE FROM procrastinate_jobs"))
        await session.commit()
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def _upload(
    client: httpx.AsyncClient,
    *,
    who: str = "priya",
    name: str = "acme-caiq.xlsx",
    content: bytes | None = None,
    extra: dict[str, Any] | None = None,
) -> httpx.Response:
    data: dict[str, Any] = {"customer": "Globex", "disclosure_level": "nda"}
    data.update(extra or {})
    return await client.post(
        "/api/v1/questionnaires",
        headers=_auth(subject(who)),
        data=data,
        files={"file": (name, io.BytesIO(content or _caiq_xlsx()), "application/octet-stream")},
    )


async def _analyze(blobs: LocalBlobStore, qid: str, scanner: Any = None) -> str:
    try:
        return await analyzing.analyze(
            blobs, scanner or NoopScanner(), ACME_TENANT_ID, uuid.UUID(qid)
        )
    except analyzing.AnalyzeError as exc:
        await analyzing.mark_failed(ACME_TENANT_ID, uuid.UUID(qid), str(exc))
        return "failed"


async def _ready(client: httpx.AsyncClient, blobs: LocalBlobStore) -> dict[str, Any]:
    res = await _upload(client)
    assert res.status_code == 201, res.text
    q = res.json()
    assert await _analyze(blobs, q["id"]) == "mapping_review"
    return q


async def test_upload_stores_file_row_audit_event_and_job(
    client: httpx.AsyncClient, blobs: LocalBlobStore
) -> None:
    res = await _upload(client, extra={"deal_ref": "OPP-1", "due_date": "2027-01-15"})
    assert res.status_code == 201, res.text
    q = res.json()
    assert q["name"] == "acme-caiq"
    assert q["customer"] == "Globex"
    assert q["disclosure_level"] == "nda"
    assert q["format"] == "xlsx"
    assert q["status"] == "uploaded"
    assert q["due_date"] == "2027-01-15"
    assert q["totals"]["questions"] == 0

    key = storage.questionnaire_key(ACME_TENANT_ID, uuid.UUID(q["id"]), "original.xlsx")
    assert (await blobs.get(key)).startswith(b"PK")
    async with db.unscoped_session() as session:
        jobs = list(await session.execute(text("SELECT task_name, args FROM procrastinate_jobs")))
    assert [(j.task_name, j.args) for j in jobs] == [
        (
            "questionnaire.analyze",
            {"tenant_id": str(ACME_TENANT_ID), "questionnaire_id": q["id"]},
        )
    ]
    async with db.tenant_session(ACME_TENANT_ID) as session:
        actions = (
            await session.execute(select(AuditEvent.action).where(AuditEvent.target_id == q["id"]))
        ).scalars()
        assert list(actions) == ["questionnaire.uploaded"]
        events = (
            await session.execute(
                select(RunEvent.type).where(RunEvent.questionnaire_id == uuid.UUID(q["id"]))
            )
        ).scalars()
        assert list(events) == ["uploaded"]


@pytest.mark.parametrize(
    ("name", "content", "status"),
    [
        ("q.xlsm", b"PK\x03\x04", 415),
        ("q.xlsx", b"%PDF-1.7", 415),
        ("q.csv", b"a,b\x00c", 415),
        ("q.pdf", b"%PDF-1.7", 415),
    ],
)
async def test_upload_rejects_wrong_types(
    client: httpx.AsyncClient, name: str, content: bytes, status: int
) -> None:
    res = await _upload(client, name=name, content=content)
    assert res.status_code == status, res.text


async def test_upload_size_cap(
    client: httpx.AsyncClient, blobs: LocalBlobStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from raas_core.settings import get_settings

    monkeypatch.setattr(get_settings(), "max_questionnaire_bytes", 1024)
    res = await _upload(client, name="big.csv", content=b"Question\n" + b"x" * 4096)
    assert res.status_code == 413
    async with db.tenant_session(ACME_TENANT_ID) as session:
        assert (await session.execute(select(Questionnaire))).first() is None


async def test_viewers_and_reviewers_cannot_upload(client: httpx.AsyncClient) -> None:
    for who in ("ana", "lucas"):
        assert (await _upload(client, who=who)).status_code == 403


async def test_structure_is_pending_until_analyzed(client: httpx.AsyncClient) -> None:
    q = (await _upload(client)).json()
    res = await client.get(
        f"/api/v1/questionnaires/{q['id']}/structure", headers=_auth(subject("ana"))
    )
    assert res.status_code == 200
    assert res.json() == {"status": "uploaded", "confirmed": False, "structure": None, "sheets": []}


async def test_analyze_confirm_and_list_questions(
    client: httpx.AsyncClient, blobs: LocalBlobStore
) -> None:
    q = await _ready(client, blobs)
    headers = _auth(subject("priya"))
    res = await client.get(f"/api/v1/questionnaires/{q['id']}/structure", headers=headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "mapping_review"
    assert body["confirmed"] is False
    assert body["structure"]["template"] == "caiq_v4"
    [sheet] = body["sheets"]
    assert sheet["preview"][2][:2] == ["Question ID", "Question"]

    structure = body["structure"]
    res = await client.put(
        f"/api/v1/questionnaires/{q['id']}/structure", headers=headers, json=structure
    )
    assert res.status_code == 200, res.text
    mapped = res.json()
    assert mapped["question_count"] == 3
    first = mapped["preview"][0]
    assert first["ref"] == "A&A-01.1"
    assert first["answer_format"] == {"type": "yes_no", "allowed_values": ["Yes", "No", "NA"]}
    assert first["locator"]["answer_cell"] == "C4"
    assert first["status"] == "pending"

    res = await client.get(f"/api/v1/questionnaires/{q['id']}", headers=_auth(subject("ana")))
    detail = res.json()
    assert detail["status"] == "ready"
    assert detail["structure_confirmed"] is True
    assert detail["template"] == "caiq_v4"
    assert detail["totals"]["questions"] == 3
    assert detail["totals"]["pending"] == 3

    res = await client.get(f"/api/v1/questionnaires/{q['id']}/questions", headers=headers)
    assert [(x["ref"], x["text"]) for x in res.json()] == QUESTIONS

    listing = (await client.get("/api/v1/questionnaires", headers=headers)).json()
    assert [x["id"] for x in listing] == [q["id"]]


async def test_remapping_replaces_questions(
    client: httpx.AsyncClient, blobs: LocalBlobStore
) -> None:
    q = await _ready(client, blobs)
    headers = _auth(subject("priya"))
    structure = {
        "template": "manual",
        "sheets": [
            {
                "sheet": "CAIQv4.0.3",
                "first_row": 4,
                "last_row": 5,
                "question_col": "B",
                "id_col": "A",
                "narrative_col": "E",
            }
        ],
    }
    for expected in (2, 2):
        res = await client.put(
            f"/api/v1/questionnaires/{q['id']}/structure", headers=headers, json=structure
        )
        assert res.status_code == 200, res.text
        assert res.json()["question_count"] == expected
    async with db.tenant_session(ACME_TENANT_ID) as session:
        rows = (await session.execute(select(Question))).scalars().all()
    assert len(rows) == 2
    assert rows[0].answer_format == {"type": "free_text", "allowed_values": []}


async def test_bad_mappings_are_rejected(client: httpx.AsyncClient, blobs: LocalBlobStore) -> None:
    q = await _ready(client, blobs)
    url = f"/api/v1/questionnaires/{q['id']}/structure"
    headers = _auth(subject("priya"))
    wrong_sheet = {
        "sheets": [{"sheet": "Nope", "first_row": 2, "question_col": "A", "answer_col": "B"}]
    }
    res = await client.put(url, headers=headers, json=wrong_sheet)
    assert res.status_code == 422
    assert "no sheet named" in res.json()["detail"]
    same_cols = {
        "sheets": [{"sheet": "CAIQv4.0.3", "first_row": 4, "question_col": "B", "answer_col": "B"}]
    }
    assert (await client.put(url, headers=headers, json=same_cols)).status_code == 422
    assert (
        await client.put(url, headers=_auth(subject("lucas")), json=wrong_sheet)
    ).status_code == 403


async def test_mapping_is_locked_while_running(
    client: httpx.AsyncClient, blobs: LocalBlobStore
) -> None:
    q = await _ready(client, blobs)
    async with db.tenant_session(ACME_TENANT_ID) as session:
        row = await session.get(Questionnaire, uuid.UUID(q["id"]))
        assert row is not None
        row.status = "running"
        await session.commit()
    headers = _auth(subject("priya"))
    structure = (
        await client.get(f"/api/v1/questionnaires/{q['id']}/structure", headers=headers)
    ).json()["structure"]
    res = await client.put(
        f"/api/v1/questionnaires/{q['id']}/structure", headers=headers, json=structure
    )
    assert res.status_code == 409
    res = await client.delete(f"/api/v1/questionnaires/{q['id']}", headers=headers)
    assert res.status_code == 409


async def test_csv_flow(client: httpx.AsyncClient, blobs: LocalBlobStore) -> None:
    res = await _upload(client, name="vendor.csv", content=CSV)
    assert res.status_code == 201, res.text
    q = res.json()
    assert q["format"] == "csv"
    assert await _analyze(blobs, q["id"]) == "mapping_review"
    headers = _auth(subject("priya"))
    body = (await client.get(f"/api/v1/questionnaires/{q['id']}/structure", headers=headers)).json()
    assert body["structure"]["template"] == "generic"
    res = await client.put(
        f"/api/v1/questionnaires/{q['id']}/structure", headers=headers, json=body["structure"]
    )
    assert res.json()["question_count"] == 2


async def test_malware_and_corrupt_files_fail(
    client: httpx.AsyncClient, blobs: LocalBlobStore
) -> None:
    headers = _auth(subject("priya"))
    infected = (await _upload(client)).json()
    assert await _analyze(blobs, infected["id"], _Infected()) == "failed"
    corrupt = (await _upload(client, content=b"PK\x03\x04not-a-workbook")).json()
    assert await _analyze(blobs, corrupt["id"]) == "failed"

    for q, needle in ((infected, "Malware"), (corrupt, "not a valid")):
        detail = (await client.get(f"/api/v1/questionnaires/{q['id']}", headers=headers)).json()
        assert detail["status"] == "failed"
        assert needle in detail["error"]
        res = await client.get(f"/api/v1/questionnaires/{q['id']}/structure", headers=headers)
        assert res.status_code == 409


async def test_delete_removes_row_questions_and_blobs(
    client: httpx.AsyncClient, blobs: LocalBlobStore
) -> None:
    q = await _ready(client, blobs)
    headers = _auth(subject("priya"))
    structure = (
        await client.get(f"/api/v1/questionnaires/{q['id']}/structure", headers=headers)
    ).json()["structure"]
    await client.put(f"/api/v1/questionnaires/{q['id']}/structure", headers=headers, json=structure)
    assert (
        await client.delete(f"/api/v1/questionnaires/{q['id']}", headers=_auth(subject("ana")))
    ).status_code == 403
    res = await client.delete(f"/api/v1/questionnaires/{q['id']}", headers=headers)
    assert res.status_code == 204
    assert (
        await client.get(f"/api/v1/questionnaires/{q['id']}", headers=headers)
    ).status_code == 404
    prefix = storage.questionnaire_prefix(ACME_TENANT_ID, uuid.UUID(q["id"]))
    assert await blobs.delete_prefix(prefix) == 0
    async with db.tenant_session(ACME_TENANT_ID) as session:
        assert (await session.execute(select(Question))).first() is None


async def test_other_tenants_cannot_see_questionnaires(
    client: httpx.AsyncClient, blobs: LocalBlobStore
) -> None:
    await _ready(client, blobs)
    async with db.tenant_session(OTHER_TENANT) as session:
        assert (await session.execute(select(Questionnaire))).first() is None
        assert (await session.execute(select(RunEvent))).first() is None
