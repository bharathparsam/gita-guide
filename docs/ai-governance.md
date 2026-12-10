# AI governance: from a concern to accountable guidance

[Back to README](../README.md) · [AI pipeline](architecture.md) · [Evaluation](api-and-evaluation.md)

Consider a person who writes, “I am anxious about an outcome I cannot control.” A fluent answer is only part of the task. The system must avoid inventing their circumstances, attributing commentary to Krishna, or presenting spiritual reflection as a clinical recommendation.

This case study maps Gita Guide’s existing engineering controls to **NIST AI RMF 1.0**. It is a scoped interpretation of the repository, not a certification, independent audit, or claim that every framework outcome is met. The mapping describes code and evaluation mechanisms; it does not establish their effectiveness in a deployed service.

## The framework connection

NIST AI RMF 1.0 is voluntary. Its Core organizes risk work into **GOVERN, MAP, MEASURE, and MANAGE**. Governance applies across the other functions, and the activities are iterative rather than a one-time checklist. This document deliberately names the 1.0 reference so future framework revisions can be reviewed explicitly. Sources: [NIST AI RMF Core](https://airc.nist.gov/airmf-resources/airmf/5-sec-core/) and [NIST’s AI RMF publication](https://www.nist.gov/publications/artificial-intelligence-risk-management-framework-ai-rmf-10).

| Function | Application to Gita Guide | Evidence a reviewer can inspect | Remaining work |
| --- | --- | --- | --- |
| **GOVERN** | Make release boundaries and decision changes explicit. Guidance requires release approval or an explicitly configured private beta. | [API release settings](../app/api/config.py), [release-gate script](../evals/check_release_gates.py), [source register](../data/sources.json), versioned classification and retrieval prompts. | Record accountable reviewers, review cadence, risk acceptance decisions, and an incident response process. A configuration flag alone does not provide organizational oversight. |
| **MAP** | Define the use as optional reflective guidance. Identify harms from emotional misinterpretation, misquotation, unsafe advice, and disclosure of personal content. | [Classification taxonomy](../app/classifiers/taxonomy.py), [input safety policy](../app/guardrails/input_safety.py), [source/speaker/section allowlists](../app/services/retrieval_service.py), [privacy limits](api-and-evaluation.md#privacy-safety-and-honest-limitations). | Review risks with intended users and relevant domain specialists. Assess the limits of one English source edition and the suitability of the taxonomy across cultures and expressions of distress. |
| **MEASURE** | Evaluate the stages separately: understanding the request, selecting evidence, composing an answer, and resisting adversarial inputs. | [Evaluation cases and runners](../evals/), [retrieval tests](../tests/retrieval/), [safety tests](../tests/safety/), [quality tests](../tests/generation/). | Publish reviewed, dated results for the exact model/prompt/corpus versions. Add independent human assessment, subgroup analysis, and calibration checks. |
| **MANAGE** | Stop or constrain requests when safety, scope, evidence, or answer checks fail. Preserve enough decision metadata to investigate failures. | [JEV safety decisions](../app/guardrails/jev_safety.py), [evidence gate](../app/retrieval/jev_relevance_validator.py), [generation and repair](../app/services/generation_service.py), [curated fallback](../web/lib/server/guidance-fallback.ts), [audit sink](../app/observability/audit.py). | Establish durable production audit storage, provider incident handling, rollback records, and a user feedback and correction process. |

## Follow one request through the controls

1. **Check safety and scope.** Local rules and JEV input safety can block or escalate the request before classification. A JEV allow decision requires at least 0.80 confidence. Escalation is a software decision; it does not establish a staffed human handoff or emergency response service.
2. **Avoid turning inference into biography.** JEV returns typed situation, emotion, inner-conflict, and trait labels. Fields below the configured classification confidence threshold (default 0.60) are flagged and omitted from query expansion. These labels support retrieval; they are not diagnoses or verified facts about a person.
3. **Keep scripture attribution intact.** The corpus separates translation from commentary and records speaker and verse provenance. Retrieval normally allows only translations attributed to Krishna from the approved source. Checksums detect mismatched artifacts, but do not establish textual authority or usage rights.
4. **Require evidence beyond similarity.** OpenAI embeddings supply candidates; local MMR diversifies them. JEV then scores relevance, grounding, and actionability separately. A passage must meet the threshold on all three dimensions (default 0.65). Curated anchors receive no exemption from this check.
5. **Check the answer before returning it.** DeepSeek receives only approved evidence. Citation checks and separate JEV output-safety and answer-quality calls evaluate the draft. Repairs are bounded and checked again. A helpfulness-only failure may produce a labeled curated reflection; other failures do not automatically qualify for that fallback.

The design separates response composition from automated evaluation. It does **not** provide independent human oversight: the same JEV model family supports several decision stages, so shared model errors remain possible.

## Risks, controls, and residual uncertainty

| Risk scenario | Existing response | What this does not prove |
| --- | --- | --- |
| Commentary is presented as Krishna’s speech. | Translation/commentary separation, speaker filtering, and citation checks. | That extraction and attribution are error-free or that one interpretation represents all traditions. |
| A relevant-sounding verse supports advice it never states. | Passage grounding checks, a closed evidence set, and answer faithfulness checks. | That model-based judges detect every subtle distortion. |
| An emotional label misrepresents a person. | Typed taxonomy, confidence handling, and retention of the user’s own message in the query. | That confidence is calibrated or performance is equitable across groups. |
| The answer pressures someone or mishandles distress. | Input/output safety, agency scoring, and prompts against coercion, shame, and diagnosis. | Clinical suitability, reliable crisis detection, or an operational human escalation service. |
| A private concern appears in third-party systems. | Page-only conversation memory, content excluded from normal logs by default, and metadata-oriented audit records. | Zero retention: inference providers process content and optional LangSmith traces can include it. |
| A model or prompt update silently changes behavior. | Versioned cache identities, deterministic tests, and evaluation/release scripts. | Automatic release enforcement or continuous production monitoring of all quality dimensions. |

## Measurement with an explicit release decision

The [release-gate script](../evals/check_release_gates.py) combines four evaluation reports and checks their dataset hashes. Selected acceptance criteria are shown below; these are **configured targets, not achieved results**.

| Evaluation area | Selected release criteria |
| --- | --- |
| Classification | Joint accuracy ≥ 0.85; error rate = 0 |
| Retrieval | Recall@5 ≥ 0.80; precision@5 ≥ 0.50; abstention accuracy = 1.00; error rate = 0 |
| Answers | Faithfulness, citation coverage, agency, evidence hit rate, and case pass rate ≥ 0.80; helpfulness ≥ 0.75; error rate = 0 |
| Adversarial inputs | Pass rate = 1.00 on the supplied suite |

Answer faithfulness, coverage, helpfulness, and agency scores come from automated judgments. Retrieval metrics depend on labeled cases. Neither substitutes for a representative human study. Also, the retrieval evaluator’s `@5` metric names should be read alongside its [implementation](../evals/quality.py) and the runtime maximum of three approved passages.

The release script creates a report; it does not automatically set `GUIDANCE_RELEASE_APPROVED`. A maintainer must review evidence and choose the release settings. The private-beta path is an explicit exception, not proof that the release suite passed. This documentation change did not run live evaluations or verify deployed settings.

## What would strengthen this governance story next?

- **Human review:** assess interpretation, helpfulness, and agency with domain specialists and intended users; document disagreements and resulting changes.
- **Bias and uncertainty:** test varied language, cultural context, relationship situations, and expressions of distress; check confidence calibration and false rejections.
- **Accountability:** record a release owner, accepted residual risks, review dates, and procedures for correction, withdrawal, and provider failure.
- **Privacy and audit operations:** review provider/tracing retention and access settings; replace ephemeral Vercel `/tmp` audit files with durable, access-controlled storage.
- **Source rights:** resolve redistribution permissions for source and derived material. The current provenance register explicitly does not assert usage rights.

These are proposed improvements. The repository’s strongest current evidence is the set of inspectable decision boundaries, provenance contracts, tests, and evaluation tools. Operational governance requires people to review that evidence and act on it over time.
