import argparse
import csv
import hashlib
import io
import json
import random
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import fitz
import openpyxl
from PIL import Image, ImageDraw, ImageFilter

_SUPPLIERS = [
    "Acme Cloud Ltd",
    "Nova Logistics Inc",
    "Bengal Tech Solutions",
    "EuroSupply GmbH",
    "Vertex Systems Corp",
    "Delta Freight Services",
]
_CUSTOMERS = [
    "Northstar Retail",
    "Meridian Holdings",
    "Horizon Manufacturing",
    "Apex Trading Co",
]
_ITEMS = [
    "Cloud Compute Instance",
    "Managed Database Hosting",
    "API Gateway Traffic",
    "Enterprise Support Plan",
    "Freight Handling Fee",
    "Data Backup Storage",
]
_CURRENCIES = ["USD", "EUR", "GBP", "BDT"]


def _money_str(val: Decimal) -> str:
    return f"{val:.2f}"


def _build_invoice_data(
    rng: random.Random,
    idx: int,
    *,
    currency: str | None = None,
    math_error: str | None = None,
    supplier: str | None = None,
    inv_no: str | None = None,
) -> dict[str, Any]:
    curr = currency or rng.choice(_CURRENCIES)
    sup = supplier or rng.choice(_SUPPLIERS)
    cust = rng.choice(_CUSTOMERS)
    num = inv_no or f"INV-{2026000 + idx}"
    inv_date = date(2026, 1, 1) + timedelta(days=rng.randint(0, 180))
    n_lines = rng.randint(2, 4)

    lines: list[dict[str, str]] = []
    subtotal = Decimal("0.00")
    for ln in range(1, n_lines + 1):
        qty = Decimal(rng.randint(1, 5))
        price = Decimal(f"{rng.randint(25, 250)}.{rng.choice(['00', '50', '25'])}")
        amt = (qty * price).quantize(Decimal("0.01"))
        subtotal += amt
        if math_error == "LINE_AMOUNT_MISMATCH" and ln == 1:
            amt = amt + Decimal("15.00")
        lines.append(
            {
                "description": f"{rng.choice(_ITEMS)} #{ln}",
                "quantity": str(qty),
                "unit_price": _money_str(price),
                "amount": _money_str(amt),
            }
        )

    stated_subtotal = subtotal + Decimal("50.00") if math_error == "SUBTOTAL_MISMATCH" else subtotal
    tax_rate = Decimal("0.45") if math_error == "TAX_RATE_IMPLAUSIBLE" else Decimal("0.10")
    tax = (stated_subtotal * tax_rate).quantize(Decimal("0.01"))
    total = stated_subtotal + tax
    if math_error == "TOTAL_MISMATCH":
        total = total + Decimal("100.00")

    expected_issues = [math_error] if math_error else []
    return {
        "invoice_number": num,
        "invoice_date": inv_date.isoformat(),
        "supplier_name": sup,
        "customer_name": cust,
        "currency": curr,
        "subtotal": _money_str(stated_subtotal),
        "tax": _money_str(tax),
        "discount": None,
        "other_charges": None,
        "total": _money_str(total),
        "line_items": lines,
        "expected_issues": expected_issues,
    }


def _render_invoice_text(inv: dict[str, Any], template_id: int) -> list[str]:
    headers = [
        "TAX INVOICE",
        "COMMERCIAL INVOICE",
        "BILLING STATEMENT",
        "INVOICE",
        "OFFICIAL RECEIPT / INVOICE",
    ]
    title = headers[template_id % len(headers)]
    lines = [
        title,
        f"Supplier: {inv['supplier_name']}",
        f"Customer: {inv['customer_name']}",
        f"Invoice Number: {inv['invoice_number']}",
        f"Invoice Date: {inv['invoice_date']}",
        f"Currency: {inv['currency']}",
        "-" * 52,
        "Description | Qty | Unit Price | Amount",
    ]
    for it in inv["line_items"]:
        lines.append(
            f"{it['description']} | {it['quantity']} | {it['unit_price']} | {it['amount']}"
        )
    lines.extend(
        [
            "-" * 52,
            f"Subtotal: {inv['currency']} {inv['subtotal']}",
            f"Tax: {inv['currency']} {inv['tax']}",
            f"Total: {inv['currency']} {inv['total']}",
        ]
    )
    return lines


def _write_pdf(path: Path, invoices: list[dict[str, Any]], template_id: int) -> None:
    doc = fitz.open()
    for inv in invoices:
        page = doc.new_page(width=595, height=842)
        y = 50
        for line in _render_invoice_text(inv, template_id):
            page.insert_text((45, y), line, fontsize=11, fontname="helv")
            y += 18
    doc.save(path)
    doc.close()


def _write_scanned_pdf(
    path: Path, inv: dict[str, Any], template_id: int, severity: int, rng: random.Random
) -> None:
    img = Image.new("RGB", (1240, 1754), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    y = 80
    for line in _render_invoice_text(inv, template_id):
        draw.text((80, y), line, fill=(15, 15, 15))
        y += 32

    if severity >= 2:
        img = img.rotate(rng.uniform(-4.5, 4.5), fillcolor=(255, 255, 255))
        img = img.filter(ImageFilter.GaussianBlur(radius=0.8 * (severity - 1)))

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=max(40, 90 - severity * 18))
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=buf.getvalue())
    doc.save(path)
    doc.close()


def _write_image(path: Path, inv: dict[str, Any], fmt: str, multi_page: bool = False) -> None:
    frames: list[Image.Image] = []
    count = 2 if multi_page else 1
    for _ in range(count):
        img = Image.new("RGB", (1000, 1200), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        y = 60
        for line in _render_invoice_text(inv, 0):
            draw.text((60, y), line, fill=(0, 0, 0))
            y += 28
        frames.append(img)
    if multi_page:
        frames[0].save(path, format="TIFF", save_all=True, append_images=frames[1:])
    else:
        frames[0].save(path, format=fmt)


def _write_xlsx(path: Path, inv: dict[str, Any], *, row_per_line: bool) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Invoices"
    if row_per_line:
        ws.append(["", ""])
        ws.append(
            [
                "Invoice No",
                "Invoice Date",
                "Supplier",
                "Customer",
                "Currency",
                "Subtotal",
                "Tax",
                "Total",
                "Description",
                "Quantity",
                "Unit Price",
                "Amount",
            ]
        )
        for it in inv["line_items"]:
            ws.append(
                [
                    inv["invoice_number"],
                    inv["invoice_date"],
                    inv["supplier_name"],
                    inv["customer_name"],
                    inv["currency"],
                    float(inv["subtotal"]),
                    float(inv["tax"]),
                    float(inv["total"]),
                    it["description"],
                    float(it["quantity"]),
                    float(it["unit_price"]),
                    float(it["amount"]),
                ]
            )
    else:
        ws.append(
            [
                "Invoice Number",
                "Invoice Date",
                "Supplier Name",
                "Customer Name",
                "Currency",
                "Subtotal",
                "Tax",
                "Total",
            ]
        )
        ws.append(
            [
                inv["invoice_number"],
                inv["invoice_date"],
                inv["supplier_name"],
                inv["customer_name"],
                inv["currency"],
                float(inv["subtotal"]),
                float(inv["tax"]),
                float(inv["total"]),
            ]
        )
    wb.save(path)


def _write_csv(
    path: Path, inv: dict[str, Any], *, delimiter: str, encoding: str
) -> None:
    headers = [
        "invoice_number",
        "invoice_date",
        "supplier_name",
        "customer_name",
        "currency",
        "subtotal",
        "tax",
        "total",
    ]
    row = [
        inv["invoice_number"],
        inv["invoice_date"],
        inv["supplier_name"],
        inv["customer_name"],
        inv["currency"],
        inv["subtotal"],
        inv["tax"],
        inv["total"],
    ]
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter)
    writer.writerow(headers)
    writer.writerow(row)
    path.write_bytes(buf.getvalue().encode(encoding))


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def generate_dataset(out_dir: Path, seed: int = 42, stress_pages: int = 1000) -> dict[str, Any]:
    rng = random.Random(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    idx = 1

    def add_entry(
        rel_path: str,
        group: str,
        truth: dict[str, Any] | None,
        *,
        expect_failure: bool = False,
        expected_error_code: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        fpath = out_dir / rel_path
        truth_path = fpath.with_suffix(fpath.suffix + ".truth.json")
        truth_payload = {
            "group": group,
            "expect_failure": expect_failure,
            "expected_error_code": expected_error_code,
            "truth": truth or {},
            **(extra or {}),
        }
        truth_path.write_text(json.dumps(truth_payload, indent=2), encoding="utf-8")
        entries.append(
            {
                "file": rel_path,
                "truth_file": str(truth_path.relative_to(out_dir)).replace("\\", "/"),
                "group": group,
                "sha256": _sha256_file(fpath),
                "expect_failure": expect_failure,
                "expected_error_code": expected_error_code,
            }
        )

    for i in range(20):
        inv = _build_invoice_data(rng, idx)
        idx += 1
        rel = f"digital_pdf/inv_{i:02d}.pdf"
        (out_dir / "digital_pdf").mkdir(exist_ok=True)
        _write_pdf(out_dir / rel, [inv], template_id=i % 5)
        add_entry(rel, "digital_pdf", inv)

    for i in range(10):
        inv = _build_invoice_data(rng, idx)
        idx += 1
        rel = f"scanned_pdf/scan_{i:02d}.pdf"
        (out_dir / "scanned_pdf").mkdir(exist_ok=True)
        _write_scanned_pdf(out_dir / rel, inv, i % 5, severity=(i % 3) + 1, rng=rng)
        add_entry(rel, "scanned_pdf", inv)

    (out_dir / "images").mkdir(exist_ok=True)
    for i, (ext, fmt, mp) in enumerate(
        [("png", "PNG", False), ("jpg", "JPEG", False), ("tiff", "TIFF", True)] * 3
    ):
        inv = _build_invoice_data(rng, idx)
        idx += 1
        rel = f"images/img_{i:02d}.{ext}"
        _write_image(out_dir / rel, inv, fmt, multi_page=mp)
        add_entry(rel, "images", inv)

    (out_dir / "excel").mkdir(exist_ok=True)
    for i in range(8):
        inv = _build_invoice_data(rng, idx)
        idx += 1
        rel = f"excel/sheet_{i:02d}.xlsx"
        _write_xlsx(out_dir / rel, inv, row_per_line=(i % 2 == 1))
        add_entry(rel, "excel", inv)

    (out_dir / "csv").mkdir(exist_ok=True)
    for i, (delim, enc) in enumerate(
        [(",", "utf-8"), (";", "utf-8-sig"), ("\t", "cp1252")] * 2
    ):
        inv = _build_invoice_data(rng, idx)
        idx += 1
        rel = f"csv/data_{i:02d}.csv"
        _write_csv(out_dir / rel, inv, delimiter=delim, encoding=enc)
        add_entry(rel, "csv", inv)

    (out_dir / "invalid_math").mkdir(exist_ok=True)
    math_errs = [
        "TOTAL_MISMATCH",
        "SUBTOTAL_MISMATCH",
        "LINE_AMOUNT_MISMATCH",
        "TAX_RATE_IMPLAUSIBLE",
    ]
    for i in range(8):
        err = math_errs[i % len(math_errs)]
        inv = _build_invoice_data(rng, idx, math_error=err)
        idx += 1
        rel = f"invalid_math/bad_{i:02d}.pdf"
        _write_pdf(out_dir / rel, [inv], template_id=i % 5)
        add_entry(rel, "invalid_math", inv, extra={"expected_issues": [err]})

    (out_dir / "duplicates").mkdir(exist_ok=True)
    base_dup = _build_invoice_data(rng, idx, supplier="Acme Cloud Ltd", inv_no="INV-DUP-900")
    idx += 1
    for i in range(2):
        rel = f"duplicates/dup_{i:02d}.pdf"
        _write_pdf(out_dir / rel, [base_dup], template_id=i)
        exp = ["DUPLICATE_INVOICE"] if i == 1 else []
        add_entry(rel, "duplicates", base_dup, extra={"expected_issues": exp})

    (out_dir / "corrupted").mkdir(exist_ok=True)
    corrupt_specs = [
        ("empty.pdf", b"", "EMPTY_FILE"),
        ("truncated.pdf", b"%PDF-1.4\n1 0 obj\n<<", "CORRUPTED_FILE"),
        ("random.pdf", bytes([rng.randint(0, 255) for _ in range(256)]), "UNSUPPORTED_FILE_TYPE"),
        ("spoofed.pdf", b"\x89PNG\r\n\x1a\nfake", "EXTENSION_MISMATCH"),
    ]
    for fname, raw_bytes, err_code in corrupt_specs:
        rel = f"corrupted/{fname}"
        (out_dir / rel).write_bytes(raw_bytes)
        add_entry(rel, "corrupted", None, expect_failure=True, expected_error_code=err_code)

    if stress_pages > 0:
        (out_dir / "stress").mkdir(exist_ok=True)
        stress_path = out_dir / "stress" / f"stress_{stress_pages}p.pdf"
        sample_pdf = out_dir / "digital_pdf" / "inv_00.pdf"
        src = fitz.open(sample_pdf)
        out_pdf = fitz.open()
        for _ in range(stress_pages):
            out_pdf.insert_pdf(src)
        out_pdf.save(stress_path)
        out_pdf.close()
        src.close()
        add_entry(
            f"stress/stress_{stress_pages}p.pdf",
            "stress",
            None,
            extra={"page_count": stress_pages},
        )

    entries.sort(key=lambda e: e["file"])
    manifest_hash = hashlib.sha256(
        json.dumps([(e["file"], e["sha256"]) for e in entries], sort_keys=True).encode("utf-8")
    ).hexdigest()
    manifest = {
        "seed": seed,
        "total_files": len(entries),
        "dataset_sha256": manifest_hash,
        "entries": entries,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate labeled DocInt evaluation dataset")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=Path("evaluation/datasets/v1"))
    parser.add_argument("--stress-pages", type=int, default=1000)
    args = parser.parse_args()
    manifest = generate_dataset(args.out, seed=args.seed, stress_pages=args.stress_pages)
    print(
        f"Generated {manifest['total_files']} files in {args.out} "
        f"(sha256={manifest['dataset_sha256']})"
    )


if __name__ == "__main__":
    main()
