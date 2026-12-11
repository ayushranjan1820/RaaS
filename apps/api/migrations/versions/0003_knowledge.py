"""Knowledge tables: documents, document ACLs and chunks, with row-level security.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-11
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from raas_migration_helpers import disable_tenant_rls, enable_tenant_rls
from sqlalchemy.dialects import postgresql as pg

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

UUID = pg.UUID(as_uuid=True)
NOW = sa.text("now()")
GEN_UUID = sa.text("gen_random_uuid()")

DOCUMENT_KINDS = "('soc2_report', 'policy', 'certificate', 'architecture', 'procedure', 'other')"
DOCUMENT_STATUSES = (
    "('uploaded', 'scanning', 'parsing', 'indexing', 'indexed', 'failed', 'quarantined', "
    "'superseded', 'deleting')"
)
TABLES = ("documents", "document_acl", "chunks")


def _tenant_fk() -> sa.Column[object]:
    return sa.Column(
        "tenant_id",
        UUID,
        sa.ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


def upgrade() -> None:
    op.create_table(
        "documents",
        sa.Column("id", UUID, primary_key=True, server_default=GEN_UUID),
        _tenant_fk(),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False, server_default="other"),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("mime", sa.String(127), nullable=False),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("blob_key", sa.String(512), nullable=False),
        sa.Column("classification", sa.SmallInteger, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="uploaded"),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("supersedes_id", UUID, sa.ForeignKey("documents.id", ondelete="SET NULL")),
        sa.Column("valid_until", sa.Date),
        sa.Column("page_count", sa.Integer),
        sa.Column("chunk_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error", sa.String(500)),
        sa.Column("meta", pg.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("owner_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint(f"kind IN {DOCUMENT_KINDS}", name="ck_documents_kind_valid"),
        sa.CheckConstraint(f"status IN {DOCUMENT_STATUSES}", name="ck_documents_status_valid"),
        sa.CheckConstraint(
            "classification BETWEEN 0 AND 3", name="ck_documents_classification_valid"
        ),
    )
    op.create_index("ix_documents_tenant_created", "documents", ["tenant_id", "created_at", "id"])
    op.create_index("ix_documents_tenant_sha256", "documents", ["tenant_id", "sha256"])

    op.create_table(
        "document_acl",
        _tenant_fk(),
        sa.Column(
            "document_id",
            UUID,
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("group_name", sa.String(100), primary_key=True),
        sa.ForeignKeyConstraint(
            ["tenant_id", "group_name"],
            ["groups.tenant_id", "groups.name"],
            onupdate="CASCADE",
            ondelete="CASCADE",
            name="fk_document_acl_group",
        ),
    )

    op.create_table(
        "chunks",
        sa.Column("id", UUID, primary_key=True, server_default=GEN_UUID),
        _tenant_fk(),
        sa.Column(
            "document_id",
            UUID,
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("doc_version", sa.Integer, nullable=False),
        sa.Column("ordinal", sa.Integer, nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column(
            "heading_path", pg.ARRAY(sa.String), nullable=False, server_default=sa.text("'{}'")
        ),
        sa.Column("page_start", sa.Integer),
        sa.Column("page_end", sa.Integer),
        sa.Column("bboxes", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("control_id", sa.String(32)),
        sa.Column("tsc_refs", pg.ARRAY(sa.String), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("exception_noted", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("token_count", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint(
            "document_id", "doc_version", "ordinal", name="uq_chunks_document_version_ordinal"
        ),
        sa.CheckConstraint("kind IN ('text', 'table', 'control_row')", name="ck_chunks_kind_valid"),
    )
    op.create_index("ix_chunks_tenant_document", "chunks", ["tenant_id", "document_id"])

    for table in TABLES:
        enable_tenant_rls(table)
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON documents, document_acl, chunks "
        "TO raas_app, raas_ops"
    )


def downgrade() -> None:
    for table in reversed(TABLES):
        disable_tenant_rls(table)
        op.drop_table(table)
