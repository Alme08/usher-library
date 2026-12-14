"""Uniform HTTP error envelope and global FastAPI exception handlers."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.application.book_reading import (
    BookNotFoundError,
    ChapterNotFoundError,
    DatabaseUnavailableError,
)

logger = logging.getLogger("app.api.errors")

_STATUS_ERROR_CODES: dict[int, tuple[str, str]] = {
    status.HTTP_400_BAD_REQUEST: ("bad_request", "The request could not be processed."),
    status.HTTP_401_UNAUTHORIZED: ("unauthorized", "Authentication is required."),
    status.HTTP_403_FORBIDDEN: ("forbidden", "You are not authorized to perform this action."),
    status.HTTP_404_NOT_FOUND: ("not_found", "The requested resource was not found."),
    status.HTTP_405_METHOD_NOT_ALLOWED: (
        "method_not_allowed",
        "HTTP method not allowed for this endpoint.",
    ),
    status.HTTP_409_CONFLICT: ("conflict", "The request conflicts with the current state."),
    status.HTTP_422_UNPROCESSABLE_ENTITY: ("validation_error", "Request validation failed."),
    status.HTTP_503_SERVICE_UNAVAILABLE: (
        "service_unavailable",
        "The service is temporarily unavailable.",
    ),
}


class APIError(Exception):
    """Explicit HTTP error rendered through the standard API error envelope."""

    def __init__(self, *, status_code: int, code: str, message: str) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        super().__init__(message)


def error_response(status_code: int, *, code: str, message: str) -> JSONResponse:
    """Build a JSON response following the ``{"error": {"code", "message"}}`` envelope."""
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
    )


def register_error_handlers(app: FastAPI) -> None:
    """Attach global exception handlers so all errors use the uniform envelope."""

    @app.exception_handler(APIError)
    async def handle_api_error(_request: Request, exc: APIError) -> JSONResponse:
        return error_response(exc.status_code, code=exc.code, message=exc.message)

    @app.exception_handler(BookNotFoundError)
    async def handle_book_not_found(_request: Request, exc: BookNotFoundError) -> JSONResponse:
        return error_response(
            status.HTTP_404_NOT_FOUND,
            code="book_not_found",
            message=f"Book '{exc.slug}' was not found.",
        )

    @app.exception_handler(ChapterNotFoundError)
    async def handle_chapter_not_found(
        _request: Request,
        exc: ChapterNotFoundError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_404_NOT_FOUND,
            code="chapter_not_found",
            message=f"Chapter {exc.chapter_number} of book '{exc.slug}' was not found.",
        )

    @app.exception_handler(DatabaseUnavailableError)
    async def handle_database_unavailable(
        _request: Request,
        exc: DatabaseUnavailableError,
    ) -> JSONResponse:
        logger.error("database unavailable during API request: %s", exc)
        return error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            code="service_unavailable",
            message="The reading service is temporarily unavailable.",
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request,
        _exc: RequestValidationError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="validation_error",
            message="Request parameters failed validation.",
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        _request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        code, default_message = _STATUS_ERROR_CODES.get(
            exc.status_code,
            ("http_error", "The request could not be completed."),
        )
        return error_response(exc.status_code, code=code, message=default_message)

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(
        request: Request,
        exc: Exception,
    ) -> JSONResponse:
        logger.exception("unhandled exception on %s %s: %s", request.method, request.url.path, exc)
        return error_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="internal_error",
            message="An unexpected internal error occurred.",
        )
