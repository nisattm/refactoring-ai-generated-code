# Refactoring engine of the tool (Week 8)

The general entry point of the refactoring tool (plan of 9 December, Fatima's part): any Python file or folder, the
modules the user selects, Single or Iterative, a model of choice, generated tests and the public interface as the
stopper. The experiment engine (`experiments/`) is not changed; this folder only imports its general parts (the
Claude Code arguments and stream, the limit and network patterns, the cost summary). Results of the tool are not part
of the Week 7 experiments: nothing here writes `runs.csv`, the cost log or tags (plan, risk 10).

```
python tool/refactor/refactor.py <file.py or folder> [--approach single|iterative] [--model sonnet|haiku|opus]
    [--modules a,b.c] [--tests <folder> | --no-tests] [--out <folder>] [--env-file .env] [--parallel 3]
```

| Option | Meaning |
| --- | --- |
| `--approach` | `single` (one call per attempt) or `iterative` (the rounds of the Week 7 module mode). Multi-Agent's light mode is Nisa's part. |
| `--model` | `sonnet` (default, the model of the experiments), `haiku` ("fast"), `opus` |
| `--modules` | comma-separated module names; default every module. A module is one `.py` file, named by its dotted path (`clinic/billing.py` → `clinic.billing`); a single file is one module named after the file. |
| `--tests` | tests generated before, in the layout of `tool/testgen` (`<module>/stable/test_<module>.py`, `<module>/claude/stable/...`, `<module>/summary.json`) |
| (default) | the test generation (`tool/testgen/generate_many.sh`, Şevval) starts in the background on the original code; the stopper waits for it (at most 10 min) |
| `--no-tests` | no tests: the stopper checks only the public interface |
| `--out` | output folder, default `.work/tool/<job id>` (gitignored) |

Exit codes: 0 done, 2 input error, 5 stopped by a usage limit (start the same job again later).

## What a job does

1. The input is copied to `<out>/original` (never changed) and `<out>/final`.
2. The test generation starts in the background, the analyzer measures `original`.
3. The selected modules are refactored in **waves**: a module comes after every module that imports it (as in the Week
   7 engine), and the modules of one wave do not import each other, so they run in parallel (`--parallel`), each in
   its own copy of the code.
4. Per module at most **3 attempts**, each a new Claude session (tools Read, Edit, Write, Glob, Grep; no shell):
   - **Single:** one call. **Iterative:** at most 4 calls and 3 rounds that change the module; a round that fails the
     stopper is reverted and the next prompt gets the fixed sentence and the failing tests.
   - Changes to other files are undone.
   - **Stopper:** waits for the module's generated tests; runs them and the tests of the modules that import it on the
     new code, without network; compares the public interface with the original (`signatures.py`, AST, the code is
     not run): public functions, classes and methods, their parameters (names, order, kinds, defaults), base
     classes, class decorators and dataclass fields, `__all__`. A new public name is reported, not refused.
   - A failed attempt is undone; the next attempt is told why (`prompts/retry.md`: failing tests with their first
     message line, changed public names). Never a metric.
   - A passing module is written to `final`; after 3 failed attempts it stays unchanged (`skipped`).
5. The analyzer measures `final`.

Output: `result.json`, `diff.patch`, `final/`, and per module and attempt the prompts, streams, test reports.

## Result (`result.json`, provisional)

Schema `refactor-tool-result/0.1`, until Işıl and İlay fix the result schema of the service (plan, stage 0):

| Field | Content |
| --- | --- |
| `status` | `done`, `limit` (stopped by a usage limit), `error` (input error, `reasons`) |
| `approach`, `model`, `effort` | as run |
| `input` | `kind` (file or folder), `modules_found`, `modules_selected`, `lines_selected` |
| `order` | `waves`, `imports` (module → modules it imports) |
| `modules.<name>` | `result` (`passed`, `no_change`, `skipped`), `attempts[]` (`status`, `calls`, Iterative `rounds`, `tests` (`files`, `ran`, `failures`), `interface` (`changed`, `added`), `outside_undone`, `feedback`), `lines_changed` |
| `tests` | `source` (generated or given), per module the test files and the generation summary (plan, coverage) |
| `metrics` | `before`, `after` (5 primary metrics, smell counts), `delta` |
| `time` | `total_s`, `claude_s`, `tests_s`, `tests_wait_s`, `measure_s` |
| `cost` | `usd` (list price), tokens |
| `calls[]` | per call: module, status, seconds, cost share, session |

## Measurement (light)

The analyzer (`scripts/analyze.py`) runs once on the original code and once on the result: the 5 primary metrics and
the smell counts, no tests of the LMS and no D18 repetitions. It still expects a package `lms/`, so the code is
copied into one for the measurement (`DockerToolkit.measure`); the module statistics of the analyzer are meaningless
there, the project metrics are not. To be replaced by İlay's general analyzer.

## Stage 0: time of Single and Iterative on a 500-line file

İlay's trial code is on the branch `feat/tool-samples` (`tool/samples/single/gradebook.py`, 502 lines). With the
image `refactoring-env`, the Pynguin image (`docker build -t refactoring-pynguin tool/testgen`) and `.env`:

```
python tool/refactor/refactor.py tool/samples/single/gradebook.py --approach single --out .work/tool/stage0-single
python tool/refactor/refactor.py tool/samples/single/gradebook.py --approach iterative --out .work/tool/stage0-iterative
```

The background test generation calls `sh` (Git Bash on Windows). Without `sh`, generate the tests first with
`tool/testgen` and pass them with `--tests`. `time` in `result.json` gives the times for the plan's table.

## Tests

Without Docker and without Claude (a fake Claude, the local Python for the tests, a fake analyzer):

```
python -m pytest tool/refactor/tests -q
```
