"""Uniform HTTP error envelope and global FastAPI exception handlers."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.application.annotation_service import (
    AnnotationAlreadyExistsError,
    AnnotationInfrastructureError,
    AnnotationNotFoundError,
    ParagraphNotFoundError,
)
from app.application.auth_service import (
    AccountSuspendedError,
    AuthenticationFailedError,
    AuthInfrastructureError,
    CsrfValidationError,
    ForbiddenError,
    UnauthenticatedError,
)
from app.application.book_reading import (
    BookNotFoundError,
    ChapterNotFoundError,
    DatabaseUnavailableError,
)
from app.application.comment_service import (
    CommentInfrastructureError,
    CommentNotFoundError,
)
from app.application.moderation_service import ModerationInfrastructureError
from app.application.reader_profile_service import (
    InvalidStyleError,
    ProfileInfrastructureError,
    UsernameTakenError,
    UserNotFoundError,
)
from app.domain.annotations import AnnotationValidationError
from app.domain.comments import CommentValidationError
from app.domain.moderation import ModerationGuardrailError, ModerationValidationError
from app.domain.reader_profile import ProfileValidationError
from app.infrastructure.rate_limiter import (
    RateLimitExceededError,
    RateLimitInfrastructureError,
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

    @app.exception_handler(AuthenticationFailedError)
    async def handle_authentication_failed(
        _request: Request,
        _exc: AuthenticationFailedError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_401_UNAUTHORIZED,
            code="authentication_failed",
            message="Authentication could not be verified.",
        )

    @app.exception_handler(UnauthenticatedError)
    async def handle_unauthenticated(
        _request: Request,
        _exc: UnauthenticatedError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_401_UNAUTHORIZED,
            code="unauthenticated",
            message="Authentication is required.",
        )

    @app.exception_handler(AccountSuspendedError)
    async def handle_account_suspended(
        _request: Request,
        _exc: AccountSuspendedError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_403_FORBIDDEN,
            code="account_suspended",
            message="This account has been suspended.",
        )

    @app.exception_handler(ForbiddenError)
    async def handle_forbidden(
        _request: Request,
        _exc: ForbiddenError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_403_FORBIDDEN,
            code="forbidden",
            message="You are not authorized to perform this action.",
        )

    @app.exception_handler(CsrfValidationError)
    async def handle_csrf_failed(
        _request: Request,
        _exc: CsrfValidationError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_403_FORBIDDEN,
            code="csrf_failed",
            message="Cross-site request validation failed.",
        )

    @app.exception_handler(AuthInfrastructureError)
    async def handle_auth_infrastructure_error(
        _request: Request,
        exc: AuthInfrastructureError,
    ) -> JSONResponse:
        logger.error("authentication dependency unavailable: %s", exc)
        return error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            code="service_unavailable",
            message="Authentication service is temporarily unavailable.",
        )

    @app.exception_handler(ProfileValidationError)
    async def handle_profile_validation_error(
        _request: Request,
        exc: ProfileValidationError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="validation_error",
            message=str(exc),
        )

    @app.exception_handler(InvalidStyleError)
    async def handle_invalid_style(
        _request: Request,
        exc: InvalidStyleError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_style",
            message=str(exc),
        )

    @app.exception_handler(UsernameTakenError)
    async def handle_username_taken(
        _request: Request,
        _exc: UsernameTakenError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_409_CONFLICT,
            code="username_taken",
            message="That username is already taken.",
        )

    @app.exception_handler(UserNotFoundError)
    async def handle_user_not_found(
        _request: Request,
        _exc: UserNotFoundError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_404_NOT_FOUND,
            code="user_not_found",
            message="Reader profile was not found.",
        )

    @app.exception_handler(ProfileInfrastructureError)
    async def handle_profile_infrastructure_error(
        _request: Request,
        exc: ProfileInfrastructureError,
    ) -> JSONResponse:
        logger.error("profile dependency unavailable: %s", exc)
        return error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            code="service_unavailable",
            message="Profile service is temporarily unavailable.",
        )

    @app.exception_handler(AnnotationValidationError)
    async def handle_annotation_validation_error(
        _request: Request,
        exc: AnnotationValidationError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="validation_error",
            message=str(exc),
        )

    @app.exception_handler(ParagraphNotFoundError)
    async def handle_paragraph_not_found(
        _request: Request,
        _exc: ParagraphNotFoundError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_404_NOT_FOUND,
            code="paragraph_not_found",
            message="The referenced paragraph was not found.",
        )

    @app.exception_handler(AnnotationNotFoundError)
    async def handle_annotation_not_found(
        _request: Request,
        _exc: AnnotationNotFoundError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_404_NOT_FOUND,
            code="annotation_not_found",
            message="The requested annotation was not found.",
        )

    @app.exception_handler(AnnotationAlreadyExistsError)
    async def handle_annotation_already_exists(
        _request: Request,
        _exc: AnnotationAlreadyExistsError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_409_CONFLICT,
            code="annotation_already_exists",
            message="You already have an active annotation on this exact passage.",
        )

    @app.exception_handler(AnnotationInfrastructureError)
    async def handle_annotation_infrastructure_error(
        _request: Request,
        exc: AnnotationInfrastructureError,
    ) -> JSONResponse:
        logger.error("annotation dependency unavailable: %s", exc)
        return error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            code="service_unavailable",
            message="Annotation service is temporarily unavailable.",
        )

    @app.exception_handler(CommentValidationError)
    async def handle_comment_validation_error(
        _request: Request,
        exc: CommentValidationError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="validation_error",
            message=str(exc),
        )

    @app.exception_handler(CommentNotFoundError)
    async def handle_comment_not_found(
        _request: Request,
        _exc: CommentNotFoundError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_404_NOT_FOUND,
            code="comment_not_found",
            message="The requested comment was not found.",
        )

    @app.exception_handler(CommentInfrastructureError)
    async def handle_comment_infrastructure_error(
        _request: Request,
        exc: CommentInfrastructureError,
    ) -> JSONResponse:
        logger.error("comment dependency unavailable: %s", exc)
        return error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            code="service_unavailable",
            message="Comment service is temporarily unavailable.",
        )

    @app.exception_handler(ModerationValidationError)
    async def handle_moderation_validation_error(
        _request: Request,
        exc: ModerationValidationError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="validation_error",
            message=str(exc),
        )

    @app.exception_handler(ModerationGuardrailError)
    async def handle_moderation_guardrail_error(
        _request: Request,
        exc: ModerationGuardrailError,
    ) -> JSONResponse:
        return error_response(
            status.HTTP_409_CONFLICT,
            code="moderation_guardrail",
            message=str(exc),
        )

    @app.exception_handler(ModerationInfrastructureError)
    async def handle_moderation_infrastructure_error(
        _request: Request,
        exc: ModerationInfrastructureError,
    ) -> JSONResponse:
        logger.error("moderation dependency unavailable: %s", exc)
        return error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            code="service_unavailable",
            message="Moderation service is temporarily unavailable.",
        )

    @app.exception_handler(RateLimitExceededError)
    async def handle_rate_limit_exceeded(
        _request: Request,
        exc: RateLimitExceededError,
    ) -> JSONResponse:
        response = error_response(
            status.HTTP_429_TOO_MANY_REQUESTS,
            code="rate_limit_exceeded",
            message=str(exc),
        )
        response.headers["Retry-After"] = str(exc.retry_after_seconds)
        return response

    @app.exception_handler(RateLimitInfrastructureError)
    async def handle_rate_limit_infrastructure_error(
        _request: Request,
        exc: RateLimitInfrastructureError,
    ) -> JSONResponse:
        logger.error("rate limit dependency unavailable: %s", exc)
        return error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            code="service_unavailable",
            message="Rate limiting service is temporarily unavailable.",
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
