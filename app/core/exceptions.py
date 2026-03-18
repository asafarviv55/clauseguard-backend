"""Custom exception classes and FastAPI exception handlers."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)


# ── Custom exceptions ─────────────────────────────────────────────────────────


class ClauseGuardError(Exception):
    """Base exception for ClauseGuard domain errors."""

    def __init__(self, detail: str, status_code: int = 500, extra: dict[str, Any] | None = None):
        self.detail = detail
        self.status_code = status_code
        self.extra = extra or {}
        super().__init__(detail)


class ContractNotFoundError(ClauseGuardError):
    def __init__(self, contract_id: str):
        super().__init__(
            detail=f"Contract {contract_id} not found",
            status_code=status.HTTP_404_NOT_FOUND,
        )


class ContractProcessingError(ClauseGuardError):
    def __init__(self, contract_id: str, reason: str):
        super().__init__(
            detail=f"Failed to process contract {contract_id}: {reason}",
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            extra={"contract_id": contract_id},
        )


class UnsupportedFileTypeError(ClauseGuardError):
    def __init__(self, mime_type: str):
        super().__init__(
            detail=f"Unsupported file type: {mime_type}. Accepted: PDF, DOCX.",
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        )


class FileTooLargeError(ClauseGuardError):
    def __init__(self, size_mb: float, max_mb: int):
        super().__init__(
            detail=f"File size {size_mb:.1f}MB exceeds limit of {max_mb}MB",
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
        )


class AuthenticationError(ClauseGuardError):
    def __init__(self, detail: str = "Invalid credentials"):
        super().__init__(detail=detail, status_code=status.HTTP_401_UNAUTHORIZED)


class AuthorisationError(ClauseGuardError):
    def __init__(self, detail: str = "Insufficient permissions"):
        super().__init__(detail=detail, status_code=status.HTTP_403_FORBIDDEN)


class AIServiceError(ClauseGuardError):
    def __init__(self, detail: str = "AI service unavailable"):
        super().__init__(detail=detail, status_code=status.HTTP_503_SERVICE_UNAVAILABLE)


# ── Exception handlers ────────────────────────────────────────────────────────


async def clauseguard_error_handler(request: Request, exc: ClauseGuardError) -> JSONResponse:
    """Handle all ClauseGuard domain exceptions."""
    logger.warning("Domain error: %s (status=%d)", exc.detail, exc.status_code)
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": type(exc).__name__,
            "detail": exc.detail,
            **exc.extra,
        },
    )


async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """Uniform HTTP exception format."""
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": "HTTPException", "detail": exc.detail},
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Catch-all for unhandled exceptions - never leak internals."""
    logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"error": "InternalServerError", "detail": "An unexpected error occurred"},
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register all exception handlers on the app."""
    app.add_exception_handler(ClauseGuardError, clauseguard_error_handler)
    app.add_exception_handler(HTTPException, http_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
