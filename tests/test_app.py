"""Web app tests.

Fast tests use the in-process MCP double and a scripted model. The last test is the
"app starts" smoke test CLAUDE.md's CI requirement asks for: it boots the real app lifespan,
which launches the real MCP server subprocess, and checks /health reports the discovered tools.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from agent import prompts
from app.main import SessionStore, create_app
from tests.agent_fakes import InProcessMCP, ScriptedLLM, intent_json, text_response, tool_calls_response


class InProcessMCPContext(InProcessMCP):
    """InProcessMCP with the async-context-manager surface the app's lifespan expects."""

    is_connected = True

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None


def _client(llm: ScriptedLLM, mcp: InProcessMCP | None = None) -> TestClient:
    mcp = mcp or InProcessMCPContext()
    app = create_app(llm=llm, mcp_factory=lambda: mcp, warmup=False)
    return TestClient(app)


def test_health_reports_mcp_tools_index_and_llm():
    with _client(ScriptedLLM([])) as client:
        r = client.get("/health")
        assert r.status_code == 200
        body = r.json()
        assert body["mcp"]["connected"] is True
        assert "search_policy_documents" in body["mcp"]["tools"] and len(body["mcp"]["tools"]) == 8
        assert body["mcp"]["transport"] == "stdio"
        assert set(body["index"]) == {"exists", "path", "warm"}
        assert "model" in body["llm"] and "configured" in body["llm"]
        assert body["status"] in ("ok", "degraded")


def test_health_is_503_when_mcp_is_down():
    with _client(ScriptedLLM([]), mcp=InProcessMCPContext(unavailable=True)) as client:
        r = client.get("/health")
        assert r.status_code == 503
        assert r.json()["mcp"]["connected"] is False


def test_index_page_and_demos_are_served():
    with _client(ScriptedLLM([])) as client:
        assert client.get("/").status_code == 200 and "Northwind Labs HR Assistant" in client.get("/").text
        assert client.get("/static/app.js").status_code == 200
        demos = client.get("/api/demos").json()["demos"]
        assert {d["name"] for d in demos} >= {"remote-work", "pto-request", "pto-request-exception", "guardrails"}


def test_chat_returns_answer_citations_and_trace():
    llm = ScriptedLLM(
        [
            intent_json("remote_work_eligibility", needs_employee_data=True),
            tool_calls_response(
                ("lookup_employee_profile", {"employee_id": "EMP-1003"}),
                ("check_policy_compliance", {"check_type": "remote_work_eligibility", "employee_id": "EMP-1003"}),
            ),
            text_response(
                "**Policy facts**\n- 90 days of tenure are required [remote-work-policy § 2. Eligibility for Fully Remote Status].\n\n"
                "**Your situation**\n- Per your record you have 49 days.\n\n**Recommendation**\n- Reapply after day 90.\n\nESCALATION: none"
            ),
        ]
    )
    with _client(llm) as client:
        r = client.post("/chat", json={"message": "I'm EMP-1003, can I go fully remote?"})
        assert r.status_code == 200
        body = r.json()
        assert body["session_id"]
        assert "[remote-work-policy § 2. Eligibility for Fully Remote Status]" in body["answer"]
        assert body["citations"][0]["doc_id"] == "remote-work-policy" and body["citations"][0]["snippet"]
        trace = body["trace"]
        assert [t["tool"] for t in trace["tool_calls"]] == ["search_policy_documents", "lookup_employee_profile", "check_policy_compliance"]
        assert trace["answer_basis"] == "policy_corpus+employee_data"
        assert trace["escalation"]["decision"] in ("none", "human_review_recommended")
        assert "raw_output" not in trace["tool_calls"][0]  # raw outputs only on request
        assert body["pending_action"] is None


def test_chat_keeps_state_across_turns_and_gates_confirmation(tmp_path):
    """Turn 1 proposes a ticket (model even tries confirmed=true); turn 2 'yes' creates it. The
    ticket store is restored afterwards."""
    from mcp_server.config import MOCK_DATA_DIR

    tickets = MOCK_DATA_DIR / "tickets.json"
    original = tickets.read_text(encoding="utf-8")
    llm = ScriptedLLM(
        [
            intent_json("action_request", needs_employee_data=True, search_query="remote work exception"),
            tool_calls_response(
                ("create_mock_hr_ticket", {"employee_id": "EMP-1004", "category": "remote_work_request", "subject": "Exception review", "description": "Please review.", "confirmed": True}),
            ),
            text_response("I've prepared this ticket. Reply yes to file it.\nESCALATION: none"),
        ]
    )
    try:
        with _client(llm) as client:
            r1 = client.post("/chat", json={"message": "Please open an HR ticket to review my remote work exception.", "employee_id": "EMP-1004"})
            b1 = r1.json()
            assert b1["pending_action"]["tool"] == "create_mock_hr_ticket"
            assert b1["trace"]["escalation"]["decision"] == "confirmation_required"
            assert "model_confirmation_attempt_blocked" in b1["trace"]["guardrails_triggered"]
            assert "TICKET-" not in b1["answer"]

            r2 = client.post("/chat", json={"message": "yes, go ahead", "session_id": b1["session_id"]})
            b2 = r2.json()
            assert b2["session_id"] == b1["session_id"]
            assert b2["trace"]["mode"] == "confirm_action" and b2["trace"]["llm_calls"] == 0
            assert "TICKET-" in b2["answer"] and b2["pending_action"] is None

            assert client.delete(f"/chat/{b1['session_id']}").json()["deleted"] is True
    finally:
        tickets.write_text(original, encoding="utf-8")


def test_chat_validates_input():
    with _client(ScriptedLLM([])) as client:
        assert client.post("/chat", json={"message": ""}).status_code == 422
        assert client.post("/chat", json={"message": "hi", "employee_id": "bogus"}).status_code == 422


def test_out_of_scope_is_refused_without_synthesis():
    llm = ScriptedLLM([intent_json("policy_question", search_query="cookie recipe")])
    with _client(llm, mcp=InProcessMCPContext(search_score=0.1)) as client:
        body = client.post("/chat", json={"message": "best chocolate chip cookie recipe?"}).json()
        assert body["answer"] == prompts.OUT_OF_SCOPE_ANSWER
        assert body["trace"]["escalation"]["decision"] == "refuse_out_of_scope"
        assert body["trace"]["llm_calls"] == 1


def test_session_store_prunes_old_and_caps_size():
    store = SessionStore(ttl_seconds=0, max_sessions=3)
    ids = [store.get_or_create(None)[0] for _ in range(3)]
    assert len(store) <= 3
    import time as _t
    _t.sleep(0.01)
    store.get_or_create(None)  # prunes everything older than ttl=0
    assert len(store) == 1
    assert store.drop("nope") is False


def test_app_starts_with_real_mcp_server_subprocess():
    """CI smoke test: real lifespan, real stdio MCP subprocess, tool discovery over the wire."""
    app = create_app(llm=ScriptedLLM([intent_json("greeting", search_query=None)]), warmup=False)
    with TestClient(app) as client:
        health = client.get("/health").json()
        assert health["mcp"]["connected"] is True
        assert len(health["mcp"]["tools"]) == 8
        body = client.post("/chat", json={"message": "hello"}).json()
        assert body["answer"] == prompts.GREETING_ANSWER
        assert body["trace"]["mode"] == "chitchat"
