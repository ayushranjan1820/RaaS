"""Exports: fill the original questionnaire file with approved answers, then download it."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select

from raas_api.deps import ContextDep, SessionDep, require_roles
from raas_api.problems import Problem
from raas_api.routers.questionnaires import get_questionnaire
from raas_core import audit, storage
from raas_core.models import Export, Tenant
from raas_core.questionnaires import export as exporting
from raas_core.tenancy import Role, TenantContext

router = APIRouter(prefix="/api/v1", tags=["exports"])

EditorDep = Annotated[
    TenantContext, Depends(require_roles(Role.ADMIN, Role.KNOWLEDGE_MANAGER, Role.EDITOR))
]
MIME = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
}


class ExportIn(BaseModel):
    include_unapproved: bool = False


class ExportOut(BaseModel):
    id: uuid.UUID
    questionnaire_id: uuid.UUID
    status: str
    include_unapproved: bool
    filename: str
    size_bytes: int | None
    sha256: str | None
    cells_written: int
    skipped: list[dict[str, Any]]
    error: str | None
    created_by: uuid.UUID | None
    created_at: datetime
    finished_at: datetime | None


def _out(e: Export) -> ExportOut:
    return ExportOut(
        id=e.id,
        questionnaire_id=e.questionnaire_id,
        status=e.status,
        include_unapproved=e.include_unapproved,
        filename=e.filename,
        size_bytes=e.size_bytes,
        sha256=e.sha256,
        cells_written=e.cells_written,
        skipped=e.skipped,
        error=e.error,
        created_by=e.created_by,
        created_at=e.created_at,
        finished_at=e.finished_at,
    )


@router.post(
    "/questionnaires/{questionnaire_id}/exports", response_model=ExportOut, status_code=202
)
async def create_export(
    questionnaire_id: uuid.UUID,
    body: ExportIn,
    request: Request,
    session: SessionDep,
    ctx: EditorDep,
) -> ExportOut:
    q = await get_questionnaire(session, questionnaire_id, lock=True)
    tenant = await session.get(Tenant, ctx.tenant_id)
    try:
        export = await exporting.start_export(
            session,
            q,
            tenant_settings_raw=tenant.settings if tenant else None,
            created_by=ctx.user_id,
            include_unapproved=body.include_unapproved,
        )
    except exporting.ExportNotAllowedError as exc:
        raise Problem(409, str(exc), title="Export not allowed") from exc
    await audit.record(
        session,
        ctx,
        "questionnaire.export_requested",
        target_type="questionnaire",
        target_id=str(q.id),
        ip=request.client.host if request.client else None,
        meta={"export_id": str(export.id), "include_unapproved": body.include_unapproved},
    )
    await session.commit()
    await session.refresh(export)
    return _out(export)


@router.get("/questionnaires/{questionnaire_id}/exports", response_model=list[ExportOut])
async def list_exports(
    questionnaire_id: uuid.UUID, ctx: ContextDep, session: SessionDep
) -> list[ExportOut]:
    await get_questionnaire(session, questionnaire_id)
    rows = (
        await session.execute(
            select(Export)
            .where(Export.questionnaire_id == questionnaire_id)
            .order_by(Export.created_at.desc())
            .limit(50)
        )
    ).scalars()
    return [_out(e) for e in rows]


async def _get(session: SessionDep, export_id: uuid.UUID) -> Export:
    export = await session.get(Export, export_id)
    if export is None:
        raise Problem(404, "Export not found")
    return export


@router.get("/exports/{export_id}", response_model=ExportOut)
async def read_export(export_id: uuid.UUID, ctx: ContextDep, session: SessionDep) -> ExportOut:
    return _out(await _get(session, export_id))


@router.get("/exports/{export_id}/download")
async def download_export(
    export_id: uuid.UUID, request: Request, ctx: ContextDep, session: SessionDep
) -> Response:
    export = await _get(session, export_id)
    if export.status != "ready" or not export.blob_key:
        raise Problem(409, f"The export is {export.status}", title="Not ready")
    data = await storage.blob_store().get(export.blob_key)
    await audit.record(
        session,
        ctx,
        "questionnaire.export_downloaded",
        target_type="questionnaire",
        target_id=str(export.questionnaire_id),
        ip=request.client.host if request.client else None,
        meta={"export_id": str(export.id), "sha256": export.sha256},
    )
    await session.commit()
    fmt = "csv" if export.filename.lower().endswith(".csv") else "xlsx"
    safe = export.filename.replace('"', "")
    return Response(
        data,
        media_type=MIME[fmt],
        headers={
            "Content-Disposition": f'attachment; filename="{safe}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )
