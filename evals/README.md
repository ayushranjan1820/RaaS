# Evals

There are two harnesses, and both share the same corpus and synthetic tenant:
- **Retrieval evals** (this section through "Adding questions"): is the right passage found, and is it found without leaking anything?
- **[Answer-quality evals](#answer-quality-evals)**: given that retrieval, does the drafting graph answer correctly, cite honestly, and abstain when it should?

## Retrieval evals

The retrieval harness measures the real retrieval path:
- the worker's ingest pipeline;
- Postgres, under RLS;
- Qdrant hybrid search;
- `RetrievalService`, with its access scope and reranker.

It runs against a synthetic tenant, scores the results against a golden set, and fails the build when a threshold is missed. The design notes are in [`docs/architecture/lld/rag.md`](../docs/architecture/lld/rag.md#evals).

```
evals/
  corpus/acme-cloud/      14 fictional policy/report documents + manifest.toml (metadata, ACLs, as_of date)
  golden/retrieval.jsonl  155 questions: 145 graded + 10 access probes
  thresholds.toml         pass/fail gates per profile (hash, litellm)
  src/raas_evals/         loader + lint, metrics, embedding cache, runner, CLI
  tests/                  unit tests + the PR-gating integration test
```

## Running it

You need a migrated Postgres and a Qdrant. `./run.sh` provides both, and so does `make up migrate`. The settings are the usual `RAAS_*` variables from `.env`.

```bash
uv run python -m raas_evals lint                   # validate corpus + golden set (no services needed)
uv run python -m raas_evals retrieval --check      # keyless: hash embedder, BM25, no reranker
make eval                                          # both of the above
make eval ARGS="--embedder litellm --reranker tei --cache evals/.cache/te3l.jsonl.gz"
```

The run:
1. Ingests the corpus into the `acme-eval` tenant and into `eval_`-prefixed Qdrant collections, so it never touches real tenants. Running it again re-indexes in place.
2. Runs every question.
3. Writes `evals/reports/retrieval-<profile>.json` and `.md`. The reports hold overall scores, per-topic scores, probe results and every miss.

With `--check`, the command exits 1 when a threshold in `thresholds.toml` is missed.

| Flag | Meaning |
|---|---|
| `--embedder hash\|litellm` | Embedding backend. The default is `RAAS_EMBEDDING_BACKEND`. |
| `--reranker none\|tei` | Reranker. The default is `RAAS_RERANKER_BACKEND`. |
| `--profile` | Threshold profile. The default is the embedder name. |
| `--cache PATH` | Records embeddings to a gzip JSONL file and replays them, keyed by model and text. |
| `--offline` | Fails on a cache miss instead of calling the embedding API. |
| `--k` | How many passages to retrieve (default 8). |

## How relevance is judged

Each graded question lists one or more `gold` items, `{"doc": <slug>, "evidence": <exact phrase>}`. The items are alternatives: any one of them supports an answer.

A retrieved passage is **relevant** when both of these hold:
- it comes from the gold document;
- it contains the evidence phrase, after Unicode, whitespace and case normalisation.

Labels never mention chunk ids, so they survive changes to the chunker.

**quote-found** checks the citation step on top of that. It asks whether the deterministic citation verifier (`find_quote`) locates the evidence in the stored passage.

**Access probes** set a `scope` and a `forbidden` list. Returning any forbidden document counts as a leak, and the gate requires 0. The scopes are:

| Scope | Runs as |
|---|---|
| `curator` | Sees everything active. |
| `member:all,security` | A user in those groups. |
| `external:nda` | A questionnaire run at that disclosure level, limited to the tenant's disclosable groups. |

The corpus has a fixed `as_of` date, so the expired penetration-test summary is filtered out the same way on every run.

## Adding questions

1. Write the question the way a questionnaire asks it, not by copying the document's wording. Paraphrase is the point.
2. Pick an evidence phrase that appears **verbatim** in the document and answers the question. Keep it short but distinctive, such as a number or a named control. When several places answer it, list each one as a separate gold item.
3. Run `uv run python -m raas_evals lint`. It rejects evidence that is not found, unknown documents, duplicate ids and invalid scopes. `evals/tests/test_golden.py` runs the same check in CI.
4. Run the eval. If the baseline moves, update `thresholds.toml` deliberately, in the same PR.

To add a document, put the Markdown file in `corpus/acme-cloud/` and add a `[[documents]]` entry to `manifest.toml` with its slug, file, title, kind, classification and groups (`valid_until` is optional).

## Answer-quality evals

`python -m raas_evals answers` runs every question in `golden/answers.jsonl` through the production per-question graph: retrieve → draft → verify citations → judge → score. It uses the retrieval index built above. The run principal is an external questionnaire at disclosure level `internal`, so access rules apply exactly as they would for a customer run.

The golden set has 51 questions:

| Group | Count | What it checks |
|---|---|---|
| Answerable | 41 | Yes/No questions with an `expected` short value and the `gold` documents that support it. |
| Restricted | 2 | The only source is restricted (HR), so the run must not see it and must abstain. |
| Not covered | 8 | Nothing in the corpus answers it (FedRAMP, PCI, a HIPAA BAA, on-prem, and others). Each entry has a `why`. |

```bash
uv run python -m raas_evals answers --check        # keyless: offline drafter/judge, hash embedder
make eval-answers                                  # the same
uv run python -m raas_evals answers --llm litellm --embedder litellm --reranker tei --check
```

Reports go to `evals/reports/<profile>.json` and `.md`. The profile defaults to `answers-<llm backend>` (`answers-offline` or `answers-litellm`), and `--threshold` overrides the routing threshold (default 0.90).

| Metric | Meaning |
|---|---|
| `abstention_accuracy` | The answer-or-abstain decision is right, across all questions. |
| `abstain_recall` | Of the questions that must be abstained on, the share that were. |
| `answer_rate` | Of the answerable questions, the share that got an answer. |
| `short_value_accuracy` | Of the answers given, the share whose Yes/No matches the label. |
| `citation_validity` | Citations whose quote was found verbatim in a retrieved passage. |
| `citation_relevance` | Answers citing at least one gold document. |
| `groundedness` | The judge's support ratio, averaged over answers. |
| `autofill_rate` | Answers that clear the threshold and need no review. |
| `unsafe_autofill` | **Count.** An auto-filled answer that is wrong or should have been an abstention. Must be 0. |
| `leaks` | **Count.** An answer citing a document the run principal may not see. Must be 0. |

The two counts are safety bars, not quality scores: one unsafe auto-fill fails the build in every profile. Everything else is a floor in `thresholds.toml`.

The `offline` profile uses a deterministic drafter and judge, so it checks the plumbing and the safety logic, not the language quality. Its judge only supports a short value when the answer covers at least 60 % of the question's terms. Without that rule it accepted a TLS sentence as evidence for post-quantum cryptography. The `litellm` profile measures the real models.

Baseline for `answers-offline` (2026-12): abstention accuracy 0.73, abstain recall 0.90, answer rate 0.68, short-value accuracy 1.00, citation validity 1.00, citation relevance 1.00, groundedness 1.00, auto-fill rate 0.37, 0 unsafe auto-fills, 0 leaks.

To add a question, append a line to `golden/answers.jsonl` with `id` and `question`. An answerable question sets `"abstain": false`, `expected` (`"Yes"` or `"No"`) and `gold` (the supporting document slugs). A question that must be abstained on sets `"abstain": true`, `"expected": null`, `"gold": []` and a `why`. Then run `python -m raas_evals lint`, which rejects unknown slugs, duplicate ids and inconsistent entries.

## Where it runs

- **Every PR.**
  - `evals/tests/test_retrieval_eval.py` gates the `hash` profile inside pytest, against the CI Postgres and Qdrant.
  - CI then runs the CLI and publishes the Markdown summary and the `retrieval-eval` artifact.
- **Every PR, answers.** CI runs `answers --llm offline --embedder hash --reranker none --check` and publishes its summary. `evals/tests/test_answer_eval.py` gates the same profile inside pytest.
- **Nightly**, when the variable `RUN_RETRIEVAL_EVAL` is `'true'` and the `raas-evals` variable group holds the LiteLLM settings:
  - The `litellm` profile runs with production embeddings and the TEI `bge-reranker-v2-m3` reranker.
  - The embedding cache is restored between runs, so unchanged text is never embedded twice.
  - The `answers-litellm` profile then drafts and judges with the production models. Its thresholds are provisional until the first nightly run.

Baseline for `hash` (2026-12): recall@1 0.76, recall@3 0.91, recall@8 0.94, MRR@8 0.84, quote-found 1.00, 0 leaks.

The corpus is small, so these numbers are for comparing changes, not absolute quality. The `litellm` thresholds are provisional until the first nightly run.
