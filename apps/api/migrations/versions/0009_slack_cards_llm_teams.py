"""Slack review cards on review tasks; per-tenant LiteLLM key versions.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-12
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("review_tasks", sa.Column("slack_message", pg.JSONB, nullable=True))
    op.add_column(
        "tenants",
        sa.Column("litellm_key_version", sa.Integer, nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("tenants", "litellm_key_version")
    op.drop_column("review_tasks", "slack_message")
