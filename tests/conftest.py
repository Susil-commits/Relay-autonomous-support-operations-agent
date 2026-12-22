"""Offline test fixtures with a deterministic hash-based Chroma embedding function."""

from __future__ import annotations

import hashlib
import math
import re

import pytest
from chromadb.api.types import Documents, EmbeddingFunction, Embeddings

from relay.config import ROOT_DIR
from relay.kb import KnowledgeBase

_TOKEN_RE = re.compile(r"[a-z0-9]+")


class DeterministicHashEmbeddingFunction(EmbeddingFunction[Documents]):
    """Zero-network bag-of-hashes embedding function for deterministic offline tests."""

    def __init__(self, dims: int = 64) -> None:
        self.dims = dims

    @staticmethod
    def name() -> str:
        return "deterministic-hash"

    def get_config(self) -> dict[str, int]:
        return {"dims": self.dims}

    @classmethod
    def build_from_config(cls, config: dict[str, int]) -> "DeterministicHashEmbeddingFunction":
        return cls(dims=int(config.get("dims", 64)))

    def __call__(self, input: Documents) -> Embeddings:
        vectors: Embeddings = []
        for text in input:
            vec = [0.0] * self.dims
            tokens = _TOKEN_RE.findall(text.lower())
            features = tokens + [f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1)]
            for feat in features:
                digest = hashlib.sha256(feat.encode("utf-8")).digest()
                idx = int.from_bytes(digest[:4], "little") % self.dims
                sign = 1.0 if (digest[4] & 1) == 0 else -1.0
                vec[idx] += sign
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


@pytest.fixture(scope="module")
def shared_kb() -> KnowledgeBase:
    """In-memory Chroma KB backed by offline deterministic hash embeddings."""
    kb = KnowledgeBase(
        kb_dir=ROOT_DIR / "data" / "kb",
        persist_dir=None,
        embedding_function=DeterministicHashEmbeddingFunction(),
    )
    kb.ensure_indexed(force_rebuild=True)
    return kb
