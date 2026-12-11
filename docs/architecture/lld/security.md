# LLD — Security & Compliance

We will dogfood RaaS on our own SOC 2 questionnaire, so every control below is designed to be auditable.

## Tenant isolation
- **Postgres:** RLS with `FORCE` on every tenant table. The app role has no `BYPASSRLS`. The tenant GUC is transaction-local.
- **Qdrant:** a mandatory server-side filter in `RetrievalService`. Import-linter bans raw `QdrantClient` outside `raas_core.retrieval`.
- **Blob:** a per-tenant key prefix (`tenants/<tenant>/…`), private endpoint only, Entra ID auth (no account keys). Browsers never reach storage: uploads stream through the API (ADR-0013).
- **Redis:** per-tenant key prefixes.
- **CI gate:** an isolation and ACL-leak suite covering:
  - cross-tenant access
  - cross-group access
  - disclosure-level caps
  - library-inheritance leaks
  - two-tenant gateway credential crossover

## Access control
| Role | Capabilities |
|---|---|
| `admin` | Everything, including members, connectors and settings |
| `knowledge_manager` | Documents, library, ACLs, approve answers |
| `editor` | Questionnaires, runs, export |
| `reviewer` | Review and approve assigned answers |
| `viewer` | Read only |

On top of roles, every document carries a **classification** and **group ACLs**, and every questionnaire run carries a **disclosure level** that caps what it may use.

## Untrusted content & prompt injection
- **Documents and questionnaires are treated as untrusted data.** They are wrapped in delimited data blocks and are never treated as instructions.
- **Tools** are read-only and allowlisted per run. No tool has egress or write access.
- **Filters** are built server-side. The LLM can never widen them.
- **Outputs** use structured schemas. `short_value` is constrained to the allowed values.
- **File parsing** happens only in hardened pods:
  - file-worker
  - the Flue sandbox: Kata isolation, no egress, files passed inline
- **Red-team test:** a prompt-injection questionnaire runs in CI.

## Secrets & cryptography
- **Secrets:** Key Vault plus Workload Identity. No static secrets in images or pipelines.
- **Connector credentials:** AES-256-GCM envelope encryption with a KEK in Key Vault and a `key_version` column for rotation.
- **Transport and storage:** TLS everywhere; managed encryption at rest.

## Audit
- **`audit_events`:** append-only, with UPDATE and DELETE revoked from every role. A daily export goes to an immutable Blob container.
- **`tool_calls`:** every MCP call, with redacted arguments and result digests.
- **`answer_provenance`:** for every answer, the prompt digests, model, retrieval set and judge output.

## Data lifecycle
- **Retention:** configured per tenant.
- **Offboarding purge.** It removes tenant data from every store:
  - Postgres, including the `procrastinate` and `langgraph` schemas
  - Qdrant, by filter
  - Blob, including versions and soft-deleted copies
  - LiteLLM logs
  - caches
- **The DPA** states that backups outlive a purge until they expire.

## SDLC
- PRs require review.
- Static analysis: ruff + bandit.
- Dependency audit: pip-audit + npm audit.
- Secret scanning: gitleaks.
- Image scanning: Trivy.
- SBOM: syft.
- Dependency updates: Renovate.
- Before GA: an OWASP ASVS L2 pass and a pen test.
