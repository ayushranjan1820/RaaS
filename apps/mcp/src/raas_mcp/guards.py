"""Response redaction and size caps, a per-tenant rate limiter and the result cache."""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import OrderedDict
from typing import Any

_SECRET_PATTERNS = [
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"(?i)(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(r"(?i)(?:password|secret|token|apikey|api_key)=[^\s&\"']{6,}"),
]
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def redact_text(text: str) -> str:
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[redacted]", text)
    return _EMAIL.sub("[email]", text)


def redact(value: Any) -> Any:
    """Recursively redact secrets and email addresses in a JSON-like value."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(k): redact(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    return value


def size_of(value: Any) -> int:
    return len(json.dumps(value, default=str, separators=(",", ":")).encode())


def digest(value: Any) -> str:
    raw = json.dumps(value, default=str, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


class RateLimiter:
    """Token bucket per (tenant, connector). Per gateway replica (see the gateway LLD)."""

    def __init__(self, per_minute: int, max_keys: int = 10_000) -> None:
        self.capacity = float(per_minute)
        self.refill = per_minute / 60.0
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()
        self._max_keys = max_keys

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        tokens, at = self._buckets.pop(key, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - at) * self.refill)
        allowed = tokens >= 1.0
        self._buckets[key] = (tokens - 1.0 if allowed else tokens, now)
        while len(self._buckets) > self._max_keys:
            self._buckets.popitem(last=False)
        return allowed


class ResultCache:
    """TTL + LRU cache of redacted tool results.

    The key includes the tenant, the connector row and its credential version, so a reconnected
    or rotated credential never sees results fetched with the old one.
    """

    def __init__(self, ttl_seconds: float, max_entries: int = 5_000) -> None:
        self.ttl = ttl_seconds
        self._entries: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._max = max_entries

    @staticmethod
    def key(
        tenant_id: str, connector_id: str, credential_version: int, tool: str, args: dict[str, Any]
    ) -> str:
        return f"{tenant_id}:{connector_id}:{credential_version}:{tool}:{digest(args)}"

    def get(self, key: str, now: float | None = None) -> Any | None:
        now = time.monotonic() if now is None else now
        hit = self._entries.get(key)
        if hit is None:
            return None
        expires, value = hit
        if expires <= now:
            del self._entries[key]
            return None
        self._entries.move_to_end(key)
        return value

    def put(self, key: str, value: Any, now: float | None = None) -> None:
        if self.ttl <= 0:
            return
        now = time.monotonic() if now is None else now
        self._entries[key] = (now + self.ttl, value)
        self._entries.move_to_end(key)
        while len(self._entries) > self._max:
            self._entries.popitem(last=False)

    def clear(self) -> None:
        self._entries.clear()
