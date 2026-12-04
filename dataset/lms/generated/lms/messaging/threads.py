"""Threads and messages: write, reply, assign, close, reopen, rate and read."""

from __future__ import annotations

import datetime
import enum
from collections.abc import Container
from typing import Any, TypedDict

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.calendar import add_working_days
from lms.core.clock import LOCAL_TZ
from lms.core.errors import Conflict, ValidationFailed, reference_not_found
from lms.core.money import format_amount
from lms.fines.models import Fee
from lms.loans.models import Loan
from lms.members.models import Member
from lms.messaging.common import get_or_404, require_branch_active
from lms.messaging.models import (
    AUTHOR_MEMBER,
    AUTHOR_STAFF,
    CATEGORY_FEE,
    CATEGORY_LOAN,
    CLOSE_MEMBER_REQUEST,
    CLOSE_STAFF_REQUEST,
    THREAD_ANSWERED,
    THREAD_CLOSED,
    THREAD_OPEN,
    Message,
    Thread,
)
from lms.messaging.rules import (
    ASSIGNEE_ROLES,
    DAILY_MESSAGE_LIMIT,
    MEMBER_ROLE,
    REOPEN_DAYS,
    REOPEN_REASONS,
    RESPONSE_WORKING_DAYS,
    THREAD_LIMIT,
)
from lms.messaging.schemas import (
    MessageOut,
    ThreadFeeOut,
    ThreadLoanOut,
    ThreadMemberOut,
    ThreadOut,
    message_out,
    thread_out,
)
from lms.messaging.support import count, record_event, where_flag
from lms.messaging.usage import close_thread, open_thread_count, unread_messages_of
from lms.notifications.service import notify_message_reply


class ThreadData(TypedDict):
    """The body of a request to open a thread (``ThreadCreateIn.model_dump()``)."""

    branch_id: int
    subject: str
    category: str
    loan_id: int | None
    fee_id: int | None
    body: str


class Side(enum.Enum):
    """The side of a thread that looks at it; the value is the author name of the messages of that side."""

    MEMBER = AUTHOR_MEMBER
    STAFF = AUTHOR_STAFF


def _side(staff: bool) -> Side:
    return Side.STAFF if staff else Side.MEMBER


def _other_side(side: Side) -> str:
    """The author name of the side that is not ``side``."""
    return AUTHOR_MEMBER if side is Side.STAFF else AUTHOR_STAFF


# --- errors -------------------------------------------------------------------------------------


def _closed_error(thread: Thread) -> Conflict:
    return Conflict("The thread is closed", code="THREAD_CLOSED", details={"id": thread.id})


def _not_closed_error(thread: Thread) -> Conflict:
    return Conflict("The thread is not closed", code="THREAD_NOT_CLOSED", details={"status": thread.status})


def _limit_error() -> Conflict:
    return Conflict(
        "The member has too many threads that are not closed",
        code="THREAD_LIMIT_REACHED",
        details={"limit": THREAD_LIMIT},
    )


def get_thread_or_404(db: Session, thread_id: int) -> Thread:
    return get_or_404(db, Thread, thread_id, "thread")


def _event(
    db: Session, now: datetime.datetime, actor_user_id: int | None, event: str, thread_id: int, details: dict[str, Any]
) -> None:
    record_event(db, now, actor_user_id, event, "thread", thread_id, details)


def due_at_for(now: datetime.datetime, holidays: Container[datetime.date]) -> datetime.datetime:
    """The response deadline: the same time of day, ``RESPONSE_WORKING_DAYS`` working days later."""
    day = add_working_days(now.date(), RESPONSE_WORKING_DAYS, holidays)
    return datetime.datetime.combine(day, now.timetz())


def _add_message(
    db: Session, now: datetime.datetime, thread: Thread, author: str, user_id: int | None, body: str, internal: bool
) -> Message:
    message = Message(
        thread_id=thread.id, author=author, user_id=user_id, body=body, internal=internal, created_at=now
    )
    db.add(message)
    db.flush()
    return message


def _message_audit(db: Session, now: datetime.datetime, actor_user_id: int | None, message: Message) -> None:
    details = {"message_id": message.id, "author": message.author, "internal": message.internal}
    _event(db, now, actor_user_id, "thread_message_added", message.thread_id, details)


# --- write --------------------------------------------------------------------------------------


def _check_references_match_category(data: ThreadData) -> None:
    """A loan needs the category ``loan`` and a fee needs the category ``fee``."""
    if data["loan_id"] is not None and data["category"] != CATEGORY_LOAN:
        raise ValidationFailed.single("loan_id", "loan_id needs the category loan")
    if data["fee_id"] is not None and data["category"] != CATEGORY_FEE:
        raise ValidationFailed.single("fee_id", "fee_id needs the category fee")


def _load_references(db: Session, data: ThreadData) -> tuple[Branch, Loan | None, Fee | None]:
    """The branch, the loan and the fee of the request; one that does not exist is ``404``."""
    branch = db.get(Branch, data["branch_id"])
    if branch is None:
        raise reference_not_found("branch_id", data["branch_id"])
    loan = db.get(Loan, data["loan_id"]) if data["loan_id"] is not None else None
    if data["loan_id"] is not None and loan is None:
        raise reference_not_found("loan_id", data["loan_id"])
    fee = db.get(Fee, data["fee_id"]) if data["fee_id"] is not None else None
    if data["fee_id"] is not None and fee is None:
        raise reference_not_found("fee_id", data["fee_id"])
    return branch, loan, fee


def _check_can_create(db: Session, member: Member, branch: Branch, loan: Loan | None, fee: Fee | None) -> None:
    """The member is not passive, the branch is active, the thread limit is not reached and the loan and the fee
    are the member's own (checked in this order)."""
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    require_branch_active(branch, "branch_id")
    if open_thread_count(db, member.id) >= THREAD_LIMIT:
        raise _limit_error()
    if loan is not None and loan.member_id != member.id:
        raise Conflict("The loan is not a loan of the member", code="NOT_OWN_RECORD", details={"field": "loan_id"})
    if fee is not None and fee.member_id != member.id:
        raise Conflict("The fee is not a fee of the member", code="NOT_OWN_RECORD", details={"field": "fee_id"})


def create_thread(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    user: User,
    member: Member,
    data: ThreadData,
) -> Thread:
    """Open a thread with its first message. The checks run in this order: the loan and the fee fit the category,
    the references exist, then the member, the branch, the thread limit and the ownership of the loan and the fee."""
    _check_references_match_category(data)
    branch, loan, fee = _load_references(db, data)
    _check_can_create(db, member, branch, loan, fee)

    thread = Thread(
        member_id=member.id,
        branch_id=branch.id,
        subject=data["subject"],
        category=data["category"],
        loan_id=data["loan_id"],
        fee_id=data["fee_id"],
        status=THREAD_OPEN,
        due_at=due_at_for(now, holidays),
        created_at=now,
    )
    db.add(thread)
    db.flush()
    _add_message(db, now, thread, AUTHOR_MEMBER, user.id, data["body"], False)
    _event(
        db,
        now,
        user.id,
        "thread_created",
        thread.id,
        {
            "member_id": member.id,
            "branch_id": branch.id,
            "subject": thread.subject,
            "category": thread.category,
            "loan_id": thread.loan_id,
            "fee_id": thread.fee_id,
        },
    )
    return thread


# --- reply --------------------------------------------------------------------------------------


def _member_messages_today(db: Session, now: datetime.datetime, thread_id: int) -> int:
    start = datetime.datetime.combine(now.date(), datetime.time.min, LOCAL_TZ)
    end = start + datetime.timedelta(days=1)
    return count(
        db,
        sa.select(sa.func.count())
        .select_from(Message)
        .where(
            Message.thread_id == thread_id,
            Message.author == AUTHOR_MEMBER,
            Message.created_at >= start,
            Message.created_at < end,
        ),
    )


def _member_reply(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], user: User, thread: Thread, body: str
) -> Message:
    """A message of the member, within the daily limit. It reopens an ``answered`` thread with a new deadline."""
    if _member_messages_today(db, now, thread.id) >= DAILY_MESSAGE_LIMIT:
        raise Conflict(
            "Too many messages in this thread today",
            code="MESSAGE_LIMIT_REACHED",
            details={"limit": DAILY_MESSAGE_LIMIT},
        )
    message = _add_message(db, now, thread, AUTHOR_MEMBER, user.id, body, False)
    if thread.status == THREAD_ANSWERED:
        thread.status = THREAD_OPEN
        thread.due_at = due_at_for(now, holidays)
    return message


def _staff_reply(db: Session, now: datetime.datetime, user: User, thread: Thread, body: str, internal: bool) -> Message:
    """A message of staff. A reply that is not an internal note answers the thread and notifies the member."""
    message = _add_message(db, now, thread, AUTHOR_STAFF, user.id, body, internal)
    if not internal:
        thread.status = THREAD_ANSWERED
        if thread.first_reply_at is None:
            thread.first_reply_at = now
        thread.due_at = None
        if thread.assigned_to is None:
            thread.assigned_to = user.id
        notify_message_reply(db, now, thread.member_id, thread.subject, thread_id=thread.id)
    return message


def reply(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    user: User,
    thread: Thread,
    body: str,
    internal: bool,
) -> Message:
    """Add a message to a thread that is not closed, as a member or as staff according to the role of ``user``."""
    if thread.status == THREAD_CLOSED:
        raise _closed_error(thread)
    if user.role == MEMBER_ROLE:
        message = _member_reply(db, now, holidays, user, thread, body)
    else:
        message = _staff_reply(db, now, user, thread, body, internal)
    _message_audit(db, now, user.id, message)
    return message


# --- assign, close, reopen, rate ----------------------------------------------------------------


def assign(db: Session, now: datetime.datetime, actor: User, thread: Thread, user_id: int | None) -> Thread:
    """Assign a thread that is not closed to an active librarian or admin, or to nobody (``None``)."""
    if user_id is not None:
        assignee = db.get(User, user_id)
        if assignee is None or not assignee.is_active or assignee.role not in ASSIGNEE_ROLES:
            raise ValidationFailed.single("user_id", "user_id must be an active librarian or admin user")
    if thread.status == THREAD_CLOSED:
        raise _closed_error(thread)
    old = thread.assigned_to
    thread.assigned_to = user_id
    _event(db, now, actor.id, "thread_assigned", thread.id, {"assigned_to": {"old": old, "new": user_id}})
    return thread


def close(db: Session, now: datetime.datetime, actor: User, thread: Thread) -> Thread:
    """Close a thread at the request of the member or of staff."""
    if thread.status == THREAD_CLOSED:
        raise _closed_error(thread)
    reason = CLOSE_MEMBER_REQUEST if actor.role == MEMBER_ROLE else CLOSE_STAFF_REQUEST
    close_thread(db, now, actor.id, thread, reason)
    return thread


def reopen(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], actor: User, thread: Thread
) -> Thread:
    """Reopen a thread within ``REOPEN_DAYS`` days of its closing, unless it was closed for another reason than a
    request or inactivity. The member must be below the thread limit."""
    if thread.status != THREAD_CLOSED:
        raise _not_closed_error(thread)
    if (
        thread.close_reason not in REOPEN_REASONS
        or thread.closed_at is None
        or now > thread.closed_at + datetime.timedelta(days=REOPEN_DAYS)
    ):
        raise Conflict(
            "The thread cannot be reopened",
            code="THREAD_REOPEN_NOT_ALLOWED",
            details={"close_reason": thread.close_reason},
        )
    if open_thread_count(db, thread.member_id) >= THREAD_LIMIT:
        raise _limit_error()
    thread.status = THREAD_OPEN
    thread.due_at = due_at_for(now, holidays)
    thread.close_reason = None
    thread.closed_at = None
    _event(db, now, actor.id, "thread_reopened", thread.id, {"member_id": thread.member_id})
    return thread


def rate(db: Session, now: datetime.datetime, actor: User, thread: Thread, rating: int) -> Thread:
    """Rate a closed thread that has a staff reply and no rating yet."""
    if thread.status != THREAD_CLOSED:
        raise _not_closed_error(thread)
    if thread.rating is not None:
        raise Conflict("The thread is already rated", code="ALREADY_RATED", details={"rating": thread.rating})
    replied = db.scalar(
        sa.select(Message.id)
        .where(Message.thread_id == thread.id, Message.author == AUTHOR_STAFF, Message.internal.is_(False))
        .limit(1)
    )
    if replied is None:
        raise Conflict("The thread has no staff reply to rate", code="NOTHING_TO_RATE")
    thread.rating = rating
    _event(db, now, actor.id, "thread_rated", thread.id, {"rating": rating})
    return thread


# --- reading ------------------------------------------------------------------------------------


def _visible(side: Side) -> list[Any]:
    """Internal notes are never visible to members."""
    return [] if side is Side.STAFF else [Message.internal.is_(False)]


def _unread_clause(thread_id: int, side: Side) -> sa.ColumnElement[bool]:
    """The messages of the thread that the other side wrote and ``side`` has not read."""
    return sa.and_(Message.thread_id == thread_id, *unread_messages_of(_other_side(side)))


def list_stmt(
    now: datetime.datetime,
    *,
    staff: bool,
    member_id: int | None = None,
    status: str | None = None,
    branch_id: int | None = None,
    assigned_to: int | None = None,
    category: str | None = None,
    overdue: bool | None = None,
) -> sa.Select[tuple[Thread]]:
    """The threads, newest last message first, then ``id`` descending; members do not see internal notes."""
    last = (
        sa.select(sa.func.max(Message.created_at))
        .where(Message.thread_id == Thread.id, *_visible(_side(staff)))
        .correlate(Thread)
        .scalar_subquery()
    )
    stmt = sa.select(Thread).order_by(sa.func.coalesce(last, Thread.created_at).desc(), Thread.id.desc())
    if member_id is not None:
        stmt = stmt.where(Thread.member_id == member_id)
    if status is not None:
        stmt = stmt.where(Thread.status == status)
    if branch_id is not None:
        stmt = stmt.where(Thread.branch_id == branch_id)
    if assigned_to is not None:
        stmt = stmt.where(Thread.assigned_to == assigned_to)
    if category is not None:
        stmt = stmt.where(Thread.category == category)
    return where_flag(stmt, Thread.overdue_clause(now), overdue)


def _last_message_at(db: Session, thread_id: int, side: Side) -> datetime.datetime | None:
    return db.scalar(sa.select(sa.func.max(Message.created_at)).where(Message.thread_id == thread_id, *_visible(side)))


def _unread(db: Session, thread_id: int, side: Side) -> int:
    """Messages of the other side without ``read_at``; internal notes never count."""
    return count(db, sa.select(sa.func.count()).select_from(Message).where(_unread_clause(thread_id, side)))


def mark_read(db: Session, now: datetime.datetime, thread: Thread, staff: bool) -> None:
    """The other side's messages are read."""
    db.execute(sa.update(Message).where(_unread_clause(thread.id, _side(staff))).values(read_at=now))
    db.flush()


def _staff_details(db: Session, thread: Thread) -> dict[str, BaseModel]:
    """The member, the loan and the fee of a thread, for the staff view; the ones that do not exist are left out."""
    details: dict[str, BaseModel] = {}
    member = db.get(Member, thread.member_id)
    if member is not None:
        details["member"] = ThreadMemberOut(
            id=member.id,
            member_no=member.member_no,
            full_name=member.full_name,
            membership_type=member.membership_type,
        )
    loan = db.get(Loan, thread.loan_id) if thread.loan_id is not None else None
    if loan is not None:
        details["loan"] = ThreadLoanOut(id=loan.id, status=loan.status, due_date=loan.due_date)
    fee = db.get(Fee, thread.fee_id) if thread.fee_id is not None else None
    if fee is not None:
        details["fee"] = ThreadFeeOut(id=fee.id, kind=fee.kind, amount=format_amount(fee.amount), status=fee.status)
    return details


def _messages(db: Session, thread: Thread, side: Side) -> list[MessageOut]:
    """The messages of the thread that ``side`` may see, oldest first."""
    messages = db.scalars(
        sa.select(Message)
        .where(Message.thread_id == thread.id, *_visible(side))
        .order_by(Message.created_at, Message.id)
    ).all()
    return [message_out(m) for m in messages]


def to_out(
    db: Session, now: datetime.datetime, thread: Thread, *, staff: bool, with_messages: bool = False
) -> ThreadOut:
    """The response for a thread as seen by a member or by staff. Staff also get the member, the loan and the fee."""
    side = _side(staff)
    last_message_at = _last_message_at(db, thread.id, side) or thread.created_at
    unread = _unread(db, thread.id, side)
    optional: dict[str, Any] = _staff_details(db, thread) if staff else {}
    if with_messages:
        optional["messages"] = _messages(db, thread, side)
    return thread_out(thread, last_message_at=last_message_at, unread=unread, now=now, **optional)
