"""Uploads of a .py file and of a .zip project (docs/tool-api.md, 2.1 and 3.1; tool/server/intake.py)."""
import io
import json
import os
import zipfile

import pytest

os.environ["TOOL_FAKE_STEP_S"] = "0.02"
pytest.importorskip("multipart")  # python-multipart; the service runs without it, but cannot read uploads


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from tool.server import app as service

    monkeypatch.setattr(service, "DATA", tmp_path)
    with TestClient(service.app) as test_client:
        yield test_client


def zipped(files: dict[str, str], extra: dict[str, bytes] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


def upload(client, name: str, data: bytes):
    return client.post("/api/submissions", files={"file": (name, data)})


CLINIC = {
    "clinic_project/clinic/__init__.py": "",
    "clinic_project/clinic/models.py": "class Patient:\n    pass\n",
    "clinic_project/clinic/billing.py": "from clinic.models import Patient\n\n\ndef bill(p: Patient) -> int:\n    return 1\n",
    "clinic_project/clinic/scheduling.py": "from . import models\nimport datetime\n\n\ndef book():\n" + "    x = 1\n" * 30,
    "clinic_project/clinic/reports.py": "import pandas\n",
    "clinic_project/tests/test_billing.py": "def test_x():\n    assert True\n",
    "clinic_project/README.md": "not python",
}


def test_a_py_file(client):
    response = upload(client, "calc.py", b"def add(a, b):\n    return a + b\n")
    assert response.status_code == 201
    body = response.json()
    assert body["kind"] == "file" and body["source"] == "file" and body["suggested_modules"] == ["calc"]


def test_a_zip_project(client, tmp_path):
    body = upload(client, "clinic.zip", zipped(CLINIC)).json()
    assert body["kind"] == "project" and body["supported"]
    modules = {m["name"]: m for m in body["modules"]}
    assert set(modules) == {"clinic.models", "clinic.billing", "clinic.scheduling", "clinic.reports"}
    assert modules["clinic.billing"]["imports"] == ["clinic.models"]
    assert modules["clinic.scheduling"]["imports"] == ["clinic.models"]  # a relative import
    assert not modules["clinic.reports"]["supported"]  # pandas
    assert modules["clinic.reports"]["problems"][0]["code"] == "unsupported_import"
    assert body["suggested_modules"][0] == "clinic.scheduling" and "clinic.reports" not in body["suggested_modules"]
    code = tmp_path / "submissions" / body["submission_id"] / "code"
    assert (code / "clinic" / "billing.py").is_file() and not (code / "README.md").exists()  # the project folder dropped


def test_a_zip_job_runs_the_selected_modules(client):
    body = upload(client, "clinic.zip", zipped(CLINIC)).json()
    job = client.post("/api/jobs", json={"submission_id": body["submission_id"], "modules": ["clinic.billing"]})
    assert job.status_code == 202 and job.json()["modules"] == ["clinic.billing"]
    refused = client.post("/api/jobs", json={"submission_id": body["submission_id"], "modules": ["clinic.reports"]})
    assert refused.json()["error"]["code"] == "unknown_module"


def test_a_zip_never_writes_outside_its_folder(client, tmp_path):
    body = upload(client, "evil.zip", zipped({"ok.py": "x = 1\n", "../../escape.py": "x = 2\n",
                                              "/abs.py": "x = 3\n"})).json()
    assert [m["name"] for m in body["modules"]] == ["ok"]
    assert not list(tmp_path.parent.glob("escape.py")) and not (tmp_path / "escape.py").exists()


@pytest.mark.parametrize(("data", "problem"), [
    (b"not a zip", "bad_zip"),
    (zipped({"README.md": "x"}), "empty"),
    (zipped({"a.py": "x = 1\n" * 10_001}), "too_many_lines"),
])
def test_zip_problems(client, data, problem):
    body = upload(client, "p.zip", data).json()
    assert not body["supported"] and body["problems"][0]["code"] == problem


def test_selected_modules_have_a_line_limit(client):
    body = upload(client, "big.zip", zipped({f"m{i}.py": "x = 1\n" * 900 for i in range(4)})).json()
    names = [m["name"] for m in body["modules"]]
    response = client.post("/api/jobs", json={"submission_id": body["submission_id"], "modules": names})
    assert response.status_code == 413 and response.json()["error"]["details"]["lines"] == 3600


def test_a_form_without_a_file(client):
    response = client.post("/api/submissions", data={"x": "1"})
    assert response.json()["error"]["code"] == "invalid_request"


def test_paste_still_works(client):
    response = client.post("/api/submissions", json={"code": "x = 1\n", "filename": "a.py"})
    assert response.status_code == 201 and response.json()["kind"] == "file"
    assert client.post("/api/submissions", json={"nope": 1}).json()["error"]["code"] == "invalid_request"
