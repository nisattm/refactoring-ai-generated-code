# Week 7 results: the three approaches in module mode

Summary of the Week 7 comparison of Single, Iterative and Multi-Agent refactoring of the generated LMS (`v0-ai-baseline`, 29 modules, module by module). Written by hand; every number is taken from the report linked in its section, where the details, the method and the way to reproduce it are.

**Design (ADR 006, addendum of 8 December 2026).** Each approach is represented by **one run**, its first valid main run: Single **sm02**, Iterative **im01**, Multi-Agent **mm03**. Single's other valid main runs (sm03–sm05) show how much a repeated run varies; for Iterative and Multi-Agent this is unknown. With one run per approach there is **no statistical test between the approaches on the run level**: the comparison is descriptive, and tests over the 29 modules are exploratory (modules depend on each other and are refactored in one run).

## Results at a glance

| | Starting code | Single **sm02** | Iterative **im01** | Multi-Agent **mm03** | Single range (sm02–sm05) |
|---|---|---|---|---|---|
| Outcome | — | success | success | success | 3 of 4 successful |
| Confirmed test regressions | — | 0 | 0 | 0 | 0–1 (sm05) |
| Mean CC | 3.0129 | −9.7 % | −10.8 % | **−20.8 %** | |
| Mean cognitive complexity | 2.1321 | −15.9 % | −18.8 % | **−33.3 %** | |
| Weighted MI | 38.2452 | +5.7 % | +5.2 % | **+8.4 %** | |
| Duplication | 2.95 % | −48.1 % | −44.4 % | **−55.2 %** | |
| Smell count | 360 | **−5.6 %** | −5.3 % | −1.7 % | −2.2 … −9.7 % |
| Rubric, mean of five (LLM judge, 1–5) | 2.87 | 3.80 | 3.89 | **4.16** | (sm02 only) |
| Mutation score Search / Reports / Reservations | 83.8 / 73.8 / 75.1 % | 81.9 / 74.7 / 76.9 % | 85.3 / 77.6 / 75.9 % | 85.9 / 77.2 / 76.7 % | Search 81.9–86.3, Reports 74.1–74.7 % (sm02–sm04) |
| Cost (USD, list price) | — | **12.60** | 15.43 | 33.16 | 12.60–13.04 |
| Claude time: wall time of the calls (min) | — | 45.5 | 56.8 | 542.1 | 44.3–46.4 |
| Model time: API time reported by Claude Code (min) | — | 43.5 | 52.4 | 142.9 | |
| Run time, start to end (h) | — | 4.6 | 17.9 | 19.4 | 4.6–5.1 |

Bold: the best value of the three runs. Percentages are changes of the final code against the starting code ([`single-piece-vs-modules.md`](single-piece-vs-modules.md)); the Single range of the smell count, the cost and the times is from [`stats/report.md`](stats/report.md), the model time from [`../../experiments/maliyet-karsilastirmasi.md`](../../experiments/maliyet-karsilastirmasi.md). Mutation was not measured on sm05.

**In short.**
1. All three runs refactored all 29 modules without a test regression and without an API change.
2. **Multi-Agent improved the code most** on complexity, maintainability, duplication and the design rubric, and **cost the most**: 2.6 times Single in money, about 12 times in Claude time (wall time of the calls, including the subagents) and 3.3 times in model time.
3. **Single and Iterative are close.** On no metric is the difference between them clear; Iterative cost 22 % more.
4. **Smells are the exception:** Multi-Agent removed the fewest (−6 against −20 and −19), because splitting long functions adds long parameter lists (S03; ADR 006, threat 4).
5. Mutation scores and the resource use of the workloads hardly change: the refactoring kept the strength of the tests and the speed of the code. The one clear change is Multi-Agent's W3 at the largest size, which needs about 7 % more CPU time.

## 1. Code metrics

Source: [`stats/report.md`](stats/report.md) (`scripts/stats.py`).

| Change (final − start) | Single sm02 (range sm02–sm05) | Iterative im01 | Multi-Agent mm03 |
|---|---|---|---|
| Mean CC | −0.2917 (−0.3425 … −0.2653) | −0.3252 | −0.6258 |
| Mean cognitive complexity | −0.3394 (−0.4074 … −0.3094) | −0.4006 | −0.7099 |
| Weighted MI | +2.172 (+1.6426 … +2.3256) | +1.9899 | +3.2206 |
| Duplication (percentage points) | −1.4195 (−1.4195 … −1.1265) | −1.3121 | −1.6306 |
| Smell count | −20 (−35 … −8) | −19 | −6 |

- **Against Single's range:** Multi-Agent lies outside it, on the better side, for CC, cognitive complexity, MI and duplication, and on the worse side for smells. Iterative lies inside the range for every metric.
- **Module by module (exploratory; 29 modules, Friedman, then Wilcoxon with Holm):**
  - CC (p = 4.8e-09) and cognitive complexity (p = 1.3e-08) differ between the approaches. Multi-Agent improved CC more than Single in 28 of 29 modules (p Holm 9.0e-06) and more than Iterative in 28 of 29 (9.0e-06).
  - Single and Iterative do not differ (p Holm 0.45 for CC).
  - Duplication: Friedman p = 0.032, but no pair is clear after Holm (0.065, 0.088).
  - MI (p = 0.52) and smells (p = 0.14): no difference.
- **By complexity level:** the lead of Multi-Agent in CC is largest on the complex level (−0.90 against −0.48 Single and −0.51 Iterative, module means). The simple level has two modules and is descriptive only.

## 2. Functional correctness

Source: [`functional/report.md`](functional/report.md) (`scripts/functional.py`).

- sm02, im01 and mm03: feedback 905 → 905 and held-out 794 → 794 passing cases. **No regression and no API change.** T-INV-20-a already fails on the starting code and is not counted.
- **By case type**, the three runs of the analysis pass exactly what the starting code passes: Normal 897 of 898, Boundary 264, Error 469, Scenario 11, Characterization 58.
- **One regression in all six main runs:** Single **sm05** fails the held-out case **T-ILL-25-b** (module 18, type Error, confirmed in both repetitions). Cause: the refactoring imported a new helper under the name of an existing function (`invalid_status`), so one error path raises a `TypeError` instead of `409 INVALID_COPY_STATUS`. The stopper could not see it, because only a held-out case reaches that path ([`single-week7.md`](single-week7.md), [`../../experiments/single-sm05-basarisizlik.md`](../../experiments/single-sm05-basarisizlik.md)). sm05 is therefore `failed`, but it is not a run of the analysis.

## 3. Mutation score

Source: [`../../check/week7/mutation/README.md`](../../check/week7/mutation/README.md) (mutmut, one module per complexity level).

| Module (level) | Starting code | Single sm02 | Iterative im01 | Multi-Agent mm03 | Single range |
|---|---:|---:|---:|---:|---:|
| Search (simple) | 83.8 % | 81.9 % | 85.3 % | 85.9 % | 81.9–86.3 % |
| Reports (medium) | 73.8 % | 74.7 % | 77.6 % | 77.2 % | 74.1–74.7 % |
| Reservations (complex) | 75.1 % | 76.9 % | 75.9 % | 76.7 % | sm02 only |

- All three approaches stay within a few points of the starting code; the differences are described, not tested.
- Iterative and Multi-Agent are above the starting code in Search and Reports. sm02 is the lowest Single run in Search; the Single range there (81.9–86.3 %) covers the other two approaches.
- The weakest place of the tests does not move: the monthly summary report (90 surviving mutants on the starting code) and `create_reservation`, whose survivors move into the smaller functions it was split into.

## 4. Design and logic rubric (LLM-judge scores)

Source: [`rubric/rubric-week7.md`](rubric/rubric-week7.md) (`scripts/rubric.py analyze`). **These are scores of one LLM judge (Claude Opus 5.5), not human scores**: the human raters were dropped (ADR 006, addendum of 9 December), and the judge is from the family of the model that wrote the code (threats 10 and 11). 348 units: 87 requirements × 4 versions, five dimensions scored 1–5.

| Version | Responsibility | Duplication | Abstraction | Error handling | Readability | Mean of five |
|---|---|---|---|---|---|---|
| Starting code | 2.67 | 2.49 | 2.52 | 3.60 | 3.07 | 2.87 |
| Single sm02 | 3.84 | 3.57 | 3.72 | 3.90 | 3.95 | 3.80 |
| Iterative im01 | 3.91 | 3.74 | 3.84 | 3.95 | 4.01 | 3.89 |
| Multi-Agent mm03 | 4.44 | 4.15 | 3.87 | 4.09 | 4.26 | 4.16 |

- **Main test (29 modules as blocks, mean of five):**
  - Every approach scores above the starting code (p Holm ≤ 2.0e-05).
  - Multi-Agent scores above Single (p Holm 0.007) and above Iterative (0.038).
  - Single and Iterative do not differ clearly (0.109).
- **By dimension (module level, p Holm < 0.05):**
  - Multi-Agent scores above both other approaches in responsibility and duplication.
  - It scores above Single, but not clearly above Iterative, in readability and error handling.
  - In abstraction the three approaches do not differ.
- **Self-consistency of the judge:** 40 units were scored twice in separate calls. Kappa 0.79, quadratic 0.90, exact agreement 87 % (200 scores); responsibility is the least stable dimension (0.64).
- The rubric ranks the approaches in the same order as the complexity metrics of section 1.

## 5. Resource use (W1–W3)

Source: `results/resources/<run>/summary.csv` (#232, measured again in #238, #240 and #241). All four versions were measured on the same computer (i7-13650HX, Python 3.14.10, Docker) under the same clean conditions: on mains power, best-performance mode, no other container (12–13 December). Values are medians of 10 repetitions; the table gives the change against the starting code at the largest size (100,000).

| Workload (size 100,000) | Starting code | Single sm02 | Iterative im01 | Multi-Agent mm03 |
|---|---:|---:|---:|---:|
| W1 search, time | 9.95 s | −1.4 % | −2.6 % | −0.1 % |
| W2 reports, time | 0.960 s | +0.4 % | −0.5 % | −0.3 % |
| W3 loans and returns, time | 21.51 s | +0.1 % | −0.7 % | +5.2 % |
| W3 loans and returns, CPU time | 16.03 s | +1.2 % | 0.0 % | +6.7 % |
| Peak RSS (W1 / W2 / W3) | 313 / 312 / 329 MB | ≤ ±0.1 % | ≤ ±0.1 % | +0.2–0.3 % |
| Python heap peak, W1 | 3.63 MB | +2.2 % | +2.2 % | +5.8 % |

- The refactoring did not change the speed or the memory of the workloads in a way that matters. The largest changes are Multi-Agent's:
  - W3 at size 100,000 needs about 7 % more CPU time. Its first measurement showed the same (+8.7 %), so it is a property of the code, not of the computer. A profile and the SQL times did not show a single function or query that causes it; the cause is not known.
  - Its W1 heap peak is 5.8 % higher (about 0.2 MB).
- At sizes 100 and 10,000 all three versions are within ±5 % of the starting code in time. The one exception is sm02's W2 at 10,000 (+9.7 %), a time of about 0.2 s that varied between repetitions.
- **The first measurements were repeated.** In the first round, the wall time of sm02 and im01 in W3 at size 100 varied strongly between repetitions while the CPU time stayed at 17–18 s, and at size 100 the starting code looked 15–30 % slower than all three refactored versions. Both came from the computer, not the code. All four versions were therefore measured again under clean conditions; the table uses only the new measurements.

## 6. Cost and time

Sources: [`../../experiments/maliyet-karsilastirmasi.md`](../../experiments/maliyet-karsilastirmasi.md) (`metrics/cost-log.csv`), [`cost-week7.md`](cost-week7.md), [`multiagent-week7.md`](multiagent-week7.md), [`../../experiments/iterative/im01/tur-analizi.md`](../../experiments/iterative/im01/tur-analizi.md). USD is the API list price of the tokens used. The runs used subscriptions, so no money was paid per token.

| | Single sm02 | Iterative im01 | Multi-Agent mm03 |
|---|---:|---:|---:|
| Claude calls | 29 | 58 | 32 (2 invalid) |
| Total input (M tokens) | 22.74 | 27.78 | 44.15 |
| Output (thousand tokens) | 399 | 512 | 1,413 |
| Cost (USD) | 12.60 | 15.43 (1.22×) | 33.16 (2.63×) |
| Claude time: wall time of the calls (min) | 45.5 | 56.8 (1.25×) | 542.1 (11.9×) |
| Model time: API time reported by Claude Code (min) | 43.5 | 52.4 (1.20×) | 142.9 (3.29×) |

- **Two measures of time.** Claude time is the wall time of the Claude calls; for Multi-Agent it includes the time the orchestrator waits for its subagents. Model time is the API time that Claude Code reports. In Iterative both calls of a module run in one session, and Claude Code reports this time summed over the session, so the total is taken from the last call of each session (#239).
- **Single is stable:** its four runs differ by 3.5 % in cost (12.60–13.04 USD), far less than the gap to the other two approaches.
- **Iterative:** every module ended after two calls with `REFACTORING_DONE`; the limit of three rounds was never reached. Almost all of the improvement comes from the first round, and the second adds about 12 % to the CC and cognitive improvement.
- **Multi-Agent:**
  - Most of the extra cost is output and thinking (3.5× and 6.3× Single) from 69 subagents.
  - The Analyzer took 23 % of the cost, and 4.05 USD was lost in two calls cut by the usage limit.
  - The Reviewer sent 4 of 29 modules back.
  - Reaching one valid run took 4 module-mode runs and 99.93 USD. All 41 failed attempts before mm03 failed on "API changed" with 0 failing tests, until the OpenAPI rule was added to the prompts (M-f).
- **Measurement takes longer than refactoring:** a Single run took about 4.6 h, of which Claude worked about 45 min; the rest is module tests and metric measurements.

## 7. Limits of these results

- **One run per approach** (ADR 006, addendum of 8 December). The run-to-run spread is measured only for Single. For Iterative and Multi-Agent a single run may be a lucky or an unlucky one.
- **One project and one model** (generated LMS; Claude Sonnet 5.5 writes the code).
- **Module-level tests are exploratory**: the 29 modules are not independent observations.
- **Prompts changed after results were seen** (M-e, M-f; ADR 006, threat 5). The runs of the analysis all use the same final prompts.
- **Different computers and accounts**: Single ran on exp-1, Iterative on exp-2 and Multi-Agent on nisa-max (ADR 006, threat 8). W1–W3 and mutation were measured afterwards on one computer each.
- **The rubric rests on one LLM judge** of the same family as the code's author, without human scores (threats 10, 11).
- **Mutation covers three modules**, one per level. Reservations was measured only on the starting code and the runs of the analysis.

## Reports of Week 7

| Topic | Report |
|---|---|
| Statistics of the code metrics | [`stats/report.md`](stats/report.md) |
| Functional correctness | [`functional/report.md`](functional/report.md) |
| Mutation score | [`../../check/week7/mutation/README.md`](../../check/week7/mutation/README.md) |
| Design and logic rubric | [`rubric/rubric-week7.md`](rubric/rubric-week7.md), records in [`../../rubric/`](../../rubric/README.md) |
| Resource use W1–W3 | `results/resources/<run>/summary.csv` |
| Cost and time | [`../../experiments/maliyet-karsilastirmasi.md`](../../experiments/maliyet-karsilastirmasi.md), [`cost-week7.md`](cost-week7.md) |
| Single-piece vs module runs | [`single-piece-vs-modules.md`](single-piece-vs-modules.md) |
| Failures: Single, Multi-Agent, Iterative | [`single-week7.md`](single-week7.md), [`multiagent-week7.md`](multiagent-week7.md), [`../../experiments/iterative/im01/tur-analizi.md`](../../experiments/iterative/im01/tur-analizi.md) |
| Run tracking | [`../../experiments/kosu-takip.md`](../../experiments/kosu-takip.md) |
