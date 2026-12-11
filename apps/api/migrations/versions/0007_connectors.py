"""Connectors (sealed credentials) and the MCP tool-call audit.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from raas_migration_helpers import disable_tenant_rls, enable_tenant_rls
from sqlalchemy.dialects import postgresql as pg

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

UUID = pg.UUID(as_uuid=True)
NOW = sa.text("now()")


def _tenant() -> sa.Column[object]:
    return sa.Column(
        "tenant_id",
        UUID,
        sa.ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


def upgrade() -> None:
    op.create_table(
        "connectors",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _tenant(),
        sa.Column("type", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("auth", sa.String(32), nullable=False),
        sa.Column("config", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("credential", pg.JSONB, nullable=False),
        sa.Column("credential_version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("last_checked_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.String(500)),
        sa.Column("created_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("tenant_id", "type", name="uq_connectors_tenant_type"),
        sa.CheckConstraint(
            "type IN ('github', 'entra', 'azure', 'slack')", name="ck_connectors_type_valid"
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'active', 'error', 'disabled')",
            name="ck_connectors_status_valid",
        ),
    )
    enable_tenant_rls("connectors")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON connectors TO raas_app, raas_ops")

    op.create_table(
        "tool_calls",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _tenant(),
        sa.Column("run_id", UUID, index=True),
        sa.Column("question_id", UUID),
        sa.Column("connector_type", sa.String(16), nullable=False),
        sa.Column("tool", sa.String(100), nullable=False),
        sa.Column("args", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("cached", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("result_digest", sa.String(64)),
        sa.Column("evidence_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error", sa.String(500)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint(
            "status IN ('ok', 'error', 'denied', 'rate_limited')",
            name="ck_tool_calls_status_valid",
        ),
    )
    op.create_index("ix_tool_calls_tenant_created", "tool_calls", ["tenant_id", "created_at"])
    enable_tenant_rls("tool_calls")
    # Append-only: the app may record and read calls, never rewrite them.
    # Default privileges grant everything; take back what an append-only audit must not allow.
    op.execute("GRANT SELECT, INSERT ON tool_calls TO raas_app")
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON tool_calls FROM raas_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON tool_calls TO raas_ops")
    op.execute("REVOKE UPDATE, TRUNCATE ON tool_calls FROM raas_ops")


def downgrade() -> None:
    disable_tenant_rls("tool_calls")
    op.drop_table("tool_calls")
    disable_tenant_rls("connectors")
    op.drop_table("connectors")
