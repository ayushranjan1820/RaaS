"""
The credential of the call in flight, held in a context variable.

Connector servers read the credential only through `current()`, and build their HTTP clients per
call. Module-level clients and token caches are banned (tests/test_no_shared_clients.py), so one
tenant's credential can never be reused for another tenant's call, even under concurrency.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass(frozen=True, slots=True)
class CallCredential:
    tenant_id: uuid.UUID
    connector: str
    connector_id: uuid.UUID
    credential_version: int
    config: dict[str, Any]
    secret: dict[str, Any] = field(repr=False)

    @property
    def auth(self) -> str:
        return str(self.secret.get("auth"))


_current: ContextVar[CallCredential | None] = ContextVar("raas_mcp_credential", default=None)


def current() -> CallCredential:
    cred = _current.get()
    if cred is None:
        raise RuntimeError("No connector credential is bound to this call")
    return cred


@contextmanager
def bound(cred: CallCredential) -> Iterator[None]:
    token = _current.set(cred)
    try:
        yield
    finally:
        _current.reset(token)


def http_client(timeout: float = 15.0, **kwargs: Any) -> httpx.AsyncClient:
    """A fresh client for one call. No redirects to other hosts, no shared connection pool."""
    return httpx.AsyncClient(timeout=timeout, follow_redirects=False, **kwargs)


class UpstreamError(Exception):
    """The live system refused or failed the call. `auth` marks credential problems."""

    def __init__(self, message: str, *, auth: bool = False) -> None:
        super().__init__(message)
        self.auth = auth


def raise_for(response: httpx.Response, system: str) -> None:
    if response.status_code in (401, 403):
        raise UpstreamError(
            f"{system} refused the credential ({response.status_code}); "
            "reconnect it or grant the documented read scope",
            auth=True,
        )
    if response.status_code >= 400:
        raise UpstreamError(f"{system} returned {response.status_code}")
