# Retrieval evaluation: eval

Dataset `eval`: 16 videos (6 en, 10 tr), 51 questions (42 with gold evidence, 9 that must abstain).

Metrics are over questions with gold evidence. Context recall is the share of gold evidence spans that reach Claude's prompt; tokens is the mean context size.

| configuration | chunks | hit@1 | hit@3 | MRR | context recall | video recall | precision | tokens |
|---|---|---|---|---|---|---|---|---|
| production: dense + reranker | 38 | 0.905 | 1.000 | 0.944 | 1.000 | 1.000 | 0.278 | 963 |
| before Phase 5: hybrid, no reranker | 38 | 0.786 | 0.881 | 0.847 | 0.857 | 0.869 | 0.237 | 901 |
| dense, no reranker | 38 | 0.762 | 0.952 | 0.865 | 0.944 | 0.964 | 0.298 | 828 |
| hybrid + reranker | 38 | 0.881 | 1.000 | 0.933 | 0.988 | 0.988 | 0.265 | 971 |
| rerank top 12 only | 38 | 0.905 | 1.000 | 0.944 | 0.988 | 0.988 | 0.285 | 941 |
| MiniLM embedder + reranker | 38 | 0.905 | 1.000 | 0.944 | 0.988 | 0.988 | 0.273 | 957 |
| MiniLM embedder, no reranker | 38 | 0.643 | 0.929 | 0.788 | 0.988 | 0.988 | 0.311 | 905 |
| chunks 80 words / 45 s | 61 | 0.881 | 1.000 | 0.933 | 0.976 | 0.988 | 0.315 | 585 |
| chunks 220 words / 120 s | 27 | 0.952 | 0.976 | 0.963 | 0.976 | 0.976 | 0.232 | 1345 |
| top_k 4 | 38 | 0.905 | 1.000 | 0.944 | 1.000 | 1.000 | 0.397 | 649 |
| top_k 8 | 38 | 0.905 | 1.000 | 0.944 | 1.000 | 1.000 | 0.223 | 1294 |

## Context recall by question type

| configuration | cross_lingual | factual | false_premise | follow_up | multi_video | no_recommendation | temporal |
|---|---|---|---|---|---|---|---|
| production: dense + reranker | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| before Phase 5: hybrid, no reranker | 0.400 | 1.000 | 1.000 | 1.000 | 0.500 | 1.000 | 0.500 |
| dense, no reranker | 0.800 | 1.000 | 1.000 | 1.000 | 0.889 | 1.000 | 0.667 |
| hybrid + reranker | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.833 |
| rerank top 12 only | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.833 |
| MiniLM embedder + reranker | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.833 |
| MiniLM embedder, no reranker | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.833 |
| chunks 80 words / 45 s | 0.900 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.833 |
| chunks 220 words / 120 s | 0.800 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| top_k 4 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| top_k 8 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |

## Evidence gate calibration (production: dense + reranker)

- lowest top score of an answerable question: 0.796
- highest top score of an unanswerable question: 0.826
- unanswerable questions with a keyword hit: 0/9
- best threshold that blocks no answerable question: 0.79 (dense only), stops 6/9 unanswerable questions before calling Claude
- scores separable: no

## Misses (production: dense + reranker)

None: every gold span reached the prompt.
