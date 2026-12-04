"""Access settings and occupancy: the settings of a branch, who is inside and how full it is."""

from __future__ import annotations

import dataclasses
import datetime
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.access.common import record_event
from lms.access.models import AccessSettings, DayPass, Visit
from lms.access.rules import (
    DEFAULT_CAPACITY,
    DEFAULT_DAY_PASS_PRICE,
    DEFAULT_DAY_PASSES,
    DEFAULT_GUEST_ENTRY,
)
from lms.access.schemas import InsideOut, OccupancyOut, SettingsOut
from lms.audit.service import changes
from lms.auth.models import User
from lms.core.errors import Conflict
from lms.core.money import format_amount
from lms.core.timeutil import format_datetime
from lms.members.models import Member


@dataclasses.dataclass(frozen=True)
class BranchSettings:
    """The access settings of a branch."""

    capacity: int | None
    guest_entry: bool
    day_passes: bool
    day_pass_price: Decimal


DEFAULTS = BranchSettings(
    capacity=DEFAULT_CAPACITY,
    guest_entry=DEFAULT_GUEST_ENTRY,
    day_passes=DEFAULT_DAY_PASSES,
    day_pass_price=DEFAULT_DAY_PASS_PRICE,
)
_SETTING_NAMES = tuple(field.name for field in dataclasses.fields(BranchSettings))


def settings_of(db: Session, branch_id: int) -> BranchSettings:
    """The settings of a branch; a branch without a record has the defaults."""
    row = db.get(AccessSettings, branch_id)
    if row is None:
        return DEFAULTS
    return BranchSettings(**{name: getattr(row, name) for name in _SETTING_NAMES})


def settings_out(db: Session, branch_id: int) -> SettingsOut:
    settings = settings_of(db, branch_id)
    return SettingsOut(
        branch_id=branch_id,
        capacity=settings.capacity,
        guest_entry=settings.guest_entry,
        day_passes=settings.day_passes,
        day_pass_price=format_amount(settings.day_pass_price),
    )


def count_inside(db: Session, branch_id: int) -> tuple[int, int]:
    """(members, visitors) with an open visit at the branch."""
    row = db.execute(
        sa.select(
            sa.func.count(sa.case((Visit.member_id.is_not(None), 1))),
            sa.func.count(sa.case((Visit.day_pass_id.is_not(None), 1))),
        ).where(Visit.branch_id == branch_id, Visit.is_open)
    ).one()
    return row[0] or 0, row[1] or 0


def occupancy(db: Session, branch_id: int) -> int:
    return sum(count_inside(db, branch_id))


def _plain_values(settings: BranchSettings) -> dict[str, Any]:
    """The settings as plain values for the audit log (amounts as text)."""
    values = dataclasses.asdict(settings)
    return {k: format_amount(v) if isinstance(v, Decimal) else v for k, v in values.items()}


def _check_capacity_fits(db: Session, branch_id: int, capacity: int | None) -> None:
    """A new capacity must not be below the number of people inside now."""
    if capacity is None:
        return
    inside = occupancy(db, branch_id)
    if capacity < inside:
        raise Conflict(
            "The capacity is below the current occupancy",
            code="CAPACITY_BELOW_OCCUPANCY",
            details={"occupancy": inside},
        )


def update_settings(
    db: Session, now: datetime.datetime, actor: User, branch_id: int, fields: dict[str, Any]
) -> SettingsOut:
    """Change the given settings of a branch; the others keep their values."""
    _check_capacity_fits(db, branch_id, fields.get("capacity"))
    old = settings_of(db, branch_id)
    new = dataclasses.replace(old, **fields)
    row = db.get(AccessSettings, branch_id)
    if row is None:
        row = AccessSettings(branch_id=branch_id)
        db.add(row)
    for name in _SETTING_NAMES:
        setattr(row, name, getattr(new, name))
    db.flush()
    record_event(
        db,
        now,
        actor,
        "access_settings_changed",
        "access_settings",
        branch_id,
        changes(_plain_values(old), _plain_values(new)),
    )
    return settings_out(db, branch_id)


def occupancy_out(db: Session, branch_id: int) -> OccupancyOut:
    """The people inside a branch, split into members and visitors, and the free places."""
    members, visitors = count_inside(db, branch_id)
    inside = members + visitors
    capacity = settings_of(db, branch_id).capacity
    return OccupancyOut(
        branch_id=branch_id,
        inside=inside,
        members=members,
        visitors=visitors,
        capacity=capacity,
        free=None if capacity is None else max(capacity - inside, 0),
    )


def inside_stmt(branch_id: int) -> sa.Select[tuple[Visit]]:
    """The open visits of the branch."""
    return sa.select(Visit).where(Visit.branch_id == branch_id, Visit.is_open).order_by(Visit.entered_at, Visit.id)


def inside_page_out(db: Session, visits: Sequence[Visit]) -> list[InsideOut]:
    """The entries for a page of open visits; the members and pass codes are loaded in two queries."""
    member_ids = {v.member_id for v in visits if v.member_id is not None}
    pass_ids = {v.day_pass_id for v in visits if v.day_pass_id}
    members = (
        {m.id: m for m in db.scalars(sa.select(Member).where(Member.id.in_(member_ids)))} if member_ids else {}
    )
    codes = (
        dict(db.execute(sa.select(DayPass.id, DayPass.code).where(DayPass.id.in_(pass_ids))).all())
        if pass_ids
        else {}
    )
    entries = []
    for visit in visits:
        member = members.get(visit.member_id) if visit.member_id is not None else None
        entries.append(
            InsideOut(
                visit_id=visit.id,
                member_id=member.id if member is not None else None,
                full_name=member.full_name if member is not None else None,
                day_pass_code=codes.get(visit.day_pass_id) if visit.day_pass_id else None,
                entered_at=format_datetime(visit.entered_at),
            )
        )
    return entries


def inside_out(db: Session, visit: Visit) -> InsideOut:
    return inside_page_out(db, [visit])[0]
