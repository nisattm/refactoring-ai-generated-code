"""The engine's result in the shape of the tool's contract (``docs/tool-api.md``, 3.4 ``RunResult``) and the
per-module metrics it needs.

``result.json`` stays the engine's full record (every attempt, call, round and event); ``run_result.json`` is what
the service and the screens read. Both are written by ``engine.Job.run``.

Per-module metrics come from the analyzer's unit-level files of one measurement of the whole code
(``functions.csv``, ``files.csv``, ``smells.csv``, ``duplication.csv``), with the analyzer's own module formulas
(``scripts/analyzer/aggregate.py``, ``stats``): mean CC and mean cognitive complexity over the units of the file, MI
weighted by SLOC, counted smells, and duplication as the union of the clone line ranges over the lines jscpd read
(ADR 003, addendum 1: the per-file definition, not comparable with the project's ``duplication_pct``).
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

SCHEMA_VERSION = 1
PRIMARY = ("mean_cc", "mean_cognitive", "mi_weighted", "duplication_pct", "smell_count")
# ADR 003, D20: a metric "changed" only past these differences (after rounding to 4 decimals)
THRESHOLDS = {"mean_cc": 0.01, "mean_cognitive": 0.01, "mi_weighted": 0.1, "duplication_pct": 0.05, "smell_count": 1}
HIGHER_IS_BETTER = {"mi_weighted"}
OUTCOMES = {"passed": "accepted", "no_change": "unchanged", "skipped": "unchanged"}
STATUSES = {"done": "done", "limit": "waiting_quota", "error": "failed", "cancelled": "cancelled",
            "crashed": "failed"}


# --- per-module metrics from the analyzer's files --------------------------------------------------------------------

def _rows(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def _jscpd_lines(analysis: Path) -> dict[str, int]:
    """Lines jscpd read per file (its report's sources), keyed by the path inside the measured package."""
    report = analysis / "raw" / "jscpd" / "jscpd-report.json"
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    lines = {}
    files = (data.get("summary") or {}).get("files") if isinstance(data, dict) else None
    for f in files if isinstance(files, list) else []:      # jscpd 4: summary.files[] with path and lines
        if isinstance(f, dict) and isinstance(f.get("path"), str) and isinstance(f.get("lines"), int):
            rel = f["path"].replace("\\", "/")
            lines[rel.split("/lms/")[-1] if "/lms/" in rel else rel.removeprefix("lms/")] = f["lines"]
    formats = (data.get("statistics") or {}).get("formats") if isinstance(data, dict) else None
    for fmt in (formats.values() if isinstance(formats, dict) else []):
        sources = fmt.get("sources") if isinstance(fmt, dict) else None
        if not isinstance(sources, dict):       # some jscpd versions give only a count here: use the files' lines
            continue
        for name, source in sources.items():
            rel = name.replace("\\", "/")
            rel = rel.split("/lms/")[-1] if "/lms/" in rel else rel.removeprefix("lms/")
            if isinstance(source, dict) and isinstance(source.get("lines"), int):
                lines[rel] = source["lines"]
    return lines


def file_metrics(analysis: Path) -> dict[str, dict]:
    """``{path: {"primary": {5 metrics}, "smell_counts": {S..: n}}}`` for every file the analyzer measured."""
    files = _rows(analysis / "files.csv")
    if not files:
        return {}
    units: dict[str, list[dict]] = {}
    for u in _rows(analysis / "functions.csv"):
        units.setdefault(u["path"], []).append(u)
    smells: dict[str, dict[str, int]] = {}
    for s in _rows(analysis / "smells.csv"):
        if s.get("counted") == "1":
            counts = smells.setdefault(s["path"], {})
            counts[s["s_id"]] = counts.get(s["s_id"], 0) + 1
    spans: dict[str, set[int]] = {}
    for c in _rows(analysis / "duplication.csv"):
        for side in ("a", "b"):
            start, end = int(c[f"start_{side}"]), int(c[f"end_{side}"])
            spans.setdefault(c[f"file_{side}"], set()).update(range(start, end + 1))
    read = _jscpd_lines(analysis)
    out = {}
    for f in files:
        path = f["path"]
        mine = units.get(path, [])
        mi, sloc = _number(f.get("mi")), _number(f.get("sloc"))
        lines = read.get(path, _number(f.get("loc")) or 0)
        duplicated = len(spans.get(path, ()))
        primary = {
            "mean_cc": _mean(_number(u.get("cc")) for u in mine),
            "mean_cognitive": _mean(_number(u.get("cognitive")) for u in mine),
            "mi_weighted": mi if mi is not None and sloc else None,
            "duplication_pct": 100 * duplicated / lines if lines else (0.0 if not duplicated else None),
            "smell_count": sum(smells.get(path, {}).values()),
        }
        out[path] = {"primary": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in primary.items()},
                     "smell_counts": dict(sorted(smells.get(path, {}).items()))}
    return out


def worse_metrics(before: dict | None, after: dict | None) -> list[str]:
    """The primary metrics that got worse past the D20 threshold (MI: lower is worse; the others: higher)."""
    worse = []
    for key in PRIMARY:
        a, b = (before or {}).get(key), (after or {}).get(key)
        if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
            continue
        change = round(b, 4) - round(a, 4)
        if key in HIGHER_IS_BETTER:
            change = -change
        if change >= THRESHOLDS[key] - 1e-9:
            worse.append(key)
    return worse


# --- versions for the service's cache key ------------------------------------------------------------------------------

# What can change a result without a prompt changing: the engine and the experiment code it imports (Multi-Agent's
# light mode: experiments/run_multiagent.py), the analyzer that measures, the test generation. Paths from the
# repository root; a pattern may match more than is used, which only marks results outdated more often.
ENGINE_SOURCES = ("tool/refactor/*.py", "experiments/*.py", "scripts/*.py", "scripts/analyzer/*",
                  "tool/analyzer/*.py", "tool/testgen/*.py", "tool/testgen/*.sh", "tool/testgen/Dockerfile")
PROMPT_SOURCES = ("tool/refactor/prompts/*.md", "experiments/prompts/*.md", "experiments/prompts/**/*.md")


def content_hash(root: Path, patterns: tuple[str, ...]) -> str:
    """sha256 of the files (relative path and content, line ends as LF), the first 16 hex digits."""
    files = sorted({p for pattern in patterns for p in root.glob(pattern)
                    if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"})
    digest = hashlib.sha256()
    for p in files:
        digest.update(p.relative_to(root).as_posix().encode() + b"\0" + p.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return "sha256:" + digest.hexdigest()[:16]


def versions(here: Path) -> dict:
    """``engine_version``: ENGINE_SOURCES; ``prompt_version``: PROMPT_SOURCES (``here`` is ``tool/refactor``). Both
    change by themselves when a file changes, so a cached result of older code or prompts is marked outdated
    (docs/tool-api.md, section 6)."""
    root = here.resolve().parents[1]
    return {"engine_version": content_hash(root, ENGINE_SOURCES), "prompt_version": content_hash(root, PROMPT_SOURCES)}


# --- RunResult -------------------------------------------------------------------------------------------------------

def last_check(attempts: list[dict], accepted: bool) -> dict | None:
    """The stopper run that decided the module: the passing one when accepted, otherwise the last one."""
    for attempt in reversed(attempts):
        checks = [r for r in attempt.get("rounds") or [] if r.get("tests") is not None]
        if attempt.get("tests") is not None:
            checks.append({"accepted": attempt.get("status") == "passed", "tests": attempt["tests"],
                           "interface": attempt.get("interface") or {}})
        for check in reversed(checks):
            if not accepted or check.get("accepted"):
                return check
    return None


def module_reason(entry: dict) -> tuple[str, str | None]:
    """``(outcome, reason)`` of a module in the contract's words."""
    result = entry.get("result")
    if result == "passed":
        return "accepted", None
    if result == "no_change":
        return "unchanged", "no_change"
    if result in ("waiting", "running"):
        return "failed", entry.get("stop_reason") or "limit"
    if result == "error":                 # the module where an error of the engine happened (the run ends, #259)
        return "failed", "internal"
    reasons = [a.get("reason") for a in entry.get("attempts") or [] if a.get("reason")]
    last = reasons[-1] if reasons else "tests_failed"
    if all(r in ("timeout", "call_error") for r in reasons):
        return "failed", last
    stopper = [r for r in reasons if r in ("tests_failed", "signature_changed")]
    return "unchanged", stopper[-1] if stopper else last


def build(record: dict, diffs: dict[str, str], approach: str, versions_: dict, codes: dict | None = None) -> dict:
    """``run_result.json`` from the engine's record (before the diffs are taken out of it)."""
    status = STATUSES.get(record.get("status"), "failed")
    order = record.get("order") or {}
    run = {"schema_version": SCHEMA_VERSION, "job_id": record.get("job_id"), "approach": approach, "status": status,
           "model": record.get("model"), **versions_, "modules": [], "cost": {}, "seconds": None, "errors": [],
           "notes": [], "waves": order.get("waves") or [], "parallel": order.get("parallel")}
    if record.get("status") == "error":
        run["errors"] = [{"code": "invalid_input", "message": r} for r in record.get("reasons") or []]
        run["cost"] = {"usd": 0.0, "input_tokens": 0, "output_tokens": 0}
        return run
    if status == "waiting_quota":
        run["resets_at"] = record.get("resets_at")
    before_files = (record.get("metrics") or {}).get("before", {}).get("files") or {}
    after_files = (record.get("metrics") or {}).get("after", {}).get("files") or {}
    calls = record.get("calls") or []
    for name, entry in record.get("modules", {}).items():
        outcome, reason = module_reason(entry)
        check = last_check(entry.get("attempts") or [], outcome == "accepted")
        tests = (check or {}).get("tests") or {}
        changed = ((check or {}).get("interface") or {}).get("changed") or []
        before = before_files.get(entry["path"], {})
        after = after_files.get(entry["path"], {})
        worse = worse_metrics(before.get("primary"), after.get("primary")) if outcome == "accepted" else []
        warnings = (["metrics_worse"] if worse else []) + \
            (["no_tests"] if outcome == "accepted" and not tests.get("files") else [])
        mine = [c for c in calls if c.get("module") == name]
        ran, failed = tests.get("ran") or 0, len(tests.get("failures") or [])
        seconds = entry.get("seconds") or {}
        run["modules"].append({
            "module": name, "path": entry["path"], "lines": entry.get("lines"), "outcome": outcome,
            "attempts": len(entry.get("attempts") or []),
            "reason": reason, "warnings": warnings, "worse_metrics": worse,
            "diff": diffs.get(name, "") if outcome == "accepted" else "",
            "refactored_code": (codes or {}).get(name),
            "before": before.get("primary"), "after": after.get("primary"),
            "smells_before": before.get("smell_counts"), "smells_after": after.get("smell_counts"),
            "tests_run": {"passed": ran - failed, "failed": failed, "error": tests.get("error"),
                          "files": tests.get("files", 0)},
            "signature_check": {"ok": not changed, "changed": changed} if check is not None else None,
            "cost": cost_of(mine),
            "seconds": {"refactor": round(sum(c.get("wall_s") or 0 for c in mine), 1),
                        "stopper": seconds.get("stopper", 0.0), "waiting_tests": seconds.get("waiting_tests", 0.0),
                        "total": seconds.get("total", 0.0)},
        })
        if approach == "multiagent":
            run["modules"][-1]["multiagent"] = multiagent_of(entry)
    run["cost"] = cost_of(calls)
    run["seconds"] = (record.get("time") or {}).get("total_s")
    if status == "done":
        run["notes"] = list(record.get("reasons") or [])
    else:
        code = {"waiting_quota": "limit", "failed": "internal"}.get(status, status)
        run["errors"] = [{"code": code, "message": r} for r in record.get("reasons") or []]
    return run


def multiagent_of(entry: dict) -> dict:
    """The added field ``multiagent`` of a module (Multi-Agent light mode only): where its list of places came from
    (``evaluation`` or ``measurement``) and, for its last attempt, the returns of the Reviewer, the Reviewer's
    verdicts in order (``APPROVE``, ``REJECT``, ``?`` for neither, null when its answer is missing), whether the call
    was stopped at the cap, and which round was kept (null: none)."""
    last = (entry.get("attempts") or [{}])[-1]
    return {"findings": (entry.get("findings") or {}).get("source"), "returns": last.get("returns", 0),
            "verdicts": last.get("verdicts") or [], "stopped_at_cap": bool(last.get("stopped_at_cap")),
            "kept_round": last.get("kept_round")}


def cost_of(calls: list[dict]) -> dict:
    tokens = [c.get("tokens") or {} for c in calls]
    return {"usd": round(sum(c.get("usd") or 0 for c in calls), 4),
            **{k: sum(t.get(k) or 0 for t in tokens)
               for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")}}
