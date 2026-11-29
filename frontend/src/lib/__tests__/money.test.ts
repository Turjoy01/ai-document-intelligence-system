import { describe, expect, it } from "vitest";
import {
  computeInvoiceTotalPreview,
  computeLineAmountPreview,
  computeLinesSubtotalPreview,
  formatMoney,
} from "../money";

describe("money decimal.js helpers", () => {
  it("avoids IEEE-754 float drift on 0.1 + 0.2", () => {
    const sum = computeLinesSubtotalPreview([
      { description: "A", quantity: "1", unit_price: "0.10", amount: "0.10", tax_rate: "" },
      { description: "B", quantity: "1", unit_price: "0.20", amount: "0.20", tax_rate: "" },
    ]);
    expect(sum).toBe("0.30");
  });

  it("computes line amount and invoice total preview accurately", () => {
    expect(computeLineAmountPreview("3", "19.99")).toBe("59.97");
    expect(
      computeInvoiceTotalPreview({
        subtotal: "100.00",
        tax: "15.50",
        discount: "5.50",
        otherCharges: "2.00",
      }),
    ).toBe("112.00");
  });

  it("formats monetary strings with currency", () => {
    expect(formatMoney("1234.5", "USD")).toBe("USD 1234.50");
    expect(formatMoney(null, "USD")).toBe("—");
  });
});
