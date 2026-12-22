"""The evaluation for the service (``tool/server``): the analyzer's fields of a ``Submission`` (docs/tool-api.md, 3.1).

    merge(submission, code, mode, max_lines) -> the submission with metrics, smells, problem scores, hotspots,
                                                 suggested modules and architecture

``code`` is the submitted file or the folder of a zip. Modes (``TOOL_ANALYZER`` in the service):

- ``docker``: ``tool/analyzer/evaluate.py`` in the ``refactoring-env`` image (``TOOL_IMAGE``), no network, read-only;
  for the service on the computer, where Radon, complexipy, Ruff and jscpd are not installed;
- ``local``: in this Python process; for the service inside the image;
- ``auto`` (the service's default): ``local`` when the tools are installed here, else ``docker`` when Docker is,
  else ``none``;
- ``none``: nothing is filled.

The service's own module list stays the reference (names, paths, lines, imports, ``supported``: the engine's rules,
``tool/refactor/codemap.py``); the evaluation adds its values to the modules of the same name. A failed evaluation
never fails the submission: the fields stay as they were and ``evaluation_error`` says why.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

from tool.analyzer import score

REPO =Path(__file__).resolve().parents[2]
IMAGE = os.environ.get("TOOL_IMAGE", "refactoring-env")
TIMEOUT_S = 90
MODULE_FIELDS = ("sloc", "metrics", "smell_counts", "smells", "problem_score", "problem_score_parts")
TOP_FIELDS = ("sloc", "metrics", "smell_counts", "problem_score_version", "evaluation_s", "import_cycles",
              "files_excluded", "files_unparsable", "architecture")


class EvaluationError(Exception):
    pass


def resolve_mode(mode: str) -> str:
    if mode != "auto":
        return mode
    if all(shutil.which(t) for t in ("radon", "ruff", "jscpd")) and importlib.util.find_spec("complexipy"):
        return "local"
    return "docker" if shutil.which("docker") else "none"


def evaluate(code: Path, mode: str, max_lines: int) -> dict:
    """The evaluation of ``code`` (a ``.py`` file or a folder) in ``mode`` (``docker`` or ``local``)."""
    if mode == "local":
        from tool.analyzer.evaluate import evaluate as run_here
        return run_here(code.resolve(), max_lines=max_lines)
    if mode != "docker":
        raise EvaluationError(f"unknown analyzer mode {mode!r}")
    code = code.resolve()
    mount = code.parent if code.is_file() else code
    target = f"/code/{code.name}" if code.is_file() else "/code"
    cmd = ["docker", "run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp",
           "-e", "PYTHONDONTWRITEBYTECODE=1", "-v", f"{REPO}:/repo:ro", "-v", f"{mount}:/code:ro", "-w", "/tmp",
           IMAGE, "python", "/repo/tool/analyzer/evaluate.py", target, "--max-lines", str(max_lines)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise EvaluationError(f"the analyzer did not run: {error}") from error
    if proc.returncode not in (0, 4):           # 4: a tool failed; the result says which
        last = (proc.stderr.strip().splitlines() or [""])[-1]
        raise EvaluationError(f"the analyzer stopped with exit code {proc.returncode}: {last}")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as error:
        raise EvaluationError(f"the analyzer's output is not JSON: {error}") from error


def merge(submission: dict, code: Path, mode: str, max_lines: int) -> dict:
    """``submission`` with the analyzer's fields added (a new dict; the input is not changed)."""
    mode = resolve_mode(mode)
    if mode == "none" or not submission.get("supported"):
        return submission
    try:
        result = evaluate(code, mode, max_lines)
    except EvaluationError as error:
        return {**submission, "evaluation_error": str(error)}
    out = {**submission, **{k: result[k] for k in TOP_FIELDS if k in result}}
    if result.get("failures"):
        out["evaluation_failures"] = result["failures"]
    measured = {m["name"]: m for m in result.get("modules", [])}
    if submission.get("modules"):               # a zip: the service's modules, with the evaluation's values
        modules = [{**m, **{k: measured[m["name"]][k] for k in MODULE_FIELDS if k in measured.get(m["name"], {})}}
                   for m in submission["modules"]]
    else:                                       # one file: the evaluation's module
        modules = [{k: v for k, v in m.items() if k != "refactorable"} for m in result.get("modules", [])]
    usable = {m["name"] for m in modules if m.get("supported", True)}
    out["modules"] = modules
    out["hotspots"] = [h for h in result.get("hotspots", []) if h["module"] in usable]
    if len(modules) > 1:                        # nothing above 0: the service's own suggestion stays
        out["suggested_modules"] = score.suggest([m for m in modules if m["name"] in usable], max_lines) \
            or submission.get("suggested_modules", [])
    return out
