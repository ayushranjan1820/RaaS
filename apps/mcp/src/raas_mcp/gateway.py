"""
The gateway pipeline, independent of the MCP transport so it can be tested directly.

For every call:
1. The run token was verified by the transport; `claims` say which tenant, run and connectors.
2. The tool must exist, its connector must be in the token, connected and enabled, and the tool
   not switched off in the tenant's `disabled_tools` setting. Otherwise: `denied`.
3. A token bucket per (tenant, connector) limits the call rate: `rate_limited`.
4. A cached result is returned if the same tenant, connector row, credential version, tool and
   arguments were fetched within the TTL.
5. The sealed credential is opened, bound to a context variable for this call only, and the
   connector server runs with a timeout.
6. The result is redacted (secrets, email addresses) and capped in size, then cached.
7. Every outcome is written to `tool_calls`: arguments redacted, the result as a digest.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from raas_core import db
from raas_core.connectors import CATALOG, TOOLS, Evidence, ToolResult, ToolSpec
from raas_core.models import Connector, Tenant, ToolCall
from raas_core.run_tokens import RunClaims
from raas_core.settings import Settings, get_settings
from raas_core.vault import Owner, Vault, VaultError, create_vault
from raas_mcp.context import CallCredential, UpstreamError, bound
from raas_mcp.guards import RateLimiter, ResultCache, digest, redact, size_of
from raas_mcp.servers import Handler, github, microsoft

log = logging.getLogger("raas.mcp")

HANDLERS: dict[str, Handler] = {
    **{f"github.{k}": v for k, v in github.HANDLERS.items()},
    **{f"entra.{k}": v for k, v in microsoft.ENTRA.items()},
    **{f"azure.{k}": v for k, v in microsoft.AZURE.items()},
}

# Arguments each tool accepts; anything else is rejected before it reaches a server.
ARGS: dict[str, dict[str, re.Pattern[str]]] = {
    "github.get_branch_protection": {"repo": re.compile(r"^[A-Za-z0-9._-]{1,100}$")},
}
STATUS_REFRESH = timedelta(minutes=5)


class GatewayError(Exception):
    def __init__(self, message: str, status: str) -> None:
        super().__init__(message)
        self.status = status


def validate_args(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    allowed = ARGS.get(tool, {})
    clean: dict[str, Any] = {}
    for key, value in args.items():
        if value is None:
            continue
        pattern = allowed.get(key)
        if pattern is None:
            raise GatewayError(f"{tool} does not take {key!r}", "denied")
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise GatewayError(f"Invalid value for {key!r}", "denied")
        clean[key] = value
    return clean


class Gateway:
    def __init__(self, settings: Settings | None = None, vault: Vault | None = None) -> None:
        self.settings = settings or get_settings()
        self._vault = vault
        self.cache = ResultCache(self.settings.mcp_cache_ttl_seconds)
        self.limiter = RateLimiter(self.settings.mcp_rate_per_minute)

    @property
    def vault(self) -> Vault:
        if self._vault is None:
            self._vault = create_vault(self.settings)
        return self._vault

    async def _state(self, tenant_id: uuid.UUID) -> tuple[dict[str, Connector], set[str]]:
        async with db.tenant_session(tenant_id) as session:
            rows = {r.type: r for r in (await session.execute(select(Connector))).scalars()}
            settings = (
                await session.execute(select(Tenant.settings).where(Tenant.id == tenant_id))
            ).scalar_one_or_none() or {}
            for row in rows.values():
                session.expunge(row)
        return rows, {str(t) for t in settings.get("disabled_tools") or []}

    async def visible_tools(self, claims: RunClaims) -> set[str]:
        """The tools this token may see: everything else is invisible, not just refused."""
        rows, disabled = await self._state(claims.tenant_id)
        return {
            spec.qualified
            for spec in TOOLS.values()
            if spec.connector in claims.connectors
            and (row := rows.get(spec.connector)) is not None
            and row.enabled
            and CATALOG[spec.connector].gateway
            and spec.qualified not in disabled
        }

    async def call(
        self,
        claims: RunClaims,
        tool: str,
        args: dict[str, Any] | None = None,
        *,
        question_id: uuid.UUID | None = None,
        use_cache: bool = True,
    ) -> ToolResult:
        started = time.monotonic()
        spec = TOOLS.get(tool)
        audit: dict[str, Any] = {
            "claims": claims,
            "question_id": question_id,
            "connector": spec.connector if spec else tool.split(".", 1)[0][:16],
            "tool": tool[:100],
            "args": redact(args or {}),
        }
        try:
            if spec is None or tool not in HANDLERS:
                raise GatewayError(f"Unknown tool {tool!r}", "denied")
            clean = validate_args(tool, args or {})
            rows, disabled = await self._state(claims.tenant_id)
            row = rows.get(spec.connector)
            if (
                spec.connector not in claims.connectors
                or row is None
                or not row.enabled
                or tool in disabled
            ):
                raise GatewayError(f"{tool} is not available to this run", "denied")
            if not self.limiter.allow(f"{claims.tenant_id}:{spec.connector}"):
                raise GatewayError(f"Rate limit reached for {spec.connector}", "rate_limited")
            key = ResultCache.key(
                str(claims.tenant_id), str(row.id), row.credential_version, tool, clean
            )
            cached = self.cache.get(key) if use_cache else None
            if cached is not None:
                result = ToolResult(tool=tool, evidence=cached, cached=True)
            else:
                evidence = await self._run(claims, spec, row, clean)
                result = ToolResult(tool=tool, evidence=evidence)
                self.cache.put(key, result.evidence)
                await self._mark(claims.tenant_id, row, ok=True)
        except GatewayError as exc:
            await self._audit(audit, exc.status, started, error=str(exc))
            raise
        except UpstreamError as exc:
            if exc.auth and spec is not None:
                rows, _ = await self._state(claims.tenant_id)
                if (row := rows.get(spec.connector)) is not None:
                    await self._mark(claims.tenant_id, row, ok=False, error=str(exc))
            await self._audit(audit, "error", started, error=str(exc))
            raise GatewayError(str(exc), "error") from exc
        await self._audit(audit, "ok", started, result=result)
        return result

    async def _run(
        self, claims: RunClaims, spec: ToolSpec, row: Connector, args: dict[str, Any]
    ) -> list[Evidence]:
        owner = Owner(claims.tenant_id, row.type, row.id, row.credential_version)
        try:
            secret = await self.vault.open(row.credential, owner)
        except VaultError as exc:
            raise GatewayError("The connector credential could not be opened", "error") from exc
        cred = CallCredential(
            tenant_id=claims.tenant_id,
            connector=row.type,
            connector_id=row.id,
            credential_version=row.credential_version,
            config=dict(row.config),
            secret=secret,
        )
        handler = HANDLERS[spec.qualified]
        try:
            with bound(cred):
                async with asyncio.timeout(self.settings.mcp_tool_timeout_seconds):
                    raw = await handler(args)
        except TimeoutError as exc:
            raise UpstreamError(f"{CATALOG[spec.connector].label} did not answer in time") from exc
        return self._guard(raw)

    def _guard(self, evidence: list[Evidence]) -> list[Evidence]:
        """Redact every string and keep the result under the size cap."""
        clean = [Evidence.model_validate(redact(e.model_dump(mode="json"))) for e in evidence]
        while clean and size_of([e.model_dump(mode="json") for e in clean]) > (
            self.settings.mcp_max_result_bytes
        ):
            clean.pop()
        return clean

    async def _mark(
        self, tenant_id: uuid.UUID, row: Connector, *, ok: bool, error: str | None = None
    ) -> None:
        now = datetime.now(UTC)
        fresh = row.last_checked_at is not None and now - row.last_checked_at < STATUS_REFRESH
        if ok and row.status == "active" and fresh:
            return
        async with db.tenant_session(tenant_id) as session:
            target = await session.get(Connector, row.id)
            if target is None or target.credential_version != row.credential_version:
                return  # reconnected meanwhile; leave the new credential's status alone
            target.status = "active" if ok else "error"
            target.last_error = None if ok else (error or "")[:500]
            target.last_checked_at = now
            await session.commit()

    async def _audit(
        self,
        audit: dict[str, Any],
        status: str,
        started: float,
        *,
        result: ToolResult | None = None,
        error: str | None = None,
    ) -> None:
        claims: RunClaims = audit["claims"]
        payload = [e.model_dump(mode="json") for e in result.evidence] if result else None
        try:
            async with db.tenant_session(claims.tenant_id) as session:
                session.add(
                    ToolCall(
                        tenant_id=claims.tenant_id,
                        run_id=claims.run_id,
                        question_id=audit["question_id"],
                        connector_type=audit["connector"],
                        tool=audit["tool"],
                        args=audit["args"],
                        status=status,
                        cached=bool(result and result.cached),
                        result_digest=digest(payload) if payload is not None else None,
                        evidence_count=len(payload or []),
                        latency_ms=int((time.monotonic() - started) * 1000),
                        error=(error or "")[:500] or None,
                    )
                )
                await session.commit()
        except Exception:
            # The call already happened; a failed audit write must be loud but not hide it.
            log.exception("tool-call audit write failed tool=%s", audit["tool"])

    async def check(self, claims: RunClaims, connector: str) -> ToolResult:
        """Connection test: run the connector's first tool without the cache."""
        spec = CATALOG.get(connector)  # type: ignore[call-overload]
        if spec is None or not spec.tools:
            raise GatewayError(f"{connector} cannot be checked through the gateway", "denied")
        return await self.call(claims, spec.tools[0].qualified, {}, use_cache=False)
