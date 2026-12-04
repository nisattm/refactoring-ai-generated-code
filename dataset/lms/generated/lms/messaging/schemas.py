"""Request and response schemas of announcements and message threads."""

from __future__ import annotations

import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    create_model,
    field_validator,
)

from lms.core.clock import LOCAL_TZ
from lms.core.schemas import RequestModel
from lms.core.timeutil import format_datetime, parse_datetime
from lms.messaging.models import (
    ANNOUNCEMENT_STATUSES,
    CATEGORIES,
    MEMBERSHIP_TYPES,
    PRIORITIES,
    PRIORITY_NORMAL,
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

# The examples of the audience name the types in the plural; both forms are accepted and kept as sent.
_ALIASES = {"students": "student", "academics": "academic", "guests": "guest"}


def audience_key(value: str) -> str:
    """The membership type (``student``, ``academic``, ``staff`` or ``guest``) an audience value stands for."""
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
    priority: Priority = PRIORITY_NORMAL
    pinned: StrictBool = False
    publish_at: DateTimeValue | None = None
    expires_at: DateTimeValue | None = None


# The fields of a change that must not be sent as ``null`` (``branch_id`` and ``expires_at`` may).
_NOT_NULLABLE = ("title", "body", "audience", "priority", "pinned", "publish_at")


def _patch_json_schema(schema: dict[str, Any]) -> None:
    """Publish the not nullable fields of a change without ``null`` (a field may be left out, not set to ``null``)."""
    for name in _NOT_NULLABLE:
        prop = schema["properties"][name]
        options = [option for option in prop.pop("anyOf") if option.get("type") != "null"]
        prop.update(options[0])


class AnnouncementPatchIn(RequestModel):
    """Any subset of the fields of an announcement."""

    model_config = ConfigDict(json_schema_extra=_patch_json_schema)

    title: Title | None = None
    body: Body | None = None
    branch_id: StrictInt | None = None
    audience: Audience | None = None
    priority: Priority | None = None
    pinned: StrictBool | None = None
    publish_at: DateTimeValue | None = None
    expires_at: DateTimeValue | None = None

    @field_validator(*_NOT_NULLABLE, mode="before")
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

# The output fields that hold a date-time in the model and a formatted string in the response.
_DATETIME_FIELDS = frozenset(
    {
        "publish_at",
        "expires_at",
        "published_at",
        "withdrawn_at",
        "created_at",
        "closed_at",
        "first_reply_at",
        "due_at",
        "read_at",
    }
)


def _dt(value: datetime.datetime | None) -> str | None:
    return None if value is None else format_datetime(value)


def _convert(model: type[BaseModel], row: object, **overrides: Any) -> dict[str, Any]:
    """The values of the output fields that the row has, with date-times formatted; ``overrides`` win.

    Output fields that the row does not have and that are not overridden are left out (they have defaults)."""
    values: dict[str, Any] = {}
    for name in model.model_fields:
        if name in overrides:
            values[name] = overrides[name]
        elif hasattr(row, name):
            value = getattr(row, name)
            values[name] = _dt(value) if name in _DATETIME_FIELDS else value
    return values


class AnnouncementOut(BaseModel):
    id: int
    title: str
    body: str
    branch_id: int | None
    audience: list[str]
    priority: str
    pinned: bool
    publish_at: str
    expires_at: str | None
    status: str
    published_at: str | None
    withdrawn_at: str | None
    live: bool
    scheduled: bool
    # Only for members: left out of the response when not set.
    read: bool | None = None


def announcement_out(a: Announcement, now: datetime.datetime, *, read: bool | None = None) -> AnnouncementOut:
    overrides: dict[str, Any] = {"audience": list(a.audience), "live": a.is_live(now), "scheduled": a.is_scheduled(now)}
    if read is not None:
        overrides["read"] = read
    return AnnouncementOut(**_convert(AnnouncementOut, a, **overrides))


class FeedPage(BaseModel):
    items: list[AnnouncementOut]
    page: int
    page_size: int
    total: int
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
    created_at: str
    read_at: str | None


def message_out(m: Message) -> MessageOut:
    return MessageOut(**_convert(MessageOut, m))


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
    due_at: str | None
    close_reason: str | None
    rating: int | None
    created_at: str
    closed_at: str | None
    first_reply_at: str | None
    last_message_at: str | None
    unread: int
    is_overdue: bool
    overdue_by_hours: int | None
    # Only for staff and in a single thread: left out of the response when not set.
    member: ThreadMemberOut | None = None
    loan: ThreadLoanOut | None = None
    fee: ThreadFeeOut | None = None
    messages: list[MessageOut] | None = None


def thread_out(
    t: Thread, *, last_message_at: datetime.datetime | None, unread: int, now: datetime.datetime
) -> ThreadOut:
    overdue = t.is_overdue(now)
    hours = int((now - t.due_at).total_seconds() // 3600) if overdue else None
    return ThreadOut(
        **_convert(
            ThreadOut,
            t,
            last_message_at=_dt(last_message_at),
            unread=unread,
            is_overdue=overdue,
            overdue_by_hours=hours,
        )
    )


class ProcessOut(BaseModel):
    announcements_released: int
    threads_closed: int


class MessagesSummaryOut(BaseModel):
    unread_announcements: int
    open_threads: int
    unread_replies: int


# One integer field for each category, in the order of ``CATEGORIES``.
ByCategoryOut = create_model("ByCategoryOut", __module__=__name__, **{c: (int, ...) for c in CATEGORIES})


class AnnouncementsReportOut(BaseModel):
    published: int
    important: int
    reads: int


class MessagingReportOut(BaseModel):
    threads: int
    by_category: ByCategoryOut
    answered: int
    average_first_reply_hours: str | None
    overdue_now: int
    closed: int
    average_rating: str | None
    announcements: AnnouncementsReportOut
