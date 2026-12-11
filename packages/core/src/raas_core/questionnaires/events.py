"""Append-only progress feed for a questionnaire (read by the SSE endpoint, Phase 2.4)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from raas_core.models import RunEvent


def emit(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    questionnaire_id: uuid.UUID,
    type_: str,
    payload: dict[str, Any] | None = None,
    *,
    run_id: uuid.UUID | None = None,
) -> None:
    """Add an event in the caller's transaction, so it commits with the change it reports."""
    session.add(
        RunEvent(
            tenant_id=tenant_id,
            questionnaire_id=questionnaire_id,
            run_id=run_id,
            type=type_,
            payload=payload or {},
        )
    )
