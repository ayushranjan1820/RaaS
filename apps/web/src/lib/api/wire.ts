/**
 * Wire formats of the FastAPI knowledge endpoints (snake_case, as in apps/api/.../routers) and the
 * mappers into the UI's domain types. The BFF passes these payloads through unchanged in live mode
 * and the mock backend emits the same shapes, so the mappers run (and are tested) in both modes.
 */
import type {
  ChunkKind,
  Classification,
  DocumentKind,
  DocumentStatus,
  KnowledgeDocument,
  Passage,
  SearchHit,
  SearchResponse,
  WorkspaceGroup,
} from "./types";

export interface DocumentWire {
  id: string;
  title: string;
  kind: DocumentKind;
  filename: string;
  mime: string;
  size_bytes: number;
  sha256: string;
  classification: Classification;
  status: DocumentStatus;
  version: number;
  valid_until: string | null;
  page_count: number | null;
  chunk_count: number;
  error: string | null;
  acl_groups: string[];
  created_by: string | null;
  created_at: string;
  updated_at: string;
  /** Mock-only display extensions (not part of the API contract). */
  created_by_name?: string;
  note?: string;
}

export interface DocumentPageWire {
  items: DocumentWire[];
  next_cursor: string | null;
}

export interface GroupWire {
  name: string;
  member_count: number;
}

export interface ChunkWire {
  chunk_id: string;
  document_id: string;
  document_title: string;
  document_kind: DocumentKind;
  doc_version: number;
  ordinal: number;
  kind: ChunkKind;
  text: string;
  heading_path: string[];
  page_start: number | null;
  page_end: number | null;
  control_id: string | null;
  tsc_refs: string[];
  exception_noted: boolean;
  classification: Classification;
  valid_until: string | null;
  expired: boolean;
}

export interface SearchHitWire extends ChunkWire {
  score: number;
  rerank_score: number | null;
}

export interface SearchOutWire {
  query: string;
  results: SearchHitWire[];
  reranked: boolean;
  candidates: number;
  took_ms: number;
}

/** Request body of POST /search. */
export interface SearchInWire {
  query: string;
  limit?: number;
  max_classification?: Classification | null;
  external?: boolean;
  document_ids?: string[] | null;
  kinds?: ChunkKind[] | null;
}

export function toKnowledgeDocument(w: DocumentWire): KnowledgeDocument {
  return {
    id: w.id,
    title: w.title,
    kind: w.kind,
    classification: w.classification,
    status: w.status,
    version: w.version,
    pages: w.page_count ?? 0,
    chunks: w.chunk_count,
    aclGroups: w.acl_groups,
    updatedAt: w.updated_at,
    filename: w.filename,
    sizeBytes: w.size_bytes,
    ...(w.created_by_name ? { owner: w.created_by_name } : {}),
    ...(w.valid_until ? { validUntil: w.valid_until } : {}),
    ...(w.note ? { note: w.note } : {}),
    ...(w.error ? { error: w.error } : {}),
  };
}

export const toGroup = (w: GroupWire): WorkspaceGroup => ({ name: w.name, memberCount: w.member_count });

export function toPassage(w: ChunkWire): Passage {
  return {
    chunkId: w.chunk_id,
    documentId: w.document_id,
    documentTitle: w.document_title,
    documentKind: w.document_kind,
    docVersion: w.doc_version,
    ordinal: w.ordinal,
    kind: w.kind,
    text: w.text,
    headingPath: w.heading_path,
    pageStart: w.page_start,
    pageEnd: w.page_end,
    controlId: w.control_id,
    tscRefs: w.tsc_refs,
    exceptionNoted: w.exception_noted,
    classification: w.classification,
    validUntil: w.valid_until,
    expired: w.expired,
  };
}

export const toSearchHit = (w: SearchHitWire): SearchHit => ({
  ...toPassage(w),
  score: w.score,
  rerankScore: w.rerank_score,
});

export const toSearchResponse = (w: SearchOutWire): SearchResponse => ({
  query: w.query,
  results: w.results.map(toSearchHit),
  reranked: w.reranked,
  candidates: w.candidates,
  tookMs: w.took_ms,
});

/** Human-readable message from an RFC 7807 problem body (FastAPI validation errors included). */
export async function problemMessage(res: Response, fallback: string): Promise<string> {
  const body = (await res.json().catch(() => null)) as
    | { detail?: unknown; title?: unknown }
    | null;
  if (body && typeof body.detail === "string" && body.detail) return body.detail;
  if (body && Array.isArray(body.detail)) {
    const first = body.detail[0] as { msg?: unknown; loc?: unknown } | undefined;
    if (first && typeof first.msg === "string") {
      const field = Array.isArray(first.loc) ? first.loc.at(-1) : undefined;
      return typeof field === "string" ? `${field}: ${first.msg}` : first.msg;
    }
  }
  if (body && typeof body.title === "string" && body.title) return body.title;
  return fallback;
}
