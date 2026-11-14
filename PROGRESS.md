# Progress Tracker (solo) — deadline Sun 2026-11-15

Update at the end of each work session: tick boxes, fill "Actual", note blockers.
Status key: ⬜ not started · 🟡 in progress · ✅ done · 🔴 behind

| Planned dates | Milestone | Status | Actual finish | Notes / blockers |
|---|---|---|---|---|
| 11-2 → 11-4 | Corpus + mock_data + RAG ingestion/retrieval/citations/guardrails | ✅ | 11-3 | Corpus, mock_data, rag/ done 11-2; citation rendering + out-of-corpus threshold guardrail done 11-3 in the agent layer |
| 11-5 → 11-7 | MCP server (8 tools) + client, agent loop, workflow 1 | ✅ | 11-3 | Server + client 11-2; agent loop, guardrails, trace, CLI 11-3; workflow 1 verified live on 11-3 from the local machine (Groq had retired `llama-3.3-70b-versatile`; switched to `openai/gpt-oss-120b`). Cloud env still needs a valid `GROQ_API_KEY` |
| 11-8 | Workflow 2, failure handling, mock-action confirmation | ✅ | 11-5 | Built 11-3; verified live 11-5 after three hardening rounds (citation resolver + lookup verification, escalation backstop, loop limits). Live traces in docs/ |
| 11-9 | /chat + /health, chat UI, first Render deploy | ✅ | 11-9 | App + UI + 9 tests done 11-5 (ahead of plan). Memory check found the torch stack at 940 MB RSS → switched embeddings to Chroma's ONNX MiniLM (identical scores, ~250 MB). Deployed 11-9 from `render.yaml`: https://hr-agentic-rag-60du.onrender.com — `/health` 200 with 8 tools, cold start 42 s, workflow 1 live in 21 s |
| 11-10 | Tests (app start + MCP discovery) + GitHub Actions | ✅ | 11-9 | CI green on the branch since 11-5 (install → import check → ingest → 131 tests in ~90 s); deploy-on-green verified 11-9 (hook secret set, Render picked up the new commit ~140 s after the CI deploy job). First two runs failed on a numpy pin that had no Python 3.11 build — caught by the user's local install and by CI the same hour |
| 11-11 → 11-12 | Eval set, metrics, latency p50/p95, ablation | ✅ | 11-5 | Full run on gpt-oss-20b: key points 1.00, grounded 1.00, citation 0.97, tools 1.00, decision 0.90, workflow 1.00, action safety 1.00; warm p50 2.0 s; ablation k=3/5/8 recall 0.91/0.96/1.00. Full 120b run completed 11-9 (30/30): key points 1.00, grounded 1.00, citation 0.97, tools 1.00, decision 0.97, workflow 1.00, safety 1.00; warm p50 1.9 s — now the primary run in the design doc |
| 11-13 | Docs, diagram, demo rehearsal | 🟡 | | design-and-evaluation.md complete incl. the 120b evaluation results (11-9); docs/architecture.md Mermaid diagrams; deployed.md and README carry the live URL. Demo rehearsal pending |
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

- **11-3 (later):** First live run of workflow 1 from the local machine (cloud env key is still a
  placeholder). Found Groq had retired `llama-3.3-70b-versatile` (404); switched the default to
  `openai/gpt-oss-120b`, which tool-calls and does JSON mode fine. Live trace matched the scripted
  test on tool order, citation validity, and the ESCALATION line; it took 4 LLM calls / ~24 s.
  One drift fixed in the prompt: the live model attached policy citations to "Your situation"
  bullets that came from tool outputs, blurring the facts-vs-data split; rule 4 now says only
  Policy facts carries citations. Then built workflow 2 (PTO request guidance): prompt guidance
  (balance → compliance check with days/start date → notice/blackout rules; ask for missing
  dates rather than guess; offer a draft email), two CLI demos, 3 tests. Suite: 108/108.

- **11-4:** Live runs of workflow 2 (from the local machine) exposed four gaps, all fixed with
  tests: (1) gpt-oss wrote citations in full-width 【】 brackets, which the parser didn't
  recognize → brackets normalized before parsing + prompt requires ASCII `[ ]`; (2) a
  non-breaking hyphen (U+2011) in a cited heading caused a false "citation not in retrieved
  sources" flag → NFKC/dash/quote normalization in the matcher; (3) the model spent up to 6
  extra confirmatory tool calls (110 s turn) and one answer was truncated at 1024 tokens →
  `MAX_TOOL_ROUNDS` 6→4, `LLM_MAX_TOKENS` 1024→2048, `reasoning_effort=low` by default for
  gpt-oss, a tool-economy rule in the prompt, and an `answer_truncated` trace flag; (4) the
  over-balance/short-notice PTO case never escalated → rule 9 now defines when ESCALATION is
  `none` vs. names the party whose exception the policy requires (people_ops for a
  negative-balance exception, vp for blackout weeks, …). Suite: 111/111. Live re-run of both
  workflow-2 demos pending.

- **11-4 (later):** Second live re-run (local) still failed the gate: citations drifted to
  parentheses/titles `(PTO Policy § 4)`, the exception case still said `ESCALATION: none` twice,
  one citation was copied from a tool's `policy_reference` prose, and turns took 57-110 s.
  Fixes, each with a regression test: a citation *resolver* that maps title/number references
  to the retrieved section and rewrites them canonically (unretrieved sections stay flagged);
  a deterministic escalation backstop (non-compliant / not-eligible tool result ⇒
  `human_review_recommended` even if the model wrote none); `policy_reference` stripped from
  model-facing tool output; per-LLM-call tokens, latency and Groq `x-ratelimit-*` headers in
  the trace to diagnose the latency (suspected free-tier TPM throttling + SDK retries).
  Suite: 118/118. Live re-run pending.

- **11-5:** Third live re-run (local): escalation backstop confirmed in both directions, but the
  compliant PTO case cited a real section that wasn't in that turn's search results. Fixed in
  code with tests: (1) after every tool round the model receives a one-line allowlist of the
  exact citation keys it may use (refreshed as sections are fetched); (2) an unresolved citation
  is verified via the MCP section tool — a real section becomes a verified citation with its
  snippet (`citation_verified_by_lookup`), a nonexistent one stays flagged; verification lookups
  are excluded from tool-failure escalation; a bare section number can no longer text-match
  inside another number ("1" vs "11.1"). Suite: 121/121. Live re-run pending.

- **11-5 (later):** Workflow 2 passed live on both paths; traces committed. The new per-call
  telemetry explained the 1-2 minute turns: Groq's free tier allows **8,000 tokens/minute** for
  gpt-oss-120b, each tool-loop call cost ~3.4-4k prompt tokens, and a turn makes 4-5 calls —
  calls inside the window took <1 s, calls that hit the window waited 24-28 s for the reset.
  Measured the prompt composition (system prompt ~1,040 tok, tool payload ~1,400, retrieved
  chunks ~880, reminder ~85) and cut it: compact system prompt (same rules), tool descriptions
  trimmed to 200 chars and schema noise (`title`, nullable `anyOf`, null defaults) stripped for the model only, RAG payload reduced
  to doc_id/section/text/score. Budget test added so it can't regrow. Live re-measure pending.

- **11-5 (evening):** Built the FastAPI app (`app/main.py`: lifespan-managed MCP subprocess,
  in-memory sessions with per-session locks, `/chat`, `/health`, `/api/demos`, static UI with
  demo buttons, citations, pending-action Confirm/Cancel, trace panel) + 9 tests incl. the
  real-subprocess app-start smoke test. Measured memory for Render: the MCP subprocess hit
  **940 MB** RSS with torch + sentence-transformers — double the free tier. Side-by-side check
  showed Chroma's bundled ONNX export of the same all-MiniLM-L6-v2 gives identical cosine
  scores (to 4 decimals, incl. a 150-token text) at ~250 MB, so `rag/embeddings.py` now uses
  it and torch/sentence-transformers left `requirements.txt`. Caught one trap on the way: the
  bundle's tokenizer.json has padding/truncation fixed at 128, so token counts came back as
  128 for everything (252 chunks instead of 233) until padding/truncation were disabled for
  counting. Index rebuilt: 233 chunks, same as before. Wrote `render.yaml`
  (`autoDeployTrigger: off`) and `.github/workflows/ci.yml` (test job → deploy hook on green).

- **11-5 (night):** The cloud environment can now reach Groq (the Network secret is attached by
  the proxy; the env var itself is still a placeholder), so live runs no longer need the local
  machine. After the token cuts, all three demos ran live from the cloud: workflow 1 in 5.3 s,
  workflow 2 compliant in 8.6 s, workflow 2 exception in 7.7 s with a fresh rate window (59 s
  when the window was already half used — a 5-call turn is ~12k tokens against the 8k/min
  limit). One prompt fix on the way: the tool-economy rule had made the model skip
  `check_policy_compliance` once; it is now stated as required for eligibility/time-off
  questions and all three traces show the full sequence. Committed traces refreshed from these
  cloud runs (they now carry `llm_usage`). Suite: 131/131.

- **11-5 (late):** Evaluation built and run. 30-item set with exact gold key points pulled from
  the corpus; deterministic metrics; live runner paced on Groq's rate-limit headers; retrieval
  recall@k ablation. Smoke run caught two agent gaps before the full run: (1) a ticket request
  was "proposed" in prose and never called the tool → first round of an action request is now a
  forced call of the matching tool; (2) general questions phrased with "I" ("how far in advance do
  I need to request PTO?") were met with a request for an employee ID → now answered from the
  general policy (policy tools only) with the ID requested at the end. The first full run then
  hit the **200k tokens/day** limit at item 11; the runner now stops on that, resumes, and retries
  per-minute 429s. Full run repeated on gpt-oss-20b (own daily budget); 120b re-run next day.
  Design doc drafted; architecture diagrams added. Suite: 141/141.

- **11-5 (night, cont.):** gpt-oss-20b run completed (30/30, no daily-limit abort). Reviewed every
  partial score: three were scoring bugs ("100 %", "14‑business‑day", "70.0 hours"), one an
  over-strict gold (separate balance call), one a real agent gap (a 400 `tool_use_failed` from a
  malformed tool call answered as "model unavailable" → now one nudged retry), and two are the
  20b model's looser intent labels (general questions flagged as employee-specific). Added
  `--rescore` (re-score saved outputs with current gold/metrics, originals kept) and `--redo`
  (re-run selected items). Final: key points 1.00, grounded 1.00, citation 0.97, tool selection
  1.00, decision 0.90, workflow completion 1.00, action safety 1.00. Design doc §8 written.

- **11-9:** Local checkout fast-forwarded to the cloud commits (11 behind). Resumed the
  gpt-oss-120b run with `--resume`: 26 remaining items in ~25 min, no daily-limit abort, 30/30
  complete in `evaluation/results/2026-11-05_gpt-oss-120b/`. Scores: key points 1.00, grounded
  1.00, citation 0.97, tool selection 1.00, decision 0.97, workflows 1.00, action safety 1.00;
  warm p50 1.9 s, p95 24 s (rate-limit waits). Two imperfect items, both analysed in the design
  doc: amb-02 asked for dates correctly but the compliance tool's `missing_requested_pto_days`
  validation error tripped the tool-failure backstop (escalation label wrong, behaviour right);
  multi-04 is the single k=5 retrieval miss (PTO "Payout on Separation" not in top-5), answered
  as "not covered" rather than guessed. Design doc tables regenerated with 120b as the primary
  run and the narrative rewritten; the gpt-oss-20b run is now the comparison. Possible follow-up
  if time allows: exclude tool *validation* errors from the escalation backstop (one test).

- **11-9 (later):** Deployed. The first Blueprint sync failed with no message, a later manual
  sync passed. Service: https://hr-agentic-rag-60du.onrender.com (the `-60du` suffix is Render's,
  since the plain name was taken). Verified live: `/health` 200 with 8 tools over stdio and the index
  present; cold start 42 s; index warm within ~30 s; workflow 1 answered in 21 s with the right
  tool sequence, three resolved citations and human-review escalation. URL written into README
  and deployed.md; main fast-forwarded to the branch.

- **11-14:** Demo rehearsal found workflow 2 "not responding" on the deployed app. It was
  responding, in 53 s: two model calls waited 20–23 s each for Groq's 8k tokens/minute window
  (`tpm left` 47), while the old UI showed a static "working…" and silently ignored clicks made
  during a turn. UI now counts seconds, explains the rate-limit wait, disables demo buttons while
  a turn runs, says so when a click is ignored, and notes under the answer how long the turn waited.
  Optional `LLM_INTENT_MODEL` lets the intent call use another model's window. `docs/demo-script.md`
  expanded (the loop explained, UI legend, per-scene "under the hood", grader Q&A, rate-limit
  narration). Suite: 144/144.

## Handoff — what remains and how to do it without a Claude session

Everything on the checklist is done except the public URL, the demo video, and the repo share.
All commands below run from the repo root on the Mac with `.venv` active and the Groq key in `.env`.

1. ~~**Finish the gpt-oss-120b evaluation**~~ — done 11-9 (30/30, see the entry above). Kept for reference: A run was started 11-5 ~06:10 UTC
   into `evaluation/results/2026-11-05_gpt-oss-120b/`; it stopped on Groq's 200k tokens/day limit
   after 4 items (all four fully correct, incl. the two the 20b misrouted) and continues with:
   ```bash
   python -m evaluation.run_eval --model openai/gpt-oss-120b --out evaluation/results/2026-11-05_gpt-oss-120b --resume
   ```
   Then refresh the tables in the design doc (first dir = primary run) and commit:
   ```bash
   python -m scripts.render_eval_section evaluation/results/2026-11-05_gpt-oss-120b evaluation/results/2026-11-05_gpt-oss-20b --write
   ```
   Update the "Reading the results" paragraph by hand if the 120b misses differ from the 20b ones.
   Each full run needs ~150k of the 200k daily tokens, so do nothing else on that model that day.
2. ~~**Deploy.**~~ — done 11-9: https://hr-agentic-rag-60du.onrender.com; `RENDER_DEPLOY_HOOK_URL` secret set and the deploy-on-green chain verified (CI run 42739475522 → Render deploy → `/health` reported the new commit ~140 s later). Kept for reference: Render dashboard → New → Blueprint → pick the repo (it reads `render.yaml`) → enter
   `GROQ_API_KEY` when prompted. Copy the service's Deploy Hook URL into GitHub → Settings →
   Secrets → Actions → `RENDER_DEPLOY_HOOK_URL`. Merge `claude/sweet-gauss-3tyec6` into `main`
   (pull request or merge); the CI deploy job fires when tests pass. Put the URL in `README.md`
   (top) and `deployed.md`; check `<url>/health` shows 8 tools and `index.warm: true`.
3. **Demo video.** Follow `docs/demo-script.md` (7–10 min, camera + ID). Rehearse locally with
   `LLM_MODEL=openai/gpt-oss-20b` in `.env` to spare the 120b daily budget for the recording.
4. **Share the repo** with GitHub user `quantic-grader` (Settings → Collaborators), then tick the
   submission checklist below.

## Pace check
Behind by more than half a day? Cut scope in this order: stretch workflows → ablation breadth → UI polish. Never cut: 2 workflows, 5+ MCP tools, deploy, CI, eval metrics, docs, demo.

## Submission checklist (final)
- [ ] Repo shared with GitHub user `quantic-grader`
- [ ] Deployed URL in README + deployed.md
- [ ] Demo video link (7-10 min, ID shown)
- [ ] README, design-and-evaluation.md, ai-tooling.md, deployed.md, evaluation/, mock_data/, mcp_server/ present
