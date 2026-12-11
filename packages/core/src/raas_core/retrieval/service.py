"""
RetrievalService: the single choke point between any caller (playground, agent graph) and the
knowledge index.

Access is described by an `AccessScope` built server-side from the principal: a viewer (user
in the playground) or a questionnaire run (disclosure level + the tenant's disclosable groups).
No caller, and never a model, supplies filter conditions directly.

Pipeline: for each query (the question plus optional rewrites) → dense + BM25 prefetch under
the scope's filter → RRF inside Qdrant → RRF across queries → resolve hits against Postgres and
re-check access there (status, version, classification, ACL, validity) → cross-encoder rerank
of the top `rerank_candidates` → keep `limit`.

Postgres is the source of truth: a point whose payload drifted (an ACL edit not yet synced,
a superseded version) is dropped rather than trusted.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date

import httpx
from qdrant_client import models as qm
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from raas_core.embeddings import Embedder, EmbeddingError
from raas_core.models import Chunk, Document, DocumentAcl
from raas_core.retrieval.rerank import Reranker, RerankError
from raas_core.retrieval.vectorstore import VectorStore
from raas_core.settings import Settings, get_settings
from raas_core.sparse import encode_query
from raas_core.tenancy import Classification

log = logging.getLogger(__name__)

ALL_GROUP = "all"
RRF_K = 60


@dataclass(frozen=True, slots=True)
class AccessScope:
    """What a retrieval may draw on. `groups=None` means every group (curators)."""

    tenant_id: uuid.UUID
    max_classification: int
    groups: frozenset[str] | None
    exclude_expired: bool = False
    document_ids: frozenset[uuid.UUID] | None = None
    kinds: frozenset[str] | None = None

    @classmethod
    def for_viewer(
        cls,
        tenant_id: uuid.UUID,
        *,
        curator: bool,
        member_groups: Sequence[str],
        max_classification: int = Classification.RESTRICTED,
    ) -> AccessScope:
        """A signed-in user: curators see every document, others "all" plus their groups."""
        groups = None if curator else frozenset({ALL_GROUP, *member_groups})
        return cls(tenant_id, max_classification, groups)

    @classmethod
    def for_disclosure(
        cls,
        tenant_id: uuid.UUID,
        *,
        disclosure_level: int,
        disclosable_groups: Sequence[str],
    ) -> AccessScope:
        """A questionnaire run: the run, not the clicking user, is the principal (HLD §3.3)."""
        return cls(
            tenant_id,
            disclosure_level,
            frozenset({ALL_GROUP, *disclosable_groups}),
            exclude_expired=True,
        )

    def narrowed(
        self,
        *,
        max_classification: int | None = None,
        groups: Sequence[str] | None = None,
        document_ids: Sequence[uuid.UUID] | None = None,
        kinds: Sequence[str] | None = None,
        exclude_expired: bool = False,
    ) -> AccessScope:
        """A scope that can only be narrower than this one (never widens access)."""
        level = self.max_classification
        if max_classification is not None:
            level = min(level, max_classification)
        allowed = self.groups
        if groups is not None:
            wanted = frozenset({ALL_GROUP, *groups})
            allowed = wanted if allowed is None else allowed & wanted
        return AccessScope(
            self.tenant_id,
            level,
            allowed,
            self.exclude_expired or exclude_expired,
            frozenset(document_ids) if document_ids is not None else self.document_ids,
            frozenset(kinds) if kinds is not None else self.kinds,
        )

    def conditions(self) -> list[qm.Condition]:
        conds: list[qm.Condition] = [
            qm.FieldCondition(key="status", match=qm.MatchValue(value="active")),
            qm.FieldCondition(key="classification", range=qm.Range(lte=self.max_classification)),
        ]
        if self.groups is not None:
            conds.append(
                qm.FieldCondition(key="acl_groups", match=qm.MatchAny(any=sorted(self.groups)))
            )
        if self.document_ids is not None:
            conds.append(
                qm.FieldCondition(
                    key="document_id", match=qm.MatchAny(any=sorted(map(str, self.document_ids)))
                )
            )
        if self.kinds is not None:
            conds.append(qm.FieldCondition(key="kind", match=qm.MatchAny(any=sorted(self.kinds))))
        return conds


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    document_kind: str
    doc_version: int
    ordinal: int
    kind: str
    text: str
    heading_path: list[str]
    page_start: int | None
    page_end: int | None
    control_id: str | None
    tsc_refs: list[str]
    exception_noted: bool
    classification: int
    valid_until: date | None
    expired: bool
    score: float
    rerank_score: float | None = None

    @property
    def rerank_text(self) -> str:
        if not self.heading_path:
            return self.text
        return " > ".join(self.heading_path) + "\n\n" + self.text


@dataclass(frozen=True, slots=True)
class SearchResult:
    chunks: list[RetrievedChunk]
    reranked: bool
    candidates: int
    dropped: int = 0
    queries: list[str] = field(default_factory=list)


class RetrievalUnavailableError(Exception):
    """The embedding service or the vector index is unreachable; the caller may retry."""


_UNAVAILABLE: tuple[type[BaseException], ...] = (
    EmbeddingError,
    httpx.HTTPError,
    UnexpectedResponse,
    ResponseHandlingException,
    OSError,
)


class RetrievalService:
    def __init__(
        self,
        vectors: VectorStore,
        embedder: Embedder,
        reranker: Reranker,
        settings: Settings | None = None,
    ) -> None:
        settings = settings or get_settings()
        self._vectors = vectors
        self._embedder = embedder
        self._reranker = reranker
        self._prefetch = settings.retrieval_prefetch
        self._candidates = settings.rerank_candidates

    async def search(
        self,
        session: AsyncSession,
        scope: AccessScope,
        query: str,
        *,
        rewrites: Sequence[str] = (),
        limit: int = 8,
        today: date | None = None,
    ) -> SearchResult:
        """`session` must be scoped to `scope.tenant_id` (RLS); it is only read from."""
        queries = list(dict.fromkeys(q.strip() for q in (query, *rewrites) if q.strip()))
        if not queries:
            return SearchResult([], reranked=False, candidates=0)
        fused: dict[uuid.UUID, float] = {}
        conditions = scope.conditions()
        pool = max(self._candidates, limit) * 2
        try:
            vectors = await self._vectors.ready()
            dense = await self._embedder.embed(queries)
            for q, vector in zip(queries, dense, strict=True):
                hits = await vectors.hybrid_query(
                    scope.tenant_id,
                    dense=vector,
                    sparse=encode_query(q),
                    conditions=conditions,
                    prefetch_limit=self._prefetch,
                    limit=pool,
                )
                for rank, hit in enumerate(hits):
                    fused[hit.id] = fused.get(hit.id, 0.0) + 1.0 / (RRF_K + rank + 1)
        except _UNAVAILABLE as exc:
            raise RetrievalUnavailableError(str(exc)) from exc
        ranked = sorted(fused, key=lambda i: fused[i], reverse=True)
        resolved = await self._resolve(session, scope, ranked, fused, today or date.today())
        dropped = len(ranked) - len(resolved)
        if dropped:
            log.info("retrieval dropped %d hit(s) that failed the Postgres re-check", dropped)

        candidates = resolved[: max(self._candidates, limit)]
        reranked = False
        if self._reranker.enabled and candidates:
            try:
                scores = await self._reranker.rerank(query, [c.rerank_text for c in candidates])
            except RerankError as exc:
                log.warning("rerank failed, keeping fused order: %s", exc)
            else:
                rescored = [
                    replace(c, rerank_score=s) for c, s in zip(candidates, scores, strict=True)
                ]
                candidates = sorted(rescored, key=lambda c: c.rerank_score or 0.0, reverse=True)
                reranked = True
        return SearchResult(
            candidates[:limit],
            reranked=reranked,
            candidates=len(resolved),
            dropped=dropped,
            queries=queries,
        )

    async def _resolve(
        self,
        session: AsyncSession,
        scope: AccessScope,
        ids: list[uuid.UUID],
        scores: dict[uuid.UUID, float],
        today: date,
    ) -> list[RetrievedChunk]:
        if not ids:
            return []
        rows = (
            await session.execute(
                select(Chunk, Document)
                .join(Document, Document.id == Chunk.document_id)
                .where(Chunk.id.in_(ids))
            )
        ).all()
        doc_ids = {doc.id for _, doc in rows}
        acl: dict[uuid.UUID, set[str]] = {d: set() for d in doc_ids}
        if scope.groups is not None and doc_ids:
            for doc_id, group in await session.execute(
                select(DocumentAcl.document_id, DocumentAcl.group_name).where(
                    DocumentAcl.document_id.in_(doc_ids)
                )
            ):
                acl[doc_id].add(group)
        by_id: dict[uuid.UUID, RetrievedChunk] = {}
        for chunk, doc in rows:
            expired = doc.valid_until is not None and doc.valid_until < today
            if (
                doc.status != "indexed"
                or chunk.doc_version != doc.version
                or doc.classification > scope.max_classification
                or (scope.groups is not None and not (acl[doc.id] & scope.groups))
                or (scope.exclude_expired and expired)
                or (scope.document_ids is not None and doc.id not in scope.document_ids)
                or (scope.kinds is not None and chunk.kind not in scope.kinds)
            ):
                continue
            by_id[chunk.id] = RetrievedChunk(
                chunk_id=chunk.id,
                document_id=doc.id,
                document_title=doc.title,
                document_kind=doc.kind,
                doc_version=chunk.doc_version,
                ordinal=chunk.ordinal,
                kind=chunk.kind,
                text=chunk.text,
                heading_path=list(chunk.heading_path),
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                control_id=chunk.control_id,
                tsc_refs=list(chunk.tsc_refs),
                exception_noted=chunk.exception_noted,
                classification=doc.classification,
                valid_until=doc.valid_until,
                expired=expired,
                score=scores[chunk.id],
            )
        return [by_id[i] for i in ids if i in by_id]


def retrieval_service() -> RetrievalService:
    """Built from the process-wide vector store, embedder and reranker singletons."""
    from raas_core.embeddings import embedder
    from raas_core.retrieval.rerank import reranker
    from raas_core.retrieval.vectorstore import vector_store

    return RetrievalService(vector_store(), embedder(), reranker())
