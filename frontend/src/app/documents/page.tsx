"use client";

import { useState } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw, Upload } from "lucide-react";
import { api } from "@/lib/api";
import { formatBytes } from "@/lib/domain";
import { StatusBadge } from "@/components/StatusBadge";
import { EmptyState, ErrorState, LoadingSkeleton } from "@/components/States";
import { useToast } from "@/components/Providers";

export default function DocumentsPage() {
  const { pushError, pushToast } = useToast();
  const queryClient = useQueryClient();

  const [status, setStatus] = useState("");
  const [kind, setKind] = useState("");
  const [q, setQ] = useState("");
  const [cursor, setCursor] = useState<string | undefined>(undefined);
  const [bulkBusy, setBulkBusy] = useState(false);

  const docsQuery = useQuery({
    queryKey: ["documents", { status, kind, q, cursor }],
    queryFn: () =>
      api.listDocuments({
        status: status || undefined,
        kind: kind || undefined,
        q: q || undefined,
        limit: 25,
        cursor,
      }),
  });

  const handleBulkReprocessFailed = async () => {
    const failedDocs = (docsQuery.data?.items ?? []).filter(
      (d) => d.status === "failed"
    );
    if (failedDocs.length === 0) return;
    setBulkBusy(true);
    try {
      await Promise.all(
        failedDocs.map((d) =>
          api.reprocessDocument(d.id, { from_stage: "auto", force_ocr: false })
        )
      );
      pushToast({
        kind: "success",
        title: `Queued ${failedDocs.length} failed document(s) for reprocess`,
      });
      await queryClient.invalidateQueries({ queryKey: ["documents"] });
    } catch (err) {
      pushError(err, "Bulk reprocess failed");
    } finally {
      setBulkBusy(false);
    }
  };

  const items = docsQuery.data?.items ?? [];
  const failedCount = items.filter((d) => d.status === "failed").length;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-semibold text-slate-900">Documents</h1>
        <div className="flex items-center gap-2">
          {failedCount > 0 && (
            <button
              type="button"
              disabled={bulkBusy}
              onClick={handleBulkReprocessFailed}
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              Reprocess {failedCount} failed
            </button>
          )}
          <Link
            href="/upload"
            className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
          >
            <Upload className="h-3.5 w-3.5" aria-hidden="true" />
            Upload
          </Link>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white p-3">
        <input
          type="search"
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setCursor(undefined);
          }}
          placeholder="Filter by filename..."
          aria-label="Filter by filename"
          className="w-60 rounded-md border border-slate-300 px-3 py-1.5 text-sm focus:border-slate-500 focus:outline-none"
        />
        <select
          value={status}
          onChange={(e) => {
            setStatus(e.target.value);
            setCursor(undefined);
          }}
          aria-label="Filter by status"
          className="rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
        >
          <option value="">All statuses</option>
          <option value="queued">Queued</option>
          <option value="processing">Processing</option>
          <option value="completed">Completed</option>
          <option value="completed_with_issues">Completed (Issues)</option>
          <option value="needs_review">Needs Review</option>
          <option value="failed">Failed</option>
        </select>
        <select
          value={kind}
          onChange={(e) => {
            setKind(e.target.value);
            setCursor(undefined);
          }}
          aria-label="Filter by file kind"
          className="rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
        >
          <option value="">All kinds</option>
          <option value="pdf">PDF</option>
          <option value="image">Image</option>
          <option value="xlsx">XLSX</option>
          <option value="xls">XLS</option>
          <option value="csv">CSV</option>
        </select>
      </div>

      {docsQuery.isLoading ? (
        <LoadingSkeleton rows={6} />
      ) : docsQuery.isError ? (
        <ErrorState error={docsQuery.error} onRetry={() => docsQuery.refetch()} />
      ) : items.length === 0 ? (
        <EmptyState
          title="No documents match your filters"
          description="Try clearing filters or upload new documents."
        />
      ) : (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-xs text-slate-500">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Filename</th>
                  <th className="px-4 py-2.5 font-medium">Kind</th>
                  <th className="px-4 py-2.5 font-medium">Pages</th>
                  <th className="px-4 py-2.5 font-medium">Size</th>
                  <th className="px-4 py-2.5 font-medium">Status</th>
                  <th className="px-4 py-2.5 font-medium">Stage</th>
                  <th className="px-4 py-2.5 font-medium">Uploaded</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {items.map((doc) => (
                  <tr key={doc.id} className="hover:bg-slate-50">
                    <td className="px-4 py-3 font-medium">
                      <Link
                        href={`/documents/${doc.id}`}
                        className="text-slate-900 hover:underline"
                      >
                        {doc.original_name}
                      </Link>
                    </td>
                    <td className="px-4 py-3 text-xs uppercase text-slate-600">
                      {doc.kind}
                    </td>
                    <td className="px-4 py-3 tabular-nums text-xs text-slate-600">
                      {doc.page_count ?? "—"}
                    </td>
                    <td className="px-4 py-3 tabular-nums text-xs text-slate-600">
                      {formatBytes(doc.size_bytes)}
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge status={doc.status} errorCode={doc.error_code} />
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-500">
                      {doc.current_stage ?? "—"}
                    </td>
                    <td className="px-4 py-3 tabular-nums text-xs text-slate-500">
                      {new Date(doc.uploaded_at).toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {docsQuery.data?.next_cursor && (
            <div className="flex justify-end border-t border-slate-200 px-4 py-2.5">
              <button
                type="button"
                onClick={() => setCursor(docsQuery.data!.next_cursor ?? undefined)}
                className="rounded-md border border-slate-300 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                Next page
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
