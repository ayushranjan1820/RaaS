"""
Who a model call is made for: the tenant (and its LiteLLM virtual key), the run, the question
and the purpose.

Callers bind one with `calling_as(...)` around their drafting; providers read it per request to
pick the tenant's key and to tag the request for LiteLLM's spend logs. A context variable (not a
client attribute) keeps one process-wide SDK client per provider while concurrent questions of
different tenants each use their own key.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from pydantic import SecretStr


@dataclass(frozen=True, slots=True)
class Caller:
    tenant_id: uuid.UUID
    purpose: str = "run"
    run_id: uuid.UUID | None = None
    question_id: uuid.UUID | None = None
    # The tenant team's virtual key; None means the platform key (team not provisioned).
    api_key: SecretStr | None = None
    team_id: str | None = None

    def tags(self) -> list[str]:
        tags = [f"tenant:{self.tenant_id}", f"purpose:{self.purpose}"]
        if self.run_id is not None:
            tags.append(f"run:{self.run_id}")
        if self.question_id is not None:
            tags.append(f"question:{self.question_id}")
        return tags

    def metadata(self) -> dict[str, str]:
        meta = {"tenant_id": str(self.tenant_id), "purpose": self.purpose}
        if self.run_id is not None:
            meta["run_id"] = str(self.run_id)
        if self.question_id is not None:
            meta["question_id"] = str(self.question_id)
        return meta

    def headers(self) -> dict[str, str]:
        # LiteLLM reads request tags from this header on both its OpenAI-compatible endpoint
        # and the Anthropic pass-through (spend logs and per-tag reports).
        return {"x-litellm-tags": ",".join(self.tags())}


_current: ContextVar[Caller | None] = ContextVar("raas_llm_caller", default=None)


def current_caller() -> Caller | None:
    return _current.get()


@contextmanager
def calling_as(caller: Caller) -> Iterator[Caller]:
    token = _current.set(caller)
    try:
        yield caller
    finally:
        _current.reset(token)
