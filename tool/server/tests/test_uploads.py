"""Uploads of a .py file and of a .zip project (docs/tool-api.md, 2.1 and 3.1; tool/server/intake.py)."""
import io
import os
import zipfile

import pytest

os.environ["TOOL_FAKE_STEP_S"] = "0.02"
pytest.importorskip("python_multipart")  # python-multipart; the service runs without it, but cannot read uploads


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


def test_a_zip_gives_back_its_modules_code(client, tmp_path):
    """#290: the modules as they were sent, so the result screen offers a project's changes one by one."""
    body = upload(client, "clinic.zip", zipped(CLINIC)).json()
    assert "original_modules" not in body   # only when asked for the submission, not in every answer
    stored = client.get(f"/api/submissions/{body['submission_id']}").json()
    code = stored["original_modules"]
    assert set(code) == {"clinic.models", "clinic.billing", "clinic.scheduling", "clinic.reports"}
    assert code["clinic.billing"] == CLINIC["clinic_project/clinic/billing.py"]
    assert "original_code" not in stored
    (tmp_path / "submissions" / body["submission_id"] / "code" / "clinic" / "models.py").unlink()
    assert "clinic.models" not in client.get(f"/api/submissions/{body['submission_id']}").json()["original_modules"]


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


# ------------------------------------------------------------------ review of #263 (Nisa)

def corrupt(data: bytes, entry: str, flip_at: int = 0, set_flag: int = 0) -> bytes:
    """Break one entry of a zip: flip a byte of its data, or set a bit in its flags."""
    raw = bytearray(data)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo(entry)
    header = info.header_offset
    name_len, extra_len = int.from_bytes(raw[header + 26:header + 28], "little"), int.from_bytes(raw[header + 28:header + 30], "little")
    start = header + 30 + name_len + extra_len
    if set_flag:
        raw[header + 6] |= set_flag
        central = raw.rfind(b"PK\x01\x02")
        raw[central + 8] |= set_flag
    else:
        raw[start + flip_at] ^= 0xFF
    return bytes(raw)


@pytest.mark.parametrize("kind", ["crc", "deflate", "encrypted"])
def test_a_broken_zip_is_bad_zip_not_500(client, tmp_path, kind):
    plain = zipped({"a.py": "x = 1\n" * 50})
    if kind == "crc":
        data = corrupt(plain, "a.py")
    elif kind == "encrypted":
        data = corrupt(plain, "a.py", set_flag=0x1)
    else:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("a.py", "x = 1\n" * 500)
        data = corrupt(buffer.getvalue(), "a.py", flip_at=3)
    response = upload(client, "p.zip", data)
    assert response.status_code == 201
    body = response.json()
    assert not body["supported"] and body["problems"][0]["code"] == "bad_zip"
    assert not any((tmp_path / "submissions" / body["submission_id"] / "code").iterdir())  # nothing half-written


@pytest.mark.parametrize("name", ["a/Z:/x.py", "C:x.py", "trail./t.py", "trail /t.py", "CON.py", "a/nul.py"])
def test_paths_that_change_meaning_on_windows_are_skipped(client, name):
    body = upload(client, "p.zip", zipped({"ok.py": "x = 1\n", name: "x = 2\n"})).json()
    assert [m["name"] for m in body["modules"]] == ["ok"]


def test_crlf_is_kept_as_it_came(client, tmp_path):
    body = upload(client, "crlf.py", b"def f():\r\n    return 1\r\n").json()
    stored = (tmp_path / "submissions" / body["submission_id"] / "crlf.py").read_bytes()
    assert stored == b"def f():\r\n    return 1\r\n"


def test_suggested_modules_fit_the_limit(client):
    sizes = [900, 950, 1000, 1050]  # 1.050 is over the limit of a module; the other three together are 2.850
    body = upload(client, "big.zip", zipped({f"m{i}.py": "x = 1\n" * n for i, n in enumerate(sizes)})).json()
    assert body["suggested_modules"] == ["m2", "m1", "m0"]
    job = client.post("/api/jobs", json={"submission_id": body["submission_id"]})
    assert job.status_code == 202


def test_a_bom_in_a_zip(client):
    body = upload(client, "bom.zip", zipped({}, {"a.py": b"\xef\xbb\xbfx = 1\n"})).json()
    assert body["supported"] and body["modules"][0]["supported"]


def test_names_that_differ_only_in_case(client):
    body = upload(client, "p.zip", zipped({"A.py": "x = 1\n", "a.py": "x = 2\n"})).json()
    assert not body["supported"] and body["problems"][0]["code"] == "duplicate_name"


def test_names_that_cannot_be_imported(client):
    body = upload(client, "p.zip", zipped({"my-pkg/a.py": "x = 1\n", "1st.py": "x = 1\n", "ok.py": "x = 1\n"})).json()
    modules = {m["name"]: m for m in body["modules"]}
    assert modules["ok"]["supported"]
    assert modules["1st"]["problems"][0]["code"] == "bad_module_name"
    assert modules["my-pkg.a"]["problems"][0]["code"] == "bad_module_name"


def test_own_modules_in_a_src_layout_are_not_outside_imports(client):
    body = upload(client, "p.zip", zipped({
        "proj/src/pkg/__init__.py": "", "proj/src/pkg/a.py": "from pkg import b\n", "proj/src/pkg/b.py": "x = 1\n",
        "proj/app/main.py": "import helpers\n", "proj/app/helpers.py": "x = 1\n"})).json()
    assert all(m["supported"] for m in body["modules"]), body["modules"]


def test_a_py_file_that_is_not_utf8(client):
    response = upload(client, "latin.py", "x = 'ç'\n".encode("latin-1"))
    assert response.status_code == 201 and response.json()["problems"][0]["code"] == "not_text"


def test_upper_case_extension_and_odd_names(client):
    assert upload(client, "UP.PY", b"x = 1\n").json()["supported"]
    assert client.post("/api/submissions", json={"code": "x = 1\n", "filename": ".."}).json()["filename"] == "main.py"


def test_two_files_give_the_error_format(client):
    response = client.post("/api/submissions", files=[("file", ("a.py", b"x=1\n")), ("file", ("b.py", b"x=2\n"))])
    assert response.status_code == 400 and response.json()["error"]["code"] == "invalid_request"


def test_a_replace_blocked_for_a_moment_is_tried_again(client, monkeypatch):
    from tool.server import app as service

    real, calls = service.os.replace, []

    def blocked_twice(source, target):
        calls.append(target)
        if len(calls) <= 2:
            raise PermissionError(5, "Access is denied")  # as on Windows while job.json is read
        return real(source, target)

    monkeypatch.setattr(service.os, "replace", blocked_twice)
    assert client.post("/api/submissions", json={"code": "x = 1\n"}).status_code == 201
    assert len(calls) == 3


# ------------------------------------------------------------------ recheck of #263 (Nisa)

def test_a_module_over_1000_lines_cannot_be_selected(client):
    body = upload(client, "p.zip", zipped({"big.py": "x = 1\n" * 1500, "ok.py": "x = 1\n" * 10})).json()
    modules = {m["name"]: m for m in body["modules"]}
    assert not modules["big"]["supported"] and modules["big"]["problems"][0]["code"] == "too_many_lines"
    assert body["suggested_modules"] == ["ok"]
    refused = client.post("/api/jobs", json={"submission_id": body["submission_id"], "modules": ["big"]})
    assert refused.json()["error"]["code"] == "unknown_module"


@pytest.mark.parametrize("bad", ["a<b.py", "a>b.py", 'a"b.py', "a|b.py", "a?.py", "a*.py", "a\x01b.py"])
def test_names_windows_refuses_are_skipped_not_fatal(client, bad):
    body = upload(client, "p.zip", zipped({"ok.py": "x = 1\n", bad: "x = 2\n"})).json()
    assert body["supported"] and [m["name"] for m in body["modules"]] == ["ok"]


@pytest.mark.parametrize("bad", ["a?.py", "a<b.py", "a|b.py"])
def test_such_names_in_a_paste_or_upload_become_main_py(client, bad):
    assert client.post("/api/submissions", json={"code": "x = 1\n", "filename": bad}).json()["filename"] == "main.py"
    assert upload(client, bad, b"x = 1\n").json()["filename"] == "main.py"


def test_an_evaluation_that_breaks_does_not_break_the_submission(client, monkeypatch):
    from tool.server import app as service

    def broken(*_args, **_kwargs):
        raise KeyError("module")  # e.g. an unexpected result of the analyzer

    monkeypatch.setattr(service.analyzer, "merge", broken)
    response = client.post("/api/submissions", json={"code": "x = 1\n", "filename": "a.py"})
    assert response.status_code == 201 and response.json()["supported"]
    assert response.json()["evaluation_error"].startswith("KeyError")
