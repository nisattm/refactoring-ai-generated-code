"""Conflicts shared by the program and participation services."""

from __future__ import annotations

from lms.core.errors import Conflict
from lms.programs.models import Participation, Program


def program_status_error(program: Program) -> Conflict:
    return Conflict(
        "The program status does not allow this", code="INVALID_PROGRAM_STATUS", details={"status": program.status}
    )


def participation_not_active(participation: Participation) -> Conflict:
    return Conflict(
        "The participation is not active", code="PARTICIPATION_NOT_ACTIVE", details={"status": participation.status}
    )
