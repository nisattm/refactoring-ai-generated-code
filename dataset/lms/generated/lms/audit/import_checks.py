"""Validation of an import document: layout, single records, references and consistency
(LIB-IO-03, LIB-IO-04, LIB-IO-10, LIB-IO-11)."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from lms.audit.exchange_schemas import FORMAT_VERSION, LISTS, RECORD_MODELS
from lms.core.text import normalize
from lms.members.service import type_field_problems

MAX_PROBLEMS = 100

Parsed = dict[str, list[Any]]


class Problems:
    """Collects at most ``MAX_PROBLEMS`` problems (LIB-IO-03)."""

    def __init__(self) -> None:
        self.items: list[dict[str, str]] = []

    def add(self, field: str, problem: str) -> None:
        if len(self.items) < MAX_PROBLEMS:
            self.items.append({"field": field, "problem": problem})

    def __bool__(self) -> bool:
        return bool(self.items)


def record_path(name: str, index: int, field: str | None = None) -> str:
    return f"{name}[{index}]" if field is None else f"{name}[{index}].{field}"


def _error_field(name: str, index: int, loc: tuple[Any, ...]) -> str:
    return record_path(name, index, ".".join(str(part) for part in loc) or None)


# --- structure ------------------------------------------------------------------------


def _check_header(data: dict[str, Any], problems: Problems) -> None:
    if "format_version" not in data:
        problems.add("format_version", "field required")
    else:
        version = data["format_version"]
        if isinstance(version, bool) or version != FORMAT_VERSION:
            problems.add("format_version", f"format_version must be {FORMAT_VERSION}")
    for key in data:
        if key != "format_version" and key not in LISTS:
            problems.add(str(key), "unknown field")


def _parse_record(name: str, index: int, item: Any, problems: Problems) -> Any:
    """The validated record, or ``None`` after adding the problems of an invalid one."""
    if not isinstance(item, dict):
        problems.add(record_path(name, index), "must be an object")
        return None
    try:
        return RECORD_MODELS[name].model_validate(item)
    except ValidationError as exc:
        seen: set[str] = set()
        for err in exc.errors():
            field = _error_field(name, index, tuple(err["loc"]))
            if field not in seen:
                seen.add(field)
                problems.add(field, str(err["msg"]))
        return None


def parse(data: Any, problems: Problems) -> Parsed:
    """Validate the document layout and every record on its own. Returns the valid records
    (``None`` in place of an invalid one, so list positions stay meaningful)."""
    parsed: Parsed = {name: [] for name in LISTS}
    if not isinstance(data, dict):
        problems.add("body", "the dataset must be a JSON object")
        return parsed
    _check_header(data, problems)
    for name in LISTS:
        if name not in data:
            problems.add(name, "field required")
            continue
        items = data[name]
        if not isinstance(items, list):
            problems.add(name, "must be a list")
            continue
        parsed[name] = [_parse_record(name, index, item, problems) for index, item in enumerate(items)]
    return parsed


# --- references and consistency ---------------------------------------------------------


def _raw_ids(data: Any, name: str) -> set[int]:
    items = data.get(name) if isinstance(data, dict) else None
    if not isinstance(items, list):
        return set()
    return {
        item["id"]
        for item in items
        if isinstance(item, dict) and isinstance(item.get("id"), int) and not isinstance(item["id"], bool)
    }


def _present(parsed: Parsed, name: str) -> list[tuple[int, Any]]:
    """The valid records of a list with their positions."""
    return [(index, rec) for index, rec in enumerate(parsed[name]) if rec is not None]


def _check_unique(
    parsed: Parsed, name: str, key: Callable[[Any], Any], field: str, problem: str, problems: Problems
) -> None:
    seen: set[Any] = set()
    for index, rec in _present(parsed, name):
        value = key(rec)
        if value is None:
            continue
        if value in seen:
            problems.add(record_path(name, index, field), problem)
        seen.add(value)


def _check_uniqueness(parsed: Parsed, problems: Problems) -> None:
    for name in LISTS:
        _check_unique(parsed, name, lambda r: r.id, "id", "id is used more than once", problems)
    _check_unique(parsed, "branches", lambda r: r.code, "code", "code is already used", problems)
    _check_unique(parsed, "publishers", lambda r: normalize(r.name), "name", "name is already used", problems)
    _check_unique(parsed, "books", lambda r: r.isbn, "isbn", "isbn is already used", problems)
    _check_unique(parsed, "copies", lambda r: r.barcode, "barcode", "barcode is already used", problems)
    _check_unique(parsed, "members", lambda r: r.email, "email", "email is already used", problems)
    _check_unique(
        parsed,
        "members",
        lambda r: normalize(r.university_id) if r.university_id is not None else None,
        "university_id",
        "university_id is already used",
        problems,
    )


class _Checker:
    """The state shared by the per-list checks."""

    def __init__(self, parsed: Parsed, data: Any, today: datetime.date, problems: Problems) -> None:
        self.parsed = parsed
        self.today = today
        self.problems = problems
        self.ids = {name: _raw_ids(data, name) for name in LISTS}

    def add(self, name: str, index: int, field: str, problem: str) -> None:
        self.problems.add(record_path(name, index, field), problem)

    def ref(self, name: str, index: int, field: str, value: int | None, target: str) -> None:
        if value is not None and value not in self.ids[target]:
            self.add(name, index, field, f"{target} id {value} does not exist")

    def books(self) -> None:
        for index, book in _present(self.parsed, "books"):
            self.ref("books", index, "publisher_id", book.publisher_id, "publishers")
            for author_id in book.author_ids:
                if author_id not in self.ids["authors"]:
                    self.add("books", index, "author_ids", f"author {author_id} does not exist")
            if book.publication_year > self.today.year:
                self.add("books", index, "publication_year", f"publication_year must not be after {self.today.year}")

    def copies(self) -> None:
        for index, copy in _present(self.parsed, "copies"):
            self.ref("copies", index, "book_id", copy.book_id, "books")
            self.ref("copies", index, "home_branch_id", copy.home_branch_id, "branches")
            self.ref("copies", index, "current_branch_id", copy.current_branch_id, "branches")
            if copy.acquired_on > self.today:
                self.add("copies", index, "acquired_on", "acquired_on must not be after today")
            if copy.current_branch_id is None and copy.status in ("available", "on_loan", "damaged"):
                self.add(
                    "copies", index, "current_branch_id", f"a copy with status {copy.status} needs a current branch"
                )

    def members(self) -> None:
        for index, member in _present(self.parsed, "members"):
            self.ref("members", index, "home_branch_id", member.home_branch_id, "branches")
            for issue in type_field_problems(member.membership_type, member.phone, member.university_id):
                self.add("members", index, issue["field"], issue["problem"])
            if member.valid_until < member.membership_start:
                self.add("members", index, "valid_until", "valid_until must not be before membership_start")

    def loans(self) -> None:
        copies = {copy.id: copy for _, copy in _present(self.parsed, "copies")}
        open_or_lost_copies: set[int] = set()
        for index, loan in _present(self.parsed, "loans"):
            self._loan_references(index, loan)
            self._loan_dates(index, loan)
            if loan.status == "returned":
                self._returned_loan(index, loan)
                continue
            self._unreturned_loan(index, loan)
            if loan.copy_id in open_or_lost_copies:
                self.add("loans", index, "copy_id", "the copy already has an open or lost loan")
            open_or_lost_copies.add(loan.copy_id)
            copy = copies.get(loan.copy_id)
            if copy is not None:
                self._loan_copy_state(index, loan, copy)

    def _loan_references(self, index: int, loan: Any) -> None:
        self.ref("loans", index, "copy_id", loan.copy_id, "copies")
        self.ref("loans", index, "member_id", loan.member_id, "members")
        self.ref("loans", index, "branch_id", loan.branch_id, "branches")
        self.ref("loans", index, "return_branch_id", loan.return_branch_id, "branches")

    def _loan_dates(self, index: int, loan: Any) -> None:
        if loan.due_date < loan.loan_date:
            self.add("loans", index, "due_date", "due_date must not be before loan_date")

    def _returned_loan(self, index: int, loan: Any) -> None:
        if loan.returned_on is None:
            self.add("loans", index, "returned_on", "returned_on is required for a returned loan")
        elif loan.returned_on < loan.loan_date:
            self.add("loans", index, "returned_on", "returned_on must not be before loan_date")
        if loan.return_branch_id is None:
            self.add("loans", index, "return_branch_id", "return_branch_id is required for a returned loan")

    def _unreturned_loan(self, index: int, loan: Any) -> None:
        if loan.returned_on is not None:
            self.add("loans", index, "returned_on", f"returned_on must be null for a {loan.status} loan")
        if loan.return_branch_id is not None:
            self.add("loans", index, "return_branch_id", f"return_branch_id must be null for a {loan.status} loan")

    def _loan_copy_state(self, index: int, loan: Any, copy: Any) -> None:
        if loan.status == "open" and copy.status != "on_loan":
            self.add("loans", index, "copy_id", "the copy of an open loan must have status on_loan")
        if loan.status == "lost" and (copy.status not in ("lost", "withdrawn") or copy.current_branch_id is not None):
            self.add("loans", index, "copy_id", "the copy of a lost loan must have status lost and no current branch")


def check_consistency(parsed: Parsed, data: Any, today: datetime.date, problems: Problems) -> None:
    """Uniqueness, references and cross-record rules of the parsed records."""
    _check_uniqueness(parsed, problems)
    checker = _Checker(parsed, data, today, problems)
    checker.books()
    checker.copies()
    checker.members()
    checker.loans()
