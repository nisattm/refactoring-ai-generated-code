"""Tests of scripts/resources (W1-W3, docs/metrics.md): the workloads run on the LMS and the runner writes its files."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "resources"))
import measure_resources  # noqa: E402
import workloads  # noqa: E402

CODE = REPO / "dataset" / "lms" / "generated"


def dataset(books: int = 30) -> dict:
    """A small valid input in the import format (requirements section 22.1)."""
    def isbn(i: int) -> str:
        digits = f"978{i:09d}"
        total = sum((1 if k % 2 == 0 else 3) * int(c) for k, c in enumerate(digits))
        return digits + str((10 - total % 10) % 10)

    return {
        "format_version": 1,
        "branches": [{"id": 1, "code": "MERKEZ", "name": "Central", "address": "", "is_active": True}],
        "authors": [{"id": 1, "name": "Sabahattin Ali"}, {"id": 2, "name": "Orhan Pamuk"}],
        "publishers": [{"id": 1, "name": "Example Publishing"}],
        "books": [{"id": i, "isbn": isbn(i), "title": f"The data history {i}", "subtitle": None, "author_ids": [1 + i % 2],
                   "publisher_id": 1, "publication_year": 1950 + i, "language": "en", "classification": "813.54"}
                  for i in range(1, books + 1)],
        "copies": [{"id": i, "book_id": i, "barcode": f"C{i:06d}", "home_branch_id": 1, "current_branch_id": 1,
                    "price": "150.00", "status": "available", "acquired_on": "2025-09-01", "shelf_location": None}
                   for i in range(1, books + 1)],
        "members": [{"id": i, "full_name": f"Member {i}", "email": f"m{i}@example.edu.tr", "phone": None,
                     "membership_type": "student", "university_id": f"2023{i:04d}", "home_branch_id": 1,
                     "status": "active", "membership_start": "2026-09-15", "valid_until": "2030-09-14"}
                    for i in range(1, 6)],
        "loans": [],
    }


@pytest.fixture
def input_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".work").mkdir()
    path = tmp_path / "books-30.json"
    path.write_text(json.dumps(dataset()), encoding="utf-8")
    return path


@pytest.mark.parametrize("workload", ["W1", "W2"])
def test_workload_time_and_memory(input_file, workload):
    timed = workloads.run(CODE, input_file, workload, "time")
    assert timed["requests"] > 0 and timed["wall_s"] > 0 and timed["cpu_s"] > 0 and timed["peak_rss_bytes"] > 0
    memory = workloads.run(CODE, input_file, workload, "memory")
    assert memory["heap_peak_bytes"] > 0 and "wall_s" not in memory


def test_w3_cycles_with_late_returns_and_payments(input_file, monkeypatch):
    monkeypatch.setattr(workloads, "W3_CYCLES", 10)
    result = workloads.run(CODE, input_file, "W3", "time")
    # 10 cycles x (loan + return) + 2 late cycles x (balance + payment)
    assert result["requests"] == 24


def test_template_is_written_once_and_reused(input_file, tmp_path):
    template = tmp_path / "db.sqlite"
    first = workloads.run(CODE, input_file, "W1", "time", template)
    assert template.is_file()
    stamp = template.stat().st_mtime_ns
    second = workloads.run(CODE, input_file, "W1", "time", template)
    assert template.stat().st_mtime_ns == stamp and second["requests"] == first["requests"]


def test_runner_writes_raw_summary_and_machine(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "books-30.json").write_text(json.dumps(dataset()), encoding="utf-8")
    out = tmp_path / "out"
    assert measure_resources.main(["--ref", "HEAD", "--inputs", str(inputs), "--out", str(out), "--sizes", "30",
                                   "--workloads", "W2", "--repeat", "2", "--warmup", "0"]) == 0
    raw = list(csv.DictReader((out / "raw.csv").open(encoding="utf-8")))
    assert [(r["mode"], r["repetition"]) for r in raw] == [("time", "1"), ("time", "2"), ("memory", "1"), ("memory", "2")]
    summary = {(r["workload"], r["measure"]): r for r in csv.DictReader((out / "summary.csv").open(encoding="utf-8"))}
    assert set(summary) == {("W2", m) for m in ("wall_s", "cpu_s", "peak_rss_bytes", "rss_growth_bytes", "heap_peak_bytes")}
    assert summary[("W2", "wall_s")]["n"] == "2"
    machine = json.loads((out / "machine.json").read_text(encoding="utf-8"))
    assert machine["ref"] == "HEAD" and len(machine["code_sha"]) == 40
    assert len(machine["inputs_sha256"]["books-30.json"]) == 64
    assert not any((REPO / ".work").glob("resources-*"))  # the exported code is removed


def test_quartiles():
    assert measure_resources.quartiles([5.0]) == (5.0, 5.0, 5.0)
    assert measure_resources.quartiles([1.0, 2.0, 3.0, 4.0, 5.0]) == (2.0, 3.0, 4.0)


def test_inputs_must_match_checksums(tmp_path):
    (tmp_path / "books-30.json").write_text("{}", encoding="utf-8")
    assert len(measure_resources.check_inputs(tmp_path, ["30"])["books-30.json"]) == 64  # no listing: any input
    (tmp_path / "checksums.sha256").write_text("0" * 64 + "  books-30.json\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="differs"):
        measure_resources.check_inputs(tmp_path, ["30"])
    with pytest.raises(SystemExit, match="missing input"):
        measure_resources.check_inputs(tmp_path, ["100"])


def test_w3_returns_copies_at_their_own_branch(input_file, monkeypatch, tmp_path):
    data = dataset()
    data["branches"].append({"id": 2, "code": "KAMPUS", "name": "Campus", "address": "", "is_active": True})
    data["copies"] = data["copies"][:2]
    data["copies"][1].update(home_branch_id=2, current_branch_id=2)
    path = tmp_path / "two-branches.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(workloads, "W3_CYCLES", 6)  # each copy is lent three times: it must be back on the shelf
    assert workloads.run(CODE, path, "W3", "time")["requests"] == 14
