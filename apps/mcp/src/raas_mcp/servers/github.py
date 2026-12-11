"""
GitHub (read-only). Authenticates as the platform GitHub App's installation, minting a fresh
installation token for each call, or with the customer's own fine-grained read-only token.

Permissions: administration:read, security_events:read, metadata:read.
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import jwt

from raas_core.connectors import Evidence
from raas_core.settings import get_settings
from raas_mcp.context import UpstreamError, current, http_client, raise_for
from raas_mcp.servers import Handler, evidence, fixtures

API = "https://api.github.com"
MAX_REPOS = 20
MAX_ALERT_PAGES = 5


async def _token(client: httpx.AsyncClient) -> str:
    secret = current().secret
    if secret["auth"] == "token":
        return str(secret["token"])
    settings = get_settings()
    if not settings.github_app_id or settings.github_app_private_key is None:
        raise UpstreamError("The platform GitHub App is not configured", auth=True)
    now = int(time.time())
    app_jwt = jwt.encode(
        {"iat": now - 60, "exp": now + 540, "iss": settings.github_app_id},
        settings.github_app_private_key.get_secret_value(),
        algorithm="RS256",
    )
    res = await client.post(
        f"{API}/app/installations/{int(secret['installation_id'])}/access_tokens",
        headers={"Authorization": f"Bearer {app_jwt}", "Accept": "application/vnd.github+json"},
    )
    raise_for(res, "GitHub")
    return str(res.json()["token"])


async def _get(client: httpx.AsyncClient, token: str, path: str, **params: Any) -> httpx.Response:
    return await client.get(
        f"{API}{path}",
        params=params or None,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )


def _org() -> str:
    return str(current().config["org"])


async def org_security_settings(_: dict[str, Any]) -> list[Evidence]:
    tool = "get_org_security_settings"
    if current().auth == "fixture":
        return await fixtures.answer(tool)
    org = _org()
    async with http_client() as client:
        token = await _token(client)
        res = await _get(client, token, f"/orgs/{org}")
        raise_for(res, "GitHub")
        data = res.json()
    ref = f"https://github.com/organizations/{org}/settings/security"
    two_factor = data.get("two_factor_requirement_enabled")
    return [
        evidence(
            tool,
            "Two-factor authentication is required for all organization members",
            two_factor,
            two_factor if isinstance(two_factor, bool) else None,
            ref,
        ),
        evidence(
            tool,
            "Default repository permission for members",
            data.get("default_repository_permission"),
            data.get("default_repository_permission") in ("read", "none"),
            f"https://github.com/organizations/{org}/settings/member_privileges",
        ),
    ]


async def _repos(client: httpx.AsyncClient, token: str) -> list[dict[str, Any]]:
    wanted = set(current().config.get("repos") or [])
    res = await _get(client, token, f"/orgs/{_org()}/repos", type="all", per_page=100)
    raise_for(res, "GitHub")
    repos = [r for r in res.json() if not r.get("archived")]
    if wanted:
        repos = [r for r in repos if r.get("name") in wanted]
    return repos[:MAX_REPOS]


async def branch_protection(args: dict[str, Any]) -> list[Evidence]:
    tool = "get_branch_protection"
    if current().auth == "fixture":
        return await fixtures.answer(tool)
    protected, unprotected, reviews = 0, [], []
    async with http_client() as client:
        token = await _token(client)
        repos = await _repos(client, token)
        if args.get("repo"):
            repos = [r for r in repos if r.get("name") == args["repo"]]
        for repo in repos:
            branch = repo.get("default_branch") or "main"
            res = await _get(
                client, token, f"/repos/{_org()}/{repo['name']}/branches/{branch}/protection"
            )
            if res.status_code == 404:
                unprotected.append(repo["name"])
                continue
            raise_for(res, "GitHub")
            rules = res.json().get("required_pull_request_reviews") or {}
            count = int(rules.get("required_approving_review_count") or 0)
            if count >= 1:
                protected += 1
                reviews.append(count)
            else:
                unprotected.append(repo["name"])
    value = {
        "protected": protected,
        "unprotected": len(unprotected),
        "unprotected_repos": unprotected[:10],
        "required_reviews": min(reviews) if reviews else 0,
        "checked": protected + len(unprotected),
    }
    passing = None if value["checked"] == 0 else not unprotected
    return [
        evidence(
            tool,
            "Default branches require an approving pull-request review",
            value,
            passing,
            f"https://github.com/organizations/{_org()}/settings/repositories",
        )
    ]


async def dependabot_alert_summary(_: dict[str, Any]) -> list[Evidence]:
    tool = "list_dependabot_alert_summary"
    if current().auth == "fixture":
        return await fixtures.answer(tool)
    counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    async with http_client() as client:
        token = await _token(client)
        for page in range(1, MAX_ALERT_PAGES + 1):
            res = await _get(
                client,
                token,
                f"/orgs/{_org()}/dependabot/alerts",
                state="open",
                per_page=100,
                page=page,
            )
            raise_for(res, "GitHub")
            alerts = res.json()
            for alert in alerts:
                severity = str((alert.get("security_advisory") or {}).get("severity", "low"))
                counts[severity if severity in counts else "low"] += 1
            if len(alerts) < 100:
                break
    return [
        evidence(
            tool,
            "Open dependency alerts by severity",
            counts,
            counts["critical"] == 0 and counts["high"] == 0,
            f"https://github.com/orgs/{_org()}/security/alerts/dependabot",
        )
    ]


async def secret_scanning_status(_: dict[str, Any]) -> list[Evidence]:
    tool = "get_secret_scanning_status"
    if current().auth == "fixture":
        return await fixtures.answer(tool)
    async with http_client() as client:
        token = await _token(client)
        res = await _get(client, token, f"/orgs/{_org()}")
        raise_for(res, "GitHub")
        data = res.json()
    ref = f"https://github.com/organizations/{_org()}/settings/security_analysis"
    scanning = data.get("secret_scanning_enabled_for_new_repositories")
    push = data.get("secret_scanning_push_protection_enabled_for_new_repositories")
    return [
        evidence(
            tool,
            "Secret scanning is enabled for new repositories",
            scanning,
            scanning if isinstance(scanning, bool) else None,
            ref,
        ),
        evidence(
            tool,
            "Secret scanning push protection is enabled for new repositories",
            push,
            push if isinstance(push, bool) else None,
            ref,
        ),
    ]


HANDLERS: dict[str, Handler] = {
    "get_org_security_settings": org_security_settings,
    "get_branch_protection": branch_protection,
    "list_dependabot_alert_summary": dependabot_alert_summary,
    "get_secret_scanning_status": secret_scanning_status,
}
