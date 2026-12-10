"""
Seed the fictional "Acme Cloud" demo tenant (idempotent). Runs as raas_app through RLS, like the
service itself:

    uv run --package raas-api python -m raas_api.seed
"""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from raas_core import db
from raas_core.models import (
    DEFAULT_TENANT_SETTINGS,
    FeatureFlag,
    Group,
    GroupMember,
    Membership,
    Tenant,
    TopicOwner,
    User,
)

NAMESPACE = uuid.UUID("6f1b8f8e-3c1a-4d2e-9a43-2a4f2b6f9c11")


def stable_id(kind: str, key: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{kind}:{key}")


ACME_TENANT_ID = stable_id("tenant", "acme-cloud")


def subject(handle: str) -> str:
    """OIDC subject of a demo user (the user id in deploy/compose/keycloak/raas-realm.json)."""
    return str(stable_id("kc-user", handle))


USERS = [
    (subject("priya"), "priya.raman@acme-cloud.example", "Priya Raman", "knowledge_manager"),
    (subject("daniel"), "daniel.okafor@acme-cloud.example", "Daniel Okafor", "editor"),
    (subject("mei"), "mei.tanaka@acme-cloud.example", "Mei Tanaka", "admin"),
    (subject("lucas"), "lucas.moreau@acme-cloud.example", "Lucas Moreau", "reviewer"),
    (subject("ana"), "ana.souza@acme-cloud.example", "Ana Souza", "viewer"),
]
GROUPS = {
    "all": [subject("priya"), subject("daniel"), subject("mei"), subject("lucas"), subject("ana")],
    "security": [subject("priya"), subject("mei")],
    "sales-engineering": [subject("daniel")],
    "platform": [subject("lucas")],
    "people-ops": [],
    "legal": [],
}
TOPIC_OWNERS = {
    "Identity & access": "security",
    "Encryption": "security",
    "Resilience": "platform",
    "Privacy": "legal",
    "People security": "people-ops",
}


async def _seed(session: AsyncSession) -> bool:
    if await session.get(Tenant, ACME_TENANT_ID) is not None:
        return False
    session.add(
        Tenant(
            id=ACME_TENANT_ID,
            slug="acme-cloud",
            name="Acme Cloud",
            plan="pilot",
            settings={
                **DEFAULT_TENANT_SETTINGS,
                "disclosable_groups": ["all", "security", "sales-engineering"],
            },
        )
    )
    user_ids: dict[str, uuid.UUID] = {}
    for sub, email, name, _role in USERS:
        existing = (
            await session.execute(select(User).where(User.keycloak_sub == sub))
        ).scalar_one_or_none()
        user = existing or User(
            id=stable_id("user", sub), keycloak_sub=sub, email=email, display_name=name
        )
        if existing is None:
            session.add(user)
        user_ids[sub] = user.id
    # No ORM relationships are declared, so flush parents explicitly before inserting children.
    await session.flush()
    for sub, _email, _name, role in USERS:
        session.add(Membership(tenant_id=ACME_TENANT_ID, user_id=user_ids[sub], role=role))
    await session.flush()

    group_ids: dict[str, uuid.UUID] = {}
    for name, members in GROUPS.items():
        group = Group(id=stable_id("group", f"acme:{name}"), tenant_id=ACME_TENANT_ID, name=name)
        session.add(group)
        group_ids[name] = group.id
        await session.flush()
        for sub in members:
            session.add(
                GroupMember(tenant_id=ACME_TENANT_ID, group_id=group.id, user_id=user_ids[sub])
            )
    for topic, group_name in TOPIC_OWNERS.items():
        session.add(
            TopicOwner(tenant_id=ACME_TENANT_ID, topic=topic, group_id=group_ids[group_name])
        )
    for key, enabled in {
        "live_verification": False,
        "slack_review": False,
        "workbook_agent": False,
    }.items():
        session.add(FeatureFlag(tenant_id=ACME_TENANT_ID, key=key, enabled=enabled))
    await session.commit()
    return True


async def main() -> None:
    db.init_engine()
    try:
        async with db.tenant_session(ACME_TENANT_ID) as session:
            created = await _seed(session)
        print(f"Acme Cloud tenant {ACME_TENANT_ID}: {'created' if created else 'already present'}")
    finally:
        await db.dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
