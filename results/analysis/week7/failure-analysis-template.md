# Failure analysis template (Week 7, module by module)

One table per module mode run, one row per **failed stopper attempt** (decision K2), for the modules that needed a retry or were skipped. The table is generated from the run's records; only **Comment** is filled by hand.

```bash
python scripts/module_failures.py results/experiments/<approach>/<run-id> \
  --out results/analysis/week7/failures-<run-id>.md
```

It runs on any computer that has the run folder. Generating the file again replaces the comments, so add them after the last generation.

| Column | Content | Source |
| --- | --- | --- |
| Module | Number and name | `run.json` `modules` |
| Attempt | Which attempt failed, of how many | `rounds[].attempt`, `modules[].attempts` |
| Module result | `passed after a retry` or `skipped` (left unchanged after 3 attempts) | `modules[].result` |
| Error type | `test regression`, `API change`, `code does not load`, `metric not measurable`, `test timeout` (more than one is possible) | `rounds[].facts` |
| Failing tests | Number of regressions and the first 5 case IDs | `rounds[].facts.regression_cases` |
| Error message | First lines of the failing tests with their messages (W2 text of the confirmed regressions), else the measurement problems; `—` if the attempt failed without either | `modules/mNN/aK/feedback.txt`, written by the stopper |
| API change | `none`, the kind of the change, or `does not load` | `rounds[].facts` |
| Worsened metrics | Primary metrics worse than in the code the module **started from** (last module that passed, else the starting code), with the thresholds of `compare.py`. The `before` values in `run.json` are always those of the starting code | `rounds[].facts.primary` |
| Diff lines | Size of the attempt's diff (`modules/mNN/aK/diff.patch`). Not a measure of the change: on a Windows computer the code has CRLF line endings, so a file written again with LF shows as changed in every line | `rounds[].diff_lines` |
| Multi-Agent: returns / Reviewer / reads outside | Returns to the Refactoring subagent, the Reviewer's verdicts, reads outside the module; `—` for the other approaches | `module_calls[]` |
| Comment | One or two sentences: the likely cause, marked as an interpretation if it is not verified | by hand |

Modules that got no call (Multi-Agent: the Analyzer wrote NONE, or no section for the module) are not failures. Their number is in the header of the table and in the comparison table (`scripts/compare_modes.py`).
