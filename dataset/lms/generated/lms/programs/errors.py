"""Error responses shared by the services of module 26."""

from __future__ import annotations

from lms.core.errors import Conflict
from lms.programs.models import Participation, Program


def invalid_program_status(program: Program) -> Conflict:
    return Conflict(
        "The program status does not allow this", code="INVALID_PROGRAM_STATUS", details={"status": program.status}
    )


def program_ended(program: Program, message: str = "The program has ended") -> Conflict:
    return Conflict(message, code="PROGRAM_ENDED", details={"ends_on": program.ends_on.isoformat()})


def participation_not_active(participation: Participation) -> Conflict:
    return Conflict(
        "The participation is not active",
        code="PARTICIPATION_NOT_ACTIVE",
        details={"status": participation.status},
    )
