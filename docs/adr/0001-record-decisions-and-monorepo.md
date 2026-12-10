# ADR-0001: Record architecture decisions; single monorepo

- **Status:** Accepted
- **Date:** 2026-12-10

## Context
RaaS spans Python services, a Next.js frontend, a TypeScript Flue agent, Helm charts and Azure DevOps pipelines. Decisions need to be traceable, both for the team and for the auditors who will review our own SOC 2.

## Decision
- Record significant decisions as ADRs in `docs/adr` (this format).
- Keep everything in one monorepo:
  - `apps/*`: deployables
  - `packages/*`: shared code
  - `skills/*`: agent playbooks
  - `deploy/*`: Docker, compose, Helm, Bicep
  - `azure-pipelines/*`: CI/CD
- Python uses a **uv workspace**: one lockfile, `packages/core` shared by `apps/api`, `apps/worker` and `apps/mcp`.
- JavaScript/TypeScript uses a **pnpm workspace**: `apps/web`, `apps/workbook-agent`, `packages/contracts`.
- Contracts shared between Python and TypeScript are JSON Schemas in `packages/contracts`.

## Consequences
- Atomic cross-cutting changes: one PR can change a contract, the API and the UI.
- CI must use path filters to stay fast.

## Alternatives considered
Polyrepo. Rejected: contract drift and slower iteration for a small team.
