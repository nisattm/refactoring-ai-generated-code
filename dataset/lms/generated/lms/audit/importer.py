"""Import of a JSON dataset (LIB-IO-01 to LIB-IO-06, LIB-IO-10, LIB-IO-11, LIB-IF-11)."""

from __future__ import annotations

import datetime
from collections.abc import Callable, Container, Iterator
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from pydantic import BaseModel, ValidationError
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


def _normalized_or_none(value: str | None) -> str | None:
    """The lookup key of an optional text."""
    return normalize(value) if value is not None else None


# --- structure ------------------------------------------------------------------------


def _validate_record(
    model: type[BaseModel], item: Any, name: str, index: int, problems: _Problems
) -> BaseModel | None:
    """Validate one record of the list ``name``; returns ``None`` (and adds problems) if it is invalid."""
    if not isinstance(item, dict):
        problems.add(_path(name, index), "must be an object")
        return None
    try:
        return model.model_validate(item)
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
    version = data.get("format_version")
    if "format_version" not in data:
        problems.add("format_version", "field required")
    elif isinstance(version, bool) or version != FORMAT_VERSION:
        problems.add("format_version", f"format_version must be {FORMAT_VERSION}")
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
        model = RECORD_MODELS[name]
        for index, item in enumerate(items):
            parsed[name].append(_validate_record(model, item, name, index, problems))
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


@dataclass
class _Context:
    """What every consistency check needs: the parsed records, the ids that exist, today and the problems."""

    parsed: dict[str, list[Any]]
    ids: dict[str, set[int]]
    today: datetime.date
    problems: _Problems

    def records(self, name: str) -> Iterator[tuple[int, Any]]:
        """``(index, record)`` of the valid records of the list ``name``."""
        for index, rec in enumerate(self.parsed[name]):
            if rec is not None:
                yield index, rec

    def add(self, name: str, index: int, field: str, problem: str) -> None:
        self.problems.add(_path(name, index, field), problem)

    def ref(self, name: str, index: int, field: str, value: int | None, target: str) -> None:
        if value is not None and value not in self.ids[target]:
            self.add(name, index, field, f"{target} id {value} does not exist")


def _check_unique(ctx: _Context, name: str, key: Callable[[Any], Any], field: str, problem: str) -> None:
    seen: set[Any] = set()
    for index, rec in ctx.records(name):
        value = key(rec)
        if value is None:
            continue
        if value in seen:
            ctx.add(name, index, field, problem)
        seen.add(value)


def _check_uniques(ctx: _Context) -> None:
    for name in LISTS:
        _check_unique(ctx, name, lambda r: r.id, "id", "id is used more than once")
    _check_unique(ctx, "branches", lambda r: r.code, "code", "code is already used")
    _check_unique(ctx, "publishers", lambda r: normalize(r.name), "name", "name is already used")
    _check_unique(ctx, "books", lambda r: r.isbn, "isbn", "isbn is already used")
    _check_unique(ctx, "copies", lambda r: r.barcode, "barcode", "barcode is already used")
    _check_unique(ctx, "members", lambda r: r.email, "email", "email is already used")
    _check_unique(
        ctx, "members", lambda r: _normalized_or_none(r.university_id), "university_id", "university_id is already used"
    )


def _check_books(ctx: _Context) -> None:
    for index, book in ctx.records("books"):
        ctx.ref("books", index, "publisher_id", book.publisher_id, "publishers")
        for author_id in book.author_ids:
            if author_id not in ctx.ids["authors"]:
                ctx.add("books", index, "author_ids", f"author {author_id} does not exist")
        if book.publication_year > ctx.today.year:
            ctx.add("books", index, "publication_year", f"publication_year must not be after {ctx.today.year}")


def _check_copies(ctx: _Context) -> None:
    for index, copy in ctx.records("copies"):
        ctx.ref("copies", index, "book_id", copy.book_id, "books")
        ctx.ref("copies", index, "home_branch_id", copy.home_branch_id, "branches")
        ctx.ref("copies", index, "current_branch_id", copy.current_branch_id, "branches")
        if copy.acquired_on > ctx.today:
            ctx.add("copies", index, "acquired_on", "acquired_on must not be after today")
        if copy.current_branch_id is None and copy.status in ("available", "on_loan", "damaged"):
            ctx.add("copies", index, "current_branch_id", f"a copy with status {copy.status} needs a current branch")


def _check_members(ctx: _Context) -> None:
    for index, member in ctx.records("members"):
        ctx.ref("members", index, "home_branch_id", member.home_branch_id, "branches")
        for issue in type_field_problems(member.membership_type, member.phone, member.university_id):
            ctx.add("members", index, issue["field"], issue["problem"])
        if member.valid_until < member.membership_start:
            ctx.add("members", index, "valid_until", "valid_until must not be before membership_start")


def _check_loan_state(loan: Any, index: int, ctx: _Context) -> None:
    """The ``returned_on`` and ``return_branch_id`` rules of the status of ``loan``."""
    if loan.status == "returned":
        if loan.returned_on is None:
            ctx.add("loans", index, "returned_on", "returned_on is required for a returned loan")
        elif loan.returned_on < loan.loan_date:
            ctx.add("loans", index, "returned_on", "returned_on must not be before loan_date")
        if loan.return_branch_id is None:
            ctx.add("loans", index, "return_branch_id", "return_branch_id is required for a returned loan")
        return
    if loan.returned_on is not None:
        ctx.add("loans", index, "returned_on", f"returned_on must be null for a {loan.status} loan")
    if loan.return_branch_id is not None:
        ctx.add("loans", index, "return_branch_id", f"return_branch_id must be null for a {loan.status} loan")


def _check_copy_conflict(loan: Any, index: int, claimed: set[int], ctx: _Context) -> None:
    """A copy has at most one open or lost loan (``claimed`` holds the copies that already have one)."""
    if loan.copy_id in claimed:
        ctx.add("loans", index, "copy_id", "the copy already has an open or lost loan")
    claimed.add(loan.copy_id)


def _check_copy_of_loan(loan: Any, copy: Any, index: int, ctx: _Context) -> None:
    """The status of the copy of an open or lost loan."""
    if copy is None:
        return
    if loan.status == "open" and copy.status != "on_loan":
        ctx.add("loans", index, "copy_id", "the copy of an open loan must have status on_loan")
    if loan.status == "lost" and (copy.status not in ("lost", "withdrawn") or copy.current_branch_id is not None):
        ctx.add("loans", index, "copy_id", "the copy of a lost loan must have status lost and no current branch")


def _check_loans(ctx: _Context) -> None:
    copies = {copy.id: copy for _, copy in ctx.records("copies")}
    claimed: set[int] = set()
    for index, loan in ctx.records("loans"):
        ctx.ref("loans", index, "copy_id", loan.copy_id, "copies")
        ctx.ref("loans", index, "member_id", loan.member_id, "members")
        ctx.ref("loans", index, "branch_id", loan.branch_id, "branches")
        ctx.ref("loans", index, "return_branch_id", loan.return_branch_id, "branches")
        if loan.due_date < loan.loan_date:
            ctx.add("loans", index, "due_date", "due_date must not be before loan_date")
        _check_loan_state(loan, index, ctx)
        if loan.status != "returned":
            _check_copy_conflict(loan, index, claimed, ctx)
            _check_copy_of_loan(loan, copies.get(loan.copy_id), index, ctx)


def _check_consistency(
    parsed: dict[str, list[Any]], data: Any, today: datetime.date, problems: _Problems
) -> None:
    ctx = _Context(parsed, {name: _raw_ids(data, name) for name in LISTS}, today, problems)
    _check_uniques(ctx)
    _check_books(ctx)
    _check_copies(ctx)
    _check_members(ctx)
    _check_loans(ctx)


# --- writing ------------------------------------------------------------------------------


def _is_empty(db: Session) -> bool:
    return all(db.scalar(sa.select(model.id).limit(1)) is None for model in (Branch, Book, Member))


def _branch_row(r: Any, now: datetime.datetime) -> Branch:
    return Branch(id=r.id, code=r.code, name=r.name, address=r.address, is_active=r.is_active, created_at=now)


def _book_row(r: Any, now: datetime.datetime) -> Book:
    return Book(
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


def _copy_row(r: Any) -> Copy:
    return Copy(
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


def _user_row(r: Any, now: datetime.datetime) -> User:
    return User(
        email=r.email,
        email_key=normalize(r.email),
        full_name=r.full_name,
        role="member",
        password_hash=UNUSABLE_PASSWORD_HASH,
        is_active=True,
        failed_login_count=0,
        created_at=now,
    )


def _member_row(r: Any, user: User, now: datetime.datetime) -> Member:
    return Member(
        id=r.id,
        full_name=r.full_name,
        email=r.email,
        phone=r.phone,
        membership_type=r.membership_type,
        university_id=r.university_id,
        university_id_key=_normalized_or_none(r.university_id),
        home_branch_id=r.home_branch_id,
        status=r.status,
        membership_start=r.membership_start,
        valid_until=r.valid_until,
        user_id=user.id,
        created_at=now,
    )


def _late_days(r: Any, today: datetime.date, holidays: Container[datetime.date]) -> int | None:
    """Working days after the due date: a returned loan counts to ``returned_on``, a lost loan to
    today, an open loan has none."""
    if r.status == "returned":
        end = r.returned_on
    elif r.status == "lost":
        end = today
    else:
        end = None
    return None if end is None else working_days_between(r.due_date, end, holidays)


def _loan_row(
    r: Any, terms: Any, created_by: int, today: datetime.date, holidays: Container[datetime.date]
) -> Loan:
    return Loan(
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


def _write_catalog(db: Session, now: datetime.datetime, parsed: dict[str, list[Any]]) -> None:
    """Branches, authors, publishers, books (with their authors) and copies."""
    db.add_all(_branch_row(r, now) for r in parsed["branches"])
    db.add_all(Author(id=r.id, name=r.name, name_key=normalize(r.name)) for r in parsed["authors"])
    db.add_all(Publisher(id=r.id, name=r.name, name_key=normalize(r.name)) for r in parsed["publishers"])
    db.flush()
    db.add_all(_book_row(r, now) for r in parsed["books"])
    db.flush()
    db.add_all(
        BookAuthor(book_id=r.id, author_id=author_id, position=position)
        for r in parsed["books"]
        for position, author_id in enumerate(r.author_ids)
    )
    db.add_all(_copy_row(r) for r in parsed["copies"])
    db.flush()


def _write_members(db: Session, now: datetime.datetime, parsed: dict[str, list[Any]]) -> None:
    """Members with one user each (LIB-IO-05)."""
    users = {r.id: _user_row(r, now) for r in parsed["members"]}
    db.add_all(users.values())
    db.flush()
    db.add_all(_member_row(r, users[r.id], now) for r in parsed["members"])
    db.flush()
    for member_id, user in users.items():
        user.member_id = member_id


def _write_loans(
    db: Session,
    now: datetime.datetime,
    created_by: int,
    holidays: Container[datetime.date],
    parsed: dict[str, list[Any]],
) -> None:
    types = {r.id: MEMBERSHIP_TYPES[r.membership_type] for r in parsed["members"]}
    today = now.date()
    db.add_all(_loan_row(r, types[r.member_id], created_by, today, holidays) for r in parsed["loans"])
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


# --- import -------------------------------------------------------------------------------


def _validate(data: Any, today: datetime.date) -> tuple[dict[str, list[Any]], _Problems]:
    """Layout, records and consistency of the dataset (no database access)."""
    problems = _Problems()
    parsed = _parse(data, problems)
    _check_consistency(parsed, data, today, problems)
    return parsed, problems


def _check_empty(db: Session) -> None:
    if not _is_empty(db):
        raise Conflict(
            "Import is allowed only when the database has no branch, book or member", code="DATABASE_NOT_EMPTY"
        )


def _check_taken_emails(db: Session, parsed: dict[str, list[Any]], problems: _Problems) -> None:
    taken = set(db.scalars(sa.select(User.email_key)))
    for index, member in enumerate(parsed["members"]):
        if normalize(member.email) in taken:
            problems.add(_path("members", index, "email"), "a user with this e-mail address already exists")


def _resolve_creator(db: Session, actor_user_id: int | None) -> int:
    """The user recorded as creator of the imported loans: the actor, else the first administrator."""
    if actor_user_id is not None:
        return actor_user_id
    admin_id = db.scalar(sa.select(User.id).where(User.role == "admin").order_by(User.id).limit(1))
    if admin_id is None:
        raise RuntimeError("an import needs an acting user or an administrator account")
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
    parsed, problems = _validate(data, now.date())
    if problems:
        raise ValidationFailed(problems.items)
    _check_empty(db)
    _check_taken_emails(db, parsed, problems)
    if problems:
        raise ValidationFailed(problems.items)

    counts = _write(db, now, _resolve_creator(db, actor_user_id), holidays, parsed)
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
