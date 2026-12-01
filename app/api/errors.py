from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.observability.logging import get_logger


logger = get_logger("api")


def _request_id(request: Request) -> str:
    return request.state.request_id


def _error(
    request: Request,
    *,
    status_code: int,
    code: str,
    message: str,
    headers: dict[str, str] | None = None,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    request_id = _request_id(request)
    response_headers = {"X-Request-ID": request_id}
    if headers:
        response_headers.update(headers)
    log_fields = {
        "request_id": request_id,
        "client_request_id": getattr(request.state, "client_request_id", None),
        "http_method": request.method,
        "http_path": request.url.path,
        "http_status_code": status_code,
        "error_code": code,
        "error_stage": details.get("stage") if details else None,
        "failed_dimensions": details.get("failed_dimensions") if details else None,
        "retryable": status_code >= 500 or "Retry-After" in response_headers,
    }
    if status_code >= 500:
        logger.error("api.request.failed", extra=log_fields)
    else:
        logger.warning("api.request.rejected", extra=log_fields)
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "request_id": request_id,
                **({"details": details} if details is not None else {}),
            }
        },
        headers=response_headers,
    )


def register_exception_handlers(application: FastAPI) -> None:
    @application.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        logger.info(
            "http.request.validation_failed",
            extra={
                "request_id": _request_id(request),
                "validation_error_count": len(exc.errors()),
            },
        )
        return _error(
            request,
            status_code=422,
            code="validation_error",
            message="The request payload is invalid.",
        )

    @application.exception_handler(HTTPException)
    async def http_error_handler(request: Request, exc: HTTPException) -> JSONResponse:
        code = "unauthorized" if exc.status_code == 401 else "request_failed"
        return _error(
            request,
            status_code=exc.status_code,
            code=code,
            message=str(exc.detail),
            headers=exc.headers,
        )

    @application.exception_handler(Exception)
    async def unexpected_error_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        logger.exception(
            "http.request.unhandled_error",
            extra={"request_id": _request_id(request)},
        )
        return _error(
            request,
            status_code=500,
            code="internal_error",
            message="An unexpected error occurred.",
        )
