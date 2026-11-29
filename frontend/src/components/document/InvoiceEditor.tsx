"use client";

import { useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Plus, Save, Trash2 } from "lucide-react";
import { sumLineItemsDecimal } from "@/lib/domain";
import type {
  FieldCorrectionInput,
  FieldEvidence,
  InvoiceDetailResponse,
  InvoicePatchRequest,
  LineItemInput,
} from "@/lib/types";
import { ConfidenceChip, ReviewBadge } from "@/components/StatusBadge";

const HEADER_FIELDS: Array<{ key: keyof InvoiceDetailResponse; label: string }> = [
  { key: "invoice_number", label: "Invoice Number" },
  { key: "invoice_date", label: "Invoice Date" },
  { key: "due_date", label: "Due Date" },
  { key: "supplier_name", label: "Supplier Name" },
  { key: "customer_name", label: "Customer Name" },
  { key: "currency", label: "Currency" },
  { key: "subtotal", label: "Subtotal" },
  { key: "tax", label: "Tax" },
  { key: "discount", label: "Discount" },
  { key: "other_charges", label: "Other Charges" },
  { key: "total", label: "Total" },
];

interface InvoiceEditorProps {
  invoice: InvoiceDetailResponse;
  focusedField: string | null;
  onFocusField: (field: string, evidence?: FieldEvidence) => void;
  onSave: (patch: InvoicePatchRequest) => Promise<void>;
  isSaving: boolean;
}

export function InvoiceEditor({
  invoice,
  focusedField,
  onFocusField,
  onSave,
  isSaving,
}: InvoiceEditorProps) {
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [lineItems, setLineItems] = useState<LineItemInput[]>([]);
  const [reason, setReason] = useState("");
  const [linesDirty, setLinesDirty] = useState(false);

  useEffect(() => {
    const initial: Record<string, string> = {};
    for (const { key } of HEADER_FIELDS) {
      const val = invoice[key];
      initial[key] = val === null || val === undefined ? "" : String(val);
    }
    setDraft(initial);
    setLineItems(
      invoice.line_items.map((li, idx) => ({
        line_no: li.line_no ?? idx + 1,
        description: li.description ?? "",
        quantity: li.quantity ?? "",
        unit_price: li.unit_price ?? "",
        amount: li.amount ?? "",
        tax_rate: li.tax_rate ?? "",
      }))
    );
    setReason("");
    setLinesDirty(false);
  }, [invoice]);

  const fieldMeta = (invoice.field_meta ?? {}) as Record<string, FieldEvidence>;

  const changedFields: FieldCorrectionInput[] = [];
  for (const { key } of HEADER_FIELDS) {
    const original =
      invoice[key] === null || invoice[key] === undefined
        ? ""
        : String(invoice[key]);
    const current = draft[key] ?? "";
    if (current !== original) {
      changedFields.push({
        field: key,
        value: current === "" ? null : current,
        reason: reason.trim() || "Manual operator correction",
      });
    }
  }

  const hasChanges = changedFields.length > 0 || linesDirty;
  const previewSum = sumLineItemsDecimal(lineItems);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!hasChanges) return;
    await onSave({
      corrections: changedFields,
      line_items: linesDirty ? lineItems : undefined,
      corrected_by: "operator",
    });
  };

  return (
    <form
      onSubmit={handleSubmit}
      className="flex h-full flex-col rounded-xl border border-slate-200 bg-white"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-2.5">
        <div className="flex items-center gap-2">
          <h2 className="text-sm font-semibold text-slate-900">
            Invoice #{invoice.span_index + 1}
          </h2>
          <ReviewBadge status={invoice.review_status} />
          <ConfidenceChip confidence={invoice.overall_confidence} />
        </div>
        <span className="text-xs text-slate-500">
          Pages {invoice.page_start}–{invoice.page_end} ·{" "}
          <span className="font-mono">{invoice.extraction_method}</span>
        </span>
      </div>

      <div className="flex-1 space-y-5 overflow-auto p-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {HEADER_FIELDS.map(({ key, label }) => {
            const meta = fieldMeta[key];
            const isFocused = focusedField === key;
            const grounded = meta?.grounded;
            return (
              <div
                key={key}
                className={`rounded-lg border p-2.5 transition-colors ${
                  isFocused
                    ? "border-slate-900 bg-slate-50"
                    : "border-slate-200 bg-white"
                }`}
              >
                <div className="mb-1 flex items-center justify-between gap-1">
                  <label
                    htmlFor={`field-${key}`}
                    className="text-xs font-medium text-slate-700"
                  >
                    {label}
                  </label>
                  <div className="flex items-center gap-1">
                    {meta?.method && (
                      <span className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[10px] text-slate-600">
                        {meta.method}
                      </span>
                    )}
                    {grounded === true && (
                      <span title="Grounded in source text">
                        <CheckCircle2
                          className="h-3.5 w-3.5 text-emerald-600"
                          aria-label="Grounded"
                        />
                      </span>
                    )}
                    {grounded === false && (
                      <span title="Not found in source text">
                        <AlertCircle
                          className="h-3.5 w-3.5 text-amber-600"
                          aria-label="Not found in text"
                        />
                      </span>
                    )}
                    <ConfidenceChip confidence={meta?.confidence} />
                  </div>
                </div>
                <input
                  id={`field-${key}`}
                  type="text"
                  value={draft[key] ?? ""}
                  onFocus={() => onFocusField(key, meta)}
                  onChange={(e) =>
                    setDraft((prev) => ({ ...prev, [key]: e.target.value }))
                  }
                  className="w-full rounded border border-slate-300 px-2 py-1 text-sm tabular-nums focus:border-slate-600 focus:outline-none"
                />
              </div>
            );
          })}
        </div>

        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
              Line Items ({lineItems.length})
            </h3>
            <div className="flex items-center gap-3">
              <span className="text-xs text-slate-600 tabular-nums">
                Preview Sum:{" "}
                <strong className="font-mono text-slate-900">
                  {invoice.currency ? `${invoice.currency} ` : ""}
                  {previewSum}
                </strong>
              </span>
              <button
                type="button"
                onClick={() => {
                  setLinesDirty(true);
                  setLineItems((prev) => [
                    ...prev,
                    {
                      line_no: prev.length + 1,
                      description: "",
                      quantity: "1",
                      unit_price: "0.00",
                      amount: "0.00",
                    },
                  ]);
                }}
                className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <Plus className="h-3 w-3" aria-hidden="true" />
                Add row
              </button>
            </div>
          </div>

          <div className="overflow-x-auto rounded-lg border border-slate-200">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
                <tr>
                  <th className="px-2 py-1.5">#</th>
                  <th className="px-2 py-1.5">Description</th>
                  <th className="px-2 py-1.5">Qty</th>
                  <th className="px-2 py-1.5">Unit Price</th>
                  <th className="px-2 py-1.5">Amount</th>
                  <th className="px-2 py-1.5" />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {lineItems.map((li, idx) => (
                  <tr key={idx}>
                    <td className="px-2 py-1.5 tabular-nums text-slate-500">
                      {idx + 1}
                    </td>
                    <td className="px-2 py-1.5">
                      <input
                        type="text"
                        value={li.description ?? ""}
                        onChange={(e) => {
                          setLinesDirty(true);
                          const val = e.target.value;
                          setLineItems((prev) =>
                            prev.map((row, i) =>
                              i === idx ? { ...row, description: val } : row
                            )
                          );
                        }}
                        className="w-full min-w-[140px] rounded border border-slate-200 px-1.5 py-1"
                      />
                    </td>
                    <td className="px-2 py-1.5">
                      <input
                        type="text"
                        value={li.quantity ?? ""}
                        onChange={(e) => {
                          setLinesDirty(true);
                          const val = e.target.value;
                          setLineItems((prev) =>
                            prev.map((row, i) =>
                              i === idx ? { ...row, quantity: val } : row
                            )
                          );
                        }}
                        className="w-16 rounded border border-slate-200 px-1.5 py-1 tabular-nums"
                      />
                    </td>
                    <td className="px-2 py-1.5">
                      <input
                        type="text"
                        value={li.unit_price ?? ""}
                        onChange={(e) => {
                          setLinesDirty(true);
                          const val = e.target.value;
                          setLineItems((prev) =>
                            prev.map((row, i) =>
                              i === idx ? { ...row, unit_price: val } : row
                            )
                          );
                        }}
                        className="w-20 rounded border border-slate-200 px-1.5 py-1 tabular-nums"
                      />
                    </td>
                    <td className="px-2 py-1.5">
                      <input
                        type="text"
                        value={li.amount ?? ""}
                        onChange={(e) => {
                          setLinesDirty(true);
                          const val = e.target.value;
                          setLineItems((prev) =>
                            prev.map((row, i) =>
                              i === idx ? { ...row, amount: val } : row
                            )
                          );
                        }}
                        className="w-24 rounded border border-slate-200 px-1.5 py-1 tabular-nums"
                      />
                    </td>
                    <td className="px-2 py-1.5 text-right">
                      <button
                        type="button"
                        aria-label={`Remove line ${idx + 1}`}
                        onClick={() => {
                          setLinesDirty(true);
                          setLineItems((prev) => prev.filter((_, i) => i !== idx));
                        }}
                        className="rounded p-1 text-slate-400 hover:text-red-600"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </td>
                  </tr>
                ))}
                {lineItems.length === 0 && (
                  <tr>
                    <td colSpan={6} className="px-3 py-4 text-center text-slate-400">
                      No line items extracted.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 bg-slate-50 px-4 py-2.5">
        <input
          type="text"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="Correction reason (optional)"
          aria-label="Correction reason"
          className="min-w-[180px] flex-1 rounded border border-slate-300 bg-white px-2.5 py-1 text-xs"
        />
        <button
          type="submit"
          disabled={!hasChanges || isSaving}
          className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-40"
        >
          <Save className="h-3.5 w-3.5" aria-hidden="true" />
          {isSaving ? "Saving & Revalidating..." : "Save Corrections"}
        </button>
      </div>
    </form>
  );
}
