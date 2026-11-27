from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import numpy as np
import pytesseract

from app.core.errors import OcrFailedError
from app.services.extraction.preprocess import preprocess_for_ocr


@dataclass(slots=True)
class OcrResult:
    text: str
    confidence: float | None
    quality_score: float
    is_blank: bool = False
    warnings: list[str] = field(default_factory=list)


def compute_garbage_ratio(text: str) -> float:
    if not text:
        return 0.0
    bad = sum(1 for ch in text if ch == "\ufffd" or (ord(ch) < 32 and ch not in "\n\r\t"))
    return bad / len(text)


def compute_quality_score(ocr_conf: float | None, char_count: int, garbage_ratio: float) -> float:
    if char_count == 0:
        return 0.0
    conf_factor = (ocr_conf / 100.0) if ocr_conf is not None else 0.9
    len_factor = min(1.0, char_count / 100.0)
    score = max(0.0, min(1.0, conf_factor * (1.0 - garbage_ratio) * (0.5 + 0.5 * len_factor)))
    return round(score, 3)


class OcrEngine(ABC):
    """Abstract OCR engine interface for swappable backends."""

    @abstractmethod
    def recognize(
        self,
        image_bgr: np.ndarray,
        *,
        langs: str = "eng+ben",
        timeout_sec: int = 60,
        source_dpi: int = 300,
    ) -> OcrResult:
        raise NotImplementedError


class TesseractEngine(OcrEngine):
    """Tesseract 5 OCR engine with OpenCV preprocessing and adaptive PSM retry."""

    def _run_psm(
        self,
        gray: np.ndarray,
        *,
        langs: str,
        psm: int,
        timeout_sec: int,
    ) -> tuple[str, float]:
        config = f"--oem 1 --psm {psm}"
        data = pytesseract.image_to_data(
            gray,
            lang=langs,
            config=config,
            timeout=timeout_sec,
            output_type=pytesseract.Output.DICT,
        )
        words: list[str] = []
        confs: list[float] = []
        for word, conf in zip(data.get("text", []), data.get("conf", []), strict=False):
            w = str(word).strip()
            if w:
                words.append(w)
            try:
                c = float(conf)
                if c >= 0:
                    confs.append(c)
            except (TypeError, ValueError):
                pass
        mean_conf = sum(confs) / len(confs) if confs else 0.0
        return " ".join(words), round(mean_conf, 2)

    def recognize(
        self,
        image_bgr: np.ndarray,
        *,
        langs: str = "eng+ben",
        timeout_sec: int = 60,
        source_dpi: int = 300,
    ) -> OcrResult:
        processed, is_blank, warnings = preprocess_for_ocr(image_bgr, source_dpi=source_dpi)
        if is_blank:
            return OcrResult(
                text="",
                confidence=None,
                quality_score=1.0,
                is_blank=True,
                warnings=warnings,
            )

        try:
            best_text, best_conf = self._run_psm(
                processed, langs=langs, psm=6, timeout_sec=timeout_sec
            )
            if best_conf < 50.0:
                for psm in (4, 11):
                    text_alt, conf_alt = self._run_psm(
                        processed, langs=langs, psm=psm, timeout_sec=timeout_sec
                    )
                    if conf_alt > best_conf:
                        best_text, best_conf = text_alt, conf_alt
                        warnings.append(f"OCR_RETRY_PSM_{psm}")
        except RuntimeError as exc:
            raise OcrFailedError(f"Tesseract timeout or runtime error: {exc}") from exc
        except Exception as exc:
            raise OcrFailedError(f"Tesseract OCR failed: {exc}") from exc

        if best_conf < 60.0:
            warnings.append("OCR_LOW_QUALITY")

        garbage = compute_garbage_ratio(best_text)
        quality = compute_quality_score(best_conf, len(best_text), garbage)
        return OcrResult(
            text=best_text,
            confidence=best_conf,
            quality_score=quality,
            is_blank=False,
            warnings=warnings,
        )
