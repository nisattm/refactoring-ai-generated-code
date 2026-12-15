"""Tests of the tool's refactoring engine without Docker and without Claude: a fake Claude writes the files of a
scenario and a stream like Claude Code's; the tests run with the local Python (pytest); the analyzer is a small fake.

    python -m pytest tool/refactor/tests -q
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import engine  # noqa: E402
import codemap  # noqa: E402
import refactor  # noqa: E402
import signatures  # noqa: E402

PRICES = '''"""Prices."""


def total(items, tax=0.2):
    s = 0
    for name, price, qty in items:
        if qty > 0:
            s = s + price * qty
    return round(s * (1 + tax), 2)


def cheapest(items):
    best = None
    for name, price, qty in items:
        if best is None or price < best[1]:
            best = (name, price)
    return best[0] if best else None
'''

PRICES_BETTER = '''"""Prices."""


def _subtotal(items):
    return sum(price * qty for _name, price, qty in items if qty > 0)


def total(items, tax=0.2):
    return round(_subtotal(items) * (1 + tax), 2)


def cheapest(items):
    if not items:
        return None
    return min(items, key=lambda item: item[1])[0]
'''

PRICES_BROKEN = PRICES_BETTER.replace("if qty > 0", "if qty >= 0").replace("* (1 + tax)", "* (1 + tax) + 1")
PRICES_RENAMED = PRICES_BETTER.replace("def total(items, tax=0.2)", "def total(rows, tax=0.2)").replace(
    "_subtotal(items)", "_subtotal(rows)")

REPORT = '''"""Report."""

from shop.prices import total


def describe(items):
    text = ""
    text = text + "items: " + str(len(items)) + "\\n"
    text = text + "total: " + str(total(items)) + "\\n"
    return text
'''

REPORT_BETTER = '''"""Report."""

from shop.prices import total


def describe(items):
    return f"items: {len(items)}\\ntotal: {total(items)}\\n"
'''

UNITS = '''"""Units."""


def to_cents(value):
    return int(round(value * 100))
'''

TEST_PRICES = '''import shop.prices as module_0


def test_total():
    assert module_0.total([("a", 2.0, 3), ("b", 1.0, 0)]) == 7.2


def test_total_no_tax():
    assert module_0.total([("a", 2.0, 1)], tax=0) == 2.0


def test_cheapest():
    assert module_0.cheapest([("a", 2.0, 1), ("b", 1.0, 1)]) == "b"
    assert module_0.cheapest([]) is None
'''

TEST_REPORT = '''import shop.report as module_0


def test_describe():
    assert module_0.describe([("a", 2.0, 3)]) == "items: 1\\ntotal: 7.2\\n"
'''

TEST_UNITS = '''import shop.units as module_0


def test_to_cents():
    assert module_0.to_cents(1.234) == 123
'''


# --- fakes -------------------------------------------------------------------------------------------------------

class FakeToolkit(engine.Toolkit):
    """``calls``: one entry per Claude call: ``{"write": {path: text}, "done": bool, "limit": bool, "network": bool,
    "model": str}``. Tests run with the local Python; the analyzer counts lines."""

    def __init__(self, calls, generate_delay=None):
        self.calls, self.seen, self.generate_delay = list(calls), [], generate_delay
        self.lock = threading.Lock()

    def claude(self, job, work, session, args, folder):
        with self.lock:
            spec = self.calls.pop(0) if self.calls else {"done": True}
            self.seen.append({"args": args, "prompt": args[args.index("-p") + 1], "module": folder.parts[-4]})
        for rel, text in (spec.get("write") or {}).items():
            (work / rel).parent.mkdir(parents=True, exist_ok=True)
            (work / rel).write_text(text, encoding="utf-8")
        session_id = spec.get("session") or (args[args.index("--resume") + 1] if "--resume" in args else
                                             f"s-{len(self.seen)}")
        model = spec.get("model") or args[args.index("--model") + 1]
        events = [{"type": "system", "subtype": "init", "tools": list(engine.common.TOOLS), "model": model,
                   "session_id": session_id, "claude_code_version": "2.1.308"}]
        if spec.get("limit"):
            events.append({"type": "result", "subtype": "success", "is_error": True, "api_error_status": 429,
                           "result": "You've hit your session limit", "session_id": session_id})
        elif spec.get("network"):
            events.append({"type": "result", "subtype": "success", "is_error": True, "terminal_reason": "api_error",
                           "result": "API Error: Can't reach the API server (ENOTFOUND)", "session_id": session_id})
        else:
            final = "Done.\nREFACTORING_DONE" if spec.get("done", True) else "More to do."
            events.append({"type": "result", "subtype": "success", "is_error": False, "result": final,
                           "session_id": session_id, "num_turns": 3, "total_cost_usd": 0.1 * len(self.seen),
                           "modelUsage": {model: {"inputTokens": 10, "outputTokens": 100, "cacheReadInputTokens": 0,
                                                  "cacheCreationInputTokens": 0, "costUSD": 0.1 * len(self.seen)}},
                           "subagent_stats": {"spawned": 0}, "permission_denials": []})
        (folder / "stream.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
        (folder / "stderr.txt").write_text("", encoding="utf-8")
        return {"exit_code": 0, "timed_out": False, "wall_s": 1.0}

    def run_tests(self, job, code, tests, folder):
        if not tests:
            return {"ran": 0, "failures": [], "error": None}
        folder.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run([sys.executable, "-m", "pytest", *map(str, tests), "-q", "-p", "no:cacheprovider",
                               f"--junitxml={folder / 'junit.xml'}", f"--rootdir={folder}"],
                              capture_output=True, text=True, env={"PYTHONPATH": str(code), "PYTHONDONTWRITEBYTECODE": "1",
                                                                   "PATH": "/usr/bin:/bin"}, cwd=folder, check=False)
        return engine.read_junit(folder / "junit.xml", proc.stdout + proc.stderr)

    def measure(self, job, code, folder):
        lines = sum(len(p.read_text().splitlines()) for p in code.rglob("*.py"))
        return {"primary": {"mean_cc": lines / 10, "mean_cognitive": 1.0, "mi_weighted": 50.0, "duplication_pct": 0.0,
                            "smell_count": lines // 10}, "smell_counts": {}, "failures": []}

    def generate_tests(self, job, code, names, out):
        def write():
            time.sleep(self.generate_delay or 0)
            make_tests(out, names)

        thread = threading.Thread(target=write)
        thread.start()
        return type("Handle", (), {"poll": lambda self: None if thread.is_alive() else 0})()


def make_project(tmp_path: Path) -> Path:
    root = tmp_path / "shop-src"
    (root / "shop").mkdir(parents=True)
    (root / "shop" / "__init__.py").write_text("")
    (root / "shop" / "prices.py").write_text(PRICES)
    (root / "shop" / "report.py").write_text(REPORT)
    (root / "shop" / "units.py").write_text(UNITS)
    return root


def make_tests(out: Path, names=("shop.prices", "shop.report", "shop.units")) -> Path:
    texts = {"shop.prices": TEST_PRICES, "shop.report": TEST_REPORT, "shop.units": TEST_UNITS}
    for name in names:
        stable = out / name / "stable"
        stable.mkdir(parents=True, exist_ok=True)
        (stable / f"test_{name.replace('.', '_')}.py").write_text(texts[name])
        (out / name / "summary.json").write_text(json.dumps({"plan": "pynguin+claude", "line_coverage": 100.0}))
    return out


def run(tmp_path, calls, *, approach="single", modules="shop.prices", tests=True, extra=(), toolkit=None):
    src = make_project(tmp_path)
    kit = toolkit or FakeToolkit(calls)
    argv = [str(src), "--approach", approach, "--out", str(tmp_path / "out"), *extra]
    if modules:
        argv += ["--modules", modules]
    if tests is True:
        argv += ["--tests", str(make_tests(tmp_path / "tests"))]
    elif tests is False:
        argv += ["--no-tests"]
    code = refactor.main(argv, toolkit=kit)
    result_file = tmp_path / "out" / "result.json"
    record = json.loads(result_file.read_text()) if result_file.is_file() else None
    return code, record, kit


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(engine.common, "SLEEP", lambda s: None)


# --- modules and signatures ---------------------------------------------------------------------------------------

def test_modules_of_a_package_and_their_waves(tmp_path):
    root = make_project(tmp_path)
    (root / "shop" / "test_extra.py").write_text("")
    found = codemap.discover(root)
    assert [m["name"] for m in found] == ["shop.prices", "shop.report", "shop.units"]
    edges = codemap.import_edges(root, found)
    assert edges == {"shop.prices": set(), "shop.report": {"shop.prices"}, "shop.units": set()}
    # the importer first; modules that do not import each other together
    assert codemap.waves(["shop.prices", "shop.report", "shop.units"], edges) == [
        ["shop.report", "shop.units"], ["shop.prices"]]
    assert codemap.waves(["a", "b"], {"a": {"b"}, "b": {"a"}}) == [["a"], ["b"]]     # a cycle is broken


def test_relative_imports_count(tmp_path):
    root = tmp_path / "p"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "a.py").write_text("from . import b\nfrom .b import x\n")
    (root / "pkg" / "b.py").write_text("x = 1\n")
    found = codemap.discover(root)
    assert codemap.import_edges(root, found)["pkg.a"] == {"pkg.b"}


def test_the_public_interface():
    same = signatures.compare(PRICES, PRICES_BETTER)
    assert same == {"changed": [], "added": []}                     # a new private helper is free
    renamed = signatures.compare(PRICES, PRICES_RENAMED)
    assert renamed["changed"] == ["total: def(items (positional), tax (positional = 0.2)) -> "
                                  "def(rows (positional), tax (positional = 0.2))"]
    added = signatures.compare(PRICES, PRICES + "\n\ndef extra():\n    return 1\n")
    assert added == {"changed": [], "added": ["extra: def()"]}
    data = "from dataclasses import dataclass\n\n\n@dataclass\nclass P:\n    name: str\n    age: int = 0\n"
    assert signatures.compare(data, data.replace("age", "years"))["changed"] == [
        "P: class() @dataclass fields(name, age = 0) -> class() @dataclass fields(name, years = 0)"]
    assert signatures.compare(PRICES, "def total(:\n")["changed"][0].startswith("the module does not parse")
    assert signatures.compare("class A:\n    def f(self, x): ...\n", "class A:\n    @staticmethod\n    def f(x): ...\n")[
        "changed"] == ["A.f: def(self (positional), x (positional)) -> def(x (positional)) [staticmethod]"]


# --- Single --------------------------------------------------------------------------------------------------------

def test_single_refactors_a_module(tmp_path):
    code, record, kit = run(tmp_path, [{"write": {"shop/prices.py": PRICES_BETTER}}])
    assert code == 0 and record["status"] == "done" and record["schema"] == engine.SCHEMA
    entry = record["modules"]["shop.prices"]
    assert entry["result"] == "passed" and entry["lines_changed"]["added"] > 0
    (attempt,) = entry["attempts"]
    assert attempt["tests"]["ran"] == 4 and attempt["tests"]["failures"] == []   # its own 3 and report's 1 (importer)
    assert (tmp_path / "out" / "final" / "shop" / "prices.py").read_text() == PRICES_BETTER
    assert (tmp_path / "out" / "original" / "shop" / "prices.py").read_text() == PRICES
    assert "+def _subtotal(items):" in (tmp_path / "out" / "diff.patch").read_text()
    assert record["metrics"]["before"]["primary"]["mean_cc"] > record["metrics"]["after"]["primary"]["mean_cc"]
    assert record["cost"]["output_tokens"] == 100 and record["calls"][0]["module"] == "shop.prices"
    prompt = kit.seen[0]["prompt"]
    assert "shop.prices (shop/prices.py)" in prompt and "INTERFACE.md" not in prompt and "OpenAPI" not in prompt
    assert kit.seen[0]["args"][kit.seen[0]["args"].index("--model") + 1] == "claude-sonnet-5-5"


def test_a_failed_attempt_is_undone_and_the_retry_is_told_why(tmp_path):
    code, record, kit = run(tmp_path, [{"write": {"shop/prices.py": PRICES_BROKEN}},
                                       {"write": {"shop/prices.py": PRICES_BETTER}}])
    entry = record["modules"]["shop.prices"]
    assert entry["result"] == "passed" and [a["status"] for a in entry["attempts"]] == ["failed", "passed"]
    failing = {f["test"].split("::")[-1] for f in entry["attempts"][0]["tests"]["failures"]}
    assert failing == {"test_total", "test_total_no_tax", "test_describe"}
    retry = kit.seen[1]["prompt"]
    assert retry.startswith("This is attempt 2 for this module.") and "test_total" in retry
    assert "shop.prices (shop/prices.py)" in retry


def test_a_changed_public_interface_fails_the_stopper(tmp_path):
    code, record, kit = run(tmp_path, [{"write": {"shop/prices.py": PRICES_RENAMED}}] * 3)
    entry = record["modules"]["shop.prices"]
    assert entry["result"] == "skipped" and len(entry["attempts"]) == 3
    assert entry["attempts"][0]["interface"]["changed"][0].startswith("total:")
    assert "The public interface of the module changed" in kit.seen[1]["prompt"]
    assert (tmp_path / "out" / "final" / "shop" / "prices.py").read_text() == PRICES     # left unchanged


def test_changes_to_other_files_are_undone(tmp_path):
    code, record, kit = run(tmp_path, [{"write": {"shop/prices.py": PRICES_BETTER, "shop/report.py": "broken = (\n",
                                                  "shop/new.py": "x = 1\n"}}])
    attempt = record["modules"]["shop.prices"]["attempts"][0]
    assert attempt["status"] == "passed" and attempt["outside_undone"] == ["shop/new.py", "shop/report.py"]
    assert (tmp_path / "out" / "final" / "shop" / "report.py").read_text() == REPORT
    assert not (tmp_path / "out" / "final" / "shop" / "new.py").exists()


def test_nothing_changed(tmp_path):
    code, record, kit = run(tmp_path, [{"write": {}}])
    assert record["modules"]["shop.prices"]["result"] == "no_change"
    assert (tmp_path / "out" / "diff.patch").read_text() == ""


# --- Iterative -----------------------------------------------------------------------------------------------------

def test_iterative_reverts_a_failing_round_and_keeps_a_good_one(tmp_path):
    calls = [{"write": {"shop/prices.py": PRICES_BROKEN}, "done": False},
             {"write": {"shop/prices.py": PRICES_BETTER}, "done": False},
             {"write": {}, "done": True}]
    code, record, kit = run(tmp_path, calls, approach="iterative")
    entry = record["modules"]["shop.prices"]
    (attempt,) = entry["attempts"]
    assert entry["result"] == "passed" and [r["accepted"] for r in attempt["rounds"]] == [False, True]
    assert attempt["calls"] == [1, 2, 3]
    second, third = kit.seen[1]["prompt"], kit.seen[2]["prompt"]
    assert second.startswith(engine.REVERTED) and "test_total" in second and "review 2 of at most 4" in second
    assert third.startswith(engine.ACCEPTED)
    assert "--resume" in kit.seen[1]["args"]                             # the same session
    assert (tmp_path / "out" / "final" / "shop" / "prices.py").read_text() == PRICES_BETTER


def test_iterative_attempt_whose_rounds_all_fail_is_retried(tmp_path):
    calls = [{"write": {"shop/prices.py": PRICES_BROKEN}, "done": True}] * 3 + [{"write": {"shop/prices.py": PRICES_BETTER}},
                                                                                {"write": {}, "done": True}]
    code, record, kit = run(tmp_path, calls, approach="iterative")
    entry = record["modules"]["shop.prices"]
    assert [a["status"] for a in entry["attempts"]] == ["failed", "passed"]
    assert kit.seen[3]["prompt"].startswith("This is attempt 2 for this module.")


# --- several modules -----------------------------------------------------------------------------------------------

def test_waves_run_the_importer_first_and_in_parallel(tmp_path):
    calls = [{"write": {}}, {"write": {}}, {"write": {"shop/prices.py": PRICES_BETTER}}]
    code, record, kit = run(tmp_path, calls, modules=None)
    assert record["order"]["waves"] == [["shop.report", "shop.units"], ["shop.prices"]]
    assert {s["module"] for s in kit.seen[:2]} == {"shop.report", "shop.units"}
    assert kit.seen[2]["module"] == "shop.prices"
    assert record["modules"]["shop.prices"]["result"] == "passed"


def test_the_stopper_waits_for_the_generated_tests(tmp_path):
    src = make_project(tmp_path)
    kit = FakeToolkit([{"write": {"shop/prices.py": PRICES_BROKEN}}, {"write": {"shop/prices.py": PRICES_BETTER}}],
                      generate_delay=0.3)
    code = refactor.main([str(src), "--modules", "shop.prices", "--out", str(tmp_path / "out")], toolkit=kit)
    record = json.loads((tmp_path / "out" / "result.json").read_text())
    assert code == 0 and record["tests"]["source"] == "generated"
    # without waiting, the broken first attempt would have passed on no tests
    assert [a["status"] for a in record["modules"]["shop.prices"]["attempts"]] == ["failed", "passed"]
    assert record["tests"]["modules"]["shop.prices"]["summary"]["plan"] == "pynguin+claude"


def test_the_stopper_waits_for_given_tests_still_being_generated(tmp_path):
    """--tests-wait: the service started the generation on the evaluation screen; the folder fills while the engine
    runs (15 December)."""
    src = make_project(tmp_path)
    kit = FakeToolkit([{"write": {"shop/prices.py": PRICES_BROKEN}}, {"write": {"shop/prices.py": PRICES_BETTER}}])
    given = tmp_path / "pregenerated"
    given.mkdir()
    threading.Timer(0.3, make_tests, args=(given, ("shop.prices",))).start()
    code = refactor.main([str(src), "--modules", "shop.prices", "--out", str(tmp_path / "out"),
                          "--tests", str(given), "--tests-wait"], toolkit=kit)
    record = json.loads((tmp_path / "out" / "result.json").read_text())
    assert code == 0 and record["tests"]["source"] == "given"
    # without waiting, the broken first attempt would have passed on no tests
    assert [a["status"] for a in record["modules"]["shop.prices"]["attempts"]] == ["failed", "passed"]


def test_without_tests_only_the_interface_is_checked(tmp_path):
    code, record, kit = run(tmp_path, [{"write": {"shop/prices.py": PRICES_BROKEN}}], tests=False)
    attempt = record["modules"]["shop.prices"]["attempts"][0]
    assert attempt["status"] == "passed" and attempt["tests"]["files"] == 0      # nothing to catch the change


# --- calls -----------------------------------------------------------------------------------------------------------

def test_a_usage_limit_stops_the_job(tmp_path):
    code, record, kit = run(tmp_path, [{"limit": True}])
    assert code == 5 and record["status"] == "limit" and record["modules"]["shop.prices"]["result"] == "running"
    assert "metrics" in record and record["metrics"]["after"]


def test_a_network_error_is_retried(tmp_path):
    code, record, kit = run(tmp_path, [{"network": True}, {"write": {"shop/prices.py": PRICES_BETTER}}])
    assert code == 0 and record["modules"]["shop.prices"]["result"] == "passed"
    assert [c["status"] for c in record["calls"]] == ["network", "ok"]


def test_the_model_is_chosen_and_checked(tmp_path):
    code, record, kit = run(tmp_path, [{"write": {"shop/prices.py": PRICES_BETTER}}], extra=("--model", "haiku"))
    assert kit.seen[0]["args"][kit.seen[0]["args"].index("--model") + 1] == "claude-haiku-5-5"
    assert record["model"] == "claude-haiku-5-5" and record["modules"]["shop.prices"]["result"] == "passed"
    code, record, kit = run(tmp_path / "b", [{"write": {"shop/prices.py": PRICES_BETTER}, "model": "claude-x"}] * 3)
    assert record["modules"]["shop.prices"]["result"] == "skipped"
    assert record["modules"]["shop.prices"]["attempts"][0]["reasons"] == ["model claude-x (asked for claude-sonnet-5-5)"]


# --- input -----------------------------------------------------------------------------------------------------------

def test_a_single_file(tmp_path):
    src = tmp_path / "pricing.py"
    src.write_text(PRICES)
    kit = FakeToolkit([{"write": {"pricing.py": PRICES_BETTER}}])
    code = refactor.main([str(src), "--no-tests", "--out", str(tmp_path / "out")], toolkit=kit)
    record = json.loads((tmp_path / "out" / "result.json").read_text())
    assert code == 0 and record["input"]["kind"] == "file" and record["input"]["modules_found"] == ["pricing"]
    assert (tmp_path / "out" / "final" / "pricing.py").read_text() == PRICES_BETTER


@pytest.mark.parametrize("name, text, message", [
    ("notes.txt", "hello", "only Python files"),
    ("big.py", "x = 1\n" * (engine.MAX_LINES + 1), "lines (at most"),
    ("bad.py", "def f(:\n", "does not parse"),
])
def test_unsupported_input(tmp_path, capsys, name, text, message):
    src = tmp_path / name
    src.write_text(text)
    code = refactor.main([str(src), "--no-tests", "--out", str(tmp_path / "out")], toolkit=FakeToolkit([]))
    assert code == 2 and message in capsys.readouterr().err


def test_unknown_module(tmp_path, capsys):
    code, record, kit = run(tmp_path, [], modules="shop.nothing")
    assert code == 2 and "unknown module(s): shop.nothing" in capsys.readouterr().err
