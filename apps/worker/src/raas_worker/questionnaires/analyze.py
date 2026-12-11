"""
`questionnaire.analyze`: scan the uploaded file, parse it into the grid, store the grid and
propose a mapping. Status moves `uploaded → analyzing → mapping_review` (or `failed`).

The user always confirms the mapping before questions are created; this job only proposes.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import select

from raas_core.db import tenant_session
from raas_core.models import Questionnaire
from raas_core.questionnaires.events import emit
from raas_core.questionnaires.grid import Grid
from raas_core.questionnaires.structure import detect
from raas_core.storage import BlobStore, questionnaire_key
from raas_worker.ingest.scanning import MalwareScanner
from raas_worker.questionnaires.parsing import ParseError, parse_csv, parse_xlsx

log = logging.getLogger(__name__)

GRID_NAME = "grid.json.gz"


class AnalyzeError(Exception):
    """Deterministic failure: the questionnaire is marked failed and the job is not retried."""


async def _set_status(
    tenant_id: uuid.UUID, questionnaire_id: uuid.UUID, status: str, error: str | None = None
) -> Questionnaire | None:
    async with tenant_session(tenant_id) as session, session.begin():
        q = (
            await session.execute(
                select(Questionnaire).where(Questionnaire.id == questionnaire_id).with_for_update()
            )
        ).scalar_one_or_none()
        if q is None:
            return None
        q.status = status
        q.error = error[:500] if error else None
        if status == "failed":
            emit(session, tenant_id, questionnaire_id, "analysis_failed", {"error": q.error})
        return q


async def mark_failed(tenant_id: uuid.UUID, questionnaire_id: uuid.UUID, error: str) -> None:
    await _set_status(tenant_id, questionnaire_id, "failed", error)


async def analyze(
    store: BlobStore,
    scanner: MalwareScanner,
    tenant_id: uuid.UUID,
    questionnaire_id: uuid.UUID,
) -> str:
    q = await _set_status(tenant_id, questionnaire_id, "analyzing")
    if q is None:
        return "missing"
    data = await store.get(q.blob_key)
    verdict = await scanner.scan(q.blob_key, data)
    if not verdict.clean:
        raise AnalyzeError(f"Malware detected: {verdict.detail}")
    try:
        grid: Grid = parse_xlsx(data) if q.format == "xlsx" else parse_csv(data, q.name[:60])
    except ParseError as exc:
        raise AnalyzeError(str(exc)) from exc
    await store.put(
        questionnaire_key(tenant_id, questionnaire_id, GRID_NAME),
        grid.dumps(),
        content_type="application/gzip",
    )
    proposal = detect(grid)

    async with tenant_session(tenant_id) as session, session.begin():
        row = (
            await session.execute(
                select(Questionnaire).where(Questionnaire.id == questionnaire_id).with_for_update()
            )
        ).scalar_one_or_none()
        if row is None or row.status != "analyzing":
            return "skipped"
        row.status = "mapping_review"
        row.structure = proposal.model_dump(mode="json") if proposal else None
        row.template = proposal.template if proposal else None
        row.structure_confirmed = False
        row.meta = {
            **row.meta,
            "sheets": [
                {"name": s.name, "rows": s.max_row, "cols": s.max_col, "truncated": s.truncated}
                for s in grid.sheets
            ],
        }
        emit(
            session,
            tenant_id,
            questionnaire_id,
            "analyzed",
            {
                "template": row.template,
                "confidence": proposal.confidence if proposal else 0,
                "sheets": len(grid.sheets),
            },
        )
    log.info(
        "questionnaire=%s analyzed template=%s",
        questionnaire_id,
        proposal.template if proposal else None,
    )
    return "mapping_review"
