"""Preconditions shared by the printing operations: member, printer and job state."""

from __future__ import annotations

import datetime

from lms.core.errors import Conflict
from lms.members.models import Member
from lms.printing.models import Printer, PrintJob


def require_not_passive(member: Member) -> None:
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")


def require_membership_valid(member: Member, today: datetime.date) -> None:
    if today > member.valid_until:
        raise Conflict("The membership has expired", code="MEMBERSHIP_EXPIRED")


def require_member_in_good_standing(member: Member, today: datetime.date) -> None:
    """The member is not passive and the membership has not expired (sending a job, buying a pack)."""
    require_not_passive(member)
    require_membership_valid(member, today)


def require_printer_active(printer: Printer) -> None:
    if printer.status != "active":
        raise Conflict("The printer is not available", code="PRINTER_UNAVAILABLE", details={"status": printer.status})


def require_printer_supports(printer: Printer, *, color: bool, duplex: bool) -> None:
    if color and not printer.color:
        raise Conflict("The printer cannot print in color", code="PRINTER_NO_COLOR")
    if duplex and not printer.duplex:
        raise Conflict("The printer cannot print on both sides", code="PRINTER_NO_DUPLEX")


def require_queued(job: PrintJob) -> None:
    if job.status != "queued":
        raise Conflict("The print job is not queued", code="PRINT_JOB_NOT_QUEUED", details={"status": job.status})


def require_printed(job: PrintJob) -> None:
    if job.status != "printed":
        raise Conflict("The print job is not printed", code="PRINT_JOB_NOT_PRINTED", details={"status": job.status})


def require_printer_not_retired(printer: Printer) -> None:
    if printer.status == "retired":
        raise Conflict("The printer is retired", code="PRINTER_RETIRED")
