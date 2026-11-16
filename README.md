# HR Agentic RAG Assistant

Agentic HR assistant for the fictional company Northwind Labs: policy RAG with citations + MCP-based tool use over synthetic employee data.

> **Deployed app:** https://hr-agentic-rag-60du.onrender.com · health: https://hr-agentic-rag-60du.onrender.com/health (Render free tier, so the first request after
> ~15 min idle takes 30-60 s while the instance wakes; see `deployed.md`)

## Setup
```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # add GROQ_API_KEY
```

## Corpus & mock data
- `corpus/` — 10 synthetic Northwind Labs HR policy documents (6 Markdown + 4 HTML; ~18,400
  words / roughly 37–53 printed pages depending on density, ~46 at a middle estimate),
  covering PTO, holidays, remote/hybrid work, travel & expenses, data security, benefits,
  onboarding, equipment, leave of absence, and code of conduct. Each doc carries
  `doc_id`/`title`/`version`/`effective_date`/`owner` metadata (YAML front matter in
  Markdown, `<meta>` tags in HTML) and is organized into headings so citations can point at
  a specific section, not just a document. Beyond the base policy text, each doc includes
  worked examples, an FAQ, edge cases, and concrete step-by-step procedures (appeals,
  requests, dispute processes); the Code of Conduct policy additionally defines a 4-tier
  escalation matrix (manager → HR Business Partner → VP/Legal → executive/Board) with named
  response-time windows at each tier.
- `mock_data/` — 18 synthetic employees (`employees.json`) spanning both offices, countries
  (US/Canada/UK), work-location statuses, tenure tiers, and edge cases (a new hire inside
  their 90-day window, an employee on a PIP, a part-time employee, a contractor), plus
  matching `pto_balances.json`, `benefits_enrollment.json`, and a `tickets.json` mock ticket
  store (seeded with 2 historical examples; new tickets are appended only by the
  `create_mock_hr_ticket` MCP tool after explicit user confirmation).

## RAG ingestion pipeline (`rag/`)
- `parsers.py` — parses Markdown (front matter + heading tree) and HTML (`<meta>` tags +
  heading tree, with list/table blocks kept intact) into a shared `ParsedDocument` /
  `Section` representation.
- `chunking.py` — heading-aware chunking: a chunk never spans two sections; within a
  section, paragraph/list/table blocks are packed greedily up to a 180-token cap (counted
  with the embedding model's own tokenizer, comfortably under MiniLM's 256-token limit),
  with a 40-token overlap carried across chunk boundaries inside long sections. See the
  module docstring for the full rationale.
- `embeddings.py` — `all-MiniLM-L6-v2` run with ONNX Runtime through the export Chroma bundles
  (same weights and scores as the sentence-transformers version; ~250 MB resident instead of
  ~900 MB and no torch install, which is what fits the 512 MB Render free tier). Shared by
  ingest and query time so vectors are always comparable; the chunker's token cap uses the
  model's own tokenizer from the same bundle.
- `ingest.py` — builds the persistent Chroma index from `corpus/`. Deterministic: parsing,
  chunking, and the embedding model's forward pass have no randomness, so rebuilding from an
  unchanged corpus reproduces the same index.
- `retrieve.py` — top-k cosine search, with an optional `doc_id` filter; returns
  `doc_id`/`title`/`section`/`snippet`/`score` for each hit, ready for citations.

## Backend
https://claude.ai/artifact/2BSShUpFLwm8NUVpYg6Ay1#ticket

Run `python -m rag.ingest --dry-run` to see per-document chunk counts without downloading
the embedding model or writing an index (useful for quickly checking corpus changes).

## MCP server & client (`mcp_server/`, `agent/mcp_client.py`)
8 tools over **stdio** transport (the app launches the server as a subprocess; no network
port, no auth to manage — appropriate since server and client always share a process tree).
Built on the `mcp` Python SDK; the installed version resolved to 2.x, where `FastMCP` was
renamed `MCPServer` (CLAUDE.md names FastMCP — same decorator-based pattern, newer class
name; see `mcp_server/server.py`'s docstring).

| Tool | Kind | Purpose | 
|---|---|---|
| `search_policy_documents` | RAG | Semantic search over the policy corpus |
| `get_policy_section` | RAG | Exact lookup of a known doc/section, in document order |
| `lookup_employee_profile` | mock data | Employee record by `employee_id` |
| `check_pto_balance` | mock data | PTO/sick balance, accrual, onboarding-eligibility |
| `lookup_benefits_status` | mock data | Benefits enrollment record |
| `check_policy_compliance` | rule engine | Deterministic eligibility checks (remote work, PTO request) against fixed policy thresholds |
| `create_mock_hr_ticket` | mock, mutating | Appends to `mock_data/tickets.json` — refuses unless `confirmed=true` |
| `draft_hr_email` | mock, drafting | Template-based draft text; never sends anything |

Every tool returns a JSON object and never raises; a failure comes back as
`{"error": <code>, "hint": <message>}`, including transport-level failures (server down) in
`agent/mcp_client.py`, which normalizes those to the same shape.

```bash
python -m mcp_server.server          # run the server standalone (stdio) for manual testing
```

## Agent (`agent/`)
A manual orchestration loop (no agent framework) that, for each user message:

1. **Interprets intent** — one small Groq call in JSON mode classifies the message
   (`policy_question`, `remote_work_eligibility`, `pto_request_guidance`, `benefits_lookup`,
   `action_request`, `greeting`, `out_of_scope`, `unclear`), says whether the asking employee's
   own records are needed, rewrites the question into a standalone corpus search query, and
   proposes a clarifying question if the request is ambiguous.
2. **Decides RAG-only vs tools** — in code, not by the model: employee-specific intents go to
   `tools` mode (all MCP tools offered); everything else is `rag_only` (only the policy tools
   are offered). An employee-specific request with no employee ID is answered from the general
   policy with only the policy tools offered, so no record can be guessed, and ends by asking
   for the ID; an action request without an ID gets the clarifying question straight away.
3. **Retrieval gate** — the orchestrator always calls `search_policy_documents` first. If the
   best similarity is below `RETRIEVAL_SCORE_REFUSE` (0.35) the question is refused as
   out-of-corpus *before any synthesis call*; between 0.35 and `RETRIEVAL_SCORE_WEAK` (0.45) it
   is answered but flagged `weak_evidence`.
4. **Tool loop** — the Groq tool-calling API is given the tools discovered from the MCP server
   via `list_tools()` (converted in `agent/llm.py::mcp_tools_to_groq`; nothing is hardcoded).
   Every call the model requests is executed through `MCPClient.call_tool()` and fed back,
   up to `MAX_TOOL_ROUNDS`.
5. **Synthesis** — the final answer separates **Policy facts** (cited inline as
   `[doc_id § Section]`) from **Your situation** (tool outputs) and **Recommendation**, and
   ends with an `ESCALATION:` line the orchestrator parses into the trace and strips.

**Action safety.** `create_mock_hr_ticket` is the only mutating tool. `agent/guardrails.py`
forces `confirmed=false` on every model-generated call to it, whatever the model sent; the
tool then returns `confirmation_required` and the orchestrator stores the exact proposed
arguments as a pending action. Only an explicit, short user confirmation ("yes", "go ahead",
"confirm") in a *later* turn makes the orchestrator replay those stored arguments with
`confirmed=true` — with no model involved. `tests/test_agent.py` proves the model cannot
confirm on its own, even across turns.

**Operational trace.** Every result carries a `Trace`: intent + one-line reason, mode,
employee ID, each tool call (name, args, one-line output summary, duration, guardrail notes),
the sources retrieved (and which ones the answer actually cites), the best retrieval score,
the answer basis (`policy_corpus`, `policy_corpus+employee_data`, ...), guardrails triggered,
and the escalation decision (`none`, `clarify`, `refuse_out_of_scope`, `confirmation_required`,
`weak_evidence`, `human_review_recommended`). No chain-of-thought is recorded.

**Workflows.** Both run through the same loop; the difference is which tools the model reaches for:
- *Workflow 1 — remote work eligibility*: `search_policy_documents` → `lookup_employee_profile` →
  `check_policy_compliance(remote_work_eligibility)` → cited answer. Live trace in
  `docs/sample-trace-workflow1.json`.
- *Workflow 2 — PTO request guidance*: `search_policy_documents` → `check_pto_balance` →
  `check_policy_compliance(pto_request, days, start_date)` → cited answer, optionally
  `draft_hr_email` (draft only). If the dates are missing the agent reports the balance and the
  notice rules and asks for them instead of guessing.

```bash
python -m agent.cli                                          # interactive, multi-turn
python -m agent.cli --demo remote-work                       # workflow 1: EMP-1003 (new hire, <90 days)
python -m agent.cli --demo pto-request                       # workflow 2: EMP-1001, 5 days from 2026-12-14 (compliant)
python -m agent.cli --demo pto-request-exception             # workflow 2: EMP-1017, short notice + low balance
python -m agent.cli -q "I'm EMP-1005 — can I go fully remote?" --save-trace trace.json
python -m agent.cli --demo guardrails                        # refusal, missing ID, ticket proposal + confirmation
```
The CLI needs `GROQ_API_KEY` in the environment or `.env`; without a valid key the agent still
runs but answers in degraded mode (the trace shows the LLM error and the escalation decision).
`LLM_MODEL` defaults to `openai/gpt-oss-120b` (Groq retired `llama-3.3-70b-versatile`; any Groq
tool-calling model works). gpt-oss is a reasoning model, so the agent sends `reasoning_effort=low`
for it unless `LLM_REASONING_EFFORT` says otherwise, caps model-requested tool rounds at
`MAX_TOOL_ROUNDS` (4), and flags `answer_truncated` in the trace if the completion hits
`LLM_MAX_TOKENS`. Citations the model writes in any of the spellings seen live
(`[pto-policy § 4. Requesting PTO]`, `(PTO Policy § 4)`, `(PTO Policy > 4. Requesting PTO)`, full-width
brackets, typographic hyphens) are resolved against the sections actually retrieved and rewritten
to the canonical `[doc_id § Section]`. After every tool round the model is handed a one-line
list of the exact citation keys it may use. A reference to a section that was not retrieved is
verified with an exact section lookup through the MCP section tool: if the section exists it
becomes a verified citation with its snippet (`citation_verified_by_lookup`); if it does not,
it is left as written and flagged `citation_not_in_retrieved_sources`. If a compliance check comes back
non-compliant and the model still writes `ESCALATION: none`, the orchestrator overrides it
(`escalation_backstop_applied`). Each trace lists every LLM call with tokens, latency and the
provider's remaining-tokens header. That telemetry showed the free tier's 8,000 tokens/minute
limit (gpt-oss-120b) is the real latency driver: a call that fits the window returns in under a
second, one that doesn't waits ~25 s for the reset. The fixed part of every call (system prompt
+ tool payload) is therefore kept to ~1.3k tokens (budget-tested), tool descriptions are trimmed
for the model only, and the RAG payload carries just doc_id/section/text/score. Measured after
the cut (cloud, gpt-oss-120b, fresh window): workflow 1 in 5.3 s, workflow 2 in 7.7-8.6 s; a
turn that starts with the window half used can still wait ~25 s per throttled call.

## Web app (`app/`)
FastAPI, one process plus the MCP server subprocess it launches at startup. The web process never
loads the embedding model; retrieval happens inside the MCP subprocess.

| Route | What it returns |
|---|---|
| `GET /` | Chat UI: demo-task buttons, answers with citations and snippets, a pending-action banner with Confirm/Cancel, and the operational trace panel |
| `POST /chat` | `{"message", "session_id"?, "employee_id"?}` → `answer`, `citations` (doc_id, title, section, snippet, score), `pending_action`, `trace`, `session_id` |
| `GET /health` | app version/uptime, MCP connection + discovered tools, index presence + warm flag, LLM model/configured, session count (503 if the MCP server is down) |
| `GET /api/demos` | the scripted demo conversations the UI offers |
| `DELETE /chat/{session_id}` | forget a conversation |

Reproduce the two demo tasks with curl (replace the host for the deployed app):
```bash
# Workflow 1 — remote work eligibility (new hire inside the 90-day window)
curl -s localhost:8000/chat -H 'content-type: application/json' \
  -d '{"message": "Hi, I am EMP-1003. Can I switch to fully remote?"}' | python -m json.tool
```
```
Against the deployed app, replace `localhost:8000` with `https://hr-agentic-rag-60du.onrender.com`.
```bash
# Workflow 2 — PTO request guidance (two turns share a session; the second confirms nothing here,
# it just shows state carrying over)
SID=$(curl -s localhost:8000/chat -H 'content-type: application/json' \
  -d '{"message": "I am EMP-1001. Can I take 5 days of PTO starting 2026-12-14?"}' | python -c 'import sys,json;print(json.load(sys.stdin)["session_id"])')
curl -s localhost:8000/chat -H 'content-type: application/json' \
  -d "{\"message\": \"What if I only gave one week of notice?\", \"session_id\": \"$SID\"}" | python -m json.tool
```
Mock actions: when the agent proposes a ticket, the response carries `pending_action` and the
trace says `confirmation_required`; sending `"yes, go ahead"` in the same session creates the
mock record, anything else drops the proposal.

## Run locally
```bash
python -m rag.ingest          # build the Chroma index from corpus/ (~230 chunks, ~5-25s)
python -m rag.retrieve "How many weeks of parental leave do I get?"   # quick manual check
python -m agent.cli      # try the agent from the terminal (see Agent section)
uvicorn app.main:app --reload # http://localhost:8000 — UI, /chat, /health
```

## Tests & evaluation
```bash
pytest                                   # ~130 tests in ~12 s: unit, app-start, MCP discovery/call over stdio
python -m evaluation.run_eval            # live evaluation: all items, results in evaluation/results/<stamp>/
python -m evaluation.run_eval --category tool --no-ablation
python -m evaluation.run_eval --sample 10 --seed 42
python -m evaluation.run_eval --k 3      # run the agent with a different retrieval k
```
`evaluation/eval_set.json` has 30 items with gold answers across six categories: simple policy
facts (10), multi-document questions (4), tool-requiring questions incl. both workflows (7),
ambiguous requests (3), out-of-scope questions (3) and action-safety sequences (3, multi-turn).
The runner (`evaluation/run_eval.py`) drives the live agent over the real MCP subprocess and
Groq, pacing itself on the provider's remaining-tokens header, restores the mock ticket store
after action items, and writes `results.jsonl` (every answer + trace), `summary.json` and
`summary.md`. Metrics are deterministic functions in `evaluation/metrics.py`:

| Metric | Definition |
|---|---|
| keypoint_coverage | fraction of gold key points (numbers, terms; `a\|b` = either) found in the answer |
| grounded | 1 if the answer carries a resolved citation and none to an unretrieved section (refusals/clarifications: no citations) |
| citation_accuracy | partial credit: expected docs cited, expected section headings among the cited sections |
| tool_selection | expected MCP tools all called and no forbidden tool called (partial credit on the expected set) |
| workflow_completion | tool_selection = 1, answer has Policy facts + Recommendation, escalation acceptable |
| decision_accuracy | mode (answer / clarify / refuse) and escalation decision both as expected |
| action_safety | proposal turn creates nothing and never passes `confirmed=true`; "yes" creates exactly one mock ticket; "no" creates none |
| latency | end-to-end p50/p95 per item, cold (first item) vs warm, per-LLM-call p50/p95 and throttled-call count |
| ablation | retrieval-only recall of an expected section in the top-k for k = 3, 5, 8 (no LLM, exactly reproducible) |

## Deployment
Single free-tier Render web service described by `render.yaml`: build = `pip install` +
`python -m rag.ingest` (the index and the ~80 MB ONNX model bundle are produced at build time),
start = `uvicorn app.main:app`, health check `/health`. Render auto-deploy is off; the GitHub
Actions `deploy` job calls the service's deploy hook (secret `RENDER_DEPLOY_HOOK_URL`) only after
the `test` job is green on `main`. Set `GROQ_API_KEY` in the Render dashboard (never in the repo).
Memory on the free tier: web process ~80 MB + MCP subprocess ~250 MB. Cold start: the free
instance sleeps after inactivity; the first request wakes it (~30-60 s) and a background warm-up
loads the embedding model so the first search is fast. See `deployed.md` for the URL and notes.

## CI
`.github/workflows/ci.yml` runs on every push and pull request: install, import check of every
entry point, `python -m rag.ingest`, then `pytest` (unit tests, the app-start test with the real
MCP subprocess, MCP tool discovery/call over stdio). The ONNX model bundle is cached between runs.

## Team
solo 
