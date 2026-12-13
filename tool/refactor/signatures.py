"""Public interface of a Python module, read with ``ast`` without running the code (the stopper of the tool replaces
the OpenAPI check of the experiments with this).

The public interface is every name that does not start with an underscore, at module level and in public classes:
functions and methods with their parameters (name, kind, order, whether they have a default and the default's
source text), ``async``, the decorators ``staticmethod``, ``classmethod`` and ``property``; classes with their base
classes, their decorators (``dataclass`` makes the fields the constructor) and their annotated fields in order; and
the names in ``__all__``. Private helpers may change freely. Annotations are not compared: a refactoring may add or
tidy type hints without changing what the module does. A new public name does not break a caller: it is reported,
not refused.
"""

from __future__ import annotations

import ast

KIND_DECORATORS = ("staticmethod", "classmethod", "property")


def _public(name: str) -> bool:
    return not name.startswith("_") or (name.startswith("__") and name.endswith("__"))


def _params(args: ast.arguments) -> list[str]:
    positional = [*args.posonlyargs, *args.args]
    defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    out = []
    for i, (arg, default) in enumerate(zip(positional, defaults)):
        kind = "positional-only" if i < len(args.posonlyargs) else "positional"
        out.append(f"{arg.arg} ({kind}{'' if default is None else ' = ' + ast.unparse(default)})")
    if args.vararg:
        out.append(f"*{args.vararg.arg}")
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        out.append(f"{arg.arg} (keyword-only{'' if default is None else ' = ' + ast.unparse(default)})")
    if args.kwarg:
        out.append(f"**{args.kwarg.arg}")
    return out


def _function(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    kinds = sorted({d.id for d in node.decorator_list if isinstance(d, ast.Name) and d.id in KIND_DECORATORS}
                   | {"property" for d in node.decorator_list
                      if isinstance(d, ast.Attribute) and d.attr in ("setter", "getter", "deleter")})
    prefix = "async " if isinstance(node, ast.AsyncFunctionDef) else ""
    return f"{prefix}def({', '.join(_params(node.args))})" + (f" [{', '.join(kinds)}]" if kinds else "")


def interface(source: str) -> dict[str, str]:
    """``{"name": "description"}`` of the public interface; raises ``SyntaxError`` for code that does not parse."""
    tree = ast.parse(source)
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _public(node.name):
            out[node.name] = _function(node)
        elif isinstance(node, ast.ClassDef) and _public(node.name):
            decorators = [ast.unparse(d) for d in node.decorator_list]
            fields = [f"{i.target.id}{'' if i.value is None else ' = ' + ast.unparse(i.value)}" for i in node.body
                      if isinstance(i, ast.AnnAssign) and isinstance(i.target, ast.Name) and _public(i.target.id)]
            out[node.name] = (f"class({', '.join(ast.unparse(b) for b in node.bases)})"
                              + (f" @{', @'.join(decorators)}" if decorators else "")
                              + (f" fields({', '.join(fields)})" if fields else ""))
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and _public(item.name):
                    key = f"{node.name}.{item.name}"
                    # a property with a setter is two definitions of one name: keep the first (the getter)
                    out.setdefault(key, _function(item))
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "__all__":
                    try:
                        out["__all__"] = "names(" + ", ".join(sorted(ast.literal_eval(node.value))) + ")"
                    except (ValueError, TypeError):
                        out["__all__"] = "names(" + ast.unparse(node.value) + ")"
    return out


def compare(before: str, after: str) -> dict[str, list[str]]:
    """``{"changed": [...], "added": [...]}``: one line per public name that was removed or changed (the stopper
    refuses these; code that does not parse after the refactoring is one of them) and per new public name (reported
    only)."""
    old = interface(before)
    try:
        new = interface(after)
    except SyntaxError as error:
        return {"changed": [f"the module does not parse: {error.msg} (line {error.lineno})"], "added": []}
    changed, added = [], []
    for name in sorted(old.keys() | new.keys()):
        if name not in new:
            changed.append(f"{name}: removed (was {old[name]})")
        elif name not in old:
            added.append(f"{name}: {new[name]}")
        elif old[name] != new[name]:
            changed.append(f"{name}: {old[name]} -> {new[name]}")
    return {"changed": changed, "added": added}
