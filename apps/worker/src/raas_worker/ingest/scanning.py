"""
Malware scanning before any parser touches an upload.

* `DefenderScanner` (Azure): Defender for Storage scans each blob on upload and writes the
  verdict to the blob index tag `Malware Scanning scan result`. A missing tag means the scan is
  still running: `ScanPendingError` makes the job retry with back-off.
* `ClamdScanner` (local compose, air-gapped installs): clamd INSTREAM over TCP.
* `NoopScanner`: tests and keyless local runs only; settings refuse it in shared environments.
"""

from __future__ import annotations

import asyncio
import struct
from dataclasses import dataclass
from typing import Protocol

from raas_core.settings import Settings, get_settings
from raas_core.storage import AzureBlobStore, BlobStore

DEFENDER_TAG = "Malware Scanning scan result"
DEFENDER_CLEAN = "No threats found"
CLAMD_CHUNK = 64 * 1024


class ScanPendingError(Exception):
    """The verdict is not available yet; retry later."""


class ScannerUnavailableError(Exception):
    """The scanner could not be reached or answered unexpectedly; retry later."""


@dataclass(frozen=True, slots=True)
class ScanResult:
    clean: bool
    detail: str


class MalwareScanner(Protocol):
    async def scan(self, key: str, data: bytes) -> ScanResult: ...


class NoopScanner:
    async def scan(self, key: str, data: bytes) -> ScanResult:
        return ScanResult(clean=True, detail="not scanned (scanner disabled)")


class TaggedBlobStore(Protocol):
    async def get_tags(self, key: str) -> dict[str, str]: ...


class DefenderScanner:
    def __init__(self, store: TaggedBlobStore) -> None:
        self._store = store

    async def scan(self, key: str, data: bytes) -> ScanResult:
        verdict = (await self._store.get_tags(key)).get(DEFENDER_TAG)
        if verdict is None:
            raise ScanPendingError(key)
        return ScanResult(clean=verdict == DEFENDER_CLEAN, detail=verdict)


class ClamdScanner:
    def __init__(self, host: str, port: int, *, timeout: float = 60.0) -> None:
        self._host, self._port, self._timeout = host, port, timeout

    async def _scan(self, data: bytes) -> str:
        reader, writer = await asyncio.open_connection(self._host, self._port)
        try:
            writer.write(b"zINSTREAM\0")
            for start in range(0, len(data), CLAMD_CHUNK):
                chunk = data[start : start + CLAMD_CHUNK]
                writer.write(struct.pack(">I", len(chunk)) + chunk)
                await writer.drain()
            writer.write(struct.pack(">I", 0))
            await writer.drain()
            reply = await reader.readuntil(b"\0")
        finally:
            writer.close()
            await writer.wait_closed()
        return reply.rstrip(b"\0").decode("utf-8", "replace")

    async def scan(self, key: str, data: bytes) -> ScanResult:
        try:
            reply = await asyncio.wait_for(self._scan(data), self._timeout)
        except (OSError, TimeoutError, asyncio.IncompleteReadError) as exc:
            raise ScannerUnavailableError(f"clamd unavailable: {exc}") from exc
        # "stream: OK" | "stream: <signature> FOUND" | "INSTREAM size limit exceeded. ERROR"
        if reply.endswith(" OK"):
            return ScanResult(clean=True, detail="clean")
        if reply.endswith(" FOUND"):
            return ScanResult(clean=False, detail=reply.removeprefix("stream: ")[: -len(" FOUND")])
        raise ScannerUnavailableError(f"clamd error: {reply}")


def create_scanner(store: BlobStore, settings: Settings | None = None) -> MalwareScanner:
    settings = settings or get_settings()
    if settings.malware_scanner == "defender":
        if not isinstance(store, AzureBlobStore):
            raise TypeError("Defender scanning requires the Azure blob backend")
        return DefenderScanner(store)
    if settings.malware_scanner == "clamav":
        return ClamdScanner(settings.clamav_host, settings.clamav_port)
    return NoopScanner()
