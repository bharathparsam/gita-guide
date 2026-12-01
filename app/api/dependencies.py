from __future__ import annotations

import secrets

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import APIKeyHeader

from app.services.guidance_service import PhaseOneService


api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def get_phase_one_service(request: Request) -> PhaseOneService:
    service = getattr(request.app.state, "phase_one_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Service is not ready")
    return service


async def authenticate_api_key(
    request: Request,
    supplied_key: str | None = Depends(api_key_header),
) -> None:
    expected_key: str | None = request.app.state.api_settings.api_key
    if expected_key is None:
        return
    if supplied_key is None or not secrets.compare_digest(supplied_key, expected_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="A valid API key is required",
            headers={"WWW-Authenticate": "ApiKey"},
        )
