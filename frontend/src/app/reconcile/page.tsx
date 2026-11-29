"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { GitCompare } from "lucide-react";
import { api } from "@/lib/api";
import type { ReconciliationRunResponse } from "@/lib/types";
import { EmptyState, ErrorState, LoadingSkeleton } from "@/components/States";
import { useToast } from "@/components/Providers";

export default function ReconcilePage() {
  const { pushError, pushToast } = useToast();
  const [leftId, setLeftId] = useState("");
  const [rightId, setRightId] = useState("");
  const [comparisonType, setComparisonType] = useState<"pdf_to_pdf" | "pdf_to_excel">(
    "pdf_to_excel"
  );
  const [tolerance, setTolerance] = useState("0.01");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<ReconciliationRunResponse | null>(null);

  const docsQuery = useQuery({
    queryKey: ["documents", "reconcile-picker"],
    queryFn: () => api.listDocuments({ limit: 100 }),
  });

  const handleRun = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!leftId || !rightId) return;
    setRunning(true);
    try {
      const { run_id } = await api.runReconciliation({
        left_document_ids: [leftId],
        right_document_ids: [rightId],
        comparison_type: comparisonType,
        tolerance,
      });
      const res = await api.getReconciliationRun(run_id);
      setResult(res as unknown as ReconciliationRunResponse);
      pushToast({ kind: "success", title: "Reconciliation completed" });
    } catch (err) {
      pushError(err, "Reconciliation failed");
    } finally {
      setRunning(false);
    }
  };

  const docs = docsQuery.data?.items ?? [];

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">
          Cross-Document Reconciliation
        </h1>
        <p className="text-xs text-slate-500">
          Compare extracted invoices across PDF and spreadsheet sources
        </p>
      </div>

      {docsQuery.isLoading ? (
        <LoadingSkeleton rows={3} />
      ) : docsQuery.isError ? (
        <ErrorState error={docsQuery.error} onRetry={() => docsQuery.refetch()} />
      ) : (
        <form
          onSubmit={handleRun}
          className="grid grid-cols-1 gap-3 rounded-xl border border-slate-200 bg-white p-4 sm:grid-cols-5"
        >
          <select
            value={leftId}
            onChange={(e) => setLeftId(e.target.value)}
            aria-label="Left document"
            required
            className="rounded border border-slate-300 px-2.5 py-2 text-xs"
          >
            <option value="">Select left document...</option>
            {docs.map((d) => (
              <option key={d.id} value={d.id}>
                {d.original_name} ({d.kind})
              </option>
            ))}
          </select>

          <select
            value={rightId}
            onChange={(e) => setRightId(e.target.value)}
            aria-label="Right document"
            required
            className="rounded border border-slate-300 px-2.5 py-2 text-xs"
          >
            <option value="">Select right document...</option>
            {docs.map((d) => (
              <option key={d.id} value={d.id}>
                {d.original_name} ({d.kind})
              </option>
            ))}
          </select>

          <select
            value={comparisonType}
            onChange={(e) =>
              setComparisonType(e.target.value as "pdf_to_pdf" | "pdf_to_excel")
            }
            aria-label="Comparison type"
            className="rounded border border-slate-300 px-2.5 py-2 text-xs"
          >
            <option value="pdf_to_excel">PDF vs Excel/CSV</option>
            <option value="pdf_to_pdf">PDF vs PDF</option>
          </select>

          <input
            type="text"
            value={tolerance}
            onChange={(e) => setTolerance(e.target.value)}
            aria-label="Tolerance"
            placeholder="0.01"
            className="rounded border border-slate-300 px-2.5 py-2 text-xs tabular-nums"
          />

          <button
            type="submit"
            disabled={running || !leftId || !rightId}
            className="inline-flex items-center justify-center gap-1.5 rounded-md bg-slate-900 px-4 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            <GitCompare className="h-4 w-4" aria-hidden="true" />
            {running ? "Running..." : "Run Reconcile"}
          </button>
        </form>
      )}

      {!result ? (
        <EmptyState
          title="No reconciliation run selected"
          description="Choose a left and right document above and click Run Reconcile."
        />
      ) : (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
              <tr>
                <th className="px-4 py-2.5 font-medium">Key</th>
                <th className="px-4 py-2.5 font-medium">Status</th>
                <th className="px-4 py-2.5 font-medium">Field Diffs</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {result.items.map((item) => (
                <tr key={item.key}>
                  <td className="px-4 py-3 font-mono font-medium text-slate-900">
                    {item.key}
                  </td>
                  <td className="px-4 py-3">
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${
                        item.status === "match"
                          ? "border-emerald-300 bg-emerald-50 text-emerald-700"
                          : item.status === "mismatch"
                            ? "border-red-300 bg-red-50 text-red-700"
                            : "border-amber-300 bg-amber-50 text-amber-800"
                      }`}
                    >
                      {item.status}
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    {item.diffs.length === 0 ? (
                      <span className="text-slate-400">No field differences</span>
                    ) : (
                      <ul className="space-y-1 font-mono">
                        {item.diffs.map((d) => (
                          <li
                            key={d.field}
                            className={d.matched ? "text-slate-600" : "text-red-700"}
                          >
                            {d.field}: {d.left_value ?? "—"} vs{" "}
                            {d.right_value ?? "—"}{" "}
                            {d.difference ? `(diff ${d.difference})` : ""}
                          </li>
                        ))}
                      </ul>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
