"""tool/analyzer/structure.py: class structure, Mermaid text and what changed (#292). Standard library only."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tool.analyzer import structure, uml

REPO = Path(__file__).resolve().parents[3]
PROJECT = REPO / "tool" / "samples" / "project"
LMS = REPO / "dataset" / "lms" / "generated" / "lms"


def one(source: str) -> dict:
    return structure.extract({"shop.py": source})


def cls(architecture: dict, class_id: str) -> dict:
    return next(c for c in architecture["classes"] if c["id"] == class_id)


def kinds(c: dict) -> dict:
    return {r["to"].rsplit(".", 1)[-1]: r["kind"] for r in c["relations"]}


def test_fields_methods_and_signatures():
    a = one('''
class Order:
    count = 0
    __slots__ = ("x",)
    def __init__(self, item: str, qty: int = 1) -> None:
        self.item = item
        self.a, self.b = 1, 2
    @property
    def total(self) -> int: return 1
    @total.setter
    def total(self, value): pass
    @staticmethod
    def parse(text): text.ignored = 1
def main(): pass
''')
    order = cls(a, "shop.Order")
    assert order["fields"] == ["count", "item", "a", "b"]
    assert order["field_types"] == {"item": "str"}                # from the parameter it is filled from
    assert order["methods"] == [
        {"name": "__init__", "signature": "(self, item: str, qty: int=1) -> None"},
        {"name": "total", "signature": "(self) -> int"}, {"name": "parse", "signature": "(text)"}]
    assert a["functions"] == [{"module": "shop", "name": "main", "signature": "()"}]



def test_a_field_of_a_base_class_stays_with_the_base():
    a = structure.extract({
        "bank.py": """
from savings import Plan
class Account:
    def __init__(self, owner: str, balance: float = 0.0):
        self.owner, self.balance = owner, balance
class Savings(Account):
    def __init__(self, owner: str, rate: float):
        super().__init__(owner)
        self.rate = rate
    def add_interest(self):
        self.balance += self.balance * self.rate
class Fixed(Savings):
    owner: str = "bank"
    def lock(self):
        self.rate = 0
        self.locked = True
""",
        "savings.py": "class Plan:\n    def __init__(self):\n        self.balance = 0\n"})
    assert cls(a, "bank.Account")["fields"] == ["owner", "balance"]
    assert cls(a, "bank.Savings")["fields"] == ["rate"]           # balance is Account's, set here only
    assert cls(a, "bank.Fixed")["fields"] == ["locked"]           # owner and rate come from two levels up
    assert cls(a, "savings.Plan")["fields"] == ["balance"]        # no base: its own


def test_relations_between_classes():
    a = one('''
from dataclasses import dataclass, field
class Item: pass
class Address: pass
class Customer: pass
class Receipt: pass
class Cart(Item):
    def __init__(self, customer: "Customer"):
        self.address = Address()
        self.customer = customer
    def pay(self) -> "Receipt | None": ...
@dataclass
class Box:
    owner: Customer
    address: Address = field(default_factory=Address)
''')
    cart = cls(a, "shop.Cart")
    assert cart["bases"] == ["shop.Item"]
    assert kinds(cart) == {"Address": "composition", "Customer": "association", "Receipt": "dependency"}
    assert cart["uses"] == ["shop.Address", "shop.Customer", "shop.Receipt"]       # the base is not among them
    assert cart["field_types"] == {"address": "Address", "customer": "Customer"}
    assert kinds(cls(a, "shop.Box")) == {"Customer": "association", "Address": "composition"}
    assert cls(a, "shop.Box")["stereotype"] == "dataclass"


def test_stereotypes():
    a = one('''
import abc, enum
from typing import Protocol
class Colour(enum.Enum): RED = 1
class Shape(abc.ABC):
    @abc.abstractmethod
    def area(self): ...
class Priced(Protocol):
    def price(self): ...
''')
    assert [c["stereotype"] for c in a["classes"]] == ["enumeration", "abstract", "interface"]


def test_names_are_found_through_imports():
    a = structure.extract({
        "shop/__init__.py": "from .models import Item\n",
        "shop/models.py": "class Item: pass\n",
        "shop/a.py": "from shop import models as m\nclass A(m.Item): pass\n",
        "shop/b.py": "from . import Item\nclass B(Item): pass\n",             # re-exported by the package
        "shop/c.py": "from shop.models import *\nclass C(Item): pass\n",
        "shop/d.py": "import json, shop.models\nclass D(shop.models.Item, json.JSONEncoder): pass\n",
        "shop/empty/__init__.py": ""})
    assert [cls(a, f"shop.{x.lower()}.{x}")["bases"] for x in "ABC"] == [["shop.models.Item"]] * 3
    assert cls(a, "shop.d.D")["bases"] == ["shop.models.Item", "json.JSONEncoder"]
    imports = {m["name"]: m["imports"] for m in a["modules"]}
    assert imports == {"shop": ["shop.models"], "shop.a": ["shop.models"], "shop.b": ["shop"],
                       "shop.c": ["shop.models"], "shop.d": ["shop.models"], "shop.models": []}


def test_a_broken_file_does_not_spoil_the_rest():
    a = structure.extract({"good.py": "class A: pass\n", "bad.py": "def f(:\n", "nul.py": b"\x00"})
    assert [c["id"] for c in a["classes"]] == ["good.A"]
    assert a["unparsable"] == ["bad.py", "nul.py"]


def test_circular_imports_and_names_end():
    a = structure.extract({"a.py": "from b import X\nclass A(X): pass\n", "b.py": "from a import X\n",
                           "c.py": "import a\n"})
    assert a["cycles"] == [["a", "b"]]
    assert cls(a, "a.A")["bases"] == ["X"]                       # each imports it from the other: nowhere defined


def test_nested_classes_and_type_checking():
    a = one('''
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    class Hint: pass
class Outer:
    class Inner: pass
    def make(self): return self.Inner()
''')
    assert [c["id"] for c in a["classes"]] == ["shop.Hint", "shop.Outer", "shop.Outer.Inner"]


def test_diff_names_what_changed():
    before = structure.extract({
        "app.py": "from db import load\nclass Report:\n    def __init__(self): self.x = 1\n"
                  "    def read(self): pass\n    def draw(self): pass\n    def show(self, a): pass\n"
                  "def total(rows):\n    return 1\n",
        "db.py": "import app\ndef load(): pass\n"})
    after = structure.extract({
        "app.py": "from db import load\nclass Reader:\n    def read(self): pass\n"
                  "class Painter:\n    def draw(self): pass\n"
                  "class Report:\n    def __init__(self): self.y = 1\n    def show(self, a, b): pass\n"
                  "def total(rows): return _add(rows)\ndef _add(rows): return _one(rows)\ndef _one(rows): return 1\n",
        "db.py": "def load(): pass\n"})
    d = structure.diff(before, after)
    assert d["classes"]["added"] == ["app.Painter", "app.Reader"] and d["classes"]["removed"] == []
    assert d["classes"]["changed"] == [{"id": "app.Report", "fields_added": ["y"], "fields_removed": ["x"],
                                        "methods_removed": ["read", "draw"], "methods_changed": ["show"]}]
    assert d["classes"]["split"] == [{"from": "app.Report", "into": ["app.Painter", "app.Reader"],
                                      "moved": ["draw", "read"]}]
    assert d["functions"]["added"] == ["app._add", "app._one"]
    assert d["functions"]["split"] == [{"from": "app.total", "into": ["app._add", "app._one"]}]
    assert d["imports"] == {"added": [], "removed": [["db", "app"]]}
    assert d["cycles"] == {"before": 1, "after": 0, "broken": [["app", "db"]], "new": []}
    json.dumps(d)


def test_a_shared_helper_and_a_renamed_function_are_no_split():
    before = one("def a():\n    x = 1\n    return x\ndef b():\n    x = 1\n    return x\ndef c():\n    return _old()\n"
                 "def _old(): pass\n")
    after = one("def a():\n    return _x()\ndef b():\n    return _x()\ndef _x(): return 1\ndef c():\n    return _new()\n"
                "def _new(): pass\n")
    assert structure.split_functions(before, after) == []


def test_a_renamed_class_is_not_a_split_one():
    d = structure.diff(one("class A:\n    def x(self): pass\n    def y(self): pass\n"),
                       one("class B:\n    def x(self): pass\n    def y(self): pass\n"))
    assert d["classes"]["split"] == []


def test_no_change_is_an_empty_diff():
    a = structure.extract(structure.read_code(PROJECT))
    d = structure.diff(a, a)
    assert not any(v for part in ("modules", "classes", "functions", "imports", "uses") for v in d[part].values())
    assert d["cycles"] == {"before": 0, "after": 0, "broken": [], "new": []}


def test_clinic_project():
    files = structure.read_code(PROJECT)
    a = structure.extract(files)
    assert [m["name"] for m in a["modules"]] == ["clinic.billing", "clinic.models", "clinic.reports", "clinic.scheduling"]
    schedule = cls(a, "clinic.scheduling.Schedule")
    assert schedule["fields"] == ["patients", "doctors", "appointments", "next_number"]
    assert kinds(schedule) == {"Appointment": "association", "Doctor": "association", "Patient": "association",
                               "ClinicError": "dependency"}
    # the same input gives the same output, also when the files come in another order
    assert json.dumps(a) == json.dumps(structure.extract(dict(reversed(list(files.items())))))


def test_mermaid_can_be_read_back():
    a = structure.extract(structure.read_code(PROJECT))
    text = structure.mermaid(a)
    assert text.startswith("classDiagram\n") and "    ClinicError <|-- " not in text
    assert "        +is_free(doctor_id: str, day: int, hour: int, minutes: int) bool\n" in text
    assert "    Schedule ..> ClinicError\n" in text
    parsed = uml.parse(text)
    assert parsed["problems"] == []
    result = uml.conformance(parsed["architecture"], a)
    assert (result["score"], result["missing"], result["extra"]) == (100, [], [])


def test_mermaid_names_of_equal_classes_stay_apart():
    text = structure.mermaid(structure.extract({"a.py": "class X: pass\n", "b.py": "class X: pass\n"}))
    assert 'class a_X["a.X"]' in text and 'class b_X["b.X"]' in text


@pytest.mark.skipif(not LMS.is_dir(), reason="the LMS is not here")
def test_lms():
    files = {f"lms/{rel}": source for rel, source in structure.read_code(LMS).items()}
    a = structure.extract(files)
    assert a["unparsable"] == [] and len(a["classes"]) == 484      # the analyzer's count in the baseline measurement
    assert len(a["cycles"]) == 1                                   # S18 of the baseline
    assert uml.parse(structure.mermaid(a))["problems"] == []
