export type DocStatus =
  | "queued"
  | "processing"
  | "completed"
  | "completed_with_issues"
  | "needs_review"
  | "failed";

export type ReviewStatus = "auto_ok" | "needs_review" | "reviewed" | "rejected";

export const TERMINAL_DOC_STATUSES: ReadonlySet<string> = new Set([
  "completed",
  "completed_with_issues",
  "needs_review",
  "failed",
]);

export interface StatusMeta {
  label: string;
  className: string;
  animated?: boolean;
}

export function getDocumentStatusMeta(status: string): StatusMeta {
  switch (status) {
    case "queued":
      return { label: "Queued", className: "bg-slate-100 text-slate-700 border-slate-300" };
    case "processing":
      return {
        label: "Processing",
        className: "bg-blue-50 text-blue-700 border-blue-300",
        animated: true,
      };
    case "completed":
      return { label: "Completed", className: "bg-emerald-50 text-emerald-700 border-emerald-300" };
    case "completed_with_issues":
      return {
        label: "With Issues",
        className: "bg-amber-50 text-amber-800 border-amber-300",
      };
    case "needs_review":
      return {
        label: "Needs Review",
        className: "bg-orange-50 text-orange-800 border-orange-300",
      };
    case "failed":
      return { label: "Failed", className: "bg-red-50 text-red-700 border-red-300" };
    default:
      return { label: status, className: "bg-slate-100 text-slate-700 border-slate-300" };
  }
}

export function getReviewStatusMeta(status: string): StatusMeta {
  switch (status) {
    case "auto_ok":
      return { label: "Auto OK", className: "bg-emerald-50 text-emerald-700 border-emerald-300" };
    case "needs_review":
      return {
        label: "Needs Review",
        className: "bg-orange-50 text-orange-800 border-orange-300",
      };
    case "reviewed":
      return { label: "Reviewed", className: "bg-blue-50 text-blue-700 border-blue-300" };
    case "rejected":
      return { label: "Rejected", className: "bg-red-50 text-red-700 border-red-300" };
    default:
      return { label: status, className: "bg-slate-100 text-slate-700 border-slate-300" };
  }
}

export interface ConfidenceMeta {
  tier: "high" | "medium" | "low" | "none";
  label: string;
  className: string;
}

export function getConfidenceMeta(confidence: number | null | undefined): ConfidenceMeta {
  if (confidence === null || confidence === undefined || Number.isNaN(confidence)) {
    return { tier: "none", label: "N/A", className: "bg-slate-100 text-slate-600 border-slate-300" };
  }
  const pct = `${Math.round(confidence * 100)}%`;
  if (confidence >= 0.85) {
    return {
      tier: "high",
      label: pct,
      className: "bg-emerald-50 text-emerald-700 border-emerald-300",
    };
  }
  if (confidence >= 0.6) {
    return {
      tier: "medium",
      label: pct,
      className: "bg-amber-50 text-amber-800 border-amber-300",
    };
  }
  return { tier: "low", label: pct, className: "bg-red-50 text-red-700 border-red-300" };
}

export function formatBytes(bytes: number | null | undefined): string {
  if (!bytes && bytes !== 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString();
}
