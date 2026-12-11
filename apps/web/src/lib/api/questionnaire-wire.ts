/**
 * Wire formats of the FastAPI questionnaire, run, review, export and library endpoints
 * (apps/api/src/raas_api/routers/{questionnaires,runs,review,exports,library}.py) and mappers into
 * the UI's domain types. Server pages map in live mode; client components map BFF responses.
 */
import type {
  Citation,
  Classification,
  ConfidenceBreakdown,
  LibraryAnswer,
  Question,
  Questionnaire,
  QuestionnaireStatus,
  QuestionStatus,
  ReviewFlag,
} from "./types";

export interface TotalsWire {
  questions: number;
  pending: number;
  in_progress: number;
  ready: number;
  needs_review: number;
  approved: number;
  rejected: number;
  skipped: number;
  failed: number;
}

export interface QuestionnaireWire {
  id: string;
  name: string;
  customer: string;
  deal_ref: string | null;
  due_date: string | null;
  disclosure_level: Classification;
  format: "xlsx" | "csv" | "docx";
  filename: string;
  size_bytes: number;
  status: QuestionnaireStatus;
  template: string | null;
  structure_confirmed: boolean;
  question_count: number;
  totals: TotalsWire;
  error: string | null;
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface AnswerSummaryWire {
  version: number;
  source: "draft" | "library" | "human";
  short_value: string | null;
  answer_text: string;
  confidence: number | null;
  flags: string[];
  citations: number;
  valid_citations: number;
}

export interface AnswerFormatWire {
  type: "yes_no" | "enum" | "free_text";
  allowed_values?: string[];
}

export interface QuestionWire {
  id: string;
  ordinal: number;
  ref: string;
  section: string | null;
  text: string;
  answer_format: AnswerFormatWire;
  locator: Record<string, unknown>;
  topic: string | null;
  status: QuestionStatus;
  confidence: number | null;
  answer_version: number;
  error?: string | null;
  answer?: AnswerSummaryWire | null;
}

export interface CitationWire {
  ref: string;
  chunk_id: string | null;
  document_id: string | null;
  document_title: string | null;
  doc_version?: number | null;
  locator: string | null;
  quote: string;
  valid: boolean;
  reason?: string;
}

export interface AnswerWire {
  id: string;
  version: number;
  source: "draft" | "library" | "human";
  short_value: string | null;
  answer_text: string;
  citations: CitationWire[];
  evidence: unknown[];
  assumptions: string[];
  flags: string[];
  insufficient_evidence: boolean;
  confidence: number | null;
  breakdown: Record<string, number>;
  provenance: Record<string, unknown>;
  run_id: string | null;
  created_at: string;
}

export interface ReviewTaskWire {
  id: string;
  status: string;
  reason: string[];
  group_name: string | null;
  assignee_id: string | null;
  answer_version: number;
  created_at: string;
  question_id: string;
  question_ref: string;
  question_text: string;
  question_status: QuestionStatus;
  answer_format: AnswerFormatWire;
  section: string | null;
  topic: string | null;
  questionnaire_id: string;
  questionnaire_name: string;
  customer: string;
  answer: AnswerSummaryWire | null;
}

/** Request body of POST /questions/{id}/review. */
export interface ReviewInWire {
  action: "approve" | "edit" | "reject" | "skip";
  expected_version: number;
  note?: string;
  short_value?: string;
  answer_text?: string;
}

export interface ReviewOutWire {
  question_id: string;
  status: QuestionStatus;
  answer_version: number;
  questionnaire_status: QuestionnaireStatus;
}

export interface EstimateWire {
  scope: "unanswered" | "all";
  questions: number;
  unique: number;
  per_question_usd: string;
  estimate_usd: string;
  suggested_budget_usd: string;
  max_budget_usd: string;
  minutes: number;
  policy: string;
}

export interface RunWire {
  id: string;
  questionnaire_id: string;
  status: "running" | "completed" | "cancelled" | "failed";
  total: number;
  completed: number;
  failed: number;
  budget_usd: string;
  estimate_usd: string;
  spent_usd: string;
  policy: string;
  graph_version: string;
  error: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface ExportWire {
  id: string;
  questionnaire_id: string;
  status: "queued" | "running" | "ready" | "failed";
  include_unapproved: boolean;
  filename: string;
  size_bytes: number | null;
  cells_written: number;
  skipped: { ref?: string; reason?: string }[];
  error: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface SheetMappingWire {
  sheet: string;
  header_row: number | null;
  first_row: number;
  last_row: number | null;
  question_col: string;
  id_col: string | null;
  section_col: string | null;
  answer_col: string | null;
  narrative_col: string | null;
  allowed_values: string[] | null;
}

export interface StructureWire {
  template: string;
  confidence: number;
  sheets: SheetMappingWire[];
  notes: string[];
}

export interface SheetSummaryWire {
  name: string;
  hidden: boolean;
  rows: number;
  cols: number;
  truncated: boolean;
  preview: string[][];
}

export interface StructureOutWire {
  status: QuestionnaireStatus;
  confirmed: boolean;
  structure: StructureWire | null;
  sheets: SheetSummaryWire[];
}

export interface MappingResultWire {
  question_count: number;
  preview: QuestionWire[];
}

export interface LibraryAnswerWire {
  id: string;
  question: string;
  answer_format: AnswerFormatWire;
  short_value: string | null;
  answer_text: string;
  citations: CitationWire[];
  topic: string | null;
  classification: Classification;
  acl_groups: string[];
  status: "active" | "stale" | "archived";
  version: number;
  source_question_id: string | null;
  approved_by: string | null;
  approved_at: string;
  updated_at: string;
}

export interface LibraryPageWire {
  items: LibraryAnswerWire[];
  total: number;
}

/** One event from GET /questionnaires/{id}/events (the SSE `data:` line). */
export interface RunEventWire {
  id: number;
  type: string;
  run_id: string | null;
  payload: Record<string, unknown>;
  at: string;
}

const TEMPLATE_LABEL: Record<string, string> = {
  caiq_v4: "CAIQ v4",
  hecvat: "HECVAT",
  sig_like: "SIG-style",
  manual: "Custom",
};

export const templateLabel = (template: string | null | undefined): string =>
  template ? (TEMPLATE_LABEL[template] ?? template) : "Custom";

export function toQuestionnaire(w: QuestionnaireWire): Questionnaire {
  const t = w.totals;
  return {
    id: w.id,
    name: w.name,
    customer: w.customer,
    framework: templateLabel(w.template),
    format: w.format,
    disclosureLevel: w.disclosure_level,
    status: w.status,
    dueDate: w.due_date,
    owner: w.deal_ref ?? w.filename,
    totals: {
      questions: t.questions,
      ready: t.ready,
      needsReview: t.needs_review + t.rejected + t.failed,
      approved: t.approved + t.skipped,
      inProgress: t.in_progress,
    },
    costUsd: 0,
    createdAt: w.created_at,
  };
}

const KNOWN_FLAGS: ReadonlySet<string> = new Set<ReviewFlag>([
  "doc_live_conflict",
  "soc2_exception",
  "insufficient_evidence",
  "policy_ambiguity",
  "library_reuse",
  "invalid_citation",
  "uncited",
  "expired_source",
  "contradiction",
  "unsupported_short_value",
  "low_confidence",
]);

export function toFlags(flags: readonly string[], source?: string): ReviewFlag[] {
  const out = flags.filter((f): f is ReviewFlag => KNOWN_FLAGS.has(f));
  if (source === "library" && !out.includes("library_reuse")) out.push("library_reuse");
  return out;
}

/**
 * Confidence v1 terms are weighted logistic contributions (raas_core.answering.confidence); divide
 * by the weights to show each signal on a 0–1 scale.
 */
const WEIGHTS = { retrieval: 2.0, citation_validity: 3.0, support: 3.5 };

export function toBreakdown(breakdown: Record<string, number>, source: string): ConfidenceBreakdown | null {
  if (!("support" in breakdown)) return null;
  const signal = (key: keyof typeof WEIGHTS) => Math.max(0, Math.min(1, (breakdown[key] ?? 0) / WEIGHTS[key]));
  return {
    retrieval: signal("retrieval"),
    citations: signal("citation_validity"),
    judge: signal("support"),
    liveEvidence: null,
    library: source === "library" ? 1 : null,
  };
}

export function toCitation(c: CitationWire, i: number): Citation {
  return {
    id: c.chunk_id ? `${c.chunk_id}:${i}` : `${c.ref}:${i}`,
    chunkId: c.chunk_id,
    documentId: c.document_id ?? "",
    documentTitle: c.document_title ?? "Unknown source",
    locator: c.locator ?? c.ref,
    quote: c.quote,
    context: "",
    verified: c.valid,
  };
}

export function toQuestion(w: QuestionWire, questionnaireId: string): Question {
  const a = w.answer ?? null;
  return {
    id: w.id,
    questionnaireId,
    ordinal: w.ordinal,
    ref: w.ref,
    section: w.section ?? "",
    topic: w.topic ?? "",
    text: w.text,
    answerFormat: { type: w.answer_format.type, allowedValues: w.answer_format.allowed_values },
    status: w.status,
    shortValue: a?.short_value ?? null,
    answer: a?.answer_text ?? null,
    confidence: w.confidence ?? a?.confidence ?? null,
    breakdown: null,
    citations: [],
    evidence: [],
    flags: a ? toFlags(a.flags, a.source) : [],
    answerVersion: w.answer_version,
    detailPending: a !== null && a.citations > 0,
    ...(a ? { source: a.source } : {}),
    ...(w.error ? { error: w.error } : {}),
  };
}

export function taskToQuestion(t: ReviewTaskWire): Question {
  const a = t.answer;
  const flags = a ? toFlags([...a.flags, ...t.reason], a.source) : toFlags(t.reason);
  return {
    id: t.question_id,
    questionnaireId: t.questionnaire_id,
    ordinal: 0,
    ref: t.question_ref,
    section: t.section ?? "",
    topic: t.topic ?? "",
    text: t.question_text,
    answerFormat: { type: t.answer_format.type, allowedValues: t.answer_format.allowed_values },
    status: t.question_status,
    shortValue: a?.short_value ?? null,
    answer: a?.answer_text ?? null,
    confidence: a?.confidence ?? null,
    breakdown: null,
    citations: [],
    evidence: [],
    flags: [...new Set(flags)],
    answerVersion: t.answer_version,
    detailPending: a !== null,
    ...(t.group_name ? { assignee: t.group_name } : {}),
    ...(a ? { source: a.source } : {}),
  };
}

/** Merge the full current answer (GET /questions/{id}/answers) into a grid question. */
export function withAnswerDetail(q: Question, answers: AnswerWire[]): Question {
  const current = answers.reduce<AnswerWire | null>((best, a) => (!best || a.version > best.version ? a : best), null);
  if (!current) return { ...q, detailPending: false };
  return {
    ...q,
    shortValue: current.short_value,
    answer: current.answer_text,
    confidence: current.confidence ?? q.confidence,
    breakdown: toBreakdown(current.breakdown, current.source),
    citations: current.citations.map(toCitation),
    flags: toFlags(current.flags, current.source),
    source: current.source,
    answerVersion: Math.max(q.answerVersion ?? 0, current.version),
    detailPending: false,
  };
}

export function toLibraryAnswer(w: LibraryAnswerWire): LibraryAnswer {
  return {
    id: w.id,
    question: w.question,
    shortValue: w.short_value ?? "",
    answer: w.answer_text,
    topics: w.topic ? [w.topic] : [],
    frameworks: [],
    classification: w.classification,
    status: w.status,
    version: w.version,
    approvedAt: w.approved_at,
    ...(w.status === "stale" ? { staleReason: "A source document changed or a reviewer rejected a reuse." } : {}),
  };
}

export const money = (usd: string | number): number => (typeof usd === "number" ? usd : Number.parseFloat(usd) || 0);
