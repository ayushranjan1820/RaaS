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
docs/               Product, HLD, LLDs, ADRs, runbooks
```

## Quick start (local)

Prerequisites: Node ≥ 22.19 with pnpm 10, Python 3.12 with uv, and Docker.

```bash
cp .env.example .env
make install          # uv sync + pnpm install
make up               # postgres, qdrant, redis, azurite, keycloak, litellm, clamav, mailpit
make migrate          # create roles, schema and RLS policies
make dev-api          # http://localhost:8000/docs
make dev-worker
make dev-web          # http://localhost:3000 (RAAS_API_MODE=mock serves typed fixtures)
```

You don't need the backend to review the UI: `pnpm --filter @raas/web dev` runs the web app against built-in mock data.

## Quality gates

```bash
make lint typecheck test       # ruff, import-linter, mypy, pytest, eslint, tsc, vitest
make test-integration          # Postgres-backed tests, including the tenant-isolation suite
pnpm --filter @raas/web e2e    # Playwright smoke + accessibility checks
```

## Deployment

Merging to `main` triggers `azure-pipelines/cd.yml`, which deploys in order:
1. Build the images and push them to **ACR**.
2. `helm upgrade` into the **dev** namespace on AKS.
3. **Staging**, after approval.
4. **Prod**, after approval.

See [deployment LLD](docs/architecture/lld/deployment.md).
