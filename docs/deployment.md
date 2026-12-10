# Deployment and configuration

[Back to README](../README.md) · [API and evaluation](api-and-evaluation.md)

## Deploy to Vercel

Deploy **two Vercel projects from the same Git repository**, with separate root directories:

| Vercel project | Root directory | Environment template |
| --- | --- | --- |
| `gita-guide-api` | `.` | [`.env.example`](../.env.example) |
| `gita-guide-web` | `web` | [`web/.env.example`](../web/.env.example) |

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
