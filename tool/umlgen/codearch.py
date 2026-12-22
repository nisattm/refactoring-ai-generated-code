"""The architecture of one generated Python file in the schema of docs/tool-api.md 3.4.1, read with ``ast`` (the code
is never run).

The rules of 3.4.1, as in the screens' former sample (``tool/dev/architecture_sample.py``, removed with #291): ``fields`` are the names assigned
in the class body and through ``self.x = …``; ``methods`` with their signature (``ast.unparse``); ``bases`` as written;
``uses`` the other classes of the file named in the class (annotations included), bases left out.

Until İlay's analyzer gives the architecture (#292); then ``generate.py`` takes it from there.
"""

from __future__ import annotations

import ast


def signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    text = f"({ast.unparse(node.args)})"
    return text + (f" -> {ast.unparse(node.returns)}" if node.returns else "")


def architecture(source: str, module: str) -> dict:
    """Raises ``SyntaxError`` for code that does not parse."""
    tree = ast.parse(source)
    local = {n.name for n in tree.body if isinstance(n, ast.ClassDef)}
    classes, functions = [], []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append({"module": module, "name": node.name, "signature": signature(node)})
        if not isinstance(node, ast.ClassDef):
            continue
        bases = [ast.unparse(b) for b in node.bases]
        fields, methods, uses = [], [], []
        for item in node.body:
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                fields.append(item.target.id)
            elif isinstance(item, ast.Assign):
                fields += [t.id for t in item.targets if isinstance(t, ast.Name) and t.id not in fields]
            elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                methods.append({"name": item.name, "signature": signature(item)})
        for sub in ast.walk(node):
            if (isinstance(sub, ast.Attribute) and isinstance(sub.ctx, ast.Store) and isinstance(sub.value, ast.Name)
                    and sub.value.id == "self" and sub.attr not in fields):
                fields.append(sub.attr)
            names = [sub.id] if isinstance(sub, ast.Name) else []
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):   # "Book" in a string annotation
                names = [sub.value] if sub.value in local else []
            for name in names:
                if name in local and name != node.name and name not in bases and name not in uses:
                    uses.append(name)
        classes.append({"id": f"{module}.{node.name}", "name": node.name, "module": module, "bases": bases,
                        "fields": fields, "methods": methods,
                        "uses": [f"{module}.{u}" for u in sorted(uses)]})
    for cls in classes:
        cls["bases"] = [f"{module}.{b}" if b in local else b for b in cls["bases"]]
    return {"schema_version": 1, "modules": [{"name": module, "path": f"{module}.py", "imports": []}],
            "classes": classes, "functions": functions}
