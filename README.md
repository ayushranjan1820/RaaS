# RaaS: autonomous RFP, security questionnaire & compliance platform

RaaS reads a company's security knowledge: SOC 2 reports, policies, architecture docs and past questionnaires. It then answers new security questionnaires end to end. Every answer:
- cites the exact source paragraph,
- is verified against live systems through a governed MCP gateway,
- carries a confidence score; uncertain answers are routed to the right SME.

The original file is exported with only the answer cells changed.

- **Product:** [problem, value & journeys](docs/product/problem-and-journeys.md)
- **Architecture:** [HLD](docs/architecture/hld.md) · [LLDs](docs/architecture/lld) · [ADRs](docs/adr) · [roadmap](docs/roadmap.md)

## Repository layout

```
apps/
  api/              FastAPI service (routers → services → repositories)
  worker/           Procrastinate worker (ingest | export | agent | maintenance queues)
  web/              Next.js 15 BFF + UI (design system in src/theme, src/components/ui)
  workbook-agent/   Flue (TypeScript) sandboxed questionnaire-structure analysis   [Phase 4]
  mcp/              FastMCP gateway + read-only servers (github, entra, azure)      [Phase 3]
packages/
  core/             raas_core: settings, db (RLS), models, tenancy, auth, LLM client, retrieval
  contracts/        JSON Schemas shared by Python and TypeScript
skills/             Agent Skills playbooks (SKILL.md + references/schemas/scripts)
deploy/             Dockerfiles, docker-compose, Helm chart, Bicep, LiteLLM config
azure-pipelines/    Azure DevOps CI (PR validation) and CD (ACR → AKS)
evals/              Retrieval golden set (synthetic "Acme Cloud" tenant), harness, thresholds
docs/               Product, HLD, LLDs, ADRs, runbooks
```

## Quick start (local)

Prerequisites:
- [uv](https://docs.astral.sh/uv/) ≥ 0.13.14. It installs the pinned Python **3.15.2** by itself (see `.python-version`).
- Node ≥ 22.19 with pnpm 10 (`corepack enable`).
- Docker, unless you use `--no-infra`.

Start everything with one command:

```bash
./run.sh          # macOS / Linux / WSL
run.bat           # Windows
```

The launcher does the following:
1. Creates `.env` from `.env.example` on first run.
2. Installs dependencies.
3. Starts Postgres, Qdrant, Redis and Azurite in Docker.
4. Applies migrations and seeds the "Acme Cloud" demo workspace.
5. Runs the API, the worker and the web app together, with prefixed logs.

When it's up, open http://localhost:3000 for the app and http://localhost:8000/docs for the API docs. **Ctrl+C stops everything.**

| Command | What runs |
|---|---|
| `./run.sh` | Infrastructure in Docker. API (hot reload), worker and web run natively. The web app shows built-in demo data. |
| `./run.sh --live` | Same, but the web app calls the real API through its BFF: documents, the search playground (with draft answers), questionnaire upload and column mapping, runs with the live SSE grid, review and the review queue, XLSX export and the answer library. Connectors, analytics and settings stay on demo data until their phases ship. |
| `./run.sh --full` | Also starts Keycloak, LiteLLM and Mailpit. |
| `./run.sh --no-infra` | No Docker: uses the Postgres, Qdrant and Redis set in `.env`. Run `deploy/sql/bootstrap.sql` on a new Postgres first. |
| `./run.sh --docker` | Everything in containers (`docker compose --profile app up --build`). |
| `./run.sh stop` | Stops the infrastructure containers. They stay up between runs for fast restarts. |

`./run.sh --help` lists every option, including `--no-seed`, `--skip-install`, `--no-reload`, `--stop-infra`, `--api-port` and `--web-port`. `run.bat` takes the same options. `make run ARGS="--live"` works too. The individual `make up` / `migrate` / `dev-api` / `dev-worker` / `dev-web` targets are still there if you want to run one piece on its own.

## Quality gates

```bash
make lint typecheck test       # ruff, import-linter, mypy, pytest, eslint, tsc, vitest
make test-integration          # Postgres-backed tests, including the tenant-isolation suite
make eval                      # retrieval eval: recall@k, MRR, quote-found, access leaks (see evals/README.md)
make eval-answers              # answer-quality eval: abstention, Yes/No accuracy, citations, unsafe auto-fills
pnpm --filter @raas/web e2e    # Playwright smoke + accessibility checks
```

## Deployment

Merging to `main` triggers `azure-pipelines/cd.yml`, which deploys in order:
1. Build the images and push them to **ACR**.
2. `helm upgrade` into the **dev** namespace on AKS.
3. **Staging**, after approval.
4. **Prod**, after approval.

See [deployment LLD](docs/architecture/lld/deployment.md).
