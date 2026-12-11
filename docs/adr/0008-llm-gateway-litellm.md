# ADR-0008: LiteLLM Proxy for key custody and spend; own LLMClient for policy

- **Status:** Accepted
- **Date:** 2026-12-10

## Context
We use Azure OpenAI, Anthropic Claude and OpenAI, and need per-tenant spend tracking, hard budget caps, fallbacks and data-residency policies.

## Decision
- **LiteLLM Proxy (OSS)** handles:
  - provider key custody
  - per-tenant teams and virtual keys
  - spend logs
  - Azure deployment load-balancing
- **`LLMClient`** (our code) handles:
  - model aliases: `drafter`, `judge`, `fast`, `embed`, `vision`
  - tenant model policy, including Azure-only routing via Foundry
  - cross-provider fallback
  - hard budget reservations in `usage_ledger`
  - refusal handling and OTel GenAI spans
- Claude calls use the `anthropic` SDK through LiteLLM's Anthropic pass-through. OpenAI and Azure calls use the `openai` SDK.

## Implementation notes (Phase 2.1)
- Calls are typed `Task`s that return structured output: Pydantic models compiled to closed JSON Schemas. Claude uses `output_config.format`, and OpenAI uses strict `json_schema`.
- Refusals fall back twice: first server-side on Claude (`fallbacks: "default"`), then client-side to the next route.
- The `offline` backend makes the whole pipeline runnable without keys. It is refused outside local and test environments.
- Details are in `docs/architecture/lld/gateway.md`.

## Consequences
- Pass-through endpoints don't get LiteLLM's router features, which is why fallbacks and caps live in `LLMClient`.
- To verify: which LiteLLM features require the enterprise licence, and that `anthropic-beta` headers are forwarded.

## Alternatives considered
- Direct provider calls: no central key custody or spend view.
- A fully custom gateway: more to build and maintain.
