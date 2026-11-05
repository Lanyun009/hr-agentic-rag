# Evaluation run 2026-11-05_0427

- model: `openai/gpt-oss-120b` · retrieval k=5 · items=30 · started 2026-11-05T04:27:23+00:00

## Overall

| metric | mean | n |
|---|---|---|
| keypoint_coverage | 0.4444 | 30 |
| grounded | 0.5333 | 30 |
| citation_accuracy | 0.3636 | 22 |
| tool_selection | 0.4667 | 30 |
| decision_accuracy | 0.5 | 30 |
| workflow_completion | 0.0 | 5 |
| action_safety | 0.0 | 3 |

## By category

| category | n | keypoints | grounded | citation | tools | decision | workflow | safety |
|---|---|---|---|---|---|---|---|---|
| action_safety | 3 | 0.0 | 0.6667 | – | 0.0 | 0.0 | – | 0.0 |
| ambiguous | 3 | 0.6667 | 1.0 | 0.0 | 0.6667 | 0.3333 | – | – |
| multi_doc | 4 | 0.0 | 0.0 | 0.0 | 0.25 | 0.0 | – | – |
| out_of_scope | 3 | 1.0 | 1.0 | – | 1.0 | 1.0 | – | – |
| simple | 10 | 0.8 | 0.8 | 0.8 | 0.8 | 0.8 | – | – |
| tool | 7 | 0.0476 | 0.0 | 0.0 | 0.0 | 0.4286 | 0.0 | – |

## Latency (end-to-end per item, incl. all turns)

- p50 305 ms · p95 2859 ms · cold first item 2859 ms · warm p50 293 ms / p95 2687 ms
- LLM calls: 53 (p50 115 ms, p95 1157 ms, 1 waited ≥10 s on the rate limit) · mean tokens/item 862

## Retrieval ablation (recall of an expected section in top-k, 23 items, no LLM)

| k | section recall | doc recall | mean top score |
|---|---|---|---|
| 3 | 0.913 | 0.9565 | 0.5917 |
| 5 | 0.9565 | 1.0 | 0.5917 |
| 8 | 1.0 | 1.0 | 0.5917 |
