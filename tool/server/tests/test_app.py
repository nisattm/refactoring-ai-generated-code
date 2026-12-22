"""Tests of the tool's service with the fake runner (docs/tool-api.md).

Run: docker run --rm -v "$PWD:/work" -w /work refactoring-env python -m pytest tool/server/tests -q -p no:cacheprovider
"""
import os
import time
from pathlib import Path

import pytest

os.environ["TOOL_FAKE_STEP_S"] = "0.02"


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from tool.server import app as service

    monkeypatch.setattr(service, "DATA", tmp_path)
    with TestClient(service.app) as test_client:
        yield test_client


def submit(client, code="def add(a, b):\n    return a + b\n", filename="calc.py"):
    response = client.post("/api/submissions", json={"code": code, "filename": filename})
    assert response.status_code == 201
    return response.json()


def wait(client, job_id, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("done", "failed", "cancelled"):
            return job
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish")


def test_health(client, tmp_path, monkeypatch):
    assert client.get("/api/health").json()["schema_version"] == 1
    token = tmp_path / "token.env"   # the engine's TOOL_ENV_FILE, wherever the service was started (15 December)
    monkeypatch.setenv("TOOL_ENV_FILE", str(token))
    assert client.get("/api/health").json()["token_file"] is False
    token.write_text("CLAUDE_CODE_OAUTH_TOKEN=x")
    assert client.get("/api/health").json()["token_file"] is True


def test_screens_are_served_at_the_root(client):
    page = Path(__file__).resolve().parents[2] / "ui" / "index.html"
    response = client.get("/")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    assert response.content == page.read_bytes()
    assert client.get("/app.js").status_code == 200 and client.get("/style.css").status_code == 200
    # asked again every time, so an update never mixes an old file with new ones
    assert all(client.get(f"/{name}").headers["cache-control"] == "no-cache" for name in ("", "app.js", "hunks.js"))
    assert client.get("/api/jobs/job_missing").json()["error"]["code"] == "job_not_found"  # /api still comes first


@pytest.mark.parametrize(("code", "filename", "problem"), [
    ("import numpy\n", "a.py", "unsupported_import"),
    ("def f(:\n", "a.py", "syntax_error"),
    ("   \n", "a.py", "empty"),
    ("x = 1\n", "a.txt", "not_python"),
    ("x = 1\n" * 1001, "a.py", "too_many_lines"),
])
def test_submission_problems(client, code, filename, problem):
    submission = submit(client, code, filename)
    assert not submission["supported"]
    assert submission["problems"][0]["code"] == problem


@pytest.mark.parametrize(("filename", "suggestion"), [
    ("car_rental_yeni 1.py", "car_rental_yeni_1.py"),
    ("my-module.py", "my_module.py"),
    ("1st.py", "_1st.py"),
    ("class.py", "class_.py"),
])
def test_a_file_name_that_cannot_be_imported_is_refused(client, filename, suggestion):
    # the module is named after the file: an unimportable name used to spend test generation and three attempts
    # for nothing (#289)
    submission = submit(client, "x = 1\n", filename)
    assert not submission["supported"] and submission["suggested_modules"] == []
    assert submission["problems"][0]["code"] == "bad_module_name"
    assert submission["problems"][0]["suggestion"] == suggestion
    job = client.post("/api/jobs", json={"submission_id": submission["submission_id"]})
    assert job.json()["error"]["code"] == "unsupported_submission"


@pytest.mark.parametrize("filename", ["car_rental_yeni_1.py", "kütüphane.py", "_private.py"])
def test_an_importable_file_name_is_accepted(client, filename):
    assert submit(client, "x = 1\n", filename)["supported"]


def test_submission_filename_is_a_name_only(client):
    assert submit(client, "x = 1\n", "../../evil.py")["filename"] == "evil.py"


def test_unknown_submission_and_job(client):
    assert client.get("/api/submissions/sub_missing").json()["error"]["code"] == "submission_not_found"
    assert client.get("/api/jobs/job_missing").status_code == 404


def test_quick_job_runs_and_streams(client):
    submission = submit(client)
    response = client.post("/api/jobs", json={"submission_id": submission["submission_id"]})
    assert response.status_code == 202
    job = wait(client, response.json()["job_id"])
    assert job["status"] == "done"
    assert [run["approach"] for run in job["runs"]] == ["single"]
    assert job["runs"][0]["modules"][0]["outcome"] == "accepted"
    events = client.get(f"/api/jobs/{job['job_id']}/events").text
    assert "event: step" in events and events.rstrip().endswith('"status": "done"}')


def test_compare_runs_three_approaches(client):
    submission = submit(client)
    job_id = client.post("/api/jobs", json={"submission_id": submission["submission_id"], "mode": "compare"}).json()["job_id"]
    assert [run["approach"] for run in wait(client, job_id)["runs"]] == ["single", "iterative", "multiagent"]


def test_same_request_comes_from_the_cache(client):
    submission = submit(client)
    first = client.post("/api/jobs", json={"submission_id": submission["submission_id"]}).json()
    wait(client, first["job_id"])
    again = submit(client)  # same code, new submission
    response = client.post("/api/jobs", json={"submission_id": again["submission_id"]})
    assert response.status_code == 200
    assert response.json()["cached"] and response.json()["status"] == "done"
    other_model = client.post("/api/jobs", json={"submission_id": again["submission_id"], "model": "haiku"})
    assert other_model.status_code == 202


def test_rejected_requests(client):
    bad = submit(client, "import numpy\n")
    assert client.post("/api/jobs", json={"submission_id": bad["submission_id"]}).json()["error"]["code"] == "unsupported_submission"
    good = submit(client)
    unknown = client.post("/api/jobs", json={"submission_id": good["submission_id"], "modules": ["nope"]})
    assert unknown.json()["error"]["code"] == "unknown_module"
    model = client.post("/api/jobs", json={"submission_id": good["submission_id"], "model": "gpt"})
    assert model.status_code == 400 and model.json()["error"]["code"] == "invalid_request"


def test_cancel(client):
    os.environ["TOOL_FAKE_STEP_S"] = "0.5"
    try:
        submission = submit(client)
        job_id = client.post("/api/jobs", json={"submission_id": submission["submission_id"]}).json()["job_id"]
        assert client.post(f"/api/jobs/{job_id}/cancel").json()["status"] == "cancelled"
        assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 409
    finally:
        os.environ["TOOL_FAKE_STEP_S"] = "0.02"


def test_quick_job_with_an_approach_the_engine_cannot_run(client, monkeypatch):
    from tool.server import app as service

    monkeypatch.setattr(service, "ENGINE", "real")
    monkeypatch.setattr(service.engine_runner, "AVAILABLE", ("single", "iterative"))
    submission = submit(client)
    response = client.post("/api/jobs", json={"submission_id": submission["submission_id"], "approach": "multiagent"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "approach_not_available"


def test_a_failed_approach_is_not_cached(client, monkeypatch):
    from tool.server import app as service

    def runner(job_id):
        service.update_job(job_id, runs=[{"approach": "single", "status": "failed", "modules": []}])

    monkeypatch.setattr(service, "RUNNER", runner)
    submission = submit(client)
    first = client.post("/api/jobs", json={"submission_id": submission["submission_id"]}).json()
    assert wait(client, first["job_id"])["status"] == "done"
    second = client.post("/api/jobs", json={"submission_id": submission["submission_id"]})
    assert second.status_code == 202 and not second.json()["cached"]


def test_a_module_that_did_not_run_is_not_cached(client, monkeypatch):
    from tool.server import app as service

    outcome = {"value": "failed"}

    def runner(job_id):
        service.update_job(job_id, runs=[{"approach": "single", "status": "done",
                                          "modules": [{"module": "main", "outcome": outcome["value"]}]}])

    monkeypatch.setattr(service, "RUNNER", runner)
    submission = submit(client)
    first = client.post("/api/jobs", json={"submission_id": submission["submission_id"]}).json()
    assert wait(client, first["job_id"])["status"] == "done"
    second = client.post("/api/jobs", json={"submission_id": submission["submission_id"]})
    assert second.status_code == 202 and not second.json()["cached"]
    wait(client, second.json()["job_id"])
    outcome["value"] = "unchanged"                       # left unchanged after its attempts: a result, kept
    third = client.post("/api/jobs", json={"submission_id": submission["submission_id"]}).json()
    assert wait(client, third["job_id"])["status"] == "done"
    fourth = client.post("/api/jobs", json={"submission_id": submission["submission_id"]})
    assert fourth.status_code == 200 and fourth.json()["cached"]


def test_a_job_stopped_by_the_quota_resumes_by_itself(client, monkeypatch):
    from tool.server import app as service

    calls = []

    def runner(job_id):
        calls.append(job_id)
        if len(calls) == 1:
            soon = (service.dt.datetime.now().astimezone() - service.dt.timedelta(seconds=60)).isoformat()
            service.update_job(job_id, status="waiting_quota", resets_at=soon)  # resume after about 0 s
        else:
            service.update_job(job_id, runs=[{"approach": "single", "status": "done", "modules": []}])

    monkeypatch.setattr(service, "RUNNER", runner)
    monkeypatch.setattr(service, "QUOTA_MARGIN_S", 0)
    submission = submit(client)
    job_id = client.post("/api/jobs", json={"submission_id": submission["submission_id"]}).json()["job_id"]
    assert wait(client, job_id)["status"] == "done"
    assert calls == [job_id, job_id]


def test_a_job_cut_by_a_shutdown_is_not_done(client, monkeypatch):
    from tool.server import app as service

    def runner(job_id):
        service.STOP.set()  # the service shuts down while the job runs

    monkeypatch.setattr(service, "RUNNER", runner)
    submission = submit(client)
    job_id = client.post("/api/jobs", json={"submission_id": submission["submission_id"]}).json()["job_id"]
    time.sleep(0.5)
    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "queued" and not job["runs"]
    assert not (service.DATA / "cache.json").exists()


def test_a_file_submission_gives_back_its_original_code(client):
    """The result screen offers the changes one by one from any tab (16 December): GET returns the file as sent."""
    code = "def f(x):\r\n    return x\r\n"
    created = client.post("/api/submissions", json={"code": code, "filename": "a.py"}).json()
    assert "original_code" not in created
    assert client.get(f"/api/submissions/{created['submission_id']}").json()["original_code"] == code
