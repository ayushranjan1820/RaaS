# LLD — Workbook Agent (Flue) & Deterministic Export

## Responsibilities
| Concern | Owner | Why |
|---|---|---|
| Analyze unknown questionnaire layouts (XLSX/DOCX) | **Flue `workbook-agent`** | Messy layouts need judgment. Flue gives a harness, a sandbox and SKILL.md tooling. |
| Parse known templates (CAIQ v4, HECVAT, SIG-like) | Python deterministic parser | Fast, free, exact. |
| Write answers back (export) | Python deterministic writer | Must be byte-preserving and reproducible. No LLM in the path. |

## Contract (`packages/contracts/questionnaire-structure.schema.json`)
`POST /v1/analyze` with body `{ file_b64, filename, hints? }` returns `QuestionnaireStructure`:
```json
{
  "format": "xlsx|docx",
  "sheets": [{ "name": "...", "header_row": 3, "question_col": "C", "answer_cols": { "short": "D", "narrative": "E" } }],
  "questions": [{ "ordinal": 1, "locator": { "sheet": "...", "cell": "C4" }, "section_path": ["..."], "text": "...",
                   "answer_targets": { "short": "D4", "narrative": "E4" },
                   "answer_format": { "type": "enum|yes_no|free_text|number|date", "allowed_values": ["Yes","No","N/A"] } }],
  "warnings": ["..."], "confidence": 0.0
}
```
The output is a **proposal**. The user confirms or edits it in the mapping UI before a run starts.

## Flue implementation (`apps/workbook-agent`)
The [Phase 0 spike](../../spikes/flue-workbook-agent/README.md) validated this design. Its conditions are in [ADR-0012](../../adr/0012-flue-workbook-agent.md).

- **Runtime.**
  - `start({ agents, providers: [litellm] })` from `@flue/runtime/node` runs inside a plain Node process.
  - A small `node:http` server exposes `POST /v1/analyze` and `/healthz`.
  - There is no Vite build and no Flue HTTP router.
  - Each request uses a fresh `init(WorkbookAnalyzer)` instance and in-memory persistence.
- **Model.**
  - A custom Pi provider, `litellm`, has `baseUrl` set to LiteLLM and a per-request `auth.apiKey.resolve()` call.
  - `useModel('litellm/<alias>')`.
  - No built-in providers are registered.
- **No sandbox.**
  - The agent declares no `useSandbox`, so Flue offers no `bash`/`read`/`write` tools.
  - Skill scripts run as **app-defined tools**: `inspect_workbook` runs `python3 -I scripts/inspect_workbook.py <staged file>` via `execFile`, with a fixed argv, a timeout, an output cap and a minimal env.
  - The script reports sheets, merged ranges, data validations (including cross-sheet lists) and header candidates.
- **Result.**
  - The `submit_structure` tool's input is the Valibot `QuestionnaireStructure` schema. Flue rejects invalid arguments and returns the errors to the model so it can retry.
  - `run()` writes `useDataWriter('structure', { schema })` and returns `terminate: true`.
  - The server returns `reply.data.structure`.
- **Bounds.**
  - `read()` is wrapped in a timeout. On expiry the server calls `handle.abort()` and returns `504`.
  - The tenant's LiteLLM key budget caps spend, because Flue has no turn cap.
- **Telemetry.** `createOpenTelemetryInstrumentation({ content: false })` produces `invoke_agent` / `chat` / `execute_tool` spans with GenAI semconv. Content capture is on by default in Flue and must stay off.
- **Self-check.** The agent re-inspects the file to verify its proposal, and lowers its `confidence` when the layout is ambiguous.
- **Stateless.** No `@flue/postgres`; a failed analysis is simply retried.
- **Image.** A `python:3.15.2-slim` base with the Node 22 binary copied in. Non-root, read-only root filesystem, `/tmp` as an `emptyDir`.

## Sandbox hardening
- **Files:** passed inline in the request. The pod has no Blob access.
- **Egress:** NetworkPolicy allows the LiteLLM ClusterIP only.
- **Pod security:**
  - non-root
  - read-only root filesystem
  - a per-request temp directory, wiped afterwards
  - `automountServiceAccountToken: false`
- **Limits:** CPU and memory limits, a request timeout, and file size / decompression-ratio caps.
- **Isolation:** AKS Pod Sandboxing (`runtimeClassName: kata-vm-isolation`) where available. Optionally one Kubernetes Job per analysis.

## Deterministic export (file-worker, `export` queue)
- **XLSX: surgical OOXML patch.**
  1. Unzip the file.
  2. Parse only the target sheet parts with a safe XML parser.
  3. Set the target `<c r="D4">` cells to `t="inlineStr"` with the answer value.
  4. Re-zip, keeping every other part byte-identical.

  openpyxl round-trips are avoided because they drop shapes, form controls and data-validation / conditional-formatting extensions.
- **DOCX:** python-docx inserts answers into table cells or paragraphs.
- **Golden tests:** assert that the XML diff touches only the target cells.

## Phase 0 spike: go/no-go criteria
1. The model can be called through LiteLLM (OpenAI-compatible or Anthropic base URL).
2. The local sandbox can run a Python script on a supplied file.
3. It can be invoked over HTTP from Python, returning schema-valid JSON.
4. It runs non-root with a read-only root filesystem.
5. It exports OTel traces.

**If no-go:** the same skill scripts run from a Python LangGraph analysis graph behind the identical contract.

**Result (2026-12-10): GO with conditions.** All five criteria passed locally against a mock LiteLLM. See [ADR-0012](../../adr/0012-flue-workbook-agent.md). Criterion 2 is met with an app-defined tool instead of a model-facing sandbox shell.
