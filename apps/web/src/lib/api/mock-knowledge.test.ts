import { MockProblem, mockKnowledge, resetMockKnowledge, splitPassages, type Viewer } from "./mock-knowledge";
import { toKnowledgeDocument } from "./wire";

const priya: Viewer = { id: "u-priya", role: "knowledge_manager" };
const daniel: Viewer = { id: "u-daniel", role: "editor" };

const policy = new TextEncoder().encode(
  "# Vendor Management Policy\n\n## Due diligence\n\nEvery new vendor completes a security questionnaire before contract signature.\n\n## Review\n\nCritical vendors are reassessed annually.",
);

function upload(viewer: Viewer = priya, overrides: Partial<Parameters<typeof mockKnowledge.upload>[1]> = {}) {
  return mockKnowledge.upload(viewer, {
    filename: "vendor-policy.md",
    bytes: policy,
    kind: "policy",
    classification: "internal",
    aclGroups: ["all"],
    ...overrides,
  });
}

function problemOf(fn: () => unknown): MockProblem {
  try {
    fn();
  } catch (err) {
    if (err instanceof MockProblem) return err;
    throw err;
  }
  throw new Error("expected a MockProblem");
}

describe("mock knowledge backend", () => {
  beforeEach(() => {
    resetMockKnowledge();
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-11T10:00:00Z"));
  });
  afterEach(() => vi.useRealTimers());

  it("shows curators every document and members only their groups", () => {
    const all = mockKnowledge.list(priya);
    const mine = mockKnowledge.list(daniel);
    expect(all.some((d) => d.id === "doc-hr")).toBe(true);
    expect(mine.some((d) => d.id === "doc-hr")).toBe(false);
    expect(mine.every((d) => d.acl_groups.some((g) => g === "all" || g === "sales-engineering"))).toBe(true);
  });

  it("emits the API wire format that maps onto the UI type", () => {
    const soc2 = toKnowledgeDocument(mockKnowledge.get(priya, "doc-soc2"));
    expect(soc2).toMatchObject({ kind: "soc2_report", pages: 96, owner: "Priya Raman", validUntil: "2027-03-31" });
    expect(mockKnowledge.get(priya, "doc-soc2")).not.toHaveProperty("passages");
  });

  it("simulates the ingestion pipeline and indexes text uploads into passages", () => {
    const doc = upload();
    expect(doc).toMatchObject({ title: "vendor-policy", mime: "text/markdown", status: "uploaded" });
    expect(mockKnowledge.get(priya, doc.id).status).toBe("scanning");
    vi.advanceTimersByTime(1500);
    expect(mockKnowledge.get(priya, doc.id).status).toBe("parsing");
    vi.advanceTimersByTime(1000);
    expect(mockKnowledge.get(priya, doc.id).status).toBe("indexing");
    vi.advanceTimersByTime(1000);
    const indexed = mockKnowledge.get(priya, doc.id);
    expect(indexed).toMatchObject({ status: "indexed", chunk_count: 2 });

    const out = mockKnowledge.search(priya, { query: "vendor security questionnaire" });
    expect(out.results[0]).toMatchObject({ document_id: doc.id, heading_path: ["Vendor Management Policy", "Due diligence"] });
    expect(out.results[0]?.score).toBe(1);
  });

  it("does not search documents that are still processing", () => {
    upload();
    expect(mockKnowledge.search(priya, { query: "vendor questionnaire" }).results).toEqual([]);
  });

  it("quarantines files the simulated scanner flags", () => {
    const doc = upload(priya, { filename: "eicar-test.txt" });
    vi.advanceTimersByTime(5000);
    expect(mockKnowledge.get(priya, doc.id)).toMatchObject({ status: "quarantined", error: expect.stringContaining("Malware") });
  });

  it("rejects non-curators, unknown groups, empty files, bad types and duplicates", () => {
    expect(problemOf(() => upload(daniel)).status).toBe(403);
    expect(problemOf(() => upload(priya, { aclGroups: ["nope"] })).status).toBe(422);
    expect(problemOf(() => upload(priya, { aclGroups: [] })).status).toBe(422);
    expect(problemOf(() => upload(priya, { bytes: new Uint8Array() })).status).toBe(422);
    expect(problemOf(() => upload(priya, { filename: "macro.xlsm" })).status).toBe(415);
    upload();
    expect(problemOf(() => upload(priya, { filename: "copy.md" })).status).toBe(409);
  });

  it("applies the viewer's access to search and the chunk endpoint", () => {
    const query = { query: "background checks screening" };
    expect(mockKnowledge.search(priya, query).results.map((r) => r.chunk_id)).toContain("chk-hr-screening");
    expect(mockKnowledge.search(daniel, query).results.map((r) => r.chunk_id)).not.toContain("chk-hr-screening");
    expect(mockKnowledge.chunk(priya, "chk-hr-screening").document_id).toBe("doc-hr");
    expect(problemOf(() => mockKnowledge.chunk(daniel, "chk-hr-screening")).status).toBe(404);
  });

  it("narrows by classification and the questionnaire preview", () => {
    const capped = mockKnowledge.search(priya, { query: "encrypted data at rest", max_classification: "nda" });
    expect(capped.results.every((r) => r.classification === "public" || r.classification === "nda")).toBe(true);
    const external = mockKnowledge.search(priya, { query: "incident customers notified", external: true });
    // The incident plan is shared with "security" (disclosable) so it stays; restricted HR docs never do.
    expect(external.results.map((r) => r.document_id)).toContain("doc-irp");
    expect(mockKnowledge.search(priya, { query: "background checks", external: true }).results).toEqual([]);
  });

  it("never returns superseded documents from search", () => {
    expect(mockKnowledge.search(priya, { query: "sub-processor notice" }).results).toEqual([]);
  });

  it("patches access and deletes asynchronously", () => {
    const patched = mockKnowledge.patch(priya, "doc-access", { classification: "nda", acl_groups: ["security"] });
    expect(patched).toMatchObject({ classification: "nda", acl_groups: ["security"] });
    expect(mockKnowledge.list(daniel).some((d) => d.id === "doc-access")).toBe(false);
    expect(problemOf(() => mockKnowledge.patch(daniel, "doc-iso", { title: "x" })).status).toBe(403);

    mockKnowledge.remove(priya, "doc-iso");
    expect(mockKnowledge.get(priya, "doc-iso").status).toBe("deleting");
    expect(problemOf(() => mockKnowledge.patch(priya, "doc-iso", { title: "x" })).status).toBe(409);
    vi.advanceTimersByTime(2000);
    expect(problemOf(() => mockKnowledge.get(priya, "doc-iso")).status).toBe(404);
  });
});

describe("splitPassages", () => {
  it("tracks the heading path and skips heading-only blocks", () => {
    const passages = splitPassages("d1", "# A\n\nintro\n\n## B\n\nbody\n\n# C\n\n| x | y |\n| 1 | 2 |");
    expect(passages.map((p) => [p.headingPath, p.kind])).toEqual([
      [["A"], "text"],
      [["A", "B"], "text"],
      [["C"], "table"],
    ]);
  });
});
