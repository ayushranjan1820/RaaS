/**
 * Domain types shared by the BFF and UI. In Phase 1 these are generated from the FastAPI OpenAPI
 * schema (openapi-typescript); until then they mirror docs/architecture/lld/data-model.md.
 */

export type Role = "admin" | "knowledge_manager" | "editor" | "reviewer" | "viewer";

export type Classification = "public" | "nda" | "internal" | "restricted";

export interface SessionUser {
  id: string;
  name: string;
  email: string;
  role: Role;
  tenantId: string;
  tenantName: string;
}

/** Mirrors raas_core.models.DOCUMENT_STATUSES. */
export type DocumentStatus =
  | "uploaded"
  | "scanning"
  | "parsing"
  | "indexing"
  | "indexed"
  | "failed"
  | "quarantined"
  | "superseded"
  | "deleting";
/** Mirrors raas_core.models.DOCUMENT_KINDS. */
export type DocumentKind = "soc2_report" | "policy" | "certificate" | "architecture" | "procedure" | "other";

/** Statuses in which the ingestion pipeline is still working; the library page polls while any exist. */
export const PROCESSING_STATUSES: readonly DocumentStatus[] = ["uploaded", "scanning", "parsing", "indexing", "deleting"];

export interface KnowledgeDocument {
  id: string;
  title: string;
  kind: DocumentKind;
  classification: Classification;
  status: DocumentStatus;
  version: number;
  pages: number;
  chunks: number;
  aclGroups: string[];
  owner?: string;
  updatedAt: string;
  validUntil?: string;
  note?: string;
  filename?: string;
  sizeBytes?: number;
  /** Why ingestion failed or the file was quarantined. */
  error?: string;
}

export interface WorkspaceGroup {
  name: string;
  memberCount: number;
}

export type ChunkKind = "text" | "table" | "control_row";

/** A retrieved passage (GET /chunks/{id}); search hits add scores. */
export interface Passage {
  chunkId: string;
  documentId: string;
  documentTitle: string;
  documentKind: DocumentKind;
  docVersion: number;
  ordinal: number;
  kind: ChunkKind;
  text: string;
  headingPath: string[];
  pageStart: number | null;
  pageEnd: number | null;
  controlId: string | null;
  tscRefs: string[];
  exceptionNoted: boolean;
  classification: Classification;
  validUntil: string | null;
  expired: boolean;
}

export interface SearchHit extends Passage {
  score: number;
  rerankScore: number | null;
}

export interface SearchResponse {
  query: string;
  results: SearchHit[];
  reranked: boolean;
  candidates: number;
  tookMs: number;
}

export type LibraryStatus = "active" | "stale" | "archived";

export interface LibraryAnswer {
  id: string;
  question: string;
  shortValue: string;
  answer: string;
  topics: string[];
  frameworks: string[];
  classification: Classification;
  status: LibraryStatus;
  usedCount?: number;
  version?: number;
  approvedBy?: string;
  approvedAt: string;
  staleReason?: string;
}

export type QuestionnaireStatus =
  | "uploaded"
  | "analyzing"
  | "mapping_review"
  | "ready"
  | "queued"
  | "running"
  | "in_review"
  | "completed"
  | "exported"
  | "failed";

export interface Questionnaire {
  id: string;
  name: string;
  customer: string;
  framework: string;
  format: "xlsx" | "docx" | "csv";
  disclosureLevel: Classification;
  status: QuestionnaireStatus;
  dueDate: string | null;
  owner: string;
  totals: {
    questions: number;
    ready: number;
    needsReview: number;
    approved: number;
    inProgress: number;
  };
  costUsd: number;
  createdAt: string;
}

export type QuestionStatus =
  | "pending"
  | "queued"
  | "drafting"
  | "verifying"
  | "ready"
  | "needs_review"
  | "approved"
  | "rejected"
  | "skipped"
  | "failed";

export interface Citation {
  id: string;
  documentId: string;
  documentTitle: string;
  locator: string; // e.g. "§4.2 · p.12" or "CC6.1 · p.42"
  quote: string;
  context: string; // surrounding paragraph, the quote appears verbatim inside it (empty: load via chunkId)
  verified: boolean;
  chunkId?: string | null;
}

export interface Evidence {
  id: string;
  connector: "entra" | "github" | "azure";
  tool: string;
  claim: string;
  value: string;
  checkedAt: string;
  agrees: boolean;
}

export interface ConfidenceBreakdown {
  retrieval: number;
  citations: number;
  judge: number;
  liveEvidence: number | null;
  library: number | null;
}

export type ReviewFlag =
  | "doc_live_conflict"
  | "soc2_exception"
  | "insufficient_evidence"
  | "policy_ambiguity"
  | "library_reuse"
  | "invalid_citation"
  | "uncited"
  | "expired_source"
  | "contradiction"
  | "unsupported_short_value"
  | "low_confidence";

export interface Question {
  id: string;
  questionnaireId: string;
  ordinal: number;
  ref: string; // cell reference or question id from the source file
  section: string;
  topic: string;
  text: string;
  answerFormat: { type: "yes_no" | "enum" | "free_text"; allowedValues?: string[] };
  status: QuestionStatus;
  shortValue: string | null;
  answer: string | null;
  confidence: number | null;
  breakdown: ConfidenceBreakdown | null;
  citations: Citation[];
  evidence: Evidence[];
  flags: ReviewFlag[];
  assignee?: string;
  reviewNote?: string;
  /** Live API only: the answer version reviews must name (optimistic concurrency). */
  answerVersion?: number;
  /** Live API only: citations/breakdown are loaded on demand from GET /questions/{id}/answers. */
  detailPending?: boolean;
  source?: "draft" | "library" | "human";
  error?: string;
}

export type ConnectorStatus = "connected" | "available" | "error" | "coming_soon";

export interface Connector {
  id: string;
  name: string;
  category: "Identity" | "Source control" | "Cloud" | "Collaboration" | "Ticketing";
  description: string;
  status: ConnectorStatus;
  scopes: string[];
  toolsEnabled: number;
  lastCheckedAt?: string;
  callsLast30d?: number;
}

export interface DashboardMetrics {
  hoursSaved30d: number;
  hoursSavedDelta: number;
  acceptanceRate: number;
  acceptanceDelta: number;
  medianTurnaroundDays: number;
  turnaroundBaselineDays: number;
  costPerQuestionnaire: number;
  costDelta: number;
  openReviews: number;
  libraryAnswers: number;
  autoFillTrend: { week: string; rate: number }[];
  completedPerWeek: { week: string; count: number }[];
  reviewLoadByTopic: { topic: string; open: number }[];
  hoursSavedTrend: number[];
}

export interface WorkspaceSettings {
  confidenceThreshold: number;
  requireSignoff: boolean;
  autoApprove: boolean;
  autoApproveAvailable: boolean;
  modelPolicy: "standard" | "azure_only";
  disclosableGroups: string[];
  topicOwners: { topic: string; owner: string }[];
  members: { name: string; email: string; role: Role }[];
}
