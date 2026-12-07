"""Business logic of module 4: catalog (LIB-CAT-01 to LIB-CAT-12)."""

from __future__ import annotations

import datetime
from collections.abc import Callable, Container
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import InstrumentedAttribute

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.branches.service import require_active_branch
from lms.catalog.models import Author, Book, BookAuthor, Copy, Publisher
from lms.catalog.release import release_copy
from lms.catalog.schemas import (
    MIN_PUBLICATION_YEAR,
    AuthorOut,
    AvailabilityOut,
    BookOut,
    PublisherOut,
    optional_isoformat,
)
from lms.catalog.status import (
    AVAILABLE,
    DAMAGED,
    GONE_STATUSES,
    LOST,
    WITHDRAWABLE_STATUSES,
    WITHDRAWN,
    invalid_status,
    set_status,
)
from lms.core.errors import Conflict, NotFound, ValidationFailed, reference_not_found
from lms.core.money import format_amount
from lms.core.text import normalize
from lms.core.timeutil import format_datetime
from lms.courses.usage import book_has_items
from lms.donations.rules import keep_until
from lms.donations.usage import book_has_items as book_has_donation_items
from lms.ill.models import IllOutgoing
from lms.inventory.usage import require_not_in_count
from lms.preservation.usage import expected_back, require_no_open_job
from lms.suggestions import usage as suggestion_usage

# --- helpers ------------------------------------------------------------------------


def _not_found(message: str, resource: str, **identity: Any) -> NotFound:
    """The one factory of the module's ``NotFound`` errors."""
    return NotFound(message, details={"resource": resource, **identity})


def _resource_not_found(resource: str, resource_id: int) -> NotFound:
    return _not_found(f"{resource.capitalize()} {resource_id} does not exist", resource, id=resource_id)


def _name_fields(name: str) -> dict[str, str]:
    """``name`` together with its ordering and uniqueness key."""
    return {"name": name, "name_key": normalize(name)}


def _title_fields(title: str) -> dict[str, str]:
    """``title`` together with its ordering key."""
    return {"title": title, "title_key": normalize(title)}


def _assign(obj: object, values: dict[str, Any]) -> None:
    for attribute, value in values.items():
        setattr(obj, attribute, value)


def _exists_other(
    db: Session, column: InstrumentedAttribute[Any], value: Any, id_column: InstrumentedAttribute[int], own_id: int | None
) -> bool:
    """Whether a row with ``column == value`` exists whose id is not ``own_id`` (any row if ``own_id`` is ``None``)."""
    stmt = sa.select(id_column).where(column == value)
    if own_id is not None:
        stmt = stmt.where(id_column != own_id)
    return db.scalar(stmt) is not None


def _record_book(
    db: Session, now: datetime.datetime, actor: User, event: str, book_id: int, details: dict[str, Any]
) -> None:
    record(db, at=now, event=event, actor_user_id=actor.id, entity_type="book", entity_id=book_id, details=details)


def _record_copy(
    db: Session, now: datetime.datetime, actor: User, event: str, copy_id: int, details: dict[str, Any]
) -> None:
    record(db, at=now, event=event, actor_user_id=actor.id, entity_type="copy", entity_id=copy_id, details=details)


# --- authors and publishers ---------------------------------------------------


def get_author_or_404(db: Session, author_id: int) -> Author:
    author = db.get(Author, author_id)
    if author is None:
        raise _resource_not_found("author", author_id)
    return author


def get_publisher_or_404(db: Session, publisher_id: int) -> Publisher:
    publisher = db.get(Publisher, publisher_id)
    if publisher is None:
        raise _resource_not_found("publisher", publisher_id)
    return publisher


def create_author(db: Session, name: str) -> Author:
    author = Author(**_name_fields(name))
    db.add(author)
    db.flush()
    return author


def update_author(author: Author, name: str | None) -> Author:
    if name is not None:
        _assign(author, _name_fields(name))
    return author


def delete_author(db: Session, author: Author) -> None:
    if db.scalar(sa.select(BookAuthor.book_id).where(BookAuthor.author_id == author.id).limit(1)) is not None:
        raise Conflict("The author is used by a book", code="IN_USE", details={"id": author.id})
    db.delete(author)


def _check_unique_publisher(db: Session, name: str, *, own_id: int | None = None) -> None:
    if _exists_other(db, Publisher.name_key, normalize(name), Publisher.id, own_id):
        raise Conflict("A publisher with this name already exists", details={"field": "name"})


def create_publisher(db: Session, name: str) -> Publisher:
    _check_unique_publisher(db, name)
    publisher = Publisher(**_name_fields(name))
    db.add(publisher)
    db.flush()
    return publisher


def update_publisher(db: Session, publisher: Publisher, name: str | None) -> Publisher:
    if name is not None:
        _check_unique_publisher(db, name, own_id=publisher.id)
        _assign(publisher, _name_fields(name))
    return publisher


def delete_publisher(db: Session, publisher: Publisher) -> None:
    if db.scalar(sa.select(Book.id).where(Book.publisher_id == publisher.id).limit(1)) is not None:
        raise Conflict("The publisher is used by a book", code="IN_USE", details={"id": publisher.id})
    db.delete(publisher)


# --- books ------------------------------------------------------------------------


def get_book_or_404(db: Session, book_id: int) -> Book:
    book = db.get(Book, book_id)
    if book is None:
        raise _resource_not_found("book", book_id)
    return book


def check_publication_year(year: int, today: datetime.date) -> None:
    """Part of the request validation (422): 1450 to the current year of the clock."""
    if not MIN_PUBLICATION_YEAR <= year <= today.year:
        raise ValidationFailed.single(
            "publication_year", f"publication_year must be between {MIN_PUBLICATION_YEAR} and {today.year}"
        )


def book_author_ids(db: Session, book_id: int) -> list[int]:
    return list(
        db.scalars(sa.select(BookAuthor.author_id).where(BookAuthor.book_id == book_id).order_by(BookAuthor.position))
    )


def _require_authors(db: Session, author_ids: list[int]) -> None:
    for author_id in author_ids:
        if db.get(Author, author_id) is None:
            raise reference_not_found("author_ids", author_id)


def _require_publisher(db: Session, publisher_id: int) -> None:
    if db.get(Publisher, publisher_id) is None:
        raise reference_not_found("publisher_id", publisher_id)


def _check_unique_isbn(db: Session, isbn: str, *, own_id: int | None = None) -> None:
    if _exists_other(db, Book.isbn, isbn, Book.id, own_id):
        raise Conflict("A book with this ISBN already exists", details={"field": "isbn"})


def _set_authors(db: Session, book: Book, author_ids: list[int]) -> None:
    db.execute(sa.delete(BookAuthor).where(BookAuthor.book_id == book.id))
    db.add_all(BookAuthor(book_id=book.id, author_id=a, position=i) for i, a in enumerate(author_ids))
    db.flush()


def create_book(
    db: Session,
    now: datetime.datetime,
    actor: User,
    *,
    isbn: str,
    title: str,
    subtitle: str | None,
    author_ids: list[int],
    publisher_id: int,
    publication_year: int,
    language: str,
    classification: str,
) -> Book:
    """LIB-CAT-03."""
    _require_authors(db, author_ids)
    _require_publisher(db, publisher_id)
    _check_unique_isbn(db, isbn)
    book = Book(
        isbn=isbn,
        **_title_fields(title),
        subtitle=subtitle,
        publisher_id=publisher_id,
        publication_year=publication_year,
        language=language,
        classification=classification,
        created_at=now,
    )
    db.add(book)
    db.flush()
    _set_authors(db, book, author_ids)
    _record_book(
        db,
        now,
        actor,
        "book_created",
        book.id,
        {
            "isbn": isbn,
            "title": title,
            "subtitle": subtitle,
            "author_ids": author_ids,
            "publisher_id": publisher_id,
            "publication_year": publication_year,
            "language": language,
            "classification": classification,
        },
    )
    return book


def _validate_book_references(db: Session, book: Book, fields: dict[str, Any]) -> None:
    if "author_ids" in fields:
        _require_authors(db, fields["author_ids"])
    if "publisher_id" in fields:
        _require_publisher(db, fields["publisher_id"])
    if "isbn" in fields:
        _check_unique_isbn(db, fields["isbn"], own_id=book.id)


def _old_values(db: Session, book: Book, fields: dict[str, Any]) -> dict[str, Any]:
    """The current values of the fields in ``fields``, in the order of ``fields``."""
    old: dict[str, Any] = {}
    for name in fields:
        if name == "author_ids":
            old[name] = book_author_ids(db, book.id)
        else:
            old[name] = getattr(book, name)
    return old


def _apply_book_changes(db: Session, book: Book, fields: dict[str, Any], diff: dict[str, Any]) -> None:
    scalar_fields = {name: value for name, value in fields.items() if name != "author_ids"}
    _assign(book, scalar_fields)
    if "title" in scalar_fields:
        _assign(book, _title_fields(book.title))
    if "author_ids" in diff:
        _set_authors(db, book, fields["author_ids"])


def update_book(db: Session, now: datetime.datetime, actor: User, book: Book, fields: dict[str, Any]) -> Book:
    """LIB-CAT-05. ``fields`` holds only the fields present in the request."""
    _validate_book_references(db, book, fields)
    diff = changes(_old_values(db, book, fields), fields)
    _apply_book_changes(db, book, fields, diff)
    if diff:
        _record_book(db, now, actor, "book_updated", book.id, diff)
    return book


def _book_has_copies(db: Session, book_id: int) -> bool:
    return db.scalar(sa.select(Copy.id).where(Copy.book_id == book_id).limit(1)) is not None


def _book_has_ill_requests(db: Session, book_id: int) -> bool:
    return db.scalar(sa.select(IllOutgoing.id).where(IllOutgoing.book_id == book_id).limit(1)) is not None


# What stops a book from being deleted, in the order of the checks: (check, message, code).
_BOOK_DELETE_BLOCKERS: tuple[tuple[Callable[[Session, int], bool], str, str], ...] = (
    (_book_has_copies, "The book has copies", "BOOK_HAS_COPIES"),
    (_book_has_ill_requests, "The book has interlibrary requests", "IN_USE"),  # LIB-ILL-40
    (book_has_items, "The book is on a reading list", "IN_USE"),  # module 21
    (book_has_donation_items, "The book is part of a donation", "IN_USE"),  # LIB-DON-39
    # The module is looked up at call time, as the module itself is imported (not its names).
    (
        lambda db, book_id: suggestion_usage.book_in_use(db, book_id),
        "The book is used by a purchase suggestion",
        "IN_USE",
    ),  # LIB-SUG-39
)


def delete_book(db: Session, now: datetime.datetime, actor: User, book: Book) -> None:
    """LIB-CAT-06."""
    for is_blocked, message, code in _BOOK_DELETE_BLOCKERS:
        if is_blocked(db, book.id):
            raise Conflict(message, code=code, details={"id": book.id})
    details = {"isbn": book.isbn, "title": book.title}
    db.execute(sa.delete(BookAuthor).where(BookAuthor.book_id == book.id))
    db.delete(book)
    db.flush()
    _record_book(db, now, actor, "book_deleted", book.id, details)


def is_lendable(db: Session, book_id: int) -> bool:
    """LIB-CAT-12."""
    stmt = sa.select(Copy.id).where(Copy.book_id == book_id, Copy.status.not_in(GONE_STATUSES)).limit(1)
    return db.scalar(stmt) is not None


def _availability_counts(db: Session, book_id: int) -> list[tuple[int, int, int]]:
    """Step 1: per current branch, the number of available copies and of copies that are not gone."""
    rows = db.execute(
        sa.select(
            Copy.current_branch_id,
            sa.func.coalesce(sa.func.sum(sa.case((Copy.status == AVAILABLE, 1), else_=0)), 0),
            sa.func.coalesce(sa.func.sum(sa.case((Copy.status.in_(GONE_STATUSES), 0), else_=1)), 0),
        )
        .where(Copy.book_id == book_id, Copy.current_branch_id.is_not(None))
        .group_by(Copy.current_branch_id)
        .order_by(Copy.current_branch_id)
    )
    return [(branch_id, int(available_count), int(total)) for branch_id, available_count, total in rows.all()]


def _expected_back_text(db: Session, book_id: int, branch_id: int) -> str | None:
    """Step 2: when a copy of the book is expected back at the branch (LIB-PRE-33)."""
    return optional_isoformat(expected_back(db, book_id, branch_id))


def availability(db: Session, book_id: int) -> list[AvailabilityOut]:
    """Per current branch: copies ``available`` and copies not ``lost``, ``withdrawn`` or ``missing`` (section 8.1)."""
    return [
        AvailabilityOut(
            branch_id=branch_id,
            available=available_count,
            total=total,
            expected_back=_expected_back_text(db, book_id, branch_id),
        )
        for branch_id, available_count, total in _availability_counts(db, book_id)
    ]


def book_out(db: Session, book: Book) -> BookOut:
    author_rows = db.execute(
        sa.select(Author.id, Author.name)
        .join(BookAuthor, BookAuthor.author_id == Author.id)
        .where(BookAuthor.book_id == book.id)
        .order_by(BookAuthor.position)
    )
    publisher = db.get(Publisher, book.publisher_id)
    assert publisher is not None
    return BookOut(
        id=book.id,
        isbn=book.isbn,
        title=book.title,
        subtitle=book.subtitle,
        authors=[AuthorOut(id=i, name=n) for i, n in author_rows],
        publisher=PublisherOut(id=publisher.id, name=publisher.name),
        publication_year=book.publication_year,
        language=book.language,
        classification=book.classification,
        created_at=format_datetime(book.created_at),
        availability=availability(db, book.id),
        open_suggestions=suggestion_usage.book_open_count(db, book.id),
    )


# --- copies -----------------------------------------------------------------------


def get_copy_or_404(db: Session, copy_id: int) -> Copy:
    copy = db.get(Copy, copy_id)
    if copy is None:
        raise _resource_not_found("copy", copy_id)
    return copy


def get_copy_by_barcode_or_404(db: Session, barcode: str) -> Copy:
    copy = db.scalar(sa.select(Copy).where(Copy.barcode == barcode.upper()))
    if copy is None:
        raise _not_found(f"No copy has barcode {barcode}", "copy", barcode=barcode)
    return copy


def check_acquired_on(acquired_on: datetime.date, today: datetime.date) -> None:
    """Part of the request validation (422): not after today."""
    if acquired_on > today:
        raise ValidationFailed.single("acquired_on", "acquired_on must not be after today")


def add_copy(
    db: Session,
    now: datetime.datetime,
    actor: User,
    book: Book,
    *,
    barcode: str,
    home_branch_id: int,
    price: Decimal,
    acquired_on: datetime.date,
    shelf_location: str | None,
    holidays: Container[datetime.date],
    donation_id: int | None = None,
    release: bool = True,
) -> Copy:
    """LIB-CAT-07. Also used for received purchase-order lines (LIB-PUR-06) and donations (LIB-DON-19).
    ``release=False``: the caller releases the copy itself (LIB-SUG-30)."""
    require_active_branch(db, "home_branch_id", home_branch_id)
    if db.scalar(sa.select(Copy.id).where(Copy.barcode == barcode)) is not None:
        raise Conflict("A copy with this barcode already exists", details={"field": "barcode"})
    copy = Copy(
        book_id=book.id,
        barcode=barcode,
        home_branch_id=home_branch_id,
        current_branch_id=home_branch_id,
        price=price,
        status=AVAILABLE,
        acquired_on=acquired_on,
        shelf_location=shelf_location,
        donation_id=donation_id,
    )
    db.add(copy)
    db.flush()
    _record_copy(
        db,
        now,
        actor,
        "copy_added",
        copy.id,
        {
            "book_id": book.id,
            "barcode": barcode,
            "home_branch_id": home_branch_id,
            "price": format_amount(price),
            "acquired_on": acquired_on.isoformat(),
            "shelf_location": shelf_location,
        },
    )
    if release:
        release_copy(db, copy, now, holidays, actor.id)
    return copy


def update_copy(db: Session, now: datetime.datetime, actor: User, copy: Copy, fields: dict[str, Any]) -> Copy:
    """LIB-CAT-09. ``fields`` holds only the fields present in the request."""
    new_home = fields.get("home_branch_id")
    if new_home is not None and new_home != copy.home_branch_id:
        require_active_branch(db, "home_branch_id", new_home)
        if copy.status != AVAILABLE or copy.current_branch_id != copy.home_branch_id:
            raise invalid_status(copy, "change of home branch")

    old = {name: getattr(copy, name) for name in fields}
    diff = changes(old, fields)
    _assign(copy, fields)
    if "home_branch_id" in diff:
        copy.current_branch_id = copy.home_branch_id
    if diff:
        shown = {k: {f: (format_amount(v) if k == "price" else v) for f, v in d.items()} for k, d in diff.items()}
        _record_copy(db, now, actor, "copy_updated", copy.id, shown)
    return copy


def _require_keep_period_over(copy: Copy, now: datetime.datetime) -> None:
    """LIB-DON-25: a donated copy that is not lost stays for its keep period."""
    if copy.donation_id is None or copy.status == LOST:
        return
    until = keep_until(copy.acquired_on)
    if now.date() < until:
        raise Conflict(
            "A donated copy cannot be withdrawn during its keep period",
            code="DONATION_KEEP_PERIOD",
            details={"id": copy.id, "keep_until": until.isoformat()},
        )


def withdraw_copy(db: Session, now: datetime.datetime, actor: User, copy: Copy, reason: str) -> Copy:
    """LIB-CAT-10."""
    require_no_open_job(db, copy.id)  # LIB-PRE-28: before the status check
    require_not_in_count(db, copy.id)  # LIB-INV-13
    if copy.status not in WITHDRAWABLE_STATUSES:
        raise invalid_status(copy, "withdrawal")
    _require_keep_period_over(copy, now)
    set_status(copy, WITHDRAWN)
    copy.withdrawn_reason = reason
    copy.missing_since = None
    _record_copy(db, now, actor, "copy_withdrawn", copy.id, {"reason": reason})
    return copy


def repair_copy(
    db: Session, now: datetime.datetime, actor: User, copy: Copy, holidays: Container[datetime.date]
) -> Copy:
    """LIB-CAT-11."""
    require_no_open_job(db, copy.id)  # LIB-PRE-28: before the status check
    if copy.status != DAMAGED:
        raise invalid_status(copy, "repair")
    _record_copy(db, now, actor, "copy_repaired", copy.id, {})
    release_copy(db, copy, now, holidays, actor.id)
    return copy
