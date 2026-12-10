import { mockDb } from "./mock-store";

describe("mock review store", () => {
  beforeEach(() => {
    (globalThis as { __raasMockStore?: unknown }).__raasMockStore = undefined;
  });

  it("approves a ready answer", () => {
    const updated = mockDb.review("qq-1", { type: "approve" });
    expect(updated?.status).toBe("approved");
  });

  it("records the reviewer note on reject", () => {
    const updated = mockDb.review("qq-2", { type: "reject", note: "Cite the CMK policy" });
    expect(updated?.status).toBe("rejected");
    expect(updated?.reviewNote).toBe("Cite the CMK policy");
  });

  it("edits and approves in one step", () => {
    const updated = mockDb.review("qq-5", { type: "edit", shortValue: "Yes", answer: "Tier 1: RPO 15 min." });
    expect(updated).toMatchObject({ status: "approved", shortValue: "Yes", answer: "Tier 1: RPO 15 min." });
  });

  it("refuses to review a question that is still drafting", () => {
    expect(mockDb.review("qq-13", { type: "approve" })).toBeNull();
  });

  it("removes approved items from the review queue", () => {
    const before = mockDb.reviewQueue().length;
    mockDb.review("qq-7", { type: "approve" });
    expect(mockDb.reviewQueue()).toHaveLength(before - 1);
  });
});
