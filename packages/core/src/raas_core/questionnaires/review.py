"""
Human review of drafted answers: approve, edit, reject or skip, under an optimistic version guard.

Every action names the answer version the reviewer saw (`expected_version`). It applies only if
the question is still on that version, so a double click, a Slack retry or a reviewer working
from a stale screen gets a conflict instead of approving an answer they never read. Questions
being drafted cannot be reviewed.

An edit writes a new answer version (`source="human"`) and approves it. Review tasks for the
question are resolved (current version) or superseded (older versions) in the same transaction.
Slack review cards of resolved tasks are re-rendered (`raas_core.review_cards`).
Approving (or editing) an answer also writes it back to the answer library for reuse, with the
access inherited from its sources (`raas_core.library`).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from raas_core import review_cards
from raas_core.answering.formats import AnswerFormat
from raas_core.library import mark_stale, write_back
from raas_core.models import Answer, Question, Questionnaire, ReviewTask
from raas_core.questionnaires.events import emit

Action = Literal["approve", "edit", "reject", "skip"]

DONE = frozenset({"approved", "skipped"})
IN_FLIGHT = frozenset({"queued", "drafting"})
ALLOWED: dict[Action, frozenset[str]] = {
    "approve": frozenset({"ready", "needs_review"}),
    "edit": frozenset({"pending", "failed", "ready", "needs_review", "rejected", "approved"}),
    "reject": frozenset({"ready", "needs_review", "approved"}),
    "skip": frozenset({"pending", "failed", "ready", "needs_review", "rejected", "approved"}),
}
STATUS_AFTER: dict[Action, str] = {
    "approve": "approved",
    "edit": "approved",
    "reject": "rejected",
    "skip": "skipped",
}


class ReviewError(Exception):
    def __init__(self, detail: str, *, conflict: bool = False) -> None:
        super().__init__(detail)
        self.detail = detail
        self.conflict = conflict


@dataclass(frozen=True, slots=True)
class Edit:
    answer_text: str
    short_value: str | None = None
    keep_citations: bool = True


@dataclass(frozen=True, slots=True)
class Reviewed:
    question: Question
    answer: Answer | None
    status: str


async def _current_answer(session: AsyncSession, q: Question) -> Answer | None:
    if q.answer_version == 0:
        return None
    return (
        await session.execute(
            select(Answer).where(Answer.question_id == q.id, Answer.version == q.answer_version)
        )
    ).scalar_one_or_none()


async def _resolve_tasks(
    session: AsyncSession, q: Question, action: Action, user_id: uuid.UUID | None, note: str | None
) -> None:
    now = datetime.now(UTC)
    tasks = (
        await session.execute(
            select(ReviewTask)
            .where(ReviewTask.question_id == q.id, ReviewTask.status == "open")
            .with_for_update()
        )
    ).scalars()
    carded: list[uuid.UUID] = []
    for task in tasks:
        if task.slack_message:
            carded.append(task.id)
        current = task.answer_version == q.answer_version or (
            action == "edit" and task.answer_version == q.answer_version - 1
        )
        task.status = "resolved" if current else "superseded"
        task.resolution = action if current else None
        task.note = note
        task.resolved_by = user_id
        task.resolved_at = now
    # Cards already in Slack are updated to show the outcome (same transaction).
    await review_cards.schedule(session, q.tenant_id, carded)


async def sync_questionnaire_status(session: AsyncSession, questionnaire_id: uuid.UUID) -> str:
    """`completed` once every question is approved or skipped; back to `in_review` otherwise."""
    q = (
        await session.execute(
            select(Questionnaire).where(Questionnaire.id == questionnaire_id).with_for_update()
        )
    ).scalar_one()
    if q.status not in ("in_review", "completed", "exported"):
        return q.status
    open_count = (
        await session.execute(
            select(func.count())
            .select_from(Question)
            .where(Question.questionnaire_id == questionnaire_id, Question.status.not_in(DONE))
        )
    ).scalar_one()
    if open_count == 0 and q.status == "in_review":
        q.status = "completed"
        emit(session, q.tenant_id, q.id, "questionnaire_completed", {})
    elif open_count and q.status in ("completed", "exported"):
        q.status = "in_review"
    return q.status


async def review(
    session: AsyncSession,
    question_id: uuid.UUID,
    action: Action,
    *,
    expected_version: int,
    user_id: uuid.UUID | None,
    note: str | None = None,
    edit: Edit | None = None,
    sync: bool = True,
) -> Reviewed:
    """Apply one review action in the caller's transaction."""
    q = (
        await session.execute(select(Question).where(Question.id == question_id).with_for_update())
    ).scalar_one_or_none()
    if q is None:
        raise ReviewError("Question not found")
    if q.status in IN_FLIGHT:
        raise ReviewError(
            "The question is being drafted; review it when it finishes", conflict=True
        )
    if q.answer_version != expected_version:
        raise ReviewError(
            f"The answer changed (now version {q.answer_version}, you reviewed "
            f"version {expected_version}); reload and review again",
            conflict=True,
        )
    if q.status not in ALLOWED[action]:
        raise ReviewError(f"Cannot {action} a question that is {q.status}", conflict=True)
    if action == "reject" and not (note and note.strip()):
        raise ReviewError("Say why the answer is rejected")

    current = await _current_answer(session, q)
    answer = current
    if action == "approve" and current is None:
        raise ReviewError("There is no answer to approve", conflict=True)
    if action == "edit":
        if edit is None or not edit.answer_text.strip():
            raise ReviewError("An edit needs the answer text")
        fmt = AnswerFormat.model_validate(q.answer_format)
        short = None
        if fmt.allowed_values:
            short = fmt.match(edit.short_value)
            if short is None:
                allowed = ", ".join(fmt.allowed_values)
                raise ReviewError(f"Choose one of the allowed values: {allowed}")
        elif edit.short_value:
            raise ReviewError("This question takes free text only")
        q.answer_version += 1
        keep = edit.keep_citations and current is not None
        answer = Answer(
            tenant_id=q.tenant_id,
            question_id=q.id,
            version=q.answer_version,
            source="human",
            short_value=short,
            answer_text=edit.answer_text.strip(),
            citations=list(current.citations) if keep and current else [],
            evidence=list(current.evidence) if keep and current else [],
            assumptions=[],
            flags=["human_edited"],
            insufficient_evidence=False,
            confidence=None,
            breakdown={},
            provenance={"edited_from": current.version if current else None, "note": note},
            created_by=user_id,
        )
        session.add(answer)
        q.confidence = None

    await _resolve_tasks(session, q, action, user_id, note)
    if action in ("approve", "edit") and answer is not None and not answer.insufficient_evidence:
        await write_back(session, q, answer, user_id=user_id)
    if action == "reject" and current is not None and current.source == "library":
        # A reviewer rejected a reused answer: stop reusing it until someone approves again.
        await mark_stale(session, current.provenance.get("library_id"))
    q.status = STATUS_AFTER[action]
    q.assignee_id = None
    emit(
        session,
        q.tenant_id,
        q.questionnaire_id,
        "question_reviewed",
        {
            "question_id": str(q.id),
            "ref": q.ref,
            "action": action,
            "status": q.status,
            "version": q.answer_version,
        },
    )
    if sync:
        await session.flush()
        await sync_questionnaire_status(session, q.questionnaire_id)
    return Reviewed(q, answer, q.status)
