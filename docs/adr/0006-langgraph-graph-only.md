# ADR-0006: LangGraph for per-question graphs; own LLMClient for model calls

- **Status:** Accepted
- **Date:** 2026-12-10

## Context
Each question runs a multi-step, verifiable pipeline that needs checkpointing and human-in-the-loop pauses.

## Decision
- **Use LangGraph as a state-machine runtime only.**
  - Thread = `question_id`.
  - `PostgresSaver`, with `durability="exit"`.
  - `interrupt()` and `Command(resume=…)` for HITL.
  - State holds IDs only.
- **LLM calls go through `raas_core.llm.LLMClient`,** which uses the native `anthropic` and `openai` SDKs. LangChain chat-model wrappers are not used.
- **HITL safety:**
  - Side effects happen *before* the interrupting node.
  - `review_tasks` is unique on `(question_id, answer_version)`.
  - A resume guard checks the expected version before resuming.
  - `graph_version` is stored in thread metadata; on mismatch, the question is rebuilt from the `answers` row.

## Consequences
- Provider-native features stay available: structured outputs, prompt caching, refusal fallbacks.
- Graphs are plain, testable Python. Recorded LLM fixtures make the tests deterministic.

## Alternatives considered
- Hand-rolled state machine: reinvents checkpointing.
- Vercel AI SDK: TypeScript only.
- Fully agentic loop: less controllable and harder to verify.

## Implementation notes (P2.3)
- **No checkpointer for the answer graph (yet).** The per-question graph (`raas_worker.agent.graph`) is pure computation and runs in one job. Durability comes from Procrastinate: a crashed job re-runs the question from the start, and the claim step resumes a question left in `drafting`. Persisting happens once, in a locked transaction after the graph.
- **Review is not an `interrupt()`.** Routing ends the graph. A human reviews the persisted answer version, and the P2.4 resume guard becomes an optimistic version check on review actions.
- **Why:** we avoid checkpoint migrations across graph versions and a second state store (`langgraph` schema) to purge, at the cost of re-running one question after a crash (about a minute and $0.10).
- **Still open:** `PostgresSaver` stays available for future multi-step flows that must pause mid-graph, for example live verification awaiting an approval (Phase 3).
- **The LangGraph dependency** pulls in `langchain-core` and `langsmith` transitively. Both are unused, and no tracing environment variables are set.
