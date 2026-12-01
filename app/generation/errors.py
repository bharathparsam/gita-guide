from __future__ import annotations

from typing import Any

from app.models.classification import GitaTrait


class GenerationNotReadyError(RuntimeError):
    """Raised when no validated grounding evidence may be sent to an LLM."""


class GenerationError(RuntimeError):
    """Raised when generation or deterministic response validation fails."""


class GenerationProviderUnavailableError(GenerationError):
    """Raised after transient generation-provider failures exhaust their budget."""


class OutputSafetyError(GenerationError):
    """Raised when generated content is rejected by the output safety rail."""


class AnswerGroundingError(GenerationError):
    """Raised when the semantic grounding judge rejects generated guidance."""

    def __init__(
        self,
        message: str,
        *,
        validation: Any | None = None,
        trait_id: GitaTrait | None = None,
    ) -> None:
        super().__init__(message)
        self.validation = validation
        self.trait_id = trait_id


class AnswerHelpfulnessError(AnswerGroundingError):
    """Raised when a hard-safe answer still needs the curated UI fallback."""
