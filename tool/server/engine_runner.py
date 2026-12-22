"""Runs the refactoring engine (``tool/refactor/refactor.py``, Fatima) for one job of the service.

The engine is a child process per approach, with ``--out <job folder>/runs/<approach>``. While it runs, its
``events.jsonl`` is forwarded line by line to the job's own event file (the SSE stream) and a cancel of the job is
passed on as the file ``<out>/cancel``. At the end its ``run_result.json`` (docs/tool-api.md, 3.4) becomes one entry
of ``job["runs"]`` as it is, and the generation summaries of the tests become ``job["tests"]`` (3.3).

The tests are generated once, by the first approach; the next approaches of a ``compare`` job get them with
``--tests`` (3.3: "Testler bir kez üretilir") and run side by side, at most ``TOOL_PARALLEL_APPROACHES`` (default 2)
at once. An engine that runs longer than ``TOOL_ENGINE_TIMEOUT_S`` (default 60 min) gets a cancel file, and is
stopped a minute later if it has not ended; the job fails with ``timeout``.

Chosen in ``app.py`` with ``TOOL_ENGINE=real``; the fake runner stays the default for the screens and the tests.
On the computer (not in a container: the engine runs ``docker run`` itself), from the repository root, in cmd::

    set TOOL_ENGINE=real
    python -m uvicorn tool.server.app:app --port 8000

Needs Docker, the images ``refactoring-env`` and ``refactoring-pynguin``, the token file (``TOOL_ENV_FILE``, default
``.env``) and, on Windows, Git for Windows (its ``usr\bin`` is put on the engine's PATH here).

A job stopped by a usage limit is ``waiting_quota``; the service puts it back in the queue when the window opens.

Each run's result gets two fields of the analyzer (İlay, #292/#293) here, from the engine's two measurements
(``measure-before``, ``measure-after``) and its ``final`` folder: ``architecture`` (3.4.1, the code after the run) and
``comparison`` (3.4.2, functions, smells and architecture before and after; #291). Only reading: nothing runs again.

Generated tests are kept per code and engine version (``<TOOL_DATA>/tests/<key>/<module>``, ``tests_store``): a later
job on the same code gets them with ``--tests`` and skips the generation (2-3 min of a run; 15 December). The
generation of the suggested modules already starts when the code is evaluated (``pregenerate``,
``TOOL_PREGENERATE_TESTS``, default on): a job that comes while it runs gets the folder with ``--tests-wait`` and
starts refactoring at once; the stopper waits for each module's tests as for its own generation.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ENGINE = REPO / "tool" / "refactor" / "refactor.py"
GENERATOR = ["sh", str(REPO / "tool" / "testgen" / "generate_many.sh")]   # <code> <modules> <out> <pynguin s>
ENV_FILE = os.environ.get("TOOL_ENV_FILE", ".env")
POLL_S = 0.5
TIMEOUT_S = float(os.environ.get("TOOL_ENGINE_TIMEOUT_S", str(60 * 60)))   # one approach of one job
KILL_AFTER_S = 60.0                   # after the cancel file of a timeout, before the engine is killed
PARALLEL = max(1, int(os.environ.get("TOOL_PARALLEL_APPROACHES", "2")))   # approaches after the first, at once
# the test generation (tool/testgen/generate.sh), the critical path of a run: settings of the service, passed on
# to the engine (15 December, measured in docs/tool-demo.md section 3: gradebook.py's tests 176 s -> 128 s, coverage
# 100 %; Pynguin's budget gives most of it, Claude adds the tests Pynguin misses)
PYNGUIN_SECONDS = int(os.environ.get("TOOL_PYNGUIN_SECONDS", "30"))      # Pynguin's search budget per module
TESTGEN = {"BATCH": os.environ.get("TOOL_TESTGEN_BATCH", "3"),           # functions per Claude test call
           "CLAUDE_MAX": os.environ.get("TOOL_TESTGEN_CLAUDE_MAX", "6")}  # Claude test calls of a job at once
# the generation starts on the evaluation screen (costs Claude tests even if the code is never refactored)
PREGENERATE = os.environ.get("TOOL_PREGENERATE_TESTS", "1") == "1"
GENERATIONS: dict[Path, tuple[subprocess.Popen, set[str]]] = {}   # store folder -> (generate_many.sh, its modules)
GENERATIONS_LOCK = threading.Lock()
COVERAGE_WARNING_BELOW = 60.0         # docs/tool-api.md, 3.3: proposal 60 %, open point of Şevval
AVAILABLE = ("single", "iterative", "multiagent")    # Multi-Agent: light mode (#256)
GIT_SH = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "usr" / "bin"

sys.path.insert(0, str(ENGINE.parent))


def versions() -> dict:
    """``engine_version`` and ``prompt_version`` of the engine on disk (hashes of its code and prompts)."""
    import runresult  # noqa: PLC0415 (the engine's folder is on sys.path only for this)

    return runresult.versions(ENGINE.parent)


def environment() -> dict:
    """The engine's environment: on Windows Git's ``sh`` and ``xargs`` for the test generation."""
    env = dict(os.environ) | TESTGEN
    if os.name == "nt" and GIT_SH.is_dir() and str(GIT_SH).lower() not in env.get("PATH", "").lower():
        env["PATH"] = str(GIT_SH) + os.pathsep + env.get("PATH", "")
    return env


def command(source: Path, approach: str, model: str, modules: list[str], out: Path, tests: Path | None,
            job_id: str, findings: Path | None = None, tests_wait: bool = False) -> list[str]:
    cmd = [sys.executable, str(ENGINE), str(source), "--approach", approach, "--model", model, "--out", str(out),
           "--env-file", ENV_FILE, "--job-id", f"{job_id}-{approach}", "--pynguin-seconds", str(PYNGUIN_SECONDS)]
    if modules:
        cmd += ["--modules", ",".join(modules)]
    if tests is not None:
        cmd += ["--tests", str(tests)] + (["--tests-wait"] if tests_wait else [])
    if approach == "multiagent" and findings is not None and findings.is_file():
        cmd += ["--findings", str(findings)]
    return cmd


def tests_of(folder: Path, modules: list[str]) -> dict:
    """``job["tests"]`` (3.3) from the generation's ``<module>/summary.json`` (tool/testgen/generate.sh)."""
    tests = {}
    for module in modules:
        try:
            summary = json.loads((folder / module / "summary.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            tests[module] = {"status": "failed", "plan": None, "kept": {"pynguin": 0, "claude": 0}, "dropped": 0,
                             "line_coverage": None, "coverage_warning": True, "seconds": None}
            continue
        pynguin, claude = summary.get("pynguin") or {}, summary.get("claude") or {}
        dropped = claude.get("tests_dropped")
        coverage = summary.get("line_coverage")
        failed = summary.get("status") == "failed"  # the generation writes a summary even when it fails (Şevval)
        tests[module] = {
            "status": "failed" if failed else "done", "plan": summary.get("plan"),
            "kept": {"pynguin": pynguin.get("tests_kept") or 0, "claude": claude.get("tests_kept") or 0},
            "dropped": len(dropped) if isinstance(dropped, list) else (dropped or 0),
            "line_coverage": coverage,
            "coverage_warning": failed or coverage is None or coverage < COVERAGE_WARNING_BELOW,
            "seconds": summary.get("total_seconds"),
        }
    return tests


def tests_store(svc, submission: dict) -> Path | None:
    """The folder of the tests generated for this code by this engine version (None without a code hash). The engine
    version covers tool/testgen: tests of an older generation are not reused."""
    code_hash = submission.get("code_hash")
    if not code_hash:
        return None
    key = hashlib.sha256(f"{code_hash}|{svc.ENGINE_VERSION}".encode()).hexdigest()[:24]
    return svc.DATA / "tests" / key


def complete(folder: Path, module: str) -> bool:
    """The module's generation ended ``done`` and every Claude call of it answered. Tests made while a usage limit
    refused every Claude call (15 December: only Pynguin's tests, line coverage 28-58 %) are used by their own job
    but never kept for another one."""
    try:
        summary = json.loads((folder / module / "summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    calls = (summary.get("claude") or {}).get("calls") or []
    return summary.get("status") != "failed" and not any(c.get("is_error") or c.get("timed_out") for c in calls)


def ready(folder: Path | None, modules: list[str]) -> bool:
    """True when ``folder`` has completely generated tests for every module of ``modules`` (``complete``)."""
    return folder is not None and bool(modules) and all(complete(folder, module) for module in modules)


def keep_tests(generated: Path, store: Path | None, modules: list[str]) -> None:
    """Copy the modules generated completely (``complete``) into the store, each in one step (a copy, then a
    rename), so a job reading the store never sees half a module. A complete module replaces an incomplete one."""
    if store is None or generating(store, []) is not None:   # the early generation is writing there
        return
    for module in modules:
        if not complete(generated, module) or complete(store, module):
            continue
        part = store / f".{module}.{os.getpid()}.{threading.get_ident()}"
        try:
            shutil.rmtree(part, ignore_errors=True)
            shutil.copytree(generated / module, part, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            shutil.rmtree(store / module, ignore_errors=True)
            part.rename(store / module)
        except OSError:
            shutil.rmtree(part, ignore_errors=True)   # the store is only a shortcut: the job has its own tests


def pregenerate(svc, submission: dict, code: Path, modules: list[str]) -> bool:
    """Start generating the tests of ``modules`` into the store, unless they are there or already being made.
    ``code``: the submitted file or the folder of a zip. True when a generation was started."""
    store = tests_store(svc, submission)
    if not PREGENERATE or store is None or not modules or ready(store, modules):
        return False
    with GENERATIONS_LOCK:
        running = GENERATIONS.get(store)
        if running is not None and running[0].poll() is None:
            return False
        source = store.with_name(store.name + ".code")   # the code as the generation sees it: a folder
        shutil.rmtree(source, ignore_errors=True)
        if code.is_dir():
            shutil.copytree(code, source, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        else:
            source.mkdir(parents=True)
            shutil.copy2(code, source / code.name)
        store.mkdir(parents=True, exist_ok=True)
        # MSYS_NO_PATHCONV: as in the engine (tool/refactor/engine.py, generate_tests), for Git's sh on Windows;
        # the token file relative to the repository, as for the engine (it runs there)
        env = environment() | {"ENV_FILE": str((REPO / ENV_FILE).resolve()), "MSYS_NO_PATHCONV": "1"}
        # Windows looks the program up in the service's own PATH, which may not have Git's sh: found in env's
        program = shutil.which(GENERATOR[0], path=env.get("PATH")) or GENERATOR[0]
        with (store / "generate_many.out").open("w", encoding="utf-8") as log:   # the child keeps its own handle
            process = subprocess.Popen([program, *GENERATOR[1:], str(source), ",".join(modules), str(store),
                                        str(PYNGUIN_SECONDS)],
                                       cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT)
        GENERATIONS[store] = (process, set(modules))
    return True


def generating(store: Path | None, modules: list[str]) -> subprocess.Popen | None:
    """The generation started here that is still making tests for all of ``modules``, or None."""
    with GENERATIONS_LOCK:
        running = GENERATIONS.get(store) if store is not None else None
    if running is None or running[0].poll() is not None or not set(modules) <= running[1]:
        return None
    return running[0]


def stop_generations() -> None:
    """At shutdown: the generations started on the evaluation screen end with the service."""
    with GENERATIONS_LOCK:
        for process, _ in GENERATIONS.values():
            if process.poll() is None:
                process.terminate()
        GENERATIONS.clear()


def not_available(approach: str) -> dict:
    return {"schema_version": 1, "approach": approach, "status": "failed", "modules": [],
            "cost": {"usd": 0.0, "input_tokens": 0, "output_tokens": 0}, "seconds": 0.0,
            "errors": [{"code": "not_available", "message": f"{approach} is not in the engine yet"}], "notes": []}


def evaluation(folder: Path, code: Path) -> dict | None:
    """The engine's measurement in ``folder`` (``evaluation.json`` of tool/analyzer/evaluate.py), with the
    architecture of ``code`` when the measurement has none (an analyzer before #292)."""
    from tool.analyzer import structure  # noqa: PLC0415

    try:
        data = json.loads((folder / "evaluation.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not data.get("architecture") and code.is_dir():
        data["architecture"] = structure.extract(structure.read_code(code))
    return data


def with_structure(result: dict, out: Path) -> dict:
    """``result`` (run_result.json) with ``architecture`` (3.4.1) and ``comparison`` (3.4.2) of the run, when the
    engine measured the code before and after it. Never a reason for the run to fail: without them the screens show
    the means only."""
    from tool.analyzer import compare, structure  # noqa: PLC0415

    try:
        before = evaluation(out / "measure-before", out / "original")
        after = evaluation(out / "measure-after", out / "final")
        if after and after.get("architecture"):
            result = {**result, "architecture": after["architecture"]}
        elif (out / "final").is_dir():
            result = {**result, "architecture": structure.extract(structure.read_code(out / "final"))}
        if before and after:
            result = {**result, "comparison": compare.compare(before, after)}
    except Exception as error:  # noqa: BLE001 - extra fields: the run's result stays as the engine wrote it
        print(f"no architecture or comparison for {out}: {type(error).__name__}: {error}", file=sys.stderr)
    return result


def run(job_id: str) -> None:
    from tool.server import app as svc  # noqa: PLC0415 (the service imports this module)

    job = svc.load_job(job_id)
    submission = svc.load_submission(job["submission_id"])
    submitted = svc.DATA / "submissions" / job["submission_id"]
    source = submitted / "code" if submission.get("kind") == "project" else submitted / submission["filename"]
    findings = submitted / "submission.json"   # Multi-Agent's places: the evaluation (tool/refactor/README.md)
    folder = svc.job_folder(job_id)
    if not svc.docker_running(fresh=True):
        # without Docker every Claude call and test run fails at once and the engine still ends "done" with nothing
        # refactored (16 December, a job started while Docker Desktop was starting); say so instead
        error = {"code": "docker_unavailable", "message": "Docker is not running; start Docker Desktop and try again"}
        svc.update_job(job_id, status="failed", finished_at=svc.now(), error=error)
        svc.emit(job_id, "error", **error)
        svc.emit(job_id, "job_done", status="failed")
        return
    # A job that runs again (after a shutdown or a usage limit) starts clean: an old cancel file would stop the
    # engine at once, and old events.jsonl, run_result.json and tests would be read again (Nisa, review of #258).
    shutil.rmtree(folder / "runs", ignore_errors=True)
    order = job["approaches"]
    results: dict[str, dict] = {}
    keeping = threading.Lock()   # approaches end in parallel: each update must see the others' results

    def keep(approach: str, result: dict) -> None:
        with keeping:
            results[approach] = result
            svc.update_job(job_id, runs=[results[a] for a in order if a in results])

    for approach in order:
        if approach not in AVAILABLE:
            keep(approach, not_available(approach))
            svc.emit(job_id, "run_done", approach=approach, status="failed")
    runnable = [a for a in order if a in AVAILABLE]
    if not runnable:
        return

    def one(approach: str, tests: Path | None, pending: set[str] | None = None,
            generation: subprocess.Popen | None = None) -> tuple[str, dict | None, int, bool]:
        out = folder / "runs" / approach
        out.mkdir(parents=True, exist_ok=True)
        cmd = command(source, approach, job["model"], job["modules"], out, tests, job_id, findings,
                      tests_wait=generation is not None)
        result, code, timed_out = run_engine(svc, job_id, cmd, out, pending, tests, generation)
        if result is not None:
            result = with_structure(result, out)
            keep(approach, result)
        return approach, result, code, timed_out

    # the first approach alone: it generates the tests for all. Each module's "tests ready" goes out as soon as its
    # summary is written, not when the whole approach ends (first real run, 15 Dec: 30-45 s of "Testler üretiliyor"
    # after the tests were there; in a compare job it would last the whole first approach)
    store = tests_store(svc, submission)
    if ready(store, job["modules"]):
        # the same code ran before with this engine: its tests, no generation (the first approach starts at once)
        tests_folder = store
        tests = tests_of(store, job["modules"])
        svc.update_job(job_id, tests=tests)
        for module in job["modules"]:
            svc.emit(job_id, "tests", module=module, status="done", line_coverage=tests[module]["line_coverage"],
                     reused=True)
        first = one(runnable[0], store)
    elif (generation := generating(store, job["modules"])) is not None:
        # started on the evaluation screen and still running: the first approach refactors at once and its stopper
        # waits for the tests as they come (--tests-wait)
        tests_folder = store
        pending = set(job["modules"])
        for module in sorted(pending):
            svc.emit(job_id, "tests", module=module, status="running")
        first = one(runnable[0], store, pending, generation)
        tests = tests_of(store, job["modules"])
        svc.update_job(job_id, tests=tests)
        for module in [m for m in job["modules"] if m in pending]:
            svc.emit(job_id, "tests", module=module, status=tests[module]["status"],
                     line_coverage=tests[module]["line_coverage"])
    else:
        pending = set(job["modules"])
        for module in sorted(pending):
            svc.emit(job_id, "tests", module=module, status="running")
        first = one(runnable[0], None, pending)
        tests_folder = folder / "runs" / runnable[0] / "tests"
        tests = tests_of(tests_folder, job["modules"])
        svc.update_job(job_id, tests=tests)
        for module in [m for m in job["modules"] if m in pending]:   # the ones not reported while it ran
            svc.emit(job_id, "tests", module=module, status=tests[module]["status"],
                     line_coverage=tests[module]["line_coverage"])
        keep_tests(tests_folder, store, job["modules"])
    if settle(svc, job_id, [first]) or len(runnable) == 1:
        return
    # the others side by side, with the same tests
    with ThreadPoolExecutor(max_workers=PARALLEL, thread_name_prefix=f"{job_id}-engine") as pool:
        others = list(pool.map(lambda approach: one(approach, tests_folder), runnable[1:]))
    settle(svc, job_id, others)


def settle(svc, job_id: str, finished: list[tuple[str, dict | None, int, bool]]) -> bool:
    """Turn the engines' endings into the job's status; True when the job must stop here (it is no longer running:
    shutdown, cancel, usage limit, failure or timeout)."""
    if svc.STOP.is_set() or svc.load_job(job_id)["status"] == "cancelled":
        return True  # shutting down (the job runs again at the next start) or cancelled by the user

    def fail(error: dict) -> bool:
        svc.update_job(job_id, status="failed", finished_at=svc.now(), error=error)
        svc.emit(job_id, "error", **error)
        svc.emit(job_id, "job_done", status="failed")
        return True

    for approach, result, code, timed_out in finished:
        if timed_out:
            return fail({"code": "timeout", "message": f"{approach} ran longer than {TIMEOUT_S / 60:.0f} min",
                         "approach": approach})
        if result is None:
            return fail({"code": "engine_failed", "approach": approach,
                         "message": f"the engine wrote no run_result.json (exit code {code})"})
    limited = [result for _, result, _, _ in finished if result["status"] == "waiting_quota"]
    if limited:
        resets = max((r.get("resets_at") or "" for r in limited), default="") or None
        svc.update_job(job_id, status="waiting_quota", resets_at=resets)
        svc.emit(job_id, "status", status="waiting_quota", resets_at=resets)
        return True
    for approach, result, code, _ in finished:
        if result["status"] == "cancelled":
            return fail({"code": "engine_cancelled", "approach": approach,
                         "message": "The engine stopped without a cancel of the job"})
        if result["status"] == "failed":
            return fail((result.get("errors") or [{"code": "engine_failed", "message": f"exit code {code}"}])[0])
    return False


def run_engine(svc, job_id: str, cmd: list[str], out: Path, pending: set[str] | None = None,
               tests: Path | None = None, generation: subprocess.Popen | None = None) -> tuple[dict | None, int, bool]:
    """Start the engine, forward its events, pass a cancel on, stop it after ``TIMEOUT_S``; returns its
    ``run_result.json``, its exit code and whether it timed out. ``pending``: modules whose generated tests are
    awaited (in ``tests``, default the engine's own ``out/tests``); each is reported (and removed) once its summary
    is there. ``generation``: the generation filling ``tests`` outside the engine (``pregenerate``)."""
    events = out / "events.jsonl"
    pending = pending if pending is not None else set()
    deadline = time.monotonic() + TIMEOUT_S
    with (out / "engine.out").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(cmd, cwd=REPO, env=environment(), stdout=log, stderr=subprocess.STDOUT)
        forwarded, cancel_sent, timed_out = 0, False, False
        while True:
            finished = process.poll() is not None
            forwarded = forward(svc, job_id, events, forwarded)
            report_tests(svc, job_id, tests or out / "tests", pending, generation)
            if finished:
                break
            if not timed_out and time.monotonic() > deadline:
                timed_out = True
            if not cancel_sent and (timed_out or svc.STOP.is_set() or svc.load_job(job_id)["status"] == "cancelled"):
                (out / "cancel").write_text("", encoding="utf-8")  # the engine stops its containers itself
                cancel_sent = True
            if timed_out and time.monotonic() > deadline + KILL_AFTER_S:
                process.kill()  # it did not end after the cancel file
                process.wait()
                forward(svc, job_id, events, forwarded)
                break
            time.sleep(POLL_S)
    if timed_out:
        return None, process.returncode, True
    try:
        return json.loads((out / "run_result.json").read_text(encoding="utf-8")), process.returncode, False
    except (OSError, ValueError):
        return None, process.returncode, False


def report_tests(svc, job_id: str, folder: Path, pending: set[str],
                 generation: subprocess.Popen | None = None) -> None:
    """The modules of ``pending`` whose ``summary.json`` is complete: into the job's ``tests`` and out as events.
    A ``generation`` outside the engine that ended without a module's summary gets a failed one written for it, so
    the engine waiting for it (--tests-wait) goes on without tests instead of waiting 10 minutes."""
    if generation is not None and generation.poll() is not None:
        for module in pending:
            summary = folder / module / "summary.json"
            if not summary.is_file():
                summary.parent.mkdir(parents=True, exist_ok=True)
                part = summary.with_name("summary.tmp")
                part.write_text(json.dumps({"status": "failed", "plan": None,
                                            "reason": "the generation ended without tests for this module"}),
                                encoding="utf-8")
                part.replace(summary)
    for module in sorted(pending):
        try:   # written at the end of the module's generation; a half-written file is read at the next poll
            json.loads((folder / module / "summary.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        entry = tests_of(folder, [module])[module]
        svc.update_job(job_id, tests={**(svc.load_job(job_id).get("tests") or {}), module: entry})
        svc.emit(job_id, "tests", module=module, status=entry["status"], line_coverage=entry["line_coverage"])
        pending.discard(module)


def forward(svc, job_id: str, events: Path, done: int) -> int:
    """Pass the engine's new complete lines on to the job's events (the service numbers them itself)."""
    if not events.is_file():
        return done
    lines = events.read_text(encoding="utf-8").split("\n")[:-1]     # the last piece may be half written
    for line in lines[done:]:
        event = json.loads(line)
        name = event.pop("event")
        event.pop("id", None)
        event.pop("at", None)
        svc.emit(job_id, name, **event)
    return len(lines)
