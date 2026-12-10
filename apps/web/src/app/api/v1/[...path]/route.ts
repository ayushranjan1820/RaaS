/**
 * BFF gateway for browser calls: /api/v1/* → FastAPI (live) or the in-memory mock backend (mock).
 * The browser never sees access tokens; the session cookie is exchanged for a bearer token here.
 */
import { type NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { mockDb } from "@/lib/api/mock-store";
import { getSession } from "@/lib/session";

export const dynamic = "force-dynamic";

const problem = (status: number, title: string, detail?: string) =>
  NextResponse.json(
    { type: "about:blank", title, status, detail },
    { status, headers: { "Content-Type": "application/problem+json" } },
  );

const reviewAction = z.discriminatedUnion("type", [
  z.object({ type: z.literal("approve") }),
  z.object({ type: z.literal("reject"), note: z.string().max(2000).optional() }),
  z.object({ type: z.literal("edit"), shortValue: z.string().min(1).max(200), answer: z.string().min(1).max(8000) }),
]);

async function proxy(request: NextRequest, path: string[]): Promise<Response> {
  const session = await getSession();
  if (!session) return problem(401, "Unauthorized", "Sign in required.");
  const base = process.env.RAAS_API_BASE_URL ?? "http://localhost:8000";
  const target = new URL(`/api/v1/${path.map(encodeURIComponent).join("/")}${request.nextUrl.search}`, base);
  const headers = new Headers({ Accept: request.headers.get("accept") ?? "application/json" });
  const contentType = request.headers.get("content-type");
  if (contentType) headers.set("Content-Type", contentType);
  const idempotencyKey = request.headers.get("idempotency-key");
  if (idempotencyKey) headers.set("Idempotency-Key", idempotencyKey);
  if (session.accessToken) headers.set("Authorization", `Bearer ${session.accessToken}`);

  const upstream = await fetch(target, {
    method: request.method,
    headers,
    body: ["GET", "HEAD"].includes(request.method) ? undefined : await request.arrayBuffer(),
    cache: "no-store",
  });
  return new Response(upstream.body, { status: upstream.status, headers: upstream.headers });
}

async function mock(request: NextRequest, path: string[]): Promise<Response> {
  const session = await getSession();
  if (!session) return problem(401, "Unauthorized", "Sign in required.");
  const [resource, id, sub] = path;

  if (request.method === "GET") {
    if (resource === "questionnaires" && !id) return NextResponse.json(mockDb.questionnaires());
    if (resource === "questionnaires" && id && sub === "questions") return NextResponse.json(mockDb.questions(id));
    if (resource === "questionnaires" && id) {
      const q = mockDb.questionnaire(id);
      return q ? NextResponse.json(q) : problem(404, "Not found");
    }
    if (resource === "documents") return NextResponse.json(mockDb.documents());
    if (resource === "library") return NextResponse.json(mockDb.library());
    if (resource === "review-queue") return NextResponse.json(mockDb.reviewQueue());
    if (resource === "connectors") return NextResponse.json(mockDb.connectors());
    return problem(404, "Not found");
  }

  if (request.method === "POST" && resource === "questions" && id && sub === "review") {
    if (session.user.role === "viewer") return problem(403, "Forbidden", "Viewers cannot review answers.");
    const parsed = reviewAction.safeParse(await request.json().catch(() => null));
    if (!parsed.success) return problem(422, "Invalid review action", parsed.error.issues[0]?.message);
    const updated = mockDb.review(id, parsed.data);
    return updated ? NextResponse.json(updated) : problem(409, "Question is not reviewable");
  }

  return problem(405, "Method not allowed");
}

async function handle(request: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  return process.env.RAAS_API_MODE === "live" ? proxy(request, path) : mock(request, path);
}

export { handle as GET, handle as POST, handle as PUT, handle as PATCH, handle as DELETE };
