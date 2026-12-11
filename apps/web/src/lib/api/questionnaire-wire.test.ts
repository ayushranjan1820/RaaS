import { applyEvent } from "@/components/domain/review-workspace";
import {
  type AnswerWire,
  type QuestionWire,
  type ReviewTaskWire,
  taskToQuestion,
  toBreakdown,
  toLibraryAnswer,
  toQuestion,
  toQuestionnaire,
  withAnswerDetail,
} from "./questionnaire-wire";

const YES_NO = { type: "yes_no" as const, allowed_values: ["Yes", "No", "NA"] };

const question: QuestionWire = {
  id: "q1",
  ordinal: 1,
  ref: "CEK-03.1",
  section: "Cryptography",
  text: "Is customer data encrypted at rest?",
  answer_format: YES_NO,
  locator: {},
  topic: "Encryption",
  status: "ready",
  confidence: 0.97,
  answer_version: 1,
  answer: {
    version: 1,
    source: "library",
    short_value: "Yes",
    answer_text: "AES-256.",
    confidence: 0.97,
    flags: ["expired_source", "human_edited"],
    citations: 1,
    valid_citations: 1,
  },
};

describe("questionnaire wire mappers", () => {
  it("maps a questionnaire and folds totals into the grid's buckets", () => {
    const q = toQuestionnaire({
      id: "qn",
      name: "Globex CAIQ",
      customer: "Globex",
      deal_ref: null,
      due_date: null,
      disclosure_level: "nda",
      format: "xlsx",
      filename: "caiq.xlsx",
      size_bytes: 1,
      status: "in_review",
      template: "caiq_v4",
      structure_confirmed: true,
      question_count: 10,
      totals: { questions: 10, pending: 1, in_progress: 2, ready: 2, needs_review: 1, approved: 2, rejected: 1, skipped: 1, failed: 0 },
      error: null,
      created_by: null,
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    });
    expect(q).toMatchObject({
      framework: "CAIQ v4",
      dueDate: null,
      owner: "caiq.xlsx",
      totals: { questions: 10, ready: 2, needsReview: 2, approved: 3, inProgress: 2 },
    });
  });

  it("maps a question with its answer summary; detail loads lazily", () => {
    const q = toQuestion(question, "qn");
    expect(q).toMatchObject({
      shortValue: "Yes",
      answer: "AES-256.",
      answerVersion: 1,
      detailPending: true,
      source: "library",
      answerFormat: { type: "yes_no", allowedValues: ["Yes", "No", "NA"] },
    });
    // Unknown flags are dropped; a library answer is marked as reuse.
    expect(q.flags).toEqual(["expired_source", "library_reuse"]);
  });

  it("merges the full current answer: citations, breakdown and version", () => {
    const answers: AnswerWire[] = [1, 2].map((version) => ({
      id: `a${version}`,
      version,
      source: "draft",
      short_value: version === 2 ? "No" : "Yes",
      answer_text: `v${version}`,
      citations: [
        { ref: "P1", chunk_id: "c1", document_id: "d1", document_title: "Crypto", locator: "§2 · p.3", quote: "AES-256", valid: true },
      ],
      evidence: [],
      assumptions: [],
      flags: [],
      insufficient_evidence: false,
      confidence: 0.95,
      breakdown: { bias: -4, retrieval: 1, citation_validity: 3, support: 3.5, value: 0.95 },
      provenance: {},
      run_id: null,
      created_at: "2026-12-01T00:00:00Z",
    }));
    const merged = withAnswerDetail(toQuestion(question, "qn"), answers);
    expect(merged.answer).toBe("v2");
    expect(merged.answerVersion).toBe(2);
    expect(merged.detailPending).toBe(false);
    expect(merged.citations[0]).toMatchObject({ chunkId: "c1", documentTitle: "Crypto", context: "", verified: true });
    expect(merged.breakdown).toEqual({ retrieval: 0.5, citations: 1, judge: 1, liveEvidence: null, library: null });
  });

  it("has no breakdown for human answers", () => {
    expect(toBreakdown({}, "human")).toBeNull();
  });

  it("maps a review task to a question with its routing group", () => {
    const task: ReviewTaskWire = {
      id: "t1",
      status: "open",
      reason: ["insufficient_evidence", "low_confidence"],
      group_name: "legal",
      assignee_id: null,
      answer_version: 3,
      created_at: "2026-12-01T00:00:00Z",
      question_id: "q9",
      question_ref: "DSP-10.1",
      question_text: "Do you sign a DPA?",
      question_status: "needs_review",
      answer_format: YES_NO,
      section: null,
      topic: "Privacy",
      questionnaire_id: "qn",
      questionnaire_name: "Globex CAIQ",
      customer: "Globex",
      answer: null,
    };
    expect(taskToQuestion(task)).toMatchObject({
      id: "q9",
      assignee: "legal",
      answerVersion: 3,
      flags: ["insufficient_evidence", "low_confidence"],
      detailPending: false,
      answerFormat: { allowedValues: ["Yes", "No", "NA"] },
    });
  });

  it("maps a library entry", () => {
    const a = toLibraryAnswer({
      id: "l1",
      question: "Q?",
      answer_format: YES_NO,
      short_value: null,
      answer_text: "A.",
      citations: [],
      topic: "Encryption",
      classification: "nda",
      acl_groups: ["all"],
      status: "stale",
      version: 2,
      source_question_id: null,
      approved_by: null,
      approved_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    });
    expect(a).toMatchObject({ shortValue: "", topics: ["Encryption"], version: 2, status: "stale" });
    expect(a.staleReason).toBeTruthy();
  });
});

describe("live grid events", () => {
  const rows = [toQuestion({ ...question, status: "queued", answer: null, answer_version: 0 }, "qn")];

  it("marks a question drafting, then answered with a new version to reload", () => {
    const started = applyEvent(rows, { id: 1, type: "question_started", run_id: "r", payload: { question_id: "q1" }, at: "" });
    expect(started[0]?.status).toBe("drafting");
    const answered = applyEvent(started, {
      id: 2,
      type: "question_answered",
      run_id: "r",
      payload: { question_id: "q1", status: "needs_review", confidence: 0.4, version: 1 },
      at: "",
    });
    expect(answered[0]).toMatchObject({ status: "needs_review", confidence: 0.4, answerVersion: 1, detailPending: true });
  });

  it("records failures and ignores events for other questions", () => {
    const failed = applyEvent(rows, {
      id: 3,
      type: "question_failed",
      run_id: "r",
      payload: { question_id: "q1", error: "Run budget reached" },
      at: "",
    });
    expect(failed[0]).toMatchObject({ status: "failed", error: "Run budget reached" });
    expect(applyEvent(rows, { id: 4, type: "question_started", run_id: null, payload: { question_id: "zz" }, at: "" })).toEqual(rows);
  });
});
