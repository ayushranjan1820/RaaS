"""
Slack HITL end to end: a routed answer gets a card, Approve in Slack applies the same
version-guarded review as the app, and the card is re-rendered with the outcome.

Slack's Web API and `response_url` are mocked with respx; everything else is real (Postgres,
RLS, the job queue rows, the vault, signatures).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlencode

import httpx
import pytest
import respx
from pydantic import SecretStr
from runkit import auth, make_questionnaire, questions, run_all
from sqlalchemy import select, text

from raas_api.seed import ACME_TENANT_ID
from raas_core import db, review_cards, slack
from raas_core.models import AuditEvent, ReviewTask
from raas_core.settings import get_settings

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]

API = "https://slack.test/api"
HOOK = "https://hooks.slack.com/actions/T0ACME/1/abc"
TEAM = "T0ACME"
CHANNEL = "C0REVIEW"
SIGNING = "slack-signing-secret-for-tests"
BOUNTY = [("TVM-07.1", "Do you operate a public bug bounty program?")]


@pytest.fixture
def slack_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[respx.MockRouter]:
    settings = get_settings()
    monkeypatch.setattr(settings, "slack_api_base_url", API)
    monkeypatch.setattr(settings, "slack_signing_secret", SecretStr(SIGNING))
    with respx.mock(assert_all_called=False) as router:
        router.post(f"{API}/auth.test", name="auth").respond(json={"ok": True, "team_id": TEAM})
        router.post(f"{API}/chat.postMessage", name="post").respond(
            json={"ok": True, "ts": "1700000000.0001"}
        )
        router.post(f"{API}/chat.update", name="update").respond(json={"ok": True})
        router.post(f"{API}/users.info", name="users").respond(json={"ok": False})
        router.post(HOOK, name="hook").respond(json={"ok": True})
        yield router


def _users_info(router: respx.MockRouter, email: str | None) -> None:
    profile = {"email": email} if email else {}
    router.routes["users"].respond(json={"ok": True, "user": {"profile": profile}})


async def _connect(client: httpx.AsyncClient, team: str = TEAM) -> None:
    res = await client.put(
        "/api/v1/connectors/slack",
        headers=auth("mei"),
        json={
            "config": {"team_id": team, "channel_id": CHANNEL},
            "credential": {"auth": "bot_token", "bot_token": "xoxb-1-2-abcdefghijkl"},
        },
    )
    assert res.status_code == 200, res.text


async def _card_jobs() -> list[dict[str, Any]]:
    async with db.unscoped_session() as session:
        rows = await session.execute(
            text(
                "SELECT args FROM procrastinate_jobs WHERE task_name = :t AND status = 'todo' "
                "ORDER BY id"
            ),
            {"t": review_cards.CARD_TASK},
        )
        return [r.args for r in rows]


async def _drain_cards() -> list[str]:
    """Run the queued card jobs like the worker would, then mark them done."""
    outcomes = []
    for job in await _card_jobs():
        outcomes.append(
            await review_cards.sync_card(uuid.UUID(job["tenant_id"]), uuid.UUID(job["task_id"]))
        )
    async with db.unscoped_session() as session:
        await session.execute(
            text("UPDATE procrastinate_jobs SET status = 'succeeded' WHERE task_name = :t"),
            {"t": review_cards.CARD_TASK},
        )
        await session.commit()
    return outcomes


def _signed(body: bytes, *, secret: str = SIGNING, ts: int | None = None) -> dict[str, str]:
    stamp = str(ts or int(time.time()))
    sig = hmac.new(secret.encode(), b"v0:" + stamp.encode() + b":" + body, hashlib.sha256)
    return {
        "X-Slack-Request-Timestamp": stamp,
        "X-Slack-Signature": "v0=" + sig.hexdigest(),
        "Content-Type": "application/x-www-form-urlencoded",
    }


def _click(value: str, *, team: str = TEAM, user: str = "U0LUCAS") -> bytes:
    payload = {
        "type": "block_actions",
        "team": {"id": team},
        "user": {"id": user},
        "response_url": HOOK,
        "actions": [{"action_id": slack.APPROVE_ACTION, "value": value}],
    }
    return urlencode({"payload": json.dumps(payload)}).encode()


def _approve_value(router: respx.MockRouter) -> str:
    sent = json.loads(router.routes["post"].calls.last.request.content)  # chat.postMessage
    actions = next(b for b in sent["blocks"] if b["type"] == "actions")
    return str(actions["elements"][0]["value"])


async def _routed(client: httpx.AsyncClient) -> uuid.UUID:
    qid = await make_questionnaire(questions=BOUNTY)
    await run_all(client, qid)
    [q] = await questions(qid)
    assert q.status == "needs_review"
    return q.id


async def test_card_posted_approved_from_slack_and_updated(
    drafting_client: httpx.AsyncClient, slack_env: respx.MockRouter
) -> None:
    await _connect(drafting_client)
    question_id = await _routed(drafting_client)
    assert len(await _card_jobs()) == 1

    assert await _drain_cards() == ["posted"]
    post = json.loads(slack_env.routes["post"].calls.last.request.content)
    assert post["channel"] == CHANNEL
    assert (
        slack_env.routes["post"]
        .calls.last.request.headers["Authorization"]
        .endswith("abcdefghijkl")
    )
    # Customer text is plain_text only: no mrkdwn anywhere in the card.
    assert "mrkdwn" not in json.dumps(post["blocks"])
    async with db.tenant_session(ACME_TENANT_ID) as session:
        task = (
            await session.execute(select(ReviewTask).where(ReviewTask.question_id == question_id))
        ).scalar_one()
    assert task.slack_message == {"team": TEAM, "channel": CHANNEL, "ts": "1700000000.0001"}

    _users_info(slack_env, "Lucas.Moreau@acme-cloud.example")
    value = _approve_value(slack_env)
    body = _click(value)
    res = await drafting_client.post(
        "/api/v1/integrations/slack/interactivity", content=body, headers=_signed(body)
    )
    assert res.status_code == 200, res.text
    assert json.loads(slack_env.routes["hook"].calls.last.request.content)["text"].startswith(
        "Approved"
    )
    [q] = [q for q in await questions_of(question_id)]
    assert q.status == "approved"

    async with db.tenant_session(ACME_TENANT_ID) as session:
        event = (
            (
                await session.execute(
                    select(AuditEvent)
                    .where(AuditEvent.action == "answer.approve", AuditEvent.target_id == str(q.id))
                    .order_by(AuditEvent.created_at.desc())
                )
            )
            .scalars()
            .first()
        )
    assert event is not None
    assert event.meta["via"] == "slack"

    # The resolution re-rendered the card: no buttons, who approved it.
    assert await _drain_cards() == ["updated"]
    update = json.loads(slack_env.routes["update"].calls.last.request.content)
    assert update["ts"] == "1700000000.0001"
    assert all(b["type"] != "actions" for b in update["blocks"])
    assert "Approved by Lucas Moreau" in json.dumps(update["blocks"])

    # A second click on the same (stale) card is a conflict, not a second approval.
    body = _click(value)
    res = await drafting_client.post(
        "/api/v1/integrations/slack/interactivity", content=body, headers=_signed(body)
    )
    assert res.status_code == 200
    reply = json.loads(slack_env.routes["hook"].calls.last.request.content)["text"]
    assert reply.startswith("Not approved")


async def questions_of(question_id: uuid.UUID) -> list[Any]:
    from raas_core.models import Question

    async with db.tenant_session(ACME_TENANT_ID) as session:
        return list(
            (await session.execute(select(Question).where(Question.id == question_id))).scalars()
        )


async def test_refusals_signatures_identity_and_workspace(
    drafting_client: httpx.AsyncClient, slack_env: respx.MockRouter
) -> None:
    await _connect(drafting_client)
    question_id = await _routed(drafting_client)
    await _drain_cards()
    value = _approve_value(slack_env)
    url = "/api/v1/integrations/slack/interactivity"

    body = _click(value)
    assert (
        await drafting_client.post(url, content=body, headers=_signed(body, secret="x"))
    ).status_code == 401
    stale = _signed(body, ts=int(time.time()) - 3600)
    assert (await drafting_client.post(url, content=body, headers=stale)).status_code == 401

    # A button we did not sign (e.g. posted by another workspace's bot) is refused.
    forged = slack.sign_action({"t": str(ACME_TENANT_ID), "k": "x", "q": "y", "v": 1}).split(".")[0]
    body = _click(forged + ".AAAA")
    assert (await drafting_client.post(url, content=body, headers=_signed(body))).status_code == 403

    # Right button, wrong Slack workspace.
    body = _click(value, team="T0OTHER")
    assert (await drafting_client.post(url, content=body, headers=_signed(body))).status_code == 200
    assert (
        "not connected" in json.loads(slack_env.routes["hook"].calls.last.request.content)["text"]
    )

    # A viewer (Ana) cannot approve; an unknown email cannot either.
    for email in ("ana.souza@acme-cloud.example", "stranger@elsewhere.example", None):
        _users_info(slack_env, email)
        body = _click(value)
        assert (
            await drafting_client.post(url, content=body, headers=_signed(body))
        ).status_code == 200
    [q] = await questions_of(question_id)
    assert q.status == "needs_review"


async def test_no_slack_connector_means_no_cards_and_a_working_test(
    drafting_client: httpx.AsyncClient, slack_env: respx.MockRouter
) -> None:
    await _routed(drafting_client)
    assert await _card_jobs() == []

    await _connect(drafting_client)
    res = await drafting_client.post("/api/v1/connectors/slack/test", headers=auth("mei"))
    assert res.status_code == 200, res.text
    assert res.json()["ok"] is True
    assert res.json()["connector"]["status"] == "active"

    await _connect(drafting_client, team="T0ELSEWHERE")
    res = await drafting_client.post("/api/v1/connectors/slack/test", headers=auth("mei"))
    assert res.json()["ok"] is False
    assert "different Slack workspace" in res.json()["detail"]
    assert res.json()["connector"]["status"] == "error"


async def test_a_task_resolved_in_the_app_before_posting_never_reaches_slack(
    drafting_client: httpx.AsyncClient, slack_env: respx.MockRouter
) -> None:
    await _connect(drafting_client)
    question_id = await _routed(drafting_client)
    [q] = await questions_of(question_id)
    res = await drafting_client.post(
        f"/api/v1/questions/{question_id}/review",
        headers=auth("lucas"),
        json={"action": "skip", "expected_version": q.answer_version},
    )
    assert res.status_code == 200, res.text
    assert await _drain_cards() == ["skipped"]
    assert not slack_env.routes["post"].called
