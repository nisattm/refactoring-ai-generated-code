"""Request and response schemas of the reading programs, and the functions that build the responses."""

from __future__ import annotations

import datetime
from collections.abc import Collection
from decimal import Decimal
from typing import Annotated, Any, Literal, get_args

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, StrictBool, StrictInt, field_validator

from lms.core.money import ZERO, Money, format_amount
from lms.core.schemas import RequestModel
from lms.core.timeutil import format_datetime
from lms.programs.models import (
    AUDIENCES,
    ENTRY_SOURCES,
    PARTICIPATION_STATUSES,
    PROGRAM_STATUSES,
    Entry,
    Participation,
    Program,
)
from lms.programs.rules import (
    DESCRIPTION_MAX_LENGTH,
    GOAL_MAX,
    GOAL_MIN,
    MAX_FEATURED,
    MAX_PARTICIPANTS_MAX,
    MAX_PARTICIPANTS_MIN,
    MAX_REWARD,
    NAME_MAX_LENGTH,
    NAME_MIN_LENGTH,
    NOTE_MAX_LENGTH,
)
from lms.rooms.schemas import DateValue

Audience = Literal["all", "students", "academics"]
ProgramStatus = Literal["draft", "published", "closed", "cancelled"]
ParticipationStatus = Literal["active", "left", "completed"]
EntrySource = Literal["loan", "manual", "event", "bonus"]


def _same_values(literal: Any, values: Collection[str]) -> None:
    """Fail at import time when a ``Literal`` and the constants of ``models.py`` drift apart."""
    if set(get_args(literal)) != set(values):
        raise RuntimeError(f"{literal} does not match {tuple(values)}")


_same_values(Audience, AUDIENCES)
_same_values(ProgramStatus, PROGRAM_STATUSES)
_same_values(ParticipationStatus, PARTICIPATION_STATUSES)
_same_values(EntrySource, ENTRY_SOURCES)

Name = Annotated[str, Field(min_length=NAME_MIN_LENGTH, max_length=NAME_MAX_LENGTH)]
Description = Annotated[str, Field(max_length=DESCRIPTION_MAX_LENGTH)]
Goal = Annotated[StrictInt, Field(ge=GOAL_MIN, le=GOAL_MAX)]
MaxParticipants = Annotated[StrictInt, Field(ge=MAX_PARTICIPANTS_MIN, le=MAX_PARTICIPANTS_MAX)]
Note = Annotated[str, Field(max_length=NOTE_MAX_LENGTH)]


def _check_waiver(value: Decimal) -> Decimal:
    if not ZERO <= value <= MAX_REWARD:
        raise ValueError(f"reward_waiver must be between {format_amount(ZERO)} and {format_amount(MAX_REWARD)}")
    return value


RewardWaiver = Annotated[Money, AfterValidator(_check_waiver)]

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
    reward_waiver: RewardWaiver = ZERO


class ProgramPatchIn(RequestModel):
    """Any subset of the fields of ``ProgramCreateIn``; only ``branch_id`` and ``max_participants`` may be null."""

    name: Name | None = None
    description: Description | None = None
    branch_id: StrictInt | None = None
    audience: Audience | None = None
    starts_on: DateValue | None = None
    ends_on: DateValue | None = None
    goal_books: Goal | None = None
    max_participants: MaxParticipants | None = None
    reward_waiver: RewardWaiver | None = None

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
    """The one place that formats an optional date-time for the responses."""
    return None if value is None else format_datetime(value)


def _text_datetime(value: object) -> object:
    return _dt(value) if isinstance(value, datetime.datetime) else value


def _text_money(value: object) -> object:
    return format_amount(value) if isinstance(value, Decimal) else value


# These fields are ``str`` in the response; a ``datetime`` or ``Decimal`` read from a row is converted on input.
DateTimeText = Annotated[str, BeforeValidator(_text_datetime)]
MoneyText = Annotated[str, BeforeValidator(_text_money)]


class _WithExtras:
    """A row for ``model_validate(..., from_attributes=True)``: attributes of ``source``, except the ``extras``."""

    def __init__(self, source: object, **extras: object) -> None:
        self._source = source
        self._extras = extras

    def __getattr__(self, name: str) -> object:
        if name.startswith("_"):
            raise AttributeError(name)
        if name in self._extras:
            return self._extras[name]
        return getattr(self._source, name)


class ParticipationOut(BaseModel):
    id: int
    program_id: int
    member_id: int
    status: str
    joined_at: DateTimeText
    left_at: DateTimeText | None
    leave_reason: str | None
    public: bool
    points: int
    books: int
    level: str
    completed_at: DateTimeText | None
    reward_waived: MoneyText
    rank: int | None


def participation_out(p: Participation, rank: int | None) -> ParticipationOut:
    return ParticipationOut.model_validate(_WithExtras(p, rank=rank), from_attributes=True)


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
    reward_waiver: MoneyText
    status: str
    published_at: DateTimeText | None
    closed_at: DateTimeText | None
    participants: int
    completed: int
    free_places: int | None
    # Only for members: left out of the response when not set.
    my_participation: ParticipationOut | None = None


def program_out(program: Program, *, participants: int, completed: int) -> ProgramOut:
    limit = program.max_participants
    free_places = None if limit is None else max(limit - participants, 0)
    row = _WithExtras(program, participants=participants, completed=completed, free_places=free_places)
    return ProgramOut.model_validate(row, from_attributes=True)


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
    created_at: DateTimeText


def entry_out(entry: Entry, book_title: str | None) -> EntryOut:
    return EntryOut.model_validate(_WithExtras(entry, book_title=book_title), from_attributes=True)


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


# The generic name is kept for ``process.py`` and the API layer.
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
