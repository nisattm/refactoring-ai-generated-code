"""scripts/compare_modes.py on the committed records of the single-piece trial runs, and with a made-up module mode run."""

from __future__ import annotations

import csv
import json
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import compare_modes  # noqa: E402


def cells(text: str, label: str) -> list[str]:
    line = next(x for x in text.splitlines() if x.startswith(f"| {label} |"))
    return [c.strip() for c in line.strip().strip("|").split("|")][1:]


def runs_row(path: str, run_id: str) -> dict:
    with (REPO / path).open(newline="", encoding="utf-8") as handle:
        return [r for r in csv.DictReader(handle) if r["run_id"] == run_id][-1]


@pytest.fixture(scope="module")
def committed() -> str:
    return compare_modes.report(REPO, {})


def test_single_piece_columns_come_from_runs_csv(committed):
    assert cells(committed, "Run") == ["`scale-s01`", "`scale-i01`", "`m01c`", "", "", ""]
    for column, (path, run_id, _) in enumerate(compare_modes.SINGLE_PIECE.values()):
        row = runs_row(path, run_id)
        for key, label in compare_modes.METRICS.items():
            shown = cells(committed, label)[column]
            assert shown.startswith(f"{float(row[f'{key}_start']):g} → {float(row[f'{key}_best']):g} (")
        assert cells(committed, "Cost (list price, USD)")[column] == f"{float(row['usd_diff']):.2f}"
        assert cells(committed, "Claude time (min)")[column] == f"{float(row['claude_s']) / 60:.1f}"


def test_the_last_row_of_a_run_counts_and_the_others_are_listed(committed):
    assert cells(committed, "Outcome")[2] == "success"                  # m01c: the row of --rejudge-run
    listed = committed.split("that are not in the table")[1]
    for run_id in ("scale-m01", "m01", "m01b", "m01c"):
        assert f"- `{run_id}` (finished" in listed
    assert "13.20 USD lost" in listed and "`scale-s01`" not in listed


def test_settings_that_differ_are_named(committed):
    different = next(x for x in committed.splitlines() if x.startswith("**Not the same"))
    assert "Compaction window" in different and "Effort" not in different and "Starting code" not in different


def test_module_columns_stay_empty_without_a_run(committed):
    for label in compare_modes.MODULE_ROWS:
        assert cells(committed, label) == ["—", "—", "—", "", "", ""]


def test_a_module_mode_run_fills_its_column(tmp_path):
    row = runs_row("results/experiments/runs.csv", "m01c")
    run = tmp_path / "multiagent" / "mm01"
    run.mkdir(parents=True)
    with (tmp_path / "runs.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row))
        writer.writeheader()
        writer.writerow({**row, "run_id": "mm01", "note": ""})
    record = {"mode": "modules", "module_results": {"passed": 3, "skipped": 1, "no_change": 2},
              "analyzer_skip_counts": {"analyzer_none": 1, "analyzer_missing": 1}, "pauses": 2, "calls": [],
              "rounds": [{"accepted": False, "facts": {"folder": "modules/m05/a1"}},
                         {"accepted": True, "facts": {"folder": "modules\\m05\\a2"}}],
              "final": {"best": {"folder": "final"}, "last": {"folder": "final"}}}
    (run / "run.json").write_text(json.dumps(record), encoding="utf-8")
    text = compare_modes.report(REPO, {"multiagent": run})
    assert cells(text, "Run")[3:] == ["", "", "`mm01`"]
    assert cells(text, "Modules passed / skipped / no change")[5] == "3 / 1 / 2"
    assert cells(text, "Failed stopper attempts")[5] == "1" and cells(text, "Measurements")[5] == "3"
    assert cells(text, "No call: Analyzer NONE / section missing (part of no change)")[5] == "1 / 1"
    assert cells(text, "Usage-limit pauses")[5] == "2" and str(tmp_path) not in text


def test_out_file_and_a_missing_run(tmp_path, capsys):
    out = tmp_path / "week7" / "table.md"
    assert compare_modes.main(["--out", str(out)]) == 0
    assert out.read_bytes().decode("utf-8") == compare_modes.report(REPO, {})
    assert compare_modes.main(["--repo", str(tmp_path)]) == 2
    assert "not found" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        compare_modes.main(["--module", "other=x"])
    shutil.rmtree(out.parent)
