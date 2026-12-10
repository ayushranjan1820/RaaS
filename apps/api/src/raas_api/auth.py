"""
Bearer-token authentication.

- Shared environments: RS256 access tokens from Keycloak, verified against the realm JWKS
  (issuer + audience + expiry checked). The tenant comes from a configurable claim that the
  Keycloak Organizations mapper fills in.
- Local / tests only: HS256 tokens signed with RAAS_DEV_AUTH_SECRET (see `mint_dev_token`).
  Settings refuse to enable this outside local/test.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from functools import lru_cache

import jwt
from fastapi import Request

from raas_api.problems import Problem
from raas_core.settings import Settings, get_settings

DEV_ISSUER = "raas-dev"


@dataclass(frozen=True, slots=True)
class Principal:
    subject: str
    email: str
    name: str
    tenant_id: uuid.UUID


@lru_cache(maxsize=4)
def _jwks_client(issuer: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{issuer.rstrip('/')}/protocol/openid-connect/certs", cache_keys=True)


def _unauthorized(detail: str) -> Problem:
    return Problem(401, detail, title="Unauthorized")


def decode_token(token: str, settings: Settings) -> Principal:
    try:
        header = jwt.get_unverified_header(token)
        if settings.auth_dev_mode and header.get("alg") == "HS256":
            claims = jwt.decode(
                token,
                settings.dev_auth_secret.get_secret_value(),
                algorithms=["HS256"],
                audience=settings.oidc_audience,
                issuer=DEV_ISSUER,
                options={"require": ["exp", "sub", "aud", "iss"]},
            )
        else:
            signing_key = _jwks_client(settings.oidc_issuer).get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256", "PS256", "ES256"],
                audience=settings.oidc_audience,
                issuer=settings.oidc_issuer,
                options={"require": ["exp", "sub", "aud", "iss"]},
            )
    except jwt.ExpiredSignatureError as exc:
        raise _unauthorized("Token expired") from exc
    except (jwt.InvalidTokenError, jwt.PyJWKClientError) as exc:
        raise _unauthorized("Invalid token") from exc

    raw_tenant = claims.get(settings.oidc_tenant_claim)
    try:
        tenant_id = uuid.UUID(str(raw_tenant))
    except (TypeError, ValueError) as exc:
        raise Problem(403, "Token is not bound to a workspace", title="Forbidden") from exc

    return Principal(
        subject=str(claims["sub"]),
        email=str(claims.get("email", "")),
        name=str(claims.get("name") or claims.get("preferred_username") or claims.get("email", "")),
        tenant_id=tenant_id,
    )


def bearer_principal(request: Request) -> Principal:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise _unauthorized("Bearer token required")
    return decode_token(token, get_settings())


def mint_dev_token(
    *,
    subject: str,
    tenant_id: uuid.UUID,
    email: str,
    name: str,
    settings: Settings | None = None,
    ttl_seconds: int = 3600,
) -> str:
    """Local/test helper: a token the API accepts only when RAAS_AUTH_DEV_MODE=true."""
    settings = settings or get_settings()
    if not settings.auth_dev_mode:
        raise RuntimeError("Dev tokens require RAAS_AUTH_DEV_MODE=true (local/test only)")
    now = int(time.time())
    return jwt.encode(
        {
            "iss": DEV_ISSUER,
            "aud": settings.oidc_audience,
            "sub": subject,
            "email": email,
            "name": name,
            settings.oidc_tenant_claim: str(tenant_id),
            "iat": now,
            "exp": now + ttl_seconds,
        },
        settings.dev_auth_secret.get_secret_value(),
        algorithm="HS256",
    )
