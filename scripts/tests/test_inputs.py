"""Tests of the W1-W3 input generator (dataset/lms/inputs/generate_inputs.py, docs/metrics.md "Workloads")."""

from __future__ import annotations

import collections
import datetime as dt
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
INPUTS = REPO / "dataset" / "lms" / "inputs"
sys.path.insert(0, str(INPUTS))
sys.path.insert(0, str(REPO / "scripts" / "resources"))
import generate_inputs  # noqa: E402
import workloads  # noqa: E402

CODE = REPO / "dataset" / "lms" / "generated"
GENERATOR = INPUTS / "generate_inputs.py"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_two_runs_write_the_same_bytes(tmp_path):
    """Two fresh processes with different hash seeds give the same file (and the sha256 of checksums.sha256)."""
    digests = []
    for run, hash_seed in enumerate(("1", "2")):
        out = tmp_path / str(run)
        env = {**os.environ, "PYTHONHASHSEED": hash_seed, "PYTHONDONTWRITEBYTECODE": "1"}
        subprocess.run([sys.executable, str(GENERATOR), "--sizes", "100", "--out", str(out)], check=True, env=env,
                       capture_output=True)
        digests.append(sha(out / "books-100.json"))
    assert digests[0] == digests[1] == generate_inputs.read_checksums()["books-100.json"]


def test_checksums_file_is_current():
    """checksums.sha256 lists the three sizes; the two smaller ones are rebuilt here (the largest takes seconds)."""
    sums = generate_inputs.read_checksums()
    assert set(sums) == {f"books-{n}.json" for n in generate_inputs.SIZES}
    for books in (100, 10_000):
        content = generate_inputs.to_bytes(generate_inputs.generate(books))
        assert hashlib.sha256(content).hexdigest() == sums[f"books-{books}.json"]


def test_bytes_format():
    content = generate_inputs.to_bytes(generate_inputs.generate(100))
    assert content.endswith(b"}\n") and b"\r" not in content and b", " not in content[:200]
    assert "Ş".encode() in content  # ensure_ascii=False: Turkish letters as UTF-8, not \\u escapes


def test_content_fits_the_workloads():
    data = generate_inputs.generate(100)
    start, late_day = generate_inputs.START, generate_inputs.START + dt.timedelta(days=workloads.W3_LATE_DAYS)
    members = {m["id"]: m for m in data["members"]}
    copies = {c["id"]: c for c in data["copies"]}
    active = [m for m in data["members"] if m["status"] == "active"]
    # W3: active members whose membership is valid on the start day and after the 40-day jump
    assert active and all(dt.date.fromisoformat(m["valid_until"]) >= late_day for m in active)
    assert sum(c["status"] == "available" for c in data["copies"]) > len(data["copies"]) // 2
    open_loans = [loan for loan in data["loans"] if loan["status"] == "open"]
    assert open_loans and all(members[loan["member_id"]]["status"] == "passive" for loan in open_loans)
    assert all(copies[loan["copy_id"]]["status"] == "on_loan" for loan in open_loans)
    assert sum(c["status"] == "on_loan" for c in data["copies"]) == len(open_loans)
    # W2: closed loans in each of the 12 months before the start day
    closed = [loan for loan in data["loans"] if loan["status"] == "returned"]
    months = collections.Counter(loan["returned_on"][:7] for loan in closed)
    assert len(months) == 12 and all(loan["returned_on"] < start.isoformat() for loan in closed)
    # a copy is never lent twice at the same time
    per_copy = collections.defaultdict(list)
    for loan in data["loans"]:
        per_copy[loan["copy_id"]].append((loan["loan_date"], loan["returned_on"] or start.isoformat()))
    for spans in per_copy.values():
        spans.sort()
        assert all(later[0] > earlier[1] for earlier, later in zip(spans, spans[1:]))
    # W1: the words it searches for
    titles = [b["title"].lower().split() for b in data["books"]]
    assert all(any(word in t for t in titles) for word in ("the", "data", "history"))


@pytest.fixture
def input_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".work").mkdir()
    path = tmp_path / "books-100.json"
    path.write_bytes(generate_inputs.to_bytes(generate_inputs.generate(100)))
    return path


@pytest.mark.parametrize("workload", ["W1", "W2", "W3"])
def test_the_lms_imports_it_and_the_workloads_run(input_file, workload, monkeypatch):
    monkeypatch.setattr(workloads, "W3_CYCLES", 25)
    result = workloads.run(CODE, input_file, workload, "time")
    assert result["requests"] > 0 and result["wall_s"] > 0
