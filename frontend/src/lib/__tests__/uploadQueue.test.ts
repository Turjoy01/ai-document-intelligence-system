import { describe, expect, it } from "vitest";
import {
  applyStatusUpdate,
  applyUploadResponse,
  precheckFile,
  type UploadQueueEntry,
} from "../uploadQueue";

describe("uploadQueue state machine", () => {
  it("prechecks empty, oversized, and unsupported files", () => {
    expect(precheckFile({ name: "a.pdf", size: 0 })).toMatchObject({
      ok: false,
      errorCode: "EMPTY_FILE",
    });
    expect(
      precheckFile(
        { name: "big.pdf", size: 11 * 1024 * 1024 },
        {
          max_file_mb: 10,
          max_pages: 100,
          max_sheets: 10,
          max_sheet_rows: 1000,
          accepted_types: [".pdf"],
        }
      )
    ).toMatchObject({ ok: false, errorCode: "FILE_TOO_LARGE" });
    expect(precheckFile({ name: "malware.exe", size: 100 })).toMatchObject({
      ok: false,
      errorCode: "UNSUPPORTED_FILE_TYPE",
    });
    expect(precheckFile({ name: "invoice.pdf", size: 1024 })).toEqual({ ok: true });
  });

  it("transitions uploading entries from upload response and status polling", () => {
    const initial: UploadQueueEntry[] = [
      {
        localId: "1",
        filename: "good.pdf",
        sizeBytes: 100,
        status: "uploading",
        progress: 0,
      },
      {
        localId: "2",
        filename: "bad.pdf",
        sizeBytes: 100,
        status: "uploading",
        progress: 0,
      },
    ];

    const afterUpload = applyUploadResponse(
      initial,
      [{ document_id: "doc-1", filename: "good.pdf", status: "queued" }],
      [{ filename: "bad.pdf", error_code: "CORRUPTED_FILE", message: "Bad PDF" }]
    );

    expect(afterUpload[0]).toMatchObject({
      status: "queued",
      documentId: "doc-1",
      progress: 5,
    });
    expect(afterUpload[1]).toMatchObject({
      status: "rejected",
      errorCode: "CORRUPTED_FILE",
    });

    const afterPoll = applyStatusUpdate(afterUpload, "doc-1", {
      status: "completed",
      progress: 100,
      currentStage: "index",
    });
    expect(afterPoll[0]).toMatchObject({
      status: "completed",
      progress: 100,
      currentStage: "index",
    });
  });
});
