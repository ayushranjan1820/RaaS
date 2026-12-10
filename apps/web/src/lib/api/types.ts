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

export type DocumentStatus = "uploaded" | "scanning" | "parsing" | "indexed" | "failed" | "superseded";
export type DocumentKind = "soc2_report" | "policy" | "certificate" | "architecture" | "questionnaire" | "procedure";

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
  owner: string;
  updatedAt: string;
  validUntil?: string;
  note?: string;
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
  usedCount: number;
  approvedBy: string;
  approvedAt: string;
  staleReason?: string;
}

export type QuestionnaireStatus =
  | "uploaded"
  | "analyzing"
  | "mapping_review"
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
  dueDate: string;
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
  | "drafting"
  | "verifying"
  | "ready"
  | "needs_review"
  | "approved"
  | "rejected";

export interface Citation {
  id: string;
  documentId: string;
  documentTitle: string;
  locator: string; // e.g. "§4.2 · p.12" or "CC6.1 · p.42"
  quote: string;
  context: string; // surrounding paragraph, the quote appears verbatim inside it
  verified: boolean;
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
  | "library_reuse";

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
