"""A Mermaid ``classDiagram`` or a PlantUML class diagram (``@startuml … @enduml``) read into the architecture schema of
docs/tool-api.md 3.4.1, one module.

The same rules as the screen's parser (``tool/ui/uml.js``, ``parseUml``), so that the engine and the screen read a
diagram the same way: classes, interfaces and enums with their fields and methods; inheritance (``<|--``, ``--|>``,
``<|..``, ``..|>``) into ``bases``; every other relation (association, aggregation, composition, dependency) into
``uses``. Visibility marks, ``{static}``/``{abstract}``, generics and stereotypes are dropped. A line that is none of
these is reported in ``problems`` (it is ignored, not an error).
"""

from __future__ import annotations

import re

MODULE = "diyagram"   # the screen's name for the one module of a diagram (uml.js, UML_MODULE)

RELATION = re.compile(r'^([A-Za-z_][\w.]*)\s*(?:"[^"]*"\s*)?'
                      r"(<\|--|--\|>|<\|\.\.|\.\.\|>|\*--|--\*|o--|--o|<--|-->|<\.\.|\.\.>|--|\.\.)"
                      r'\s*(?:"[^"]*"\s*)?([A-Za-z_][\w.]*)\s*(?::.*)?$')
CLASS = re.compile(r"^(?:abstract\s+)?(?:class|interface|enum)\s+([A-Za-z_][\w.]*)\s*(?:~[^~]*~|<[^>]*>)?\s*"
                   r"(?:\[[^\]]*\])?\s*(?:as\s+\w+\s*)?(?:<<[^>]*>>\s*)?(\{)?\s*$")
SKIP = re.compile(r"^(?:classDiagram(?:-v2)?|@startuml.*|@enduml|direction\s+\w+|skinparam\b.*|hide\b.*|show\b.*|"
                  r"title\b.*|note\b.*|end note|<<[^>]*>>.*|namespace\b.*|package\b.*|left to right direction|"
                  r"top to bottom direction)$", re.IGNORECASE)


def member(raw: str) -> dict | None:
    """A member line: a method ``+lend(isbn: str) Loan`` / ``lend(isbn: str) : Loan``, or a field ``+str title`` /
    ``title : str``. ``{"kind", "name", "signature"?}`` or None."""
    text = re.sub(r"^[+\-#~]\s*", "", raw.strip())
    text = re.sub(r"\{(?:static|abstract|field|method)\}\s*", "", text)
    text = re.sub(r"~([^~]*)~", r"[\1]", text)
    m = re.match(r"^([A-Za-z_]\w*)\s*\(([^)]*)\)\s*[$*]?\s*(?::\s*)?([^$*]*)[$*]?\s*$", text)
    if m:
        returns = m.group(3).strip()
        return {"kind": "method", "name": m.group(1),
                "signature": f"({m.group(2).strip()})" + (f" -> {returns}" if returns else "")}
    m = re.match(r"^([A-Za-z_]\w*)\s*:\s*(.+)$", text)
    if m:
        return {"kind": "field", "name": m.group(1)}
    m = re.match(r"^(.+?)\s+([A-Za-z_]\w*)\s*[$*]?$", text)
    if m:
        return {"kind": "field", "name": m.group(2)}
    m = re.match(r"^([A-Za-z_]\w*)$", text)
    return {"kind": "field", "name": m.group(1)} if m else None


def detect(source: str) -> str | None:
    if re.search(r"@startuml", source, re.IGNORECASE):
        return "plantuml"
    if re.search(r"^\s*classDiagram", source, re.MULTILINE):
        return "mermaid"
    return None


def parse(source: str) -> dict:
    """``{"format", "architecture", "problems": [{"line", "text"}]}``."""
    classes: dict[str, dict] = {}
    problems: list[dict] = []

    def get(name: str) -> dict:
        short = name.split(".")[-1]
        if short not in classes:
            classes[short] = {"id": short, "name": short, "module": MODULE, "bases": [], "fields": [], "methods": [],
                              "uses": []}
        return classes[short]

    def add(cls: dict, found: dict | None) -> bool:
        if not found:
            return False
        if found["kind"] == "method":
            if not any(m["name"] == found["name"] for m in cls["methods"]):
                cls["methods"].append({"name": found["name"], "signature": found["signature"]})
        elif found["name"] not in cls["fields"]:
            cls["fields"].append(found["name"])
        return True

    open_class = None
    for index, raw in enumerate(source.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("%%") or line.startswith("'") or SKIP.match(line):
            continue
        if open_class is not None:
            if line == "}":
                open_class = None
            elif not add(open_class, member(line)):
                problems.append({"line": index, "text": line})
            continue
        m = CLASS.match(line)
        if m:
            cls = get(m.group(1))
            if m.group(2):
                open_class = cls
            continue
        m = RELATION.match(line)
        if m:
            left, arrow, right = m.groups()
            a, b = get(left), get(right)

            def link(source_cls: dict, target: dict, kind: str) -> None:
                items = source_cls["bases"] if kind == "inherits" else source_cls["uses"]
                if target["id"] not in items:
                    items.append(target["id"])

            if arrow in ("<|--", "<|.."):
                link(b, a, "inherits")
            elif arrow in ("--|>", "..|>"):
                link(a, b, "inherits")
            elif arrow in ("--*", "--o", "<--", "<.."):
                link(b, a, "uses")
            else:
                link(a, b, "uses")
            continue
        m = re.match(r"^([A-Za-z_][\w.]*)\s*:\s*(.+)$", line)   # Mermaid "Book : +str isbn"
        if m and add(get(m.group(1)), member(m.group(2))):
            continue
        problems.append({"line": index, "text": line})
    return {"format": detect(source), "problems": problems,
            "architecture": {"schema_version": 1, "modules": [{"name": MODULE, "path": None, "imports": []}],
                             "classes": list(classes.values()), "functions": []}}
