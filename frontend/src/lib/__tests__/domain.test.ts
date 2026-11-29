import { describe, expect, it } from "vitest";
import {
  getConfidenceMeta,
  getDocStatusMeta,
  getReviewStatusMeta,
  isTerminalDocStatus,
  sumLineItemsDecimal,
} from "../domain";

describe("domain helpers", () => {
  it("maps document statuses and terminal states", () => {
    expect(getDocStatusMeta("queued").label).toBe("Queued");
    expect(getDocStatusMeta("processing").pulse).toBe(true);
    expect(getDocStatusMeta("failed").className).toContain("red");

    expect(isTerminalDocStatus("queued")).toBe(false);
    expect(isTerminalDocStatus("processing")).toBe(false);
    expect(isTerminalDocStatus("completed")).toBe(true);
    expect(isTerminalDocStatus("completed_with_issues")).toBe(true);
    expect(isTerminalDocStatus("needs_review")).toBe(true);
    expect(isTerminalDocStatus("failed")).toBe(true);
  });

  it("maps review statuses", () => {
    expect(getReviewStatusMeta("auto_ok").label).toBe("Auto OK");
    expect(getReviewStatusMeta("needs_review").label).toBe("Needs Review");
  });

  it("classifies confidence thresholds correctly", () => {
    expect(getConfidenceMeta(0.92)).toMatchObject({ level: "high", label: "92%" });
    expect(getConfidenceMeta(0.85)).toMatchObject({ level: "high", label: "85%" });
    expect(getConfidenceMeta(0.72)).toMatchObject({ level: "medium", label: "72%" });
    expect(getConfidenceMeta(0.6)).toMatchObject({ level: "medium", label: "60%" });
    expect(getConfidenceMeta(0.41)).toMatchObject({ level: "low", label: "41%" });
    expect(getConfidenceMeta(null)).toMatchObject({ level: "unknown", label: "N/A" });
  });

  it("sums line item amounts with Decimal precision (no float drift)", () => {
    expect(
      sumLineItemsDecimal([{ amount: "0.1" }, { amount: "0.2" }])
    ).toBe("0.30");
    expect(
      sumLineItemsDecimal([
        { amount: "100.55" },
        { amount: "49.45" },
        { amount: "invalid" },
        { amount: null },
      ])
    ).toBe("150.00");
  });
});
