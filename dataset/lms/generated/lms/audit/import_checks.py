"""Uniqueness, reference and consistency checks of an import document (LIB-IO-03)."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any

from lms.audit.exchange_schemas import LISTS
from lms.audit.import_parse import Parsed
from lms.audit.problems import Problems, record_path
from lms.core.text import normalize
from lms.members.service import type_field_problems


def _raw_ids(data: Any, name: str) -> set[int]:
    """Ids found in the raw list ``name``, also those of records that failed validation."""
    items = data.get(name) if isinstance(data, dict) else None
    if not isinstance(items, list):
        return set()
    return {
        item["id"]
        for item in items
        if isinstance(item, dict) and isinstance(item.get("id"), int) and not isinstance(item["id"], bool)
    }


def _present(records: list[Any]) -> list[tuple[int, Any]]:
    """``(index, record)`` of the records that passed validation."""
    return [(index, rec) for index, rec in enumerate(records) if rec is not None]


class _ConsistencyChecker:
    def __init__(self, parsed: Parsed, data: Any, today: datetime.date, problems: Problems) -> None:
        self.parsed = parsed
        self.today = today
        self.problems = problems
        self.ids = {name: _raw_ids(data, name) for name in LISTS}

    def run(self) -> None:
        self._check_uniqueness()
        self._check_books()
        self._check_copies()
        self._check_members()
        self._check_loans()

    def _unique(self, name: str, key: Callable[[Any], Any], field: str, problem: str) -> None:
        seen: set[Any] = set()
        for index, rec in _present(self.parsed[name]):
            value = key(rec)
            if value is None:
                continue
            if value in seen:
                self.problems.add(record_path(name, index, field), problem)
            seen.add(value)

    def _ref(self, name: str, index: int, field: str, value: int | None, target: str) -> None:
        if value is not None and value not in self.ids[target]:
            self.problems.add(record_path(name, index, field), f"{target} id {value} does not exist")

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
        for index, book in _present(self.parsed["books"]):
            self._ref("books", index, "publisher_id", book.publisher_id, "publishers")
            for author_id in book.author_ids:
                if author_id not in self.ids["authors"]:
                    self.problems.add(record_path("books", index, "author_ids"), f"author {author_id} does not exist")
            if book.publication_year > self.today.year:
                self.problems.add(
                    record_path("books", index, "publication_year"),
                    f"publication_year must not be after {self.today.year}",
                )

    def _check_copies(self) -> None:
        for index, copy in _present(self.parsed["copies"]):
            self._ref("copies", index, "book_id", copy.book_id, "books")
            self._ref("copies", index, "home_branch_id", copy.home_branch_id, "branches")
            self._ref("copies", index, "current_branch_id", copy.current_branch_id, "branches")
            if copy.acquired_on > self.today:
                self.problems.add(record_path("copies", index, "acquired_on"), "acquired_on must not be after today")
            if copy.current_branch_id is None and copy.status in ("available", "on_loan", "damaged"):
                self.problems.add(
                    record_path("copies", index, "current_branch_id"),
                    f"a copy with status {copy.status} needs a current branch",
                )

    def _check_members(self) -> None:
        for index, member in _present(self.parsed["members"]):
            self._ref("members", index, "home_branch_id", member.home_branch_id, "branches")
            for issue in type_field_problems(member.membership_type, member.phone, member.university_id):
                self.problems.add(record_path("members", index, issue["field"]), issue["problem"])
            if member.valid_until < member.membership_start:
                self.problems.add(
                    record_path("members", index, "valid_until"), "valid_until must not be before membership_start"
                )

    def _check_loans(self) -> None:
        copies = {copy.id: copy for _, copy in _present(self.parsed["copies"])}
        open_or_lost_copies: set[int] = set()
        for index, loan in _present(self.parsed["loans"]):
            self._ref("loans", index, "copy_id", loan.copy_id, "copies")
            self._ref("loans", index, "member_id", loan.member_id, "members")
            self._ref("loans", index, "branch_id", loan.branch_id, "branches")
            self._ref("loans", index, "return_branch_id", loan.return_branch_id, "branches")
            if loan.due_date < loan.loan_date:
                self.problems.add(record_path("loans", index, "due_date"), "due_date must not be before loan_date")
            if loan.status == "returned":
                self._check_returned_loan(index, loan)
                continue
            self._check_unreturned_loan(index, loan)
            if loan.copy_id in open_or_lost_copies:
                self.problems.add(record_path("loans", index, "copy_id"), "the copy already has an open or lost loan")
            open_or_lost_copies.add(loan.copy_id)
            copy = copies.get(loan.copy_id)
            if copy is not None:
                self._check_copy_matches_loan(index, loan, copy)

    def _check_returned_loan(self, index: int, loan: Any) -> None:
        if loan.returned_on is None:
            self.problems.add(record_path("loans", index, "returned_on"), "returned_on is required for a returned loan")
        elif loan.returned_on < loan.loan_date:
            self.problems.add(record_path("loans", index, "returned_on"), "returned_on must not be before loan_date")
        if loan.return_branch_id is None:
            self.problems.add(
                record_path("loans", index, "return_branch_id"), "return_branch_id is required for a returned loan"
            )

    def _check_unreturned_loan(self, index: int, loan: Any) -> None:
        if loan.returned_on is not None:
            self.problems.add(
                record_path("loans", index, "returned_on"), f"returned_on must be null for a {loan.status} loan"
            )
        if loan.return_branch_id is not None:
            self.problems.add(
                record_path("loans", index, "return_branch_id"), f"return_branch_id must be null for a {loan.status} loan"
            )

    def _check_copy_matches_loan(self, index: int, loan: Any, copy: Any) -> None:
        if loan.status == "open" and copy.status != "on_loan":
            self.problems.add(
                record_path("loans", index, "copy_id"), "the copy of an open loan must have status on_loan"
            )
        if loan.status == "lost" and (copy.status not in ("lost", "withdrawn") or copy.current_branch_id is not None):
            self.problems.add(
                record_path("loans", index, "copy_id"),
                "the copy of a lost loan must have status lost and no current branch",
            )


def check_consistency(parsed: Parsed, data: Any, today: datetime.date, problems: Problems) -> None:
    """Adds a problem for every duplicate, dangling reference and contradicting field of the valid records."""
    _ConsistencyChecker(parsed, data, today, problems).run()
