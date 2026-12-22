"""Before and after of one refactoring run: function metrics, smells by type and architecture (#293, #292).

    python tool/analyzer/compare.py <before evaluation.json> <after evaluation.json> [--out comparison.json]

``compare(before, after)`` takes two results of ``tool/analyzer/evaluate.py --functions`` (the engine writes them to
``measure-before/`` and ``measure-after/``) and returns what docs/tool-api.md, 3.4.2 describes. It measures nothing
itself and needs only the standard library.

Functions are matched by module and qualified name. A function whose name is gone in one place and new in exactly one
other place counts as moved. A mean alone can mislead: splitting a function lowers the mean because the parts are
small. ``split_into`` therefore lists the new functions a function was split into, with their own values.
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tool.analyzer import names, structure  # noqa: E402

SCHEMA_VERSION = 1
VALUES = ("cc", "cognitive", "lines", "params", "nesting", "problem_score")
MOST_IMPROVED = 5
# upper ends of the groups of the distribution charts; 10 and 15 are the analyzer's limits (ADR 003)
GROUPS = {"cc": (5, 10, 20), "cognitive": (5, 15, 30)}


def _key(function: dict) -> tuple[str, str]:
    return function["module"], function["unit"]


def _values(function: dict) -> dict:
    return {**{k: function.get(k) for k in VALUES}, "smells": function.get("smells") or []}


def _index(functions: list[dict]) -> dict[tuple, dict]:
    """(module, unit, n) -> function; n tells apart functions of the same name (a property's getter and setter)."""
    seen, out = collections.Counter(), {}
    for f in sorted(functions, key=lambda f: (f["path"], f["line"])):
        out[(*_key(f), seen[_key(f)])] = f
        seen[_key(f)] += 1
    return out


def _moved(gone: dict[tuple, dict], new: dict[tuple, dict]) -> dict[tuple, tuple]:
    """New key -> old key, for a last name that is gone exactly once and new exactly once."""
    def by_name(functions):
        out = collections.defaultdict(list)
        for key in functions:
            out[key[1].rsplit(".", 1)[-1]].append(key)
        return out

    old_names, new_names = by_name(gone), by_name(new)
    return {new_names[n][0]: keys[0] for n, keys in old_names.items()
            if len(keys) == 1 and len(new_names.get(n, ())) == 1 and not n.startswith("__")}


def _status(before: dict, after: dict) -> str:
    a, b = before["problem_score"], after["problem_score"]
    if a is not None and b is not None and a != b:
        return "improved" if b < a else "worse"
    return "same" if _values(before) == _values(after) else "changed"


def compare_functions(before: list[dict], after: list[dict], splits: list[dict] = ()) -> dict:
    """``before`` and ``after``: ``functions`` of the two evaluations; ``splits``: ``structure.split_functions``."""
    old, new = _index(before), _index(after)
    gone = {k: f for k, f in old.items() if k not in new}
    fresh = {k: f for k, f in new.items() if k not in old}
    moved = _moved(gone, fresh)
    by_id = {".".join(_key(f)): f for f in after}
    into = {s["from"]: [by_id[i] for i in s["into"] if i in by_id] for s in splits}

    changes = []
    for key, f in new.items():
        a = old.get(key) or old.get(moved.get(key))
        entry = {"module": f["module"], "path": f["path"], "unit": f["unit"], "line": f["line"],
                 "status": _status(a, f) if a else "added", "before": _values(a) if a else None, "after": _values(f)}
        if key in moved:
            entry["moved_from"] = {"module": a["module"], "unit": a["unit"]}
        parts = into.get(".".join(_key(f))) if a else None
        if parts:
            entry["split_into"] = [{"module": p["module"], "unit": p["unit"], "cc": p["cc"],
                                    "cognitive": p["cognitive"], "lines": p["lines"]} for p in parts]
        changes.append(entry)
    for key, f in gone.items():
        if key not in moved.values():
            changes.append({"module": f["module"], "path": f["path"], "unit": f["unit"], "line": f["line"],
                            "status": "removed", "before": _values(f), "after": None})
    changes.sort(key=lambda c: (c["module"], c["line"], c["unit"], c["status"]))

    def gain(c):
        return round(c["before"]["problem_score"] - c["after"]["problem_score"], 2)

    improved = sorted((c for c in changes if c["status"] == "improved"), key=lambda c: (-gain(c), c["module"], c["unit"]))
    worst = max(before, key=lambda f: (f["problem_score"], f["module"], f["unit"]), default=None)
    counts = collections.Counter(c["status"] for c in changes)
    worst_before = next((c for c in changes if worst and c["before"] == _values(worst)
                         and (c.get("moved_from") or c)["module"] == worst["module"]
                         and (c.get("moved_from") or c)["unit"] == worst["unit"]), None)
    return {
        "counts": {"before": len(before), "after": len(after),
                   **{s: counts[s] for s in ("improved", "worse", "changed", "same", "added", "removed")},
                   "moved": len(moved)},
        "most_improved": [{**c, "gain": gain(c)} for c in improved[:MOST_IMPROVED]],
        # the most problematic function of the code as it was sent, and what became of it
        "worst_before": worst_before,
        "highest": {side: {k: max((f[k] for f in functions if f.get(k) is not None), default=None)
                           for k in ("cc", "cognitive", "lines")}
                    for side, functions in (("before", before), ("after", after))},
        "distribution": {metric: distribution(before, after, metric) for metric in GROUPS},
        # unchanged functions are only counted: they are most of a large project
        "changes": [c for c in changes if c["status"] != "same" or "moved_from" in c]}


def distribution(before: list[dict], after: list[dict], metric: str) -> list[dict]:
    """How many functions have a value in each group: ``[{"from": 0, "to": 5, "before": 12, "after": 20}, …]``."""
    groups, low = [], 0
    for high in (*GROUPS[metric], None):
        def inside(functions, low=low, high=high):
            return sum(1 for f in functions if f.get(metric) is not None and f[metric] >= low
                       and (high is None or f[metric] <= high))
        groups.append({"from": low, "to": high, "before": inside(before), "after": inside(after)})
        low = (high or 0) + 1
    return groups


def compare_smells(before: dict | None, after: dict | None) -> list[dict] | None:
    """``smell_counts`` of the two evaluations by type; types with 0 on both sides are left out. None if one of the
    measurements has no smell counts (a tool failed)."""
    if before is None or after is None:
        return None
    return [{"id": s, "name": names.name(s), "name_tr": names.name_tr(s), "before": before.get(s, 0),
             "after": after.get(s, 0)} for s in names.TOOL_SMELL_IDS if before.get(s) or after.get(s)]


def compare(before: dict, after: dict) -> dict:
    """The comparison of two evaluations (docs/tool-api.md, 3.4.2)."""
    a, b = before.get("architecture"), after.get("architecture")
    splits = structure.split_functions(a, b) if a and b else []
    return {
        "schema_version": SCHEMA_VERSION,
        "functions": compare_functions(before["functions"], after["functions"], splits)
        if "functions" in before and "functions" in after else None,
        "smells": compare_smells(before.get("smell_counts"), after.get("smell_counts")),
        "architecture": structure.diff(a, b) if a and b else None}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare two evaluations of tool/analyzer/evaluate.py --functions")
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--out", type=Path, help="write the JSON here (default: standard output)")
    args = parser.parse_args(argv)
    result = compare(*(json.loads(p.read_text(encoding="utf-8")) for p in (args.before, args.after)))
    text = json.dumps(result, indent=2, ensure_ascii=False)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    else:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
