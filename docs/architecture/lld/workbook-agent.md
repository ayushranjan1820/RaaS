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
- **Agent.** `agents/analyze.ts` uses `useModel` (via LiteLLM), `useSandbox(local)` and the `spreadsheet-structure` and `docx-structure` skills.
- **Skill scripts.** `scripts/inspect_workbook.py` reports sheets, merged ranges, data validations (including cross-sheet lists) and header candidates. Scripts run inside the sandbox.
- **Self-check.** The agent re-inspects the file to verify its proposal and lowers its `confidence` when ambiguous.
- **Stateless.** No `@flue/postgres`; a failed analysis is retried.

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

Results: see [ADR-0012](../../adr/0012-flue-workbook-agent.md).
