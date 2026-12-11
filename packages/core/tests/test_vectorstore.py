"""VectorStore against in-process Qdrant: collections, tenant scoping, filters, hybrid fusion.

Set RAAS_TEST_QDRANT_URL (e.g. http://localhost:6333) to run the same tests against a real
server, which also exercises payload indexes and HNSW settings that local mode ignores.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator

import pytest
from qdrant_client import models as qm

from raas_core.embeddings import HashEmbedder
from raas_core.retrieval.vectorstore import (
    ChunkPoint,
    VectorConfigError,
    VectorStore,
    create_vector_store,
)
from raas_core.settings import Settings
from raas_core.sparse import encode_document, encode_query

DIM = 64
T1, T2 = uuid.uuid4(), uuid.uuid4()
DOC_A, DOC_B, DOC_C = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


TEST_PREFIX = "test_"


async def _drop(vs: VectorStore) -> None:
    for alias in (await vs.client.get_aliases()).aliases:
        if alias.alias_name == vs.alias:
            await vs.client.update_collection_aliases(
                change_aliases_operations=[
                    qm.DeleteAliasOperation(delete_alias=qm.DeleteAlias(alias_name=vs.alias))
                ]
            )
    if await vs.client.collection_exists(vs.collection):
        await vs.client.delete_collection(vs.collection)


def _settings(dim: int = DIM) -> Settings:
    # Against a real server, only `test_`-prefixed collections are ever touched.
    url = os.environ.get("RAAS_TEST_QDRANT_URL") or ":memory:"
    return Settings(qdrant_url=url, embedding_dim=dim, qdrant_collection_prefix=TEST_PREFIX)


@pytest.fixture
async def store() -> AsyncIterator[VectorStore]:
    vs = create_vector_store(_settings())
    await _drop(vs)
    await vs.ensure_collections()
    yield vs
    await _drop(vs)
    await vs.close()


async def _point(doc: uuid.UUID, text: str, **payload: object) -> ChunkPoint:
    dense = (await HashEmbedder(DIM).embed([text]))[0]
    return ChunkPoint(
        id=uuid.uuid4(),
        dense=dense,
        sparse=encode_document(text),
        payload={"document_id": str(doc), "status": "active", "acl_groups": ["all"], **payload},
    )


async def _search(
    vs: VectorStore, tenant: uuid.UUID, query: str, *conds: qm.Condition
) -> list[str]:
    dense = (await HashEmbedder(DIM).embed([query]))[0]
    hits = await vs.hybrid_query(
        tenant,
        dense=dense,
        sparse=encode_query(query),
        conditions=list(conds),
        prefetch_limit=10,
        limit=5,
    )
    return [h.payload["document_id"] for h in hits]


async def test_ensure_collections_is_idempotent(store: VectorStore) -> None:
    await store.ensure_collections()
    aliases = {a.alias_name: a.collection_name for a in (await store.client.get_aliases()).aliases}
    assert (store.alias, store.collection) == (f"{TEST_PREFIX}chunks", f"{TEST_PREFIX}chunks_v1")
    assert aliases[store.alias] == store.collection


async def test_existing_collection_with_other_dimensions_is_refused(store: VectorStore) -> None:
    other = VectorStore(store.client, DIM * 2, prefix=TEST_PREFIX)
    with pytest.raises(VectorConfigError, match="re-index"):
        await other.ready()


async def test_queries_never_cross_tenants(store: VectorStore) -> None:
    await store.upsert(T1, [await _point(DOC_A, "MFA is enforced for all workforce accounts")])
    # A forged tenant_id in the payload is overwritten by the argument.
    await store.upsert(
        T2, [await _point(DOC_B, "MFA is enforced for all workforce accounts", tenant_id=str(T1))]
    )
    assert await _search(store, T1, "MFA enforced") == [str(DOC_A)]
    assert await _search(store, T2, "MFA enforced") == [str(DOC_B)]
    assert await store.count(T1) == 1


async def test_hybrid_query_ranks_relevant_chunks_and_applies_filters(store: VectorStore) -> None:
    await store.upsert(
        T1,
        [
            await _point(DOC_A, "Data at rest is encrypted with AES-256 using managed keys"),
            await _point(DOC_B, "Employees complete security awareness training annually"),
            await _point(
                DOC_C, "Encryption keys rotate yearly", acl_groups=["security"], classification=2
            ),
        ],
    )
    assert (await _search(store, T1, "AES-256 encryption at rest"))[0] == str(DOC_A)
    acl = qm.FieldCondition(key="acl_groups", match=qm.MatchAny(any=["security"]))
    assert await _search(store, T1, "encryption keys", acl) == [str(DOC_C)]
    public = qm.FieldCondition(key="classification", range=qm.Range(lte=1))
    assert str(DOC_C) not in await _search(store, T1, "encryption keys", public)


async def test_delete_and_payload_updates_are_document_scoped(store: VectorStore) -> None:
    await store.upsert(T1, [await _point(DOC_A, "alpha one"), await _point(DOC_A, "alpha two")])
    await store.upsert(T1, [await _point(DOC_B, "beta")])
    await store.upsert(T2, [await _point(DOC_A, "alpha other tenant")])

    await store.set_document_payload(T1, DOC_A, {"acl_groups": ["legal"], "classification": 3})
    legal = qm.FieldCondition(key="acl_groups", match=qm.MatchAny(any=["legal"]))
    assert await store.count(T1, legal) == 2
    assert await store.count(T2, legal) == 0
    with pytest.raises(ValueError, match="tenant_id"):
        await store.set_document_payload(T1, DOC_A, {"tenant_id": str(T2)})

    await store.delete_document(T1, DOC_A)
    assert await store.count(T1) == 1
    assert await store.count(T2) == 1


async def test_upsert_rejects_wrong_dimensions(store: VectorStore) -> None:
    point = await _point(DOC_A, "x")
    bad = ChunkPoint(id=point.id, dense=[1.0, 0.0], sparse=point.sparse, payload={})
    with pytest.raises(ValueError, match="dimensions"):
        await store.upsert(T1, [bad])
