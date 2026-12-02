"""Business logic of module 5: loans and returns (LIB-LOAN-01 to LIB-LOAN-14)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import record
from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Copy
from lms.catalog.release import release_copy
from lms.catalog.status import set_status
from lms.core.calendar import next_working_day
from lms.core.errors import Conflict, NotFound, ValidationFailed, reference_not_found
from lms.core.money import format_amount
from lms.fines.service import (
    LOST_PROCESSING_FEE,
    accrued_late_fee,
    create_fee,
    late_days_between,
    late_fee_amount,
)
from lms.loans.models import Loan
from lms.members import service as members
from lms.members.models import Member
from lms.members.types import MEMBERSHIP_TYPES
from lms.notifications.service import notify_loan
from lms.reservations import service as reservations

# --- loaders -------------------------------------------------------------------


def get_loan_or_404(db: Session, loan_id: int) -> Loan:
    """The only way to resolve a loan id."""
    loan = db.get(Loan, loan_id)
    if loan is None:
        raise NotFound(f"Loan {loan_id} does not exist", details={"resource": "loan", "id": loan_id})
    return loan


def _copy_of(db: Session, loan: Loan) -> Copy:
    """The copy of a loan (guaranteed by the foreign key)."""
    copy = db.get(Copy, loan.copy_id)
    if copy is None:
        raise LookupError(f"Loan {loan.id} refers to the missing copy {loan.copy_id}")
    return copy


def _member_of(db: Session, loan: Loan) -> Member:
    """The member of a loan (guaranteed by the foreign key)."""
    member = db.get(Member, loan.member_id)
    if member is None:
        raise LookupError(f"Loan {loan.id} refers to the missing member {loan.member_id}")
    return member


def _copy_by_id(db: Session, copy_id: int) -> Copy:
    copy = db.get(Copy, copy_id)
    if copy is None:
        raise reference_not_found("copy_id", copy_id)
    return copy


def _copy_by_barcode(db: Session, barcode: str) -> Copy:
    copy = db.scalar(sa.select(Copy).where(Copy.barcode == barcode.upper()))
    if copy is None:
        raise NotFound(f"No copy has barcode {barcode}", details={"field": "barcode", "value": barcode})
    return copy


def _find_copy(db: Session, copy_id: int | None, barcode: str | None) -> Copy:
    if copy_id is not None:
        return _copy_by_id(db, copy_id)
    if barcode is None:
        raise ValidationFailed.single("copy_id", "exactly one of copy_id and barcode is required")
    return _copy_by_barcode(db, barcode)


def _load_borrower_and_copy(
    db: Session, member_id: int, copy_id: int | None, barcode: str | None
) -> tuple[Member, Copy]:
    member = db.get(Member, member_id)
    if member is None:
        raise reference_not_found("member_id", member_id)
    return member, _find_copy(db, copy_id, barcode)


# --- shared rules and helpers --------------------------------------------------


def due_date_after(start: datetime.date, loan_period_days: int, holidays: Container[datetime.date]) -> datetime.date:
    """LIB-LOAN-03, LIB-LOAN-08: the next working day on or after ``start`` + the loan period."""
    return next_working_day(start + datetime.timedelta(days=loan_period_days), holidays)


def is_overdue(loan: Loan, today: datetime.date) -> bool:
    """LIB-LOAN-02: an open loan is overdue when ``today`` is after its due date."""
    return loan.status == "open" and today > loan.due_date


def overdue_clause(today: datetime.date) -> sa.ColumnElement[bool]:
    """SQL form of :func:`is_overdue`; both must express the same rule."""
    return sa.and_(Loan.status == "open", Loan.due_date < today)


def current_late_fee(loan: Loan, today: datetime.date, holidays: Container[datetime.date]) -> Decimal:
    """The late fee of a loan: accrued so far if open, the settled amount otherwise."""
    if loan.status == "open":
        return accrued_late_fee(loan, today, holidays)
    return late_fee_amount(loan.late_days or 0, loan.daily_fee)


def _require_open(loan: Loan) -> None:
    if loan.status != "open":
        raise Conflict("The loan is not open", code="LOAN_NOT_OPEN", details={"status": loan.status})


def _charge_late_fee(db: Session, now: datetime.datetime, actor: User, loan: Loan) -> None:
    """Create the late fee of a loan that was closed with late days."""
    if loan.late_days is not None and loan.late_days > 0:
        create_fee(
            db, now, actor, member_id=loan.member_id, loan_id=loan.id, kind="late_fee",
            amount=late_fee_amount(loan.late_days, loan.daily_fee),
        )


def _record_loan_event(
    db: Session, now: datetime.datetime, actor: User, event: str, loan: Loan, details: dict[str, object]
) -> None:
    record(
        db,
        at=now,
        event=event,
        actor_user_id=actor.id,
        entity_type="loan",
        entity_id=loan.id,
        details=details,
    )


# --- lending -------------------------------------------------------------------


def _ensure_member_may_borrow(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], member: Member
) -> None:
    """LIB-LOAN-05 steps 1 to 5, reported as the first blocker."""
    today = now.date()
    activity = members.member_activity(db, member, today, holidays)
    reasons = members.borrowing_blockers(member, activity, today)
    if reasons:
        details: dict[str, object] = {}
        if reasons[0] == "MEMBER_BLOCKED_BY_DEBT":
            details["total_debt"] = format_amount(activity.outstanding_fees + activity.accrued_late_fees)
        raise Conflict(f"The member cannot borrow: {reasons[0]}", code=reasons[0], details=details)


def _ensure_copy_lendable(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    member: Member,
    copy: Copy,
) -> None:
    reservations.expire_stale_hold(db, now, copy, holidays, actor.id)  # LIB-RES-11
    if copy.status == "on_hold":
        if not reservations.hold_belongs_to_member(db, now, copy, member):
            raise Conflict("The copy is held for a reservation", code="COPY_ON_HOLD", details={"status": copy.status})
    elif copy.status != "available":
        raise Conflict(
            f"The copy has status {copy.status}", code="COPY_NOT_AVAILABLE", details={"status": copy.status}
        )


def _open_loan(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    member: Member,
    copy: Copy,
) -> Loan:
    """Create the loan, fulfil the reservation, mark the copy as lent, audit and notify."""
    assert copy.current_branch_id is not None
    today = now.date()
    terms = MEMBERSHIP_TYPES[member.membership_type]
    loan = Loan(
        copy_id=copy.id,
        member_id=member.id,
        branch_id=copy.current_branch_id,
        loan_date=today,
        due_date=due_date_after(today, terms.loan_period_days, holidays),
        loan_period_days=terms.loan_period_days,
        max_renewals=terms.max_renewals,
        daily_fee=terms.daily_fee,
        renewal_count=0,
        status="open",
        created_by=actor.id,
    )
    db.add(loan)
    reservations.fulfil_for_loan(db, now, member, copy, holidays, actor.id)
    set_status(copy, "on_loan")
    db.flush()
    _record_loan_event(
        db,
        now,
        actor,
        "loan_created",
        loan,
        {
            "member_id": member.id,
            "copy_id": copy.id,
            "book_id": copy.book_id,
            "branch_id": loan.branch_id,
            "due_date": loan.due_date.isoformat(),
        },
    )
    notify_loan(db, now, "loan_created", loan)
    return loan


def lend(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    *,
    member_id: int,
    copy_id: int | None,
    barcode: str | None,
) -> Loan:
    """LIB-LOAN-01, LIB-LOAN-03 to LIB-LOAN-06."""
    member, copy = _load_borrower_and_copy(db, member_id, copy_id, barcode)
    _ensure_member_may_borrow(db, now, holidays, member)
    _ensure_copy_lendable(db, now, actor, holidays, member, copy)
    return _open_loan(db, now, actor, holidays, member, copy)


# --- renewal -------------------------------------------------------------------


def _check_renewable(db: Session, loan: Loan, member: Member, copy: Copy, today: datetime.date) -> None:
    """LIB-LOAN-07: the renewal rules, in order.

    The passive and expired membership checks deliberately do not reuse
    ``members.borrowing_blockers``: that function evaluates the lending rules
    (it needs the member activity and also reports overdue loans, debt and the
    loan limit), whereas a renewal must report only these two member rules, in
    the position between the loan state and the loan's own overdue check.
    """
    _require_open(loan)
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    if today > member.valid_until:
        raise Conflict("The membership has expired", code="MEMBERSHIP_EXPIRED")
    if today > loan.due_date:
        raise Conflict("The loan is overdue", code="LOAN_OVERDUE", details={"due_date": loan.due_date.isoformat()})
    if loan.renewal_count >= loan.max_renewals:
        raise Conflict(
            "The renewal limit is reached", code="RENEWAL_LIMIT_REACHED", details={"max_renewals": loan.max_renewals}
        )
    if reservations.book_has_active_reservation(db, copy.book_id):
        raise Conflict("The book is reserved", code="BOOK_RESERVED", details={"book_id": copy.book_id})


def renew(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date], loan: Loan
) -> Loan:
    """LIB-LOAN-07, LIB-LOAN-08."""
    today = now.date()
    member = _member_of(db, loan)
    copy = _copy_of(db, loan)
    _check_renewable(db, loan, member, copy, today)

    old_due = loan.due_date
    loan.due_date = due_date_after(today, loan.loan_period_days, holidays)
    loan.renewal_count += 1
    _record_loan_event(
        db,
        now,
        actor,
        "loan_renewed",
        loan,
        {
            "member_id": loan.member_id,
            "copy_id": loan.copy_id,
            "due_date": {"old": old_due.isoformat(), "new": loan.due_date.isoformat()},
            "renewal_count": loan.renewal_count,
        },
    )
    notify_loan(db, now, "loan_renewed", loan)
    return loan


# --- return and loss -----------------------------------------------------------


def _check_return_allowed(
    db: Session, loan: Loan, branch_id: int, condition: str, damage_fee: Decimal | None
) -> Copy:
    """LIB-LOAN-09 to LIB-LOAN-11: branch, loan state and damage fee; returns the copy of the loan."""
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise reference_not_found("branch_id", branch_id)
    _require_open(loan)
    if not branch.is_active:
        raise Conflict(
            f"Branch {branch.code} is inactive", code="BRANCH_INACTIVE", details={"field": "branch_id", "id": branch_id}
        )
    copy = _copy_of(db, loan)
    if damage_fee is not None and damage_fee > copy.price:
        raise Conflict(
            "The damage fee exceeds the price of the copy",
            code="DAMAGE_FEE_EXCEEDS_PRICE",
            details={"price": format_amount(copy.price)},
        )
    if condition == "damaged" and damage_fee is None:
        raise ValidationFailed.single(
            "damage_fee", "damage_fee greater than 0.00 is required when the condition is damaged"
        )
    return copy


def _close_loan(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    loan: Loan,
    branch_id: int,
    condition: str,
    damage_fee: Decimal | None,
) -> None:
    """Mark the loan as returned, audit and notify."""
    today = now.date()
    loan.status = "returned"
    loan.returned_on = today
    loan.return_branch_id = branch_id
    loan.condition_on_return = condition
    loan.late_days = late_days_between(loan.due_date, today, holidays)
    _record_loan_event(
        db,
        now,
        actor,
        "loan_returned",
        loan,
        {
            "member_id": loan.member_id,
            "copy_id": loan.copy_id,
            "branch_id": branch_id,
            "condition": condition,
            "late_days": loan.late_days,
            "damage_fee": format_amount(damage_fee) if damage_fee is not None else None,
        },
    )
    notify_loan(db, now, "loan_returned", loan)


def _charge_return_fees(
    db: Session, now: datetime.datetime, actor: User, loan: Loan, condition: str, damage_fee: Decimal | None
) -> None:
    _charge_late_fee(db, now, actor, loan)
    if condition == "damaged" and damage_fee is not None:
        create_fee(db, now, actor, member_id=loan.member_id, loan_id=loan.id, kind="damage_fee", amount=damage_fee)


def _settle_copy(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    copy: Copy,
    branch_id: int,
    condition: str,
) -> None:
    """The copy is now at the return branch: damaged, or released to the next reservation or to available."""
    copy.current_branch_id = branch_id
    if condition == "damaged":
        set_status(copy, "damaged")
    else:
        release_copy(db, copy, now, holidays, actor.id)


def return_loan(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    loan: Loan,
    *,
    branch_id: int,
    condition: str,
    damage_fee: Decimal | None,
) -> Loan:
    """LIB-LOAN-09 to LIB-LOAN-12."""
    copy = _check_return_allowed(db, loan, branch_id, condition, damage_fee)
    _close_loan(db, now, actor, holidays, loan, branch_id, condition, damage_fee)
    _charge_return_fees(db, now, actor, loan, condition, damage_fee)
    _settle_copy(db, now, actor, holidays, copy, branch_id, condition)
    return loan


def report_lost(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date], loan: Loan
) -> Loan:
    """LIB-LOAN-13, LIB-FEE-04."""
    _require_open(loan)
    copy = _copy_of(db, loan)
    today = now.date()
    loan.status = "lost"
    loan.late_days = late_days_between(loan.due_date, today, holidays)
    set_status(copy, "lost")
    copy.current_branch_id = None
    _record_loan_event(
        db,
        now,
        actor,
        "loan_lost",
        loan,
        {"member_id": loan.member_id, "copy_id": loan.copy_id, "late_days": loan.late_days},
    )
    notify_loan(db, now, "loan_lost", loan)
    _charge_late_fee(db, now, actor, loan)
    create_fee(db, now, actor, member_id=loan.member_id, loan_id=loan.id, kind="lost_book", amount=copy.price)
    create_fee(
        db, now, actor, member_id=loan.member_id, loan_id=loan.id, kind="lost_processing", amount=LOST_PROCESSING_FEE
    )
    return loan


# --- queries -------------------------------------------------------------------


def loan_list_stmt(
    today: datetime.date,
    *,
    member_id: int | None = None,
    copy_id: int | None = None,
    book_id: int | None = None,
    branch_id: int | None = None,
    status: str | None = None,
    overdue: bool | None = None,
    due_before: datetime.date | None = None,
) -> sa.Select[tuple[Loan]]:
    """LIB-LOAN-14: filtered loans, newest first."""
    stmt = sa.select(Loan).order_by(Loan.id.desc())
    if member_id is not None:
        stmt = stmt.where(Loan.member_id == member_id)
    if copy_id is not None:
        stmt = stmt.where(Loan.copy_id == copy_id)
    if book_id is not None:
        stmt = stmt.where(Loan.copy_id.in_(sa.select(Copy.id).where(Copy.book_id == book_id)))
    if branch_id is not None:
        stmt = stmt.where(Loan.branch_id == branch_id)
    if status is not None:
        stmt = stmt.where(Loan.status == status)
    if overdue is not None:
        clause = overdue_clause(today)
        stmt = stmt.where(clause if overdue else sa.not_(clause))
    if due_before is not None:
        stmt = stmt.where(Loan.due_date <= due_before)
    return stmt
