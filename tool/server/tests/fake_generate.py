"""Stands in for tool/testgen/generate_many.sh in the tests of the early generation (engine_runner.pregenerate):
<code> <modules> <out> <pynguin seconds>. FAKE_GENERATE_S: seconds before the summaries; FAKE_GENERATE=fail: ends
without them."""
import json
import os
import sys
import time
from pathlib import Path

code, modules, out = Path(sys.argv[1]), sys.argv[2].split(","), Path(sys.argv[3])
(out / "generate_args.json").write_text(json.dumps(sys.argv[1:] + sorted(p.name for p in code.iterdir())))
time.sleep(float(os.environ.get("FAKE_GENERATE_S", "0.5")))
if os.environ.get("FAKE_GENERATE") == "fail":
    sys.exit(1)
for m in modules:
    (out / m / "stable").mkdir(parents=True, exist_ok=True)
    (out / m / "summary.json").write_text(json.dumps({
        "plan": "pynguin+claude", "pynguin": {"tests_kept": 30}, "claude": {"tests_kept": 12, "tests_dropped": []},
        "line_coverage": 95.0, "total_seconds": 120}))
