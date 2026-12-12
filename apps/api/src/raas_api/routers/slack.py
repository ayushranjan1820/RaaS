"""
Slack interactivity: the Approve button on review cards.

Slack posts `application/x-www-form-urlencoded` with a `payload` JSON field. The request must
carry a valid Slack signature (checked over the raw body, with a 5-minute replay window) and
the button value must carry our own signature (`raas_core.slack.sign_action`), so a card
forged in another workspace that installed the app cannot act on a tenant's answers. The
action itself is `raas_core.review_cards.approve_from_slack`; the outcome is sent privately to
the clicking user through Slack's `response_url`, and the card is re-rendered by a job.
"""

from __future__ import annotations

import json
import logging
from typing import Annotated, Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Header, Request, Response

from raas_api.problems import Problem
from raas_core import review_cards, slack
from raas_core.settings import get_settings

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/integrations/slack", tags=["integrations"])

MAX_BODY = 64 * 1024


@router.post("/interactivity", status_code=200, include_in_schema=False)
async def interactivity(
    request: Request,
    timestamp: Annotated[str | None, Header(alias="X-Slack-Request-Timestamp")] = None,
    signature: Annotated[str | None, Header(alias="X-Slack-Signature")] = None,
) -> Response:
    settings = get_settings()
    if settings.slack_signing_secret is None:
        raise Problem(404, "Slack is not configured")
    body = await request.body()
    if len(body) > MAX_BODY:
        raise Problem(413, "Request too large")
    try:
        slack.verify_request(
            settings.slack_signing_secret,
            timestamp,
            signature,
            body,
            max_age_seconds=settings.slack_max_request_age_seconds,
        )
    except slack.SlackSignatureError as exc:
        raise Problem(401, "Invalid Slack signature") from exc

    try:
        payload: dict[str, Any] = json.loads(parse_qs(body.decode())["payload"][0])
    except (KeyError, IndexError, ValueError) as exc:
        raise Problem(400, "Malformed Slack payload") from exc
    if payload.get("type") != "block_actions":
        return Response(status_code=200)
    action = next(
        (a for a in payload.get("actions") or [] if a.get("action_id") == slack.APPROVE_ACTION),
        None,
    )
    if action is None:
        return Response(status_code=200)  # e.g. the "open in RaaS" link button

    try:
        value = slack.verify_action(str(action.get("value") or ""), settings)
        outcome = await review_cards.approve_from_slack(
            value,
            team_id=str((payload.get("team") or {}).get("id") or ""),
            slack_user=str((payload.get("user") or {}).get("id") or ""),
            settings=settings,
        )
    except slack.SlackSignatureError as exc:
        log.warning("slack action refused: %s", exc)
        raise Problem(403, "This button was not issued by RaaS") from exc
    log.info("slack approve: ok=%s", outcome.ok)
    await slack.respond(str(payload.get("response_url") or ""), outcome.message)
    return Response(status_code=200)
