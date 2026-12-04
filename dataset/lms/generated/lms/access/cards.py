"""Cards: issue, report as lost or damaged, and expiry."""

from __future__ import annotations

import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.access.common import Problem, not_found, record_event
from lms.access.models import CARD_ACTIVE, CARD_EXPIRED, Card
from lms.access.rules import (
    CARD_FEES,
    REPEAT_FEE,
    REPEAT_REPLACEMENTS,
    REPEAT_WINDOW_DAYS,
)
from lms.access.usage import active_card, find_card, latest_card
from lms.auth.models import User
from lms.core.errors import Conflict
from lms.core.money import format_amount
from lms.fines.service import create_fee
from lms.members.models import Member
from lms.notifications.service import notify_access

FEE_KIND_REPLACEMENT = "card_replacement"


def get_card_or_404(db: Session, card_no: str) -> Card:
    card = find_card(db, card_no)
    if card is None:
        raise not_found("Card", "card", "card_no", card_no)
    return card


def membership_problem(member: Member, today: datetime.date) -> Problem | None:
    """Why the member cannot hold or use a card: a passive member first, then an expired membership."""
    if member.status == "passive":
        return Problem("MEMBER_PASSIVE", "The member is passive")
    if today > member.valid_until:
        return Problem("MEMBERSHIP_EXPIRED", "The membership has expired")
    return None


def _check_can_issue(db: Session, today: datetime.date, member: Member) -> None:
    """The member must be in good standing and must not have an active card."""
    problem = membership_problem(member, today)
    if problem is not None:
        raise problem.conflict()
    current = active_card(db, member.id)
    if current is not None:
        raise Conflict(
            "The member already has an active card",
            code="CARD_ALREADY_ACTIVE",
            details={"card_no": current.card_no},
        )


def _replacement_fee(
    db: Session, now: datetime.datetime, actor: User, member: Member, card: Card, replaces: Card
) -> Decimal:
    """Charge the fee for a card that replaces a lost or damaged one and link it to the new card. From the
    third replacement within the window the repeat fee is charged."""
    first = now.date() - datetime.timedelta(days=REPEAT_WINDOW_DAYS - 1)
    earlier = db.scalar(
        sa.select(sa.func.count())
        .select_from(Card)
        .where(
            Card.member_id == member.id,
            Card.replaces_id.is_not(None),
            Card.issued_on >= first,
            Card.id != card.id,
        )
    )
    amount = REPEAT_FEE if (earlier or 0) + 1 >= REPEAT_REPLACEMENTS else CARD_FEES[replaces.status]
    fee = create_fee(
        db, now, actor, member_id=member.id, loan_id=None, kind=FEE_KIND_REPLACEMENT, amount=amount, card_id=card.id
    )
    card.fee_id = fee.id
    return amount


def issue_card(db: Session, now: datetime.datetime, actor: User, member: Member) -> Card:
    """Issue a card to a member in good standing. A card that follows a lost or damaged one costs a fee."""
    today = now.date()
    _check_can_issue(db, today, member)

    previous = latest_card(db, member.id)
    replaces = previous if previous is not None and previous.status in CARD_FEES else None
    card = Card(
        member_id=member.id,
        status=CARD_ACTIVE,
        issued_on=today,
        expires_on=member.valid_until,
        replaces_id=replaces.id if replaces is not None else None,
    )
    db.add(card)
    db.flush()
    amount: Decimal | None = None
    if replaces is not None:
        amount = _replacement_fee(db, now, actor, member, card, replaces)
    record_event(
        db,
        now,
        actor,
        "card_issued",
        "card",
        card.id,
        {
            "member_id": member.id,
            "card_no": card.card_no,
            "expires_on": card.expires_on.isoformat(),
            "replaces_id": card.replaces_id,
            "fee_id": card.fee_id,
            "fee_amount": format_amount(amount) if amount is not None else None,
        },
    )
    notify_access(
        db, now, member.id, "card_issued", f"Your library card {card.card_no} was issued.", card_id=card.id
    )
    return card


def report_card(db: Session, now: datetime.datetime, actor: User, card: Card, reason: str) -> Card:
    """An active card is reported ``lost`` or ``damaged`` and ends today."""
    if card.status != CARD_ACTIVE:
        raise Conflict("The card is not active", code="CARD_NOT_ACTIVE", details={"status": card.status})
    card.end(reason, now.date())
    record_event(
        db,
        now,
        actor,
        "card_reported",
        "card",
        card.id,
        {"member_id": card.member_id, "card_no": card.card_no, "reason": reason},
    )
    return card


def expire_cards(db: Session, today: datetime.date) -> int:
    """``active`` cards with ``expires_on`` before today become ``expired``."""
    cards = db.scalars(sa.select(Card).where(Card.status == CARD_ACTIVE, Card.expires_on < today)).all()
    for card in cards:
        card.end(CARD_EXPIRED, today)
    db.flush()
    return len(cards)
