/**
 * In-memory mock backend used when RAAS_API_MODE=mock. Mutations live for the lifetime of the
 * server process only — enough to exercise review flows in the UI and in Playwright.
 */
import { CONNECTORS, LIBRARY, METRICS, QUESTIONNAIRES, QUESTIONS, SETTINGS } from "./fixtures";
import type { Question, QuestionStatus } from "./types";

type Store = { questions: Question[] };

const globalForStore = globalThis as unknown as { __raasMockStore?: Store };

function store(): Store {
  globalForStore.__raasMockStore ??= { questions: structuredClone(QUESTIONS) };
  return globalForStore.__raasMockStore;
}

export const mockDb = {
  library: () => LIBRARY,
  connectors: () => CONNECTORS,
  metrics: () => METRICS,
  settings: () => SETTINGS,
  questionnaires: () => QUESTIONNAIRES,
  questionnaire: (id: string) => QUESTIONNAIRES.find((q) => q.id === id) ?? null,
  questions: (questionnaireId: string) => store().questions.filter((q) => q.questionnaireId === questionnaireId),
  reviewQueue: () => store().questions.filter((q) => q.status === "needs_review"),

  /** Apply a reviewer action. Returns the updated question, or null if not found / invalid transition. */
  review(
    questionId: string,
    action: {
      action: "approve" | "edit" | "reject" | "skip";
      expected_version: number;
      note?: string;
      short_value?: string;
      answer_text?: string;
    },
  ): Question | null {
    const question = store().questions.find((q) => q.id === questionId);
    if (!question) return null;
    const reviewable: QuestionStatus[] = ["ready", "needs_review", "approved", "rejected"];
    if (!reviewable.includes(question.status)) return null;
    const version = question.answerVersion ?? 1;
    if (action.expected_version !== version) return null;

    if (action.action === "approve") {
      question.status = "approved";
    } else if (action.action === "reject") {
      question.status = "rejected";
      question.reviewNote = action.note ?? question.reviewNote;
    } else if (action.action === "skip") {
      question.status = "skipped";
    } else {
      question.shortValue = action.short_value ?? question.shortValue;
      question.answer = action.answer_text ?? question.answer;
      question.status = "approved";
      question.answerVersion = version + 1;
    }
    return question;
  },
};
