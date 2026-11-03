"""End-to-end MCP smoke test: launches mcp_server as a real stdio subprocess (via
agent.mcp_client.MCPClient, exactly as the agent will), discovers its tools, and calls one.
This is the "MCP tool discovery/call test" CLAUDE.md's CI requirement refers to — it is
slower than the direct unit tests in test_mcp_tools.py (spawns a subprocess, which loads the
embedding model) but it's the only test that actually exercises the stdio transport and the
MCP SDK's schema generation end to end, rather than calling the tool functions directly.
"""
from __future__ import annotations

import pytest

from agent.mcp_client import MCPClient

EXPECTED_TOOL_NAMES = {
    "search_policy_documents",
    "get_policy_section",
    "lookup_employee_profile",
    "check_pto_balance",
    "lookup_benefits_status",
    "check_policy_compliance",
    "create_mock_hr_ticket",
    "draft_hr_email",
}


@pytest.mark.asyncio
async def test_tool_discovery_lists_all_eight_tools_with_schemas():
    async with MCPClient() as client:
        assert client.is_connected, "MCP server failed to start/initialize"
        tools = await client.list_tools()
        assert isinstance(tools, list), f"expected a tool list, got an error: {tools}"

        names = {t["name"] for t in tools}
        assert names == EXPECTED_TOOL_NAMES

        for t in tools:
            assert t["description"], f"tool {t['name']} has no description"
            schema = t["input_schema"]
            assert schema["type"] == "object"
            assert "properties" in schema


@pytest.mark.asyncio
async def test_call_tool_lookup_employee_profile():
    async with MCPClient() as client:
        result = await client.call_tool("lookup_employee_profile", {"employee_id": "EMP-1005"})
        assert "error" not in result
        assert result["employee"]["employee_id"] == "EMP-1005"
        assert result["employee"]["full_name"] == "Sam Okafor"


@pytest.mark.asyncio
async def test_call_tool_search_policy_documents():
    async with MCPClient() as client:
        result = await client.call_tool(
            "search_policy_documents", {"query": "home office stipend amount", "k": 3}
        )
        assert "error" not in result
        assert result["count"] > 0
        assert result["results"][0]["score"] > 0.3


@pytest.mark.asyncio
async def test_call_tool_with_unknown_employee_returns_structured_error():
    async with MCPClient() as client:
        result = await client.call_tool("lookup_employee_profile", {"employee_id": "EMP-0000"})
        assert result["error"] == "employee_not_found"


@pytest.mark.asyncio
async def test_call_unknown_tool_name_returns_structured_error_not_raise():
    async with MCPClient() as client:
        result = await client.call_tool("not_a_real_tool", {})
        assert "error" in result


@pytest.mark.asyncio
async def test_client_handles_server_launch_failure_gracefully():
    # Point at a nonexistent module so the subprocess fails to start — this exercises the
    # "MCP down" graceful-failure path from CLAUDE.md rather than raising.
    async with MCPClient(args=["-m", "mcp_server.does_not_exist"]) as client:
        assert not client.is_connected
        result = await client.list_tools()
        assert result["error"] == "mcp_server_unavailable"
        call_result = await client.call_tool("lookup_employee_profile", {"employee_id": "EMP-1001"})
        assert call_result["error"] == "mcp_server_unavailable"
