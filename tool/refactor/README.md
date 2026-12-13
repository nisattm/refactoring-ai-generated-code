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

Exit codes: 0 done, 2 input error, 3 error in the engine (`run_result.json` is still written), 5 stopped by a
usage limit (start the same job again later), 6 cancelled.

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
   - **Stopper:** waits for the module's generated tests (at most 10 min; not at all once the generation process has
     ended without them, which is then a note in `run_result.json`); runs them and the tests of the modules that import it on the
     new code, without network; compares the public interface with the original (`signatures.py`, AST, the code is
     not run): public functions, classes and methods, their parameters (names, order, kinds, defaults), base
     classes, class decorators and dataclass fields, `__all__`. A new public name is reported, not refused.
   - A failed attempt is undone; the next attempt is told why (`prompts/retry.md`: failing tests with their first
     message line, changed public names). Never a metric.
   - A passing module is written to `final`; after 3 failed attempts it stays unchanged (`skipped`).
5. The analyzer measures `final`.

Output: `run_result.json`, `events.jsonl`, `result.json`, `diff.patch`, `final/`, and per module and attempt the
prompts, streams, test reports.

## For the service (`docs/tool-api.md`)

The service starts `refactor.py` as a child process with `--out <job folder>` and reads three files there:

| File | Content |
| --- | --- |
| `run_result.json` | `RunResult` (3.4), written at the end (also after an input error, a usage limit or a cancel) |
| `events.jsonl` | progress events (section 4), one JSON object per line, appended as they happen: `{"id", "event", "at", ...}` |
| `cancel` | written **by the service**: an empty file stops the job |

**`run_result.json`** (`schema_version` 1):

- `status`: `done`, `waiting_quota` (usage limit; `resets_at`, ISO time), `failed` (input error: `errors[]` with
  `code` `invalid_input`; an error in the engine: `code` `internal`, exit code 3), `cancelled`.
- `engine_version`, `prompt_version`: hashes that change by themselves with the code, for the cache key and
  `outdated` (section 6). `engine_version` covers the engine, the experiment code it imports (`experiments/*.py`,
  e.g. `run_multiagent.py` for Multi-Agent's light mode), `scripts/*.py` and the analyzer, and the test generation
  (`tool/testgen`); `prompt_version` covers `tool/refactor/prompts` and `experiments/prompts`. Tests and docs do not
  count; line ends do not count (a Windows checkout gives the same hash).
- `modules[]` in the order of the module names, each with the fields of 3.4:
  - `outcome` / `reason`: `accepted` / null; `unchanged` / `no_change` (Claude changed nothing), `tests_failed` or
    `signature_changed` (the reason of the last failed attempt, after 3); `failed` / `call_error` or `timeout` (no
    call of any attempt worked), `limit`, `cancelled` or `internal` (the job stopped before the module finished).
  - `warnings`: `["metrics_worse"]` when an accepted module got worse on a primary metric past the D20 threshold
    (ADR 003); `worse_metrics` names them. **Never a reason to reject** (Fatima, 13 December; #177).
    `["no_tests"]` when a module was accepted without any test file (the generation gave none, or `--no-tests`):
    only the public interface was checked, so the screen must not show it as verified.
  - `tests_run` (`passed`, `failed`, plus `error` and `files`) and `signature_check`: the stopper run that decided the
    module (for Iterative: the last accepted round). `signature_check` is `null` when no attempt reached the stopper
    (nothing changed, no call worked, the job stopped): the interface was not checked.
  - `refactored_code`: the module's code at the end (the accepted code, or the original when unchanged).
  - `before`, `after`, `smells_before`, `smells_after`: **per module**, see "Measurement".
  - `cost` (list price, tokens of the module's calls) and `seconds` (`refactor`: its Claude calls; `stopper`: its
    test runs; `waiting_tests`: waiting for the generated tests; `total`: the module from start to end).
  - `path`, `worse_metrics` and `refactored_code` are added fields (adding does not change `schema_version`).
- `cost`, `seconds`: the whole run. `notes[]`: remarks of a finished run (e.g. the test generation was still running).

**`events.jsonl`:** `step` (`approach`, `module`, `step`: `refactor` before every Claude call, `waiting_tests` when the
stopper has to wait for the generated tests, `stopper`, `retry` at the start of attempt 2 and 3; `attempt`),
`module_done` (`approach`, `module`, `outcome`), `run_done` (`approach`, `status`, the last line). `id` counts from 1
within this file; the service numbers its own SSE stream.

Before the stopper, an **unverified result** (Nisa, 13 December):

- `candidate` (`approach`, `module`, `attempt`, `round`: null for Single, the code round for Iterative; `diff`
  against the **original** module, as `run_result.json`; `lines_changed`; `signature_check`, compared at once). Comes
  right after the Claude call, before `waiting_tests` and `stopper`.
- `candidate_metrics` (the same keys; `before`, `after`, `smells_before`, `smells_after`, `warnings`,
  `worse_metrics`): the analyzer on the candidate, run beside the stopper (~10 s, while the tests are awaited);
  always before the module's `module_done`.
- The final word is `module_done` and `run_result.json`. A `retry` step, or a next `candidate` of the same module,
  replaces the candidate on the screen.

`--job-id` (the service passes `<job id>-<approach>`) names the job and labels its containers; the default is the
time with a random part, so two jobs started in the same second do not share a label.

**Cancel:** the engine looks for `cancel` every 2 s and before every call, attempt and stopper run. It then kills the
job's containers (every `docker run` of the engine has the label `refactor-tool-job=<job id>`) and stops the test
generation process, writes `run_result.json` with `cancelled` and exits with 6. The containers that the test
generation itself starts (`tool/testgen`) have no such label and end on their own. Killing the engine process instead
leaves its running container behind: `docker ps -q --filter label=refactor-tool-job=<job id>` finds it.

The engine runs `docker run` itself with paths of the computer, so the service runs on the computer, not in a
container.

## Full record (`result.json`)

Schema `refactor-tool-result/0.1`, the engine's own record (every attempt, round and call); the service reads
`run_result.json` instead:

| Field | Content |
| --- | --- |
| `status` | `done`, `limit` (stopped by a usage limit), `error` (input error, `reasons`), `cancelled` |
| `approach`, `model`, `effort` | as run |
| `input` | `kind` (file or folder), `modules_found`, `modules_selected`, `lines_selected` |
| `order` | `waves`, `imports` (module → modules it imports) |
| `modules.<name>` | `result` (`passed`, `no_change`, `skipped`), `attempts[]` (`status`, `reason`, `calls`, Iterative `rounds`, `tests` (`files`, `ran`, `failures`), `interface` (`changed`, `added`), `outside_undone`, `feedback`), `lines_changed`, `seconds` |
| `tests` | `source` (generated or given), per module the test files and the generation summary (plan, coverage) |
| `metrics` | `before`, `after` (5 primary metrics, smell counts, `files`: the same per file), `delta` |
| `time` | `total_s`, `claude_s`, `tests_s`, `tests_wait_s`, `measure_s` |
| `cost` | `usd` (list price), tokens |
| `calls[]` | per call: module, status, seconds, cost share, session |

## Measurement (light)

The analyzer (`scripts/analyze.py`) runs once on the original code and once on the result: the 5 primary metrics and
the smell counts, no tests of the LMS and no D18 repetitions. It still expects a package `lms/`, so the code is
copied into one for the measurement (`DockerToolkit.measure`); the module statistics of the analyzer are meaningless
there, the project metrics are not. To be replaced by İlay's general analyzer.

**Per module** (`run_result.json` `before`/`after`): from the analyzer's unit-level files of the same measurement
(`functions.csv`, `files.csv`, `smells.csv`, `duplication.csv`, the jscpd report), with the analyzer's own module
formulas (`scripts/analyzer/aggregate.py`, `stats`): mean CC and mean cognitive complexity over the units of the
file, MI of the file (weighted by SLOC, so for one file its MI), counted smells, and duplication as the union of the
clone line ranges over the lines jscpd read (ADR 003, addendum 1). That duplication value is the per-file
definition and is not comparable with the project's `duplication_pct`. No extra analyzer run is needed.

## Stage 0: time of Single and Iterative on a 500-line file

İlay's trial code is on the branch `feat/tool-samples` (`tool/samples/single/gradebook.py`, 502 lines). With the
image `refactoring-env`, the Pynguin image (`docker build -t refactoring-pynguin tool/testgen`) and `.env`:

```
python tool/refactor/refactor.py tool/samples/single/gradebook.py --approach single --out .work/tool/stage0-single
python tool/refactor/refactor.py tool/samples/single/gradebook.py --approach iterative --out .work/tool/stage0-iterative
```

The background test generation calls `sh` (Git Bash on Windows: `C:\Program Files\Git\usr\bin` must be on
`PATH`, for `sh` and `xargs`). The engine starts it with `MSYS_NO_PATHCONV=1`, without which Git's `sh` rewrites the
Docker arguments into Windows paths (checked on Windows on 13 December: with it, the generation ran). Without `sh`, generate the tests first with
`tool/testgen` and pass them with `--tests`. `time` in `result.json` gives the times for the plan's table.

## Tests

Without Docker and without Claude (a fake Claude, the local Python for the tests, a fake analyzer):

```
python -m pytest tool/refactor/tests -q
```
