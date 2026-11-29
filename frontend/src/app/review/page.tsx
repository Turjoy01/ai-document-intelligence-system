"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, ExternalLink, XCircle } from "lucide-react";
import { api, ProblemError } from "@/lib/api";
import { formatMoney } from "@/lib/domain";
import { ConfidenceChip, SeverityBadge } from "@/components/StatusBadge";
import { EmptyState, ErrorState, LoadingSkeleton } from "@/components/States";
import { useToast } from "@/components/Providers";

export default function ReviewQueuePage() {
  const { pushError, pushToast } = useToast();
  const queryClient = useQueryClient();
  const [selectedIdx, setSelectedIdx] = useState(0);

  const queueQuery = useQuery({
    queryKey: ["review-queue"],
    queryFn: () => api.getReviewQueue(50),
  });

  const items = queueQuery.data?.items ?? [];

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (items.length === 0) return;
      if (e.key === "ArrowDown" || e.key === "j") {
        e.preventDefault();
        setSelectedIdx((i) => Math.min(items.length - 1, i + 1));
      } else if (e.key === "ArrowUp" || e.key === "k") {
        e.preventDefault();
        setSelectedIdx((i) => Math.max(0, i - 1));
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [items.length]);

  const handleDecision = async (
    invoiceId: string,
    decision: "approve" | "reject"
  ) => {
    try {
      await api.reviewInvoice(invoiceId, { decision, note: "", override: false });
      await queryClient.invalidateQueries({ queryKey: ["review-queue"] });
      pushToast({
        kind: "success",
        title: decision === "approve" ? "Approved" : "Rejected",
      });
    } catch (err) {
      if (err instanceof ProblemError && err.status === 409 && decision === "approve") {
        const note = window.prompt(
          "Unresolved error issues exist. Enter override note to approve:"
        );
        if (note?.trim()) {
          await api.reviewInvoice(invoiceId, {
            decision: "approve",
            override: true,
            note: note.trim(),
          });
          await queryClient.invalidateQueries({ queryKey: ["review-queue"] });
          pushToast({ kind: "success", title: "Approved with override" });
        }
        return;
      }
      pushError(err, "Review failed");
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Review Queue</h1>
          <p className="text-xs text-slate-500">
            Ordered by highest issue severity then lowest confidence · Use ↑/↓ or j/k
            to navigate
          </p>
        </div>
      </div>

      {queueQuery.isLoading ? (
        <LoadingSkeleton rows={5} />
      ) : queueQuery.isError ? (
        <ErrorState error={queueQuery.error} onRetry={() => queueQuery.refetch()} />
      ) : items.length === 0 ? (
        <EmptyState
          title="Review queue is empty"
          description="All extracted invoices have been reviewed or auto-approved."
        />
      ) : (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-xs text-slate-500">
              <tr>
                <th className="px-4 py-2.5 font-medium">Severity</th>
                <th className="px-4 py-2.5 font-medium">Invoice #</th>
                <th className="px-4 py-2.5 font-medium">Supplier</th>
                <th className="px-4 py-2.5 font-medium">Total</th>
                <th className="px-4 py-2.5 font-medium">Confidence</th>
                <th className="px-4 py-2.5 font-medium">Issues</th>
                <th className="px-4 py-2.5 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((row, idx) => {
                const inv = row.invoice;
                const active = idx === selectedIdx;
                return (
                  <tr
                    key={inv.id}
                    onClick={() => setSelectedIdx(idx)}
                    className={active ? "bg-slate-100/80" : "hover:bg-slate-50"}
                  >
                    <td className="px-4 py-3">
                      {row.max_severity ? (
                        <SeverityBadge severity={row.max_severity} />
                      ) : (
                        <span className="text-xs text-slate-400">—</span>
                      )}
                    </td>
                    <td className="px-4 py-3 font-mono text-xs font-medium text-slate-900">
                      {inv.invoice_number ?? "—"}
                    </td>
                    <td className="px-4 py-3 text-slate-700">
                      {inv.supplier_name ?? "—"}
                    </td>
                    <td className="px-4 py-3 tabular-nums font-medium text-slate-900">
                      {formatMoney(inv.total, inv.currency)}
                    </td>
                    <td className="px-4 py-3">
                      <ConfidenceChip confidence={inv.overall_confidence} />
                    </td>
                    <td className="px-4 py-3 tabular-nums text-xs text-slate-600">
                      {row.unresolved_issue_count}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex items-center justify-end gap-1.5">
                        <Link
                          href={`/documents/${inv.document_id}`}
                          className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-white"
                        >
                          <ExternalLink className="h-3 w-3" aria-hidden="true" />
                          Inspect
                        </Link>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            void handleDecision(inv.id, "approve");
                          }}
                          className="inline-flex items-center gap-1 rounded bg-emerald-700 px-2 py-1 text-xs font-medium text-white hover:bg-emerald-800"
                        >
                          <Check className="h-3 w-3" aria-hidden="true" />
                          Approve
                        </button>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            void handleDecision(inv.id, "reject");
                          }}
                          className="inline-flex items-center gap-1 rounded bg-red-700 px-2 py-1 text-xs font-medium text-white hover:bg-red-800"
                        >
                          <XCircle className="h-3 w-3" aria-hidden="true" />
                          Reject
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
