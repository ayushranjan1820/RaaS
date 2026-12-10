# ADR-0003: Next.js BFF frontend with a corporate-editorial design system

- **Status:** Accepted
- **Date:** 2026-12-10

## Context
Buyers are security, GRC and sales leaders at enterprises, and the UI must look as polished as top professional-services sites. The product owner chose pwc.in as the reference for that look and feel.

## Decision
- Next.js 15 (App Router), React 19, TypeScript, Tailwind CSS.
- Radix primitives with cva-based components (shadcn pattern). TanStack Query and TanStack Table.
- **BFF pattern:** browser → Next.js route handlers → FastAPI. Tokens stay server-side in an httpOnly session. `RAAS_API_MODE=mock` serves typed fixtures, so the UI can be built and reviewed before the backend endpoints exist.
- **Design language** inspired by pwc.in:
  - serif headlines with a sans body
  - a warm accent over charcoal and white
  - square controls and accent bars
- **Brand assets:** an original **RaaS** wordmark and mark, with open-licensed fonts (Source Serif 4, Inter, JetBrains Mono) self-hosted via `@fontsource`. Third-party logos, names, imagery and licensed fonts are not used. All brand values sit in one theme pack (`src/theme`).

## Consequences
- Brand changes are a theme-pack swap.
- Builds work offline: no runtime Google Fonts fetch.

## Alternatives considered
- SPA + direct API calls: tokens end up in browser JavaScript.
- Copying PwC's assets: trademark and licence infringement. Rejected.
