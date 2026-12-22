"""Tests of the service with the engine runner (tool/server/engine_runner.py) and a fake engine script that writes
the engine's files (events.jsonl, run_result.json, the tests' summaries). No Docker, no Claude.

Run: docker run --rm -v "$PWD:/work" -w /work refactoring-env python -m pytest tool/server/tests -q -p no:cacheprovider
"""
import json
import sys
import time
from pathlib import Path

import pytest

FAKE = Path(__file__).resolve().parent / "fake_engine.py"
FAKE_GENERATE = Path(__file__).resolve().parent / "fake_generate.py"


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from tool.server import app as service
    from tool.server import engine_runner

    monkeypatch.setattr(service, "DATA", tmp_path)
    monkeypatch.setattr(service, "RUNNER", engine_runner.run)
    monkeypatch.setattr(engine_runner, "ENGINE", FAKE)
    monkeypatch.setattr(engine_runner, "POLL_S", 0.02)
    monkeypatch.setattr(service, "docker_running", lambda fresh=False: True)   # no Docker in the test container
    monkeypatch.setattr(engine_runner, "PREGENERATE", False)   # on in test_the_tests_start_on_the_evaluation_screen
    monkeypatch.setattr(engine_runner, "GENERATOR", [sys.executable, str(FAKE_GENERATE)])
    with TestClient(service.app) as test_client:
        yield test_client


def start(client, **body):
    sub = client.post("/api/submissions", json={"code": "def add(a, b):\n    return a + b\n", "filename": "calc.py"})
    response = client.post("/api/jobs", json={"submission_id": sub.json()["submission_id"], **body})
    assert response.status_code == 202
    return response.json()["job_id"]


def wait(client, job_id, until=("done", "failed", "cancelled", "waiting_quota"), seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in until:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not reach {until}")


def events(tmp_path, job_id):
    lines = (tmp_path / "jobs" / job_id / "events.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines]


def test_a_quick_job_runs_the_engine(client, tmp_path):
    job_id = start(client, approach="iterative", model="haiku")
    job = wait(client, job_id)
    assert job["status"] == "done"
    (run,) = job["runs"]
    assert run["approach"] == "iterative" and run["modules"] == [{"module": "calc", "outcome": "accepted"}]
    assert job["tests"]["calc"] == {"status": "done", "plan": "pynguin+claude", "kept": {"pynguin": 24, "claude": 9},
                                    "dropped": 2, "line_coverage": 91.0, "coverage_warning": False, "seconds": 98}
    args = json.loads((tmp_path / "jobs" / job_id / "runs" / "iterative" / "args.json").read_text())
    assert args[0].endswith("calc.py") and args[args.index("--model") + 1] == "haiku"
    assert args[args.index("--modules") + 1] == "calc" and "--tests" not in args
    names = [e["event"] for e in events(tmp_path, job_id)]
    # "tests ready" as soon as the module's summary is written, before the engine goes on (15 December)
    assert names == ["status", "status", "tests", "tests", "step", "module_done", "run_done", "job_done"]
    assert [e["status"] for e in events(tmp_path, job_id) if e["event"] == "tests"] == ["running", "done"]
    assert [e["id"] for e in events(tmp_path, job_id)] == list(range(1, len(names) + 1))   # the service's numbers
    step = next(e for e in events(tmp_path, job_id) if e["event"] == "step")
    assert step["approach"] == "iterative" and step["step"] == "refactor" and step["attempt"] == 1


def test_a_run_gets_its_architecture_and_comparison(client, tmp_path):
    """#291: the analyzer's architecture of the code after the run (3.4.1) and the before/after comparison (3.4.2),
    from the engine's two measurements; an evaluation without an architecture gets it from the code."""
    (run,) = wait(client, start(client))["runs"]
    assert [m["name"] for m in run["architecture"]["modules"]] == ["calc"]
    assert [f["name"] for f in run["architecture"]["functions"]] == ["add"]
    functions = run["comparison"]["functions"]
    assert functions["counts"]["improved"] == 1
    (change,) = functions["most_improved"]
    assert (change["unit"], change["before"]["cc"], change["after"]["cc"]) == ("work", 12, 4)
    assert run["comparison"]["smells"][0]["before"] == 3 and run["comparison"]["smells"][0]["after"] == 1
    assert run["comparison"]["architecture"] is not None


def test_a_run_without_measurements_keeps_its_result(tmp_path):
    from tool.server import engine_runner

    result = {"approach": "single", "status": "failed", "modules": []}
    assert engine_runner.with_structure(result, tmp_path) == result
    (tmp_path / "measure-before").mkdir()
    (tmp_path / "measure-before" / "evaluation.json").write_text("{not json")
    assert engine_runner.with_structure(result, tmp_path) == result


def test_compare_generates_the_tests_once(client, tmp_path):
    job = wait(client, start(client, mode="compare"))
    assert job["status"] == "done" and [r["approach"] for r in job["runs"]] == ["single", "iterative", "multiagent"]
    assert [r["status"] for r in job["runs"]] == ["done", "done", "done"]
    second = json.loads((tmp_path / "jobs" / job["job_id"] / "runs" / "iterative" / "args.json").read_text())
    assert second[second.index("--tests") + 1].endswith(str(Path("runs") / "single" / "tests"))
    assert "--findings" not in second
    third = json.loads((tmp_path / "jobs" / job["job_id"] / "runs" / "multiagent" / "args.json").read_text())
    assert third[third.index("--findings") + 1].endswith("submission.json")  # the evaluation's places


def test_a_later_job_on_the_same_code_reuses_the_tests(client, tmp_path):
    first = wait(client, start(client, approach="iterative"))
    (store,) = (tmp_path / "tests").iterdir()             # kept per code and engine version
    assert (store / "calc" / "summary.json").is_file()
    second = wait(client, start(client, approach="single"))   # another approach: not the result cache
    assert second["status"] == "done" and second["job_id"] != first["job_id"]
    args = json.loads((tmp_path / "jobs" / second["job_id"] / "runs" / "single" / "args.json").read_text())
    assert Path(args[args.index("--tests") + 1]) == store      # no generation
    assert not (tmp_path / "jobs" / second["job_id"] / "runs" / "single" / "tests").exists()
    assert second["tests"]["calc"]["status"] == "done" and second["tests"]["calc"]["kept"] == {"pynguin": 24, "claude": 9}
    tests_events = [e for e in events(tmp_path, second["job_id"]) if e["event"] == "tests"]
    assert [(e["status"], e.get("reused")) for e in tests_events] == [("done", True)]   # no "running"

    other = client.post("/api/submissions", json={"code": "def sub(a, b):\n    return a - b\n", "filename": "calc.py"})
    third = client.post("/api/jobs", json={"submission_id": other.json()["submission_id"], "approach": "single"})
    third = wait(client, third.json()["job_id"])
    args = json.loads((tmp_path / "jobs" / third["job_id"] / "runs" / "single" / "args.json").read_text())
    assert "--tests" not in args and len(list((tmp_path / "tests").iterdir())) == 2   # other code: generated


def test_the_tests_start_on_the_evaluation_screen(client, tmp_path, monkeypatch):
    from tool.server import engine_runner

    monkeypatch.setattr(engine_runner, "PREGENERATE", True)
    monkeypatch.setenv("FAKE_GENERATE_S", "1.0")
    job_id = start(client, approach="single")                 # the generation started with the submission
    (store,) = [p for p in (tmp_path / "tests").iterdir() if p.is_dir() and not p.name.endswith(".code")]
    job = wait(client, job_id)
    assert job["status"] == "done" and job["tests"]["calc"]["kept"] == {"pynguin": 30, "claude": 12}
    args = json.loads((tmp_path / "jobs" / job_id / "runs" / "single" / "args.json").read_text())
    assert Path(args[args.index("--tests") + 1]) == store and "--tests-wait" in args
    assert json.loads((tmp_path / "jobs" / job_id / "runs" / "single" / "waited.json").read_text())["seconds"] > 0.2
    generated = json.loads((store / "generate_args.json").read_text())
    assert generated[1:4] == ["calc", str(store), "30"] and generated[4:] == ["calc.py"]
    tests_events = [e for e in events(tmp_path, job_id) if e["event"] == "tests"]
    assert [e["status"] for e in tests_events] == ["running", "done"]

    again = wait(client, start(client, approach="iterative"))   # the same code again: ready, nothing started
    args = json.loads((tmp_path / "jobs" / again["job_id"] / "runs" / "iterative" / "args.json").read_text())
    assert Path(args[args.index("--tests") + 1]) == store and "--tests-wait" not in args


def test_an_early_generation_that_fails_does_not_stop_the_job(client, tmp_path, monkeypatch):
    from tool.server import engine_runner

    monkeypatch.setattr(engine_runner, "PREGENERATE", True)
    monkeypatch.setenv("FAKE_GENERATE", "fail")
    job = wait(client, start(client, approach="single"))
    assert job["status"] == "done" and job["tests"]["calc"]["status"] == "failed"   # refactored without tests
    waited = json.loads((tmp_path / "jobs" / job["job_id"] / "runs" / "single" / "waited.json").read_text())
    assert waited["seconds"] < 5                       # the runner wrote a failed summary; no 10 min wait


def test_without_docker_the_job_fails_at_once(client, tmp_path, monkeypatch):
    from tool.server import app as service

    monkeypatch.setattr(service, "docker_running", lambda fresh=False: False)
    job = wait(client, start(client, approach="single"))
    assert job["status"] == "failed" and job["error"]["code"] == "docker_unavailable"
    assert not (tmp_path / "jobs" / job["job_id"] / "runs").exists()       # the engine never started
    monkeypatch.setattr(service, "docker_running", lambda fresh=False: True)
    again = client.post("/api/jobs", json={"submission_id": job["submission_id"], "approach": "single"})
    assert again.status_code == 202 and not again.json()["cached"]           # the failure was not cached


def test_failed_tests_are_not_kept(tmp_path):
    from tool.server import engine_runner

    store = tmp_path / "tests" / "x"
    (tmp_path / "gen" / "calc").mkdir(parents=True)
    (tmp_path / "gen" / "calc" / "summary.json").write_text(json.dumps({"status": "failed", "plan": "none"}))
    engine_runner.keep_tests(tmp_path / "gen", store, ["calc"])
    assert not (store / "calc").exists() and not engine_runner.ready(store, ["calc"])
    assert not engine_runner.ready(None, ["calc"]) and not engine_runner.ready(store, [])


def test_tests_whose_claude_calls_failed_are_not_kept(tmp_path):
    """15 December: a usage limit refused every Claude call; the generation still ended "done" with Pynguin's tests
    only. Its own job uses them; they are not kept, and complete tests replace them."""
    from tool.server import engine_runner

    def generated(folder, error):
        (folder / "calc").mkdir(parents=True)
        (folder / "calc" / "summary.json").write_text(json.dumps({
            "status": "done", "plan": "pynguin+claude", "line_coverage": 29.4,
            "claude": {"calls": [{"batch": 1, "is_error": error, "timed_out": False}]}}))
        return folder

    store = tmp_path / "tests" / "x"
    engine_runner.keep_tests(generated(tmp_path / "limited", True), store, ["calc"])
    assert not (store / "calc").exists() and not engine_runner.ready(store, ["calc"])
    generated(store, True)                                    # e.g. an early generation that hit the limit
    assert not engine_runner.ready(store, ["calc"])
    engine_runner.keep_tests(generated(tmp_path / "full", False), store, ["calc"])
    assert engine_runner.ready(store, ["calc"])               # the complete tests replaced the limited ones


def test_compare_without_multiagent_in_the_engine(client, monkeypatch):
    from tool.server import engine_runner

    monkeypatch.setattr(engine_runner, "AVAILABLE", ("single", "iterative"))
    job = wait(client, start(client, mode="compare"))
    assert job["runs"][2]["status"] == "failed" and job["runs"][2]["errors"][0]["code"] == "not_available"


def test_a_usage_limit_waits_for_the_quota(client, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_ENGINE", "limit")
    job = wait(client, start(client))
    assert job["status"] == "waiting_quota" and job["resets_at"] == "2026-12-14T03:00:00+00:00"


def test_an_engine_failure_fails_the_job(client, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_ENGINE", "failed")
    job = wait(client, start(client))
    assert job["status"] == "failed" and job["error"]["code"] == "invalid_input"
    end = time.time() + 5          # the status is saved a moment before the last event is written
    while [e["event"] for e in events(tmp_path, job["job_id"])][-1] != "job_done":
        assert time.time() < end, events(tmp_path, job["job_id"])
        time.sleep(0.05)


def test_cancel_reaches_the_engine(client, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_ENGINE", "wait")
    job_id = start(client)
    end = time.time() + 10
    while not any(e["event"] == "step" for e in (events(tmp_path, job_id) if (tmp_path / "jobs" / job_id / "events.jsonl").exists() else [])):
        assert time.time() < end
        time.sleep(0.05)
    assert client.post(f"/api/jobs/{job_id}/cancel").json()["status"] == "cancelled"
    out = tmp_path / "jobs" / job_id / "runs" / "single"
    end = time.time() + 10
    while not (out / "run_result.json").exists():
        assert time.time() < end
        time.sleep(0.05)
    assert (out / "cancel").exists()
    time.sleep(0.3)
    assert client.get(f"/api/jobs/{job_id}").json()["status"] == "cancelled"


def test_a_failed_generation_is_not_shown_as_ready(tmp_path):
    import json

    from tool.server import engine_runner

    (tmp_path / "calc").mkdir()
    (tmp_path / "calc" / "summary.json").write_text(json.dumps({"status": "failed", "plan": "pynguin+claude"}))
    tests = engine_runner.tests_of(tmp_path, ["calc"])
    assert tests["calc"]["status"] == "failed" and tests["calc"]["coverage_warning"]


def test_a_job_cut_by_a_shutdown_runs_again_clean(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from tool.server import app as service
    from tool.server import engine_runner

    monkeypatch.setattr(service, "DATA", tmp_path)
    monkeypatch.setattr(service, "RUNNER", engine_runner.run)
    monkeypatch.setattr(engine_runner, "ENGINE", FAKE)
    monkeypatch.setattr(engine_runner, "POLL_S", 0.02)
    monkeypatch.setattr(service, "docker_running", lambda fresh=False: True)   # no Docker in the test container
    monkeypatch.setenv("FAKE_ENGINE", "wait")
    with TestClient(service.app) as client:
        job_id = start(client)
        end = time.time() + 10
        while not any(e["event"] == "step" for e in events(tmp_path, job_id)) and time.time() < end:
            time.sleep(0.05)
    # the service shut down while the engine ran: the job is queued again, the engine got a cancel file
    assert json.loads((tmp_path / "jobs" / job_id / "job.json").read_text())["status"] == "queued"
    assert (tmp_path / "jobs" / job_id / "runs" / "single" / "cancel").exists()
    monkeypatch.setenv("FAKE_ENGINE", "done")
    with TestClient(service.app) as client:
        job = wait(client, job_id)
    assert job["status"] == "done" and [run["status"] for run in job["runs"]] == ["done"]
    names = [e["event"] for e in events(tmp_path, job_id)]
    assert names.count("step") == 2  # once per start: the first start's events are not sent again
    assert names.count("module_done") == 1 and names[-1] == "job_done"


def test_compare_runs_the_other_approaches_side_by_side(client, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_ENGINE_SLEEP", "1.0")
    job = wait(client, start(client, mode="compare"))
    assert job["status"] == "done" and [r["approach"] for r in job["runs"]] == ["single", "iterative", "multiagent"]
    times = {a: json.loads((tmp_path / "jobs" / job["job_id"] / "runs" / a / "times.json").read_text())
             for a in ("single", "iterative", "multiagent")}
    assert times["iterative"]["start"] >= times["single"]["end"] - 0.1          # the tests come first
    assert times["multiagent"]["start"] < times["iterative"]["end"]              # the other two at the same time
    assert times["iterative"]["start"] < times["multiagent"]["end"]


def test_an_engine_that_runs_too_long_is_stopped(client, monkeypatch):
    from tool.server import engine_runner

    monkeypatch.setenv("FAKE_ENGINE", "hang")  # ignores the cancel file
    monkeypatch.setattr(engine_runner, "TIMEOUT_S", 0.5)
    monkeypatch.setattr(engine_runner, "KILL_AFTER_S", 0.5)
    job = wait(client, start(client))
    assert job["status"] == "failed" and job["error"]["code"] == "timeout"


def test_health_tells_what_can_run(client):
    health = client.get("/api/health").json()
    assert health["approaches"] == ["single", "iterative", "multiagent"]
    assert health["quota"]["state"] == "ok" and health["max_jobs"] >= 1
    assert isinstance(health["docker"], bool)


def test_the_whole_project_after_a_run_downloads_as_a_zip(client):
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("shop/__init__.py", "")
        archive.writestr("shop/prices.py", "def total(xs):\n    return sum(xs)\n")
        archive.writestr("shop/report.py", "from shop.prices import total\n\ndef show(xs):\n    return str(total(xs))\n")
    sub = client.post("/api/submissions", files={"file": ("shop.zip", buffer.getvalue())}).json()
    assert sub["supported"], sub
    body = {"submission_id": sub["submission_id"], "approach": "single", "modules": sub["suggested_modules"]}
    job = wait(client, client.post("/api/jobs", json=body).json()["job_id"])
    assert job["status"] == "done"

    response = client.get(f"/api/jobs/{job['job_id']}/runs/single/code.zip")
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    assert 'filename="shop-single-refactored.zip"' in response.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = sorted(archive.namelist())
        assert names == ["shop/__init__.py", "shop/prices.py", "shop/report.py"]
        assert archive.read("shop/prices.py").decode().endswith("# refactored\n")   # the run's code, not the input

    again = client.post("/api/jobs", json=body)      # from the cache: the zip of the job it shows
    assert again.status_code == 200 and again.json()["cached"]
    cached = client.get(f"/api/jobs/{again.json()['job_id']}/runs/single/code.zip")
    assert cached.status_code == 200 and cached.content == response.content

    assert client.get(f"/api/jobs/{job['job_id']}/runs/iterative/code.zip").status_code == 404   # not in the job
    assert client.get(f"/api/jobs/{job['job_id']}/runs/..%2F..%2Fx/code.zip").status_code == 404
    assert client.get("/api/jobs/job_nope/runs/single/code.zip").status_code == 404
