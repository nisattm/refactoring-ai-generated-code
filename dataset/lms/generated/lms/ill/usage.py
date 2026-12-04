"""The interlibrary figures of the member summary (LIB-ILL-34) and the activity report (LIB-ILL-38)."""

from __future__ import annotations

import datetime
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.core.money import ZERO, format_amount
from lms.ill.accrual import count_overdue, returned_late
from lms.ill.common import count_rows
from lms.ill.models import OPEN_STATUSES, IllOutgoing, IllPartner, IllRequest, IllRequestAction
from lms.ill.rules import ACTION_REJECTED, ACTION_SENT, LOST, ON_LOAN
from lms.ill.schemas import IllActivityOut, IllSummaryOut


def _count_requests(db: Session, member_id: int, *statuses: str) -> int:
    """The member's incoming requests that have one of the statuses."""
    return count_rows(db, IllRequest, IllRequest.member_id == member_id, IllRequest.status.in_(statuses))


def member_summary(db: Session, today: datetime.date, member_id: int) -> IllSummaryOut:
    return IllSummaryOut(
        open_requests=_count_requests(db, member_id, *OPEN_STATUSES),
        on_loan=_count_requests(db, member_id, ON_LOAN),
        overdue=count_overdue(db, member_id, today),
    )


@dataclass
class _PartnerTally:
    """The counts of one partner in the activity report."""

    sent: int = 0
    rejected: int = 0
    received: int = 0
    late_returns: int = 0
    outgoing_shipped: int = 0
    outgoing_returned: int = 0
    outgoing_lost: int = 0
    amount_due: Decimal = ZERO


def _tally_actions(db: Session, first: datetime.date, last: datetime.date, tallies: dict[int, _PartnerTally]) -> None:
    stmt = sa.select(IllRequestAction).where(IllRequestAction.on_date.between(first, last))
    for action in db.scalars(stmt):
        if action.action == ACTION_SENT:
            tallies[action.partner_id].sent += 1
        elif action.action == ACTION_REJECTED:
            tallies[action.partner_id].rejected += 1


def _tally_requests(db: Session, first: datetime.date, last: datetime.date, tallies: dict[int, _PartnerTally]) -> None:
    stmt = sa.select(IllRequest).where(
        IllRequest.partner_id.is_not(None),
        sa.or_(IllRequest.received_on.between(first, last), IllRequest.returned_on.between(first, last)),
    )
    for request in db.scalars(stmt):
        tally = tallies[request.partner_id]
        if request.received_on is not None and first <= request.received_on <= last:
            tally.received += 1
        if request.returned_on is not None and first <= request.returned_on <= last and returned_late(request):
            tally.late_returns += 1


def _tally_outgoing(db: Session, first: datetime.date, last: datetime.date, tallies: dict[int, _PartnerTally]) -> None:
    stmt = sa.select(IllOutgoing).where(
        sa.or_(
            IllOutgoing.shipped_on.between(first, last),
            IllOutgoing.returned_on.between(first, last),
            sa.and_(IllOutgoing.status == LOST, IllOutgoing.lost_on.between(first, last)),
        )
    )
    for outgoing in db.scalars(stmt):
        tally = tallies[outgoing.partner_id]
        if outgoing.shipped_on is not None and first <= outgoing.shipped_on <= last:
            tally.outgoing_shipped += 1
        if outgoing.returned_on is not None and first <= outgoing.returned_on <= last:
            tally.outgoing_returned += 1
        if outgoing.status == LOST and outgoing.lost_on is not None and first <= outgoing.lost_on <= last:
            tally.outgoing_lost += 1
            tally.amount_due += outgoing.amount_due or ZERO


def _activity_row(partner: IllPartner, tally: _PartnerTally) -> IllActivityOut:
    return IllActivityOut(
        partner_id=partner.id,
        partner_code=partner.code,
        sent=tally.sent,
        rejected=tally.rejected,
        received=tally.received,
        late_returns=tally.late_returns,
        outgoing_shipped=tally.outgoing_shipped,
        outgoing_returned=tally.outgoing_returned,
        outgoing_lost=tally.outgoing_lost,
        amount_due=format_amount(tally.amount_due),
    )


def ill_activity(db: Session, first: datetime.date, last: datetime.date) -> list[IllActivityOut]:
    """One item per partner, ordered by code."""
    tallies: dict[int, _PartnerTally] = defaultdict(_PartnerTally)
    _tally_actions(db, first, last, tallies)
    _tally_requests(db, first, last, tallies)
    _tally_outgoing(db, first, last, tallies)
    partners = db.scalars(sa.select(IllPartner).order_by(IllPartner.code, IllPartner.id))
    return [_activity_row(p, tallies[p.id]) for p in partners]
