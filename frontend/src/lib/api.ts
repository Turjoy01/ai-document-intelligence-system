import type { components } from "./api.generated";

export type DocumentSummary = components["schemas"]["DocumentSummary"];
export type DocumentDetail = components["schemas"]["DocumentDetailResponse"];
export type DocumentStatus = components["schemas"]["DocumentStatusResponse"];
export type DocumentListResponse = components["schemas"]["DocumentListResponse"];
export type DocumentUploadResponse = components["schemas"]["DocumentUploadResponse"];
export type DocumentEventsResponse = components["schemas"]["DocumentEventsResponse"];
export type DocumentPagesResponse = components["schemas"]["DocumentPagesResponse"];
export type DocumentPageItem = components["schemas"]["DocumentPageItem"];
export type InvoiceSummary = components["schemas"]["InvoiceSummary"];
export type InvoiceDetail = components["schemas"]["InvoiceDetailResponse"];
export type InvoiceListResponse = components["schemas"]["InvoiceListResponse"];
export type InvoicePatchRequest = components["schemas"]["InvoicePatchRequest"];
export type LineItemResponse = components["schemas"]["LineItemResponse"];
export type LineItemInput = components["schemas"]["LineItemInput"];
export type ValidationIssue = components["schemas"]["ValidationIssueResponse"];
export type CorrectionResponse = components["schemas"]["CorrectionResponse"];
export type SearchResponse = components["schemas"]["SearchResponse"];
export type SearchResultItem = components["schemas"]["SearchResultItem"];
export type ReviewQueueResponse = components["schemas"]["ReviewQueueResponse"];
export type ReviewQueueItem = components["schemas"]["ReviewQueueItem"];
export type StatsResponse = components["schemas"]["StatsResponse"];
export type PublicConfig = components["schemas"]["PublicConfigResponse"];
export type ReprocessResponse = components["schemas"]["ReprocessResponse"];

export interface FieldMetaEntry {
  confidence?: number;
  grounded?: boolean;
  method?: string;
  evidence?: {
    page?: number | null;
    snippet?: string | null;
    sheet?: string | null;
    row?: number | null;
  } | null;
  note?: string | null;
}

export interface ReconciliationRunResponse {
  run_id: string;
  status?: string;
  comparison_type?: string;
  tolerance?: string;
  summary?: {
    matched?: number;
    mismatched?: number;
    missing_left?: number;
    missing_right?: number;
  };
  results?: Array<{
    id?: string;
    match_key: string;
    status: "match" | "mismatch" | "missing_left" | "missing_right" | string;
    left_invoice_id?: string | null;
    right_invoice_id?: string | null;
    diffs?: Record<string, { left?: string | null; right?: string | null; difference?: string | null }>;
    requires_review?: boolean;
  }>;
}

export class ProblemError extends Error {
  status: number;
  error_code: string;
  title: string;
  detail: string;
  request_id?: string;

  constructor(payload: {
    status: number;
    error_code?: string;
    title?: string;
    detail?: string;
    request_id?: string;
  }) {
    super(payload.detail || payload.title || "API Error");
    this.name = "ProblemError";
    this.status = payload.status;
    this.error_code = payload.error_code || "API_ERROR";
    this.title = payload.title || "Request failed";
    this.detail = payload.detail || this.message;
    this.request_id = payload.request_id;
  }
}

const PROXY_BASE = "/api/proxy";

async function parseError(res: Response): Promise<ProblemError> {
  const contentType = res.headers.get("content-type") || "";
  if (contentType.includes("json")) {
    try {
      const body = (await res.json()) as Record<string, unknown>;
      return new ProblemError({
        status: res.status,
        error_code: typeof body.error_code === "string" ? body.error_code : undefined,
        title: typeof body.title === "string" ? body.title : res.statusText,
        detail:
          typeof body.detail === "string"
            ? body.detail
            : typeof body.message === "string"
              ? body.message
              : res.statusText,
        request_id: typeof body.request_id === "string" ? body.request_id : undefined,
      });
    } catch {
      // fall through to generic status error
    }
  }
  return new ProblemError({ status: res.status, title: res.statusText, detail: await res.text() });
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method || "GET").toUpperCase();
  const maxAttempts = method === "GET" ? 2 : 1;

  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    try {
      const res = await fetch(`${PROXY_BASE}${path}`, {
        ...init,
        cache: "no-store",
      });
      if (!res.ok) {
        if (method === "GET" && res.status >= 500 && attempt < maxAttempts) {
          await new Promise((r) => setTimeout(r, 400));
          continue;
        }
        throw await parseError(res);
      }
      if (res.status === 204) return undefined as T;
      return (await res.json()) as T;
    } catch (err) {
      if (err instanceof ProblemError || attempt >= maxAttempts) {
        throw err;
      }
      await new Promise((r) => setTimeout(r, 400));
    }
  }
  throw new ProblemError({ status: 500, detail: "Exhausted retries" });
}

function buildQuery(params: Record<string, string | number | boolean | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") {
      sp.set(k, String(v));
    }
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

export const api = {
  getPublicConfig: () => request<PublicConfig>("/api/v1/config/public"),
  getStats: () => request<StatsResponse>("/api/v1/stats"),

  listDocuments: (params: {
    status?: string;
    kind?: string;
    q?: string;
    from?: string;
    to?: string;
    limit?: number;
    cursor?: string;
  }) => request<DocumentListResponse>(`/api/v1/documents${buildQuery(params)}`),

  uploadDocuments: (files: File[], dedupe = true) => {
    const form = new FormData();
    for (const file of files) {
      form.append("files", file);
    }
    return request<DocumentUploadResponse>(`/api/v1/documents?dedupe=${dedupe}`, {
      method: "POST",
      body: form,
    });
  },

  getDocument: (id: string) => request<DocumentDetail>(`/api/v1/documents/${id}`),
  getDocumentStatus: (id: string) => request<DocumentStatus>(`/api/v1/documents/${id}/status`),
  getDocumentEvents: (id: string) => request<DocumentEventsResponse>(`/api/v1/documents/${id}/events`),
  getDocumentPages: (id: string, includeText = true, limit = 100) =>
    request<DocumentPagesResponse>(
      `/api/v1/documents/${id}/pages${buildQuery({ include_text: includeText, limit })}`,
    ),

  reprocessDocument: (id: string, body: { from_stage?: string; force_ocr?: boolean }) =>
    request<ReprocessResponse>(`/api/v1/documents/${id}/reprocess`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }),

  deleteDocument: (id: string) =>
    request<void>(`/api/v1/documents/${id}`, { method: "DELETE" }),

  pageImageUrl: (documentId: string, pageNumber: number, width = 1000) =>
    `${PROXY_BASE}/api/v1/documents/${documentId}/pages/${pageNumber}/image?w=${width}`,

  downloadFileUrl: (documentId: string) => `${PROXY_BASE}/api/v1/documents/${documentId}/file`,

  listInvoices: (params: {
    document_id?: string;
    review_status?: string;
    limit?: number;
    cursor?: string;
  }) => request<InvoiceListResponse>(`/api/v1/invoices${buildQuery(params)}`),

  getInvoice: (id: string) => request<InvoiceDetail>(`/api/v1/invoices/${id}`),

  patchInvoice: (id: string, body: InvoicePatchRequest) =>
    request<InvoiceDetail>(`/api/v1/invoices/${id}`, {
      method: "PATCH",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }),

  reviewInvoice: (
    id: string,
    body: { decision: "approve" | "reject"; note?: string; override?: boolean },
  ) =>
    request<InvoiceDetail>(`/api/v1/invoices/${id}/review`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }),

  revalidateInvoice: (id: string) =>
    request<InvoiceDetail>(`/api/v1/invoices/${id}/revalidate`, { method: "POST" }),

  search: (params: {
    q?: string;
    mode?: "keyword" | "semantic" | "hybrid";
    supplier?: string;
    invoice_number?: string;
    currency?: string;
    date_from?: string;
    date_to?: string;
    amount_min?: string;
    amount_max?: string;
    status?: string;
    has_issues?: boolean;
    rule_code?: string;
    limit?: number;
    cursor?: string;
  }) => request<SearchResponse>(`/api/v1/search${buildQuery(params)}`),

  getReviewQueue: (limit = 50, cursor?: string) =>
    request<ReviewQueueResponse>(`/api/v1/review/queue${buildQuery({ limit, cursor })}`),

  runReconciliation: (body: {
    left_document_ids: string[];
    right_document_ids: string[];
    comparison_type: "pdf_to_pdf" | "pdf_to_excel";
    tolerance: string;
  }) =>
    request<{ run_id: string }>("/api/v1/reconciliation/run", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    }),

  getReconciliationRun: (runId: string) =>
    request<ReconciliationRunResponse>(`/api/v1/reconciliation/${runId}`),
};
