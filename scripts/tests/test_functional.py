"""Tests of scripts/functional.py (functional correctness of the runs, Week 7 comparison item 3)."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import functional  # noqa: E402

HEADER = ("run_id", "approach", "repetition", "start_ref", "outcome", "valid", "run_successful", "modules",
          "modules_passed", "modules_no_change", "modules_skipped")


def compare(regressions: list[dict], flaky: list[str] = ()) -> dict:
    heldout_reg = sum(1 for r in regressions if r["set"] == "heldout")
    feedback_reg = len(regressions) - heldout_reg
    return {"tests": {
        "regressions": regressions,
        "regressions_confirmed": sum(1 for r in regressions if r["confirmed"]),
        "regressions_unconfirmed": sum(1 for r in regressions if not r["confirmed"]),
        "excluded_flaky": list(flaky), "lost_cases": [], "new_passing": [],
        "sets": {"feedback": {"before_passed": 905, "after_passed": 905 - feedback_reg, "regressions": feedback_reg,
                              "baseline_failing": 0},
                 "heldout": {"before_passed": 794, "after_passed": 794 - heldout_reg, "regressions": heldout_reg,
                             "baseline_failing": 1}},
    }}


def make_records(tmp: Path) -> Path:
    runs = tmp / "experiments"
    rows = [
        ("s1", "single", "1", "v0-ai-baseline", "success", "true", "true", "29", "29", "0", "0"),
        ("s2", "single", "2", "v0-ai-baseline", "failed", "true", "false", "29", "28", "0", "1"),
        ("i1", "iterative", "1", "v0-ai-baseline", "success", "true", "true", "29", "27", "2", "0"),
        ("x1", "single", "3", "v0-ai-baseline", "invalid", "false", "", "29", "", "", ""),
        ("i2", "iterative", "2", "v0-ai-baseline", "success", "true", "true", "29", "29", "0", "0"),
    ]
    runs.mkdir(parents=True)
    with (runs / "runs.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        writer.writerows(rows)
    results = {
        ("single", "s1"): compare([]),
        ("single", "s2"): compare([
            {"set": "heldout", "case": "T-A-01-b", "module": "18", "type": "Error", "before": "passed",
             "after": "failed", "repeat_results": ["failed", "failed"], "confirmed": True},
            {"set": "feedback", "case": "T-B-03-a", "module": "4", "type": "AssertionError", "before": "passed",
             "after": "failed", "repeat_results": ["failed", "passed"], "confirmed": False}]),
        ("iterative", "i1"): compare([], flaky=["T-C-05-a"]),
    }
    for (approach, rid), data in results.items():
        folder = runs / approach / rid / "final" / "compare"
        folder.mkdir(parents=True)
        (folder / "compare.json").write_text(json.dumps(data), encoding="utf-8")
    return runs / "runs.csv"


def test_summary_counts_confirmed_regressions_only(tmp_path):
    out = tmp_path / "out"
    assert functional.main(["--runs-csv", str(make_records(tmp_path)), "--out", str(out)]) == 0
    with (out / "runs.csv").open(encoding="utf-8") as handle:
        rows = {r["run_id"]: r for r in csv.DictReader(handle)}
    assert set(rows) == {"s1", "s2", "i1", "i2"}  # x1 is not valid
    assert rows["s2"]["regressions_confirmed"] == "1" and rows["s2"]["regressions_unconfirmed"] == "1"
    assert rows["s2"]["heldout_after"] == "793" and rows["s2"]["feedback_after"] == "904"
    assert rows["i1"]["excluded_flaky"] == "1" and rows["i1"]["regressions_confirmed"] == "0"
    assert rows["i2"]["compare_file"] == "missing"
    with (out / "regressions.csv").open(encoding="utf-8") as handle:
        regressions = list(csv.DictReader(handle))
    assert [(r["case"], r["confirmed"], r["repeat_results"]) for r in regressions] == [
        ("T-A-01-b", "true", "failed/failed"), ("T-B-03-a", "false", "failed/passed")]
    text = (out / "report.md").read_text(encoding="utf-8")
    assert "| single | 2 | 1 of 2 | 1 | 0.5 (0–1) | 1 | 1 of 2 |" in text
    assert "| iterative | 2 | 1 of 1 | 0 | 0 (0–0) | 0 | 2 of 2 |" in text
    assert "| i2 | iterative | success | – | no final comparison |" in text
    assert "| x1 | not valid |" in text


def test_exclude_leaves_a_run_out(tmp_path):
    out = tmp_path / "out"
    functional.main(["--runs-csv", str(make_records(tmp_path)), "--out", str(out), "--exclude", "s2"])
    text = (out / "report.md").read_text(encoding="utf-8")
    assert "| s2 | excluded by --exclude |" in text and "excluded: s2" in text
    assert (out / "regressions.csv").read_text(encoding="utf-8").strip().count("\n") == 0


def test_not_main_runs_are_left_out_unless_included(tmp_path):
    import stats

    rows = [{"run_id": rid, "approach": "single", "valid": "true", "start_ref": "v0-ai-baseline", "modules": "29",
             "_csv": str(tmp_path / "runs.csv")} for rid in ("sm01b", "sm02")]
    used, left_out = stats.select(rows, tmp_path, "v0-ai-baseline", "modules", set(), set())
    assert [r["run_id"] for r in used] == ["sm02"]
    assert left_out == [("sm01b", stats.NOT_MAIN_RUNS["sm01b"])]
    used, _ = stats.select(rows, tmp_path, "v0-ai-baseline", "modules", {"sm01b", "sm02"}, set())
    assert [r["run_id"] for r in used] == ["sm01b", "sm02"]


def write_tests(path: Path, rows: list[tuple[str, str, str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(("case", "module", "table", "type", "set", "result"))
        writer.writerows((case, "1", "t", kind, cset, result) for case, kind, cset, result in rows)


def test_per_case_type(tmp_path):
    runs_csv = make_records(tmp_path)
    start = tmp_path / "start-tests.csv"
    write_tests(start, [("T-A-01-b", "Error", "heldout", "passed"), ("T-B-03-a", "Normal", "feedback", "passed"),
                        ("T-C-05-a", "Boundary", "feedback", "failed"), ("T-D-07-a", "Normal", "feedback", "passed")])
    experiments = runs_csv.parent
    write_tests(experiments / "single" / "s1" / "final" / "tests" / "tests.csv",
                [("T-A-01-b", "Error", "heldout", "passed"), ("T-B-03-a", "Normal", "feedback", "passed"),
                 ("T-C-05-a", "Boundary", "feedback", "passed"), ("T-D-07-a", "Normal", "feedback", "passed")])
    write_tests(experiments / "single" / "s2" / "final" / "tests" / "tests.csv",
                [("T-A-01-b", "Error", "heldout", "failed"), ("T-B-03-a", "Normal", "feedback", "failed"),
                 ("T-C-05-a", "Boundary", "feedback", "failed"), ("T-D-07-a", "Normal", "feedback", "passed")])
    out = tmp_path / "out"
    functional.main(["--runs-csv", str(runs_csv), "--start-tests", str(start), "--out", str(out)])
    with (out / "types.csv").open(encoding="utf-8") as handle:
        types = {(r["run_id"], r["type"]): r for r in csv.DictReader(handle)}
    assert [k for k in types if k[0] == "s1"] == [("s1", "Normal"), ("s1", "Boundary"), ("s1", "Error")]
    assert types[("s1", "Boundary")]["new_passing"] == "1" and types[("s1", "Boundary")]["analysis_run"] == "true"
    assert types[("s2", "Error")]["passed_end"] == "0" and types[("s2", "Error")]["regressions_confirmed"] == "1"
    assert types[("s2", "Normal")]["regressions_confirmed"] == "0"  # T-B-03-a is not confirmed
    assert types[("s2", "Normal")]["analysis_run"] == "false"
    with (out / "runs.csv").open(encoding="utf-8") as handle:
        flags = {r["run_id"]: r["analysis_run"] for r in csv.DictReader(handle)}
    assert flags == {"s1": "true", "s2": "false", "i1": "true", "i2": "false"}
    text = (out / "report.md").read_text(encoding="utf-8")
    assert "| Type | Cases | Start | s1 (single) | i1 (iterative) | Single range |" in text
    assert "| Error | 1 | 1 | 1 | – | 0–1 |" in text
    assert "| **s1** (analysis) | single |" in text
