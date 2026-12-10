"""Tests of tool/testgen/stabilize.py (run with pytest; no coverage needed)."""

import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("stabilize", HERE.parent / "stabilize.py")
stabilize = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stabilize)

MODULE = '''
class Box:
    def __init__(self, n):
        self.n = n
        self._secret = n * 2
'''

TESTS = '''
import os
import pytest
import box as module_0


def test_case_0():
    box_0 = module_0.Box(3)
    assert f"{type(box_0).__module__}.{type(box_0).__qualname__}" == "box.Box"
    assert box_0.n == 3
    assert box_0._secret == 6


def test_case_1():
    assert module_0.Box.__init__ is not None
    assert module_0.Box(1).n == 1


def test_case_flaky():
    path = os.path.join(os.environ["FLAKY_DIR"], "count")
    count = int(open(path).read()) if os.path.exists(path) else 0
    open(path, "w").write(str(count + 1))
    assert count == 0


def test_case_wrong():
    assert module_0.Box(2).n == 5


@pytest.mark.xfail(strict=True)
def test_case_raises():
    module_0.Box()
'''


def test_filters_internal_assertions_and_drops_unstable_tests(tmp_path, monkeypatch):
    code = tmp_path / "code"
    code.mkdir()
    (code / "box.py").write_text(MODULE)
    tests = tmp_path / "gen.py"
    tests.write_text(TESTS)
    monkeypatch.setenv("FLAKY_DIR", str(tmp_path))

    summary = stabilize.stabilize(tests, code, "box", tmp_path / "out", runs=2)

    assert summary["tests_generated"] == 5
    assert summary["tests_dropped"] == ["test_case_flaky", "test_case_wrong"]
    assert summary["tests_kept"] == 3
    assert summary["assertions_removed"] == {"type name": 1, "private attribute": 1, "class attribute": 1}
    kept = (tmp_path / "out" / "test_box.py").read_text()
    assert "_secret" not in kept and "__qualname__" not in kept
    assert "assert box_0.n == 3" in kept
    assert "test_case_raises" in kept
    assert json.loads((tmp_path / "out" / "summary.json").read_text())["tests_kept"] == 3
