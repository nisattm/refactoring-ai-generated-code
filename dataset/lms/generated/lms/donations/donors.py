"""Donors, merging, history and the donor wall (LIB-DON-01 to LIB-DON-07, LIB-DON-34, LIB-DON-40)."""

from __future__ import annotations

import datetime
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, NamedTuple

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.audit.service import changes, record
from lms.auth.models import User
from lms.core.errors import Conflict, ValidationFailed
from lms.core.money import ZERO, format_amount
from lms.core.text import normalize
from lms.core.timeutil import format_datetime
from lms.donations import usage
from lms.donations.common import fmt_date, not_found, out_model
from lms.donations.models import Donation, Donor, Receiving
from lms.donations.rules import (
    KIND_PERSON,
    LEVEL_NONE,
    LEVEL_RANK,
    OPEN_STATUSES,
    Level,
    date_range,
    level_of,
)
from lms.donations.schemas import DonorOut, DonorYearOut, HistoryOut, WallDonorOut, WallOut
from lms.members.models import Member


def get_donor_or_404(db: Session, donor_id: int) -> Donor:
    donor = db.get(Donor, donor_id)
    if donor is None:
        raise not_found("donor", donor_id)
    return donor


def donor_out(donor: Donor, year_value: Decimal) -> DonorOut:
    return out_model(
        DonorOut,
        donor,
        created_at=format_datetime(donor.created_at),
        level=level_of(year_value),
        value_this_year=format_amount(year_value),
    )


def to_out(db: Session, now: datetime.datetime, donor: Donor) -> DonorOut:
    return donor_out(donor, usage.donor_year_value(db, donor.id, now.year))


def _email_taken(db: Session, email: str | None, own_id: int | None = None) -> bool:
    """Whether another donor (not ``own_id``) has this e-mail address."""
    if email is None:
        return False
    stmt = sa.select(Donor.id).where(Donor.email_key == normalize(email))
    if own_id is not None:
        stmt = stmt.where(Donor.id != own_id)
    return db.scalar(stmt) is not None


def _check_email_free(db: Session, email: str | None, *, own_id: int | None = None) -> None:
    if _email_taken(db, email, own_id):
        raise Conflict("A donor with this e-mail address already exists", details={"field": "email"})


def _snapshot(donor: Donor) -> dict[str, Any]:
    return {
        "name": donor.name,
        "email": donor.email,
        "phone": donor.phone,
        "anonymous": donor.anonymous,
        "is_active": donor.is_active,
    }


def _donor_created_event(db: Session, now: datetime.datetime, actor: User, donor: Donor) -> None:
    record(
        db,
        at=now,
        event="donor_created",
        actor_user_id=actor.id,
        entity_type="donor",
        entity_id=donor.id,
        details={"kind": donor.kind, "name": donor.name, "member_id": donor.member_id, "anonymous": donor.anonymous},
    )


@dataclass(frozen=True)
class NewDonor:
    """The data of a donor that is created."""

    kind: str
    name: str
    email: str | None = None
    phone: str | None = None
    member_id: int | None = None
    anonymous: bool = False

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> NewDonor:
        return cls(
            kind=data["kind"],
            name=data["name"],
            email=data.get("email"),
            phone=data.get("phone"),
            member_id=data.get("member_id"),
            anonymous=data.get("anonymous", False),
        )


def new_donor(
    db: Session,
    now: datetime.datetime,
    *,
    kind: str,
    name: str,
    email: str | None,
    phone: str | None,
    member_id: int | None,
    anonymous: bool,
) -> Donor:
    donor = Donor(
        kind=kind,
        name=name,
        email=email,
        phone=phone,
        member_id=member_id,
        anonymous=anonymous,
        is_active=True,
        created_at=now,
    )
    donor.refresh_keys()
    db.add(donor)
    db.flush()
    return donor


def _require_creatable(db: Session, spec: NewDonor) -> None:
    """The checks of a new donor, in this order: member kind, member exists, e-mail free, member has no donor."""
    if spec.member_id is not None:
        if spec.kind != KIND_PERSON:
            raise ValidationFailed.single("kind", "a donor with a member_id must be of kind person")
        if db.get(Member, spec.member_id) is None:
            raise ValidationFailed.single("member_id", f"member {spec.member_id} does not exist")
    _check_email_free(db, spec.email)
    if spec.member_id is not None and usage.donor_of_member(db, spec.member_id) is not None:
        raise Conflict("The member already has a donor", details={"field": "member_id"})


def create_donor(db: Session, now: datetime.datetime, actor: User, data: NewDonor | Mapping[str, Any]) -> Donor:
    """LIB-DON-01, LIB-DON-02."""
    spec = data if isinstance(data, NewDonor) else NewDonor.from_mapping(data)
    _require_creatable(db, spec)
    donor = new_donor(
        db,
        now,
        kind=spec.kind,
        name=spec.name,
        email=spec.email,
        phone=spec.phone,
        member_id=spec.member_id,
        anonymous=spec.anonymous,
    )
    _donor_created_event(db, now, actor, donor)
    return donor


def member_donor(db: Session, now: datetime.datetime, actor: User, member: Member) -> Donor:
    """LIB-DON-02: the member's own donor, created when missing."""
    donor = usage.donor_of_member(db, member.id)
    if donor is not None:
        return donor
    email = None if _email_taken(db, member.email) else member.email
    donor = new_donor(
        db,
        now,
        kind=KIND_PERSON,
        name=member.full_name,
        email=email,
        phone=None,
        member_id=member.id,
        anonymous=False,
    )
    _donor_created_event(db, now, actor, donor)
    return donor


def _require_can_update(db: Session, donor: Donor, fields: dict[str, Any]) -> None:
    """The donor is not merged, the new e-mail is free, and a donor with open donations stays active."""
    if donor.merged_into_id is not None:
        raise Conflict("The donor was merged", code="DONOR_MERGED", details={"id": donor.id})
    if "email" in fields:
        _check_email_free(db, fields["email"], own_id=donor.id)
    if fields.get("is_active") is False and donor.is_active:
        open_ids = usage.open_donation_ids(db, donor.id)
        if open_ids:
            raise Conflict(
                "The donor has open donations",
                code="DONOR_HAS_OPEN_DONATIONS",
                details={"donation_ids": open_ids},
            )


def _apply_fields(donor: Donor, fields: dict[str, Any]) -> None:
    for name, value in fields.items():
        setattr(donor, name, value)
    donor.refresh_keys()


def update_donor(db: Session, now: datetime.datetime, actor: User, donor: Donor, fields: dict[str, Any]) -> Donor:
    """LIB-DON-04, LIB-DON-05."""
    _require_can_update(db, donor, fields)
    diff = changes(_snapshot(donor), fields)
    _apply_fields(donor, fields)
    if diff:
        record(
            db,
            at=now,
            event="donor_updated",
            actor_user_id=actor.id,
            entity_type="donor",
            entity_id=donor.id,
            details=diff,
        )
    return donor


def _merge_conflict(message: str, donor: Donor) -> Conflict:
    return Conflict(message, code="DONOR_MERGE_CONFLICT", details={"id": donor.id})


def _require_mergeable(donor: Donor, target: Donor) -> None:
    if donor.merged_into_id is not None or target.merged_into_id is not None:
        raise Conflict("A donor was already merged", code="DONOR_MERGED", details={"id": donor.id})
    if donor.member_id is not None and target.member_id is not None:
        raise _merge_conflict("Both donors belong to a member", donor)
    if donor.member_id is not None and target.kind != KIND_PERSON:
        raise _merge_conflict("A donor of a member cannot be merged into an organization", donor)


def _move_donations(db: Session, donor: Donor, target: Donor) -> list[int]:
    """Give the donations of ``donor`` to ``target``; returns their ids."""
    moved = list(db.scalars(sa.select(Donation.id).where(Donation.donor_id == donor.id).order_by(Donation.id)))
    db.execute(sa.update(Donation).where(Donation.donor_id == donor.id).values(donor_id=target.id))
    return moved


def _move_identity(db: Session, donor: Donor, target: Donor) -> None:
    """Close ``donor`` as merged and give its member and e-mail address to ``target`` where ``target`` has none.

    The member id and the e-mail key are unique columns. The ``donor`` must release them (first flush) before
    ``target`` takes them (second flush), or the database would see two rows with the same value."""
    moved_member = donor.member_id if target.member_id is None else None
    moved_email = (donor.email, donor.email_key) if target.email is None and donor.email is not None else None
    if moved_member is not None:
        donor.member_id = None
    if moved_email is not None:
        donor.email = None
        donor.email_key = None
    donor.is_active = False
    donor.merged_into_id = target.id
    db.flush()
    if moved_member is not None:
        target.member_id = moved_member
    if moved_email is not None:
        target.email, target.email_key = moved_email
    db.flush()


def merge(db: Session, now: datetime.datetime, actor: User, donor: Donor, target: Donor) -> Donor:
    """LIB-DON-06."""
    _require_mergeable(donor, target)
    moved = _move_donations(db, donor, target)
    _move_identity(db, donor, target)
    record(
        db,
        at=now,
        event="donors_merged",
        actor_user_id=actor.id,
        entity_type="donor",
        entity_id=donor.id,
        details={"into_donor_id": target.id, "donation_ids": moved},
    )
    return target


def _donor_list_stmt(q: str | None, kind: str | None, is_active: bool | None) -> sa.Select[tuple[Donor]]:
    stmt = sa.select(Donor).order_by(Donor.name_key, Donor.id)
    needle = normalize(q.strip()) if q is not None else ""
    if needle:
        stmt = stmt.where(
            sa.or_(
                Donor.name_key.contains(needle, autoescape=True), Donor.email_key.contains(needle, autoescape=True)
            )
        )
    if kind is not None:
        stmt = stmt.where(Donor.kind == kind)
    if is_active is not None:
        stmt = stmt.where(Donor.is_active.is_(is_active))
    return stmt


def list_donors(
    db: Session,
    now: datetime.datetime,
    *,
    q: str | None,
    kind: str | None,
    is_active: bool | None,
    level: str | None,
) -> list[DonorOut]:
    """LIB-DON-03: all matching donors in order, with their level of the current year."""
    values = usage.year_values(db, now.year)
    result: list[DonorOut] = []
    for donor in db.scalars(_donor_list_stmt(q, kind, is_active)):
        value = values.get(donor.id, ZERO)
        if level is None or level_of(value) == level:
            result.append(donor_out(donor, value))
    return result


def history(db: Session, donor: Donor) -> HistoryOut:
    """LIB-DON-07."""
    donations = db.scalar(sa.select(sa.func.count()).select_from(Donation).where(Donation.donor_id == donor.id))
    open_donations = db.scalar(
        sa.select(sa.func.count())
        .select_from(Donation)
        .where(Donation.donor_id == donor.id, Donation.status.in_(OPEN_STATUSES))
    )
    receivings = db.execute(
        sa.select(Receiving.value, Receiving.received_on)
        .join(Donation, Donation.id == Receiving.donation_id)
        .where(Donation.donor_id == donor.id)
    ).all()
    per_year: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for row in receivings:
        per_year[row.received_on.year] += row.value
    first, last = date_range(row.received_on for row in receivings)
    return HistoryOut(
        donor_id=donor.id,
        donations=donations or 0,
        open_donations=open_donations or 0,
        copies_received=usage.donor_copies_received(db, donor.id),
        value_received=format_amount(sum((row.value for row in receivings), ZERO)),
        first_received_on=fmt_date(first),
        last_received_on=fmt_date(last),
        years=[DonorYearOut(year=y, value=format_amount(v), level=level_of(v)) for y, v in sorted(per_year.items())],
    )


class _WallEntry(NamedTuple):
    donor: Donor
    level: Level


def wall(db: Session, year: int) -> WallOut:
    """LIB-DON-34, LIB-DON-40."""
    values = usage.year_values(db, year)
    shown: list[_WallEntry] = []
    anonymous = 0
    donors = db.scalars(sa.select(Donor).where(Donor.id.in_(list(values)), Donor.merged_into_id.is_(None)))
    for donor in donors:
        level = level_of(values[donor.id])
        if level == LEVEL_NONE:
            continue
        if donor.anonymous:
            anonymous += 1
        else:
            shown.append(_WallEntry(donor, level))
    shown.sort(key=lambda entry: (-LEVEL_RANK[entry.level], entry.donor.name_key, entry.donor.id))
    return WallOut(
        year=year,
        donors=[WallDonorOut(name=entry.donor.name, level=entry.level) for entry in shown],
        anonymous_count=anonymous,
    )
