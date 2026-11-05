"""Thin wrapper around Groq's OpenAI-compatible chat API with tool calling.

Two jobs:
1. `mcp_tools_to_groq()` converts the tool list the MCP client discovered at runtime
   (`list_tools()` -> [{"name", "description", "input_schema"}]) into the `tools=` payload
   Groq expects. This is the only bridge between MCP and the model — nothing about the tools
   is hardcoded on the agent side; add a tool to mcp_server/ and it is offered to the model on
   the next run.
2. `GroqLLM.chat()` makes one chat-completion call and returns a normalized `LLMResponse`
   (text + parsed tool calls). It never raises: API/auth/rate-limit/network failures come back
   as `LLMResponse(error=...)`, so the orchestrator has one graceful-failure path.

Tests inject a fake object with the same `chat()` signature (see tests/test_agent.py), so the
orchestrator never needs a real API key under pytest.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from . import config


@dataclass
class LLMToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str = ""     # what the model literally emitted (kept for the trace when parsing fails)


@dataclass
class LLMResponse:
    content: str = ""
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    finish_reason: str = ""
    usage: dict[str, int] = field(default_factory=dict)
    error: str | None = None
    latency_ms: int = 0
    # Provider rate-limit headers (Groq: x-ratelimit-*), kept so the trace can show whether a slow
    # turn was the model thinking or the free tier throttling us.
    rate_limit: dict[str, str] = field(default_factory=dict)
    # The raw assistant message in OpenAI format, so it can be appended to the running
    # conversation before the tool results (required for tool-call round trips).
    assistant_message: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.error is None


class LLM(Protocol):
    model: str

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        json_mode: bool = False,
        tool_choice: str | None = None,
    ) -> LLMResponse: ...


def mcp_tools_to_groq(
    mcp_tools: list[dict[str, Any]], max_description_chars: int | None = None
) -> list[dict[str, Any]]:
    """[{"name","description","input_schema"}] -> OpenAI/Groq function-tool payload.

    The payload is sent on every tool-loop call, so it is kept lean: descriptions are cut to
    their first sentences within `max_description_chars` (the MCP server keeps the full text)
    and the schema generator's `title` fields are dropped. Names, parameters, types, enums,
    defaults and `required` are passed through unchanged.
    """
    limit = config.TOOL_DESCRIPTION_MAX_CHARS if max_description_chars is None else max_description_chars
    out: list[dict[str, Any]] = []
    for t in mcp_tools:
        schema = _lean_schema(dict(t.get("input_schema") or {"type": "object", "properties": {}}))
        out.append(
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": _trim_description(t.get("description") or "", limit),
                    "parameters": schema,
                },
            }
        )
    return out


def _trim_description(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    # Prefer ending on a sentence boundary; fall back to the last word.
    for mark in (". ", "; "):
        idx = cut.rfind(mark)
        if idx >= limit // 2:
            return cut[: idx + 1]
    return cut.rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _lean_schema(schema: Any) -> Any:
    """Drop schema-generator noise the model doesn't need: `title` at every depth, `default:
    null`, and the `anyOf: [{type: X}, {type: "null"}]` wrapper the generator emits for
    `Optional[X]` (the parameter stays optional because it is not in `required`)."""
    if isinstance(schema, dict):
        any_of = schema.get("anyOf")
        if isinstance(any_of, list) and len(any_of) == 2 and {"type": "null"} in any_of:
            other = next(v for v in any_of if v != {"type": "null"})
            merged = {k: v for k, v in schema.items() if k != "anyOf"}
            merged.update(other)
            schema = merged
        return {
            k: _lean_schema(v)
            for k, v in schema.items()
            if k != "title" and not (k == "default" and v is None)
        }
    if isinstance(schema, list):
        return [_lean_schema(v) for v in schema]
    return schema


class GroqLLM:
    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else config.GROQ_API_KEY
        self.model = model or config.LLM_MODEL
        self.temperature = config.LLM_TEMPERATURE if temperature is None else temperature
        self.max_tokens = max_tokens or config.LLM_MAX_TOKENS
        self.timeout = timeout or config.LLM_TIMEOUT_SECONDS
        self.max_retries = config.LLM_MAX_RETRIES if max_retries is None else max_retries
        self._client: Any = None

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _get_client(self) -> Any:
        if self._client is None:
            from groq import Groq

            self._client = Groq(api_key=self.api_key, timeout=self.timeout, max_retries=self.max_retries)
        return self._client

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        json_mode: bool = False,
        tool_choice: str | None = None,
    ) -> LLMResponse:
        """`tool_choice`: None/"auto" lets the model decide; a tool name forces that call (used by
        the orchestrator to make an action request start with the action tool)."""
        if not self.configured:
            return LLMResponse(error="llm_not_configured: GROQ_API_KEY is not set")
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if config.SEED is not None:
            kwargs["seed"] = config.SEED  # best-effort determinism; Groq honours it per model
        effort = config.LLM_REASONING_EFFORT or ("low" if "gpt-oss" in self.model.lower() else "")
        if effort:
            kwargs["reasoning_effort"] = effort
        if tools:
            kwargs["tools"] = tools
            if tool_choice and tool_choice != "auto":
                kwargs["tool_choice"] = {"type": "function", "function": {"name": tool_choice}}
            else:
                kwargs["tool_choice"] = "auto"
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        t0 = time.time()
        try:
            raw = self._get_client().chat.completions.with_raw_response.create(**kwargs)
            completion = raw.parse()
            headers = raw.headers
        except Exception as exc:  # auth, rate limit, network, bad request — all one graceful path
            return LLMResponse(error=f"{type(exc).__name__}: {exc}", latency_ms=int((time.time() - t0) * 1000))
        resp = _normalize(completion)
        resp.latency_ms = int((time.time() - t0) * 1000)
        resp.rate_limit = _rate_limit_from_headers(headers)
        return resp


_RATE_LIMIT_HEADERS = {
    "x-ratelimit-limit-tokens": "limit_tokens",
    "x-ratelimit-remaining-tokens": "remaining_tokens",
    "x-ratelimit-reset-tokens": "reset_tokens",
    "x-ratelimit-limit-requests": "limit_requests",
    "x-ratelimit-remaining-requests": "remaining_requests",
    "retry-after": "retry_after",
}


def _rate_limit_from_headers(headers: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    if headers is None:
        return out
    for header, key in _RATE_LIMIT_HEADERS.items():
        try:
            value = headers.get(header)
        except Exception:
            value = None
        if value is not None:
            out[key] = str(value)
    return out


def _normalize(completion: Any) -> LLMResponse:
    try:
        choice = completion.choices[0]
    except (AttributeError, IndexError):
        return LLMResponse(error="empty_completion: no choices returned")
    message = choice.message
    content = (getattr(message, "content", None) or "").strip()
    calls: list[LLMToolCall] = []
    assistant_message: dict[str, Any] = {"role": "assistant", "content": content or None}
    raw_calls = getattr(message, "tool_calls", None) or []
    if raw_calls:
        assistant_message["tool_calls"] = []
        for tc in raw_calls:
            raw_args = tc.function.arguments or "{}"
            try:
                parsed = json.loads(raw_args)
                if not isinstance(parsed, dict):
                    parsed = {"_value": parsed}
            except json.JSONDecodeError:
                parsed = {"_unparseable_arguments": raw_args}
            calls.append(LLMToolCall(id=tc.id, name=tc.function.name, arguments=parsed, raw_arguments=raw_args))
            assistant_message["tool_calls"].append(
                {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": raw_args}}
            )
    usage = {}
    u = getattr(completion, "usage", None)
    if u is not None:
        usage = {
            "prompt_tokens": getattr(u, "prompt_tokens", 0) or 0,
            "completion_tokens": getattr(u, "completion_tokens", 0) or 0,
            "total_tokens": getattr(u, "total_tokens", 0) or 0,
        }
    return LLMResponse(
        content=content,
        tool_calls=calls,
        finish_reason=getattr(choice, "finish_reason", "") or "",
        usage=usage,
        assistant_message=assistant_message,
    )
