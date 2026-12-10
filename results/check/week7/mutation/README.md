# Mutation score (Week 7)

Mutation testing on one module per complexity level ([`docs/testing.md`](../../../../docs/testing.md), "Mutation score"; modules recorded in #190), on the starting code `v0-ai-baseline-ct` (code `dataset/lms/generated`, tests of `main` with the characterization tests).

## Result in short

| Level | Module | Mutants | Killed | Survived | Timeout | Score | Score (timeouts killed) | Time |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| simple | 9 Search | 272 | 228 | 44 | 0 | **83.8 %** | 83.8 % | 48 min |
| medium | 10 Reports | 511 | 377 | 134 | 0 | **73.8 %** | 73.8 % | 41 min |
| complex | 6 Reservations (reference, repeated) | 864 | 649 | 215 | 0 | **75.1 %** | 75.1 % | 3 h 35 min |
| *(complex, first measurement)* | *6 Reservations* | *864* | *621* | *182* | *61* | *71.9 %* | *78.9 %* | *not measured (sleep)* |
| *(complex, not used)* | *5 Loans* | *955* | *685* | *225* | *45* | *71.7 %* | *76.4 %* | *9 h 0 min* |

- **Both complex modules are too slow.** Loans took 9 hours (0.03 mutants per second), so its backup 6 Reservations was tried (#190: "if Loans takes too long"); Reservations was hardly faster (0.015–0.03 mutants per second). For every mutant mutmut runs each test that reaches the changed function, and the complex modules are reached by most tests. Measuring a complex module after every main run is not possible; decision of 7 December: see "Schedule" below.
- **Reservations, repeated (reference).** Repeated without sleep on 7 December (decision of 7 December): 75.1 %, **no timeouts**, 3 h 35 min. So the 61 timeouts of the first measurement all came from the sleep; 33 of those mutants survive in the repetition, which is why its score is lower than the first one counted with timeouts. All other 803 mutants have the same status in both measurements. The repeated value is the reference (`reservations-ref/`); the first measurement stays in `reservations/` for information.
- **Reservations, first measurement: time not measured.** The computer went to sleep for about 4 hours during the run; mutmut went on after waking up, so `seconds` includes the sleep. Before and after the sleep it ran at 0.015–0.03 mutants per second (the run took 8 h 10 min with the sleep, so roughly 4–5 hours without it). Some of its 61 timeouts may come from the sleep (mutants that were running when it started), so its score is given both without and with timeouts.
- No mutant ended as "no tests", "suspicious" or "segfault" in any module, so every mutant was checked.
- Most of the time of Search and Reports is preparation, not mutants: mutmut runs the whole suite twice first (once to record which test reaches which function, once without mutants). The mutants themselves took about 5 min (Search) and 2 min (Reports). This preparation does not depend on the module, so each module costs at least about 40 minutes.

## Result table (analysis runs)

One analysis run per approach (decision of 8 December); "Single range" is the minimum–maximum over the Single main runs that were measured (Search and Reports: sm02–sm04; Reservations: sm02 only). Score = killed / total; mutants in brackets.

| Module (level) | Starting code | Single **sm02** | Iterative **im01** | Multi-Agent **mm03** | Single range |
| --- | ---: | ---: | ---: | ---: | ---: |
| Search (simple) | 83.8 % (272) | 81.9 % (320) | 85.3 % (299) | 85.9 % (298) | 81.9–86.3 % |
| Reports (medium) | 73.8 % (511) | 74.7 % (530) | 77.6 % (575) | 77.2 % (662) | 74.1–74.7 % |
| Reservations (complex) | 75.1 % (864) | 76.9 % (941) | 75.9 % (875) | 76.7 % (939) | — (sm02 only) |

- All three approaches stay close to the starting code; the differences are a few points and are described, not tested (decision of 7 December). Iterative and Multi-Agent are above the starting code in Search and Reports; Single sm02 is above it in Reports and below it in Search, where it is the lowest of the Single runs (81.9–86.3 %).
- **Reservations on the analysis runs** (9–10 December, one after another, no sleep): no timeouts, "no tests", "suspicious" or "segfault"; 4 h 10 min (sm02), 4 h 28 min (im01), 4 h 24 min (mm03). The refactored code splits `create_reservation` into smaller functions, so its survivors move there: most survivors are in `_check_book` (sm02, 32), `_check_creation_rules` (im01, 70) and `_check_can_reserve` (mm03, 57); `fulfil_for_loan` keeps 23 survivors in all three runs, as in the starting code.

## Where the tests are weak (survived mutants per function)

| Module | Function | Survived |
| --- | --- | ---: |
| Search | `search_books` | 28 |
| Search | `_token_score` | 8 |
| Search | `_token_match` | 5 |
| Search | `_loan_counts` | 3 |
| Reports | `monthly_summary` | 90 |
| Reports | `most_borrowed` | 13 |
| Reports | `overdue_items` | 11 |
| Reports | `overdue_total`, `inventory` | 6 each |
| Reports | `_csv_value`, `_bounds`, `month_range` | 3, 2, 1 |
| Reservations | `create_reservation` | 101 |
| Reservations | `fulfil_for_loan` | 23 |
| Reservations | `cancel_reservation`, `_emit` | 15 each |
| Reservations | `cancel_for_deactivation` | 13 |
| Reservations | `get_reservation_or_404` | 10 |
| Reservations | `release_copy`, `queue_position`, `process_expired`, `make_ready` | 5 each |

The monthly summary report is the weakest place: 90 of its mutants survive, so the tests check little of its numbers. In Reservations (reference measurement) most survivors are in `create_reservation` (101). In Search most survivors change the ranking of the results (`_token_score`, the order in `search_books`), which the tests check only in part.

## Schedule

- **7 December** (#208): Search and Reports on every valid main run; Reservations on the starting code and on the 5th valid main run of each approach; the complex level descriptively, without statistical tests.
- **8 December** (one analysis run per approach; [`docs/testing.md`](../../../../docs/testing.md)): the analysis runs are Single **sm02**, Iterative **im01** and Multi-Agent **mm03**. On these three, all three modules are measured (Search, Reports, Reservations). sm03–sm05 are measured for Search and Reports only, as the run-to-run range of Single, when time allows. Comparisons between the approaches are descriptive.

## Runs

Final tag of each run (`exp/<approach>/<run>/final`), measured with `scripts/mutation/run_mutation.sh` and the tests of `main`. Files: `runs/<run>/<module>/` (`code` in `info.txt` is the folder the final tag was extracted to).

| Run | Approach | Search | Reports | Reservations | Note |
| --- | --- | ---: | ---: | ---: | --- |
| *starting code* | — | *83.8 % (272)* | *73.8 % (511)* | *75.1 % (864)* | reference |
| sm01b | Single | 85.4 % (281) | 76.2 % (554) | — | Not one of the five main runs (prompts before M-e/M-f, ADR 006); measured for information. Search time includes a sleep of the computer. |
| sm02 | Single | 81.9 % (320) | 74.7 % (530) | 76.9 % (941) | **Analysis run** (main run, repetition 1) |
| sm03 | Single | 84.6 % (298) | 74.1 % (533) | — | Main run, repetition 2 (Single range) |
| sm04 | Single | 86.3 % (292) | 74.4 % (538) | — | Main run, repetition 3 (Single range) |
| im01 | Iterative | 85.3 % (299) | 77.6 % (575) | 75.9 % (875) | **Analysis run** |
| mm03 | Multi-Agent | 85.9 % (298) | 77.2 % (662) | 76.7 % (939) | **Analysis run** |

Numbers in brackets: mutants. No timeouts, "no tests", "suspicious" or "segfault" in any of these runs. A run's code has a different number of mutants than the starting code, because the refactoring changes the functions.

Still to measure (optional, when time allows): sm05 (Search and Reports, for the Single range; its first try stopped at once because its confirmed regression T-ILL-25-b fails on its code, so it is measured with that test left out). sm01b is not used in the analysis (ADR 006 threat 5; left out by `stats.NOT_MAIN_RUNS`).

## Method

- mutmut 3.8.1 in the Docker image (`refactoring-env`, Python 3.14), 8 parallel children, on a computer that was not running an experiment.
- Mutated: only `lms/<module>/` (`only_mutate`); the rest of `lms/` and `web/` are copied unchanged.
- Tests: `dataset/lms/tests/feedback` and `heldout`, both sets together, with two exceptions:
  - the UI tests (`test_ui_*.py`) are left out: they drive a browser against a server thread, are slow and have random timing, so a mutant could be "killed" by chance (the same reason they are not in the stopper, `results/check/week7/module-tests.md`);
  - T-INV-20-a is left out: it already fails on the starting code (held-out 794/795), and mutmut only starts when the suite passes.
  - For a run with a confirmed regression (`final/failing.txt`), that test is also left out (4th argument of the script, recorded as `left_out` in `info.txt`): it fails on the run's code, so mutmut would not start. The regression itself is counted in the functional correctness summary (`results/analysis/week7/functional/`).
- Score = killed / total. "Score (timeouts killed)" also counts timeouts as killed, as some tools do. Timeout limit: mutmut's default.

## Files

`<module>/info.txt` (settings and seconds), `mutmut-cicd-stats.json` (counts), `results.txt` (status of every mutant), `summary.json` (counts and scores). The progress log of mutmut (`run.log`) is not kept: it is only spinner output.

The results of the four modules come from the trial script that became `scripts/mutation/run_mutation.sh` (same mutmut settings).

## Reproduce

On a computer that is not running an experiment (about 40–60 minutes per module):

```
docker run --rm --network none -v "$PWD:/work" -w /work -e PYTHONDONTWRITEBYTECODE=1 refactoring-env \
  sh scripts/mutation/run_mutation.sh reservations
```

For a run: check out the final tag of the run into a folder and pass it as the second argument (code folder), with an output folder as the third.
