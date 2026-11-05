# Demo script (7–10 minutes)

Target: show every graded capability once, in the deployed app, with the trace panel open.
Keep the browser at the chat UI and a terminal ready for one curl. Rehearse once with
`LLM_MODEL=openai/gpt-oss-20b` locally if the 120b daily budget is low; the demo itself should
run against the deployed URL.

| Min | What to show | Say | Grading point |
|---|---|---|---|
| 0:00 | Camera + ID. Open the deployed URL; point at the header: "MCP 8 tools · model · index warm". | One Render free-tier service, two processes: the web app and the MCP server it launches over stdio. The web process never loads a model. | Deployment, architecture |
| 0:45 | Click **Workflow 1 — remote work eligibility (EMP-1003)**. Wait for the answer. | Read the three parts: Policy facts with citations, Your situation from the employee record and the compliance check, Recommendation. | RAG with citations, policy facts vs advice |
| 1:45 | Scroll the **trace panel**: tool calls 1–3, sources with the starred cited ones, guardrails, escalation line, "llm calls" line. | The agent discovered these tools from the MCP server at startup; nothing is hardcoded. Every call, its arguments and a one-line result summary are here; no chain-of-thought. The escalation came from the compliance data, not the model's mood. | MCP discovery/call, operational trace, escalation |
| 3:00 | Click **Workflow 2 — PTO request over balance (EMP-1017)**. | Balance check and compliance check both ran; non-compliant on balance and notice; the answer names People Operations for a negative-balance exception. | Second multi-step workflow |
| 4:00 | Click **Guardrails** demo. Narrate each turn as it lands: cookie recipe → refused; "Am I eligible…" without ID → general policy + asks for the ID; ticket request → yellow pending banner. | Refusal is decided by the retrieval score before the model is asked. Missing ID: no employee tool is offered, so nothing can be guessed. The ticket is only a proposal: the tool was called with confirmed=false. | Out-of-corpus refusal, missing-ID handling, action safety |
| 5:30 | Press **Yes, go ahead**. Show the created mock TICKET id and, in the trace, `llm_calls: 0`. | The orchestrator replayed the stored proposal with confirmed=true. The model was not involved and could not have set that flag; tests prove it. Nothing left this repo's mock store. | No irreversible actions, explicit confirmation |
| 6:30 | Terminal: `curl -s <url>/health | python -m json.tool` then the Workflow 1 curl from the README. | Same JSON the UI renders; a grader can reproduce both demo tasks with these two commands. | Reproducibility |
| 7:30 | Open `design-and-evaluation.md` §8 on GitHub: the results table and the ablation. | 30-item set, deterministic metrics, 100% grounded, 100% action safety, k=3/5/8 ablation, latency p50/p95. Explain the one systematic miss (intent labelling of first-person general questions) and the free-tier token limits honestly. | Evaluation |
| 8:30 | Open `ai-tooling.md` briefly. | How Claude Code was used; two examples: the ONNX memory finding and the citation resolver after live drift. | AI-tooling deliverable |
| 9:15 | Close: repo shared with `quantic-grader`, URL in README. | | Submission |

## Fallbacks
- Deployed app asleep: say so, send `/health` first (wakes it in ~30-60 s), continue with the README curl while it warms.
- Groq daily limit hit mid-demo: the UI shows the degraded answer with `llm_unavailable` in the trace; switch to `docs/sample-trace-*.json` and `evaluation/results/*/results.jsonl` to show real traces, and say that is exactly the graceful-failure path the checklist asks for.
- A slow turn (rate-limit wait): point at the "llm calls" line, which shows which call waited and the tokens left in the minute window.
