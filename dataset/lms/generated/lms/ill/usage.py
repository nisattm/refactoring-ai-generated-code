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
from lms.ill.common import count_rows, require_present
from lms.ill.models import IllOutgoing, IllPartner, IllRequest, IllRequestAction
from lms.ill.rules import LOST, ON_LOAN, OPEN_STATUSES, REJECTED, SENT
from lms.ill.schemas import IllActivityOut, IllSummaryOut


def _count_requests(db: Session, member_id: int, *statuses: str) -> int:
    """The member's incoming requests that have one of the ``statuses``."""
    return count_rows(db, IllRequest, IllRequest.member_id == member_id, IllRequest.status.in_(statuses))


def member_summary(db: Session, today: datetime.date, member_id: int) -> IllSummaryOut:
    return IllSummaryOut(
        open_requests=_count_requests(db, member_id, *OPEN_STATUSES),
        on_loan=_count_requests(db, member_id, ON_LOAN),
        overdue=count_overdue(db, member_id, today),
    )


@dataclass
class _PartnerActivity:
    """The figures of one partner in the activity report."""

    sent: int = 0
    rejected: int = 0
    received: int = 0
    late_returns: int = 0
    outgoing_shipped: int = 0
    outgoing_returned: int = 0
    outgoing_lost: int = 0
    amount_due: Decimal = ZERO


def _tally_actions(
    db: Session, first: datetime.date, last: datetime.date, activity: defaultdict[int, _PartnerActivity]
) -> None:
    stmt = sa.select(IllRequestAction).where(IllRequestAction.on_date.between(first, last))
    for action in db.scalars(stmt):
        if action.action == SENT:
            activity[action.partner_id].sent += 1
        elif action.action == REJECTED:
            activity[action.partner_id].rejected += 1


def _tally_requests(
    db: Session, first: datetime.date, last: datetime.date, activity: defaultdict[int, _PartnerActivity]
) -> None:
    stmt = sa.select(IllRequest).where(
        IllRequest.partner_id.is_not(None),
        sa.or_(IllRequest.received_on.between(first, last), IllRequest.returned_on.between(first, last)),
    )
    for request in db.scalars(stmt):
        partner = activity[require_present(request.partner_id, f"partner of request {request.id}")]
        if request.received_on is not None and first <= request.received_on <= last:
            partner.received += 1
        if request.returned_on is not None and first <= request.returned_on <= last and returned_late(request):
            partner.late_returns += 1


def _tally_outgoing(
    db: Session, first: datetime.date, last: datetime.date, activity: defaultdict[int, _PartnerActivity]
) -> None:
    stmt = sa.select(IllOutgoing).where(
        sa.or_(
            IllOutgoing.shipped_on.between(first, last),
            IllOutgoing.returned_on.between(first, last),
            sa.and_(IllOutgoing.status == LOST, IllOutgoing.lost_on.between(first, last)),
        )
    )
    for outgoing in db.scalars(stmt):
        partner = activity[outgoing.partner_id]
        if outgoing.shipped_on is not None and first <= outgoing.shipped_on <= last:
            partner.outgoing_shipped += 1
        if outgoing.returned_on is not None and first <= outgoing.returned_on <= last:
            partner.outgoing_returned += 1
        if outgoing.status == LOST and outgoing.lost_on is not None and first <= outgoing.lost_on <= last:
            partner.outgoing_lost += 1
            partner.amount_due += outgoing.amount_due or ZERO


def _activity_row(partner: IllPartner, activity: _PartnerActivity) -> IllActivityOut:
    return IllActivityOut(
        partner_id=partner.id,
        partner_code=partner.code,
        sent=activity.sent,
        rejected=activity.rejected,
        received=activity.received,
        late_returns=activity.late_returns,
        outgoing_shipped=activity.outgoing_shipped,
        outgoing_returned=activity.outgoing_returned,
        outgoing_lost=activity.outgoing_lost,
        amount_due=format_amount(activity.amount_due),
    )


def ill_activity(db: Session, first: datetime.date, last: datetime.date) -> list[IllActivityOut]:
    """One item per partner, ordered by code."""
    activity: defaultdict[int, _PartnerActivity] = defaultdict(_PartnerActivity)
    _tally_actions(db, first, last, activity)
    _tally_requests(db, first, last, activity)
    _tally_outgoing(db, first, last, activity)
    partners = db.scalars(sa.select(IllPartner).order_by(IllPartner.code, IllPartner.id))
    return [_activity_row(p, activity.get(p.id, _PartnerActivity())) for p in partners]
