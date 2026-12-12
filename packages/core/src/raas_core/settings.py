"""Typed settings loaded from RAAS_* environment variables (and .env locally)."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    DEV = "dev"
    STAGING = "staging"
    PROD = "prod"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RAAS_", env_file=".env", extra="ignore")

    environment: Environment = Environment.LOCAL
    service_name: str = "raas"
    log_level: str = "INFO"

    # Postgres — the app connects as raas_app (RLS enforced). Migrations use a separate URL/role.
    database_url: str = "postgresql+psycopg://raas_app:raas_app@localhost:5432/raas"
    migrator_database_url: str = (
        "postgresql+psycopg://raas_migrator:raas_migrator@localhost:5432/raas"
    )
    db_pool_size: int = 10
    db_max_overflow: int = 5
    # Behind PgBouncer (transaction mode) server-side prepared statements must be disabled.
    db_disable_prepared_statements: bool = True

    redis_url: str = "redis://localhost:6379/0"
    qdrant_url: str = "http://localhost:6333"  # ":memory:" runs Qdrant in-process (tests)
    qdrant_api_key: SecretStr | None = None
    # Prefixes collection and alias names (e.g. "staging_") when environments share one Qdrant.
    qdrant_collection_prefix: str = Field(default="", pattern=r"^[a-z0-9_]*$")

    # Auth: OIDC (Keycloak) in every shared environment; HS256 dev tokens only locally/tests.
    oidc_issuer: str = "http://localhost:8080/realms/raas"
    oidc_audience: str = "raas-api"
    oidc_tenant_claim: str = "tenant_id"
    auth_dev_mode: bool = False
    dev_auth_secret: SecretStr = Field(default=SecretStr("local-dev-only-api-secret-change-me-32b"))

    litellm_base_url: str = "http://localhost:4000"
    # The platform's own virtual key: used for calls from tenants without a provisioned team.
    litellm_api_key: SecretStr | None = None
    # Per-tenant LiteLLM teams (raas_core.llm.teams). The master key provisions teams and keys
    # (API only); tenant virtual keys are derived from `litellm_key_secret` and never stored.
    litellm_master_key: SecretStr | None = None
    litellm_key_secret: SecretStr | None = None
    # Each tenant team's own LiteLLM spend cap: a second hard stop behind the run budgets.
    litellm_team_budget_usd: float = Field(default=1000.0, gt=0)
    litellm_team_budget_duration: str = Field(default="30d", pattern=r"^\d+[smhd]$")

    # Chat models (raas_core.llm). "litellm" calls Claude through LiteLLM's Anthropic
    # pass-through and Azure OpenAI / OpenAI through its OpenAI-compatible endpoint; "offline" is
    # a deterministic extractive stand-in (no model) for tests and keyless local dev only.
    llm_backend: Literal["litellm", "offline"] = "litellm"
    # "standard" (Claude first, Azure OpenAI fallback) or "azure_only"; tenant settings override.
    llm_default_policy: Literal["standard", "azure_only"] = "standard"
    llm_timeout_seconds: float = 180.0
    llm_max_retries: int = 2
    # Server-side refusal fallbacks on Claude (needs LiteLLM to forward the beta header).
    llm_anthropic_server_fallbacks: bool = True
    # USD per million tokens, overriding the built-in table: {"model": [input, output, cached]}.
    llm_price_overrides: dict[str, tuple[float, float, float]] = Field(default_factory=dict)
    # Spend cap for ad-hoc drafting outside questionnaire runs (playground), per tenant per day.
    playground_daily_budget_usd: float = 10.0
    # Questionnaire runs: drafted questions in flight per worker, and the largest budget a
    # single run may reserve.
    run_concurrency: int = Field(default=32, ge=1, le=256)
    max_run_budget_usd: float = 200.0
    # Agent skills (SKILL.md packs); empty means the source checkout's skills/ folder.
    skills_dir: str = ""

    # Embeddings: "litellm" calls LiteLLM's `text-embedding-3-large` deployment at 1536 dims;
    # "hash" is a deterministic offline embedder for tests and keyless local dev only.
    embedding_backend: Literal["litellm", "hash"] = "litellm"
    embedding_model: str = "text-embedding-3-large"
    embedding_dim: int = 1536
    embedding_batch_size: int = 64

    # Retrieval: dense + BM25 prefetch -> RRF -> cross-encoder rerank of the top candidates.
    # "tei" calls Hugging Face Text Embeddings Inference (bge-reranker-v2-m3) at reranker_url;
    # "none" keeps the fused order (local dev without a GPU).
    reranker_backend: Literal["tei", "none"] = "tei"
    reranker_url: str = "http://localhost:8081"
    retrieval_prefetch: int = 50
    rerank_candidates: int = 20

    # Malware scanning before parsing: Defender for Storage result tags in Azure, clamd locally.
    malware_scanner: Literal["defender", "clamav", "none"] = "defender"
    clamav_host: str = "localhost"
    clamav_port: int = 3310

    # Blob storage. "azure" uses Entra ID (workload identity) unless a connection string is set
    # (Azurite locally); "local" is a filesystem store for tests and single-machine dev.
    blob_backend: Literal["azure", "local"] = "azure"
    blob_account_url: str = "http://127.0.0.1:10000/devstoreaccount1"
    blob_container: str = "documents"
    blob_connection_string: SecretStr | None = None
    blob_local_root: str = ".data/blobs"

    # Connector credential vault (raas_core.vault): envelope encryption under a KEK held locally
    # (local/test) or in Azure Key Vault, where only the MCP gateway may unwrap.
    vault_backend: Literal["local", "azure_keyvault"] = "azure_keyvault"
    vault_local_kek: SecretStr | None = None
    vault_key_url: str = ""
    # A second Key Vault key for credentials the API and worker must use themselves (Slack bot
    # tokens). Their identities may wrap and unwrap with it; the gateway key stays gateway-only.
    vault_notify_key_url: str = ""
    # Signs the `state` of connector consent redirects (GitHub App install, Entra admin consent).
    connector_state_secret: SecretStr = Field(
        default=SecretStr("local-dev-only-connector-state-secret-32b")
    )
    # Where consent flows return to (the web app's callback route).
    web_base_url: str = "http://localhost:3000"
    # Platform apps that customers consent to. Customers can instead bring their own credentials.
    github_app_slug: str = ""
    github_app_id: str = ""
    github_app_private_key: SecretStr | None = None
    entra_app_client_id: str = ""
    entra_app_client_secret: SecretStr | None = None
    # Fixture connectors answer from canned data with no network (local, test and evals only).
    connectors_allow_fixtures: bool = False

    # MCP gateway (apps/mcp): the API mints run-scoped EdDSA tokens the gateway verifies.
    mcp_gateway_url: str = "http://localhost:8090/mcp"
    # PEM Ed25519 private key (API) and public key (gateway). Local/test derive a dev pair.
    mcp_token_private_key: SecretStr | None = None
    mcp_token_public_key: str = ""
    mcp_token_ttl_seconds: int = Field(default=4 * 3600, ge=60, le=24 * 3600)
    mcp_cache_ttl_seconds: int = 900
    mcp_rate_per_minute: int = 60
    mcp_max_result_bytes: int = 64 * 1024
    mcp_tool_timeout_seconds: float = 20.0

    # Slack review cards (one multi-tenant Slack app; bot tokens live in the vault).
    slack_signing_secret: SecretStr | None = None
    slack_api_base_url: str = "https://slack.com/api"
    # Interaction requests older than this are refused (replay window).
    slack_max_request_age_seconds: int = Field(default=300, ge=30, le=900)

    # Upload limits.
    max_upload_bytes: int = 100 * 1024 * 1024
    max_questionnaire_bytes: int = 20 * 1024 * 1024

    @model_validator(mode="after")
    def _guard_dev_auth(self) -> Settings:
        if self.auth_dev_mode and self.environment not in (Environment.LOCAL, Environment.TEST):
            raise ValueError("RAAS_AUTH_DEV_MODE may only be enabled in local or test environments")
        if self.auth_dev_mode and len(self.dev_auth_secret.get_secret_value()) < 32:
            raise ValueError("RAAS_DEV_AUTH_SECRET must be at least 32 characters")
        shared = self.environment in (Environment.DEV, Environment.STAGING, Environment.PROD)
        if shared and self.blob_backend == "local":
            raise ValueError(
                "RAAS_BLOB_BACKEND=local is only allowed in local or test environments"
            )
        if shared and self.blob_connection_string is not None:
            raise ValueError("Shared environments use Entra ID for blob storage, not account keys")
        if shared and self.embedding_backend == "hash":
            raise ValueError("RAAS_EMBEDDING_BACKEND=hash is only allowed in local or test")
        if shared and self.llm_backend == "offline":
            raise ValueError("RAAS_LLM_BACKEND=offline is only allowed in local or test")
        if shared and self.vault_backend == "local":
            raise ValueError("RAAS_VAULT_BACKEND=local is only allowed in local or test")
        if shared and self.connectors_allow_fixtures:
            raise ValueError("Fixture connectors are only allowed in local or test")
        if shared and "local-dev-only" in self.connector_state_secret.get_secret_value():
            raise ValueError("Set RAAS_CONNECTOR_STATE_SECRET in shared environments")
        if shared and self.malware_scanner == "none":
            raise ValueError("Malware scanning cannot be disabled in shared environments")
        return self

    @property
    def psycopg_conninfo(self) -> str:
        """libpq conninfo for psycopg/procrastinate (strips the SQLAlchemy driver suffix)."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
