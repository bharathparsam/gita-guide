from __future__ import annotations

import math
import os
from collections.abc import Sequence
from time import perf_counter

import requests
from langchain_core.embeddings import Embeddings

from app.inference import OPENROUTER_BASE_URL, require_openrouter_base_url
from app.observability.logging import get_logger, prompt_log_fields
from app.observability.metrics import NoOpMetricSink, PhaseOneMetrics
from app.reliability import (
    CircuitBreaker,
    CircuitBreakerOpenError,
    RetryPolicy,
    call_with_resilience,
    raise_for_provider_status,
)

DEFAULT_EMBEDDING_MODEL = "openai/text-embedding-3-small"
EMBEDDING_DIMENSIONS = 1536
logger = get_logger("openrouter_embeddings")


class OpenRouterEmbeddingError(RuntimeError):
    """Raised when OpenRouter does not return a valid embedding response."""


class OpenRouterEmbeddings(Embeddings):
    """LangChain client for the corpus embedding model through OpenRouter.

    Queries and passages use the same embedding space. Text is never written to
    application logs; only its HMAC fingerprint and size are.
    """

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = OPENROUTER_BASE_URL,
        model: str = DEFAULT_EMBEDDING_MODEL,
        batch_size: int = 32,
        timeout_seconds: float = 60.0,
        max_attempts: int = 2,
        session: requests.Session | None = None,
        circuit_breaker: CircuitBreaker | None = None,
        metrics: PhaseOneMetrics | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("OPENROUTER_API_KEY is required for embeddings")
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than zero")
        self.api_key = api_key
        self.base_url = require_openrouter_base_url(base_url)
        self.model = model
        self.batch_size = batch_size
        self.timeout_seconds = timeout_seconds
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self.max_attempts = max_attempts
        self.session = session or requests.Session()
        self.circuit_breaker = circuit_breaker or CircuitBreaker(
            failure_threshold=5,
            recovery_seconds=30,
        )
        self.metrics = metrics or PhaseOneMetrics(NoOpMetricSink())

    @classmethod
    def from_environment(
        cls,
        *,
        session: requests.Session | None = None,
        metrics: PhaseOneMetrics | None = None,
    ) -> OpenRouterEmbeddings:
        api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
        return cls(
            api_key=api_key,
            base_url=os.getenv(
                "OPENROUTER_EMBEDDING_URL",
                OPENROUTER_BASE_URL,
            ),
            model=os.getenv("OPENROUTER_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL),
            batch_size=int(os.getenv("OPENROUTER_EMBEDDING_BATCH_SIZE", "32")),
            timeout_seconds=float(
                os.getenv("OPENROUTER_EMBEDDING_TIMEOUT_SECONDS", "60")
            ),
            max_attempts=int(os.getenv("PROVIDER_MAX_ATTEMPTS", "2")),
            session=session,
            metrics=metrics,
        )

    @property
    def endpoint(self) -> str:
        if self.base_url.endswith("/embeddings"):
            return self.base_url
        return f"{self.base_url}/embeddings"

    def _embed_batch(
        self,
        texts: Sequence[str],
        *,
        input_type: str,
    ) -> list[list[float]]:
        if input_type not in {"query", "passage"}:
            raise ValueError("input_type must be query or passage")
        normalized = [text.strip() for text in texts]
        if not normalized or any(not text for text in normalized):
            raise ValueError("Embedding inputs cannot be empty")
        payload = {
            "model": self.model,
            "input": normalized,
            "encoding_format": "float",
        }
        logger.info(
            "model.prompt.prepared",
            extra={
                "stage": "embed_gita_retrieval",
                "provider": "openrouter",
                "model": self.model,
                "prompt_kind": f"embedding_{input_type}",
                "batch_size": len(normalized),
                **prompt_log_fields(payload),
            },
        )
        started = perf_counter()

        def send_request() -> requests.Response:
            response = self.session.post(
                self.endpoint,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=self.timeout_seconds,
            )
            raise_for_provider_status(response)
            return response

        try:
            response = call_with_resilience(
                send_request,
                retry_on=(requests.Timeout, requests.ConnectionError),
                retry_policy=RetryPolicy(max_attempts=self.max_attempts),
                circuit_breaker=self.circuit_breaker,
            )
            body = response.json()
            raw_data = body["data"]
        except (
            requests.RequestException,
            CircuitBreakerOpenError,
            ValueError,
            KeyError,
            TypeError,
        ) as exc:
            duration_seconds = perf_counter() - started
            self.metrics.provider_call(
                provider="openrouter",
                operation=(
                    "query_embedding" if input_type == "query" else "passage_embedding"
                ),
                status="error",
                duration_seconds=duration_seconds,
            )
            logger.exception(
                "model.response.failed",
                extra={
                    "stage": "embed_gita_retrieval",
                    "provider": "openrouter",
                    "model": self.model,
                    "batch_size": len(normalized),
                    "duration_ms": round(duration_seconds * 1000, 2),
                },
            )
            raise OpenRouterEmbeddingError(
                f"OpenRouter embedding request failed: {exc}"
            ) from exc
        try:
            if not isinstance(raw_data, list) or len(raw_data) != len(normalized):
                raise OpenRouterEmbeddingError(
                    "OpenRouter returned the wrong embedding count"
                )

            if any(not isinstance(item, dict) for item in raw_data):
                raise OpenRouterEmbeddingError(
                    "OpenRouter returned invalid embedding entries"
                )
            ordered = sorted(raw_data, key=lambda item: item.get("index", -1))
            vectors: list[list[float]] = []
            for expected_index, item in enumerate(ordered):
                if not isinstance(item, dict) or item.get("index") != expected_index:
                    raise OpenRouterEmbeddingError(
                        "OpenRouter returned invalid embedding indexes"
                    )
                vector = item.get("embedding")
                if not isinstance(vector, list) or len(vector) != EMBEDDING_DIMENSIONS:
                    raise OpenRouterEmbeddingError(
                        "OpenRouter returned an unexpected embedding dimension"
                    )
                if any(
                    isinstance(value, bool) or not isinstance(value, (int, float))
                    for value in vector
                ):
                    raise OpenRouterEmbeddingError(
                        "OpenRouter returned a non-numeric embedding"
                    )
                resolved = [float(value) for value in vector]
                if not all(math.isfinite(value) for value in resolved):
                    raise OpenRouterEmbeddingError(
                        "OpenRouter returned a non-finite embedding"
                    )
                vectors.append(resolved)
        except (OpenRouterEmbeddingError, TypeError, ValueError) as exc:
            duration_seconds = perf_counter() - started
            self.metrics.provider_call(
                provider="openrouter",
                operation=(
                    "query_embedding" if input_type == "query" else "passage_embedding"
                ),
                status="error",
                duration_seconds=duration_seconds,
            )
            logger.warning(
                "model.response.invalid",
                extra={
                    "stage": "embed_gita_retrieval",
                    "provider": "openrouter",
                    "model": self.model,
                    "error_type": type(exc).__name__,
                    "duration_ms": round(duration_seconds * 1000, 2),
                },
            )
            if isinstance(exc, OpenRouterEmbeddingError):
                raise
            raise OpenRouterEmbeddingError(
                "OpenRouter returned an invalid embedding"
            ) from exc
        duration_seconds = perf_counter() - started
        provider_request_id = body.get("id") or response.headers.get("x-request-id")
        self.metrics.provider_call(
            provider="openrouter",
            operation=(
                "query_embedding" if input_type == "query" else "passage_embedding"
            ),
            status="success",
            duration_seconds=duration_seconds,
        )
        logger.info(
            "model.response.received",
            extra={
                "stage": "embed_gita_retrieval",
                "provider": "openrouter",
                "model": self.model,
                "provider_request_id": provider_request_id,
                "embedding_count": len(vectors),
                "embedding_dimensions": EMBEDDING_DIMENSIONS,
                "duration_ms": round(duration_seconds * 1000, 2),
            },
        )
        return vectors

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            vectors.extend(
                self._embed_batch(
                    texts[start : start + self.batch_size],
                    input_type="passage",
                )
            )
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self._embed_batch([text], input_type="query")[0]
