# Architecture

Two processes inside one free-tier Render web service, plus the Groq API. The web process never
loads a model; everything the agent knows arrives through MCP tool calls over stdio.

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

## The eight MCP tools and what they touch

Discovered at startup with `list_tools()`; the agent hardcodes none of them. Arrows point in the
request direction; every result comes back as a JSON object (`{"error", "hint"}` on failure).

```mermaid
flowchart LR
    CLIENT[MCP client<br/>agent/mcp_client.py] -- "JSON-RPC over stdio" --> SRV[MCP server<br/>mcp_server/server.py]
    subgraph RAG [Retrieval]
        T1[search_policy_documents]
        T2[get_policy_section]
    end
    subgraph DATA [Mock data]
        T3[lookup_employee_profile]
        T4[check_pto_balance]
        T5[lookup_benefits_status]
    end
    subgraph RULES [Rule engine]
        T6[check_policy_compliance]
    end
    subgraph ACTIONS [Mock actions]
        T7[create_mock_hr_ticket]
        T8[draft_hr_email]
    end
    SRV --> T1 & T2 & T3 & T4 & T5 & T6 & T7 & T8
    T1 -- "embed query, top-k" --> CH[(Chroma index<br/>233 chunks · ONNX MiniLM)]
    T2 -- "exact section" --> CH
    T3 -- reads --> MD[(mock_data/*.json<br/>employees · pto_balances ·<br/>benefits_enrollment)]
    T4 -- reads --> MD
    T5 -- reads --> MD
    T6 -- "reads + fixed thresholds" --> MD
    T7 -- "append only when confirmed=true" --> TK[(tickets.json)]
    T8 -. "draft text only, writes nothing" .-> DRAFT([returned to the user])
```

| Tool | Kind | Takes | Reads or writes | Used in |
|---|---|---|---|---|
| `search_policy_documents` | RAG | `query`, `k`=5, `doc_id`? | Chroma top-k via ONNX MiniLM; doc_id, title, section, snippet, text, score | Pre-search on every turn; the score decides refusal |
| `get_policy_section` | RAG | `doc_id`, `section`? | Exact chunks of one section, in document order | Model lookups; verifying a citation to a section not retrieved |
| `lookup_employee_profile` | Mock data | `employee_id` | `employees.json` | Workflows 1 and 2 |
| `check_pto_balance` | Mock data | `employee_id` | `employees.json`, `pto_balances.json` | Workflow 2 (optional when the compliance check runs) |
| `lookup_benefits_status` | Mock data | `employee_id` | `benefits_enrollment.json` | Benefits questions |
| `check_policy_compliance` | Rule engine | `check_type`, `employee_id`, `requested_pto_days`?, `requested_start_date`? | Employee record + balance; fixed policy thresholds; reference date 2026-11-02 | Workflows 1 and 2; a false result forces an escalation |
| `create_mock_hr_ticket` | Mock action | `employee_id`, `category`, `subject`, `description`, `confirmed` | Appends to `tickets.json` only when `confirmed=true`, which only the orchestrator sets after an explicit "yes" | Ticket requests |
| `draft_hr_email` | Mock action | `employee_id`, `purpose`, `key_points`, `recipient` | Template draft; sends nothing | Email drafts |

## Workflow 1 step by step

"Hi, I'm EMP-1003. Can I switch to fully remote?" (live trace: `docs/sample-trace-workflow1.json`)

| # | Where | What happens | Model call | MCP call |
|---|---|---|---|---|
| 1 | `app/main.py` | `/chat` finds the session, takes its lock, calls `run_turn`; a regex stores EMP-1003 in the session | | |
| 2 | `_classify_intent` | JSON-mode call: `remote_work_eligibility`, employee data needed, standalone search query | 1 | |
| 3 | `_run` | Mode decided in code: employee-specific + ID known → `tools` mode, all 8 tools offered | | |
| 4 | `_pre_retrieve` | `search_policy_documents(query, k=5)`; best score 0.68 ≥ 0.35 (no refusal) and ≥ 0.45 (not weak) | | 1 |
| 5 | `_tool_loop` | Model requests `lookup_employee_profile(EMP-1003)`: hired 2026-09-14 (49 days), no rating, remote-eligible role, US | 2 | 2 |
| 6 | `_tool_loop` | Model requests `check_policy_compliance(remote_work_eligibility)`: 2/4 criteria met, `eligible_to_request=false` | 3 | 3 |
| 7 | `_tool_loop` | Model answers: Policy facts (cited) / Your situation / Recommendation + `ESCALATION:` line | 4 | |
| 8 | `_resolve_and_verify_citations`, `_decide_escalation` | Citations rewritten to `[remote-work-policy § 2. Eligibility for Fully Remote Status]`; compliance false → `human_review_recommended` | | |
| 9 | `AgentResult.to_dict()` | Answer, citations with snippets, trace, session id back to the UI | | |

Workflow 2 ("EMP-1017 … 10 days off starting 2026-11-16") follows the same nine steps with
`check_pto_balance` (optional) and `check_policy_compliance(pto_request, 10, 2026-11-16)`: balance
(80 h vs 20 h) and notice (10 vs 14 business days) fail, the answer cites PTO Policy §4 and §11.1,
and the escalation names People Operations. It makes 4–5 model calls (~10–12k tokens), so on the
free tier's 8k tokens/minute one or two calls wait ~20 s; the trace's `llm_usage` shows which.

## One chat turn

```mermaid
sequenceDiagram
    participant U as User
    participant A as FastAPI /chat
    participant O as Orchestrator
    participant L as Groq LLM
    participant M as MCP server (stdio)
    U->>A: message (+ session id)
    A->>O: run_turn(message, state)
    O->>L: intent (JSON mode)
    L-->>O: intent, needs_employee_data, search_query
    Note over O: mode decided in code: rag_only / tools / clarify / refuse
    O->>M: search_policy_documents(query, k)
    M-->>O: passages + scores
    Note over O: refuse if best score < 0.35 (no synthesis)
    loop ≤ 4 rounds
        O->>L: messages + discovered tools + citable sections
        L-->>O: tool calls (confirmed forced false) or answer
        O->>M: call_tool(name, args)
        M-->>O: structured JSON ({error, hint} on failure)
    end
    Note over O: resolve/verify citations · escalation precedence · trace
    O-->>A: answer, citations, pending action, trace
    A-->>U: JSON / UI
```

## Confirmation gate for mock actions

```mermaid
stateDiagram-v2
    [*] --> Proposed: model calls create_mock_hr_ticket<br/>(orchestrator forces confirmed=false)
    Proposed --> Created: user replies "yes" / "go ahead"<br/>orchestrator replays stored args with confirmed=true (no model call)
    Proposed --> Dropped: user replies "no" / anything else
    Created --> [*]
    Dropped --> [*]
```
