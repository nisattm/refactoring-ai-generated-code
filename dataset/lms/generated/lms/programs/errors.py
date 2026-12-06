"""Conflicts that several parts of module 26 raise in the same form."""

from __future__ import annotations

from lms.core.errors import Conflict
from lms.programs.models import Participation, Program


def participation_not_active(participation: Participation) -> Conflict:
    return Conflict(
        "The participation is not active",
        code="PARTICIPATION_NOT_ACTIVE",
        details={"status": participation.status},
    )


def invalid_program_status(program: Program) -> Conflict:
    return Conflict(
        "The program status does not allow this", code="INVALID_PROGRAM_STATUS", details={"status": program.status}
    )
