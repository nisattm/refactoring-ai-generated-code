"""Import of a JSON dataset (LIB-IO-01 to LIB-IO-06, LIB-IO-10, LIB-IO-11, LIB-IF-11)."""

from __future__ import annotations

import datetime
from collections.abc import Callable, Container, Iterator
from typing import Any

import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.orm import Session

from lms.audit.exchange_schemas import FORMAT_VERSION, LISTS, RECORD_MODELS
from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Author, Book, BookAuthor, Copy, Publisher
from lms.core.calendar import working_days_between
from lms.core.errors import Conflict, ValidationFailed
from lms.core.text import normalize
from lms.loans.models import Loan
from lms.members.models import Member
from lms.members.service import type_field_problems
from lms.members.types import MEMBERSHIP_TYPES
from lms.rooms.models import Room

MAX_PROBLEMS = 100
# LIB-IO-05: not a valid ``scrypt$salt$hash`` value, so no password ever matches.
UNUSABLE_PASSWORD_HASH = "!"


class _Problems:
    """Collects at most ``MAX_PROBLEMS`` problems (LIB-IO-03)."""

    def __init__(self) -> None:
        self.items: list[dict[str, str]] = []

    def add(self, field: str, problem: str) -> None:
        if len(self.items) < MAX_PROBLEMS:
            self.items.append({"field": field, "problem": problem})

    def __bool__(self) -> bool:
        return bool(self.items)


def _path(name: str, index: int, field: str | None = None) -> str:
    return f"{name}[{index}]" if field is None else f"{name}[{index}].{field}"


def _error_field(name: str, index: int, loc: tuple[Any, ...]) -> str:
    return _path(name, index, ".".join(str(part) for part in loc) or None)


# --- structure ------------------------------------------------------------------------


def _check_layout(data: dict[str, Any], problems: _Problems) -> None:
    """Version and top-level keys of the document."""
    if "format_version" not in data:
        problems.add("format_version", "field required")
    else:
        version = data["format_version"]
        if isinstance(version, bool) or version != FORMAT_VERSION:
            problems.add("format_version", f"format_version must be {FORMAT_VERSION}")
    for key in data:
        if key != "format_version" and key not in LISTS:
            problems.add(str(key), "unknown field")


def _parse_record(name: str, index: int, item: Any, problems: _Problems) -> Any:
    """The validated record, or ``None`` after adding its problems."""
    if not isinstance(item, dict):
        problems.add(_path(name, index), "must be an object")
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


def _parse(data: Any, problems: _Problems) -> dict[str, list[Any]]:
    """Validate the document layout and every record on its own. Returns the valid records
    (``None`` in place of an invalid one, so list positions stay meaningful)."""
    parsed: dict[str, list[Any]] = {name: [] for name in LISTS}
    if not isinstance(data, dict):
        problems.add("body", "the dataset must be a JSON object")
        return parsed
    _check_layout(data, problems)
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


def _university_key(rec: Any) -> str | None:
    return normalize(rec.university_id) if rec.university_id is not None else None


# (list, field, key of the value that must be unique, problem). Checked in this order.
_UNIQUE_CHECKS: tuple[tuple[str, str, Callable[[Any], Any], str], ...] = (
    *((name, "id", lambda r: r.id, "id is used more than once") for name in LISTS),
    ("branches", "code", lambda r: r.code, "code is already used"),
    ("publishers", "name", lambda r: normalize(r.name), "name is already used"),
    ("books", "isbn", lambda r: r.isbn, "isbn is already used"),
    ("copies", "barcode", lambda r: r.barcode, "barcode is already used"),
    ("members", "email", lambda r: r.email, "email is already used"),
    ("members", "university_id", _university_key, "university_id is already used"),
)


class _ConsistencyChecks:
    """Checks that the valid records of all lists fit together (ids, references, state rules)."""

    def __init__(self, parsed: dict[str, list[Any]], data: Any, today: datetime.date, problems: _Problems) -> None:
        self.parsed = parsed
        self.today = today
        self.problems = problems
        self.ids = {name: _raw_ids(data, name) for name in LISTS}

    def run(self) -> None:
        self._unique()
        self._books()
        self._copies()
        self._members()
        self._loans()

    def _records(self, name: str) -> Iterator[tuple[int, Any]]:
        """The valid records of a list with their positions."""
        for index, rec in enumerate(self.parsed[name]):
            if rec is not None:
                yield index, rec

    def _add(self, name: str, index: int, field: str, problem: str) -> None:
        self.problems.add(_path(name, index, field), problem)

    def _ref(self, name: str, index: int, field: str, value: int | None, target: str) -> None:
        if value is not None and value not in self.ids[target]:
            self._add(name, index, field, f"{target} id {value} does not exist")

    def _unique(self) -> None:
        for name, field, key, problem in _UNIQUE_CHECKS:
            seen: set[Any] = set()
            for index, rec in self._records(name):
                value = key(rec)
                if value is None:
                    continue
                if value in seen:
                    self._add(name, index, field, problem)
                seen.add(value)

    def _books(self) -> None:
        for index, book in self._records("books"):
            self._ref("books", index, "publisher_id", book.publisher_id, "publishers")
            for author_id in book.author_ids:
                if author_id not in self.ids["authors"]:
                    self._add("books", index, "author_ids", f"author {author_id} does not exist")
            if book.publication_year > self.today.year:
                self._add(
                    "books", index, "publication_year", f"publication_year must not be after {self.today.year}"
                )

    def _copies(self) -> None:
        for index, copy in self._records("copies"):
            self._ref("copies", index, "book_id", copy.book_id, "books")
            self._ref("copies", index, "home_branch_id", copy.home_branch_id, "branches")
            self._ref("copies", index, "current_branch_id", copy.current_branch_id, "branches")
            if copy.acquired_on > self.today:
                self._add("copies", index, "acquired_on", "acquired_on must not be after today")
            if copy.current_branch_id is None and copy.status in ("available", "on_loan", "damaged"):
                self._add(
                    "copies", index, "current_branch_id", f"a copy with status {copy.status} needs a current branch"
                )

    def _members(self) -> None:
        for index, member in self._records("members"):
            self._ref("members", index, "home_branch_id", member.home_branch_id, "branches")
            for issue in type_field_problems(member.membership_type, member.phone, member.university_id):
                self._add("members", index, issue["field"], issue["problem"])
            if member.valid_until < member.membership_start:
                self._add("members", index, "valid_until", "valid_until must not be before membership_start")

    def _loans(self) -> None:
        copies = {copy.id: copy for _, copy in self._records("copies")}
        open_or_lost_copies: set[int] = set()
        for index, loan in self._records("loans"):
            self._ref("loans", index, "copy_id", loan.copy_id, "copies")
            self._ref("loans", index, "member_id", loan.member_id, "members")
            self._ref("loans", index, "branch_id", loan.branch_id, "branches")
            self._ref("loans", index, "return_branch_id", loan.return_branch_id, "branches")
            if loan.due_date < loan.loan_date:
                self._add("loans", index, "due_date", "due_date must not be before loan_date")
            if loan.status == "returned":
                self._returned_loan(index, loan)
                continue
            self._unreturned_loan(index, loan)
            if loan.copy_id in open_or_lost_copies:
                self._add("loans", index, "copy_id", "the copy already has an open or lost loan")
            open_or_lost_copies.add(loan.copy_id)
            copy = copies.get(loan.copy_id)
            if copy is not None:
                self._loan_copy_state(index, loan, copy)

    def _returned_loan(self, index: int, loan: Any) -> None:
        if loan.returned_on is None:
            self._add("loans", index, "returned_on", "returned_on is required for a returned loan")
        elif loan.returned_on < loan.loan_date:
            self._add("loans", index, "returned_on", "returned_on must not be before loan_date")
        if loan.return_branch_id is None:
            self._add("loans", index, "return_branch_id", "return_branch_id is required for a returned loan")

    def _unreturned_loan(self, index: int, loan: Any) -> None:
        if loan.returned_on is not None:
            self._add("loans", index, "returned_on", f"returned_on must be null for a {loan.status} loan")
        if loan.return_branch_id is not None:
            self._add("loans", index, "return_branch_id", f"return_branch_id must be null for a {loan.status} loan")

    def _loan_copy_state(self, index: int, loan: Any, copy: Any) -> None:
        if loan.status == "open" and copy.status != "on_loan":
            self._add("loans", index, "copy_id", "the copy of an open loan must have status on_loan")
        if loan.status == "lost" and (copy.status not in ("lost", "withdrawn") or copy.current_branch_id is not None):
            self._add("loans", index, "copy_id", "the copy of a lost loan must have status lost and no current branch")


# --- writing ------------------------------------------------------------------------------


def _is_empty(db: Session) -> bool:
    return all(db.scalar(sa.select(model.id).limit(1)) is None for model in (Branch, Book, Member, Room))


def _write_catalog(db: Session, now: datetime.datetime, parsed: dict[str, list[Any]]) -> None:
    db.add_all(
        Branch(id=r.id, code=r.code, name=r.name, address=r.address, is_active=r.is_active, created_at=now)
        for r in parsed["branches"]
    )
    db.add_all(Author(id=r.id, name=r.name, name_key=normalize(r.name)) for r in parsed["authors"])
    db.add_all(Publisher(id=r.id, name=r.name, name_key=normalize(r.name)) for r in parsed["publishers"])
    db.flush()
    db.add_all(
        Book(
            id=r.id,
            isbn=r.isbn,
            title=r.title,
            title_key=normalize(r.title),
            subtitle=r.subtitle,
            publisher_id=r.publisher_id,
            publication_year=r.publication_year,
            language=r.language,
            classification=r.classification,
            created_at=now,
        )
        for r in parsed["books"]
    )
    db.flush()
    db.add_all(
        BookAuthor(book_id=r.id, author_id=author_id, position=position)
        for r in parsed["books"]
        for position, author_id in enumerate(r.author_ids)
    )
    db.add_all(
        Copy(
            id=r.id,
            book_id=r.book_id,
            barcode=r.barcode,
            home_branch_id=r.home_branch_id,
            current_branch_id=r.current_branch_id,
            price=r.price,
            status=r.status,
            acquired_on=r.acquired_on,
            shelf_location=r.shelf_location,
        )
        for r in parsed["copies"]
    )
    db.flush()


def _write_members(db: Session, now: datetime.datetime, parsed: dict[str, list[Any]]) -> None:
    """Each member gets a user that cannot log in (LIB-IO-05)."""
    users: dict[int, User] = {}
    for r in parsed["members"]:
        users[r.id] = User(
            email=r.email,
            email_key=normalize(r.email),
            full_name=r.full_name,
            role="member",
            password_hash=UNUSABLE_PASSWORD_HASH,
            is_active=True,
            failed_login_count=0,
            created_at=now,
        )
    db.add_all(users.values())
    db.flush()
    db.add_all(
        Member(
            id=r.id,
            full_name=r.full_name,
            email=r.email,
            phone=r.phone,
            membership_type=r.membership_type,
            university_id=r.university_id,
            university_id_key=_university_key(r),
            home_branch_id=r.home_branch_id,
            status=r.status,
            membership_start=r.membership_start,
            valid_until=r.valid_until,
            user_id=users[r.id].id,
            created_at=now,
        )
        for r in parsed["members"]
    )
    db.flush()
    for member_id, user in users.items():
        user.member_id = member_id


def _late_days(r: Any, today: datetime.date, holidays: Container[datetime.date]) -> int | None:
    if r.status == "returned":
        assert r.returned_on is not None
        return working_days_between(r.due_date, r.returned_on, holidays)
    if r.status == "lost":
        return working_days_between(r.due_date, today, holidays)
    return None


def _write_loans(
    db: Session,
    now: datetime.datetime,
    created_by: int,
    holidays: Container[datetime.date],
    parsed: dict[str, list[Any]],
) -> None:
    types = {r.id: MEMBERSHIP_TYPES[r.membership_type] for r in parsed["members"]}
    today = now.date()
    loans = []
    for r in parsed["loans"]:
        terms = types[r.member_id]
        loans.append(
            Loan(
                id=r.id,
                copy_id=r.copy_id,
                member_id=r.member_id,
                branch_id=r.branch_id,
                loan_date=r.loan_date,
                due_date=r.due_date,
                loan_period_days=terms.loan_period_days,
                max_renewals=terms.max_renewals,
                daily_fee=terms.daily_fee,
                renewal_count=r.renewal_count,
                status=r.status,
                returned_on=r.returned_on,
                return_branch_id=r.return_branch_id,
                condition_on_return="good" if r.status == "returned" else None,
                late_days=_late_days(r, today, holidays),
                created_by=created_by,
            )
        )
    db.add_all(loans)
    db.flush()


def _write(
    db: Session,
    now: datetime.datetime,
    created_by: int,
    holidays: Container[datetime.date],
    parsed: dict[str, list[Any]],
) -> dict[str, int]:
    _write_catalog(db, now, parsed)
    _write_members(db, now, parsed)
    _write_loans(db, now, created_by, holidays, parsed)
    return {name: len(parsed[name]) for name in LISTS}


def _check_stored_users(db: Session, parsed: dict[str, list[Any]], problems: _Problems) -> None:
    """A member's e-mail address must not belong to an existing user."""
    taken = set(db.scalars(sa.select(User.email_key)))
    for index, member in enumerate(parsed["members"]):
        if normalize(member.email) in taken:
            problems.add(_path("members", index, "email"), "a user with this e-mail address already exists")


def _creator_id(db: Session, actor_user_id: int | None) -> int:
    """The actor, or the first administrator if there is no actor (import without HTTP)."""
    if actor_user_id is not None:
        return actor_user_id
    admin_id = db.scalar(sa.select(User.id).where(User.role == "admin").order_by(User.id).limit(1))
    assert admin_id is not None
    return admin_id


def import_data(
    db: Session,
    now: datetime.datetime,
    actor_user_id: int | None,
    holidays: Container[datetime.date],
    data: Any,
) -> dict[str, int]:
    """Import ``data`` into the transaction of ``db``; returns the counts (LIB-IO-01).

    Raises ``ValidationFailed`` (LIB-IO-03) or ``Conflict`` with code ``DATABASE_NOT_EMPTY`` (LIB-IO-02).
    Check order: layout and records (422), then an empty database (409), then checks against stored users (422).
    """
    problems = _Problems()
    parsed = _parse(data, problems)
    _ConsistencyChecks(parsed, data, now.date(), problems).run()
    if problems:
        raise ValidationFailed(problems.items)
    if not _is_empty(db):
        raise Conflict(
            "Import is allowed only when the database has no branch, book or member", code="DATABASE_NOT_EMPTY"
        )

    _check_stored_users(db, parsed, problems)
    if problems:
        raise ValidationFailed(problems.items)

    counts = _write(db, now, _creator_id(db, actor_user_id), holidays, parsed)
    record(
        db,
        at=now,
        event="data_imported",
        actor_user_id=actor_user_id,
        entity_type="dataset",
        entity_id=None,
        details=dict(counts),
    )
    return counts
