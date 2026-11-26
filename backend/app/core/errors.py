from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded

from app.core.logging import get_request_id


class DocIntError(Exception):
    """Base domain error mapped to RFC 7807 problem+json responses."""

    status_code: int = 500
    error_code: str = "INTERNAL_ERROR"
    title: str = "Internal server error"

    def __init__(self, detail: str | None = None, *, error_code: str | None = None) -> None:
        self.detail = detail or self.title
        if error_code is not None:
            self.error_code = error_code
        super().__init__(self.detail)


class UnsupportedFileError(DocIntError):
    status_code = 415
    error_code = "UNSUPPORTED_FILE_TYPE"
    title = "Unsupported file type"


class FileTooLargeError(DocIntError):
    status_code = 413
    error_code = "FILE_TOO_LARGE"
    title = "File exceeds maximum allowed size"


class TooManyPagesError(DocIntError):
    status_code = 422
    error_code = "TOO_MANY_PAGES"
    title = "Document exceeds maximum page limit"


class CorruptedFileError(DocIntError):
    status_code = 422
    error_code = "CORRUPTED_FILE"
    title = "File is corrupted or unreadable"


class EncryptedFileError(DocIntError):
    status_code = 422
    error_code = "ENCRYPTED_FILE"
    title = "Encrypted documents are not supported"


class EmptyFileError(DocIntError):
    status_code = 422
    error_code = "EMPTY_FILE"
    title = "File is empty"


class ExtensionMismatchError(DocIntError):
    status_code = 415
    error_code = "EXTENSION_MISMATCH"
    title = "File extension does not match content"


class OcrFailedError(DocIntError):
    status_code = 500
    error_code = "OCR_FAILED"
    title = "OCR processing failed"


class NoTextFoundError(DocIntError):
    status_code = 422
    error_code = "NO_TEXT_FOUND"
    title = "No extractable text found"


class LlmUnavailableError(DocIntError):
    status_code = 503
    error_code = "LLM_UNAVAILABLE"
    title = "LLM provider unavailable"


class LlmInvalidOutputError(DocIntError):
    status_code = 502
    error_code = "LLM_INVALID_OUTPUT"
    title = "LLM returned invalid structured output"


class LlmRateLimitedError(DocIntError):
    status_code = 429
    error_code = "LLM_RATE_LIMITED"
    title = "LLM provider rate limited"


class IndexingFailedError(DocIntError):
    status_code = 500
    error_code = "INDEXING_FAILED"
    title = "Vector indexing failed"


class ValidationError(DocIntError):
    status_code = 422
    error_code = "VALIDATION_ERROR"
    title = "Validation error"


class NotFoundError(DocIntError):
    status_code = 404
    error_code = "NOT_FOUND"
    title = "Resource not found"


class ConflictError(DocIntError):
    status_code = 409
    error_code = "CONFLICT"
    title = "Resource conflict"


class UnauthorizedError(DocIntError):
    status_code = 401
    error_code = "UNAUTHORIZED"
    title = "Unauthorized"


class RateLimitedError(DocIntError):
    status_code = 429
    error_code = "RATE_LIMITED"
    title = "Rate limit exceeded"


def problem_response(
    *,
    status_code: int,
    title: str,
    error_code: str,
    detail: str,
    request_id: str | None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        media_type="application/problem+json",
        content={
            "type": "about:blank",
            "title": title,
            "status": status_code,
            "error_code": error_code,
            "detail": detail,
            "request_id": request_id,
        },
    )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(DocIntError)
    async def handle_docint_error(_request: Request, exc: DocIntError) -> JSONResponse:
        return problem_response(
            status_code=exc.status_code,
            title=exc.title,
            error_code=exc.error_code,
            detail=exc.detail,
            request_id=get_request_id(),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return problem_response(
            status_code=422,
            title="Validation error",
            error_code="VALIDATION_ERROR",
            detail=str(exc.errors()),
            request_id=get_request_id(),
        )

    @app.exception_handler(RateLimitExceeded)
    async def handle_rate_limit(_request: Request, exc: RateLimitExceeded) -> JSONResponse:
        return problem_response(
            status_code=429,
            title="Rate limit exceeded",
            error_code="RATE_LIMITED",
            detail=str(exc.detail),
            request_id=get_request_id(),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, _exc: Exception) -> JSONResponse:
        return problem_response(
            status_code=500,
            title="Internal server error",
            error_code="INTERNAL_ERROR",
            detail="An unexpected error occurred",
            request_id=get_request_id(),
        )
