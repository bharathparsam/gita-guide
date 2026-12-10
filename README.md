# Gita Guide

Practical reflections grounded in the Bhagavad Gita, with cited verses and guidance for everyday emotions, situations, and decisions.

**[Try Gita Guide](https://gita-guide-web.vercel.app)** · [AI pipeline](docs/architecture.md) · [AI governance](docs/ai-governance.md)

## From a concern to a reflection

Ask something like, “I am anxious about an outcome I cannot control.” Gita Guide looks for relevant teachings and returns **What Krishna said**, **How to overcome**, and a supporting verse/sloka. Suggestions remain optional and preserve the reader’s judgment.

- **Grounded answers:** generation receives only passages approved by an evidence gate.
- **Traceable verses:** chapter, verse, speaker, and source attribution stay attached to retrieved text.
- **Conversation context:** bounded memory helps with follow-up questions; refreshing clears the conversation.
- **Offline exploration:** curated reflections, trait browsing, and read-aloud playback. Curated content is labeled separately from live guidance.

## How the AI works

```mermaid
flowchart TD
    A[Guest message and bounded context] --> B[Local and JEV input safety]
    B --> C[JEV typed classification]
    C --> D[OpenAI query embedding]
    D --> E[Local cosine search and MMR reranking]
    E --> F[JEV passage validation]
    F -->|Approved evidence| G[DeepSeek grounded generation]
    G --> H[Citation checks and JEV safety and quality gates]
    H --> I[Cited reflection or structured rejection]
```

| Stage | Implementation | Why it matters |
| --- | --- | --- |
| Classification | **JEV** (`typesafe/jev-1.13`) via OpenRouter returns typed scope, situation, emotion, inner conflict, and Gita trait decisions with confidence values. | Low-confidence fields are omitted from query expansion rather than treated as facts about the user. |
| Embeddings | **OpenAI `text-embedding-3-small`**, via OpenRouter, maps passages and queries into **1,536-dimensional vectors**. The bundled corpus has **1,860 chunks** covering all 700 verses. | Semantic search connects everyday wording to relevant scripture; corpus and vector checksums preserve provenance. |
| Retrieval and reranking | Local NumPy cosine search retrieves **20 candidates**, supplemented by curated anchors. **Maximal marginal relevance (MMR)** balances relevance and diversity, using a default weight of **0.8**. | Reduces repetitive evidence. The regular MMR selection limits chapter concentration; anchors receive reserved slots but must still pass validation. |
| Evidence validation | JEV checks up to **5 passages** for relevance, grounding, and actionability. Accepted passages are ordered by validation score, then rerank score; at most **3** reach generation. | Similarity alone cannot authorize evidence. No approved passages means no generative draft. |
| Generation and checks | **DeepSeek V4.1 Flash** composes the reflection. Deterministic citation checks and separate JEV output-safety and answer-quality calls check the result. | Evaluates faithfulness, citation coverage, helpfulness, and user agency before returning live guidance. |

These are repository defaults, not guarantees of model accuracy. Reranking uses local MMR; JEV provides the subsequent evidence gate. See the [pipeline details and code entry points](docs/architecture.md).

## AI governance in practice

An answer can sound reassuring and still misquote a verse, misread someone’s concern, or turn a suggestion into an instruction. Gita Guide addresses these risks at several points in the pipeline.

The table relates existing controls to **[NIST AI RMF 1.0](https://airc.nist.gov/airmf-resources/airmf/5-sec-core/)**, a voluntary risk management framework. Its four functions work together, with governance spanning the lifecycle.

| Function | The project question | Concrete evidence |
| --- | --- | --- |
| **GOVERN** | What boundaries must a release respect? | Explicit release/private-beta settings, versioned prompts and policies, and recorded source provenance. |
| **MAP** | What could go wrong in reflective guidance? | Scope checks and source/speaker filters address unrelated requests and misattribution; documented limits address emotional vulnerability and one source edition’s perspective. |
| **MEASURE** | How can we check whether controls work? | Evaluation suites cover classification, retrieval, grounded answers, and adversarial inputs. Release checks include dataset hashes and explicit quality thresholds. |
| **MANAGE** | What happens when confidence or evidence is insufficient? | Safety rejection, evidence abstention, bounded answer repair, and a disclosed curated fallback for a helpfulness-only failure. |

This is a project-level mapping, **not a NIST certification or a claim of complete framework adoption**. Automated JEV checks are model judgments, not human review. The [governance case study](docs/ai-governance.md) connects risks to code, explains the evaluation gates, and identifies remaining work such as independent review, bias assessment, and durable audit storage.

## Run locally

You need **Python 3.10+**, **Node.js 20+**, and an **OpenRouter API key** with access to the configured models. Provider calls may incur charges.

Start the API from the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Add `OPENROUTER_API_KEY` to `.env`, then start the API:

```bash
uvicorn index:app --host 127.0.0.1 --port 8000
```

In another terminal, start the web app:

```bash
cd web
npm ci
cp .env.example .env.local
npm run dev
```

Use the same `APP_API_KEY` in both environment files. The templates use local defaults; Upstash and LangSmith are optional locally. Open **[localhost:3000](http://localhost:3000)**. API readiness: `http://127.0.0.1:8000/health/ready`.

## Stack and documentation

**Next.js 16 · React 19 · TypeScript · FastAPI · Pydantic · LangChain · NumPy · OpenRouter · Redis/Upstash · LangSmith · Vercel**

| Guide | Contents |
| --- | --- |
| [Architecture and AI pipeline](docs/architecture.md) | Embeddings, query expansion, MMR, JEV decisions, memory, caching, and repository layout |
| [AI governance case study](docs/ai-governance.md) | NIST AI RMF mapping, risk scenarios, implementation evidence, and governance gaps |
| [Deployment and configuration](docs/deployment.md) | Two Vercel projects, environment settings, secrets, and smoke checks |
| [API and evaluation](docs/api-and-evaluation.md) | Endpoints, deterministic tests, live evaluation suites, and release checks |

## Limits and privacy

Gita Guide offers reflection, not therapy, diagnosis, or emergency support. Page memory clears on refresh, but model providers process request content, and optional LangSmith traces can contain it. The corpus represents one recorded source edition; provenance does not establish redistribution rights. See [privacy and limitations](docs/api-and-evaluation.md#privacy-safety-and-honest-limitations).
