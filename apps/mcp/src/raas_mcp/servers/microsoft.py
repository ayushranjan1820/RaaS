"""
Microsoft Entra ID (Graph) and Azure (Resource Manager, Key Vault data plane), read-only.

Both authenticate with the client-credentials flow against the customer's directory: as the
admin-consented platform app, or as the customer's own app registration. A token is requested
for every call and never cached.

Entra permissions: Graph Policy.Read.All and Directory.Read.All (application, admin consent).
Azure roles: Reader and Security Reader on the subscription, plus Key Vault Reader for rotation.
"""

from __future__ import annotations

from typing import Any

import httpx

from raas_core.connectors import Evidence
from raas_core.settings import get_settings
from raas_mcp.context import UpstreamError, current, http_client, raise_for
from raas_mcp.servers import Handler, evidence, fixtures

GRAPH = "https://graph.microsoft.com/v1.0"
ARM = "https://management.azure.com"
MAX_VAULTS = 10
MAX_KEYS = 25
NEVER_EXPIRES = 2147483647


async def _token(client: httpx.AsyncClient, scope: str) -> str:
    cred = current()
    if cred.auth == "client_secret":
        client_id, client_secret = cred.secret["client_id"], cred.secret["client_secret"]
    else:
        settings = get_settings()
        if not settings.entra_app_client_id or settings.entra_app_client_secret is None:
            raise UpstreamError("The platform Entra app is not configured", auth=True)
        client_id = settings.entra_app_client_id
        client_secret = settings.entra_app_client_secret.get_secret_value()
    directory = cred.config["directory_id"]
    res = await client.post(
        f"https://login.microsoftonline.com/{directory}/oauth2/v2.0/token",
        data={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": scope,
        },
    )
    if res.status_code in (400, 401):
        raise UpstreamError("Microsoft identity platform refused the app credential", auth=True)
    raise_for(res, "Microsoft identity platform")
    return str(res.json()["access_token"])


async def _get(client: httpx.AsyncClient, token: str, url: str, **params: Any) -> dict[str, Any]:
    res = await client.get(url, params=params or None, headers={"Authorization": f"Bearer {token}"})
    raise_for(res, "Microsoft Graph" if url.startswith(GRAPH) else "Azure")
    data: dict[str, Any] = res.json()
    return data


# --- Entra --------------------------------------------------------------------------------------

ENTRA_CA = (
    "https://entra.microsoft.com/#view/Microsoft_AAD_ConditionalAccess/ConditionalAccessBlade"
)


def _requires_mfa_for_everyone(policy: dict[str, Any]) -> bool:
    if policy.get("state") != "enabled":
        return False
    users = (policy.get("conditions") or {}).get("users") or {}
    apps = (policy.get("conditions") or {}).get("applications") or {}
    controls = (policy.get("grantControls") or {}).get("builtInControls") or []
    return (
        "All" in (users.get("includeUsers") or [])
        and "All" in (apps.get("includeApplications") or [])
        and "mfa" in controls
    )


async def mfa_enforcement(_: dict[str, Any]) -> list[Evidence]:
    tool = "get_mfa_enforcement"
    if current().auth == "fixture":
        return await fixtures.answer(tool)
    async with http_client() as client:
        token = await _token(client, "https://graph.microsoft.com/.default")
        defaults = await _get(
            client, token, f"{GRAPH}/policies/identitySecurityDefaultsEnforcementPolicy"
        )
        policies = (await _get(client, token, f"{GRAPH}/identity/conditionalAccess/policies")).get(
            "value", []
        )
    via_defaults = bool(defaults.get("isEnabled"))
    via_policy = [p.get("displayName") for p in policies if _requires_mfa_for_everyone(p)]
    enforced = via_defaults or bool(via_policy)
    return [
        evidence(
            tool,
            "Multi-factor authentication is enforced for all users",
            {"enforced": enforced, "security_defaults": via_defaults, "policies": via_policy[:5]},
            enforced,
            ENTRA_CA,
        )
    ]


async def conditional_access_policies(_: dict[str, Any]) -> list[Evidence]:
    tool = "list_conditional_access_policies"
    if current().auth == "fixture":
        return await fixtures.answer(tool)
    async with http_client() as client:
        token = await _token(client, "https://graph.microsoft.com/.default")
        policies = (await _get(client, token, f"{GRAPH}/identity/conditionalAccess/policies")).get(
            "value", []
        )
    enabled = [
        {
            "name": p.get("displayName"),
            "controls": (p.get("grantControls") or {}).get("builtInControls") or [],
        }
        for p in policies
        if p.get("state") == "enabled"
    ]
    return [evidence(tool, "Enabled conditional access policies", enabled[:20], None, ENTRA_CA)]


async def password_policy(_: dict[str, Any]) -> list[Evidence]:
    tool = "get_password_policy"
    if current().auth == "fixture":
        return await fixtures.answer(tool)
    async with http_client() as client:
        token = await _token(client, "https://graph.microsoft.com/.default")
        domains = (await _get(client, token, f"{GRAPH}/domains")).get("value", [])
    verified = [d for d in domains if d.get("isVerified")]
    periods = sorted(
        {int(d.get("passwordValidityPeriodInDays") or NEVER_EXPIRES) for d in verified}
    )
    never = bool(periods) and all(p >= NEVER_EXPIRES for p in periods)
    return [
        evidence(
            tool,
            "Passwords are set never to expire (NIST 800-63B)",
            {"never_expire": never, "validity_days": [p for p in periods if p < NEVER_EXPIRES]},
            None,
            "https://entra.microsoft.com/#view/Microsoft_AAD_IAM/PasswordPolicies",
        )
    ]


# --- Azure --------------------------------------------------------------------------------------


def _sub() -> str:
    return str(current().config["subscription_id"])


def _portal(path: str) -> str:
    return f"https://portal.azure.com/#resource/subscriptions/{_sub()}/{path}"


async def defender_secure_score(_: dict[str, Any]) -> list[Evidence]:
    tool = "get_defender_secure_score"
    if current().auth == "fixture":
        return await fixtures.answer(tool)
    async with http_client() as client:
        token = await _token(client, f"{ARM}/.default")
        data = await _get(
            client,
            token,
            f"{ARM}/subscriptions/{_sub()}/providers/Microsoft.Security/secureScores/ascScore",
            **{"api-version": "2020-01-01"},
        )
    score = ((data.get("properties") or {}).get("score") or {}).get("percentage")
    return [
        evidence(
            tool, "Microsoft Defender for Cloud secure score", score, None, _portal("securityScore")
        )
    ]


async def storage_encryption_summary(_: dict[str, Any]) -> list[Evidence]:
    tool = "get_storage_encryption_summary"
    if current().auth == "fixture":
        return await fixtures.answer(tool)
    async with http_client() as client:
        token = await _token(client, f"{ARM}/.default")
        accounts = (
            await _get(
                client,
                token,
                f"{ARM}/subscriptions/{_sub()}/providers/Microsoft.Storage/storageAccounts",
                **{"api-version": "2023-05-01"},
            )
        ).get("value", [])
    unencrypted, weak_tls = [], []
    for account in accounts:
        props = account.get("properties") or {}
        blob = ((props.get("encryption") or {}).get("services") or {}).get("blob") or {}
        if blob.get("enabled") is False:
            unencrypted.append(account.get("name"))
        tls = str(props.get("minimumTlsVersion") or "TLS1_0")
        if tls < "TLS1_2" or props.get("supportsHttpsTrafficOnly") is False:
            weak_tls.append(account.get("name"))
    known = bool(accounts)
    return [
        evidence(
            tool,
            "All storage accounts encrypt data at rest",
            {"accounts": len(accounts), "unencrypted": unencrypted[:10]},
            (not unencrypted) if known else None,
            _portal("storageAccounts"),
        ),
        evidence(
            tool,
            "All storage accounts require HTTPS with TLS 1.2 or later",
            {"accounts": len(accounts), "weak": weak_tls[:10]},
            (not weak_tls) if known else None,
            _portal("storageAccounts"),
        ),
    ]


async def policy_compliance(_: dict[str, Any]) -> list[Evidence]:
    tool = "get_policy_compliance"
    if current().auth == "fixture":
        return await fixtures.answer(tool)
    async with http_client() as client:
        token = await _token(client, f"{ARM}/.default")
        res = await client.post(
            f"{ARM}/subscriptions/{_sub()}/providers/Microsoft.PolicyInsights/policyStates/latest/summarize",
            params={"api-version": "2019-10-01"},
            headers={"Authorization": f"Bearer {token}"},
        )
        raise_for(res, "Azure")
        summary = (res.json().get("value") or [{}])[0]
    noncompliant = int((summary.get("results") or {}).get("nonCompliantResources") or 0)
    return [
        evidence(
            tool,
            "Non-compliant resources under Azure Policy",
            noncompliant,
            noncompliant == 0,
            _portal("policyCompliance"),
        )
    ]


async def keyvault_rotation_status(_: dict[str, Any]) -> list[Evidence]:
    tool = "get_keyvault_rotation_status"
    if current().auth == "fixture":
        return await fixtures.answer(tool)
    without: list[str] = []
    checked = 0
    async with http_client() as client:
        arm = await _token(client, f"{ARM}/.default")
        vaults = (
            await _get(
                client,
                arm,
                f"{ARM}/subscriptions/{_sub()}/providers/Microsoft.KeyVault/vaults",
                **{"api-version": "2023-07-01"},
            )
        ).get("value", [])[:MAX_VAULTS]
        if vaults:
            data_token = await _token(client, "https://vault.azure.net/.default")
            for vault in vaults:
                uri = str((vault.get("properties") or {}).get("vaultUri") or "").rstrip("/")
                if not uri.startswith("https://") or not uri.endswith(".vault.azure.net"):
                    continue  # never follow a URL that is not a Key Vault endpoint
                keys = (
                    await _get(client, data_token, f"{uri}/keys", **{"api-version": "7.4"})
                ).get("value", [])[:MAX_KEYS]
                for key in keys:
                    name = str(key.get("kid", "")).rsplit("/", 1)[-1]
                    if not name:
                        continue
                    checked += 1
                    policy = await _get(
                        client,
                        data_token,
                        f"{uri}/keys/{name}/rotationpolicy",
                        **{"api-version": "7.4"},
                    )
                    actions = policy.get("lifetimeActions") or []
                    if not any(
                        (a.get("action") or {}).get("type", "").lower() == "rotate" for a in actions
                    ):
                        without.append(f"{vault.get('name')}/{name}")
    return [
        evidence(
            tool,
            "All Key Vault keys have a rotation policy",
            {"keys": checked, "without_rotation": without[:10]},
            (not without) if checked else None,
            _portal("keyVaults"),
        )
    ]


ENTRA: dict[str, Handler] = {
    "get_mfa_enforcement": mfa_enforcement,
    "list_conditional_access_policies": conditional_access_policies,
    "get_password_policy": password_policy,
}
AZURE: dict[str, Handler] = {
    "get_defender_secure_score": defender_secure_score,
    "get_storage_encryption_summary": storage_encryption_summary,
    "get_policy_compliance": policy_compliance,
    "get_keyvault_rotation_status": keyvault_rotation_status,
}
