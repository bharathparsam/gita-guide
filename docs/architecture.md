# Architecture and AI pipeline

[Back to README](../README.md) · [AI governance](ai-governance.md)

## System architecture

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

JEV defaults to `typesafe/jev-1.13` via OpenRouter’s typed decision endpoint. It returns a scope probability and one primary label each for situation, emotion, inner conflict, and Gita trait. [Pydantic contracts](../app/models/classification.py) reject unknown fields and invalid confidence ranges; the [classifier](../app/classifiers/jev_classifier.py) flags fields below the default 0.60 confidence threshold. Uncertain scope decisions prevent automated retrieval. Other uncertain fields are omitted from query expansion. Safety’s 0.80 allow-confidence rule is a separate policy.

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
3. injects curated trait and situation anchors and reserves shortlist slots for them;
4. applies maximal marginal relevance;
5. limits regular MMR selections to two passages per chapter by default; reserved anchors are selected first and can exceed that cap.

Curated anchors address a semantic-search weakness: a short phrase such as “argument with my wife” may not resemble ancient wording about kind conduct or non-offending speech. Anchors receive reserved shortlist slots but still have to pass the same JEV validation as every other result.

This is deterministic local reranking, not a hosted cross-encoder reranker. The default MMR score is `0.8 × query similarity − 0.2 × maximum similarity to a selected passage`. It balances relevance against redundant evidence. See [`rerank_mmr`](../app/retrieval/gita_vector_retriever.py) and the [retrieval policy](../app/services/retrieval_service.py).

### 4. Validate evidence before generation

Up to five shortlisted candidates go to JEV in one typed decision request. For each passage, JEV answers three separate questions:

- Does this passage directly address a specific part of the user’s situation, emotion, or inner conflict?
- Can an answer use the principle actually stated in the passage without inventing a teaching or stretching a metaphor?
- Does the passage offer an actionable principle for this request?

The minimum of the three scores must meet the configured threshold (default 0.65). Approved passages are sorted by that minimum score, with MMR score as a tie-breaker. At most three cross the typed generation boundary. If none survive, DeepSeek is never called.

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
