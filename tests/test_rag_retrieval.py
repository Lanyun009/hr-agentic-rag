"""Smoke tests for the built index and query-time retrieval.

These load the real embedding model and the persisted Chroma index, so they're slower than
test_rag_chunking.py and need the index to already exist (`python -m rag.ingest`). They are
skipped automatically if the index hasn't been built yet, e.g. in an environment that hasn't
run ingestion — CI runs ingest before tests (see .github/workflows).
"""
from __future__ import annotations

import pytest

from rag import config
from rag.retrieve import search

pytestmark = pytest.mark.skipif(
    not config.CHROMA_DIR.exists(),
    reason="Chroma index not built yet; run `python -m rag.ingest` first.",
)


def test_search_returns_results_with_expected_shape():
    results = search("How many days of PTO do I accrue per year?", k=3)
    assert results
    for r in results:
        assert r.doc_id
        assert r.title
        assert r.section
        assert r.snippet
        assert 0.0 <= r.score <= 1.0


def test_search_finds_the_right_document_for_a_specific_question():
    results = search("What is the home office stipend amount for remote employees?", k=5)
    doc_ids = {r.doc_id for r in results}
    # Should surface remote-work-policy and/or expense-policy, which both discuss the stipend.
    assert doc_ids & {"remote-work-policy", "expense-policy"}


def test_search_supports_multi_document_questions():
    results = search(
        "If I am a fully remote employee traveling for business, what equipment and expense rules apply?",
        k=6,
    )
    doc_ids = {r.doc_id for r in results}
    assert len(doc_ids) >= 2, "expected chunks from more than one policy document"


def test_search_scores_out_of_scope_query_much_lower_than_in_scope():
    in_scope = search("How many weeks of paid parental leave do primary caregivers get?", k=1)[0]
    out_of_scope = search("What is the best recipe for chocolate chip cookies?", k=1)[0]
    assert in_scope.score > out_of_scope.score
    assert out_of_scope.score < 0.3


def test_search_doc_id_filter_restricts_results():
    results = search("holidays", k=5, doc_id="pto-policy")
    assert results
    assert all(r.doc_id == "pto-policy" for r in results)


def test_search_empty_query_returns_no_results():
    assert search("") == []
    assert search("   ") == []
