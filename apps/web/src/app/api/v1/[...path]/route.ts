/**
 * BFF gateway for browser calls: /api/v1/* → FastAPI (live) or the in-memory mock backend (mock).
 * In live mode, resources the API does not serve yet (see live-resources.ts) still come from the mock.
 * The browser never sees access tokens; the session cookie is exchanged for a bearer token here.
 */
import { type NextRequest, NextResponse } from "next/server";
import { z } from "zod";
import { isLiveResource } from "@/lib/api/live-resources";
import { MockProblem, mockKnowledge, type Viewer } from "@/lib/api/mock-knowledge";
import { mockDb } from "@/lib/api/mock-store";
import { getSession } from "@/lib/session";

export const dynamic = "force-dynamic";

const problem = (status: number, title: string, detail?: string) =>
  NextResponse.json(
    { type: "about:blank", title, status, detail },
    { status, headers: { "Content-Type": "application/problem+json" } },
  );

const PROBLEM_TITLE: Record<number, string> = {
  403: "Forbidden",
  404: "Not found",
  409: "Conflict",
  413: "Content Too Large",
  415: "Unsupported Media Type",
  422: "Unprocessable Content",
};

/** The API's review body (POST /questions/{id}/review); the mock applies it to the fixtures. */
const reviewIn = z.object({
  action: z.enum(["approve", "edit", "reject", "skip"]),
  expected_version: z.number().int().min(0),
  note: z.string().max(2000).optional(),
  short_value: z.string().max(200).optional(),
  answer_text: z.string().max(20000).optional(),
});

/** Endpoints only the live API serves (runs, exports, structure, SSE, uploads). */
const LIVE_ONLY_SUBRESOURCES = new Set(["runs", "exports", "estimate", "events", "structure", "approve"]);
const liveOnly = () =>
  problem(
    501,
    "Needs the live API",
    "This demo workspace uses sample data. Start RaaS with the live API (./run.sh --live) to upload, run and export questionnaires.",
  );

/** Upstream response headers that must not be relayed: hop-by-hop, framing, and cookies. */
const DROP_RESPONSE_HEADERS = [
  "connection",
  "keep-alive",
  "transfer-encoding",
  "content-encoding", // fetch has already decompressed the body
  "content-length",
  "set-cookie",
  "proxy-authenticate",
  "upgrade",
];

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

  const hasBody = !["GET", "HEAD"].includes(request.method) && request.body !== null;
  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method: request.method,
      headers,
      // Stream uploads straight through instead of buffering them in the BFF's memory.
      body: hasBody ? request.body : undefined,
      ...(hasBody ? { duplex: "half" } : {}),
      cache: "no-store",
      redirect: "manual",
    } as RequestInit);
  } catch {
    return problem(502, "Bad gateway", "The RaaS API is unreachable.");
  }
  const out = new Headers(upstream.headers);
  for (const name of DROP_RESPONSE_HEADERS) out.delete(name);
  return new Response(upstream.body, { status: upstream.status, statusText: upstream.statusText, headers: out });
}

const classification = z.enum(["public", "nda", "internal", "restricted"]);
const documentKind = z.enum(["soc2_report", "policy", "certificate", "architecture", "procedure", "other"]);
const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/, "Use YYYY-MM-DD");

const documentPatch = z
  .object({
    title: z.string().trim().min(1).max(300).optional(),
    kind: documentKind.optional(),
    classification: classification.optional(),
    acl_groups: z.array(z.string().min(1).max(100)).min(1).max(50).optional(),
    valid_until: isoDate.nullable().optional(),
  })
  .strict();

const searchIn = z.object({
  query: z.string().trim().min(1).max(1000),
  limit: z.number().int().min(1).max(20).optional(),
  max_classification: classification.nullable().optional(),
  external: z.boolean().optional(),
  document_ids: z.array(z.string()).max(50).nullable().optional(),
  kinds: z.array(z.enum(["text", "table", "control_row"])).nullable().optional(),
});

async function mockUpload(request: NextRequest, viewer: Viewer): Promise<Response> {
  const form = await request.formData().catch(() => null);
  const file = form?.get("file");
  if (!form || !(file instanceof File)) return problem(422, "Unprocessable Content", "file: Field required");
  const fields = z
    .object({
      classification,
      kind: documentKind.default("other"),
      title: z.string().max(300).optional(),
      valid_until: isoDate.optional().or(z.literal("")),
    })
    .safeParse({
      classification: form.get("classification") ?? undefined,
      kind: form.get("kind") || undefined,
      title: form.get("title") ?? undefined,
      valid_until: form.get("valid_until") ?? undefined,
    });
  if (!fields.success) {
    const issue = fields.error.issues[0];
    return problem(422, "Unprocessable Content", issue ? `${issue.path.join(".")}: ${issue.message}` : undefined);
  }
  const doc = mockKnowledge.upload(viewer, {
    filename: file.name,
    bytes: new Uint8Array(await file.arrayBuffer()),
    title: fields.data.title,
    kind: fields.data.kind,
    classification: fields.data.classification,
    aclGroups: form.getAll("acl_groups").map(String),
    validUntil: fields.data.valid_until || null,
  });
  return NextResponse.json(doc, { status: 201 });
}

/** Mock knowledge endpoints (documents, groups, search, chunks) in the API's wire format. */
async function mockKnowledgeRoute(request: NextRequest, path: string[], viewer: Viewer): Promise<Response | null> {
  const [resource, id, ...rest] = path;
  if (rest.length) return null;
  const method = request.method;
  if (resource === "groups" && !id && method === "GET") return NextResponse.json(mockKnowledge.groups());
  if (resource === "chunks" && id && method === "GET") return NextResponse.json(mockKnowledge.chunk(viewer, id));
  if (resource === "search" && !id && method === "POST") {
    const parsed = searchIn.safeParse(await request.json().catch(() => null));
    if (!parsed.success) return problem(422, "Unprocessable Content", parsed.error.issues[0]?.message);
    return NextResponse.json(mockKnowledge.search(viewer, parsed.data));
  }
  if (resource !== "documents") return null;
  if (!id && method === "GET") return NextResponse.json({ items: mockKnowledge.list(viewer), next_cursor: null });
  if (!id && method === "POST") return mockUpload(request, viewer);
  if (id && method === "GET") return NextResponse.json(mockKnowledge.get(viewer, id));
  if (id && method === "PATCH") {
    const parsed = documentPatch.safeParse(await request.json().catch(() => null));
    if (!parsed.success) {
      const issue = parsed.error.issues[0];
      return problem(422, "Unprocessable Content", issue ? `${issue.path.join(".")}: ${issue.message}` : undefined);
    }
    return NextResponse.json(mockKnowledge.patch(viewer, id, parsed.data));
  }
  if (id && method === "DELETE") {
    mockKnowledge.remove(viewer, id);
    return NextResponse.json({ status: "deleting" }, { status: 202 });
  }
  return problem(405, "Method not allowed");
}

async function mock(request: NextRequest, path: string[]): Promise<Response> {
  const session = await getSession();
  if (!session) return problem(401, "Unauthorized", "Sign in required.");
  const [resource, id, sub] = path;

  try {
    const knowledge = await mockKnowledgeRoute(request, path, session.user);
    if (knowledge) return knowledge;
  } catch (err) {
    if (err instanceof MockProblem) return problem(err.status, PROBLEM_TITLE[err.status] ?? "Request failed", err.message);
    throw err;
  }

  if (
    (resource === "questionnaires" && sub && LIVE_ONLY_SUBRESOURCES.has(sub)) ||
    resource === "runs" ||
    resource === "exports" ||
    resource === "answer-preview"
  )
    return liveOnly();
  if (resource === "questionnaires" && !id && request.method === "POST") return liveOnly();
  if (resource === "questions" && id && sub === "answers" && request.method === "GET") return NextResponse.json([]);

  if (request.method === "GET") {
    if (resource === "questionnaires" && !id) return NextResponse.json(mockDb.questionnaires());
    if (resource === "questionnaires" && id && sub === "questions") return NextResponse.json(mockDb.questions(id));
    if (resource === "questionnaires" && id) {
      const q = mockDb.questionnaire(id);
      return q ? NextResponse.json(q) : problem(404, "Not found");
    }
    if (resource === "library") return NextResponse.json(mockDb.library());
    if (resource === "review-queue") return NextResponse.json(mockDb.reviewQueue());
    if (resource === "connectors") return NextResponse.json(mockDb.connectors());
    return problem(404, "Not found");
  }

  if (request.method === "POST" && resource === "questions" && id && sub === "review") {
    if (session.user.role === "viewer") return problem(403, "Forbidden", "Viewers cannot review answers.");
    const parsed = reviewIn.safeParse(await request.json().catch(() => null));
    if (!parsed.success) return problem(422, "Invalid review action", parsed.error.issues[0]?.message);
    const body = parsed.data;
    if (body.action === "reject" && !body.note?.trim()) return problem(422, "Invalid review action", "Say why the answer is rejected");
    if (body.action === "edit" && !body.answer_text?.trim()) return problem(422, "Invalid review action", "An edit needs the answer text");
    const updated = mockDb.review(id, body);
    return updated
      ? NextResponse.json({
          question_id: updated.id,
          status: updated.status,
          answer_version: updated.answerVersion ?? 1,
          questionnaire_status: mockDb.questionnaire(updated.questionnaireId)?.status ?? "in_review",
        })
      : problem(409, "Question is not reviewable");
  }

  return problem(405, "Method not allowed");
}

async function handle(request: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  return process.env.RAAS_API_MODE === "live" && isLiveResource(path[0]) ? proxy(request, path) : mock(request, path);
}

export { handle as GET, handle as POST, handle as PUT, handle as PATCH, handle as DELETE };
