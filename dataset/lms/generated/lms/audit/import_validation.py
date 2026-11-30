"""Validation of an import document: layout, single records and cross-record consistency
(LIB-IO-02, LIB-IO-03, LIB-IO-10, LIB-IO-11)."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from lms.audit.exchange_schemas import FORMAT_VERSION, LISTS, RECORD_MODELS
from lms.core.text import normalize
from lms.members.service import type_field_problems

MAX_PROBLEMS = 100

# Valid records per list; ``None`` stands for an invalid record so list positions stay meaningful.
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


def path(name: str, index: int, field: str | None = None) -> str:
    return f"{name}[{index}]" if field is None else f"{name}[{index}].{field}"


def _error_field(name: str, index: int, loc: tuple[Any, ...]) -> str:
    return path(name, index, ".".join(str(part) for part in loc) or None)


def _valid_records(parsed: Parsed, name: str) -> list[tuple[int, Any]]:
    return [(index, rec) for index, rec in enumerate(parsed[name]) if rec is not None]


# --- structure ------------------------------------------------------------------------


def _check_version(data: dict[str, Any], problems: Problems) -> None:
    if "format_version" not in data:
        problems.add("format_version", "field required")
        return
    version = data["format_version"]
    if isinstance(version, bool) or version != FORMAT_VERSION:
        problems.add("format_version", f"format_version must be {FORMAT_VERSION}")


def _parse_record(name: str, index: int, item: Any, problems: Problems) -> Any:
    """The validated record, or ``None`` after reporting why ``item`` is invalid."""
    if not isinstance(item, dict):
        problems.add(path(name, index), "must be an object")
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
    """Validate the document layout and every record on its own."""
    parsed: Parsed = {name: [] for name in LISTS}
    if not isinstance(data, dict):
        problems.add("body", "the dataset must be a JSON object")
        return parsed
    _check_version(data, problems)
    for key in data:
        if key != "format_version" and key not in LISTS:
            problems.add(str(key), "unknown field")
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
    """Ids of the records of a list, including records that failed validation."""
    items = data.get(name) if isinstance(data, dict) else None
    if not isinstance(items, list):
        return set()
    return {
        item["id"]
        for item in items
        if isinstance(item, dict) and isinstance(item.get("id"), int) and not isinstance(item["id"], bool)
    }


def _check_unique(
    parsed: Parsed, name: str, key: Callable[[Any], Any], field: str, problem: str, problems: Problems
) -> None:
    seen: set[Any] = set()
    for index, rec in _valid_records(parsed, name):
        value = key(rec)
        if value is None:
            continue
        if value in seen:
            problems.add(path(name, index, field), problem)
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


class _References:
    """Checks that ids point to records of the document."""

    def __init__(self, data: Any, problems: Problems) -> None:
        self._ids = {name: _raw_ids(data, name) for name in LISTS}
        self._problems = problems

    def check(self, name: str, index: int, field: str, value: int | None, target: str) -> None:
        if value is not None and value not in self._ids[target]:
            self._problems.add(path(name, index, field), f"{target} id {value} does not exist")

    def has(self, target: str, value: int) -> bool:
        return value in self._ids[target]


def _check_books(parsed: Parsed, refs: _References, today: datetime.date, problems: Problems) -> None:
    for index, book in _valid_records(parsed, "books"):
        refs.check("books", index, "publisher_id", book.publisher_id, "publishers")
        for author_id in book.author_ids:
            if not refs.has("authors", author_id):
                problems.add(path("books", index, "author_ids"), f"author {author_id} does not exist")
        if book.publication_year > today.year:
            problems.add(path("books", index, "publication_year"), f"publication_year must not be after {today.year}")


def _check_copies(parsed: Parsed, refs: _References, today: datetime.date, problems: Problems) -> None:
    for index, copy in _valid_records(parsed, "copies"):
        refs.check("copies", index, "book_id", copy.book_id, "books")
        refs.check("copies", index, "home_branch_id", copy.home_branch_id, "branches")
        refs.check("copies", index, "current_branch_id", copy.current_branch_id, "branches")
        if copy.acquired_on > today:
            problems.add(path("copies", index, "acquired_on"), "acquired_on must not be after today")
        if copy.current_branch_id is None and copy.status in ("available", "on_loan", "damaged"):
            problems.add(
                path("copies", index, "current_branch_id"), f"a copy with status {copy.status} needs a current branch"
            )


def _check_members(parsed: Parsed, refs: _References, problems: Problems) -> None:
    for index, member in _valid_records(parsed, "members"):
        refs.check("members", index, "home_branch_id", member.home_branch_id, "branches")
        for issue in type_field_problems(member.membership_type, member.phone, member.university_id):
            problems.add(path("members", index, issue["field"]), issue["problem"])
        if member.valid_until < member.membership_start:
            problems.add(path("members", index, "valid_until"), "valid_until must not be before membership_start")


def _check_loan_dates(index: int, loan: Any, problems: Problems) -> None:
    if loan.due_date < loan.loan_date:
        problems.add(path("loans", index, "due_date"), "due_date must not be before loan_date")


def _check_returned_loan(index: int, loan: Any, problems: Problems) -> None:
    if loan.returned_on is None:
        problems.add(path("loans", index, "returned_on"), "returned_on is required for a returned loan")
    elif loan.returned_on < loan.loan_date:
        problems.add(path("loans", index, "returned_on"), "returned_on must not be before loan_date")
    if loan.return_branch_id is None:
        problems.add(path("loans", index, "return_branch_id"), "return_branch_id is required for a returned loan")


def _check_unreturned_loan(index: int, loan: Any, problems: Problems) -> None:
    """An open or lost loan carries no return data."""
    if loan.returned_on is not None:
        problems.add(path("loans", index, "returned_on"), f"returned_on must be null for a {loan.status} loan")
    if loan.return_branch_id is not None:
        problems.add(
            path("loans", index, "return_branch_id"), f"return_branch_id must be null for a {loan.status} loan"
        )


def _check_copy_status_of_loan(index: int, loan: Any, copy: Any, problems: Problems) -> None:
    if loan.status == "open" and copy.status != "on_loan":
        problems.add(path("loans", index, "copy_id"), "the copy of an open loan must have status on_loan")
    if loan.status == "lost" and (copy.status not in ("lost", "withdrawn") or copy.current_branch_id is not None):
        problems.add(
            path("loans", index, "copy_id"),
            "the copy of a lost loan must have status lost and no current branch",
        )


def _check_loans(parsed: Parsed, refs: _References, problems: Problems) -> None:
    copies = {copy.id: copy for _, copy in _valid_records(parsed, "copies")}
    open_or_lost_copies: set[int] = set()
    for index, loan in _valid_records(parsed, "loans"):
        refs.check("loans", index, "copy_id", loan.copy_id, "copies")
        refs.check("loans", index, "member_id", loan.member_id, "members")
        refs.check("loans", index, "branch_id", loan.branch_id, "branches")
        refs.check("loans", index, "return_branch_id", loan.return_branch_id, "branches")
        _check_loan_dates(index, loan, problems)
        if loan.status == "returned":
            _check_returned_loan(index, loan, problems)
            continue
        _check_unreturned_loan(index, loan, problems)
        if loan.copy_id in open_or_lost_copies:
            problems.add(path("loans", index, "copy_id"), "the copy already has an open or lost loan")
        open_or_lost_copies.add(loan.copy_id)
        copy = copies.get(loan.copy_id)
        if copy is not None:
            _check_copy_status_of_loan(index, loan, copy, problems)


def check_consistency(parsed: Parsed, data: Any, today: datetime.date, problems: Problems) -> None:
    """Uniqueness, references and cross-field rules of the valid records."""
    refs = _References(data, problems)
    _check_uniqueness(parsed, problems)
    _check_books(parsed, refs, today, problems)
    _check_copies(parsed, refs, today, problems)
    _check_members(parsed, refs, problems)
    _check_loans(parsed, refs, problems)
