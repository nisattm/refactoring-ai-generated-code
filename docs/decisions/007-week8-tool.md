# 007 – Week 8: the working refactoring tool

**Date:** 2026-12-14
**Status:** Proposed (İlay's draft for the team's review). It records the decisions of the Week 8 plan (Nisa, 9 December 2026) and the ones taken while the tool was built (13–14 December), with the PR or person that took each one. Where a value was not measured, it says so.

## Context

After Week 7 the study has a refactoring engine for one fixed code base, the LMS: three approaches, module by module, with a stopper ([`006`](006-week7-module-mode.md)). Week 8 turns it into a tool for **any Python code**: the user pastes code or opens a `.py` file or a zip, sees an evaluation within seconds, starts a quick refactoring with one approach, and can compare the three approaches in the background.

The tool is not an experiment. Its results are not part of the Week 7 results, are never written to `runs.csv` or the cost log, and its light measurement does not replace the full measurement of the experiments (plan, risk 10; `tool/refactor/README.md`). What it reuses from the study is the engine's logic and the analyzer's definitions. Where the tool differs from the experiments, this record names the difference, so that no tool number is read as an experiment number.

The contract between the parts is [`docs/tool-api.md`](../tool-api.md) (Işıl, #244). Code: `tool/server` (service, Işıl), `tool/refactor` (engine, Fatima), `tool/testgen` (test generation, Şevval), `tool/analyzer` (evaluation, İlay), `tool/ui` (screens, Nisa), `tool/samples` (trial code, İlay, #243).

## Decision

### Inherited and not changed

- The approaches' engine code of Week 7 (`experiments/`) stays as it is; the tool imports its general parts and has its own entry point (plan; `tool/refactor/README.md`).
- The analyzer's definitions of the five primary metrics and of the counted smells (ADR 003, D8–D10, D20), and the D20 thresholds for "worse" and "better".
- From ADR 006: at most 3 attempts per module (K1), a retry that is told why the previous attempt failed and never a metric (M-e), no metric gate inside Iterative rounds (M-d, #177), and the order in which modules come after the modules that import them.

### T1 – Where and what (plan, Nisa, 9 December)

A local web application with Docker, not opened to a server, separate from the experiment dashboard. Python only, because the analyzer, the test generation and the stopper are Python-specific. Claude is called with the token file of the computer the tool runs on (`.env`; it is never committed, never sent to anyone).

### T2 – Modes

| Mode | What runs | Plan's target (500 lines) | Measured |
|---|---|---|---|
| Evaluation | the analyzer, no Claude | seconds | about 3 s for one trial file and for the 4-module trial project, start of the container included (İlay, 13 December, T3) |
| Quick refactoring (default) | one approach, default Single; tests generated at the same time | 2–3 min | Single through the service: `order_pricing.py` (306 lines) 2 min 55 s, `gradebook.py` (502 lines) 3 min 10 s, both accepted with all generated tests passing; more than half of it is the test generation; one run each (Nisa, 14 December, `docs/tool-demo.md` section 3, #264). On 15 December (Nisa, real engine through the service, one run each): the 4-module trial zip, Single on the 3 suggested modules, 3 min 6 s, all accepted |
| Comparison (on request) | the three approaches in parallel, in the background, the same tests | about 10 min | `order_pricing.py`, 15 December (Nisa, one run): 5 min 1 s in all, the tests generated once (59 kept, coverage 99.6 %); refactoring time without the wait for the tests: Single 47.5 s, Iterative 71 s, Multi-Agent 73 s (Reviewer approved); all three accepted |
| From the cache | a result run before | at once | – |

A zip is not refactored as a whole by default: the evaluation suggests the 3 modules with the highest problem score (T4) and the user may change the choice.

### T3 – Evaluation: the study's analyzer in a general mode (`tool/analyzer`, İlay)

The evaluation runs the measuring parts of `scripts/analyzer` unchanged (AST scan, Radon, complexipy, Ruff, jscpd; the same rules, thresholds and "counted once per S-ID, file and unit"). Left out, because they belong to the LMS:

| Experiments | Tool | Reason |
|---|---|---|
| LMS module mapping | every file is a module, named by its import path | no mapping exists for unknown code |
| S22: imports outside the LIB-TECH-02 list | not counted; an import that cannot run is the problem `unsupported_import` | the list (FastAPI, SQLAlchemy, `lms`, …) is the LMS's; on other code every own absolute import would count (5 false findings in the clinic trial project) |
| S03 route handlers reported separately | no split | FastAPI-specific |
| S10 from Pylint R1702 | from the AST, counted as Pylint 4 counts it | Pylint took 24 s on the LMS for this one rule; the AST version gave Pylint's result on all 2,827 functions of 8 random files (314 flagged, the same nesting values) |
| PyExamine, Vulture, LIB-TECH cases | not run | secondary results, and slow |

Check (13 December): on the whole LMS the evaluation gives the same five primary metrics and the same 360 counted smells as the frozen baseline measurement `results/baseline/final/v0-ai-baseline`.

**Consequence:** the tool's `smell_count` is a different count from the experiments' `smell_count` and is not compared with it (`docs/tool-api.md`, 3.1).

### T4 – Problem score, version 1 (İlay)

A simple, explainable sum on the analyzer's values (`docs/tool-api.md`, section 7; `tool/analyzer/score.py`):

```
function = cc + cognitive / 2 + 3 × smells of the function + duplicated lines in the function / 5
module   = Σ max(0, function − 5) + duplicated lines outside functions / 5 + 3 × smells outside functions
```

The parts are returned with the score (`problem_score_parts`), so the screen can say why a function is listed. `problem_score_version` changes with the formula.

Tried on the trial code (13 December): the clinic modules come out as scheduling (70) > billing (41) > reports (35) > models (25), the order expected when the code was written; seven other sets of coefficients gave the same order and the same first three functions. The duplication weight is not tested by this, because the clinic project has no duplication. The score orders code for the user; it is not a quality measure and is not used in any comparison.

### T5 – Behaviour check: generated tests and the public interface (plan; Şevval, Fatima)

- Characterization tests are generated from the original code: Pynguin first (its own image, Python 3.10, 60 s), then Claude for the public functions Pynguin left uncovered. If Pynguin produced no tests, Claude writes tests for every public function (plan B, shown on the screen). The test call is separate from the refactoring and the refactoring model never sees the tests (`tool/testgen/README.md`).
- A generated test is kept only if it passes twice on the original code; assertions on internal details (type names, private attributes) are removed.
- The stopper runs the module's tests and the tests of the modules that import it, without network, and compares the public interface with the original instead of the OpenAPI check of the LMS (`tool/refactor/signatures.py`).
- A module accepted without any test file is marked `no_tests` and must not be shown as verified. The threshold for `coverage_warning` is open (proposal 60 %, Şevval).

### T6 – A worse metric is a warning, not a rejection (Fatima, 13 December)

`metrics_worse` is in `RunResult.modules[].warnings`, not a reason to reject (`docs/tool-api.md`, 3.4). The reason is the finding of Week 7 that led to #177: when the model splits functions, S03 rises and sound changes were rejected, and the model, which does not see the metrics, could not correct it. The D20 thresholds decide what "worse" means.

**Difference from the experiments:** in ADR 003 a worse primary metric makes a run unsuccessful; in the tool the user sees the warning and decides.

### T7 – Light measurement instead of `compare.py` (plan; Fatima; `compare.py`: İlay's proposal, accepted by Nisa on 14 December)

Per module, before and after: the five primary metrics and the smell counts, from one measurement of the code; no LMS tests, no D18 repetitions. The plan had `scripts/compare.py` "working with the generated test set". It is not written for the tool: of what `compare.py` does, the metric part (better, same or worse past the D20 thresholds) is already in the engine (`tool/refactor/runresult.py`, `worse_metrics`), and the test part is the stopper's run of the generated tests; its other parts (the LMS test sets, the D18 repetitions, the OpenAPI hash, `run_successful`) belong to the experiments. The per-module duplication is the per-file definition of ADR 003, addendum 1, not the project's `duplication_pct`. Since 15 December the engine measures with the evaluation's analyzer (T3, `tool/analyzer/evaluate.py --functions`; Nisa, after İlay's question to Fatima): a module's "before" is the same as on the evaluation screen (checked on the trial project: the same five metrics and smell counts for all four modules). Before, it copied the code into an `lms/` package and ran `scripts/analyze.py`, which still counted S22 and Pylint's S10.

### T8 – Multi-Agent's light mode (plan; Nisa, 13 December)

No separate Analyzer call: the findings of the evaluation go to the model instead, and only places: the smells (ID, name, function, line) and CC and cognitive complexity of the hotspot functions. The Reviewer sends back at most once. Neither the problem score nor the module's metrics (mean CC, MI, duplication %, smell count) are shown to the model: a number that names no place to change only pushes the model to lower the number (for example by splitting functions, which raises S03). Merged in #256; the engine reads the findings from the `Submission` (`--findings`); the module metrics line was removed in #267 (İlay's proposal, Nisa, 14 December). Duplicated line ranges as findings would name places; they are left for after the demo.

**Difference from the experiments:** in the experiments the model saw no analyzer output (ADR 004, W3). In the tool's light mode it does; [`tool/refactor/README.md`](../../tool/refactor/README.md), "Multi-Agent light mode", lists this and the other differences from the experiments' Multi-Agent.
### T9 – Models (plan)

Default Claude Sonnet 5.5, the model of the experiments; Haiku 5.5 as "fast"; Opus 5.5 selectable. The service maps the names to model IDs (`docs/tool-api.md`, open point).

### T10 – Cache, history and versions (plan; Işıl, Fatima)

The same code, modules, approaches and model on the same engine and prompts give the cached result (`tool/server/app.py`, `cache_key`). `engine_version` and `prompt_version` are hashes over the code a result depends on (the engine, the experiment code it imports, the analyzer, the test generation; #255), so a change marks old results `outdated` instead of deleting them. Jobs and results stay in the application's data folder (`.work/tool`), are not committed and are not experiment results.

### T11 – Limits (`docs/tool-api.md`, section 8; proposal)

One file at most 1,000 lines (checked by the service), a zip at most 10,000 lines, the selected modules at most 3,000 lines, at most 3 containers at once. When the usage limit is reached, a job waits (`waiting_quota`) and continues when the window opens (Işıl).

## Consequences

- **No tool number is an experiment number.** Smell count (T3), duplication per module (T7), the acceptance of a worse module (T6) and what the Multi-Agent model sees (T8) differ from the experiments. Results of the tool are not reported as results of the study; when the tool is shown next to the Week 7 results, the screen and the presentation say so.
- The evaluation reuses the analyzer's code, so a change of the analyzer changes the tool (the engine's `engine_version` covers `scripts/analyzer`).
- The problem score is checked only on the trial code; a code base with duplication would test its duplication weight.
- **Open points:**
  1. ~~The engine measures with `scripts/analyze.py` and an `lms/` copy (T7).~~ Closed on 15 December: the engine measures with `tool/analyzer` (T7).
  2. The service runs the evaluation by default (`TOOL_ANALYZER=auto`: in Docker on the computer); its own tests switch it off (`tool/server/tests/conftest.py`). Işıl was told on 14 December (Nisa); her review of the PR confirms it.
  3. A zip whose files sit directly in a package folder at the zip's top (`__init__.py` at the root): module names start below it, as in the engine (`codemap`), so the project's own absolute imports with the package name are not found in the import graph (S18 and `imports` can miss edges).
  4. `coverage_warning` threshold (Şevval). The times of Iterative, Multi-Agent and the comparison through the service were measured on 15 December (table in T1).
  5. After the demo: duplicated line ranges as findings for Multi-Agent (T8).
