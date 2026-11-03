"""MCP client: launches mcp_server as a stdio subprocess, discovers its tools, and calls
them. This is the one and only way the agent is allowed to reach RAG search or mock data —
per CLAUDE.md, the agent never calls rag/ or mock_data/ directly, only through MCP tools
discovered and invoked at runtime.

Usage:
    async with MCPClient() as client:
        tools = await client.list_tools()          # [{"name", "description", "input_schema"}, ...]
        result = await client.call_tool("lookup_employee_profile", {"employee_id": "EMP-1001"})
        # result is always a dict: either the tool's structured payload, or
        # {"error": <code>, "hint": <message>} — including for transport-level failures
        # (server crashed, failed to start, etc.), never a raised exception.
"""
from __future__ import annotations

import sys
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class MCPClient:
    """Async context manager around one mcp_server subprocess + ClientSession.

    Graceful-failure contract (CLAUDE.md: "Graceful failure: MCP down ... "): if the server
    subprocess fails to start, the handshake fails, or a call errors at the transport level,
    methods return a structured {"error", "hint"} dict rather than raising, exactly like a
    tool-level error — the agent loop doesn't need a separate code path for "the tool
    returned an error" vs. "the tool was unreachable."
    """

    def __init__(self, command: str | None = None, args: list[str] | None = None) -> None:
        self._command = command or sys.executable
        self._args = args or ["-m", "mcp_server.server"]
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None
        self._start_error: dict[str, Any] | None = None

    async def __aenter__(self) -> "MCPClient":
        self._stack = AsyncExitStack()
        try:
            params = StdioServerParameters(
                command=self._command,
                args=self._args,
                cwd=str(PROJECT_ROOT),
            )
            read, write = await self._stack.enter_async_context(stdio_client(params))
            session = await self._stack.enter_async_context(ClientSession(read, write))
            await session.initialize()
            self._session = session
        except Exception as exc:
            self._start_error = {
                "error": "mcp_server_unavailable",
                "hint": f"Could not start or initialize the MCP server: {exc}",
            }
            # Best-effort cleanup of anything that did get opened.
            await self._stack.aclose()
            self._stack = None
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._stack is not None:
            await self._stack.aclose()
        self._session = None

    @property
    def is_connected(self) -> bool:
        return self._session is not None

    async def list_tools(self) -> list[dict[str, Any]] | dict[str, Any]:
        """Return [{"name", "description", "input_schema"}, ...], or an {"error", "hint"}
        dict if the server isn't reachable.
        """
        if self._session is None:
            return self._start_error or {
                "error": "mcp_server_unavailable",
                "hint": "MCP client is not connected.",
            }
        try:
            result = await self._session.list_tools()
        except Exception as exc:
            return {"error": "mcp_list_tools_failed", "hint": str(exc)}
        return [
            {"name": t.name, "description": t.description, "input_schema": t.input_schema}
            for t in result.tools
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Call `name` with `arguments` and return its structured result as a plain dict.
        A tool-level business error already comes back as {"error", "hint"} from the tool
        itself (see mcp_server/tools.py); a transport-level failure (server unreachable,
        unknown tool name, malformed arguments) is normalized into that same shape here so
        callers have exactly one error shape to check for.
        """
        if self._session is None:
            return self._start_error or {
                "error": "mcp_server_unavailable",
                "hint": "MCP client is not connected.",
            }
        try:
            result = await self._session.call_tool(name, arguments or {})
        except Exception as exc:
            return {"error": "mcp_call_failed", "hint": f"Calling tool {name!r} failed: {exc}"}

        if result.structured_content is not None:
            return result.structured_content
        if result.is_error:
            text = _first_text(result)
            return {"error": "tool_error", "hint": text or f"Tool {name!r} reported an error."}
        # Fallback for a tool that returns plain text content instead of structured JSON.
        text = _first_text(result)
        return {"text": text} if text is not None else {"error": "empty_result", "hint": f"Tool {name!r} returned no content."}


def _first_text(result: Any) -> str | None:
    for block in getattr(result, "content", None) or []:
        if getattr(block, "type", None) == "text":
            return block.text
    return None
