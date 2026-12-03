"""Print jobs: send, cancel, release, fail, expire."""

from __future__ import annotations

import dataclasses
import datetime
from collections.abc import Container, Sequence
from decimal import Decimal
from typing import NamedTuple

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
from lms.printing import quota
from lms.printing.common import (
    check_member_can_use,
    get_existing,
    get_or_404,
    notify_job_owner,
    record_event,
)
from lms.printing.models import (
    JOB_EXPIRED,
    JOB_FAILED,
    JOB_PRINTED,
    JOB_QUEUED,
    PRINTER_ACTIVE,
    Printer,
    PrintJob,
    PrintJobPackUse,
    PrintPack,
)
from lms.printing.rules import (
    DAILY_PAGE_LIMIT,
    DEBT_BLOCK,
    FAIL_WINDOW,
    FAIL_WINDOW_HOURS,
    FAILED_WAIVE_REASON,
    QUEUE_EXPIRY,
    QUEUE_EXPIRY_HOURS,
    QUEUE_LIMIT,
    sheets_of,
)
from lms.printing.schemas import PrintingProcessOut, RefusedOut, ReleaseByCardOut
from lms.printing.usage import cancel_job, queued_jobs_stmt

# What happened to the fee of a failed job.
FEE_NONE = "none"  # the job had no fee
FEE_WAIVED = "waived"  # the fee was open and unpaid, so it is waived
FEE_KEPT = "kept"  # the fee was (partly) paid, so it stays and the paid part is a pending refund


def get_job_or_404(db: Session, job_id: int) -> PrintJob:
    return get_or_404(db, PrintJob, job_id, "print_job")


def job_amount(db: Session, job: PrintJob) -> Decimal:
    """The amount of the job's fee, or ``0.00``."""
    if job.fee_id is None:
        return ZERO
    fee = db.get(Fee, job.fee_id)
    return fee.amount if fee is not None else ZERO


def job_amounts(db: Session, jobs: Sequence[PrintJob]) -> dict[int, Decimal]:
    """The amounts of several jobs (see ``job_amount``) by job id, with one query for all fees."""
    fee_ids = {job.fee_id for job in jobs if job.fee_id is not None}
    amounts: dict[int, Decimal] = {}
    if fee_ids:
        rows = db.execute(sa.select(Fee.id, Fee.amount).where(Fee.id.in_(fee_ids)))
        amounts = {fee_id: amount for fee_id, amount in rows}
    return {job.id: amounts.get(job.fee_id, ZERO) if job.fee_id is not None else ZERO for job in jobs}


def job_list_stmt(
    *,
    member_id: int | None = None,
    status: str | None = None,
    printer_id: int | None = None,
    branch_id: int | None = None,
    first: datetime.date | None = None,
    last: datetime.date | None = None,
) -> sa.Select[tuple[PrintJob]]:
    """Newest first; ``first`` and ``last`` are inclusive local dates of ``submitted_at``."""
    stmt = sa.select(PrintJob).order_by(PrintJob.submitted_at.desc(), PrintJob.id.desc())
    if member_id is not None:
        stmt = stmt.where(PrintJob.member_id == member_id)
    if status is not None:
        stmt = stmt.where(PrintJob.status == status)
    if printer_id is not None:
        stmt = stmt.where(PrintJob.printer_id == printer_id)
    if branch_id is not None:
        stmt = stmt.where(PrintJob.printer_id.in_(sa.select(Printer.id).where(Printer.branch_id == branch_id)))
    if first is not None:
        stmt = stmt.where(PrintJob.submitted_at >= quota.day_bounds(first)[0])
    if last is not None and last < datetime.date.max:
        stmt = stmt.where(PrintJob.submitted_at < quota.day_bounds(last)[1])
    return stmt


# --- send and cancel -----------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class JobSpec:
    """What a member asks to print."""

    title: str
    pages: int
    copies: int
    color: bool
    duplex: bool

    @property
    def printed_pages(self) -> int:
        return self.pages * self.copies


def _check_can_send(db: Session, today: datetime.date, member: Member, printer: Printer, spec: JobSpec) -> None:
    """Every check for a new job, in this order: member, printer, color, duplex, queue, daily limit."""
    check_member_can_use(member, today)
    if printer.status != PRINTER_ACTIVE:
        raise Conflict("The printer is not available", code="PRINTER_UNAVAILABLE", details={"status": printer.status})
    if spec.color and not printer.color:
        raise Conflict("The printer cannot print in color", code="PRINTER_NO_COLOR")
    if spec.duplex and not printer.duplex:
        raise Conflict("The printer cannot print on both sides", code="PRINTER_NO_DUPLEX")
    if quota.queued_count(db, member.id) >= QUEUE_LIMIT:
        raise Conflict(
            "The member already has the most queued jobs allowed",
            code="PRINT_QUEUE_FULL",
            details={"limit": QUEUE_LIMIT},
        )
    start, end = quota.day_bounds(today)
    used = quota.pages_printed(db, member.id, start, end) + quota.queued_pages(db, member.id)
    if used + spec.printed_pages > DAILY_PAGE_LIMIT:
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
    """Queue a new job of the member on the printer, after the checks of ``_check_can_send``."""
    spec = JobSpec(title=title, pages=pages, copies=copies, color=color, duplex=duplex)
    _check_can_send(db, now.date(), member, printer, spec)
    job = PrintJob(
        member_id=member.id,
        printer_id=printer.id,
        title=spec.title,
        pages=spec.pages,
        copies=spec.copies,
        color=spec.color,
        duplex=spec.duplex,
        status=JOB_QUEUED,
        submitted_at=now,
        sheets=sheets_of(spec.pages, spec.copies, spec.duplex),
    )
    db.add(job)
    db.flush()
    record_event(
        db,
        now,
        actor.id,
        "print_job_submitted",
        "print_job",
        job.id,
        {
            "member_id": member.id,
            "printer_id": printer.id,
            "title": spec.title,
            "pages": spec.pages,
            "copies": spec.copies,
            "color": spec.color,
            "duplex": spec.duplex,
            "sheets": job.sheets,
        },
    )
    return job


def _not_queued_error(job: PrintJob) -> Conflict:
    return Conflict("The print job is not queued", code="PRINT_JOB_NOT_QUEUED", details={"status": job.status})


def cancel(db: Session, now: datetime.datetime, actor: User, job: PrintJob) -> PrintJob:
    """Cancel a queued job."""
    if job.status != JOB_QUEUED:
        raise _not_queued_error(job)
    cancel_job(db, now, actor.id, job, None)
    return job


# --- release -------------------------------------------------------------------------------


class _ReleasePlan(NamedTuple):
    member: Member
    printer: Printer
    payment: quota.Payment


def _check_can_release(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    job: PrintJob,
    *,
    require_inside: bool,
) -> _ReleasePlan:
    """Run every check for releasing ``job`` without changing any data; return what the release needs."""
    if job.status != JOB_QUEUED:
        raise _not_queued_error(job)
    member = get_existing(db, Member, job.member_id)
    printer = get_existing(db, Printer, job.printer_id)
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    if printer.status != PRINTER_ACTIVE:
        raise Conflict("The printer is not available", code="PRINTER_UNAVAILABLE", details={"status": printer.status})
    if not branch_open_now(db, now, holidays, printer.branch_id):
        raise Conflict("The branch is not open now", code="BRANCH_NOT_OPEN", details={"branch_id": printer.branch_id})
    if require_inside:
        visit = open_visit_of_member(db, member.id)
        if visit is None or visit.branch_id != printer.branch_id:
            raise Conflict(
                "The member is not inside the branch of the printer",
                code="NOT_IN_BRANCH",
                details={"branch_id": printer.branch_id},
            )
    if job.sheets > printer.paper_left:
        raise Conflict("The printer is out of paper", code="OUT_OF_PAPER", details={"paper_left": printer.paper_left})
    payment = quota.plan_payment(db, member.id, member.membership_type, quota.month_start(now.date()), job)
    if payment.amount > ZERO:  # a job paid entirely from free pages or packs is printed with any debt
        debt = outstanding_fees(db, member.id) + accrued_late_fees(db, member.id, now, holidays)
        if debt + payment.amount >= DEBT_BLOCK:
            raise Conflict(
                "The member's debt would reach the limit",
                code="MEMBER_BLOCKED_BY_DEBT",
                details={"amount": format_amount(payment.amount)},
            )
    return _ReleasePlan(member, printer, payment)


def _apply_release(db: Session, now: datetime.datetime, actor: User, job: PrintJob, plan: _ReleasePlan) -> None:
    """Print the job: use the paper, take the pages from the packs, create the fee and record the release."""
    member, printer, payment = plan
    printer.paper_left -= job.sheets
    job.status = JOB_PRINTED
    job.released_at = now
    job.free_pages = payment.free_pages
    job.pack_pages = payment.pack_pages
    job.charged_pages = payment.charged_pages
    for pack_id, pages in payment.packs:
        get_existing(db, PrintPack, pack_id).pages_left -= pages
        db.add(PrintJobPackUse(job_id=job.id, pack_id=pack_id, pages=pages))
    if payment.charged_pages > 0:
        fee = create_fee(
            db,
            now,
            actor,
            member_id=member.id,
            loan_id=None,
            kind="printing",
            amount=payment.amount,
            print_job_id=job.id,
        )
        job.fee_id = fee.id
    record_event(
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


def release_job(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    job: PrintJob,
    *,
    check_inside: bool,
) -> PrintJob:
    """Print a queued job. ``check_inside`` requires the member to be inside the branch of the printer (members
    release their own jobs, staff do not need to be inside). Every check runs before the first change, so a refused
    job is left untouched."""
    plan = _check_can_release(db, now, holidays, job, require_inside=check_inside)
    _apply_release(db, now, actor, job, plan)
    return job


def release_by_card(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    printer: Printer,
    card_no: str,
) -> ReleaseByCardOut:
    """Release the queued jobs of the card's member on the printer, oldest first; a refused job is reported with the
    code of its refusal and the others are still released."""
    card = get_card_or_404(db, card_no)
    if card.status != "active":
        raise Conflict("The card is not active", code="CARD_NOT_ACTIVE", details={"status": card.status})
    stmt = queued_jobs_stmt(member_id=card.member_id, printer_id=printer.id).order_by(
        PrintJob.submitted_at, PrintJob.id
    )
    released: list[int] = []
    refused: list[RefusedOut] = []
    for job in list(db.scalars(stmt)):
        try:
            release_job(db, now, actor, holidays, job, check_inside=True)
        except Conflict as error:
            refused.append(RefusedOut(job_id=job.id, code=error.code))
        else:
            released.append(job.id)
    return ReleaseByCardOut(released=released, refused=refused)


# --- failed prints -------------------------------------------------------------------------


def _settle_fee(db: Session, now: datetime.datetime, actor: User, job: PrintJob) -> tuple[str, Decimal]:
    """Waive the unpaid fee of a failed job, or keep a paid one. Return the fee result and the pending refund.

    The fee is edited here and not with ``lms.fines.service.waive_fee``: that function also records a ``fee_waived``
    audit entry and sends a fee-waived notification, which a failed print must not add to its own record and
    notification."""
    fee = db.get(Fee, job.fee_id) if job.fee_id is not None else None
    if fee is None:
        return FEE_NONE, ZERO
    if fee.status == "open" and fee.paid_amount == ZERO:
        fee.status = "waived"
        fee.waived_by = actor.id
        fee.waived_at = now
        fee.waive_reason = FAILED_WAIVE_REASON
        return FEE_WAIVED, ZERO
    return FEE_KEPT, fee.paid_amount


def _return_pack_pages(db: Session, job: PrintJob) -> None:
    """Give the pack pages of the job back to their packs. The free pages return to their month by themselves,
    because only printed jobs count."""
    uses = db.scalars(sa.select(PrintJobPackUse).where(PrintJobPackUse.job_id == job.id))
    for use in list(uses):
        get_existing(db, PrintPack, use.pack_id).pages_left += use.pages


def _fail_window_closed(job: PrintJob, now: datetime.datetime) -> bool:
    if job.released_at is None:
        raise ValueError(f"The printed print job {job.id} has no release time")
    return now > job.released_at + FAIL_WINDOW


def fail_job(db: Session, now: datetime.datetime, actor: User, job: PrintJob, reason: str) -> PrintJob:
    """Report a printed job as failed within the fail window: its fee is waived or kept, its pack pages return."""
    if job.status != JOB_PRINTED:
        raise Conflict("The print job is not printed", code="PRINT_JOB_NOT_PRINTED", details={"status": job.status})
    if _fail_window_closed(job, now):
        raise Conflict(
            f"The {FAIL_WINDOW_HOURS} hours for reporting a failed print have passed", code="FAIL_WINDOW_CLOSED"
        )
    job.status = JOB_FAILED
    job.failed_reason = reason
    fee_result, refund_pending = _settle_fee(db, now, actor, job)
    _return_pack_pages(db, job)
    record_event(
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
    notify_job_owner(db, now, job, "print_job_failed", f'Your print job "{job.title}" failed and was refunded.')
    return job


# --- processing ----------------------------------------------------------------------------


def process(db: Session, now: datetime.datetime, actor: User) -> PrintingProcessOut:
    """Expire the queued jobs that were not released within the queue expiry time."""
    stmt = queued_jobs_stmt().where(PrintJob.submitted_at <= now - QUEUE_EXPIRY).order_by(PrintJob.id)
    jobs = list(db.scalars(stmt))
    for job in jobs:
        job.status = JOB_EXPIRED
        notify_job_owner(
            db,
            now,
            job,
            "print_job_expired",
            f'Your print job "{job.title}" expired because it was not released within {QUEUE_EXPIRY_HOURS} hours.',
        )
    record_event(db, now, actor.id, "printing_processed", "printing", None, {"jobs_expired": len(jobs)})
    return PrintingProcessOut(jobs_expired=len(jobs))
