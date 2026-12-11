# LLD — Agent Harness (Procrastinate + LangGraph) & Skills

## Queues (Procrastinate, Postgres-backed)

| Queue | Worker deployment | Tasks |
|---|---|---|
| `ingest` | file-worker | scan, parse, chunk, embed, upsert; `questionnaire.analyze` |
| `export` | file-worker | XLSX OOXML patch, DOCX write, evidence pack |
| `agent` | agent-worker | prepare_run, answer_question, consistency_check, resume_question |
| `maintenance` | agent-worker (periodic) | watchdog, stale-answer scan, library re-validation (Batches API), retention purge |

**How jobs are run safely:**
- **Transactional enqueue.** Jobs are enqueued in the same database transaction as the business write. No outbox table is needed.
- **No duplicates.** `queueing_lock=question_id` prevents the same question from being queued twice.
- **Crash recovery.** Worker heartbeats plus stalled-job retry pick up work from crashed pods.
- **Scaling.** KEDA's `postgresql` scaler scales workers on `procrastinate_jobs WHERE status='todo'`, per queue.

## Questionnaire intake (implemented in P2.2)
1. **Upload.** `POST /api/v1/questionnaires` accepts `.xlsx` (zip magic) or UTF-8 `.csv`, at most `RAAS_MAX_QUESTIONNAIRE_BYTES` (20 MB). `.xlsm` is refused. In one transaction it stores the original in Blob, inserts the row, writes the audit event and an `uploaded` run event, and enqueues `questionnaire.analyze` (`queueing_lock=analyze:{id}`). If that transaction fails, the blob is removed.
2. **`questionnaire.analyze`** runs on the `ingest` queue, in the hardened file-worker, because the file is untrusted:
   - Malware scan.
   - Parse into the normalised **grid**: cell text, sheets with a hidden flag, and list data-validations resolved from inline lists, ranges or defined names.
     - XLSX is checked first: zip size, member count, compression ratio, and no `vbaProject.bin`.
     - openpyxl then reads it with defusedxml, `data_only` (formulas never evaluated), and no VBA or links.
     - Rows, columns and cell length are capped.
   - The grid is stored as `grid.json.gz`.
   - **`detect`** proposes a mapping:
     - Header-role classification over the first 30 rows.
     - The CAIQ v4 fingerprint gives confidence 0.95.
     - Without an answer column, the next empty column is proposed.
     - A Yes/No header without a dropdown is assumed to mean Yes/No/N/A.
     - A headerless fallback picks the most question-like column.
   - Status becomes `mapping_review`.
   - A deterministic failure (malware, corrupt or unsafe file) marks the questionnaire `failed` without a retry. Other errors retry up to 8 times.
3. **Confirm.** `GET …/structure` returns the proposal and a preview of every sheet. `PUT …/structure` validates the mapping (distinct columns, an answer and/or narrative column), runs **`extract`**, replaces the questions and sets `ready`. `extract` handles:
   - section headings
   - refs from the ID column, or `Sheet!B12`, de-duplicated
   - the per-row answer format from the cell's dropdown (`yes_no` or `enum`), falling back to the mapping's `allowed_values`, else free text
   - at most 5,000 questions

   The user always confirms. Detection only proposes. Unknown layouts are handed to workbook-agent in Phase 4.

## Run orchestration
1. **Structure** (above): a deterministic parser for known templates, workbook-agent `/v1/analyze` for unknown layouts (Phase 4), and manual mapping always available.
2. **`prepare_run`.**
   - Create the questions.
   - Dedupe-cluster on answer format + section + embedding similarity.
   - Show a cost estimate and take a `usage_ledger` reservation.
3. **Fan out `answer_question`.**
   - Per-tenant concurrency of 32–48, sized to the Anthropic and Azure TPM quota.
   - A Postgres completion counter tracks progress; there are no chords.
4. **`consistency_check`** per topic, using the `judge` model.
5. **Review**, then **`export`** once every question is approved or skipped.

## Per-question graph (LangGraph)
- Thread = `question_id`.
- `durability="exit"`: a crashed question simply re-runs, for about 1 minute and $0.10.
- State holds IDs only, never chunk text.

```
load_context → select_skills → library_lookup ─┬─(equivalent & fresh)→ adapt_library_answer ─┐
                                               └→ retrieve → plan_verification → live_verify ┤
                                                                                             ▼
             finalize ◄─ apply_review ◄─ await_review(interrupt) ◄─ create_review_task ◄─ route ◄─ score_confidence ◄─ judge_groundedness ◄─ verify_citations ◄─ draft
                ▲                                                                       │
                └──────────────────────────────── (≥ threshold) ready ──────────────────┘
```

**Node rules:**
- **`draft`** uses the `drafter` alias with structured output (`output_config.format`). The output contains:
  - `short_value`, constrained to the question's `allowed_values`
  - a narrative
  - citations
  - evidence references
  - assumptions
  - an `insufficient_evidence` flag
- **Redraft:** at most one, using feedback from the verifier and judge.
- **Side effects only before an interrupt.** `create_review_task` posts the Slack card *before* `interrupt()`, because the interrupting node re-runs from the top on resume. `review_tasks` is unique on `(question_id, answer_version)`.
- **Resume guard.** Before resuming, the api verifies the thread is paused on the expected answer version. This protects against double-clicks and Slack retries.
- **Graph versioning.** Thread metadata stores `graph_version`. If it doesn't match the deployed graph, the question is rebuilt from the persisted `answers` row.
- **`finalize`** persists the answer version, writes back to the library if enabled, and calls `delete_thread`.

## Confidence
- **v1 (heuristic).** A weighted logistic over:
  - rerank top score
  - library equivalence
  - citation validity
  - the judge's support ratio
  - live-evidence agreement
  - the `insufficient_evidence` flag
- **v2 (calibrated).** Isotonic regression fitted on about 500 reviewed answers (approved-unchanged vs edited). ECE is tracked.
- **Defaults until v2 ships:**
  - Threshold 0.90. It is a routing knob, not a probability.
  - Auto-approve off.
  - Human sign-off required before export.

## Skills
Format (Agent Skills):
```
skills/<name>/SKILL.md      # frontmatter: name, description, frameworks, topics; body = playbook
skills/<name>/references/   # control mappings (e.g. SOC 2 CC6.x → question patterns)
skills/<name>/schemas/      # answer validation JSON Schemas
skills/<name>/scripts/      # deterministic helpers (workbook skills)
```
- **Selection.** `select_skills` runs the `fast` model over skill *descriptions* only, then loads the bodies of 1–2 skills. This is progressive disclosure.
- **Caching.** The prefix order is system → skill body → tool definitions → question, which keeps the prompt cache hot.
- **Initial skills:**
  - soc2, iso27001, caiq, gdpr-privacy (Phase 2)
  - hipaa, pci-dss, ai-governance (Phase 4)
  - spreadsheet-structure, docx-structure (Flue, Phase 4)

## LLM usage notes (Claude)
- **`claude-opus-5-5`:**
  - Thinking cannot be disabled; effort defaults to `medium`, so set it explicitly per alias.
  - Forced `tool_choice` and assistant prefill are not supported.
- **Structured output:** use `output_config.format` / `messages.parse()`. The native Citations API is incompatible with it, so citations stay our own chunk-ID + quote format.
- **Refusals:** handle `stop_reason == "refusal"` via server-side `fallbacks`, or middleware on Foundry. Monitor the refusal rate.
- **Batches API:** used for nightly library re-validation, at 50 % of the cost.
