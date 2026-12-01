from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.api.dependencies import authenticate_api_key, get_phase_one_service
from app.api.errors import _error, _request_id
from app.api.models import ErrorResponse, GuidanceApiResponse, GuidanceRequest
from app.cache import IdempotencyConflict
from app.classifiers.jev_classifier import ClassificationError
from app.guardrails.input_safety import (
    GuardrailUnavailableError,
    InputSafetyEscalation,
    InputSafetyRejection,
)
from app.retrieval.jev_relevance_validator import RetrievalValidationError
from app.retrieval.openrouter_embeddings import OpenRouterEmbeddingError
from app.services.classification_execution import IdempotencyInProgressError
from app.services.generation_service import (
    AnswerGroundingError,
    AnswerHelpfulnessError,
    GenerationError,
    GenerationNotReadyError,
    GenerationProviderUnavailableError,
)
from app.services.guidance_service import PhaseOneService
from app.services.retrieval_service import (
    AmbiguousVerseReference,
    RetrievalNotEligible,
    VerseReferenceNotFound,
)

_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
router = APIRouter()


@router.post(
    "/v1/guidance",
    response_model=GuidanceApiResponse,
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        413: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    tags=["guidance"],
)
async def generate_guidance(
    payload: GuidanceRequest,
    request: Request,
    _: None = Depends(authenticate_api_key),
    service: PhaseOneService = Depends(get_phase_one_service),
) -> GuidanceApiResponse | JSONResponse:
    if not request.app.state.api_settings.guidance_api_enabled:
        return _error(
            request,
            status_code=404,
            code="guidance_not_released",
            message="The grounded guidance endpoint has not passed its release gates.",
        )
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
        result, memory = await run_in_threadpool(
            service.guide_with_context,
            payload.message,
            conversation_context=payload.conversation,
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
    except AmbiguousVerseReference:
        return _error(
            request,
            status_code=422,
            code="verse_reference_ambiguous",
            message=(
                "The Gita has a verse 17 in several chapters. Please include both "
                "numbers—for example, 2.17 or 17.6."
            ),
        )
    except VerseReferenceNotFound:
        return _error(
            request,
            status_code=422,
            code="verse_reference_not_found",
            message=(
                "I couldn’t find that chapter-and-verse reference in the verified "
                "Bhagavad Gita text. Please check the reference and try again."
            ),
        )
    except RetrievalNotEligible:
        return _error(
            request,
            status_code=422,
            code="guidance_not_eligible",
            message=(
                "I couldn’t find a trustworthy Gita reflection for this request. "
                "Try rephrasing it around the feeling, choice, or situation involved."
            ),
        )
    except GenerationNotReadyError:
        return _error(
            request,
            status_code=422,
            code="insufficient_evidence",
            message=(
                "I couldn’t find passages strong enough to ground a trustworthy answer."
            ),
        )
    except (GuardrailUnavailableError,):
        return _error(
            request,
            status_code=503,
            code="safety_service_unavailable",
            message="A required safety service is temporarily unavailable.",
        )
    except AnswerHelpfulnessError as exc:
        validation = exc.validation
        details = {
            "stage": "answer_validation",
            "failed_dimensions": list(validation.failed_dimensions),
            "scores": {
                "faithfulness": validation.faithfulness_probability,
                "citation_coverage": validation.citation_coverage_probability,
                "helpfulness": validation.helpfulness_probability,
                "agency": validation.agency_probability,
            },
            "fallback_trait": exc.trait_id,
        }
        return _error(
            request,
            status_code=422,
            code="guidance_not_helpful",
            message="Live guidance was safe but did not meet the helpfulness target.",
            details=details,
        )
    except AnswerGroundingError as exc:
        validation = exc.validation
        details = None
        if (
            request.app.state.api_settings.environment != "production"
            and validation is not None
        ):
            details = {
                "stage": "answer_validation",
                "failed_dimensions": list(validation.failed_dimensions),
                "scores": {
                    "faithfulness": validation.faithfulness_probability,
                    "citation_coverage": validation.citation_coverage_probability,
                    "helpfulness": validation.helpfulness_probability,
                    "agency": validation.agency_probability,
                },
            }
        return _error(
            request,
            status_code=502,
            code="guidance_failed",
            message="Grounded guidance did not pass the final quality check.",
            details=details,
        )
    except GenerationProviderUnavailableError:
        return _error(
            request,
            status_code=503,
            code="generation_service_unavailable",
            message="The guidance provider is temporarily unavailable. Please try again shortly.",
            headers={"Retry-After": "2"},
        )
    except (
        ClassificationError,
        OpenRouterEmbeddingError,
        RetrievalValidationError,
        GenerationError,
    ):
        return _error(
            request,
            status_code=502,
            code="guidance_failed",
            message="Grounded guidance could not be produced safely.",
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
    return GuidanceApiResponse(
        request_id=request_id,
        client_request_id=request.state.client_request_id,
        result=result,
        conversation=memory.context,
        summary_updated=memory.summary_updated,
        summary_deferred=memory.summary_deferred,
        summarized_turn_count=memory.summarized_turn_count,
    )
