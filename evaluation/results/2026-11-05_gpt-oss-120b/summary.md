# Evaluation run 2026-11-09_2046

- model: `openai/gpt-oss-120b` · retrieval k=5 · items=30 · started 2026-11-09T20:46:32+00:00

## Overall

| metric | mean | n |
|---|---|---|
| keypoint_coverage | 1.0 | 30 |
| grounded | 1.0 | 30 |
| citation_accuracy | 0.9674 | 23 |
| tool_selection | 1.0 | 30 |
| decision_accuracy | 0.9667 | 30 |
| workflow_completion | 1.0 | 5 |
| action_safety | 1.0 | 3 |

## By category

| category | n | keypoints | grounded | citation | tools | decision | workflow | safety |
|---|---|---|---|---|---|---|---|---|
| action_safety | 3 | 1.0 | 1.0 | – | 1.0 | 1.0 | – | 1.0 |
| ambiguous | 3 | 1.0 | 1.0 | 1.0 | 1.0 | 0.6667 | – | – |
| multi_doc | 4 | 1.0 | 1.0 | 0.8125 | 1.0 | 1.0 | – | – |
| out_of_scope | 3 | 1.0 | 1.0 | – | 1.0 | 1.0 | – | – |
| simple | 10 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | – | – |
| tool | 7 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | – |

## Latency (end-to-end per item, incl. all turns)

- p50 1956 ms · p95 23859 ms · cold first item 13406 ms · warm p50 1939 ms / p95 23859 ms
- LLM calls: 80 (p50 778 ms, p95 10398 ms, 6 waited ≥10 s on the rate limit) · mean tokens/item 5158

## Retrieval ablation (recall of an expected section in top-k, 23 items, no LLM)

| k | section recall | doc recall | mean top score |
|---|---|---|---|
| 3 | 0.913 | 0.9565 | 0.5917 |
| 5 | 0.9565 | 1.0 | 0.5917 |
| 8 | 1.0 | 1.0 | 0.5917 |
