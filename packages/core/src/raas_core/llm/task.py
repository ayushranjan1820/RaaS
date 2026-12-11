"""
A `Task` is one kind of model call: a typed input, a typed (structured) output, a stable system
prompt and an offline implementation.

Prompt layout keeps the prompt cache hot (HLD §2.3): the system blocks are byte-stable across
calls (no ids, dates or per-question text), then the per-call user content comes last.

`offline()` is a deterministic, model-free stand-in used by the `offline` backend: keyless
local development, unit tests and CI. It must be honest rather than clever: it may abstain far
more often than a model, but it must never invent facts that are not in its input.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar

from pydantic import BaseModel

from raas_core.llm.catalog import Alias
from raas_core.llm.schema import strict_schema


class Task[I: BaseModel, O: BaseModel](ABC):
    name: ClassVar[str]
    alias: ClassVar[Alias]
    output: type[O]
    max_tokens: ClassVar[int] = 16_000

    @abstractmethod
    def system(self) -> list[str]:
        """Stable system prompt blocks; the last block is marked as a cache breakpoint."""

    @abstractmethod
    def render(self, inp: I) -> str:
        """The per-call user message."""

    @abstractmethod
    def offline(self, inp: I) -> O:
        """Deterministic output without a model (see module docstring)."""

    def schema(self, inp: I) -> dict[str, Any]:
        """The output JSON Schema; override to narrow it per call (e.g. allowed values)."""
        return strict_schema(self.output)

    def validate(self, inp: I, raw: Any) -> O:
        """Parse model JSON into the output type; raise ValueError when it is unusable."""
        return self.output.model_validate(raw)
