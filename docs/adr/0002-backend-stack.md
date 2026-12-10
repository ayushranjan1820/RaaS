# ADR-0002: Backend stack: FastAPI + SQLAlchemy 2 (async) on psycopg 3

- **Status:** Accepted
- **Date:** 2026-12-10

## Context
The product is AI- and document-heavy: Docling, openpyxl, LangGraph, the LLM SDKs and FastMCP are all Python-first.

## Decision
- Python **3.15.2**, pinned in `.python-version` and in the `python:3.15.2-slim-bookworm` base image. Installed by **uv ≥ 0.13.14** (enforced through `[tool.uv] required-version`), which downloads the interpreter itself. `requires-python = ">=3.15,<3.16"` keeps the lockfile limited to cp315 wheels. Every compiled dependency ships a cp315 or abi3 wheel, and `uv sync --no-build` proves nothing compiles from source.
- FastAPI and Pydantic v2.
- SQLAlchemy 2 async and Alembic.
- **psycopg 3 as the single Postgres driver**, shared by SQLAlchemy, LangGraph PostgresSaver and Procrastinate.
- Layering: routers → services → repositories.
- Errors as RFC 7807 problem+json; cursor pagination; `Idempotency-Key` on mutating POSTs.
- Tooling: ruff, mypy, pytest, import-linter (bans raw database or Qdrant access outside `raas_core`).

## Consequences
- One driver means one set of PgBouncer and prepared-statement settings, and fewer pool surprises.
- Async everywhere requires discipline. CPU-heavy parsing runs in the file-worker, not in the API.

## Alternatives considered
- asyncpg: faster in isolation, but a second driver.
- Django: too heavy for an API-first service.
- Node/TypeScript backend: a weaker parsing and ML ecosystem.
