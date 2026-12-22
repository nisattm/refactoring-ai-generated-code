"""Stands in for tool/refactor/refactor.py in the tests of the engine runner: same arguments, same output files
(events.jsonl, run_result.json, tests/<module>/summary.json). FAKE_ENGINE: done (default), limit, failed, wait
(runs until the file <out>/cancel appears, then ends cancelled), hang (ignores the cancel file).
FAKE_ENGINE_SLEEP: seconds of "work" per module; start and end times go to <out>/times.json."""
import argparse
import json
import os
import sys
import time
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("source")
for name in ("--approach", "--model", "--out", "--env-file", "--modules", "--tests", "--job-id", "--findings",
             "--pynguin-seconds"):
    p.add_argument(name)
p.add_argument("--tests-wait", action="store_true")
args = p.parse_args()
out, mode = Path(args.out), os.environ.get("FAKE_ENGINE", "done")
modules = args.modules.split(",") if args.modules else [Path(args.source).stem]
(out / "args.json").write_text(json.dumps(sys.argv[1:]))
started = time.time()
number = 0
if (out / "cancel").exists():  # like tool/refactor/engine.py: a cancel file stops the job at once
    mode = "wait"


def emit(event, **data):
    global number
    number += 1
    with (out / "events.jsonl").open("a") as f:
        f.write(json.dumps({"id": number, "event": event, "at": "2026-12-13T22:00:00+03:00", **data}) + "\n")


if args.tests_wait:  # like the engine's stopper: waits for each module's summary in the given folder
    end = time.time() + 10
    while time.time() < end and not all((Path(args.tests) / m / "summary.json").is_file() for m in modules):
        time.sleep(0.05)
    (out / "waited.json").write_text(json.dumps({"seconds": time.time() - started}))
if args.tests is None:
    for m in modules:
        (out / "tests" / m).mkdir(parents=True, exist_ok=True)
        (out / "tests" / m / "summary.json").write_text(json.dumps({
            "plan": "pynguin+claude", "pynguin": {"tests_kept": 24}, "claude": {"tests_kept": 9, "tests_dropped": ["a", "b"]},
            "line_coverage": 91.0, "total_seconds": 98}))
    time.sleep(0.2)  # like the engine: the tests are ready before the stopper, so the runner reports them first
if mode == "done":  # like the engine: the whole code after the run, the refactored modules in place
    import shutil
    source = Path(args.source)
    for kept in ("original", "final"):
        if source.is_dir():
            shutil.copytree(source, out / kept, dirs_exist_ok=True)
        else:
            (out / kept).mkdir(parents=True, exist_ok=True)
            shutil.copy(source, out / kept / source.name)
    for path in (out / "final").rglob("*.py"):
        path.write_text(path.read_text(encoding="utf-8") + "# refactored\n", encoding="utf-8", newline="")
    # the two measurements (tool/analyzer/evaluate.py --functions), without an architecture as before #292
    for folder, cc in (("measure-before", 12), ("measure-after", 4)):
        (out / folder).mkdir(exist_ok=True)
        (out / folder / "evaluation.json").write_text(json.dumps({"functions": [
            {"module": m, "unit": "work", "path": f"{m}.py", "line": 1, "cc": cc, "cognitive": cc, "lines": 3 * cc,
             "params": 2, "nesting": 1, "problem_score": cc * 2, "smells": []} for m in modules],
            "smell_counts": {"S01": cc // 4}}))
status = {"done": "done", "limit": "waiting_quota", "failed": "failed", "wait": "cancelled", "hang": "cancelled"}[mode]
for m in modules:
    emit("step", approach=args.approach, module=m, step="refactor", attempt=1)
    time.sleep(float(os.environ.get("FAKE_ENGINE_SLEEP", "0")))
    if mode == "hang":
        while True:
            time.sleep(0.05)
    if mode == "wait":
        while not (out / "cancel").exists():
            time.sleep(0.05)
        break
    emit("module_done", approach=args.approach, module=m, outcome="accepted")
result = {"schema_version": 1, "approach": args.approach, "status": status,
          "modules": [] if mode != "done" else [{"module": m, "outcome": "accepted"} for m in modules],
          "cost": {"usd": 0.1}, "seconds": 1.0, "errors": [{"code": "invalid_input", "message": "bad"}] if mode == "failed" else [],
          "notes": [], **({"resets_at": "2026-12-14T03:00:00+00:00"} if mode == "limit" else {})}
(out / "run_result.json").write_text(json.dumps(result))
(out / "times.json").write_text(json.dumps({"start": started, "end": time.time()}))
emit("run_done", approach=args.approach, status=status)
sys.exit({"done": 0, "limit": 5, "failed": 2, "wait": 6}[mode])
