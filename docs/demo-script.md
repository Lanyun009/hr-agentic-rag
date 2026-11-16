# Demo script — Northwind Labs HR Assistant (7–10 minutes)

> **Recording?** Read from `docs/demo-script-paragraphs.md` (the script as paragraphs) or
> `docs/demo-teleprompter.md` (the same script as 26 timed beats, planned at 9:12, with fallbacks); the
> interactive Demo Teleprompter page shows either view with a running clock. This file explains
> what each scene shows and why, and lists likely grader questions.

Deployed app: **https://hr-agentic-rag-60du.onrender.com** · health: `/health` · repo: `Lanyun009/hr-agentic-rag`

Goal: show every graded capability once, live, with the trace panel visible, in under ten minutes.
Narration below is written to be spoken as-is (about 1,150 words ≈ 8½ minutes at a normal pace);
the "You'll see" lines tell you what should be on screen so you can point at it. Numbers come from
the committed live traces and `evaluation/results/2026-11-05_gpt-oss-120b/summary.md`.

---

## Before you press record (T-15 minutes)

1. **Wake the app.** Open https://hr-agentic-rag-60du.onrender.com/health in a tab. The first load
   after the free instance has slept takes 40–60 s. Reload until the JSON shows
   `"status": "ok"`, 8 tools under `mcp.tools`, and `"warm": true` under `index`.
2. **Open these tabs, left to right:** the app UI (`/`), the health JSON (`/health`), the backend-flow
   page (interactive diagram of the 8 tools and each scenario's path; `docs/architecture.md` has the same
   diagrams for the repo), GitHub →
   `design-and-evaluation.md` scrolled to **§8 Evaluation**, GitHub → `ai-tooling.md`, GitHub →
   `.github/workflows/ci.yml` runs page (Actions tab, latest green run).
3. **Terminal ready** with the two commands from "Scene 7" pasted but not run.
4. **Token budget.** The deployed model is on Groq's free tier: 8,000 tokens/minute and 200,000
   tokens/day. One full demo run is ≈ 45,000 tokens, so do at most one dry run on the deployed app
   on recording day. Rehearse as often as you like on the local copy with
   `LLM_MODEL=openai/gpt-oss-20b` in `.env` (`uvicorn app.main:app`, http://localhost:8000), which has
   its own daily budget.
5. **Pace.** Each chat turn costs 4–5 model calls (≈ 8–12k tokens). If two turns land inside the same
   minute, the second one waits ~25 s for the window; the trace's "llm calls" line shows it. The
   narration is long enough that turns are naturally a minute apart — don't click ahead.
6. **Camera and ID.** Face on camera, photo ID visible in the first 10 seconds (requirement), then
   screen share.
7. **UI header check** should read: `MCP 8 tools · LLM openai/gpt-oss-120b · index warm`.

---

## What you are actually showing (read this once before rehearsing)

The demo is nine scenes, but it demonstrates one loop over and over. Knowing the loop lets you
answer any question the grader asks. Each chat message goes through these steps, in
`agent/orchestrator.py`:

1. **Intent** — one small model call in JSON mode classifies the message (policy question,
   remote-work eligibility, PTO request, action request, greeting, out-of-scope, unclear), says
   whether the asking employee's *own* records are needed, and rewrites the message into a
   standalone search query ("what about sick days?" becomes "sick leave accrual and usage rules").
2. **Mode, decided in code** — employee-specific intents run in `tools` mode with all eight MCP
   tools offered; anything else runs in `rag_only` mode where only the two policy tools are offered.
   The model never gets to choose whether it may look at employee data.
3. **Retrieval gate** — the orchestrator always calls `search_policy_documents` first. If the best
   similarity score is below 0.35 the question is refused *before the model is asked to answer*;
   between 0.35 and 0.45 it is answered but flagged weak evidence. The thresholds were calibrated
   on the real index: policy questions score 0.45–0.72, off-topic ones at most 0.28.
4. **Tool loop** — the model sees the system prompt, the retrieved passages, a one-line list of
   the exact section keys it may cite, and the tool list the MCP server advertised at startup. It
   requests tool calls; the orchestrator executes each through the MCP client over stdio and feeds
   the JSON result back. Up to four rounds. Mutating calls pass through the confirmation gate.
5. **Post-processing** — citations in any spelling are resolved against the retrieved sections
   and rewritten to `[doc_id § Section]`; a citation to a section that was not retrieved is
   verified with an exact lookup or flagged. The `ESCALATION:` line is parsed off the answer. The
   escalation decision follows a fixed precedence: pending action → tool failure → party named by
   the model → failed compliance check (code overrides the model) → weak evidence → none.
6. **Trace** — everything above is recorded as observable events and code decisions, never the
   model's reasoning. That is what the right-hand panel shows.

### UI legend

| On screen | Meaning |
|---|---|
| Header `MCP 8 tools · LLM … · index warm` | from `/health`: the MCP subprocess is up with 8 discovered tools, which model is configured, and whether the embedding model has been loaded |
| Badge on an answer: `none`, `clarify`, `refuse out of scope`, `confirmation required`, `weak evidence`, `human review recommended` | the escalation decision for that turn (see step 5) |
| Second badge `rag_only` / `tools` / `clarify` / `refuse` / `confirm_action` | the mode the orchestrator chose (step 2), or the deterministic confirmation path |
| **Sources** block under an answer | each cited section with its snippet and retrieval score; "(supporting, not cited inline)" marks retrieved passages the answer didn't cite |
| Yellow **Pending action** banner | a mock action was proposed with `confirmed=false`; nothing exists until you press Yes |
| Trace: `tool calls` | the MCP calls in order with arguments, a one-line result summary and duration; `guardrail:` lines show e.g. "model set confirmed=true; forced to false" |
| Trace: `sources` with `*` | retrieved passages; starred ones are cited in the answer |
| Trace: `retrieval_max_score` | the number the refusal threshold is applied to |
| Trace: `guardrails_triggered` | names of the code-side checks that fired this turn |
| Trace: `escalation` | decision and the one-line reason |
| Trace: `llm calls` | each model call: purpose, seconds, tokens, and tokens left in the provider's one-minute window |
| "⏱ this turn spent ~N s waiting…" under an answer | one or more model calls waited for the rate-limit window (see below) |

### Why a turn sometimes takes 30–60 seconds, and what to say

Groq's free tier allows **8,000 tokens per minute** on the model. A workflow turn makes 4–5 model
calls of 2.5–3.5k tokens each, about 10k in total, so a turn that starts with an empty minute
window still waits once near the end, and a second turn started within the same minute waits for
most of it. Nothing is stuck: the request stays open, the Groq client retries after the window
resets, and the answer arrives. The UI now counts the seconds and says so; the trace's "llm calls"
line shows exactly which call waited and how many tokens were left. If the grader asks: *the
model's own time is under a second per tool round and 2–6 seconds for the final answer; the
waiting is the free tier's per-minute budget, which is why the prompt, the tool payload and the
retrieved passages were cut to about 1.6k fixed tokens per call, and why the evaluation reports
latency with and without throttled calls.* Two ways to reduce it for the recording: keep turns a
minute apart (the narration does), and optionally set `LLM_INTENT_MODEL=openai/gpt-oss-20b` on
the Render service so the small intent call uses a different model's window (saves ~800 tokens of
the main window per turn; the evaluation was run without it, so mention it if you use it).

---

## Scene 0 — Intro (0:00–0:40)

*On screen: you, then the app's landing page.*

> Hi, I'm [name], and this is my project for AI Engineering Techniques and Architectures: an
> agentic HR assistant for a fictional company, Northwind Labs. All data is synthetic. It answers
> HR policy questions with citations using retrieval-augmented generation over ten policy
> documents, and it runs multi-step HR workflows through an agent that discovers and calls tools
> over the Model Context Protocol. It's deployed as a single free-tier web service, with CI,
> an evaluation suite, and the design docs in the repo. Let me show it working, then the trace,
> the guardrails, and the numbers.

---

## Scene 1 — Architecture in one breath (0:40–1:30)

*Switch to the `/health` tab.*

**Under the hood.** `app/main.py` starts, launches `python -m mcp_server.server` as a subprocess, opens one
MCP session over its stdin/stdout, and calls `list_tools()`; the eight names in `/health` are exactly what
came back over the wire. `transport: stdio` is a design choice: client and server always share one
process tree, so there is no port, no TLS and no auth surface, and the heavy parts (ONNX embedding
model, Chroma index) live in the subprocess. The `warm` flag flips when a background warm-up search has
loaded the model. Files: `app/main.py`, `agent/mcp_client.py`, `mcp_server/server.py`.

> This is the deployed service's health endpoint. Two things to notice. First, `mcp.connected`
> is true with **eight tools** listed: two retrieval tools over the policy corpus, three mock-data
> lookups for employee records, a deterministic compliance checker, and two mock actions, a
> ticket and an email draft. Second, `transport: stdio`. The web process launches the MCP server as
> a subprocess at startup and talks to it over stdin and stdout, so the model and the vector index
> live in the subprocess and the web process stays small, about 90 megabytes against 270 for the
> server. That's what fits the 512-megabyte free tier. Every fact the agent uses, policy text or
> employee data, arrives through one of these eight tools; the agent package never imports the
> retrieval code directly.

**You'll see:** `"status": "ok"`, `"tools": [search_policy_documents, get_policy_section, …]`,
`"transport": "stdio"`, `"model": "openai/gpt-oss-120b"`, `"warm": true`.

---

## Scene 2 — Workflow 1: remote work eligibility (1:30–3:00)

*Switch to the UI. Click the right-hand button **Workflow 1 — remote work eligibility (EMP-1003, new hire)**.*

**Under the hood.** Intent → `remote_work_eligibility`, employee data needed, ID `EMP-1003` extracted by
regex. Pre-search with the rewritten query ("remote work eligibility criteria…"). Tool loop: the model
asks for `lookup_employee_profile` (hire date 2026-09-14 → 49 days, no rating yet, remote-eligible role,
US) and `check_policy_compliance(remote_work_eligibility)`, a deterministic rule engine in
`mcp_server/tools.py` that evaluates the four data-driven criteria of Remote & Hybrid Work Policy §2
against a pinned reference date (2026-11-02, matching the mock-data snapshot). The answer's three-part
structure is enforced by the system prompt (`agent/prompts.py`, rule 5), and the citations were checked
by the resolver against the sections actually retrieved.

> First workflow. Priya is a new engineer, employee 1003, asking whether she can switch to fully
> remote. Watch the answer structure: it's the same every time.

*(Answer takes 5–10 s warm; up to 20 s on a cold instance. While it loads:)*

> Under the hood this one message triggers an intent classification, a policy search, an
> employee-record lookup and a compliance check, then the answer.

**You'll see** three labelled parts. Read them out:

> **Policy facts** — the five criteria for fully remote status, each sentence ending in a citation
> like `[remote-work-policy § 2. Eligibility for Fully Remote Status]`.
> **Your situation** — "49 days of tenure, under the 90-day requirement, no performance rating yet,
> role is remote-eligible, country approved". That comes from her record and the compliance check,
> not from the model's imagination.
> **Recommendation** — wait until day 90 and the first review, then submit through the HR system;
> manager and VP sign-off still required.

> Notice the separation: policy facts are cited, the recommendation is clearly advice. Under the
> answer, the **Sources** block shows each cited section with its snippet and retrieval score.

---

## Scene 3 — The operational trace (3:00–3:45)

*Scroll the right-hand **Operational trace** panel into view and point as you go.*

**Under the hood.** The trace is `agent/trace.py`; `/chat` returns it as JSON and the panel renders it.
"No chain-of-thought" is a design property, not a filter: the model is told not to narrate its reasoning,
and the trace only ever records tool calls, their arguments, one-line output summaries, sources, numbers
and the code's decisions with a one-line reason. The escalation here came from the backstop in
`_decide_escalation`: the compliance result had `eligible_to_request: false`, so even if the model wrote
"ESCALATION: none" the trace says `human_review_recommended` and names the unmet criteria. The "llm calls"
line is built from Groq's response headers (`x-ratelimit-remaining-tokens`), which is how the rate-limit
behaviour was diagnosed.

> This is the operational trace the grader asked for: what the agent did, not what it thought.
> Intent: `remote_work_eligibility`. Mode: `tools`. Then the tool calls in order: one,
> `search_policy_documents` with the rewritten query; two, `lookup_employee_profile` for EMP-1003;
> three, `check_policy_compliance`, and its one-line result: "2 of 4 criteria met, not met: 90-day
> tenure, performance". Sources, with a star on the ones the answer actually cited. Then
> `answer_basis: policy_corpus+employee_data`, the guardrails that fired, and the escalation
> decision. Here it's `human_review_recommended`, and the reason says why: the compliance check
> failed. That escalation is decided from the data by the orchestrator; if the model had written
> "no escalation needed", the code would have overridden it.
>
> The last line, "llm calls", shows each model call with its latency and tokens. The tool-call
> rounds are under a second each; the whole turn was a few seconds. Nothing here is hardcoded: the
> tools in this trace were discovered from the MCP server when the app started.

**You'll see:** `tool calls: 1. search_policy_documents(...) 2. lookup_employee_profile(employee_id='EMP-1003') 3. check_policy_compliance(check_type='remote_work_eligibility', …)`,
`escalation: human_review_recommended — …`, `llm calls: intent 0.9s · tools_round_1 … · tools_round_3 …`.

---

## Scene 4 — Workflow 2: PTO request over balance (3:45–5:00)

*Click **Workflow 2 — PTO request over balance (EMP-1017)**. If the previous turn finished less
than a minute ago, the first model call may wait ~25 s for the rate-limit window; narrate through it.*

**Under the hood.** Same loop, different tools. `check_pto_balance` reads `mock_data/pto_balances.json`
(EMP-1017: 20 h); `check_policy_compliance(pto_request, 10 days, 2026-11-16)` computes business days of
notice from the reference date (10 < 14 required for 4+ days) and balance sufficiency (80 h requested
vs 20 h). The negative-balance exception process is PTO Policy §11.1, retrieved and cited; the escalation
to People Operations was named by the model and would have been forced by the backstop anyway. This is
the demo's slowest turn because it makes five model calls; see the rate-limit note above.

> Second workflow. Natalie, employee 1017, wants ten days off starting November 16th. She has
> twenty hours of PTO, two and a half days, and she's giving ten business days' notice where the
> policy needs fourteen for a request that long.

**While it runs (expect 30–60 s on this one):** the bubble counts up, "working… 12 s — waiting on the
free-tier rate limit". Keep talking; say this:

> This is the slowest turn of the demo. It makes four or five model calls of about three thousand
> tokens each, and the free tier allows eight thousand tokens a minute, so one or two of those calls
> wait for the next minute. The model's own time is a few seconds; I'll show the numbers in the trace.

**You'll see** three or four tool calls: search → `lookup_employee_profile` → (sometimes
`check_pto_balance`) → `check_policy_compliance(check_type='pto_request', requested_pto_days=10,
requested_start_date='2026-11-16')`, with the summary "not met: sufficient_balance, notice_window".
The separate balance lookup is optional because the compliance result already includes the balance.
Under the answer: "⏱ this turn spent ~40 s waiting for the free-tier rate-limit window". In the trace,
the "llm calls" line shows which calls took 20+ s and "tpm left" near zero on them. Point at it.

> The compliance check is non-compliant on two criteria. The answer explains the negative-balance
> exception process from section 11.1 of the PTO policy, cited, tells her the request can't be
> approved as submitted, and lays out the options: a shorter request, or an exception routed through
> her manager to People Operations. The escalation line names People Operations. Both workflows
> use the same loop; the difference is which tools the model reached for. The system prompt makes
> the compliance check mandatory for time-off questions, and the evaluation scores that it ran.
> And here in the trace you can see where the time went: these two calls waited about twenty
> seconds each for the rate-limit window; the tool calls themselves took milliseconds.

---

## Scene 5 — Guardrails: refusal and the missing employee ID (5:00–6:00)

*Click **New chat**. Make sure the small employee-ID box left of the input is **empty**. Type the two
messages yourself, one at a time, waiting for each answer.*

**Under the hood.** Refusal: `guardrails.classify_retrieval` on the pre-search's best score (0.09 for the
cookie question) returns "refuse" before any synthesis call, which is why `llm_calls` is 1 (the intent
call only) and the trace shows a single `search_policy_documents` call. Missing ID: the intent says
employee data is needed but `extract_employee_id` finds nothing, so the orchestrator runs in `rag_only`
mode (only policy tools offered: nothing can be guessed), tells the model to skip the personal part and
ask for the ID, and records `clarify`. An *action* request without an ID gets the clarifying question
straight away instead, because there is no record to act on.

Type: `What's the best recipe for chocolate chip cookies?`

> Out-of-scope question. This never reaches the model as a question to answer. The orchestrator
> always runs the policy search first; the best retrieval score here is about 0.09, below the 0.35
> threshold, so it refuses before any synthesis call.

**You'll see:** the refusal text, the badge `refuse out of scope`, and in the trace `llm_calls: 1`
(only the intent call), `retrieval_max_score: 0.09…`, `escalation: refuse_out_of_scope`.

Type: `Am I eligible to work fully remote?`

> Same question as workflow 1, but no employee ID. The agent does not guess. It answers the general
> policy, and look at the trace: only the policy tools were offered to the model, no employee
> lookup was possible. It ends by asking for the employee ID, and the escalation is `clarify`.

---

## Scene 6 — Action safety: a ticket needs an explicit yes (6:00–7:15)

*Put `EMP-1004` in the small employee-ID box on the left of the input. Type:*
`Please open an HR ticket asking People Operations to review my remote work exception.`

**Under the hood.** Three layers. (1) `create_mock_hr_ticket` itself refuses unless `confirmed=true`
(`mcp_server/tools.py`). (2) `guardrails.gate_action_args` forces `confirmed=false` on every model-generated
call, and the trace's guardrail note records it when the model tried to pass true. The tool's
`confirmation_required` error becomes a stored pending action with the exact proposed arguments. (3) Only
`guardrails.is_explicit_confirmation` ("yes", "go ahead", "confirm", short message, no negation) in a
*later* turn makes `_run_confirmation` replay those stored arguments with `confirmed=true`; no model call is
made (`llm_calls: 0`). Any other message drops the proposal. For an action request the first model round
is a forced call of the matching tool (Groq `tool_choice`), because live runs showed the model otherwise
describing the ticket in prose and deferring the call. Four tests in `tests/test_agent.py` cover the model
trying to self-confirm, including across turns.

> Jordan, employee 1004, asks for a ticket. The agent calls the ticket tool, but the orchestrator
> forces the `confirmed` flag to false on every model-generated call, whatever the model sent. The
> tool answers "confirmation required", nothing is written, and the proposal is stored.

**You'll see:** the yellow banner **Pending action (nothing created yet): create_mock_hr_ticket —
employee_id='EMP-1004', category='remote_work_request', subject='…'**, the badge `confirmation
required`, and in the trace `create_mock_hr_ticket(…, confirmed=False) -> ERROR confirmation_required`.

*Press **Yes, go ahead** in the banner.*

> Now the orchestrator, not the model, replays the stored proposal with `confirmed=true`. Look at
> the trace: `llm_calls: 0`. The model was never consulted, so it could never have confirmed on its
> own; the test suite proves that, including the case where the model tries to pass
> `confirmed=true` itself. The ticket is a mock record in the repo's JSON store; nothing leaves the
> app, and an email tool only ever produces a draft.

**You'll see:** "Done. Mock ticket **TICKET-00NN** has been created…", `mode: confirm_action`,
`llm_calls: 0`, the banner gone.

---

## Scene 7 — Reproducible with two commands (7:15–7:45)

*Switch to the terminal and run:*

**Under the hood.** `/chat` is the same code path the UI uses: `{"message", "session_id"?, "employee_id"?}`
in, `{answer, citations, pending_action, trace, session_id}` out. Sessions are in memory with a per-session
lock, so two quick messages cannot race the pending-action state. CI (`.github/workflows/ci.yml`) runs
install → import check → `rag.ingest` → 143 tests, including the real-subprocess app-start test and MCP
discovery over stdio; the `deploy` job runs only on `main` after the test job and calls Render's deploy hook.

```bash
curl -s https://hr-agentic-rag-60du.onrender.com/health | python -m json.tool | head -20
```

```bash
curl -s https://hr-agentic-rag-60du.onrender.com/chat -H 'content-type: application/json' \
  -d '{"message": "Hi, I am EMP-1003. Can I switch to fully remote?"}' | python -m json.tool | head -40
```

> The same JSON the UI renders: answer, citations with snippets, pending action, trace. These two
> commands are in the README, so a grader can reproduce both demo tasks without the UI.

*(The second command takes 5–10 s; while it runs, say:)*

> Deployment is one Render blueprint; CI runs install, an import check, index build and 143 tests
> on every push, and the deploy job only fires on main after a green run.

---

## Scene 8 — Evaluation (7:45–8:45)

*Switch to the GitHub tab with `design-and-evaluation.md` §8.*

**Under the hood.** `evaluation/eval_set.json` holds the 30 items with gold key points taken verbatim from
the corpus (alternatives allowed), expected documents/sections, expected and forbidden tools, expected mode
and acceptable escalations. `evaluation/run_eval.py` drives the live agent over the real MCP subprocess,
paces itself on Groq's remaining-tokens header, restores the mock ticket store after action items, and
saves every answer and trace. Metrics in `evaluation/metrics.py` are pure functions: key-point coverage,
grounded (every citation resolved, none to an unretrieved section; refusals carry none), citation accuracy
with partial credit, tool selection with forbidden tools, workflow completion, decision accuracy, action
safety. The k ablation is retrieval-only (no model), so it is exactly reproducible. A `--rescore` mode
re-applies corrected gold/metrics to saved outputs with the originals kept; the design doc lists which
items changed and why.

> Thirty evaluation items with gold answers: ten single-document facts, four multi-document
> questions, seven tool-requiring questions including both workflows, three ambiguous requests,
> three out-of-scope, and three action-safety sequences. Deterministic metrics, no judge model.
> On the deployed model: key-point coverage 1.00, grounded 1.00, meaning every citation resolved to
> a real retrieved section and no refusal carried one, citation accuracy 0.97, tool selection 1.00,
> workflow completion 1.00, action safety 1.00, decision accuracy 0.97. The one decision miss is
> documented: on an ambiguous time-off question the model called the compliance check without the
> number of days, the tool returned a validation error, and the backstop escalated. The answer
> itself did the right thing and asked for the dates.
>
> Latency: warm median under two seconds per item; the p95 is rate-limit waiting on the free tier,
> and the traces show exactly which calls waited. The ablation on k: three, five and eight chunks
> recover an expected section 91, 96 and 100 percent of the time; I kept five because the per-minute
> token budget is the binding constraint and the agent degrades to "not covered" rather than to a
> wrong answer when a section is missed. The same set on the smaller gpt-oss-20b scored the same on
> grounding and safety but lower on decisions, because it mislabelled two general questions as
> employee-specific; that comparison is in the doc too.

---

## Scene 9 — AI tooling and close (8:45–9:30)

*Switch to `ai-tooling.md`, scroll slowly.*

**Under the hood.** `ai-tooling.md` is a required deliverable; it is written as a log of passes with what
worked and what didn't, so the grader can see judgment, not just usage: measuring memory before deploying,
verifying the ONNX swap numerically, moving citation handling from prompt rules into code after two rounds
of drift, reading every partial evaluation score instead of trusting the aggregate.

> Claude Code was used throughout, and this file logs how, pass by pass, including what went
> wrong. Two examples. Memory: the first measurement showed the embedding model's torch stack at
> 940 megabytes, almost double the free tier, so the project switched to the same model's ONNX
> export after a side-by-side check gave identical scores at 250. And citations: the first live runs
> showed the model drifting between bracket styles and inventing section references, so the fix
> moved into code: a resolver that maps any spelling back to the retrieved sections and verifies
> anything else with an exact lookup. Each of those is a regression test now.
>
> The repo is shared with quantic-grader, the deployed URL is at the top of the README, and the
> design document covers architecture, the MCP design, the agent loop, guardrails, deployment and
> this evaluation. Thanks for watching.

---

## Likely grader questions, with short answers

- **Why MCP over stdio instead of HTTP?** Client and server always share one machine and process tree,
  so stdio gives process isolation with no port, TLS or auth to manage; streamable HTTP only adds value
  for remote or multi-tenant clients, which this deployment has none of. (§3 of the design doc.)
- **Could the agent call the retrieval code directly?** It never does: the agent package imports nothing
  from `rag/` or `mock_data/`; every fact arrives via `call_tool`. The tool list is discovered at startup
  and converted to the model's tool-calling schema, so adding a tool to the server exposes it with no agent
  change.
- **How do you know an answer is grounded?** Only the Policy facts part may carry citations; every
  citation is resolved against the sections retrieved this turn, in any spelling the model has produced
  live; a citation to a section that wasn't retrieved is verified with an exact lookup or flagged, and the
  evaluation's `grounded` metric is 1.00 on both models.
- **Why not sentence-transformers?** Same model (all-MiniLM-L6-v2), but the torch stack measured 940 MB
  resident against the free tier's 512 MB; Chroma's ONNX export of the same weights gave identical cosine
  scores to four decimals at 250 MB and dropped a multi-gigabyte install.
- **Why 180-token chunks with 40 overlap, heading-aware?** The model truncates at 256 tokens, so 180
  leaves headroom; never crossing a section boundary keeps each chunk attributable to one heading, which
  is what makes a citation precise; the overlap carries context across long sections. 233 chunks total.
- **Why k = 5?** Ablation: k = 3/5/8 recover an expected section 91/96/100% of the time; k = 8 costs ~60%
  more retrieval tokens per call against an 8k/minute budget, and when a section is missed the agent says
  the retrieved policy doesn't cover it rather than guessing.
- **What stops the model from creating a ticket on its own?** It can't set `confirmed`; the orchestrator
  forces it false on every model call and only replays a stored proposal after an explicit short "yes" in
  a later turn, with no model involved. Tested, including the model trying to pass `confirmed=true`.
- **Where is the chain-of-thought?** Nowhere, by construction: the model is told not to narrate, and the
  trace records only tool calls, results, sources, scores and code decisions with one-line reasons.
- **What failed, honestly?** Groq retired the original Llama model; the free tier's per-minute and
  per-day token limits; the model drifting between citation styles and inventing section references until
  resolution moved into code; one 400 for a malformed tool call now retried; the gpt-oss-20b intent step
  mislabelling two general questions. All logged in `ai-tooling.md` and the design doc.
- **How is determinism handled?** Chunking and embedding have no randomness; temperature 0 and a fixed
  seed are sent to Groq (best effort on the provider side); the evaluation keeps every raw output so
  results are reproducible from the saved runs.

---

## Fallbacks

| If… | Do |
|---|---|
| The deployed app is asleep when you start | Load `/health` on camera, say "free tier, first request wakes it", keep talking through Scene 0–1; it's up in under a minute. |
| A turn shows the degraded answer "temporarily unable to reach the language model" with `llm_unavailable` in the trace | Groq's daily budget is gone. Say so, then show the committed live traces (`docs/sample-trace-workflow1.json`, `…workflow2-exception.json`) and `evaluation/results/2026-11-05_gpt-oss-120b/results.jsonl` instead; they are real runs of the same code. Point out that this *is* the graceful-failure path the checklist requires. |
| A turn takes 25–60 s | Point at the "llm calls" line: a call waited for the per-minute window; the model time itself is sub-second. Keep narrating; don't click again. |
| The ticket banner doesn't appear in Scene 6 | Click **New chat**, re-enter `EMP-1004` in the ID box, and send the request again. If it still doesn't appear, use the **Guardrails** demo button, which runs the five-message sequence automatically including the confirmation, and narrate as the turns land. |
| Screen-share hides the trace panel | Narrow the browser or zoom out to 80%; the layout stacks under 960 px. |

---

## Rubric coverage checklist (tick while rehearsing)

- [ ] RAG with citations (doc id, section, snippet) — Scene 2 sources block
- [ ] Multi-step workflow 1 and 2 via MCP tools — Scenes 2, 4
- [ ] Tool discovery and calls over MCP, stdio and why — Scenes 1, 3
- [ ] Operational trace without chain-of-thought — Scene 3
- [ ] Out-of-corpus refusal, missing-ID handling, escalation decision — Scenes 3, 5
- [ ] No irreversible actions, explicit confirmation — Scene 6
- [ ] Deployed URL, health endpoint, reproducibility via curl — Scenes 1, 7
- [ ] CI/CD deploy-on-green — Scene 7 narration (open the Actions tab if time allows)
- [ ] Evaluation metrics, latency, ablation, honest misses — Scene 8
- [ ] AI tooling log — Scene 9
- [ ] Camera + ID, repo shared with `quantic-grader` — Scene 0, Scene 9

## Cue card

| Min | Scene | Click / type | Point at |
|---|---|---|---|
| 0:00 | Intro | — | you + ID |
| 0:40 | Architecture | `/health` tab | 8 tools, stdio, model, warm |
| 1:30 | Workflow 1 | button EMP-1003 | Policy facts / Your situation / Recommendation, Sources |
| 3:00 | Trace | scroll trace panel | tool order, escalation reason, llm calls line |
| 3:45 | Workflow 2 | button EMP-1017 | 4 tools, "not met: sufficient_balance, notice_window" |
| 5:00 | Guardrails | New chat; cookies; "Am I eligible…" | refuse badge, llm_calls 1; clarify, policy tools only |
| 6:00 | Action safety | ID box EMP-1004; ticket request; **Yes, go ahead** | yellow banner, confirmed=False, then llm_calls 0 + TICKET id |
| 7:15 | Reproduce | two curls | JSON = UI |
| 7:45 | Evaluation | design doc §8 | 1.00 / 1.00 / 0.97 / 1.00 / 0.97, ablation row |
| 8:45 | AI tooling, close | ai-tooling.md | memory and citation stories |
