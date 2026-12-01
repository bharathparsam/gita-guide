from __future__ import annotations

from typing import Protocol

from app.models.classification import ClassificationResult
from app.models.conversation import ConversationContext, ConversationMemoryUpdate
from app.models.generation import GuidanceResponse
from app.models.retrieval import GroundingContext, RetrievalResult


class PhaseOneService(Protocol):
    @property
    def ready(self) -> bool: ...

    def classify(
        self,
        message: str,
        *,
        request_id: str,
        idempotency_key: str | None = None,
    ) -> ClassificationResult: ...

    def retrieve_context(
        self,
        message: str,
        classification: ClassificationResult,
        *,
        request_id: str,
    ) -> RetrievalResult: ...

    def classify_and_retrieve(
        self,
        message: str,
        *,
        request_id: str,
        idempotency_key: str | None = None,
        conversation_context: ConversationContext | None = None,
    ) -> GroundingContext: ...

    def guide(
        self,
        message: str,
        *,
        request_id: str,
        idempotency_key: str | None = None,
    ) -> GuidanceResponse: ...

    def guide_with_context(
        self,
        message: str,
        *,
        conversation_context: ConversationContext,
        request_id: str,
        idempotency_key: str | None = None,
    ) -> tuple[GuidanceResponse, ConversationMemoryUpdate]: ...

    def summarize_conversation(
        self,
        conversation_context: ConversationContext,
        *,
        request_id: str,
    ) -> ConversationMemoryUpdate: ...

    def metrics_payload(self) -> bytes: ...

    def close(self) -> None: ...
