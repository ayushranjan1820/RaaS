"""Credential vault (envelope encryption bound to its owner) and the connector catalog."""

from __future__ import annotations

import os
import uuid

import pytest
from pydantic import ValidationError

from raas_core.connectors import CATALOG, TOOLS, candidate_tools, parse_credential, reveal
from raas_core.settings import Settings
from raas_core.vault import LocalKeyWrapper, Owner, Vault, VaultError, create_vault

TENANT = uuid.uuid4()
CONNECTOR = uuid.uuid4()
OWNER = Owner(TENANT, "github", CONNECTOR, 1)
SECRET = {"auth": "token", "token": "github_pat_" + "x" * 30}


def _vault(key: bytes | None = None) -> Vault:
    return Vault(LocalKeyWrapper(key or bytes(range(32))))


async def test_seal_and_open_round_trip_without_plaintext_at_rest() -> None:
    vault = _vault()
    sealed = await vault.seal(SECRET, OWNER)
    assert set(sealed) == {"v", "kek", "dek", "nonce", "ct"}
    assert "github_pat" not in str(sealed)
    assert await vault.open(sealed, OWNER) == SECRET
    # A fresh data key per seal: the same secret never produces the same ciphertext.
    assert (await vault.seal(SECRET, OWNER))["ct"] != sealed["ct"]


@pytest.mark.parametrize(
    "other",
    [
        Owner(uuid.uuid4(), "github", CONNECTOR, 1),  # another tenant
        Owner(TENANT, "entra", CONNECTOR, 1),  # another connector type
        Owner(TENANT, "github", uuid.uuid4(), 1),  # another row
        Owner(TENANT, "github", CONNECTOR, 2),  # a newer credential version
    ],
)
async def test_a_sealed_credential_only_opens_for_its_owner(other: Owner) -> None:
    vault = _vault()
    sealed = await vault.seal(SECRET, OWNER)
    with pytest.raises(VaultError):
        await vault.open(sealed, other)


async def test_wrong_kek_and_tampering_are_rejected() -> None:
    sealed = await _vault().seal(SECRET, OWNER)
    with pytest.raises(VaultError):
        await _vault(os.urandom(32)).open(sealed, OWNER)
    tampered = dict(sealed, ct=sealed["ct"][:-4] + "AAAA")
    with pytest.raises(VaultError):
        await _vault().open(tampered, OWNER)
    with pytest.raises(VaultError):
        await _vault().open(dict(sealed, v=99), OWNER)


def test_create_vault_needs_a_key() -> None:
    with pytest.raises(VaultError, match="RAAS_VAULT_LOCAL_KEK"):
        create_vault(Settings(vault_backend="local", vault_local_kek=None))
    with pytest.raises(VaultError, match="32 bytes"):
        create_vault(Settings(vault_backend="local", vault_local_kek="c2hvcnQ="))
    with pytest.raises(VaultError, match="RAAS_VAULT_KEY_URL"):
        create_vault(Settings(vault_backend="azure_keyvault", vault_key_url=""))


def _shared(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "environment": "dev",
        "auth_dev_mode": False,
        "llm_backend": "litellm",
        "embedding_backend": "litellm",
        "blob_backend": "azure",
        "blob_connection_string": None,
        "malware_scanner": "defender",
        "vault_backend": "azure_keyvault",
        "connectors_allow_fixtures": False,
        "connector_state_secret": "x" * 40,
    }
    return Settings(**(base | overrides))  # type: ignore[arg-type]


def test_shared_environments_refuse_local_keys_and_fixtures() -> None:
    assert _shared().vault_backend == "azure_keyvault"
    with pytest.raises(ValidationError, match="RAAS_VAULT_BACKEND=local"):
        _shared(vault_backend="local")
    with pytest.raises(ValidationError, match="Fixture connectors"):
        _shared(connectors_allow_fixtures=True)
    with pytest.raises(ValidationError, match="CONNECTOR_STATE_SECRET"):
        _shared(connector_state_secret="local-dev-only-connector-state-secret-32b")


def test_credentials_are_validated_per_auth_mode() -> None:
    token = parse_credential("github", SECRET)
    assert reveal(token) == SECRET
    assert "github_pat" not in repr(token)  # SecretStr hides it in logs and errors
    with pytest.raises(ValueError, match="auth must be one of"):
        parse_credential("github", {"auth": "client_secret"})
    with pytest.raises(ValidationError):
        parse_credential(
            "entra", {"auth": "client_secret", "client_id": "nope", "client_secret": "s" * 10}
        )
    with pytest.raises(ValidationError):
        parse_credential("github", {"auth": "token", "token": "short"})
    with pytest.raises(ValidationError):  # unknown fields are rejected, not stored
        parse_credential("slack", {"auth": "bot_token", "bot_token": "xoxb-1-2", "extra": 1})


def test_every_gateway_tool_is_read_only_and_scoped() -> None:
    assert len(TOOLS) == 11
    for spec in CATALOG.values():
        for tool in spec.tools:
            assert tool.name.startswith(("get_", "list_"))
            assert tool.scopes == spec.scopes
    assert not CATALOG["slack"].gateway
    assert not CATALOG["slack"].tools


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Is multi-factor authentication enforced for all users?", "entra.get_mfa_enforcement"),
        (
            "Do you require MFA for access to source code repositories?",
            "github.get_org_security_settings",
        ),
        ("Are code changes peer reviewed before merge?", "github.get_branch_protection"),
        ("Is customer data encrypted at rest in storage?", "azure.get_storage_encryption_summary"),
        ("Are cryptographic keys rotated at least annually?", "azure.get_keyvault_rotation_status"),
    ],
)
def test_candidate_tools_pick_the_matching_check(question: str, expected: str) -> None:
    picked = candidate_tools(question, {"github", "entra", "azure"})
    assert picked
    assert picked[0].qualified == expected


def test_candidate_tools_skip_disabled_connectors_and_weak_matches() -> None:
    q = "Is multi-factor authentication enforced for all users?"
    assert all(t.connector != "entra" for t in candidate_tools(q, {"github", "azure"}))
    assert (
        candidate_tools("Do you have a business continuity plan?", {"github", "entra", "azure"})
        == []
    )
    assert candidate_tools("Who has access to the office?", {"entra"}) == []


def test_run_tokens_round_trip_and_reject_tampering() -> None:
    import jwt

    from raas_core import run_tokens

    run = uuid.uuid4()
    token = run_tokens.mint(TENANT, {"entra", "github"}, run_id=run)
    claims = run_tokens.verify(token)
    assert claims.tenant_id == TENANT
    assert claims.run_id == run
    assert claims.connectors == {"entra", "github"}
    assert jwt.get_unverified_header(token)["alg"] == "Ed25519"

    with pytest.raises(run_tokens.RunTokenError):
        run_tokens.verify(token[:-4] + "AAAA")
    with pytest.raises(run_tokens.RunTokenError):
        run_tokens.verify(run_tokens.mint(TENANT, {"entra"}, ttl_seconds=-60))
    with pytest.raises(run_tokens.RunTokenError):  # not read-scoped
        run_tokens.claims_from({"tenant_id": str(TENANT), "scope": "write"})
    # The lifetime is capped by settings, whatever the caller asks for.
    capped = jwt.decode(token, options={"verify_signature": False})
    assert capped["exp"] - capped["iat"] <= 600


def test_shared_environments_need_explicit_token_keys() -> None:
    from raas_core import run_tokens

    with pytest.raises(run_tokens.RunTokenError, match="RAAS_MCP_TOKEN"):
        run_tokens.public_key_pem(_shared())
