"""SAMPLE DATA ONLY, for the architecture view of the screens (#297) until the analyzer (#292, İlay) and the service
(#291, Işıl) give the real field. Delete this file when they land.

Writes a draft ``architecture`` field (docs/tool-api.md, "Mimari (taslak)") into the stored data of a finished job:
``submission.json`` gets the code as it was sent, every ``runs[]`` entry of ``job.json`` the code after that run (the
engine's ``runs/<approach>/final`` folder). The service passes both through unchanged, so the screens show them.
Only the standard library; reads the code, never runs it.

    python tool/dev/architecture_sample.py <TOOL_DATA folder> <job_id> [<job_id> ...]
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path


def module_name(path: Path, root: Path) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    text = f"({ast.unparse(node.args)})"
    return text + (f" -> {ast.unparse(node.returns)}" if node.returns else "")


def resolve_import(node: ast.ImportFrom, current: str, is_package: bool) -> str:
    if not node.level:
        return node.module or ""
    base = current.split(".")
    base = base if is_package else base[:-1]
    base = base[: len(base) - (node.level - 1)] if node.level > 1 else base
    return ".".join([*base, *([node.module] if node.module else [])])


def extract(files: dict[str, tuple[str, bool]]) -> dict:
    """files: module name -> (source, is_package)."""
    trees = {}
    for name, (source, _) in sorted(files.items()):
        try:
            trees[name] = ast.parse(source)
        except SyntaxError:
            continue  # a file that cannot be parsed spoils nothing else
    modules, classes, functions = [], [], []
    for name, tree in trees.items():
        is_package = files[name][1]
        imports, imported = set(), {}  # imported: a local name -> "module.Name"
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    target = next((m for m in trees if alias.name == m or alias.name.startswith(m + ".")), None)
                    if target and target != name:
                        imports.add(target)
            elif isinstance(node, ast.ImportFrom):
                source = resolve_import(node, name, is_package)
                for alias in node.names:
                    full = f"{source}.{alias.name}" if source else alias.name
                    if full in trees and full != name:
                        imports.add(full)
                    elif source in trees and source != name:
                        imports.add(source)
                        imported[alias.asname or alias.name] = f"{source}.{alias.name}"
        modules.append({"name": name, "path": None, "imports": sorted(imports)})
        local = {n.name for n in tree.body if isinstance(n, ast.ClassDef)}
        resolve = lambda n: f"{name}.{n}" if n in local else imported.get(n)  # noqa: E731
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions.append({"module": name, "name": node.name, "signature": signature(node)})
            if not isinstance(node, ast.ClassDef):
                continue
            bases = [resolve(ast.unparse(b)) or ast.unparse(b) for b in node.bases]
            fields, methods, uses = [], [], set()
            for item in node.body:
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    fields.append(item.target.id)
                elif isinstance(item, ast.Assign):
                    fields += [t.id for t in item.targets if isinstance(t, ast.Name)]
                elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    methods.append({"name": item.name, "signature": signature(item)})
            for sub in ast.walk(node):
                if (isinstance(sub, ast.Attribute) and isinstance(sub.ctx, ast.Store) and isinstance(sub.value, ast.Name)
                        and sub.value.id == "self" and sub.attr not in fields):
                    fields.append(sub.attr)
                if isinstance(sub, ast.Name):
                    target = resolve(sub.id)
                    if target and target != f"{name}.{node.name}" and target not in bases:
                        uses.add(target)
            classes.append({"id": f"{name}.{node.name}", "name": node.name, "module": name, "bases": bases,
                            "fields": fields, "methods": methods, "uses": sorted(uses)})
    known = {m["name"] for m in modules}
    class_ids = {c["id"] for c in classes}
    for cls in classes:
        cls["uses"] = [u for u in cls["uses"] if u in class_ids]  # an imported function is not a class
    for module in modules:
        module["imports"] = [m for m in module["imports"] if m in known]
    return {"schema_version": 1, "modules": modules, "classes": classes, "functions": functions}


def read_tree(root: Path) -> dict[str, tuple[str, bool]]:
    if root.is_file():
        return {root.stem: (root.read_text(encoding="utf-8", errors="replace"), False)}
    return {module_name(p, root): (p.read_text(encoding="utf-8", errors="replace"), p.name == "__init__.py")
            for p in sorted(root.rglob("*.py"))}


def with_paths(arch: dict, root: Path) -> dict:
    for module in arch["modules"]:
        path = Path(*module["name"].split("."))
        module["path"] = (path.with_suffix(".py") if (root / path.with_suffix(".py")).exists()
                          else path / "__init__.py").as_posix() if root.is_dir() else root.name
    return arch


def main(data: Path, job_ids: list[str]) -> None:
    for job_id in job_ids:
        job_file = data / "jobs" / job_id / "job.json"
        job = json.loads(job_file.read_text(encoding="utf-8"))
        sub_dir = data / "submissions" / job["submission_id"]
        sub_file = sub_dir / "submission.json"
        submission = json.loads(sub_file.read_text(encoding="utf-8"))
        before_root = sub_dir / "code" if (sub_dir / "code").is_dir() else sub_dir / submission["filename"]
        submission["architecture"] = with_paths(extract(read_tree(before_root)), before_root)
        sub_file.write_text(json.dumps(submission, ensure_ascii=False, indent=2), encoding="utf-8")
        for run in job.get("runs") or []:
            final = data / "jobs" / job_id / "runs" / run["approach"] / "final"
            if not final.is_dir():
                continue
            root = final / submission["filename"] if (final / submission["filename"]).is_file() else final
            run["architecture"] = with_paths(extract(read_tree(root)), root)
        job_file.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        print(job_id, "before:", len(submission["architecture"]["classes"]), "classes;",
              ", ".join(f"{r['approach']}: {len(r.get('architecture', {}).get('classes', []))}" for r in job.get("runs") or []))


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2:])
