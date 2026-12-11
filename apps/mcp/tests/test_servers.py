"""Connector servers against mocked upstream APIs (respx): payload -> Evidence, auth handling."""

from __future__ import annotations

import ast
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from raas_core.connectors import TOOLS
from raas_mcp.context import CallCredential, UpstreamError, bound
from raas_mcp.gateway import HANDLERS
from raas_mcp.servers import fixtures, github, microsoft

DIRECTORY = "11111111-2222-3333-4444-555555555555"
SUB = "99999999-8888-7777-6666-555555555555"


def _cred(connector: str, secret: dict[str, Any], config: dict[str, Any]) -> CallCredential:
    return CallCredential(uuid.uuid4(), connector, uuid.uuid4(), 1, config, secret)


GH = _cred("github", {"auth": "token", "token": "github_pat_" + "t" * 30}, {"org": "acme"})
ENTRA = _cred(
    "entra",
    {"auth": "client_secret", "client_id": DIRECTORY, "client_secret": "s3cret-value"},
    {"directory_id": DIRECTORY},
)
AZURE = _cred(
    "azure",
    {"auth": "client_secret", "client_id": DIRECTORY, "client_secret": "s3cret-value"},
    {"directory_id": DIRECTORY, "subscription_id": SUB},
)


def test_every_catalog_tool_has_a_handler() -> None:
    assert set(HANDLERS) == set(TOOLS)


def test_servers_never_share_clients_or_cache_tokens() -> None:
    """Module-level HTTP clients or cached tokens could carry one tenant's credential to another."""
    root = Path(__file__).parents[1] / "src" / "raas_mcp"
    for path in [*root.glob("servers/*.py"), root / "context.py", root / "gateway.py"]:
        tree = ast.parse(path.read_text())
        for node in tree.body:
            if isinstance(node, ast.Assign | ast.AnnAssign) and node.value is not None:
                src = ast.unparse(node.value)
                assert "Client(" not in src, f"{path.name}: module-level client {src}"
                assert "http_client(" not in src, f"{path.name}: module-level client {src}"
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                for deco in node.decorator_list:
                    name = ast.unparse(deco)
                    assert "cache" not in name, f"{path.name}:{node.name} is cached ({name})"


@respx.mock
async def test_github_org_settings_and_auth_header() -> None:
    route = respx.get("https://api.github.com/orgs/acme").mock(
        return_value=httpx.Response(
            200,
            json={
                "two_factor_requirement_enabled": True,
                "default_repository_permission": "write",
                "secret_scanning_enabled_for_new_repositories": True,
                "secret_scanning_push_protection_enabled_for_new_repositories": False,
            },
        )
    )
    with bound(GH):
        settings = await github.org_security_settings({})
        scanning = await github.secret_scanning_status({})
    assert route.calls[0].request.headers["authorization"] == f"Bearer {GH.secret['token']}"
    assert [(e.value, e.passing) for e in settings] == [(True, True), ("write", False)]
    assert [e.passing for e in scanning] == [True, False]
    assert all(e.connector == "github" for e in settings)


@respx.mock
async def test_github_branch_protection_counts_unprotected_repos() -> None:
    respx.get("https://api.github.com/orgs/acme/repos").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"name": "api", "default_branch": "main"},
                {"name": "web", "default_branch": "trunk"},
                {"name": "old", "default_branch": "main", "archived": True},
                {"name": "docs", "default_branch": "main"},
            ],
        )
    )
    respx.get("https://api.github.com/repos/acme/api/branches/main/protection").mock(
        return_value=httpx.Response(
            200, json={"required_pull_request_reviews": {"required_approving_review_count": 2}}
        )
    )
    respx.get("https://api.github.com/repos/acme/web/branches/trunk/protection").mock(
        return_value=httpx.Response(404, json={"message": "Branch not protected"})
    )
    respx.get("https://api.github.com/repos/acme/docs/branches/main/protection").mock(
        return_value=httpx.Response(200, json={"required_pull_request_reviews": None})
    )
    with bound(GH):
        [ev] = await github.branch_protection({})
        [one] = await github.branch_protection({"repo": "api"})
    assert ev.passing is False
    assert ev.value["protected"] == 1
    assert ev.value["unprotected_repos"] == ["web", "docs"]
    assert one.passing is True
    assert one.value["required_reviews"] == 2


@respx.mock
async def test_github_dependabot_summary_pages_and_counts() -> None:
    page1 = [{"security_advisory": {"severity": "high"}}] * 100
    page2 = [{"security_advisory": {"severity": "low"}}] * 3
    respx.get("https://api.github.com/orgs/acme/dependabot/alerts", params={"page": "1"}).mock(
        return_value=httpx.Response(200, json=page1)
    )
    respx.get("https://api.github.com/orgs/acme/dependabot/alerts", params={"page": "2"}).mock(
        return_value=httpx.Response(200, json=page2)
    )
    with bound(GH):
        [ev] = await github.dependabot_alert_summary({})
    assert ev.value == {"critical": 0, "high": 100, "medium": 0, "low": 3}
    assert ev.passing is False


@respx.mock
async def test_upstream_401_is_reported_as_a_credential_problem() -> None:
    respx.get("https://api.github.com/orgs/acme").mock(return_value=httpx.Response(401))
    with bound(GH), pytest.raises(UpstreamError) as err:
        await github.org_security_settings({})
    assert err.value.auth


def _token_route() -> respx.Route:
    return respx.post(f"https://login.microsoftonline.com/{DIRECTORY}/oauth2/v2.0/token").mock(
        return_value=httpx.Response(200, json={"access_token": "graph-token-123"})
    )


@respx.mock
async def test_entra_mfa_via_conditional_access_and_fresh_token_per_call() -> None:
    token = _token_route()
    respx.get(
        "https://graph.microsoft.com/v1.0/policies/identitySecurityDefaultsEnforcementPolicy"
    ).mock(return_value=httpx.Response(200, json={"isEnabled": False}))
    respx.get("https://graph.microsoft.com/v1.0/identity/conditionalAccess/policies").mock(
        return_value=httpx.Response(
            200,
            json={
                "value": [
                    {
                        "displayName": "MFA everyone",
                        "state": "enabled",
                        "conditions": {
                            "users": {"includeUsers": ["All"]},
                            "applications": {"includeApplications": ["All"]},
                        },
                        "grantControls": {"builtInControls": ["mfa"]},
                    },
                    {"displayName": "Report only", "state": "enabledForReportingButNotEnforced"},
                ]
            },
        )
    )
    with bound(ENTRA):
        [mfa] = await microsoft.mfa_enforcement({})
        [policies] = await microsoft.conditional_access_policies({})
    assert mfa.passing is True
    assert mfa.value["policies"] == ["MFA everyone"]
    assert [p["name"] for p in policies.value] == ["MFA everyone"]
    assert token.call_count == 2  # no token cache
    form = token.calls[0].request.content.decode()
    assert "client_credentials" in form
    assert "graph.microsoft.com" in form


@respx.mock
async def test_entra_mfa_not_enforced() -> None:
    _token_route()
    respx.get(
        "https://graph.microsoft.com/v1.0/policies/identitySecurityDefaultsEnforcementPolicy"
    ).mock(return_value=httpx.Response(200, json={"isEnabled": False}))
    respx.get("https://graph.microsoft.com/v1.0/identity/conditionalAccess/policies").mock(
        return_value=httpx.Response(200, json={"value": []})
    )
    with bound(ENTRA):
        [mfa] = await microsoft.mfa_enforcement({})
    assert mfa.passing is False


@respx.mock
async def test_azure_storage_and_policy() -> None:
    _token_route()
    respx.get(
        f"https://management.azure.com/subscriptions/{SUB}/providers/Microsoft.Storage/storageAccounts"
    ).mock(
        return_value=httpx.Response(
            200,
            json={
                "value": [
                    {
                        "name": "good",
                        "properties": {
                            "minimumTlsVersion": "TLS1_2",
                            "supportsHttpsTrafficOnly": True,
                            "encryption": {"services": {"blob": {"enabled": True}}},
                        },
                    },
                    {
                        "name": "legacy",
                        "properties": {
                            "minimumTlsVersion": "TLS1_0",
                            "encryption": {"services": {"blob": {"enabled": True}}},
                        },
                    },
                ]
            },
        )
    )
    respx.post(
        f"https://management.azure.com/subscriptions/{SUB}/providers/Microsoft.PolicyInsights/policyStates/latest/summarize"
    ).mock(
        return_value=httpx.Response(
            200, json={"value": [{"results": {"nonCompliantResources": 3}}]}
        )
    )
    with bound(AZURE):
        at_rest, tls = await microsoft.storage_encryption_summary({})
        [policy] = await microsoft.policy_compliance({})
    assert at_rest.passing is True
    assert tls.passing is False
    assert tls.value["weak"] == ["legacy"]
    assert policy.value == 3
    assert policy.passing is False


@respx.mock
async def test_azure_key_rotation_ignores_non_keyvault_urls() -> None:
    _token_route()
    respx.get(
        f"https://management.azure.com/subscriptions/{SUB}/providers/Microsoft.KeyVault/vaults"
    ).mock(
        return_value=httpx.Response(
            200,
            json={
                "value": [
                    {"name": "kv1", "properties": {"vaultUri": "https://kv1.vault.azure.net/"}},
                    {"name": "evil", "properties": {"vaultUri": "https://attacker.example/"}},
                ]
            },
        )
    )
    respx.get("https://kv1.vault.azure.net/keys").mock(
        return_value=httpx.Response(
            200,
            json={
                "value": [
                    {"kid": "https://kv1.vault.azure.net/keys/rotated"},
                    {"kid": "https://kv1.vault.azure.net/keys/stale"},
                ]
            },
        )
    )
    respx.get("https://kv1.vault.azure.net/keys/rotated/rotationpolicy").mock(
        return_value=httpx.Response(200, json={"lifetimeActions": [{"action": {"type": "Rotate"}}]})
    )
    respx.get("https://kv1.vault.azure.net/keys/stale/rotationpolicy").mock(
        return_value=httpx.Response(200, json={"lifetimeActions": [{"action": {"type": "Notify"}}]})
    )
    with bound(AZURE):
        [ev] = await microsoft.keyvault_rotation_status({})
    assert ev.value == {"keys": 2, "without_rotation": ["kv1/stale"]}
    assert ev.passing is False


async def test_fixture_scenarios_flip_the_common_gaps() -> None:
    good = _cred("entra", {"auth": "fixture", "scenario": "compliant"}, {"directory_id": DIRECTORY})
    bad = _cred("entra", {"auth": "fixture", "scenario": "gaps"}, {"directory_id": DIRECTORY})
    with bound(good):
        [ok] = await fixtures.answer("get_mfa_enforcement")
    with bound(bad):
        [gap] = await fixtures.answer("get_mfa_enforcement")
    assert ok.passing is True
    assert gap.passing is False
