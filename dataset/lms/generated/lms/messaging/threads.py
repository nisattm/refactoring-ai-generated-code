"""Threads and messages: write, reply, assign, close, reopen and rate."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any, TypedDict

import sqlalchemy as sa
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
from lms.messaging.auditing import record_event
from lms.messaging.common import ensure_branch_active, get_or_404
from lms.messaging.models import (
    AUTHOR_MEMBER,
    AUTHOR_STAFF,
    CLOSE_MEMBER_REQUEST,
    CLOSE_STAFF_REQUEST,
    THREAD_ANSWERED,
    THREAD_CLOSED,
    THREAD_OPEN,
    Message,
    Side,
    Thread,
)
from lms.messaging.rules import (
    ASSIGNEE_ROLES,
    DAILY_MESSAGE_LIMIT,
    REOPEN_ALLOWED_REASONS,
    REOPEN_DAYS,
    RESPONSE_WORKING_DAYS,
    ROLE_MEMBER,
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
from lms.messaging.usage import close_thread, open_thread_count, scalar_count, unread_conditions
from lms.notifications.service import notify_message_reply


class ThreadData(TypedDict):
    """The checked request data of a new thread."""

    branch_id: int
    subject: str
    category: str
    loan_id: int | None
    fee_id: int | None
    body: str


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


# --- helpers ------------------------------------------------------------------------------------


def get_thread_or_404(db: Session, thread_id: int) -> Thread:
    return get_or_404(db, Thread, thread_id, "thread")


def _event(
    db: Session, now: datetime.datetime, actor_user_id: int | None, event: str, thread_id: int, details: dict[str, Any]
) -> None:
    record_event(db, now, actor_user_id, event, "thread", thread_id, details)


def due_at_for(now: datetime.datetime, holidays: Container[datetime.date]) -> datetime.datetime:
    """The same time of day, ``RESPONSE_WORKING_DAYS`` working days later."""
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
    _event(
        db,
        now,
        actor_user_id,
        "thread_message_added",
        message.thread_id,
        {"message_id": message.id, "author": message.author, "internal": message.internal},
    )


# --- create -------------------------------------------------------------------------------------


def _check_category_references(data: ThreadData) -> None:
    """A loan needs the category ``loan`` and a fee needs the category ``fee`` (``422``)."""
    if data["loan_id"] is not None and data["category"] != "loan":
        raise ValidationFailed.single("loan_id", "loan_id needs the category loan")
    if data["fee_id"] is not None and data["category"] != "fee":
        raise ValidationFailed.single("fee_id", "fee_id needs the category fee")


def _load_references(db: Session, data: ThreadData) -> tuple[Branch, Loan | None, Fee | None]:
    """The branch, loan and fee of the request; one that does not exist is ``404``."""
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
    """The member is not passive, the branch is active, the thread limit is not reached, loan and fee are own."""
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    ensure_branch_active(branch, "branch_id")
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
    """Open a thread of the member with its first message."""
    _check_category_references(data)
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
    return scalar_count(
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
    """A message of the member; it reopens an answered thread."""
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
    """A message of staff; a reply that is not an internal note answers the thread and notifies the member."""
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
    """Add a message to a thread that is not closed; ``internal`` only counts for staff."""
    if thread.status == THREAD_CLOSED:
        raise _closed_error(thread)
    if user.role == ROLE_MEMBER:
        message = _member_reply(db, now, holidays, user, thread, body)
    else:
        message = _staff_reply(db, now, user, thread, body, internal)
    _message_audit(db, now, user.id, message)
    return message


# --- assign, close, reopen, rate ----------------------------------------------------------------


def assign(db: Session, now: datetime.datetime, actor: User, thread: Thread, user_id: int | None) -> Thread:
    """Assign the thread to an active librarian or admin, or remove the assignee (``None``)."""
    if user_id is not None:
        assignee = db.get(User, user_id)
        if assignee is None or not assignee.is_active or assignee.role not in ASSIGNEE_ROLES:
            raise ValidationFailed.single(
                "user_id", f"user_id must be an active {' or '.join(ASSIGNEE_ROLES)} user"
            )
    if thread.status == THREAD_CLOSED:
        raise _closed_error(thread)
    old = thread.assigned_to
    thread.assigned_to = user_id
    _event(db, now, actor.id, "thread_assigned", thread.id, {"assigned_to": {"old": old, "new": user_id}})
    return thread


def close(db: Session, now: datetime.datetime, actor: User, thread: Thread) -> Thread:
    """Close the thread at the request of the member or of staff."""
    if thread.status == THREAD_CLOSED:
        raise _closed_error(thread)
    reason = CLOSE_MEMBER_REQUEST if actor.role == ROLE_MEMBER else CLOSE_STAFF_REQUEST
    close_thread(db, now, actor.id, thread, reason)
    return thread


def reopen(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    actor: User,
    thread: Thread,
) -> Thread:
    """Reopen a thread that was closed on request or for inactivity, within ``REOPEN_DAYS`` days."""
    if thread.status != THREAD_CLOSED:
        raise _not_closed_error(thread)
    if (
        thread.close_reason not in REOPEN_ALLOWED_REASONS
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
    """Rate a closed thread that has a staff reply; once only."""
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
# The public functions take ``staff: bool`` (the callers outside this module pass it); inside, the
# viewer is a ``Side``.


def _viewer(staff: bool) -> Side:
    return Side.STAFF if staff else Side.MEMBER


def _visible(side: Side) -> list[Any]:
    """Internal notes are never visible to members."""
    return [] if side is Side.STAFF else [Message.internal.is_(False)]


def _unread_clause(thread_id: int, side: Side) -> sa.ColumnElement[bool]:
    """Messages of the thread from the other side of ``side`` that are not read yet."""
    return sa.and_(Message.thread_id == thread_id, *unread_conditions(side.other.author))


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
    """The threads, newest last message first, then ``id`` descending."""
    last = (
        sa.select(sa.func.max(Message.created_at))
        .where(Message.thread_id == Thread.id, *_visible(_viewer(staff)))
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
    if overdue is not None:
        is_overdue = Thread.overdue_clause(now)
        stmt = stmt.where(is_overdue if overdue else sa.not_(is_overdue))
    return stmt


def _last_message_at(db: Session, thread_id: int, side: Side) -> datetime.datetime | None:
    return db.scalar(
        sa.select(sa.func.max(Message.created_at)).where(Message.thread_id == thread_id, *_visible(side))
    )


def _unread(db: Session, thread_id: int, side: Side) -> int:
    """Messages of the other side without ``read_at``; internal notes never count."""
    return scalar_count(
        db, sa.select(sa.func.count()).select_from(Message).where(_unread_clause(thread_id, side))
    )


def mark_read(db: Session, now: datetime.datetime, thread: Thread, staff: bool) -> None:
    """The other side's messages are read."""
    db.execute(sa.update(Message).where(_unread_clause(thread.id, _viewer(staff))).values(read_at=now))
    db.flush()


def _staff_details(db: Session, thread: Thread) -> dict[str, Any]:
    """The member, loan and fee of the thread for staff; the ones that exist."""
    details: dict[str, Any] = {}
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
    """The messages of the thread that the viewer sees, oldest first."""
    messages = db.scalars(
        sa.select(Message)
        .where(Message.thread_id == thread.id, *_visible(side))
        .order_by(Message.created_at, Message.id)
    ).all()
    return [message_out(m) for m in messages]


def to_out(
    db: Session, now: datetime.datetime, thread: Thread, *, staff: bool, with_messages: bool = False
) -> ThreadOut:
    """The thread as the viewer sees it; staff also get member, loan and fee; the messages on request."""
    side = _viewer(staff)
    result = thread_out(
        thread,
        last_message_at=_last_message_at(db, thread.id, side) or thread.created_at,
        unread=_unread(db, thread.id, side),
        now=now,
    )
    if staff:
        for name, value in _staff_details(db, thread).items():
            setattr(result, name, value)
    if with_messages:
        result.messages = _messages(db, thread, side)
    return result
