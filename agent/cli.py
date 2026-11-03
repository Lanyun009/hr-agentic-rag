"""Command-line front end for the agent — the quickest way to try a workflow end to end and
see the operational trace.

    python -m agent.cli                                   # interactive chat (multi-turn, keeps state)
    python -m agent.cli -q "Am I eligible to work fully remote? I'm EMP-1003"
    python -m agent.cli -q "Can I go fully remote?" --employee-id EMP-1004 --json
    python -m agent.cli --demo remote-work                # scripted workflow 1 run
    python -m agent.cli -q "..." --save-trace trace.json  # persist answer + trace for docs/eval

The CLI opens one MCP client (one mcp_server subprocess) for the whole session and one
Orchestrator, exactly as the web app will.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from . import config
from .guardrails import ConversationState
from .mcp_client import MCPClient
from .orchestrator import AgentResult, Orchestrator

DEMOS: dict[str, list[str]] = {
    # Workflow 1: remote work eligibility — a new hire inside the 90-day window.
    "remote-work": [
        "Hi, I'm EMP-1003. Can I switch to fully remote? I'd like to move closer to family.",
    ],
    # Same workflow, an employee who meets every criterion, then a follow-up policy question.
    "remote-work-eligible": [
        "I'm EMP-1005 — am I eligible to work fully remote, and what do I need to do next?",
        "What happens if I want to work from Portugal for a few months?",
    ],
    # Workflow 2: PTO request guidance — enough balance (96 h) and enough notice (30 business days).
    "pto-request": [
        "I'm EMP-1001. I'd like to take 5 days of PTO starting 2026-12-14 for a family trip. Is that allowed, and how do I request it?",
    ],
    # Workflow 2, the hard case — 20 h balance, 10 days requested, 10 business days' notice.
    "pto-request-exception": [
        "EMP-1017 here. Can I take 10 days off starting 2026-11-16? What are my options if not?",
    ],
    # Guardrail demo: out-of-corpus question, missing employee ID, and a mock-action proposal + confirmation.
    "guardrails": [
        "What's the best recipe for chocolate chip cookies?",
        "Am I eligible to work fully remote?",
        "EMP-1004",
        "Please open an HR ticket asking for a remote work exception review.",
        "yes, go ahead",
    ],
}


def print_result(result: AgentResult, as_json: bool = False, include_raw: bool = False) -> None:
    if as_json:
        print(json.dumps(result.to_dict(include_raw=include_raw), indent=2, ensure_ascii=False))
        return
    print("\n" + "=" * 78)
    print("ANSWER")
    print("-" * 78)
    print(result.answer)
    if result.citations:
        print("-" * 78)
        print("CITATIONS")
        for c in result.citations:
            score = f" (score {c['score']:.3f})" if c.get("score") is not None else ""
            print(f"  [{c['doc_id']} § {c['section']}] {c['title']}{score}")
            print(f"      \"{c['snippet'][:160]}{'…' if len(c['snippet']) > 160 else ''}\"")
    if result.pending_action:
        print("-" * 78)
        print(f"PENDING ACTION (awaiting your explicit confirmation): {result.pending_action['tool']} "
              f"— {result.pending_action['summary']}")
    print("-" * 78)
    print("TRACE")
    print(result.trace.to_text())
    print("=" * 78 + "\n")


async def run_messages(
    messages: list[str],
    employee_id: str | None,
    as_json: bool,
    include_raw: bool,
    save_trace: Path | None,
) -> list[AgentResult]:
    results: list[AgentResult] = []
    async with MCPClient() as mcp:
        if not mcp.is_connected:
            print("WARNING: MCP server failed to start; the agent will answer in degraded mode.", file=sys.stderr)
        orchestrator = Orchestrator(mcp)
        state = ConversationState(employee_id=employee_id)
        for msg in messages:
            print(f"\nYOU: {msg}")
            result = await orchestrator.run_turn(msg, state)
            print_result(result, as_json=as_json, include_raw=include_raw)
            results.append(result)
    if save_trace:
        payload: Any = [r.to_dict(include_raw=include_raw) for r in results]
        save_trace.write_text(json.dumps(payload if len(payload) > 1 else payload[0], indent=2, ensure_ascii=False))
        print(f"Saved answer + trace to {save_trace}", file=sys.stderr)
    return results


async def interactive(employee_id: str | None, as_json: bool, include_raw: bool) -> None:
    print("Northwind Labs HR assistant — type a question, 'trace' to re-print the last trace, 'quit' to exit.")
    async with MCPClient() as mcp:
        if not mcp.is_connected:
            print("WARNING: MCP server failed to start; the agent will answer in degraded mode.", file=sys.stderr)
        orchestrator = Orchestrator(mcp)
        state = ConversationState(employee_id=employee_id)
        last: AgentResult | None = None
        while True:
            try:
                msg = input("\nYOU: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not msg:
                continue
            if msg.lower() in ("quit", "exit", "q"):
                break
            if msg.lower() == "trace":
                print(last.trace.to_text() if last else "(no trace yet)")
                continue
            last = await orchestrator.run_turn(msg, state)
            print_result(last, as_json=as_json, include_raw=include_raw)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Try the Northwind Labs HR agent from the terminal.")
    parser.add_argument("-q", "--query", action="append", help="One user message (repeatable for multi-turn).")
    parser.add_argument("--demo", choices=sorted(DEMOS), help="Run a scripted multi-turn demo.")
    parser.add_argument("--employee-id", help="Pre-set the employee ID for the session (e.g. EMP-1003).")
    parser.add_argument("--json", action="store_true", help="Print the full result as JSON instead of text.")
    parser.add_argument("--raw", action="store_true", help="Include raw tool outputs in the trace (with --json/--save-trace).")
    parser.add_argument("--save-trace", type=Path, help="Write the result(s) (answer, citations, trace) to this JSON file.")
    args = parser.parse_args(argv)

    if not config.GROQ_API_KEY:
        print("GROQ_API_KEY is not set (see .env.example); the agent will respond in degraded mode.", file=sys.stderr)

    messages = list(args.query or [])
    if args.demo:
        messages = DEMOS[args.demo] + messages
    if messages:
        asyncio.run(run_messages(messages, args.employee_id, args.json, args.raw, args.save_trace))
    else:
        asyncio.run(interactive(args.employee_id, args.json, args.raw))
    return 0


if __name__ == "__main__":
    sys.exit(main())
