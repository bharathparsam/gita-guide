from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from collections.abc import Iterable, Sequence
from typing import Any, Protocol, cast

import numpy as np
from langchain_core.documents import Document
from langchain_core.runnables import Runnable, RunnableLambda

from app.models.classification import ClassificationResult

RETRIEVAL_QUERY_EXPANSION_VERSION = "gita-concepts-v8"
_SITUATION_QUERY_EXPANSIONS = {
    "fear_of_failure": "action courage success failure steadiness",
    "outcome_anxiety": "work action fruit result success failure equanimity",
    "comparison": "contentment envy own duty equality",
    "anger": (
        "anger self-control restraint calm conduct speech non-injury gentleness "
        "patience beneficial"
    ),
    "grief": "grief death impermanent self body",
    "confusion": "duty action discernment right conduct",
    "lack_of_motivation": "action inaction duty effort",
    "purpose": "own duty nature service action",
    "discipline": "mind practice detachment senses self-control",
    "relationship_conflict": (
        "compassion kindness friendship non-hatred patience forgiveness "
        "equanimity truthful beneficial speech avoid offending false ego"
    ),
}

# Short, general questions often contain too little personal context for the
# classifier alone to produce a useful search query. These narrow lexical
# intents add Gita vocabulary without replacing the model's typed decision.
_MESSAGE_INTENT_EXPANSIONS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "perfection_of_person",
        re.compile(
            r"\b(?:perfect\s+person|person\s+(?:to\s+be\s+)?called\s+(?:as\s+)?perfect|"
            r"what\s+makes\s+(?:a\s+)?person\s+perfect|how\s+to\s+(?:be|become)\s+perfect|"
            r"how\s+to\s+be\s+called\s+(?:as\s+)?perfect)\b",
            re.IGNORECASE,
        ),
        "perfect person spiritual perfection qualities character humility equanimity "
        "compassion self-control devotion steady wisdom",
    ),
    (
        "skillful_action",
        re.compile(
            r"\b(?:improv(?:e|ing)\s+(?:my\s+)?skills?|become\s+more\s+skilled|"
            r"skill\s+in\s+action|excellence\s+in\s+(?:work|action))\b",
            re.IGNORECASE,
        ),
        "skill in action excellence work practice discipline duty effort yoga",
    ),
    (
        "relationship_loss",
        re.compile(
            r"\b(?:relationship\s+(?:(?:has\s+)?gone\s+bad|ended|failed)|"
            r"break[ -]?up|heartbreak|separation|partner\s+(?:left|leaving))\b",
            re.IGNORECASE,
        ),
        "relationship loss grief heartbreak distress compassion steadiness support recovery",
    ),
)

_VERSE_REFERENCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:bhagavad\s+gita|gita|bg)\b[^\d\n]{0,40}"
        r"(?P<chapter>\d{1,2})\s*[.:]\s*(?P<verse>\d{1,3})\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:chapter|ch\.?)\s*(?P<chapter>\d{1,2})\s*[,;:]?\s*"
        r"(?:verse|v\.?)\s*(?P<verse>\d{1,3})\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?P<chapter>\d{1,2})\s*[.:]\s*(?P<verse>\d{1,3})\s*"
        r"(?:passage|verse|sloka|shloka)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^\s*(?P<chapter>\d{1,2})\s*[.:]\s*(?P<verse>\d{1,3})\s*$",
        re.IGNORECASE,
    ),
)
_AMBIGUOUS_VERSE_REFERENCE_PATTERN = re.compile(
    r"\b(?:what\s+is\s+|show\s+me\s+|explain\s+)?(?:the\s+)?"
    r"\d{1,3}(?:st|nd|rd|th)?\s+verse\b[^\n]{0,40}\b(?:gita|bhagavad)\b|"
    r"\b(?:gita|bhagavad)\b[^\n]{0,40}\b(?:the\s+)?"
    r"\d{1,3}(?:st|nd|rd|th)?\s+verse\b|"
    r"\b(?:what\s+(?:is|was)\s+(?:said|written)\s+in|give\s+me|show\s+me|"
    r"explain)\s+(?:the\s+)?\d{1,3}(?:st|nd|rd|th)?\s+verse\b",
    re.IGNORECASE,
)


def extract_verse_references(message: str) -> tuple[str, ...]:
    """Extract explicit chapter.verse references without interpreting bare numbers."""
    references: list[str] = []
    for pattern in _VERSE_REFERENCE_PATTERNS:
        for match in pattern.finditer(message):
            chapter = int(match.group("chapter"))
            verse = int(match.group("verse"))
            label = f"{chapter}.{verse}"
            if label not in references:
                references.append(label)
    return tuple(references)


def has_ambiguous_verse_reference(message: str) -> bool:
    """Identify verse-number requests that omit the chapter."""
    return not extract_verse_references(message) and bool(
        _AMBIGUOUS_VERSE_REFERENCE_PATTERN.search(message)
    )


def matched_message_intents(message: str) -> tuple[str, ...]:
    """Return stable semantic intents detected directly from the user's words."""
    intents = tuple(
        name
        for name, pattern, _ in _MESSAGE_INTENT_EXPANSIONS
        if pattern.search(message)
    )
    if extract_verse_references(message):
        return (*intents, "verse_reference")
    return intents


class RetrievalCorpusError(RuntimeError):
    """Raised when retrieval artifacts fail their provenance contract."""


class QueryEmbeddings(Protocol):
    def embed_query(self, text: str) -> list[float]: ...


class GitaRetriever(Protocol):
    def retrieve(
        self,
        query: str,
        *,
        top_k: int = 5,
        minimum_score: float = -1.0,
        source_ids: frozenset[str] | None = None,
        speakers: frozenset[str] | None = None,
        sections: frozenset[str] | None = None,
        required_chunk_ids: frozenset[str] | None = None,
    ) -> list[Document]: ...


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def build_classification_query(
    message: str,
    classification: ClassificationResult,
    *,
    direct_verse_references: tuple[str, ...] | None = None,
) -> str:
    """Create an auditable query from the message and Phase 1 decision."""
    low_confidence = set(classification.low_confidence_fields)
    lines = [f"User situation: {message.strip()}"]
    verse_references = (
        extract_verse_references(message)
        if direct_verse_references is None
        else direct_verse_references
    )
    if verse_references:
        lines.append(
            "Direct verse lookup: "
            + ", ".join(f"Bhagavad Gita {reference}" for reference in verse_references)
        )
    if "primary_situation" not in low_confidence:
        lines.append(
            f"Primary situation: {classification.primary_situation.replace('_', ' ')}"
        )
        expansion = _SITUATION_QUERY_EXPANSIONS.get(classification.primary_situation)
        if expansion:
            lines.append(
                f"Bhagavad Gita concept expansion ({RETRIEVAL_QUERY_EXPANSION_VERSION}): "
                f"{expansion}"
            )
    if "primary_emotion" not in low_confidence:
        lines.append(
            f"Primary emotion: {classification.primary_emotion.replace('_', ' ')}"
        )
    if "root_conflict" not in low_confidence:
        lines.append(f"Root conflict: {classification.root_conflict.replace('_', ' ')}")
    if (
        classification.primary_trait is not None
        and "primary_trait" not in low_confidence
    ):
        lines.append(
            f"Primary Gita trait: {classification.primary_trait.replace('_', ' ')}"
        )
    for name, pattern, expansion in _MESSAGE_INTENT_EXPANSIONS:
        if pattern.search(message):
            lines.append(
                f"Message intent expansion ({name}; {RETRIEVAL_QUERY_EXPANSION_VERSION}): "
                f"{expansion}"
            )
    return "\n".join(lines)


class GitaVectorRetriever:
    """In-process cosine retriever over the provenance-checked Gita artifacts."""

    def __init__(
        self,
        *,
        chunks: list[dict[str, Any]],
        vectors: np.ndarray,
        embeddings: QueryEmbeddings,
        model_name: str,
        corpus_sha256: str,
        query_prefix: str = "query: ",
    ) -> None:
        if not chunks:
            raise RetrievalCorpusError("Gita chunk corpus is empty")
        if vectors.ndim != 2 or vectors.shape[0] != len(chunks):
            raise RetrievalCorpusError("Embedding rows do not match Gita chunks")
        self._chunks = chunks
        self._vectors = vectors.astype(np.float32, copy=False)
        self._embeddings = embeddings
        self._chunk_index = {
            str(chunk["chunk_id"]): index for index, chunk in enumerate(chunks)
        }
        self._translation_verse_index: dict[tuple[int, int], str] = {}
        for chunk in chunks:
            if str(chunk.get("section", "translation")) != "translation":
                continue
            for verse in range(int(chunk["verse_start"]), int(chunk["verse_end"]) + 1):
                self._translation_verse_index[(int(chunk["chapter"]), verse)] = str(
                    chunk["chunk_id"]
                )
        if len(self._chunk_index) != len(chunks):
            raise RetrievalCorpusError("Gita chunk IDs must be unique")
        self.model_name = model_name
        self.corpus_sha256 = corpus_sha256
        self.query_prefix = query_prefix

    @property
    def chunk_count(self) -> int:
        return len(self._chunks)

    def has_chunk_id(self, chunk_id: str) -> bool:
        return chunk_id in self._chunk_index

    def chunk_id_for_verse_label(self, verse_label: str) -> str | None:
        try:
            chapter_text, verse_text = verse_label.split(".", maxsplit=1)
            verse_start = verse_text.split("-", maxsplit=1)[0]
            return self._translation_verse_index[(int(chapter_text), int(verse_start))]
        except (KeyError, ValueError):
            return None

    @classmethod
    def from_files(
        cls,
        *,
        chunks_path: Path,
        embeddings_path: Path,
        metadata_path: Path,
        embeddings: QueryEmbeddings,
    ) -> GitaVectorRetriever:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        query_model = getattr(embeddings, "model", None)
        if isinstance(query_model, str) and query_model != metadata.get("model"):
            raise RetrievalCorpusError(
                "Query embedding model does not match the corpus; rebuild corpus embeddings"
            )
        chunks = [
            json.loads(line)
            for line in chunks_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        vectors = np.load(embeddings_path, allow_pickle=False, mmap_mode="r")

        if metadata.get("chunks_sha256") != _sha256(chunks_path):
            raise RetrievalCorpusError(
                "Chunk checksum does not match embedding metadata"
            )
        if metadata.get("rows") != len(chunks):
            raise RetrievalCorpusError("Chunk count does not match embedding metadata")
        if metadata.get("dimensions") != vectors.shape[1]:
            raise RetrievalCorpusError("Embedding dimensions do not match metadata")
        if metadata.get("embeddings_sha256") != _sha256(embeddings_path):
            raise RetrievalCorpusError("Embedding checksum does not match metadata")
        if metadata.get("normalized") is not True:
            raise RetrievalCorpusError("Stored embeddings must be normalized")

        return cls(
            chunks=chunks,
            vectors=vectors,
            embeddings=embeddings,
            model_name=str(metadata["model"]),
            corpus_sha256=str(metadata["chunks_sha256"]),
            query_prefix=str(metadata.get("query_prefix", "query: ")),
        )

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = 5,
        minimum_score: float = -1.0,
        source_ids: frozenset[str] | None = None,
        speakers: frozenset[str] | None = None,
        sections: frozenset[str] | None = None,
        required_chunk_ids: frozenset[str] | None = None,
    ) -> list[Document]:
        if top_k < 1:
            raise ValueError("top_k must be at least 1")
        query_vector = np.asarray(
            self._embeddings.embed_query(f"{self.query_prefix}{query.strip()}"),
            dtype=np.float32,
        )
        if query_vector.ndim != 1 or query_vector.shape[0] != self._vectors.shape[1]:
            raise RetrievalCorpusError("Query embedding dimensions do not match corpus")
        norm = float(np.linalg.norm(query_vector))
        if norm == 0:
            raise RetrievalCorpusError("Query embedding cannot be a zero vector")
        query_vector /= norm
        scores = self._vectors @ query_vector
        eligible_indices = np.asarray(
            [
                index
                for index, chunk in enumerate(self._chunks)
                if (source_ids is None or str(chunk.get("source_id")) in source_ids)
                and (speakers is None or str(chunk.get("speaker")) in speakers)
                and (
                    sections is None
                    or str(chunk.get("section", "translation")) in sections
                )
            ],
            dtype=np.int64,
        )
        if eligible_indices.size == 0:
            return []
        eligible_scores = scores[eligible_indices]
        ranked_positions = np.argsort(-eligible_scores, kind="stable")[:top_k]
        ranked_indices = list(eligible_indices[ranked_positions])
        ranked_index_set = {int(index) for index in ranked_indices}
        eligible_index_set = {int(index) for index in eligible_indices}
        for chunk_id in required_chunk_ids or ():
            index = self._chunk_index.get(chunk_id)
            if (
                index is not None
                and index in eligible_index_set
                and index not in ranked_index_set
            ):
                ranked_indices.append(np.int64(index))
                ranked_index_set.add(index)

        documents: list[Document] = []
        for dense_rank, index in enumerate(ranked_indices, start=1):
            score = float(scores[index])
            if score < minimum_score:
                continue
            chunk = self._chunks[int(index)]
            metadata = {
                key: chunk[key]
                for key in (
                    "chunk_id",
                    "source_id",
                    "chapter",
                    "chapter_title",
                    "verse_start",
                    "verse_end",
                    "verse_label",
                    "speaker",
                    "section",
                    "content_author",
                    "sloka",
                    "chunk_index",
                    "chunk_count",
                    "source_pdf_page",
                )
                if key in chunk
            }
            metadata.update(
                {
                    "similarity_score": score,
                    "embedding_model": self.model_name,
                    "dense_rank": dense_rank,
                }
            )
            documents.append(
                Document(
                    page_content=str(chunk["translation"]),
                    metadata=metadata,
                )
            )
        return documents

    def pairwise_similarity(self, first_chunk_id: str, second_chunk_id: str) -> float:
        """Return corpus-vector similarity for deterministic MMR reranking."""
        try:
            first = self._chunk_index[first_chunk_id]
            second = self._chunk_index[second_chunk_id]
        except KeyError as exc:
            raise RetrievalCorpusError(f"Unknown chunk ID: {exc.args[0]}") from exc
        return float(self._vectors[first] @ self._vectors[second])

    def hydrate(
        self,
        ranked_items: Iterable[dict[str, int | float | str]],
    ) -> list[Document]:
        """Hydrate cached ranked references from the verified local corpus."""
        documents: list[Document] = []
        for item in ranked_items:
            chunk_id = str(item["chunk_id"])
            try:
                chunk = self._chunks[self._chunk_index[chunk_id]]
            except KeyError as exc:
                raise RetrievalCorpusError(
                    f"Unknown cached chunk ID: {chunk_id}"
                ) from exc
            metadata = {
                key: chunk[key]
                for key in (
                    "chunk_id",
                    "source_id",
                    "chapter",
                    "chapter_title",
                    "verse_start",
                    "verse_end",
                    "verse_label",
                    "speaker",
                    "section",
                    "content_author",
                    "sloka",
                    "chunk_index",
                    "chunk_count",
                    "source_pdf_page",
                )
                if key in chunk
            }
            metadata.update(
                {
                    "embedding_model": self.model_name,
                    "similarity_score": float(item["similarity_score"]),
                    "rerank_score": float(item["rerank_score"]),
                    "dense_rank": int(item["dense_rank"]),
                    "final_rank": int(item["final_rank"]),
                    "validation_probability": float(item["validation_probability"]),
                }
            )
            documents.append(
                Document(page_content=str(chunk["translation"]), metadata=metadata)
            )
        return documents

    def rerank_mmr(
        self,
        candidates: Sequence[Document],
        *,
        top_k: int,
        mmr_lambda: float,
        max_per_chapter: int,
        required_chunk_ids: frozenset[str] | None = None,
    ) -> list[Document]:
        """Rerank dense candidates for relevance plus chapter-level diversity."""
        if not 0 <= mmr_lambda <= 1:
            raise ValueError("mmr_lambda must be between 0 and 1")
        if top_k < 1 or max_per_chapter < 1:
            raise ValueError("top_k and max_per_chapter must be positive")

        required = required_chunk_ids or frozenset()
        anchored = [
            document
            for document in candidates
            if str(document.metadata["chunk_id"]) in required
        ][:top_k]
        remaining = [document for document in candidates if document not in anchored]
        selected: list[Document] = []
        chapter_counts: dict[int, int] = {}
        for document in anchored:
            document.metadata["rerank_score"] = float(
                document.metadata["similarity_score"]
            )
            document.metadata["final_rank"] = len(selected) + 1
            selected.append(document)
            chapter = int(document.metadata["chapter"])
            chapter_counts[chapter] = chapter_counts.get(chapter, 0) + 1
        while remaining and len(selected) < top_k:
            eligible = [
                document
                for document in remaining
                if chapter_counts.get(int(document.metadata["chapter"]), 0)
                < max_per_chapter
            ]
            if not eligible:
                break

            def score(document: Document) -> tuple[float, float, int]:
                relevance = float(document.metadata["similarity_score"])
                redundancy = max(
                    (
                        self.pairwise_similarity(
                            str(document.metadata["chunk_id"]),
                            str(chosen.metadata["chunk_id"]),
                        )
                        for chosen in selected
                    ),
                    default=0.0,
                )
                mmr_score = mmr_lambda * relevance - (1 - mmr_lambda) * redundancy
                return (
                    mmr_score,
                    relevance,
                    -int(document.metadata["dense_rank"]),
                )

            winner = max(eligible, key=score)
            rerank_score = score(winner)[0]
            final_rank = len(selected) + 1
            winner.metadata["rerank_score"] = rerank_score
            winner.metadata["final_rank"] = final_rank
            selected.append(winner)
            chapter = int(winner.metadata["chapter"])
            chapter_counts[chapter] = chapter_counts.get(chapter, 0) + 1
            remaining.remove(winner)
        return selected


def build_retrieval_chain(
    retriever: GitaRetriever,
    *,
    top_k: int = 5,
    minimum_score: float = -1.0,
) -> Runnable[dict[str, Any], dict[str, Any]]:
    """Create the independently traceable LangChain retrieval stage."""

    def retrieve_chunks(state: dict[str, Any]) -> dict[str, Any]:
        classification = ClassificationResult.model_validate(state["classification"])
        query = build_classification_query(state["message"], classification)
        documents = retriever.retrieve(
            query,
            top_k=top_k,
            minimum_score=minimum_score,
        )
        return {**state, "retrieval_query": query, "documents": documents}

    return cast(
        Runnable[dict[str, Any], dict[str, Any]],
        RunnableLambda(retrieve_chunks).with_config(
            run_name="retrieve_gita_chunks",
            tags=["phase-2", "retrieval"],
        ),
    )
