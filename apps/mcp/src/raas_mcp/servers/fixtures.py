"""
Canned responses for fixture connectors (local, test and evals only; no network).

`compliant` describes a well-run tenant. `gaps` flips the controls that questionnaires most often
over-claim (MFA, branch protection, storage TLS, key rotation), so contradiction handling can be
exercised end to end.
"""

from __future__ import annotations

from typing import Any

from raas_core.connectors import Evidence
from raas_mcp.context import current
from raas_mcp.servers import evidence


def _row(tool: str, compliant: bool) -> list[tuple[str, Any, bool | None, str]]:
    cfg = current().config
    org = cfg.get("org", "example-org")
    sub = cfg.get("subscription_id", "00000000-0000-0000-0000-000000000000")
    gh = f"https://github.com/organizations/{org}/settings"
    az = f"https://portal.azure.com/#resource/subscriptions/{sub}"
    entra = "https://entra.microsoft.com/#view/Microsoft_AAD_ConditionalAccess"
    rows: dict[str, list[tuple[str, Any, bool | None, str]]] = {
        "get_org_security_settings": [
            (
                "Two-factor authentication is required for all organization members",
                compliant,
                compliant,
                f"{gh}/security",
            ),
            ("Default repository permission for members", "read", True, f"{gh}/member_privileges"),
        ],
        "get_branch_protection": [
            (
                "Default branches require an approving pull-request review",
                {"protected": 12, "unprotected": 0 if compliant else 3, "required_reviews": 1},
                compliant,
                f"{gh}/repositories",
            ),
        ],
        "list_dependabot_alert_summary": [
            (
                "Open dependency alerts by severity",
                {"critical": 0, "high": 0 if compliant else 2, "medium": 4, "low": 9},
                compliant,
                f"{gh}/security_analysis",
            ),
        ],
        "get_secret_scanning_status": [
            (
                "Secret scanning is enabled for new repositories",
                True,
                True,
                f"{gh}/security_analysis",
            ),
            (
                "Secret scanning push protection is enabled for new repositories",
                compliant,
                compliant,
                f"{gh}/security_analysis",
            ),
        ],
        "get_mfa_enforcement": [
            (
                "Multi-factor authentication is enforced for all users",
                compliant,
                compliant,
                f"{entra}/PoliciesList",
            ),
        ],
        "list_conditional_access_policies": [
            (
                "Enabled conditional access policies",
                [{"name": "Require MFA for all users", "controls": ["mfa"]}] if compliant else [],
                None,
                f"{entra}/PoliciesList",
            ),
        ],
        "get_password_policy": [
            (
                "Passwords are set never to expire (NIST 800-63B)",
                True,
                None,
                "https://entra.microsoft.com/#view/Microsoft_AAD_IAM/PasswordPolicies",
            ),
        ],
        "get_defender_secure_score": [
            (
                "Microsoft Defender for Cloud secure score",
                0.82 if compliant else 0.54,
                None,
                f"{az}/securityScore",
            ),
        ],
        "get_storage_encryption_summary": [
            ("All storage accounts encrypt data at rest", True, True, f"{az}/storageAccounts"),
            (
                "All storage accounts require HTTPS with TLS 1.2 or later",
                compliant,
                compliant,
                f"{az}/storageAccounts",
            ),
        ],
        "get_policy_compliance": [
            (
                "Non-compliant resources under Azure Policy",
                0 if compliant else 7,
                compliant,
                f"{az}/policyCompliance",
            ),
        ],
        "get_keyvault_rotation_status": [
            ("All Key Vault keys have a rotation policy", compliant, compliant, f"{az}/keyVaults"),
        ],
    }
    return rows[tool]


async def answer(tool: str) -> list[Evidence]:
    compliant = current().secret.get("scenario", "compliant") == "compliant"
    return [evidence(tool, *row) for row in _row(tool, compliant)]
