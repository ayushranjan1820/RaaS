import type {
  Classification,
  ConnectorStatus,
  DocumentKind,
  DocumentStatus,
  QuestionnaireStatus,
  QuestionStatus,
  ReviewFlag,
  Role,
} from "./api/types";

export const ROLE_LABEL: Record<Role, string> = {
  admin: "Workspace admin",
  knowledge_manager: "Knowledge manager",
  editor: "Editor",
  reviewer: "Reviewer",
  viewer: "Viewer",
};

export const CLASSIFICATION_LABEL: Record<Classification, string> = {
  public: "Public",
  nda: "NDA",
  internal: "Internal",
  restricted: "Restricted",
};

export const DOCUMENT_KIND_LABEL: Record<DocumentKind, string> = {
  soc2_report: "SOC 2 report",
  policy: "Policy",
  certificate: "Certificate",
  architecture: "Architecture",
  procedure: "Procedure",
  other: "Other",
};

export const DOCUMENT_STATUS_LABEL: Record<DocumentStatus, string> = {
  uploaded: "Uploaded",
  scanning: "Scanning",
  parsing: "Parsing",
  indexing: "Indexing",
  indexed: "Indexed",
  failed: "Failed",
  quarantined: "Quarantined",
  superseded: "Superseded",
  deleting: "Deleting",
};

export const QUESTION_STATUS_LABEL: Record<QuestionStatus, string> = {
  pending: "Not started",
  queued: "Queued",
  drafting: "Drafting",
  verifying: "Verifying",
  ready: "Ready",
  needs_review: "Needs review",
  approved: "Approved",
  rejected: "Rejected",
  skipped: "Skipped",
  failed: "Failed",
};

export const QUESTIONNAIRE_STATUS_LABEL: Record<QuestionnaireStatus, string> = {
  uploaded: "Uploaded",
  analyzing: "Analyzing structure",
  mapping_review: "Confirm mapping",
  ready: "Ready to run",
  queued: "Queued",
  running: "Running",
  in_review: "In review",
  completed: "Completed",
  exported: "Exported",
  failed: "Failed",
};

export const FLAG_LABEL: Record<ReviewFlag, { label: string; description: string }> = {
  doc_live_conflict: {
    label: "Document vs live conflict",
    description: "Live evidence from a connected system disagrees with the cited document.",
  },
  soc2_exception: {
    label: "SOC 2 exception",
    description: "The auditor noted an exception for a control this answer relies on.",
  },
  insufficient_evidence: {
    label: "Insufficient evidence",
    description: "No approved source fully supports an answer, so the draft abstains.",
  },
  policy_ambiguity: {
    label: "Policy ambiguity",
    description: "Sources disagree or are vague about scope; an owner should confirm.",
  },
  library_reuse: {
    label: "Library answer reused",
    description: "Adapted from an approved library answer whose sources are still current.",
  },
  invalid_citation: {
    label: "Citation not verified",
    description: "A quoted passage could not be found verbatim in the cited source.",
  },
  uncited: {
    label: "No citation",
    description: "The answer makes claims without citing a source passage.",
  },
  expired_source: {
    label: "Expired source",
    description: "A cited document is past its validity date; check for a newer version.",
  },
  contradiction: {
    label: "Contradiction",
    description: "The judge model found sources that contradict the answer.",
  },
  unsupported_short_value: {
    label: "Short answer not supported",
    description: "The Yes/No value is not clearly grounded in the cited passages.",
  },
  low_confidence: {
    label: "Below the confidence threshold",
    description: "Verification signals are too weak to skip human review.",
  },
};

export const CONNECTOR_STATUS_LABEL: Record<ConnectorStatus, string> = {
  connected: "Connected",
  available: "Available",
  error: "Needs attention",
  coming_soon: "Coming soon",
};
