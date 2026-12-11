"""
Shared pytest fixtures.

Integration tests need a Postgres superuser URL in RAAS_TEST_DATABASE_URL, e.g.
    RAAS_TEST_DATABASE_URL=postgresql://postgres@localhost:55432/postgres
The `database` fixture provisions a throwaway database with the real bootstrap script
(deploy/sql/bootstrap.sql) and Alembic migrations, then points the app at it as raas_app.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

ROOT = Path(__file__).parent
ADMIN_URL = os.environ.get("RAAS_TEST_DATABASE_URL")
TEST_DB = "raas_test"
PASSWORDS = {"migrator": "migrator-test-pw", "app": "app-test-pw", "ops": "ops-test-pw"}

# Settings are read once per process: configure the environment before any raas_* import.
os.environ.setdefault("RAAS_ENVIRONMENT", "test")
os.environ.setdefault("RAAS_AUTH_DEV_MODE", "true")
os.environ.setdefault("RAAS_DEV_AUTH_SECRET", "test-only-dev-auth-secret-0123456789abcdef")
# Model calls run the deterministic offline drafter unless a test injects its own providers.
os.environ.setdefault("RAAS_LLM_BACKEND", "offline")
# Connector credentials are sealed under a fixed test-only KEK; fixture connectors need no network.
os.environ.setdefault("RAAS_VAULT_BACKEND", "local")
os.environ.setdefault("RAAS_VAULT_LOCAL_KEK", "dGVzdC1vbmx5LWtlay0wMTIzNDU2Nzg5YWJjZGVmMDE=")
os.environ.setdefault("RAAS_CONNECTORS_ALLOW_FIXTURES", "true")


def _role_url(role: str, password: str) -> str:
    from psycopg.conninfo import conninfo_to_dict

    assert ADMIN_URL
    info = conninfo_to_dict(ADMIN_URL)
    host, port = info.get("host", "localhost"), info.get("port", "5432")
    return f"postgresql+psycopg://raas_{role}:{password}@{host}:{port}/{TEST_DB}"


if ADMIN_URL:
    os.environ["RAAS_DATABASE_URL"] = _role_url("app", PASSWORDS["app"])
    os.environ["RAAS_MIGRATOR_DATABASE_URL"] = _role_url("migrator", PASSWORDS["migrator"])


def ops_url() -> str:
    return _role_url("ops", PASSWORDS["ops"])


def _unavailable(reason: str) -> None:
    # CI sets RAAS_REQUIRE_INTEGRATION=1 so a missing database fails the build instead of
    # silently skipping the isolation suite.
    if os.environ.get("RAAS_REQUIRE_INTEGRATION") == "1":
        pytest.fail(reason)
    pytest.skip(reason)


@pytest.fixture(scope="session")
def database() -> None:
    if not ADMIN_URL:
        _unavailable("RAAS_TEST_DATABASE_URL is not set")
    psql = shutil.which("psql")
    if psql is None:
        _unavailable("psql is required to run the bootstrap script")
    assert psql is not None

    import psycopg
    from alembic import command
    from alembic.config import Config

    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
    subprocess.run(  # noqa: S603 - fixed arguments, test-only
        [
            psql,
            ADMIN_URL,
            "-q",
            "-v",
            f"migrator_password={PASSWORDS['migrator']}",
            "-v",
            f"app_password={PASSWORDS['app']}",
            "-v",
            f"ops_password={PASSWORDS['ops']}",
            "-v",
            f"dbname={TEST_DB}",
            "-f",
            str(ROOT / "deploy/sql/bootstrap.sql"),
        ],
        check=True,
        capture_output=True,
    )
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        # Role passwords may pre-exist from an earlier run with other values: normalise them.
        for role, password in PASSWORDS.items():
            conn.execute(f"ALTER ROLE raas_{role} PASSWORD '{password}'")

    command.upgrade(Config(str(ROOT / "apps/api/alembic.ini")), "heads")


@pytest.fixture
async def db_engine(database: None) -> AsyncIterator[None]:
    from raas_core import db

    db.init_engine()
    yield
    await db.dispose_engine()


@pytest.fixture
def azurite_connection_string() -> str:
    """Azurite (or any Azure Storage) connection string for blob-store integration tests."""
    value = os.environ.get("RAAS_TEST_BLOB_CONNECTION_STRING")
    if not value:
        _unavailable("RAAS_TEST_BLOB_CONNECTION_STRING is not set")
    assert value is not None
    return value


@pytest.fixture
def index_chunks():  # type: ignore[no-untyped-def]
    """Insert an indexed document with chunks into Postgres and Qdrant (no worker needed).

    Usage: `doc_id, chunk_ids = await index_chunks(vectors, tenant_id, ["text", ...], ...)`.
    Dense vectors come from the deterministic HashEmbedder at the store's dimension.
    """
    import hashlib
    import uuid
    from datetime import date

    from raas_core import db
    from raas_core.embeddings import HashEmbedder
    from raas_core.models import Chunk, Document, DocumentAcl
    from raas_core.retrieval.vectorstore import ChunkPoint, VectorStore
    from raas_core.sparse import encode_document

    async def _index(
        vectors: VectorStore,
        tenant_id: uuid.UUID,
        texts: list[str],
        *,
        title: str = "Doc",
        kind: str = "policy",
        groups: tuple[str, ...] = ("all",),
        classification: int = 0,
        valid_until: date | None = None,
        heading: str = "Section",
    ) -> tuple[uuid.UUID, list[uuid.UUID]]:
        doc_id = uuid.uuid4()
        chunk_ids = [uuid.uuid4() for _ in texts]
        async with db.tenant_session(tenant_id) as session, session.begin():
            session.add(
                Document(
                    id=doc_id,
                    tenant_id=tenant_id,
                    title=title,
                    kind=kind,
                    filename=f"{title}.md",
                    mime="text/markdown",
                    size_bytes=1,
                    sha256=hashlib.sha256(doc_id.bytes).hexdigest(),
                    blob_key=f"tenants/{tenant_id}/documents/{doc_id}/v1/file",
                    classification=classification,
                    status="indexed",
                    version=1,
                    valid_until=valid_until,
                    chunk_count=len(texts),
                )
            )
            await session.flush()
            session.add_all(
                DocumentAcl(tenant_id=tenant_id, document_id=doc_id, group_name=g) for g in groups
            )
            session.add_all(
                Chunk(
                    id=cid,
                    tenant_id=tenant_id,
                    document_id=doc_id,
                    doc_version=1,
                    ordinal=i,
                    kind="text",
                    heading_path=[title, heading],
                    page_start=i + 1,
                    page_end=i + 1,
                    token_count=len(text) // 4 + 1,
                    text=text,
                )
                for i, (cid, text) in enumerate(zip(chunk_ids, texts, strict=True))
            )
        dense = await HashEmbedder(vectors.dim).embed(texts)
        await vectors.upsert(
            tenant_id,
            [
                ChunkPoint(
                    id=cid,
                    dense=vec,
                    sparse=encode_document(text),
                    payload={
                        "document_id": str(doc_id),
                        "doc_version": 1,
                        "ordinal": i,
                        "kind": "text",
                        "status": "active",
                        "classification": classification,
                        "acl_groups": sorted(groups),
                        "valid_until": valid_until.isoformat() if valid_until else None,
                    },
                )
                for i, (cid, text, vec) in enumerate(zip(chunk_ids, texts, dense, strict=True))
            ],
        )
        return doc_id, chunk_ids

    return _index


# ---- Questionnaire run, review and export integration tests (apps/api/tests) ---------------
DRAFTING_AES = "Customer data is encrypted at rest using AES-256 with keys held in Azure Key Vault."


@pytest.fixture
def drafting_blobs(tmp_path: Path):  # type: ignore[no-untyped-def]
    from raas_core import storage
    from raas_core.storage import LocalBlobStore

    store = LocalBlobStore(tmp_path / "blobs")
    storage.set_blob_store(store)
    yield store
    storage.set_blob_store(None)


@pytest.fixture
async def drafting_env(drafting_blobs):  # type: ignore[no-untyped-def]
    """Seeded tenant, empty library and questionnaires, in-memory Qdrant, offline models."""
    from sqlalchemy import text

    from raas_api.seed import ACME_TENANT_ID, _seed
    from raas_core import db, embeddings
    from raas_core.embeddings import HashEmbedder
    from raas_core.llm import client as llm
    from raas_core.retrieval import rerank, vectorstore
    from raas_core.retrieval.vectorstore import create_vector_store
    from raas_core.settings import Settings, get_settings

    async with db.tenant_session(ACME_TENANT_ID) as session:
        await _seed(session)
        await session.execute(text("DELETE FROM documents"))
        await session.execute(text("DELETE FROM questionnaires"))
        await session.execute(text("DELETE FROM library_answers"))
        await session.execute(text("DELETE FROM connectors"))
        await session.commit()
    async with db.unscoped_session() as session:
        await session.execute(text("DELETE FROM procrastinate_jobs"))
        await session.commit()
    dim = get_settings().embedding_dim
    store = await create_vector_store(Settings(qdrant_url=":memory:", embedding_dim=dim)).ready()
    vectorstore.set_vector_store(store)
    embeddings.set_embedder(HashEmbedder(dim))
    rerank.set_reranker(rerank.NoopReranker())
    llm.set_llm_client(llm.LLMClient(Settings(llm_backend="offline")))
    yield store
    vectorstore.set_vector_store(None)
    embeddings.set_embedder(None)
    rerank.set_reranker(None)
    llm.set_llm_client(None)
    await store.close()


@pytest.fixture
async def drafting_client(drafting_env, index_chunks):  # type: ignore[no-untyped-def]
    import httpx

    from raas_api.main import create_app
    from raas_api.seed import ACME_TENANT_ID

    await index_chunks(drafting_env, ACME_TENANT_ID, [DRAFTING_AES], title="Crypto")
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
