# Mutation score of the starting code (Week 7)

Mutation testing on one module per complexity level ([`docs/testing.md`](../../../../docs/testing.md), "Mutation score"; modules recorded in #190), on the starting code `v0-ai-baseline-ct` (code `dataset/lms/generated`, tests of `main` with the characterization tests).

## Result in short

| Level | Module | Mutants | Killed | Survived | Timeout | Score | Score (timeouts killed) | Time |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| simple | 9 Search | 272 | 228 | 44 | 0 | **83.8 %** | 83.8 % | 48 min |
| medium | 10 Reports | 511 | 377 | 134 | 0 | **73.8 %** | 73.8 % | 41 min |
| complex | 6 Reservations | 864 | 621 | 182 | 61 | **71.9 %** | 78.9 % | not measured (about 4–5 h, see below) |
| *(complex, not used)* | *5 Loans* | *955* | *685* | *225* | *45* | *71.7 %* | *76.4 %* | *9 h 0 min* |

- **Both complex modules are too slow.** Loans took 9 hours (0.03 mutants per second), so its backup 6 Reservations was tried (#190: "if Loans takes too long"); Reservations was hardly faster (0.015–0.03 mutants per second). For every mutant mutmut runs each test that reaches the changed function, and the complex modules are reached by most tests. Measuring a complex module after every main run is not possible; **a decision is needed** (below).
- **Reservations: time not measured.** The computer went to sleep for about 4 hours during the run; mutmut went on after waking up, so `seconds` includes the sleep. Before and after the sleep it ran at 0.015–0.03 mutants per second (the run took 8 h 10 min with the sleep, so roughly 4–5 hours without it). Some of its 61 timeouts may come from the sleep (mutants that were running when it started), so its score is given both without and with timeouts.
- No mutant ended as "no tests", "suspicious" or "segfault" in any module, so every mutant was checked.
- Most of the time of Search and Reports is preparation, not mutants: mutmut runs the whole suite twice first (once to record which test reaches which function, once without mutants). The mutants themselves took about 5 min (Search) and 2 min (Reports). This preparation does not depend on the module, so each module costs at least about 40 minutes.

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
| Reservations | `create_reservation` | 73 |
| Reservations | `fulfil_for_loan` | 21 |
| Reservations | `cancel_reservation`, `_emit` | 15 each |
| Reservations | `cancel_for_deactivation` | 13 |
| Reservations | `get_reservation_or_404` | 10 |
| Reservations | `release_copy`, `queue_position`, `process_expired`, `make_ready` | 5 each |

The monthly summary report is the weakest place: 90 of its mutants survive, so the tests check little of its numbers. In Reservations most survivors are in `create_reservation` (73). In Search most survivors change the ranking of the results (`_token_score`, the order in `search_books`), which the tests check only in part.

## Decision needed: the complex level

Options (team decision, docs/testing.md is updated afterwards):

1. **Fewer measurements:** the complex module (Reservations) only on the starting code and on the last valid run of each approach (about 4–9 hours each, on a computer without experiments, overnight).
2. **Fewer tests:** for the complex module only the feedback tests (about half the suite), so about half the time; the score is then not comparable with Search and Reports.
3. **Leave the complex level out** of the mutation score and record it as a deviation; Search and Reports are measured on every valid run (about 45 minutes each).

## Method

- mutmut 3.8.1 in the Docker image (`refactoring-env`, Python 3.14), 8 parallel children, on a computer that was not running an experiment.
- Mutated: only `lms/<module>/` (`only_mutate`); the rest of `lms/` and `web/` are copied unchanged.
- Tests: `dataset/lms/tests/feedback` and `heldout`, both sets together, with two exceptions:
  - the UI tests (`test_ui_*.py`) are left out: they drive a browser against a server thread, are slow and have random timing, so a mutant could be "killed" by chance (the same reason they are not in the stopper, `results/check/week7/module-tests.md`);
  - T-INV-20-a is left out: it already fails on the starting code (held-out 794/795), and mutmut only starts when the suite passes.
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
