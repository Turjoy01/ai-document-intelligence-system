import { describe, expect, it } from "vitest";
import { getConfidenceMeta, getDocumentStatusMeta, getReviewStatusMeta } from "../format";

describe("format helpers", () => {
  it("maps document statuses with expected labels and animation", () => {
    expect(getDocumentStatusMeta("queued").label).toBe("Queued");
    expect(getDocumentStatusMeta("processing").animated).toBe(true);
    expect(getDocumentStatusMeta("completed").className).toContain("emerald");
    expect(getDocumentStatusMeta("completed_with_issues").className).toContain("amber");
    expect(getDocumentStatusMeta("needs_review").className).toContain("orange");
    expect(getDocumentStatusMeta("failed").className).toContain("red");
  });

  it("maps review statuses", () => {
    expect(getReviewStatusMeta("auto_ok").label).toBe("Auto OK");
    expect(getReviewStatusMeta("needs_review").label).toBe("Needs Review");
    expect(getReviewStatusMeta("reviewed").label).toBe("Reviewed");
    expect(getReviewStatusMeta("rejected").label).toBe("Rejected");
  });

  it("assigns confidence chip tiers at exact thresholds", () => {
    expect(getConfidenceMeta(0.85).tier).toBe("high");
    expect(getConfidenceMeta(0.849).tier).toBe("medium");
    expect(getConfidenceMeta(0.6).tier).toBe("medium");
    expect(getConfidenceMeta(0.599).tier).toBe("low");
    expect(getConfidenceMeta(null).tier).toBe("none");
  });
});
