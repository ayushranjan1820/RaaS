"""
Run-scoped tokens for the MCP gateway (Ed25519-signed JWTs).

A token names the tenant, the run (if any), the connectors the holder may use and `scope=read`.
The backend mints them and the gateway verifies them with the public key only. Tokens are minted
per question with a short lifetime and never stored, so a leaked job row carries no credential.

Local and test environments derive a shared dev key pair from `RAAS_DEV_AUTH_SECRET`, so the
API, worker and gateway work together with no key setup. Shared environments must configure
`RAAS_MCP_TOKEN_PRIVATE_KEY` (backend) and `RAAS_MCP_TOKEN_PUBLIC_KEY` (gateway).
"""

from __future__ import annotations

import hashlib
import time
import uuid
from dataclasses import dataclass

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from jwt.algorithms import OKPAlgorithm

from raas_core.settings import Environment, Settings, get_settings

ISSUER = "raas-backend"
AUDIENCE = "raas-mcp-gateway"
# "Ed25519" is the fully specified JOSE name (RFC 9864); "EdDSA" is deprecated. PyJWT only knows
# the old name, so register its Ed25519 implementation under the new one.
ALGORITHM = "Ed25519"
if ALGORITHM not in jwt.algorithms.get_default_algorithms():
    jwt.register_algorithm(ALGORITHM, OKPAlgorithm())


class RunTokenError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class RunClaims:
    tenant_id: uuid.UUID
    run_id: uuid.UUID | None
    connectors: frozenset[str]
    purpose: str  # "run" (drafting), "check" (connection test), "preview"


def _dev_private_key(settings: Settings) -> Ed25519PrivateKey:
    if settings.environment not in (Environment.LOCAL, Environment.TEST):
        raise RunTokenError("Set RAAS_MCP_TOKEN_PRIVATE_KEY / RAAS_MCP_TOKEN_PUBLIC_KEY")
    seed = hashlib.sha256(
        b"raas-mcp-dev-key:" + settings.dev_auth_secret.get_secret_value().encode()
    ).digest()
    return Ed25519PrivateKey.from_private_bytes(seed)


def private_key_pem(settings: Settings | None = None) -> bytes:
    settings = settings or get_settings()
    if settings.mcp_token_private_key is not None:
        return settings.mcp_token_private_key.get_secret_value().encode()
    return _dev_private_key(settings).private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def public_key_pem(settings: Settings | None = None) -> str:
    settings = settings or get_settings()
    if settings.mcp_token_public_key:
        return settings.mcp_token_public_key
    return (
        _dev_private_key(settings)
        .public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )


def mint(
    tenant_id: uuid.UUID,
    connectors: set[str] | frozenset[str],
    *,
    run_id: uuid.UUID | None = None,
    purpose: str = "run",
    ttl_seconds: int = 600,
    settings: Settings | None = None,
) -> str:
    settings = settings or get_settings()
    now = int(time.time())
    ttl = min(ttl_seconds, settings.mcp_token_ttl_seconds)
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": f"{purpose}:{run_id or tenant_id}",
        "iat": now,
        "nbf": now - 5,
        "exp": now + ttl,
        "jti": uuid.uuid4().hex,
        "scope": "read",
        "tenant_id": str(tenant_id),
        "run_id": str(run_id) if run_id else None,
        "connectors": sorted(connectors),
        "purpose": purpose,
    }
    return jwt.encode(claims, private_key_pem(settings), algorithm=ALGORITHM)


def claims_from(payload: dict[str, object]) -> RunClaims:
    """Interpret already-verified claims (signature, exp, iss and aud checked by the caller)."""
    if payload.get("scope") != "read":
        raise RunTokenError("Token is not read-scoped")
    try:
        tenant_id = uuid.UUID(str(payload["tenant_id"]))
        run = payload.get("run_id")
        connectors = payload.get("connectors") or []
        if not isinstance(connectors, list):
            raise TypeError("connectors")
        return RunClaims(
            tenant_id=tenant_id,
            run_id=uuid.UUID(str(run)) if run else None,
            connectors=frozenset(str(c) for c in connectors),
            purpose=str(payload.get("purpose") or "run"),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise RunTokenError("Malformed run token") from exc


def verify(token: str, settings: Settings | None = None) -> RunClaims:
    settings = settings or get_settings()
    try:
        payload = jwt.decode(
            token,
            public_key_pem(settings),
            algorithms=[ALGORITHM],
            audience=AUDIENCE,
            issuer=ISSUER,
            options={"require": ["exp", "iat", "aud", "iss", "tenant_id"]},
        )
    except jwt.PyJWTError as exc:
        raise RunTokenError(f"Invalid run token: {exc}") from exc
    return claims_from(payload)
