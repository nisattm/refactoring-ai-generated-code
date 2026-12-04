"""Module mode (Week 7, K1-K11): experiments/modules.py on the real starting measurement, and run_modules.py end to
end with a fake Claude and a fake measurement step (order, stopper scope, retries, skip, changes outside the module,
no change, usage-limit cut with --auto-resume and --resume-run, the approach hooks)."""

from __future__ import annotations

import csv
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS / "tests" / "fixtures" / "experiments"))
sys.path.insert(0, str(SCRIPTS / "tests"))

import support  # noqa: E402
from support import common, quality  # noqa: E402

sys.path.insert(0, str(REPO / "experiments"))
import modules as mod  # noqa: E402
import run_modules  # noqa: E402

FINAL = REPO / "results" / "baseline" / "final" / "v0-ai-baseline-ct"
TESTS = REPO / "dataset" / "lms" / "tests"


# --- modules.py on the real data ---------------------------------------------------------------------------------------

def test_real_modules_order_and_stopper_tests(tmp_path):
    modules = mod.load_modules(FINAL)
    assert len(modules) == 29 and modules[0]["paths"] == ["lms/__init__.py", "lms/core/"]
    edges = mod.import_edges(FINAL)
    order = mod.processing_order(modules, edges)
    assert sorted(order) == list(range(1, 30)) and order[-1] == 1           # Core is imported by every other module
    deps = mod.dependents(edges)
    assert mod.stopper_tests(TESTS, 14, deps)["source"] == "full"           # API layer: every HTTP test
    loans = mod.stopper_tests(TESTS, 5, deps)
    assert loans["source"] == "feedback" and "loans" in loans["stems"] and loans["modules"][0] == 5
    assert set(loans["modules"]) == {5} | deps[5] or "e2e" in loans["stems"]
    catalog = mod.stopper_tests(TESTS, 4, deps)
    assert "char_catalog" in catalog["stems"]                               # characterization tests go with it
    n = mod.filter_tests_csv(FINAL / "tests.csv", tmp_path / "before.csv", loans["stems"])
    with (tmp_path / "before.csv").open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert n == len(rows) > 0 and {r["set"] for r in rows} == {"feedback"} and {r["table"] for r in rows} <= set(loans["stems"])
    assert mod.stopper_tests(TESTS, 5, deps, {"5": {"stems": ["loans"], "source": "Şevval"}})["source"] == "mapping"


# --- the fixture: two modules, Loans (5) imports Core (1) --------------------------------------------------------------

def make_modules_project(tmp_path) -> dict:
    project = support.make_project(tmp_path)
    repo, base, tests = project["repo"], project["baseline"], project["tests"]
    gen = repo / "dataset" / "lms" / "generated"
    (gen / "lms" / "core").mkdir()
    (gen / "lms" / "core" / "__init__.py").write_text("")
    (gen / "lms" / "core" / "clock.py").write_text("def now():\n    return 0\n")
    support.run_git(repo, "add", "-A")
    support.run_git(repo, "commit", "-q", "-m", "core")
    project["sha"] = support.run_git(repo, "rev-parse", "HEAD")
    summary = json.loads((base / "summary.json").read_text())
    (base / "summary.json").write_text(json.dumps({**summary, "code_sha": project["sha"]}))
    (base / "modules.csv").write_text("module_no,module_name,level,status\n1,Core,simple,generated\n"
                                      "5,Loans and returns,complex,generated\n30,Later,complex,not generated\n")
    (base / "files.csv").write_text("path,module_no\n__init__.py,1\ncore/clock.py,1\nloans/service.py,5\n")
    (base / "architecture.csv").write_text("kind,source,target,value\nmodule_edge,5,1,2\nmodule_fan_in,1,,1\n")
    with (base / "tests.csv").open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["case", "module", "table", "type", "set", "result"])
        for case, table, module, kind in [("T-A-01-a", "core", "1", "feedback"), ("T-A-02-a", "loans", "5", "feedback"),
                                          ("T-A-01-b", "loans", "5", "heldout")]:
            writer.writerow([case, module, table, "Normal", kind, "passed"])
    shutil.rmtree(tests)
    for kind in ("feedback", "heldout"):
        (tests / kind).mkdir(parents=True)
        for stem in ("core", "loans"):
            (tests / kind / f"test_{stem}.py").write_text("def test_x():\n    pass\n")
    (tests / "conftest.py").write_text("")
    (project["prompts"] / "single-module.md").write_text("Refactor {module_name} ({module_paths}).\n")
    (project["prompts"] / "iterative-module-round-1.md").write_text("Refactor {module_name} ({module_paths}).\n")
    (project["prompts"] / "iterative-module-round-n.md").write_text(
        "{reverted}\n{feedback}\nReview {round} of {max_rounds}: {module_name} ({module_paths}).\n")
    shutil.copy(Path(run_modules.__file__).parent / "prompts" / "module-retry.md", project["prompts"])   # the real one
    return project


class ScopedToolkit(support.FakeToolkit):
    """The fake measurement, with the stopper's scope recorded; a quality.json anywhere in lms/ counts (a module
    attempt can write only inside its own folder)."""

    def __init__(self):
        super().__init__()
        self.scopes: list[dict] = []

    def measure(self, run, tree, out, label, code_sha, test_set, previous_best, **scope):
        found = sorted((tree / "lms").rglob("quality.json"))
        if found and not (tree / "lms" / "quality.json").is_file():
            merged = {}
            for path in found:
                merged.update(json.loads(path.read_text()))
            (tree / "lms" / "quality.json").write_text(json.dumps(merged))
        self.scopes.append({"label": label, "set": test_set, **{k: str(v) for k, v in scope.items()}})
        return super().measure(run, tree, out, label, code_sha, test_set, previous_best)


def start(tmp_path, monkeypatch, calls, *extra, run_id="m1", hooks=None, approach="single"):
    project = make_modules_project(tmp_path)
    support.scenario(monkeypatch, tmp_path, calls)
    toolkit = ScopedToolkit()
    code = run_modules.main(["--approach", approach, *support.argv(project, run_id, *extra)], toolkit, hooks)
    out = tmp_path / "out" / approach / run_id
    record = json.loads((out / "run.json").read_text()) if (out / "run.json").is_file() else None
    return project, toolkit, code, record


BETTER_LOANS = {"lms/loans/service.py": "def fee(days):\n    return 2 * days\n",
                "lms/loans/quality.json": quality(mean_cc=2.5)}
BETTER_CORE = {"lms/core/clock.py": "def now() -> int:\n    return 0\n"}


def test_two_modules_in_order_then_the_final_measurement(tmp_path, monkeypatch):
    project, toolkit, code, rec = start(tmp_path, monkeypatch, [{"write": BETTER_LOANS}, {"write": BETTER_CORE}])
    assert code == 0 and rec["outcome"] == "success" and rec["mode"] == "modules"
    assert rec["order"] == [5, 1]                                           # Loans has no dependents, Core has one
    assert [(m["no"], m["result"]) for m in rec["modules"]] == [(5, "passed"), (1, "passed")]
    assert [r["tag"] for r in rec["rounds"]] == ["exp/single/m1/m05-a1", "exp/single/m1/m01-a1"]
    assert rec["best_tag"] == "exp/single/m1/final" and rec["final"]["best"]["run_successful"] is True
    # the stopper of Loans runs the Loans tests only; Core's stopper also runs the tests of Loans (it imports Core)
    loans, core, final = toolkit.scopes
    assert loans["set"] == core["set"] == "feedback" and final["set"] == "both" and "tests" not in final
    assert sorted(p.name for p in (Path(loans["tests"]) / "feedback").glob("test_*.py")) == ["test_loans.py"]
    assert sorted(p.name for p in (Path(core["tests"]) / "feedback").glob("test_*.py")) == ["test_core.py", "test_loans.py"]
    with open(loans["tests_before"], newline="") as handle:
        assert [r["case"] for r in csv.DictReader(handle)] == ["T-A-02-a"]   # starting results of the selected cases only
    assert rec["modules"][0]["tests"]["source"] == "feedback" and rec["modules"][1]["tests"]["modules"] == [1, 5]
    # one new session per module (K11) and the module prompt
    args = [support.fake_args(tmp_path, n) for n in (1, 2)]
    assert all("--resume" not in a for a in args)
    assert "Refactor Loans and returns (lms/loans/)." in args[0][args[0].index("-p") + 1]
    tags = support.run_git(project["repo"], "tag", "--list", "exp/single/m1/*").split()
    assert sorted(tags) == ["exp/single/m1/final", "exp/single/m1/m01-a1", "exp/single/m1/m05-a1"]
    assert (tmp_path / "out" / "single" / "m1" / "modules" / "m05" / "a1" / "diff.patch").read_text().count("+") >= 1
    assert support.read_runs(tmp_path)[0]["accepted_rounds"] == "2"


def test_a_failing_module_is_retried_from_its_clean_state_and_skipped_after_three_attempts(tmp_path, monkeypatch):
    broken = {"lms/loans/service.py": "def fee(days):\n    return 0\n",
              "lms/loans/quality.json": quality(fail={"feedback": ["T-A-02-a"]})}
    calls = [{"write": broken}, {"write": {"lms/loans/other.py": "x = 1\n", **broken}}, {"write": broken},
             {"write": BETTER_CORE}]
    project, toolkit, code, rec = start(tmp_path, monkeypatch, calls)
    loans = rec["modules"][0]
    assert loans["result"] == "skipped" and [a["attempt"] for a in loans["attempts"]] == [1, 2, 3]
    assert all(a["passed"] is False and "regression" in a["reasons"][0] for a in loans["attempts"])
    assert rec["modules"][1]["result"] == "passed" and code == 0
    work = tmp_path / "work-m1" / "model" / "lms" / "loans"
    assert not (work / "other.py").exists() and (work / "service.py").read_text() == "def fee(days):\n    return days * 4\n"
    assert not (work / "quality.json").exists()                            # the skipped module is left unchanged
    assert rec["module_results"] == {"passed": 1, "skipped": 1, "no_change": 0}


def test_changes_outside_the_module_are_undone_and_recorded(tmp_path, monkeypatch):
    calls = [{"write": {**BETTER_LOANS, "lms/core/clock.py": "def now():\n    return 1\n", "lms/new_shared.py": "y = 2\n"}},
             {"write": BETTER_CORE}]
    _, _, code, rec = start(tmp_path, monkeypatch, calls)
    assert code == 0
    outside = rec["outside_module_changes"][0]
    assert outside["module"] == 5 and outside["changed"] == ["lms/core/clock.py"] and outside["added"] == ["lms/new_shared.py"]
    assert rec["modules"][0]["attempts"][0]["outside_module_changes"] == 2


def test_nothing_changed_in_any_module_is_no_change(tmp_path, monkeypatch):
    _, toolkit, code, rec = start(tmp_path, monkeypatch, [{}, {"write": {"lms/loans/x.py": "1\n"}}])
    assert [m["result"] for m in rec["modules"]] == ["no_change", "no_change"]       # Core's call wrote in Loans: undone
    assert code == 0 and rec["outcome"] == "no_change" and toolkit.scopes == []


def test_usage_limit_cut_stops_and_resume_starts_the_module_again(tmp_path, monkeypatch):
    calls = [{"write": BETTER_LOANS}, {"write": {"lms/core/half.py": "1\n"}, "limit": True}, {"write": BETTER_CORE}]
    project, toolkit, code, rec = start(tmp_path, monkeypatch, calls)
    assert code == common.EXIT_LIMIT and rec["status"] == "limit_cut" and rec["limit_cuts"][0]["module"] == 1
    assert not (tmp_path / "work-m1" / "model" / "lms" / "core" / "half.py").exists()   # back to the clean module start
    resumed = run_modules.main(["--approach", "single", *support.argv(project, "m1", "--resume-run")], toolkit)
    rec = json.loads((tmp_path / "out" / "single" / "m1" / "run.json").read_text())
    assert resumed == 0 and rec["outcome"] == "success" and len(rec["resumes"]) == 1
    assert [m["result"] for m in rec["modules"]] == ["passed", "passed"]


class CrashingToolkit(ScopedToolkit):
    """The n-th measurement fails as the pilot's did: run.json could not be replaced (an error that is not an
    EngineError, so the run is left as ``running``)."""

    def __init__(self, crash_at):
        super().__init__()
        self.crash_at, self.calls_seen = crash_at, 0

    def measure(self, run, tree, out, label, code_sha, test_set, previous_best, **scope):
        self.calls_seen += 1
        if self.calls_seen == self.crash_at:
            raise PermissionError(13, "Access is denied")
        return super().measure(run, tree, out, label, code_sha, test_set, previous_best, **scope)


BROKEN_LOANS = {"lms/loans/service.py": "def fee(days):\n    return 0\n",
                "lms/loans/quality.json": quality(fail={"feedback": ["T-A-02-a"]})}


def crashed_run(tmp_path, monkeypatch):
    """Loans: attempt 1 fails, the measurement of attempt 2 crashes; a run.json.tmp is left behind."""
    project = make_modules_project(tmp_path)
    calls = [{"write": BROKEN_LOANS}, {"write": BETTER_LOANS}, {"write": BETTER_LOANS}, {"write": BETTER_CORE}]
    support.scenario(monkeypatch, tmp_path, calls)
    argv = ["--approach", "single", *support.argv(project, "m1")]
    try:
        run_modules.main(argv, CrashingToolkit(crash_at=2))
    except PermissionError:
        pass
    out = tmp_path / "out" / "single" / "m1"
    (out / "run.json.tmp").write_text("{", encoding="utf-8")
    return project, out


def test_crashed_run_is_resumed_with_the_same_attempt_number(tmp_path, monkeypatch):
    project, out = crashed_run(tmp_path, monkeypatch)
    before = json.loads((out / "run.json").read_text())
    assert before["status"] == "running" and before["modules"][0]["attempts"][0]["passed"] is False
    code = run_modules.main(["--approach", "single", *support.argv(project, "m1", "--resume-run")], ScopedToolkit())
    rec = json.loads((out / "run.json").read_text())
    assert code == 0 and rec["outcome"] == "success" and not (out / "run.json.tmp").exists()
    crash = rec["resumed_after_crash"][0]
    assert crash["module"] == 5 and crash["attempt"] == 2 and crash["discarded_calls"] == [2]
    assert crash["window_pct"] == 5.0 and crash["tmp_removed"] == ["run.json.tmp"] and "not measured" in crash["note"]
    assert crash["tags_removed"] == ["exp/single/m1/m05-a2"]               # set before the measurement, set again now
    tags = support.run_git(project["repo"], "tag", "--list", "exp/single/m1/*").split()
    assert sorted(tags) == ["exp/single/m1/final", "exp/single/m1/m01-a1", "exp/single/m1/m05-a1", "exp/single/m1/m05-a2"]
    assert crash["last_recorded_at"] and rec["resumes"] == [{**rec["resumes"][0], "after": "crash"}]
    assert any(e["text"].startswith("resumed_after_crash") for e in rec["events"])
    loans = rec["modules"][0]
    assert [a["attempt"] for a in loans["attempts"]] == [1, 2] and loans["result"] == "passed"
    assert [a["passed"] for a in loans["attempts"]] == [False, True]        # the lost attempt did not count as failed
    assert "resumed by hand" not in json.dumps(rec["events"])


def crash_then_resume(tmp_path, monkeypatch, approach, run_id, calls, crash_at, project=None, hooks=lambda: None):
    """The crash_at-th measurement crashes; then ``--resume-run``. Returns the project, the final run.json and the
    tags the run left in the repo."""
    project = project or make_modules_project(tmp_path)
    support.scenario(monkeypatch, tmp_path, calls)
    try:
        run_modules.main(["--approach", approach, *support.argv(project, run_id)], CrashingToolkit(crash_at), hooks())
    except PermissionError:
        pass
    else:
        raise AssertionError("the measurement did not crash")
    out = tmp_path / "out" / approach / run_id
    assert json.loads((out / "run.json").read_text())["status"] == "running"
    code = run_modules.main(["--approach", approach, *support.argv(project, run_id, "--resume-run")],
                            ScopedToolkit(), hooks())
    rec = json.loads((out / "run.json").read_text())
    assert code == 0 and rec["outcome"] == "success", rec.get("reasons")
    tags = support.run_git(project["repo"], "tag", "--list", f"exp/{approach}/{run_id}/*").split()
    return project, rec, sorted(tags)


def test_iterative_crash_after_a_measured_round_removes_the_round_tags_of_that_attempt_only(tmp_path, monkeypatch):
    # Fatima's finding: the round tag "m01-a1-r1" is set before its measurement too, and tag_code refuses an existing tag
    calls = [{"write": BETTER_LOANS}, DONE, {"write": BETTER_CORE}, DONE,          # Loans; Core: round 1, stopper crashes
             {"write": BETTER_CORE}, DONE]                                         # Core again, attempt 1
    _, rec, tags = crash_then_resume(tmp_path, monkeypatch, "iterative", "i9", calls, crash_at=4)
    crash = rec["resumed_after_crash"][0]
    assert crash["module"] == 1 and crash["attempt"] == 1 and crash["discarded_calls"] == [3, 4]
    assert sorted(crash["tags_removed"]) == ["exp/iterative/i9/m01-a1", "exp/iterative/i9/m01-a1-r1"]
    assert tags == ["exp/iterative/i9/final", "exp/iterative/i9/m01-a1", "exp/iterative/i9/m01-a1-r1",
                    "exp/iterative/i9/m05-a1", "exp/iterative/i9/m05-a1-r1"]    # set again; Loans' tags were left alone
    assert [m["result"] for m in rec["modules"]] == ["passed", "passed"]
    assert rec["modules"][1]["attempts"][0]["rounds"][0]["tag"] == "exp/iterative/i9/m01-a1-r1"


def test_iterative_crash_in_the_second_round_removes_both_round_tags(tmp_path, monkeypatch):
    # two rounds changed code (r1, r2) when the measurement of r2 crashed: no attempt tag exists yet
    more = {"write": {"lms/loans/service.py": "def fee(days):\n    return days + days\n",
                      "lms/loans/quality.json": quality(mean_cc=2.0)}}
    calls = [{"write": BETTER_LOANS}, more, {"write": BETTER_LOANS}, DONE, {"write": BETTER_CORE}, DONE]
    _, rec, tags = crash_then_resume(tmp_path, monkeypatch, "iterative", "i8", calls, crash_at=2)
    assert sorted(rec["resumed_after_crash"][0]["tags_removed"]) == ["exp/iterative/i8/m05-a1-r1",
                                                                      "exp/iterative/i8/m05-a1-r2"]
    assert "exp/iterative/i8/m05-a1-r1" in tags and "exp/iterative/i8/m05-a1-r2" not in tags


def test_the_attempt_number_prefix_does_not_catch_the_tags_of_another_attempt(tmp_path, monkeypatch):
    # "m05-a1-r*" must not match "m05-a10-r1" (nor "m15-a1-r1"): only the unfinished attempt's tags are removed
    project = make_modules_project(tmp_path)
    for name in ("m05-a10-r1", "m05-a10", "m15-a1-r1", "m05-a1x"):
        support.run_git(project["repo"], "tag", f"exp/iterative/i7/{name}")
    calls = [{"write": BETTER_LOANS}, DONE, {"write": BETTER_LOANS}, DONE, {"write": BETTER_CORE}, DONE]
    _, rec, tags = crash_then_resume(tmp_path, monkeypatch, "iterative", "i7", calls, crash_at=2, project=project)
    assert sorted(rec["resumed_after_crash"][0]["tags_removed"]) == ["exp/iterative/i7/m05-a1",
                                                                      "exp/iterative/i7/m05-a1-r1"]
    for name in ("m05-a10-r1", "m05-a10", "m15-a1-r1", "m05-a1x"):
        assert f"exp/iterative/i7/{name}" in tags


def test_single_crash_in_the_second_module_keeps_the_tag_of_the_first(tmp_path, monkeypatch):
    calls = [{"write": BETTER_LOANS}, {"write": BETTER_CORE}, {"write": BETTER_CORE}]
    _, rec, tags = crash_then_resume(tmp_path, monkeypatch, "single", "s9", calls, crash_at=2)
    crash = rec["resumed_after_crash"][0]
    assert crash["module"] == 1 and crash["discarded_calls"] == [2] and crash["tags_removed"] == ["exp/single/s9/m01-a1"]
    assert tags == ["exp/single/s9/final", "exp/single/s9/m01-a1", "exp/single/s9/m05-a1"]    # no round tags to remove


def test_resume_refuses_a_run_whose_engine_is_still_alive_and_leaves_run_json_alone(tmp_path, monkeypatch, capsys):
    project, out = crashed_run(tmp_path, monkeypatch)
    before = (out / "run.json").read_text()
    monkeypatch.setattr(run_modules, "engine_alive", lambda run: ["exp-m1-c2-4242"])
    code = run_modules.main(["--approach", "single", *support.argv(project, "m1", "--resume-run")], ScopedToolkit())
    assert code == common.EXIT_USAGE and "still running: exp-m1-c2-4242" in capsys.readouterr().err
    assert (out / "run.json").read_text() == before and (out / "run.json.tmp").exists()   # still "running", not "stopped"
    assert "exp/single/m1/m05-a2" in support.run_git(project["repo"], "tag", "--list", "exp/single/m1/*").split()


def test_resume_refuses_a_high_window_without_marking_the_crashed_run_stopped(tmp_path, monkeypatch, capsys):
    project, out = crashed_run(tmp_path, monkeypatch)
    argv = support.argv(project, "m1", "--resume-run")
    argv[argv.index("--window-pct") + 1] = "38"
    code = run_modules.main(["--approach", "single", *argv], ScopedToolkit())
    assert code == common.EXIT_USAGE and "at most" in capsys.readouterr().err
    assert json.loads((out / "run.json").read_text())["status"] == "running"


def test_engine_alive_looks_for_the_containers_of_this_run_only(monkeypatch):
    run = type("R", (), {"settings": {"local": False}, "args": type("A", (), {"run_id": "m1"})()})()
    asked = []

    def docker(cmd, **kwargs):
        asked.append(cmd)
        return type("P", (), {"stdout": "exp-m1-c3-77\nexp-m10-c1-5\n"})()

    monkeypatch.setattr(run_modules.shutil, "which", lambda name: "docker")
    monkeypatch.setattr(run_modules.subprocess, "run", docker)
    assert run_modules.engine_alive(run) == ["exp-m1-c3-77"]                # "exp-m10-..." is another run
    assert asked[0][:3] == ["docker", "ps", "--filter"] and "name=exp-m1-c" in asked[0]
    run.settings["local"] = True
    assert run_modules.engine_alive(run) == [] and len(asked) == 1


def test_auto_resume_waits_for_the_five_hour_window(tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr(common, "wait_until", lambda ts, margin, on_tick=None: waits.append(ts) or 12.0)
    calls = [{"write": BETTER_LOANS, "limit": True, "resets_at": 1_800_000_000}, {"write": BETTER_LOANS},
             {"write": BETTER_CORE}]
    _, _, code, rec = start(tmp_path, monkeypatch, calls, "--auto-resume")
    assert code == 0 and waits == [1_800_000_000] and rec["pauses"] == 1 and rec["wait_s"] == 12.0
    assert rec["modules"][0]["result"] == "passed" and rec["modules"][0]["attempts"][0]["attempt"] == 1


class RecordingHooks(run_modules.SingleHooks):
    def __init__(self, reasons=None):
        self.prepared, self.seen, self.reasons = 0, [], reasons or []

    def prepare(self, run):
        self.prepared += 1
        (run.ws.root / "findings").mkdir(exist_ok=True)
        return self.reasons

    def module_call(self, run, module):
        self.seen.append({k: module[k] for k in ("no", "attempt", "position", "of", "test_command")}
                         | {"tests_dir": Path(module["tests_dir"]).is_dir(),
                            "tests_before": Path(module["tests_before"]).is_file()})
        return super().module_call(run, module)


def test_hooks_get_the_module_and_prepare_runs_once(tmp_path, monkeypatch):
    hooks = RecordingHooks()
    _, _, code, rec = start(tmp_path, monkeypatch, [{"write": BETTER_LOANS}, {"write": BETTER_CORE}], hooks=hooks)
    assert code == 0 and hooks.prepared == 1
    assert hooks.seen == [{"no": 5, "attempt": 1, "position": 1, "of": 2, "test_command": mod.TEST_COMMAND,
                           "tests_dir": True, "tests_before": True},
                          {"no": 1, "attempt": 1, "position": 2, "of": 2, "test_command": mod.TEST_COMMAND,
                           "tests_dir": True, "tests_before": True}]


def test_a_failed_prepare_makes_the_run_invalid(tmp_path, monkeypatch):
    _, _, code, rec = start(tmp_path, monkeypatch, [], hooks=RecordingHooks(["the Analyzer wrote no findings"]))
    assert code == common.EXIT_INVALID and rec["reasons"] == ["the Analyzer wrote no findings"] and rec["calls"] == []


def test_multiagent_without_module_hooks_says_so(monkeypatch):
    import run_multiagent
    monkeypatch.delattr(run_multiagent, "MODULE_HOOKS", raising=False)
    try:
        run_modules.hooks_for("multiagent")
    except common.EngineError as exc:
        assert "Nisa" in str(exc)
    else:
        raise AssertionError("multiagent")
    assert isinstance(run_modules.hooks_for("iterative"), run_modules.IterativeHooks)


# --- Iterative in module mode (K10, K11) -----------------------------------------------------------------------------

DONE = {"text": "Nothing left.\nREFACTORING_DONE"}


def test_iterative_rounds_inside_a_module_then_the_stopper(tmp_path, monkeypatch):
    calls = [{"write": BETTER_LOANS}, DONE, {"write": BETTER_CORE}, DONE]
    project, toolkit, code, rec = start(tmp_path, monkeypatch, calls, approach="iterative", run_id="i1")
    assert code == 0 and rec["outcome"] == "success"
    loans = rec["modules"][0]["attempts"][0]
    assert loans["calls"] == [1, 2] and [r["accepted"] for r in loans["rounds"]] == [True] and loans["best_round"] == 1
    assert loans["rounds"][0]["tag"] == "exp/iterative/i1/m05-a1-r1" and loans["passed"] is True
    # a round is measured with the module's tests; then the stopper; then the next module
    labels = [x["label"].split("-", 1)[1] for x in toolkit.scopes]
    assert labels == ["modules-m05-a1-r1", "modules-m05-a1", "modules-m01-a1-r1", "modules-m01-a1", "final"]
    assert toolkit.scopes[0]["tests"] == toolkit.scopes[1]["tests"]
    args = [support.fake_args(tmp_path, n) for n in (1, 2, 3)]
    assert "--resume" not in args[0] and args[1][args[1].index("--resume") + 1] == "session-1"   # same session inside
    assert "--resume" not in args[2]                                                             # a new one per module
    second = args[1][args[1].index("-p") + 1]
    assert second.startswith(common.ACCEPTED_TEXT) and "Review 2 of 4: Loans and returns (lms/loans/)." in second


def test_iterative_rejected_round_goes_back_and_gets_the_feedback(tmp_path, monkeypatch):
    broken = {"lms/loans/service.py": "def fee(days):\n    return 0\n",
              "lms/loans/quality.json": quality(fail={"feedback": ["T-A-02-a"]})}
    fixed = {"write": {"lms/loans/quality.json": quality(mean_cc=2.5, fail={}),
                       "lms/loans/service.py": "def fee(days):\n    return 2 * days\n"}, **DONE}
    calls = [{"write": broken}, fixed, {"write": BETTER_CORE}, DONE]
    _, toolkit, code, rec = start(tmp_path, monkeypatch, calls, approach="iterative", run_id="i2")
    loans = rec["modules"][0]["attempts"][0]
    assert [(r["round"], r["accepted"], r["regressions"]) for r in loans["rounds"]] == [(1, False, 1), (2, True, 0)]
    assert loans["best_round"] == 2 and loans["passed"] is True and code == 0
    prompt = support.fake_args(tmp_path, 2)
    text = prompt[prompt.index("-p") + 1]
    assert text.startswith(common.REVERTED_TEXT) and "T-A-02-a: AssertionError" in text
    assert "modules-m05-a1-r2" in toolkit.scopes[1]["label"]


def test_iterative_round_with_a_worse_metric_is_kept_when_tests_and_api_hold(tmp_path, monkeypatch):
    # 30 November (pilot-im01): a round is accepted by the stopper's rule, not by the metrics; the Week 5 rule is
    # still recorded as metric_rule
    smellier = {"lms/loans/service.py": "def fee(days):\n    return 2 * days\n",
                "lms/loans/quality.json": quality(mean_cc=2.5, smell_count=110)}
    calls = [{"write": smellier}, DONE, {"write": BETTER_CORE}, DONE]
    project, _, code, rec = start(tmp_path, monkeypatch, calls, approach="iterative", run_id="i3")
    loans = rec["modules"][0]
    (r1,) = loans["attempts"][0]["rounds"]
    assert r1["accepted"] is True and r1["reasons"] == [] and loans["result"] == "passed" and code == 0
    assert r1["metric_rule"] == {"accepted": False, "reasons": ["fake: rejected"]}     # smell count 100 -> 110
    second = support.fake_args(tmp_path, 2)
    assert second[second.index("-p") + 1].startswith(common.ACCEPTED_TEXT)
    kept = support.run_git(project["repo"], "show", "exp/iterative/i3/m05-a1:dataset/lms/generated/lms/loans/service.py")
    assert "2 * days" in kept                                              # the module kept the round's change
    assert rec["outcome"] != "success"            # the success rule at the end still sees the worse smell count


def test_iterative_module_prompts_are_neutral():
    import test_prompts
    for name in ("iterative-module-round-1.md", "iterative-module-round-n.md", "single-module.md"):
        text = (REPO / "experiments" / "prompts" / name).read_text(encoding="utf-8")
        words = " ".join(re.findall(r"[a-z]+(?: [a-z]+)?", text.lower().replace(test_prompts.BEHAVIOR.lower(), "")))
        assert not [w for w in test_prompts.FORBIDDEN if re.search(rf"\b{re.escape(w)}", words)], name
        for placeholder in re.findall(r"\{[a-z_]+\}", text):
            assert placeholder in common.PLACEHOLDERS + common.MODULE_PLACEHOLDERS
    filled = common.fill_prompt((REPO / "experiments" / "prompts" / "iterative-module-round-n.md").read_text(),
                                round=2, max_rounds=4, feedback="", reverted="", module_name="Core",
                                module_paths="lms/core/")
    assert not re.search(r"\{[a-z_]+\}", filled)


def test_stopper_verdict():
    ok = {"status": "ok", "problems": [], "regressions": 0, "regression_cases": [], "api_loads": True,
          "api_changed": False, "api_change_kind": None, "invalid_metrics": []}
    assert run_modules.stopper_verdict(ok) == []
    assert run_modules.stopper_verdict({**ok, "api_changed": True, "api_change_kind": "real API change"}) == \
        ["API changed (real API change)"]
    assert "does not load" in run_modules.stopper_verdict({**ok, "api_loads": False, "api_changed": True})[0]
    assert run_modules.stopper_verdict({**ok, "status": "timeout"})[0].startswith("the tests timed out")


def test_a_trial_baseline_without_files_csv_takes_the_paths_of_the_full_code(tmp_path):
    # results/baseline/trial/*: the detail CSVs are not committed (pilot-ce03f54-v2 has no files.csv)
    pilot = REPO / "results" / "baseline" / "trial" / "pilot-ce03f54-v2"
    shutil.copy2(pilot / "modules.csv", tmp_path / "modules.csv")
    modules = mod.load_modules(tmp_path)
    assert mod.files_csv(tmp_path) == mod.FALLBACK_FILES
    assert [m["no"] for m in modules] == list(range(1, 15)) and modules[4]["paths"] == ["lms/loans/"]


def test_stopper_gets_the_hashes_of_its_test_subset(tmp_path, monkeypatch):
    # Nisa, 29 November: the full set's hashes with a subset made run_tests.py report the other files as removed (3)
    _, toolkit, code, rec = start(tmp_path, monkeypatch, [{"write": BETTER_LOANS}, {"write": BETTER_CORE}])
    assert code == 0
    loans = toolkit.scopes[0]
    sub, hashes = Path(loans["tests"]), json.loads(Path(loans["hashes"]).read_text())
    assert hashes == common.test_hashes.compute(sub) and "feedback/test_core.py" not in hashes
    assert common.test_hashes.is_unchanged(common.test_hashes.compare(hashes, common.test_hashes.compute(sub)))
    full = json.loads((tmp_path / "work-m1" / "test-hashes.json").read_text())
    assert common.test_hashes.compare(full, common.test_hashes.compute(sub))["removed"]    # the old bug
    assert all(full[k] == v for k, v in hashes.items())                                    # same protected files


def test_a_subset_that_differs_from_the_runs_tests_stops(tmp_path):
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "conftest.py").write_text("x = 1\n")
    try:
        run_modules.write_subset_hashes(tmp_path / "t", {"conftest.py": "0" * 64}, tmp_path / "h.json")
    except common.EngineError as exc:
        assert "conftest.py" in str(exc)
    else:
        raise AssertionError("no error")


def test_resume_keeps_the_settings_of_the_start(tmp_path, monkeypatch):
    calls = [{"write": BETTER_LOANS}, {"limit": True}, {"write": BETTER_CORE}]
    project, toolkit, code, rec = start(tmp_path, monkeypatch, calls, "--effort", "medium", "--compact-window", "150000")
    assert code == common.EXIT_LIMIT and rec["effort"] == "medium"
    resumed = run_modules.main(["--approach", "single", *support.argv(project, "m1", "--resume-run")], toolkit)
    rec = json.loads((tmp_path / "out" / "single" / "m1" / "run.json").read_text())
    assert resumed == 0 and any(k.startswith("effort:") for k in rec["resume_settings_kept"])
    last = support.fake_args(tmp_path, 3)
    assert last[last.index("--effort") + 1] == "medium"
    env = json.loads(next(tmp_path.glob("work-*/session/fake-call-3.json")).read_text())["env"]
    assert env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] == "150000"


def test_a_failed_stopper_attempt_keeps_its_error_messages(tmp_path, monkeypatch):
    broken = {"lms/loans/service.py": "def fee(days):\n    return 0\n",
              "lms/loans/quality.json": quality(fail={"feedback": ["T-A-02-a"]})}
    calls = [{"write": broken}, {"write": BETTER_LOANS}, {"write": BETTER_CORE}]
    _, _, code, rec = start(tmp_path, monkeypatch, calls, run_id="f1")
    assert code == 0 and [a["passed"] for a in rec["modules"][0]["attempts"]] == [False, True]
    modules = tmp_path / "out" / "single" / "f1" / "modules"
    failed = (modules / "m05" / "a1" / "feedback.txt").read_text()
    assert failed.startswith("Stopper failed:\n- ") and "regression" in failed
    assert "T-A-02-a: AssertionError" in failed                           # the message of the failing test (K2)
    assert not (modules / "m05" / "a2" / "feedback.txt").exists()        # a passed attempt has nothing to keep


class StartEatingToolkit(ScopedToolkit):
    """After the first measurement the files at the root of start/.../lms disappear, as in pilot-sm01; every
    measurement checks that the starting code it compares with is whole."""

    def __init__(self):
        super().__init__()
        self.seen = 0

    def measure(self, run, tree, out, label, code_sha, test_set, previous_best, **scope):
        assert (run.ws.start / "lms" / "__init__.py").is_file()
        self.seen += 1
        result = super().measure(run, tree, out, label, code_sha, test_set, previous_best, **scope)
        if self.seen == 1:
            for path in (run.ws.start / "lms").glob("*.py"):
                path.unlink()
            (run.ws.start / "lms" / "__pycache__").mkdir(exist_ok=True)       # left out of the check
            (run.ws.start / "lms" / "__pycache__" / "x.pyc").write_bytes(b"0")
        return result


def test_a_damaged_starting_code_is_restored_before_the_next_measurement(tmp_path, monkeypatch):
    project = make_modules_project(tmp_path)
    support.scenario(monkeypatch, tmp_path, [{"write": BETTER_LOANS}, {"write": BETTER_CORE}])
    code = run_modules.main(["--approach", "single", *support.argv(project, "s1")], StartEatingToolkit())
    rec = json.loads((tmp_path / "out" / "single" / "s1" / "run.json").read_text())
    assert code == 0 and rec["outcome"] == "success" and rec["valid"] is True
    (restored,) = rec["start_restored"]
    assert restored["before"] == "modules/m01/a1" and "lms/__init__.py" in restored["files"]
    assert any("starting code damaged" in e for e in map(str, rec["events"]))


def test_an_intact_starting_code_is_not_touched(tmp_path, monkeypatch):
    _, _, code, rec = start(tmp_path, monkeypatch, [{"write": BETTER_LOANS}, {"write": BETTER_CORE}], run_id="s2")
    assert code == 0 and "start_restored" not in rec


def test_runs_csv_counts_the_modules_and_the_rounds_inside_them(tmp_path, monkeypatch):
    broken = {"lms/loans/service.py": "def fee(days):\n    return 0\n",
              "lms/loans/quality.json": quality(fail={"feedback": ["T-A-02-a"]})}
    fixed = {"write": {"lms/loans/quality.json": quality(mean_cc=2.5, fail={}),
                       "lms/loans/service.py": "def fee(days):\n    return 2 * days\n"}, **DONE}
    calls = [{"write": broken}, fixed, {"write": BETTER_CORE}, DONE]
    _, _, code, rec = start(tmp_path, monkeypatch, calls, approach="iterative", run_id="i7")
    (row,) = support.read_runs(tmp_path)
    assert code == 0 and row["modules"] == "2" and row["modules_passed"] == "2"
    assert (row["modules_no_change"], row["modules_skipped"]) == ("0", "0")
    assert (row["code_rounds"], row["accepted_rounds"], row["rejected_rounds"]) == ("2", "2", "0")   # stopper
    assert (row["module_rounds"], row["module_rounds_rejected"]) == ("3", "1")    # Loans r1 (rejected), r2; Core r1
    inner = [x for m in rec["modules"] for a in m["attempts"] for x in a["rounds"]]
    stopper = [x["facts"] for x in rec["rounds"]] + list(rec["final"].values())
    want = sum({f["folder"]: f["wall_s"] for f in inner + stopper}.values())
    assert float(row["measure_s"]) == round(want, 1) and len({f["folder"] for f in inner + stopper}) == 6


def test_runs_csv_of_a_single_module_run_has_no_inner_rounds(tmp_path, monkeypatch):
    _, _, code, _ = start(tmp_path, monkeypatch, [{"write": BETTER_LOANS}, {"write": BETTER_CORE}], run_id="s7")
    (row,) = support.read_runs(tmp_path)
    assert code == 0 and row["modules_passed"] == "2" and row["module_rounds"] == "" and row["code_rounds"] == "2"


def test_an_older_runs_csv_is_rewritten_with_the_new_header(tmp_path, monkeypatch):
    old = [c for c in common.RUNS_COLUMNS if not c.startswith("module")]
    path = tmp_path / "out" / "runs.csv"
    path.parent.mkdir(parents=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=old)
        writer.writeheader()
        writer.writerow({c: "" for c in old} | {"run_id": "old1", "approach": "single", "measure_s": "12.5"})
    start(tmp_path, monkeypatch, [{"write": BETTER_LOANS}, {"write": BETTER_CORE}], run_id="s8")
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    assert reader.fieldnames == common.RUNS_COLUMNS
    assert [(r["run_id"], r["measure_s"], r["modules"]) for r in rows][0] == ("old1", "12.5", "")
    assert rows[1]["run_id"] == "s8" and rows[1]["modules"] == "2"
    assert not path.with_suffix(".csv.tmp").exists()


# --- 4 December: the next attempt is told why the previous one failed; network errors; limit cuts in Iterative ----

def prompt_of(tmp_path, number):
    args = support.fake_args(tmp_path, number)
    return args[args.index("-p") + 1]


def test_a_retry_is_told_which_tests_failed(tmp_path, monkeypatch):
    calls = [{"write": BROKEN_LOANS}, {"write": BETTER_LOANS}, {"write": BETTER_CORE}]
    _, _, code, rec = start(tmp_path, monkeypatch, calls, run_id="t1")
    assert code == 0 and [a["passed"] for a in rec["modules"][0]["attempts"]] == [False, True]
    first, retry, core = (prompt_of(tmp_path, n) for n in (1, 2, 3))
    assert first.startswith("Refactor ") and core.startswith("Refactor ")            # attempt 1: the prompt as it is
    assert retry.startswith("This is attempt 2 for this module.") and "T-A-02-a: AssertionError" in retry
    assert retry.endswith(first.replace("Loans", "Loans"))                          # then the module prompt unchanged
    saved = (tmp_path / "out" / "single" / "t1" / "modules" / "m05" / "a1" / "retry.txt").read_text()
    assert saved in retry and "Stopper" not in retry and "smell" not in retry.lower()
    assert rec["retry_prompt_sha256"]


class ApiToolkit(ScopedToolkit):
    """An API change, with the differences measure.py writes to openapi/diff.txt."""

    def measure(self, run, tree, out, label, code_sha, test_set, previous_best, **scope):
        result = super().measure(run, tree, out, label, code_sha, test_set, previous_best, **scope)
        if json.loads((out / "measure.json").read_text()).get("api_change_kind"):
            (out / "openapi").mkdir(exist_ok=True)
            (out / "openapi" / "diff.txt").write_text(
                'PATCH /books/{book_id} requestBody/content/application/json/schema/properties/title/type: "string" '
                '-> (missing)\n')
        return result


def test_a_retry_is_told_how_the_api_changed(tmp_path, monkeypatch):
    project = make_modules_project(tmp_path)
    api = {"lms/loans/service.py": "def fee(days):\n    return 2 * days\n", "lms/loans/quality.json": quality(api=True)}
    support.scenario(monkeypatch, tmp_path, [{"write": api}, {"write": BETTER_LOANS}, {"write": BETTER_CORE}])
    code = run_modules.main(["--approach", "single", *support.argv(project, "t2")], ApiToolkit())
    assert code == 0
    retry = prompt_of(tmp_path, 2)
    assert "The REST API changed: the OpenAPI schema differs from the original in these places" in retry
    assert 'PATCH /books/{book_id} requestBody/content/application/json/schema/properties/title/type' in retry


def test_iterative_retry_gets_the_note_on_its_first_call_only(tmp_path, monkeypatch):
    calls = [{"write": BETTER_LOANS}, DONE, {"write": BETTER_LOANS}, DONE, {"write": BETTER_CORE}, DONE]
    project = make_modules_project(tmp_path)
    support.scenario(monkeypatch, tmp_path, calls)

    class FailFirstStopper(ScopedToolkit):        # round 1 is accepted inside the attempt, the stopper then fails
        def measure(self, run, tree, out, label, code_sha, test_set, previous_best, **scope):
            if label.endswith("modules-m05-a1"):
                (tree / "lms" / "loans" / "quality.json").write_text(quality(fail={"feedback": ["T-A-02-a"]}))
            return super().measure(run, tree, out, label, code_sha, test_set, previous_best, **scope)

    code = run_modules.main(["--approach", "iterative", *support.argv(project, "t3")], FailFirstStopper())
    rec = json.loads((tmp_path / "out" / "iterative" / "t3" / "run.json").read_text())
    assert code == 0 and [a["passed"] for a in rec["modules"][0]["attempts"]] == [False, True]
    assert prompt_of(tmp_path, 3).startswith("This is attempt 2 for this module.")   # first call of attempt 2
    assert not prompt_of(tmp_path, 4).startswith("This is attempt")                  # its second call


def test_api_differences_name_the_operation_and_the_field():
    import measure
    def schema(title):
        return {"paths": {"/books/{book_id}": {"patch": {"requestBody": {"content": {"application/json": {
            "schema": {"$ref": "#/components/schemas/BookUpdate"}}}}}, "get": {"summary": "x"}}},
            "components": {"schemas": {"BookUpdate": {"properties": {"title": title}}}}}
    before, after = schema({"type": "string"}), schema({"anyOf": [{"type": "string"}, {"type": "null"}]})
    lines = measure.api_diff_lines(before, after)
    assert lines == ['PATCH /books/{book_id} requestBody/content/application/json/schema/properties/title/anyOf: '
                     '(missing) -> [{"type": "string"}, {"type": "null"}]',
                     'PATCH /books/{book_id} requestBody/content/application/json/schema/properties/title/type: '
                     '"string" -> (missing)']
    renamed = json.loads(json.dumps(before).replace("BookUpdate", "BookPatch"))
    assert measure.api_diff_lines(before, renamed) == ["the schema differs outside the operations (schema names or "
                                                       "top-level fields)"]
    many = schema({f"f{i}": i for i in range(50)})
    assert measure.api_diff_lines(before, many, limit=5)[-1] == "... and 46 more difference(s)"


def test_iterative_limit_cut_after_a_round_starts_the_attempt_again(tmp_path, monkeypatch):
    # found on 4 December: the round tag set before the cut stopped the restart ("tag ... already exists")
    project = make_modules_project(tmp_path)
    calls = [{"write": BETTER_LOANS}, {"limit": True}, {"write": BETTER_LOANS}, DONE, {"write": BETTER_CORE}, DONE]
    support.scenario(monkeypatch, tmp_path, calls)
    assert run_modules.main(["--approach", "iterative", *support.argv(project, "t4")], ScopedToolkit()) == \
        common.EXIT_LIMIT
    code = run_modules.main(["--approach", "iterative", *support.argv(project, "t4", "--resume-run")], ScopedToolkit())
    rec = json.loads((tmp_path / "out" / "iterative" / "t4" / "run.json").read_text())
    assert code == 0 and rec["outcome"] == "success"
    cut = rec["limit_cuts"][0]
    assert cut["tags_removed"] == ["exp/iterative/t4/m05-a1-r1"] and cut["discarded_calls"] == [1, 2]
    assert [r["tag"] for r in rec["modules"][0]["attempts"][0]["rounds"]] == ["exp/iterative/t4/m05-a1-r1"]


def test_a_network_error_starts_the_attempt_again_after_a_pause(tmp_path, monkeypatch):
    slept = []
    monkeypatch.setattr(common, "SLEEP", slept.append)
    calls = [{"write": BETTER_LOANS}, {"write": {"lms/core/half.py": "1\n"}, "network": True}, {"write": BETTER_CORE}]
    project, _, code, rec = start(tmp_path, monkeypatch, calls, run_id="t5")
    assert code == 0 and rec["outcome"] == "success" and slept == [run_modules.NETWORK_WAIT_S]
    (retry,) = rec["network_retries"]
    assert retry["module"] == 1 and retry["attempt"] == 1 and retry["discarded_calls"] == [2]
    assert "ENOTFOUND" in retry["error"]
    assert [a["attempt"] for a in rec["modules"][1]["attempts"]] == [1] and rec["modules"][1]["result"] == "passed"
    assert not (tmp_path / "work-t5" / "model" / "lms" / "core" / "half.py").exists()
    assert [c["status"] for c in rec["calls"]] == ["ok", "network", "ok"]


def test_iterative_network_error_after_a_round_drops_its_tag(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "SLEEP", lambda s: None)
    calls = [{"write": BETTER_LOANS}, {"network": True}, {"write": BETTER_LOANS}, DONE, {"write": BETTER_CORE}, DONE]
    _, _, code, rec = start(tmp_path, monkeypatch, calls, approach="iterative", run_id="t6")
    assert code == 0 and rec["network_retries"][0]["tags_removed"] == ["exp/iterative/t6/m05-a1-r1"]


def test_too_many_network_errors_make_the_run_invalid(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "SLEEP", lambda s: None)
    calls = [{"network": True}] * (run_modules.MAX_NETWORK_RETRIES + 1)
    _, _, code, rec = start(tmp_path, monkeypatch, calls, run_id="t7")
    assert code == common.EXIT_INVALID and rec["outcome"] == "invalid" and rec["valid"] is False
    assert len(rec["network_retries"]) == run_modules.MAX_NETWORK_RETRIES + 1
    assert rec["reasons"][0] == f"the API server could not be reached {run_modules.MAX_NETWORK_RETRIES + 1} times"


@pytest.mark.parametrize("result, stderr, status", [
    ({"is_error": True, "subtype": "success", "terminal_reason": "api_error",
      "result": "API Error: Can't reach the API server — check your internet or DNS (ENOTFOUND)"}, "", "network"),
    ({"is_error": True, "subtype": "error_during_execution", "api_error_status": 529, "result": "Overloaded"}, "",
     "network"),
    (None, "Error: getaddrinfo EAI_AGAIN api.anthropic.com", "network"),
    ({"is_error": True, "subtype": "success", "result": "Claude AI usage limit reached", "api_error_status": 429},
     "", "limit"),
    ({"is_error": True, "subtype": "success", "result": "Not logged in · Please run /login"}, "", "ok"),
])
def test_network_errors_are_told_apart(result, stderr, status):
    got, invalid = common.check_call({"init": None, "result": result}, stderr, None)
    assert got == status
    assert bool(invalid) == (status != "limit")      # outside module mode a network error still makes a run invalid


SCHEMA_RULE = ("The REST API includes its OpenAPI schema, and that schema must stay exactly the same: the names of the "
               "route functions and of the models, the types, defaults and constraints of the fields (also whether a "
               "field accepts null), and the docstrings of models and routes, of which none may be added, changed or "
               "removed. These names and docstrings appear in the schema; an alias does not keep a model's old name "
               "there, and a model name used in two files also carries the path of its file. Make no change that would "
               "alter the schema.")


def test_single_and_iterative_module_prompts_state_the_schema_rule():
    # 4 December (option b): the stopper keeps the OpenAPI schema exactly; all three approaches are told the same
    single = (REPO / "experiments" / "prompts" / "single-module.md").read_text(encoding="utf-8")
    assert single == (REPO / "experiments" / "prompts" / "iterative-module-round-1.md").read_text(encoding="utf-8")
    assert single.count(SCHEMA_RULE) == 1
    multi = REPO / "experiments" / "prompts" / "multiagent-module" / "refactoring.md"
    if SCHEMA_RULE[:60] in multi.read_text(encoding="utf-8"):       # once Nisa's change is in: the same words
        assert SCHEMA_RULE in multi.read_text(encoding="utf-8")
