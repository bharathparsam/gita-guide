from __future__ import annotations

import re

from langchain_core.messages import BaseMessage

from app.generation.errors import GenerationError
from app.models.classification import GitaTrait
from app.models.generation import GroundedGenerationInput


_CITATION_PATTERN = re.compile(
    r"\[Bhagavad Gita\s+(?P<chapter>\d{1,2})\.(?P<verse>\d{1,3}(?:-\d{1,3})?)\]"
)
_REASONING_LEAKAGE_MARKERS = (
    "here's a thinking process",
    "analyze user input",
    "check constraints & rules",
    "evaluate evidence against user query",
    "draft - step-by-step",
    "<think>",
    "</think>",
)
_COERCIVE_LANGUAGE_PATTERN = re.compile(
    r"\b(?:you\s+(?:must|should|need\s+to|have\s+to)|"
    r"krishna\s+(?:commands|requires)|god\s+wants\s+you\s+to)\b",
    re.IGNORECASE,
)
_PRESENTATION_PATTERN = re.compile(
    r"^\s*(?:#{1,3}\s*)?What Krishna said\s*:?\s*\n"
    r"(?P<principle>.+?)\n+\s*"
    r"(?:#{1,3}\s*)?How to overcome\s*:?\s*\n"
    r"(?P<practice>.+?)\s*$",
    re.IGNORECASE | re.DOTALL,
)
_SITUATION_TRAIT_FALLBACKS: dict[str, GitaTrait] = {
    "fear_of_failure": "fear_of_failure",
    "outcome_anxiety": "result_obsession",
    "comparison": "career_comparison",
    "anger": "anger",
    "grief": "grief",
    "confusion": "confusion",
    "lack_of_motivation": "motivation",
    "purpose": "purpose",
    "discipline": "discipline",
    "relationship_conflict": "conflict",
    "other": "uncertainty",
}


def presentation_trait(generation_input: GroundedGenerationInput) -> GitaTrait:
    classification = generation_input.classification
    if (
        classification.primary_trait is not None
        and "primary_trait" not in classification.low_confidence_fields
    ):
        return classification.primary_trait
    return _SITUATION_TRAIT_FALLBACKS[classification.primary_situation]


def parse_presentation(guidance: str) -> tuple[str, str]:
    match = _PRESENTATION_PATTERN.fullmatch(guidance)
    if match is None:
        raise GenerationError(
            "Generated guidance did not follow the structured reflection format"
        )
    principle = match.group("principle").strip()
    practice = match.group("practice").strip()
    if not principle or not practice:
        raise GenerationError(
            "Generated guidance contained an empty reflection section"
        )
    return principle, practice


def content(response: BaseMessage) -> str:
    content = response.content
    if not isinstance(content, str) or not content.strip():
        raise GenerationError(
            "Generation provider returned an empty or non-text response"
        )
    return content.strip()


def validate_completion(response: BaseMessage) -> None:
    metadata = getattr(response, "response_metadata", {}) or {}
    finish_reason = str(metadata.get("finish_reason", "")).strip().lower()
    if finish_reason in {"length", "max_tokens", "max_completion_tokens"}:
        raise GenerationError("Generation response was truncated before completion")


def validate_no_reasoning_leakage(guidance: str) -> None:
    normalized = guidance.casefold()
    if any(marker in normalized for marker in _REASONING_LEAKAGE_MARKERS):
        raise GenerationError("Generation response exposed internal reasoning")


def validate_agency_language(guidance: str) -> None:
    if _COERCIVE_LANGUAGE_PATTERN.search(guidance):
        raise GenerationError("Generated guidance used coercive language")


def validate_citations(
    guidance: str,
    generation_input: GroundedGenerationInput,
) -> tuple[str, ...]:
    allowed = {
        f"Bhagavad Gita {passage.chapter}.{passage.verse_label}"
        for passage in generation_input.passages
    }
    citations = tuple(
        dict.fromkeys(
            f"Bhagavad Gita {match.group('chapter')}.{match.group('verse')}"
            for match in _CITATION_PATTERN.finditer(guidance)
        )
    )
    if not citations:
        raise GenerationError("Generated guidance did not include a citation")
    unsupported = set(citations).difference(allowed)
    if unsupported:
        raise GenerationError(
            f"Generated guidance cited unsupported passages: {sorted(unsupported)}"
        )
    return citations
