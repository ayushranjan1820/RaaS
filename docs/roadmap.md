# Roadmap: 14 weeks; every phase ships to dev AKS through the pipeline

| Phase | Weeks | Deliverables | Exit criteria |
|---|---|---|---|
| **0. Foundations** | 1 | Docs and ADRs; monorepo; frontend design system and mocked screens; FastAPI skeleton (RLS, Alembic v1, Procrastinate); Keycloak and BFF login; LiteLLM; Helm + ADO CI/CD; Bicep; AKS discovery; Flue spike | Login on dev URL shows the dashboard; CI green; isolation test passes |
| **1. Advanced RAG core** | 2–4 | Upload, malware scan, Docling ingestion (SOC 2 control rows), embeddings + parquet, Qdrant collections with per-tenant HNSW, ACL and classification UI, past-questionnaire import with ACL inheritance, RetrievalService, cited playground, 200-question golden set | Recall@8 ≥ 0.85; quote-exists rate 100 %; supported-citation precision ≥ 0.90; leak suite passes |
| **2. Harness & skills** | 5–7 | CAIQ v4 parser + manual mapping, prepare_run (dedupe, budget reservation), LangGraph per-question graph, skills (soc2, iso27001, caiq, gdpr), SSE grid, review queue with resume guards, surgical XLSX export, provenance | 300-question run ≤ 30 min p95 at ≤ $35; a worker killed mid-run is retried; export diff touches only target cells |
| **3. MCP & gateway** | 8–10 | Credential vault, mcp-gateway, github/entra/azure servers, connector consent UIs, live_verify + evidence UI, Slack HITL, per-tenant LiteLLM teams | Evidence is cited; disabled tools are invisible; crossover test passes; budget cap enforced |
| **4. Flue & intelligence** | 11–12 | workbook-agent analysis of unknown layouts, DOCX export, consistency check, stale-answer detection, analytics, settings, skills (hipaa, pci, ai-governance) | ≥ 90 % structure accuracy on 20 unseen templates; no sandbox egress |
| **5. GA hardening** | 13–14 | Per-tenant SSO, audit UI + WORM export, offboarding purge, load tests, ASVS L2, red-team, DR drill, runbooks, SLO alerts, billing | 99.5 % SLO under load; DR drill meets RPO/RTO |

**Later:**
- Portal autofill extension.
- Trust Center.
- Okta, AWS, Jira and Confluence connectors.
- Flue code-evidence agent.
- Langfuse.
- Single-tenant "deploy in your Azure" profile.
