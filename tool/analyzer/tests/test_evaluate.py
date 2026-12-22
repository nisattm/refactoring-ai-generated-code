"""Tests of the tool's evaluation (``tool/analyzer``): problem score, S10 as Pylint counts it, module names and the
import graph without tools; the whole evaluation of the trial code (``tool/samples``) when the measuring tools of the
``refactoring-env`` image are installed.

    python -m pytest tool/analyzer/tests -q
"""

from __future__ import annotations

import ast
import importlib.util
import shutil
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

from tool.analyzer import evaluate, names, score  # noqa: E402

SAMPLES = REPO / "tool" / "samples"
TOOLS = all(shutil.which(t) for t in ("radon", "ruff", "jscpd")) and importlib.util.find_spec("complexipy") is not None


# --- problem score -------------------------------------------------------------------------------------------------

def test_function_score_and_parts():
    value, parts = score.function_score(cc=14, cognitive=21, smells=2, duplicated_lines=0)
    assert value == 30.5
    assert parts == {"cc": 14, "cognitive": 10.5, "smells": 6, "duplication": 0}


def test_function_score_missing_values_count_zero():
    assert score.function_score(None, None, 0, 10) == (2, {"cc": 0, "cognitive": 0, "smells": 0, "duplication": 2})


def test_module_score_counts_only_above_the_baseline():
    value, parts = score.module_score([30.5, 5, 3, 6], duplicated_lines=10, smells=1)
    assert parts == {"functions": 26.5, "duplication": 2, "module_smells": 3}
    assert value == 31.5


def test_clean_module_scores_zero():
    assert score.module_score([2, 3.5, 5], 0, 0)[0] == 0


# --- S10 as Pylint counts it ---------------------------------------------------------------------------------------

def depth(code: str) -> int:
    source = textwrap.dedent(code)
    func = ast.parse(source).body[0]
    return evaluate.pylint_nesting(func, source.splitlines())


def test_six_ifs_are_six_blocks():
    assert depth("""
        def f(a):
            if a:
                if a:
                    if a:
                        if a:
                            if a:
                                if a:
                                    return 1
    """) == 6


def test_with_is_not_a_block_and_starts_a_new_group():
    assert depth("""
        def f(a, h):
            for x in a:
                if x:
                    with h:
                        if x:
                            if x:
                                return 1
    """) == 2


def test_except_starts_a_new_group_but_finally_does_not():
    assert depth("""
        def f(a):
            for x in a:
                try:
                    pass
                except ValueError:
                    if x:
                        pass
    """) == 2
    assert depth("""
        def f(a):
            for x in a:
                try:
                    pass
                finally:
                    if x:
                        pass
    """) == 3


def test_elif_is_not_deeper_but_else_if_is():
    assert depth("""
        def f(a):
            if a:
                pass
            elif a:
                if a:
                    pass
    """) == 2
    assert depth("""
        def f(a):
            if a:
                pass
            else:
                if a:
                    if a:
                        pass
    """) == 3


def test_a_nested_function_empties_the_block_list():
    assert depth("""
        def f(a):
            for x in a:
                if x:
                    def g():
                        pass
                    for y in x:
                        if y:
                            pass
    """) == 2


# --- module names and the import graph -----------------------------------------------------------------------------

def test_module_names():
    assert evaluate.module_name("clinic/billing.py") == "clinic.billing"
    assert evaluate.module_name("clinic/__init__.py") == "clinic"
    assert evaluate.module_name("main.py") == "main"


def test_import_graph_absolute_and_relative(tmp_path):
    pkg = tmp_path / "shop"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "models.py").write_text("X = 1\n")
    (pkg / "prices.py").write_text("from shop.models import X\n")
    (pkg / "orders.py").write_text("from .prices import X\nfrom . import models\n")
    ws = evaluate.make_workspace(tmp_path)
    try:
        from analyzer.astscan import scan_files
        scan = scan_files(ws.pkg, ws.files)
        graph = evaluate.import_graph(ws.files, scan.imports)
    finally:
        ws.close()
    assert ws.files == ["shop/__init__.py", "shop/models.py", "shop/orders.py", "shop/prices.py"]
    assert graph.edges_all["shop/prices.py"] == {"shop/models.py"}
    # as in the analyzer (scripts/analyzer/graph.py): "from . import models" also imports the package itself
    assert graph.edges_all["shop/orders.py"] == {"shop/prices.py", "shop/models.py", "shop/__init__.py"}


def test_package_folder_keeps_its_name_only_on_request(tmp_path):
    pkg = tmp_path / "lms"
    (pkg / "core").mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "core" / "db.py").write_text("X = 1\n")
    for keep, expected in ((False, ["__init__.py", "core/db.py"]), (True, ["lms/__init__.py", "lms/core/db.py"])):
        ws = evaluate.make_workspace(pkg, keep_package_name=keep)
        ws.close()
        assert ws.files == expected


def test_a_file_that_does_not_parse_is_left_out(tmp_path):
    (tmp_path / "good.py").write_text("x = 1\n")
    (tmp_path / "bad.py").write_text("def broken(:\n")
    ws = evaluate.make_workspace(tmp_path)
    ws.close()
    assert ws.files == ["good.py"] and ws.unparsable == ["bad.py"]


def test_suggestions_follow_the_score_and_fit_the_line_limit():
    modules = [{"name": "a", "lines": 2500, "problem_score": 90}, {"name": "b", "lines": 900, "problem_score": 80},
               {"name": "c", "lines": 400, "problem_score": 70}, {"name": "d", "lines": 50, "problem_score": 60},
               {"name": "e", "lines": 10, "problem_score": 0}]
    assert score.suggest(modules, max_lines=3000) == ["a", "c", "d"]
    assert score.suggest(modules, max_lines=10_000) == ["a", "b", "c"]
    assert score.suggest([{"name": "x", "lines": 5, "problem_score": 0}]) == []


def test_workspace_leaves_out_tests_and_hidden_folders(tmp_path):
    for rel in ("app.py", "tests/test_app.py", "test_x.py", "conftest.py", ".venv/lib.py", "pkg/x_test.py"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x = 1\n")
    ws = evaluate.make_workspace(tmp_path)
    ws.close()
    assert ws.files == ["app.py"]


def test_every_counted_smell_has_a_name_and_s22_is_not_counted():
    assert "S22" not in names.SMELL_NAMES
    for s_id in names.TOOL_SMELL_IDS:
        assert names.name(s_id) != s_id and names.name_tr(s_id) != s_id


# --- the whole evaluation (needs the refactoring-env tools) --------------------------------------------------------

@pytest.mark.skipif(not TOOLS, reason="radon, complexipy, ruff and jscpd are only in the refactoring-env image")
def test_clinic_project():
    result = evaluate.evaluate(SAMPLES / "project")
    assert result["failures"] == []
    by_name = {m["name"]: m for m in result["modules"]}
    assert set(by_name) == {"clinic", "clinic.models", "clinic.scheduling", "clinic.billing", "clinic.reports"}
    order = [m["name"] for m in sorted(result["modules"], key=lambda m: -m["problem_score"])]
    assert order[0] == "clinic.scheduling" and order[-2:] == ["clinic.models", "clinic"]
    assert result["suggested_modules"][0] == "clinic.scheduling"
    assert by_name["clinic.reports"]["imports"] == ["clinic.billing", "clinic.models", "clinic.scheduling"]
    assert result["hotspots"][0]["unit"] == "Schedule.book"
    smells = [s for m in result["modules"] for s in m["smells"]]
    assert all(s["id"] != "S22" and s["name"] and s["name_tr"] for s in smells)
    assert result["metrics"]["smell_count"] == len(smells)


def test_unknown_mode_and_missing_docker_give_an_error_field(tmp_path, monkeypatch):
    from tool.analyzer import run
    code = tmp_path / "calc.py"
    code.write_text("def add(a, b):\n    return a + b\n")
    submission = {"supported": True, "modules": [], "suggested_modules": ["calc"]}
    out = run.merge(submission, code, "elsewhere", 3000)
    assert "evaluation_error" in out and out["suggested_modules"] == ["calc"]
    monkeypatch.setenv("PATH", "")                  # no docker
    assert "evaluation_error" in run.merge(submission, code, "docker", 3000)
    assert run.merge(submission, code, "auto", 3000) == submission     # no tools, no docker: nothing filled
    assert run.merge({"supported": False}, code, "local", 3000) == {"supported": False}


@pytest.mark.skipif(not TOOLS or importlib.util.find_spec("fastapi") is None,
                    reason="needs the refactoring-env image (measuring tools and FastAPI)")
def test_service_fills_the_submission(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from tool.server import app as service
    monkeypatch.setattr(service, "DATA", tmp_path)
    monkeypatch.setattr(service, "ANALYZER", "local")
    code = (SAMPLES / "single" / "order_pricing.py").read_text(encoding="utf-8")
    with TestClient(service.app) as client:
        submission = client.post("/api/submissions", json={"code": code, "filename": "order_pricing.py"}).json()
        again = client.get(f"/api/submissions/{submission['submission_id']}").json()
    assert submission["supported"] and "evaluation_error" not in submission
    assert [m["name"] for m in submission["modules"]] == ["order_pricing"]
    assert submission["suggested_modules"] == ["order_pricing"]
    assert submission["metrics"]["smell_count"] > 0 and submission["hotspots"]
    assert submission["problem_score_version"] == 1
    assert [m["name"] for m in submission["architecture"]["modules"]] == ["order_pricing"]
    assert len(submission["architecture"]["functions"]) > 5
    again.pop("original_code")                      # only the GET of a file submission carries the code (#285)
    assert again == submission


@pytest.mark.skipif(not TOOLS or importlib.util.find_spec("fastapi") is None,
                    reason="needs the refactoring-env image (measuring tools and FastAPI)")
def test_service_fills_a_zip_project(tmp_path, monkeypatch):
    import io
    import zipfile

    from tool.server import app as service
    monkeypatch.setattr(service, "DATA", tmp_path)
    monkeypatch.setattr(service, "ANALYZER", "local")
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for path in sorted((SAMPLES / "project").rglob("*.py")):
            archive.write(path, path.relative_to(SAMPLES / "project").as_posix())
    # the service's zip path without HTTP (the image has no python-multipart for uploads)
    submission = service.save_project(data.getvalue(), "clinic.zip")
    assert "evaluation_error" not in submission and submission["supported"]
    names_ = [m["name"] for m in submission["modules"]]
    assert set(names_) == {"clinic.models", "clinic.scheduling", "clinic.billing", "clinic.reports"}
    assert all(m["metrics"] and "problem_score" in m for m in submission["modules"])
    assert submission["suggested_modules"] == ["clinic.scheduling", "clinic.billing", "clinic.reports"]
    assert submission["hotspots"][0]["unit"] == "Schedule.book"


@pytest.mark.skipif(not TOOLS, reason="radon, complexipy, ruff and jscpd are only in the refactoring-env image")
def test_single_file_is_its_own_suggested_module():
    result = evaluate.evaluate(SAMPLES / "single" / "order_pricing.py")
    assert result["failures"] == []
    assert [m["name"] for m in result["modules"]] == ["order_pricing"]
    assert result["suggested_modules"] == ["order_pricing"]
    assert result["lines"] == len((SAMPLES / "single" / "order_pricing.py").read_text(encoding="utf-8").splitlines())
