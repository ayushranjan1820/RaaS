/**
 * In-memory knowledge backend for RAAS_API_MODE=mock. It speaks the FastAPI wire format
 * (see wire.ts) and mirrors the API's rules: curators see every document, other roles see documents
 * shared with "all" or one of their groups; search only returns indexed documents and, for an
 * external preview, only tenant-disclosable groups and unexpired sources.
 *
 * Ingestion is simulated by elapsed time (scanning → parsing → indexing → indexed in ~3 s). Text and
 * Markdown uploads are split into searchable passages; PDF/DOCX text extraction is not simulated.
 */
import { createHash, randomUUID } from "node:crypto";
import { FIXTURE_PASSAGES, type FixturePassage } from "./fixture-passages";
import { DEMO_USERS, DOCUMENTS, SETTINGS } from "./fixtures";
import type { Classification, DocumentKind, DocumentStatus, Role } from "./types";
import type { ChunkWire, DocumentWire, GroupWire, SearchHitWire, SearchInWire, SearchOutWire } from "./wire";

export const CLASSIFICATION_ORDER: readonly Classification[] = ["public", "nda", "internal", "restricted"];
const rank = (c: Classification) => CLASSIFICATION_ORDER.indexOf(c);

export const ALLOWED_UPLOADS: Record<string, string> = {
  ".pdf": "application/pdf",
  ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  ".md": "text/markdown",
  ".txt": "text/plain",
};
export const MAX_UPLOAD_BYTES = 100 * 1024 * 1024;

/** Simulated pipeline: milliseconds after upload at which each stage ends. */
const STAGES: { status: DocumentStatus; until: number }[] = [
  { status: "scanning", until: 1000 },
  { status: "parsing", until: 2000 },
  { status: "indexing", until: 3000 },
];
const DELETE_MS = 1500;

export const MOCK_GROUPS: GroupWire[] = [
  { name: "all", member_count: 5 },
  { name: "security", member_count: 3 },
  { name: "sales-engineering", member_count: 2 },
  { name: "platform", member_count: 2 },
  { name: "people-ops", member_count: 1 },
  { name: "legal", member_count: 1 },
];

/** Group membership of the demo users (curators see everything regardless). */
const MEMBER_GROUPS: Record<string, string[]> = {
  "u-priya": ["all", "security"],
  "u-daniel": ["all", "sales-engineering"],
  "u-mei": ["all", "security", "legal"],
};

export interface Viewer {
  id: string;
  role: Role;
}

export class MockProblem extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

interface MockDocument extends DocumentWire {
  /** Epoch ms the simulated pipeline started; absent for fixture documents (static status). */
  startedAt?: number;
  deletingSince?: number;
  passages: FixturePassage[];
}

interface KnowledgeStore {
  documents: MockDocument[];
}

const globalForStore = globalThis as unknown as { __raasMockKnowledge?: KnowledgeStore };

function fixtureDocuments(): MockDocument[] {
  return DOCUMENTS.map((d) => ({
    id: d.id,
    title: d.title,
    kind: d.kind,
    filename: `${d.id.replace(/^doc-/, "")}.pdf`,
    mime: "application/pdf",
    size_bytes: Math.max(1, d.pages) * 48_000,
    sha256: createHash("sha256").update(d.id).digest("hex"),
    classification: d.classification,
    status: d.status,
    version: d.version,
    valid_until: d.validUntil ?? null,
    page_count: d.pages > 0 ? d.pages : null,
    chunk_count: d.chunks,
    error: d.error ?? null,
    acl_groups: [...d.aclGroups],
    created_by: null,
    created_at: d.updatedAt,
    updated_at: d.updatedAt,
    ...(d.owner ? { created_by_name: d.owner } : {}),
    ...(d.note ? { note: d.note } : {}),
    passages: FIXTURE_PASSAGES.filter((p) => p.documentId === d.id),
  }));
}

function store(): KnowledgeStore {
  globalForStore.__raasMockKnowledge ??= { documents: fixtureDocuments() };
  return globalForStore.__raasMockKnowledge;
}

/** Reset to fixtures (tests). */
export function resetMockKnowledge(): void {
  globalForStore.__raasMockKnowledge = undefined;
}

const isCurator = (role: Role) => role === "admin" || role === "knowledge_manager";

function canSee(viewer: Viewer, doc: DocumentWire): boolean {
  if (isCurator(viewer.role)) return true;
  const groups = MEMBER_GROUPS[viewer.id] ?? ["all"];
  return doc.acl_groups.some((g) => g === "all" || groups.includes(g));
}

/** Advance simulated ingestion and purge finished deletions. */
function tick(now = Date.now()): MockDocument[] {
  const s = store();
  s.documents = s.documents.filter((d) => !(d.deletingSince !== undefined && now - d.deletingSince >= DELETE_MS));
  for (const d of s.documents) {
    if (d.startedAt === undefined || d.deletingSince !== undefined) continue;
    if (["indexed", "failed", "quarantined", "superseded"].includes(d.status)) continue;
    const elapsed = now - d.startedAt;
    const stage = STAGES.find((st) => elapsed < st.until);
    let next: DocumentStatus = stage ? stage.status : "indexed";
    if (next !== "scanning" && /eicar/i.test(d.filename)) {
      next = "quarantined";
      d.error = "Malware scan flagged this file. It was not indexed.";
    }
    if (next !== d.status) {
      d.status = next;
      d.updated_at = new Date(now).toISOString();
      if (next === "indexed") d.chunk_count = d.passages.length || Math.max(1, Math.ceil(d.size_bytes / 4000));
    }
  }
  return s.documents;
}

const INTERNAL_FIELDS = ["startedAt", "deletingSince", "passages"] as const;

function publicDoc(d: MockDocument): DocumentWire {
  const wire: Partial<MockDocument> = structuredClone(d);
  for (const key of INTERNAL_FIELDS) delete wire[key];
  return wire as DocumentWire;
}

function findVisible(viewer: Viewer, id: string): MockDocument {
  const doc = tick().find((d) => d.id === id);
  if (!doc || !canSee(viewer, doc)) throw new MockProblem(404, "Document not found");
  return doc;
}

function requireCurator(viewer: Viewer): void {
  if (!isCurator(viewer.role)) {
    throw new MockProblem(403, "Only knowledge managers and admins can change documents.");
  }
}

function checkGroups(groups: string[]): string[] {
  const unique = [...new Set(groups.map((g) => g.trim()).filter(Boolean))];
  if (unique.length === 0) throw new MockProblem(422, "acl_groups: Choose at least one access group.");
  const known = new Set(MOCK_GROUPS.map((g) => g.name));
  const missing = unique.filter((g) => !known.has(g));
  if (missing.length) throw new MockProblem(422, `Unknown groups: ${missing.join(", ")}`);
  return unique;
}

/** Split Markdown/plain text into heading-aware passages (a toy version of the worker's chunker). */
export function splitPassages(documentId: string, text: string): FixturePassage[] {
  const passages: FixturePassage[] = [];
  const headings: string[] = [];
  for (const block of text.replace(/\r\n/g, "\n").split(/\n\s*\n/)) {
    const trimmed = block.trim();
    if (!trimmed) continue;
    const heading = /^(#{1,6})\s+(.+)$/.exec(trimmed);
    if (heading && !trimmed.includes("\n")) {
      const level = heading[1]!.length;
      headings.splice(level - 1, headings.length, heading[2]!.trim());
      continue;
    }
    passages.push({
      chunkId: `chk-${documentId}-${passages.length}`,
      documentId,
      ordinal: passages.length,
      kind: trimmed.includes("|") ? "table" : "text",
      headingPath: [...headings],
      pageStart: null,
      pageEnd: null,
      text: trimmed.replace(/\s+\n/g, "\n"),
    });
  }
  return passages;
}

const today = () => new Date().toISOString().slice(0, 10);

function chunkWire(doc: MockDocument, p: FixturePassage): ChunkWire {
  return {
    chunk_id: p.chunkId,
    document_id: doc.id,
    document_title: doc.title,
    document_kind: doc.kind,
    doc_version: doc.version,
    ordinal: p.ordinal,
    kind: p.kind,
    text: p.text,
    heading_path: p.headingPath,
    page_start: p.pageStart,
    page_end: p.pageEnd,
    control_id: p.controlId ?? null,
    tsc_refs: p.tscRefs ?? [],
    exception_noted: p.exceptionNoted ?? false,
    classification: doc.classification,
    valid_until: doc.valid_until,
    expired: doc.valid_until !== null && doc.valid_until < today(),
  };
}

const tokenize = (s: string) =>
  s
    .toLowerCase()
    .normalize("NFKC")
    .split(/[^\p{L}\p{N}.]+/u)
    .map((t) => t.replace(/^\.+|\.+$/g, ""))
    .filter((t) => t.length > 1);

export const mockKnowledge = {
  groups: (): GroupWire[] => structuredClone(MOCK_GROUPS),

  list(viewer: Viewer): DocumentWire[] {
    return tick()
      .filter((d) => canSee(viewer, d))
      .sort((a, b) => b.updated_at.localeCompare(a.updated_at))
      .map(publicDoc);
  },

  get: (viewer: Viewer, id: string): DocumentWire => publicDoc(findVisible(viewer, id)),

  upload(
    viewer: Viewer,
    input: {
      filename: string;
      bytes: Uint8Array;
      title?: string;
      kind: DocumentKind;
      classification: Classification;
      aclGroups: string[];
      validUntil?: string | null;
    },
  ): DocumentWire {
    requireCurator(viewer);
    const filename = input.filename.split(/[\\/]/).pop() ?? "";
    if (!filename) throw new MockProblem(422, "The upload has no file name");
    const ext = filename.includes(".") ? filename.slice(filename.lastIndexOf(".")).toLowerCase() : "";
    const mime = ALLOWED_UPLOADS[ext];
    if (!mime) throw new MockProblem(415, "Upload a PDF, DOCX, Markdown or plain-text file.");
    if (input.bytes.byteLength === 0) throw new MockProblem(422, "The file is empty");
    if (input.bytes.byteLength > MAX_UPLOAD_BYTES) throw new MockProblem(413, "Files may be at most 100 MB");
    const groups = checkGroups(input.aclGroups);
    const sha256 = createHash("sha256").update(input.bytes).digest("hex");
    const blocking = ["superseded", "deleting", "failed", "quarantined"];
    if (tick().some((d) => d.sha256 === sha256 && !blocking.includes(d.status))) {
      throw new MockProblem(409, "This file has already been uploaded");
    }
    const id = randomUUID();
    const now = new Date().toISOString();
    const text = mime.startsWith("text/") ? new TextDecoder().decode(input.bytes) : "";
    const owner = DEMO_USERS.find((u) => u.id === viewer.id)?.name;
    const doc: MockDocument = {
      id,
      title: input.title?.trim() || filename.replace(/\.[^.]+$/, ""),
      kind: input.kind,
      filename,
      mime,
      size_bytes: input.bytes.byteLength,
      sha256,
      classification: input.classification,
      status: "uploaded",
      version: 1,
      valid_until: input.validUntil || null,
      page_count: null,
      chunk_count: 0,
      error: null,
      acl_groups: groups,
      created_by: viewer.id,
      created_at: now,
      updated_at: now,
      ...(owner ? { created_by_name: owner } : {}),
      startedAt: Date.now(),
      passages: text ? splitPassages(id, text) : [],
    };
    store().documents.unshift(doc);
    return publicDoc(doc);
  },

  patch(
    viewer: Viewer,
    id: string,
    body: {
      title?: string;
      kind?: DocumentKind;
      classification?: Classification;
      acl_groups?: string[];
      valid_until?: string | null;
    },
  ): DocumentWire {
    requireCurator(viewer);
    const doc = findVisible(viewer, id);
    if (doc.status === "deleting") throw new MockProblem(409, "This document is being deleted");
    if (body.title !== undefined) doc.title = body.title;
    if (body.kind !== undefined) doc.kind = body.kind;
    if (body.classification !== undefined) doc.classification = body.classification;
    if (body.acl_groups !== undefined) doc.acl_groups = checkGroups(body.acl_groups);
    if (body.valid_until !== undefined) doc.valid_until = body.valid_until;
    doc.updated_at = new Date().toISOString();
    return publicDoc(doc);
  },

  remove(viewer: Viewer, id: string): void {
    requireCurator(viewer);
    const doc = findVisible(viewer, id);
    if (doc.deletingSince === undefined) {
      doc.deletingSince = Date.now();
      doc.status = "deleting";
      doc.updated_at = new Date().toISOString();
    }
  },

  chunk(viewer: Viewer, chunkId: string): ChunkWire {
    for (const doc of tick()) {
      const p = doc.passages.find((x) => x.chunkId === chunkId);
      if (p && canSee(viewer, doc) && doc.status !== "deleting") return chunkWire(doc, p);
    }
    throw new MockProblem(404, "Passage not found");
  },

  /** Keyword search with an IDF-weighted overlap score; good enough to exercise the playground. */
  search(viewer: Viewer, input: SearchInWire): SearchOutWire {
    const started = performance.now();
    const limit = Math.min(Math.max(input.limit ?? 8, 1), 20);
    const terms = [...new Set(tokenize(input.query))];
    const disclosable = new Set(SETTINGS.disclosableGroups);
    const max = input.max_classification ? rank(input.max_classification) : CLASSIFICATION_ORDER.length;

    const candidates = tick()
      .filter((d) => d.status === "indexed" && canSee(viewer, d))
      .filter((d) => rank(d.classification) <= max)
      .filter((d) => !input.external || d.acl_groups.some((g) => disclosable.has(g)))
      .filter((d) => !input.document_ids?.length || input.document_ids.includes(d.id))
      .flatMap((d) =>
        d.passages
          .filter((p) => !input.kinds?.length || input.kinds.includes(p.kind))
          .map((p) => chunkWire(d, p)),
      )
      .filter((c) => !(input.external && c.expired));

    const docFreq = new Map<string, number>();
    const tokenized = candidates.map((c) => {
      const tokens = new Set(tokenize([c.text, ...c.heading_path, c.control_id ?? ""].join(" ")));
      for (const t of terms) if (tokens.has(t)) docFreq.set(t, (docFreq.get(t) ?? 0) + 1);
      return tokens;
    });
    const n = Math.max(candidates.length, 1);
    const scored: SearchHitWire[] = candidates
      .map((c, i) => {
        const tokens = tokenized[i]!;
        const raw = terms.reduce((sum, t) => sum + (tokens.has(t) ? Math.log(1 + n / (docFreq.get(t) ?? 1)) : 0), 0);
        return { ...c, score: raw, rerank_score: null };
      })
      .filter((h) => h.score > 0)
      .sort((a, b) => b.score - a.score);
    const top = scored[0]?.score ?? 1;
    return {
      query: input.query,
      results: scored.slice(0, limit).map((h) => ({ ...h, score: Number((h.score / top).toFixed(4)) })),
      reranked: false,
      candidates: scored.length,
      took_ms: Math.round(performance.now() - started),
    };
  },
};
