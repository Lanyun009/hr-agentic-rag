"""Heading-aware, token-capped chunking with overlap.

Why this approach (documented here so it's justified, not just implemented):

1. **Heading-aware**: a chunk never spans two different sections. Policy documents are
   organized so that a heading's scope is exactly the normative text under it (e.g. "Section
   3. Accrual Cap and Carryover"); mixing text from two sections into one chunk would make
   the `section` citation metadata misleading and would dilute the embedding with two
   unrelated topics. Chunking operates on the Sections produced by rag/parsers.py, one
   section at a time.

2. **Paragraph/block segments, not raw characters**: within a section, text is first split
   on blank lines into paragraph-like segments (a paragraph, a bullet list, or a table stays
   intact as one segment — see parsers.py). This avoids ever cutting a sentence or a table
   row in half.

3. **Token cap via the real embedding tokenizer** (rag/embeddings.py): segments are packed
   greedily into a chunk until adding the next segment would exceed CHUNK_MAX_TOKENS. This
   keeps every chunk well under the embedding model's 256-token limit (see config.py), so no
   chunk is ever silently truncated at embed time.

4. **Overlap**: when a section is long enough to need more than one chunk, the tail of one
   chunk (up to CHUNK_OVERLAP_TOKENS worth of trailing segments) is repeated at the start of
   the next chunk. This preserves local context across the cut point (e.g. a sentence that
   explains a table immediately above it) so retrieval doesn't lose the connective tissue
   between adjacent chunks.

5. **Sentence-level fallback**: if a single segment is itself larger than CHUNK_MAX_TOKENS
   (an unusually long paragraph), it is split into sentences and those are packed the same
   way; if even a single sentence exceeds the cap, it is hard-truncated as a last resort.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import config
from .embeddings import count_tokens, truncate_to_tokens
from .parsers import ParsedDocument, Section

_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'])")


@dataclass
class Chunk:
    doc_id: str
    title: str
    section: str  # heading path joined with " > "
    heading_path: tuple[str, ...]
    chunk_index: int
    text: str
    token_count: int
    source_path: str
    format: str
    version: str | None
    effective_date: str | None
    owner: str | None


def _split_into_segments(text: str) -> list[str]:
    return [p.strip() for p in text.split("\n\n") if p.strip()]


def _split_into_sentences(segment: str) -> list[str]:
    parts = [s.strip() for s in _SENTENCE_RE.split(segment) if s.strip()]
    return parts or [segment]


def _normalize_oversized_segment(segment: str, max_tokens: int) -> list[str]:
    """Break a too-long segment into sub-segments, each within max_tokens.

    Tried in order, falling through only as needed:
    1. Split on newlines first — a multi-line block (a bullet list or table rows that were
       kept together as one segment because there was no blank line between them) should
       break at its natural line boundaries, not mid-sentence or via a hard token cut.
    2. Sentence-split a still-oversized line/paragraph.
    3. Hard-truncate (via the tokenizer) a single run-on sentence as the last resort —
       this is the only path that can alter the text's casing/punctuation, so it should
       essentially never fire on well-formed policy prose.
    """
    if count_tokens(segment) <= max_tokens:
        return [segment]

    lines = [ln.strip() for ln in segment.split("\n") if ln.strip()]
    units = lines if len(lines) > 1 else _split_into_sentences(segment)

    pieces: list[str] = []
    for unit in units:
        if count_tokens(unit) <= max_tokens:
            pieces.append(unit)
        elif len(lines) > 1:
            # A single oversized line: fall back to sentence-splitting just that line.
            pieces.extend(_normalize_oversized_segment(unit, max_tokens))
        else:
            pieces.append(truncate_to_tokens(unit, max_tokens))
    return pieces


def _pack_segments(
    segments: list[str], max_tokens: int, overlap_tokens: int
) -> list[tuple[list[str], int]]:
    """Greedily pack segments into chunks of at most max_tokens, carrying trailing segments
    forward as overlap. Returns a list of (segment_list, token_count) per chunk.
    """
    chunks: list[tuple[list[str], int]] = []
    current: list[str] = []
    current_tokens = 0

    def start_new_chunk_with_overlap(next_seg_tokens: int) -> None:
        """Seed the new chunk with trailing segments from the previous chunk, but only up
        to however much room is left after reserving space for the segment that's about to
        be added — this is what guarantees overlap + next segment never exceeds max_tokens
        (the original bug: an oversized trailing segment, e.g. a whole table kept as one
        piece, could be pulled in as "overlap" and then the next segment appended on top
        with no cap check, pushing the chunk over the limit).
        """
        nonlocal current, current_tokens
        if not chunks:
            current, current_tokens = [], 0
            return
        prev_segments, _ = chunks[-1]
        budget = max(0, min(overlap_tokens, max_tokens - next_seg_tokens))
        overlap: list[str] = []
        overlap_count = 0
        for seg in reversed(prev_segments):
            seg_tokens = count_tokens(seg)
            if overlap_count + seg_tokens > budget:
                break
            overlap.insert(0, seg)
            overlap_count += seg_tokens
        current = overlap
        current_tokens = overlap_count

    for raw_segment in segments:
        for segment in _normalize_oversized_segment(raw_segment, max_tokens):
            seg_tokens = count_tokens(segment)
            if current and current_tokens + seg_tokens > max_tokens:
                chunks.append((current, current_tokens))
                start_new_chunk_with_overlap(seg_tokens)
            current.append(segment)
            current_tokens += seg_tokens

    if current:
        chunks.append((current, current_tokens))

    return chunks


def chunk_section(
    section: Section,
    max_tokens: int = config.CHUNK_MAX_TOKENS,
    overlap_tokens: int = config.CHUNK_OVERLAP_TOKENS,
) -> list[tuple[str, int]]:
    """Chunk a single Section's text. Returns (chunk_text, token_count) pairs, in order."""
    segments = _split_into_segments(section.text)
    if not segments:
        return []
    packed = _pack_segments(segments, max_tokens, overlap_tokens)
    return [("\n\n".join(segs), tok) for segs, tok in packed]


def chunk_document(
    doc: ParsedDocument,
    max_tokens: int = config.CHUNK_MAX_TOKENS,
    overlap_tokens: int = config.CHUNK_OVERLAP_TOKENS,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    idx = 0
    for section in doc.sections:
        for text, tok in chunk_section(section, max_tokens, overlap_tokens):
            chunks.append(
                Chunk(
                    doc_id=doc.doc_id,
                    title=doc.title,
                    section=" > ".join(section.heading_path) if section.heading_path else doc.title,
                    heading_path=section.heading_path,
                    chunk_index=idx,
                    text=text,
                    token_count=tok,
                    source_path=doc.source_path,
                    format=doc.format,
                    version=doc.version,
                    effective_date=doc.effective_date,
                    owner=doc.owner,
                )
            )
            idx += 1
    return chunks
