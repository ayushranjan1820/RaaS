"""
Model aliases, routes and prices.

Callers never name a model. They name an alias (`drafter`, `judge`, `fast`) and the tenant's
model policy picks an ordered list of routes; the client tries them in order (cross-provider
fallback). LiteLLM only maps a route's `model` to a provider deployment (deploy/litellm).

Design rules (HLD §2.3):
- `judge` is a different model family from `drafter`, so their errors are decorrelated.
- Effort is set explicitly on Claude routes (Opus 5.5 defaults to `medium`; thinking cannot be
  disabled, so effort is the depth control).
- `azure_only` tenants never reach Anthropic. Their judge cannot be another family; it runs on
  the flagship with a separate prompt, which the confidence score accounts for.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Literal

Provider = Literal["anthropic", "openai", "offline"]
Effort = Literal["low", "medium", "high", "xhigh", "max"]


class Alias(StrEnum):
    DRAFTER = "drafter"
    JUDGE = "judge"
    FAST = "fast"


class Policy(StrEnum):
    STANDARD = "standard"
    AZURE_ONLY = "azure_only"


@dataclass(frozen=True, slots=True)
class Route:
    provider: Provider
    model: str
    effort: Effort | None = None
    # Claude only: ask the API to re-run a refused request on a fallback model (same call).
    server_fallbacks: bool = False

    @property
    def family(self) -> str:
        return "claude" if self.provider == "anthropic" else self.provider


OPUS = "claude-opus-5-5"
SONNET = "claude-sonnet-5-5"
HAIKU = "claude-haiku-5-5"
AZURE_FLAGSHIP = "azure-chat-flagship"
AZURE_MINI = "azure-chat-mini"

ROUTES: dict[Policy, dict[Alias, tuple[Route, ...]]] = {
    Policy.STANDARD: {
        Alias.DRAFTER: (
            Route("anthropic", OPUS, effort="medium", server_fallbacks=True),
            Route("openai", AZURE_FLAGSHIP),
        ),
        Alias.JUDGE: (
            Route("openai", AZURE_FLAGSHIP),
            Route("anthropic", SONNET, effort="medium", server_fallbacks=True),
        ),
        Alias.FAST: (
            Route("anthropic", HAIKU, effort="low"),
            Route("openai", AZURE_MINI),
        ),
    },
    Policy.AZURE_ONLY: {
        Alias.DRAFTER: (Route("openai", AZURE_FLAGSHIP),),
        Alias.JUDGE: (Route("openai", AZURE_FLAGSHIP),),
        Alias.FAST: (Route("openai", AZURE_MINI), Route("openai", AZURE_FLAGSHIP)),
    },
}

OFFLINE_ROUTE = Route("offline", "offline-extractive")


def routes_for(alias: Alias, policy: Policy) -> tuple[Route, ...]:
    return ROUTES[policy][alias]


@dataclass(frozen=True, slots=True)
class Price:
    """USD per million tokens."""

    input: Decimal
    output: Decimal
    cached_input: Decimal

    @property
    def cache_write(self) -> Decimal:
        return self.input * Decimal("1.25")


def _p(i: str, o: str, c: str) -> Price:
    return Price(Decimal(i), Decimal(o), Decimal(c))


# Anthropic first-party list prices. Azure deployment prices depend on the contract: these are
# conservative placeholders; set RAAS_LLM_PRICE_OVERRIDES to the real numbers.
PRICES: dict[str, Price] = {
    OPUS: _p("4.00", "20.00", "0.20"),
    SONNET: _p("2.00", "10.00", "0.10"),
    HAIKU: _p("0.10", "0.50", "0.01"),
    AZURE_FLAGSHIP: _p("2.50", "10.00", "1.25"),
    AZURE_MINI: _p("0.40", "1.60", "0.10"),
    OFFLINE_ROUTE.model: _p("0", "0", "0"),
}
# Unknown models (e.g. a server-side fallback target) are priced like the dearest known one, so
# budget checks err on the safe side.
FALLBACK_PRICE = PRICES[OPUS]

MILLION = Decimal(1_000_000)


def price_of(model: str, overrides: dict[str, tuple[float, float, float]] | None = None) -> Price:
    if overrides and model in overrides:
        i, o, c = overrides[model]
        return Price(Decimal(str(i)), Decimal(str(o)), Decimal(str(c)))
    return PRICES.get(model, FALLBACK_PRICE)


def cost_usd(
    price: Price,
    *,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> Decimal:
    total = (
        price.input * input_tokens
        + price.output * output_tokens
        + price.cached_input * cache_read_tokens
        + price.cache_write * cache_write_tokens
    ) / MILLION
    return total.quantize(Decimal("0.000001"))
