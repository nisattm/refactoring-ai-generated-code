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
from lms.core.errors import Conflict, ValidationFailed
from lms.core.money import format_amount
from lms.ill import partners
from lms.ill.accrual import outgoing_overdue_clause
from lms.ill.common import (
    apply_equal_filters,
    apply_overdue_filter,
    get_or_404,
    get_reference,
    record_event,
    require_status,
)
from lms.ill.models import IllOutgoing, IllPartner
from lms.ill.rules import DECLINED, LOST, OUTGOING_DAYS, REQUESTED, RETURNED, SHIPPED
from lms.ill.schemas import OutgoingOut, outgoing_out


def get_outgoing_or_404(db: Session, outgoing_id: int) -> IllOutgoing:
    return get_or_404(db, IllOutgoing, outgoing_id, resource="ill_outgoing", label="Outgoing request")


def _event(
    db: Session, now: datetime.datetime, actor: User, event: str, outgoing: IllOutgoing, **details: object
) -> None:
    record_event(db, now, actor.id, "ill_outgoing", outgoing, event, **details)


def _shipped_copy(db: Session, outgoing: IllOutgoing) -> Copy:
    """The copy of a shipped request; a shipped request always has one."""
    copy = db.get(Copy, outgoing.copy_id) if outgoing.copy_id is not None else None
    if copy is None:
        raise RuntimeError(f"Shipped outgoing request {outgoing.id} has no copy")
    return copy


def create_outgoing(db: Session, now: datetime.datetime, actor: User, *, partner_id: int, book_id: int) -> IllOutgoing:
    """LIB-ILL-24, LIB-ILL-27."""
    partner = partners.require_partner(db, partner_id)
    get_reference(db, Book, "book_id", book_id)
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
    _event(db, now, actor, "ill_outgoing_created", outgoing)
    return outgoing


def _require_no_overdue(db: Session, partner: IllPartner, today: datetime.date) -> None:
    """The partner has no shipped request past its due date (LIB-ILL-25)."""
    overdue_id = db.scalar(
        sa.select(IllOutgoing.id).where(IllOutgoing.partner_id == partner.id, outgoing_overdue_clause(today)).limit(1)
    )
    if overdue_id is not None:
        raise Conflict(
            "The partner has an overdue outgoing request", code="PARTNER_HAS_OVERDUE", details={"id": overdue_id}
        )


def _require_shippable_copy(copy: Copy, outgoing: IllOutgoing) -> None:
    """The copy is a copy of the requested book and is available (LIB-ILL-25)."""
    if copy.book_id != outgoing.book_id:
        raise ValidationFailed.single("copy_id", "the copy is not a copy of the requested book")
    if copy.status != "available":
        raise invalid_status(copy, "shipping to a partner")


def ship(db: Session, now: datetime.datetime, actor: User, outgoing: IllOutgoing, copy_id: int) -> IllOutgoing:
    """LIB-ILL-25."""
    copy = get_reference(db, Copy, "copy_id", copy_id)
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
        db, now, actor, "ill_outgoing_shipped", outgoing,
        copy_id=copy.id, shipped_on=today.isoformat(), due_on=outgoing.due_on.isoformat(),
    )
    return outgoing


def decline(db: Session, now: datetime.datetime, actor: User, outgoing: IllOutgoing) -> IllOutgoing:
    """LIB-ILL-26."""
    require_status(outgoing, REQUESTED)
    outgoing.status = DECLINED
    _event(db, now, actor, "ill_outgoing_declined", outgoing)
    return outgoing


def returned(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    outgoing: IllOutgoing,
    branch_id: int,
) -> IllOutgoing:
    """LIB-ILL-28."""
    get_reference(db, Branch, "branch_id", branch_id)
    require_status(outgoing, SHIPPED)
    require_active_branch(db, "branch_id", branch_id)
    copy = _shipped_copy(db, outgoing)
    outgoing.status = RETURNED
    outgoing.returned_on = now.date()
    set_status(copy, "available")
    copy.current_branch_id = branch_id
    _event(db, now, actor, "ill_outgoing_returned", outgoing, copy_id=copy.id, branch_id=branch_id)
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
    _event(db, now, actor, "ill_outgoing_lost", outgoing, copy_id=copy.id, amount_due=format_amount(copy.price))
    return outgoing


# --- queries ----------------------------------------------------------------------


def to_out(db: Session, outgoing: IllOutgoing, today: datetime.date) -> OutgoingOut:
    """One query per row for the book title and the copy barcode (the list endpoint calls this per row)."""
    stmt = (
        sa.select(Book.title, Copy.barcode)
        .select_from(Book)
        .outerjoin(Copy, Copy.id == outgoing.copy_id)
        .where(Book.id == outgoing.book_id)
    )
    row = db.execute(stmt).first()
    title, barcode = (row.title, row.barcode) if row is not None else ("", None)
    return outgoing_out(outgoing, today, title or "", barcode)


def outgoing_list_stmt(
    today: datetime.date, *, status: str | None = None, partner_id: int | None = None, overdue: bool | None = None
) -> sa.Select[tuple[IllOutgoing]]:
    """LIB-ILL-30."""
    stmt = sa.select(IllOutgoing).order_by(IllOutgoing.created_at, IllOutgoing.id)
    stmt = apply_equal_filters(stmt, (IllOutgoing.status, status), (IllOutgoing.partner_id, partner_id))
    return apply_overdue_filter(stmt, outgoing_overdue_clause(today), overdue)
