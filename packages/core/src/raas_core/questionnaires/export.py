"""
Export planning: which answer text goes into which cell, and when an export may start.

By default only approved answers are written and the questionnaire must be `completed` (every
question approved or skipped): human sign-off before anything leaves the building. A tenant that
turned `require_signoff` off may export drafts too (`include_unapproved`). Skipped questions
are left blank.

Cell rules, per question (locator from the confirmed mapping):
- a short value (Yes/No/dropdown) goes to the answer cell, and the narrative to the narrative
  cell when the mapping has one;
- a free-text answer goes to the answer cell, or to the narrative cell when there is no answer
  cell.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from raas_core.jobs import Queue, enqueue
from raas_core.models import Answer, Export, Question, Questionnaire
from raas_core.questionnaires.events import emit
from raas_core.questionnaires.runs import tenant_settings

EXPORT_TASK = "export.questionnaire"
EXPORTABLE = frozenset({"completed", "exported"})
DRAFT_EXPORTABLE = frozenset({"in_review", "completed", "exported"})
UNAPPROVED_OK = frozenset({"ready", "needs_review"})


class ExportNotAllowedError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class CellWrite:
    sheet: str
    cell: str
    value: str
    ref: str = ""


def cell_writes(q: Question, a: Answer) -> list[CellWrite]:
    loc: dict[str, Any] = q.locator
    sheet = str(loc.get("sheet", ""))
    answer_cell = loc.get("answer_cell")
    narrative_cell = loc.get("narrative_cell")
    text = a.answer_text.strip()
    writes: list[CellWrite] = []
    if a.short_value:
        if answer_cell:
            writes.append(CellWrite(sheet, answer_cell, a.short_value, q.ref))
            if narrative_cell and text:
                writes.append(CellWrite(sheet, narrative_cell, text, q.ref))
        elif narrative_cell:
            writes.append(CellWrite(sheet, narrative_cell, f"{a.short_value}. {text}", q.ref))
    elif text:
        target = answer_cell or narrative_cell
        if target:
            writes.append(CellWrite(sheet, target, text, q.ref))
    return writes


def plan(
    rows: Sequence[tuple[Question, Answer | None]], *, include_unapproved: bool
) -> tuple[list[CellWrite], list[dict[str, str]]]:
    writes: list[CellWrite] = []
    left_out: list[dict[str, str]] = []
    for q, a in rows:
        ok = q.status == "approved" or (include_unapproved and q.status in UNAPPROVED_OK)
        if q.status == "skipped":
            continue
        if not ok or a is None:
            left_out.append({"ref": q.ref, "cell": "", "reason": f"not exported ({q.status})"})
            continue
        writes.extend(cell_writes(q, a))
    return writes, left_out


async def load_rows(
    session: AsyncSession, questionnaire_id: uuid.UUID
) -> list[tuple[Question, Answer | None]]:
    rows = await session.execute(
        select(Question, Answer)
        .outerjoin(
            Answer,
            (Answer.question_id == Question.id) & (Answer.version == Question.answer_version),
        )
        .where(Question.questionnaire_id == questionnaire_id)
        .order_by(Question.ordinal)
    )
    return [(q, a) for q, a in rows]


def export_filename(q: Questionnaire) -> str:
    stem = PurePath(q.filename).stem or "questionnaire"
    suffix = PurePath(q.filename).suffix.lower() or f".{q.format}"
    return f"{stem}-answered{suffix}"[:255]


async def start_export(
    session: AsyncSession,
    q: Questionnaire,
    *,
    tenant_settings_raw: dict[str, Any] | None,
    created_by: uuid.UUID | None,
    include_unapproved: bool = False,
) -> Export:
    """Create the export row and enqueue the job in the caller's transaction."""
    if include_unapproved:
        if tenant_settings(tenant_settings_raw).get("require_signoff", True):
            raise ExportNotAllowedError(
                "This workspace requires human sign-off: approve or skip every question first"
            )
        if q.status not in DRAFT_EXPORTABLE:
            raise ExportNotAllowedError(f"Nothing to export while the questionnaire is {q.status}")
    elif q.status not in EXPORTABLE:
        raise ExportNotAllowedError(
            "Approve or skip every question before exporting "
            f"(the questionnaire is {q.status.replace('_', ' ')})"
        )
    export = Export(
        id=uuid.uuid4(),
        tenant_id=q.tenant_id,
        questionnaire_id=q.id,
        include_unapproved=include_unapproved,
        filename=export_filename(q),
        created_by=created_by,
    )
    session.add(export)
    await session.flush()
    await enqueue(
        session,
        EXPORT_TASK,
        queue=Queue.EXPORT,
        tenant_id=q.tenant_id,
        args={"export_id": str(export.id)},
        queueing_lock=f"export:{export.id}",
    )
    emit(session, q.tenant_id, q.id, "export_requested", {"export_id": str(export.id)})
    return export
