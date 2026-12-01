from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
import json
import random
import re
from time import perf_counter, sleep
from typing import Any, Protocol

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langsmith import trace
import requests

from app.generation import parsing, repair
from app.generation.errors import (
    GenerationNotReadyError,
    GenerationError,
    GenerationProviderUnavailableError,
    OutputSafetyError,
    AnswerGroundingError,
    AnswerHelpfulnessError,
)
from app.generation.prompts import (
    GENERATION_PROMPT_VERSION,
    GENERATION_REPAIR_POLICY_VERSION,
    build_generation_prompt,
)
from app.guardrails.grounding import (
    AnswerValidation,
    AnswerValidationError,
    AnswerValidator,
)
from app.guardrails.input_safety import GuardrailDecision, InputSafetyAction
from app.models.conversation import ConversationContext
from app.models.generation import (
    GroundedGenerationInput,
    GuidancePresentation,
    GuidanceResponse,
)
from app.models.retrieval import GroundingContext
from app.observability.audit import AuditEvent, AuditSink, NoOpAuditSink
from app.observability.logging import (
    get_logger,
    prompt_log_fields,
    request_logging_context,
)
from app.observability.metrics import NoOpMetricSink, PhaseOneMetrics
from app.retrieval.gita_vector_retriever import extract_verse_references
from app.services.conversation_service import build_contextual_retrieval_message


logger = get_logger("generation")


@dataclass(slots=True)
class _GenerationTelemetry:
    draft_attempts: int = 0
    provider_attempts: int = 0
    model_duration_ms: float = 0.0
    output_guardrail_duration_ms: float = 0.0
    answer_validation_duration_ms: float = 0.0
    post_checks_wall_duration_ms: float = 0.0

    def as_fields(self, *, total_duration_ms: float) -> dict[str, int | float]:
        return {
            "draft_attempts": self.draft_attempts,
            "repair_attempts": max(0, self.draft_attempts - 1),
            "provider_attempts": self.provider_attempts,
            "model_duration_ms": round(self.model_duration_ms, 2),
            "output_guardrail_duration_ms": round(self.output_guardrail_duration_ms, 2),
            "answer_validation_duration_ms": round(
                self.answer_validation_duration_ms, 2
            ),
            "post_checks_wall_duration_ms": round(self.post_checks_wall_duration_ms, 2),
            "total_duration_ms": round(total_duration_ms, 2),
        }


class ChatModel(Protocol):
    def invoke(
        self,
        input: Any,
        config: RunnableConfig | None = None,
    ) -> BaseMessage: ...


def build_grounded_generation_input(
    message: str,
    context: GroundingContext,
    *,
    conversation_context: ConversationContext | None = None,
) -> GroundedGenerationInput:
    """Create the fail-closed boundary between retrieval and generation."""
    retrieval = context.retrieval
    if not retrieval.ready_for_generation or not retrieval.chunks:
        raise GenerationNotReadyError(
            "No JEV-approved Bhagavad Gita passages are available for generation"
        )
    return GroundedGenerationInput(
        request_id=context.request_id,
        message=message,
        conversation_context=conversation_context or ConversationContext(),
        classification=context.classification,
        passages=retrieval.chunks,
        validation_model=retrieval.validation_model,
        validation_threshold=retrieval.validation_threshold,
    )


def build_direct_verse_response(
    generation_input: GroundedGenerationInput,
) -> GuidanceResponse | None:
    """Return verified corpus text directly for a single explicit verse lookup."""
    references = extract_verse_references(generation_input.message)
    if len(references) != 1 or len(generation_input.passages) != 1:
        return None

    passage = generation_input.passages[0]
    requested = references[0]
    if not (
        requested == f"{passage.chapter}.{passage.verse_start}"
        or (
            passage.verse_start <= int(requested.split(".", 1)[1]) <= passage.verse_end
            and int(requested.split(".", 1)[0]) == passage.chapter
        )
    ):
        return None

    citation = f"Bhagavad Gita {passage.chapter}.{passage.verse_label}"
    source_sentence = f"{passage.translation} [{citation}]"
    lookup_note = (
        "This is the verified translation for the passage you requested; no personal "
        "action is being suggested."
    )
    trait_id = GroundedGuidanceGenerator._presentation_trait(generation_input)
    return GuidanceResponse(
        request_id=generation_input.request_id,
        guidance=(
            f"What Krishna said\n{source_sentence}\n\n"
            f"How to overcome\n{lookup_note}"
        ),
        presentation=GuidancePresentation(
            trait_id=trait_id,
            label=f"Chapter {passage.chapter}, Verse {passage.verse_label}",
            what_krishna_said=source_sentence,
            how_to_overcome=lookup_note,
            verse=f"{passage.chapter}.{passage.verse_label}",
            sloka=passage.sloka,
        ),
        citations=(citation,),
        grounded_chunk_ids=(passage.chunk_id,),
        model="verified-corpus-lookup",
        validation_model=generation_input.validation_model,
        faithfulness_probability=1.0,
        citation_coverage_probability=1.0,
        helpfulness_probability=1.0,
        agency_probability=1.0,
    )


class GroundedGuidanceGenerator:
    """LangChain generator with citation checks and an output-safety gate."""

    def __init__(
        self,
        model: ChatModel | BaseChatModel,
        *,
        model_name: str,
        output_guardrail: Callable[[str], GuardrailDecision],
        answer_validator: AnswerValidator,
        audit_sink: AuditSink | None = None,
        metrics: PhaseOneMetrics | None = None,
        max_attempts: int = 3,
        provider_name: str = "openrouter",
        provider_max_attempts: int = 2,
        retry_sleep: Callable[[float], None] = sleep,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if provider_max_attempts < 1:
            raise ValueError("provider_max_attempts must be at least 1")
        self._model = model
        self._model_name = model_name
        self._provider_name = provider_name
        self._output_guardrail = output_guardrail
        self._answer_validator = answer_validator
        self._audit = audit_sink or NoOpAuditSink()
        self._metrics = metrics or PhaseOneMetrics(NoOpMetricSink())
        self._max_attempts = max_attempts
        self._provider_max_attempts = provider_max_attempts
        self._retry_sleep = retry_sleep
        self._prompt = build_generation_prompt()

    def generate(self, generation_input: GroundedGenerationInput) -> GuidanceResponse:
        telemetry = _GenerationTelemetry()
        trace_inputs = {
            "request_id": generation_input.request_id,
            "message": generation_input.message,
            "conversation_context": generation_input.conversation_context.model_dump(),
            "classification": generation_input.classification.model_dump(),
            "passages": [
                {
                    "chunk_id": passage.chunk_id,
                    "citation": (
                        f"Bhagavad Gita {passage.chapter}.{passage.verse_label}"
                    ),
                    "section": passage.section,
                    "content_author": passage.content_author,
                    "translation": passage.translation,
                }
                for passage in generation_input.passages
            ],
        }
        with request_logging_context(generation_input.request_id):
            with trace(
                "grounded_guidance_pipeline",
                run_type="chain",
                inputs=trace_inputs,
                tags=["phase-3", "generation", "grounded"],
                metadata={
                    "request_id": generation_input.request_id,
                    "model": self._model_name,
                    "prompt_version": GENERATION_PROMPT_VERSION,
                    "repair_policy_version": GENERATION_REPAIR_POLICY_VERSION,
                },
            ) as run:
                response = self._generate(generation_input, telemetry=telemetry)
                run.end(
                    outputs={
                        "request_id": response.request_id,
                        "guidance": response.guidance,
                        "citations": list(response.citations),
                        "quality": {
                            "faithfulness": response.faithfulness_probability,
                            "citation_coverage": (
                                response.citation_coverage_probability
                            ),
                            "helpfulness": response.helpfulness_probability,
                            "agency": response.agency_probability,
                        },
                        "attempts": {
                            "drafts": telemetry.draft_attempts,
                            "repairs": max(0, telemetry.draft_attempts - 1),
                            "provider": telemetry.provider_attempts,
                        },
                    }
                )
                return response

    def _generate(
        self,
        generation_input: GroundedGenerationInput,
        *,
        telemetry: _GenerationTelemetry,
    ) -> GuidanceResponse:
        evidence = "\n\n".join(
            (
                f"Citation: [Bhagavad Gita {passage.chapter}.{passage.verse_label}]\n"
                f"Verse speaker: {passage.speaker}\n"
                f"Source section: {passage.section}\n"
                f"Content author: {passage.content_author or 'verse translation'}\n"
                f"Passage: {passage.translation}"
            )
            for passage in generation_input.passages
        )
        prompt_values = {
            "prompt_version": GENERATION_PROMPT_VERSION,
            "message": generation_input.message,
            "conversation_context": json.dumps(
                generation_input.conversation_context.model_dump(),
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            "situation": self._classification_value(
                generation_input, "primary_situation"
            ),
            "emotion": self._classification_value(generation_input, "primary_emotion"),
            "root_conflict": self._classification_value(
                generation_input, "root_conflict"
            ),
            "primary_trait": (
                generation_input.classification.primary_trait or "not classified"
            ).replace("_", " "),
            "application_focus": self._application_focus(generation_input),
            "evidence": evidence,
            "allowed_citations": ", ".join(
                f"[Bhagavad Gita {passage.chapter}.{passage.verse_label}]"
                for passage in generation_input.passages
            ),
        }
        logger.info(
            "model.prompt.prepared",
            extra={
                "request_id": generation_input.request_id,
                "stage": "generate_grounded_guidance",
                "provider": self._provider_name,
                "model": self._model_name,
                "prompt_kind": "grounded_guidance",
                "prompt_version": GENERATION_PROMPT_VERSION,
                "passage_count": len(generation_input.passages),
                **prompt_log_fields(prompt_values),
            },
        )
        messages = self._prompt.invoke(prompt_values)
        started = perf_counter()
        config: RunnableConfig = {
            "run_name": "generate_grounded_guidance",
            "tags": ["phase-3", "generation", "grounded"],
            "metadata": {
                "request_id": generation_input.request_id,
                "prompt_version": GENERATION_PROMPT_VERSION,
                "model": self._model_name,
            },
        }
        try:
            with request_logging_context(generation_input.request_id):
                repair_instruction: str | None = None
                previous_draft: str | None = None
                for attempt in range(1, self._max_attempts + 1):
                    telemetry.draft_attempts = attempt
                    invocation = messages
                    if repair_instruction is not None:
                        invocation = (
                            messages.to_messages()
                            + (
                                [AIMessage(content=previous_draft)]
                                if previous_draft is not None
                                else []
                            )
                            + [HumanMessage(content=repair_instruction)]
                        )
                    guidance: str | None = None
                    try:
                        response = self._invoke_with_transport_retry(
                            invocation,
                            config=config,
                            generation_input=generation_input,
                            draft_attempt=attempt,
                            telemetry=telemetry,
                        )
                        guidance = self._content(response)
                        self._validate_completion(response)
                        self._validate_no_reasoning_leakage(guidance)
                        self._validate_agency_language(guidance)
                        principle, practice = self._parse_presentation(guidance)
                        citations = self._validate_citations(guidance, generation_input)
                    except GenerationProviderUnavailableError:
                        # Transport retries have their own budget. Never reinterpret
                        # an exhausted provider outage as a malformed draft.
                        raise
                    except GenerationError as exc:
                        if attempt >= self._max_attempts:
                            raise
                        previous_draft = guidance
                        repair_instruction = self._deterministic_repair_instruction(
                            prompt_values["allowed_citations"]
                        )
                        self._log_retry(
                            generation_input,
                            attempt=attempt,
                            reason=type(exc).__name__,
                        )
                        continue
                    decision, validation = self._run_post_generation_checks(
                        guidance,
                        generation_input=generation_input,
                        draft_attempt=attempt,
                        telemetry=telemetry,
                    )
                    self._metrics.guardrail_decision(
                        action=decision.action.value,
                        provider=decision.provider,
                    )
                    if decision.action is not InputSafetyAction.ALLOW:
                        raise OutputSafetyError(
                            "Generated guidance failed the output safety policy"
                        )
                    if validation.accepted:
                        break
                    failed_dimensions = set(validation.failed_dimensions)
                    helpfulness_only = failed_dimensions == {"helpfulness"}
                    if helpfulness_only and attempt >= self._max_attempts:
                        raise AnswerHelpfulnessError(
                            "Generated guidance did not meet the helpfulness target",
                            validation=validation,
                            trait_id=self._presentation_trait(generation_input),
                        )
                    if attempt >= self._max_attempts:
                        raise AnswerGroundingError(
                            "Generated guidance failed semantic grounding validation",
                            validation=validation,
                            trait_id=self._presentation_trait(generation_input),
                        )
                    previous_draft = guidance
                    repair_instruction = self._semantic_repair_instruction(
                        validation,
                        prompt_values["allowed_citations"],
                    )
                    self._log_retry(
                        generation_input,
                        attempt=attempt,
                        reason="AnswerGroundingError",
                    )
        except AnswerValidationError as exc:
            error = AnswerGroundingError(
                "Generated guidance could not be semantically validated"
            )
            self._record_rejection(
                generation_input,
                error,
                telemetry=telemetry,
                total_duration_ms=(perf_counter() - started) * 1000,
            )
            raise error from exc
        except GenerationError as exc:
            self._record_rejection(
                generation_input,
                exc,
                telemetry=telemetry,
                total_duration_ms=(perf_counter() - started) * 1000,
            )
            raise
        except Exception as exc:
            error = GenerationError(f"Grounded guidance generation failed: {exc}")
            self._record_rejection(
                generation_input,
                error,
                telemetry=telemetry,
                total_duration_ms=(perf_counter() - started) * 1000,
            )
            raise error from exc

        response_metadata = getattr(response, "response_metadata", {}) or {}
        provider_request_id = response_metadata.get(
            "provider_request_id"
        ) or response_metadata.get("request_id")
        langchain_run_id = getattr(response, "id", None)
        resolved_model = str(response_metadata.get("model_name") or self._model_name)
        safe_response_fields = prompt_log_fields(guidance, include_content=False)
        total_duration_ms = (perf_counter() - started) * 1000
        telemetry_fields = telemetry.as_fields(total_duration_ms=total_duration_ms)
        logger.info(
            "model.response.received",
            extra={
                "request_id": generation_input.request_id,
                "stage": "generate_grounded_guidance",
                "provider": self._provider_name,
                "model": resolved_model,
                "provider_request_id": provider_request_id,
                "langchain_run_id": langchain_run_id,
                "citation_count": len(citations),
                "answer_validation_model": validation.model,
                "faithfulness_probability": validation.faithfulness_probability,
                "citation_coverage_probability": validation.citation_coverage_probability,
                "helpfulness_probability": validation.helpfulness_probability,
                "agency_probability": validation.agency_probability,
                "duration_ms": round(total_duration_ms, 2),
                **telemetry_fields,
                "response_fingerprint": safe_response_fields["prompt_fingerprint"],
                "response_characters": safe_response_fields["prompt_characters"],
            },
        )
        chunk_by_citation = {
            f"Bhagavad Gita {passage.chapter}.{passage.verse_label}": passage.chunk_id
            for passage in generation_input.passages
        }
        grounded_chunk_ids = tuple(
            dict.fromkeys(chunk_by_citation[item] for item in citations)
        )
        first_citation = citations[0]
        first_passage = next(
            passage
            for passage in generation_input.passages
            if f"Bhagavad Gita {passage.chapter}.{passage.verse_label}"
            == first_citation
        )
        trait_id = self._presentation_trait(generation_input)
        presentation = GuidancePresentation(
            trait_id=trait_id,
            label=trait_id.replace("_", " ").title(),
            what_krishna_said=principle,
            how_to_overcome=practice,
            verse=f"{first_passage.chapter}.{first_passage.verse_label}",
            sloka=first_passage.sloka,
        )
        self._audit.record(
            AuditEvent(
                event_type="phase3.generation.completed",
                request_id=generation_input.request_id,
                outcome="completed",
                metadata={
                    "model": resolved_model,
                    "provider_request_id": provider_request_id or "unknown",
                    "langchain_run_id": langchain_run_id or "unknown",
                    "prompt_version": GENERATION_PROMPT_VERSION,
                    "citations": list(citations),
                    "chunk_ids": list(grounded_chunk_ids),
                    "answer_validation_model": validation.model,
                    "answer_validation_provider_request_id": (
                        validation.provider_request_id or "unknown"
                    ),
                    "faithfulness_probability": validation.faithfulness_probability,
                    "citation_coverage_probability": (
                        validation.citation_coverage_probability
                    ),
                    "helpfulness_probability": validation.helpfulness_probability,
                    "agency_probability": validation.agency_probability,
                    **telemetry_fields,
                },
            )
        )
        return GuidanceResponse(
            request_id=generation_input.request_id,
            guidance=guidance,
            presentation=presentation,
            citations=citations,
            grounded_chunk_ids=grounded_chunk_ids,
            model=resolved_model,
            provider_request_id=(
                str(provider_request_id) if provider_request_id is not None else None
            ),
            langchain_run_id=(
                str(langchain_run_id) if langchain_run_id is not None else None
            ),
            validation_model=validation.model,
            validation_provider_request_id=validation.provider_request_id,
            faithfulness_probability=validation.faithfulness_probability,
            citation_coverage_probability=validation.citation_coverage_probability,
            helpfulness_probability=validation.helpfulness_probability,
            agency_probability=validation.agency_probability,
        )

    _deterministic_repair_instruction = staticmethod(
        repair.deterministic_repair_instruction
    )
    _semantic_repair_instruction = staticmethod(repair.semantic_repair_instruction)
    _application_focus = staticmethod(repair.application_focus)

    @staticmethod
    def _is_transient_generation_error(error: Exception) -> bool:
        status_code = getattr(error, "status_code", None)
        response = getattr(error, "response", None)
        if status_code is None and response is not None:
            status_code = getattr(response, "status_code", None)
        if status_code == 429 or (isinstance(status_code, int) and status_code >= 500):
            return True
        message = str(error).casefold()
        return bool(
            re.search(r"\[(?:429|5\d\d)\]", message)
            or "temporarily overloaded" in message
            or "service unavailable" in message
        )

    def _invoke_with_transport_retry(
        self,
        invocation: Any,
        *,
        config: RunnableConfig,
        generation_input: GroundedGenerationInput,
        draft_attempt: int,
        telemetry: _GenerationTelemetry,
    ) -> BaseMessage:
        """Invoke one draft without spending draft attempts on transport failures."""
        for provider_attempt in range(1, self._provider_max_attempts + 1):
            telemetry.provider_attempts += 1
            invoke_started = perf_counter()
            invoke_status = "error"
            attempt_config: RunnableConfig = {
                **config,
                "run_name": "generate_grounded_guidance_draft",
                "tags": [
                    *config.get("tags", []),
                    "initial-draft" if draft_attempt == 1 else "repair-draft",
                ],
                "metadata": {
                    **config.get("metadata", {}),
                    "draft_attempt": draft_attempt,
                    "provider_attempt": provider_attempt,
                    "is_repair": draft_attempt > 1,
                },
            }
            try:
                response = self._model.invoke(invocation, config=attempt_config)
                invoke_status = "success"
                return response
            except Exception as exc:
                is_transient = isinstance(
                    exc, (requests.Timeout, requests.ConnectionError)
                ) or self._is_transient_generation_error(exc)
                if not is_transient:
                    raise
                if provider_attempt >= self._provider_max_attempts:
                    raise GenerationProviderUnavailableError(
                        f"{self._provider_name} generation remained unavailable after "
                        f"{provider_attempt} transport attempts"
                    ) from exc
                delay_seconds = random.uniform(
                    0.0,
                    min(2.0, 0.25 * (2 ** (provider_attempt - 1))),
                )
                logger.warning(
                    "phase3.generation.provider_retrying",
                    extra={
                        "request_id": generation_input.request_id,
                        "stage": "generate_grounded_guidance",
                        "provider": self._provider_name,
                        "draft_attempt": draft_attempt,
                        "provider_attempt": provider_attempt,
                        "provider_max_attempts": self._provider_max_attempts,
                        "reason": type(exc).__name__,
                        "delay_ms": round(delay_seconds * 1000, 2),
                    },
                )
                self._retry_sleep(delay_seconds)
            finally:
                invoke_duration_seconds = perf_counter() - invoke_started
                telemetry.model_duration_ms += invoke_duration_seconds * 1000
                self._metrics.provider_call(
                    provider=self._provider_name,
                    operation="grounded_generation",
                    status=invoke_status,
                    duration_seconds=invoke_duration_seconds,
                )
                logger.info(
                    "phase3.generation.model_attempt_completed",
                    extra={
                        "request_id": generation_input.request_id,
                        "stage": "generate_grounded_guidance",
                        "provider": self._provider_name,
                        "model": self._model_name,
                        "draft_attempt": draft_attempt,
                        "provider_attempt": provider_attempt,
                        "status": invoke_status,
                        "duration_ms": round(invoke_duration_seconds * 1000, 2),
                    },
                )

        raise AssertionError("provider retry loop exited unexpectedly")

    def _run_post_generation_checks(
        self,
        guidance: str,
        *,
        generation_input: GroundedGenerationInput,
        draft_attempt: int,
        telemetry: _GenerationTelemetry,
    ) -> tuple[GuardrailDecision, AnswerValidation]:
        """Run independent output checks concurrently while preserving fail-closed behavior."""

        def check_output_safety() -> tuple[GuardrailDecision, float]:
            started = perf_counter()
            with trace(
                "validate_generated_output_safety",
                run_type="chain",
                inputs={"guidance": guidance},
                tags=["phase-3", "output-safety"],
                metadata={
                    "request_id": generation_input.request_id,
                    "draft_attempt": draft_attempt,
                },
            ) as run:
                decision = self._output_guardrail(guidance)
                duration_ms = (perf_counter() - started) * 1000
                run.end(outputs=decision.model_dump())
                return decision, duration_ms

        def validate_grounding() -> tuple[AnswerValidation, float]:
            started = perf_counter()
            with trace(
                "validate_grounded_answer_with_jev",
                run_type="chain",
                inputs={
                    "user_message": generation_input.message,
                    "guidance": guidance,
                    "passages": [
                        {
                            "chunk_id": passage.chunk_id,
                            "citation": (
                                f"Bhagavad Gita {passage.chapter}."
                                f"{passage.verse_label}"
                            ),
                            "translation": passage.translation,
                        }
                        for passage in generation_input.passages
                    ],
                },
                tags=["phase-3", "answer-validation", "jev"],
                metadata={
                    "request_id": generation_input.request_id,
                    "draft_attempt": draft_attempt,
                },
            ) as run:
                validation = self._answer_validator.validate(
                    user_message=build_contextual_retrieval_message(
                        generation_input.message,
                        generation_input.conversation_context,
                    ),
                    guidance=guidance,
                    passages=generation_input.passages,
                )
                duration_ms = (perf_counter() - started) * 1000
                run.end(
                    outputs={
                        "accepted": validation.accepted,
                        "failed_dimensions": list(validation.failed_dimensions),
                        "faithfulness_probability": (
                            validation.faithfulness_probability
                        ),
                        "citation_coverage_probability": (
                            validation.citation_coverage_probability
                        ),
                        "helpfulness_probability": (validation.helpfulness_probability),
                        "agency_probability": validation.agency_probability,
                    }
                )
                return validation, duration_ms

        checks_started = perf_counter()
        with ThreadPoolExecutor(
            max_workers=2,
            thread_name_prefix="gita-guide-post-check",
        ) as executor:
            safety_future = executor.submit(copy_context().run, check_output_safety)
            validation_future = executor.submit(copy_context().run, validate_grounding)
            safety_result: tuple[GuardrailDecision, float] | None = None
            validation_result: tuple[AnswerValidation, float] | None = None
            safety_error: Exception | None = None
            validation_error: Exception | None = None
            try:
                safety_result = safety_future.result()
            except Exception as exc:
                safety_error = exc
            try:
                validation_result = validation_future.result()
            except Exception as exc:
                validation_error = exc

        wall_duration_ms = (perf_counter() - checks_started) * 1000
        telemetry.post_checks_wall_duration_ms += wall_duration_ms
        if safety_result is not None:
            telemetry.output_guardrail_duration_ms += safety_result[1]
        if validation_result is not None:
            telemetry.answer_validation_duration_ms += validation_result[1]
        logger.info(
            "phase3.generation.post_checks_completed",
            extra={
                "request_id": generation_input.request_id,
                "stage": "post_generation_checks",
                "draft_attempt": draft_attempt,
                "status": (
                    "success"
                    if safety_error is None and validation_error is None
                    else "error"
                ),
                "output_guardrail_duration_ms": (
                    round(safety_result[1], 2) if safety_result is not None else None
                ),
                "answer_validation_duration_ms": (
                    round(validation_result[1], 2)
                    if validation_result is not None
                    else None
                ),
                "wall_duration_ms": round(wall_duration_ms, 2),
            },
        )
        if safety_error is not None:
            raise safety_error
        if validation_error is not None:
            raise validation_error
        assert safety_result is not None and validation_result is not None
        return safety_result[0], validation_result[0]

    def _log_retry(
        self,
        generation_input: GroundedGenerationInput,
        *,
        attempt: int,
        reason: str,
    ) -> None:
        logger.warning(
            "phase3.generation.retrying",
            extra={
                "request_id": generation_input.request_id,
                "stage": "generate_grounded_guidance",
                "attempt": attempt,
                "max_attempts": self._max_attempts,
                "reason": reason,
                "repair_policy_version": GENERATION_REPAIR_POLICY_VERSION,
            },
        )

    def _record_rejection(
        self,
        generation_input: GroundedGenerationInput,
        error: GenerationError,
        *,
        telemetry: _GenerationTelemetry,
        total_duration_ms: float,
    ) -> None:
        validation = getattr(error, "validation", None)
        validation_fields = (
            {
                "answer_validation_model": validation.model,
                "answer_validation_provider_request_id": (
                    validation.provider_request_id or "unknown"
                ),
                "faithfulness_probability": validation.faithfulness_probability,
                "citation_coverage_probability": (
                    validation.citation_coverage_probability
                ),
                "helpfulness_probability": validation.helpfulness_probability,
                "agency_probability": validation.agency_probability,
                "failed_dimensions": list(validation.failed_dimensions),
            }
            if validation is not None
            else {}
        )
        logger.warning(
            "phase3.generation.rejected",
            extra={
                "request_id": generation_input.request_id,
                "stage": "generate_grounded_guidance",
                "error_type": type(error).__name__,
                **telemetry.as_fields(total_duration_ms=total_duration_ms),
                **validation_fields,
            },
        )
        self._audit.record(
            AuditEvent(
                event_type="phase3.generation.rejected",
                request_id=generation_input.request_id,
                outcome="rejected",
                metadata={
                    "model": self._model_name,
                    "prompt_version": GENERATION_PROMPT_VERSION,
                    "error_type": type(error).__name__,
                    **telemetry.as_fields(total_duration_ms=total_duration_ms),
                    **validation_fields,
                },
            )
        )

    _classification_value = staticmethod(repair.classification_value)
    _presentation_trait = staticmethod(parsing.presentation_trait)
    _parse_presentation = staticmethod(parsing.parse_presentation)
    _content = staticmethod(parsing.content)
    _validate_completion = staticmethod(parsing.validate_completion)
    _validate_no_reasoning_leakage = staticmethod(parsing.validate_no_reasoning_leakage)
    _validate_agency_language = staticmethod(parsing.validate_agency_language)
    _validate_citations = staticmethod(parsing.validate_citations)
