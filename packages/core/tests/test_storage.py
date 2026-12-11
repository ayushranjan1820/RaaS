"""LocalBlobStore behaviour; AzureBlobStore shares the streaming/limit logic (`_blocks`)."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from raas_core import storage
from raas_core.storage import BlobNotFoundError, BlobTooLargeError, LocalBlobStore

TENANT = uuid.UUID("00000000-0000-0000-0000-0000000000aa")
DOC = uuid.UUID("00000000-0000-0000-0000-0000000000bb")


def _files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()]


async def _chunks(*parts: bytes) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


async def test_put_stream_hashes_and_round_trips(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path)
    key = storage.document_key(TENANT, DOC, 1, "original")
    data = [b"a" * 3_000_000, b"b" * 3_000_000]  # crosses a 4 MiB block boundary
    stored = await store.put_stream(
        key, _chunks(*data), content_type="text/plain", max_bytes=10_000_000
    )
    assert stored.size == 6_000_000
    assert stored.sha256 == hashlib.sha256(b"".join(data)).hexdigest()
    assert await store.get(key) == b"".join(data)


async def test_size_limit_aborts_without_leaving_a_blob(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path)
    key = storage.document_key(TENANT, DOC, 1, "original")
    with pytest.raises(BlobTooLargeError):
        await store.put_stream(
            key, _chunks(b"x" * 600, b"x" * 600), content_type="x", max_bytes=1000
        )
    with pytest.raises(BlobNotFoundError):
        await store.get(key)
    assert not _files(tmp_path)


@pytest.mark.parametrize(
    "key",
    [
        "documents/x",  # no tenant prefix
        f"tenants/{TENANT}/../other/x",
        f"tenants/{TENANT}/a b",
        "tenants/not-a-uuid/x",
    ],
)
async def test_invalid_keys_are_rejected(tmp_path: Path, key: str) -> None:
    with pytest.raises(ValueError, match="invalid blob key"):
        await LocalBlobStore(tmp_path).put(key, b"x", content_type="x")


async def test_delete_prefix_removes_only_that_document(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path)
    other = uuid.uuid4()
    await store.put(storage.document_key(TENANT, DOC, 1, "original"), b"1", content_type="x")
    await store.put(storage.document_key(TENANT, DOC, 1, "parsed.json"), b"2", content_type="x")
    await store.put(storage.document_key(TENANT, other, 1, "original"), b"3", content_type="x")
    assert await store.delete_prefix(storage.document_prefix(TENANT, DOC)) == 2
    assert await store.get(storage.document_key(TENANT, other, 1, "original")) == b"3"
    assert await store.delete_prefix(storage.document_prefix(TENANT, DOC)) == 0
