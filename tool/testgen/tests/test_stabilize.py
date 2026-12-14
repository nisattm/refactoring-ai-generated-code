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


spec2 = importlib.util.spec_from_file_location("claude_tests", HERE.parent / "claude_tests.py")
claude_tests = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(claude_tests)

SOURCE = '''
def add(a, b):
    if a < 0:
        return 0
    return a + b


def _helper():
    return 1


class Box:
    def __init__(self, n):
        self.n = n

    def double(self):
        return self.n * 2

    def _hidden(self):
        return 0
'''


def test_claude_targets_uncovered_functions_and_plan_b(tmp_path):
    code = tmp_path / "code"
    code.mkdir()
    (code / "box.py").write_text(SOURCE)
    source = claude_tests.module_file(code, "box")

    every = claude_tests.targets(source, None)
    assert [t["function"] for t in every] == ["add", "Box.__init__", "Box.double"]
    assert every[0]["reason"].startswith("plan B")

    coverage = {"files": {"/code/box.py": {"missing_lines": [4, 8, 17]}}}
    gaps = claude_tests.targets(source, coverage)
    assert gaps == [{"function": "add", "reason": "uncovered lines", "lines": [4]},
                    {"function": "Box.double", "reason": "uncovered lines", "lines": [17]}]

    text = claude_tests.prompt("box", "/work/code/box.py", "/work/out/test_box_claude.py", gaps)
    assert "`add` (uncovered lines 4)" in text and "import box" in text


def test_claude_batches_and_merge(tmp_path):
    items = [{"function": f"f{i}"} for i in range(12)]
    groups = claude_tests.batches(items, 5)
    assert [len(g) for g in groups] == [4, 4, 4]
    assert sorted(t["function"] for g in groups for t in g) == sorted(t["function"] for t in items)
    assert claude_tests.batches([], 5) == []

    text = claude_tests.prompt("box", "/work/code/box.py", "/work/out/test_box_claude_2.py", groups[1], "b2")
    assert "`test_b2_`" in text and "`_b2_`" in text
    assert "test_b2_" not in claude_tests.prompt("box", "/p", "/t", groups[1])

    (tmp_path / "test_box_claude_1.py").write_text(
        "import pytest\nimport box\n\ndef _b1_make():\n    return box.Box(1)\n\ndef test_b1_n():\n    assert _b1_make().n == 1\n")
    (tmp_path / "test_box_claude_2.py").write_text(
        "import box\nfrom box import Box\n\ndef test_b2_n():\n    assert Box(2).n == 2\n\ndef test_b1_n():\n    assert False\n")
    info = claude_tests.merge(sorted(tmp_path.glob("test_box_claude_*.py")), tmp_path / "test_box_claude.py")
    merged = (tmp_path / "test_box_claude.py").read_text()
    assert info == {"parts": 2, "duplicate_names_skipped": ["test_b1_n"], "broken_parts": []}
    assert merged.count("import box") == 1 and "from box import Box" in merged
    assert "def test_b2_n" in merged and "assert False" not in merged


def test_a_broken_batch_does_not_take_the_others_with_it(tmp_path):
    """15 December: one batch with a syntax error stopped the merge, one with an import that fails stopped the
    collection of the joined file; either way every Claude test of the module was lost."""
    code = tmp_path / "code"
    code.mkdir()
    (code / "box.py").write_text("class Box:\n    def __init__(self, n):\n        self.n = n\n")
    out = tmp_path / "out"
    out.mkdir()
    (out / "test_box_claude_1.py").write_text("import box\n\ndef test_b1_n():\n    assert box.Box(1).n == 1\n")
    (out / "test_box_claude_2.py").write_text("import box\n\ndef test_b2_n(:\n    assert True\n")
    (out / "test_box_claude_3.py").write_text("from box import Crate\n\ndef test_b3_n():\n    assert Crate(3)\n")
    (out / "test_box_claude_4.py").write_text("from box import Box\n\ndef test_b4_n():\n    assert Box(4).n == 4\n")
    parts = sorted(out.glob("test_box_claude_*.py"))
    info = claude_tests.merge(parts, out / "test_box_claude.py", code)
    merged = (out / "test_box_claude.py").read_text()
    assert [b["file"] for b in info["broken_parts"]] == ["test_box_claude_2.py", "test_box_claude_3.py"]
    assert "does not parse" in info["broken_parts"][0]["reason"]
    assert "Crate" in info["broken_parts"][1]["reason"]
    assert "def test_b1_n" in merged and "def test_b4_n" in merged and "Crate" not in merged

    # without the code folder only the syntax is checked
    only_syntax = claude_tests.merge(parts, tmp_path / "joined.py")
    assert [b["file"] for b in only_syntax["broken_parts"]] == ["test_box_claude_2.py"]

    # every part broken: no joined file, as when Claude wrote none
    (out / "test_box_claude_1.py").write_text("def test_(:\n")
    (out / "test_box_claude_4.py").write_text("import nothing_here\n")
    none = tmp_path / "none.py"
    assert len(claude_tests.merge(parts, none, code)["broken_parts"]) == 4
    assert not none.exists()
