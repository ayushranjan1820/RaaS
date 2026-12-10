# LLD — Deployment (Docker → ACR → AKS via Azure DevOps)

## Images
| Image | Contents | Deployments |
|---|---|---|
| `raas-backend` | api + agent-worker (Python 3.15.2, uv 0.13.14) | `api`, `agent-worker`, `migrate` Job |
| `raas-file-worker` | Docling + models, file export writer | `file-worker` |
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
- **Migrations:** a `pre-install,pre-upgrade` hook Job runs `alembic upgrade head` as `raas_migrator`.
- **Values files:** `values-dev.yaml`, `values-staging.yaml`, `values-prod.yaml`. Prod pins image digests.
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
- Storage account: private endpoint, versioning, soft delete, plus an immutable container for audit exports.
- Key Vault (RBAC mode).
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
- [ ] Existing Qdrant: version ≥ 1.11 (≥ 1.16 recommended), JWT RBAC
- [ ] Infra cost estimate committed to `docs/`

## Backups & DR
- **Postgres:** point-in-time restore.
- **Blob:** versioning plus soft delete.
- **Qdrant:** treated as **derived**. It is rebuilt from Postgres chunks plus the parquet embeddings in Blob, following a runbook. A monthly drill measures RTO.
- **Targets:** RPO 15 min, RTO 4 h.
