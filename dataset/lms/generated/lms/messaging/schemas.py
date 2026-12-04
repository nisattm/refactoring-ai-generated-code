"""Request and response schemas of announcements and threads, and the converters from the models to the responses."""

from __future__ import annotations

import datetime
from typing import Annotated, Any, Literal, cast

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    Field,
    StrictBool,
    StrictInt,
    create_model,
    field_validator,
)

from lms.core.clock import LOCAL_TZ
from lms.core.pagination import Page
from lms.core.schemas import RequestModel
from lms.core.timeutil import format_datetime, parse_datetime
from lms.messaging.models import (
    ANNOUNCEMENT_STATUSES,
    CATEGORIES,
    MEMBERSHIP_TYPES,
    PRIORITIES,
    THREAD_STATUSES,
    Announcement,
    Message,
    Thread,
)
from lms.messaging.rules import (
    BODY_MAX_LENGTH,
    MESSAGE_MAX_LENGTH,
    RATING_MAX,
    RATING_MIN,
    SUBJECT_MAX_LENGTH,
    TITLE_MAX_LENGTH,
)

Priority = Literal[*PRIORITIES]
AnnouncementStatus = Literal[*ANNOUNCEMENT_STATUSES]
Category = Literal[*CATEGORIES]
ThreadStatus = Literal[*THREAD_STATUSES]

# Besides the singular membership types, an audience may name the plural form of student, academic and guest. Both
# forms are accepted and kept as sent.
_ALIASES = {"students": "student", "academics": "academic", "guests": "guest"}


def audience_key(value: str) -> str:
    """The membership type an audience value stands for (the plural forms are mapped to the singular type)."""
    return _ALIASES.get(value, value)


def _parse_dt(value: Any) -> datetime.datetime:
    if isinstance(value, datetime.datetime) and value.tzinfo is not None:
        return value.astimezone(LOCAL_TZ)
    return parse_datetime(value).astimezone(LOCAL_TZ)


def _check_audience(value: list[str]) -> list[str]:
    if not value:
        raise ValueError("audience must not be empty")
    keys = []
    for item in value:
        key = audience_key(item)
        if key not in MEMBERSHIP_TYPES:
            raise ValueError(f"unknown membership type {item!r}; allowed: {', '.join(MEMBERSHIP_TYPES)}")
        keys.append(key)
    if len(set(keys)) != len(keys):
        raise ValueError("audience must not contain duplicates")
    return value


DateTimeValue = Annotated[datetime.datetime, BeforeValidator(_parse_dt)]
Title = Annotated[str, Field(min_length=1, max_length=TITLE_MAX_LENGTH)]
Body = Annotated[str, Field(min_length=1, max_length=BODY_MAX_LENGTH)]
Subject = Annotated[str, Field(min_length=1, max_length=SUBJECT_MAX_LENGTH)]
MessageBody = Annotated[str, Field(min_length=1, max_length=MESSAGE_MAX_LENGTH)]
Audience = Annotated[list[str], AfterValidator(_check_audience)]


# --- requests --------------------------------------------------------------------------------


class AnnouncementCreateIn(RequestModel):
    title: Title
    body: Body
    branch_id: StrictInt | None = None
    audience: Audience = list(MEMBERSHIP_TYPES)
    priority: Priority = "normal"
    pinned: StrictBool = False
    publish_at: DateTimeValue | None = None
    expires_at: DateTimeValue | None = None


class AnnouncementPatchIn(RequestModel):
    """Any subset of the fields of the create request. Only ``branch_id`` and ``expires_at`` can be set to ``null``."""

    title: Title | None = None
    body: Body | None = None
    branch_id: StrictInt | None = None
    audience: Audience | None = None
    priority: Priority | None = None
    pinned: StrictBool | None = None
    publish_at: DateTimeValue | None = None
    expires_at: DateTimeValue | None = None

    @field_validator("title", "body", "audience", "priority", "pinned", "publish_at", mode="before")
    @classmethod
    def _not_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("this field cannot be null")
        return value


class ThreadCreateIn(RequestModel):
    branch_id: StrictInt
    subject: Subject
    category: Category = "general"
    loan_id: StrictInt | None = None
    fee_id: StrictInt | None = None
    body: MessageBody


class MessageIn(RequestModel):
    body: MessageBody
    internal: StrictBool = False


class AssignIn(RequestModel):
    user_id: StrictInt | None


class RateIn(RequestModel):
    rating: Annotated[StrictInt, Field(ge=RATING_MIN, le=RATING_MAX)]


# --- responses -------------------------------------------------------------------------------


def _dt(value: datetime.datetime | None) -> str | None:
    return None if value is None else format_datetime(value)


def _format_dt(value: Any) -> Any:
    """Date-times of the models are written as text in the responses; other values pass unchanged."""
    return _dt(value) if isinstance(value, datetime.datetime) else value


OutDateTime = Annotated[str, BeforeValidator(_format_dt)]


def _build[R: BaseModel](model: type[R], source: object, **values: Any) -> R:
    """``model`` filled from the attributes of ``source`` that have a field of the same name, plus ``values``.

    ``values`` also replaces an attribute of ``source`` of the same name.
    """
    attributes = {name: getattr(source, name) for name in model.model_fields if hasattr(source, name)}
    return model(**{**attributes, **values})


class AnnouncementOut(BaseModel):
    id: int
    title: str
    body: str
    branch_id: int | None
    audience: list[str]
    priority: str
    pinned: bool
    publish_at: OutDateTime
    expires_at: OutDateTime | None
    status: str
    published_at: OutDateTime | None
    withdrawn_at: OutDateTime | None
    live: bool
    scheduled: bool
    # Only for members: left out of the response when not set.
    read: bool | None = None


def announcement_out(a: Announcement, now: datetime.datetime, *, read: bool | None = None) -> AnnouncementOut:
    """The response for ``a``; ``read`` is given only in the member view."""
    extra = {} if read is None else {"read": read}
    return _build(AnnouncementOut, a, live=a.is_live(now), scheduled=a.is_scheduled(now), **extra)


class FeedPage(Page[AnnouncementOut]):
    unread: int


class ReadOut(BaseModel):
    announcement_id: int
    read_at: str


class StatsOut(BaseModel):
    audience_size: int
    reads: int
    read_rate: str


class MessageOut(BaseModel):
    id: int
    author: str
    user_id: int | None
    body: str
    internal: bool
    created_at: OutDateTime
    read_at: OutDateTime | None


def message_out(m: Message) -> MessageOut:
    return _build(MessageOut, m)


class ThreadMemberOut(BaseModel):
    id: int
    member_no: str
    full_name: str
    membership_type: str


class ThreadLoanOut(BaseModel):
    id: int
    status: str
    due_date: datetime.date


class ThreadFeeOut(BaseModel):
    id: int
    kind: str
    amount: str
    status: str


class ThreadOut(BaseModel):
    id: int
    member_id: int
    branch_id: int
    subject: str
    category: str
    loan_id: int | None
    fee_id: int | None
    status: str
    assigned_to: int | None
    due_at: OutDateTime | None
    close_reason: str | None
    rating: int | None
    created_at: OutDateTime
    closed_at: OutDateTime | None
    first_reply_at: OutDateTime | None
    last_message_at: OutDateTime | None
    unread: int
    is_overdue: bool
    overdue_by_hours: int | None
    # Only for staff and in a single thread: left out of the response when not set.
    member: ThreadMemberOut | None = None
    loan: ThreadLoanOut | None = None
    fee: ThreadFeeOut | None = None
    messages: list[MessageOut] | None = None


def thread_out(
    t: Thread, *, last_message_at: datetime.datetime | None, unread: int, now: datetime.datetime, **optional: Any
) -> ThreadOut:
    """The response for ``t``; ``optional`` holds the staff-only and single-thread fields (member, loan, ...)."""
    overdue = t.is_overdue(now)
    # An overdue thread always has a due time.
    hours = int((now - cast(datetime.datetime, t.due_at)).total_seconds() // 3600) if overdue else None
    return _build(
        ThreadOut,
        t,
        last_message_at=last_message_at,
        unread=unread,
        is_overdue=overdue,
        overdue_by_hours=hours,
        **optional,
    )


class MessagingProcessOut(BaseModel):
    announcements_released: int
    threads_closed: int


# The name used by ``process.py`` and the API layer.
ProcessOut = MessagingProcessOut


class MessagesSummaryOut(BaseModel):
    unread_announcements: int
    open_threads: int
    unread_replies: int


# One integer field for each thread category.
ByCategoryOut = create_model("ByCategoryOut", __module__=__name__, **{category: (int, ...) for category in CATEGORIES})


class AnnouncementsReportOut(BaseModel):
    published: int
    important: int
    reads: int


class MessagingReportOut(BaseModel):
    threads: int
    by_category: ByCategoryOut  # type: ignore[valid-type]
    answered: int
    average_first_reply_hours: str | None
    overdue_now: int
    closed: int
    average_rating: str | None
    announcements: AnnouncementsReportOut
