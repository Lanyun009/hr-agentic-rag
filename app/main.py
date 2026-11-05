"""FastAPI web app for the Northwind Labs HR assistant.

Endpoints
    GET  /            chat UI (app/static/index.html)
    POST /chat        {"message", "session_id"?, "employee_id"?} -> answer, citations, pending action, trace
    GET  /health      app + MCP + index + LLM status (200 ok/degraded, 503 if the MCP server is down)
    GET  /api/demos   the scripted demo conversations the UI offers as buttons
    DELETE /chat/{session_id}   forget a conversation

Process model: this process never loads the embedding model. Retrieval runs inside the MCP
server subprocess (one per app process, started at lifespan startup and kept open), which is
what keeps the web process small enough for Render's 512 MB free tier. A warm-up search is
fired in the background at startup so the subprocess loads the model before the first user.

Sessions are in memory (a dict), which is right for a single free-tier instance and a demo;
they are pruned by age. Every turn is serialized per session so two quick messages can't
race the pending-action state.
"""
from __future__ import annotations

import asyncio
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Callable
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent import config as agent_config
from agent.cli import DEMOS
from agent.guardrails import ConversationState, extract_employee_id
from agent.llm import LLM
from agent.mcp_client import MCPClient
from agent.orchestrator import Orchestrator

STATIC_DIR = Path(__file__).resolve().parent / "static"
CHROMA_DIR = Path(os.getenv("CHROMA_DIR", Path(__file__).resolve().parent.parent / ".chroma"))
SESSION_TTL_SECONDS = int(os.getenv("SESSION_TTL_SECONDS", str(60 * 60)))
MAX_SESSIONS = int(os.getenv("MAX_SESSIONS", "200"))
APP_VERSION = os.getenv("APP_VERSION", os.getenv("RENDER_GIT_COMMIT", "dev")[:12])


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    session_id: str | None = Field(default=None, max_length=64)
    employee_id: str | None = Field(default=None, max_length=16)
    include_raw: bool = False


class _Session:
    def __init__(self, state: ConversationState) -> None:
        self.state = state
        self.lock = asyncio.Lock()
        self.last_used = time.time()


class SessionStore:
    def __init__(self, ttl_seconds: int = SESSION_TTL_SECONDS, max_sessions: int = MAX_SESSIONS) -> None:
        self._sessions: dict[str, _Session] = {}
        self.ttl = ttl_seconds
        self.max_sessions = max_sessions

    def get_or_create(self, session_id: str | None) -> tuple[str, _Session]:
        self._prune()
        if session_id and session_id in self._sessions:
            s = self._sessions[session_id]
            s.last_used = time.time()
            return session_id, s
        new_id = session_id or uuid4().hex[:16]
        s = _Session(ConversationState())
        self._sessions[new_id] = s
        return new_id, s

    def drop(self, session_id: str) -> bool:
        return self._sessions.pop(session_id, None) is not None

    def _prune(self) -> None:
        now = time.time()
        stale = [k for k, s in self._sessions.items() if now - s.last_used > self.ttl]
        for k in stale:
            del self._sessions[k]
        if len(self._sessions) >= self.max_sessions:
            oldest = sorted(self._sessions.items(), key=lambda kv: kv[1].last_used)[: len(self._sessions) - self.max_sessions + 1]
            for k, _ in oldest:
                del self._sessions[k]

    def __len__(self) -> int:
        return len(self._sessions)


def create_app(
    *,
    llm: LLM | None = None,
    mcp_factory: Callable[[], Any] | None = None,
    warmup: bool | None = None,
) -> FastAPI:
    """Build the app. `llm` and `mcp_factory` exist so tests can inject a scripted model and an
    in-process MCP double; production uses the Groq wrapper and the real stdio subprocess."""
    do_warmup = (os.getenv("WARMUP_ON_START", "1") != "0") if warmup is None else warmup

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.started_at = time.time()
        app.state.sessions = SessionStore()
        app.state.warm = False
        app.state.tool_names = []
        app.state.startup_error = None
        mcp = (mcp_factory or MCPClient)()
        app.state.mcp = mcp
        await mcp.__aenter__()
        orchestrator = Orchestrator(mcp, llm)
        app.state.orchestrator = orchestrator
        tools = await orchestrator.discover_tools()
        if isinstance(tools, list):
            app.state.tool_names = [t["name"] for t in tools]
        else:
            app.state.startup_error = f"{tools.get('error')}: {tools.get('hint')}"
        warm_task = asyncio.create_task(_warm_up(app)) if do_warmup and isinstance(tools, list) else None
        try:
            yield
        finally:
            if warm_task and not warm_task.done():
                warm_task.cancel()
            await mcp.__aexit__(None, None, None)

    app = FastAPI(title="Northwind Labs HR Assistant", version=APP_VERSION, lifespan=lifespan)

    @app.get("/health")
    async def health() -> JSONResponse:
        mcp = app.state.mcp
        connected = bool(getattr(mcp, "is_connected", True)) and app.state.startup_error is None
        body = {
            "status": "ok" if connected and agent_config.GROQ_API_KEY else "degraded",
            "version": APP_VERSION,
            "uptime_s": int(time.time() - app.state.started_at),
            "mcp": {"connected": connected, "transport": "stdio", "tools": list(app.state.tool_names), "error": app.state.startup_error},
            "index": {"exists": _index_exists(), "path": str(CHROMA_DIR), "warm": app.state.warm},
            "llm": {"configured": bool(agent_config.GROQ_API_KEY), "model": agent_config.LLM_MODEL},
            "sessions": len(app.state.sessions),
        }
        return JSONResponse(body, status_code=200 if connected else 503)

    @app.post("/chat")
    async def chat(req: ChatRequest) -> dict[str, Any]:
        session_id, session = app.state.sessions.get_or_create(req.session_id)
        if req.employee_id:
            eid = extract_employee_id(req.employee_id)
            if not eid:
                raise HTTPException(status_code=422, detail="employee_id must look like EMP-1001")
            session.state.employee_id = eid
        async with session.lock:
            result = await app.state.orchestrator.run_turn(req.message, session.state)
        payload = result.to_dict(include_raw=req.include_raw)
        payload["session_id"] = session_id
        return payload

    @app.delete("/chat/{session_id}")
    async def reset(session_id: str) -> dict[str, Any]:
        return {"session_id": session_id, "deleted": app.state.sessions.drop(session_id)}

    @app.get("/api/demos")
    async def demos() -> dict[str, Any]:
        return {"demos": [{"name": name, "messages": msgs} for name, msgs in DEMOS.items()]}

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    return app


async def _warm_up(app: FastAPI) -> None:
    """Load the embedding model inside the MCP subprocess before the first real request."""
    orchestrator: Orchestrator = app.state.orchestrator
    tool = orchestrator._search_tool
    if not tool:
        return
    try:
        result = await app.state.mcp.call_tool(tool, {"query": "warm-up: paid time off accrual", "k": 1})
        app.state.warm = "error" not in result
    except Exception:  # warm-up is best-effort; /health reports warm=False
        app.state.warm = False


def _index_exists() -> bool:
    return CHROMA_DIR.exists() and any(CHROMA_DIR.iterdir())


app = create_app()
