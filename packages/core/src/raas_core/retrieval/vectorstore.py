"""
Qdrant access. Only `raas_core.retrieval` may import the Qdrant client (ruff banned-api).

One physical collection per index generation (`chunks_v1`) behind a stable alias (`chunks`), so
re-embedding is "build v2, swap alias". HNSW uses `m=0, payload_m=16`: one graph per tenant
instead of a global graph, which also means one tenant's vectors are never neighbours of
another's. Every operation takes a tenant id and adds it to the filter itself; no caller can
issue an unscoped query. Chunk text is not stored in Qdrant: hits are resolved against Postgres.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from qdrant_client import AsyncQdrantClient
from qdrant_client import models as qm

from raas_core.settings import Settings, get_settings
from raas_core.sparse import SparseVector

CHUNKS_ALIAS = "chunks"
CHUNKS_COLLECTION = "chunks_v1"
DENSE = "dense"
SPARSE = "bm25"
UPSERT_BATCH = 128

KEYWORD_FIELDS = ("acl_groups", "status", "document_id", "kind", "control_id")
INTEGER_FIELDS = ("classification", "doc_version")


@dataclass(frozen=True, slots=True)
class ChunkPoint:
    id: uuid.UUID
    dense: list[float]
    sparse: SparseVector
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Hit:
    id: uuid.UUID
    score: float
    payload: dict[str, Any]


def tenant_filter(tenant_id: uuid.UUID, *conditions: qm.Condition) -> qm.Filter:
    return qm.Filter(
        must=[
            qm.FieldCondition(key="tenant_id", match=qm.MatchValue(value=str(tenant_id))),
            *conditions,
        ]
    )


def _match(key: str, value: str) -> qm.FieldCondition:
    return qm.FieldCondition(key=key, match=qm.MatchValue(value=value))


class VectorConfigError(Exception):
    """The existing collection does not match the configured vectors (re-index required)."""


class VectorStore:
    def __init__(self, client: AsyncQdrantClient, dim: int, *, prefix: str = "") -> None:
        self.client = client
        self.dim = dim
        # A prefix lets several environments (or a test run) share one Qdrant instance.
        self.alias = f"{prefix}{CHUNKS_ALIAS}"
        self.collection = f"{prefix}{CHUNKS_COLLECTION}"
        self._ready = False

    async def ready(self) -> VectorStore:
        """Ensure collections once per process, on first use (Qdrant may start after us)."""
        if not self._ready:
            await self.ensure_collections()
            self._ready = True
        return self

    async def ensure_collections(self) -> None:
        """Create `chunks_v1`, its payload indexes and the `chunks` alias (idempotent).

        An existing collection must match the configured dense size and distance; otherwise
        every upsert would fail, so refuse to start and say what to do instead.
        """
        if await self.client.collection_exists(self.collection):
            await self._check_existing()
        else:
            await self.client.create_collection(
                self.collection,
                vectors_config={DENSE: qm.VectorParams(size=self.dim, distance=qm.Distance.COSINE)},
                sparse_vectors_config={SPARSE: qm.SparseVectorParams(modifier=qm.Modifier.IDF)},
                hnsw_config=qm.HnswConfigDiff(m=0, payload_m=16),
                quantization_config=qm.ScalarQuantization(
                    scalar=qm.ScalarQuantizationConfig(type=qm.ScalarType.INT8, always_ram=True)
                ),
            )
            await self.client.create_payload_index(
                self.collection,
                "tenant_id",
                qm.KeywordIndexParams(type=qm.KeywordIndexType.KEYWORD, is_tenant=True),
            )
            for name in KEYWORD_FIELDS:
                await self.client.create_payload_index(
                    self.collection, name, qm.PayloadSchemaType.KEYWORD
                )
            for name in INTEGER_FIELDS:
                await self.client.create_payload_index(
                    self.collection, name, qm.PayloadSchemaType.INTEGER
                )
        aliases = {a.alias_name for a in (await self.client.get_aliases()).aliases}
        if self.alias not in aliases:
            await self.client.update_collection_aliases(
                change_aliases_operations=[
                    qm.CreateAliasOperation(
                        create_alias=qm.CreateAlias(
                            collection_name=self.collection, alias_name=self.alias
                        )
                    )
                ]
            )

    async def _check_existing(self) -> None:
        info = await self.client.get_collection(self.collection)
        vectors = info.config.params.vectors
        dense = vectors.get(DENSE) if isinstance(vectors, dict) else None
        if dense is None:
            raise VectorConfigError(f"Collection {self.collection} has no '{DENSE}' vector")
        if dense.size != self.dim or dense.distance != qm.Distance.COSINE:
            raise VectorConfigError(
                f"Collection {self.collection} stores {dense.size}-dim {dense.distance} vectors "
                f"but RAAS_EMBEDDING_DIM is {self.dim}: build a new collection generation and "
                "swap the alias (re-index), or use RAAS_QDRANT_COLLECTION_PREFIX"
            )

    async def upsert(self, tenant_id: uuid.UUID, points: Sequence[ChunkPoint]) -> None:
        structs = []
        for p in points:
            if len(p.dense) != self.dim:
                raise ValueError(f"dense vector has {len(p.dense)} dimensions, expected {self.dim}")
            structs.append(
                qm.PointStruct(
                    id=str(p.id),
                    vector={
                        DENSE: p.dense,
                        SPARSE: qm.SparseVector(indices=p.sparse.indices, values=p.sparse.values),
                    },
                    # The tenant id always comes from the argument, never from the payload.
                    payload={**p.payload, "tenant_id": str(tenant_id)},
                )
            )
        for start in range(0, len(structs), UPSERT_BATCH):
            await self.client.upsert(self.alias, structs[start : start + UPSERT_BATCH], wait=True)

    async def delete_document(self, tenant_id: uuid.UUID, document_id: uuid.UUID) -> None:
        await self.client.delete(
            self.alias,
            points_selector=qm.FilterSelector(
                filter=tenant_filter(tenant_id, _match("document_id", str(document_id)))
            ),
            wait=True,
        )

    async def set_document_payload(
        self, tenant_id: uuid.UUID, document_id: uuid.UUID, payload: dict[str, Any]
    ) -> None:
        if "tenant_id" in payload:
            raise ValueError("tenant_id cannot be changed")
        await self.client.set_payload(
            self.alias,
            payload=payload,
            points=tenant_filter(tenant_id, _match("document_id", str(document_id))),
            wait=True,
        )

    async def count(self, tenant_id: uuid.UUID, *conditions: qm.Condition) -> int:
        result = await self.client.count(
            self.alias, count_filter=tenant_filter(tenant_id, *conditions), exact=True
        )
        return result.count

    async def hybrid_query(
        self,
        tenant_id: uuid.UUID,
        *,
        dense: list[float],
        sparse: SparseVector,
        conditions: Sequence[qm.Condition],
        prefetch_limit: int,
        limit: int,
    ) -> list[Hit]:
        """Dense + BM25 prefetch under the same tenant-scoped filter, fused with RRF."""
        flt = tenant_filter(tenant_id, *conditions)
        result = await self.client.query_points(
            self.alias,
            prefetch=[
                qm.Prefetch(
                    query=dense,
                    using=DENSE,
                    limit=prefetch_limit,
                    filter=flt,
                    params=qm.SearchParams(
                        quantization=qm.QuantizationSearchParams(rescore=True, oversampling=2.0)
                    ),
                ),
                qm.Prefetch(
                    query=qm.SparseVector(indices=sparse.indices, values=sparse.values),
                    using=SPARSE,
                    limit=prefetch_limit,
                    filter=flt,
                ),
            ],
            query=qm.FusionQuery(fusion=qm.Fusion.RRF),
            query_filter=flt,
            limit=limit,
            with_payload=True,
        )
        return [
            Hit(id=uuid.UUID(str(p.id)), score=p.score, payload=p.payload or {})
            for p in result.points
        ]

    async def close(self) -> None:
        await self.client.close()


def create_vector_store(settings: Settings | None = None) -> VectorStore:
    settings = settings or get_settings()
    if settings.qdrant_url == ":memory:":
        client = AsyncQdrantClient(location=":memory:")
    else:
        key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
        client = AsyncQdrantClient(url=settings.qdrant_url, api_key=key, timeout=30)
    return VectorStore(client, settings.embedding_dim, prefix=settings.qdrant_collection_prefix)


_store: VectorStore | None = None


def vector_store() -> VectorStore:
    global _store
    if _store is None:
        _store = create_vector_store()
    return _store


def set_vector_store(store: VectorStore | None) -> None:
    global _store
    _store = store


async def close_vector_store() -> None:
    global _store
    if _store is not None:
        await _store.close()
    _store = None
