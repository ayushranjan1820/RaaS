import pytest
from pydantic import ValidationError

from raas_core.settings import Environment, Settings
from raas_core.tenancy import Classification, Role, TenantContext


def test_dev_auth_is_refused_outside_local_and_test() -> None:
    with pytest.raises(ValidationError, match="RAAS_AUTH_DEV_MODE"):
        Settings(environment=Environment.PROD, auth_dev_mode=True)


def test_dev_auth_requires_a_long_secret() -> None:
    with pytest.raises(ValidationError, match="at least 32"):
        Settings(environment=Environment.LOCAL, auth_dev_mode=True, dev_auth_secret="short")


def test_psycopg_conninfo_strips_the_sqlalchemy_driver() -> None:
    s = Settings(database_url="postgresql+psycopg://u:p@db:5432/raas")
    assert s.psycopg_conninfo == "postgresql://u:p@db:5432/raas"


def test_classification_is_ordered_for_disclosure_caps() -> None:
    assert Classification.parse("nda") < Classification.INTERNAL < Classification.RESTRICTED
    assert Classification.parse("public") >= Classification.PUBLIC


def test_tenant_context_role_check() -> None:
    import uuid

    ctx = TenantContext(tenant_id=uuid.uuid4(), user_id=None, role=Role.EDITOR)
    assert ctx.has_any(Role.ADMIN, Role.EDITOR)
    assert not ctx.has_any(Role.ADMIN)


def test_shared_environments_refuse_offline_embeddings_and_disabled_scanning() -> None:
    with pytest.raises(ValidationError, match="EMBEDDING_BACKEND=hash"):
        Settings(environment=Environment.STAGING, auth_dev_mode=False, embedding_backend="hash")
    with pytest.raises(ValidationError, match="Malware scanning"):
        Settings(
            environment=Environment.PROD,
            auth_dev_mode=False,
            llm_backend="litellm",
            vault_backend="azure_keyvault",
            connectors_allow_fixtures=False,
            connector_state_secret="x" * 40,
            malware_scanner="none",
        )
    local = Settings(
        environment=Environment.LOCAL, embedding_backend="hash", malware_scanner="none"
    )
    assert local.embedding_backend == "hash"
