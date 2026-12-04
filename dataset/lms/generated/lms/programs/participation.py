"""Joining, leaving and reading participations: the join rules, the member's programs, participants, the leaderboard
and the certificate."""

from __future__ import annotations

import datetime
from collections.abc import Container
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.core.errors import Conflict, NotFound
from lms.core.money import format_amount
from lms.core.timeutil import format_datetime
from lms.events.rules import EVENT_RULES
from lms.fines import service as fines
from lms.members.models import Member
from lms.programs import ranking
from lms.programs.common import get_or_404, get_program_or_404, not_active, record_event
from lms.programs.models import (
    ACTIVE,
    CLOSED,
    COUNTED_STATUSES,
    LEAVE_MEMBER_REQUEST,
    LEFT,
    LEVEL_NONE,
    PUBLISHED,
    Participation,
    Program,
)
from lms.programs.programs import counts
from lms.programs.rules import DEBT_BLOCK, PROGRAM_LIMIT
from lms.programs.schemas import (
    CertificateOut,
    LeaderboardOut,
    MemberProgramOut,
    ParticipantOut,
    ParticipationOut,
    participation_out,
)

ANONYMOUS = "Anonymous"


def find(db: Session, program_id: int, member_id: int) -> Participation | None:
    return db.scalar(
        sa.select(Participation).where(Participation.program_id == program_id, Participation.member_id == member_id)
    )


def out(db: Session, participation: Participation) -> ParticipationOut:
    return participation_out(participation, ranking.ranks(db, participation.program_id).get(participation.id))


# --- join and leave -----------------------------------------------------------------------------


def _debt(db: Session, member: Member, now: datetime.datetime, holidays: Container[datetime.date]) -> Decimal:
    """The outstanding fees of the member plus the late fees accrued so far."""
    return fines.outstanding_fees(db, member.id) + fines.accrued_late_fees(db, member.id, now, holidays)


def _active_elsewhere(db: Session, member_id: int, program_id: int) -> int:
    """The number of active participations of the member in other programs."""
    count = db.scalar(
        sa.select(sa.func.count())
        .select_from(Participation)
        .where(
            Participation.member_id == member_id,
            Participation.status == ACTIVE,
            Participation.program_id != program_id,
        )
    )
    return count or 0


def _check_can_join(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    program: Program,
    member: Member,
    existing: Participation | None,
) -> None:
    """The checks of joining, in this order: program status, program ended, member passive, membership expired,
    audience, already joined, program full, debt, limit of programs per member."""
    today = now.date()
    if program.status != PUBLISHED:
        raise Conflict("The program is not open", code="PROGRAM_NOT_OPEN", details={"status": program.status})
    if program.ends_on < today:
        raise Conflict("The program has ended", code="PROGRAM_ENDED", details={"ends_on": program.ends_on.isoformat()})
    if member.status == "passive":
        raise Conflict("The member is passive", code="MEMBER_PASSIVE")
    if today > member.valid_until:
        raise Conflict("The membership has expired", code="MEMBERSHIP_EXPIRED")
    if program.audience not in EVENT_RULES[member.membership_type].audiences:
        raise Conflict(
            "The program is not open to this membership type",
            code="PROGRAM_NOT_FOR_TYPE",
            details={"audience": program.audience},
        )
    if existing is not None and existing.status in COUNTED_STATUSES:
        raise Conflict("The member already joined", code="ALREADY_JOINED", details={"participation_id": existing.id})
    participants, _ = counts(db, program.id)
    if program.max_participants is not None and participants >= program.max_participants:
        raise Conflict(
            "The program is full", code="PROGRAM_FULL", details={"max_participants": program.max_participants}
        )
    debt = _debt(db, member, now, holidays)
    if debt >= DEBT_BLOCK:
        raise Conflict(
            "The member's debt blocks joining", code="MEMBER_BLOCKED_BY_DEBT", details={"total_debt": format_amount(debt)}
        )
    if _active_elsewhere(db, member.id, program.id) >= PROGRAM_LIMIT:
        raise Conflict(
            "The member takes part in too many programs", code="PROGRAM_LIMIT_REACHED", details={"limit": PROGRAM_LIMIT}
        )


def join(
    db: Session,
    now: datetime.datetime,
    holidays: Container[datetime.date],
    actor: User,
    program: Program,
    member: Member,
    public: bool | None,
) -> Participation:
    """A member joins a program. A member who left before gets the old participation back, with its entries."""
    existing = find(db, program.id, member.id)
    _check_can_join(db, now, holidays, program, member, existing)
    if existing is not None:
        existing.reactivate(public)
        participation = existing
    else:
        participation = Participation(
            program_id=program.id,
            member_id=member.id,
            status=ACTIVE,
            joined_at=now,
            public=True if public is None else public,
            points=0,
            books=0,
            level=LEVEL_NONE,
        )
        db.add(participation)
    db.flush()
    record_event(
        db,
        now,
        actor.id,
        "program_joined",
        "program_participation",
        participation.id,
        {"program_id": program.id, "member_id": member.id},
    )
    return participation


def leave(db: Session, now: datetime.datetime, actor: User, program: Program, member: Member) -> Participation:
    """A member leaves a program that is not closed. The participation stays, with its entries."""
    participation = find(db, program.id, member.id)
    if participation is None:
        # Not ``get_or_404``: this error names the program and the member, not the id of a row.
        raise NotFound(
            "The member has not joined this program",
            details={"resource": "participation", "program_id": program.id, "member_id": member.id},
        )
    if participation.status != ACTIVE:
        raise not_active(participation)
    if program.status == CLOSED:
        raise Conflict(
            "The program status does not allow this", code="INVALID_PROGRAM_STATUS", details={"status": program.status}
        )
    participation.mark_left(now, LEAVE_MEMBER_REQUEST)
    record_event(
        db,
        now,
        actor.id,
        "program_left",
        "program_participation",
        participation.id,
        {"program_id": program.id, "member_id": member.id, "leave_reason": LEAVE_MEMBER_REQUEST},
    )
    return participation


# --- reading ------------------------------------------------------------------------------------


def member_programs_stmt(member_id: int) -> sa.Select[tuple[Participation]]:
    """The participations of a member, newest first."""
    return (
        sa.select(Participation)
        .where(Participation.member_id == member_id)
        .order_by(Participation.joined_at.desc(), Participation.id.desc())
    )


def member_program_out(
    db: Session, participation: Participation, rank_cache: dict[int, dict[int, int]]
) -> MemberProgramOut:
    """One row of the member's programs. ``rank_cache`` holds the ranks of each program, so that the rows of one
    request rank a program only once. A participation that was left has no rank."""
    program = get_program_or_404(db, participation.program_id)
    if program.id not in rank_cache:
        rank_cache[program.id] = ranking.ranks(db, program.id)
    rank = rank_cache[program.id].get(participation.id) if participation.status != LEFT else None
    return MemberProgramOut(
        participation_id=participation.id,
        program_id=program.id,
        program_name=program.name,
        status=participation.status,
        points=participation.points,
        books=participation.books,
        level=participation.level,
        goal_books=program.goal_books,
        rank=rank,
    )


def _names(db: Session, member_ids: list[int]) -> dict[int, str]:
    """``{member id: full name}`` for the given members, in one query."""
    if not member_ids:
        return {}
    rows = db.execute(sa.select(Member.id, Member.full_name).where(Member.id.in_(set(member_ids)))).all()
    return {member_id: name for member_id, name in rows}


def participants(db: Session, program_id: int, status: str | None) -> list[ParticipantOut]:
    """All participations of a program for staff: the ranked ones first, then the others by ``joined_at``."""
    items, rank_of = ranking.order_all(db, program_id, status)
    names = _names(db, [p.member_id for p in items])
    return [
        ParticipantOut(
            participation_id=p.id,
            member_id=p.member_id,
            full_name=names[p.member_id],
            status=p.status,
            points=p.points,
            books=p.books,
            level=p.level,
            rank=rank_of.get(p.id),
            public=p.public,
            reward_waived=format_amount(p.reward_waived),
        )
        for p in items
    ]


def display_name(full_name: str) -> str:
    """The first word and the initial of the last word (``"Ayşe Y."``)."""
    words = full_name.split()
    if not words:
        return full_name
    if len(words) == 1:
        return words[0]
    return f"{words[0]} {words[-1][0]}."


def _leaderboard(db: Session, program_id: int, *, include_member_id: bool) -> list[LeaderboardOut]:
    items = ranking.ranked(db, program_id)
    names = _names(db, [p.member_id for p in items])
    return [
        LeaderboardOut(
            rank=position,
            name=display_name(names[p.member_id]) if p.public else ANONYMOUS,
            points=p.points,
            books=p.books,
            level=p.level,
            member_id=p.member_id if include_member_id else None,
        )
        for position, p in enumerate(items, start=1)
    ]


def staff_leaderboard(db: Session, program_id: int) -> list[LeaderboardOut]:
    """The ranked participations with the member id; members who are not public show as ``Anonymous``."""
    return _leaderboard(db, program_id, include_member_id=True)


def member_leaderboard(db: Session, program_id: int) -> list[LeaderboardOut]:
    """Like ``staff_leaderboard``, without the member id."""
    return _leaderboard(db, program_id, include_member_id=False)


def leaderboard(db: Session, program_id: int, *, staff: bool) -> list[LeaderboardOut]:
    """The leaderboard for staff (``staff=True``) or for members."""
    return staff_leaderboard(db, program_id) if staff else member_leaderboard(db, program_id)


def certificate(db: Session, participation: Participation) -> CertificateOut:
    """The certificate of a completed participation."""
    if participation.completed_at is None or participation.completion_no is None:
        raise Conflict(
            "The participation is not completed", code="NOT_COMPLETED", details={"status": participation.status}
        )
    program = get_program_or_404(db, participation.program_id)
    member = get_or_404(db, Member, participation.member_id, "Member", "member")
    return CertificateOut(
        certificate_no=f"RP-{program.id}-{participation.completion_no}",
        member_name=member.full_name,
        program_name=program.name,
        completed_at=format_datetime(participation.completed_at),
        level=participation.level,
        books=participation.books,
        points=participation.points,
    )
