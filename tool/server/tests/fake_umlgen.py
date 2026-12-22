"""Stands in for tool/umlgen/generate.py in the tests of the UML jobs: same arguments, same output files
(events.jsonl, result.json). FAKE_UMLGEN: done (default), limit, failed, wait (until the file <out>/cancel)."""
import argparse
import json
import os
import sys
import time
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("diagram")
for name in ("--out", "--model", "--filename", "--env-file", "--job-id"):
    p.add_argument(name)
args = p.parse_args()
out, mode = Path(args.out), os.environ.get("FAKE_UMLGEN", "done")
(out / "args.json").write_text(json.dumps(sys.argv[1:]))
number = 0


def emit(event, **data):
    global number
    number += 1
    with (out / "events.jsonl").open("a") as f:
        f.write(json.dumps({"id": number, "event": event, "at": "2026-12-22T22:00:00+03:00", **data}) + "\n")


CODE = '''class Book:
    def __init__(self, isbn: str, title: str):
        self.isbn = isbn
        self.title = title

    def checkout(self) -> None:
        self.out = True
'''
for attempt in (1, 2):
    emit("step", module="uml", step="generate", attempt=attempt)
    if mode == "wait":
        while not (out / "cancel").exists():
            time.sleep(0.05)
        break
status = {"done": "done", "limit": "waiting_quota", "failed": "failed", "wait": "cancelled"}[mode]
result = {"job_id": args.job_id, "status": status, "attempt": 2, "uml": Path(args.diagram).read_text(),
          "generated": {"filename": args.filename, "code": CODE} if mode == "done" else None,
          "conformance": {"score": 1}, "attempts": [{"score": 50}, {"score": 100}], "cost": {"usd": 0.2},
          "seconds": 3.0, "error": {"code": "no_valid_code", "message": "nothing parsed"} if mode == "failed" else None,
          **({"resets_at": "2026-12-23T03:00:00+00:00"} if mode == "limit" else {})}
(out / "result.json").write_text(json.dumps(result))
emit("run_done", status=status)
