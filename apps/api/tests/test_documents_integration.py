"""Documents API against real Postgres: upload → blob + row + ACL + audit + job, visibility, RLS."""

from __future__ import annotations

import io
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text

from raas_api.auth import mint_dev_token
from raas_api.main import create_app
from raas_api.seed import ACME_TENANT_ID, _seed, subject
from raas_core import db, storage
from raas_core.models import AuditEvent, Document, Membership, Tenant, User
from raas_core.settings import get_settings
from raas_core.storage import LocalBlobStore

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("db_engine")]

PDF = b"%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def _auth(sub: str, tenant: uuid.UUID = ACME_TENANT_ID) -> dict[str, str]:
    token = mint_dev_token(subject=sub, tenant_id=tenant, email=f"{sub}@example.test", name=sub)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def blobs(tmp_path: Path) -> Iterator[LocalBlobStore]:
    store = LocalBlobStore(tmp_path / "blobs")
    storage.set_blob_store(store)
    yield store
    storage.set_blob_store(None)


@pytest.fixture
async def client(blobs: LocalBlobStore) -> AsyncIterator[httpx.AsyncClient]:
    async with db.tenant_session(ACME_TENANT_ID) as session:
        await _seed(session)
        # Each test starts from an empty library.
        await session.execute(text("DELETE FROM documents"))
        await session.commit()
    async with db.unscoped_session() as session:
        await session.execute(text("DELETE FROM procrastinate_jobs"))
        await session.commit()
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def _upload(
    client: httpx.AsyncClient,
    *,
    who: str = "priya",
    name: str = "access-policy.md",
    content: bytes = b"# Access Control\n\nMFA is enforced for all workforce accounts.\n",
    classification: str = "internal",
    groups: tuple[str, ...] = ("security",),
    extra: dict[str, Any] | None = None,
) -> httpx.Response:
    data: dict[str, Any] = {"classification": classification, "acl_groups": list(groups)}
    data.update(extra or {})
    return await client.post(
        "/api/v1/documents",
        headers=_auth(subject(who)),
        data=data,
        files={"file": (name, io.BytesIO(content), "application/octet-stream")},
    )


async def _jobs() -> list[tuple[str, dict[str, Any]]]:
    async with db.unscoped_session() as session:
        rows = await session.execute(
            text("SELECT task_name, args FROM procrastinate_jobs ORDER BY id")
        )
        return [(r.task_name, r.args) for r in rows]


async def test_upload_stores_blob_row_acl_audit_and_job(
    client: httpx.AsyncClient, blobs: LocalBlobStore
) -> None:
    res = await _upload(client, extra={"title": "Access Control Policy", "kind": "policy"})
    assert res.status_code == 201, res.text
    doc = res.json()
    assert doc["title"] == "Access Control Policy"
    assert doc["kind"] == "policy"
    assert doc["mime"] == "text/markdown"
    assert doc["classification"] == "internal"
    assert doc["status"] == "uploaded"
    assert doc["acl_groups"] == ["security"]

    key = storage.document_key(ACME_TENANT_ID, uuid.UUID(doc["id"]), 1, "original")
    assert (await blobs.get(key)).startswith(b"# Access Control")
    assert await _jobs() == [
        ("ingest.process_document", {"tenant_id": str(ACME_TENANT_ID), "document_id": doc["id"]})
    ]
    async with db.tenant_session(ACME_TENANT_ID) as session:
        actions = (
            await session.execute(
                select(AuditEvent.action).where(AuditEvent.target_id == doc["id"])
            )
        ).scalars()
        assert list(actions) == ["document.uploaded"]


async def test_pdf_upload_is_accepted_by_magic_bytes(client: httpx.AsyncClient) -> None:
    res = await _upload(client, name="soc2.pdf", content=PDF, classification="nda")
    assert res.status_code == 201, res.text
    assert res.json()["mime"] == "application/pdf"


@pytest.mark.parametrize(
    ("name", "content", "status"),
    [
        ("malware.exe", b"MZ\x90\x00", 415),
        ("fake.pdf", b"not a pdf", 415),
        ("notes.txt", b"bin\x00ary", 415),
        ("latin1.txt", "caf\xe9 au lait".encode("latin-1") + b" " * 10, 415),
    ],
)
async def test_unsupported_or_mismatched_files_are_rejected(
    client: httpx.AsyncClient, blobs: LocalBlobStore, name: str, content: bytes, status: int
) -> None:
    res = await _upload(client, name=name, content=content)
    assert res.status_code == status, res.text
    assert res.headers["content-type"] == "application/problem+json"
    assert not [p for p in blobs.root.rglob("*") if p.is_file()]


async def test_too_large_upload_is_rejected_and_nothing_is_kept(
    client: httpx.AsyncClient, blobs: LocalBlobStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "max_upload_bytes", 1024 * 1024)
    res = await _upload(client, name="big.txt", content=b"a" * (2 * 1024 * 1024))
    assert res.status_code == 413
    assert not [p for p in blobs.root.rglob("*") if p.is_file()]
    assert await _jobs() == []


async def test_unknown_acl_group_is_rejected(client: httpx.AsyncClient) -> None:
    res = await _upload(client, groups=("security", "nope"))
    assert res.status_code == 422
    assert "nope" in res.json()["detail"]


async def test_only_curators_can_upload(client: httpx.AsyncClient) -> None:
    for who in ("daniel", "lucas", "ana"):  # editor, reviewer, viewer
        assert (await _upload(client, who=who)).status_code == 403


async def test_duplicate_content_conflicts_and_keeps_one_blob(
    client: httpx.AsyncClient, blobs: LocalBlobStore
) -> None:
    first = await _upload(client)
    assert first.status_code == 201
    again = await _upload(client, name="copy.md")
    assert again.status_code == 409
    assert again.json()["document_id"] == first.json()["id"]
    assert len([p for p in blobs.root.rglob("*") if p.is_file()]) == 1


async def test_visibility_follows_acl_groups(client: httpx.AsyncClient) -> None:
    security = (await _upload(client, groups=("security",))).json()
    everyone = (
        await _upload(client, name="public.md", content=b"# Public\n", groups=("all",))
    ).json()
    platform = (
        await _upload(client, name="dr.md", content=b"# DR runbook\n", groups=("platform",))
    ).json()

    def ids(res: httpx.Response) -> set[str]:
        assert res.status_code == 200, res.text
        return {d["id"] for d in res.json()["items"]}

    # Knowledge manager sees everything; reviewer Lucas is in `platform`; viewer Ana only `all`.
    assert ids(await client.get("/api/v1/documents", headers=_auth(subject("priya")))) == {
        security["id"],
        everyone["id"],
        platform["id"],
    }
    assert ids(await client.get("/api/v1/documents", headers=_auth(subject("lucas")))) == {
        everyone["id"],
        platform["id"],
    }
    assert ids(await client.get("/api/v1/documents", headers=_auth(subject("ana")))) == {
        everyone["id"]
    }
    hidden = await client.get(f"/api/v1/documents/{security['id']}", headers=_auth(subject("ana")))
    assert hidden.status_code == 404


async def test_cursor_pagination_walks_every_document_once(client: httpx.AsyncClient) -> None:
    created = {
        (await _upload(client, name=f"p{i}.md", content=f"# Policy {i}\n".encode())).json()["id"]
        for i in range(5)
    }
    seen: list[str] = []
    cursor: str | None = None
    while True:
        params = {"limit": "2", **({"cursor": cursor} if cursor else {})}
        page = (
            await client.get("/api/v1/documents", params=params, headers=_auth(subject("priya")))
        ).json()
        seen += [d["id"] for d in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert sorted(seen) == sorted(created)
    bad = await client.get(
        "/api/v1/documents", params={"cursor": "!!"}, headers=_auth(subject("priya"))
    )
    assert bad.status_code == 400


async def test_reclassifying_an_indexed_document_resyncs_the_index(
    client: httpx.AsyncClient,
) -> None:
    doc = (await _upload(client)).json()
    async with db.tenant_session(ACME_TENANT_ID) as session:
        row = await session.get(Document, uuid.UUID(doc["id"]))
        assert row is not None
        row.status, row.chunk_count = "indexed", 3
        await session.commit()

    res = await client.patch(
        f"/api/v1/documents/{doc['id']}",
        json={"classification": "nda", "acl_groups": ["security", "sales-engineering"]},
        headers=_auth(subject("priya")),
    )
    assert res.status_code == 200, res.text
    assert res.json()["classification"] == "nda"
    assert res.json()["acl_groups"] == ["sales-engineering", "security"]
    assert [name for name, _ in await _jobs()] == [
        "ingest.process_document",
        "ingest.sync_document_payload",
    ]
    # Title-only edits do not touch the index.
    await client.patch(
        f"/api/v1/documents/{doc['id']}", json={"title": "Renamed"}, headers=_auth(subject("priya"))
    )
    assert len(await _jobs()) == 2
    forbidden = await client.patch(
        f"/api/v1/documents/{doc['id']}", json={"title": "x"}, headers=_auth(subject("daniel"))
    )
    assert forbidden.status_code == 403


async def test_delete_marks_deleting_hides_and_enqueues_purge(client: httpx.AsyncClient) -> None:
    doc = (await _upload(client)).json()
    res = await client.delete(f"/api/v1/documents/{doc['id']}", headers=_auth(subject("mei")))
    assert res.status_code == 202
    listing = (await client.get("/api/v1/documents", headers=_auth(subject("mei")))).json()
    assert listing["items"] == []
    assert [name for name, _ in await _jobs()][-1] == "ingest.delete_document"
    # Idempotent: a second delete does not enqueue a second purge.
    await client.delete(f"/api/v1/documents/{doc['id']}", headers=_auth(subject("mei")))
    assert [name for name, _ in await _jobs()].count("ingest.delete_document") == 1


async def test_documents_never_cross_tenants(client: httpx.AsyncClient) -> None:
    doc = (await _upload(client, groups=("all",))).json()
    other = uuid.uuid4()
    async with db.tenant_session(other) as session:
        session.add(Tenant(id=other, slug=f"o-{other.hex[:8]}", name="Other"))
        user = User(keycloak_sub=f"dev|o-{other.hex[:8]}", email="o@x.test", display_name="O")
        session.add(user)
        await session.flush()
        session.add(Membership(tenant_id=other, user_id=user.id, role="admin"))
        await session.commit()
        sub = user.keycloak_sub
    headers = _auth(sub, other)
    assert (await client.get("/api/v1/documents", headers=headers)).json()["items"] == []
    assert (await client.get(f"/api/v1/documents/{doc['id']}", headers=headers)).status_code == 404
    res = await client.delete(f"/api/v1/documents/{doc['id']}", headers=headers)
    assert res.status_code == 404


async def test_groups_endpoint_lists_acl_groups(client: httpx.AsyncClient) -> None:
    res = await client.get("/api/v1/groups", headers=_auth(subject("ana")))
    assert res.status_code == 200
    groups = {g["name"]: g["member_count"] for g in res.json()}
    assert groups["all"] == 5
    assert groups["security"] == 2
