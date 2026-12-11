# RaaS — High-Level Design

> Status: Accepted (Phase 0). Decision records: [`docs/adr`](../adr). Detailed designs: [`docs/architecture/lld`](./lld).

## 1. Architectural drivers

- **Correctness over fluency.** Every answer must be traceable to a source paragraph or to live evidence. When evidence is missing, the system abstains.
- **Hard multi-tenancy.** Confidential documents (SOC 2 reports, legal documents) must never cross tenant, group or disclosure boundaries.
- **Durable, long-running work.** A 300+ question run fans out, survives pod restarts, and pauses for humans without losing state.
- **Governed tool use.** Live verification is read-only, scoped per tenant, rate-limited and audited.
- **Production on AKS.** Images go to ACR, Helm deploys them, Azure DevOps runs CD, and Lens is used for operations.

## 2. The six layers

| Layer | Components |
|---|---|
| **Advanced RAG** | `file-worker`: document parsing (built-in parsers now, Docling next; ADR-0014) with layout-aware and SOC 2 control-aware chunking. `RetrievalService`: Qdrant dense + BM25 → RRF → cross-encoder rerank → deterministic citation verification. Tenant, ACL and disclosure filters apply at a single choke point. |
| **MCP servers** | Read-only FastMCP servers for `github`, `entra` and `azure`. Later: Okta, AWS, Jira, Confluence. |
| **MCP & AI gateway** | **Our own `mcp-gateway`** (FastMCP): run-token auth, tenant credential vault, RBAC tool filtering, rate limits, cache, redaction and audit. **LiteLLM Proxy**: key custody, Azure deployment routing, spend logs. **`LLMClient`**: model aliases, cross-provider fallback, hard budget caps and refusal handling. |
| **Agent harness** | `agent-worker`: a **Procrastinate** queue (Postgres-backed) running **LangGraph** per-question graphs, using PostgresSaver and `interrupt()` for human review. **Flue** `workbook-agent` runs sandboxed analysis of questionnaire structure. |
| **Agent skills** | `skills/*/SKILL.md` playbooks in the Agent Skills format. The Python router loads them dynamically. The Flue workbook-agent exposes the workbook skills' scripts as app-defined tools, with no model-facing shell (ADR-0012). |
| **SaaS** | Next.js dashboard as a BFF, Keycloak SSO, RBAC, usage metering, analytics, audit, feature flags. |

## 3. Topology

```
Browser ─HTTPS─► Gateway API / AGC (TLS) ─► web (Next.js BFF) ─► api (FastAPI)
Slack / Stripe webhooks ───────────────────────────────────────► api
Keycloak (OIDC/SAML, Organizations) ◄─ web login; api validates JWT (JWKS)

api ──► Postgres: app schema (RLS) + procrastinate jobs (enqueued transactionally)
    ──► Redis (cache, rate limits, SSE via Streams — non-critical, loses no work)
    ──► Azure Blob (raw files, parsed artifacts, stored embeddings, exports)
file-worker   (hardened; untrusted files)  : malware-scan → Docling → chunk → embed → Qdrant · export writer
agent-worker  (Procrastinate + LangGraph)  :
   ├─► RetrievalService → Qdrant (dense+sparse, tenant/ACL payload) → reranker (TEI GPU | Cohere on Foundry)
   ├─► LLMClient → LiteLLM Proxy → Azure OpenAI | Anthropic (API or Microsoft Foundry) | OpenAI
   ├─► mcp-gateway (FastMCP) → servers github | entra | azure   (read-only, per-call credentials)
   └─► workbook-agent (Flue/Node; Kata sandbox; egress = LiteLLM only; files passed inline)
Observability: OTel (GenAI semconv) → OTel Collector → Azure Monitor / App Insights; Prometheus
Secrets: Azure Key Vault + Secrets Store CSI + Workload Identity
```

## 4. Key flows

### 4.1 Knowledge ingestion

1. Upload: `POST /documents` streams the file through the BFF and API into private Blob storage (ADR-0013).
2. The API checks size, type and ACL groups, then writes the document row, ACL and audit event.
3. In the same transaction it enqueues the ingestion job.
4. The file is scanned for malware.
5. It is parsed (built-in parsers; Docling later, ADR-0014).
6. The document is chunked. SOC 2 control rows become their own chunks.
7. Chunks are embedded; the embeddings are also stored in Blob (gzip JSONL, ADR-0014).
8. Points are upserted into Qdrant and chunk rows into Postgres.

### 4.2 Questionnaire run

1. **Analyze structure.** Use a deterministic template parser when one matches; otherwise the Flue proposal. Either way, the user confirms the mapping.
2. **Prepare.** Dedupe-cluster the questions, then take a budget reservation.
3. **Fan out** one `answer_question` job per question, with a queueing lock per question.
4. **Per-question graph:**
   1. Select skills.
   2. Check the library for an equivalent answer.
   3. Retrieve, using hybrid search plus rerank.
   4. Run live verification through the MCP gateway.
   5. Draft, using structured output.
   6. Verify citations deterministically.
   7. Have the judge check groundedness.
   8. Score confidence and route: `ready`, or human review via `interrupt()`.
5. **Consistency check**, then review, then **deterministic export**: an OOXML patch that changes only the target cells.

### 4.3 Human in the loop

1. Create a review task. This step is idempotent and posts the Slack card.
2. `interrupt()`.
3. A reviewer action arrives from the app or Slack.
4. The resume guard checks the thread is paused on the expected answer version.
5. The graph resumes with `Command(resume=…)` → `apply_review` → `finalize`.

## 5. Cross-cutting concerns

- **Tenancy.**
  - Postgres RLS with `FORCE` on every table.
  - A mandatory server-side Qdrant filter. The run principal is the questionnaire's disclosure level plus the tenant's disclosable groups.
  - Blob prefixes and Redis key prefixes are per tenant.
- **Security.**
  - Read-only, allowlisted tools.
  - The sandbox has no network egress.
  - Envelope-encrypted connector credentials.
  - Key Vault with Workload Identity.
  - Append-only audit log.
- **Observability.**
  - OpenTelemetry traces span the web, api, workers, gateway and Flue.
  - GenAI spans record tokens and cost.
  - A per-answer provenance table.
- **Cost.**
  - `usage_ledger` reservations and hard caps.
  - Prompt caching, library reuse and dedupe.
  - Effort tuned per model alias, backed by evals.

## 6. Non-functional targets

| Target | Value |
|---|---|
| API p95 (CRUD) | < 300 ms |
| Playground answer | < 3 s |
| 300-question first run | ≤ 30 min p95, ≤ $35 |
| Pilot SLO | 99.5 % |
| RPO / RTO | 15 min / 4 h |

## 7. Technology summary

| Concern | Choice |
|---|---|
| Backend | Python 3.15.2, FastAPI, Pydantic v2, SQLAlchemy 2 (async) on psycopg 3, Alembic |
| Frontend | Next.js 15, React 19, TypeScript, Tailwind, Radix/shadcn-style components, TanStack Query/Table |
| Auth | Keycloak 26 + Auth.js (BFF) |
| Jobs and agents | Procrastinate + LangGraph |
| File agent | Flue 2.x (TypeScript) |
| Gateway | FastMCP (our own) + LiteLLM Proxy |
| LLMs | `claude-opus-5-5` (drafter), `claude-sonnet-5-5` or Azure OpenAI (judge), `claude-haiku-5-5` or Azure mini (fast), Azure `text-embedding-3-large` (embed) |
| Data | Postgres (existing), Qdrant (existing), Redis, Azure Blob |
| Deploy | Docker → ACR → AKS via Helm; Azure DevOps CI/CD; Bicep for new Azure resources |
