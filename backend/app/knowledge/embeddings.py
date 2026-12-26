"""A real, deterministic local embedding.

This is a hashing term-frequency vector, not a neural sentence embedding, and it is named that
way everywhere it is used. It runs with no model download, no API key and no GPU, it is
reproducible across processes, and it is good enough to rank passages that share vocabulary with
a question. Claiming semantics it does not have would make every downstream citation unreliable.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass

TOKEN = re.compile(r"[a-z0-9]+")
STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "by",
        "for",
        "from",
        "has",
        "have",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "then",
        "there",
        "these",
        "they",
        "this",
        "to",
        "was",
        "were",
        "will",
        "with",
        "without",
    ]
)


class EmbeddingError(ValueError):
    """The text or the dimension is not usable."""


def tokenize(text: str) -> list[str]:
    lowered = text.lower()
    words = [word for word in TOKEN.findall(lowered) if word not in STOPWORDS]
    bigrams = [f"{first}_{second}" for first, second in zip(words, words[1:], strict=False)]
    return words + bigrams


@dataclass(frozen=True)
class Vector:
    values: tuple[float, ...]
    dimensions: int

    def __post_init__(self) -> None:
        if self.dimensions <= 0:
            raise EmbeddingError("dimensions must be positive")
        if len(self.values) != self.dimensions:
            raise EmbeddingError("length does not match dimensions")

    def norm(self) -> float:
        return math.sqrt(sum(value * value for value in self.values))


def cosine(left: Vector, right: Vector) -> float:
    if left.dimensions != right.dimensions:
        raise EmbeddingError("vectors must share dimensions")
    denominator = left.norm() * right.norm()
    if denominator == 0:
        return 0.0
    return sum(a * b for a, b in zip(left.values, right.values, strict=True)) / denominator


class HashingEmbedder:
    """Stable hash bucket per token, sublinear term frequency, L2 normalised."""

    name = "hashing-tf-256"

    def __init__(self, dimensions: int = 256) -> None:
        if dimensions < 16:
            raise EmbeddingError("use at least 16 dimensions")
        self.dimensions = dimensions

    def embed(self, text: str) -> Vector:
        tokens = tokenize(text)
        if not tokens:
            return Vector((0.0,) * self.dimensions, self.dimensions)
        counts: dict[int, float] = {}
        for token in tokens:
            digest = hashlib.blake2b(token.encode(), digest_size=8).digest()
            bucket = int.from_bytes(digest, "big") % self.dimensions
            counts[bucket] = counts.get(bucket, 0.0) + 1.0
        weighted = {bucket: 1.0 + math.log(count) for bucket, count in counts.items()}
        norm = math.sqrt(sum(value * value for value in weighted.values())) or 1.0
        values = [0.0] * self.dimensions
        for bucket, value in weighted.items():
            values[bucket] = value / norm
        return Vector(tuple(values), self.dimensions)


def keyword_overlap(query: str, text: str) -> float:
    """Share of query tokens present in the text. Complements the vector score."""
    query_tokens = set(tokenize(query))
    if not query_tokens:
        return 0.0
    return len(query_tokens & set(tokenize(text))) / len(query_tokens)
