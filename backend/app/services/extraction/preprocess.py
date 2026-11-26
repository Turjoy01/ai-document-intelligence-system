import cv2
import numpy as np


def is_blank_page(gray: np.ndarray) -> bool:
    """Detect blank or near-empty pages via pixel variance and dark-pixel ratio."""
    if gray.size == 0:
        return True
    std = float(np.std(gray))
    if std < 5.0:
        return True
    dark_ratio = float(np.mean(gray < 245))
    return dark_ratio < 0.001


def deskew_image(gray: np.ndarray) -> tuple[np.ndarray, float]:
    """Estimate skew angle from foreground text pixels and rotate, clamped to ±15 degrees."""
    inverted = cv2.bitwise_not(gray)
    _, thresh = cv2.threshold(inverted, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    coords = np.column_stack(np.where(thresh > 0))
    if len(coords) < 50:
        return gray, 0.0

    angle = float(cv2.minAreaRect(coords)[-1])
    if angle < -45.0:
        angle = -(90.0 + angle)
    elif angle > 45.0:
        angle = 90.0 - angle
    else:
        angle = -angle

    if abs(angle) < 0.5 or abs(angle) > 15.0:
        return gray, 0.0

    h, w = gray.shape[:2]
    center = (w / 2.0, h / 2.0)
    matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
    rotated = cv2.warpAffine(
        gray,
        matrix,
        (w, h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return rotated, angle


def preprocess_for_ocr(
    image_bgr: np.ndarray,
    *,
    source_dpi: int = 300,
) -> tuple[np.ndarray, bool, list[str]]:
    """Run OpenCV preprocessing: grayscale, upscale if low DPI, denoise, deskew, threshold."""
    warnings: list[str] = []
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY) if image_bgr.ndim == 3 else image_bgr

    if is_blank_page(gray):
        return gray, True, ["BLANK_PAGE"]

    if source_dpi < 200:
        scale = min(300.0 / max(source_dpi, 72), 2.5)
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        warnings.append("UPSCALED_LOW_DPI")

    denoised = cv2.fastNlMeansDenoising(gray, h=7, templateWindowSize=7, searchWindowSize=21)
    deskewed, angle = deskew_image(denoised)
    if abs(angle) >= 0.5:
        warnings.append(f"DESKEWED_{angle:.1f}DEG")

    if float(np.std(deskewed)) < 45.0:
        deskewed = cv2.adaptiveThreshold(
            deskewed,
            255,
            cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY,
            31,
            11,
        )
        warnings.append("ADAPTIVE_THRESHOLD")

    return deskewed, False, warnings
