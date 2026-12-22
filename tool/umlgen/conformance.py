"""How much of a class diagram a piece of code has: classes, fields, methods, inheritance and relations, compared by
name, with the missing and the extra items.

The same count as the screen (``tool/ui/uml.js``, ``umlComparable`` and ``umlConformance``), so that the score the
engine acts on is the one the screen shows. Until İlay's conformance score (#294) replaces both.
"""

from __future__ import annotations

import re

from diagram import MODULE

PARTS = ("Sınıflar", "Alanlar", "Metotlar", "Kalıtım", "İlişkiler")


def short(identifier: str) -> str:
    return str(identifier).split(".")[-1]


def comparable(code: dict, diagram: dict) -> dict:
    """The code's architecture made comparable with a diagram: classes by their short names, and no dunder methods
    the diagram does not draw (a diagram does not draw ``__init__``)."""
    drawn = {c["name"]: {m["name"] for m in c["methods"]} for c in diagram["classes"]}
    return {
        "schema_version": 1, "modules": [{"name": MODULE, "path": None, "imports": []}],
        "classes": [{**c, "id": c["name"], "module": MODULE, "bases": [short(b) for b in c["bases"]],
                     "uses": [short(u) for u in c["uses"]],
                     "methods": [m for m in c["methods"]
                                 if not re.fullmatch(r"__\w+__", m["name"]) or m["name"] in drawn.get(c["name"], set())]}
                    for c in code["classes"]],
        "functions": [{**f, "module": MODULE} for f in code["functions"]],
    }


def conformance(diagram: dict, code: dict) -> dict:
    """``{"score", "found", "expected", "parts": [{"name", "found", "expected"}], "missing", "extra"}``; ``code`` as
    from :func:`comparable`. ``score`` is a whole percentage, None for a diagram without anything to find."""
    by_name = {c["name"]: c for c in code["classes"]}
    parts: dict[str, list[tuple[str, bool]]] = {p: [] for p in PARTS}
    for c in diagram["classes"]:
        k = by_name.get(c["name"])
        parts["Sınıflar"].append((c["name"], k is not None))
        parts["Alanlar"] += [(f"{c['name']}.{f}", bool(k and f in k["fields"])) for f in c["fields"]]
        parts["Metotlar"] += [(f"{c['name']}.{m['name']}()",
                               bool(k and any(x["name"] == m["name"] for x in k["methods"]))) for m in c["methods"]]
        parts["Kalıtım"] += [(f"{c['name']} → {b}", bool(k and b in k["bases"])) for b in c["bases"]]
        parts["İlişkiler"] += [(f"{c['name']} → {u}", bool(k and u in k["uses"])) for u in c["uses"]]
    drawn = {c["name"]: c for c in diagram["classes"]}
    extra = []
    for k in code["classes"]:
        c = drawn.get(k["name"])
        if c is None:
            extra.append(["sınıf", k["name"]])
            continue
        extra += [["metot", f"{k['name']}.{m['name']}()"] for m in k["methods"]
                  if not any(x["name"] == m["name"] for x in c["methods"])]
        extra += [["alan", f"{k['name']}.{f}"] for f in k["fields"] if f not in c["fields"]]
    extra += [["fonksiyon", f"{f['name']}()"] for f in code["functions"]]
    items = [item for p in PARTS for item in parts[p]]
    found = sum(1 for _, ok in items if ok)
    return {"score": int(100 * found / len(items) + 0.5) if items else None, "found": found, "expected": len(items),
            "parts": [{"name": p, "found": sum(1 for _, ok in parts[p] if ok), "expected": len(parts[p])}
                      for p in PARTS if parts[p]],
            "missing": [name for name, ok in items if not ok], "extra": extra}
