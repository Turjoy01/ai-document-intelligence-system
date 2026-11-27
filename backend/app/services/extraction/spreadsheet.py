import csv
import time
from pathlib import Path
from typing import Any

import openpyxl
import xlrd
from charset_normalizer import from_bytes

from app.core.errors import CorruptedFileError
from app.db.models import FileKind, PageSource
from app.services.extraction.types import ExtractedPage

_TOTAL_KEYWORDS = ("total", "grand total", "subtotal", "net total")


def _cell_str(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _detect_header_index(rows: list[list[Any]]) -> int:
    for idx, row in enumerate(rows[:20]):
        non_empty = [c for c in row if _cell_str(c)]
        if len(non_empty) >= 2 and len({str(c).strip().lower() for c in non_empty}) >= max(
            2, len(non_empty) - 1
        ):
            return idx
    return 0


def _is_totals_row(row: list[Any]) -> bool:
    for cell in row[:3]:
        s = _cell_str(cell).lower()
        if any(
            s == kw or s.startswith(f"{kw}:") or s.startswith(f"{kw} ")
            for kw in _TOTAL_KEYWORDS
        ):
            return True
    return False


def _normalize_sheet_rows(
    sheet_name: str,
    page_number: int,
    raw_rows: list[list[Any]],
    *,
    max_rows: int,
    extra_warnings: list[str] | None = None,
) -> ExtractedPage:
    t0 = time.perf_counter()
    warnings = list(extra_warnings or [])

    non_empty_rows = [r for r in raw_rows if any(_cell_str(c) for c in r)]
    if not non_empty_rows:
        dur = int((time.perf_counter() - t0) * 1000)
        return ExtractedPage(
            page_number=page_number,
            sheet_name=sheet_name,
            source=PageSource.SHEET,
            text="",
            char_count=0,
            quality_score=1.0,
            warnings=[*warnings, "EMPTY_SHEET"],
            duration_ms=dur,
            structured_rows=[],
        )

    if len(non_empty_rows) > max_rows:
        non_empty_rows = non_empty_rows[:max_rows]
        warnings.append("ROW_CAP_REACHED")

    max_cols = max(len(r) for r in non_empty_rows)
    active_cols = [
        c_idx
        for c_idx in range(max_cols)
        if any(c_idx < len(r) and _cell_str(r[c_idx]) for r in non_empty_rows)
    ]

    trimmed = [[r[c] if c < len(r) else None for c in active_cols] for r in non_empty_rows]
    hdr_idx = _detect_header_index(trimmed)
    header_raw = trimmed[hdr_idx]
    headers = [
        _cell_str(h) or f"col_{i + 1}" for i, h in enumerate(header_raw)
    ]

    data_rows: list[dict[str, Any]] = []
    text_lines = [f"[SHEET {sheet_name}]", " | ".join(headers)]

    for r_idx, row in enumerate(trimmed[hdr_idx + 1 :], start=hdr_idx + 2):
        row_map = {headers[i]: row[i] for i in range(len(headers))}
        if _is_totals_row(row):
            row_map["_is_totals_row"] = True
            warnings.append(f"TOTALS_ROW_AT_{r_idx}")
        row_map["_row_number"] = r_idx
        data_rows.append(row_map)
        text_lines.append(" | ".join(_cell_str(row[i]) for i in range(len(headers))))

    text = "\n".join(text_lines)
    dur = int((time.perf_counter() - t0) * 1000)
    return ExtractedPage(
        page_number=page_number,
        sheet_name=sheet_name,
        source=PageSource.SHEET,
        text=text,
        char_count=len(text),
        quality_score=1.0,
        warnings=warnings,
        duration_ms=dur,
        structured_rows=data_rows,
    )


def _parse_xlsx(path: Path, max_sheets: int, max_rows: int) -> list[ExtractedPage]:
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise CorruptedFileError(f"Corrupted XLSX workbook: {exc}") from exc

    pages: list[ExtractedPage] = []
    try:
        sheet_names = wb.sheetnames
        if len(sheet_names) > max_sheets:
            sheet_names = sheet_names[:max_sheets]
            cap_warn = ["SHEET_CAP_REACHED"]
        else:
            cap_warn = []

        for idx, name in enumerate(sheet_names, start=1):
            ws = wb[name]
            rows: list[list[Any]] = []
            for r_i, row in enumerate(ws.iter_rows(values_only=True)):
                if r_i >= max_rows + 25:
                    break
                rows.append(list(row))
            pages.append(
                _normalize_sheet_rows(
                    name,
                    idx,
                    rows,
                    max_rows=max_rows,
                    extra_warnings=cap_warn if idx == 1 else None,
                )
            )
    finally:
        wb.close()
    return pages


def _parse_xls(path: Path, max_sheets: int, max_rows: int) -> list[ExtractedPage]:
    try:
        wb = xlrd.open_workbook(str(path), on_demand=True)
    except Exception as exc:
        raise CorruptedFileError(f"Corrupted XLS workbook: {exc}") from exc

    pages: list[ExtractedPage] = []
    try:
        sheet_names = wb.sheet_names()
        cap_warn = ["SHEET_CAP_REACHED"] if len(sheet_names) > max_sheets else []
        for idx, name in enumerate(sheet_names[:max_sheets], start=1):
            sheet = wb.sheet_by_name(name)
            row_limit = min(sheet.nrows, max_rows + 25)
            rows = [sheet.row_values(r) for r in range(row_limit)]
            pages.append(
                _normalize_sheet_rows(
                    name,
                    idx,
                    rows,
                    max_rows=max_rows,
                    extra_warnings=cap_warn if idx == 1 else None,
                )
            )
    finally:
        wb.release_resources()
    return pages


def _parse_csv(path: Path, max_rows: int) -> list[ExtractedPage]:
    raw_bytes = path.read_bytes()
    best = from_bytes(raw_bytes).best()
    encoding = best.encoding if best else "utf-8"
    try:
        decoded = raw_bytes.decode(encoding)
    except UnicodeDecodeError:
        decoded = raw_bytes.decode("cp1252", errors="replace")

    if decoded.startswith("\ufeff"):
        decoded = decoded[1:]

    sample = decoded[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel

    reader = csv.reader(decoded.splitlines(), dialect=dialect)
    rows: list[list[Any]] = []
    for i, row in enumerate(reader):
        if i >= max_rows + 25:
            break
        rows.append(list(row))

    return [_normalize_sheet_rows(path.stem or "sheet1", 1, rows, max_rows=max_rows)]


def parse_spreadsheet(
    path: Path,
    kind: FileKind,
    *,
    max_sheets: int,
    max_rows: int,
) -> list[ExtractedPage]:
    """Parse XLSX, XLS, or CSV into normalized sheet ExtractedPage records."""
    if kind == FileKind.XLSX:
        return _parse_xlsx(path, max_sheets, max_rows)
    if kind == FileKind.XLS:
        return _parse_xls(path, max_sheets, max_rows)
    if kind == FileKind.CSV:
        return _parse_csv(path, max_rows)
    raise ValueError(f"Unsupported spreadsheet kind: {kind}")
