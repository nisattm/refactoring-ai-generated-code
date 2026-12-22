"""Tests of the UML-to-code engine (#295) with the refactoring engine's fake toolkit: no Docker, no Claude.

    python -m pytest tool/umlgen/tests -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tool" / "umlgen"))
sys.path.insert(0, str(ROOT / "tool" / "refactor" / "tests"))

import codearch  # noqa: E402
import conformance  # noqa: E402
import diagram  # noqa: E402
import generate  # noqa: E402
from test_engine import FakeToolkit  # noqa: E402

MERMAID = """classDiagram
    class Book {
        +str title
        +bool available
        +checkout() None
    }
    class Member {
        +str name
        +can_borrow() bool
    }
    class Student {
        +str school
    }
    class Library {
        +dict books
        +lend(title: str, member: Member) Book
    }
    Member <|-- Student
    Library "1" o-- "*" Book : stocks
"""

FULL = '''"""A small library."""


class Book:
    """A book."""

    def __init__(self, title: str) -> None:
        self.title = title
        self.available = True

    def checkout(self) -> None:
        """Lend it out."""
        self.available = False


class Member:
    """A member."""

    def __init__(self, name: str) -> None:
        self.name = name

    def can_borrow(self) -> bool:
        """Members may borrow."""
        return True


class Student(Member):
    """A student."""

    def __init__(self, name: str, school: str) -> None:
        super().__init__(name)
        self.school = school


class Library:
    """The library."""

    def __init__(self) -> None:
        self.books: dict[str, Book] = {}

    def lend(self, title: str, member: Member) -> Book:
        """Lend a book."""
        book = self.books[title]
        book.checkout()
        return book
'''

MISSING_LEND = FULL[:FULL.index("    def lend")].rstrip() + "\n"
EXTRA = FULL + '''

    def report(self) -> str:
        """Not in the diagram."""
        return ""

    def _helper(self) -> int:
        return 1
'''
BROKEN = "class Book(:\n    pass\n"
RAISES = "raise RuntimeError('no')\n"


def run(tmp_path, calls, uml=MERMAID, filename="library.py", extra=()):
    (tmp_path / "d.mmd").write_text(uml, encoding="utf-8")
    kit = FakeToolkit(calls)
    code = generate.main([str(tmp_path / "d.mmd"), "--out", str(tmp_path / "out"), "--filename", filename, *extra],
                         toolkit=kit)
    result_file = tmp_path / "out" / "result.json"
    result = json.loads(result_file.read_text()) if result_file.exists() else None
    return code, result, kit


def events(tmp_path):
    return [json.loads(x) for x in (tmp_path / "out" / "events.jsonl").read_text().splitlines()]


# --- the diagram, the code's architecture and the count ---------------------------------------------------------------

def test_mermaid_and_plantuml_give_the_same_classes():
    plant = """@startuml
class Book {
  +title : str
  +available : bool
  +checkout() : None
}
class Member {
  +name : str
  +can_borrow() : bool
}
class Student {
  +school : str
}
class Library {
  +books : dict
  +lend(title: str, member: Member) : Book
}
Member <|-- Student
Library o-- Book
@enduml"""
    a, b = diagram.parse(MERMAID), diagram.parse(plant)
    assert a["format"] == "mermaid" and b["format"] == "plantuml" and a["problems"] == b["problems"] == []
    for x in (a, b):
        classes = {c["name"]: c for c in x["architecture"]["classes"]}
        assert classes["Student"]["bases"] == ["Member"] and classes["Library"]["uses"] == ["Book"]
        assert classes["Book"]["fields"] == ["title", "available"]
        assert classes["Library"]["methods"][0]["name"] == "lend"


def test_the_screens_sample_gives_the_screens_count():
    """tool/ui/samples/uml-library.json and docs/tool-api.md 2.3: 97 %, 34 of 35, overdue_loans() missing."""
    sample = json.loads((ROOT / "tool" / "ui" / "samples" / "uml-library.json").read_text(encoding="utf-8"))
    drawn = diagram.parse(sample["uml"])["architecture"]
    code = codearch.architecture(sample["generated"]["code"], "library")
    result = conformance.conformance(drawn, conformance.comparable(code, drawn))
    assert (result["score"], result["found"], result["expected"]) == (97, 34, 35)
    assert result["missing"] == ["Library.overdue_loans()"]
    assert ["metot", "Library._find_book()"] in result["extra"]


def test_code_architecture_follows_3_4_1():
    arch = codearch.architecture(FULL, "library")
    classes = {c["name"]: c for c in arch["classes"]}
    assert classes["Student"]["bases"] == ["library.Member"] and classes["Student"]["fields"] == ["school"]
    assert classes["Library"]["uses"] == ["library.Book", "library.Member"]
    assert classes["Library"]["methods"][1] == {"name": "lend", "signature": "(self, title: str, member: Member) -> Book"}
    assert arch["functions"] == []
    with pytest.raises(SyntaxError):
        codearch.architecture(BROKEN, "x")


def test_the_score_rounds_as_the_screen():
    drawn = {"classes": [{"name": f"C{i}", "fields": [], "methods": [], "bases": [], "uses": []} for i in range(8)]}
    code = {"classes": [{"name": "C0", "fields": [], "methods": [], "bases": [], "uses": []}], "functions": []}
    assert conformance.conformance(drawn, code)["score"] == 13      # 12.5 %: Math.round, not banker's rounding


# --- the job ---------------------------------------------------------------------------------------------------------

def test_a_full_match_is_done_at_the_first_attempt(tmp_path):
    code, result, kit = run(tmp_path, [{"write": {"library.py": FULL}}])
    assert code == 0 and result["status"] == "done" and result["attempt"] == 1 and len(kit.seen) == 1
    assert result["conformance"]["score"] == 100 and result["conformance"]["missing"] == []
    assert result["generated"] == {"filename": "library.py", "code": FULL}
    assert (tmp_path / "out" / "generated" / "library.py").read_text() == FULL
    assert result["format"] == "mermaid" and result["model"] == "sonnet" and result["uml"] == MERMAID
    assert {c["name"] for c in result["architecture"]["classes"]} == {"Book", "Member", "Student", "Library"}
    assert result["error"] is None and result["cost"]["usd"] > 0
    prompt = kit.seen[0]["prompt"]
    assert "library.py" in prompt and "class Library" in prompt and "{" not in prompt.split("```")[0]
    assert [(e["event"], e.get("step")) for e in events(tmp_path)] == [("step", "generate"), ("step", "check"),
                                                                       ("run_done", None)]


def test_what_is_missing_is_asked_for_in_the_same_session(tmp_path):
    code, result, kit = run(tmp_path, [{"write": {"library.py": MISSING_LEND}, "session": "s1"},
                                       {"write": {"library.py": FULL}}])
    assert code == 0 and result["attempt"] == 2 and result["conformance"]["score"] == 100
    retry = kit.seen[1]
    assert "--resume" in retry["args"] and retry["args"][retry["args"].index("--resume") + 1] == "s1"
    assert "- Library.lend()" in retry["prompt"] and "attempt 2 of 3" in retry["prompt"]
    assert result["attempts"][0]["missing"] == ["Library.lend()"]
    assert [e.get("step") for e in events(tmp_path)][:4] == ["generate", "check", "retry", "generate"]


def test_public_extras_are_asked_to_go_private_ones_are_not(tmp_path):
    code, result, kit = run(tmp_path, [{"write": {"library.py": EXTRA[:EXTRA.index("    def lend")] +
                                                  EXTRA[EXTRA.index("\n\n    def report"):]}},
                                       {"write": {"library.py": FULL}}])
    prompt = kit.seen[1]["prompt"]
    assert "- metot Library.report()" in prompt and "_helper" not in prompt and "- Library.lend()" in prompt


def test_code_that_does_not_parse_or_import_is_sent_back(tmp_path):
    code, result, kit = run(tmp_path, [{"write": {"library.py": BROKEN}}, {"write": {"library.py": RAISES}},
                                       {"write": {"library.py": FULL}}])
    assert code == 0 and result["attempt"] == 3
    first, second = result["attempts"][:2]
    assert first["syntax_error"].startswith("line 1") and not first["usable"]
    assert "RuntimeError" in second["import_error"] and not second["usable"]
    assert "does not parse" in kit.seen[1]["prompt"] and "does not import" in kit.seen[2]["prompt"]


def test_the_best_usable_attempt_is_kept(tmp_path):
    code, result, kit = run(tmp_path, [{"write": {"library.py": MISSING_LEND}},
                                       {"write": {"library.py": BROKEN}},
                                       {"write": {"library.py": MISSING_LEND.replace("        self.school = school\n", "")}}])
    assert code == 0 and result["status"] == "done" and result["attempt"] == 1
    assert result["generated"]["code"] == MISSING_LEND and result["conformance"]["missing"] == ["Library.lend()"]
    assert len(result["attempts"]) == 3


def test_no_usable_attempt_fails(tmp_path):
    code, result, kit = run(tmp_path, [{"write": {"library.py": BROKEN}}] * 3)
    assert code == 4 and result["status"] == "failed" and result["error"]["code"] == "no_valid_code"
    assert result["generated"] is None and events(tmp_path)[-1] == {**events(tmp_path)[-1], "event": "run_done",
                                                                     "status": "failed"}


def test_a_call_that_fails_starts_the_next_attempt_afresh(tmp_path):
    code, result, kit = run(tmp_path, [{"write": {}, "model": "claude-x"}, {"write": {"library.py": FULL}}])
    assert code == 0 and result["attempt"] == 2 and result["attempts"][0]["call_status"] == "error"
    assert "--resume" not in kit.seen[1]["args"] and "Write a Python module" in kit.seen[1]["prompt"]


@pytest.mark.parametrize("uml,filename,message", [
    ("", "library.py", "empty"),
    ("flowchart TD\n  A --> B\n", "library.py", "not a class diagram"),
    ("classDiagram\n", "library.py", "no class"),
    (MERMAID, "my-lib.py", "not a module name"),
    (MERMAID, "../x.py", "not a module name"),
])
def test_input_errors(tmp_path, uml, filename, message):
    code, result, kit = run(tmp_path, [], uml=uml, filename=filename)
    assert code == 2 and result["status"] == "failed" and result["error"]["code"] == "invalid_input"
    assert message in result["error"]["message"] and kit.seen == []


def test_a_usage_limit_waits_for_the_quota(tmp_path):
    code, result, kit = run(tmp_path, [{"limit": True}])
    assert code == 5 and result["status"] == "waiting_quota" and "resets_at" in result


def test_the_cancel_file_stops_the_job(tmp_path):
    class Cancelling(FakeToolkit):
        def claude(self, job, work, session, args, folder):
            (job.out / "cancel").write_text("")
            return super().claude(job, work, session, args, folder)

    (tmp_path / "d.mmd").write_text(MERMAID)
    code = generate.main([str(tmp_path / "d.mmd"), "--out", str(tmp_path / "out")],
                         toolkit=Cancelling([{"write": {"generated.py": FULL}}]))
    result = json.loads((tmp_path / "out" / "result.json").read_text())
    assert code == 6 and result["status"] == "cancelled" and result["generated"] is None
