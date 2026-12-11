/**
 * API resources FastAPI serves today. In live mode the BFF proxies these and serves everything else
 * from the mock backend until its phase lands (connectors: Phase 3; analytics and settings:
 * Phase 4). Add a resource here when its router ships.
 */
export const LIVE_RESOURCES: ReadonlySet<string> = new Set([
  "me",
  "tenant",
  "groups",
  "documents",
  "search",
  "chunks",
  "answer-preview",
  "questionnaires",
  "questions",
  "runs",
  "exports",
  "review-tasks",
  "review-queue",
  "library",
]);

export const isLiveResource = (resource: string | undefined): boolean =>
  resource !== undefined && LIVE_RESOURCES.has(resource);
