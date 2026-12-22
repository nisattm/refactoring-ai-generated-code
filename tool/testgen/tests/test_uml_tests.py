"""Tests of tool/testgen/uml_tests.py (#296): the conformance tests of a module to its UML class diagram, on three
sample diagrams (tool/umlgen/samples: Mermaid and PlantUML) and broken copies of their reference code. Run from the
repository root (the generator uses tool/analyzer): python -m pytest tool/testgen/tests/test_uml_tests.py -q"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("uml_tests", HERE.parent / "uml_tests.py")
uml_tests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(uml_tests)

SAMPLES = ROOT / "tool" / "umlgen" / "samples"
LIBRARY = json.loads((ROOT / "tool" / "ui" / "samples" / "uml-library.json").read_text(encoding="utf-8"))


def check(tmp_path, diagram: str, code: str, module: str) -> dict:
    (tmp_path / "code").mkdir(exist_ok=True)
    (tmp_path / "code" / f"{module}.py").write_text(code, encoding="utf-8")
    (tmp_path / "diagram.txt").write_text(diagram, encoding="utf-8")
    uml_tests.main([str(tmp_path / "diagram.txt"), str(tmp_path / "code" / f"{module}.py"),
                    "--out", str(tmp_path / "out"), "--local"])
    return json.loads((tmp_path / "out" / "summary.json").read_text())


@pytest.mark.parametrize("diagram,module,tests", [("shop.puml", "shop", 24), ("parking.mmd", "parking", 29)])
def test_the_reference_code_passes_every_test(tmp_path, diagram, module, tests):
    summary = check(tmp_path, (SAMPLES / diagram).read_text(encoding="utf-8"),
                    (HERE / "uml" / f"{module}.py").read_text(encoding="utf-8"), module)
    assert summary["status"] == "done" and summary["plan"] == "uml"
    assert summary["tests"] == summary["passed"] == tests and summary["failed"] == []
    assert (tmp_path / "out" / f"test_{module}_uml.py").is_file()


def test_the_library_sample_misses_what_the_score_misses(tmp_path):
    """The screen's sample (docs/tool-api.md 2.3): Library.overdue_loans() is missing, as İlay's score says."""
    summary = check(tmp_path, (SAMPLES / "library.mmd").read_text(encoding="utf-8"),
                    LIBRARY["generated"]["code"], "library")
    assert summary["failed"] == ["test_method[Library.overdue_loans]", "test_parameters[Library.overdue_loans]"]
    assert summary["passed"] == summary["tests"] - 2


def test_each_broken_element_fails_its_own_test(tmp_path):
    code = (HERE / "uml" / "shop.py").read_text(encoding="utf-8")
    broken = (code.replace("class DigitalProduct(Product):", "class DigitalProduct:")          # no base
              .replace("super().__init__(sku, price, stock=10**9)", "self.sku = sku")
              .replace("def pay(self, amount: float)", "def pay(self, money: float)")          # a parameter renamed
              .replace("    def cancel(self) -> None:\n        self.status = \"cancelled\"\n", "")  # a method gone
              .replace("self.status", "self.state"))                                          # a field renamed
    summary = check(tmp_path, (SAMPLES / "shop.puml").read_text(encoding="utf-8"), broken, "shop")
    assert sorted(summary["failed"]) == sorted([
        "test_base[DigitalProduct-Product]",
        "test_parameters[Order.pay]",
        "test_method[Order.cancel]", "test_parameters[Order.cancel]",
        "test_field[Order.status]",
    ])


def test_names_are_compared_as_in_the_score(tmp_path):
    """dueDate = due_date = _due_date (tool/analyzer/uml.py); an extra parameter with a default is allowed."""
    diagram = "classDiagram\n  class Loan {\n    +date dueDate\n    +fine(today: date) float\n  }\n"
    code = ("class Loan:\n    def __init__(self, due):\n        self._due_date = due\n\n"
            "    def fine(self, today, rate=0.5):\n        return 0.0\n")
    summary = check(tmp_path, diagram, code, "loan")
    assert summary["failed"] == [] and summary["passed"] == 4
    code = code.replace("rate=0.5", "rate")   # an extra required parameter is not the drawn signature
    assert check(tmp_path, diagram, code, "loan")["failed"] == ["test_parameters[Loan.fine]"]


def test_a_module_that_does_not_import_fails_every_test(tmp_path):
    summary = check(tmp_path, (SAMPLES / "parking.mmd").read_text(encoding="utf-8"),
                    "import not_a_module\n", "parking")
    assert summary["passed"] == 0 and len(summary["failed"]) == summary["tests"] == 29
    assert summary["import_error"].startswith("ModuleNotFoundError")


def test_a_diagram_without_classes(tmp_path):
    with pytest.raises(ValueError):
        uml_tests.write_tests("sequenceDiagram\n  A->>B: hi\n", "x")
    assert uml_tests.summarize("docker: not running\n", 0.1) == {
        "status": "failed", "plan": "uml", "tests": 0, "passed": 0, "failed": [], "skipped": 0,
        "import_error": None, "seconds": 0.1, "error": "docker: not running"}
