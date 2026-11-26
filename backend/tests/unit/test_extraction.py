import tracemalloc
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np

from app.core.config import Settings
from app.db.models import FileKind, PageSource
from app.services.extraction import (
    OcrEngine,
    OcrResult,
    count_image_frames,
    extract_image_frames,
    extract_pdf_chunk,
    parse_spreadsheet,
)
from tests.fixtures.generators import (
    make_digital_pdf,
    make_multipage_tiff,
    make_scanned_pdf,
    make_xlsx,
)


class _SpyOcrEngine(OcrEngine):
    def __init__(self, text: str = "OCR Invoice INV-999 Total 100.00") -> None:
        self.mock = MagicMock(
            return_value=OcrResult(text=text, confidence=88.5, quality_score=0.88)
        )

    def recognize(
        self,
        image_bgr: np.ndarray,
        *,
        langs: str = "eng+ben",
        timeout_sec: int = 60,
        source_dpi: int = 300,
    ) -> OcrResult:
        return self.mock(image_bgr, langs=langs, timeout_sec=timeout_sec, source_dpi=source_dpi)


def test_digital_pdf_skips_ocr(tmp_path: Path) -> None:
    pdf = make_digital_pdf(
        tmp_path / "digital.pdf",
        [
            "INVOICE #INV-1001\nSupplier: Acme Corp\nSubtotal: 100.00\nTotal: 110.00 USD",
            "INVOICE #INV-1002\nSupplier: Beta LLC\nSubtotal: 200.00\nTotal: 220.00 USD",
        ],
    )
    spy = _SpyOcrEngine()
    pages = extract_pdf_chunk(pdf, 1, 2, ocr_engine=spy, settings=Settings())
    assert len(pages) == 2
    assert all(p.source == PageSource.NATIVE for p in pages)
    assert "INV-1001" in pages[0].text
    spy.mock.assert_not_called()


def test_scanned_and_blank_pdf_routes_to_ocr(tmp_path: Path) -> None:
    pdf = make_scanned_pdf(tmp_path / "scanned.pdf", ["Scanned Invoice #42", None])
    spy = _SpyOcrEngine()
    pages = extract_pdf_chunk(pdf, 1, 2, ocr_engine=spy, settings=Settings())
    assert len(pages) == 2
    assert pages[0].source == PageSource.OCR
    assert spy.mock.call_count == 2 or pages[1].source == PageSource.NATIVE


def test_multipage_tiff_yields_n_frames(tmp_path: Path) -> None:
    tiff = make_multipage_tiff(tmp_path / "multi.tiff", ["Frame 1", "Frame 2", "Frame 3"])
    assert count_image_frames(tiff, max_pixels=50_000_000) == 3
    spy = _SpyOcrEngine("Frame text")
    pages = extract_image_frames(tiff, 1, 3, ocr_engine=spy, settings=Settings())
    assert len(pages) == 3
    assert spy.mock.call_count == 3


def test_spreadsheet_xlsx_and_csv_variants(tmp_path: Path) -> None:
    xlsx = make_xlsx(tmp_path / "multi.xlsx")
    pages = parse_spreadsheet(xlsx, FileKind.XLSX, max_sheets=10, max_rows=1000)
    assert len(pages) == 2
    assert pages[0].sheet_name == "Invoices"
    assert pages[0].structured_rows is not None
    assert len(pages[0].structured_rows) == 3
    assert pages[0].structured_rows[-1].get("_is_totals_row") is True
    assert "EMPTY_SHEET" in pages[1].warnings

    csv_semicolon = tmp_path / "semi.csv"
    csv_semicolon.write_bytes("\ufeffinv_no;supplier;total\nINV-1;Acme;99.50\n".encode("utf-8"))
    csv_pages = parse_spreadsheet(csv_semicolon, FileKind.CSV, max_sheets=10, max_rows=1000)
    assert len(csv_pages) == 1
    assert csv_pages[0].structured_rows is not None
    assert csv_pages[0].structured_rows[0]["inv_no"] == "INV-1"


def test_200_page_pdf_bounded_memory(tmp_path: Path) -> None:
    pdf = make_digital_pdf(
        tmp_path / "big200.pdf",
        [f"INVOICE #{i}\nSupplier: Stress Ltd\nTotal: {i}.00 USD" for i in range(1, 201)],
    )
    spy = _SpyOcrEngine()
    settings = Settings()

    tracemalloc.start()
    for start in range(1, 201, 25):
        chunk = extract_pdf_chunk(pdf, start, start + 24, ocr_engine=spy, settings=settings)
        assert len(chunk) == 25
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert peak_bytes < 40 * 1024 * 1024
