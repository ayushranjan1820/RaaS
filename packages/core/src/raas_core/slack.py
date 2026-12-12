"""
Slack: a minimal Web API client, request signature checks and review-card blocks.

- `SlackClient` makes one fresh HTTP client per call with the tenant's bot token (no shared
  client or token cache), never follows redirects and surfaces Slack's `ok: false` errors.
- `verify_request` checks Slack's `X-Slack-Signature` (HMAC-SHA256 over `v0:<ts>:<body>`)
  with a replay window.
- `sign_action` / `verify_action`: button values carry what a click acts on (tenant, task,
  question, answer version, Slack team), signed by us. Slack's signature only proves a request
  came from Slack, and any workspace with our app could post a message with forged buttons;
  our signature proves the button came from a card we posted.
- `review_card` renders a review card. Question and answer text are customer content, so they
  are sent as `plain_text` (no mrkdwn: no links, mentions or formatting injection).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import SecretStr

from raas_core.settings import Settings, get_settings

APPROVE_ACTION = "raas_approve"
OPEN_ACTION = "raas_open"
RESPONSE_URL_PREFIX = "https://hooks.slack.com/"


class SlackError(Exception):
    def __init__(self, code: str, retry_after: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


class SlackSignatureError(Exception):
    """The request is not from Slack, or is too old to trust."""


class SlackClient:
    def __init__(self, token: SecretStr, settings: Settings | None = None) -> None:
        self._token = token
        self._settings = settings or get_settings()

    async def call(
        self, method: str, payload: dict[str, Any], *, form: bool = False
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._token.get_secret_value()}"}
        async with httpx.AsyncClient(
            base_url=self._settings.slack_api_base_url.rstrip("/"),
            timeout=10.0,
            follow_redirects=False,
        ) as client:
            try:
                if form:
                    res = await client.post(f"/{method}", data=payload, headers=headers)
                else:
                    res = await client.post(f"/{method}", json=payload, headers=headers)
            except httpx.HTTPError as exc:
                raise SlackError(f"unreachable: {type(exc).__name__}") from exc
        if res.status_code == 429:
            raise SlackError("ratelimited", int(res.headers.get("Retry-After", "30") or 30))
        if res.status_code >= 400:
            raise SlackError(f"http_{res.status_code}")
        body: dict[str, Any] = res.json()
        if not body.get("ok"):
            raise SlackError(str(body.get("error") or "unknown_error"))
        return body

    async def auth_test(self) -> dict[str, Any]:
        return await self.call("auth.test", {}, form=True)

    async def post_message(self, channel: str, text: str, blocks: list[dict[str, Any]]) -> str:
        body = await self.call(
            "chat.postMessage",
            {"channel": channel, "text": text, "blocks": blocks, "unfurl_links": False},
        )
        return str(body["ts"])

    async def update_message(
        self, channel: str, ts: str, text: str, blocks: list[dict[str, Any]]
    ) -> None:
        await self.call(
            "chat.update", {"channel": channel, "ts": ts, "text": text, "blocks": blocks}
        )

    async def user_email(self, user_id: str) -> str | None:
        body = await self.call("users.info", {"user": user_id}, form=True)
        user = body.get("user") or {}
        if user.get("deleted") or user.get("is_bot"):
            return None
        email = (user.get("profile") or {}).get("email")
        return str(email).lower() if email else None


async def respond(response_url: str, text: str) -> None:
    """Reply privately to the clicking user (Slack's `response_url`; hooks.slack.com only)."""
    if not response_url.startswith(RESPONSE_URL_PREFIX):
        return
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
        try:
            await client.post(
                response_url,
                json={"response_type": "ephemeral", "replace_original": False, "text": text},
            )
        except httpx.HTTPError:
            return  # a lost acknowledgement; the card update shows the outcome anyway


# --- request and action signatures -------------------------------------------------------------


def verify_request(
    secret: SecretStr,
    timestamp: str | None,
    signature: str | None,
    body: bytes,
    *,
    max_age_seconds: int = 300,
    now: float | None = None,
) -> None:
    if not timestamp or not signature or not timestamp.isdigit():
        raise SlackSignatureError("missing Slack signature headers")
    if abs((now or time.time()) - int(timestamp)) > max_age_seconds:
        raise SlackSignatureError("stale Slack request")
    base = b"v0:" + timestamp.encode() + b":" + body
    expected = (
        "v0=" + hmac.new(secret.get_secret_value().encode(), base, hashlib.sha256).hexdigest()
    )
    if not hmac.compare_digest(expected, signature):
        raise SlackSignatureError("bad Slack signature")


def _action_key(settings: Settings) -> bytes:
    # Domain-separated from consent `state` signatures, which use the same secret.
    secret = settings.connector_state_secret.get_secret_value().encode()
    return hmac.new(secret, b"raas:slack-action:v1", hashlib.sha256).digest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def sign_action(data: dict[str, Any], settings: Settings | None = None) -> str:
    body = _b64(json.dumps(data, separators=(",", ":"), sort_keys=True).encode())
    mac = _b64(hmac.new(_action_key(settings or get_settings()), body.encode(), "sha256").digest())
    return f"{body}.{mac}"


def verify_action(value: str, settings: Settings | None = None) -> dict[str, Any]:
    body, _, mac = value.partition(".")
    expected = _b64(
        hmac.new(_action_key(settings or get_settings()), body.encode(), "sha256").digest()
    )
    if not mac or not hmac.compare_digest(expected, mac):
        raise SlackSignatureError("bad action signature")
    try:
        data: dict[str, Any] = json.loads(_unb64(body))
    except ValueError as exc:
        raise SlackSignatureError("malformed action") from exc
    return data


# --- review cards ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CardView:
    questionnaire: str
    customer: str
    question_ref: str
    question_text: str
    answer_version: int
    short_value: str | None
    answer_text: str | None
    confidence: float | None
    reasons: list[str]
    citations: int
    evidence: list[tuple[str, str, bool | None]] = field(default_factory=list)
    status: str = "open"  # open | resolved | superseded
    resolution: str | None = None
    resolved_by: str | None = None
    link: str = ""
    action_value: str | None = None


def _plain(text: str, limit: int) -> dict[str, Any]:
    clean = text.strip() or "-"
    if len(clean) > limit:
        clean = clean[: limit - 1] + "…"
    return {"type": "plain_text", "text": clean, "emoji": False}


REASONS = {
    "live_contradiction": "a live check contradicts the answer",
    "low_confidence": "confidence is below the threshold",
    "insufficient_evidence": "the documents do not support an answer",
    "invalid_citation": "a citation could not be verified",
    "uncited": "the answer has no citations",
    "soc2_exception": "the SOC 2 report notes an exception",
    "expired_source": "a source has expired",
    "contradiction": "the answer contradicts its sources",
    "unsupported_short_value": "the short answer is not supported",
}


def review_card(view: CardView) -> tuple[str, list[dict[str, Any]]]:
    """(fallback text, blocks) for a review task in its current state."""
    title = f"{view.question_ref} · {view.questionnaire} ({view.customer})"
    text = f"Review needed: {title}"
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": _plain(title, 150)},
        {"type": "section", "text": _plain(view.question_text, 2900)},
    ]
    answer = view.answer_text or "(no answer drafted)"
    if view.short_value:
        answer = f"{view.short_value}. {answer}"
    blocks.append({"type": "section", "text": _plain(f"Drafted answer: {answer}", 2900)})
    facts = [f"Answer v{view.answer_version}"]
    if view.confidence is not None:
        facts.append(f"confidence {round(view.confidence * 100)}%")
    facts.append(f"{view.citations} citation{'s' if view.citations != 1 else ''}")
    if view.reasons:
        facts.append("why: " + "; ".join(REASONS.get(r, r.replace("_", " ")) for r in view.reasons))
    blocks.append({"type": "context", "elements": [_plain(" · ".join(facts), 2000)]})
    if view.evidence:
        lines = []
        for source, claim, passing in view.evidence[:6]:
            mark = "pass" if passing else ("FAIL" if passing is False else "info")
            lines.append(f"[{mark}] {source}: {claim}")
        blocks.append(
            {"type": "section", "text": _plain("Live evidence:\n" + "\n".join(lines), 2900)}
        )

    if view.status == "open" and view.action_value:
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "action_id": APPROVE_ACTION,
                        "style": "primary",
                        "text": _plain("Approve", 75),
                        "value": view.action_value,
                        "confirm": {
                            "title": _plain("Approve this answer?", 100),
                            "text": _plain(
                                f"Approves answer v{view.answer_version} as drafted.", 300
                            ),
                            "confirm": _plain("Approve", 30),
                            "deny": _plain("Cancel", 30),
                        },
                    },
                    {
                        "type": "button",
                        "action_id": OPEN_ACTION,
                        "text": _plain("Edit or reject in RaaS", 75),
                        "url": view.link,
                    },
                ],
            }
        )
    else:
        if view.status == "resolved":
            done = {"approve": "Approved", "edit": "Edited and approved", "reject": "Rejected"}
            outcome = done.get(view.resolution or "", "Resolved")
            if view.resolution == "skip":
                outcome = "Skipped"
        else:
            outcome = "Superseded by a newer answer"
        who = f" by {view.resolved_by}" if view.resolved_by and view.status == "resolved" else ""
        blocks.append({"type": "context", "elements": [_plain(f"{outcome}{who}.", 300)]})
        text = f"{outcome}: {title}"
    return text, blocks
