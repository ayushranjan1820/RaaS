import "server-only";

/**
 * Server-side data access for React Server Components.
 *  - mock: typed fixtures (default for local UI work and e2e)
 *  - live: FastAPI over HTTP with the session's access token (BFF — tokens never reach the browser)
 */
import { getSession } from "@/lib/session";
import { isLiveResource } from "./live-resources";
import { mockKnowledge } from "./mock-knowledge";
import { mockDb } from "./mock-store";
import type {
  Connector,
  DashboardMetrics,
  KnowledgeDocument,
  LibraryAnswer,
  Question,
  Questionnaire,
  WorkspaceGroup,
  WorkspaceSettings,
} from "./types";
import {
  type LibraryPageWire,
  type QuestionnaireWire,
  type QuestionWire,
  type ReviewTaskWire,
  type StructureOutWire,
  taskToQuestion,
  toLibraryAnswer,
  toQuestion,
  toQuestionnaire,
} from "./questionnaire-wire";
import { type DocumentPageWire, type GroupWire, toGroup, toKnowledgeDocument } from "./wire";

/** Upper bound on documents the library page loads (pages of 100 from the cursor API). */
const MAX_DOCUMENT_PAGES = 10;

export const apiMode = (): "mock" | "live" => (process.env.RAAS_API_MODE === "live" ? "live" : "mock");

/** Live mode only for resources the API already serves (see live-resources.ts). */
const liveFor = (resource: string): boolean => apiMode() === "live" && isLiveResource(resource);

class ApiNotFound extends Error {}

async function live<T>(path: string): Promise<T> {
  const base = process.env.RAAS_API_BASE_URL ?? "http://localhost:8000";
  const session = await getSession();
  const res = await fetch(`${base}/api/v1${path}`, {
    headers: {
      Accept: "application/json",
      ...(session?.accessToken ? { Authorization: `Bearer ${session.accessToken}` } : {}),
    },
    cache: "no-store",
  });
  if (res.status === 404) throw new ApiNotFound(path);
  if (!res.ok) throw new Error(`API ${path} failed: ${res.status}`);
  return (await res.json()) as T;
}

async function liveDocuments(): Promise<KnowledgeDocument[]> {
  const items: KnowledgeDocument[] = [];
  let cursor: string | null = null;
  for (let page = 0; page < MAX_DOCUMENT_PAGES; page++) {
    const query: string = cursor ? `&cursor=${encodeURIComponent(cursor)}` : "";
    const res: DocumentPageWire = await live(`/documents?limit=100${query}`);
    items.push(...res.items.map(toKnowledgeDocument));
    cursor = res.next_cursor;
    if (!cursor) break;
  }
  return items;
}

async function orNull<T>(p: Promise<T>): Promise<T | null> {
  try {
    return await p;
  } catch (err) {
    if (err instanceof ApiNotFound) return null;
    throw err;
  }
}

async function mockDocuments(): Promise<KnowledgeDocument[]> {
  const session = await getSession();
  return session ? mockKnowledge.list(session.user).map(toKnowledgeDocument) : [];
}

export const api = {
  metrics: (): Promise<DashboardMetrics> =>
    liveFor("analytics") ? live("/analytics/summary") : Promise.resolve(mockDb.metrics()),
  documents: (): Promise<KnowledgeDocument[]> => (liveFor("documents") ? liveDocuments() : mockDocuments()),
  groups: async (): Promise<WorkspaceGroup[]> =>
    (liveFor("groups") ? await live<GroupWire[]>("/groups") : mockKnowledge.groups()).map(toGroup),
  library: async (q?: string): Promise<LibraryAnswer[]> =>
    liveFor("library")
      ? (await live<LibraryPageWire>(`/library/answers?limit=200${q ? `&q=${encodeURIComponent(q)}` : ""}`)).items.map(
          toLibraryAnswer,
        )
      : mockDb.library(),
  questionnaires: async (): Promise<Questionnaire[]> =>
    liveFor("questionnaires")
      ? (await live<QuestionnaireWire[]>("/questionnaires")).map(toQuestionnaire)
      : mockDb.questionnaires(),
  /** The raw API record (live mode only): status, template and filename drive the run controls. */
  questionnaireWire: (id: string): Promise<QuestionnaireWire | null> =>
    liveFor("questionnaires") ? orNull(live(`/questionnaires/${encodeURIComponent(id)}`)) : Promise.resolve(null),
  questionnaire: async (id: string): Promise<Questionnaire | null> => {
    if (!liveFor("questionnaires")) return mockDb.questionnaire(id);
    const w = await orNull(live<QuestionnaireWire>(`/questionnaires/${encodeURIComponent(id)}`));
    return w ? toQuestionnaire(w) : null;
  },
  questions: async (questionnaireId: string): Promise<Question[]> =>
    liveFor("questionnaires")
      ? (await live<QuestionWire[]>(`/questionnaires/${encodeURIComponent(questionnaireId)}/questions`)).map((w) =>
          toQuestion(w, questionnaireId),
        )
      : mockDb.questions(questionnaireId),
  structure: (questionnaireId: string): Promise<StructureOutWire | null> =>
    liveFor("questionnaires")
      ? orNull(live(`/questionnaires/${encodeURIComponent(questionnaireId)}/structure`))
      : Promise.resolve(null),
  reviewQueue: async (): Promise<Question[]> =>
    liveFor("review-tasks")
      ? (await live<ReviewTaskWire[]>("/review-tasks")).map(taskToQuestion)
      : mockDb.reviewQueue(),
  connectors: (): Promise<Connector[]> =>
    liveFor("connectors") ? live("/connectors") : Promise.resolve(mockDb.connectors()),
  settings: (): Promise<WorkspaceSettings> =>
    liveFor("settings") ? live("/settings") : Promise.resolve(mockDb.settings()),
};
