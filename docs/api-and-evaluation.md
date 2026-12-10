# API and evaluation

[Back to README](../README.md) · [AI governance](ai-governance.md)

## API

For the interactive command-line guide, run `python -m app.cli` from the repository root after completing the README’s API setup.

The primary endpoint is `POST /v1/guidance`. The browser calls `POST /api/chat` on the Next.js application; that server-only route adds the private backend credential, idempotency, rate limiting, and bounded conversation context before contacting FastAPI. There is no end-user sign-in flow.

The API returns:

- server-generated request ID;
- cited guidance and structured presentation fields;
- grounded corpus chunk IDs;
- resolved generation and validation models;
- JEV probabilities for faithfulness, citation coverage, helpfulness, and agency;
- the next bounded conversation summary and recent-turn window.

Additional endpoints:

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health/live` | Process liveness |
| `GET` | `/health/ready` | Service initialization status |
| `GET` | `/health/diagnostics` | Startup failure details, API-key protected |
| `POST` | `/v1/classifications` | Typed JEV classification |
| `POST` | `/v1/guidance` | Full grounded pipeline |
| `POST` | `/v1/conversations/summarize` | Bounded memory compaction |
| `GET` | `/metrics` | Prometheus metrics, API-key protected |

## Quality gates

Install test dependencies with `python -m pip install -r requirements-dev.txt`, then run the deterministic checks:

```bash
PYTHONPATH=. .venv/bin/python -m pytest -q
cd web && npm test && npm run build
```

Live evaluation suites make provider calls and may consume quota:

```bash
python -m evals.run_classification_evals
python -m evals.run_retrieval_evals
python -m evals.run_grounded_answer_evals
python -m evals.run_adversarial_evals
```

The evaluation data includes ambiguity, abstention, prompt-injection, emotional-transition, relationship-conflict, evidence-grounding, and citation cases. A model or prompt change is not “better” merely because it is faster; it must pass the relevant quality gates.

Save each live runner’s report with its `--output` option, then combine the reports:

```bash
python -m evals.check_release_gates \
  --classification var/evals/classification.json \
  --retrieval var/evals/retrieval.json \
  --answers var/evals/answers.json \
  --adversarial var/evals/adversarial.json \
  --output var/evals/release-gate.json
```

The input paths above are example report destinations, not bundled results. The checker verifies dataset hashes and configured metric thresholds and exits nonzero if a check fails. It does not update deployment settings or replace maintainer review. See [measurement and release decisions](ai-governance.md#measurement-with-an-explicit-release-decision) for targets and limits.

## Privacy, safety, and honest limitations

- This is reflective guidance, not therapy, diagnosis, emergency support, or a substitute for human judgment.
- Guest conversations live in page memory and disappear on refresh, but configured model and tracing providers still process request content under their own policies.
- Raw message content is excluded from normal application logs by default. LangSmith traces can contain inputs and outputs.
- The Vercel-compatible JSONL audit path uses ephemeral `/tmp`; it is a private-beta compatibility measure, not durable compliance storage.
- Hosted provider availability and rate limits remain external dependencies.
- The bundled source edition and derived corpus have recorded provenance in `data/sources.json`. Confirm redistribution rights before publicly distributing source or derived text.
