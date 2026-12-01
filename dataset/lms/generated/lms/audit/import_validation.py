"""Validation of an import document: layout, single records and cross-record consistency
(LIB-IO-03, LIB-IO-04, LIB-IO-10, LIB-IO-11)."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from lms.audit.exchange_schemas import FORMAT_VERSION, LISTS, RECORD_MODELS
from lms.core.errors import ValidationFailed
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

    def raise_if_any(self) -> None:
        if self.items:
            raise ValidationFailed(self.items)


def field_path(name: str, index: int, field: str | None = None) -> str:
    return f"{name}[{index}]" if field is None else f"{name}[{index}].{field}"


def _error_field(name: str, index: int, loc: tuple[Any, ...]) -> str:
    return field_path(name, index, ".".join(str(part) for part in loc) or None)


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
    """The validated record, or ``None`` after reporting why ``item`` is invalid."""
    if not isinstance(item, dict):
        problems.add(field_path(name, index), "must be an object")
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


def parse_document(data: Any, problems: Problems) -> Parsed:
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


class _ConsistencyChecker:
    """Checks that need more than one record: unique values, references and state rules."""

    def __init__(self, parsed: Parsed, data: Any, today: datetime.date, problems: Problems) -> None:
        self.parsed = parsed
        self.today = today
        self.problems = problems
        self.ids = {name: _raw_ids(data, name) for name in LISTS}

    def records(self, name: str) -> list[tuple[int, Any]]:
        """``(index, record)`` of the valid records of a list."""
        return [(index, rec) for index, rec in enumerate(self.parsed[name]) if rec is not None]

    def run(self) -> None:
        self._check_uniqueness()
        self._check_books()
        self._check_copies()
        self._check_members()
        self._check_loans()

    # helpers

    def _unique(self, name: str, key: Callable[[Any], Any], field: str, problem: str) -> None:
        seen: set[Any] = set()
        for index, rec in self.records(name):
            value = key(rec)
            if value is None:
                continue
            if value in seen:
                self.problems.add(field_path(name, index, field), problem)
            seen.add(value)

    def _ref(self, name: str, index: int, field: str, value: int | None, target: str) -> None:
        if value is not None and value not in self.ids[target]:
            self.problems.add(field_path(name, index, field), f"{target} id {value} does not exist")

    def _problem(self, name: str, index: int, field: str, problem: str) -> None:
        self.problems.add(field_path(name, index, field), problem)

    # checks

    def _check_uniqueness(self) -> None:
        for name in LISTS:
            self._unique(name, lambda r: r.id, "id", "id is used more than once")
        self._unique("branches", lambda r: r.code, "code", "code is already used")
        self._unique("publishers", lambda r: normalize(r.name), "name", "name is already used")
        self._unique("books", lambda r: r.isbn, "isbn", "isbn is already used")
        self._unique("copies", lambda r: r.barcode, "barcode", "barcode is already used")
        self._unique("members", lambda r: r.email, "email", "email is already used")
        self._unique(
            "members",
            lambda r: normalize(r.university_id) if r.university_id is not None else None,
            "university_id",
            "university_id is already used",
        )

    def _check_books(self) -> None:
        for index, book in self.records("books"):
            self._ref("books", index, "publisher_id", book.publisher_id, "publishers")
            for author_id in book.author_ids:
                if author_id not in self.ids["authors"]:
                    self._problem("books", index, "author_ids", f"author {author_id} does not exist")
            if book.publication_year > self.today.year:
                self._problem(
                    "books", index, "publication_year", f"publication_year must not be after {self.today.year}"
                )

    def _check_copies(self) -> None:
        for index, copy in self.records("copies"):
            self._ref("copies", index, "book_id", copy.book_id, "books")
            self._ref("copies", index, "home_branch_id", copy.home_branch_id, "branches")
            self._ref("copies", index, "current_branch_id", copy.current_branch_id, "branches")
            if copy.acquired_on > self.today:
                self._problem("copies", index, "acquired_on", "acquired_on must not be after today")
            if copy.current_branch_id is None and copy.status in ("available", "on_loan", "damaged"):
                self._problem(
                    "copies", index, "current_branch_id", f"a copy with status {copy.status} needs a current branch"
                )

    def _check_members(self) -> None:
        for index, member in self.records("members"):
            self._ref("members", index, "home_branch_id", member.home_branch_id, "branches")
            for issue in type_field_problems(member.membership_type, member.phone, member.university_id):
                self._problem("members", index, issue["field"], issue["problem"])
            if member.valid_until < member.membership_start:
                self._problem("members", index, "valid_until", "valid_until must not be before membership_start")

    def _check_loans(self) -> None:
        copies = {copy.id: copy for _, copy in self.records("copies")}
        open_or_lost_copies: set[int] = set()
        for index, loan in self.records("loans"):
            self._ref("loans", index, "copy_id", loan.copy_id, "copies")
            self._ref("loans", index, "member_id", loan.member_id, "members")
            self._ref("loans", index, "branch_id", loan.branch_id, "branches")
            self._ref("loans", index, "return_branch_id", loan.return_branch_id, "branches")
            if loan.due_date < loan.loan_date:
                self._problem("loans", index, "due_date", "due_date must not be before loan_date")
            if loan.status == "returned":
                self._check_returned_loan(index, loan)
                continue
            self._check_unreturned_loan(index, loan)
            if loan.copy_id in open_or_lost_copies:
                self._problem("loans", index, "copy_id", "the copy already has an open or lost loan")
            open_or_lost_copies.add(loan.copy_id)
            copy = copies.get(loan.copy_id)
            if copy is not None:
                self._check_copy_state(index, loan, copy)

    def _check_returned_loan(self, index: int, loan: Any) -> None:
        if loan.returned_on is None:
            self._problem("loans", index, "returned_on", "returned_on is required for a returned loan")
        elif loan.returned_on < loan.loan_date:
            self._problem("loans", index, "returned_on", "returned_on must not be before loan_date")
        if loan.return_branch_id is None:
            self._problem("loans", index, "return_branch_id", "return_branch_id is required for a returned loan")

    def _check_unreturned_loan(self, index: int, loan: Any) -> None:
        if loan.returned_on is not None:
            self._problem("loans", index, "returned_on", f"returned_on must be null for a {loan.status} loan")
        if loan.return_branch_id is not None:
            self._problem(
                "loans", index, "return_branch_id", f"return_branch_id must be null for a {loan.status} loan"
            )

    def _check_copy_state(self, index: int, loan: Any, copy: Any) -> None:
        if loan.status == "open" and copy.status != "on_loan":
            self._problem("loans", index, "copy_id", "the copy of an open loan must have status on_loan")
        if loan.status == "lost" and (copy.status not in ("lost", "withdrawn") or copy.current_branch_id is not None):
            self._problem(
                "loans", index, "copy_id", "the copy of a lost loan must have status lost and no current branch"
            )


def check_consistency(parsed: Parsed, data: Any, today: datetime.date, problems: Problems) -> None:
    _ConsistencyChecker(parsed, data, today, problems).run()
