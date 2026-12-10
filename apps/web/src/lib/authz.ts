import type { Role } from "./api/types";

/** UI-side permission hints. The API enforces the same rules server-side; the UI only hides controls. */
export const can = {
  review: (role: Role) => role !== "viewer",
  manageKnowledge: (role: Role) => role === "admin" || role === "knowledge_manager",
  runQuestionnaires: (role: Role) => role === "admin" || role === "knowledge_manager" || role === "editor",
  administer: (role: Role) => role === "admin",
};
