"""Announcement and message thread endpoints (section 35.2)."""

from __future__ import annotations

import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request
from sqlalchemy.orm import Session

from lms.api.common import (
    UNSET_ROUTE,
    MemberOnly,
    PositiveId,
    is_member,
    not_found,
    now_of,
    own_member,
    paginate_mapped,
    settings_of,
)
from lms.auth.deps import AnyUser, Principal, StaffOnly
from lms.core.db import SessionDep
from lms.core.errors import Forbidden, ValidationFailed
from lms.core.pagination import Page, PageDep, PageParams, paginate, paginate_sequence
from lms.members.models import Member
from lms.messaging import announcements, process, threads, usage
from lms.messaging.models import Announcement, Thread
from lms.messaging.schemas import (
    AnnouncementCreateIn,
    AnnouncementOut,
    AnnouncementPatchIn,
    AnnouncementStatus,
    AssignIn,
    Category,
    FeedPage,
    MessageIn,
    MessageOut,
    ProcessOut,
    RateIn,
    ReadOut,
    StatsOut,
    ThreadCreateIn,
    ThreadOut,
    ThreadStatus,
    message_out,
)

router = APIRouter(tags=["messaging"])

AnnouncementId = PositiveId
ThreadId = PositiveId

OWN_THREADS_ONLY = "Only your own threads can be accessed"


# --- announcements ------------------------------------------------------------------------------


def _visible_to_member(announcement: Announcement, member: Member, now: datetime.datetime) -> None:
    """An announcement that a member cannot see does not exist for them (404)."""
    if not announcements.member_visible(announcement, member, now):
        raise not_found("announcement", announcement.id)


def _member_feed(
    db: Session, now: datetime.datetime, principal: Principal, page: PageParams
) -> FeedPage:
    """The live announcements of a member's feed, with the number of unread ones."""
    member = own_member(db, principal)
    feed = usage.live_for_member(db, now, member)
    seen = usage.read_ids(db, member.id)
    chunk = paginate_sequence(feed, page)
    return paginate_mapped(
        chunk,
        lambda items: [announcements.member_out(db, now, a, a.id in seen) for a in items],
        page_type=FeedPage,
        unread=sum(1 for a in feed if a.id not in seen),
    )


def _staff_announcements(
    db: Session,
    now: datetime.datetime,
    page: PageParams,
    *,
    status: AnnouncementStatus | None,
    branch_id: int | None,
    live: bool | None,
    scheduled: bool | None,
) -> Page[AnnouncementOut]:
    stmt = announcements.list_stmt(now, status=status, branch_id=branch_id, live=live, scheduled=scheduled)
    return paginate(db, stmt, page, lambda a: announcements.announcement_out(a, now))


@router.post("/announcements", response_model=AnnouncementOut, status_code=201, **UNSET_ROUTE)
def create_announcement(
    body: AnnouncementCreateIn, request: Request, db: SessionDep, staff: StaffOnly
) -> AnnouncementOut:
    now = now_of(request)
    announcement = announcements.create_announcement(db, now, staff.user, body.model_dump())
    return announcements.announcement_out(announcement, now)


@router.get("/announcements", response_model=FeedPage | Page[AnnouncementOut], **UNSET_ROUTE)
def list_announcements(
    request: Request,
    db: SessionDep,
    principal: AnyUser,
    page: PageDep,
    status: Annotated[AnnouncementStatus | None, Query()] = None,
    branch_id: Annotated[int | None, Query()] = None,
    live: Annotated[bool | None, Query()] = None,
    scheduled: Annotated[bool | None, Query()] = None,
) -> FeedPage | Page[AnnouncementOut]:
    now = now_of(request)
    if is_member(principal):
        return _member_feed(db, now, principal, page)
    return _staff_announcements(db, now, page, status=status, branch_id=branch_id, live=live, scheduled=scheduled)


@router.get("/announcements/{announcement_id}", response_model=AnnouncementOut, **UNSET_ROUTE)
def get_announcement(
    announcement_id: AnnouncementId, request: Request, db: SessionDep, principal: AnyUser
) -> AnnouncementOut:
    now = now_of(request)
    announcement = announcements.get_announcement_or_404(db, announcement_id)
    if not is_member(principal):
        return announcements.announcement_out(announcement, now)
    member = own_member(db, principal)
    _visible_to_member(announcement, member, now)
    announcements.mark_read(db, now, announcement, member)
    return announcements.member_out(db, now, announcement, True)


@router.patch("/announcements/{announcement_id}", response_model=AnnouncementOut, **UNSET_ROUTE)
def update_announcement(
    announcement_id: AnnouncementId,
    body: AnnouncementPatchIn,
    request: Request,
    db: SessionDep,
    staff: StaffOnly,
) -> AnnouncementOut:
    now = now_of(request)
    announcement = announcements.get_announcement_or_404(db, announcement_id)
    fields = {name: getattr(body, name) for name in body.model_fields_set}
    announcements.update_announcement(db, now, staff.user, announcement, fields)
    return announcements.announcement_out(announcement, now)


@router.post("/announcements/{announcement_id}/publish", response_model=AnnouncementOut, **UNSET_ROUTE)
def publish_announcement(
    announcement_id: AnnouncementId, request: Request, db: SessionDep, staff: StaffOnly
) -> AnnouncementOut:
    now = now_of(request)
    announcement = announcements.get_announcement_or_404(db, announcement_id)
    announcements.publish(db, now, staff.user, announcement)
    return announcements.announcement_out(announcement, now)


@router.post("/announcements/{announcement_id}/withdraw", response_model=AnnouncementOut, **UNSET_ROUTE)
def withdraw_announcement(
    announcement_id: AnnouncementId, request: Request, db: SessionDep, staff: StaffOnly
) -> AnnouncementOut:
    now = now_of(request)
    announcement = announcements.get_announcement_or_404(db, announcement_id)
    announcements.withdraw(db, now, staff.user, announcement)
    return announcements.announcement_out(announcement, now)


@router.post("/announcements/{announcement_id}/read", response_model=ReadOut)
def read_announcement(
    announcement_id: AnnouncementId, request: Request, db: SessionDep, principal: MemberOnly
) -> ReadOut:
    now = now_of(request)
    announcement = announcements.get_announcement_or_404(db, announcement_id)
    member = own_member(db, principal)
    _visible_to_member(announcement, member, now)
    return announcements.read_out(announcement, announcements.mark_read(db, now, announcement, member))


@router.get("/announcements/{announcement_id}/stats", response_model=StatsOut)
def announcement_stats(announcement_id: AnnouncementId, db: SessionDep, _: StaffOnly) -> StatsOut:
    return announcements.stats(db, announcements.get_announcement_or_404(db, announcement_id))


# --- threads ------------------------------------------------------------------------------------


def _is_foreign_thread(principal: Principal, thread: Thread) -> bool:
    return is_member(principal) and thread.member_id != principal.user.member_id


def _thread_for(db: Session, thread_id: int, principal: Principal) -> Thread:
    """LIB-AUTH-25: a member's access to another member's thread is ``403``."""
    thread = threads.get_thread_or_404(db, thread_id)
    if _is_foreign_thread(principal, thread):
        raise Forbidden(OWN_THREADS_ONLY)
    return thread


def _readable_thread_for(db: Session, thread_id: int, principal: Principal) -> Thread:
    """LIB-AUTH-25: reading another member's thread is ``404`` (LIB-MSG-17)."""
    thread = threads.get_thread_or_404(db, thread_id)
    if _is_foreign_thread(principal, thread):
        raise not_found("thread", thread_id)
    return thread


def _parse_assignee(assigned_to: str | None, user_id: int) -> int | None:
    """The user id of the ``assigned_to`` filter: a number, or ``me`` for the requesting user."""
    if assigned_to is None:
        return None
    if assigned_to == "me":
        return user_id
    try:
        return int(assigned_to)
    except ValueError:
        raise ValidationFailed.single("assigned_to", 'assigned_to must be a user id or "me"') from None


def _member_threads(
    db: Session,
    now: datetime.datetime,
    principal: Principal,
    page: PageParams,
    status: ThreadStatus | None,
) -> Page[ThreadOut]:
    own = own_member(db, principal)
    stmt = threads.list_stmt(now, staff=False, member_id=own.id, status=status)
    return paginate(db, stmt, page, lambda t: threads.to_out(db, now, t, staff=False))


def _staff_threads(
    db: Session,
    now: datetime.datetime,
    principal: Principal,
    page: PageParams,
    *,
    status: ThreadStatus | None,
    branch_id: int | None,
    assigned_to: str | None,
    category: Category | None,
    overdue: bool | None,
    member_id: int | None,
) -> Page[ThreadOut]:
    stmt = threads.list_stmt(
        now,
        staff=True,
        member_id=member_id,
        status=status,
        branch_id=branch_id,
        assigned_to=_parse_assignee(assigned_to, principal.user.id),
        category=category,
        overdue=overdue,
    )
    return paginate(db, stmt, page, lambda t: threads.to_out(db, now, t, staff=True))


@router.post("/threads", response_model=ThreadOut, status_code=201, **UNSET_ROUTE)
def create_thread(body: ThreadCreateIn, request: Request, db: SessionDep, principal: MemberOnly) -> ThreadOut:
    now = now_of(request)
    member = own_member(db, principal)
    thread = threads.create_thread(db, now, settings_of(request).holidays, principal.user, member, body.model_dump())
    return threads.to_out(db, now, thread, staff=False, with_messages=True)


@router.get("/threads", response_model=Page[ThreadOut], **UNSET_ROUTE)
def list_threads(
    request: Request,
    db: SessionDep,
    principal: AnyUser,
    page: PageDep,
    status: Annotated[ThreadStatus | None, Query()] = None,
    branch_id: Annotated[int | None, Query()] = None,
    assigned_to: Annotated[str | None, Query()] = None,
    category: Annotated[Category | None, Query()] = None,
    overdue: Annotated[bool | None, Query()] = None,
    member_id: Annotated[int | None, Query()] = None,
) -> Page[ThreadOut]:
    now = now_of(request)
    if is_member(principal):
        return _member_threads(db, now, principal, page, status)
    return _staff_threads(
        db,
        now,
        principal,
        page,
        status=status,
        branch_id=branch_id,
        assigned_to=assigned_to,
        category=category,
        overdue=overdue,
        member_id=member_id,
    )


@router.get("/threads/{thread_id}", response_model=ThreadOut, **UNSET_ROUTE)
def get_thread(thread_id: ThreadId, request: Request, db: SessionDep, principal: AnyUser) -> ThreadOut:
    now = now_of(request)
    thread = _readable_thread_for(db, thread_id, principal)
    staff = not is_member(principal)
    threads.mark_read(db, now, thread, staff)
    return threads.to_out(db, now, thread, staff=staff, with_messages=True)


@router.post("/threads/{thread_id}/messages", response_model=MessageOut, status_code=201)
def add_message(
    thread_id: ThreadId, body: MessageIn, request: Request, db: SessionDep, principal: AnyUser
) -> MessageOut:
    if is_member(principal) and body.internal:
        raise ValidationFailed.single("internal", "members cannot send internal notes")
    thread = _thread_for(db, thread_id, principal)
    message = threads.reply(
        db, now_of(request), settings_of(request).holidays, principal.user, thread, body.body, body.internal
    )
    return message_out(message)


@router.post("/threads/{thread_id}/assign", response_model=ThreadOut, **UNSET_ROUTE)
def assign_thread(
    thread_id: ThreadId, body: AssignIn, request: Request, db: SessionDep, staff: StaffOnly
) -> ThreadOut:
    now = now_of(request)
    thread = threads.get_thread_or_404(db, thread_id)
    threads.assign(db, now, staff.user, thread, body.user_id)
    return threads.to_out(db, now, thread, staff=True)


@router.post("/threads/{thread_id}/close", response_model=ThreadOut, **UNSET_ROUTE)
def close_thread(thread_id: ThreadId, request: Request, db: SessionDep, principal: AnyUser) -> ThreadOut:
    now = now_of(request)
    thread = _thread_for(db, thread_id, principal)
    threads.close(db, now, principal.user, thread)
    return threads.to_out(db, now, thread, staff=not is_member(principal))


@router.post("/threads/{thread_id}/reopen", response_model=ThreadOut, **UNSET_ROUTE)
def reopen_thread(thread_id: ThreadId, request: Request, db: SessionDep, principal: MemberOnly) -> ThreadOut:
    now = now_of(request)
    thread = _thread_for(db, thread_id, principal)
    threads.reopen(db, now, settings_of(request).holidays, principal.user, thread)
    return threads.to_out(db, now, thread, staff=False)


@router.post("/threads/{thread_id}/rate", response_model=ThreadOut, **UNSET_ROUTE)
def rate_thread(
    thread_id: ThreadId, body: RateIn, request: Request, db: SessionDep, principal: MemberOnly
) -> ThreadOut:
    now = now_of(request)
    thread = _thread_for(db, thread_id, principal)
    threads.rate(db, now, principal.user, thread, body.rating)
    return threads.to_out(db, now, thread, staff=False)


# --- processing ---------------------------------------------------------------------------------


@router.post("/messaging/process", response_model=ProcessOut)
def process_messaging(request: Request, db: SessionDep, staff: StaffOnly) -> ProcessOut:
    return process.process(db, now_of(request), staff.user)
