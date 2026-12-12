"""
SQLAlchemy models: tenancy + governance (Phase 0), knowledge (Phase 1) and questionnaires
(Phase 2). Later phases add library and integration tables. Every tenant-scoped table carries
`tenant_id` and an RLS policy (see migrations); `users` is global because one person can
belong to several tenants.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, INET, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

ROLES = ("admin", "knowledge_manager", "editor", "reviewer", "viewer")


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _tenant_fk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )


DEFAULT_TENANT_SETTINGS: dict[str, Any] = {
    "confidence_threshold": 0.9,
    "require_signoff": True,
    "auto_approve": False,
    "model_policy": "standard",
    "data_region": "eu-west",
    "disclosable_groups": ["all"],
}


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = _uuid_pk()
    slug: Mapped[str] = mapped_column(String(63), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    plan: Mapped[str] = mapped_column(String(32), nullable=False, server_default="pilot")
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    litellm_team_id: Mapped[str | None] = mapped_column(String(128))
    # Version of the tenant's derived LiteLLM key (raas_core.llm.teams); 0 = none yet.
    litellm_key_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = _created_at()


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = _uuid_pk()
    keycloak_sub: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = _created_at()


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_memberships_tenant_user"),
        Index("ix_memberships_user_id", "user_id"),
        CheckConstraint(f"role IN {ROLES}", name="role_valid"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = _created_at()


class Group(Base):
    __tablename__ = "groups"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_groups_tenant_name"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = _created_at()


class GroupMember(Base):
    __tablename__ = "group_members"

    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    group_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )


class TopicOwner(Base):
    __tablename__ = "topic_owners"
    __table_args__ = (UniqueConstraint("tenant_id", "topic", name="uq_topic_owners_tenant_topic"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    topic: Mapped[str] = mapped_column(String(100), nullable=False)
    group_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("groups.id", ondelete="CASCADE"), nullable=False
    )


class FeatureFlag(Base):
    __tablename__ = "feature_flags"
    __table_args__ = (UniqueConstraint("tenant_id", "key", name="uq_feature_flags_tenant_key"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )


class AuditEvent(Base):
    """Append-only: UPDATE and DELETE are revoked from every application role."""

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_tenant_created", "tenant_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    target_type: Mapped[str | None] = mapped_column(String(50))
    target_id: Mapped[str | None] = mapped_column(String(100))
    ip: Mapped[str | None] = mapped_column(INET)
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = _created_at()


class UsageLedger(Base):
    """Budget reservations and actual spend; hard caps are enforced against this ledger."""

    __tablename__ = "usage_ledger"
    __table_args__ = (
        CheckConstraint("kind IN ('reservation', 'actual', 'release')", name="kind_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    model_alias: Mapped[str | None] = mapped_column(String(32))
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, server_default="0")
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = _created_at()


DOCUMENT_KINDS = ("soc2_report", "policy", "certificate", "architecture", "procedure", "other")
# uploaded -> scanning -> parsing -> indexing -> indexed; failed/quarantined are terminal until a
# re-upload; superseded when a newer version is indexed; deleting while the purge job runs.
DOCUMENT_STATUSES = (
    "uploaded",
    "scanning",
    "parsing",
    "indexing",
    "indexed",
    "failed",
    "quarantined",
    "superseded",
    "deleting",
)
CHUNK_KINDS = ("text", "table", "control_row")


def _in(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


class Document(Base):
    """One uploaded source document version. The original bytes live in blob storage."""

    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(f"kind IN {_in(DOCUMENT_KINDS)}", name="kind_valid"),
        CheckConstraint(f"status IN {_in(DOCUMENT_STATUSES)}", name="status_valid"),
        CheckConstraint("classification BETWEEN 0 AND 3", name="classification_valid"),
        Index("ix_documents_tenant_created", "tenant_id", "created_at", "id"),
        Index("ix_documents_tenant_sha256", "tenant_id", "sha256"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, server_default="other")
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime: Mapped[str] = mapped_column(String(127), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    blob_key: Mapped[str] = mapped_column(String(512), nullable=False)
    classification: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="uploaded")
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL")
    )
    valid_until: Mapped[date | None] = mapped_column(Date)
    page_count: Mapped[int | None] = mapped_column(Integer)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(String(500))
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class DocumentAcl(Base):
    """Groups allowed to see a document; `all` means every member of the tenant."""

    __tablename__ = "document_acl"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "group_name"],
            ["groups.tenant_id", "groups.name"],
            onupdate="CASCADE",
            ondelete="CASCADE",
            name="fk_document_acl_group",
        ),
    )

    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    group_name: Mapped[str] = mapped_column(String(100), primary_key=True)


class Chunk(Base):
    """A retrievable passage. Its id is also the Qdrant point id."""

    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint(
            "document_id", "doc_version", "ordinal", name="uq_chunks_document_version_ordinal"
        ),
        CheckConstraint(f"kind IN {_in(CHUNK_KINDS)}", name="kind_valid"),
        Index("ix_chunks_tenant_document", "tenant_id", "document_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    doc_version: Mapped[int] = mapped_column(Integer, nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    heading_path: Mapped[list[str]] = mapped_column(
        ARRAY(String), nullable=False, server_default=text("'{}'")
    )
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    bboxes: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    control_id: Mapped[str | None] = mapped_column(String(32))
    tsc_refs: Mapped[list[str]] = mapped_column(
        ARRAY(String), nullable=False, server_default=text("'{}'")
    )
    exception_noted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = _created_at()
    # Declared last: the attribute name would shadow sqlalchemy.text() for later columns.
    text: Mapped[str] = mapped_column(Text, nullable=False)


QUESTIONNAIRE_FORMATS = ("xlsx", "csv")
# uploaded -> analyzing -> mapping_review -> ready -> running -> in_review -> completed -> exported
QUESTIONNAIRE_STATUSES = (
    "uploaded",
    "analyzing",
    "mapping_review",
    "ready",
    "running",
    "in_review",
    "completed",
    "exported",
    "failed",
)
QUESTION_STATUSES = (
    "pending",
    "queued",
    "drafting",
    "ready",
    "needs_review",
    "approved",
    "rejected",
    "skipped",
    "failed",
)
ANSWER_SOURCES = ("draft", "library", "human")
RUN_STATUSES = ("running", "completed", "cancelled", "failed")
REVIEW_STATUSES = ("open", "resolved", "superseded")


class Questionnaire(Base):
    """A customer questionnaire file and how its questions map onto it."""

    __tablename__ = "questionnaires"
    __table_args__ = (
        CheckConstraint(f"format IN {_in(QUESTIONNAIRE_FORMATS)}", name="format_valid"),
        CheckConstraint(f"status IN {_in(QUESTIONNAIRE_STATUSES)}", name="status_valid"),
        CheckConstraint("disclosure_level BETWEEN 0 AND 2", name="disclosure_valid"),
        Index("ix_questionnaires_tenant_created", "tenant_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    customer: Mapped[str] = mapped_column(String(200), nullable=False)
    deal_ref: Mapped[str | None] = mapped_column(String(100))
    due_date: Mapped[date | None] = mapped_column(Date)
    # A run may only draw on documents at or below this level (public/nda/internal).
    disclosure_level: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    format: Mapped[str] = mapped_column(String(8), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime: Mapped[str] = mapped_column(String(127), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    blob_key: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="uploaded")
    template: Mapped[str | None] = mapped_column(String(32))
    # Detected (worker) and confirmed (user) mapping; see raas_core.questionnaires.structure.
    structure: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    structure_confirmed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    question_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(String(500))
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Question(Base):
    __tablename__ = "questions"
    __table_args__ = (
        UniqueConstraint("questionnaire_id", "ordinal", name="uq_questions_questionnaire_ordinal"),
        CheckConstraint(f"status IN {_in(QUESTION_STATUSES)}", name="status_valid"),
        Index("ix_questions_tenant_questionnaire", "tenant_id", "questionnaire_id", "ordinal"),
        Index("ix_questions_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    questionnaire_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("questionnaires.id", ondelete="CASCADE"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    ref: Mapped[str] = mapped_column(String(100), nullable=False)
    section: Mapped[str | None] = mapped_column(String(300))
    # {sheet, row, question_cell, answer_cell, narrative_cell}: where the export writes.
    locator: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    answer_format: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    topic: Mapped[str | None] = mapped_column(String(100))
    # Questions in one cluster share an answer (dedupe); the first ordinal is the leader.
    cluster_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending")
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    confidence: Mapped[float | None] = mapped_column(Numeric(5, 4))
    answer_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    # Declared last: the attribute name would shadow sqlalchemy.text() for later columns.
    text: Mapped[str] = mapped_column(Text, nullable=False)


class Answer(Base):
    """One immutable version of a question's answer (drafted, reused or edited by a human)."""

    __tablename__ = "answers"
    __table_args__ = (
        UniqueConstraint("question_id", "version", name="uq_answers_question_version"),
        CheckConstraint(f"source IN {_in(ANSWER_SOURCES)}", name="source_valid"),
        Index("ix_answers_tenant_question", "tenant_id", "question_id", "version"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    question_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("questions.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    short_value: Mapped[str | None] = mapped_column(String(200))
    answer_text: Mapped[str] = mapped_column(Text, nullable=False)
    # [{chunk_id, document_id, document_title, doc_version, locator, quote, valid, reason, span}]
    citations: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    evidence: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    assumptions: Mapped[list[str]] = mapped_column(
        ARRAY(String), nullable=False, server_default=text("'{}'")
    )
    flags: Mapped[list[str]] = mapped_column(
        ARRAY(String), nullable=False, server_default=text("'{}'")
    )
    insufficient_evidence: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    confidence: Mapped[float | None] = mapped_column(Numeric(5, 4))
    breakdown: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    # Provenance: models, retrieval set, judge verdict, costs (no prompt text).
    provenance: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _created_at()


class Run(Base):
    """One autonomous drafting pass over a questionnaire."""

    __tablename__ = "runs"
    __table_args__ = (
        CheckConstraint(f"status IN {_in(RUN_STATUSES)}", name="status_valid"),
        Index("ix_runs_tenant_questionnaire", "tenant_id", "questionnaire_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    questionnaire_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("questionnaires.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="running")
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    completed: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    failed: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    budget_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    estimate_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    policy: Mapped[str] = mapped_column(String(32), nullable=False)
    graph_version: Mapped[str] = mapped_column(String(32), nullable=False)
    # Gateway connectors enabled when the run started: the most its run tokens may name.
    connectors: Mapped[list[str]] = mapped_column(
        ARRAY(String), nullable=False, server_default=text("'{}'")
    )
    error: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _created_at()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReviewTask(Base):
    """A routed answer awaiting a human; one per (question, answer version)."""

    __tablename__ = "review_tasks"
    __table_args__ = (
        UniqueConstraint("question_id", "answer_version", name="uq_review_tasks_question_version"),
        CheckConstraint(f"status IN {_in(REVIEW_STATUSES)}", name="status_valid"),
        Index("ix_review_tasks_tenant_status", "tenant_id", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    question_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("questions.id", ondelete="CASCADE"), nullable=False
    )
    answer_version: Mapped[int] = mapped_column(Integer, nullable=False)
    group_name: Mapped[str | None] = mapped_column(String(100))
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    reason: Mapped[list[str]] = mapped_column(
        ARRAY(String), nullable=False, server_default=text("'{}'")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="open")
    resolution: Mapped[str | None] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(String(2000))
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    # The Slack review card for this task, once posted: {"team", "channel", "ts"}.
    slack_message: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created_at()
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunEvent(Base):
    """Append-only progress feed of a questionnaire; ids double as SSE `Last-Event-ID`s."""

    __tablename__ = "run_events"
    __table_args__ = (Index("ix_run_events_questionnaire_id", "questionnaire_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    questionnaire_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("questionnaires.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = _created_at()


EXPORT_STATUSES = ("queued", "running", "ready", "failed")


class Export(Base):
    """A filled-in copy of a questionnaire: the original file with only answer cells changed."""

    __tablename__ = "exports"
    __table_args__ = (
        CheckConstraint(f"status IN {_in(EXPORT_STATUSES)}", name="status_valid"),
        Index("ix_exports_tenant_questionnaire", "tenant_id", "questionnaire_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    questionnaire_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("questionnaires.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="queued")
    include_unapproved: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    blob_key: Mapped[str | None] = mapped_column(String(1024))
    sha256: Mapped[str | None] = mapped_column(String(64))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    cells_written: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # [{ref, cell, reason}] for answers that were not written (formula cells, missing sheet).
    skipped: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    error: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _created_at()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


LIBRARY_STATUSES = ("active", "stale", "archived")


class LibraryAnswer(Base):
    """An approved answer kept for reuse, with the ACLs of the sources behind it.

    `classification` is the highest classification among its source documents and
    `acl_groups` the intersection of their groups, so a reused answer never reaches a reader
    who could not read every source. Entries go `stale` when a source document changes.
    """

    __tablename__ = "library_answers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "key", name="uq_library_answers_tenant_key"),
        CheckConstraint(f"status IN {_in(LIBRARY_STATUSES)}", name="status_valid"),
        Index("ix_library_answers_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    # sha256 of the normalised question and answer format: the exact-reuse key.
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer_format: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    short_value: Mapped[str | None] = mapped_column(String(200))
    answer_text: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    # [{chunk_id, document_id, doc_version}] the answer depends on (freshness check).
    sources: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    topic: Mapped[str | None] = mapped_column(String(100))
    classification: Mapped[int] = mapped_column(Integer, nullable=False)
    acl_groups: Mapped[list[str]] = mapped_column(
        ARRAY(String), nullable=False, server_default=text("'{}'")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="active")
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    source_question_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("questions.id", ondelete="SET NULL")
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_at: Mapped[datetime] = _created_at()
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


CONNECTOR_STATUSES = ("pending", "active", "error", "disabled")
TOOL_CALL_STATUSES = ("ok", "error", "denied", "rate_limited")


class Connector(Base):
    """A tenant's connection to a live system. The credential is sealed (raas_core.vault)."""

    __tablename__ = "connectors"
    __table_args__ = (
        UniqueConstraint("tenant_id", "type", name="uq_connectors_tenant_type"),
        CheckConstraint("type IN ('github', 'entra', 'azure', 'slack')", name="type_valid"),
        CheckConstraint(f"status IN {_in(CONNECTOR_STATUSES)}", name="status_valid"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    auth: Mapped[str] = mapped_column(String(32), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    # {v, kek, dek, nonce, ct}; bound to (tenant, type, id, credential_version).
    credential: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    credential_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ToolCall(Base):
    """Audit of one MCP tool call (append-only; arguments redacted, results digested)."""

    __tablename__ = "tool_calls"
    __table_args__ = (
        CheckConstraint(f"status IN {_in(TOOL_CALL_STATUSES)}", name="status_valid"),
        Index("ix_tool_calls_tenant_created", "tenant_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    tenant_id: Mapped[uuid.UUID] = _tenant_fk()
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    question_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    connector_type: Mapped[str] = mapped_column(String(16), nullable=False)
    tool: Mapped[str] = mapped_column(String(100), nullable=False)
    args: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    cached: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    result_digest: Mapped[str | None] = mapped_column(String(64))
    evidence_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = _created_at()


# Tables protected by RLS and the column holding the tenant id.
RLS_TABLES: dict[str, str] = {
    "tenants": "id",
    "memberships": "tenant_id",
    "groups": "tenant_id",
    "group_members": "tenant_id",
    "topic_owners": "tenant_id",
    "feature_flags": "tenant_id",
    "audit_events": "tenant_id",
    "usage_ledger": "tenant_id",
    "documents": "tenant_id",
    "document_acl": "tenant_id",
    "chunks": "tenant_id",
    "questionnaires": "tenant_id",
    "questions": "tenant_id",
    "answers": "tenant_id",
    "runs": "tenant_id",
    "review_tasks": "tenant_id",
    "run_events": "tenant_id",
    "exports": "tenant_id",
    "library_answers": "tenant_id",
    "connectors": "tenant_id",
    "tool_calls": "tenant_id",
}
