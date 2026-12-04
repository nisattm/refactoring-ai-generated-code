"""Incoming requests (LIB-ILL-05 to LIB-ILL-23)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.branches.models import Branch
from lms.branches.service import require_active_branch
from lms.catalog.models import Book, Copy
from lms.core.errors import Conflict, ValidationFailed
from lms.core.money import ZERO, format_amount
from lms.fines import service as fines
from lms.fines.schemas import BLOCKING_DEBT
from lms.ill import partners
from lms.ill.accrual import accrued_late_fee, late_fee_on, outgoing_overdue_clause, overdue_clause
from lms.ill.common import (
    apply_equal_filters,
    apply_overdue_filter,
    count_rows,
    get_or_404,
    get_reference,
    invalid_status,
    record_event,
    require_status,
)
from lms.ill.models import OPEN_STATUSES, IllOutgoing, IllRequest, IllRequestAction
from lms.ill.rules import (
    ACTION_REJECTED,
    ACTION_SENT,
    CANCELLABLE_STATUSES,
    CANCELLED,
    CLOSABLE_STATUSES,
    CANCEL_MEMBER_DEACTIVATED,
    CLOSED,
    LOST,
    MAX_TRIED_PARTNERS,
    MIN_PERIOD_DAYS,
    NOTIFIED_CANCEL_REASONS,
    ON_LOAN,
    RECEIPT_OPEN_STATUSES,
    RECEIVED,
    REJECTED,
    RENEWAL_APPROVED,
    RENEWAL_NONE,
    RENEWAL_REFUSED,
    RENEWAL_REQUESTED,
    RETURNED,
    SENT,
    UNCOLLECTED,
    iso_or_none,
    member_due_on,
    open_limit,
)
from lms.loans.models import Loan
from lms.members.models import Member
from lms.notifications.service import notify_ill

# Kinds of the fees an incoming request can cause.
FEE_REQUEST = "ill_request_fee"
FEE_LATE = "ill_late_fee"
FEE_LOST = "ill_lost"


def get_request_or_404(db: Session, request_id: int) -> IllRequest:
    return get_or_404(db, IllRequest, request_id, resource="ill_request", label="Interlibrary request")


def _event(
    db: Session, now: datetime.datetime, actor: User, event: str, request: IllRequest, **details: object
) -> None:
    record_event(db, now, actor.id, "ill_request", request, event, **details)


def _charge(
    db: Session, now: datetime.datetime, actor: User, request: IllRequest, kind: str, amount: Decimal
) -> None:
    """Create the fee of ``kind`` for the member of the request."""
    fines.create_fee(
        db, now, actor, member_id=request.member_id, loan_id=None, kind=kind, amount=amount, ill_request_id=request.id
    )


# --- member checks ----------------------------------------------------------------


def _total_debt(db: Session, member: Member, now: datetime.datetime, holidays: Container[datetime.date]) -> Decimal:
    return fines.outstanding_fees(db, member.id) + fines.accrued_late_fees(db, member.id, now, holidays)


def _require_active_member(member: Member, now: datetime.datetime) -> None:
    """LIB-ILL-06 checks (1) and (2)."""
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    if now.date() > member.valid_until:
        raise Conflict("The membership has expired", code="MEMBERSHIP_EXPIRED")


def _require_no_blocking_debt(
    db: Session, member: Member, now: datetime.datetime, holidays: Container[datetime.date]
) -> None:
    """LIB-ILL-06 check (4)."""
    debt = _total_debt(db, member, now, holidays)
    if debt >= BLOCKING_DEBT:
        raise Conflict(
            "The member's debt is too high", code="MEMBER_BLOCKED_BY_DEBT", details={"total_debt": format_amount(debt)}
        )


def _require_nothing_overdue(db: Session, member: Member, today: datetime.date) -> None:
    """LIB-ILL-06 check (5): no overdue loan and no overdue incoming request."""
    overdue_loan = db.scalar(
        sa.select(Loan.id).where(Loan.member_id == member.id, Loan.status == "open", Loan.due_date < today).limit(1)
    )
    overdue_request = db.scalar(
        sa.select(IllRequest.id).where(IllRequest.member_id == member.id, overdue_clause(today)).limit(1)
    )
    if overdue_loan is not None or overdue_request is not None:
        raise Conflict("The member has an overdue loan", code="MEMBER_HAS_OVERDUE")


# --- creation ---------------------------------------------------------------------


def _require_may_request(
    db: Session, member: Member, now: datetime.datetime, holidays: Container[datetime.date]
) -> None:
    """LIB-ILL-06 checks (1) to (5), in this order."""
    _require_active_member(member, now)
    if member.membership_type == "guest":
        raise Conflict("Guests cannot make interlibrary requests", code="ILL_NOT_ALLOWED_FOR_TYPE")
    _require_no_blocking_debt(db, member, now, holidays)
    _require_nothing_overdue(db, member, now.date())


def _require_below_open_limit(db: Session, member: Member) -> None:
    limit = open_limit(member.membership_type)
    if count_rows(db, IllRequest, IllRequest.member_id == member.id, IllRequest.status.in_(OPEN_STATUSES)) >= limit:
        raise Conflict("The limit of open requests is reached", code="ILL_LIMIT_REACHED", details={"limit": limit})


def _available_book_id(db: Session, isbn: str) -> int | None:
    """The first book with this ISBN that has an available copy."""
    return db.scalar(
        sa.select(Book.id)
        .where(Book.isbn == isbn, Book.id.in_(sa.select(Copy.book_id).where(Copy.status == "available")))
        .order_by(Book.id)
        .limit(1)
    )


def _require_not_available_or_duplicate(db: Session, member: Member, isbn: str | None) -> None:
    if isbn is None:
        return
    local = _available_book_id(db, isbn)
    if local is not None:
        raise Conflict("The book is available locally", code="AVAILABLE_LOCALLY", details={"book_id": local})
    duplicate = db.scalar(
        sa.select(IllRequest.id)
        .where(IllRequest.member_id == member.id, IllRequest.isbn == isbn, IllRequest.status.in_(OPEN_STATUSES))
        .limit(1)
    )
    if duplicate is not None:
        raise Conflict(
            "The member has an open request for this ISBN", code="DUPLICATE_ILL_REQUEST", details={"id": duplicate}
        )


def create_request(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    member: Member,
    *,
    title: str,
    author: str,
    isbn: str | None,
) -> IllRequest:
    """LIB-ILL-05, LIB-ILL-06."""
    _require_may_request(db, member, now, holidays)
    _require_below_open_limit(db, member)
    _require_not_available_or_duplicate(db, member, isbn)
    request = IllRequest(member_id=member.id, title=title, author=author, isbn=isbn, created_at=now)
    db.add(request)
    db.flush()
    _event(db, now, actor, "ill_request_created", request, title=title, author=author, isbn=isbn)
    return request


# --- staff steps ------------------------------------------------------------------


def _action(db: Session, request: IllRequest, partner_id: int | None, action: str, today: datetime.date) -> None:
    """Record a send or reject action for the activity report; a sent request always has a partner."""
    db.add(IllRequestAction(request_id=request.id, partner_id=partner_id, action=action, on_date=today))
    db.flush()


def send(db: Session, now: datetime.datetime, actor: User, request: IllRequest, partner_id: int) -> IllRequest:
    """LIB-ILL-07."""
    partner = partners.require_partner(db, partner_id)
    if not request.can_send():
        raise invalid_status(request)
    partners.require_active(partner)
    tried = list(request.tried_partner_ids or [])
    if partner.id in tried:
        raise Conflict(
            "The request was already sent to this partner", code="PARTNER_ALREADY_TRIED", details={"id": partner.id}
        )
    if len(tried) >= MAX_TRIED_PARTNERS:
        raise Conflict(
            "The request was already sent to three partners",
            code="ILL_TRY_LIMIT_REACHED",
            details={"limit": MAX_TRIED_PARTNERS},
        )
    request.status = SENT
    request.partner_id = partner.id
    request.tried_partner_ids = [*tried, partner.id]
    request.stored_request_fee = partner.request_fee
    request.stored_daily_late_fee = partner.daily_late_fee
    _action(db, request, partner.id, ACTION_SENT, now.date())
    _event(db, now, actor, "ill_request_sent", request, partner_id=partner.id)
    return request


def reject(db: Session, now: datetime.datetime, actor: User, request: IllRequest, reason: str) -> IllRequest:
    """LIB-ILL-08."""
    require_status(request, SENT)
    request.status = REJECTED
    request.reject_reason = reason
    _action(db, request, request.partner_id, ACTION_REJECTED, now.date())
    _event(db, now, actor, "ill_request_rejected", request, partner_id=request.partner_id, reason=reason)
    notify_ill(
        db, now, request.member_id, "ill_request_rejected",
        f'Your interlibrary request for "{request.title}" was rejected by the partner library: {reason}.',
        ill_request_id=request.id,
    )
    return request


def cancel(
    db: Session, now: datetime.datetime, actor: User, request: IllRequest, *, reason: str
) -> IllRequest:
    """LIB-ILL-09. ``reason`` is ``member_request``, ``staff_request`` or ``member_deactivated``."""
    if not request.can_cancel():
        raise invalid_status(request)
    request.status = CANCELLED
    request.cancel_reason = reason
    request.closed_on = now.date()
    _event(db, now, actor, "ill_request_cancelled", request, reason=reason)
    if reason in NOTIFIED_CANCEL_REASONS:
        notify_ill(
            db, now, request.member_id, "ill_request_cancelled",
            f'Your interlibrary request for "{request.title}" was cancelled ({reason}).',
            ill_request_id=request.id,
        )
    return request


def _check_receivable(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    request: IllRequest,
    partner_due_on: datetime.date,
    pickup_branch_id: int,
) -> tuple[Branch, datetime.date]:
    """The checks of LIB-ILL-10 and LIB-ILL-11, in order: branch exists, status, branch active, period.

    Returns the pickup branch and the member's due date.
    """
    get_reference(db, Branch, "pickup_branch_id", pickup_branch_id)
    require_status(request, SENT)
    branch = require_active_branch(db, "pickup_branch_id", pickup_branch_id)
    due_on = member_due_on(partner_due_on, holidays)
    if due_on < now.date() + datetime.timedelta(days=MIN_PERIOD_DAYS):
        raise Conflict(
            "The loan period is too short", code="ILL_PERIOD_TOO_SHORT", details={"due_on": due_on.isoformat()}
        )
    return branch, due_on


def _arrival_message(request: IllRequest, branch: Branch) -> str:
    return (
        f'Your interlibrary request "{request.title}" has arrived. Collect it at {branch.name} '
        f"until {iso_or_none(request.collect_until)}."
    )


def receive(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    request: IllRequest,
    *,
    partner_due_on: datetime.date,
    replacement_cost: Decimal,
    pickup_branch_id: int,
) -> IllRequest:
    """LIB-ILL-10, LIB-ILL-11."""
    branch, due_on = _check_receivable(db, now, holidays, request, partner_due_on, pickup_branch_id)
    request.mark_received(
        now.date(),
        partner_due_on=partner_due_on,
        due_on=due_on,
        replacement_cost=replacement_cost,
        pickup_branch_id=pickup_branch_id,
    )
    _event(
        db, now, actor, "ill_request_received", request,
        pickup_branch_id=pickup_branch_id,
        partner_due_on=partner_due_on.isoformat(),
        due_on=due_on.isoformat(),
        replacement_cost=format_amount(replacement_cost),
    )
    notify_ill(
        db, now, request.member_id, "ill_request_received", _arrival_message(request, branch),
        ill_request_id=request.id,
    )
    return request


def collect(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date], request: IllRequest
) -> IllRequest:
    """LIB-ILL-13, LIB-ILL-14."""
    require_status(request, RECEIVED)
    today = now.date()
    if request.collect_until is not None and today > request.collect_until:
        raise Conflict(
            "The collection period is over",
            code="ILL_COLLECT_PERIOD_OVER",
            details={"collect_until": request.collect_until.isoformat()},
        )
    member = get_or_404(db, Member, request.member_id, resource="member", label="Member")
    _require_active_member(member, now)
    _require_no_blocking_debt(db, member, now, holidays)
    _require_nothing_overdue(db, member, today)
    request.status = ON_LOAN
    request.collected_on = today
    _event(db, now, actor, "ill_request_collected", request, due_on=iso_or_none(request.due_on))
    fee = request.stored_request_fee or ZERO
    if fee > ZERO:
        _charge(db, now, actor, request, FEE_REQUEST, fee)
    return request


def renewal_request(db: Session, now: datetime.datetime, actor: User, request: IllRequest) -> IllRequest:
    """LIB-ILL-15."""
    require_status(request, ON_LOAN)
    if request.is_overdue_on(now.date()):
        raise Conflict("The request is overdue", code="ILL_OVERDUE", details={"due_on": iso_or_none(request.due_on)})
    if request.renewal != RENEWAL_NONE:
        raise Conflict(
            "A renewal was already requested",
            code="ILL_RENEWAL_ALREADY_REQUESTED",
            details={"renewal": request.renewal},
        )
    request.renewal = RENEWAL_REQUESTED
    _event(db, now, actor, "ill_renewal_requested", request)
    return request


def _approve_renewal(
    request: IllRequest, partner_due_on: datetime.date | None, holidays: Container[datetime.date]
) -> str:
    """Take over the partner's new due date; returns the notification message."""
    if partner_due_on is None:
        raise ValidationFailed.single("partner_due_on", "partner_due_on is required when the renewal is approved")
    if request.partner_due_on is not None and partner_due_on <= request.partner_due_on:
        raise ValidationFailed.single("partner_due_on", "partner_due_on must be later than the current one")
    request.renewal = RENEWAL_APPROVED
    request.partner_due_on = partner_due_on
    request.due_on = member_due_on(partner_due_on, holidays)
    return (
        f'The renewal of your interlibrary loan "{request.title}" was approved. '
        f"The new due date is {request.due_on.isoformat()}."
    )


def _refuse_renewal(request: IllRequest) -> str:
    """Returns the notification message."""
    request.renewal = RENEWAL_REFUSED
    return f'The renewal of your interlibrary loan "{request.title}" was refused.'


def renewal_answer(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    request: IllRequest,
    *,
    approved: bool,
    partner_due_on: datetime.date | None,
) -> IllRequest:
    """LIB-ILL-16."""
    if request.renewal != RENEWAL_REQUESTED:
        raise Conflict(
            "No renewal was requested", code="ILL_NO_RENEWAL_REQUESTED", details={"renewal": request.renewal}
        )
    message = _approve_renewal(request, partner_due_on, holidays) if approved else _refuse_renewal(request)
    _event(
        db, now, actor, "ill_renewal_answered", request,
        approved=approved,
        partner_due_on=iso_or_none(request.partner_due_on),
        due_on=iso_or_none(request.due_on),
    )
    notify_ill(db, now, request.member_id, "ill_renewal_answered", message, ill_request_id=request.id)
    return request


def return_request(
    db: Session, now: datetime.datetime, actor: User, request: IllRequest, branch_id: int
) -> IllRequest:
    """LIB-ILL-17, LIB-ILL-18."""
    get_reference(db, Branch, "branch_id", branch_id)
    require_status(request, ON_LOAN)
    require_active_branch(db, "branch_id", branch_id)
    today = now.date()
    request.status = RETURNED
    request.returned_on = today
    late_fee = late_fee_on(request, today)
    _event(
        db, now, actor, "ill_request_returned", request,
        branch_id=branch_id, late_fee=format_amount(late_fee),
    )
    if late_fee > ZERO:
        _charge(db, now, actor, request, FEE_LATE, late_fee)
    return request


def close(db: Session, now: datetime.datetime, actor: User, request: IllRequest) -> IllRequest:
    """LIB-ILL-20."""
    require_status(request, *CLOSABLE_STATUSES)
    request.status = CLOSED
    request.closed_on = now.date()
    _event(db, now, actor, "ill_request_closed", request)
    return request


def report_lost(db: Session, now: datetime.datetime, actor: User, request: IllRequest) -> IllRequest:
    """LIB-ILL-21."""
    require_status(request, ON_LOAN)
    today = now.date()
    replacement_cost = request.replacement_cost or ZERO
    late_fee = accrued_late_fee(request, today)
    request.status = LOST
    request.closed_on = today
    _event(
        db, now, actor, "ill_request_lost", request,
        replacement_cost=format_amount(replacement_cost), late_fee=format_amount(late_fee),
    )
    if late_fee > ZERO:
        _charge(db, now, actor, request, FEE_LATE, late_fee)
    _charge(db, now, actor, request, FEE_LOST, replacement_cost)
    return request


def mark_uncollected(db: Session, now: datetime.datetime, actor: User) -> int:
    """Requests that were not collected in time go back to the partner; returns how many there are."""
    stale = db.scalars(
        sa.select(IllRequest)
        .where(IllRequest.status == RECEIVED, IllRequest.collect_until < now.date())
        .order_by(IllRequest.id)
    ).all()
    for request in stale:
        request.status = UNCOLLECTED
        collect_until = iso_or_none(request.collect_until)
        _event(db, now, actor, "ill_request_uncollected", request, collect_until=collect_until)
        notify_ill(
            db, now, request.member_id, "ill_request_uncollected",
            f'Your interlibrary request "{request.title}" was not collected by '
            f"{collect_until} and goes back to the partner library.",
            ill_request_id=request.id,
        )
    return len(stale)


def count_overdue_outgoing(db: Session, today: datetime.date) -> int:
    return count_rows(db, IllOutgoing, outgoing_overdue_clause(today))


def process(db: Session, now: datetime.datetime, actor: User) -> tuple[int, int]:
    """LIB-ILL-22: mark uncollected requests; returns the count and the number of overdue outgoing requests."""
    uncollected = mark_uncollected(db, now, actor)
    return uncollected, count_overdue_outgoing(db, now.date())


# --- effects on member deactivation (LIB-ILL-32) ----------------------------------


def has_open_receipt(db: Session, member_id: int) -> bool:
    stmt = sa.select(IllRequest.id).where(
        IllRequest.member_id == member_id, IllRequest.status.in_(RECEIPT_OPEN_STATUSES)
    )
    return db.scalar(stmt.limit(1)) is not None


def cancel_for_deactivation(db: Session, now: datetime.datetime, actor: User, member_id: int) -> None:
    stmt = (
        sa.select(IllRequest)
        .where(IllRequest.member_id == member_id, IllRequest.status.in_(CANCELLABLE_STATUSES))
        .order_by(IllRequest.id)
    )
    for request in db.scalars(stmt).all():
        cancel(db, now, actor, request, reason=CANCEL_MEMBER_DEACTIVATED)


# --- queries ----------------------------------------------------------------------


def request_list_stmt(
    today: datetime.date,
    *,
    member_id: int | None = None,
    status: str | None = None,
    partner_id: int | None = None,
    overdue: bool | None = None,
) -> sa.Select[tuple[IllRequest]]:
    """LIB-ILL-23."""
    stmt = sa.select(IllRequest).order_by(IllRequest.created_at, IllRequest.id)
    stmt = apply_equal_filters(
        stmt,
        (IllRequest.member_id, member_id),
        (IllRequest.status, status),
        (IllRequest.partner_id, partner_id),
    )
    return apply_overdue_filter(stmt, overdue_clause(today), overdue)
