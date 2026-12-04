"""scripts/rubric.py: sampling, code units from coverage contexts, the blind package and Cohen's kappa."""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import rubric  # noqa: E402

CASES = REPO / "dataset" / "lms" / "tests" / "cases"


def rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


# --- sampling ------------------------------------------------------------------------------------------------------

def test_requirements_come_from_the_case_tables_without_common_or_static_ones():
    by_module = rubric.requirements_by_module(CASES)
    assert set(by_module) == {str(n) for n in range(1, 30)}
    every = {r for reqs in by_module.values() for r in reqs}
    assert not any(r.startswith(("LIB-TECH", "LIB-COM", "LIB-IF")) for r in every)
    assert "T-ACC-01-a" in by_module["28"]["LIB-ACC-01"]


def test_sample_is_reproducible_and_one_stream_per_module(tmp_path: Path):
    by_module = rubric.requirements_by_module(CASES)
    one = rubric.draw(by_module, None, 3, 7)
    two = rubric.draw(by_module, None, 3, 7)
    assert one == two
    assert len(one) == 3 * 29
    only_nine = rubric.draw(by_module, {"9"}, 3, 7)
    assert only_nine == [r for r in one if r["module"] == "9"]          # choosing modules changes no draw
    assert rubric.draw(by_module, {"9"}, 3, 8) != only_nine


def test_sample_command_writes_the_seed(tmp_path: Path):
    assert rubric.main(["sample", "--modules", "1-2", "--seed", "11", "--out", str(tmp_path)]) == 0
    sample = rows(tmp_path / "sample.csv")
    assert {r["module"] for r in sample} == {"1", "2"} and {r["seed"] for r in sample} == {"11"}


def test_parse_modules():
    assert rubric.parse_modules("1-3,9") == {"1", "2", "3", "9"}
    assert rubric.parse_modules("") is None


# --- units ---------------------------------------------------------------------------------------------------------

SOURCE = '''import os


def helper(x):
    return x + 1


class Service:
    @staticmethod
    def run(x):
        def inner(y):
            return y * 2
        return inner(helper(x))

    def unused(self):
        return None
'''


def test_paths_relative_to_the_code_folder_even_under_a_folder_called_lms(tmp_path: Path):
    code = tmp_path / "dataset" / "lms" / "generated"
    assert rubric.relative_lms_path(str(code / "lms" / "a" / "b.py"), code) == "lms/a/b.py"
    assert rubric.relative_lms_path("/x/dataset/lms/generated/lms/a/b.py") == "lms/a/b.py"
    assert rubric.relative_lms_path("/x/other/b.py") is None


def test_executed_lines_follow_the_test_function_context(tmp_path: Path):
    code = tmp_path / "code"
    data = {"files": {str(code / "lms" / "svc.py"): {"contexts": {
        "5": ["test_search.test_t_srch_01_a|run"], "13": ["test_search.test_t_srch_02_b"], "1": [""]}}}}
    found = rubric.executed_lines(data, {"T-SRCH-01-a": "LIB-SRCH-01", "T-SRCH-02-b": "LIB-SRCH-02"}, code)
    assert found == {"LIB-SRCH-01": {"lms/svc.py": {5}}, "LIB-SRCH-02": {"lms/svc.py": {13}}}


def test_lines_widen_to_whole_functions_with_decorators():
    blocks = rubric.enclosing_blocks(SOURCE, {5, 12, 13})
    assert blocks == [(4, 5, "helper"), (9, 13, "run")]                 # inner() is inside run(): taken once


def test_render_unit(tmp_path: Path):
    (tmp_path / "lms").mkdir()
    (tmp_path / "lms" / "svc.py").write_text(SOURCE, encoding="utf-8")
    text, count = rubric.render_unit(tmp_path, {"lms/svc.py": {5}, "lms/missing.py": {1}})
    assert text.startswith("# ===== lms/svc.py =====\n# lines 4-5\ndef helper(x):")
    assert count == 2 and "unused" not in text


def test_own_module_paths(tmp_path: Path):
    files = tmp_path / "files.csv"
    rubric.write_rows(files, ["path", "module_no"], [{"path": "search/service.py", "module_no": "9"},
                                                     {"path": "__init__.py", "module_no": "1"},
                                                     {"path": "x.py", "module_no": "unassigned"}])
    paths = rubric.module_paths(files)
    assert paths == {"9": ["lms/search/"], "1": ["lms/__init__.py"]}
    assert rubric.in_module("lms/search/query.py", paths["9"]) and not rubric.in_module("lms/api/search.py",
                                                                                      paths["9"])


# --- package -------------------------------------------------------------------------------------------------------

@pytest.fixture()
def units(tmp_path: Path) -> tuple[Path, dict[str, Path]]:
    sample = tmp_path / "sample.csv"
    rubric.write_rows(sample, ["module", "requirement", "cases", "seed"],
                      [{"module": "9", "requirement": "LIB-SRCH-01", "cases": "T-SRCH-01-a", "seed": 1},
                       {"module": "9", "requirement": "LIB-SRCH-02", "cases": "T-SRCH-02-a", "seed": 1}])
    folders = {}
    for label in ("baseline", "run-a", "run-b"):
        folder = tmp_path / "units" / label
        folder.mkdir(parents=True)
        for req in ("LIB-SRCH-01", "LIB-SRCH-02"):
            (folder / f"{req}.py.txt").write_text(f"def f():  # {req}\n    return {len(label)}\n", encoding="utf-8")
        folders[label] = folder
    return sample, folders


def test_package_blinds_every_unit_and_keeps_the_key_apart(tmp_path: Path, units):
    sample, folders = units
    pkg, key = tmp_path / "pkg", tmp_path / "private" / "key.csv"
    args = ["package", "--sample", str(sample), "--out", str(pkg), "--key", str(key)]
    for label, folder in folders.items():
        args += ["--units", f"{label}={folder}"]
    assert rubric.main(args) == 0
    key_rows = rows(key)
    assert len(key_rows) == 6 and {r["version"] for r in key_rows} == set(folders)
    assert len({r["code"] for r in key_rows}) == 6
    scores = rows(pkg / "scores.csv")
    assert [s["code"] for s in scores] == [k["code"] for k in key_rows]
    assert list(scores[0]) == rubric.SCORE_COLUMNS
    package_text = " ".join(p.read_text(encoding="utf-8") for p in pkg.rglob("*") if p.is_file())
    assert not any(label in package_text for label in folders)              # no version name reaches the raters
    assert not (pkg / "key.csv").exists()
    for k in key_rows:
        assert (pkg / "units" / k["requirement"] / f"{k['code']}.py.txt").is_file()


def test_package_refuses_a_key_inside_the_package(tmp_path: Path, units):
    sample, folders = units
    code = rubric.main(["package", "--sample", str(sample), "--units", f"baseline={folders['baseline']}",
                        "--out", str(tmp_path / "pkg"), "--key", str(tmp_path / "pkg" / "key.csv")])
    assert code == 3


def test_package_warns_about_a_unit_that_names_its_version(tmp_path: Path, units, capsys):
    sample, folders = units
    (folders["run-a"] / "LIB-SRCH-01.py.txt").write_text("# made by run-a\n", encoding="utf-8")
    (folders["run-a"] / "LIB-SRCH-02.py.txt").write_text("def make_run_ab(): pass\n", encoding="utf-8")
    code = rubric.main(["package", "--sample", str(sample), "--units", f"run-a={folders['run-a']}",
                        "--out", str(tmp_path / "pkg"), "--key", str(tmp_path / "key.csv")])
    assert code == 0
    err = capsys.readouterr().err
    assert "LIB-SRCH-01.py.txt contains the word 'run-a'" in err
    assert "LIB-SRCH-02" not in err                      # part of a longer name is not the label


# --- kappa ---------------------------------------------------------------------------------------------------------

def test_cohen_kappa_by_hand():
    cats = [1, 2, 3, 4, 5]
    assert rubric.cohen_kappa([1, 2, 3], [1, 2, 3], cats, False) == pytest.approx(1.0)
    # 2x2 example: agreement 0.7, chance 0.5 -> 0.4
    a = [1] * 5 + [2] * 5
    b = [1, 1, 1, 1, 2, 2, 2, 2, 1, 1]
    assert rubric.cohen_kappa(a, b, [1, 2], False) == pytest.approx(0.4)
    # quadratic weights reward near misses: one step off counts more than four steps off
    near = rubric.cohen_kappa([1, 2, 3, 4, 5], [2, 3, 4, 5, 5], cats, True)
    far = rubric.cohen_kappa([1, 2, 3, 4, 5], [5, 4, 3, 2, 1], cats, True)
    assert near > 0.5 > far
    assert far == pytest.approx(-1.0)


def test_kappa_command(tmp_path: Path, capsys):
    one, two = tmp_path / "a.csv", tmp_path / "b.csv"
    base = [{"rater": "", "requirement": "R1", "code": f"U{i}"} for i in range(4)]
    rubric.write_rows(one, rubric.SCORE_COLUMNS, [dict(r, **{d: str(1 + i) for d in rubric.DIMENSIONS})
                                                   for i, r in enumerate(base)])
    rubric.write_rows(two, rubric.SCORE_COLUMNS, [dict(r, **{d: str(1 + i) for d in rubric.DIMENSIONS})
                                                   for i, r in enumerate(base)])
    assert rubric.main(["kappa", str(one), str(two), "--out", str(tmp_path / "k.csv")]) == 0
    result = {r["dimension"]: r for r in rows(tmp_path / "k.csv")}
    assert float(result["all"]["kappa"]) == pytest.approx(1.0) and result["all"]["units"] == "20"


def test_kappa_rejects_a_score_outside_one_to_five(tmp_path: Path):
    bad = tmp_path / "bad.csv"
    rubric.write_rows(bad, rubric.SCORE_COLUMNS, [{"requirement": "R1", "code": "U1", "readability": "7"}])
    assert rubric.main(["kappa", str(bad), str(bad)]) == 2
