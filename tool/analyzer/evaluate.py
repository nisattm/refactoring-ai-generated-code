"""Fast evaluation of any Python code: the analyzer's part of the tool's ``Submission`` (docs/tool-api.md, 3.1).

    python tool/analyzer/evaluate.py <file.py or folder> [--out evaluation.json]

It runs the measuring parts of the study's analyzer (``scripts/analyzer``, ADR 003) unchanged: the AST scan, Radon
(CC, MI, lines), complexipy (cognitive complexity), Ruff (the smell rules) and jscpd (duplication), with the same
rules, thresholds and "counted once per smell, file and unit" rule. What is LMS-specific is left out:

- no module mapping (``modules.csv``): every file is a module, named by its import path (``clinic/billing.py`` ->
  ``clinic.billing``);
- no S22 (the LMS library list); an import that cannot run is the service's ``unsupported_import`` problem;
- no route-handler split of S03;
- S10 (deep nesting) from the AST instead of Pylint, which took 24 s on the LMS for this one rule: the blocks are
  counted as Pylint's R1702 counts them (``pylint_nesting``), more than 5 (``max-nested-blocks`` of
  ``scripts/analyzer/pylintrc``) is S10;
- no secondary tools (PyExamine, Vulture), no static LIB-TECH cases.

So ``smell_count`` here is not the experiments' smell count. It needs the tools of the ``refactoring-env`` image;
``tool/analyzer/run.py`` runs it there.
"""

from __future__ import annotations

import argparse
import ast
import collections
import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
for entry in (str(REPO), str(REPO / "scripts")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from analyzer import aggregate, build, collect  # noqa: E402  (scripts/analyzer, the study's analyzer)
from analyzer.astscan import resolve_class_relations, scan_files  # noqa: E402
from analyzer.graph import Graph, _resolve, sccs  # noqa: E402
from analyzer.tools import ToolFailure  # noqa: E402
from analyzer.workspace import Workspace  # noqa: E402

from tool.analyzer import names, score, structure  # noqa: E402

S10_NESTING = 5            # max-nested-blocks of scripts/analyzer/pylintrc: more than this is S10
HOTSPOTS = 5               # docs/tool-api.md, 3.1: the 5 functions with the highest problem score
SELECTED_MAX_LINES = score.SELECTED_MAX_LINES
SKIPPED_DIRS = {"__pycache__", "tests", "test", "venv", "env", "site-packages", "node_modules", "build", "dist"}
SKIPPED_FILES = ("test_", "conftest.py")


class _NoModules:
    """Stands in for the LMS module mapping: no file belongs to an LMS module."""

    @staticmethod
    def assign(_path: str):
        return None


NO_MODULES = _NoModules()


# --- workspace and import graph ------------------------------------------------------------------------------------

def _skipped(rel: Path) -> bool:
    if any(part in SKIPPED_DIRS or part.startswith(".") for part in rel.parts[:-1]):
        return True
    return rel.name.startswith(SKIPPED_FILES[0]) or rel.name.endswith("_test.py") or rel.name == SKIPPED_FILES[1]


def make_workspace(source: Path, keep_package_name: bool = False) -> Workspace:
    """Copy the ``.py`` files of ``source`` (a file or a folder) into a temporary folder, LF line endings.

    Paths and module names start at ``source``, as in the engine (``tool/refactor/codemap.py``), so that the names
    match the service's modules. With ``keep_package_name`` a folder that is itself a package keeps its name
    (``lms/core/db.py``), so that its own absolute imports (``from lms.core import x``) are found in the import graph.

    Test files are left out as in the analyzer (ADR 003, D1); so are hidden folders and virtual environments. A file
    that does not parse is left out too (``unparsable``): the analyzer would otherwise give no metric for the whole
    code, and the service already reports the file as a problem.
    """
    root = Path(tempfile.mkdtemp(prefix="tool-analyzer-"))
    pkg, run_dir = root / "src", root / "run"
    pkg.mkdir()
    run_dir.mkdir()
    base = source.parent if keep_package_name and source.is_dir() and (source / "__init__.py").is_file() else source
    pairs = [(source, Path(source.name))] if source.is_file() else \
        [(p, p.relative_to(base)) for p in sorted(source.rglob("*.py"))]
    files, excluded, unparsable, hashes = [], [], [], {}
    for path, rel in pairs:
        if _skipped(rel):
            excluded.append(rel.as_posix())
            continue
        data = path.read_bytes().replace(b"\r\n", b"\n")
        try:
            ast.parse(data)
        except (SyntaxError, ValueError):
            unparsable.append(rel.as_posix())
            continue
        (pkg / rel).parent.mkdir(parents=True, exist_ok=True)
        (pkg / rel).write_bytes(data)
        files.append(rel.as_posix())
        hashes[rel.as_posix()] = hashlib.sha256(data).hexdigest()
    combined = hashlib.sha256("".join(f"{hashes[f]}  {f}\n" for f in sorted(hashes)).encode()).hexdigest()
    ws = Workspace(root, pkg, run_dir, sorted(files), sorted(excluded), combined, hashes)
    ws.unparsable = sorted(unparsable)
    return ws


def module_name(rel: str) -> str:
    """Import path of a file: ``clinic/billing.py`` -> ``clinic.billing``, ``clinic/__init__.py`` -> ``clinic``."""
    parts = rel[:-3].split("/")
    if parts[-1] == "__init__" and len(parts) > 1:
        parts = parts[:-1]
    return ".".join(parts)


def import_graph(files: list[str], imports) -> Graph:
    """The analyzer's file-level import graph (``scripts/analyzer/graph.py``, ``build``), with modules named from the
    code root instead of from the ``lms`` package, so that ``from clinic.models import X`` finds ``clinic/models.py``."""
    module_of = {f: module_name(f) for f in files}
    file_of = {m: f for f, m in module_of.items()}
    graph = Graph("", module_of, file_of, {f: set() for f in files}, {f: set() for f in files})
    for row in imports:
        if row.path not in module_of:
            continue
        own = module_of[row.path]
        if row.level:
            package = own if row.path.endswith("__init__.py") else (own.rsplit(".", 1)[0] if "." in own else "")
            base = [p for p in package.split(".") if p]
            base = base[:len(base) - (row.level - 1)] if row.level > 1 else base
            root = ".".join(base + ([row.module] if row.module else []))
            candidates = [f"{root}.{n}" if root else n for n in row.names] + ([root] if root else [])
        elif row.module:
            candidates = [f"{row.module}.{n}" for n in row.names] + [row.module]
        else:
            candidates = list(row.names)
        for candidate in candidates:
            target = _resolve(candidate, file_of)
            if target and target != row.path:
                graph.edges_all[row.path].add(target)
                graph.import_counts[(row.path, target)] = graph.import_counts.get((row.path, target), 0) + 1
                if not row.in_function:
                    graph.edges_module[row.path].add(target)
    return graph


# --- smells and duplication ----------------------------------------------------------------------------------------

_BLOCKS = tuple(getattr(ast, n) for n in ("If", "For", "While", "Try", "TryStar") if hasattr(ast, n))
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def _is_elif(node: ast.If, parent: ast.AST, lines: list[str]) -> bool:
    if not (isinstance(parent, ast.If) and parent.orelse == [node]):
        return False
    return lines[node.lineno - 1][node.col_offset:].startswith("elif")


def pylint_nesting(func: ast.FunctionDef | ast.AsyncFunctionDef, lines: list[str]) -> int:
    """Deepest group of nested blocks as Pylint's R1702 counts it (pylint 4, ``_check_nested_blocks``).

    Only ``if``, ``for``, ``while`` and ``try`` are blocks (not ``with``, ``async for`` or ``match``); a block that is
    not directly inside the block above it (inside a ``with``, an ``except`` or a ``case``) starts a new group; an
    ``elif`` is not one level deeper; nested functions and classes are counted on their own.
    """
    stack: list[ast.AST] = []
    deepest = 0

    def visit(node: ast.AST) -> None:
        nonlocal deepest
        for child in ast.iter_child_nodes(node):
            if isinstance(child, _SCOPES):
                # Pylint empties its block list when it leaves a function (leave_functiondef), also a nested one
                if any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) for n in ast.walk(child)):
                    stack.clear()
                continue
            if isinstance(child, _BLOCKS):
                if node is func:
                    stack[:] = [child]
                else:
                    while stack and stack[-1] is not node:
                        stack.pop()
                    if isinstance(child, ast.If) and _is_elif(child, node, lines) and stack:
                        stack.pop()
                    stack.append(child)
                deepest = max(deepest, len(stack))
            visit(child)

    visit(func)
    return deepest


def nesting_smells(ws: Workspace, files: list[str]) -> dict[tuple[str, int], int]:
    """(file, line of ``def``) -> Pylint's nesting depth, for the functions deeper than ``S10_NESTING``."""
    found = {}
    for rel in files:
        source = (ws.pkg / rel).read_text(encoding="utf-8")
        lines = source.splitlines()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                depth = pylint_nesting(node, lines)
                if depth > S10_NESTING:
                    found[(rel, node.lineno)] = depth
    return found


def tool_smells(g: build.Gathered, units: list[dict], ws: Workspace) -> tuple[list[dict], bool]:
    """The analyzer's smell rows without S22, with S10 from the AST (as Pylint counts it); ``counted`` set again (D9)."""
    g.pylint = []                                   # S10 is added below, not from Pylint
    rows, available = build.build_smells(g, NO_MODULES)
    available.pop("S22", None)
    rows = [r for r in rows if r["s_id"] != "S22"]
    if available["S01"]:                            # the files could be parsed
        deep = nesting_smells(ws, ws.files)
        for u in units:
            depth = deep.get((u["path"], u["lineno"]))
            if depth:
                rows.append({"s_id": "S10", "tool": "ast", "rule": f"{depth} nested blocks", "path": u["path"],
                             "unit": u["qualname"], "line": u["lineno"]})
    else:
        available["S10"] = False
    rows = [{k: r[k] for k in ("s_id", "tool", "rule", "path", "unit", "line")} for r in rows]
    rows.sort(key=lambda r: (r["s_id"], r["path"], r["line"], r["rule"], r["unit"]))
    seen: set[tuple] = set()
    for row in rows:
        key = (row["s_id"], row["path"], row["unit"])
        row["counted"] = int(key not in seen)
        seen.add(key)
    return rows, all(available.values())


def _rel(name: str, ws: Workspace) -> str:
    path = Path(name)
    try:
        return path.resolve().relative_to(ws.pkg.resolve()).as_posix() if path.is_absolute() else path.as_posix()
    except ValueError:
        return path.as_posix()


def duplicated_lines(g: build.Gathered, ws: Workspace) -> dict[str, set[int]]:
    """File -> the lines inside a clone (both sides, union of the ranges)."""
    covered: dict[str, set[int]] = {}
    for c in g.jscpd.clones if g.jscpd else []:
        covered.setdefault(_rel(c.file_a, ws), set()).update(range(c.start_a, c.end_a + 1))
        covered.setdefault(_rel(c.file_b, ws), set()).update(range(c.start_b, c.end_b + 1))
    return covered


def _innermost(units: list[dict], line: int) -> dict | None:
    best = None
    for u in units:
        if u["lineno"] <= line <= u["end_lineno"] and (best is None or u["lines"] < best["lines"]):
            best = u
    return best


# --- the evaluation ------------------------------------------------------------------------------------------------

def _round(metrics: dict) -> dict:
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in metrics.items()}


def evaluate(source: Path, keep_package_name: bool = False, max_lines: int = SELECTED_MAX_LINES,
             all_functions: bool = False) -> dict:
    """Metrics, smells, problem scores, hotspots and suggested modules of the code in ``source``. With
    ``all_functions`` also ``functions``: every function as in ``hotspots`` (the engine's measurement,
    tool/refactor/engine.py ``DockerToolkit.measure``; the service does not send it)."""
    clock = time.perf_counter()
    ws = make_workspace(source, keep_package_name)
    try:
        result = _evaluate(ws, max_lines)
        if not all_functions:
            result.pop("functions", None)
    finally:
        ws.close()
    result["evaluation_s"] = round(time.perf_counter() - clock, 2)
    return result


def _attempt(failures: list[ToolFailure], fn):
    try:
        return fn()
    except ToolFailure as failure:
        failures.append(failure)
        return None


def _evaluate(ws: Workspace, max_lines: int) -> dict:
    failures: list[ToolFailure] = []
    timings: dict[str, float] = {}
    raw = ws.root / "raw"
    raw.mkdir()
    scan = scan_files(ws.pkg, ws.files)
    resolve_class_relations(scan.classes)
    unparsable = sorted(p for p, f in scan.files.items() if f.parse_error)
    if unparsable:
        failures.append(ToolFailure("ast", f"{len(unparsable)} file(s) cannot be parsed", "fileset", unparsable))
    g = build.Gathered(scan, import_graph(ws.files, scan.imports), failures=failures)
    if ws.files and not unparsable:
        expected_cc = {u.path for u in scan.units} | {c.path for c in scan.classes}
        g.radon = _attempt(failures, lambda: collect.collect_radon(ws, raw, timings, expected_cc))
        g.cognitive = _attempt(failures, lambda: collect.collect_complexipy(ws, raw, timings))
        g.ruff = _attempt(failures, lambda: collect.collect_ruff(ws, raw, timings))
        g.jscpd = _attempt(failures, lambda: collect.collect_jscpd(ws, raw, timings))

    units = build.build_units(g, NO_MODULES)
    files = build.build_files(g, ws.files, NO_MODULES)
    smells, complete = tool_smells(g, units, ws)
    covered = duplicated_lines(g, ws)
    dup_counts = {path: len(lines) for path, lines in covered.items()}
    read_lines = {_rel(f, ws): lines for f, (_, lines) in g.jscpd.read.items()} if g.jscpd else {}
    counted = [s for s in smells if s["counted"]]

    project = aggregate.stats(units, files, smells, dup_counts, read_lines, complete)
    metrics = {"mean_cc": project["mean_cc"], "mean_cognitive": project["mean_cognitive"],
               "mi_weighted": project["mi_weighted"],
               "duplication_pct": g.jscpd.stats["percentage"] if g.jscpd else None,
               "smell_count": project["smells"]}
    if unparsable:
        metrics = dict.fromkeys(metrics)

    modules, functions = [], []
    for f in files:
        path = f["path"]
        mine = [u for u in units if u["path"] == path]
        mine_smells = [s for s in counted if s["path"] == path]
        stats = aggregate.stats(mine, [f], [s for s in smells if s["path"] == path], dup_counts, read_lines, complete)
        if stats["duplication_pct"] is None and not dup_counts.get(path) and g.jscpd:
            stats["duplication_pct"] = 0.0          # jscpd did not read a small file: nothing duplicated in it
        by_qualname: dict[str, dict] = {}
        for u in mine:
            by_qualname.setdefault(u["qualname"], u)
        smells_of: dict[str, list[str]] = collections.defaultdict(list)
        module_smells = 0
        for s in mine_smells:
            if s["unit"] in by_qualname:
                smells_of[by_qualname[s["unit"]]["unit_id"]].append(s["s_id"])
            else:
                module_smells += 1
        dup_of: dict[str, int] = collections.Counter()
        module_dup = 0
        for line in covered.get(path, ()):
            owner = _innermost(mine, line)
            if owner is None:
                module_dup += 1
            else:
                dup_of[owner["unit_id"]] += 1
        scores = []
        for u in mine:
            value, parts = score.function_score(u["cc"], u["cognitive"], len(smells_of[u["unit_id"]]), dup_of[u["unit_id"]])
            scores.append(value)
            functions.append({
                "module": module_name(path), "path": path, "unit": u["qualname"], "line": u["lineno"],
                "end_line": u["end_lineno"], "lines": u["lines"], "params": u["params"], "nesting": u["nesting"],
                "cc": u["cc"], "cognitive": u["cognitive"], "smells": sorted(smells_of[u["unit_id"]]),
                "problem_score": value, "problem_score_parts": parts})
        value, parts = score.module_score(scores, module_dup, module_smells)
        smell_counts = collections.Counter(s["s_id"] for s in mine_smells)
        modules.append({
            "name": module_name(path), "path": path, "lines": f["loc"], "sloc": f["sloc"],
            "imports": sorted(module_name(t) for t in g.graph.edges_all.get(path, ())),
            "metrics": _round({"mean_cc": stats["mean_cc"], "mean_cognitive": stats["mean_cognitive"],
                               "mi_weighted": stats["mi_weighted"], "duplication_pct": stats["duplication_pct"],
                               "smell_count": stats["smells"]}),
            "smell_counts": dict(sorted(smell_counts.items())),
            "smells": [{"id": s["s_id"], "name": names.name(s["s_id"]), "name_tr": names.name_tr(s["s_id"]),
                        "rule": s["rule"], "path": s["path"], "unit": s["unit"], "line": s["line"]}
                       for s in mine_smells],
            "problem_score": value, "problem_score_parts": parts,
            # __init__.py is measured but is not a module the engine refactors (tool/refactor/codemap.py)
            "refactorable": not path.endswith("__init__.py"),
        })

    refactorable = {m["path"] for m in modules if m["refactorable"]}
    hotspots = sorted((h for h in functions if h["problem_score"] > score.BASELINE and h["path"] in refactorable),
                      key=lambda h: (-h["problem_score"], h["path"], h["line"]))[:HOTSPOTS]
    suggested = score.suggest([m for m in modules if m["refactorable"]], max_lines)
    if len(modules) == 1:
        suggested = [modules[0]["name"]]            # one file: that module (docs/tool-api.md, 3.1)
    return {
        "lines": sum(f["loc"] or 0 for f in files),
        "sloc": sum(f["sloc"] or 0 for f in files),
        "modules": modules,
        "metrics": _round(metrics),
        "smell_counts": {s: sum(1 for x in counted if x["s_id"] == s) for s in names.TOOL_SMELL_IDS} if complete else None,
        "hotspots": hotspots,
        "functions": functions,
        "suggested_modules": suggested,
        "problem_score_version": score.VERSION,
        "files_excluded": ws.excluded,
        "files_unparsable": ws.unparsable,
        "architecture": structure.extract({f: (ws.pkg / f).read_bytes() for f in ws.files}),
        "import_cycles": [[module_name(p) for p in members] for members in sccs(g.graph.edges_all)],
        "tool_seconds": timings,
        "failures": [{"tool": f.tool, "kind": f.kind, "reason": f.reason, "files": f.files[:20]} for f in failures],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate Python code for the refactoring tool")
    parser.add_argument("code", type=Path, help="a .py file or a folder")
    parser.add_argument("--out", type=Path, help="write the JSON here (default: standard output)")
    parser.add_argument("--keep-package-name", action="store_true",
                        help="a folder that is a package keeps its name in paths and module names (lms/core/db.py)")
    parser.add_argument("--functions", action="store_true",
                        help="also list every function (functions), not only the 5 hotspots")
    parser.add_argument("--max-lines", type=int, default=SELECTED_MAX_LINES,
                        help="the suggested modules together stay within this many lines")
    args = parser.parse_args(argv)
    if not args.code.exists():
        print(f"not found: {args.code}", file=sys.stderr)
        return 2
    result = evaluate(args.code.resolve(), args.keep_package_name, args.max_lines, args.functions)
    text = json.dumps(result, indent=2, ensure_ascii=False)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 4 if result["failures"] else 0


if __name__ == "__main__":
    sys.exit(main())
