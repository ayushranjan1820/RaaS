# ADR-0012: Flue for sandboxed questionnaire-structure analysis

- **Status:** Accepted, pending the Phase 0 spike (results below)
- **Date:** 2026-12-10

## Context
Customer questionnaires arrive in arbitrary XLSX/DOCX layouts: multi-sheet, merged cells, cross-sheet dropdowns, sections. Detecting where the questions and answer targets are needs agentic judgment over untrusted files. The product owner asked for Flue to be used where it fits best.

## Decision
- **Flue 2.x (TypeScript)** powers `apps/workbook-agent`.
  - It does **analysis only**: `POST /v1/analyze` → `QuestionnaireStructure`, a proposal the user confirms.
  - It uses the `spreadsheet-structure` and `docx-structure` skills, whose scripts run in the sandbox.
- **Stateless and isolated:**
  - Files are passed inline.
  - Egress is limited to LiteLLM.
  - Kata pod sandboxing.
  - No `@flue/postgres`.
- **Export is deterministic Python** (OOXML patch), never agentic.
- **Fallback if Flue is a no-go:** the same skill scripts run from a Python LangGraph graph behind the same contract.

## Spike results
_To be filled in by the Phase 0 spike: model config via LiteLLM, sandbox script execution, HTTP invocation, non-root/read-only operation, OTel._
