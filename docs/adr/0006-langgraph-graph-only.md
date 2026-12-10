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
