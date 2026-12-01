from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.api.dependencies import authenticate_api_key, get_phase_one_service
from app.api.errors import _error, _request_id
from app.api.models import (
    ConversationSummaryRequest,
    ConversationSummaryResponse,
    ErrorResponse,
)
from app.services.conversation_service import ConversationSummarizationError
from app.services.guidance_service import PhaseOneService


router = APIRouter()


@router.post(
    "/v1/conversations/summarize",
    response_model=ConversationSummaryResponse,
    responses={
        401: {"model": ErrorResponse},
        413: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
    },
    tags=["conversation"],
)
async def summarize_conversation(
    payload: ConversationSummaryRequest,
    request: Request,
    _: None = Depends(authenticate_api_key),
    service: PhaseOneService = Depends(get_phase_one_service),
) -> ConversationSummaryResponse | JSONResponse:
    request_id = _request_id(request)
    try:
        memory = await run_in_threadpool(
            service.summarize_conversation,
            payload.conversation,
            request_id=request_id,
        )
    except ConversationSummarizationError:
        return _error(
            request,
            status_code=502,
            code="conversation_summarization_failed",
            message="Conversation memory could not be summarized.",
        )
    return ConversationSummaryResponse(
        request_id=request_id,
        client_request_id=request.state.client_request_id,
        conversation=memory.context,
        summary_updated=memory.summary_updated,
        summarized_turn_count=memory.summarized_turn_count,
    )
