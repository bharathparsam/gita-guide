from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from app.api.dependencies import authenticate_api_key, get_phase_one_service
from app.api.errors import _error
from app.api.models import ErrorResponse, HealthResponse
from app.services.guidance_service import PhaseOneService


router = APIRouter()


@router.get("/health/live", response_model=HealthResponse, tags=["health"])
async def liveness() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get(
    "/health/ready",
    response_model=HealthResponse,
    responses={503: {"model": ErrorResponse}},
    tags=["health"],
)
async def readiness(request: Request) -> HealthResponse | JSONResponse:
    service = getattr(request.app.state, "phase_one_service", None)
    if service is None or not service.ready:
        return _error(
            request,
            status_code=503,
            code="not_ready",
            message="The service is not ready to receive requests.",
        )
    return HealthResponse(status="ok")


@router.get(
    "/health/diagnostics",
    dependencies=[Depends(authenticate_api_key)],
    include_in_schema=False,
)
async def health_diagnostics(request: Request) -> JSONResponse:
    service = getattr(request.app.state, "phase_one_service", None)
    if service is not None and service.ready:
        return JSONResponse(content={"status": "ok", "startup_error": None})
    startup_error = {
        "stage": getattr(request.app.state, "startup_error_stage", None),
        "error_type": getattr(request.app.state, "startup_error_type", None),
    }
    message = getattr(request.app.state, "startup_error_message", None)
    if message:
        startup_error["message"] = message
    return JSONResponse(
        status_code=503,
        content={"status": "not_ready", "startup_error": startup_error},
        headers={"Cache-Control": "private, no-store"},
    )


@router.get(
    "/metrics",
    include_in_schema=False,
    dependencies=[Depends(authenticate_api_key)],
)
async def metrics(
    service: PhaseOneService = Depends(get_phase_one_service),
) -> Response:
    return Response(
        content=service.metrics_payload(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
