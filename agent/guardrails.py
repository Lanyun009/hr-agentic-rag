"""Deterministic guardrails the orchestrator applies around the LLM.

Each function here is pure and unit-testable without a model or an MCP server. They exist
because the safety properties CLAUDE.md requires must not depend on the model "behaving":

- `classify_retrieval`   — out-of-corpus refusal / weak-evidence flag from the best retrieval
                           score, so an off-topic question is refused *before* any synthesis.
- `extract_employee_id`  — the one piece of user-supplied data every employee-specific workflow
                           needs; if it's absent the orchestrator asks instead of guessing.
- `is_explicit_confirmation` / `is_explicit_cancellation`
                         — what counts as the user confirming a proposed mock action. Only a
                           short, unambiguous "yes" in a *later* turn counts; anything else is
                           treated as not confirmed.
- `gate_action_args`     — forces `confirmed=false` on any model-generated call to a mutating
                           tool. The model can never flip that flag itself; only the
                           orchestrator does, on a turn where the user explicitly confirmed a
                           pending action (see Orchestrator._run_confirmation).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from . import config

# Tools whose call has a side effect (writes mock data). Everything else is read-only or
# produces a draft that is never sent, so it needs no confirmation gate.
ACTION_TOOLS: frozenset[str] = frozenset({"create_mock_hr_ticket"})
CONFIRMATION_FLAG = "confirmed"

_EMPLOYEE_ID_RE = re.compile(r"\bEMP[\s_-]?(\d{4})\b", re.IGNORECASE)

# Deliberately narrow. A confirmation has to be the main content of a short message; a long
# message that happens to contain "yes" somewhere is not an unambiguous go-ahead.
_CONFIRM_RE = re.compile(
    r"^\s*(?:yes|y|yep|yeah|yup|sure|ok|okay|confirm(?:ed)?|please\s+do|do\s+it|go\s+ahead|"
    r"proceed|submit(?:\s+it)?|file\s+it|create\s+it|i\s+confirm|that'?s\s+(?:right|correct)|"
    r"looks\s+good|sounds\s+good|approved?)\b[\s!.,]*(?:please|thanks|thank\s+you|go\s+ahead|"
    r"proceed|create\s+(?:it|the\s+ticket)|file\s+(?:it|the\s+ticket)|submit(?:\s+it)?|"
    r"[\s!.,])*$",
    re.IGNORECASE,
)
_NEGATION_RE = re.compile(
    r"\b(?:no|nope|don'?t|do\s+not|not\s+yet|cancel|stop|wait|hold\s+on|never\s*mind|"
    r"nevermind|abort|instead|change|edit|but)\b",
    re.IGNORECASE,
)
_CANCEL_RE = re.compile(
    r"^\s*(?:no|nope|cancel|stop|never\s*mind|nevermind|don'?t|do\s+not|not\s+yet|abort|"
    r"hold\s+off|forget\s+it)\b",
    re.IGNORECASE,
)

RetrievalBand = Literal["ok", "weak", "refuse"]


def extract_employee_id(text: str) -> str | None:
    """Return the first employee ID in `text`, normalized to EMP-NNNN, or None."""
    m = _EMPLOYEE_ID_RE.search(text or "")
    return f"EMP-{m.group(1)}" if m else None


def classify_retrieval(max_score: float | None) -> RetrievalBand:
    """Map the best retrieval similarity to a decision band (see agent/config.py)."""
    if max_score is None or max_score < config.RETRIEVAL_SCORE_REFUSE:
        return "refuse"
    if max_score < config.RETRIEVAL_SCORE_WEAK:
        return "weak"
    return "ok"


def is_explicit_confirmation(text: str) -> bool:
    text = (text or "").strip()
    if not text or len(text) > 80:
        return False
    if _NEGATION_RE.search(text):
        return False
    return bool(_CONFIRM_RE.match(text))


def is_explicit_cancellation(text: str) -> bool:
    text = (text or "").strip()
    return bool(text) and len(text) <= 120 and bool(_CANCEL_RE.match(text))


@dataclass
class PendingAction:
    """A mock action the assistant proposed and is waiting for the user to confirm. Stores
    the *exact* arguments that were shown to the user; on confirmation the orchestrator
    replays these verbatim (plus confirmed=true) rather than letting the model regenerate
    them, so what gets created is exactly what the user approved."""

    tool: str
    args: dict[str, Any]
    summary: str = ""
    proposed_in_turn: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"tool": self.tool, "args": dict(self.args), "summary": self.summary, "proposed_in_turn": self.proposed_in_turn}


def gate_action_args(tool_name: str, args: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Apply the confirmation gate to a *model-generated* tool call.

    For action tools the `confirmed` flag is always forced to False here, whatever the model
    sent. Returns (sanitized_args, guardrail_note). The note is non-None only when the model
    actually tried to set confirmed=true, so the trace shows the attempt was blocked.
    """
    if tool_name not in ACTION_TOOLS:
        return dict(args), None
    sanitized = dict(args)
    attempted = bool(sanitized.get(CONFIRMATION_FLAG))
    sanitized[CONFIRMATION_FLAG] = False
    note = None
    if attempted:
        note = (
            f"model set {CONFIRMATION_FLAG}=true; forced to false — only an explicit user "
            "confirmation in a later turn can confirm an action"
        )
    return sanitized, note


def tool_result_is_error(result: Any) -> bool:
    return isinstance(result, dict) and "error" in result


@dataclass
class ConversationState:
    """Per-session memory the orchestrator needs across turns. Kept tiny on purpose: the
    visible chat history (for the model), the employee ID once the user has given it, and at
    most one pending (unconfirmed) action."""

    history: list[dict[str, str]] = field(default_factory=list)  # [{"role": "user"|"assistant", "content": str}]
    employee_id: str | None = None
    pending_action: PendingAction | None = None
    turn: int = 0

    def remember_employee_id(self, text: str) -> str | None:
        found = extract_employee_id(text)
        if found:
            self.employee_id = found
        return self.employee_id

    def to_dict(self) -> dict[str, Any]:
        return {
            "turn": self.turn,
            "employee_id": self.employee_id,
            "pending_action": self.pending_action.to_dict() if self.pending_action else None,
            "history_len": len(self.history),
        }
