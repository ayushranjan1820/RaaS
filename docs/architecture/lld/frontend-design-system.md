# LLD — Frontend & Design System

## Direction
The design language is corporate-editorial, light-first, inspired by the polish of large professional-services sites such as pwc.in. We take the **design language only**: no third-party logos, names, imagery or licensed typefaces.

The product ships as **RaaS** with an original wordmark and mark. All brand values live in one **theme pack**, so a licensed brand can be dropped in without touching any components.

## Theme pack
| File | Purpose |
|---|---|
| `apps/web/src/theme/brand.tsx` | Product name, tagline, description, `BrandMark` and `BrandLogo` components |
| `apps/web/src/theme/tokens.css` | Tailwind v4 `@theme` block: colour, type, radius, motion and chart series. Every token is also a utility (e.g. `bg-ember-600`), so no `tailwind.config` file exists |

### Colour
| Token | Value | Use |
|---|---|---|
| `--ember-600` (primary) | `#C2410C` | Buttons, accent bars, links (5.2:1 on white) |
| `--ember-700` | `#9A3412` | Hover / pressed |
| `--rose-700` | `#BE123C` | Danger, rejected |
| `--amber-600` | `#D97706` | Warning, needs review |
| `--gold-500` | `#F59E0B` | Highlights, charts |
| `--charcoal-900` / `--charcoal-800` | `#1F1F1F` / `#2D2D2D` | Text, footer, approved |
| `--slate-700` | `#464646` | Secondary text |
| `--grey-500` | `#7D7D7D` | Muted text |
| `--line` | `#DEDEDE` | Borders, dividers |
| `--surface` | `#F5F5F5` | Page sections |
| `--success-700` | `#15803D` | Ready, success |
| `--info-700` | `#1D4ED8` | Info, live evidence |

### Typography
All fonts are self-hosted from npm `@fontsource`: no runtime Google fetch, and builds work offline.

| Role | Font | Notes |
|---|---|---|
| Headings | **Source Serif 4** (OFL) | Weight 600 |
| Body and UI | **Inter** (OFL) | |
| Data (IDs, cell refs, scores) | **JetBrains Mono** (OFL) | |

Scale (size / line height):

| Style | Size |
|---|---|
| display | 56 / 64 |
| h1 | 40 / 48 |
| h2 | 32 / 40 |
| h3 | 24 / 32 |
| body | 16 / 24 |
| small | 14 / 20 |
| caption | 12 / 16 |

**Eyebrow labels:** uppercase sans, `0.08em` tracking, 12–13 px, ember colour.

### Shape, space, motion
- **Radius:** 2 px, so controls are square-cornered.
- **Spacing:** 8-pt grid. Section padding is 48–64 px on marketing pages and 24–32 px in the app.
- **Borders:** 1 px borders instead of heavy shadows. Accent bars: 3 px.
- **Motion:** 150–200 ms ease-out; respects `prefers-reduced-motion`.

## Components (Radix primitives + cva, shadcn-style, `src/components/ui`)
- **Button:** `primary` (solid ember), `secondary` (charcoal outline), `ghost`, `link` (with →). Square corners and an ember focus ring.
- **Card:** flat with a 1 px border. An accent top bar appears on hover. Layout: eyebrow, serif title, then a meta row.
- **Badge / StatusPill:** `drafting` (grey, pulsing), `verifying` (info), `ready` (green), `needs_review` (amber), `approved` (charcoal), `rejected` (rose).
- **ConfidenceMeter:** a bar plus a mono percentage. It is coloured relative to the tenant threshold.
- **CitationChip:** for example `[3] SOC 2 · CC6.1 · p.42`. It opens the source pane.
- **EvidenceBadge:** shows the live-check connector and when the check ran.
- **App shell:**
  - Sticky white header with a 3 px ember bar on top, logo, ⌘K search, notifications and user menu.
  - Collapsible nav rail with an ember left bar on the active item.
  - PageHeader: eyebrow, serif title, description and actions.
- **Marketing:**
  - Full-bleed hero with a serif headline and an accent underline.
  - Geometric illustrations in the brand palette.
  - Insight card grid.
  - Dark charcoal footer.

## App structure
```
src/app/(marketing)/page.tsx          landing
src/app/(marketing)/login/page.tsx    login (Keycloak via Auth.js in Phase 0b; mock in Phase 0a)
src/app/(app)/dashboard               KPIs, active questionnaires, review load
src/app/(app)/library/documents       knowledge sources (classification, ACL, status)
src/app/(app)/library/answers         approved answer library
src/app/(app)/playground              retrieval playground: POST /search + passage viewer (GET /chunks/{id})
src/app/(app)/questionnaires          list + [id] review grid with source pane
src/app/(app)/review                  my review queue
src/app/(app)/connectors              live-system connectors
src/app/(app)/settings                workspace, thresholds, model policy
src/app/api/v1/[...path]/route.ts     BFF: mock fixtures (RAAS_API_MODE=mock) or proxy to FastAPI (live)
```

## Data layer
- `src/lib/api/types.ts`: typed domain models, later generated from OpenAPI.
- `src/lib/api/client.ts`: server-side data access. In `mock` mode it serves typed fixtures; in `live` mode it calls the FastAPI service with the session's access token.
- Client mutations (upload, edit access, delete, search, approve) go through the BFF route handler `src/app/api/v1/[...path]/route.ts`. It serves the in-memory mock backend (`RAAS_API_MODE=mock`) or proxies to FastAPI with the server-held token (`live`).
- **Live resources.** `src/lib/api/live-resources.ts` lists the API resources FastAPI serves today: `me`, `tenant`, `groups`, `documents`, `search`, `chunks`. In live mode only those are proxied; everything else (questionnaires, review, library answers, connectors, analytics) keeps coming from the mock backend until its phase ships, and `DemoNote` says so on those pages. Add a resource to the list when its router lands.
- **Wire format.** `src/lib/api/wire.ts` holds the API's snake_case payload types and the mappers into the UI types. The BFF relays API payloads unchanged, and the mock knowledge backend (`mock-knowledge.ts`) emits the same shapes, so both modes run the same mappers. The mock mirrors the API's rules: curator vs group visibility, the questionnaire-preview narrowing, duplicate and file-type checks, and a time-based scan → parse → index pipeline.
- **Proxy.** Request bodies are streamed to the API (`duplex: "half"`), so uploads up to the API's 100 MB limit never buffer in the BFF. Hop-by-hop, framing (`content-encoding`, `content-length`) and `set-cookie` headers are dropped from upstream responses.
- **Polling.** The documents page calls `router.refresh()` every 2.5 s while any document is uploading, scanning, parsing, indexing or deleting. It stops after 5 minutes without a status change. SSE replaces this in Phase 2.
- Sessions: Phase 0 uses a signed dev cookie (`src/lib/session.ts`, demo personas). Phase 0b swaps the issuer for Auth.js + Keycloak behind the same `getSession()` interface. `src/middleware.ts` protects app routes and the BFF.

## Quality
- **Storybook:** catalogs the components (planned; not yet installed).
- **Vitest + Testing Library:** unit tests.
- **Playwright:** smoke and visual snapshots of key screens.
- **Accessibility:** axe checks in Playwright, targeting WCAG 2.2 AA.
