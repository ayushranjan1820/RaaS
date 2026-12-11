"""AzureBlobStore against Azurite: block-staged streaming upload, limits, prefix delete."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator

import pytest
from pydantic import SecretStr

from raas_core import storage
from raas_core.settings import Settings
from raas_core.storage import AzureBlobStore, BlobNotFoundError, BlobTooLargeError

pytestmark = pytest.mark.integration


async def _chunks(*parts: bytes) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


@pytest.fixture
async def store(azurite_connection_string: str) -> AsyncIterator[AzureBlobStore]:
    settings = Settings(
        blob_connection_string=SecretStr(azurite_connection_string),
        blob_container=f"test-{uuid.uuid4().hex[:12]}",
    )
    s = AzureBlobStore(settings)
    await s.ensure_container()
    yield s
    await s._container.delete_container()
    await s.close()


async def test_streamed_upload_round_trips_across_blocks(store: AzureBlobStore) -> None:
    tenant, doc = uuid.uuid4(), uuid.uuid4()
    key = storage.document_key(tenant, doc, 1, "original")
    parts = [b"a" * 3_000_000, b"b" * 3_000_000, b"c" * 10]  # two staged blocks
    stored = await store.put_stream(
        key, _chunks(*parts), content_type="application/pdf", max_bytes=10_000_000
    )
    assert stored.size == 6_000_010
    assert stored.sha256 == hashlib.sha256(b"".join(parts)).hexdigest()
    assert await store.get(key) == b"".join(parts)


async def test_oversized_upload_never_commits(store: AzureBlobStore) -> None:
    key = storage.document_key(uuid.uuid4(), uuid.uuid4(), 1, "original")
    with pytest.raises(BlobTooLargeError):
        await store.put_stream(
            key, _chunks(b"x" * 5_000_000, b"x" * 5_000_000), content_type="x", max_bytes=6_000_000
        )
    with pytest.raises(BlobNotFoundError):
        await store.get(key)


async def test_delete_prefix_is_scoped_to_one_document(store: AzureBlobStore) -> None:
    tenant, doc, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for name in ("original", "parsed.json"):
        await store.put(storage.document_key(tenant, doc, 1, name), b"1", content_type="x")
    await store.put(storage.document_key(tenant, other, 1, "original"), b"2", content_type="x")
    assert await store.delete_prefix(storage.document_prefix(tenant, doc)) == 2
    assert await store.get(storage.document_key(tenant, other, 1, "original")) == b"2"
