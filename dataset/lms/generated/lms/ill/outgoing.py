"""Outgoing requests (LIB-ILL-24 to LIB-ILL-30)."""

from __future__ import annotations

import datetime
from collections.abc import Container

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.branches.models import Branch
from lms.branches.service import require_active_branch
from lms.catalog.models import Book, Copy
from lms.catalog.release import release_copy
from lms.catalog.status import invalid_status, set_status
from lms.core.errors import Conflict, ValidationFailed, reference_not_found
from lms.core.money import format_amount
from lms.ill import partners
from lms.ill.accrual import outgoing_overdue_clause
from lms.ill.common import apply_filters, not_found, record_event, require_present, require_status
from lms.ill.models import IllOutgoing, IllPartner
from lms.ill.rules import DECLINED, LOST, OUTGOING_DAYS, REQUESTED, RETURNED, SHIPPED
from lms.ill.schemas import OutgoingOut, outgoing_out


def get_outgoing_or_404(db: Session, outgoing_id: int) -> IllOutgoing:
    outgoing = db.get(IllOutgoing, outgoing_id)
    if outgoing is None:
        raise not_found("ill_outgoing", "Outgoing request", outgoing_id)
    return outgoing


def _event(
    db: Session, now: datetime.datetime, actor_id: int | None, event: str, outgoing: IllOutgoing, **details: object
) -> None:
    record_event(db, now, actor_id, "ill_outgoing", outgoing, event, **details)


def _require_book(db: Session, book_id: int) -> None:
    if db.get(Book, book_id) is None:
        raise reference_not_found("book_id", book_id)


def create_outgoing(db: Session, now: datetime.datetime, actor: User, *, partner_id: int, book_id: int) -> IllOutgoing:
    """LIB-ILL-24, LIB-ILL-27."""
    partner = partners.require_partner(db, partner_id)
    _require_book(db, book_id)
    partners.require_active(partner)
    if partners.open_outgoing_count(db, partner.id) >= partner.max_outgoing:
        raise Conflict(
            "The partner has reached the limit of open outgoing requests",
            code="PARTNER_LIMIT_REACHED",
            details={"limit": partner.max_outgoing},
        )
    outgoing = IllOutgoing(partner_id=partner.id, book_id=book_id, created_at=now)
    db.add(outgoing)
    db.flush()
    _event(db, now, actor.id, "ill_outgoing_created", outgoing)
    return outgoing


def _require_no_overdue(db: Session, partner: IllPartner, today: datetime.date) -> None:
    """The partner has no shipped outgoing request that is past its due date."""
    overdue_id = db.scalar(
        sa.select(IllOutgoing.id)
        .where(IllOutgoing.partner_id == partner.id, outgoing_overdue_clause(today))
        .limit(1)
    )
    if overdue_id is not None:
        raise Conflict(
            "The partner has an overdue outgoing request", code="PARTNER_HAS_OVERDUE", details={"id": overdue_id}
        )


def _require_shippable_copy(copy: Copy, outgoing: IllOutgoing) -> None:
    """The copy belongs to the requested book and is available."""
    if copy.book_id != outgoing.book_id:
        raise ValidationFailed.single("copy_id", "the copy is not a copy of the requested book")
    if copy.status != "available":
        raise invalid_status(copy, "shipping to a partner")


def ship(db: Session, now: datetime.datetime, actor: User, outgoing: IllOutgoing, copy_id: int) -> IllOutgoing:
    """LIB-ILL-25."""
    copy = db.get(Copy, copy_id)
    if copy is None:
        raise reference_not_found("copy_id", copy_id)
    require_status(outgoing, REQUESTED)
    partner = partners.get_partner_or_404(db, outgoing.partner_id)
    partners.require_active(partner)
    today = now.date()
    _require_no_overdue(db, partner, today)
    _require_shippable_copy(copy, outgoing)
    set_status(copy, "at_partner")
    outgoing.status = SHIPPED
    outgoing.copy_id = copy.id
    outgoing.shipped_on = today
    outgoing.due_on = today + datetime.timedelta(days=OUTGOING_DAYS)
    _event(
        db, now, actor.id, "ill_outgoing_shipped", outgoing,
        copy_id=copy.id, shipped_on=today.isoformat(), due_on=outgoing.due_on.isoformat(),
    )
    return outgoing


def decline(db: Session, now: datetime.datetime, actor: User, outgoing: IllOutgoing) -> IllOutgoing:
    """LIB-ILL-26."""
    require_status(outgoing, REQUESTED)
    outgoing.status = DECLINED
    _event(db, now, actor.id, "ill_outgoing_declined", outgoing)
    return outgoing


def _shipped_copy(db: Session, outgoing: IllOutgoing) -> Copy:
    """The copy of a shipped outgoing request."""
    copy_id = require_present(outgoing.copy_id, f"copy of shipped outgoing request {outgoing.id}")
    return require_present(db.get(Copy, copy_id), f"copy {copy_id} of outgoing request {outgoing.id}")


def returned(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    outgoing: IllOutgoing,
    branch_id: int,
) -> IllOutgoing:
    """LIB-ILL-28."""
    if db.get(Branch, branch_id) is None:
        raise reference_not_found("branch_id", branch_id)
    require_status(outgoing, SHIPPED)
    require_active_branch(db, "branch_id", branch_id)
    copy = _shipped_copy(db, outgoing)
    outgoing.status = RETURNED
    outgoing.returned_on = now.date()
    set_status(copy, "available")
    copy.current_branch_id = branch_id
    _event(db, now, actor.id, "ill_outgoing_returned", outgoing, copy_id=copy.id, branch_id=branch_id)
    release_copy(db, copy, now, holidays, actor.id)
    return outgoing


def report_lost(db: Session, now: datetime.datetime, actor: User, outgoing: IllOutgoing) -> IllOutgoing:
    """LIB-ILL-29."""
    require_status(outgoing, SHIPPED)
    copy = _shipped_copy(db, outgoing)
    outgoing.status = LOST
    outgoing.amount_due = copy.price
    outgoing.lost_on = now.date()
    set_status(copy, "lost")
    copy.current_branch_id = None
    _event(
        db, now, actor.id, "ill_outgoing_lost", outgoing, copy_id=copy.id, amount_due=format_amount(copy.price)
    )
    return outgoing


# --- queries ----------------------------------------------------------------------


def to_out(db: Session, outgoing: IllOutgoing, today: datetime.date) -> OutgoingOut:
    """One query per row: the book title joined with the barcode of the shipped copy, if any."""
    row = db.execute(
        sa.select(Book.title, Copy.barcode)
        .select_from(Book)
        .outerjoin(Copy, Copy.id == outgoing.copy_id)
        .where(Book.id == outgoing.book_id)
    ).first()
    title, barcode = (row.title or "", row.barcode) if row is not None else ("", None)
    return outgoing_out(outgoing, today, title, barcode)


def outgoing_list_stmt(
    today: datetime.date, *, status: str | None = None, partner_id: int | None = None, overdue: bool | None = None
) -> sa.Select[tuple[IllOutgoing]]:
    """LIB-ILL-30."""
    stmt = sa.select(IllOutgoing).order_by(IllOutgoing.created_at, IllOutgoing.id)
    return apply_filters(
        stmt,
        [(IllOutgoing.status, status), (IllOutgoing.partner_id, partner_id)],
        outgoing_overdue_clause(today),
        overdue,
    )
