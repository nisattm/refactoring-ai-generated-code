"""Code that comes into the tool: a pasted or uploaded ``.py`` file, or a ``.zip`` of a project (docs/tool-api.md,
2.1 and 3.1). Modules are found with the engine's own rules (``tool/refactor/codemap.py``), so their names are the ones
the engine and the test generation use.

A zip is untrusted input: only ``.py`` files are unpacked, never outside the target folder, never links, and the
number and size of the files are limited before anything is written.
"""
from __future__ import annotations

import ast
import hashlib
import io
import stat
import sys
import zipfile
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "refactor"))
import codemap  # noqa: E402  (tool/refactor/codemap.py)

FILE_MAX_LINES = 1000         # docs/tool-api.md, section 8
PROJECT_MAX_LINES = 10_000
SELECTED_MAX_LINES = 3_000
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_ZIP_FILES = 2_000         # .py files in a zip
MAX_UNPACKED_BYTES = 50 * 1024 * 1024
SUGGESTED = 3                 # modules suggested in a zip (plan, "Zip")


def problem(code: str, message: str, path: str, **more: object) -> dict:
    return {"code": code, "message": message, "path": path, **more}


def problems_of(code: str, path: str, internal: frozenset[str] = frozenset(),
                max_lines: int | None = FILE_MAX_LINES) -> list[dict]:
    """The reasons one file cannot be refactored. ``internal``: top-level names of the project's own packages and
    modules, which are not outside imports."""
    if not path.endswith(".py"):
        return [problem("not_python", "Only Python files are supported", path)]
    if not code.strip():
        return [problem("empty", "The file is empty", path)]
    lines = len(code.splitlines())
    if max_lines is not None and lines > max_lines:
        return [problem("too_many_lines", f"{lines} lines; the limit is {max_lines}", path)]
    try:
        tree = ast.parse(code, filename=path)
    except SyntaxError as error:
        return [problem("syntax_error", f"line {error.lineno}: {error.msg}", path)]
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        else:
            continue
        for name in names:
            top = name.split(".")[0]
            if top not in sys.stdlib_module_names and top not in internal:
                found.append(problem("unsupported_import", f"'{top}' is not in the standard library", path,
                                     line=node.lineno))
    return found


def unpack(data: bytes, target: Path) -> list[dict]:
    """Write the ``.py`` files of the zip ``data`` under ``target``; returns the problems that stop the whole zip.
    A single folder around everything (a zipped project folder) is dropped unless it is itself a package."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return [problem("bad_zip", "The file is not a valid zip", "")]
    members: list[tuple[PurePosixPath, zipfile.ZipInfo]] = []
    for info in archive.infolist():
        name = info.filename.replace("\\", "/")
        rel = PurePosixPath(name)
        if info.is_dir() or rel.suffix != ".py":
            continue
        if rel.is_absolute() or ".." in rel.parts or ":" in rel.parts[0] or stat.S_ISLNK(info.external_attr >> 16):
            continue  # never outside the target, never a link
        if any(part.startswith(".") or part in ("__pycache__", "__MACOSX", "site-packages", "venv") for part in rel.parts):
            continue
        members.append((rel, info))
    if not members:
        return [problem("empty", "The zip has no Python files", "")]
    if len(members) > MAX_ZIP_FILES or sum(info.file_size for _, info in members) > MAX_UNPACKED_BYTES:
        return [problem("too_large", f"At most {MAX_ZIP_FILES} Python files and "
                                     f"{MAX_UNPACKED_BYTES // 2**20} MB unpacked", "")]
    tops = {rel.parts[0] for rel, _ in members}
    if len(tops) == 1 and all(len(rel.parts) > 1 for rel, _ in members):
        top = next(iter(tops))
        if PurePosixPath(top, "__init__.py") not in {rel for rel, _ in members}:
            members = [(PurePosixPath(*rel.parts[1:]), info) for rel, info in members]
    for rel, info in members:
        path = target.joinpath(*rel.parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(info) as source:
            data_ = source.read(MAX_UNPACKED_BYTES + 1)
        path.write_bytes(data_)
    return []


def project_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.py")):
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    return "sha256:" + digest.hexdigest()


def describe_project(root: Path) -> dict:
    """Modules, imports, lines and problems of an unpacked project. A module with a problem stays in the list but
    is not ``supported``, so it cannot be selected; the project is supported while at least one module is.
    ``suggested_modules`` is a stand-in (the largest supported modules) until the analyzer's problem score."""
    modules = codemap.discover(root)
    edges = codemap.import_edges(root, modules)
    internal = frozenset(path.name if path.is_dir() else path.stem
                         for path in root.iterdir() if path.is_dir() or path.suffix == ".py")
    entries, problems, total = [], [], 0
    for module in modules:
        try:
            code = (root / module["path"]).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            code, found = "", [problem("not_text", "The file is not UTF-8 text", module["path"])]
        else:
            found = problems_of(code, module["path"], internal, max_lines=None)
        lines = len(code.splitlines())
        total += lines
        problems += [{**p, "module": module["name"]} for p in found]
        entries.append({"name": module["name"], "path": module["path"], "lines": lines,
                        "imports": sorted(edges.get(module["name"], ())), "supported": not found,
                        "problems": found, "metrics": None, "smells": [], "problem_score": None})
    if not entries:
        problems.append(problem("empty", "No modules: only test files or __init__.py", ""))
    if total > PROJECT_MAX_LINES:
        problems.insert(0, problem("too_many_lines", f"{total} lines; the limit is {PROJECT_MAX_LINES}", ""))
    usable = [e for e in entries if e["supported"]]
    blocked = total > PROJECT_MAX_LINES or not usable
    suggested = [e["name"] for e in sorted(usable, key=lambda e: -e["lines"])[:SUGGESTED]] if not blocked else []
    return {"modules": entries, "problems": problems, "lines": total, "supported": not blocked,
            "suggested_modules": suggested}
