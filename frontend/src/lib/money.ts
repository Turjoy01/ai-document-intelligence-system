import Decimal from "decimal.js";

export interface LineItemDraft {
  description: string;
  quantity: string;
  unit_price: string;
  amount: string;
  tax_rate: string;
}

export function parseDecimal(value: string | null | undefined): Decimal | null {
  if (!value) return null;
  const cleaned = value.trim().replace(/,/g, "");
  if (!cleaned) return null;
  try {
    const d = new Decimal(cleaned);
    return d.isFinite() ? d : null;
  } catch {
    return null;
  }
}

export function computeLineAmountPreview(quantity: string, unitPrice: string): string | null {
  const q = parseDecimal(quantity);
  const p = parseDecimal(unitPrice);
  if (!q || !p) return null;
  return q.times(p).toFixed(2);
}

export function computeLinesSubtotalPreview(items: LineItemDraft[]): string {
  let sum = new Decimal(0);
  for (const item of items) {
    const amt = parseDecimal(item.amount);
    if (amt) {
      sum = sum.plus(amt);
    }
  }
  return sum.toFixed(2);
}

export function computeInvoiceTotalPreview(params: {
  subtotal: string;
  tax: string;
  discount?: string;
  otherCharges?: string;
}): string | null {
  const sub = parseDecimal(params.subtotal);
  const tax = parseDecimal(params.tax) ?? new Decimal(0);
  const disc = parseDecimal(params.discount) ?? new Decimal(0);
  const other = parseDecimal(params.otherCharges) ?? new Decimal(0);
  if (!sub) return null;
  return sub.plus(tax).minus(disc).plus(other).toFixed(2);
}

export function formatMoney(value: string | null | undefined, currency?: string | null): string {
  if (value === null || value === undefined || value === "") return "—";
  const d = parseDecimal(value);
  const formatted = d ? d.toFixed(2) : value;
  return currency ? `${currency} ${formatted}` : formatted;
}
