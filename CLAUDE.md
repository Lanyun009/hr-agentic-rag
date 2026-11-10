# CLAUDE.md — HR Agentic RAG (Quantic "AI Engineering Techniques and Architectures" project)

Read this first every session. It is the source of truth for scope and grading.

## What we're building
An agentic HR assistant for a fictional company (**"Northwind Labs"** — all data synthetic) that:
1. Answers HR policy questions via **RAG** over a policy corpus, with citations (doc id, title, section, snippet).
2. Runs **multi-step HR workflows** through an agent that discovers and calls tools **via MCP** (never direct function calls).
3. Is deployed as a **single free-tier Render web service**, with CI/CD, evaluation, and design docs.

## Stack (decided)
- Python 3.11, FastAPI + simple HTML/JS chat UI (`app/static/`)
- LLM: **Groq** free tier, any tool-calling model via env vars (`GROQ_API_KEY`, `LLM_MODEL`). Default is `openai/gpt-oss-120b`: the original `llama-3.3-70b-versatile` was found retired by Groq (404) on the first live run, 2026-11-03
- Embeddings: local `all-MiniLM-L6-v2` (free, CPU, small), run via Chroma's bundled ONNX export (`rag/embeddings.py`) since 2026-11-05 — same model and scores as sentence-transformers, ~250 MB instead of ~900 MB resident, no torch; required to fit the 512 MB Render tier
- Vector store: **Chroma** (persistent, built at deploy/startup from `corpus/`)
- MCP: official `mcp` Python SDK (FastMCP). Server in `mcp_server/`, launched by the app as a **stdio subprocess**; agent uses the MCP client to `list_tools()` then `call_tool()`.
- Agent: manual orchestration loop (no heavy framework) — easier to trace and justify.
- Deploy: Render free web service (`render.yaml`); deploy only after GitHub Actions tests pass.

## Repo layout (matches required submission structure)
```
app/            FastAPI app: /chat, /health, UI
agent/          orchestrator, MCP client, trace model, guardrails, prompts
mcp_server/     MCP server + tool definitions  (submission's "mcp/")
rag/            ingestion (md + html [+ pdf]), chunking, embedding, retrieval
corpus/         10–15 synthetic policy docs, 30–120 pages total, ≥2 formats
mock_data/      employees, pto_balances, benefits, tickets (JSON/CSV, synthetic)
evaluation/     eval set (20–30 items + gold), runner script, results/
tests/          unit + smoke tests (app starts, MCP tool discovery/call)
docs/           diagrams/assets
README.md, design-and-evaluation.md, ai-tooling.md, deployed.md
```

## Hard requirements checklist (keep updated — tick as done)
### Environment
- [x] venv + `requirements.txt`; README covers setup, local run, deploy, eval
- [x] Fixed seeds (deterministic chunking, eval sampling); secrets only from env (`.env` git-ignored) — chunking/embedding deterministic; `SEED` drives eval sampling and is passed to Groq; secrets only via env
### Corpus & indexing
- [x] 5–20 docs, 30–120 pages: PTO, holidays, remote work, expenses, data security, benefits, onboarding, equipment, leave, conduct — 10 docs, ~18.4k words (~37-53 pages depending on density; ~46 at a middle estimate), incl. procedures/appeals/escalation detail
- [x] Parse ≥2 formats (markdown + HTML; PDF optional) — 6 markdown, 4 HTML
- [x] Justified chunking (heading-aware + token cap w/ overlap); metadata: doc_id, title, section, snippet — `rag/chunking.py`, 233 chunks, all ≤180 tokens
### RAG
- [x] Top-k retrieval (+ optional filter/rewrite/rerank); inject chunks + metadata into prompt — k from env; intent step rewrites the question into a standalone search query; pre-retrieved chunks + metadata injected as a tool result (`agent/orchestrator.py`)
- [x] Cited answers with snippets; guardrails: refuse out-of-corpus, limit unsupported claims, separate policy facts vs recommendations — `[doc_id § Section]` citations matched back to retrieved sources; refusal below `RETRIEVAL_SCORE_REFUSE` before synthesis; weak-evidence flag; prompt enforces Policy facts / Your situation / Recommendation split (`agent/guardrails.py`, `agent/prompts.py`). Verified live on 2026-11-03 (workflow 1 trace); prompt tightened afterwards so only the Policy facts part carries citations
- [x] ≥1 multi-document question — 4 in the eval set (`multi-01`…`multi-04`), each expecting citations from two documents
### Agent
- [x] Interprets intent, decides RAG-only vs tools, calls MCP tools, synthesizes answer — `agent/orchestrator.py`; tools discovered via `list_tools()` and passed to Groq tool-calling, never hardcoded
- [x] ≥2 multi-step workflows (planned: **Remote work eligibility**, **PTO request guidance**; stretch: expense compliance, HR case triage) — workflow 1 verified live (`docs/sample-trace-workflow1.json`); workflow 2 verified live on 11-5 (`docs/sample-trace-workflow2.json`, `docs/sample-trace-workflow2-exception.json`: correct tool order, escalation in both directions, all citations resolved)
- [x] Visible operational trace: tools, args, outputs, sources, answer basis, escalation decision (no chain-of-thought) — `agent/trace.py`; `Trace.to_dict()` for /chat, `Trace.to_text()` for the CLI
- [x] Graceful failure: MCP down, missing employee ID, weak evidence, ambiguous → ask to clarify — all four paths covered in `tests/test_agent.py`, plus LLM-unavailable (401/429) degrade path
- [x] No irreversible actions: tickets/emails are mock and require explicit user confirmation — `confirmed` forced false on every model call; only an explicit user "yes" in a later turn replays the stored proposal with `confirmed=true`; tests prove the model can't self-confirm
### MCP
- [x] ≥5 tools incl. ≥1 RAG tool and ≥1 mock-data tool. Built all 8: `search_policy_documents`, `get_policy_section`, `lookup_employee_profile`, `check_pto_balance`, `lookup_benefits_status`, `check_policy_compliance`, `create_mock_hr_ticket`, `draft_hr_email` — server in `mcp_server/` (stdio, MCPServer/mcp 2.x), client in `agent/mcp_client.py`, 41 tests (unit + subprocess discovery/call) passing
- [x] Documented: architecture, transport (stdio) and why, tool schemas, discovery/call flow — `design-and-evaluation.md` §1, §3 (tool table generated from the live schemas), `docs/architecture.md` diagrams
### Web app
- [x] Chat UI; `POST /chat` → answer, citations, snippets, tool trace; `GET /health` → app + MCP status — `app/main.py` + `app/static/` (demo buttons, citations, pending-action confirm/cancel, trace panel); 9 app tests incl. real-subprocess app-start
- [x] Grader can reproduce 2 demo tasks (UI buttons + curl examples in README) — demo buttons from `/api/demos`; curl examples in README "Web app"
### Deploy
- [x] Render free tier, shareable URL, env vars documented, cold-start behavior documented — live at https://hr-agentic-rag-60du.onrender.com since 2026-11-09 (Blueprint from `render.yaml`); `/health` shows 8 tools + warm index; cold start measured at 42 s in `deployed.md`
### CI/CD
- [x] GitHub Actions on push/PR: install, import/start check, tests (incl. app-start test + MCP discovery/call test); deploy only if green — `.github/workflows/ci.yml` (deploy job on main calls the Render deploy hook after the test job); green on the branch since run 3 (2026-11-05, ~90 s), after two failures caused by a numpy pin with no Python 3.11 build; deploy-on-green verified end to end on 2026-11-09 (hook secret set, Render picked up the new commit)
### Evaluation
- [x] 20–30 items: simple, multi-doc, tool-requiring, ambiguous, out-of-scope — with gold answers — `evaluation/eval_set.json`: 30 items (10 simple, 4 multi-doc, 7 tool incl. both workflows, 3 ambiguous, 3 out-of-scope, 3 action-safety) with key points, expected citations/tools/mode/escalation
- [x] Answer quality: groundedness, citation accuracy (+ partial match) — `evaluation/metrics.py`: keypoint coverage, grounded (resolved citations, no unretrieved refs), citation accuracy with partial credit on docs and section headings
- [x] Agent: tool-selection accuracy, workflow completion, clarification/escalation accuracy, action-safety pass rate — all in `evaluation/metrics.py` / `run_eval.py`; results in `evaluation/results/`
- [x] Latency p50/p95 over 10–20 queries; cold vs warm — per item and per LLM call, cold first item vs warm, throttled-call count, in every run's `summary.md`
- [x] ≥1 ablation (e.g., k=3 vs 5 vs 8, or chunk size) — retrieval recall@k for k = 3/5/8 (no LLM, reproducible), in every run's summary; `--k` reruns the agent at another k
### Docs & submission
- [x] design-and-evaluation.md, ai-tooling.md, deployed.md, architecture diagram, demo-task tool-call sequences — complete except the deployed URL (deployed.md/README) pending the Render service
- [ ] Repo shared with GitHub user `quantic-grader`; deployed URL in README
- [ ] Demo video 7–10 min (all members on camera + ID)

## Conventions
- Never commit secrets. All config via env (see `.env.example`).
- Every tool returns structured JSON; errors return `{"error": ..., "hint": ...}` instead of raising.
- Keep corpus and data small enough for Render free tier (512 MB RAM).
- Log notable AI-assisted work in `ai-tooling.md` as we go (required deliverable).
- Team: may be solo or 2–3 people — keep contributor info in README "Team" section only.

## Schedule (solo, deadline Sun 2026-11-15; target done Sat 11-14, 11-15 is buffer)
| Dates | Focus | Done when |
|---|---|---|
| Mon 11-2 → Wed 11-4 | Corpus (~10 docs, md + html), mock_data, RAG ingestion/chunking/retrieval, citations, guardrails | Local CLI answers cited policy questions |
| Thu 11-5 → Sat 11-7 | MCP server (8 tools) + MCP client, agent loop, workflow 1 (remote work eligibility) | Workflow 1 runs end-to-end via MCP with a trace |
| Sun 11-8 | Workflow 2 (PTO request guidance), failure handling, mock-action confirmation | Both workflows work locally |
| Mon 11-9 | FastAPI /chat + /health, chat UI, **first Render deploy** | Public URL works (even if rough) |
| Tue 11-10 | Tests (app start + MCP discovery/call), GitHub Actions, deploy-on-green | CI green on push |
| Wed 11-11 → Thu 11-12 | Eval set (20-30 items + gold), runner, metrics, latency p50/p95, one ablation | Results saved in evaluation/results/ |
| Fri 11-13 | design-and-evaluation.md, ai-tooling.md, deployed.md, architecture diagram; rehearse demo | All required files in repo |
| Sat 11-14 | Record demo (7-10 min), share repo with `quantic-grader`, final checks | Submission ready |
| Sun 11-15 | Buffer + submit (repo link + video link) | Submitted |

Rules of thumb: deploy early (11-9), keep each day's work demoable, and log AI-tooling notes in ai-tooling.md as we go.
- Progress: see PROGRESS.md (update after each session)
