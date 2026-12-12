"""
Provider adapters. Each sends one structured-output request for a route and returns the parsed
JSON plus token usage, or raises a `ProviderError` that tells the client whether to try the next
route.

- `AnthropicProvider` uses the official `anthropic` SDK against LiteLLM's Anthropic pass-through
  (`{litellm}/anthropic`), so Claude-native features keep working: `output_config.format`
  structured outputs, explicit effort, prompt caching and server-side refusal fallbacks.
- `OpenAIProvider` uses the official `openai` SDK against LiteLLM's OpenAI-compatible endpoint
  for Azure OpenAI (and OpenAI direct) deployments, with strict `json_schema` output.
- `OfflineProvider` runs the task's deterministic `offline()` implementation.

Prompts and outputs are customer security content: nothing here logs them.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

import anthropic
import openai

from raas_core.llm.caller import Caller, current_caller
from raas_core.llm.catalog import Route
from raas_core.settings import Settings

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass(frozen=True, slots=True)
class ProviderResult:
    data: Any
    usage: Usage
    served_model: str
    server_fallback: bool = False
    request_id: str | None = None


@dataclass(slots=True)
class ProviderError(Exception):
    """A route failed. `usage` is what the failed call still consumed (refusals are billed)."""

    kind: str  # unavailable | refusal | invalid_output | rejected | budget
    detail: str
    usage: Usage = field(default_factory=Usage)
    served_model: str | None = None

    def __str__(self) -> str:
        return f"{self.kind}: {self.detail}"


@dataclass(frozen=True, slots=True)
class Prompt:
    system: list[str]
    user: str
    schema: dict[str, Any]
    schema_name: str
    max_tokens: int


class Provider(Protocol):
    async def complete(self, route: Route, prompt: Prompt) -> ProviderResult: ...

    async def close(self) -> None: ...


def _litellm_key(settings: Settings) -> str:
    # LiteLLM authenticates its own virtual key; provider keys stay inside the proxy.
    return settings.litellm_api_key.get_secret_value() if settings.litellm_api_key else "unset"


def _budget_refusal(exc: Exception) -> bool:
    """LiteLLM refusing a call because a key's or team's spend cap is reached."""
    text = str(getattr(exc, "body", "") or "") + " " + str(exc)
    lowered = text.lower()
    return "exceededbudget" in lowered.replace(" ", "") or (
        "budget" in lowered and "exceeded" in lowered
    )


def _status_error(exc: Exception, status: int) -> ProviderError:
    if status in (400, 429) and _budget_refusal(exc):
        return ProviderError("budget", "LiteLLM spend cap reached")
    kind = "unavailable" if status >= 500 else "rejected"
    return ProviderError(kind, f"HTTP {status}")


def _scoped[C: (anthropic.AsyncAnthropic, openai.AsyncOpenAI)](
    client: C, caller: Caller | None
) -> C:
    """The shared client, or a copy (same connection pool) using the tenant team's key."""
    if caller is None or caller.api_key is None:
        return client
    return client.with_options(api_key=caller.api_key.get_secret_value())


def _parse_json(text: str, served: str, usage: Usage) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProviderError("invalid_output", "response is not JSON", usage, served) from exc


class AnthropicProvider:
    def __init__(self, settings: Settings, client: anthropic.AsyncAnthropic | None = None) -> None:
        self._fallbacks = settings.llm_anthropic_server_fallbacks
        self._client = client or anthropic.AsyncAnthropic(
            base_url=settings.litellm_base_url.rstrip("/") + "/anthropic",
            api_key=_litellm_key(settings),
            timeout=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
        )

    async def complete(self, route: Route, prompt: Prompt) -> ProviderResult:
        system: list[dict[str, Any]] = [{"type": "text", "text": block} for block in prompt.system]
        if system:
            system[-1]["cache_control"] = {"type": "ephemeral"}
        output_config: dict[str, Any] = {"format": {"type": "json_schema", "schema": prompt.schema}}
        if route.effort:
            output_config["effort"] = route.effort
        kwargs: dict[str, Any] = {
            "model": route.model,
            "max_tokens": prompt.max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": prompt.user}],
            "output_config": output_config,
        }
        caller = current_caller()
        client = _scoped(self._client, caller)
        if caller is not None:
            kwargs["extra_headers"] = caller.headers()
        try:
            if route.server_fallbacks and self._fallbacks:
                message: Any = await client.beta.messages.create(
                    **kwargs, betas=[FALLBACK_BETA], fallbacks="default"
                )
            else:
                message = await client.messages.create(**kwargs)
        except anthropic.APIConnectionError as exc:
            raise ProviderError("unavailable", type(exc).__name__) from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code == 429 and not _budget_refusal(exc):
                raise ProviderError("unavailable", type(exc).__name__) from exc
            raise _status_error(exc, exc.status_code) from exc

        u = message.usage
        usage = Usage(
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read_tokens=getattr(u, "cache_read_input_tokens", None) or 0,
            cache_write_tokens=getattr(u, "cache_creation_input_tokens", None) or 0,
        )
        served = str(message.model)
        if message.stop_reason == "refusal":
            details = getattr(message, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            raise ProviderError("refusal", f"category={category}", usage, served)
        if message.stop_reason == "max_tokens":
            raise ProviderError("invalid_output", "hit max_tokens", usage, served)
        text = next((b.text for b in message.content if b.type == "text"), None)
        if text is None:
            raise ProviderError("invalid_output", "no text block", usage, served)
        fallback = any(getattr(b, "type", None) == "fallback" for b in message.content)
        return ProviderResult(
            _parse_json(text, served, usage),
            usage,
            served,
            server_fallback=fallback,
            request_id=getattr(message, "_request_id", None),
        )

    async def close(self) -> None:
        await self._client.close()


class OpenAIProvider:
    def __init__(self, settings: Settings, client: openai.AsyncOpenAI | None = None) -> None:
        self._client = client or openai.AsyncOpenAI(
            base_url=settings.litellm_base_url.rstrip("/") + "/v1",
            api_key=_litellm_key(settings),
            timeout=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
        )

    async def complete(self, route: Route, prompt: Prompt) -> ProviderResult:
        messages: list[Any] = [
            {"role": "system", "content": "\n\n".join(prompt.system)},
            {"role": "user", "content": prompt.user},
        ]
        caller = current_caller()
        client = _scoped(self._client, caller)
        extra: dict[str, Any] = {}
        if caller is not None:
            extra = {
                "extra_headers": caller.headers(),
                "extra_body": {"metadata": {**caller.metadata(), "tags": caller.tags()}},
            }
        try:
            completion = await client.chat.completions.create(
                model=route.model,
                messages=messages,
                max_completion_tokens=prompt.max_tokens,
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": prompt.schema_name,
                        "schema": prompt.schema,
                        "strict": True,
                    },
                },
                **extra,
            )
        except openai.APIConnectionError as exc:
            raise ProviderError("unavailable", type(exc).__name__) from exc
        except openai.APIStatusError as exc:
            if exc.status_code == 429 and not _budget_refusal(exc):
                raise ProviderError("unavailable", type(exc).__name__) from exc
            raise _status_error(exc, exc.status_code) from exc

        u = completion.usage
        cached = 0
        if u is not None and u.prompt_tokens_details is not None:
            cached = u.prompt_tokens_details.cached_tokens or 0
        usage = Usage(
            input_tokens=(u.prompt_tokens - cached) if u else 0,
            output_tokens=u.completion_tokens if u else 0,
            cache_read_tokens=cached,
        )
        served = completion.model or route.model
        if not completion.choices:
            raise ProviderError("invalid_output", "no choices", usage, served)
        choice = completion.choices[0]
        if choice.message.refusal:
            raise ProviderError("refusal", "model refused", usage, served)
        if choice.finish_reason == "length":
            raise ProviderError("invalid_output", "hit max tokens", usage, served)
        if choice.finish_reason == "content_filter":
            raise ProviderError("refusal", "content filter", usage, served)
        return ProviderResult(
            _parse_json(choice.message.content or "", served, usage), usage, served
        )

    async def close(self) -> None:
        await self._client.close()


class OfflineProvider:
    """Never called through `complete`; the client runs `task.offline()` directly."""

    async def complete(self, route: Route, prompt: Prompt) -> ProviderResult:
        raise ProviderError("rejected", "offline provider has no remote endpoint")

    async def close(self) -> None:
        return None
