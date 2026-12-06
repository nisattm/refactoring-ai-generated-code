# Week 7 statistics

Selection: start `ce03f54`, mode `modules`, valid runs only; seed 20261204, 10000 bootstrap resamples. Sources: `results/experiments/pilot/runs.csv`.

Changes are final (kept) code minus start: lower is better for every metric except weighted MI. With few runs per approach the tests have little power; effect sizes and descriptive values come first (docs/metrics.md, section 5). Pairwise tests are reported for every metric; they are confirmatory only where the Kruskal-Wallis test of that metric is below 0.05.

## Runs

| Approach | Runs | Successful |
| --- | --- | --- |
| Single | pilot-sm01b | 0 of 1 |
| Iterative | pilot-im01 | 1 of 1 |
| Multi-Agent | pilot-mm01 | 0 of 1 |

Left out: `pilot-i01` (not a modules run); `pilot-s01` (not valid); `pilot-s01b` (not a modules run); `pilot-s02` (not a modules run); `scale-s01` (starts from v0-ai-baseline); `pilot-m01` (not valid); `pilot-m01b` (not a modules run); `pilot-sm01` (not valid).

## Primary metrics and cost per approach

Median [95 % bootstrap interval of the median] and the range of the runs.

| Measure | Single | Iterative | Multi-Agent |
| --- | --- | --- | --- |
| Mean CC (change) | -0.3678, -0.3678 … -0.3678 | -0.2682, -0.2682 … -0.2682 | -0.5092, -0.5092 … -0.5092 |
| Mean cognitive complexity (change) | -0.4926, -0.4926 … -0.4926 | -0.3293, -0.3293 … -0.3293 | -0.5772, -0.5772 … -0.5772 |
| Weighted MI (change) | 4.976, 4.976 … 4.976 | 6.3693, 6.3693 … 6.3693 | 3.6298, 3.6298 … 3.6298 |
| Duplication (change) | -0.4568, -0.4568 … -0.4568 | -0.5891, -0.5891 … -0.5891 | -0.3516, -0.3516 … -0.3516 |
| Smell count (change) | 12, 12 … 12 | -5, -5 … -5 | 21, 21 … 21 |
| Cost (USD, list price) | 3.7035, 3.7035 … 3.7035 | 5.3142, 5.3142 … 5.3142 | 16.3474, 16.3474 … 16.3474 |
| Claude time (s) | 984.5, 984.5 … 984.5 | 1340.7, 1340.7 … 1340.7 | 11586.1, 11586.1 … 11586.1 |
| Run time (s) | 2956, 2956 … 2956 | 7207, 7207 … 7207 | 293011, 293011 … 293011 |
| Output tokens | 146091, 146091 … 146091 | 218113, 218113 … 218113 | 738014, 738014 … 738014 |

## Kruskal-Wallis

| Measure | n | H | p | p method | p (chi-square) |
| --- | --- | --- | --- | --- | --- |
| Mean CC (change) | 3 | – | – | not enough runs | – |
| Mean cognitive complexity (change) | 3 | – | – | not enough runs | – |
| Weighted MI (change) | 3 | – | – | not enough runs | – |
| Duplication (change) | 3 | – | – | not enough runs | – |
| Smell count (change) | 3 | – | – | not enough runs | – |
| Cost (USD, list price) | 3 | – | – | not enough runs | – |
| Claude time (s) | 3 | – | – | not enough runs | – |
| Run time (s) | 3 | – | – | not enough runs | – |
| Output tokens | 3 | – | – | not enough runs | – |

## Pairwise Mann-Whitney U (Holm over the pairs of a measure) and Cliff's delta

Cliff's delta > 0: the first approach has the larger values (for a change of a lower-is-better metric that means less improvement).

| Measure | Pair | n | U | p | p Holm | Cliff's delta | Magnitude |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Mean CC (change) | Single – Iterative | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Mean CC (change) | Single – Multi-Agent | 1 / 1 | 1 | 1 | 1 | 1 | large |
| Mean CC (change) | Iterative – Multi-Agent | 1 / 1 | 1 | 1 | 1 | 1 | large |
| Mean cognitive complexity (change) | Single – Iterative | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Mean cognitive complexity (change) | Single – Multi-Agent | 1 / 1 | 1 | 1 | 1 | 1 | large |
| Mean cognitive complexity (change) | Iterative – Multi-Agent | 1 / 1 | 1 | 1 | 1 | 1 | large |
| Weighted MI (change) | Single – Iterative | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Weighted MI (change) | Single – Multi-Agent | 1 / 1 | 1 | 1 | 1 | 1 | large |
| Weighted MI (change) | Iterative – Multi-Agent | 1 / 1 | 1 | 1 | 1 | 1 | large |
| Duplication (change) | Single – Iterative | 1 / 1 | 1 | 1 | 1 | 1 | large |
| Duplication (change) | Single – Multi-Agent | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Duplication (change) | Iterative – Multi-Agent | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Smell count (change) | Single – Iterative | 1 / 1 | 1 | 1 | 1 | 1 | large |
| Smell count (change) | Single – Multi-Agent | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Smell count (change) | Iterative – Multi-Agent | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Cost (USD, list price) | Single – Iterative | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Cost (USD, list price) | Single – Multi-Agent | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Cost (USD, list price) | Iterative – Multi-Agent | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Claude time (s) | Single – Iterative | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Claude time (s) | Single – Multi-Agent | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Claude time (s) | Iterative – Multi-Agent | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Run time (s) | Single – Iterative | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Run time (s) | Single – Multi-Agent | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Run time (s) | Iterative – Multi-Agent | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Output tokens | Single – Iterative | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Output tokens | Single – Multi-Agent | 1 / 1 | 0 | 1 | 1 | -1 | large |
| Output tokens | Iterative – Multi-Agent | 1 / 1 | 0 | 1 | 1 | -1 | large |

## Change per complexity level (median over the runs, rows "module mean" of levels.csv)

| Level | Approach | Runs | Mean CC | Mean cognitive complexity | Weighted MI | Duplication |
| --- | --- | --- | --- | --- | --- | --- |
| simple | Single | 1 | -0.8612 | -1.1647 | -2.7318 | 0 |
| simple | Iterative | 1 | -0.0434 | -0.0826 | -0.4385 | 0 |
| simple | Multi-Agent | 1 | -0.8928 | -1.25 | -2.8227 | 0 |
| medium | Single | 1 | -0.4164 | -0.5496 | 2.7076 | -0.6963 |
| medium | Iterative | 1 | -0.3655 | -0.5029 | 6.3673 | -0.9687 |
| medium | Multi-Agent | 1 | -0.4098 | -0.4741 | 3.7408 | -0.5864 |
| complex | Single | 1 | -0.6756 | -0.8496 | 5.7062 | -0.5923 |
| complex | Iterative | 1 | -0.2324 | -0.263 | 6.7297 | -0.5923 |
| complex | Multi-Agent | 1 | -0.7872 | -0.8752 | 1.0473 | -0.0146 |

The simple level has two modules and is descriptive only (ADR 003, D3).

## Before and after per run (Wilcoxon signed-rank on module values, descriptive)

| Run | Approach | Metric | Modules | Changed | W+ | p | Method |
| --- | --- | --- | --- | --- | --- | --- | --- |
| pilot-im01 | Iterative | mean_cc | 14 | 9 | 0 | 0.0039 | exact |
| pilot-im01 | Iterative | mean_cognitive | 14 | 9 | 0 | 0.0039 | exact |
| pilot-im01 | Iterative | mi_weighted | 14 | 9 | 44 | 0.0078 | exact |
| pilot-im01 | Iterative | duplication_pct | 14 | 4 | 0 | 0.125 | exact |
| pilot-im01 | Iterative | smell_count | 14 | 5 | 0 | 0.0625 | exact |
| pilot-sm01b | Single | mean_cc | 14 | 14 | 0 | 0.0001 | exact |
| pilot-sm01b | Single | mean_cognitive | 14 | 14 | 0 | 0.0001 | exact |
| pilot-sm01b | Single | mi_weighted | 14 | 14 | 82 | 0.0676 | exact |
| pilot-sm01b | Single | duplication_pct | 14 | 4 | 0 | 0.125 | exact |
| pilot-sm01b | Single | smell_count | 14 | 9 | 40 | 0.043 | exact |
| pilot-mm01 | Multi-Agent | mean_cc | 14 | 8 | 0 | 0.0078 | exact |
| pilot-mm01 | Multi-Agent | mean_cognitive | 14 | 8 | 0 | 0.0078 | exact |
| pilot-mm01 | Multi-Agent | mi_weighted | 14 | 8 | 27 | 0.25 | exact |
| pilot-mm01 | Multi-Agent | duplication_pct | 14 | 2 | 0 | 0.5 | exact |
| pilot-mm01 | Multi-Agent | smell_count | 14 | 7 | 26 | 0.0625 | exact |

## Quality against cost (item 6)

Improvement in percent of the starting value (positive is better) next to the cost of the run. No combined score is formed: the five metrics are reported separately (docs/metrics.md, section 3).

| Run | Approach | Successful | USD | Claude s | Mean CC % | Mean cognitive complexity % | Weighted MI % | Duplication % | Smell count % |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| pilot-im01 | Iterative | true | 5.3142 | 1340.7 | 10.0093 | 17.7253 | 13.887 | 72.8183 | 6.0241 |
| pilot-sm01b | Single | false | 3.7035 | 984.5 | 13.7264 | 26.5152 | 10.8492 | 56.4648 | -14.4578 |
| pilot-mm01 | Multi-Agent | false | 16.3474 | 11586.1 | 19.0035 | 31.069 | 7.914 | 43.4611 | -25.3012 |

## Charts

![claude_s.svg](charts/claude_s.svg)
![duplication_pct_best_delta.svg](charts/duplication_pct_best_delta.svg)
![duration_s.svg](charts/duration_s.svg)
![mean_cc_best_delta.svg](charts/mean_cc_best_delta.svg)
![mean_cognitive_best_delta.svg](charts/mean_cognitive_best_delta.svg)
![mi_weighted_best_delta.svg](charts/mi_weighted_best_delta.svg)
![output_tokens.svg](charts/output_tokens.svg)
![quality_cost_duplication_pct.svg](charts/quality_cost_duplication_pct.svg)
![quality_cost_mean_cc.svg](charts/quality_cost_mean_cc.svg)
![quality_cost_mean_cognitive.svg](charts/quality_cost_mean_cognitive.svg)
![quality_cost_mi_weighted.svg](charts/quality_cost_mi_weighted.svg)
![quality_cost_smell_count.svg](charts/quality_cost_smell_count.svg)
![smell_count_best_delta.svg](charts/smell_count_best_delta.svg)
![usd_raw.svg](charts/usd_raw.svg)
