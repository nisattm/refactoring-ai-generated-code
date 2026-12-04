"""Module mode (Week 7, decisions K1-K11 of 29 November): the starting code is refactored module by module, and a
stopper checks every module before the next one starts. The loop, the stopper, the retries and the resume points are
the same for the three approaches; only two steps belong to an approach (``Hooks``):

- ``prepare(run)``: once before the loop (Multi-Agent: the Analyzer writes one findings file per module);
- ``module_call(run, module)``: the Claude Code call(s) for one attempt at one module, always in a new session (K11).

    python experiments/run_modules.py --approach single|iterative|multiagent --start-ref <ref> --baseline <folder>
        --account <label> --run-id <id> --window-pct <0-10> [--auto-resume] [--module-tests FILE] [options]
    python experiments/run_modules.py --approach <a> --run-id <id> --resume-run --account <label> --window-pct <0-10>

For each module, in the order of ``modules.processing_order`` (fewest dependents first):

1. the workspace is committed (the module's clean start) and ``module_call`` runs;
2. changes outside the module's paths are undone and recorded (outside lms/ already by every call, W3);
3. nothing changed in the module: recorded as ``no_change``, next module;
4. the stopper (K3) measures the code with the feedback tests of the module and of the modules that import it
   (``modules.stopper_tests``, K9), the analyzer and the OpenAPI check; it passes when no test that passed at the start
   fails (two repetitions, D18), the API is unchanged and loads, and the metrics can be measured. Metrics are recorded,
   they do not stop a module; the success rule (D17-D21) is applied once, at the end;
5. a failed attempt is recorded (K2: failing tests, API, metrics, diff, and the error messages in feedback.txt) and the module starts again from its clean
   state, at most 3 attempts (K1); after the third it is left unchanged and recorded as ``skipped``;
6. every module is a resume point (K4): after a usage-limit cut the module starts again from its clean state, after
   the 5-hour window reopened (``--auto-resume``) or by hand (``--resume-run``).

After the last module: the full measurement (feedback and held-out tests, D18, compare.py) of the final code, and the
outcome by the success rule. Tags: ``exp/<approach>/<run-id>/m<no>-a<k>`` for every stopper attempt and
``exp/<approach>/<run-id>/final``.

Exit code: 0 valid run · 1 invalid run · 2 usage error · 3 run lock not free · 5 stopped by a usage-limit cut.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common  # noqa: E402
import modules as mod  # noqa: E402
from common import EngineError, Run, Workspace  # noqa: E402

MAX_ATTEMPTS = 3                     # K1: the first attempt and at most two more
MODULE_PROMPTS = {"single": "single-module.md", "iterative-1": "iterative-module-round-1.md",
                  "iterative-n": "iterative-module-round-n.md"}


# --- the two approach steps ------------------------------------------------------------------------------------------

class Hooks:
    """What an approach adds to the loop. ``module_call`` returns ``{"status": "ok" | "limit" | "error",
    "invalid": [reasons], "calls": [call numbers], "rate_limit": <of the last call>}``; it must not commit, restore or
    measure (the loop does). ``module`` is the dict of ``module_info``."""

    def prepare(self, run: Run) -> list[str]:
        """Runs once before the first module (not again after a resume). Returns reasons that make the run invalid."""
        return []

    def module_call(self, run: Run, module: dict) -> dict:
        raise NotImplementedError


class SingleHooks(Hooks):
    """Single: one call per module attempt, the module prompt, no tests (the stopper is outside the model)."""

    def module_call(self, run, module):
        text = common.load_prompt(run.prompts, MODULE_PROMPTS["single"])
        prompt = common.retry_prefix(run.prompts, module) + common.fill_prompt(
            text, module_name=module["name"], module_paths=", ".join(module["paths"]))
        call = run.call(prompt, f"single-m{module['no']}", None)
        return {"status": call["status"], "invalid": call["invalid"], "calls": [call["number"]],
                "rate_limit": call.get("rate_limit")}


class IterativeHooks(Hooks):
    """Iterative in module mode (K10, K11): one new session per module attempt and the rules of W4/W5 inside it:
    at most 4 calls and 3 rounds that change the module; after every such round the module's feedback tests (the
    stopper's scope). A round is accepted by the stopper's rule (``stopper_verdict``: tests, API, measurable metrics),
    not by the metrics: decision of 30 November after pilot-im01, where 11 rounds were rejected only because S03 rose,
    and Single and Multi-Agent have no metric gate inside a module. The Week 5 rule is still computed and recorded
    (``metric_rule``), it decides nothing; the success rule (D17-D21) is applied once, at the end, as for the other
    approaches. A rejected round goes back to the last accepted version (the module's start, or the last accepted
    round) and the next prompt gets the fixed sentence and the W2 feedback; stop when 3 rounds changed code, after 4
    calls, or when a later call wrote REFACTORING_DONE and left no regression. The module ends on its last accepted
    version; the stopper then checks it like any other module."""

    def module_call(self, run, module):
        paths, prefix = module["paths"], f"modules/m{module['no']:02d}/a{module['attempt']}"
        best_commit, best_round, best_analysis = run.ws.head(), 0, reference_analysis(run)
        session, feedback, sentence, calls, rounds = None, "", "", [], []
        while True:
            k = len(calls) + 1
            if k == 1:
                text = common.load_prompt(run.prompts, MODULE_PROMPTS["iterative-1"])
            else:
                text = common.load_prompt(run.prompts, MODULE_PROMPTS["iterative-n"])
            prompt = common.fill_prompt(text, module_name=module["name"], module_paths=", ".join(paths),
                                        round=k, max_rounds=common.MAX_CALLS, feedback=feedback, reverted=sentence)
            if k == 1:
                prompt = common.retry_prefix(run.prompts, module) + prompt
            before = run.ws.listing()
            call = run.call(prompt, f"iterative-m{module['no']}-c{k}", session)
            calls.append(call["number"])
            if call["status"] == "limit" or call["invalid"] or call["status"] != "ok":
                return {"status": call["status"], "invalid": call["invalid"], "calls": calls,
                        "rate_limit": call.get("rate_limit"), "detail": {"rounds": rounds}}
            session = call["session_id"] or session
            run.ws.discard_outside_paths(before, paths)          # before a round is committed (K11)
            regression = False
            if run.ws.changed_in(paths):                     # HEAD is always the best version of this attempt
                n = len(rounds) + 1
                commit = run.ws.commit(f"module {module['no']} attempt {module['attempt']} round {n}")
                tag = f"exp/{run.approach}/{run.args.run_id}/m{module['no']:02d}-a{module['attempt']}-r{n}"
                sha = common.tag_code(run.repo, run.record["start_sha"], run.ws.model / "lms", tag,
                                      f"experiment {run.approach} {run.args.run_id} module {module['no']} round {n}")
                facts, folder = run.measure(commit, sha, f"{prefix}/r{n}", "feedback", best_analysis,
                                            tests=Path(module["tests_dir"]), tests_before=Path(module["tests_before"]),
                                            hashes=Path(module["hashes"]))
                if facts["status"] == "invalid":
                    return {"status": "error", "invalid": facts["problems"] or ["measurement invalid"], "calls": calls,
                            "detail": {"rounds": rounds}}
                verdict = stopper_verdict(facts)
                accepted, regression = not verdict, bool(facts["regressions"])
                repeats = [folder / f"repeat{i}" / "tests.csv" for i in (1, 2) if (folder / f"repeat{i}" / "tests.csv").is_file()]
                tests_csv = folder / "tests" / "tests.csv"
                feedback = run.toolkit.format_feedback(Path(module["tests_before"]), tests_csv, repeats,
                                                       folder / "tests") if tests_csv.is_file() else ""
                (folder / "feedback.txt").write_text(feedback, encoding="utf-8")
                rounds.append({"round": n, "call": call["number"], "tag": tag, "accepted": accepted,
                               "regressions": facts["regressions"], "reasons": verdict,
                               "metric_rule": {"accepted": facts["round_accepted"],   # recorded only (30 November)
                                               "reasons": facts["accept_reasons"]},
                               "folder": facts["folder"], "wall_s": facts.get("wall_s", 0),
                               "feedback_lines": len(feedback.splitlines())})
                if accepted:
                    best_commit, best_round, best_analysis = commit, n, folder / "analysis"
                    sentence = common.fixed_sentence(run.prompts, "accepted.md", common.ACCEPTED_TEXT)
                else:
                    run.ws.restore(best_commit)
                    sentence = common.fixed_sentence(run.prompts, "reverted.md", common.REVERTED_TEXT)
                    run.event(f"module {module['no']} round {n} rejected: back to "
                              f"{'round ' + str(best_round) if best_round else 'the module start'}")
            else:
                feedback, sentence = "", ""
                run.event(f"module {module['no']} call {k} changed nothing in the module (not a round)")
            if len(calls) >= common.MAX_CALLS or len(rounds) >= common.MAX_CODE_ROUNDS or \
                    (len(calls) >= 2 and call["done_marker"] and not regression):
                break
        run.ws.restore(best_commit)
        return {"status": "ok", "invalid": [], "calls": calls, "rate_limit": None,
                "detail": {"rounds": rounds, "best_round": best_round}}


def reference_analysis(run: Run) -> Path | None:
    """The analysis that a module's first round is compared with: the last stopper that passed (the code as it is
    at the module's start), or None (the starting measurement) before any module passed."""
    passed = [r for r in run.record["rounds"] if r.get("accepted")]
    if not passed:
        return None
    folder = run.out / passed[-1]["facts"]["folder"] / "analysis"
    return folder if folder.is_dir() else None


def hooks_for(approach: str) -> Hooks:
    if approach == "single":
        return SingleHooks()
    if approach == "iterative":
        return IterativeHooks()
    try:
        hooks = getattr(importlib.import_module("run_multiagent"), "MODULE_HOOKS", None)
    except ImportError:
        hooks = None
    if hooks is None:
        raise EngineError("Multi-Agent in module mode needs MODULE_HOOKS in run_multiagent.py (Nisa)")
    return hooks


# --- modules and their tests -----------------------------------------------------------------------------------------

def module_info(run: Run, module: dict, attempt: int) -> dict:
    """Everything an approach gets for one attempt: number, name, paths, the stopper's tests (source and the files),
    the feedback test command for Multi-Agent, and two folders of the run's work folder (kept after a usage-limit
    cut): ``tests_dir`` (the module's test subset) and ``tests_before`` (its starting results)."""
    no = module["no"]
    folder = run.ws.root / "modules" / f"m{no:02d}"
    previous = run.out / "modules" / f"m{no:02d}" / f"a{attempt - 1}" / "retry.txt"
    retry = previous.read_text(encoding="utf-8") if attempt > 1 and previous.is_file() else ""
    return {**module, "attempt": attempt, "retry_feedback": retry, "position": run.state["order"].index(no) + 1,
            "of": len(run.state["order"]), "test_command": mod.TEST_COMMAND,
            "tests": run.state["tests"][str(no)], "tests_dir": str(folder / "tests"),
            "tests_before": str(folder / "tests_before.csv"), "hashes": str(folder / "test-hashes.json"),
            "state_dir": str(folder / f"a{attempt}")}


def prepare_module_tests(run: Run, modules: list[dict]) -> dict:
    """The stopper tests of every module (``modules.stopper_tests``), their test subsets and starting results."""
    edges = mod.import_edges(run.baseline)
    deps = mod.dependents(edges)
    mapping = mod.read_mapping(run.args.module_tests)
    full = common.read_json(run.ws.hashes)
    out = {}
    for m in modules:
        sel = mod.stopper_tests(run.ws.tests, m["no"], deps, mapping)
        folder = run.ws.root / "modules" / f"m{m['no']:02d}"
        # the subset is copied from the run's own protected copy of the tests (not from the repository)
        if sel["stems"] is None:
            shutil.copytree(run.ws.tests, folder / "tests")
        else:
            common.baseline_steps.make_subset(run.ws.tests, sel["stems"], folder / "tests")
        write_subset_hashes(folder / "tests", full, folder / "test-hashes.json")
        cases = mod.filter_tests_csv(run.baseline / "tests.csv", folder / "tests_before.csv", sel["stems"])
        out[str(m["no"])] = {**sel, "cases": cases}
    return out


def write_subset_hashes(tests: Path, full: dict[str, str], dest: Path) -> dict[str, str]:
    """The hashes of a module's test subset (run_tests.py --baseline): every file must have the hash it has in the
    run's full set, otherwise the subset is not the protected tests. Passing the full set's hashes for a subset made
    run_tests.py report the missing files as removed and exit with 3 (invalid; Nisa, module 5, 29 November)."""
    hashes = common.test_hashes.compute(tests)
    different = sorted(k for k, v in hashes.items() if full.get(k) != v)
    if different:
        raise EngineError(f"test subset {tests} differs from the run's tests: {', '.join(different[:5])}")
    common.write_json(dest, hashes)
    return hashes


# --- the stopper -----------------------------------------------------------------------------------------------------

def stopper_verdict(facts: dict) -> list[str]:
    """K3: why a module does not pass (empty: it passes). Metrics never stop a module."""
    reasons = []
    if facts["status"] == "timeout":
        reasons.append("the tests timed out again after one repetition")
    elif facts["status"] not in ("ok", "not_measurable"):
        reasons.append(f"measurement status {facts['status']}: {'; '.join(facts['problems'])}")
    if facts["regressions"]:
        reasons.append(f"{facts['regressions']} test regression(s): {', '.join(facts['regression_cases'][:10])}")
    if facts["api_loads"] is False:
        reasons.append("the code does not load (OpenAPI schema cannot be built)")
    elif facts["api_changed"]:
        reasons.append(f"API changed ({facts.get('api_change_kind') or 'unclassified'})")
    if facts["invalid_metrics"] or facts["status"] == "not_measurable":
        reasons.append("metric(s) not measurable: " + ", ".join(facts["invalid_metrics"] or ["analyzer"]))
    return reasons


def write_failure_feedback(run: Run, folder: Path, tests_before: Path, reasons: list[str], facts: dict) -> None:
    """K2: the error messages of a failed stopper attempt stay in the repo (the test logs are not committed).
    ``feedback.txt`` in the attempt folder: the stopper's reasons, the measurement problems, then the failing tests
    with their messages in the same format as the Iterative rounds (W2). Never shown to the model."""
    lines = ["Stopper failed:"] + [f"- {r}" for r in reasons]
    if facts.get("problems"):
        lines += ["", "Measurement problems:"] + [f"- {p}" for p in facts["problems"]]
    tests_csv = folder / "tests" / "tests.csv"
    if tests_csv.is_file():
        repeats = [folder / f"repeat{i}" / "tests.csv" for i in (1, 2) if (folder / f"repeat{i}" / "tests.csv").is_file()]
        detail = run.toolkit.format_feedback(tests_before, tests_csv, repeats, folder / "tests")
        if detail.strip():
            lines += ["", detail.rstrip("\n")]
    (folder / "feedback.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (folder / "retry.txt").write_text(retry_text(facts, detail if tests_csv.is_file() else "", folder),
                                      encoding="utf-8")


def retry_text(facts: dict, test_feedback: str, folder: Path) -> str:
    """What the next attempt of the module is told (``retry.txt``, 4 December): the failing tests with their messages
    (W2 format), the API differences (``openapi/diff.txt`` of the measurement), a code that does not load, a timeout.
    Only behaviour: the stopper never fails on metrics, and a metric that cannot be measured is named, not valued."""
    parts = []
    if facts["status"] == "timeout":
        parts.append("The tests did not finish in time (they timed out twice).")
    if facts["regressions"] and test_feedback.strip():
        parts.append("Tests that passed before the attempt and fail after it:\n" + test_feedback.rstrip("\n"))
    elif facts["regressions"]:
        parts.append(f"{facts['regressions']} test(s) that passed before fail after it: "
                     + ", ".join(facts["regression_cases"][:20]))
    if facts["api_loads"] is False:
        parts.append("The code does not load: the OpenAPI schema of the application cannot be built.")
    elif facts["api_changed"]:
        diff = folder / "openapi" / "diff.txt"
        lines = diff.read_text(encoding="utf-8").rstrip("\n") if diff.is_file() else ""
        parts.append("The REST API changed: the OpenAPI schema differs from the original"
                     + (" in these places (before -> after):\n" + lines if lines else "."))
    if facts["invalid_metrics"] or facts["status"] == "not_measurable":
        parts.append("The code could not be analysed (for example a file that does not parse).")
    return "\n\n".join(parts) + "\n" if parts else ""


def stopper(run: Run, module: dict, info: dict, start_commit: str) -> tuple[bool, dict]:
    no, attempt = module["no"], info["attempt"]
    state_commit = run.ws.commit(f"module {no} attempt {attempt}")
    tag = f"exp/{run.approach}/{run.args.run_id}/m{no:02d}-a{attempt}"
    sha = common.tag_code(run.repo, run.record["start_sha"], run.ws.model / "lms", tag,
                          f"experiment {run.approach} {run.args.run_id} module {no} attempt {attempt}")
    name = f"modules/m{no:02d}/a{attempt}"
    facts, folder = run.measure(state_commit, sha, name, "feedback", None, tests=Path(info["tests_dir"]),
                                tests_before=Path(info["tests_before"]), hashes=Path(info["hashes"]))
    reasons = stopper_verdict(facts)
    diff = run.ws.diff(start_commit, state_commit, module["paths"])
    (folder / "diff.patch").write_text(diff, encoding="utf-8")
    if reasons:
        write_failure_feedback(run, folder, Path(info["tests_before"]), reasons, facts)
    entry = {"round": len(run.record["rounds"]) + 1, "module": no, "attempt": attempt, "call": len(run.record["calls"]),
             "state_commit": state_commit, "tag": tag, "code_sha": sha, "accepted": not reasons, "facts": facts,
             "stopper_reasons": reasons, "diff_lines": diff.count("\n")}
    run.record["rounds"].append(entry)
    run.event(f"module {no} attempt {attempt}: {'passed' if not reasons else 'failed: ' + '; '.join(reasons)}")
    return not reasons, entry


# --- the loop --------------------------------------------------------------------------------------------------------

def save_state(run: Run) -> None:
    common.write_json(run.out / "state.json", run.state)
    run.save()


def module_entry(run: Run, no: int) -> dict:
    entry = next((m for m in run.record["modules"] if m["no"] == no), None)
    if entry is None:
        module = next(m for m in run.state["modules"] if m["no"] == no)
        entry = {"no": no, "name": module["name"], "paths": module["paths"], "tests": run.state["tests"][str(no)],
                 "attempts": [], "result": None}
        run.record["modules"].append(entry)
    return entry


def limit_stop(run: Run, outcome: dict, auto_resume: bool) -> bool:
    """A usage-limit cut in a module (K4). Returns True when the loop may go on (after waiting for the 5-hour
    window); otherwise the run is left as ``limit_cut`` with its state saved."""
    info = common.limit_info(outcome.get("rate_limit"))
    run.ws.restore(run.state["module_start"])
    dropped = drop_unfinished_attempt(run)       # an Iterative round tagged before the cut would block the restart
    run.record.setdefault("limit_cuts", []).append({"module": run.state["current"], "kind": info["kind"],
                                                    "resets_at": info["resets_at"], "cut_at": common.CLOCK(),
                                                    "discarded_calls": outcome.get("calls") or [], **dropped})
    if auto_resume and info["kind"] == "five_hour" and info["resets_at"] is not None:
        held = run.lock is not None and run.lock.held
        if held:
            run.lock.__exit__()
        run.event(f"5-hour window full: module {run.state['current']} starts again from its clean state after "
                  f"{dt.datetime.fromtimestamp(info['resets_at']).strftime('%H:%M')} (+ margin)")
        waited = common.wait_until(info["resets_at"], common.RESET_MARGIN_S,
                                   on_tick=lambda left: run.event(f"still waiting: {int(left // 60)} min left"))
        if held:
            run.lock.acquire(None)
        run.record["wait_s"] = round(run.record.get("wait_s", 0) + waited, 1)
        run.record["pauses"] = run.record.get("pauses", 0) + 1
        save_state(run)
        return True
    run.record["status"] = "limit_cut"
    run.event(f"usage-limit cut ({info['kind'] or 'unknown window'}) in module {run.state['current']}: state saved; "
              f"continue with --resume-run when the window is below {common.WINDOW_LIMIT_PCT:g} %")
    save_state(run)
    return False


MAX_NETWORK_RETRIES = 5        # per run
NETWORK_WAIT_S = 300


def network_retry(run: Run, outcome: dict) -> bool:
    """A call that could not reach the API server (sm01, 3 December: ENOTFOUND after 5 hours). Like a usage-limit
    cut: the attempt's changes, round tags and measurement folders are dropped and the same attempt starts again
    after a pause; its calls stay in run.json and the cost log. Returns False after ``MAX_NETWORK_RETRIES``: then the
    run is invalid as before."""
    retries = run.record.setdefault("network_retries", [])
    run.ws.restore(run.state["module_start"])
    dropped = drop_unfinished_attempt(run)
    retries.append({"module": run.state["current"], "attempt": run.state["attempt"], "at": common.now(),
                    "error": "; ".join(outcome.get("invalid") or [])[:300],
                    "discarded_calls": outcome.get("calls") or [], **dropped})
    if len(retries) > MAX_NETWORK_RETRIES:
        save_state(run)
        return False
    held = run.lock is not None and run.lock.held
    if held:
        run.lock.__exit__()
    run.event(f"the API server could not be reached in module {run.state['current']}: attempt "
              f"{run.state['attempt']} starts again from its clean state in {NETWORK_WAIT_S // 60} min "
              f"({len(retries)} of {MAX_NETWORK_RETRIES})")
    common.SLEEP(NETWORK_WAIT_S)
    if held:
        run.lock.acquire(None)
    run.record["wait_s"] = round(run.record.get("wait_s", 0) + NETWORK_WAIT_S, 1)
    save_state(run)
    return True


def loop(run: Run, hooks: Hooks, auto_resume: bool) -> int:
    s = run.state
    while s["position"] < len(s["order"]):
        no = s["order"][s["position"]]
        module = next(m for m in s["modules"] if m["no"] == no)
        entry = module_entry(run, no)
        if s["current"] != no:
            s.update({"current": no, "attempt": 1, "module_start": run.ws.commit(f"before module {no}")})
            save_state(run)
        info = module_info(run, module, s["attempt"])
        run.event(f"module {no} ({module['name']}), {info['position']} of {info['of']}, attempt {s['attempt']}")
        before = run.ws.listing()
        outcome = hooks.module_call(run, info)
        if outcome["status"] == "limit":
            if limit_stop(run, outcome, auto_resume):
                continue
            return common.EXIT_LIMIT
        if outcome["status"] == "network":
            if network_retry(run, outcome):
                continue
            return run.finish("invalid", False, [f"the API server could not be reached {MAX_NETWORK_RETRIES + 1} "
                                                 f"times"] + (outcome["invalid"] or []))
        if outcome["invalid"] or outcome["status"] != "ok":
            return run.finish("invalid", False, outcome["invalid"] or [f"call status {outcome['status']}"])
        outside = run.ws.discard_outside_paths(before, module["paths"])
        n_outside = sum(len(v) for v in outside.values())
        if n_outside:
            run.record.setdefault("outside_module_changes", []).append({"module": no, "attempt": s["attempt"], **outside})
            run.event(f"module {no}: {n_outside} change(s) outside the module undone")
        attempt = {"attempt": s["attempt"], "calls": outcome["calls"], "outside_module_changes": n_outside,
                   **(outcome.get("detail") or {})}
        if not run.ws.changed_since(s["module_start"], module["paths"]):
            entry["attempts"].append({**attempt, "changed": False})
            entry["result"] = "no_change"
            run.event(f"module {no}: nothing changed")
        else:
            passed, rnd = stopper(run, module, info, s["module_start"])
            if rnd["facts"]["status"] == "invalid":
                return run.finish("invalid", False, rnd["facts"]["problems"] or ["measurement invalid"])
            entry["attempts"].append({**attempt, "changed": True, "round": rnd["round"], "tag": rnd["tag"],
                                      "passed": passed, "reasons": rnd["stopper_reasons"]})
            if passed:
                entry["result"], entry["tag"] = "passed", rnd["tag"]
            elif s["attempt"] < MAX_ATTEMPTS:
                run.ws.restore(s["module_start"])
                s["attempt"] += 1
                save_state(run)
                continue
            else:
                run.ws.restore(s["module_start"])
                entry["result"] = "skipped"
                run.event(f"module {no}: skipped after {MAX_ATTEMPTS} failed attempts (left unchanged)")
        s.update({"position": s["position"] + 1, "current": None})
        save_state(run)
    return final(run)


def final(run: Run) -> int:
    """The full measurement of the final code (K3, end): both test sets, D18, compare.py; then the success rule."""
    results = [m["result"] for m in run.record["modules"]]
    run.record["module_results"] = {r: results.count(r) for r in ("passed", "skipped", "no_change")}
    run.record["stop_reason"] = f"{len(results)} modules: " + ", ".join(f"{n} {r}" for r, n in
                                                                       run.record["module_results"].items() if n)
    if not any(r == "passed" for r in results):
        return run.finish(*common.classify([], None))
    state_commit = run.ws.commit("final")
    tag = f"exp/{run.approach}/{run.args.run_id}/final"
    sha = common.tag_code(run.repo, run.record["start_sha"], run.ws.model / "lms", tag,
                          f"experiment {run.approach} {run.args.run_id} final code")
    facts, _ = run.measure(state_commit, sha, "final", "both", None)
    last = len(run.record["rounds"])
    run.record["final"] = {name: {**facts, "round": last} for name in ("best", "last")}
    run.record.update({"best_round": last, "best_tag": tag, "best_facts": facts, "final_tag": tag})
    save_state(run)
    outcome, valid, reasons = common.classify([], facts)
    return run.finish(outcome, valid, reasons)


def execute(run: Run, hooks: Hooks, auto_resume: bool) -> int:
    run.setup()
    modules = mod.load_modules(run.baseline)
    if run.args.only_modules:
        wanted = {int(x) for x in run.args.only_modules.split(",")}
        modules = [m for m in modules if m["no"] in wanted]
    if not modules:
        raise EngineError(f"no modules in {run.baseline / 'modules.csv'}")
    order = mod.processing_order(modules, mod.import_edges(run.baseline))
    run.state = {"modules": modules, "order": order, "position": 0, "current": None, "attempt": 1,
                 "module_start": None, "tests": prepare_module_tests(run, modules), "prepared": False}
    run.record.update({"mode": "modules", "order": order, "modules": [], "max_attempts": MAX_ATTEMPTS,
                       "retry_prompt_sha256": hashlib.sha256(common.load_prompt(run.prompts, common.RETRY_PROMPT)
                                                             .encode("utf-8")).hexdigest(),
                       "module_paths_from": common.repo_relative(mod.files_csv(run.baseline), run.repo)})
    save_state(run)
    run.event(f"module mode: {len(order)} modules, order {order}")
    reasons = hooks.prepare(run)
    if reasons:
        return run.finish("invalid", False, reasons)
    run.state["prepared"] = True
    save_state(run)
    return loop(run, hooks, auto_resume)


def engine_alive(run: Run) -> list[str]:
    """Claude Code containers of this run that are still running. The run lock is free during a call (W13), so only
    here a live engine in a call can be seen; in the other steps it holds the lock and ``--resume-run`` waits for it."""
    if run.settings["local"] or shutil.which("docker") is None:
        return []
    prefix = f"exp-{run.args.run_id}-c"
    listed = subprocess.run(["docker", "ps", "--filter", f"name={prefix}", "--format", "{{.Names}}"],
                            capture_output=True, text=True, check=False).stdout.split()
    return [name for name in listed if name.startswith(prefix)]


def crash_facts(run: Run, record: dict, state: dict) -> dict:
    """What a crashed run left behind: the calls after the last finished attempt (the Analyzer call before the loop
    is not one of them). A call can be a folder in calls/ only, when the crash came before its record was saved."""
    finished = [n for m in record["modules"] for a in m["attempts"] for n in a.get("calls", [])]
    finished += [r["call"] for r in record["rounds"] if r.get("call")]
    calls = {c["number"] for c in record["calls"] if not str(c.get("kind", "")).startswith("analyzer")}
    newest = max((c["number"] for c in record["calls"]), default=0)
    numbers = [p.name[len("call-"):] for p in (run.out / "calls").glob("call-*")]
    calls |= {int(n) for n in numbers if n.isdigit() and int(n) > newest}
    events = record.get("events") or []
    return {"at": common.now(), "last_recorded_at": events[-1]["at"] if events else None,
            "module": state["current"], "attempt": state["attempt"],
            "discarded_calls": sorted(n for n in calls if n > max(finished, default=0)),
            "note": "not measured: the code of these calls was discarded, the attempt runs again under the same "
                    "number and does not count as failed"}


def drop_unfinished_attempt(run: Run) -> dict:
    """The attempt a crash cut off runs again under the same number, so what it left is removed: its entry and round
    in run.json (when the crash came after they were saved), its tags (set before the measurement starts, and
    ``tag_code`` refuses an existing one: the attempt's own tag and, in Iterative, the tags of its rounds) and its
    measurement folder. The tags of finished attempts and of other modules stay."""
    no, attempt = run.state["current"], run.state["attempt"]
    dropped = {"tags_removed": [], "folders_removed": []}
    if no is None:
        return dropped
    for entry in run.record["modules"]:
        if entry["no"] == no:
            entry["attempts"] = [a for a in entry["attempts"] if a["attempt"] != attempt]
    run.record["rounds"] = [r for r in run.record["rounds"] if (r.get("module"), r.get("attempt")) != (no, attempt)]
    tag = f"exp/{run.approach}/{run.args.run_id}/m{no:02d}-a{attempt}"
    # the attempt's own tag and its round tags ("-r1", "-r2" ...); "m14-a1-r*" does not match "m14-a10-r1"
    for name in common.git(["tag", "-l", tag, f"{tag}-r*"], run.repo).split():
        common.git(["tag", "-d", name], run.repo)
        dropped["tags_removed"].append(name)
    folder = run.out / "modules" / f"m{no:02d}" / f"a{attempt}"
    if folder.exists():
        shutil.rmtree(folder)
        dropped["folders_removed"].append(common.repo_relative(folder, run.out))
    return dropped


def resume(run: Run, hooks: Hooks, args) -> int:
    """After a usage-limit cut (status ``limit_cut``) or a crash of the engine (status still ``running``, no engine
    of this run alive). The run's record is taken over by ``run`` only when every check passed, so a refused resume
    leaves run.json exactly as it was."""
    record = common.read_json(run.out / "run.json")
    state = common.read_json(run.out / "state.json")
    crashed = record.get("status") == "running"
    if record.get("status") != "limit_cut" and not crashed:
        raise EngineError(f"run {args.run_id} is not waiting after a usage-limit cut and did not crash "
                          f"(status {record.get('status')})")
    if args.account != record["account"]:
        raise EngineError("K4: a run continues on its own account (--account as at the start)")
    if args.window_pct is None or args.window_pct > common.WINDOW_LIMIT_PCT:
        raise EngineError(f"the 5-hour window must be at most {common.WINDOW_LIMIT_PCT:g} % to continue")
    alive = engine_alive(run) if crashed else []
    if alive:
        raise EngineError(f"run {args.run_id} is still running: {', '.join(alive)}")
    workspace = Workspace(Path(record["work_root"]))
    if not workspace.git_dir.is_dir():
        raise EngineError(f"work folder {workspace.root} is gone: the run cannot continue")
    run.record, run.state, run.ws = record, state, workspace
    restore_settings(run)
    run.ws.restore(run.state["module_start"] or run.ws.head())
    run.record["status"] = "running"
    resume_entry = {"at": common.now(), "window_pct": args.window_pct}
    if crashed:
        dropped = drop_unfinished_attempt(run)
        facts = crash_facts(run, record, state)
        removed = [p.name for p in (run.out / "run.json.tmp", run.out / "state.json.tmp") if p.exists()]
        for name in removed:
            (run.out / name).unlink()
        run.record.setdefault("resumed_after_crash", []).append({**facts, **dropped, "window_pct": args.window_pct,
                                                                 "tmp_removed": removed})
        run.record.setdefault("resumes", []).append({**resume_entry, "after": "crash"})
        run.event(f"resumed_after_crash (window {args.window_pct} %): last record {facts['last_recorded_at']}; "
                  f"module {state['current']} attempt {state['attempt']} starts again, call(s) "
                  f"{facts['discarded_calls']} not measured and discarded; removed "
                  f"{removed + dropped['tags_removed'] + dropped['folders_removed'] or 'nothing'}")
    else:
        run.record.setdefault("resumes", []).append(resume_entry)
        run.event(f"resumed by hand (window {args.window_pct} %): module {run.state['current']} starts again")
    if not run.state.get("prepared"):
        reasons = hooks.prepare(run)
        if reasons:
            return run.finish("invalid", False, reasons)
        run.state["prepared"] = True
    return loop(run, hooks, args.auto_resume)


def restore_settings(run: Run) -> None:
    """A resumed run keeps the settings of its start (run.json), whatever the options of --resume-run say: image and
    its id, effort, compaction window and the expected Claude Code version. A different value is recorded."""
    r, changed = run.record, []
    for key, setting in (("image", "image"), ("effort", "effort"), ("compact_window", "compact_window"),
                         ("expected_version", "expected_version")):
        if key in r and r[key] != run.settings.get(setting):
            changed.append(f"{key}: {run.settings.get(setting)!r} given, {r[key]!r} kept")
            run.settings[setting] = r[key]
    run.image_id = r.get("image_id") or run.image_id
    if changed:
        r.setdefault("resume_settings_kept", []).extend(changed)


def main(argv: list[str] | None = None, toolkit: common.Toolkit | None = None, hooks: Hooks | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    common.add_arguments(parser)
    parser.add_argument("--approach", required=True, choices=("single", "iterative", "multiagent"))
    parser.add_argument("--module-tests", help="JSON mapping module -> stopper test files (K9, Şevval Sıla)")
    parser.add_argument("--only-modules", help="comma-separated module numbers (pilot and tests only)")
    parser.add_argument("--auto-resume", action="store_true",
                        help="after a 5-hour usage-limit cut: wait for the reset and start the module again (K4)")
    parser.add_argument("--resume-run", action="store_true", help="continue a run stopped as limit_cut, by hand")
    if argv is None:
        argv = sys.argv[1:]
    if "--resume-run" in argv:
        for action in parser._actions:
            if action.dest in ("start_ref", "baseline"):
                action.required = False
    args = parser.parse_args(argv)
    run = Run(args.approach, args, toolkit)
    try:
        hooks = hooks or hooks_for(args.approach)
        if args.dry_run:
            return common.dry_run(run)
        with common.RunLock(Path(args.lock_file), f"run_modules.py {args.approach} {args.run_id}", args.wait,
                            args.poll) as lock:
            run.lock = lock
            if args.resume_run:
                run.baseline = common.from_repo(common.read_json(run.out / "run.json")["baseline"], run.repo)
                return resume(run, hooks, args)
            return execute(run, hooks, args.auto_resume)
    except EngineError as exc:
        print(f"run_modules: {exc}", file=sys.stderr)
        if run.record and run.record.get("status") == "running":
            run.record.update({"status": "stopped", "stop_reason": str(exc)})
            run.save()
        return exc.code
    except KeyboardInterrupt:
        if run.record:
            run.record.update({"status": "aborted"})
            run.save()
        raise


if __name__ == "__main__":
    sys.exit(main())
