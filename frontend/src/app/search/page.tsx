"use client";

import { useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Search as SearchIcon } from "lucide-react";
import { api } from "@/lib/api";
import { formatMoney } from "@/lib/domain";
import { ReviewBadge } from "@/components/StatusBadge";
import { EmptyState, ErrorState, LoadingSkeleton } from "@/components/States";

type SearchMode = "hybrid" | "keyword" | "semantic";

export default function SearchPage() {
  const [q, setQ] = useState("");
  const [submittedQ, setSubmittedQ] = useState("");
  const [mode, setMode] = useState<SearchMode>("hybrid");
  const [supplier, setSupplier] = useState("");
  const [invoiceNumber, setInvoiceNumber] = useState("");
  const [currency, setCurrency] = useState("");
  const [status, setStatus] = useState("");
  const [hasIssues, setHasIssues] = useState<string>("");

  const searchEnabled = Boolean(
    submittedQ || supplier || invoiceNumber || currency || status || hasIssues
  );

  const searchQuery = useQuery({
    queryKey: [
      "search",
      { submittedQ, mode, supplier, invoiceNumber, currency, status, hasIssues },
    ],
    queryFn: () =>
      api.search({
        q: submittedQ || undefined,
        mode,
        supplier: supplier || undefined,
        invoice_number: invoiceNumber || undefined,
        currency: currency || undefined,
        status: status || undefined,
        has_issues:
          hasIssues === "" ? undefined : hasIssues === "true" ? true : false,
        limit: 30,
      }),
    enabled: searchEnabled,
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setSubmittedQ(q.trim());
  };

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">Search Invoices</h1>
        <p className="text-xs text-slate-500">
          Keyword (Postgres FTS + trigram), Semantic (Qdrant), or Hybrid (RRF)
        </p>
      </div>

      <form
        onSubmit={handleSubmit}
        className="space-y-3 rounded-xl border border-slate-200 bg-white p-4"
      >
        <div className="flex flex-wrap gap-2">
          <div className="relative min-w-[240px] flex-1">
            <SearchIcon
              className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400"
              aria-hidden="true"
            />
            <input
              type="search"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder='Search invoices (e.g. "electricity bill from ACME")...'
              aria-label="Search query"
              className="w-full rounded-md border border-slate-300 py-2 pl-9 pr-3 text-sm focus:border-slate-500 focus:outline-none"
            />
          </div>

          <div
            role="group"
            aria-label="Search mode"
            className="inline-flex rounded-md border border-slate-300 bg-slate-50 p-0.5"
          >
            {(["hybrid", "keyword", "semantic"] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setMode(m)}
                className={`rounded px-3 py-1.5 text-xs font-medium capitalize ${
                  mode === m
                    ? "bg-slate-900 text-white"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                {m}
              </button>
            ))}
          </div>

          <button
            type="submit"
            className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
          >
            Search
          </button>
        </div>

        <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
          <input
            type="text"
            value={supplier}
            onChange={(e) => setSupplier(e.target.value)}
            placeholder="Supplier"
            aria-label="Supplier filter"
            className="rounded border border-slate-300 px-2.5 py-1.5 text-xs"
          />
          <input
            type="text"
            value={invoiceNumber}
            onChange={(e) => setInvoiceNumber(e.target.value)}
            placeholder="Invoice #"
            aria-label="Invoice number filter"
            className="rounded border border-slate-300 px-2.5 py-1.5 text-xs"
          />
          <input
            type="text"
            value={currency}
            onChange={(e) => setCurrency(e.target.value.toUpperCase())}
            placeholder="Currency (USD)"
            aria-label="Currency filter"
            className="rounded border border-slate-300 px-2.5 py-1.5 text-xs"
          />
          <select
            value={status}
            onChange={(e) => setStatus(e.target.value)}
            aria-label="Review status filter"
            className="rounded border border-slate-300 px-2.5 py-1.5 text-xs"
          >
            <option value="">All review statuses</option>
            <option value="auto_ok">Auto OK</option>
            <option value="needs_review">Needs Review</option>
            <option value="reviewed">Reviewed</option>
            <option value="rejected">Rejected</option>
          </select>
          <select
            value={hasIssues}
            onChange={(e) => setHasIssues(e.target.value)}
            aria-label="Has issues filter"
            className="rounded border border-slate-300 px-2.5 py-1.5 text-xs"
          >
            <option value="">Issues: any</option>
            <option value="true">Has issues</option>
            <option value="false">No issues</option>
          </select>
        </div>
      </form>

      {!searchEnabled ? (
        <EmptyState
          title="Enter a query or filter"
          description="Search across extracted invoice fields and document text."
        />
      ) : searchQuery.isLoading ? (
        <LoadingSkeleton rows={4} />
      ) : searchQuery.isError ? (
        <ErrorState error={searchQuery.error} onRetry={() => searchQuery.refetch()} />
      ) : searchQuery.data!.items.length === 0 ? (
        <EmptyState
          title="No matching invoices"
          description="Try broadening your query or switching to hybrid mode."
        />
      ) : (
        <div className="space-y-3">
          {searchQuery.data!.items.map((item) => (
            <article
              key={`${item.invoice_id}-${item.page ?? 0}`}
              className="rounded-xl border border-slate-200 bg-white p-4 hover:border-slate-300"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Link
                    href={`/documents/${item.document_id}`}
                    className="text-sm font-semibold text-slate-900 hover:underline"
                  >
                    {item.invoice.supplier_name || "Unknown Supplier"} —{" "}
                    <span className="font-mono">
                      {item.invoice.invoice_number || item.invoice_id.slice(0, 8)}
                    </span>
                  </Link>
                  <ReviewBadge status={item.invoice.review_status} />
                </div>
                <div className="flex items-center gap-2 text-xs">
                  <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-slate-700">
                    {item.match_type} · {item.score.toFixed(3)}
                  </span>
                  <span className="font-semibold tabular-nums text-slate-900">
                    {formatMoney(item.invoice.total, item.invoice.currency)}
                  </span>
                </div>
              </div>
              {item.snippet && (
                <p className="mt-2 rounded bg-slate-50 p-2 font-mono text-xs text-slate-700">
                  {item.snippet}
                </p>
              )}
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
