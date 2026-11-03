"""Build the Chroma index from corpus/.

Usage:
    python -m rag.ingest              # rebuild the index from CORPUS_DIR into CHROMA_DIR
    python -m rag.ingest --dry-run    # parse + chunk only, print stats, write no index

Deterministic by construction: parsing and chunking have no randomness, and the embedding
model's forward pass is deterministic given fixed inputs, so re-running ingest against an
unchanged corpus/ produces the same chunks and the same vectors every time (the SEED env var
exists for other stochastic steps in this project, e.g. eval sampling, but chunking itself
needs no seed).
"""
from __future__ import annotations

import argparse
import re
import shutil
import time
from pathlib import Path

from . import config
from .chunking import Chunk, chunk_document
from .embeddings import Embedder
from .parsers import parse_document

SUPPORTED_SUFFIXES = (".md", ".html", ".htm")


def _snippet(text: str, max_chars: int = config.SNIPPET_MAX_CHARS) -> str:
    collapsed = re.sub(r"\s+", " ", text).strip()
    if len(collapsed) <= max_chars:
        return collapsed
    return collapsed[: max_chars - 1].rsplit(" ", 1)[0] + "…"


def discover_corpus_files(corpus_dir: Path) -> list[Path]:
    return sorted(
        p for p in corpus_dir.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_SUFFIXES
    )


def build_all_chunks(corpus_dir: Path) -> list[Chunk]:
    all_chunks: list[Chunk] = []
    for path in discover_corpus_files(corpus_dir):
        doc = parse_document(path)
        chunks = chunk_document(doc)
        if not chunks:
            print(f"  WARNING: {path.name} produced zero chunks (empty document?)")
        all_chunks.extend(chunks)
    return all_chunks


def chunk_to_record(chunk: Chunk) -> tuple[str, str, dict]:
    chunk_id = f"{chunk.doc_id}::{chunk.chunk_index:04d}"
    metadata = {
        "doc_id": chunk.doc_id,
        "title": chunk.title,
        "section": chunk.section,
        "chunk_index": chunk.chunk_index,
        "source_path": Path(chunk.source_path).name,
        "format": chunk.format,
        "token_count": chunk.token_count,
        "snippet": _snippet(chunk.text),
        "version": chunk.version or "",
        "effective_date": chunk.effective_date or "",
        "owner": chunk.owner or "",
    }
    return chunk_id, chunk.text, metadata


def rebuild_index(corpus_dir: Path = config.CORPUS_DIR, chroma_dir: Path = config.CHROMA_DIR) -> dict:
    import chromadb

    t0 = time.time()
    files = discover_corpus_files(corpus_dir)
    print(f"Found {len(files)} corpus files in {corpus_dir}")

    chunks = build_all_chunks(corpus_dir)
    print(f"Produced {len(chunks)} chunks across {len(files)} documents")

    ids, texts, metadatas = [], [], []
    for chunk in chunks:
        chunk_id, text, metadata = chunk_to_record(chunk)
        ids.append(chunk_id)
        texts.append(text)
        metadatas.append(metadata)

    t_parse = time.time()
    print(f"Parsed + chunked in {t_parse - t0:.2f}s. Embedding {len(texts)} chunks...")

    embedder = Embedder()
    vectors = embedder.embed(texts)

    t_embed = time.time()
    print(f"Embedded in {t_embed - t_parse:.2f}s. Writing to Chroma at {chroma_dir}...")

    chroma_dir.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(chroma_dir))

    try:
        client.delete_collection(config.COLLECTION_NAME)
    except Exception:
        pass  # collection didn't exist yet — fine for a fresh index

    collection = client.create_collection(
        name=config.COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )

    batch_size = 100
    for start in range(0, len(ids), batch_size):
        end = start + batch_size
        collection.add(
            ids=ids[start:end],
            embeddings=vectors[start:end],
            documents=texts[start:end],
            metadatas=metadatas[start:end],
        )

    t_write = time.time()
    doc_ids = sorted({c.doc_id for c in chunks})
    stats = {
        "files": len(files),
        "documents": len(doc_ids),
        "chunks": len(chunks),
        "avg_tokens_per_chunk": round(sum(c.token_count for c in chunks) / len(chunks), 1)
        if chunks
        else 0,
        "parse_chunk_seconds": round(t_parse - t0, 2),
        "embed_seconds": round(t_embed - t_parse, 2),
        "write_seconds": round(t_write - t_embed, 2),
        "total_seconds": round(t_write - t0, 2),
        "doc_ids": doc_ids,
    }
    print(f"Done. {stats}")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus-dir", type=Path, default=config.CORPUS_DIR)
    parser.add_argument("--chroma-dir", type=Path, default=config.CHROMA_DIR)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse and chunk only; print stats without embedding or writing an index.",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Delete the existing Chroma directory before rebuilding.",
    )
    args = parser.parse_args()

    if args.dry_run:
        chunks = build_all_chunks(args.corpus_dir)
        doc_ids = sorted({c.doc_id for c in chunks})
        print(f"[dry-run] {len(doc_ids)} documents -> {len(chunks)} chunks")
        for doc_id in doc_ids:
            doc_chunks = [c for c in chunks if c.doc_id == doc_id]
            print(f"  {doc_id}: {len(doc_chunks)} chunks")
        return

    if args.clean and args.chroma_dir.exists():
        shutil.rmtree(args.chroma_dir)

    rebuild_index(args.corpus_dir, args.chroma_dir)


if __name__ == "__main__":
    main()
