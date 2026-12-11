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
    litellm_api_key: SecretStr | None = None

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
