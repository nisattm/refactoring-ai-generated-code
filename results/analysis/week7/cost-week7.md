# Tokens, cost and time of the runs (Week 7, comparison item 4)

Written by hand from `results/experiments/runs.csv` and the `calls` of each `run.json` (cost per call: `usd_diff`). The runs of the analysis are `sm02`, `im01` and `mm03`; `sm02`–`sm05` give Single's range (ADR 006, addendum of 8 December). Cost is the list price reported by Claude Code, not an amount paid: the runs use subscriptions ([`docs/metrics.md`](../../../docs/metrics.md), section 8). Multi-Agent's cost by role is in [`multiagent-week7.md`](multiagent-week7.md).

## Result in short

- **Multi-Agent costs 2.5–2.6 times Single** (33.16 USD against 12.60–13.04 USD), **Iterative about 1.2 times** (15.43 USD).
- **Multi-Agent's Claude time is about 12 times Single's** (9.0 h against 0.74–0.77 h); it also produced 3.5 times the output tokens.
- **Iterative's run time is long because of measuring, not because of Claude:** 0.95 h of Claude time but 16.8 h of measurement, since every round inside a module is measured (56 rounds in 29 modules).
- Only Multi-Agent lost money and time to usage limits: two five-hour cuts, 4.05 USD of discarded calls and 3.7 h of waiting.

## Per run

| | Single (sm02) | Single range (sm02–sm05) | Iterative (im01) | Multi-Agent (mm03) |
| --- | ---: | ---: | ---: | ---: |
| Cost (USD, list price) | 12.60 | 12.60–13.04 | 15.43 | 33.16 |
| of which lost in usage-limit cuts | 0 | 0 | 0 | 4.05 |
| Median cost per module (USD) | 0.33 | 0.33–0.38 | 0.38 | 0.59 |
| Claude calls | 29 | 29 | 58 | 30 (1 Analyzer + 29 modules; 2 more cut and discarded) |
| Output tokens | 398,698 | 398,698–431,131 | 511,869 | 1,413,369 |
| Cache read tokens | 21.1 M | 19.4–21.1 M | 25.8 M | 38.7 M |
| Cache write tokens | 1.62 M | 1.62–1.70 M | 1.93 M | 5.23 M |
| Claude time (h) | 0.76 | 0.74–0.77 | 0.95 | 9.03 |
| Measurement time (h) | 3.76 | 3.76–4.22 | 16.76 | 6.56 |
| Waiting for the usage limit (h) | 0 | 0 | 0 | 3.74 |
| Run time, start to end (h) | 4.6 | 4.6–5.1 | 17.9 | 19.4 |
| Account | exp-1 | exp-1 | exp-2 | nisa-max |

## Mean cost per module by complexity level (USD)

| Level (modules) | Single (sm02) | Single range | Iterative (im01) | Multi-Agent (mm03, without the Analyzer) |
| --- | ---: | ---: | ---: | ---: |
| simple (2) | 0.16 | 0.14–0.16 | 0.24 | 0.26 |
| medium (5) | 0.71 | 0.59–0.72 | 0.96 | 1.89 |
| complex (22) | 0.40 | 0.40–0.44 | 0.46 | 0.71 |

Levels from `dataset/README.md`. The medium level includes module 14, the API layer (7,228 lines, the largest module), which makes it the most expensive level in every approach. Multi-Agent's Analyzer call (7.51 USD) covers all modules and is not split by module; the two calls cut by the usage limit are counted in their modules.

## Notes

- Measurement time depends on the computer and is not comparable between approaches; the runs ran on different computers (ADR 006, threat 8).
- The number of usage-limit cuts depends on the account and on how much of the five-hour window was used at the start (`window_pct_start` in `runs.csv`: 0–2 % in all six runs).
