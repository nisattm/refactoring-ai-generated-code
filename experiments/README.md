# Experiment engine (Week 5, ADR 004)

Runs the Single and Iterative LLM refactoring experiments on a starting commit, measures every result with the Week 4
tools (`scripts/analyze.py`, `scripts/run_tests.py`, `scripts/compare.py`) and records cost and time.

| File | What it does |
| --- | --- |
| `run_single.py` | One Claude Code call → full measurement (feedback and held-out) → comparison with the starting code (W8) |
| `run_iterative.py` | Up to 4 calls in one session; after every call that changed `lms/`: feedback tests, the acceptance rule against the best round so far, revert of a rejected round; at the end the full measurement of the best round, round 1 and the last round (W1, W4, W5) |
| `common.py` | Workspace, measurement tree, the Claude Code call and its checks, run lock, tags, `run.json`, `runs.csv`, cost log |
| `run_multiagent.py` | One orchestrator call with three subagents (Analyzer, Refactoring, Reviewer) and one feedback test command; every test run keeps a snapshot of `lms/`, the snapshots are measured as rounds and the best is kept (W1); roles and budget are checked in the stream (ADR 005 draft M1–M7). Runs without `--safe-mode` (it does not load subagents, K1); denied attempts and read-only shell commands inside `/work` are counted, a denied needed call or a command that can change files makes the run invalid (setup check K1–K7, `results/check/week5/flags.md`) |
| `feedback_tests.py` | The feedback test command of the orchestrator: snapshot, feedback tests in the starting project, two repetitions of new failures, the W2 text of `feedback.py` |
| `measure.py` | The measurement of one round inside the Docker image (network off): analyzer, tests, the two repetitions of new failures (D18), `compare.py` with every argument, the kind of an API change (W11) |

Inputs from the other Week 5 packages: `make_interface.py`, `prompts/single.md`, `prompts/iterative-round-1.md`,
`prompts/iterative-round-n.md` (optional `prompts/reverted.md` and `prompts/accepted.md` for the fixed sentences of W5)
and `feedback.py` (Aslınur); the verified Claude Code settings in `results/check/week5/flags.md` (Işıl), which go into the
constants at the top of `common.py`.

## Running

From the repository root (Git Bash on Windows, macOS or Linux), with Docker running and the image built:

```bash
python experiments/run_single.py --start-ref ce03f54 --baseline results/baseline/trial/pilot-ce03f54-v2 \
  --tests-modules 1-14 --account exp-1 --run-id pilot-s01 --window-pct 4 --env-file .env

python experiments/run_iterative.py --start-ref ce03f54 --baseline results/baseline/trial/pilot-ce03f54-v2 \
  --tests-modules 1-14 --account exp-1 --run-id pilot-i01 --window-pct 4 --env-file .env
```

- `--window-pct` is the 5-hour window of the account from `/usage`; a run starts only at 10 % or less (W6).
- `--env-file` is passed to `docker run --env-file`; the engine never reads it. The token files of other accounts must
  not be committed (`.env` and `.env.*` are ignored).
- `--account` is a label only (W14: the experiment accounts are not the development accounts).
- `--baseline` must be the measurement of the start ref (its `summary.json` `code_sha`) with the same `--tests-modules`.
- `--dry-run` checks the inputs and prints the Claude Code command; `--help` lists all options.
- The run lock `.run.lock` is held for the whole run, except while Claude Code runs in Single and Iterative (W13,
  ADR 004 addendum point 1): it is taken again before the code is tested or measured, so the tests and measurements of
  two runs never overlap, while a second run's Claude call can run in parallel. Multi-Agent holds it during the call as
  well, because its feedback tests run inside the call. Another run or `measure_baseline.sh` waits for it; the wait
  after a call is in `run.json` (`lock_wait_s`) and has no time limit, so a finished call is never lost.

Exit codes: 0 valid run (any outcome) · 1 invalid run, repeat it (W10) · 2 usage error · 3 lock not free ·
5 usage-limit cut.

### Usage-limit cut (W6)

Single: the run is discarded (row with `discarded_limit`); start a new run with a new `--run-id`. Iterative: the state
is saved. If the setup check verified that another account can continue the session:

```bash
python experiments/run_iterative.py --resume-run --run-id pilot-i01 --account exp-2 --window-pct 3 \
  --account-switch-verified --env-file <token file of exp-2>
```

The last round is restored and the interrupted prompt is sent again in the same session. Otherwise
`--discard-run --run-id pilot-i01 --account exp-1` writes the row with `discarded_limit`. The cost of the cut call is in
`usd_lost`.

## What the model sees and what is measured (W3)

The model's folder holds `lms/`, `requirements.txt` and `INTERFACE.md` only (no tests, no `web/`, no full
requirements); its git history is kept outside it. Changes outside `lms/` are undone after every call and counted.
Every result is measured in a copy of the starting project in which only `lms/` is replaced. Before every measurement
the starting project of the work folder is checked against a fresh export of the start commit; a damaged copy is
exported again and recorded in run.json (`start_restored`) and the log (pilot-sm01, 30 November: the files at the root
of `lms/` disappeared during the run and the OpenAPI check of the later modules failed).

The Claude Code call (W9): `--tools Read,Edit,Write,Glob,Grep --allowedTools Read Edit Write Glob Grep
--disallowedTools Task Agent --safe-mode --permission-mode dontAsk --output-format stream-json --verbose`, `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`, one
`CLAUDE_CONFIG_DIR` per run, stdin closed. `--tools` only offers the tools: in `dontAsk` mode they also need `--allowedTools`, otherwise every write is denied
while the call still ends with `success` (setup check, 20 November). After every call: no subagent, no denied tool
call (`permission_denials` empty), exactly these five tools, no new hidden file and no write to a hidden file,
`CLAUDE.md` or `AGENTS.md` (`--safe-mode` does not stop such a write; the stream shows it even if the file is removed),
the expected version and model, no API-key credential. A failed check makes the run invalid.

## Outcomes (W10)

| Outcome | Valid | Meaning |
| --- | --- | --- |
| `success` | yes | `compare.py` `run_successful` is true |
| `no_improvement` | yes | no regression, but no primary metric improved, one got worse, or (Iterative) no round was accepted |
| `no_change` | yes | the model changed nothing in `lms/` |
| `failed` | yes | caused by the model: regression, API change, code that does not load, a metric that cannot be measured, tests that time out again after one repetition |
| `invalid` | no | infrastructure: wrong tools, version or model, a subagent, a hidden file, test files changed, a call error; the run is repeated |
| `discarded_limit` | no | usage-limit cut (W6) |

## Output

`results/experiments/<approach>/<run-id>/run.json` (calls, rounds, decisions, code SHAs, image, version, account,
times, cost: raw value and difference per call, W16), one row per run in `results/experiments/runs.csv`, one row per
call in `metrics/cost-log.csv`. In a resumed session `total_cost_usd` and the `modelUsage` tokens are cumulative (setup
check, 20 November), so the cost log and `runs.csv` hold each call's share (this total minus the previous one of the same
session); the cumulative totals stay in `run.json`, with the `rate_limit_event` of every call (5-hour and weekly use).
In module mode `code_rounds`, `accepted_rounds` and `rejected_rounds` count the stopper's measurements (module attempts
that changed code: passed / failed); `modules`, `modules_passed`, `modules_no_change`, `modules_skipped` give the module
results, and `module_rounds`, `module_rounds_rejected` the rounds inside the attempts (Iterative; empty when the
approach has none); `measure_s` includes those rounds' measurements. A `runs.csv` with an older header is rewritten
with the current one before a row is added (new columns empty for the old rows).
Every round gets the tag `exp/<approach>/<run-id>/r<k>` (a commit on top of the
start ref in which only `dataset/lms/generated/lms` differs, W12). Push the tags with
`git push origin 'refs/tags/exp/*'`. The raw call logs and the detail CSVs are not committed (ADR 003 rule).

## Tests

`scripts/tests/test_experiments_*.py`: a fake Claude (`scripts/tests/fixtures/experiments/fake_claude.py`) that edits
files and prints a stream-json log, and a fake measurement step; they cover accept, reject and revert, regression
feedback, API change, subagent, limit cut (discard and resume), changes outside `lms/`, hidden files and the stop rules.
`measure.py` is tested with stub scripts; the real tools run in the pilot.

## Module mode (Week 7, K1-K11)

```bash
python experiments/run_modules.py --approach single --start-ref ce03f54 --baseline results/baseline/trial/pilot-ce03f54-v2 \
  --tests-modules 1-14 --out-root results/experiments/pilot --account exp-1 --run-id pilot-sm01b --window-pct 4 \
  --env-file .env --auto-resume
```

A pilot goes to `--out-root results/experiments/pilot`; without it a run is written to `results/experiments/` and its
`runs.csv`, which holds the real runs only. Keep the computer awake during a run (sleep setting off, Docker running).

The code is refactored module by module (`run_modules.py`, `modules.py`); the loop, the stopper, the retries and the
resume points are the same for the three approaches, and an approach adds only `prepare(run)` (once before the loop)
and `module_call(run, module)` (one attempt at one module, always in a new session, K11).

| Step | Rule |
| --- | --- |
| Modules | `modules.csv` (status `generated`), their paths from `files.csv` |
| Order | fewest dependents first (`module_edge` of `architecture.csv`), then module number; Core is last |
| Changes | only inside the module's paths; changes elsewhere are undone and recorded (`outside_module_changes`) |
| Stopper (K3) | feedback tests of the module and of every module that imports it (characterization tests, else the full set, K9; the API layer always the full set; e2e with modules 1-14; `--module-tests` mapping wins), the analyzer and the OpenAPI check; it compares only the selected cases (`tests_before.csv`). Metrics are recorded, they do not stop a module |
| Retry (K1, K2) | a failed attempt is recorded (reasons, `diff.patch`, `feedback.txt`, tag `m<no>-a<k>`) and the module starts again from its clean state; after 3 attempts it is left unchanged (`skipped`). The next attempt is told why (4 December, all three approaches): `retry.txt` of the failed attempt (failing tests with their messages in the W2 format, the API differences per operation from `openapi/diff.txt`, a code that does not load, a timeout) goes before its first prompt through `prompts/module-retry.md`; no metric reaches the model, the stopper does not fail on metrics |
| Network (4 December) | a call that cannot reach the API server (`ENOTFOUND`, `ECONNRESET`, overloaded/529, ...; sm01) does not end the run: the attempt's changes, tags and measurement folder are dropped and the same attempt starts again after 5 minutes (`network_retries`); after 5 retries in a run it is invalid as before. Outside module mode such a call still makes the run invalid |
| Resume (K4) | a usage-limit cut restarts the module from its clean state (the cut attempt's tags, Iterative's round tags included, and its measurement folder are dropped, `limit_cuts[]`): after the 5-hour window reopens (`--auto-resume`) or by hand (`--resume-run`, same account, window at most 10 %). After a crash of the engine (`run.json` still `running`, no Claude Code container of the run alive) `--resume-run` also continues: the cut-off attempt runs again under the same number, its tag (Iterative: and the tags of its rounds), measurement folder and `run.json.tmp` are removed and `resumed_after_crash` records the discarded calls (not measured) |
| End | full measurement of the final code (both sets, D18, compare.py; tag `final`) and the success rule |

Every module's test subset is copied from the run's protected copy of the tests and gets its own hash file
(`test-hashes.json`, each hash checked against the run's full set); `--resume-run` keeps the settings of the start
(image and its id, effort, compaction window, expected version). `module_call` gets the module (`no`, `name`, `paths`,
`attempt`, `retry_feedback`, `position`, `of`; `common.retry_prefix` builds the note from it), its stopper tests (`tests`, `tests_dir`, `hashes`),
`test_command` (Multi-Agent: the same feedback command; write `tests_dir` as `tests` and `tests_before` into its
config, `feedback_tests.py` reads `tests_before`) and `state_dir`. Single: one call per attempt
(`prompts/single-module.md`). Iterative (K10): one new session per attempt with the rules of W4/W5 inside it (at most
4 calls and 3 rounds that change the module; every round measured with the module's feedback tests and accepted by
the stopper's rule (tests, API, measurable metrics), not by the metrics (decision of 30 November after pilot-im01;
the Week 5 rule is recorded as `metric_rule` and decides nothing); a rejected round reverted to the last accepted
version with the W2 feedback; `prompts/iterative-module-round-1.md`, `-round-n.md`; tags `m<no>-a<k>-r<n>`); the
module ends on its last accepted version and the stopper checks it.
Multi-Agent provides `MODULE_HOOKS` in `run_multiagent.py`. Its Analyzer runs once before the loop; a module whose
section is missing, incomplete or empty is asked for once more in a call of its own (`analyzer-retry-mNN`, listed in
`findings.retries` of `run.json`) and skipped as `analyzer_missing` if that gives no section either. If no module at all
has a usable section, nothing is asked again and the run is invalid. The Reviewer's verdict is read behind the hand-back
frame of Claude Code (`reviewer_verdicts`).

## Dashboard

```bash
python experiments/dashboard.py            # opens http://localhost:8765
```

**Pipeline Graph** (menu, or http://localhost:8765/graph): the whole process from the dataset to the report as an
interactive graph: click a box to open it, filter by approach, or play the step-by-step walkthrough. The page is
`experiments/pipeline-graph.html`, a single file with no outside libraries.

A local, read-only page for the runs under `results/experiments/`, made to be read by someone who does not know the
engine:

- **Menu bar at the top** (it stays in view): **Guide** (opens beside the page; a five-point quick start, then every
  term, outcome and rule as a closed card; `?` buttons jump to the right card), **Metrics**, **Code Quality Analyzer**,
  **Experiment Runs** and **Refactoring Comparison**. Every field explains itself on hover; "Explanations" hides the
  short help lines; the theme button switches between auto, light and dark. Test code is shown in colour.
- **Code Quality Analyzer:** what the analyzer measured in a starting code (pick the full code or the pilot code):
  how it works in four steps, size, the five metrics, code smells by type with every place they occur (file, function,
  line), every module sorted by smell density, the tests at the start (and the ones that already fail), tool versions.
- **Experiment Runs:** one tab per approach; the run list stays in view while a run scrolls.
- **Metrics page:** one metric at a time: what it means (question, analogy, before/after example, tool, threshold),
  its average change per approach, and its start value, result and percent change in every run.
- **One run** (tabs Overview, Tests, Rounds and calls): a plain-language summary of what happened, "What the refactoring changed" (files and lines, size,
  functions created or removed, every metric as a sentence with its percent change, smells by type), the quality metrics as a table and as one small chart per
  metric (start, round 1, best, last), the rounds, the Claude calls, a timeline, and a live view of a running call.
- **Tests:** every test case of a measurement (choose the final check or a round), its result at the start and now,
  filters (problems, all, changed, passed), search, and on click the test code (`dataset/lms/tests/<set>/`), what the
  test checks (requirement, input, expected, from `dataset/lms/tests/cases/*.md`) and why it failed. The error text
  comes from the JUnit reports or the pytest logs (shown in red, with the failing line of the test code marked), which are not committed, so it is shown only on the computer that ran
  the run.
- **Comparison:** outcomes, success rate, mean change of the five metrics, cost, Claude time and window per approach,
  as a table and as charts; trial runs can be shown or hidden.

It never writes a file, listens on 127.0.0.1 only and needs only the standard library (no Docker).
