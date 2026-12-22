# Refactoring engine of the tool (Week 8)

The general entry point of the refactoring tool (plan of 9 December, Fatima's part): any Python file or folder, the
modules the user selects, Single, Iterative or the light mode of Multi-Agent (Nisa's part), a model of choice,
generated tests and the public interface as the stopper. The experiment engine (`experiments/`) is not changed; this
folder only imports its general parts (the Claude Code arguments and stream, the limit and network patterns, the cost
summary; for Multi-Agent the roles, the role check and the Reviewer's verdict of `run_multiagent.py`). Results of the
tool are not part of the Week 7 experiments: nothing here writes `runs.csv`, the cost log or tags (plan, risk 10).

```
python tool/refactor/refactor.py <file.py or folder> [--approach single|iterative|multiagent]
    [--model sonnet|haiku|opus] [--modules a,b.c] [--tests <folder> | --no-tests] [--findings <submission.json>]
    [--out <folder>] [--env-file .env] [--parallel 3]
```

| Option | Meaning |
| --- | --- |
| `--approach` | `single` (one call per attempt), `iterative` (the rounds of the Week 7 module mode) or `multiagent` (light mode: one orchestrator call with a Refactoring and a Reviewer subagent, see "Multi-Agent light mode") |
| `--model` | `sonnet` (default, the model of the experiments), `haiku` ("fast"), `opus`; for Multi-Agent also the model of both subagents |
| `--modules` | comma-separated module names; default every module. A module is one `.py` file, named by its dotted path (`clinic/billing.py` → `clinic.billing`); a single file is one module named after the file. |
| `--tests` | tests generated before, in the layout of `tool/testgen` (`<module>/stable/test_<module>.py`, `<module>/claude/stable/...`, `<module>/summary.json`) |
| (default) | the test generation (`tool/testgen/generate_many.sh`, Şevval) starts in the background on the original code; the stopper waits for it (at most 10 min) |
| `--no-tests` | no tests: the stopper checks only the public interface |
| `--findings` | Multi-Agent only (ignored otherwise): the evaluation of the code, the `Submission` of `docs/tool-api.md` 3.1; its `modules[].smells` and `hotspots` become the list of places (never `problem_score` or the module's metrics: only places, İlay). Without it, or when it lists nothing for a module, the tool's own measurement of the original code is used. A file that is not a JSON object is an input error. |
| `--out` | output folder, default `.work/tool/<job id>` (gitignored) |

Exit codes: 0 done, 2 input error, 3 error in the engine (`run_result.json` is still written), 5 stopped by a
usage limit (start the same job again later), 6 cancelled.

## What a job does

1. The input is copied to `<out>/original` (never changed) and `<out>/final`.
2. The test generation starts in the background, the analyzer measures `original`.
3. The selected modules are refactored in **waves**: a module comes after every module that imports it (as in the Week
   7 engine), and the modules of one wave do not import each other, so they run in parallel (`--parallel`), each in
   its own copy of the code.
4. Per module at most **3 attempts**, each a new Claude session (tools Read, Edit, Write, Glob, Grep; no shell;
   Multi-Agent also Agent, for its two subagents):
   - **Single:** one call. **Iterative:** at most 4 calls and 3 rounds that change the module; a round that fails the
     stopper is reverted and the next prompt gets the fixed sentence and the failing tests. **Multi-Agent (light):**
     one call; its main conversation calls the Refactoring subagent, then the Reviewer subagent and, if the Reviewer
     rejects, the Refactoring subagent once more and the Reviewer again. The stopper runs after the call and keeps
     the last round that passes (see "Multi-Agent light mode").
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
    call of any attempt worked), `limit`, `cancelled` or `internal` (the job stopped before the module finished). For
    `internal`, the module where the error of the engine happened has `result` `error`, its traceback in
    `modules/<name>/error.txt` and the first entry of `errors[]` names it; then the run ends as above (exit code 3).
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
  - `path`, `worse_metrics`, `refactored_code` and `lines` (the module's lines when it was read) are added fields
    (adding does not change `schema_version`).
- `waves`: the order of the modules, a list of waves (a wave runs side by side; `codemap.waves`), and `parallel`:
  how many modules of a wave run at once (`--parallel`, default 3).
    Multi-Agent only, also added: `multiagent` = `{"findings": "evaluation" | "measurement", "returns": 0 | 1,
    "verdicts": ["REJECT", "APPROVE"], "stopped_at_cap": false, "kept_round": 2}` of the module's last attempt
    (`verdicts`: the Reviewer's answers in order, `?` for an answer that starts with neither word; `returns`:
    Refactoring calls that came after a Reviewer answer, within the cap; `kept_round`: the round written to `final`,
    null when none). For Multi-Agent, `seconds.refactor` is the whole orchestrator call (the Reviewer included).
- `cost`, `seconds`: the whole run. `notes[]`: remarks of a finished run (e.g. the test generation was still running).

**`events.jsonl`:** `step` (`approach`, `module`, `step`: `refactor` before every Claude call, `waiting_tests` when the
stopper has to wait for the generated tests, `stopper`, `retry` at the start of attempt 2 and 3; `attempt`),
`module_done` (`approach`, `module`, `outcome`), `run_done` (`approach`, `status`, the last line). `id` counts from 1
within this file; the service numbers its own SSE stream. **Multi-Agent adds one step name, `review`:** the Reviewer
subagent started (read from the call's stream as it comes); `refactor` comes again, inside the same call, when the
Refactoring subagent is called again (normally because the Reviewer sent the module back; `multiagent.returns` counts
only those). A Multi-Agent attempt reads `refactor`, `review`, (`refactor`, `review`),
(`waiting_tests`), `stopper` (a second `stopper` when the end failed and an earlier round is checked). The service
forwards step names unchanged; the screen needs a label for `review` ("Reviewer").

Before the stopper, an **unverified result** (Nisa, 13 December):

- `candidate` (`approach`, `module`, `attempt`, `round`: null for Single, the code round for Iterative, the round
  for Multi-Agent; `diff` against the **original** module, as `run_result.json`; `lines_changed`; `signature_check`,
  compared at once). Comes right after the Claude call, before `waiting_tests` and `stopper`. Multi-Agent sends one
  `candidate` per stopper check: the module at the end first, then, if that fails, each earlier round it checks.
- `candidate_metrics` (the same keys; `before`, `after`, `smells_before`, `smells_after`, `warnings`,
  `worse_metrics`): the analyzer on the candidate, run beside the stopper (~10 s, while the tests are awaited);
  always before the module's `module_done`.
- The final word is `module_done` and `run_result.json`. A `retry` step, or a next `candidate` of the same module,
  replaces the candidate on the screen.

`--job-id` (the service passes `<job id>-<approach>`) names the job and labels its containers; the default is the
time with a random part, so two jobs started in the same second do not share a label.

**Cancel:** the engine looks for `cancel` every 2 s and before every call, attempt and stopper run. It then kills the
job's containers (every `docker run` of the engine has the label `refactor-tool-job=<job id>`) and stops the test
generation process, writes `run_result.json` with `cancelled` and exits with 6. The test generation is started with
`TESTGEN_JOB=<job id>`, so its containers carry `testgen.job=<job id>` and are removed with the engine's (on Windows
the generation process is killed without a signal, so its own clean-up does not run). Killing the engine process instead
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
| `modules.<name>` | `result` (`passed`, `no_change`, `skipped`, `error` with `error`: the message), `attempts[]` (`status`, `reason`, `calls`, Iterative `rounds`, `tests` (`files`, `ran`, `failures`), `interface` (`changed`, `added`), `outside_undone`, `feedback`), `lines_changed`, `seconds`; Multi-Agent: `findings` (`source`, counts) and per attempt `rounds` (`source`: `review <n>` or `end`, `verdict`, and for a checked round `accepted`, `tests`, `interface`), `subagent_calls` (started, per role), `returns`, `verdicts`, `stopped_at_cap`, `kept_round`, `blocked`, `left_out` (the user's files never copied into the call's folder; a folder ends with `/`), `stripped` (files removed again before a later try) |
| `multiagent` | Multi-Agent only: `mode` (`light`), `roles`, `max_refactoring_calls`, `max_returns`, `findings_file` |
| `tests` | `source` (generated or given), per module the test files and the generation summary (plan, coverage) |
| `metrics` | `before`, `after` (5 primary metrics, smell counts, `files`: the same per file), `delta` |
| `time` | `total_s`, `claude_s`, `tests_s`, `tests_wait_s`, `measure_s` |
| `cost` | `usd` (list price), tokens |
| `calls[]` | per call: module, status, seconds, cost share, session |

## Measurement (light)

The evaluation's analyzer (`tool/analyzer/evaluate.py --functions`, İlay) runs once on the original code and once on
the result (`DockerToolkit.measure`, `measure-before/evaluation.json` and `measure-after/evaluation.json`): the 5
primary metrics and the smell counts, no tests of the LMS and no D18 repetitions. It is the same measurement as the
evaluation screen, so a module's `before` is what the evaluation showed (15 December; until then the engine copied
the code into a package `lms/` and ran the study's `scripts/analyze.py`, which also counted S22 and Pylint's S10).

**Per module** (`run_result.json` `before`/`after`): the module's entry of the evaluation (`modules[].metrics`,
`modules[].smell_counts`), with the analyzer's own module formulas (`scripts/analyzer/aggregate.py`, `stats`): mean
CC and mean cognitive complexity over the units of the file, MI of the file, counted smells, and duplication as the
union of the clone line ranges over the lines jscpd read (ADR 003, addendum 1). That duplication value is the
per-file definition and is not comparable with the project's `duplication_pct`. (`runresult.file_metrics` still
reads the CSV files of `scripts/analyze.py`; the engine no longer uses it.)

## Multi-Agent light mode

Nisa's part of the plan. It follows ADR 005 (Week 6) and the Week 7 module mode of `experiments/run_multiagent.py`
(subagents as in M1, decided by Nisa on 13 December), with the changes of the Week 8 plan.

**As in ADR 005:**

- One `claude -p` session per module attempt; its main conversation only orchestrates and calls custom subagents
  given with `--agents` (M1): `refactoring` (Read, Glob, Grep, Edit, Write) and `reviewer` (Read, Glob, Grep) (M2),
  both with the model the user chose.
- The built-in subagent types are denied (`Agent(general-purpose)`, `Agent(Explore)`, `Agent(Plan)`,
  `Agent(statusline-setup)`, `Agent(claude)`, K6); a denied call is only counted (`blocked`).
- No `--safe-mode` (with it the roles are not loaded, K1), with its compensations:
  - an empty session folder (`CLAUDE_CONFIG_DIR`) for every try;
  - the files Claude Code would load (hidden files and folders, and `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md` in
    any case: the bind mount of Docker Desktop on Windows is case-insensitive) are never copied into the call's folder
    (`left_out`; they stay in `original` and `final`, so a `.git` folder with read-only objects is not touched);
    before every try the folder is cleaned of such files again (`stripped`, read-only ones made writable first);
  - a model-written file of that kind (from the stream: `common.forbidden_writes` and the same names in any case)
    fails the attempt, also when the try ended with a network error (no new try in that folder);
  - `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` for the call (see below).

  What the init event of the real run showed without `--safe-mode`: 19 skills (`deep-research`, `code-review`,
  `simplify`, `loop`, `schedule`, ...), 53 slash commands, 3 built-in plugins (`cc-plugin-agents-md`,
  `cc-plugin-telemetry`, `cc-plugin-plugin-authoring`), the 5 built-in subagent types besides the two roles (denied),
  no MCP server, and an auto memory at `/session/projects/-work/memory/` (in the empty session folder, so nothing is
  carried from one call to the next). The pinned CLI 2.1.308 reads `CLAUDE_CODE_DISABLE_AUTO_MEMORY` and turns the
  auto memory off for a true value (seen in its code; it is not in `claude --help`), so the call sets it; that the
  init event then shows no memory path is not yet seen in a run. Open: whether a skill or a built-in plugin can act
  in the call (the roles have no Bash, and the prompts do not name any skill).
- The role check of the experiments on the stream (`run_multiagent.analyze_roles`): an edit by the orchestrator, a
  role using a tool outside its list, a subagent starting a subagent, a denied call the roles need, a role call that
  failed. Any of them fails the attempt (`call_error`), and the next attempt is told why.
- The Reviewer writes APPROVE or REJECT on the first line (read with `run_multiagent.reviewer_verdict`).
- The note of a previous attempt (`retry.md`) stands before the orchestrator prompt, which says to pass it to the
  refactoring subagent, as the module mode does.

**What the light mode changes:**

| | Experiments (ADR 005, Week 7 module mode) | Tool, light mode |
| --- | --- | --- |
| Analyzer | one read-only call before the modules writes a list per module (`analyzer-prep.md`) | none: the findings of the analysis (`--findings`, otherwise the tool's measurement) in `/task/findings.md` |
| Returns of the Reviewer | at most 2 (3 Refactoring calls, M5), checked after the run | at most 1 (2 Refactoring calls), enforced during the call: a third Refactoring call stops the call |
| Tests inside the call | the orchestrator runs the feedback test command (Bash, M3); the Reviewer gets its output | none (the tool gives no shell); the stopper runs after the call, and its failures reach the next attempt (Nisa, 13 December: the same rule as the tool's Single and Iterative) |
| What the Reviewer sees | the module's files and the test output, not the starting code (it followed from M4) | the module's file and `/task/changes.diff`, its diff against the code before the attempt (the tool hides no folders; decision of 13 December) |
| Prompts | LMS-specific (`lms/`, `INTERFACE.md`, REST API and OpenAPI rules) | general (`prompts/multiagent-*.md`), for any Python file or folder |
| Model | Sonnet 5.5 | sonnet, haiku or opus |

**One attempt:**

1. The engine writes `findings.md` and `changes.diff` (at first "The module has not been changed yet.") into
   `<attempt>/task`, mounted read-only at `/task` (`Read(//task/**)` allowed, `Edit` and `Write` there denied).
2. One call with the tools `Read, Glob, Grep, Edit, Write, Agent` (the init event must list `Task` for `Agent`, K1).
   The engine reads the stream line by line as it comes (`engine.Orchestration`):
   - a Reviewer call starts: the module's text is kept (a round), `changes.diff` is rewritten, step `review`;
   - the second Refactoring call starts: step `refactor`; it counts as a return when a Reviewer answer came before it;
   - a third Refactoring call starts: the module's text is kept and the container is killed (`stopped_at_cap`); if the
     process still runs 30 s later it is killed itself. The text is read when the call's event arrives, before its
     subagent can act; an edit that still lands is ignored. The stopped call has no result event, so its cost is
     unknown; a note says so.
3. Changes to other files are undone. The rounds are the module at each Reviewer start and at the end, each counted
   when it differs from the one before (as M6). A module that is the original at the end is `no_change`.
4. The stopper checks the module at the end; if that fails, the earlier rounds, latest first. The last round that
   passes is written to `final` (`kept_round`), as Iterative keeps its last accepted round (W1). The Reviewer's
   verdict only decides the return; it never accepts or refuses a module. No round passes: a failed attempt, and the
   next one gets the failing tests of the last round (`retry.md`). The stopper is the shared one: it does not wait
   for a test generation that has ended, and a module accepted without any test file gets `warnings: ["no_tests"]`.
   Then the Reviewer's verdicts (`multiagent.verdicts`) are the only behaviour check there was, so the screen should
   show them next to the warning.
5. A usage limit during the call (in the result event, or a subagent call it cut: "Agent terminated early due to an
   API error", `run_multiagent.interrupted_by_limit`) stops the job as for Single (exit 5). The cancel file kills
   the call's container by the job's label, as before. A network error repeats the whole call in a new session.

**The list of places (`findings.md`, `findings.py`):**

- From the evaluation: `Source: the evaluation of the submitted code.`, the module's metrics, its hotspots in the
  evaluation's order, worst first (unit, lines, cyclomatic and cognitive complexity, smells) and its smells (id, name,
  unit, line, rule). A module is matched by its path (relative to the code root, with `/`; a pasted file is its file
  name, e.g. `main.py`), then by its import name (`clinic.billing`); a hotspot by its path or its module's name
  (İlay, 13 December).
- **No `problem_score`** (İlay, 13 December), neither of a function nor the module's total: one number invites the
  model to lower that number instead of improving the code (splitting a function, for example, raises S03). The
  score only orders the hotspots.
- Without the evaluation, or when it has neither a smell nor a hotspot for the module (the service runs with
  `TOOL_ANALYZER=none`): `Source: the tool's measurement of the original code (...)`: the counted smells of the
  module in `measure-before/evaluation.json` with unit and line, and its functions (`functions`, all of them) above
  the analyzer's high values (cyclomatic complexity over 10 or cognitive complexity over 15, `docs/tool-api.md`
  section 7), most complex first. Without that file only the smell counts per id are left.
- The file is checked when the job starts: fields of the wrong type (`modules` not a list, a smell's `line` not a
  whole number, ...) are an input error (exit 2, `invalid_input`), as a file that is not a JSON object.
- S22 (the LMS library list) is left out in both. At most 5 functions and 40 smells (then "and N more"). Nothing
  found: "No specific places were found.", and the refactoring subagent analyzes the module itself (Nisa,
  13 December; in the experiments an Analyzer's NONE meant "change nothing", but a static analysis that finds nothing
  does not mean that nothing can be improved).
- **This differs from the experiments:** there the model never saw the analyzer's output (ADR 004 W3, "what the model
  sees", and `docs/approaches.md`, decision of 16 November 2026: no static analysis output in any approach, never a
  metric between rounds). In the tool's light mode the Refactoring subagent reads it, by the Week 8 plan (the
  findings take the Analyzer's place). İlay records this in ADR 007. The tool's results are not part of the
  experiments; `engine_version` and `prompt_version` change by themselves with this code and prompts.

**Prompts and where they come from** (`experiments/prompts/multiagent-module/`):

| Tool prompt | From | Removed | Changed or added |
| --- | --- | --- | --- |
| `multiagent-orchestrator.md` | `orchestrator.md` | the LMS sentence (`lms/`, `requirements.txt`, `INTERFACE.md`); "(REST API and the fixed service interface)"; "Do not modify tests"; the test command step, "Run no other shell command" and `{max_test_runs}`; failing tests as a reason to return | one file; the list is the analysis' list; the Reviewer gets the path of the diff file; `{max_refactoring_calls}` is 2; it stops when the Reviewer has answered after the second Refactoring call |
| `multiagent-refactoring.md` | `refactoring.md` | the LMS sentence; the REST API and OpenAPI paragraph; "Do not modify tests"; "a new file must be inside the module's folder" | the public-interface sentences of the tool's `single.md`; "changes to other files are undone"; a list without places: analyze the module yourself (experiment: change nothing); report what you changed |
| `multiagent-reviewer.md` | `reviewer.md` | the LMS sentence; "(REST API ...)"; "Do not modify tests"; the output of the feedback tests | the diff file; the rule names the public interface; reasons "each with the function or class" |
| none | `analyzer-prep.md` | the whole role | `findings.md` from the analysis |

**Real run (13 December, `tool/samples/single/gradebook.py`, 502 lines, Sonnet, `engine_version`
`sha256:970d47b8783e258f`):** the code of that run was older than this README: it was made before the rebase on #250
and before the fixes of the review, so its 600 s wait for tests and `warnings: []` with 0 test files come from the old
stopper; the current code stops waiting once the generation has ended and flags such a module `no_tests`.

- The init event listed `Task, Edit, Glob, Grep, Read, Write`; both subagents read `/task` without a denial; the
  orchestrator called Refactoring, Reviewer, Refactoring, Reviewer and stopped by itself (no kill at the cap). The
  one call took 2 min 27 s (`claude_s` 146.5) and 0.46 USD at list price.
- The test generation gave no tests on that Windows host (its own errors, not this engine's), so **no test ran**.
- **`gradebook.py` was accepted on the public-interface check alone, while the Reviewer's last verdict was
  `REJECT`**: `Gradebook.ranking` now uses `sorted` with a key instead of the hand-written bubble sort, which orders
  differently when a score is NaN (the first `REJECT`, on `grade_points` and `sum`, was fixed by the return). With
  zero tests this is the expected outcome of "the stopper decides": the Reviewer steers the return only.

**Not verified yet:** `--agents` with `claude-haiku-5-5` and `claude-opus-5-5` (K5 checked Sonnet only), the kill at
the cap in a real call (tests only), `CLAUDE_CODE_DISABLE_AUTO_MEMORY` in a real call, and a stopper run on real
generated tests in this mode.

## Stage 0: time of Single and Iterative on a 500-line file

İlay's trial code is on the branch `feat/tool-samples` (`tool/samples/single/gradebook.py`, 502 lines). With the
image `refactoring-env`, the Pynguin image (`docker build -t refactoring-pynguin tool/testgen`) and `.env`:

```
python tool/refactor/refactor.py tool/samples/single/gradebook.py --approach single --out .work/tool/stage0-single
python tool/refactor/refactor.py tool/samples/single/gradebook.py --approach iterative --out .work/tool/stage0-iterative
python tool/refactor/refactor.py tool/samples/single/gradebook.py --approach multiagent --out .work/tool/stage0-multiagent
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
