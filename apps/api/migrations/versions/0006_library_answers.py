"""Answer library: approved answers for reuse, with inherited classification and ACLs.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from raas_migration_helpers import disable_tenant_rls, enable_tenant_rls
from sqlalchemy.dialects import postgresql as pg

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

UUID = pg.UUID(as_uuid=True)
NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "library_answers",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "tenant_id",
            UUID,
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("question", sa.Text, nullable=False),
        sa.Column("answer_format", pg.JSONB, nullable=False),
        sa.Column("short_value", sa.String(200)),
        sa.Column("answer_text", sa.Text, nullable=False),
        sa.Column("citations", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("sources", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("topic", sa.String(100)),
        sa.Column("classification", sa.Integer, nullable=False),
        sa.Column(
            "acl_groups", pg.ARRAY(sa.String), nullable=False, server_default=sa.text("'{}'")
        ),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("source_question_id", UUID, sa.ForeignKey("questions.id", ondelete="SET NULL")),
        sa.Column("approved_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("tenant_id", "key", name="uq_library_answers_tenant_key"),
        sa.CheckConstraint(
            "status IN ('active', 'stale', 'archived')", name="ck_library_answers_status_valid"
        ),
    )
    op.create_index("ix_library_answers_tenant_status", "library_answers", ["tenant_id", "status"])
    enable_tenant_rls("library_answers")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON library_answers TO raas_app, raas_ops")


def downgrade() -> None:
    disable_tenant_rls("library_answers")
    op.drop_table("library_answers")
