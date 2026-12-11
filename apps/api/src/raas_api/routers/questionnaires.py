"""
Questionnaires: upload, list, inspect, confirm the column mapping, list questions, delete.

Flow: `POST` stores the file and enqueues `questionnaire.analyze` (file-worker), which parses
it into a grid and proposes a mapping (`mapping_review`). The user checks the proposal against
a preview of the sheets and confirms or edits it with `PUT .../structure`; that creates the
questions (`ready`). The API reads only the worker-produced grid, never the raw file.

Every member can see the tenant's questionnaires; admins, knowledge managers and editors can
create, re-map and delete them.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime
from pathlib import PurePath
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from raas_api.deps import ContextDep, SessionDep, require_roles
from raas_api.problems import Problem
from raas_core import audit, storage
from raas_core.jobs import Queue, enqueue
from raas_core.models import Answer, Question, Questionnaire
from raas_core.questionnaires.events import emit
from raas_core.questionnaires.grid import Grid
from raas_core.questionnaires.structure import (
    QuestionnaireStructure,
    StructureError,
    extract,
    sheet_summaries,
)
from raas_core.settings import get_settings
from raas_core.tenancy import Classification, Role, TenantContext

router = APIRouter(prefix="/api/v1/questionnaires", tags=["questionnaires"])

EditorDep = Annotated[
    TenantContext, Depends(require_roles(Role.ADMIN, Role.KNOWLEDGE_MANAGER, Role.EDITOR))
]
DisclosureName = Literal["public", "nda", "internal"]
ANALYZE_TASK = "questionnaire.analyze"
GRID_NAME = "grid.json.gz"
READ_SIZE = 1024 * 1024
TYPES: dict[str, tuple[str, str, bytes | None]] = {
    ".xlsx": ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", b"PK"),
    ".csv": ("csv", "text/csv", None),
}
# Mapping can change until a run starts; afterwards the questions carry answers.
REMAPPABLE = frozenset({"mapping_review", "ready"})
BUSY = frozenset({"running"})


class Totals(BaseModel):
    questions: int = 0
    pending: int = 0
    in_progress: int = 0
    ready: int = 0
    needs_review: int = 0
    approved: int = 0
    rejected: int = 0
    skipped: int = 0
    failed: int = 0


class QuestionnaireOut(BaseModel):
    id: uuid.UUID
    name: str
    customer: str
    deal_ref: str | None
    due_date: date | None
    disclosure_level: DisclosureName
    format: str
    filename: str
    size_bytes: int
    status: str
    template: str | None
    structure_confirmed: bool
    question_count: int
    totals: Totals
    error: str | None
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class AnswerSummary(BaseModel):
    version: int
    source: str
    short_value: str | None
    answer_text: str
    confidence: float | None
    flags: list[str]
    citations: int
    valid_citations: int


def summary(a: Answer | None) -> AnswerSummary | None:
    if a is None:
        return None
    return AnswerSummary(
        version=a.version,
        source=a.source,
        short_value=a.short_value,
        answer_text=a.answer_text,
        confidence=float(a.confidence) if a.confidence is not None else None,
        flags=list(a.flags),
        citations=len(a.citations),
        valid_citations=sum(1 for c in a.citations if c.get("valid")),
    )


class QuestionOut(BaseModel):
    id: uuid.UUID
    ordinal: int
    ref: str
    section: str | None
    text: str
    answer_format: dict[str, Any]
    locator: dict[str, Any]
    topic: str | None
    status: str
    confidence: float | None
    answer_version: int
    error: str | None = None
    answer: AnswerSummary | None = None


class StructureOut(BaseModel):
    status: str
    confirmed: bool
    structure: QuestionnaireStructure | None
    sheets: list[dict[str, Any]]


class MappingResult(BaseModel):
    question_count: int
    preview: list[QuestionOut]


def _disclosure(level: int) -> DisclosureName:
    return Classification(level).name.lower()  # type: ignore[return-value]


async def _totals(session: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, Totals]:
    totals = {i: Totals() for i in ids}
    if not ids:
        return totals
    rows = await session.execute(
        select(Question.questionnaire_id, Question.status, func.count())
        .where(Question.questionnaire_id.in_(ids))
        .group_by(Question.questionnaire_id, Question.status)
    )
    for qid, status, count in rows:
        t = totals[qid]
        t.questions += count
        key = "in_progress" if status in ("queued", "drafting") else status
        setattr(t, key, getattr(t, key) + count)
    return totals


def _out(q: Questionnaire, totals: Totals) -> QuestionnaireOut:
    return QuestionnaireOut(
        id=q.id,
        name=q.name,
        customer=q.customer,
        deal_ref=q.deal_ref,
        due_date=q.due_date,
        disclosure_level=_disclosure(q.disclosure_level),
        format=q.format,
        filename=q.filename,
        size_bytes=q.size_bytes,
        status=q.status,
        template=q.template,
        structure_confirmed=q.structure_confirmed,
        question_count=q.question_count,
        totals=totals,
        error=q.error,
        created_by=q.created_by,
        created_at=q.created_at,
        updated_at=q.updated_at,
    )


def question_out(q: Question, answer: Answer | None = None) -> QuestionOut:
    return QuestionOut(
        id=q.id,
        ordinal=q.ordinal,
        ref=q.ref,
        section=q.section,
        text=q.text,
        answer_format=q.answer_format,
        locator=q.locator,
        topic=q.topic,
        status=q.status,
        confidence=float(q.confidence) if q.confidence is not None else None,
        answer_version=q.answer_version,
        error=q.error,
        answer=summary(answer),
    )


async def get_questionnaire(
    session: AsyncSession, questionnaire_id: uuid.UUID, *, lock: bool = False
) -> Questionnaire:
    query = select(Questionnaire).where(Questionnaire.id == questionnaire_id)
    if lock:
        query = query.with_for_update()
    q = (await session.execute(query)).scalar_one_or_none()
    if q is None:
        raise Problem(404, "Questionnaire not found")
    return q


def _sniff(filename: str, head: bytes) -> tuple[str, str]:
    ext = PurePath(filename).suffix.lower()
    if ext not in TYPES:
        raise Problem(415, f"Unsupported file type {ext or '(none)'}; upload .xlsx or .csv")
    fmt, mime, magic = TYPES[ext]
    if magic is not None and not head.startswith(magic):
        raise Problem(415, f"File content does not match its {ext} extension")
    if magic is None and b"\x00" in head:
        raise Problem(415, "CSV files must not contain binary content")
    return fmt, mime


async def load_grid(q: Questionnaire) -> Grid:
    key = storage.questionnaire_key(q.tenant_id, q.id, GRID_NAME)
    try:
        return Grid.loads(await storage.blob_store().get(key))
    except storage.BlobNotFoundError as exc:
        raise Problem(409, "The file has not been analysed yet", title="Conflict") from exc


@router.post("", response_model=QuestionnaireOut, status_code=201)
async def upload_questionnaire(
    request: Request,
    session: SessionDep,
    ctx: EditorDep,
    file: Annotated[UploadFile, File()],
    customer: Annotated[str, Form(min_length=1, max_length=200)],
    disclosure_level: Annotated[DisclosureName, Form()] = "nda",
    name: Annotated[str | None, Form(max_length=300)] = None,
    deal_ref: Annotated[str | None, Form(max_length=100)] = None,
    due_date: Annotated[date | None, Form()] = None,
) -> QuestionnaireOut:
    filename = PurePath(file.filename or "").name
    if not filename:
        raise Problem(422, "The upload has no file name", title="Unprocessable Content")
    head = await file.read(READ_SIZE)
    fmt, mime = _sniff(filename, head)

    async def body() -> AsyncIterator[bytes]:
        yield head
        while chunk := await file.read(READ_SIZE):
            yield chunk

    qid = uuid.uuid4()
    store = storage.blob_store()
    key = storage.questionnaire_key(
        ctx.tenant_id, qid, f"original{PurePath(filename).suffix.lower()}"
    )
    limit = get_settings().max_questionnaire_bytes
    try:
        stored = await store.put_stream(key, body(), content_type=mime, max_bytes=limit)
    except storage.BlobTooLargeError as exc:
        raise Problem(
            413, f"Questionnaires may be at most {exc.limit // (1024 * 1024)} MB"
        ) from exc
    try:
        q = Questionnaire(
            id=qid,
            tenant_id=ctx.tenant_id,
            name=name or PurePath(filename).stem,
            customer=customer.strip(),
            deal_ref=deal_ref,
            due_date=due_date,
            disclosure_level=int(Classification.parse(disclosure_level)),
            format=fmt,
            filename=filename,
            mime=mime,
            size_bytes=stored.size,
            sha256=stored.sha256,
            blob_key=key,
            owner_id=ctx.user_id,
            created_by=ctx.user_id,
        )
        session.add(q)
        await session.flush()
        await audit.record(
            session,
            ctx,
            "questionnaire.uploaded",
            target_type="questionnaire",
            target_id=str(qid),
            ip=request.client.host if request.client else None,
            meta={"filename": filename, "size": stored.size, "disclosure": disclosure_level},
        )
        emit(session, ctx.tenant_id, qid, "uploaded", {"filename": filename})
        await enqueue(
            session,
            ANALYZE_TASK,
            queue=Queue.INGEST,
            tenant_id=ctx.tenant_id,
            args={"questionnaire_id": str(qid)},
            queueing_lock=f"analyze:{qid}",
        )
        await session.commit()
    except BaseException:
        await session.rollback()
        await store.delete_prefix(storage.questionnaire_prefix(ctx.tenant_id, qid))
        raise
    await session.refresh(q)
    return _out(q, Totals())


@router.get("", response_model=list[QuestionnaireOut])
async def list_questionnaires(ctx: ContextDep, session: SessionDep) -> list[QuestionnaireOut]:
    rows = list(
        (
            await session.execute(
                select(Questionnaire)
                .order_by(Questionnaire.created_at.desc(), Questionnaire.id.desc())
                .limit(200)
            )
        ).scalars()
    )
    totals = await _totals(session, [q.id for q in rows])
    return [_out(q, totals[q.id]) for q in rows]


@router.get("/{questionnaire_id}", response_model=QuestionnaireOut)
async def read_questionnaire(
    questionnaire_id: uuid.UUID, ctx: ContextDep, session: SessionDep
) -> QuestionnaireOut:
    q = await get_questionnaire(session, questionnaire_id)
    return _out(q, (await _totals(session, [q.id]))[q.id])


@router.get("/{questionnaire_id}/structure", response_model=StructureOut)
async def read_structure(
    questionnaire_id: uuid.UUID, ctx: ContextDep, session: SessionDep
) -> StructureOut:
    q = await get_questionnaire(session, questionnaire_id)
    if q.status in ("uploaded", "analyzing"):
        return StructureOut(status=q.status, confirmed=False, structure=None, sheets=[])
    if q.status == "failed" and q.question_count == 0:
        raise Problem(409, q.error or "Analysis failed", title="Conflict")
    grid = await load_grid(q)
    return StructureOut(
        status=q.status,
        confirmed=q.structure_confirmed,
        structure=QuestionnaireStructure.model_validate(q.structure) if q.structure else None,
        sheets=sheet_summaries(grid),
    )


@router.put("/{questionnaire_id}/structure", response_model=MappingResult)
async def confirm_structure(
    questionnaire_id: uuid.UUID,
    body: QuestionnaireStructure,
    request: Request,
    session: SessionDep,
    ctx: EditorDep,
) -> MappingResult:
    q = await get_questionnaire(session, questionnaire_id, lock=True)
    if q.status not in REMAPPABLE:
        raise Problem(
            409,
            f"The mapping cannot change while the questionnaire is {q.status}",
            title="Conflict",
        )
    grid = await load_grid(q)
    try:
        extracted = extract(grid, body)
    except StructureError as exc:
        raise Problem(422, str(exc), title="Mapping does not fit the file") from exc

    await session.execute(delete(Question).where(Question.questionnaire_id == q.id))
    rows = [
        Question(
            tenant_id=ctx.tenant_id,
            questionnaire_id=q.id,
            ordinal=i,
            ref=item.ref,
            section=item.section,
            text=item.text,
            locator=item.locator.model_dump(mode="json"),
            answer_format=item.answer_format.model_dump(mode="json"),
        )
        for i, item in enumerate(extracted, start=1)
    ]
    session.add_all(rows)
    stored = body.model_dump(mode="json")
    q.structure = stored
    q.template = body.template
    q.structure_confirmed = True
    q.question_count = len(rows)
    q.status = "ready"
    q.error = None
    await audit.record(
        session,
        ctx,
        "questionnaire.mapped",
        target_type="questionnaire",
        target_id=str(q.id),
        ip=request.client.host if request.client else None,
        meta={"questions": len(rows), "template": body.template},
    )
    emit(session, ctx.tenant_id, q.id, "mapped", {"questions": len(rows)})
    await session.commit()
    return MappingResult(question_count=len(rows), preview=[question_out(r) for r in rows[:20]])


@router.get("/{questionnaire_id}/questions", response_model=list[QuestionOut])
async def list_questions(
    questionnaire_id: uuid.UUID,
    ctx: ContextDep,
    session: SessionDep,
    status: str | None = None,
) -> list[QuestionOut]:
    await get_questionnaire(session, questionnaire_id)
    query = (
        select(Question, Answer)
        .outerjoin(
            Answer,
            (Answer.question_id == Question.id) & (Answer.version == Question.answer_version),
        )
        .where(Question.questionnaire_id == questionnaire_id)
    )
    if status:
        query = query.where(Question.status == status)
    rows = await session.execute(query.order_by(Question.ordinal))
    return [question_out(q, a) for q, a in rows]


@router.delete("/{questionnaire_id}", status_code=204)
async def delete_questionnaire(
    questionnaire_id: uuid.UUID, request: Request, session: SessionDep, ctx: EditorDep
) -> None:
    q = await get_questionnaire(session, questionnaire_id, lock=True)
    if q.status in BUSY:
        raise Problem(409, "Stop the running drafting pass first", title="Conflict")
    await audit.record(
        session,
        ctx,
        "questionnaire.deleted",
        target_type="questionnaire",
        target_id=str(q.id),
        ip=request.client.host if request.client else None,
        meta={"name": q.name, "sha256": q.sha256},
    )
    await session.delete(q)
    await session.commit()
    await storage.blob_store().delete_prefix(storage.questionnaire_prefix(ctx.tenant_id, q.id))
