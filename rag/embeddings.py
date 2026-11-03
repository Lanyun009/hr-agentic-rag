"""Shared embedding model + tokenizer access.

Both ingest-time chunking (token counting) and embedding, and query-time embedding, go
through this module so there is exactly one place that knows which model is in use. Using
the embedding model's *own* tokenizer for the chunking token cap (rag/chunking.py) is what
makes "token cap" a real constraint rather than a word-count guess.
"""
from __future__ import annotations

from functools import lru_cache

from . import config


@lru_cache(maxsize=1)
def get_tokenizer():
    from transformers import AutoTokenizer

    return AutoTokenizer.from_pretrained(config.EMBEDDING_MODEL)


def count_tokens(text: str) -> int:
    if not text:
        return 0
    return len(get_tokenizer().encode(text, add_special_tokens=False))


def truncate_to_tokens(text: str, max_tokens: int) -> str:
    """Hard-cut fallback for the rare segment that is still too long after sentence
    splitting (e.g. one run-on sentence). Not the normal path — see chunking.py.
    """
    tokenizer = get_tokenizer()
    ids = tokenizer.encode(text, add_special_tokens=False)[:max_tokens]
    return tokenizer.decode(ids)


class Embedder:
    """Lazy-loading wrapper around the sentence-transformers model.

    Loading the model is the expensive step (downloads + loads weights), so we defer it
    until the first call to `.embed()` rather than at import time — this keeps things like
    chunking unit tests fast, since they only need `count_tokens`, not the full model.
    """

    def __init__(self, model_name: str | None = None):
        self.model_name = model_name or config.EMBEDDING_MODEL
        self._model = None

    def _load(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self.model_name)
        return self._model

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._load()
        # normalize_embeddings=True so cosine similarity reduces to a dot product, matching
        # the "cosine" space the Chroma collection is created with in rag/ingest.py.
        vectors = model.encode(
            texts,
            normalize_embeddings=True,
            show_progress_bar=False,
            convert_to_numpy=True,
        )
        return vectors.tolist()

    def embed_one(self, text: str) -> list[float]:
        return self.embed([text])[0]
