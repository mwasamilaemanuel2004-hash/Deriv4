"""Extractive retrieval with citations, freshness and an explicit "not enough evidence" answer.

No generation happens here. The answer is a ranked set of passages from documents that were
ingested, each carrying its source, version and age. If nothing scores above the threshold the
result is ``insufficient_evidence`` rather than a plausible-sounding paragraph.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.knowledge.embeddings import HashingEmbedder, cosine, keyword_overlap

DEFAULT_MAX_CHARS = 600
DEFAULT_OVERLAP = 80


class RagError(ValueError):
    """The document or query is not usable."""


@dataclass(frozen=True)
class Document:
    doc_id: str
    title: str
    text: str
    source: str
    version: str = "1"
    updated_at: datetime | None = None
    tags: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.doc_id.strip():
            raise RagError("a document needs an id")
        if not self.text.strip():
            raise RagError(f"{self.doc_id}: a document needs text")
        if self.updated_at is not None and self.updated_at.tzinfo is None:
            raise RagError(f"{self.doc_id}: updated_at must be timezone-aware")


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    ordinal: int
    text: str
    vector: tuple[float, ...]


@dataclass(frozen=True)
class Hit:
    doc_id: str
    title: str
    source: str
    version: str
    ordinal: int
    text: str
    score: float
    vector_score: float
    keyword_score: float
    age_days: float | None

    def citation(self) -> dict[str, object]:
        return {
            "doc_id": self.doc_id,
            "title": self.title,
            "source": self.source,
            "version": self.version,
            "chunk": self.ordinal,
            "age_days": None if self.age_days is None else round(self.age_days, 2),
        }


def chunk_text(text: str, *, max_chars: int = DEFAULT_MAX_CHARS, overlap: int = DEFAULT_OVERLAP) -> list[str]:
    if max_chars <= 0:
        raise RagError("max_chars must be positive")
    if not 0 <= overlap < max_chars:
        raise RagError("overlap must be smaller than max_chars")
    paragraphs = [block.strip() for block in text.replace("\r\n", "\n").split("\n\n") if block.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs or [text.strip()]:
        if len(paragraph) > max_chars:
            for start in range(0, len(paragraph), max_chars - overlap):
                piece = paragraph[start : start + max_chars].strip()
                if piece:
                    chunks.append(piece)
            current = ""
            continue
        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = paragraph
    if current:
        chunks.append(current)
    return chunks


@dataclass
class Index:
    embedder: HashingEmbedder = field(default_factory=HashingEmbedder)
    documents: dict[str, Document] = field(default_factory=dict)
    chunks: list[Chunk] = field(default_factory=list)

    def add(self, document: Document, *, max_chars: int = DEFAULT_MAX_CHARS) -> int:
        self.documents[document.doc_id] = document
        self.chunks = [chunk for chunk in self.chunks if chunk.doc_id != document.doc_id]
        pieces = chunk_text(document.text, max_chars=max_chars)
        for ordinal, piece in enumerate(pieces):
            vector = self.embedder.embed(piece)
            self.chunks.append(
                Chunk(f"{document.doc_id}#{ordinal}", document.doc_id, ordinal, piece, vector.values)
            )
        return len(pieces)

    def search(
        self, query: str, *, k: int = 5, now: datetime | None = None, hybrid: bool = True
    ) -> list[Hit]:
        if not query.strip():
            raise RagError("a query cannot be empty")
        moment = now or datetime.now(UTC)
        query_vector = self.embedder.embed(query)
        hits: list[Hit] = []
        for chunk in self.chunks:
            document = self.documents[chunk.doc_id]
            vector_score = cosine(query_vector, _as_vector(chunk, self.embedder.dimensions))
            keyword_score = keyword_overlap(query, chunk.text)
            score = (0.6 * vector_score + 0.4 * keyword_score) if hybrid else vector_score
            if score <= 0:
                continue
            age = (
                None
                if document.updated_at is None
                else (moment - document.updated_at).total_seconds() / 86400
            )
            hits.append(
                Hit(
                    document.doc_id,
                    document.title,
                    document.source,
                    document.version,
                    chunk.ordinal,
                    chunk.text,
                    score,
                    vector_score,
                    keyword_score,
                    age,
                )
            )
        hits.sort(key=lambda hit: hit.score, reverse=True)
        return hits[:k]

    def answer(
        self,
        query: str,
        *,
        k: int = 3,
        now: datetime | None = None,
        min_score: float = 0.15,
        max_age_days: float = 365,
    ) -> dict[str, object]:
        moment = now or datetime.now(UTC)
        hits = self.search(query, k=k, now=moment)
        usable = [hit for hit in hits if hit.score >= min_score]
        if not usable:
            return {
                "status": "insufficient_evidence",
                "query": query,
                "passages": [],
                "threshold": min_score,
                "note": "no chunk scored above the threshold; nothing is guessed",
            }
        stale = [hit.citation() for hit in usable if hit.age_days is not None and hit.age_days > max_age_days]
        return {
            "status": "answered",
            "query": query,
            "passages": [
                {"text": hit.text, "score": round(hit.score, 4), "citation": hit.citation()} for hit in usable
            ],
            "citations": [hit.citation() for hit in usable],
            "confidence": round(usable[0].score, 4),
            "stale_citations": stale,
            "method": "extractive (hashing-tf-256 + keyword); no generated text",
        }

    def stats(self, *, now: datetime | None = None) -> dict[str, object]:
        moment = now or datetime.now(UTC)
        ages = [
            (moment - document.updated_at).days
            for document in self.documents.values()
            if document.updated_at is not None
        ]
        return {
            "documents": len(self.documents),
            "chunks": len(self.chunks),
            "embedder": self.embedder.name,
            "oldest_days": max(ages) if ages else None,
            "undated": sum(1 for d in self.documents.values() if d.updated_at is None),
        }


def _as_vector(chunk: Chunk, dimensions: int):
    from app.knowledge.embeddings import Vector

    return Vector(chunk.vector, dimensions)


def evaluate(
    index: Index, cases: list[dict[str, object]], *, now: datetime | None = None
) -> dict[str, object]:
    """Retrieval quality on a labelled set: hit@k and mean reciprocal rank."""
    if not cases:
        raise RagError("evaluation needs at least one case")
    hits = 0
    reciprocal = 0.0
    failures: list[str] = []
    for case in cases:
        query = str(case["query"])
        expected = str(case["expect_doc"])
        top_k = case.get("k", 3)
        found = index.search(query, k=int(top_k) if isinstance(top_k, int) else 3, now=now)
        rank = next((position for position, hit in enumerate(found, start=1) if hit.doc_id == expected), None)
        if rank is not None:
            hits += 1
            reciprocal += 1 / rank
        else:
            failures.append(query)
    return {
        "cases": len(cases),
        "hits": hits,
        "hit_rate": round(hits / len(cases), 4),
        "mrr": round(reciprocal / len(cases), 4),
        "missed": failures,
    }
