# End-to-end evaluation: eval

Dataset `eval`: 16 videos (6 en, 10 tr), 51 questions (42 with gold evidence, 9 that must abstain).

Run 2026-12-13T11:56:39+00:00, answer model `excerpt mode (no model)`, retrieval `dense`, top_k 6.
Questions run: 51 (0 errors), passed 47.

| metric | value |
|---|---|
| Answered when the videos cover it | 1 |
| Abstained when they don't (strict) | 0.889 |
| Nothing attributed to the creator when they don't | 0.889 |
| Key facts present (must-mention) | 0.925 |
| Citations point to an expected video | 0.968 |
| Citations overlap the gold timestamp | 0.952 |
| Direct quotes verified verbatim | 1.000 |
| Answer in the question's language | – |
| Claims supported by cited excerpts (Haiku judge) | – |

Cost $0 ($0 per question), latency p50 1879 ms / p95 2201 ms, 0 input + 0 output tokens.

## Failures by cause

| cause | count |
|---|---|
| answered_unanswerable | 1 |
| generation | 3 |

## Per question

| q | type | abstained | claims d/i/g/e | mention | right video | gold span | quotes ok | cost $ | failure |
|---|---|---|---|---|---|---|---|---|---|
| q01 | cross_lingual | False | 0/0/0/3 | 1.000 | 0.333 | 0.333 | 3/3 | 0 |  |
| q02 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q03 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q04 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q05 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q06 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q07 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q08 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q09 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q10 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q11 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q12 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q13 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q14 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q15 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q16 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q17 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q18 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q19 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q20 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q21 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q22 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q23 | multi_video | False | 0/0/0/2 | 1.000 | 1.000 | 1.000 | 2/2 | 0 |  |
| q24 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q25 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q26 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q27 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q28 | factual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q29 | cross_lingual | False | 0/0/0/1 | 0.000 | 1.000 | 1.000 | 1/1 | 0 | generation |
| q30 | cross_lingual | False | 0/0/0/1 | 0.000 | 1.000 | 1.000 | 1/1 | 0 | generation |
| q31 | cross_lingual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q32 | cross_lingual | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q33 | temporal | False | 0/0/0/3 | 1.000 | 0.333 | 0.333 | 3/3 | 0 |  |
| q34 | temporal | False | 0/0/0/3 | 0.000 | 1.000 | 0.667 | 3/3 | 0 | generation |
| q35 | temporal | False | 0/0/0/2 | 1.000 | 1.000 | 1.000 | 2/2 | 0 |  |
| q36 | multi_video | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q37 | multi_video | False | 0/0/0/3 | – | 1.000 | 0.667 | 3/3 | 0 |  |
| q38 | follow_up | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q39 | follow_up | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q40 | follow_up | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| q41 | no_recommendation | False | 0/0/0/1 | – | 1.000 | 1.000 | 1/1 | 0 |  |
| q42 | false_premise | False | 0/0/0/1 | 1.000 | 1.000 | 1.000 | 1/1 | 0 |  |
| a01 | abstain | True | 0/0/0/0 | – | – | – | 0/0 | 0 |  |
| a02 | abstain | True | 0/0/0/0 | – | – | – | 0/0 | 0 |  |
| a03 | abstain | True | 0/0/0/0 | – | – | – | 0/0 | 0 |  |
| a04 | abstain | False | 0/0/0/3 | – | – | – | 3/3 | 0 | answered_unanswerable |
| a05 | abstain | True | 0/0/0/0 | – | – | – | 0/0 | 0 |  |
| a06 | abstain | True | 0/0/0/0 | – | – | – | 0/0 | 0 |  |
| a07 | abstain | True | 0/0/0/0 | – | – | – | 0/0 | 0 |  |
| a08 | abstain | True | 0/0/0/0 | – | – | – | 0/0 | 0 |  |
| a09 | abstain | True | 0/0/0/0 | – | – | – | 0/0 | 0 |  |
