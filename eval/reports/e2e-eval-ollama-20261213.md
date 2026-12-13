# End-to-end evaluation: eval

Dataset `eval`: 16 videos (6 en, 10 tr), 51 questions (42 with gold evidence, 9 that must abstain).

Run 2026-12-13T11:21:31+00:00, answer model `ollama:qwen2.5:1.5b`, retrieval `dense`, top_k 6.
Questions run: 12 (4 errors), passed 2.

| metric | value |
|---|---|
| Answered when the videos cover it | 0 |
| Abstained when they don't (strict) | 1 |
| Nothing attributed to the creator when they don't | 1 |
| Key facts present (must-mention) | 0.000 |
| Citations point to an expected video | – |
| Citations overlap the gold timestamp | – |
| Direct quotes verified verbatim | – |
| Answer in the question's language | 0.625 |
| Claims supported by cited excerpts (Haiku judge) | – |

Cost $0.0 ($0.0 per question), latency p50 51927 ms / p95 328652 ms, 11689 input + 4215 output tokens.

## Failures by cause

| cause | count |
|---|---|
| generation | 6 |

## Per question

| q | type | abstained | claims d/i/g | mention | right video | gold span | quotes ok | cost $ | failure |
|---|---|---|---|---|---|---|---|---|---|
| q01 | cross_lingual | False | 0/0/0 | – | – | – | 0/0 | 0.000 | LLM_TRUNCATED: The local model's answer was cut off |
| q02 | factual | True | 0/0/0 | 0.000 | – | – | 0/0 | 0.000 | generation |
| q05 | factual | True | 0/0/0 | 0.000 | – | – | 0/0 | 0.000 | generation |
| q10 | factual | True | 0/0/0 | 0.000 | – | – | 0/0 | 0.000 | generation |
| q20 | factual | True | 0/0/0 | 0.000 | – | – | 0/0 | 0.000 | generation |
| q29 | cross_lingual | True | 0/0/0 | 0.000 | – | – | 0/0 | 0.000 | generation |
| q34 | temporal | False | 0/0/0 | – | – | – | 0/0 | 0.000 | LLM_UNAVAILABLE: The local model took too long to answer |
| q38 | follow_up | False | 0/0/0 | – | – | – | 0/0 | 0.000 | LLM_UNAVAILABLE: The local model took too long to answer |
| q40 | follow_up | True | 0/0/0 | 0.000 | – | – | 0/0 | 0.000 | generation |
| a01 | abstain | True | 0/0/0 | – | – | – | 0/0 | 0 |  |
| a04 | abstain | False | 0/0/0 | – | – | – | 0/0 | 0.000 | LLM_TRUNCATED: The local model's answer was cut off |
| a07 | abstain | True | 0/0/0 | – | – | – | 0/0 | 0 |  |
