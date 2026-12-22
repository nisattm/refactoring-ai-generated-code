"""How well generated code matches a UML class diagram (#294; docs/tool-api.md, 2.3).

    python tool/analyzer/uml.py <diagram.mmd | diagram.puml> [<file.py or folder>]

- ``parse(text)``: a Mermaid ``classDiagram`` or a PlantUML class diagram as the architecture of docs/tool-api.md
  3.4.1 (the schema of ``structure.extract``). Class diagrams only.
- ``conformance(diagram, code)``: one score from 0 to 100, its parts, and what is missing and extra.

The score is the share of the diagram's items that the code has: every class, field, method, parameter list,
inheritance and relation counts as one item. Extra items are listed but do not lower the score, because code needs
helpers a diagram does not draw. 100 is only given when nothing is missing.

A name matches without regard to case and underscores, because a diagram often writes ``dueDate`` or ``-balance`` where
Python writes ``due_date`` or ``_balance``. Types are not compared: a diagram's ``String`` or ``date`` has no fixed
Python type. Only the standard library; no LLM, nothing is run.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tool.analyzer import structure  # noqa: E402

MODULE = "diyagram"          # the diagram's one module, as in tool/ui/uml.js
PARTS = ("Sınıflar", "Alanlar", "Metotlar", "Parametreler", "Kalıtım", "İlişkiler")     # the screen shows them as they are

_NAME = r'(?:"[^"]+"|`[^`]+`|[^\W\d][\w.]*)'
_CLASS = re.compile(
    r"^(?:(?P<abstract>abstract)\s+)?(?:(?P<kind>class|interface|enum|abstract)\s+)(?P<name>" + _NAME + r")"
    r"(?P<rest>[^{]*)(?P<open>\{)?(?P<inline>[^}]*)(?P<close>\})?\s*$")
_ARROW = (r"(?P<left><\||[*o<+^#x}])?(?P<line>(?:-+|\.+)(?:\[[^\]]*\])?(?:(?:left|right|up|down|[lrud])(?=[-.]))?"
          r"(?:-+|\.+)?)(?P<right>\|>|[*o>+^#x{])?")
_RELATION = re.compile(
    r"^(?P<a>" + _NAME + r')\s*(?:"[^"]*"\s*)?(?P<arrow>' + _ARROW + r')\s*(?:"[^"]*"\s*)?(?P<b>' + _NAME + r")\s*(?::.*)?$")
_MEMBER_OF = re.compile(r"^(?P<name>" + _NAME + r")\s*:\s*(?P<member>.+)$")
_SKIP = re.compile(
    r"^(?:classDiagram(?:-v2)?|@startuml.*|@enduml|direction\s+\w+|skinparam\b.*|hide\b.*|show\b.*|title\b.*|"
    r"left to right direction|top to bottom direction|scale\b.*|!.*|accTitle.*|accDescr.*|classDef\b.*|cssClass\b.*|"
    r"style\b.*|click\b.*|link\b.*|callback\b.*|legend\b.*|header\b.*|footer\b.*|caption\b.*|set\s+\w+.*)$", re.IGNORECASE)
_GROUP = re.compile(r"^(?:namespace|package|together|node|folder|frame|rectangle)\b.*\{$", re.IGNORECASE)
_STEREOTYPES = {"interface": "interface", "enumeration": "enumeration", "enum": "enumeration", "abstract": "abstract",
                "dataclass": "dataclass", "module": "module"}


def _unquote(name: str) -> str:
    return name.strip('"`')


# --- the parser ------------------------------------------------------------------------------------------------------

def _split(text: str) -> list[str]:
    """Split at the commas outside brackets: ``a: dict[str, int], b`` -> two parts."""
    parts, depth, start = [], 0, 0
    for i, char in enumerate(text):
        depth += (char in "[(<") - (char in "])>")
        if char == "," and depth <= 0:
            parts.append(text[start:i])
            start = i + 1
    return [p.strip() for p in [*parts, text[start:]] if p.strip()]


def _parameter(text: str) -> dict:
    """``isbn: str``, ``str isbn``, ``isbn`` or only a type: ``{"name", "type"}``. One word can be a name or a type;
    then ``name`` holds it and ``sure`` is False."""
    text = re.sub(r"\s*=.*$", "", text).strip()
    text = re.sub(r"^(?:in|out|inout)\s+", "", text)
    name, colon, kind = text.partition(":")
    if colon:
        return {"name": name.strip(), "type": kind.strip(), "sure": True}
    words = text.rsplit(None, 1)
    if len(words) == 2 and re.fullmatch(r"\*{0,2}\w+", words[1]):
        return {"name": words[1], "type": words[0], "sure": True}
    return {"name": text, "type": None, "sure": False}


def member(raw: str) -> dict | None:
    """One line of a class body: a method (``+lend(isbn: str) Loan``, ``lend(isbn) : Loan``, ``Loan lend(isbn)``) or a
    field (``+str title``, ``title : str``, ``title``). None if it is neither."""
    text = re.sub(r"\{(?:static|abstract|field|method|classifier)\}\s*", "", raw.strip())
    text = re.sub(r"^[+\-#~]\s*", "", text)
    text = re.sub(r"~([^~]*)~", r"[\1]", text)                        # Mermaid's List~int~
    text = re.sub(r"\s*[$*]$", "", text).strip()                      # Mermaid's static and abstract marks
    start = text.find("(")
    if start >= 0:
        depth = 0
        for end in range(start, len(text)):
            depth += (text[end] == "(") - (text[end] == ")")
            if depth == 0:
                break
        else:
            return None
        before, inside, after = text[:start].split(), text[start + 1:end], text[end + 1:]
        if not before or not re.fullmatch(r"[^\W\d]\w*", before[-1]):
            return None
        returns = re.sub(r"^\s*[$*]?\s*(?:->|:)?\s*", "", after).strip() or " ".join(before[:-1])
        return {"kind": "method", "name": before[-1], "parameters": [_parameter(p) for p in _split(inside)],
                "signature": f"({inside.strip()})" + (f" -> {returns}" if returns else "")}
    name, colon, kind = text.partition(":")
    if colon and re.fullmatch(r"[^\W\d]\w*", name.strip()) and kind.strip():
        return {"kind": "field", "name": name.strip(), "type": re.sub(r"\s*=.*$", "", kind).strip()}
    text = re.sub(r"\s*=.*$", "", text)
    words = text.rsplit(None, 1)
    if not words or not re.fullmatch(r"[^\W\d]\w*", words[-1]):
        return None
    return {"kind": "field", "name": words[-1], "type": words[0] if len(words) == 2 else None}


def _relation(arrow: re.Match) -> tuple[str, bool, bool]:
    """(kind, from the right class to the left one, without a direction) of an arrow."""
    left, right = arrow["left"] or "", arrow["right"] or ""
    if left in ("<|", "^") or right in ("|>", "^"):
        return "inherits", left in ("<|", "^"), False
    if left in ("*", "+") or right in ("*", "+"):                     # the diamond is at the whole
        return "composition", right in ("*", "+"), False
    if left == "o" or right == "o":
        return "association", right == "o", False
    if left == "<" and right == ">":
        return "association", False, True
    dotted = "." in arrow["line"]
    if left == "<" or right == ">":
        return "dependency" if dotted else "association", left == "<", False
    return "dependency" if dotted else "association", False, True


def parse(text: str) -> dict:
    """``{"format": "mermaid" | "plantuml" | None, "architecture": …, "problems": [{"line", "text"}]}``. A line that is
    not understood is named in ``problems``; the rest of the diagram is still read."""
    kind = "plantuml" if re.search(r"@startuml", text, re.IGNORECASE) else \
        "mermaid" if re.search(r"^\s*classDiagram", text, re.MULTILINE) else None
    classes: dict[str, dict] = {}
    aliases: dict[str, str] = {}
    functions: list[dict] = []
    problems: list[dict] = []

    def get(name: str) -> dict:
        name = _unquote(name)
        name = aliases.get(name, name).rsplit(".", 1)[-1]
        return classes.setdefault(name, {
            "id": name, "name": name, "module": MODULE, "line": None, "stereotype": None, "bases": [], "fields": [],
            "field_types": {}, "methods": [], "uses": [], "relations": []})

    def add(cls: dict, raw: str) -> bool:
        mark = re.fullmatch(r"<<\s*([\w ]+?)\s*>>", raw.strip())
        if mark:
            cls["stereotype"] = _STEREOTYPES.get(mark[1].lower(), cls["stereotype"])
            return True
        if re.fullmatch(r"[-=._]{2,}.*", raw.strip()):                # PlantUML's separators inside a class
            return True
        found = member(raw)
        if found is None:
            return False
        if found["kind"] == "method":
            if all(m["name"] != found["name"] for m in cls["methods"]):
                cls["methods"].append({k: found[k] for k in ("name", "signature", "parameters")})
        elif found["name"] not in cls["fields"]:
            cls["fields"].append(found["name"])
            if found["type"]:
                cls["field_types"][found["name"]] = found["type"]
        return True

    def link(a: dict, b: dict, relation: tuple[str, bool, bool]) -> None:
        what, backwards, both = relation
        if backwards:
            a, b = b, a
        if what == "inherits":
            if b["id"] not in a["bases"]:
                a["bases"].append(b["id"])
        elif all(r["to"] != b["id"] for r in a["relations"]):
            a["uses"].append(b["id"])
            a["relations"].append({"to": b["id"], "kind": what, **({"undirected": True} if both else {})})

    current, groups, ignoring = None, 0, None
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip().rstrip(";").strip()
        if ignoring:                                                  # a note or a comment over several lines
            if re.search(ignoring, line, re.IGNORECASE):
                ignoring = None
            continue
        if not line or line.startswith(("%%", "'", "//", "---")) and current is None:
            continue
        if line.startswith("/'"):
            ignoring = None if "'/" in line else r"'/"
            continue
        if current is not None:
            if line == "}":
                current = None
            elif line != "{" and not add(current, line):
                problems.append({"line": number, "text": line})
            continue
        if re.match(r"^note\b", line, re.IGNORECASE):
            if kind == "plantuml" and '"' not in line and not re.search(r"\w\s*:\s*\S", line):
                ignoring = r"^end\s*note"
            continue
        if line == "}" and groups:
            groups -= 1
            continue
        if _GROUP.match(line):
            groups += 1
            continue
        if _SKIP.match(line):
            continue
        mark = re.fullmatch(r"(<<[^>]+>>)\s+(" + _NAME + r")", line)
        if mark:                                                      # Mermaid: <<interface>> Shape
            add(get(mark[2]), mark[1])
            continue
        found = _CLASS.match(line)
        if found:
            name, rest = found["name"], found["rest"]
            alias = re.search(r"\bas\s+(" + _NAME + r")", rest)
            label = re.search(r'\["([^"]+)"\]', rest)
            if alias:                                                 # the quoted or the short one: the first that is a name
                shown = _unquote(name) if re.fullmatch(r"[^\W\d]\w*", _unquote(name)) else _unquote(alias[1])
                aliases[_unquote(name)] = aliases[_unquote(alias[1])] = shown
            elif label and re.fullmatch(r"[^\W\d][\w.]*", label[1]):
                aliases[_unquote(name)] = label[1]
            cls = get(name)
            if found["abstract"] or found["kind"] == "abstract":
                cls["stereotype"] = "abstract"
            elif found["kind"] != "class":
                cls["stereotype"] = _STEREOTYPES[found["kind"]]
            mark = re.search(r"<<[^>]+>>", rest)
            if mark:
                add(cls, mark[0])
            for parents in re.findall(r"\b(?:extends|implements)\s+([\w.,\s]+?)(?=\bextends\b|\bimplements\b|<<|$)", rest):
                for parent in _split(parents):
                    link(cls, get(parent), ("inherits", False, False))
            if found["open"]:
                for part in filter(None, (p.strip() for p in found["inline"].split(";"))):
                    if not add(cls, part):
                        problems.append({"line": number, "text": part})
                if not found["close"]:
                    current = cls
            continue
        found = _RELATION.match(line)
        if found:
            a, b = get(found["a"]), get(found["b"])
            if "hidden" not in found["line"]:
                link(a, b, _relation(found))
            continue
        found = _MEMBER_OF.match(line)                                # Mermaid: Book : +str isbn
        if found and add(get(found["name"]), found["member"]):
            continue
        problems.append({"line": number, "text": line})

    for name in [n for n, c in classes.items() if c["stereotype"] == "module"]:    # structure.mermaid's function boxes
        functions += [{"module": MODULE, "name": m["name"], "signature": m["signature"]} for m in classes.pop(name)["methods"]]
    return {"format": kind, "problems": problems, "architecture": {
        "schema_version": structure.SCHEMA_VERSION,
        "modules": [{"name": MODULE, "path": None, "imports": []}],
        "classes": list(classes.values()), "functions": functions}}


# --- the comparison --------------------------------------------------------------------------------------------------

def _same(name: str) -> str:
    """The form in which names are compared: ``dueDate``, ``due_date`` and ``_due_date`` are the same."""
    return name.replace("_", "").casefold()


def _parameters(signature: str) -> tuple[list[str], int, bool]:
    """(names without ``self``, how many of them are required, whether ``*args`` / ``**kwargs`` are taken)."""
    a = ast.parse(f"def f{signature}: ...").body[0].args
    positional = [*a.posonlyargs, *a.args]
    required = len(positional) - len(a.defaults)
    if positional and positional[0].arg in ("self", "cls"):
        positional, required = positional[1:], max(0, required - 1)
    names = [x.arg for x in positional] + [x.arg for x in a.kwonlyargs]
    return names, required + sum(d is None for d in a.kw_defaults), bool(a.vararg or a.kwarg)


def _parameter_problem(drawn: list[dict], signature: str) -> str | None:
    """Why the code's parameters are not the drawn ones, or None. Extra parameters with a default are allowed."""
    names, required, open_ended = _parameters(signature)
    have = {_same(n) for n in names}
    drawn = [p for p in drawn if p["name"] not in ("self", "cls")]
    missing = [p["name"] for p in drawn if p["sure"] and _same(p["name"].lstrip("*")) not in have]
    if missing and not open_ended:
        return f"eksik parametre: {', '.join(missing)}"
    if len(names) < len(drawn) and not open_ended:
        return f"{len(drawn)} parametre yerine {len(names)}"
    if required > len(drawn):
        known = {_same(p["name"].lstrip("*")) for p in drawn}
        more = [n for n in names if _same(n) not in known]
        return f"fazla parametre: {', '.join(more)}" if len(more) <= len(names) - len(drawn) \
            else f"{len(drawn)} parametre yerine {len(names)}"
    return None


def conformance(diagram: dict, code: dict) -> dict:
    """``{"score", "found", "expected", "parts", "missing", "extra"}`` (docs/tool-api.md, 2.3). ``diagram`` and
    ``code`` are architectures (``parse(text)["architecture"]`` and ``structure.extract``)."""
    by_id = {c["id"]: c for c in code["classes"]}
    by_name: dict[str, dict] = {}
    for c in code["classes"]:
        by_name.setdefault(_same(c["name"].rsplit(".", 1)[-1]), c)
    counted: dict[str, list[tuple[str, bool]]] = {part: [] for part in PARTS}
    extra: list[list[str]] = []

    def family(cls: dict) -> list[dict]:
        """The class and its bases in the project: an inherited field or method is there too."""
        found, todo = [], [cls]
        while todo:
            c = todo.pop(0)
            if c not in found:
                found.append(c)
                todo += [by_id[b] for b in c["bases"] if b in by_id]
        return found

    def points(cls: dict, key: str) -> set[str]:
        return {_same(t.rsplit(".", 1)[-1]) for c in family(cls) for t in c[key]}

    drawn_names = {_same(c["name"]) for c in diagram["classes"]}
    for c in diagram["classes"]:
        own = by_name.get(_same(c["name"]))
        counted["Sınıflar"].append((c["name"], own is not None))
        line = family(own) if own else []
        methods: dict[str, dict] = {}
        for k in line:
            for m in k["methods"]:
                methods.setdefault(_same(m["name"]), m)
        fields = {_same(f) for k in line for f in k["fields"]}
        for f in c["fields"]:                                         # a @property is a method in the code
            counted["Alanlar"].append((f"{c['name']}.{f}", _same(f) in fields or _same(f) in methods))
        for m in c["methods"]:
            constructor = _same(m["name"]) in (_same(c["name"]), "init")
            there = methods.get("init") if constructor else methods.get(_same(m["name"]))
            made = constructor and own is not None and own.get("stereotype") == "dataclass"   # writes its own __init__
            counted["Metotlar"].append((f"{c['name']}.{m['name']}()", there is not None or made))
            if there is not None:
                problem = _parameter_problem(m.get("parameters") or [], there["signature"])
                counted["Parametreler"].append((f"{c['name']}.{m['name']}(): {problem}", problem is None))
        for base in c["bases"]:
            counted["Kalıtım"].append((f"{c['name']} → {base}", own is not None and _same(base) in points(own, "bases")))
        both_ways = {r["to"] for r in c.get("relations") or [] if r.get("undirected")}
        for used in c["uses"]:
            there = own is not None and _same(used) in points(own, "uses")
            other = by_name.get(_same(used))
            if not there and used in both_ways and other is not None:
                there = _same(c["name"]) in points(other, "uses")
            counted["İlişkiler"].append((f"{c['name']} → {used}", there))

    drawn = {_same(c["name"]): c for c in diagram["classes"]}
    for k in code["classes"]:
        name = k["name"].rsplit(".", 1)[-1]
        c = drawn.get(_same(name))
        if c is None:
            extra.append(["sınıf", k["name"]])
            continue
        known = {_same(x) for x in [*c["fields"], *(m["name"] for m in c["methods"])]}
        extra += [["metot", f"{name}.{m['name']}()"] for m in k["methods"]
                  if _same(m["name"]) not in known and not re.fullmatch(r"__\w+__", m["name"])]
        extra += [["alan", f"{name}.{f}"] for f in k["fields"] if _same(f) not in known]
        extra += [["kalıtım", f"{name} → {b.rsplit('.', 1)[-1]}"] for b in k["bases"]
                  if b in by_id and _same(b.rsplit(".", 1)[-1]) in drawn_names
                  and _same(b.rsplit(".", 1)[-1]) not in {_same(x) for x in c["bases"]}]
    drawn_functions = {_same(f["name"]) for f in diagram.get("functions") or []}
    extra += [["fonksiyon", f"{f['name']}()"] for f in code["functions"] if _same(f["name"]) not in drawn_functions]

    items = [item for part in PARTS for item in counted[part]]
    found = sum(ok for _, ok in items)
    score = None if not items else 100 if found == len(items) else min(99, round(100 * found / len(items)))
    return {
        "score": score, "found": found, "expected": len(items),
        "parts": [{"name": part, "found": sum(ok for _, ok in counted[part]), "expected": len(counted[part])}
                  for part in PARTS if counted[part]],
        "missing": [name for name, ok in items if not ok], "extra": extra}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read a UML class diagram; compare Python code with it")
    parser.add_argument("diagram", type=Path, help="a file with a Mermaid classDiagram or a PlantUML class diagram")
    parser.add_argument("code", type=Path, nargs="?", help="a .py file or a folder; without it, print the parsed diagram")
    args = parser.parse_args(argv)
    for source in (args.diagram, args.code):
        if source is not None and not source.exists():
            print(f"not found: {source}", file=sys.stderr)
            return 2
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    result = parse(args.diagram.read_text(encoding="utf-8"))
    if args.code is not None:
        result = conformance(result["architecture"], structure.extract(structure.read_code(args.code)))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
