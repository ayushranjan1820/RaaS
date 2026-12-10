# LLD — AI Gateway & MCP Gateway

## LLMClient (`raas_core.llm`)
All LLM traffic goes through `LLMClient`. It is the only module allowed to import provider SDKs (enforced by import-linter).

**What it does:**
- **Aliases:** resolves `drafter`, `judge`, `fast`, `embed` and `vision` through the tenant's model policy. For example, an "Azure-only" policy routes Claude through Microsoft Foundry, or removes it.
- **Provider SDKs:**
  - `anthropic` SDK → LiteLLM's Anthropic pass-through. This keeps `output_config.format`, prompt caching and refusal fallbacks working.
  - `openai` SDK → LiteLLM's OpenAI endpoint, which serves Azure OpenAI deployments and OpenAI.
- **Fallback:** cross-provider fallback is implemented here, because LiteLLM pass-through routes do not apply its router fallbacks.
- **Budgets:**
  - Each call checks the `usage_ledger` reservation first, so an over-budget tenant gets a hard stop.
  - Actual usage is written to the ledger after every call.
- **Telemetry:** emits OTel GenAI spans with model, token counts, cache hits and cost.

| Alias | Default | Fallback |
|---|---|---|
| `drafter` | `claude-opus-5-5` (explicit effort) | Azure OpenAI flagship |
| `judge` | Azure OpenAI flagship or `claude-sonnet-5-5`; always a different family from the drafter | the other one |
| `fast` | `claude-haiku-5-5` | Azure OpenAI mini |
| `embed` | Azure `text-embedding-3-large` (1536) | — |
| `vision` | Claude / Azure OpenAI vision | the other one |

## LiteLLM Proxy
- **Deployment:** its own deployment with its own `litellm` database. Migrations run as a Job; auto-migrate is off in prod.
- **Tenant keys:** one team and virtual key per tenant, created at provisioning. Requests carry the metadata tags `tenant_id`, `run_id` and `question_id`.
- **Routing:** load-balancing and retries across Azure OpenAI deployments and regions.
- **Retention:** spend logs are retained for 90 days.
- **Licensing:** which features need the enterprise licence is still to be confirmed (Phase 0 discovery).

## MCP gateway (`apps/mcp/gateway`, FastMCP, Streamable HTTP, ClusterIP only)

Request pipeline:
1. **Authentication.** The **api** mints a short-lived, run-scoped JWT (EdDSA) when a run starts. Its claims:
   - `tenant_id`
   - `run_id`
   - `allowed_connectors[]`
   - `scope=read`
   - `exp` ≤ run deadline

   The worker presents this token on every call.
2. **Tool filtering on `tools/list`.** A tool is listed only if all three hold:
   - its connector is enabled for the tenant,
   - it is tagged `readonly`,
   - role policy allows it.

   Disabled tools are invisible to the agent.
3. **Rate limit.** A Redis token bucket per (tenant, connector).
4. **Credential injection.**
   - The connector credential is decrypted with AES-GCM envelope encryption. The KEK lives in Key Vault and only the gateway's identity can unwrap it.
   - The decrypted credential goes into a **contextvar**, and SDK clients are created per call.
   - **Module-level SDK clients and token caches are banned**, and a lint rule enforces this.
5. **Dispatch.** Downstream servers are mounted in-process by default. A config switch lets them run out-of-process as remote servers.
6. **Response handling.** Responses are redacted (secrets, tokens, PII patterns) and capped in size.
7. **Cache.** The key is `tenant + connector_id + credential_version + tool + sha(args)`, with a 15-minute TTL.
8. **Audit.** Every call is written asynchronously to `tool_calls`. Arguments are redacted and results stored as digests.

### Tool contract
```json
Evidence { "claim": str, "value": any, "source_ref": str, "checked_at": datetime, "connector": str }
```

| Server | Tools (all read-only) | Least-privilege scope |
|---|---|---|
| `entra` | `get_mfa_enforcement`, `list_conditional_access_policies`, `get_password_policy` | Graph `Policy.Read.All`, `Directory.Read.All` (admin consent) |
| `github` | `get_org_security_settings`, `get_branch_protection`, `list_dependabot_alert_summary`, `get_secret_scanning_status` | GitHub App: `administration:read`, `security_events:read`, `metadata:read` |
| `azure` | `get_defender_secure_score`, `get_storage_encryption_summary`, `get_policy_compliance`, `get_keyvault_rotation_status` | Reader + Security Reader on the subscription |

### Isolation test (CI gate)
Two tenants call the same tool concurrently with different credentials. The test asserts there is no crossover in credentials, cache entries or results.
