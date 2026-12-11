"""
Spend caps backed by `usage_ledger` (hard stops, not alerts).

`LedgerBudget` checks, before every model attempt, that what was already spent in its window
plus the attempt's worst case stays within `limit_usd`, and appends an `actual` row after it.
The window is a questionnaire run (`run_id`) or, for ad-hoc drafting, the tenant's spend since
a point in time (the playground's day).

Each check and record uses its own short transaction, so concurrent workers see each other's
spend; the check is not a lock, so N workers racing at the cap can overshoot it by at most N
attempts' worth. Runs bound that by reserving their estimate up front (`reserve`).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from raas_core.db import tenant_session
from raas_core.llm.client import BudgetExceededError, CallRecord
from raas_core.models import UsageLedger


class LedgerBudget:
    def __init__(
        self,
        tenant_id: uuid.UUID,
        limit_usd: Decimal,
        *,
        run_id: uuid.UUID | None = None,
        since: datetime | None = None,
        purpose: str = "run",
    ) -> None:
        if run_id is None and since is None:
            raise ValueError("a budget needs a run or a time window")
        self.tenant_id = tenant_id
        self.limit_usd = limit_usd
        self.run_id = run_id
        self.since = since
        self.purpose = purpose

    async def spent(self, session: AsyncSession) -> Decimal:
        query = select(func.coalesce(func.sum(UsageLedger.cost_usd), 0)).where(
            UsageLedger.kind == "actual"
        )
        if self.run_id is not None:
            query = query.where(UsageLedger.run_id == self.run_id)
        else:
            query = query.where(
                UsageLedger.created_at >= self.since,
                UsageLedger.meta["purpose"].astext == self.purpose,
            )
        return Decimal((await session.execute(query)).scalar_one())

    async def check(self, estimate_usd: Decimal) -> None:
        async with tenant_session(self.tenant_id) as session:
            spent = await self.spent(session)
        if spent + estimate_usd > self.limit_usd:
            raise BudgetExceededError(
                f"spend cap reached: {spent:.4f} spent + {estimate_usd:.4f} needed "
                f"> {self.limit_usd:.2f} USD"
            )

    async def record(self, call: CallRecord) -> None:
        a = call.attempt
        async with tenant_session(self.tenant_id) as session, session.begin():
            session.add(
                UsageLedger(
                    tenant_id=self.tenant_id,
                    run_id=self.run_id,
                    kind="actual",
                    model_alias=call.alias,
                    tokens_in=a.usage.input_tokens
                    + a.usage.cache_read_tokens
                    + a.usage.cache_write_tokens,
                    tokens_out=a.usage.output_tokens,
                    cost_usd=a.cost_usd,
                    meta={
                        "purpose": self.purpose,
                        "task": call.task,
                        "provider": a.provider,
                        "model": a.model,
                        "outcome": a.outcome.split(":", 1)[0],
                        "cache_read_tokens": a.usage.cache_read_tokens,
                        "latency_ms": a.latency_ms,
                    },
                )
            )


async def reserve(
    session: AsyncSession, tenant_id: uuid.UUID, run_id: uuid.UUID, amount_usd: Decimal
) -> None:
    """Record a run's up-front reservation in the caller's transaction."""
    session.add(
        UsageLedger(tenant_id=tenant_id, run_id=run_id, kind="reservation", cost_usd=amount_usd)
    )


async def release(
    session: AsyncSession, tenant_id: uuid.UUID, run_id: uuid.UUID, amount_usd: Decimal
) -> None:
    """Release what a finished run did not spend (caller's transaction)."""
    session.add(
        UsageLedger(tenant_id=tenant_id, run_id=run_id, kind="release", cost_usd=amount_usd)
    )
