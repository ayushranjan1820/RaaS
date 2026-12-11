"""Questionnaire tables: questionnaires, questions, answers, runs, review tasks, run events.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from raas_migration_helpers import disable_tenant_rls, enable_tenant_rls
from sqlalchemy.dialects import postgresql as pg

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

UUID = pg.UUID(as_uuid=True)
NOW = sa.text("now()")
GEN_UUID = sa.text("gen_random_uuid()")
EMPTY_JSON = sa.text("'{}'::jsonb")
EMPTY_LIST = sa.text("'[]'::jsonb")
EMPTY_ARRAY = sa.text("'{}'")

QUESTIONNAIRE_STATUSES = (
    "('uploaded', 'analyzing', 'mapping_review', 'ready', 'running', 'in_review', "
    "'completed', 'exported', 'failed')"
)
QUESTION_STATUSES = (
    "('pending', 'queued', 'drafting', 'ready', 'needs_review', 'approved', 'rejected', "
    "'skipped', 'failed')"
)
# Mutable tables first; run_events is append-only for the app.
TABLES = ("questionnaires", "questions", "answers", "runs", "review_tasks", "run_events")


def _tenant_fk() -> sa.Column[object]:
    return sa.Column(
        "tenant_id",
        UUID,
        sa.ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


def _user_fk(name: str) -> sa.Column[object]:
    return sa.Column(name, UUID, sa.ForeignKey("users.id", ondelete="SET NULL"))


def _fk(name: str, table: str) -> sa.Column[object]:
    return sa.Column(name, UUID, sa.ForeignKey(f"{table}.id", ondelete="CASCADE"), nullable=False)


def _ts(name: str, *, nullable: bool = False) -> sa.Column[object]:
    if nullable:
        return sa.Column(name, sa.DateTime(timezone=True))
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=NOW)


def upgrade() -> None:
    op.create_table(
        "questionnaires",
        sa.Column("id", UUID, primary_key=True, server_default=GEN_UUID),
        _tenant_fk(),
        sa.Column("name", sa.String(300), nullable=False),
        sa.Column("customer", sa.String(200), nullable=False),
        sa.Column("deal_ref", sa.String(100)),
        sa.Column("due_date", sa.Date),
        sa.Column("disclosure_level", sa.SmallInteger, nullable=False),
        sa.Column("format", sa.String(8), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("mime", sa.String(127), nullable=False),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("blob_key", sa.String(512), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="uploaded"),
        sa.Column("template", sa.String(32)),
        sa.Column("structure", pg.JSONB),
        sa.Column("structure_confirmed", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("question_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error", sa.String(500)),
        sa.Column("meta", pg.JSONB, nullable=False, server_default=EMPTY_JSON),
        _user_fk("owner_id"),
        _user_fk("created_by"),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint("format IN ('xlsx', 'csv')", name="ck_questionnaires_format_valid"),
        sa.CheckConstraint(
            f"status IN {QUESTIONNAIRE_STATUSES}", name="ck_questionnaires_status_valid"
        ),
        sa.CheckConstraint(
            "disclosure_level BETWEEN 0 AND 2", name="ck_questionnaires_disclosure_valid"
        ),
    )
    op.create_index(
        "ix_questionnaires_tenant_created", "questionnaires", ["tenant_id", "created_at", "id"]
    )

    op.create_table(
        "questions",
        sa.Column("id", UUID, primary_key=True, server_default=GEN_UUID),
        _tenant_fk(),
        _fk("questionnaire_id", "questionnaires"),
        sa.Column("ordinal", sa.Integer, nullable=False),
        sa.Column("ref", sa.String(100), nullable=False),
        sa.Column("section", sa.String(300)),
        sa.Column("locator", pg.JSONB, nullable=False),
        sa.Column("answer_format", pg.JSONB, nullable=False),
        sa.Column("topic", sa.String(100)),
        sa.Column("cluster_id", UUID),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        _user_fk("assignee_id"),
        sa.Column("confidence", sa.Numeric(5, 4)),
        sa.Column("answer_version", sa.Integer, nullable=False, server_default="0"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error", sa.String(500)),
        _ts("created_at"),
        _ts("updated_at"),
        sa.Column("text", sa.Text, nullable=False),
        sa.UniqueConstraint(
            "questionnaire_id", "ordinal", name="uq_questions_questionnaire_ordinal"
        ),
        sa.CheckConstraint(f"status IN {QUESTION_STATUSES}", name="ck_questions_status_valid"),
    )
    op.create_index(
        "ix_questions_tenant_questionnaire",
        "questions",
        ["tenant_id", "questionnaire_id", "ordinal"],
    )
    op.create_index("ix_questions_tenant_status", "questions", ["tenant_id", "status"])

    op.create_table(
        "answers",
        sa.Column("id", UUID, primary_key=True, server_default=GEN_UUID),
        _tenant_fk(),
        _fk("question_id", "questions"),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("short_value", sa.String(200)),
        sa.Column("answer_text", sa.Text, nullable=False),
        sa.Column("citations", pg.JSONB, nullable=False, server_default=EMPTY_LIST),
        sa.Column("evidence", pg.JSONB, nullable=False, server_default=EMPTY_LIST),
        sa.Column("assumptions", pg.ARRAY(sa.String), nullable=False, server_default=EMPTY_ARRAY),
        sa.Column("flags", pg.ARRAY(sa.String), nullable=False, server_default=EMPTY_ARRAY),
        sa.Column("insufficient_evidence", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("confidence", sa.Numeric(5, 4)),
        sa.Column("breakdown", pg.JSONB, nullable=False, server_default=EMPTY_JSON),
        sa.Column("provenance", pg.JSONB, nullable=False, server_default=EMPTY_JSON),
        sa.Column("run_id", UUID, index=True),
        _user_fk("created_by"),
        _ts("created_at"),
        sa.UniqueConstraint("question_id", "version", name="uq_answers_question_version"),
        sa.CheckConstraint(
            "source IN ('draft', 'library', 'human')", name="ck_answers_source_valid"
        ),
    )
    op.create_index(
        "ix_answers_tenant_question", "answers", ["tenant_id", "question_id", "version"]
    )

    op.create_table(
        "runs",
        sa.Column("id", UUID, primary_key=True, server_default=GEN_UUID),
        _tenant_fk(),
        _fk("questionnaire_id", "questionnaires"),
        sa.Column("status", sa.String(16), nullable=False, server_default="running"),
        sa.Column("total", sa.Integer, nullable=False),
        sa.Column("completed", sa.Integer, nullable=False, server_default="0"),
        sa.Column("failed", sa.Integer, nullable=False, server_default="0"),
        sa.Column("budget_usd", sa.Numeric(12, 6), nullable=False),
        sa.Column("estimate_usd", sa.Numeric(12, 6), nullable=False),
        sa.Column("policy", sa.String(32), nullable=False),
        sa.Column("graph_version", sa.String(32), nullable=False),
        sa.Column("error", sa.String(500)),
        _user_fk("created_by"),
        _ts("created_at"),
        _ts("finished_at", nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'cancelled', 'failed')",
            name="ck_runs_status_valid",
        ),
    )
    op.create_index(
        "ix_runs_tenant_questionnaire", "runs", ["tenant_id", "questionnaire_id", "created_at"]
    )

    op.create_table(
        "review_tasks",
        sa.Column("id", UUID, primary_key=True, server_default=GEN_UUID),
        _tenant_fk(),
        _fk("question_id", "questions"),
        sa.Column("answer_version", sa.Integer, nullable=False),
        sa.Column("group_name", sa.String(100)),
        _user_fk("assignee_id"),
        sa.Column("reason", pg.ARRAY(sa.String), nullable=False, server_default=EMPTY_ARRAY),
        sa.Column("status", sa.String(16), nullable=False, server_default="open"),
        sa.Column("resolution", sa.String(16)),
        sa.Column("note", sa.String(2000)),
        _user_fk("resolved_by"),
        _ts("created_at"),
        _ts("resolved_at", nullable=True),
        sa.UniqueConstraint(
            "question_id", "answer_version", name="uq_review_tasks_question_version"
        ),
        sa.CheckConstraint(
            "status IN ('open', 'resolved', 'superseded')", name="ck_review_tasks_status_valid"
        ),
    )
    op.create_index(
        "ix_review_tasks_tenant_status", "review_tasks", ["tenant_id", "status", "created_at"]
    )

    op.create_table(
        "run_events",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        _tenant_fk(),
        _fk("questionnaire_id", "questionnaires"),
        sa.Column("run_id", UUID),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("payload", pg.JSONB, nullable=False, server_default=EMPTY_JSON),
        _ts("created_at"),
    )
    op.create_index("ix_run_events_questionnaire_id", "run_events", ["questionnaire_id", "id"])

    for table in TABLES:
        enable_tenant_rls(table)
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON questionnaires, questions, answers, runs, "
        "review_tasks TO raas_app, raas_ops"
    )
    # The progress feed is append-only for the app; purges run as raas_ops.
    op.execute("GRANT SELECT, INSERT ON run_events TO raas_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON run_events TO raas_ops")
    op.execute("GRANT USAGE, SELECT ON SEQUENCE run_events_id_seq TO raas_app, raas_ops")


def downgrade() -> None:
    for table in reversed(TABLES):
        disable_tenant_rls(table)
        op.drop_table(table)
