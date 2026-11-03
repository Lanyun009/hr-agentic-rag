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

## Run locally
```bash
python -m rag.ingest          # build the Chroma index from corpus/ (~180 chunks, ~5-25s)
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
