"""
Per-tenant LiteLLM teams and virtual keys.

Each tenant gets a LiteLLM team (`raas-<tenant id>`) with its own spend cap and budget window,
and one virtual key in that team. Model calls for the tenant use that key, so LiteLLM's spend
logs, rate limits and caps are per tenant; a tenant over its team cap is stopped by LiteLLM even
if our own ledger were wrong (a second hard stop behind the run budgets).

The tenant key is never stored. It is derived:

    sk-raas-<base64url(HMAC-SHA256(litellm_key_secret, "<tenant id>:<key version>"))>

and registered with LiteLLM (which keeps only its hash) when the team is provisioned. Workers
re-derive it per call from the tenant's `litellm_key_version`; rotating bumps the version,
registers the new key and deletes the old one. Only the API holds the LiteLLM master key.

The LiteLLM admin endpoints used here (`/team/info`, `/team/new`, `/team/update`,
`/key/info`, `/key/generate`, `/key/delete`) are those of the OSS proxy; verify against the
deployed LiteLLM version before enabling in a shared environment.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from raas_core.llm.caller import Caller
from raas_core.models import Tenant
from raas_core.settings import Settings, get_settings


class TeamsError(Exception):
    """LiteLLM refused or could not be reached; `status` is the HTTP status to report."""

    def __init__(self, detail: str, status: int = 502) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status = status


def team_id_for(tenant_id: uuid.UUID) -> str:
    return f"raas-{tenant_id}"


def tenant_key(settings: Settings, tenant_id: uuid.UUID, version: int) -> SecretStr:
    if settings.litellm_key_secret is None:
        raise TeamsError("RAAS_LITELLM_KEY_SECRET is not set", status=409)
    if version < 1:
        raise TeamsError("The tenant has no LiteLLM key yet", status=409)
    secret = settings.litellm_key_secret.get_secret_value().encode()
    digest = hmac.new(secret, f"{tenant_id}:{version}".encode(), hashlib.sha256).digest()
    return SecretStr("sk-raas-" + base64.urlsafe_b64encode(digest).decode().rstrip("="))


def enabled(settings: Settings | None = None) -> bool:
    """True when tenant teams can be used (the derivation secret is configured)."""
    return (settings or get_settings()).litellm_key_secret is not None


def caller_for(
    tenant: Tenant,
    *,
    purpose: str = "run",
    run_id: uuid.UUID | None = None,
    question_id: uuid.UUID | None = None,
    settings: Settings | None = None,
) -> Caller:
    """The caller identity for a tenant: its own key once provisioned, else the platform key."""
    settings = settings or get_settings()
    key = None
    team = None
    if tenant.litellm_team_id and tenant.litellm_key_version > 0 and enabled(settings):
        key = tenant_key(settings, tenant.id, tenant.litellm_key_version)
        team = tenant.litellm_team_id
    return Caller(
        tenant_id=tenant.id,
        purpose=purpose,
        run_id=run_id,
        question_id=question_id,
        api_key=key,
        team_id=team,
    )


async def load_caller(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    purpose: str = "run",
    run_id: uuid.UUID | None = None,
    question_id: uuid.UUID | None = None,
) -> Caller:
    tenant = await session.get(Tenant, tenant_id)
    if tenant is None:
        return Caller(tenant_id=tenant_id, purpose=purpose, run_id=run_id, question_id=question_id)
    return caller_for(tenant, purpose=purpose, run_id=run_id, question_id=question_id)


@dataclass(frozen=True, slots=True)
class TeamStatus:
    team_id: str
    key_version: int
    max_budget_usd: float | None
    spend_usd: float | None
    budget_duration: str | None


class LiteLLMAdmin:
    """LiteLLM admin calls with the master key. A fresh HTTP client per operation."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        if self.settings.litellm_master_key is None:
            raise TeamsError("RAAS_LITELLM_MASTER_KEY is not set", status=409)
        if self.settings.litellm_key_secret is None:
            raise TeamsError("RAAS_LITELLM_KEY_SECRET is not set", status=409)
        self._master = self.settings.litellm_master_key

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.settings.litellm_base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {self._master.get_secret_value()}"},
            timeout=30.0,
            follow_redirects=False,
        )

    @staticmethod
    def _check(res: httpx.Response, what: str) -> dict[str, Any]:
        if res.status_code >= 400:
            raise TeamsError(f"LiteLLM refused to {what} (HTTP {res.status_code})")
        body: dict[str, Any] = res.json() if res.content else {}
        return body

    async def _team(self, client: httpx.AsyncClient, team_id: str) -> dict[str, Any] | None:
        res = await client.get("/team/info", params={"team_id": team_id})
        if res.status_code in (400, 404):
            return None
        body = self._check(res, "read the team")
        info: dict[str, Any] = body.get("team_info") or body
        return info

    async def _key_exists(self, client: httpx.AsyncClient, key: SecretStr) -> bool:
        res = await client.get("/key/info", params={"key": key.get_secret_value()})
        if res.status_code in (400, 401, 404):
            return False
        self._check(res, "read the key")
        return True

    async def provision(self, tenant: Tenant) -> TeamStatus:
        """Create or update the tenant's team and make sure its current key exists.

        Idempotent: safe to call again after a partial failure. The caller commits the new
        `litellm_team_id` / `litellm_key_version` on the tenant.
        """
        settings = self.settings
        team_id = tenant.litellm_team_id or team_id_for(tenant.id)
        version = max(tenant.litellm_key_version, 1)
        budget = float(
            tenant.settings.get("llm_team_budget_usd") or settings.litellm_team_budget_usd
        )
        body = {
            "team_id": team_id,
            "team_alias": f"raas-{tenant.slug}",
            "max_budget": budget,
            "budget_duration": settings.litellm_team_budget_duration,
            "metadata": {"tenant_id": str(tenant.id), "managed_by": "raas"},
        }
        key = tenant_key(settings, tenant.id, version)
        try:
            async with self._client() as client:
                if await self._team(client, team_id) is None:
                    self._check(await client.post("/team/new", json=body), "create the team")
                else:
                    self._check(await client.post("/team/update", json=body), "update the team")
                if not await self._key_exists(client, key):
                    await self._generate(client, tenant, team_id, key, version)
                team = await self._team(client, team_id) or {}
        except httpx.HTTPError as exc:
            raise TeamsError(f"LiteLLM is unreachable ({type(exc).__name__})", status=503) from exc
        tenant.litellm_team_id = team_id
        tenant.litellm_key_version = version
        return _status(team_id, version, team)

    async def rotate(self, tenant: Tenant) -> TeamStatus:
        """Register a new tenant key, then delete the old one (in-flight calls may 401 once)."""
        if not tenant.litellm_team_id or tenant.litellm_key_version < 1:
            raise TeamsError("Provision the tenant's LiteLLM team first", status=409)
        old = tenant_key(self.settings, tenant.id, tenant.litellm_key_version)
        version = tenant.litellm_key_version + 1
        new = tenant_key(self.settings, tenant.id, version)
        try:
            async with self._client() as client:
                if not await self._key_exists(client, new):  # a retried rotation
                    await self._generate(client, tenant, tenant.litellm_team_id, new, version)
                self._check(
                    await client.post("/key/delete", json={"keys": [old.get_secret_value()]}),
                    "delete the old key",
                )
                team = await self._team(client, tenant.litellm_team_id) or {}
        except httpx.HTTPError as exc:
            raise TeamsError(f"LiteLLM is unreachable ({type(exc).__name__})", status=503) from exc
        tenant.litellm_key_version = version
        return _status(tenant.litellm_team_id, version, team)

    async def status(self, tenant: Tenant) -> TeamStatus | None:
        if not tenant.litellm_team_id:
            return None
        try:
            async with self._client() as client:
                team = await self._team(client, tenant.litellm_team_id)
        except httpx.HTTPError as exc:
            raise TeamsError(f"LiteLLM is unreachable ({type(exc).__name__})", status=503) from exc
        return _status(tenant.litellm_team_id, tenant.litellm_key_version, team or {})

    async def _generate(
        self,
        client: httpx.AsyncClient,
        tenant: Tenant,
        team_id: str,
        key: SecretStr,
        version: int,
    ) -> None:
        self._check(
            await client.post(
                "/key/generate",
                json={
                    "key": key.get_secret_value(),
                    "team_id": team_id,
                    "key_alias": f"raas-{tenant.slug}-v{version}",
                    "metadata": {"tenant_id": str(tenant.id), "key_version": version},
                },
            ),
            "create the tenant key",
        )


def _status(team_id: str, version: int, team: dict[str, Any]) -> TeamStatus:
    def num(value: Any) -> float | None:
        return float(value) if isinstance(value, int | float) else None

    return TeamStatus(
        team_id=team_id,
        key_version=version,
        max_budget_usd=num(team.get("max_budget")),
        spend_usd=num(team.get("spend")),
        budget_duration=team.get("budget_duration")
        if isinstance(team.get("budget_duration"), str)
        else None,
    )
