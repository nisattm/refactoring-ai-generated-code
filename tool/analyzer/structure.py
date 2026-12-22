"""Class structure and dependency graph of Python code, before and after (#292; docs/tool-api.md, 3.4.1).

    python tool/analyzer/structure.py <file.py or folder> [--mermaid] [--against <file.py or folder>]

- ``extract(files)``: modules with their imports, classes (fields, methods with signatures, bases, relations) and
  module-level functions, read from the syntax tree. The code is never run and no LLM is asked.
- ``mermaid(architecture)``: the same as a Mermaid ``classDiagram``.
- ``diff(before, after)``: added, removed and changed classes and functions, classes and functions that were split,
  added and removed dependencies, broken and new import cycles.

Only the standard library, so the engine and the service can call it without the analyzer's image. The same code always
gives the same output (everything is in source order or sorted). A file that does not parse is left out and named in
``unparsable``; the rest is still read.
"""

from __future__ import annotations

import argparse
import ast
import collections
import json
import re
import sys
from pathlib import Path

SCHEMA_VERSION = 1
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
# strongest first: a class that creates and keeps another one "composes" it, one that only names it "depends" on it
RELATIONS = ("composition", "association", "dependency")
MIN_MOVED = 2               # a class counts as split when at least this many of its methods are in new classes


def module_name(rel: str) -> str:
    """``clinic/billing.py`` -> ``clinic.billing``, ``clinic/__init__.py`` -> ``clinic`` (as tool/analyzer/evaluate.py)."""
    parts = rel[:-3].split("/")
    if parts[-1] == "__init__" and len(parts) > 1:
        parts = parts[:-1]
    return ".".join(parts)


def signature(node) -> str:
    """The parameters and the return type as written: ``(self, day: int = 0) -> str``."""
    return f"({ast.unparse(node.args)})" + (f" -> {ast.unparse(node.returns)}" if node.returns else "")


# --- reading one module ----------------------------------------------------------------------------------------------

def _statements(body: list[ast.stmt]):
    """The statements of a module or class body, also inside ``if`` / ``try`` / ``with`` (``if TYPE_CHECKING:``)."""
    for node in body:
        yield node
        if isinstance(node, (ast.If, ast.Try, ast.With)) or type(node).__name__ == "TryStar":
            for part in ("body", "orelse", "finalbody"):
                yield from _statements(getattr(node, part, []))
            for handler in getattr(node, "handlers", []):
                yield from _statements(handler.body)


def _dotted(node: ast.AST) -> str | None:
    """``models.Patient`` for that expression; None for anything that is not a plain dotted name."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    return ".".join([node.id, *reversed(parts)])


def _decorators(node) -> set[str]:
    names = (_dotted(d.func if isinstance(d, ast.Call) else d) for d in node.decorator_list)
    return {n.rsplit(".", 1)[-1] for n in names if n}


def _definitions(body: list[ast.stmt]) -> dict[str, ast.AST]:
    """Name -> its function definition. Of a name defined more than once the first one counts (a property's getter,
    the first branch of an ``if``); an ``@overload`` is only a type hint and does not count."""
    found: dict[str, ast.AST] = {}
    for node in _statements(body):
        if isinstance(node, FUNCTIONS) and "overload" not in _decorators(node):
            found.setdefault(node.name, node)
    return found


def _annotation(node: ast.AST | None) -> ast.AST | None:
    """An annotation with its quoted parts parsed (``"Loan"``, ``list["Loan"]``)."""
    if node is None:
        return None

    class Unquote(ast.NodeTransformer):
        def visit_Constant(self, constant):                       # noqa: N802  (ast's name)
            if isinstance(constant.value, str):
                try:
                    return ast.parse(constant.value, mode="eval").body
                except (SyntaxError, ValueError):
                    pass
            return constant

        def visit_Subscript(self, subscript):                     # noqa: N802
            if (_dotted(subscript.value) or "").rsplit(".", 1)[-1] == "Literal":
                return subscript                                  # Literal["open"] holds values, not types
            return self.generic_visit(subscript)

    return Unquote().visit(ast.parse(ast.unparse(node), mode="eval").body)


class _Module:
    def __init__(self, path: str, tree: ast.Module):
        self.path, self.tree, self.name = path, tree, module_name(path)
        self.package = self.name if path.endswith("__init__.py") else self.name.rpartition(".")[0]
        self.functions = _definitions(tree.body)
        self.classes: dict[str, ast.ClassDef] = {}
        self._collect(tree.body, "")
        self.bindings: dict[str, str] = {}          # a local name -> what it was imported from, dotted
        self.stars: list[str] = []
        self.sources: list[list[str]] = []          # per imported name, the dotted names to look for, best first
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.sources.append([alias.name])
                    local = alias.asname or alias.name.split(".")[0]
                    self.bindings.setdefault(local, alias.name if alias.asname else local)
            elif isinstance(node, ast.ImportFrom):
                base = self._base(node)
                for alias in node.names:
                    if alias.name == "*":
                        self.stars.append(base)
                        self.sources.append([base])
                        continue
                    full = f"{base}.{alias.name}" if base else alias.name
                    self.sources.append([full, base])
                    self.bindings.setdefault(alias.asname or alias.name, full)

    def _collect(self, body, prefix):
        for node in _statements(body):
            if isinstance(node, ast.ClassDef) and prefix + node.name not in self.classes:
                self.classes[prefix + node.name] = node
                self._collect(node.body, f"{prefix}{node.name}.")

    def _base(self, node: ast.ImportFrom) -> str:
        if not node.level:
            return node.module or ""
        parts = [p for p in self.package.split(".") if p]
        parts = parts[:len(parts) - (node.level - 1)] if node.level > 1 else parts
        return ".".join([*parts, *([node.module] if node.module else [])])


class _Project:
    """Finds what a name in a module stands for: a class or a function of the project, through its imports."""

    def __init__(self, modules: list[_Module]):
        self.modules = {m.name: m for m in modules}
        self.class_ids = {f"{m.name}.{c}" for m in modules for c in m.classes}
        self.function_ids = {f"{m.name}.{f}" for m in modules for f in m.functions}
        self._known = self.class_ids | self.function_ids

    def imported(self, module: _Module) -> list[str]:
        found = set()
        for candidates in module.sources:
            target = next((t for t in map(self._module, candidates) if t), None)
            if target and target != module.name:
                found.add(target)
        return sorted(found)

    def _module(self, dotted: str) -> str | None:
        """The longest part of ``dotted`` that is a module of the project (``clinic.models.Patient`` ->
        ``clinic.models``), as in tool/refactor/codemap.py."""
        while dotted:
            if dotted in self.modules:
                return dotted
            dotted = dotted.rpartition(".")[0]
        return None

    def resolve(self, name: str | None, module: _Module, scope: str = "", seen: frozenset = frozenset()) -> str | None:
        """The ID of the class or function that ``name`` is in ``module`` (in the class ``scope``), else None."""
        if not name or (module.name, name) in seen:
            return None
        seen = seen | {(module.name, name)}
        known = self._known
        outer = scope
        while outer:                                              # a class nested in this one or beside it
            if f"{module.name}.{outer}.{name}" in known:
                return f"{module.name}.{outer}.{name}"
            outer = outer.rpartition(".")[0]
        if f"{module.name}.{name}" in known:
            return f"{module.name}.{name}"
        head, _, rest = name.partition(".")
        if head in module.bindings:
            return self._absolute(".".join([module.bindings[head], *([rest] if rest else [])]), seen)
        for star in module.stars:
            found = self._absolute(f"{star}.{name}", seen)
            if found:
                return found
        return None

    def _absolute(self, dotted: str, seen: frozenset) -> str | None:
        if dotted in self._known:
            return dotted
        source = self._module(dotted)
        if source is None or source == dotted:
            return None
        return self.resolve(dotted[len(source) + 1:], self.modules[source], "", seen)   # a re-export


# --- one class -------------------------------------------------------------------------------------------------------

def _stereotype(node: ast.ClassDef) -> str | None:
    bases = {(_dotted(b.value if isinstance(b, ast.Subscript) else b) or "").rsplit(".", 1)[-1] for b in node.bases}
    if bases & {"Enum", "IntEnum", "StrEnum", "Flag", "IntFlag"}:
        return "enumeration"
    if "Protocol" in bases:
        return "interface"
    if any("abstractmethod" in _decorators(m) for m in _definitions(node.body).values()):
        return "abstract"
    return "dataclass" if "dataclass" in _decorators(node) else None


def _read_class(project: _Project, module: _Module, scope: str, node: ast.ClassDef) -> dict:
    own = f"{module.name}.{scope}"
    fields: list[str] = []
    types: dict[str, str] = {}
    kinds: dict[str, str] = {}

    def find(expression: ast.AST | None) -> set[str]:
        """The classes named in an expression, this one left out."""
        found = set()
        for sub in ast.walk(expression) if expression is not None else ():
            if isinstance(sub, (ast.Name, ast.Attribute)):
                target = project.resolve(_dotted(sub), module, scope)
                if target in project.class_ids and target != own:
                    found.add(target)
        return found

    def relate(targets: set[str], kind: str) -> None:
        for target in targets:
            if target not in kinds or RELATIONS.index(kind) < RELATIONS.index(kinds[target]):
                kinds[target] = kind

    def add(name: str, annotation: ast.AST | None = None, value: ast.AST | None = None,
            parameters: dict[str, ast.AST] | None = None) -> None:
        if name == "__slots__":
            return
        if name not in fields:
            fields.append(name)
        if annotation is None and isinstance(value, ast.Name):    # self.book = book, with book: Book
            annotation = (parameters or {}).get(value.id)
        if annotation is not None:
            types.setdefault(name, ast.unparse(annotation))
            relate(find(annotation), "association")
        created = set()
        for call in (c for c in ast.walk(value) if isinstance(c, ast.Call)) if value is not None else ():
            created |= find(call.func)
            for keyword in call.keywords:                         # field(default_factory=Address)
                if keyword.arg == "default_factory":
                    created |= find(keyword.value)
        relate(created, "composition")
        if name not in types and isinstance(value, ast.Call):
            made = project.resolve(_dotted(value.func), module, scope)
            if made in project.class_ids:
                types[name] = made.rsplit(".", 1)[-1]

    for item in _statements(node.body):
        if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
            add(item.target.id, _annotation(item.annotation), item.value)
        elif isinstance(item, ast.Assign):
            for target in item.targets:
                for sub in target.elts if isinstance(target, (ast.Tuple, ast.List)) else [target]:
                    if isinstance(sub, ast.Name):
                        add(sub.id, None, item.value)

    methods = _definitions(node.body)
    for method in methods.values():
        arguments = [*method.args.posonlyargs, *method.args.args]
        if not arguments or _decorators(method) & {"staticmethod", "classmethod"}:
            continue
        me = arguments[0].arg
        parameters = {a.arg: _annotation(a.annotation) for a in [*arguments, *method.args.kwonlyargs] if a.annotation}

        def mine(target, me=me):
            return isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == me

        stores = sorted((s for s in ast.walk(method) if isinstance(s, (ast.Assign, ast.AnnAssign, ast.Attribute))),
                        key=lambda s: (s.lineno, s.col_offset, isinstance(s, ast.Attribute)))
        for sub in stores:
            if isinstance(sub, ast.AnnAssign) and mine(sub.target):
                add(sub.target.attr, _annotation(sub.annotation), sub.value, parameters)
            elif isinstance(sub, ast.Assign):
                for target in sub.targets:
                    if mine(target):
                        add(target.attr, None, sub.value, parameters)
            elif isinstance(sub, ast.Attribute) and mine(sub) and isinstance(sub.ctx, ast.Store):
                add(sub.attr)                                     # self.a, self.b = …; for self.x in …

    bases = []
    for base in node.bases:
        target = project.resolve(_dotted(base.value if isinstance(base, ast.Subscript) else base), module,
                                 scope.rpartition(".")[0])
        bases.append(target if target in project.class_ids else ast.unparse(base))
    nested = {id(sub) for item in _statements(node.body) if isinstance(item, ast.ClassDef) for sub in ast.walk(item)}
    for sub in ast.walk(node):
        if id(sub) in nested:
            continue
        if isinstance(sub, (ast.Name, ast.Attribute)):
            relate(find(sub), "dependency")
        for annotation in (getattr(sub, "annotation", None), getattr(sub, "returns", None)):
            if isinstance(annotation, ast.AST):
                relate(find(_annotation(annotation)), "dependency")
    for base in bases:
        kinds.pop(base, None)
    return {
        "id": own, "name": scope, "module": module.name, "line": node.lineno, "stereotype": _stereotype(node),
        "bases": bases, "fields": fields, "field_types": {f: types[f] for f in fields if f in types},
        "methods": [{"name": name, "signature": signature(m)} for name, m in methods.items()],
        "uses": sorted(kinds), "relations": [{"to": to, "kind": kinds[to]} for to in sorted(kinds)]}


def _read_calls(project: _Project, module: _Module) -> dict[str, dict]:
    """Function ID -> ``{"lines", "calls"}``: its length and the project's functions and methods it calls by name
    (``f()``, ``billing.f()``, ``self.f()``)."""
    calls: dict[str, dict] = {}

    def read(own: str, scope: str, function, siblings: dict) -> None:
        arguments = [*function.args.posonlyargs, *function.args.args]
        me = {arguments[0].arg, scope.rsplit(".", 1)[-1]} if scope and arguments else set()
        found = set()
        for sub in ast.walk(function):
            if not isinstance(sub, ast.Call):
                continue
            name = _dotted(sub.func)
            head, _, rest = (name or "").partition(".")
            if head in me and rest in siblings:
                found.add(f"{module.name}.{scope}.{rest}")
            else:
                target = project.resolve(name, module)
                if target in project.function_ids:
                    found.add(target)
        calls[own] = {"lines": function.end_lineno - function.lineno + 1, "calls": sorted(found - {own})}

    for name, function in module.functions.items():
        read(f"{module.name}.{name}", "", function, {})
    for scope, node in module.classes.items():
        methods = _definitions(node.body)
        for name, method in methods.items():
            read(f"{module.name}.{scope}.{name}", scope, method, methods)
    return calls


# --- the whole code --------------------------------------------------------------------------------------------------

def extract(files: dict[str, str | bytes]) -> dict:
    """The architecture of ``files`` (relative posix path -> source), docs/tool-api.md 3.4.1."""
    modules, unparsable = [], []
    for path in sorted(files):
        try:
            modules.append(_Module(path, ast.parse(files[path])))
        except (SyntaxError, ValueError, RecursionError):
            unparsable.append(path)
    project = _Project(modules)
    out = {"schema_version": SCHEMA_VERSION, "modules": [], "classes": [], "functions": [], "calls": {},
           "cycles": [], "unparsable": unparsable}
    # an __init__.py that only marks a folder as a package is no module of the picture
    shown = [m for m in modules if not m.path.endswith("__init__.py") or m.classes or m.functions
             or project.imported(m)]
    names = {m.name for m in shown}
    for module in shown:
        out["modules"].append({"name": module.name, "path": module.path,
                               "imports": [t for t in project.imported(module) if t in names]})
        out["classes"] += [_read_class(project, module, scope, node) for scope, node in module.classes.items()]
        out["functions"] += [{"module": module.name, "name": name, "signature": signature(node)}
                             for name, node in module.functions.items()]
        out["calls"].update(_read_calls(project, module))
    _drop_inherited_fields(out["classes"])
    out["cycles"] = import_cycles(out)
    return out


def _drop_inherited_fields(classes: list[dict]) -> None:
    """A field a base class of the project already has belongs to that base, as in a class diagram: a subclass that
    only sets it (``self.balance += …`` in ``SavingsAccount``) does not get it a second time."""
    by_id = {c["id"]: c for c in classes}

    def inherited(cls: dict, seen: frozenset = frozenset()) -> set[str]:
        found = set()
        for base in cls["bases"]:
            if base in by_id and base not in seen:
                found |= set(by_id[base]["fields"]) | inherited(by_id[base], seen | {cls["id"]})
        return found

    kept = {c["id"]: [f for f in c["fields"] if f not in inherited(c)] for c in classes}
    for cls in classes:
        cls["fields"] = kept[cls["id"]]
        cls["field_types"] = {f: t for f, t in cls["field_types"].items() if f in cls["fields"]}


def read_code(source: Path, skipped=lambda rel: False) -> dict[str, bytes]:
    """The ``.py`` files of ``source`` (a file or a folder) for ``extract``."""
    pairs = [(source, source.name)] if source.is_file() else \
        [(p, p.relative_to(source).as_posix()) for p in sorted(source.rglob("*.py"))]
    return {rel: path.read_bytes() for path, rel in pairs if not skipped(Path(rel))}


def import_cycles(architecture: dict) -> list[list[str]]:
    """The groups of modules that import each other in a circle (strongly connected components)."""
    edges = {m["name"]: m["imports"] for m in architecture["modules"]}

    def reach(start: str) -> set[str]:
        seen, todo = set(), [start]
        while todo:
            for target in edges.get(todo.pop(), ()):
                if target not in seen:
                    seen.add(target)
                    todo.append(target)
        return seen

    reached = {name: reach(name) for name in edges}
    groups = {tuple(sorted(other for other in reached[name] if name in reached.get(other, ())))
              for name in edges if name in reached[name]}
    return [list(g) for g in sorted(groups)]


# --- Mermaid ---------------------------------------------------------------------------------------------------------

_ARROWS = {"composition": "*--", "association": "-->", "dependency": "..>"}


def _member(name: str) -> str:
    return "-" if name.startswith("_") and not name.endswith("__") else "+"


def _plain(text: str) -> str:
    """A type as Mermaid can draw it inside a class body: one line, no braces or tildes."""
    return re.sub(r"[{}~\s]+", " ", text).strip()


def _method_line(name: str, text: str, method: bool = True) -> str:
    """``+book(patient_id: str, day: int) str``: no ``self`` and no default values."""
    function = ast.parse(f"def f{text}: ...").body[0]
    a = function.args
    arguments = [*a.posonlyargs, *a.args]
    if method and arguments and arguments[0].arg in ("self", "cls"):
        arguments = arguments[1:]
    shown = [(x.arg, x.annotation) for x in arguments]
    if a.vararg:
        shown.append((f"*{a.vararg.arg}", a.vararg.annotation))
    shown += [(x.arg, x.annotation) for x in a.kwonlyargs]
    if a.kwarg:
        shown.append((f"**{a.kwarg.arg}", a.kwarg.annotation))
    # parentheses in a type would end the parameter list for Mermaid
    write = lambda t: _plain(ast.unparse(t)).replace("(", "[").replace(")", "]")     # noqa: E731
    inside = ", ".join(f"{n}: {write(t)}" if t is not None else n for n, t in shown)
    returns = f" {write(function.returns)}" if function.returns else ""
    return f"{_member(name)}{name}({inside}){returns}"


def mermaid(architecture: dict) -> str:
    """The classes, their relations and a box per module with functions, as a Mermaid ``classDiagram``."""
    names = [c["name"] for c in architecture["classes"]]
    ids, taken = {}, set()
    boxes = [(c["id"], c["name"] if names.count(c["name"]) == 1 else c["id"]) for c in architecture["classes"]]
    with_functions = sorted({f["module"] for f in architecture["functions"]})
    boxes += [(f"module:{m}", m) for m in with_functions]
    lines = ["classDiagram"]
    for key, label in boxes:
        safe = re.sub(r"\W", "_", label)
        while safe in taken:
            safe += "_"
        taken.add(safe)
        ids[key] = (safe, f'class {safe}' + (f'["{label}"]' if safe != label else ""))

    def box(key: str, stereotype: str | None, members: list[str]) -> None:
        inside = ([f"<<{stereotype}>>"] if stereotype else []) + members
        if not inside:
            lines.append(f"    {ids[key][1]}")
            return
        lines.append(f"    {ids[key][1]} {{")
        lines.extend(f"        {m}" for m in inside)
        lines.append("    }")

    for c in architecture["classes"]:
        types = c.get("field_types") or {}
        box(c["id"], c.get("stereotype"),
            [f"{_member(f)}{f}" + (f": {_plain(types[f])}" if f in types else "") for f in c["fields"]]
            + [_method_line(m["name"], m["signature"]) for m in c["methods"]])
    for module in with_functions:
        box(f"module:{module}", "module", [_method_line(f["name"], f["signature"], method=False)
                                           for f in architecture["functions"] if f["module"] == module])
    for c in architecture["classes"]:
        for base in c["bases"]:
            if base in ids:
                lines.append(f"    {ids[base][0]} <|-- {ids[c['id']][0]}")
        for relation in c.get("relations") or [{"to": u, "kind": "dependency"} for u in c["uses"]]:
            if relation["to"] in ids:
                lines.append(f"    {ids[c['id']][0]} {_ARROWS[relation['kind']]} {ids[relation['to']][0]}")
    return "\n".join(lines) + "\n"


# --- before and after ------------------------------------------------------------------------------------------------

def split_functions(before: dict, after: dict) -> list[dict]:
    """Functions that were split: one that is still there, is shorter than before, and calls functions that did not
    exist before (also through another new function). A new function that several old ones call is a shared helper, not
    a part of one of them, and is left out. ``{"from": id, "into": [new ids]}``."""
    was, now = before.get("calls") or {}, after.get("calls") or {}
    added = set(now) - set(was)
    parts: dict[str, set[str]] = {}
    for name in set(was) & set(now):
        into, todo = set(), [name]
        while todo:
            for target in now[todo.pop()]["calls"]:
                if target in added and target not in into:
                    into.add(target)
                    todo.append(target)
        parts[name] = into
    owners = collections.Counter(p for into in parts.values() for p in into)
    found = []
    for name in sorted(parts):
        into = sorted(p for p in parts[name] if owners[p] == 1)
        if into and now[name]["lines"] < was[name]["lines"]:
            found.append({"from": name, "into": into})
    return found


def split_classes(before: dict, after: dict) -> list[dict]:
    """Classes whose methods moved to new classes: at least ``MIN_MOVED`` methods (dunder methods not counted) that
    the class had before and no longer has are, by name, in classes that did not exist before."""
    old, new = {c["id"]: c for c in before["classes"]}, {c["id"]: c for c in after["classes"]}
    added = [c for i, c in new.items() if i not in old]
    found = []
    for class_id, c in sorted(old.items()):
        left = {m["name"] for m in c["methods"] if not m["name"].startswith("__")}
        if class_id in new:
            left -= {m["name"] for m in new[class_id]["methods"]}
        into = {a["id"]: sorted(left & {m["name"] for m in a["methods"]}) for a in added}
        into = {i: moved for i, moved in into.items() if moved}
        moved = {m for methods in into.values() for m in methods}
        if len(moved) >= MIN_MOVED and (class_id in new or len(into) > 1):      # one new class only: a rename
            found.append({"from": class_id, "into": sorted(into), "moved": sorted(moved)})
    return found


def diff(before: dict, after: dict) -> dict:
    """What changed in the architecture (docs/tool-api.md, 3.4.2)."""
    old, new = {c["id"]: c for c in before["classes"]}, {c["id"]: c for c in after["classes"]}
    changed = []
    for class_id in sorted(set(old) & set(new)):
        a, b = old[class_id], new[class_id]
        methods_a, methods_b = ({m["name"]: m["signature"] for m in c["methods"]} for c in (a, b))
        entry = {
            "fields_added": [f for f in b["fields"] if f not in a["fields"]],
            "fields_removed": [f for f in a["fields"] if f not in b["fields"]],
            "methods_added": [m for m in methods_b if m not in methods_a],
            "methods_removed": [m for m in methods_a if m not in methods_b],
            "methods_changed": [m for m in methods_b if m in methods_a and methods_a[m] != methods_b[m]],
            "bases_added": [x for x in b["bases"] if x not in a["bases"]],
            "bases_removed": [x for x in a["bases"] if x not in b["bases"]]}
        if any(entry.values()):
            changed.append({"id": class_id, **{k: v for k, v in entry.items() if v}})

    def functions(architecture):
        return {f"{f['module']}.{f['name']}": f["signature"] for f in architecture["functions"]}

    def edges(architecture, key):
        if key == "imports":
            return {(m["name"], t) for m in architecture["modules"] for t in m["imports"]}
        return {(c["id"], t) for c in architecture["classes"] for t in c["uses"]}

    def delta(a, b):
        return {"added": sorted(map(_listed, b - a)), "removed": sorted(map(_listed, a - b))}

    fa, fb = functions(before), functions(after)
    ca, cb = ({tuple(c) for c in import_cycles(x)} for x in (before, after))
    return {
        "modules": delta({m["name"] for m in before["modules"]}, {m["name"] for m in after["modules"]}),
        "classes": {**delta(set(old), set(new)), "changed": changed, "split": split_classes(before, after)},
        "functions": {**delta(set(fa), set(fb)), "changed": sorted(f for f in set(fa) & set(fb) if fa[f] != fb[f]),
                      "split": split_functions(before, after)},
        "imports": delta(edges(before, "imports"), edges(after, "imports")),
        "uses": delta(edges(before, "uses"), edges(after, "uses")),
        # a cycle that only became smaller or larger is in both lists: the old group is gone, the new one is there
        "cycles": {"before": len(ca), "after": len(cb), "broken": sorted(map(list, ca - cb)),
                   "new": sorted(map(list, cb - ca))}}


def _listed(item):
    return list(item) if isinstance(item, tuple) else item


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Class structure and dependencies of Python code")
    parser.add_argument("code", type=Path, help="a .py file or a folder")
    parser.add_argument("--mermaid", action="store_true", help="print the Mermaid class diagram instead of the JSON")
    parser.add_argument("--against", type=Path, help="the code afterwards: print what changed")
    args = parser.parse_args(argv)
    for source in (args.code, args.against):
        if source is not None and not source.exists():
            print(f"not found: {source}", file=sys.stderr)
            return 2
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    result = extract(read_code(args.code))
    if args.against is not None:
        result = diff(result, extract(read_code(args.against)))
    print(mermaid(result) if args.mermaid and args.against is None else json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
