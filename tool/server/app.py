"""Local web service of the refactoring tool (Week 8). Contract: docs/tool-api.md."""
import asyncio
import datetime as dt
import hashlib
import importlib.util
import io
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from tool.analyzer import run as analyzer
from tool.server import engine_runner, intake, uml_jobs

SCHEMA_VERSION = 1
DATA = Path(os.environ.get("TOOL_DATA", ".work/tool"))  # jobs, submissions and the cache; not committed
MAX_CONTAINERS = int(os.environ.get("TOOL_MAX_CONTAINERS", "3"))  # jobs running at once (section 8)
ENGINE = os.environ.get("TOOL_ENGINE", "fake")  # "real": the refactoring engine (tool/refactor); "fake": made-up results
ENGINE_VERSION = "fake-0"  # the engine's version; part of the cache key (docs/tool-api.md, section 6)
PROMPT_VERSION = "0"  # the engine's prompt version; part of the cache key
if ENGINE == "real":
    ENGINE_VERSION, PROMPT_VERSION = (engine_runner.versions()[k] for k in ("engine_version", "prompt_version"))
APPROACHES = ("single", "iterative", "multiagent")
# the evaluation (tool/analyzer/run.py): "auto" (default), "docker", "local" or "none"
ANALYZER = os.environ.get("TOOL_ANALYZER", "auto")
QUOTA_RETRY_S = 15 * 60  # a job stopped by a usage limit without resets_at tries again after this
QUOTA_MARGIN_S = 60  # and with resets_at, this long after it

JOBS: "queue.PriorityQueue[tuple[int, float, str]]" = queue.PriorityQueue()
LOCK = threading.Lock()  # one writer at a time for job files
STOP = threading.Event()  # set when the service shuts down


@asynccontextmanager
async def lifespan(_: FastAPI):
    STOP.clear()
    recover_jobs()
    workers = [threading.Thread(target=worker, name=f"worker-{n}", daemon=True) for n in range(MAX_CONTAINERS)]
    for thread in workers:
        thread.start()
    workers.append(uml_jobs.start())  # UML'den kod (docs/tool-api.md 2.3): one job at a time
    yield
    STOP.set()  # running jobs stop at their next step and are marked failed at the next start
    engine_runner.stop_generations()
    for thread in workers:
        thread.join(timeout=5)


app = FastAPI(title="Refactor tool", lifespan=lifespan)


class ApiError(Exception):
    """An error in the format of docs/tool-api.md, section 5."""

    def __init__(self, http_status: int, code: str, message: str, **details: object) -> None:
        self.http_status, self.code, self.message, self.details = http_status, code, message, details


@app.exception_handler(ApiError)
def api_error(_: Request, error: ApiError) -> JSONResponse:
    body = {"error": {"code": error.code, "message": error.message, "details": error.details}}
    return JSONResponse(status_code=error.http_status, content=body)


@app.exception_handler(StarletteHTTPException)
def http_error(_: Request, error: StarletteHTTPException) -> JSONResponse:
    """FastAPI's own errors (unknown address, too many form fields or files) in the format of section 5."""
    code = {400: "invalid_request", 404: "not_found", 405: "method_not_allowed", 413: "too_large"}.get(
        error.status_code, "http_error")
    body = {"error": {"code": code, "message": str(error.detail), "details": {}}}
    return JSONResponse(status_code=error.status_code, content=body, headers=getattr(error, "headers", None))


@app.exception_handler(RequestValidationError)
def invalid_request(_: Request, error: RequestValidationError) -> JSONResponse:
    problems = [{"field": ".".join(str(part) for part in e["loc"][1:]), "message": e["msg"]} for e in error.errors()]
    body = {"error": {"code": "invalid_request", "message": "The request body is not valid", "details": {"problems": problems}}}
    return JSONResponse(status_code=400, content=body)


class PasteIn(BaseModel):
    code: str
    filename: str = "main.py"


class JobIn(BaseModel):
    submission_id: str
    mode: Literal["quick", "compare"] = "quick"
    approach: Literal["single", "iterative", "multiagent"] = "single"
    model: Literal["sonnet", "haiku", "opus"] = "sonnet"
    modules: list[str] = []


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


@app.get("/api/health")
def health() -> dict:
    """docs/tool-api.md, 3.6: can jobs run, and how busy is the service."""
    jobs = [read_json(file) for file in (DATA / "jobs").glob("job_*/job.json")]
    waiting = sorted(job.get("resets_at") or "" for job in jobs if job["status"] == "waiting_quota")
    return {
        "docker": docker_running(),
        # the file the engine is given (engine_runner.ENV_FILE), not the .env of the folder the service started in
        "token_file": Path(os.environ.get("TOOL_ENV_FILE", ".env")).is_file(),
        "engine": ENGINE,
        "approaches": list(available_approaches()),
        "quota": {"state": "exhausted" if waiting else "ok", "resets_at": (waiting[0] or None) if waiting else None},
        "running_jobs": sum(job["status"] == "running" for job in jobs),
        "queued_jobs": sum(job["status"] == "queued" for job in jobs),
        "max_jobs": MAX_CONTAINERS,
        "schema_version": SCHEMA_VERSION,
    }


DOCKER_CHECK: dict[str, float | bool] = {"at": 0.0, "ok": False}


def docker_running(fresh: bool = False) -> bool:
    """Is the Docker engine answering (not only installed)? Asked at most every 30 s; ``docker info`` is slow.
    ``fresh``: ask now (before a job: Docker may have stopped or started in the last 30 s)."""
    if fresh or time.monotonic() - DOCKER_CHECK["at"] > 30:
        ok = False
        if shutil.which("docker"):
            try:
                ok = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], capture_output=True,
                                    timeout=10).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                ok = False
        DOCKER_CHECK.update(at=time.monotonic(), ok=ok)
    return bool(DOCKER_CHECK["ok"])


UPLOAD_BODY = {
    "required": True,
    "content": {
        "application/json": {"schema": {"type": "object", "required": ["code"], "properties": {
            "code": {"type": "string"}, "filename": {"type": "string", "default": "main.py"}}}},
        "multipart/form-data": {"schema": {"type": "object", "required": ["file"], "properties": {
            "file": {"type": "string", "format": "binary", "description": "a .py file or a .zip of a project"}}}},
    },
}


@app.post("/api/submissions", status_code=201, openapi_extra={"requestBody": UPLOAD_BODY})
async def create_submission(request: Request) -> dict:
    """Pasted code (JSON) or an uploaded .py or .zip (multipart, field ``file``); docs/tool-api.md, 2.1."""
    if request.headers.get("content-type", "").startswith("multipart/form-data"):
        if importlib.util.find_spec("python_multipart") is None and importlib.util.find_spec("multipart") is None:
            raise ApiError(503, "multipart_unavailable", "Install python-multipart to upload files",
                           hint="python -m pip install python-multipart")
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > intake.MAX_UPLOAD_BYTES + 64 * 1024:  # the form adds a little
            raise ApiError(413, "too_large", f"At most {intake.MAX_UPLOAD_BYTES // 2**20} MB")
        form = await request.form(max_files=1, max_fields=5)
        upload = form.get("file")
        if upload is None or isinstance(upload, str):
            raise ApiError(400, "invalid_request", "The form needs a file in the field 'file'")
        data = await upload.read(intake.MAX_UPLOAD_BYTES + 1)
        if len(data) > intake.MAX_UPLOAD_BYTES:
            raise ApiError(413, "too_large", f"At most {intake.MAX_UPLOAD_BYTES // 2**20} MB")
        filename = safe_filename(upload.filename)
        if filename.lower().endswith(".zip"):
            return save_project(data, filename)
        try:
            code = data.decode("utf-8-sig")
        except UnicodeDecodeError:  # as in a zip: kept, but not supported
            return save_file(data.decode("utf-8", errors="replace"), filename, source="file",
                             problems=[intake.problem("not_text", "The file is not UTF-8 text", filename)])
        return save_file(code, filename, source="file")
    try:
        body = PasteIn.model_validate(await request.json())
    except ValueError as error:  # bad JSON or a missing field
        raise ApiError(400, "invalid_request", "The request body is not valid", error=str(error)[:500]) from None
    return save_file(body.code, safe_filename(body.filename), source="paste")


def safe_filename(name: str | None) -> str:
    """A file name only, never a path: ``../../x.py`` is ``x.py``; an empty name, ``.`` or ``..`` is ``main.py``."""
    name = Path((name or "").replace("\\", "/")).name
    return name if name not in ("", ".", "..") and intake.safe_part(name) else "main.py"


def new_submission(source: str, filename: str, kind: str) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "submission_id": "sub_" + uuid.uuid4().hex[:12],
        "created_at": now(),
        "source": source,
        "kind": kind,
        "filename": filename,
        # filled by the analyzer (İlay) once it runs on any code: metrics, hotspots, problem scores
        "metrics": None,
        "hotspots": [],
    }


def store(submission: dict) -> dict:
    write_json(DATA / "submissions" / submission["submission_id"] / "submission.json", submission)
    return submission


def save_file(code: str, filename: str, source: str, problems: list[dict] | None = None) -> dict:
    """One file: one module, named after the file (filename is a name only, never a path)."""
    problems = problems if problems is not None else intake.problems_of(code, filename)
    problems = intake.name_problems(filename) + problems  # caught here, before any test generation or engine call
    submission = new_submission(source, filename, "file") | {
        "code_hash": "sha256:" + hashlib.sha256(code.encode("utf-8")).hexdigest(),
        "lines": len(code.splitlines()),
        "supported": not problems,
        "problems": problems,
        "modules": [],
        "suggested_modules": [Path(filename).stem] if not problems else [],
    }
    folder = DATA / "submissions" / submission["submission_id"]
    folder.mkdir(parents=True, exist_ok=True)
    # bytes as they came: write_text would turn every "\n" into "\r\n" on Windows, and "\r\n" into "\r\r\n"
    (folder / filename).write_bytes(code.encode("utf-8"))
    return pregenerated(store(evaluated(submission, folder / filename)), folder / filename)


def pregenerated(submission: dict, code: Path) -> dict:
    """With the real engine, the tests of the suggested modules start being generated now, while the user reads the
    evaluation (engine_runner.pregenerate, 15 December); never a reason for the submission to fail."""
    if RUNNER is engine_runner.run and submission.get("supported"):
        try:
            engine_runner.pregenerate(sys.modules[__name__], submission, code, submission.get("suggested_modules") or [])
        except Exception as error:  # noqa: BLE001 - only a head start: the job generates its tests itself
            print(f"tests not started early for {submission['submission_id']}: {error}", file=sys.stderr)
    return submission


def evaluated(submission: dict, code: Path) -> dict:
    """The analyzer's fields: metrics, smells, problem scores, hotspots, suggested modules (docs/tool-api.md, 3.1).
    Whatever goes wrong in the evaluation (also outside ``EvaluationError``, e.g. in local mode or with an
    unexpected result), the submission is kept without it and ``evaluation_error`` says why."""
    try:
        return analyzer.merge(submission, code, ANALYZER, intake.SELECTED_MAX_LINES)
    except Exception as error:  # noqa: BLE001 - the submission must not fail because of the evaluation
        return {**submission, "evaluation_error": f"{type(error).__name__}: {error}"[:500]}


def save_project(data: bytes, filename: str) -> dict:
    """A zip: its .py files under ``code/``, one module per file (tool/refactor/codemap.py)."""
    submission = new_submission("file", filename, "project")
    code = DATA / "submissions" / submission["submission_id"] / "code"
    code.mkdir(parents=True)
    problems = intake.unpack(data, code)
    if problems:
        return store(submission | {"code_hash": None, "lines": 0, "supported": False, "problems": problems,
                                   "modules": [], "suggested_modules": []})
    return pregenerated(store(evaluated(submission | {"code_hash": intake.project_hash(code)}
                                        | intake.describe_project(code), code)), code)


@app.get("/api/submissions/{submission_id}")
def get_submission(submission_id: str) -> dict:
    """The stored evaluation; for one file also ``original_code``, the file as it was sent. The result screen needs it
    to offer the changes one by one; without it only the tab that sent the code had it (16 December: after a reload
    in another tab, "Orijinal kod bu sekmede yok" and no change could be accepted or rejected)."""
    submission = load_submission(submission_id)
    if submission.get("kind") == "file":
        file = DATA / "submissions" / submission_id / safe_filename(submission.get("filename"))
        try:
            submission["original_code"] = retry(lambda: file.read_bytes()).decode("utf-8", errors="replace")
        except OSError:
            pass  # an old submission without its file: the screen falls back on the tab's copy
    elif submission.get("kind") == "project":
        submission["original_modules"] = project_code(submission)
    return submission


def project_code(submission: dict) -> dict[str, str]:
    """A zip's modules as they were sent, by module name (#290): the result screen offers a project's changes one
    by one with them, as for one file. At most the project's limit of lines (intake.PROJECT_MAX_LINES); a module
    whose path leaves the unpacked folder or whose file is gone is left out."""
    root = (DATA / "submissions" / submission["submission_id"] / "code").resolve()
    code = {}
    for module in submission.get("modules") or []:
        file = (root / str(module.get("path") or "")).resolve()
        if not file.is_relative_to(root) or not file.is_file():
            continue
        try:
            code[module["name"]] = retry(lambda: file.read_bytes()).decode("utf-8", errors="replace")
        except OSError:
            continue
    return code


def retry(action, tries: int = 10, wait_s: float = 0.05):
    """On Windows a file being read cannot be replaced, and a file being replaced cannot be read for a moment
    (PermissionError, WinError 5); a few tries 50 ms apart get past it (Nisa, review of #263)."""
    for attempt in range(tries):
        try:
            return action()
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(wait_s)


def read_json(file: Path) -> dict:
    return retry(lambda: json.loads(file.read_text(encoding="utf-8")))


def write_json(file: Path, data: object) -> None:
    """Write through a temporary file, so readers never see a half-written file."""
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_name(f"{file.name}.{threading.get_ident()}.tmp")
    temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
    retry(lambda: os.replace(temporary, file))


def load_submission(submission_id: str) -> dict:
    file = DATA / "submissions" / submission_id / "submission.json"
    if not submission_id.startswith("sub_") or not file.is_file():
        raise ApiError(404, "submission_not_found", "No submission with this id")
    return read_json(file)


# ---------------------------------------------------------------- jobs (docs/tool-api.md, 2.2 and 3.2)

def job_folder(job_id: str) -> Path:
    return DATA / "jobs" / job_id


def load_job(job_id: str) -> dict:
    file = job_folder(job_id) / "job.json"
    if not job_id.startswith("job_") or not file.is_file():
        raise ApiError(404, "job_not_found", "No job with this id")
    return read_json(file)


def save_job(job: dict) -> None:
    write_json(job_folder(job["job_id"]) / "job.json", job)


def update_job(job_id: str, **fields: object) -> dict:
    with LOCK:
        job = load_job(job_id)
        job.update(fields)
        save_job(job)
        return job


def transition(job_id: str, allowed: tuple[str, ...], **fields: object) -> dict | None:
    """Change the job only if its status is one of ``allowed``, in one step: a worker taking a queued job and a
    cancel arriving at the same moment cannot both win (seen on Windows, where file writes are slower)."""
    with LOCK:
        job = load_job(job_id)
        if job["status"] not in allowed:
            return None
        job.update(fields)
        save_job(job)
        return job


def emit(job_id: str, event: str, **data: object) -> None:
    """Append a progress event to the job's events.jsonl (read by the SSE endpoint, step 4)."""
    with LOCK:
        file = job_folder(job_id) / "events.jsonl"
        number = sum(1 for _ in file.open(encoding="utf-8")) + 1 if file.is_file() else 1
        with file.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"id": number, "event": event, "at": now(), **data}) + "\n")


def available_approaches() -> tuple[str, ...]:
    """The approaches the engine can run now (the fake runner has all three)."""
    return engine_runner.AVAILABLE if ENGINE == "real" else APPROACHES


def cache_key(code_hash: str, modules: list[str], approaches: list[str], model: str) -> str:
    """Same code, modules, approaches and model on the same engine and prompts give the same result."""
    parts = [code_hash, ",".join(sorted(modules)), ",".join(approaches), model, ENGINE_VERSION, PROMPT_VERSION]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def cache_index() -> dict:
    file = DATA / "cache.json"
    return read_json(file) if file.is_file() else {}


def remember(job: dict) -> None:
    """Called when a job is done: its result answers the same request later. Only a complete result is kept: a job
    with an approach that failed or did not run (e.g. Multi-Agent before its light mode) is not cached, nor one with
    a module that did not run (outcome ``failed``: e.g. every Claude call failed because Docker was not running,
    16 December); a module left ``unchanged`` after its attempts is a result and is kept."""
    if not job["runs"] or any(run.get("status") != "done" for run in job["runs"]):
        return
    if any(module.get("outcome") == "failed" for run in job["runs"] for module in run.get("modules") or []):
        return
    with LOCK:
        index = cache_index()
        index[job["cache_key"]] = job["job_id"]
        write_json(DATA / "cache.json", index)


@app.post("/api/jobs", status_code=202)
def create_job(body: JobIn, response: Response) -> dict:
    submission = load_submission(body.submission_id)
    if not submission["supported"]:
        raise ApiError(400, "unsupported_submission", "The code has problems; see the submission",
                       problems=submission["problems"])
    if submission.get("kind") == "project":
        available = [m["name"] for m in submission["modules"] if m.get("supported", True)]
    else:
        available = [m["name"] for m in submission["modules"]] or submission["suggested_modules"]
    modules = body.modules or submission["suggested_modules"]
    unknown = [m for m in modules if m not in available]
    if unknown:
        raise ApiError(400, "unknown_module", "No such module in the submission, or it has problems",
                       modules=unknown)
    if submission.get("kind") == "project":
        lines = sum(m["lines"] for m in submission["modules"] if m["name"] in modules)
        if lines > intake.SELECTED_MAX_LINES:
            raise ApiError(413, "too_large", f"The selected modules have {lines} lines; the limit is "
                           f"{intake.SELECTED_MAX_LINES}", lines=lines)
    if body.mode == "quick" and body.approach not in available_approaches():
        raise ApiError(400, "approach_not_available", "The engine cannot run this approach yet",
                       approach=body.approach, available=list(available_approaches()))
    approaches = list(APPROACHES) if body.mode == "compare" else [body.approach]
    key = cache_key(submission["code_hash"], modules, approaches, body.model)
    job = {
        "schema_version": SCHEMA_VERSION,
        "job_id": "job_" + uuid.uuid4().hex[:12],
        "submission_id": body.submission_id,
        "filename": submission.get("filename"),
        "mode": body.mode,
        "approaches": approaches,
        "model": body.model,
        "modules": modules,
        "status": "queued",
        "cached": False,
        "created_at": now(),
        "started_at": None,
        "finished_at": None,
        "engine_version": ENGINE_VERSION,
        "tests": None,
        "runs": [],
        "error": None,
        "cache_key": key,
    }
    earlier = cache_index().get(key)
    if earlier and (job_folder(earlier) / "job.json").is_file():
        done = load_job(earlier)
        job.update(status="done", cached=True, cached_from=earlier, started_at=job["created_at"],
                   finished_at=job["created_at"], tests=done["tests"], runs=done["runs"])
        with LOCK:
            save_job(job)
        emit(job["job_id"], "status", status="done", cached=True)
        emit(job["job_id"], "job_done", status="done")
        response.status_code = 200  # docs/tool-api.md, 2.2: a cached result is not queued
        return job
    with LOCK:
        save_job(job)
    emit(job["job_id"], "status", status="queued")
    enqueue(job)
    return job


@app.get("/api/jobs")
def list_jobs(limit: int = 50) -> list[dict]:
    """History, newest first (docs/tool-api.md, 3.5)."""
    jobs = []
    for file in (DATA / "jobs").glob("job_*/job.json"):
        job = json.loads(file.read_text(encoding="utf-8"))
        jobs.append({key: job.get(key) for key in ("job_id", "created_at", "filename", "mode", "approaches",
                                                     "model", "status", "cached")}
                    | {"outdated": job.get("engine_version") != ENGINE_VERSION})
    jobs.sort(key=lambda j: j["created_at"], reverse=True)
    return jobs[:limit]


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    return load_job(job_id)


@app.get("/api/jobs/{job_id}/runs/{approach}/code.zip")
def download_code(job_id: str, approach: str) -> Response:
    """The whole code after one approach's run as a zip (the engine's ``final`` folder: the submitted code with the
    accepted modules replaced; a module left unchanged is in it as it was). A cached job gives the zip of the job
    whose result it shows."""
    job = load_job(job_id)
    run = next((r for r in job.get("runs") or [] if r.get("approach") == approach), None)
    if approach not in APPROACHES or run is None:
        raise ApiError(404, "run_not_found", "No run of this approach in the job")
    if run.get("status") != "done":
        raise ApiError(409, "run_not_done", "The run has not finished", status=run.get("status"))
    final = job_folder(job.get("cached_from") or job_id) / "runs" / approach / "final"
    if not final.is_dir():
        raise ApiError(404, "code_not_found", "The refactored code of this run is not kept")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(final.rglob("*")):
            parts = path.relative_to(final).parts
            if path.is_file() and "__pycache__" not in parts and path.suffix != ".pyc":
                archive.write(path, "/".join(parts))
    stem = Path(job.get("filename") or "code").stem or "code"
    name = f"{stem}-{approach}-refactored.zip"
    return Response(buffer.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str, request: Request) -> StreamingResponse:
    """Progress as server-sent events (docs/tool-api.md, section 4). The stream sends every event of the job's
    events.jsonl, then the new ones as they are written, and closes after job_done. After a lost connection the
    browser sends Last-Event-ID and gets only the events after it."""
    load_job(job_id)  # 404 if there is no such job
    return event_stream(job_folder(job_id) / "events.jsonl", request)


def event_stream(file: Path, request: Request) -> StreamingResponse:
    """Every event of ``file`` (events.jsonl), then the new ones as they are written, until job_done; after a lost
    connection only those after Last-Event-ID. Also the UML jobs' stream (uml_jobs.py)."""
    try:
        after = int(request.headers.get("last-event-id", "0"))
    except ValueError:
        after = 0

    async def stream():
        sent, quiet_since = after, time.monotonic()
        while True:
            lines = file.read_text(encoding="utf-8").splitlines() if file.is_file() else []
            for line in lines[sent:]:
                event = json.loads(line)
                data = {key: value for key, value in event.items() if key not in ("id", "event")}
                yield f"id: {event['id']}\nevent: {event['event']}\ndata: {json.dumps(data)}\n\n"
                sent, quiet_since = event["id"], time.monotonic()
                if event["event"] == "job_done":
                    return
            if await request.is_disconnected():
                return
            if time.monotonic() - quiet_since > 15:  # a comment line keeps idle connections open
                yield ": keep-alive\n\n"
                quiet_since = time.monotonic()
            await asyncio.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict:
    job = transition(job_id, ("queued", "running", "waiting_quota"), status="cancelled", finished_at=now())
    if job is None:
        status = load_job(job_id)["status"]
        raise ApiError(409, "job_finished", "The job has already finished", status=status)
    emit(job_id, "status", status="cancelled")
    emit(job_id, "job_done", status="cancelled")
    return job


def enqueue(job: dict) -> None:
    JOBS.put((0 if job["mode"] == "quick" else 1, time.time(), job["job_id"]))  # quick jobs first


def resume_later(job: dict) -> None:
    """A job stopped by a usage limit goes back to the queue when the window opens again (resets_at + a minute)."""
    delay = QUOTA_RETRY_S
    if job.get("resets_at"):
        try:
            delay = max(0.0, dt.datetime.fromisoformat(job["resets_at"]).timestamp() - time.time()) + QUOTA_MARGIN_S
        except ValueError:
            pass

    def resume() -> None:
        try:
            if STOP.is_set() or load_job(job["job_id"])["status"] != "waiting_quota":
                return  # cancelled meanwhile; after a restart recover_jobs takes it
            update_job(job["job_id"], status="queued", runs=[])
            emit(job["job_id"], "status", status="queued")
            enqueue(job)
        except Exception as error:  # noqa: BLE001 - a timer thread has no one to report to but the log
            print(f"resume of {job['job_id']} failed: {type(error).__name__}: {error}", file=sys.stderr)

    timer = threading.Timer(delay, resume)
    timer.daemon = True
    timer.start()


def recover_jobs() -> None:
    """After a restart: queued jobs go back to the queue, jobs waiting for the quota wait again, and running ones
    were cut and are marked failed."""
    for file in (DATA / "jobs").glob("job_*/job.json"):
        job = json.loads(file.read_text(encoding="utf-8"))
        if job["status"] == "queued":
            enqueue(job)
        elif job["status"] == "waiting_quota":
            resume_later(job)
        elif job["status"] == "running":
            error = {"code": "interrupted", "message": "The service stopped while the job was running"}
            update_job(job["job_id"], status="failed", finished_at=now(), error=error)
            emit(job["job_id"], "job_done", status="failed")


def worker() -> None:
    while not STOP.is_set():
        try:
            _, _, job_id = JOBS.get(timeout=0.2)
        except queue.Empty:
            continue
        try:
            if transition(job_id, ("queued",), status="running", started_at=now()) is None:
                continue  # cancelled while waiting
            emit(job_id, "status", status="running")
            RUNNER(job_id)
            if STOP.is_set():
                # the service is shutting down and the runner stopped early: not done; run again at the next start
                if transition(job_id, ("running",), status="queued", started_at=None, runs=[], tests=None):
                    emit(job_id, "status", status="queued")
            elif done := transition(job_id, ("running",), status="done", finished_at=now()):
                remember(done)
                emit(job_id, "job_done", status="done")
            elif load_job(job_id)["status"] == "waiting_quota":
                resume_later(load_job(job_id))
        except Exception as error:  # noqa: BLE001 - a broken job must not stop the worker
            error_ = {"code": "internal", "message": f"{type(error).__name__}: {error}"}
            if transition(job_id, ("queued", "running"), status="failed", finished_at=now(), error=error_):
                emit(job_id, "error", **error_)
                emit(job_id, "job_done", status="failed")
        finally:
            JOBS.task_done()


def fake_runner(job_id: str) -> None:
    """Stands in for the engine (Fatima) and the test generation (Şevval) until they are connected:
    it writes the same events and the same result shape (docs/tool-api.md, 3.3 and 3.4) with made-up numbers."""
    step = float(os.environ.get("TOOL_FAKE_STEP_S", "1"))
    job = load_job(job_id)
    tests = {}
    for module in job["modules"]:
        if STOP.is_set():
            return
        emit(job_id, "tests", module=module, status="running")
        time.sleep(step)
        tests[module] = {"status": "done", "plan": "pynguin+claude", "kept": {"pynguin": 24, "claude": 9},
                         "dropped": 6, "line_coverage": 91.0, "coverage_warning": False, "seconds": step}
        emit(job_id, "tests", module=module, status="done", line_coverage=91.0)
    update_job(job_id, tests=tests)
    runs = []
    for approach in job["approaches"]:
        results = []
        for module in job["modules"]:
            for name in ("refactor", "stopper"):
                if STOP.is_set() or load_job(job_id)["status"] == "cancelled":
                    return
                emit(job_id, "step", approach=approach, module=module, step=name, attempt=1)
                time.sleep(step)
            results.append({
                "module": module, "outcome": "accepted", "attempts": 1, "reason": None, "warnings": [],
                "diff": f"--- a/{module}.py\n+++ b/{module}.py\n@@ -1 +1 @@\n-# before\n+# after (fake)\n",
                "before": {"mean_cc": 6.4, "mean_cognitive": 8.1, "mi_weighted": 38.2, "duplication_pct": 4.5,
                           "smell_count": 23},
                "after": {"mean_cc": 3.9, "mean_cognitive": 4.2, "mi_weighted": 51.0, "duplication_pct": 0.0,
                          "smell_count": 9},
                "smells_before": {"S01": 4, "S03": 2}, "smells_after": {"S01": 1, "S03": 3},
                "tests_run": {"passed": 33, "failed": 0}, "signature_check": {"ok": True, "changed": []},
                "cost": {"usd": 0.41, "input_tokens": 512000, "output_tokens": 14200},
                "seconds": {"refactor": step, "stopper": step, "total": 2 * step},
            })
            emit(job_id, "module_done", approach=approach, module=module, outcome="accepted")
        runs.append({"approach": approach, "status": "done", "modules": results,
                     "cost": {"usd": round(0.41 * len(results), 2), "input_tokens": 512000 * len(results),
                              "output_tokens": 14200 * len(results)},
                     "seconds": 2 * step * len(results)})
        update_job(job_id, runs=runs)
        emit(job_id, "run_done", approach=approach, status="done")


RUNNER = engine_runner.run if ENGINE == "real" else fake_runner
app.include_router(uml_jobs.router)  # POST /api/uml-jobs and the rest (docs/tool-api.md 2.3, #291)

class Screens(StaticFiles):
    """The screens with ``Cache-Control: no-cache``: the browser asks again every time (a 304 when unchanged, by
    the ETag). Without it a browser kept an old file next to new ones after an update (16 December: the new
    app.js with the old hunks.js, so accepting a change and the toast did nothing until the cache was cleared)."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


# The screens (tool/ui, Nisa) at /; mounted last, so every /api route above comes first
app.mount("/", Screens(directory=Path(__file__).resolve().parent.parent / "ui", html=True), name="ui")
