"use client";

import { use, useState } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Check, Download, RefreshCw, XCircle } from "lucide-react";
import { api, ProblemError } from "@/lib/api";
import { useDocumentStatus } from "@/lib/hooks";
import type { FieldEvidence, InvoicePatchRequest } from "@/lib/types";
import { StatusBadge } from "@/components/StatusBadge";
import { ErrorState, LoadingSkeleton } from "@/components/States";
import { useToast } from "@/components/Providers";
import { SourceViewer } from "@/components/document/SourceViewer";
import { InvoiceEditor } from "@/components/document/InvoiceEditor";
import { IssuesAndHistory } from "@/components/document/IssuesAndHistory";

export default function DocumentDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = use(params);
  const { pushError, pushToast } = useToast();
  const queryClient = useQueryClient();

  const [selectedInvoiceIdx, setSelectedInvoiceIdx] = useState(0);
  const [activePage, setActivePage] = useState(1);
  const [focusedField, setFocusedField] = useState<string | null>(null);
  const [highlightSnippet, setHighlightSnippet] = useState<string | null>(null);
  const [forceOcr, setForceOcr] = useState(false);
  const [isSaving, setIsSaving] = useState(false);

  const statusQuery = useDocumentStatus(id);
  const docQuery = useQuery({
    queryKey: ["document", id],
    queryFn: () => api.getDocument(id),
  });
  const pagesQuery = useQuery({
    queryKey: ["document-pages", id],
    queryFn: () => api.getDocumentPages(id, true, 100),
  });
  const eventsQuery = useQuery({
    queryKey: ["document-events", id],
    queryFn: () => api.getDocumentEvents(id),
  });
  const invoicesListQuery = useQuery({
    queryKey: ["document-invoices", id],
    queryFn: () => api.listInvoices({ document_id: id, limit: 50 }),
  });

  const invoices = invoicesListQuery.data?.items ?? [];
  const activeInvoiceSummary = invoices[selectedInvoiceIdx] ?? invoices[0];

  const invoiceDetailQuery = useQuery({
    queryKey: ["invoice", activeInvoiceSummary?.id],
    queryFn: () => api.getInvoice(activeInvoiceSummary!.id),
    enabled: Boolean(activeInvoiceSummary?.id),
  });

  if (docQuery.isLoading) {
    return <LoadingSkeleton rows={6} />;
  }
  if (docQuery.isError) {
    return <ErrorState error={docQuery.error} onRetry={() => docQuery.refetch()} />;
  }

  const doc = docQuery.data!;
  const liveStatus = statusQuery.data?.status ?? doc.status;
  const liveError = statusQuery.data?.error_code ?? doc.error_code;
  const activeInvoice = invoiceDetailQuery.data;

  const handleFocusField = (field: string, evidence?: FieldEvidence) => {
    setFocusedField(field);
    if (evidence?.page && evidence.page > 0) {
      setActivePage(evidence.page);
    }
    setHighlightSnippet(evidence?.snippet ?? null);
  };

  const handleSave = async (patch: InvoicePatchRequest) => {
    if (!activeInvoice) return;
    setIsSaving(true);
    try {
      await api.patchInvoice(activeInvoice.id, patch);
      await queryClient.invalidateQueries({ queryKey: ["invoice", activeInvoice.id] });
      await queryClient.invalidateQueries({ queryKey: ["document-invoices", id] });
      pushToast({ kind: "success", title: "Corrections saved & revalidated" });
    } catch (err) {
      pushError(err, "Failed to save corrections");
    } finally {
      setIsSaving(false);
    }
  };

  const handleReview = async (decision: "approve" | "reject") => {
    if (!activeInvoice) return;
    try {
      await api.reviewInvoice(activeInvoice.id, {
        decision,
        note: "",
        override: false,
      });
      await queryClient.invalidateQueries({ queryKey: ["invoice", activeInvoice.id] });
      await queryClient.invalidateQueries({ queryKey: ["document", id] });
      pushToast({
        kind: "success",
        title: decision === "approve" ? "Invoice approved" : "Invoice rejected",
      });
    } catch (err) {
      if (err instanceof ProblemError && err.status === 409 && decision === "approve") {
        const note = window.prompt(
          "Unresolved error issues exist. Enter an override note to force approval:"
        );
        if (note && note.trim()) {
          try {
            await api.reviewInvoice(activeInvoice.id, {
              decision: "approve",
              override: true,
              note: note.trim(),
            });
            await queryClient.invalidateQueries({
              queryKey: ["invoice", activeInvoice.id],
            });
            pushToast({ kind: "success", title: "Invoice approved (override)" });
          } catch (overrideErr) {
            pushError(overrideErr, "Override approval failed");
          }
        }
        return;
      }
      pushError(err, "Review action failed");
    }
  };

  const handleReprocess = async () => {
    try {
      await api.reprocessDocument(id, {
        from_stage: forceOcr ? "extract_text" : "auto",
        force_ocr: forceOcr,
      });
      await queryClient.invalidateQueries({ queryKey: ["document", id] });
      await queryClient.invalidateQueries({ queryKey: ["document-status", id] });
      pushToast({ kind: "info", title: "Reprocessing started" });
    } catch (err) {
      pushError(err, "Reprocess failed");
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3">
        <div className="flex flex-wrap items-center gap-3">
          <Link
            href="/documents"
            className="inline-flex items-center gap-1 text-xs font-medium text-slate-600 hover:text-slate-900"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            Documents
          </Link>
          <h1 className="text-base font-semibold text-slate-900">
            {doc.original_name}
          </h1>
          <StatusBadge status={liveStatus} errorCode={liveError} />
          {doc.page_count && (
            <span className="text-xs text-slate-500 tabular-nums">
              {doc.page_count} page(s)
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <label className="inline-flex items-center gap-1.5 text-xs text-slate-600">
            <input
              type="checkbox"
              checked={forceOcr}
              onChange={(e) => setForceOcr(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-300"
            />
            Force OCR
          </label>
          <button
            type="button"
            onClick={handleReprocess}
            className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            Reprocess
          </button>
          <a
            href={api.downloadFileUrl(id)}
            download
            className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Download className="h-3.5 w-3.5" aria-hidden="true" />
            Download
          </a>
          {activeInvoice && (
            <>
              <button
                type="button"
                onClick={() => handleReview("approve")}
                className="inline-flex items-center gap-1 rounded-md bg-emerald-700 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-emerald-800"
              >
                <Check className="h-3.5 w-3.5" aria-hidden="true" />
                Approve
              </button>
              <button
                type="button"
                onClick={() => handleReview("reject")}
                className="inline-flex items-center gap-1 rounded-md bg-red-700 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-red-800"
              >
                <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                Reject
              </button>
            </>
          )}
        </div>
      </div>

      {invoices.length > 1 && (
        <div className="flex flex-wrap gap-1.5">
          {invoices.map((inv, idx) => (
            <button
              key={inv.id}
              type="button"
              onClick={() => {
                setSelectedInvoiceIdx(idx);
                setActivePage(inv.page_start ?? 1);
              }}
              className={`rounded-md border px-3 py-1 text-xs font-medium ${
                idx === selectedInvoiceIdx
                  ? "border-slate-900 bg-slate-900 text-white"
                  : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              Invoice #{inv.span_index + 1} (p.{inv.page_start}–{inv.page_end})
            </button>
          ))}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 lg:h-[calc(100vh-13rem)]">
        <div className="lg:col-span-4 lg:h-full lg:overflow-hidden">
          <SourceViewer
            documentId={id}
            kind={doc.kind}
            pages={pagesQuery.data?.items ?? []}
            activePage={activePage}
            onPageChange={setActivePage}
            highlightSnippet={highlightSnippet}
          />
        </div>

        <div className="lg:col-span-5 lg:h-full lg:overflow-hidden">
          {activeInvoice ? (
            <InvoiceEditor
              invoice={activeInvoice}
              focusedField={focusedField}
              onFocusField={handleFocusField}
              onSave={handleSave}
              isSaving={isSaving}
            />
          ) : (
            <div className="flex h-full items-center justify-center rounded-xl border border-dashed border-slate-300 bg-white p-6 text-xs text-slate-500">
              {liveStatus === "queued" || liveStatus === "processing"
                ? "Extraction in progress..."
                : "No invoices extracted from this document."}
            </div>
          )}
        </div>

        <div className="lg:col-span-3 lg:h-full lg:overflow-hidden">
          <IssuesAndHistory
            issues={activeInvoice?.issues ?? []}
            events={eventsQuery.data?.items ?? []}
            corrections={activeInvoice?.corrections ?? []}
            onSelectIssueField={(field) => {
              if (!field || !activeInvoice) return;
              const meta = (activeInvoice.field_meta ?? {}) as Record<
                string,
                FieldEvidence
              >;
              handleFocusField(field, meta[field]);
            }}
          />
        </div>
      </div>
    </div>
  );
}
