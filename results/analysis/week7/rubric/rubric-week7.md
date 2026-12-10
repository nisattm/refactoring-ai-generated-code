# Design and logic rubric: scores of the LLM judge

**These are scores of an LLM judge (claude-opus-5-5), not human scores.** The rubric was scored only by the judge (`scripts/rubric.py judge`; ADR 006, addendum of 9 December 2026); the judge is from the family of the model that wrote the code, and no human score checks it (ADR 006, threats 10 and 11).

Sources: scores `results/rubric/judge/scores.csv`, key `results/rubric/key.csv`, levels `results/baseline/final/v0-ai-baseline-ct/modules.csv`, second round `results/rubric/judge-round2/scores.csv`. 348 units = 87 requirements × 4 versions, in 29 modules. Scale 1–5, higher is better; "mean of the five" is the mean of a unit's five dimensions.

Judge: `claude-opus-5-5`, effort `high`, Claude Code 2.1.308 (Claude Code), account label `ilay-pro`; 87 requirements scored, 0 failed; 16.32 USD at list price.

## Summary

- Mean of the five dimensions: Multi-Agent (mm03) 4.16, Iterative (im01) 3.89, Single (sm02) 3.80, Starting code (baseline) 2.87.
- Main test (modules as blocks, mean of the five), differences with p Holm < 0.05: Single over Starting code (p Holm 2.0e-05); Iterative over Starting code (p Holm 1.8e-05); Multi-Agent over Starting code (p Holm 2.0e-05); Multi-Agent over Single (p Holm 0.007); Multi-Agent over Iterative (p Holm 0.035). Not clear: Single – Iterative (p Holm 0.112).
- Self-consistency of the judge over 200 scores: kappa 0.79, quadratic 0.90.

## Versions

| Version | Units | responsibility | duplication | abstraction | error handling | readability | mean of the five | Median (unit mean) |
|---|---|---|---|---|---|---|---|---|
| Starting code (baseline) | 87 | 2.67 | 2.49 | 2.52 | 3.60 | 3.07 | 2.87 | 2.80 |
| Single (sm02) | 87 | 3.84 | 3.57 | 3.72 | 3.90 | 3.95 | 3.80 | 3.80 |
| Iterative (im01) | 87 | 3.91 | 3.74 | 3.84 | 3.95 | 4.01 | 3.89 | 4.00 |
| Multi-Agent (mm03) | 87 | 4.44 | 4.15 | 3.87 | 4.09 | 4.26 | 4.16 | 4.20 |

## Complexity levels (mean of the five)

Levels of the starting measurement's modules.csv. The simple level has two modules and is descriptive only (ADR 003, D3).

| Level | Modules | Units per version | Starting code (baseline) | Single (sm02) | Iterative (im01) | Multi-Agent (mm03) |
|---|---|---|---|---|---|---|
| simple | 2 | 6 | 3.63 | 4.43 | 4.43 | 4.37 |
| medium | 5 | 15 | 3.16 | 3.84 | 3.96 | 3.95 |
| complex | 22 | 66 | 2.73 | 3.73 | 3.82 | 4.19 |

## Main test: modules as blocks

Each module's value is the mean over its sampled requirements' units of a version; the 29 modules are the blocks of a Friedman test over the versions, followed by Wilcoxon signed-rank tests of each pair with the Holm correction. Modules are refactored in one run and depend on each other, so the p-values describe this sample of code, not a population of runs (one run per approach).

| Score | Blocks | Friedman Q | p |
|---|---|---|---|
| responsibility | 29 | 60.34 | 5.0e-13 |
| duplication | 29 | 60.08 | 5.7e-13 |
| abstraction | 29 | 52.09 | 2.9e-11 |
| error handling | 29 | 36.19 | 6.8e-08 |
| readability | 29 | 54.36 | 9.4e-12 |
| mean of the five | 29 | 54.16 | 1.0e-11 |

Pairs (Wilcoxon signed-rank; Holm over the pairs of a score):

| Score | A – B | A higher | B higher | Median B − A | p | p Holm |
|---|---|---|---|---|---|---|
| responsibility | Starting code – Single | 0 | 26 | 1.33 | 8.4e-06 | 4.1e-05 |
| responsibility | Starting code – Iterative | 0 | 26 | 1.33 | 8.3e-06 | 4.1e-05 |
| responsibility | Starting code – Multi-Agent | 0 | 28 | 2.00 | 3.9e-06 | 2.4e-05 |
| responsibility | Single – Iterative | 7 | 13 | 0.00 | 0.550 | 0.550 |
| responsibility | Single – Multi-Agent | 3 | 20 | 0.67 | 0.001 | 0.004 |
| responsibility | Iterative – Multi-Agent | 5 | 20 | 0.67 | 0.001 | 0.004 |
| duplication | Starting code – Single | 0 | 27 | 1.00 | 5.3e-06 | 2.1e-05 |
| duplication | Starting code – Iterative | 0 | 28 | 1.00 | 3.5e-06 | 2.1e-05 |
| duplication | Starting code – Multi-Agent | 0 | 28 | 1.67 | 3.9e-06 | 2.1e-05 |
| duplication | Single – Iterative | 8 | 13 | 0.00 | 0.119 | 0.119 |
| duplication | Single – Multi-Agent | 4 | 20 | 0.67 | 0.001 | 0.003 |
| duplication | Iterative – Multi-Agent | 6 | 19 | 0.33 | 0.009 | 0.018 |
| abstraction | Starting code – Single | 0 | 27 | 1.33 | 5.7e-06 | 2.8e-05 |
| abstraction | Starting code – Iterative | 0 | 28 | 1.33 | 3.9e-06 | 2.3e-05 |
| abstraction | Starting code – Multi-Agent | 1 | 26 | 1.33 | 6.8e-06 | 2.8e-05 |
| abstraction | Single – Iterative | 6 | 14 | 0.00 | 0.399 | 0.937 |
| abstraction | Single – Multi-Agent | 8 | 15 | 0.33 | 0.312 | 0.937 |
| abstraction | Iterative – Multi-Agent | 9 | 11 | 0.00 | 0.707 | 0.937 |
| error handling | Starting code – Single | 0 | 16 | 0.33 | 3.1e-05 | 1.5e-04 |
| error handling | Starting code – Iterative | 0 | 16 | 0.33 | 3.1e-05 | 1.5e-04 |
| error handling | Starting code – Multi-Agent | 0 | 20 | 0.33 | 1.9e-06 | 1.1e-05 |
| error handling | Single – Iterative | 3 | 6 | 0.00 | 0.152 | 0.208 |
| error handling | Single – Multi-Agent | 4 | 12 | 0.00 | 0.018 | 0.053 |
| error handling | Iterative – Multi-Agent | 4 | 13 | 0.00 | 0.104 | 0.208 |
| readability | Starting code – Single | 0 | 28 | 1.00 | 3.4e-06 | 2.1e-05 |
| readability | Starting code – Iterative | 1 | 27 | 1.00 | 4.2e-06 | 2.1e-05 |
| readability | Starting code – Multi-Agent | 0 | 27 | 1.00 | 5.7e-06 | 2.3e-05 |
| readability | Single – Iterative | 7 | 10 | 0.00 | 0.331 | 0.331 |
| readability | Single – Multi-Agent | 6 | 17 | 0.33 | 0.008 | 0.023 |
| readability | Iterative – Multi-Agent | 7 | 17 | 0.33 | 0.031 | 0.063 |
| mean of the five | Starting code – Single | 0 | 28 | 0.87 | 4.0e-06 | 2.0e-05 |
| mean of the five | Starting code – Iterative | 1 | 28 | 1.20 | 3.0e-06 | 1.8e-05 |
| mean of the five | Starting code – Multi-Agent | 0 | 28 | 1.27 | 4.0e-06 | 2.0e-05 |
| mean of the five | Single – Iterative | 9 | 18 | 0.13 | 0.112 | 0.112 |
| mean of the five | Single – Multi-Agent | 8 | 20 | 0.33 | 0.002 | 0.007 |
| mean of the five | Iterative – Multi-Agent | 8 | 20 | 0.40 | 0.017 | 0.035 |

## Requirement level (exploratory)

The same tests with the 87 requirements as blocks. Requirements of one module are not independent, so these p-values are exploratory and the module level is the main test.

| Score | Blocks | Friedman Q | p |
|---|---|---|---|
| responsibility | 87 | 150.37 | 2.2e-32 |
| duplication | 87 | 157.77 | 5.6e-34 |
| abstraction | 87 | 139.16 | 5.7e-30 |
| error handling | 87 | 62.58 | 1.6e-13 |
| readability | 87 | 139.19 | 5.6e-30 |
| mean of the five | 87 | 153.45 | 4.8e-33 |

Pairs (Wilcoxon signed-rank; Holm over the pairs of a score):

| Score | A – B | A higher | B higher | Median B − A | p | p Holm |
|---|---|---|---|---|---|---|
| responsibility | Starting code – Single | 0 | 64 | 1.00 | 1.1e-12 | 4.3e-12 |
| responsibility | Starting code – Iterative | 0 | 65 | 1.00 | 8.2e-13 | 4.1e-12 |
| responsibility | Starting code – Multi-Agent | 0 | 74 | 2.00 | 2.9e-14 | 1.7e-13 |
| responsibility | Single – Iterative | 16 | 24 | 0.00 | 0.386 | 0.386 |
| responsibility | Single – Multi-Agent | 7 | 45 | 1.00 | 1.1e-06 | 3.3e-06 |
| responsibility | Iterative – Multi-Agent | 11 | 44 | 1.00 | 2.5e-06 | 5.0e-06 |
| duplication | Starting code – Single | 0 | 67 | 1.00 | 1.6e-13 | 6.6e-13 |
| duplication | Starting code – Iterative | 0 | 74 | 1.00 | 1.2e-14 | 6.2e-14 |
| duplication | Starting code – Multi-Agent | 0 | 79 | 2.00 | 3.6e-15 | 2.2e-14 |
| duplication | Single – Iterative | 14 | 28 | 0.00 | 0.044 | 0.044 |
| duplication | Single – Multi-Agent | 12 | 48 | 1.00 | 4.2e-06 | 1.2e-05 |
| duplication | Iterative – Multi-Agent | 14 | 41 | 0.00 | 1.3e-04 | 2.6e-04 |
| abstraction | Starting code – Single | 0 | 69 | 1.00 | 1.1e-13 | 4.6e-13 |
| abstraction | Starting code – Iterative | 0 | 71 | 1.00 | 4.9e-14 | 2.7e-13 |
| abstraction | Starting code – Multi-Agent | 2 | 74 | 1.00 | 4.5e-14 | 2.7e-13 |
| abstraction | Single – Iterative | 11 | 20 | 0.00 | 0.088 | 0.265 |
| abstraction | Single – Multi-Agent | 20 | 32 | 0.00 | 0.116 | 0.265 |
| abstraction | Iterative – Multi-Agent | 24 | 28 | 0.00 | 0.729 | 0.729 |
| error handling | Starting code – Single | 0 | 25 | 0.00 | 9.7e-07 | 3.9e-06 |
| error handling | Starting code – Iterative | 0 | 28 | 0.00 | 4.2e-07 | 2.1e-06 |
| error handling | Starting code – Multi-Agent | 0 | 35 | 0.00 | 4.5e-08 | 2.7e-07 |
| error handling | Single – Iterative | 4 | 9 | 0.00 | 0.267 | 0.267 |
| error handling | Single – Multi-Agent | 4 | 19 | 0.00 | 0.002 | 0.005 |
| error handling | Iterative – Multi-Agent | 7 | 18 | 0.00 | 0.024 | 0.049 |
| readability | Starting code – Single | 0 | 66 | 1.00 | 2.5e-14 | 1.5e-13 |
| readability | Starting code – Iterative | 2 | 69 | 1.00 | 8.3e-14 | 4.2e-13 |
| readability | Starting code – Multi-Agent | 2 | 72 | 1.00 | 8.3e-14 | 4.2e-13 |
| readability | Single – Iterative | 11 | 16 | 0.00 | 0.343 | 0.343 |
| readability | Single – Multi-Agent | 11 | 32 | 0.00 | 5.4e-04 | 0.002 |
| readability | Iterative – Multi-Agent | 15 | 34 | 0.00 | 0.004 | 0.008 |
| mean of the five | Starting code – Single | 0 | 76 | 1.00 | 3.4e-14 | 1.4e-13 |
| mean of the five | Starting code – Iterative | 1 | 79 | 1.00 | 8.3e-15 | 4.1e-14 |
| mean of the five | Starting code – Multi-Agent | 1 | 80 | 1.40 | 6.4e-15 | 3.8e-14 |
| mean of the five | Single – Iterative | 20 | 39 | 0.00 | 0.032 | 0.032 |
| mean of the five | Single – Multi-Agent | 21 | 56 | 0.40 | 5.2e-06 | 1.6e-05 |
| mean of the five | Iterative – Multi-Agent | 24 | 54 | 0.20 | 4.7e-04 | 9.4e-04 |

## Consistency of the judge

Cohen's kappa between the judge's two rounds on the units scored twice (separate calls). This is the judge's self-consistency, not agreement between raters.

| Dimension | Units | Kappa | Quadratic kappa | Exact agreement |
|---|---|---|---|---|
| responsibility | 40 | 0.64 | 0.84 | 0.78 |
| duplication | 40 | 0.76 | 0.91 | 0.82 |
| abstraction | 40 | 0.73 | 0.89 | 0.82 |
| error handling | 40 | 0.95 | 0.96 | 0.97 |
| readability | 40 | 0.87 | 0.93 | 0.93 |
| all | 200 | 0.79 | 0.90 | 0.86 |

## Files

`unit_scores.csv` (unblinded scores), `versions.csv`, `levels.csv`, `modules.csv` (module means), `friedman.csv` and `pairwise.csv` (layer `module` and `requirement`), `consistency.csv`.
