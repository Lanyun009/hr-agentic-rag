"""Query-time retrieval against the Chroma index built by rag/ingest.py.

This is the module the RAG MCP tool (search_policy_documents) and the CLI/tests call into.
It deliberately returns plain dicts (not framework-specific objects) with everything needed
for a cited answer: doc_id, title, section, snippet, full chunk text, and a similarity
score — per CLAUDE.md's "every tool returns structured JSON" convention and the citation
format (doc id, title, section, snippet).
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from functools import lru_cache

from . import config
from .embeddings import Embedder


@dataclass
class RetrievedChunk:
    doc_id: str
    title: str
    section: str
    snippet: str
    text: str
    score: float
    source_path: str
    format: str
    chunk_index: int

    def to_dict(self) -> dict:
        return asdict(self)


@lru_cache(maxsize=1)
def _get_collection():
    import chromadb

    client = chromadb.PersistentClient(path=str(config.CHROMA_DIR))
    try:
        return client.get_collection(config.COLLECTION_NAME)
    except Exception as exc:
        raise RuntimeError(
            f"Chroma collection '{config.COLLECTION_NAME}' not found at {config.CHROMA_DIR}. "
            "Run `python -m rag.ingest` first to build the index."
        ) from exc


@lru_cache(maxsize=1)
def _get_embedder() -> Embedder:
    return Embedder()


def search(
    query: str,
    k: int = config.RETRIEVAL_K,
    doc_id: str | None = None,
) -> list[RetrievedChunk]:
    """Embed `query` and return the top-k most similar chunks.

    `doc_id` optionally restricts retrieval to a single document (e.g. for the
    get_policy_section MCP tool, which looks within one known policy rather than
    searching the whole corpus).
    """
    if not query or not query.strip():
        return []

    collection = _get_collection()
    embedder = _get_embedder()
    query_vector = embedder.embed_one(query)

    where = {"doc_id": doc_id} if doc_id else None
    results = collection.query(
        query_embeddings=[query_vector],
        n_results=k,
        where=where,
    )

    out: list[RetrievedChunk] = []
    ids = results.get("ids", [[]])[0]
    docs = results.get("documents", [[]])[0]
    metas = results.get("metadatas", [[]])[0]
    dists = results.get("distances", [[]])[0]

    for i in range(len(ids)):
        meta = metas[i] or {}
        distance = dists[i] if i < len(dists) else None
        # Collection is created with hnsw:space="cosine" and embeddings are normalized
        # (see embeddings.py), so cosine distance = 1 - cosine similarity.
        score = round(1 - distance, 4) if distance is not None else 0.0
        out.append(
            RetrievedChunk(
                doc_id=meta.get("doc_id", ""),
                title=meta.get("title", ""),
                section=meta.get("section", ""),
                snippet=meta.get("snippet", ""),
                text=docs[i] if i < len(docs) else "",
                score=score,
                source_path=meta.get("source_path", ""),
                format=meta.get("format", ""),
                chunk_index=meta.get("chunk_index", -1),
            )
        )
    return out


def search_as_dicts(query: str, k: int = config.RETRIEVAL_K, doc_id: str | None = None) -> list[dict]:
    return [c.to_dict() for c in search(query, k=k, doc_id=doc_id)]


def _cli() -> None:
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Query the Northwind Labs policy index.")
    parser.add_argument("query", type=str)
    parser.add_argument("-k", type=int, default=config.RETRIEVAL_K)
    parser.add_argument("--doc-id", type=str, default=None)
    args = parser.parse_args()

    results = search_as_dicts(args.query, k=args.k, doc_id=args.doc_id)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    _cli()
