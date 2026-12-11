import { mockDb } from "./mock-store";

describe("mock review store", () => {
  beforeEach(() => {
    (globalThis as { __raasMockStore?: unknown }).__raasMockStore = undefined;
  });

  it("approves a ready answer", () => {
    const updated = mockDb.review("qq-1", { action: "approve", expected_version: 1 });
    expect(updated?.status).toBe("approved");
  });

  it("records the reviewer note on reject", () => {
    const updated = mockDb.review("qq-2", { action: "reject", expected_version: 1, note: "Cite the CMK policy" });
    expect(updated?.status).toBe("rejected");
    expect(updated?.reviewNote).toBe("Cite the CMK policy");
  });

  it("edits and approves in one step, as a new answer version", () => {
    const updated = mockDb.review("qq-5", {
      action: "edit",
      expected_version: 1,
      short_value: "Yes",
      answer_text: "Tier 1: RPO 15 min.",
    });
    expect(updated).toMatchObject({ status: "approved", shortValue: "Yes", answer: "Tier 1: RPO 15 min.", answerVersion: 2 });
  });

  it("refuses a review of a version the reviewer did not see", () => {
    expect(mockDb.review("qq-1", { action: "approve", expected_version: 3 })).toBeNull();
  });

  it("refuses to review a question that is still drafting", () => {
    expect(mockDb.review("qq-13", { action: "approve", expected_version: 1 })).toBeNull();
  });

  it("removes approved items from the review queue", () => {
    const before = mockDb.reviewQueue().length;
    mockDb.review("qq-7", { action: "approve", expected_version: 1 });
    expect(mockDb.reviewQueue()).toHaveLength(before - 1);
  });
});
