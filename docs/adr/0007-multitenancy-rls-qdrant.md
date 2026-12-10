# ADR-0007: Multi-tenancy with Postgres RLS and Qdrant payload tenancy

- **Status:** Accepted
- **Date:** 2026-12-10

## Context
Cross-tenant or cross-ACL leakage of SOC 2 reports and legal documents would end the business.

## Decision
- **Postgres:** shared schema with `tenant_id` on every table.
  - RLS uses `ENABLE` + `FORCE`, with `USING` + `WITH CHECK` on `current_setting('app.tenant_id', true)`.
  - The tenant is set per transaction by a SQLAlchemy `after_begin` listener, using `set_config(..., true)`.
  - Roles: `raas_migrator` (owner), `raas_app` (RLS enforced), `raas_ops` (cross-tenant access through an explicit `ops_access` policy per table rather than `BYPASSRLS`, which managed Postgres may not grant; audited).
- **Qdrant:** single collections with a `tenant_id` payload index (`is_tenant=true`) and `hnsw m=0, payload_m=16`.
  - A mandatory server-side filter in `RetrievalService` also enforces classification ≤ disclosure level and ACL groups.
  - **The run principal is the questionnaire, not the clicking user.**
- **Library answers** inherit the max classification and the intersection of ACLs from their sources.
- **CI gate:** an isolation and ACL-leak test suite.

## Consequences
- Isolation is enforced in the database, so the app can't forget it.
- Every query path needs the tenant GUC; a missing tenant returns zero rows (fail-closed).

## Alternatives considered
- Database or collection per tenant: operational sprawl. It stays available later as a single-tenant deployment profile.
