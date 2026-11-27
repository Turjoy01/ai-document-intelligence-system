import io
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps, ImageSequence

from app.core.config import Settings
from app.core.errors import CorruptedFileError
from app.db.models import PageSource
from app.services.extraction.ocr import OcrEngine
from app.services.extraction.types import ExtractedPage


def count_image_frames(path: Path, *, max_pixels: int) -> int:
    """Count image frames (supports multi-frame TIFF) with decompression-bomb guard."""
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with Image.open(path) as img:
            img.verify()
        with Image.open(path) as img:
            return getattr(img, "n_frames", 1)
    except Image.DecompressionBombError as exc:
        raise CorruptedFileError(f"Image exceeds max pixel limit: {exc}") from exc
    except Exception as exc:
        raise CorruptedFileError(f"Corrupted or unreadable image: {exc}") from exc


def extract_image_frames(
    path: Path,
    start_frame: int,
    end_frame: int,
    *,
    ocr_engine: OcrEngine,
    settings: Settings,
) -> list[ExtractedPage]:
    """Extract text via OCR from 1-based inclusive [start_frame, end_frame]."""
    Image.MAX_IMAGE_PIXELS = settings.max_pixels
    results: list[ExtractedPage] = []
    try:
        with Image.open(path) as img:
            for idx, frame in enumerate(ImageSequence.Iterator(img), start=1):
                if idx < start_frame:
                    continue
                if idx > end_frame:
                    break
                t0 = time.perf_counter()
                try:
                    oriented = ImageOps.exif_transpose(frame.convert("RGB"))
                    dpi_info = frame.info.get("dpi", (300, 300))
                    source_dpi = (
                        int(dpi_info[0]) if isinstance(dpi_info, tuple) and dpi_info else 300
                    )
                    arr = np.array(oriented)
                    bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
                    ocr_res = ocr_engine.recognize(
                        bgr,
                        langs=settings.ocr_langs,
                        timeout_sec=settings.ocr_page_timeout_sec,
                        source_dpi=source_dpi,
                    )
                    dur = int((time.perf_counter() - t0) * 1000)
                    source = PageSource.NATIVE if ocr_res.is_blank else PageSource.OCR
                    results.append(
                        ExtractedPage(
                            page_number=idx,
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
                            page_number=idx,
                            source=PageSource.FAILED,
                            text="",
                            char_count=0,
                            quality_score=0.0,
                            warnings=[f"FRAME_ERROR: {type(exc).__name__}"],
                            duration_ms=dur,
                        )
                    )
    except Exception as exc:
        raise CorruptedFileError(f"Unable to read image frames: {exc}") from exc

    return results


def render_image_frame_png(
    path: Path,
    frame_number: int,
    *,
    width: int = 1000,
    max_pixels: int = 50_000_000,
) -> bytes:
    """Render a single 1-based image frame as resized PNG bytes."""
    Image.MAX_IMAGE_PIXELS = max_pixels
    with Image.open(path) as img:
        n_frames = getattr(img, "n_frames", 1)
        if frame_number < 1 or frame_number > n_frames:
            raise ValueError(f"Frame {frame_number} out of range (1..{n_frames})")
        img.seek(frame_number - 1)
        oriented = ImageOps.exif_transpose(img.convert("RGB"))
        if oriented.width > width:
            ratio = width / oriented.width
            new_size = (width, max(1, int(oriented.height * ratio)))
            oriented = oriented.resize(new_size, Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        oriented.save(buf, format="PNG")
        return buf.getvalue()
