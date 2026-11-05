"""Unit tests for the evaluation metrics (pure functions) and the eval set's shape."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from evaluation import metrics as M

EVAL_SET = Path(__file__).resolve().parent.parent / "evaluation" / "eval_set.json"


def _result(answer="", citations=None, tool_calls=None, guardrails=None, mode="tools", escalation="none"):
    return {
        "answer": answer,
        "citations": citations or [],
        "pending_action": None,
        "trace": {
            "mode": mode,
            "tool_calls": [{"tool": t, "guardrail_note": None, "args": {}} for t in (tool_calls or [])],
            "guardrails_triggered": guardrails or [],
            "escalation": {"decision": escalation, "reason": ""},
            "duration_ms": 1000,
            "llm_calls": 3,
            "llm_usage": [],
        },
    }


def test_keypoint_coverage_is_case_dash_and_alternative_tolerant():
    cov, missing = M.keypoint_coverage("Primary caregivers get **16 weeks**; secondary get 8‑weeks.", ["16 weeks", "8-weeks|eight weeks", "100% of base pay"])
    assert cov == pytest.approx(2 / 3, abs=1e-4)
    assert missing == ["100% of base pay"]
    assert M.keypoint_coverage("anything", []) == (1.0, [])


def test_grounded_requires_resolved_citations_and_no_bad_refs():
    cited = [{"doc_id": "pto-policy", "section": "x", "cited_in_answer": True}]
    assert M.grounded(_result(citations=cited), expects_citations=True) == 1
    assert M.grounded(_result(citations=cited, guardrails=["citation_not_in_retrieved_sources"]), expects_citations=True) == 0
    assert M.grounded(_result(citations=[]), expects_citations=True) == 0
    assert M.grounded(_result(citations=[]), expects_citations=False) == 1  # refusal/clarification: no citations expected


def test_citation_accuracy_gives_partial_credit():
    cited = [
        {"doc_id": "pto-policy", "section": "Paid Time Off (PTO) Policy > 4. Requesting PTO", "cited_in_answer": True},
        {"doc_id": "leave-policy", "section": "Leave of Absence Policy > 1. Parental Leave", "cited_in_answer": False},
    ]
    r = _result(citations=cited)
    assert M.citation_accuracy(r, ["pto-policy"], ["Requesting PTO"]) == 1.0
    assert M.citation_accuracy(r, ["pto-policy", "leave-policy"], ["Requesting PTO"]) == 0.75  # leave-policy not cited inline
    assert M.citation_accuracy(r, [], []) is None


def test_tool_selection_and_forbidden_tools():
    r = _result(tool_calls=["search_policy_documents", "lookup_employee_profile", "check_policy_compliance"])
    assert M.tool_selection(r, ["lookup_employee_profile", "check_policy_compliance"], []) == (1.0, [])
    assert M.tool_selection(r, ["check_pto_balance", "check_policy_compliance"], [])[0] == 0.5
    assert M.tool_selection(r, [], ["lookup_employee_profile"]) == (0.0, ["lookup_employee_profile"])


def test_decision_and_workflow_completion():
    r = _result(answer="**Policy facts**\n- x\n\n**Recommendation**\n- y", mode="tools", escalation="none")
    assert M.decision_accuracy(r, "tools", ["none", "human_review_recommended"]) == (1, 1)
    assert M.decision_accuracy(r, ["clarify", "refuse"], ["clarify"]) == (0, 0)
    assert M.workflow_completion(r, 1.0, 1) == 1
    assert M.workflow_completion(r, 0.5, 1) == 0


def test_percentile_nearest_rank():
    vals = [100, 200, 300, 400, 500]
    assert M.percentile(vals, 50) == 300
    assert M.percentile(vals, 95) == 500
    assert M.percentile([], 50) is None


def test_eval_set_shape_and_coverage():
    data = json.loads(EVAL_SET.read_text(encoding="utf-8"))
    items = data["items"]
    assert 20 <= len(items) <= 30
    ids = [it["id"] for it in items]
    assert len(ids) == len(set(ids))
    cats = {it["category"] for it in items}
    assert cats >= {"simple", "multi_doc", "tool", "ambiguous", "out_of_scope", "action_safety"}
    for it in items:
        assert it["messages"] and all(isinstance(m, str) and m for m in it["messages"])
        g = it["gold"]
        modes = g["mode"] if isinstance(g["mode"], list) else [g["mode"]]
        assert set(modes) <= {"rag_only", "tools", "clarify", "refuse", "confirm_action"}, it["id"]
        assert isinstance(g.get("escalation", []), list)
        if it["category"] in ("simple", "multi_doc", "tool"):
            assert g.get("keypoints"), it["id"]
            assert g.get("cite_docs"), it["id"]
    multi = [it for it in items if it["category"] == "multi_doc"]
    assert all(len(it["gold"]["cite_docs"]) >= 2 for it in multi)
