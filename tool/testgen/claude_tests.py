"""Which functions Claude should write tests for, and the prompt for it.

Week 8, test generation, task 2 (and the plan B of task 4). Pynguin runs first;
Claude only gets the functions that Pynguin's stable tests leave with uncovered
lines. If Pynguin failed (or ``--all``), Claude gets every function (plan B).
The call is separate from the refactoring call and never sees it.

Usage (in the ``refactoring-pynguin`` image, see ``generate.sh``)::

    python claude_tests.py --code <code folder> --module <name> --out <folder> [--coverage <coverage.json>] [--all]

Writes ``<out>/targets.json`` (functions and why) and one prompt per batch of at
most ``--batch`` functions (``prompt_<i>.txt``, the test file ``test_<module>_claude_<i>.py``);
the batches run as parallel Claude calls. Prints the number of batches; 0 means
Claude is not needed. ``--merge`` joins the batch test files into
``test_<module>_claude.py`` afterwards.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

IMPORT_TIMEOUT_S = 30


def module_file(code: Path, module: str) -> Path:
    base = code.joinpath(*module.split("."))
    return base / "__init__.py" if base.is_dir() else base.with_suffix(".py")


def functions(tree: ast.Module) -> list[tuple[str, int, int]]:
    """Public functions and methods of the module: (qualified name, first line, last line)."""
    defs = (ast.FunctionDef, ast.AsyncFunctionDef)
    found = []
    for node in tree.body:
        if isinstance(node, defs) and not node.name.startswith("_"):
            found.append((node.name, node.lineno, node.end_lineno or node.lineno))
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            for item in node.body:
                if isinstance(item, defs) and (not item.name.startswith("_") or item.name == "__init__"):
                    found.append((f"{node.name}.{item.name}", item.lineno, item.end_lineno or item.lineno))
    return found


def missing_lines(coverage: dict, source: Path) -> set[int] | None:
    """Missing lines of the module in a coverage.py JSON report, or None if the module is not in it."""
    for name, data in coverage.get("files", {}).items():
        if Path(name).name == source.name and Path(name).parent.name == source.parent.name:
            return set(data.get("missing_lines", []))
    for name, data in coverage.get("files", {}).items():
        if Path(name).name == source.name:
            return set(data.get("missing_lines", []))
    return None


def targets(source: Path, coverage: dict | None, everything: bool = False) -> list[dict]:
    tree = ast.parse(source.read_text(encoding="utf-8"))
    missing = None if (everything or coverage is None) else missing_lines(coverage, source)
    result = []
    for name, first, last in functions(tree):
        if missing is None:
            result.append({"function": name, "reason": "plan B (no Pynguin tests)" if everything or coverage is None
                           else "module not in coverage report"})
            continue
        lines = sorted(line for line in missing if first <= line <= last)
        if lines:
            result.append({"function": name, "reason": "uncovered lines", "lines": lines})
    return result


PROMPT = """You write characterization tests in Python for a refactoring tool.

Module under test: `{module}` (file `{path}`, read it with the Read tool). Tests import it with `import {module}`.

Write ONE file, `{test_file}`, with pytest tests for these functions:
{targets}

Rules:
- The tests record what the code does NOW (its current behaviour), even where that behaviour looks wrong.
- Read the code and work out the exact results by hand; assert exact values, and use `pytest.raises(<exact exception class>)` where the code raises.
- Use only the public interface: public functions, classes, methods and attributes. Never read or assert private names (starting with `_`) or type names.
- Cover each listed function with AT MOST {max_tests} tests: one normal case, the boundaries in the code, and each branch
  with uncovered lines{lines_hint} once. Several asserts in one test are fine; do not test the same branch twice.
- Every test is independent and deterministic: no network, no files outside `tmp_path`, no time, no randomness.
- Standard library and pytest only. No other files, no explanations: write the test file and stop.{names_rule}
"""

NAMES_RULE = """
- Other calls write tests for other functions of the same module into other files, which are joined later: start the
  name of every test with `test_{prefix}_` and of every helper function or constant with `_{prefix}_`."""


def prompt(module: str, path: str, test_file: str, items: list[dict], prefix: str | None = None,
           max_tests: int = 4) -> str:
    listed = "\n".join(
        f"- `{t['function']}`" + (f" (uncovered lines {', '.join(map(str, t['lines']))})" if t.get("lines") else "")
        for t in items)
    hint = " (line numbers above)" if any(t.get("lines") for t in items) else ""
    names_rule = NAMES_RULE.format(prefix=prefix) if prefix else ""
    return PROMPT.format(module=module, path=path, test_file=test_file, targets=listed, lines_hint=hint,
                         names_rule=names_rule, max_tests=max_tests)


def batches(items: list[dict], size: int) -> list[list[dict]]:
    """Split the targets into at most ceil(n / size) groups of nearly equal size (one Claude call each)."""
    if not items:
        return []
    count = -(-len(items) // max(size, 1))
    return [items[i::count] for i in range(count)]


def broken(part: Path, code: Path | None) -> str | None:
    """Why a batch's test file cannot join the others, or None. One bad batch must not take the others' tests with
    it: a syntax error stopped the merge, and an import that fails stops the collection of the whole joined file
    (the tests of the good batches then all fail and stabilize.py drops them)."""
    try:
        tree = ast.parse(part.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError) as error:
        return f"does not parse: {error}"
    lines = [ast.unparse(n) for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    if code is None or not lines:
        return None
    env = {**os.environ, "PYTHONPATH": str(code), "PYTHONDONTWRITEBYTECODE": "1"}
    try:   # a separate process: the code under test is imported, as pytest will import it
        proc = subprocess.run([sys.executable, "-c", "\n".join(lines)], cwd=tempfile.gettempdir(), env=env,
                              capture_output=True, text=True, timeout=IMPORT_TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired:
        return f"its imports did not finish in {IMPORT_TIMEOUT_S} s"
    if proc.returncode:
        return "an import fails: " + (proc.stderr.strip().splitlines() or ["error"])[-1]
    return None


def merge(parts: list[Path], target: Path, code: Path | None = None) -> dict:
    """Join the test files of the batches into one file (the name the engine expects).

    Imports are kept once and moved to the top. A top-level name defined by two parts (the prompt asks for
    prefixes, so this is rare) is kept from the first part only; tests that needed the other one then fail on the
    original code and are dropped by stabilize.py. A part that does not parse, or (with ``code``) whose imports
    fail, is left out and named in ``broken_parts``; the other parts are joined."""
    imports: list[str] = []
    body: list[str] = []
    seen: set[str] = set()
    skipped: list[str] = []
    left_out: list[dict] = []
    for part in parts:
        reason = broken(part, code)
        if reason:
            left_out.append({"file": part.name, "reason": reason[:300]})
            continue
        tree = ast.parse(part.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                line = ast.unparse(node)
                if line not in imports:
                    imports.append(line)
                continue
            names = ([node.name] if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                     else [t.id for t in getattr(node, "targets", []) if isinstance(t, ast.Name)])
            if any(n in seen for n in names):
                skipped += [n for n in names if n in seen]
                continue
            seen.update(names)
            body.append(ast.unparse(node))
    future = [i for i in imports if i.startswith("from __future__")]
    rest = [i for i in imports if not i.startswith("from __future__")]
    if body:   # every part broken: no file, as when Claude wrote none (generate.sh then skips stabilize.py)
        target.write_text("\n".join(future + rest) + "\n\n\n" + "\n\n\n".join(body) + "\n", encoding="utf-8")
    return {"parts": len(parts), "duplicate_names_skipped": skipped, "broken_parts": left_out}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--code", type=Path, required=True)
    parser.add_argument("--module", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--coverage", type=Path, help="coverage.json of the stable Pynguin tests")
    parser.add_argument("--all", action="store_true", help="plan B: every public function")
    parser.add_argument("--code-in-claude", default="/work/code", help="code folder as Claude sees it")
    parser.add_argument("--out-in-claude", default="/work/out", help="output folder as Claude sees it")
    parser.add_argument("--batch", type=int, default=5, help="functions per Claude call (default 5)")
    parser.add_argument("--max-tests", type=int, default=4, help="tests per function asked for (default 4)")
    parser.add_argument("--merge", action="store_true", help="join the batch files test_<module>_claude_<i>.py")
    args = parser.parse_args(argv)

    stem = args.module.replace(".", "_")
    if args.merge:
        parts = sorted(args.out.glob(f"test_{stem}_claude_*.py"), key=lambda p: int(p.stem.rsplit("_", 1)[1]))
        if parts:
            info = merge(parts, args.out / f"test_{stem}_claude.py", args.code)
            (args.out / "merge.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
        print(len(parts))
        return 0

    source = module_file(args.code, args.module)
    coverage = None
    if args.coverage and args.coverage.is_file():
        coverage = json.loads(args.coverage.read_text(encoding="utf-8"))
    items = targets(source, coverage, args.all)

    args.out.mkdir(parents=True, exist_ok=True)
    rel = source.relative_to(args.code).as_posix()
    groups = batches(items, args.batch)
    (args.out / "targets.json").write_text(json.dumps(items, indent=2) + "\n", encoding="utf-8")
    for i, group in enumerate(groups, 1):
        test_file = f"{args.out_in_claude}/test_{stem}_claude_{i}.py"
        prefix = f"b{i}" if len(groups) > 1 else None
        (args.out / f"prompt_{i}.txt").write_text(
            prompt(args.module, f"{args.code_in_claude}/{rel}", test_file, group, prefix, args.max_tests),
            encoding="utf-8")
    print(len(groups))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
