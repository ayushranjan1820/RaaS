"""Tenancy and governance tables with row-level security.

Revision ID: 0001
Revises:
Create Date: 2026-12-10
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from raas_migration_helpers import disable_tenant_rls, enable_tenant_rls
from sqlalchemy.dialects import postgresql as pg

revision = "0001"
down_revision = None
branch_labels = ("raas",)
depends_on = None

UUID = pg.UUID(as_uuid=True)
JSONB_EMPTY = sa.text("'{}'::jsonb")
NOW = sa.text("now()")
GEN_UUID = sa.text("gen_random_uuid()")

RLS_TABLES = {
    "tenants": "id",
    "memberships": "tenant_id",
    "groups": "tenant_id",
    "group_members": "tenant_id",
    "topic_owners": "tenant_id",
    "feature_flags": "tenant_id",
    "audit_events": "tenant_id",
    "usage_ledger": "tenant_id",
}


def _tenant_fk() -> sa.Column[object]:
    return sa.Column(
        "tenant_id",
        UUID,
        sa.ForeignKey("tenants.id", ondelete="CASCADE", name=None),
        nullable=False,
        index=True,
    )


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("id", UUID, primary_key=True, server_default=GEN_UUID),
        sa.Column("slug", sa.String(63), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("plan", sa.String(32), nullable=False, server_default="pilot"),
        sa.Column("settings", pg.JSONB, nullable=False, server_default=JSONB_EMPTY),
        sa.Column("litellm_team_id", sa.String(128)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )
    op.create_table(
        "users",
        sa.Column("id", UUID, primary_key=True, server_default=GEN_UUID),
        sa.Column("keycloak_sub", sa.String(255), nullable=False, unique=True),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )
    op.create_table(
        "memberships",
        sa.Column("id", UUID, primary_key=True, server_default=GEN_UUID),
        _tenant_fk(),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("tenant_id", "user_id", name="uq_memberships_tenant_user"),
        sa.CheckConstraint(
            "role IN ('admin', 'knowledge_manager', 'editor', 'reviewer', 'viewer')",
            name="ck_memberships_role_valid",
        ),
    )
    op.create_index("ix_memberships_user_id", "memberships", ["user_id"])
    op.create_table(
        "groups",
        sa.Column("id", UUID, primary_key=True, server_default=GEN_UUID),
        _tenant_fk(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("tenant_id", "name", name="uq_groups_tenant_name"),
    )
    op.create_table(
        "group_members",
        _tenant_fk(),
        sa.Column(
            "group_id", UUID, sa.ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    )
    op.create_table(
        "topic_owners",
        sa.Column("id", UUID, primary_key=True, server_default=GEN_UUID),
        _tenant_fk(),
        sa.Column("topic", sa.String(100), nullable=False),
        sa.Column("group_id", UUID, sa.ForeignKey("groups.id", ondelete="CASCADE"), nullable=False),
        sa.UniqueConstraint("tenant_id", "topic", name="uq_topic_owners_tenant_topic"),
    )
    op.create_table(
        "feature_flags",
        sa.Column("id", UUID, primary_key=True, server_default=GEN_UUID),
        _tenant_fk(),
        sa.Column("key", sa.String(100), nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("payload", pg.JSONB, nullable=False, server_default=JSONB_EMPTY),
        sa.UniqueConstraint("tenant_id", "key", name="uq_feature_flags_tenant_key"),
    )
    op.create_table(
        "audit_events",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
        _tenant_fk(),
        sa.Column("actor_id", UUID),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("target_type", sa.String(50)),
        sa.Column("target_id", sa.String(100)),
        sa.Column("ip", pg.INET),
        sa.Column("meta", pg.JSONB, nullable=False, server_default=JSONB_EMPTY),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
    )
    op.create_index("ix_audit_events_tenant_created", "audit_events", ["tenant_id", "created_at"])
    op.create_table(
        "usage_ledger",
        sa.Column("id", sa.BigInteger, sa.Identity(always=True), primary_key=True),
        _tenant_fk(),
        sa.Column("run_id", UUID, index=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("model_alias", sa.String(32)),
        sa.Column("tokens_in", sa.Integer, nullable=False, server_default="0"),
        sa.Column("tokens_out", sa.Integer, nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=False, server_default="0"),
        sa.Column("meta", pg.JSONB, nullable=False, server_default=JSONB_EMPTY),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint(
            "kind IN ('reservation', 'actual', 'release')", name="ck_usage_ledger_kind_valid"
        ),
    )

    for table, column in RLS_TABLES.items():
        enable_tenant_rls(table, column)

    # Explicit grants (in addition to bootstrap default privileges), then narrow:
    # audit_events and usage_ledger are append-only for every runtime role.
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO raas_app, raas_ops"
    )
    op.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO raas_app, raas_ops")
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON audit_events FROM raas_app, raas_ops")
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON usage_ledger FROM raas_app")
    # Users are global (one person, many workspaces); runtime roles may not delete them.
    op.execute("REVOKE DELETE, TRUNCATE ON users FROM raas_app")


def downgrade() -> None:
    for table in RLS_TABLES:
        disable_tenant_rls(table)
    for table in (
        "usage_ledger",
        "audit_events",
        "feature_flags",
        "topic_owners",
        "group_members",
        "groups",
        "memberships",
        "users",
        "tenants",
    ):
        op.drop_table(table)
