import type { DocumentUploadItem, PublicConfigResponse, RejectedFileItem } from "./types";

export interface UploadQueueEntry {
  localId: string;
  filename: string;
  sizeBytes: number;
  status:
    | "pending"
    | "uploading"
    | "queued"
    | "processing"
    | "completed"
    | "completed_with_issues"
    | "needs_review"
    | "failed"
    | "rejected";
  progress: number;
  documentId?: string;
  duplicateOf?: string | null;
  currentStage?: string | null;
  errorCode?: string | null;
  errorMessage?: string | null;
}

const ACCEPTED_EXTS = new Set([
  ".pdf",
  ".jpg",
  ".jpeg",
  ".png",
  ".tif",
  ".tiff",
  ".xlsx",
  ".xls",
  ".csv",
]);

export function precheckFile(
  file: { name: string; size: number },
  config?: PublicConfigResponse | null
): { ok: true } | { ok: false; errorCode: string; message: string } {
  if (file.size === 0) {
    return { ok: false, errorCode: "EMPTY_FILE", message: "File is empty (0 bytes)" };
  }
  const maxMb = config?.max_file_mb ?? 100;
  if (file.size > maxMb * 1024 * 1024) {
    return {
      ok: false,
      errorCode: "FILE_TOO_LARGE",
      message: `Exceeds max size of ${maxMb} MB`,
    };
  }
  const dot = file.name.lastIndexOf(".");
  const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
  if (!ACCEPTED_EXTS.has(ext)) {
    return {
      ok: false,
      errorCode: "UNSUPPORTED_FILE_TYPE",
      message: `Unsupported extension "${ext || "none"}"`,
    };
  }
  return { ok: true };
}

export function applyUploadResponse(
  entries: UploadQueueEntry[],
  accepted: DocumentUploadItem[],
  rejected: RejectedFileItem[]
): UploadQueueEntry[] {
  const acceptedMap = new Map(accepted.map((a) => [a.filename, a]));
  const rejectedMap = new Map(rejected.map((r) => [r.filename, r]));

  return entries.map((entry) => {
    if (entry.status !== "uploading") return entry;
    const acc = acceptedMap.get(entry.filename);
    if (acc) {
      return {
        ...entry,
        status: "queued",
        documentId: acc.document_id,
        duplicateOf: acc.duplicate_of ?? null,
        progress: 5,
      };
    }
    const rej = rejectedMap.get(entry.filename);
    if (rej) {
      return {
        ...entry,
        status: "rejected",
        errorCode: rej.error_code,
        errorMessage: rej.message,
        progress: 0,
      };
    }
    return entry;
  });
}

export function applyStatusUpdate(
  entries: UploadQueueEntry[],
  documentId: string,
  update: {
    status: UploadQueueEntry["status"];
    progress: number;
    currentStage?: string | null;
    errorCode?: string | null;
  }
): UploadQueueEntry[] {
  return entries.map((entry) =>
    entry.documentId === documentId
      ? {
          ...entry,
          status: update.status,
          progress: update.progress,
          currentStage: update.currentStage ?? entry.currentStage,
          errorCode: update.errorCode ?? entry.errorCode,
        }
      : entry
  );
}
