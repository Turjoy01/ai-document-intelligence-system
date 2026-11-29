import type { components } from "./api.generated";

export type DocStatus = components["schemas"]["DocStatus"];
export type FileKind = components["schemas"]["FileKind"];
export type PageSource = components["schemas"]["PageSource"];
export type ReviewStatus = components["schemas"]["ReviewStatus"];
export type IssueSeverity = components["schemas"]["IssueSeverity"];
export type StageStatus = components["schemas"]["StageStatus"];

export type PublicConfigResponse = components["schemas"]["PublicConfigResponse"];
export type StatsResponse = components["schemas"]["StatsResponse"];
export type DocumentSummary = components["schemas"]["DocumentSummary"];
export type DocumentDetailResponse = components["schemas"]["DocumentDetailResponse"];
export type DocumentListResponse = components["schemas"]["DocumentListResponse"];
export type DocumentStatusResponse = components["schemas"]["DocumentStatusResponse"];
export type DocumentEventsResponse = components["schemas"]["DocumentEventsResponse"];
export type ProcessingEventItem = components["schemas"]["ProcessingEventItem"];
export type DocumentPagesResponse = components["schemas"]["DocumentPagesResponse"];
export type DocumentPageItem = components["schemas"]["DocumentPageItem"];
export type DocumentUploadResponse = components["schemas"]["DocumentUploadResponse"];
export type DocumentUploadItem = components["schemas"]["DocumentUploadItem"];
export type RejectedFileItem = components["schemas"]["RejectedFileItem"];
export type ReprocessRequest = components["schemas"]["ReprocessRequest"];
export type ReprocessResponse = components["schemas"]["ReprocessResponse"];

export type InvoiceSummary = components["schemas"]["InvoiceSummary"];
export type InvoiceDetailResponse = components["schemas"]["InvoiceDetailResponse"];
export type InvoiceListResponse = components["schemas"]["InvoiceListResponse"];
export type InvoicePatchRequest = components["schemas"]["InvoicePatchRequest"];
export type FieldCorrectionInput = components["schemas"]["FieldCorrectionInput"];
export type LineItemInput = components["schemas"]["LineItemInput"];
export type LineItemResponse = components["schemas"]["LineItemResponse"];
export type ValidationIssueResponse = components["schemas"]["ValidationIssueResponse"];
export type CorrectionResponse = components["schemas"]["CorrectionResponse"];
export type CorrectionsListResponse = components["schemas"]["CorrectionsListResponse"];
export type ReviewDecisionRequest = components["schemas"]["ReviewDecisionRequest"];
export type ReviewQueueItem = components["schemas"]["ReviewQueueItem"];
export type ReviewQueueResponse = components["schemas"]["ReviewQueueResponse"];

export type SearchResponse = components["schemas"]["SearchResponse"];
export type SearchResultItem = components["schemas"]["SearchResultItem"];

export interface ProblemDetail {
  type?: string;
  title: string;
  status: number;
  error_code?: string;
  detail?: string;
  request_id?: string;
}

export interface FieldEvidence {
  page?: number | null;
  snippet?: string | null;
  confidence?: number | null;
  method?: string | null;
  grounded?: boolean | null;
}

export interface ReconciliationRunRequest {
  left_document_ids: string[];
  right_document_ids: string[];
  comparison_type: "pdf_to_pdf" | "pdf_to_excel";
  tolerance: string;
}

export interface ReconciliationFieldDiff {
  field: string;
  left_value: string | null;
  right_value: string | null;
  difference: string | null;
  matched: boolean;
}

export interface ReconciliationResultItem {
  key: string;
  status: "match" | "mismatch" | "missing_left" | "missing_right";
  left_invoice_id?: string | null;
  right_invoice_id?: string | null;
  left_document_id?: string | null;
  right_document_id?: string | null;
  diffs: ReconciliationFieldDiff[];
  note?: string | null;
}

export interface ReconciliationRunResponse {
  run_id: string;
  status: string;
  comparison_type: string;
  tolerance: string;
  summary?: {
    matched: number;
    mismatched: number;
    missing_left: number;
    missing_right: number;
  };
  items: ReconciliationResultItem[];
}
