from __future__ import annotations

from unittest.mock import Mock

import pytest

from app.retrieval.openrouter_embeddings import (
    EMBEDDING_DIMENSIONS,
    OpenRouterEmbeddingError,
    OpenRouterEmbeddings,
)


def embedding_response(count: int, *, dimensions: int = EMBEDDING_DIMENSIONS) -> Mock:
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "model": "openai/text-embedding-3-small",
        "data": [
            {"object": "embedding", "index": index, "embedding": [0.1] * dimensions}
            for index in range(count)
        ],
    }
    return response


def test_openrouter_embeddings_use_one_space_for_passages_and_queries() -> None:
    session = Mock()
    session.post.side_effect = [embedding_response(2), embedding_response(1)]
    embeddings = OpenRouterEmbeddings(
        api_key="test-key",
        batch_size=2,
        session=session,
    )

    documents = embeddings.embed_documents(["Verse one", "Verse two"])
    query = embeddings.embed_query("fear of failure")

    assert len(documents) == 2
    assert len(query) == EMBEDDING_DIMENSIONS
    passage_payload = session.post.call_args_list[0].kwargs["json"]
    query_payload = session.post.call_args_list[1].kwargs["json"]
    assert "input_type" not in passage_payload
    assert passage_payload["input"] == ["Verse one", "Verse two"]
    assert "input_type" not in query_payload
    assert query_payload["input"] == ["fear of failure"]
    assert "dimensions" not in passage_payload
    for call in session.post.call_args_list:
        assert call.args[0] == "https://openrouter.ai/api/v1/embeddings"
        assert call.kwargs["headers"]["Authorization"] == "Bearer test-key"
        assert call.kwargs["json"]["model"] == "openai/text-embedding-3-small"


def test_openrouter_embeddings_batch_document_requests() -> None:
    session = Mock()
    session.post.side_effect = [embedding_response(2), embedding_response(1)]
    embeddings = OpenRouterEmbeddings(
        api_key="test-key",
        batch_size=2,
        session=session,
    )

    vectors = embeddings.embed_documents(["one", "two", "three"])

    assert len(vectors) == 3
    assert session.post.call_count == 2


def test_openrouter_embeddings_reject_wrong_dimensions() -> None:
    session = Mock()
    session.post.return_value = embedding_response(1, dimensions=4)
    embeddings = OpenRouterEmbeddings(api_key="test-key", session=session)

    with pytest.raises(OpenRouterEmbeddingError, match="dimension"):
        embeddings.embed_query("test")


@pytest.mark.parametrize(
    "url",
    [
        "https://integrate.api.nvidia.com/v1",
        "https://example.com/v1",
        "http://openrouter.ai/api/v1",
        "https://openrouter.ai.example.com/api/v1",
    ],
)
def test_embeddings_reject_non_openrouter_endpoints(url: str) -> None:
    with pytest.raises(ValueError, match="All inference must use"):
        OpenRouterEmbeddings(api_key="test-key", base_url=url)


def test_embeddings_read_only_openrouter_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "router-key")
    monkeypatch.setenv("NVIDIA_API_KEY", "retired-key")
    monkeypatch.setenv("NVIDIA_EMBEDDING_URL", "https://example.com/retired")
    monkeypatch.setenv("NVIDIA_EMBEDDING_MODEL", "retired-model")
    monkeypatch.delenv("OPENROUTER_EMBEDDING_URL", raising=False)
    monkeypatch.delenv("OPENROUTER_EMBEDDING_MODEL", raising=False)
    client = OpenRouterEmbeddings.from_environment()
    assert client.api_key == "router-key"
    assert client.endpoint == "https://openrouter.ai/api/v1/embeddings"
    assert client.model == "openai/text-embedding-3-small"


@pytest.mark.parametrize(
    "data",
    [
        [],
        [None],
        [{"index": 1, "embedding": [0.1] * 1536}],
        [{"index": 0, "embedding": [float("nan")] * 1536}],
        [{"index": 0, "embedding": [True] * 1536}],
    ],
)
def test_embeddings_reject_malformed_vectors(data: object) -> None:
    session = Mock()
    result = embedding_response(1)
    result.json.return_value["data"] = data
    session.post.return_value = result
    with pytest.raises(OpenRouterEmbeddingError):
        OpenRouterEmbeddings(api_key="test-key", session=session).embed_query("query")


def test_embedding_provider_outage_fails_closed() -> None:
    import requests

    session = Mock()
    session.post.side_effect = requests.ConnectionError("offline")
    with pytest.raises(OpenRouterEmbeddingError):
        OpenRouterEmbeddings(
            api_key="test-key", session=session, max_attempts=1
        ).embed_query("query")


def test_open_circuit_returns_typed_embedding_error() -> None:
    from app.reliability import CircuitBreaker

    circuit = CircuitBreaker(failure_threshold=1, recovery_seconds=30)
    circuit.record_failure()
    session = Mock()
    with pytest.raises(OpenRouterEmbeddingError):
        OpenRouterEmbeddings(
            api_key="test-key", session=session, circuit_breaker=circuit
        ).embed_query("query")
    session.post.assert_not_called()
