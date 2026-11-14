"""Configuration for the agent layer (LLM + orchestration guardrails), loaded from env.

Everything the orchestrator needs to decide "answer / ask / refuse" is a number here, so the
thresholds can be tuned (and ablated in evaluation/) without touching code. See .env.example.
"""
from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()

# --- LLM (Groq, OpenAI-compatible tool-calling API) ------------------------------------------
GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
# Default moved from llama-3.3-70b-versatile to openai/gpt-oss-120b on 2026-11-03, when the first
# live run found Groq had retired the Llama model (404 model_not_found). gpt-oss-120b is on the
# free tier and supports tool calling + JSON mode. Any Groq tool-calling model works via LLM_MODEL.
LLM_MODEL: str = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")
# gpt-oss models are reasoning models; "low" | "medium" | "high" trades answer quality for
# latency. Unset here means: "low" for gpt-oss models (the live runs showed ~25-110 s turns at
# the provider default), nothing sent for other models (which may reject the parameter).
LLM_REASONING_EFFORT: str = os.getenv("LLM_REASONING_EFFORT", "").strip()
# Optional: run the small intent-classification call on a different Groq model. Groq's free-tier
# per-minute token window is per model, so pointing this at e.g. openai/gpt-oss-20b keeps ~800
# tokens per turn out of the main model's 8k/min window (one fewer rate-limit wait per turn in
# demos). Unset = same model as LLM_MODEL (the evaluated configuration).
LLM_INTENT_MODEL: str = os.getenv("LLM_INTENT_MODEL", "").strip()
LLM_TEMPERATURE: float = float(os.getenv("LLM_TEMPERATURE", "0"))
# On Groq, a reasoning model's thinking tokens count toward this cap; 1024 truncated one live
# workflow-2 answer mid-sentence, so the default is 2048.
LLM_MAX_TOKENS: int = int(os.getenv("LLM_MAX_TOKENS", "2048"))
LLM_TIMEOUT_SECONDS: float = float(os.getenv("LLM_TIMEOUT_SECONDS", "60"))
LLM_MAX_RETRIES: int = int(os.getenv("LLM_MAX_RETRIES", "2"))

# --- Retrieval guardrails -------------------------------------------------------------------
# Cosine similarity (MiniLM, normalized) of the *best* retrieved chunk. Below REFUSE the
# question is treated as out-of-corpus and refused without calling the LLM to synthesize an
# answer; between REFUSE and WEAK the answer is produced but flagged as weakly supported and
# the trace recommends confirming with People Operations. Calibrated against rag/retrieve.py:
# in-corpus policy questions score ~0.45-0.75, clearly off-topic ones <0.3 (see
# tests/test_rag_retrieval.py).
RETRIEVAL_SCORE_REFUSE: float = float(os.getenv("RETRIEVAL_SCORE_REFUSE", "0.35"))
RETRIEVAL_SCORE_WEAK: float = float(os.getenv("RETRIEVAL_SCORE_WEAK", "0.45"))
RETRIEVAL_K: int = int(os.getenv("RETRIEVAL_K", "5"))

# --- Agent loop ------------------------------------------------------------------------------
# Hard cap on tool-calling rounds per user turn (each round = one LLM call that may request
# one or more tools). Both workflows need 1-2 rounds after the orchestrator's own pre-search;
# the first live runs showed gpt-oss happily spending 6 rounds on confirmatory lookups, so the
# cap is deliberately tight. When it is hit, the model is asked to answer without tools.
MAX_TOOL_ROUNDS: int = int(os.getenv("MAX_TOOL_ROUNDS", "4"))
# How much of each tool's raw JSON output is fed back to the model (chars). Keeps every turn
# well inside Groq's free-tier tokens-per-minute budget; the full output still goes in the trace.
TOOL_OUTPUT_MAX_CHARS: int = int(os.getenv("TOOL_OUTPUT_MAX_CHARS", "6000"))
# How many prior conversation turns (user+assistant pairs) are replayed to the model.
HISTORY_MAX_TURNS: int = int(os.getenv("HISTORY_MAX_TURNS", "6"))

# Tool descriptions are trimmed to this many characters when offered to the model (the MCP
# server keeps the full docstrings). Measured against Groq's 8k tokens-per-minute free tier:
# the untrimmed 8-tool payload alone was ~1.4k tokens on every call.
TOOL_DESCRIPTION_MAX_CHARS: int = int(os.getenv("TOOL_DESCRIPTION_MAX_CHARS", "200"))

SEED: int = int(os.getenv("SEED", "42"))
