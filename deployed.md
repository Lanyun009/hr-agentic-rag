# Deployment
- App URL: _pending first deploy_ (Render free web service, see `render.yaml`)
- Health endpoint: `<app url>/health` — reports MCP connection + tools, index presence, LLM model, warm flag
- How it deploys: GitHub Actions runs the test job on every push; on `main`, a green run calls the
  Render deploy hook. Render's own auto-deploy is off (`autoDeployTrigger: off`).
- Env vars: `GROQ_API_KEY` (dashboard secret), `LLM_MODEL` (default `openai/gpt-oss-120b`),
  `LLM_REASONING_EFFORT=low`, `WARMUP_ON_START=1`, `SESSION_TTL_SECONDS`, optional
  `RETRIEVAL_K`, `RETRIEVAL_SCORE_REFUSE`, `RETRIEVAL_SCORE_WEAK`, `MAX_TOOL_ROUNDS`.
- Free-tier cold start: the instance sleeps after ~15 min idle; the first request wakes it
  (~30-60 s, during which `/health` may time out), then a background warm-up loads the ONNX
  embedding model in the MCP subprocess (~5 s). `GET /health` shows `index.warm: true` once done.
- Memory: web process ~80 MB + MCP subprocess ~250 MB (ONNX MiniLM + Chroma), under the 512 MB limit.
- Rate limits: Groq free tier allows 8,000 tokens/minute on gpt-oss-120b; a workflow turn uses
  4-5 LLM calls of ~1.6-2.5k tokens, so rapid successive turns can wait for the minute window.
  The trace's `llm_usage` shows per-call latency and remaining tokens.
