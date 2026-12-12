"""
Slack review cards for routed answers (human-in-the-loop from Slack).

Lifecycle:
1. When a review task is created, or an open task with a posted card is resolved or superseded,
   `schedule` enqueues `review.slack_card` in the same transaction (only if the tenant has an
   enabled Slack connector).
2. The job (`sync_card`) renders the task's current state: it posts the card the first time
   (storing `{team, channel, ts}` on the task) and updates it afterwards, so a card always
   shows whether the answer is still open, approved (and by whom), rejected or superseded.
   Jobs for one task are serialized by a Procrastinate lock.
3. Clicking Approve (`approve_from_slack`) maps the Slack user to a RaaS member by their Slack
   profile email, checks they may review, and applies the same version-guarded review action
   as the app: a double click or a click on a stale card is a conflict, never a second approval.

Edits and rejections need the full source pane and a reason, so the card links to the app for
those. Slack bot tokens are sealed under the notifier key (`raas_core.vault`, purpose "notify").
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from raas_core import audit, slack
from raas_core.db import tenant_session
from raas_core.jobs import AlreadyEnqueuedError, Queue, enqueue
from raas_core.models import (
    Answer,
    Connector,
    Membership,
    Question,
    Questionnaire,
    ReviewTask,
    User,
)
from raas_core.settings import Settings, get_settings
from raas_core.tenancy import Role, TenantContext
from raas_core.vault import Owner, VaultError, create_vault

log = logging.getLogger(__name__)

CARD_TASK = "review.slack_card"
REVIEWER_ROLES = frozenset(
    {Role.ADMIN.value, Role.KNOWLEDGE_MANAGER.value, Role.EDITOR.value, Role.REVIEWER.value}
)


async def slack_connector(session: AsyncSession) -> Connector | None:
    """The tenant's enabled Slack connector (RLS scopes the query to the session's tenant)."""
    return (
        await session.execute(
            select(Connector).where(Connector.type == "slack", Connector.enabled.is_(True))
        )
    ).scalar_one_or_none()


async def schedule(
    session: AsyncSession, tenant_id: uuid.UUID, task_ids: Iterable[uuid.UUID]
) -> int:
    """Enqueue a card sync per task, in the caller's transaction. Returns how many."""
    ids = list(dict.fromkeys(task_ids))
    if not ids or await slack_connector(session) is None:
        return 0
    queued = 0
    for task_id in ids:
        try:
            await enqueue(
                session,
                CARD_TASK,
                queue=Queue.MAINTENANCE,
                tenant_id=tenant_id,
                args={"task_id": str(task_id)},
                lock=f"slack-card:{task_id}",
                queueing_lock=f"slack-card:{task_id}",
            )
            queued += 1
        except AlreadyEnqueuedError:
            continue  # a waiting sync will render the latest state anyway
    return queued


async def _token(connector: Connector, settings: Settings) -> SecretStr:
    owner = Owner(connector.tenant_id, connector.type, connector.id, connector.credential_version)
    secret = await create_vault(settings, purpose="notify").open(connector.credential, owner)
    return SecretStr(str(secret["bot_token"]))


@dataclass(frozen=True, slots=True)
class _Target:
    team: str
    channel: str
    token: SecretStr


async def _load_card(session: AsyncSession, task: ReviewTask, settings: Settings) -> slack.CardView:
    question = await session.get(Question, task.question_id)
    assert question is not None
    questionnaire = await session.get(Questionnaire, question.questionnaire_id)
    assert questionnaire is not None
    answer = (
        await session.execute(
            select(Answer).where(
                Answer.question_id == task.question_id, Answer.version == task.answer_version
            )
        )
    ).scalar_one_or_none()
    resolver = None
    if task.resolved_by is not None:
        user = await session.get(User, task.resolved_by)
        resolver = user.display_name if user else None
    evidence = [
        (
            f"{e.get('connector', '?')}.{e.get('tool', '?')}",
            f"{e.get('claim', '')} = {e.get('value', '')}",
            e.get("passing"),
        )
        for e in (answer.evidence if answer else [])
    ]
    action = None
    if task.status == "open":
        action = slack.sign_action(
            {
                "t": str(task.tenant_id),
                "k": str(task.id),
                "q": str(task.question_id),
                "v": task.answer_version,
            },
            settings,
        )
    return slack.CardView(
        questionnaire=questionnaire.name,
        customer=questionnaire.customer,
        question_ref=question.ref,
        question_text=question.text,
        answer_version=task.answer_version,
        short_value=answer.short_value if answer else None,
        answer_text=answer.answer_text if answer else None,
        confidence=answer.confidence if answer else None,
        reasons=list(task.reason),
        citations=len(answer.citations) if answer else 0,
        evidence=evidence,
        status=task.status,
        resolution=task.resolution,
        resolved_by=resolver,
        link=(
            f"{settings.web_base_url.rstrip('/')}/questionnaires/{questionnaire.id}"
            f"?question={question.id}"
        ),
        action_value=action,
    )


async def sync_card(
    tenant_id: uuid.UUID, task_id: uuid.UUID, settings: Settings | None = None
) -> str:
    """Post or update the task's card. Returns what happened (for logs and tests).

    Slack errors propagate (`slack.SlackError`) so the job can retry rate limits; a refused
    token or a removed channel marks the connector in error instead.
    """
    settings = settings or get_settings()
    async with tenant_session(tenant_id) as session:
        task = await session.get(ReviewTask, task_id)
        if task is None:
            return "gone"
        connector = await slack_connector(session)
        if connector is None:
            return "no_slack"
        team = str(connector.config.get("team_id", ""))
        posted = task.slack_message if (task.slack_message or {}).get("team") == team else None
        if posted is None and task.status != "open":
            return "skipped"  # resolved before its card went out: nothing to tell Slack
        view = await _load_card(session, task, settings)
        try:
            target = _Target(
                team, str(connector.config["channel_id"]), await _token(connector, settings)
            )
        except (VaultError, KeyError) as exc:
            log.warning("slack card task=%s: credential unusable: %r", task_id, exc)
            await _mark(tenant_id, connector.id, connector.credential_version, error="credential")
            return "credential_error"
        connector_id, version = connector.id, connector.credential_version

    text, blocks = slack.review_card(view)
    client = slack.SlackClient(target.token, settings)
    try:
        if posted is None:
            ts = await client.post_message(target.channel, text, blocks)
        else:
            await client.update_message(str(posted["channel"]), str(posted["ts"]), text, blocks)
    except slack.SlackError as exc:
        if exc.code in (
            "invalid_auth",
            "account_inactive",
            "token_revoked",
            "not_in_channel",
            "channel_not_found",
            "is_archived",
            "missing_scope",
        ):
            await _mark(tenant_id, connector_id, version, error=exc.code)
            return f"slack_error:{exc.code}"
        if exc.code == "message_not_found":
            return "message_gone"
        raise
    if posted is not None:
        return "updated"
    async with tenant_session(tenant_id) as session, session.begin():
        row = await session.get(ReviewTask, task_id, with_for_update=True)
        if row is not None:
            row.slack_message = {"team": target.team, "channel": target.channel, "ts": ts}
            if row.status != "open":
                # Resolved while the card was being posted: render the final state too.
                await schedule(session, tenant_id, [row.id])
    await _mark(tenant_id, connector_id, version, error=None)
    return "posted"


async def _mark(
    tenant_id: uuid.UUID, connector_id: uuid.UUID, version: int, *, error: str | None
) -> None:
    async with tenant_session(tenant_id) as session, session.begin():
        row = await session.get(Connector, connector_id, with_for_update=True)
        if row is None or row.credential_version != version:
            return
        if error is None and row.status == "active":
            return
        row.status = "error" if error else "active"
        row.last_error = f"Slack: {error}" if error else None
        row.last_checked_at = datetime.now(UTC)


# --- connection test ---------------------------------------------------------------------------


async def check(connector: Connector, settings: Settings | None = None) -> tuple[bool, str | None]:
    """`auth.test` with the stored bot token; the workspace must be the configured one."""
    settings = settings or get_settings()
    try:
        token = await _token(connector, settings)
    except VaultError, KeyError:
        return False, "The stored Slack token could not be opened"
    try:
        info = await slack.SlackClient(token, settings).auth_test()
    except slack.SlackError as exc:
        return False, f"Slack refused the token ({exc.code})"
    if str(info.get("team_id")) != str(connector.config.get("team_id")):
        return False, "The token belongs to a different Slack workspace than the one configured"
    return True, None


# --- approve from Slack ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SlackOutcome:
    ok: bool
    message: str


async def approve_from_slack(
    action: dict[str, Any],
    *,
    team_id: str,
    slack_user: str,
    settings: Settings | None = None,
) -> SlackOutcome:
    """Apply an Approve click. `action` is the verified button value (see `slack.sign_action`)."""
    from raas_core.questionnaires import review as reviewing  # avoid an import cycle

    settings = settings or get_settings()
    try:
        tenant_id = uuid.UUID(str(action["t"]))
        task_id = uuid.UUID(str(action["k"]))
        question_id = uuid.UUID(str(action["q"]))
        version = int(action["v"])
    except (KeyError, ValueError) as exc:
        raise slack.SlackSignatureError("malformed action") from exc

    async with tenant_session(tenant_id) as session:
        connector = await slack_connector(session)
        if connector is None or str(connector.config.get("team_id")) != team_id:
            return SlackOutcome(False, "This Slack workspace is not connected to RaaS any more.")
        token = await _token(connector, settings)
    try:
        email = await slack.SlackClient(token, settings).user_email(slack_user)
    except slack.SlackError as exc:
        log.warning("slack users.info failed: %s", exc.code)
        return SlackOutcome(False, "Could not look up your Slack profile; review in RaaS instead.")
    if not email:
        return SlackOutcome(False, "Your Slack profile has no email RaaS can match.")

    async with tenant_session(tenant_id) as session, session.begin():
        member = (
            await session.execute(
                select(User, Membership)
                .join(Membership, Membership.user_id == User.id)
                .where(Membership.tenant_id == tenant_id, func.lower(User.email) == email)
            )
        ).first()
        if member is None or member[1].role not in REVIEWER_ROLES:
            return SlackOutcome(False, "Your Slack email is not a reviewer in this RaaS workspace.")
        user, membership = member
        task = await session.get(ReviewTask, task_id)
        if task is None or task.question_id != question_id:
            return SlackOutcome(False, "This review card is no longer valid.")
        try:
            async with session.begin_nested():
                done = await reviewing.review(
                    session,
                    question_id,
                    "approve",
                    expected_version=version,
                    user_id=user.id,
                    note="Approved in Slack",
                )
        except reviewing.ReviewError as exc:
            return SlackOutcome(False, f"Not approved: {exc.detail}")
        ctx = TenantContext(tenant_id=tenant_id, user_id=user.id, role=Role(membership.role))
        await audit.record(
            session,
            ctx,
            "answer.approve",
            target_type="question",
            target_id=str(question_id),
            meta={
                "version": done.question.answer_version,
                "via": "slack",
                "slack_user": slack_user,
            },
        )
    return SlackOutcome(True, f"Approved answer v{version}.")
