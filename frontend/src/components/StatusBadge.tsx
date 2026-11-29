import {
  getConfidenceMeta,
  getDocStatusMeta,
  getReviewStatusMeta,
  getSeverityClass,
} from "@/lib/domain";

export function StatusBadge({
  status,
  errorCode,
}: {
  status: string;
  errorCode?: string | null;
}) {
  const meta = getDocStatusMeta(status);
  return (
    <span
      title={errorCode ? `${meta.description} (${errorCode})` : meta.description}
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${meta.className}`}
    >
      {meta.pulse && (
        <span
          className="h-1.5 w-1.5 animate-pulse rounded-full bg-blue-600"
          aria-hidden="true"
        />
      )}
      <span>{meta.label}</span>
      {errorCode && (
        <span className="font-mono text-[10px] opacity-80">[{errorCode}]</span>
      )}
    </span>
  );
}

export function ReviewBadge({ status }: { status: string }) {
  const meta = getReviewStatusMeta(status);
  return (
    <span
      title={meta.description}
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium ${meta.className}`}
    >
      {meta.label}
    </span>
  );
}

export function ConfidenceChip({
  confidence,
}: {
  confidence: number | string | null | undefined;
}) {
  const meta = getConfidenceMeta(confidence);
  return (
    <span
      className={`inline-flex items-center rounded border px-1.5 py-0.5 font-mono text-[11px] font-medium tabular-nums ${meta.className}`}
      title={`Extraction confidence: ${meta.label}`}
    >
      {meta.label}
    </span>
  );
}

export function SeverityBadge({ severity }: { severity: string }) {
  return (
    <span
      className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[11px] font-semibold uppercase ${getSeverityClass(severity)}`}
    >
      {severity}
    </span>
  );
}
