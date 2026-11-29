"use client";

import { useCallback, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import { isTerminalDocStatus } from "./domain";
import {
  applyStatusUpdate,
  applyUploadResponse,
  precheckFile,
  type UploadQueueEntry,
} from "./uploadQueue";
import type { PublicConfigResponse } from "./types";

export function useDocumentStatus(documentId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ["document-status", documentId],
    queryFn: () => api.getDocumentStatus(documentId!),
    enabled: Boolean(documentId) && enabled,
    refetchInterval: (query) => {
      const data = query.state.data;
      if (!data) return 2000;
      if (isTerminalDocStatus(data.status)) return false;
      return data.status === "queued" ? 3000 : 2000;
    },
  });
}

export function useUploadQueue(config?: PublicConfigResponse | null) {
  const [entries, setEntries] = useState<UploadQueueEntry[]>([]);
  const [isUploading, setIsUploading] = useState(false);

  const enqueueFiles = useCallback(
    async (files: File[], dedupe = true) => {
      const prechecked: UploadQueueEntry[] = [];
      const validFiles: File[] = [];

      for (const file of files) {
        const localId = `${file.name}-${file.size}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
        const check = precheckFile(file, config);
        if (!check.ok) {
          prechecked.push({
            localId,
            filename: file.name,
            sizeBytes: file.size,
            status: "rejected",
            progress: 0,
            errorCode: check.errorCode,
            errorMessage: check.message,
          });
        } else {
          prechecked.push({
            localId,
            filename: file.name,
            sizeBytes: file.size,
            status: "uploading",
            progress: 0,
          });
          validFiles.push(file);
        }
      }

      setEntries((prev) => [...prechecked, ...prev]);

      if (validFiles.length === 0) return;

      setIsUploading(true);
      try {
        const res = await api.uploadDocuments(validFiles, dedupe);
        setEntries((prev) => applyUploadResponse(prev, res.items, res.rejected));
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Upload failed";
        const names = new Set(validFiles.map((f) => f.name));
        setEntries((prev) =>
          prev.map((e) =>
            e.status === "uploading" && names.has(e.filename)
              ? { ...e, status: "failed", errorCode: "UPLOAD_ERROR", errorMessage: msg }
              : e
          )
        );
      } finally {
        setIsUploading(false);
      }
    },
    [config]
  );

  const activeDocIds = entries
    .filter((e) => e.documentId && (e.status === "queued" || e.status === "processing"))
    .map((e) => e.documentId!);

  const activeKey = activeDocIds.join(",");

  useEffect(() => {
    if (!activeKey) return;
    const ids = activeKey.split(",");
    let cancelled = false;

    const poll = async () => {
      await Promise.all(
        ids.map(async (id) => {
          try {
            const st = await api.getDocumentStatus(id);
            if (!cancelled) {
              setEntries((prev) =>
                applyStatusUpdate(prev, id, {
                  status: st.status,
                  progress: Number(st.progress),
                  currentStage: st.current_stage,
                  errorCode: st.error_code,
                })
              );
            }
          } catch {
            // Transient poll error; retry on next tick
          }
        })
      );
    };

    const timer = setInterval(poll, 2000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [activeKey]);

  const retryDocument = useCallback(async (documentId: string) => {
    await api.reprocessDocument(documentId, { from_stage: "auto", force_ocr: false });
    setEntries((prev) =>
      applyStatusUpdate(prev, documentId, {
        status: "queued",
        progress: 5,
        errorCode: null,
      })
    );
  }, []);

  const clearCompleted = useCallback(() => {
    setEntries((prev) =>
      prev.filter(
        (e) =>
          e.status === "uploading" || e.status === "queued" || e.status === "processing"
      )
    );
  }, []);

  return { entries, isUploading, enqueueFiles, retryDocument, clearCompleted };
}
