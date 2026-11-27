import io
import os
import zipfile
from pathlib import Path

import pytest
from starlette.datastructures import UploadFile

from app.core.errors import (
    CorruptedFileError,
    EmptyFileError,
    EncryptedFileError,
    ExtensionMismatchError,
    FileTooLargeError,
    TooManyPagesError,
    UnsupportedFileError,
)
from app.db.models import FileKind
from app.services.ingestion import inspect_pdf_limits, sniff_file, stream_upload_to_storage
from tests.fixtures.generators import make_digital_pdf, make_text_image_bytes, make_xlsx


def test_sniff_valid_formats(tmp_path: Path) -> None:
    pdf_path = make_digital_pdf(tmp_path / "doc.pdf", ["Invoice #100 Total 50.00 USD"])
    assert sniff_file(pdf_path, "doc.pdf").kind == FileKind.PDF

    png_path = tmp_path / "scan.png"
    png_path.write_bytes(make_text_image_bytes("Invoice #101", fmt="PNG"))
    assert sniff_file(png_path, "scan.png").kind == FileKind.IMAGE

    xlsx_path = make_xlsx(tmp_path / "sheet.xlsx")
    assert sniff_file(xlsx_path, "sheet.xlsx").kind == FileKind.XLSX

    csv_path = tmp_path / "data.csv"
    csv_path.write_text("invoice_no,amount\nINV-1,100.00\n", encoding="utf-8")
    assert sniff_file(csv_path, "data.csv").kind == FileKind.CSV


def test_sniff_rejects_empty_spoofed_and_archive(tmp_path: Path) -> None:
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    with pytest.raises(EmptyFileError):
        sniff_file(empty, "empty.pdf")

    spoofed = tmp_path / "fake.pdf"
    spoofed.write_bytes(make_text_image_bytes("Not a PDF", fmt="PNG"))
    with pytest.raises(ExtensionMismatchError):
        sniff_file(spoofed, "fake.pdf")

    archive = tmp_path / "bundle.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("a.txt", "hello")
    with pytest.raises(UnsupportedFileError):
        sniff_file(archive, "bundle.zip")


def test_pdf_limits_corrupt_encrypted_and_page_cap(tmp_path: Path) -> None:
    truncated = tmp_path / "truncated.pdf"
    truncated.write_bytes(b"%PDF-1.4\n1 0 obj\n<<")
    with pytest.raises(CorruptedFileError):
        inspect_pdf_limits(truncated, max_pages=10)

    encrypted = make_digital_pdf(
        tmp_path / "enc.pdf", ["Secret invoice"], encrypt_password="secret"
    )
    with pytest.raises(EncryptedFileError):
        inspect_pdf_limits(encrypted, max_pages=10)

    three_page = make_digital_pdf(tmp_path / "three.pdf", ["Page 1", "Page 2", "Page 3"])
    assert inspect_pdf_limits(three_page, max_pages=5) == 3
    with pytest.raises(TooManyPagesError):
        inspect_pdf_limits(three_page, max_pages=2)


@pytest.mark.asyncio
async def test_stream_upload_enforces_max_bytes(tmp_path: Path) -> None:
    upload = UploadFile(filename="big.csv", file=io.BytesIO(b"a" * 2048))
    with pytest.raises(FileTooLargeError):
        await stream_upload_to_storage(upload, tmp_path, max_bytes=1024)
    assert os.listdir(tmp_path) == []
