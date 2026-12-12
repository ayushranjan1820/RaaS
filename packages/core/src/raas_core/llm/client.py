"""
LLMClient: the one way any service calls a chat model (ADR-0008).

Per call it:
1. resolves the task's alias against the tenant's model policy into ordered routes;
2. before each attempt, asks the `Budget` whether the worst-case cost still fits (a hard stop:
   `BudgetExceededError` is never "fallen back" from); LiteLLM refusing a call because the
   tenant team's own cap is reached is the same hard stop;
3. sends one structured-output request; on a refusal, an outage, a rejected request or an
   unusable output it records what the failed attempt cost and moves to the next route;
4. validates the JSON against the task's output model and records the actual cost.

Requests carry the caller bound with `raas_core.llm.caller.calling_as` (tenant key, run and
question tags for LiteLLM's spend logs).

Model output is validated strictly: a response that parses but fails validation counts as a
failed route, never as a partial answer.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

from pydantic import BaseModel, ValidationError

from raas_core.llm.catalog import (
    OFFLINE_ROUTE,
    Policy,
    Route,
    cost_usd,
    price_of,
    routes_for,
)
from raas_core.llm.providers import (
    AnthropicProvider,
    OfflineProvider,
    OpenAIProvider,
    Prompt,
    Provider,
    ProviderError,
    Usage,
)
from raas_core.llm.task import Task
from raas_core.settings import Settings, get_settings
from raas_core.textproc import estimate_tokens

log = logging.getLogger(__name__)


class LLMError(Exception):
    """Base class for model-call failures."""


class BudgetExceededError(LLMError):
    """The call would exceed the run's or the tenant's spend cap. Do not retry."""


class LLMUnavailableError(LLMError):
    """Every route failed. `attempts` lists why (no prompt or output text)."""

    def __init__(self, attempts: list[Attempt]) -> None:
        self.attempts = attempts
        summary = "; ".join(f"{a.model}: {a.outcome}" for a in attempts) or "no routes"
        super().__init__(f"all model routes failed ({summary})")

    @property
    def refused(self) -> bool:
        return bool(self.attempts) and all(a.outcome.startswith("refusal") for a in self.attempts)


@dataclass(frozen=True, slots=True)
class Attempt:
    provider: str
    model: str
    outcome: str  # ok | refusal: ... | unavailable: ... | invalid_output: ... | rejected: ...
    usage: Usage
    cost_usd: Decimal
    latency_ms: int


@dataclass(frozen=True, slots=True)
class CallRecord:
    """What a budget is told after every attempt that may have consumed tokens."""

    task: str
    alias: str
    attempt: Attempt


class Budget(Protocol):
    async def check(self, estimate_usd: Decimal) -> None:
        """Raise BudgetExceededError if spending `estimate_usd` more would break a cap."""

    async def record(self, call: CallRecord) -> None: ...


class UnlimitedBudget:
    """For tests and offline tools. Production callers always pass a ledger-backed budget."""

    async def check(self, estimate_usd: Decimal) -> None:
        return None

    async def record(self, call: CallRecord) -> None:
        return None


@dataclass(frozen=True, slots=True)
class LLMResult[O: BaseModel]:
    output: O
    route: Route
    served_model: str
    attempts: list[Attempt] = field(default_factory=list)
    server_fallback: bool = False

    @property
    def cost_usd(self) -> Decimal:
        return sum((a.cost_usd for a in self.attempts), Decimal(0))

    @property
    def fell_back(self) -> bool:
        """True when a route other than the first, or a server-side fallback, answered."""
        return self.server_fallback or len(self.attempts) > 1


class LLMClient:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        providers: dict[str, Provider] | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._offline = self._settings.llm_backend == "offline"
        self._providers: dict[str, Provider] = providers or {}

    @property
    def offline(self) -> bool:
        return self._offline

    def _provider(self, name: str) -> Provider:
        if name not in self._providers:
            match name:
                case "anthropic":
                    self._providers[name] = AnthropicProvider(self._settings)
                case "openai":
                    self._providers[name] = OpenAIProvider(self._settings)
                case _:
                    self._providers[name] = OfflineProvider()
        return self._providers[name]

    def routes(self, task: Task[BaseModel, BaseModel], policy: Policy | str | None) -> list[Route]:
        if self._offline:
            return [OFFLINE_ROUTE]
        chosen = Policy(policy or self._settings.llm_default_policy)
        return list(routes_for(task.alias, chosen))

    def estimate(self, route: Route, prompt: Prompt) -> Decimal:
        """Worst case for one attempt: every input token uncached and full max_tokens output."""
        tokens_in = sum(estimate_tokens(b) for b in prompt.system) + estimate_tokens(prompt.user)
        tokens_in += estimate_tokens(str(prompt.schema))
        price = price_of(route.model, self._settings.llm_price_overrides)
        return cost_usd(price, input_tokens=tokens_in, output_tokens=prompt.max_tokens)

    async def run[I: BaseModel, O: BaseModel](
        self,
        task: Task[I, O],
        inp: I,
        *,
        budget: Budget,
        policy: Policy | str | None = None,
    ) -> LLMResult[O]:
        if self._offline:
            output = task.offline(inp)
            attempt = Attempt("offline", OFFLINE_ROUTE.model, "ok", Usage(), Decimal(0), 0)
            return LLMResult(output, OFFLINE_ROUTE, OFFLINE_ROUTE.model, [attempt])

        prompt = Prompt(
            system=task.system(),
            user=task.render(inp),
            schema=task.schema(inp),
            schema_name=task.name,
            max_tokens=task.max_tokens,
        )
        attempts: list[Attempt] = []
        for route in self.routes(task, policy):  # type: ignore[arg-type]
            await budget.check(self.estimate(route, prompt))
            started = time.perf_counter()
            try:
                result = await self._provider(route.provider).complete(route, prompt)
                output = task.validate(inp, result.data)
            except ProviderError as exc:
                attempt = self._attempt(route, exc.served_model, str(exc), exc.usage, started)
                attempts.append(attempt)
                await budget.record(CallRecord(task.name, task.alias, attempt))
                if exc.kind == "budget":
                    # The tenant's LiteLLM team cap: every route shares it, so stop here.
                    raise BudgetExceededError("the workspace's model spend cap is reached") from exc
                log.warning("llm task=%s model=%s failed: %s", task.name, route.model, exc.kind)
                continue
            except (ValidationError, ValueError) as exc:
                attempt = self._attempt(
                    route,
                    result.served_model,
                    f"invalid_output: {type(exc).__name__}",
                    result.usage,
                    started,
                )
                attempts.append(attempt)
                await budget.record(CallRecord(task.name, task.alias, attempt))
                log.warning("llm task=%s model=%s returned invalid output", task.name, route.model)
                continue
            attempt = self._attempt(route, result.served_model, "ok", result.usage, started)
            attempts.append(attempt)
            await budget.record(CallRecord(task.name, task.alias, attempt))
            log.info(
                "llm task=%s model=%s in=%d out=%d cached=%d cost=%s ms=%d",
                task.name,
                result.served_model,
                result.usage.input_tokens,
                result.usage.output_tokens,
                result.usage.cache_read_tokens,
                attempt.cost_usd,
                attempt.latency_ms,
            )
            return LLMResult(output, route, result.served_model, attempts, result.server_fallback)
        raise LLMUnavailableError(attempts)

    def _attempt(
        self, route: Route, served: str | None, outcome: str, usage: Usage, started: float
    ) -> Attempt:
        price = price_of(served or route.model, self._settings.llm_price_overrides)
        cost = cost_usd(
            price,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_tokens,
            cache_write_tokens=usage.cache_write_tokens,
        )
        latency = int((time.perf_counter() - started) * 1000)
        return Attempt(route.provider, served or route.model, outcome, usage, cost, latency)

    async def close(self) -> None:
        for provider in self._providers.values():
            await provider.close()
        self._providers.clear()


_client: LLMClient | None = None


def llm_client() -> LLMClient:
    """Process-wide client (one connection pool per provider per process)."""
    global _client
    if _client is None:
        _client = LLMClient()
    return _client


def set_llm_client(value: LLMClient | None) -> None:
    global _client
    _client = value


async def close_llm_client() -> None:
    global _client
    if _client is not None:
        await _client.close()
    _client = None
