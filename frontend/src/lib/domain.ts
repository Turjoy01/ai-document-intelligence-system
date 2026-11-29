import Decimal from "decimal.js";
import type { DocStatus, IssueSeverity, ReviewStatus } from "./types";

export interface StatusBadgeMeta {
  label: string;
  className: string;
  pulse?: boolean;
  description: string;
}

const DOC_STATUS_MAP: Record<DocStatus, StatusBadgeMeta> = {
  queued: {
    label: "Queued",
    className: "bg-slate-100 text-slate-700 border-slate-300",
    description: "Waiting in worker queue",
  },
  processing: {
    label: "Processing",
    className: "bg-blue-50 text-blue-700 border-blue-300",
    pulse: true,
    description: "Extracting & analyzing document",
  },
  completed: {
    label: "Completed",
    className: "bg-emerald-50 text-emerald-700 border-emerald-300",
    description: "All checks passed",
  },
  completed_with_issues: {
    label: "Completed (Issues)",
    className: "bg-amber-50 text-amber-800 border-amber-300",
    description: "Completed with non-blocking warnings",
  },
  needs_review: {
    label: "Needs Review",
    className: "bg-orange-50 text-orange-800 border-orange-300",
    description: "Requires human verification",
  },
  failed: {
    label: "Failed",
    className: "bg-red-50 text-red-700 border-red-300",
    description: "Processing failed; check error code",
  },
};

export function getDocStatusMeta(status: DocStatus | string): StatusBadgeMeta {
  return (
    DOC_STATUS_MAP[status as DocStatus] ?? {
      label: status,
      className: "bg-slate-100 text-slate-700 border-slate-300",
      description: status,
    }
  );
}

export function isTerminalDocStatus(status: DocStatus | string): boolean {
  return (
    status === "completed" ||
    status === "completed_with_issues" ||
    status === "needs_review" ||
    status === "failed"
  );
}

const REVIEW_STATUS_MAP: Record<ReviewStatus, StatusBadgeMeta> = {
  auto_ok: {
    label: "Auto OK",
    className: "bg-emerald-50 text-emerald-700 border-emerald-300",
    description: "Passed automated validation",
  },
  needs_review: {
    label: "Needs Review",
    className: "bg-orange-50 text-orange-800 border-orange-300",
    description: "Flagged for human review",
  },
  reviewed: {
    label: "Reviewed",
    className: "bg-emerald-100 text-emerald-800 border-emerald-400",
    description: "Manually approved",
  },
  rejected: {
    label: "Rejected",
    className: "bg-red-50 text-red-700 border-red-300",
    description: "Manually rejected",
  },
};

export function getReviewStatusMeta(status: ReviewStatus | string): StatusBadgeMeta {
  return (
    REVIEW_STATUS_MAP[status as ReviewStatus] ?? {
      label: status,
      className: "bg-slate-100 text-slate-700 border-slate-300",
      description: status,
    }
  );
}

export interface ConfidenceMeta {
  level: "high" | "medium" | "low" | "unknown";
  label: string;
  className: string;
}

export function getConfidenceMeta(
  confidence: number | string | null | undefined
): ConfidenceMeta {
  const num =
    typeof confidence === "string"
      ? confidence.trim() === ""
        ? Number.NaN
        : Number(confidence)
      : confidence;
  if (num === null || num === undefined || Number.isNaN(num)) {
    return {
      level: "unknown",
      label: "N/A",
      className: "bg-slate-100 text-slate-600 border-slate-300",
    };
  }
  const pct = Math.round(num * 100);
  if (num >= 0.85) {
    return {
      level: "high",
      label: `${pct}%`,
      className: "bg-emerald-50 text-emerald-700 border-emerald-300",
    };
  }
  if (num >= 0.6) {
    return {
      level: "medium",
      label: `${pct}%`,
      className: "bg-amber-50 text-amber-800 border-amber-300",
    };
  }
  return {
    level: "low",
    label: `${pct}%`,
    className: "bg-red-50 text-red-700 border-red-300",
  };
}

export function getSeverityClass(severity: IssueSeverity | string): string {
  switch (severity) {
    case "error":
      return "bg-red-50 text-red-700 border-red-300";
    case "warning":
      return "bg-amber-50 text-amber-800 border-amber-300";
    default:
      return "bg-sky-50 text-sky-700 border-sky-300";
  }
}

export function sumLineItemsDecimal(
  items: Array<{ amount?: string | number | null }>
): string {
  let acc = new Decimal(0);
  for (const item of items) {
    if (item.amount === null || item.amount === undefined) continue;
    const raw = String(item.amount).trim();
    if (!raw) continue;
    try {
      acc = acc.plus(new Decimal(raw));
    } catch {
      // Ignore malformed draft cell while typing
    }
  }
  return acc.toFixed(2);
}

export function formatMoney(
  amount: string | number | null | undefined,
  currency?: string | null
): string {
  if (amount === null || amount === undefined || amount === "") return "—";
  const str = String(amount);
  return currency ? `${currency} ${str}` : str;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatDurationMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(2)} s`;
}
