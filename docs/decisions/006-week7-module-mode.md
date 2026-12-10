# 006 – Week 7: module-by-module runs with a stopper

**Date:** 2026-11-30, updated 2026-12-04, 2026-12-07 and 2026-12-08
**Status:** Accepted (Nisa, 8 December 2026, after İlay's review). Decisions K1–K11 were taken on 29 November 2026 (Week 7 task document, Nisa); the module-mode engine was merged in PR #165–#174 (package A). The round acceptance of Iterative in module mode was decided by Nisa on 30 November after the pilot pilot-im01 (M-d) and applied in PR #177. The retry note (M-e) came with PR #193 on 4 December. The OpenAPI rule in the module prompts (4 December) is recorded in the addendum of 2026-12-04 to [`005`](005-week6-multiagent.md) and only referred to here (M-f).

The IDs K1–K11 in this record are the Week 7 decisions of 29 November. They are not the setup-check findings K1–K7 of [`005`](005-week6-multiagent.md).

## Context

After the presentation the instructor asked for the 30,000-line LMS to be refactored **module by module with stoppers** instead of in one piece. Week 7 therefore replaces the 14 single-piece runs of the 24 November plan with module-by-module runs of the three approaches. The approaches themselves do not change: the stopper runs in the engine, outside the model, and is the same for all three.

Not changed and inherited: the success rule of [`003`](003-analyzer-and-success-rule.md) (D17–D21), W1–W3 and the rules for failed and invalid runs of [`004`](004-week5-single-iterative.md), and the token measures of [`005`](005-week6-multiagent.md) (compaction window, pause and continue, the shell rule; see K8).

The engine is `experiments/run_modules.py` and `experiments/modules.py` (PR #165), with Iterative (PR #166) and Multi-Agent (PR #168) on top; [`../../experiments/README.md`](../../experiments/README.md), section "Module mode", describes it. This record is the reference for the decisions it implements.

## Decision

### Decisions of 29 November (K1–K11)

| # | Decision | Reason | In the engine |
| --- | --- | --- | --- |
| K1 | A module that does not pass its stopper is tried again **at most twice** (3 attempts in total), each time with the same approach from the module's clean state. After the third failure the module is left unchanged and recorded as `skipped`. | Unlimited retries would turn Single into Iterative by the back door and risk endless loops and quota use. The failure rate is a finding in itself. | `MAX_ATTEMPTS = 3`, tags `m<no>-a<k>` (#165). Since #193 a retry starts from the clean code but is told why the previous attempt failed (M-e) |
| K2 | Every failed attempt is recorded: failing tests, error messages, whether the API changed, which metric got worse, the diff. "Why did it fail" is answered from the records after the run. The code is never fixed by hand. | The failure analysis becomes a section of the report. | `diff.patch` and reasons per attempt (#165); `feedback.txt` with the error messages, a record only (#171); `retry.txt`, the part that goes to the next attempt (#193, M-e); `openapi/diff.txt` with the API differences per operation (#193); `scripts/module_failures.py` builds the table (#172) |
| K3 | **Stopper:** the feedback tests in the module's scope, the analyzer and the OpenAPI check. **At the end** (after the last module): the full feedback set, the full held-out set, the D18 repetitions and `compare.py`. | The held-out set must not take part in any decision; used in the stopper it would no longer be an independent check. | Metrics are recorded at the stopper but do not stop a module (#165) |
| K4 | Every stopper is also a **resume point**: if the quota runs out the run stops there and continues with the same module when the window reopens. | Removes the quota problem of the single-piece runs. | `--auto-resume`, or `--resume-run` by hand (same account, window at most 10 %); the cut module restarts from its clean state (#165, #169) |
| K5 | Target: **5 main runs per approach**. The pilot decides how the 5 runs fit on accounts and days. | Two-sided exact Mann-Whitney test, smallest possible p: 0.10 with 3 runs per group, 0.029 with 4, 0.008 with 5 (2/C(6,3), 2/C(8,4), 2/C(10,5)). After the Holm correction a significant result is only possible with 5. | — |
| K6 | The three single-piece trial runs on the final code (`scale-s01`, `scale-i01`, `m01c`) stay in the records. | "Whole project at once" against "module by module" becomes an additional finding. | `scripts/compare_modes.py` (#172) |
| K7 | All three approaches stay selectable in the system. | The comparison is the scientific contribution of the study (decision of 25 November). | — |
| K8 | The token measures stay, in all three approaches: compaction window 200,000, pause and continue, the read-only shell rule ([`005`](005-week6-multiagent.md), addendum points 4–6). Multi-Agent per module: see K11. | `scale-m01` was cut by the usage limit; with compaction `m01c` fitted into one window. If the rules changed between runs the comparison would break. | — |
| K9 | The behaviour check is never skipped. A module without its own feedback tests uses, in this order: (1) the characterization tests that execute it (found by coverage), (2) otherwise the full feedback set at that stopper. Which way was used is recorded. Şevval prepares the mapping. | The analyzer and the API check alone do not see a change of behaviour. | Own and characterization tests, else the full set; the API layer always gets the full set; the e2e tests run with modules 1–14; a `--module-tests` mapping takes precedence (#165) |
| K10 | Iterative's at most 3 rounds are counted **per module**. A stopper retry (K1) is separate: every attempt starts clean and again has at most 3 rounds. | Multi-Agent's Reviewer returns are also counted per module, so both approaches keep equal conditions. | At most 4 calls and 3 rounds that change the module per attempt; every round measured with the module's stopper tests against the best version of the attempt (W1, W4/W5) (#166); the metric part of the round acceptance is removed by M-d |
| K11 | Every module is processed in a **new session**: information passes between modules through files, not through the conversation (all three approaches). Multi-Agent: (1) the Analyzer runs once at the start and writes a findings file per module; (2) Refactoring sees only its module and the findings file; (3) the Reviewer reads the module's changes and sends it back to Refactoring at most 3 times; (4) the pilot measures tokens per role and module; if the Reviewer still spends too much it runs only every N modules (N fixed after the pilot). | In `scale-m01` 97 % of the spending came from the single long Refactoring session (context 661K) and 3 % from the Analyzer *(figures from the 29 November task document; not checked again in the records for this ADR)*. The problem is the growing context, not the number of agents. | One session per module attempt (#165); Multi-Agent `MODULE_HOOKS` (#168); point (3) changed, see M-c below; point (4) still open |

### Additional rules of the module mode

| # | Decision | Reason | In the engine |
| --- | --- | --- | --- |
| M-a | **Stopper scope and order.** The stopper of a module also runs the feedback tests of every module that **imports** it. The dependencies come from the analyzer's import graph (`module_edge` rows of `architecture.csv`). Modules are processed in the order **fewest dependents first** (the module that the fewest other modules import), ties by module number; so the API layer comes early and Core (imported by 28 modules) last. | A change in a module can break the modules that use it; their tests must catch it at that stopper, not only at the end. Starting with the modules that the fewest others import means a change there can break the fewest tests. This answers the open question of the task document (order: Fatima, decided 29 November, wording confirmed 30 November). The wording "fewest dependencies first" in earlier notes is replaced by this rule. | `modules.py`: `stopper_tests`, `processing_order` (#165). Pilot order on modules 1–14: 9, 14, 10, 12, 7, 8, 3, 6, 11, 5, 4, 2, 13, 1 |
| M-b | **Changes only inside the module.** In module mode the model may change only the files of the current module. Changes outside it are undone before the stopper and recorded (`outside_module_changes`). Refactoring across modules (for example moving a shared helper into another module) is therefore not possible. | Keeps every attempt and every retry limited to one module, so a failed module can be reset to its clean state and a passed module is not changed again later. | `Workspace.discard_outside_paths` (#165); Iterative undoes them before every round (#166); Multi-Agent counts reads outside the module only (#168) |
| M-c | **Multi-Agent per module.** (1) The **Reviewer reads the current files of the module** and the test output, not a diff (change of K11 point 3). (2) A module whose findings say `NONE` ("no problem") gets **no call** (`analyzer_none`). (3) A module without a usable findings section (missing, incomplete or empty) also gets no call and is **counted apart** (`analyzer_missing`). Both are recorded as `no_change`; `run.json` has `analyzer_skips` and `analyzer_skip_counts`. | (1) The prompts of module mode give the Reviewer the module's files (`prompts/multiagent-module/reviewer.md`). (2) Decision of 29 November: no call where the Analyzer found nothing. (3) A missing section is a failure of the Analyzer, not a finding of "no problem", and must not be mixed with it. | `prompts/multiagent-module/` and `MODULE_HOOKS` (#168); skip rule (#170). Since #187 a module with a missing, incomplete or empty section is asked for once more, alone (`analyzer-retry-mNN`, listed in `findings.retries`), and only then skipped; the Reviewer verdict is read behind the "[Subagent hand-back]" frame that Claude Code puts in front of a subagent's answer |
| M-e | **A retry is told why (decided 4 December, Nisa, after pilot-mm01).** A failed attempt writes `retry.txt`: the failing tests with their messages (W2 format), the API differences per operation, code that does not load, a timeout. It goes before the first prompt of the next attempt through `prompts/module-retry.md`, in all three approaches (Single; Iterative's first call; the Multi-Agent orchestrator, which passes it unchanged to the Refactoring subagent). No metric reaches the model: the stopper does not fail on metrics. `run.json` records `retry_prompt_sha256`. | In pilot-mm01 all 16 failed attempts were "API changed"; the model did not know why and repeated the same change, and 5 modules were skipped. | #193; the orchestrator sentence is in the change of M-f |
| M-f | **OpenAPI rule in the module prompts (decided 4 December, option (b)).** The module prompts of all three approaches carry the same paragraph: the REST API includes its OpenAPI schema and what has to stay the same in it. It names no smell, metric, threshold or test. Details, the fairness options and the consequences: addendum of 2026-12-04 to [`005`](005-week6-multiagent.md). | The stopper required the schema to stay exactly the same, but no prompt said so: in `mm01` 25 of 31 measured attempts failed on "API changed". | Single and Iterative: #196; Multi-Agent: branch `fix/multiagent-module-openapi-rule`, merged as #195 on 4 December |

### Other engine changes of Week 7

- **#169:** each module's test subset is copied from the run's protected copy of the tests and gets its own hash file; before, the full hash list made `run_tests.py` exit with 3 (invalid; found by Nisa on module 5). `--resume-run` keeps the settings of the start (image, effort, compaction window, version).
- **#173:** the starting code is exported without line-ending conversion (LF).
- **#174:** `write_json` tries again when Windows locks `run.json`.
- **#177:** Iterative module rounds are accepted by tests and API only (M-d).
- **#179:** `--resume-run` also continues a run the engine crashed on (`run.json` still "running", no container of the run alive); the cut-off attempt runs again under the same number and does not count as failed.
- **#180:** a check of the module-to-test mapping for the stopper (K9).
- **#181:** before every measurement the engine checks the starting code (`start/`) against a fresh export of the start commit and exports it again if it is damaged (`start_restored` in `run.json`). Found in pilot-sm01 (Single, 30 November), which became invalid because files of the starting copy disappeared; the cause was not found.
- **#184:** `runs.csv` counts the modules and the rounds inside them (columns `modules`, `modules_passed`, `modules_no_change`, `modules_skipped`, `module_rounds`, `module_rounds_rejected`); `measure_s` includes the measurements of the rounds inside the attempts.
- **#193 (besides M-e):** in module mode a call that cannot reach the API server (`ENOTFOUND`, `EAI_AGAIN`, `ECONNRESET`, overloaded/529, …) no longer ends the run: the attempt's changes, tags and measurement folder are dropped and the same attempt starts again after 5 minutes (`network_retries`); after 5 such retries in a run it is invalid as before. Found in `sm01` (3 December), which became invalid after 5 hours. A usage-limit cut after a tagged Iterative round now restarts the attempt the same way (`limit_cuts`).

## Threats to validity

1. **No refactoring across modules (M-b).** Improvements that need a change in two modules at once (a shared helper, removing duplication between modules, moving a function to the module where it belongs) are not possible in module mode. Duplication between modules and the architecture metrics can therefore improve less than in a single-piece run. The comparison with the single-piece trial runs (K6) shows the effect only for one run each and is not a statistical result.
2. **The order and the stopper scope depend on the starting import graph (M-a).** The graph is read once from the baseline; if a module's imports change during the run, the order and the tests of later stoppers are not recomputed.
3. **Round acceptance differs between the modes (M-d).** In module mode Iterative accepts a round on tests and API only, while the single-piece runs of Weeks 5–6 (`pilot-i01`, `scale-i01`) also required that no primary metric got worse. The Iterative rounds of the two modes are therefore not accepted by the same rule; the comparison of the modes (K6) must state this.
4. **More smells from split functions.** In module mode a round that raises S03 (long parameter list) is no longer reverted, so the smell count of Iterative can rise in modules where Single would show the same rise. This is reported as a finding (the S03 trend), not hidden; the success rule at the end of the run (ADR 003) still counts it.
5. **Prompts changed after results were seen (M-e, M-f).** The retry note and the OpenAPI paragraph were added after the module pilots, `sm01b` and `mm01`. Runs with and without them are not comparable: `sm01b` stays in the record but is not one of the 5 main Single runs; Single is run again (addendum to [`005`](005-week6-multiagent.md), point 4).
6. **The retry note gives Single information it did not have before (M-e).** A Single retry now sees the failing tests and API differences of the previous attempt. This is the same for all three approaches and contains no metric, but it is more than "one prompt, one pass"; the failure rate of a module therefore depends on the note, and K1's reason ("not Iterative by the back door") holds only because the number of attempts stays at 3.

## M-d: round acceptance of Iterative in module mode (decided 30 November 2026)

**Decision (Nisa, 30 November 2026).** The round acceptance rule of Week 5 (including the primary metrics) is removed in module mode; rounds are accepted on tests and API only. The decision is based on the finding of pilot-im01 (11 rounds were rejected only because of a rise in S03) and was taken before the main runs.

- Inside a module, an Iterative round is accepted like a stopper: no regression in the module's stopper tests and an unchanged OpenAPI schema. There is no metric gate inside the round.
- The success rule (ADR 003, D17–D21) does **not** change: at the end of the run the metrics of all three approaches are judged the same way with `compare.py`, and a rise in smells shows there.
- The S03 trend is reported as a finding.
- In module mode Iterative keeps the **last round that passes the tests and the API check**; rounds are not compared by metrics (PR #177). In the single-piece mode (`run_iterative.py`) the W1 rule applies unchanged.
- The Week 5 metric rule is still computed and recorded per round (`metric_rule`: accepted, reasons), but it decides nothing.
- In module mode the field `best_round` of `run.json` shows the **last accepted round, not the best round**. The analysis must read the field with this meaning.
- The engine change (#177) and the resume fix (#179) were merged before the main runs. The pilot pilot-im01 was run with the old rule.

**Reason.** In module mode the metric gate existed only in Iterative: Single has one call per attempt and the Multi-Agent module call is not measured per round (`run_multiagent.py`, `module_call`: "it does not commit or measure"); the stopper of all three approaches does not stop on metrics (K3). So the gate worked against Iterative only. In addition the model cannot see why a round was rejected (W3: no analyzer output, no quality hints), so it repeated the same change (module 3).

**Finding that led to it (pilot-im01, Iterative, pilot code `ce03f54`, modules 1–14; source: `results/experiments/pilot/iterative/pilot-im01/ozet.md`, section 3).** The run was valid and successful: 9 modules passed, 5 stayed unchanged (modules 9, 12, 3, 5, 13), none was skipped. In all 11 rejected rounds the only reason was "worse: smell_count". The cause is S03 (long parameter list, Ruff PLR0913): the model splits long functions (S01) into helpers that take many parameters. No rejected round had a test regression or an API change; the other four primary metrics improved in all of them (in module 9 duplication and MI stayed "same"). The same effect was seen in Week 5 (`pilot-s01b`, `no_improvement`, S03 39 → 43).

**Effect in the pilot.** If Single made the same change, the module would keep it; in Iterative it was reverted. The first-round changes of 5 modules (20 files, +1,227 / −836 lines) stayed out of the code only because of the metric gate. In module 3 the second round repeated the first one exactly (the diff between `m03-a1-r1` and `-r2` is empty).

**Options considered (Fatima, 29 November):** (1) keep the rule and record it as a threat to validity; (2) change it. Option 2 was chosen in the form above: the gate is removed inside the rounds, not loosened with a smell threshold, and ADR 003 stays unchanged because its success rule applies to the end of the run.

## Records

- `run.json` of a module-mode run has `mode: "modules"`, the order, `max_attempts`, and per module its attempts and, for Iterative, its rounds (`modules[].attempts[].rounds`).
- In `runs.csv` the columns `code_rounds`, `accepted_rounds` and `rejected_rounds` count only the stopper measurements in module mode. The modules and the rounds inside them have their own columns since #184 (`modules` … `module_rounds_rejected`). Rows written before #184 have these columns empty (for example `pilot-im01` and `pilot-sm01b` in `results/experiments/pilot/runs.csv`); for them the counts are taken from `run.json` (pilot-im01: 14 modules, 9 passed, 5 unchanged, 26 rounds, 11 rejected).
- `best_round` in module mode is the last accepted round, not the best round (M-d); per round `metric_rule` records what the Week 5 rule would have decided.
- Tags: `exp/<approach>/<run>/m<no>-a<k>` per attempt, `-r<n>` per Iterative round, `final` for the end.

## Alternatives considered

- **Single-piece runs as in Weeks 5–6:** replaced at the instructor's request; the three trial runs stay as a comparison (K6).
- **Unlimited retries per module:** rejected (K1).
- **Held-out tests in the stopper:** rejected; they would no longer be an independent check (K3).
- **Order by `modules.csv`:** considered in the task document's open question; replaced by "fewest dependents first" (M-a, confirmed by Fatima on 30 November).

## Consequences

- The main runs start on the final code (`v0-ai-baseline`, `3bd1412`; baseline `results/baseline/final/v0-ai-baseline-ct`) with the prompts of M-e and M-f. Before the next real Multi-Agent run a new Multi-Agent module pilot on the pilot code checks the changed prompts (addendum to [`005`](005-week6-multiagent.md), point 7).
- The engine (`experiments/`) does not change while the main runs are in progress; a necessary fix stops the runs, and later runs use the new version, which is recorded (Week 7 working rules).
- Runs are started from a PowerShell window opened outside the Claude desktop app: `mm01` stopped when the app updated itself (addendum to [`005`](005-week6-multiagent.md), point 8).
- N of K11 point 4 and the account and day plan of K5 will be added to this record as an addendum.

## Addendum (2026-12-04): module-mode pilots and first runs on the final code

Source: `results/experiments/pilot/runs.csv`, `results/experiments/runs.csv`, `results/experiments/multiagent/mm01/NOTE.md` and the `run.json` of each run. Start: pilot code `ce03f54` (modules 1–14, 83 smells at the start) or final code `v0-ai-baseline` (29 modules, 360 smells). None of these runs had the prompts of M-e and M-f.

| Run | Code | Account | Outcome | Modules | Smells start → end | Note |
| --- | --- | --- | --- | --- | --- | --- |
| pilot-im01 | pilot | exp-1 | success | 9 passed, 5 unchanged, 0 skipped | 83 → 78 | Old round rule (before M-d) |
| pilot-sm01 | pilot | exp-1 | invalid | — | — | Starting copy damaged while the computer slept (#181) |
| pilot-sm01b | pilot | exp-1 | no_improvement | — | 83 → 95 | The other four primary metrics improved |
| pilot-mm01 | pilot | exp-4 | no_improvement | 8 passed, 1 unchanged, 5 skipped | 83 → 104 | All 16 failed attempts "API changed"; resumed after a crash (#179) |
| sm01 | final | exp-1 | invalid | 15 of 29 passed before the end | — | Network error after 5 hours (#193) |
| sm01b | final | exp-1 | success | 29 passed | 360 → 343 | Without the M-e/M-f prompts; stays in the record, Single is run again |
| mm01 | final | nisa-max | stopped by hand | 6 passed, 7 skipped, 1 unfinished (of 14 reached) | — | No final measurement, no row in `runs.csv`; 25 of 31 measured attempts "API changed" |

The three no_improvement runs failed the success rule only on the smell count; in each of them the other four primary metrics improved and there were no regressions. Together with M-d this supports reporting the S03 trend as a finding of all three approaches (threat 4).

## Addendum (2026-12-07): when the mutation score is measured

Decided by Nisa on 7 December 2026, before any mutation result of a main run; recorded in [`docs/testing.md`](../testing.md) ("Mutation score").

- **Search and Reports** (simple and medium level) are measured on the final tag of every valid main run (about 45 minutes each). Valid runs that are not main runs (sm01b, threat 5) are not measured for the analysis.
- **Reservations** (complex level) is measured only on the starting code and on the last valid main run of each approach: the **5th valid main run** (repetition 5) whatever its outcome, or the last valid main run if an approach ends with fewer than five. The run is fixed by this order before any result is seen; choosing only successful runs would select by result.
- The starting-code measurement of Reservations is **repeated** without the computer going to sleep: the first one ran through about 4 hours of sleep, and some of its 61 timeouts may come from it. The repeated value is the reference of the comparison.
- Statistics: the complex level has one value per approach, so it is reported descriptively; no statistical test is run on it.
- Measurements run at night on a computer that runs no experiment, with sleep turned off and the computer on power.

Reason: a complex module is too slow to measure after every run. On the starting code Loans took 9 hours and its backup Reservations about 4–5 hours, because most tests reach these modules and mutmut runs every such test for each mutant; Search and Reports took 41–48 minutes ([`results/check/week7/mutation/`](../../results/check/week7/mutation/README.md)). The other options in #200 were feedback tests only for the complex module and leaving the complex level out as a deviation.

## Addendum (2026-12-08): one run per approach

**Decision (Nisa, with the team, 8 December 2026).** K5 (five main runs per approach) is given up. Getting one valid run took about a week for Multi-Agent and for Iterative (Multi-Agent: four module-mode runs from 29 November to 7 December, 99.93 USD at list price; [`results/analysis/week7/multiagent-week7.md`](../../results/analysis/week7/multiagent-week7.md)), and the analysis has to fit into Week 8. The study becomes a comparison of **one run per approach**, with the repeated Single runs as a measure of run-to-run spread. No further main runs are made.

### Runs of the analysis

Each approach is represented by its **first valid main run** (rule: the lowest repetition number among the valid main runs started from `v0-ai-baseline` with the prompts of M-e and M-f), chosen by this order before the comparison was made. For Iterative and Multi-Agent it is their only valid main run. Single's other valid main runs give the range of a repeated run (minimum to maximum).

| Run | Approach | Role in the analysis | Account | Outcome | Modules passed / skipped | Smells start → end | Note |
| --- | --- | --- | --- | --- | --- | --- | --- |
| sm02 | Single | run of the analysis (repetition 1) | exp-1 | success | 29 / 0 | 360 → 340 | |
| sm03 | Single | Single range | exp-1 | success | 29 / 0 | 360 → 325 | |
| sm04 | Single | Single range | exp-1 | success | 29 / 0 | 360 → 352 | |
| sm05 | Single | Single range | exp-1 | failed | 29 / 0 | 360 → 344 | 1 confirmed held-out regression (T-ILL-25-b, module 18) |
| im01 | Iterative | run of the analysis | exp-2 | success | 29 / 0 | 360 → 341 | Records in #213 (its commit title is wrong: it names a prompt change) |
| mm03 | Multi-Agent | run of the analysis | nisa-max | success | 29 / 0 | 360 → 354 | Two usage-limit cuts (modules 14 and 25), restarted from the clean state (K4) |
| pilot-mm02 | Multi-Agent | pilot, not in the analysis | exp-4 | no_improvement | 6 / 0 | 83 → 96 | Pilot code `ce03f54`; checks M-e and M-f before mm03; records in #214 |

`sm01b` stays out of the analysis (threat 5); `stats.py` and `functional.py` leave it out through `stats.NOT_MAIN_RUNS` (#212). None of the three runs of the analysis had a failed stopper attempt.

### Consequences

- **Statistics.** The run-level tests of [`docs/metrics.md`](../metrics.md), section 5 (Kruskal-Wallis, Mann-Whitney with Holm, bootstrap intervals, Cliff's delta between approaches) need several runs per approach and are not reported. The comparison is descriptive: each approach's run against Single's range. Module-level tests over the 29 modules (before and after within a run; the three approaches paired by module) are reported as exploratory, because the modules are not independent. Section 5 of `docs/metrics.md` and `scripts/stats.py` are to be changed accordingly (follow-up; neither is changed by this addendum).
- **Mutation score.** Replaces the "5th valid main run" of the addendum of 7 December: Reservations is measured on the starting code and on **sm02, im01 and mm03**; Search and Reports on the same three runs. Search and Reports of sm03–sm05 are optional, for Single's range. `docs/testing.md` is changed accordingly.
- **K5, account and day plan.** No longer needed; the accounts used are in the table above.
- **K11 point 4 (Reviewer only every N modules).** Closed without applying N: in mm03 the Reviewer read about 12 % of the context of the module calls and sent 4 of 29 modules back to Refactoring ([`multiagent-week7.md`](../../results/analysis/week7/multiagent-week7.md)). The Reviewer ran on every module.
- **Engine changes during the main runs.** #205 and #206 (Multi-Agent only: the Analyzer call and the shell check) and #207 (all approaches: a `cd` inside `/work` is allowed between read-only shell commands) were merged on 6 December, after sm02–sm04 and before sm05, mm03 and im01. According to #207, none of the earlier `run.json` files had a command with `cd`, so the rule did not decide anything in sm02–sm04.
- **Rubric (decided by the team on 8 December).** The sampling recorded in `docs/metrics.md` (3 requirements from each module) gives 29 × 3 × 4 = 348 units. Without `--own-module` a unit also contains the code of the other modules its tests call (460–1,255 lines for module 9 on the starting code), too much to score by hand. All units are therefore taken with `--own-module` (the module's own code only). LIB-API-04 was replaced by LIB-API-03 in a new draw of module 14 (İlay, 8 December; recorded with the sample); the number of units does not change. Two layers:
  - **Human raters:** Fatima and Işıl, blind and independent of each other; they read the code themselves and ask no AI tool during scoring. Sample by level: both simple modules, 4 medium and 4 complex modules drawn at random, 1 requirement each, the module's own code only (`--own-module`); 10 requirements × 4 versions (starting code, sm02, im01, mm03) = 40 units of 9–504 lines, 7,199 lines per rater. Agreement: Cohen's kappa. The 10 requirements are drawn from inside the LLM sample, so the 40 units are scored in both layers.
  - **LLM judge:** the full sample of `docs/metrics.md` (3 requirements per module, 4 versions; 348 units), with `--own-module`, the same unit definition as the human layer, the same rubric, **Claude Opus 5.5** in Claude Code (the code was written by `claude-sonnet-5-5`). The judge sees only the coded package, not the version names. Its agreement with the human raters is measured on the 40 shared units. The judge only adds scores; it changes no measurement and no record of the runs.
  - Recorded with the sample: the seed, the `--own-module` choice, the judge's model and prompt, and the total lines per rater (from `units.csv`) before scoring starts. İlay prepares the package and holds the key, so she is not a rater.

### Additional threats to validity

7. **One run per approach.** A difference between approaches cannot be tested; it is only compared with Single's range over four runs. The run-to-run spread of Iterative and Multi-Agent is unknown.
8. **Different accounts and computers.** Single ran on exp-1, Iterative on exp-2 and Multi-Agent on nisa-max, each on its own computer with its own build of the Docker image. Model (claude-sonnet-5-5), effort (high) and Claude Code version (2.1.308) are the same in all three. The number of usage-limit cuts depends on the account.
9. **The shell rule changed between runs** (#207, see above).
10. **The LLM judge is from the family of the model that wrote the code** (Claude Opus 5.5 judging code of Claude Sonnet 5.5); a judge of another vendor needs an account the team does not have. Its scores are reported next to the human scores and are not used without them. *Changed on 9 December 2026 (addendum below): no human scores exist; the judge's scores are the only rubric scores (threat 11).*

## Addendum (2026-12-09): rubric scored by the LLM judge only

**Decision (Nisa, 9 December 2026).** The human layer of the rubric (addendum of 8 December) is dropped: the raters do not have the time to read the 40 units (7,199 lines each) themselves. The rubric is scored **only by the LLM judge**, Claude Opus 5.5, through `scripts/rubric.py judge` (no tools, empty working folder, coded package, model and prompt recorded), on all 348 units. Scores are not given in a chat or by hand-run sessions outside the script, so every score has the same prompt, model and record.

- **Consistency of the judge instead of agreement of raters.** The 40 units of the human sample (`rubric.py human` and `subset`, as recorded) are scored a second time by the judge in separate calls (`rubric.py judge` on the subset package, into its own output folder). Cohen's kappa between the two passes (`rubric.py kappa`) is reported as the **judge's self-consistency**. It is not inter-rater reliability and is not called so.
- **Reporting.** Rubric results are reported as "scores of an LLM judge (Claude Opus 5.5)", never as human scores. No human score exists, so the judge's agreement with human raters is not measured.
- Fatima and Işıl have no rubric task. İlay runs the judge and keeps the key as before.

### Additional threats to validity (rubric)

11. **No human scores.** The design and logic rubric rests on one LLM judge only. Its scores are not checked against human raters, and the judge is from the family of the model that wrote the code (threat 10). The rubric result is therefore the weakest result of the study and is reported as such.
