"""Writing a validated import document to the database (LIB-IO-01, LIB-IO-05)."""

from __future__ import annotations

import datetime
from collections.abc import Container

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.exchange_schemas import LISTS, LoanRecord
from lms.audit.import_validation import Parsed
from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Author, Book, BookAuthor, Copy, Publisher
from lms.core.calendar import working_days_between
from lms.core.text import normalize
from lms.loans.models import Loan
from lms.members.models import Member
from lms.members.types import MEMBERSHIP_TYPES

# LIB-IO-05: not a valid ``scrypt$salt$hash`` value, so no password ever matches.
UNUSABLE_PASSWORD_HASH = "!"


def database_is_empty(db: Session) -> bool:
    return all(db.scalar(sa.select(model.id).limit(1)) is None for model in (Branch, Book, Member))


def existing_email_keys(db: Session) -> set[str]:
    return set(db.scalars(sa.select(User.email_key)))


def first_admin_id(db: Session) -> int | None:
    return db.scalar(sa.select(User.id).where(User.role == "admin").order_by(User.id).limit(1))


def _write_catalog(db: Session, now: datetime.datetime, parsed: Parsed) -> None:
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


def _write_members(db: Session, now: datetime.datetime, parsed: Parsed) -> None:
    """Every member gets a login-less user account (LIB-IO-05)."""
    users: dict[int, User] = {
        r.id: User(
            email=r.email,
            email_key=normalize(r.email),
            full_name=r.full_name,
            role="member",
            password_hash=UNUSABLE_PASSWORD_HASH,
            is_active=True,
            failed_login_count=0,
            created_at=now,
        )
        for r in parsed["members"]
    }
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
            university_id_key=normalize(r.university_id) if r.university_id is not None else None,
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


def _late_days(loan: LoanRecord, today: datetime.date, holidays: Container[datetime.date]) -> int | None:
    if loan.status == "returned":
        assert loan.returned_on is not None
        return working_days_between(loan.due_date, loan.returned_on, holidays)
    if loan.status == "lost":
        return working_days_between(loan.due_date, today, holidays)
    return None


def _write_loans(
    db: Session, now: datetime.datetime, created_by: int, holidays: Container[datetime.date], parsed: Parsed
) -> None:
    types = {r.id: MEMBERSHIP_TYPES[r.membership_type] for r in parsed["members"]}
    today = now.date()
    db.add_all(
        Loan(
            id=r.id,
            copy_id=r.copy_id,
            member_id=r.member_id,
            branch_id=r.branch_id,
            loan_date=r.loan_date,
            due_date=r.due_date,
            loan_period_days=types[r.member_id].loan_period_days,
            max_renewals=types[r.member_id].max_renewals,
            daily_fee=types[r.member_id].daily_fee,
            renewal_count=r.renewal_count,
            status=r.status,
            returned_on=r.returned_on,
            return_branch_id=r.return_branch_id,
            condition_on_return="good" if r.status == "returned" else None,
            late_days=_late_days(r, today, holidays),
            created_by=created_by,
        )
        for r in parsed["loans"]
    )
    db.flush()


def write_dataset(
    db: Session, now: datetime.datetime, created_by: int, holidays: Container[datetime.date], parsed: Parsed
) -> dict[str, int]:
    """Insert all records with their given ids; returns the counts per list."""
    _write_catalog(db, now, parsed)
    _write_members(db, now, parsed)
    _write_loans(db, now, created_by, holidays, parsed)
    return {name: len(parsed[name]) for name in LISTS}
