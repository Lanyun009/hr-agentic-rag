"""Operational trace model: what the agent *did*, not what it *thought*.

Per CLAUDE.md the trace must show tools called, their arguments, a summary of each output,
the sources behind the answer, the answer basis, and the escalation decision — and must NOT
contain chain-of-thought. So every field here is either an observable event (a tool call and
its result), a deterministic decision made by the orchestrator (mode, escalation), or a
one-line operational reason for that decision (e.g. "no employee ID in request"), never the
model's free-form reasoning.

Everything is a plain dataclass with `to_dict()` so /chat can return it as JSON and the CLI
can pretty-print it.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Mode = Literal["rag_only", "tools", "clarify", "refuse", "confirm_action", "chitchat"]
EscalationDecision = Literal[
    "none",
    "clarify",                   # agent asked the user a question instead of answering
    "refuse_out_of_scope",       # retrieval score below threshold -> not an HR policy question we cover
    "confirmation_required",     # a mock action was proposed; waiting for explicit user confirmation
    "weak_evidence",             # answered, but best retrieval score was in the weak band
    "human_review_recommended",  # answered, but a tool failed / data missing / model flagged a human step
]


@dataclass
class Source:
    """One cited passage: the metadata the citation format requires (doc id, title, section,
    snippet) plus the retrieval score and which tool produced it."""

    doc_id: str
    title: str
    section: str
    snippet: str
    score: float | None = None
    tool: str = "search_policy_documents"
    cited_in_answer: bool = False

    @property
    def key(self) -> tuple[str, str]:
        return (self.doc_id, self.section)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ToolCallRecord:
    step: int
    tool: str
    args: dict[str, Any]
    output_summary: str            # one line, human-readable, no raw JSON dumps
    ok: bool                       # False when the tool returned {"error", "hint"}
    error: str | None = None
    duration_ms: int = 0
    sources: list[Source] = field(default_factory=list)   # for RAG tools: what came back
    guardrail_note: str | None = None  # e.g. "confirmed forced to false: no user confirmation"
    raw_output: dict[str, Any] | None = None  # full structured result (kept for /chat debug + eval)

    def to_dict(self, include_raw: bool = False) -> dict[str, Any]:
        d = {
            "step": self.step,
            "tool": self.tool,
            "args": self.args,
            "ok": self.ok,
            "error": self.error,
            "output_summary": self.output_summary,
            "duration_ms": self.duration_ms,
            "sources": [s.to_dict() for s in self.sources],
            "guardrail_note": self.guardrail_note,
        }
        if include_raw:
            d["raw_output"] = self.raw_output
        return d


@dataclass
class Trace:
    user_message: str
    intent: str = "unknown"
    intent_reason: str = ""            # one operational line, e.g. "employee-specific eligibility question"
    mode: Mode = "rag_only"
    employee_id: str | None = None
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    retrieval_max_score: float | None = None
    answer_basis: str = "none"         # "policy_corpus" | "policy_corpus+employee_data" | "employee_data" | "none"
    guardrails_triggered: list[str] = field(default_factory=list)
    escalation: EscalationDecision = "none"
    escalation_reason: str = ""
    llm_calls: int = 0
    llm_model: str = ""
    # One entry per LLM call: purpose, tokens, latency, finish reason, provider rate-limit headers.
    llm_usage: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    started_at: float = field(default_factory=time.time)
    duration_ms: int = 0

    # --- builders -------------------------------------------------------------------------
    def add_tool_call(self, record: ToolCallRecord) -> None:
        self.tool_calls.append(record)
        for src in record.sources:
            self._add_source(src)

    def _add_source(self, src: Source) -> None:
        for existing in self.sources:
            if existing.key == src.key:
                if (src.score or 0) > (existing.score or 0):
                    existing.score = src.score
                return
        self.sources.append(src)

    def guardrail(self, name: str) -> None:
        if name not in self.guardrails_triggered:
            self.guardrails_triggered.append(name)

    def finish(self) -> None:
        self.duration_ms = int((time.time() - self.started_at) * 1000)

    # --- output ----------------------------------------------------------------------------
    def to_dict(self, include_raw: bool = False) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "intent_reason": self.intent_reason,
            "mode": self.mode,
            "employee_id": self.employee_id,
            "tool_calls": [t.to_dict(include_raw=include_raw) for t in self.tool_calls],
            "sources": [s.to_dict() for s in self.sources],
            "retrieval_max_score": self.retrieval_max_score,
            "answer_basis": self.answer_basis,
            "guardrails_triggered": list(self.guardrails_triggered),
            "escalation": {"decision": self.escalation, "reason": self.escalation_reason},
            "llm_calls": self.llm_calls,
            "llm_model": self.llm_model,
            "llm_usage": [dict(u) for u in self.llm_usage],
            "errors": list(self.errors),
            "duration_ms": self.duration_ms,
        }

    def to_text(self) -> str:
        """Compact, human-readable rendering for the CLI and demo video."""
        lines = [
            f"intent: {self.intent}  ({self.intent_reason})" if self.intent_reason else f"intent: {self.intent}",
            f"mode: {self.mode}   employee_id: {self.employee_id or '-'}   llm_calls: {self.llm_calls}   {self.duration_ms} ms",
        ]
        if self.tool_calls:
            lines.append("tool calls:")
            for t in self.tool_calls:
                status = "ok" if t.ok else f"ERROR {t.error}"
                lines.append(f"  {t.step}. {t.tool}({_fmt_args(t.args)}) -> {status} [{t.duration_ms} ms]")
                lines.append(f"       {t.output_summary}")
                if t.guardrail_note:
                    lines.append(f"       guardrail: {t.guardrail_note}")
        else:
            lines.append("tool calls: none")
        if self.sources:
            lines.append("sources:")
            for s in self.sources:
                mark = "*" if s.cited_in_answer else " "
                score = f" score={s.score:.3f}" if s.score is not None else ""
                lines.append(f"  {mark} [{s.doc_id} § {s.section}]{score}")
        else:
            lines.append("sources: none")
        if self.retrieval_max_score is not None:
            lines.append(f"retrieval_max_score: {self.retrieval_max_score:.3f}")
        lines.append(f"answer_basis: {self.answer_basis}")
        lines.append(
            "guardrails_triggered: " + (", ".join(self.guardrails_triggered) if self.guardrails_triggered else "none")
        )
        esc = self.escalation if not self.escalation_reason else f"{self.escalation} — {self.escalation_reason}"
        lines.append(f"escalation: {esc}")
        if self.llm_usage:
            lines.append("llm calls: " + " · ".join(_fmt_usage(u) for u in self.llm_usage))
        if self.errors:
            lines.append("errors: " + "; ".join(self.errors))
        return "\n".join(lines)


def _fmt_usage(u: dict[str, Any]) -> str:
    secs = (u.get("latency_ms") or 0) / 1000
    tokens = u.get("total_tokens")
    tok = f" {tokens / 1000:.1f}k tok" if isinstance(tokens, int) and tokens >= 1000 else (f" {tokens} tok" if tokens else "")
    rl = u.get("rate_limit") or {}
    remaining = f" (tpm left {rl['remaining_tokens']})" if rl.get("remaining_tokens") else ""
    err = " ERROR" if u.get("error") else ""
    return f"{u.get('purpose')} {secs:.1f}s{tok}{remaining}{err}"


def _fmt_args(args: dict[str, Any]) -> str:
    parts = []
    for k, v in args.items():
        s = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else repr(v)
        if len(s) > 60:
            s = s[:57] + "..."
        parts.append(f"{k}={s}")
    return ", ".join(parts)
