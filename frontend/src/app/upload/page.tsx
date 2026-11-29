"use client";

import { useState } from "react";
import Link from "next/link";
import { useDropzone } from "react-dropzone";
import { useQuery } from "@tanstack/react-query";
import { RefreshCw, Trash2, UploadCloud } from "lucide-react";
import { api } from "@/lib/api";
import { formatBytes } from "@/lib/domain";
import { useUploadQueue } from "@/lib/hooks";
import { StatusBadge } from "@/components/StatusBadge";
import { useToast } from "@/components/Providers";

export default function UploadPage() {
  const { pushError, pushToast } = useToast();
  const [dedupe, setDedupe] = useState(true);

  const configQuery = useQuery({
    queryKey: ["config-public"],
    queryFn: api.getPublicConfig,
  });

  const { entries, isUploading, enqueueFiles, retryDocument, clearCompleted } =
    useUploadQueue(configQuery.data);

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop: (acceptedFiles) => {
      if (acceptedFiles.length > 0) {
        void enqueueFiles(acceptedFiles, dedupe);
      }
    },
    multiple: true,
  });

  const handleRetry = async (docId: string) => {
    try {
      await retryDocument(docId);
      pushToast({ kind: "info", title: "Reprocessing queued" });
    } catch (err) {
      pushError(err, "Retry failed");
    }
  };

  const acceptedTypes =
    configQuery.data?.accepted_types?.join(", ") ??
    "PDF, JPG, PNG, TIFF, XLSX, XLS, CSV";
  const maxFileMb = configQuery.data?.max_file_mb ?? 100;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Upload Documents</h1>
          <p className="text-xs text-slate-500">
            Accepted: {acceptedTypes} · Max {maxFileMb} MB per file
          </p>
        </div>
        <label className="inline-flex items-center gap-2 text-xs text-slate-700">
          <input
            type="checkbox"
            checked={dedupe}
            onChange={(e) => setDedupe(e.target.checked)}
            className="h-4 w-4 rounded border-slate-300"
          />
          Detect duplicate files (SHA-256)
        </label>
      </div>

      <div
        {...getRootProps()}
        className={`flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-14 text-center transition-colors ${
          isDragActive
            ? "border-slate-900 bg-slate-100"
            : "border-slate-300 bg-white hover:border-slate-400"
        }`}
      >
        <input {...getInputProps()} aria-label="Upload documents" />
        <UploadCloud className="h-10 w-10 text-slate-400" aria-hidden="true" />
        <p className="mt-3 text-sm font-medium text-slate-900">
          {isDragActive
            ? "Drop files to upload"
            : "Drag and drop files here, or click to browse"}
        </p>
        <p className="mt-1 text-xs text-slate-500">
          Multi-file batches supported. Invalid files are rejected individually.
        </p>
        {isUploading && (
          <p className="mt-2 text-xs font-medium text-blue-700">Uploading batch...</p>
        )}
      </div>

      {entries.length > 0 && (
        <section className="rounded-xl border border-slate-200 bg-white">
          <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
            <h2 className="text-sm font-semibold text-slate-900">
              Upload Queue ({entries.length})
            </h2>
            <button
              type="button"
              onClick={clearCompleted}
              className="inline-flex items-center gap-1 text-xs text-slate-600 hover:text-slate-900"
            >
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
              Clear finished
            </button>
          </div>
          <ul className="divide-y divide-slate-100">
            {entries.map((entry) => (
              <li
                key={entry.localId}
                className="flex flex-wrap items-center justify-between gap-4 px-4 py-3"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    {entry.documentId ? (
                      <Link
                        href={`/documents/${entry.documentId}`}
                        className="truncate text-sm font-medium text-slate-900 hover:underline"
                      >
                        {entry.filename}
                      </Link>
                    ) : (
                      <span className="truncate text-sm font-medium text-slate-900">
                        {entry.filename}
                      </span>
                    )}
                    <span className="text-xs text-slate-400 tabular-nums">
                      {formatBytes(entry.sizeBytes)}
                    </span>
                    {entry.duplicateOf && (
                      <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[11px] font-medium text-amber-800">
                        Duplicate
                      </span>
                    )}
                  </div>
                  {entry.errorMessage && (
                    <p className="mt-0.5 text-xs text-red-700">
                      {entry.errorCode ? `[${entry.errorCode}] ` : ""}
                      {entry.errorMessage}
                    </p>
                  )}
                  {entry.currentStage && entry.status === "processing" && (
                    <p className="mt-0.5 text-xs text-slate-500">
                      Stage: <span className="font-mono">{entry.currentStage}</span>
                    </p>
                  )}
                </div>

                <div className="flex items-center gap-3">
                  <div className="w-28">
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                      <div
                        className={`h-full transition-all ${
                          entry.status === "failed" || entry.status === "rejected"
                            ? "bg-red-500"
                            : "bg-slate-900"
                        }`}
                        style={{ width: `${entry.progress}%` }}
                      />
                    </div>
                  </div>
                  <span className="w-10 text-right text-xs tabular-nums text-slate-600">
                    {entry.progress}%
                  </span>
                  {entry.status === "rejected" ? (
                    <span className="rounded-full border border-red-300 bg-red-50 px-2.5 py-0.5 text-xs font-medium text-red-700">
                      Rejected
                    </span>
                  ) : entry.status === "uploading" || entry.status === "pending" ? (
                    <span className="rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-xs font-medium text-blue-700">
                      Uploading
                    </span>
                  ) : (
                    <StatusBadge status={entry.status} errorCode={entry.errorCode} />
                  )}
                  {entry.status === "failed" && entry.documentId && (
                    <button
                      type="button"
                      onClick={() => handleRetry(entry.documentId!)}
                      className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      <RefreshCw className="h-3 w-3" aria-hidden="true" />
                      Retry
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
