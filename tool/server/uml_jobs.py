"""UML'den kod: jobs of the service (docs/tool-api.md, 2.3; #291). A class diagram in, a Python module out, with its
architecture (3.4.1) and its conformance to the diagram (İlay's score, ``tool/analyzer/uml.py``, #294).

    POST /api/uml-jobs                 {"uml": "...", "format": "mermaid", "model": "sonnet", "filename": "library.py"}
    GET  /api/uml-jobs/{job_id}        the UmlJob
    GET  /api/uml-jobs/{job_id}/events progress as server-sent events (section 4)
    POST /api/uml-jobs/{job_id}/cancel

With ``TOOL_ENGINE=real`` a job runs Fatima's engine (``tool/umlgen/generate.py``, #295) as a child process, like the
refactoring engine (engine_runner.py): the diagram in a file, ``--out <job folder>/out``; its ``result.json`` is read
while it runs (the attempt) and at the end, its ``events.jsonl`` is forwarded, a cancel is passed on as the file
``out/cancel``. Otherwise a fake runner writes a skeleton of the diagram (no Claude, no Docker), for the screens and
the tests. Either way the service measures the generated code itself: ``architecture`` with ``structure.extract`` and
``conformance`` with ``uml.conformance``, the same score as everywhere else.

One job at a time (a worker thread of its own); jobs are kept in ``<TOOL_DATA>/uml/<job_id>/``.
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from tool.analyzer import structure, uml
from tool.server import engine_runner, intake

REPO = Path(__file__).resolve().parents[2]
GENERATOR = REPO / "tool" / "umlgen" / "generate.py"
MAX_CHARS = 50_000                    # as the engine (tool/umlgen/generate.py, input_problem)
TIMEOUT_S = float(os.environ.get("TOOL_UML_TIMEOUT_S", str(20 * 60)))
KILL_AFTER_S = 60.0
POLL_S = 0.5
QUEUE: "queue.Queue[str]" = queue.Queue()
FINISHED = ("done", "failed", "cancelled")

router = APIRouter()


class UmlJobIn(BaseModel):
    uml: str
    format: Literal["mermaid", "plantuml"] | None = None
    model: Literal["sonnet", "haiku", "opus"] = "sonnet"
    filename: str | None = None


def svc():
    from tool.server import app  # noqa: PLC0415 (the service imports this module)

    return app


def folder_of(job_id: str) -> Path:
    return svc().DATA / "uml" / job_id


def load(job_id: str) -> dict:
    file = folder_of(job_id) / "job.json"
    if not job_id.startswith("uml_") or not file.is_file():
        raise svc().ApiError(404, "job_not_found", "No UML job with this id")
    return svc().read_json(file)


def update(job_id: str, allowed: tuple[str, ...] | None = None, **fields: object) -> dict | None:
    """Change the job in one step; with ``allowed``, only if its status is one of them (else None)."""
    with svc().LOCK:
        job = load(job_id)
        if allowed is not None and job["status"] not in allowed:
            return None
        job.update(fields)
        svc().write_json(folder_of(job_id) / "job.json", job)
        return job


def emit(job_id: str, event: str, **data: object) -> None:
    with svc().LOCK:
        file = folder_of(job_id) / "events.jsonl"
        number = sum(1 for _ in file.open(encoding="utf-8")) + 1 if file.is_file() else 1
        with file.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"id": number, "event": event, "at": svc().now(), **data}) + "\n")


def default_filename(diagram: dict) -> str:
    """``library.py`` for a diagram whose first class is ``Library``; ``generated.py`` without a usable name."""
    classes = diagram.get("classes") or []
    name = re.sub(r"(?<!^)(?=[A-Z])", "_", classes[0]["name"]).lower() if classes else ""
    name = re.sub(r"\W", "_", name).strip("_")
    return f"{name}.py" if name and name.isidentifier() and not name[0].isdigit() else "generated.py"


@router.post("/api/uml-jobs", status_code=202)
def create(body: UmlJobIn) -> dict:
    s = svc()
    if len(body.uml) > MAX_CHARS:
        raise s.ApiError(413, "too_large", f"At most {MAX_CHARS} characters", characters=len(body.uml))
    read = uml.parse(body.uml)
    diagram = read["architecture"]
    if not diagram.get("classes"):
        raise s.ApiError(400, "no_classes", "No class in the diagram (a Mermaid classDiagram or PlantUML)",
                         problems=read["problems"])
    filename = s.safe_filename(body.filename) if body.filename else default_filename(diagram)
    if not filename.endswith(".py"):
        filename += ".py"
    problems = intake.name_problems(filename)
    if problems:
        raise s.ApiError(400, "bad_filename", "The file name cannot be imported as a module", problems=problems)
    job = {
        "schema_version": s.SCHEMA_VERSION,
        "job_id": "uml_" + uuid.uuid4().hex[:12],
        "status": "queued",
        "created_at": s.now(), "started_at": None, "finished_at": None,
        "engine": "real" if s.ENGINE == "real" else "fake",
        "attempt": 0,
        "uml": body.uml,
        "format": body.format or read["format"],
        "model": body.model,
        "filename": filename,
        "diagram": diagram,
        "diagram_problems": read["problems"],
        "generated": None, "architecture": None, "conformance": None,
        "cost": None, "seconds": None, "error": None,
    }
    folder = folder_of(job["job_id"])
    folder.mkdir(parents=True)
    (folder / "diagram.txt").write_bytes(body.uml.encode("utf-8"))
    with s.LOCK:
        s.write_json(folder / "job.json", job)
    emit(job["job_id"], "status", status="queued")
    QUEUE.put(job["job_id"])
    return job


@router.get("/api/uml-jobs/{job_id}")
def get(job_id: str) -> dict:
    return load(job_id)


@router.get("/api/uml-jobs/{job_id}/events")
async def events(job_id: str, request: Request) -> StreamingResponse:
    load(job_id)
    return svc().event_stream(folder_of(job_id) / "events.jsonl", request)


@router.post("/api/uml-jobs/{job_id}/cancel")
def cancel(job_id: str) -> dict:
    job = update(job_id, ("queued", "running", "waiting_quota"), status="cancelled", finished_at=svc().now())
    if job is None:
        raise svc().ApiError(409, "job_finished", "The job has already finished", status=load(job_id)["status"])
    emit(job_id, "status", status="cancelled")
    emit(job_id, "job_done", status="cancelled")
    return job


# ---------------------------------------------------------------- running

def start() -> threading.Thread:
    """At the service's start: queued jobs again, jobs cut by a shutdown failed, then the worker."""
    while not QUEUE.empty():   # ids of an earlier start (another data folder in the tests)
        QUEUE.get_nowait()
        QUEUE.task_done()
    root = svc().DATA / "uml"
    for file in sorted(root.glob("uml_*/job.json")) if root.is_dir() else []:
        job = svc().read_json(file)
        if job["status"] in ("queued", "waiting_quota"):
            update(job["job_id"], status="queued")
            QUEUE.put(job["job_id"])
        elif job["status"] == "running":
            error = {"code": "interrupted", "message": "The service stopped while the job was running"}
            update(job["job_id"], status="failed", finished_at=svc().now(), error=error)
            emit(job["job_id"], "job_done", status="failed")
    thread = threading.Thread(target=worker, name="uml-worker", daemon=True)
    thread.start()
    return thread


def worker() -> None:
    s = svc()
    while not s.STOP.is_set():
        try:
            job_id = QUEUE.get(timeout=0.2)
        except queue.Empty:
            continue
        try:
            if update(job_id, ("queued",), status="running", started_at=s.now()) is None:
                continue  # cancelled while waiting
            emit(job_id, "status", status="running")
            (run_real if s.ENGINE == "real" else run_fake)(job_id)
        except Exception as error:  # noqa: BLE001 - a broken job must not stop the worker
            try:
                fail(job_id, {"code": "internal", "message": f"{type(error).__name__}: {error}"})
            except Exception:  # noqa: BLE001 - the job itself is gone
                pass
        finally:
            QUEUE.task_done()


def fail(job_id: str, error: dict) -> None:
    if update(job_id, ("queued", "running"), status="failed", finished_at=svc().now(), error=error):
        emit(job_id, "error", **error)
        emit(job_id, "job_done", status="failed")


def measured(job: dict, code: str) -> dict:
    """The generated code's architecture and its conformance to the diagram (İlay, #292 and #294)."""
    architecture = structure.extract({job["filename"]: code})
    return {"architecture": architecture, "conformance": uml.conformance(job["diagram"], architecture)}


def finish(job_id: str, fields: dict) -> None:
    """The end of a run: ``done`` with the code, or the engine's status. A cancel that came meanwhile stays."""
    s = svc()
    status = fields.pop("status")
    job = load(job_id)
    if status == "done" and (fields.get("generated") or {}).get("code") is not None:
        fields |= measured(job, fields["generated"]["code"])
    if status == "waiting_quota":
        if update(job_id, ("running",), status="waiting_quota", **fields):
            emit(job_id, "status", status="waiting_quota", resets_at=fields.get("resets_at"))
            resume_later(job_id, fields.get("resets_at"))
        return
    if status not in FINISHED:
        status, fields["error"] = "failed", {"code": "engine_failed", "message": f"the engine ended {status!r}"}
    if update(job_id, ("running",), status=status, finished_at=s.now(), **fields):
        if fields.get("error") and status == "failed":
            emit(job_id, "error", **fields["error"])
        emit(job_id, "job_done", status=status)


def resume_later(job_id: str, resets_at: str | None) -> None:
    """Back to the queue when the usage window opens again (as the refactoring jobs, app.resume_later)."""
    import datetime as dt  # noqa: PLC0415

    s = svc()
    delay = s.QUOTA_RETRY_S
    if resets_at:
        try:
            delay = max(0.0, dt.datetime.fromisoformat(resets_at).timestamp() - time.time()) + s.QUOTA_MARGIN_S
        except ValueError:
            pass

    def resume() -> None:
        if not s.STOP.is_set() and update(job_id, ("waiting_quota",), status="queued"):
            emit(job_id, "status", status="queued")
            QUEUE.put(job_id)

    timer = threading.Timer(delay, resume)
    timer.daemon = True
    timer.start()


def skeleton(diagram: dict) -> str:
    """The fake runner's code: every class, field and method of the diagram, bases first; methods raise
    ``NotImplementedError``. Not Claude: only so the screens and the tests have a module to show and to measure."""
    classes = {c["name"]: c for c in diagram.get("classes") or []}
    order: list[str] = []

    def place(name: str, seen: tuple = ()) -> None:
        if name in order or name in seen or name not in classes:
            return
        for base in classes[name]["bases"]:
            place(base, (*seen, name))
        order.append(name)

    for name in classes:
        place(name)
    lines = ['"""Skeleton of the diagram, written by the service\'s fake runner (TOOL_ENGINE is not real)."""', "",
             "from __future__ import annotations", ""]
    for name in order:
        c = classes[name]
        bases = [b for b in c["bases"] if b in classes]
        lines += ["", f"class {name}{'(' + ', '.join(bases) + ')' if bases else ''}:"]
        fields = c.get("fields") or []
        types = c.get("field_types") or {}
        if fields:
            params = ", ".join(f"{f}: {types[f]}" if types.get(f) else f for f in fields)
            lines += [f"    def __init__(self, {params}):"]
            lines += [f"        self.{f} = {f}" for f in fields]
            lines += [""]
        for method in c.get("methods") or []:
            params = ", ".join(["self"] + [f"{p['name']}: {p['type']}" if p.get("type") else p["name"]
                                           for p in method.get("parameters") or []])
            returns = method.get("signature", "").partition("->")[2].strip()
            lines += [f"    def {method['name']}({params}){' -> ' + returns if returns else ''}:",
                      "        raise NotImplementedError", ""]
        if not fields and not c.get("methods"):
            lines += ["    pass"]
    return "\n".join(lines).rstrip() + "\n"


def run_fake(job_id: str) -> None:
    step = float(os.environ.get("TOOL_FAKE_STEP_S", "1"))
    job = load(job_id)
    for name in ("generate", "check"):
        if svc().STOP.is_set() or load(job_id)["status"] == "cancelled":
            return
        update(job_id, attempt=1)
        emit(job_id, "step", module="uml", step=name, attempt=1)
        time.sleep(step)
    finish(job_id, {"status": "done", "attempt": 1, "error": None, "cost": {"usd": 0.0},
                    "generated": {"filename": job["filename"], "code": skeleton(job["diagram"])}, "seconds": 2 * step})


def run_real(job_id: str) -> None:
    s = svc()
    job = load(job_id)
    folder = folder_of(job_id)
    out = folder / "out"
    if not s.docker_running(fresh=True):
        return fail(job_id, {"code": "docker_unavailable",
                             "message": "Docker is not running; start Docker Desktop and try again"})
    shutil.rmtree(out, ignore_errors=True)   # a job that runs again (after a usage limit) starts clean
    out.mkdir(parents=True)
    cmd = [sys.executable, str(GENERATOR), str(folder / "diagram.txt"), "--out", str(out), "--model", job["model"],
           "--filename", job["filename"], "--env-file", engine_runner.ENV_FILE, "--job-id", job_id]
    deadline = time.monotonic() + TIMEOUT_S
    forwarded, cancel_sent, timed_out = 0, False, False
    with (folder / "engine.out").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(cmd, cwd=REPO, env=engine_runner.environment(), stdout=log,
                                   stderr=subprocess.STDOUT)
        while True:
            ended = process.poll() is not None
            forwarded = forward(job_id, out / "events.jsonl", forwarded)
            if ended:
                break
            if not timed_out and time.monotonic() > deadline:
                timed_out = True
            if not cancel_sent and (timed_out or s.STOP.is_set() or load(job_id)["status"] == "cancelled"):
                (out / "cancel").write_text("", encoding="utf-8")
                cancel_sent = True
            if timed_out and time.monotonic() > deadline + KILL_AFTER_S:
                process.kill()
                process.wait()
                break
            time.sleep(POLL_S)
    if s.STOP.is_set():
        update(job_id, ("running",), status="queued", started_at=None)   # runs again at the next start
        return
    if timed_out:
        return fail(job_id, {"code": "timeout", "message": f"ran longer than {TIMEOUT_S / 60:.0f} min"})
    try:
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fail(job_id, {"code": "engine_failed",
                             "message": f"the engine wrote no result.json (exit code {process.returncode})"})
    finish(job_id, {k: result.get(k) for k in ("status", "attempt", "generated", "error", "attempts", "cost",
                                                "seconds", "resets_at") if k in result})


def forward(job_id: str, events_file: Path, done: int) -> int:
    """The engine's new complete event lines, as the job's events; ``step`` also sets the job's ``attempt``."""
    if not events_file.is_file():
        return done
    lines = events_file.read_text(encoding="utf-8").split("\n")[:-1]
    for line in lines[done:]:
        event = json.loads(line)
        name = event.pop("event")
        for key in ("id", "at"):
            event.pop(key, None)
        if name == "run_done":
            continue  # the service ends the job itself (job_done), after measuring the code
        if name == "step" and event.get("attempt"):
            update(job_id, attempt=event["attempt"])
        emit(job_id, name, **event)
    return len(lines)
