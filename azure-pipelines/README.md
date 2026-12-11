# Azure DevOps pipelines

| Pipeline | Trigger | What it does |
|---|---|---|
| `ci.yml` | PRs into `main` (build validation policy) | Runs only the checks for the areas a PR changes: Python (ruff, mypy, import-linter, pytest including the Postgres tenant-isolation suite), web (eslint, tsc, vitest, `next build`, Playwright + axe), Helm (`helm lint` + `kubeconform` for dev/staging/prod), Bicep (build, lint, params), images (build + Trivy + SBOM). |
| `cd.yml` | Merge to `main` | Builds, scans and pushes images to ACR, tagged `<sha>-<buildId>`, and records their digests. Then `helm upgrade --install --atomic --wait` to **dev → staging → prod**, with smoke tests after each. Staging and prod wait for Environment approvals. |
| `nightly.yml` | 02:17 UTC on `main` | Full test suites, `pip-audit` and `pnpm audit`, and a Trivy repository scan (vulnerabilities, secrets, misconfiguration). |
| `infra.yml` | Manual, picks an environment | Bicep what-if, then an approval-gated apply for `deploy/infra/bicep`. |

Tool versions are pinned in `variables.yml`:

| Tool | Version |
|---|---|
| uv | 0.13.14 (installs Python 3.15.2 from `.python-version`) |
| Node | 22 |
| Helm | v3.19.0 |
| kubeconform | v0.8.0 |
| Trivy | 0.77.0 |
| Syft | v1.57.2 |

## One-time setup

1. **Service connections** (Project settings → Service connections). Their names are set in `variables.yml`.
   - `raas-acr`: Docker Registry → your ACR.
   - `raas-azure`: Azure Resource Manager with **workload identity federation**. It needs:
     - *Azure Kubernetes Service Cluster User* on the cluster, plus Kubernetes RBAC rights in the RaaS namespaces;
     - *Contributor* on the infra resource group, for `infra.yml`.
2. **Variable groups** (Pipelines → Library):
   - `raas-shared`: `ACR_LOGIN_SERVER` (e.g. `raasacr.azurecr.io`).
   - `raas-dev`, `raas-staging`, `raas-prod`, each with these keys:

     | Group | Keys |
     |---|---|
     | Cluster | `AKS_RESOURCE_GROUP`, `AKS_CLUSTER`, `K8S_NAMESPACE` |
     | Azure (from the `infra.yml` outputs) | `INFRA_RESOURCE_GROUP`, `AZURE_TENANT_ID`, `KEY_VAULT_NAME`, `MIGRATE_KEY_VAULT_NAME`, `APP_IDENTITY_CLIENT_ID`, `MIGRATE_IDENTITY_CLIENT_ID`, `BLOB_ENDPOINT` |
     | App | `PUBLIC_HOSTNAME`, `OIDC_ISSUER`, `QDRANT_URL` |

     None of these are secrets. Secrets live only in Key Vault (see `docs/architecture/lld/deployment.md`).
3. **Environments** (Pipelines → Environments):
   - `raas-dev`
   - `raas-staging` and `raas-prod`, each with an **Approvals** check
   - `raas-infra-dev`, `raas-infra-staging` and `raas-infra-prod`, each with approvals, for `infra.yml`
4. **Branch policy** on `main`:
   - Require a PR.
   - Add `ci.yml` as **build validation**.
   - Require the build to succeed.
5. **Pipelines.** Create one ADO pipeline per YAML file: New pipeline → Existing Azure Pipelines YAML file.

## Order for a new environment

1. Run `infra.yml` for the environment.
2. Copy its outputs into the variable group.
3. Add the Key Vault secrets.
4. Create the database roles: run `deploy/sql/bootstrap.sql` as the Postgres admin.
5. Merge to `main`, or re-run `cd.yml`.

Lens shows the release in the environment's namespace: pods, the `raas-migrate` Job logs, and KEDA scaling of `raas-worker`.
