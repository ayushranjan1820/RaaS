"""Read-only connector servers. Each maps tool name -> async handler returning Evidence."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from raas_core.connectors import Evidence
from raas_mcp.context import current

Handler = Callable[[dict[str, Any]], Awaitable[list[Evidence]]]


def evidence(tool: str, claim: str, value: Any, passing: bool | None, source_ref: str) -> Evidence:
    cred = current()
    return Evidence(
        claim=claim,
        value=value,
        passing=passing,
        source_ref=source_ref,
        checked_at=datetime.now(UTC),
        connector=cred.connector,
        tool=tool,
    )
