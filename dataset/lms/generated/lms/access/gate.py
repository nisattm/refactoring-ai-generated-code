"""Gate scans, closing visits and the daily process."""

from __future__ import annotations

import datetime
from collections.abc import Container
from typing import Any, NoReturn

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.access.cards import expire_cards, get_card_or_404, membership_problem
from lms.access.common import (
    Problem,
    branch_inactive_problem,
    get_or_404,
    record_event,
)
from lms.access.models import (
    CARD_ACTIVE,
    CARD_LOST,
    CLOSED_BY_CLOSING,
    CLOSED_BY_EXIT,
    CLOSED_BY_STAFF,
    DIRECTION_OUT,
    PASS_UNUSED,
    PASS_USED,
    RESULT_ENTERED,
    RESULT_LEFT,
    AccessAlert,
    AccessBan,
    Card,
    DayPass,
    DeniedScan,
    Visit,
)
from lms.access.occupancy import occupancy, settings_of
from lms.access.passes import expire_passes, get_pass_by_code_or_404
from lms.access.schemas import ProcessOut, ScanOut
from lms.access.usage import open_visit_of_member
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.clock import LOCAL_TZ
from lms.core.errors import Conflict, ValidationFailed
from lms.equipment.rules import desk_open
from lms.members.models import Member
from lms.notifications.service import notify_access
from lms.staff.schedule import load_schedule

LOST_CARD_USED_TEXT = "Your lost library card {card_no} was used at the gate."


def _alert_lost_card(db: Session, now: datetime.datetime, branch_id: int, card: Card) -> None:
    """Staff are alerted and the member is told that a lost card was used at the gate."""
    db.add(AccessAlert(card_id=card.id, branch_id=branch_id, at=now))
    notify_access(
        db,
        now,
        card.member_id,
        "lost_card_used",
        LOST_CARD_USED_TEXT.format(card_no=card.card_no),
        card_id=card.id,
    )


def _deny(
    db: Session,
    now: datetime.datetime,
    branch_id: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    *,
    card: Card | None = None,
    day_pass: DayPass | None = None,
) -> NoReturn:
    """A refused entry scan is stored with its error code. The refusal itself keeps its changes, like a
    failed login (the usual rollback of a failed request does not apply): they are committed before the
    error is raised."""
    db.add(
        DeniedScan(
            branch_id=branch_id,
            code=code,
            card_id=card.id if card is not None else None,
            day_pass_id=day_pass.id if day_pass is not None else None,
            at=now,
        )
    )
    if card is not None and code == "CARD_NOT_ACTIVE" and card.status == CARD_LOST:
        _alert_lost_card(db, now, branch_id, card)
    db.commit()
    raise Conflict(message, code=code, details=details or {})


class _Denier:
    """Refuses the entry of one person at one branch: ``deny(code, message, details)``."""

    def __init__(
        self,
        db: Session,
        now: datetime.datetime,
        branch: Branch,
        *,
        card: Card | None = None,
        day_pass: DayPass | None = None,
    ) -> None:
        self._db = db
        self._now = now
        self._branch = branch
        self._card = card
        self._day_pass = day_pass

    def __call__(self, code: str, message: str, details: dict[str, Any] | None = None) -> NoReturn:
        _deny(
            self._db,
            self._now,
            self._branch.id,
            code,
            message,
            details,
            card=self._card,
            day_pass=self._day_pass,
        )

    def problem(self, problem: Problem) -> NoReturn:
        self(*problem)


def branch_open_now(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], branch_id: int
) -> bool:
    """The branch is open on the date and within its hours."""
    return desk_open(now, holidays, load_schedule(db, branch_id))


def _open_visit_of_pass(db: Session, day_pass_id: int) -> Visit | None:
    stmt = sa.select(Visit).where(Visit.day_pass_id == day_pass_id, Visit.is_open)
    return db.scalar(stmt.limit(1))


def _scanned(
    db: Session, now: datetime.datetime, actor: User, direction: str, result: str, visit: Visit
) -> ScanOut:
    record_event(
        db,
        now,
        actor,
        "access_scanned",
        "visit",
        visit.id,
        {
            "branch_id": visit.branch_id,
            "direction": direction,
            "result": result,
            "member_id": visit.member_id,
            "day_pass_id": visit.day_pass_id,
            "card_id": visit.card_id,
        },
    )
    return ScanOut(result=result, visit_id=visit.id, member_id=visit.member_id, day_pass_id=visit.day_pass_id)


def _leave(db: Session, now: datetime.datetime, branch: Branch, visit: Visit | None) -> Visit:
    """Close the open visit of the scanned person (closed by ``exit``)."""
    if visit is None:
        raise Conflict("The person is not inside", code="NOT_INSIDE")
    if visit.branch_id != branch.id:
        raise Conflict(
            "The person is inside another branch", code="WRONG_BRANCH", details={"branch_id": visit.branch_id}
        )
    visit.close(now, CLOSED_BY_EXIT)
    return visit


def _scan_member(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    branch: Branch,
    direction: str,
    card_no: str,
) -> ScanOut:
    card = get_card_or_404(db, card_no)
    if direction == DIRECTION_OUT:
        visit = _leave(db, now, branch, open_visit_of_member(db, card.member_id))
        return _scanned(db, now, actor, direction, RESULT_LEFT, visit)
    visit = _enter_member(db, now, holidays, branch, card)
    return _scanned(db, now, actor, direction, RESULT_ENTERED, visit)


def _scan_pass(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    branch: Branch,
    direction: str,
    pass_code: str,
) -> ScanOut:
    day_pass = get_pass_by_code_or_404(db, pass_code)
    if direction == DIRECTION_OUT:
        visit = _leave(db, now, branch, _open_visit_of_pass(db, day_pass.id))
        return _scanned(db, now, actor, direction, RESULT_LEFT, visit)
    visit = _enter_pass(db, now, holidays, branch, day_pass)
    return _scanned(db, now, actor, direction, RESULT_ENTERED, visit)


def scan(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    branch: Branch,
    direction: str,
    card_no: str | None,
    pass_code: str | None,
) -> ScanOut:
    """A scan of a member card or of a day pass code, in or out."""
    if card_no is not None:
        return _scan_member(db, now, actor, holidays, branch, direction, card_no)
    if pass_code is None:
        raise ValidationFailed([{"field": "card_no", "problem": "card_no or pass_code is required"}])
    return _scan_pass(db, now, actor, holidays, branch, direction, pass_code)


def _check_capacity(db: Session, branch: Branch, deny: _Denier) -> None:
    capacity = settings_of(db, branch.id).capacity
    if capacity is not None and occupancy(db, branch.id) >= capacity:
        deny("BRANCH_FULL", "The branch is full", {"capacity": capacity})


def _active_ban(db: Session, member_id: int, today: datetime.date) -> AccessBan | None:
    """The ban in force today that lasts longest."""
    return db.scalar(
        sa.select(AccessBan)
        .where(AccessBan.member_id == member_id, AccessBan.in_force_clause(today))
        .order_by(AccessBan.ends_on.desc(), AccessBan.id.desc())
        .limit(1)
    )


def _enter_member(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], branch: Branch, card: Card
) -> Visit:
    """Let a member in, or refuse with the first failing check, in this order."""
    deny = _Denier(db, now, branch, card=card)
    today = now.date()
    if card.status != CARD_ACTIVE:
        deny("CARD_NOT_ACTIVE", "The card is not active", {"status": card.status})
    member = get_or_404(db, Member, card.member_id, "Member", "member")
    problem = membership_problem(member, today)
    if problem is not None:
        deny.problem(problem)
    if not branch.is_active:
        deny.problem(branch_inactive_problem(branch))
    if not branch_open_now(db, now, holidays, branch.id):
        deny("BRANCH_NOT_OPEN", "The branch is not open now", {"branch_id": branch.id})
    ban = _active_ban(db, member.id, today)
    if ban is not None:
        deny("ACCESS_BANNED", "The member is banned from entering", {"ends_on": ban.ends_on.isoformat()})
    if member.membership_type == "guest" and not settings_of(db, branch.id).guest_entry:
        deny("GUEST_ENTRY_NOT_ALLOWED", "Guests may not enter this branch")
    inside = open_visit_of_member(db, member.id)
    if inside is not None:
        deny("ALREADY_INSIDE", "The member is already inside", {"branch_id": inside.branch_id})
    _check_capacity(db, branch, deny)
    visit = Visit(branch_id=branch.id, member_id=member.id, card_id=card.id, entered_at=now)
    db.add(visit)
    db.flush()
    return visit


def _enter_pass(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], branch: Branch, day_pass: DayPass
) -> Visit:
    """Let a day pass holder in, or refuse with the first failing check, in this order."""
    deny = _Denier(db, now, branch, day_pass=day_pass)
    if day_pass.branch_id != branch.id:
        deny("WRONG_BRANCH", "The day pass belongs to another branch", {"branch_id": day_pass.branch_id})
    if day_pass.valid_on != now.date():
        deny("PASS_NOT_VALID_TODAY", "The day pass is not valid today", {"valid_on": day_pass.valid_on.isoformat()})
    if day_pass.status != PASS_UNUSED:
        deny("PASS_NOT_USABLE", "The day pass cannot be used", {"status": day_pass.status})
    if not branch_open_now(db, now, holidays, branch.id):
        deny("BRANCH_NOT_OPEN", "The branch is not open now", {"branch_id": branch.id})
    _check_capacity(db, branch, deny)
    day_pass.status = PASS_USED
    visit = Visit(branch_id=branch.id, day_pass_id=day_pass.id, entered_at=now)
    db.add(visit)
    db.flush()
    return visit


# --- closing --------------------------------------------------------------------------------------


def get_visit_or_404(db: Session, visit_id: int) -> Visit:
    return get_or_404(db, Visit, visit_id, "Visit", "visit")


def close_by_hand(db: Session, now: datetime.datetime, actor: User, visit: Visit) -> Visit:
    """Staff end an open visit (closed by ``staff``)."""
    if not visit.is_open:
        raise Conflict("The visit is already ended", code="VISIT_NOT_OPEN")
    visit.close(now, CLOSED_BY_STAFF)
    record_event(
        db,
        now,
        actor,
        "visit_closed",
        "visit",
        visit.id,
        {"branch_id": visit.branch_id, "member_id": visit.member_id, "day_pass_id": visit.day_pass_id},
    )
    return visit


def close_after_hours(db: Session, now: datetime.datetime, holidays: Container[datetime.date]) -> int:
    """Open visits of a branch that is not open now are ended at closing time."""
    visits = db.scalars(sa.select(Visit).where(Visit.is_open).order_by(Visit.id)).all()
    # per branch: (open now, closing time of the day)
    schedules: dict[int, tuple[bool, datetime.time]] = {}
    closed = 0
    for visit in visits:
        if visit.branch_id not in schedules:
            schedule = load_schedule(db, visit.branch_id)
            schedules[visit.branch_id] = (desk_open(now, holidays, schedule), schedule.closes_at)
        is_open, closes_at = schedules[visit.branch_id]
        if is_open:
            continue
        closing = datetime.datetime.combine(visit.entered_at.astimezone(LOCAL_TZ).date(), closes_at, LOCAL_TZ)
        visit.close(min(closing, now), CLOSED_BY_CLOSING)
        closed += 1
    db.flush()
    return closed


def process(
    db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date]
) -> ProcessOut:
    """The daily process: close visits after hours, expire cards and expire day passes."""
    result = ProcessOut(
        visits_closed=close_after_hours(db, now, holidays),
        cards_expired=expire_cards(db, now.date()),
        passes_expired=expire_passes(db, now.date()),
    )
    record_event(db, now, actor, "access_processed", "access", None, result.model_dump())
    return result
