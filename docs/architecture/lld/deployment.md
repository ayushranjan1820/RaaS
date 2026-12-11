# LLD — Deployment (Docker → ACR → AKS via Azure DevOps)

## Images
| Image | Contents | Deployments |
|---|---|---|
| `raas-backend` | api + agent-worker (Python 3.15.2, uv 0.13.14) | `api`, `agent-worker`, `migrate` Job |
| `raas-file-worker` | Ingest parsers (Docling + baked-in models later, ADR-0014), file export writer | `file-worker` |
| `raas-web` | Next.js standalone output | `web` |
| `raas-workbook-agent` | Flue (Node 22) + Python for skill scripts | `workbook-agent` |
| `raas-mcp` | FastMCP gateway + servers | `mcp-gateway` |

All images:
- Multi-stage builds.
- Run as non-root, with a read-only root filesystem where possible.
- Pinned base images.
- Scanned with Trivy and shipped with an SBOM (syft).

## Helm (`deploy/helm/raas`)
- **One generic component template, driven by `values.components.<name>`.** It renders, per component:
  - Deployment
  - Service
  - HPA, or a KEDA ScaledObject using the `postgresql` trigger on the procrastinate queue depth
  - PodDisruptionBudget
  - NetworkPolicy (default-deny, plus explicit allows)
  - ServiceAccount (Workload Identity)
  - SecretProviderClass (Key Vault CSI)
- **Routing:** Gateway API `HTTPRoute` (Application Gateway for Containers), or the cluster's existing ingress via `ingress.enabled`.
- **Migrations:** a `pre-install,pre-upgrade` hook Job runs `alembic upgrade heads` as `raas_migrator`. `heads` covers both the app branch and the Procrastinate branch.
  - The Job's ServiceAccount, SecretProviderClass and NetworkPolicy are hooks too, at weight −10. They must exist before the release's regular resources do.
  - The Job uses its **own workload identity and vault**. Only it can read the schema-owner credentials.
  - A failed Job is kept for its logs. `helm --atomic` rolls back workloads, never the database, which is why migrations are expand/contract.
- **Values files:** `values-dev.yaml`, `values-staging.yaml`, `values-prod.yaml`.
  - `cd.yml` always deploys by digest. Staging and prod set `global.requireDigests`, so a missing digest fails the render.
  - Registry, tenant, identities, vault names and hostnames come from the environment's variable group. No values file holds an identifier.
- **Secrets:** Key Vault through the Secrets Store CSI driver.
  - Each component gets its own SecretProviderClass and synced Secret, holding only the objects that component lists.
  - Env vars pick up a rotated secret on the next rollout.

  | Key Vault secret | Env var | Used by |
  |---|---|---|
  | `raas-database-url` | `RAAS_DATABASE_URL` (SQLAlchemy URL, `raas_app`) | api, worker |
  | `raas-redis-url` | `RAAS_REDIS_URL` | api, worker |
  | `raas-qdrant-api-key` | `RAAS_QDRANT_API_KEY` | api, worker |
  | `raas-litellm-api-key` | `RAAS_LITELLM_API_KEY` (per-environment virtual key) | api, worker |
  | `raas-keda-postgres-connection` | `RAAS_KEDA_POSTGRES_CONNECTION` (libpq URL; KEDA reads queue depth) | worker |
  | `raas-web-session-secret` | `RAAS_SESSION_SECRET` (≥ 32 chars) | web |
  | `raas-migrator-database-url` (**migrator vault**) | `RAAS_MIGRATOR_DATABASE_URL` | migrate Job |
  | `raas-appinsights-connection-string` (written by Bicep) | n/a (OTel exporter, Phase 1) | n/a |

- **Pod hardening:**
  - Non-root (uid 10001), read-only root filesystem with `emptyDir` writable paths, all capabilities dropped, `RuntimeDefault` seccomp.
  - No ServiceAccount token mounted. Workload Identity projects its own.
  - NetworkPolicies, default-deny:
    - web accepts traffic from the gateway;
    - api accepts traffic from web and the gateway (webhook paths);
    - egress is DNS plus the managed-service ports, narrowed to private-endpoint ranges in prod.
- **Phase 0 limitation:** the web app has no IdP yet.
  - dev runs `RAAS_API_MODE=mock`: demo login, demo data.
  - staging and prod are `live` but unusable until Auth.js + Keycloak lands in Phase 0b.
- **Platform releases** live in a separate pipeline: Keycloak, LiteLLM, TEI reranker (GPU pool), Redis (if not managed), OTel Collector.

## Azure DevOps
- **`azure-pipelines/ci.yml`** is the PR validation build, set as a branch policy on `main`. It uses path filters and runs:
  - Python: lint, type check and tests, with Postgres, Qdrant and Redis as service containers.
  - Web: lint, typecheck, unit tests and build.
  - `helm lint`.
  - Docker build plus a Trivy scan.
- **`azure-pipelines/cd.yml`** runs on merge to `main`:
  1. Build and push images to ACR, tagged `$(shortSha)-$(Build.BuildId)`.
  2. Deploy **dev**: `helm upgrade --install --atomic --wait`, then smoke tests.
  3. Deploy **staging**, gated on an Environment approval.
  4. Deploy **prod**, gated on an approval.
- **`azure-pipelines/nightly.yml`** runs the full eval suite and backup checks.
- **Service connections:**
  - ACR: Docker registry connection.
  - AKS: Kubernetes connection, or ARM with workload identity federation.

## New Azure resources (Bicep, `deploy/infra/bicep`)
- Storage account:
  - Entra-only access (no shared keys).
  - Private endpoint when a subnet is supplied.
  - Versioning, change feed, 30-day soft delete.
  - Containers `documents` (originals plus parsed and embedding artifacts, under one prefix per document: `tenants/<tenant>/documents/<document>/v<n>/`) and `exports`.
  - An `audit` container under a time-based immutability policy (left unlocked; lock it once retention is agreed).
- Two Key Vaults (RBAC mode, purge protection):
  - runtime secrets, readable by the app identity;
  - migrator credentials, readable only by the migrate identity.
- Two user-assigned identities, federated with `<release>-app` and `<release>-migrate` in the release namespace.
- Azure Managed Redis.
- Log Analytics + Application Insights.
- Azure OpenAI deployments (chat + embeddings).
- Defender for Storage malware scanning.

## Phase 0 AKS discovery checklist
- [ ] Ingress or Gateway API controller in use (AGC recommended; upstream ingress-nginx is retired)
- [ ] KEDA add-on enabled
- [ ] Workload Identity + Secrets Store CSI driver
- [ ] Pod Sandboxing (Kata) node pool option
- [ ] NetworkPolicy engine (Azure / Calico / Cilium)
- [ ] GPU quota for the reranker (otherwise use Cohere on Foundry)
- [ ] Existing Postgres: version ≥ 15, managed vs in-cluster, PgBouncer, connection budget across all pools
- [ ] Existing Qdrant: version ≥ 1.19 (qdrant-client 1.20 supports one minor version back; compose and CI use 1.20.3), JWT RBAC
- [ ] Infra cost estimate committed to `docs/`

## Backups & DR
- **Postgres:** point-in-time restore.
- **Blob:** versioning plus soft delete.
- **Qdrant:** treated as **derived**. It is rebuilt from Postgres chunks plus the stored embeddings in Blob (`embeddings.jsonl.gz`), following a runbook. A monthly drill measures RTO.
- **Targets:** RPO 15 min, RTO 4 h.
