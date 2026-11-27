import time
from pathlib import Path
from typing import Any, cast

import cv2
import fitz
import numpy as np

from app.core.config import Settings
from app.core.errors import CorruptedFileError, EncryptedFileError
from app.db.models import PageSource
from app.services.extraction.ocr import (
    OcrEngine,
    compute_garbage_ratio,
    compute_quality_score,
)
from app.services.extraction.types import ExtractedPage


def _extract_blocks_text(page: fitz.Page) -> str:
    blocks = page.get_text("blocks")
    text_blocks = [b for b in blocks if len(b) >= 5 and isinstance(b[4], str) and b[4].strip()]
    text_blocks.sort(key=lambda b: (round(float(b[1]), 1), round(float(b[0]), 1)))
    return "\n".join(str(b[4]).strip() for b in text_blocks)


def _render_page_bgr(page: fitz.Page, dpi: int) -> np.ndarray[Any, Any]:
    scale = dpi / 72.0
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    try:
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        code = cv2.COLOR_RGB2BGR if pix.n == 3 else cv2.COLOR_GRAY2BGR
        return cast(np.ndarray[Any, Any], cv2.cvtColor(arr, code))
    finally:
        del pix


def extract_pdf_chunk(
    path: Path,
    start_page: int,
    end_page: int,
    *,
    ocr_engine: OcrEngine,
    settings: Settings,
    force_ocr: bool = False,
) -> list[ExtractedPage]:
    """Extract text for 1-based inclusive [start_page, end_page] without retaining pages."""
    try:
        doc = fitz.open(path)
    except Exception as exc:
        raise CorruptedFileError(f"Unable to open PDF: {exc}") from exc

    if doc.needs_pass:
        doc.close()
        raise EncryptedFileError("PDF is password-protected")

    results: list[ExtractedPage] = []
    try:
        last = min(end_page, doc.page_count)
        for page_num in range(max(1, start_page), last + 1):
            t0 = time.perf_counter()
            page = doc.load_page(page_num - 1)
            try:
                native_text = "" if force_ocr else _extract_blocks_text(page)
                non_ws = sum(1 for c in native_text if not c.isspace())
                garbage = compute_garbage_ratio(native_text)

                if (
                    not force_ocr
                    and non_ws >= settings.native_min_chars
                    and garbage <= settings.native_max_garbage_ratio
                ):
                    dur = int((time.perf_counter() - t0) * 1000)
                    results.append(
                        ExtractedPage(
                            page_number=page_num,
                            source=PageSource.NATIVE,
                            text=native_text,
                            char_count=len(native_text),
                            quality_score=compute_quality_score(None, len(native_text), garbage),
                            duration_ms=dur,
                        )
                    )
                    continue

                rect = page.rect
                dpi = (
                    settings.ocr_huge_page_dpi
                    if max(rect.width, rect.height) > 1400
                    else settings.ocr_default_dpi
                )
                bgr = _render_page_bgr(page, dpi)
                ocr_res = ocr_engine.recognize(
                    bgr,
                    langs=settings.ocr_langs,
                    timeout_sec=settings.ocr_page_timeout_sec,
                    source_dpi=dpi,
                )
                dur = int((time.perf_counter() - t0) * 1000)
                source = PageSource.NATIVE if ocr_res.is_blank else PageSource.OCR
                results.append(
                    ExtractedPage(
                        page_number=page_num,
                        source=source,
                        text=ocr_res.text,
                        char_count=len(ocr_res.text),
                        ocr_confidence=ocr_res.confidence,
                        quality_score=ocr_res.quality_score,
                        warnings=ocr_res.warnings,
                        duration_ms=dur,
                    )
                )
            except Exception as exc:
                dur = int((time.perf_counter() - t0) * 1000)
                results.append(
                    ExtractedPage(
                        page_number=page_num,
                        source=PageSource.FAILED,
                        text="",
                        char_count=0,
                        quality_score=0.0,
                        warnings=[f"PAGE_ERROR: {type(exc).__name__}"],
                        duration_ms=dur,
                    )
                )
            finally:
                del page
    finally:
        doc.close()

    return results


def render_pdf_page_png(path: Path, page_number: int, *, width: int = 1000) -> bytes:
    """Render a single 1-based PDF page to PNG bytes."""
    doc = fitz.open(path)
    try:
        if page_number < 1 or page_number > doc.page_count:
            raise ValueError(f"Page {page_number} out of range (1..{doc.page_count})")
        page = doc.load_page(page_number - 1)
        scale = max(0.5, width / max(page.rect.width, 1.0))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        return bytes(pix.tobytes("png"))
    finally:
        doc.close()
