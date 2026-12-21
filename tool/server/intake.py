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
import keyword
import re
import shutil
import stat
import sys
import zipfile
import zlib
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "refactor"))
import codemap  # noqa: E402  (tool/refactor/codemap.py)

FILE_MAX_LINES = 1000         # docs/tool-api.md, section 8
PROJECT_MAX_LINES = 10_000
SELECTED_MAX_LINES = 3_000
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_ZIP_FILES = 2_000         # .py files in a zip
MAX_ZIP_ENTRIES = 20_000      # all entries, .py or not (a zip of many empty entries is slow to read)
MAX_UNPACKED_BYTES = 50 * 1024 * 1024
SUGGESTED = 3                 # modules suggested in a zip (plan, "Zip")


def problem(code: str, message: str, path: str, **more: object) -> dict:
    return {"code": code, "message": message, "path": path, **more}


def problems_of(code: str, path: str, internal: frozenset[str] = frozenset(),
                max_lines: int | None = FILE_MAX_LINES) -> list[dict]:
    """The reasons one file cannot be refactored. ``internal``: top-level names of the project's own packages and
    modules, which are not outside imports."""
    if not path.lower().endswith(".py"):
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



def importable(name: str) -> bool:
    """A dotted module name Python can import: every part an identifier and not a keyword (``my-pkg``, ``1st``,
    ``car_rental 1`` and ``class`` are not)."""
    return all(part.isidentifier() and not keyword.iskeyword(part) for part in name.split("."))


def importable_name(stem: str) -> str:
    """A name close to ``stem`` that can be imported: other characters become ``_``, a leading digit gets ``_``
    before it, a keyword gets ``_`` after it (``car_rental_yeni 1`` → ``car_rental_yeni_1``)."""
    name = re.sub(r"\W", "_", stem.strip()) or "module"
    name = "_" + name if name[0].isdigit() else name
    return name + "_" if keyword.iskeyword(name) else name


def name_problems(filename: str) -> list[dict]:
    """A single file is the module named after it (``codemap``), so its name must be importable; otherwise the
    tests and the engine cannot import it, and every call of the job is spent for nothing (#289)."""
    stem = PurePosixPath(filename).stem
    if not filename.lower().endswith(".py") or importable(stem):
        return []
    suggestion = importable_name(stem) + ".py"
    return [problem("bad_module_name", f"'{stem}' cannot be imported as a module name; rename the file, "
                    f"e.g. {suggestion}", filename, suggestion=suggestion)]

WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def safe_part(part: str) -> bool:
    """A path part that means the same on every system: no drive (``C:``, ``a/Z:/x.py``), no ``..``, no character
    Windows refuses in a name (``<>:"|?*`` and control characters), no part that Windows changes (trailing dot or
    space, reserved device names)."""
    return (part not in ("", ".", "..") and not any(ch in '<>:"|?*' or ord(ch) < 32 for ch in part)
            and not part.endswith((".", " ")) and part.split(".")[0].lower() not in WINDOWS_RESERVED)


def unpack(data: bytes, target: Path) -> list[dict]:
    """Write the ``.py`` files of the zip ``data`` under ``target``; returns the problems that stop the whole zip.
    A single folder around everything (a zipped project folder) is dropped unless it is itself a package. A zip
    that cannot be read to the end (bad CRC, broken data, encryption, an unsupported compression) is ``bad_zip``
    and leaves nothing behind."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        infos = archive.infolist()
    except (zipfile.BadZipFile, zlib.error, ValueError, NotImplementedError, EOFError):
        return [problem("bad_zip", "The file is not a valid zip", "")]
    if len(infos) > MAX_ZIP_ENTRIES:
        return [problem("too_large", f"At most {MAX_ZIP_ENTRIES} entries in a zip", "")]
    members: list[tuple[PurePosixPath, zipfile.ZipInfo]] = []
    for info in infos:
        rel = PurePosixPath(info.filename.replace("\\", "/"))
        if info.is_dir() or rel.suffix.lower() != ".py":
            continue
        if rel.is_absolute() or not all(safe_part(part) for part in rel.parts) or stat.S_ISLNK(info.external_attr >> 16):
            continue  # never outside the target, never a link
        if any(part.startswith(".") or part in ("__pycache__", "__MACOSX", "site-packages", "venv") for part in rel.parts):
            continue
        members.append((rel, info))
    if not members:
        return [problem("empty", "The zip has no Python files", "")]
    if len(members) > MAX_ZIP_FILES or sum(info.file_size for _, info in members) > MAX_UNPACKED_BYTES:
        return [problem("too_large", f"At most {MAX_ZIP_FILES} Python files and "
                                     f"{MAX_UNPACKED_BYTES // 2**20} MB unpacked", "")]
    if any(info.flag_bits & 0x1 for _, info in members):
        return [problem("bad_zip", "The zip is encrypted", "")]
    tops = {rel.parts[0] for rel, _ in members}
    if len(tops) == 1 and all(len(rel.parts) > 1 for rel, _ in members):
        top = next(iter(tops))
        if PurePosixPath(top, "__init__.py") not in {rel for rel, _ in members}:
            members = [(PurePosixPath(*rel.parts[1:]), info) for rel, info in members]
    seen: dict[str, str] = {}
    for rel, _ in members:  # Windows (and macOS) do not tell A.py from a.py
        key = rel.as_posix().lower()
        if key in seen:
            return [problem("duplicate_name", f"'{seen[key]}' and '{rel.as_posix()}' are the same file on Windows",
                            rel.as_posix())]
        seen[key] = rel.as_posix()
    root = target.resolve()
    try:
        for rel, info in members:
            path = target.joinpath(*rel.parts)
            if not path.resolve().is_relative_to(root):
                continue  # a last check; safe_part should already have stopped it
            path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source:
                content = source.read(MAX_UNPACKED_BYTES + 1)
            path.write_bytes(content.removeprefix(b"\xef\xbb\xbf"))  # a BOM would be a syntax error for ast
    except (zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError, EOFError, OSError) as error:
        shutil.rmtree(target, ignore_errors=True)
        target.mkdir(parents=True, exist_ok=True)
        return [problem("bad_zip", f"The zip cannot be read: {type(error).__name__}", "")]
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
    # the project's own names at any depth: src layouts (proj/src/pkg) and scripts next to their helpers import
    # them without the folders above
    internal = frozenset(path.name if path.is_dir() else path.stem for path in root.rglob("*")
                         if path.is_dir() or path.suffix == ".py")
    entries, problems, total = [], [], 0
    for module in modules:
        try:
            code = (root / module["path"]).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            code, found = "", [problem("not_text", "The file is not UTF-8 text", module["path"])]
        else:
            found = problems_of(code, module["path"], internal)  # the engine takes at most 1.000 lines a module
        if not importable(module["name"]):
            found = [problem("bad_module_name", "The name cannot be imported (my-pkg, 1st.py)", module["path"]),
                     *found]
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
    suggested, chosen_lines = [], 0  # the largest modules that fit the limit of a job together
    for entry in sorted(usable, key=lambda e: -e["lines"]):
        if len(suggested) < SUGGESTED and chosen_lines + entry["lines"] <= SELECTED_MAX_LINES:
            suggested.append(entry["name"])
            chosen_lines += entry["lines"]
    suggested = suggested if not blocked else []
    return {"modules": entries, "problems": problems, "lines": total, "supported": not blocked,
            "suggested_modules": suggested}
