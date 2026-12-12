"""Slack signatures and cards; per-tenant LLM identity (caller, derived keys, budget refusals)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from decimal import Decimal
from typing import Any

import anthropic  # noqa: TID251  (real SDK clients over a mock transport)
import httpx2 as httpx  # the model SDKs' HTTP client
import openai  # noqa: TID251
import pytest
from pydantic import SecretStr

from raas_core import slack
from raas_core.llm import teams
from raas_core.llm.caller import Caller, calling_as, current_caller
from raas_core.llm.catalog import Route
from raas_core.llm.client import BudgetExceededError, LLMClient
from raas_core.llm.providers import AnthropicProvider, OpenAIProvider, Prompt, ProviderError
from raas_core.models import Tenant
from raas_core.settings import Settings

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
KEY = SecretStr("sk-raas-tenant-key")


# --- Slack -------------------------------------------------------------------------------------


def _sig(secret: str, ts: str, body: bytes) -> str:
    return (
        "v0=" + hmac.new(secret.encode(), f"v0:{ts}:".encode() + body, hashlib.sha256).hexdigest()
    )


def test_slack_request_signature_and_replay_window() -> None:
    secret = SecretStr("s3cret")
    body = b"payload=%7B%7D"
    now = time.time()
    ts = str(int(now))
    slack.verify_request(secret, ts, _sig("s3cret", ts, body), body, now=now)
    with pytest.raises(slack.SlackSignatureError):
        slack.verify_request(secret, ts, _sig("other", ts, body), body, now=now)
    with pytest.raises(slack.SlackSignatureError):
        slack.verify_request(secret, ts, _sig("s3cret", ts, body + b"x"), body, now=now)
    old = str(int(now) - 301)
    with pytest.raises(slack.SlackSignatureError, match="stale"):
        slack.verify_request(secret, old, _sig("s3cret", old, body), body, now=now)
    with pytest.raises(slack.SlackSignatureError):
        slack.verify_request(secret, None, None, body, now=now)


def test_action_values_are_signed_by_us() -> None:
    settings = Settings(connector_state_secret=SecretStr("a" * 40))
    value = slack.sign_action({"t": str(TENANT), "k": "task", "q": "question", "v": 3}, settings)
    assert slack.verify_action(value, settings) == {
        "t": str(TENANT),
        "k": "task",
        "q": "question",
        "v": 3,
    }
    body, mac = value.split(".")
    tampered = slack.sign_action({"t": str(TENANT), "k": "task", "q": "question", "v": 4}, settings)
    with pytest.raises(slack.SlackSignatureError):
        slack.verify_action(tampered.split(".")[0] + "." + mac, settings)
    with pytest.raises(slack.SlackSignatureError):
        slack.verify_action(value, Settings(connector_state_secret=SecretStr("b" * 40)))
    with pytest.raises(slack.SlackSignatureError):
        slack.verify_action(body, settings)


def _view(**kw: Any) -> slack.CardView:
    base: dict[str, Any] = {
        "questionnaire": "Globex CAIQ",
        "customer": "Globex",
        "question_ref": "CEK-03.1",
        "question_text": "Is data encrypted? <!channel> <https://evil.example|click> *bold*",
        "answer_version": 2,
        "short_value": "Yes",
        "answer_text": "AES-256 at rest.",
        "confidence": 0.62,
        "reasons": ["live_contradiction", "low_confidence"],
        "citations": 1,
        "evidence": [("azure.get_storage_encryption_summary", "TLS = 1.0", False)],
        "link": "https://app.example/questionnaires/1?question=2",
        "action_value": "signed.value",
    }
    base.update(kw)
    return slack.CardView(**base)


def test_open_card_offers_approve_and_keeps_customer_text_plain() -> None:
    text, blocks = slack.review_card(_view())
    dumped = json.dumps(blocks)
    assert "mrkdwn" not in dumped
    assert all(
        el["type"] == "plain_text"
        for b in blocks
        for el in ([b["text"]] if "text" in b else b.get("elements", []))
        if el.get("type") in ("plain_text", "mrkdwn")
    )
    actions = next(b for b in blocks if b["type"] == "actions")
    approve, open_link = actions["elements"]
    assert approve["action_id"] == slack.APPROVE_ACTION
    assert approve["value"] == "signed.value"
    assert "confirm" in approve
    assert open_link["url"].startswith("https://app.example/")
    assert "a live check contradicts the answer" in dumped
    assert "[FAIL] azure.get_storage_encryption_summary" in dumped
    assert "62%" in dumped
    assert text.startswith("Review needed")


def test_resolved_and_superseded_cards_have_no_buttons() -> None:
    _, blocks = slack.review_card(
        _view(status="resolved", resolution="approve", resolved_by="Lucas Moreau")
    )
    assert all(b["type"] != "actions" for b in blocks)
    assert "Approved by Lucas Moreau." in json.dumps(blocks)
    _, blocks = slack.review_card(_view(status="superseded"))
    assert "Superseded by a newer answer." in json.dumps(blocks)
    _, blocks = slack.review_card(_view(question_text="x" * 5000))
    assert all(len(b["text"]["text"]) <= 3000 for b in blocks if "text" in b)


async def test_respond_only_posts_to_slack_hooks() -> None:
    # Any other host (an SSRF attempt through a forged payload) is ignored without a request.
    await slack.respond("http://169.254.169.254/latest/meta-data", "hi")


# --- caller and derived keys -------------------------------------------------------------------


def test_caller_is_scoped_to_the_context() -> None:
    assert current_caller() is None
    outer = Caller(TENANT, purpose="run", run_id=uuid.uuid4())
    with calling_as(outer):
        assert current_caller() is outer
        inner = Caller(TENANT, purpose="playground")
        with calling_as(inner):
            assert current_caller() is inner
        assert current_caller() is outer
    assert current_caller() is None
    assert outer.headers()["x-litellm-tags"].startswith(f"tenant:{TENANT},purpose:run,run:")


def test_tenant_keys_are_derived_per_tenant_and_version() -> None:
    settings = Settings(litellm_key_secret=SecretStr("k" * 32))
    v1 = teams.tenant_key(settings, TENANT, 1).get_secret_value()
    assert v1 == teams.tenant_key(settings, TENANT, 1).get_secret_value()
    assert v1.startswith("sk-raas-")
    assert v1 != teams.tenant_key(settings, TENANT, 2).get_secret_value()
    assert v1 != teams.tenant_key(settings, uuid.uuid4(), 1).get_secret_value()
    other = Settings(litellm_key_secret=SecretStr("j" * 32))
    assert v1 != teams.tenant_key(other, TENANT, 1).get_secret_value()
    with pytest.raises(teams.TeamsError):
        teams.tenant_key(Settings(), TENANT, 1)
    with pytest.raises(teams.TeamsError):
        teams.tenant_key(settings, TENANT, 0)


def test_unprovisioned_tenants_use_the_platform_key() -> None:
    settings = Settings(litellm_key_secret=SecretStr("k" * 32))
    tenant = Tenant(id=TENANT, slug="acme", name="Acme", settings={}, litellm_key_version=0)
    assert teams.caller_for(tenant, settings=settings).api_key is None
    tenant.litellm_team_id = f"raas-{TENANT}"
    tenant.litellm_key_version = 3
    caller = teams.caller_for(tenant, settings=settings, purpose="playground")
    assert caller.api_key is not None
    assert caller.api_key.get_secret_value() == (
        teams.tenant_key(settings, TENANT, 3).get_secret_value()
    )
    assert caller.team_id == f"raas-{TENANT}"
    assert teams.caller_for(tenant, settings=Settings()).api_key is None


# --- providers: tenant key, tags and LiteLLM budget refusals -----------------------------------


def _prompt() -> Prompt:
    return Prompt(["sys"], "question", {"type": "object"}, "echo", 64)


def _settings() -> Settings:
    return Settings(llm_backend="litellm", llm_anthropic_server_fallbacks=False)


def _anthropic(handler: Any) -> AnthropicProvider:
    client = anthropic.AsyncAnthropic(
        base_url="http://litellm.test/anthropic",
        api_key="sk-platform",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return AnthropicProvider(_settings(), client=client)


def _openai(handler: Any) -> OpenAIProvider:
    client = openai.AsyncOpenAI(
        base_url="http://litellm.test/v1",
        api_key="sk-platform",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return OpenAIProvider(_settings(), client=client)


MESSAGE = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": "claude-opus-5-5",
    "content": [{"type": "text", "text": '{"word": "w"}'}],
    "stop_reason": "end_turn",
    "usage": {"input_tokens": 3, "output_tokens": 2},
}
BUDGET = {"error": {"message": "Budget has been exceeded! Current cost: 5.1, Max budget: 5.0"}}


async def test_anthropic_uses_the_tenant_key_and_tags() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=MESSAGE)

    provider = _anthropic(handler)
    route = Route("anthropic", "claude-opus-5-5")
    await provider.complete(route, _prompt())
    assert seen[-1].headers["authorization"] == "Bearer sk-platform"
    assert "x-litellm-tags" not in seen[-1].headers

    run = uuid.uuid4()
    with calling_as(Caller(TENANT, run_id=run, api_key=KEY)):
        await provider.complete(route, _prompt())
    assert seen[-1].headers["authorization"] == f"Bearer {KEY.get_secret_value()}"
    assert seen[-1].headers["x-litellm-tags"] == f"tenant:{TENANT},purpose:run,run:{run}"
    # The shared client keeps the platform key for the next caller.
    await provider.complete(route, _prompt())
    assert seen[-1].headers["authorization"] == "Bearer sk-platform"


async def test_openai_uses_the_tenant_key_and_metadata() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "id": "c1",
                "object": "chat.completion",
                "created": 1,
                "model": "azure-chat",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": '{"word": "w"}'},
                    }
                ],
                "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
            },
        )

    provider = _openai(handler)
    with calling_as(Caller(TENANT, purpose="playground", api_key=KEY)):
        await provider.complete(Route("openai", "azure-chat"), _prompt())
    sent = json.loads(seen[-1].content)
    assert seen[-1].headers["Authorization"] == f"Bearer {KEY.get_secret_value()}"
    assert sent["metadata"]["tenant_id"] == str(TENANT)
    assert sent["metadata"]["purpose"] == "playground"


@pytest.mark.parametrize("status", [400, 429])
async def test_litellm_budget_refusals_are_budget_errors(status: int) -> None:
    provider = _anthropic(lambda request: httpx.Response(status, json=BUDGET))
    with pytest.raises(ProviderError) as info:
        await provider.complete(Route("anthropic", "claude-opus-5-5"), _prompt())
    assert info.value.kind == "budget"

    oai = _openai(lambda request: httpx.Response(status, json=BUDGET))
    with pytest.raises(ProviderError) as info:
        await oai.complete(Route("openai", "azure-chat"), _prompt())
    assert info.value.kind == "budget"

    # Plain rate limits stay retryable outages; other 400s stay rejections.
    limited = _anthropic(lambda request: httpx.Response(429, json={"error": {"message": "slow"}}))
    with pytest.raises(ProviderError) as info:
        await limited.complete(Route("anthropic", "claude-opus-5-5"), _prompt())
    assert info.value.kind == "unavailable"
    bad = _anthropic(lambda request: httpx.Response(400, json={"error": {"message": "bad"}}))
    with pytest.raises(ProviderError) as info:
        await bad.complete(Route("anthropic", "claude-opus-5-5"), _prompt())
    assert info.value.kind == "rejected"


async def test_a_team_budget_refusal_stops_without_falling_back() -> None:
    from test_llm import EchoTask, In, RecordingBudget, Scripted  # shared fakes

    first = Scripted([ProviderError("budget", "LiteLLM spend cap reached")])
    fallback = Scripted([])
    client = LLMClient(_settings(), providers={"anthropic": first, "openai": fallback})
    with pytest.raises(BudgetExceededError):
        await client.run(EchoTask(), In(text="x"), budget=RecordingBudget(limit=Decimal(100)))
    assert len(first.calls) == 1
    assert fallback.calls == []
