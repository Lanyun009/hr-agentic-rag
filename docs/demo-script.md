# Demo script — Northwind Labs HR Assistant (7–10 minutes)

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
2. **Open these tabs, left to right:** the app UI (`/`), the health JSON (`/health`), GitHub →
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

> Second workflow. Natalie, employee 1017, wants ten days off starting November 16th. She has
> twenty hours of PTO, two and a half days, and she's giving ten business days' notice where the
> policy needs fourteen for a request that long.

**You'll see** four tool calls this time: search → `lookup_employee_profile` → `check_pto_balance` →
`check_policy_compliance(check_type='pto_request', requested_pto_days=10, requested_start_date='2026-11-16')`,
with the summary "not met: sufficient_balance, notice_window".

> The compliance check is non-compliant on two criteria. The answer explains the negative-balance
> exception process from section 11.1 of the PTO policy, cited, tells her the request can't be
> approved as submitted, and lays out the options: a shorter request, or an exception routed through
> her manager to People Operations. The escalation line names People Operations. Both workflows
> use the same loop; the difference is which tools the model reached for, and the orchestrator
> checked that the compliance tool was among them.

---

## Scene 5 — Guardrails: refusal and the missing employee ID (5:00–6:00)

*Click **New chat**. Type the two messages yourself, one at a time.*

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
