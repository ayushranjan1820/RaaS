"""Typed settings loaded from RAAS_* environment variables (and .env locally)."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache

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
    qdrant_url: str = "http://localhost:6333"

    # Auth: OIDC (Keycloak) in every shared environment; HS256 dev tokens only locally/tests.
    oidc_issuer: str = "http://localhost:8080/realms/raas"
    oidc_audience: str = "raas-api"
    oidc_tenant_claim: str = "tenant_id"
    auth_dev_mode: bool = False
    dev_auth_secret: SecretStr = Field(default=SecretStr("local-dev-only-api-secret-change-me-32b"))

    litellm_base_url: str = "http://localhost:4000"

    @model_validator(mode="after")
    def _guard_dev_auth(self) -> Settings:
        if self.auth_dev_mode and self.environment not in (Environment.LOCAL, Environment.TEST):
            raise ValueError("RAAS_AUTH_DEV_MODE may only be enabled in local or test environments")
        if self.auth_dev_mode and len(self.dev_auth_secret.get_secret_value()) < 32:
            raise ValueError("RAAS_DEV_AUTH_SECRET must be at least 32 characters")
        return self

    @property
    def psycopg_conninfo(self) -> str:
        """libpq conninfo for psycopg/procrastinate (strips the SQLAlchemy driver suffix)."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
