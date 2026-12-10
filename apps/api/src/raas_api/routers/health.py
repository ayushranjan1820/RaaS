"""Liveness and readiness probes (unauthenticated, cluster-internal)."""

from __future__ import annotations

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from raas_core import db

router = APIRouter(tags=["health"])
log = logging.getLogger(__name__)


@router.get("/healthz", include_in_schema=False)
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. Never touches dependencies."""
    return {"status": "ok"}


@router.get("/readyz", include_in_schema=False)
async def readyz() -> JSONResponse:
    """Readiness: required dependencies answer. Redis is optional by design and not checked."""
    try:
        ok = await db.ping()
    except Exception:
        log.exception("readiness: database ping failed")
        ok = False
    status = 200 if ok else 503
    return JSONResponse(
        {"status": "ok" if ok else "unavailable", "checks": {"postgres": ok}}, status_code=status
    )
