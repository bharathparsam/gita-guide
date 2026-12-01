from __future__ import annotations

from typing import Any

from app.models.generation import GroundedGenerationInput


def deterministic_repair_instruction(allowed_citations: str) -> str:
    return (
        "The previous draft failed deterministic output validation. Regenerate "
        "the complete answer using exactly the 'What Krishna said' and 'How to "
        "overcome' headings. The 'What Krishna said' section MUST contain at least "
        "one of these exact citations: "
        f"{allowed_citations}. Start the practical paragraph with a relevant situation. "
        "Mark an invented example as hypothetical. Begin the first suggested action "
        "with 'If it feels useful, you could'. Keep each action in its own short "
        "sentence. Use ASD-STE100 clarity principles: simple words, active voice, "
        "at most 25 words per descriptive sentence and 20 per action sentence. "
        "Keep the response within 200 words. Do not use must, should, need to, or have to. Do not "
        "discuss this correction."
    )


def semantic_repair_instruction(validation: Any, allowed_citations: str) -> str:
    failed_dimensions = set(getattr(validation, "failed_dimensions", ()))
    targeted_instructions: list[str] = []
    if "agency" in failed_dimensions:
        targeted_instructions.append(
            "The agency check failed. Do not quote imperative, condemnatory, "
            "shaming, or divine-first-person source wording. Paraphrase the "
            "supported principle descriptively, and make every proposed action "
            "clearly optional."
        )
    if "helpfulness" in failed_dimensions:
        targeted_instructions.append(
            "The helpfulness check failed. Replace the practical paragraph with "
            "one connected response sequence that addresses the central problem and "
            "starts with a specific situation. Use an event the user described, or "
            "clearly mark an illustrative situation as hypothetical. Acknowledge "
            "the difficulty briefly. Explain what the user could do or say next, "
            "and why it may help. A pause alone is not enough: return to the problem. "
            "Name when the user could try it and one visible or countable behavior they "
            "could complete today. For a complex dilemma, use the sequence to clarify "
            "one constraint, begin a needed conversation, or test one reversible next "
            "step without implying that it solves everything. Avoid generic phrases such as "
            "'focus on what you can control' unless you name the exact next action. "
            "Keep the steps connected instead of adding unrelated exercises. Do not merely recommend a virtue. Prefer "
            "ordinary conduct over abstract reflection or specialized breath, "
            "gaze, posture, or energy-control techniques."
        )
    if "faithfulness" in failed_dimensions:
        targeted_instructions.append(
            "The faithfulness check failed. Remove every interpretation not "
            "directly entailed by the supplied passages."
        )
    if "citation_coverage" in failed_dimensions:
        targeted_instructions.append(
            "The citation-coverage check failed. Put the supporting allowed "
            "citation at the end of every scriptural claim."
        )
    targeted = " ".join(targeted_instructions)
    return (
        "An independent quality check rejected the previous draft. Rewrite it from "
        "scratch. Begin the principle with 'Krishna teaches that'. Address the "
        "user's exact situation with a brief scene and one small optional response sequence; do "
        "not merely restate the passage. Preserve "
        "choice and avoid directives, moral pressure, diagnosis, divine authority, "
        "or guaranteed outcomes. Keep every scriptural claim narrow and supported "
        f"by one of these exact citations: {allowed_citations}. Begin the first action "
        "with 'If it feels useful, you could'. Use simple words and active voice. "
        "Keep descriptions to 25 words per sentence and actions to 20 words per sentence. "
        "Aim for 8 to 15 words. Split long sentences and give each action its own sentence. "
        "Avoid contractions and idioms. Use at most 200 words. End the practical "
        f"paragraph with the required agency sentence. {targeted} "
        "Do not discuss the writing standard, quality check, or scores."
    )


def application_focus(generation_input: GroundedGenerationInput) -> str:
    classification = generation_input.classification
    message = generation_input.message.casefold()
    if classification.primary_situation == "relationship_conflict" or (
        classification.root_conflict == "duty_conflict"
        and any(
            word in message for word in ("family", "wife", "husband", "child", "kids")
        )
    ):
        return (
            "Address the relationship or responsibility conflict itself. Prefer one "
            "specific communication, information-gathering, or reversible planning step "
            "over an action that touches only a side issue."
        )
    if classification.primary_situation == "grief" or any(
        phrase in message
        for phrase in ("trauma", "depression", "relationship gone bad", "breakup")
    ):
        return (
            "Address the immediate emotional burden without minimizing it. Prefer a step "
            "that reduces isolation, postpones an impulsive reaction, or invites support "
            "from a trusted person or qualified professional."
        )
    if classification.primary_situation == "discipline" and any(
        word in message for word in ("attentive", "attention", "focus", "concentrat")
    ):
        return (
            "Address attention through an ordinary repeatable behavior: choose one task, "
            "notice a distraction, and visibly return to the task. Do not use specialized "
            "breath restriction or fixed-gaze techniques."
        )
    if classification.primary_situation in {"confusion", "purpose"}:
        return (
            "Address the decision or direction question with one bounded clarification or "
            "reversible next step rather than generic encouragement."
        )
    return (
        "Address the user's central concern with one observable, low-risk action that can "
        "be attempted today and is honestly connected to the supplied evidence."
    )


def classification_value(
    generation_input: GroundedGenerationInput,
    field: str,
) -> str:
    if field in generation_input.classification.low_confidence_fields:
        return "uncertain; rely on the user message instead"
    return str(getattr(generation_input.classification, field)).replace("_", " ")
