"""
The connector catalog, shared by the API (configuration), the MCP gateway (tools) and the worker
(verification planning).

A connector has non-secret `config` and a secret credential. The secret is sealed by
`raas_core.vault` and only the gateway opens it. Every tool is read-only and returns `Evidence`.
"""

from __future__ import annotations

import builtins
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

ConnectorType = Literal["github", "entra", "azure", "slack"]
CONNECTOR_TYPES: tuple[ConnectorType, ...] = ("github", "entra", "azure", "slack")
CONNECTOR_STATUSES = ("pending", "active", "error", "disabled")

_GUID = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --- non-secret configuration -------------------------------------------------------------------


class GitHubConfig(_Closed):
    org: str = Field(pattern=r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
    # Repositories whose default-branch protection is checked; empty means all non-archived.
    repos: list[str] = Field(default_factory=list, max_length=50)


class EntraConfig(_Closed):
    directory_id: str = Field(pattern=_GUID)


class AzureConfig(_Closed):
    directory_id: str = Field(pattern=_GUID)
    subscription_id: str = Field(pattern=_GUID)


class SlackConfig(_Closed):
    team_id: str = Field(pattern=r"^T[A-Z0-9]{2,20}$")
    channel_id: str = Field(pattern=r"^[CG][A-Z0-9]{2,20}$")


# --- secret credentials (one model per auth mode) -----------------------------------------------


class GitHubInstallation(_Closed):
    """The platform GitHub App, installed by the customer (the consent flow)."""

    auth: Literal["app_installation"] = "app_installation"
    installation_id: int = Field(gt=0)


class GitHubToken(_Closed):
    """A customer's own read-only fine-grained token."""

    auth: Literal["token"] = "token"
    token: SecretStr = Field(min_length=20, max_length=255)


class EntraPlatformApp(_Closed):
    """The platform multi-tenant app, admin-consented in the customer's directory."""

    auth: Literal["platform_app"] = "platform_app"


class EntraClientSecret(_Closed):
    """The customer's own app registration."""

    auth: Literal["client_secret"] = "client_secret"
    client_id: str = Field(pattern=_GUID)
    client_secret: SecretStr = Field(min_length=8, max_length=255)


class SlackBotToken(_Closed):
    auth: Literal["bot_token"] = "bot_token"
    bot_token: SecretStr = Field(max_length=255)

    @field_validator("bot_token")
    @classmethod
    def _bot_token(cls, value: SecretStr) -> SecretStr:
        if not re.fullmatch(r"xoxb-[A-Za-z0-9-]+", value.get_secret_value()):
            raise ValueError("must be a Slack bot token (xoxb-...)")
        return value


class Fixture(_Closed):
    """Canned responses with no network (local, test and evals only)."""

    auth: Literal["fixture"] = "fixture"
    scenario: Literal["compliant", "gaps"] = "compliant"


# --- evidence -----------------------------------------------------------------------------------


class Evidence(BaseModel):
    """One observed fact from a live system. `passing` says whether the control holds."""

    model_config = ConfigDict(extra="forbid")

    claim: str = Field(max_length=300)
    value: Any
    passing: bool | None = None
    source_ref: str = Field(max_length=500)
    checked_at: datetime
    connector: ConnectorType
    tool: str


class ToolResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str
    evidence: list[Evidence]
    cached: bool = False


# --- catalog ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    connector: ConnectorType
    description: str
    # Keywords that make a question a candidate for this check (lowercase, matched on words).
    keywords: tuple[str, ...]
    scopes: tuple[str, ...]

    @property
    def qualified(self) -> str:
        return f"{self.connector}.{self.name}"


@dataclass(frozen=True, slots=True)
class ConnectorSpec:
    type: ConnectorType
    label: str
    description: str
    config_model: builtins.type[_Closed]
    auth_models: dict[str, builtins.type[_Closed]]
    scopes: tuple[str, ...]
    tools: tuple[ToolSpec, ...] = field(default_factory=tuple)
    # False for connectors that are not reachable through the MCP gateway (Slack).
    gateway: bool = True


def _tools(
    connector: ConnectorType, scopes: tuple[str, ...], *rows: tuple[str, str, str]
) -> tuple[ToolSpec, ...]:
    return tuple(
        ToolSpec(name, connector, description, tuple(keywords.split()), scopes)
        for name, description, keywords in rows
    )


_GITHUB_SCOPES = ("administration:read", "security_events:read", "metadata:read")
_ENTRA_SCOPES = ("Policy.Read.All", "Directory.Read.All")
_AZURE_SCOPES = ("Reader", "Security Reader")

CATALOG: dict[ConnectorType, ConnectorSpec] = {
    "github": ConnectorSpec(
        type="github",
        label="GitHub",
        description="Organization security settings, branch protection and code scanning.",
        config_model=GitHubConfig,
        auth_models={
            "app_installation": GitHubInstallation,
            "token": GitHubToken,
            "fixture": Fixture,
        },
        scopes=_GITHUB_SCOPES,
        tools=_tools(
            "github",
            _GITHUB_SCOPES,
            (
                "get_org_security_settings",
                "Two-factor requirement and default repository permission for the organization.",
                "github 2fa two-factor mfa multi-factor source repository repositories code",
            ),
            (
                "get_branch_protection",
                "Whether default branches require pull-request reviews and status checks.",
                "branch protection review reviews pull peer change merge approval approvals",
            ),
            (
                "list_dependabot_alert_summary",
                "Open dependency vulnerability alerts by severity.",
                "dependency dependencies vulnerability vulnerabilities sca third-party"
                " library libraries patch patching",
            ),
            (
                "get_secret_scanning_status",
                "Whether secret scanning and push protection are enabled.",
                "secret secrets scanning credential credentials leaked hardcoded",
            ),
        ),
    ),
    "entra": ConnectorSpec(
        type="entra",
        label="Microsoft Entra ID",
        description="MFA enforcement, conditional access and password policy.",
        config_model=EntraConfig,
        auth_models={
            "platform_app": EntraPlatformApp,
            "client_secret": EntraClientSecret,
            "fixture": Fixture,
        },
        scopes=_ENTRA_SCOPES,
        tools=_tools(
            "entra",
            _ENTRA_SCOPES,
            (
                "get_mfa_enforcement",
                "Whether multi-factor authentication is enforced for all users and admins.",
                "mfa multi-factor two-factor 2fa authentication strong",
            ),
            (
                "list_conditional_access_policies",
                "Enabled conditional access policies and what they require.",
                "conditional access sso single sign-on device location login",
            ),
            (
                "get_password_policy",
                "Password expiry and banned-password settings for the directory.",
                "password passwords complexity expiry expiration rotation",
            ),
        ),
    ),
    "azure": ConnectorSpec(
        type="azure",
        label="Microsoft Azure",
        description=(
            "Defender secure score, storage encryption, policy compliance and key rotation."
        ),
        config_model=AzureConfig,
        auth_models={
            "platform_app": EntraPlatformApp,
            "client_secret": EntraClientSecret,
            "fixture": Fixture,
        },
        scopes=_AZURE_SCOPES,
        tools=_tools(
            "azure",
            _AZURE_SCOPES,
            (
                "get_defender_secure_score",
                "Microsoft Defender for Cloud secure score for the subscription.",
                "posture defender cloud security monitoring threat detection",
            ),
            (
                "get_storage_encryption_summary",
                "Whether storage accounts encrypt data at rest and enforce TLS 1.2+.",
                "encrypt encrypted encryption rest storage tls transit",
            ),
            (
                "get_policy_compliance",
                "Azure Policy compliance state across the subscription.",
                "policy policies compliance configuration baseline hardening",
            ),
            (
                "get_keyvault_rotation_status",
                "Whether Key Vault keys have rotation policies and none are expired.",
                "key keys rotation rotate kms vault cryptographic management",
            ),
        ),
    ),
    "slack": ConnectorSpec(
        type="slack",
        label="Slack",
        description="Review cards for routed answers, approved from Slack.",
        config_model=SlackConfig,
        auth_models={"bot_token": SlackBotToken},
        scopes=("chat:write", "users:read.email"),
        gateway=False,
    ),
}

TOOLS: dict[str, ToolSpec] = {t.qualified: t for spec in CATALOG.values() for t in spec.tools}

_WORD = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def candidate_tools(question: str, enabled: set[str], limit: int = 2) -> list[ToolSpec]:
    """The live checks worth running for a question, best match first.

    Deterministic keyword overlap; a tool needs two hits, or one hit on a multi-word keyword,
    so "access" alone never pulls in conditional access.
    """
    words = set(_WORD.findall(question.lower()))
    scored: list[tuple[int, str, ToolSpec]] = []
    for spec in TOOLS.values():
        if spec.connector not in enabled:
            continue
        hits = sum(1 for k in spec.keywords if k in words)
        strong = any("-" in k and k in words for k in spec.keywords)
        if hits >= 2 or strong:
            scored.append((hits + strong, spec.qualified, spec))
    scored.sort(key=lambda s: (-s[0], s[1]))
    return [s[2] for s in scored[:limit]]


def parse_credential(connector: ConnectorType, raw: dict[str, Any]) -> _Closed:
    spec = CATALOG[connector]
    auth = raw.get("auth")
    model = spec.auth_models.get(str(auth))
    if model is None:
        allowed = ", ".join(spec.auth_models)
        raise ValueError(f"auth must be one of: {allowed}")
    return model.model_validate(raw)


def reveal(credential: _Closed) -> dict[str, Any]:
    """The plaintext dict that gets sealed (SecretStr values exposed)."""
    out: dict[str, Any] = {}
    for name, value in credential:
        out[name] = value.get_secret_value() if isinstance(value, SecretStr) else value
    return out
