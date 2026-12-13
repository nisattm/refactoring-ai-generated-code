"""Refactoring engine of the tool (Week 8 plan of 9 December, Fatima's part): any Python file or folder, the modules
the user selects, Single or Iterative, a model of choice, generated tests and the public interface as the stopper.

The experiment engine (``experiments/``) is not changed: this module only imports its general parts (the arguments
and the stream of a Claude Code call, the limit and network classification, the cost summary). Nothing here writes
``runs.csv``, the cost log or tags; the tool's results are not part of the Week 7 experiments (plan, risk 10).

Flow of one job (``Job.run``):

1. The input is copied to ``<out>/original`` (never changed) and ``<out>/final`` (the result).
2. The test generation starts in the background on ``original`` (``tool/testgen/generate_many.sh``), unless the tests
   are given (``--tests``) or switched off (``--no-tests``).
3. The analyzer measures ``original`` (5 primary metrics and the smells).
4. The selected modules are refactored wave by wave (``codemap.waves``); the modules of a wave run in parallel, each
   in its own copy of ``final``. Per module at most 3 attempts (K1), each a new Claude session:
   - Single: one call. Iterative: the rounds of the Week 7 module mode (at most 4 calls and 3 rounds that change the
     module; a round that does not pass is reverted, the next prompt gets the fixed sentence and the test feedback).
   - Changes to other files are undone. The stopper waits for the module's generated tests, then runs them and the
     tests of the modules that import it (when they have tests) on the new code, and compares the public interface
     (``signatures.compare``). A failed attempt is undone; the next attempt is told why (``prompts/retry.md``).
   - A passing module is written to ``final``; after 3 failed attempts it stays unchanged (``skipped``).
5. The analyzer measures ``final``; ``result.json``, ``diff.patch`` and the code in ``final`` are the output.

For the service (``docs/tool-api.md``): ``run_result.json`` is the result in the contract's shape (3.4 ``RunResult``,
built by ``runresult.py``), ``events.jsonl`` the progress events (section 4: ``step``, ``module_done``, ``run_done``),
one JSON object per line, written as they happen. A file ``<out>/cancel`` stops the job: the running containers of
the job (label ``refactor-tool-job=<job id>``) are killed and the job ends with status ``cancelled``.
"""

from __future__ import annotations

import concurrent.futures
import datetime
import difflib
import filecmp
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "experiments"))
sys.path.insert(0, str(HERE))              # first: the tool's own modules win over same-named ones of experiments/

import common  # noqa: E402  (experiment engine, imported read-only)
import cost  # noqa: E402
import codemap  # noqa: E402
import runresult  # noqa: E402
import signatures  # noqa: E402

SCHEMA = "refactor-tool-result/0.1"     # provisional until the team fixes the result schema (plan, stage 0)
MODELS = {"sonnet": "claude-sonnet-5-5", "haiku": "claude-haiku-5-5", "opus": "claude-opus-5-5"}
APPROACHES = ("single", "iterative")    # Multi-Agent's light mode is Nisa's part
MAX_ATTEMPTS = 3
MAX_CALLS, MAX_CODE_ROUNDS = common.MAX_CALLS, common.MAX_CODE_ROUNDS
NETWORK_RETRIES, NETWORK_WAIT_S = 3, 60
TESTS_WAIT_S = 600                      # the stopper waits at most this long for a module's generated tests
CALL_TIMEOUT_S = 1800
TESTS_TIMEOUT_S = 300
MAX_LINES = 1000                        # one file (plan, open question: proposal 1,000 lines)
PRIMARY = common.PRIMARY
REVERTED, ACCEPTED = common.REVERTED_TEXT, common.ACCEPTED_TEXT


class ToolError(Exception):
    pass


class LimitReached(Exception):
    """A usage limit cut a call; the job stops with status ``limit`` (the service queues and resumes it)."""

    def __init__(self, message: str, resets_at=None):
        super().__init__(message)
        self.resets_at = resets_at


class Cancelled(Exception):
    """The file ``<out>/cancel`` appeared; the job stops with status ``cancelled``."""


LABEL = "refactor-tool-job"
CANCEL_POLL_S = 2


def now() -> str:
    return common.now()


# --- the outside world: Docker in the tool, fakes in the tests -------------------------------------------------------

class Toolkit:
    def claude(self, job: "Job", work: Path, session: Path, args: list[str], folder: Path) -> dict:
        """Run Claude Code with ``args`` in ``work`` (mounted at /work); write ``stream.jsonl`` and ``stderr.txt`` into
        ``folder``. Returns ``{"exit_code", "timed_out", "wall_s"}``."""
        raise NotImplementedError

    def run_tests(self, job: "Job", code: Path, tests: list[Path], folder: Path) -> dict:
        """Run the test files on ``code`` without network. Returns ``{"ran", "failures": [{"test", "message"}],
        "error"}`` (``error``: the run itself broke)."""
        raise NotImplementedError

    def measure(self, job: "Job", code: Path, folder: Path) -> dict:
        """5 primary metrics and smell counts of ``code``: ``{"primary", "smell_counts", "failures"}``."""
        raise NotImplementedError

    def generate_tests(self, job: "Job", code: Path, names: list[str], out: Path):
        """Start the test generation in the background; returns an object with ``poll()`` (or None)."""
        raise NotImplementedError

    def stop(self, job: "Job") -> None:
        """Stop everything the job still runs (on cancel)."""


class DockerToolkit(Toolkit):
    def __init__(self, image: str = common.DEFAULT_IMAGE, env_file: str = ".env", pynguin_seconds: int = 60):
        self.image, self.env_file, self.pynguin_seconds = image, env_file, pynguin_seconds

    def claude(self, job, work, session, args, folder):
        name = f"tool-{job.job_id}-{uuid.uuid4().hex[:6]}"
        cmd = ["docker", "run", "--rm", "--name", name, "--label", f"{LABEL}={job.job_id}", "--env-file", str(Path(self.env_file).resolve()),
               "-e", "CLAUDE_CONFIG_DIR=/session",
               *[x for k, v in {**common.CLAUDE_ENV, common.COMPACT_ENV: str(common.DEFAULT_COMPACT_WINDOW)}.items()
                 for x in ("-e", f"{k}={v}")],
               "-v", f"{work}:/work", "-v", f"{session}:/session", "-w", "/work", self.image, "claude", *args]
        started, timed_out, code = time.monotonic(), False, None
        with (folder / "stream.jsonl").open("w", encoding="utf-8") as out, \
                (folder / "stderr.txt").open("w", encoding="utf-8") as err:
            try:
                code = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=err, timeout=CALL_TIMEOUT_S,
                                      check=False).returncode
            except subprocess.TimeoutExpired:
                timed_out = True
                subprocess.run(["docker", "kill", name], capture_output=True, check=False)
        return {"exit_code": code, "timed_out": timed_out, "wall_s": round(time.monotonic() - started, 1)}

    def run_tests(self, job, code, tests, folder):
        if not tests:
            return {"ran": 0, "failures": [], "error": None}
        roots = sorted({t.parent for t in tests})
        mounts = [x for i, r in enumerate(roots) for x in ("-v", f"{r}:/tests/{i}:ro")]
        inside = [f"/tests/{roots.index(t.parent)}/{t.name}" for t in tests]
        folder.mkdir(parents=True, exist_ok=True)
        cmd = ["docker", "run", "--rm", "--label", f"{LABEL}={job.job_id}", "--network", "none", "--read-only",
               "--tmpfs", "/tmp",
               "-v", f"{code}:/code:ro", *mounts, "-v", f"{folder}:/out", "-w", "/tmp",
               "-e", "PYTHONPATH=/code", "-e", "PYTHONDONTWRITEBYTECODE=1", self.image,
               "python", "-m", "pytest", *inside, "-q", "-p", "no:cacheprovider", "--junitxml=/out/junit.xml"]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=TESTS_TIMEOUT_S, check=False)
        except subprocess.TimeoutExpired:
            return {"ran": 0, "failures": [], "error": f"the tests did not finish in {TESTS_TIMEOUT_S} s"}
        (folder / "pytest.out").write_text(proc.stdout + proc.stderr, encoding="utf-8")
        return read_junit(folder / "junit.xml", proc.stdout + proc.stderr)

    def measure(self, job, code, folder):
        pkg = folder / "pkg"                    # the analyzer measures a package lms/ (until İlay's general analyzer)
        shutil.rmtree(pkg, ignore_errors=True)
        shutil.copytree(code, pkg / "lms", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (pkg / "lms" / "__init__.py").touch()
        cmd = ["docker", "run", "--rm", "--label", f"{LABEL}={job.job_id}", "--network", "none",
               "-v", f"{REPO}:/repo:ro", "-v", f"{pkg}:/m:ro",
               "-v", f"{folder}:/out", "-w", "/tmp", self.image, "python", "/repo/scripts/analyze.py",
               "--code", "/m", "--out", "/out/analysis", "--label", folder.name, "--code-sha", "tool"]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        (folder / "analyze.out").write_text(proc.stdout + proc.stderr, encoding="utf-8")
        return {**read_analysis(folder / "analysis" / "summary.json"),
                "files": runresult.file_metrics(folder / "analysis")}

    def generate_tests(self, job, code, names, out):
        out.mkdir(parents=True, exist_ok=True)
        log = (out / "generate_many.out").open("w", encoding="utf-8")
        # MSYS_NO_PATHCONV: under Git's sh on Windows, arguments like "-w /tmp" and "-v C:/x:/out" are otherwise
        # rewritten to Windows paths and Docker refuses them (13 December); no effect elsewhere
        env = {**os.environ, "ENV_FILE": str(Path(self.env_file).resolve()), "MSYS_NO_PATHCONV": "1"}
        self.generation = subprocess.Popen(["sh", str(REPO / "tool" / "testgen" / "generate_many.sh"), str(code),
                                            ",".join(names), str(out), str(self.pynguin_seconds)],
                                           stdout=log, stderr=subprocess.STDOUT, env=env)
        return self.generation

    def stop(self, job):
        generation = getattr(self, "generation", None)
        if generation is not None and generation.poll() is None:
            generation.terminate()
        ids = subprocess.run(["docker", "ps", "-q", "--filter", f"label={LABEL}={job.job_id}"],
                             capture_output=True, text=True, check=False).stdout.split()
        if ids:
            subprocess.run(["docker", "kill", *ids], capture_output=True, check=False)


def read_junit(path: Path, output: str = "") -> dict:
    if not path.is_file():
        return {"ran": 0, "failures": [], "error": "no test report: " + output.strip()[-300:]}
    root = ET.parse(path).getroot()
    ran, failures = 0, []
    for case in root.iter("testcase"):
        ran += 1
        problem = case.find("failure")
        problem = problem if problem is not None else case.find("error")
        if problem is not None:
            message = (problem.get("message") or problem.text or "").strip().splitlines()
            failures.append({"test": f"{case.get('classname')}::{case.get('name')}",
                             "message": (message[0] if message else "")[:300]})
    return {"ran": ran, "failures": failures, "error": None}


def read_analysis(path: Path) -> dict:
    if not path.is_file() or not path.stat().st_size:
        return {"primary": dict.fromkeys(PRIMARY), "smell_counts": {}, "failures": ["the analyzer wrote no summary"]}
    summary = json.loads(path.read_text(encoding="utf-8"))
    return {"primary": {k: summary["primary"].get(k) for k in PRIMARY}, "smell_counts": summary.get("smell_counts") or {},
            "failures": [f"{f['tool']}: {f['reason']}" for f in summary.get("failures") or []],
            "seconds": summary.get("duration_s")}


# --- small helpers ---------------------------------------------------------------------------------------------------

def load_prompt(name: str) -> str:
    return (HERE / "prompts" / name).read_text(encoding="utf-8")


def fill(text: str, **values) -> str:
    """The placeholders of the template ``text`` in one pass: braces inside the values (test messages, code in the
    retry note) are left as they are."""
    missing = sorted({key for key in re.findall(r"\{([a-z_]+)\}", text) if key not in values})
    if missing:
        raise ToolError(f"prompt placeholder(s) not filled: {', '.join('{' + k + '}' for k in missing)}")
    return re.sub(r"\{([a-z_]+)\}", lambda m: str(values[m.group(1)]), text)


def copy_code(src: Path, dest: Path) -> None:
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"))


def reset_outside(work: Path, snapshot: Path, keep: str) -> list[str]:
    """Undo every change in ``work`` except to the file ``keep`` (relative path): changed and deleted files come back
    from ``snapshot``, new files are removed. Returns the paths that were undone."""
    undone = []
    have = {p.relative_to(work).as_posix() for p in work.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    want = {p.relative_to(snapshot).as_posix() for p in snapshot.rglob("*") if p.is_file()}
    for rel in sorted(have | want):
        if rel == keep:
            continue
        a, b = work / rel, snapshot / rel
        if rel not in want:
            a.unlink()
            undone.append(rel)
        elif rel not in have or not filecmp.cmp(a, b, shallow=False):
            a.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(b, a)
            undone.append(rel)
    return undone


NO_NEWLINE = "\\ No newline at end of file\n"


def unified_diff(before: str, after: str, path: str) -> str:
    """git's format: a last line without a line end gets its own line and the marker ``\\ No newline at end of
    file``, so that two lines are never glued together (``-x+y``)."""
    lines = difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                 f"a/{path}", f"b/{path}")
    return "".join(line if line.endswith("\n") else line + "\n" + NO_NEWLINE for line in lines)


def diff_stats(patch: str) -> dict:
    lines = patch.splitlines()
    return {"added": sum(1 for x in lines if x.startswith("+") and not x.startswith("+++")),
            "removed": sum(1 for x in lines if x.startswith("-") and not x.startswith("---"))}


def test_feedback(tests: dict, interface: dict) -> str:
    """What the next round or attempt is told: failing tests with their first message line, the changed public
    names, a broken test run. Behaviour only, never a metric."""
    parts = []
    if tests.get("error"):
        parts.append(f"The tests could not run: {tests['error']}")
    if tests.get("failures"):
        parts.append("Tests that passed on the original code and fail now:\n"
                     + "\n".join(f"- {f['test']}: {f['message']}" for f in tests["failures"][:30]))
    if interface.get("changed"):
        parts.append("The public interface of the module changed:\n"
                     + "\n".join(f"- {line}" for line in interface["changed"][:30]))
    return "\n\n".join(parts)


# --- the job ---------------------------------------------------------------------------------------------------------

class Job:
    def __init__(self, source: Path, out: Path, approach: str = "single", model: str = "sonnet",
                 selected: list[str] | None = None, tests: Path | None = None, generate: bool = True,
                 effort: str = common.DEFAULT_EFFORT, parallel: int = 3, toolkit: Toolkit | None = None,
                 job_id: str | None = None, log=print):
        if approach not in APPROACHES:
            raise ToolError(f"approach must be one of {', '.join(APPROACHES)}")
        if model not in MODELS and model not in MODELS.values():
            raise ToolError(f"model must be one of {', '.join(MODELS)}")
        self.source, self.out = Path(source).resolve(), Path(out).resolve()
        self.approach, self.model = approach, MODELS.get(model, model)
        self.selected, self.effort, self.parallel = selected, effort, max(1, parallel)
        self.tests_root = Path(tests).resolve() if tests else self.out / "tests"
        self.generate = generate and tests is None
        self.toolkit = toolkit or DockerToolkit()
        self.job_id = job_id or time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        self.log, self.lock = log, threading.Lock()
        self.record: dict = {}
        self.calls: list[dict] = []
        self.event_count = 0
        self.attempt_of: dict[str, int] = {}
        self.cancelled = threading.Event()
        self.generation = None
        self.candidate_threads: dict[str, list[threading.Thread]] = {}

    # -- recording
    def event(self, text: str) -> None:
        with self.lock:
            self.record.setdefault("events", []).append(f"{now()} {text}")
        self.log(f"[{time.strftime('%H:%M:%S')}] {text}")

    def emit(self, event: str, **data) -> None:
        """One progress event for the service (docs/tool-api.md, section 4) in ``events.jsonl``."""
        with self.lock:
            self.event_count += 1
            line = json.dumps({"id": self.event_count, "event": event, "at": now(), **data}, ensure_ascii=False)
            with (self.out / "events.jsonl").open("a", encoding="utf-8") as f:
                f.write(line + "\n")

    def step(self, name: str, step: str) -> None:
        self.emit("step", approach=self.approach, module=name, step=step, attempt=self.attempt_of.get(name, 1))

    def check_cancel(self) -> None:
        if self.cancelled.is_set() or (self.out / "cancel").exists():
            self.cancelled.set()
            raise Cancelled("cancelled by the user")

    def watch_cancel(self, finished: threading.Event) -> None:
        while not finished.wait(CANCEL_POLL_S):
            if (self.out / "cancel").exists():
                self.cancelled.set()
                self.event("cancel requested: stopping the running containers")
                self.toolkit.stop(self)
                return

    def save(self) -> None:
        with self.lock:
            common.write_json(self.out / "result.json", self.record)

    # -- input
    def prepare(self) -> tuple[list[dict], list[dict]]:
        if not self.source.exists():
            raise ToolError(f"{self.source} does not exist")
        self.out.mkdir(parents=True, exist_ok=True)
        original = self.out / "original"
        if self.source.is_file():
            if self.source.suffix != ".py":
                raise ToolError("only Python files (.py) are supported")
            shutil.rmtree(original, ignore_errors=True)
            original.mkdir(parents=True)
            shutil.copy2(self.source, original / self.source.name)
        else:
            copy_code(self.source, original)
        copy_code(original, self.out / "final")
        found = codemap.discover(original)
        if not found:
            raise ToolError("no Python module found")
        names = {m["name"] for m in found}
        chosen = self.selected or [m["name"] for m in found]
        unknown = [n for n in chosen if n not in names]
        if unknown:
            raise ToolError(f"unknown module(s): {', '.join(unknown)} (found: {', '.join(sorted(names))})")
        problems = []
        for m in found:
            if m["name"] not in chosen:
                continue
            text = (original / m["path"]).read_text(encoding="utf-8")
            m["lines"] = len(text.splitlines())
            try:
                signatures.interface(text)
            except SyntaxError as error:
                problems.append(f"{m['path']} does not parse: {error.msg} (line {error.lineno})")
            if m["lines"] > MAX_LINES:
                problems.append(f"{m['path']} has {m['lines']} lines (at most {MAX_LINES})")
        if problems:
            raise ToolError("; ".join(problems))
        return [m for m in found if m["name"] in chosen], found

    # -- run
    def run(self) -> dict:
        started = time.monotonic()
        try:
            selected, found = self.prepare()
        except ToolError as error:
            self.out.mkdir(parents=True, exist_ok=True)
            self.record = {"schema": SCHEMA, "job_id": self.job_id, "status": "error", "reasons": [str(error)],
                           "model": self.model}
            self.save()
            self.write_run_result({}, {})
            self.emit("run_done", approach=self.approach, status="failed")
            return self.record
        edges = codemap.import_edges(self.out / "original", found)
        by_importer = codemap.importers(edges)
        order = codemap.waves([m["name"] for m in selected], edges)
        self.record = {
            "schema": SCHEMA, "job_id": self.job_id, "status": "running", "reasons": [],
            "approach": self.approach, "model": self.model, "effort": self.effort, "started_at": now(),
            "input": {"kind": "file" if self.source.is_file() else "folder", "name": self.source.name,
                      "modules_found": [m["name"] for m in found], "modules_selected": [m["name"] for m in selected],
                      "lines_selected": sum(m["lines"] for m in selected)},
            "order": {"waves": order, "imports": {k: sorted(v) for k, v in edges.items() if v}},
            "tests": {"source": "given" if not self.generate else "generated", "folder": str(self.tests_root),
                      "modules": {}},
            "modules": {m["name"]: {"path": m["path"], "lines": m["lines"], "result": "waiting", "attempts": []}
                        for m in selected},
            "metrics": {}, "time": {}, "cost": {}, "calls": self.calls, "events": [],
            "output": {"code": str(self.out / "final"), "diff": str(self.out / "diff.patch")},
        }
        self.save()
        finished = threading.Event()
        threading.Thread(target=self.watch_cancel, args=(finished,), daemon=True).start()
        generation = None
        if self.generate:
            self.event(f"test generation started for {', '.join(m['name'] for m in selected)}")
            generation = self.toolkit.generate_tests(self, self.out / "original", [m["name"] for m in selected],
                                                     self.tests_root)
            self.generation = generation
        t0 = time.monotonic()
        self.record["metrics"]["before"] = self.toolkit.measure(self, self.out / "original", self.out / "measure-before")
        measure_s = time.monotonic() - t0
        self.event(f"measured the original code: {self.record['metrics']['before']['primary']}")
        try:
            for i, wave in enumerate(order, 1):
                self.check_cancel()
                self.event(f"wave {i} of {len(order)}: {', '.join(wave)}")
                snapshot = self.out / "waves" / f"w{i}"
                copy_code(self.out / "final", snapshot)
                with concurrent.futures.ThreadPoolExecutor(max_workers=self.parallel) as pool:
                    futures = {pool.submit(self.module, name, {m["name"]: m for m in selected}[name], snapshot,
                                           sorted(by_importer.get(name, set()))): name
                               for name in wave}
                    for future in concurrent.futures.as_completed(futures):
                        future.result()
                self.save()
            self.record["status"] = "done"
        except LimitReached as error:
            self.record["status"] = "limit"
            self.record["resets_at"] = error.resets_at
            self.record["reasons"].append(str(error))
            self.event(f"stopped by a usage limit: {error}")
        except Cancelled as error:
            self.record["status"] = "cancelled"
            self.record["reasons"].append(str(error))
            self.event("cancelled")
        except Exception as error:  # noqa: BLE001 - a bug must still end in a run_result.json
            self.record["status"] = "crashed"
            self.record["reasons"].append(f"{type(error).__name__}: {error}")
            self.event(f"stopped by an error: {type(error).__name__}: {error}")
        for thread in [t for threads in self.candidate_threads.values() for t in threads]:
            thread.join()
        stop = {"cancelled": "cancelled", "crashed": "internal"}.get(self.record["status"], "limit")
        for entry in self.record["modules"].values():
            if entry["result"] in ("waiting", "running"):
                entry["stop_reason"] = stop
        if self.record["status"] == "cancelled":
            self.record["metrics"]["after"] = {"primary": dict.fromkeys(PRIMARY), "smell_counts": {}, "files": {},
                                               "failures": ["not measured: the job was cancelled"]}
        else:
            t0 = time.monotonic()
            self.record["metrics"]["after"] = self.toolkit.measure(self, self.out / "final", self.out / "measure-after")
            measure_s += time.monotonic() - t0
        finished.set()
        before, after = self.record["metrics"]["before"]["primary"], self.record["metrics"]["after"]["primary"]
        self.record["metrics"]["delta"] = {k: (round(after[k] - before[k], 4) if isinstance(after.get(k), (int, float))
                                              and isinstance(before.get(k), (int, float)) else None) for k in PRIMARY}
        if generation is not None and generation.poll() is None:
            self.record["reasons"].append("the test generation was still running at the end")
        for name in self.record["modules"]:
            files, summary = self.tests_of(name)
            self.record["tests"]["modules"][name] = {"files": [f.relative_to(self.tests_root).as_posix() for f in files],
                                                     "summary": summary}
        patch = "".join(self.record["modules"][n].get("diff", "") for n in sorted(self.record["modules"]))
        (self.out / "diff.patch").write_text(patch, encoding="utf-8")
        diffs, codes = {}, {}
        for name, entry in self.record["modules"].items():
            diffs[name] = entry.pop("diff", "")
            codes[name] = (self.out / "final" / entry["path"]).read_text(encoding="utf-8")
        self.record["time"] = {
            "total_s": round(time.monotonic() - started, 1),
            "claude_s": round(sum(c["wall_s"] for c in self.calls), 1),
            "tests_s": round(sum(a.get("tests_s", 0) for e in self.record["modules"].values() for a in e["attempts"]), 1),
            "tests_wait_s": round(sum(e.get("tests_wait_s", 0) for e in self.record["modules"].values()), 1),
            "measure_s": round(measure_s, 1)}
        self.record["cost"] = {
            "usd": round(sum(c["usd"] or 0 for c in self.calls), 4),
            **{k: sum(c["tokens"].get(k) or 0 for c in self.calls) for k in
               ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")}}
        self.record["finished_at"] = now()
        self.save()
        run = self.write_run_result(diffs, codes)
        self.event(f"job {self.record['status']}: " + ", ".join(f"{n} {e['result']}"
                                                                 for n, e in self.record["modules"].items()))
        self.emit("run_done", approach=self.approach, status=run["status"])
        return self.record

    def write_run_result(self, diffs: dict, codes: dict) -> dict:
        run = runresult.build(self.record, diffs, self.approach, runresult.versions(HERE), codes)
        common.write_json(self.out / "run_result.json", run)
        return run

    # -- tests of a module
    def tests_of(self, name: str) -> tuple[list[Path], dict | None]:
        folder = self.tests_root / name
        stem = name.replace(".", "_")
        files = [f for f in (folder / "stable" / f"test_{stem}.py", folder / "claude" / "stable" / f"test_{stem}_claude.py")
                 if f.is_file() and f.stat().st_size]
        summary = None
        try:
            summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        return files, summary

    def wait_for_tests(self, names: list[str]) -> float:
        """Wait until the generation has finished for ``names`` (its summary.json parses); at most TESTS_WAIT_S."""
        started, told = time.monotonic(), False
        while True:
            pending = [n for n in names if n in self.record["modules"] and self.tests_of(n)[1] is None]
            if not pending or not self.generate:
                return time.monotonic() - started
            if not told:
                self.step(names[0], "waiting_tests")
                told = True
            self.check_cancel()
            if self.generation is not None and self.generation.poll() is not None:
                note = (f"the test generation ended without tests for {', '.join(pending)} "
                        f"(see {', '.join(n + '.log' for n in pending)} in {self.tests_root})")
                with self.lock:
                    if note not in self.record["reasons"]:
                        self.record["reasons"].append(note)
                self.event(note + "; going on without")
                return time.monotonic() - started
            if time.monotonic() - started > TESTS_WAIT_S:
                self.event(f"no generated tests after {TESTS_WAIT_S} s for {', '.join(pending)}; going on without")
                return time.monotonic() - started
            common.SLEEP(5)

    def check(self, name: str, entry: dict, snapshot: Path, candidate: str, importers: list[str], folder: Path) -> dict:
        """The stopper on ``candidate`` (the new text of the module): the module's tests and its importers' tests on
        the snapshot with the module replaced, and the public interface against the original."""
        self.check_cancel()
        self.step(name, "stopper")
        tree = folder / "check"
        copy_code(snapshot, tree)
        (tree / entry["path"]).write_text(candidate, encoding="utf-8")
        original = (self.out / "original" / entry["path"]).read_text(encoding="utf-8")
        interface = signatures.compare(original, candidate)
        files = [f for n in [name, *importers] for f in self.tests_of(n)[0]]
        t0 = time.monotonic()
        tests = self.toolkit.run_tests(self, tree, files, folder / "tests")
        took = time.monotonic() - t0
        shutil.rmtree(tree, ignore_errors=True)
        ok = not tests.get("error") and not tests.get("failures") and not interface["changed"]
        return {"ok": ok, "tests": {"files": len(files), **tests}, "interface": interface, "tests_s": round(took, 1),
                "feedback": "" if ok else test_feedback(tests, interface)}

    # -- one module
    def module(self, name: str, info: dict, snapshot: Path, importers: list[str]) -> None:
        entry = self.record["modules"][name]
        entry["result"] = "running"
        started = time.monotonic()
        try:
            self.module_attempts(name, entry, info, snapshot, importers)
            for thread in self.candidate_threads.get(name, []):     # candidate_metrics before module_done
                thread.join()
        finally:
            entry["seconds"] = {
                "stopper": round(sum(a.get("tests_s", 0) for a in entry["attempts"]), 1),
                "waiting_tests": round(entry.get("tests_wait_s", 0), 1),
                "total": round(time.monotonic() - started, 1)}
        outcome, _ = runresult.module_reason(entry)
        self.emit("module_done", approach=self.approach, module=name, outcome=outcome)

    def module_attempts(self, name: str, entry: dict, info: dict, snapshot: Path, importers: list[str]) -> None:
        start_text = (snapshot / info["path"]).read_text(encoding="utf-8")
        retry = ""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            self.check_cancel()
            self.attempt_of[name] = attempt
            if attempt > 1:
                self.step(name, "retry")
            folder = self.out / "modules" / name / f"a{attempt}"
            work, session = folder / "code", folder / "session"
            copy_code(snapshot, work)
            shutil.rmtree(session, ignore_errors=True)
            session.mkdir(parents=True)
            self.event(f"{name}: attempt {attempt}")
            runner = self.single if self.approach == "single" else self.iterative
            outcome = runner(name, entry, info, snapshot, work, folder, importers, attempt, retry)
            outcome["attempt"] = attempt
            entry["attempts"].append({k: v for k, v in outcome.items() if k != "text"})
            if outcome["status"] == "no_change":
                entry["result"] = "no_change"
                self.event(f"{name}: nothing changed")
                return
            if outcome["status"] == "passed":
                text = outcome["text"]
                (self.out / "final" / info["path"]).write_text(text, encoding="utf-8")
                entry["diff"] = unified_diff(start_text, text, info["path"])
                entry["lines_changed"] = diff_stats(entry["diff"])
                entry["result"] = "passed"
                self.event(f"{name}: attempt {attempt} passed")
                return
            retry = outcome.get("feedback") or "; ".join(outcome.get("reasons") or [])
            self.event(f"{name}: attempt {attempt} failed: {'; '.join(outcome.get('reasons') or [])}")
        entry["result"] = "skipped"
        self.event(f"{name}: left unchanged after {MAX_ATTEMPTS} attempts")

    def candidate(self, name: str, info: dict, snapshot: Path, text: str, round_: int | None, folder: Path) -> None:
        """The unverified result of an attempt or round, before the stopper: ``candidate`` at once (diff against the
        original module, public interface), ``candidate_metrics`` after a measurement that runs while the stopper
        waits for the tests."""
        original = (self.out / "original" / info["path"]).read_text(encoding="utf-8")
        diff = unified_diff(original, text, info["path"])
        interface = signatures.compare(original, text)
        where = {"approach": self.approach, "module": name, "attempt": self.attempt_of.get(name, 1), "round": round_}
        self.emit("candidate", **where, diff=diff, lines_changed=diff_stats(diff),
                  signature_check={"ok": not interface["changed"], "changed": interface["changed"]})

        def measure() -> None:
            tree = folder / "candidate"
            copy_code(snapshot, tree)
            (tree / info["path"]).write_text(text, encoding="utf-8")
            try:
                if self.cancelled.is_set():
                    return
                measured = self.toolkit.measure(self, tree, folder / "candidate-measure")
                before = ((self.record["metrics"].get("before") or {}).get("files") or {}).get(info["path"], {})
                after = (measured.get("files") or {}).get(info["path"], {})
                worse = runresult.worse_metrics(before.get("primary"), after.get("primary"))
                self.emit("candidate_metrics", **where, before=before.get("primary"), after=after.get("primary"),
                          smells_before=before.get("smell_counts"), smells_after=after.get("smell_counts"),
                          warnings=["metrics_worse"] if worse else [], worse_metrics=worse)
            except Exception as error:  # noqa: BLE001 - a preview must never stop the job
                self.event(f"{name}: candidate not measured: {type(error).__name__}: {error}")
            finally:
                shutil.rmtree(tree, ignore_errors=True)

        thread = threading.Thread(target=measure, daemon=True)
        with self.lock:
            self.candidate_threads.setdefault(name, []).append(thread)
        thread.start()

    def first_prompt(self, kind: str, info: dict, attempt: int, retry: str) -> str:
        text = fill(load_prompt(kind), module_name=info["name"], module_paths=info["path"])
        if attempt > 1 and retry:
            text = fill(load_prompt("retry.md"), attempt=attempt, retry_feedback=retry.rstrip("\n")) + "\n\n" + text
        return text

    def single(self, name, entry, info, snapshot, work, folder, importers, attempt, retry) -> dict:
        call = self.call(name, work, folder, self.first_prompt("single.md", info, attempt, retry), None)
        if call["status"] != "ok":
            return {"status": "failed", "calls": [call["number"]], "reasons": call["invalid"] or [call["status"]],
                    "reason": call_reason(call)}
        undone = reset_outside(work, snapshot, info["path"])
        text = (work / info["path"]).read_text(encoding="utf-8")
        if text == (snapshot / info["path"]).read_text(encoding="utf-8"):
            return {"status": "no_change", "calls": [call["number"]], "outside_undone": undone}
        self.candidate(name, info, snapshot, text, None, folder)
        entry["tests_wait_s"] = entry.get("tests_wait_s", 0) + self.wait_for_tests([name, *importers])
        result = self.check(name, entry, snapshot, text, importers, folder)
        return {"status": "passed" if result["ok"] else "failed", "calls": [call["number"]], "text": text,
                "outside_undone": undone, "tests": result["tests"], "interface": result["interface"],
                "tests_s": result["tests_s"], "feedback": result["feedback"],
                "reasons": [] if result["ok"] else ["the stopper failed"],
                "reason": None if result["ok"] else stopper_reason(result)}

    def iterative(self, name, entry, info, snapshot, work, folder, importers, attempt, retry) -> dict:
        start = (snapshot / info["path"]).read_text(encoding="utf-8")
        accepted, feedback, sentence, session_id = start, "", "", None
        calls, rounds, tests_s, last_ok, undone_all = [], [], 0.0, True, []
        while len(calls) < MAX_CALLS:
            k = len(calls) + 1
            if k == 1:
                prompt = self.first_prompt("iterative-round-1.md", info, attempt, retry)
            else:
                prompt = fill(load_prompt("iterative-round-n.md"), module_name=info["name"], module_paths=info["path"],
                              round=k, max_rounds=MAX_CALLS, feedback=feedback, reverted=sentence)
            call = self.call(name, work, folder, prompt, session_id)
            calls.append(call["number"])
            if call["status"] != "ok":
                return {"status": "failed", "calls": calls, "rounds": rounds, "reasons": call["invalid"] or [call["status"]],
                        "reason": call_reason(call)}
            session_id = call["session_id"] or session_id
            undone_all += reset_outside(work, snapshot, info["path"])
            text = (work / info["path"]).read_text(encoding="utf-8")
            if text != accepted:
                self.candidate(name, info, snapshot, text, len(rounds) + 1, folder / f"r{len(rounds) + 1}")
                entry["tests_wait_s"] = entry.get("tests_wait_s", 0) + self.wait_for_tests([name, *importers])
                result = self.check(name, entry, snapshot, text, importers, folder / f"r{len(rounds) + 1}")
                tests_s += result["tests_s"]
                rounds.append({"round": len(rounds) + 1, "call": call["number"], "accepted": result["ok"],
                               "tests": result["tests"], "interface": result["interface"]})
                last_ok = result["ok"]
                if result["ok"]:
                    accepted, sentence, feedback = text, ACCEPTED, ""
                else:
                    (work / info["path"]).write_text(accepted, encoding="utf-8")
                    sentence, feedback = REVERTED, result["feedback"]
            if len(rounds) >= MAX_CODE_ROUNDS or (k >= 2 and call["done"] and last_ok):
                break
        out = {"calls": calls, "rounds": rounds, "outside_undone": undone_all, "tests_s": round(tests_s, 1)}
        if accepted == start:
            failed = [r for r in rounds if not r["accepted"]]
            if failed:       # every round that changed code failed: a failed attempt, told why
                last = failed[-1]
                return {**out, "status": "failed", "reasons": ["no round passed the stopper"],
                        "feedback": test_feedback(last["tests"], last["interface"]), "reason": stopper_reason(last)}
            return {**out, "status": "no_change"}
        return {**out, "status": "passed", "text": accepted}

    # -- one Claude call
    def call(self, name: str, work: Path, folder: Path, prompt: str, session_id: str | None) -> dict:
        tries = 0
        while True:
            self.check_cancel()
            self.step(name, "refactor")
            with self.lock:
                number = len(self.calls) + 1
                self.calls.append({"number": number, "module": name, "wall_s": 0.0, "usd": None, "tokens": {},
                                   "status": "running"})
            call_folder = folder / "calls" / f"call-{number}"
            call_folder.mkdir(parents=True, exist_ok=True)
            (call_folder / "prompt.md").write_text(prompt, encoding="utf-8")
            args = common.claude_args(prompt, self.effort, session_id)
            args[args.index("--model") + 1] = self.model
            self.event(f"{name}: call {number} started")
            ran = self.toolkit.claude(self, work, folder / "session", args, call_folder)
            self.check_cancel()
            parsed = common.parse_stream((call_folder / "stream.jsonl").read_text(encoding="utf-8", errors="replace"))
            stderr = (call_folder / "stderr.txt").read_text(encoding="utf-8", errors="replace") \
                if (call_folder / "stderr.txt").is_file() else ""
            status, invalid = classify(parsed, stderr, self.model)
            if ran.get("timed_out"):
                status, invalid = "error", [f"the call did not finish in {CALL_TIMEOUT_S} s"]
            result = parsed["result"] or {}
            summary = cost.summarize(result, self.model) if result else {}
            with self.lock:
                previous = [c for c in self.calls if c.get("session_id") and c.get("session_id") == result.get("session_id")
                            and c.get("summary_raw")]
            share = common.per_call(summary, previous[-1]["summary_raw"] if previous else None) if summary else {}
            record = {"number": number, "module": name, "started_at": now(), "wall_s": ran.get("wall_s", 0.0),
                      "status": status, "invalid": invalid, "timed_out": bool(ran.get("timed_out")),
                      "session_id": result.get("session_id") or (parsed["init"] or {}).get("session_id"),
                      "done": common.said_done(parsed["final_text"]), "num_turns": result.get("num_turns"),
                      "usd": share.get("usd") if isinstance(share.get("usd"), (int, float)) else None,
                      "tokens": {k: share.get(k) for k in common.TOKEN_KEYS}, "summary_raw": summary,
                      "rate_limit": parsed["rate_limit"]}
            with self.lock:
                self.calls[number - 1] = record
            self.event(f"{name}: call {number} {status}, {record['wall_s']} s")
            if status == "limit":
                resets_at = common.limit_info(parsed["rate_limit"]).get("resets_at")
                if isinstance(resets_at, (int, float)):
                    resets_at = datetime.datetime.fromtimestamp(resets_at, datetime.timezone.utc).isoformat()
                raise LimitReached(f"usage limit in module {name}, call {number}: {resets_at}", resets_at)
            if status == "network" and tries < NETWORK_RETRIES:
                tries += 1
                self.event(f"{name}: the API server could not be reached; again in {NETWORK_WAIT_S} s "
                           f"({tries} of {NETWORK_RETRIES})")
                common.SLEEP(NETWORK_WAIT_S)
                continue
            return record


def call_reason(call: dict) -> str:
    return "timeout" if call.get("timed_out") else "call_error"


def stopper_reason(check: dict) -> str:
    return "signature_changed" if (check.get("interface") or {}).get("changed") else "tests_failed"


def classify(parsed: dict, stderr: str, model: str) -> tuple[str, list[str]]:
    """``ok``, ``limit``, ``network`` or ``error`` and the reasons, with the experiments' patterns; the tool checks the
    model it asked for and the tool list (Read, Edit, Write, Glob, Grep: no shell)."""
    init, result = parsed["init"], parsed["result"]
    if result is None:
        if common.LIMIT_PATTERN.search(stderr or ""):
            return "limit", []
        if common.NETWORK_PATTERN.search(stderr or ""):
            return "network", ["the API server could not be reached"]
        return "error", ["the call did not finish (no result event): " + (stderr or "").strip()[-200:]]
    text = " ".join(str(result.get(k) or "") for k in ("result", "terminal_reason", "subtype"))
    if result.get("is_error") or result.get("subtype") != "success":
        if result.get("api_error_status") == 429 or common.LIMIT_PATTERN.search(text):
            return "limit", []
        if result.get("api_error_status") == 529 or common.NETWORK_PATTERN.search(text):
            return "network", [f"call returned an error: {text.strip()[:200]}"]
        return "error", [f"call returned an error: {text.strip()[:200]}"]
    invalid = []
    if init is not None:
        if sorted(init.get("tools") or []) != sorted(common.TOOLS):
            invalid.append(f"tool list is not {','.join(common.TOOLS)}: {','.join(init.get('tools') or [])}")
        if init.get("model") and init.get("model") != model:
            invalid.append(f"model {init.get('model')} (asked for {model})")
    return ("error" if invalid else "ok"), invalid
