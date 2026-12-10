# ADR-0012: Flue for sandboxed questionnaire-structure analysis

- **Status:** Accepted. The Phase 0 spike result is **GO, with conditions** (below).
- **Date:** 2026-12-10

## Context
Customer questionnaires arrive in arbitrary XLSX and DOCX layouts: several sheets, merged cells, cross-sheet dropdowns, sections. Finding where the questions and the answer targets are needs agentic judgment over untrusted files. The product owner asked us to use Flue where it fits best.

## Decision
- **Flue 2.x (TypeScript)** powers `apps/workbook-agent`.
  - Its job is **analysis only**: `POST /v1/analyze` returns a `QuestionnaireStructure`, which is a proposal the user confirms.
  - It uses the `spreadsheet-structure` and `docx-structure` skill scripts.
- **The service is stateless and isolated:**
  - Files are passed inline in the request.
  - Egress is limited to LiteLLM.
  - It runs under Kata pod sandboxing.
  - It does not use `@flue/postgres`.
- **Export is deterministic Python** (an OOXML patch) and never agentic.
- **Fallback if Flue fails later:** run the same skill scripts from a Python LangGraph graph behind the same contract.

## Spike results
- **Where:** [`docs/spikes/flue-workbook-agent`](../spikes/flue-workbook-agent/README.md).
- **Versions:** Flue 2.3.1 (`@flue/runtime`, `@flue/opentelemetry`) on Node 22.23.
- **How it ran:**
  - Flue runs inside a plain Node process through `start()` from `@flue/runtime/node`. There is no Vite build and no `'use agent'` scan.
  - `node:http` serves `POST /v1/analyze`.
  - A scripted OpenAI-compatible mock stands in for LiteLLM.

| # | Criterion | Result | Evidence and how |
|---|---|---|---|
| 1 | Model through LiteLLM | **PASS** | **Provider:** a custom Pi provider (`createProvider` + `openAICompletionsApi`) with `baseUrl` set to LiteLLM. `auth.apiKey.resolve()` runs on every request, so a rotated virtual key is picked up without a restart. **Requests:** every request reached `/v1/chat/completions` with `Authorization: Bearer <virtual key>` and the alias model `raas-fast`. **No other route:** `start({ providers: [litellm] })` registers *no* built-in providers, so a model specifier that bypasses the gateway fails to resolve. An Anthropic-compatible route works the same way with `anthropicMessagesApi`; that route was not exercised. |
| 2 | Run a Python script on a supplied file | **PASS, by a different route than planned** | **Why not a sandbox:** Flue's virtual `bash()` sandbox cannot run Python. Its `local()` sandbox gives the *model* a host shell with no isolation. **What we did instead:** we declare **no sandbox**. The model gets an app-defined `inspect_workbook` tool, which runs `python3 -I inspect_workbook.py <staged file>` via `execFile` with a fixed argv, a 20 s timeout, a 5 MiB output cap and a minimal environment. **Result:** the inspector recovered dropdown values from a hidden, cross-sheet list. |
| 3 | HTTP from Python, schema-valid JSON | **PASS** | **Result tool:** a `submit_structure` tool whose input is a Valibot schema. It writes a `useDataWriter('structure', { schema })` data part and ends the turn (`terminate: true`). The server returns `reply.data.structure`, which pydantic validated on the Python side. **Bad-input run:** with an invalid first submission, Flue rejected the arguments *before* `run()` and returned the Valibot errors to the model. The model retried, and only the valid structure reached the caller. |
| 4 | Non-root, read-only root filesystem | **PASS (approximated)** | **Process:** uid/gid 65534, no groups, `CapEff=0`, `no_new_privs=1`. **Filesystem:** `/` remounted read-only in a private mount namespace, with a 64 MiB tmpfs `TMPDIR` as the only writable path. **Outcome:** the analysis succeeded, and Flue's default in-memory SQLite wrote nothing to disk. `TMPDIR` was empty after the request. **Gap:** this is Linux primitives standing in for the pod `securityContext`; it has not been run on AKS. |
| 5 | OTel traces | **PASS** | **Export:** `@flue/opentelemetry` with an application-owned OTel SDK and the OTLP/HTTP exporter. One trace per analysis: `invoke_agent workbook-analyzer` → `chat raas-fast` and `execute_tool <name>` spans. They carry GenAI semconv attributes: model, token usage, finish reasons, `gen_ai.conversation.id`. **Content:** with `content: false`, no content attributes were exported. A control run with Flue's default exported prompts, system instructions, tool definitions, tool arguments and results. |

## Conditions on the GO (binding for Phase 4)
1. **`content: false` is mandatory.** Use it, or a redacting `transform` that has been reviewed. Flue **captures content by default**, which would ship customer questionnaire text to Azure Monitor.
2. **No model-facing shell.** Do not use `useSandbox(local())` or `bash()`.
   - Python skill scripts run only as app-defined tools with fixed arguments.
   - If a future use needs a model-driven shell (for example, the code-evidence agent), it must use a remote or ephemeral sandbox adapter, not `local()`.
3. **Register only the LiteLLM provider**, via `start({ providers })` or the `flue({ providers })` build option. Pair this with the egress NetworkPolicy, which allows only LiteLLM.
4. **Bound every analysis.** Flue has **no built-in turn cap**.
   - Wrap `read()` in a timeout.
   - On expiry, call `handle.abort()`: cancelling the read alone leaves the submission running.
   - Cap spend with the tenant's LiteLLM key budget.
   - The `task` tool is always present but inert: no subagents are declared, so it has nothing to delegate to.
5. **One instance per request.** Use `init(Agent)` with no id and in-memory persistence; there is no shared state across tenants. If the deployment scales beyond one replica, that's safe because no conversation outlives a request.
6. **Pin exact versions** (Flue 2.x is young) and keep the [Python fallback](#decision) contract-compatible.
   - Spike pins: `@flue/runtime` and `@flue/opentelemetry` 2.3.1, `@earendil-works/pi-ai` 1.9.0.
   - `@opentelemetry/exporter-trace-otlp-http` is pinned to 0.215.0, because 0.302.0 requires `@opentelemetry/api` ^1.10, which conflicts with `@opentelemetry/context-async-hooks` 2.x.

## Not yet verified (Phase 4 entry tasks)
- A real-provider smoke test through LiteLLM → Azure OpenAI and Claude, both the OpenAI-compatible and the Anthropic pass-through routes.
- A container image and the Helm `workbook-agent` component on AKS with `runtimeClassName: kata-vm-isolation`. Prove there is no egress except LiteLLM.
- DOCX analysis, the self-check loop, and structure accuracy on real templates (Phase 4 exit: ≥ 90 % on 20 unseen templates).
- Production inspector hardening: defusedxml, zip-bomb ratio limits, a per-request CPU and memory budget.

## Consequences
- **Upside:** Flue gives us a typed tool and result contract, schema-enforced retries, and GenAI-semconv tracing for little code (about 200 lines of service, excluding the inspector).
- **Downside:**
  - The workbook-agent image needs both Node and Python. Plan: a `python:3.15.2-slim` base image with the Node binary copied in from `node:22-slim`.
  - Our safety comes from app-defined tools and pod isolation, not from Flue's sandbox.
