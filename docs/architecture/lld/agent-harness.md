# LLD — Agent Harness (Procrastinate + LangGraph) & Skills

## Queues (Procrastinate, Postgres-backed)

| Queue | Worker deployment | Tasks |
|---|---|---|
| `ingest` | file-worker | scan, parse, chunk, embed, upsert; `questionnaire.analyze` |
| `export` | file-worker | XLSX OOXML patch, DOCX write, evidence pack |
| `agent` | agent-worker | `run.answer_question` (P2.3); later: consistency_check |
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

## Run orchestration (implemented in P2.3: `raas_core.questionnaires.runs`)
1. **Structure** (above): a deterministic parser for known templates, workbook-agent `/v1/analyze` for unknown layouts (Phase 4), and manual mapping always available.
2. **Estimate.** `GET /questionnaires/{id}/estimate?scope=unanswered|all` returns:
   - questions and unique questions (after clustering)
   - per-question and total USD, priced from the policy's first drafter and judge routes
   - a suggested budget (1.5 × the estimate, at least $0.50) and a time guess

   The token assumptions are 7k in / 1.8k out for the draft and 5k / 0.6k for the judge, ×1.25 for redrafts. That is about $0.10 a question on the standard policy, so a 300-question CAIQ comes to about $30, inside the $35 target.
3. **Start.** `POST /questionnaires/{id}/runs {scope, question_ids?, budget_usd?}` runs in **one transaction** with the questionnaire row locked:
   - Checks the questionnaire is `ready`, `in_review` or `completed`.
   - Selects questions by scope. `unanswered` = pending or failed. `all` adds ready, needs_review and rejected. Approved answers are never overwritten.
   - Checks the budget is at least the estimate and at most `RAAS_MAX_RUN_BUDGET_USD`.
   - Inserts the `runs` row, plus a `usage_ledger` **reservation** for the budget.
   - Clusters duplicates (same normalised text and answer format). The lowest ordinal leads.
   - Marks the questions `queued` and sets the questionnaire `running`.
   - Enqueues one `run.answer_question` job per cluster leader on the `agent` queue (`queueing_lock=answer:{run}:{question}`) and emits `run_started`.

   Embedding-similarity clustering waits for library reuse (P2.6), because a near-duplicate needs the same equivalence check as a library match.
4. **Answer** (worker, `raas_worker.agent`), in three steps:
   1. **Claim:** lock the question. Skip unless its run is `running` and the question is `queued`, or `drafting` (this job's own crashed attempt resuming). Mark it `drafting`.
   2. **Graph:** run it with no locks held.
   3. **Persist:** lock again; write the next `answers` version with provenance; open a `review_tasks` row when it needs a human; copy the answer to queued cluster followers (`provenance.copied_from`); emit `question_answered`; bump the run counter.
5. **Completion counter**, not chords. `count_finished` runs `UPDATE runs SET completed = completed + n … WHERE status = 'running' RETURNING`. The update that reaches `total` does three things:
   - closes the run (`completed`)
   - releases the unspent reservation (`release` row = budget − actual spend)
   - moves the questionnaire to `in_review` and emits `run_finished`
6. **Cancel.** `POST /runs/{id}/cancel` puts queued questions back to `pending`, closes the run as `cancelled`, releases the unspent budget, and returns the questionnaire to `ready` (or to `in_review` if some answers exist). Jobs already queued find their run closed and exit without writing. A question already drafting keeps its answer, but it no longer counts towards the run.
7. **Failure classes** (`run.answer_question`):

   | Failure | Effect |
   |---|---|
   | Budget cap hit | The question (and its followers) fail at once with the reason, and still count towards completion |
   | Refusal on every route | Same as budget cap |
   | Unexpected exception | Same as budget cap (it is a bug, not something to retry blindly) |
   | Providers or retrieval unavailable | Retried with exponential backoff, up to 4 attempts; the last one fails the question |
   | Worker crash | Procrastinate's stalled-job retry re-runs the same job; the claim resumes from `drafting` |

8. **Later steps:** `consistency_check` per topic using the `judge` model (Phase 4); review (P2.4); `export` once every question is approved or skipped (P2.5).

Concurrency is per worker pod (`procrastinate worker --concurrency=32`, in step with `RAAS_RUN_CONCURRENCY`). KEDA scales pods on `agent` queue depth. Size the total to the Anthropic and Azure TPM quota.

## Per-question graph (LangGraph, implemented in P2.3: `raas_worker.agent.graph`)
```
START → retrieve → draft → judge → score ─┬─(passed, abstained, or 2 drafts)→ END
                     ▲                    │
                     └──── redraft ◄──────┘ (invalid citation | support < 0.5 | unsupported short value)
```
- **retrieve:** `RetrievalService` with the **run as principal** (`AccessScope.for_disclosure`): the questionnaire's disclosure level, the tenant's disclosable groups, and expired sources excluded. It takes the question plus a section-prefixed rewrite and keeps the top 8.
- **draft:** the `drafter` alias with structured output (`DraftTask`). `short_value` is an enum of the cell's allowed values. Citations are a passage ref plus a verbatim quote, verified deterministically against the retrieved chunks. An abstention (`insufficient_evidence`) is never redrafted.
- **judge:** the `judge` alias, a different model family (`JudgeTask`). It grades each claim as supported, partial or unsupported against the passages, and also returns `short_value_supported` and `contradiction`, which covers undisclosed exceptions. Offline it falls back to deterministic token overlap.
- **redraft:** at most one. The verifier's and judge's findings go back to the drafter as `<guidance>`.
- **score:** see Confidence below.

**Design choice: no checkpointer, no `interrupt()`.** The graph is pure computation: it reads and calls models, and only `persist` writes. Durability comes from the job, not from a checkpoint:
- A crashed question re-runs from the start, for about a minute and $0.10.
- No half-written checkpoint is ever resumed across a deploy that changed the graph.
- `graph_version` is recorded on the run and in each answer's provenance.

Human review happens after the graph has finished, on the persisted answer version, so nothing has to pause inside it. P2.4's resume guard is therefore an optimistic version check on review actions: a review applies only if the question is still on the answer version the reviewer saw. `review_tasks` is unique on `(question_id, answer_version)`, so a duplicate click or a Slack retry is a no-op.

**Nodes still to come:**
- `select_skills` and `library_lookup` / `adapt_library_answer` (P2.6)
- `plan_verification` and `live_verify` (Phase 3)

**Provenance** (`answers.provenance`, no prompt text):
- the graph version and number of drafts
- the queries and the retrieval set (chunk ids, versions, scores)
- the judge's verdict and the review reasons
- every model call: task, provider, served model, fallback attempts, cost
- the total cost

## Review and live progress (implemented in P2.4)
- **Queue.** `GET /review-tasks?status=open&questionnaire_id=&group=` lists routed answers. Each item carries the question, the questionnaire, the reasons, and the answer it was routed with. They are ordered by due date, then question order.
- **Actions.** `POST /questions/{id}/review {action, expected_version, note?, short_value?, answer_text?}`. Admins, knowledge managers, editors and reviewers may review.

  | Action | Allowed from | Result |
  |---|---|---|
  | `approve` | ready, needs_review | approved |
  | `edit` | any but queued/drafting | a new `source="human"` version; the short value is checked against the allowed values; citations are kept by default; approved |
  | `reject` | ready, needs_review, approved | rejected; a note is required. A rerun with `scope=all` redrafts it |
  | `skip` | any but queued/drafting | skipped |

- **Resume guard.** An action applies only if the question is still on `expected_version` and is not being drafted. Otherwise it is a **409**, so a stale screen, a double click or a Slack retry never approves an unseen answer. Open review tasks are resolved (current version) or superseded (older versions) in the same transaction, and every action is audited.
- **Bulk approve.** `POST /questionnaires/{id}/approve {items:[{question_id, expected_version}]}` applies each item in a savepoint. It returns the approved ids and the conflicts.
- **Questionnaire status** follows review. Once every question is approved or skipped it becomes `completed`, which allows export. It returns to `in_review` if one is reopened.
- **The grid's data.** `GET /questionnaires/{id}/questions` includes each question's current answer summary: short value, text, confidence, flags, and citation counts.
- **Live progress (SSE).** `GET /questionnaires/{id}/events` streams from `run_events`:
  - The event id is the SSE id. Resume with `Last-Event-ID` or `?after=`.
  - Postgres is polled every second, with a short session per poll. There is a heartbeat every 15 s, and the stream closes after 5 min with a `retry` hint.
  - `follow=false` returns the backlog and closes.
  - Events: `uploaded`, `analyzed`, `mapped`, `run_started`, `question_started`, `question_answered`, `question_failed`, `question_reviewed`, `run_finished`, `questionnaire_completed`.
  - This needs no Redis: events commit in the same transaction as the change they report, so a client can never see an event for a change that rolled back.

## Export (implemented in P2.5: `raas_worker.export`, `raas_core.questionnaires.export`)
- **When an export may start.** `POST /questionnaires/{id}/exports` needs the questionnaire `completed` or `exported` (every question approved or skipped). `include_unapproved=true` also writes ready and needs-review drafts, but only when the tenant turned `require_signoff` off.
- **How it runs.** The job (`export.questionnaire`, `export` queue, file-worker) fills a copy of the original and stores it under `questionnaires/{id}/exports/{export_id}/…-answered.xlsx`. A successful sign-off export sets the questionnaire `exported`. `GET /exports/{id}/download` is audited.
- **Cell rules:**
  - A short value goes to the answer cell, and the narrative to the narrative cell.
  - Free text goes to the answer cell, or to the narrative cell when there is no answer cell.
  - Skipped questions stay blank.
- **XLSX is surgical OOXML patching, not an openpyxl round trip:**
  - Every zip part except the target sheets is copied byte-for-byte.
  - In a target sheet only the target `<c>` elements are replaced, or inserted in column and row order. They are written as inline strings that keep the cell's `s` style. The rest of the sheet XML is not re-serialised, so `mc:Ignorable` prefixes, `extLst`, data validations and shapes survive.
  - Formula cells are never overwritten; they are reported as `skipped`.
  - The patched sheet is re-checked by a strict XML parse.
  - Golden tests assert that the zip diff is exactly the target sheet part, and that every non-target cell is unchanged.
- **CSV** is rewritten with the original dialect (delimiter), BOM and line endings.
- **DOCX export** arrives with DOCX intake (Phase 4).

## Confidence (v1 implemented in P2.3: `raas_core.answering.confidence`)
- **v1 (heuristic, uncalibrated).** A logistic over:
  - bias −4
  - rerank top score ×2 (neutral 0.5 without a reranker)
  - citation validity ×3
  - judge support ratio ×3.5
  - abstained −3
  - SOC 2 exception −1.5
  - expired source −1
  - contradiction −2

  A grounded, fully cited answer scores about 0.97; partial support about 0.85; an abstention about 0.
- **Hard rules** route to review whatever the score: `insufficient_evidence`, `invalid_citation`, `uncited`, `soc2_exception`, `expired_source`, `contradiction`, `unsupported_short_value`. Below the tenant threshold adds `low_confidence`.
- **Later signals:** library equivalence (P2.6) and live-evidence agreement (Phase 3) join the logistic.
- **v2 (calibrated).** Isotonic regression fitted on about 500 reviewed answers (approved-unchanged vs edited). ECE is tracked.
- **Defaults until v2 ships:**
  - Threshold 0.90. It is a routing knob, not a probability.
  - Auto-approve off.
  - Human sign-off required before export.

## Skills (implemented in P2.6: `raas_core.skills`, `skills/`)
Format (Agent Skills):
```
skills/<name>/SKILL.md      # frontmatter: name, description, metadata {topic, keywords, templates}; body = playbook
skills/<name>/references/   # control mappings (e.g. SOC 2 CC6.x → question patterns)
skills/<name>/schemas/      # answer validation JSON Schemas
skills/<name>/scripts/      # deterministic helpers (workbook skills)
```
- **Loading.** Packs are read from `RAAS_SKILLS_DIR` (the backend image copies `skills/` to `/app/skills`), else from the source checkout. A malformed pack fails loudly: there is a test that parses every pack in the repo.
- **Selection (v1, deterministic).** `select_skills` picks at most two skills for a question:
  - Whole-word keyword and phrase hits over the section and question text.
  - A template match always routes, so a CAIQ v4 questionnaire always gets the `caiq` skill.
  - This is cheap, explainable and testable. A `fast`-model classifier over the descriptions replaces it once the evals show keyword routing missing questions.
- **Use.** The selected bodies are added to the drafter's guidance, wrapped in `<skill name="…">`. The first skill's `topic` becomes the question's topic, and that routes its review task to the topic owner's group (`topic_owners`).
  - Skill bodies are instructions, never facts. Every claim still needs a cited passage.
  - The skills used are recorded in the answer's provenance.
- **Caching.** The prefix order is system → skill body → tool definitions → question, which keeps the prompt cache hot.
- **Shipped skills:**
  - soc2, iso27001, caiq, gdpr-privacy (Phase 2)
  - hipaa, pci-dss, ai-governance (Phase 4)
  - spreadsheet-structure, docx-structure (Flue, Phase 4)

## Answer library (implemented in P2.6: `raas_core.library`, `/api/v1/library/answers`)
- **Write-back.** Approving or editing an answer upserts a `library_answers` entry.
  - The entry is keyed by sha256 of the normalised question plus answer format, the same key that clusters duplicates within a run.
  - Abstentions are not written back.
  - Re-approving identical text keeps the version; changed text bumps it.
  - The tenant setting `library_writeback: false` turns write-back off.
- **ACL inheritance.**
  - Classification is the highest classification among the cited documents.
  - Groups are the intersection of their ACLs, with `all` treated as neutral. Disjoint groups give an empty list, which no run scope matches.
  - An answer without sources takes the questionnaire's disclosure level, with groups `all`.
  - So a reused answer can only reach a questionnaire that could have read every source behind it.
- **Reuse.** Before the graph runs, `claim` looks up an exact-key entry that is `active` and readable by the run's disclosure scope. A match is reused without any model call:
  - The answer is written with `source="library"`.
  - Its confidence comes from the verification signals of an approved answer.
  - Its provenance records `library_id` and `library_version`.
  - The tenant setting `library_reuse: false` turns reuse off.
- **Freshness.** Every source chunk must still be current: same document version, document still indexed, not expired. Otherwise the entry is marked `stale` and the question is drafted afresh. A reviewer rejecting a reused answer also marks its entry stale.
- **API.**
  - `GET /api/v1/library/answers` and `GET /api/v1/library/answers/{id}` are filtered by the viewer's scope, the same as `/search`. The list takes `q`, `status`, `topic` and paging.
  - `DELETE` archives an entry (admin or knowledge manager only, audited). Entries are never hard-deleted.
- **Later:** near-duplicate reuse (embedding similarity ≥ 0.85, then a `fast` equivalence check tuned to ≥ 0.98 precision), and nightly re-validation through the Batches API.

## LLM usage notes (Claude)
- **`claude-opus-5-5`:**
  - Thinking cannot be disabled; effort defaults to `medium`, so set it explicitly per alias.
  - Forced `tool_choice` and assistant prefill are not supported.
- **Structured output:** use `output_config.format` / `messages.parse()`. The native Citations API is incompatible with it, so citations stay our own chunk-ID + quote format.
- **Refusals:** handle `stop_reason == "refusal"` via server-side `fallbacks`, or middleware on Foundry. Monitor the refusal rate.
- **Batches API:** used for nightly library re-validation, at 50 % of the cost.
