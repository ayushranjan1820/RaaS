# LLD — AI Gateway & MCP Gateway

## LLMClient (`raas_core.llm`)
All chat-model traffic goes through `LLMClient`. `raas_core.llm` is the only package that imports provider SDKs; an import-linter contract enforces this. Embeddings go through `raas_core.embeddings` (the same LiteLLM proxy).

**Calls are typed tasks.** A `Task` declares:
- an input model and an output model; the output model becomes a closed JSON Schema;
- byte-stable system blocks, with the last block as the prompt-cache breakpoint;
- the per-call user message, which comes last;
- a deterministic `offline()` implementation.

The first task is `draft_answer` (`raas_core.answering`).

**Per call, the client:**
1. **Resolves routes.** The task's alias is resolved through the tenant's model policy (`standard` | `azure_only`) into ordered routes (`catalog.ROUTES`).
2. **Checks the budget.** Before each attempt, it asks the `Budget` whether the attempt's *worst case* still fits: all input uncached and the full `max_tokens` of output. A `BudgetExceededError` is a hard stop and never falls back.
3. **Sends one structured-output request:**
   - **Claude:** through the `anthropic` SDK to LiteLLM's Anthropic pass-through (`{litellm}/anthropic`). The request carries `output_config.format` (JSON schema) and explicit `effort`, and caches the system prompt. Thinking stays adaptive, and `temperature` is never sent. Opus and Sonnet routes add server-side refusal fallbacks (`fallbacks: "default"`, beta `server-side-fallback-2026-07-01`). `RAAS_LLM_ANTHROPIC_SERVER_FALLBACKS=false` turns them off if LiteLLM does not forward the beta header.
   - **Azure OpenAI and OpenAI:** through the `openai` SDK to LiteLLM's `/v1` endpoint, with strict `json_schema` output.
4. **Falls back.** The client moves to the next route when an attempt:
   - is refused (`stop_reason == "refusal"`, a `refusal` message or the content filter);
   - fails with a 5xx, 429 or connection error, after the SDK's own retries;
   - is rejected with a 4xx;
   - returns output that fails schema validation;
   - is truncated.
   The failed attempt is still recorded in the budget, because refused and truncated calls are billed.
5. **Validates and records.** Output is validated strictly with Pydantic. A task's `validate` can add rules, for example that `short_value` must be an allowed value. The actual cost is recorded from the response's usage, including cache reads and writes. Prices are in `catalog.PRICES`, and `RAAS_LLM_PRICE_OVERRIDES` sets the Azure contract prices. Unknown models are priced like Opus, so budget checks err on the safe side.

**Budgets** (`raas_core.llm.budget.LedgerBudget`):
- The cap applies to a window: a questionnaire run (`run_id`), or for the playground, the tenant's spend since UTC midnight with `purpose="playground"` (`RAAS_PLAYGROUND_DAILY_BUDGET_USD`).
- Each check and each record runs in its own short transaction, so concurrent workers see each other's spend.
- The check is not a lock. N workers racing at the cap can overshoot it by up to N attempts' worth, which is why runs reserve their estimate up front (`reserve`/`release`, Phase 2.3).
- `usage_ledger` is append-only for the app role.

**Offline backend.** `RAAS_LLM_BACKEND=offline` runs each task's `offline()`. For drafting, that is an extractive stand-in that quotes the passage sentence best matching the question, or abstains. It needs no keys and is fully deterministic, so local runs, CI and e2e use it. Settings refuse it in shared environments.

**Logging.** Logs carry the task, model, token counts, cached tokens, cost and latency. They never carry prompt or output text. The OTel GenAI spans arrive with the telemetry module.

| Alias | `standard` policy | `azure_only` policy |
|---|---|---|
| `drafter` | `claude-opus-5-5` (effort `medium`, server fallbacks) → `azure-chat-flagship` | `azure-chat-flagship` |
| `judge` | `azure-chat-flagship` → `claude-sonnet-5-5`; always a different family from the drafter's first route | `azure-chat-flagship` (same family as the drafter; the judge prompt differs and confidence weights it lower) |
| `fast` | `claude-haiku-5-5` (effort `low`) → `azure-chat-mini` | `azure-chat-mini` → `azure-chat-flagship` |
| `embed` | Azure `text-embedding-3-large` (1536) via `raas_core.embeddings` | same |
| `vision` | arrives with diagram captioning | |

Claude on Microsoft Foundry is the planned route for `azure_only` tenants who allow Claude. It needs a Foundry deployment in LiteLLM and a third policy.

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
