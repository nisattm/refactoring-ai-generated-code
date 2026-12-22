"""Python code from a UML class diagram (#295): the engine behind "UML'den kod" (docs/tool-api.md 2.3).

    python tool/umlgen/generate.py <diagram file> --out <folder> [--model sonnet|haiku|opus] [--filename library.py]
                                   [--env-file .env] [--image refactoring-env] [--job-id ID] [--effort high]

The diagram is a Mermaid ``classDiagram`` or a PlantUML class diagram. Claude Code writes one module from it, in a
container like the refactoring engine's calls (``tool/refactor/engine.py``, whose call, limit, network retry and
cancel handling this reuses). After every attempt the engine checks, without Claude:

1. the file is there and parses (``ast``);
2. it imports, in a container without network (``import <module>`` as a test);
3. it matches the diagram: classes, fields, methods, inheritance and relations by name (``conformance.py``, the
   screen's count until İlay's #294).

An attempt that misses any of these is answered in the same session with what is missing, at most ``MAX_ATTEMPTS``
attempts in all. The result is the best attempt that parses and imports (the highest conformance; the earlier one on
a tie), even when it does not match the diagram fully: the screen shows what is missing.

Output in ``--out``: ``result.json`` (the ``UmlJob`` fields of 2.3: ``status``, ``attempt``, ``uml``, ``format``,
``model``, ``generated`` {``filename``, ``code``}, ``architecture`` (3.4.1), ``conformance``, ``error``; plus
``attempts[]``, ``cost``, ``seconds``), written after every attempt; ``generated/<filename>``; ``events.jsonl``
(``step``: ``generate``, ``check``, ``retry``; ``run_done``); every call's prompt and stream under ``attempts/``.
An empty file ``<out>/cancel`` stops the job. Exit codes: 0 done, 2 input error, 3 error in the engine, 4 no attempt
gave code that parses and imports, 5 usage limit, 6 cancelled.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "refactor"))

import codearch  # noqa: E402
import conformance as conformance_  # noqa: E402
import diagram as diagram_  # noqa: E402
import engine  # noqa: E402

common = engine.common
SCHEMA = "uml-job/0.1"
MAX_ATTEMPTS = 3
MAX_UML_CHARS = 50_000
NAME = "uml"            # the job's one "module" in the engine's records and events
IMPORT_TEST = "test_uml_import.py"


class UmlJob(engine.Job):
    def __init__(self, source: Path, out: Path, model: str = "sonnet", filename: str = "generated.py",
                 effort: str = common.DEFAULT_EFFORT, toolkit: engine.Toolkit | None = None, job_id: str | None = None,
                 log=print):
        super().__init__(source, out, approach="single", model=model, effort=effort, toolkit=toolkit,
                         job_id=job_id, log=log, generate=False)
        self.model_alias = model if model in engine.MODELS else next(
            (k for k, v in engine.MODELS.items() if v == model), model)
        self.filename = filename
        self.result: dict = {}

    def step(self, name: str, step: str) -> None:
        """The engine's ``refactor`` step of a call is ``generate`` here."""
        self.emit("step", module=name, step="generate" if step == "refactor" else step,
                  attempt=self.attempt_of.get(name, 1))

    def save(self) -> None:
        common.write_json(self.out / "result.json", self.result)

    def finish(self, status: str, error: dict | None = None) -> dict:
        calls = [c for c in self.calls if c.get("status") != "running"]
        self.result.update(status=status, error=error, cost=cost_of(calls),
                           seconds=round(time.monotonic() - self.started, 1), finished_at=engine.now())
        self.save()
        self.emit("run_done", status=status)
        self.event(f"job {status}" + (f": {error['message']}" if error else ""))
        return self.result

    # -- the run
    def run(self) -> dict:
        self.started = time.monotonic()
        self.out.mkdir(parents=True, exist_ok=True)
        threading_done = threading.Event()
        threading.Thread(target=self.watch_cancel, args=(threading_done,), daemon=True).start()
        try:
            return self.attempts()
        except engine.LimitReached as error:
            self.result["resets_at"] = error.resets_at
            return self.finish("waiting_quota", {"code": "limit", "message": str(error)})
        except engine.Cancelled as error:
            return self.finish("cancelled", {"code": "cancelled", "message": str(error)})
        except Exception as error:  # noqa: BLE001 - a bug must still end in a result.json
            (self.out / "traceback.txt").write_text(traceback.format_exc(), encoding="utf-8")
            return self.finish("failed", {"code": "internal", "message": f"{type(error).__name__}: {error}"})
        finally:
            threading_done.set()

    def attempts(self) -> dict:
        text = self.source.read_text(encoding="utf-8", errors="replace")
        read = diagram_.parse(text)
        self.result = {"schema": SCHEMA, "job_id": self.job_id, "status": "running", "attempt": 0, "uml": text,
                       "format": read["format"], "model": self.model_alias, "generated": None, "architecture": None,
                       "conformance": None, "error": None, "diagram": read["architecture"],
                       "diagram_problems": read["problems"], "attempts": [], "started_at": engine.now()}
        problem = input_problem(text, read, self.filename)
        if problem:
            return self.finish("failed", {"code": "invalid_input", "message": problem})
        self.save()
        work, module = self.out / "work", Path(self.filename).stem
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        session, feedback, best = None, "", None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            self.check_cancel()
            self.attempt_of[NAME] = attempt
            if attempt > 1:
                self.step(NAME, "retry")
            template = "generate.md" if session is None else "retry.md"
            prompt = engine.fill((HERE / "prompts" / template).read_text(encoding="utf-8"),
                                 filename=self.filename, format=read["format"], uml=text.strip(), attempt=attempt,
                                 max_attempts=MAX_ATTEMPTS, problems=feedback)
            folder = self.out / "attempts" / f"a{attempt}"
            # one folder for the calls, so that a retry resumes the same session (CLAUDE_CONFIG_DIR, as Iterative)
            call = self.call(NAME, work, self.out / "claude", prompt, session)
            entry = {"attempt": attempt, "call": call["number"], "call_status": call["status"],
                     "call_problems": call["invalid"]}
            if call["status"] != "ok":
                session, feedback = None, ""   # a call that did not work: the next attempt starts afresh
                self.result["attempts"].append(entry)
                self.save()
                continue
            session = call["session_id"]
            self.step(NAME, "check")
            entry.update(self.check(work, module, folder))
            self.result["attempts"].append(entry)
            if entry["usable"] and (best is None or entry["score"] > best["score"]):
                best = entry
                snapshot = folder / "code"
                snapshot.mkdir(parents=True, exist_ok=True)
                shutil.copy2(work / self.filename, snapshot / self.filename)
                self.result.update(attempt=attempt, generated={"filename": self.filename, "code": entry.pop("code")},
                                   architecture=entry.pop("architecture"), conformance=entry.pop("conformance"))
            else:
                for key in ("code", "architecture", "conformance"):
                    entry.pop(key, None)
            self.save()
            if entry["usable"] and not entry["missing"]:
                break
            feedback = problems_text(entry)
        if best is None:
            return self.finish("failed", {"code": "no_valid_code",
                                          "message": f"none of the {MAX_ATTEMPTS} attempts gave code that parses and "
                                                     "imports; see attempts[]"})
        (self.out / "generated").mkdir(exist_ok=True)
        (self.out / "generated" / self.filename).write_text(self.result["generated"]["code"], encoding="utf-8",
                                                             newline="")
        return self.finish("done")

    def check(self, work: Path, module: str, folder: Path) -> dict:
        """Parse, import and conformance of the file Claude wrote; nothing is run but the import."""
        path = work / self.filename
        out = {"usable": False, "syntax_error": None, "import_error": None, "score": None, "missing": [],
               "extra": [], "other_files": sorted(p.name for p in work.iterdir() if p.name != self.filename)}
        if not path.is_file():
            out["syntax_error"] = f"{self.filename} was not written"
            return out
        code = path.read_text(encoding="utf-8", errors="replace")
        try:
            architecture = codearch.architecture(code, module)
        except SyntaxError as error:
            out["syntax_error"] = f"line {error.lineno}: {error.msg}"
            return out
        tests = folder / "import-check"
        tests.mkdir(parents=True, exist_ok=True)
        (tests / IMPORT_TEST).write_text(
            f"import importlib\n\n\ndef test_import():\n    importlib.import_module({module!r})\n", encoding="utf-8")
        ran = self.toolkit.run_tests(self, work, [tests / IMPORT_TEST], folder / "import-run")
        if ran["error"] or ran["failures"] or not ran["ran"]:
            out["import_error"] = (ran["failures"][0]["message"] if ran["failures"] else ran["error"]) \
                or "the import did not run"
            return out
        diagram = self.result["diagram"]
        result = conformance_.conformance(diagram, conformance_.comparable(architecture, diagram))
        out.update(usable=True, score=result["score"] if result["score"] is not None else 0,
                   missing=result["missing"], extra=result["extra"], code=code, architecture=architecture,
                   conformance=result)
        return out


def input_problem(text: str, read: dict, filename: str) -> str | None:
    if not text.strip():
        return "the diagram is empty"
    if len(text) > MAX_UML_CHARS:
        return f"the diagram is longer than {MAX_UML_CHARS} characters"
    if read["format"] is None:
        return "not a class diagram: a Mermaid diagram starts with classDiagram, a PlantUML one with @startuml"
    if not read["architecture"]["classes"]:
        return "the diagram has no class"
    stem = Path(filename).stem
    if Path(filename).name != filename or not filename.endswith(".py") or not stem.isidentifier():
        return f"the file name {filename!r} is not a module name like library.py"
    return None


def problems_text(entry: dict) -> str:
    """What the next attempt is told: the check's findings, never metrics or tests."""
    if entry.get("syntax_error"):
        return f"The file does not parse: {entry['syntax_error']}."
    if entry.get("import_error"):
        return f"The module does not import: {entry['import_error']}"
    lines = []
    if entry["missing"]:
        lines.append("Missing from the code (class, Class.field, Class.method(), Class → base or used class):")
        lines += [f"- {m}" for m in entry["missing"]]
    public = [f"- {kind} {name}" for kind, name in entry["extra"]
              if not name.split(".")[-1].lstrip("(").startswith("_")]
    if public:
        lines.append("Not in the diagram (remove, or make private with a leading underscore):")
        lines += public
    if entry.get("other_files"):
        lines.append(f"Files other than the module were written: {', '.join(entry['other_files'])}; remove them.")
    return "\n".join(lines)


def cost_of(calls: list[dict]) -> dict:
    tokens = [c.get("tokens") or {} for c in calls]
    return {"usd": round(sum(c.get("usd") or 0 for c in calls), 4),
            **{k: sum(t.get(k) or 0 for t in tokens) for k in ("input_tokens", "output_tokens")}}


def main(argv: list[str] | None = None, toolkit: engine.Toolkit | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("diagram", help="file with the Mermaid or PlantUML class diagram")
    p.add_argument("--out", required=True)
    p.add_argument("--model", default="sonnet", choices=sorted(engine.MODELS))
    p.add_argument("--filename", default="generated.py", help="name of the module to write (default generated.py)")
    p.add_argument("--env-file", default=".env")
    p.add_argument("--image", default=common.DEFAULT_IMAGE)
    p.add_argument("--effort", default=common.DEFAULT_EFFORT)
    p.add_argument("--job-id")
    args = p.parse_args(argv)
    source = Path(args.diagram)
    if not source.is_file():
        print(f"error: {source} is not a file", file=sys.stderr)
        return 2
    toolkit = toolkit or engine.DockerToolkit(image=args.image, env_file=args.env_file)
    job = UmlJob(source, Path(args.out), model=args.model, filename=args.filename, effort=args.effort,
                 toolkit=toolkit, job_id=args.job_id or time.strftime("uml-%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6])
    result = job.run()
    error = result.get("error") or {}
    if result["status"] == "done":
        c = result["conformance"] or {}
        print(f"done: {args.out}/generated/{args.filename}, attempt {result['attempt']}, conformance "
              f"{c.get('score')} % ({c.get('found')}/{c.get('expected')}), {result['cost'].get('usd')} USD")
        return 0
    print(f"{result['status']}: {error.get('message')}", file=sys.stderr)
    return {"invalid_input": 2, "internal": 3, "no_valid_code": 4, "limit": 5, "cancelled": 6}.get(error.get("code"), 3)


if __name__ == "__main__":
    sys.exit(main())
