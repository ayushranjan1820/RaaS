"""
Worker entrypoint:

    procrastinate --app=raas_worker.app.app worker --queues=ingest,export     # file-worker
    procrastinate --app=raas_worker.app.app worker --queues=agent,maintenance # agent-worker
"""

from __future__ import annotations

from raas_core.jobs import app

__all__ = ["app"]
