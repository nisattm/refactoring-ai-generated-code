"""scripts/rubric.py: sampling, code units from coverage contexts, the blind packages, the LLM judge and kappa."""

from __future__ import annotations

import csv
import sys
from fractions import Fraction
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
    assert not any("," in r for r in every)
    owners = [m for m, reqs in by_module.items() if "LIB-MSG-39" in reqs]
    assert len(owners) == 1 and owners != ["10"]           # char_reports.md names it; messaging owns it
    assert sum(len(reqs) for reqs in by_module.values()) == len(every)    # no requirement in two modules                         # a cell with several IDs counts for the first
    assert "T-FEE-01-a" in by_module[next(m for m, reqs in by_module.items() if "LIB-FEE-01" in reqs)]["LIB-FEE-01"]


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


def test_sample_can_leave_requirements_out(tmp_path: Path):
    by_module = rubric.requirements_by_module(CASES)
    full = rubric.draw(by_module, {"14"}, 5, 7)
    assert "LIB-API-04" in {r["requirement"] for r in full}
    assert rubric.main(["sample", "--modules", "14", "--exclude", "LIB-API-04", "--out", str(tmp_path)]) == 0
    assert "LIB-API-04" not in {r["requirement"] for r in rows(tmp_path / "sample.csv")}
    assert "LIB-API-04" in (tmp_path / "sample-excluded.txt").read_text(encoding="utf-8")
    assert rubric.main(["sample", "--exclude", "LIB-NOPE-01", "--out", str(tmp_path)]) == 2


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


# --- lines, human sample, subset -----------------------------------------------------------------------------------

def test_unit_lines_counts_the_blocks_like_units_csv(tmp_path: Path):
    code = tmp_path / "code"
    (code / "lms").mkdir(parents=True)
    (code / "lms" / "a.py").write_text(SOURCE, encoding="utf-8")
    text, count = rubric.render_unit(code, {"lms/a.py": {6, 12}})
    assert rubric.unit_lines(text) == count > 0


def test_package_writes_lines_and_the_total(tmp_path: Path, units):
    sample, folders = units
    (folders["baseline"] / "LIB-SRCH-01.py.txt").write_text("# lines 3-12\nx\n\n# lines 20-21\ny\n", encoding="utf-8")
    args = ["package", "--sample", str(sample), "--out", str(tmp_path / "pkg"), "--key", str(tmp_path / "key.csv")]
    for label, folder in folders.items():
        args += ["--units", f"{label}={folder}"]
    assert rubric.main(args) == 0
    lines = rows(tmp_path / "pkg" / "lines.csv")
    assert len(lines) == 6 and sum(int(r["lines"]) for r in lines) == 12
    assert "6 units with 12 lines of code in total" in (tmp_path / "pkg" / "README.md").read_text(encoding="utf-8")


def level_sample() -> tuple[list[dict], dict[str, str]]:
    levels = {"1": "simple", "9": "simple", **{m: "medium" for m in ("8", "10", "11", "12", "14")},
              **{str(m): "complex" for m in range(15, 30)}}
    sample = [{"module": m, "requirement": f"LIB-M{int(m):02d}-{i}", "cases": f"T-{m}-{i}", "seed": "1"}
              for m in levels for i in (1, 2, 3)]
    return sample, levels


def test_human_sample_by_level_from_inside_the_llm_sample():
    sample, levels = level_sample()
    counts = {"simple": 2, "medium": 4, "complex": 4}
    chosen = rubric.draw_human(sample, levels, counts, 5)
    assert chosen == rubric.draw_human(sample, levels, counts, 5)               # fixed seed, same draw
    assert len(chosen) == 10 and len({r["module"] for r in chosen}) == 10
    assert [sum(r["level"] == lv for r in chosen) for lv in counts] == [2, 4, 4]
    in_llm = {(r["module"], r["requirement"]) for r in sample}
    assert all((r["module"], r["requirement"]) in in_llm for r in chosen)       # the 40 units are shared
    assert rubric.draw_human(sample, levels, counts, 6) != chosen
    with pytest.raises(ValueError):
        rubric.draw_human(sample, levels, {"simple": 3}, 5)


def test_human_command_on_the_real_levels(tmp_path: Path):
    assert rubric.main(["sample", "--out", str(tmp_path)]) == 0
    assert rubric.main(["human", "--sample", str(tmp_path / "sample.csv"), "--out", str(tmp_path)]) == 0
    chosen = rows(tmp_path / "human_sample.csv")
    assert [r["level"] for r in chosen].count("simple") == 2 and {r["module"] for r in chosen} >= {"1", "9"}
    assert len(chosen) == 10


def test_subset_keeps_the_codes_of_the_llm_package(tmp_path: Path, units):
    sample, folders = units
    args = ["package", "--sample", str(sample), "--out", str(tmp_path / "pkg"), "--key", str(tmp_path / "key.csv")]
    for label, folder in folders.items():
        args += ["--units", f"{label}={folder}"]
    assert rubric.main(args) == 0
    human = tmp_path / "human.csv"
    rubric.write_rows(human, ["module", "level", "requirement", "cases", "seed"],
                      [{"module": "9", "level": "simple", "requirement": "LIB-SRCH-02", "cases": "", "seed": 1}])
    assert rubric.main(["subset", "--package", str(tmp_path / "pkg"), "--sample", str(human),
                        "--out", str(tmp_path / "human-pkg")]) == 0
    full = {r["code"] for r in rows(tmp_path / "pkg" / "scores.csv") if r["requirement"] == "LIB-SRCH-02"}
    part = rows(tmp_path / "human-pkg" / "scores.csv")
    assert {r["code"] for r in part} == full and len(part) == 3
    assert not (tmp_path / "human-pkg" / "units" / "LIB-SRCH-01").exists()
    for code in full:
        assert (tmp_path / "human-pkg" / "units" / "LIB-SRCH-02" / f"{code}.py.txt").read_text(encoding="utf-8") == \
            (tmp_path / "pkg" / "units" / "LIB-SRCH-02" / f"{code}.py.txt").read_text(encoding="utf-8")
    assert "ask no AI tool" in (tmp_path / "human-pkg" / "README.md").read_text(encoding="utf-8")
    assert rubric.main(["subset", "--package", str(tmp_path / "pkg"), "--sample", str(human),
                        "--out", str(tmp_path / "pkg" / "inner")]) == 2


# --- LLM judge -----------------------------------------------------------------------------------------------------

def test_parse_judge_answers():
    codes = ["UAAAAA", "UBBBBB"]
    good = {"units": [{"code": c, **{d: 3 for d in rubric.DIMENSIONS}, "note": "ok"} for c in codes]}
    import json
    parsed = rubric.parse_judge("```json\n" + json.dumps(good) + "\n```", codes)
    assert parsed["UBBBBB"]["readability"] == 3 and parsed["UAAAAA"]["note"] == "ok"
    for bad in ({"units": good["units"][:1]},                                              # a code missing
                {"units": [{**good["units"][0], "abstraction": 6}, good["units"][1]]},     # out of range
                {"units": [{**good["units"][0], "abstraction": 2.5}, good["units"][1]]},   # not whole
                {"units": [{**good["units"][0], "code": "UZZZZZ"}, good["units"][1]]}):    # unknown code
        with pytest.raises(ValueError):
            rubric.parse_judge(json.dumps(bad), codes)
    with pytest.raises(ValueError):
        rubric.parse_judge("no json here", codes)


def test_judge_prompt_shows_codes_only(tmp_path: Path):
    prompt = rubric.judge_prompt("LIB-SRCH-01", [("UAAAAA", "def f():\n    pass\n"), ("UBBBBB", "x = 1\n")])
    assert "===== UNIT UAAAAA =====" in prompt and "UAAAAA, UBBBBB" in prompt
    assert all(d in prompt for d in rubric.DIMENSIONS)
    assert "baseline" not in prompt.lower() and "sonnet" not in prompt.lower()


FAKE_CLAUDE = r'''
import json, re, sys
from pathlib import Path
if "--version" in sys.argv:
    print("9.9.9 (Claude Code)"); sys.exit(0)
assert "--tools" in sys.argv and sys.argv[sys.argv.index("--tools") + 1] == ""
assert sys.argv[sys.argv.index("--model") + 1] == "claude-opus-5-5"
assert not any(Path.cwd().iterdir())                       # the judge's working folder is empty
prompt = sys.stdin.read()
log = Path(sys.argv[1]); log.write_text(log.read_text() + "x" if log.exists() else "x")
codes = re.findall(r"===== UNIT (U\w+) =====", prompt)
mode = Path(sys.argv[2]).read_text().strip()
if mode == "limit":
    sys.stderr.write("Claude usage limit reached"); sys.exit(1)
if mode == "session":                                     # what Claude Code printed on 9 December 2026
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "api_error_status": 429,
                      "result": "You've hit your session limit · resets 5:50pm (UTC)", "modelUsage": {}}))
    sys.exit(1)
units = [{"code": c, "responsibility": 4, "duplication": 3, "abstraction": 4, "error_handling": 2,
          "readability": 5, "note": "fine"} for c in codes]
if mode == "bad":
    units = units[1:]
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "result": json.dumps({"units": units}),
                  "modelUsage": {"claude-opus-5-5": {"inputTokens": 10, "outputTokens": 5}}}))
'''


@pytest.fixture()
def package(tmp_path: Path, units) -> Path:
    sample, folders = units
    args = ["package", "--sample", str(sample), "--out", str(tmp_path / "pkg"), "--key", str(tmp_path / "key.csv")]
    for label, folder in folders.items():
        args += ["--units", f"{label}={folder}"]
    assert rubric.main(args) == 0
    return tmp_path / "pkg"


def fake(tmp_path: Path, mode: str) -> tuple[str, Path]:
    script, log, mode_file = tmp_path / "fake_claude.py", tmp_path / "calls.log", tmp_path / "mode.txt"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    mode_file.write_text(mode, encoding="utf-8")
    return f"{sys.executable} {script.as_posix()} {log.as_posix()} {mode_file.as_posix()}", log


def test_judge_scores_every_unit_records_and_resumes(tmp_path: Path, package):
    command, log = fake(tmp_path, "ok")
    out = tmp_path / "judge"
    assert rubric.main(["judge", "--package", str(package), "--out", str(out), "--claude-command", command]) == 0
    scores = rows(out / "scores.csv")
    assert len(scores) == 6 and {s["rater"] for s in scores} == {"claude-opus-5-5"}
    assert {s["code"] for s in scores} == {s["code"] for s in rows(package / "scores.csv")}
    import json
    record = json.loads((out / "judge.json").read_text(encoding="utf-8"))
    assert record["model"] == "claude-opus-5-5" and record["claude_code_version"].startswith("9.9.9")
    assert len(record["prompt_template_sha256"]) == 64 and record["failed_requirements"] == []
    assert set(record["calls"]) == {"LIB-SRCH-01", "LIB-SRCH-02"} and not record["calls"]["LIB-SRCH-01"]["problems"]
    assert (out / "prompt-template.md").is_file() and log.read_text() == "xx"
    assert rubric.main(["judge", "--package", str(package), "--out", str(out), "--claude-command", command]) == 0
    assert log.read_text() == "xx"                                              # nothing asked again
    assert rubric.main(["kappa", str(out / "scores.csv"), str(out / "scores.csv")]) == 0
    assert rubric.main(["judge", "--package", str(package), "--out", str(package / "j"),
                        "--claude-command", command]) == 2


def test_judge_unusable_answer_and_usage_limit_leave_work(tmp_path: Path, package):
    command, log = fake(tmp_path, "bad")
    out = tmp_path / "judge"
    assert rubric.main(["judge", "--package", str(package), "--out", str(out), "--claude-command", command]) == 4
    assert rows(out / "scores.csv") == [] and len(list((out / "raw").glob("*.unreadable.json"))) == 2
    command, log = fake(tmp_path, "limit")
    log.unlink()
    assert rubric.main(["judge", "--package", str(package), "--out", str(out), "--claude-command", command]) == 4
    assert log.read_text() == "x"                                               # stops at the usage limit
    command, log = fake(tmp_path, "session")
    log.unlink()
    assert rubric.main(["judge", "--package", str(package), "--out", str(out), "--claude-command", command]) == 4
    assert log.read_text() == "x"                                               # stops at the session limit too
    command, _ = fake(tmp_path, "ok")
    assert rubric.main(["judge", "--package", str(package), "--out", str(out), "--claude-command", command]) == 0
    assert len(rows(out / "scores.csv")) == 6


def test_judge_interrupted_run_keeps_its_record(tmp_path: Path, package, capsys):
    """An answer saved by a run stopped before its end (Ctrl+C) gets its judge.json entry from the answer."""
    import json
    command, log = fake(tmp_path, "ok")
    out = tmp_path / "judge"
    assert rubric.main(["judge", "--package", str(package), "--out", str(out), "--claude-command", command,
                        "--requirements", "LIB-SRCH-01", "--account", "test-account"]) == 0
    record = json.loads((out / "judge.json").read_text(encoding="utf-8"))
    assert record["account"] == "test-account" and set(record["calls"]) == {"LIB-SRCH-01"}
    del record["calls"]["LIB-SRCH-01"]                                        # as if judge.json was never written
    (out / "judge.json").write_text(json.dumps(record), encoding="utf-8")
    capsys.readouterr()
    assert rubric.main(["judge", "--package", str(package), "--out", str(out), "--claude-command", command]) == 0
    assert log.read_text() == "xx"                                              # only LIB-SRCH-02 asked
    printed = capsys.readouterr().out
    assert "[1/2] LIB-SRCH-01: already scored" in printed and "[2/2] LIB-SRCH-02: asking" in printed
    calls = json.loads((out / "judge.json").read_text(encoding="utf-8"))["calls"]
    assert calls["LIB-SRCH-01"]["recovered_from_answer"] and calls["LIB-SRCH-01"]["models"] == ["claude-opus-5-5"]
    assert "recovered_from_answer" not in calls["LIB-SRCH-02"] and calls["LIB-SRCH-02"]["at"]


def test_judge_dry_run_calls_nothing(tmp_path: Path, package, capsys):
    out = tmp_path / "judge"
    assert rubric.main(["judge", "--package", str(package), "--out", str(out), "--dry-run",
                        "--env-file", str(tmp_path / "missing.env")]) == 0
    assert len(list((out / "raw").glob("*.prompt.txt"))) == 2
    assert "--model claude-opus-5-5" in capsys.readouterr().out


# --- analysis ------------------------------------------------------------------------------------------------------

def write(path: Path, header: list[str], data: list[list]) -> Path:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(data)
    return path


@pytest.fixture()
def judged(tmp_path: Path) -> dict[str, Path]:
    """Three modules (one per level) with two requirements each, three versions: v0 scores 2, v1 3, v2 4 on every
    dimension, except that v2 scores 3 on duplication in module 3."""
    key, scores = [], []
    modules = {"1": "simple", "2": "medium", "3": "complex"}
    for module in modules:
        for r in (1, 2):
            requirement = f"LIB-M{module}-{r:02d}"
            for i, version in enumerate(("v0", "v1", "v2")):
                code = f"U{module}{r}{i}"
                key.append([code, requirement, module, version])
                values = [2 + i] * 5
                if version == "v2" and module == "3":
                    values[1] = 3
                scores.append(["judge", requirement, code] + values + [""])
    paths = {"key": write(tmp_path / "key.csv", ["code", "requirement", "module", "version"], key),
             "scores": write(tmp_path / "scores.csv", rubric.SCORE_COLUMNS, scores),
             "modules": write(tmp_path / "modules.csv", ["module_no", "level"], [[m, l] for m, l in modules.items()]),
             "second": write(tmp_path / "second.csv", rubric.SCORE_COLUMNS, scores[:6])}
    return paths


def analyze(judged: dict[str, Path], out: Path, *extra: str) -> int:
    return rubric.main(["analyze", "--scores", str(judged["scores"]), "--key", str(judged["key"]),
                        "--modules-csv", str(judged["modules"]), "--versions", "v0,v1,v2", "--out", str(out),
                        *extra])


def test_analyze_unblinds_and_compares_the_versions(tmp_path: Path, judged):
    out = tmp_path / "analysis"
    assert analyze(judged, out, "--second", str(judged["second"])) == 0
    units = rows(out / "unit_scores.csv")
    assert len(units) == 18 and {u["level"] for u in units} == {"simple", "medium", "complex"}
    versions = {r["version"]: r for r in rows(out / "versions.csv")}
    assert float(versions["v0"]["mean_responsibility"]) == 2 and float(versions["v1"]["mean_mean"]) == 3
    assert float(versions["v2"]["mean_duplication"]) == pytest.approx((4 * 4 + 3 * 2) / 6)
    levels = {(r["level"], r["version"]): r for r in rows(out / "levels.csv")}
    assert levels[("complex", "v2")]["modules"] == "1" and float(levels[("complex", "v2")]["mean_mean"]) == 3.8
    assert len(rows(out / "modules.csv")) == 9
    friedman = {(r["layer"], r["score"]): r for r in rows(out / "friedman.csv")}
    assert friedman[("module", "mean")]["blocks"] == "3" and friedman[("requirement", "mean")]["blocks"] == "6"
    assert float(friedman[("module", "responsibility")]["friedman_q"]) == pytest.approx(6.0)   # same order everywhere
    pairs = [r for r in rows(out / "pairwise.csv") if r["layer"] == "module" and r["score"] == "duplication"]
    assert [(r["a"], r["b"], r["a_higher"], r["b_higher"]) for r in pairs] == [
        ("v0", "v1", "0", "3"), ("v0", "v2", "0", "3"), ("v1", "v2", "0", "2")]   # module 3: v1 = v2 = 3
    assert all(float(r["p_holm"]) >= float(r["p"]) for r in pairs)
    kappa = {r["dimension"]: r for r in rows(out / "consistency.csv")}
    assert kappa["all"]["units"] == "30" and float(kappa["all"]["kappa"]) == 1.0
    report = (out / "rubric-week7.md").read_text(encoding="utf-8")
    assert "not human scores" in report and "## Main test: modules as blocks" in report
    assert "## Requirement level (exploratory)" in report and "## Consistency of the judge" in report


def test_analyze_refuses_missing_codes_and_versions(tmp_path: Path, judged):
    assert analyze(judged, tmp_path / "a", "--second", "") == 0
    assert not (tmp_path / "a" / "consistency.csv").exists()
    assert rubric.main(["analyze", "--scores", str(judged["scores"]), "--key", str(judged["key"]),
                        "--modules-csv", str(judged["modules"]), "--versions", "v0,v1", "--second", "",
                        "--out", str(tmp_path / "b")]) == 2                          # v2 is not named
    key = rows(judged["key"])[1:]
    write(judged["key"], ["code", "requirement", "module", "version"], [list(r.values()) for r in key])
    assert analyze(judged, tmp_path / "c", "--second", "") == 2                   # a scored code is not in the key


def test_analyze_means_are_exact_so_equal_values_tie():
    # Float means of the same integer scores can differ in the last bit (3.8 vs 3.8000000000000003, and
    # 3.8 - 3.6 != 4.0 - 3.8), which breaks ties in the ranks of Friedman and Wilcoxon.
    def unit(module, version, *scores):
        return {"module": module, "version": version, **dict(zip(rubric.DIMENSIONS, scores))}
    units = [unit("1", "x", 4, 4, 4, 3, 4), unit("1", "x", 4, 4, 4, 4, 3), unit("1", "x", 4, 4, 3, 4, 4),
             unit("1", "y", 4, 4, 4, 4, 4), unit("1", "y", 4, 4, 4, 4, 4), unit("1", "y", 4, 4, 4, 4, 4),
             unit("2", "x", 4, 3, 4, 3, 4), unit("2", "x", 4, 4, 3, 4, 3), unit("2", "x", 3, 4, 4, 4, 3),
             unit("2", "y", 4, 4, 4, 3, 4), unit("2", "y", 4, 4, 4, 4, 3), unit("2", "y", 4, 4, 3, 4, 4)]
    blocks = rubric.blocks_of(units, "module", ["x", "y"])
    d1 = blocks["1"]["y"]["mean"] - blocks["1"]["x"]["mean"]
    d2 = blocks["2"]["y"]["mean"] - blocks["2"]["x"]["mean"]
    assert blocks["1"]["x"]["mean"] == blocks["2"]["y"]["mean"] == Fraction(19, 5)
    assert 4.0 - 3.8 != 3.8 - 3.6  # with floats the two differences would not tie
    assert d1 == d2 == Fraction(1, 5)
    assert rubric.cohen_kappa([1, 2, 3], [1, 2, 3], [1, 2, 3], True) == 1.0
