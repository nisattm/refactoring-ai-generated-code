"""Joining, leaving and reading participations: member programs, participants, leaderboard, certificate."""

from __future__ import annotations

import datetime
from collections.abc import Container, Iterable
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
from lms.programs.common import get_or_404, log_event, not_active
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
    """Outstanding fees plus the late fees accrued so far."""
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
    """The checks for joining, in this order: status, ended, passive, expired, audience, already joined,
    full, debt, program limit."""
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
    """Join a program, or become active again in a program the member left (the old entries stay)."""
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
    log_event(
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
    participation = find(db, program.id, member.id)
    if participation is None:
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
    log_event(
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
    """The participations of a member, the latest joined first."""
    return (
        sa.select(Participation)
        .where(Participation.member_id == member_id)
        .order_by(Participation.joined_at.desc(), Participation.id.desc())
    )


class RankCache:
    """The ranks of the programs, each computed once on first use."""

    def __init__(self, db: Session, store: dict[int, dict[int, int]] | None = None) -> None:
        self._db = db
        self._by_program: dict[int, dict[int, int]] = {} if store is None else store

    def rank_of(self, participation: Participation) -> int | None:
        """The rank of a participation, or ``None`` when it has left or is not ranked."""
        if participation.status == LEFT:
            return None
        if participation.program_id not in self._by_program:
            self._by_program[participation.program_id] = ranking.ranks(self._db, participation.program_id)
        return self._by_program[participation.program_id].get(participation.id)


def _member_program(participation: Participation, program: Program, rank: int | None) -> MemberProgramOut:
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


def member_programs_out(db: Session, participations: Iterable[Participation]) -> list[MemberProgramOut]:
    """The member view of each participation. The programs are loaded in one query."""
    items = list(participations)
    program_ids = {p.program_id for p in items}
    programs = (
        {program.id: program for program in db.scalars(sa.select(Program).where(Program.id.in_(program_ids)))}
        if program_ids
        else {}
    )
    ranks = RankCache(db)
    return [_member_program(p, programs[p.program_id], ranks.rank_of(p)) for p in items]


def member_program_out(
    db: Session, participation: Participation, rank_cache: dict[int, dict[int, int]]
) -> MemberProgramOut:
    """The member view of one participation; ``rank_cache`` keeps the ranks between calls."""
    program = get_or_404(db, Program, participation.program_id, resource="program", label="Program")
    return _member_program(participation, program, RankCache(db, rank_cache).rank_of(participation))


def _names(db: Session, member_ids: Iterable[int]) -> dict[int, str]:
    """``{member id: full name}`` in one query."""
    ids = set(member_ids)
    if not ids:
        return {}
    rows = db.execute(sa.select(Member.id, Member.full_name).where(Member.id.in_(ids))).all()
    return {member_id: name for member_id, name in rows}


def participants(db: Session, program_id: int, status: str | None) -> list[ParticipantOut]:
    """All participations of a program (optionally of one status): ranked ones first, then the others."""
    items, rank_of = ranking.order_all(db, program_id, status)
    names = _names(db, (p.member_id for p in items))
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
    names = _names(db, (p.member_id for p in items))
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


def public_leaderboard(db: Session, program_id: int) -> list[LeaderboardOut]:
    """The ranking with display names; members who are not public show as anonymous."""
    return _leaderboard(db, program_id, include_member_id=False)


def staff_leaderboard(db: Session, program_id: int) -> list[LeaderboardOut]:
    """The same ranking with the ``member_id`` of each row, for staff."""
    return _leaderboard(db, program_id, include_member_id=True)


def leaderboard(db: Session, program_id: int, *, staff: bool) -> list[LeaderboardOut]:
    return staff_leaderboard(db, program_id) if staff else public_leaderboard(db, program_id)


def certificate(db: Session, participation: Participation) -> CertificateOut:
    """The certificate of a completed participation."""
    if participation.completed_at is None or participation.completion_no is None:
        raise Conflict(
            "The participation is not completed", code="NOT_COMPLETED", details={"status": participation.status}
        )
    program = get_or_404(db, Program, participation.program_id, resource="program", label="Program")
    member = get_or_404(db, Member, participation.member_id, resource="member", label="Member")
    return CertificateOut(
        certificate_no=f"RP-{program.id}-{participation.completion_no}",
        member_name=member.full_name,
        program_name=program.name,
        completed_at=format_datetime(participation.completed_at),
        level=participation.level,
        books=participation.books,
        points=participation.points,
    )
