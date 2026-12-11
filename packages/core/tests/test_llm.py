"""LLMClient routing, fallback, budgets and provider adapters (no network)."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel, ConfigDict

from raas_core.llm.catalog import (
    PRICES,
    Alias,
    Policy,
    Route,
    cost_usd,
    price_of,
    routes_for,
)
from raas_core.llm.client import (
    BudgetExceededError,
    CallRecord,
    LLMClient,
    LLMUnavailableError,
    UnlimitedBudget,
)
from raas_core.llm.providers import (
    FALLBACK_BETA,
    AnthropicProvider,
    OpenAIProvider,
    Prompt,
    ProviderError,
    ProviderResult,
    Usage,
)
from raas_core.llm.schema import strict_schema
from raas_core.llm.task import Task
from raas_core.settings import Settings


class Echo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    word: str
    note: str | None = None


class In(BaseModel):
    text: str


class EchoTask(Task[In, Echo]):
    name: ClassVar[str] = "echo"
    alias: ClassVar[Alias] = Alias.FAST
    output = Echo
    max_tokens: ClassVar[int] = 256

    def system(self) -> list[str]:
        return ["Repeat the word."]

    def render(self, inp: In) -> str:
        return inp.text

    def offline(self, inp: In) -> Echo:
        return Echo(word=inp.text, note="offline")


@dataclass
class Scripted:
    """Provider that replays results or errors and remembers what it was asked."""

    script: list[ProviderResult | ProviderError]
    calls: list[tuple[Route, Prompt]] = field(default_factory=list)

    async def complete(self, route: Route, prompt: Prompt) -> ProviderResult:
        self.calls.append((route, prompt))
        item = self.script.pop(0)
        if isinstance(item, ProviderError):
            raise item
        return item

    async def close(self) -> None:
        return None


@dataclass
class RecordingBudget:
    limit: Decimal = Decimal("100")
    spent: Decimal = Decimal(0)
    records: list[CallRecord] = field(default_factory=list)

    async def check(self, estimate_usd: Decimal) -> None:
        if self.spent + estimate_usd > self.limit:
            raise BudgetExceededError("cap")

    async def record(self, call: CallRecord) -> None:
        self.records.append(call)
        self.spent += call.attempt.cost_usd


def _settings(**kw: Any) -> Settings:
    return Settings(llm_backend="litellm", **kw)


def _ok(word: str, model: str, tokens: int = 100) -> ProviderResult:
    return ProviderResult({"word": word, "note": None}, Usage(tokens, tokens), model)


async def test_first_route_answers() -> None:
    anthropic = Scripted([_ok("hi", "claude-haiku-5-5")])
    client = LLMClient(_settings(), providers={"anthropic": anthropic})
    budget = RecordingBudget()
    result = await client.run(EchoTask(), In(text="hi"), budget=budget)
    assert result.output == Echo(word="hi")
    assert result.served_model == "claude-haiku-5-5"
    assert not result.fell_back
    route, prompt = anthropic.calls[0]
    assert route == routes_for(Alias.FAST, Policy.STANDARD)[0]
    assert prompt.system == ["Repeat the word."]
    assert prompt.user == "hi"
    assert prompt.schema["additionalProperties"] is False
    assert [r.attempt.outcome for r in budget.records] == ["ok"]
    assert budget.records[0].attempt.cost_usd == cost_usd(
        PRICES["claude-haiku-5-5"], input_tokens=100, output_tokens=100
    )


async def test_refusal_and_bad_output_fall_through_to_the_next_provider() -> None:
    refusal = ProviderError("refusal", "category=cyber", Usage(50, 5), "claude-haiku-5-5")
    anthropic = Scripted([refusal])
    openai = Scripted([ProviderResult({"nope": 1}, Usage(10, 10), "azure-chat-mini")])
    client = LLMClient(_settings(), providers={"anthropic": anthropic, "openai": openai})
    budget = RecordingBudget()
    with pytest.raises(LLMUnavailableError) as info:
        await client.run(EchoTask(), In(text="x"), budget=budget)
    outcomes = [a.outcome for a in info.value.attempts]
    assert outcomes[0].startswith("refusal")
    assert outcomes[1].startswith("invalid_output")
    assert not info.value.refused
    # Failed attempts are still billed to the budget.
    assert len(budget.records) == 2
    assert budget.spent > 0


async def test_fallback_success_is_reported() -> None:
    anthropic = Scripted([ProviderError("unavailable", "HTTP 529")])
    openai = Scripted([_ok("ok", "azure-chat-mini")])
    client = LLMClient(_settings(), providers={"anthropic": anthropic, "openai": openai})
    result = await client.run(EchoTask(), In(text="x"), budget=RecordingBudget())
    assert result.fell_back
    assert result.route.provider == "openai"
    assert len(result.attempts) == 2


async def test_all_refusals_are_reported_as_refused() -> None:
    providers = {
        "anthropic": Scripted([ProviderError("refusal", "c")]),
        "openai": Scripted([ProviderError("refusal", "filter")]),
    }
    client = LLMClient(_settings(), providers=providers)  # type: ignore[arg-type]
    with pytest.raises(LLMUnavailableError) as info:
        await client.run(EchoTask(), In(text="x"), budget=UnlimitedBudget())
    assert info.value.refused


async def test_budget_is_a_hard_stop_not_a_fallback() -> None:
    anthropic = Scripted([_ok("hi", "claude-haiku-5-5")])
    client = LLMClient(_settings(), providers={"anthropic": anthropic})
    with pytest.raises(BudgetExceededError):
        await client.run(EchoTask(), In(text="hi"), budget=RecordingBudget(limit=Decimal(0)))
    assert anthropic.calls == []


async def test_azure_only_policy_never_calls_anthropic() -> None:
    anthropic = Scripted([])
    openai = Scripted([_ok("hi", "azure-chat-mini")])
    client = LLMClient(_settings(), providers={"anthropic": anthropic, "openai": openai})
    await client.run(EchoTask(), In(text="hi"), budget=UnlimitedBudget(), policy="azure_only")
    assert anthropic.calls == []
    for policy in Policy:
        if policy is Policy.AZURE_ONLY:
            for alias in Alias:
                assert all(r.provider == "openai" for r in routes_for(alias, policy))


def test_judge_family_differs_from_drafter() -> None:
    drafter = routes_for(Alias.DRAFTER, Policy.STANDARD)[0]
    judge = routes_for(Alias.JUDGE, Policy.STANDARD)[0]
    assert drafter.family != judge.family
    assert drafter.effort is not None  # set explicitly on Claude


async def test_offline_backend_runs_the_task_offline() -> None:
    client = LLMClient(Settings(llm_backend="offline"))
    result = await client.run(EchoTask(), In(text="hey"), budget=UnlimitedBudget())
    assert result.output.note == "offline"
    assert result.cost_usd == 0


def test_price_overrides_and_unknown_models() -> None:
    assert price_of("azure-chat-mini", {"azure-chat-mini": (1, 2, 0.5)}).output == Decimal(2)
    assert price_of("some-new-model") == PRICES["claude-opus-5-5"]


def test_strict_schema_closes_every_object() -> None:
    class Inner(BaseModel):
        title: str
        default: int = 3

    class Outer(BaseModel):
        items: list[Inner]
        maybe: str | None = None

    schema = strict_schema(Outer)
    assert schema["required"] == ["items", "maybe"]
    inner = schema["$defs"]["Inner"]
    # Field names "title"/"default" are data inside properties, not stripped annotations.
    assert inner["required"] == ["title", "default"]
    assert inner["additionalProperties"] is False
    assert "default" not in inner["properties"]["default"]
    assert "title" not in schema


# ------------------------------------------------------------------ provider adapters -----


def _prompt() -> Prompt:
    return Prompt(["sys A", "sys B"], "question", {"type": "object"}, "echo", 512)


class _FakeAnthropicMessages:
    def __init__(self, message: Any) -> None:
        self.message = message
        self.kwargs: dict[str, Any] = {}

    async def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return self.message


def _message(stop: str = "end_turn", text: str = '{"word": "w"}', **extra: Any) -> Any:
    usage = SimpleNamespace(
        input_tokens=10, output_tokens=5, cache_read_input_tokens=7, cache_creation_input_tokens=0
    )
    blocks = [
        SimpleNamespace(type="thinking", thinking=""),
        SimpleNamespace(type="text", text=text),
    ]
    return SimpleNamespace(
        model="claude-opus-5-5", usage=usage, stop_reason=stop, content=blocks, **extra
    )


def _anthropic(message: Any, **settings: Any) -> tuple[AnthropicProvider, Any]:
    plain, beta = _FakeAnthropicMessages(message), _FakeAnthropicMessages(message)
    fake = SimpleNamespace(messages=plain, beta=SimpleNamespace(messages=beta))
    provider = AnthropicProvider(_settings(**settings), client=fake)  # type: ignore[arg-type]
    return provider, SimpleNamespace(plain=plain, beta=beta)


async def test_anthropic_request_shape_with_server_fallbacks() -> None:
    provider, calls = _anthropic(_message())
    route = Route("anthropic", "claude-opus-5-5", effort="medium", server_fallbacks=True)
    result = await provider.complete(route, _prompt())
    assert result.data == {"word": "w"}
    assert result.usage.cache_read_tokens == 7
    sent = calls.beta.kwargs
    assert sent["betas"] == [FALLBACK_BETA]
    assert sent["fallbacks"] == "default"
    assert sent["output_config"] == {
        "format": {"type": "json_schema", "schema": {"type": "object"}},
        "effort": "medium",
    }
    # Only the last stable system block is a cache breakpoint; the question comes last.
    assert "cache_control" not in sent["system"][0]
    assert sent["system"][1]["cache_control"] == {"type": "ephemeral"}
    assert sent["messages"] == [{"role": "user", "content": "question"}]
    assert "thinking" not in sent
    assert "temperature" not in sent
    assert calls.plain.kwargs == {}


async def test_anthropic_without_server_fallbacks_uses_the_plain_endpoint() -> None:
    provider, calls = _anthropic(_message(), llm_anthropic_server_fallbacks=False)
    await provider.complete(Route("anthropic", "claude-opus-5-5", server_fallbacks=True), _prompt())
    assert calls.beta.kwargs == {}
    assert "betas" not in calls.plain.kwargs


async def test_anthropic_refusal_and_truncation_are_errors() -> None:
    details = SimpleNamespace(category="cyber", explanation="")
    provider, _ = _anthropic(_message(stop="refusal", stop_details=details))
    with pytest.raises(ProviderError) as info:
        await provider.complete(Route("anthropic", "claude-haiku-5-5"), _prompt())
    assert info.value.kind == "refusal"
    assert info.value.usage.input_tokens == 10
    provider, _ = _anthropic(_message(stop="max_tokens"))
    with pytest.raises(ProviderError, match="invalid_output"):
        await provider.complete(Route("anthropic", "claude-haiku-5-5"), _prompt())
    provider, _ = _anthropic(_message(text="not json"))
    with pytest.raises(ProviderError, match="invalid_output"):
        await provider.complete(Route("anthropic", "claude-haiku-5-5"), _prompt())


class _FakeCompletions:
    def __init__(self, completion: Any) -> None:
        self.completion = completion
        self.kwargs: dict[str, Any] = {}

    async def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return self.completion


def _completion(content: str = '{"word": "w"}', refusal: str | None = None) -> Any:
    message = SimpleNamespace(content=content, refusal=refusal)
    usage = SimpleNamespace(
        prompt_tokens=30,
        completion_tokens=4,
        prompt_tokens_details=SimpleNamespace(cached_tokens=20),
    )
    return SimpleNamespace(
        model="azure-chat-mini",
        usage=usage,
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
    )


async def test_openai_request_shape_and_refusal() -> None:
    completions = _FakeCompletions(_completion())
    fake = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    provider = OpenAIProvider(_settings(), client=fake)  # type: ignore[arg-type]
    result = await provider.complete(Route("openai", "azure-chat-mini"), _prompt())
    assert result.data == {"word": "w"}
    assert result.usage == Usage(input_tokens=10, output_tokens=4, cache_read_tokens=20)
    fmt = completions.kwargs["response_format"]
    assert fmt["json_schema"]["strict"] is True
    assert fmt["json_schema"]["name"] == "echo"
    assert completions.kwargs["messages"][0] == {"role": "system", "content": "sys A\n\nsys B"}

    completions.completion = _completion(content="", refusal="no")
    with pytest.raises(ProviderError, match="refusal"):
        await provider.complete(Route("openai", "azure-chat-mini"), _prompt())


def test_settings_refuse_offline_llm_in_shared_environments() -> None:
    with pytest.raises(ValueError, match="RAAS_LLM_BACKEND"):
        Settings(environment="dev", auth_dev_mode=False, llm_backend="offline")
