"""Malware scanners: clamd INSTREAM protocol (fake server), Defender blob-tag verdicts."""

from __future__ import annotations

import asyncio
import struct
from collections.abc import AsyncIterator, Callable

import pytest

from raas_core.settings import Settings
from raas_core.storage import LocalBlobStore
from raas_worker.ingest.scanning import (
    DEFENDER_TAG,
    ClamdScanner,
    DefenderScanner,
    NoopScanner,
    ScannerUnavailableError,
    ScanPendingError,
    create_scanner,
)

EICAR_MARKER = b"EICAR-TEST"


async def _fake_clamd(reply: Callable[[bytes], bytes]) -> tuple[asyncio.Server, int]:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        assert await reader.readexactly(10) == b"zINSTREAM\0"
        data = b""
        while size := struct.unpack(">I", await reader.readexactly(4))[0]:
            data += await reader.readexactly(size)
        writer.write(reply(data))
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


@pytest.fixture
async def clamd() -> AsyncIterator[int]:
    def reply(data: bytes) -> bytes:
        if EICAR_MARKER in data:
            return b"stream: Eicar-Test-Signature FOUND\0"
        return b"stream: OK\0"

    server, port = await _fake_clamd(reply)
    async with server:
        yield port


async def test_clamd_clean_and_infected(clamd: int) -> None:
    scanner = ClamdScanner("127.0.0.1", clamd)
    # Larger than one INSTREAM chunk, to exercise chunking.
    assert (await scanner.scan("k", b"x" * 200_000)).clean
    infected = await scanner.scan("k", b"prefix " + EICAR_MARKER)
    assert not infected.clean
    assert infected.detail == "Eicar-Test-Signature"


async def test_clamd_errors_are_transient() -> None:
    server, port = await _fake_clamd(lambda _: b"INSTREAM size limit exceeded. ERROR\0")
    async with server:
        with pytest.raises(ScannerUnavailableError, match="clamd error"):
            await ClamdScanner("127.0.0.1", port).scan("k", b"data")
    with pytest.raises(ScannerUnavailableError, match="unavailable"):
        await ClamdScanner("127.0.0.1", port, timeout=2).scan("k", b"data")


class _Tags:
    def __init__(self, tags: dict[str, str]) -> None:
        self.tags = tags

    async def get_tags(self, key: str) -> dict[str, str]:
        return self.tags


async def test_defender_verdicts() -> None:
    assert (await DefenderScanner(_Tags({DEFENDER_TAG: "No threats found"})).scan("k", b"")).clean
    bad = await DefenderScanner(_Tags({DEFENDER_TAG: "Malicious"})).scan("k", b"")
    assert not bad.clean
    assert bad.detail == "Malicious"
    with pytest.raises(ScanPendingError):
        await DefenderScanner(_Tags({})).scan("k", b"")


async def test_create_scanner(tmp_path: object) -> None:
    store = LocalBlobStore(str(tmp_path))
    assert isinstance(create_scanner(store, Settings(malware_scanner="none")), NoopScanner)
    assert isinstance(create_scanner(store, Settings(malware_scanner="clamav")), ClamdScanner)
    with pytest.raises(TypeError, match="Azure"):
        create_scanner(store, Settings(malware_scanner="defender"))
    assert (await NoopScanner().scan("k", b"")).clean
