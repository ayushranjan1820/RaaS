"""
Blob storage: the single place that touches original files and derived artifacts.

Keys always start with `tenants/<tenant_id>/`, so a tenant's data can be listed and purged by
prefix. Uploads are streamed in blocks while hashing and enforcing a size cap, so a large or
oversized file is never held in memory. Browsers never talk to storage directly: the storage
account is private-endpoint-only in shared environments (ADR-0013).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import os
import re
import uuid
from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from raas_core.settings import Settings, get_settings

BLOCK_SIZE = 4 * 1024 * 1024
_KEY = re.compile(r"^tenants/[0-9a-f-]{36}/[A-Za-z0-9._/-]+$")


class BlobTooLargeError(Exception):
    def __init__(self, limit: int) -> None:
        super().__init__(f"blob exceeds {limit} bytes")
        self.limit = limit


class BlobNotFoundError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class StoredBlob:
    key: str
    size: int
    sha256: str


def document_key(tenant_id: uuid.UUID, document_id: uuid.UUID, version: int, name: str) -> str:
    return f"tenants/{tenant_id}/documents/{document_id}/v{version}/{name}"


def document_prefix(tenant_id: uuid.UUID, document_id: uuid.UUID) -> str:
    return f"tenants/{tenant_id}/documents/{document_id}/"


def questionnaire_key(tenant_id: uuid.UUID, questionnaire_id: uuid.UUID, name: str) -> str:
    return f"tenants/{tenant_id}/questionnaires/{questionnaire_id}/{name}"


def questionnaire_prefix(tenant_id: uuid.UUID, questionnaire_id: uuid.UUID) -> str:
    return f"tenants/{tenant_id}/questionnaires/{questionnaire_id}/"


def _check_key(key: str) -> str:
    if not _KEY.fullmatch(key) or ".." in key.split("/"):
        raise ValueError(f"invalid blob key: {key!r}")
    return key


async def _blocks(chunks: AsyncIterable[bytes], max_bytes: int) -> AsyncIterator[bytes]:
    """Re-chunk a stream into BLOCK_SIZE pieces, failing as soon as `max_bytes` is exceeded."""
    buffer = bytearray()
    total = 0
    async for chunk in chunks:
        total += len(chunk)
        if total > max_bytes:
            raise BlobTooLargeError(max_bytes)
        buffer.extend(chunk)
        while len(buffer) >= BLOCK_SIZE:
            yield bytes(buffer[:BLOCK_SIZE])
            del buffer[:BLOCK_SIZE]
    if buffer or total == 0:
        yield bytes(buffer)


async def _one(data: bytes) -> AsyncIterator[bytes]:
    yield data


class BlobStore(Protocol):
    async def put_stream(
        self, key: str, chunks: AsyncIterable[bytes], *, content_type: str, max_bytes: int
    ) -> StoredBlob: ...

    async def put(self, key: str, data: bytes, *, content_type: str) -> StoredBlob: ...

    async def get(self, key: str) -> bytes: ...

    async def delete_prefix(self, prefix: str) -> int: ...

    async def close(self) -> None: ...


class LocalBlobStore:
    """Filesystem store for tests and single-machine development."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / _check_key(key)).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError(f"invalid blob key: {key!r}")
        return path

    async def put_stream(
        self, key: str, chunks: AsyncIterable[bytes], *, content_type: str, max_bytes: int
    ) -> StoredBlob:
        path = self._path(key)
        await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.part")
        digest, size = hashlib.sha256(), 0
        try:
            with tmp.open("wb") as fh:
                async for block in _blocks(chunks, max_bytes):
                    digest.update(block)
                    size += len(block)
                    await asyncio.to_thread(fh.write, block)
            await asyncio.to_thread(os.replace, tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        return StoredBlob(key=key, size=size, sha256=digest.hexdigest())

    async def put(self, key: str, data: bytes, *, content_type: str) -> StoredBlob:
        return await self.put_stream(
            key, _one(data), content_type=content_type, max_bytes=len(data)
        )

    async def get(self, key: str) -> bytes:
        try:
            return await asyncio.to_thread(self._path(key).read_bytes)
        except FileNotFoundError as exc:
            raise BlobNotFoundError(key) from exc

    async def delete_prefix(self, prefix: str) -> int:
        base = self._path(prefix.rstrip("/") + "/x").parent

        def _delete() -> int:
            if not base.exists():
                return 0
            files = [p for p in base.rglob("*") if p.is_file()]
            for p in files:
                p.unlink()
            for d in sorted((p for p in base.rglob("*") if p.is_dir()), reverse=True):
                d.rmdir()
            base.rmdir()
            return len(files)

        return await asyncio.to_thread(_delete)

    async def close(self) -> None:
        return None


class AzureBlobStore:
    """Azure Blob Storage. Entra ID (workload identity) in Azure; Azurite via connection string."""

    def __init__(self, settings: Settings) -> None:
        from azure.storage.blob.aio import BlobServiceClient

        self._credential = None
        if settings.blob_connection_string is not None:
            self._service = BlobServiceClient.from_connection_string(
                settings.blob_connection_string.get_secret_value()
            )
        else:
            from azure.identity.aio import DefaultAzureCredential

            self._credential = DefaultAzureCredential()
            self._service = BlobServiceClient(
                settings.blob_account_url, credential=self._credential
            )
        self._container = self._service.get_container_client(settings.blob_container)

    async def ensure_container(self) -> None:
        from azure.core.exceptions import ResourceExistsError

        with contextlib.suppress(ResourceExistsError):
            await self._container.create_container()

    async def put_stream(
        self, key: str, chunks: AsyncIterable[bytes], *, content_type: str, max_bytes: int
    ) -> StoredBlob:
        from azure.storage.blob import BlobBlock, ContentSettings

        blob = self._container.get_blob_client(_check_key(key))
        digest, size = hashlib.sha256(), 0
        block_ids: list[BlobBlock] = []
        # Uncommitted blocks of an aborted upload are discarded by the service (after 7 days).
        async for block in _blocks(chunks, max_bytes):
            digest.update(block)
            size += len(block)
            block_id = base64.b64encode(f"{len(block_ids):08d}".encode()).decode()
            await blob.stage_block(block_id, block, length=len(block))
            block_ids.append(BlobBlock(block_id=block_id))
        await blob.commit_block_list(
            block_ids, content_settings=ContentSettings(content_type=content_type)
        )
        return StoredBlob(key=key, size=size, sha256=digest.hexdigest())

    async def put(self, key: str, data: bytes, *, content_type: str) -> StoredBlob:
        return await self.put_stream(
            key, _one(data), content_type=content_type, max_bytes=len(data)
        )

    async def get(self, key: str) -> bytes:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            stream = await self._container.get_blob_client(_check_key(key)).download_blob()
            return await stream.readall()
        except ResourceNotFoundError as exc:
            raise BlobNotFoundError(key) from exc

    async def get_tags(self, key: str) -> dict[str, str]:
        """Blob index tags (Defender for Storage writes its scan verdict here)."""
        from azure.core.exceptions import ResourceNotFoundError

        try:
            tags = await self._container.get_blob_client(_check_key(key)).get_blob_tags()
        except ResourceNotFoundError as exc:
            raise BlobNotFoundError(key) from exc
        return dict(tags)

    async def delete_prefix(self, prefix: str) -> int:
        _check_key(prefix.rstrip("/") + "/x")
        count = 0
        async for item in self._container.list_blobs(name_starts_with=prefix):
            await self._container.delete_blob(item.name, delete_snapshots="include")
            count += 1
        return count

    async def close(self) -> None:
        await self._service.close()
        if self._credential is not None:
            await self._credential.close()


def create_blob_store(settings: Settings | None = None) -> BlobStore:
    settings = settings or get_settings()
    if settings.blob_backend == "local":
        return LocalBlobStore(settings.blob_local_root)
    return AzureBlobStore(settings)


_store: BlobStore | None = None


def blob_store() -> BlobStore:
    """Process-wide store (one connection pool), created on first use."""
    global _store
    if _store is None:
        _store = create_blob_store()
    return _store


def set_blob_store(store: BlobStore | None) -> None:
    """Replace the process-wide store (tests, or a worker that manages its own lifecycle)."""
    global _store
    _store = store
