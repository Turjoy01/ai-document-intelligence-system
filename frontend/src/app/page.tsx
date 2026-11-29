"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Upload } from "lucide-react";
import { api } from "@/lib/api";
import { formatDurationMs } from "@/lib/domain";
import { StatusBadge } from "@/components/StatusBadge";
import { EmptyState, ErrorState, LoadingSkeleton } from "@/components/States";

export default function DashboardPage() {
  const statsQuery = useQuery({
    queryKey: ["stats"],
    queryFn: api.getStats,
    refetchInterval: 10_000,
  });

  const recentQuery = useQuery({
    queryKey: ["documents", "recent"],
    queryFn: () => api.listDocuments({ limit: 8 }),
    refetchInterval: 10_000,
  });

  if (statsQuery.isLoading) {
    return (
      <div className="space-y-6">
        <h1 className="text-xl font-semibold">Dashboard</h1>
        <LoadingSkeleton rows={5} />
      </div>
    );
  }

  if (statsQuery.isError) {
    return <ErrorState error={statsQuery.error} onRetry={() => statsQuery.refetch()} />;
  }

  const stats = statsQuery.data!;
  const byStatus = stats.documents_by_status || {};
  const processingCount = (byStatus.queued ?? 0) + (byStatus.processing ?? 0);
  const needsReviewCount = byStatus.needs_review ?? 0;
  const failedCount = byStatus.failed ?? 0;
  const queueDepthTotal = Object.values(stats.queue_depth ?? {}).reduce(
    (sum, n) => sum + n,
    0
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">System Health</h1>
          <p className="text-xs text-slate-500">
            Live pipeline metrics and recent document activity
          </p>
        </div>
        <Link
          href="/upload"
          className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3.5 py-2 text-sm font-medium text-white hover:bg-slate-800"
        >
          <Upload className="h-4 w-4" aria-hidden="true" />
          Upload Documents
        </Link>
      </div>

      <section className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6">
        <StatCard label="Total Documents" value={stats.total_documents} />
        <StatCard label="In Progress" value={processingCount} accent="text-blue-700" />
        <StatCard label="Needs Review" value={needsReviewCount} accent="text-orange-700" />
        <StatCard label="Failed" value={failedCount} accent="text-red-700" />
        <StatCard
          label="Success Rate"
          value={`${(stats.success_rate * 100).toFixed(1)}%`}
          accent="text-emerald-700"
        />
        <StatCard label="Queue Depth" value={queueDepthTotal} />
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <section className="rounded-xl border border-slate-200 bg-white p-4 lg:col-span-2">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900">Recent Documents</h2>
            <Link
              href="/documents"
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-600 hover:text-slate-900"
            >
              View all <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
          {recentQuery.isLoading ? (
            <LoadingSkeleton rows={4} />
          ) : recentQuery.isError ? (
            <ErrorState error={recentQuery.error} onRetry={() => recentQuery.refetch()} />
          ) : recentQuery.data!.items.length === 0 ? (
            <EmptyState
              title="No documents yet"
              description="Upload a PDF, image, or spreadsheet to start processing."
            />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-slate-200 text-xs text-slate-500">
                  <tr>
                    <th className="py-2 pr-3 font-medium">Filename</th>
                    <th className="py-2 pr-3 font-medium">Kind</th>
                    <th className="py-2 pr-3 font-medium">Status</th>
                    <th className="py-2 pr-3 font-medium">Progress</th>
                    <th className="py-2 font-medium">Uploaded</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {recentQuery.data!.items.map((doc) => (
                    <tr key={doc.id} className="hover:bg-slate-50">
                      <td className="py-2.5 pr-3 font-medium">
                        <Link
                          href={`/documents/${doc.id}`}
                          className="text-slate-900 hover:underline"
                        >
                          {doc.original_name}
                        </Link>
                      </td>
                      <td className="py-2.5 pr-3 uppercase text-xs text-slate-600">
                        {doc.kind}
                      </td>
                      <td className="py-2.5 pr-3">
                        <StatusBadge status={doc.status} errorCode={doc.error_code} />
                      </td>
                      <td className="py-2.5 pr-3 tabular-nums text-xs text-slate-600">
                        {doc.progress}%
                      </td>
                      <td className="py-2.5 text-xs text-slate-500 tabular-nums">
                        {new Date(doc.uploaded_at).toLocaleString()}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <div className="space-y-6">
          <section className="rounded-xl border border-slate-200 bg-white p-4">
            <h2 className="mb-3 text-sm font-semibold text-slate-900">
              Stage Durations (avg / p95)
            </h2>
            {stats.stage_durations.length === 0 ? (
              <p className="text-xs text-slate-500">No stage timings recorded yet.</p>
            ) : (
              <ul className="space-y-2 text-xs">
                {stats.stage_durations.map((s) => (
                  <li
                    key={s.stage}
                    className="flex items-center justify-between border-b border-slate-100 pb-1.5 last:border-0"
                  >
                    <span className="font-mono text-slate-700">{s.stage}</span>
                    <span className="tabular-nums text-slate-600">
                      {formatDurationMs(s.avg_ms)} / {formatDurationMs(s.p95_ms)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="rounded-xl border border-slate-200 bg-white p-4">
            <h2 className="mb-3 text-sm font-semibold text-slate-900">Top Error Codes</h2>
            {stats.top_error_codes.length === 0 ? (
              <p className="text-xs text-slate-500">No errors recorded.</p>
            ) : (
              <ul className="space-y-2 text-xs">
                {stats.top_error_codes.map((e) => (
                  <li key={e.error_code} className="flex items-center justify-between">
                    <span className="rounded bg-red-50 px-1.5 py-0.5 font-mono text-red-700">
                      {e.error_code}
                    </span>
                    <span className="font-semibold tabular-nums text-slate-700">
                      {e.count}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}

function StatCard({
  label,
  value,
  accent = "text-slate-900",
}: {
  label: string;
  value: string | number;
  accent?: string;
}) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4">
      <p className="text-xs font-medium text-slate-500">{label}</p>
      <p className={`mt-1 text-2xl font-semibold tabular-nums ${accent}`}>{value}</p>
    </div>
  );
}
