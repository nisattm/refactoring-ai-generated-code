"""Preconditions shared by the print job and page pack operations (LIB-PRT-07, LIB-PRT-12 to LIB-PRT-14, LIB-PRT-27)."""

from __future__ import annotations

import datetime

from lms.core.errors import Conflict
from lms.members.models import Member
from lms.printing.models import Printer, PrintJob


def require_member_not_passive(member: Member) -> None:
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")


def require_membership_in_force(member: Member, today: datetime.date) -> None:
    """The member is not passive and the membership has not expired."""
    require_member_not_passive(member)
    if today > member.valid_until:
        raise Conflict("The membership has expired", code="MEMBERSHIP_EXPIRED")


def require_printer_available(printer: Printer) -> None:
    if printer.status != "active":
        raise Conflict("The printer is not available", code="PRINTER_UNAVAILABLE", details={"status": printer.status})


def require_job_queued(job: PrintJob) -> None:
    if job.status != "queued":
        raise Conflict("The print job is not queued", code="PRINT_JOB_NOT_QUEUED", details={"status": job.status})
