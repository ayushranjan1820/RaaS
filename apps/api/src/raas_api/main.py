"""FastAPI application factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from raas_api import problems
from raas_api.routers import (
    answers,
    connectors,
    documents,
    exports,
    health,
    library,
    llm_team,
    questionnaires,
    review,
    runs,
    search,
    slack,
    workspace,
)
from raas_core import __version__, db, embeddings, storage
from raas_core.llm import client as llm
from raas_core.retrieval import rerank, vectorstore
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
        # Close only what this process actually created (singletons are lazy).
        for close in (
            embeddings.close_embedder,
            rerank.close_reranker,
            vectorstore.close_vector_store,
            llm.close_llm_client,
        ):
            await close()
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
    app.include_router(search.router)
    app.include_router(answers.router)
    app.include_router(questionnaires.router)
    app.include_router(runs.router)
    app.include_router(review.router)
    app.include_router(exports.router)
    app.include_router(library.router)
    app.include_router(connectors.router)
    app.include_router(llm_team.router)
    app.include_router(slack.router)
    return app


app = create_app()
