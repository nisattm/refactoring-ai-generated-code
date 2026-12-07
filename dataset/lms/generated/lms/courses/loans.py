"""Reserve loans (LIB-CRS-24 to LIB-CRS-33)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.branches.models import Branch
from lms.catalog.models import Copy
from lms.catalog.status import set_status
from lms.core.errors import NotFound, reference_not_found
from lms.core.money import format_amount
from lms.core.timeutil import format_datetime
from lms.courses import accrual
from lms.courses.common import audit, error, get_or_404, require_course_running, require_loan_open
from lms.courses.models import LOAN_LOST, LOAN_OPEN, LOAN_RETURNED, Course, ReadingListItem, ReserveLoan
from lms.courses.queries import free_reserve_copy_conditions, is_enrolled, loan_labels, open_loan_of_copy
from lms.courses.reserve import refresh_item_status
from lms.courses.rules import (
    DEBT_BLOCK,
    RESERVE_LOAN_LIMITS,
    due_at_for,
    late_fee_amount,
    late_minutes_between,
)
from lms.courses.schemas import ReserveLoanOut, reserve_loan_out
from lms.equipment.rules import desk_open
from lms.fines import service as fines
from lms.fines.models import Fee
from lms.loans.models import Loan
from lms.members.models import Member
from lms.staff.schedule import BranchSchedule, load_schedule


def get_loan_or_404(db: Session, loan_id: int) -> ReserveLoan:
    return get_or_404(db, ReserveLoan, loan_id, "Reserve loan", "reserve_loan")


def to_out(db: Session, loan: ReserveLoan, now: datetime.datetime) -> ReserveLoanOut:
    title, code = loan_labels(db, loan)
    return reserve_loan_out(
        loan,
        book_title=title,
        course_code=code,
        is_overdue=accrual.is_overdue(loan, now),
        accrued_late_fee=accrual.accrued_late_fee(loan, now),
    )


# --- LIB-CRS-24 ---------------------------------------------------------------------------------


def _find_copy(db: Session, copy_id: int | None, barcode: str | None) -> Copy:
    if copy_id is not None:
        copy = db.get(Copy, copy_id)
        if copy is None:
            raise reference_not_found("copy_id", copy_id)
        return copy
    assert barcode is not None
    copy = db.scalar(sa.select(Copy).where(Copy.barcode == barcode.upper()))
    if copy is None:
        raise NotFound(f"No copy has barcode {barcode}", details={"field": "barcode", "value": barcode})
    return copy


def _has_overdue_book_loan(db: Session, member_id: int, today: datetime.date) -> bool:
    stmt = sa.select(Loan.id).where(
        Loan.member_id == member_id,
        Loan.status == "open",
        Loan.due_date < today,
    )
    return db.scalar(stmt.limit(1)) is not None


def _check_copy_and_course(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], copy: Copy
) -> tuple[Course, ReadingListItem, BranchSchedule]:
    """The copy is on reserve, its course is running and the reserve desk is open."""
    if copy.status != "on_reserve":
        raise error("COPY_NOT_ON_RESERVE", f"The copy has status {copy.status}", status=copy.status)
    course = db.get(Course, copy.reserve_course_id)
    item = db.get(ReadingListItem, copy.reserve_item_id)
    assert course is not None and item is not None
    require_course_running(course, now.date())
    schedule = load_schedule(db, course.branch_id)
    if not desk_open(now, holidays, schedule):
        raise error("RESERVE_DESK_CLOSED", "The reserve desk is closed", branch_id=course.branch_id)
    return course, item, schedule


def _check_member(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], member: Member, course: Course
) -> None:
    """The member may borrow from the course: active, valid, enrolled or teaching, no overdue loan, no debt."""
    today = now.date()
    if member.status == "passive":
        raise error("MEMBER_PASSIVE", "The member is passive")
    if today > member.valid_until:
        raise error("MEMBERSHIP_EXPIRED", "The membership has expired")
    if member.id != course.instructor_id and not is_enrolled(db, course.id, member.id):
        raise error("NOT_ENROLLED", "The member is not enrolled in the course and does not teach it")
    if _has_overdue_book_loan(db, member.id, today) or accrual.count_overdue(db, member.id, now) > 0:
        raise error("MEMBER_HAS_OVERDUE", "The member has an overdue loan")
    debt = fines.outstanding_fees(db, member.id) + fines.accrued_late_fees(db, member.id, now, holidays)
    if debt >= DEBT_BLOCK:
        raise error("MEMBER_BLOCKED_BY_DEBT", "The member's debt is too high", total_debt=format_amount(debt))


def _check_limits(db: Session, member: Member, item: ReadingListItem, copy: Copy) -> None:
    """The member has no loan of the item yet, is below the loan limit, and the copy is not on loan."""
    same_item = sa.select(ReserveLoan.id).where(
        ReserveLoan.member_id == member.id, ReserveLoan.item_id == item.id, ReserveLoan.status == LOAN_OPEN
    )
    if db.scalar(same_item.limit(1)) is not None:
        raise error("ALREADY_BORROWED", "The member already borrows a copy of this item", item_id=item.id)
    limit = RESERVE_LOAN_LIMITS[member.membership_type]
    if accrual.count_open(db, member.id) >= limit:
        raise error("RESERVE_LOAN_LIMIT_REACHED", "The reserve loan limit is reached", limit=limit)
    current = open_loan_of_copy(db, copy.id)
    if current is not None:
        raise error("COPY_ON_RESERVE_LOAN", "The copy is on a reserve loan", due_at=format_datetime(current.due_at))


def lend(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    *,
    member_id: int,
    copy_id: int | None,
    barcode: str | None,
) -> ReserveLoan:
    member = db.get(Member, member_id)
    if member is None:
        raise reference_not_found("member_id", member_id)
    copy = _find_copy(db, copy_id, barcode)

    course, item, schedule = _check_copy_and_course(db, now, holidays, copy)
    _check_member(db, now, holidays, member, course)
    _check_limits(db, member, item, copy)

    loan = ReserveLoan(
        copy_id=copy.id,
        item_id=item.id,
        course_id=course.id,
        member_id=member.id,
        lent_at=now,
        due_at=due_at_for(now, item.loan_period, schedule, holidays),
        loan_period=item.loan_period,
        renewed=False,
        status=LOAN_OPEN,
        created_by=actor.id,
    )
    db.add(loan)
    db.flush()
    audit(
        db,
        now,
        actor.id,
        "reserve_loan_created",
        "reserve_loan",
        loan.id,
        {
            "member_id": member.id,
            "copy_id": copy.id,
            "item_id": item.id,
            "course_id": course.id,
            "due_at": format_datetime(loan.due_at),
        },
    )
    return loan


# --- LIB-CRS-27 ---------------------------------------------------------------------------------


def renew(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date], loan: ReserveLoan
) -> ReserveLoan:
    require_loan_open(loan)
    if loan.renewed:
        raise error("RENEWAL_LIMIT_REACHED", "The reserve loan was renewed already")
    if accrual.is_overdue(loan, now):
        raise error("LOAN_OVERDUE", "The reserve loan is overdue", due_at=format_datetime(loan.due_at))
    course = db.get(Course, loan.course_id)
    assert course is not None
    require_course_running(course, now.date())
    other = db.scalar(
        sa.select(Copy.id)
        .where(*free_reserve_copy_conditions(loan.item_id), Copy.id != loan.copy_id)
        .limit(1)
    )
    if other is None:
        raise error("RESERVE_IN_DEMAND", "No other copy of the item is free", item_id=loan.item_id)
    old_due = loan.due_at
    loan.due_at = due_at_for(now, loan.loan_period, load_schedule(db, course.branch_id), holidays)
    loan.renewed = True
    audit(
        db,
        now,
        actor.id,
        "reserve_loan_renewed",
        "reserve_loan",
        loan.id,
        {
            "member_id": loan.member_id,
            "due_at": {"old": format_datetime(old_due), "new": format_datetime(loan.due_at)},
        },
    )
    return loan


# --- LIB-CRS-28, LIB-CRS-29 ---------------------------------------------------------------------


def _charge(
    db: Session, now: datetime.datetime, actor: User, loan: ReserveLoan, kind: str, amount: Decimal
) -> Fee:
    """Create a fee of the loan's member for the reserve loan."""
    return fines.create_fee(
        db,
        now,
        actor,
        member_id=loan.member_id,
        loan_id=None,
        kind=kind,
        amount=amount,
        reserve_loan_id=loan.id,
    )


def _late_fee(db: Session, now: datetime.datetime, actor: User, loan: ReserveLoan) -> None:
    amount = late_fee_amount(loan.loan_period, loan.late_minutes or 0)
    if amount > 0:
        loan.fee_id = _charge(db, now, actor, loan, "reserve_late_fee", amount).id


def return_loan(
    db: Session, now: datetime.datetime, actor: User, loan: ReserveLoan, branch_id: int
) -> ReserveLoan:
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise reference_not_found("branch_id", branch_id)
    require_loan_open(loan)
    course = db.get(Course, loan.course_id)
    assert course is not None
    if branch_id != course.branch_id:
        raise error(
            "RESERVE_RETURN_WRONG_BRANCH",
            "The copy belongs to the reserve desk of another branch",
            branch_id=course.branch_id,
        )
    loan.status = LOAN_RETURNED
    loan.returned_at = now
    loan.late_minutes = late_minutes_between(loan.due_at, now)
    audit(
        db,
        now,
        actor.id,
        "reserve_loan_returned",
        "reserve_loan",
        loan.id,
        {"member_id": loan.member_id, "copy_id": loan.copy_id, "late_minutes": loan.late_minutes},
    )
    _late_fee(db, now, actor, loan)
    return loan


# --- LIB-CRS-31 ---------------------------------------------------------------------------------


def _retire_copy(db: Session, copy: Copy) -> None:
    """The copy is lost: it has no branch and is no longer on reserve."""
    set_status(copy, "lost")
    copy.current_branch_id = None
    copy.reserve_item_id = None
    copy.reserve_course_id = None


def report_lost(db: Session, now: datetime.datetime, actor: User, loan: ReserveLoan) -> ReserveLoan:
    require_loan_open(loan)
    copy = db.get(Copy, loan.copy_id)
    assert copy is not None
    loan.status = LOAN_LOST
    loan.late_minutes = late_minutes_between(loan.due_at, now)
    item = db.get(ReadingListItem, loan.item_id)
    _retire_copy(db, copy)
    db.flush()
    if item is not None:
        refresh_item_status(db, item)
    audit(
        db,
        now,
        actor.id,
        "reserve_loan_lost",
        "reserve_loan",
        loan.id,
        {"member_id": loan.member_id, "copy_id": loan.copy_id, "late_minutes": loan.late_minutes},
    )
    _late_fee(db, now, actor, loan)
    _charge(db, now, actor, loan, "reserve_lost", copy.price)
    return loan


# --- LIB-CRS-32 ---------------------------------------------------------------------------------


def loan_list_stmt(
    now: datetime.datetime,
    *,
    course_id: int | None = None,
    member_id: int | None = None,
    status: str | None = None,
    overdue: bool | None = None,
) -> sa.Select[tuple[ReserveLoan]]:
    conditions: list[sa.ColumnElement[bool]] = []
    if course_id is not None:
        conditions.append(ReserveLoan.course_id == course_id)
    if member_id is not None:
        conditions.append(ReserveLoan.member_id == member_id)
    if status is not None:
        conditions.append(ReserveLoan.status == status)
    if overdue is not None:
        is_overdue = accrual.overdue_clause(now)
        conditions.append(is_overdue if overdue else sa.not_(is_overdue))
    return sa.select(ReserveLoan).where(*conditions).order_by(ReserveLoan.id.desc())
