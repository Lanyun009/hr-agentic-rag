"""The agent loop: interpret intent -> decide RAG-only vs tools -> call MCP tools -> synthesize
a cited answer, with deterministic guardrails around every LLM decision.

Design (see design-and-evaluation.md for the longer version):

* Manual orchestration, no agent framework. One `Orchestrator.run_turn()` call handles one
  user message and returns the answer, citations, an operational `Trace`, and the updated
  `ConversationState` (chat history, remembered employee ID, at most one pending action).

* Tools are never hardcoded. At startup the orchestrator asks the MCP client for
  `list_tools()`, converts those schemas into Groq's function-calling format, and lets the
  model choose among them. Every call the model requests is executed through
  `MCPClient.call_tool()`; the agent never imports rag/ or mock_data/ directly.

* Decisions the model is *not* trusted with are made in code:
    - out-of-corpus refusal: the orchestrator always runs a policy search first and refuses
      below a similarity threshold, before any synthesis call (guardrails.classify_retrieval);
    - missing employee ID on an employee-specific request -> ask, don't guess;
    - confirmation of mock actions: `confirmed` is forced to false on every model-generated
      call (guardrails.gate_action_args); only `_run_confirmation`, triggered by an explicit
      user "yes" in a *later* turn, replays the stored pending action with confirmed=true.

* The trace records what happened (tools, args, output summaries, sources, answer basis,
  escalation decision) and one-line operational reasons — never the model's reasoning.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Any

from . import config, guardrails, prompts
from .guardrails import ConversationState, PendingAction
from .llm import LLM, GroqLLM, LLMResponse, mcp_tools_to_groq
from .trace import Source, ToolCallRecord, Trace

# Intents whose answer depends on the asking employee's own records.
EMPLOYEE_INTENTS = frozenset(
    {"remote_work_eligibility", "pto_request_guidance", "benefits_lookup", "employee_record", "action_request"}
)
VALID_INTENTS = EMPLOYEE_INTENTS | {"policy_question", "greeting", "out_of_scope", "unclear"}

# The orchestrator's own pre-retrieval step uses the RAG search tool it finds in the discovered
# tool list (identified by schema: a tool taking `query` but no `employee_id`). Name kept as a
# fallback preference only; if the server renamed it, the schema-based lookup still works.
_PREFERRED_SEARCH_TOOL = "search_policy_documents"

_CITATION_RE = re.compile(r"\[([A-Za-z0-9_-]+)\s*§\s*([^\]]+)\]")
_ESCALATION_RE = re.compile(
    rf"^[ \t]*\**{re.escape(prompts.ESCALATION_LINE_PREFIX)}\**[ \t]*(.+?)[ \t]*$", re.IGNORECASE | re.MULTILINE
)

INTERNAL_ERROR_ANSWER = (
    "Something went wrong on my side while handling that. Please try again; if it keeps "
    "happening, contact People Operations directly."
)


@dataclass
class AgentResult:
    answer: str
    citations: list[dict[str, Any]]
    trace: Trace
    state: ConversationState
    pending_action: dict[str, Any] | None = None

    def to_dict(self, include_raw: bool = False) -> dict[str, Any]:
        return {
            "answer": self.answer,
            "citations": self.citations,
            "pending_action": self.pending_action,
            "trace": self.trace.to_dict(include_raw=include_raw),
            "state": self.state.to_dict(),
        }


class Orchestrator:
    def __init__(self, mcp: Any, llm: LLM | None = None, intent_llm: LLM | None = None) -> None:
        """`mcp` is anything with async `list_tools()` / `call_tool(name, args)` returning
        the shapes agent.mcp_client.MCPClient does (tests pass a fake). `llm` defaults to
        the Groq wrapper; tests pass a scripted fake. `intent_llm` optionally serves only the
        intent-classification call (default: LLM_INTENT_MODEL if set, else the same model)."""
        self.mcp = mcp
        self.llm: LLM = llm or GroqLLM()
        # None means "use whatever self.llm is at call time" (tests swap self.llm between turns).
        self._intent_llm: LLM | None = intent_llm
        if intent_llm is None and llm is None and config.LLM_INTENT_MODEL and config.LLM_INTENT_MODEL != config.LLM_MODEL:
            self._intent_llm = GroqLLM(model=config.LLM_INTENT_MODEL)
        self._tools: list[dict[str, Any]] | None = None
        self._groq_tools: list[dict[str, Any]] = []
        self._employee_tools: set[str] = set()
        self._policy_tools: set[str] = set()
        self._search_tool: str | None = None
        self._section_tool: str | None = None  # policy tool taking doc_id + section (exact lookup)

    # ------------------------------------------------------------------ tool discovery ---
    async def discover_tools(self) -> list[dict[str, Any]] | dict[str, Any]:
        """Discover tools via MCP `list_tools()` (cached after the first success). Returns the
        MCP tool list, or the client's {"error", "hint"} dict if the server is unreachable."""
        if self._tools is not None:
            return self._tools
        result = await self.mcp.list_tools()
        if not isinstance(result, list):
            return result
        self._tools = result
        self._groq_tools = mcp_tools_to_groq(result)
        self._employee_tools = set()
        self._policy_tools = set()
        for t in result:
            props = (t.get("input_schema") or {}).get("properties") or {}
            if "employee_id" in props:
                self._employee_tools.add(t["name"])
            else:
                self._policy_tools.add(t["name"])
                if "query" in props and (self._search_tool is None or t["name"] == _PREFERRED_SEARCH_TOOL):
                    self._search_tool = t["name"]
                if "doc_id" in props and "section" in props and self._section_tool is None:
                    self._section_tool = t["name"]
        return result

    @property
    def tool_names(self) -> list[str]:
        return [t["name"] for t in (self._tools or [])]

    # ------------------------------------------------------------------ public entry ----
    async def run_turn(self, user_message: str, state: ConversationState | None = None) -> AgentResult:
        state = state if state is not None else ConversationState()
        state.turn += 1
        trace = Trace(user_message=user_message, llm_model=getattr(self.llm, "model", ""))
        state.remember_employee_id(user_message)
        trace.employee_id = state.employee_id
        try:
            return await self._run(user_message, state, trace)
        except Exception as exc:  # last-resort: the web layer must always get a structured result
            trace.errors.append(f"internal_error: {type(exc).__name__}: {exc}")
            trace.escalation, trace.escalation_reason = "human_review_recommended", "internal error in the agent loop"
            return self._finish(INTERNAL_ERROR_ANSWER, state, trace)

    # ------------------------------------------------------------------ the loop ---------
    async def _run(self, user_message: str, state: ConversationState, trace: Trace) -> AgentResult:
        # 0. A pending mock action is resolved deterministically, before any model call.
        if state.pending_action is not None:
            if guardrails.is_explicit_confirmation(user_message):
                return await self._run_confirmation(state, trace)
            if guardrails.is_explicit_cancellation(user_message):
                trace.intent, trace.intent_reason, trace.mode = "cancel_action", "user declined the pending action", "confirm_action"
                trace.guardrail("pending_action_cancelled")
                state.pending_action = None
                return self._finish(prompts.CANCELLED_ACTION_ANSWER, state, trace)
            # Anything else means the user moved on; the proposal lapses rather than lingering.
            trace.guardrail("pending_action_discarded")
            state.pending_action = None

        # 1. Discover tools through MCP.
        tools = await self.discover_tools()
        if isinstance(tools, dict):
            trace.errors.append(f"{tools.get('error')}: {tools.get('hint')}")
            trace.intent, trace.intent_reason = "unknown", "MCP server unavailable; could not discover tools"
            trace.escalation, trace.escalation_reason = "human_review_recommended", "HR tools service unavailable"
            trace.guardrail("mcp_unavailable")
            return self._finish(prompts.MCP_UNAVAILABLE_ANSWER, state, trace)

        # 2. Interpret intent.
        intent = await self._classify_intent(user_message, state, trace)
        trace.intent = intent["intent"]
        trace.intent_reason = intent["reason"]

        # 3. Decide the mode.
        if intent["intent"] == "greeting":
            trace.mode = "chitchat"
            return self._finish(prompts.GREETING_ANSWER, state, trace)

        if intent["clarification_needed"] and intent["intent"] == "unclear":
            trace.mode = "clarify"
            trace.escalation, trace.escalation_reason = "clarify", "request too ambiguous to act on"
            trace.guardrail("ambiguous_request")
            question = intent["clarification_question"] or "Could you tell me a bit more about what you need?"
            return self._finish(question, state, trace)

        needs_employee_data = intent["needs_employee_data"] or intent["intent"] in EMPLOYEE_INTENTS
        missing_id = needs_employee_data and not state.employee_id
        if missing_id and intent["intent"] == "action_request":
            # An action needs a record to act on; nothing sensible can be done without the ID.
            trace.mode = "clarify"
            trace.escalation, trace.escalation_reason = "clarify", "action request without an employee ID"
            trace.guardrail("missing_employee_id")
            return self._finish(prompts.ASK_EMPLOYEE_ID, state, trace)
        if missing_id:
            # Live eval: "how far in advance do I need to request PTO?" was met with a request for
            # an employee ID. Better: answer the general policy (no employee tools offered, so no
            # data can be guessed) and ask for the ID at the end for a personalised check.
            trace.guardrail("missing_employee_id")
            trace.escalation, trace.escalation_reason = "clarify", "employee-specific phrasing without an employee ID; answered the general policy and asked for the ID"

        trace.mode = "tools" if (needs_employee_data and not missing_id) else "rag_only"

        # 4. Retrieval gate: always search the corpus first; refuse below the threshold.
        search_query = intent["search_query"] or user_message
        retrieval, max_score = await self._pre_retrieve(search_query, trace)
        band = guardrails.classify_retrieval(max_score)
        if band == "refuse" and (trace.mode == "rag_only" or intent["intent"] == "out_of_scope"):
            trace.mode = "refuse"
            trace.escalation = "refuse_out_of_scope"
            trace.escalation_reason = (
                f"best retrieval score {max_score if max_score is not None else 'n/a'} below "
                f"{config.RETRIEVAL_SCORE_REFUSE}; not covered by the policy corpus"
            )
            trace.guardrail("out_of_corpus_refusal")
            return self._finish(prompts.OUT_OF_SCOPE_ANSWER, state, trace)
        if band != "ok":
            trace.guardrail("weak_evidence")
        if intent["intent"] == "out_of_scope" and band != "refuse":
            trace.guardrail("intent_out_of_scope_but_corpus_matched")
        if intent["clarification_needed"] and intent["clarification_question"]:
            # Minor ambiguity: still answer, but the model is told what to ask for.
            trace.guardrail("clarification_suggested")

        # 5. Tool-calling loop with the model (tools discovered via MCP, offered by mode).
        offered = self._groq_tools if trace.mode == "tools" else [
            t for t in self._groq_tools if t["function"]["name"] in self._policy_tools
        ]
        messages = self._build_messages(user_message, state, search_query, retrieval, intent, trace)
        force_tool = self._action_tool_for(intent) if trace.mode == "tools" else None
        if force_tool:
            trace.guardrail("action_tool_forced_first")
        answer_text, llm_error = await self._tool_loop(messages, offered, trace, state, force_tool=force_tool)
        if llm_error:
            trace.errors.append(llm_error)
            trace.escalation, trace.escalation_reason = "human_review_recommended", "language model unavailable"
            trace.guardrail("llm_unavailable")
            return self._finish(prompts.LLM_UNAVAILABLE_ANSWER, state, trace)

        # 6. Post-process: escalation line, citation check, answer basis, escalation decision.
        answer, model_escalation = _split_escalation(_normalize_brackets(answer_text))
        answer, cited = await self._resolve_and_verify_citations(answer, trace)
        trace.answer_basis = self._answer_basis(trace)
        self._decide_escalation(trace, state, band, model_escalation)
        if missing_id and trace.escalation in ("none", "weak_evidence"):
            trace.escalation, trace.escalation_reason = "clarify", "employee-specific phrasing without an employee ID; answered the general policy and asked for the ID"
        return self._finish(answer, state, trace, citations=cited)

    # ------------------------------------------------------------------ intent ----------
    async def _classify_intent(self, user_message: str, state: ConversationState, trace: Trace) -> dict[str, Any]:
        messages: list[dict[str, Any]] = [{"role": "system", "content": prompts.INTENT_PROMPT}]
        messages.extend(self._history_messages(state, max_messages=4))
        messages.append(
            {
                "role": "user",
                "content": (
                    f"Latest user message: {user_message}\n"
                    f"Known employee_id for this conversation: {state.employee_id or 'none'}\n"
                    "Reply with the JSON object."
                ),
            }
        )
        intent_llm = self._intent_llm or self.llm
        resp = await asyncio.to_thread(intent_llm.chat, messages, tools=None, json_mode=True)
        self._record_llm(trace, "intent", resp, model=getattr(intent_llm, "model", None) if intent_llm is not self.llm else None)
        parsed: dict[str, Any] = {}
        if resp.ok:
            parsed = _parse_json_object(resp.content)
            if not parsed:
                trace.errors.append("intent_parse_failed: model did not return a JSON object")
        else:
            trace.errors.append(f"intent_llm_error: {resp.error}")
        if not parsed:
            trace.guardrail("intent_fallback_heuristic")
            parsed = _heuristic_intent(user_message)

        intent = str(parsed.get("intent") or "policy_question").strip().lower()
        if intent not in VALID_INTENTS:
            intent = "policy_question"
        return {
            "intent": intent,
            "needs_employee_data": bool(parsed.get("needs_employee_data")),
            "clarification_needed": bool(parsed.get("clarification_needed")),
            "clarification_question": _as_optional_str(parsed.get("clarification_question")),
            "search_query": _as_optional_str(parsed.get("search_query")),
            "action_kind": (_as_optional_str(parsed.get("action_kind")) or "").lower() or None,
            "reason": (_as_optional_str(parsed.get("reason")) or "")[:120],
        }

    # ------------------------------------------------------------------ retrieval -------
    async def _pre_retrieve(self, query: str, trace: Trace) -> tuple[dict[str, Any] | None, float | None]:
        if not self._search_tool:
            trace.errors.append("no_search_tool: MCP server exposes no policy search tool")
            return None, None
        result = await self._call_mcp(self._search_tool, {"query": query, "k": config.RETRIEVAL_K}, trace)
        if guardrails.tool_result_is_error(result):
            return result, None
        scores = [r.get("score") for r in result.get("results", []) if isinstance(r.get("score"), (int, float))]
        max_score = round(max(scores), 4) if scores else 0.0
        trace.retrieval_max_score = max_score
        return result, max_score

    # ------------------------------------------------------------------ tool loop -------
    def _build_messages(
        self,
        user_message: str,
        state: ConversationState,
        search_query: str,
        retrieval: dict[str, Any] | None,
        intent: dict[str, Any],
        trace: Trace,
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = [{"role": "system", "content": prompts.SYSTEM_PROMPT}]
        messages.extend(self._history_messages(state, max_messages=config.HISTORY_MAX_TURNS * 2))
        user_content = user_message
        if state.employee_id:
            user_content += f"\n\n(Employee ID for this conversation: {state.employee_id})"
        if intent.get("clarification_needed") and intent.get("clarification_question"):
            user_content += (
                f"\n\n(Note: if the following detail matters for the answer, ask for it at the end: "
                f"{intent['clarification_question']})"
            )
        if intent.get("needs_employee_data") or intent.get("intent") in EMPLOYEE_INTENTS:
            if not state.employee_id:
                user_content += "\n\n" + prompts.NO_EMPLOYEE_ID_NOTE
        if intent.get("intent") == "action_request":
            # Live eval: asked to "open an HR ticket", the model produced an eligibility analysis
            # and never touched the ticket tool. The intent step already knows this is an action
            # request, so say so where the model reads it.
            user_content += (
                "\n\n(Note: this is a request for a mock HR action. Prepare it with the matching tool — a "
                "ticket proposal needs employee_id, category, subject and description; an email needs its key "
                "points — then show the user what you prepared and ask them to confirm. Do not replace the "
                "action with an eligibility analysis.)"
            )
        messages.append({"role": "user", "content": user_content})
        if retrieval is not None and self._search_tool:
            # The orchestrator's own pre-retrieval is shown to the model as the tool call it
            # was, so the model builds on it instead of repeating the same search.
            call_id = "call_pre_search"
            args = json.dumps({"query": search_query, "k": config.RETRIEVAL_K})
            messages.append(
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {"id": call_id, "type": "function", "function": {"name": self._search_tool, "arguments": args}}
                    ],
                }
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": self._search_tool,
                    "content": _compact_for_model(self._search_tool, retrieval),
                }
            )
            _refresh_citable_reminder(messages, trace)
        return messages

    async def _tool_loop(
        self,
        messages: list[dict[str, Any]],
        offered_tools: list[dict[str, Any]],
        trace: Trace,
        state: ConversationState,
        force_tool: str | None = None,
    ) -> tuple[str, str | None]:
        """Run the model until it answers in text. Returns (answer_text, llm_error).

        `force_tool` makes the first round a forced call of that tool (Groq `tool_choice`). It is
        used for action requests so the proposal is the tool call itself (confirmed=false),
        which is what the confirmation gate stores; live runs showed the model otherwise
        describing the ticket in prose and deferring the call. If the provider rejects the
        forced call, the round is retried unforced."""
        seen_calls: dict[str, dict[str, Any]] = {}
        for round_no in range(config.MAX_TOOL_ROUNDS):
            choice = force_tool if (round_no == 0 and force_tool) else None
            resp: LLMResponse = await asyncio.to_thread(self.llm.chat, messages, tools=offered_tools or None, tool_choice=choice)
            self._record_llm(trace, f"tools_round_{round_no + 1}" + ("_forced" if choice else ""), resp)
            if not resp.ok and choice:
                trace.guardrail("action_tool_force_rejected")
                resp = await asyncio.to_thread(self.llm.chat, messages, tools=offered_tools or None)
                self._record_llm(trace, f"tools_round_{round_no + 1}", resp)
            if not resp.ok and _is_tool_call_parse_error(resp.error):
                # Live eval: the model wrote `"requested_pto_days": ?` and the provider rejected the
                # generation (400 tool_use_failed). That is a bad generation, not an outage: nudge
                # once and retry instead of answering "model unavailable".
                trace.guardrail("tool_call_parse_retry")
                messages.append({"role": "user", "content": prompts.TOOL_CALL_RETRY_NOTE})
                resp = await asyncio.to_thread(self.llm.chat, messages, tools=offered_tools or None)
                self._record_llm(trace, f"tools_round_{round_no + 1}_retry", resp)
            if not resp.ok:
                return "", f"llm_error: {resp.error}"
            if not resp.tool_calls:
                if resp.content:
                    if resp.finish_reason == "length":
                        trace.guardrail("answer_truncated")
                    return resp.content, None
                break  # empty answer -> fall through to an explicit synthesis call
            messages.append(resp.assistant_message)
            for call in resp.tool_calls:
                key = json.dumps({"n": call.name, "a": call.arguments}, sort_keys=True)
                if key in seen_calls:
                    trace.guardrail("duplicate_tool_call_short_circuited")
                    result = seen_calls[key]
                else:
                    args, note = guardrails.gate_action_args(call.name, call.arguments)
                    if note:
                        trace.guardrail("model_confirmation_attempt_blocked")
                    result = await self._call_mcp(call.name, args, trace, note=note)
                    seen_calls[key] = result
                    self._maybe_register_pending_action(call.name, args, result, state, trace)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "name": call.name,
                        "content": _compact_for_model(call.name, result),
                    }
                )
            _refresh_citable_reminder(messages, trace)
        else:
            trace.guardrail("max_tool_rounds_reached")

        # Final synthesis with tools withheld so the model must answer.
        messages.append({"role": "user", "content": prompts.synthesis_instruction("Do not request more tools.")})
        resp = await asyncio.to_thread(self.llm.chat, messages, tools=None)
        self._record_llm(trace, "synthesis", resp)
        if not resp.ok:
            return "", f"llm_error: {resp.error}"
        if resp.finish_reason == "length":
            trace.guardrail("answer_truncated")
        return resp.content or "I wasn't able to compose an answer from the information gathered.", None

    # ------------------------------------------------------------------ MCP call --------
    async def _call_mcp(
        self, name: str, args: dict[str, Any], trace: Trace, note: str | None = None
    ) -> dict[str, Any]:
        t0 = time.time()
        result = await self.mcp.call_tool(name, args)
        if not isinstance(result, dict):
            result = {"error": "unexpected_result", "hint": f"tool {name!r} returned a non-object result"}
        duration = int((time.time() - t0) * 1000)
        is_error = guardrails.tool_result_is_error(result)
        record = ToolCallRecord(
            step=len(trace.tool_calls) + 1,
            tool=name,
            args=args,
            output_summary=summarize_tool_output(result),
            ok=not is_error,
            error=str(result.get("error")) if is_error else None,
            duration_ms=duration,
            sources=extract_sources(name, result),
            guardrail_note=note,
            raw_output=result,
        )
        trace.add_tool_call(record)
        return result

    def _maybe_register_pending_action(
        self, name: str, args: dict[str, Any], result: dict[str, Any], state: ConversationState, trace: Trace
    ) -> None:
        if name in guardrails.ACTION_TOOLS and result.get("error") == "confirmation_required":
            proposal = {k: v for k, v in args.items() if k != guardrails.CONFIRMATION_FLAG}
            state.pending_action = PendingAction(
                tool=name, args=proposal, summary=_describe_proposal(proposal), proposed_in_turn=state.turn
            )
            trace.guardrail("action_requires_confirmation")

    # ------------------------------------------------------------------ confirmation ----
    async def _run_confirmation(self, state: ConversationState, trace: Trace) -> AgentResult:
        pending = state.pending_action
        assert pending is not None
        trace.intent = "confirm_action"
        trace.intent_reason = f"explicit user confirmation of pending {pending.tool} from turn {pending.proposed_in_turn}"
        trace.mode = "confirm_action"
        trace.guardrail("user_confirmation_applied")
        args = dict(pending.args)
        args[guardrails.CONFIRMATION_FLAG] = True
        result = await self._call_mcp(
            pending.tool,
            args,
            trace,
            note=(
                f"{guardrails.CONFIRMATION_FLAG}=true set by the orchestrator after the user's explicit "
                f"confirmation in turn {state.turn}; arguments replayed verbatim from the proposal"
            ),
        )
        state.pending_action = None
        trace.answer_basis = self._answer_basis(trace)
        if guardrails.tool_result_is_error(result):
            trace.escalation, trace.escalation_reason = "human_review_recommended", f"{pending.tool} failed: {result.get('error')}"
            answer = (
                f"I couldn't complete that action ({result.get('error')}): {result.get('hint')} "
                "Nothing was created. You may want to contact People Operations directly."
            )
        else:
            answer = _describe_action_result(pending.tool, result)
        return self._finish(answer, state, trace)

    # ------------------------------------------------------------------ helpers ---------
    async def _resolve_and_verify_citations(self, answer: str, trace: Trace) -> tuple[str, list[dict[str, Any]]]:
        """Resolve citations against this turn's sources; for a citation to a section that was
        not retrieved, fetch that section through the MCP section tool and resolve again. A
        section that exists becomes a verified citation (with its snippet in the citations
        list); one that doesn't stays in the text and is flagged."""
        original = answer
        answer, cited, unresolved, seen_any = _resolve_citations(original, trace)
        if unresolved and self._section_tool:
            looked_up: set[tuple[str, str]] = set()
            for doc_id, sec_part in unresolved:
                if not doc_id or len(looked_up) >= _MAX_CITATION_LOOKUPS:
                    continue
                query = _section_lookup_query(sec_part)
                if not query or (doc_id, query) in looked_up:
                    continue
                looked_up.add((doc_id, query))
                await self._call_mcp(
                    self._section_tool, {"doc_id": doc_id, "section": query}, trace, note=_VERIFICATION_NOTE
                )
            if looked_up:
                before = len(unresolved)
                answer, cited, unresolved, seen_any = _resolve_citations(original, trace)
                if len(unresolved) < before:
                    trace.guardrail("citation_verified_by_lookup")
        if unresolved:
            trace.guardrail("citation_not_in_retrieved_sources")
        elif not seen_any and trace.sources:
            trace.guardrail("answer_without_inline_citations")
        return answer, cited

    def _action_tool_for(self, intent: dict[str, Any]) -> str | None:
        """Map the intent's action_kind ("ticket" / "email") to a discovered tool whose name
        carries that word. Data-driven against the MCP tool list: no tool name is hardcoded."""
        if intent.get("intent") != "action_request" or not intent.get("action_kind"):
            return None
        kind = intent["action_kind"]
        for name in self.tool_names:
            if kind in name.lower():
                return name
        return None

    @staticmethod
    def _record_llm(trace: Trace, purpose: str, resp: LLMResponse, model: str | None = None) -> None:
        trace.llm_calls += 1
        entry: dict[str, Any] = {
            "purpose": purpose,
            "latency_ms": resp.latency_ms,
            "finish_reason": resp.finish_reason,
        }
        if model:
            entry["model"] = model
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            if key in resp.usage:
                entry[key] = resp.usage[key]
        if resp.rate_limit:
            entry["rate_limit"] = dict(resp.rate_limit)
        if resp.error:
            entry["error"] = resp.error[:160]
        trace.llm_usage.append(entry)

    def _history_messages(self, state: ConversationState, max_messages: int) -> list[dict[str, Any]]:
        return [dict(m) for m in state.history[-max_messages:]] if max_messages > 0 else []

    def _answer_basis(self, trace: Trace) -> str:
        used_policy = any(t.ok and t.sources for t in trace.tool_calls)
        used_employee = any(t.ok and t.tool in self._employee_tools for t in trace.tool_calls)
        if used_policy and used_employee:
            return "policy_corpus+employee_data"
        if used_policy:
            return "policy_corpus"
        if used_employee:
            return "employee_data"
        return "none"

    def _decide_escalation(
        self, trace: Trace, state: ConversationState, band: str, model_escalation: str | None
    ) -> None:
        """Escalation precedence: a pending mock action > a failed tool > the party the model
        named > a failed compliance check (deterministic backstop) > weak evidence > none. The
        backstop exists because the live model repeatedly wrote "none" for a request its own
        compliance check had marked non-compliant; the data decides, the model may only add."""
        failed_tools = [
            t for t in trace.tool_calls
            if not t.ok and t.error != "confirmation_required" and not _is_verification_call(t)
        ]
        failed_checks = _failed_compliance_checks(trace)
        if state.pending_action is not None:
            trace.escalation = "confirmation_required"
            trace.escalation_reason = f"proposed {state.pending_action.tool}; waiting for explicit user confirmation"
        elif failed_tools:
            trace.escalation = "human_review_recommended"
            trace.escalation_reason = "tool error(s): " + ", ".join(f"{t.tool}:{t.error}" for t in failed_tools)
        elif model_escalation and model_escalation.lower() != "none":
            trace.escalation = "human_review_recommended"
            trace.escalation_reason = f"model flagged: {model_escalation}"
        elif failed_checks:
            trace.escalation = "human_review_recommended"
            trace.escalation_reason = (
                "compliance check not met: " + "; ".join(failed_checks) + " (model wrote none; refer to People Operations)"
            )
            trace.guardrail("escalation_backstop_applied")
        elif band == "weak":
            trace.escalation = "weak_evidence"
            trace.escalation_reason = (
                f"best retrieval score {trace.retrieval_max_score} below {config.RETRIEVAL_SCORE_WEAK}; "
                "confirm with People Operations"
            )
        else:
            trace.escalation, trace.escalation_reason = "none", ""

    def _finish(
        self,
        answer: str,
        state: ConversationState,
        trace: Trace,
        citations: list[dict[str, Any]] | None = None,
    ) -> AgentResult:
        trace.finish()
        state.history.append({"role": "user", "content": trace.user_message})
        state.history.append({"role": "assistant", "content": answer})
        max_len = config.HISTORY_MAX_TURNS * 2
        if len(state.history) > max_len:
            del state.history[:-max_len]
        return AgentResult(
            answer=answer,
            citations=citations if citations is not None else [],
            trace=trace,
            state=state,
            pending_action=state.pending_action.to_dict() if state.pending_action else None,
        )


# ---------------------------------------------------------------------- pure helpers -----


def summarize_tool_output(result: dict[str, Any]) -> str:
    """One human-readable line per tool result for the trace (no raw JSON dumps)."""
    if guardrails.tool_result_is_error(result):
        return f"error {result.get('error')}: {str(result.get('hint', ''))[:160]}"
    parts: list[str] = []
    for key in ("results", "chunks"):
        items = result.get(key)
        if isinstance(items, list) and items and isinstance(items[0], dict) and "doc_id" in items[0]:
            top = items[0]
            s = f"{len(items)} passage(s); top [{top.get('doc_id')} § {top.get('section')}]"
            if isinstance(top.get("score"), (int, float)):
                s += f" score={top['score']:.3f}"
            docs = sorted({str(i.get("doc_id")) for i in items})
            s += f"; docs: {', '.join(docs)}"
            parts.append(s)
    for key in ("criteria", "checks"):
        items = result.get(key)
        if isinstance(items, list) and items:
            met = sum(1 for c in items if c.get("met") is True)
            not_met = [str(c.get("criterion")) for c in items if c.get("met") is False]
            s = f"{met}/{len(items)} {key} met"
            if not_met:
                s += f"; not met: {', '.join(not_met)}"
            parts.append(s)
    emp = result.get("employee")
    if isinstance(emp, dict):
        parts.append(
            f"{emp.get('employee_id')} {emp.get('full_name')}, {emp.get('title')} ({emp.get('department')}), "
            f"hired {emp.get('hire_date')}, {emp.get('work_location_status')}, {emp.get('country')}, "
            f"rating {emp.get('performance_rating_last')}, pip {emp.get('pip_status')}"
        )
    ticket = result.get("ticket")
    if isinstance(ticket, dict):
        parts.append(f"ticket {ticket.get('ticket_id')} created ({ticket.get('category')}): {ticket.get('subject')}")
    draft = result.get("draft")
    if isinstance(draft, dict):
        parts.append(f"draft email to {draft.get('to')}: {draft.get('subject')} (not sent)")
    skip = {
        "query", "k", "count", "doc_id_filter", "section_filter", "policy_reference", "note",
        "as_of_date", "full_name", "employee_id", "check_type", "last_accrual_date",
    }
    scalars = [
        f"{k}={v}" for k, v in result.items() if isinstance(v, (bool, int, float, str)) and k not in skip
    ]
    if scalars:
        parts.append(", ".join(scalars[:8]))
    return ("; ".join(parts) or "ok")[:320]


def extract_sources(tool: str, result: dict[str, Any]) -> list[Source]:
    sources: list[Source] = []
    if guardrails.tool_result_is_error(result):
        return sources
    for key in ("results", "chunks"):
        items = result.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict) and item.get("doc_id"):
                sources.append(
                    Source(
                        doc_id=str(item.get("doc_id")),
                        title=str(item.get("title", "")),
                        section=str(item.get("section", "")),
                        snippet=str(item.get("snippet") or item.get("text", ""))[:300],
                        score=item.get("score") if isinstance(item.get("score"), (int, float)) else None,
                        tool=tool,
                    )
                )
    return sources


def _compact_for_model(tool: str, result: dict[str, Any]) -> str:
    """Serialize a tool result for the model: keep the full chunk text for RAG results but
    drop fields the model doesn't need (snippet duplicates, file paths), then cap length."""
    compact: Any = result
    if isinstance(result, dict) and not guardrails.tool_result_is_error(result):
        compact = dict(result)
        # A prose pointer like "PTO Policy, Section 1 (...)" is not a retrievable section; one live
        # run cited it verbatim. The model cites the retrieved passages instead.
        compact.pop("policy_reference", None)
        for key in ("results", "chunks"):
            items = result.get(key)
            if isinstance(items, list):
                # doc_id + section are the citation key; title duplicates doc_id, and the echo of
                # the query/filters/count is noise. Every token here is paid on every later call.
                for noise in ("query", "k", "doc_id_filter", "section_filter", "count"):
                    compact.pop(noise, None)
                compact[key] = [
                    {
                        "doc_id": item.get("doc_id"),
                        "section": item.get("section"),
                        "text": item.get("text"),
                        **({"score": round(item["score"], 2)} if isinstance(item.get("score"), (int, float)) else {}),
                    }
                    if isinstance(item, dict)
                    else item
                    for item in items
                ]
    text = json.dumps(compact, ensure_ascii=False)
    if len(text) > config.TOOL_OUTPUT_MAX_CHARS:
        text = text[: config.TOOL_OUTPUT_MAX_CHARS] + '... [truncated]"}'
    return text


def _is_tool_call_parse_error(error: str | None) -> bool:
    e = (error or "").lower()
    return "tool_use_failed" in e or "failed to parse tool call" in e or "tool call arguments" in e


def _split_escalation(answer_text: str) -> tuple[str, str | None]:
    m = _ESCALATION_RE.search(answer_text or "")
    if not m:
        return (answer_text or "").strip(), None
    value = m.group(1).strip().strip("*").strip()
    cleaned = (answer_text[: m.start()] + answer_text[m.end():]).rstrip()
    return cleaned, value


_ANY_CITE_RE = re.compile(
    r"(?P<strict>\[(?P<sd>[A-Za-z0-9_-]+)\s*§\s*(?P<ss>[^\]]+)\])"
    r"|(?P<lenient>[\[(]\s*(?P<ld>(?:[^\[\]()§>]|\([^()\[\]]*\)){2,80}?)\s*(?P<sep>§|>)"
    r"\s*(?P<ls>(?:[^\[\]()§]|\([^()\[\]]*\)){1,160}?)\s*[\])])"
)
# The document and section parts may each contain one balanced parenthesized group, so that a
# title like "Paid Time Off (PTO) Policy" still matches.


def _resolve_citations(answer: str, trace: Trace) -> tuple[str, list[dict[str, Any]], list[tuple[str | None, str]], bool]:
    """Find every citation-shaped reference in the answer, resolve it against the sources this
    turn retrieved, rewrite the ones that resolve into the canonical [doc_id § Section] form,
    and flag the ones that don't.

    Accepted spellings (all seen live): [pto-policy § 4. Requesting PTO] (canonical),
    (PTO Policy § 4), (PTO Policy > 4. Requesting PTO), [Paid Time Off Policy > 11.1 ...].
    A reference whose document part names no retrieved document is treated as prose when it
    uses ">" (e.g. "(more > 3 days)") and as a bad citation when it uses "§". A reference that
    names a document but a section that was not retrieved is returned as unresolved
    (doc_id or None, section text) so the orchestrator can verify it with an exact section
    lookup; whatever stays unresolved after that is flagged citation_not_in_retrieved_sources.

    Returns (rewritten answer, cited sources, unresolved refs, saw_any_citation).
    """
    answer = _normalize_brackets(answer or "")
    index = [_SourceKey(src) for src in trace.sources]
    replacements: list[tuple[int, int, str]] = []
    seen_any = False
    unresolved: list[tuple[str | None, str]] = []
    for m in _ANY_CITE_RE.finditer(answer):
        if m.group("strict"):
            doc_part, sep, sec_part = m.group("sd"), "§", m.group("ss")
        else:
            doc_part, sep, sec_part = m.group("ld"), m.group("sep"), m.group("ls")
        doc_matches = [k for k in index if k.matches_doc(doc_part)]
        if not doc_matches:
            if sep == "§":
                seen_any = True
                # A doc_id-shaped document part can still be looked up even if nothing from
                # that document was retrieved this turn.
                looks_like_doc_id = bool(re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)+", doc_part.strip().lower()))
                unresolved.append((doc_part.strip().lower() if looks_like_doc_id else None, sec_part))
            continue
        seen_any = True
        hit = _match_section(sec_part, doc_matches)
        if hit is None:
            unresolved.append((doc_matches[0].source.doc_id, sec_part))
            continue
        hit.source.cited_in_answer = True
        replacements.append((m.start(), m.end(), f"[{hit.source.doc_id} § {_last_segment(hit.source.section)}]"))
    for start, end, text in reversed(replacements):
        answer = answer[:start] + text + answer[end:]
    cited = [s for s in trace.sources if s.cited_in_answer]
    if not cited:
        cited = sorted(trace.sources, key=lambda s: -(s.score or 0))[:3]
    return answer, [s.to_dict() for s in cited], unresolved, seen_any


_REMINDER_PREFIX = "Citable sections for this answer"
_MAX_CITATION_LOOKUPS = 3
_VERIFICATION_NOTE = "citation verification: section cited but not retrieved this turn"


def _citable_reminder(trace: Trace) -> str:
    """One compact line listing the exact citation keys the model may use right now. Refreshed
    after every tool round so newly fetched sections become citable. Live runs showed the
    model inventing section references it 'knew' from the corpus; a copyable allowlist is far
    more effective than a rule telling it not to."""
    keys: list[str] = []
    for src in trace.sources:
        key = f"[{src.doc_id} § {_last_segment(src.section)}]"
        if key not in keys:
            keys.append(key)
    listing = "; ".join(keys[:14]) if keys else "(none retrieved yet — search before citing)"
    return (
        f"{_REMINDER_PREFIX} (copy one exactly after each policy fact; cite nothing else; "
        f"employee-record and compliance-check facts are not cited): {listing}"
    )


def _refresh_citable_reminder(messages: list[dict[str, Any]], trace: Trace) -> None:
    messages[:] = [
        m for m in messages
        if not (m.get("role") == "user" and str(m.get("content") or "").startswith(_REMINDER_PREFIX))
    ]
    messages.append({"role": "user", "content": _citable_reminder(trace)})


def _is_verification_call(record: ToolCallRecord) -> bool:
    return bool(record.guardrail_note and record.guardrail_note.startswith("citation verification"))


def _section_lookup_query(sec_part: str) -> str:
    """Turn a cited section string into the substring the section tool matches on: typographic
    dashes/quotes normalized; a bare number ('4', 'Section 11.1') becomes '4.' / '11.1 ' so it
    matches the numbered heading; otherwise the heading text without its number."""
    s = unicodedata.normalize("NFKC", sec_part or "").translate(_DASHES).translate(_QUOTES).strip()
    s = re.sub(r"^(?:section|sec\.?)\s*", "", s, flags=re.IGNORECASE)
    number = _section_number(s)
    rest = re.sub(r"^\s*[\d.]+\s*", "", _last_segment(s)).strip()
    if number and not rest:
        return f"{number}." if "." not in number else f"{number} "
    return rest or s


class _SourceKey:
    """Precomputed comparison forms for one retrieved source."""

    def __init__(self, source: Source) -> None:
        self.source = source
        self.doc_id = source.doc_id.lower()
        self.doc_words = _words(source.doc_id)
        self.title_words = _words(source.title)
        self.section_norm = _normalize_for_match(source.section)
        self.core = _heading_core(self.section_norm)
        self.number = _section_number(source.section)

    def matches_doc(self, doc_part: str) -> bool:
        d = _normalize_for_match(doc_part)
        if d == self.doc_id:
            return True
        words = _words(doc_part)
        if not words:
            return False
        if words == self.doc_words or words in self.title_words or self.title_words in words:
            return True
        wset, tset = set(words.split()), set(self.title_words.split())
        return len(wset) >= 2 and wset <= tset


def _match_section(sec_part: str, candidates: list[_SourceKey]) -> _SourceKey | None:
    s = _normalize_for_match(sec_part)
    s = re.sub(r"^(?:section|sec\.?)\s*", "", s)
    core = _heading_core(s)
    number_only = bool(re.fullmatch(r"\d+(?:\.\d+)*\.?", s))
    if not number_only:  # text match first; a bare "1" must not match inside "11.1"
        for k in candidates:
            if len(s) >= 3 and (s in k.section_norm or k.section_norm in s):
                return k
            if len(core) >= 3 and core in k.section_norm:
                return k
    number = _section_number(s)
    if number:
        for k in candidates:
            if k.number == number:
                return k
    return None


def _words(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", _normalize_for_match(text))).strip()


def _section_number(section: str) -> str | None:
    m = re.match(r"^\s*(\d+(?:\.\d+)*)\.?(?=\s|$)", _last_segment(section))
    return m.group(1) if m else None


def _last_segment(section: str) -> str:
    return (section or "").split(">")[-1].strip()


def _failed_compliance_checks(trace: Trace) -> list[str]:
    """Data-driven: any successful tool result with a false `compliant` / `eligible*` flag.
    Returns one line per failing tool naming the unmet criteria."""
    failed: list[str] = []
    for t in trace.tool_calls:
        out = t.raw_output
        if not t.ok or not isinstance(out, dict):
            continue
        flags = [k for k, v in out.items() if v is False and (k == "compliant" or k.startswith("eligible"))]
        if not flags:
            continue
        criteria = [
            str(c.get("criterion"))
            for key in ("criteria", "checks")
            for c in (out.get(key) or [])
            if isinstance(c, dict) and c.get("met") is False
        ]
        failed.append(f"{t.tool}: " + (", ".join(criteria) if criteria else ", ".join(flags)))
    return failed


def _heading_core(section: str) -> str:
    """'2. Eligibility for Fully Remote Status' -> 'eligibility for fully remote status'"""
    return re.sub(r"^\s*[\d.]+\s*", "", section.split(">")[-1]).strip().lower()


_BRACKET_MAP = str.maketrans({"【": "[", "】": "]", "［": "[", "］": "]"})
_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"), "-")
_QUOTES = {0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"'}


def _normalize_brackets(text: str) -> str:
    """Models sometimes emit full-width brackets around citations (seen live with gpt-oss:
    【pto-policy § 4. Requesting PTO】). Map them to ASCII so the citation parser, the UI, and
    the evaluation all see one format. Nothing else in the answer is touched."""
    return (text or "").translate(_BRACKET_MAP)


def _normalize_for_match(text: str) -> str:
    """Comparison form for section headings: NFKC, typographic dashes/quotes -> ASCII,
    whitespace collapsed, lower-cased. Fixes false 'citation not in retrieved sources' flags
    when the model writes a non-breaking hyphen (U+2011) where the heading has '-'."""
    t = unicodedata.normalize("NFKC", text or "").translate(_DASHES).translate(_QUOTES)
    return re.sub(r"\s+", " ", t).strip().lower()


def _describe_proposal(args: dict[str, Any]) -> str:
    bits = [f"{k}={v!r}" for k, v in args.items() if k in ("employee_id", "category", "subject")]
    return ", ".join(bits) or json.dumps(args)


def _describe_action_result(tool: str, result: dict[str, Any]) -> str:
    ticket = result.get("ticket")
    if isinstance(ticket, dict):
        return (
            f"Done. Mock ticket **{ticket.get('ticket_id')}** has been created on behalf of "
            f"{ticket.get('employee_id')} (category: {ticket.get('category')}, status: {ticket.get('status')}).\n\n"
            f"**Subject:** {ticket.get('subject')}\n**Description:** {ticket.get('description')}\n\n"
            "This is a mock record inside this demo; nothing was filed with a real HR system."
        )
    return f"Done. {tool} completed with result: {json.dumps(result, ensure_ascii=False)[:600]}"


def _parse_json_object(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    if not text:
        return {}
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {}
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if m:
        try:
            obj = json.loads(m.group(0))
            return obj if isinstance(obj, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _as_optional_str(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s if s and s.lower() not in ("null", "none") else None


_HEURISTIC_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("action_request", ("ticket", "open a case", "file a request", "draft an email", "draft email")),
    ("remote_work_eligibility", ("remote", "work from home", "wfh", "relocat")),
    ("pto_request_guidance", ("pto", "time off", "vacation", "day off", "days off", "sick day")),
    ("benefits_lookup", ("benefit", "401k", "401(k)", "hsa", "dental", "medical plan", "enrollment")),
]


def _heuristic_intent(user_message: str) -> dict[str, Any]:
    """Keyword fallback used only when the intent LLM call fails or returns junk, so the
    agent still degrades gracefully instead of refusing everything."""
    text = (user_message or "").lower().strip()
    if not text:
        return {"intent": "unclear", "clarification_needed": True, "reason": "empty message (fallback)"}
    if re.fullmatch(r"(hi|hello|hey|thanks|thank you|good (morning|afternoon|evening))[!. ]*", text):
        return {"intent": "greeting", "reason": "greeting (fallback)"}
    personal = bool(re.search(r"\b(my|i|me|am i|can i)\b", text)) or bool(guardrails.extract_employee_id(text))
    for intent, keywords in _HEURISTIC_RULES:
        if any(k in text for k in keywords):
            return {
                "intent": intent if personal or intent == "action_request" else "policy_question",
                "needs_employee_data": personal,
                "search_query": user_message,
                "reason": f"keyword match ({intent}) (fallback)",
            }
    return {"intent": "policy_question", "needs_employee_data": False, "search_query": user_message, "reason": "default policy question (fallback)"}
