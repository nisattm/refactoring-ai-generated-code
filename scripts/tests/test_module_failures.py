"""scripts/module_failures.py on a made-up module mode run: the failed stopper attempts, the metrics against the code
the module started from, the error message from the stopper's feedback.txt and the Multi-Agent cell."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import module_failures  # noqa: E402

START = {"mean_cc": 3.0, "mean_cognitive": 2.0, "mi_weighted": 40.0, "duplication_pct": 3.0, "smell_count": 100}


def facts(folder: str, *, cases=(), api_changed=False, loads=True, status="ok", invalid=(), **after) -> dict:
    values = {**START, **after}
    return {"status": status, "folder": folder, "regressions": len(cases), "regression_cases": list(cases),
            "api_changed": api_changed, "api_loads": loads, "api_change_kind": "real API change" if api_changed else None,
            "invalid_metrics": list(invalid),
            "primary": {name: {"before": START[name], "after": value} for name, value in values.items()}}


def make_run(tmp_path: Path, rounds: list, modules: list, **record) -> Path:
    run = tmp_path / "out" / "multiagent" / "mm01"
    run.mkdir(parents=True)
    (run / "run.json").write_text(json.dumps({
        "mode": "modules", "run_id": "mm01", "approach": "multiagent", "baseline_primary": START,
        "modules": modules, "rounds": rounds, **record}), encoding="utf-8")
    return run


def write_feedback(run: Path, folder: str, text: str) -> None:
    (run / folder).mkdir(parents=True, exist_ok=True)
    (run / folder / "feedback.txt").write_text(text, encoding="utf-8")


def module(no: int, name: str, result: str, attempts: int) -> dict:
    return {"no": no, "name": name, "result": result, "attempts": [{}] * attempts}


def attempt(no: int, k: int, accepted: bool, f: dict, call: int = 2) -> dict:
    return {"module": no, "attempt": k, "accepted": accepted, "facts": f, "call": call, "diff_lines": 12}


def test_only_failed_attempts_and_the_metrics_against_the_start_of_the_module(tmp_path):
    rounds = [
        attempt(3, 1, True, facts("modules/m03/a1", mean_cc=2.5)),               # the code is now at CC 2.5
        attempt(5, 1, False, facts("modules/m05/a1", cases=["T-LOAN-01-a"], mean_cc=2.8)),
        attempt(5, 2, False, facts("modules\\m05\\a2", api_changed=True, mean_cc=2.5, smell_count=99)),
        attempt(5, 3, False, facts("modules/m05/a3", loads=False, status="not_measurable", invalid=["mean_cc"],
                                   mean_cc=None)),
        attempt(7, 1, False, facts("modules/m07/a1", status="timeout")),
        attempt(7, 2, True, facts("modules/m07/a2")),
    ]
    modules = [module(3, "Members", "passed", 1), module(5, "Loans and returns", "skipped", 3),
               module(7, "Fines", "passed", 2)]
    run = make_run(tmp_path, rounds, modules, analyzer_skip_counts={"analyzer_none": 2, "analyzer_missing": 1})
    write_feedback(run, "modules/m05/a2", "Stopper failed:\n- API changed (real API change)\n")
    write_feedback(run, "modules/m05/a3", "Stopper failed:\n- the code does not load\n\nMeasurement problems:\n"
                                          "- analyze exited with 4 (see analyze.log)\n")
    record = json.loads((run / "run.json").read_text())
    rows = module_failures.failure_rows(run, record)
    assert [(r["Module"], r["Attempt"]) for r in rows] == [("5 Loans and returns", "1 of 3"),
                                                           ("5 Loans and returns", "2 of 3"),
                                                           ("5 Loans and returns", "3 of 3"), ("7 Fines", "1 of 2")]
    first, second, third, fourth = rows
    # CC 2.8 is better than the starting 3.0 but worse than the 2.5 the module started from
    assert first["Worsened metrics"] == "mean_cc +0.3" and first["Error type"] == "test regression"
    assert first["Failing tests"] == "1: T-LOAN-01-a" and first["Module result"] == "skipped"
    assert first["Error message"] == module_failures.NOT_RECORDED and first["API change"] == "none"
    assert second["Error message"] == "—"                                # reasons only: they are in the other columns
    assert third["Error message"] == "- analyze exited with 4 (see analyze.log)"
    assert second["Error type"] == "API change" and second["API change"] == "real API change"
    assert second["Worsened metrics"] == "none"
    assert third["Error type"] == "code does not load, metric not measurable" and third["API change"] == "does not load"
    assert fourth["Error type"] == "test timeout" and fourth["Module result"] == "passed after a retry"
    assert fourth["Diff lines"] == "12"
    assert {r["Multi-Agent: returns / Reviewer / reads outside"] for r in rows} == {"—"}
    text = module_failures.report(run)
    assert "Modules: 3; skipped 1; passed after a retry 1; failed stopper attempts 4." in text
    assert "Analyzer NONE 2, Analyzer section missing 1" in text


def test_error_message_from_the_stoppers_file_and_the_multiagent_cell(tmp_path):
    rounds = [attempt(5, 1, False, facts("modules\\m05\\a1", cases=["T-LOAN-01-a"]))]
    calls = [{"module": 5, "call": 2, "returns": 2, "reviewer_verdicts": ["REJECT", "APPROVE"],
              "outside_module_reads": {"refactoring": {"count": 3}, "reviewer": {"count": 1}}}]
    run = make_run(tmp_path, rounds, [module(5, "Loans and returns", "skipped", 1)], module_calls=calls)
    # the format of run_modules.write_failure_feedback (#171), with a pipe that must not break the table
    write_feedback(run, "modules/m05/a1", "Stopper failed:\n- 1 test regression(s): T-LOAN-01-a\n\n"
                   + module_failures.feedback.HEADER + "\n- T-LOAN-01-a\n  AssertionError: assert 'a|b' == 'c'\n"
                   "  at lms/loans/service.py:5\n")
    row = module_failures.failure_rows(run, json.loads((run / "run.json").read_text()))[0]
    assert row["Error message"] == "- T-LOAN-01-a<br>AssertionError: assert 'a|b' == 'c'<br>at lms/loans/service.py:5"
    assert row["Multi-Agent: returns / Reviewer / reads outside"] == "2 / REJECT, APPROVE / 4"
    assert "'a\\|b'" in module_failures.report(run)


def test_no_failure_out_file_and_not_a_module_run(tmp_path, capsys):
    run = make_run(tmp_path, [attempt(5, 1, True, facts("modules/m05/a1"))],
                   [module(5, "Loans and returns", "passed", 1)])
    out = tmp_path / "week7" / "failures.md"
    assert module_failures.main([str(run), "--out", str(out)]) == 0
    assert "No stopper attempt failed." in out.read_text(encoding="utf-8")
    assert module_failures.main([str(REPO / "results" / "experiments" / "multiagent" / "m01c")]) == 2
    assert "no module mode run" in capsys.readouterr().err
