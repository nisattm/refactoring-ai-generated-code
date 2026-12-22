"""SAMPLE DATA ONLY, for the function card of the result screen (#298, docs/tool-api.md 3.4.2) until the engine or the
service (#291, Işıl; Fatima) fills ``RunResult.comparison``. Delete this file then.

Writes ``comparison`` into every ``runs[]`` entry of a finished job's ``job.json``: İlay's ``tool/analyzer/compare.py``
(#315) on the engine's ``runs/<approach>/measure-before`` and ``measure-after`` evaluations, with the architecture of
``runs/<approach>/original`` and ``final`` when the evaluations do not carry one (older jobs), so that ``split_into``
is filled. The service passes ``job.json`` through unchanged, so the screen shows it. Reads code, never runs it.

    python tool/dev/comparison_sample.py <TOOL_DATA folder> <job_id> [<job_id> ...]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tool.analyzer import compare, structure  # noqa: E402  (#315)


def evaluation(folder: Path, code: Path) -> dict | None:
    path = folder / "evaluation.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data.get("architecture") and code.is_dir():
        data["architecture"] = structure.extract(structure.read_code(code))
    return data


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    root = Path(argv[0])
    for job_id in argv[1:]:
        folder = root / "jobs" / job_id
        job_path = folder / "job.json"
        job = json.loads(job_path.read_text(encoding="utf-8"))
        for run in job.get("runs") or []:
            here = folder / "runs" / run.get("approach", "")
            before = evaluation(here / "measure-before", here / "original")
            after = evaluation(here / "measure-after", here / "final")
            if before and after:
                run["comparison"] = compare.compare(before, after)
                f = run["comparison"].get("functions") or {}
                print(job_id, run.get("approach"), (f.get("counts") or {}).get("improved"), "improved")
        job_path.write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
