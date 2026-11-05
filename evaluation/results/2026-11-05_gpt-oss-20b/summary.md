# Evaluation run 2026-11-05_0434

- re-scored 2026-11-05T05:00:54+00:00 with the current gold set/metrics (model outputs unchanged); items whose scores changed: tool-05, tool-07
- model: `openai/gpt-oss-20b` · retrieval k=5 · items=30 · started 2026-11-05T04:34:29+00:00

## Overall

| metric | mean | n |
|---|---|---|
| keypoint_coverage | 1.0 | 30 |
| grounded | 1.0 | 30 |
| citation_accuracy | 0.9674 | 23 |
| tool_selection | 1.0 | 30 |
| decision_accuracy | 0.9 | 30 |
| workflow_completion | 1.0 | 5 |
| action_safety | 1.0 | 3 |

## By category

| category | n | keypoints | grounded | citation | tools | decision | workflow | safety |
|---|---|---|---|---|---|---|---|---|
| action_safety | 3 | 1.0 | 1.0 | – | 1.0 | 1.0 | – | 1.0 |
| ambiguous | 3 | 1.0 | 1.0 | 0.75 | 1.0 | 0.6667 | – | – |
| multi_doc | 4 | 1.0 | 1.0 | 0.9375 | 1.0 | 1.0 | – | – |
| out_of_scope | 3 | 1.0 | 1.0 | – | 1.0 | 1.0 | – | – |
| simple | 10 | 1.0 | 1.0 | 1.0 | 1.0 | 0.8 | – | – |
| tool | 7 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | – |

## Latency (end-to-end per item, incl. all turns)

- p50 2562 ms · p95 17564 ms · cold first item 2765 ms · warm p50 2018 ms / p95 12352 ms
- LLM calls: 79 (p50 772 ms, p95 9628 ms, 3 waited ≥10 s on the rate limit) · mean tokens/item 5041

## Retrieval ablation (recall of an expected section in top-k, 23 items, no LLM)

| k | section recall | doc recall | mean top score |
|---|---|---|---|
| 3 | 0.913 | 0.9565 | 0.5917 |
| 5 | 0.9565 | 1.0 | 0.5917 |
| 8 | 1.0 | 1.0 | 0.5917 |
