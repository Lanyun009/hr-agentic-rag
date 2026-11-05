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
