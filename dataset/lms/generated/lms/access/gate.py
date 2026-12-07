"""Gate scans, closing visits and the daily process (LIB-ACC-14 to LIB-ACC-24, LIB-ACC-45, LIB-ACC-52)."""

from __future__ import annotations

import datetime
import functools
from collections.abc import Callable, Container
from typing import Any, NoReturn

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.access.bans import ban_in_force
from lms.access.cards import expire_cards, get_card_or_404
from lms.access.common import audit, get_or_404
from lms.access.models import (
    CARD_ACTIVE,
    CARD_LOST,
    CLOSED_BY_CLOSING,
    CLOSED_BY_EXIT,
    CLOSED_BY_STAFF,
    PASS_CANCELLED,
    PASS_UNUSED,
    PASS_USED,
    AccessAlert,
    Card,
    DayPass,
    DeniedScan,
    Visit,
)
from lms.access.occupancy import occupancy, settings_of
from lms.access.passes import get_pass_by_code_or_404
from lms.access.schemas import ProcessOut, ScanOut
from lms.access.usage import close_visit, open_visit_of_member
from lms.auth.models import User
from lms.branches.models import Branch
from lms.core.clock import LOCAL_TZ
from lms.core.errors import Conflict
from lms.equipment.rules import desk_open
from lms.members.models import Member
from lms.notifications.service import notify_access
from lms.staff.schedule import load_schedule

Deny = Callable[..., NoReturn]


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
    """A refused entry scan is stored with its error code (LIB-ACC-45); the refusal itself keeps its
    changes (LIB-TECH-08 exception, like a failed login): they are committed before the error is raised."""
    db.add(
        DeniedScan(
            branch_id=branch_id,
            code=code,
            card_id=card.id if card is not None else None,
            day_pass_id=day_pass.id if day_pass is not None else None,
            at=now,
        )
    )
    if card is not None and code == "CARD_NOT_ACTIVE" and card.status == CARD_LOST:  # LIB-ACC-21
        db.add(AccessAlert(card_id=card.id, branch_id=branch_id, at=now))
        notify_access(
            db,
            now,
            card.member_id,
            "lost_card_used",
            f"Your lost library card {card.card_no} was used at the gate.",
            card_id=card.id,
        )
    db.commit()
    raise Conflict(message, code=code, details=details or {})


def branch_open_now(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], branch_id: int
) -> bool:
    """LIB-STF-09: the branch is open on the date and within its hours."""
    return desk_open(now, holidays, load_schedule(db, branch_id))


def _open_visit_of_pass(db: Session, day_pass_id: int) -> Visit | None:
    stmt = sa.select(Visit).where(Visit.day_pass_id == day_pass_id, Visit.left_at.is_(None))
    return db.scalar(stmt.limit(1))


def _scanned(db: Session, now: datetime.datetime, actor: User, direction: str, result: str, visit: Visit) -> ScanOut:
    audit(
        db,
        now,
        actor.id,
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


def _leave(now: datetime.datetime, branch: Branch, visit: Visit | None) -> Visit:
    """LIB-ACC-17: close the open visit of the scanned person (``exit``)."""
    if visit is None:
        raise Conflict("The person is not inside", code="NOT_INSIDE")
    if visit.branch_id != branch.id:
        raise Conflict(
            "The person is inside another branch", code="WRONG_BRANCH", details={"branch_id": visit.branch_id}
        )
    close_visit(visit, now, CLOSED_BY_EXIT)
    return visit


def _scan_card(
    db: Session,
    now: datetime.datetime,
    actor: User,
    holidays: Container[datetime.date],
    branch: Branch,
    direction: str,
    card_no: str,
) -> ScanOut:
    card = get_card_or_404(db, card_no)
    if direction == "out":
        visit = _leave(now, branch, open_visit_of_member(db, card.member_id))
        return _scanned(db, now, actor, direction, "left", visit)
    visit = _enter_member(db, now, holidays, branch, card)
    return _scanned(db, now, actor, direction, "entered", visit)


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
    if direction == "out":
        visit = _leave(now, branch, _open_visit_of_pass(db, day_pass.id))
        return _scanned(db, now, actor, direction, "left", visit)
    visit = _enter_pass(db, now, holidays, branch, day_pass)
    return _scanned(db, now, actor, direction, "entered", visit)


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
    """LIB-ACC-14 to LIB-ACC-19."""
    if card_no is not None:
        return _scan_card(db, now, actor, holidays, branch, direction, card_no)
    assert pass_code is not None
    return _scan_pass(db, now, actor, holidays, branch, direction, pass_code)


def _check_capacity(db: Session, branch: Branch, deny: Deny) -> None:
    capacity = settings_of(db, branch.id)["capacity"]
    if capacity is not None and occupancy(db, branch.id) >= capacity:
        deny("BRANCH_FULL", "The branch is full", {"capacity": capacity})


def _check_card_and_member(db: Session, today: datetime.date, card: Card, deny: Deny) -> Member:
    """The card is active and its member is not passive and has a valid membership."""
    if card.status != CARD_ACTIVE:
        deny("CARD_NOT_ACTIVE", "The card is not active", {"status": card.status})
    member = db.get(Member, card.member_id)
    assert member is not None
    if member.status == "passive":
        deny("MEMBER_PASSIVE", "The member is passive")
    if today > member.valid_until:
        deny("MEMBERSHIP_EXPIRED", "The membership has expired")
    return member


def _check_branch_for_entry(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], branch: Branch, deny: Deny
) -> None:
    """The branch is active and open now."""
    if not branch.is_active:
        deny("BRANCH_INACTIVE", f"Branch {branch.code} is inactive", {"field": "branch_id", "id": branch.id})
    if not branch_open_now(db, now, holidays, branch.id):
        deny("BRANCH_NOT_OPEN", "The branch is not open now", {"branch_id": branch.id})


def _check_entry_rules(db: Session, today: datetime.date, branch: Branch, member: Member, deny: Deny) -> None:
    """No ban, guests allowed, the member is not inside and the branch is not full."""
    ban = ban_in_force(db, member.id, today)
    if ban is not None:
        deny("ACCESS_BANNED", "The member is banned from entering", {"ends_on": ban.ends_on.isoformat()})
    if member.membership_type == "guest" and not settings_of(db, branch.id)["guest_entry"]:
        deny("GUEST_ENTRY_NOT_ALLOWED", "Guests may not enter this branch")
    inside = open_visit_of_member(db, member.id)
    if inside is not None:
        deny("ALREADY_INSIDE", "The member is already inside", {"branch_id": inside.branch_id})
    _check_capacity(db, branch, deny)


def _enter_member(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], branch: Branch, card: Card
) -> Visit:
    """LIB-ACC-15, LIB-ACC-16."""
    today = now.date()
    deny: Deny = functools.partial(_deny, db, now, branch.id, card=card)
    member = _check_card_and_member(db, today, card, deny)
    _check_branch_for_entry(db, now, holidays, branch, deny)
    _check_entry_rules(db, today, branch, member, deny)
    visit = Visit(branch_id=branch.id, member_id=member.id, card_id=card.id, entered_at=now)
    db.add(visit)
    db.flush()
    return visit


def _enter_pass(
    db: Session, now: datetime.datetime, holidays: Container[datetime.date], branch: Branch, day_pass: DayPass
) -> Visit:
    """LIB-ACC-19."""
    deny: Deny = functools.partial(_deny, db, now, branch.id, day_pass=day_pass)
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
    """LIB-ACC-20."""
    if visit.left_at is not None:
        raise Conflict("The visit is already ended", code="VISIT_NOT_OPEN")
    close_visit(visit, now, CLOSED_BY_STAFF)
    audit(
        db,
        now,
        actor.id,
        "visit_closed",
        "visit",
        visit.id,
        {"branch_id": visit.branch_id, "member_id": visit.member_id, "day_pass_id": visit.day_pass_id},
    )
    return visit


def close_after_hours(db: Session, now: datetime.datetime, holidays: Container[datetime.date]) -> int:
    """LIB-ACC-22: open visits of a branch that is not open now are ended at closing time."""
    visits = db.scalars(sa.select(Visit).where(Visit.left_at.is_(None)).order_by(Visit.id)).all()
    hours_cache: dict[int, tuple[bool, datetime.time]] = {}
    closed = 0
    for visit in visits:
        if visit.branch_id not in hours_cache:
            schedule = load_schedule(db, visit.branch_id)
            hours_cache[visit.branch_id] = (desk_open(now, holidays, schedule), schedule.closes_at)
        is_open, closes_at = hours_cache[visit.branch_id]
        if is_open:
            continue
        closing = datetime.datetime.combine(visit.entered_at.astimezone(LOCAL_TZ).date(), closes_at, LOCAL_TZ)
        close_visit(visit, min(closing, now), CLOSED_BY_CLOSING)
        closed += 1
    db.flush()
    return closed


def expire_passes(db: Session, today: datetime.date) -> int:
    """LIB-ACC-24: ``unused`` passes with ``valid_on`` before today become ``cancelled``."""
    passes = db.scalars(sa.select(DayPass).where(DayPass.status == PASS_UNUSED, DayPass.valid_on < today)).all()
    for day_pass in passes:
        day_pass.status = PASS_CANCELLED
    db.flush()
    return len(passes)


def process(db: Session, now: datetime.datetime, actor: User, holidays: Container[datetime.date]) -> ProcessOut:
    """LIB-ACC-08, LIB-ACC-22, LIB-ACC-24."""
    result = ProcessOut(
        visits_closed=close_after_hours(db, now, holidays),
        cards_expired=expire_cards(db, now.date()),
        passes_expired=expire_passes(db, now.date()),
    )
    audit(db, now, actor.id, "access_processed", "access", None, result.model_dump())
    return result
