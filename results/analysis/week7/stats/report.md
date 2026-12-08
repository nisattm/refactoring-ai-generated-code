# Week 7 statistics

Selection: start `v0-ai-baseline`, mode `modules`, valid runs only; seed 20261204, 10000 bootstrap resamples. Sources: `results/experiments/runs.csv`.

Changes are final (kept) code minus start: lower is better for every metric except weighted MI. Each approach is represented by its run of the analysis (its first valid main run); its other runs give a range.

**No run-level test.** At least one approach has fewer than 5 runs, so the Kruskal-Wallis and Mann-Whitney tests, the bootstrap intervals and Cliff's delta between approaches are not computed (ADR 006, addendum of 8 December: one run per approach). The comparison is descriptive; the module-level tests below are exploratory.

## Runs

| Approach | Run of the analysis | Runs | Successful |
| --- | --- | --- | --- |
| Single | sm02 | sm02, sm03, sm04, sm05 | 3 of 4 |
| Iterative | im01 | im01 | 1 of 1 |
| Multi-Agent | mm03 | mm03 | 1 of 1 |

Left out: `m01` (not valid); `m01b` (not valid); `m01c` (not a modules run); `sm01` (not valid); `sm01b` (not a main run (prompts before M-e/M-f, ADR 006 threat 5)).

## Primary metrics and cost per approach

The value of the run of the analysis; for an approach with more runs, the range of its runs (minimum … maximum, n).

| Measure | Single (sm02) | Iterative (im01) | Multi-Agent (mm03) |
| --- | --- | --- | --- |
| Mean CC (change) | -0.2917 (-0.3425 … -0.2653, n=4) | -0.3252 | -0.6258 |
| Mean cognitive complexity (change) | -0.3394 (-0.4074 … -0.3094, n=4) | -0.4006 | -0.7099 |
| Weighted MI (change) | 2.172 (1.6426 … 2.3256, n=4) | 1.9899 | 3.2206 |
| Duplication (change) | -1.4195 (-1.4195 … -1.1265, n=4) | -1.3121 | -1.6306 |
| Smell count (change) | -20 (-35 … -8, n=4) | -19 | -6 |
| Cost (USD, list price) | 12.605 (12.605 … 13.0374, n=4) | 15.4345 | 33.1568 |
| Claude time (s) | 2732.5 (2656.4 … 2785.8, n=4) | 3410.9 | 32523.9 |
| Run time (s) | 16491 (16491 … 18265, n=4) | 64333 | 69787 |
| Output tokens | 398698 (398698 … 431131, n=4) | 511869 | 1413369 |

## Change per complexity level (run of the analysis, rows "module mean" of levels.csv)

| Level | Approach | Runs | Mean CC | Mean cognitive complexity | Weighted MI | Duplication |
| --- | --- | --- | --- | --- | --- | --- |
| simple | Single | 1 | -0.8621 | -1.1531 | -2.6965 | 0 |
| simple | Iterative | 1 | -0.9396 | -1.263 | -2.8405 | 0 |
| simple | Multi-Agent | 1 | -0.9173 | -1.2804 | -3.0405 | 0 |
| medium | Single | 1 | -0.6987 | -0.8427 | 1.1338 | -1.1226 |
| medium | Iterative | 1 | -0.6419 | -0.8239 | 1.4686 | -0.7541 |
| medium | Multi-Agent | 1 | -0.9483 | -1.1253 | 1.4386 | -1.7278 |
| complex | Single | 1 | -0.4817 | -0.5676 | 2.1128 | -0.3392 |
| complex | Iterative | 1 | -0.5069 | -0.5989 | 1.1836 | -0.5181 |
| complex | Multi-Agent | 1 | -0.9033 | -0.9906 | 1.2141 | -0.7813 |

The simple level has two modules and is descriptive only (ADR 003, D3).

## Before and after per run (Wilcoxon signed-rank on module values, descriptive)

| Run | Approach | Metric | Modules | Changed | W+ | p | Method |
| --- | --- | --- | --- | --- | --- | --- | --- |
| sm02 | Single | mean_cc | 29 | 29 | 0 | 2.7e-06 | normal approximation |
| sm02 | Single | mean_cognitive | 29 | 29 | 0 | 2.7e-06 | normal approximation |
| sm02 | Single | mi_weighted | 29 | 29 | 318 | 0.0306 | normal approximation |
| sm02 | Single | duplication_pct | 29 | 20 | 16 | 0.0003 | exact |
| sm02 | Single | smell_count | 29 | 21 | 80 | 0.2072 | normal approximation |
| sm03 | Single | mean_cc | 29 | 28 | 0 | 4.0e-06 | normal approximation |
| sm03 | Single | mean_cognitive | 29 | 29 | 0 | 2.7e-06 | normal approximation |
| sm03 | Single | mi_weighted | 29 | 29 | 283 | 0.1599 | normal approximation |
| sm03 | Single | duplication_pct | 29 | 21 | 25 | 0.0018 | normal approximation |
| sm03 | Single | smell_count | 29 | 24 | 65.5 | 0.0143 | normal approximation |
| sm04 | Single | mean_cc | 29 | 29 | 0 | 2.7e-06 | normal approximation |
| sm04 | Single | mean_cognitive | 29 | 29 | 0 | 2.7e-06 | normal approximation |
| sm04 | Single | mi_weighted | 29 | 29 | 372 | 0.0009 | normal approximation |
| sm04 | Single | duplication_pct | 29 | 20 | 20 | 0.0007 | exact |
| sm04 | Single | smell_count | 29 | 27 | 197 | 0.855 | normal approximation |
| mm03 | Multi-Agent | mean_cc | 29 | 29 | 0 | 2.7e-06 | normal approximation |
| mm03 | Multi-Agent | mean_cognitive | 29 | 29 | 0 | 2.7e-06 | normal approximation |
| mm03 | Multi-Agent | mi_weighted | 29 | 29 | 289 | 0.1247 | normal approximation |
| mm03 | Multi-Agent | duplication_pct | 29 | 21 | 21 | 0.0011 | normal approximation |
| mm03 | Multi-Agent | smell_count | 29 | 23 | 148.5 | 0.7558 | normal approximation |
| im01 | Iterative | mean_cc | 29 | 29 | 1 | 3.0e-06 | normal approximation |
| im01 | Iterative | mean_cognitive | 29 | 29 | 0 | 2.7e-06 | normal approximation |
| im01 | Iterative | mi_weighted | 29 | 29 | 301 | 0.0727 | normal approximation |
| im01 | Iterative | duplication_pct | 29 | 21 | 28 | 0.0025 | normal approximation |
| im01 | Iterative | smell_count | 29 | 20 | 78.5 | 0.3299 | exact |
| sm05 | Single | mean_cc | 29 | 29 | 0 | 2.7e-06 | normal approximation |
| sm05 | Single | mean_cognitive | 29 | 29 | 0 | 2.7e-06 | normal approximation |
| sm05 | Single | mi_weighted | 29 | 29 | 290 | 0.1195 | normal approximation |
| sm05 | Single | duplication_pct | 29 | 19 | 41 | 0.0289 | exact |
| sm05 | Single | smell_count | 29 | 21 | 95 | 0.4738 | normal approximation |

## The approaches on the same modules (runs of the analysis, exploratory)

Change of each module (final minus start) in the run of the analysis of each approach. Friedman test over the modules and pairwise Wilcoxon signed-rank tests on the module changes, Holm over the pairs of a metric. "A better" and "B better" count the modules where that approach improved the metric more (a larger MI, a smaller value of every other metric); W+ is the signed-rank sum of the modules where the second approach's change is larger. Modules depend on each other and are refactored in one run, so they are not independent observations (docs/metrics.md, section 5): the tests describe the pattern over the modules, they do not generalise to new runs.

| Metric | Runs | Modules | Median change, Single | Median change, Iterative | Median change, Multi-Agent | Friedman Q | p | Method |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| mean_cc | sm02 / im01 / mm03 | 29 | -0.3674 | -0.3803 | -0.782 | 38.313 | 4.8e-09 | chi-square approximation |
| mean_cognitive | sm02 / im01 / mm03 | 29 | -0.412 | -0.4293 | -0.8541 | 36.3363 | 1.3e-08 | chi-square approximation |
| mi_weighted | sm02 / im01 / mm03 | 29 | 0.5104 | 0.5119 | 1.0313 | 1.3103 | 0.5194 | chi-square approximation |
| duplication_pct | sm02 / im01 / mm03 | 29 | -0.0798 | -0.1452 | -0.3512 | 6.8706 | 0.0322 | chi-square approximation |
| smell_count | sm02 / im01 / mm03 | 29 | 0 | 0 | 0 | 3.9467 | 0.139 | chi-square approximation |

| Metric | Pair (A – B) | Modules | Differ | A better | B better | W+ | p | p Holm |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| mean_cc | Single – Iterative | 29 | 28 | 12 | 16 | 169 | 0.4456 | 0.4456 |
| mean_cc | Single – Multi-Agent | 29 | 29 | 1 | 28 | 1 | 3.0e-06 | 9.0e-06 |
| mean_cc | Iterative – Multi-Agent | 29 | 29 | 1 | 28 | 4 | 4.1e-06 | 9.0e-06 |
| mean_cognitive | Single – Iterative | 29 | 26 | 11 | 15 | 133 | 0.2861 | 0.2861 |
| mean_cognitive | Single – Multi-Agent | 29 | 29 | 1 | 28 | 2 | 3.3e-06 | 1.0e-05 |
| mean_cognitive | Iterative – Multi-Agent | 29 | 29 | 2 | 27 | 4 | 4.1e-06 | 1.0e-05 |
| mi_weighted | Single – Iterative | 29 | 29 | 15 | 14 | 233 | 0.7457 | 1 |
| mi_weighted | Single – Multi-Agent | 29 | 29 | 11 | 18 | 249 | 0.5027 | 1 |
| mi_weighted | Iterative – Multi-Agent | 29 | 29 | 13 | 16 | 258 | 0.3871 | 1 |
| duplication_pct | Single – Iterative | 29 | 21 | 7 | 14 | 89 | 0.3662 | 0.3662 |
| duplication_pct | Single – Multi-Agent | 29 | 21 | 6 | 15 | 49 | 0.0218 | 0.0654 |
| duplication_pct | Iterative – Multi-Agent | 29 | 21 | 6 | 15 | 57 | 0.0438 | 0.0876 |
| smell_count | Single – Iterative | 29 | 13 | 7 | 6 | 48 | 0.9119 | 0.9119 |
| smell_count | Single – Multi-Agent | 29 | 19 | 13 | 6 | 129.5 | 0.1683 | 0.5048 |
| smell_count | Iterative – Multi-Agent | 29 | 21 | 14 | 7 | 151 | 0.2147 | 0.5048 |

## Quality against cost (item 6)

Improvement in percent of the starting value (positive is better) next to the cost of the run. No combined score is formed: the five metrics are reported separately (docs/metrics.md, section 3).

| Run | Approach | Successful | USD | Claude s | Mean CC % | Mean cognitive complexity % | Weighted MI % | Duplication % | Smell count % |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| sm02 | Single | true | 12.605 | 2732.5 | 9.6817 | 15.9186 | 5.6791 | 48.0763 | 5.5556 |
| sm03 | Single | true | 13.0374 | 2707.3 | 11.3678 | 19.1079 | 4.2949 | 40.1104 | 9.7222 |
| sm04 | Single | true | 12.8292 | 2785.8 | 9.5357 | 16.3266 | 6.0808 | 44.6115 | 2.2222 |
| mm03 | Multi-Agent | true | 33.1568 | 32523.9 | 20.7707 | 33.2958 | 8.4209 | 55.2259 | 1.6667 |
| im01 | Iterative | true | 15.4345 | 3410.9 | 10.7936 | 18.789 | 5.203 | 44.4388 | 5.2778 |
| sm05 | Single | false | 12.6422 | 2656.4 | 8.8055 | 14.5115 | 4.3658 | 38.1528 | 4.4444 |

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
