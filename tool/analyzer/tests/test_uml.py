"""tool/analyzer/uml.py: the diagram parser and the conformance score (#294). Standard library only."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tool.analyzer import structure, uml

REPO = Path(__file__).resolve().parents[3]
SAMPLES = REPO / "tool" / "samples" / "uml"
SAMPLE_JOB = json.loads((REPO / "tool" / "ui" / "samples" / "uml-library.json").read_text(encoding="utf-8"))


def diagram(text: str) -> dict:
    parsed = uml.parse(text)
    assert parsed["problems"] == []
    return {c["name"]: c for c in parsed["architecture"]["classes"]}


def score(text: str, code: str) -> dict:
    return uml.conformance(uml.parse(text)["architecture"], structure.extract({"code.py": code}))


def test_mermaid_and_plantuml_give_the_same_structure():
    mermaid, plantuml = (uml.parse((SAMPLES / f"library.{x}").read_text(encoding="utf-8")) for x in ("mmd", "puml"))
    assert (mermaid["format"], plantuml["format"]) == ("mermaid", "plantuml")
    assert mermaid["problems"] == plantuml["problems"] == []

    def shape(parsed):
        return {c["name"]: (c["fields"], [m["name"] for m in c["methods"]], c["bases"], c["relations"])
                for c in parsed["architecture"]["classes"]}
    assert shape(mermaid) == shape(plantuml)
    assert shape(mermaid)["Student"] == (["school"], ["can_borrow"], ["Member"], [])


@pytest.mark.parametrize("line, kind, name", [
    ("+str title", "field", "title"), ("title : str", "field", "title"), ("-balance: float = 0", "field", "balance"),
    ("title", "field", "title"), ("+List~int~ marks", "field", "marks"), ("{static} int count", "field", "count"),
    ("+lend(isbn: str) Loan", "method", "lend"), ("lend(isbn) : Loan", "method", "lend"),
    ("Loan lend(String isbn)", "method", "lend"), ("+area()* float", "method", "area"), ("{abstract} area()", "method", "area"),
    ("+f(cb: Callable[[int], str], x: tuple(int)) None", "method", "f")])
def test_members(line, kind, name):
    found = uml.member(line)
    assert (found["kind"], found["name"]) == (kind, name)


def test_lines_that_are_no_member():
    assert uml.member("???") is None and uml.member("f(") is None


@pytest.mark.parametrize("line, a, b, kind", [
    ("A <|-- B", "B", "A", "inherits"), ("B --|> A", "B", "A", "inherits"), ("A <|.. B", "B", "A", "inherits"),
    ("B -up-|> A", "B", "A", "inherits"), ("A *-- B", "A", "B", "composition"), ("B --* A", "A", "B", "composition"),
    ('A "1" o-- "0..*" B : has', "A", "B", "association"), ("A --> B", "A", "B", "association"),
    ("B <-- A", "A", "B", "association"), ("A ..> B : creates", "A", "B", "dependency"),
    ("A -> B", "A", "B", "association"), ("A -[#red]-> B", "A", "B", "association"), ("A -- B", "A", "B", "association")])
def test_arrows(line, a, b, kind):
    classes = diagram(f"@startuml\n{line}\n@enduml")
    if kind == "inherits":
        assert classes[a]["bases"] == [b] and classes[b]["bases"] == []
    else:
        assert [(r["to"], r["kind"]) for r in classes[a]["relations"]] == [(b, kind)] and classes[b]["relations"] == []


def test_forms_of_a_class():
    classes = diagram('''@startuml
abstract class Shape
interface Priced {
  price() : float
}
enum Colour { RED; GREEN }
class "Long name" as Long
class shop.Circle extends Shape implements Priced, Sized {
}
Long --> Shape
@enduml''')
    assert classes["Shape"]["stereotype"] == "abstract" and classes["Priced"]["stereotype"] == "interface"
    assert classes["Colour"]["fields"] == ["RED", "GREEN"]
    assert classes["Circle"]["bases"] == ["Shape", "Priced", "Sized"]
    assert classes["Long"]["uses"] == ["Shape"] and "Long name" not in classes
    classes = diagram('classDiagram\nnamespace shop {\n class A["The A"]:::big\n class B~T~ {\n  <<interface>>\n  +x() T\n }\n}\n'
                      'A : +str name\nA : +go(n)\n<<abstract>> A\nnote for A "text"\nstyle A fill:#fff\n')
    assert classes["A"]["fields"] == ["name"] and classes["A"]["methods"][0]["name"] == "go"
    assert classes["A"]["stereotype"] == "abstract" and classes["B"]["stereotype"] == "interface"


def test_a_line_that_is_not_understood_is_named():
    parsed = uml.parse("classDiagram\nclass A {\n +str x\n ???\n}\nwhat is this\n")
    assert parsed["problems"] == [{"line": 4, "text": "???"}, {"line": 6, "text": "what is this"}]
    assert parsed["architecture"]["classes"][0]["fields"] == ["x"]
    assert uml.parse("hello")["format"] is None and uml.parse("")["architecture"]["classes"] == []


def test_sample_job_of_the_screen():
    """The screen's sample: overdue_loans is drawn but not in the code."""
    parsed = uml.parse(SAMPLE_JOB["uml"])
    result = uml.conformance(parsed["architecture"], structure.extract({"library.py": SAMPLE_JOB["generated"]["code"]}))
    assert (result["score"], result["found"], result["expected"]) == (98, 44, 45)
    assert result["missing"] == ["Library.overdue_loans()"]
    assert ["metot", "Library._find_book()"] in result["extra"]


CODE = '''
class Account:
    def __init__(self, owner, balance=0):
        self.owner = owner
        self._balance = balance
    @property
    def isOpen(self): return True
    def add_interest(self, rate, *, round_to=2): return rate
class Saving(Account):
    def __init__(self, owner, bank):
        super().__init__(owner)
        self.bank = Bank()
class Bank: pass
'''


def test_everything_found_is_100():
    result = score('''classDiagram
class Account {
 +str owner
 -float balance
 +bool is_open
 +addInterest(rate: float) float
}
class Saving {
 +str owner
 +Saving(owner: str, bank: Bank)
}
Account <|-- Saving
Saving *-- Bank''', CODE)               # other spelling, a property, an inherited field, a constructor
    assert (result["score"], result["missing"], result["extra"]) == (100, [], [["alan", "Saving.bank"]])


def test_missing_and_wrong_items():
    result = score('''classDiagram
class Account {
 +int number
 +addInterest(rate: float, years: int) float
}
class Loan {
 +int id
}
Bank <|-- Saving
Bank --> Account''', CODE)
    assert result["missing"] == ["Loan", "Account.number", "Loan.id", "Account.addInterest(): eksik parametre: years",
                                 "Saving → Bank", "Bank → Account"]
    parts = {p["name"]: (p["found"], p["expected"]) for p in result["parts"]}
    assert parts == {"Sınıflar": (3, 4), "Alanlar": (0, 2), "Metotlar": (1, 1), "Parametreler": (0, 1), "Kalıtım": (0, 1),
                     "İlişkiler": (0, 1)}
    assert (result["found"], result["expected"], result["score"]) == (4, 10, 40)
    assert ["kalıtım", "Saving → Account"] in result["extra"]


@pytest.mark.parametrize("drawn, code, ok", [
    ("f()", "f(self)", True), ("f()", "f(self, a)", False), ("f()", "f(self, a=1)", True), ("f(a, b)", "f(self, a, b)", True),
    ("f(a: int)", "f(self, b)", False), ("f(int)", "f(self, count)", True), ("f(int, str)", "f(self, count)", False),
    ("f(a: int)", "f(self, *args)", True), ("f(dueDate: date)", "f(self, due_date)", True), ("f(int a)", "f(self, a)", True)])
def test_parameters(drawn, code, ok):
    result = score(f"classDiagram\nclass A {{\n +{drawn} int\n}}", f"class A:\n    def {code}: pass\n")
    assert (result["score"] == 100) is ok


def test_a_line_without_direction_and_a_dataclass():
    code = "from dataclasses import dataclass\n@dataclass\nclass A:\n    b: 'B'\nclass B: pass\n"
    assert score("classDiagram\nB -- A\nA : +A(b)", code)["score"] == 100
    assert score("classDiagram\nB --> A", code)["score"] < 100


def test_almost_everything_is_not_100():
    fields = "\n".join(f" +int x{i}" for i in range(400))
    code = "class A:\n" + "\n".join(f"    x{i} = 0" for i in range(399)) + "\n"
    assert score(f"classDiagram\nclass A {{\n{fields}\n}}", code)["score"] == 99


def test_an_empty_diagram_has_no_score():
    assert score("classDiagram", CODE)["score"] is None
