"""Shared embedding model + tokenizer access.

Model: **all-MiniLM-L6-v2**, run with ONNX Runtime through the export that Chroma bundles
(`chromadb.utils.embedding_functions.ONNXMiniLM_L6_V2`) instead of sentence-transformers on
torch. Same weights, same mean-pooled, L2-normalized 384-d vectors — a side-by-side check on
2026-11-05 gave identical cosine scores to three decimals (e.g. 0.666 / -0.110 for an in-scope
and an off-topic query against the same chunk) — at ~250 MB resident memory instead of ~900 MB
and without the multi-GB torch install. That is what makes the single Render free-tier
(512 MB) deployment feasible: retrieval runs in the MCP server subprocess, and the web process
never loads a model at all.

Both ingest-time chunking (token counting) and embedding, and query-time embedding, go through
this module so there is exactly one place that knows which model is in use. The chunker's
token cap uses the same WordPiece `tokenizer.json` shipped in the ONNX bundle, so "180 tokens"
means the model's own tokens, not a word-count guess.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from . import config

_SUPPORTED_MODEL_SUFFIX = "all-MiniLM-L6-v2"


@lru_cache(maxsize=1)
def _onnx_embedding_function():
    if not config.EMBEDDING_MODEL.endswith(_SUPPORTED_MODEL_SUFFIX):
        raise RuntimeError(
            f"EMBEDDING_MODEL={config.EMBEDDING_MODEL!r} is not supported: this project embeds with "
            f"Chroma's bundled ONNX export of {_SUPPORTED_MODEL_SUFFIX} (see rag/embeddings.py)."
        )
    from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2

    return ONNXMiniLM_L6_V2(preferred_providers=["CPUExecutionProvider"])


def _bundle_dir() -> Path:
    ef = _onnx_embedding_function()
    return Path(str(ef.DOWNLOAD_PATH)) / str(ef.EXTRACTED_FOLDER_NAME)


@lru_cache(maxsize=1)
def get_tokenizer():
    """The model's own tokenizer, loaded from the ONNX bundle (downloaded on first use, cached
    under ~/.cache/chroma). Falls back to the Hugging Face hub copy of the same tokenizer."""
    from tokenizers import Tokenizer

    tokenizer_json = _bundle_dir() / "tokenizer.json"
    if not tokenizer_json.exists():
        _onnx_embedding_function()(["warm-up"])  # triggers the one-time bundle download
    tokenizer = Tokenizer.from_file(str(tokenizer_json)) if tokenizer_json.exists() else Tokenizer.from_pretrained(config.EMBEDDING_MODEL)
    # The shipped tokenizer.json carries padding/truncation fixed at 128, so a naive encode()
    # returns 128 ids for every input. Counting needs the real token count.
    tokenizer.no_padding()
    tokenizer.no_truncation()
    return tokenizer


def count_tokens(text: str) -> int:
    if not text:
        return 0
    return len(get_tokenizer().encode(text, add_special_tokens=False).ids)


def truncate_to_tokens(text: str, max_tokens: int) -> str:
    """Hard-cut fallback for the rare segment that is still too long after sentence
    splitting (e.g. one run-on sentence). Not the normal path — see chunking.py.
    """
    tokenizer = get_tokenizer()
    ids = tokenizer.encode(text, add_special_tokens=False).ids[:max_tokens]
    return tokenizer.decode(ids)


class Embedder:
    """Lazy-loading wrapper around the ONNX MiniLM model.

    Loading the model (and, the first time, downloading the ~80 MB bundle) is the expensive
    step, so it is deferred until the first `.embed()` call; chunking unit tests only need
    `count_tokens`.
    """

    def __init__(self, model_name: str | None = None):
        self.model_name = model_name or config.EMBEDDING_MODEL

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        import numpy as np

        vectors = np.asarray(_onnx_embedding_function()(list(texts)), dtype=np.float32)
        # The bundled function already L2-normalizes; renormalize defensively so cosine
        # similarity stays a plain dot product in the "cosine" Chroma collection (rag/ingest.py).
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return (vectors / norms).tolist()

    def embed_one(self, text: str) -> list[float]:
        return self.embed([text])[0]
