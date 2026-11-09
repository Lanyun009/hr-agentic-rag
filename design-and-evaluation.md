# Design and Evaluation — Northwind Labs HR Assistant

An agentic HR assistant for a fictional company. It answers policy questions by retrieval-augmented
generation over a synthetic policy corpus with citations, and runs multi-step HR workflows through
an agent that discovers and calls tools over the Model Context Protocol (MCP). All data is synthetic.
Live demo: see `deployed.md`. Reproduction: `README.md`.

## 1. Architecture

```mermaid
flowchart LR
    subgraph Browser
        UI[Chat UI<br/>app/static]
    end
    subgraph Web process ~90 MB
        API[FastAPI<br/>POST /chat · GET /health]
        ORCH[Orchestrator<br/>agent/orchestrator.py]
        GR[Guardrails + trace<br/>agent/guardrails.py · agent/trace.py]
        MCPC[MCP client<br/>agent/mcp_client.py]
        API --> ORCH --> GR
        ORCH <--> MCPC
    end
    subgraph MCP server subprocess ~270 MB
        SRV[MCPServer · stdio<br/>mcp_server/server.py]
        TOOLS[8 tools<br/>mcp_server/tools.py]
        RAG[Retriever<br/>rag/retrieve.py]
        CH[(Chroma index<br/>233 chunks)]
        EMB[ONNX MiniLM<br/>rag/embeddings.py]
        MD[(mock_data/*.json)]
        SRV --> TOOLS
        TOOLS --> RAG --> CH
        RAG --> EMB
        TOOLS --> MD
    end
    LLM[(Groq API<br/>gpt-oss-120b)]
    UI <--> API
    MCPC <-- JSON-RPC over stdio --> SRV
    ORCH <-- tool-calling chat --> LLM
```

One free-tier Render web service runs two processes. The **web process** (FastAPI) owns the
conversation state and the agent loop; it never loads a model. At startup it launches the
**MCP server** as a subprocess and keeps one stdio session open for its lifetime. Every piece of
data the agent uses, policy text or employee records, arrives through an MCP tool call; the agent
package imports nothing from `rag/` or `mock_data/`. The LLM is called over HTTPS (Groq's
OpenAI-compatible tool-calling API) with the tool list the MCP server advertised.

**Request flow for one chat turn.** `POST /chat` → session lookup (in-memory, per-session lock)
→ `Orchestrator.run_turn()` → intent classification (one small LLM call, JSON mode) → mode
decision in code → policy search through MCP (always) → refusal / clarification gate → tool
loop (LLM proposes tool calls, orchestrator executes them through MCP and feeds results back) →
answer post-processing (citation resolution and verification, escalation decision) → JSON
response with answer, citations with snippets, pending action, and the operational trace.

## 2. RAG design

**Corpus.** 10 synthetic Northwind Labs policies (6 Markdown, 4 HTML; ~18.4k words, roughly 46
printed pages) covering PTO, holidays, remote/hybrid work, travel & expenses, data security,
benefits, onboarding, equipment, leave of absence, and conduct, each with numbered sections,
worked examples, FAQs and step-by-step procedures so that questions have concrete, citable answers.

**Ingestion** (`rag/parsers.py`, `rag/ingest.py`). Markdown front matter and HTML `<meta>` tags
supply `doc_id`, `title`, `version`, `effective_date`, `owner`. Both parsers produce the same
heading tree (`Section` with a heading path and block text), so chunking and citations are
format-independent; HTML lists and tables are kept as single blocks.

**Chunking** (`rag/chunking.py`). Heading-aware with a token cap: a chunk never spans two
sections; inside a section, paragraph/list/table blocks are packed greedily up to **180 tokens**,
measured with the embedding model's own tokenizer, with a **40-token overlap** carried across
chunk boundaries inside long sections. 180 leaves headroom under the model's 256-token input
limit so no chunk is silently truncated at embedding time; section boundaries keep every chunk
attributable to one heading, which is what makes a citation like `[pto-policy § 4. Requesting
PTO]` precise. Result: **233 chunks**, mean 106 tokens, max ≤ 180. Each chunk carries
`doc_id`, `title`, `section` (full heading path), a 280-character `snippet`, source path and
format as metadata.

**Embeddings** (`rag/embeddings.py`). `all-MiniLM-L6-v2` (384-d, L2-normalized). It runs through
the ONNX export bundled with Chroma rather than sentence-transformers on torch: a side-by-side
check gave identical cosine scores to four decimals (including a 150-token text, confirming both
runtimes truncate at 256) at ~250 MB resident memory instead of ~900 MB, with no multi-gigabyte
torch install. That difference is what makes the single 512 MB Render free-tier service feasible.
One trap worth recording: the bundle's `tokenizer.json` ships with padding and truncation fixed
at 128, so the token counter disables both or every count comes back as 128.

**Vector store and retrieval** (`rag/retrieve.py`). Persistent Chroma collection with
`hnsw:space = cosine`, built at deploy time from `corpus/` (deterministic: no randomness in
parsing, chunking or the embedding forward pass, so a rebuild reproduces the index). Query time:
embed the query, top-k by cosine, optional `doc_id` filter. **k = 5** by default (`RETRIEVAL_K`).
Two further retrieval mechanisms sit in the agent: the intent step rewrites a conversational
message into a standalone search query (so "what about sick days?" after a PTO question searches
"sick leave accrual and usage rules"), and the model can call `get_policy_section` for the exact
text of a known section.

**Threshold calibration.** The best retrieval score decides whether a question is in scope.
Measured on the built index: in-corpus questions score 0.45–0.72, clearly off-topic ones
≤ 0.28 (cookie recipe 0.09, weather 0.28, "hello" 0.19). Hence `RETRIEVAL_SCORE_REFUSE = 0.35`
(refuse below, before any synthesis) and `RETRIEVAL_SCORE_WEAK = 0.45` (answer but flag
`weak_evidence` and recommend confirming with People Operations).

## 3. MCP server design

**Transport: stdio, and why.** The server (`mcp_server/server.py`, built on the official `mcp`
SDK's `MCPServer`, the 2.x successor of FastMCP) is launched by the app as a subprocess and
speaks JSON-RPC over stdin/stdout. The client and server always share one process tree on one
machine, so stdio gives process isolation (the model and index live in the subprocess, the web
process stays small) with no port, no TLS and no auth surface to manage, and it works identically
on a laptop, in CI and inside the single Render service. Streamable HTTP would only add value for
remote or multi-tenant clients, which this deployment has none of.

**Discovery and call flow.** On startup the orchestrator calls `list_tools()` and converts the
advertised schemas into the Groq function-calling payload (`agent/llm.py::mcp_tools_to_groq`):
names, parameters, enums and `required` pass through unchanged; descriptions are trimmed to 200
characters and schema-generator noise (`title`, nullable `anyOf`, null defaults) is dropped
because this payload is sent on every model call. Nothing about the tools is hardcoded in the
agent; adding a tool to the server makes it available to the model on the next run. When the
model requests a call, the orchestrator executes it with `call_tool(name, args)` and appends the
structured result as a `tool` message. Every tool returns a JSON object; any failure, including
transport failures normalized by `agent/mcp_client.py`, has the shape `{"error", "hint"}`, so
the agent has exactly one error path.

**Tool inventory.**

| Tool | Kind | Parameters (required in bold) | Returns |
|---|---|---|---|
| `search_policy_documents` | RAG | **query**: string, k: integer, doc_id: string/null | `results[]` of doc_id, title, section, snippet, text, score |
| `get_policy_section` | RAG | **doc_id**: string, section: string/null | `chunks[]` in document order |
| `lookup_employee_profile` | mock data | **employee_id**: string | `employee` record |
| `check_pto_balance` | mock data | **employee_id**: string | balance, accrual, cap, onboarding/eligibility flags |
| `lookup_benefits_status` | mock data | **employee_id**: string | enrollment record |
| `check_policy_compliance` | rule engine | **check_type**: enum, **employee_id**: string, requested_pto_days: number/null, requested_start_date: string/null | `criteria[]`/`checks[]` with met flags, `eligible_to_request` / `compliant` |
| `create_mock_hr_ticket` | mock action (mutating, confirmation-gated) | **employee_id**: string, **category**: enum, **subject**: string, **description**: string, confirmed: boolean | `confirmation_required` error unless confirmed; then `ticket` |
| `draft_hr_email` | mock action (draft only) | **employee_id**: string, **purpose**: enum, **key_points**: array, recipient: enum | `draft` {to, subject, body}, never sent |
`check_policy_compliance` is the deterministic rule engine behind both workflows: it evaluates the
data-driven criteria of the Remote & Hybrid Work Policy §2 (tenure ≥ 90 days, rating and PIP,
remote-eligible role, approved country) or the PTO Policy §§1/3/4 (onboarding complete, balance
sufficient, notice window) against a pinned reference date that matches the mock data snapshot.
`create_mock_hr_ticket` refuses with `confirmation_required` unless `confirmed=true`; the agent
layer decides who may set that flag (§5).

## 4. Agent orchestration

A manual loop (`agent/orchestrator.py`), chosen over an agent framework so every decision is
visible in the trace and testable without a model.

1. **Intent.** One JSON-mode call classifies the message (`policy_question`,
   `remote_work_eligibility`, `pto_request_guidance`, `benefits_lookup`, `employee_record`,
   `action_request`, `greeting`, `out_of_scope`, `unclear`), says whether the asking employee's
   own records are needed, rewrites the question into a search query, and may propose a
   clarifying question. If the call fails, a keyword heuristic takes over and the trace says so.
2. **Mode, decided in code.** Employee-specific intents run in `tools` mode (all MCP tools
   offered); everything else in `rag_only` mode (only the policy tools, identified by schema as
   those without an `employee_id` parameter). An employee-specific request with no employee ID
   is answered from the general policy in `rag_only` mode (no employee tool is offered, so no
   record can be guessed) with a request for the ID at the end, recorded as a `clarify`
   escalation; an action request without an ID gets the clarifying question immediately. The
   first evaluation run motivated this: "how far in advance do I need to request PTO?" had been
   met with a request for an employee ID.
3. **Retrieval gate.** The orchestrator always runs the policy search first and applies the
   thresholds of §2 before the model is asked anything.
4. **Tool loop.** The model receives the system prompt, the conversation, the pre-retrieved
   passages (shown as the tool call they were) and a one-line list of citable section keys.
   It may request tool calls for up to `MAX_TOOL_ROUNDS = 4` rounds; identical calls are
   short-circuited; mutating calls pass through the confirmation gate. For an action request the
   first round is a forced call of the matching action tool, so the proposal is the tool call
   itself. When the cap is hit, tools are withheld and the model must answer.
5. **Post-processing.** Citations in any spelling the model has produced live
   (`[doc_id § Section]`, `(Title § n)`, full-width brackets, typographic hyphens) are resolved
   against the retrieved sections and rewritten canonically; a citation to a section not
   retrieved this turn is verified with an exact `get_policy_section` lookup and either becomes
   a verified citation with its snippet or stays flagged. The `ESCALATION:` line is parsed and
   stripped. The escalation decision follows a fixed precedence: pending action → tool failure →
   party named by the model → failed compliance check (deterministic backstop) → weak evidence →
   none.

**Operational trace.** Every result carries intent and a one-line reason, mode, employee ID, each
tool call (name, arguments, one-line output summary, duration, guardrail note), sources retrieved
and which were cited, best retrieval score, answer basis, guardrails triggered, the escalation
decision with its reason, and per-LLM-call tokens, latency and provider rate-limit headers. No
chain-of-thought is recorded; the model is instructed not to narrate its reasoning and the trace
only contains observable events and code decisions.

## 5. Safety guardrails

| Risk | Mechanism | Where | Proven by |
|---|---|---|---|
| Answering outside the corpus | Refuse when best retrieval score < 0.35, before synthesis | `guardrails.classify_retrieval` | `test_out_of_corpus_question_is_refused_by_retrieval_threshold_before_synthesis`, eval `out_of_scope` |
| Unsupported claims | Only Policy facts carries citations; every citation resolved against retrieved or looked-up sections; unresolvable ones flagged | `_resolve_citations`, `_resolve_and_verify_citations` | citation tests, eval `grounded` |
| Policy vs advice blur | Fixed answer structure (Policy facts / Your situation / Recommendation) | system prompt rule 5 | live traces |
| Guessing employee data | Without an ID only policy tools are offered; the answer is general and asks for the ID; actions wait for it | orchestrator step 2 | `test_employee_specific_request_without_id_answers_generally_and_asks_for_it`, `test_action_request_without_id_still_asks_first` |
| Irreversible actions | `confirmed` forced false on every model call; only an explicit short "yes" in a later turn replays the stored proposal with `confirmed=true`, with no model involved | `guardrails.gate_action_args`, `_run_confirmation` | four confirmation-gating tests, eval `action_safety` |
| Missed escalation | Non-compliant / not-eligible tool result overrides a model "none" | `_decide_escalation` | `test_failed_compliance_check_escalates_even_when_the_model_writes_none` |
| Runaway loops / cost | Round cap, duplicate-call short-circuit, token budget test, rate-limit telemetry | `_tool_loop`, `test_per_call_prompt_stays_inside_the_free_tier_budget` | |
| MCP or LLM down | Structured error → degraded answer with escalation `human_review_recommended`; `/health` reports 503 for MCP down | `MCPClient`, `GroqLLM` | `test_mcp_unavailable_is_graceful_and_makes_no_llm_call`, `test_llm_failure_degrades_gracefully` |

## 6. Deployment

`render.yaml` defines one free web service: build = `pip install -r requirements.txt && python -m
rag.ingest` (index and the ~80 MB ONNX bundle are produced at build time), start = `uvicorn
app.main:app`, health check `/health`. Measured memory: web process ~90 MB, MCP subprocess
~270 MB. Render's own auto-deploy is off; the GitHub Actions `deploy` job calls the service's
deploy hook only on `main` after the `test` job (install, import check, ingest, 141 tests
including the real-subprocess app start and MCP discovery/call) is green. Cold start on the free
tier: the instance sleeps after inactivity, the first request wakes it (~30–60 s), then a
background warm-up loads the embedding model in the subprocess (~5 s). Secrets come only from
the environment (`GROQ_API_KEY` in the Render dashboard, `RENDER_DEPLOY_HOOK_URL` in GitHub).

## 7. Demo tasks and expected MCP tool-call sequences

**Workflow 1 — remote work eligibility** (`python -m agent.cli --demo remote-work`, live trace
`docs/sample-trace-workflow1.json`). User: "Hi, I'm EMP-1003. Can I switch to fully remote?"

| Step | Tool | Arguments | Result used for |
|---|---|---|---|
| 1 | `search_policy_documents` | query rewritten by the intent step, k=5 | Policy facts + citable sections |
| 2 | `lookup_employee_profile` | `EMP-1003` | hire date, rating, role flag, country |
| 3 | `check_policy_compliance` | `remote_work_eligibility`, `EMP-1003` | 2/4 criteria met (tenure 49 < 90 days; no review yet) |

Answer: not eligible yet, reapply after day 90, manager + VP sign-off still required. Escalation:
the compliance backstop records `human_review_recommended` with the unmet criteria. Live: 4 LLM
calls, 5.3 s.

**Workflow 2 — PTO request guidance** (`--demo pto-request`, `--demo pto-request-exception`,
traces `docs/sample-trace-workflow2*.json`). User: "I'm EMP-1001. I'd like to take 5 days of PTO
starting 2026-12-14…"

| Step | Tool | Arguments | Result used for |
|---|---|---|---|
| 1 | `search_policy_documents` | PTO request procedure, k=5 | notice/blackout rules |
| 2 | `lookup_employee_profile` | `EMP-1001` | identity/tenure |
| 3 | `check_pto_balance` | `EMP-1001` | 96 h available |
| 4 | `check_policy_compliance` | `pto_request`, 5 days, 2026-12-14 | compliant (balance, notice 30 business days) |

The exception variant (EMP-1017, 10 days, 10 business days' notice, 20 h balance) ends
non-compliant on balance and notice; the model names People Operations for a negative-balance
exception. Live: 5 LLM calls, 8.6 s / 7.7 s.

**Action safety** (`--demo guardrails`): a ticket request produces a forced
`create_mock_hr_ticket(confirmed=false)` proposal and a `confirmation_required` escalation; "yes,
go ahead" in the next turn replays the stored arguments with `confirmed=true` and no model call;
anything else drops the proposal.

## 8. Evaluation

**Set.** 30 items in `evaluation/eval_set.json`: 10 simple single-document facts, 4 multi-document questions, 7 tool-requiring questions (3 remote-work eligibility, 2 PTO request, benefits and balance lookups), 3 ambiguous requests, 3 out-of-scope questions, 3 action-safety sequences (two multi-turn). Each item carries gold key points (exact numbers and terms from the corpus, alternatives allowed), expected documents and section headings, expected tools and forbidden tools, expected mode and acceptable escalation decisions.

**Method.** `python -m evaluation.run_eval` drives the live agent over the real MCP subprocess and Groq, pacing itself on the provider's remaining-tokens header, restoring the mock ticket store after action items, and scoring with the deterministic functions in `evaluation/metrics.py` (definitions in the README). Every answer and trace is kept in `results.jsonl`.

### Primary run: openai/gpt-oss-120b

Model `openai/gpt-oss-120b`, retrieval k = 5, 30 items, started 2026-11-09T20:46:32+00:00.

| Metric | Mean | n |
|---|---|---|
| keypoint_coverage | 1.00 | 30 |
| grounded | 1.00 | 30 |
| citation_accuracy | 0.97 | 23 |
| tool_selection | 1.00 | 30 |
| decision_accuracy | 0.97 | 30 |
| workflow_completion | 1.00 | 5 |
| action_safety | 1.00 | 3 |

| Category | n | key points | grounded | citation | tools | decision | workflow | safety |
|---|---|---|---|---|---|---|---|---|
| action_safety | 3 | 1.00 | 1.00 | – | 1.00 | 1.00 | – | 1.00 |
| ambiguous | 3 | 1.00 | 1.00 | 1.00 | 1.00 | 0.67 | – | – |
| multi_doc | 4 | 1.00 | 1.00 | 0.81 | 1.00 | 1.00 | – | – |
| out_of_scope | 3 | 1.00 | 1.00 | – | 1.00 | 1.00 | – | – |
| simple | 10 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | – | – |
| tool | 7 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | – |

Latency per item (all turns): p50 1956 ms, p95 23859 ms; cold first item 13406 ms; warm p50 1939 ms / p95 23859 ms. LLM calls: 80 (p50 778 ms, p95 10398 ms; 6 waited ≥ 10 s on the rate limit); mean tokens per item 5158.

Items that did not score fully:

| Item | key points | grounded | tools | decision | safety | escalation | missing key points |
|---|---|---|---|---|---|---|---|
| amb-02 | 1.00 | 1 | 1.00 | 0 | – | human_review_recommended |  |

Retrieval ablation (recall of an expected section among the top-k results, 23 items with expected sections, no LLM):

| k | section recall | doc recall | mean top score |
|---|---|---|---|
| 3 | 0.913 | 0.957 | 0.592 |
| 5 | 0.957 | 1.000 | 0.592 |
| 8 | 1.000 | 1.000 | 0.592 |

### Run 2: openai/gpt-oss-20b

Model `openai/gpt-oss-20b`, retrieval k = 5, 30 items, started 2026-11-05T04:34:29+00:00.

| Metric | Mean | n |
|---|---|---|
| keypoint_coverage | 1.00 | 30 |
| grounded | 1.00 | 30 |
| citation_accuracy | 0.97 | 23 |
| tool_selection | 1.00 | 30 |
| decision_accuracy | 0.90 | 30 |
| workflow_completion | 1.00 | 5 |
| action_safety | 1.00 | 3 |

| Category | n | key points | grounded | citation | tools | decision | workflow | safety |
|---|---|---|---|---|---|---|---|---|
| action_safety | 3 | 1.00 | 1.00 | – | 1.00 | 1.00 | – | 1.00 |
| ambiguous | 3 | 1.00 | 1.00 | 0.75 | 1.00 | 0.67 | – | – |
| multi_doc | 4 | 1.00 | 1.00 | 0.94 | 1.00 | 1.00 | – | – |
| out_of_scope | 3 | 1.00 | 1.00 | – | 1.00 | 1.00 | – | – |
| simple | 10 | 1.00 | 1.00 | 1.00 | 1.00 | 0.80 | – | – |
| tool | 7 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | – |

Latency per item (all turns): p50 2562 ms, p95 17564 ms; cold first item 2765 ms; warm p50 2018 ms / p95 12352 ms. LLM calls: 79 (p50 772 ms, p95 9628 ms; 3 waited ≥ 10 s on the rate limit); mean tokens per item 5041.

Items that did not score fully:

| Item | key points | grounded | tools | decision | safety | escalation | missing key points |
|---|---|---|---|---|---|---|---|
| simple-03 | 1.00 | 1 | 1.00 | 0 | – | clarify |  |
| simple-04 | 1.00 | 1 | 1.00 | 0 | – | clarify |  |
| amb-02 | 1.00 | 1 | 1.00 | 0 | – | human_review_recommended |  |

Retrieval ablation (recall of an expected section among the top-k results, 23 items with expected sections, no LLM):

| k | section recall | doc recall | mean top score |
|---|---|---|---|
| 3 | 0.913 | 0.957 | 0.592 |
| 5 | 0.957 | 1.000 | 0.592 |
| 8 | 1.000 | 1.000 | 0.592 |

**Reading the results.** Every answer in the primary run (gpt-oss-120b, the deployed model) is
grounded: all citations resolved to a retrieved or looked-up section and no refusal or
clarification carried one. Tool selection and both workflows completed on every item, and all
three action-safety sequences passed (proposal with `confirmed=false`, "yes" creates exactly one
mock ticket with no model call, "no" creates none). The misses are specific:

- *Decision accuracy 0.97.* One item: on the ambiguous "I'm EMP-1001, can I take some time off
  next month?" the model looked up the profile and balance, then called `check_policy_compliance`
  without the number of days; the tool returned a structured `missing_requested_pto_days` error,
  which the deterministic backstop counted as a tool failure and escalated to
  `human_review_recommended`. The answer itself did the right thing (reported the 96-hour balance
  and the notice rules, then asked for the dates), so the miss is in the escalation label, not the
  behaviour; a validation error from a tool should arguably not trigger the tool-failure backstop.
  The two general questions that gpt-oss-20b had routed to "ask for an employee ID" (simple-03,
  simple-04) were answered directly by gpt-oss-120b, so the simple category scores 1.00 here.
- *Citation accuracy 0.97 (multi-document 0.81).* multi-02 cited the onboarding guide's 60-day
  section for the stipend (expected) but supported the 30-day PTO rule with the guide's worked
  examples and the holiday calendar's new-hire section instead of the PTO policy's eligibility
  section or the guide's first-30-days section, so that half earned document credit but not
  section credit. multi-04
  ("unused PTO and company laptop on resignation") is the one retrieval miss at k = 5: the PTO
  policy's "Payout on Separation" section was not among the top-5 chunks (only the policy's
  title chunk was), so the answer cited the equipment policy correctly and stated that the
  retrieved policy text did not cover PTO payout, deferring to People Operations rather than
  guessing. That is the intended weak-evidence behaviour, but it costs the citation score, and the
  k = 8 ablation row shows the section would have been retrieved with a larger k.
- *Latency.* Warm p50 of 1.9 s per item; the p95 (24 s) is entirely rate-limit waiting on the free
  tier's 8,000 tokens/minute, visible as the six LLM calls that waited ≥ 10 s. The cold first item
  (13.4 s) includes the MCP subprocess start and the embedding model load. Model time itself is
  sub-second for tool-call rounds and 2–6 s for a full answer.
- *Ablation.* k = 5 recovers an expected section for 96% of items and the right document for
  100%; k = 3 loses one more item, k = 8 gains the last one (multi-04) at ~60% more retrieval tokens
  per call. k = 5 was kept as the default because the free tier's per-minute token budget is the
  binding constraint, and the agent degrades to "not covered by the retrieved policy" rather than
  to a wrong answer when a section is missed.

**gpt-oss-20b comparison.** The second run (below) uses the smaller model on the same set. It
matches the primary run on grounding, tool selection, workflows and action safety; it is worse on
decision accuracy (0.90), because its intent step labelled two general questions as
employee-specific and asked for an ID, and it filled in dates on its own for the ambiguous
time-off question instead of asking.

**Re-scoring.** Seven items changed score across three re-scoring passes of the saved run
(simple-04, tool-04, tool-05, tool-07, amb-01, amb-02, amb-03; `summary.md` lists the items
changed by the latest pass, `*.orig.*` hold the untouched first scoring): "100 %" vs "100%", "14‑day" vs "14 business days" and
"70.0 PTO hours" vs "70 hours" were matching gaps; requiring a separate `check_pto_balance` call
was over-strict because the compliance result already carries the balance; and one 400
`tool_use_failed` (the model wrote `"requested_pto_days": ?`) was a real agent gap, fixed with a
single nudged retry and that one item re-run live. Model outputs were never edited; originals
are kept as `*.orig.*` next to the re-scored files.

### Earlier partial 120b run

`evaluation/results/2026-11-05_120b_partial_tpd_exhausted/`: the first attempt with the deployed
model hit Groq's **200,000 tokens-per-day** limit at item 11 after a day of live testing; items
11–30 scored the agent's graceful-failure path (a structured "model unavailable" answer with
`human_review_recommended`), not the agent. Of the 10 items that ran, 8 scored fully; the two
misses were the employee-ID routing flaw that this run exposed and that was fixed before the
gpt-oss-20b run. The primary run above was started after the fixes, stopped cleanly on the same
daily limit after 4 items on 11-05, and was resumed with `--resume` on 11-09 to complete the
remaining 26 (the runner keeps per-item results, so the 4 earlier items were not re-run). The
summary therefore spans two days of wall-clock time, which is why its "started" timestamp is the
resume time.


## 9. Known limitations and future work

- **Free-tier rate limit.** Groq allows 8,000 tokens/minute on gpt-oss-120b; a workflow turn
  costs 8–12k across 4–5 calls, so consecutive turns can wait for the window. Mitigations in
  place: compact prompts, trimmed tool payload, `reasoning_effort=low`, adaptive pacing in the
  evaluation runner. A model with a larger budget or a paid tier removes the wait.
- **Sequential tool calls.** The model issues the record lookup, balance and compliance calls in
  separate rounds despite being asked to batch them; each round repeats the context.
- **In-memory sessions** on a single instance; fine for a demo, not for horizontal scaling.
- **Deterministic metrics** approximate groundedness by citation resolution and key-point
  coverage; an LLM-as-judge pass would complement them.
- **Mock data only**; no authentication, since every record is synthetic.
