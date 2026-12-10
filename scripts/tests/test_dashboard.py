"""Tests of the experiment dashboard (experiments/dashboard.py): it reads what the engine writes, shows a running
call live, points to where a run went wrong and compares the approaches. Runs made with the fake Claude."""

from __future__ import annotations

import json
import shutil
import sys
import threading
import urllib.request
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS / "tests" / "fixtures" / "experiments"))

import support  # noqa: E402
from support import quality  # noqa: E402

sys.path.insert(0, str(SCRIPTS.parent / "experiments"))
import dashboard  # noqa: E402
import run_iterative  # noqa: E402
import run_single  # noqa: E402


def make_runs(tmp_path, monkeypatch) -> Path:
    """A successful Single run, a failed Single run, an Iterative run with a rejected round, and a pilot copy."""
    root = tmp_path / "experiments"

    def go(module, run_id, calls):
        folder = tmp_path / f"p-{run_id}"
        folder.mkdir()
        project = support.make_project(folder)
        support.scenario(monkeypatch, folder, calls)
        argv = support.argv(project, run_id)
        argv[argv.index("--out-root") + 1] = str(root)
        module.main(argv, support.FakeToolkit())

    go(run_single, "s01", [{"write": {"lms/quality.json": quality(mean_cc=2.5)}}])
    go(run_single, "s02", [{"write": {"lms/quality.json": quality(mean_cc=2.6, fail={"heldout": ["T-A-01-b"]})}}])
    go(run_iterative, "i01", [
        {"write": {"lms/quality.json": quality(mean_cc=2.5, fail={"feedback": ["T-A-02-a"]})}},
        {"write": {"lms/quality.json": quality(mean_cc=2.7)}, "text": "REFACTORING_DONE"}, {"text": "REFACTORING_DONE"}])
    shutil.copytree(root / "iterative" / "i01", root / "pilot" / "iterative" / "i01")
    return root


def test_finds_runs_and_groups(tmp_path, monkeypatch):
    root = make_runs(tmp_path, monkeypatch)
    keys = sorted(dashboard.find_runs(root))
    assert keys == ["iterative/i01", "pilot/iterative/i01", "single/s01", "single/s02"]   # no tests/run.json etc.
    assert dashboard.group_of("pilot/iterative/i01", "iterative") == "pilot"
    assert dashboard.group_of("single/s01", "single") == ""


def test_summary_and_detail_point_to_the_failure(tmp_path, monkeypatch):
    root = make_runs(tmp_path, monkeypatch)
    ok = dashboard.summary("single/s01", root / "single" / "s01")
    assert ok["outcome"] == "success" and ok["deltas"]["mean_cc"] == -0.5 and ok["metric_status"]["mean_cc"] == "improved"
    failed = dashboard.detail("single/s02", root / "single" / "s02")
    assert failed["outcome"] == "failed" and failed["final"]["best"]["regressions"] == [{"case": "T-A-01-b", "module": "1"}]
    it = dashboard.detail("iterative/i01", root / "iterative" / "i01")
    first = it["rounds_detail"][0]
    assert first["accepted"] is False and first["regressions"] == [{"case": "T-A-02-a", "module": "1"}]
    assert "T-A-02-a" in first["feedback"]                                   # the text the model got
    assert it["rounds_detail"][1]["accepted"] is True and it["best_round"] == 2 and it["live"] is None


def test_live_view_of_a_running_call(tmp_path, monkeypatch):
    root = make_runs(tmp_path, monkeypatch)
    folder = root / "iterative" / "i01"
    record = json.loads((folder / "run.json").read_text())
    record.update({"status": "running", "calls": record["calls"][:1]})
    record["events"].append({"at": "2026-11-21T16:00:00+03:00", "text": "call 2 (round-n) started"})
    (folder / "run.json").write_text(json.dumps(record))
    stream = folder / "calls" / "call-2" / "stream.jsonl"
    stream.write_text("\n".join(json.dumps({"type": "assistant", "message": {"content": [block]}}) for block in [
        {"type": "tool_use", "name": "Read", "input": {"file_path": "/work/lms/loans/service.py"}},
        {"type": "tool_use", "name": "Edit", "input": {"file_path": "/work/lms/loans/service.py"}},
        {"type": "text", "text": "Splitting the fee calculation."}]) + "\n{not json\n")
    live = dashboard.detail("iterative/i01", folder)["live"]
    assert live["call"] == 2 and live["text"] == "Splitting the fee calculation."
    assert live["actions"] == [{"tool": "Read", "target": "lms/loans/service.py"},
                               {"tool": "Edit", "target": "lms/loans/service.py"}]


def test_running_run_without_its_engine_is_stopped(tmp_path, monkeypatch):
    root = make_runs(tmp_path, monkeypatch)
    folder = root / "iterative" / "i01"
    record = json.loads((folder / "run.json").read_text())
    record.update({"status": "running", "calls": record["calls"][:1]})
    record["events"].append({"at": "2026-11-21T16:00:00+03:00", "text": "call 2 (round-n) started"})
    (folder / "run.json").write_text(json.dumps(record))
    for stream in folder.glob("calls/*/stream.jsonl"):
        stream.unlink()                                                     # only the last event is a sign of life
    lock = tmp_path / ".run.lock"
    board = dashboard.Dashboard(root, lock)

    def shown():
        listed = {s["key"]: s for s in board.runs("real")["runs"]}["iterative/i01"]
        return listed["status"], board.run("iterative/i01")

    status, one = shown()                       # no lock and nothing written since 21 November: the engine is gone
    assert status == "stopped" and one["status"] == "stopped" and one["live"] is None
    assert "has written nothing since 2026-11-21" in one["stop_reason"]
    lock.write_text("who=x\nwhat=run_single.py s09\nstart=2026-11-21T13:00:00Z\npid=1\n")
    assert shown()[0] == "stopped"                                          # the lock is held by another run
    lock.write_text("who=x\nwhat=run_iterative.py i01\nstart=2026-11-21T13:00:00Z\npid=1\n")
    status, one = shown()
    assert status == "running" and one["live"]["call"] == 2                 # its engine holds the lock
    assert json.loads((folder / "run.json").read_text())["status"] == "running"   # the record is not changed

    # W13: the engine frees the lock during every Claude call; a run that wrote something lately is still running
    data = {"status": "running", "run_id": "i01", "last_event_at": "2026-11-21T16:00:00+03:00", "live": {}}
    at = dashboard.dt.datetime.fromisoformat("2026-11-21T16:00:00+03:00")
    quiet = dashboard.dt.timedelta(seconds=dashboard.QUIET_S)
    assert dashboard.mark_stopped(dict(data), None, folder, at + quiet)["status"] == "running"
    late = dashboard.mark_stopped(dict(data), None, folder, at + quiet + dashboard.dt.timedelta(minutes=1))
    assert late["status"] == "stopped" and late["live"] is None
    stream = folder / "calls" / "call-2" / "stream.jsonl"                   # a call writes its stream, not events
    stream.write_text("{}\n")
    assert dashboard.mark_stopped(dict(data), None, folder)["status"] == "running"


# The keys the API returned before the fields for the clearer page were added: none may disappear (plan, PR 1).
SUMMARY_KEYS = {"accepted", "account", "approach", "best_metrics", "calls", "claude_s", "current", "deltas",
                "finished_at", "group", "key", "metric_status", "outcome", "reasons", "regressions", "rounds", "run_id",
                "start_metrics", "start_ref", "start_sha", "started_at", "status", "tests_modules", "usd", "valid",
                "window"}
DETAIL_KEYS = SUMMARY_KEYS | {"best_round", "best_tag", "budget", "calls_detail", "changes", "effort", "events", "final",
                              "live", "model", "roles", "rounds_detail", "stop_reason"}
COMPARE_KEYS = {"claude_min", "deltas", "outcomes", "runs", "success", "usd", "valid", "window_used"}


def test_no_api_key_disappears(tmp_path, monkeypatch):
    root = make_runs(tmp_path, monkeypatch)
    board = dashboard.Dashboard(root, tmp_path / ".run.lock")
    data = board.runs("all")
    assert {"compare", "lock", "root", "runs"} <= set(data)
    for listed in data["runs"]:
        assert SUMMARY_KEYS <= set(listed), SUMMARY_KEYS - set(listed)
        assert DETAIL_KEYS <= set(board.run(listed["key"])), DETAIL_KEYS - set(board.run(listed["key"]))
    for approach in dashboard.APPROACHES:
        assert COMPARE_KEYS <= set(data["compare"][approach])
    write_module_run(root)
    assert SUMMARY_KEYS <= set(board.run("multiagent/mm09")) and DETAIL_KEYS <= set(board.run("multiagent/mm09"))


def metrics(**after):
    return {"primary": {m: {"after": v} for m, v in after.items()}}


START = {"mean_cc": 3.0, "mean_cognitive": 2.0, "mi_weighted": 40.0, "duplication_pct": 3.0, "smell_count": 360}


def write_module_run(root: Path, **changes) -> Path:
    """A hand-written module-mode Multi-Agent record (shape of run_modules.py): module 9 passed, module 14 passed
    after a retry, module 10 skipped after 3 attempts, module 17 unfinished, module 23 not reached; one call cut by the
    usage limit."""
    folder = root / "multiagent" / "mm09"
    folder.mkdir(parents=True, exist_ok=True)
    attempt = lambda n, ok: {"attempt": n, "calls": [n], "passed": ok, "reasons": [] if ok else ["openapi"]}  # noqa: E731
    record = {
        "approach": "multiagent", "run_id": "mm09", "repetition": "2", "mode": "modules", "order": [9, 14, 10, 17, 23],
        "max_attempts": 3, "start_ref": "v0-ai-baseline", "start_sha": "3bd14129262d562e9f66eb899737119ce7d6c586",
        "started_at": "2026-12-06T16:00:00+03:00", "finished_at": "2026-12-07T04:30:00+03:00",
        "status": "finished", "outcome": "success", "valid": True, "baseline_primary": START,
        "best_facts": metrics(mean_cc=2.4, mean_cognitive=1.5, mi_weighted=42.0, duplication_pct=1.5, smell_count=354),
        "modules": [
            {"no": 9, "name": "Search", "attempts": [attempt(1, True)], "result": "passed"},
            {"no": 14, "name": "API layer", "attempts": [attempt(1, False), attempt(2, True)], "result": "passed"},
            {"no": 10, "name": "Notifications", "attempts": [attempt(k, False) for k in (1, 2, 3)], "result": "skipped"},
            {"no": 17, "name": "Digital resources", "attempts": [attempt(1, False)]}],
        "rounds": [{"round": 1, "module": 9, "attempt": 1, "accepted": True,
                    "facts": metrics(mean_cc=2.9, mean_cognitive=1.9, mi_weighted=40.5, duplication_pct=2.9,
                                     smell_count=358)}],
        "calls": [{"number": 1, "kind": "analyzer-prep", "status": "finished", "usd_diff": 7.5, "wall_s": 1800},
                  {"number": 2, "kind": "multiagent-m09-a1", "status": "limit", "usd_diff": 4.0, "wall_s": 5400},
                  {"number": 3, "kind": "multiagent-m09-a1", "status": "finished", "usd_diff": 2.0, "wall_s": 600}],
        "limit_cuts": [{"module": 9, "kind": "five_hour", "discarded_calls": [2]}], "wait_s": 3600.0, "pauses": 1,
        "events": [{"at": "2026-12-07T04:30:00+03:00", "text": "final check: success"}],
        **changes}
    (folder / "run.json").write_text(json.dumps(record))
    return folder


def test_module_run_structure(tmp_path):
    folder = write_module_run(tmp_path)
    (tmp_path / "runs.csv").write_text("run_id,approach,repetition,note\nmm09,multiagent,2,first\nmm09,multiagent,2,"
                                       "rejudged\nsm09,single,1,\n")
    s = dashboard.summary("multiagent/mm09", folder)
    assert (s["mode"], s["series"], s["repetition"]) == ("modules", "main", "2")
    assert s["code"] == {"id": "full", "label": "Full code", "ref": "v0-ai-baseline", "sha": "3bd14129262d"}
    assert s["modules_total"] == 5 and s["progress"] == {"reached": 4, "of": 5}
    assert s["module_results"] == {"passed": 2, "passed_after_retry": 1, "no_change": 0, "skipped": 1,
                                   "unfinished": 1, "not_reached": 1}
    assert s["duration_s"] == 12.5 * 3600 and s["wait_s"] == 3600.0 and s["limit_cuts"] == 1
    assert s["calls_discarded"] == [2] and s["usd_lost"] == 4.0
    assert s["kept_source"] == "final code (module mode)" and s["kept_metrics"]["smell_count"] == 354
    assert s["improvement_pct"] == {"mean_cc": 20.0, "mean_cognitive": 25.0, "mi_weighted": 5.0,
                                    "duplication_pct": 50.0, "smell_count": 1.67}
    assert s["last_measured"] is None
    assert [r["note"] for r in s["csv_rows"]] == ["first", "rejudged"]                # every row of the run
    assert s["has_notes"] is False
    (folder / "NOTE.md").write_text("stopped by hand")
    assert dashboard.summary("multiagent/mm09", folder)["has_notes"] is True


def test_kept_result_and_last_measured(tmp_path):
    stopped = dashboard.summary("multiagent/mm09", write_module_run(
        tmp_path, status="running", outcome=None, valid=None, finished_at=None, best_facts=None))
    assert stopped["kept_metrics"] is None and stopped["duration_s"] is None
    assert stopped["last_measured"] == {"round": 1, "module": 9, "attempt": 1, "accepted": True, "metrics": {
        "mean_cc": 2.9, "mean_cognitive": 1.9, "mi_weighted": 40.5, "duplication_pct": 2.9, "smell_count": 358}}
    # whole project, no round kept: the starting code is the result, not the measured round (D15)
    whole = dashboard.summary("multiagent/mm09", write_module_run(
        tmp_path, mode=None, order=None, modules=None, outcome="no_improvement",
        rounds=[{"round": 1, "accepted": False, "facts": metrics(smell_count=361)}],
        best_facts=metrics(smell_count=361)))
    assert (whole["mode"], whole["series"], whole["module_results"]) == ("whole_project", "whole_project", None)
    assert whole["kept_source"] == "start: no round kept" and whole["kept_metrics"] == START
    assert whole["improvement_pct"]["smell_count"] == 0.0 and whole["best_metrics"]["smell_count"] == 361
    pilot = dashboard.summary("multiagent/mm09", write_module_run(tmp_path, start_ref="ce03f54", start_sha="ce03f54ab"))
    assert pilot["series"] == "pilot" and pilot["code"]["label"] == "Pilot code"


def test_module_detail(tmp_path):
    """Modules in processing order with their attempts, module checks, files, inner rounds and module calls; calls
    attributed to their module (also a discarded one); all events; the last accepted check as the result (D18)."""
    root = tmp_path / "experiments"
    folder = write_module_run(root, approach="iterative", status="running", outcome=None, valid=None, final=None,
                              best_facts=None, finished_at=None, state=None)
    record = json.loads((folder / "run.json").read_text())
    numbers = iter(range(3, 9))                                 # module 9 keeps call 1; then 3, 4, 5 ... in order
    for module in record["modules"][1:]:
        for a in module["attempts"]:
            a["calls"] = [next(numbers)]
    record["modules"][0]["attempts"][0]["rounds"] = [
        {"round": 1, "call": 1, "accepted": False, "regressions": 1, "reasons": ["tests"], "metric_rule": {"accepted": False},
         "folder": "modules\\m09\\a1\\r1", "wall_s": 60, "feedback_lines": 2},
        {"round": 2, "call": 3, "accepted": True, "regressions": 0, "reasons": [], "folder": "modules/m09/a1/r2"}]
    record["rounds"][0]["facts"]["folder"] = "modules/m09/a1"
    record["rounds"].append({"round": 2, "module": 14, "attempt": 1, "accepted": False, "stopper_reasons": ["openapi"],
                             "facts": {"folder": "modules/m14/a1", "primary": {}}})
    record["module_calls"] = [{"module": 14, "attempt": 1, "call": 3, "returns": 1, "reviewer_verdicts": ["REJECT", "APPROVE"]}]
    record["resumed_after_crash"] = [{"module": 17, "attempt": 1, "discarded_calls": [9]}]
    record["calls"].append({"number": 9, "kind": "iterative-m17-c1", "status": "ok"})
    record["events"] = [{"at": "2026-12-07T04:30:00+03:00", "text": f"event {i}"} for i in range(75)]
    (folder / "run.json").write_text(json.dumps(record))
    (folder / "state.json").write_text(json.dumps({"modules": [{"no": 9, "name": "Search", "level": "simple"},
                                                              {"no": 14, "name": "API layer", "level": "complex"}]}))
    a1 = folder / "modules" / "m09" / "a1"
    (a1 / "r1").mkdir(parents=True)
    (a1 / "r1" / "feedback.txt").write_text("T-SRCH-01-a failed\nexpected 200\n")
    (a1 / "diff.patch").write_text("diff")
    (folder / "modules" / "m14" / "a1" / "openapi").mkdir(parents=True)
    (folder / "modules" / "m14" / "a1" / "openapi" / "diff.txt").write_text("GET /x changed")
    (folder / "modules" / "m14" / "a1" / "retry.txt").write_text("the API changed")
    (folder / "modules" / "m09" / "a1" / "compare").mkdir()
    (folder / "modules" / "m09" / "a1" / "compare" / "compare.json").write_text(json.dumps(
        {"inventory": {"added": [f"f{i}" for i in range(50)], "removed": []}}))
    d = dashboard.detail("iterative/mm09", folder)
    mods = {m["no"]: m for m in d["modules"]}
    assert [m["no"] for m in d["modules"]] == [9, 14, 10, 17, 23] and mods[14]["position"] == 2
    assert (mods[9]["name"], mods[9]["level"], mods[14]["level"]) == ("Search", "simple", "complex")
    assert [mods[n]["result"] for n in (9, 14, 10, 17, 23)] == ["passed", "passed", "skipped", "unfinished", "not_reached"]
    rounds = mods[9]["attempts"][0]["rounds"]
    assert rounds[0]["feedback"] == {"text": "T-SRCH-01-a failed\nexpected 200\n", "truncated": False}  # aK/rN (D8)
    assert rounds[1]["feedback"]["text"] == "" and rounds[0]["metric_rule"] == {"accepted": False}
    assert mods[9]["attempts"][0]["files"] == {"diff_patch": "modules/m09/a1/diff.patch"}
    assert mods[9]["attempts"][0]["check"]["metrics_total"]["smell_count"] == 358
    failed = mods[14]["attempts"][0]
    assert failed["files"] == {"retry": "modules/m14/a1/retry.txt", "openapi_diff": "modules/m14/a1/openapi/diff.txt"}
    assert failed["check"]["stopper_reasons"] == ["openapi"] and failed["ma"][0]["reviewer_verdicts"] == ["REJECT", "APPROVE"]
    calls = {c["number"]: c for c in d["calls_detail"]}
    assert (calls[1]["role_label"], calls[1]["module"]) == ("Analyzer call", 9)    # listed in module 9's attempt
    assert calls[2]["discarded"]["by"] == "usage limit" and calls[9]["discarded"]["by"] == "crash"
    assert (calls[9]["module"], calls[9]["attempt"], calls[3]["module_name"]) == (17, 1, "API layer")
    assert d["calls_discarded"] == [2, 9]
    assert d["events_total"] == 75 and len(d["events"]) == 75                     # not cut to the last 60
    assert d["rounds_detail"][1]["label"] == "Module 14 · API layer, attempt 1"
    assert d["changes"]["source"] == "last accepted check (module 9, attempt 1)" and len(d["changes"]["added_names"]) == 50
    assert d["history"]["resumed_after_crash"][0]["discarded_calls"] == [9] and d["settings"]["max_attempts"] == 3


def test_module_measurements_are_labelled_and_grouped(tmp_path):
    """Module mode: the final check first, then every module check in processing order with its module and test
    scope, each followed by Iterative's inner rounds; folders without test results are not offered."""
    folder = write_module_run(tmp_path, final={"best": {"folder": "final", "round": 1}})
    record = json.loads((folder / "run.json").read_text())
    record["modules"][0]["tests"] = {"cases": 15, "source": "feedback", "modules": [9, 14], "note": ""}
    record["modules"][0]["attempts"][0]["rounds"] = [{"round": 1, "folder": "modules\\m09\\a1\\r1", "accepted": True},
                                                     {"round": 2, "folder": "modules/m09/a1/r2", "accepted": False}]
    record["rounds"][0]["facts"]["folder"] = "modules/m09/a1"
    (folder / "run.json").write_text(json.dumps(record))
    for sub in ("final", "modules/m09/a1", "modules/m09/a1/r1", "modules/m14/a2"):
        (folder / sub / "tests").mkdir(parents=True)
    options = dashboard.measurements(record, folder)
    assert [(o["group"], o["folder"]) for o in options] == [
        ("final", "final"), ("module", "modules/m09/a1"), ("inner_round", "modules/m09/a1/r1"), ("module", "modules/m14/a2")]
    assert options[1]["label"] == "1. Module 9 · Search, attempt 1 — module check (15 module tests)"
    assert options[2]["label"] == "1. Module 9 · Search, attempt 1, round 1 — module tests"
    assert options[1]["scope"]["modules"] == [9, 14] and options[3]["position"] == 2
    assert dashboard.measurements({**record, "mode": None}, folder)[0]["kind"] == "final"   # whole project: as before


def test_notes_and_files_stay_inside_their_folder(tmp_path):
    """Notes, reports and files of a run are read-only and no path leaves the run folder or the allow-list."""
    root = tmp_path / "experiments"
    folder = write_module_run(root)
    (folder / "NOTE.md").write_bytes(b"# Stopped by hand\n")
    (root / "multiagent" / "README.md").write_text("approach notes")
    (folder / "modules" / "m09" / "a1").mkdir(parents=True)
    (folder / "modules" / "m09" / "a1" / "retry.txt").write_text("x" * (dashboard.PREVIEW_BYTES + 10))
    (tmp_path / "secret.txt").write_text("outside")
    board = dashboard.Dashboard(root, tmp_path / ".run.lock")
    notes = board.notes("multiagent/mm09")
    assert [n["text"] for n in notes["notes"]] == ["# Stopped by hand\n", "approach notes"]   # run folder, then above
    assert {"path": "NOTE.md", "size": 18} in notes["files"]
    preview = board.file("multiagent/mm09", "modules/m09/a1/retry.txt")
    assert preview["truncated"] and len(preview["text"]) == dashboard.PREVIEW_BYTES
    assert len(board.file("multiagent/mm09", "modules/m09/a1/retry.txt", raw=True)["text"]) == dashboard.PREVIEW_BYTES + 10
    for bad in ("../../../secret.txt", "..\\..\\..\\secret.txt", str(tmp_path / "secret.txt"), "/etc/passwd",
                "C:/Windows/win.ini", "modules", ""):
        assert board.file("multiagent/mm09", bad) is None, bad
    try:
        (folder / "link.txt").symlink_to(tmp_path / "secret.txt")
        assert board.file("multiagent/mm09", "link.txt") is None                   # a link out of the folder
    except (OSError, NotImplementedError):
        pass                                                                        # no symlinks on this system
    assert board.file("unknown/run", "NOTE.md") is None
    assert board.doc("docs/decisions/006-week7-module-mode.md")["path"] == "docs/decisions/006-week7-module-mode.md"
    assert dashboard.Dashboard.doc("docs/metrics.md")["path"] == "docs/metrics.md"     # the Guide links to the docs
    for bad in ("README.md", "experiments/dashboard.py", "results/analysis/week7/../../../README.md",
                "docs/../README.md", "results/experiments/../../experiments/common.py", "docs/decisions/../../.git/config"):
        assert dashboard.Dashboard.doc(bad) is None, bad


def fake_summary(run_id, approach, *, code="full", mode="modules", status="finished", valid=True, outcome="success",
                 smells=None, usd=10.0, group=""):
    start = {m: 100.0 for m in dashboard.PRIMARY}
    kept = None if smells is None else {**start, "smell_count": smells}
    return {"run_id": run_id, "key": f"{approach}/{run_id}", "approach": approach, "group": group,
            "code": {"id": code}, "mode": mode, "series": "main", "status": status, "valid": valid, "outcome": outcome,
            "role": {"kind": "x", "label": "x", "reason": "because"}, "accepted": 1,
            "deltas": {m: (None if kept is None else kept[m] - 100.0) for m in dashboard.PRIMARY},
            "improvement_pct": dashboard.improvement_pct(start, kept), "kept_metrics": kept, "kept_source": "final",
            "start_metrics": start, "usd": usd, "usd_lost": 0.0, "claude_s": 600, "duration_s": 3600, "wait_s": None,
            "limit_cuts": 0, "repetition": None, "window": {"used": None}}


def test_comparison_by_scope_keeps_the_old_numbers():
    runs = [fake_summary("sm02", "single", smells=90), fake_summary("sm03", "single", smells=80),
            fake_summary("sm05", "single", smells=95, outcome="failed"),
            fake_summary("mm01", "multiagent", status="stopped", valid=None, outcome=None, usd=46.0),
            fake_summary("mm03", "multiagent", smells=99, usd=33.0),
            fake_summary("pilot-sm01b", "single", code="pilot", group="pilot", smells=110, outcome="no_improvement")]
    selection = {"used": ["sm02", "sm03", "sm05", "mm03"], "analysis_runs": {"single": "sm02", "multiagent": "mm03"},
                 "left_out": []}
    view = dashboard.compare_view(runs, selection, "analysis")
    assert view["n"] == 4 and {x[0] for x in view["left_out"]} == {"mm01", "pilot-sm01b"}
    single, multi = view["compare"]["single"], view["compare"]["multiagent"]
    old = dashboard.compare_approaches([r for r in runs if r["run_id"] in selection["used"]])
    for approach in dashboard.APPROACHES:      # today's keys and values are still there, unchanged (M17)
        assert {k: view["compare"][approach][k] for k in old[approach]} == old[approach]
    assert single["analysis"]["run_id"] == "sm02" and single["analysis"]["improvement_pct"]["smell_count"] == 10.0
    assert single["range"]["smell_count"] == {"min": 5.0, "max": 20.0, "n": 3}             # the failed sm05 is in the range
    assert multi["effort"]["spent_full_code_usd"] == 79.0 and multi["effort"]["runs_full_code"] == 2   # stopped mm01 too
    assert multi["effort"]["cost_per_success_usd"] == 79.0
    assert dashboard.compare_view(runs, selection, "pilot_code")["n"] == 1
    assert dashboard.compare_view(runs, selection, "real")["n"] == 5 and dashboard.compare_view(runs, selection, "?")["scope"] == "analysis"


def test_analyzer_defaults_to_the_code_the_runs_used(tmp_path):
    root = tmp_path / "experiments"
    write_module_run(root, baseline="results/baseline/final/v0-ai-baseline-ct")
    view = dashboard.analyzer_view(root, None)
    assert view["selected"] == "results/baseline/final/v0-ai-baseline-ct" and view["runs_from_here"] == ["mm09"]
    chosen = next(b for b in view["baselines"] if b["id"] == view["selected"])
    assert chosen["characterization"] == {"feedback": 30, "heldout": 28}               # 905 / 795 with the 58
    assert any(b["trial"] for b in view["baselines"])                                  # trial baselines selectable
    types = {t["id"]: t["status"] for t in view["smell_types"]}
    assert len(types) == 23 and types["S06"] == "metric" and types["S01"] == "counted" and types["S04"] == "not_measured"
    assert view["order"] == [9, 14, 10, 17, 23] and view["smells_total"] == len(view["smells"])   # nothing cut
    assert dashboard.Dashboard.doc(view["files"][0]["path"]) is not None                # its files can be opened


def write_record(root: Path, approach: str, run_id: str, **fields) -> None:
    folder = root / approach / run_id
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps({"approach": approach, "run_id": run_id, "status": "finished",
                                                 "start_ref": "v0-ai-baseline", **fields}))


def test_role_in_the_analysis_and_relations(tmp_path):
    root = tmp_path / "experiments"
    runs = [("single", "sm01", "1", "false", "modules", "2026-12-01"), ("single", "sm01b", "1", "true", "modules",
            "2026-12-02"), ("single", "sm02", "1", "true", "modules", "2026-12-03"),
            ("single", "sm03", "2", "true", "modules", "2026-12-04"), ("multiagent", "m01c", "", "true", "", "2026-11-24")]
    for approach, rid, rep, valid, mode, started in runs:
        write_record(root, approach, rid, mode=mode, valid=valid == "true", repetition=rep, started_at=started)
    write_record(root, "multiagent", "mm01", status="running", mode="modules")
    write_record(root, "multiagent", "mm03", mode="modules", valid=True, repetition="1", started_at="2026-12-06")
    (root / "runs.csv").write_text("run_id,approach,repetition,start_ref,valid,modules,started_at\n" + "".join(
        f"{rid},{a},{rep},v0-ai-baseline,{valid},,{started}\n" for a, rid, rep, valid, _, started in runs)
        + "mm03,multiagent,1,v0-ai-baseline,true,,2026-12-06\n")
    write_record(root / "pilot", "single", "pilot-sm01b", start_ref="ce03f54", mode="modules", valid=True)
    (root / "pilot" / "runs.csv").write_text("run_id,approach,start_ref,valid\npilot-sm01b,single,ce03f54,true\n")
    (root / dashboard.RELATIONS_FILE).write_text(
        "run_id,approach,redo_of,record,note,source\nmm02,multiagent,mm01,placeholder,invalid before any module,ADR 005\n"
        "mm03,multiagent,mm02,,,ADR 005\nm01c,multiagent,m01b,,trial on the final code,ADR 006 K6\n")
    board = dashboard.Dashboard(root, tmp_path / ".run.lock")
    data = board.runs("all")
    role = {s["run_id"]: (s["role"]["kind"], s["role"]["reason"]) for s in data["runs"]}
    assert role == {"sm02": ("analysis", ""), "sm03": ("range", ""), "mm03": ("analysis", ""),
                    "sm01": ("left_out", "not valid"), "sm01b": ("left_out", dashboard.STATS.NOT_MAIN_RUNS["sm01b"]),
                    "m01c": ("left_out", "not a modules run"), "pilot-sm01b": ("left_out", "starts from ce03f54"),
                    "mm01": ("no_row", "no row in runs.csv (status stopped)")}
    assert data["selection"]["analysis_runs"] == {"single": "sm02", "multiagent": "mm03"}
    used, left_out = dashboard.STATS.select(dashboard.STATS.read_rows([root / "runs.csv"]), dashboard.REPO,
                                            "v0-ai-baseline", "modules", set(), set())
    assert data["selection"]["used"] == [r["run_id"] for r in used]                 # the same rule as stats.py
    assert [rid for rid, _ in left_out] == [rid for rid, _ in data["selection"]["left_out"]][:len(left_out)]
    links = {s["run_id"]: s["relations"] for s in data["runs"]}
    assert links["sm01b"]["redo_of"] == "sm01" and links["sm01"]["redone_as"] == ["sm01b"]    # letter suffix
    assert links["m01c"] == {"redo_of": "m01b", "redone_as": [], "note": "trial on the final code",
                             "source": "ADR 006 K6"}                                # given, though m01b has no folder
    assert links["mm01"]["redone_as"] == ["mm02"] and links["mm03"]["redo_of"] == "mm02"
    [held] = data["placeholders"]
    assert (held["run_id"], held["placeholder"], held["relations"]["redone_as"]) == ("mm02", True, ["mm03"])
    assert board.runs("pilot")["placeholders"] == []
    assert board.run("single/sm02")["role"]["label"] == "Run of the analysis" and not board.run("single/sm02")[
        "placeholder"]


def test_compare_counts_only_finished_runs(tmp_path, monkeypatch):
    root = make_runs(tmp_path, monkeypatch)
    board = dashboard.Dashboard(root, tmp_path / ".run.lock")
    data = board.runs("real")
    single, iterative = data["compare"]["single"], data["compare"]["iterative"]
    assert (single["runs"], single["valid"], single["success"]) == (2, 2, 1)
    assert single["outcomes"]["failed"] == 1 and iterative["runs"] == 1
    assert data["compare"]["multiagent"]["runs"] == 0 and data["lock"] is None
    assert len(board.runs("pilot")["runs"]) == 1 and len(board.runs("all")["runs"]) == 4


def test_http_server_is_read_only_json(tmp_path, monkeypatch):
    root = make_runs(tmp_path, monkeypatch)
    (tmp_path / ".run.lock").write_text("who=x\nwhat=run_single.py s09\nstart=2026-11-21T13:00:00Z\npid=1\n")
    before = sorted((p.as_posix(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file())
    server = dashboard.ThreadingHTTPServer(("127.0.0.1", 0), dashboard.handler_for(
        dashboard.Dashboard(root, tmp_path / ".run.lock")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        page = urllib.request.urlopen(base + "/").read().decode("utf-8")
        assert "Refactoring Experiments" in page and "Multi-Agent" in page
        runs = json.loads(urllib.request.urlopen(base + "/api/runs").read())
        assert runs["lock"]["what"] == "run_single.py s09" and len(runs["runs"]) == 4
        one = json.loads(urllib.request.urlopen(base + "/api/run?key=single/s02").read())
        assert one["outcome"] == "failed"
        try:
            urllib.request.urlopen(base + "/api/run?key=../../etc")
            raise AssertionError("unknown key must be 404")
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
    finally:
        server.shutdown()
        server.server_close()
    after = sorted((p.as_posix(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file())
    assert before == after                                                   # nothing was written


def test_tests_view_lists_every_case_with_its_story(tmp_path, monkeypatch):
    # the instructor asked to see which test passed or failed and why, inside the dashboard (2026-11-23)
    root = make_runs(tmp_path, monkeypatch)
    cases = tmp_path / "cases"
    cases.mkdir()
    (cases / "a.md").write_text("# Test cases: module 1 (Area A)\n\n| ID | Requirement | Type | Input | Expected | Set |\n"
                                "| --- | --- | --- | --- | --- | --- |\n"
                                "| T-A-01-b | LIB-A-01 | Error | `GET /x` | `404` | held-out |\n")
    folder = root / "single" / "s02"
    record = json.loads((folder / "run.json").read_text())
    final = dashboard.rel_folder(record["final"]["best"]["folder"])
    (folder / final / "tests" / "heldout.junit.xml").write_text(
        '<testsuite><testcase name="test_t_a_01_b"><failure message="assert 500 == 404">trace</failure></testcase>'
        '<testcase name="test_t_a_01_a"/></testsuite>')
    view = dashboard.tests_view(folder, None, cases)
    assert view["selected"] == final and view["start_known"] and view["messages_here"]
    broke = view["cases"][0]                                   # problems first
    assert broke["case"] == "T-A-01-b" and broke["status"] == "regression" and broke["start"] == "passed"
    assert broke["expected"] == "`404`" and broke["area"] == "module 1 (Area A)" and "assert 500 == 404" in broke["message"]
    assert view["counts"]["heldout"]["regression"] == 1 and all(c["status"] == "passed" for c in view["cases"][1:])
    assert "Final check" in view["measurements"][0]["label"]
    assert dashboard.tests_view(folder, "../../..", cases)["selected"] == final     # unknown folder: the default


def test_iterative_measurements_and_paths(tmp_path, monkeypatch):
    root = make_runs(tmp_path, monkeypatch)
    record = json.loads((root / "iterative" / "i01" / "run.json").read_text())
    labels = [m["label"] for m in dashboard.measurements(record)]
    assert labels[0].startswith("Final check of round 2 (best result") and "Round 1: feedback tests" in labels
    view = dashboard.tests_view(root / "iterative" / "i01", "rounds/r1")
    assert [c["case"] for c in view["cases"] if c["status"] == "regression"] == ["T-A-02-a"]
    assert dashboard.rel_folder("final\\r1") == "final/r1"
    assert dashboard.repo_path("C:/Users/x/repo/results/baseline/trial/b") == dashboard.REPO / "results/baseline/trial/b"
    assert dashboard.repo_path("results/a") == dashboard.REPO / "results/a"


def test_tests_endpoint(tmp_path, monkeypatch):
    root = make_runs(tmp_path, monkeypatch)
    server = dashboard.ThreadingHTTPServer(("127.0.0.1", 0), dashboard.handler_for(
        dashboard.Dashboard(root, tmp_path / ".run.lock", tmp_path / "no-cases")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        data = json.loads(urllib.request.urlopen(base + "/api/tests?key=single/s02").read())
        assert data["counts"]["heldout"]["regression"] == 1
        page = urllib.request.urlopen(base + "/").read().decode("utf-8")
        assert "Guide" in page and "When is a refactoring successful?" in page and "metricChart" in page
        assert "What is refactoring?" in page and "What the refactoring changed" in page
    finally:
        server.shutdown()
        server.server_close()


def test_test_code_and_log_fallback(tmp_path):
    # clicking a test shows its code (from the repository) and, without a JUnit report, the pytest log section
    tests = tmp_path / "dataset" / "lms" / "tests"
    (tests / "heldout").mkdir(parents=True)
    (tests / "heldout" / "test_a.py").write_text('import pytest\n\n\n@pytest.mark.x\ndef test_t_a_01_b(client):\n'
                                                 '    """T-A-01-b"""\n    assert client.get("/x").status_code == 404\n')
    code = dashboard.test_source("T-A-01-b", "heldout", tests)
    assert code["line"] == 4 and code["code"].startswith("@pytest.mark.x") and "status_code == 404" in code["code"]
    assert dashboard.test_source("T-A-01-b", "../x", tests) is None and dashboard.test_source("x", "heldout", tests) is None
    log = tmp_path / "out"
    log.mkdir()
    (log / "heldout.log").write_text("F\n=== FAILURES ===\n____ test_t_a_01_b ____\n>   assert 500 == 404\nE   boom\n"
                                     "=== short test summary info ===\n")
    assert "E   boom" in dashboard.log_messages(log)["T-A-01-b"]
    real = dashboard.test_source("T-INV-20-a", "heldout")
    assert real["file"] == "dataset/lms/tests/heldout/test_inventory.py" and "def test_t_inv_20_a" in real["code"]


def test_changes_of_a_run(tmp_path, monkeypatch):
    # "what changed" for readers who are not programmers: files, lines, functions and smells from compare.json
    root = make_runs(tmp_path, monkeypatch)
    folder = root / "single" / "s01"
    record = json.loads((folder / "run.json").read_text())
    target = folder / dashboard.rel_folder(record["final"]["best"]["folder"]) / "compare" / "compare.json"
    data = json.loads(target.read_text()) if target.is_file() else {}
    data.update({"change_size": {"files_changed": 3, "lines_added": 10, "lines_removed": 20},
                 "inventory": {"added": ["function fee"], "removed": ["function old_fee", "class X"]},
                 "smell_counts": {"S01": {"before": 2, "after": 1}}, "sloc": {"before": 100, "after": 90}})
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data))
    ch = dashboard.detail("single/s01", folder)["changes"]
    assert ch["kept"] and ch["size"]["files_changed"] == 3 and (ch["added"], ch["removed"]) == (1, 2)
    assert ch["smells"]["S01"] == {"before": 2, "after": 1} and ch["sloc"]["after"] == 90


def test_analyzer_page_reads_the_starting_code(tmp_path, monkeypatch):
    # "Code Quality Analyzer": what was measured in the starting code (size, metrics, smells, modules, tests, tools)
    root = make_runs(tmp_path, monkeypatch)
    base = json.loads((root / "single" / "s01" / "run.json").read_text())["baseline"]
    folder = dashboard.repo_path(base)
    (folder / "smells.csv").write_text("s_id,rule,path,unit,line,module_name,counted\nS01,50 lines,a/b.py,f,3,Core,1\n"
                                       "S01,46 lines,a/c.py,g,9,Core,0\n")
    (folder / "modules.csv").write_text("module_no,module_name,level,status,sloc,smells,smells_per_ksloc\n"
                                        "1,Core,simple,generated,100,1,10\n2,Later,simple,not generated,0,0,0\n")
    view = dashboard.analyzer_view(root, str(folder))
    assert view["selected"] == str(folder) and view["smells_total"] == 1 and view["smells"][0]["path"] == "a/b.py"
    assert [m["module_name"] for m in view["modules"]] == ["Core"]
    assert view["tests"]["feedback"]["passed"] == view["tests"]["feedback"]["total"] and view["failing"] == []
    assert any(b["id"] == str(folder) for b in view["baselines"])


def test_growth_from_pilot_to_full_code():
    # the repository holds both starting codes: the pilot (ce03f54) and the full code (v0-ai-baseline)
    view = dashboard.analyzer_view(dashboard.REPO / "results" / "experiments", None)
    g = view["growth"]
    assert g["pilot"]["sloc"] < g["full"]["sloc"] and g["pilot"]["modules"] < g["full"]["modules"]
    assert set(g["full"]["primary"]) >= {"mean_cc", "smell_count"}
    assert dashboard.growth([]) is None


def test_pipeline_graph_page(tmp_path):
    # the interactive graph of the whole process (experiments/pipeline-graph.html) at /graph, and the Pipeline page
    root = tmp_path / "experiments"
    write_module_run(root)
    server = dashboard.ThreadingHTTPServer(("127.0.0.1", 0), dashboard.handler_for(
        dashboard.Dashboard(root, tmp_path / ".run.lock")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        graph = urllib.request.urlopen(base + "/graph").read().decode("utf-8")
        assert "Refactoring AI-generated code" in graph and "Multi-Agent" in graph
        page = urllib.request.urlopen(base + "/").read().decode("utf-8")
        assert '"pipeline"' in page and 'src="/graph"' in page
    finally:
        server.shutdown()
        server.server_close()
