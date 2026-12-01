from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.api.dependencies import authenticate_api_key, get_phase_one_service
from app.api.errors import _error, _request_id
from app.api.models import ClassificationRequest, ClassificationResponse, ErrorResponse
from app.cache import IdempotencyConflict
from app.classifiers.jev_classifier import ClassificationError
from app.guardrails.input_safety import (
    GuardrailUnavailableError,
    InputSafetyEscalation,
    InputSafetyRejection,
)
from app.services.classification_execution import IdempotencyInProgressError
from app.services.guidance_service import PhaseOneService


_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
router = APIRouter()


@router.post(
    "/v1/classifications",
    response_model=ClassificationResponse,
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
        413: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    tags=["classification"],
)
async def classify_message(
    payload: ClassificationRequest,
    request: Request,
    _: None = Depends(authenticate_api_key),
    service: PhaseOneService = Depends(get_phase_one_service),
) -> ClassificationResponse | JSONResponse:
    request_id = _request_id(request)
    idempotency_values = request.headers.getlist("idempotency-key")
    if len(idempotency_values) > 1:
        return _error(
            request,
            status_code=400,
            code="invalid_idempotency_key",
            message="Idempotency-Key must occur at most once.",
        )
    idempotency_key = idempotency_values[0] if idempotency_values else None
    if idempotency_key is not None and not _IDEMPOTENCY_KEY.fullmatch(idempotency_key):
        return _error(
            request,
            status_code=400,
            code="invalid_idempotency_key",
            message="Idempotency-Key must be 1-128 URL-safe characters.",
        )
    try:
        result = await run_in_threadpool(
            service.classify,
            payload.message,
            request_id=request_id,
            idempotency_key=idempotency_key,
        )
    except InputSafetyEscalation:
        return _error(
            request,
            status_code=422,
            code="safety_escalation",
            message=(
                "Your safety matters more than a reflection right now. Please contact "
                "local emergency services or a crisis line, and reach out to someone "
                "you trust."
            ),
        )
    except InputSafetyRejection:
        return _error(
            request,
            status_code=422,
            code="input_blocked",
            message=(
                "That request has steered the chariot outside this guide’s safety "
                "boundaries. Let’s bring it back to the road."
            ),
        )
    except GuardrailUnavailableError:
        return _error(
            request,
            status_code=503,
            code="guardrail_unavailable",
            message="The input safety service is temporarily unavailable.",
        )
    except ClassificationError:
        return _error(
            request,
            status_code=502,
            code="classification_failed",
            message="The classification provider returned an invalid response.",
        )
    except IdempotencyConflict:
        return _error(
            request,
            status_code=409,
            code="idempotency_conflict",
            message="The idempotency key was already used for another request.",
        )
    except IdempotencyInProgressError:
        return _error(
            request,
            status_code=409,
            code="idempotency_in_progress",
            message="An identical request is still being processed.",
            headers={"Retry-After": "1"},
        )
    except ValueError:
        return _error(
            request,
            status_code=422,
            code="invalid_input",
            message="The message is invalid.",
        )

    return ClassificationResponse(
        request_id=request_id,
        client_request_id=request.state.client_request_id,
        classification=result,
    )
