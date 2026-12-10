"""FastAPI application factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from raas_api import problems
from raas_api.routers import health, workspace
from raas_core import __version__, db
from raas_core.settings import Environment, get_settings


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    db.init_engine()
    try:
        yield
    finally:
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
    return app


app = create_app()
