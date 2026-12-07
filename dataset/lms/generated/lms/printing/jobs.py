"""Print jobs: send, cancel, release, fail, expire (LIB-PRT-07 to LIB-PRT-26, LIB-PRT-31, LIB-PRT-40)."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.access.cards import get_card_or_404
from lms.access.gate import branch_open_now
from lms.access.usage import open_visit_of_member
from lms.auth.models import User
from lms.core.errors import Conflict
from lms.core.money import ZERO, format_amount
from lms.fines.models import Fee
from lms.fines.service import accrued_late_fees, create_fee, outstanding_fees
from lms.members.models import Member
from lms.notifications.service import notify_printing
from lms.printing import common, quota
from lms.printing.models import (
    FEE_KIND_PRINTING,
    FEE_OPEN,
    FEE_WAIVED,
    JOB_EXPIRED,
    JOB_FAILED,
    JOB_PRINTED,
    JOB_QUEUED,
    Printer,
    PrintJob,
    PrintJobPackUse,
    PrintPack,
)
from lms.printing.rules import (
    DAILY_PAGE_LIMIT,
    DEBT_BLOCK,
    FAIL_WINDOW,
    FAILED_WAIVE_REASON,
    QUEUE_EXPIRY,
    QUEUE_LIMIT,
    sheets_of,
)
from lms.printing.schemas import ProcessOut, RefusedOut, ReleaseByCardOut
from lms.printing.usage import cancel_job

FEE_RESULT_NONE = "none"
FEE_RESULT_WAIVED = "waived"
FEE_RESULT_KEPT = "kept"

_FAIL_WINDOW_HOURS = int(FAIL_WINDOW.total_seconds() // 3600)
_QUEUE_EXPIRY_HOURS = int(QUEUE_EXPIRY.total_seconds() // 3600)
FAIL_WINDOW_CLOSED = f"The {_FAIL_WINDOW_HOURS} hours for reporting a failed print have passed"


def get_job_or_404(db: Session, job_id: int) -> PrintJob:
    return common.get_or_404(db, PrintJob, job_id, "Print job", "print_job")


def job_amount(db: Session, job: PrintJob) -> Decimal:
    """``amount`` of LIB-PRT-11: the amount of the job's fee, or ``0.00``."""
    if job.fee_id is None:
        return ZERO
    fee = db.get(Fee, job.fee_id)
    return fee.amount if fee is not None else ZERO


def job_list_stmt(
    *,
    member_id: int | None = None,
    status: str | None = None,
    printer_id: int | None = None,
    branch_id: int | None = None,
    first: datetime.date | None = None,
    last: datetime.date | None = None,
) -> sa.Select[tuple[PrintJob]]:
    """LIB-PRT-11: newest first; ``first`` and ``last`` are inclusive local dates of ``submitted_at``."""
    conditions: list[sa.ColumnElement[bool]] = []
    if member_id is not None:
        conditions.append(PrintJob.member_id == member_id)
    if status is not None:
        conditions.append(PrintJob.status == status)
    if printer_id is not None:
        conditions.append(PrintJob.printer_id == printer_id)
    if branch_id is not None:
        conditions.append(PrintJob.printer_id.in_(sa.select(Printer.id).where(Printer.branch_id == branch_id)))
    if first is not None:
        conditions.append(PrintJob.submitted_at >= quota.day_bounds(first)[0])
    if last is not None and last < datetime.date.max:
        conditions.append(PrintJob.submitted_at < quota.day_bounds(last)[1])
    return sa.select(PrintJob).order_by(PrintJob.submitted_at.desc(), PrintJob.id.desc()).where(*conditions)


# --- send and cancel -----------------------------------------------------------------------


def _check_may_send(
    db: Session,
    today: datetime.date,
    member: Member,
    printer: Printer,
    pages: int,
    copies: int,
    color: bool,
    duplex: bool,
) -> None:
    """The checks of LIB-PRT-07 and LIB-PRT-08, in their order."""
    common.require_member_may_print(member, today)
    common.require_printer_available(printer)
    if color and not printer.color:
        raise Conflict("The printer cannot print in color", code="PRINTER_NO_COLOR")
    if duplex and not printer.duplex:
        raise Conflict("The printer cannot print on both sides", code="PRINTER_NO_DUPLEX")
    if quota.queued_count(db, member.id) >= QUEUE_LIMIT:
        raise Conflict(
            "The member already has the most queued jobs allowed",
            code="PRINT_QUEUE_FULL",
            details={"limit": QUEUE_LIMIT},
        )
    start, end = quota.day_bounds(today)
    used = quota.pages_printed(db, member.id, start, end) + quota.queued_pages(db, member.id)
    if used + pages * copies > DAILY_PAGE_LIMIT:
        raise Conflict(
            "The daily page limit would be exceeded",
            code="DAILY_PAGE_LIMIT",
            details={"remaining": max(0, DAILY_PAGE_LIMIT - used)},
        )


def send_job(
    db: Session,
    now: datetime.datetime,
    actor: User,
    member: Member,
    printer: Printer,
    *,
    title: str,
    pages: int,
    copies: int,
    color: bool,
    duplex: bool,
) -> PrintJob:
    """LIB-PRT-07 to LIB-PRT-10."""
    _check_may_send(db, now.date(), member, printer, pages, copies, color, duplex)
    job = PrintJob(
        member_id=member.id,
        printer_id=printer.id,
        title=title,
        pages=pages,
        copies=copies,
        color=color,
        duplex=duplex,
        status=JOB_QUEUED,
        submitted_at=now,
        sheets=sheets_of(pages, copies, duplex),
    )
    db.add(job)
    db.flush()
    common.audit(
        db,
        now,
        actor.id,
        "print_job_submitted",
        "print_job",
        job.id,
        {
            "member_id": member.id,
            "printer_id": printer.id,
            "title": title,
            "pages": pages,
            "copies": copies,
            "color": color,
            "duplex": duplex,
            "sheets": job.sheets,
        },
    )
    return job


def cancel(db: Session, now: datetime.datetime, actor: User, job: PrintJob) -> PrintJob:
    """LIB-PRT-12."""
    common.require_queued(job)
    cancel_job(db, now, actor.id, job, None)
    return job


# --- release -------------------------------------------------------------------------------


def _check_releasable(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    job: PrintJob,
    member: Member,
    printer: Printer,
    check_inside: bool,
) -> None:
    """The checks of LIB-PRT-13 to LIB-PRT-16 that come after the state of the job, in their order."""
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    common.require_printer_available(printer)
    if not branch_open_now(db, now, holidays, printer.branch_id):
        raise Conflict("The branch is not open now", code="BRANCH_NOT_OPEN", details={"branch_id": printer.branch_id})
    if check_inside:
        visit = open_visit_of_member(db, member.id)
        if visit is None or visit.branch_id != printer.branch_id:
            raise Conflict(
                "The member is not inside the branch of the printer",
                code="NOT_IN_BRANCH",
                details={"branch_id": printer.branch_id},
            )
    if job.sheets > printer.paper_left:
        raise Conflict("The printer is out of paper", code="OUT_OF_PAPER", details={"paper_left": printer.paper_left})


def _check_debt(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    member: Member,
    payment: quota.Payment,
) -> None:
    """LIB-PRT-18: a job paid entirely from free pages or packs is printed with any debt."""
    if payment.amount > ZERO:
        debt = outstanding_fees(db, member.id) + accrued_late_fees(db, member.id, now, holidays)
        if debt + payment.amount >= DEBT_BLOCK:
            raise Conflict(
                "The member's debt would reach the limit",
                code="MEMBER_BLOCKED_BY_DEBT",
                details={"amount": format_amount(payment.amount)},
            )


def _take_pack_pages(db: Session, job: PrintJob, payment: quota.Payment) -> None:
    """Take the pages of the payment from their packs and remember them for a failed print."""
    for pack_id, pages in payment.packs:
        pack = db.get(PrintPack, pack_id)
        assert pack is not None
        pack.pages_left -= pages
        db.add(PrintJobPackUse(job_id=job.id, pack_id=pack_id, pages=pages))


def _charge_fee(
    db: Session, now: datetime.datetime, actor: User, member: Member, job: PrintJob, payment: quota.Payment
) -> None:
    """Create the printing fee when the job has charged pages."""
    if payment.charged_pages > 0:
        fee = create_fee(
            db,
            now,
            actor,
            member_id=member.id,
            loan_id=None,
            kind=FEE_KIND_PRINTING,
            amount=payment.amount,
            print_job_id=job.id,
        )
        job.fee_id = fee.id


def release_job(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    job: PrintJob,
    *,
    check_inside: bool,
) -> PrintJob:
    """LIB-PRT-13 to LIB-PRT-18. Every check runs before the first change, so a refused job is left untouched."""
    common.require_queued(job)
    member = db.get(Member, job.member_id)
    printer = db.get(Printer, job.printer_id)
    assert member is not None and printer is not None
    _check_releasable(db, now, holidays, job, member, printer, check_inside)
    payment = quota.plan_payment(db, member, quota.month_start(now.date()), job)
    _check_debt(db, now, holidays, member, payment)

    printer.paper_left -= job.sheets
    job.status = JOB_PRINTED
    job.released_at = now
    job.free_pages = payment.free_pages
    job.pack_pages = payment.pack_pages
    job.charged_pages = payment.charged_pages
    _take_pack_pages(db, job, payment)
    _charge_fee(db, now, actor, member, job, payment)
    common.audit(
        db,
        now,
        actor.id,
        "print_job_released",
        "print_job",
        job.id,
        {
            "member_id": member.id,
            "printer_id": printer.id,
            "sheets": job.sheets,
            "free_pages": job.free_pages,
            "pack_pages": job.pack_pages,
            "charged_pages": job.charged_pages,
            "fee_id": job.fee_id,
            "amount": format_amount(payment.amount),
        },
    )
    return job


def release_by_card(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    printer: Printer,
    card_no: str,
) -> ReleaseByCardOut:
    """LIB-PRT-40, LIB-PRT-41."""
    card = get_card_or_404(db, card_no)
    if card.status != "active":
        raise Conflict("The card is not active", code="CARD_NOT_ACTIVE", details={"status": card.status})
    stmt = (
        sa.select(PrintJob)
        .where(
            PrintJob.member_id == card.member_id, PrintJob.printer_id == printer.id, PrintJob.status == JOB_QUEUED
        )
        .order_by(PrintJob.submitted_at, PrintJob.id)
    )
    released: list[int] = []
    refused: list[RefusedOut] = []
    for job in list(db.scalars(stmt)):
        try:
            release_job(db, now, actor, holidays, job, check_inside=True)
        except Conflict as error:
            # release_job changes nothing before it raises
            refused.append(RefusedOut(job_id=job.id, code=error.code))
        else:
            released.append(job.id)
    return ReleaseByCardOut(released=released, refused=refused)


# --- failed prints -------------------------------------------------------------------------


def _settle_fee(db: Session, now: datetime.datetime, actor: User, job: PrintJob) -> tuple[str, Decimal]:
    """Waive the unpaid fee of a failed job. Returns the fee result and the refund that is pending."""
    fee = db.get(Fee, job.fee_id) if job.fee_id is not None else None
    if fee is None:
        return FEE_RESULT_NONE, ZERO
    if fee.status == FEE_OPEN and fee.paid_amount == ZERO:
        fee.status = FEE_WAIVED
        fee.waived_by = actor.id
        fee.waived_at = now
        fee.waive_reason = FAILED_WAIVE_REASON
        return FEE_RESULT_WAIVED, ZERO
    return FEE_RESULT_KEPT, fee.paid_amount


def _return_pack_pages(db: Session, job: PrintJob) -> None:
    """The free pages return to their month because only printed jobs count; the pack pages go back to their
    packs."""
    uses = db.scalars(sa.select(PrintJobPackUse).where(PrintJobPackUse.job_id == job.id))
    for use in list(uses):
        pack = db.get(PrintPack, use.pack_id)
        assert pack is not None
        pack.pages_left += use.pages


def fail_job(db: Session, now: datetime.datetime, actor: User, job: PrintJob, reason: str) -> PrintJob:
    """LIB-PRT-23 to LIB-PRT-26."""
    if job.status != JOB_PRINTED:
        raise Conflict("The print job is not printed", code="PRINT_JOB_NOT_PRINTED", details={"status": job.status})
    assert job.released_at is not None
    if now > job.released_at + FAIL_WINDOW:
        raise Conflict(FAIL_WINDOW_CLOSED, code="FAIL_WINDOW_CLOSED")
    job.status = JOB_FAILED
    job.failed_reason = reason
    fee_result, refund_pending = _settle_fee(db, now, actor, job)
    _return_pack_pages(db, job)
    common.audit(
        db,
        now,
        actor.id,
        "print_job_failed",
        "print_job",
        job.id,
        {
            "member_id": job.member_id,
            "reason": reason,
            "fee_id": job.fee_id,
            "fee": fee_result,
            "refund_pending": format_amount(refund_pending),
            "free_pages": job.free_pages,
            "pack_pages": job.pack_pages,
        },
    )
    notify_printing(
        db,
        now,
        job.member_id,
        "print_job_failed",
        f'Your print job "{job.title}" failed and was refunded.',
        print_job_id=job.id,
    )
    return job


# --- processing ----------------------------------------------------------------------------


def process(db: Session, now: datetime.datetime, actor: User) -> ProcessOut:
    """LIB-PRT-31, LIB-PRT-32."""
    stmt = (
        sa.select(PrintJob)
        .where(PrintJob.status == JOB_QUEUED, PrintJob.submitted_at <= now - QUEUE_EXPIRY)
        .order_by(PrintJob.id)
    )
    jobs = list(db.scalars(stmt))
    for job in jobs:
        job.status = JOB_EXPIRED
        notify_printing(
            db,
            now,
            job.member_id,
            "print_job_expired",
            f'Your print job "{job.title}" expired because it was not released within {_QUEUE_EXPIRY_HOURS} hours.',
            print_job_id=job.id,
        )
    common.audit(db, now, actor.id, "printing_processed", "printing", None, {"jobs_expired": len(jobs)})
    return ProcessOut(jobs_expired=len(jobs))
