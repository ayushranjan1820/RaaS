"""FastAPI application factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from raas_api import problems
from raas_api.routers import documents, health, workspace
from raas_core import __version__, db, storage
from raas_core.settings import Environment, get_settings


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    db.init_engine()
    settings = get_settings()
    store = storage.blob_store()
    if isinstance(store, storage.AzureBlobStore) and settings.blob_connection_string is not None:
        await store.ensure_container()  # Azurite in local dev; Bicep owns containers in Azure
    try:
        yield
    finally:
        await storage.blob_store().close()
        storage.set_blob_store(None)
        await db.dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    public_docs = settings.environment in (Environment.LOCAL, Environment.DEV, Environment.TEST)
    app = FastAPI(
        title="RaaS API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if public_docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if public_docs else None,
    )
    problems.install(app)
    app.include_router(health.router)
    app.include_router(workspace.router)
    app.include_router(documents.router)
    return app


app = create_app()
