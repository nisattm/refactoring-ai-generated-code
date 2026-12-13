"""Modules of any Python code for the refactoring tool (Week 8 plan, Fatima's part).

A module is one ``.py`` file. Its name is the dotted path from the code root (``clinic/billing.py`` ->
``clinic.billing``); a single file is one module named after the file. Test files (``test_*.py``, ``*_test.py``,
``conftest.py``) and ``__init__.py`` are not modules. The names are the ones the test generation uses
(``tool/testgen/generate.sh <code> <module>``).

Order (as in the Week 7 engine, ADR 006 M-a): a module is refactored after every selected module that imports it, so
that its stopper can run the tests of those importers on their final code. Modules that do not import each other are
refactored in parallel: a *wave* is the set of remaining modules that no remaining module imports. A cycle among the
remaining modules is broken by taking the module with the fewest importers alone.
"""

from __future__ import annotations

import ast
from pathlib import Path

TEST_NAMES = ("conftest.py", "__init__.py")


def is_test_file(path: Path) -> bool:
    return path.name in TEST_NAMES or path.name.startswith("test_") or path.name.endswith("_test.py") \
        or "tests" in path.parts[:-1] or "test" in path.parts[:-1]


def discover(root: Path) -> list[dict]:
    """Every module under ``root``: ``{"name", "path"}`` (path relative to ``root``, posix), sorted by name."""
    modules = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if is_test_file(rel) or any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
            continue
        modules.append({"name": ".".join(rel.with_suffix("").parts), "path": rel.as_posix()})
    return modules


def _imported_names(tree: ast.AST, own: str) -> set[str]:
    """Dotted names a module imports, relative imports resolved against its own package."""
    package = own.rsplit(".", 1)[0] if "." in own else ""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".") if package else []
                parts = parts[:len(parts) - (node.level - 1)] if node.level > 1 else parts
                base = ".".join([*parts, *([base] if base else [])])
            names.add(base)
            names.update(f"{base}.{alias.name}" if base else alias.name for alias in node.names)
    return names


def import_edges(root: Path, modules: list[dict]) -> dict[str, set[str]]:
    """Module -> the modules (of ``modules``) it imports. A file that does not parse imports nothing here; the
    evaluation reports it."""
    known = {m["name"] for m in modules}
    edges: dict[str, set[str]] = {}
    for m in modules:
        try:
            tree = ast.parse((root / m["path"]).read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            edges[m["name"]] = set()
            continue
        targets = set()
        for name in _imported_names(tree, m["name"]):
            while name:                                   # clinic.models.Patient -> clinic.models
                if name in known and name != m["name"]:
                    targets.add(name)
                    break
                name = name.rsplit(".", 1)[0] if "." in name else ""
        edges[m["name"]] = targets
    return edges


def importers(edges: dict[str, set[str]]) -> dict[str, set[str]]:
    """Module -> the modules that import it."""
    out: dict[str, set[str]] = {name: set() for name in edges}
    for source, targets in edges.items():
        for target in targets:
            out.setdefault(target, set()).add(source)
    return out


def waves(selected: list[str], edges: dict[str, set[str]]) -> list[list[str]]:
    """The selected modules in waves: each wave only holds modules that no remaining selected module imports, so the
    modules of one wave never import each other and can run in parallel."""
    remaining = set(selected)
    order: list[list[str]] = []
    while remaining:
        imported = {t for s in remaining for t in edges.get(s, ()) if t in remaining}
        wave = sorted(remaining - imported)
        if not wave:                                      # import cycle: the module with the fewest importers alone
            count = {m: sum(1 for s in remaining if m in edges.get(s, ())) for m in remaining}
            wave = [min(sorted(remaining), key=lambda m: count[m])]
        order.append(wave)
        remaining -= set(wave)
    return order
