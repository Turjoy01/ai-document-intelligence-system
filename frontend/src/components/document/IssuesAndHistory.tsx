"use client";

import { formatDurationMs } from "@/lib/domain";
import type {
  CorrectionResponse,
  ProcessingEventItem,
  ValidationIssueResponse,
} from "@/lib/types";
import { SeverityBadge } from "@/components/StatusBadge";

interface IssuesAndHistoryProps {
  issues: ValidationIssueResponse[];
  events: ProcessingEventItem[];
  corrections: CorrectionResponse[];
  onSelectIssueField: (field: string | null | undefined) => void;
}

export function IssuesAndHistory({
  issues,
  events,
  corrections,
  onSelectIssueField,
}: IssuesAndHistoryProps) {
  return (
    <div className="flex h-full flex-col gap-4 overflow-auto rounded-xl border border-slate-200 bg-white p-4">
      <section>
        <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-600">
          Validation Issues ({issues.length})
        </h3>
        {issues.length === 0 ? (
          <p className="text-xs text-slate-500">No validation issues.</p>
        ) : (
          <ul className="space-y-2">
            {issues.map((issue) => (
              <li key={issue.id}>
                <button
                  type="button"
                  onClick={() => onSelectIssueField(issue.field)}
                  className="w-full rounded-lg border border-slate-200 p-2.5 text-left hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-slate-400"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5">
                      <SeverityBadge severity={issue.severity} />
                      <span className="font-mono text-xs font-semibold text-slate-800">
                        {issue.rule_code}
                      </span>
                    </div>
                    {issue.resolved && (
                      <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-medium text-emerald-800">
                        Resolved
                      </span>
                    )}
                  </div>
                  <p className="mt-1 text-xs text-slate-700">{issue.message}</p>
                  {(issue.expected || issue.actual) && (
                    <div className="mt-1.5 grid grid-cols-2 gap-2 rounded bg-slate-50 p-1.5 font-mono text-[11px] text-slate-600">
                      <span>Expected: {issue.expected ?? "—"}</span>
                      <span>Actual: {issue.actual ?? "—"}</span>
                    </div>
                  )}
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="border-t border-slate-200 pt-3">
        <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-600">
          Processing Timeline ({events.length})
        </h3>
        {events.length === 0 ? (
          <p className="text-xs text-slate-500">No events recorded.</p>
        ) : (
          <ul className="space-y-1.5 text-xs">
            {events.map((ev) => (
              <li
                key={ev.id}
                className="flex items-center justify-between rounded border border-slate-100 bg-slate-50/70 px-2 py-1.5"
              >
                <div>
                  <span className="font-mono font-medium text-slate-800">
                    {ev.stage}
                  </span>
                  <span className="ml-2 text-[11px] text-slate-500">
                    ({ev.status})
                  </span>
                </div>
                <span className="tabular-nums text-[11px] text-slate-600">
                  {formatDurationMs(ev.duration_ms)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="border-t border-slate-200 pt-3">
        <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-600">
          Corrections Audit ({corrections.length})
        </h3>
        {corrections.length === 0 ? (
          <p className="text-xs text-slate-500">No manual corrections yet.</p>
        ) : (
          <ul className="space-y-2 text-xs">
            {corrections.map((c) => (
              <li key={c.id} className="rounded border border-slate-200 p-2">
                <div className="flex items-center justify-between">
                  <span className="font-mono font-medium text-slate-800">{c.field}</span>
                  <span className="text-[11px] text-slate-500">
                    {new Date(c.corrected_at).toLocaleString()}
                  </span>
                </div>
                <p className="mt-0.5 font-mono text-[11px] text-slate-600">
                  {c.old_value ?? "null"} → {c.new_value ?? "null"}
                </p>
                {c.reason && (
                  <p className="mt-0.5 text-[11px] text-slate-500">{c.reason}</p>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
