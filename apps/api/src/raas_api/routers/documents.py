"""
Knowledge documents: upload, list, inspect, re-classify and delete.

Uploads stream through the API into blob storage (ADR-0013): the request body is copied in
4 MiB blocks while hashing and enforcing the size cap. The document row, its ACL, the audit
event and the ingest job are written in one transaction, so a job exists only for a committed
document. Who may see a document: admins and knowledge managers see all; everyone else sees
documents whose ACL contains `all` or one of their groups.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import json
import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime
from pathlib import PurePath
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Select, exists, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from raas_api.deps import ContextDep, SessionDep, require_roles
from raas_api.problems import Problem
from raas_core import audit, storage
from raas_core.jobs import AlreadyEnqueuedError, Queue, enqueue
from raas_core.models import DOCUMENT_KINDS, Document, DocumentAcl, Group, GroupMember
from raas_core.settings import get_settings
from raas_core.tenancy import Classification, Role, TenantContext

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])

CuratorDep = Annotated[TenantContext, Depends(require_roles(Role.ADMIN, Role.KNOWLEDGE_MANAGER))]
DocumentKind = Literal["soc2_report", "policy", "certificate", "architecture", "procedure", "other"]
ClassificationName = Literal["public", "nda", "internal", "restricted"]
assert set(DocumentKind.__args__) == set(DOCUMENT_KINDS)  # type: ignore[attr-defined]

# Extension → (MIME, magic-bytes check). The client's Content-Type is never trusted.
ALLOWED_TYPES: dict[str, tuple[str, bytes | None]] = {
    ".pdf": ("application/pdf", b"%PDF-"),
    ".docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        b"PK\x03\x04",
    ),
    ".md": ("text/markdown", None),
    ".txt": ("text/plain", None),
}
ALL = "all"
INGEST_TASK = "ingest.process_document"
DELETE_TASK = "ingest.delete_document"
SYNC_TASK = "ingest.sync_document_payload"
INDEXED = frozenset({"indexing", "indexed"})
READ_SIZE = 1024 * 1024


class DocumentOut(BaseModel):
    id: uuid.UUID
    title: str
    kind: DocumentKind
    filename: str
    mime: str
    size_bytes: int
    sha256: str
    classification: ClassificationName
    status: str
    version: int
    valid_until: date | None
    page_count: int | None
    chunk_count: int
    error: str | None
    acl_groups: list[str]
    created_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class DocumentPage(BaseModel):
    items: list[DocumentOut]
    next_cursor: str | None


class DocumentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=300)
    kind: DocumentKind | None = None
    classification: ClassificationName | None = None
    acl_groups: list[str] | None = Field(default=None, min_length=1)
    valid_until: date | None = None


def _out(doc: Document, acl: list[str]) -> DocumentOut:
    return DocumentOut(
        id=doc.id,
        title=doc.title,
        kind=doc.kind,
        filename=doc.filename,
        mime=doc.mime,
        size_bytes=doc.size_bytes,
        sha256=doc.sha256,
        classification=Classification(doc.classification).name.lower(),
        status=doc.status,
        version=doc.version,
        valid_until=doc.valid_until,
        page_count=doc.page_count,
        chunk_count=doc.chunk_count,
        error=doc.error,
        acl_groups=sorted(acl),
        created_by=doc.created_by,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


def visible_documents(ctx: TenantContext) -> Select[Document]:
    """Documents the caller may see (RLS already limits the query to the tenant)."""
    query = select(Document)
    if ctx.has_any(Role.ADMIN, Role.KNOWLEDGE_MANAGER):
        return query
    member_of = (
        select(Group.name)
        .join(GroupMember, GroupMember.group_id == Group.id)
        .where(GroupMember.user_id == ctx.user_id)
    )
    return query.where(
        exists().where(
            DocumentAcl.document_id == Document.id,
            or_(DocumentAcl.group_name == ALL, DocumentAcl.group_name.in_(member_of)),
        )
    )


async def _acl(session: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    rows = await session.execute(
        select(DocumentAcl.document_id, DocumentAcl.group_name).where(
            DocumentAcl.document_id.in_(ids)
        )
    )
    acl: dict[uuid.UUID, list[str]] = {i: [] for i in ids}
    for doc_id, group in rows:
        acl[doc_id].append(group)
    return acl


async def _getvisible_documents(
    session: AsyncSession, ctx: TenantContext, doc_id: uuid.UUID
) -> Document:
    doc = (
        await session.execute(visible_documents(ctx).where(Document.id == doc_id))
    ).scalar_one_or_none()
    if doc is None:
        raise Problem(404, "Document not found")
    return doc


async def _check_groups(session: AsyncSession, names: list[str]) -> list[str]:
    wanted = sorted(set(names))
    found = set((await session.execute(select(Group.name).where(Group.name.in_(wanted)))).scalars())
    missing = [n for n in wanted if n not in found]
    if missing:
        raise Problem(422, f"Unknown groups: {', '.join(missing)}", title="Unprocessable Content")
    return wanted


def _encode_cursor(doc: Document) -> str:
    raw = json.dumps([doc.created_at.isoformat(), str(doc.id)]).encode()
    return base64.urlsafe_b64encode(raw).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        created, doc_id = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        return datetime.fromisoformat(created), uuid.UUID(doc_id)
    except (ValueError, TypeError, binascii.Error) as exc:
        raise Problem(400, "Invalid cursor") from exc


def _sniff(filename: str, head: bytes) -> str:
    ext = PurePath(filename).suffix.lower()
    if ext not in ALLOWED_TYPES:
        raise Problem(
            415,
            f"Unsupported file type {ext or '(none)'}; allowed: {', '.join(ALLOWED_TYPES)}",
        )
    mime, magic = ALLOWED_TYPES[ext]
    if magic is not None and not head.startswith(magic):
        raise Problem(415, f"File content does not match its {ext} extension")
    if magic is None:
        if b"\x00" in head:
            raise Problem(415, "Text files must not contain binary content")
        try:
            head.decode("utf-8")
        except UnicodeDecodeError as exc:
            # A multi-byte character may straddle the sniff window; tolerate only that case.
            if exc.start < len(head) - 3:
                raise Problem(415, "Text files must be UTF-8") from exc
    return mime


@router.get("", response_model=DocumentPage)
async def list_documents(
    ctx: ContextDep,
    session: SessionDep,
    status: str | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> DocumentPage:
    query = visible_documents(ctx).where(Document.status != "deleting")
    if status:
        query = query.where(Document.status == status)
    if cursor:
        created, doc_id = _decode_cursor(cursor)
        query = query.where(tuple_(Document.created_at, Document.id) < (created, doc_id))
    query = query.order_by(Document.created_at.desc(), Document.id.desc()).limit(limit + 1)
    docs = list((await session.execute(query)).scalars())
    page, more = docs[:limit], len(docs) > limit
    acl = await _acl(session, [d.id for d in page])
    return DocumentPage(
        items=[_out(d, acl[d.id]) for d in page],
        next_cursor=_encode_cursor(page[-1]) if more and page else None,
    )


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(document_id: uuid.UUID, ctx: ContextDep, session: SessionDep) -> DocumentOut:
    doc = await _getvisible_documents(session, ctx, document_id)
    return _out(doc, (await _acl(session, [doc.id]))[doc.id])


@router.post("", response_model=DocumentOut, status_code=201)
async def upload_document(
    request: Request,
    session: SessionDep,
    ctx: CuratorDep,
    file: Annotated[UploadFile, File()],
    classification: Annotated[ClassificationName, Form()],
    acl_groups: Annotated[list[str], Form(min_length=1)],
    title: Annotated[str | None, Form(max_length=300)] = None,
    kind: Annotated[DocumentKind, Form()] = "other",
    valid_until: Annotated[date | None, Form()] = None,
) -> DocumentOut:
    settings = get_settings()
    filename = PurePath(file.filename or "").name
    if not filename:
        raise Problem(422, "The upload has no file name", title="Unprocessable Content")
    groups = await _check_groups(session, acl_groups)
    head = await file.read(READ_SIZE)
    mime = _sniff(filename, head)

    async def body() -> AsyncIterator[bytes]:
        yield head
        while chunk := await file.read(READ_SIZE):
            yield chunk

    doc_id = uuid.uuid4()
    store = storage.blob_store()
    key = storage.document_key(ctx.tenant_id, doc_id, 1, "original")
    try:
        stored = await store.put_stream(
            key, body(), content_type=mime, max_bytes=settings.max_upload_bytes
        )
    except storage.BlobTooLargeError as exc:
        raise Problem(413, f"Files may be at most {exc.limit // (1024 * 1024)} MB") from exc

    try:
        duplicate = (
            await session.execute(
                select(Document.id).where(
                    Document.sha256 == stored.sha256,
                    Document.status.not_in(("superseded", "deleting", "failed", "quarantined")),
                )
            )
        ).scalar_one_or_none()
        if duplicate is not None:
            raise Problem(
                409,
                "This file has already been uploaded",
                title="Conflict",
                document_id=str(duplicate),
            )
        doc = Document(
            id=doc_id,
            tenant_id=ctx.tenant_id,
            title=title or PurePath(filename).stem,
            kind=kind,
            filename=filename,
            mime=mime,
            size_bytes=stored.size,
            sha256=stored.sha256,
            blob_key=key,
            classification=int(Classification.parse(classification)),
            valid_until=valid_until,
            owner_id=ctx.user_id,
            created_by=ctx.user_id,
        )
        session.add(doc)
        await session.flush()
        session.add_all(
            DocumentAcl(tenant_id=ctx.tenant_id, document_id=doc_id, group_name=g) for g in groups
        )
        await audit.record(
            session,
            ctx,
            "document.uploaded",
            target_type="document",
            target_id=str(doc_id),
            ip=request.client.host if request.client else None,
            meta={"filename": filename, "size": stored.size, "classification": classification},
        )
        await enqueue(
            session,
            INGEST_TASK,
            queue=Queue.INGEST,
            tenant_id=ctx.tenant_id,
            args={"document_id": str(doc_id)},
            queueing_lock=f"ingest:{doc_id}",
        )
        await session.commit()
    except BaseException:
        await session.rollback()
        await store.delete_prefix(storage.document_prefix(ctx.tenant_id, doc_id))
        raise
    await session.refresh(doc)
    return _out(doc, groups)


@router.patch("/{document_id}", response_model=DocumentOut)
async def update_document(
    document_id: uuid.UUID,
    body: DocumentPatch,
    request: Request,
    session: SessionDep,
    ctx: CuratorDep,
) -> DocumentOut:
    doc = await _getvisible_documents(session, ctx, document_id)
    if doc.status == "deleting":
        raise Problem(409, "The document is being deleted", title="Conflict")
    changes = body.model_dump(exclude_unset=True)
    before_acl = (await _acl(session, [doc.id]))[doc.id]
    acl = before_acl
    if body.title is not None:
        doc.title = body.title
    if body.kind is not None:
        doc.kind = body.kind
    if "valid_until" in changes:
        doc.valid_until = body.valid_until
    if body.classification is not None:
        doc.classification = int(Classification.parse(body.classification))
    if body.acl_groups is not None:
        acl = await _check_groups(session, body.acl_groups)
        for row in (
            await session.execute(select(DocumentAcl).where(DocumentAcl.document_id == doc.id))
        ).scalars():
            await session.delete(row)
        await session.flush()
        session.add_all(
            DocumentAcl(tenant_id=ctx.tenant_id, document_id=doc.id, group_name=g) for g in acl
        )
    await audit.record(
        session,
        ctx,
        "document.updated",
        target_type="document",
        target_id=str(doc.id),
        ip=request.client.host if request.client else None,
        meta={"changes": {k: str(v) for k, v in changes.items()}, "acl_before": before_acl},
    )
    # Access-control fields are denormalised into the vector index: re-sync them whenever points
    # may exist or are being written (the pipeline also re-publishes them under a row lock).
    if {"classification", "acl_groups", "valid_until"} & changes.keys() and doc.status in INDEXED:
        # A sync job that is already waiting will read the latest values.
        with contextlib.suppress(AlreadyEnqueuedError):
            await enqueue(
                session,
                SYNC_TASK,
                queue=Queue.INGEST,
                tenant_id=ctx.tenant_id,
                args={"document_id": str(doc.id)},
                queueing_lock=f"sync:{doc.id}",
            )
    await session.commit()
    await session.refresh(doc)
    return _out(doc, acl)


@router.delete("/{document_id}", status_code=202)
async def delete_document(
    document_id: uuid.UUID, request: Request, session: SessionDep, ctx: CuratorDep
) -> dict[str, str]:
    doc = await _getvisible_documents(session, ctx, document_id)
    if doc.status != "deleting":
        doc.status = "deleting"
        await audit.record(
            session,
            ctx,
            "document.deleted",
            target_type="document",
            target_id=str(doc.id),
            ip=request.client.host if request.client else None,
            meta={"title": doc.title, "sha256": doc.sha256},
        )
        await enqueue(
            session,
            DELETE_TASK,
            queue=Queue.INGEST,
            tenant_id=ctx.tenant_id,
            args={"document_id": str(doc.id)},
            queueing_lock=f"delete:{doc.id}",
        )
        await session.commit()
    return {"status": "deleting"}
