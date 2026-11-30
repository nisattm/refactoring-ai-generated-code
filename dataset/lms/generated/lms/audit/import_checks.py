"""Second import stage: uniqueness, references and consistency between records (LIB-IO-04)."""

from __future__ import annotations

import datetime
from collections.abc import Callable, Iterator
from typing import Any

from lms.audit.exchange_schemas import LISTS
from lms.audit.import_support import Problems, field_path, normalize_optional
from lms.core.text import normalize
from lms.members.service import type_field_problems

Parsed = dict[str, list[Any]]

# Copy statuses that require the copy to be in a branch.
_STATUSES_WITH_BRANCH = ("available", "on_loan", "damaged")


def _raw_ids(data: Any, name: str) -> set[int]:
    """Ids of ``name`` as written in the document, including records that failed validation."""
    items = data.get(name) if isinstance(data, dict) else None
    if not isinstance(items, list):
        return set()
    return {
        item["id"]
        for item in items
        if isinstance(item, dict) and isinstance(item.get("id"), int) and not isinstance(item["id"], bool)
    }


class _ConsistencyChecker:
    def __init__(self, parsed: Parsed, data: Any, today: datetime.date, problems: Problems) -> None:
        self._parsed = parsed
        self._today = today
        self._problems = problems
        self._ids = {name: _raw_ids(data, name) for name in LISTS}

    def run(self) -> None:
        self._check_uniqueness()
        self._check_books()
        self._check_copies()
        self._check_members()
        self._check_loans()

    # --- helpers ----------------------------------------------------------------------

    def _records(self, name: str) -> Iterator[tuple[int, Any]]:
        """``(index, record)`` of the records that passed the first stage."""
        for index, rec in enumerate(self._parsed[name]):
            if rec is not None:
                yield index, rec

    def _problem(self, name: str, index: int, field: str, problem: str) -> None:
        self._problems.add(field_path(name, index, field), problem)

    def _check_ref(self, name: str, index: int, field: str, value: int | None, target: str) -> None:
        if value is not None and value not in self._ids[target]:
            self._problem(name, index, field, f"{target} id {value} does not exist")

    def _check_unique(self, name: str, key: Callable[[Any], Any], field: str, problem: str) -> None:
        seen: set[Any] = set()
        for index, rec in self._records(name):
            value = key(rec)
            if value is None:
                continue
            if value in seen:
                self._problem(name, index, field, problem)
            seen.add(value)

    # --- checks per list --------------------------------------------------------------

    def _check_uniqueness(self) -> None:
        for name in LISTS:
            self._check_unique(name, lambda r: r.id, "id", "id is used more than once")
        self._check_unique("branches", lambda r: r.code, "code", "code is already used")
        self._check_unique("publishers", lambda r: normalize(r.name), "name", "name is already used")
        self._check_unique("books", lambda r: r.isbn, "isbn", "isbn is already used")
        self._check_unique("copies", lambda r: r.barcode, "barcode", "barcode is already used")
        self._check_unique("members", lambda r: r.email, "email", "email is already used")
        self._check_unique(
            "members", lambda r: normalize_optional(r.university_id), "university_id", "university_id is already used"
        )

    def _check_books(self) -> None:
        for index, book in self._records("books"):
            self._check_ref("books", index, "publisher_id", book.publisher_id, "publishers")
            for author_id in book.author_ids:
                if author_id not in self._ids["authors"]:
                    self._problem("books", index, "author_ids", f"author {author_id} does not exist")
            if book.publication_year > self._today.year:
                self._problem(
                    "books", index, "publication_year", f"publication_year must not be after {self._today.year}"
                )

    def _check_copies(self) -> None:
        for index, copy in self._records("copies"):
            self._check_ref("copies", index, "book_id", copy.book_id, "books")
            self._check_ref("copies", index, "home_branch_id", copy.home_branch_id, "branches")
            self._check_ref("copies", index, "current_branch_id", copy.current_branch_id, "branches")
            if copy.acquired_on > self._today:
                self._problem("copies", index, "acquired_on", "acquired_on must not be after today")
            if copy.current_branch_id is None and copy.status in _STATUSES_WITH_BRANCH:
                self._problem(
                    "copies", index, "current_branch_id", f"a copy with status {copy.status} needs a current branch"
                )

    def _check_members(self) -> None:
        for index, member in self._records("members"):
            self._check_ref("members", index, "home_branch_id", member.home_branch_id, "branches")
            for issue in type_field_problems(member.membership_type, member.phone, member.university_id):
                self._problem("members", index, issue["field"], issue["problem"])
            if member.valid_until < member.membership_start:
                self._problem("members", index, "valid_until", "valid_until must not be before membership_start")

    def _check_loans(self) -> None:
        copies = {copy.id: copy for _, copy in self._records("copies")}
        claimed_copies: set[int] = set()  # copies with an open or lost loan
        for index, loan in self._records("loans"):
            self._check_loan_references(index, loan)
            if loan.due_date < loan.loan_date:
                self._problem("loans", index, "due_date", "due_date must not be before loan_date")
            if loan.status == "returned":
                self._check_returned_loan(index, loan)
            else:
                self._check_unreturned_loan(index, loan, copies.get(loan.copy_id), claimed_copies)

    def _check_loan_references(self, index: int, loan: Any) -> None:
        self._check_ref("loans", index, "copy_id", loan.copy_id, "copies")
        self._check_ref("loans", index, "member_id", loan.member_id, "members")
        self._check_ref("loans", index, "branch_id", loan.branch_id, "branches")
        self._check_ref("loans", index, "return_branch_id", loan.return_branch_id, "branches")

    def _check_returned_loan(self, index: int, loan: Any) -> None:
        if loan.returned_on is None:
            self._problem("loans", index, "returned_on", "returned_on is required for a returned loan")
        elif loan.returned_on < loan.loan_date:
            self._problem("loans", index, "returned_on", "returned_on must not be before loan_date")
        if loan.return_branch_id is None:
            self._problem("loans", index, "return_branch_id", "return_branch_id is required for a returned loan")

    def _check_unreturned_loan(self, index: int, loan: Any, copy: Any, claimed_copies: set[int]) -> None:
        """An open or lost loan: no return data, one such loan per copy, and a matching copy status."""
        if loan.returned_on is not None:
            self._problem("loans", index, "returned_on", f"returned_on must be null for a {loan.status} loan")
        if loan.return_branch_id is not None:
            self._problem(
                "loans", index, "return_branch_id", f"return_branch_id must be null for a {loan.status} loan"
            )
        if loan.copy_id in claimed_copies:
            self._problem("loans", index, "copy_id", "the copy already has an open or lost loan")
        claimed_copies.add(loan.copy_id)
        if copy is None:
            return
        if loan.status == "open" and copy.status != "on_loan":
            self._problem("loans", index, "copy_id", "the copy of an open loan must have status on_loan")
        if loan.status == "lost" and (copy.status not in ("lost", "withdrawn") or copy.current_branch_id is not None):
            self._problem(
                "loans", index, "copy_id", "the copy of a lost loan must have status lost and no current branch"
            )


def check_consistency(parsed: Parsed, data: Any, today: datetime.date, problems: Problems) -> None:
    """Add a problem for every duplicate, dangling reference and inconsistent state in ``parsed``."""
    _ConsistencyChecker(parsed, data, today, problems).run()
