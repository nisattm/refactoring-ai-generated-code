"""The interlibrary figures of the member summary (LIB-ILL-34) and the activity report (LIB-ILL-38)."""

from __future__ import annotations

import datetime
from collections import Counter, defaultdict
from collections.abc import Mapping
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.money import ZERO, format_amount
from lms.ill.accrual import count_overdue
from lms.ill.models import OPEN_STATUSES, IllOutgoing, IllPartner, IllRequest, IllRequestAction
from lms.ill.schemas import IllActivityOut, IllSummaryOut


def _count_requests(db: Session, member_id: int, statuses: tuple[str, ...]) -> int:
    stmt = (
        sa.select(sa.func.count())
        .select_from(IllRequest)
        .where(IllRequest.member_id == member_id, IllRequest.status.in_(statuses))
    )
    return db.scalar(stmt) or 0


def member_summary(db: Session, today: datetime.date, member_id: int) -> IllSummaryOut:
    return IllSummaryOut(
        open_requests=_count_requests(db, member_id, OPEN_STATUSES),
        on_loan=_count_requests(db, member_id, ("on_loan",)),
        overdue=count_overdue(db, member_id, today),
    )


def _count_by_partner(
    db: Session,
    counts: dict[int, Counter[str]],
    key: str,
    partner_column: sa.ColumnElement[int],
    *conditions: sa.ColumnElement[bool],
) -> None:
    """Add the number of rows matching ``conditions`` per partner to ``counts[partner_id][key]``."""
    stmt = sa.select(partner_column, sa.func.count()).where(*conditions).group_by(partner_column)
    for partner_id, number in db.execute(stmt):
        counts[partner_id][key] += number


def _count_actions(db: Session, counts: dict[int, Counter[str]], first: datetime.date, last: datetime.date) -> None:
    """Sent and rejected actions of the period."""
    stmt = (
        sa.select(IllRequestAction.partner_id, IllRequestAction.action, sa.func.count())
        .where(IllRequestAction.on_date.between(first, last))
        .group_by(IllRequestAction.partner_id, IllRequestAction.action)
    )
    for partner_id, action, number in db.execute(stmt):
        counts[partner_id][action] += number


def _count_partner_requests(
    db: Session, counts: dict[int, Counter[str]], first: datetime.date, last: datetime.date
) -> None:
    """Incoming requests received in the period and returned late in it."""
    _count_by_partner(
        db, counts, "received", IllRequest.partner_id,
        IllRequest.partner_id.is_not(None), IllRequest.received_on.between(first, last),
    )
    _count_by_partner(
        db, counts, "late_returns", IllRequest.partner_id,
        IllRequest.partner_id.is_not(None),
        IllRequest.returned_on.between(first, last),
        IllRequest.returned_on > IllRequest.due_on,
    )


def _count_outgoing(
    db: Session, counts: dict[int, Counter[str]], first: datetime.date, last: datetime.date
) -> dict[int, Decimal]:
    """Outgoing requests shipped, returned and lost in the period; returns the lost amount per partner."""
    _count_by_partner(
        db, counts, "outgoing_shipped", IllOutgoing.partner_id, IllOutgoing.shipped_on.between(first, last)
    )
    _count_by_partner(
        db, counts, "outgoing_returned", IllOutgoing.partner_id, IllOutgoing.returned_on.between(first, last)
    )
    amounts: dict[int, Decimal] = defaultdict(lambda: ZERO)
    lost_stmt = sa.select(IllOutgoing).where(IllOutgoing.status == "lost", IllOutgoing.lost_on.between(first, last))
    for outgoing in db.scalars(lost_stmt):
        counts[outgoing.partner_id]["outgoing_lost"] += 1
        amounts[outgoing.partner_id] += outgoing.amount_due or ZERO
    return amounts


def _activity_row(partner: IllPartner, counts: Mapping[str, int], amount: Decimal) -> IllActivityOut:
    return IllActivityOut(
        partner_id=partner.id,
        partner_code=partner.code,
        sent=counts["sent"],
        rejected=counts["rejected"],
        received=counts["received"],
        late_returns=counts["late_returns"],
        outgoing_shipped=counts["outgoing_shipped"],
        outgoing_returned=counts["outgoing_returned"],
        outgoing_lost=counts["outgoing_lost"],
        amount_due=format_amount(amount),
    )


def ill_activity(db: Session, first: datetime.date, last: datetime.date) -> list[IllActivityOut]:
    """One item per partner, ordered by code."""
    counts: dict[int, Counter[str]] = defaultdict(Counter)
    _count_actions(db, counts, first, last)
    _count_partner_requests(db, counts, first, last)
    amounts = _count_outgoing(db, counts, first, last)
    partners = db.scalars(sa.select(IllPartner).order_by(IllPartner.code, IllPartner.id))
    return [_activity_row(p, counts[p.id], amounts[p.id]) for p in partners]
