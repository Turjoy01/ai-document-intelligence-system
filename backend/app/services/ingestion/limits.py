from pathlib import Path

import fitz

from app.core.errors import CorruptedFileError, EncryptedFileError, TooManyPagesError


def inspect_pdf_limits(path: Path, max_pages: int) -> int:
    """Validate PDF readability, encryption, and page count without retaining pages in memory."""
    try:
        doc = fitz.open(path)
    except Exception as exc:
        raise CorruptedFileError(f"Unable to open PDF: {exc}") from exc

    try:
        if doc.needs_pass:
            raise EncryptedFileError("PDF is password-protected")
        page_count = int(doc.page_count)
        if page_count == 0:
            raise CorruptedFileError("PDF contains zero pages")
        if page_count > max_pages:
            raise TooManyPagesError(f"PDF has {page_count} pages (max {max_pages})")
        return page_count
    finally:
        doc.close()
