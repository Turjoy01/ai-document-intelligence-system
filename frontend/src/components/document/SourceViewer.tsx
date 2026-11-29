"use client";

import { useState } from "react";
import { ChevronLeft, ChevronRight, FileText, Image as ImageIcon } from "lucide-react";
import { api } from "@/lib/api";
import type { DocumentPageItem, FileKind } from "@/lib/types";

interface SourceViewerProps {
  documentId: string;
  kind: FileKind;
  pages: DocumentPageItem[];
  activePage: number;
  onPageChange: (page: number) => void;
  highlightSnippet?: string | null;
}

function renderHighlightedText(text: string, snippet?: string | null) {
  if (!snippet || !snippet.trim()) return text;
  const idx = text.toLowerCase().indexOf(snippet.trim().toLowerCase());
  if (idx === -1) return text;
  const before = text.slice(0, idx);
  const match = text.slice(idx, idx + snippet.trim().length);
  const after = text.slice(idx + snippet.trim().length);
  return (
    <>
      {before}
      <mark className="rounded bg-amber-200 px-0.5 text-slate-900">{match}</mark>
      {after}
    </>
  );
}

export function SourceViewer({
  documentId,
  kind,
  pages,
  activePage,
  onPageChange,
  highlightSnippet,
}: SourceViewerProps) {
  const isSpreadsheet = kind === "xlsx" || kind === "xls" || kind === "csv";
  const [tab, setTab] = useState<"visual" | "text">(isSpreadsheet ? "text" : "visual");

  const currentPage =
    pages.find((p) => p.page_number === activePage) ?? pages[0] ?? null;
  const totalPages = pages.length;

  return (
    <div className="flex h-full flex-col rounded-xl border border-slate-200 bg-white">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-3 py-2">
        <div className="flex items-center gap-1">
          {!isSpreadsheet && (
            <button
              type="button"
              onClick={() => setTab("visual")}
              className={`inline-flex items-center gap-1 rounded px-2.5 py-1 text-xs font-medium ${
                tab === "visual"
                  ? "bg-slate-900 text-white"
                  : "text-slate-600 hover:bg-slate-100"
              }`}
            >
              <ImageIcon className="h-3.5 w-3.5" aria-hidden="true" />
              Page
            </button>
          )}
          <button
            type="button"
            onClick={() => setTab("text")}
            className={`inline-flex items-center gap-1 rounded px-2.5 py-1 text-xs font-medium ${
              tab === "text" || isSpreadsheet
                ? "bg-slate-900 text-white"
                : "text-slate-600 hover:bg-slate-100"
            }`}
          >
            <FileText className="h-3.5 w-3.5" aria-hidden="true" />
            {isSpreadsheet ? "Sheet Data" : "Extracted Text"}
          </button>
        </div>

        {totalPages > 0 && (
          <div className="flex items-center gap-1.5 text-xs">
            <button
              type="button"
              disabled={activePage <= 1}
              onClick={() => onPageChange(Math.max(1, activePage - 1))}
              aria-label="Previous page"
              className="rounded border border-slate-300 p-1 hover:bg-slate-50 disabled:opacity-40"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
            </button>
            <span className="tabular-nums text-slate-700">
              {currentPage?.sheet_name ? `${currentPage.sheet_name} · ` : ""}
              {activePage} / {totalPages}
            </span>
            <button
              type="button"
              disabled={activePage >= totalPages}
              onClick={() => onPageChange(Math.min(totalPages, activePage + 1))}
              aria-label="Next page"
              className="rounded border border-slate-300 p-1 hover:bg-slate-50 disabled:opacity-40"
            >
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        )}
      </div>

      {currentPage && (
        <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 bg-slate-50 px-3 py-1.5 text-[11px] text-slate-600">
          <span>
            Source: <strong className="font-mono">{currentPage.source}</strong>
          </span>
          {currentPage.ocr_confidence !== null &&
            currentPage.ocr_confidence !== undefined && (
              <span className="tabular-nums">
                OCR conf: {(Number(currentPage.ocr_confidence) * 100).toFixed(0)}%
              </span>
            )}
          {highlightSnippet && (
            <span className="truncate rounded bg-amber-100 px-1.5 py-0.5 text-amber-900">
              Evidence: &ldquo;{highlightSnippet}&rdquo;
            </span>
          )}
        </div>
      )}

      <div className="flex-1 overflow-auto p-3">
        {!currentPage ? (
          <p className="py-10 text-center text-xs text-slate-500">
            No pages extracted yet.
          </p>
        ) : !isSpreadsheet && tab === "visual" ? (
          <div className="flex justify-center">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={api.pageImageUrl(documentId, currentPage.page_number, 1000)}
              alt={`Document page ${currentPage.page_number}`}
              className="max-w-full rounded border border-slate-200 shadow-sm"
            />
          </div>
        ) : (
          <pre className="whitespace-pre-wrap break-words font-mono text-xs leading-relaxed text-slate-800">
            {renderHighlightedText(
              currentPage.text || "(No text on this page)",
              highlightSnippet
            )}
          </pre>
        )}
      </div>
    </div>
  );
}
