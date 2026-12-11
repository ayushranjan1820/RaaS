# syntax=docker/dockerfile:1.7
# raas-backend: FastAPI api, Procrastinate agent-worker, the MCP gateway and the Alembic migrate
# Job (one image, several entrypoints).
#   docker build -f deploy/docker/backend.Dockerfile -t raas-backend:local .

# Keep in step with .python-version; uv >= 0.13.14 is required for 3.15.2 (pyproject [tool.uv]).
ARG PYTHON_IMAGE=python:3.15.2-slim-bookworm
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.14

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src

# Dependencies first (cached layer): lockfile + member manifests only.
COPY pyproject.toml uv.lock .python-version ./
COPY packages/core/pyproject.toml packages/core/pyproject.toml
COPY apps/api/pyproject.toml apps/api/pyproject.toml
COPY apps/worker/pyproject.toml apps/worker/pyproject.toml
COPY apps/mcp/pyproject.toml apps/mcp/pyproject.toml
# The eval harness is a workspace member but never ships: only its manifest, so the lock resolves.
COPY evals/pyproject.toml evals/pyproject.toml
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-workspace --all-packages --no-install-package raas-evals

# Then the workspace sources, installed non-editable into the venv.
COPY packages/core packages/core
COPY apps/api apps/api
COPY apps/worker apps/worker
COPY apps/mcp apps/mcp
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --all-packages --no-install-package raas-evals

FROM ${PYTHON_IMAGE} AS runtime
RUN groupadd --system --gid 10001 raas \
    && useradd --system --uid 10001 --gid raas --no-create-home --shell /usr/sbin/nologin raas
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    RAAS_ENVIRONMENT=dev
COPY --from=build /opt/venv /opt/venv
# Alembic config + migrations for the migrate Job (`alembic -c /app/alembic.ini upgrade heads`).
COPY --chown=raas:raas apps/api/alembic.ini /app/alembic.ini
COPY --chown=raas:raas apps/api/migrations /app/migrations
# Agent skills (SKILL.md packs) read by the answer graph; RAAS_SKILLS_DIR points here.
COPY --chown=raas:raas skills /app/skills
ENV RAAS_SKILLS_DIR=/app/skills
WORKDIR /app
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2).status == 200 else 1)"]
# Default: the API. The worker overrides the command:
#   procrastinate --app=raas_worker.app.app worker --queues=agent,maintenance
CMD ["uvicorn", "raas_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*", "--no-server-header"]
