"""
Live verification through the MCP gateway (the `verify_live` step of the answer graph).

For each question the worker:
1. picks at most two candidate checks by keyword match against the run's connector snapshot
   (deterministic: the model never chooses tools or arguments);
2. mints a short-lived run token naming only those connectors;
3. lists the tools the gateway exposes to that token and calls the candidates it can see.

Verification never fails a question. A gateway outage, a refused credential or a slow upstream
is recorded in provenance and the answer is drafted from the documents alone.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from raas_core import run_tokens
from raas_core.connectors import Evidence, candidate_tools
from raas_core.settings import Settings, get_settings

log = logging.getLogger(__name__)

QUESTION_HEADER = "x-raas-question-id"


@dataclass(frozen=True, slots=True)
class VerifyRequest:
    tenant_id: uuid.UUID
    run_id: uuid.UUID | None
    question_id: uuid.UUID | None
    question: str
    connectors: frozenset[str]


@dataclass(frozen=True, slots=True)
class VerifyResult:
    evidence: tuple[Evidence, ...] = ()
    tools: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    cached: tuple[str, ...] = field(default_factory=tuple)

    def provenance(self) -> dict[str, Any]:
        return {"tools": list(self.tools), "errors": list(self.errors), "cached": list(self.cached)}


class Verifier(Protocol):
    async def verify(self, request: VerifyRequest) -> VerifyResult: ...


class NoVerifier:
    async def verify(self, request: VerifyRequest) -> VerifyResult:
        return VerifyResult()


class GatewayVerifier:
    def __init__(self, settings: Settings | None = None, max_tools: int = 2) -> None:
        self.settings = settings or get_settings()
        self.max_tools = max_tools

    async def verify(self, request: VerifyRequest) -> VerifyResult:
        candidates = candidate_tools(request.question, set(request.connectors), self.max_tools)
        if not candidates:
            return VerifyResult()
        from fastmcp import Client
        from fastmcp.client.transports import StreamableHttpTransport

        token = run_tokens.mint(
            request.tenant_id,
            {c.connector for c in candidates},
            run_id=request.run_id,
            ttl_seconds=300,
            settings=self.settings,
        )
        headers = {QUESTION_HEADER: str(request.question_id)} if request.question_id else None
        transport = StreamableHttpTransport(
            self.settings.mcp_gateway_url, auth=token, headers=headers
        )
        evidence: list[Evidence] = []
        tools: list[str] = []
        cached: list[str] = []
        errors: list[str] = []
        timeout = self.settings.mcp_tool_timeout_seconds + 5
        try:
            async with Client(transport, timeout=timeout) as client:
                visible = {t.name for t in await client.list_tools()}
                for spec in candidates:
                    if spec.qualified not in visible:
                        continue
                    result = await client.call_tool(spec.qualified, {}, raise_on_error=False)
                    payload = result.structured_content or {}
                    if result.is_error or not payload:
                        errors.append(f"{spec.qualified}: {_text(result)}"[:300])
                        continue
                    tools.append(spec.qualified)
                    if payload.get("cached"):
                        cached.append(spec.qualified)
                    evidence.extend(Evidence.model_validate(e) for e in payload.get("evidence", []))
        except Exception as exc:  # the gateway is optional for drafting; never fail the question
            log.warning("live verification unavailable: %r", exc)
            errors.append(f"gateway unavailable: {type(exc).__name__}")
        return VerifyResult(tuple(evidence), tuple(tools), tuple(errors), tuple(cached))


def _text(result: Any) -> str:
    parts: Sequence[Any] = getattr(result, "content", None) or []
    return " ".join(str(getattr(p, "text", "")) for p in parts).strip() or "failed"


_verifier: Verifier | None = None


def verifier() -> Verifier:
    global _verifier
    if _verifier is None:
        _verifier = GatewayVerifier()
    return _verifier


def set_verifier(value: Verifier | None) -> None:
    global _verifier
    _verifier = value
