"""Tests of the engine's output for the service (docs/tool-api.md): ``run_result.json`` (3.4 ``RunResult``),
``events.jsonl`` (section 4), per-module metrics from the analyzer's files, and the cancel file. Same fakes as
``test_engine.py``: no Docker, no Claude.

    python -m pytest tool/refactor/tests -q
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from test_engine import (PRICES, PRICES_BETTER, PRICES_BROKEN, PRICES_RENAMED, FakeToolkit, make_project,  # noqa: F401
                         make_tests, run)

import refactor  # noqa: E402
import runresult  # noqa: E402


class FileToolkit(FakeToolkit):
    """The fake analyzer also gives per-file values: mean CC = lines / 10, one S01 per 10 lines; ``worse`` makes the
    after-measurement of prices.py one smell worse."""

    def __init__(self, calls, worse=False, cancel_on_call=None, **kw):
        super().__init__(calls, **kw)
        self.worse, self.cancel_on_call, self.stopped = worse, cancel_on_call, 0

    def claude(self, job, work, session, args, folder):
        ran = super().claude(job, work, session, args, folder)
        if self.cancel_on_call == len(self.seen):
            (job.out / "cancel").write_text("")
        return ran

    def measure(self, job, code, folder):
        files = {}
        for p in sorted(code.rglob("*.py")):
            rel, lines = p.relative_to(code).as_posix(), len(p.read_text().splitlines())
            smells = lines // 10 + (1 if self.worse and folder.name == "measure-after" and rel == "shop/prices.py" else 0)
            files[rel] = {"primary": {"mean_cc": lines / 10, "mean_cognitive": 1.0, "mi_weighted": 50.0,
                                      "duplication_pct": 0.0, "smell_count": smells},
                          "smell_counts": {"S01": smells} if smells else {}}
        return {**super().measure(job, code, folder), "files": files}

    def stop(self, job):
        self.stopped += 1


def result_of(tmp_path) -> dict:
    return json.loads((tmp_path / "out" / "run_result.json").read_text())


def events_of(tmp_path) -> list[dict]:
    return [json.loads(line) for line in (tmp_path / "out" / "events.jsonl").read_text().splitlines()]


# --- RunResult -------------------------------------------------------------------------------------------------------

def test_an_accepted_module_in_the_contract_shape(tmp_path):
    code, record, kit = run(tmp_path, [{"write": {"shop/prices.py": PRICES_BETTER}}],
                            toolkit=FileToolkit([{"write": {"shop/prices.py": PRICES_BETTER}}]))
    result = result_of(tmp_path)
    assert code == 0 and result["schema_version"] == 1 and result["status"] == "done"
    assert result["approach"] == "single" and result["model"] == "claude-sonnet-5-5"
    assert result["engine_version"].startswith("sha256:") and result["prompt_version"].startswith("sha256:")
    (module,) = result["modules"]
    assert module["module"] == "shop.prices" and module["outcome"] == "accepted" and module["reason"] is None
    assert module["attempts"] == 1 and module["warnings"] == []
    assert module["tests_run"]["passed"] == 4 and module["tests_run"]["failed"] == 0    # its own 3 and report's 1
    assert module["signature_check"] == {"ok": True, "changed": []}
    assert module["diff"].startswith("--- a/shop/prices.py") and "+def _subtotal(items):" in module["diff"]
    assert module["before"]["mean_cc"] == len(PRICES.splitlines()) / 10
    assert module["after"]["mean_cc"] == len(PRICES_BETTER.splitlines()) / 10
    assert module["smells_before"] == {"S01": len(PRICES.splitlines()) // 10}
    assert module["cost"]["output_tokens"] == 100 and result["cost"]["output_tokens"] == 100
    assert module["seconds"]["refactor"] == 1.0 and module["seconds"]["total"] >= module["seconds"]["stopper"]
    assert set(module) >= {"module", "outcome", "attempts", "reason", "warnings", "diff", "before", "after",
                           "smells_before", "smells_after", "tests_run", "signature_check", "cost", "seconds"}
    assert isinstance(result["seconds"], float)


def test_worse_metrics_warn_but_do_not_reject(tmp_path):
    kit = FileToolkit([{"write": {"shop/prices.py": PRICES_BETTER}}], worse=True)
    code, record, kit = run(tmp_path, [], toolkit=kit)
    (module,) = result_of(tmp_path)["modules"]
    assert module["outcome"] == "accepted" and module["reason"] is None
    assert module["smells_after"]["S01"] == module["smells_before"]["S01"] + 1
    assert module["warnings"] == ["metrics_worse"] and module["worse_metrics"] == ["smell_count"]


def test_a_changed_interface_leaves_the_module_unchanged(tmp_path):
    code, record, kit = run(tmp_path, [], toolkit=FileToolkit([{"write": {"shop/prices.py": PRICES_RENAMED}}] * 3))
    (module,) = result_of(tmp_path)["modules"]
    assert module["outcome"] == "unchanged" and module["reason"] == "signature_changed" and module["attempts"] == 3
    assert module["signature_check"]["ok"] is False and module["signature_check"]["changed"][0].startswith("total:")
    assert module["diff"] == "" and module["warnings"] == []


def test_failing_tests_leave_the_module_unchanged(tmp_path):
    code, record, kit = run(tmp_path, [], toolkit=FileToolkit([{"write": {"shop/prices.py": PRICES_BROKEN}}] * 3))
    (module,) = result_of(tmp_path)["modules"]
    assert module["outcome"] == "unchanged" and module["reason"] == "tests_failed"
    assert module["tests_run"]["failed"] == 3 and module["tests_run"]["passed"] == 1


def test_nothing_changed_is_unchanged(tmp_path):
    code, record, kit = run(tmp_path, [], toolkit=FileToolkit([{"write": {}}]))
    (module,) = result_of(tmp_path)["modules"]
    assert module["outcome"] == "unchanged" and module["reason"] == "no_change" and module["attempts"] == 1


def test_calls_that_never_work_fail_the_module(tmp_path):
    kit = FileToolkit([{"write": {"shop/prices.py": PRICES_BETTER}, "model": "claude-x"}] * 3)
    code, record, kit = run(tmp_path, [], toolkit=kit)
    (module,) = result_of(tmp_path)["modules"]
    assert module["outcome"] == "failed" and module["reason"] == "call_error" and module["attempts"] == 3


def test_iterative_reports_the_accepted_round(tmp_path):
    calls = [{"write": {"shop/prices.py": PRICES_BROKEN}, "done": False},
             {"write": {"shop/prices.py": PRICES_BETTER}, "done": False},
             {"write": {}, "done": True}]
    code, record, kit = run(tmp_path, [], approach="iterative", toolkit=FileToolkit(calls))
    result = result_of(tmp_path)
    (module,) = result["modules"]
    assert result["approach"] == "iterative" and module["outcome"] == "accepted" and module["attempts"] == 1
    assert module["tests_run"] == {"passed": 4, "failed": 0, "error": None, "files": 2}   # the accepted round
    assert module["seconds"]["refactor"] == 3.0


def test_a_usage_limit_waits_for_the_quota(tmp_path):
    code, record, kit = run(tmp_path, [], toolkit=FileToolkit([{"limit": True}]))
    result = result_of(tmp_path)
    assert code == 5 and result["status"] == "waiting_quota" and "resets_at" in result
    (module,) = result["modules"]
    assert module["outcome"] == "failed" and module["reason"] == "limit"
    assert result["errors"][0]["code"] == "limit"
    assert events_of(tmp_path)[-1]["event"] == "run_done" and events_of(tmp_path)[-1]["status"] == "waiting_quota"


def test_an_input_error_is_a_failed_run(tmp_path):
    code, record, kit = run(tmp_path, [], modules="shop.nothing", toolkit=FileToolkit([]))
    result = result_of(tmp_path)
    assert code == 2 and result["status"] == "failed" and result["modules"] == []
    assert result["errors"][0]["code"] == "invalid_input" and "shop.nothing" in result["errors"][0]["message"]
    assert [e["event"] for e in events_of(tmp_path)] == ["run_done"]


# --- events.jsonl ----------------------------------------------------------------------------------------------------

def test_progress_events_for_the_service(tmp_path):
    kit = FileToolkit([{"write": {"shop/prices.py": PRICES_BROKEN}}, {"write": {"shop/prices.py": PRICES_BETTER}}])
    code, record, kit = run(tmp_path, [], toolkit=kit)
    events = events_of(tmp_path)
    assert [e["id"] for e in events] == list(range(1, len(events) + 1))
    assert all(e["at"] for e in events)
    steps = [(e["step"], e["attempt"]) for e in events if e["event"] == "step"]
    assert steps == [("refactor", 1), ("stopper", 1), ("retry", 2), ("refactor", 2), ("stopper", 2)]
    assert {e["approach"] for e in events if e["event"] == "step"} == {"single"}
    assert events[-2] == {**events[-2], "event": "module_done", "module": "shop.prices", "outcome": "accepted"}
    assert events[-1]["event"] == "run_done" and events[-1]["status"] == "done"


def test_waiting_for_generated_tests_is_an_event(tmp_path):
    src = make_project(tmp_path)
    kit = FileToolkit([{"write": {"shop/prices.py": PRICES_BETTER}}], generate_delay=0.3)
    refactor.main([str(src), "--modules", "shop.prices", "--out", str(tmp_path / "out")], toolkit=kit)
    steps = [e["step"] for e in events_of(tmp_path) if e["event"] == "step"]
    assert steps == ["refactor", "waiting_tests", "stopper"]


def test_modules_done_one_by_one(tmp_path):
    kit = FileToolkit([{"write": {}}, {"write": {}}, {"write": {"shop/prices.py": PRICES_BETTER}}])
    code, record, kit = run(tmp_path, [], modules=None, toolkit=kit)
    done = [(e["module"], e["outcome"]) for e in events_of(tmp_path) if e["event"] == "module_done"]
    assert sorted(done[:2]) == [("shop.report", "unchanged"), ("shop.units", "unchanged")]
    assert done[2] == ("shop.prices", "accepted")
    assert [m["module"] for m in result_of(tmp_path)["modules"]] == ["shop.prices", "shop.report", "shop.units"]


# --- cancel ----------------------------------------------------------------------------------------------------------

def test_the_cancel_file_stops_the_job(tmp_path):
    kit = FileToolkit([{"write": {"shop/prices.py": PRICES_BETTER}}], cancel_on_call=1)
    code, record, kit = run(tmp_path, [], toolkit=kit)
    result = result_of(tmp_path)
    assert code == 6 and record["status"] == "cancelled" and result["status"] == "cancelled"
    (module,) = result["modules"]
    assert module["outcome"] == "failed" and module["reason"] == "cancelled"
    assert (tmp_path / "out" / "final" / "shop" / "prices.py").read_text() == PRICES      # nothing written
    assert events_of(tmp_path)[-1] == {**events_of(tmp_path)[-1], "event": "run_done", "status": "cancelled"}
    assert len(kit.seen) == 1


# --- per-module metrics from the analyzer's files ------------------------------------------------------------------

def write_csv(path: Path, header: str, rows: list[str]) -> None:
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")


def test_file_metrics_follow_the_analyzer_formulas(tmp_path):
    a = tmp_path / "analysis"
    (a / "raw" / "jscpd").mkdir(parents=True)
    write_csv(a / "files.csv", "run_label,schema_version,path,loc,sloc,mi",
              ["x,1.0,shop/prices.py,40,30,62.5", "x,1.0,shop/report.py,20,10,80.0", "x,1.0,shop/units.py,5,3,"])
    write_csv(a / "functions.csv", "run_label,schema_version,path,qualname,cc,cognitive",
              ["x,1.0,shop/prices.py,total,4,3", "x,1.0,shop/prices.py,cheapest,2,", "x,1.0,shop/report.py,describe,1,0"])
    write_csv(a / "smells.csv", "run_label,schema_version,s_id,path,counted",
              ["x,1.0,S01,shop/prices.py,1", "x,1.0,S01,shop/prices.py,1", "x,1.0,S03,shop/prices.py,0",
               "x,1.0,S07,shop/report.py,1"])
    write_csv(a / "duplication.csv", "run_label,schema_version,clone_id,file_a,start_a,end_a,file_b,start_b,end_b",
              ["x,1.0,1,shop/prices.py,1,5,shop/report.py,2,6", "x,1.0,2,shop/prices.py,4,8,shop/prices.py,20,24"])
    (a / "raw" / "jscpd" / "jscpd-report.json").write_text(json.dumps({"statistics": {"formats": {"python": {
        "sources": {"/tmp/ws/lms/shop/prices.py": {"lines": 40}, "/tmp/ws/lms/shop/report.py": {"lines": 25}}}}}}))
    m = runresult.file_metrics(a)
    assert m["shop/prices.py"]["primary"] == {"mean_cc": 3.0, "mean_cognitive": 3.0, "mi_weighted": 62.5,
                                              "duplication_pct": 32.5, "smell_count": 2}    # lines 1-8 and 20-24: 13/40
    assert m["shop/prices.py"]["smell_counts"] == {"S01": 2}
    assert m["shop/report.py"]["primary"]["duplication_pct"] == 20.0                      # 5 of the 25 lines jscpd read
    assert m["shop/units.py"]["primary"] == {"mean_cc": None, "mean_cognitive": None, "mi_weighted": None,
                                             "duplication_pct": 0.0, "smell_count": 0}
    assert runresult.file_metrics(tmp_path / "nothing") == {}


def test_worse_uses_the_d20_thresholds():
    base = {"mean_cc": 3.0, "mean_cognitive": 2.0, "mi_weighted": 60.0, "duplication_pct": 1.0, "smell_count": 4}
    assert runresult.worse_metrics(base, dict(base)) == []
    assert runresult.worse_metrics(base, {**base, "mean_cc": 3.009, "mi_weighted": 59.95, "duplication_pct": 1.04}) == []
    assert runresult.worse_metrics(base, {**base, "mean_cc": 3.01, "mi_weighted": 59.9, "smell_count": 5}) == [
        "mean_cc", "mi_weighted", "smell_count"]
    assert runresult.worse_metrics(base, {**base, "mi_weighted": 70.0, "smell_count": 2}) == []    # better is fine
    assert runresult.worse_metrics(base, {**base, "mean_cc": None}) == []


@pytest.mark.parametrize("status,api", [("done", "done"), ("limit", "waiting_quota"), ("error", "failed"),
                                         ("cancelled", "cancelled")])
def test_statuses(status, api):
    assert runresult.STATUSES[status] == api


def test_a_jscpd_report_without_per_file_sources(tmp_path):
    """The jscpd of the image gives only counts under ``formats.<format>.sources``: the files' lines are used."""
    a = tmp_path / "analysis"
    (a / "raw" / "jscpd").mkdir(parents=True)
    write_csv(a / "files.csv", "run_label,schema_version,path,loc,sloc,mi", ["x,1.0,gradebook.py,50,40,30.0"])
    write_csv(a / "duplication.csv", "run_label,schema_version,clone_id,file_a,start_a,end_a,file_b,start_b,end_b",
              ["x,1.0,1,gradebook.py,1,5,gradebook.py,11,15"])
    (a / "raw" / "jscpd" / "jscpd-report.json").write_text(json.dumps(
        {"statistics": {"formats": {"python": {"sources": 1, "total": {"lines": 50}}}, "total": {"sources": 1}}}))
    assert runresult.file_metrics(a)["gradebook.py"]["primary"]["duplication_pct"] == 20.0     # 10 of 50 lines


class NoTestsToolkit(FileToolkit):
    """The test generation ends at once without writing anything (as with a broken Docker call)."""

    def generate_tests(self, job, code, names, out):
        out.mkdir(parents=True, exist_ok=True)
        return type("Handle", (), {"poll": lambda self: 1})()


def test_an_ended_test_generation_is_not_waited_for(tmp_path):
    src = make_project(tmp_path)
    kit = NoTestsToolkit([{"write": {"shop/prices.py": PRICES_BETTER}}])
    started = time.monotonic()
    refactor.main([str(src), "--modules", "shop.prices", "--out", str(tmp_path / "out")], toolkit=kit)
    assert time.monotonic() - started < 60                        # not TESTS_WAIT_S
    result = result_of(tmp_path)
    (module,) = result["modules"]
    assert module["outcome"] == "accepted" and module["warnings"] == ["no_tests"]
    assert module["tests_run"]["files"] == 0
    assert any("ended without tests for shop.prices" in n for n in result["notes"])


def test_without_tests_an_accepted_module_is_flagged(tmp_path):
    code, record, kit = run(tmp_path, [], tests=False, toolkit=FileToolkit([{"write": {"shop/prices.py": PRICES_BETTER}}]))
    (module,) = result_of(tmp_path)["modules"]
    assert module["outcome"] == "accepted" and module["warnings"] == ["no_tests"]


def test_the_versions_cover_the_code_the_engine_depends_on(tmp_path):
    root = tmp_path / "repo"
    for rel, text in {"tool/refactor/engine.py": "a", "tool/refactor/prompts/single.md": "p",
                      "experiments/run_multiagent.py": "m", "experiments/prompts/multiagent/plan.md": "q",
                      "scripts/analyzer/aggregate.py": "s", "tool/testgen/generate.sh": "g",
                      "tool/refactor/tests/test_engine.py": "t", "docs/notes.md": "d"}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    here = root / "tool" / "refactor"
    first = runresult.versions(here)
    for rel, key in (("experiments/run_multiagent.py", "engine_version"), ("scripts/analyzer/aggregate.py", "engine_version"),
                     ("tool/testgen/generate.sh", "engine_version"), ("experiments/prompts/multiagent/plan.md", "prompt_version"),
                     ("tool/refactor/prompts/single.md", "prompt_version")):
        before = runresult.versions(here)
        (root / rel).write_text((root / rel).read_text() + "x")
        after = runresult.versions(here)
        assert after[key] != before[key], rel
        other = "prompt_version" if key == "engine_version" else "engine_version"
        assert after[other] == before[other], rel
    before = runresult.versions(here)
    (root / "tool/refactor/tests/test_engine.py").write_text("changed")      # tests and docs do not count
    (root / "docs/notes.md").write_text("changed")
    assert runresult.versions(here) == before and before != first
    (root / "experiments/run_multiagent.py").write_bytes(b"m\r\n")         # line ends do not count
    crlf = runresult.versions(here)
    (root / "experiments/run_multiagent.py").write_bytes(b"m\n")
    assert runresult.versions(here) == crlf
