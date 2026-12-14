from __future__ import annotations

import structlog
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from focus_shield.contracts import ErrorDetail, ErrorEnvelope


class ApiError(Exception):
    """Domain/application error serialized into ErrorEnvelope."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def register_exception_handlers(
    app: FastAPI,
    logger: structlog.stdlib.BoundLogger,
) -> None:
    """Register global JSON error handlers matching SPEC.md Section 6."""

    @app.exception_handler(ApiError)
    async def handle_api_error(_request: Request, exc: ApiError) -> JSONResponse:
        payload = ErrorEnvelope(
            error=ErrorDetail(code=exc.code, message=exc.message)
        )
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump())

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        first_err = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(part) for part in first_err.get("loc", []))
        msg = str(first_err.get("msg", "Invalid request parameters."))
        message = f"{loc}: {msg}" if loc else msg
        payload = ErrorEnvelope(
            error=ErrorDetail(code="VALIDATION_ERROR", message=message)
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=payload.model_dump(),
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(
        _request: Request,
        exc: HTTPException,
    ) -> JSONResponse:
        payload = ErrorEnvelope(
            error=ErrorDetail(code=f"HTTP_{exc.status_code}", message=str(exc.detail))
        )
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump())

    @app.exception_handler(Exception)
    async def handle_unexpected_error(
        request: Request,
        exc: Exception,
    ) -> JSONResponse:
        logger.exception("api_unhandled_error", path=request.url.path, error=str(exc))
        payload = ErrorEnvelope(
            error=ErrorDetail(
                code="INTERNAL_SERVER_ERROR",
                message="An unexpected error occurred while processing the request.",
            )
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=payload.model_dump(),
        )
