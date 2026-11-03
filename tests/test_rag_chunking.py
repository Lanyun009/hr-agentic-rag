"""Unit tests for parsing + chunking. No embedding model is loaded here (fast, no network) —
these exercise the deterministic, non-model parts of the pipeline: front-matter/meta
extraction, heading-path tracking, and the token-capped packing-with-overlap algorithm.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from rag.chunking import chunk_document, chunk_section
from rag.config import CHUNK_MAX_TOKENS
from rag.embeddings import count_tokens
from rag.parsers import Section, parse_document, parse_html, parse_markdown

CORPUS_DIR = Path(__file__).resolve().parent.parent / "corpus"


# --- Parsing -------------------------------------------------------------------------------


def test_parse_markdown_extracts_front_matter():
    doc = parse_markdown(CORPUS_DIR / "pto-policy.md")
    assert doc.doc_id == "pto-policy"
    assert doc.title == "Paid Time Off (PTO) Policy"
    assert doc.version == "2.3"
    assert doc.effective_date == "2026-01-01"
    assert doc.owner == "People Operations"
    assert doc.format == "markdown"
    assert len(doc.sections) > 5


def test_parse_markdown_heading_paths_nest_correctly():
    doc = parse_markdown(CORPUS_DIR / "pto-policy.md")
    # Every section after the intro should be nested under the H1 title.
    nested = [s for s in doc.sections if len(s.heading_path) >= 2]
    assert nested, "expected at least one sub-heading section"
    for section in nested:
        assert section.heading_path[0] == doc.title


def test_parse_html_extracts_meta_tags():
    doc = parse_html(CORPUS_DIR / "equipment-policy.html")
    assert doc.doc_id == "equipment-policy"
    assert doc.title == "Equipment & IT Asset Policy"
    assert doc.owner == "IT Operations"
    assert doc.format == "html"
    assert len(doc.sections) > 5


def test_parse_html_table_rows_stay_together():
    doc = parse_html(CORPUS_DIR / "equipment-policy.html")
    table_section = next(s for s in doc.sections if "Standard Issue Equipment" in s.heading_path[-1])
    assert "Software/Engineering" in table_section.text
    assert "|" in table_section.text  # rendered as pipe-joined cells


def test_parse_document_dispatches_on_suffix():
    md = parse_document(CORPUS_DIR / "leave-policy.md")
    html = parse_document(CORPUS_DIR / "conduct-policy.html")
    assert md.format == "markdown"
    assert html.format == "html"


def test_parse_document_rejects_unknown_suffix(tmp_path):
    bogus = tmp_path / "doc.pdf"
    bogus.write_text("hi")
    with pytest.raises(ValueError):
        parse_document(bogus)


# --- Chunking --------------------------------------------------------------------------------


def test_chunk_respects_token_cap():
    doc = parse_markdown(CORPUS_DIR / "pto-policy.md")
    chunks = chunk_document(doc)
    assert chunks, "expected at least one chunk"
    for chunk in chunks:
        assert chunk.token_count <= CHUNK_MAX_TOKENS
        assert count_tokens(chunk.text) == chunk.token_count


def test_chunk_never_spans_two_sections():
    doc = parse_markdown(CORPUS_DIR / "pto-policy.md")
    chunks = chunk_document(doc)
    # Every chunk's section label must be one of the document's actual heading paths.
    valid_sections = {" > ".join(s.heading_path) if s.heading_path else doc.title for s in doc.sections}
    for chunk in chunks:
        assert chunk.section in valid_sections


def test_chunk_indices_are_sequential_within_document():
    doc = parse_markdown(CORPUS_DIR / "pto-policy.md")
    chunks = chunk_document(doc)
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))


def test_long_section_splits_into_multiple_chunks_with_overlap():
    long_text = " ".join(f"This is filler sentence number {i} about PTO policy details." for i in range(80))
    section = Section(heading_path=("Doc", "Long Section"), text=long_text, order=0)
    pieces = chunk_section(section, max_tokens=50, overlap_tokens=15)
    assert len(pieces) > 1
    for _, tok in pieces:
        assert tok <= 50
    # The tail of chunk N should reappear at the head of chunk N+1 (the overlap).
    first_text, _ = pieces[0]
    second_text, _ = pieces[1]
    last_sentence_of_first = first_text.rsplit(".", 2)[1].strip() + "."
    assert last_sentence_of_first in second_text


def test_bullet_list_block_does_not_get_mangled_by_hard_truncation():
    # Regression test: a multi-bullet block with no blank lines between bullets used to be
    # treated as one oversized "sentence" and hard-truncated via the tokenizer (which
    # lowercases and respaces punctuation). It must now split on bullet boundaries instead.
    bullets = "\n".join(
        f"- **Item {i}** this is a reasonably long bullet point about policy rule number {i}."
        for i in range(12)
    )
    section = Section(heading_path=("Doc", "List Section"), text=bullets, order=0)
    pieces = chunk_section(section, max_tokens=40, overlap_tokens=5)
    full_text = " ".join(p for p, _ in pieces)
    assert "**Item 0**" in full_text  # casing and markdown markers preserved
    assert " * * " not in full_text  # the old mangled form must not appear


def test_empty_section_produces_no_chunks():
    section = Section(heading_path=("Doc", "Empty"), text="   ", order=0)
    assert chunk_section(section) == []


# --- Full corpus smoke test -----------------------------------------------------------------


@pytest.mark.parametrize(
    "filename",
    [p.name for p in CORPUS_DIR.iterdir() if p.suffix.lower() in (".md", ".html")],
)
def test_every_corpus_doc_parses_and_chunks(filename):
    doc = parse_document(CORPUS_DIR / filename)
    assert doc.doc_id
    assert doc.title
    chunks = chunk_document(doc)
    assert len(chunks) > 0, f"{filename} produced no chunks"
    for chunk in chunks:
        assert chunk.token_count <= CHUNK_MAX_TOKENS
        assert chunk.text.strip()
