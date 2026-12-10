import "server-only";

/**
 * Server-side data access for React Server Components.
 *  - mock: typed fixtures (default for local UI work and e2e)
 *  - live: FastAPI over HTTP with the session's access token (BFF — tokens never reach the browser)
 */
import { getSession } from "@/lib/session";
import { mockDb } from "./mock-store";
import type {
  Connector,
  DashboardMetrics,
  KnowledgeDocument,
  LibraryAnswer,
  Question,
  Questionnaire,
  WorkspaceSettings,
} from "./types";

export const apiMode = (): "mock" | "live" => (process.env.RAAS_API_MODE === "live" ? "live" : "mock");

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
  if (!res.ok) throw new Error(`API ${path} failed: ${res.status}`);
  return (await res.json()) as T;
}

export const api = {
  metrics: (): Promise<DashboardMetrics> =>
    apiMode() === "live" ? live("/analytics/summary") : Promise.resolve(mockDb.metrics()),
  documents: (): Promise<KnowledgeDocument[]> =>
    apiMode() === "live" ? live("/documents") : Promise.resolve(mockDb.documents()),
  library: (): Promise<LibraryAnswer[]> =>
    apiMode() === "live" ? live("/library/answers") : Promise.resolve(mockDb.library()),
  questionnaires: (): Promise<Questionnaire[]> =>
    apiMode() === "live" ? live("/questionnaires") : Promise.resolve(mockDb.questionnaires()),
  questionnaire: (id: string): Promise<Questionnaire | null> =>
    apiMode() === "live" ? live(`/questionnaires/${id}`) : Promise.resolve(mockDb.questionnaire(id)),
  questions: (questionnaireId: string): Promise<Question[]> =>
    apiMode() === "live"
      ? live(`/questionnaires/${questionnaireId}/questions`)
      : Promise.resolve(mockDb.questions(questionnaireId)),
  reviewQueue: (): Promise<Question[]> =>
    apiMode() === "live" ? live("/review-queue") : Promise.resolve(mockDb.reviewQueue()),
  connectors: (): Promise<Connector[]> =>
    apiMode() === "live" ? live("/connectors") : Promise.resolve(mockDb.connectors()),
  settings: (): Promise<WorkspaceSettings> =>
    apiMode() === "live" ? live("/settings") : Promise.resolve(mockDb.settings()),
};
