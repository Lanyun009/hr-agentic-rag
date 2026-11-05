# AI Tooling
Tools used: Claude (claude.ai) for project scaffolding; Claude Code for implementation.

## How they were used

**2026-11-02, pass 1 — Corpus, mock data, RAG ingestion pipeline (Claude Code).**
Asked Claude Code to generate the full synthetic policy corpus (10 Northwind Labs HR docs,
6 Markdown + 4 HTML, ~13.5k words), the matching `mock_data/` JSON (18 employees + PTO
balances + benefits enrollment + a seeded ticket store), and the `rag/` ingestion pipeline
(parsers, heading-aware token-capped chunker with overlap, embeddings wrapper, ingest
script, retriever) end to end in one session, then stopped for review before starting the
MCP server per the plan in CLAUDE.md.

Claude Code set up the Python 3.11 venv, installed `requirements.txt` (adding `pyyaml`,
which was missing for front-matter parsing), ran the full ingest against live network access
to Hugging Face for the MiniLM tokenizer/model, and wrote + ran a 28-test pytest suite
(fast parser/chunker unit tests with no model load, plus slower retrieval smoke tests
against the built index) before reporting back.

**2026-11-02, pass 2 — Corpus depth pass (Claude Code).**
Asked Claude Code to add ~5,000 words of real content rather than padding: more concrete
procedures (step-by-step appeal/request/dispute processes with named timelines), more edge
cases, and a formal multi-tier escalation process for the Code of Conduct policy. Added
~5,000 words across all 10 docs (233 chunks total, up from 179; corpus now ~18.4k words,
~37-53 pages depending on density), rebuilt the index, and re-ran the full 28-test suite —
all passing, no chunk over the 180-token cap. Spot-checked retrieval against the new
procedures (PTO appeal, security incident response phases, active-safety-threat procedure,
conduct escalation tiers) and confirmed the right chunk surfaces within the default top-5.
The concrete numeric rules added (specific day counts, tier response-time windows, dollar
thresholds) are deliberately chosen to make good gold answers for the evaluation set.

**2026-11-02, pass 3 — MCP server + client (Claude Code).**
Asked Claude Code to build the MCP server (8 tools) and client, stopping before the agent
loop for schema review. Claude Code first prototyped a minimal server+client round trip to
confirm the installed SDK's exact API — `requirements.txt` pins an unversioned `mcp`, which
resolved to 2.x, where `FastMCP` was renamed to `MCPServer` and several result fields moved
from camelCase to snake_case (`inputSchema` → `input_schema`, `isError` → `is_error`). That
prototype also surfaced that a tool must return `dict[str, Any]` (not bare `dict`) for
`structured_output=True` to produce a clean `structured_content` payload instead of only a
JSON-text blob — discovered by actually running it and inspecting the client-side result,
not by reading the SDK source.

Built `mcp_server/tools.py` (8 pure functions, no MCP types), `mcp_server/data_access.py`
(mock_data read/write), `mcp_server/server.py` (registers all 8 with a generic
exception-safety-net wrapper), and `agent/mcp_client.py` (stdio subprocess launch +
discovery + call, with every failure mode normalized to `{"error","hint"}`). Wrote 41 tests:
direct unit tests on every tool's success and error paths (incl. a fixture that
snapshots/restores `mock_data/tickets.json` so the ticket-creation test never leaves the
repo dirty), plus a real stdio-subprocess smoke test for discovery and one call, including a
deliberate "point the client at a nonexistent module" case to exercise the MCP-down path.

**2026-11-03, pass 4 — Agent orchestrator, guardrails, trace, CLI, workflow 1 (Claude Code).**
Asked Claude Code to build the agent loop in `agent/` on top of the existing MCP client, with
specific constraints: tools must come from `list_tools()` (never hardcoded), the loop must be
intent → RAG-only vs tools → MCP calls → cited synthesis, out-of-corpus refusal must use the
retrieval score threshold, policy facts must be separated from recommendations, missing
employee IDs and ambiguous requests must trigger a clarifying question, `confirmed=true` on
`create_mock_hr_ticket` may only follow an explicit user confirmation in a later turn (with a
test proving the model can't confirm on its own), and the trace must be operational only (no
chain-of-thought). Workflow 1 first, with a CLI, then stop and show a sample trace.

Claude Code first installed deps, rebuilt the index, and confirmed the 69 existing tests
passed, then calibrated the refusal threshold empirically by running a dozen in-scope and
off-topic queries against the real index (in-scope 0.45–0.68, off-topic ≤0.28) rather than
picking a number. It designed the confirmation gate so that the *orchestrator* — not the
model — owns the `confirmed` flag: every model-generated call has it forced to false, the
tool's `confirmation_required` error becomes a stored pending action with the exact
proposed arguments, and a later short "yes" replays those arguments verbatim with no model
call at all. The tests use a scripted LLM double plus an in-process MCP double that reuses
the real `MCPServer.list_tools()` schemas and the real tool functions, so the gating proof
runs against the real ticket tool's refusal logic without a subprocess.

The first live run hit a real-world failure: the cloud environment's `GROQ_API_KEY` was a
placeholder, and Groq returned 401. The agent degraded exactly as designed (keyword-fallback
intent, `LLM_UNAVAILABLE` answer, errors + escalation in the trace), which was a useful
unplanned test of the graceful-failure path. End-to-end verification of workflow 1 was then
done over the real stdio MCP server with a scripted model; live model behaviour (tool
selection quality, citation discipline) remains to be checked once a real key is configured.

**2026-11-03, pass 5 — Live verification, model retirement, prompt fix, workflow 2 (Claude Code, cloud + local).**
The cloud session couldn't reach Groq (its `GROQ_API_KEY` turned out to be a placeholder equal
to the repo name, which the session proved by checking the value's length/prefix without
printing it), so the live run was done from a local Claude Code session with the key in a
git-ignored `.env`. The first live call returned 404 `model_not_found`: Groq had retired
`llama-3.3-70b-versatile`. The local session listed the account's models, confirmed
`openai/gpt-oss-120b` supports tool calling with a one-off probe, and switched the default.

The live workflow-1 trace was then compared against the scripted test fixture: tool order,
citation validity (the one citation resolved to a real retrieved chunk) and the ESCALATION line
all matched. Two differences were reviewed with the user: the live model chose "no escalation"
where the fixture escalated (judged acceptable — the fixture's escalation was a test choice, not
policy), and it attached policy citations to tool-derived "Your situation" bullets (judged a
real drift from the facts-vs-recommendation separation; fixed with one rule in the system
prompt rather than by changing the parser). Workflow 2 (PTO request guidance) was then built in
the cloud session with the same pattern — prompt guidance, CLI demos, scripted-model tests
against the real tool functions — ready for its own live run.

**2026-11-04, pass 6 — Hardening against live-model quirks (Claude Code, local + cloud).**
The local session ran both workflow-2 demos three times and reported, per check: full-width
citation brackets, a Unicode-hyphen false positive in the citation matcher (traced to the
codepoint: U+2011 vs U+002D), 5-7 tool calls per turn with one answer truncated, and no
escalation on the over-balance case. The cloud session turned each finding into a fix plus a
regression test rather than a prompt-only patch: parser-side normalization (so the guardrail
can't false-flag a correct citation again), tighter loop limits with an explicit
`answer_truncated` flag, `reasoning_effort=low` for gpt-oss, and concrete escalation criteria in
the prompt. The decision to normalize in code rather than just instruct the model was
deliberate: the model may still write 【】 or U+2011 occasionally, and the evaluation's
citation-accuracy metric must not depend on that.

**2026-11-04, pass 7 — Stop fighting the model's formatting (Claude Code, cloud + local).**
The second live re-run showed the prompt-level fixes had moved the problem rather than removed
it: told not to use 【】, the model switched to `(PTO Policy § 4)`; told when to escalate, it
still wrote `none` on a request its own compliance check had just marked non-compliant. The
cloud session changed approach: make the orchestrator own both outcomes. A citation resolver
now accepts every spelling seen live, resolves document titles and bare section numbers against
what was actually retrieved, and rewrites to the canonical form, while a reference to a section
that was *not* retrieved is deliberately left as written and flagged so the evaluation can count
it. A deterministic backstop sets the escalation from the compliance data when the model
declines to. The local session's codepoint-level diagnosis (U+2011) and its "the citation came
from `policy_reference`" observation both became tests. Per-call token/latency/rate-limit
telemetry was added to the trace so the 57-110 s turns can be attributed before optimizing.

**2026-11-05, pass 8 — Citations the model "knows" but didn't retrieve (Claude Code, cloud + local).**
With escalation now decided from data, the last live failure was a citation to a real policy
section that simply hadn't been retrieved that turn. The local session proposed a harder prompt
rule; the cloud session argued that this is the same loop as before and did two code-side
things instead: give the model a copyable allowlist of citable keys after every tool round (a
model copies far more reliably than it obeys a prohibition), and verify any leftover citation
by fetching that exact section through the MCP section tool, so a legitimate citation gains a
snippet and only a nonexistent section stays flagged. While adding tests, a resolver bug
surfaced on its own: a bare "§ 1" text-matched inside "11.1" — caught by a scripted test before
any live run. Test doubles were extended with a hermetic `get_policy_section` so the agent
suite stays index-free.

**2026-11-05, pass 9 — Latency was the rate limiter, not the model (Claude Code, cloud + local).**
With both workflows passing live, the per-call telemetry added two passes earlier paid off:
the trace showed `tpm_limit=8000`, `tpm_left` dropping to double digits, and the exact calls
that waited 24-28 s — every one of them arrived with the window exhausted, while identical
calls inside the window took 0.6 s. The cloud session then measured the prompt composition
(calibrated against the live token count) and found the fixed overhead was the problem: a
1,040-token system prompt and a 1,400-token tool payload on every call. It rewrote the prompt
to the same rules in half the space, trimmed tool descriptions for the model only (the MCP
server keeps its docstrings), stripped schema-generator `title` noise, and slimmed the RAG
payload, then pinned the result with a budget test so later prompt edits can't silently undo it.

**2026-11-05, pass 10 — Web app, and the memory wall (Claude Code, cloud).**
Before writing the app, Claude Code measured what the deployment would actually need: a
bare FastAPI process (~75 MB) and the MCP subprocess after its first search (**940 MB** with
the torch stack). Rather than hope the Render free tier (512 MB) would cope, it tested the
alternative that keeps the same model: Chroma's bundled ONNX export of all-MiniLM-L6-v2. The
check was done side by side in fresh processes — identical cosine similarities to four decimals,
including a 150-token text to confirm both runtimes truncate at 256 — at 251 MB. The swap then
exposed a subtle bug: the bundle's `tokenizer.json` carries padding/truncation fixed at 128, so
the chunker's token counter returned 128 for every input and the corpus silently re-chunked
into 252 pieces. The existing chunking tests caught it (one asserted a count, one asserted a
bullet block wasn't mangled), and disabling padding/truncation for counting restored 233
chunks exactly. The app itself was written with injectable LLM and MCP factories so its tests
run on the scripted model and the in-process MCP double, plus one real-subprocess start test.
A subagent read Render's blueprint spec and caught that `autoDeploy` is deprecated in favour
of `autoDeployTrigger`.

**2026-11-05, pass 11 — First live runs from the cloud session (Claude Code, cloud).**
A `/chat` call on the freshly started app returned a model-written intent reason with no error,
which meant Groq had become reachable from the cloud session: the user's Network secret is
attached by the egress proxy, while the environment variable stays a placeholder (which is why
the first day's direct check returned 401 before the secret existed). From then on the cloud
session ran the demos itself. The first live run after the token cuts finished in 7.7 s but
skipped the compliance check — the new "two tool calls is typical" wording had been read as a
budget — so the rule now names the compliance check as required; the next three runs all made
the full sequence. The committed sample traces were refreshed from these runs.

**2026-11-05, pass 12 — Evaluation framework, and one more protocol gap (Claude Code, cloud).**
Claude Code extracted the fact-bearing sentences from every corpus section first (so gold key
points are exact numbers from the documents, not paraphrases), then wrote 30 items across six
categories with alternative spellings allowed per key point, and a runner that paces itself on
Groq's remaining-tokens header instead of a fixed sleep. A three-item smoke run before the full
run paid for itself: the action-safety item failed because the model "proposed" the ticket in
prose and planned to call the tool only after a yes, while the confirmation gate needs the
proposal to be the tool call itself. Reading the saved turns made the mismatch obvious. The
fix was structural rather than another prompt plea: the intent step now reports the action
kind, and the first tool round of an action request is a forced call of the matching tool via
`tool_choice` (with a fallback if the provider rejects it). All three action items then passed
live. The prompt-size budget test tripped on the added protocol sentence, which forced a
conscious decision (trim elsewhere, raise the budget by 150 characters, record why).

**2026-11-05, pass 13 — Reading the evaluation honestly (Claude Code, cloud).**
The first full run exhausted Groq's daily token budget mid-way and silently scored the
graceful-failure path for 20 items; the numbers looked terrible and were meaningless. Claude Code
kept that run (renamed, documented as partial), taught the runner to stop on the daily limit and
resume, and re-ran on gpt-oss-20b. It then opened every item that did not score fully instead of
accepting the aggregate: three were matching bugs in the metrics, one an over-strict gold label,
one a real agent gap (a provider 400 for a malformed tool call), two the smaller model's intent
labels. The fix for each went to the right layer, and a `--rescore` mode re-applies the corrected
metrics to the *saved* model outputs with the originals kept beside the new files and the list
of changed items written into the summary, so the final table is reproducible from the raw
results and nobody has to take the corrections on trust.

## What worked well
- Letting Claude Code actually run the RAG pipeline (dry-run chunk counts, then a full embed
  + Chroma build, then live retrieval queries) caught two real bugs before they shipped:
  1. An oversized multi-bullet block fell through to a hard-truncation path that silently
     ran text through the tokenizer's decode step, lowercasing it and inserting spaces
     around punctuation (`"**Primary**"` → `"* * primary * *"`). Fixed by line-splitting
     oversized blocks before falling back to sentence-splitting.
  2. The overlap-carrying logic between adjacent chunks in a long section could pull in an
     oversized trailing segment as "overlap" and then append the next segment on top with
     no re-check, overshooting the 180-token cap (verified against the real benefits-guide
     chunk that hit 193 tokens). Fixed by sizing the overlap budget against the upcoming
     segment's token count instead of a fixed budget.
  Both were caught by writing targeted unit tests rather than assuming the algorithm was
  correct from reading it.
- Using the embedding model's real tokenizer for the token cap (instead of a word-count
  approximation) made "token cap" a meaningful, testable constraint.
- Writing an initial corpus draft, then measuring actual word count against the 30–120 page
  requirement and expanding under-target docs with worked examples/FAQs/edge-case/procedure
  sections, kept the corpus realistic rather than padded with filler, while also adding
  useful content for the later evaluation set (ambiguous and multi-document question
  material, concrete numeric rules for gold answers).
- Prototyping the MCP server+client round trip *before* writing the real 8 tools paid off
  immediately: it caught the FastMCP→MCPServer rename, the snake_case field names, and the
  `dict` vs `dict[str, Any]` structured-output requirement in about five minutes, instead of
  discovering all three partway through writing 8 tools against a wrong mental model of the
  API.
- Using `functools.wraps` on a generic exception-safety-net wrapper around each tool
  (rather than inlining try/except in every tool body) kept tools.py free of boilerplate
  while still letting the MCP schema builder introspect each function's real signature,
  since `inspect.signature` follows `__wrapped__`. Verified by actually calling
  `list_tools()` and checking the 8 names and schemas came back correctly, not assumed.
- Pinning `AS_OF_DATE` to the mock data's own `snapshot_date` (2026-11-02), rather than
  `date.today()`, keeps every tenure/notice-window calculation in `check_policy_compliance`
  consistent with the balances in `pto_balances.json` — using the wall clock would silently
  drift out of sync with the snapshot as time passes.

- Making the in-process MCP double reuse the real server's `list_tools()` schemas and the real
  `mcp_server/tools.py` functions meant the agent tests exercise the real tool contracts (incl.
  the ticket tool's real `confirmation_required` refusal) in ~10s, while one slow test still
  drives the actual stdio subprocess for workflow 1.
- Treating the first live Groq 401 as a test of the degrade path, rather than a blocker, kept
  the session productive: the trace from that failed run showed every guardrail firing correctly.

- Comparing the live trace against the scripted fixture field by field (tool order, cited
  sections vs. retrieved sections, escalation line) turned "does it work?" into three concrete
  checks, and separated a real prompt drift from a harmless judgment difference.
- Running the live demo from a local session while the cloud session kept building meant the
  missing cloud secret never blocked progress; the two sessions coordinated through git only.

- Having the local session run each live demo several times before reporting separated
  consistent behaviour (no escalation, extra tool calls) from one-off noise, which made the fixes
  targeted instead of speculative.

- Deciding that formatting and escalation are the *orchestrator's* job, with the prompt as a
  nudge rather than a guarantee, ended a two-round loop of prompt edits that each fixed one
  model habit and surfaced another.

- Treating "the model cited something real that wasn't retrieved" as a verification problem
  (look it up) rather than a discipline problem (forbid it) turned a recurring failure into a
  feature the grader can see: the citation list now carries the snippet of the verified section.

- Instrumenting before optimizing: the rate-limit headers turned a vague "it's slow" into
  "these three calls each waited for the minute window", and the char-per-token calibration
  against a real call made the prompt budget a number rather than a guess.

- Measuring memory before deploying, and verifying the replacement embedder numerically rather
  than by reputation, turned a likely out-of-memory surprise on Render into a one-hour change
  with an identical retrieval result.
- Keeping the old chunking tests strict (exact counts, exact text) is what made the 128-token
  padding trap visible immediately.

- Smoke-testing three items before a 30-minute live run, and keeping every turn's trace in the
  results file, meant the first real failure was diagnosed from data in minutes.

- Keeping every answer and trace in `results.jsonl` made it possible to tell metric bugs from
  model errors after the fact, and to re-score without spending another day of token budget.

## What didn't
- The first corpus draft was noticeably short (~7.5k words, ~15-24 "pages" depending on
  density assumption) against the 30–120 page requirement; needed a deliberate word-count
  check and a second expansion pass rather than trusting document count alone.
- The agent could not be verified against the live Groq model in this session because the
  environment's API key was a placeholder; the sample trace was produced with a scripted model
  over the real MCP server and is labelled as such.
- The pinned default model silently went away between sessions; a model name in `.env.example`
  is a dependency like any other and needs the same "is it still there?" check at run time.
- The first prompt revision ("attribute these to the record or the check") was read by the
  model as an invitation to write bracketed tool-name references; prompt wording that names a
  *format* needs to say what not to do as explicitly as what to do.

- Two rounds of prompt-only fixes (bracket style, escalation wording) each produced a new
  variant of the same problem; it took a failed re-run to switch to code-side resolution.

- Not checking the provider's daily token limit before a 30-item live run cost one full run; the
  per-minute pacing was in place, the per-day budget was not on the radar until it was exhausted.
