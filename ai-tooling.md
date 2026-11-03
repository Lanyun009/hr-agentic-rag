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

## What didn't
- The first corpus draft was noticeably short (~7.5k words, ~15-24 "pages" depending on
  density assumption) against the 30–120 page requirement; needed a deliberate word-count
  check and a second expansion pass rather than trusting document count alone.
