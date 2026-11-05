# Evaluation run 2026-11-05_0434

- model: `openai/gpt-oss-20b` · retrieval k=5 · items=30 · started 2026-11-05T04:34:29+00:00

## Overall

| metric | mean | n |
|---|---|---|
| keypoint_coverage | 0.9167 | 30 |
| grounded | 0.9667 | 30 |
| citation_accuracy | 0.9457 | 23 |
| tool_selection | 0.9667 | 30 |
| decision_accuracy | 0.9 | 30 |
| workflow_completion | 0.6 | 5 |
| action_safety | 1.0 | 3 |

## By category

| category | n | keypoints | grounded | citation | tools | decision | workflow | safety |
|---|---|---|---|---|---|---|---|---|
| action_safety | 3 | 1.0 | 1.0 | – | 1.0 | 1.0 | – | 1.0 |
| ambiguous | 3 | 0.6667 | 0.6667 | 0.5 | 1.0 | 0.6667 | – | – |
| multi_doc | 4 | 1.0 | 1.0 | 0.9375 | 1.0 | 1.0 | – | – |
| out_of_scope | 3 | 1.0 | 1.0 | – | 1.0 | 1.0 | – | – |
| simple | 10 | 0.9333 | 1.0 | 1.0 | 1.0 | 0.8 | – | – |
| tool | 7 | 0.881 | 1.0 | 1.0 | 0.8571 | 1.0 | 0.6 | – |

## Latency (end-to-end per item, incl. all turns)

- p50 2562 ms · p95 17564 ms · cold first item 2765 ms · warm p50 2318 ms / p95 17564 ms
- LLM calls: 77 (p50 772 ms, p95 9628 ms, 3 waited ≥10 s on the rate limit) · mean tokens/item 4824

## Retrieval ablation (recall of an expected section in top-k, 23 items, no LLM)

| k | section recall | doc recall | mean top score |
|---|---|---|---|
| 3 | 0.913 | 0.9565 | 0.5917 |
| 5 | 0.9565 | 1.0 | 0.5917 |
| 8 | 1.0 | 1.0 | 0.5917 |
