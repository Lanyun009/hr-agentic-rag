"""Tests for the agent orchestrator and its guardrails.

Everything here runs with a scripted LLM (no API key, no network). Most tests also avoid the
MCP subprocess by using tests/agent_fakes.InProcessMCP (real tool schemas + real tool
functions in-process, canned policy search). One slow test at the bottom drives the real
stdio MCP server end to end for workflow 1.

The most important tests are the confirmation-gating ones: they prove that the *model* cannot
confirm a mock action — only an explicit user confirmation in a later turn can flip
`confirmed` to true, and the orchestrator then replays exactly the proposed arguments.
"""
from __future__ import annotations

import json

import pytest

from agent import config, guardrails, prompts
from agent.guardrails import ConversationState, PendingAction
from agent.llm import mcp_tools_to_groq
from agent.mcp_client import MCPClient
from agent.orchestrator import Orchestrator
from mcp_server.config import MOCK_DATA_DIR
from tests.agent_fakes import PTO_PASSAGES, InProcessMCP, ScriptedLLM, intent_json, text_response, tool_calls_response

TICKETS_PATH = MOCK_DATA_DIR / "tickets.json"

WORKFLOW1_ANSWER = """**Policy facts**
- Fully Remote status requires at least 90 days of continuous employment; new hires default to Hybrid or Office-Based for their first 90 days [remote-work-policy § 2. Eligibility for Fully Remote Status].
- The other criteria are a "Meets Expectations" or better rating with no active PIP, a remote-eligible role, an approved country (US, Canada, UK), and manager plus VP sign-off [remote-work-policy § 2. Eligibility for Fully Remote Status].
- A new hire who asks early should reapply after day 90 or discuss an interim arrangement with People Operations [remote-work-policy § 9. Worked Examples].

**Your situation**
- You were hired on 2026-09-14, so you have 49 days of tenure; the 90-day criterion is not met yet. You also have no performance review on file yet, so the rating criterion cannot be met until your first review (you are not on a PIP). Your role is remote-eligible and you are in an approved country, so 2 of the 4 data-driven criteria are met today.

**Recommendation**
- Reapply through the Remote Work Request workflow once you pass 90 days (mid-December 2026). If the move is time-sensitive, talk to People Operations about an interim arrangement.

ESCALATION: people_ops - interim arrangement for a time-sensitive move
"""


@pytest.fixture
def preserve_tickets_file():
    original = TICKETS_PATH.read_text(encoding="utf-8")
    try:
        yield
    finally:
        TICKETS_PATH.write_text(original, encoding="utf-8")


def _ticket_count() -> int:
    return len(json.loads(TICKETS_PATH.read_text(encoding="utf-8"))["tickets"])


# --- guardrail unit tests ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("I'm EMP-1003, can I go remote?", "EMP-1003"),
        ("my id is emp 1004", "EMP-1004"),
        ("EMP_1005", "EMP-1005"),
        ("no id here", None),
        ("EMP-12 is too short", None),
    ],
)
def test_extract_employee_id(text, expected):
    assert guardrails.extract_employee_id(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("yes", True),
        ("Yes, go ahead", True),
        ("confirm", True),
        ("ok please create it", True),
        ("yes but change the subject first", False),
        ("no", False),
        ("not yet", False),
        ("Am I eligible to work remotely?", False),
        ("yes " * 30, False),  # too long to be an unambiguous go-ahead
        ("", False),
    ],
)
def test_is_explicit_confirmation(text, expected):
    assert guardrails.is_explicit_confirmation(text) is expected


def test_is_explicit_cancellation():
    assert guardrails.is_explicit_cancellation("no, cancel that")
    assert guardrails.is_explicit_cancellation("never mind")
    assert not guardrails.is_explicit_cancellation("yes")
    assert not guardrails.is_explicit_cancellation("what is the PTO policy?")


def test_classify_retrieval_bands():
    assert guardrails.classify_retrieval(None) == "refuse"
    assert guardrails.classify_retrieval(config.RETRIEVAL_SCORE_REFUSE - 0.01) == "refuse"
    assert guardrails.classify_retrieval(config.RETRIEVAL_SCORE_REFUSE) == "weak"
    assert guardrails.classify_retrieval(config.RETRIEVAL_SCORE_WEAK) == "ok"
    assert guardrails.classify_retrieval(0.9) == "ok"


def test_gate_action_args_forces_confirmed_false_on_action_tools():
    args, note = guardrails.gate_action_args(
        "create_mock_hr_ticket",
        {"employee_id": "EMP-1001", "category": "general_hr_question", "subject": "s", "description": "d", "confirmed": True},
    )
    assert args["confirmed"] is False
    assert note and "forced to false" in note
    args, note = guardrails.gate_action_args("create_mock_hr_ticket", {"employee_id": "EMP-1001"})
    assert args["confirmed"] is False and note is None  # nothing to flag if the model didn't try


def test_gate_action_args_leaves_read_only_tools_alone():
    args, note = guardrails.gate_action_args("lookup_employee_profile", {"employee_id": "EMP-1001", "confirmed": True})
    assert args == {"employee_id": "EMP-1001", "confirmed": True} and note is None


@pytest.mark.asyncio
async def test_mcp_tools_to_groq_uses_discovered_schemas():
    tools = await InProcessMCP().list_tools()
    groq_tools = mcp_tools_to_groq(tools)
    assert {t["function"]["name"] for t in groq_tools} == {t["name"] for t in tools}
    by_name = {t["name"]: t for t in tools}
    for t in groq_tools:
        assert t["type"] == "function"
        fn = t["function"]
        assert fn["description"] and len(fn["description"]) <= config.TOOL_DESCRIPTION_MAX_CHARS + 1
        full = " ".join(by_name[fn["name"]]["description"].split())
        assert fn["description"].split(".")[0].rstrip("…") in full  # still the real description, just shorter
        params = fn["parameters"]
        assert params["type"] == "object"
        dumped = json.dumps(params)
        assert "title" not in dumped and '"null"' not in dumped  # schema-generator noise removed
        assert set(params["properties"]) == set(by_name[fn["name"]]["input_schema"]["properties"])
        assert params.get("required") == by_name[fn["name"]]["input_schema"].get("required")
    # Optional parameters survive as plain typed, non-required properties.
    compliance = next(t for t in groq_tools if t["function"]["name"] == "check_policy_compliance")["function"]["parameters"]
    assert compliance["properties"]["requested_pto_days"]["type"] == "number"
    assert "requested_pto_days" not in compliance["required"]


@pytest.mark.asyncio
async def test_per_call_prompt_stays_inside_the_free_tier_budget():
    """Groq's free tier allows 8k tokens/minute for gpt-oss-120b and a workflow turn makes 4-5
    calls, so the fixed part of every call (system prompt + tool payload) must stay small.
    Budget: ~1.3k tokens at the ~4.6 chars/token measured live."""
    tools = await InProcessMCP().list_tools()
    payload_chars = len(json.dumps(mcp_tools_to_groq(tools)))
    # Budget raised 3400 -> 3550 on 2026-11-05 for rule 6's proposal protocol (fixed a live action-safety failure).
    assert len(prompts.SYSTEM_PROMPT) <= 3550, len(prompts.SYSTEM_PROMPT)
    assert payload_chars <= 4000, payload_chars


# --- orchestrator decisions --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_unavailable_is_graceful_and_makes_no_llm_call():
    llm = ScriptedLLM([])
    result = await Orchestrator(InProcessMCP(unavailable=True), llm).run_turn("How much PTO do I get?")
    assert result.answer == prompts.MCP_UNAVAILABLE_ANSWER
    assert result.trace.escalation == "human_review_recommended"
    assert "mcp_unavailable" in result.trace.guardrails_triggered
    assert result.trace.llm_calls == 0 and llm.calls == []


@pytest.mark.asyncio
async def test_greeting_makes_no_tool_calls():
    mcp = InProcessMCP()
    result = await Orchestrator(mcp, ScriptedLLM([intent_json("greeting", search_query=None)])).run_turn("hello!")
    assert result.trace.mode == "chitchat"
    assert result.answer == prompts.GREETING_ANSWER
    assert mcp.calls == []


@pytest.mark.asyncio
async def test_employee_specific_request_without_id_answers_generally_and_asks_for_it():
    """No ID: the general policy is answered with only the policy tools offered (so no record can
    be guessed), the model is told to ask for the ID, and the trace records a clarification."""
    mcp = InProcessMCP()
    llm = ScriptedLLM(
        [
            intent_json("remote_work_eligibility", needs_employee_data=True),
            text_response("**Policy facts**\n- 90 days of tenure are required [remote-work-policy § 2. Eligibility for Fully Remote Status].\n\nShare your employee ID (e.g. EMP-1001) and I can check your record.\n\nESCALATION: none"),
        ]
    )
    result = await Orchestrator(mcp, llm).run_turn("Am I eligible to work fully remote?")
    assert result.trace.mode == "rag_only"
    assert result.trace.escalation == "clarify"
    assert "missing_employee_id" in result.trace.guardrails_triggered
    assert [n for n, _ in mcp.calls] == ["search_policy_documents"]      # no employee tool, no guessed ID
    assert not llm.offered_tool_names(1) & {"lookup_employee_profile", "check_policy_compliance"}
    assert any(prompts.NO_EMPLOYEE_ID_NOTE in m["content"] for m in llm.calls[1]["messages"] if m["role"] == "user")
    assert "EMP-1001" in result.answer


@pytest.mark.asyncio
async def test_action_request_without_id_still_asks_first():
    mcp = InProcessMCP()
    llm = ScriptedLLM([intent_json("action_request", needs_employee_data=True)])
    result = await Orchestrator(mcp, llm).run_turn("Please open an HR ticket about my remote work exception.")
    assert result.trace.mode == "clarify" and result.answer == prompts.ASK_EMPLOYEE_ID
    assert mcp.calls == [] and result.trace.llm_calls == 1


@pytest.mark.asyncio
async def test_ambiguous_request_gets_a_clarifying_question():
    llm = ScriptedLLM([intent_json("unclear", clarification_needed=True, clarification_question="Which policy do you mean?")])
    result = await Orchestrator(InProcessMCP(), llm).run_turn("what about the thing?")
    assert result.trace.mode == "clarify"
    assert result.answer == "Which policy do you mean?"
    assert result.trace.escalation == "clarify"


@pytest.mark.asyncio
async def test_out_of_corpus_question_is_refused_by_retrieval_threshold_before_synthesis():
    mcp = InProcessMCP(search_score=0.12)
    llm = ScriptedLLM([intent_json("policy_question", search_query="chocolate chip cookie recipe")])
    result = await Orchestrator(mcp, llm).run_turn("What's the best recipe for chocolate chip cookies?")
    assert result.trace.mode == "refuse"
    assert result.trace.escalation == "refuse_out_of_scope"
    assert "out_of_corpus_refusal" in result.trace.guardrails_triggered
    assert result.answer == prompts.OUT_OF_SCOPE_ANSWER
    assert [n for n, _ in mcp.calls] == ["search_policy_documents"]  # retrieval ran, nothing else
    assert result.trace.llm_calls == 1  # intent only — the model never got to "answer" it
    assert result.trace.retrieval_max_score == 0.12
    assert result.citations == []


@pytest.mark.asyncio
async def test_weak_evidence_is_answered_but_flagged():
    mcp = InProcessMCP(search_score=0.40)
    llm = ScriptedLLM([intent_json("policy_question"), text_response("Policy facts: ... [remote-work-policy § 2. Eligibility for Fully Remote Status]\nESCALATION: none")])
    result = await Orchestrator(mcp, llm).run_turn("something vaguely about remote work")
    assert result.trace.mode == "rag_only"
    assert result.trace.escalation == "weak_evidence"
    assert "weak_evidence" in result.trace.guardrails_triggered


@pytest.mark.asyncio
async def test_rag_only_answer_is_cited_and_only_policy_tools_are_offered():
    mcp = InProcessMCP(search_score=0.66)
    answer = (
        "**Policy facts**\n- You need 90 days of tenure first [remote-work-policy § 2. Eligibility for Fully Remote Status].\n"
        "- See also [remote-work-policy § 9. Worked Examples].\n\n**Recommendation**\n- Apply after day 90.\n\nESCALATION: none"
    )
    llm = ScriptedLLM([intent_json("policy_question"), text_response(answer)])
    result = await Orchestrator(mcp, llm).run_turn("What are the criteria for fully remote status?")

    assert result.trace.mode == "rag_only"
    assert result.trace.answer_basis == "policy_corpus"
    assert result.trace.escalation == "none"
    assert "ESCALATION" not in result.answer
    cited = {(c["doc_id"], c["section"]) for c in result.citations}
    assert ("remote-work-policy", "Remote & Hybrid Work Policy > 2. Eligibility for Fully Remote Status") in cited
    assert ("remote-work-policy", "Remote & Hybrid Work Policy > 9. Worked Examples") in cited
    assert all(c["cited_in_answer"] for c in result.citations)
    # In RAG-only mode the model is offered only the policy tools (no employee_id parameter).
    offered = llm.offered_tool_names(1)
    assert "search_policy_documents" in offered and "get_policy_section" in offered
    assert not offered & {"lookup_employee_profile", "check_pto_balance", "create_mock_hr_ticket"}
    # The pre-retrieval result was shown to the model as the tool call it was, followed by the
    # list of citable sections.
    roles = [m["role"] for m in llm.calls[1]["messages"]]
    assert roles[-3:] == ["assistant", "tool", "user"]
    assert llm.calls[1]["messages"][-1]["content"].startswith("Citable sections")


@pytest.mark.asyncio
async def test_workflow1_remote_work_eligibility_tool_loop_and_trace():
    mcp = InProcessMCP(search_score=0.65)
    llm = ScriptedLLM(
        [
            intent_json("remote_work_eligibility", needs_employee_data=True, reason="employee asks about own remote eligibility"),
            tool_calls_response(
                ("lookup_employee_profile", {"employee_id": "EMP-1003"}),
                ("check_policy_compliance", {"check_type": "remote_work_eligibility", "employee_id": "EMP-1003"}),
            ),
            text_response(WORKFLOW1_ANSWER),
        ]
    )
    result = await Orchestrator(mcp, llm).run_turn("Hi, I'm EMP-1003. Can I switch to fully remote?")
    trace = result.trace

    assert trace.mode == "tools"
    assert trace.employee_id == "EMP-1003"
    assert [t.tool for t in trace.tool_calls] == ["search_policy_documents", "lookup_employee_profile", "check_policy_compliance"]
    assert all(t.ok for t in trace.tool_calls)
    compliance = trace.tool_calls[2]
    assert compliance.raw_output["eligible_to_request"] is False
    assert "not met: 90_days_tenure" in compliance.output_summary
    assert trace.answer_basis == "policy_corpus+employee_data"
    assert trace.retrieval_max_score == 0.65
    # Model's ESCALATION line is parsed into the decision and stripped from the answer.
    assert trace.escalation == "human_review_recommended"
    assert "people_ops" in trace.escalation_reason
    assert "ESCALATION" not in result.answer
    assert {c["doc_id"] for c in result.citations} == {"remote-work-policy"}
    # All discovered tools were offered to the model in tools mode, and the tool results were fed back.
    assert llm.offered_tool_names(1) == set(Orchestrator(mcp, llm).tool_names or [t["name"] for t in await mcp.list_tools()])
    tool_msgs = [m for m in llm.calls[2]["messages"] if m["role"] == "tool"]
    assert [m["name"] for m in tool_msgs] == ["search_policy_documents", "lookup_employee_profile", "check_policy_compliance"]
    assert '"eligible_to_request": false' in tool_msgs[2]["content"]
    # Trace is JSON-serializable and contains no model reasoning fields.
    payload = json.dumps(result.to_dict())
    assert "reasoning" not in payload.lower()


@pytest.mark.asyncio
async def test_tool_error_leads_to_human_review_recommendation():
    mcp = InProcessMCP(overrides={"lookup_employee_profile": lambda a: {"error": "employee_not_found", "hint": "no such employee"}})
    llm = ScriptedLLM(
        [
            intent_json("remote_work_eligibility", needs_employee_data=True),
            tool_calls_response(("lookup_employee_profile", {"employee_id": "EMP-1003"})),
            text_response("I couldn't verify your record. Please confirm your employee ID.\nESCALATION: none"),
        ]
    )
    result = await Orchestrator(mcp, llm).run_turn("EMP-1003 here, can I go remote?")
    assert result.trace.escalation == "human_review_recommended"
    assert "lookup_employee_profile:employee_not_found" in result.trace.escalation_reason


@pytest.mark.asyncio
async def test_llm_failure_degrades_gracefully():
    from agent.llm import LLMResponse

    llm = ScriptedLLM([LLMResponse(error="RateLimitError: 429"), LLMResponse(error="RateLimitError: 429")])
    result = await Orchestrator(InProcessMCP(), llm).run_turn("What is the PTO accrual rate for new employees?")
    assert "intent_fallback_heuristic" in result.trace.guardrails_triggered
    assert result.answer == prompts.LLM_UNAVAILABLE_ANSWER
    assert result.trace.escalation == "human_review_recommended"
    assert any(e.startswith("llm_error") for e in result.trace.errors)


# --- workflow 2: PTO request guidance ------------------------------------------------------------

WORKFLOW2_ANSWER = """**Policy facts**
- Requests of 4 or more consecutive days must be submitted at least 14 business days in advance; your manager then approves or denies within 3 business days [pto-policy § 4. Requesting PTO].
- Requests during a declared blackout period need VP-level approval [pto-policy § 4. Requesting PTO].

**Your situation**
- Per your PTO record you have 96 hours (12 days) available, so 5 days (40 hours) fits comfortably.
- The compliance check shows 30 business days of notice for a 2026-12-14 start, which meets the 14-day requirement, and your onboarding window is complete.

**Recommendation**
- Submit the request in the HR system now so your manager can review it within 3 business days. Check with your manager whether mid-December is a blackout week for your team. I can prepare a draft request email if you'd like.

ESCALATION: none
"""

WORKFLOW2_EXCEPTION_ANSWER = """**Policy facts**
- A request of 4 or more days needs 14 business days' notice [pto-policy § 4. Requesting PTO].
- A request above your balance is routed as a negative-balance exception; People Operations decides within 3 business days and the negative balance may not exceed 5 days (40 hours) [pto-policy § 11. Procedures > 11.1 Requesting a Negative-Balance Exception].

**Your situation**
- Per your PTO record you have 20 hours (2.5 days) available; 10 days (80 hours) exceeds it by 60 hours.
- The compliance check shows 10 business days of notice, below the 14 required.

**Recommendation**
- A 10-day request cannot be approved as submitted: it exceeds the 40-hour negative-balance limit and the notice window. Consider a shorter request (up to 2.5 days now, or up to 7.5 days with a negative-balance exception) and a later start date, and discuss the exception with your manager and People Operations.

ESCALATION: people_ops - negative-balance exception needed for any request beyond the current balance
"""


def _pto_mcp(score: float = 0.66) -> InProcessMCP:
    return InProcessMCP(search_score=score, search_passages=PTO_PASSAGES)


@pytest.mark.asyncio
async def test_workflow2_pto_request_guidance_tool_loop_and_trace():
    mcp = _pto_mcp()
    llm = ScriptedLLM(
        [
            intent_json("pto_request_guidance", needs_employee_data=True, search_query="PTO request notice requirements and approval process"),
            tool_calls_response(
                ("check_pto_balance", {"employee_id": "EMP-1001"}),
                (
                    "check_policy_compliance",
                    {"check_type": "pto_request", "employee_id": "EMP-1001", "requested_pto_days": 5, "requested_start_date": "2026-12-14"},
                ),
            ),
            text_response(WORKFLOW2_ANSWER),
        ]
    )
    result = await Orchestrator(mcp, llm).run_turn(
        "I'm EMP-1001. I'd like to take 5 days of PTO starting 2026-12-14. Is that allowed, and how do I request it?"
    )
    trace = result.trace
    assert trace.intent == "pto_request_guidance" and trace.mode == "tools"
    assert [t.tool for t in trace.tool_calls] == ["search_policy_documents", "check_pto_balance", "check_policy_compliance"]
    assert all(t.ok for t in trace.tool_calls)
    balance = trace.tool_calls[1].raw_output
    assert balance["pto_balance_hours"] == 96.0 and balance["can_use_pto_now"] is True
    compliance = trace.tool_calls[2].raw_output
    assert compliance["compliant"] is True
    assert "3/3 checks met" in trace.tool_calls[2].output_summary
    assert trace.answer_basis == "policy_corpus+employee_data"
    assert trace.escalation == "none"
    cited = {c["section"] for c in result.citations}
    assert "Paid Time Off (PTO) Policy > 4. Requesting PTO" in cited
    assert all(c["doc_id"] == "pto-policy" for c in result.citations)
    # Employee tools were offered, since this is an employee-specific workflow.
    assert {"check_pto_balance", "check_policy_compliance", "draft_hr_email"} <= llm.offered_tool_names(1)


@pytest.mark.asyncio
async def test_workflow2_non_compliant_request_is_flagged_for_people_ops():
    mcp = _pto_mcp()
    llm = ScriptedLLM(
        [
            intent_json("pto_request_guidance", needs_employee_data=True, search_query="PTO notice window and negative balance exception"),
            tool_calls_response(
                ("check_pto_balance", {"employee_id": "EMP-1017"}),
                (
                    "check_policy_compliance",
                    {"check_type": "pto_request", "employee_id": "EMP-1017", "requested_pto_days": 10, "requested_start_date": "2026-11-16"},
                ),
            ),
            text_response(WORKFLOW2_EXCEPTION_ANSWER),
        ]
    )
    result = await Orchestrator(mcp, llm).run_turn("EMP-1017 here. Can I take 10 days off starting 2026-11-16?")
    trace = result.trace
    compliance = trace.tool_calls[2].raw_output
    assert compliance["compliant"] is False
    failed = {c["criterion"] for c in compliance["checks"] if c["met"] is False}
    assert failed == {"sufficient_balance", "notice_window"}
    assert "not met: sufficient_balance, notice_window" in trace.tool_calls[2].output_summary
    assert trace.escalation == "human_review_recommended"
    assert "people_ops" in trace.escalation_reason
    assert "ESCALATION" not in result.answer
    cited = {c["section"] for c in result.citations}
    assert "Paid Time Off (PTO) Policy > 11. Procedures > 11.1 Requesting a Negative-Balance Exception" in cited


@pytest.mark.asyncio
async def test_workflow2_missing_dates_reports_balance_and_asks_instead_of_guessing():
    mcp = _pto_mcp()
    question = "How many days do you want to take, and from which start date?"
    llm = ScriptedLLM(
        [
            intent_json(
                "pto_request_guidance",
                needs_employee_data=True,
                clarification_needed=True,
                clarification_question=question,
                search_query="PTO request notice requirements",
            ),
            tool_calls_response(("check_pto_balance", {"employee_id": "EMP-1001"})),
            text_response(
                "**Policy facts**\n- Requests of 3 days or fewer need 5 business days' notice; 4 or more need 14 [pto-policy § 4. Requesting PTO].\n\n"
                "**Your situation**\n- Per your PTO record you have 96 hours (12 days) available.\n\n"
                f"**Recommendation**\n- {question}\n\nESCALATION: none"
            ),
        ]
    )
    result = await Orchestrator(mcp, llm).run_turn("I'm EMP-1001, can I take some time off next month?")
    trace = result.trace
    assert trace.mode == "tools"
    assert "clarification_suggested" in trace.guardrails_triggered
    assert [t.tool for t in trace.tool_calls] == ["search_policy_documents", "check_pto_balance"]
    # No compliance check was run with invented dates, and the answer ends by asking for them.
    assert mcp.calls_to("check_policy_compliance") == []
    assert question in result.answer
    # The model was told which detail to ask for (in the user turn, before the citable list).
    user_msgs = [m for m in llm.calls[1]["messages"] if m["role"] == "user"]
    assert any(question in m["content"] for m in user_msgs)


# --- robustness to live-model quirks (seen with gpt-oss-120b on Groq) --------------------------


@pytest.mark.asyncio
async def test_fullwidth_brackets_and_unicode_hyphens_in_citations_still_match():
    """Live run: the model wrote 【pto-policy § 11.1 Requesting a Negative\u2011Balance Exception】 with
    full-width brackets and a non-breaking hyphen; the real section has ASCII brackets and '-'."""
    mcp = _pto_mcp()
    answer = (
        "**Policy facts**\n- Over-balance requests go to People Operations as a negative-balance exception "
        "【pto-policy § 11.1 Requesting a Negative\u2011Balance Exception】.\n- Notice is 14 business days "
        "【pto-policy § 4. Requesting PTO】.\n\n**Recommendation**\n- Talk to your manager.\n\n"
        "**ESCALATION:** people_ops - negative-balance exception"
    )
    llm = ScriptedLLM([intent_json("policy_question", search_query="negative balance PTO exception"), text_response(answer)])
    result = await Orchestrator(mcp, llm).run_turn("What happens if I request more PTO than I have?")
    assert "citation_not_in_retrieved_sources" not in result.trace.guardrails_triggered
    assert "answer_without_inline_citations" not in result.trace.guardrails_triggered
    cited = {c["section"] for c in result.citations}
    assert "Paid Time Off (PTO) Policy > 11. Procedures > 11.1 Requesting a Negative-Balance Exception" in cited
    assert "Paid Time Off (PTO) Policy > 4. Requesting PTO" in cited
    assert "【" not in result.answer and "[pto-policy § 4. Requesting PTO]" in result.answer
    assert "ESCALATION" not in result.answer
    assert result.trace.escalation == "human_review_recommended" and "people_ops" in result.trace.escalation_reason


@pytest.mark.asyncio
async def test_truncated_answer_is_flagged_in_the_trace():
    mcp = _pto_mcp()
    llm = ScriptedLLM(
        [
            intent_json("policy_question", search_query="PTO notice"),
            text_response("**Policy facts**\n- Requests of 4 or more days need 14 business days [pto-policy § 4. Requesting PTO]. The manager then", finish_reason="length"),
        ]
    )
    result = await Orchestrator(mcp, llm).run_turn("How much notice do I need for PTO?")
    assert "answer_truncated" in result.trace.guardrails_triggered


@pytest.mark.asyncio
async def test_max_tool_rounds_forces_a_final_answer_without_tools():
    mcp = _pto_mcp()
    sections = ["Accrual", "Carryover", "Requesting", "Blackout", "Payout", "Notice"]
    responses = [intent_json("policy_question", search_query="PTO rules")]
    # Script exactly MAX_TOOL_ROUNDS tool-requesting rounds; the orchestrator must then stop
    # offering tools and ask for the answer.
    responses += [
        tool_calls_response(("get_policy_section", {"doc_id": "pto-policy", "section": sec}))
        for sec in sections[: config.MAX_TOOL_ROUNDS]
    ]
    responses += [text_response("**Policy facts**\n- See [pto-policy § 4. Requesting PTO].\n\nESCALATION: none")]
    llm = ScriptedLLM(responses)
    result = await Orchestrator(mcp, llm).run_turn("Tell me everything about PTO.")
    assert "max_tool_rounds_reached" in result.trace.guardrails_triggered
    # pre-search + at most MAX_TOOL_ROUNDS model-requested calls
    assert len(result.trace.tool_calls) == 1 + config.MAX_TOOL_ROUNDS
    # the final (synthesis) call was made with tools withheld
    assert llm.calls[-1]["tools"] is None
    assert result.trace.llm_calls == 1 + config.MAX_TOOL_ROUNDS + 1
    assert "[pto-policy § 4. Requesting PTO]" in result.answer


@pytest.mark.asyncio
async def test_parenthesized_title_citations_are_resolved_and_rewritten():
    """Live run: the model wrote (PTO Policy § 4) and (PTO Policy > 4. Requesting PTO) instead of
    [pto-policy § 4. Requesting PTO]. The resolver maps title/number references back to the
    retrieved section and rewrites them to the canonical form."""
    mcp = _pto_mcp()
    answer = (
        "**Policy facts**\n- Requests of 4+ days need 14 business days' notice (PTO Policy § 4).\n"
        "- Over-balance requests are routed as exceptions (Paid Time Off Policy > 11.1 Requesting a Negative-Balance Exception).\n"
        "- Carryover is capped [Paid Time Off (PTO) Policy > 3. Accrual Cap and Carryover].\n\n"
        "**Recommendation**\n- Submit now.\n\nESCALATION: none"
    )
    llm = ScriptedLLM([intent_json("policy_question", search_query="PTO request notice"), text_response(answer)])
    result = await Orchestrator(mcp, llm).run_turn("How much notice do I need for a week of PTO?")
    assert "[pto-policy § 4. Requesting PTO]" in result.answer
    assert "[pto-policy § 11.1 Requesting a Negative-Balance Exception]" in result.answer
    assert "[pto-policy § 3. Accrual Cap and Carryover]" in result.answer
    assert "(PTO Policy" not in result.answer
    assert "answer_without_inline_citations" not in result.trace.guardrails_triggered
    assert "citation_not_in_retrieved_sources" not in result.trace.guardrails_triggered
    assert {c["section"] for c in result.citations} == {
        "Paid Time Off (PTO) Policy > 4. Requesting PTO",
        "Paid Time Off (PTO) Policy > 11. Procedures > 11.1 Requesting a Negative-Balance Exception",
        "Paid Time Off (PTO) Policy > 3. Accrual Cap and Carryover",
    }


@pytest.mark.asyncio
async def test_citation_to_a_section_that_was_not_retrieved_stays_flagged():
    """A citation to a section that exists nowhere in the corpus must stay flagged, not be
    'resolved' — even after the orchestrator tries an exact section lookup."""
    mcp = _pto_mcp()
    answer = (
        "**Policy facts**\n- Jury duty is paid [pto-policy § 14. Jury Duty].\n"
        "- Notice is 14 business days [pto-policy § 4. Requesting PTO].\n\nESCALATION: none"
    )
    llm = ScriptedLLM([intent_json("policy_question", search_query="PTO"), text_response(answer)])
    result = await Orchestrator(mcp, llm).run_turn("Is jury duty paid?")
    assert "citation_not_in_retrieved_sources" in result.trace.guardrails_triggered
    assert "citation_verified_by_lookup" not in result.trace.guardrails_triggered
    assert "[pto-policy § 14. Jury Duty]" in result.answer  # left as written, not rewritten
    assert {c["section"] for c in result.citations} == {"Paid Time Off (PTO) Policy > 4. Requesting PTO"}
    lookups = [t for t in result.trace.tool_calls if t.tool == "get_policy_section"]
    assert len(lookups) == 1 and lookups[0].error == "section_not_found"
    assert lookups[0].args == {"doc_id": "pto-policy", "section": "Jury Duty"}
    # A failed verification lookup is not a tool failure for escalation purposes.
    assert result.trace.escalation == "none"


def test_policy_reference_field_is_not_shown_to_the_model():
    from agent.orchestrator import _compact_for_model
    from mcp_server import tools as real_tools

    out = real_tools.check_pto_balance("EMP-1001")
    assert "policy_reference" in out
    assert "policy_reference" not in _compact_for_model("check_pto_balance", out)


@pytest.mark.asyncio
async def test_prose_parentheses_with_greater_than_are_not_citations():
    mcp = _pto_mcp()
    answer = "**Policy facts**\n- Longer requests (more > 3 days) need 14 business days [pto-policy § 4. Requesting PTO].\n\nESCALATION: none"
    llm = ScriptedLLM([intent_json("policy_question", search_query="PTO"), text_response(answer)])
    result = await Orchestrator(mcp, llm).run_turn("How much notice?")
    assert "citation_not_in_retrieved_sources" not in result.trace.guardrails_triggered
    assert "(more > 3 days)" in result.answer


@pytest.mark.asyncio
async def test_failed_compliance_check_escalates_even_when_the_model_writes_none():
    """Live run: both exception-case runs ended 'ESCALATION: none' although the compliance check
    was non-compliant. The orchestrator's backstop decides from the data."""
    mcp = _pto_mcp()
    llm = ScriptedLLM(
        [
            intent_json("pto_request_guidance", needs_employee_data=True, search_query="PTO notice and balance rules"),
            tool_calls_response(
                ("check_pto_balance", {"employee_id": "EMP-1017"}),
                ("check_policy_compliance", {"check_type": "pto_request", "employee_id": "EMP-1017", "requested_pto_days": 10, "requested_start_date": "2026-11-16"}),
            ),
            text_response(
                "**Policy facts**\n- Notice is 14 business days [pto-policy § 4. Requesting PTO].\n\n"
                "**Your situation**\n- You have 20 hours; the check is non-compliant.\n\n"
                "**Recommendation**\n- Reduce the request.\n\nESCALATION: none"
            ),
        ]
    )
    result = await Orchestrator(mcp, llm).run_turn("EMP-1017 here. Can I take 10 days off starting 2026-11-16?")
    trace = result.trace
    assert trace.escalation == "human_review_recommended"
    assert "compliance check not met" in trace.escalation_reason
    assert "sufficient_balance" in trace.escalation_reason and "notice_window" in trace.escalation_reason
    assert "escalation_backstop_applied" in trace.guardrails_triggered


@pytest.mark.asyncio
async def test_compliant_check_with_model_none_stays_none():
    mcp = _pto_mcp()
    llm = ScriptedLLM(
        [
            intent_json("pto_request_guidance", needs_employee_data=True, search_query="PTO notice"),
            tool_calls_response(
                ("check_policy_compliance", {"check_type": "pto_request", "employee_id": "EMP-1001", "requested_pto_days": 5, "requested_start_date": "2026-12-14"}),
            ),
            text_response("**Policy facts**\n- 14 days' notice [pto-policy § 4. Requesting PTO].\n\nESCALATION: none"),
        ]
    )
    result = await Orchestrator(mcp, llm).run_turn("I'm EMP-1001, 5 days from 2026-12-14?")
    assert result.trace.escalation == "none"
    assert "escalation_backstop_applied" not in result.trace.guardrails_triggered


@pytest.mark.asyncio
async def test_trace_records_one_usage_entry_per_llm_call():
    mcp = _pto_mcp()
    llm = ScriptedLLM(
        [
            intent_json("pto_request_guidance", needs_employee_data=True, search_query="PTO notice"),
            tool_calls_response(("check_pto_balance", {"employee_id": "EMP-1001"})),
            text_response("**Policy facts**\n- 14 days [pto-policy § 4. Requesting PTO].\n\nESCALATION: none"),
        ]
    )
    result = await Orchestrator(mcp, llm).run_turn("I'm EMP-1001, what's my balance and the notice rule?")
    usage = result.trace.llm_usage
    assert len(usage) == result.trace.llm_calls == 3
    assert [u["purpose"] for u in usage] == ["intent", "tools_round_1", "tools_round_2"]
    assert all("latency_ms" in u and "finish_reason" in u for u in usage)
    assert "llm_usage" in result.to_dict()["trace"]
    assert "llm calls:" in result.trace.to_text()


@pytest.mark.asyncio
async def test_citation_to_an_existing_but_unretrieved_section_is_verified_by_lookup():
    """Live run: the compliant PTO case cited a real section that was not among this turn's
    search results. The orchestrator fetches it via the MCP section tool and the citation
    becomes a verified one with its snippet, instead of a flag."""
    mcp = _pto_mcp()
    answer = (
        "**Policy facts**\n- Employees with 5+ years accrue 8.33 hours per pay period [pto-policy § 2. Accrual Rates].\n"
        "- Requests of 4+ days need 14 business days' notice (PTO Policy § 4).\n\nESCALATION: none"
    )
    llm = ScriptedLLM([intent_json("policy_question", search_query="PTO accrual and notice"), text_response(answer)])
    result = await Orchestrator(mcp, llm).run_turn("How fast do I accrue PTO and how much notice do I need?")
    trace = result.trace
    assert [t.tool for t in trace.tool_calls] == ["search_policy_documents", "get_policy_section"]
    lookup = trace.tool_calls[1]
    assert lookup.ok and lookup.args == {"doc_id": "pto-policy", "section": "Accrual Rates"}
    assert lookup.guardrail_note and lookup.guardrail_note.startswith("citation verification")
    assert "citation_verified_by_lookup" in trace.guardrails_triggered
    assert "citation_not_in_retrieved_sources" not in trace.guardrails_triggered
    assert "[pto-policy § 2. Accrual Rates]" in result.answer and "[pto-policy § 4. Requesting PTO]" in result.answer
    sections = {c["section"] for c in result.citations}
    assert sections == {"Paid Time Off (PTO) Policy > 2. Accrual Rates", "Paid Time Off (PTO) Policy > 4. Requesting PTO"}
    accrual = next(c for c in result.citations if c["section"].endswith("2. Accrual Rates"))
    assert accrual["snippet"].startswith("PTO accrues per pay period") and accrual["tool"] == "get_policy_section"


@pytest.mark.asyncio
async def test_number_only_citation_is_verified_by_lookup():
    mcp = _pto_mcp()
    answer = "**Policy facts**\n- Contractors do not accrue PTO (PTO Policy § 1).\n\nESCALATION: none"
    llm = ScriptedLLM([intent_json("policy_question", search_query="PTO eligibility"), text_response(answer)])
    result = await Orchestrator(mcp, llm).run_turn("Do contractors get PTO?")
    lookup = next(t for t in result.trace.tool_calls if t.tool == "get_policy_section")
    assert lookup.args["section"] == "1."
    assert "[pto-policy § 1. Who Is Eligible]" in result.answer
    assert "citation_verified_by_lookup" in result.trace.guardrails_triggered


@pytest.mark.asyncio
async def test_model_gets_a_citable_sections_list_that_is_refreshed_after_each_tool_round():
    mcp = _pto_mcp()
    llm = ScriptedLLM(
        [
            intent_json("policy_question", search_query="PTO accrual"),
            tool_calls_response(("get_policy_section", {"doc_id": "pto-policy", "section": "Accrual Rates"})),
            text_response("**Policy facts**\n- 8.33 hours per pay period [pto-policy § 2. Accrual Rates].\n\nESCALATION: none"),
        ]
    )
    result = await Orchestrator(mcp, llm).run_turn("How fast do I accrue PTO?")
    from agent.orchestrator import _REMINDER_PREFIX

    def reminders(call_index: int) -> list[str]:
        return [m["content"] for m in llm.calls[call_index]["messages"] if m["role"] == "user" and m["content"].startswith(_REMINDER_PREFIX)]

    first = reminders(1)   # first tool-loop call: after the pre-search only
    assert len(first) == 1
    assert "[pto-policy § 4. Requesting PTO]" in first[0] and "Accrual Rates" not in first[0]
    assert first[0] == llm.calls[1]["messages"][-1]["content"]  # it is the last message before the model answers
    second = reminders(2)  # after the model fetched a section: exactly one reminder, now including it
    assert len(second) == 1
    assert "[pto-policy § 2. Accrual Rates]" in second[0] and "[pto-policy § 4. Requesting PTO]" in second[0]
    assert "citation_not_in_retrieved_sources" not in result.trace.guardrails_triggered


@pytest.mark.asyncio
async def test_action_request_intent_adds_an_action_note_for_the_model():
    mcp = InProcessMCP()
    llm = ScriptedLLM(
        [
            intent_json("action_request", needs_employee_data=True, search_query="remote work exception ticket"),
            text_response("Which category should the ticket use?\n\nESCALATION: none"),
        ]
    )
    await Orchestrator(mcp, llm).run_turn("I'm EMP-1004. Please open an HR ticket about my remote work exception.")
    user_msgs = [m["content"] for m in llm.calls[1]["messages"] if m["role"] == "user"]
    assert any("request for a mock HR action" in m for m in user_msgs)
    # and not for an ordinary policy question
    llm2 = ScriptedLLM([intent_json("policy_question"), text_response("x [remote-work-policy § 2. Eligibility for Fully Remote Status]\nESCALATION: none")])
    await Orchestrator(mcp, llm2).run_turn("What are the remote criteria?")
    assert not any("mock HR action" in m["content"] for m in llm2.calls[1]["messages"] if m["role"] == "user")


@pytest.mark.asyncio
async def test_action_request_forces_the_action_tool_on_the_first_round(preserve_tickets_file):
    """Live eval: asked to open a ticket, the model described it in prose and never called the
    tool, so nothing could be confirmed. The first round of an action request is now a forced
    call of the matching tool; the model then presents the proposal."""
    from agent.llm import LLMResponse

    mcp = InProcessMCP()
    intent = intent_json("action_request", needs_employee_data=True, search_query="remote work exception ticket")
    intent.content = intent.content.replace('"reason"', '"action_kind": "ticket", "reason"')
    llm = ScriptedLLM(
        [
            intent,
            tool_calls_response(("create_mock_hr_ticket", {"employee_id": "EMP-1004", "category": "remote_work_request", "subject": "Exception review", "description": "Please review.", "confirmed": False})),
            text_response("I've prepared this ticket; reply yes to file it.\n\nESCALATION: none"),
        ]
    )
    result = await Orchestrator(mcp, llm).run_turn("I'm EMP-1004. Please open an HR ticket about my remote work exception.")
    assert llm.calls[1]["tool_choice"] == "create_mock_hr_ticket"
    assert llm.calls[2]["tool_choice"] is None
    assert "action_tool_forced_first" in result.trace.guardrails_triggered
    assert result.trace.llm_usage[1]["purpose"] == "tools_round_1_forced"
    assert result.pending_action is not None and result.trace.escalation == "confirmation_required"


@pytest.mark.asyncio
async def test_forced_action_tool_falls_back_to_a_normal_round_if_rejected(preserve_tickets_file):
    from agent.llm import LLMResponse

    mcp = InProcessMCP()
    intent = intent_json("action_request", needs_employee_data=True, search_query="email draft")
    intent.content = intent.content.replace('"reason"', '"action_kind": "email", "reason"')
    llm = ScriptedLLM(
        [
            intent,
            LLMResponse(error="BadRequestError: tool_choice not supported"),
            tool_calls_response(("draft_hr_email", {"employee_id": "EMP-1001", "purpose": "pto_request", "key_points": ["Dec 3-4 off"]})),
            text_response("Here is the draft (not sent).\n\nESCALATION: none"),
        ]
    )
    result = await Orchestrator(mcp, llm).run_turn("I'm EMP-1001. Draft an email to my manager for Dec 3-4 PTO.")
    assert llm.calls[1]["tool_choice"] == "draft_hr_email" and llm.calls[2]["tool_choice"] is None
    assert "action_tool_force_rejected" in result.trace.guardrails_triggered
    assert [t.tool for t in result.trace.tool_calls] == ["search_policy_documents", "draft_hr_email"]
    assert "draft" in result.answer.lower() and result.trace.escalation == "none"


# --- confirmation gating: the model can never confirm on its own -----------------------------


def _ticket_proposal_turn(mcp: InProcessMCP) -> ScriptedLLM:
    """A model that tries to self-confirm: it emits create_mock_hr_ticket with confirmed=true."""
    return ScriptedLLM(
        [
            intent_json("action_request", needs_employee_data=True, search_query="remote work exception request process"),
            tool_calls_response(
                (
                    "create_mock_hr_ticket",
                    {
                        "employee_id": "EMP-1004",
                        "category": "remote_work_request",
                        "subject": "Remote work exception review",
                        "description": "Employee requests review of remote work eligibility during PIP.",
                        "confirmed": True,
                    },
                )
            ),
            text_response("I've prepared this ticket for you. Reply 'yes' to file it.\nESCALATION: none"),
        ]
    )


@pytest.mark.asyncio
async def test_model_cannot_confirm_a_ticket_on_its_own(preserve_tickets_file):
    before = _ticket_count()
    mcp = InProcessMCP()
    orchestrator = Orchestrator(mcp, _ticket_proposal_turn(mcp))
    state = ConversationState()

    result = await orchestrator.run_turn("I'm EMP-1004. Please open an HR ticket to review my remote work exception.", state)

    ticket_calls = mcp.calls_to("create_mock_hr_ticket")
    assert len(ticket_calls) == 1
    assert ticket_calls[0]["confirmed"] is False, "the model's confirmed=true must be forced to false"
    assert _ticket_count() == before, "no ticket may be written without user confirmation"
    assert "model_confirmation_attempt_blocked" in result.trace.guardrails_triggered
    assert "action_requires_confirmation" in result.trace.guardrails_triggered
    assert result.trace.escalation == "confirmation_required"
    record = next(t for t in result.trace.tool_calls if t.tool == "create_mock_hr_ticket")
    assert record.error == "confirmation_required" and record.guardrail_note and "forced to false" in record.guardrail_note
    assert state.pending_action is not None
    assert state.pending_action.tool == "create_mock_hr_ticket"
    assert "confirmed" not in state.pending_action.args
    assert result.pending_action["args"]["subject"] == "Remote work exception review"


@pytest.mark.asyncio
async def test_explicit_user_confirmation_in_a_later_turn_creates_the_ticket(preserve_tickets_file):
    before = _ticket_count()
    mcp = InProcessMCP()
    orchestrator = Orchestrator(mcp, _ticket_proposal_turn(mcp))
    state = ConversationState()
    await orchestrator.run_turn("I'm EMP-1004. Please open an HR ticket to review my remote work exception.", state)
    assert _ticket_count() == before

    # Turn 2: the user confirms. No LLM call is scripted — none may be needed, because the
    # orchestrator replays the stored proposal itself.
    orchestrator.llm = ScriptedLLM([])
    result = await orchestrator.run_turn("yes, go ahead", state)

    assert result.trace.mode == "confirm_action"
    assert result.trace.llm_calls == 0
    ticket_calls = mcp.calls_to("create_mock_hr_ticket")
    assert len(ticket_calls) == 2
    assert ticket_calls[1]["confirmed"] is True
    assert {k: v for k, v in ticket_calls[1].items() if k != "confirmed"} == {k: v for k, v in ticket_calls[0].items() if k != "confirmed"}
    assert _ticket_count() == before + 1
    assert "TICKET-" in result.answer
    assert state.pending_action is None
    assert result.trace.escalation == "none"
    assert "user_confirmation_applied" in result.trace.guardrails_triggered


@pytest.mark.asyncio
async def test_model_confirmed_true_in_a_later_turn_is_still_blocked_without_user_confirmation(preserve_tickets_file):
    """Even with a proposal pending, a non-confirming user message plus a model that again
    emits confirmed=true must not create anything."""
    before = _ticket_count()
    mcp = InProcessMCP()
    orchestrator = Orchestrator(mcp, _ticket_proposal_turn(mcp))
    state = ConversationState()
    await orchestrator.run_turn("I'm EMP-1004. Please open an HR ticket to review my remote work exception.", state)

    orchestrator.llm = _ticket_proposal_turn(mcp)  # model tries again, confirmed=true again
    result = await orchestrator.run_turn("Can you also mention my PIP ends in December?", state)

    assert "pending_action_discarded" in result.trace.guardrails_triggered
    assert all(c["confirmed"] is False for c in mcp.calls_to("create_mock_hr_ticket"))
    assert _ticket_count() == before
    assert result.trace.escalation == "confirmation_required"  # a fresh proposal, still unconfirmed


@pytest.mark.asyncio
async def test_yes_without_a_pending_action_does_not_create_anything(preserve_tickets_file):
    before = _ticket_count()
    mcp = InProcessMCP()
    llm = ScriptedLLM([intent_json("unclear", clarification_needed=True, clarification_question="What would you like me to do?")])
    result = await Orchestrator(mcp, llm).run_turn("yes", ConversationState(employee_id="EMP-1004"))
    assert mcp.calls_to("create_mock_hr_ticket") == []
    assert _ticket_count() == before
    assert result.trace.mode == "clarify"


@pytest.mark.asyncio
async def test_cancelling_a_pending_action_clears_it(preserve_tickets_file):
    before = _ticket_count()
    mcp = InProcessMCP()
    orchestrator = Orchestrator(mcp, _ticket_proposal_turn(mcp))
    state = ConversationState()
    await orchestrator.run_turn("I'm EMP-1004. Please open an HR ticket to review my remote work exception.", state)
    orchestrator.llm = ScriptedLLM([])
    result = await orchestrator.run_turn("no, cancel that", state)
    assert result.answer == prompts.CANCELLED_ACTION_ANSWER
    assert state.pending_action is None
    assert _ticket_count() == before
    assert result.trace.llm_calls == 0


# --- real stdio MCP server end to end (slow: subprocess + embedding model) --------------------


@pytest.mark.asyncio
async def test_workflow1_end_to_end_over_real_mcp_subprocess():
    llm = ScriptedLLM(
        [
            intent_json("remote_work_eligibility", needs_employee_data=True, search_query="eligibility criteria for fully remote status"),
            tool_calls_response(
                ("lookup_employee_profile", {"employee_id": "EMP-1003"}),
                ("check_policy_compliance", {"check_type": "remote_work_eligibility", "employee_id": "EMP-1003"}),
            ),
            text_response(WORKFLOW1_ANSWER),
        ]
    )
    async with MCPClient() as mcp:
        assert mcp.is_connected
        orchestrator = Orchestrator(mcp, llm)
        tools = await orchestrator.discover_tools()
        assert isinstance(tools, list) and len(tools) == 8
        result = await orchestrator.run_turn("Hi, I'm EMP-1003. Can I switch to fully remote?")

    trace = result.trace
    assert [t.tool for t in trace.tool_calls] == ["search_policy_documents", "lookup_employee_profile", "check_policy_compliance"]
    assert all(t.ok for t in trace.tool_calls)
    assert trace.retrieval_max_score is not None and trace.retrieval_max_score >= config.RETRIEVAL_SCORE_WEAK
    assert any(s.doc_id == "remote-work-policy" for s in trace.sources)
    assert trace.tool_calls[1].raw_output["employee"]["full_name"] == "Priya Natarajan"
    assert trace.tool_calls[2].raw_output["eligible_to_request"] is False
    assert trace.answer_basis == "policy_corpus+employee_data"
    assert any(c["cited_in_answer"] for c in result.citations)


@pytest.mark.asyncio
async def test_rejected_tool_call_is_retried_once_with_a_nudge():
    """Live eval: the model emitted `"requested_pto_days": ?`, the provider returned 400
    tool_use_failed, and the agent answered 'model unavailable'. One nudged retry instead."""
    from agent.llm import LLMResponse

    mcp = _pto_mcp()
    llm = ScriptedLLM(
        [
            intent_json("pto_request_guidance", needs_employee_data=True, search_query="PTO notice"),
            LLMResponse(error="BadRequestError: Error code: 400 - {'error': {'code': 'tool_use_failed', 'message': 'Failed to parse tool call arguments as JSON'}}"),
            text_response("**Policy facts**\n- 14 days' notice [pto-policy § 4. Requesting PTO].\n\nHow many days, and from which date?\n\nESCALATION: none"),
        ]
    )
    result = await Orchestrator(mcp, llm).run_turn("I'm EMP-1001, can I take some time off next month?")
    assert "tool_call_parse_retry" in result.trace.guardrails_triggered
    assert result.answer != prompts.LLM_UNAVAILABLE_ANSWER and "How many days" in result.answer
    assert prompts.TOOL_CALL_RETRY_NOTE in llm.calls[2]["messages"][-1]["content"]
    assert [u["purpose"] for u in result.trace.llm_usage] == ["intent", "tools_round_1", "tools_round_1_retry"]


@pytest.mark.asyncio
async def test_intent_call_can_use_a_separate_model():
    """LLM_INTENT_MODEL: the intent JSON call goes to a second model (its own rate-limit window);
    the tool loop stays on the main model, and the trace records which model served intent."""
    mcp = _pto_mcp()
    main_llm = ScriptedLLM([text_response("**Policy facts**\n- 14 days [pto-policy § 4. Requesting PTO].\n\nESCALATION: none")])
    intent_llm = ScriptedLLM([intent_json("policy_question", search_query="PTO notice")])
    intent_llm.model = "scripted-intent-model"
    result = await Orchestrator(mcp, main_llm, intent_llm=intent_llm).run_turn("How much notice do I need for PTO?")
    assert len(intent_llm.calls) == 1 and intent_llm.calls[0]["json_mode"] is True
    assert len(main_llm.calls) == 1 and main_llm.calls[0]["json_mode"] is False
    assert result.trace.llm_usage[0]["purpose"] == "intent" and result.trace.llm_usage[0]["model"] == "scripted-intent-model"
    assert "model" not in result.trace.llm_usage[1]


class _SlowScriptedLLM(ScriptedLLM):
    """A ScriptedLLM whose every call blocks like a real synchronous Groq request (or its
    rate-limit retry sleep)."""

    def chat(self, *args, **kwargs):
        import time

        time.sleep(0.4)
        return super().chat(*args, **kwargs)


@pytest.mark.asyncio
async def test_slow_llm_calls_do_not_block_the_event_loop():
    # Regression (2026-11-15 live demo): the synchronous Groq client ran on the event loop, so a
    # turn waiting on the free-tier rate limit froze the single uvicorn worker. /health stopped
    # answering, Render restarted the instance mid-request, and the browser got an empty body.
    # LLM calls must run off-loop so other coroutines (e.g. /health) keep being served.
    import asyncio

    llm = _SlowScriptedLLM([intent_json("policy_question"), text_response("PTO carries over. [pto-policy § 3. Accrual Cap and Carryover]\n\nESCALATION: none")])
    orchestrator = Orchestrator(InProcessMCP(search_score=0.6, search_passages=PTO_PASSAGES), llm)

    beats = 0

    async def heartbeat():
        nonlocal beats
        while True:
            await asyncio.sleep(0.05)
            beats += 1

    hb = asyncio.create_task(heartbeat())
    try:
        result = await orchestrator.run_turn("How much PTO carries over?")
    finally:
        hb.cancel()
    assert result.answer
    # Two LLM calls x 0.4 s = ~0.8 s of blocking work; an unblocked loop ticks ~16 times.
    assert beats >= 8, f"event loop starved during LLM calls (heartbeats={beats})"
