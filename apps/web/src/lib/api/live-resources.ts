/**
 * API resources FastAPI serves today. In live mode the BFF proxies these and serves everything else
 * from the mock backend until its phase lands (questionnaires, review and answers: Phase 2;
 * connectors: Phase 3; analytics: Phase 4). Add a resource here when its router ships.
 */
export const LIVE_RESOURCES: ReadonlySet<string> = new Set(["me", "tenant", "groups", "documents", "search", "chunks"]);

export const isLiveResource = (resource: string | undefined): boolean =>
  resource !== undefined && LIVE_RESOURCES.has(resource);
