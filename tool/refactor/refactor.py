"""Command line of the refactoring tool's engine (Week 8 plan, Fatima's part).

    python tool/refactor/refactor.py <file.py or folder> [--approach single|iterative|multiagent]
        [--model sonnet|haiku|opus] [--modules a,b.c] [--tests <folder> | --no-tests] [--findings <submission.json>]
        [--out <folder>] [--env-file .env] [--parallel 3]

Writes ``<out>/run_result.json`` (``RunResult`` of docs/tool-api.md, 3.4), ``<out>/events.jsonl`` (progress events,
section 4), ``<out>/result.json`` (the engine's full record), ``<out>/diff.patch``, the refactored code in
``<out>/final`` and the logs of every call, test run and measurement. An empty file ``<out>/cancel`` stops the job.
Exit codes: 0 done, 2 input error, 3 error in the engine, 5 stopped by a usage limit (start the same job again
later), 6 cancelled.
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import engine  # noqa: E402


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="refactor.py", description=__doc__.split("\n\n")[0])
    p.add_argument("source", help="a .py file or a folder of Python code")
    p.add_argument("--approach", choices=engine.APPROACHES, default="single")
    p.add_argument("--model", choices=sorted(engine.MODELS), default="sonnet")
    p.add_argument("--modules", help="comma-separated module names (default: every module); see result.json "
                                     "input.modules_found for the names")
    p.add_argument("--tests", help="folder of tests generated before (tool/testgen layout: <module>/stable/...)")
    p.add_argument("--tests-wait", action="store_true", help="the --tests folder is still being generated: wait for "
                                                            "each module's summary.json (at most 10 min)")
    p.add_argument("--no-tests", action="store_true", help="no test generation: the stopper checks only the "
                                                          "public interface")
    p.add_argument("--findings", help="Multi-Agent only: the evaluation of the code (Submission of docs/tool-api.md, "
                                      "3.1); without it the tool's own measurement gives the list of places")
    p.add_argument("--out", help="output folder (default: .work/tool/<job id>)")
    p.add_argument("--job-id", help="id of the job (the service passes its own); default: time and a random part. "
                                    "Labels the job's containers, so it must be unique")
    p.add_argument("--env-file", default=".env", help="token file of the account (never printed or copied)")
    p.add_argument("--image", default=engine.common.DEFAULT_IMAGE)
    p.add_argument("--effort", default=engine.common.DEFAULT_EFFORT)
    p.add_argument("--parallel", type=int, default=3, help="modules of one wave at the same time")
    p.add_argument("--pynguin-seconds", type=int, default=60)
    return p


def main(argv: list[str] | None = None, toolkit: engine.Toolkit | None = None) -> int:
    args = parser().parse_args(argv)
    if toolkit is None and not Path(args.env_file).is_file():
        print(f"token file {args.env_file} not found", file=sys.stderr)
        return 2
    job_id = args.job_id or time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    out = Path(args.out) if args.out else Path(".work") / "tool" / job_id
    job = engine.Job(Path(args.source), out, approach=args.approach, model=args.model,
                     selected=args.modules.split(",") if args.modules else None,
                     tests=Path(args.tests) if args.tests else None, generate=not args.no_tests,
                     effort=args.effort, parallel=args.parallel, job_id=job_id,
                     toolkit=toolkit or engine.DockerToolkit(args.image, args.env_file, args.pynguin_seconds),
                     findings_file=Path(args.findings) if args.findings and args.approach == "multiagent" else None,
                     tests_wait=args.tests_wait)
    record = job.run()
    if record["status"] == "error":
        print("error: " + "; ".join(record["reasons"]), file=sys.stderr)
        return 2
    if record["status"] == "cancelled":
        print("cancelled", file=sys.stderr)
        return 6
    if record["status"] == "crashed":
        print("error in the engine: " + "; ".join(record["reasons"]), file=sys.stderr)
        return 3
    print(f"result: {out / 'run_result.json'} (full record: {out / 'result.json'})")
    print(f"time: {record['time']}")
    print(f"cost (list price): {record['cost'].get('usd')} USD")
    print(f"metrics before: {record['metrics']['before']['primary']}")
    print(f"metrics after:  {record['metrics']['after']['primary']}")
    return 5 if record["status"] == "limit" else 0


if __name__ == "__main__":
    sys.exit(main())
