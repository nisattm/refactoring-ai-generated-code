"""tool/analyzer/compare.py: functions, smells and architecture before and after (#293)."""

from __future__ import annotations

import shutil

import pytest

from tool.analyzer import compare, structure


def function(unit, cc, *, module="shop", score=None, cognitive=0, lines=10, line=1, smells=()):
    return {"module": module, "path": f"{module}.py", "unit": unit, "line": line, "end_line": line + lines - 1,
            "lines": lines, "params": 1, "nesting": 0, "cc": cc, "cognitive": cognitive, "smells": list(smells),
            "problem_score": cc if score is None else score, "problem_score_parts": {}}


def statuses(result):
    return {c["unit"]: c["status"] for c in result["changes"]}


def test_status_of_every_function():
    before = [function("big", 20), function("fine", 2), function("small", 3), function("gone", 4), function("longer", 2)]
    after = [function("big", 5), function("fine", 2), function("small", 6), function("_part", 7),
             function("longer", 2, lines=12), function("_part2", 1)]
    result = compare.compare_functions(before, after)
    assert statuses(result) == {"big": "improved", "small": "worse", "longer": "changed",
                                "gone": "removed", "_part": "added", "_part2": "added"}
    assert result["counts"] == {"before": 5, "after": 6, "improved": 1, "worse": 1, "changed": 1, "same": 1, "added": 2,
                                "removed": 1, "moved": 0}
    assert [(m["unit"], m["gain"]) for m in result["most_improved"]] == [("big", 15)]
    assert result["worst_before"]["unit"] == "big" and result["worst_before"]["after"]["cc"] == 5
    assert result["highest"] == {"before": {"cc": 20, "cognitive": 0, "lines": 10},
                                 "after": {"cc": 7, "cognitive": 0, "lines": 12}}


def test_a_function_that_moved_is_followed():
    result = compare.compare_functions([function("Cart.pay", 9)], [function("pay", 4, module="payment")])
    (change,) = result["changes"]
    assert change["status"] == "improved" and change["moved_from"] == {"module": "shop", "unit": "Cart.pay"}
    assert result["counts"]["moved"] == 1 and result["worst_before"] == change
    # two candidates: nobody knows which one it is
    result = compare.compare_functions([function("A.pay", 9)], [function("B.pay", 4), function("C.pay", 4)])
    assert statuses(result) == {"A.pay": "removed", "B.pay": "added", "C.pay": "added"}


def test_the_worst_function_may_be_removed():
    result = compare.compare_functions([function("big", 20)], [function("other", 1)])
    assert result["worst_before"]["status"] == "removed" and result["worst_before"]["after"] is None


def test_property_getter_and_setter_are_two_functions():
    pair = [function("A.x", 1, line=3), function("A.x", 5, line=9)]
    result = compare.compare_functions(pair, [pair[0], function("A.x", 2, line=9)])
    assert [c["status"] for c in result["changes"]] == ["improved"] and result["counts"]["same"] == 1


def test_split_function_shows_its_parts():
    before = structure.extract({"shop.py": "def big():\n    pass\n"})
    after = structure.extract({"shop.py": "def big(): _a()\ndef _a(): pass\n"})
    result = compare.compare({"functions": [function("big", 20)], "architecture": before, "smell_counts": {"S01": 1, "S03": 0}},
                             {"functions": [function("big", 3), function("_a", 9, line=2)], "architecture": after,
                              "smell_counts": {"S01": 0, "S03": 2}})
    (big,) = result["functions"]["most_improved"]
    assert big["split_into"] == [{"module": "shop", "unit": "_a", "cc": 9, "cognitive": 0, "lines": 10}]
    assert result["architecture"]["functions"]["split"] == [{"from": "shop.big", "into": ["shop._a"]}]
    assert result["smells"] == [
        {"id": "S01", "name": "Long function", "name_tr": "Uzun fonksiyon", "before": 1, "after": 0},
        {"id": "S03", "name": "Long parameter list", "name_tr": "Uzun parametre listesi", "before": 0, "after": 2}]


def test_distribution_counts_every_function_once():
    before = [function(f"f{cc}", cc) for cc in (1, 5, 6, 10, 11, 20, 21, 90)]
    groups = compare.distribution(before, before[:3], "cc")
    assert groups == [{"from": 0, "to": 5, "before": 2, "after": 2}, {"from": 6, "to": 10, "before": 2, "after": 1},
                      {"from": 11, "to": 20, "before": 2, "after": 0}, {"from": 21, "to": None, "before": 2, "after": 0}]


def test_missing_values():
    a = function("f", None, score=0)
    result = compare.compare_functions([a], [a])
    assert result["counts"]["same"] == 1 and result["worst_before"]["status"] == "same" and result["highest"]["before"]["cc"] is None
    assert compare.compare({}, {}) == {"schema_version": 1, "functions": None, "smells": None, "architecture": None}
    empty = compare.compare_functions([], [])
    assert empty["worst_before"] is None and empty["most_improved"] == [] and empty["changes"] == []


@pytest.mark.skipif(not all(shutil.which(t) for t in ("radon", "ruff", "jscpd")), reason="needs the refactoring-env image")
def test_two_real_evaluations(tmp_path):
    from tool.analyzer.evaluate import evaluate

    long_if = "".join(f"    if x == {i}:\n        return {i}\n" for i in range(2, 14))
    (tmp_path / "a.py").write_text(f"def pick(x):\n{long_if}    return 0\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("def pick(x):\n    return _known(x) or 0\n\n\ndef _known(x):\n"
                                   "    return x if x > 1 else None\n", encoding="utf-8")
    results = []
    for name in ("a.py", "b.py"):
        folder = tmp_path / name[0]
        folder.mkdir()
        shutil.copy(tmp_path / name, folder / "pick.py")
        results.append(evaluate(folder, all_functions=True))
    result = compare.compare(*results)
    (pick,) = result["functions"]["most_improved"]
    assert (pick["before"]["cc"], pick["after"]["cc"]) == (13, 2)
    assert [p["unit"] for p in pick["split_into"]] == ["_known"]
