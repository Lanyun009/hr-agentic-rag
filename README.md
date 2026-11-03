# HR Agentic RAG Assistant

Agentic HR assistant for the fictional company Northwind Labs: policy RAG with citations + MCP-based tool use over synthetic employee data.

> Deployed app: _TBD_ (see `deployed.md`)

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
- `embeddings.py` — wraps `sentence-transformers/all-MiniLM-L6-v2`; shared by ingest and
  query time so vectors are always comparable.
- `ingest.py` — builds the persistent Chroma index from `corpus/`. Deterministic: parsing,
  chunking, and the embedding model's forward pass have no randomness, so rebuilding from an
  unchanged corpus reproduces the same index.
- `retrieve.py` — top-k cosine search, with an optional `doc_id` filter; returns
  `doc_id`/`title`/`section`/`snippet`/`score` for each hit, ready for citations.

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

## Run locally
```bash
python -m rag.ingest          # build the Chroma index from corpus/ (~230 chunks, ~5-25s)
python -m rag.retrieve "How many weeks of parental leave do I get?"   # quick manual check
uvicorn app.main:app --reload # http://localhost:8000
```

## Tests & evaluation
```bash
pytest
python -m evaluation.run_eval
```

## Deployment
_TBD — Render free tier via `render.yaml`._

## Team
_TBD (solo or group of up to 3)._
