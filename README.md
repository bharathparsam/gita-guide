# Gita Guide

Gita Guide turns messages about emotions, situations, and decisions into practical reflections grounded in Bhagavad Gita passages. The guest chat returns “What Krishna said,” “How to overcome,” and a supporting verse/sloka. Classification, retrieval, generation, safety, and answer validation run as separate stages.

The interface also offers curated offline reflections, trait browsing, and read-aloud playback. Offline reflections are identified separately from live generated guidance.

## Architecture

```mermaid
flowchart TD
    U[Guest message + bounded session context] --> W[Next.js server proxy]
    W --> S[Local + JEV input safety]
    S --> C[JEV typed classification]
    C --> Q[Versioned query expansion]
    Q --> R[Local cosine retrieval]
    R --> M[Source filters + MMR + curated anchors]
    M --> V[JEV passage relevance gate]
    V -->|approved evidence only| G[DeepSeek V4.1 Flash]
    G --> O[JEV output safety]
    G --> A[JEV answer-quality gate]
    O --> P[Grounded response]
    A --> P
    P --> W

    REDIS[(Upstash Redis)] -. cache / idempotency / rate limit .- W
    REDIS -. shared cache .- C
    REDIS -. validated retrieval metadata .- V
    TRACE[(LangSmith)] -. trace tree .- S
    TRACE -. trace tree .- G
```

The Python API remains stateless. The browser sends a bounded conversation summary and recent complete turns with each request, then replaces its in-memory context with the server’s returned state. Refreshing the page clears the conversation.

## Grounded guidance pipeline

The pipeline preserves scripture provenance, verse boundaries, and speaker attribution. Local checks and JEV input safety run before JEV classifies scope, situation, emotion, inner conflict, and Gita trait. JEV returns a typed allow/block/escalate decision; uncertain or malformed decisions and provider failures stop the request. An allow decision requires at least 0.80 confidence.

### 1. Build a verifiable corpus

The ingestion pipeline reads the source edition recorded in `data/sources.json`, verifies its SHA-256 checksum, and produces stable, verse-aware chunks. Every chunk carries a source ID, chapter and verse range, speaker, section type, author attribution, source page, and readable Sanskrit sloka where available.

The processed corpus contains 1,860 chunks covering all 700 verses: 653 translation chunks and 1,207 commentary chunks. Translation and commentary remain explicitly separated so commentary cannot accidentally be presented as Krishna’s direct speech.

Passage embeddings are generated offline with `openai/text-embedding-3-small` through OpenRouter, normalized, checksummed, and committed as a 1,536-dimensional NumPy matrix. When initialized, the retriever verifies the corpus checksum, vector checksum, row count, dimensionality, and normalization before using the vectors.

### 2. Understand before searching

The retrieval query is more than the last user sentence. It combines:

- the current message, which always remains authoritative;
- bounded prior conversation context when it changes the meaning of the request;
- only high-confidence JEV classifications;
- a versioned mapping from everyday situations to vocabulary used by the Gita corpus;
- narrow message-intent expansions for underspecified questions such as “what makes a person perfect?” or “how can I improve my skill?”

Low-confidence fields are omitted instead of contaminating the query. This is important for short human messages, where one incorrect label can otherwise dominate dense retrieval.

### 3. Retrieve locally, then diversify

At runtime the OpenAI embedding model produces query embeddings through OpenRouter’s `/api/v1/embeddings` endpoint. All model inference uses `OPENROUTER_API_KEY`; there are no direct NVIDIA API calls. Cosine similarity against the bundled matrix runs locally with NumPy, removing a vector-database network hop and keeping the exact ranking implementation under test.

The pipeline then:

1. restricts candidates to the approved source, translation sections, and Krishna as speaker;
2. retrieves 20 dense candidates;
3. injects curated trait and situation anchors as candidates—not automatic winners;
4. applies maximal marginal relevance;
5. limits chapter concentration so one thematic cluster does not crowd out alternatives.

Curated anchors solve a real semantic-search weakness: a short phrase such as “argument with my wife” may not resemble ancient wording about kind conduct or non-offending speech. Anchors guarantee that those passages are considered, but they still have to pass the same independent validation as every other result.

### 4. Validate evidence before generation

The five best diverse candidates go to JEV in one typed decision request. For each passage, JEV answers two separate questions:

- Does this passage directly address a specific part of the user’s situation, emotion, or inner conflict?
- Can an answer use the principle actually stated in the passage without inventing a teaching or stretching a metaphor?

Only candidates above the configured relevance threshold survive. At most three approved passages cross the typed generation boundary. If none survive, DeepSeek is never called.

### 5. Generate from a closed evidence set

DeepSeek receives the user context, typed classification, and only the approved passages. It must use supplied citation labels, follow a stable two-section response format, and avoid diagnosis, coercion, shame, fabricated verses, or claims of divine authority.

After deterministic format and citation checks, JEV output safety and JEV answer validation run concurrently. JEV checks faithfulness, citation coverage, helpfulness, and user agency. Deterministic or semantic failures can receive bounded repair attempts; every repaired draft is checked again, and output-safety rejection stops generation. Unresolved failures return structured errors. A helpfulness-only failure can trigger a disclosed curated reflection in the web proxy.

Live answers use ASD-STE100 clarity principles: simple words, active voice, one main idea per sentence, and short sentences (up to 25 words for descriptions and 20 for actions). The guide keeps suggestions optional; it does not claim formal STE compliance. “How to overcome” starts with a relevant situation, acknowledges the difficulty, and explains one connected response sequence. Examples use explicit hypothetical wording when the user has not supplied details. The answer target is at most 200 words, with a default generation budget of 640 tokens. See [ASD-STE100 Issue 9](https://www.asd-ste100.org/assets/files/ASD-STE100_ISSUE9.pdf).

A single explicit verse request has a dedicated path that returns verified corpus text without a generative draft.

### 6. Cache decisions without hiding invalidation

Redis cache identities include the corpus checksum, embedding model, taxonomy, prompt versions, thresholds, filters, and reranking settings. Changing anything that could change a decision creates a new cache generation automatically. Retrieval values store approved chunk IDs and scores rather than user queries or verse text; the application rehydrates content from the verified local corpus.

Upstash Redis also coordinates idempotency and guest rate limiting across serverless instances. Conversation history is not stored in Redis.

Structured logs, Prometheus metrics, JSONL audit events, and optional LangSmith traces provide request-level diagnostics. LangSmith is an observability service; its traces can contain user content and require appropriate privacy and retention settings.

Key implementation entry points:

- `scripts/ingest_gita_pdf.py` — provenance-aware chunk construction;
- `scripts/embed_gita_chunks.py` — reproducible passage embeddings;
- `app/retrieval/gita_vector_retriever.py` — query construction, cosine search, and MMR;
- `app/retrieval/trait_anchors.py` — curated candidate coverage;
- `app/retrieval/jev_relevance_validator.py` — typed evidence decisions;
- `app/services/retrieval_service.py` — filters, cache identity, and orchestration;
- `app/services/generation_service.py` — closed-context generation and answer gates.

## Technology stack

| Layer | Technology | Responsibility |
| --- | --- | --- |
| Web | Next.js 16, React 19, TypeScript | Guest chat, in-page memory, server-side proxy |
| API | FastAPI, Pydantic | Typed ingress, lifecycle, error contracts |
| Orchestration | LangChain | Named, testable pipeline stages |
| Decisions and safety | JEV via OpenRouter | Input/output safety, classification, and independent quality gates |
| Generation | DeepSeek V4.1 Flash via OpenRouter | Grounded response composition |
| Embeddings | OpenAI text-embedding-3-small via OpenRouter | Query and corpus embeddings |
| Retrieval | NumPy cosine search + MMR | Local search over bundled vectors |
| Shared state | In-memory locally; Redis/Upstash in production | Cache, idempotency; Upstash guest rate limits |
| Observability | JSON logs, Prometheus, LangSmith | Correlated operations and model traces |
| Hosting | Vercel | Two projects from one repository |

## Repository layout

```text
.
├── app/
│   ├── api/
│   │   ├── application.py       # App creation and lifecycle
│   │   ├── dependencies.py      # Authentication and service access
│   │   ├── errors.py            # Shared HTTP errors and handlers
│   │   └── routes/              # Health, classification, guidance, conversation
│   ├── bootstrap.py             # Provider wiring and managed service construction
│   ├── cli.py                   # Interactive command-line entrypoint
│   ├── classifiers/             # JEV contracts and Gita taxonomy
│   ├── generation/              # Prompts, parsing, repair policy, exceptions
│   ├── guardrails/              # Local rules and JEV input/output safety
│   ├── retrieval/               # Local vector search and passage validation
│   ├── services/                # Pipeline orchestration and service protocol
│   ├── cache/                   # Decision caching, idempotency, single-flight
│   ├── reliability/             # Provider HTTP and resilience helpers
│   ├── models/                  # Typed pipeline contracts
│   └── observability/           # Logs, metrics, audit events
├── data/
│   ├── processed/               # Verse chunks, checksummed vectors, metadata
│   └── sources.json             # Source provenance and checksum
├── evals/                       # Live model evaluations and release gates
├── scripts/                     # Corpus preparation and operational checks
├── tests/                       # Backend tests grouped by subsystem
│   ├── api/
│   ├── classification/
│   ├── evaluation/
│   ├── generation/
│   ├── infrastructure/
│   ├── retrieval/
│   └── safety/
├── web/
│   ├── app/                     # Next.js pages and server API route
│   ├── components/chat/         # Reflection cards, offline browser, read-aloud UI
│   ├── hooks/                   # Speech playback lifecycle
│   └── lib/                     # Client helpers and server-only proxy helpers
├── index.py                     # Vercel FastAPI entrypoint
└── vercel.json                  # Backend function bundle and duration
```

## Run locally

### Prerequisites

- Python 3.10+
- Node.js 20+
- OpenRouter API key with JEV and DeepSeek access
- Optional for local development: Upstash and LangSmith

### 1. Start the API

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

The checked-in template already uses local defaults. Add your
`OPENROUTER_API_KEY`. Keep LangSmith tracing disabled
unless `LANGSMITH_API_KEY` contains a valid key, and make sure the frontend uses
the same `APP_API_KEY` value.

```bash
uvicorn index:app --host 127.0.0.1 --port 8000
```

Health endpoints:

```bash
curl http://127.0.0.1:8000/health/live
curl http://127.0.0.1:8000/health/ready
```

### 2. Start the web app

```bash
cd web
npm ci
cp .env.example .env.local
npm run dev
```

For local use, set `BACKEND_API_URL=http://127.0.0.1:8000` and use the same `APP_API_KEY` as the backend. Missing Upstash guest-rate-limit values are allowed only when Next.js is not running in production mode.

Open [http://localhost:3000](http://localhost:3000).

For the interactive command-line guide, run `python -m app.cli` from the repository root.

## Deploy to Vercel

Deploy **two Vercel projects from the same Git repository**, with separate root directories:

| Vercel project | Root directory | Environment template |
| --- | --- | --- |
| `gita-guide-api` | `.` | [`.env.example`](.env.example) |
| `gita-guide-web` | `web` | [`web/.env.example`](web/.env.example) |

### Backend project

1. Import the repository into Vercel.
2. Keep the root directory at the repository root.
3. Vercel detects the FastAPI entrypoint exported by `index.py`.
4. Add every variable from `.env.example` to Preview and Production, using real
   provider and Redis credentials.
5. Apply the production overrides shown below.
6. Mark API keys, tokens, and HMAC secrets as **Sensitive**.
7. Deploy and verify `/health/live` and `/health/ready`.

```dotenv
APP_ENVIRONMENT=production
CACHE_BACKEND=upstash
AUDIT_LOG_PATH=/tmp/gita-guide/phase1.jsonl
LANGSMITH_TRACING=true
```

Set `LANGSMITH_TRACING=false` in production if no valid LangSmith key is configured.

The backend `vercel.json` bundles the checksummed corpus and embedding artifacts and gives the function a 120-second ceiling. The deployed API is protected by `APP_API_KEY`; browser code never receives that key.

### Frontend project

1. Import the same repository a second time.
2. In **Settings → Build and Deployment**, set **Root Directory** to `web`.
3. Set **Framework Preset** to **Next.js**. Do not reuse the FastAPI backend project.
4. Leave Build Command and Output Directory on their framework defaults.
5. Add the five variables from `web/.env.example`.
6. Set `BACKEND_API_URL` to the deployed backend origin.
7. Set `APP_API_KEY` to exactly the backend value.
8. Deploy, submit a guest message, and correlate its `X-Request-ID` across both projects.

The frontend contains its own `web/vercel.json` with `"framework": "nextjs"`.
If a frontend build reports “No FastAPI entrypoint found,” Vercel is still building
the repository root or the project Framework Preset is still set to FastAPI.

Do not create `NEXT_PUBLIC_*` versions of any secret. Vercel environment changes apply only to new deployments, so redeploy after changing a value. See the [Vercel monorepo guide](https://vercel.com/docs/monorepos), [FastAPI guide](https://vercel.com/docs/frameworks/backend/fastapi), and [sensitive environment-variable guide](https://vercel.com/docs/environment-variables/sensitive-environment-variables).

### Production smoke test

```bash
curl -i https://YOUR_API_HOST/health/live

curl -i https://YOUR_API_HOST/v1/guidance \
  -H 'Content-Type: application/json' \
  -H 'X-API-Key: YOUR_SERVER_ONLY_KEY' \
  -H 'Idempotency-Key: deployment-smoke-001' \
  --data '{"message":"I am anxious about an outcome I cannot control.","conversation":{}}'
```

Keep `GUIDANCE_RELEASE_APPROVED=false` until the full evaluation manifest is reviewed. To enable guidance before release approval, explicitly set `GUIDANCE_API_ENABLED=true` and `GUIDANCE_PRIVATE_BETA_ENABLED=true` with `APP_API_KEY` configured.

## Environment design

All inference routes through OpenRouter: JEV safety/classification/validation, OpenAI embeddings, and DeepSeek generation/summaries. The model settings are `OPENROUTER_MODEL`, `OPENROUTER_EMBEDDING_MODEL`, and `OPENROUTER_GENERATION_MODEL`. Old `NVIDIA_*` settings are unused. Inference URL overrides must point to `https://openrouter.ai/api/v1`.

The embedding default is `openai/text-embedding-3-small`, matching the bundled vectors. A different embedding model requires a matching corpus embedding rebuild with `python -m scripts.embed_gita_chunks`; model mismatches fail closed. NVIDIA’s previous free model returned HTTP 410 during migration, and NVIDIA’s free endpoints prohibit personal/confidential inputs, so they are not used for this reflective chat. See the [OpenRouter embeddings API](https://openrouter.ai/docs/api/reference/embeddings) for the request contract.

Only deployment-critical values remain in the templates. Timeouts, thresholds, retrieval sizes, cache TTLs, and conversation-memory limits have validated application defaults and should not be copied into every environment unless an evaluated change requires an override.

Generate independent secrets:

```bash
openssl rand -hex 32  # APP_API_KEY
openssl rand -hex 32  # CACHE_HMAC_SECRET
openssl rand -hex 32  # PROMPT_FINGERPRINT_SECRET
openssl rand -hex 32  # GUEST_RATE_LIMIT_SECRET
```

Never reuse the guest-rate-limit secret as a cache or prompt-fingerprint secret.

## API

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

## Privacy, safety, and honest limitations

- This is reflective guidance, not therapy, diagnosis, emergency support, or a substitute for human judgment.
- Guest conversations live in page memory and disappear on refresh, but configured model and tracing providers still process request content under their own policies.
- Raw message content is excluded from normal application logs by default. LangSmith traces can contain inputs and outputs.
- The Vercel-compatible JSONL audit path uses ephemeral `/tmp`; it is a private-beta compatibility measure, not durable compliance storage.
- Hosted provider availability and rate limits remain external dependencies.
- The bundled source edition and derived corpus have recorded provenance in `data/sources.json`. Confirm redistribution rights before publicly distributing source or derived text.
