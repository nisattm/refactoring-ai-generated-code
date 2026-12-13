"""Findings of the static analysis for the Multi-Agent light mode (Week 8 plan, Nisa's part).

The light mode has no Analyzer call (in the Week 7 module mode one read-only Analyzer session wrote a list of places
per module, ``experiments/prompts/multiagent-module/analyzer-prep.md``). Its place is taken by what the analysis of
the code already found:

1. **The evaluation** (``--findings <submission.json>``, the ``Submission`` of docs/tool-api.md 3.1): the module's
   ``metrics`` and ``smells`` and the ``hotspots`` of the module, in the evaluation's order (worst first). Their
   ``problem_score`` is never shown to the model (İlay, 13 December): one number invites the model to lower that
   number instead of improving the code (splitting a function, for example, raises S03).
2. **The tool's own measurement** of the original code, when no evaluation is given or it lists nothing for the
   module (the analyzer is not yet connected to the service, so ``hotspots`` may be ``[]``): the module's 5 primary
   metrics (``runresult.file_metrics``), the counted smells of ``smells.csv`` with their place, and the functions of
   ``functions.csv`` above the analyzer's "high" values (cyclomatic complexity over 10 or cognitive complexity over
   15, docs/tool-api.md section 7), most complex first. Without the analyzer's files only the smell counts per id are
   left.

S22 (import outside the LMS library list) is LMS-specific and left out in both cases (docs/tool-api.md 3.1). The
findings are written for the Refactoring subagent as a short text (``render``); nothing here judges a result.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

# Names of the frozen smell list (docs/smell-catalog.md); İlay's name table replaces them once the evaluation sends
# its own ``name`` with every smell.
SMELL_NAMES = {"S01": "Long Method", "S02": "Large Class", "S03": "Long Parameter List", "S07": "Dead Code",
               "S09": "Complex Conditional", "S10": "Deep Nesting", "S11": "Magic Number",
               "S18": "Cyclic Dependency", "S19": "Swallowed or broad exception", "S20": "Mutable default argument",
               "S21": "Inconsistent return", "S23": "Bypassed type safety"}
LMS_ONLY = {"S22"}
HIGH = {"cc": 10, "cognitive": 15}           # above these a function counts as high (docs/tool-api.md, section 7)
MAX_SMELLS, MAX_HOTSPOTS = 40, 5
METRIC_TEXT = (("mean_cc", "mean cyclomatic complexity {}"), ("mean_cognitive", "mean cognitive complexity {}"),
               ("mi_weighted", "maintainability index {}"), ("duplication_pct", "duplicated lines {} %"),
               ("smell_count", "{} code smells"))
SOURCES = {
    "evaluation": "the evaluation of the submitted code.",
    "measurement": "the tool's measurement of the original code (the evaluation gave no findings for this module).",
}


def load(path: Path) -> dict:
    """The ``Submission`` file; ``ValueError`` when it is not a JSON object or a field that is used here has the wrong
    type (``validate``)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("the findings file is not a JSON object (docs/tool-api.md, 3.1 Submission)")
    validate(data)
    return data


TEXT, WHOLE, NUMBER = (str,), (int,), (int, float)
KIND_NAMES = {TEXT: "a text", WHOLE: "a whole number", NUMBER: "a number"}


def _value(value, kinds: tuple, where: str) -> None:
    if value is not None and (isinstance(value, bool) or not isinstance(value, kinds)):
        raise ValueError(f"{where} must be {KIND_NAMES[kinds]} or null, not {type(value).__name__}")


def _items(value, where: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{where} must be a list or null, not {type(value).__name__}")
    return value


def _object(value, where: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be an object, not {type(value).__name__}")
    return value


def validate(data: dict) -> None:
    """The fields of the ``Submission`` (docs/tool-api.md 3.1) that the list of places uses, with their types; a
    missing or null field is allowed. ``ValueError`` names the first wrong one."""
    for i, module in enumerate(_items(data.get("modules"), "modules")):
        where = f"modules[{i}]"
        module = _object(module, where)
        for key in ("name", "path"):
            _value(module.get(key), TEXT, f"{where}.{key}")
        if module.get("metrics") is not None:
            for key, value in _object(module["metrics"], f"{where}.metrics").items():
                _value(value, NUMBER, f"{where}.metrics.{key}")
        for j, smell in enumerate(_items(module.get("smells"), f"{where}.smells")):
            smell = _object(smell, f"{where}.smells[{j}]")
            for key in ("id", "s_id", "name", "unit", "rule"):
                _value(smell.get(key), TEXT, f"{where}.smells[{j}].{key}")
            _value(smell.get("line"), WHOLE, f"{where}.smells[{j}].line")
    for i, hotspot in enumerate(_items(data.get("hotspots"), "hotspots")):
        where = f"hotspots[{i}]"
        hotspot = _object(hotspot, where)
        for key in ("module", "path", "unit"):
            _value(hotspot.get(key), TEXT, f"{where}.{key}")
        for key in ("line", "end_line"):
            _value(hotspot.get(key), WHOLE, f"{where}.{key}")
        for key in ("cc", "cognitive", "problem_score"):
            _value(hotspot.get(key), NUMBER, f"{where}.{key}")
        for j, sid in enumerate(_items(hotspot.get("smells"), f"{where}.smells")):
            _value(sid, TEXT, f"{where}.smells[{j}]")


def _path(value) -> str:
    return str(value or "").replace("\\", "/").removeprefix("./")


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _smell(raw: dict) -> dict:
    sid = str(raw.get("id") or raw.get("s_id") or "")
    return {"id": sid, "name": raw.get("name") or SMELL_NAMES.get(sid, ""), "unit": raw.get("unit"),
            "line": raw.get("line"), "rule": raw.get("rule")}


def from_submission(submission: dict, module: dict) -> dict | None:
    """The findings of ``module`` (``{"name", "path"}``) in the evaluation, or None when it lists nothing for it.
    The module is matched by its path, then by its name; a hotspot by its path or its module's name."""
    entries = [m for m in submission.get("modules") or [] if isinstance(m, dict)]
    entry = next((m for m in entries if _path(m.get("path")) == module["path"]), None) \
        or next((m for m in entries if m.get("name") == module["name"]), None)
    names = {module["name"]} | ({entry.get("name")} if entry else set())
    hotspots = [h for h in submission.get("hotspots") or [] if isinstance(h, dict)
                and (_path(h.get("path")) == module["path"] or h.get("module") in names)]
    smells = [_smell(s) for s in (entry or {}).get("smells") or [] if isinstance(s, dict)]
    smells = [s for s in smells if s["id"] not in LMS_ONLY]
    if not smells and not hotspots:
        return None
    hotspots.sort(key=lambda h: -(_number(h.get("problem_score")) or 0))     # the order only, never the number
    return {"source": "evaluation", "metrics": (entry or {}).get("metrics"), "smells": smells,
            "hotspots": [{"unit": h.get("unit"), "line": h.get("line"), "end_line": h.get("end_line"),
                          "cc": h.get("cc"), "cognitive": h.get("cognitive"), "smells": h.get("smells") or []}
                         for h in hotspots]}


def _rows(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def from_measurement(analysis: Path, file_metrics: dict | None, module: dict) -> dict:
    """The findings of ``module`` from the tool's own measurement of the original code (``analysis``: the analyzer's
    output folder; ``file_metrics``: the module's entry of ``runresult.file_metrics``)."""
    smell_rows = [r for r in _rows(analysis / "smells.csv") if _path(r.get("path")) == module["path"]
                  and r.get("counted") == "1" and r.get("s_id") not in LMS_ONLY]
    smells = [{"id": r["s_id"], "name": SMELL_NAMES.get(r["s_id"], ""), "unit": r.get("unit"),
               "line": int(_number(r.get("line")) or 0) or None, "rule": r.get("rule")} for r in smell_rows]
    smells.sort(key=lambda s: (s["line"] or 0, s["id"]))
    if not smells and not (analysis / "smells.csv").is_file():          # no unit-level files: the counts only
        counts = (file_metrics or {}).get("smell_counts") or {}
        smells = [{"id": sid, "name": SMELL_NAMES.get(sid, ""), "count": n} for sid, n in sorted(counts.items())
                  if sid not in LMS_ONLY and n]
    by_unit: dict[str, list[str]] = {}
    for s in smells:
        if s.get("unit"):
            by_unit.setdefault(s["unit"], []).append(s["id"])
    hotspots = []
    for f in _rows(analysis / "functions.csv"):
        if _path(f.get("path")) != module["path"]:
            continue
        cc, cognitive = _number(f.get("cc")), _number(f.get("cognitive"))
        if (cc or 0) > HIGH["cc"] or (cognitive or 0) > HIGH["cognitive"]:
            hotspots.append({"unit": f.get("qualname"), "line": int(_number(f.get("lineno")) or 0) or None,
                             "end_line": int(_number(f.get("end_lineno")) or 0) or None,
                             "cc": int(cc) if cc is not None else None,
                             "cognitive": int(cognitive) if cognitive is not None else None,
                             "smells": sorted(set(by_unit.get(f.get("qualname"), [])))})
    hotspots.sort(key=lambda h: (-(h["cc"] or 0), -(h["cognitive"] or 0), h["line"] or 0))
    return {"source": "measurement", "metrics": (file_metrics or {}).get("primary"), "smells": smells,
            "hotspots": hotspots}


def _metrics(metrics: dict | None) -> str:
    parts = []
    for key, text in METRIC_TEXT:
        value = (metrics or {}).get(key)
        if isinstance(value, (int, float)):
            parts.append(text.format(round(value, 2) if isinstance(value, float) else value))
    return ", ".join(parts)


def render(found: dict) -> str:
    """The list of places as the Refactoring subagent reads it (the file ``findings.md`` of a Multi-Agent call)."""
    lines = [f"Source: {SOURCES[found['source']]}"]
    metrics = _metrics(found.get("metrics"))
    if metrics:
        lines.append(f"Metrics of the module: {metrics}.")
    hotspots = found.get("hotspots") or []
    if hotspots:
        lines += ["", "Functions with the most problems, worst first:" if found["source"] == "evaluation" else
                  "Functions above the limits of the analysis (cyclomatic complexity over 10 or cognitive complexity "
                  "over 15), most complex first:"]
        for h in hotspots[:MAX_HOTSPOTS]:
            where = f" (lines {h['line']}-{h['end_line']})" if h.get("line") and h.get("end_line") else \
                (f" (line {h['line']})" if h.get("line") else "")
            facts = [f"cyclomatic complexity {h['cc']}" if h.get("cc") is not None else "",
                     f"cognitive complexity {h['cognitive']}" if h.get("cognitive") is not None else "",
                     f"smells {', '.join(h['smells'])}" if h.get("smells") else ""]
            lines.append(f"- {h.get('unit') or '?'}{where}: " + ", ".join(f for f in facts if f))
        if len(hotspots) > MAX_HOTSPOTS:
            lines.append(f"- and {len(hotspots) - MAX_HOTSPOTS} more")
    smells = found.get("smells") or []
    if smells:
        lines += ["", "Code smells:"]
        for s in smells[:MAX_SMELLS]:
            name = f"{s['id']} {s['name']}".strip()
            if "count" in s:
                lines.append(f"- {name}: {s['count']} place(s)")
                continue
            where = ", ".join(x for x in (str(s.get("unit") or ""), f"line {s['line']}" if s.get("line") else "") if x)
            rule = f" ({s['rule']})" if s.get("rule") else ""
            lines.append(f"- {name}: {where or 'the module'}{rule}")
        if len(smells) > MAX_SMELLS:
            lines.append(f"- and {len(smells) - MAX_SMELLS} more")
    if not hotspots and not smells:
        lines += ["", "No specific places were found."]
    return "\n".join(lines) + "\n"


def summary(found: dict) -> dict:
    """What ``result.json`` keeps of the findings of a module (the full text is in every call's ``findings.md``)."""
    return {"source": found["source"], "smells": len(found.get("smells") or []),
            "hotspots": len(found.get("hotspots") or [])}
