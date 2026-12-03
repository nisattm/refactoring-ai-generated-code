"""Page packs: list and buy."""

from __future__ import annotations

import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from lms.auth.models import User
from lms.core.errors import Conflict
from lms.core.money import format_amount
from lms.fines.service import create_fee
from lms.members.models import Member
from lms.printing import quota
from lms.printing.common import check_member_can_use, record_event
from lms.printing.models import PrintPack
from lms.printing.rules import PACK_LIMIT, PACK_PAGES, PACK_PRICE


def pack_list_stmt(member_id: int, with_pages_left: bool | None) -> sa.Select[tuple[PrintPack]]:
    """The packs of the member, oldest first; ``True`` keeps the packs with pages left, ``False`` the used-up ones,
    ``None`` all."""
    stmt = sa.select(PrintPack).where(PrintPack.member_id == member_id).order_by(PrintPack.bought_on, PrintPack.id)
    if with_pages_left is None:
        return stmt
    return stmt.where(quota.pack_with_pages_clause() if with_pages_left else quota.pack_empty_clause())


def buy_pack(db: Session, now: datetime.datetime, actor: User, member: Member) -> PrintPack:
    """Sell a page pack: the member must be usable and have fewer than ``PACK_LIMIT`` packs with pages left."""
    today = now.date()
    check_member_can_use(member, today)
    if quota.count_packs_with_pages(db, member.id) >= PACK_LIMIT:
        raise Conflict(
            "The member already has the most page packs allowed",
            code="PACK_LIMIT_REACHED",
            details={"limit": PACK_LIMIT},
        )
    pack = PrintPack(member_id=member.id, pages=PACK_PAGES, pages_left=PACK_PAGES, bought_on=today)
    db.add(pack)
    db.flush()
    fee = create_fee(db, now, actor, member_id=member.id, loan_id=None, kind="print_pack", amount=PACK_PRICE)
    pack.fee_id = fee.id
    record_event(
        db,
        now,
        actor.id,
        "print_pack_bought",
        "print_pack",
        pack.id,
        {"member_id": member.id, "pages": pack.pages, "fee_id": fee.id, "amount": format_amount(PACK_PRICE)},
    )
    return pack
