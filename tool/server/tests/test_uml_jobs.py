"""UML'den kod jobs of the service (docs/tool-api.md 2.3, #291): the fake runner and Fatima's engine as a child
process (stood in for by fake_umlgen.py)."""
import json
import os
import sys
import time
from pathlib import Path

import pytest

os.environ["TOOL_FAKE_STEP_S"] = "0.02"
HERE = Path(__file__).resolve().parent
DIAGRAM = (HERE.parents[1] / "umlgen" / "samples" / "library.mmd").read_text(encoding="utf-8")
SMALL = "classDiagram\n  class Book {\n    +str isbn\n    +str title\n    +checkout() None\n  }\n"


@pytest.fixture
def service(tmp_path, monkeypatch):
    from tool.server import app as service

    monkeypatch.setattr(service, "DATA", tmp_path)
    return service


@pytest.fixture
def client(service):
    from fastapi.testclient import TestClient

    with TestClient(service.app) as test_client:
        yield test_client


@pytest.fixture
def real(service, monkeypatch):
    """The real runner with the stand-in engine and Docker said to be running."""
    from tool.server import uml_jobs

    monkeypatch.setattr(service, "ENGINE", "real")
    monkeypatch.setattr(service, "docker_running", lambda fresh=False: True)
    monkeypatch.setattr(uml_jobs, "GENERATOR", HERE / "fake_umlgen.py")
    return uml_jobs


def wait(client, job_id, until=("done", "failed", "cancelled", "waiting_quota"), seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        job = client.get(f"/api/uml-jobs/{job_id}").json()
        if job["status"] in until:
            return job
        time.sleep(0.05)
    raise AssertionError(f"{job_id} did not reach {until}")


def events(tmp_path, job_id):
    return [json.loads(line) for line in (tmp_path / "uml" / job_id / "events.jsonl").read_text().splitlines()]


def test_a_diagram_becomes_a_module_with_its_conformance(client, tmp_path):
    response = client.post("/api/uml-jobs", json={"uml": DIAGRAM, "model": "haiku"})
    assert response.status_code == 202
    job = response.json()
    assert job["status"] == "queued" and job["job_id"].startswith("uml_") and job["format"] == "mermaid"
    assert job["filename"] == "book.py" and [c["name"] for c in job["diagram"]["classes"]][:2] == ["Book", "Member"]
    job = wait(client, job["job_id"])
    assert job["status"] == "done" and job["attempt"] == 1 and job["error"] is None
    assert job["generated"]["filename"] == "book.py" and "class Student(Member):" in job["generated"]["code"]
    compile(job["generated"]["code"], "book.py", "exec")
    assert {c["name"] for c in job["architecture"]["classes"]} == {"Book", "Member", "Student", "Loan", "Library"}
    conformance = job["conformance"]   # İlay's score (tool/analyzer/uml.py), the same as the screen shows
    assert conformance["expected"] > 0 and 0 < conformance["score"] <= 100
    assert "Parametreler" in [p["name"] for p in conformance["parts"]]
    names = [e["event"] for e in events(tmp_path, job["job_id"])]
    assert names == ["status", "status", "step", "step", "job_done"]


def test_a_diagram_without_classes_is_refused(client):
    response = client.post("/api/uml-jobs", json={"uml": "sequenceDiagram\n  A->>B: hi\n"})
    assert response.status_code == 400 and response.json()["error"]["code"] == "no_classes"
    response = client.post("/api/uml-jobs", json={"uml": "x" * 50_001})
    assert response.status_code == 413
    response = client.post("/api/uml-jobs", json={"uml": SMALL, "filename": "my-lib.py"})
    assert response.status_code == 400 and response.json()["error"]["code"] == "bad_filename"
    assert client.get("/api/uml-jobs/uml_missing").status_code == 404


def test_the_events_stream_ends_with_job_done(client):
    job = client.post("/api/uml-jobs", json={"uml": SMALL, "filename": "shop.py"}).json()
    wait(client, job["job_id"])
    body = client.get(f"/api/uml-jobs/{job['job_id']}/events").text
    assert body.startswith("id: 1\nevent: status\n") and body.rstrip().endswith('"status": "done"}')


def test_the_real_engine_runs_as_a_child_process(real, client, tmp_path):
    job = client.post("/api/uml-jobs", json={"uml": SMALL, "model": "opus", "filename": "shop.py"}).json()
    job = wait(client, job["job_id"])
    assert job["status"] == "done" and job["attempt"] == 2 and job["cost"] == {"usd": 0.2}
    assert job["attempts"] == [{"score": 50}, {"score": 100}]
    # measured by the service: the engine's own count is replaced by İlay's score
    assert job["conformance"]["score"] == 100 and job["conformance"]["found"] == job["conformance"]["expected"]
    assert [c["name"] for c in job["architecture"]["classes"]] == ["Book"]
    args = json.loads((tmp_path / "uml" / job["job_id"] / "out" / "args.json").read_text())
    assert args[args.index("--model") + 1] == "opus" and args[args.index("--filename") + 1] == "shop.py"
    names = [e["event"] for e in events(tmp_path, job["job_id"])]
    assert names == ["status", "status", "step", "step", "job_done"]   # the engine's run_done is not passed on


def test_an_engine_failure_and_a_usage_limit(real, client, monkeypatch):
    monkeypatch.setenv("FAKE_UMLGEN", "failed")
    job = wait(client, client.post("/api/uml-jobs", json={"uml": SMALL}).json()["job_id"])
    assert job["status"] == "failed" and job["error"]["code"] == "no_valid_code" and job["conformance"] is None
    monkeypatch.setenv("FAKE_UMLGEN", "limit")
    job = wait(client, client.post("/api/uml-jobs", json={"uml": SMALL}).json()["job_id"])
    assert job["status"] == "waiting_quota" and job["resets_at"] == "2026-12-23T03:00:00+00:00"


def test_a_cancel_reaches_the_engine(real, client, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_UMLGEN", "wait")
    job_id = client.post("/api/uml-jobs", json={"uml": SMALL}).json()["job_id"]
    wait(client, job_id, until=("running",))
    end = time.time() + 10
    while time.time() < end and not (tmp_path / "uml" / job_id / "out" / "events.jsonl").is_file():
        time.sleep(0.05)
    assert client.post(f"/api/uml-jobs/{job_id}/cancel").json()["status"] == "cancelled"
    end = time.time() + 10
    while time.time() < end and not (tmp_path / "uml" / job_id / "out" / "result.json").is_file():
        time.sleep(0.05)
    assert (tmp_path / "uml" / job_id / "out" / "cancel").is_file()
    assert json.loads((tmp_path / "uml" / job_id / "out" / "result.json").read_text())["status"] == "cancelled"
    assert client.get(f"/api/uml-jobs/{job_id}").json()["status"] == "cancelled"
    assert client.post(f"/api/uml-jobs/{job_id}/cancel").status_code == 409


def test_without_docker_the_job_fails_at_once(real, service, client, monkeypatch):
    monkeypatch.setattr(service, "docker_running", lambda fresh=False: False)
    job = wait(client, client.post("/api/uml-jobs", json={"uml": SMALL}).json()["job_id"])
    assert job["status"] == "failed" and job["error"]["code"] == "docker_unavailable"


def test_a_job_cut_by_a_shutdown_is_failed_at_the_next_start(service, tmp_path):
    from fastapi.testclient import TestClient

    folder = tmp_path / "uml" / "uml_cut"
    folder.mkdir(parents=True)
    (folder / "job.json").write_text(json.dumps({"job_id": "uml_cut", "status": "running"}))
    with TestClient(service.app) as client:
        job = client.get("/api/uml-jobs/uml_cut").json()
    assert job["status"] == "failed" and job["error"]["code"] == "interrupted"
