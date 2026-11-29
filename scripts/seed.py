"""Generate demo documents and upload them to the DocInt API."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

from tests.fixtures.generators import (  # noqa: E402
    make_digital_pdf,
    make_scanned_pdf,
    make_text_image_bytes,
    make_xlsx,
)


def build_demo_files(out_dir: Path) -> list[tuple[str, Path, str]]:
    """Create deterministic demo files covering all supported formats and error paths."""
    valid_pdf = make_digital_pdf(
        out_dir / "demo_invoice_valid.pdf",
        [
            "TAX INVOICE\n"
            "Invoice Number: INV-2026-001\n"
            "Invoice Date: 2026-03-15\n"
            "Supplier: ACME Power Ltd\n"
            "Customer: Northwind Traders\n"
            "Currency: USD\n"
            "Electricity Supply March 2026 | Qty: 10 | Unit Price: 150.00 | Amount: 1500.00\n"
            "Subtotal: 1500.00\n"
            "Tax: 150.00\n"
            "Total: 1650.00\n"
        ],
    )
    mismatch_pdf = make_digital_pdf(
        out_dir / "demo_invoice_mismatch.pdf",
        [
            "INVOICE\n"
            "Invoice Number: INV-2026-002\n"
            "Invoice Date: 2026-03-18\n"
            "Supplier: Delta Supplies\n"
            "Customer: Northwind Traders\n"
            "Currency: USD\n"
            "Consulting Services | Qty: 1 | Unit Price: 1000.00 | Amount: 1000.00\n"
            "Subtotal: 1000.00\n"
            "Tax: 100.00\n"
            "Total: 1500.00\n"
        ],
    )
    duplicate_pdf = make_digital_pdf(
        out_dir / "demo_invoice_duplicate.pdf",
        [
            "TAX INVOICE\n"
            "Invoice Number: INV-2026-001\n"
            "Invoice Date: 2026-03-15\n"
            "Supplier: ACME Power Ltd\n"
            "Customer: Northwind Traders\n"
            "Currency: USD\n"
            "Subtotal: 1500.00\n"
            "Tax: 150.00\n"
            "Total: 1650.00\n"
        ],
    )
    scanned_pdf = make_scanned_pdf(
        out_dir / "demo_invoice_scanned.pdf",
        [
            "INVOICE INV-2026-003\n"
            "Supplier: Zenith Logistics\n"
            "Date: 2026-03-20\n"
            "Total: USD 420.00"
        ],
    )
    image_png = out_dir / "demo_receipt.png"
    image_png.write_bytes(
        make_text_image_bytes(
            "RECEIPT INV-2026-004\nSupplier: Metro Office\nTotal: USD 85.50",
            fmt="PNG",
        )
    )
    xlsx_file = make_xlsx(out_dir / "demo_invoices.xlsx")
    csv_file = out_dir / "demo_invoices.csv"
    csv_file.write_text(
        "Invoice No,Supplier,Invoice Date,Currency,Subtotal,Tax,Total\n"
        "INV-2026-002,Delta Supplies,2026-03-18,USD,1000.00,100.00,1100.00\n",
        encoding="utf-8",
    )
    corrupt_pdf = out_dir / "demo_corrupted.pdf"
    corrupt_pdf.write_bytes(b"%PDF-1.4\n%%truncated-corrupt-payload")

    return [
        ("demo_invoice_valid.pdf", valid_pdf, "application/pdf"),
        ("demo_invoice_mismatch.pdf", mismatch_pdf, "application/pdf"),
        ("demo_invoice_duplicate.pdf", duplicate_pdf, "application/pdf"),
        ("demo_invoice_scanned.pdf", scanned_pdf, "application/pdf"),
        ("demo_receipt.png", image_png, "image/png"),
        (
            "demo_invoices.xlsx",
            xlsx_file,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        ("demo_invoices.csv", csv_file, "text/csv"),
        ("demo_corrupted.pdf", corrupt_pdf, "application/pdf"),
    ]


def seed(api_url: str, api_key: str) -> int:
    """Upload demo files to POST /api/v1/documents and print results."""
    with tempfile.TemporaryDirectory(prefix="docint_seed_") as tmp:
        files_spec = build_demo_files(Path(tmp))
        handles = []
        multipart = []
        try:
            for name, path, mime in files_spec:
                fh = path.open("rb")
                handles.append(fh)
                multipart.append(("files", (name, fh, mime)))

            resp = httpx.post(
                f"{api_url.rstrip('/')}/api/v1/documents",
                headers={"X-API-Key": api_key},
                files=multipart,
                timeout=30.0,
            )
        finally:
            for fh in handles:
                fh.close()

    if resp.status_code not in (200, 202):
        print(f"Seed failed: HTTP {resp.status_code} - {resp.text}", file=sys.stderr)
        return 1

    payload = resp.json()
    accepted = payload.get("accepted", [])
    rejected = payload.get("rejected", [])
    print(f"Uploaded {len(accepted)} accepted, {len(rejected)} rejected")
    for item in accepted:
        print(f"  [accepted] {item.get('original_name')} -> id={item.get('document_id')}")
    for item in rejected:
        code = item.get("error_code")
        msg = item.get("message")
        print(f"  [rejected] {item.get('original_name')} -> {code}: {msg}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed DocInt with demo documents")
    parser.add_argument("--api", default=os.getenv("API_URL", "http://localhost:8000"))
    parser.add_argument(
        "--api-key",
        default=os.getenv("API_KEY", "dev-docint-secret-key-change-me"),
    )
    args = parser.parse_args()
    raise SystemExit(seed(args.api, args.api_key))


if __name__ == "__main__":
    main()
