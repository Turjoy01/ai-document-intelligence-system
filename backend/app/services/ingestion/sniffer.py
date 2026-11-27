import zipfile
from dataclasses import dataclass
from pathlib import Path

import filetype

from app.core.errors import (
    EmptyFileError,
    ExtensionMismatchError,
    UnsupportedFileError,
)
from app.db.models import FileKind

_EXT_TO_KIND: dict[str, FileKind] = {
    ".pdf": FileKind.PDF,
    ".jpg": FileKind.IMAGE,
    ".jpeg": FileKind.IMAGE,
    ".png": FileKind.IMAGE,
    ".tif": FileKind.IMAGE,
    ".tiff": FileKind.IMAGE,
    ".xlsx": FileKind.XLSX,
    ".xls": FileKind.XLS,
    ".csv": FileKind.CSV,
}

_ARCHIVE_MIMES = frozenset(
    {
        "application/zip",
        "application/x-rar-compressed",
        "application/x-7z-compressed",
        "application/x-tar",
        "application/gzip",
        "application/x-bzip2",
    }
)

_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


@dataclass(frozen=True, slots=True)
class SniffResult:
    kind: FileKind
    mime_type: str


def _is_xlsx_zip(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            return "[Content_Types].xml" in names and any(n.startswith("xl/") for n in names)
    except (zipfile.BadZipFile, OSError):
        return False


def _is_plausible_csv(head: bytes) -> bool:
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
        return True
    except UnicodeDecodeError:
        try:
            head.decode("cp1252")
            return True
        except UnicodeDecodeError:
            return False


def sniff_file(path: Path, original_filename: str) -> SniffResult:
    """Detect file kind via magic bytes and verify it matches the filename extension."""
    size = path.stat().st_size
    if size == 0:
        raise EmptyFileError("Uploaded file is empty")

    ext = Path(original_filename).suffix.lower()
    expected_kind = _EXT_TO_KIND.get(ext)
    if expected_kind is None:
        raise UnsupportedFileError(f"Unsupported file extension: {ext or '(none)'}")

    with path.open("rb") as f:
        head = f.read(8192)

    kind_guess = filetype.guess(head)
    detected_kind: FileKind | None = None
    detected_mime: str | None = None

    if head.startswith(b"%PDF-"):
        detected_kind = FileKind.PDF
        detected_mime = "application/pdf"
    elif head.startswith(_OLE2_MAGIC):
        detected_kind = FileKind.XLS
        detected_mime = "application/vnd.ms-excel"
    elif kind_guess is not None:
        mime = kind_guess.mime
        if mime in ("image/jpeg", "image/png", "image/tiff"):
            detected_kind = FileKind.IMAGE
            detected_mime = mime
        elif (
            mime
            in (
                "application/zip",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
            and _is_xlsx_zip(path)
        ):
            detected_kind = FileKind.XLSX
            detected_mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        elif mime in _ARCHIVE_MIMES or mime == "application/zip":
            raise UnsupportedFileError("Archive files are not supported")
        else:
            raise UnsupportedFileError(f"Unsupported content type: {mime}")
    elif expected_kind == FileKind.CSV and _is_plausible_csv(head):
        detected_kind = FileKind.CSV
        detected_mime = "text/csv"
    else:
        raise UnsupportedFileError("Unable to verify supported file format from content")

    if detected_kind != expected_kind:
        raise ExtensionMismatchError(
            f"Extension '{ext}' does not match detected content ({detected_mime})"
        )

    assert detected_mime is not None
    return SniffResult(kind=detected_kind, mime_type=detected_mime)
