"""Questionnaire exports.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from raas_migration_helpers import disable_tenant_rls, enable_tenant_rls
from sqlalchemy.dialects import postgresql as pg

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

UUID = pg.UUID(as_uuid=True)
NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "exports",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "tenant_id",
            UUID,
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "questionnaire_id",
            UUID,
            sa.ForeignKey("questionnaires.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(16), nullable=False, server_default="queued"),
        sa.Column("include_unapproved", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("blob_key", sa.String(1024)),
        sa.Column("sha256", sa.String(64)),
        sa.Column("size_bytes", sa.BigInteger),
        sa.Column("cells_written", sa.Integer, nullable=False, server_default="0"),
        sa.Column("skipped", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("error", sa.String(500)),
        sa.Column("created_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'ready', 'failed')", name="ck_exports_status_valid"
        ),
    )
    op.create_index(
        "ix_exports_tenant_questionnaire",
        "exports",
        ["tenant_id", "questionnaire_id", "created_at"],
    )
    enable_tenant_rls("exports")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON exports TO raas_app, raas_ops")


def downgrade() -> None:
    disable_tenant_rls("exports")
    op.drop_table("exports")
