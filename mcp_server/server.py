"""The Northwind Labs HR MCP server.

Transport: **stdio**. The app launches this as a subprocess (see agent/mcp_client.py) and
talks to it over stdin/stdout using the MCP protocol — no network port, no auth to manage,
and it works identically on a local machine or inside the single Render web service this
project deploys as. stdio is the right choice here specifically because the server and its
one client (this project's agent) always run on the same machine/process tree; stdio avoids
the port-binding, TLS, and multi-tenant-auth concerns that streamable-HTTP transport exists
to solve, none of which apply to a single-process deployment.

This module wires the 8 pure functions in tools.py to the MCP SDK's `MCPServer` (the mcp 2.x
successor to FastMCP — CLAUDE.md names FastMCP, but `requirements.txt` pins an unversioned
`mcp`, which currently resolves to 2.x where FastMCP was renamed; the decorator-based
registration pattern this project relies on is unchanged). Each tool is wrapped with a
generic exception safety net: tools.py already returns {"error", "hint"} for every expected
failure, but this is a last-resort guarantee that nothing ever escapes as a raw traceback
across the MCP boundary, per CLAUDE.md's "every tool returns structured JSON" convention.

Run directly for manual testing:
    python -m mcp_server.server
"""
from __future__ import annotations

import functools
from typing import Any, Callable

from mcp.server.mcpserver import MCPServer

from . import tools
from .config import SERVER_NAME

server = MCPServer(
    SERVER_NAME,
    instructions=(
        "Tools for the Northwind Labs HR assistant: search and fetch the HR policy corpus "
        "(search_policy_documents, get_policy_section), look up synthetic employee/PTO/"
        "benefits records (lookup_employee_profile, check_pto_balance, "
        "lookup_benefits_status), run deterministic policy-compliance checks "
        "(check_policy_compliance), and draft mock actions that always require explicit "
        "user confirmation before anything is written or sent "
        "(create_mock_hr_ticket, draft_hr_email). Every tool returns a JSON object; a "
        "failure comes back as {'error': <code>, 'hint': <message>} rather than raising."
    ),
)


def _safe(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """Wrap a tool function so an unexpected exception becomes a structured error instead
    of propagating. Uses functools.wraps so the MCP schema builder still introspects the
    *original* function's signature, type hints, and docstring (it follows `__wrapped__`),
    not this wrapper's generic `*args, **kwargs`.
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # last-resort guarantee; tools.py should rarely hit this
            return {
                "error": "internal_error",
                "hint": f"{fn.__name__} failed unexpectedly: {exc}",
            }

    return wrapper


# Registered in the order listed in CLAUDE.md / tools.py's module docstring.
server.tool(structured_output=True)(_safe(tools.search_policy_documents))
server.tool(structured_output=True)(_safe(tools.get_policy_section))
server.tool(structured_output=True)(_safe(tools.lookup_employee_profile))
server.tool(structured_output=True)(_safe(tools.check_pto_balance))
server.tool(structured_output=True)(_safe(tools.lookup_benefits_status))
server.tool(structured_output=True)(_safe(tools.check_policy_compliance))
server.tool(structured_output=True)(_safe(tools.create_mock_hr_ticket))
server.tool(structured_output=True)(_safe(tools.draft_hr_email))


def main() -> None:
    server.run()  # defaults to the stdio transport


if __name__ == "__main__":
    main()
