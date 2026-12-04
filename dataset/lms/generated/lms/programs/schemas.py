"""Request and response schemas of the reading programs."""

from __future__ import annotations

import datetime
import typing
from decimal import Decimal
from typing import Annotated, Any, Literal, TypeVar

from pydantic import AfterValidator, BaseModel, Field, StrictBool, StrictInt, field_validator

from lms.core.money import ZERO, Money, format_amount
from lms.core.schemas import RequestModel
from lms.core.timeutil import format_datetime
from lms.programs import models
from lms.programs.models import Entry, Participation, Program
from lms.programs.rules import (
    DESCRIPTION_MAX,
    GOAL_MAX,
    GOAL_MIN,
    MAX_FEATURED,
    MAX_PARTICIPANTS_MAX,
    MAX_PARTICIPANTS_MIN,
    MAX_REWARD,
    NAME_MAX,
    NOTE_MAX,
)
from lms.rooms.schemas import DateValue

Audience = Literal["all", "students", "academics"]
ProgramStatus = Literal["draft", "published", "closed", "cancelled"]
ParticipationStatus = Literal["active", "left", "completed"]
EntrySource = Literal["loan", "manual", "event", "bonus"]


def _check_literal(literal: Any, values: tuple[str, ...]) -> None:
    if set(typing.get_args(literal)) != set(values):
        raise RuntimeError(f"{literal} does not agree with {values}")


# The value lists above must agree with the constants of the models.
_check_literal(ProgramStatus, (models.DRAFT, models.PUBLISHED, models.CLOSED, models.CANCELLED))
_check_literal(ParticipationStatus, (models.ACTIVE, models.LEFT, models.COMPLETED))
_check_literal(
    EntrySource, (models.SOURCE_LOAN, models.SOURCE_MANUAL, models.SOURCE_EVENT, models.SOURCE_BONUS)
)

Name = Annotated[str, Field(min_length=1, max_length=NAME_MAX)]
Description = Annotated[str, Field(max_length=DESCRIPTION_MAX)]
Goal = Annotated[StrictInt, Field(ge=GOAL_MIN, le=GOAL_MAX)]
MaxParticipants = Annotated[StrictInt, Field(ge=MAX_PARTICIPANTS_MIN, le=MAX_PARTICIPANTS_MAX)]
Note = Annotated[str, Field(max_length=NOTE_MAX)]


def _check_waiver(value: Decimal) -> Decimal:
    if not ZERO <= value <= MAX_REWARD:
        raise ValueError(f"reward_waiver must be between {format_amount(ZERO)} and {format_amount(MAX_REWARD)}")
    return value


Waiver = Annotated[Money, AfterValidator(_check_waiver)]

# --- requests --------------------------------------------------------------------------------


class ProgramCreateIn(RequestModel):
    name: Name
    description: Description = ""
    branch_id: StrictInt | None = None
    audience: Audience = "all"
    starts_on: DateValue
    ends_on: DateValue
    goal_books: Goal
    max_participants: MaxParticipants | None = None
    reward_waiver: Waiver = ZERO


class ProgramPatchIn(RequestModel):
    """Any subset of the fields of a program. Only ``branch_id`` and ``max_participants`` may be ``null``."""

    name: Name | None = None
    description: Description | None = None
    branch_id: StrictInt | None = None
    audience: Audience | None = None
    starts_on: DateValue | None = None
    ends_on: DateValue | None = None
    goal_books: Goal | None = None
    max_participants: MaxParticipants | None = None
    reward_waiver: Waiver | None = None

    @field_validator(
        "name",
        "description",
        "audience",
        "starts_on",
        "ends_on",
        "goal_books",
        "reward_waiver",
        mode="before",
    )
    @classmethod
    def _not_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("this field cannot be null")
        return value


class BooksIn(RequestModel):
    book_ids: list[StrictInt] = Field(max_length=MAX_FEATURED)


class CopyIn(RequestModel):
    starts_on: DateValue


class JoinIn(RequestModel):
    member_id: StrictInt | None = None
    public: StrictBool | None = None


class LeaveIn(RequestModel):
    member_id: StrictInt | None = None


class VisibilityIn(RequestModel):
    public: StrictBool


class EntryIn(RequestModel):
    book_id: StrictInt
    note: Note = ""


# --- responses -------------------------------------------------------------------------------


def _dt(value: datetime.datetime | None) -> str | None:
    return None if value is None else format_datetime(value)


def _plain(value: Any) -> Any:
    """The API form of a stored value: date-times and money become strings, everything else stays."""
    if isinstance(value, datetime.datetime):
        return _dt(value)
    if isinstance(value, Decimal):
        return format_amount(value)
    return value


_Model = TypeVar("_Model", bound=BaseModel)


def _build(model: type[_Model], source: object, **overrides: Any) -> _Model:
    """Build ``model`` from the attributes of ``source`` with the same names; ``overrides`` replace or add fields."""
    values = {
        name: _plain(getattr(source, name))
        for name in model.model_fields
        if name not in overrides and hasattr(source, name)
    }
    return model(**values, **overrides)


class ParticipationOut(BaseModel):
    id: int
    program_id: int
    member_id: int
    status: str
    joined_at: str
    left_at: str | None
    leave_reason: str | None
    public: bool
    points: int
    books: int
    level: str
    completed_at: str | None
    reward_waived: str
    rank: int | None


def participation_out(p: Participation, rank: int | None) -> ParticipationOut:
    return _build(ParticipationOut, p, rank=rank)


class ProgramOut(BaseModel):
    id: int
    name: str
    description: str
    branch_id: int | None
    audience: str
    starts_on: datetime.date
    ends_on: datetime.date
    goal_books: int
    max_participants: int | None
    reward_waiver: str
    status: str
    published_at: str | None
    closed_at: str | None
    participants: int
    completed: int
    free_places: int | None
    # Only for members: left out of the response when not set.
    my_participation: ParticipationOut | None = None


def program_out(program: Program, *, participants: int, completed: int) -> ProgramOut:
    limit = program.max_participants
    return _build(
        ProgramOut,
        program,
        participants=participants,
        completed=completed,
        free_places=None if limit is None else max(limit - participants, 0),
    )


class BookOut(BaseModel):
    book_id: int
    title: str


class BooksOut(BaseModel):
    items: list[BookOut]


class MemberProgramOut(BaseModel):
    participation_id: int
    program_id: int
    program_name: str
    status: str
    points: int
    books: int
    level: str
    goal_books: int
    rank: int | None


class ParticipantOut(BaseModel):
    participation_id: int
    member_id: int
    full_name: str
    status: str
    points: int
    books: int
    level: str
    rank: int | None
    public: bool
    reward_waived: str


class LeaderboardOut(BaseModel):
    rank: int
    name: str
    points: int
    books: int
    level: str
    member_id: int | None = None


class EntryOut(BaseModel):
    id: int
    participation_id: int
    source: str
    book_id: int | None
    book_title: str | None
    loan_id: int | None
    event_id: int | None
    points: int
    on: datetime.date
    note: str
    created_at: str


def entry_out(entry: Entry, book_title: str | None) -> EntryOut:
    return _build(EntryOut, entry, book_title=book_title)


class CertificateOut(BaseModel):
    certificate_no: str
    member_name: str
    program_name: str
    completed_at: str
    level: str
    books: int
    points: int


class ProgramsProcessOut(BaseModel):
    closed: int
    participants_completed: int
    participants_not_completed: int
    reminders: int


# The old name stays importable (the API layer imports it).
ProcessOut = ProgramsProcessOut


class TopBookOut(BaseModel):
    book_id: int
    title: str
    count: int


class ProgramReportOut(BaseModel):
    program_id: int
    name: str
    status: str
    participants: int
    completed: int
    completion_rate: str
    books_counted: int
    points: int
    rewards_waived: str
    top_books: list[TopBookOut]


class ProgramSummaryOut(BaseModel):
    active: int
    completed_this_year: int
    points_this_year: int
