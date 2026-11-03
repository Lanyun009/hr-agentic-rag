# Progress Tracker (solo) — deadline Sun 2026-11-15

Update at the end of each work session: tick boxes, fill "Actual", note blockers.
Status key: ⬜ not started · 🟡 in progress · ✅ done · 🔴 behind

| Planned dates | Milestone | Status | Actual finish | Notes / blockers |
|---|---|---|---|---|
| 11-2 → 11-4 | Corpus + mock_data + RAG ingestion/retrieval/citations/guardrails | ✅ | 11-3 | Corpus, mock_data, rag/ done 11-2; citation rendering + out-of-corpus threshold guardrail done 11-3 in the agent layer |
| 11-5 → 11-7 | MCP server (8 tools) + client, agent loop, workflow 1 | 🟡 | | Server + client done 11-2; agent loop, guardrails, trace, CLI, and workflow 1 built 11-3 (105 tests green). Live Groq verification still pending: the dev environment's `GROQ_API_KEY` is a placeholder (401), so end-to-end runs so far use a scripted LLM over the real MCP server |
| 11-8 | Workflow 2, failure handling, mock-action confirmation | ⬜ | | |
| 11-9 | /chat + /health, chat UI, first Render deploy | ⬜ | | Watch 512 MB RAM limit |
| 11-10 | Tests (app start + MCP discovery) + GitHub Actions | ⬜ | | |
| 11-11 → 11-12 | Eval set, metrics, latency p50/p95, ablation | ⬜ | | |
| 11-13 | Docs, diagram, demo rehearsal | ⬜ | | |
| 11-14 | Record demo, share repo with `quantic-grader` | ⬜ | | |
| 11-15 | Buffer + submit (repo link + video link) | ⬜ | | |

## Daily log
- **11-2:** Project scaffolded; Claude Code running; corpus generation in progress.
- **11-2:** Corpus done (10 docs: 6 md + 4 html, ~13.5k words, all 10 required topics).
  mock_data done (18 employees + pto_balances + benefits_enrollment + seeded tickets, all
  cross-referenced). rag/ ingestion pipeline built (parsers, heading-aware token-capped
  chunker with overlap, embeddings, ingest, retrieve) and verified: 179 chunks, all ≤180
  tokens, index builds in ~4s, retrieval tested incl. a multi-doc query and an out-of-scope
  query (scored much lower, useful signal for the refusal guardrail later). 28 tests
  passing. Found and fixed 2 real chunking bugs along the way (see ai-tooling.md). Stopped
  here for review before starting the MCP server.
- **11-2 (later):** Added ~5k words of real procedural content on request — appeal/dispute
  procedures across all 10 docs, plus a formal 4-tier escalation matrix for the Code of
  Conduct policy. Corpus now ~18.4k words / ~46 pages (middle estimate), 233 chunks.
  Rebuilt index, re-ran full test suite (28/28 pass), spot-checked retrieval against the
  new content. Still stopped before MCP server.
- **11-2 (later still):** Pushed repo to GitHub (`Lanyun009/hr-agentic-rag`, private).
  Built the MCP server (`mcp_server/`, 8 tools, stdio transport via `MCPServer` — mcp SDK
  2.x renamed FastMCP to this; noted in server.py's docstring) and the MCP client
  (`agent/mcp_client.py`, launches the server as a subprocess, graceful {"error","hint"} on
  any transport failure). All 8 tools return structured JSON and never raise. 41 new tests
  (unit tests on tools.py + a real stdio subprocess discovery/call smoke test incl. a
  deliberate server-launch-failure case); full suite now 69/69 passing. Dumped and reviewed
  tool schemas with the user. Stopped here before the agent loop per the plan.

- **11-3:** Built the agent layer in `agent/`: `config.py`, `trace.py` (operational trace model,
  no chain-of-thought), `prompts.py`, `guardrails.py` (retrieval-threshold refusal, employee-ID
  extraction, confirmation detection, `confirmed`-flag gate), `llm.py` (Groq tool-calling wrapper +
  MCP→Groq schema conversion), `orchestrator.py` (intent → RAG-only vs tools → MCP tool loop →
  cited synthesis → escalation decision), and `cli.py` (interactive + `--demo` + `--save-trace`).
  Workflow 1 (remote work eligibility) runs end to end over the real stdio MCP server:
  search → lookup_employee_profile → check_policy_compliance → cited answer. 36 new tests
  (fake LLM + in-process MCP double, plus one real-subprocess run), incl. four that prove the
  model cannot set `confirmed=true` itself, even across turns; full suite 105/105. Calibrated
  the refusal threshold against the built index (in-corpus 0.45–0.68, off-topic ≤0.28 →
  refuse <0.35, weak <0.45). **Blocker:** the Groq key in the cloud environment is a
  placeholder (API returns 401), so the live LLM path is only exercised through its
  graceful-failure branch so far — needs a real `GROQ_API_KEY` before workflow 2 / app work.

## Pace check
Behind by more than half a day? Cut scope in this order: stretch workflows → ablation breadth → UI polish. Never cut: 2 workflows, 5+ MCP tools, deploy, CI, eval metrics, docs, demo.

## Submission checklist (final)
- [ ] Repo shared with GitHub user `quantic-grader`
- [ ] Deployed URL in README + deployed.md
- [ ] Demo video link (7-10 min, ID shown)
- [ ] README, design-and-evaluation.md, ai-tooling.md, deployed.md, evaluation/, mock_data/, mcp_server/ present
