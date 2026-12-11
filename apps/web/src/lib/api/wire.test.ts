import { problemMessage, toKnowledgeDocument, toSearchResponse, type DocumentWire, type SearchOutWire } from "./wire";

const doc: DocumentWire = {
  id: "7b0c",
  title: "Encryption Standard",
  kind: "policy",
  filename: "crypto.pdf",
  mime: "application/pdf",
  size_bytes: 2048,
  sha256: "ab",
  classification: "internal",
  status: "failed",
  version: 2,
  valid_until: null,
  page_count: null,
  chunk_count: 0,
  error: "Could not parse the PDF",
  acl_groups: ["security"],
  created_by: "u1",
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-02T00:00:00Z",
};

describe("wire mappers", () => {
  it("maps a document, omitting absent optional fields", () => {
    const mapped = toKnowledgeDocument(doc);
    expect(mapped).toEqual({
      id: "7b0c",
      title: "Encryption Standard",
      kind: "policy",
      classification: "internal",
      status: "failed",
      version: 2,
      pages: 0,
      chunks: 0,
      aclGroups: ["security"],
      updatedAt: "2026-12-02T00:00:00Z",
      filename: "crypto.pdf",
      sizeBytes: 2048,
      error: "Could not parse the PDF",
    });
  });

  it("maps search results to camelCase passages", () => {
    const wire: SearchOutWire = {
      query: "q",
      reranked: true,
      candidates: 12,
      took_ms: 40,
      results: [
        {
          chunk_id: "c1",
          document_id: "d1",
          document_title: "SOC 2",
          document_kind: "soc2_report",
          doc_version: 1,
          ordinal: 3,
          kind: "control_row",
          text: "CC6.1 …",
          heading_path: ["Section 4"],
          page_start: 42,
          page_end: 43,
          control_id: "CC6.1",
          tsc_refs: ["CC6.1"],
          exception_noted: false,
          classification: "nda",
          valid_until: "2027-03-31",
          expired: false,
          score: 0.03,
          rerank_score: 0.91,
        },
      ],
    };
    const out = toSearchResponse(wire);
    expect(out).toMatchObject({ reranked: true, candidates: 12, tookMs: 40 });
    expect(out.results[0]).toMatchObject({ chunkId: "c1", pageStart: 42, controlId: "CC6.1", rerankScore: 0.91 });
  });
});

describe("problemMessage", () => {
  const json = (body: unknown, status = 422) =>
    new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/problem+json" } });

  it("prefers the problem detail", async () => {
    expect(await problemMessage(json({ title: "Conflict", detail: "Already uploaded" }), "x")).toBe("Already uploaded");
  });

  it("formats FastAPI validation errors", async () => {
    const body = { detail: [{ loc: ["body", "acl_groups"], msg: "Field required" }] };
    expect(await problemMessage(json(body), "x")).toBe("acl_groups: Field required");
  });

  it("falls back for non-JSON bodies", async () => {
    expect(await problemMessage(new Response("<html>", { status: 502 }), "Upload failed")).toBe("Upload failed");
  });
});
