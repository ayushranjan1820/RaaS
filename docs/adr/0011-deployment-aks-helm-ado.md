# ADR-0011: Deploy to AKS via Helm, ACR and Azure DevOps; Bicep for new resources

- **Status:** Accepted
- **Date:** 2026-12-10

## Context
The team already builds Docker images to ACR, deploys to AKS from Azure DevOps on merge to main, and operates pods with Lens.

## Decision
- **Five images:** backend, file-worker, web, workbook-agent, mcp.
- **One Helm umbrella chart** with a generic component template. Per component it renders a Deployment, Service, HPA/KEDA, PDB, NetworkPolicy, ServiceAccount with Workload Identity, and a Key Vault CSI SecretProviderClass.
- **Migrations:** an Alembic pre-upgrade hook Job. Migrations follow the expand/contract pattern.
- **Routing:** Gateway API / AGC, or the cluster's existing ingress.
- **Azure DevOps pipelines:**
  - `ci.yml`: PR validation.
  - `cd.yml`: on main, ACR → dev → staging (approval) → prod (approval).
  - `nightly.yml`: evals and backups.
- **New Azure resources** are defined in Bicep: Storage, Key Vault, Managed Redis, Log Analytics / App Insights.

## Consequences
- Fits the existing operating model; nothing new to learn.
- Third-party platform charts (Keycloak, LiteLLM, TEI, OTel Collector) are released by a separate pipeline.

## Alternatives considered
- Azure Container Apps: less control. The team already runs AKS.
- GitHub Actions: the team standardises on Azure DevOps.
