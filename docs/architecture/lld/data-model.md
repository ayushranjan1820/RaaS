# LLD — Data Model & Tenancy

## Databases & roles
Postgres ≥ 15 (existing server).

**Databases:**
- `raas`: app data, the `procrastinate` schema and the `langgraph` schema.
- `litellm`
- `keycloak`

**Roles:**

| Role | Purpose | RLS |
|---|---|---|
| `raas_migrator` | Owns tables; used only by the Alembic migration Job | n/a (owner) |
| `raas_app` | Used by the api and workers | Enforced; no `BYPASSRLS` |
| `raas_ops` | Purge, the watchdog and cross-tenant analytics jobs; every use is audited | Explicit `ops_access` policy on each table (no `BYPASSRLS`, which managed Postgres may not grant) |

## Row-level security pattern
Every tenant-scoped table:
```sql
ALTER TABLE x ENABLE ROW LEVEL SECURITY;
ALTER TABLE x FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON x
  USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);
CREATE POLICY ops_access ON x TO raas_ops USING (true) WITH CHECK (true);
```
- **Unset tenant:** a missing `app.tenant_id` yields `NULL`, which matches no rows. The default is deny. Once a connection has set the GUC, later transactions see `''` rather than `NULL`, so the policy wraps it in `NULLIF(..., '')`; a bare `::uuid` cast would raise instead of hiding rows.
- **Listener:** the session listener sets the GUC at the start of *every* transaction, including unscoped ones (to `''`), so a pooled connection can never carry another tenant's scope.
- **How the tenant is set:** a SQLAlchemy `after_begin` listener runs `SELECT set_config('app.tenant_id', :tid, true)`. Being transaction-local makes it safe with PgBouncer in transaction mode.
- **Driver:** psycopg 3 everywhere. For PgBouncer, set `prepare_threshold=None`, or use PgBouncer ≥ 1.21 with `max_prepared_statements`.
- **Enforcement:** Ruff's banned-API rule (`TID251`) forbids creating engines or pools anywhere except `raas_core.db` and the migration env. import-linter keeps `raas_core` a leaf and the API and workers independent. Implementation: `packages/core/src/raas_core/db.py`, `apps/api/migrations/raas_migration_helpers.py`; tests: `packages/core/tests/test_isolation.py`.
- **Bootstrap:** roles, the database and default privileges come from `deploy/sql/bootstrap.sql`, run once by a DBA. Migrations run as `raas_migrator` with `alembic upgrade heads`; Procrastinate's own migrations are a second Alembic branch shipped in the package.

## Tables (Phase 0 creates the first block; the rest arrive with their phase)

| Domain | Table | Key columns |
|---|---|---|
| Tenancy (P0) | `tenants` | id, slug, name, plan, settings jsonb (confidence_threshold, require_signoff, auto_approve, model_policy, data_region, disclosable_groups), litellm_team_id |
| | `users` | id, keycloak_sub (unique), email, display_name (not tenant-scoped) |
| | `memberships` | tenant_id, user_id, role (`admin`/`knowledge_manager`/`editor`/`reviewer`/`viewer`) |
| | `groups`, `group_members` | tenant_id, name / group_id, user_id |
| | `topic_owners` | tenant_id, topic, group_id |
| | `feature_flags` | tenant_id, key, enabled, payload |
| Governance (P0) | `audit_events` | tenant_id, actor_id, action, target_type, target_id, ip, meta, created_at; append-only (UPDATE/DELETE revoked) |
| | `usage_ledger` | tenant_id, run_id, kind (`reservation`/`actual`/`release`), model_alias, tokens_in/out, cost_usd |
| Knowledge (P1) | `documents` | blob_uri, sha256, mime, size_bytes, pages, classification, status, version, supersedes_id, valid_from/until, soc2_meta, owner_id |
| | `document_acl` | document_id, group_id |
| | `chunks` | document_id, doc_version, ordinal, kind (`text`/`table`/`control_row`), text, heading_path, page_start/end, bboxes, control_id, tsc_refs[], exception_noted, token_count, qdrant_point_id |
| Library (P1) | `library_answers` | question, short_value, answer_text, topics, frameworks, classification (max of sources), acl_groups (intersection of sources), source_chunk_versions[], citations, approved_by/at, valid_until, status, version |
| Questionnaires (P2) | `questionnaires` | name, customer, deal_ref, due_date, disclosure_level (0–2), format (`xlsx`/`csv`), filename, mime, size_bytes, sha256, blob_key, status, template, structure jsonb, structure_confirmed, question_count, error, meta |
| | `questions` | questionnaire_id, ordinal, ref, section, text, locator jsonb (sheet, row, question/answer/narrative cells), answer_format jsonb, topic, cluster_id, status, assignee_id, confidence, answer_version, attempts |
| | `answers` | question_id, version, source, short_value, answer_text, citations, evidence, assumptions[], flags[], insufficient_evidence, confidence, breakdown, provenance, run_id, created_by |
| | `review_tasks` | unique (question_id, answer_version), group_name, assignee_id, reason[], status, resolution, note, resolved_by/at |
| | `runs` | questionnaire_id, status, total, completed, failed, budget_usd, estimate_usd, policy, graph_version, finished_at |
| | `run_events` | bigint id (SSE cursor), questionnaire_id, run_id, type, payload; app role may only SELECT/INSERT |
| | `exports` (P2.5) | export URIs and digests |

**Questionnaire statuses:** `uploaded → analyzing → mapping_review → ready → running → in_review → completed → exported`, with `failed` reachable from analysis. The mapping can change only in `mapping_review` or `ready`. Confirming it replaces the questions.

**Question statuses:** `pending`, `queued`, `drafting`, `ready`, `needs_review`, `approved`, `rejected`, `skipped`, `failed`.

**Blob layout:** `tenants/{t}/questionnaires/{id}/original.{xlsx|csv}` and `grid.json.gz`, the normalised grid the file-worker produces. The API only reads the grid.
| Integrations (P3) | `connectors` | type, scopes, config, credential_ciphertext, key_version |
| | `tool_calls` | run_id, question_id, connector, tool, args_redacted, result_digest, status, latency_ms |

## Classification & disclosure
`classification` is an ordered integer:
- `0` public
- `1` nda
- `2` internal
- `3` restricted

A questionnaire's `disclosure_level` caps which documents its run may use.

## Migrations
- **Expand/contract only.** Each migration must work with both the previous and the new release's code.
- **Locking:** `SET lock_timeout = '5s'`.
- **Where they run:** a Helm pre-upgrade hook Job.
- **Rollback:** Helm `--atomic` rollback never reverts schema changes, so destructive "contract" steps ship one release later.
