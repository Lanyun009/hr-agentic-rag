# Progress Tracker (solo) — deadline Sun 2026-11-15

Update at the end of each work session: tick boxes, fill "Actual", note blockers.
Status key: ⬜ not started · 🟡 in progress · ✅ done · 🔴 behind

| Planned dates | Milestone | Status | Actual finish | Notes / blockers |
|---|---|---|---|---|
| 11-2 → 11-4 | Corpus + mock_data + RAG ingestion/retrieval/citations/guardrails | 🟡 | | Corpus (10 docs, ~18.4k words), mock_data, and rag/ ingestion+retrieval done 11-2; citation rendering + out-of-corpus guardrails still pending (agent/app layer) |
| 11-5 → 11-7 | MCP server (8 tools) + client, agent loop, workflow 1 | 🟡 | | Server (8 tools) + client done 11-2, ahead of schedule; agent loop + workflow 1 not started |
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

## Pace check
Behind by more than half a day? Cut scope in this order: stretch workflows → ablation breadth → UI polish. Never cut: 2 workflows, 5+ MCP tools, deploy, CI, eval metrics, docs, demo.

## Submission checklist (final)
- [ ] Repo shared with GitHub user `quantic-grader`
- [ ] Deployed URL in README + deployed.md
- [ ] Demo video link (7-10 min, ID shown)
- [ ] README, design-and-evaluation.md, ai-tooling.md, deployed.md, evaluation/, mock_data/, mcp_server/ present
