"""Test doubles for the agent layer.

- `ScriptedLLM`  — stands in for agent.llm.GroqLLM. It returns a fixed sequence of
                   `LLMResponse`s and records every call (messages + tools offered), so a test
                   can script "the model tries to do X" and assert what the orchestrator
                   actually let through to MCP.
- `InProcessMCP` — stands in for agent.mcp_client.MCPClient without a subprocess. Tool
                   schemas come from the real `MCPServer.list_tools()` and every call runs the
                   real function in mcp_server/tools.py, except `search_policy_documents`,
                   which is served from a canned result list (with a configurable score) so
                   unit tests don't need the embedding model or the Chroma index.

Neither double needs a network connection or an API key.
"""
from __future__ import annotations

import inspect
import json
from typing import Any, Callable

from agent.llm import LLMResponse, LLMToolCall
from mcp_server import tools as real_tools
from mcp_server.server import server as mcp_server_instance

# --- scripted LLM --------------------------------------------------------------------------


def intent_json(
    intent: str = "policy_question",
    needs_employee_data: bool = False,
    clarification_needed: bool = False,
    clarification_question: str | None = None,
    search_query: str | None = "remote work eligibility criteria",
    reason: str = "scripted",
) -> LLMResponse:
    return LLMResponse(
        content=json.dumps(
            {
                "intent": intent,
                "needs_employee_data": needs_employee_data,
                "clarification_needed": clarification_needed,
                "clarification_question": clarification_question,
                "search_query": search_query,
                "reason": reason,
            }
        ),
        finish_reason="stop",
    )


def tool_calls_response(*calls: tuple[str, dict[str, Any]]) -> LLMResponse:
    parsed = []
    raw = []
    for i, (name, args) in enumerate(calls, start=1):
        call_id = f"call_{i}"
        arguments = json.dumps(args)
        parsed.append(LLMToolCall(id=call_id, name=name, arguments=dict(args), raw_arguments=arguments))
        raw.append({"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}})
    return LLMResponse(
        content="",
        tool_calls=parsed,
        finish_reason="tool_calls",
        assistant_message={"role": "assistant", "content": None, "tool_calls": raw},
    )


def text_response(text: str, finish_reason: str = "stop") -> LLMResponse:
    return LLMResponse(content=text, finish_reason=finish_reason, assistant_message={"role": "assistant", "content": text})


class ScriptedLLM:
    model = "scripted-test-llm"

    def __init__(self, responses: list[LLMResponse] | None = None) -> None:
        self.responses = list(responses or [])
        self.calls: list[dict[str, Any]] = []

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        json_mode: bool = False,
        tool_choice: str | None = None,
    ) -> LLMResponse:
        self.calls.append({"messages": list(messages), "tools": tools, "json_mode": json_mode, "tool_choice": tool_choice})
        if not self.responses:
            return LLMResponse(error="scripted_llm_exhausted: the test did not script this LLM call")
        return self.responses.pop(0)

    def offered_tool_names(self, call_index: int) -> set[str]:
        tools = self.calls[call_index]["tools"] or []
        return {t["function"]["name"] for t in tools}


# --- in-process MCP stand-in ------------------------------------------------------------------

REMOTE_WORK_PASSAGES: list[dict[str, Any]] = [
    {
        "doc_id": "remote-work-policy",
        "title": "Remote & Hybrid Work Policy",
        "section": "Remote & Hybrid Work Policy > 2. Eligibility for Fully Remote Status",
        "text": (
            "An employee may apply for Fully Remote status if all of the following are true: "
            "1. They have completed at least 90 days of continuous employment at Northwind Labs "
            "(new hires default to Hybrid or Office-Based for their first 90 days). 2. Their most "
            "recent performance review rating is \"Meets Expectations\" or higher; employees on a "
            "PIP are not eligible for new Fully Remote approval. 3. Their role is tagged "
            "\"remote-eligible\". 4. They will work from the US, Canada, or the UK. 5. Their manager "
            "and department VP sign off in the Remote Work Request workflow."
        ),
        "source_path": "remote-work-policy.md",
        "format": "markdown",
        "chunk_index": 3,
    },
    {
        "doc_id": "remote-work-policy",
        "title": "Remote & Hybrid Work Policy",
        "section": "Remote & Hybrid Work Policy > 9. Worked Examples",
        "text": (
            "Example A — New hire requesting remote status early. Alex is hired as a Hybrid Software "
            "Engineer and, two weeks in, asks to go Fully Remote. Under Section 2(1), Alex has not "
            "yet completed 90 days, so the request cannot be approved yet regardless of performance; "
            "Alex should reapply after day 90, or discuss an unpaid personal leave or other interim "
            "arrangement with People Operations if the move is time-sensitive."
        ),
        "source_path": "remote-work-policy.md",
        "format": "markdown",
        "chunk_index": 12,
    },
    {
        "doc_id": "onboarding-guide",
        "title": "New Hire Onboarding Guide",
        "section": "New Hire Onboarding Guide > 9. Frequently Asked Questions",
        "text": (
            "Q: Can I work remotely during my first 90 days? A: New hires default to Hybrid or "
            "Office-Based status for their first 90 days unless the offer letter states "
            "\"Remote from Day 1\"; see the Remote & Hybrid Work Policy, Section 2."
        ),
        "source_path": "onboarding-guide.md",
        "format": "markdown",
        "chunk_index": 20,
    },
]


PTO_PASSAGES: list[dict[str, Any]] = [
    {
        "doc_id": "pto-policy",
        "title": "Paid Time Off (PTO) Policy",
        "section": "Paid Time Off (PTO) Policy > 4. Requesting PTO",
        "text": (
            "1. Submit a PTO request through the HR system at least 5 business days in advance for "
            "requests of 3 days or fewer, and 14 business days in advance for requests of 4 or more "
            "consecutive days. 2. Your manager reviews the request based on team coverage and approves "
            "or denies it within 3 business days. Requests are not guaranteed until approved. 3. Blackout "
            "periods may be declared by department heads; PTO requests during blackout periods require "
            "VP-level approval."
        ),
        "source_path": "pto-policy.md",
        "format": "markdown",
        "chunk_index": 6,
    },
    {
        "doc_id": "pto-policy",
        "title": "Paid Time Off (PTO) Policy",
        "section": "Paid Time Off (PTO) Policy > 11. Procedures > 11.1 Requesting a Negative-Balance Exception",
        "text": (
            "Submit the PTO request in the HR system as normal; the system flags it as exceeding your "
            "available balance and routes it to your manager as a negative balance exception. Your manager "
            "forwards it to People Operations with a brief written justification. People Operations "
            "approves or denies within 3 business days. An employee may not carry a negative balance larger "
            "than 5 days (40 hours) at any time."
        ),
        "source_path": "pto-policy.md",
        "format": "markdown",
        "chunk_index": 21,
    },
    {
        "doc_id": "pto-policy",
        "title": "Paid Time Off (PTO) Policy",
        "section": "Paid Time Off (PTO) Policy > 3. Accrual Cap and Carryover",
        "text": (
            "PTO balances are capped at 1.5x the employee's annual accrual. Up to 5 days (40 hours) may be "
            "carried into the following year; any balance above both the carryover limit and the accrual "
            "cap is forfeited on December 31."
        ),
        "source_path": "pto-policy.md",
        "format": "markdown",
        "chunk_index": 5,
    },
]


EXTRA_SECTIONS: list[dict[str, Any]] = [
    {
        "doc_id": "pto-policy",
        "title": "Paid Time Off (PTO) Policy",
        "section": "Paid Time Off (PTO) Policy > 2. Accrual Rates",
        "text": (
            "PTO accrues per pay period (semi-monthly, 24 pay periods/year). Employees with less than "
            "2 years of tenure accrue 5 hours per pay period (15 days/year); 2-5 years accrue 6.67 hours "
            "(20 days/year); 5+ years accrue 8.33 hours (25 days/year)."
        ),
        "source_path": "pto-policy.md",
        "format": "markdown",
        "chunk_index": 3,
    },
    {
        "doc_id": "pto-policy",
        "title": "Paid Time Off (PTO) Policy",
        "section": "Paid Time Off (PTO) Policy > 1. Who Is Eligible",
        "text": "All regular full-time and part-time employees accrue PTO from their first day. Contractors do not accrue PTO.",
        "source_path": "pto-policy.md",
        "format": "markdown",
        "chunk_index": 1,
    },
]


def canned_policy_section(doc_id: str, section: str | None) -> dict[str, Any]:
    """Hermetic stand-in for the real get_policy_section tool (no Chroma index needed)."""
    pool = REMOTE_WORK_PASSAGES + PTO_PASSAGES + EXTRA_SECTIONS
    chunks = [dict(p, snippet=p["text"][:200]) for p in pool if p["doc_id"] == doc_id]
    if section and section.strip():
        chunks = [c for c in chunks if section.lower() in c["section"].lower()]
    if not chunks:
        return {"error": "section_not_found", "hint": f"No chunks found for doc_id={doc_id!r} with section containing {section!r}."}
    return {"doc_id": doc_id, "section_filter": section, "count": len(chunks), "chunks": chunks}


def canned_search_results(top_score: float, passages: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    out = []
    for i, p in enumerate(passages or REMOTE_WORK_PASSAGES):
        item = dict(p)
        item["snippet"] = item["text"][:200]
        item["score"] = round(max(top_score - 0.05 * i, 0.0), 4)
        out.append(item)
    return out


class InProcessMCP:
    def __init__(
        self,
        search_score: float = 0.65,
        search_passages: list[dict[str, Any]] | None = None,
        unavailable: bool = False,
        overrides: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] | None = None,
    ) -> None:
        self.search_score = search_score
        self.search_passages = search_passages
        self.unavailable = unavailable
        self.overrides = overrides or {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.list_tools_calls = 0

    async def list_tools(self) -> list[dict[str, Any]] | dict[str, Any]:
        self.list_tools_calls += 1
        if self.unavailable:
            return {"error": "mcp_server_unavailable", "hint": "simulated: MCP server is down"}
        result = mcp_server_instance.list_tools()
        tools = await result if inspect.isawaitable(result) else result
        return [{"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in tools]

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = dict(arguments or {})
        self.calls.append((name, dict(args)))
        if self.unavailable:
            return {"error": "mcp_server_unavailable", "hint": "simulated: MCP server is down"}
        if name in self.overrides:
            return self.overrides[name](args)
        if name == "search_policy_documents":
            results = canned_search_results(self.search_score, self.search_passages)[: int(args.get("k", 5))]
            return {"query": args.get("query"), "k": args.get("k", 5), "doc_id_filter": None, "count": len(results), "results": results}
        if name == "get_policy_section":
            return canned_policy_section(str(args.get("doc_id", "")), args.get("section"))
        fn = getattr(real_tools, name, None)
        if fn is None:
            return {"error": "mcp_call_failed", "hint": f"Unknown tool {name!r}"}
        try:
            return fn(**args)
        except TypeError as exc:
            return {"error": "invalid_arguments", "hint": str(exc)}

    def calls_to(self, name: str) -> list[dict[str, Any]]:
        return [a for n, a in self.calls if n == name]
