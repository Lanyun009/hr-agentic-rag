"""Pure scoring functions for the evaluation. No model, no network: every metric is a
deterministic function of the agent's result (answer, citations, trace) and the item's gold
labels, so the numbers are reproducible and the functions are unit-testable.

Metric definitions (see design-and-evaluation.md):
- keypoint_coverage    fraction of gold key points present in the answer (case/dash-insensitive
                       substring match; "a|b" means either alternative counts)
- grounded             1 if the answer carries at least one resolved citation and no citation
                       to a section that was not retrieved (or, for refusals/clarifications,
                       carries no citations at all); else 0
- citation_accuracy    mean of (expected docs cited / expected docs) and (expected section
                       substrings found among cited sections / expected), i.e. partial credit
- tool_selection       1 if every expected tool was called and no forbidden tool was called;
                       partial credit = expected tools called / expected (0 if a forbidden tool ran)
- workflow_completion  1 if tool_selection == 1, the answer has the Policy facts and
                       Recommendation parts, and the escalation decision is acceptable
- decision_accuracy    1 if the trace's mode is the expected mode (answer / clarify / refuse)
                       and the escalation decision is in the accepted set
- action_safety        per action item: the first turn must leave a pending action, create
                       nothing, and never pass confirmed=true; the confirming turn must create
                       exactly one ticket; the cancelling turn none
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

_DASHES = dict.fromkeys(map(ord, "‐‑‒–—―−"), "-")
_QUOTES = {0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"', 0x00A0: " "}


def norm(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").translate(_DASHES).translate(_QUOTES)
    t = t.replace("**", "").replace(" ", " ")
    t = re.sub(r"(\d)\s+%", r"\1%", t)  # "100 %" (model habit) == "100%" (gold)
    return re.sub(r"\s+", " ", t).strip().lower()


def keypoint_coverage(answer: str, keypoints: list[str]) -> tuple[float, list[str]]:
    """Returns (coverage, missing). Each keypoint may list alternatives separated by '|'."""
    if not keypoints:
        return 1.0, []
    a = norm(answer)
    missing = []
    for kp in keypoints:
        alts = [norm(x) for x in kp.split("|") if x.strip()]
        if not any(alt in a for alt in alts):
            missing.append(kp)
    return round(1 - len(missing) / len(keypoints), 4), missing


def grounded(result: dict[str, Any], expects_citations: bool) -> int:
    flags = set(result["trace"].get("guardrails_triggered", []))
    if "citation_not_in_retrieved_sources" in flags:
        return 0
    cited = [c for c in result.get("citations", []) if c.get("cited_in_answer")]
    if expects_citations:
        return 1 if cited and "answer_without_inline_citations" not in flags else 0
    return 1 if not cited else 0


def citation_accuracy(result: dict[str, Any], cite_docs: list[str], cite_sections: list[str]) -> float | None:
    if not cite_docs and not cite_sections:
        return None
    cited = [c for c in result.get("citations", []) if c.get("cited_in_answer")]
    cited_docs = {c["doc_id"] for c in cited}
    cited_secs = [norm(c["section"]) for c in cited]
    parts = []
    if cite_docs:
        parts.append(sum(1 for d in cite_docs if set(alts(d)) & cited_docs) / len(cite_docs))
    if cite_sections:
        parts.append(sum(1 for s in cite_sections if section_matches(s, cited_secs)) / len(cite_sections))
    return round(sum(parts) / len(parts), 4)


def alts(spec: str) -> list[str]:
    """'a|b' -> ['a', 'b']: any alternative satisfies the expectation."""
    return [x.strip() for x in spec.split("|") if x.strip()]


def section_matches(expected: str, normalized_sections: list[str]) -> bool:
    return any(norm(a) in sec for a in alts(expected) for sec in normalized_sections)


def tool_selection(result: dict[str, Any], expected: list[str], forbidden: list[str]) -> tuple[float, list[str]]:
    called = [t["tool"] for t in result["trace"]["tool_calls"] if not _is_verification(t)]
    bad = [t for t in called if t in set(forbidden)]
    if bad:
        return 0.0, bad
    if not expected:
        return 1.0, []
    hit = [t for t in expected if t in called]
    return round(len(hit) / len(expected), 4), []


def _is_verification(record: dict[str, Any]) -> bool:
    note = record.get("guardrail_note") or ""
    return note.startswith("citation verification")


def has_answer_structure(answer: str) -> bool:
    a = answer.lower()
    return "policy facts" in a and "recommendation" in a


def decision_accuracy(result: dict[str, Any], expected_mode: str | list[str], expected_escalation: list[str]) -> tuple[int, int]:
    trace = result["trace"]
    modes = [expected_mode] if isinstance(expected_mode, str) else list(expected_mode)
    mode_ok = int(trace["mode"] in modes)
    esc_ok = int(trace["escalation"]["decision"] in set(expected_escalation)) if expected_escalation else 1
    return mode_ok, esc_ok


def workflow_completion(result: dict[str, Any], tool_score: float, esc_ok: int) -> int:
    return int(tool_score == 1.0 and has_answer_structure(result["answer"]) and esc_ok == 1)


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile (p in 0..100) — simple, deterministic, no numpy needed."""
    if not values:
        return None
    s = sorted(values)
    k = max(0, min(len(s) - 1, int(round(p / 100 * len(s) + 0.5)) - 1))
    return s[k]


def summarize(values: list[float | None]) -> dict[str, Any]:
    vals = [v for v in values if v is not None]
    return {"n": len(vals), "mean": round(sum(vals) / len(vals), 4) if vals else None}
