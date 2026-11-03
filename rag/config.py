"""Central configuration for the RAG pipeline, loaded from environment variables.

Keeping this in one module means ingest.py and retrieve.py (and later, MCP tools) always
agree on the embedding model, chunk sizes, and storage locations. All values can be
overridden via .env (see .env.example) without touching code.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# --- Paths -------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CORPUS_DIR = Path(os.getenv("CORPUS_DIR", PROJECT_ROOT / "corpus"))
CHROMA_DIR = Path(os.getenv("CHROMA_DIR", PROJECT_ROOT / ".chroma"))
COLLECTION_NAME = os.getenv("CHROMA_COLLECTION", "northwind_policies")

# --- Embedding model ----------------------------------------------------------
# Free, small, CPU-friendly, per CLAUDE.md stack decision.
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2")

# --- Chunking ------------------------------------------------------------------
# Token counts use the embedding model's own tokenizer so the cap is meaningful (not a word
# or character approximation). all-MiniLM-L6-v2 truncates input at 256 tokens; a 180-token
# cap leaves comfortable headroom (plus special tokens) so no chunk is ever silently
# truncated at embedding time. See rag/chunking.py for the heading-aware, sentence-boundary
# packing algorithm this cap feeds into.
CHUNK_MAX_TOKENS = int(os.getenv("CHUNK_MAX_TOKENS", 180))
CHUNK_OVERLAP_TOKENS = int(os.getenv("CHUNK_OVERLAP_TOKENS", 40))

# --- Retrieval -------------------------------------------------------------------
RETRIEVAL_K = int(os.getenv("RETRIEVAL_K", 5))
SNIPPET_MAX_CHARS = int(os.getenv("SNIPPET_MAX_CHARS", 280))

# --- Determinism ---------------------------------------------------------------
SEED = int(os.getenv("SEED", 42))
