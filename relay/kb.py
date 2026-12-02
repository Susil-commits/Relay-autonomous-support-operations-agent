"""Local Chroma knowledge base builder and semantic retriever."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import chromadb
from chromadb.config import Settings
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

from relay.config import ROOT_DIR

COLLECTION_NAME = "relay_kb"

_ID_RE = re.compile(r"\*\*Article ID:\*\*\s*(.+)")
_CATEGORY_RE = re.compile(r"\*\*Category:\*\*\s*(.+)")
_TITLE_RE = re.compile(r"^#\s+(.+)$", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class KBArticle:
    """Structured representation of a markdown knowledge-base article."""

    article_id: str
    title: str
    category: str
    filename: str
    content: str


def parse_kb_article(path: Path) -> KBArticle:
    """Parse metadata and body text from a markdown help article."""
    raw = path.read_text(encoding="utf-8").strip()
    title_match = _TITLE_RE.search(raw)
    id_match = _ID_RE.search(raw)
    cat_match = _CATEGORY_RE.search(raw)

    title = title_match.group(1).strip() if title_match else path.stem
    article_id = id_match.group(1).strip() if id_match else path.stem
    category = cat_match.group(1).strip() if cat_match else "General"

    return KBArticle(
        article_id=article_id,
        title=title,
        category=category,
        filename=path.name,
        content=raw,
    )


def load_kb_articles(kb_dir: Path | None = None) -> list[KBArticle]:
    """Load and parse all markdown articles from the KB directory."""
    directory = kb_dir or (ROOT_DIR / "data" / "kb")
    if not directory.exists():
        raise FileNotFoundError(f"KB directory not found: {directory}")

    articles = [parse_kb_article(p) for p in sorted(directory.glob("*.md"))]
    if not articles:
        raise ValueError(f"No markdown articles found in KB directory: {directory}")
    return articles


def _compute_corpus_hash(articles: list[KBArticle]) -> str:
    hasher = hashlib.sha256()
    for art in articles:
        hasher.update(art.article_id.encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(art.content.encode("utf-8"))
        hasher.update(b"\0")
    return hasher.hexdigest()[:16]


class KnowledgeBase:
    """Persistent local Chroma index over the Relay markdown help articles."""

    def __init__(
        self,
        kb_dir: Path | None = None,
        persist_dir: Path | None = None,
        embedding_function: Any | None = None,
    ) -> None:
        self.kb_dir = kb_dir or (ROOT_DIR / "data" / "kb")
        self.persist_dir = persist_dir
        self._articles = load_kb_articles(self.kb_dir)
        self._embedding_fn = embedding_function or DefaultEmbeddingFunction()

        settings = Settings(anonymized_telemetry=False, allow_reset=True)
        if self.persist_dir is not None:
            self.persist_dir.mkdir(parents=True, exist_ok=True)
            self._client = chromadb.PersistentClient(
                path=str(self.persist_dir),
                settings=settings,
            )
        else:
            self._client = chromadb.EphemeralClient(settings=settings)

        self._collection = self._client.get_or_create_collection(
            name=COLLECTION_NAME,
            embedding_function=self._embedding_fn,
            metadata={"corpus_hash": ""},
        )

    @property
    def articles(self) -> list[KBArticle]:
        """Return all parsed KB articles."""
        return list(self._articles)

    def ensure_indexed(self, force_rebuild: bool = False) -> int:
        """Index KB articles if the collection is empty or stale."""
        target_hash = _compute_corpus_hash(self._articles)
        current_meta = self._collection.metadata or {}
        existing_count = self._collection.count()

        if (
            not force_rebuild
            and existing_count == len(self._articles)
            and current_meta.get("corpus_hash") == target_hash
        ):
            return existing_count

        if force_rebuild or existing_count > 0:
            self._client.delete_collection(COLLECTION_NAME)
            self._collection = self._client.get_or_create_collection(
                name=COLLECTION_NAME,
                embedding_function=self._embedding_fn,
                metadata={"corpus_hash": target_hash},
            )
        else:
            self._collection.modify(metadata={"corpus_hash": target_hash})

        self._collection.upsert(
            ids=[art.article_id for art in self._articles],
            documents=[art.content for art in self._articles],
            metadatas=[
                {
                    "article_id": art.article_id,
                    "title": art.title,
                    "category": art.category,
                    "filename": art.filename,
                }
                for art in self._articles
            ],
        )
        return len(self._articles)

    def search(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        """Return top-k semantic matches with article IDs and compact snippets."""
        clean_query = query.strip()
        if not clean_query:
            return []

        self.ensure_indexed()
        n_results = max(1, min(top_k, len(self._articles)))
        raw = self._collection.query(
            query_texts=[clean_query],
            n_results=n_results,
            include=["documents", "metadatas", "distances"],
        )

        ids = (raw.get("ids") or [[]])[0]
        docs = (raw.get("documents") or [[]])[0]
        metas = (raw.get("metadatas") or [[]])[0]
        distances = (raw.get("distances") or [[]])[0]

        hits: list[dict[str, Any]] = []
        for idx, doc_id in enumerate(ids):
            meta = metas[idx] if idx < len(metas) and metas[idx] else {}
            doc_text = docs[idx] if idx < len(docs) and docs[idx] else ""
            distance = float(distances[idx]) if idx < len(distances) else 0.0
            hits.append(
                {
                    "id": doc_id,
                    "title": meta.get("title", doc_id),
                    "category": meta.get("category", "General"),
                    "snippet": _condense_snippet(doc_text, max_chars=520),
                    "distance": round(distance, 4),
                }
            )
        return hits


def _condense_snippet(text: str, max_chars: int = 520) -> str:
    collapsed = re.sub(r"\n{3,}", "\n\n", text.strip())
    if len(collapsed) <= max_chars:
        return collapsed
    return collapsed[: max_chars - 3].rstrip() + "..."
