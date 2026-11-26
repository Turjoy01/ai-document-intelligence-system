import hashlib
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from fastapi import UploadFile

from app.core.errors import FileTooLargeError

_CHUNK_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class StoredBlob:
    storage_key: str
    sha256: str
    size_bytes: int
    path: Path


def resolve_blob_path(storage_dir: str | Path, storage_key: str) -> Path:
    """Resolve storage_key safely inside storage_dir, preventing path traversal."""
    root = Path(storage_dir).resolve()
    target = (root / storage_key).resolve()
    if root not in target.parents:
        raise ValueError("Invalid storage key")
    return target


def delete_blob(storage_dir: str | Path, storage_key: str) -> None:
    path = resolve_blob_path(storage_dir, storage_key)
    if path.exists():
        path.unlink()


async def stream_upload_to_storage(
    upload: UploadFile,
    storage_dir: str | Path,
    max_bytes: int,
) -> StoredBlob:
    """Stream an UploadFile to a UUID-keyed blob on disk while computing sha256 and enforcing size."""
    root = Path(storage_dir)
    root.mkdir(parents=True, exist_ok=True)
    storage_key = uuid.uuid4().hex
    tmp_path = root / f".tmp_{storage_key}"
    final_path = root / storage_key

    hasher = hashlib.sha256()
    total = 0
    try:
        with tmp_path.open("wb") as out:
            while chunk := await upload.read(_CHUNK_BYTES):
                total += len(chunk)
                if total > max_bytes:
                    raise FileTooLargeError(
                        f"File exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB"
                    )
                hasher.update(chunk)
                out.write(chunk)
        os.replace(tmp_path, final_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    return StoredBlob(
        storage_key=storage_key,
        sha256=hasher.hexdigest(),
        size_bytes=total,
        path=final_path,
    )


def hash_stream(stream: BinaryIO) -> str:
    hasher = hashlib.sha256()
    while chunk := stream.read(_CHUNK_BYTES):
        hasher.update(chunk)
    return hasher.hexdigest()
