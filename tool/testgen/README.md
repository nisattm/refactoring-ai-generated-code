# Test generation (Week 8)

Automatic characterization tests for the refactoring tool (plan of 9 December, Şevval's part): Pynguin first, Claude for what Pynguin does not cover.

## Stage 0: does Pynguin work?

Pynguin supports Python 3.10 (3.11–3.14 experimental), so it runs in its own image, not in `refactoring-env` (Python 3.14).

Build once (needs internet):

```
docker build -t refactoring-pynguin tool/testgen
```

Generate tests for a module, without network, read-only code, 60 s search:

```
sh tool/testgen/run_pynguin.sh tool/testgen/samples inventory .work/testgen/inventory 60
```

The output folder gets the generated tests (`test_<module>.py`), Pynguin's log (`pynguin.log`, `pynguin.out`), `info.txt` (exit codes and seconds) and `stable/` (see below).

`samples/inventory.py` is a small standard-library module for the first try; İlay's trial code (300 and 500 lines) comes next.

Only the generation runs in `refactoring-pynguin`. The generated tests are checked and measured in `refactoring-env` (Python 3.14, the Python of the tool and of the refactored code; `TEST_IMAGE=...` to change it), with coverage.py.

## Stable tests (`stabilize.py`)

The generated tests are only used by the stopper after `stabilize.py` (called by `run_pynguin.sh`):

1. Assertions on internal details are removed, because a refactoring may change them without changing the behaviour: the qualified type name (`__module__`, `__qualname__`), private attributes (`x._name`) and attributes read on a class (`module_0.Item.quantity`).
2. The tests are run twice on the original code; a test that fails in either run is dropped (unstable, or wrong on the original).
3. The kept tests are run once more with coverage.

Result in `stable/`: `test_<module>.py` and `summary.json` (tests generated and kept, dropped tests, assertions kept and removed by reason, line coverage).

## Pynguin + Claude (`generate.sh`)

The full test generation for one module (tasks 2 and 4):

1. Pynguin and `stabilize.py` (as above).
2. `claude_tests.py` lists the public functions that still have uncovered lines after Pynguin's stable tests, and writes the prompt. If Pynguin produced no tests, every public function is listed (**plan B**, `"plan": "claude-only"` in the summary).
3. Claude (`refactoring-env`, Sonnet 5.5, tools Read and Write only, no shell) writes `test_<module>_claude.py` for those functions. This call is separate from the refactoring and never sees it. Claude cannot run the code, so a wrong expected value is possible; such tests fail on the original code and are dropped by step 4.
4. `stabilize.py` on Claude's tests.
5. The stable tests of both are run together for the combined coverage.

```
sh tool/testgen/generate.sh tool/testgen/samples inventory .work/testgen/inventory-full 60
```

Needs the token file `.env` ([`docs/environment.md`](../../docs/environment.md), 4a; `ENV_FILE=...` for another path). Claude's container has network for the model calls only; the tests always run without network. Output: `stable/` (Pynguin), `claude/` (targets, prompt, answer, `stable/`), `summary.json` (plan, tests kept per source, combined line coverage, seconds).

Tests of the scripts:

```
docker run --rm --network none -v "$PWD/tool/testgen:/tool:ro" -w /tmp refactoring-pynguin python -m pytest /tool/tests -q -p no:cacheprovider
```

### Speed, Claude calls and `summary.json` (13 December)

- Pynguin writes its assertions with `--assertion-generation SIMPLE` (`ASSERTIONS=...` to change): the default mutation analysis cost about 40 s more on İlay's 300 and 500 line files.
- The functions left for Claude are split into batches of at most `BATCH` (default 5); one Claude call per batch, in parallel, each with `CLAUDE_TIMEOUT` seconds (default 150). Claude is asked for at most `MAX_TESTS` tests per function (default 4): without a limit it wrote about 9 per function on `gradebook.py`, and the output tokens set the time and the cost of a call. The batch files are joined into `test_<module>_claude.py` (the name the engine reads); the prompt asks each batch for its own name prefix, so names do not clash. A batch file that does not parse, or whose imports fail, is left out of the join (`claude/merge.json`, `summary.json` → `claude.broken_batches`); before 15 December one such batch lost the Claude tests of every batch of the module.
- At most `CLAUDE_MAX` Claude calls run at once over the **whole job** (default 3, Işıl): `generate_many.sh` gives all modules one set of slots.
- `summary.json` starts with the fields of `docs/tool-api.md` 3.3 (`status`, `plan`, `kept`, `dropped`, `line_coverage`, `coverage_warning`, `seconds`); `coverage_warning` is true below `COVERAGE_WARNING` % line coverage (default 60). `claude.calls` gives every call's seconds, exit code, tokens and USD, `claude.usd` their sum. The file is written at once at the end (the engine waits for it to parse). If `generate.sh` stops early (or is stopped), it still writes a `summary.json` with `"status": "failed"` and an `error` text, so the engine does not wait for it.

### Robustness (review of #260, 15 December)

- **Stopping.** Every container carries the labels `testgen.job` and `testgen.module`. `TESTGEN_JOB` from the environment names the job (the engine gives its job id and removes the containers itself on a cancel, also on Windows where the script gets no signal); otherwise `tg-<pid>-<time>`. On SIGTERM (the engine) or Ctrl+C, `generate.sh` stops its background steps, removes its containers with `docker rm -f` and frees its Claude slots at once; the long steps run in the background so the stop does not wait for them. `generate_many.sh` starts no new module, writes a stop file the running modules check between their steps, and removes every container of the job. Exit code 143 (SIGTERM) or 130 (Ctrl+C); the failed `summary.json` says `"error": "stopped (signal) after N s"`.
- **Cost of a call that did not finish.** `claude.calls[].usd_complete` is false when Claude Code gave no cost (time limit, stop); `claude.usd_complete` is false if any started call is missing its cost, so `claude.usd` is then a lower bound. Costs are rounded to 4 decimals.
- **Waiting for a slot** is limited to `SLOT_WAIT_MAX` seconds (default 600); then the batch is given up (`"exit": "slot_timeout"`).
- The scripts print their usage line when arguments are missing.

## Several modules at once (`generate_many.sh`)

For a zip or a folder with several modules (task 5): `generate.sh` runs for each module in its own process, at most `PARALLEL` at once (default 3).

```
sh tool/testgen/generate_many.sh tool/testgen/samples auto .work/testgen/samples 60
```

The second argument is a comma-separated list of modules (`pricing,orders`) or `auto` (every top-level `.py` file except tests and `__init__.py`). In the tool the list will be the modules chosen on the evaluation screen. Output: one folder per module and `summary.json` with every module's summary and the wall-clock seconds.

`samples/` has three modules: `inventory.py` (111 lines), `textstats.py` (standard library) and `modern.py`, which needs Python 3.12 (type parameters, `type` alias): Pynguin (3.10) cannot import it, so it goes through plan B.

## Stage 0 result (10 December)

Pynguin 0.45.0 works in its own image (Python 3.10), without network and with read-only code.

| | `samples/inventory.py` (111 lines) |
| --- | --- |
| Generation time | 65 s (60 s search + about 5 s start and assertions) |
| Generated tests | 30 tests, 221 assertions |
| On the original code | all pass (24 passed, 6 xfailed) |
| Line coverage | 97 % (84 of 87 statements) |

First run of the full generation (`generate.sh`, same file, 10 December):

| | |
| --- | --- |
| Pynguin | 33 stable tests, 90.8 % line coverage, 13 s (it stopped before 60 s: its coverage goal was reached) |
| Claude | 3 functions left with uncovered lines (`Inventory.receive`, `Inventory.ship`, `parse_line`); 25 tests, all stable, 19 s, 0.043 USD |
| Together | 58 tests, **100 %** line coverage, **32 s** in total (target: under 2 minutes) |

Plan B and several modules at once (`generate_many.sh tool/testgen/samples auto`, 3 in parallel, 11 December):

| Module | Plan | Pynguin | Claude | Line coverage | Seconds |
| --- | --- | --- | --- | ---: | ---: |
| `inventory` | Pynguin + Claude | 33 tests | 17 tests (3 functions) | 100 % | 54 |
| `modern` (Python 3.12) | **Claude only (plan B)**: Pynguin cannot import it | — | 27 tests (6 functions) | 100 % | 20 |
| `textstats` | Pynguin + Claude | 9 tests | 11 tests (1 function) | 100 % | 80 |

All 114 tests stable (none dropped). Wall-clock time of the three together: **80 s**, the time of the slowest module (one after another: about 154 s). Target in the plan for a zip with 3 modules: 5–8 minutes for the whole refactoring.

Notes for the next steps:

- The 6 `xfail(strict=True)` tests are calls that raise an exception (for example a wrong argument type); they check that some exception is raised, not which one.
- Some assertions depend on internal details (the exact `history` list, the qualified class name, `Item.quantity` on the class). A refactoring could break them without changing the behaviour, so such assertions are filtered by `stabilize.py` (above).
- Still open in stage 0: the times on İlay's 300 and 500 line files. (Code that needs Python 3.11+: plan B, shown above.)

## Code from a UML diagram (`uml_tests.py`, #296)

For the code of "UML'den kod" (`tool/umlgen`, #295): tests that check the code against its class diagram, one pytest test per element of the diagram.

```
python tool/testgen/uml_tests.py tool/umlgen/samples/library.mmd .work/uml/library/generated/library.py --out .work/uml/library/tests
```

- The tests check that every class is there, its drawn bases, fields, methods, the methods' parameters by name, and its relations to other classes; module level functions too. Test ids name the element (`test_method[Library.overdue_loans]`), so a failure says what is missing.
- Names are compared as in İlay's conformance score (`tool/analyzer/uml.py`): `dueDate` = `due_date` = `_due_date`. Types are not compared. A parameter that is not in the diagram is allowed only with a default.
- The tests import the generated code, so they run in `refactoring-env` without network, with the code read-only (`--local`: in this Python, for trusted code only).
- `<out>/summary.json`: `status`, `plan: "uml"`, `tests`, `passed`, `failed` (the ids), `skipped`, `import_error`, `seconds`, `error`. `<out>/test_<module>_uml.py` and `pytest.out` are kept.
- These tests check the diagram, not the behaviour. The behaviour is pinned by the usual generation (Pynguin + Claude, `generate.sh`, summary as in docs/tool-api.md 3.3) once the code goes into the refactoring flow ("Değerlendir ve refactor et" sends it to `POST /api/submissions`); those tests then judge the refactoring as for any code.
- Samples: `tool/umlgen/samples/library.mmd`, `shop.puml` (PlantUML) and `parking.mmd`. The reference code of the last two is in `tests/uml/`. The screen's sample code for `library.mmd` misses `Library.overdue_loans()`, and the tests find exactly that.

Tests of the generator (from the repository root; they use `tool/analyzer`):

```
python -m pytest tool/testgen/tests/test_uml_tests.py -q -p no:cacheprovider
```
