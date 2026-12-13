"""Local web service of the refactoring tool (Week 8). Contract: docs/tool-api.md."""
import ast
import datetime as dt
import hashlib
import json
import shutil
import sys
import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

SCHEMA_VERSION = 1
MAX_LINES = 1000  # one file (docs/tool-api.md, section 8)
DATA = Path(".work/tool")  # jobs and submissions; not committed

app = FastAPI(title="Refactor tool")


class ApiError(Exception):
    """An error in the format of docs/tool-api.md, section 5."""

    def __init__(self, status: int, code: str, message: str, **details: object) -> None:
        self.status, self.code, self.message, self.details = status, code, message, details


@app.exception_handler(ApiError)
def api_error(_: Request, error: ApiError) -> JSONResponse:
    body = {"error": {"code": error.code, "message": error.message, "details": error.details}}
    return JSONResponse(status_code=error.status, content=body)


class PasteIn(BaseModel):
    code: str
    filename: str = "main.py"


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def problems_of(code: str, filename: str) -> list[dict]:
    """The reasons the code cannot be refactored (docs/tool-api.md, 3.1 `problems`)."""
    if not filename.endswith(".py"):
        return [{"code": "not_python", "message": "Only Python files are supported", "path": filename}]
    if not code.strip():
        return [{"code": "empty", "message": "The file is empty", "path": filename}]
    lines = len(code.splitlines())
    if lines > MAX_LINES:
        return [{"code": "too_many_lines", "message": f"{lines} lines; the limit is {MAX_LINES}", "path": filename}]
    try:
        tree = ast.parse(code, filename=filename)
    except SyntaxError as error:
        return [{"code": "syntax_error", "message": f"line {error.lineno}: {error.msg}", "path": filename}]
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        else:
            continue
        for name in names:
            top = name.split(".")[0]
            if top not in sys.stdlib_module_names:
                found.append({"code": "unsupported_import",
                              "message": f"'{top}' is not in the standard library", "path": filename,
                              "line": node.lineno})
    return found


@app.get("/api/health")
def health() -> dict:
    return {
        "docker": shutil.which("docker") is not None,
        "token_file": Path(".env").is_file(),
        "schema_version": SCHEMA_VERSION,
    }


@app.post("/api/submissions", status_code=201)
def create_submission(body: PasteIn) -> dict:
    filename = Path(body.filename).name or "main.py"  # a name only, never a path
    problems = problems_of(body.code, filename)
    submission = {
        "schema_version": SCHEMA_VERSION,
        "submission_id": "sub_" + uuid.uuid4().hex[:12],
        "created_at": now(),
        "source": "paste",
        "filename": filename,
        "code_hash": "sha256:" + hashlib.sha256(body.code.encode("utf-8")).hexdigest(),
        "lines": len(body.code.splitlines()),
        "supported": not problems,
        "problems": problems,
        # filled by the analyzer (İlay) once it runs on any code: modules, metrics, hotspots, suggested_modules
        "modules": [],
        "metrics": None,
        "hotspots": [],
        "suggested_modules": [Path(filename).stem] if not problems else [],
    }
    folder = DATA / "submissions" / submission["submission_id"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / filename).write_text(body.code, encoding="utf-8")
    (folder / "submission.json").write_text(json.dumps(submission, indent=2), encoding="utf-8")
    return submission


@app.get("/api/submissions/{submission_id}")
def get_submission(submission_id: str) -> dict:
    file = DATA / "submissions" / submission_id / "submission.json"
    if not submission_id.startswith("sub_") or not file.is_file():
        raise ApiError(404, "submission_not_found", "No submission with this id")
    return json.loads(file.read_text(encoding="utf-8"))
