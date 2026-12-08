"""Preconditions shared by the printing services (LIB-PRT-07, LIB-PRT-13, LIB-PRT-27)."""

from __future__ import annotations

import datetime

from lms.core.errors import Conflict
from lms.members.models import Member
from lms.printing.models import Printer, PrintJob


def require_member_not_passive(member: Member) -> None:
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")


def require_valid_membership(member: Member, today: datetime.date) -> None:
    """The member is not passive and the membership has not expired."""
    require_member_not_passive(member)
    if today > member.valid_until:
        raise Conflict("The membership has expired", code="MEMBERSHIP_EXPIRED")


def require_printer_active(printer: Printer) -> None:
    if printer.status != "active":
        raise Conflict("The printer is not available", code="PRINTER_UNAVAILABLE", details={"status": printer.status})


def require_printer_supports(printer: Printer, *, color: bool, duplex: bool) -> None:
    """The printer can print in color and on both sides if the job needs it."""
    if color and not printer.color:
        raise Conflict("The printer cannot print in color", code="PRINTER_NO_COLOR")
    if duplex and not printer.duplex:
        raise Conflict("The printer cannot print on both sides", code="PRINTER_NO_DUPLEX")


def require_job_queued(job: PrintJob) -> None:
    if job.status != "queued":
        raise Conflict("The print job is not queued", code="PRINT_JOB_NOT_QUEUED", details={"status": job.status})
